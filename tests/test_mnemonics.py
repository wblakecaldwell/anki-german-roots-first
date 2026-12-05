"""Offline unit tests for shared Memory Hooks QA helpers (`src/anki_german/mnemonics.py`)."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from anki_german.cli import main as cli_main
from anki_german.mnemonics import (
    CANONICAL_HOOK_LANES,
    FALSE_FRIENDS_WATCHLIST,
    HOOK_LANES,
    DeckTriageContext,
    HookLaneConfig,
    HookValidationResult,
    LaneTriageSummary,
    LengthBounds,
    TriageDecision,
    TriagePreviewReport,
    build_deck_triage_context,
    build_triage_preview,
    check_cross_lane_overlap,
    check_gender_article_consistency,
    check_hook_anchor,
    check_no_fabricated_etymology,
    is_boilerplate_opener,
    parse_hook_lanes,
    triage_card_for_lane,
    validate_hook_candidate,
    validate_lane_hook,
)
from anki_german.store import (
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
)


def _make_card(
    key: str,
    lemma: str,
    pos: str = "noun",
    *,
    gender: str | None = None,
    definition: str = "test gloss",
    story: str | None = "An etymology story from Wiktionary.",
    parts: list[CardPart] | None = None,
    disambig_hint: str | None = None,
    mnemonic: str | None = None,
    hook_vivid: str | None = None,
    hook_gender: str | None = None,
    locked_fields: list[str] | None = None,
) -> Card:
    morph = {}
    if gender:
        article = {"m": "der", "f": "die", "n": "das", "pl": "die"}.get(gender, "")
        morph = {"gender": gender, "article": article}
    return Card(
        canonical_key=key,
        lemma=lemma,
        pos=pos,
        ipa="tɛst",
        morphology=morph,
        definition=definition,
        example=CardExample(
            de=f"Das Wort **{lemma}** ist hier.", en="The word is here."
        ),
        parts=list(parts) if parts else [],
        disambig_hint=disambig_hint,
        story=(
            CardStory(text=story, wiktionary_quote="From Wiktionary.")
            if story is not None
            else None
        ),
        mnemonic=mnemonic,
        hook_vivid=hook_vivid,
        hook_gender=hook_gender,
        locked_fields=list(locked_fields) if locked_fields else [],
    )


def test_check_no_fabricated_etymology_blocks_invented_origin_claims() -> None:
    assert check_no_fabricated_etymology("") == (True, "ok")
    assert check_no_fabricated_etymology(
        "Link Krieg (war) to a noisy creak of iron armor before battle."
    ) == (True, "ok")

    for bad_text in (
        "Krieg comes from Old High German krig meaning stubbornness.",
        "This word is derived from Latin finis.",
        "It originally meant a wooden plank in Proto-Germanic.",
        "Schuld is cognate with English should.",
        "Built from the Greek root for light.",
        "Stems from Middle High German usage.",
    ):
        ok, reason = check_no_fabricated_etymology(bad_text)
        assert not ok, f"Expected rejection for: {bad_text!r}"
        assert reason.startswith("fabricated_etymology:")


def test_check_gender_article_consistency_enforces_scope_and_article_match() -> None:
    ende = _make_card("Ende|noun|n", "Ende", "noun", gender="n")
    assert check_gender_article_consistency("", ende) == (True, "ok")
    assert check_gender_article_consistency(
        "Picture a green finish ribbon stamped with das Ende.", ende
    ) == (True, "ok")

    # Missing expected article fails
    ok, reason = check_gender_article_consistency(
        "Picture a green finish ribbon at the end.", ende
    )
    assert not ok
    assert "missing_article" in reason

    # Conflicting article fails on non-homograph noun
    ok, reason = check_gender_article_consistency(
        "Think of der Ende even though das Ende is neuter.", ende
    )
    assert not ok
    assert "conflicting_article" in reason

    # Multi-gender homograph allows contrasting partner article when expected article is present
    see_m = _make_card("See|noun|m", "See", "noun", gender="m")
    assert check_gender_article_consistency(
        "Blue alpine lake: der See (contrast die See for the open ocean).",
        see_m,
        is_multi_gender_homograph=True,
    ) == (True, "ok")

    # Even on a homograph, omitting the card's own expected article fails
    ok_missing, reason_missing = check_gender_article_consistency(
        "Open ocean is die See.",
        see_m,
        is_multi_gender_homograph=True,
    )
    assert not ok_missing
    assert "missing_article" in reason_missing

    # Scope enforcement: non-noun, plural-only, articleless proper noun, missing gender
    verb = _make_card("gehen|verb|insep", "gehen", "verb")
    assert not check_gender_article_consistency("Use der gehen.", verb)[0]

    eltern = _make_card("Eltern|noun|pl", "Eltern", "noun", gender="pl")
    assert not check_gender_article_consistency("Always die Eltern.", eltern)[0]

    de_noun = _make_card("Deutschland|noun|n", "Deutschland", "noun", gender="n")
    assert not check_gender_article_consistency("Neutral das Deutschland.", de_noun)[0]

    no_gender = _make_card("Test|noun|", "Test", "noun", gender=None)
    assert not check_gender_article_consistency("Use das Test.", no_gender)[0]


def test_hook_lanes_registry_and_lane_parsing() -> None:
    assert CANONICAL_HOOK_LANES == ("grounded", "vivid", "gender")
    assert tuple(HOOK_LANES.keys()) == ("grounded", "vivid", "gender")

    grounded = HOOK_LANES["grounded"]
    assert isinstance(grounded, HookLaneConfig)
    assert grounded.yaml_field == "mnemonic"
    assert grounded.anki_field == "Mnemonic"
    assert grounded.badge == "HK"
    assert grounded.default_temperature == 0.35
    assert grounded.length_bounds == LengthBounds(
        min_chars=12, max_chars=180, max_words=30, max_sentences=2
    )

    vivid = HOOK_LANES["vivid"]
    assert vivid.yaml_field == "hook_vivid"
    assert vivid.anki_field == "HookVivid"
    assert vivid.badge == "VS"
    assert vivid.default_temperature == 0.70
    assert vivid.length_bounds == LengthBounds(
        min_chars=12, max_chars=220, max_words=38, max_sentences=2
    )

    gender = HOOK_LANES["gender"]
    assert gender.yaml_field == "hook_gender"
    assert gender.anki_field == "HookGender"
    assert gender.badge == "GN"
    assert gender.default_temperature == 0.35
    assert gender.length_bounds == LengthBounds(
        min_chars=12, max_chars=150, max_words=25, max_sentences=1
    )

    assert parse_hook_lanes(None) == ("grounded", "vivid", "gender")
    assert parse_hook_lanes("grounded, gender, grounded") == ("grounded", "gender")
    assert parse_hook_lanes(["vivid", "grounded"]) == ("vivid", "grounded")
    with pytest.raises(ValueError, match="Unknown Memory Hook lane"):
        parse_hook_lanes("grounded,bogus")
    with pytest.raises(ValueError, match="At least one Memory Hook lane"):
        parse_hook_lanes(" , ")


def test_build_deck_triage_context_detects_multi_gender_homographs() -> None:
    see_m = _make_card("See|noun|m", "See", "noun", gender="m", definition="lake")
    see_f = _make_card("See|noun|f", "See", "noun", gender="f", definition="sea, ocean")
    eltern = _make_card(
        "Eltern|noun|pl", "Eltern", "noun", gender="pl", definition="parents"
    )
    tisch = _make_card("Tisch|noun|m", "Tisch", "noun", gender="m", definition="table")
    # Even if a noun had a plural-only twin with the same lemma, only m/f/n count
    ctx = build_deck_triage_context(
        [see_m, see_f, eltern, tisch],
        order_positions={"See|noun|m": 250, "Tisch|noun|m": 120},
    )
    assert isinstance(ctx, DeckTriageContext)
    assert ctx.multi_gender_noun_lemmas == frozenset({"See"})
    assert [c.canonical_key for c in ctx.homograph_partners_by_lemma["See"]] == [
        "See|noun|f",
        "See|noun|m",
    ]
    assert ctx.order_positions["See|noun|m"] == 250
    assert "Tisch" not in ctx.multi_gender_noun_lemmas

    # Also accepts mapping keyed by canonical_key
    ctx_map = build_deck_triage_context({"See|noun|m": see_m, "See|noun|f": see_f})
    assert ctx_map.multi_gender_noun_lemmas == frozenset({"See"})


def test_meaning_lane_triage_skips_only_obvious_and_never_false_skips_opaque_compounds() -> (
    None
):
    winter = _make_card(
        "Winter|noun|m", "Winter", "noun", gender="m", definition="winter"
    )
    warm = _make_card("warm|adj|", "warm", "adj", definition="warm; mildly hot")
    arm = _make_card("Arm|noun|m", "Arm", "noun", gender="m", definition="arm")
    article = _make_card("der|article|", "der", "article", definition="the")
    article_disambig = _make_card(
        "ein|article|",
        "ein",
        "article",
        definition="a, an",
        disambig_hint="indefinite article",
    )
    num = _make_card("drei|num|", "drei", "num", definition="three")
    geburtstag = _make_card(
        "Geburtstag|noun|m",
        "Geburtstag",
        "noun",
        gender="m",
        definition="birthday",
        parts=[
            CardPart("Geburt", "promotable", "Geburt|noun|f", gloss="birth"),
            CardPart("Tag", "promotable", "Tag|noun|m", gloss="day (a 24-hour period)"),
        ],
    )
    wochenende = _make_card(
        "Wochenende|noun|n",
        "Wochenende",
        "noun",
        gender="n",
        definition="weekend",
        parts=[
            CardPart("Woche", "promotable", "Woche|noun|f", gloss="week"),
            CardPart("Ende", "promotable", "Ende|noun|n", gloss="end, finish"),
        ],
    )
    vorschlag = _make_card(
        "Vorschlag|noun|m",
        "Vorschlag",
        "noun",
        gender="m",
        definition="suggestion, proposal",
        parts=[
            CardPart("vor", "promotable", "vor|prep|", gloss="in front of, ahead of"),
            CardPart("Schlag", "promotable", "Schlag|noun|m", gloss="blow, hit"),
        ],
    )
    umstand = _make_card(
        "Umstand|noun|m",
        "Umstand",
        "noun",
        gender="m",
        definition="circumstance, situation",
        parts=[
            CardPart("um", "promotable", "um|prep|", gloss="about"),
            CardPart(
                "Stand",
                "promotable",
                "Stand|noun|m",
                gloss="standing, status, situation",
            ),
        ],
    )
    unterricht = _make_card(
        "Unterricht|noun|m",
        "Unterricht",
        "noun",
        gender="m",
        definition="lesson, class",
        parts=[
            CardPart("unter", "promotable", "unter|prep|", gloss="under"),
            CardPart(
                "richten",
                "promotable",
                "richten|verb|insep",
                gloss="to direct, to point",
            ),
        ],
    )
    bundesliga = _make_card(
        "Bundesliga|noun|f",
        "Bundesliga",
        "noun",
        gender="f",
        definition="national sports league",
        parts=[
            CardPart(
                "Bund",
                "promotable",
                "Bund|noun|m",
                gloss="alliance, federation, league",
            ),
            CardPart("Liga", "promotable", "Liga|noun|f", gloss="league"),
        ],
    )
    gift = _make_card(
        "Gift|noun|n",
        "Gift",
        "noun",
        gender="n",
        definition="poison (not a gift)",
    )
    krieg = _make_card(
        "Krieg|noun|m", "Krieg", "noun", gender="m", definition="war", story=None
    )
    geraet = _make_card(
        "Gerät|noun|n",
        "Gerät",
        "noun",
        gender="n",
        definition="device, appliance",
        parts=[
            CardPart("ge-", "affix"),
            CardPart("rät", "excluded", reason="opaque", gloss="counsel, supply"),
        ],
    )
    tisch_early = _make_card(
        "Tisch|noun|m", "Tisch", "noun", gender="m", definition="table"
    )
    stuhl_late = _make_card(
        "Stuhl|noun|m", "Stuhl", "noun", gender="m", definition="chair"
    )

    all_cards = [
        winter,
        warm,
        arm,
        article,
        article_disambig,
        num,
        geburtstag,
        wochenende,
        vorschlag,
        umstand,
        unterricht,
        bundesliga,
        gift,
        krieg,
        geraet,
        tisch_early,
        stuhl_late,
    ]
    ctx = build_deck_triage_context(
        all_cards,
        order_positions={
            "Tisch|noun|m": 120,
            "Stuhl|noun|m": 1200,
            "Vorschlag|noun|m": 900,
            "Umstand|noun|m": 901,
            "Unterricht|noun|m": 902,
            "Bundesliga|noun|f": 903,
            "Arm|noun|m": 904,
            "Gift|noun|n": 905,
            "Krieg|noun|m": 906,
            "Gerät|noun|n": 907,
        },
    )

    assert "gift" in FALSE_FRIENDS_WATCHLIST
    assert "bekommen" in FALSE_FRIENDS_WATCHLIST

    for lane in ("grounded", "vivid"):
        # Obvious skips
        d_winter = triage_card_for_lane(winter, lane, ctx)
        assert isinstance(d_winter, TriageDecision)
        assert d_winter.tier == "skip_obvious"
        assert triage_card_for_lane(warm, lane, ctx).tier == "skip_obvious"
        assert triage_card_for_lane(article, lane, ctx).tier == "skip_obvious"
        assert triage_card_for_lane(num, lane, ctx).tier == "skip_obvious"
        assert triage_card_for_lane(geburtstag, lane, ctx).tier == "skip_obvious"
        assert triage_card_for_lane(wochenende, lane, ctx).tier == "skip_obvious"

        # Disambiguated closed-class and short (<4 char) cognates are NOT skipped
        assert triage_card_for_lane(article_disambig, lane, ctx).tier != "skip_obvious"
        assert triage_card_for_lane(arm, lane, ctx).tier == "standard_review"

        # Opaque compounds sharing a 2-root structure are NEVER false-skipped
        for opaque in (vorschlag, umstand, unterricht, bundesliga):
            dec = triage_card_for_lane(opaque, lane, ctx)
            assert dec.tier == "standard_review", (
                f"Expected standard_review for {opaque.canonical_key}, got {dec}"
            )

        # High priority triggers: false friend (even if lemma word appears in definition),
        # no story, excluded root, early deck (<= 500)
        assert triage_card_for_lane(gift, lane, ctx).tier == "high_priority"
        assert triage_card_for_lane(krieg, lane, ctx).tier == "high_priority"
        assert triage_card_for_lane(geraet, lane, ctx).tier == "high_priority"
        assert triage_card_for_lane(tisch_early, lane, ctx).tier == "high_priority"

        # Standard review for normal late-deck word with story
        assert triage_card_for_lane(stuhl_late, lane, ctx).tier == "standard_review"

    with pytest.raises(ValueError, match="Unknown Memory Hook lane"):
        triage_card_for_lane(stuhl_late, "unknown", ctx)


def test_gender_lane_triage_skips_scope_inherited_suffixes_and_bio_and_flags_traps() -> (
    None
):
    # Scope exclusions
    verb = _make_card("gehen|verb|insep", "gehen", "verb")
    eltern = _make_card("Eltern|noun|pl", "Eltern", "noun", gender="pl")
    proper = _make_card("Deutschland|noun|n", "Deutschland", "noun", gender="n")
    no_gender = _make_card("Test|noun|", "Test", "noun", gender=None)

    # Multi-gender homographs (including Moment which also matches -ment)
    see_m = _make_card("See|noun|m", "See", "noun", gender="m", definition="lake")
    see_f = _make_card("See|noun|f", "See", "noun", gender="f", definition="sea")
    moment_m = _make_card(
        "Moment|noun|m", "Moment", "noun", gender="m", definition="moment"
    )
    moment_n = _make_card(
        "Moment|noun|n", "Moment", "noun", gender="n", definition="momentum"
    )

    # Inherited-gender compounds vs gender-breaking compound
    tuer = _make_card("Tür|noun|f", "Tür", "noun", gender="f", definition="door")
    haustuer = _make_card(
        "Haustür|noun|f",
        "Haustür",
        "noun",
        gender="f",
        definition="front door",
        parts=[
            CardPart("Haus", "promotable", "Haus|noun|n", gloss="house"),
            CardPart("Tür", "promotable", "Tür|noun|f", gloss="door"),
        ],
    )
    zimmer = _make_card(
        "Zimmer|noun|n", "Zimmer", "noun", gender="n", definition="room"
    )
    schlafzimmer = _make_card(
        "Schlafzimmer|noun|n",
        "Schlafzimmer",
        "noun",
        gender="n",
        definition="bedroom",
        parts=[
            CardPart("Schlaf", "promotable", "Schlaf|noun|m", gloss="sleep"),
            CardPart("Zimmer", "promotable", "Zimmer|noun|n", gloss="room"),
        ],
    )
    teil = _make_card("Teil|noun|m", "Teil", "noun", gender="m", definition="part")
    gegenteil = _make_card(
        "Gegenteil|noun|n",
        "Gegenteil",
        "noun",
        gender="n",
        definition="opposite",
        parts=[
            CardPart("gegen", "promotable", "gegen|prep|", gloss="against"),
            CardPart("Teil", "promotable", "Teil|noun|m", gloss="part"),
        ],
    )

    # Reliable suffixes (all 15) matching expected gender
    suffix_expected = [
        _make_card("Freiheit|noun|f", "Freiheit", "noun", gender="f"),
        _make_card("Möglichkeit|noun|f", "Möglichkeit", "noun", gender="f"),
        _make_card("Freundschaft|noun|f", "Freundschaft", "noun", gender="f"),
        _make_card("Realität|noun|f", "Realität", "noun", gender="f"),
        _make_card("Zeitung|noun|f", "Zeitung", "noun", gender="f"),
        _make_card("Nation|noun|f", "Nation", "noun", gender="f"),
        _make_card("Konferenz|noun|f", "Konferenz", "noun", gender="f"),
        _make_card("Musik|noun|f", "Musik", "noun", gender="f"),
        _make_card("Mädchen|noun|n", "Mädchen", "noun", gender="n"),
        _make_card("Fräulein|noun|n", "Fräulein", "noun", gender="n"),
        _make_card("Dokument|noun|n", "Dokument", "noun", gender="n"),
        _make_card("Frühling|noun|m", "Frühling", "noun", gender="m"),
        _make_card("Tourismus|noun|m", "Tourismus", "noun", gender="m"),
        _make_card("Ingenieur|noun|m", "Ingenieur", "noun", gender="m"),
        _make_card("Motor|noun|m", "Motor", "noun", gender="m"),
    ]

    # Suffix exceptions
    suffix_exceptions = [
        _make_card("Sprung|noun|m", "Sprung", "noun", gender="m"),
        _make_card("Stadion|noun|n", "Stadion", "noun", gender="n"),
        _make_card("Labor|noun|n", "Labor", "noun", gender="n"),
        _make_card("Kuchen|noun|m", "Kuchen", "noun", gender="m"),
        _make_card("Streik|noun|m", "Streik", "noun", gender="m"),
        _make_card("Zement|noun|m", "Zement", "noun", gender="m"),
    ]

    # Short root ending in -or that is NOT the Latin -or suffix
    tor = _make_card("Tor|noun|n", "Tor", "noun", gender="n", definition="gate, goal")

    # Biological-gender person nouns (including Mutter/Tochter/Schwester in -er and Junge in -e)
    bio_nouns = [
        _make_card("Mann|noun|m", "Mann", "noun", gender="m"),
        _make_card("Frau|noun|f", "Frau", "noun", gender="f"),
        _make_card("Mutter|noun|f", "Mutter", "noun", gender="f"),
        _make_card("Tochter|noun|f", "Tochter", "noun", gender="f"),
        _make_card("Schwester|noun|f", "Schwester", "noun", gender="f"),
        _make_card("Junge|noun|m", "Junge", "noun", gender="m"),
        _make_card("Königin|noun|f", "Königin", "noun", gender="f"),
    ]

    # -e and -er traps
    e_er_traps = [
        _make_card("Auge|noun|n", "Auge", "noun", gender="n"),
        _make_card("Käse|noun|m", "Käse", "noun", gender="m"),
        _make_card("Ende|noun|n", "Ende", "noun", gender="n"),
        _make_card("Butter|noun|f", "Butter", "noun", gender="f"),
        _make_card("Messer|noun|n", "Messer", "noun", gender="n"),
    ]

    # Standard singular nouns
    standard_nouns = [
        _make_card("Tisch|noun|m", "Tisch", "noun", gender="m"),
        _make_card("Buch|noun|n", "Buch", "noun", gender="n"),
        _make_card("Lampe|noun|f", "Lampe", "noun", gender="f"),
        _make_card("Keller|noun|m", "Keller", "noun", gender="m"),
        _make_card("Mond|noun|m", "Mond", "noun", gender="m"),
    ]

    all_cards = [
        verb,
        eltern,
        proper,
        no_gender,
        see_m,
        see_f,
        moment_m,
        moment_n,
        tuer,
        haustuer,
        zimmer,
        schlafzimmer,
        teil,
        gegenteil,
        tor,
        *suffix_expected,
        *suffix_exceptions,
        *bio_nouns,
        *e_er_traps,
        *standard_nouns,
    ]
    ctx = build_deck_triage_context(all_cards)

    # 1. Scope skips
    for c in (verb, eltern, proper, no_gender):
        assert triage_card_for_lane(c, "gender", ctx).tier == "skip_obvious", (
            c.canonical_key
        )

    # 2. Multi-gender homographs ALWAYS high_priority (even Moment|noun|n)
    for c in (see_m, see_f, moment_m, moment_n):
        dec = triage_card_for_lane(c, "gender", ctx)
        assert dec.tier == "high_priority", dec
        assert dec.reason == "multi_gender_homograph"

    # 3. Inherited compounds skip, while base -er trap Zimmer is high_priority
    #    and gender-breaking Gegenteil is NOT skipped
    assert triage_card_for_lane(haustuer, "gender", ctx).tier == "skip_obvious"
    assert triage_card_for_lane(schlafzimmer, "gender", ctx).tier == "skip_obvious"
    assert triage_card_for_lane(zimmer, "gender", ctx).tier == "high_priority"
    assert triage_card_for_lane(gegenteil, "gender", ctx).tier != "skip_obvious"

    # 4. Expected-gender reliable suffixes skip
    for c in suffix_expected:
        dec = triage_card_for_lane(c, "gender", ctx)
        assert dec.tier == "skip_obvious", (
            f"Expected skip for {c.canonical_key}, got {dec}"
        )

    # 5. Suffix exceptions -> high_priority
    for c in suffix_exceptions:
        dec = triage_card_for_lane(c, "gender", ctx)
        assert dec.tier == "high_priority", (
            f"Expected high_priority for {c.canonical_key}, got {dec}"
        )

    # 6. Biological-gender person nouns skip (including Mutter/Junge)
    for c in bio_nouns:
        dec = triage_card_for_lane(c, "gender", ctx)
        assert dec.tier == "skip_obvious", (
            f"Expected bio skip for {c.canonical_key}, got {dec}"
        )

    # 7. -e / -er traps -> high_priority
    for c in e_er_traps:
        dec = triage_card_for_lane(c, "gender", ctx)
        assert dec.tier == "high_priority", (
            f"Expected trap high_priority for {c.canonical_key}, got {dec}"
        )

    # 8. Simple standard nouns + short Tor -> standard_review
    for c in (*standard_nouns, tor):
        dec = triage_card_for_lane(c, "gender", ctx)
        assert dec.tier == "standard_review", (
            f"Expected standard_review for {c.canonical_key}, got {dec}"
        )


def test_is_boilerplate_opener_flags_think_of_variants_only_at_start() -> None:
    assert is_boilerplate_opener("Think of a creaking iron shield before war.")
    assert is_boilerplate_opener("  think of a glowing gift box.")
    assert is_boilerplate_opener('"Think of a bright lamp."')
    assert is_boilerplate_opener("Just think of someone knocking on the door.")
    assert is_boilerplate_opener("Think about a green finish ribbon.")

    assert not is_boilerplate_opener("")
    assert not is_boilerplate_opener("Picture a creaking iron shield before war.")
    assert not is_boilerplate_opener("Link Krieg (war) to a loud creak of armor.")
    assert not is_boilerplate_opener("Learners often think of English gift by mistake.")


def test_check_hook_anchor_requires_concrete_non_trivial_anchor() -> None:
    vorschlag = _make_card(
        "Vorschlag|noun|m",
        "Vorschlag",
        "noun",
        gender="m",
        definition="suggestion, proposal",
    )
    # Empty hook needs no anchor
    assert check_hook_anchor("", "", vorschlag, "grounded") == (True, "ok")

    # Missing or placeholder anchors fail
    ok, reason = check_hook_anchor(
        "", "Pitch a bold idea forward.", vorschlag, "grounded"
    )
    assert not ok and reason == "missing_anchor"

    for bad in ("none", "N/A", "na", "null", "-", "x"):
        ok, reason = check_hook_anchor(
            bad, "Pitch a bold idea forward.", vorschlag, "grounded"
        )
        assert not ok and reason == "trivial_anchor", bad

    # Verbatim lemma or display_word fails
    for bad in ("Vorschlag", "vorschlag", "der Vorschlag", "DER VORSCHLAG!"):
        ok, reason = check_hook_anchor(
            bad, "Pitch a bold idea forward.", vorschlag, "grounded"
        )
        assert not ok and reason == "anchor_copies_lemma", bad

    # Verbatim definition or single definition sense fails
    for bad in ("suggestion, proposal", "suggestion", "proposal"):
        ok, reason = check_hook_anchor(
            bad, "Pitch a bold idea forward.", vorschlag, "grounded"
        )
        assert not ok and reason == "anchor_copies_definition", bad

    # Concrete anchor passes
    assert check_hook_anchor(
        "pitching a mallet strike forward onto the meeting table",
        "Picture slapping a wooden suggestion onto the boardroom table.",
        vorschlag,
        "grounded",
    ) == (True, "ok")


def test_check_cross_lane_overlap_flags_clones_and_allows_distinct_scenes() -> None:
    grounded = "Gift looks like English gift, so picture a wrapped box stamped poison."
    cloned_vivid = (
        "A giant wrapped box stamped poison looks like an English gift on your desk."
    )
    distinct_vivid = (
        "A neon green spider pours bubbling venom into a sparkling birthday cupcake."
    )

    assert check_cross_lane_overlap("", distinct_vivid, lemma="Gift") == (0.0, False)
    assert check_cross_lane_overlap(grounded, "", lemma="Gift") == (0.0, False)

    same_score, same_flag = check_cross_lane_overlap(grounded, grounded, lemma="Gift")
    assert same_score == 1.0 and same_flag is True

    clone_score, clone_flag = check_cross_lane_overlap(
        grounded, cloned_vivid, lemma="Gift"
    )
    assert clone_score >= 0.50 and clone_flag is True
    # Symmetric check
    assert check_cross_lane_overlap(cloned_vivid, grounded, lemma="Gift") == (
        clone_score,
        clone_flag,
    )

    dist_score, dist_flag = check_cross_lane_overlap(
        grounded, distinct_vivid, lemma="Gift"
    )
    assert dist_score < 0.50 and dist_flag is False


def test_validate_hook_candidate_enforces_all_per_lane_layer1_qa_gates() -> None:
    assert validate_lane_hook is validate_hook_candidate

    krieg = _make_card("Krieg|noun|m", "Krieg", "noun", gender="m", definition="war")
    ende = _make_card(
        "Ende|noun|n", "Ende", "noun", gender="n", definition="end, finish"
    )
    see_m = _make_card("See|noun|m", "See", "noun", gender="m", definition="lake")

    # Clean empty skip passes
    empty_res = validate_hook_candidate("", card=krieg, lane="grounded")
    assert isinstance(empty_res, HookValidationResult)
    assert empty_res.passed and empty_res.failures == ()

    # Valid grounded, vivid, gender pass
    res_g = validate_hook_candidate(
        "Link Krieg to the loud creak of iron armor marching into battle.",
        card=krieg,
        lane="grounded",
        anchor="creaking iron armor",
    )
    assert res_g.passed and res_g.failures == ()

    # Vivid allows up to 220 chars (>180 grounded limit)
    vivid_200 = (
        "A towering clockwork knight wearing squeaky brass boots marches across a "
        "chessboard while cannons fire giant paper cranes overhead. Every noisy creak "
        "echoes through the canyon at dawn."
    )
    assert 180 < len(vivid_200) <= 220
    assert not validate_hook_candidate(
        vivid_200, card=krieg, lane="grounded", anchor="clockwork knight"
    ).passed
    assert validate_hook_candidate(
        vivid_200, card=krieg, lane="vivid", anchor="clockwork knight"
    ).passed

    # Gender enforces max 1 sentence and <= 150 chars and exact article
    res_gen_ok = validate_hook_candidate(
        "Picture a green finish ribbon stamped with das Ende.",
        card=ende,
        lane="gender",
        anchor="green finish ribbon",
    )
    assert res_gen_ok.passed

    res_gen_two_sents = validate_hook_candidate(
        "Picture a green ribbon for das Ende. It snaps at the finish line.",
        card=ende,
        lane="gender",
        anchor="green finish ribbon",
    )
    assert not res_gen_two_sents.passed
    assert any(f.startswith("too_many_sentences:") for f in res_gen_two_sents.failures)

    # Homograph contrast allowed in gender lane when flagged
    res_homograph = validate_hook_candidate(
        "Blue alpine lake: der See (contrast die See for the open ocean).",
        card=see_m,
        lane="gender",
        anchor="blue alpine lake",
        is_multi_gender_homograph=True,
    )
    assert res_homograph.passed

    # Boilerplate opener enforced in generation mode, soft-only when guard disabled
    think_hook = "Think of a loud creak of iron armor before battle."
    res_bp_strict = validate_hook_candidate(
        think_hook,
        card=krieg,
        lane="grounded",
        anchor="creaking iron armor",
        enforce_boilerplate_guard=True,
    )
    assert not res_bp_strict.passed
    assert res_bp_strict.boilerplate_opener is True
    assert "boilerplate_opener" in res_bp_strict.failures

    res_bp_soft = validate_hook_candidate(
        think_hook,
        card=krieg,
        lane="grounded",
        anchor="creaking iron armor",
        enforce_boilerplate_guard=False,
    )
    assert res_bp_soft.passed
    assert res_bp_soft.boilerplate_opener is True

    # Rejects HTML, Markdown, UK English, fabricated etymology, missing anchor, cross-lane clone
    res_bad = validate_hook_candidate(
        "<b>Krieg</b> comes from Old High German **colour**.",
        card=krieg,
        lane="grounded",
        anchor="",
    )
    assert not res_bad.passed
    assert "raw_html" in res_bad.failures
    assert "markdown" in res_bad.failures
    assert any(f.startswith("uk_spelling:") for f in res_bad.failures)
    assert any(f.startswith("fabricated_etymology:") for f in res_bad.failures)
    assert "missing_anchor" in res_bad.failures

    # Cross-lane overlap gate rejects vivid clone of grounded
    res_overlap = validate_hook_candidate(
        "Picture the loud creak of iron armor marching straight into battle.",
        card=krieg,
        lane="vivid",
        anchor="creaking armor",
        peer_hook="Link Krieg to the loud creak of iron armor marching into battle.",
    )
    assert not res_overlap.passed
    assert res_overlap.cross_lane_overlap >= 0.50
    assert any(f.startswith("cross_lane_overlap:") for f in res_overlap.failures)

    with pytest.raises(ValueError, match="Unknown Memory Hook lane"):
        validate_hook_candidate("Some valid hook text here.", card=krieg, lane="bad")

    # Control char, too-short, too-many-words, and PG checks
    res_ctrl_pg = validate_hook_candidate(
        "What the fuck\x07!",
        card=krieg,
        lane="grounded",
        anchor="loud siren",
    )
    assert not res_ctrl_pg.passed
    assert "invalid_control_chars" in res_ctrl_pg.failures
    assert any(f.startswith("pg_en:") for f in res_ctrl_pg.failures)

    res_short = validate_hook_candidate(
        "Too short.",
        card=krieg,
        lane="grounded",
        anchor="loud siren",
    )
    assert not res_short.passed
    assert any(f.startswith("length_too_short:") for f in res_short.failures)

    many_words = " ".join(["word"] * 26) + " for das Ende."
    res_words = validate_hook_candidate(
        many_words,
        card=ende,
        lane="gender",
        anchor="green ribbon",
    )
    assert not res_words.passed
    assert any(f.startswith("length_too_long_words:") for f in res_words.failures)


def test_build_triage_preview_preserves_full_deck_context_under_keys_and_limit() -> (
    None
):
    see_m = _make_card(
        "See|noun|m",
        "See",
        "noun",
        gender="m",
        definition="lake",
        mnemonic="Think of a calm alpine lake.",
    )
    see_f = _make_card(
        "See|noun|f",
        "See",
        "noun",
        gender="f",
        definition="sea, ocean",
        locked_fields=["mnemonic"],
    )
    winter = _make_card(
        "Winter|noun|m", "Winter", "noun", gender="m", definition="winter"
    )
    vorschlag = _make_card(
        "Vorschlag|noun|m",
        "Vorschlag",
        "noun",
        gender="m",
        definition="suggestion, proposal",
        parts=[
            CardPart("vor", "promotable", "vor|prep|", gloss="in front of"),
            CardPart("Schlag", "promotable", "Schlag|noun|m", gloss="blow, hit"),
        ],
    )
    cards = {c.canonical_key: c for c in (see_m, see_f, winter, vorschlag)}
    positions = {
        "Winter|noun|m": 100,
        "See|noun|m": 600,
        "See|noun|f": 601,
        "Vorschlag|noun|m": 800,
    }

    # Filtering to --keys See|noun|m still detects See as a multi-gender homograph from full deck
    report_key = build_triage_preview(
        cards,
        order_positions=positions,
        lanes="grounded,gender",
        keys=["See|noun|m"],
        mode="refresh-weak",
    )
    assert isinstance(report_key, TriagePreviewReport)
    assert report_key.total_deck_cards == 4
    assert report_key.selected_cards == 1
    assert report_key.multi_gender_homograph_lemmas == ("See",)
    assert isinstance(report_key.by_lane["gender"], LaneTriageSummary)
    assert report_key.by_lane["gender"].high_priority == 1
    assert report_key.by_lane["grounded"].already_populated == 1
    # Think of ... mnemonic is eligible in refresh-weak mode
    assert report_key.by_lane["grounded"].eligible_for_mode == 1

    # Limit follows order_positions (Winter first, then See|noun|m)
    report_lim = build_triage_preview(
        cards,
        order_positions=positions,
        limit=2,
        mode="fill-missing",
    )
    assert report_lim.selected_cards == 2
    assert report_lim.by_lane["grounded"].skip_obvious == 1  # Winter
    assert report_lim.by_lane["grounded"].already_populated == 1  # See|noun|m
    assert (
        report_lim.by_lane["grounded"].eligible_for_mode == 1
    )  # Winter (not populated)

    # Audit-all skips locked fields
    report_audit = build_triage_preview(
        cards, order_positions=positions, mode="audit-all"
    )
    assert report_audit.by_lane["grounded"].locked == 1
    assert report_audit.by_lane["grounded"].eligible_for_mode == 3

    with pytest.raises(ValueError, match="Unknown canonical_key"):
        build_triage_preview(cards, keys=["Missing|noun|m"])
    with pytest.raises(ValueError, match="limit"):
        build_triage_preview(cards, limit=0)
    with pytest.raises(ValueError, match="Unknown mode"):
        build_triage_preview(cards, mode="bogus")


def test_cli_generate_mnemonics_dry_run_previews_without_modifying_yaml(
    tmp_path: Path,
) -> None:
    cards_dir = tmp_path / "cards"
    order_path = tmp_path / "order.yaml"
    cards = [
        _make_card("Winter|noun|m", "Winter", "noun", gender="m", definition="winter"),
        _make_card("See|noun|m", "See", "noun", gender="m", definition="lake"),
        _make_card("See|noun|f", "See", "noun", gender="f", definition="sea, ocean"),
        _make_card(
            "Vorschlag|noun|m",
            "Vorschlag",
            "noun",
            gender="m",
            definition="suggestion, proposal",
            parts=[
                CardPart("vor", "promotable", "vor|prep|", gloss="in front of"),
                CardPart("Schlag", "promotable", "Schlag|noun|m", gloss="blow, hit"),
            ],
        ),
    ]
    save_cards({c.canonical_key: c for c in cards}, cards_dir, write_all_shards=True)
    order = DeckOrder(
        schema_version=1,
        policy=OrderPolicy(),
        summary=OrderSummary(
            total_count=len(cards),
            core_count=len(cards),
            pulled_forward_count=0,
            added_root_count=0,
        ),
        sign_off=OrderSignOff(),
        scheduling_overrides=SchedulingOverrides(),
        order=[
            OrderEntry(
                key=card.canonical_key,
                origin="core",
                freq_rank=idx,
                lemma_rank=idx,
            )
            for idx, card in enumerate(cards, start=1)
        ],
    )
    save_order(order, order_path)

    before_snapshot = {p.name: p.read_bytes() for p in sorted(cards_dir.glob("*.yaml"))}

    runner = CliRunner()

    # Non-dry-run fails gracefully with clear message and zero YAML changes
    res_no_dry = runner.invoke(
        cli_main,
        [
            "generate-mnemonics",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
        ],
    )
    assert res_no_dry.exit_code == 1
    assert "--dry-run" in res_no_dry.output

    # Dry-run succeeds with per-lane Rich breakdown and zero YAML changes
    res_dry = runner.invoke(
        cli_main,
        [
            "generate-mnemonics",
            "--dry-run",
            "--lanes",
            "grounded,gender",
            "--keys",
            "See|noun|m,Vorschlag|noun|m",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--width",
            "120",
        ],
    )
    assert res_dry.exit_code == 0, res_dry.output
    assert "grounded" in res_dry.output
    assert "gender" in res_dry.output
    assert "0 LLM calls" in res_dry.output
    assert "See" in res_dry.output

    # Invalid --lanes exits cleanly with code 1
    res_bad_lane = runner.invoke(
        cli_main,
        [
            "generate-mnemonics",
            "--dry-run",
            "--lanes",
            "not_a_lane",
            "--cards-dir",
            str(cards_dir),
        ],
    )
    assert res_bad_lane.exit_code == 1

    # Verify zero YAML modifications
    after_snapshot = {p.name: p.read_bytes() for p in sorted(cards_dir.glob("*.yaml"))}
    assert after_snapshot == before_snapshot


def test_per_lane_prompts_schemas_and_sha256_fingerprints() -> None:
    from anki_german.mnemonics import (
        build_lane_response_schema,
        build_lane_system_prompt,
        build_lane_user_prompt,
        compute_lane_prompt_sha256,
        compute_lanes_prompt_sha256,
    )

    # Distinct system prompts and strict JSON schemas per canonical lane
    sys_prompts = {
        lane: build_lane_system_prompt(lane) for lane in CANONICAL_HOOK_LANES
    }
    assert len(set(sys_prompts.values())) == 3
    for text in sys_prompts.values():
        assert "US ENGLISH" in text.upper()
        assert "PLAIN TEXT" in text.upper()
        assert "Think of" in text
        assert "anchor" in text.lower()

    grounded_schema = build_lane_response_schema("grounded")
    assert grounded_schema["type"] == "json_schema"
    g_inner = grounded_schema["json_schema"]["schema"]
    assert g_inner["additionalProperties"] is False
    assert set(g_inner["required"]) == {"skip", "anchor", "anchor_type", "hook"}
    assert set(g_inner["properties"]["anchor_type"]["enum"]) == {
        "sound_alike",
        "conceptual_bridge",
        "contrast",
        "compound_bridge",
        "none",
    }

    vivid_schema = build_lane_response_schema("vivid")
    v_inner = vivid_schema["json_schema"]["schema"]
    assert v_inner["additionalProperties"] is False
    assert set(v_inner["required"]) == {"skip", "anchor", "scene_action", "hook"}

    gender_schema = build_lane_response_schema("gender")
    gn_inner = gender_schema["json_schema"]["schema"]
    assert gn_inner["additionalProperties"] is False
    assert set(gn_inner["required"]) == {"skip", "article", "anchor", "hook"}
    assert set(gn_inner["properties"]["article"]["enum"]) == {"der", "die", "das", ""}

    with pytest.raises(ValueError, match="Unknown Memory Hook lane"):
        build_lane_system_prompt("sound_hook")
    with pytest.raises(ValueError, match="Unknown Memory Hook lane"):
        build_lane_response_schema("gender_hook")

    # User prompt includes existing_grounded for vivid and homograph partner context for gender
    see_m = _make_card(
        "See|noun|m", "See", "noun", gender="m", definition="lake", story=None
    )
    see_f = _make_card(
        "See|noun|f", "See", "noun", gender="f", definition="sea, ocean", story=None
    )
    ctx = build_deck_triage_context([see_m, see_f])

    vivid_triage = triage_card_for_lane(see_m, "vivid", ctx)
    vivid_user = build_lane_user_prompt(
        see_m,
        "vivid",
        vivid_triage,
        existing_grounded="Picture a calm alpine lake mirroring the sky.",
        is_multi_gender_homograph=True,
        homograph_partners=(see_f,),
        position=42,
    )
    assert "Picture a calm alpine lake mirroring the sky." in vivid_user
    assert "Deck position: 42" in vivid_user
    assert "die See" in vivid_user and "sea, ocean" in vivid_user

    gender_triage = triage_card_for_lane(see_m, "gender", ctx)
    gender_user = build_lane_user_prompt(
        see_m,
        "gender",
        gender_triage,
        is_multi_gender_homograph=True,
        homograph_partners=(see_f,),
    )
    assert "Target definite article: der" in gender_user
    assert "die See" in gender_user

    # Deterministic, distinct prompt SHA-256 fingerprints
    shas = {lane: compute_lane_prompt_sha256(lane) for lane in CANONICAL_HOOK_LANES}
    assert all(len(val) == 64 for val in shas.values())
    assert len(set(shas.values())) == 3
    assert compute_lane_prompt_sha256("grounded") == shas["grounded"]
    bundle_sha = compute_lanes_prompt_sha256(("grounded", "vivid", "gender"))
    assert len(bundle_sha) == 64
    assert bundle_sha != compute_lanes_prompt_sha256(("grounded", "gender"))


class _FakeLaneLLMRunner:
    """Deterministic fake LLMChatRunner recording calls and serving scripted replies."""

    def __init__(self, replies: list[str]) -> None:
        self._replies = list(replies)
        self.calls: list[dict[str, object]] = []

    def chat_json(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 450,
        response_format: dict[str, object] | None = None,
    ) -> str:
        self.calls.append(
            {
                "messages": [dict(m) for m in messages],
                "temperature": temperature,
                "max_tokens": max_tokens,
                "response_format": response_format,
            }
        )
        if not self._replies:
            raise AssertionError("Fake runner ran out of scripted replies")
        return self._replies.pop(0)


def test_generate_lane_hook_skip_obvious_incurs_zero_llm_calls() -> None:
    from anki_german.mnemonics import generate_lane_hook

    winter = _make_card(
        "Winter|noun|m", "Winter", "noun", gender="m", definition="winter"
    )
    fragen = _make_card(
        "fragen|verb|insep", "fragen", "verb", definition="to ask", story=None
    )
    ctx = build_deck_triage_context([winter, fragen])
    runner = _FakeLaneLLMRunner([])

    res_g = generate_lane_hook(winter, "grounded", context=ctx, runner=runner)
    res_v = generate_lane_hook(winter, "vivid", context=ctx, runner=runner)
    res_gen = generate_lane_hook(fragen, "gender", context=ctx, runner=runner)

    assert runner.calls == []
    for res in (res_g, res_v, res_gen):
        assert res.triage.tier == "skip_obvious"
        assert res.hook == ""
        assert res.anchor == ""
        assert res.skipped is True
        assert res.passed_qa is True
        assert res.attempts == 0
        assert res.retries == 0


def test_generate_lane_hook_per_lane_temps_schemas_and_vivid_context() -> None:
    import json

    from anki_german.mnemonics import (
        build_lane_response_schema,
        generate_lane_hook,
    )

    see_m = _make_card(
        "See|noun|m", "See", "noun", gender="m", definition="lake", story=None
    )
    see_f = _make_card(
        "See|noun|f", "See", "noun", gender="f", definition="sea, ocean", story=None
    )
    ctx = build_deck_triage_context([see_m, see_f])

    runner = _FakeLaneLLMRunner(
        [
            json.dumps(
                {
                    "skip": False,
                    "anchor": "alpine dock",
                    "anchor_type": "conceptual_bridge",
                    "hook": "At an alpine dock, fishermen say der See for a calm freshwater lake.",
                }
            ),
            json.dumps(
                {
                    "skip": False,
                    "anchor": "giant rubber duck",
                    "scene_action": "bouncing across a mountain basin",
                    "hook": "A giant rubber duck bounces across a mountain basin screaming See over the lake.",
                }
            ),
            json.dumps(
                {
                    "skip": False,
                    "article": "der",
                    "anchor": "bearded skipper",
                    "hook": "A bearded skipper steers across der See (lake), contrasting with die See (ocean).",
                }
            ),
        ]
    )

    g_res = generate_lane_hook(see_m, "grounded", context=ctx, runner=runner)
    v_res = generate_lane_hook(
        see_m,
        "vivid",
        context=ctx,
        runner=runner,
        existing_grounded=g_res.hook,
    )
    gn_res = generate_lane_hook(see_m, "gender", context=ctx, runner=runner)

    assert g_res.passed_qa is True and g_res.anchor == "alpine dock"
    assert g_res.anchor_type == "conceptual_bridge"
    assert v_res.passed_qa is True and v_res.anchor == "giant rubber duck"
    assert v_res.scene_action == "bouncing across a mountain basin"
    assert v_res.cross_lane_overlap < 0.50
    assert gn_res.passed_qa is True and gn_res.article == "der"

    assert [c["temperature"] for c in runner.calls] == [0.35, 0.70, 0.35]
    assert runner.calls[0]["response_format"] == build_lane_response_schema("grounded")
    assert runner.calls[1]["response_format"] == build_lane_response_schema("vivid")
    assert runner.calls[2]["response_format"] == build_lane_response_schema("gender")
    assert g_res.hook in runner.calls[1]["messages"][1]["content"]  # type: ignore[index]

    # Explicit temperature override is honored
    override_runner = _FakeLaneLLMRunner(
        [
            json.dumps(
                {
                    "skip": True,
                    "anchor": "",
                    "anchor_type": "none",
                    "hook": "",
                }
            )
        ]
    )
    skip_res = generate_lane_hook(
        see_m, "grounded", context=ctx, runner=override_runner, temperature=0.55
    )
    assert override_runner.calls[0]["temperature"] == 0.55
    assert skip_res.skipped is True
    assert skip_res.passed_qa is True
    assert skip_res.hook == ""
    assert skip_res.attempts == 1


def test_generate_lane_hook_qa_feedback_retries_and_cross_lane_dedup() -> None:
    import json

    from anki_german.mnemonics import generate_lane_hook

    krieg = _make_card(
        "Krieg|noun|m", "Krieg", "noun", gender="m", definition="war", story=None
    )
    ctx = build_deck_triage_context([krieg])

    # Grounded: attempt 1 boilerplate, attempt 2 fabricated etymology, attempt 3 clean
    g_runner = _FakeLaneLLMRunner(
        [
            json.dumps(
                {
                    "skip": False,
                    "anchor": "creaking iron",
                    "anchor_type": "sound_alike",
                    "hook": "Think of creaking iron armor marching into war.",
                }
            ),
            json.dumps(
                {
                    "skip": False,
                    "anchor": "creaking iron",
                    "anchor_type": "sound_alike",
                    "hook": "Krieg comes from Old High German for stubborn battle.",
                }
            ),
            json.dumps(
                {
                    "skip": False,
                    "anchor": "creaking iron",
                    "anchor_type": "sound_alike",
                    "hook": "Hear the loud creak of iron armor whenever Krieg announces war.",
                }
            ),
        ]
    )
    g_res = generate_lane_hook(krieg, "grounded", context=ctx, runner=g_runner)
    assert g_res.passed_qa is True
    assert g_res.attempts == 3
    assert g_res.retries == 2
    assert "boilerplate_opener" in g_runner.calls[1]["messages"][-1]["content"]  # type: ignore[index]
    assert "fabricated_etymology" in g_runner.calls[2]["messages"][-1]["content"]  # type: ignore[index]

    # Vivid: attempt 1 clones existing_grounded -> retry succeeds with distinct scene
    v_runner = _FakeLaneLLMRunner(
        [
            json.dumps(
                {
                    "skip": False,
                    "anchor": "creaking iron",
                    "scene_action": "marching loudly",
                    "hook": "Hear the loud creak of iron armor marching whenever Krieg announces war.",
                }
            ),
            json.dumps(
                {
                    "skip": False,
                    "anchor": "toy trumpet",
                    "scene_action": "blasting confetti cannons",
                    "hook": "A squeaky tin trumpet blasts neon confetti over toy soldiers yelling Krieg in mock war.",
                }
            ),
        ]
    )
    v_res = generate_lane_hook(
        krieg,
        "vivid",
        context=ctx,
        runner=v_runner,
        existing_grounded=g_res.hook,
    )
    assert v_res.passed_qa is True
    assert v_res.attempts == 2
    assert v_res.retries == 1
    assert "cross_lane_overlap" in v_runner.calls[1]["messages"][-1]["content"]  # type: ignore[index]


def test_generate_lane_hook_gender_article_mismatch_and_fail_closed_fallback() -> None:
    import json

    from anki_german.mnemonics import generate_lane_hook

    ende = _make_card(
        "Ende|noun|n", "Ende", "noun", gender="n", definition="end", story=None
    )
    ctx = build_deck_triage_context([ende])

    # Gender: attempt 1 wrong schema article -> retry corrects it
    gn_runner = _FakeLaneLLMRunner(
        [
            json.dumps(
                {
                    "skip": False,
                    "article": "die",
                    "anchor": "curtain drop",
                    "hook": "The final curtain drops on das Ende.",
                }
            ),
            json.dumps(
                {
                    "skip": False,
                    "article": "das",
                    "anchor": "curtain drop",
                    "hook": "A neutral curtain drops cleanly at das Ende.",
                }
            ),
        ]
    )
    gn_res = generate_lane_hook(ende, "gender", context=ctx, runner=gn_runner)
    assert gn_res.passed_qa is True
    assert gn_res.attempts == 2
    assert "schema_article_mismatch" in gn_runner.calls[1]["messages"][-1]["content"]  # type: ignore[index]

    # Fail closed to "" after max_attempts=3 exhausted
    bad_runner = _FakeLaneLLMRunner(
        [
            "not valid json {{{",
            json.dumps(
                {
                    "skip": True,
                    "article": "das",
                    "anchor": "curtain",
                    "hook": "Contradictory non-empty hook with skip true.",
                }
            ),
            json.dumps(
                {
                    "skip": False,
                    "article": "das",
                    "anchor": "Ende",
                    "hook": "A neutral curtain drops at das Ende.",
                }
            ),
        ]
    )
    fail_res = generate_lane_hook(
        ende, "gender", context=ctx, runner=bad_runner, max_attempts=3
    )
    assert fail_res.passed_qa is False
    assert fail_res.hook == ""
    assert fail_res.anchor == ""
    assert fail_res.attempts == 3
    assert fail_res.retries == 2
    assert "anchor_copies_lemma" in fail_res.qa_failures
