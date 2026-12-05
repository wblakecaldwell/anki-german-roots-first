"""Offline unit tests for zero-slack release verifier (`verify.py`)."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from anki_german import export_apkg, verify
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
    load_order,
    save_cards,
    save_order,
    stamp_order_sign_off,
)


def _dummy_mp3_bytes(tag: str) -> bytes:
    header = b"ID3\x03\x00\x00\x00\x00\x00\x00" + tag.encode("utf-8")
    return header + (b"\xff\xfb\x90\x00" * 180)


def _build_fixture_deck(
    tmp_path: Path,
    *,
    signed: bool = True,
    extra_cards: dict[str, Card] | None = None,
    extra_entries: list[OrderEntry] | None = None,
) -> tuple[Path, Path, Path]:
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
            parts=[
                CardPart(text="ent-", role="affix", gloss="un-, out"),
                CardPart(
                    text="wickeln",
                    role="promotable",
                    ref="wickeln|verb|insep",
                    gloss="to wrap",
                ),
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

    for entry in entries:
        card = cards[entry.key]
        for kind in ("word", "sent"):
            fname = export_apkg.resolve_card_audio_filename(card, kind)
            if fname:
                (audio_dir / fname).write_bytes(_dummy_mp3_bytes(fname))

    return cards_dir, order_path, audio_dir


def _patch_apkg(
    apkg_path: Path,
    *,
    mutate_db: Callable[[sqlite3.Connection], None] | None = None,
    mutate_media: Callable[[dict[str, str]], None] | None = None,
    extra_zip_entries: dict[str, bytes] | None = None,
    drop_zip_entries: set[str] | None = None,
    override_zip_entries: dict[str, bytes] | None = None,
) -> None:
    """Mutate a built .apkg archive in place to deterministically test verifier failure gates."""
    with zipfile.ZipFile(apkg_path, "r") as zin:
        entries = {name: zin.read(name) for name in zin.namelist()}

    if mutate_db is not None and "collection.anki2" in entries:
        with tempfile.NamedTemporaryFile(suffix=".anki2", delete=False) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(entries["collection.anki2"])
        try:
            con = sqlite3.connect(tmp_path)
            mutate_db(con)
            con.commit()
            con.close()
            entries["collection.anki2"] = tmp_path.read_bytes()
        finally:
            tmp_path.unlink(missing_ok=True)

    if mutate_media is not None and "media" in entries:
        media_map = json.loads(entries["media"].decode("utf-8"))
        mutate_media(media_map)
        entries["media"] = json.dumps(media_map, ensure_ascii=False).encode("utf-8")

    if drop_zip_entries:
        for k in drop_zip_entries:
            entries.pop(k, None)
    if override_zip_entries:
        entries.update(override_zip_entries)
    if extra_zip_entries:
        entries.update(extra_zip_entries)

    with zipfile.ZipFile(apkg_path, "w", compression=zipfile.ZIP_STORED) as zout:
        for name, data in entries.items():
            ctype = (
                zipfile.ZIP_DEFLATED
                if name in {"collection.anki2", "media"}
                else zipfile.ZIP_STORED
            )
            zout.writestr(name, data, compress_type=ctype)


def _update_note_field(
    con: sqlite3.Connection,
    canonical_key: str,
    field_name: str,
    new_value: str,
) -> None:
    models = json.loads(con.execute("SELECT models FROM col").fetchone()[0])
    model = next(iter(models.values()))
    fnames = [f["name"] for f in sorted(model["flds"], key=lambda x: x["ord"])]
    idx = fnames.index(field_name)
    ckey_idx = fnames.index("CanonicalKey")
    for nid, flds in con.execute("SELECT id, flds FROM notes").fetchall():
        vals = flds.split("\x1f")
        if vals[ckey_idx] == canonical_key:
            vals[idx] = new_value
            con.execute(
                "UPDATE notes SET flds = ? WHERE id = ?", ("\x1f".join(vals), nid)
            )
            return
    raise KeyError(canonical_key)


def _package_clean(
    tmp_path: Path,
    *,
    signed: bool = True,
    extra_cards: dict[str, Card] | None = None,
    extra_entries: list[OrderEntry] | None = None,
) -> tuple[Path, Path, Path]:
    cards_dir, order_path, audio_dir = _build_fixture_deck(
        tmp_path,
        signed=signed,
        extra_cards=extra_cards,
        extra_entries=extra_entries,
    )
    apkg = tmp_path / "release.apkg"
    export_apkg.package_clean_apkg(
        cards_dir,
        order_path,
        apkg,
        audio_dir=audio_dir,
        require_audio=True,
        require_sign_off=signed,
    )
    return apkg, cards_dir, order_path


def _create_mini_wiktionary_db(db_path: Path) -> Path:
    import gzip

    from anki_german.wiktionary import build_index

    records = [
        {
            "word": "entwickeln",
            "lang_code": "de",
            "pos": "verb",
            "etymology_text": "From ent- + wickeln.",
            "senses": [{"glosses": ["to develop"]}],
        },
        {
            "word": "Mädchen",
            "lang_code": "de",
            "pos": "noun",
            "etymology_text": "Diminutive of Magd (maiden).",
            "senses": [{"glosses": ["girl"]}],
        },
        {
            "word": "einwickeln",
            "lang_code": "de",
            "pos": "verb",
            "etymology_text": "From ein- + wickeln.",
            "senses": [{"glosses": ["to wrap up"]}],
        },
        {
            "word": "wickeln",
            "lang_code": "de",
            "pos": "verb",
            "etymology_text": "",
            "senses": [{"glosses": ["to wrap"]}],
        },
        {
            "word": "wickle",
            "lang_code": "de",
            "pos": "verb",
            "senses": [
                {
                    "glosses": ["first-person singular present of wickeln"],
                    "form_of": [{"word": "wickeln"}],
                    "tags": ["form-of"],
                }
            ],
        },
    ]
    jsonl_gz = db_path.with_suffix(".jsonl.gz")
    with gzip.open(jsonl_gz, "wt", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    build_index(jsonl_gz, db_path)
    return db_path


def test_verify_release_passes_on_clean_signed_apkg_and_mini_wiktionary(
    tmp_path: Path,
) -> None:
    apkg, cards_dir, order_path = _package_clean(tmp_path)
    wiki_db = _create_mini_wiktionary_db(tmp_path / "wiktionary_v2.db")
    clean_repo = tmp_path / "repo"
    clean_repo.mkdir()
    (clean_repo / "README.md").write_text(
        "See https://github.com/wblakecaldwell/anki-german-roots-first\n",
        encoding="utf-8",
    )

    report = verify.verify_release(
        apkg,
        cards_dir=cards_dir,
        order_path=order_path,
        wiktionary_db=wiki_db,
        repo_root=clean_repo,
    )
    assert report.passed, f"Expected clean pass, got failures: {report.failures}"
    assert report.failures == []
    assert report.stats["notes"] == 9
    assert report.stats["cards"] == 17
    assert report.stats["unindexed_zip_entries"] == 0
    assert report.stats["prod_order_exact_match"] is True
    assert report.stats["recog_order_exact_match"] is True
    assert "apkg_mib" in report.stats


def test_verify_fails_on_missing_inputs_and_size_limit(tmp_path: Path) -> None:
    missing = verify.verify_release(
        tmp_path / "nope.apkg",
        cards_dir=tmp_path / "cards",
        order_path=tmp_path / "order.yaml",
    )
    assert not missing.passed
    assert any("Missing .apkg" in f for f in missing.failures)

    apkg, cards_dir, order_path = _package_clean(tmp_path)

    # Missing cards_dir / order_path MUST fail (no silent skip!)
    r_no_cards = verify.verify_release(
        apkg, cards_dir=tmp_path / "missing_cards", order_path=order_path
    )
    assert not r_no_cards.passed
    assert any("Card Source" in f or "cards_dir" in f for f in r_no_cards.failures)

    r_no_order = verify.verify_release(
        apkg, cards_dir=cards_dir, order_path=tmp_path / "missing_order.yaml"
    )
    assert not r_no_order.passed
    assert any("Deck Order" in f or "order_path" in f for f in r_no_order.failures)

    # Exceeding MiB limit fails with MiB label
    r_size = verify.verify_release(
        apkg, cards_dir=cards_dir, order_path=order_path, max_size_mib=0.0001
    )
    assert not r_size.passed
    assert any("MiB" in f for f in r_size.failures)


def test_verify_detects_zip_and_media_tampering(tmp_path: Path) -> None:
    # 1. Unindexed ZIP entry
    apkg, cards_dir, order_path = _package_clean(tmp_path / "unindexed")
    _patch_apkg(apkg, extra_zip_entries={"sneaky_extra.txt": b"junk"})
    rep = verify.verify_release(apkg, cards_dir=cards_dir, order_path=order_path)
    assert not rep.passed
    assert rep.stats["unindexed_zip_entries"] == 1
    assert any("unindexed ZIP" in f for f in rep.failures)

    # 2. Missing collection.anki2
    apkg2, cards2, order2 = _package_clean(tmp_path / "no_db")
    _patch_apkg(apkg2, drop_zip_entries={"collection.anki2"})
    rep2 = verify.verify_release(apkg2, cards_dir=cards2, order_path=order2)
    assert not rep2.passed
    assert any("collection.anki2" in f for f in rep2.failures)

    # 3. Missing media manifest
    apkg3, cards3, order3 = _package_clean(tmp_path / "no_media")
    _patch_apkg(apkg3, drop_zip_entries={"media"})
    rep3 = verify.verify_release(apkg3, cards_dir=cards3, order_path=order3)
    assert not rep3.passed
    assert any("media manifest" in f for f in rep3.failures)

    # 4. Small media <= 500B, missing manifest zip entry, and orphan media
    apkg4, cards4, order4 = _package_clean(tmp_path / "bad_media")
    _patch_apkg(
        apkg4,
        override_zip_entries={"0": b"tiny"},
        drop_zip_entries={"1"},
        mutate_media=lambda m: m.update({"999": "orphan.mp3"}),
        extra_zip_entries={"999": b"x" * 600},
    )
    rep4 = verify.verify_release(apkg4, cards_dir=cards4, order_path=order4)
    assert not rep4.passed
    assert any("missing from zip" in f for f in rep4.failures)
    assert any("<= 500 bytes" in f for f in rep4.failures)
    assert any("not referenced" in f for f in rep4.failures)


def test_verify_detects_production_cards_due_parity_and_sqlite_corruption(
    tmp_path: Path,
) -> None:
    # 1. Swap two Production cards' due values while leaving Recognition untouched!
    apkg, cards_dir, order_path = _package_clean(tmp_path / "prod_swap")

    def swap_prod_due(con: sqlite3.Connection) -> None:
        prod_rows = con.execute(
            "SELECT id, due FROM cards WHERE ord = 1 ORDER BY due ASC"
        ).fetchall()
        c1, d1 = prod_rows[0]
        c2, d2 = prod_rows[1]
        con.execute("UPDATE cards SET due = ? WHERE id = ?", (d2, c1))
        con.execute("UPDATE cards SET due = ? WHERE id = ?", (d1, c2))

    _patch_apkg(apkg, mutate_db=swap_prod_due)
    rep = verify.verify_release(apkg, cards_dir=cards_dir, order_path=order_path)
    assert not rep.passed
    assert rep.stats["prod_order_exact_match"] is False
    assert any("02 Production" in f for f in rep.failures)

    # 2. Revlog, dirty card state, duplicate GUID, non-sequential due, duplicate CanonicalKey
    apkg2, cards2, order2 = _package_clean(tmp_path / "dirty_sql")

    def corrupt_sql(con: sqlite3.Connection) -> None:
        con.execute("INSERT INTO revlog VALUES (1, 1, 0, 1, 1, 0, 2500, 1000, 0)")
        c0 = con.execute(
            "SELECT id FROM cards WHERE ord = 0 ORDER BY due ASC LIMIT 1"
        ).fetchone()[0]
        con.execute("UPDATE cards SET reps = 2, due = 999 WHERE id = ?", (c0,))
        nids = [
            r[0]
            for r in con.execute(
                "SELECT id FROM notes ORDER BY id ASC LIMIT 2"
            ).fetchall()
        ]
        g0 = con.execute("SELECT guid FROM notes WHERE id = ?", (nids[0],)).fetchone()[
            0
        ]
        con.execute("UPDATE notes SET guid = ? WHERE id = ?", (g0, nids[1]))
        _update_note_field(con, "doch|particle|", "CanonicalKey", "der|article|")
        _update_note_field(con, "Arbeit|noun|f", "QueueID", "0001")

    _patch_apkg(apkg2, mutate_db=corrupt_sql)
    rep2 = verify.verify_release(apkg2, cards_dir=cards2, order_path=order2)
    assert not rep2.passed
    joined = "\n".join(rep2.failures)
    assert "revlog" in joined
    assert "non-new scheduling" in joined
    assert "duplicate note GUIDs" in joined
    assert "not sequential" in joined
    assert "duplicate CanonicalKey" in joined
    assert "duplicate Field-0 QueueID" in joined


def test_verify_fails_on_order_sha256_tamper_and_unsigned_order(tmp_path: Path) -> None:
    apkg, cards_dir, order_path = _package_clean(tmp_path / "tamper")
    # Tamper with order.yaml after sign_off (flip origin or swap last two entries)
    manifest = load_order(order_path)
    manifest.order[-1], manifest.order[-2] = manifest.order[-2], manifest.order[-1]
    save_order(manifest, order_path, allow_overwrite=True)

    rep = verify.verify_release(apkg, cards_dir=cards_dir, order_path=order_path)
    assert not rep.passed
    assert any("order_sha256 mismatch" in f for f in rep.failures)

    # Unsigned order fails when require_sign_off=True (default)
    apkg_u, cards_u, order_u = _package_clean(tmp_path / "unsigned", signed=False)
    rep_u = verify.verify_release(apkg_u, cards_dir=cards_u, order_path=order_u)
    assert not rep_u.passed
    assert any("sign_off" in f for f in rep_u.failures)


def test_verify_catches_template_css_url_tag_and_dual_sep_audio_defects(
    tmp_path: Path,
) -> None:
    apkg, cards_dir, order_path = _package_clean(tmp_path / "meta")

    def break_meta(con: sqlite3.Connection) -> None:
        models_raw, decks_raw = con.execute("SELECT models, decks FROM col").fetchone()
        models: dict[str, Any] = json.loads(models_raw)
        decks: dict[str, Any] = json.loads(decks_raw)
        model = next(iter(models.values()))
        model["css"] += "\n.source-line { color: red; }\n.conj-table { width: 100%; }\n"
        model["tmpls"][1]["qfmt"] = model["tmpls"][1]["qfmt"].replace(
            "{{ProdPOS}}", "{{POS}} {{GenderClass}}"
        )
        model["tmpls"][1]["afmt"] = (
            model["tmpls"][1]["afmt"].replace("is-prereq", "")
            + "<div>{{ExampleEN}}</div>"
        )
        for d in decks.values():
            if d["name"] != "Default":
                stale_slug = "wblakecaldwell/" + "anki-german"
                d["desc"] = (
                    d["desc"]
                    .replace(
                        "wblakecaldwell/anki-german-roots-first",
                        stale_slug,
                    )
                    .replace("Google Books Ngrams", "Removed Source")
                )
        con.execute(
            "UPDATE col SET models = ?, decks = ?",
            (json.dumps(models), json.dumps(decks)),
        )
        # Strip cefr-* tag from Added Root and add quote-blanked tag
        con.execute(
            "UPDATE notes SET tags = ' origin-added_root pos-verb quote-blanked ' WHERE flds LIKE '%wickeln|verb|insep%'"
        )
        # Make umgehen|verb|sep share WordAudio with umgehen|verb|insep (REQ-AUDI-06)
        insep_audio = None
        for (flds,) in con.execute("SELECT flds FROM notes").fetchall():
            vals = flds.split("\x1f")
            if vals[23] == "umgehen|verb|insep":
                insep_audio = vals[20]
        assert insep_audio
        _update_note_field(con, "umgehen|verb|sep", "WordAudio", insep_audio)

    _patch_apkg(apkg, mutate_db=break_meta)
    rep = verify.verify_release(apkg, cards_dir=cards_dir, order_path=order_path)
    assert not rep.passed
    joined = "\n".join(rep.failures)
    assert "stale repository URL" in joined
    assert "Google Books Ngrams" in joined
    assert "source-line" in joined
    assert "prototype CSS" in joined
    assert "Production front" in joined
    assert "is-prereq" in joined
    assert "ExampleEN" in joined
    assert "cefr-" in joined
    assert "quote-blanked" in joined
    assert "Dual-separability" in joined


def test_verify_catches_example_de_bolding_orthography_gender_detached_and_cefr(
    tmp_path: Path,
) -> None:
    # 1. Entity unescape works cleanly (F19.3): &quot; + &amp; in ExampleDE passes!
    apkg_ent, cards_ent, order_ent = _package_clean(tmp_path / "entities")
    _patch_apkg(
        apkg_ent,
        mutate_db=lambda con: _update_note_field(
            con,
            "der|article|",
            "ExampleDE",
            "&quot;<b>Der</b> Mann &amp; ich gehen.&quot;",
        ),
    )
    rep_ent = verify.verify_release(apkg_ent, cards_dir=cards_ent, order_path=order_ent)
    assert rep_ent.passed, rep_ent.failures

    # 2. Zero-slack bolding, Swiss ss, detached prefix, CEFR, gender mismatch, control char
    apkg, cards_dir, order_path = _package_clean(tmp_path / "ex_defects")
    wiki_db = _create_mini_wiktionary_db(tmp_path / "wiki.db")

    def break_examples(con: sqlite3.Connection) -> None:
        # Partial-word bold (F07)
        _update_note_field(
            con, "Arbeiter|noun|m", "ExampleDE", "Der <b>Arbeit</b>er kommt heute."
        )
        # Detached separable prefix on non-separable verb (F06: wickeln -> einwickeln)
        _update_note_field(
            con,
            "wickeln|verb|insep",
            "ExampleDE",
            "Ich <b>wickle</b> das Geschenk ein.",
        )
        # Wrong separable bolding (F07: bolded unrelated word instead of prefix)
        _update_note_field(
            con,
            "umgehen|verb|sep",
            "ExampleDE",
            "Sie <b>geht</b> gut um mit <b>Stress</b>.",
        )
        # Swiss ss + CEFR word count overrun (>7 words for rank <= 500) + DEL char
        _update_note_field(
            con,
            "Arbeit|noun|f",
            "ExampleDE",
            "Die grosse <b>Arbeit</b> macht wirklich allen Menschen heute sehr viel Freude.\x7f",
        )
        # Noun gender mismatch (der on neuter Mädchen)
        _update_note_field(
            con, "Mädchen|noun|n", "ExampleDE", "Der <b>Mädchen</b> liest ein Buch."
        )

    _patch_apkg(apkg, mutate_db=break_examples)
    rep = verify.verify_release(
        apkg, cards_dir=cards_dir, order_path=order_path, wiktionary_db=wiki_db
    )
    assert not rep.passed
    joined = "\n".join(rep.failures)
    assert "partial" in joined.lower()
    assert "detached" in joined.lower() or "einwickeln" in joined
    assert "swiss" in joined.lower() or "ß" in joined
    assert "too_long" in joined or "word count" in joined.lower()
    assert "gender" in joined.lower()


def test_verify_catches_uk_spelling_idioms_pg_and_respects_guardrails(
    tmp_path: Path,
) -> None:
    # Guardrails MUST pass: F02b US-acceptable variants, F03b neutral historical/news words,
    # #2959 intentional dual-sense bolding, #2697 schnellen circumposition, subtype POS & English cognates
    guardrail_cards = {
        "Kino|noun|n": Card(
            canonical_key="Kino|noun|n",
            lemma="Kino",
            pos="noun",
            ipa="ˈkiːno",
            morphology={"gender": "n", "article": "das"},
            definition="movie theater, cinema",
            example=CardExample(
                de="Wir gehen im Herbst ins **Kino**.",
                en="We go to the cinema in autumn towards evening.",
            ),
        ),
        "Holocaust|noun|m": Card(
            canonical_key="Holocaust|noun|m",
            lemma="Holocaust",
            pos="noun",
            ipa="ˈhoːlokaʊ̯st",
            morphology={"gender": "m", "article": "der"},
            definition="the Holocaust",
            example=CardExample(
                de="Das Museum erinnert an den **Holocaust**.",
                en="The museum commemorates the Holocaust.",
            ),
        ),
        "sauer|adj|": Card(
            canonical_key="sauer|adj|",
            lemma="sauer",
            pos="adj",
            ipa="ˈzaʊ̯ɐ",
            definition="sour; angry",
            example=CardExample(
                de="Die Zitrone schmeckt **sauer**, und mein Chef ist heute **sauer**.",
                en="The lemon tastes sour, and my boss is angry today.",
            ),
        ),
        "Auto|noun|n": Card(
            canonical_key="Auto|noun|n",
            lemma="Auto",
            pos="noun",
            ipa="ˈaʊ̯to",
            morphology={"gender": "n", "article": "das"},
            definition="car",
            disambig_hint="automobile, passenger vehicle",
            example=CardExample(
                de="Das **Auto** steht vor dem Haus.",
                en="The car is parked in front of the house.",
            ),
        ),
        "schnellen|verb|insep": Card(
            canonical_key="schnellen|verb|insep",
            lemma="schnellen",
            pos="verb",
            ipa="ˈʃnɛlən",
            morphology={"separable": False, "present": {"er": "schnellt"}},
            definition="to dart, to shoot forward",
            example=CardExample(
                de="Die Katze **schnellt** plötzlich auf die Maus zu.",
                en="The cat suddenly darts toward the mouse.",
            ),
        ),
    }
    guardrail_entries = [
        OrderEntry(key="Kino|noun|n", origin="core", freq_rank=1700),
        OrderEntry(key="Holocaust|noun|m", origin="core", freq_rank=4700),
        OrderEntry(key="sauer|adj|", origin="core", freq_rank=2959),
        OrderEntry(key="Auto|noun|n", origin="core", freq_rank=1800),
        OrderEntry(key="schnellen|verb|insep", origin="core", freq_rank=2697),
    ]
    apkg_ok, cards_ok, order_ok = _package_clean(
        tmp_path / "guardrails",
        extra_cards=guardrail_cards,
        extra_entries=guardrail_entries,
    )
    rep_ok = verify.verify_release(apkg_ok, cards_dir=cards_ok, order_path=order_ok)
    assert rep_ok.passed, f"Guardrail cards must pass: {rep_ok.failures}"

    # Now inject confirmed F01 (UK spelling), F02a (UK idiom), F03a (PG), F05 (lowercase lang adj)
    apkg_bad, cards_bad, order_bad = _package_clean(tmp_path / "taste_bad")

    def inject_taste_bugs(con: sqlite3.Connection) -> None:
        _update_note_field(con, "Arbeit|noun|f", "Definition", "labour, defence")
        _update_note_field(
            con, "Arbeiter|noun|m", "ExampleEN", "He drives a lorry on the motorway."
        )
        _update_note_field(
            con, "doch|particle|", "ExampleEN", "That is total bullshit!"
        )
        _update_note_field(
            con, "der|article|", "ExampleDE", "Ich lerne <b>deutsch</b>."
        )

    _patch_apkg(apkg_bad, mutate_db=inject_taste_bugs)
    rep_bad = verify.verify_release(apkg_bad, cards_dir=cards_bad, order_path=order_bad)
    assert not rep_bad.passed
    joined = "\n".join(rep_bad.failures)
    assert "UK spelling" in joined
    assert "UK idiom" in joined
    assert "Classroom-Safe" in joined
    assert "language adjective" in joined.lower()


def test_verify_catches_story_parts_prereq_and_disambig_defects(tmp_path: Path) -> None:
    apkg, cards_dir, order_path = _package_clean(tmp_path / "content_defects")

    def break_content(con: sqlite3.Connection) -> None:
        # Empty Story + non-empty StorySource (F14)
        _update_note_field(con, "Arbeit|noun|f", "Story", "")
        _update_note_field(
            con, "Arbeit|noun|f", "StorySource", "From Old German arbeit."
        )
        # Excluded-Root empty Story (F09)
        _update_note_field(con, "Mädchen|noun|n", "Story", "")
        _update_note_field(con, "Mädchen|noun|n", "StorySource", "")
        # Story with Markdown + >2 sentences + PIE jargon + short quote (F11)
        _update_note_field(
            con,
            "entwickeln|verb|insep",
            "Story",
            "From *ent-* and Proto-Germanic roots. First sentence. Second sentence. Third sentence.",
        )
        _update_note_field(con, "entwickeln|verb|insep", "StorySource", "ver- (")
        # PartsHTML with blank gloss + prefix-right + raw grc: syntax (F09, F12)
        _update_note_field(
            con,
            "entwickeln|verb|insep",
            "PartsHTML",
            '<div class="parts-grid">'
            '<div class="part-cell"><div class="part-word">grc:δῆμος</div><div class="part-gloss mono"></div></div>'
            '<div class="part-cell"><div class="part-word">ent-</div><div class="part-gloss mono">prefix</div></div>'
            "</div>",
        )
        # PrerequisiteFor showing raw freq_rank instead of queue position (F13)
        _update_note_field(con, "Arbeit|noun|f", "PrerequisiteFor", "Arbeiter (#510)")
        # DisambigHint leaks: target compound, redundant bare POS, >48 chars, noun gender (F15, F16)
        _update_note_field(con, "umgehen|verb|sep", "DisambigHint", "verb")
        _update_note_field(
            con,
            "umgehen|verb|insep",
            "DisambigHint",
            "not: umgehenweise and this hint is definitely way longer than forty-eight characters",
        )
        _update_note_field(
            con, "Arbeit|noun|f", "DisambigHint", "die Arbeit (feminine)"
        )

    _patch_apkg(apkg, mutate_db=break_content)
    rep = verify.verify_release(apkg, cards_dir=cards_dir, order_path=order_path)
    assert not rep.passed
    joined = "\n".join(rep.failures)
    assert "StorySource" in joined
    assert "Excluded Root" in joined
    assert "Markdown" in joined
    assert "sentences" in joined
    assert "jargon" in joined.lower() or "Proto-Germanic" in joined
    assert "blank" in joined.lower()
    assert "prefix" in joined.lower()
    assert "Wiktionary" in joined or "grc:" in joined
    assert "PrerequisiteFor" in joined
    assert "DisambigHint" in joined


def test_verify_repo_hygiene_catches_stale_urls_and_forbidden_patterns(
    tmp_path: Path,
) -> None:
    import subprocess

    apkg, cards_dir, order_path = _package_clean(tmp_path / "hygiene")
    repo = tmp_path / "fake_repo"
    repo.mkdir()
    stale_slug = "wblakecaldwell/" + "anki-german"
    (repo / "README.md").write_text(
        f"Old link: https://github.com/{stale_slug}/releases/latest\n"
        "Secret token: FORBIDDEN_MARKER_XYZ\n",
        encoding="utf-8",
    )

    rep = verify.verify_release(
        apkg,
        cards_dir=cards_dir,
        order_path=order_path,
        repo_root=repo,
        forbidden_patterns=(r"FORBIDDEN_MARKER_XYZ",),
    )
    assert not rep.passed
    joined = "\n".join(rep.failures)
    assert "stale repository URL" in joined
    assert "FORBIDDEN_MARKER_XYZ" in joined

    # Also exercise git ls-files branch on an initialized git repo
    git_repo = tmp_path / "git_repo"
    git_repo.mkdir()
    subprocess.run(["git", "init"], cwd=git_repo, check=True, capture_output=True)
    (git_repo / "docs").mkdir()
    (git_repo / "docs" / "REQUIREMENTS.md").write_text(
        f"| `REQ-LIC-06` | Zero {stale_slug} URLs |\n",
        encoding="utf-8",
    )
    (git_repo / "clean.txt").write_text("clean content\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=git_repo, check=True, capture_output=True)
    rep_git = verify.verify_release(
        apkg, cards_dir=cards_dir, order_path=order_path, repo_root=git_repo
    )
    assert rep_git.passed, rep_git.failures


def test_verify_catches_html_balance_bolding_edges_and_wiktionary_quote_mismatch(
    tmp_path: Path,
) -> None:
    apkg, cards_dir, order_path = _package_clean(tmp_path / "edges")
    wiki_db = _create_mini_wiktionary_db(tmp_path / "wiki.db")

    def inject_edges(con: sqlite3.Connection) -> None:
        # Escaped HTML in ExampleDE
        _update_note_field(
            con, "der|article|", "ExampleDE", "&lt;b&gt;Der&lt;/b&gt; Tag."
        )
        # Nested/split bold + extra determiner bold on noun + duplicate sich + single lowercase letter
        _update_note_field(
            con,
            "Arbeiter|noun|m",
            "ExampleDE",
            "<b>der Arbeiter</b> geht a sich sich </b><b>",
        )
        # Unrelated extra bold on non-separable card + German PG word
        _update_note_field(
            con,
            "Arbeit|noun|f",
            "ExampleDE",
            "Die <b>Arbeit</b> und <b>Selbstmord</b>.",
        )
        # Separable verb with 3 bold spans
        _update_note_field(
            con,
            "umgehen|verb|sep",
            "ExampleDE",
            "Sie <b>geht</b> <b>gut</b> <b>um</b>.",
        )
        # Non-separable verb with no bold at all
        _update_note_field(
            con,
            "umgehen|verb|insep",
            "ExampleDE",
            "Wir umgehen den Stau.",
        )
        # Story > 40 words + Wiktionary quote mismatch
        long_story = " ".join(["word"] * 45) + "."
        _update_note_field(con, "entwickeln|verb|insep", "Story", long_story)
        _update_note_field(
            con, "entwickeln|verb|insep", "StorySource", "Completely fabricated quote."
        )
        # Unbalanced Conjugation + prototype class
        _update_note_field(
            con,
            "wickeln|verb|insep",
            "Conjugation",
            '<table class="conj-table"><tbody><tr><td>unclosed',
        )
        # Unbalanced PartsHTML + UK spelling in gloss
        _update_note_field(
            con,
            "Mädchen|noun|n",
            "PartsHTML",
            '<div class="parts-grid"><div class="part-cell"><div class="part-word">Magd</div>'
            '<div class="part-gloss mono">colour</div></div></span>',
        )
        # DisambigHint reverse-root leak & verbatim definition duplicate
        _update_note_field(con, "Arbeiter|noun|m", "DisambigHint", "not: Arbeit")
        _update_note_field(con, "Mädchen|noun|n", "DisambigHint", "girl")

    _patch_apkg(apkg, mutate_db=inject_edges)
    rep = verify.verify_release(
        apkg, cards_dir=cards_dir, order_path=order_path, wiktionary_db=wiki_db
    )
    assert not rep.passed
    joined = "\n".join(rep.failures)
    assert "escaped_html_in_example" in joined
    assert "unbalanced Conjugation" in joined
    assert "prototype CSS" in joined
    assert "40-word" in joined
    assert "not verified in Wiktionary" in joined
    assert "unbalanced HTML" in joined
    assert "UK spelling" in joined
    assert "reverse root" in joined
    assert "duplicates Definition" in joined


def test_verify_catches_structural_note_card_and_order_mismatches(
    tmp_path: Path,
) -> None:
    # 1. Missing note, extra card, empty required fields, wrong subdeck ord, topological inversion
    apkg, cards_dir, order_path = _package_clean(tmp_path / "struct")

    def break_struct(con: sqlite3.Connection) -> None:
        # Delete one note so Deck Order has a missing note and card counts mismatch
        nid_del = con.execute(
            "SELECT id FROM notes WHERE flds LIKE '%Mädchen|noun|n%'"
        ).fetchone()[0]
        con.execute("DELETE FROM notes WHERE id = ?", (nid_del,))
        # Empty out Word and WordAudio on one note
        _update_note_field(con, "doch|particle|", "Word", "")
        _update_note_field(con, "doch|particle|", "WordAudio", "")
        _update_note_field(con, "doch|particle|", "SentenceAudio", "")
        # Invert Recognition AND Production due between Arbeit (prereq) and Arbeiter (dep)
        n_arbeit = con.execute(
            "SELECT id FROM notes WHERE flds LIKE '%Arbeit|noun|f%'"
        ).fetchone()[0]
        n_arbeiter = con.execute(
            "SELECT id FROM notes WHERE flds LIKE '%Arbeiter|noun|m%'"
        ).fetchone()[0]
        for ord_ in (0, 1):
            d_a = con.execute(
                "SELECT due FROM cards WHERE nid = ? AND ord = ?", (n_arbeit, ord_)
            ).fetchone()[0]
            d_b = con.execute(
                "SELECT due FROM cards WHERE nid = ? AND ord = ?", (n_arbeiter, ord_)
            ).fetchone()[0]
            con.execute(
                "UPDATE cards SET due = ? WHERE nid = ? AND ord = ?",
                (d_b, n_arbeit, ord_),
            )
            con.execute(
                "UPDATE cards SET due = ? WHERE nid = ? AND ord = ?",
                (d_a, n_arbeiter, ord_),
            )

    _patch_apkg(apkg, mutate_db=break_struct)
    rep = verify.verify_release(apkg, cards_dir=cards_dir, order_path=order_path)
    assert not rep.passed
    joined = "\n".join(rep.failures)
    assert "empty Word" in joined
    assert "empty WordAudio" in joined
    assert "empty SentenceAudio" in joined
    assert "Missing 1 Deck Order notes" in joined
    assert "Card count mismatch" in joined
    assert "01 Recognition cards.due" in joined
    assert "02 Production cards.due" in joined

    # 2. Detached separable compound detected even WITHOUT wiktionary_db + bad HTML cases
    apkg2, cards2, order2 = _package_clean(tmp_path / "no_wiki_detached")
    _patch_apkg(
        apkg2,
        mutate_db=lambda con: (
            _update_note_field(
                con,
                "wickeln|verb|insep",
                "ExampleDE",
                "Ich <b>wickle</b> das Geschenk ein.",
            ),
            _update_note_field(
                con,
                "Arbeit|noun|f",
                "ExampleDE",
                "Die <b>Arbeit</b> <b>ist</b> gut.",
            ),
            _update_note_field(
                con,
                "umgehen|verb|sep",
                "ExampleDE",
                "Wir wollen das Problem <b>gehen</b>.",
            ),
            _update_note_field(
                con,
                "Arbeiter|noun|m",
                "ExampleDE",
                "Das <b>Arbeiter</b> arbeitet hart.",
            ),
            _update_note_field(
                con,
                "entwickeln|verb|insep",
                "PartsHTML",
                "",
            ),
        ),
    )
    rep2 = verify.verify_release(apkg2, cards_dir=cards2, order_path=order2)
    assert not rep2.passed
    joined2 = "\n".join(rep2.failures)
    assert "einwickeln" in joined2
    assert "non-target token" in joined2
    assert "without prefix" in joined2
    assert "article-gender mismatch" in joined2
    assert "PartsHTML is empty" in joined2


def test_verify_html_helpers_direct_edge_cases() -> None:
    assert verify._check_balanced_html("<div><b>ok</b><br/></div>") == (True, "ok")
    assert not verify._check_balanced_html("<div>a < b</div>")[0]
    assert not verify._check_balanced_html("<div>ok</div>>")[0]
    assert not verify._check_balanced_html("<div><span></div>")[0]
    assert not verify._check_balanced_html("<div><span>")[0]

    assert verify._check_example_de_html("<b>Gut</b>.") == (True, "ok")
    assert not verify._check_example_de_html("<i>Gut</i>")[0]
    assert not verify._check_example_de_html("<b><b>Gut</b></b>")[0]
    assert not verify._check_example_de_html("</b>Gut")[0]
    assert not verify._check_example_de_html("<b>Gut")[0]
    assert not verify._check_example_de_html("a < <b>Gut</b>")[0]
    assert not verify._check_example_de_html("<b>Gut</b> > b")[0]


def test_verify_example_de_and_story_false_positive_guardrails(tmp_path: Path) -> None:
    from anki_german.store import Card, CardExample, CardPart, CardStory, OrderEntry
    from anki_german.wiktionary import WiktionaryIndex, build_index

    entry = OrderEntry(key="x|noun|m", origin="core", freq_rank=200)

    # 1. Quantifier 'ein bisschen Ruhe' and measure noun 'eine Tasse Tee' are grammatical
    ruhe = Card(
        canonical_key="Ruhe|noun|f",
        lemma="Ruhe",
        pos="noun",
        ipa="ˈʁuːə",
        morphology={"gender": "f", "genitive": "Ruhe", "uncountable": True},
        definition="peace, quiet",
        example=CardExample(
            de="Ich brauche jetzt ein bisschen **Ruhe**.",
            en="I need a little peace now.",
        ),
    )
    assert (
        verify._verify_example_de(
            ruhe, entry, 200, "Ich brauche jetzt ein bisschen <b>Ruhe</b>.", None
        )
        == []
    )

    tee = Card(
        canonical_key="Tee|noun|m",
        lemma="Tee",
        pos="noun",
        ipa="teː",
        morphology={"gender": "m", "genitive": "Tees", "plural": "Tees"},
        definition="tea",
        example=CardExample(
            de="Ich trinke morgens gerne eine Tasse **Tee**.",
            en="I like to drink a cup of tea in the morning.",
        ),
    )
    assert (
        verify._verify_example_de(
            tee, entry, 200, "Ich trinke morgens gerne eine Tasse <b>Tee</b>.", None
        )
        == []
    )

    # 2. Adjectival noun with genitive == lemma + 's' (im Freien)
    freie = Card(
        canonical_key="Freie|noun|n",
        lemma="Freie",
        pos="noun",
        ipa="ˈfʁaɪ̯ə",
        morphology={"gender": "n", "genitive": "Freies", "uncountable": True},
        definition="outdoors",
        example=CardExample(
            de="Wir verbringen den ganzen Tag im **Freien**.",
            en="We spend the whole day outdoors.",
        ),
    )
    assert (
        verify._verify_example_de(
            freie, entry, 200, "Wir verbringen den ganzen Tag im <b>Freien</b>.", None
        )
        == []
    )

    # 3. Optional-reflexive verb bolding reflexive pronoun + correlative conjunctions
    beschweren = Card(
        canonical_key="beschweren|verb|insep",
        lemma="beschweren",
        pos="verb",
        ipa="bəˈʃveːʁən",
        morphology={"separable": False},
        definition="to complain",
        example=CardExample(
            de="Ich möchte **mich** über den Lärm **beschweren**.",
            en="I want to complain about the noise.",
        ),
    )
    assert (
        verify._verify_example_de(
            beschweren,
            entry,
            200,
            "Ich möchte <b>mich</b> über den Lärm <b>beschweren</b>.",
            None,
        )
        == []
    )

    sowohl = Card(
        canonical_key="sowohl|conj|",
        lemma="sowohl",
        pos="conj",
        ipa="zoˈvoːl",
        definition="both ... and",
        example=CardExample(
            de="Ich mag **sowohl** Tee **als auch** Kaffee.",
            en="I like both tea and coffee.",
        ),
    )
    assert (
        verify._verify_example_de(
            sowohl,
            entry,
            200,
            "Ich mag <b>sowohl</b> Tee <b>als auch</b> Kaffee.",
            None,
        )
        == []
    )

    # 4. Story sentence counter ignores ellipses ("the... the...")
    desto = Card(
        canonical_key="desto|conj|",
        lemma="desto",
        pos="conj",
        ipa="ˈdɛsto",
        definition="the (comparative)",
        example=CardExample(de="Je mehr, **desto** besser.", en="The more the better."),
        story=CardStory(
            text="Old contraction of 'des' and 'die'. Pairs with 'je' for the English \"the... the...\" comparative.",
            wiktionary_quote="contraction of des",
        ),
    )
    assert (
        verify._check_story_and_source(
            desto, desto.story.text, desto.story.wiktionary_quote, None
        )
        == []
    )

    # 5. StorySource verification normalizes curly quotes/macrons & Base word context
    import gzip

    kaikki_file = tmp_path / "mini.jsonl.gz"
    with gzip.open(kaikki_file, "wt", encoding="utf-8") as fh:
        fh.write(
            "\n".join(
                [
                    json.dumps(
                        {
                            "word": "entwickeln",
                            "lang_code": "de",
                            "pos": "verb",
                            "etymology_text": "From ent- (“un-”) + wickeln (“to wrap”).",
                            "senses": [{"glosses": ["to develop"]}],
                        }
                    ),
                    json.dumps(
                        {
                            "word": "Regel",
                            "lang_code": "de",
                            "pos": "noun",
                            "etymology_text": "From Middle High German rēgel.",
                            "senses": [{"glosses": ["rule; the norm"]}],
                        }
                    ),
                    json.dumps(
                        {
                            "word": "regeln",
                            "lang_code": "de",
                            "pos": "verb",
                            "etymology_text": "Regel + -en.",
                            "senses": [{"glosses": ["to regulate"]}],
                        }
                    ),
                ]
            )
            + "\n"
        )
    db_path = tmp_path / "mini.db"
    build_index(kaikki_file, db_path)
    with WiktionaryIndex(db_path) as wiki:
        entw = Card(
            canonical_key="entwickeln|verb|insep",
            lemma="entwickeln",
            pos="verb",
            ipa="ɛntˈvɪkl̩n",
            definition="to develop",
            example=CardExample(de="Wir **entwickeln** das.", en="We develop it."),
            story=CardStory(
                text="Combines ent- (un-) and wickeln (to wrap): literally unwrapping an idea.",
                wiktionary_quote='ent- ("un-") + wickeln ("to wrap")',
            ),
        )
        assert (
            verify._check_story_and_source(
                entw, entw.story.text, entw.story.wiktionary_quote, wiki
            )
            == []
        )
        regeln = Card(
            canonical_key="regeln|verb|insep",
            lemma="regeln",
            pos="verb",
            ipa="ˈʁeːɡl̩n",
            parts=[
                CardPart(
                    text="Regel", role="promotable", ref="Regel|noun|f", gloss="rule"
                ),
                CardPart(text="-en", role="affix"),
            ],
            definition="to regulate",
            example=CardExample(de="Wir **regeln** das.", en="We handle it."),
            story=CardStory(
                text="Built from Regel (rule): to bring something under clear rules.",
                wiktionary_quote="Base word Regel (rule; the norm)",
            ),
        )
        assert (
            verify._check_story_and_source(
                regeln, regeln.story.text, regeln.story.wiktionary_quote, wiki
            )
            == []
        )

    # 6. Hyphenated & accented lemmas (US-Dollar, Café, rot-grün) match full span
    for key, lemma, pos, ex_html in (
        ("US-Dollar|noun|m", "US-Dollar", "noun", "Das kostet fünf <b>US-Dollar</b>."),
        ("Café|noun|n", "Café", "noun", "Wir treffen uns im <b>Café</b>."),
        ("rot-grün|adj|", "rot-grün", "adj", "Die <b>rot-grüne</b> Ampel leuchtet."),
    ):
        c = Card(
            canonical_key=key,
            lemma=lemma,
            pos=pos,
            ipa="",
            morphology={"gender": key.split("|")[2]} if pos == "noun" else {},
            definition="test",
            example=CardExample(
                de=ex_html.replace("<b>", "**").replace("</b>", "**"), en="Test."
            ),
        )
        assert verify._verify_example_de(c, entry, 200, ex_html, None) == []


def test_verify_shares_gender_leak_and_politician_party_regexes_with_enrich() -> None:
    """verify.py imports gender-leak (incl. den|dem|des) and politician/party regexes directly from enrich.py."""
    from anki_german import enrich

    assert verify._NOUN_GENDER_LEAK_RE is enrich._GRAM_GENDER_RE
    assert verify._POLITICIAN_PARTY_RE is enrich._POLITICIAN_PARTY_RE

    noun_card = Card(
        canonical_key="Mann|noun|m",
        lemma="Mann",
        pos="noun",
        ipa="/man/",
        morphology={"gender": "m"},
        definition="man",
        example=CardExample(de="Der **Mann** liest.", en="The man reads."),
    )
    for leaky_hint in ("takes den accusative", "used with dem", "form of des"):
        errs = verify._check_disambig_hint(noun_card, leaky_hint, "man")
        assert any("gender" in e.lower() for e in errs), (
            f"Expected gender leak error for {leaky_hint!r}, got {errs}"
        )

    pol_errs_de = verify._check_taste_and_us_english(
        noun_card,
        {
            "Definition": "man",
            "Word": "der Mann",
            "ExampleDE": "Der **Mann** wählt die SPD.",
            "ExampleEN": "The man votes for the party.",
        },
    )
    assert any("Classroom-Safe" in e for e in pol_errs_de), pol_errs_de

    pol_errs_en = verify._check_taste_and_us_english(
        noun_card,
        {
            "Definition": "man",
            "Word": "der Mann",
            "ExampleDE": "Der **Mann** spricht heute.",
            "ExampleEN": "The man speaks about Merkel today.",
        },
    )
    assert any("Classroom-Safe" in e for e in pol_errs_en), pol_errs_en


def test_verify_three_lane_memory_hooks_telemetry_and_homograph_support(
    tmp_path: Path,
) -> None:
    see_m = Card(
        canonical_key="See|noun|m",
        lemma="See",
        pos="noun",
        ipa="zeː",
        morphology={"gender": "m", "article": "der", "plural": "Seen"},
        definition="lake",
        example=CardExample(
            de="Der **See** ist sehr tief.", en="The lake is very deep."
        ),
        mnemonic="A calm lake you can see across from shore to shore.",
        hook_vivid="A giant blue eyeball floats on an alpine lake whispering SEE.",
        hook_gender="Blue alpine lake: der See (contrast die See for the open ocean).",
    )
    see_f = Card(
        canonical_key="See|noun|f",
        lemma="See",
        pos="noun",
        ipa="zeː",
        morphology={"gender": "f", "article": "die", "plural": "Seen"},
        definition="sea, ocean",
        example=CardExample(
            de="Die **See** ist heute ruhig.", en="The sea is calm today."
        ),
        hook_gender="Red lighthouse facing the open ocean: die See (contrast der See = lake).",
    )
    apkg, cards_dir, order_path = _package_clean(
        tmp_path,
        extra_cards={"See|noun|m": see_m, "See|noun|f": see_f},
        extra_entries=[
            OrderEntry(key="See|noun|m", origin="core", freq_rank=920),
            OrderEntry(key="See|noun|f", origin="core", freq_rank=980),
        ],
    )
    report = verify.verify_release(apkg, cards_dir=cards_dir, order_path=order_path)
    assert report.passed, f"Expected clean pass, got: {report.failures}"

    # Fixture has entwickeln (mnemonic + story), Mädchen (story), See|m (all 3 hooks), See|f (hook_gender)
    # Total notes = 11: grounded_hooks=2, vivid_scenes=1, gender_anchors=2, any_hook_notes=3
    assert report.stats["grounded_hooks"] == 2
    assert report.stats["vivid_scenes"] == 1
    assert report.stats["gender_anchors"] == 2
    assert report.stats["any_hook_notes"] == 3
    assert report.stats["any_hook_pct"] == round(3 / 11 * 100.0, 2)
    # Notes with neither story nor any hook: 11 total - (entwickeln, Mädchen, See|m, See|f) = 7
    assert report.stats["neither_story_nor_hook_notes"] == 7


def test_verify_catches_three_lane_schema_template_css_and_content_regressions(
    tmp_path: Path,
) -> None:
    # 1. Schema mismatch + missing CSS switches + script tag + front spoiler + missing <details>
    apkg, cards_dir, order_path = _package_clean(tmp_path / "schema_tmpl")

    def break_model(con: sqlite3.Connection) -> None:
        models = json.loads(con.execute("SELECT models FROM col").fetchone()[0])
        model = next(iter(models.values()))
        # Drop HookGender from model fields (25 instead of 26)
        model["flds"] = [f for f in model["flds"] if f["name"] != "HookGender"]
        # Remove CSS toggle
        model["css"] = model["css"].replace("--show-hook-vivid", "--removed-var")
        # Inject front spoiler, <script>, and remove <details> from backs
        model["tmpls"][0]["qfmt"] += "{{HookGender}}"
        model["tmpls"][1]["qfmt"] += "{{Mnemonic}}<script>alert(1)</script>"
        model["tmpls"][0]["afmt"] = model["tmpls"][0]["afmt"].replace(
            "<details", "<div"
        )
        model["tmpls"][1]["afmt"] = model["tmpls"][1]["afmt"].replace(
            "{{HookVivid}}", ""
        )
        con.execute("UPDATE col SET models = ?", (json.dumps(models),))

    _patch_apkg(apkg, mutate_db=break_model)
    rep = verify.verify_release(apkg, cards_dir=cards_dir, order_path=order_path)
    assert not rep.passed
    assert any(
        "26" in f or "MODEL_FIELDS" in f or "field" in f.lower() for f in rep.failures
    )
    assert any("--show-hook-vivid" in f for f in rep.failures)
    assert any("<script" in f.lower() for f in rep.failures)
    assert any("HookGender" in f and "front" in f.lower() for f in rep.failures)
    assert any("Mnemonic" in f and "front" in f.lower() for f in rep.failures)
    assert any("<details" in f for f in rep.failures)
    assert any("HookVivid" in f and "back" in f.lower() for f in rep.failures)

    # 2. Content regressions in HookVivid, HookGender, Mnemonic (UK spelling, PG, fabricated etymology, wrong article)
    apkg2, cards2, order2 = _package_clean(tmp_path / "hook_content")

    def inject_bad_hooks(con: sqlite3.Connection) -> None:
        _update_note_field(
            con,
            "Arbeit|noun|f",
            "HookVivid",
            "A bright colour wheel spins on the factory floor.",
        )
        _update_note_field(
            con,
            "Arbeit|noun|f",
            "HookGender",
            "Picture der Arbeit stamped on a hard hat.",
        )
        _update_note_field(
            con,
            "Arbeiter|noun|m",
            "Mnemonic",
            "Arbeiter comes from Old High German arabeit.",
        )
        _update_note_field(
            con,
            "Mädchen|noun|n",
            "HookGender",
            "A bullshit sticker on das Mädchen.",
        )

    _patch_apkg(apkg2, mutate_db=inject_bad_hooks)
    rep2 = verify.verify_release(apkg2, cards_dir=cards2, order_path=order2)
    assert not rep2.passed
    assert any("HookVivid" in f and "UK spelling" in f for f in rep2.failures)
    assert any("HookGender" in f and "Arbeit|noun|f" in f for f in rep2.failures)
    assert any(
        "fabricated_etymology" in f and "Arbeiter|noun|m" in f for f in rep2.failures
    )
    assert any("HookGender" in f and "Classroom-Safe" in f for f in rep2.failures)
