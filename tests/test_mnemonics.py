"""Offline unit tests for shared Memory Hooks QA helpers (`src/anki_german/mnemonics.py`)."""

from __future__ import annotations

from anki_german.mnemonics import (
    check_gender_article_consistency,
    check_no_fabricated_etymology,
)
from anki_german.store import Card, CardExample


def _make_card(
    key: str,
    lemma: str,
    pos: str = "noun",
    *,
    gender: str | None = None,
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
        definition="test gloss",
        example=CardExample(
            de=f"Das Wort **{lemma}** ist hier.", en="The word is here."
        ),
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
