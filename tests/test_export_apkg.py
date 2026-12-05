"""Offline unit tests for clean-room YAML -> .apkg renderer (`export_apkg.py`)."""

from __future__ import annotations

import json
import re
import sqlite3
import tempfile
import zipfile
from pathlib import Path
from typing import Any

import pytest

from anki_german import export_apkg
from anki_german.store import (
    ORDER_SCHEMA_VERSION,
    Card,
    CardExample,
    CardPart,
    CardStory,
    DeckOrder,
    OrderEntry,
    OrderPolicy,
    OrderSignOff,
    OrderSummary,
    SchedulingOverrides,
    save_cards,
    save_order,
    stamp_order_sign_off,
)


def _dummy_mp3_bytes(tag: str) -> bytes:
    """Return deterministic >500B fake MP3 bytes for offline packaging tests."""
    header = b"ID3\x03\x00\x00\x00\x00\x00\x00" + tag.encode("utf-8")
    return header + (b"\xff\xfb\x90\x00" * 180)


def _build_fixture_deck(
    tmp_path: Path,
    *,
    signed: bool = True,
    write_audio: bool = True,
    extra_cards: dict[str, Card] | None = None,
    extra_entries: list[OrderEntry] | None = None,
    voice_id: str | None = None,
) -> tuple[Path, Path, Path]:
    """Create a compact, 100% valid synthetic deck (cards YAML, order.yaml, dummy MP3s)."""
    cards_dir = tmp_path / "deck" / "cards"
    order_path = tmp_path / "deck" / "order.yaml"
    audio_dir = tmp_path / "audio_cache"
    audio_dir.mkdir(parents=True, exist_ok=True)

    cards: dict[str, Card] = {
        "der|article|": Card(
            canonical_key="der|article|",
            lemma="der",
            pos="article",
            ipa="deːɐ̯",
            definition="the",
            example=CardExample(
                de="**Der** Mann & die Frau gehen nach Hause.",
                en="The man and the woman go home.",
            ),
        ),
        "doch|particle|": Card(
            canonical_key="doch|particle|",
            lemma="doch",
            pos="particle",
            ipa="dɔx",
            definition="indeed, after all",
            example=CardExample(
                de="Komm **doch** bitte herein!",
                en="Please do come in!",
            ),
            make_prod=False,
        ),
        "Arbeit|noun|f": Card(
            canonical_key="Arbeit|noun|f",
            lemma="Arbeit",
            pos="noun",
            ipa="ˈaʁbaɪ̯t",
            morphology={"gender": "f", "article": "die", "plural": "Arbeiten"},
            definition="work, job",
            example=CardExample(
                de="Die **Arbeit** macht mir Spaß.",
                en="The work is fun for me.",
            ),
        ),
        "wickeln|verb|insep": Card(
            canonical_key="wickeln|verb|insep",
            lemma="wickeln",
            pos="verb",
            ipa="ˈvɪkl̩n",
            morphology={
                "separable": False,
                "auxiliaries": ["haben"],
                "present": {
                    "ich": "wickle",
                    "du": "wickelst",
                    "er": "wickelt",
                    "wir": "wickeln",
                    "ihr": "wickelt",
                    "sie": "wickeln",
                },
                "preterite": "wickelte",
                "participle": "gewickelt",
            },
            definition="to wrap, to wind",
            example=CardExample(
                de="Sie **wickelt** den Schal um ihren Hals.",
                en="She wraps the scarf around her neck.",
            ),
        ),
        "umgehen|verb|sep": Card(
            canonical_key="umgehen|verb|sep",
            lemma="umgehen",
            pos="verb",
            ipa="ˈʊmˌɡeːən",
            morphology={
                "separable": True,
                "sep_prefix": "um",
                "sep_stem": "gehen",
                "auxiliaries": ["sein"],
                "present": {
                    "ich": "gehe um",
                    "du": "gehst um",
                    "er": "geht um",
                    "wir": "gehen um",
                    "ihr": "geht um",
                    "sie": "gehen um",
                },
                "preterite": "ging um",
                "participle": "umgegangen",
            },
            definition="to handle, to deal with",
            disambig_hint="with mit + dative",
            example=CardExample(
                de="Sie **geht** gut mit Stress **um**.",
                en="She deals well with stress.",
            ),
        ),
        "umgehen|verb|insep": Card(
            canonical_key="umgehen|verb|insep",
            lemma="umgehen",
            pos="verb",
            ipa="ʊmˈɡeːən",
            morphology={
                "separable": False,
                "auxiliaries": ["haben"],
                "present": {
                    "ich": "umgehe",
                    "du": "umgehst",
                    "er": "umgeht",
                    "wir": "umgehen",
                    "ihr": "umgeht",
                    "sie": "umgehen",
                },
                "preterite": "umging",
                "participle": "umgangen",
            },
            definition="to bypass, to avoid",
            disambig_hint="inseparable verb · to go around",
            example=CardExample(
                de="Wir **umgehen** den Stau über die Landstraße.",
                en="We bypass the traffic jam via the country road.",
            ),
        ),
        "Arbeiter|noun|m": Card(
            canonical_key="Arbeiter|noun|m",
            lemma="Arbeiter",
            pos="noun",
            ipa="ˈaʁbaɪ̯tɐ",
            morphology={"gender": "m", "article": "der", "plural": "Arbeiter"},
            parts=[
                CardPart(
                    text="Arbeit",
                    role="promotable",
                    ref="Arbeit|noun|f",
                    gloss="work",
                ),
                CardPart(text="-er", role="affix", gloss="agent suffix"),
            ],
            definition="worker",
            example=CardExample(
                de="Der **Arbeiter** beginnt seine Schicht früh.",
                en="The worker starts his shift early.",
            ),
        ),
        "entwickeln|verb|insep": Card(
            canonical_key="entwickeln|verb|insep",
            lemma="entwickeln",
            pos="verb",
            ipa="ɛntˈvɪkl̩n",
            morphology={
                "separable": False,
                "auxiliaries": ["haben"],
                "present": {
                    "ich": "entwickle",
                    "du": "entwickelst",
                    "er": "entwickelt",
                    "wir": "entwickeln",
                    "ihr": "entwickelt",
                    "sie": "entwickeln",
                },
                "preterite": "entwickelte",
                "participle": "entwickelt",
            },
            # Intentionally test prefix ordering: even if prefix is listed after root,
            # renderer must emit prefix to the left of root!
            parts=[
                CardPart(
                    text="wickeln",
                    role="promotable",
                    ref="wickeln|verb|insep",
                    gloss="to wrap",
                ),
                CardPart(text="ent-", role="affix", gloss="un-, out"),
            ],
            definition="to develop",
            example=CardExample(
                de="Wir **entwickeln** eine neue App.",
                en="We are developing a new app.",
            ),
            story=CardStory(
                text="Combines ent- (un-) and wickeln (to wrap), literally to unwrap or unfold an idea.",
                wiktionary_quote="From ent- + wickeln.",
            ),
            mnemonic="Think of unwrapping a blueprint to develop a plan.",
        ),
        "Mädchen|noun|n": Card(
            canonical_key="Mädchen|noun|n",
            lemma="Mädchen",
            pos="noun",
            ipa="ˈmɛːtçən",
            morphology={"gender": "n", "article": "das", "plural": "Mädchen"},
            parts=[
                CardPart(
                    text="Magd",
                    role="excluded",
                    reason="archaic",
                    gloss="maiden, young woman",
                ),
                CardPart(text="-chen", role="affix", gloss="diminutive suffix"),
            ],
            definition="girl",
            example=CardExample(
                de="Das **Mädchen** liest ein spannendes Buch.",
                en="The girl reads an exciting book.",
            ),
            story=CardStory(
                text="From the archaic noun Magd (maiden) plus the diminutive suffix -chen, literally little maiden.",
                wiktionary_quote="Diminutive of Magd (maiden).",
            ),
        ),
    }

    if extra_cards:
        cards.update(extra_cards)

    entries = [
        OrderEntry(key="der|article|", origin="core", freq_rank=1),
        OrderEntry(key="doch|particle|", origin="core", freq_rank=72),
        OrderEntry(key="Arbeit|noun|f", origin="pulled_forward", freq_rank=420),
        OrderEntry(
            key="wickeln|verb|insep",
            origin="added_root",
            freq_rank=None,
            lemma_rank=7840,
        ),
        OrderEntry(key="umgehen|verb|sep", origin="core", freq_rank=1600),
        OrderEntry(key="umgehen|verb|insep", origin="core", freq_rank=2988),
        OrderEntry(key="Arbeiter|noun|m", origin="core", freq_rank=510),
        OrderEntry(key="entwickeln|verb|insep", origin="core", freq_rank=679),
        OrderEntry(key="Mädchen|noun|n", origin="core", freq_rank=812),
    ]
    if extra_entries:
        entries.extend(extra_entries)

    manifest = DeckOrder(
        schema_version=ORDER_SCHEMA_VERSION,
        policy=OrderPolicy(
            a1_floor=2, min_lead_time=3, max_depth_early=2, max_depth_deck=3
        ),
        summary=OrderSummary(
            total_count=len(entries),
            core_count=sum(
                1 for e in entries if e.origin in {"core", "pulled_forward"}
            ),
            pulled_forward_count=sum(
                1 for e in entries if e.origin == "pulled_forward"
            ),
            added_root_count=sum(1 for e in entries if e.origin == "added_root"),
        ),
        sign_off=OrderSignOff(),
        scheduling_overrides=SchedulingOverrides(),
        order=entries,
    )
    if signed:
        manifest = stamp_order_sign_off(
            manifest, signed_off_by="maintainer", signed_off_at="2026-12-02T00:00:00Z"
        )

    save_cards(cards, cards_dir)
    save_order(manifest, order_path)

    if write_audio:
        for entry in entries:
            card = cards[entry.key]
            w_fname = export_apkg.resolve_card_audio_filename(
                card, "word", voice_id=voice_id
            )
            s_fname = export_apkg.resolve_card_audio_filename(
                card, "sent", voice_id=voice_id
            )
            if w_fname:
                (audio_dir / w_fname).write_bytes(_dummy_mp3_bytes(w_fname))
            if s_fname:
                (audio_dir / s_fname).write_bytes(_dummy_mp3_bytes(s_fname))

    return cards_dir, order_path, audio_dir


def _inspect_apkg(apkg_path: Path) -> dict[str, Any]:
    """Read back an .apkg archive into plain dicts for independent assertions."""
    with zipfile.ZipFile(apkg_path, "r") as zf:
        zip_names = set(zf.namelist())
        media_map = json.loads(zf.read("media").decode("utf-8"))
        db_bytes = zf.read("collection.anki2")

    with tempfile.NamedTemporaryFile(suffix=".anki2") as tmp:
        tmp.write(db_bytes)
        tmp.flush()
        con = sqlite3.connect(tmp.name)
        models_json, decks_json = con.execute(
            "SELECT models, decks FROM col"
        ).fetchone()
        models = json.loads(models_json)
        decks = json.loads(decks_json)
        model = next(iter(models.values()))
        fnames = [f["name"] for f in sorted(model["flds"], key=lambda x: x["ord"])]
        notes = []
        for nid, guid, _mid, flds, tags in con.execute(
            "SELECT id, guid, mid, flds, tags FROM notes ORDER BY id ASC"
        ).fetchall():
            vals = flds.split("\x1f")
            fmap = {name: vals[i] for i, name in enumerate(fnames)}
            notes.append(
                {
                    "id": nid,
                    "guid": guid,
                    "fields": fmap,
                    "tags": [t for t in tags.split() if t],
                }
            )
        cards = con.execute(
            "SELECT id, nid, did, ord, type, queue, due, reps, lapses FROM cards ORDER BY did ASC, due ASC"
        ).fetchall()
        con.close()

    return {
        "zip_names": zip_names,
        "media_map": media_map,
        "model": model,
        "decks": decks,
        "notes": notes,
        "cards": cards,
    }


def test_package_clean_apkg_renders_directly_from_yaml_with_all_v1_fixes(
    tmp_path: Path,
) -> None:
    cards_dir, order_path, audio_dir = _build_fixture_deck(tmp_path)
    out_apkg = tmp_path / "out" / "german-5000-roots-first.apkg"

    stats = export_apkg.package_clean_apkg(
        cards_dir,
        order_path,
        out_apkg,
        audio_dir=audio_dir,
        require_audio=True,
    )

    assert out_apkg.exists()
    assert stats["notes"] == 9
    assert stats["recog_cards"] == 9
    assert stats["prod_cards"] == 8  # doch has make_prod=False
    assert "apkg_mib" in stats

    inspected = _inspect_apkg(out_apkg)
    model = inspected["model"]
    css = model["css"]
    tmpls = model["tmpls"]
    recog_qfmt, recog_afmt = tmpls[0]["qfmt"], tmpls[0]["afmt"]
    prod_qfmt, prod_afmt = tmpls[1]["qfmt"], tmpls[1]["afmt"]

    # 1. Q3 CSS class rename: .gram-* present, zero prototype classes
    for renamed in (".gram-table", ".gram-extra", ".gram-label", ".gram-val"):
        assert renamed in css
    for old_cls in ("conj-table", "conj-extra", "pronoun", ".form"):
        assert old_cls not in css

    # 2. Zero .source-line footers anywhere
    assert "source-line" not in css
    assert "source-line" not in recog_afmt
    assert "source-line" not in prod_afmt

    # 3. Dead .sec:last-of-type fixed via .back-sections wrapper
    assert "back-sections" in recog_afmt
    assert "back-sections" in prod_afmt
    assert ".back-sections .sec:last-child" in css

    # 4. .is-prereq scoped cleanly so nouns keep gender dot and non-nouns get signal dot;
    # Production back includes is-prereq AND omits duplicate {{ExampleEN}}
    assert ".is-prereq:not(.gender-der)" in css
    assert "{{#PrerequisiteFor}}is-prereq{{/PrerequisiteFor}}" in recog_qfmt
    assert "{{#PrerequisiteFor}}is-prereq{{/PrerequisiteFor}}" in prod_afmt
    assert "{{ExampleEN}}" in prod_qfmt
    assert "{{ExampleEN}}" not in prod_afmt
    assert "{{GenderClass}}" not in prod_qfmt
    assert "{{PrerequisiteFor}}" not in prod_qfmt
    assert "{{POS}}" not in prod_qfmt
    assert "{{ProdPOS}}" in prod_qfmt
    assert "{{#MakeProd}}" in prod_qfmt

    # 5. All 3 decks have full 8-source attribution with clickable Ngrams link and zero stale URLs
    for deck in inspected["decks"].values():
        if deck["name"] == "Default":
            continue
        desc = deck["desc"]
        stale_re = re.compile(r"wblakecaldwell/" + r"anki-german(?![-/]roots-first)\b")
        assert not stale_re.search(desc)
        assert (
            '<a href="http://books.google.com/ngrams">Google Books Ngrams</a>' in desc
        )
        for src in (
            "English Wiktionary",
            "Kaikki.org",
            "wordfreq",
            "SUBTLEX-DE",
            "OpenSubtitles",
            "Google Books Ngrams",
            "Leipzig Corpora Collection",
            "Qwen3-TTS",
            "gemma-4-31b-it",
        ):
            assert src in desc

    by_key = {n["fields"]["CanonicalKey"]: n for n in inspected["notes"]}

    # 6. Markdown **...** -> <b>...</b> with HTML escaping on non-bold text (& -> &amp;)
    der_note = by_key["der|article|"]
    assert (
        der_note["fields"]["ExampleDE"]
        == "<b>Der</b> Mann &amp; die Frau gehen nach Hause."
    )
    assert '<table class="gram-table">' in der_note["fields"]["Conjugation"]
    assert 'class="gram-label"' in der_note["fields"]["Conjugation"]
    assert 'class="gram-val"' in der_note["fields"]["Conjugation"]
    assert 'class="gram-extra"' in der_note["fields"]["Conjugation"]
    assert "conj-table" not in der_note["fields"]["Conjugation"]

    # 7. PrerequisiteFor uses 4-digit queue positions (#0007, #0008), NOT raw freq_rank!
    arbeit_note = by_key["Arbeit|noun|f"]
    assert arbeit_note["fields"]["PrerequisiteFor"] == "Arbeiter (#0007)"
    wickeln_note = by_key["wickeln|verb|insep"]
    assert wickeln_note["fields"]["PrerequisiteFor"] == "entwickeln (#0008)"

    # 8. Added Root gets cefr-* tag (via queue position fallback) + origin-added_root + prereq-root-added
    assert "origin-added_root" in wickeln_note["tags"]
    assert "prereq-root-added" in wickeln_note["tags"]
    assert "cefr-a1" in wickeln_note["tags"]
    assert "quote-blanked" not in wickeln_note["tags"]

    # 9. PartsHTML places prefix ent- to the LEFT of root wickeln
    entw_parts = by_key["entwickeln|verb|insep"]["fields"]["PartsHTML"]
    assert entw_parts.index("ent-") < entw_parts.index("wickeln")
    assert '<div class="part-gloss mono"></div>' not in entw_parts

    # 10. Excluded root Magd renders with non-blank gloss and coupled Story/StorySource
    maedchen = by_key["Mädchen|noun|n"]["fields"]
    assert "Magd" in maedchen["PartsHTML"]
    assert "maiden, young woman" in maedchen["PartsHTML"]
    assert maedchen["Story"] != ""
    assert maedchen["StorySource"] == "Diminutive of Magd (maiden)."
    # Card with no story has empty Story AND empty StorySource
    assert arbeit_note["fields"]["Story"] == ""
    assert arbeit_note["fields"]["StorySource"] == ""

    # 11. Dual-separability verb pairs hash to DISTINCT word MP3 filenames (REQ-AUDI-06)
    um_sep_audio = by_key["umgehen|verb|sep"]["fields"]["WordAudio"]
    um_insep_audio = by_key["umgehen|verb|insep"]["fields"]["WordAudio"]
    assert um_sep_audio.startswith("[sound:") and um_insep_audio.startswith("[sound:")
    assert um_sep_audio != um_insep_audio

    # 12. Production back renders ExampleEN only ONCE (via FrontSide, not duplicated in .back-wrap)
    fmap = by_key["entwickeln|verb|insep"]["fields"]
    prod_front = export_apkg._render_mustache(prod_qfmt, fmap)
    prod_back = export_apkg._render_mustache(
        prod_afmt.replace("{{FrontSide}}", prod_front), fmap
    )
    assert prod_back.count(fmap["ExampleEN"]) == 1


def test_prerequisite_for_caps_at_three_plus_overflow(tmp_path: Path) -> None:
    extra_cards: dict[str, Card] = {}
    extra_entries: list[OrderEntry] = []
    for idx, lemma in enumerate(
        ("Arbeitsamt", "Arbeitsplatz", "Arbeitszeit", "Arbeitstag"), start=1
    ):
        key = f"{lemma}|noun|m"
        extra_cards[key] = Card(
            canonical_key=key,
            lemma=lemma,
            pos="noun",
            ipa="aʁ",
            morphology={"gender": "m", "article": "der", "plural": f"{lemma}e"},
            parts=[
                CardPart(
                    text="Arbeit",
                    role="promotable",
                    ref="Arbeit|noun|f",
                    gloss="work",
                )
            ],
            definition=f"work compound {idx}",
            example=CardExample(de=f"Der **{lemma}** ist neu.", en=f"Item {idx}."),
        )
        extra_entries.append(
            OrderEntry(key=key, origin="core", freq_rank=1000 + idx * 10)
        )

    cards_dir, order_path, audio_dir = _build_fixture_deck(
        tmp_path, extra_cards=extra_cards, extra_entries=extra_entries
    )
    out_apkg = tmp_path / "capped.apkg"
    export_apkg.package_clean_apkg(cards_dir, order_path, out_apkg, audio_dir=audio_dir)

    inspected = _inspect_apkg(out_apkg)
    by_key = {n["fields"]["CanonicalKey"]: n["fields"] for n in inspected["notes"]}
    # Arbeiter (#0007), Arbeitsamt (#0010), Arbeitsplatz (#0011), +2 more
    assert (
        by_key["Arbeit|noun|f"]["PrerequisiteFor"]
        == "Arbeiter (#0007), Arbeitsamt (#0010), Arbeitsplatz (#0011), +2 more"
    )


def test_package_refuses_invalid_card_source_or_missing_audio(tmp_path: Path) -> None:
    cards_dir, order_path, audio_dir = _build_fixture_deck(tmp_path, write_audio=False)
    with pytest.raises(RuntimeError, match="Missing .* audio files"):
        export_apkg.package_clean_apkg(
            cards_dir,
            order_path,
            tmp_path / "fail.apkg",
            audio_dir=audio_dir,
            require_audio=True,
        )

    # Also refuses raw HTML inside Card Source YAML
    cards_dir2, order_path2, audio_dir2 = _build_fixture_deck(
        tmp_path / "bad_html",
        extra_cards={
            "Haus|noun|n": Card(
                canonical_key="Haus|noun|n",
                lemma="Haus",
                pos="noun",
                ipa="haʊ̯s",
                morphology={"gender": "n", "article": "das"},
                definition="house",
                example=CardExample(
                    de="Das <b>Haus</b> ist groß.", en="The house is big."
                ),
            )
        },
        extra_entries=[OrderEntry(key="Haus|noun|n", origin="core", freq_rank=900)],
    )
    with pytest.raises(RuntimeError, match="Card Source validation failed"):
        export_apkg.package_clean_apkg(
            cards_dir2,
            order_path2,
            tmp_path / "fail_html.apkg",
            audio_dir=audio_dir2,
            require_audio=False,
        )


def test_package_supports_custom_6dim_audio_filename_resolver(tmp_path: Path) -> None:
    cards_dir, order_path, _ = _build_fixture_deck(tmp_path, write_audio=False)
    audio_dir = tmp_path / "custom_audio"
    audio_dir.mkdir()

    def custom_resolver(
        kind: str,
        tts_text: str,
        *,
        separability: str = "",
        voice_id: str = "",
        model_id: str = "",
        tempo: float = 0.8,
        ref_audio_sha256: str = "",
    ) -> str:
        raw = f"{kind}|{tts_text}|{separability}|{voice_id}|{model_id}|{tempo}|{ref_audio_sha256}"
        import hashlib

        h = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
        return f"ag5k_{'w' if kind == 'word' else 's'}_{h}.mp3"

    # Pre-populate dummy MP3s using the custom 6-dim resolver
    from anki_german.store import load_cards, load_order

    cards = load_cards(cards_dir)
    manifest = load_order(order_path)
    for e in manifest.order:
        card = cards[e.key]
        for kind in ("word", "sent"):
            fn = export_apkg.resolve_card_audio_filename(
                card,
                kind,
                voice_id="qwen3_custom",
                model_id="mlx-community/Qwen3-TTS",
                tempo=0.80,
                ref_audio_sha256="deadbeef",
                audio_filename_fn=custom_resolver,
            )
            if fn:
                (audio_dir / fn).write_bytes(_dummy_mp3_bytes(fn))

    out_apkg = tmp_path / "custom6d.apkg"
    stats = export_apkg.package_clean_apkg(
        cards_dir,
        order_path,
        out_apkg,
        audio_dir=audio_dir,
        voice_id="qwen3_custom",
        model_id="mlx-community/Qwen3-TTS",
        tempo=0.80,
        ref_audio_sha256="deadbeef",
        audio_filename_fn=custom_resolver,
        require_audio=True,
    )
    assert stats["notes"] == 9
    assert stats["media_files"] == 18


def test_render_preview_html_from_yaml_store(tmp_path: Path) -> None:
    cards_dir, order_path, audio_dir = _build_fixture_deck(tmp_path)
    out_html = tmp_path / "preview.html"
    written = export_apkg.render_preview_html(
        cards_dir,
        order_path,
        out_html,
        audio_dir=audio_dir,
        limit=0,
    )
    assert written == out_html
    html_text = out_html.read_text(encoding="utf-8")
    assert "gram-table" in html_text
    assert "conj-table" not in html_text
    assert "source-line" not in html_text
    assert "Untestable modal particle" in html_text
    assert "<b>Der</b> Mann &amp; die Frau" in html_text
    assert "(9 cards)" in html_text

    # Stratified sampling respects limit
    sampled_html = tmp_path / "preview_5.html"
    export_apkg.render_preview_html(
        cards_dir,
        order_path,
        sampled_html,
        audio_dir=audio_dir,
        limit=5,
    )
    assert "(5 cards)" in sampled_html.read_text(encoding="utf-8")


def test_export_apkg_morphology_case_tables_overrides_and_cefr_bands(
    tmp_path: Path,
) -> None:
    extra_cards = {
        "freuen|verb|insep": Card(
            canonical_key="freuen|verb|insep",
            lemma="freuen",
            pos="verb",
            ipa="ˈfʁɔɪ̯ən",
            morphology={"reflexive": True, "separable": False, "participle": "gefreut"},
            definition="to be glad",
            example=CardExample(de="Ich **freue** mich sehr.", en="I am very glad."),
            tts_override={"word": "sich freuen.", "sentence": "Ich freue mich sehr."},
        ),
        "Mensch|noun|m": Card(
            canonical_key="Mensch|noun|m",
            lemma="Mensch",
            pos="noun",
            ipa="mɛnʃ",
            morphology={
                "gender": "m",
                "article": "der",
                "plural": "Menschen",
                "genitive": "Menschen",
                "declension": "weak_masc",
            },
            word_sub_hint="always human",
            definition="human",
            example=CardExample(
                de="Jeder **Mensch** zählt.", en="Every person counts."
            ),
            tts_override="der Mensch.",
        ),
        "Eltern|noun|pl": Card(
            canonical_key="Eltern|noun|pl",
            lemma="Eltern",
            pos="noun",
            ipa="ˈɛltɐn",
            morphology={"gender": "pl", "article": "die", "pluralia_tantum": True},
            definition="parents",
            example=CardExample(
                de="Meine **Eltern** kommen.", en="My parents are coming."
            ),
        ),
        "gut|adj|": Card(
            canonical_key="gut|adj|",
            lemma="gut",
            pos="adj",
            ipa="ɡuːt",
            morphology={"comparative": "besser", "superlative": "am besten"},
            definition="good",
            example=CardExample(de="Das ist **gut**.", en="That is good."),
        ),
        "dieser|det|": Card(
            canonical_key="dieser|det|",
            lemma="dieser",
            pos="det",
            ipa="ˈdiːzɐ",
            morphology={
                "case_table": {
                    "rows": [
                        {"case": "Nom", "form": "dieser / diese / dieses"},
                        {"case": "Akk", "form": "diesen / diese / dieses"},
                    ],
                    "note": "Demonstrative determiner",
                }
            },
            definition="this",
            example=CardExample(de="**Dieser** Weg ist kurz.", en="This way is short."),
        ),
        "Arbeitsplatz|noun|m": Card(
            canonical_key="Arbeitsplatz|noun|m",
            lemma="Arbeitsplatz",
            pos="noun",
            ipa="ˈaʁbaɪ̯t͡sˌplat͡s",
            morphology={"gender": "m", "article": "der", "plural": "Arbeitsplätze"},
            parts=[
                CardPart(text="Arbeit", role="promotable", ref="Arbeit|noun|f"),
                CardPart(text="-s-", role="linking"),
                CardPart(
                    text="Platz", role="excluded", reason="low_freq", gloss="place"
                ),
            ],
            definition="workplace",
            example=CardExample(
                de="Mein **Arbeitsplatz** ist ruhig.", en="My workplace is quiet."
            ),
            story=CardStory(
                text="Combines Arbeit (work) with linking -s- and Platz (place) for workplace.",
                wiktionary_quote="Arbeit + -s- + Platz",
            ),
        ),
    }
    extra_entries = [
        OrderEntry(key="freuen|verb|insep", origin="core", freq_rank=1200),
        OrderEntry(key="Mensch|noun|m", origin="core", freq_rank=2100),
        OrderEntry(key="Eltern|noun|pl", origin="core", freq_rank=3500),
        OrderEntry(key="gut|adj|", origin="core", freq_rank=300),
        OrderEntry(key="dieser|det|", origin="core", freq_rank=400),
        OrderEntry(key="Arbeitsplatz|noun|m", origin="core", freq_rank=3900),
    ]
    cards_dir, order_path, audio_dir = _build_fixture_deck(
        tmp_path,
        extra_cards=extra_cards,
        extra_entries=extra_entries,
        voice_id="custom_tts_voice",
    )
    out_apkg = tmp_path / "morph.apkg"
    export_apkg.package_clean_apkg(
        cards_dir,
        order_path,
        out_apkg,
        audio_dir=audio_dir,
        voice_id="custom_tts_voice",
    )
    inspected = _inspect_apkg(out_apkg)
    by_key = {n["fields"]["CanonicalKey"]: n for n in inspected["notes"]}

    assert by_key["freuen|verb|insep"]["fields"]["Word"] == "sich freuen"
    assert "Part. II: gefreut" in by_key["freuen|verb|insep"]["fields"]["Conjugation"]
    assert "cefr-a2" in by_key["freuen|verb|insep"]["tags"]
    assert "N-Dekl." in by_key["Mensch|noun|m"]["fields"]["WordSub"]
    assert "always human" in by_key["Mensch|noun|m"]["fields"]["WordSub"]
    assert "cefr-b1" in by_key["Mensch|noun|m"]["tags"]
    assert by_key["Eltern|noun|pl"]["fields"]["GenderClass"] == "gender-pl"
    assert "pl. only" in by_key["Eltern|noun|pl"]["fields"]["WordSub"]
    assert "cefr-b2" in by_key["Eltern|noun|pl"]["tags"]
    assert "besser" in by_key["gut|adj|"]["fields"]["WordSub"]
    assert "Demonstrative determiner" in by_key["dieser|det|"]["fields"]["Conjugation"]
    assert "linking element" in by_key["Arbeitsplatz|noun|m"]["fields"]["PartsHTML"]
    assert "work, job" in by_key["Arbeitsplatz|noun|m"]["fields"]["PartsHTML"]
    assert "kind-compound" in by_key["Arbeitsplatz|noun|m"]["tags"]


def test_audio_and_export_apkg_filename_parity(tmp_path: Path) -> None:
    """Audio generator and .apkg exporter must resolve identical 6-dim MP3 filenames."""
    from anki_german.audio import collect_audio_jobs_from_store
    from anki_german.store import save_cards, save_order

    cards = {
        "Deutsche|noun|m": Card(
            canonical_key="Deutsche|noun|m",
            lemma="Deutsche",
            pos="noun",
            ipa="/ˈdɔɪ̯tʃə/",
            morphology={
                "gender": "m",
                "article": "der",
                "adjectival": True,
                "definite_nom": "der Deutsche",
                "plural": "Deutschen",
            },
            definition="German person",
            example=CardExample(
                de="Der **Deutsche** spricht schnell.", en="The German speaks fast."
            ),
        ),
        "Daten|noun|pl": Card(
            canonical_key="Daten|noun|pl",
            lemma="Daten",
            pos="noun",
            ipa="/ˈdaːtn̩/",
            morphology={"gender": "pl", "article": "die", "pluralia_tantum": True},
            definition="data",
            example=CardExample(
                de="Die **Daten** sind sicher.", en="The data are safe."
            ),
        ),
        "Deutschland|noun|n": Card(
            canonical_key="Deutschland|noun|n",
            lemma="Deutschland",
            pos="noun",
            ipa="/ˈdɔɪ̯tʃlant/",
            morphology={"gender": "n", "article": "das"},
            definition="Germany",
            example=CardExample(
                de="**Deutschland** liegt in Europa.", en="Germany lies in Europe."
            ),
        ),
        "umgehen|verb|sep": Card(
            canonical_key="umgehen|verb|sep",
            lemma="umgehen",
            pos="verb",
            ipa="/ˈʊmˌɡeːən/",
            morphology={"separable": True},
            definition="to deal with",
            example=CardExample(
                de="Sie **geht** gut damit **um**.", en="She handles it well."
            ),
            tts_override={"sent": "Sie geht gut damit um."},
        ),
        "umgehen|verb|insep": Card(
            canonical_key="umgehen|verb|insep",
            lemma="umgehen",
            pos="verb",
            ipa="/ʊmˈɡeːən/",
            morphology={"separable": False},
            definition="to bypass",
            example=CardExample(
                de="Wir **umgehen** das Problem.", en="We bypass the problem."
            ),
            tts_override={"sentence": "Wir umgehen das Problem."},
        ),
        "machen|verb|": Card(
            canonical_key="machen|verb|",
            lemma="machen",
            pos="verb",
            ipa="/ˈmaxn̩/",
            morphology={},
            definition="to make",
            example=CardExample(de="Wir **machen** das.", en="We do that."),
        ),
    }
    cards_dir = tmp_path / "cards"
    order_path = tmp_path / "order.yaml"
    save_cards(cards, cards_dir)
    manifest = DeckOrder(
        schema_version=ORDER_SCHEMA_VERSION,
        policy=OrderPolicy(
            a1_floor=2, min_lead_time=1, max_depth_early=2, max_depth_deck=3
        ),
        summary=OrderSummary(
            total_count=len(cards),
            core_count=len(cards),
            pulled_forward_count=0,
            added_root_count=0,
        ),
        sign_off=OrderSignOff(),
        scheduling_overrides=SchedulingOverrides(),
        order=[
            OrderEntry(key=k, origin="core", freq_rank=i)
            for i, k in enumerate(cards.keys(), start=1)
        ],
    )
    save_order(manifest, order_path, allow_overwrite=True)

    jobs = collect_audio_jobs_from_store(cards_dir, order_path)
    assert len(jobs) == len(cards) * 2
    for job in jobs:
        card = cards[job.canonical_key]
        resolved = export_apkg.resolve_card_audio_filename(card, job.kind)
        assert resolved == job.filename, (
            f"Mismatch for {job.canonical_key} ({job.kind})"
        )
    # Dual-separability verb pair MUST produce distinct word filenames
    w_sep = export_apkg.resolve_card_audio_filename(cards["umgehen|verb|sep"], "word")
    w_insep = export_apkg.resolve_card_audio_filename(
        cards["umgehen|verb|insep"], "word"
    )
    assert w_sep != w_insep


def test_noun_display_word_includes_article_and_ipa_never_doubles_delimiters() -> None:
    """Nouns derive der/die/das from gender/definite_nom (respecting articleless countries) and IPA never renders //…//."""
    arbeiter = Card(
        canonical_key="Arbeiter|noun|m",
        lemma="Arbeiter",
        pos="noun",
        ipa="/ˈʔaʁbaɪ̯tɐ/",
        morphology={"gender": "m", "plural": "Arbeiter"},
        definition="worker",
        example=CardExample(de="Der **Arbeiter** arbeitet.", en="The worker works."),
    )
    deutsche = Card(
        canonical_key="Deutscher|noun|m",
        lemma="Deutscher",
        pos="noun",
        ipa="[ˈdɔʏ̯tʃɐ]",
        morphology={
            "gender": "m",
            "adjectival": True,
            "definite_nom": "der Deutsche",
        },
        definition="German (person)",
        example=CardExample(
            de="Der **Deutsche** wohnt hier.", en="The German lives here."
        ),
    )
    eltern = Card(
        canonical_key="Eltern|noun|pl",
        lemma="Eltern",
        pos="noun",
        ipa="ˈɛltɐn",
        morphology={"gender": "pl", "pluralia_tantum": True},
        definition="parents",
        example=CardExample(de="Meine **Eltern** kommen.", en="My parents are coming."),
    )
    deutschland = Card(
        canonical_key="Deutschland|noun|n",
        lemma="Deutschland",
        pos="noun",
        ipa="/ˈdɔʏ̯tʃlant/",
        morphology={"gender": "n", "uncountable": True},
        definition="Germany",
        example=CardExample(
            de="**Deutschland** liegt in Europa.", en="Germany is in Europe."
        ),
    )
    schweiz = Card(
        canonical_key="Schweiz|noun|f",
        lemma="Schweiz",
        pos="noun",
        ipa="/ʃvaɪ̯ts/",
        morphology={"gender": "f", "uncountable": True},
        definition="Switzerland",
        example=CardExample(
            de="Die **Schweiz** hat Berge.", en="Switzerland has mountains."
        ),
    )

    assert export_apkg.card_display_word(arbeiter) == "der Arbeiter"
    assert export_apkg.card_display_word(deutsche) == "der Deutsche"
    assert export_apkg.card_display_word(eltern) == "die Eltern"
    assert export_apkg.card_display_word(deutschland) == "Deutschland"
    assert export_apkg.card_display_word(schweiz) == "die Schweiz"

    # Templates must NOT hardcode extra slashes around {{IPA}}
    assert "/{{IPA}}/" not in export_apkg._RECOG_QFMT
    assert "/{{IPA}}/" not in export_apkg._build_prod_afmt()

    # _build_note_fields normalizes bare IPA to /.../ without doubling already-delimited /.../ or [...]
    cards_map = {
        c.canonical_key: c for c in (arbeiter, deutsche, eltern, deutschland, schweiz)
    }
    f_arb = export_apkg._build_note_fields(
        OrderEntry(key=arbeiter.canonical_key, origin="core", freq_rank=1),
        1,
        arbeiter,
        cards_map,
        "",
        "[sound:w.mp3]",
        "[sound:s.mp3]",
    )
    f_deu = export_apkg._build_note_fields(
        OrderEntry(key=deutsche.canonical_key, origin="core", freq_rank=2),
        2,
        deutsche,
        cards_map,
        "",
        "[sound:w.mp3]",
        "[sound:s.mp3]",
    )
    f_elt = export_apkg._build_note_fields(
        OrderEntry(key=eltern.canonical_key, origin="core", freq_rank=3),
        3,
        eltern,
        cards_map,
        "",
        "[sound:w.mp3]",
        "[sound:s.mp3]",
    )
    assert f_arb[2] == "der Arbeiter"
    assert f_arb[4] == "/ˈʔaʁbaɪ̯tɐ/"
    assert f_deu[4] == "[ˈdɔʏ̯tʃɐ]"
    assert f_elt[4] == "/ˈɛltɐn/"


def test_anki_v1_1_three_lane_memory_hooks_schema_templates_and_preview(
    tmp_path: Path,
) -> None:
    import genanki

    # 1. Exact 26-field schema: indices 0..23 frozen, HookVivid=24, HookGender=25
    expected_fields = [
        "QueueID",
        "FreqRank",
        "Word",
        "WordSub",
        "IPA",
        "POS",
        "ProdPOS",
        "GenderClass",
        "Definition",
        "DisambigHint",
        "ExampleDE",
        "ExampleEN",
        "PrerequisiteFor",
        "PartsHTML",
        "StoryNum",
        "HookNum",
        "Story",
        "Mnemonic",
        "StorySource",
        "Conjugation",
        "WordAudio",
        "SentenceAudio",
        "MakeProd",
        "CanonicalKey",
        "HookVivid",
        "HookGender",
    ]
    assert [f["name"] for f in export_apkg.MODEL_FIELDS] == expected_fields

    schild = Card(
        canonical_key="Schild|noun|n",
        lemma="Schild",
        pos="noun",
        ipa="ʃɪlt",
        morphology={"gender": "n", "article": "das", "plural": "Schilder"},
        definition="sign, signboard",
        example=CardExample(
            de="Das **Schild** zeigt den Weg.", en="The sign shows the way."
        ),
        mnemonic="A roadside sign & post shields travelers from getting lost.",
        hook_vivid="A glowing neon highway sign clanks down like a visor & flashes EXIT.",
        hook_gender="Green metal signpost stamped das Schild (contrast der Schild = shield).",
    )
    schild_no_hooks = Card(
        canonical_key=schild.canonical_key,
        lemma=schild.lemma,
        pos=schild.pos,
        ipa=schild.ipa,
        morphology=dict(schild.morphology),
        definition=schild.definition,
        example=schild.example,
    )

    # Zero audio hash drift when adding/changing memory hooks
    assert export_apkg.resolve_card_audio_filename(
        schild, "word"
    ) == export_apkg.resolve_card_audio_filename(schild_no_hooks, "word")
    assert export_apkg.resolve_card_audio_filename(
        schild, "sent"
    ) == export_apkg.resolve_card_audio_filename(schild_no_hooks, "sent")

    cards_dir, order_path, audio_dir = _build_fixture_deck(
        tmp_path,
        extra_cards={"Schild|noun|n": schild},
        extra_entries=[OrderEntry(key="Schild|noun|n", origin="core", freq_rank=950)],
    )
    out_apkg = tmp_path / "v1_1.apkg"
    export_apkg.package_clean_apkg(
        cards_dir, order_path, out_apkg, audio_dir=audio_dir, require_audio=True
    )

    inspected = _inspect_apkg(out_apkg)
    model = inspected["model"]
    css = model["css"]
    tmpls = model["tmpls"]
    recog_q, recog_a = tmpls[0]["qfmt"], tmpls[0]["afmt"]
    prod_q, prod_a = tmpls[1]["qfmt"], tmpls[1]["afmt"]

    # Preserved v1.0 model ID and field ordinals
    expected_mid = export_apkg._stable_id(
        f"{export_apkg.DEFAULT_DECK_NAME} Swiss A2 Note"
    )
    assert int(model["id"]) == expected_mid
    assert [
        f["name"] for f in sorted(model["flds"], key=lambda x: x["ord"])
    ] == expected_fields

    # Preserved v1.0 note GUID
    by_key = {n["fields"]["CanonicalKey"]: n for n in inspected["notes"]}
    schild_note = by_key["Schild|noun|n"]
    assert schild_note["guid"] == genanki.guid_for(
        "anki-german-roots-first-v1", export_apkg.DEFAULT_DECK_NAME, "Schild|noun|n"
    )
    assert schild_note["fields"]["HookNum"] == "01"
    assert "&amp;" in schild_note["fields"]["Mnemonic"]
    assert "&amp;" in schild_note["fields"]["HookVivid"]
    assert schild_note["fields"]["HookGender"] == (
        "Green metal signpost stamped das Schild (contrast der Schild = shield)."
    )

    # Zero JS anywhere, zero hook spoilers on fronts
    for blob in (css, recog_q, recog_a, prod_q, prod_a):
        assert "<script" not in blob.lower()
    for front in (recog_q, prod_q):
        for tok in (
            "{{Mnemonic}}",
            "{{#Mnemonic}}",
            "{{HookVivid}}",
            "{{#HookVivid}}",
            "{{HookGender}}",
            "{{#HookGender}}",
        ):
            assert tok not in front

    # Pure CSS switches + Light/Night styling for all 3 lanes
    for var_name in (
        "--show-hook-grounded",
        "--show-hook-gender",
        "--show-hook-vivid",
    ):
        assert var_name in css
    assert ".sec-hook-grounded" in css
    assert ".sec-hook-gender" in css
    assert ".sec-hook-vivid" in css
    assert "hook-drawer" in css

    # Recognition AND Production backs both carry {{GenderClass}} on back-wrap so --dot tints GN Gender Anchor
    assert 'class="back-wrap {{GenderClass}}"' in recog_a
    assert "{{GenderClass}}" in prod_a
    for back in (recog_a, prod_a):
        assert "sec-hook-grounded" in back
        assert ">HK<" in back
        assert "sec-hook-gender" in back
        assert ">GN<" in back
        assert "Gender Anchor" in back
        assert "sec-hook-vivid" in back
        assert "<details" in back
        assert "<summary" in back
        assert ">VS<" in back
        assert "Vivid Scene" in back
        assert "{{HookVivid}}" in back
        assert "{{HookGender}}" in back

    # Spot-check HTML preview renders all 3 lanes on backs & keeps Production Front spoiler-free
    preview_path = export_apkg.render_preview_html(
        cards_dir,
        order_path,
        tmp_path / "preview.html",
        audio_dir=audio_dir,
        limit=20,
    )
    preview_html = preview_path.read_text(encoding="utf-8")
    assert "<script" not in preview_html.lower()
    assert "--show-hook-grounded" in preview_html
    assert "--show-hook-gender" in preview_html
    assert "--show-hook-vivid" in preview_html
    assert 'class="back-wrap gender-das"' in preview_html
    assert "Green metal signpost stamped das Schild" in preview_html
    assert '<details class="hook-drawer">' in preview_html
    assert (
        "A glowing neon highway sign clanks down like a visor &amp; flashes EXIT."
        in preview_html
    )
