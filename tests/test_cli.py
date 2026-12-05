"""Offline CLI tests for `anki-german inspect-order` and store CLI workflows."""

from __future__ import annotations

from pathlib import Path

from click.testing import CliRunner

from anki_german.cli import main
from anki_german.store import (
    ORDER_SCHEMA_VERSION,
    Card,
    CardExample,
    CardPart,
    DeckOrder,
    OrderEntry,
    OrderPolicy,
    OrderSignOff,
    OrderSummary,
    SchedulingOverrides,
    save_cards,
    save_order,
)


def _write_inspect_fixture(
    tmp_path: Path,
    *,
    violate_lead: bool = False,
    violate_a1: bool = False,
) -> tuple[Path, Path]:
    cards_dir = tmp_path / "deck" / "cards"
    order_path = tmp_path / "deck" / "order.yaml"

    cards: dict[str, Card] = {
        "der|article|": Card(
            canonical_key="der|article|",
            lemma="der",
            pos="article",
            ipa="deːɐ̯",
            definition="the",
            example=CardExample(de="**Der** Tag beginnt.", en="The day begins."),
        ),
        "Natur|noun|f": Card(
            canonical_key="Natur|noun|f",
            lemma="Natur",
            pos="noun",
            ipa="naˈtuːɐ̯",
            morphology={"gender": "f", "article": "die"},
            definition="nature",
            example=CardExample(de="Die **Natur** erwacht.", en="Nature awakens."),
        ),
        "wickeln|verb|insep": Card(
            canonical_key="wickeln|verb|insep",
            lemma="wickeln",
            pos="verb",
            ipa="ˈvɪkl̩n",
            morphology={"separable": False, "auxiliaries": ["haben"]},
            definition="to wrap, to wind",
            example=CardExample(
                de="Sie **wickelt** den Schal um.", en="She wraps the scarf."
            ),
        ),
    }

    nat_deps = [
        "natürlich",
        "Naturschutz",
        "Naturrecht",
        "Naturwissenschaft",
        "Naturkraft",
    ]
    for w in nat_deps:
        pos_tag = "adj" if w == "natürlich" else "noun"
        disamb = "" if pos_tag == "adj" else "f"
        key = f"{w}|{pos_tag}|{disamb}"
        cards[key] = Card(
            canonical_key=key,
            lemma=w,
            pos=pos_tag,
            ipa="na",
            morphology={"gender": "f", "article": "die"} if pos_tag == "noun" else {},
            parts=[
                CardPart(
                    text="Natur", role="promotable", ref="Natur|noun|f", gloss="nature"
                )
            ],
            definition=f"gloss for {w}",
            example=CardExample(de=f"Das ist **{w}**.", en=f"That is {w}."),
        )

    cards["entwickeln|verb|insep"] = Card(
        canonical_key="entwickeln|verb|insep",
        lemma="entwickeln",
        pos="verb",
        ipa="ɛntˈvɪkl̩n",
        parts=[
            CardPart(
                text="wickeln",
                role="promotable",
                ref="wickeln|verb|insep",
                gloss="to wrap",
            )
        ],
        definition="to develop",
        example=CardExample(
            de="Wir **entwickeln** eine Idee.", en="We develop an idea."
        ),
    )

    # Place entries with controllable policy (a1_floor=1, min_lead_time=3)
    entries = [
        OrderEntry(key="der|article|", origin="core", freq_rank=1),
        OrderEntry(key="Natur|noun|f", origin="pulled_forward", freq_rank=694),
        OrderEntry(
            key="wickeln|verb|insep",
            origin="added_root",
            freq_rank=None,
            lemma_rank=7840,
        ),
        OrderEntry(key="natürlich|adj|", origin="core", freq_rank=143),
        OrderEntry(key="Naturschutz|noun|f", origin="core", freq_rank=2100),
        OrderEntry(key="Naturrecht|noun|f", origin="core", freq_rank=2200),
        OrderEntry(key="Naturwissenschaft|noun|f", origin="core", freq_rank=2300),
        OrderEntry(key="Naturkraft|noun|f", origin="core", freq_rank=2400),
        OrderEntry(key="entwickeln|verb|insep", origin="core", freq_rank=679),
    ]
    if not violate_lead:
        # Insert filler core word so Natur (#2) -> natürlich (#5) has lead +3 >= 3
        cards["und|conj|"] = Card(
            canonical_key="und|conj|",
            lemma="und",
            pos="conj",
            ipa="ʊnt",
            definition="and",
            example=CardExample(de="Tag **und** Nacht.", en="Day and night."),
        )
        entries.insert(3, OrderEntry(key="und|conj|", origin="core", freq_rank=3))

    a1_floor = 2 if violate_a1 else 1
    manifest = DeckOrder(
        schema_version=ORDER_SCHEMA_VERSION,
        policy=OrderPolicy(
            a1_floor=a1_floor, min_lead_time=3, max_depth_early=2, max_depth_deck=3
        ),
        summary=OrderSummary(
            total_count=len(entries),
            core_count=sum(
                1 for e in entries if e.origin in {"core", "pulled_forward"}
            ),
            pulled_forward_count=1,
            added_root_count=1,
        ),
        sign_off=OrderSignOff(),
        scheduling_overrides=SchedulingOverrides(),
        order=entries,
    )
    save_cards(cards, cards_dir)
    save_order(manifest, order_path)
    return cards_dir, order_path


def test_cli_inspect_order_with_compounds_pass_and_overflow(tmp_path: Path) -> None:
    cards_dir, order_path = _write_inspect_fixture(tmp_path)
    runner = CliRunner()
    result = runner.invoke(
        main,
        [
            "inspect-order",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--with-compounds",
            "--width",
            "140",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "PASS (0 violations)" in result.output
    assert "die Natur" in result.output
    assert "wickeln" in result.output
    assert "~7,840" in result.output
    assert "+1 more" in result.output
    assert "entwickeln" in result.output


def test_cli_inspect_order_origin_filter(tmp_path: Path) -> None:
    cards_dir, order_path = _write_inspect_fixture(tmp_path)
    runner = CliRunner()
    result = runner.invoke(
        main,
        [
            "inspect-order",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--with-compounds",
            "--origin",
            "added_root",
            "--width",
            "140",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "wickeln" in result.output
    assert "die Natur" not in result.output


def test_cli_inspect_order_highlights_lead_time_and_a1_violations(
    tmp_path: Path,
) -> None:
    cards_dir, order_path = _write_inspect_fixture(
        tmp_path, violate_lead=True, violate_a1=True
    )
    runner = CliRunner()
    result = runner.invoke(
        main,
        [
            "inspect-order",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--with-compounds",
            "--violations-only",
            "--width",
            "140",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "FAIL" in result.output
    assert "✗" in result.output
    assert "die Natur" in result.output
    assert "wickeln" not in result.output


def test_cli_inspect_order_key_lineage_tree_and_missing_key(tmp_path: Path) -> None:
    cards_dir, order_path = _write_inspect_fixture(tmp_path)
    runner = CliRunner()

    ok_res = runner.invoke(
        main,
        [
            "inspect-order",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--key",
            "entwickeln|verb|insep",
            "--width",
            "120",
        ],
    )
    assert ok_res.exit_code == 0, ok_res.output
    assert "Root Lineage View" in ok_res.output
    assert "Prerequisites" in ok_res.output
    assert "wickeln" in ok_res.output

    root_res = runner.invoke(
        main,
        [
            "inspect-order",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--key",
            "Natur|noun|f",
            "--width",
            "120",
        ],
    )
    assert root_res.exit_code == 0, root_res.output
    assert "Dependent Compounds" in root_res.output
    assert "natürlich" in root_res.output

    missing_res = runner.invoke(
        main,
        [
            "inspect-order",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--key",
            "DoesNotExist|noun|m",
        ],
    )
    assert missing_res.exit_code == 1
    assert "not found" in missing_res.output.lower()


def test_cli_inspect_order_default_view_without_with_compounds(tmp_path: Path) -> None:
    cards_dir, order_path = _write_inspect_fixture(tmp_path)
    runner = CliRunner()
    result = runner.invoke(
        main,
        [
            "inspect-order",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--limit",
            "3",
            "--width",
            "120",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "der|article|" in result.output
    assert "Natur|noun|f" in result.output
    assert "wickeln|verb|insep" in result.output


def test_cli_package_apkg_and_verify_release_from_yaml(tmp_path: Path) -> None:
    from anki_german import export_apkg
    from anki_german.store import load_cards, load_order, stamp_order_sign_off

    cards_dir, order_path = _write_inspect_fixture(tmp_path)
    # Stamp sign-off so verify-release passes strictly by default
    manifest = stamp_order_sign_off(
        load_order(order_path),
        signed_off_by="maintainer",
        signed_off_at="2026-12-02T00:00:00Z",
    )
    save_order(manifest, order_path, allow_overwrite=True)

    # Fix wickeln example & present morphology so verify-release passes strictly
    cards = load_cards(cards_dir)
    cards["wickeln|verb|insep"].morphology["present"] = {"er": "wickelt"}
    cards["wickeln|verb|insep"].example = CardExample(
        de="Sie **wickelt** den Schal fest.", en="She wraps the scarf tightly."
    )
    save_cards(cards, cards_dir)

    audio_dir = tmp_path / "audio_cache"
    audio_dir.mkdir()
    for entry in manifest.order:
        card = cards[entry.key]
        for kind in ("word", "sent"):
            fname = export_apkg.resolve_card_audio_filename(card, kind)
            if fname:
                (audio_dir / fname).write_bytes(b"ID3" + (b"\xff\xfb\x90\x00" * 180))

    out_apkg = tmp_path / "out.apkg"
    preview_html = tmp_path / "preview.html"
    clean_repo = tmp_path / "repo"
    clean_repo.mkdir()
    (clean_repo / "README.md").write_text("Clean repo\n", encoding="utf-8")

    runner = CliRunner()
    pkg_res = runner.invoke(
        main,
        [
            "package-apkg",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--audio-dir",
            str(audio_dir),
            "-o",
            str(out_apkg),
            "--preview-html",
            str(preview_html),
            "--preview-count",
            "5",
        ],
    )
    assert pkg_res.exit_code == 0, pkg_res.output
    assert out_apkg.exists()
    assert preview_html.exists()
    assert "MiB" in pkg_res.output

    ver_res = runner.invoke(
        main,
        [
            "verify-release",
            str(out_apkg),
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--repo-root",
            str(clean_repo),
        ],
    )
    assert ver_res.exit_code == 0, ver_res.output
    assert "RELEASE VERIFICATION PASSED" in ver_res.output

    # Tampering with order.yaml must fail verify-release with exit_code == 1
    manifest.order[-1], manifest.order[-2] = manifest.order[-2], manifest.order[-1]
    save_order(manifest, order_path, allow_overwrite=True)
    bad_res = runner.invoke(
        main,
        [
            "verify-release",
            str(out_apkg),
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--repo-root",
            str(clean_repo),
        ],
    )
    assert bad_res.exit_code == 1
    assert "RELEASE VERIFICATION FAILED" in bad_res.output
    assert "order_sha256" in bad_res.output


def test_cli_generate_content_is_strictly_additive_into_card_source_yaml(
    tmp_path: Path, monkeypatch
) -> None:
    import json
    import sqlite3

    import anki_german.cli as cli_mod
    from anki_german.order import PlanBundle, PlannedItem
    from anki_german.store import load_cards, upsert_card

    cards_dir = tmp_path / "deck" / "cards"
    plan_path = tmp_path / "plan.json"
    wiki_path = tmp_path / "wiki.db"

    # Minimal empty Wiktionary sqlite schema so WiktionaryIndex opens cleanly offline
    con = sqlite3.connect(wiki_path)
    con.execute(
        "CREATE TABLE entries (id INTEGER PRIMARY KEY, word TEXT NOT NULL, word_lower TEXT NOT NULL, "
        "pos TEXT NOT NULL, etymology_text TEXT NOT NULL, etymology_templates TEXT NOT NULL, "
        "glosses TEXT NOT NULL, ipa TEXT NOT NULL, is_archaic INTEGER NOT NULL DEFAULT 0, "
        "is_inflection_only INTEGER NOT NULL DEFAULT 0, morph_json TEXT NOT NULL DEFAULT '{}', "
        "sense_tags TEXT NOT NULL DEFAULT '[]', all_sense_tags TEXT NOT NULL DEFAULT '[]', "
        "head_expansion TEXT NOT NULL DEFAULT '', has_clean_bundesdeutsch_sense INTEGER NOT NULL DEFAULT 1)"
    )
    con.execute(
        "CREATE TABLE form_of (form_exact TEXT NOT NULL, form_lower TEXT NOT NULL, lemma TEXT NOT NULL, "
        "pos TEXT NOT NULL, tags TEXT NOT NULL, is_archaic_or_dialectal INTEGER NOT NULL DEFAULT 0)"
    )
    con.commit()
    con.close()

    # Pre-seed an existing human-edited card for Haus|noun|n
    human_card = Card(
        canonical_key="Haus|noun|n",
        lemma="Haus",
        pos="noun",
        ipa="haʊ̯s",
        morphology={"gender": "n", "article": "das"},
        definition="home, cozy house (human edit)",
        disambig_hint="human curated hint",
        example=CardExample(de="Mein **Haus** ist warm.", en="My house is warm."),
        mnemonic="Human curated mnemonic",
    )
    upsert_card(human_card, cards_dir)

    # Plan has existing Haus|noun|n + missing reden|verb|insep + missing sprechen|verb|insep
    plan = PlanBundle(
        items=[
            PlannedItem(
                position=1,
                canonical_key="Haus|noun|n",
                lemma="Haus",
                pos="noun",
                disambiguator="n",
                origin="core",
                freq_rank=50,
                zipf=5.8,
                display_word="das Haus",
                tts_word="das Haus",
                word_sub="",
                ipa="haʊ̯s",
                glosses=["house"],
                morph={"gender": "n", "article": "das"},
                grammar_html="",
                etymology_text="",
                make_prod=True,
                kind="simple",
                template_name="",
            ),
            PlannedItem(
                position=2,
                canonical_key="reden|verb|insep",
                lemma="reden",
                pos="verb",
                disambiguator="insep",
                origin="core",
                freq_rank=200,
                zipf=5.2,
                display_word="reden",
                tts_word="reden",
                word_sub="",
                ipa="ˈʁeːdn̩",
                glosses=["to talk", "to speak"],
                morph={"separable": False, "present": {"wir": "reden"}},
                grammar_html="",
                etymology_text="",
                make_prod=True,
                kind="simple",
                template_name="",
            ),
            PlannedItem(
                position=3,
                canonical_key="sprechen|verb|insep",
                lemma="sprechen",
                pos="verb",
                disambiguator="insep",
                origin="core",
                freq_rank=210,
                zipf=5.1,
                display_word="sprechen",
                tts_word="sprechen",
                word_sub="",
                ipa="ˈʃpʁɛçn̩",
                glosses=["to speak", "to talk"],
                morph={"separable": False, "present": {"wir": "sprechen"}},
                grammar_html="",
                etymology_text="",
                make_prod=True,
                kind="simple",
                template_name="",
            ),
        ]
    )
    plan.save(plan_path)

    llm_calls: list[str] = []

    class _MockLLMRunner:
        def __init__(self, **kwargs) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args) -> None:
            pass

        def chat_json(self, messages, **kwargs) -> str:
            user_prompt = messages[-1]["content"]
            llm_calls.append(user_prompt)
            if "Shared English gloss" in user_prompt:
                return json.dumps(
                    {
                        "reden|verb|insep": "casual chat · not: sprechen",
                        "sprechen|verb|insep": "formal speech · not: reden",
                    }
                )
            if "lemma: reden" in user_prompt:
                return json.dumps(
                    {
                        "definition": "to speak, to talk",
                        "example_de": "Wir **reden** oft.",
                        "example_en": "We talk often.",
                        "word_sub_hint": "",
                        "story": "",
                        "mnemonic": "",
                        "story_source": "",
                    }
                )
            if "lemma: sprechen" in user_prompt:
                return json.dumps(
                    {
                        "definition": "to speak, to talk",
                        "example_de": "Wir **sprechen** klar.",
                        "example_en": "We speak clearly.",
                        "word_sub_hint": "",
                        "story": "",
                        "mnemonic": "",
                        "story_source": "",
                    }
                )
            raise AssertionError(f"Unexpected LLM prompt: {user_prompt}")

    monkeypatch.setattr(cli_mod, "LLMRunner", _MockLLMRunner)

    runner = CliRunner()
    result = runner.invoke(
        main,
        [
            "generate-content",
            "--plan",
            str(plan_path),
            "--wiktionary-db",
            str(wiki_path),
            "--cards-dir",
            str(cards_dir),
            "--concurrency",
            "1",
        ],
    )
    assert result.exit_code == 0, result.output

    # Verify Haus|noun|n was NEVER sent to LLM and human edits survived intact
    assert not any("lemma: Haus" in p for p in llm_calls)
    loaded = load_cards(cards_dir)
    assert loaded["Haus|noun|n"].definition == "home, cozy house (human edit)"
    assert loaded["Haus|noun|n"].mnemonic == "Human curated mnemonic"
    assert loaded["Haus|noun|n"].disambig_hint == "human curated hint"

    # Verify missing cards were written to their alphabetical shards (r.yaml and s.yaml)
    assert (cards_dir / "r.yaml").exists()
    assert (cards_dir / "s.yaml").exists()
    assert loaded["reden|verb|insep"].example.de == "Wir **reden** oft."
    assert loaded["reden|verb|insep"].disambig_hint == "casual chat · not: sprechen"
    assert loaded["sprechen|verb|insep"].disambig_hint == "formal speech · not: reden"


# ---------------------------------------------------------------------------
# Slice 6: Interactive Rich `anki-german regenerate <key>` (non-TTY/scripted)
# ---------------------------------------------------------------------------


def _seed_regenerate_card(tmp_path: Path) -> tuple[Path, Path, str]:
    from anki_german.store import CardStory

    cards_dir = tmp_path / "deck" / "cards"
    order_path = tmp_path / "deck" / "order.yaml"
    key = "notwendig|adj|"

    card = Card(
        canonical_key=key,
        lemma="notwendig",
        pos="adj",
        ipa="ˈnoːtˌvɛndɪç",
        parts=[
            CardPart(text="Not", role="promotable", ref="Not|noun|f", gloss="need"),
            CardPart(
                text="wendig", role="excluded", reason="low_freq", gloss="turning away"
            ),
        ],
        definition="necessary, essential",
        disambig_hint="formal · not: nötig",
        example=CardExample(
            de="Ein Pass ist für die Reise **notwendig**.",
            en="A passport is necessary for the trip.",
        ),
        story=CardStory(
            text="Combines Not (need) and wendig (turning away), originally what averts a crisis.",
            wiktionary_quote="necessary to avert the distress",
        ),
        mnemonic="Stay agile (wendig) in a time of need (Not).",
        hook_vivid="Picture turning away a storm of distress in one agile leap.",
    )
    save_cards({key: card}, cards_dir, write_all_shards=False)

    manifest = DeckOrder(
        schema_version=ORDER_SCHEMA_VERSION,
        policy=OrderPolicy(),
        summary=OrderSummary(
            total_count=1, core_count=1, pulled_forward_count=0, added_root_count=0
        ),
        sign_off=OrderSignOff(),
        scheduling_overrides=SchedulingOverrides(),
        order=[OrderEntry(key=key, origin="core", freq_rank=754)],
    )
    save_order(manifest, order_path)
    return cards_dir, order_path, key


def _make_fake_regen_runner(batches: list[list[dict[str, str]]]):
    import json

    flat_replies = [json.dumps(item) for batch in batches for item in batch]

    calls_log: list[dict] = []

    class _FakeRegenLLMRunner:
        calls = calls_log

        def __init__(self, **kwargs) -> None:
            self.model = kwargs.get("model", "gemma-4-31b-it")

        def __enter__(self):
            return self

        def __exit__(self, *args) -> None:
            pass

        def chat_json(self, messages, **kwargs) -> str:
            _FakeRegenLLMRunner.calls.append(
                {"messages": list(messages), "temperature": kwargs.get("temperature")}
            )
            return flat_replies.pop(0)

    return _FakeRegenLLMRunner


def test_cli_regenerate_responsive_layouts_and_keep_or_quit(
    tmp_path: Path, monkeypatch
) -> None:
    import anki_german.cli as cli_mod
    from anki_german.store import load_cards

    cards_dir, order_path, key = _seed_regenerate_card(tmp_path)
    batch = [
        {
            "definition": "necessary, required",
            "example_de": "Viel Erfahrung ist **notwendig**.",
            "example_en": "A lot of experience is necessary.",
            "word_sub_hint": "",
            "story": "Combines Not (need) and wendig (turning away) to avert distress.",
            "mnemonic": "Urgent need (Not).",
            "story_source": "necessary to avert the distress",
        },
        {
            "definition": "essential, unavoidable",
            "example_de": "Gute Planung ist **notwendig**.",
            "example_en": "Good planning is essential.",
            "word_sub_hint": "",
            "story": "Built from Not (distress) and wendig (turning away) to avert trouble.",
            "mnemonic": "",
            "story_source": "necessary to avert the distress",
        },
        {
            "definition": "necessary, indispensable",
            "example_de": "Eine Antwort ist jetzt **notwendig**.",
            "example_en": "An answer is necessary now.",
            "word_sub_hint": "",
            "story": "From Not (need) and wendig (turning away) for urgent action.",
            "mnemonic": "Turn away distress.",
            "story_source": "necessary to avert the distress",
        },
    ]

    # Wide terminal (>= 110 cols) -> grid-2x2, press 'k' to keep unchanged
    monkeypatch.setattr(cli_mod, "LLMRunner", _make_fake_regen_runner([batch]))
    runner = CliRunner()
    wide_res = runner.invoke(
        main,
        [
            "regenerate",
            key,
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--width",
            "130",
        ],
        input="k\n",
    )
    assert wide_res.exit_code == 0, wide_res.output
    assert "layout=grid-2x2" in wide_res.output
    assert load_cards(cards_dir)[key].definition == "necessary, essential"

    # Narrow terminal (< 110 cols) -> top-banner, press 'q' to quit without saving
    monkeypatch.setattr(cli_mod, "LLMRunner", _make_fake_regen_runner([batch]))
    narrow_res = runner.invoke(
        main,
        [
            "regenerate",
            key,
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--width",
            "90",
        ],
        input="q\n",
    )
    assert narrow_res.exit_code == 0, narrow_res.output
    assert "layout=top-banner" in narrow_res.output
    assert load_cards(cards_dir)[key].definition == "necessary, essential"


def test_cli_regenerate_whole_card_pick_reject_then_more_and_approve(
    tmp_path: Path, monkeypatch
) -> None:
    import anki_german.cli as cli_mod
    from anki_german.store import load_cards

    cards_dir, order_path, key = _seed_regenerate_card(tmp_path)
    batch1 = [
        {
            "definition": "necessary, required",
            "example_de": "Viel Erfahrung ist **notwendig**.",
            "example_en": "A lot of experience is necessary.",
            "word_sub_hint": "",
            "story": "Combines Not (need) and wendig (turning away) to avert distress.",
            "mnemonic": "Urgent need (Not).",
            "story_source": "necessary to avert the distress",
        },
        {
            "definition": "essential, unavoidable",
            "example_de": "Gute Planung ist **notwendig**.",
            "example_en": "Good planning is essential.",
            "word_sub_hint": "",
            "story": "Built from Not (distress) and wendig (turning away) to avert trouble.",
            "mnemonic": "",
            "story_source": "necessary to avert the distress",
        },
        {
            "definition": "necessary, indispensable",
            "example_de": "Eine Antwort ist jetzt **notwendig**.",
            "example_en": "An answer is necessary now.",
            "word_sub_hint": "",
            "story": "From Not (need) and wendig (turning away) for urgent action.",
            "mnemonic": "Turn away distress.",
            "story_source": "necessary to avert the distress",
        },
    ]
    batch2 = [
        {
            "definition": "essential, vital",
            "example_de": "Wasser ist für alle **notwendig**.",
            "example_en": "Water is essential for everyone.",
            "word_sub_hint": "",
            "story": "Pairs Not (need) with wendig (turning away) to avert a crisis.",
            "mnemonic": "Without water you face Not (distress).",
            "story_source": "necessary to avert the distress",
        },
        {
            "definition": "necessary, needed",
            "example_de": "Kleine Änderungen sind **notwendig**.",
            "example_en": "Small changes are necessary.",
            "word_sub_hint": "",
            "story": "Built from Not (distress) and wendig (turning away) for urgent needs.",
            "mnemonic": "",
            "story_source": "necessary to avert the distress",
        },
        {
            "definition": "necessary, required",
            "example_de": "Eine Karte ist **notwendig**.",
            "example_en": "A ticket is necessary.",
            "word_sub_hint": "",
            "story": "Combines Not (need) and wendig (turning away) for essential action.",
            "mnemonic": "",
            "story_source": "necessary to avert the distress",
        },
    ]

    fake_cls = _make_fake_regen_runner([batch1, batch2])
    monkeypatch.setattr(cli_mod, "LLMRunner", fake_cls)

    # Pick #1 -> decline preview ('n') -> press 'm' for Batch 2 -> pick #1 -> approve ('y')
    runner = CliRunner()
    res = runner.invoke(
        main,
        [
            "regenerate",
            key,
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--width",
            "120",
        ],
        input="1\nn\nm\n1\ny\n",
    )
    assert res.exit_code == 0, res.output
    assert "Preview & Approve Before Writing" in res.output
    assert "Batch 2" in res.output
    assert "sentence MP3 hash invalidated" in res.output

    updated = load_cards(cards_dir)[key]
    assert updated.definition == "essential, vital"
    assert updated.example.de == "Wasser ist für alle **notwendig**."
    assert updated.example.en == "Water is essential for everyone."
    assert updated.story is not None
    assert "Pairs Not" in updated.story.text
    # Existing Memory Hooks MUST survive full-candidate replacement untouched
    assert updated.mnemonic == "Stay agile (wendig) in a time of need (Not)."
    assert (
        updated.hook_vivid
        == "Picture turning away a storm of distress in one agile leap."
    )
    assert f"anki-german generate-mnemonics --keys {key}" in res.output
    # Batch 2 calls must have increased temperature vs Batch 1
    assert fake_cls.calls[3]["temperature"] > fake_cls.calls[0]["temperature"]


def test_cli_regenerate_coupled_cherry_pick_keeps_example_and_story_atomic(
    tmp_path: Path, monkeypatch
) -> None:
    import anki_german.cli as cli_mod
    from anki_german.store import load_cards

    cards_dir, order_path, key = _seed_regenerate_card(tmp_path)
    batch = [
        {
            "definition": "necessary, required",
            "example_de": "Viel Erfahrung ist **notwendig**.",
            "example_en": "A lot of experience is necessary.",
            "word_sub_hint": "",
            "story": "CAND1 STORY: Built from Not (need) and wendig (turning away) to avert distress.",
            "story_source": "necessary to avert the distress",
        },
        {
            "definition": "essential, unavoidable",
            "example_de": "Gute Planung ist **notwendig**.",
            "example_en": "Good planning is essential.",
            "word_sub_hint": "",
            "story": "CAND2 STORY: Combines Not (distress) and wendig (turning away) to avert trouble.",
            "story_source": "necessary to avert the distress",
        },
        {
            "definition": "necessary, indispensable",
            "example_de": "Eine Antwort ist jetzt **notwendig**.",
            "example_en": "An answer is necessary now.",
            "word_sub_hint": "",
            "story": "CAND3 STORY: From Not (need) and wendig (turning away) to avert urgent distress.",
            "story_source": "necessary to avert the distress",
        },
    ]

    monkeypatch.setattr(cli_mod, "LLMRunner", _make_fake_regen_runner([batch]))
    runner = CliRunner()
    # Cherry-pick (4 groups, no mnemonic prompt): definition=1, example(de+en)=0
    # (keeps current -> audio unchanged!), story(text+quote)=2, disambig_hint=0 -> approve 'y'
    res = runner.invoke(
        main,
        [
            "regenerate",
            key,
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--width",
            "120",
        ],
        input="c\n1\n0\n2\n0\ny\n",
    )
    assert res.exit_code == 0, res.output
    assert "German text unchanged" in res.output
    assert "  mnemonic [" not in res.output
    assert f"anki-german generate-mnemonics --keys {key}" in res.output

    updated = load_cards(cards_dir)[key]
    assert updated.definition == "necessary, required"
    # Example stayed atomically coupled to Current (#0)
    assert updated.example.de == "Ein Pass ist für die Reise **notwendig**."
    assert updated.example.en == "A passport is necessary for the trip."
    # Story moved atomically from Candidate #2
    assert updated.story is not None
    assert updated.story.text.startswith("CAND2 STORY")
    assert updated.story.wiktionary_quote == "necessary to avert the distress"
    # Memory Hooks preserved untouched from original card
    assert updated.mnemonic == "Stay agile (wendig) in a time of need (Not)."
    assert (
        updated.hook_vivid
        == "Picture turning away a storm of distress in one agile leap."
    )
    assert updated.disambig_hint == "formal · not: nötig"


def test_cli_regenerate_preserves_all_three_memory_hook_lanes_for_noun(
    tmp_path: Path, monkeypatch
) -> None:
    import anki_german.cli as cli_mod
    from anki_german.regenerate import (
        RegenCandidate,
        apply_candidate_to_card,
        compose_cherry_pick,
    )
    from anki_german.store import load_cards

    cards_dir = tmp_path / "deck" / "cards"
    order_path = tmp_path / "deck" / "order.yaml"
    key = "Treppe|noun|f"

    orig = Card(
        canonical_key=key,
        lemma="Treppe",
        pos="noun",
        ipa="ˈtʁɛpə",
        morphology={"gender": "f", "article": "die", "plural": "Treppen"},
        definition="stairs, staircase",
        example=CardExample(
            de="Ich gehe die **Treppe** hoch.",
            en="I am walking up the stairs.",
        ),
        mnemonic="Trip up the steps — Treppe sounds like step and trip.",
        hook_vivid="A troupe of tap dancers races up a spiral staircase.",
        hook_gender="Imagine die Treppe ending in -e like most feminine nouns.",
    )
    save_cards({key: orig}, cards_dir, write_all_shards=False)
    save_order(
        DeckOrder(
            schema_version=ORDER_SCHEMA_VERSION,
            policy=OrderPolicy(),
            summary=OrderSummary(
                total_count=1, core_count=1, pulled_forward_count=0, added_root_count=0
            ),
            sign_off=OrderSignOff(),
            scheduling_overrides=SchedulingOverrides(),
            order=[OrderEntry(key=key, origin="core", freq_rank=1200)],
        ),
        order_path,
    )

    # Direct unit seam: apply_candidate_to_card and compose_cherry_pick preserve all 3 hooks
    cand_with_stale_hook = RegenCandidate(
        label="1: CANDIDATE [1]",
        definition="stairway, flight of stairs",
        example=CardExample(
            de="Die **Treppe** ist sehr steil.",
            en="The staircase is very steep.",
        ),
        story=None,
        mnemonic="SHOULD NEVER OVERWRITE",
        disambig_hint=None,
        qa_badges=(),
    )
    direct = apply_candidate_to_card(orig, cand_with_stale_hook)
    assert direct.mnemonic == orig.mnemonic
    assert direct.hook_vivid == orig.hook_vivid
    assert direct.hook_gender == orig.hook_gender

    cur_cand = RegenCandidate(
        label="0: CURRENT",
        definition=orig.definition,
        example=orig.example,
        story=orig.story,
        mnemonic=orig.mnemonic,
        disambig_hint=orig.disambig_hint,
        qa_badges=(),
    )
    merged, origins = compose_cherry_pick(
        [cur_cand, cand_with_stale_hook],
        def_src=1,
        example_src=0,
        story_src=0,
        hint_src=0,
    )
    assert "mnemonic" not in origins
    assert merged.mnemonic == orig.mnemonic

    # Full CLI round-trip: pick candidate #1 and approve
    batch = [
        {
            "definition": "stairway, steps",
            "example_de": "Die **Treppe** führt in den Garten.",
            "example_en": "The stairs lead into the garden.",
            "word_sub_hint": "",
            "story": "",
            "story_source": "",
        },
        {
            "definition": "staircase, steps",
            "example_de": "Wir laufen die **Treppe** hinunter.",
            "example_en": "We walk down the stairs.",
            "word_sub_hint": "",
            "story": "",
            "story_source": "",
        },
        {
            "definition": "flight of stairs",
            "example_de": "Die **Treppe** ist frisch geputzt.",
            "example_en": "The staircase is freshly cleaned.",
            "word_sub_hint": "",
            "story": "",
            "story_source": "",
        },
    ]
    monkeypatch.setattr(cli_mod, "LLMRunner", _make_fake_regen_runner([batch]))
    res = CliRunner().invoke(
        main,
        [
            "regenerate",
            key,
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--width",
            "120",
        ],
        input="1\ny\n",
    )
    assert res.exit_code == 0, res.output
    assert f"anki-german generate-mnemonics --keys {key}" in res.output

    saved = load_cards(cards_dir)[key]
    assert saved.definition == "stairway, steps"
    assert saved.example.de == "Die **Treppe** führt in den Garten."
    assert saved.mnemonic == orig.mnemonic
    assert saved.hook_vivid == orig.hook_vivid
    assert saved.hook_gender == orig.hook_gender

    # Cherry-pick round-trip on the same noun card preserves all 3 hooks too
    monkeypatch.setattr(cli_mod, "LLMRunner", _make_fake_regen_runner([batch]))
    res2 = CliRunner().invoke(
        main,
        [
            "regenerate",
            key,
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--width",
            "120",
        ],
        input="c\n2\n0\n0\n0\ny\n",
    )
    assert res2.exit_code == 0, res2.output
    saved2 = load_cards(cards_dir)[key]
    assert saved2.definition == "staircase, steps"
    assert saved2.example.de == "Die **Treppe** führt in den Garten."
    assert saved2.mnemonic == orig.mnemonic
    assert saved2.hook_vivid == orig.hook_vivid
    assert saved2.hook_gender == orig.hook_gender


def test_cli_regenerate_missing_key_exits_nonzero(tmp_path: Path) -> None:
    cards_dir, order_path, _ = _seed_regenerate_card(tmp_path)
    runner = CliRunner()
    res = runner.invoke(
        main,
        [
            "regenerate",
            "Missing|noun|m",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
        ],
    )
    assert res.exit_code == 1
    assert "not found" in res.output.lower()


# ---------------------------------------------------------------------------
# Slice 7: `anki-german verify-pr <PR#>` CLI command
# ---------------------------------------------------------------------------


def test_cli_verify_pr_help_and_options() -> None:
    runner = CliRunner()
    res = runner.invoke(main, ["verify-pr", "--help"])
    assert res.exit_code == 0, res.output
    assert "--allow-code-changes" in res.output
    assert "--dry-run" in res.output
    assert "--repo" in res.output
    assert "--cards-dir" in res.output
    assert "--order" in res.output


def test_cli_verify_pr_exit_codes_for_pass_fail_and_untrusted_code(
    tmp_path: Path, monkeypatch
) -> None:
    import anki_german.cli as cli_mod
    from anki_german.verify_pr import (
        PRClassification,
        PRMetadata,
        UntrustedCodeChangesError,
        VerifyPRReport,
    )

    cards_dir, order_path = _write_inspect_fixture(tmp_path)
    captured: list[dict] = []

    def _make_report(*, passed: bool, dry_run: bool) -> VerifyPRReport:
        pr = PRMetadata(
            pr_number=42,
            title="Test PR",
            head_sha="abcdef1234567890",
            base_ref="main",
            base_sha="0000000000000000",
            head_ref="feat/test",
            url="https://github.com/wblakecaldwell/anki-german-roots-first/pull/42",
            repo="wblakecaldwell/anki-german-roots-first",
            changed_files=("README.md",),
        )
        cls = PRClassification(
            tier=0,
            tier_label="Tier 0 — Offline Only",
            changed_files=("README.md",),
            card_diffs=(),
            audio_clips=(),
            run_audio_smoke=False,
            run_enrich_smoke=False,
            requires_code_approval=False,
            pipeline_code_files=(),
        )
        return VerifyPRReport(
            pr=pr,
            classification=cls,
            verified_at="2026-12-03T17:00:00Z",
            deck_valid=passed,
            deck_errors=() if passed else ("sample error",),
            pytest_passed=passed,
            pytest_summary="322 passed" if passed else "1 failed",
            asr_rows=(),
            enrich_rows=(),
            passed=passed,
            status_state="success" if passed else "failure",
            status_description="PASS" if passed else "FAIL",
            dry_run=dry_run,
        )

    runner = CliRunner()

    # 1. Pass with --dry-run -> exit 0
    def fake_pass(pr_number: int, **kwargs):
        captured.append({"pr_number": pr_number, **kwargs})
        return _make_report(passed=True, dry_run=bool(kwargs.get("dry_run")))

    monkeypatch.setattr(cli_mod, "run_verify_pr", fake_pass)
    ok_res = runner.invoke(
        main,
        [
            "verify-pr",
            "42",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--dry-run",
        ],
    )
    assert ok_res.exit_code == 0, ok_res.output
    assert captured[-1]["pr_number"] == 42
    assert captured[-1]["dry_run"] is True
    assert captured[-1]["allow_code_changes"] is False

    # 2. Failed verification -> exit 1
    monkeypatch.setattr(
        cli_mod,
        "run_verify_pr",
        lambda pr_number, **kwargs: _make_report(passed=False, dry_run=False),
    )
    fail_res = runner.invoke(
        main,
        [
            "verify-pr",
            "42",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
        ],
    )
    assert fail_res.exit_code == 1

    # 3. Untrusted Tier 2 pipeline code without --allow-code-changes -> exit 2
    def fake_untrusted(pr_number: int, **kwargs):
        raise UntrustedCodeChangesError(
            "Refusing untrusted code; pass --allow-code-changes"
        )

    monkeypatch.setattr(cli_mod, "run_verify_pr", fake_untrusted)
    refused_res = runner.invoke(
        main,
        [
            "verify-pr",
            "42",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
        ],
    )
    assert refused_res.exit_code == 2
    assert "--allow-code-changes" in refused_res.output

    # 4. Checkout mismatch (HEAD != pr.head_sha or dirty tracked tree) -> non-zero exit with guidance
    from anki_german.verify_pr import CheckoutMismatchError

    def fake_mismatch(pr_number: int, **kwargs):
        raise CheckoutMismatchError("Local HEAD mismatch; run `gh pr checkout 42`")

    monkeypatch.setattr(cli_mod, "run_verify_pr", fake_mismatch)
    mismatch_res = runner.invoke(
        main,
        [
            "verify-pr",
            "42",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
        ],
    )
    assert mismatch_res.exit_code != 0
    assert "gh pr checkout 42" in mismatch_res.output


# ---------------------------------------------------------------------------
# Slice 8: `--refresh-grammar` CLI workflow (REQ-SRC-08, ADR-0001)
# ---------------------------------------------------------------------------


def _seed_wiktionary_for_grammar_refresh(db_path: Path) -> None:
    import json
    import sqlite3

    con = sqlite3.connect(db_path)
    con.execute(
        "CREATE TABLE entries (id INTEGER PRIMARY KEY, word TEXT NOT NULL, word_lower TEXT NOT NULL, "
        "pos TEXT NOT NULL, etymology_text TEXT NOT NULL, etymology_templates TEXT NOT NULL, "
        "glosses TEXT NOT NULL, ipa TEXT NOT NULL, is_archaic INTEGER NOT NULL DEFAULT 0, "
        "is_inflection_only INTEGER NOT NULL DEFAULT 0, morph_json TEXT NOT NULL DEFAULT '{}', "
        "sense_tags TEXT NOT NULL DEFAULT '[]', all_sense_tags TEXT NOT NULL DEFAULT '[]', "
        "head_expansion TEXT NOT NULL DEFAULT '', has_clean_bundesdeutsch_sense INTEGER NOT NULL DEFAULT 1)"
    )
    con.execute(
        "CREATE TABLE form_of (form_exact TEXT NOT NULL, form_lower TEXT NOT NULL, lemma TEXT NOT NULL, "
        "pos TEXT NOT NULL, tags TEXT NOT NULL, is_archaic_or_dialectal INTEGER NOT NULL DEFAULT 0)"
    )
    con.execute(
        "INSERT INTO entries (word, word_lower, pos, etymology_text, etymology_templates, glosses, ipa, morph_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "Herz",
            "herz",
            "noun",
            "",
            "[]",
            json.dumps(["heart"]),
            "/hɛʁt͡s/",
            json.dumps({"gender": "n", "genitive": "Herz", "plural": "Herzen"}),
        ),
    )
    con.execute(
        "INSERT INTO entries (word, word_lower, pos, etymology_text, etymology_templates, glosses, ipa, morph_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "gehen",
            "gehen",
            "verb",
            "",
            "[]",
            json.dumps(["to go"]),
            "/ˈɡeːən/",
            json.dumps(
                {
                    "separable": False,
                    "preterite": "ging",
                    "participle": "gegangen",
                    "auxiliaries": ["sein"],
                }
            ),
        ),
    )
    con.commit()
    con.close()


def _seed_cards_for_grammar_refresh(cards_dir: Path) -> None:
    cards = {
        "Herz|noun|n": Card(
            canonical_key="Herz|noun|n",
            lemma="Herz",
            pos="noun",
            ipa="/hɛʁts/",
            morphology={"gender": "n", "genitive": "Herzens"},
            definition="heart (curated)",
            example=CardExample(de="Sein **Herz** schlägt.", en="His heart beats."),
            locked_fields=["morphology.genitive"],
        ),
        "gehen|verb|insep": Card(
            canonical_key="gehen|verb|insep",
            lemma="gehen",
            pos="verb",
            ipa="/ˈɡeːən_custom/",
            morphology={"separable": False, "auxiliaries": ["sein"]},
            definition="to go, to walk",
            example=CardExample(de="Wir **gehen** nach Hause.", en="We go home."),
            locked_fields=["ipa"],
        ),
    }
    save_cards(cards, cards_dir, write_all_shards=False)


def test_cli_refresh_grammar_updates_unlocked_preserves_locked_and_supports_dry_run(
    tmp_path: Path,
) -> None:
    from anki_german.store import load_cards

    wiki_db = tmp_path / "wiktionary_v2.db"
    cards_dir = tmp_path / "deck" / "cards"
    _seed_wiktionary_for_grammar_refresh(wiki_db)
    _seed_cards_for_grammar_refresh(cards_dir)

    runner = CliRunner()
    dry_res = runner.invoke(
        main,
        [
            "refresh-grammar",
            "--wiktionary-db",
            str(wiki_db),
            "--cards-dir",
            str(cards_dir),
            "--dry-run",
        ],
    )
    assert dry_res.exit_code == 0, dry_res.output
    assert "dry-run" in dry_res.output.lower()
    # Dry-run must NOT mutate YAML shards on disk
    still_old = load_cards(cards_dir)
    assert still_old["Herz|noun|n"].ipa == "/hɛʁts/"
    assert "plural" not in still_old["Herz|noun|n"].morphology

    real_res = runner.invoke(
        main,
        [
            "refresh-grammar",
            "--wiktionary-db",
            str(wiki_db),
            "--cards-dir",
            str(cards_dir),
        ],
    )
    assert real_res.exit_code == 0, real_res.output
    updated = load_cards(cards_dir)
    # Unlocked fields refreshed; locked_fields & editorial fields preserved
    assert updated["Herz|noun|n"].ipa == "/hɛʁt͡s/"
    assert updated["Herz|noun|n"].morphology["plural"] == "Herzen"
    assert updated["Herz|noun|n"].morphology["genitive"] == "Herzens"
    assert updated["Herz|noun|n"].definition == "heart (curated)"
    assert updated["gehen|verb|insep"].ipa == "/ˈɡeːən_custom/"
    assert updated["gehen|verb|insep"].morphology["preterite"] == "ging"
    assert updated["gehen|verb|insep"].morphology["participle"] == "gegangen"


def test_cli_build_plan_refresh_grammar_flag_updates_unlocked_and_skips_locked(
    tmp_path: Path, monkeypatch
) -> None:
    import anki_german.cli as cli_mod
    from anki_german.order import PlanBundle
    from anki_german.store import load_cards

    wiki_db = tmp_path / "wiktionary_v2.db"
    cards_dir = tmp_path / "deck" / "cards"
    mixed = tmp_path / "mixed.txt"
    news = tmp_path / "news.txt"
    mixed.write_text("", encoding="utf-8")
    news.write_text("", encoding="utf-8")
    _seed_wiktionary_for_grammar_refresh(wiki_db)
    _seed_cards_for_grammar_refresh(cards_dir)

    # Verify --refresh-grammar is documented on build-plan --help
    runner = CliRunner()
    help_res = runner.invoke(main, ["build-plan", "--help"])
    assert help_res.exit_code == 0, help_res.output
    assert "--refresh-grammar" in help_res.output
    assert "--dry-run" in help_res.output

    # Stub Stage 1b lexicon/plan build while exercising real WiktionaryIndex -> refresh_grammar_in_store
    dummy_bundle = PlanBundle(
        items=[],
        meta={
            "total_count": 0,
            "core_count": 0,
            "pulled_forward_count": 0,
            "added_missing_count": 0,
            "broken_cycle_count": 0,
            "depth_capped_count": 0,
        },
    )
    monkeypatch.setattr(cli_mod, "build_lexicon", lambda *a, **kw: [])
    monkeypatch.setattr(cli_mod, "compute_folded_lemma_ranks", lambda *a, **kw: {})
    monkeypatch.setattr(cli_mod, "analyze_lexicon", lambda *a, **kw: {})
    monkeypatch.setattr(cli_mod, "build_clean_plan", lambda *a, **kw: dummy_bundle)
    monkeypatch.setattr(cli_mod, "verify_order_invariants", lambda *a, **kw: (True, []))

    dry_res = runner.invoke(
        main,
        [
            "build-plan",
            "--wiktionary-db",
            str(wiki_db),
            "--leipzig-mixed",
            str(mixed),
            "--leipzig-news",
            str(news),
            "--cards-dir",
            str(cards_dir),
            "--refresh-grammar",
            "--dry-run",
        ],
    )
    assert dry_res.exit_code == 0, dry_res.output
    assert load_cards(cards_dir)["Herz|noun|n"].ipa == "/hɛʁts/"

    real_res = runner.invoke(
        main,
        [
            "build-plan",
            "--wiktionary-db",
            str(wiki_db),
            "--leipzig-mixed",
            str(mixed),
            "--leipzig-news",
            str(news),
            "--cards-dir",
            str(cards_dir),
            "--refresh-grammar",
        ],
    )
    assert real_res.exit_code == 0, real_res.output
    loaded = load_cards(cards_dir)
    assert loaded["Herz|noun|n"].ipa == "/hɛʁt͡s/"
    assert loaded["Herz|noun|n"].morphology["plural"] == "Herzen"
    assert loaded["Herz|noun|n"].morphology["genitive"] == "Herzens"
    assert loaded["gehen|verb|insep"].ipa == "/ˈɡeːən_custom/"
    assert loaded["gehen|verb|insep"].morphology["preterite"] == "ging"
