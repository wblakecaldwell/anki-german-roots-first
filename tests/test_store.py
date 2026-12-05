"""Offline unit tests for Card Source YAML shards, Deck Order manifest, and validators."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from anki_german.store import (
    CARD_SCHEMA_VERSION,
    ORDER_SCHEMA_VERSION,
    SHARD_LETTERS,
    BrokenCycleEdge,
    Card,
    CardExample,
    CardExistsError,
    CardPart,
    CardStory,
    DeckOrder,
    DepthCappedEdge,
    FrozenOrderError,
    OrderEntry,
    OrderPolicy,
    OrderSignOff,
    OrderSummary,
    SchedulingOverrides,
    StoreValidationError,
    add_missing_cards,
    compute_order_sha256,
    find_raw_html_tags,
    load_cards,
    load_order,
    load_shard,
    markdown_bold_to_html,
    refresh_card_grammar,
    refresh_grammar_in_store,
    save_cards,
    save_order,
    shard_letter_for_key,
    shard_letter_for_lemma,
    shard_path,
    stamp_order_sign_off,
    strip_markdown_bold,
    upsert_card,
    validate_card,
    validate_card_dict,
    validate_cards_dir,
    validate_deck,
    validate_markdown_syntax,
    validate_no_raw_html,
    validate_order,
    validate_plain_text_no_markdown,
    verify_order_sign_off,
)


def _sample_noun(key: str = "Mensch|noun|m", lemma: str = "Mensch") -> Card:
    return Card(
        canonical_key=key,
        lemma=lemma,
        pos="noun",
        ipa="mɛnʃ",
        morphology={
            "gender": "m",
            "article": "der",
            "plural": "Menschen",
            "genitive": "Menschen",
            "declension": "weak_masc",
        },
        definition="human, person",
        example=CardExample(
            de=f"Jeder **{lemma}** ist einzigartig.",
            en="Every human is unique.",
        ),
    )


def test_shard_letter_folds_german_diacritics_and_eszett() -> None:
    assert shard_letter_for_lemma("Ärger") == "a"
    assert shard_letter_for_lemma("ändern") == "a"
    assert shard_letter_for_lemma("Österreich") == "o"
    assert shard_letter_for_lemma("öffnen") == "o"
    assert shard_letter_for_lemma("Übung") == "u"
    assert shard_letter_for_lemma("überlegen") == "u"
    assert shard_letter_for_lemma("ß-Test") == "s"
    assert shard_letter_for_lemma("Café") == "c"
    assert shard_letter_for_key("Ärger|noun|m") == "a"
    assert shard_letter_for_key("überlegen|verb|sep") == "u"

    with pytest.raises(ValueError, match="Cannot route"):
        shard_letter_for_lemma("123")


def test_save_and_load_26_alphabetical_shards_sorted_deterministically(
    tmp_path: Path,
) -> None:
    cards_dir = tmp_path / "deck" / "cards"
    cards = {
        "überlegen|verb|insep": Card(
            canonical_key="überlegen|verb|insep",
            lemma="überlegen",
            pos="verb",
            ipa="yːbɐˈleːɡn̩",
            morphology={"separable": False, "auxiliaries": ["haben"]},
            definition="to think over, to consider",
            example=CardExample(
                de="Ich **überlege** es mir noch.",
                en="I will think it over.",
            ),
            make_prod=False,
        ),
        "Übung|noun|f": _sample_noun("Übung|noun|f", "Übung"),
        "Uhr|noun|f": _sample_noun("Uhr|noun|f", "Uhr"),
        "Ärger|noun|m": _sample_noun("Ärger|noun|m", "Ärger"),
        "anfangen|verb|sep": Card(
            canonical_key="anfangen|verb|sep",
            lemma="anfangen",
            pos="verb",
            ipa="ˈanˌfaŋən",
            morphology={
                "separable": True,
                "sep_prefix": "an",
                "sep_stem": "fangen",
                "reflexive": False,
                "auxiliaries": ["haben"],
            },
            parts=[
                CardPart(text="an", role="promotable", ref="an|prep|", gloss="on, at"),
                CardPart(
                    text="fangen",
                    role="promotable",
                    ref="fangen|verb|insep",
                    gloss="to catch",
                ),
            ],
            definition="to start, to begin",
            disambig_hint="everyday · not: beginnen",
            example=CardExample(
                de="Wann **fängt** der Film **an**?",
                en="When does the movie start?",
            ),
            story=CardStory(
                text='Combines an (on, at) and fangen (to catch), literally "to catch onto" something.',
                wiktionary_quote="an- + fangen",
            ),
            mnemonic="Think of catching onto a task to get it started.",
        ),
    }

    written = save_cards(cards, cards_dir)
    assert len(written) == 26
    assert sorted(p.name for p in cards_dir.glob("*.yaml")) == [
        f"{c}.yaml" for c in SHARD_LETTERS
    ]

    u_raw = yaml.safe_load((cards_dir / "u.yaml").read_text(encoding="utf-8"))
    assert u_raw["schema_version"] == CARD_SCHEMA_VERSION
    assert list(u_raw["cards"].keys()) == sorted(
        ["Uhr|noun|f", "Übung|noun|f", "überlegen|verb|insep"]
    )
    assert "make_prod" not in u_raw["cards"]["Uhr|noun|f"]
    assert u_raw["cards"]["überlegen|verb|insep"]["make_prod"] is False

    a_raw = yaml.safe_load((cards_dir / "a.yaml").read_text(encoding="utf-8"))
    assert list(a_raw["cards"].keys()) == sorted(["Ärger|noun|m", "anfangen|verb|sep"])

    z_raw = yaml.safe_load((cards_dir / "z.yaml").read_text(encoding="utf-8"))
    assert z_raw == {"schema_version": 1, "cards": {}}

    loaded = load_cards(cards_dir)
    assert loaded == cards


def test_upsert_card_and_additive_add_missing_cards_never_overwrite_existing(
    tmp_path: Path,
) -> None:
    cards_dir = tmp_path / "cards"
    original = _sample_noun("Mensch|noun|m", "Mensch")
    upsert_card(original, cards_dir)

    modified = Card(
        canonical_key="Mensch|noun|m",
        lemma="Mensch",
        pos="noun",
        ipa="mɛnʃ",
        morphology=dict(original.morphology),
        definition="MODIFIED DEFINITION",
        example=original.example,
    )
    with pytest.raises(CardExistsError):
        upsert_card(modified, cards_dir, allow_overwrite=False)

    new_card = _sample_noun("Mutter|noun|f", "Mutter")
    added, skipped = add_missing_cards([modified, new_card], cards_dir)
    assert added == ["Mutter|noun|f"]
    assert skipped == ["Mensch|noun|m"]

    loaded = load_cards(cards_dir)
    assert loaded["Mensch|noun|m"].definition == "human, person"
    assert loaded["Mutter|noun|f"].lemma == "Mutter"

    # Explicit overwrite succeeds when requested
    upsert_card(modified, cards_dir, allow_overwrite=True)
    assert load_cards(cards_dir)["Mensch|noun|m"].definition == "MODIFIED DEFINITION"


def test_refresh_card_grammar_respects_locked_fields_and_nested_paths() -> None:
    herz = Card(
        canonical_key="Herz|noun|n",
        lemma="Herz",
        pos="noun",
        ipa="hɛʁts",
        morphology={
            "gender": "n",
            "article": "das",
            "plural": "Herzen",
            "genitive": "Herzens",
            "declension": "weak_ns",
        },
        word_sub_hint="dat. dem Herzen",
        definition="heart",
        example=CardExample(
            de="Sein **Herz** schlägt schnell.", en="His heart beats fast."
        ),
        locked_fields=["morphology.genitive", "morphology.declension", "word_sub_hint"],
    )

    refreshed, updated, skipped = refresh_card_grammar(
        herz,
        {
            "ipa": "hɛʁt͡s",
            "morphology": {
                "gender": "n",
                "article": "das",
                "plural": "Herzen",
                "genitive": "Herz",
                "declension": "regular",
            },
            "word_sub_hint": "should be skipped",
            "definition": "MUST NOT TOUCH EDITORIAL FIELD",
        },
    )

    assert refreshed.ipa == "hɛʁt͡s"
    assert refreshed.morphology["genitive"] == "Herzens"
    assert refreshed.morphology["declension"] == "weak_ns"
    assert refreshed.word_sub_hint == "dat. dem Herzen"
    assert refreshed.definition == "heart"
    assert updated == ["ipa"]
    assert skipped == ["morphology.genitive", "morphology.declension", "word_sub_hint"]
    # Input card is not mutated
    assert herz.ipa == "hɛʁts"


def test_refresh_card_grammar_locks_entire_subtree_and_nested_verb_leaf() -> None:
    verb = Card(
        canonical_key="anfangen|verb|sep",
        lemma="anfangen",
        pos="verb",
        ipa="ˈanˌfaŋən",
        morphology={
            "separable": True,
            "conjugation": {
                "present": {"ich": "fange an", "du": "fängst an"},
                "preterite": "fing an",
            },
        },
        definition="to start",
        example=CardExample(de="Wann **fängt** er **an**?", en="When does he start?"),
        locked_fields=["morphology.conjugation.present.du"],
    )
    refreshed, updated, skipped = refresh_card_grammar(
        verb,
        {
            "morphology": {
                "conjugation": {
                    "present": {"ich": "fang an", "du": "fangst an"},
                    "preterite": "fing an",
                }
            },
            "parts": [
                CardPart(text="an", role="promotable", ref="an|prep|", gloss="on")
            ],
        },
    )
    assert refreshed.morphology["conjugation"]["present"]["ich"] == "fang an"
    assert refreshed.morphology["conjugation"]["present"]["du"] == "fängst an"
    assert len(refreshed.parts) == 1
    assert "morphology.conjugation.present.ich" in updated
    assert "parts" in updated
    assert skipped == ["morphology.conjugation.present.du"]

    # Locking top-level 'morphology' protects all children
    all_locked = Card(
        canonical_key="Mensch|noun|m",
        lemma="Mensch",
        pos="noun",
        ipa="mɛnʃ",
        morphology={"gender": "m", "plural": "Menschen"},
        definition="human",
        example=CardExample(de="Der **Mensch** lernt.", en="The human learns."),
        locked_fields=["morphology"],
    )
    ref2, upd2, skip2 = refresh_card_grammar(
        all_locked, {"morphology": {"gender": "f", "plural": "Mensche"}}
    )
    assert ref2.morphology == {"gender": "m", "plural": "Menschen"}
    assert upd2 == []
    assert skip2 == ["morphology"]


def test_refresh_grammar_in_store_updates_shards_and_supports_dry_run(
    tmp_path: Path,
) -> None:
    cards_dir = tmp_path / "cards"
    herz = Card(
        canonical_key="Herz|noun|n",
        lemma="Herz",
        pos="noun",
        ipa="hɛʁts",
        morphology={"gender": "n", "genitive": "Herzens"},
        definition="heart",
        example=CardExample(de="Sein **Herz** lacht.", en="His heart laughs."),
        locked_fields=["morphology.genitive"],
    )
    save_cards({"Herz|noun|n": herz}, cards_dir)

    updates = {
        "Herz|noun|n": {
            "ipa": "hɛʁt͡s",
            "morphology": {"genitive": "Herz", "plural": "Herzen"},
        },
        "Missing|noun|m": {"ipa": "x"},
    }
    dry_report = refresh_grammar_in_store(cards_dir, updates, dry_run=True)
    assert dry_report.updated_cards == {"Herz|noun|n": ["ipa", "morphology.plural"]}
    assert dry_report.skipped_locked == {"Herz|noun|n": ["morphology.genitive"]}
    assert dry_report.missing_keys == ["Missing|noun|m"]
    assert load_cards(cards_dir)["Herz|noun|n"].ipa == "hɛʁts"

    real_report = refresh_grammar_in_store(cards_dir, updates, dry_run=False)
    assert real_report.updated_cards == {"Herz|noun|n": ["ipa", "morphology.plural"]}
    loaded = load_cards(cards_dir)["Herz|noun|n"]
    assert loaded.ipa == "hɛʁt͡s"
    assert loaded.morphology == {
        "gender": "n",
        "genitive": "Herzens",
        "plural": "Herzen",
    }


def _sample_order() -> DeckOrder:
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
    ]
    return DeckOrder(
        schema_version=ORDER_SCHEMA_VERSION,
        policy=OrderPolicy(
            a1_floor=100, min_lead_time=80, max_depth_early=2, max_depth_deck=3
        ),
        summary=OrderSummary(
            total_count=4, core_count=3, pulled_forward_count=1, added_root_count=1
        ),
        sign_off=OrderSignOff(core_count=3, added_root_count=1),
        scheduling_overrides=SchedulingOverrides(
            broken_cycles=[
                BrokenCycleEdge(
                    from_key="foo|noun|m",
                    dropped_prereq="bar|noun|f",
                    reason="cycle_break",
                    cycle=["foo|noun|m", "bar|noun|f"],
                )
            ],
            depth_capped_edges=[
                DepthCappedEdge(
                    from_key="Unabhängigkeit|noun|f",
                    dropped_prereq="abhängig|adj|",
                    reason="max_depth_deck_3",
                )
            ],
        ),
        order=entries,
    )


def test_order_round_trip_flow_lines_and_frozen_guard(tmp_path: Path) -> None:
    order_path = tmp_path / "deck" / "order.yaml"
    manifest = _sample_order()
    save_order(manifest, order_path)

    text = order_path.read_text(encoding="utf-8")
    # Order entries are compact single-line flow mappings with zero hardcoded position integers
    assert '- {key: "der|article|", origin: core, freq_rank: 1}' in text
    assert (
        '- {key: "wickeln|verb|insep", origin: added_root, freq_rank: null, lemma_rank: 7840}'
        in text
    )
    assert "position:" not in text
    assert (
        "from: Unabhängigkeit|noun|f" in text or 'from: "Unabhängigkeit|noun|f"' in text
    )

    loaded = load_order(order_path)
    assert loaded == manifest
    assert loaded.position_map() == {
        "der|article|": 1,
        "Natur|noun|f": 2,
        "wickeln|verb|insep": 3,
        "natürlich|adj|": 4,
    }

    # Frozen-order guard blocks silent overwrites (REQ-SRC-06)
    with pytest.raises(FrozenOrderError):
        save_order(manifest, order_path)

    # Explicit opt-in allows intentional overwrite
    signed = stamp_order_sign_off(
        manifest, signed_off_by="wblakecaldwell", signed_off_at="2026-12-03T00:00:00Z"
    )
    save_order(signed, order_path, allow_overwrite=True)
    reloaded = load_order(order_path)
    assert reloaded.sign_off.signed_off_by == "wblakecaldwell"
    assert reloaded.sign_off.order_sha256 == compute_order_sha256(reloaded)


def test_order_sha256_sign_off_and_tamper_detection() -> None:
    manifest = _sample_order()
    # Unsigned fails when require_signed=True, passes when require_signed=False
    assert verify_order_sign_off(manifest, require_signed=False) == []
    unsigned_errs = verify_order_sign_off(manifest, require_signed=True)
    assert any("signed_off_by" in e for e in unsigned_errs)
    assert any("order_sha256" in e for e in unsigned_errs)

    signed = stamp_order_sign_off(
        manifest,
        signed_off_by="wblakecaldwell",
        signed_off_at="2026-12-03T00:00:00Z",
    )
    assert verify_order_sign_off(signed, require_signed=True) == []
    assert len(signed.sign_off.order_sha256 or "") == 64

    # Reordering two entries invalidates order_sha256
    tampered_entries = list(signed.order)
    tampered_entries[1], tampered_entries[2] = tampered_entries[2], tampered_entries[1]
    tampered = DeckOrder(
        schema_version=signed.schema_version,
        policy=signed.policy,
        summary=signed.summary,
        sign_off=signed.sign_off,
        scheduling_overrides=signed.scheduling_overrides,
        order=tampered_entries,
    )
    assert compute_order_sha256(tampered) != signed.sign_off.order_sha256
    tamper_errs = verify_order_sign_off(tampered, require_signed=True)
    assert any("order_sha256 mismatch" in e for e in tamper_errs)
    # Even with require_signed=False, a non-null mismatched hash is caught
    assert any(
        "order_sha256 mismatch" in e
        for e in verify_order_sign_off(tampered, require_signed=False)
    )


def test_raw_html_detection_rejects_tags_and_allows_plain_comparisons() -> None:
    assert find_raw_html_tags("Jeder <b>Mensch</b> lebt.") == ["<b>", "</b>"]
    assert (
        find_raw_html_tags("<table class='gram-table'><tr><td>x</td></tr></table>")
        != []
    )
    assert find_raw_html_tags("Line 1<br/>Line 2") == ["<br/>"]
    assert find_raw_html_tags("<!-- secret -->") == ["<!-- secret -->"]
    assert find_raw_html_tags("Jeder **Mensch** ist < 100 Jahre alt.") == []


def test_markdown_balance_and_helpers() -> None:
    assert validate_markdown_syntax("Jeder **Mensch** ist einzigartig.") == []
    assert validate_markdown_syntax("Wann **fängt** der Film **an**?") == []
    assert validate_markdown_syntax("Das ist *sehr* _gut_.") == []

    # Unterminated / unbalanced / empty / crossed spans must fail
    assert validate_markdown_syntax("Jeder **Mensch ist einzigartig.") != []
    assert validate_markdown_syntax("Jeder Mensch** ist einzigartig.") != []
    assert validate_markdown_syntax("Jeder **** ist einzigartig.") != []
    assert validate_markdown_syntax("Jeder **   ** ist einzigartig.") != []
    assert validate_markdown_syntax("Jeder *Mensch ist einzigartig.") != []
    assert validate_markdown_syntax("Jeder _Mensch ist einzigartig.") != []
    assert validate_markdown_syntax("Jeder **a _b** c_.") != []
    assert validate_markdown_syntax("Jeder ***Mensch** lebt.") != []

    assert (
        markdown_bold_to_html("Wann **fängt** der Film **an**?")
        == "Wann <b>fängt</b> der Film <b>an</b>?"
    )
    assert markdown_bold_to_html("A & B **Mensch**") == "A &amp; B <b>Mensch</b>"
    assert (
        strip_markdown_bold("Wann **fängt** der Film **an**?")
        == "Wann fängt der Film an?"
    )


def test_plain_text_no_markdown_rejects_stray_emphasis() -> None:
    assert (
        validate_plain_text_no_markdown('Built from ver- + Antwort ("answer") + -ung.')
        == []
    )
    assert validate_plain_text_no_markdown("Built from **Not** (need).") != []
    assert validate_plain_text_no_markdown("From *hertô (heart).") != []
    assert validate_plain_text_no_markdown("Literally _turning away_.") != []
    assert validate_plain_text_no_markdown("Stray trailing *") != []


def test_validate_card_rejects_html_bad_markdown_uncoupled_blocks_and_blank_excluded_gloss() -> (
    None
):
    # Valid compound with Promotable + Excluded Root passes cleanly
    valid_compound = Card(
        canonical_key="notwendig|adj|",
        lemma="notwendig",
        pos="adj",
        ipa="ˈnoːtˌvɛndɪç",
        morphology={"comparative": "notwendiger", "superlative": "am notwendigsten"},
        parts=[
            CardPart(
                text="Not", role="promotable", ref="Not|noun|f", gloss="need, distress"
            ),
            CardPart(
                text="wendig",
                role="excluded",
                reason="low_freq",
                gloss="turning away, agile",
            ),
        ],
        definition="necessary, essential",
        example=CardExample(
            de="Ein Pass ist für die Reise **notwendig**.",
            en="A passport is necessary for the trip.",
        ),
        story=CardStory(
            text="Built from Not (need, distress) and the rare root wendig (turning away).",
            wiktionary_quote="necessary to avert the distress",
        ),
        mnemonic="Picture being agile in a moment of urgent need.",
    )
    assert validate_card(valid_compound) == []

    # Raw HTML anywhere in card dict fails
    raw_html_card = valid_compound.to_dict()
    raw_html_card["example"] = {
        "de": "Ein Pass ist <b>notwendig</b>.",
        "en": "A passport is necessary.",
    }
    errs = validate_card_dict("notwendig|adj|", raw_html_card)
    assert any("raw HTML" in e for e in errs)

    # Queue-ordering metadata forbidden inside card files
    order_meta_card = valid_compound.to_dict()
    order_meta_card["position"] = 754
    order_meta_card["freq_rank"] = 754
    errs = validate_card_dict("notwendig|adj|", order_meta_card)
    assert any("forbidden queue-ordering field 'position'" in e for e in errs)
    assert any("forbidden queue-ordering field 'freq_rank'" in e for e in errs)

    # Incomplete coupled example & coupled story fail
    bad_example = valid_compound.to_dict()
    bad_example["example"] = {"de": "Ein Pass ist **notwendig**.", "en": "   "}
    assert any(
        "example.en" in e for e in validate_card_dict("notwendig|adj|", bad_example)
    )

    bad_story = valid_compound.to_dict()
    bad_story["story"] = {"text": "Some story"}  # missing wiktionary_quote
    assert any(
        "story" in e and "wiktionary_quote" in e
        for e in validate_card_dict("notwendig|adj|", bad_story)
    )

    empty_story_text = valid_compound.to_dict()
    empty_story_text["story"] = {"text": "", "wiktionary_quote": "only quote"}
    assert any(
        "story.text" in e
        for e in validate_card_dict("notwendig|adj|", empty_story_text)
    )

    # Blank Excluded Root gloss & missing story when excluded root present fail
    blank_excl = Card(
        canonical_key="notwendig|adj|",
        lemma="notwendig",
        pos="adj",
        ipa="ˈnoːtˌvɛndɪç",
        parts=[
            CardPart(text="wendig", role="excluded", reason="low_freq", gloss="   ")
        ],
        definition="necessary",
        example=CardExample(de="Das ist **notwendig**.", en="That is necessary."),
        story=None,
    )
    excl_errs = validate_card(blank_excl)
    assert any("excluded" in e and "gloss" in e for e in excl_errs)
    assert any("excluded" in e and "story" in e for e in excl_errs)

    # Stray Markdown in plain-text fields fails
    md_in_plain = Card(
        canonical_key="Mensch|noun|m",
        lemma="Mensch",
        pos="noun",
        ipa="mɛnʃ",
        definition="**human**, person",
        example=CardExample(de="Der **Mensch** lebt.", en="The *human* lives."),
        story=CardStory(text="From _Old High German_.", wiktionary_quote="OHG"),
        mnemonic="Think of **humanity**.",
    )
    plain_errs = validate_card(md_in_plain)
    assert any("definition" in e for e in plain_errs)
    assert any("example.en" in e for e in plain_errs)
    assert any("story.text" in e for e in plain_errs)
    assert any("mnemonic" in e for e in plain_errs)

    # Separable verb missing detached prefix bolding fails; full infinitive/participle passes
    sep_missing_prefix = Card(
        canonical_key="anfangen|verb|sep",
        lemma="anfangen",
        pos="verb",
        ipa="ˈanˌfaŋən",
        morphology={"separable": True, "sep_prefix": "an", "sep_stem": "fangen"},
        definition="to start",
        example=CardExample(
            de="Wann **fängt** der Film an?", en="When does the movie start?"
        ),
    )
    assert any("separable" in e.lower() for e in validate_card(sep_missing_prefix))

    sep_infinitive = Card(
        canonical_key="anfangen|verb|sep",
        lemma="anfangen",
        pos="verb",
        ipa="ˈanˌfaŋən",
        morphology={"separable": True, "sep_prefix": "an", "sep_stem": "fangen"},
        definition="to start",
        example=CardExample(
            de="Wir wollen jetzt **anfangen**.", en="We want to start now."
        ),
    )
    assert validate_card(sep_infinitive) == []


def test_validate_cards_dir_catches_misrouted_shard_and_unsorted_keys(
    tmp_path: Path,
) -> None:
    cards_dir = tmp_path / "cards"
    c1 = _sample_noun("Mensch|noun|m", "Mensch")
    c2 = _sample_noun("Mutter|noun|f", "Mutter")
    save_cards({"Mensch|noun|m": c1, "Mutter|noun|f": c2}, cards_dir)
    assert validate_cards_dir(cards_dir).ok

    # Unsorted keys inside m.yaml must fail
    (cards_dir / "m.yaml").write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "cards": {
                    "Mutter|noun|f": c2.to_dict(),
                    "Mensch|noun|m": c1.to_dict(),
                },
            },
            sort_keys=False,
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    res_unsorted = validate_cards_dir(cards_dir)
    assert not res_unsorted.ok
    assert any("sorted" in e for e in res_unsorted.errors)

    # Misrouted card (Mensch placed in a.yaml) must fail
    save_cards({"Mensch|noun|m": c1}, cards_dir)
    (cards_dir / "a.yaml").write_text(
        yaml.safe_dump(
            {"schema_version": 1, "cards": {"Mensch|noun|m": c1.to_dict()}},
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    res_misrouted = validate_cards_dir(cards_dir)
    assert not res_misrouted.ok
    assert any("belongs in shard 'm.yaml'" in e for e in res_misrouted.errors)


def _make_mini_deck(
    *,
    a1_floor: int = 2,
    min_lead_time: int = 3,
    root_pos: int = 3,
    dep_pos: int = 6,
) -> tuple[dict[str, Card], DeckOrder]:
    """Build a small valid synthetic deck with controllable A1 floor and lead time."""
    total = max(dep_pos, root_pos) + 1
    cards: dict[str, Card] = {}
    entries: list[OrderEntry] = []

    for pos in range(1, total + 1):
        if pos == root_pos:
            key = "Natur|noun|f"
            cards[key] = Card(
                canonical_key=key,
                lemma="Natur",
                pos="noun",
                ipa="naˈtuːɐ̯",
                morphology={"gender": "f", "article": "die"},
                definition="nature",
                example=CardExample(
                    de="Die **Natur** ist schön.", en="Nature is beautiful."
                ),
            )
            entries.append(OrderEntry(key=key, origin="pulled_forward", freq_rank=694))
        elif pos == dep_pos:
            key = "natürlich|adj|"
            cards[key] = Card(
                canonical_key=key,
                lemma="natürlich",
                pos="adj",
                ipa="naˈtyːɐ̯lɪç",
                parts=[
                    CardPart(
                        text="Natur",
                        role="promotable",
                        ref="Natur|noun|f",
                        gloss="nature",
                    ),
                    CardPart(text="-lich", role="affix", gloss="adjective suffix"),
                ],
                definition="natural, of course",
                example=CardExample(
                    de="Das ist **natürlich** richtig.", en="That is naturally right."
                ),
            )
            entries.append(OrderEntry(key=key, origin="core", freq_rank=143))
        else:
            lemma = f"Wort{chr(64 + pos)}"
            key = f"{lemma}|noun|n"
            cards[key] = Card(
                canonical_key=key,
                lemma=lemma,
                pos="noun",
                ipa="vɔʁt",
                morphology={"gender": "n", "article": "das"},
                definition=f"word {pos}",
                example=CardExample(
                    de=f"Das **{lemma}** zählt.", en=f"Word {pos} counts."
                ),
            )
            entries.append(OrderEntry(key=key, origin="core", freq_rank=pos))

    manifest = DeckOrder(
        schema_version=ORDER_SCHEMA_VERSION,
        policy=OrderPolicy(
            a1_floor=a1_floor,
            min_lead_time=min_lead_time,
            max_depth_early=2,
            max_depth_deck=3,
        ),
        summary=OrderSummary(
            total_count=len(entries),
            core_count=len(entries),
            pulled_forward_count=1,
            added_root_count=0,
        ),
        sign_off=OrderSignOff(core_count=len(entries), added_root_count=0),
        scheduling_overrides=SchedulingOverrides(),
        order=entries,
    )
    return cards, manifest


def test_validate_order_and_validate_deck_enforce_a1_floor_lead_time_and_depth(
    tmp_path: Path,
) -> None:
    cards, manifest = _make_mini_deck(
        a1_floor=2, min_lead_time=3, root_pos=3, dep_pos=6
    )
    signed = stamp_order_sign_off(
        manifest, signed_off_by="wblakecaldwell", signed_off_at="2026-12-03T00:00:00Z"
    )
    assert validate_order(signed, cards, require_sign_off=True).ok

    cards_dir = tmp_path / "cards"
    order_path = tmp_path / "order.yaml"
    save_cards(cards, cards_dir)
    save_order(signed, order_path)
    assert validate_deck(cards_dir, order_path, require_sign_off=True).ok

    # 1. A1 Floor violation: pulled_forward inside 1..a1_floor
    cards_a1, manifest_a1 = _make_mini_deck(
        a1_floor=3, min_lead_time=3, root_pos=3, dep_pos=6
    )
    res_a1 = validate_order(manifest_a1, cards_a1)
    assert not res_a1.ok
    assert any("A1 Floor" in e for e in res_a1.errors)

    # 2. Lead Time violation: root at #3, dependent at #5 -> lead = 2 < 3
    cards_lt, manifest_lt = _make_mini_deck(
        a1_floor=2, min_lead_time=3, root_pos=3, dep_pos=5
    )
    res_lt = validate_order(manifest_lt, cards_lt)
    assert not res_lt.ok
    assert any("Lead Time" in e for e in res_lt.errors)

    # 3. Topological inversion: dependent before root
    cards_inv, manifest_inv = _make_mini_deck(
        a1_floor=2, min_lead_time=3, root_pos=6, dep_pos=3
    )
    res_inv = validate_order(manifest_inv, cards_inv)
    assert not res_inv.ok
    assert any("topological inversion" in e.lower() for e in res_inv.errors)


def test_validate_order_honors_scheduling_overrides_and_checks_depth_caps() -> None:
    # Chain of depth 4: d0 <- d1 <- d2 <- d3 <- d4
    keys = [
        "Alpha|noun|f",
        "Beta|noun|f",
        "Gamma|noun|f",
        "Delta|noun|f",
        "Epsilon|noun|f",
    ]
    cards: dict[str, Card] = {}
    entries: list[OrderEntry] = []
    for idx, key in enumerate(keys):
        lemma = key.split("|", 1)[0]
        parts = (
            [
                CardPart(
                    text=keys[idx - 1].split("|", 1)[0],
                    role="promotable",
                    ref=keys[idx - 1],
                    gloss="prev",
                )
            ]
            if idx > 0
            else []
        )
        cards[key] = Card(
            canonical_key=key,
            lemma=lemma,
            pos="noun",
            ipa="a",
            morphology={"gender": "f", "article": "die"},
            parts=parts,
            definition=f"level {idx}",
            example=CardExample(de=f"Die **{lemma}** ist da.", en=f"{lemma} is here."),
        )
        entries.append(OrderEntry(key=key, origin="core", freq_rank=idx + 1))

    # Without override, depth 4 exceeds max_depth_deck=3 (and early depth 2)
    base_order = DeckOrder(
        schema_version=ORDER_SCHEMA_VERSION,
        policy=OrderPolicy(
            a1_floor=0, min_lead_time=1, max_depth_early=3, max_depth_deck=3
        ),
        summary=OrderSummary(
            total_count=5, core_count=5, pulled_forward_count=0, added_root_count=0
        ),
        sign_off=OrderSignOff(core_count=5, added_root_count=0),
        scheduling_overrides=SchedulingOverrides(),
        order=entries,
    )
    res_deep = validate_order(base_order, cards)
    assert not res_deep.ok
    assert any("depth" in e.lower() for e in res_deep.errors)

    # With depth_capped_edges override dropping Epsilon -> Delta, depth becomes 0..3 -> PASS
    capped_order = DeckOrder(
        schema_version=ORDER_SCHEMA_VERSION,
        policy=base_order.policy,
        summary=base_order.summary,
        sign_off=base_order.sign_off,
        scheduling_overrides=SchedulingOverrides(
            depth_capped_edges=[
                DepthCappedEdge(
                    from_key="Epsilon|noun|f",
                    dropped_prereq="Delta|noun|f",
                    reason="max_depth_deck_3",
                )
            ]
        ),
        order=entries,
    )
    assert validate_order(capped_order, cards).ok


def test_locked_prototype_card_shapes_round_trip_and_validate(tmp_path: Path) -> None:
    """Every locked Ticket #10 schema shape (noun, sep verb, excluded compound, affix, locked, pronoun, tts_override) validates cleanly."""
    cards = {
        "er|pron|": Card(
            canonical_key="er|pron|",
            lemma="er",
            pos="pron",
            ipa="eːɐ̯",
            morphology={
                "case_table": {
                    "note": "3rd sg. masc. personal pronoun",
                    "nom": "er",
                    "akk": "ihn",
                    "dat": "ihm",
                    "gen": "seiner",
                }
            },
            definition="he; it",
            example=CardExample(
                de="**Er** kommt morgen aus Berlin.",
                en="He is coming from Berlin tomorrow.",
            ),
            story=CardStory(
                text="Shares an ancient Germanic root with English he.",
                wiktionary_quote="Compare English he",
            ),
            tts_override={"word": "er", "example_de": "Er kommt morgen aus Berlin."},
        ),
        "Verantwortung|noun|f": Card(
            canonical_key="Verantwortung|noun|f",
            lemma="Verantwortung",
            pos="noun",
            ipa="fɛɐ̯ˈʔantvɔʁtʊŋ",
            morphology={
                "gender": "f",
                "article": "die",
                "plural": "Verantwortungen",
                "declension": "regular",
            },
            parts=[
                CardPart(text="ver-", role="affix", gloss="prefix"),
                CardPart(
                    text="Antwort",
                    role="promotable",
                    ref="Antwort|noun|f",
                    gloss="answer",
                ),
                CardPart(text="-ung", role="affix", gloss="noun suffix"),
            ],
            definition="responsibility",
            example=CardExample(
                de="Ich übernehme die volle **Verantwortung**.",
                en="I take full responsibility.",
            ),
            story=CardStory(
                text="Built from ver- + Antwort (answer) + -ung, literally the state of giving an answer.",
                wiktionary_quote='ver- + Antwort ("answer") + -ung',
            ),
        ),
    }
    cards_dir = tmp_path / "cards"
    written = save_cards(cards, cards_dir, write_all_shards=False)
    assert len(written) == 2
    assert validate_cards_dir(cards_dir).ok
    loaded = load_cards(cards_dir)
    assert loaded == cards
    assert loaded["Verantwortung|noun|f"].display_word == "die Verantwortung"
    assert loaded["er|pron|"].display_word == "er"


def test_store_malformed_inputs_and_error_branches(tmp_path: Path) -> None:
    # Missing directory & empty directory
    assert load_cards(tmp_path / "missing") == {}
    assert not validate_cards_dir(tmp_path / "missing").ok
    empty_dir = tmp_path / "empty_cards"
    empty_dir.mkdir()
    assert not validate_cards_dir(empty_dir).ok

    # Invalid shard letter & shard mismatch
    with pytest.raises(ValueError, match="Invalid shard letter"):
        shard_path(tmp_path, "9")

    bad_shard = tmp_path / "bad.yaml"
    bad_shard.write_text("- not-a-mapping\n", encoding="utf-8")
    with pytest.raises(StoreValidationError):
        load_shard(bad_shard)

    bad_ver = tmp_path / "ver.yaml"
    bad_ver.write_text("schema_version: 99\ncards: {}\n", encoding="utf-8")
    with pytest.raises(StoreValidationError):
        load_shard(bad_ver)

    bad_cards_type = tmp_path / "bad_cards.yaml"
    bad_cards_type.write_text("schema_version: 1\ncards: []\n", encoding="utf-8")
    with pytest.raises(StoreValidationError):
        load_shard(bad_cards_type)

    # Save key mismatch
    c = _sample_noun("Mensch|noun|m", "Mensch")
    with pytest.raises(StoreValidationError):
        save_cards({"Wrong|noun|m": c}, tmp_path / "out")

    # Malformed Card.from_dict inputs
    for bad_payload in [
        "not-a-dict",
        {
            "lemma": 1,
            "pos": "noun",
            "definition": "x",
            "example": {"de": "**x**", "en": "y"},
        },
        {
            "lemma": "Mensch",
            "pos": "noun",
            "ipa": 123,
            "definition": "x",
            "example": {"de": "**x**", "en": "y"},
        },
        {
            "lemma": "Mensch",
            "pos": "noun",
            "ipa": "m",
            "morphology": [],
            "definition": "x",
            "example": {"de": "**x**", "en": "y"},
        },
        {
            "lemma": "Mensch",
            "pos": "noun",
            "ipa": "m",
            "parts": "bad",
            "definition": "x",
            "example": {"de": "**x**", "en": "y"},
        },
        {
            "lemma": "Mensch",
            "pos": "noun",
            "ipa": "m",
            "parts": ["bad"],
            "definition": "x",
            "example": {"de": "**x**", "en": "y"},
        },
        {
            "lemma": "Mensch",
            "pos": "noun",
            "ipa": "m",
            "parts": [{"text": 1, "role": "affix"}],
            "definition": "x",
            "example": {"de": "**x**", "en": "y"},
        },
        {
            "lemma": "Mensch",
            "pos": "noun",
            "ipa": "m",
            "definition": "x",
            "example": "not-a-dict",
        },
        {
            "lemma": "Mensch",
            "pos": "noun",
            "ipa": "m",
            "definition": "x",
            "example": {"de": 1, "en": "y"},
        },
        {
            "lemma": "Mensch",
            "pos": "noun",
            "ipa": "m",
            "definition": "x",
            "example": {"de": "**x**", "en": "y"},
            "story": "bad",
        },
        {
            "lemma": "Mensch",
            "pos": "noun",
            "ipa": "m",
            "definition": "x",
            "example": {"de": "**x**", "en": "y"},
            "make_prod": "yes",
        },
        {
            "lemma": "Mensch",
            "pos": "noun",
            "ipa": "m",
            "definition": "x",
            "example": {"de": "**x**", "en": "y"},
            "locked_fields": "bad",
        },
    ]:
        assert validate_card_dict("Mensch|noun|m", bad_payload) != []  # type: ignore[arg-type]

    # Unexpected shard filename + bad yaml in validate_cards_dir
    weird_dir = tmp_path / "weird_cards"
    weird_dir.mkdir()
    (weird_dir / "notes.yaml").write_text(
        "schema_version: 1\ncards: {}\n", encoding="utf-8"
    )
    (weird_dir / "a.yaml").write_text("- list\n", encoding="utf-8")
    (weird_dir / "b.yaml").write_text(
        "schema_version: 2\ncards: {}\n", encoding="utf-8"
    )
    (weird_dir / "c.yaml").write_text(
        "schema_version: 1\ncards: []\n", encoding="utf-8"
    )
    weird_res = validate_cards_dir(weird_dir)
    assert not weird_res.ok
    assert any("unexpected shard filename" in e for e in weird_res.errors)
    assert any("schema_version" in e for e in weird_res.errors)

    # HTML inside keys/lists
    assert validate_no_raw_html({"<b>bad</b>": ["<i>x</i>"]}) != []

    # markdown_bold_to_html rejects unbalanced input
    with pytest.raises(StoreValidationError):
        markdown_bold_to_html("Unbalanced **bold")

    # Example bolding edge cases (0 bold spans, sep verb with 2 wrong spans, sep verb with 3 spans)
    no_bold = Card(
        canonical_key="Mensch|noun|m",
        lemma="Mensch",
        pos="noun",
        ipa="m",
        definition="human",
        example=CardExample(de="Der Mensch lebt.", en="The human lives."),
    )
    assert any("must bold" in e for e in validate_card(no_bold))

    sep_two_wrong = Card(
        canonical_key="anfangen|verb|sep",
        lemma="anfangen",
        pos="verb",
        ipa="a",
        morphology={"separable": True, "sep_prefix": "an"},
        definition="to start",
        example=CardExample(de="**Wann** **fängt** es an?", en="When does it start?"),
    )
    assert any("neither matches prefix" in e for e in validate_card(sep_two_wrong))

    sep_three = Card(
        canonical_key="anfangen|verb|sep",
        lemma="anfangen",
        pos="verb",
        ipa="a",
        morphology={"separable": True, "sep_prefix": "an"},
        definition="to start",
        example=CardExample(
            de="**Wann** **fängt** es **an**?", en="When does it start?"
        ),
    )
    assert any("too many bold spans" in e for e in validate_card(sep_three))

    # Card key/field mismatches, invalid part roles/refs, blank locked_fields
    bad_card = Card(
        canonical_key="badkey",
        lemma="",
        pos="",
        ipa="a",
        parts=[
            CardPart(text="", role="bogus", gloss="**bad**"),
            CardPart(text="Not", role="promotable", ref="badref"),
            CardPart(
                text="wendig", role="excluded", reason="invalid_reason", gloss="ok"
            ),
        ],
        definition="",
        example=CardExample(de="", en=""),
        story=CardStory(text="", wiktionary_quote=""),
        locked_fields=[""],
    )
    bc_errs = validate_card(bad_card)
    assert any("invalid canonical_key" in e for e in bc_errs)
    assert any("invalid role" in e for e in bc_errs)
    assert any("promotable part requires valid" in e for e in bc_errs)
    assert any("excluded root requires valid reason" in e for e in bc_errs)
    assert any("locked_fields contains an empty path" in e for e in bc_errs)

    mismatch_card = Card(
        canonical_key="A|noun|m",
        lemma="B",
        pos="verb",
        ipa="a",
        definition="x",
        example=CardExample(de="Das **B**.", en="The B."),
    )
    mm_errs = validate_card(mismatch_card)
    assert any("does not match canonical_key lemma" in e for e in mm_errs)
    assert any("does not match canonical_key pos" in e for e in mm_errs)


def test_refresh_grammar_edge_cases_and_order_validation_errors(tmp_path: Path) -> None:
    # Refresh locking ipa & parts & invalid types
    c = Card(
        canonical_key="Mensch|noun|m",
        lemma="Mensch",
        pos="noun",
        ipa="mɛnʃ",
        morphology={"gender": "m"},
        definition="human",
        example=CardExample(de="Der **Mensch** lebt.", en="The human lives."),
        locked_fields=["ipa", "parts"],
    )
    ref, upd, skip = refresh_card_grammar(
        c,
        {"ipa": "new", "parts": [{"text": "x", "role": "affix"}]},
    )
    assert ref.ipa == "mɛnʃ"
    assert upd == []
    assert skip == ["ipa", "parts"]

    with pytest.raises(StoreValidationError):
        refresh_card_grammar(c, {"morphology": "bad"})
    c_unlocked = Card(
        canonical_key="Mensch|noun|m",
        lemma="Mensch",
        pos="noun",
        ipa="mɛnʃ",
        definition="human",
        example=CardExample(de="Der **Mensch** lebt.", en="The human lives."),
    )
    with pytest.raises(StoreValidationError):
        refresh_card_grammar(c_unlocked, {"parts": "not-a-list"})

    # Refresh converting dict parts cleanly
    ref_p, upd_p, _ = refresh_card_grammar(
        c_unlocked, {"parts": [{"text": "ver-", "role": "affix", "gloss": "prefix"}]}
    )
    assert len(ref_p.parts) == 1
    assert upd_p == ["parts"]

    # Order deserialization errors & empty order dump
    empty_order = DeckOrder(
        schema_version=ORDER_SCHEMA_VERSION,
        policy=OrderPolicy(),
        summary=OrderSummary(0, 0, 0, 0),
        sign_off=OrderSignOff(),
        scheduling_overrides=SchedulingOverrides(),
        order=[],
    )
    empty_path = tmp_path / "empty_order.yaml"
    save_order(empty_order, empty_path)
    assert load_order(empty_path).order == []
    assert empty_order.entry_map() == {}

    with pytest.raises(ValueError, match="signed_off_by"):
        stamp_order_sign_off(empty_order, signed_off_by="   ")

    for bad_order_raw in [
        "not-a-dict",
        {"schema_version": 2, "order": []},
        {"schema_version": 1, "order": "not-a-list"},
        {"schema_version": 1, "order": ["not-a-dict"]},
        {
            "schema_version": 1,
            "order": [{"key": "a|noun|m", "origin": "core", "position": 1}],
        },
        {"schema_version": 1, "order": [{"key": 1, "origin": "core"}]},
        {
            "schema_version": 1,
            "order": [{"key": "a|noun|m", "origin": "core", "freq_rank": True}],
        },
        {
            "schema_version": 1,
            "order": [
                {
                    "key": "a|noun|m",
                    "origin": "added_root",
                    "freq_rank": None,
                    "lemma_rank": "x",
                }
            ],
        },
    ]:
        with pytest.raises(StoreValidationError):
            DeckOrder.from_dict(bad_order_raw)  # type: ignore[arg-type]

    # validate_order catches duplicate keys, bad origins/ranks, summary mismatch, missing/orphan cards, cycles, early depth
    bad_manifest = DeckOrder(
        schema_version=99,
        policy=OrderPolicy(
            a1_floor=0, min_lead_time=1, max_depth_early=1, max_depth_deck=3
        ),
        summary=OrderSummary(
            total_count=99, core_count=0, pulled_forward_count=0, added_root_count=0
        ),
        sign_off=OrderSignOff(
            signed_off_by="tester",
            signed_off_at="2026-12-03T00:00:00Z",
            order_sha256="deadbeef",
            core_count=99,
            added_root_count=99,
        ),
        scheduling_overrides=SchedulingOverrides(),
        order=[
            OrderEntry(key="A|noun|m", origin="core", freq_rank=0),
            OrderEntry(key="A|noun|m", origin="bogus", freq_rank=1),
            OrderEntry(key="B|noun|m", origin="added_root", freq_rank=5, lemma_rank=0),
        ],
    )
    bad_cards = {
        "A|noun|m": Card(
            canonical_key="A|noun|m",
            lemma="A",
            pos="noun",
            ipa="a",
            parts=[
                CardPart(text="B", role="promotable", ref="B|noun|m", gloss="b"),
                CardPart(
                    text="Ghost", role="promotable", ref="Ghost|noun|m", gloss="g"
                ),
            ],
            definition="a",
            example=CardExample(de="Der **A**.", en="The A."),
        ),
        "B|noun|m": Card(
            canonical_key="B|noun|m",
            lemma="B",
            pos="noun",
            ipa="b",
            parts=[CardPart(text="A", role="promotable", ref="A|noun|m", gloss="a")],
            definition="b",
            example=CardExample(de="Der **B**.", en="The B."),
        ),
        "Orphan|noun|m": _sample_noun("Orphan|noun|m", "Orphan"),
    }
    res = validate_order(bad_manifest, bad_cards, require_sign_off=True)
    assert not res.ok
    assert any("Duplicate key" in e for e in res.errors)
    assert any("invalid origin" in e for e in res.errors)
    assert any("added_root" in e and "freq_rank: null" in e for e in res.errors)
    assert any("summary mismatch" in e for e in res.errors)
    assert any(
        "Card Source key absent from Deck Order: Orphan|noun|m" in e for e in res.errors
    )
    assert any("Ghost|noun|m" in e for e in res.errors)
    assert any("cycle" in e.lower() for e in res.errors)

    # validate_deck missing & malformed order file
    cards_dir = tmp_path / "deck_err" / "cards"
    save_cards({"Mensch|noun|m": c}, cards_dir)
    assert not validate_deck(cards_dir, tmp_path / "no_order.yaml").ok
    corrupt_order = tmp_path / "corrupt_order.yaml"
    corrupt_order.write_text("schema_version: 99\n", encoding="utf-8")
    assert not validate_deck(cards_dir, corrupt_order).ok


def test_three_lane_memory_hook_fields_round_trip_and_grammar_refresh(
    tmp_path: Path,
) -> None:
    from anki_german.store import HOOK_YAML_FIELDS

    assert HOOK_YAML_FIELDS == frozenset({"mnemonic", "hook_vivid", "hook_gender"})
    assert CARD_SCHEMA_VERSION == 1

    card = Card(
        canonical_key="Schild|noun|n",
        lemma="Schild",
        pos="noun",
        ipa="ʃɪlt",
        morphology={"gender": "n", "article": "das", "plural": "Schilder"},
        definition="sign, signboard",
        example=CardExample(
            de="Das **Schild** zeigt den Weg.", en="The sign shows the way."
        ),
        mnemonic="A roadside sign shields travelers from getting lost.",
        hook_vivid="A giant neon street sign clicks shut like a medieval visor over a glowing highway.",
        hook_gender="Picture a neutral metal signpost stamped with 'das Schild' (contrast der Schild = knight's shield).",
    )

    d = card.to_dict()
    assert d["mnemonic"] == card.mnemonic
    assert d["hook_vivid"] == card.hook_vivid
    assert d["hook_gender"] == card.hook_gender

    # Save & reload preserves all 3 lanes cleanly
    cards_dir = tmp_path / "cards"
    save_cards({"Schild|noun|n": card}, cards_dir)
    reloaded = load_cards(cards_dir)["Schild|noun|n"]
    assert reloaded.mnemonic == card.mnemonic
    assert reloaded.hook_vivid == card.hook_vivid
    assert reloaded.hook_gender == card.hook_gender

    # Empty/None hook fields are omitted on serialization
    bare = _sample_noun()
    bare_dict = bare.to_dict()
    assert "mnemonic" not in bare_dict
    assert "hook_vivid" not in bare_dict
    assert "hook_gender" not in bare_dict

    # Non-string hook values in YAML fail cleanly in from_dict
    for field_name in ("mnemonic", "hook_vivid", "hook_gender"):
        bad = bare.to_dict()
        bad[field_name] = ["not", "a", "string"]
        with pytest.raises(StoreValidationError, match=field_name):
            Card.from_dict("Mensch|noun|m", bad)

    # Grammar refresh preserves all three hook fields untouched
    refreshed, updated, skipped = refresh_card_grammar(
        card,
        {
            "ipa": "ʃɪltː",
            "mnemonic": "should be ignored",
            "hook_vivid": "should be ignored",
            "hook_gender": "should be ignored",
        },
    )
    assert updated == ["ipa"]
    assert skipped == []
    assert refreshed.mnemonic == card.mnemonic
    assert refreshed.hook_vivid == card.hook_vivid
    assert refreshed.hook_gender == card.hook_gender


def test_validate_card_enforces_hook_plain_text_control_chars_and_gender_scope() -> (
    None
):
    # Valid singular noun with all three hook fields passes cleanly
    valid_noun = _sample_noun("Ende|noun|n", "Ende")
    valid_noun.morphology = {"gender": "n", "article": "das", "plural": "Enden"}
    valid_noun.mnemonic = "Close to English end, marking where a path stops."
    valid_noun.hook_vivid = (
        "A green finish ribbon snaps across a racetrack shouting END."
    )
    valid_noun.hook_gender = "A neutral green finish line bears the label das Ende."
    assert validate_card(valid_noun) == []

    # Raw HTML rejected in hook_vivid and hook_gender
    for field_name in ("mnemonic", "hook_vivid", "hook_gender"):
        bad_html = _sample_noun("Ende|noun|n", "Ende")
        bad_html.morphology = {"gender": "n", "article": "das"}
        setattr(bad_html, field_name, "Picture <b>das Ende</b> clearly.")
        errs = validate_card(bad_html)
        assert any("raw HTML" in e and field_name in e for e in errs)

    # Stray Markdown rejected in all three hook fields
    for field_name in ("mnemonic", "hook_vivid", "hook_gender"):
        bad_md = _sample_noun("Ende|noun|n", "Ende")
        bad_md.morphology = {"gender": "n", "article": "das"}
        setattr(bad_md, field_name, "Picture **das Ende** clearly.")
        errs = validate_card(bad_md)
        assert any(field_name in e and "Markdown" in e for e in errs)

    # Forbidden control chars & replacement char rejected across all three hook fields
    for field_name, bad_val in (
        ("mnemonic", "Line one\nLine two"),
        ("hook_vivid", "Broken\x07bell sound"),
        ("hook_gender", "Bad\ufffdchar in das Ende"),
        ("hook_vivid", "Delete\x7fchar"),
    ):
        bad_ctrl = _sample_noun("Ende|noun|n", "Ende")
        bad_ctrl.morphology = {"gender": "n", "article": "das"}
        setattr(bad_ctrl, field_name, bad_val)
        errs = validate_card(bad_ctrl)
        assert any(field_name in e and "control" in e.lower() for e in errs)

    # Gender Anchor scope: rejected on non-noun
    verb_with_gender = Card(
        canonical_key="gehen|verb|insep",
        lemma="gehen",
        pos="verb",
        ipa="ˈɡeːən",
        definition="to go",
        example=CardExample(de="Wir **gehen** heim.", en="We go home."),
        hook_gender="Not allowed on a verb.",
    )
    assert any("hook_gender" in e for e in validate_card(verb_with_gender))

    # Gender Anchor scope: rejected on plural-only (pl) noun
    pl_noun = Card(
        canonical_key="Eltern|noun|pl",
        lemma="Eltern",
        pos="noun",
        ipa="ˈɛltɐn",
        morphology={"gender": "pl", "article": "die", "pluralia_tantum": True},
        definition="parents",
        example=CardExample(de="Meine **Eltern** kommen.", en="My parents are coming."),
        hook_gender="Always die Eltern.",
    )
    assert any("hook_gender" in e for e in validate_card(pl_noun))

    # Gender Anchor scope: rejected on articleless proper noun
    proper_noun = Card(
        canonical_key="Deutschland|noun|n",
        lemma="Deutschland",
        pos="noun",
        ipa="ˈdɔɪ̯tʃlant",
        morphology={"gender": "n", "article": "das"},
        definition="Germany",
        example=CardExample(de="Ich lebe in **Deutschland**.", en="I live in Germany."),
        hook_gender="Neutral das Deutschland.",
    )
    assert any("hook_gender" in e for e in validate_card(proper_noun))

    # Gender Anchor scope: rejected on noun missing singular gender
    no_gender_noun = Card(
        canonical_key="Testwort|noun|",
        lemma="Testwort",
        pos="noun",
        ipa="tɛst",
        morphology={},
        definition="test word",
        example=CardExample(de="Ein **Testwort** hilft.", en="A test word helps."),
        hook_gender="Some gender cue.",
    )
    assert any("hook_gender" in e for e in validate_card(no_gender_noun))


def test_update_card_hooks_in_store_respects_locked_fields_and_dry_run(
    tmp_path: Path,
) -> None:
    from anki_german.store import HookUpdateReport, update_card_hooks_in_store

    cards_dir = tmp_path / "cards"
    c1 = _sample_noun("Ende|noun|n", "Ende")
    c1.morphology = {"gender": "n", "article": "das", "plural": "Enden"}
    c1.mnemonic = "Old grounded hook."
    c1.locked_fields = ["mnemonic"]

    c2 = _sample_noun("Butter|noun|f", "Butter")
    c2.morphology = {"gender": "f", "article": "die"}
    c2.hook_vivid = "Old vivid scene."
    save_cards({"Ende|noun|n": c1, "Butter|noun|f": c2}, cards_dir)

    updates = {
        "Ende|noun|n": {
            "mnemonic": "Attempted overwrite of locked hook.",
            "hook_gender": "Picture a red-free neutral green sign reading das Ende.",
        },
        "Butter|noun|f": {
            "hook_vivid": "",  # clear existing hook_vivid
            "hook_gender": "A crimson ribbon wraps a stick of die Butter.",
        },
        "Ghost|noun|m": {"mnemonic": "Missing card."},
    }

    # Dry run does not mutate YAML on disk
    dry_report = update_card_hooks_in_store(cards_dir, updates, dry_run=True)
    assert isinstance(dry_report, HookUpdateReport)
    assert dry_report.updated_cards["Ende|noun|n"] == ["hook_gender"]
    assert dry_report.skipped_locked["Ende|noun|n"] == ["mnemonic"]
    assert dry_report.updated_cards["Butter|noun|f"] == ["hook_vivid", "hook_gender"]
    assert dry_report.missing_keys == ["Ghost|noun|m"]
    assert load_cards(cards_dir)["Ende|noun|n"].hook_gender is None

    # Real run writes atomically while preserving locked mnemonic and clearing empty hook_vivid
    real_report = update_card_hooks_in_store(cards_dir, updates, dry_run=False)
    assert real_report.updated_cards["Ende|noun|n"] == ["hook_gender"]
    reloaded = load_cards(cards_dir)
    assert reloaded["Ende|noun|n"].mnemonic == "Old grounded hook."
    assert (
        reloaded["Ende|noun|n"].hook_gender
        == "Picture a red-free neutral green sign reading das Ende."
    )
    assert reloaded["Butter|noun|f"].hook_vivid is None
    assert (
        reloaded["Butter|noun|f"].hook_gender
        == "A crimson ribbon wraps a stick of die Butter."
    )

    # Non-hook field update is rejected cleanly
    with pytest.raises(StoreValidationError, match="non-hook"):
        update_card_hooks_in_store(
            cards_dir,
            {"Butter|noun|f": {"definition": "not allowed"}},
        )

    # Invalid hook prose (e.g. Markdown) fails validation cleanly before writing
    with pytest.raises(StoreValidationError, match="Markdown"):
        update_card_hooks_in_store(
            cards_dir,
            {"Butter|noun|f": {"hook_vivid": "A **bold** butter stick."}},
        )
