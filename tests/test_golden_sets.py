"""Offline CI validation for committed Golden Sets and zero-LLM Layer 1 Card Source baseline (ADR-0003)."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest

from anki_german.eval_engine import (
    GoldenSet,
    ResolvedEvalItem,
    load_eval_run,
    load_golden_set,
    resolve_golden_items,
    run_eval,
    validate_golden_set_balance,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
CARDS_DIR = REPO_ROOT / "deck" / "cards"
ORDER_PATH = REPO_ROOT / "deck" / "order.yaml"
GOLDEN_DIR = REPO_ROOT / "evals" / "golden"
MEMORY_HOOKS_V1_PATH = GOLDEN_DIR / "memory_hooks_v1.yaml"

MEMORY_HOOKS_REQUIRED_STRATA: tuple[str, ...] = (
    "must_skip",
    "no_story_root",
    "false_friend",
    "opaque_or_excluded_compound",
    "unpredictable_gender",
    "weak_hook_regression",
)


@pytest.fixture(scope="module")
def memory_hooks_golden() -> tuple[GoldenSet, list[ResolvedEvalItem]]:
    golden = load_golden_set(MEMORY_HOOKS_V1_PATH)
    resolved = resolve_golden_items(
        golden,
        cards_dir=CARDS_DIR,
        order_path=ORDER_PATH,
    )
    return golden, resolved


def test_all_committed_golden_sets_pass_schema_and_card_source_resolution() -> None:
    """Every YAML file under evals/golden/ validates cleanly and resolves 100% against Card Source."""
    golden_files = sorted(GOLDEN_DIR.glob("*.yaml"))
    assert MEMORY_HOOKS_V1_PATH in golden_files, (
        "evals/golden/memory_hooks_v1.yaml must exist"
    )
    for path in golden_files:
        golden = load_golden_set(path)
        resolved = resolve_golden_items(
            golden,
            cards_dir=CARDS_DIR,
            order_path=ORDER_PATH,
        )
        assert len(resolved) == len(golden.items)
        for item in resolved:
            assert item.position is not None, (
                f"{path.name}: {item.card.canonical_key} missing from deck/order.yaml"
            )


def test_memory_hooks_v1_stratum_balance_and_expectations(
    memory_hooks_golden: tuple[GoldenSet, list[ResolvedEvalItem]],
) -> None:
    """memory_hooks_v1.yaml has ~70 cards balanced across the 6 strata (10-15 each) with concise notes."""
    golden, _ = memory_hooks_golden
    assert golden.task == "memory_hooks"
    assert golden.name == "memory_hooks_v1"

    counts = validate_golden_set_balance(
        golden,
        required_strata=MEMORY_HOOKS_REQUIRED_STRATA,
        min_per_stratum=10,
        max_per_stratum=15,
        min_total=60,
        max_total=85,
        require_notes=True,
    )
    assert set(counts) == set(MEMORY_HOOKS_REQUIRED_STRATA)

    # Zero duplicate canonical_keys and lane-agnostic metadata coverage
    keys = [item.canonical_key for item in golden.items]
    assert len(keys) == len(set(keys))
    expects = {item.expect for item in golden.items}
    assert {"must_skip", "must_generate", "optional"}.issubset(expects)
    assert any(item.lane_expects for item in golden.items), (
        "Golden Set should include lane_expects overrides for future multi-lane splits"
    )


def test_memory_hooks_v1_stratum_invariants_against_card_source(
    memory_hooks_golden: tuple[GoldenSet, list[ResolvedEvalItem]],
) -> None:
    """Each stratum's curated cards satisfy their structural Card Source criteria."""
    _, resolved = memory_hooks_golden
    by_stratum: dict[str, list[ResolvedEvalItem]] = {}
    for item in resolved:
        by_stratum.setdefault(item.golden.stratum, []).append(item)

    # 1. must_skip: all expect must_skip; includes both standalone cognates and transparent compounds
    must_skip_items = by_stratum["must_skip"]
    assert all(it.golden.expect == "must_skip" for it in must_skip_items)
    assert any(not it.card.parts for it in must_skip_items), (
        "must_skip must include standalone English cognates"
    )
    assert any(
        it.card.parts and all(p.role != "excluded" for p in it.card.parts)
        for it in must_skip_items
    ), "must_skip must include transparent compounds"

    # 2. no_story_root: opaque standalone words with no etymology story and no compound parts
    for it in by_stratum["no_story_root"]:
        assert it.card.story is None or not it.card.story.text, (
            f"no_story_root card {it.card.canonical_key} unexpectedly has a Card Source story"
        )
        assert not it.card.parts, (
            f"no_story_root card {it.card.canonical_key} unexpectedly has compound parts"
        )

    # 3. opaque_or_excluded_compound: compound cards including Excluded Root entries
    opaque_items = by_stratum["opaque_or_excluded_compound"]
    assert all(it.card.parts for it in opaque_items), (
        "All opaque_or_excluded_compound cards must have compound parts in Card Source"
    )
    assert any(
        any(p.role == "excluded" for p in it.card.parts) for it in opaque_items
    ), "opaque_or_excluded_compound must include Excluded Root compounds"

    # 4. unpredictable_gender: all nouns, including multi-gender homograph pairs
    gender_items = by_stratum["unpredictable_gender"]
    assert all(it.card.pos == "noun" for it in gender_items), (
        "All unpredictable_gender entries must be nouns"
    )
    lemma_counts = Counter(it.card.lemma for it in gender_items)
    homograph_lemmas = [lem for lem, cnt in lemma_counts.items() if cnt >= 2]
    assert homograph_lemmas, (
        "unpredictable_gender must include multi-gender homograph pairs"
    )

    # 5. weak_hook_regression: every card has an existing mnemonic in Card Source
    for it in by_stratum["weak_hook_regression"]:
        assert it.card.mnemonic and it.card.mnemonic.strip(), (
            f"weak_hook_regression card {it.card.canonical_key} must have an existing mnemonic in Card Source"
        )


def test_memory_hooks_v1_zero_llm_layer1_card_source_baseline(
    tmp_path: Path,
    memory_hooks_golden: tuple[GoldenSet, list[ResolvedEvalItem]],
) -> None:
    """Offline CI runs a deterministic zero-LLM Layer 1 baseline against committed Card Source."""
    golden, _ = memory_hooks_golden
    eval_dir = tmp_path / "eval"

    result = run_eval(
        golden_set_path=MEMORY_HOOKS_V1_PATH,
        lanes=("mnemonic",),
        source_mode="card_source",
        cards_dir=CARDS_DIR,
        order_path=ORDER_PATH,
        eval_dir=eval_dir,
        run_id="ci-card-source-baseline",
        git_info=("0" * 40, False),
        timestamp="2026-12-04T00:00:00Z",
    )

    reloaded = load_eval_run(result.run_dir)
    assert reloaded.manifest.source_mode == "card_source"
    assert reloaded.manifest.generator_model == "card_source"
    assert reloaded.manifest.task == "memory_hooks"
    assert reloaded.manifest.golden_set_sha256 == golden.sha256
    assert reloaded.manifest.item_count == len(golden.items)

    ov = reloaded.layer1.overall
    assert ov.card_count == len(golden.items)
    assert ov.evaluation_count == len(golden.items)
    assert ov.hard_qa_pass_rate == 1.0, (
        f"Committed Card Source failed Layer 1 Hard QA: {ov.hard_qa_breakdown}"
    )
    assert ov.must_skip_fp_rate == 0.0, (
        "Committed Card Source should have 0% false positives on must_skip controls"
    )
    assert set(reloaded.layer1.by_stratum) == set(MEMORY_HOOKS_REQUIRED_STRATA)
    assert reloaded.layer1.by_stratum["weak_hook_regression"].redundant_any_count > 0, (
        "Layer 1 baseline should detect redundant existing hooks in weak_hook_regression"
    )


def test_memory_hooks_v1_uses_canonical_three_lane_expectations_and_3lane_baseline(
    tmp_path: Path,
    memory_hooks_golden: tuple[GoldenSet, list[ResolvedEvalItem]],
) -> None:
    """memory_hooks_v1.yaml uses canonical grounded/vivid/gender lane keys and passes 3-lane Card Source baseline."""
    from anki_german.mnemonics import CANONICAL_HOOK_LANES

    golden, resolved = memory_hooks_golden
    canonical_set = set(CANONICAL_HOOK_LANES)
    all_lane_keys: set[str] = set()
    for item in golden.items:
        all_lane_keys.update(item.lane_expects.keys())
        for lane_key in item.lane_expects:
            assert lane_key in canonical_set, (
                f"{item.canonical_key} uses non-canonical lane_expects key {lane_key!r}"
            )
    assert all_lane_keys == canonical_set

    by_key = {it.card.canonical_key: it for it in resolved}
    for cognate_trap in ("Ende|noun|n", "Butter|noun|f"):
        gitem = by_key[cognate_trap].golden
        assert gitem.expect_for_lane("gender") == "must_generate"
        assert gitem.expect_for_lane("grounded") == "must_skip"
        assert gitem.expect_for_lane("vivid") == "must_skip"

    for homograph_core in ("See|noun|m", "Schild|noun|n"):
        gitem = by_key[homograph_core].golden
        assert gitem.expect_for_lane("gender") == "must_generate"
        assert gitem.expect_for_lane("grounded") == "must_generate"
        assert gitem.expect_for_lane("vivid") == "must_generate"

    # Non-nouns must always expect must_skip on the gender lane
    for it in resolved:
        if it.card.pos != "noun":
            assert it.golden.expect_for_lane("gender") == "must_skip", (
                f"Non-noun {it.card.canonical_key} must expect must_skip on gender lane"
            )

    # Zero-LLM 3-lane Card Source baseline passes Hard QA while tracking boilerplate diagnostically
    res = run_eval(
        golden_set_path=MEMORY_HOOKS_V1_PATH,
        lanes=("grounded", "vivid", "gender"),
        source_mode="card_source",
        cards_dir=CARDS_DIR,
        order_path=ORDER_PATH,
        eval_dir=tmp_path / "eval",
        run_id="ci-3lane-card-source",
        git_info=("0" * 40, False),
        timestamp="2026-12-05T00:00:00Z",
    )
    reloaded = load_eval_run(res.run_dir)
    assert reloaded.manifest.lanes == ("grounded", "vivid", "gender")
    assert reloaded.layer1.overall.hard_qa_pass_rate == 1.0
    assert reloaded.layer1.overall.must_skip_fp_rate == 0.0
    assert reloaded.layer1.by_lane["grounded"].boilerplate_opener_count > 0
