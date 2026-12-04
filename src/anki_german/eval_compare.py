"""Layer 3 metric comparison, Blind A/B HTML review, vote unblinding, and champion baseline promotion (ADR-0003)."""

from __future__ import annotations

import hashlib
import html
import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from anki_german.eval_engine import (
    DEFAULT_BASELINES_DIR,
    DEFAULT_EVAL_DIR,
    CommittedBaseline,
    EvalRunResult,
    EvalValidationError,
    ImmutableRunExistsError,
    Layer1Metrics,
    load_committed_baselines,
    load_eval_run,
)
from anki_german.eval_judge import (
    JudgeRunResult,
    JudgeSliceMetrics,
    UncalibratedJudgeError,
    _atomic_write_json,
    _format_card_morphology_and_parts,
    _safe_json_for_script,
    _validate_artifact_id,
    check_judge_artifact_calibration,
    list_judge_runs,
    load_judge_run,
    require_calibrated_judge,
    resolve_eval_run_dir,
)
from anki_german.store import DEFAULT_CARDS_DIR, Card, load_cards

BASELINE_SCHEMA_VERSION = 1
BLIND_AB_SCHEMA_VERSION = 1
AB_VOTES_SCHEMA_VERSION = 1
DEFAULT_AB_SEED = 42

VALID_AB_CHOICES: frozenset[str] = frozenset({"A", "B", "T", "X"})
_YAML_SAFE_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
_DELTA_EPSILON = 1e-9

# (metric_key, display_label, unit, higher_is_better)
_LAYER1_METRIC_SPECS: tuple[tuple[str, str, str, bool], ...] = (
    ("hard_qa_pass_rate", "Hard QA Pass Rate", "pct", True),
    ("must_skip_fp_rate", "Must-Skip FP Rate", "pct", False),
    ("must_generate_recall", "Must-Gen Recall", "pct", True),
    ("redundancy_rate", "Redundancy Rate", "pct", False),
    ("retry_rate", "Retry Rate", "pct", False),
    ("mean_seconds_per_card", "Mean s / card", "seconds", False),
    ("p95_seconds_per_card", "p95 s / card", "seconds", False),
    ("projected_full_deck_hours", "5,141-card ETA", "hours", False),
)

_LAYER2_METRIC_SPECS: tuple[tuple[str, str, str, bool], ...] = (
    ("mean_accuracy", "Judge Accuracy (1-5)", "score", True),
    ("mean_memorability", "Judge Memorability (1-5)", "score", True),
    ("mean_added_value", "Judge Added Value (1-5)", "score", True),
    ("mean_composite", "Judge Composite (1-5)", "score", True),
    ("keep_rate", "Judge Keep Rate", "pct", True),
    ("tie_break_count", "Panel Tie-Breaks", "count", False),
)


def _default_timestamp() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _opt_float(val: Any) -> float | None:
    return None if val is None else float(val)


def _atomic_write_text(path: Path, text: str) -> None:
    """Write text atomically to `path` via sibling temp file + fsync + os.replace."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        with tmp_path.open("w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _atomic_write_yaml(path: Path, payload: Mapping[str, Any]) -> None:
    rendered = yaml.safe_dump(
        dict(payload),
        sort_keys=False,
        allow_unicode=True,
        width=100,
    )
    _atomic_write_text(path, rendered)


def _select_judge_artifact_for_run(
    run_dir: Path,
    *,
    judge_id: str | None = None,
) -> JudgeRunResult | None:
    if judge_id is not None:
        clean_id = judge_id.strip()
        if not clean_id:
            raise EvalValidationError(["--judge-id must be non-empty"])
        target = Path(run_dir) / "judges" / f"{clean_id}.json"
        if not target.is_file():
            raise EvalValidationError(
                [f"Judge artifact {clean_id!r} not found at {target}"]
            )
        return load_judge_run(target)
    runs = list_judge_runs(run_dir)
    return runs[0] if runs else None


# ---------------------------------------------------------------------------
# Baseline Promotion (eval promote)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PromoteResult:
    """Result of promoting a frozen eval run into `evals/baselines/<task>.yaml`."""

    baseline: CommittedBaseline
    baseline_path: Path
    previous_run_id: str | None
    included_layer2: bool


def promote_eval_run(
    run_ref: str | Path,
    *,
    eval_dir: Path = DEFAULT_EVAL_DIR,
    baselines_dir: Path = DEFAULT_BASELINES_DIR,
    task: str | None = None,
    judge_id: str | None = None,
    include_judge: bool = True,
    require_judge: bool = False,
    notes: str = "",
    timestamp: str | None = None,
) -> PromoteResult:
    """Promote a frozen eval run to `evals/baselines/<task>.yaml` atomically.

    Writes compact aggregate metrics and provenance metadata only (never raw card outputs).
    Refuses to record uncalibrated or failed-calibration Layer 2 judge scores by enforcing
    the Calibration Gate (`require_calibrated_judge`).
    """
    if not include_judge and judge_id is not None:
        raise EvalValidationError(["Cannot combine --judge-id with --layer1-only"])
    if not include_judge and require_judge:
        raise EvalValidationError(["Cannot combine --require-judge with --layer1-only"])

    run_dir = resolve_eval_run_dir(run_ref, eval_dir=eval_dir, task=task)
    run = load_eval_run(run_dir)
    m = run.manifest

    judge_result: JudgeRunResult | None = None
    layer2_payload: dict[str, Any] | None = None

    if include_judge:
        judge_result = _select_judge_artifact_for_run(run_dir, judge_id=judge_id)
        if judge_result is None and require_judge:
            raise UncalibratedJudgeError(
                f"No Cross-Model Judge artifact found for run '{m.run_id}'. "
                f"Run `anki-german eval judge {m.run_id} --judge-model <cross-model>` and pass "
                "the Calibration Gate before promoting with --require-judge."
            )
        if judge_result is not None:
            cal_check = require_calibrated_judge(judge_result, eval_dir=eval_dir)
            calibrated_models: dict[str, Any] = {}
            for model_name in judge_result.judge_models:
                rec = cal_check.records_by_model.get(model_name)
                if rec is not None:
                    calibrated_models[model_name] = {
                        "calibration_id": rec.calibration_id,
                        "percent_agreement": rec.metrics.percent_agreement,
                        "cohens_kappa": rec.metrics.cohens_kappa,
                        "spearman_rho": rec.metrics.spearman_rho,
                        "sample_size": rec.metrics.sample_size,
                        "timestamp": rec.timestamp,
                    }
            layer2_payload = {
                "judge_id": judge_result.judge_id,
                "mode": judge_result.mode,
                "judge_models": list(judge_result.judge_models),
                "judge_prompt_version": judge_result.judge_prompt_version,
                "judge_prompt_sha256": judge_result.judge_prompt_sha256,
                "calibration_gate_passed": True,
                "calibrated_models": calibrated_models,
                "summary": {
                    "overall": judge_result.summary.overall.to_dict(),
                    "by_lane": {
                        k: v.to_dict() for k, v in judge_result.summary.by_lane.items()
                    },
                    "by_stratum": {
                        k: v.to_dict()
                        for k, v in judge_result.summary.by_stratum.items()
                    },
                },
            }

    target_path = Path(baselines_dir) / f"{m.task}.yaml"
    previous_run_id: str | None = None
    if target_path.is_file():
        existing_raw = yaml.load(
            target_path.read_text(encoding="utf-8"), Loader=_YAML_SAFE_LOADER
        )
        if isinstance(existing_raw, Mapping) and existing_raw.get("run_id"):
            previous_run_id = str(existing_raw["run_id"])

    promoted_at = timestamp or _default_timestamp()
    payload: dict[str, Any] = {
        "schema_version": BASELINE_SCHEMA_VERSION,
        "task": m.task,
        "run_id": m.run_id,
        "source_mode": m.source_mode,
        "lane": m.lane,
        "lanes": list(m.lanes),
        "generator_model": m.generator_model,
        "temperature": m.temperature,
        "prompt_version": m.prompt_version,
        "prompt_sha256": m.prompt_sha256,
        "system_prompt_sha256": m.system_prompt_sha256,
        "golden_set_path": m.golden_set_path,
        "golden_set_name": m.golden_set_name,
        "golden_set_sha256": m.golden_set_sha256,
        "git_sha": m.git_sha,
        "git_dirty": m.git_dirty,
        "run_timestamp": m.timestamp,
        "promoted_at": promoted_at,
        "layer1": run.layer1.to_dict(),
    }
    clean_notes = notes.strip()
    if clean_notes:
        payload["notes"] = clean_notes
    if layer2_payload is not None:
        payload["layer2"] = layer2_payload

    _atomic_write_yaml(target_path, payload)
    baseline = CommittedBaseline.from_dict(payload, path=target_path)
    return PromoteResult(
        baseline=baseline,
        baseline_path=target_path,
        previous_run_id=previous_run_id,
        included_layer2=layer2_payload is not None,
    )


# ---------------------------------------------------------------------------
# Metric Diffing (eval compare)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MetricDelta:
    """Single comparable metric value pair and directional delta (`right - left`)."""

    name: str
    label: str
    unit: str
    higher_is_better: bool
    left_value: float | None
    right_value: float | None
    delta: float | None
    improved: bool | None


@dataclass(frozen=True)
class SideSummary:
    """Compact provenance metadata for one side of an eval comparison."""

    label: str
    source_kind: str  # "committed_baseline" | "frozen_run"
    run_id: str
    task: str
    lanes: tuple[str, ...]
    generator_model: str
    temperature: float | None
    prompt_version: str
    prompt_sha256: str
    golden_set_path: str
    golden_set_sha256: str
    judge_id: str | None = None
    judge_mode: str | None = None
    judge_models: tuple[str, ...] = ()
    judge_prompt_version: str | None = None
    judge_prompt_sha256: str | None = None
    judge_calibrated: bool | None = None


@dataclass(frozen=True)
class ComparisonReport:
    """Structured Layer 1 + Layer 2 metric diff between two runs or a run and baseline."""

    task: str
    left: SideSummary
    right: SideSummary
    golden_set_match: bool
    layer1_overall: tuple[MetricDelta, ...]
    layer1_by_lane: dict[str, tuple[MetricDelta, ...]]
    layer1_by_stratum: dict[str, tuple[MetricDelta, ...]]
    layer2_overall: tuple[MetricDelta, ...]
    layer2_by_lane: dict[str, tuple[MetricDelta, ...]]
    layer2_by_stratum: dict[str, tuple[MetricDelta, ...]]
    warnings: tuple[str, ...]


def _build_metric_delta(
    *,
    name: str,
    label: str,
    unit: str,
    higher_is_better: bool,
    left_value: float | None,
    right_value: float | None,
) -> MetricDelta:
    if left_value is None or right_value is None:
        return MetricDelta(
            name=name,
            label=label,
            unit=unit,
            higher_is_better=higher_is_better,
            left_value=left_value,
            right_value=right_value,
            delta=None,
            improved=None,
        )
    delta = round(right_value - left_value, 6)
    if abs(delta) <= _DELTA_EPSILON:
        improved: bool | None = None
    else:
        improved = (delta > 0.0) if higher_is_better else (delta < 0.0)
    return MetricDelta(
        name=name,
        label=label,
        unit=unit,
        higher_is_better=higher_is_better,
        left_value=left_value,
        right_value=right_value,
        delta=delta,
        improved=improved,
    )


def _layer1_metrics_to_map(
    metrics: Layer1Metrics | Mapping[str, Any],
) -> dict[str, float | None]:
    if isinstance(metrics, Layer1Metrics):
        return {
            "hard_qa_pass_rate": metrics.hard_qa_pass_rate,
            "must_skip_fp_rate": metrics.must_skip_fp_rate,
            "must_generate_recall": metrics.must_generate_recall,
            "redundancy_rate": metrics.redundancy_rate,
            "retry_rate": metrics.retry_rate,
            "mean_seconds_per_card": metrics.mean_seconds_per_card,
            "p95_seconds_per_card": metrics.p95_seconds_per_card,
            "projected_full_deck_hours": metrics.projected_full_deck_hours,
        }
    return {
        key: _opt_float(metrics.get(key))
        for key, _label, _unit, _hib in _LAYER1_METRIC_SPECS
    }


def _baseline_overall_layer1_map(
    baseline: CommittedBaseline,
) -> dict[str, float | None]:
    return {
        "hard_qa_pass_rate": baseline.hard_qa_pass_rate,
        "must_skip_fp_rate": baseline.must_skip_fp_rate,
        "must_generate_recall": baseline.must_generate_recall,
        "redundancy_rate": baseline.redundancy_rate,
        "retry_rate": baseline.retry_rate,
        "mean_seconds_per_card": baseline.mean_seconds_per_card,
        "p95_seconds_per_card": baseline.p95_seconds_per_card,
        "projected_full_deck_hours": baseline.projected_full_deck_hours,
    }


def _layer2_slice_to_map(
    metrics: JudgeSliceMetrics | Mapping[str, Any] | None,
) -> dict[str, float | None]:
    if metrics is None:
        return {key: None for key, _l, _u, _h in _LAYER2_METRIC_SPECS}
    if isinstance(metrics, JudgeSliceMetrics):
        return {
            "mean_accuracy": metrics.mean_accuracy,
            "mean_memorability": metrics.mean_memorability,
            "mean_added_value": metrics.mean_added_value,
            "mean_composite": metrics.mean_composite,
            "keep_rate": metrics.keep_rate,
            "tie_break_count": float(metrics.tie_break_count),
        }
    return {
        key: _opt_float(metrics.get(key))
        for key, _label, _unit, _hib in _LAYER2_METRIC_SPECS
    }


def _diff_metric_maps(
    specs: Sequence[tuple[str, str, str, bool]],
    left_map: Mapping[str, float | None],
    right_map: Mapping[str, float | None],
) -> tuple[MetricDelta, ...]:
    return tuple(
        _build_metric_delta(
            name=key,
            label=label,
            unit=unit,
            higher_is_better=hib,
            left_value=left_map.get(key),
            right_value=right_map.get(key),
        )
        for key, label, unit, hib in specs
    )


def _side_from_run(
    run: EvalRunResult,
    *,
    label: str,
    judge_result: JudgeRunResult | None,
    judge_calibrated: bool | None,
) -> SideSummary:
    m = run.manifest
    return SideSummary(
        label=label,
        source_kind="frozen_run",
        run_id=m.run_id,
        task=m.task,
        lanes=m.lanes,
        generator_model=m.generator_model,
        temperature=m.temperature,
        prompt_version=m.prompt_version,
        prompt_sha256=m.prompt_sha256,
        golden_set_path=m.golden_set_path,
        golden_set_sha256=m.golden_set_sha256,
        judge_id=judge_result.judge_id if judge_result is not None else None,
        judge_mode=judge_result.mode if judge_result is not None else None,
        judge_models=judge_result.judge_models if judge_result is not None else (),
        judge_prompt_version=(
            judge_result.judge_prompt_version if judge_result is not None else None
        ),
        judge_prompt_sha256=(
            judge_result.judge_prompt_sha256 if judge_result is not None else None
        ),
        judge_calibrated=judge_calibrated,
    )


def _side_from_baseline(baseline: CommittedBaseline) -> SideSummary:
    l2 = baseline.layer2
    return SideSummary(
        label="Baseline",
        source_kind="committed_baseline",
        run_id=baseline.run_id,
        task=baseline.task,
        lanes=baseline.lanes,
        generator_model=baseline.generator_model,
        temperature=baseline.temperature,
        prompt_version=baseline.prompt_version,
        prompt_sha256=baseline.prompt_sha256,
        golden_set_path=baseline.golden_set_path,
        golden_set_sha256=baseline.golden_set_sha256,
        judge_id=l2.judge_id if l2 is not None else None,
        judge_mode=l2.mode if l2 is not None else None,
        judge_models=l2.judge_models if l2 is not None else (),
        judge_prompt_version=l2.judge_prompt_version if l2 is not None else None,
        judge_prompt_sha256=l2.judge_prompt_sha256 if l2 is not None else None,
        judge_calibrated=l2.calibration_gate_passed if l2 is not None else None,
    )


def compare_eval_runs(
    first_run_ref: str | Path,
    second_run_ref: str | Path | None = None,
    *,
    eval_dir: Path = DEFAULT_EVAL_DIR,
    baselines_dir: Path = DEFAULT_BASELINES_DIR,
    task: str | None = None,
    left_judge_id: str | None = None,
    right_judge_id: str | None = None,
) -> ComparisonReport:
    """Compare Layer 1 and Layer 2 metrics between two runs or a run and the committed baseline."""
    warnings: list[str] = []

    if second_run_ref is None:
        if left_judge_id is not None:
            raise EvalValidationError(
                [
                    (
                        "--left-judge-id cannot be used when comparing against a committed baseline "
                        "(baselines store their single promoted calibrated judge summary)"
                    )
                ]
            )
        right_dir = resolve_eval_run_dir(first_run_ref, eval_dir=eval_dir, task=task)
        right_run = load_eval_run(right_dir)
        task_name = right_run.manifest.task

        baselines = load_committed_baselines(baselines_dir, task=task_name)
        baseline = baselines.get(task_name)
        if baseline is None:
            raise EvalValidationError(
                [
                    (
                        f"No committed baseline found for task {task_name!r} at "
                        f"{Path(baselines_dir) / f'{task_name}.yaml'}. "
                        "Pass two run IDs (`anki-german eval compare <run_a> <run_b>`) "
                        "or promote a baseline first with `anki-german eval promote <run_id>`."
                    )
                ]
            )

        right_judge = _select_judge_artifact_for_run(
            right_run.run_dir, judge_id=right_judge_id
        )
        right_j_cal: bool | None = None
        if right_judge is not None:
            right_j_cal = check_judge_artifact_calibration(
                right_judge, eval_dir=eval_dir
            ).calibrated

        left_side = _side_from_baseline(baseline)
        right_side = _side_from_run(
            right_run,
            label="Candidate",
            judge_result=right_judge,
            judge_calibrated=right_j_cal,
        )

        left_l1_overall = _baseline_overall_layer1_map(baseline)
        right_l1_overall = _layer1_metrics_to_map(right_run.layer1.overall)
        left_l1_by_lane: Mapping[str, Mapping[str, Any] | Layer1Metrics] = (
            baseline.layer1_by_lane
        )
        right_l1_by_lane: Mapping[str, Mapping[str, Any] | Layer1Metrics] = (
            right_run.layer1.by_lane
        )
        left_l1_by_stratum: Mapping[str, Mapping[str, Any] | Layer1Metrics] = (
            baseline.layer1_by_stratum
        )
        right_l1_by_stratum: Mapping[str, Mapping[str, Any] | Layer1Metrics] = (
            right_run.layer1.by_stratum
        )

        has_l2 = (baseline.layer2 is not None) or (right_judge is not None)
        left_l2_overall = (
            {
                "mean_accuracy": baseline.layer2.mean_accuracy,
                "mean_memorability": baseline.layer2.mean_memorability,
                "mean_added_value": baseline.layer2.mean_added_value,
                "mean_composite": baseline.layer2.mean_composite,
                "keep_rate": baseline.layer2.keep_rate,
                "tie_break_count": float(baseline.layer2.tie_break_count),
            }
            if baseline.layer2 is not None
            else _layer2_slice_to_map(None)
        )
        right_l2_overall = _layer2_slice_to_map(
            right_judge.summary.overall if right_judge is not None else None
        )
        left_l2_by_lane: Mapping[str, Mapping[str, Any] | JudgeSliceMetrics] = (
            baseline.layer2.by_lane if baseline.layer2 is not None else {}
        )
        right_l2_by_lane: Mapping[str, Mapping[str, Any] | JudgeSliceMetrics] = (
            right_judge.summary.by_lane if right_judge is not None else {}
        )
        left_l2_by_stratum: Mapping[str, Mapping[str, Any] | JudgeSliceMetrics] = (
            baseline.layer2.by_stratum if baseline.layer2 is not None else {}
        )
        right_l2_by_stratum: Mapping[str, Mapping[str, Any] | JudgeSliceMetrics] = (
            right_judge.summary.by_stratum if right_judge is not None else {}
        )
    else:
        left_dir = resolve_eval_run_dir(first_run_ref, eval_dir=eval_dir, task=task)
        right_dir = resolve_eval_run_dir(second_run_ref, eval_dir=eval_dir, task=task)
        left_run = load_eval_run(left_dir)
        right_run = load_eval_run(right_dir)
        if left_run.manifest.task != right_run.manifest.task:
            raise EvalValidationError(
                [
                    (
                        f"Cannot compare runs from different tasks: "
                        f"{left_run.manifest.run_id!r} ({left_run.manifest.task}) vs "
                        f"{right_run.manifest.run_id!r} ({right_run.manifest.task})"
                    )
                ]
            )
        task_name = left_run.manifest.task

        left_judge = _select_judge_artifact_for_run(
            left_run.run_dir, judge_id=left_judge_id
        )
        right_judge = _select_judge_artifact_for_run(
            right_run.run_dir, judge_id=right_judge_id
        )
        left_j_cal = (
            check_judge_artifact_calibration(left_judge, eval_dir=eval_dir).calibrated
            if left_judge is not None
            else None
        )
        right_j_cal = (
            check_judge_artifact_calibration(right_judge, eval_dir=eval_dir).calibrated
            if right_judge is not None
            else None
        )

        left_side = _side_from_run(
            left_run,
            label="Left",
            judge_result=left_judge,
            judge_calibrated=left_j_cal,
        )
        right_side = _side_from_run(
            right_run,
            label="Right",
            judge_result=right_judge,
            judge_calibrated=right_j_cal,
        )

        left_l1_overall = _layer1_metrics_to_map(left_run.layer1.overall)
        right_l1_overall = _layer1_metrics_to_map(right_run.layer1.overall)
        left_l1_by_lane = left_run.layer1.by_lane
        right_l1_by_lane = right_run.layer1.by_lane
        left_l1_by_stratum = left_run.layer1.by_stratum
        right_l1_by_stratum = right_run.layer1.by_stratum

        has_l2 = (left_judge is not None) or (right_judge is not None)
        left_l2_overall = _layer2_slice_to_map(
            left_judge.summary.overall if left_judge is not None else None
        )
        right_l2_overall = _layer2_slice_to_map(
            right_judge.summary.overall if right_judge is not None else None
        )
        left_l2_by_lane = left_judge.summary.by_lane if left_judge is not None else {}
        right_l2_by_lane = (
            right_judge.summary.by_lane if right_judge is not None else {}
        )
        left_l2_by_stratum = (
            left_judge.summary.by_stratum if left_judge is not None else {}
        )
        right_l2_by_stratum = (
            right_judge.summary.by_stratum if right_judge is not None else {}
        )

    golden_set_match = (
        bool(left_side.golden_set_sha256)
        and left_side.golden_set_sha256 == right_side.golden_set_sha256
    )
    if not golden_set_match:
        warnings.append(
            f"Golden Set SHA-256 differs ({left_side.golden_set_sha256[:12] or 'missing'} vs "
            f"{right_side.golden_set_sha256[:12] or 'missing'}); metric comparison is not strictly apples-to-apples."
        )
    if set(left_side.lanes) != set(right_side.lanes):
        warnings.append(
            f"Evaluated lanes differ ({','.join(left_side.lanes)} vs {','.join(right_side.lanes)})."
        )
    if left_side.judge_id and left_side.judge_calibrated is False:
        warnings.append(
            f"{left_side.label} judge '{left_side.judge_id}' ({', '.join(left_side.judge_models)}) "
            "has NOT passed the Calibration Gate."
        )
    if right_side.judge_id and right_side.judge_calibrated is False:
        warnings.append(
            f"{right_side.label} judge '{right_side.judge_id}' ({', '.join(right_side.judge_models)}) "
            "has NOT passed the Calibration Gate."
        )
    if (
        left_side.judge_id
        and right_side.judge_id
        and (
            left_side.judge_models != right_side.judge_models
            or left_side.judge_prompt_sha256 != right_side.judge_prompt_sha256
        )
    ):
        warnings.append(
            "Left and Right were judged with different judge models or judge prompts; "
            "re-judge both runs with the same calibrated judge for apples-to-apples Layer 2 deltas."
        )

    layer1_overall = _diff_metric_maps(
        _LAYER1_METRIC_SPECS, left_l1_overall, right_l1_overall
    )
    lane_keys = sorted(set(left_l1_by_lane.keys()) | set(right_l1_by_lane.keys()))
    layer1_by_lane = {
        lane_k: _diff_metric_maps(
            _LAYER1_METRIC_SPECS,
            _layer1_metrics_to_map(left_l1_by_lane[lane_k])
            if lane_k in left_l1_by_lane
            else {},
            _layer1_metrics_to_map(right_l1_by_lane[lane_k])
            if lane_k in right_l1_by_lane
            else {},
        )
        for lane_k in lane_keys
    }
    stratum_keys = sorted(
        set(left_l1_by_stratum.keys()) | set(right_l1_by_stratum.keys())
    )
    layer1_by_stratum = {
        s_k: _diff_metric_maps(
            _LAYER1_METRIC_SPECS,
            _layer1_metrics_to_map(left_l1_by_stratum[s_k])
            if s_k in left_l1_by_stratum
            else {},
            _layer1_metrics_to_map(right_l1_by_stratum[s_k])
            if s_k in right_l1_by_stratum
            else {},
        )
        for s_k in stratum_keys
    }

    if has_l2:
        layer2_overall = _diff_metric_maps(
            _LAYER2_METRIC_SPECS, left_l2_overall, right_l2_overall
        )
        l2_lane_keys = sorted(
            set(left_l2_by_lane.keys()) | set(right_l2_by_lane.keys())
        )
        layer2_by_lane = {
            lane_k: _diff_metric_maps(
                _LAYER2_METRIC_SPECS,
                _layer2_slice_to_map(left_l2_by_lane.get(lane_k)),
                _layer2_slice_to_map(right_l2_by_lane.get(lane_k)),
            )
            for lane_k in l2_lane_keys
        }
        l2_stratum_keys = sorted(
            set(left_l2_by_stratum.keys()) | set(right_l2_by_stratum.keys())
        )
        layer2_by_stratum = {
            s_k: _diff_metric_maps(
                _LAYER2_METRIC_SPECS,
                _layer2_slice_to_map(left_l2_by_stratum.get(s_k)),
                _layer2_slice_to_map(right_l2_by_stratum.get(s_k)),
            )
            for s_k in l2_stratum_keys
        }
    else:
        layer2_overall = ()
        layer2_by_lane = {}
        layer2_by_stratum = {}

    return ComparisonReport(
        task=task_name,
        left=left_side,
        right=right_side,
        golden_set_match=golden_set_match,
        layer1_overall=layer1_overall,
        layer1_by_lane=layer1_by_lane,
        layer1_by_stratum=layer1_by_stratum,
        layer2_overall=layer2_overall,
        layer2_by_lane=layer2_by_lane,
        layer2_by_stratum=layer2_by_stratum,
        warnings=tuple(warnings),
    )


# ---------------------------------------------------------------------------
# Blind A/B Pairwise HTML Review & Vote Unblinding (eval compare --html / --reveal)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BlindingSlotEntry:
    """Mapping from anonymized A/B slots back to left/right runs for one (card, lane)."""

    canonical_key: str
    lane: str
    stratum: str
    slot_a: str  # "left" | "right"
    slot_b: str  # "right" | "left"

    def to_dict(self) -> dict[str, str]:
        return {
            "canonical_key": self.canonical_key,
            "lane": self.lane,
            "stratum": self.stratum,
            "slot_a": self.slot_a,
            "slot_b": self.slot_b,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> BlindingSlotEntry:
        slot_a = str(data["slot_a"]).strip().lower()
        slot_b = str(data["slot_b"]).strip().lower()
        if {slot_a, slot_b} != {"left", "right"}:
            raise EvalValidationError(
                [
                    (
                        f"Invalid blinding slot mapping for {data.get('canonical_key')!r}: "
                        f"slot_a={slot_a!r}, slot_b={slot_b!r}"
                    )
                ]
            )
        return cls(
            canonical_key=str(data["canonical_key"]),
            lane=str(data["lane"]),
            stratum=str(data["stratum"]),
            slot_a=slot_a,
            slot_b=slot_b,
        )


@dataclass(frozen=True)
class BlindingKey:
    """Secret blinding key saved separately from the Blind A/B HTML page."""

    schema_version: int
    comparison_id: str
    task: str
    created_at: str
    seed: int
    left_run_id: str
    left_model: str
    left_prompt_version: str
    left_run_dir: str
    right_run_id: str
    right_model: str
    right_prompt_version: str
    right_run_dir: str
    lanes: tuple[str, ...]
    items: tuple[BlindingSlotEntry, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "comparison_id": self.comparison_id,
            "task": self.task,
            "created_at": self.created_at,
            "seed": self.seed,
            "left_run_id": self.left_run_id,
            "left_model": self.left_model,
            "left_prompt_version": self.left_prompt_version,
            "left_run_dir": self.left_run_dir,
            "right_run_id": self.right_run_id,
            "right_model": self.right_model,
            "right_prompt_version": self.right_prompt_version,
            "right_run_dir": self.right_run_dir,
            "lanes": list(self.lanes),
            "items": [it.to_dict() for it in self.items],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> BlindingKey:
        items_raw = data.get("items")
        if not isinstance(items_raw, list) or not items_raw:
            raise EvalValidationError(
                ["Blinding key must contain a non-empty 'items' list"]
            )
        return cls(
            schema_version=int(data.get("schema_version", BLIND_AB_SCHEMA_VERSION)),
            comparison_id=str(data["comparison_id"]),
            task=str(data["task"]),
            created_at=str(data.get("created_at", "")),
            seed=int(data["seed"]),
            left_run_id=str(data["left_run_id"]),
            left_model=str(data.get("left_model", "")),
            left_prompt_version=str(data.get("left_prompt_version", "")),
            left_run_dir=str(data.get("left_run_dir", "")),
            right_run_id=str(data["right_run_id"]),
            right_model=str(data.get("right_model", "")),
            right_prompt_version=str(data.get("right_prompt_version", "")),
            right_run_dir=str(data.get("right_run_dir", "")),
            lanes=tuple(str(x) for x in (data.get("lanes") or ())),
            items=tuple(BlindingSlotEntry.from_dict(it) for it in items_raw),
        )


@dataclass(frozen=True)
class BlindABSheetResult:
    """Metadata returned after writing a Blind A/B HTML page and its separate blinding key."""

    comparison_id: str
    task: str
    left_run_id: str
    right_run_id: str
    html_path: Path
    key_path: Path
    seed: int
    item_count: int
    skipped_both_empty: int
    skipped_identical: int
    lanes: tuple[str, ...]


def _deterministic_slot_assignment(
    seed: int, canonical_key: str, lane: str
) -> tuple[str, str]:
    """Deterministically assign `(slot_a, slot_b)` to `('left', 'right')` or `('right', 'left')`."""
    digest = hashlib.sha256(f"{seed}:{canonical_key}:{lane}".encode()).digest()
    if digest[0] & 1:
        return ("right", "left")
    return ("left", "right")


def _generate_opaque_comparison_id(
    *,
    left_run_id: str,
    right_run_id: str,
    seed: int,
    timestamp: str,
) -> str:
    """Create an opaque comparison ID that does not leak run IDs or model names."""
    digest = hashlib.sha256(
        f"{left_run_id}|{right_run_id}|{seed}|{timestamp}".encode()
    ).hexdigest()
    return f"ab_{digest[:12]}"


def _resolve_two_runs_for_ab(
    first_run_ref: str | Path,
    second_run_ref: str | Path | None,
    *,
    eval_dir: Path,
    baselines_dir: Path,
    task: str | None,
) -> tuple[EvalRunResult, EvalRunResult]:
    if second_run_ref is not None:
        left_dir = resolve_eval_run_dir(first_run_ref, eval_dir=eval_dir, task=task)
        right_dir = resolve_eval_run_dir(second_run_ref, eval_dir=eval_dir, task=task)
        left_run = load_eval_run(left_dir)
        right_run = load_eval_run(right_dir)
        if left_run.manifest.task != right_run.manifest.task:
            raise EvalValidationError(
                [
                    (
                        f"Cannot build Blind A/B review across different tasks: "
                        f"{left_run.manifest.task!r} vs {right_run.manifest.task!r}"
                    )
                ]
            )
        return left_run, right_run

    right_dir = resolve_eval_run_dir(first_run_ref, eval_dir=eval_dir, task=task)
    right_run = load_eval_run(right_dir)
    task_name = right_run.manifest.task
    baselines = load_committed_baselines(baselines_dir, task=task_name)
    baseline = baselines.get(task_name)
    if baseline is None:
        raise EvalValidationError(
            [
                (
                    f"No committed baseline found for task {task_name!r}. "
                    "Pass two run IDs (`anki-german eval compare <run_a> <run_b> --html`) "
                    "or promote a baseline first."
                )
            ]
        )
    try:
        left_dir = resolve_eval_run_dir(
            baseline.run_id, eval_dir=eval_dir, task=task_name
        )
    except EvalValidationError:
        raise EvalValidationError(
            [
                (
                    f"Committed baseline run '{baseline.run_id}' is not present locally under "
                    f"{eval_dir / task_name}. Committed baselines store aggregate numbers only "
                    "(no raw card outputs); pass two local run IDs to generate a Blind A/B HTML page."
                )
            ]
        ) from None
    return load_eval_run(left_dir), right_run


def _render_blind_ab_html(
    *,
    comparison_id: str,
    task: str,
    items: Sequence[dict[str, Any]],
) -> str:
    """Render a self-contained static HTML Blind A/B review page (zero run/model identity leaks)."""
    safe_title = html.escape(f"Blind A/B Review — {task} ({comparison_id})")
    safe_cmp_id = html.escape(comparison_id)
    safe_task = html.escape(task)
    payload_json = _safe_json_for_script(
        {
            "schema_version": AB_VOTES_SCHEMA_VERSION,
            "comparison_id": comparison_id,
            "task": task,
            "items": list(items),
        }
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{safe_title}</title>
<style>
  :root {{
    --bg: #0f172a;
    --surface: #1e293b;
    --surface-alt: #0b1220;
    --border: #334155;
    --text: #f1f5f9;
    --muted: #94a3b8;
    --accent: #38bdf8;
    --win-a: #22c55e;
    --win-b: #a855f7;
    --tie: #f59e0b;
    --bad: #ef4444;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.5;
  }}
  .wrap {{ max-width: 1080px; margin: 0 auto; padding: 20px 18px 64px; }}
  header {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    border-bottom: 1px solid var(--border);
    padding-bottom: 14px;
    margin-bottom: 18px;
  }}
  h1 {{ font-size: 1.2rem; margin: 0; }}
  .meta {{ color: var(--muted); font-size: 0.88rem; }}
  .toolbar {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 10px;
    margin-bottom: 16px;
  }}
  .progress-wrap {{ flex: 1; min-width: 200px; }}
  .progress-bar {{
    height: 8px;
    border-radius: 999px;
    background: var(--surface);
    overflow: hidden;
    margin-top: 4px;
  }}
  .progress-fill {{
    height: 100%;
    width: 0%;
    background: var(--accent);
    transition: width 0.2s ease;
  }}
  button {{
    border: 1px solid var(--border);
    background: var(--surface);
    color: var(--text);
    padding: 8px 13px;
    border-radius: 8px;
    cursor: pointer;
    font-size: 0.9rem;
  }}
  button:hover {{ border-color: var(--accent); }}
  button.primary {{
    background: #0284c7;
    border-color: #0284c7;
    color: #fff;
    font-weight: 600;
  }}
  button.primary:hover {{ background: #0369a1; }}
  input[type="text"] {{
    background: var(--surface-alt);
    border: 1px solid var(--border);
    color: var(--text);
    border-radius: 8px;
    padding: 8px 10px;
    font-size: 0.9rem;
  }}
  .card {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 20px;
  }}
  .word-row {{
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 10px;
    margin-bottom: 12px;
  }}
  .word {{ font-size: 1.55rem; font-weight: 700; }}
  .badge {{
    font-size: 0.78rem;
    color: var(--muted);
    background: var(--surface-alt);
    border: 1px solid var(--border);
    border-radius: 999px;
    padding: 2px 9px;
  }}
  .context-grid {{
    display: grid;
    grid-template-columns: 120px 1fr;
    gap: 6px 12px;
    font-size: 0.92rem;
    margin-bottom: 18px;
  }}
  .label {{ color: var(--muted); font-weight: 600; }}
  .ab-grid {{
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 14px;
    margin: 16px 0 18px;
  }}
  @media (max-width: 720px) {{
    .ab-grid {{ grid-template-columns: 1fr; }}
  }}
  .ab-box {{
    background: var(--surface-alt);
    border: 2px solid var(--border);
    border-radius: 10px;
    padding: 14px 16px;
    cursor: pointer;
    transition: border-color 0.15s ease, background 0.15s ease;
  }}
  .ab-box:hover {{ border-color: var(--accent); }}
  .ab-box.selected-a {{ border-color: var(--win-a); background: rgba(34, 197, 94, 0.08); }}
  .ab-box.selected-b {{ border-color: var(--win-b); background: rgba(168, 85, 247, 0.08); }}
  .ab-label {{
    font-size: 0.78rem;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--accent);
    font-weight: 700;
    margin-bottom: 8px;
  }}
  .ab-text {{ font-size: 1.04rem; white-space: pre-wrap; }}
  .ab-empty {{ color: var(--muted); font-style: italic; }}
  .vote-bar {{
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    padding-top: 12px;
    border-top: 1px solid var(--border);
    margin-bottom: 12px;
  }}
  .vote-btn {{
    flex: 1;
    min-width: 130px;
    font-weight: 600;
    padding: 10px 14px;
  }}
  .vote-btn.choice-A.active {{ background: var(--win-a); border-color: var(--win-a); color: #052e16; }}
  .vote-btn.choice-B.active {{ background: var(--win-b); border-color: var(--win-b); color: #fff; }}
  .vote-btn.choice-T.active {{ background: var(--tie); border-color: var(--tie); color: #1c1917; }}
  .vote-btn.choice-X.active {{ background: var(--bad); border-color: var(--bad); color: #fff; }}
  .notes-row {{
    display: flex;
    gap: 10px;
    align-items: center;
  }}
  .notes {{ width: 100%; }}
  .nav {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-top: 18px;
    gap: 10px;
  }}
  .kbd-help {{
    margin-top: 14px;
    font-size: 0.82rem;
    color: var(--muted);
  }}
  kbd {{
    background: var(--surface-alt);
    border: 1px solid var(--border);
    border-radius: 4px;
    padding: 1px 5px;
    font-size: 0.8rem;
  }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>Blind A/B Pairwise Review — {safe_task}</h1>
      <div class="meta">Comparison: <code>{safe_cmp_id}</code> · Outputs A &amp; B are randomly flipped per card and blinded until reveal.</div>
    </div>
    <div>
      <input id="reviewerInput" type="text" placeholder="Reviewer name (optional)" aria-label="Reviewer name">
      <button id="exportBtn" class="primary" type="button">Export Votes JSON</button>
    </div>
  </header>

  <div class="toolbar">
    <div class="progress-wrap">
      <div id="progressText" class="meta">0 / 0 voted</div>
      <div class="progress-bar"><div id="progressFill" class="progress-fill"></div></div>
    </div>
    <button id="filterUnvotedBtn" type="button">Filter: All</button>
  </div>

  <main id="cardContainer"></main>

  <div class="nav">
    <button id="prevBtn" type="button">&larr; Previous (P)</button>
    <div id="positionLabel" class="meta"></div>
    <button id="nextBtn" type="button">Next (N) &rarr;</button>
  </div>

  <div class="kbd-help">
    Shortcuts: <kbd>A</kbd> Output A wins · <kbd>B</kbd> Output B wins · <kbd>T</kbd> Tie ·
    <kbd>X</kbd> Both bad · <kbd>N</kbd>/<kbd>&rarr;</kbd> Next · <kbd>P</kbd>/<kbd>&larr;</kbd> Prev ·
    <kbd>Esc</kbd> Leave note box. Votes auto-save locally in this browser.
  </div>
</div>

<script>
const AB_DATA = {payload_json};
const STORAGE_KEY = "anki_german_blind_ab_" + AB_DATA.comparison_id;

let votesByKey = {{}};
let currentIdx = 0;
let unvotedOnly = false;

function itemKey(item) {{
  return item.canonical_key + "::" + item.lane;
}}

function isVoted(entry) {{
  return Boolean(entry && ["A", "B", "T", "X"].includes(entry.choice));
}}

function loadSaved() {{
  try {{
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return;
    const parsed = JSON.parse(raw);
    if (parsed && typeof parsed === "object") {{
      votesByKey = parsed.votesByKey || {{}};
      if (parsed.reviewer) {{
        document.getElementById("reviewerInput").value = parsed.reviewer;
      }}
    }}
  }} catch (_err) {{
    // Ignore unavailable localStorage
  }}
}}

function persistSaved() {{
  try {{
    localStorage.setItem(STORAGE_KEY, JSON.stringify({{
      reviewer: document.getElementById("reviewerInput").value.trim(),
      votesByKey,
    }}));
  }} catch (_err) {{
    // Ignore storage quota errors
  }}
}}

function ensureEntry(item) {{
  const k = itemKey(item);
  if (!votesByKey[k]) {{
    votesByKey[k] = {{
      canonical_key: item.canonical_key,
      lane: item.lane,
      choice: null,
      notes: "",
    }};
  }}
  return votesByKey[k];
}}

function visibleItems() {{
  if (!unvotedOnly) return AB_DATA.items;
  return AB_DATA.items.filter((it) => !isVoted(votesByKey[itemKey(it)]));
}}

function updateProgress() {{
  const total = AB_DATA.items.length;
  const done = AB_DATA.items.filter((it) => isVoted(votesByKey[itemKey(it)])).length;
  const pct = total > 0 ? Math.round((done / total) * 100) : 0;
  document.getElementById("progressText").textContent = done + " / " + total + " voted (" + pct + "%)";
  document.getElementById("progressFill").style.width = pct + "%";
}}

function el(tag, className, text) {{
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = text;
  return node;
}}

function render() {{
  updateProgress();
  const list = visibleItems();
  const container = document.getElementById("cardContainer");
  container.textContent = "";

  if (list.length === 0) {{
    const empty = el("div", "card", "All items in this view are voted. Click Export Votes JSON above.");
    container.appendChild(empty);
    document.getElementById("positionLabel").textContent = "0 / 0";
    return;
  }}

  if (currentIdx >= list.length) currentIdx = list.length - 1;
  if (currentIdx < 0) currentIdx = 0;

  const item = list[currentIdx];
  const entry = ensureEntry(item);
  document.getElementById("positionLabel").textContent =
    "Card " + (currentIdx + 1) + " of " + list.length;

  const card = el("section", "card");

  const wordRow = el("div", "word-row");
  wordRow.appendChild(el("div", "word", item.display_word));
  wordRow.appendChild(el("span", "badge", item.pos));
  if (item.ipa) wordRow.appendChild(el("span", "badge", "/" + item.ipa + "/"));
  wordRow.appendChild(el("span", "badge", "stratum: " + item.stratum));
  wordRow.appendChild(el("span", "badge", "lane: " + item.lane));
  card.appendChild(wordRow);

  const ctx = el("div", "context-grid");
  const addRow = (lbl, val) => {{
    if (!val) return;
    ctx.appendChild(el("div", "label", lbl));
    ctx.appendChild(el("div", "", val));
  }};
  addRow("Definition", item.definition);
  addRow("Morphology", item.morphology);
  addRow("Parts", item.parts);
  addRow("Example DE", item.example_de);
  addRow("Example EN", item.example_en);
  addRow("Existing Story", item.story);
  card.appendChild(ctx);

  const abGrid = el("div", "ab-grid");

  const buildSlotBox = (slotLetter, text) => {{
    const selClass =
      entry.choice === slotLetter
        ? (slotLetter === "A" ? " selected-a" : " selected-b")
        : "";
    const box = el("div", "ab-box" + selClass);
    box.appendChild(el("div", "ab-label", "Output " + slotLetter));
    if (text && text.trim()) {{
      box.appendChild(el("div", "ab-text", text));
    }} else {{
      box.appendChild(el("div", "ab-text ab-empty", "(empty — model skipped)"));
    }}
    box.addEventListener("click", () => {{
      entry.choice = slotLetter;
      persistSaved();
      render();
    }});
    return box;
  }};

  abGrid.appendChild(buildSlotBox("A", item.output_a));
  abGrid.appendChild(buildSlotBox("B", item.output_b));
  card.appendChild(abGrid);

  const voteBar = el("div", "vote-bar");
  const choices = [
    ["A", "Output A Wins (A)"],
    ["B", "Output B Wins (B)"],
    ["T", "Tie (T)"],
    ["X", "Both Bad (X)"],
  ];
  for (const [code, label] of choices) {{
    const btn = el(
      "button",
      "vote-btn choice-" + code + (entry.choice === code ? " active" : ""),
      label
    );
    btn.type = "button";
    btn.addEventListener("click", () => {{
      entry.choice = code;
      persistSaved();
      render();
    }});
    voteBar.appendChild(btn);
  }}
  card.appendChild(voteBar);

  const notesRow = el("div", "notes-row");
  const nInput = el("input", "notes");
  nInput.type = "text";
  nInput.placeholder = "Optional short note (why A, B, Tie, or Both Bad?)";
  nInput.value = entry.notes || "";
  nInput.addEventListener("input", (ev) => {{
    entry.notes = ev.target.value;
    persistSaved();
  }});
  nInput.addEventListener("keydown", (ev) => {{
    if (ev.key === "Escape") nInput.blur();
  }});
  notesRow.appendChild(nInput);
  card.appendChild(notesRow);

  container.appendChild(card);
}}

document.getElementById("prevBtn").addEventListener("click", () => {{
  currentIdx = Math.max(0, currentIdx - 1);
  render();
}});
document.getElementById("nextBtn").addEventListener("click", () => {{
  const list = visibleItems();
  currentIdx = Math.min(Math.max(0, list.length - 1), currentIdx + 1);
  render();
}});
document.getElementById("filterUnvotedBtn").addEventListener("click", (ev) => {{
  unvotedOnly = !unvotedOnly;
  currentIdx = 0;
  ev.target.textContent = unvotedOnly ? "Filter: Unvoted Only" : "Filter: All";
  render();
}});
document.getElementById("reviewerInput").addEventListener("input", persistSaved);

document.getElementById("exportBtn").addEventListener("click", () => {{
  const completed = AB_DATA.items
    .map((it) => votesByKey[itemKey(it)])
    .filter((entry) => isVoted(entry));
  if (completed.length === 0) {{
    alert("Vote on at least one card (A, B, T, or X) before exporting.");
    return;
  }}
  const payload = {{
    schema_version: AB_DATA.schema_version,
    comparison_id: AB_DATA.comparison_id,
    task: AB_DATA.task,
    reviewer: document.getElementById("reviewerInput").value.trim() || "human",
    exported_at: new Date().toISOString(),
    votes: completed,
  }};
  const blob = new Blob([JSON.stringify(payload, null, 2) + "\\n"], {{ type: "application/json" }});
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = "ab_votes_" + AB_DATA.comparison_id + ".json";
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}});

document.addEventListener("keydown", (ev) => {{
  const tag = (ev.target && ev.target.tagName) ? ev.target.tagName.toLowerCase() : "";
  if (tag === "input" || tag === "textarea") return;
  const list = visibleItems();
  if (!list.length) return;
  const item = list[currentIdx];
  const entry = ensureEntry(item);
  const key = ev.key.toLowerCase();
  if (key === "a") {{
    entry.choice = "A";
    persistSaved();
    render();
  }} else if (key === "b") {{
    entry.choice = "B";
    persistSaved();
    render();
  }} else if (key === "t") {{
    entry.choice = "T";
    persistSaved();
    render();
  }} else if (key === "x") {{
    entry.choice = "X";
    persistSaved();
    render();
  }} else if (key === "n" || ev.key === "ArrowRight") {{
    currentIdx = Math.min(list.length - 1, currentIdx + 1);
    render();
  }} else if (key === "p" || ev.key === "ArrowLeft") {{
    currentIdx = Math.max(0, currentIdx - 1);
    render();
  }}
}});

loadSaved();
render();
</script>
</body>
</html>
"""


def generate_blind_ab_review(
    first_run_ref: str | Path,
    second_run_ref: str | Path | None = None,
    *,
    cards_dir: Path = DEFAULT_CARDS_DIR,
    eval_dir: Path = DEFAULT_EVAL_DIR,
    baselines_dir: Path = DEFAULT_BASELINES_DIR,
    task: str | None = None,
    lanes: Sequence[str] | None = None,
    seed: int = DEFAULT_AB_SEED,
    diff_only: bool = False,
    output_path: Path | None = None,
    key_output_path: Path | None = None,
    comparison_id: str | None = None,
    overwrite: bool = False,
    timestamp: str | None = None,
) -> BlindABSheetResult:
    """Generate a self-contained static Blind A/B HTML review page + separate blinding key."""
    left_run, right_run = _resolve_two_runs_for_ab(
        first_run_ref,
        second_run_ref,
        eval_dir=eval_dir,
        baselines_dir=baselines_dir,
        task=task,
    )
    lm = left_run.manifest
    rm = right_run.manifest

    common_lanes = [lane for lane in lm.lanes if lane in set(rm.lanes)]
    if lanes is not None:
        requested = [x.strip() for x in lanes if x.strip()]
        if not requested:
            raise EvalValidationError(
                ["--lane filter must contain non-empty lane names"]
            )
        missing = [x for x in requested if x not in common_lanes]
        if missing:
            raise EvalValidationError(
                [
                    (
                        f"Requested lane(s) {missing} not present in both runs "
                        f"(common lanes: {common_lanes})"
                    )
                ]
            )
        target_lanes = tuple(requested)
    else:
        if not common_lanes:
            raise EvalValidationError(
                [
                    (
                        f"No overlapping lanes between {lm.run_id!r} ({list(lm.lanes)}) "
                        f"and {rm.run_id!r} ({list(rm.lanes)})"
                    )
                ]
            )
        target_lanes = tuple(common_lanes)

    cards: dict[str, Card] = load_cards(cards_dir)
    right_by_key = {rec.canonical_key: rec for rec in right_run.records}

    created_at = timestamp or _default_timestamp()
    cmp_id = _validate_artifact_id(
        comparison_id
        or _generate_opaque_comparison_id(
            left_run_id=lm.run_id,
            right_run_id=rm.run_id,
            seed=seed,
            timestamp=created_at,
        ),
        label="comparison_id",
    )

    cmp_dir = Path(eval_dir) / "comparisons" / cmp_id
    html_dest = (
        Path(output_path) if output_path is not None else cmp_dir / "blind_ab.html"
    )
    key_dest = (
        Path(key_output_path)
        if key_output_path is not None
        else cmp_dir / "blinding_key.json"
    )
    if not overwrite:
        for dest in (html_dest, key_dest):
            if dest.exists():
                raise ImmutableRunExistsError(
                    f"Blind A/B artifact already exists at {dest} "
                    "(pass --overwrite or choose a different --comparison-id)"
                )

    html_items: list[dict[str, Any]] = []
    key_entries: list[BlindingSlotEntry] = []
    skipped_both_empty = 0
    skipped_identical = 0

    for rec_left in left_run.records:
        ckey = rec_left.canonical_key
        rec_right = right_by_key.get(ckey)
        if rec_right is None:
            continue
        card = cards.get(ckey)
        if card is None:
            raise EvalValidationError(
                [
                    f"Card {ckey!r} referenced in eval runs was not found in Card Source ({cards_dir})"
                ]
            )
        morph_text, parts_text = _format_card_morphology_and_parts(card)
        article = card.morphology.get("article")
        display_word = (
            f"{article} {card.lemma}"
            if isinstance(article, str) and article.strip()
            else card.lemma
        )

        for lane_name in target_lanes:
            left_chk = rec_left.lane_checks.get(lane_name)
            right_chk = rec_right.lane_checks.get(lane_name)
            left_text = left_chk.output.strip() if left_chk is not None else ""
            right_text = right_chk.output.strip() if right_chk is not None else ""
            if not left_text and not right_text:
                skipped_both_empty += 1
                continue
            if diff_only and left_text == right_text:
                skipped_identical += 1
                continue

            slot_a, slot_b = _deterministic_slot_assignment(seed, ckey, lane_name)
            output_a = left_text if slot_a == "left" else right_text
            output_b = right_text if slot_b == "right" else left_text

            key_entries.append(
                BlindingSlotEntry(
                    canonical_key=ckey,
                    lane=lane_name,
                    stratum=rec_left.stratum,
                    slot_a=slot_a,
                    slot_b=slot_b,
                )
            )
            html_items.append(
                {
                    "canonical_key": ckey,
                    "stratum": rec_left.stratum,
                    "lane": lane_name,
                    "display_word": display_word,
                    "pos": card.pos,
                    "ipa": card.ipa or "",
                    "definition": card.definition,
                    "morphology": morph_text,
                    "parts": parts_text,
                    "example_de": card.example.de,
                    "example_en": card.example.en,
                    "story": card.story.text if card.story is not None else "",
                    "output_a": output_a,
                    "output_b": output_b,
                }
            )

    if not html_items:
        raise EvalValidationError(
            [
                (
                    "No comparable non-empty outputs found between the two runs "
                    f"(skipped_both_empty={skipped_both_empty}, skipped_identical={skipped_identical})"
                )
            ]
        )

    blinding_key = BlindingKey(
        schema_version=BLIND_AB_SCHEMA_VERSION,
        comparison_id=cmp_id,
        task=lm.task,
        created_at=created_at,
        seed=seed,
        left_run_id=lm.run_id,
        left_model=lm.generator_model,
        left_prompt_version=lm.prompt_version,
        left_run_dir=str(left_run.run_dir),
        right_run_id=rm.run_id,
        right_model=rm.generator_model,
        right_prompt_version=rm.prompt_version,
        right_run_dir=str(right_run.run_dir),
        lanes=target_lanes,
        items=tuple(key_entries),
    )
    rendered_html = _render_blind_ab_html(
        comparison_id=cmp_id,
        task=lm.task,
        items=html_items,
    )

    _atomic_write_json(key_dest, blinding_key.to_dict(), overwrite=overwrite)
    _atomic_write_text(html_dest, rendered_html)

    return BlindABSheetResult(
        comparison_id=cmp_id,
        task=lm.task,
        left_run_id=lm.run_id,
        right_run_id=rm.run_id,
        html_path=html_dest,
        key_path=key_dest,
        seed=seed,
        item_count=len(html_items),
        skipped_both_empty=skipped_both_empty,
        skipped_identical=skipped_identical,
        lanes=target_lanes,
    )


@dataclass(frozen=True)
class RevealedVote:
    """Single unblinded human A/B vote mapped back to left/right run IDs."""

    canonical_key: str
    lane: str
    stratum: str
    raw_choice: str  # "A" | "B" | "T" | "X"
    outcome: str  # "left" | "right" | "tie" | "both_bad"
    winner_run_id: str | None
    notes: str


@dataclass(frozen=True)
class VoteTally:
    """Aggregated Blind A/B vote counts and win rates for an overall, stratum, or lane slice."""

    total_votes: int
    left_wins: int
    right_wins: int
    ties: int
    both_bad: int
    decisive_votes: int
    left_win_rate: float | None
    right_win_rate: float | None
    tie_rate: float | None
    both_bad_rate: float | None
    left_decisive_win_rate: float | None
    right_decisive_win_rate: float | None


@dataclass(frozen=True)
class BlindABRevealReport:
    """Unblinded Blind A/B review results broken down overall, per stratum, and per lane."""

    comparison_id: str
    task: str
    left_run_id: str
    left_model: str
    left_prompt_version: str
    right_run_id: str
    right_model: str
    right_prompt_version: str
    reviewer: str
    exported_at: str
    expected_item_count: int
    overall: VoteTally
    by_stratum: dict[str, VoteTally]
    by_lane: dict[str, VoteTally]
    votes: tuple[RevealedVote, ...]
    noted_votes: tuple[RevealedVote, ...]
    key_path: Path
    votes_path: Path


def _tally_revealed_votes(votes: Sequence[RevealedVote]) -> VoteTally:
    total = len(votes)
    left_wins = sum(1 for v in votes if v.outcome == "left")
    right_wins = sum(1 for v in votes if v.outcome == "right")
    ties = sum(1 for v in votes if v.outcome == "tie")
    both_bad = sum(1 for v in votes if v.outcome == "both_bad")
    decisive = left_wins + right_wins
    return VoteTally(
        total_votes=total,
        left_wins=left_wins,
        right_wins=right_wins,
        ties=ties,
        both_bad=both_bad,
        decisive_votes=decisive,
        left_win_rate=round(left_wins / total, 6) if total > 0 else None,
        right_win_rate=round(right_wins / total, 6) if total > 0 else None,
        tie_rate=round(ties / total, 6) if total > 0 else None,
        both_bad_rate=round(both_bad / total, 6) if total > 0 else None,
        left_decisive_win_rate=round(left_wins / decisive, 6) if decisive > 0 else None,
        right_decisive_win_rate=round(right_wins / decisive, 6)
        if decisive > 0
        else None,
    )


def load_blinding_key(path: Path) -> BlindingKey:
    """Load and validate a persisted `blinding_key.json` file."""
    target = Path(path)
    if not target.is_file():
        raise EvalValidationError([f"Blinding key file not found: {target}"])
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise EvalValidationError(
            [f"Invalid JSON in blinding key {target}: {exc}"]
        ) from None
    if not isinstance(raw, Mapping):
        raise EvalValidationError([f"Blinding key {target} must be a JSON object"])
    return BlindingKey.from_dict(raw)


def reveal_blind_ab_votes(
    votes_path: Path,
    *,
    key_path: Path | None = None,
    eval_dir: Path = DEFAULT_EVAL_DIR,
) -> BlindABRevealReport:
    """Unblind downloaded Blind A/B vote JSON against the saved blinding key."""
    v_path = Path(votes_path)
    if not v_path.is_file():
        raise EvalValidationError([f"Votes JSON file not found: {v_path}"])
    try:
        raw_votes = json.loads(v_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise EvalValidationError(
            [f"Invalid JSON in votes file {v_path}: {exc}"]
        ) from None
    if not isinstance(raw_votes, Mapping):
        raise EvalValidationError([f"Votes file {v_path} must contain a JSON object"])

    cmp_id = str(raw_votes.get("comparison_id") or "").strip()
    if not cmp_id:
        raise EvalValidationError([f"Votes file {v_path} is missing 'comparison_id'"])

    resolved_key_path = (
        Path(key_path)
        if key_path is not None
        else Path(eval_dir) / "comparisons" / cmp_id / "blinding_key.json"
    )
    blinding_key = load_blinding_key(resolved_key_path)
    if blinding_key.comparison_id != cmp_id:
        raise EvalValidationError(
            [
                (
                    f"Comparison ID mismatch: votes file has {cmp_id!r}, "
                    f"but blinding key {resolved_key_path} has {blinding_key.comparison_id!r}"
                )
            ]
        )

    votes_list = raw_votes.get("votes")
    if not isinstance(votes_list, list) or not votes_list:
        raise EvalValidationError(
            [f"Votes file {v_path} must contain a non-empty 'votes' list"]
        )

    slot_lookup: dict[tuple[str, str], BlindingSlotEntry] = {
        (entry.canonical_key, entry.lane): entry for entry in blinding_key.items
    }

    errors: list[str] = []
    seen_pairs: set[tuple[str, str]] = set()
    revealed: list[RevealedVote] = []

    for idx, item in enumerate(votes_list):
        if not isinstance(item, Mapping):
            errors.append(f"votes[{idx}]: must be a JSON object")
            continue
        ckey = str(item.get("canonical_key") or "").strip()
        lane = str(item.get("lane") or "").strip()
        raw_choice = str(item.get("choice") or "").strip().upper()
        notes = str(item.get("notes") or "").strip()

        pair = (ckey, lane)
        if pair in seen_pairs:
            errors.append(f"votes[{idx}]: duplicate vote for ({ckey!r}, {lane!r})")
            continue
        seen_pairs.add(pair)

        slot = slot_lookup.get(pair)
        if slot is None:
            errors.append(
                f"votes[{idx}]: ({ckey!r}, {lane!r}) was not found in blinding key {cmp_id!r}"
            )
            continue

        if raw_choice not in VALID_AB_CHOICES:
            errors.append(
                f"votes[{idx}] ({ckey}, {lane}): invalid choice {raw_choice!r}; "
                f"expected one of {sorted(VALID_AB_CHOICES)}"
            )
            continue

        if raw_choice == "A":
            outcome = slot.slot_a
        elif raw_choice == "B":
            outcome = slot.slot_b
        elif raw_choice == "T":
            outcome = "tie"
        else:
            outcome = "both_bad"

        if outcome == "left":
            winner_run_id: str | None = blinding_key.left_run_id
        elif outcome == "right":
            winner_run_id = blinding_key.right_run_id
        else:
            winner_run_id = None

        revealed.append(
            RevealedVote(
                canonical_key=ckey,
                lane=lane,
                stratum=slot.stratum,
                raw_choice=raw_choice,
                outcome=outcome,
                winner_run_id=winner_run_id,
                notes=notes,
            )
        )

    if errors:
        raise EvalValidationError(errors)

    by_stratum_buckets: dict[str, list[RevealedVote]] = {}
    by_lane_buckets: dict[str, list[RevealedVote]] = {}
    for rv in revealed:
        by_stratum_buckets.setdefault(rv.stratum, []).append(rv)
        by_lane_buckets.setdefault(rv.lane, []).append(rv)

    return BlindABRevealReport(
        comparison_id=blinding_key.comparison_id,
        task=blinding_key.task,
        left_run_id=blinding_key.left_run_id,
        left_model=blinding_key.left_model,
        left_prompt_version=blinding_key.left_prompt_version,
        right_run_id=blinding_key.right_run_id,
        right_model=blinding_key.right_model,
        right_prompt_version=blinding_key.right_prompt_version,
        reviewer=str(raw_votes.get("reviewer") or "human").strip() or "human",
        exported_at=str(raw_votes.get("exported_at") or ""),
        expected_item_count=len(blinding_key.items),
        overall=_tally_revealed_votes(revealed),
        by_stratum={
            k: _tally_revealed_votes(v) for k, v in sorted(by_stratum_buckets.items())
        },
        by_lane={
            k: _tally_revealed_votes(v) for k, v in sorted(by_lane_buckets.items())
        },
        votes=tuple(revealed),
        noted_votes=tuple(v for v in revealed if v.notes),
        key_path=resolved_key_path,
        votes_path=v_path,
    )


# ---------------------------------------------------------------------------
# Rich Console Renderers
# ---------------------------------------------------------------------------


def _fmt_metric_val(value: float | None, unit: str) -> str:
    if value is None:
        return "n/a"
    if unit == "pct":
        return f"{value * 100:.1f}%"
    if unit == "seconds":
        return f"{value:.2f}s"
    if unit == "hours":
        return f"{value * 3600:.1f}s" if value < 0.01 else f"{value:.2f}h"
    if unit == "score":
        return f"{value:.2f}/5"
    if unit == "count":
        return str(round(value))
    return f"{value:.3f}"


def _fmt_metric_delta(item: MetricDelta) -> str:
    if item.delta is None:
        return "n/a"
    d = item.delta
    if abs(d) <= _DELTA_EPSILON:
        return "[dim]0[/dim]"
    sign = "+" if d > 0 else ""
    if item.unit == "pct":
        raw = f"{sign}{d * 100:.1f} pp"
    elif item.unit == "seconds":
        raw = f"{sign}{d:.2f}s"
    elif item.unit == "hours":
        raw = f"{sign}{d:.2f}h"
    elif item.unit == "score":
        raw = f"{sign}{d:.2f}"
    elif item.unit == "count":
        raw = f"{sign}{round(d)}"
    else:
        raw = f"{sign}{d:.3f}"
    if item.improved is True:
        return f"[green]{raw}[/green]"
    if item.improved is False:
        return f"[red]{raw}[/red]"
    return raw


def _fmt_pct_opt(val: float | None) -> str:
    return "n/a" if val is None else f"{val * 100:.1f}%"


def render_compare_report(
    console: Any,
    report: ComparisonReport,
    *,
    show_slices: bool = False,
) -> None:
    """Render a Rich Layer 1 + Layer 2 metric diff table for `anki-german eval compare`."""
    from rich.table import Table

    left = report.left
    right = report.right
    console.print(f"[bold]Eval Comparison — {report.task}[/bold]")
    console.print(
        f"  {left.label} ({left.source_kind}): [cyan]{left.run_id}[/cyan] | "
        f"model={left.generator_model} | temp={left.temperature} | "
        f"prompt={left.prompt_version} ({left.prompt_sha256[:10]})"
    )
    console.print(
        f"  {right.label} ({right.source_kind}): [cyan]{right.run_id}[/cyan] | "
        f"model={right.generator_model} | temp={right.temperature} | "
        f"prompt={right.prompt_version} ({right.prompt_sha256[:10]})"
    )
    for warn in report.warnings:
        console.print(f"  [yellow]Warning:[/yellow] {warn}")

    def _render_delta_table(title: str, deltas: Sequence[MetricDelta]) -> None:
        table = Table(title=title)
        table.add_column("Metric")
        table.add_column(f"{left.label}: {left.run_id}", justify="right")
        table.add_column(f"{right.label}: {right.run_id}", justify="right")
        table.add_column("Delta", justify="right")
        for item in deltas:
            table.add_row(
                item.label,
                _fmt_metric_val(item.left_value, item.unit),
                _fmt_metric_val(item.right_value, item.unit),
                _fmt_metric_delta(item),
            )
        console.print(table)

    _render_delta_table("Layer 1 Metric Diff (Overall)", report.layer1_overall)
    if report.layer2_overall:
        left_j_badge = (
            "CALIBRATED"
            if left.judge_calibrated is True
            else ("UNCALIBRATED" if left.judge_id else "none")
        )
        right_j_badge = (
            "CALIBRATED"
            if right.judge_calibrated is True
            else ("UNCALIBRATED" if right.judge_id else "none")
        )
        _render_delta_table(
            f"Layer 2 Judge Metric Diff (Overall · {left_j_badge} vs {right_j_badge})",
            report.layer2_overall,
        )

    if show_slices:
        for lane_k, deltas in report.layer1_by_lane.items():
            _render_delta_table(f"Layer 1 Diff — lane:{lane_k}", deltas)
        for s_k, deltas in report.layer1_by_stratum.items():
            _render_delta_table(f"Layer 1 Diff — stratum:{s_k}", deltas)
        for lane_k, deltas in report.layer2_by_lane.items():
            _render_delta_table(f"Layer 2 Diff — lane:{lane_k}", deltas)
        for s_k, deltas in report.layer2_by_stratum.items():
            _render_delta_table(f"Layer 2 Diff — stratum:{s_k}", deltas)


def render_blind_ab_reveal(console: Any, report: BlindABRevealReport) -> None:
    """Render an unblinded Blind A/B vote breakdown table and reviewer notes."""
    from rich.table import Table

    console.print(
        f"[bold]Blind A/B Reveal — {report.task}[/bold] "
        f"(comparison={report.comparison_id}, reviewer={report.reviewer})"
    )
    console.print(
        f"  Left:  [cyan]{report.left_run_id}[/cyan] "
        f"(model={report.left_model}, prompt={report.left_prompt_version})"
    )
    console.print(
        f"  Right: [cyan]{report.right_run_id}[/cyan] "
        f"(model={report.right_model}, prompt={report.right_prompt_version})"
    )
    console.print(
        f"  Voted: {report.overall.total_votes} / {report.expected_item_count} cards"
    )

    table = Table(title="Unblinded Win Rates")
    table.add_column("Slice")
    table.add_column("Votes", justify="right")
    table.add_column(f"{report.left_run_id} Wins", justify="right")
    table.add_column(f"{report.right_run_id} Wins", justify="right")
    table.add_column("Ties", justify="right")
    table.add_column("Both Bad", justify="right")
    table.add_column(f"{report.right_run_id} Decisive %", justify="right")

    def _add_tally(label: str, tally: VoteTally) -> None:
        table.add_row(
            label,
            str(tally.total_votes),
            f"{tally.left_wins} ({_fmt_pct_opt(tally.left_win_rate)})",
            f"{tally.right_wins} ({_fmt_pct_opt(tally.right_win_rate)})",
            f"{tally.ties} ({_fmt_pct_opt(tally.tie_rate)})",
            f"{tally.both_bad} ({_fmt_pct_opt(tally.both_bad_rate)})",
            _fmt_pct_opt(tally.right_decisive_win_rate),
        )

    _add_tally("overall", report.overall)
    for lane_k, tally in report.by_lane.items():
        _add_tally(f"lane:{lane_k}", tally)
    for s_k, tally in report.by_stratum.items():
        _add_tally(f"stratum:{s_k}", tally)
    console.print(table)

    if report.noted_votes:
        notes_table = Table(title=f"Reviewer Notes ({len(report.noted_votes)})")
        notes_table.add_column("Card")
        notes_table.add_column("Stratum")
        notes_table.add_column("Lane")
        notes_table.add_column("Winner")
        notes_table.add_column("Note")
        for rv in report.noted_votes:
            winner_txt = (
                rv.winner_run_id if rv.winner_run_id is not None else rv.outcome
            )
            notes_table.add_row(
                rv.canonical_key,
                rv.stratum,
                rv.lane,
                winner_txt,
                rv.notes,
            )
        console.print(notes_table)


def render_promote_result(console: Any, result: PromoteResult) -> None:
    """Render a concise Rich summary for a completed `anki-german eval promote`."""
    b = result.baseline
    prev_txt = (
        f" (replaced {result.previous_run_id})"
        if result.previous_run_id is not None
        else " (initial committed baseline)"
    )
    console.print(
        f"[green]Promoted champion baseline:[/green] {result.baseline_path}{prev_txt}"
    )
    console.print(
        f"  Task: {b.task} | Run: {b.run_id} | Model: {b.generator_model} | "
        f"Temp: {b.temperature} | Prompt: {b.prompt_version} ({b.prompt_sha256[:12]}) | "
        f"Golden Set: {b.golden_set_sha256[:12]}"
    )
    console.print(
        f"  Layer 1: Hard QA={_fmt_pct_opt(b.hard_qa_pass_rate)} | "
        f"Must-Skip FP={_fmt_pct_opt(b.must_skip_fp_rate)} | "
        f"Must-Gen Recall={_fmt_pct_opt(b.must_generate_recall)} | "
        f"Redundancy={_fmt_pct_opt(b.redundancy_rate)}"
    )
    if b.layer2 is not None:
        l2 = b.layer2
        comp_s = (
            f"{l2.mean_composite:.2f}/5" if l2.mean_composite is not None else "n/a"
        )
        console.print(
            f"  Layer 2 ([green]Calibration Gate PASSED[/green]): "
            f"models={', '.join(l2.judge_models)} | Composite={comp_s} | "
            f"Keep={_fmt_pct_opt(l2.keep_rate)} | Tie-Breaks={l2.tie_break_count}"
        )
    else:
        console.print("  Layer 2: [dim]not included (Layer 1 metrics only)[/dim]")
