"""Fast offline invariant tests for the committed Card Source YAML shards and Deck Order."""

from __future__ import annotations

from pathlib import Path

import pytest

from anki_german.enrich import (
    validate_disambig_hint,
    verify_classroom_safe,
    verify_story,
    verify_us_english,
)
from anki_german.mnemonics import (
    check_gender_article_consistency,
    check_no_fabricated_etymology,
)
from anki_german.store import (
    SHARD_LETTERS,
    Card,
    DeckOrder,
    load_cards,
    load_order,
    validate_deck,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
CARDS_DIR = REPO_ROOT / "deck" / "cards"
ORDER_PATH = REPO_ROOT / "deck" / "order.yaml"


@pytest.fixture(scope="module")
def committed_deck() -> tuple[dict[str, Card], DeckOrder]:
    cards = load_cards(CARDS_DIR)
    manifest = load_order(ORDER_PATH)
    return cards, manifest


def test_all_26_shards_and_order_exist() -> None:
    assert ORDER_PATH.is_file(), "deck/order.yaml must exist"
    for letter in SHARD_LETTERS:
        shard = CARDS_DIR / f"{letter}.yaml"
        assert shard.is_file(), f"Missing alphabetical shard {shard}"


def test_validate_deck_zero_errors() -> None:
    res = validate_deck(CARDS_DIR, ORDER_PATH, require_sign_off=True)
    assert res.ok, (
        f"Deck validation failed ({len(res.errors)} errors): {res.errors[:10]}"
    )


def test_exact_core_count_and_policy_invariants(
    committed_deck: tuple[dict[str, Card], DeckOrder],
) -> None:
    cards, manifest = committed_deck
    assert manifest.summary.core_count == 5000
    assert manifest.summary.added_root_count > 0
    assert manifest.summary.total_count == len(manifest.order) == len(cards)
    assert manifest.policy.a1_floor == 100
    assert manifest.policy.min_lead_time == 80
    assert manifest.policy.max_depth_early == 2
    assert manifest.policy.max_depth_deck == 3

    # Verify A1 Floor (#0001-#0100) contains only core entries (no pulled_forward or added_root)
    for pos, entry in enumerate(manifest.order[: manifest.policy.a1_floor], start=1):
        assert entry.origin == "core", (
            f"A1 Floor breach at #{pos:04d}: {entry.key} has origin {entry.origin!r}"
        )


def test_committed_cards_pass_offline_content_and_taste_gates(
    committed_deck: tuple[dict[str, Card], DeckOrder],
) -> None:
    cards, _ = committed_deck
    failures: list[str] = []

    genders_by_lemma: dict[str, set[str]] = {}
    for c in cards.values():
        if c.pos == "noun":
            g = str((c.morphology or {}).get("gender") or "").strip()
            if g in {"m", "f", "n"}:
                genders_by_lemma.setdefault(c.lemma, set()).add(g)
    multi_gender_lemmas = frozenset(
        lem for lem, gs in genders_by_lemma.items() if len(gs) >= 2
    )

    for key, card in cards.items():
        # Zero control chars (\x7f, C0, replacement char) across all prose fields
        prose_fields = [
            card.definition,
            card.example.de,
            card.example.en,
            card.word_sub_hint or "",
            card.disambig_hint or "",
            card.mnemonic or "",
            card.hook_vivid or "",
            card.hook_gender or "",
            card.story.text if card.story else "",
            card.story.wiktionary_quote if card.story else "",
        ]
        for val in prose_fields:
            if "\ufffd" in val or any(ord(ch) < 32 or ord(ch) == 127 for ch in val):
                failures.append(f"{key}: control/replacement char in {val!r}")

        # US English spelling & idioms across all English fields
        for fname, val in (
            ("definition", card.definition),
            ("example_en", card.example.en),
            ("mnemonic", card.mnemonic or ""),
            ("hook_vivid", card.hook_vivid or ""),
            ("hook_gender", card.hook_gender or ""),
        ):
            ok, reason = verify_us_english(val, field=fname)
            if not ok:
                failures.append(f"{key}: {fname} failed US English ({reason})")

        for part in card.parts:
            if part.gloss:
                ok, reason = verify_us_english(part.gloss, field="definition")
                if not ok:
                    failures.append(
                        f"{key}: part {part.text!r} gloss failed US English ({reason})"
                    )

        # Classroom-Safe (PG) check across core prose and all three Memory Hook lanes
        hooks_bundle = " || ".join(
            h for h in (card.mnemonic, card.hook_vivid, card.hook_gender) if h
        )
        pg_ok, pg_reason = verify_classroom_safe(
            card.definition,
            card.example.de,
            card.example.en,
            story=card.story.text if card.story else "",
            mnemonic=hooks_bundle,
        )
        if not pg_ok:
            failures.append(f"{key}: Classroom-Safe violation ({pg_reason})")

        # Anti-fabricated-etymology and Gender Anchor article consistency
        for hname, hval in (
            ("mnemonic", card.mnemonic or ""),
            ("hook_vivid", card.hook_vivid or ""),
            ("hook_gender", card.hook_gender or ""),
        ):
            ok_etym, etym_reason = check_no_fabricated_etymology(hval)
            if not ok_etym:
                failures.append(f"{key}: {hname} failed QA ({etym_reason})")
        if card.hook_gender:
            ok_art, art_reason = check_gender_article_consistency(
                card.hook_gender,
                card,
                is_multi_gender_homograph=(
                    card.pos == "noun" and card.lemma in multi_gender_lemmas
                ),
            )
            if not ok_art:
                failures.append(f"{key}: hook_gender failed QA ({art_reason})")

        # Story & Excluded Root 3-element check
        excl_roots = [p.text for p in card.parts if p.role == "excluded"]
        story_text = card.story.text if card.story else ""
        st_ok, st_reason = verify_story(story_text, excluded_roots=excl_roots)
        if not st_ok:
            failures.append(f"{key}: story failed QA ({st_reason})")

        # DisambigHint check (when present)
        if card.disambig_hint:
            dh_ok, dh_reason = validate_disambig_hint(
                card.disambig_hint,
                card.lemma,
                card.pos,
                definition=card.definition,
            )
            if not dh_ok:
                failures.append(f"{key}: disambig_hint failed QA ({dh_reason})")

    assert not failures, f"{len(failures)} offline card QA failure(s): {failures[:15]}"
