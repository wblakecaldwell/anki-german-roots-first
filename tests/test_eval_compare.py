"""Offline unit tests for Layer 3 Blind A/B review, metric diffing, and baseline promotion (ADR-0003)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from anki_german.eval_compare import (
    compare_eval_runs,
    generate_blind_ab_review,
    promote_eval_run,
    reveal_blind_ab_votes,
)
from anki_german.eval_engine import (
    EvalValidationError,
    LaneSpec,
    build_eval_status,
    load_committed_baselines,
    run_eval,
)
from anki_german.eval_judge import (
    UncalibratedJudgeError,
    calibrate_judge_run,
    import_human_ratings,
    judge_eval_run,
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


def _seed_compare_workspace(
    tmp_path: Path,
) -> tuple[Path, Path, Path, Path, Path]:
    """Create a minimal 4-card Card Source, Deck Order, and stratified Golden Set."""
    cards_dir = tmp_path / "deck" / "cards"
    order_path = tmp_path / "deck" / "order.yaml"
    gs_path = tmp_path / "evals" / "golden" / "memory_hooks_v1.yaml"
    eval_dir = tmp_path / "data" / "eval"
    baselines_dir = tmp_path / "evals" / "baselines"
    gs_path.parent.mkdir(parents=True, exist_ok=True)

    cards = {
        "Haus|noun|n": Card(
            canonical_key="Haus|noun|n",
            lemma="Haus",
            pos="noun",
            ipa="haʊ̯s",
            morphology={"gender": "n", "article": "das", "plural": "Häuser"},
            definition="house, building",
            example=CardExample(de="Das **Haus** ist groß.", en="The house is big."),
            mnemonic=None,
        ),
        "Gift|noun|n": Card(
            canonical_key="Gift|noun|n",
            lemma="Gift",
            pos="noun",
            ipa="ɡɪft",
            morphology={"gender": "n", "article": "das", "plural": "Gifte"},
            definition="poison, venom",
            example=CardExample(
                de="Das **Gift** wirkt schnell.", en="The poison acts quickly."
            ),
            story=CardStory(
                text="From geben (to give): originally a dose given, later narrowed to poison.",
                wiktionary_quote="From geben, originally a dose given.",
            ),
            mnemonic="Never accept a suspicious birthday present in German—it means poison.",
        ),
        "Handschuh|noun|m": Card(
            canonical_key="Handschuh|noun|m",
            lemma="Handschuh",
            pos="noun",
            ipa="ˈhantˌʃuː",
            morphology={"gender": "m", "article": "der", "plural": "Handschuhe"},
            definition="glove",
            example=CardExample(
                de="Er trägt einen **Handschuh**.", en="He wears a glove."
            ),
            parts=[
                CardPart(text="Hand", role="promotable", gloss="hand"),
                CardPart(text="Schuh", role="promotable", gloss="shoe"),
            ],
            mnemonic="A shoe for your hand keeps winter fingers warm.",
        ),
        "Krankenhaus|noun|n": Card(
            canonical_key="Krankenhaus|noun|n",
            lemma="Krankenhaus",
            pos="noun",
            ipa="ˈkʁaŋkn̩ˌhaʊ̯s",
            morphology={"gender": "n", "article": "das", "plural": "Krankenhäuser"},
            definition="hospital",
            example=CardExample(
                de="Sie arbeitet im **Krankenhaus**.", en="She works at the hospital."
            ),
            parts=[
                CardPart(text="krank", role="promotable", gloss="sick"),
                CardPart(text="en", role="linking"),
                CardPart(text="Haus", role="promotable", gloss="house"),
            ],
            story=CardStory(
                text="Literally a house for sick people.",
                wiktionary_quote="krank + -en- + Haus.",
            ),
            mnemonic="Picture a glowing red cross painted on a house full of recovering patients.",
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
            OrderEntry(key="Handschuh|noun|m", origin="core", freq_rank=3200),
            OrderEntry(key="Krankenhaus|noun|n", origin="core", freq_rank=1400),
        ],
    )
    save_order(manifest, order_path)

    gs_path.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "task": "memory_hooks",
                "name": "memory_hooks_v1",
                "description": "Layer 3 compare test Golden Set",
                "items": [
                    {
                        "canonical_key": "Haus|noun|n",
                        "stratum": "must_skip",
                        "expect": "must_skip",
                        "notes": "Obvious English cognate.",
                    },
                    {
                        "canonical_key": "Gift|noun|n",
                        "stratum": "false_friend",
                        "expect": "must_generate",
                        "notes": "Classic false friend.",
                    },
                    {
                        "canonical_key": "Handschuh|noun|m",
                        "stratum": "opaque_compound",
                        "expect": "must_generate",
                        "notes": "Hand + shoe compound.",
                    },
                    {
                        "canonical_key": "Krankenhaus|noun|n",
                        "stratum": "unpredictable_gender",
                        "expect": "must_generate",
                        "notes": "Hospital compound.",
                    },
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    return cards_dir, order_path, gs_path, eval_dir, baselines_dir


def _make_fake_llm_runner(outputs_by_word: dict[str, dict[str, str]]) -> Any:
    class _FakeRunner:
        def chat_json(
            self,
            messages: list[dict[str, str]],
            *,
            temperature: float = 0.2,
            max_tokens: int = 450,
            response_format: dict[str, Any] | None = None,
        ) -> str:
            user_prompt = next(
                (m["content"] for m in messages if m.get("role") == "user"), ""
            )
            for word, payload in outputs_by_word.items():
                if (
                    f"lemma: {word})" in user_prompt
                    or f"Word: {word}" in user_prompt
                    or f"das {word}" in user_prompt
                    or f"der {word}" in user_prompt
                ):
                    return json.dumps(payload)
            return json.dumps({"mnemonic": ""})

    return _FakeRunner()


def _make_fake_judge_factory(
    scores_by_word: dict[str, dict[str, Any]],
) -> Any:
    class _FakeJudgeRunner:
        def __init__(self, model: str) -> None:
            self.model = model

        def chat_json(
            self,
            messages: list[dict[str, str]],
            *,
            temperature: float = 0.0,
            max_tokens: int = 450,
            response_format: dict[str, Any] | None = None,
        ) -> str:
            user_prompt = next(
                (m["content"] for m in messages if m.get("role") == "user"), ""
            )
            for word, payload in scores_by_word.items():
                if word in user_prompt:
                    return json.dumps(payload)
            return json.dumps(
                {
                    "accuracy": 4,
                    "memorability": 4,
                    "added_value": 4,
                    "verdict": "keep",
                    "rationale": "Solid, accurate memory hook.",
                }
            )

    def _factory(base_url: str, model: str) -> Any:
        return _FakeJudgeRunner(model)

    return _factory


def _run_and_optionally_judge_and_calibrate(
    *,
    cards_dir: Path,
    order_path: Path,
    gs_path: Path,
    eval_dir: Path,
    run_id: str,
    model: str,
    prompt_version: str,
    outputs_by_word: dict[str, dict[str, str]],
    judge_models: tuple[str, ...] | None = None,
    judge_scores: dict[str, dict[str, Any]] | None = None,
    calibrate_pass: bool | None = None,
) -> Any:
    run_res = run_eval(
        golden_set_path=gs_path,
        lanes=(LaneSpec(name="mnemonic"),),
        source_mode="local_llm",
        cards_dir=cards_dir,
        order_path=order_path,
        eval_dir=eval_dir,
        run_id=run_id,
        model=model,
        temperature=0.2,
        prompt_version=prompt_version,
        llm_runner=_make_fake_llm_runner(outputs_by_word),
        clock=lambda: 0.0,
    )
    if judge_models is None:
        return run_res

    j_scores = judge_scores or {
        "Gift": {
            "accuracy": 5,
            "memorability": 5,
            "added_value": 5,
            "verdict": "keep",
            "rationale": "Vivid false-friend hook.",
        },
        "Handschuh": {
            "accuracy": 4,
            "memorability": 4,
            "added_value": 3,
            "verdict": "keep",
            "rationale": "Memorable literal image.",
        },
        "Krankenhaus": {
            "accuracy": 2,
            "memorability": 2,
            "added_value": 2,
            "verdict": "drop",
            "rationale": "Too close to literal parts.",
        },
    }
    judge_factory = _make_fake_judge_factory(j_scores)
    judge_res = judge_eval_run(
        run_res.run_dir,
        judge_models=judge_models,
        cards_dir=cards_dir,
        eval_dir=eval_dir,
        judge_runners={
            m: judge_factory("http://127.0.0.1:1234/v1", m) for m in judge_models
        },
    )

    if calibrate_pass is not None:
        human_ratings = []
        for j_item in judge_res.items:
            if calibrate_pass:
                acc = round(j_item.mean_accuracy or 3)
                mem = round(j_item.mean_memorability or 3)
                val = round(j_item.mean_added_value or 3)
                verdict = j_item.panel_verdict or "keep"
            else:
                acc = 6 - round(j_item.mean_accuracy or 3)
                mem = 6 - round(j_item.mean_memorability or 3)
                val = 6 - round(j_item.mean_added_value or 3)
                verdict = "drop" if (j_item.panel_verdict == "keep") else "keep"
            human_ratings.append(
                {
                    "canonical_key": j_item.canonical_key,
                    "lane": j_item.lane,
                    "accuracy": max(1, min(5, acc)),
                    "memorability": max(1, min(5, mem)),
                    "added_value": max(1, min(5, val)),
                    "verdict": verdict,
                }
            )

        ratings_json = run_res.run_dir / "imported_human.json"
        ratings_json.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "run_id": run_id,
                    "task": "memory_hooks",
                    "rater": "tester",
                    "ratings": human_ratings,
                }
            ),
            encoding="utf-8",
        )
        import_human_ratings(run_res.run_dir, ratings_json, eval_dir=eval_dir)
        calibrate_judge_run(run_res.run_dir, eval_dir=eval_dir)

    return run_res, judge_res


def test_promote_writes_compact_baseline_yaml_and_enforces_calibration_gate(
    tmp_path: Path,
) -> None:
    cards_dir, order_path, gs_path, eval_dir, baselines_dir = _seed_compare_workspace(
        tmp_path
    )

    outputs = {
        "Haus": {"mnemonic": ""},
        "Gift": {"mnemonic": "A wrapped toxic bottle reminds you Gift means poison."},
        "Handschuh": {
            "mnemonic": "Slip tiny leather boots onto your fingers for a warm glove."
        },
        "Krankenhaus": {
            "mnemonic": "Imagine an ambulance pulling straight into a red-roofed house."
        },
    }

    # 1. Run with uncalibrated judge -> promote MUST refuse with UncalibratedJudgeError
    uncal_run, _uncal_judge = _run_and_optionally_judge_and_calibrate(
        cards_dir=cards_dir,
        order_path=order_path,
        gs_path=gs_path,
        eval_dir=eval_dir,
        run_id="run-uncal",
        model="gemma-4-31b-it",
        prompt_version="memory_hooks_v1",
        outputs_by_word=outputs,
        judge_models=("qwen3-32b",),
        calibrate_pass=None,
    )
    with pytest.raises(UncalibratedJudgeError):
        promote_eval_run(
            "run-uncal",
            eval_dir=eval_dir,
            baselines_dir=baselines_dir,
        )
    assert not (baselines_dir / "memory_hooks.yaml").exists()

    # 2. Run with FAILED Calibration Gate -> promote MUST also refuse
    _fail_run, _fail_judge = _run_and_optionally_judge_and_calibrate(
        cards_dir=cards_dir,
        order_path=order_path,
        gs_path=gs_path,
        eval_dir=eval_dir,
        run_id="run-fail-cal",
        model="gemma-4-31b-it",
        prompt_version="memory_hooks_v1",
        outputs_by_word=outputs,
        judge_models=("mistral-small-24b",),
        calibrate_pass=False,
    )
    with pytest.raises(UncalibratedJudgeError):
        promote_eval_run(
            "run-fail-cal",
            eval_dir=eval_dir,
            baselines_dir=baselines_dir,
        )
    assert not (baselines_dir / "memory_hooks.yaml").exists()

    # 3. Explicit --layer1-only allows promoting Layer 1 while NEVER writing uncalibrated Layer 2 scores
    l1_promoted = promote_eval_run(
        "run-uncal",
        eval_dir=eval_dir,
        baselines_dir=baselines_dir,
        include_judge=False,
        notes="Layer 1 seed baseline",
    )
    assert l1_promoted.included_layer2 is False
    assert l1_promoted.previous_run_id is None
    assert l1_promoted.baseline_path == baselines_dir / "memory_hooks.yaml"
    raw_l1 = yaml.safe_load(l1_promoted.baseline_path.read_text(encoding="utf-8"))
    assert raw_l1["run_id"] == "run-uncal"
    assert "layer2" not in raw_l1
    assert "records" not in raw_l1
    assert "outputs" not in raw_l1
    assert "wrapped toxic bottle" not in l1_promoted.baseline_path.read_text(
        encoding="utf-8"
    )

    # 4. Run with PASSED Calibration Gate -> promotes both Layer 1 and calibrated Layer 2 summary
    cal_run, cal_judge = _run_and_optionally_judge_and_calibrate(
        cards_dir=cards_dir,
        order_path=order_path,
        gs_path=gs_path,
        eval_dir=eval_dir,
        run_id="run-cal-champ",
        model="gemma-4-31b-it",
        prompt_version="memory_hooks_v2",
        outputs_by_word=outputs,
        judge_models=("qwen3-32b",),
        calibrate_pass=True,
    )
    promoted = promote_eval_run(
        "run-cal-champ",
        eval_dir=eval_dir,
        baselines_dir=baselines_dir,
    )
    assert promoted.included_layer2 is True
    assert promoted.previous_run_id == "run-uncal"
    assert promoted.baseline.run_id == "run-cal-champ"
    assert promoted.baseline.prompt_version == "memory_hooks_v2"
    assert promoted.baseline.prompt_sha256 == cal_run.manifest.prompt_sha256
    assert promoted.baseline.golden_set_sha256 == cal_run.manifest.golden_set_sha256
    assert promoted.baseline.generator_model == "gemma-4-31b-it"
    assert promoted.baseline.temperature == 0.2
    assert promoted.baseline.layer2 is not None
    assert promoted.baseline.layer2.calibration_gate_passed is True
    assert promoted.baseline.layer2.judge_id == cal_judge.judge_id
    assert promoted.baseline.layer2.mean_composite == pytest.approx(
        cal_judge.summary.overall.mean_composite
    )

    # Verify reload through load_committed_baselines and eval status integration
    loaded = load_committed_baselines(baselines_dir)
    assert "memory_hooks" in loaded
    assert loaded["memory_hooks"].run_id == "run-cal-champ"
    assert loaded["memory_hooks"].layer2 is not None
    assert loaded["memory_hooks"].layer2.calibration_gate_passed is True

    status = build_eval_status(eval_dir=eval_dir, baselines_dir=baselines_dir)
    assert len(status.tasks) == 1
    assert status.tasks[0].baseline is not None
    assert status.tasks[0].baseline.run_id == "run-cal-champ"
    assert uncal_run.manifest.run_id in [
        r.manifest.run_id for r in status.tasks[0].latest_runs
    ]

    # Verify no raw card outputs leaked into committed YAML
    yaml_text = promoted.baseline_path.read_text(encoding="utf-8")
    assert "wrapped toxic bottle" not in yaml_text
    assert "leather boots" not in yaml_text
    assert "ambulance" not in yaml_text

    # 5. Combining --require-judge and --layer1-only raises EvalValidationError
    with pytest.raises(EvalValidationError):
        promote_eval_run(
            "run-cal-champ",
            eval_dir=eval_dir,
            baselines_dir=baselines_dir,
            include_judge=False,
            require_judge=True,
        )


def test_promote_enforces_calibration_gate_for_judge_panel_and_unjudged_runs(
    tmp_path: Path,
) -> None:
    cards_dir, order_path, gs_path, eval_dir, baselines_dir = _seed_compare_workspace(
        tmp_path
    )
    outputs = {
        "Haus": {"mnemonic": ""},
        "Gift": {"mnemonic": "A wrapped toxic bottle reminds you Gift means poison."},
        "Handschuh": {
            "mnemonic": "Slip tiny leather boots onto your fingers for a warm glove."
        },
        "Krankenhaus": {
            "mnemonic": "Imagine an ambulance pulling straight into a red-roofed house."
        },
    }

    # Unjudged Card Source run: succeeds by default, fails with require_judge=True
    cs_run = run_eval(
        golden_set_path=gs_path,
        lanes=(LaneSpec(name="mnemonic"),),
        source_mode="card_source",
        cards_dir=cards_dir,
        order_path=order_path,
        eval_dir=eval_dir,
        run_id="cs-seed",
        clock=lambda: 0.0,
    )
    with pytest.raises(UncalibratedJudgeError):
        promote_eval_run(
            "cs-seed",
            eval_dir=eval_dir,
            baselines_dir=baselines_dir,
            require_judge=True,
        )
    cs_promoted = promote_eval_run(
        "cs-seed",
        eval_dir=eval_dir,
        baselines_dir=baselines_dir,
    )
    assert cs_promoted.included_layer2 is False
    assert cs_promoted.baseline.run_id == cs_run.manifest.run_id

    # 2-model Judge Panel: calibrate only model 1 -> promote MUST still reject
    _r1, _j1 = _run_and_optionally_judge_and_calibrate(
        cards_dir=cards_dir,
        order_path=order_path,
        gs_path=gs_path,
        eval_dir=eval_dir,
        run_id="panel-precal",
        model="gemma-4-31b-it",
        prompt_version="memory_hooks_v1",
        outputs_by_word=outputs,
        judge_models=("qwen3-32b",),
        calibrate_pass=True,
    )
    _panel_run, _panel_judge = _run_and_optionally_judge_and_calibrate(
        cards_dir=cards_dir,
        order_path=order_path,
        gs_path=gs_path,
        eval_dir=eval_dir,
        run_id="panel-cand",
        model="gemma-4-31b-it",
        prompt_version="memory_hooks_v2",
        outputs_by_word=outputs,
        judge_models=("qwen3-32b", "llama-3.3-70b"),
        calibrate_pass=None,
    )
    with pytest.raises(UncalibratedJudgeError, match="llama-3.3-70b"):
        promote_eval_run(
            "panel-cand",
            eval_dir=eval_dir,
            baselines_dir=baselines_dir,
        )

    # Calibrate the full 2-model panel -> now promotion succeeds with mode="panel"
    ratings_json = _panel_run.run_dir / "panel_human.json"
    ratings_json.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "run_id": "panel-cand",
                "task": "memory_hooks",
                "rater": "tester",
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
                        "canonical_key": "Handschuh|noun|m",
                        "lane": "mnemonic",
                        "accuracy": 4,
                        "memorability": 4,
                        "added_value": 3,
                        "verdict": "keep",
                    },
                    {
                        "canonical_key": "Krankenhaus|noun|n",
                        "lane": "mnemonic",
                        "accuracy": 2,
                        "memorability": 2,
                        "added_value": 2,
                        "verdict": "drop",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    import_human_ratings(_panel_run.run_dir, ratings_json, eval_dir=eval_dir)
    calibrate_judge_run(_panel_run.run_dir, eval_dir=eval_dir)

    panel_promoted = promote_eval_run(
        "panel-cand",
        eval_dir=eval_dir,
        baselines_dir=baselines_dir,
    )
    assert panel_promoted.included_layer2 is True
    assert panel_promoted.baseline.layer2 is not None
    assert panel_promoted.baseline.layer2.mode == "panel"
    assert panel_promoted.baseline.layer2.judge_models == (
        "qwen3-32b",
        "llama-3.3-70b",
    )
    assert set(panel_promoted.baseline.layer2.calibrated_models.keys()) == {
        "qwen3-32b",
        "llama-3.3-70b",
    }


def test_compare_eval_runs_diffs_layer1_and_layer2_against_run_and_baseline(
    tmp_path: Path,
) -> None:
    cards_dir, order_path, gs_path, eval_dir, baselines_dir = _seed_compare_workspace(
        tmp_path
    )

    # Baseline run: 1 false positive on must_skip Haus, 1 missing on Handschuh
    baseline_outputs = {
        "Haus": {"mnemonic": "A house with a pointy roof helps you recall Haus."},
        "Gift": {"mnemonic": "A wrapped toxic bottle reminds you Gift means poison."},
        "Handschuh": {"mnemonic": ""},
        "Krankenhaus": {
            "mnemonic": "Imagine an ambulance pulling straight into a red-roofed house."
        },
    }
    baseline_judge_scores = {
        "Haus": {
            "accuracy": 3,
            "memorability": 2,
            "added_value": 1,
            "verdict": "drop",
            "rationale": "Obvious cognate should be skipped.",
        },
        "Gift": {
            "accuracy": 4,
            "memorability": 4,
            "added_value": 4,
            "verdict": "keep",
            "rationale": "Clear false friend.",
        },
        "Krankenhaus": {
            "accuracy": 3,
            "memorability": 2,
            "added_value": 2,
            "verdict": "drop",
            "rationale": "Weak literal hook.",
        },
    }
    _base_run, _base_judge = _run_and_optionally_judge_and_calibrate(
        cards_dir=cards_dir,
        order_path=order_path,
        gs_path=gs_path,
        eval_dir=eval_dir,
        run_id="base-v1",
        model="gemma-4-31b-it",
        prompt_version="memory_hooks_v1",
        outputs_by_word=baseline_outputs,
        judge_models=("qwen3-32b",),
        judge_scores=baseline_judge_scores,
        calibrate_pass=True,
    )
    promote_eval_run("base-v1", eval_dir=eval_dir, baselines_dir=baselines_dir)

    # Candidate run: 0% must_skip FP, 100% must_generate recall, stronger judge scores
    cand_outputs = {
        "Haus": {"mnemonic": ""},
        "Gift": {
            "mnemonic": "A skull-labeled birthday gift warns you German Gift means poison."
        },
        "Handschuh": {
            "mnemonic": "Picture five tiny leather shoes laced onto your fingers for a glove."
        },
        "Krankenhaus": {
            "mnemonic": "An ambulance siren echoes through a glass house full of doctors."
        },
    }
    cand_judge_scores = {
        "Gift": {
            "accuracy": 5,
            "memorability": 5,
            "added_value": 5,
            "verdict": "keep",
            "rationale": "Sharp false-friend contrast.",
        },
        "Handschuh": {
            "accuracy": 5,
            "memorability": 5,
            "added_value": 4,
            "verdict": "keep",
            "rationale": "Vivid hand-shoe image.",
        },
        "Krankenhaus": {
            "accuracy": 4,
            "memorability": 4,
            "added_value": 4,
            "verdict": "keep",
            "rationale": "Memorable visual.",
        },
    }
    _cand_run, _cand_judge = _run_and_optionally_judge_and_calibrate(
        cards_dir=cards_dir,
        order_path=order_path,
        gs_path=gs_path,
        eval_dir=eval_dir,
        run_id="cand-v2",
        model="gemma-4-31b-it",
        prompt_version="memory_hooks_v2",
        outputs_by_word=cand_outputs,
        judge_models=("qwen3-32b",),
        judge_scores=cand_judge_scores,
        calibrate_pass=None,  # already calibrated for (qwen3-32b, default prompt)
    )

    # 1. Compare two frozen runs directly
    run_vs_run = compare_eval_runs(
        "base-v1",
        "cand-v2",
        eval_dir=eval_dir,
        baselines_dir=baselines_dir,
    )
    assert run_vs_run.task == "memory_hooks"
    assert run_vs_run.golden_set_match is True
    assert run_vs_run.left.run_id == "base-v1"
    assert run_vs_run.right.run_id == "cand-v2"
    assert run_vs_run.left.judge_calibrated is True
    assert run_vs_run.right.judge_calibrated is True

    l1_by_name = {d.name: d for d in run_vs_run.layer1_overall}
    # must_skip_fp_rate went from 1.0 -> 0.0 (delta -1.0, improved=True)
    assert l1_by_name["must_skip_fp_rate"].left_value == pytest.approx(1.0)
    assert l1_by_name["must_skip_fp_rate"].right_value == pytest.approx(0.0)
    assert l1_by_name["must_skip_fp_rate"].delta == pytest.approx(-1.0)
    assert l1_by_name["must_skip_fp_rate"].improved is True

    # must_generate_recall went from 2/3 -> 1.0 (delta +1/3, improved=True)
    assert l1_by_name["must_generate_recall"].left_value == pytest.approx(2 / 3)
    assert l1_by_name["must_generate_recall"].right_value == pytest.approx(1.0)
    assert l1_by_name["must_generate_recall"].improved is True

    l2_by_name = {d.name: d for d in run_vs_run.layer2_overall}
    assert l2_by_name["mean_composite"].delta is not None
    assert l2_by_name["mean_composite"].delta > 1.5
    assert l2_by_name["mean_composite"].improved is True
    assert l2_by_name["keep_rate"].right_value == pytest.approx(1.0)
    assert l2_by_name["keep_rate"].improved is True

    # 2. Compare candidate run against committed baseline (single arg!)
    vs_baseline = compare_eval_runs(
        "cand-v2",
        eval_dir=eval_dir,
        baselines_dir=baselines_dir,
    )
    assert vs_baseline.left.source_kind == "committed_baseline"
    assert vs_baseline.left.run_id == "base-v1"
    assert vs_baseline.right.source_kind == "frozen_run"
    assert vs_baseline.right.run_id == "cand-v2"
    base_l1 = {d.name: d for d in vs_baseline.layer1_overall}
    base_l2 = {d.name: d for d in vs_baseline.layer2_overall}
    assert base_l1["must_skip_fp_rate"].delta == pytest.approx(-1.0)
    assert base_l2["mean_composite"].delta == pytest.approx(
        l2_by_name["mean_composite"].delta
    )


def test_blind_ab_html_blinding_determinism_and_vote_reveal(tmp_path: Path) -> None:
    cards_dir, order_path, gs_path, eval_dir, baselines_dir = _seed_compare_workspace(
        tmp_path
    )

    outputs_left = {
        "Haus": {"mnemonic": ""},
        "Gift": {"mnemonic": "Left hook for Gift: a green vial wrapped in ribbon."},
        "Handschuh": {
            "mnemonic": "Left hook for Handschuh: tiny mittens shaped like boots."
        },
        "Krankenhaus": {
            "mnemonic": "Left hook for Krankenhaus: white house with a red cross."
        },
    }
    outputs_right = {
        "Haus": {"mnemonic": ""},
        "Gift": {
            "mnemonic": "Right hook for Gift: never unwrap a German birthday Gift—it is poison."
        },
        "Handschuh": {
            "mnemonic": "Right hook for Handschuh: lace two warm leather shoes onto your hands."
        },
        "Krankenhaus": {
            "mnemonic": "Right hook for Krankenhaus: an ambulance parks inside a house for the sick."
        },
    }

    run_eval(
        golden_set_path=gs_path,
        lanes=(LaneSpec(name="mnemonic"),),
        source_mode="local_llm",
        cards_dir=cards_dir,
        order_path=order_path,
        eval_dir=eval_dir,
        run_id="secret-alpha-run",
        model="secret-model-alpha",
        temperature=0.2,
        prompt_version="secret_prompt_alpha",
        llm_runner=_make_fake_llm_runner(outputs_left),
        clock=lambda: 0.0,
    )
    run_eval(
        golden_set_path=gs_path,
        lanes=(LaneSpec(name="mnemonic"),),
        source_mode="local_llm",
        cards_dir=cards_dir,
        order_path=order_path,
        eval_dir=eval_dir,
        run_id="secret-beta-run",
        model="secret-model-beta",
        temperature=0.4,
        prompt_version="secret_prompt_beta",
        llm_runner=_make_fake_llm_runner(outputs_right),
        clock=lambda: 0.0,
    )

    # Generate with seed=7 twice -> deterministic identical A/B flips
    sheet1 = generate_blind_ab_review(
        "secret-alpha-run",
        "secret-beta-run",
        cards_dir=cards_dir,
        eval_dir=eval_dir,
        baselines_dir=baselines_dir,
        seed=7,
        comparison_id="cmp_seed7_a",
    )
    sheet2 = generate_blind_ab_review(
        "secret-alpha-run",
        "secret-beta-run",
        cards_dir=cards_dir,
        eval_dir=eval_dir,
        baselines_dir=baselines_dir,
        seed=7,
        comparison_id="cmp_seed7_b",
    )
    key1 = json.loads(sheet1.key_path.read_text(encoding="utf-8"))
    key2 = json.loads(sheet2.key_path.read_text(encoding="utf-8"))
    assert key1["items"] == key2["items"]
    # Both-empty Haus is skipped -> 3 comparable cards
    assert sheet1.item_count == 3
    assert sheet1.skipped_both_empty == 1

    # Different seed produces at least one different flip over a small set of seeds
    flips_seed7 = [(it["canonical_key"], it["slot_a"]) for it in key1["items"]]
    found_different = False
    for alt_seed in range(8, 25):
        alt_sheet = generate_blind_ab_review(
            "secret-alpha-run",
            "secret-beta-run",
            cards_dir=cards_dir,
            eval_dir=eval_dir,
            baselines_dir=baselines_dir,
            seed=alt_seed,
            comparison_id=f"cmp_seed_{alt_seed}",
        )
        alt_key = json.loads(alt_sheet.key_path.read_text(encoding="utf-8"))
        if [
            (it["canonical_key"], it["slot_a"]) for it in alt_key["items"]
        ] != flips_seed7:
            found_different = True
            break
    assert found_different is True

    # Verify strict blinding: HTML must NOT leak run IDs, model names, prompt versions, or slot assignments
    html_text = sheet1.html_path.read_text(encoding="utf-8")
    assert "<!DOCTYPE html>" in html_text
    assert "secret-alpha-run" not in html_text
    assert "secret-beta-run" not in html_text
    assert "secret-model-alpha" not in html_text
    assert "secret-model-beta" not in html_text
    assert "secret_prompt_alpha" not in html_text
    assert "secret_prompt_beta" not in html_text
    assert '"slot_a"' not in html_text
    # Card Source context (word, definition, parts, existing story) + keyboard shortcuts present
    assert "poison, venom" in html_text
    assert "Hand" in html_text and "Schuh" in html_text
    assert "From geben (to give)" in html_text
    assert 'key === "a"' in html_text
    assert 'key === "b"' in html_text
    assert 'key === "t"' in html_text
    assert 'key === "x"' in html_text
    assert "ev.metaKey || ev.ctrlKey || ev.altKey" in html_text

    # Simulate human voting:
    # - Gift: pick whichever slot holds "right"
    # - Handschuh: Tie ("T") with a note
    # - Krankenhaus: pick whichever slot holds "left"
    slot_map = {(it["canonical_key"], it["lane"]): it for it in key1["items"]}
    gift_choice = (
        "A" if slot_map[("Gift|noun|n", "mnemonic")]["slot_a"] == "right" else "B"
    )
    kh_choice = (
        "A" if slot_map[("Krankenhaus|noun|n", "mnemonic")]["slot_a"] == "left" else "B"
    )

    votes_path = tmp_path / "ab_votes.json"
    votes_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "comparison_id": "cmp_seed7_a",
                "task": "memory_hooks",
                "reviewer": "blake",
                "exported_at": "2026-12-04T20:00:00Z",
                "votes": [
                    {
                        "canonical_key": "Gift|noun|n",
                        "lane": "mnemonic",
                        "choice": gift_choice,
                        "notes": "Much punchier false-friend warning.",
                    },
                    {
                        "canonical_key": "Handschuh|noun|m",
                        "lane": "mnemonic",
                        "choice": "T",
                        "notes": "Both good.",
                    },
                    {
                        "canonical_key": "Krankenhaus|noun|n",
                        "lane": "mnemonic",
                        "choice": kh_choice,
                        "notes": "",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    # Reveal automatically locates blinding_key.json from comparison_id under eval_dir
    reveal = reveal_blind_ab_votes(votes_path, eval_dir=eval_dir)
    assert reveal.comparison_id == "cmp_seed7_a"
    assert reveal.left_run_id == "secret-alpha-run"
    assert reveal.right_run_id == "secret-beta-run"
    assert reveal.reviewer == "blake"
    assert reveal.overall.total_votes == 3
    assert reveal.overall.left_wins == 1
    assert reveal.overall.right_wins == 1
    assert reveal.overall.ties == 1
    assert reveal.overall.both_bad == 0
    assert reveal.overall.decisive_votes == 2
    assert reveal.overall.left_decisive_win_rate == pytest.approx(0.5)
    assert reveal.overall.right_decisive_win_rate == pytest.approx(0.5)
    assert reveal.by_stratum["false_friend"].right_wins == 1
    assert reveal.by_stratum["opaque_compound"].ties == 1
    assert reveal.by_stratum["unpredictable_gender"].left_wins == 1
    assert reveal.by_lane["mnemonic"].total_votes == 3
    assert len(reveal.noted_votes) == 2
    assert reveal.noted_votes[0].notes == "Much punchier false-friend warning."

    # Invalid vote choice -> EvalValidationError
    bad_votes = tmp_path / "bad_votes.json"
    bad_votes.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "comparison_id": "cmp_seed7_a",
                "votes": [
                    {"canonical_key": "Gift|noun|n", "lane": "mnemonic", "choice": "Z"}
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(EvalValidationError):
        reveal_blind_ab_votes(bad_votes, eval_dir=eval_dir)


def test_blind_ab_multi_lane_diff_only_xss_and_baseline_resolution(
    tmp_path: Path,
) -> None:
    cards_dir, order_path, gs_path, eval_dir, baselines_dir = _seed_compare_workspace(
        tmp_path
    )

    multi_left = {
        "Haus": {"hook": "", "gender_cue": ""},
        "Gift": {
            "hook": "Identical hook across both runs for Gift.",
            "gender_cue": "Das Gift is neuter like a </script><script>alert(1)</script> glass jar.",
        },
        "Handschuh": {
            "hook": "Left hand-shoe hook for Handschuh.",
            "gender_cue": "Der Handschuh is masculine like a boxer's fist.",
        },
        "Krankenhaus": {
            "hook": "Left hospital hook.",
            "gender_cue": "Das Krankenhaus takes das from Haus.",
        },
    }
    multi_right = {
        "Haus": {"hook": "", "gender_cue": ""},
        "Gift": {
            "hook": "Identical hook across both runs for Gift.",
            "gender_cue": "Das Gift is neuter: picture a locked crystal bottle.",
        },
        "Handschuh": {
            "hook": "Right hand-shoe hook for Handschuh.",
            "gender_cue": "Der Handschuh is masculine: a knight's gauntlet.",
        },
        "Krankenhaus": {
            "hook": "Right hospital hook.",
            "gender_cue": "Das Krankenhaus takes das from Haus.",
        },
    }

    lanes = (LaneSpec(name="hook"), LaneSpec(name="gender_cue"))
    run_eval(
        golden_set_path=gs_path,
        lanes=lanes,
        source_mode="local_llm",
        cards_dir=cards_dir,
        order_path=order_path,
        eval_dir=eval_dir,
        run_id="multi-base",
        model="gemma-4-31b-it",
        temperature=0.2,
        prompt_version="multi_v1",
        llm_runner=_make_fake_llm_runner(multi_left),
        clock=lambda: 0.0,
    )
    run_eval(
        golden_set_path=gs_path,
        lanes=lanes,
        source_mode="local_llm",
        cards_dir=cards_dir,
        order_path=order_path,
        eval_dir=eval_dir,
        run_id="multi-cand",
        model="gemma-4-31b-it",
        temperature=0.3,
        prompt_version="multi_v2",
        llm_runner=_make_fake_llm_runner(multi_right),
        clock=lambda: 0.0,
    )
    promote_eval_run("multi-base", eval_dir=eval_dir, baselines_dir=baselines_dir)

    # Single-arg generate_blind_ab_review resolves committed baseline's local run automatically
    sheet = generate_blind_ab_review(
        "multi-cand",
        cards_dir=cards_dir,
        eval_dir=eval_dir,
        baselines_dir=baselines_dir,
        diff_only=True,
        seed=123,
        comparison_id="cmp_multi_diff",
    )
    assert sheet.left_run_id == "multi-base"
    assert sheet.right_run_id == "multi-cand"
    assert sheet.lanes == ("hook", "gender_cue")
    # Haus has 2 both-empty pairs; Gift.hook and Krankenhaus.gender_cue are identical -> 2 skipped_identical
    assert sheet.skipped_both_empty == 2
    assert sheet.skipped_identical == 2
    assert sheet.item_count == 4

    # Verify XSS script tag breakout is escaped in embedded JSON
    html_text = sheet.html_path.read_text(encoding="utf-8")
    assert "</script><script>alert(1)</script>" not in html_text
    assert "<\\/script><script>alert(1)<\\/script>" in html_text

    # Vote across both lanes and check per-lane + per-stratum tallies + both_bad ("X")
    key_data = json.loads(sheet.key_path.read_text(encoding="utf-8"))
    votes_payload = []
    for it in key_data["items"]:
        if it["lane"] == "hook":
            choice = "A" if it["slot_a"] == "right" else "B"
        else:
            choice = "X"
        votes_payload.append(
            {
                "canonical_key": it["canonical_key"],
                "lane": it["lane"],
                "choice": choice,
                "notes": "",
            }
        )

    votes_file = tmp_path / "multi_votes.json"
    votes_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "comparison_id": "cmp_multi_diff",
                "votes": votes_payload,
            }
        ),
        encoding="utf-8",
    )
    reveal = reveal_blind_ab_votes(votes_file, eval_dir=eval_dir)
    assert reveal.by_lane["hook"].right_wins == 2
    assert reveal.by_lane["hook"].right_win_rate == pytest.approx(1.0)
    assert reveal.by_lane["gender_cue"].both_bad == 2
    assert reveal.by_lane["gender_cue"].both_bad_rate == pytest.approx(1.0)
    assert reveal.by_lane["gender_cue"].right_decisive_win_rate is None

    # Duplicate votes rejected
    dup_file = tmp_path / "dup_votes.json"
    dup_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "comparison_id": "cmp_multi_diff",
                "votes": [votes_payload[0], votes_payload[0]],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(EvalValidationError, match="duplicate vote"):
        reveal_blind_ab_votes(dup_file, eval_dir=eval_dir)

    # Mismatched comparison_id rejected when explicit key_path is passed
    wrong_id_file = tmp_path / "wrong_id.json"
    wrong_id_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "comparison_id": "other_cmp",
                "votes": [votes_payload[0]],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(EvalValidationError, match="Comparison ID mismatch"):
        reveal_blind_ab_votes(wrong_id_file, key_path=sheet.key_path)


def test_compare_warnings_for_golden_set_mismatch_and_uncalibrated_judge(
    tmp_path: Path,
) -> None:
    cards_dir, order_path, gs_path, eval_dir, baselines_dir = _seed_compare_workspace(
        tmp_path
    )
    gs_alt = tmp_path / "evals" / "golden" / "memory_hooks_alt.yaml"
    gs_alt.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "task": "memory_hooks",
                "name": "memory_hooks_alt",
                "description": "Different golden set",
                "items": [
                    {
                        "canonical_key": "Gift|noun|n",
                        "stratum": "false_friend",
                        "expect": "must_generate",
                        "notes": "False friend.",
                    }
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    outputs = {
        "Haus": {"mnemonic": ""},
        "Gift": {"mnemonic": "A wrapped toxic bottle reminds you Gift means poison."},
        "Handschuh": {
            "mnemonic": "Slip tiny leather boots onto your fingers for a warm glove."
        },
        "Krankenhaus": {
            "mnemonic": "Imagine an ambulance pulling straight into a red-roofed house."
        },
    }
    _r1, _j1 = _run_and_optionally_judge_and_calibrate(
        cards_dir=cards_dir,
        order_path=order_path,
        gs_path=gs_path,
        eval_dir=eval_dir,
        run_id="gs-run-1",
        model="gemma-4-31b-it",
        prompt_version="v1",
        outputs_by_word=outputs,
        judge_models=("qwen3-32b",),
        calibrate_pass=None,
    )
    run_eval(
        golden_set_path=gs_alt,
        lanes=(LaneSpec(name="mnemonic"),),
        source_mode="local_llm",
        cards_dir=cards_dir,
        order_path=order_path,
        eval_dir=eval_dir,
        run_id="gs-run-2",
        model="gemma-4-31b-it",
        temperature=0.2,
        prompt_version="v2",
        llm_runner=_make_fake_llm_runner(outputs),
        clock=lambda: 0.0,
    )

    report = compare_eval_runs(
        "gs-run-1",
        "gs-run-2",
        eval_dir=eval_dir,
        baselines_dir=baselines_dir,
    )
    assert report.golden_set_match is False
    assert any("Golden Set SHA-256 differs" in w for w in report.warnings)
    assert any("NOT passed the Calibration Gate" in w for w in report.warnings)

    # Comparing single run without committed baseline fails clearly
    with pytest.raises(EvalValidationError, match="No committed baseline"):
        compare_eval_runs(
            "gs-run-1",
            eval_dir=eval_dir,
            baselines_dir=baselines_dir,
        )


def test_code_review_hardening_self_judge_path_traversal_and_distinct_outputs(
    tmp_path: Path,
) -> None:
    cards_dir, order_path, gs_path, eval_dir, baselines_dir = _seed_compare_workspace(
        tmp_path
    )
    outputs = {
        "Haus": {"mnemonic": ""},
        "Gift": {"mnemonic": "A wrapped toxic bottle reminds you Gift means poison."},
        "Handschuh": {
            "mnemonic": "Slip tiny leather boots onto your fingers for a warm glove."
        },
        "Krankenhaus": {
            "mnemonic": "Imagine an ambulance pulling straight into a red-roofed house."
        },
    }

    # 1. Calibrate qwen3-32b as Cross-Model Judge on a gemma-4-31b-it run
    _cross_run, _cross_judge = _run_and_optionally_judge_and_calibrate(
        cards_dir=cards_dir,
        order_path=order_path,
        gs_path=gs_path,
        eval_dir=eval_dir,
        run_id="gemma-run",
        model="gemma-4-31b-it",
        prompt_version="v1",
        outputs_by_word=outputs,
        judge_models=("qwen3-32b",),
        calibrate_pass=True,
    )

    # 2. Now generate with qwen3-32b and self-judge with --allow-self-judge.
    # Even though (qwen3-32b, default_prompt) is calibrated in the registry,
    # promote_eval_run MUST refuse self-judged artifacts as gated promotion metrics!
    self_run = run_eval(
        golden_set_path=gs_path,
        lanes=(LaneSpec(name="mnemonic"),),
        source_mode="local_llm",
        cards_dir=cards_dir,
        order_path=order_path,
        eval_dir=eval_dir,
        run_id="qwen-self-run",
        model="qwen3-32b",
        temperature=0.2,
        prompt_version="v1",
        llm_runner=_make_fake_llm_runner(outputs),
        clock=lambda: 0.0,
    )
    j_factory = _make_fake_judge_factory(
        {
            "Gift": {
                "accuracy": 5,
                "memorability": 5,
                "added_value": 5,
                "verdict": "keep",
                "rationale": "Strong hook.",
            },
            "Handschuh": {
                "accuracy": 4,
                "memorability": 4,
                "added_value": 4,
                "verdict": "keep",
                "rationale": "Good hook.",
            },
            "Krankenhaus": {
                "accuracy": 3,
                "memorability": 3,
                "added_value": 3,
                "verdict": "drop",
                "rationale": "Weak hook.",
            },
        }
    )
    judge_eval_run(
        self_run.run_dir,
        judge_models=("qwen3-32b",),
        allow_self_judge=True,
        cards_dir=cards_dir,
        eval_dir=eval_dir,
        judge_runners={"qwen3-32b": j_factory("http://127.0.0.1:1234/v1", "qwen3-32b")},
    )
    with pytest.raises(UncalibratedJudgeError, match="self-judging"):
        promote_eval_run(
            "qwen-self-run",
            eval_dir=eval_dir,
            baselines_dir=baselines_dir,
        )

    # 3. Path traversal in judge_id and comparison_id rejected with EvalValidationError
    with pytest.raises(EvalValidationError, match="Invalid judge_id"):
        promote_eval_run(
            "gemma-run",
            judge_id="../../escape",
            eval_dir=eval_dir,
            baselines_dir=baselines_dir,
        )

    traversal_votes = tmp_path / "traversal_votes.json"
    traversal_votes.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "comparison_id": "../../escape",
                "votes": [
                    {"canonical_key": "Gift|noun|n", "lane": "mnemonic", "choice": "A"}
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(EvalValidationError, match="Invalid comparison_id"):
        reveal_blind_ab_votes(traversal_votes, eval_dir=eval_dir)

    # 4. Identical output_path and key_output_path rejected in generate_blind_ab_review
    same_path = tmp_path / "same_file.out"
    with pytest.raises(EvalValidationError, match="must be separate files"):
        generate_blind_ab_review(
            "gemma-run",
            "qwen-self-run",
            cards_dir=cards_dir,
            eval_dir=eval_dir,
            baselines_dir=baselines_dir,
            output_path=same_path,
            key_output_path=same_path,
        )
