"""Offline unit tests for Layer 2 Cross-Model Judge, Judge Panel, HTML rating sheet, and Calibration Gate (ADR-0003)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from anki_german.eval_engine import (
    EvalValidationError,
    build_eval_status,
    render_eval_status,
    run_eval,
)
from anki_german.eval_judge import (
    CALIBRATION_MIN_AGREEMENT,
    CALIBRATION_MIN_KAPPA,
    CALIBRATION_MIN_SPEARMAN,
    CalibrationPair,
    SelfJudgeBlockedError,
    UncalibratedJudgeError,
    calibrate_judge_run,
    check_judge_artifact_calibration,
    compute_calibration_metrics,
    compute_cohens_kappa,
    compute_spearman_rho,
    generate_rating_sheet,
    import_human_ratings,
    judge_eval_run,
    list_judge_runs,
    load_calibration_registry,
    load_human_ratings,
    load_judge_run,
    require_calibrated_judge,
)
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
)


def _pair(
    key: str,
    *,
    j_verdict: str,
    h_verdict: str,
    j_scores: tuple[int, int, int],
    h_scores: tuple[int, int, int],
    lane: str = "mnemonic",
) -> CalibrationPair:
    return CalibrationPair(
        canonical_key=key,
        lane=lane,
        judge_accuracy=j_scores[0],
        judge_memorability=j_scores[1],
        judge_added_value=j_scores[2],
        judge_verdict=j_verdict,
        human_accuracy=h_scores[0],
        human_memorability=h_scores[1],
        human_added_value=h_scores[2],
        human_verdict=h_verdict,
    )


def test_spearman_rho_handles_ties_and_edge_cases() -> None:
    # Hand-worked tie-aware example:
    # rx = [1.0, 2.5, 2.5, 4.0], ry = [1.0, 3.0, 2.0, 4.0]
    # rho = 4.5 / sqrt(4.5 * 5.0) = 0.948683298...
    rho = compute_spearman_rho([1.0, 2.0, 2.0, 4.0], [1.0, 3.0, 2.0, 4.0])
    assert rho is not None
    assert rho == pytest.approx(0.948683, abs=1e-5)

    # Perfect monotonic and perfectly inverted
    assert compute_spearman_rho([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert compute_spearman_rho([1, 2, 3, 4], [40, 30, 20, 10]) == pytest.approx(-1.0)

    # Edge cases: < 2 samples or constant series (zero variance) -> None (no ZeroDivisionError)
    assert compute_spearman_rho([], []) is None
    assert compute_spearman_rho([3.0], [3.0]) is None
    assert compute_spearman_rho([3.0, 3.0, 3.0], [1.0, 2.0, 3.0]) is None
    assert compute_spearman_rho([1.0, 2.0, 3.0], [4.0, 4.0, 4.0]) is None


def test_cohens_kappa_known_values_and_degenerate_marginals() -> None:
    # 10 items: TP=4, TN=4, FP=1, FN=1 -> p_o=0.8, p_e=0.5, kappa=0.6
    j = ["keep"] * 4 + ["drop"] * 4 + ["keep", "drop"]
    h = ["keep"] * 4 + ["drop"] * 4 + ["drop", "keep"]
    assert compute_cohens_kappa(j, h) == pytest.approx(0.6, abs=1e-6)

    # Perfect agreement with both classes present -> 1.0
    assert compute_cohens_kappa(["keep", "drop"], ["keep", "drop"]) == pytest.approx(
        1.0
    )

    # Complete disagreement on balanced classes -> -1.0
    assert compute_cohens_kappa(["keep", "drop"], ["drop", "keep"]) == pytest.approx(
        -1.0
    )

    # Degenerate all-keep / all-drop (p_e == 1.0) -> None (undefined, no ZeroDivisionError)
    assert (
        compute_cohens_kappa(["keep", "keep", "keep"], ["keep", "keep", "keep"]) is None
    )
    assert compute_cohens_kappa(["drop", "drop"], ["drop", "drop"]) is None


def test_calibration_gate_pass_and_fail_conditions() -> None:
    assert CALIBRATION_MIN_AGREEMENT == 0.80
    assert CALIBRATION_MIN_KAPPA == 0.60
    assert CALIBRATION_MIN_SPEARMAN == 0.70

    # 1. Passes when agreement >= 80% (even if kappa is undefined due to all-keep) and Spearman >= 0.70
    all_keep_pairs = [
        _pair(
            f"W{i}|noun|m",
            j_verdict="keep",
            h_verdict="keep",
            j_scores=(s, s, s),
            h_scores=(s, s, s),
        )
        for i, s in enumerate([2, 3, 4, 5, 5], start=1)
    ]
    res_all_keep = compute_calibration_metrics(all_keep_pairs)
    assert res_all_keep.percent_agreement == pytest.approx(1.0)
    assert res_all_keep.cohens_kappa is None
    assert res_all_keep.spearman_rho == pytest.approx(1.0)
    assert res_all_keep.passed is True
    assert res_all_keep.failure_reasons == ()

    # 2. Fails when agreement >= 80% but Spearman < 0.70 (inverted rankings)
    bad_rank_pairs = [
        _pair(
            "W1|noun|m",
            j_verdict="keep",
            h_verdict="keep",
            j_scores=(5, 5, 5),
            h_scores=(2, 2, 2),
        ),
        _pair(
            "W2|noun|m",
            j_verdict="keep",
            h_verdict="keep",
            j_scores=(4, 4, 4),
            h_scores=(3, 3, 3),
        ),
        _pair(
            "W3|noun|m",
            j_verdict="keep",
            h_verdict="keep",
            j_scores=(3, 3, 3),
            h_scores=(4, 4, 4),
        ),
        _pair(
            "W4|noun|m",
            j_verdict="keep",
            h_verdict="keep",
            j_scores=(2, 2, 2),
            h_scores=(5, 5, 5),
        ),
    ]
    res_bad_rank = compute_calibration_metrics(bad_rank_pairs)
    assert res_bad_rank.percent_agreement == pytest.approx(1.0)
    assert res_bad_rank.spearman_rho is not None and res_bad_rank.spearman_rho < 0.0
    assert res_bad_rank.passed is False
    assert any("spearman" in r.lower() for r in res_bad_rank.failure_reasons)

    # 3. Fails when constant judge scores make Spearman undefined
    const_pairs = [
        _pair(
            f"W{i}|noun|m",
            j_verdict="keep",
            h_verdict="keep",
            j_scores=(4, 4, 4),
            h_scores=(i, i, i),
        )
        for i in range(1, 6)
    ]
    res_const = compute_calibration_metrics(const_pairs)
    assert res_const.spearman_rho is None
    assert res_const.passed is False
    assert any("spearman" in r.lower() for r in res_const.failure_reasons)

    # 4. Passes via kappa >= 0.60 even when agreement is 79.5% (< 80%) and Spearman >= 0.70
    # n=200: TP=79, TN=80, FP=41, FN=0 -> agreement=0.795, kappa=0.606526 >= 0.60
    kappa_or_pairs = (
        [
            _pair(
                f"TP{i}",
                j_verdict="keep",
                h_verdict="keep",
                j_scores=(5, 5, 5),
                h_scores=(5, 5, 5),
            )
            for i in range(79)
        ]
        + [
            _pair(
                f"TN{i}",
                j_verdict="drop",
                h_verdict="drop",
                j_scores=(1, 1, 1),
                h_scores=(1, 1, 1),
            )
            for i in range(80)
        ]
        + [
            _pair(
                f"FP{i}",
                j_verdict="keep",
                h_verdict="drop",
                j_scores=(3, 3, 3),
                h_scores=(2, 2, 2),
            )
            for i in range(41)
        ]
    )
    res_kappa_or = compute_calibration_metrics(kappa_or_pairs)
    assert res_kappa_or.percent_agreement == pytest.approx(0.795, abs=1e-6)
    assert res_kappa_or.cohens_kappa is not None
    assert res_kappa_or.cohens_kappa == pytest.approx(0.606526, abs=1e-5)
    assert res_kappa_or.spearman_rho is not None and res_kappa_or.spearman_rho >= 0.70
    assert res_kappa_or.passed is True


def _seed_judge_fixture(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    cards_dir = tmp_path / "deck" / "cards"
    order_path = tmp_path / "deck" / "order.yaml"
    gs_path = tmp_path / "evals" / "golden" / "memory_hooks_v1.yaml"
    eval_dir = tmp_path / "data" / "eval"
    gs_path.parent.mkdir(parents=True, exist_ok=True)

    cards = {
        "Haus|noun|n": Card(
            canonical_key="Haus|noun|n",
            lemma="Haus",
            pos="noun",
            ipa="haʊ̯s",
            morphology={"gender": "n", "article": "das"},
            definition="house, building",
            example=CardExample(de="Das **Haus** ist groß.", en="The house is big."),
            mnemonic=None,
        ),
        "Gift|noun|n": Card(
            canonical_key="Gift|noun|n",
            lemma="Gift",
            pos="noun",
            ipa="ɡɪft",
            morphology={"gender": "n", "article": "das"},
            definition="poison, venom",
            example=CardExample(
                de="Das **Gift** wirkt schnell.", en="The poison acts quickly."
            ),
            parts=[
                CardPart(
                    text="geben", role="excluded", reason="opaque", gloss="to give"
                )
            ],
            story=CardStory(
                text="From geben (to give): originally a dose given, later narrowed to poison.",
                wiktionary_quote="From geben, originally a dose given.",
            ),
            mnemonic="Never accept a suspicious birthday gift in German because it means poison.",
        ),
        "Schild|noun|n": Card(
            canonical_key="Schild|noun|n",
            lemma="Schild",
            pos="noun",
            ipa="ʃɪlt",
            morphology={"gender": "n", "article": "das"},
            definition="sign, nameplate",
            example=CardExample(
                de="Das **Schild** hängt dort.", en="The sign hangs there."
            ),
            story=CardStory(
                text="Originally a heraldic shield displayed outside inns as a signpost.",
                wiktionary_quote="From heraldic shield displayed on inns.",
            ),
            mnemonic="A flat neuter street sign (das Schild) hangs outside an inn.",
        ),
        "Krankenhaus|noun|n": Card(
            canonical_key="Krankenhaus|noun|n",
            lemma="Krankenhaus",
            pos="noun",
            ipa="ˈkʁaŋkn̩haʊ̯s",
            morphology={"gender": "n", "article": "das"},
            definition="hospital",
            example=CardExample(
                de="Er liegt im **Krankenhaus**.", en="He is in the hospital."
            ),
            mnemonic="A house for sick people is a hospital.",
        ),
    }
    save_cards(cards, cards_dir, write_all_shards=False)
    manifest = DeckOrder(
        schema_version=ORDER_SCHEMA_VERSION,
        policy=OrderPolicy(a1_floor=1, min_lead_time=1),
        summary=OrderSummary(
            total_count=4, core_count=4, pulled_forward_count=0, added_root_count=0
        ),
        sign_off=OrderSignOff(),
        scheduling_overrides=SchedulingOverrides(),
        order=[
            OrderEntry(key="Haus|noun|n", origin="core", freq_rank=120),
            OrderEntry(key="Gift|noun|n", origin="core", freq_rank=2800),
            OrderEntry(key="Schild|noun|n", origin="core", freq_rank=2100),
            OrderEntry(key="Krankenhaus|noun|n", origin="core", freq_rank=900),
        ],
    )
    save_order(manifest, order_path)

    gs_path.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "task": "memory_hooks",
                "name": "memory_hooks_v1",
                "description": "Judge test Golden Set",
                "items": [
                    {
                        "canonical_key": "Haus|noun|n",
                        "stratum": "must_skip",
                        "expect": "must_skip",
                        "notes": "Obvious cognate.",
                    },
                    {
                        "canonical_key": "Gift|noun|n",
                        "stratum": "false_friend",
                        "expect": "must_generate",
                        "notes": "False friend.",
                    },
                    {
                        "canonical_key": "Schild|noun|n",
                        "stratum": "gender_pair",
                        "expect": "must_generate",
                        "notes": "Gender minimal pair.",
                    },
                    {
                        "canonical_key": "Krankenhaus|noun|n",
                        "stratum": "compound",
                        "expect": "optional",
                        "notes": "Transparent compound.",
                    },
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    class _StubGenerator:
        def chat_json(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
            user_prompt = messages[-1]["content"]
            if "lemma: Haus)" in user_prompt:
                return json.dumps({"mnemonic": ""})
            if "lemma: Gift)" in user_prompt:
                return json.dumps(
                    {
                        "mnemonic": "Never accept a suspicious birthday gift in German—it means poison."
                    }
                )
            if "lemma: Schild)" in user_prompt:
                return json.dumps(
                    {
                        "mnemonic": "A flat neuter street sign (das Schild) sits on a post, not a knight's shield."
                    }
                )
            if "lemma: Krankenhaus)" in user_prompt:
                return json.dumps(
                    {"mnemonic": "Picture a sick-house where doctors treat patients."}
                )
            raise AssertionError(f"Unexpected generator prompt: {user_prompt}")

    run_res = run_eval(
        golden_set_path=gs_path,
        lanes=("mnemonic",),
        source_mode="local_llm",
        cards_dir=cards_dir,
        order_path=order_path,
        eval_dir=eval_dir,
        run_id="gen-run-1",
        model="gemma-4-31b-it",
        temperature=0.25,
        prompt_version="hooks_cand_v2",
        llm_runner=_StubGenerator(),
        git_info=("deadbeef01", False),
        timestamp="2026-12-04T15:00:00Z",
    )
    return cards_dir, order_path, eval_dir, run_res.run_dir


def test_cross_model_judge_scores_non_empty_blind_to_generator_and_preserves_run(
    tmp_path: Path,
) -> None:
    cards_dir, _, eval_dir, run_dir = _seed_judge_fixture(tmp_path)
    manifest_before = (run_dir / "manifest.json").read_bytes()
    outputs_before = (run_dir / "outputs.json").read_bytes()
    layer1_before = (run_dir / "layer1_scores.json").read_bytes()

    seen_messages: list[list[dict[str, str]]] = []
    gift_calls = 0

    class _StubJudge:
        def chat_json(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
            nonlocal gift_calls
            seen_messages.append(list(messages))
            prompt = messages[1]["content"]
            if "lemma: Gift)" in prompt:
                gift_calls += 1
                if gift_calls == 1:
                    # First attempt has invalid out-of-range score -> triggers retry
                    return json.dumps(
                        {
                            "accuracy": 7,
                            "memorability": 5,
                            "added_value": 5,
                            "verdict": "keep",
                            "rationale": "Strong false-friend warning.",
                        }
                    )
                return json.dumps(
                    {
                        "accuracy": 5,
                        "memorability": 5,
                        "added_value": 4,
                        "verdict": "keep",
                        "rationale": "Clear false-friend hook that nails the poison meaning.",
                    }
                )
            if "lemma: Schild)" in prompt:
                return json.dumps(
                    {
                        "accuracy": 4,
                        "memorability": 4,
                        "added_value": 5,
                        "verdict": "keep",
                        "rationale": "Distinguishes neuter sign from masculine shield cleanly.",
                    }
                )
            if "lemma: Krankenhaus)" in prompt:
                return json.dumps(
                    {
                        "accuracy": 4,
                        "memorability": 2,
                        "added_value": 1,
                        "verdict": "drop",
                        "rationale": "Merely restates the obvious compound parts without new memory value.",
                    }
                )
            raise AssertionError(f"Unexpected judge prompt: {prompt}")

    result = judge_eval_run(
        run_dir,
        judge_models=("qwen3-32b-local",),
        cards_dir=cards_dir,
        eval_dir=eval_dir,
        judge_prompt_version="hooks_judge_v1",
        judge_runners={"qwen3-32b-local": _StubJudge()},
        timestamp="2026-12-04T15:10:00Z",
        judge_id="judge-qwen-1",
    )

    # Immutable run files must remain byte-for-byte untouched
    assert (run_dir / "manifest.json").read_bytes() == manifest_before
    assert (run_dir / "outputs.json").read_bytes() == outputs_before
    assert (run_dir / "layer1_scores.json").read_bytes() == layer1_before

    # Only the 3 non-empty outputs were judged (Haus was skipped empty)
    assert result.mode == "single"
    assert result.judge_models == ("qwen3-32b-local",)
    assert result.skipped_empty_count == 1
    assert len(result.items) == 3
    assert {it.canonical_key for it in result.items} == {
        "Gift|noun|n",
        "Schild|noun|n",
        "Krankenhaus|noun|n",
    }

    # Blindness check: generator identity never appears in judge prompts
    for convo in seen_messages:
        full_text = "\n".join(m["content"] for m in convo)
        assert "gemma-4-31b-it" not in full_text
        assert "gen-run-1" not in full_text
        assert "hooks_cand_v2" not in full_text

    # Retry happened on Gift and succeeded
    gift_item = next(it for it in result.items if it.canonical_key == "Gift|noun|n")
    assert gift_item.per_judge["qwen3-32b-local"].retries == 1
    assert gift_item.panel_verdict == "keep"
    assert gift_item.mean_accuracy == pytest.approx(5.0)
    assert gift_item.mean_composite == pytest.approx((5 + 5 + 4) / 3.0, abs=1e-4)

    # Prompt version and automatic SHA-256 recorded and reloaded cleanly
    assert result.judge_prompt_version == "hooks_judge_v1"
    assert len(result.judge_prompt_sha256) == 64
    reloaded = load_judge_run(result.artifact_path)
    assert reloaded.judge_id == "judge-qwen-1"
    assert reloaded.judge_prompt_sha256 == result.judge_prompt_sha256
    assert len(list_judge_runs(run_dir)) == 1

    # Re-judging with a modified judge prompt produces a new prompt SHA-256 without regenerating
    result2 = judge_eval_run(
        run_dir,
        judge_models=("qwen3-32b-local",),
        cards_dir=cards_dir,
        eval_dir=eval_dir,
        judge_prompt_version="hooks_judge_v1",
        judge_system_prompt="Custom stricter judge rubric prompt.",
        judge_runners={"qwen3-32b-local": _StubJudge()},
        timestamp="2026-12-04T15:15:00Z",
        judge_id="judge-qwen-2",
    )
    assert result2.judge_prompt_sha256 != result.judge_prompt_sha256
    assert len(list_judge_runs(run_dir)) == 2


def test_self_judge_blocked_by_default_and_allowed_with_explicit_override(
    tmp_path: Path,
) -> None:
    cards_dir, _, eval_dir, run_dir = _seed_judge_fixture(tmp_path)

    class _NoopJudge:
        def chat_json(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
            return json.dumps(
                {
                    "accuracy": 4,
                    "memorability": 4,
                    "added_value": 4,
                    "verdict": "keep",
                    "rationale": "Solid mnemonic.",
                }
            )

    # Exact or case-insensitive same-model judge is blocked by default
    with pytest.raises(SelfJudgeBlockedError, match="allow-self-judge"):
        judge_eval_run(
            run_dir,
            judge_models=("Gemma-4-31B-IT",),
            cards_dir=cards_dir,
            eval_dir=eval_dir,
            judge_runners={"Gemma-4-31B-IT": _NoopJudge()},
        )

    # Panel containing the generator model is also blocked by default
    with pytest.raises(SelfJudgeBlockedError, match="allow-self-judge"):
        judge_eval_run(
            run_dir,
            judge_models=("qwen3-32b-local", "gemma-4-31b-it"),
            cards_dir=cards_dir,
            eval_dir=eval_dir,
            judge_runners={
                "qwen3-32b-local": _NoopJudge(),
                "gemma-4-31b-it": _NoopJudge(),
            },
        )

    # Duplicate models in a panel are rejected
    with pytest.raises(EvalValidationError, match="(?i)duplicate"):
        judge_eval_run(
            run_dir,
            judge_models=("qwen3-32b-local", "QWEN3-32B-LOCAL"),
            cards_dir=cards_dir,
            eval_dir=eval_dir,
            judge_runners={"qwen3-32b-local": _NoopJudge()},
        )

    # Explicit opt-in succeeds and flags self_judge_used=True
    allowed = judge_eval_run(
        run_dir,
        judge_models=("gemma-4-31b-it",),
        allow_self_judge=True,
        cards_dir=cards_dir,
        eval_dir=eval_dir,
        judge_runners={"gemma-4-31b-it": _NoopJudge()},
        judge_id="self-override-1",
    )
    assert allowed.allow_self_judge is True
    assert allowed.self_judge_used is True


def test_judge_panel_flags_verdict_and_score_disagreements_for_tie_break(
    tmp_path: Path,
) -> None:
    cards_dir, _, eval_dir, run_dir = _seed_judge_fixture(tmp_path)

    class _PanelJudgeA:
        def chat_json(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
            prompt = messages[1]["content"]
            if "lemma: Gift)" in prompt:
                # Both agree: keep, close scores
                return json.dumps(
                    {
                        "accuracy": 5,
                        "memorability": 5,
                        "added_value": 4,
                        "verdict": "keep",
                        "rationale": "Strong false friend hook.",
                    }
                )
            if "lemma: Schild)" in prompt:
                # Same verdict (keep) but big accuracy spread (5 vs 2 -> delta 3 >= 2)
                return json.dumps(
                    {
                        "accuracy": 5,
                        "memorability": 4,
                        "added_value": 4,
                        "verdict": "keep",
                        "rationale": "Accurate gender contrast.",
                    }
                )
            # Disagreement on verdict: A says keep, B says drop
            return json.dumps(
                {
                    "accuracy": 4,
                    "memorability": 3,
                    "added_value": 3,
                    "verdict": "keep",
                    "rationale": "Mildly helpful visual image.",
                }
            )

    class _PanelJudgeB:
        def chat_json(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
            prompt = messages[1]["content"]
            if "lemma: Gift)" in prompt:
                return json.dumps(
                    {
                        "accuracy": 5,
                        "memorability": 4,
                        "added_value": 4,
                        "verdict": "keep",
                        "rationale": "Memorable poison warning.",
                    }
                )
            if "lemma: Schild)" in prompt:
                return json.dumps(
                    {
                        "accuracy": 2,
                        "memorability": 4,
                        "added_value": 4,
                        "verdict": "keep",
                        "rationale": "Doubts etymological detail.",
                    }
                )
            return json.dumps(
                {
                    "accuracy": 4,
                    "memorability": 2,
                    "added_value": 1,
                    "verdict": "drop",
                    "rationale": "Transparent compound adds no memory value.",
                }
            )

    panel = judge_eval_run(
        run_dir,
        judge_models=("qwen3-32b-local", "mistral-24b-local"),
        cards_dir=cards_dir,
        eval_dir=eval_dir,
        judge_runners={
            "qwen3-32b-local": _PanelJudgeA(),
            "mistral-24b-local": _PanelJudgeB(),
        },
        judge_id="panel-1",
    )

    assert panel.mode == "panel"
    assert panel.judge_models == ("qwen3-32b-local", "mistral-24b-local")
    by_key = {it.canonical_key: it for it in panel.items}

    assert by_key["Gift|noun|n"].panel_verdict == "keep"
    assert by_key["Gift|noun|n"].needs_tie_break is False
    assert by_key["Gift|noun|n"].verdict_disagreement is False

    assert by_key["Schild|noun|n"].panel_verdict == "keep"
    assert by_key["Schild|noun|n"].verdict_disagreement is False
    assert by_key["Schild|noun|n"].score_disagreement is True
    assert by_key["Schild|noun|n"].needs_tie_break is True
    assert any("accuracy" in r for r in by_key["Schild|noun|n"].disagreement_reasons)

    assert by_key["Krankenhaus|noun|n"].panel_verdict == "disagreement"
    assert by_key["Krankenhaus|noun|n"].verdict_disagreement is True
    assert by_key["Krankenhaus|noun|n"].needs_tie_break is True
    assert "verdict_mismatch" in by_key["Krankenhaus|noun|n"].disagreement_reasons

    assert panel.summary.overall.verdict_disagreement_count == 1
    assert panel.summary.overall.tie_break_count == 2
    assert len(panel.tie_break_items) == 2


def test_generate_rating_sheet_is_self_contained_blind_and_stratified(
    tmp_path: Path,
) -> None:
    cards_dir, _, eval_dir, run_dir = _seed_judge_fixture(tmp_path)

    sheet = generate_rating_sheet(
        run_dir,
        cards_dir=cards_dir,
        eval_dir=eval_dir,
        sample_size=2,
        seed=42,
    )
    assert sheet.html_path == run_dir / "ratings" / "rating_sheet.html"
    assert sheet.html_path.is_file()
    assert sheet.total_non_empty == 3
    assert sheet.selected_count == 2
    assert len(sheet.selected_items) == 2
    # Empty output (Haus) must not be included
    assert all(it["canonical_key"] != "Haus|noun|n" for it in sheet.selected_items)

    html_text = sheet.html_path.read_text(encoding="utf-8")
    # Self-contained: no external CDN/network script or stylesheet dependencies
    assert "http://" not in html_text
    assert "https://" not in html_text
    # Blind to generator model identity
    assert "gemma-4-31b-it" not in html_text
    assert "hooks_cand_v2" not in html_text
    # Contains rubric dimensions, export button, and Card Source context
    assert "Accuracy" in html_text
    assert "Memorability" in html_text
    assert "Added Value" in html_text
    assert "Export Ratings JSON" in html_text
    assert "gen-run-1" in html_text

    # Deterministic sampling with same seed
    custom_out = tmp_path / "sheet2.html"
    sheet_again = generate_rating_sheet(
        run_dir,
        cards_dir=cards_dir,
        eval_dir=eval_dir,
        sample_size=2,
        seed=42,
        output_path=custom_out,
    )
    assert [it["canonical_key"] for it in sheet_again.selected_items] == [
        it["canonical_key"] for it in sheet.selected_items
    ]
    assert custom_out.is_file()


def test_import_human_ratings_validates_schema_and_persists_cleanly(
    tmp_path: Path,
) -> None:
    _, _, eval_dir, run_dir = _seed_judge_fixture(tmp_path)

    good_export = tmp_path / "downloaded_ratings.json"
    good_export.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "run_id": "gen-run-1",
                "task": "memory_hooks",
                "rater": "blake",
                "ratings": [
                    {
                        "canonical_key": "Gift|noun|n",
                        "lane": "mnemonic",
                        "accuracy": 5,
                        "memorability": 5,
                        "added_value": 4,
                        "verdict": "Keep",
                        "notes": "Great false friend hook.",
                    },
                    {
                        "canonical_key": "Schild|noun|n",
                        "lane": "mnemonic",
                        "accuracy": 4,
                        "memorability": 4,
                        "added_value": 5,
                        "verdict": "keep",
                        "notes": "",
                    },
                    {
                        "canonical_key": "Krankenhaus|noun|n",
                        "lane": "mnemonic",
                        "accuracy": 4,
                        "memorability": 2,
                        "added_value": 1,
                        "verdict": "drop",
                        "notes": "Obvious compound.",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    imported = import_human_ratings(
        run_dir,
        good_export,
        eval_dir=eval_dir,
        timestamp="2026-12-04T15:20:00Z",
    )
    assert imported.saved_path == run_dir / "ratings" / "human_ratings.json"
    assert imported.saved_path.is_file()
    assert imported.rater == "blake"
    assert len(imported.ratings) == 3
    assert imported.keep_count == 2
    assert imported.drop_count == 1
    assert imported.ratings[0].verdict == "keep"  # normalized lowercase

    reloaded = load_human_ratings(imported.saved_path)
    assert reloaded.run_id == "gen-run-1"
    assert len(reloaded.ratings) == 3

    # Mismatched run_id rejected
    bad_run = tmp_path / "bad_run.json"
    bad_run.write_text(
        json.dumps(
            {
                "run_id": "wrong-run-id",
                "ratings": [
                    {
                        "canonical_key": "Gift|noun|n",
                        "lane": "mnemonic",
                        "accuracy": 5,
                        "memorability": 5,
                        "added_value": 5,
                        "verdict": "keep",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(EvalValidationError, match="run_id"):
        import_human_ratings(run_dir, bad_run, eval_dir=eval_dir, overwrite=True)

    # Out-of-range score, boolean score, unknown card/empty card, duplicate entry rejected
    bad_entries = tmp_path / "bad_entries.json"
    bad_entries.write_text(
        json.dumps(
            {
                "run_id": "gen-run-1",
                "ratings": [
                    {
                        "canonical_key": "Haus|noun|n",  # empty output in run!
                        "lane": "mnemonic",
                        "accuracy": True,  # bool not int!
                        "memorability": 6,  # out of 1..5!
                        "added_value": 3,
                        "verdict": "maybe",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(EvalValidationError) as exc_info:
        import_human_ratings(run_dir, bad_entries, eval_dir=eval_dir, overwrite=True)
    assert len(exc_info.value.errors) >= 3


def test_calibrate_judge_run_enforces_calibration_gate_and_surfaces_in_eval_status(
    tmp_path: Path,
) -> None:
    from rich.console import Console

    cards_dir, _, eval_dir, run_dir = _seed_judge_fixture(tmp_path)
    baselines_dir = tmp_path / "evals" / "baselines"

    class _CalibratingJudge:
        def chat_json(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
            prompt = messages[1]["content"]
            if "lemma: Gift)" in prompt:
                return json.dumps(
                    {
                        "accuracy": 5,
                        "memorability": 5,
                        "added_value": 5,
                        "verdict": "keep",
                        "rationale": "Excellent false-friend hook.",
                    }
                )
            if "lemma: Schild)" in prompt:
                return json.dumps(
                    {
                        "accuracy": 4,
                        "memorability": 4,
                        "added_value": 4,
                        "verdict": "keep",
                        "rationale": "Helpful gender distinction.",
                    }
                )
            return json.dumps(
                {
                    "accuracy": 3,
                    "memorability": 2,
                    "added_value": 1,
                    "verdict": "drop",
                    "rationale": "Obvious compound adds little memory lift.",
                }
            )

    judge_res = judge_eval_run(
        run_dir,
        judge_models=("qwen3-32b-local",),
        cards_dir=cards_dir,
        eval_dir=eval_dir,
        judge_prompt_version="hooks_judge_v1",
        judge_runners={"qwen3-32b-local": _CalibratingJudge()},
        judge_id="judge-cal-1",
    )

    # Before calibration: gating helper rejects uncalibrated judge
    pre_check = check_judge_artifact_calibration(judge_res, eval_dir=eval_dir)
    assert pre_check.calibrated is False
    assert pre_check.uncalibrated_models == ("qwen3-32b-local",)
    with pytest.raises(UncalibratedJudgeError, match="Calibration Gate"):
        require_calibrated_judge(judge_res, eval_dir=eval_dir)

    # `eval status` clearly flags the uncalibrated judge
    st_uncal = build_eval_status(eval_dir=eval_dir, baselines_dir=baselines_dir)
    assert st_uncal.tasks[0].active_judge_calibrated is False
    con_uncal = Console(record=True, width=120)
    render_eval_status(con_uncal, st_uncal)
    rendered_uncal = con_uncal.export_text()
    assert "uncalibrated" in rendered_uncal.lower()
    assert "qwen3-32b-local" in rendered_uncal

    # Import matching human ratings and calibrate -> Calibration Gate PASSES
    ratings_file = tmp_path / "human_ratings.json"
    ratings_file.write_text(
        json.dumps(
            {
                "run_id": "gen-run-1",
                "rater": "blake",
                "ratings": [
                    {
                        "canonical_key": "Gift|noun|n",
                        "lane": "mnemonic",
                        "accuracy": 5,
                        "memorability": 5,
                        "added_value": 5,
                        "verdict": "keep",
                    },
                    {
                        "canonical_key": "Schild|noun|n",
                        "lane": "mnemonic",
                        "accuracy": 4,
                        "memorability": 4,
                        "added_value": 4,
                        "verdict": "keep",
                    },
                    {
                        "canonical_key": "Krankenhaus|noun|n",
                        "lane": "mnemonic",
                        "accuracy": 3,
                        "memorability": 2,
                        "added_value": 1,
                        "verdict": "drop",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    import_human_ratings(run_dir, ratings_file, eval_dir=eval_dir)

    cal_res = calibrate_judge_run(
        run_dir,
        judge_id="judge-cal-1",
        eval_dir=eval_dir,
        timestamp="2026-12-04T15:30:00Z",
    )
    assert cal_res.all_passed is True
    assert len(cal_res.records) == 1
    assert cal_res.records[0].judge_model == "qwen3-32b-local"
    assert cal_res.records[0].metrics.passed is True
    assert cal_res.records[0].metrics.percent_agreement == pytest.approx(1.0)
    assert cal_res.records[0].metrics.spearman_rho == pytest.approx(1.0)
    assert len(load_calibration_registry(eval_dir=eval_dir)) == 1

    # After calibration: gating helper passes for this (judge_model, judge_prompt_sha256)
    post_check = require_calibrated_judge(judge_res, eval_dir=eval_dir)
    assert post_check.calibrated is True

    # `eval status` now surfaces that the active Cross-Model Judge passed the Calibration Gate
    st_cal = build_eval_status(eval_dir=eval_dir, baselines_dir=baselines_dir)
    assert st_cal.tasks[0].active_judge_calibrated is True
    con_cal = Console(record=True, width=120)
    render_eval_status(con_cal, st_cal)
    rendered_cal = " ".join(con_cal.export_text().lower().split())
    assert "calibrated" in rendered_cal
    assert "gate passed" in rendered_cal

    # Editing the judge prompt changes judge_prompt_sha256 -> uncalibrated again!
    judge_modified = judge_eval_run(
        run_dir,
        judge_models=("qwen3-32b-local",),
        cards_dir=cards_dir,
        eval_dir=eval_dir,
        judge_prompt_version="hooks_judge_v1",
        judge_system_prompt="Modified rubric text that invalidates old calibration.",
        judge_runners={"qwen3-32b-local": _CalibratingJudge()},
        judge_id="judge-cal-2",
    )
    with pytest.raises(UncalibratedJudgeError):
        require_calibrated_judge(judge_modified, eval_dir=eval_dir)


def test_judge_exhausted_retries_and_multi_sentence_rationale_rejection(
    tmp_path: Path,
) -> None:
    cards_dir, _, eval_dir, run_dir = _seed_judge_fixture(tmp_path)

    class _AlwaysBrokenJudge:
        def chat_json(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
            prompt = messages[1]["content"]
            if "lemma: Gift)" in prompt:
                # Two sentences -> rejected by single-sentence rationale rule
                return json.dumps(
                    {
                        "accuracy": 5,
                        "memorability": 5,
                        "added_value": 5,
                        "verdict": "keep",
                        "rationale": "First sentence here. Second sentence is not allowed.",
                    }
                )
            return "not valid json at all"

    res = judge_eval_run(
        run_dir,
        judge_models=("broken-judge-local",),
        cards_dir=cards_dir,
        eval_dir=eval_dir,
        max_attempts=2,
        judge_runners={"broken-judge-local": _AlwaysBrokenJudge()},
        judge_id="broken-judge-1",
    )
    assert res.summary.overall.item_count == 3
    assert res.summary.overall.valid_count == 0
    assert res.summary.overall.error_count == 3
    gift = next(it for it in res.items if it.canonical_key == "Gift|noun|n")
    assert gift.per_judge["broken-judge-local"].error is not None
    assert "multi_sentence_rationale" in gift.per_judge["broken-judge-local"].error


def test_rating_sheet_escapes_script_breakout_and_import_refuses_overwrite_by_default(
    tmp_path: Path,
) -> None:
    from anki_german.eval_engine import ImmutableRunExistsError
    from anki_german.eval_judge import parse_judge_model_options, resolve_eval_run_dir

    cards_dir, _, eval_dir, run_dir = _seed_judge_fixture(tmp_path)

    # Inject a </script> sequence into outputs.json of a fresh run to ensure safe JSON embedding
    outputs_path = run_dir / "outputs.json"
    out_data = json.loads(outputs_path.read_text(encoding="utf-8"))
    for rec in out_data["records"]:
        if rec["canonical_key"] == "Gift|noun|n":
            rec["lane_checks"]["mnemonic"]["output"] = (
                "Gift </script><script>alert(1)</script> means poison."
            )
    outputs_path.write_text(json.dumps(out_data), encoding="utf-8")

    sheet = generate_rating_sheet(
        "gen-run-1",
        cards_dir=cards_dir,
        eval_dir=eval_dir,
        sample_size=0,
    )
    html_text = sheet.html_path.read_text(encoding="utf-8")
    assert "</script><script>alert(1)</script>" not in html_text
    assert "<\\/script>" in html_text

    # Test resolve_eval_run_dir by bare run_id and missing run_id
    assert resolve_eval_run_dir("gen-run-1", eval_dir=eval_dir) == run_dir
    with pytest.raises(EvalValidationError, match="not found"):
        resolve_eval_run_dir("nonexistent-run", eval_dir=eval_dir)

    # Test parse_judge_model_options edge cases
    assert parse_judge_model_options("m1", None) == ("m1",)
    assert parse_judge_model_options(None, "m1, m2") == ("m1", "m2")
    with pytest.raises(EvalValidationError):
        parse_judge_model_options("m1", "m2,m3")
    with pytest.raises(EvalValidationError):
        parse_judge_model_options(None, None)
    with pytest.raises(EvalValidationError):
        parse_judge_model_options(None, "m1,")

    # Test import overwrite guard
    export_file = tmp_path / "ratings.json"
    export_file.write_text(
        json.dumps(
            {
                "run_id": "gen-run-1",
                "ratings": [
                    {
                        "canonical_key": "Gift|noun|n",
                        "lane": "mnemonic",
                        "accuracy": 5,
                        "memorability": 4,
                        "added_value": 5,
                        "verdict": "keep",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    import_human_ratings(run_dir, export_file, eval_dir=eval_dir)
    with pytest.raises(ImmutableRunExistsError):
        import_human_ratings(run_dir, export_file, eval_dir=eval_dir, overwrite=False)
    updated = import_human_ratings(
        run_dir, export_file, eval_dir=eval_dir, rater="reviewer2", overwrite=True
    )
    assert updated.rater == "reviewer2"


def test_code_review_regressions_panel_min_models_immutability_and_status_attribution(
    tmp_path: Path,
) -> None:
    from rich.console import Console

    from anki_german.eval_engine import ImmutableRunExistsError
    from anki_german.eval_judge import parse_judge_model_options

    # 1. --judge-models requires >= 2 distinct models
    with pytest.raises(EvalValidationError, match="at least 2"):
        parse_judge_model_options(None, "only-one-model")

    cards_dir, order_path, eval_dir, run_dir = _seed_judge_fixture(tmp_path)
    baselines_dir = tmp_path / "evals" / "baselines"

    # 2. Rating sheet refuses silent overwrite unless overwrite=True
    generate_rating_sheet(run_dir, cards_dir=cards_dir, eval_dir=eval_dir)
    with pytest.raises(ImmutableRunExistsError):
        generate_rating_sheet(run_dir, cards_dir=cards_dir, eval_dir=eval_dir)
    generate_rating_sheet(
        run_dir, cards_dir=cards_dir, eval_dir=eval_dir, overwrite=True
    )

    class _SimpleJudge:
        def chat_json(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
            prompt = messages[1]["content"]
            if "lemma: Gift)" in prompt:
                return json.dumps(
                    {
                        "accuracy": 5,
                        "memorability": 5,
                        "added_value": 5,
                        "verdict": "keep",
                        "rationale": "Strong hook.",
                    }
                )
            if "lemma: Schild)" in prompt:
                return json.dumps(
                    {
                        "accuracy": 4,
                        "memorability": 4,
                        "added_value": 4,
                        "verdict": "keep",
                        "rationale": "Good hook.",
                    }
                )
            return json.dumps(
                {
                    "accuracy": 3,
                    "memorability": 2,
                    "added_value": 1,
                    "verdict": "drop",
                    "rationale": "Redundant compound.",
                }
            )

    judge_eval_run(
        run_dir,
        judge_models=("qwen3-32b-local",),
        cards_dir=cards_dir,
        eval_dir=eval_dir,
        judge_runners={"qwen3-32b-local": _SimpleJudge()},
        judge_id="j-old-1",
    )

    # 3. Creating a newer UNJUDGED run must NOT tell user to `eval calibrate <unjudged_run>`
    gs_path = tmp_path / "evals" / "golden" / "memory_hooks_v1.yaml"

    class _NewGen:
        def chat_json(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
            usr = messages[-1]["content"]
            if "lemma: Haus)" in usr:
                return json.dumps({"mnemonic": ""})
            return json.dumps(
                {"mnemonic": "Distinct vivid hook for learning this German word."}
            )

    run_eval(
        golden_set_path=gs_path,
        lanes=("mnemonic",),
        source_mode="local_llm",
        cards_dir=cards_dir,
        order_path=order_path,
        eval_dir=eval_dir,
        run_id="gen-run-2-unjudged",
        model="gemma-4-31b-it",
        llm_runner=_NewGen(),
        git_info=("deadbeef02", False),
        timestamp="2026-12-04T16:00:00Z",
    )

    st = build_eval_status(eval_dir=eval_dir, baselines_dir=baselines_dir)
    next_step = st.tasks[0].recommended_next_step
    assert "eval calibrate gen-run-2-unjudged" not in next_step
    assert "eval calibrate gen-run-1" in next_step
    assert "eval judge gen-run-2-unjudged" in next_step

    # 4. Calibrating twice with same timestamp creates two distinct immutable calibration artifacts
    ratings_file = tmp_path / "r.json"
    ratings_file.write_text(
        json.dumps(
            {
                "run_id": "gen-run-1",
                "ratings": [
                    {
                        "canonical_key": "Gift|noun|n",
                        "lane": "mnemonic",
                        "accuracy": 5,
                        "memorability": 5,
                        "added_value": 5,
                        "verdict": "keep",
                    },
                    {
                        "canonical_key": "Schild|noun|n",
                        "lane": "mnemonic",
                        "accuracy": 4,
                        "memorability": 4,
                        "added_value": 4,
                        "verdict": "keep",
                    },
                    {
                        "canonical_key": "Krankenhaus|noun|n",
                        "lane": "mnemonic",
                        "accuracy": 3,
                        "memorability": 2,
                        "added_value": 1,
                        "verdict": "drop",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    import_human_ratings(run_dir, ratings_file, eval_dir=eval_dir)
    cal1 = calibrate_judge_run(
        run_dir,
        judge_id="j-old-1",
        eval_dir=eval_dir,
        timestamp="2026-12-04T16:10:00Z",
    )
    cal2 = calibrate_judge_run(
        run_dir,
        judge_id="j-old-1",
        eval_dir=eval_dir,
        timestamp="2026-12-04T16:10:00Z",
    )
    assert cal1.records[0].artifact_path != cal2.records[0].artifact_path
    assert cal1.records[0].artifact_path is not None
    assert cal2.records[0].artifact_path is not None
    assert cal1.records[0].artifact_path.is_file()
    assert cal2.records[0].artifact_path.is_file()

    # 5. Another unjudged task STILL surfaces "None run yet (uncalibrated)" even when registry is non-empty
    other_gs = tmp_path / "evals" / "golden" / "other_task_v1.yaml"
    other_gs.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "task": "story_quality",
                "name": "story_quality_v1",
                "items": [
                    {
                        "canonical_key": "Gift|noun|n",
                        "stratum": "core",
                        "expect": "must_generate",
                    }
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    run_eval(
        golden_set_path=other_gs,
        lanes=("mnemonic",),
        source_mode="card_source",
        cards_dir=cards_dir,
        order_path=order_path,
        eval_dir=eval_dir,
        run_id="story-run-1",
        git_info=("deadbeef03", False),
        timestamp="2026-12-04T16:20:00Z",
    )
    st_other = build_eval_status(
        eval_dir=eval_dir, baselines_dir=baselines_dir, task="story_quality"
    )
    con = Console(record=True, width=120)
    render_eval_status(con, st_other)
    assert "none run yet (uncalibrated)" in con.export_text().lower()


def test_self_judge_is_ineligible_even_when_model_was_previously_calibrated(
    tmp_path: Path,
) -> None:
    """Regression: self_judge_used=True must fail calibration checks and eval status even if judge model is in registry."""
    from rich.console import Console

    from anki_german.eval_engine import (
        build_eval_status,
        render_eval_status,
        run_eval,
    )
    from anki_german.eval_judge import render_judge_run_summary

    cards_dir, order_path, eval_dir, gemma_run_dir = _seed_judge_fixture(tmp_path)
    gs_path = tmp_path / "evals" / "golden" / "memory_hooks_v1.yaml"
    baselines_dir = tmp_path / "evals" / "baselines"

    class _AccurateJudge:
        def chat_json(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
            prompt = messages[1]["content"]
            if "lemma: Gift)" in prompt:
                return json.dumps(
                    {
                        "accuracy": 5,
                        "memorability": 5,
                        "added_value": 5,
                        "verdict": "keep",
                        "rationale": "Strong false friend hook.",
                    }
                )
            if "lemma: Schild)" in prompt:
                return json.dumps(
                    {
                        "accuracy": 4,
                        "memorability": 4,
                        "added_value": 4,
                        "verdict": "keep",
                        "rationale": "Helpful gender contrast.",
                    }
                )
            return json.dumps(
                {
                    "accuracy": 3,
                    "memorability": 2,
                    "added_value": 1,
                    "verdict": "drop",
                    "rationale": "Redundant compound.",
                }
            )

    # 1. Calibrate qwen3-32b-local as Cross-Model Judge on gemma-4-31b-it run
    cross_judge = judge_eval_run(
        gemma_run_dir,
        judge_models=("qwen3-32b-local",),
        cards_dir=cards_dir,
        eval_dir=eval_dir,
        judge_prompt_version="hooks_judge_v1",
        judge_runners={"qwen3-32b-local": _AccurateJudge()},
        judge_id="cross-cal-1",
        timestamp="2026-12-04T15:10:00Z",
    )
    ratings_file = tmp_path / "human_ratings.json"
    ratings_file.write_text(
        json.dumps(
            {
                "run_id": "gen-run-1",
                "rater": "blake",
                "ratings": [
                    {
                        "canonical_key": "Gift|noun|n",
                        "lane": "mnemonic",
                        "accuracy": 5,
                        "memorability": 5,
                        "added_value": 5,
                        "verdict": "keep",
                    },
                    {
                        "canonical_key": "Schild|noun|n",
                        "lane": "mnemonic",
                        "accuracy": 4,
                        "memorability": 4,
                        "added_value": 4,
                        "verdict": "keep",
                    },
                    {
                        "canonical_key": "Krankenhaus|noun|n",
                        "lane": "mnemonic",
                        "accuracy": 3,
                        "memorability": 2,
                        "added_value": 1,
                        "verdict": "drop",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    import_human_ratings(gemma_run_dir, ratings_file, eval_dir=eval_dir)
    cal = calibrate_judge_run(
        gemma_run_dir,
        judge_id="cross-cal-1",
        eval_dir=eval_dir,
        timestamp="2026-12-04T15:15:00Z",
    )
    assert cal.all_passed is True
    assert require_calibrated_judge(cross_judge, eval_dir=eval_dir).calibrated is True

    # 2. Generate a new run with qwen3-32b-local and score with --allow-self-judge
    class _QwenGen:
        def chat_json(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
            prompt = messages[1]["content"]
            if "lemma: Haus)" in prompt:
                return json.dumps({"mnemonic": ""})
            if "lemma: Gift)" in prompt:
                return json.dumps(
                    {
                        "mnemonic": "Never open a mysterious German Gift—it contains poison."
                    }
                )
            if "lemma: Schild)" in prompt:
                return json.dumps(
                    {
                        "mnemonic": "A flat neuter street sign (das Schild) sits on a post."
                    }
                )
            return json.dumps(
                {"mnemonic": "Picture a sick-house full of doctors helping patients."}
            )

    self_run = run_eval(
        golden_set_path=gs_path,
        lanes=("mnemonic",),
        source_mode="local_llm",
        cards_dir=cards_dir,
        order_path=order_path,
        eval_dir=eval_dir,
        run_id="qwen-gen-2",
        model="qwen3-32b-local",
        llm_runner=_QwenGen(),
        git_info=("deadbeef02", False),
        timestamp="2026-12-04T16:00:00Z",
    )
    self_judge = judge_eval_run(
        self_run.run_dir,
        judge_models=("qwen3-32b-local",),
        allow_self_judge=True,
        cards_dir=cards_dir,
        eval_dir=eval_dir,
        judge_prompt_version="hooks_judge_v1",
        judge_runners={"qwen3-32b-local": _AccurateJudge()},
        judge_id="self-judge-1",
        timestamp="2026-12-04T16:05:00Z",
    )
    assert self_judge.self_judge_used is True

    # check_judge_artifact_calibration & require_calibrated_judge MUST reject self-judge
    chk = check_judge_artifact_calibration(self_judge, eval_dir=eval_dir)
    assert chk.calibrated is False
    assert chk.self_judge_used is True

    with pytest.raises(UncalibratedJudgeError, match="(?i)self-judg"):
        require_calibrated_judge(self_judge, eval_dir=eval_dir)

    con_j = Console(record=True, width=120)
    render_judge_run_summary(con_j, self_judge, calibration=chk)
    j_txt = " ".join(con_j.export_text().lower().split())
    assert "non-promotable" in j_txt
    assert "gate passed" not in j_txt

    # eval status MUST flag self-judge run as non-promotable and NOT recommend eval promote
    st = build_eval_status(eval_dir=eval_dir, baselines_dir=baselines_dir)
    tstat = st.tasks[0]
    assert tstat.active_judge is not None
    assert tstat.active_judge.self_judge_used is True
    assert tstat.active_judge.calibrated is False
    assert tstat.active_judge_calibrated is False
    assert "eval promote" not in tstat.recommended_next_step.lower()
    assert "eval judge" in tstat.recommended_next_step.lower()
    assert "cross-model judge" in tstat.recommended_next_step.lower()

    con_st = Console(record=True, width=140)
    render_eval_status(con_st, st)
    st_txt = " ".join(con_st.export_text().lower().split())
    assert "non-promotable" in st_txt
    assert "gate passed" not in st_txt

    # 3. A newer unjudged run after a self-judged run also warns against self-judge
    run_eval(
        golden_set_path=gs_path,
        lanes=("mnemonic",),
        source_mode="local_llm",
        cards_dir=cards_dir,
        order_path=order_path,
        eval_dir=eval_dir,
        run_id="qwen-gen-3-unjudged",
        model="qwen3-32b-local",
        llm_runner=_QwenGen(),
        git_info=("deadbeef03", False),
        timestamp="2026-12-04T17:00:00Z",
    )
    st_unjudged = build_eval_status(eval_dir=eval_dir, baselines_dir=baselines_dir)
    nxt_unjudged = st_unjudged.tasks[0].recommended_next_step.lower()
    assert "allow-self-judge" in nxt_unjudged or "non-promotable" in nxt_unjudged
    assert "eval judge qwen-gen-3-unjudged" in nxt_unjudged
    assert "eval promote" not in nxt_unjudged


def test_lane_aware_judge_prompts_tailor_guidance_and_preserve_legacy_default() -> None:
    from anki_german.eval_judge import (
        MEMORY_HOOK_JUDGE_LANES,
        build_judge_user_prompt,
        compute_judge_prompt_sha256,
        default_judge_system_prompt,
    )

    assert MEMORY_HOOK_JUDGE_LANES == ("grounded", "vivid", "gender")

    # Legacy/default prompt without lane context MUST stay byte-identical (known-good v1 SHA-256)
    legacy_sha = "0f832efba3c156c69ed1fa99b3785c2a1fcb32ec4f1ac6c33382d3cbc74e9f6a"
    base = default_judge_system_prompt("memory_hooks")
    assert compute_judge_prompt_sha256(base) == legacy_sha
    assert default_judge_system_prompt("memory_hooks", lane=None) == base
    assert default_judge_system_prompt("memory_hooks", lane="mnemonic") == base
    assert default_judge_system_prompt("memory_hooks", lane="sound_hook") == base
    # Non-memory_hooks tasks ignore memory-hook lane specializations
    other_base = default_judge_system_prompt("story_quality")
    assert default_judge_system_prompt("story_quality", lane="vivid") == other_base

    # Each canonical Memory Hook lane produces distinct tailored system prompt
    grounded = default_judge_system_prompt("memory_hooks", lane="grounded")
    vivid = default_judge_system_prompt("memory_hooks", lane="vivid")
    gender = default_judge_system_prompt("memory_hooks", lane="gender")
    assert len({base, grounded, vivid, gender}) == 4
    # Case/whitespace normalization works
    assert default_judge_system_prompt("memory_hooks", lane="  VIVID ") == vivid

    # Every lane prompt preserves exact 1-5 rubric dimensions, keep/drop verdict, 1-sentence rationale, JSON keys
    for prompt in (grounded, vivid, gender):
        assert '"accuracy"' in prompt
        assert '"memorability"' in prompt
        assert '"added_value"' in prompt
        assert '"verdict"' in prompt
        assert '"rationale"' in prompt
        assert "1-5" in prompt
        assert "1 concise plain-text sentence" in prompt

    # Grounded Hook rubric: practical everyday bridge, penalize repetition and fabricated etymology
    assert "grounded" in grounded.lower()
    assert "etymology" in grounded.lower()
    assert "classroom-safe (pg)" in grounded.lower()

    # Vivid Scene rubric: reward concrete interactive bizarre scenes; do NOT penalize absurdity
    assert "vivid scene" in vivid.lower()
    assert "bizarre" in vivid.lower()
    assert "do not penalize" in vivid.lower()
    assert "classroom-safe (pg)" in vivid.lower()

    # Gender Anchor rubric: focus strictly on exact article (der/die/das); do NOT penalize cognates omitting meaning
    assert "gender anchor" in gender.lower()
    assert "der" in gender and "die" in gender and "das" in gender
    assert "do not penalize" in gender.lower()
    assert "cognate" in gender.lower()

    # User prompts: lane-aware for canonical lanes, backwards-compatible for legacy lanes and lane=None
    ende_card = Card(
        canonical_key="Ende|noun|n",
        lemma="Ende",
        pos="noun",
        ipa="ˈɛndə",
        morphology={"gender": "n", "article": "das"},
        definition="end, finish",
        example=CardExample(de="Das **Ende** ist nah.", en="The end is near."),
    )
    legacy_user = build_judge_user_prompt(
        ende_card,
        task="memory_hooks",
        lane="mnemonic",
        candidate_output="End is close.",
    )
    assert "Lane goal:" not in legacy_user
    assert "Output lane: mnemonic" in legacy_user
    assert "Candidate output (mnemonic): End is close." in legacy_user

    no_lane_user = build_judge_user_prompt(
        ende_card,
        task="memory_hooks",
        candidate_output="End is close.",
    )
    assert "Output lane:" not in no_lane_user
    assert "Lane goal:" not in no_lane_user
    assert "Candidate output: End is close." in no_lane_user

    gender_user = build_judge_user_prompt(
        ende_card,
        task="memory_hooks",
        lane="gender",
        candidate_output="Picture das Ende stamped on a green finish-line ribbon.",
    )
    assert "Output lane: gender" in gender_user
    assert "Lane goal:" in gender_user
    assert "der/die/das" in gender_user
    assert "cognate" in gender_user.lower()

    vivid_user = build_judge_user_prompt(
        ende_card,
        task="memory_hooks",
        lane="vivid",
        candidate_output="A giant glowing stop sign explodes into confetti.",
    )
    assert "Lane goal:" in vivid_user
    assert "vivid scene" in vivid_user.lower()
    assert "classroom-safe (pg)" in vivid_user.lower()

    grounded_user = build_judge_user_prompt(
        ende_card,
        task="memory_hooks",
        lane="grounded",
        candidate_output="Link the sound directly to the daily meaning.",
    )
    assert "Lane goal:" in grounded_user
    assert "grounded hook" in grounded_user.lower()


def test_lane_aware_prompt_fingerprinting_is_distinct_order_independent_and_backwards_compatible() -> (
    None
):
    from anki_german.eval_judge import (
        compute_judge_prompt_sha256,
        compute_judge_prompt_sha256_for_lanes,
        compute_lane_judge_prompt_sha256s,
        default_judge_system_prompt,
    )

    legacy_sha = "0f832efba3c156c69ed1fa99b3785c2a1fcb32ec4f1ac6c33382d3cbc74e9f6a"

    # Legacy callers (no lanes, non-canonical lane, or non-hook task) keep exact v1 SHA-256
    assert compute_judge_prompt_sha256_for_lanes("memory_hooks") == legacy_sha
    assert (
        compute_judge_prompt_sha256_for_lanes("memory_hooks", ("mnemonic",))
        == legacy_sha
    )
    assert (
        compute_judge_prompt_sha256(
            default_judge_system_prompt("memory_hooks"), lane="mnemonic"
        )
        == legacy_sha
    )
    custom_sha = compute_judge_prompt_sha256("Custom judge rubric")
    assert (
        compute_judge_prompt_sha256_for_lanes(
            "memory_hooks", ("mnemonic",), custom_system_prompt="Custom judge rubric"
        )
        == custom_sha
    )

    # Single canonical lanes have distinct 64-char SHA-256 digests that agree across helpers
    sha_g = compute_judge_prompt_sha256_for_lanes("memory_hooks", ("grounded",))
    sha_v = compute_judge_prompt_sha256_for_lanes("memory_hooks", ("vivid",))
    sha_n = compute_judge_prompt_sha256_for_lanes("memory_hooks", ("gender",))
    assert all(len(s) == 64 for s in (sha_g, sha_v, sha_n))
    assert len({legacy_sha, sha_g, sha_v, sha_n}) == 4

    per_lane = compute_lane_judge_prompt_sha256s(
        "memory_hooks", ("grounded", "vivid", "gender")
    )
    assert per_lane == {"grounded": sha_g, "vivid": sha_v, "gender": sha_n}
    assert (
        compute_judge_prompt_sha256(
            default_judge_system_prompt("memory_hooks", lane="gender"), lane="gender"
        )
        == sha_n
    )

    # Multi-lane bundle SHA-256 is deterministic, order-independent, and distinct from subsets
    bundle_a = compute_judge_prompt_sha256_for_lanes(
        "memory_hooks", ("grounded", "vivid", "gender")
    )
    bundle_b = compute_judge_prompt_sha256_for_lanes(
        "memory_hooks", ("gender", "vivid", "grounded")
    )
    bundle_two = compute_judge_prompt_sha256_for_lanes(
        "memory_hooks", ("grounded", "vivid")
    )
    bundle_custom = compute_judge_prompt_sha256_for_lanes(
        "memory_hooks",
        ("grounded", "vivid", "gender"),
        custom_system_prompt="Custom rubric override.",
    )
    assert bundle_a == bundle_b
    assert (
        len({legacy_sha, sha_g, sha_v, sha_n, bundle_a, bundle_two, bundle_custom}) == 7
    )


def _seed_three_lane_judge_fixture(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    cards_dir = tmp_path / "deck" / "cards"
    order_path = tmp_path / "deck" / "order.yaml"
    gs_path = tmp_path / "evals" / "golden" / "memory_hooks_v1.yaml"
    eval_dir = tmp_path / "data" / "eval"
    gs_path.parent.mkdir(parents=True, exist_ok=True)

    cards = {
        "Ende|noun|n": Card(
            canonical_key="Ende|noun|n",
            lemma="Ende",
            pos="noun",
            ipa="ˈɛndə",
            morphology={"gender": "n", "article": "das"},
            definition="end, finish",
            example=CardExample(de="Das **Ende** ist nah.", en="The end is near."),
            hook_gender="Green neuter ribbon at the finish line: das Ende.",
        ),
        "Gift|noun|n": Card(
            canonical_key="Gift|noun|n",
            lemma="Gift",
            pos="noun",
            ipa="ɡɪft",
            morphology={"gender": "n", "article": "das"},
            definition="poison, venom",
            example=CardExample(
                de="Das **Gift** wirkt schnell.", en="The poison acts quickly."
            ),
            mnemonic="Never accept a suspicious German Gift—it means poison.",
            hook_vivid="A glowing green gift box hisses purple venom when untied.",
            hook_gender="A neutral glass vial labeled das Gift holds the venom.",
        ),
        "Schild|noun|n": Card(
            canonical_key="Schild|noun|n",
            lemma="Schild",
            pos="noun",
            ipa="ʃɪlt",
            morphology={"gender": "n", "article": "das"},
            definition="sign, nameplate",
            example=CardExample(
                de="Das **Schild** hängt dort.", en="The sign hangs there."
            ),
            mnemonic="A street sign (das Schild) differs from a knight's shield (der Schild).",
            hook_vivid="A neon street sign swings like a medieval shield outside an inn.",
            hook_gender="Flat street sign = das Schild, contrasting with masculine der Schild (shield).",
        ),
        "Schild|noun|m": Card(
            canonical_key="Schild|noun|m",
            lemma="Schild",
            pos="noun",
            ipa="ʃɪlt",
            morphology={"gender": "m", "article": "der"},
            definition="shield",
            example=CardExample(
                de="Der Ritter hebt den **Schild**.", en="The knight raises the shield."
            ),
        ),
    }
    save_cards(cards, cards_dir, write_all_shards=False)
    manifest = DeckOrder(
        schema_version=ORDER_SCHEMA_VERSION,
        policy=OrderPolicy(a1_floor=1, min_lead_time=1),
        summary=OrderSummary(
            total_count=3, core_count=3, pulled_forward_count=0, added_root_count=0
        ),
        sign_off=OrderSignOff(),
        scheduling_overrides=SchedulingOverrides(),
        order=[
            OrderEntry(key="Ende|noun|n", origin="core", freq_rank=250),
            OrderEntry(key="Gift|noun|n", origin="core", freq_rank=2800),
            OrderEntry(key="Schild|noun|n", origin="core", freq_rank=2100),
        ],
    )
    save_order(manifest, order_path)
    gs_path.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "task": "memory_hooks",
                "name": "memory_hooks_three_lane_test",
                "description": "Three-lane judge test Golden Set",
                "items": [
                    {
                        "canonical_key": "Ende|noun|n",
                        "stratum": "unpredictable_gender",
                        "expect": "optional",
                        "lane_expects": {
                            "grounded": "must_skip",
                            "vivid": "must_skip",
                            "gender": "must_generate",
                        },
                        "notes": "Cognate with neuter -e trap.",
                    },
                    {
                        "canonical_key": "Gift|noun|n",
                        "stratum": "false_friend",
                        "expect": "must_generate",
                        "notes": "False friend.",
                    },
                    {
                        "canonical_key": "Schild|noun|n",
                        "stratum": "unpredictable_gender",
                        "expect": "must_generate",
                        "notes": "Multi-gender homograph.",
                    },
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    class _ThreeLaneGen:
        def chat_json(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
            usr = messages[1]["content"]
            if "lemma: Ende)" in usr:
                if "Lane: grounded" in usr:
                    return json.dumps(
                        {"skip": True, "anchor": "", "anchor_type": "none", "hook": ""}
                    )
                if "Lane: vivid" in usr:
                    return json.dumps(
                        {"skip": True, "anchor": "", "scene_action": "", "hook": ""}
                    )
                if "Lane: gender" in usr:
                    return json.dumps(
                        {
                            "skip": False,
                            "article": "das",
                            "anchor": "finish-line banner",
                            "hook": "A neutral green finish-line banner reads das Ende.",
                        }
                    )
            if "lemma: Gift)" in usr:
                if "Lane: grounded" in usr:
                    return json.dumps(
                        {
                            "skip": False,
                            "anchor": "suspicious present",
                            "anchor_type": "contrast",
                            "hook": "Never accept a suspicious German Gift because it means poison.",
                        }
                    )
                if "Lane: vivid" in usr:
                    return json.dumps(
                        {
                            "skip": False,
                            "anchor": "ribboned box",
                            "scene_action": "bursting into green venom",
                            "hook": "A ribboned birthday box bursts open into a hissing green venom cloud.",
                        }
                    )
                if "Lane: gender" in usr:
                    return json.dumps(
                        {
                            "skip": False,
                            "article": "das",
                            "anchor": "glass vial",
                            "hook": "Picture das Gift sealed in a neutral glass vial of poison.",
                        }
                    )
            if "lemma: Schild)" in usr:
                if "Lane: grounded" in usr:
                    return json.dumps(
                        {
                            "skip": False,
                            "anchor": "road post",
                            "anchor_type": "contrast",
                            "hook": "A flat road sign is das Schild, distinct from der Schild (shield).",
                        }
                    )
                if "Lane: vivid" in usr:
                    return json.dumps(
                        {
                            "skip": False,
                            "anchor": "glowing billboard",
                            "scene_action": "clanging at a crossroads",
                            "hook": "A glowing neon billboard clangs against medieval armor at a misty crossroads.",
                        }
                    )
                if "Lane: gender" in usr:
                    return json.dumps(
                        {
                            "skip": False,
                            "article": "das",
                            "anchor": "flat metal plaque",
                            "hook": "Neuter das Schild hangs as a flat sign, unlike masculine der Schild.",
                        }
                    )
            raise AssertionError(f"Unexpected generator prompt: {usr}")

    run_res = run_eval(
        golden_set_path=gs_path,
        lanes=("grounded", "vivid", "gender"),
        source_mode="local_llm",
        cards_dir=cards_dir,
        order_path=order_path,
        eval_dir=eval_dir,
        run_id="three-lane-gen-1",
        model="gemma-4-31b-it",
        temperature=0.35,
        prompt_version="three_lane_v1",
        llm_runner=_ThreeLaneGen(),
        git_info=("cafebabe01", False),
        timestamp="2026-12-05T10:00:00Z",
    )
    return cards_dir, order_path, eval_dir, run_res.run_dir


def test_judge_eval_run_dispatches_per_lane_prompts_and_panel_aggregation(
    tmp_path: Path,
) -> None:
    from anki_german.eval_judge import (
        compute_judge_prompt_sha256_for_lanes,
        compute_lane_judge_prompt_sha256s,
    )

    cards_dir, _, eval_dir, run_dir = _seed_three_lane_judge_fixture(tmp_path)

    captured_by_model: dict[str, list[tuple[str, str]]] = {
        "qwen3-32b-local": [],
        "mistral-24b-local": [],
    }

    class _LaneInspectingJudge:
        def __init__(
            self, name: str, *, disagree_on_vivid_schild: bool = False
        ) -> None:
            self.name = name
            self.disagree_on_vivid_schild = disagree_on_vivid_schild

        def chat_json(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
            sys_p = messages[0]["content"]
            usr_p = messages[1]["content"]
            captured_by_model[self.name].append((sys_p, usr_p))

            # Blindness: generator identity never leaked
            combined = sys_p + "\n" + usr_p
            assert "gemma-4-31b-it" not in combined
            assert "three-lane-gen-1" not in combined
            assert "three_lane_v1" not in combined

            if "Output lane: vivid" in usr_p and "lemma: Schild)" in usr_p:
                if self.disagree_on_vivid_schild:
                    return json.dumps(
                        {
                            "accuracy": 4,
                            "memorability": 2,
                            "added_value": 2,
                            "verdict": "drop",
                            "rationale": "Scene feels slightly busy for a short card.",
                        }
                    )
                return json.dumps(
                    {
                        "accuracy": 5,
                        "memorability": 5,
                        "added_value": 5,
                        "verdict": "keep",
                        "rationale": "Memorable surreal crossroads image.",
                    }
                )
            return json.dumps(
                {
                    "accuracy": 5,
                    "memorability": 4,
                    "added_value": 4,
                    "verdict": "keep",
                    "rationale": "Accurate and sticky for this lane.",
                }
            )

    # Self-judge blocking remains active on lane-aware panel runs
    with pytest.raises(SelfJudgeBlockedError, match="allow-self-judge"):
        judge_eval_run(
            run_dir,
            judge_models=("qwen3-32b-local", "gemma-4-31b-it"),
            cards_dir=cards_dir,
            eval_dir=eval_dir,
            judge_runners={
                "qwen3-32b-local": _LaneInspectingJudge("qwen3-32b-local"),
                "gemma-4-31b-it": _LaneInspectingJudge("qwen3-32b-local"),
            },
        )

    panel = judge_eval_run(
        run_dir,
        judge_models=("qwen3-32b-local", "mistral-24b-local"),
        cards_dir=cards_dir,
        eval_dir=eval_dir,
        judge_runners={
            "qwen3-32b-local": _LaneInspectingJudge("qwen3-32b-local"),
            "mistral-24b-local": _LaneInspectingJudge(
                "mistral-24b-local", disagree_on_vivid_schild=True
            ),
        },
        judge_id="three-lane-panel-1",
        timestamp="2026-12-05T10:10:00Z",
    )

    # 3 cards x 3 lanes = 9 slots; Ende grounded+vivid are empty -> 7 judged, 2 skipped
    assert panel.mode == "panel"
    assert panel.lanes == ("grounded", "vivid", "gender")
    assert len(panel.items) == 7
    assert panel.skipped_empty_count == 2
    assert set(panel.summary.by_lane.keys()) == {"grounded", "vivid", "gender"}
    assert panel.summary.by_lane["grounded"].item_count == 2
    assert panel.summary.by_lane["vivid"].item_count == 2
    assert panel.summary.by_lane["gender"].item_count == 3

    # Each candidate received its lane-tailored system AND user prompt
    for model_name in ("qwen3-32b-local", "mistral-24b-local"):
        calls = captured_by_model[model_name]
        assert len(calls) == 7
        for sys_p, usr_p in calls:
            if "Output lane: grounded" in usr_p:
                assert "GROUNDED HOOK" in sys_p
                assert "VIVID SCENE" not in sys_p
                assert "GENDER ANCHOR" not in sys_p
            elif "Output lane: vivid" in usr_p:
                assert "VIVID SCENE" in sys_p
                assert "do not penalize" in sys_p.lower()
                assert "GENDER ANCHOR" not in sys_p
            elif "Output lane: gender" in usr_p:
                assert "GENDER ANCHOR" in sys_p
                assert "cognate" in sys_p.lower()
                assert "VIVID SCENE" not in sys_p
            else:
                raise AssertionError(f"Unexpected lane in user prompt: {usr_p}")

    # Tamper-evident bundle SHA-256 and per-lane SHA-256 persisted and reloaded cleanly
    expected_bundle_sha = compute_judge_prompt_sha256_for_lanes(
        "memory_hooks", ("grounded", "vivid", "gender")
    )
    expected_per_lane = compute_lane_judge_prompt_sha256s(
        "memory_hooks", ("grounded", "vivid", "gender")
    )
    assert panel.judge_prompt_sha256 == expected_bundle_sha
    assert panel.lane_prompt_sha256 == expected_per_lane

    reloaded = load_judge_run(panel.artifact_path)
    assert reloaded.judge_prompt_sha256 == expected_bundle_sha
    assert reloaded.lane_prompt_sha256 == expected_per_lane

    # Panel disagreement on Schild::vivid flagged for tie-break
    schild_vivid = next(
        it
        for it in panel.items
        if it.canonical_key == "Schild|noun|n" and it.lane == "vivid"
    )
    assert schild_vivid.panel_verdict == "disagreement"
    assert schild_vivid.verdict_disagreement is True
    assert schild_vivid.score_disagreement is True
    assert schild_vivid.needs_tie_break is True
    assert len(panel.tie_break_items) == 1

    # Single-lane filter (`--lane gender`) records gender's exact single-lane SHA-256
    gender_only = judge_eval_run(
        run_dir,
        judge_models=("qwen3-32b-local",),
        lanes=("gender",),
        cards_dir=cards_dir,
        eval_dir=eval_dir,
        judge_runners={"qwen3-32b-local": _LaneInspectingJudge("qwen3-32b-local")},
        judge_id="gender-only-1",
        timestamp="2026-12-05T10:15:00Z",
    )
    assert gender_only.lanes == ("gender",)
    assert len(gender_only.items) == 3
    assert gender_only.judge_prompt_sha256 == expected_per_lane["gender"]
    assert gender_only.lane_prompt_sha256 == {"gender": expected_per_lane["gender"]}


def test_lane_aware_calibration_registry_supports_bundle_subset_and_tamper_evidence(
    tmp_path: Path,
) -> None:
    from anki_german.eval_judge import (
        check_judge_models_calibration,
        compute_judge_prompt_sha256_for_lanes,
        require_calibrated_judge_models,
    )

    cards_dir, _, eval_dir, run_dir = _seed_three_lane_judge_fixture(tmp_path)

    # Deterministic scores with non-constant variance across items so Spearman >= 0.70 passes
    score_table: dict[tuple[str, str], tuple[int, int, int, str]] = {
        ("Ende|noun|n", "gender"): (5, 5, 5, "keep"),
        ("Gift|noun|n", "grounded"): (5, 5, 4, "keep"),
        ("Gift|noun|n", "vivid"): (5, 4, 4, "keep"),
        ("Gift|noun|n", "gender"): (4, 4, 4, "keep"),
        ("Schild|noun|n", "grounded"): (4, 3, 3, "keep"),
        ("Schild|noun|n", "vivid"): (3, 2, 2, "drop"),
        ("Schild|noun|n", "gender"): (3, 2, 1, "drop"),
    }

    class _TableJudge:
        def chat_json(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
            usr = messages[1]["content"]
            for (ckey, lane), (a, m, v, verdict) in score_table.items():
                lemma = ckey.split("|")[0]
                if f"lemma: {lemma})" in usr and f"Output lane: {lane}" in usr:
                    return json.dumps(
                        {
                            "accuracy": a,
                            "memorability": m,
                            "added_value": v,
                            "verdict": verdict,
                            "rationale": "Matches lane rubric criteria.",
                        }
                    )
            raise AssertionError(f"Unexpected prompt: {usr}")

    panel = judge_eval_run(
        run_dir,
        judge_models=("qwen3-32b-local", "mistral-24b-local"),
        cards_dir=cards_dir,
        eval_dir=eval_dir,
        judge_runners={
            "qwen3-32b-local": _TableJudge(),
            "mistral-24b-local": _TableJudge(),
        },
        judge_id="three-lane-cal-panel",
        timestamp="2026-12-05T11:00:00Z",
    )

    # Before calibration: panel and individual lanes are uncalibrated
    with pytest.raises(UncalibratedJudgeError):
        require_calibrated_judge(panel, eval_dir=eval_dir)
    with pytest.raises(UncalibratedJudgeError):
        require_calibrated_judge_models(
            ("qwen3-32b-local",),
            task="memory_hooks",
            lanes=("gender",),
            eval_dir=eval_dir,
        )

    # Rate ONLY grounded + vivid (0 gender ratings) first -> gender must stay uncalibrated!
    partial_ratings = tmp_path / "partial_ratings.json"
    partial_ratings.write_text(
        json.dumps(
            {
                "run_id": "three-lane-gen-1",
                "rater": "blake",
                "ratings": [
                    {
                        "canonical_key": ckey,
                        "lane": lane,
                        "accuracy": a,
                        "memorability": m,
                        "added_value": v,
                        "verdict": verdict,
                    }
                    for (ckey, lane), (a, m, v, verdict) in score_table.items()
                    if lane != "gender"
                ],
            }
        ),
        encoding="utf-8",
    )
    import_human_ratings(run_dir, partial_ratings, eval_dir=eval_dir)
    cal_partial = calibrate_judge_run(
        run_dir,
        judge_id="three-lane-cal-panel",
        eval_dir=eval_dir,
        timestamp="2026-12-05T11:05:00Z",
    )
    assert cal_partial.all_passed is True
    assert cal_partial.records[0].lanes == ("grounded", "vivid")
    assert "gender" not in cal_partial.records[0].lane_prompt_sha256
    assert cal_partial.records[0].judge_prompt_sha256 == (
        compute_judge_prompt_sha256_for_lanes("memory_hooks", ("grounded", "vivid"))
    )
    assert cal_partial.records[0].judge_prompt_sha256 != panel.judge_prompt_sha256

    # Grounded and vivid are covered by the rated lanes, but unrated gender and the full
    # 3-lane bundle MUST fail Calibration Gate!
    assert (
        check_judge_models_calibration(
            ("qwen3-32b-local",),
            task="memory_hooks",
            lanes=("grounded",),
            eval_dir=eval_dir,
        ).calibrated
        is True
    )
    assert (
        check_judge_models_calibration(
            ("qwen3-32b-local",),
            task="memory_hooks",
            lanes=("gender",),
            eval_dir=eval_dir,
        ).calibrated
        is False
    )
    with pytest.raises(UncalibratedJudgeError):
        require_calibrated_judge_models(
            ("qwen3-32b-local",),
            task="memory_hooks",
            lanes=("gender",),
            eval_dir=eval_dir,
        )
    with pytest.raises(UncalibratedJudgeError):
        require_calibrated_judge_models(
            ("qwen3-32b-local",),
            task="memory_hooks",
            lanes=("grounded", "vivid", "gender"),
            eval_dir=eval_dir,
        )
    with pytest.raises(UncalibratedJudgeError):
        require_calibrated_judge(panel, eval_dir=eval_dir)

    # Now import complete ratings across all 3 lanes and calibrate -> all lanes covered!
    full_ratings = tmp_path / "full_ratings.json"
    full_ratings.write_text(
        json.dumps(
            {
                "run_id": "three-lane-gen-1",
                "rater": "blake",
                "ratings": [
                    {
                        "canonical_key": ckey,
                        "lane": lane,
                        "accuracy": a,
                        "memorability": m,
                        "added_value": v,
                        "verdict": verdict,
                    }
                    for (ckey, lane), (a, m, v, verdict) in score_table.items()
                ],
            }
        ),
        encoding="utf-8",
    )
    import_human_ratings(run_dir, full_ratings, eval_dir=eval_dir, overwrite=True)
    cal_full = calibrate_judge_run(
        run_dir,
        judge_id="three-lane-cal-panel",
        eval_dir=eval_dir,
        timestamp="2026-12-05T11:10:00Z",
    )
    assert cal_full.all_passed is True
    assert len(cal_full.records) == 2
    assert cal_full.records[0].lanes == ("gender", "grounded", "vivid")

    # Full panel artifact, single-lane gender artifact, and production model helper all pass!
    assert require_calibrated_judge(panel, eval_dir=eval_dir).calibrated is True

    gender_run = judge_eval_run(
        run_dir,
        judge_models=("qwen3-32b-local",),
        lanes=("gender",),
        cards_dir=cards_dir,
        eval_dir=eval_dir,
        judge_runners={"qwen3-32b-local": _TableJudge()},
        judge_id="gender-subset-check",
        timestamp="2026-12-05T11:12:00Z",
    )
    assert require_calibrated_judge(gender_run, eval_dir=eval_dir).calibrated is True

    # Order-independent 3-lane and 1-lane lookups via require_calibrated_judge_models pass
    assert (
        require_calibrated_judge_models(
            ("qwen3-32b-local", "mistral-24b-local"),
            task="memory_hooks",
            lanes=("gender", "vivid", "grounded"),
            generator_model="gemma-4-31b-it",
            eval_dir=eval_dir,
        ).calibrated
        is True
    )
    assert (
        require_calibrated_judge_models(
            ("qwen3-32b-local",),
            task="memory_hooks",
            lanes=("gender",),
            generator_model="gemma-4-31b-it",
            eval_dir=eval_dir,
        ).calibrated
        is True
    )

    # Tamper-evidence: custom prompt invalidates calibration
    with pytest.raises(UncalibratedJudgeError):
        require_calibrated_judge_models(
            ("qwen3-32b-local",),
            task="memory_hooks",
            lanes=("gender",),
            custom_system_prompt="Altered gender rubric prompt.",
            eval_dir=eval_dir,
        )

    # Legacy generic `mnemonic` lane is NOT satisfied by lane-aware calibration
    with pytest.raises(UncalibratedJudgeError):
        require_calibrated_judge_models(
            ("qwen3-32b-local",),
            task="memory_hooks",
            lanes=("mnemonic",),
            eval_dir=eval_dir,
        )

    # Self-judge remains blocked by default AND ineligible even with allow_self_judge=True
    with pytest.raises(SelfJudgeBlockedError):
        require_calibrated_judge_models(
            ("qwen3-32b-local",),
            task="memory_hooks",
            lanes=("gender",),
            generator_model="qwen3-32b-local",
            eval_dir=eval_dir,
        )
    with pytest.raises(UncalibratedJudgeError, match="(?i)self-judg"):
        require_calibrated_judge_models(
            ("qwen3-32b-local",),
            task="memory_hooks",
            lanes=("gender",),
            generator_model="qwen3-32b-local",
            allow_self_judge=True,
            eval_dir=eval_dir,
        )

    # Panel with one calibrated and one uncalibrated model MUST fail
    with pytest.raises(UncalibratedJudgeError, match="uncalibrated-model-local"):
        require_calibrated_judge_models(
            ("qwen3-32b-local", "uncalibrated-model-local"),
            task="memory_hooks",
            lanes=("grounded", "vivid", "gender"),
            generator_model="gemma-4-31b-it",
            eval_dir=eval_dir,
        )


def test_separate_single_lane_calibrations_compose_and_failing_lane_blocks_bundle(
    tmp_path: Path,
) -> None:
    from anki_german.eval_judge import require_calibrated_judge_models

    cards_dir, _, eval_dir, run_dir = _seed_three_lane_judge_fixture(tmp_path)

    # Create a 3-lane run where every lane has >= 2 items with score variance so each single lane can calibrate
    # Gift & Schild have all 3 lanes; Ende has gender.
    human_scores = {
        ("Ende|noun|n", "gender"): (5, 5, 5, "keep"),
        ("Gift|noun|n", "grounded"): (5, 5, 5, "keep"),
        ("Gift|noun|n", "vivid"): (5, 5, 5, "keep"),
        ("Gift|noun|n", "gender"): (4, 4, 4, "keep"),
        ("Schild|noun|n", "grounded"): (3, 2, 1, "drop"),
        ("Schild|noun|n", "vivid"): (3, 2, 1, "drop"),
        ("Schild|noun|n", "gender"): (3, 2, 1, "drop"),
    }
    ratings_file = tmp_path / "all_ratings.json"
    ratings_file.write_text(
        json.dumps(
            {
                "run_id": "three-lane-gen-1",
                "rater": "blake",
                "ratings": [
                    {
                        "canonical_key": ckey,
                        "lane": lane,
                        "accuracy": a,
                        "memorability": m,
                        "added_value": v,
                        "verdict": verdict,
                    }
                    for (ckey, lane), (a, m, v, verdict) in human_scores.items()
                ],
            }
        ),
        encoding="utf-8",
    )
    import_human_ratings(run_dir, ratings_file, eval_dir=eval_dir)

    class _ExactJudge:
        def __init__(self, *, invert_gender: bool = False) -> None:
            self.invert_gender = invert_gender

        def chat_json(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
            usr = messages[1]["content"]
            for (ckey, lane), (a, m, v, verdict) in human_scores.items():
                lemma = ckey.split("|")[0]
                if f"lemma: {lemma})" in usr and f"Output lane: {lane}" in usr:
                    if self.invert_gender and lane == "gender":
                        return json.dumps(
                            {
                                "accuracy": 6 - a,
                                "memorability": 6 - m,
                                "added_value": 6 - v,
                                "verdict": "drop" if verdict == "keep" else "keep",
                                "rationale": "Inverted scores for failure test.",
                            }
                        )
                    return json.dumps(
                        {
                            "accuracy": a,
                            "memorability": m,
                            "added_value": v,
                            "verdict": verdict,
                            "rationale": "Accurate lane evaluation.",
                        }
                    )
            raise AssertionError(f"Unexpected prompt: {usr}")

    # Calibrate grounded and vivid individually -> 2-lane bundle passes, 3-lane bundle still fails
    for idx, lane in enumerate(("grounded", "vivid"), start=1):
        judge_eval_run(
            run_dir,
            judge_models=("qwen3-32b-local",),
            lanes=(lane,),
            cards_dir=cards_dir,
            eval_dir=eval_dir,
            judge_runners={"qwen3-32b-local": _ExactJudge()},
            judge_id=f"single-{lane}",
            timestamp=f"2026-12-05T12:0{idx}:00Z",
        )
        cal = calibrate_judge_run(
            run_dir,
            judge_id=f"single-{lane}",
            eval_dir=eval_dir,
            timestamp=f"2026-12-05T12:1{idx}:00Z",
        )
        assert cal.all_passed is True

    assert (
        require_calibrated_judge_models(
            ("qwen3-32b-local",),
            task="memory_hooks",
            lanes=("grounded", "vivid"),
            eval_dir=eval_dir,
        ).calibrated
        is True
    )
    with pytest.raises(UncalibratedJudgeError):
        require_calibrated_judge_models(
            ("qwen3-32b-local",),
            task="memory_hooks",
            lanes=("grounded", "vivid", "gender"),
            eval_dir=eval_dir,
        )

    # Calibrate gender with FAILING judge -> 3-lane bundle MUST fail with failed_models
    judge_eval_run(
        run_dir,
        judge_models=("qwen3-32b-local",),
        lanes=("gender",),
        cards_dir=cards_dir,
        eval_dir=eval_dir,
        judge_runners={"qwen3-32b-local": _ExactJudge(invert_gender=True)},
        judge_id="single-gender-fail",
        timestamp="2026-12-05T12:20:00Z",
    )
    cal_fail = calibrate_judge_run(
        run_dir,
        judge_id="single-gender-fail",
        eval_dir=eval_dir,
        timestamp="2026-12-05T12:21:00Z",
    )
    assert cal_fail.all_passed is False
    with pytest.raises(UncalibratedJudgeError, match="failed Calibration Gate"):
        require_calibrated_judge_models(
            ("qwen3-32b-local",),
            task="memory_hooks",
            lanes=("grounded", "vivid", "gender"),
            eval_dir=eval_dir,
        )

    # Re-calibrate gender with PASSING judge -> now all 3 lanes pass!
    judge_eval_run(
        run_dir,
        judge_models=("qwen3-32b-local",),
        lanes=("gender",),
        cards_dir=cards_dir,
        eval_dir=eval_dir,
        judge_runners={"qwen3-32b-local": _ExactJudge()},
        judge_id="single-gender-pass",
        timestamp="2026-12-05T12:30:00Z",
    )
    cal_pass = calibrate_judge_run(
        run_dir,
        judge_id="single-gender-pass",
        eval_dir=eval_dir,
        timestamp="2026-12-05T12:31:00Z",
    )
    assert cal_pass.all_passed is True
    assert (
        require_calibrated_judge_models(
            ("qwen3-32b-local",),
            task="memory_hooks",
            lanes=("grounded", "vivid", "gender"),
            eval_dir=eval_dir,
        ).calibrated
        is True
    )


def test_legacy_artifact_without_lane_shas_and_newer_single_lane_failure_are_tamper_evident(
    tmp_path: Path,
) -> None:
    from anki_german.eval_judge import (
        check_judge_models_calibration,
        require_calibrated_judge_models,
    )

    cards_dir, _, eval_dir, run_dir = _seed_three_lane_judge_fixture(tmp_path)

    human_scores = {
        ("Ende|noun|n", "gender"): (5, 5, 5, "keep"),
        ("Gift|noun|n", "grounded"): (5, 5, 5, "keep"),
        ("Gift|noun|n", "vivid"): (5, 5, 5, "keep"),
        ("Gift|noun|n", "gender"): (4, 4, 4, "keep"),
        ("Schild|noun|n", "grounded"): (3, 2, 1, "drop"),
        ("Schild|noun|n", "vivid"): (3, 2, 1, "drop"),
        ("Schild|noun|n", "gender"): (3, 2, 1, "drop"),
    }
    ratings_file = tmp_path / "r_all.json"
    ratings_file.write_text(
        json.dumps(
            {
                "run_id": "three-lane-gen-1",
                "rater": "blake",
                "ratings": [
                    {
                        "canonical_key": ckey,
                        "lane": lane,
                        "accuracy": a,
                        "memorability": m,
                        "added_value": v,
                        "verdict": verdict,
                    }
                    for (ckey, lane), (a, m, v, verdict) in human_scores.items()
                ],
            }
        ),
        encoding="utf-8",
    )
    import_human_ratings(run_dir, ratings_file, eval_dir=eval_dir)

    class _EdgeJudge:
        def __init__(self, *, invert_gender: bool = False) -> None:
            self.invert_gender = invert_gender

        def chat_json(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
            usr = messages[1]["content"]
            for (ckey, lane), (a, m, v, verdict) in human_scores.items():
                lemma = ckey.split("|")[0]
                if f"lemma: {lemma})" in usr and f"Output lane: {lane}" in usr:
                    if self.invert_gender and lane == "gender":
                        return json.dumps(
                            {
                                "accuracy": 6 - a,
                                "memorability": 6 - m,
                                "added_value": 6 - v,
                                "verdict": "drop" if verdict == "keep" else "keep",
                                "rationale": "Inverted gender score.",
                            }
                        )
                    return json.dumps(
                        {
                            "accuracy": a,
                            "memorability": m,
                            "added_value": v,
                            "verdict": verdict,
                            "rationale": "Exact score.",
                        }
                    )
            raise AssertionError(f"Unexpected prompt: {usr}")

    # 1. Calibrate full 3-lane bundle at t1 -> passes
    bundle_j = judge_eval_run(
        run_dir,
        judge_models=("qwen3-32b-local",),
        cards_dir=cards_dir,
        eval_dir=eval_dir,
        judge_runners={"qwen3-32b-local": _EdgeJudge()},
        judge_id="bundle-pass-t1",
        timestamp="2026-12-05T13:00:00Z",
    )
    assert (
        calibrate_judge_run(
            run_dir,
            judge_id="bundle-pass-t1",
            eval_dir=eval_dir,
            timestamp="2026-12-05T13:01:00Z",
        ).all_passed
        is True
    )

    # 2. Legacy v1 artifact with custom prompt SHA and NO lane_prompt_sha256 field
    #    MUST NOT falsely match the calibrated default lane SHAs!
    custom_j = judge_eval_run(
        run_dir,
        judge_models=("qwen3-32b-local",),
        lanes=("gender",),
        judge_system_prompt="Uncalibrated custom rubric.",
        cards_dir=cards_dir,
        eval_dir=eval_dir,
        judge_runners={"qwen3-32b-local": _EdgeJudge()},
        judge_id="legacy-custom-no-lane-shas",
        timestamp="2026-12-05T13:02:00Z",
    )
    raw_legacy = json.loads(custom_j.artifact_path.read_text(encoding="utf-8"))
    raw_legacy.pop("lane_prompt_sha256", None)
    custom_j.artifact_path.write_text(json.dumps(raw_legacy), encoding="utf-8")
    reloaded_legacy = load_judge_run(custom_j.artifact_path)
    assert reloaded_legacy.lane_prompt_sha256 == {}
    assert (
        check_judge_artifact_calibration(reloaded_legacy, eval_dir=eval_dir).calibrated
        is False
    )
    # Direct custom judge_prompt_sha256 lookup with lanes passed also must NOT falsely pass
    assert (
        check_judge_models_calibration(
            ("qwen3-32b-local",),
            task="memory_hooks",
            lanes=("gender",),
            judge_prompt_sha256=reloaded_legacy.judge_prompt_sha256,
            eval_dir=eval_dir,
        ).calibrated
        is False
    )

    # 3. Newer FAILING single-lane calibration on `gender` at t2 > t1 MUST supersede older bundle pass
    judge_eval_run(
        run_dir,
        judge_models=("qwen3-32b-local",),
        lanes=("gender",),
        cards_dir=cards_dir,
        eval_dir=eval_dir,
        judge_runners={"qwen3-32b-local": _EdgeJudge(invert_gender=True)},
        judge_id="gender-fail-t2",
        timestamp="2026-12-05T13:10:00Z",
    )
    assert (
        calibrate_judge_run(
            run_dir,
            judge_id="gender-fail-t2",
            eval_dir=eval_dir,
            timestamp="2026-12-05T13:11:00Z",
        ).all_passed
        is False
    )
    with pytest.raises(UncalibratedJudgeError, match="failed Calibration Gate"):
        require_calibrated_judge(bundle_j, eval_dir=eval_dir)
    with pytest.raises(UncalibratedJudgeError, match="failed Calibration Gate"):
        require_calibrated_judge_models(
            ("qwen3-32b-local",),
            task="memory_hooks",
            lanes=("grounded", "vivid", "gender"),
            eval_dir=eval_dir,
        )


def test_calibration_bundle_sha_never_satisfies_unrated_canonical_lane(
    tmp_path: Path,
) -> None:
    """Regression: an exact bundle SHA registry entry missing a canonical lane in lane_prompt_sha256 must fail."""
    from anki_german.eval_judge import (
        CALIBRATION_SCHEMA_VERSION,
        CalibrationMetrics,
        CalibrationRecord,
        _upsert_calibration_registry,
        compute_judge_prompt_sha256_for_lanes,
        compute_lane_judge_prompt_sha256s,
        require_calibrated_judge_models,
    )

    eval_dir = tmp_path / "eval"
    three_lane_sha = compute_judge_prompt_sha256_for_lanes(
        "memory_hooks", ("grounded", "vivid", "gender")
    )
    partial_lane_shas = compute_lane_judge_prompt_sha256s(
        "memory_hooks", ("grounded", "vivid")
    )
    stale_bundle_record = CalibrationRecord(
        schema_version=CALIBRATION_SCHEMA_VERSION,
        calibration_id="stale-bundle-missing-gender",
        run_id="r1",
        task="memory_hooks",
        judge_id="j1",
        judge_model="qwen3-32b-local",
        judge_prompt_version="memory_hooks_judge_v2_lanes",
        judge_prompt_sha256=three_lane_sha,
        rater="blake",
        ratings_path="ratings.json",
        timestamp="2026-12-05T14:00:00Z",
        metrics=CalibrationMetrics(
            sample_size=20,
            tp=12,
            tn=7,
            fp=1,
            fn=0,
            percent_agreement=0.95,
            cohens_kappa=0.85,
            spearman_rho=0.90,
            spearman_accuracy=0.88,
            spearman_memorability=0.86,
            spearman_added_value=0.87,
            verdict_gate_passed=True,
            rank_gate_passed=True,
            passed=True,
            failure_reasons=(),
        ),
        artifact_path=tmp_path / "stale_cal.json",
        lanes=("grounded", "vivid"),
        lane_prompt_sha256=partial_lane_shas,
    )
    _upsert_calibration_registry([stale_bundle_record], eval_dir=eval_dir)

    # Rated lanes pass individually/together
    assert (
        require_calibrated_judge_models(
            ("qwen3-32b-local",),
            task="memory_hooks",
            lanes=("grounded", "vivid"),
            eval_dir=eval_dir,
        ).calibrated
        is True
    )
    # Unrated gender and 3-lane bundle MUST both fail despite exact bundle SHA match
    with pytest.raises(UncalibratedJudgeError):
        require_calibrated_judge_models(
            ("qwen3-32b-local",),
            task="memory_hooks",
            lanes=("grounded", "vivid", "gender"),
            eval_dir=eval_dir,
        )
    with pytest.raises(UncalibratedJudgeError):
        require_calibrated_judge_models(
            ("qwen3-32b-local",),
            task="memory_hooks",
            lanes=("gender",),
            eval_dir=eval_dir,
        )
