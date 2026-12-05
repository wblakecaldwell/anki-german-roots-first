"""Layer 2 Cross-Model Judge, Judge Panel, static HTML rating sheet, and Calibration Gate (ADR-0003)."""

from __future__ import annotations

import hashlib
import html
import json
import math
import os
import random
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from anki_german.enrich import LLMRunner, count_sentences
from anki_german.eval_engine import (
    DEFAULT_EVAL_DIR,
    EvalError,
    EvalValidationError,
    ImmutableRunExistsError,
    LLMChatRunner,
    compute_prompt_sha256,
    load_eval_run,
)
from anki_german.store import DEFAULT_CARDS_DIR, Card, load_cards

EVAL_JUDGE_SCHEMA_VERSION = 1
HUMAN_RATINGS_SCHEMA_VERSION = 1
CALIBRATION_SCHEMA_VERSION = 1

CALIBRATION_MIN_AGREEMENT = 0.80
CALIBRATION_MIN_KAPPA = 0.60
CALIBRATION_MIN_SPEARMAN = 0.70
RECOMMENDED_MIN_CALIBRATION_ITEMS = 30

VALID_VERDICTS: frozenset[str] = frozenset({"keep", "drop"})
PANEL_DIMENSION_DISAGREEMENT_DELTA = 2
PANEL_COMPOSITE_DISAGREEMENT_DELTA = 1.5


class SelfJudgeBlockedError(EvalError):
    """Raised when a judge model matches the generator model without explicit opt-in."""


class UncalibratedJudgeError(EvalError):
    """Raised when an uncalibrated or failed-calibration judge is used for an automated gate."""


def _opt_int(val: Any) -> int | None:
    return None if val is None else int(val)


def _opt_float(val: Any) -> float | None:
    return None if val is None else float(val)


def _composite_score(accuracy: float, memorability: float, added_value: float) -> float:
    return round((float(accuracy) + float(memorability) + float(added_value)) / 3.0, 4)


def _tally_binary_verdicts(
    judge_verdicts: Sequence[str],
    human_verdicts: Sequence[str],
    *,
    context_labels: Sequence[str] | None = None,
) -> tuple[int, int, int, int]:
    """Validate and tally binary Keep/Drop confusion matrix counts `(tp, tn, fp, fn)`."""
    if len(judge_verdicts) != len(human_verdicts):
        raise EvalValidationError(
            [
                (
                    f"Verdict sequences must have equal length "
                    f"({len(judge_verdicts)} != {len(human_verdicts)})"
                )
            ]
        )
    tp = tn = fp = fn = 0
    for idx, (j_raw, h_raw) in enumerate(
        zip(judge_verdicts, human_verdicts, strict=True)
    ):
        j = j_raw.strip().lower()
        h = h_raw.strip().lower()
        if j not in VALID_VERDICTS or h not in VALID_VERDICTS:
            ctx = (
                f" for {context_labels[idx]}"
                if context_labels is not None and idx < len(context_labels)
                else ""
            )
            raise EvalValidationError(
                [f"Invalid verdict{ctx}: judge={j_raw!r}, human={h_raw!r}"]
            )
        if j == "keep" and h == "keep":
            tp += 1
        elif j == "drop" and h == "drop":
            tn += 1
        elif j == "keep" and h == "drop":
            fp += 1
        else:
            fn += 1
    return tp, tn, fp, fn


def _average_ranks(values: Sequence[float]) -> list[float]:
    """Compute 1-based fractional average ranks (midranks) with exact tie handling."""
    n = len(values)
    indexed = sorted(enumerate(values), key=lambda pair: pair[1])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i + 1
        while j < n and indexed[j][1] == indexed[i][1]:
            j += 1
        avg_rank = (i + 1 + j) / 2.0
        for k in range(i, j):
            ranks[indexed[k][0]] = avg_rank
        i = j
    return ranks


def compute_spearman_rho(
    xs: Sequence[float],
    ys: Sequence[float],
) -> float | None:
    """Compute tie-aware Spearman rank correlation using pure Python stdlib.

    Returns ``None`` when ``len(xs) < 2`` or when either series has zero variance.
    """
    if len(xs) != len(ys):
        raise EvalValidationError(
            [f"Spearman inputs must have equal length ({len(xs)} != {len(ys)})"]
        )
    n = len(xs)
    if n < 2:
        return None

    rx = _average_ranks([float(v) for v in xs])
    ry = _average_ranks([float(v) for v in ys])
    mean_x = sum(rx) / n
    mean_y = sum(ry) / n
    dx = [a - mean_x for a in rx]
    dy = [b - mean_y for b in ry]
    sum_x2 = sum(a * a for a in dx)
    sum_y2 = sum(b * b for b in dy)
    denom = math.sqrt(sum_x2 * sum_y2)
    if denom == 0.0:
        return None

    rho = sum(a * b for a, b in zip(dx, dy, strict=True)) / denom
    rho = max(-1.0, min(1.0, rho))
    return round(rho, 6)


def compute_cohens_kappa(
    judge_verdicts: Sequence[str],
    human_verdicts: Sequence[str],
) -> float | None:
    """Compute binary Cohen's kappa for Keep/Drop verdicts using pure Python stdlib.

    Returns ``None`` when inputs are empty or chance agreement ``p_e == 1.0``
    (zero class variance across both raters).
    """
    if len(judge_verdicts) != len(human_verdicts):
        raise EvalValidationError(
            [
                (
                    f"Cohen's kappa inputs must have equal length "
                    f"({len(judge_verdicts)} != {len(human_verdicts)})"
                )
            ]
        )
    n = len(judge_verdicts)
    if n == 0:
        return None

    tp, tn, fp, fn = _tally_binary_verdicts(judge_verdicts, human_verdicts)

    p_o = (tp + tn) / n
    p_j_keep = (tp + fp) / n
    p_j_drop = (tn + fn) / n
    p_h_keep = (tp + fn) / n
    p_h_drop = (tn + fp) / n
    p_e = (p_j_keep * p_h_keep) + (p_j_drop * p_h_drop)
    if abs(1.0 - p_e) < 1e-12:
        return None

    kappa = (p_o - p_e) / (1.0 - p_e)
    kappa = max(-1.0, min(1.0, kappa))
    return round(kappa, 6)


@dataclass(frozen=True)
class CalibrationPair:
    """One paired (Cross-Model Judge, Human) rating on the same (card, lane) output."""

    canonical_key: str
    lane: str
    judge_accuracy: int
    judge_memorability: int
    judge_added_value: int
    judge_verdict: str
    human_accuracy: int
    human_memorability: int
    human_added_value: int
    human_verdict: str

    @property
    def judge_composite(self) -> float:
        return _composite_score(
            self.judge_accuracy, self.judge_memorability, self.judge_added_value
        )

    @property
    def human_composite(self) -> float:
        return _composite_score(
            self.human_accuracy, self.human_memorability, self.human_added_value
        )


@dataclass(frozen=True)
class CalibrationMetrics:
    """Agreement and rank-correlation metrics evaluated against the Calibration Gate."""

    sample_size: int
    tp: int
    tn: int
    fp: int
    fn: int
    percent_agreement: float
    cohens_kappa: float | None
    spearman_rho: float | None
    spearman_accuracy: float | None
    spearman_memorability: float | None
    spearman_added_value: float | None
    verdict_gate_passed: bool
    rank_gate_passed: bool
    passed: bool
    failure_reasons: tuple[str, ...]
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "sample_size": self.sample_size,
            "confusion_matrix": {
                "tp": self.tp,
                "tn": self.tn,
                "fp": self.fp,
                "fn": self.fn,
            },
            "percent_agreement": self.percent_agreement,
            "cohens_kappa": self.cohens_kappa,
            "spearman_rho": self.spearman_rho,
            "spearman_by_dimension": {
                "accuracy": self.spearman_accuracy,
                "memorability": self.spearman_memorability,
                "added_value": self.spearman_added_value,
            },
            "verdict_gate_passed": self.verdict_gate_passed,
            "rank_gate_passed": self.rank_gate_passed,
            "passed": self.passed,
            "failure_reasons": list(self.failure_reasons),
            "warnings": list(self.warnings),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> CalibrationMetrics:
        cm = data.get("confusion_matrix") or {}
        dim = data.get("spearman_by_dimension") or {}

        return cls(
            sample_size=int(data["sample_size"]),
            tp=int(cm.get("tp", 0)),
            tn=int(cm.get("tn", 0)),
            fp=int(cm.get("fp", 0)),
            fn=int(cm.get("fn", 0)),
            percent_agreement=float(data["percent_agreement"]),
            cohens_kappa=_opt_float(data.get("cohens_kappa")),
            spearman_rho=_opt_float(data.get("spearman_rho")),
            spearman_accuracy=_opt_float(dim.get("accuracy")),
            spearman_memorability=_opt_float(dim.get("memorability")),
            spearman_added_value=_opt_float(dim.get("added_value")),
            verdict_gate_passed=bool(data["verdict_gate_passed"]),
            rank_gate_passed=bool(data["rank_gate_passed"]),
            passed=bool(data["passed"]),
            failure_reasons=tuple(str(x) for x in data.get("failure_reasons", ())),
            warnings=tuple(str(x) for x in data.get("warnings", ())),
        )


def compute_calibration_metrics(
    pairs: Sequence[CalibrationPair],
    *,
    min_agreement: float = CALIBRATION_MIN_AGREEMENT,
    min_kappa: float = CALIBRATION_MIN_KAPPA,
    min_spearman: float = CALIBRATION_MIN_SPEARMAN,
) -> CalibrationMetrics:
    """Compute binary Keep/Drop agreement, Cohen's kappa, Spearman rho, and Calibration Gate pass/fail."""
    if not pairs:
        raise EvalValidationError(
            [
                "Cannot compute Calibration Gate metrics with 0 overlapping judged/rated items"
            ]
        )

    j_verdicts = [p.judge_verdict for p in pairs]
    h_verdicts = [p.human_verdict for p in pairs]
    labels = [f"({p.canonical_key}, {p.lane})" for p in pairs]
    tp, tn, fp, fn = _tally_binary_verdicts(
        j_verdicts, h_verdicts, context_labels=labels
    )

    n = len(pairs)
    agreement = round((tp + tn) / n, 6)
    kappa = compute_cohens_kappa(j_verdicts, h_verdicts)

    spearman = compute_spearman_rho(
        [p.judge_composite for p in pairs],
        [p.human_composite for p in pairs],
    )
    sp_acc = compute_spearman_rho(
        [p.judge_accuracy for p in pairs],
        [p.human_accuracy for p in pairs],
    )
    sp_mem = compute_spearman_rho(
        [p.judge_memorability for p in pairs],
        [p.human_memorability for p in pairs],
    )
    sp_val = compute_spearman_rho(
        [p.judge_added_value for p in pairs],
        [p.human_added_value for p in pairs],
    )

    verdict_gate_passed = (agreement >= min_agreement) or (
        kappa is not None and kappa >= min_kappa
    )
    rank_gate_passed = spearman is not None and spearman >= min_spearman
    passed = verdict_gate_passed and rank_gate_passed

    failure_reasons: list[str] = []
    if not verdict_gate_passed:
        kappa_str = "undefined" if kappa is None else f"{kappa:.3f}"
        failure_reasons.append(
            f"Keep/Drop agreement {agreement * 100:.1f}% < {min_agreement * 100:.0f}% "
            f"and Cohen's kappa {kappa_str} < {min_kappa:.2f}"
        )
    if not rank_gate_passed:
        if spearman is None:
            failure_reasons.append(
                f"Spearman correlation is undefined (need >= 2 items with non-constant scores; gate >= {min_spearman:.2f})"
            )
        else:
            failure_reasons.append(
                f"Spearman correlation {spearman:.3f} < {min_spearman:.2f}"
            )

    warnings: list[str] = []
    if kappa is None:
        warnings.append(
            "Cohen's kappa is undefined because all paired verdicts fell into a single class."
        )
    if n < RECOMMENDED_MIN_CALIBRATION_ITEMS:
        warnings.append(
            f"Sample size is {n} (< {RECOMMENDED_MIN_CALIBRATION_ITEMS} recommended human ratings)."
        )

    return CalibrationMetrics(
        sample_size=n,
        tp=tp,
        tn=tn,
        fp=fp,
        fn=fn,
        percent_agreement=agreement,
        cohens_kappa=kappa,
        spearman_rho=spearman,
        spearman_accuracy=sp_acc,
        spearman_memorability=sp_mem,
        spearman_added_value=sp_val,
        verdict_gate_passed=verdict_gate_passed,
        rank_gate_passed=rank_gate_passed,
        passed=passed,
        failure_reasons=tuple(failure_reasons),
        warnings=tuple(warnings),
    )


# ---------------------------------------------------------------------------
# Cross-Model Judge & Judge Panel
# ---------------------------------------------------------------------------

DEFAULT_JUDGE_PROMPT_VERSIONS: dict[str, str] = {
    "memory_hooks": "memory_hooks_judge_v1",
}
DEFAULT_LANE_AWARE_JUDGE_PROMPT_VERSIONS: dict[str, str] = {
    "memory_hooks": "memory_hooks_judge_v2_lanes",
}
MEMORY_HOOK_JUDGE_LANES: tuple[str, ...] = ("grounded", "vivid", "gender")
_MEMORY_HOOK_JUDGE_LANE_SET: frozenset[str] = frozenset(MEMORY_HOOK_JUDGE_LANES)
_SAFE_ARTIFACT_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_JUDGE_USER_TEMPLATE_VERSION = "blind_card_context_v1"

_MEMORY_HOOK_LANE_SYSTEM_GUIDANCE: dict[str, str] = {
    "grounded": (
        "LANE-SPECIFIC RUBRIC — GROUNDED HOOK (lane: grounded):\n"
        "- Goal: A practical, realistic everyday Memory Hook built from a sound-alike, "
        "conceptual bridge, contrast, or compound bridge that helps recall a non-obvious German word.\n"
        "- Reward: Clear, concise, accurate associations that genuinely lift recall beyond the "
        "card's definition, parts, and existing story.\n"
        "- Penalize: Repeating the definition, parts, or story verbatim; formulaic filler; "
        "unnecessary hooks on obvious cognates or transparent compounds; or any fabricated "
        "etymology or false historical word-origin claims.\n"
        "- Safety: Must remain Classroom-Safe (PG)."
    ),
    "vivid": (
        "LANE-SPECIFIC RUBRIC — VIVID SCENE (lane: vivid):\n"
        "- Goal: An opt-in high-imagery Memory Hook using a concrete, interactive, bizarre "
        "mental scene that maximizes recall and stays distinct from a Grounded Hook.\n"
        "- Reward: Specific, sensory, absurd, or surreal interactive imagery that locks the "
        "German word's sound or form onto its true meaning.\n"
        "- Do NOT penalize: Quirkiness, weirdness, or imaginative/absurd imagery simply for "
        "being unconventional, as long as it is Classroom-Safe (PG) and accurately links "
        "sound/form to the word's true meaning.\n"
        "- Penalize: Generic or flat phrasing indistinguishable from a plain definition/story, "
        "wrong German meaning or fabricated etymology, non-Classroom-Safe (PG) content, or "
        "unnecessary scenes on obvious cognates/transparent compounds."
    ),
    "gender": (
        "LANE-SPECIFIC RUBRIC — GENDER ANCHOR (lane: gender):\n"
        "- Goal: A concise Memory Hook exclusively for singular German nouns with unpredictable "
        "grammatical gender or multi-gender homographs, anchoring the noun's exact definite "
        "article (der, die, or das).\n"
        "- Evaluate strictly on how accurately and memorably the hook locks in the noun's exact "
        "definite article (der, die, or das).\n"
        "- Do NOT penalize: An obvious English cognate (such as das Ende or die Butter) for "
        "omitting a meaning cue — anchoring its unpredictable article (der/die/das) IS the "
        "added value.\n"
        "- Penalize: Missing, ambiguous, or incorrect definite articles; conflicting gender "
        "cues (unless explicitly contrasting a multi-gender homograph partner); fabricated "
        "etymology; or applying a Gender Anchor to non-nouns or plural-only nouns.\n"
        "- Safety: Must remain Classroom-Safe (PG)."
    ),
}

_MEMORY_HOOK_LANE_USER_GOALS: dict[str, str] = {
    "grounded": (
        "Grounded Hook — practical everyday sound-alike, conceptual bridge, contrast, or "
        "compound bridge; penalize definition/story repetition or fabricated etymology."
    ),
    "vivid": (
        "Vivid Scene — concrete, interactive, bizarre mental scene distinct from a Grounded Hook; "
        "do not penalize absurdity if accurate and Classroom-Safe (PG)."
    ),
    "gender": (
        "Gender Anchor — anchor the noun's exact definite article (der/die/das); "
        "do not penalize English cognates for omitting a meaning cue."
    ),
}


def _canonical_hook_lane(task: str, lane: str | None) -> str | None:
    """Return normalized lane name when `(task, lane)` has lane-specific Memory Hook guidance."""
    if task.strip().lower() != "memory_hooks" or lane is None:
        return None
    norm = lane.strip().lower()
    return norm if norm in _MEMORY_HOOK_JUDGE_LANE_SET else None


def _default_timestamp() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _validate_artifact_id(raw_id: str, *, label: str) -> str:
    cleaned = raw_id.strip()
    if (
        not cleaned
        or ".." in cleaned
        or "/" in cleaned
        or "\\" in cleaned
        or not _SAFE_ARTIFACT_ID_RE.match(cleaned)
    ):
        raise EvalValidationError(
            [
                f"Invalid {label} {raw_id!r}: use only ASCII letters, digits, '.', '_', '-'"
            ]
        )
    return cleaned


def _atomic_write_json(
    path: Path, payload: Mapping[str, Any], *, overwrite: bool = False
) -> None:
    if path.exists() and not overwrite:
        raise ImmutableRunExistsError(
            f"Refusing to overwrite existing immutable eval artifact: {path}"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.tmp-{os.getpid()}-{time.time_ns()}"
    try:
        tmp_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        if not overwrite and path.exists():
            raise ImmutableRunExistsError(
                f"Refusing to overwrite existing immutable eval artifact: {path}"
            )
        tmp_path.replace(path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def resolve_eval_run_dir(
    run_ref: str | Path,
    *,
    eval_dir: Path = DEFAULT_EVAL_DIR,
    task: str | None = None,
) -> Path:
    """Resolve either a direct run folder path or a bare `run_id` under `eval_dir`."""
    direct = Path(run_ref)
    if direct.is_dir() and (direct / "manifest.json").is_file():
        return direct

    run_id = str(run_ref).strip()
    root = Path(eval_dir)
    if not run_id or not root.exists():
        raise EvalValidationError([f"Eval run not found: {run_ref}"])

    matches: list[Path] = []
    if task is not None:
        candidate = root / task / run_id
        if candidate.is_dir() and (candidate / "manifest.json").is_file():
            matches.append(candidate)
    else:
        for tdir in sorted(p for p in root.iterdir() if p.is_dir()):
            candidate = tdir / run_id
            if candidate.is_dir() and (candidate / "manifest.json").is_file():
                matches.append(candidate)

    if not matches:
        raise EvalValidationError([f"Eval run {run_ref!r} not found under {root}"])
    if len(matches) > 1:
        tasks_found = ", ".join(m.parent.name for m in matches)
        raise EvalValidationError(
            [
                (
                    f"Ambiguous run_id {run_id!r} found in multiple tasks ({tasks_found}); "
                    "pass --task or the full run directory path"
                )
            ]
        )
    return matches[0]


def default_judge_system_prompt(task: str, *, lane: str | None = None) -> str:
    """Return the default blind Cross-Model Judge system prompt for `task` and optional `lane`.

    When `lane` is omitted, or is not a canonical Memory Hook lane (`grounded`, `vivid`, `gender`)
    for `task == "memory_hooks"`, returns the exact v1 default prompt text.
    """
    body = (
        f"You are an impartial, strict Cross-Model Judge evaluating German-for-English-learners "
        f"flashcard content for task '{task}'. You are blind to who or what model generated the candidate.\n\n"
        "SCORE EACH CANDIDATE OUTPUT ON THREE 1-5 INTEGER DIMENSIONS:\n"
        "- accuracy (1-5): Linguistically accurate German/English facts, gender, morphology, and meaning; "
        "no misleading etymology or false claims.\n"
        "- memorability (1-5): Vivid, sticky, concrete mental image or hook that actually helps a learner recall the word.\n"
        "- added_value (1-5): Adds genuine learning value beyond the card's existing definition, parts, and story "
        "(1 = redundant filler or unnecessary on an obvious cognate/compound).\n\n"
        "BINARY VERDICT:\n"
        '- "keep": Worth showing on the learner flashcard.\n'
        '- "drop": Redundant, inaccurate, weak, or better left blank.\n\n'
        "RATIONALE:\n"
        "- Provide exactly 1 concise plain-text sentence justifying your scores and verdict.\n\n"
    )
    footer = (
        'Return ONLY a valid JSON object with exact keys: "accuracy", "memorability", '
        '"added_value", "verdict", "rationale".'
    )
    lane_key = _canonical_hook_lane(task, lane)
    if lane_key is None:
        return body + footer
    return f"{body}{_MEMORY_HOOK_LANE_SYSTEM_GUIDANCE[lane_key]}\n\n{footer}"


def compute_judge_prompt_sha256(
    system_prompt: str,
    *,
    task: str = "memory_hooks",
    lane: str | None = None,
) -> str:
    """Compute canonical SHA-256 of the judge prompt template (independent of specific run outputs).

    When `lane` is omitted or not a canonical Memory Hook lane for `task`, hashes only
    `(user_template_version, system_prompt)` for exact v1 backwards compatibility.
    When `lane` is a canonical Memory Hook lane, also binds the lane identifier and
    lane-specific user-prompt goal so edits to either system or user lane rubric text
    invalidate prior calibrations.
    """
    lane_key = _canonical_hook_lane(task, lane)
    payload: dict[str, Any] = {
        "user_template_version": _JUDGE_USER_TEMPLATE_VERSION,
        "system_prompt": system_prompt,
    }
    if lane_key is not None:
        payload["lane"] = lane_key
        payload["lane_user_goal"] = _MEMORY_HOOK_LANE_USER_GOALS[lane_key]
    blob = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def compute_lane_judge_prompt_sha256s(
    task: str,
    lanes: Sequence[str],
    *,
    custom_system_prompt: str | None = None,
) -> dict[str, str]:
    """Compute tamper-evident per-lane judge prompt SHA-256 digests for `lanes`."""
    per_lane: dict[str, str] = {}
    for raw_lane in lanes:
        lane_clean = str(raw_lane).strip()
        if not lane_clean:
            continue
        lane_key = _canonical_hook_lane(task, lane_clean)
        eff_lane = lane_key if lane_key is not None else lane_clean
        sys_prompt = (
            custom_system_prompt
            if custom_system_prompt is not None
            else default_judge_system_prompt(task, lane=eff_lane)
        )
        per_lane[eff_lane] = compute_judge_prompt_sha256(
            sys_prompt, task=task, lane=eff_lane
        )
    return per_lane


def _bundle_lane_prompt_sha256(per_lane: Mapping[str, str]) -> str:
    """Compute an order-independent bundle SHA-256 over a non-empty per-lane SHA-256 map."""
    if len(per_lane) == 1:
        return next(iter(per_lane.values()))
    payload = {
        "user_template_version": _JUDGE_USER_TEMPLATE_VERSION,
        "lane_prompt_sha256": {ln: per_lane[ln] for ln in sorted(per_lane)},
    }
    blob = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def compute_judge_prompt_sha256_for_lanes(
    task: str,
    lanes: Sequence[str] | None = None,
    *,
    custom_system_prompt: str | None = None,
) -> str:
    """Compute the canonical judge prompt SHA-256 for a single-lane or multi-lane judge run.

    - Legacy / non-lane-aware runs (no lanes, non-canonical lanes, or non-hook tasks)
      return the exact v1 `compute_judge_prompt_sha256(system_prompt)` digest.
    - Single canonical hook lane returns that lane's exact per-lane SHA-256.
    - Multi-lane runs containing at least one canonical hook lane return an
      order-independent bundle SHA-256 over every lane's prompt SHA-256.
    """
    norm_lanes = [str(ln).strip() for ln in (lanes or ()) if str(ln).strip()]
    has_canonical = any(_canonical_hook_lane(task, ln) is not None for ln in norm_lanes)
    if not norm_lanes or not has_canonical:
        sys_prompt = (
            custom_system_prompt
            if custom_system_prompt is not None
            else default_judge_system_prompt(task)
        )
        return compute_judge_prompt_sha256(sys_prompt)

    per_lane = compute_lane_judge_prompt_sha256s(
        task, norm_lanes, custom_system_prompt=custom_system_prompt
    )
    return _bundle_lane_prompt_sha256(per_lane)


def _format_card_morphology_and_parts(card: Card) -> tuple[str, str]:
    """Format Card Source morphology and compound parts as deterministic plain-text strings."""
    morph_str = ", ".join(
        f"{k}={v}"
        for k, v in sorted((card.morphology or {}).items())
        if isinstance(v, (str, bool, int)) and v != ""
    )
    parts_str = " + ".join(
        f"{p.text} ({p.gloss})" if p.gloss else p.text for p in card.parts
    )
    return morph_str, parts_str


def build_judge_user_prompt(
    card: Card,
    *,
    task: str,
    lane: str | None = None,
    candidate_output: str,
) -> str:
    """Render blind per-card judge prompt context strictly from Card Source + candidate output.

    Never includes generator model, run ID, generator prompt version, or temperature.
    """
    lines = [f"Task: {task}"]
    lane_clean = lane.strip() if isinstance(lane, str) and lane.strip() else None
    if lane_clean is not None:
        lines.append(f"Output lane: {lane_clean}")
        lane_key = _canonical_hook_lane(task, lane_clean)
        if lane_key is not None:
            lines.append(f"Lane goal: {_MEMORY_HOOK_LANE_USER_GOALS[lane_key]}")
    lines.extend(
        [
            f"Word: {card.display_word} (lemma: {card.lemma})",
            f"POS: {card.pos}",
        ]
    )
    if card.ipa:
        lines.append(f"IPA: /{card.ipa}/")
    morph_str, parts_str = _format_card_morphology_and_parts(card)
    if morph_str:
        lines.append(f"Morphology: {morph_str}")
    if parts_str:
        lines.append(f"Parts: {parts_str}")
    lines.append(f"Definition: {card.definition}")
    lines.append(f"Example DE: {card.example.de}")
    lines.append(f"Example EN: {card.example.en}")
    if card.story is not None and card.story.text:
        lines.append(f"Existing story: {card.story.text}")
    if lane_clean is not None:
        lines.append(f"Candidate output ({lane_clean}): {candidate_output}")
    else:
        lines.append(f"Candidate output: {candidate_output}")
    return "\n".join(lines)


def _judge_response_schema() -> dict[str, Any]:
    return {
        "type": "json_schema",
        "json_schema": {
            "name": "cross_model_judge_score",
            "strict": True,
            "schema": {
                "type": "object",
                "properties": {
                    "accuracy": {"type": "integer", "minimum": 1, "maximum": 5},
                    "memorability": {"type": "integer", "minimum": 1, "maximum": 5},
                    "added_value": {"type": "integer", "minimum": 1, "maximum": 5},
                    "verdict": {"type": "string", "enum": ["keep", "drop"]},
                    "rationale": {"type": "string"},
                },
                "required": [
                    "accuracy",
                    "memorability",
                    "added_value",
                    "verdict",
                    "rationale",
                ],
                "additionalProperties": False,
            },
        },
    }


def _parse_judge_score_payload(raw_content: str) -> tuple[int, int, int, str, str]:
    data = json.loads((raw_content or "").strip())
    if not isinstance(data, dict):
        raise TypeError("Expected JSON object")

    scores: dict[str, int] = {}
    for dim in ("accuracy", "memorability", "added_value"):
        if dim not in data:
            raise ValueError(f"missing_key:{dim}")
        val = data[dim]
        if isinstance(val, bool) or not isinstance(val, int) or not (1 <= val <= 5):
            raise ValueError(f"invalid_score:{dim}={val!r}")
        scores[dim] = val

    verdict_raw = data.get("verdict")
    if not isinstance(verdict_raw, str):
        raise TypeError(f"invalid_verdict:{verdict_raw!r}")
    verdict = verdict_raw.strip().lower()
    if verdict not in VALID_VERDICTS:
        raise ValueError(f"invalid_verdict:{verdict_raw!r}")

    rationale_raw = data.get("rationale")
    if not isinstance(rationale_raw, str) or not rationale_raw.strip():
        raise ValueError("empty_rationale")
    rationale = " ".join(rationale_raw.strip().split())
    if count_sentences(rationale) > 1:
        raise ValueError(f"multi_sentence_rationale:{count_sentences(rationale)}")

    return (
        scores["accuracy"],
        scores["memorability"],
        scores["added_value"],
        verdict,
        rationale,
    )


@dataclass(frozen=True)
class SingleJudgeScore:
    """Score emitted by one Cross-Model Judge for one (card, lane) output."""

    judge_model: str
    accuracy: int | None
    memorability: int | None
    added_value: int | None
    composite_score: float | None
    verdict: str | None
    rationale: str
    attempts: int
    retries: int
    latency_s: float
    raw_response: str = ""
    error: str | None = None

    @property
    def valid(self) -> bool:
        return (
            self.error is None
            and self.accuracy is not None
            and self.memorability is not None
            and self.added_value is not None
            and self.verdict in VALID_VERDICTS
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "judge_model": self.judge_model,
            "accuracy": self.accuracy,
            "memorability": self.memorability,
            "added_value": self.added_value,
            "composite_score": self.composite_score,
            "verdict": self.verdict,
            "rationale": self.rationale,
            "attempts": self.attempts,
            "retries": self.retries,
            "latency_s": round(self.latency_s, 6),
            "raw_response": self.raw_response,
            "error": self.error,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SingleJudgeScore:
        return cls(
            judge_model=str(data["judge_model"]),
            accuracy=_opt_int(data.get("accuracy")),
            memorability=_opt_int(data.get("memorability")),
            added_value=_opt_int(data.get("added_value")),
            composite_score=_opt_float(data.get("composite_score")),
            verdict=None if data.get("verdict") is None else str(data["verdict"]),
            rationale=str(data.get("rationale", "")),
            attempts=int(data.get("attempts", 1)),
            retries=int(data.get("retries", 0)),
            latency_s=float(data.get("latency_s", 0.0)),
            raw_response=str(data.get("raw_response", "")),
            error=None if data.get("error") is None else str(data["error"]),
        )


@dataclass(frozen=True)
class JudgeItemRecord:
    """Aggregated Cross-Model Judge or Judge Panel result for one (card, lane) output."""

    canonical_key: str
    lane: str
    stratum: str
    candidate_output: str
    per_judge: dict[str, SingleJudgeScore]
    mean_accuracy: float | None
    mean_memorability: float | None
    mean_added_value: float | None
    mean_composite: float | None
    panel_verdict: str | None
    verdict_disagreement: bool
    score_disagreement: bool
    needs_tie_break: bool
    disagreement_reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "canonical_key": self.canonical_key,
            "lane": self.lane,
            "stratum": self.stratum,
            "candidate_output": self.candidate_output,
            "per_judge": {k: v.to_dict() for k, v in self.per_judge.items()},
            "mean_accuracy": self.mean_accuracy,
            "mean_memorability": self.mean_memorability,
            "mean_added_value": self.mean_added_value,
            "mean_composite": self.mean_composite,
            "panel_verdict": self.panel_verdict,
            "verdict_disagreement": self.verdict_disagreement,
            "score_disagreement": self.score_disagreement,
            "needs_tie_break": self.needs_tie_break,
            "disagreement_reasons": list(self.disagreement_reasons),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> JudgeItemRecord:
        pj_raw = data.get("per_judge") or {}
        raw_verdict = (
            data.get("panel_verdict")
            if "panel_verdict" in data
            else data.get("consensus_verdict")
        )
        return cls(
            canonical_key=str(data["canonical_key"]),
            lane=str(data["lane"]),
            stratum=str(data["stratum"]),
            candidate_output=str(data.get("candidate_output", "")),
            per_judge={
                str(k): SingleJudgeScore.from_dict(v) for k, v in pj_raw.items()
            },
            mean_accuracy=_opt_float(data.get("mean_accuracy")),
            mean_memorability=_opt_float(data.get("mean_memorability")),
            mean_added_value=_opt_float(data.get("mean_added_value")),
            mean_composite=_opt_float(data.get("mean_composite")),
            panel_verdict=None if raw_verdict is None else str(raw_verdict),
            verdict_disagreement=bool(data.get("verdict_disagreement", False)),
            score_disagreement=bool(data.get("score_disagreement", False)),
            needs_tie_break=bool(data.get("needs_tie_break", False)),
            disagreement_reasons=tuple(
                str(x) for x in data.get("disagreement_reasons", ())
            ),
        )


@dataclass(frozen=True)
class JudgeSliceMetrics:
    """Aggregated Layer 2 judge metrics over an overall, per-stratum, or per-lane slice."""

    item_count: int
    valid_count: int
    error_count: int
    mean_accuracy: float | None
    mean_memorability: float | None
    mean_added_value: float | None
    mean_composite: float | None
    keep_count: int
    drop_count: int
    keep_rate: float | None
    verdict_disagreement_count: int
    score_disagreement_count: int
    tie_break_count: int
    disagreement_rate: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_count": self.item_count,
            "valid_count": self.valid_count,
            "error_count": self.error_count,
            "mean_accuracy": self.mean_accuracy,
            "mean_memorability": self.mean_memorability,
            "mean_added_value": self.mean_added_value,
            "mean_composite": self.mean_composite,
            "keep_count": self.keep_count,
            "drop_count": self.drop_count,
            "keep_rate": self.keep_rate,
            "verdict_disagreement_count": self.verdict_disagreement_count,
            "score_disagreement_count": self.score_disagreement_count,
            "tie_break_count": self.tie_break_count,
            "disagreement_rate": self.disagreement_rate,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> JudgeSliceMetrics:
        return cls(
            item_count=int(data["item_count"]),
            valid_count=int(data["valid_count"]),
            error_count=int(data["error_count"]),
            mean_accuracy=_opt_float(data.get("mean_accuracy")),
            mean_memorability=_opt_float(data.get("mean_memorability")),
            mean_added_value=_opt_float(data.get("mean_added_value")),
            mean_composite=_opt_float(data.get("mean_composite")),
            keep_count=int(data["keep_count"]),
            drop_count=int(data["drop_count"]),
            keep_rate=_opt_float(data.get("keep_rate")),
            verdict_disagreement_count=int(data.get("verdict_disagreement_count", 0)),
            score_disagreement_count=int(data.get("score_disagreement_count", 0)),
            tie_break_count=int(data.get("tie_break_count", 0)),
            disagreement_rate=float(data.get("disagreement_rate", 0.0)),
        )


@dataclass(frozen=True)
class JudgeSummary:
    """Layer 2 judge summary broken down overall, per stratum, per lane, and per model."""

    overall: JudgeSliceMetrics
    by_stratum: dict[str, JudgeSliceMetrics]
    by_lane: dict[str, JudgeSliceMetrics]
    by_model: dict[str, JudgeSliceMetrics]

    def to_dict(self) -> dict[str, Any]:
        return {
            "overall": self.overall.to_dict(),
            "by_stratum": {k: v.to_dict() for k, v in self.by_stratum.items()},
            "by_lane": {k: v.to_dict() for k, v in self.by_lane.items()},
            "by_model": {k: v.to_dict() for k, v in self.by_model.items()},
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> JudgeSummary:
        return cls(
            overall=JudgeSliceMetrics.from_dict(data["overall"]),
            by_stratum={
                str(k): JudgeSliceMetrics.from_dict(v)
                for k, v in (data.get("by_stratum") or {}).items()
            },
            by_lane={
                str(k): JudgeSliceMetrics.from_dict(v)
                for k, v in (data.get("by_lane") or {}).items()
            },
            by_model={
                str(k): JudgeSliceMetrics.from_dict(v)
                for k, v in (data.get("by_model") or {}).items()
            },
        )


@dataclass(frozen=True)
class JudgeRunResult:
    """Persisted Layer 2 judge artifact saved alongside an immutable eval run."""

    schema_version: int
    judge_id: str
    run_id: str
    task: str
    lanes: tuple[str, ...]
    generator_model: str
    mode: str
    judge_models: tuple[str, ...]
    allow_self_judge: bool
    self_judge_used: bool
    judge_temperature: float
    judge_prompt_version: str
    judge_prompt_sha256: str
    rendered_prompts_sha256: str
    timestamp: str
    skipped_empty_count: int
    items: tuple[JudgeItemRecord, ...]
    summary: JudgeSummary
    artifact_path: Path
    lane_prompt_sha256: dict[str, str] = field(default_factory=dict)

    @property
    def tie_break_items(self) -> tuple[JudgeItemRecord, ...]:
        return tuple(it for it in self.items if it.needs_tie_break)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "judge_id": self.judge_id,
            "run_id": self.run_id,
            "task": self.task,
            "lanes": list(self.lanes),
            "generator_model": self.generator_model,
            "mode": self.mode,
            "judge_models": list(self.judge_models),
            "allow_self_judge": self.allow_self_judge,
            "self_judge_used": self.self_judge_used,
            "judge_temperature": self.judge_temperature,
            "judge_prompt_version": self.judge_prompt_version,
            "judge_prompt_sha256": self.judge_prompt_sha256,
            "lane_prompt_sha256": dict(self.lane_prompt_sha256),
            "rendered_prompts_sha256": self.rendered_prompts_sha256,
            "timestamp": self.timestamp,
            "skipped_empty_count": self.skipped_empty_count,
            "tie_break_queue": [
                {
                    "canonical_key": it.canonical_key,
                    "lane": it.lane,
                    "stratum": it.stratum,
                    "disagreement_reasons": list(it.disagreement_reasons),
                }
                for it in self.tie_break_items
            ],
            "summary": self.summary.to_dict(),
            "items": [it.to_dict() for it in self.items],
        }

    @classmethod
    def from_dict(
        cls, data: Mapping[str, Any], *, artifact_path: Path
    ) -> JudgeRunResult:
        raw_lane_shas = data.get("lane_prompt_sha256")
        lane_shas = (
            {str(k): str(v) for k, v in raw_lane_shas.items()}
            if isinstance(raw_lane_shas, Mapping)
            else {}
        )
        return cls(
            schema_version=int(data.get("schema_version", EVAL_JUDGE_SCHEMA_VERSION)),
            judge_id=str(data["judge_id"]),
            run_id=str(data["run_id"]),
            task=str(data["task"]),
            lanes=tuple(str(x) for x in data.get("lanes", ())),
            generator_model=str(data["generator_model"]),
            mode=str(data["mode"]),
            judge_models=tuple(str(x) for x in data.get("judge_models", ())),
            allow_self_judge=bool(data.get("allow_self_judge", False)),
            self_judge_used=bool(data.get("self_judge_used", False)),
            judge_temperature=float(data.get("judge_temperature", 0.0)),
            judge_prompt_version=str(data["judge_prompt_version"]),
            judge_prompt_sha256=str(data["judge_prompt_sha256"]),
            rendered_prompts_sha256=str(data.get("rendered_prompts_sha256", "")),
            timestamp=str(data["timestamp"]),
            skipped_empty_count=int(data.get("skipped_empty_count", 0)),
            items=tuple(
                JudgeItemRecord.from_dict(x) for x in (data.get("items") or ())
            ),
            summary=JudgeSummary.from_dict(data["summary"]),
            artifact_path=artifact_path,
            lane_prompt_sha256=lane_shas,
        )


def _score_one_item_with_judge(
    *,
    judge_model: str,
    system_prompt: str,
    user_prompt: str,
    runner: LLMChatRunner,
    temperature: float,
    max_tokens: int,
    max_attempts: int,
    response_schema: dict[str, Any],
    clock: Callable[[], float],
) -> SingleJudgeScore:
    messages: list[dict[str, str]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    t0 = clock()
    raw_response = ""
    attempts_used = 0
    last_error: str | None = None

    for attempt in range(max(1, max_attempts)):
        attempts_used = attempt + 1
        use_schema = attempt == 0 or attempt < max_attempts - 1
        raw_response = runner.chat_json(
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format=response_schema if use_schema else None,
        )
        try:
            acc, mem, val, verdict, rationale = _parse_judge_score_payload(raw_response)
            elapsed = max(0.0, clock() - t0)
            return SingleJudgeScore(
                judge_model=judge_model,
                accuracy=acc,
                memorability=mem,
                added_value=val,
                composite_score=_composite_score(acc, mem, val),
                verdict=verdict,
                rationale=rationale,
                attempts=attempts_used,
                retries=max(0, attempts_used - 1),
                latency_s=elapsed,
                raw_response=raw_response,
                error=None,
            )
        except (json.JSONDecodeError, ValueError, TypeError, KeyError) as exc:
            last_error = f"{type(exc).__name__}:{exc}"
            if attempt < max_attempts - 1:
                messages.append({"role": "assistant", "content": raw_response[:600]})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"Your judge reply failed validation ({last_error}). "
                            'Return ONLY valid JSON with integer scores 1-5 for "accuracy", '
                            '"memorability", "added_value", verdict "keep" or "drop", and '
                            'a 1-sentence "rationale".'
                        ),
                    }
                )

    elapsed = max(0.0, clock() - t0)
    return SingleJudgeScore(
        judge_model=judge_model,
        accuracy=None,
        memorability=None,
        added_value=None,
        composite_score=None,
        verdict=None,
        rationale="",
        attempts=attempts_used,
        retries=max(0, attempts_used - 1),
        latency_s=elapsed,
        raw_response=raw_response,
        error=last_error or "unknown_judge_error",
    )


def _aggregate_judge_item(
    *,
    canonical_key: str,
    lane: str,
    stratum: str,
    candidate_output: str,
    per_judge: dict[str, SingleJudgeScore],
) -> JudgeItemRecord:
    valid_scores = [sc for sc in per_judge.values() if sc.valid]
    if not valid_scores:
        return JudgeItemRecord(
            canonical_key=canonical_key,
            lane=lane,
            stratum=stratum,
            candidate_output=candidate_output,
            per_judge=per_judge,
            mean_accuracy=None,
            mean_memorability=None,
            mean_added_value=None,
            mean_composite=None,
            panel_verdict=None,
            verdict_disagreement=False,
            score_disagreement=False,
            needs_tie_break=len(per_judge) > 1,
            disagreement_reasons=("all_judges_failed",) if len(per_judge) > 1 else (),
        )

    accs = [sc.accuracy for sc in valid_scores if sc.accuracy is not None]
    mems = [sc.memorability for sc in valid_scores if sc.memorability is not None]
    vals = [sc.added_value for sc in valid_scores if sc.added_value is not None]
    comps = [
        sc.composite_score for sc in valid_scores if sc.composite_score is not None
    ]
    verdicts = [sc.verdict for sc in valid_scores if sc.verdict is not None]

    mean_acc = round(sum(accs) / len(accs), 4)
    mean_mem = round(sum(mems) / len(mems), 4)
    mean_val = round(sum(vals) / len(vals), 4)
    mean_comp = round(sum(comps) / len(comps), 4)

    reasons: list[str] = []
    verdict_disagreement = False
    score_disagreement = False

    if len(per_judge) > 1 and len(valid_scores) < len(per_judge):
        reasons.append("incomplete_panel")

    unique_verdicts = set(verdicts)
    if len(unique_verdicts) == 1:
        panel_verdict: str | None = verdicts[0]
    else:
        panel_verdict = "disagreement"
        verdict_disagreement = True
        reasons.append("verdict_mismatch")

    if len(valid_scores) >= 2:
        for dim_name, dim_vals in (
            ("accuracy", accs),
            ("memorability", mems),
            ("added_value", vals),
        ):
            spread = max(dim_vals) - min(dim_vals)
            if spread >= PANEL_DIMENSION_DISAGREEMENT_DELTA:
                score_disagreement = True
                reasons.append(f"{dim_name}_spread:{spread}")
        comp_spread = round(max(comps) - min(comps), 4)
        if comp_spread >= PANEL_COMPOSITE_DISAGREEMENT_DELTA:
            score_disagreement = True
            reasons.append(f"composite_spread:{comp_spread}")

    needs_tie_break = bool(reasons)
    return JudgeItemRecord(
        canonical_key=canonical_key,
        lane=lane,
        stratum=stratum,
        candidate_output=candidate_output,
        per_judge=per_judge,
        mean_accuracy=mean_acc,
        mean_memorability=mean_mem,
        mean_added_value=mean_val,
        mean_composite=mean_comp,
        panel_verdict=panel_verdict,
        verdict_disagreement=verdict_disagreement,
        score_disagreement=score_disagreement,
        needs_tie_break=needs_tie_break,
        disagreement_reasons=tuple(reasons),
    )


def _compute_dimension_means(
    accs: Sequence[float | int],
    mems: Sequence[float | int],
    vals: Sequence[float | int],
    comps: Sequence[float],
) -> tuple[float | None, float | None, float | None, float | None]:
    count = len(comps)
    if count == 0:
        return None, None, None, None
    return (
        round(sum(accs) / count, 4),
        round(sum(mems) / count, 4),
        round(sum(vals) / count, 4),
        round(sum(comps) / count, 4),
    )


def _aggregate_judge_slice(items: Sequence[JudgeItemRecord]) -> JudgeSliceMetrics:
    total = len(items)
    valid = [it for it in items if it.mean_composite is not None]
    valid_count = len(valid)
    error_count = total - valid_count

    mean_acc, mean_mem, mean_val, mean_comp = _compute_dimension_means(
        [it.mean_accuracy for it in valid if it.mean_accuracy is not None],
        [it.mean_memorability for it in valid if it.mean_memorability is not None],
        [it.mean_added_value for it in valid if it.mean_added_value is not None],
        [it.mean_composite for it in valid if it.mean_composite is not None],
    )

    keep_count = sum(1 for it in valid if it.panel_verdict == "keep")
    drop_count = sum(1 for it in valid if it.panel_verdict == "drop")
    decided = keep_count + drop_count
    keep_rate = round(keep_count / decided, 6) if decided > 0 else None

    v_dis = sum(1 for it in items if it.verdict_disagreement)
    s_dis = sum(1 for it in items if it.score_disagreement)
    tie_count = sum(1 for it in items if it.needs_tie_break)
    dis_rate = round(tie_count / total, 6) if total > 0 else 0.0

    return JudgeSliceMetrics(
        item_count=total,
        valid_count=valid_count,
        error_count=error_count,
        mean_accuracy=mean_acc,
        mean_memorability=mean_mem,
        mean_added_value=mean_val,
        mean_composite=mean_comp,
        keep_count=keep_count,
        drop_count=drop_count,
        keep_rate=keep_rate,
        verdict_disagreement_count=v_dis,
        score_disagreement_count=s_dis,
        tie_break_count=tie_count,
        disagreement_rate=dis_rate,
    )


def _aggregate_single_model_slice(
    items: Sequence[JudgeItemRecord],
    model_name: str,
) -> JudgeSliceMetrics:
    total = len(items)
    scores = [
        it.per_judge[model_name]
        for it in items
        if model_name in it.per_judge and it.per_judge[model_name].valid
    ]
    valid_count = len(scores)
    error_count = total - valid_count

    mean_acc, mean_mem, mean_val, mean_comp = _compute_dimension_means(
        [s.accuracy for s in scores if s.accuracy is not None],
        [s.memorability for s in scores if s.memorability is not None],
        [s.added_value for s in scores if s.added_value is not None],
        [s.composite_score for s in scores if s.composite_score is not None],
    )
    keep_count = sum(1 for s in scores if s.verdict == "keep")
    drop_count = sum(1 for s in scores if s.verdict == "drop")
    keep_rate = round(keep_count / valid_count, 6) if valid_count > 0 else None

    return JudgeSliceMetrics(
        item_count=total,
        valid_count=valid_count,
        error_count=error_count,
        mean_accuracy=mean_acc,
        mean_memorability=mean_mem,
        mean_added_value=mean_val,
        mean_composite=mean_comp,
        keep_count=keep_count,
        drop_count=drop_count,
        keep_rate=keep_rate,
        verdict_disagreement_count=0,
        score_disagreement_count=0,
        tie_break_count=0,
        disagreement_rate=0.0,
    )


def _compute_judge_summary(
    items: Sequence[JudgeItemRecord],
    *,
    lanes: Sequence[str],
    judge_models: Sequence[str],
) -> JudgeSummary:
    overall = _aggregate_judge_slice(items)

    strata_order: list[str] = []
    by_stratum_items: dict[str, list[JudgeItemRecord]] = {}
    for it in items:
        if it.stratum not in by_stratum_items:
            strata_order.append(it.stratum)
            by_stratum_items[it.stratum] = []
        by_stratum_items[it.stratum].append(it)

    by_stratum = {
        stratum: _aggregate_judge_slice(by_stratum_items[stratum])
        for stratum in strata_order
    }
    by_lane = {
        lane: _aggregate_judge_slice([it for it in items if it.lane == lane])
        for lane in lanes
    }
    by_model = {
        model: _aggregate_single_model_slice(items, model) for model in judge_models
    }
    return JudgeSummary(
        overall=overall,
        by_stratum=by_stratum,
        by_lane=by_lane,
        by_model=by_model,
    )


def _generate_judge_id(
    *,
    timestamp: str,
    judge_models: Sequence[str],
    prompt_sha256: str,
) -> str:
    ts_slug = re.sub(r"[^0-9TZ]", "", timestamp)
    if len(judge_models) == 1:
        model_slug = (
            re.sub(r"[^A-Za-z0-9]+", "-", judge_models[0].lower()).strip("-")[:24]
            or "judge"
        )
    else:
        joined = "_".join(
            re.sub(r"[^A-Za-z0-9]+", "-", m.lower()).strip("-")[:12]
            for m in judge_models
        )
        model_slug = f"panel-{joined}"[:32]
    return f"{ts_slug}_{model_slug}_{prompt_sha256[:8]}"


def _normalize_judge_models(judge_models: Sequence[str]) -> tuple[str, ...]:
    cleaned: list[str] = []
    seen_lower: set[str] = set()
    for raw in judge_models:
        model = str(raw).strip()
        if not model:
            raise EvalValidationError(["Judge model names must be non-empty strings"])
        lowered = model.lower()
        if lowered in seen_lower:
            raise EvalValidationError(
                [
                    f"Duplicate judge model {model!r} in Judge Panel; each panel model must be distinct"
                ]
            )
        seen_lower.add(lowered)
        cleaned.append(model)
    if not cleaned:
        raise EvalValidationError(
            [
                "At least one Cross-Model Judge must be specified (--judge-model or --judge-models)"
            ]
        )
    return tuple(cleaned)


def assert_not_self_judge(
    judge_models: Sequence[str],
    generator_model: str,
    *,
    allow_self_judge: bool = False,
) -> bool:
    """Block same-model judging unless `allow_self_judge=True`; return whether self-judge matched."""
    gen_model_norm = generator_model.strip().lower()
    matching_self = [
        m
        for m in judge_models
        if m.strip().lower() == gen_model_norm and gen_model_norm != "card_source"
    ]
    if matching_self and not allow_self_judge:
        raise SelfJudgeBlockedError(
            f"Same-model judging is blocked by default: judge model {matching_self[0]!r} "
            f"matches generator_model {generator_model!r}. "
            "Choose a Cross-Model Judge from a different model family or pass --allow-self-judge to override."
        )
    return bool(matching_self)


def parse_judge_model_options(
    judge_model: str | None,
    judge_models: str | None,
) -> tuple[str, ...]:
    """Parse CLI `--judge-model` / `--judge-models m1,m2` options into distinct model IDs."""
    if judge_model and judge_models:
        raise EvalValidationError(
            ["Specify either --judge-model or --judge-models, not both"]
        )
    if judge_models is not None:
        raw_parts = [part.strip() for part in judge_models.split(",")]
        if any(not p for p in raw_parts):
            raise EvalValidationError(
                [
                    f"Invalid --judge-models {judge_models!r}: model names must be non-empty"
                ]
            )
        normalized = _normalize_judge_models(raw_parts)
        if len(normalized) < 2:
            raise EvalValidationError(
                [
                    (
                        "--judge-models requires at least 2 distinct models for a Judge Panel; "
                        "use --judge-model for a single Cross-Model Judge"
                    )
                ]
            )
        return normalized
    if judge_model is not None:
        return _normalize_judge_models([judge_model])
    raise EvalValidationError(
        [
            "Specify a Cross-Model Judge via --judge-model <model> or a panel via --judge-models m1,m2"
        ]
    )


def _resolve_target_lanes_and_cards(
    eval_run: Any,
    *,
    lanes: Sequence[str] | None,
    cards_dir: Path,
) -> tuple[tuple[str, ...], dict[str, Card]]:
    """Validate optional lane filter against a frozen run and load all referenced Card Source cards."""
    manifest = eval_run.manifest
    if lanes is not None:
        requested = tuple(str(x).strip() for x in lanes if str(x).strip())
        if not requested:
            raise EvalValidationError(
                ["--lane filter must contain at least one non-empty lane"]
            )
        unknown = [ln for ln in requested if ln not in manifest.lanes]
        if unknown:
            raise EvalValidationError(
                [
                    (
                        f"Unknown lane(s) for run {manifest.run_id}: {', '.join(unknown)} "
                        f"(available: {', '.join(manifest.lanes)})"
                    )
                ]
            )
        target_lanes = requested
    else:
        target_lanes = manifest.lanes

    cards = load_cards(cards_dir)
    missing_cards = [
        rec.canonical_key for rec in eval_run.records if rec.canonical_key not in cards
    ]
    if missing_cards:
        raise EvalValidationError(
            [
                f"Run {manifest.run_id} references card(s) missing from Card Source ({cards_dir}): "
                + ", ".join(missing_cards[:5])
            ]
        )
    return target_lanes, cards


@dataclass(frozen=True)
class _JudgePromptRequest:
    """One rendered (card, lane) prompt awaiting Cross-Model Judge scoring."""

    canonical_key: str
    lane: str
    stratum: str
    candidate_output: str
    system_prompt: str
    user_prompt: str


def judge_eval_run(
    run_ref: str | Path,
    *,
    judge_models: Sequence[str],
    allow_self_judge: bool = False,
    lanes: Sequence[str] | None = None,
    cards_dir: Path = DEFAULT_CARDS_DIR,
    eval_dir: Path = DEFAULT_EVAL_DIR,
    task: str | None = None,
    base_url: str = "http://127.0.0.1:1234/v1",
    judge_temperature: float = 0.0,
    max_tokens: int = 350,
    max_attempts: int = 3,
    judge_prompt_version: str | None = None,
    judge_system_prompt: str | None = None,
    judge_id: str | None = None,
    judge_runners: Mapping[str, LLMChatRunner] | None = None,
    timestamp: str | None = None,
    clock: Callable[[], float] = time.perf_counter,
) -> JudgeRunResult:
    """Score all non-empty outputs in an immutable eval run with a Cross-Model Judge or Judge Panel."""
    models = _normalize_judge_models(judge_models)
    run_dir = resolve_eval_run_dir(run_ref, eval_dir=eval_dir, task=task)
    eval_run = load_eval_run(run_dir)
    manifest = eval_run.manifest

    self_judge_used = assert_not_self_judge(
        models, manifest.generator_model, allow_self_judge=allow_self_judge
    )
    target_lanes, cards = _resolve_target_lanes_and_cards(
        eval_run, lanes=lanes, cards_dir=cards_dir
    )

    has_lane_aware_defaults = judge_system_prompt is None and any(
        _canonical_hook_lane(manifest.task, ln) is not None for ln in target_lanes
    )
    default_prompt_ver = (
        DEFAULT_LANE_AWARE_JUDGE_PROMPT_VERSIONS.get(
            manifest.task, f"{manifest.task}_judge_v2_lanes"
        )
        if has_lane_aware_defaults
        else DEFAULT_JUDGE_PROMPT_VERSIONS.get(
            manifest.task, f"{manifest.task}_judge_v1"
        )
    )
    eff_prompt_version = (
        judge_prompt_version.strip()
        if judge_prompt_version is not None and judge_prompt_version.strip()
        else default_prompt_ver
    )
    sys_prompt_by_lane = {
        ln: (
            judge_system_prompt
            if judge_system_prompt is not None
            else default_judge_system_prompt(manifest.task, lane=ln)
        )
        for ln in target_lanes
    }
    lane_prompt_shas = compute_lane_judge_prompt_sha256s(
        manifest.task, target_lanes, custom_system_prompt=judge_system_prompt
    )
    judge_prompt_sha = compute_judge_prompt_sha256_for_lanes(
        manifest.task, target_lanes, custom_system_prompt=judge_system_prompt
    )
    ts = timestamp or _default_timestamp()
    eff_judge_id = _validate_artifact_id(
        judge_id
        if judge_id is not None
        else _generate_judge_id(
            timestamp=ts, judge_models=models, prompt_sha256=judge_prompt_sha
        ),
        label="judge_id",
    )
    artifact_path = run_dir / "judges" / f"{eff_judge_id}.json"
    if artifact_path.exists():
        raise ImmutableRunExistsError(
            f"Refusing to overwrite existing immutable judge artifact: {artifact_path}"
        )

    candidates: list[_JudgePromptRequest] = []
    skipped_empty = 0
    for rec in eval_run.records:
        card = cards[rec.canonical_key]
        for lane in target_lanes:
            chk = rec.lane_checks.get(lane)
            if chk is None or not chk.generated:
                skipped_empty += 1
                continue
            usr_prompt = build_judge_user_prompt(
                card,
                task=manifest.task,
                lane=lane,
                candidate_output=chk.output,
            )
            candidates.append(
                _JudgePromptRequest(
                    canonical_key=rec.canonical_key,
                    lane=lane,
                    stratum=rec.stratum,
                    candidate_output=chk.output,
                    system_prompt=sys_prompt_by_lane[lane],
                    user_prompt=usr_prompt,
                )
            )

    rendered_pairs = [
        (f"{req.canonical_key}::{req.lane}", req.system_prompt, req.user_prompt)
        for req in candidates
    ]
    rendered_sha = compute_prompt_sha256(rendered_pairs)
    response_schema = _judge_response_schema()

    owned_runners: list[LLMRunner] = []
    active_runners: dict[str, LLMChatRunner] = {}
    try:
        for model in models:
            if judge_runners is not None and model in judge_runners:
                active_runners[model] = judge_runners[model]
            else:
                owned = LLMRunner(base_url=base_url, model=model)
                owned_runners.append(owned)
                active_runners[model] = owned

        per_item_scores: list[dict[str, SingleJudgeScore]] = [{} for _ in candidates]
        for model in models:
            runner = active_runners[model]
            for idx, req in enumerate(candidates):
                per_item_scores[idx][model] = _score_one_item_with_judge(
                    judge_model=model,
                    system_prompt=req.system_prompt,
                    user_prompt=req.user_prompt,
                    runner=runner,
                    temperature=float(judge_temperature),
                    max_tokens=max_tokens,
                    max_attempts=max(1, max_attempts),
                    response_schema=response_schema,
                    clock=clock,
                )
    finally:
        for owned in owned_runners:
            owned.close()

    item_records = tuple(
        _aggregate_judge_item(
            canonical_key=req.canonical_key,
            lane=req.lane,
            stratum=req.stratum,
            candidate_output=req.candidate_output,
            per_judge=per_item_scores[idx],
        )
        for idx, req in enumerate(candidates)
    )
    summary = _compute_judge_summary(
        item_records, lanes=target_lanes, judge_models=models
    )
    result = JudgeRunResult(
        schema_version=EVAL_JUDGE_SCHEMA_VERSION,
        judge_id=eff_judge_id,
        run_id=manifest.run_id,
        task=manifest.task,
        lanes=target_lanes,
        generator_model=manifest.generator_model,
        mode="panel" if len(models) > 1 else "single",
        judge_models=models,
        allow_self_judge=bool(allow_self_judge),
        self_judge_used=self_judge_used,
        judge_temperature=float(judge_temperature),
        judge_prompt_version=eff_prompt_version,
        judge_prompt_sha256=judge_prompt_sha,
        rendered_prompts_sha256=rendered_sha,
        timestamp=ts,
        skipped_empty_count=skipped_empty,
        items=item_records,
        summary=summary,
        artifact_path=artifact_path,
        lane_prompt_sha256=lane_prompt_shas,
    )
    _atomic_write_json(artifact_path, result.to_dict(), overwrite=False)
    return result


def load_judge_run(path: Path) -> JudgeRunResult:
    """Load a persisted Layer 2 judge JSON artifact into typed structures."""
    target = Path(path)
    if not target.is_file():
        raise EvalValidationError([f"Judge artifact not found: {target}"])
    raw = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise EvalValidationError([f"Invalid judge artifact JSON object: {target}"])
    return JudgeRunResult.from_dict(raw, artifact_path=target)


def list_judge_runs(run_dir: Path) -> list[JudgeRunResult]:
    """List persisted judge artifacts saved alongside an immutable eval run (newest first)."""
    judges_dir = Path(run_dir) / "judges"
    if not judges_dir.is_dir():
        return []
    results: list[JudgeRunResult] = []
    for path in sorted(judges_dir.glob("*.json")):
        results.append(load_judge_run(path))
    results.sort(key=lambda r: (r.timestamp, r.judge_id), reverse=True)
    return results


# ---------------------------------------------------------------------------
# Static HTML Rating Sheet & Human Ratings Import (`eval rate`)
# ---------------------------------------------------------------------------

DEFAULT_RATING_SAMPLE_SIZE = 40
DEFAULT_RATING_SEED = 42


@dataclass(frozen=True)
class RatingSheetResult:
    """Metadata returned after generating a self-contained static HTML rating sheet."""

    run_id: str
    task: str
    lanes: tuple[str, ...]
    total_non_empty: int
    selected_count: int
    seed: int
    html_path: Path
    selected_items: tuple[dict[str, Any], ...]


@dataclass(frozen=True)
class HumanRatingItem:
    """Single validated human rating for one (card, lane) candidate output."""

    canonical_key: str
    lane: str
    accuracy: int
    memorability: int
    added_value: int
    verdict: str
    notes: str = ""

    @property
    def composite_score(self) -> float:
        return _composite_score(self.accuracy, self.memorability, self.added_value)

    def to_dict(self) -> dict[str, Any]:
        return {
            "canonical_key": self.canonical_key,
            "lane": self.lane,
            "accuracy": self.accuracy,
            "memorability": self.memorability,
            "added_value": self.added_value,
            "composite_score": self.composite_score,
            "verdict": self.verdict,
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> HumanRatingItem:
        return cls(
            canonical_key=str(data["canonical_key"]),
            lane=str(data["lane"]),
            accuracy=int(data["accuracy"]),
            memorability=int(data["memorability"]),
            added_value=int(data["added_value"]),
            verdict=str(data["verdict"]).strip().lower(),
            notes=str(data.get("notes", "")),
        )


@dataclass(frozen=True)
class HumanRatingsDataset:
    """Validated set of human ratings persisted alongside an immutable eval run."""

    schema_version: int
    run_id: str
    task: str
    rater: str
    imported_at: str
    source_path: str
    ratings: tuple[HumanRatingItem, ...]
    saved_path: Path

    @property
    def keep_count(self) -> int:
        return sum(1 for r in self.ratings if r.verdict == "keep")

    @property
    def drop_count(self) -> int:
        return sum(1 for r in self.ratings if r.verdict == "drop")

    @property
    def mean_accuracy(self) -> float | None:
        if not self.ratings:
            return None
        return round(sum(r.accuracy for r in self.ratings) / len(self.ratings), 4)

    @property
    def mean_memorability(self) -> float | None:
        if not self.ratings:
            return None
        return round(sum(r.memorability for r in self.ratings) / len(self.ratings), 4)

    @property
    def mean_added_value(self) -> float | None:
        if not self.ratings:
            return None
        return round(sum(r.added_value for r in self.ratings) / len(self.ratings), 4)

    @property
    def mean_composite(self) -> float | None:
        if not self.ratings:
            return None
        return round(
            sum(r.composite_score for r in self.ratings) / len(self.ratings), 4
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "task": self.task,
            "rater": self.rater,
            "imported_at": self.imported_at,
            "source_path": self.source_path,
            "summary": {
                "rated_count": len(self.ratings),
                "keep_count": self.keep_count,
                "drop_count": self.drop_count,
                "mean_accuracy": self.mean_accuracy,
                "mean_memorability": self.mean_memorability,
                "mean_added_value": self.mean_added_value,
                "mean_composite": self.mean_composite,
            },
            "ratings": [r.to_dict() for r in self.ratings],
        }

    @classmethod
    def from_dict(
        cls, data: Mapping[str, Any], *, saved_path: Path
    ) -> HumanRatingsDataset:
        return cls(
            schema_version=int(
                data.get("schema_version", HUMAN_RATINGS_SCHEMA_VERSION)
            ),
            run_id=str(data["run_id"]),
            task=str(data["task"]),
            rater=str(data.get("rater", "human")),
            imported_at=str(data.get("imported_at", "")),
            source_path=str(data.get("source_path", "")),
            ratings=tuple(
                HumanRatingItem.from_dict(x) for x in (data.get("ratings") or ())
            ),
            saved_path=saved_path,
        )


def _stratified_sample(
    items: Sequence[dict[str, Any]],
    *,
    sample_size: int | None,
    seed: int,
) -> list[dict[str, Any]]:
    """Deterministically sample up to `sample_size` items proportionally across strata."""
    pool = list(items)
    if sample_size is None or sample_size <= 0 or len(pool) <= sample_size:
        return pool

    rng = random.Random(seed)
    by_stratum: dict[str, list[dict[str, Any]]] = {}
    for item in pool:
        by_stratum.setdefault(str(item["stratum"]), []).append(item)

    strata = sorted(by_stratum.keys())
    for stratum in strata:
        rng.shuffle(by_stratum[stratum])

    selected: list[dict[str, Any]] = []
    # Round-robin across strata until sample_size reached (guarantees broad stratum coverage)
    indices = {s: 0 for s in strata}
    while len(selected) < sample_size:
        progressed = False
        for stratum in strata:
            if len(selected) >= sample_size:
                break
            bucket = by_stratum[stratum]
            idx = indices[stratum]
            if idx < len(bucket):
                selected.append(bucket[idx])
                indices[stratum] = idx + 1
                progressed = True
        if not progressed:
            break

    return selected


def _safe_json_for_script(payload: Any) -> str:
    """Serialize JSON safely for inline HTML <script> tags without allowing tag breakout."""
    raw = json.dumps(payload, ensure_ascii=False)
    return (
        raw.replace("</", "<\\/")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _render_rating_sheet_html(
    *,
    run_id: str,
    task: str,
    items: Sequence[dict[str, Any]],
) -> str:
    safe_title = html.escape(f"Human Rating Sheet — {task} ({run_id})")
    safe_run_id = html.escape(run_id)
    safe_task = html.escape(task)
    payload_json = _safe_json_for_script(
        {
            "schema_version": HUMAN_RATINGS_SCHEMA_VERSION,
            "run_id": run_id,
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
    --keep: #22c55e;
    --drop: #ef4444;
    --warn: #f59e0b;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.5;
  }}
  .wrap {{ max-width: 920px; margin: 0 auto; padding: 20px 18px 64px; }}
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
  .progress-wrap {{ flex: 1; min-width: 180px; }}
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
  .card {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 20px;
    margin-bottom: 16px;
  }}
  .word-row {{
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 10px;
    margin-bottom: 10px;
  }}
  .word {{ font-size: 1.65rem; font-weight: 700; }}
  .badge {{
    font-size: 0.78rem;
    padding: 2px 8px;
    border-radius: 999px;
    border: 1px solid var(--border);
    color: var(--muted);
  }}
  .context-grid {{
    display: grid;
    grid-template-columns: 120px 1fr;
    gap: 6px 12px;
    font-size: 0.94rem;
    margin-bottom: 16px;
  }}
  .label {{ color: var(--muted); font-weight: 600; }}
  .candidate-box {{
    background: var(--surface-alt);
    border: 1px solid var(--accent);
    border-radius: 10px;
    padding: 14px 16px;
    margin: 14px 0 18px;
  }}
  .candidate-label {{
    font-size: 0.78rem;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--accent);
    margin-bottom: 6px;
  }}
  .candidate-text {{ font-size: 1.08rem; }}
  .rubric-row {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 8px 0;
    border-top: 1px solid rgba(148, 163, 184, 0.14);
  }}
  .dim-title {{ font-weight: 600; }}
  .dim-help {{ font-size: 0.82rem; color: var(--muted); }}
  .score-group {{ display: flex; gap: 6px; }}
  .score-btn {{
    width: 38px;
    height: 36px;
    padding: 0;
    font-weight: 600;
  }}
  .score-btn.active {{
    background: var(--accent);
    border-color: var(--accent);
    color: #0f172a;
  }}
  .verdict-group {{ display: flex; gap: 10px; }}
  .verdict-btn.keep.active {{
    background: var(--keep);
    border-color: var(--keep);
    color: #052e16;
    font-weight: 700;
  }}
  .verdict-btn.drop.active {{
    background: var(--drop);
    border-color: var(--drop);
    color: #fff;
    font-weight: 700;
  }}
  input.notes, input.rater {{
    width: 100%;
    padding: 8px 10px;
    border-radius: 8px;
    border: 1px solid var(--border);
    background: var(--surface-alt);
    color: var(--text);
    font-size: 0.92rem;
  }}
  .rater-box {{ display: flex; align-items: center; gap: 8px; }}
  .rater-box input {{ width: 150px; }}
  .nav-row {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 10px;
    margin-top: 14px;
  }}
  .shortcuts {{ color: var(--muted); font-size: 0.82rem; margin-top: 8px; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>Human Calibration Rating Sheet</h1>
      <div class="meta">Task: <strong>{safe_task}</strong> · Run: <strong>{safe_run_id}</strong> · Blind to generator identity</div>
    </div>
    <div class="rater-box">
      <label class="meta" for="raterInput">Rater:</label>
      <input id="raterInput" class="rater" type="text" value="human" aria-label="Rater name">
    </div>
  </header>

  <div class="toolbar">
    <div class="progress-wrap">
      <div id="progressText" class="meta">0 / 0 rated</div>
      <div class="progress-bar"><div id="progressFill" class="progress-fill"></div></div>
    </div>
    <button id="filterUnratedBtn" type="button">Filter: All</button>
    <button id="exportBtn" class="primary" type="button">Export Ratings JSON</button>
  </div>

  <main id="cardContainer"></main>

  <div class="nav-row">
    <button id="prevBtn" type="button">← Previous (P)</button>
    <div id="positionLabel" class="meta"></div>
    <button id="nextBtn" type="button">Next (N) →</button>
  </div>
  <div class="shortcuts">
    Shortcuts (when not typing in a field): <strong>K</strong> = Keep, <strong>D</strong> = Drop, <strong>N</strong>/<strong>→</strong> = Next, <strong>P</strong>/<strong>←</strong> = Previous. Ratings auto-save in browser localStorage.
  </div>
</div>

<script>
const SHEET_DATA = {payload_json};
const STORAGE_KEY = "anki_german_human_ratings_" + SHEET_DATA.run_id;

let ratingsByKey = {{}};
let currentIdx = 0;
let unratedOnly = false;

function itemKey(item) {{
  return item.canonical_key + "::" + item.lane;
}}

function isComplete(entry) {{
  return !!(
    entry &&
    Number.isInteger(entry.accuracy) &&
    Number.isInteger(entry.memorability) &&
    Number.isInteger(entry.added_value) &&
    (entry.verdict === "keep" || entry.verdict === "drop")
  );
}}

function loadSaved() {{
  try {{
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw) {{
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === "object") {{
        ratingsByKey = parsed.ratings || {{}};
        if (parsed.rater) {{
          document.getElementById("raterInput").value = parsed.rater;
        }}
      }}
    }}
  }} catch (_err) {{}}
}}

function persistSaved() {{
  try {{
    localStorage.setItem(STORAGE_KEY, JSON.stringify({{
      rater: document.getElementById("raterInput").value.trim() || "human",
      ratings: ratingsByKey,
    }}));
  }} catch (_err) {{}}
}}

function visibleItems() {{
  if (!unratedOnly) return SHEET_DATA.items;
  return SHEET_DATA.items.filter((it) => !isComplete(ratingsByKey[itemKey(it)]));
}}

function ensureEntry(item) {{
  const key = itemKey(item);
  if (!ratingsByKey[key]) {{
    ratingsByKey[key] = {{
      canonical_key: item.canonical_key,
      lane: item.lane,
      accuracy: null,
      memorability: null,
      added_value: null,
      verdict: null,
      notes: "",
    }};
  }}
  return ratingsByKey[key];
}}

function updateProgress() {{
  const total = SHEET_DATA.items.length;
  const done = SHEET_DATA.items.filter((it) => isComplete(ratingsByKey[itemKey(it)])).length;
  document.getElementById("progressText").textContent = done + " / " + total + " fully rated";
  const pct = total > 0 ? Math.round((done / total) * 100) : 0;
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
    const empty = el("div", "card", "All items in this view are rated. Click Export Ratings JSON above.");
    container.appendChild(empty);
    document.getElementById("positionLabel").textContent = "0 / 0";
    return;
  }}

  if (currentIdx >= list.length) currentIdx = list.length - 1;
  if (currentIdx < 0) currentIdx = 0;

  const item = list[currentIdx];
  const entry = ensureEntry(item);
  document.getElementById("positionLabel").textContent =
    "Item " + (currentIdx + 1) + " of " + list.length;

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

  const candBox = el("div", "candidate-box");
  candBox.appendChild(el("div", "candidate-label", "Candidate Output (" + item.lane + ")"));
  candBox.appendChild(el("div", "candidate-text", item.candidate_output));
  card.appendChild(candBox);

  const dims = [
    ["accuracy", "Accuracy", "Linguistic, gender, and factual correctness (1 = wrong, 5 = rock solid)"],
    ["memorability", "Memorability", "Concrete, vivid, sticky recall hook (1 = forgettable, 5 = unforgettable)"],
    ["added_value", "Added Value", "Adds useful value beyond definition/parts/story (1 = redundant filler, 5 = huge lift)"],
  ];
  for (const [field, title, help] of dims) {{
    const row = el("div", "rubric-row");
    const left = el("div");
    left.appendChild(el("div", "dim-title", title));
    left.appendChild(el("div", "dim-help", help));
    row.appendChild(left);

    const grp = el("div", "score-group");
    for (let s = 1; s <= 5; s++) {{
      const btn = el("button", "score-btn" + (entry[field] === s ? " active" : ""), String(s));
      btn.type = "button";
      btn.addEventListener("click", () => {{
        entry[field] = s;
        persistSaved();
        render();
      }});
      grp.appendChild(btn);
    }}
    row.appendChild(grp);
    card.appendChild(row);
  }}

  const vRow = el("div", "rubric-row");
  const vLeft = el("div");
  vLeft.appendChild(el("div", "dim-title", "Verdict (Keep / Drop)"));
  vLeft.appendChild(el("div", "dim-help", "Would you keep this on the learner flashcard?"));
  vRow.appendChild(vLeft);
  const vGrp = el("div", "verdict-group");
  for (const [val, label] of [["keep", "Keep (K)"], ["drop", "Drop (D)"]]) {{
    const btn = el("button", "verdict-btn " + val + (entry.verdict === val ? " active" : ""), label);
    btn.type = "button";
    btn.addEventListener("click", () => {{
      entry.verdict = val;
      persistSaved();
      render();
    }});
    vGrp.appendChild(btn);
  }}
  vRow.appendChild(vGrp);
  card.appendChild(vRow);

  const nRow = el("div", "rubric-row");
  const nInput = el("input", "notes");
  nInput.type = "text";
  nInput.placeholder = "Optional short note (why keep/drop?)";
  nInput.value = entry.notes || "";
  nInput.addEventListener("input", (ev) => {{
    entry.notes = ev.target.value;
    persistSaved();
  }});
  nRow.appendChild(nInput);
  card.appendChild(nRow);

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
document.getElementById("filterUnratedBtn").addEventListener("click", (ev) => {{
  unratedOnly = !unratedOnly;
  currentIdx = 0;
  ev.target.textContent = unratedOnly ? "Filter: Unrated Only" : "Filter: All";
  render();
}});
document.getElementById("raterInput").addEventListener("input", persistSaved);

document.getElementById("exportBtn").addEventListener("click", () => {{
  const completed = SHEET_DATA.items
    .map((it) => ratingsByKey[itemKey(it)])
    .filter((entry) => isComplete(entry));
  if (completed.length === 0) {{
    alert("Rate at least one item completely (all 3 scores + Keep/Drop) before exporting.");
    return;
  }}
  const payload = {{
    schema_version: SHEET_DATA.schema_version,
    run_id: SHEET_DATA.run_id,
    task: SHEET_DATA.task,
    rater: document.getElementById("raterInput").value.trim() || "human",
    exported_at: new Date().toISOString(),
    ratings: completed,
  }};
  const blob = new Blob([JSON.stringify(payload, null, 2) + "\\n"], {{ type: "application/json" }});
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = "human_ratings_" + SHEET_DATA.run_id + ".json";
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
  if (key === "k") {{
    entry.verdict = "keep";
    persistSaved();
    render();
  }} else if (key === "d") {{
    entry.verdict = "drop";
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


def generate_rating_sheet(
    run_ref: str | Path,
    *,
    cards_dir: Path = DEFAULT_CARDS_DIR,
    eval_dir: Path = DEFAULT_EVAL_DIR,
    task: str | None = None,
    lanes: Sequence[str] | None = None,
    sample_size: int | None = DEFAULT_RATING_SAMPLE_SIZE,
    seed: int = DEFAULT_RATING_SEED,
    output_path: Path | None = None,
    overwrite: bool = False,
) -> RatingSheetResult:
    """Generate a self-contained static HTML rating sheet for manual calibration review."""
    run_dir = resolve_eval_run_dir(run_ref, eval_dir=eval_dir, task=task)
    eval_run = load_eval_run(run_dir)
    manifest = eval_run.manifest
    target_lanes, cards = _resolve_target_lanes_and_cards(
        eval_run, lanes=lanes, cards_dir=cards_dir
    )

    non_empty_items: list[dict[str, Any]] = []
    for rec in eval_run.records:
        card = cards[rec.canonical_key]
        morph_str, parts_str = _format_card_morphology_and_parts(card)
        story_text = card.story.text if card.story is not None else ""
        for lane in target_lanes:
            chk = rec.lane_checks.get(lane)
            if chk is None or not chk.generated:
                continue
            non_empty_items.append(
                {
                    "canonical_key": card.canonical_key,
                    "lane": lane,
                    "stratum": rec.stratum,
                    "display_word": card.display_word,
                    "lemma": card.lemma,
                    "pos": card.pos,
                    "ipa": card.ipa or "",
                    "morphology": morph_str,
                    "parts": parts_str,
                    "definition": card.definition,
                    "example_de": card.example.de,
                    "example_en": card.example.en,
                    "story": story_text,
                    "candidate_output": chk.output,
                }
            )

    if not non_empty_items:
        raise EvalValidationError(
            [f"Run {manifest.run_id} has 0 non-empty candidate outputs to rate"]
        )

    selected = _stratified_sample(non_empty_items, sample_size=sample_size, seed=seed)
    target_html = (
        Path(output_path)
        if output_path is not None
        else run_dir / "ratings" / "rating_sheet.html"
    )
    if target_html.exists() and not overwrite:
        raise ImmutableRunExistsError(
            f"Refusing to overwrite existing rating sheet: {target_html} "
            "(pass --overwrite or --output <new_path>)"
        )
    target_html.parent.mkdir(parents=True, exist_ok=True)
    rendered = _render_rating_sheet_html(
        run_id=manifest.run_id,
        task=manifest.task,
        items=selected,
    )
    tmp_html = (
        target_html.parent / f".{target_html.name}.tmp-{os.getpid()}-{time.time_ns()}"
    )
    try:
        tmp_html.write_text(rendered, encoding="utf-8")
        if target_html.exists() and not overwrite:
            raise ImmutableRunExistsError(
                f"Refusing to overwrite existing rating sheet: {target_html}"
            )
        tmp_html.replace(target_html)
    except BaseException:
        tmp_html.unlink(missing_ok=True)
        raise

    return RatingSheetResult(
        run_id=manifest.run_id,
        task=manifest.task,
        lanes=target_lanes,
        total_non_empty=len(non_empty_items),
        selected_count=len(selected),
        seed=seed,
        html_path=target_html,
        selected_items=tuple(selected),
    )


def import_human_ratings(
    run_ref: str | Path,
    ratings_json_path: Path,
    *,
    eval_dir: Path = DEFAULT_EVAL_DIR,
    task: str | None = None,
    rater: str | None = None,
    overwrite: bool = False,
    timestamp: str | None = None,
) -> HumanRatingsDataset:
    """Validate and import downloaded JSON human ratings alongside an immutable eval run."""
    run_dir = resolve_eval_run_dir(run_ref, eval_dir=eval_dir, task=task)
    eval_run = load_eval_run(run_dir)
    manifest = eval_run.manifest

    src = Path(ratings_json_path)
    if not src.is_file():
        raise EvalValidationError([f"Human ratings JSON file not found: {src}"])
    try:
        raw = json.loads(src.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise EvalValidationError([f"Invalid JSON in {src}: {exc}"]) from None
    if not isinstance(raw, Mapping):
        raise EvalValidationError([f"{src}: top-level JSON must be an object"])

    errors: list[str] = []
    file_run_id = raw.get("run_id")
    if file_run_id is not None and str(file_run_id).strip() != manifest.run_id:
        errors.append(
            f"{src}: run_id {file_run_id!r} does not match target run {manifest.run_id!r}"
        )

    ratings_raw = raw.get("ratings")
    if not isinstance(ratings_raw, list) or not ratings_raw:
        errors.append(f"{src}: 'ratings' must be a non-empty list")
        raise EvalValidationError(errors)

    valid_non_empty: set[tuple[str, str]] = {
        (rec.canonical_key, lane)
        for rec in eval_run.records
        for lane, chk in rec.lane_checks.items()
        if chk.generated
    }

    parsed: list[HumanRatingItem] = []
    seen_pairs: set[tuple[str, str]] = set()
    for idx, entry in enumerate(ratings_raw):
        ctx = f"{src}: ratings[{idx}]"
        if not isinstance(entry, Mapping):
            errors.append(f"{ctx}: must be a JSON object")
            continue

        ckey_raw = entry.get("canonical_key")
        lane_raw = entry.get("lane")
        if not isinstance(ckey_raw, str) or not ckey_raw.strip():
            errors.append(f"{ctx}: 'canonical_key' must be a non-empty string")
            ckey = ""
        else:
            ckey = ckey_raw.strip()

        if not isinstance(lane_raw, str) or not lane_raw.strip():
            errors.append(f"{ctx}: 'lane' must be a non-empty string")
            lane = ""
        else:
            lane = lane_raw.strip()

        if ckey and lane:
            pair = (ckey, lane)
            if pair in seen_pairs:
                errors.append(f"{ctx}: duplicate rating for ({ckey}, {lane})")
            else:
                seen_pairs.add(pair)
            if pair not in valid_non_empty:
                errors.append(
                    f"{ctx}: ({ckey}, {lane}) is not a non-empty generated output in run {manifest.run_id}"
                )

        scores: dict[str, int] = {}
        for dim in ("accuracy", "memorability", "added_value"):
            val = entry.get(dim)
            if isinstance(val, bool) or not isinstance(val, int) or not (1 <= val <= 5):
                errors.append(f"{ctx}: '{dim}' must be an integer 1..5, got {val!r}")
                scores[dim] = 1
            else:
                scores[dim] = val

        verdict_raw = entry.get("verdict")
        if (
            not isinstance(verdict_raw, str)
            or verdict_raw.strip().lower() not in VALID_VERDICTS
        ):
            errors.append(
                f"{ctx}: 'verdict' must be 'keep' or 'drop', got {verdict_raw!r}"
            )
            verdict = "drop"
        else:
            verdict = verdict_raw.strip().lower()

        notes_raw = entry.get("notes", "")
        if notes_raw is None:
            notes = ""
        elif isinstance(notes_raw, str):
            notes = notes_raw.strip()
        else:
            errors.append(f"{ctx}: 'notes' must be a string")
            notes = ""

        parsed.append(
            HumanRatingItem(
                canonical_key=ckey,
                lane=lane,
                accuracy=scores["accuracy"],
                memorability=scores["memorability"],
                added_value=scores["added_value"],
                verdict=verdict,
                notes=notes,
            )
        )

    if errors:
        raise EvalValidationError(errors)

    eff_rater = (
        rater.strip()
        if rater is not None and rater.strip()
        else str(raw.get("rater") or "human").strip() or "human"
    )
    saved_path = run_dir / "ratings" / "human_ratings.json"
    dataset = HumanRatingsDataset(
        schema_version=HUMAN_RATINGS_SCHEMA_VERSION,
        run_id=manifest.run_id,
        task=manifest.task,
        rater=eff_rater,
        imported_at=timestamp or _default_timestamp(),
        source_path=src.as_posix(),
        ratings=tuple(parsed),
        saved_path=saved_path,
    )
    _atomic_write_json(saved_path, dataset.to_dict(), overwrite=overwrite)
    return dataset


def load_human_ratings(path: Path) -> HumanRatingsDataset:
    """Load validated human ratings persisted under `<run_dir>/ratings/human_ratings.json`."""
    target = Path(path)
    if not target.is_file():
        raise EvalValidationError([f"Human ratings file not found: {target}"])
    raw = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise EvalValidationError([f"Invalid human ratings JSON object: {target}"])
    return HumanRatingsDataset.from_dict(raw, saved_path=target)


# ---------------------------------------------------------------------------
# Calibration Runner, Registry & Calibration Gate Enforcement (`eval calibrate`)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CalibrationRecord:
    """Persisted Calibration Gate result for one `(judge_model, judge_prompt_sha256)` pair."""

    schema_version: int
    calibration_id: str
    run_id: str
    task: str
    judge_id: str
    judge_model: str
    judge_prompt_version: str
    judge_prompt_sha256: str
    rater: str
    ratings_path: str
    timestamp: str
    metrics: CalibrationMetrics
    artifact_path: Path | None = None
    lanes: tuple[str, ...] = ()
    lane_prompt_sha256: dict[str, str] = field(default_factory=dict)

    @property
    def registry_key(self) -> str:
        return calibration_registry_key(self.judge_model, self.judge_prompt_sha256)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "calibration_id": self.calibration_id,
            "run_id": self.run_id,
            "task": self.task,
            "judge_id": self.judge_id,
            "judge_model": self.judge_model,
            "judge_prompt_version": self.judge_prompt_version,
            "judge_prompt_sha256": self.judge_prompt_sha256,
            "lanes": list(self.lanes),
            "lane_prompt_sha256": dict(self.lane_prompt_sha256),
            "rater": self.rater,
            "ratings_path": self.ratings_path,
            "timestamp": self.timestamp,
            "metrics": self.metrics.to_dict(),
            "artifact_path": (
                self.artifact_path.as_posix()
                if self.artifact_path is not None
                else None
            ),
        }

    @classmethod
    def from_dict(
        cls, data: Mapping[str, Any], *, artifact_path: Path | None = None
    ) -> CalibrationRecord:
        raw_path = data.get("artifact_path")
        resolved_path = (
            artifact_path
            if artifact_path is not None
            else (Path(raw_path) if isinstance(raw_path, str) and raw_path else None)
        )
        raw_lane_shas = data.get("lane_prompt_sha256")
        lane_shas = (
            {str(k): str(v) for k, v in raw_lane_shas.items()}
            if isinstance(raw_lane_shas, Mapping)
            else {}
        )
        return cls(
            schema_version=int(data.get("schema_version", CALIBRATION_SCHEMA_VERSION)),
            calibration_id=str(data["calibration_id"]),
            run_id=str(data["run_id"]),
            task=str(data["task"]),
            judge_id=str(data["judge_id"]),
            judge_model=str(data["judge_model"]),
            judge_prompt_version=str(data["judge_prompt_version"]),
            judge_prompt_sha256=str(data["judge_prompt_sha256"]),
            rater=str(data.get("rater", "human")),
            ratings_path=str(data.get("ratings_path", "")),
            timestamp=str(data["timestamp"]),
            metrics=CalibrationMetrics.from_dict(data["metrics"]),
            artifact_path=resolved_path,
            lanes=tuple(str(x) for x in (data.get("lanes") or ())),
            lane_prompt_sha256=lane_shas,
        )


@dataclass(frozen=True)
class CalibrationRunResult:
    """Outcome of running `eval calibrate` against a single Cross-Model Judge or Judge Panel."""

    run_id: str
    task: str
    judge_id: str
    judge_prompt_version: str
    judge_prompt_sha256: str
    records: tuple[CalibrationRecord, ...]
    all_passed: bool


@dataclass(frozen=True)
class JudgeCalibrationCheck:
    """Calibration Gate check outcome for a persisted Cross-Model Judge or Judge Panel artifact."""

    judge_id: str
    judge_models: tuple[str, ...]
    judge_prompt_version: str
    judge_prompt_sha256: str
    calibrated: bool
    records_by_model: dict[str, CalibrationRecord | None]
    uncalibrated_models: tuple[str, ...]
    failed_models: tuple[str, ...]
    self_judge_used: bool = False


def calibration_registry_key(judge_model: str, judge_prompt_sha256: str) -> str:
    """Canonical registry lookup key for a `(judge_model, judge_prompt_sha256)` pair."""
    return f"{judge_model.strip().lower()}::{judge_prompt_sha256.strip().lower()}"


def calibration_registry_path(eval_dir: Path = DEFAULT_EVAL_DIR) -> Path:
    """Return path to the central local Calibration Gate registry under `eval_dir`."""
    return Path(eval_dir) / "calibrations" / "registry.json"


def load_calibration_registry(
    eval_dir: Path = DEFAULT_EVAL_DIR,
) -> list[CalibrationRecord]:
    """Load all recorded `(judge_model, judge_prompt)` Calibration Gate entries (newest first)."""
    reg_path = calibration_registry_path(eval_dir)
    if not reg_path.is_file():
        return []
    raw = json.loads(reg_path.read_text(encoding="utf-8"))
    entries = raw.get("entries") if isinstance(raw, Mapping) else None
    if not isinstance(entries, Mapping):
        return []
    records = [
        CalibrationRecord.from_dict(entry)
        for entry in entries.values()
        if isinstance(entry, Mapping)
    ]
    records.sort(key=lambda r: (r.timestamp, r.calibration_id), reverse=True)
    return records


def get_calibration_record(
    judge_model: str,
    judge_prompt_sha256: str,
    *,
    eval_dir: Path = DEFAULT_EVAL_DIR,
) -> CalibrationRecord | None:
    """Look up the latest Calibration Gate record for `(judge_model, judge_prompt_sha256)`."""
    reg_path = calibration_registry_path(eval_dir)
    if not reg_path.is_file():
        return None
    raw = json.loads(reg_path.read_text(encoding="utf-8"))
    entries = raw.get("entries") if isinstance(raw, Mapping) else None
    if not isinstance(entries, Mapping):
        return None
    key = calibration_registry_key(judge_model, judge_prompt_sha256)
    entry = entries.get(key)
    if not isinstance(entry, Mapping):
        return None
    return CalibrationRecord.from_dict(entry)


def _upsert_calibration_registry(
    records: Sequence[CalibrationRecord],
    *,
    eval_dir: Path = DEFAULT_EVAL_DIR,
) -> Path:
    reg_path = calibration_registry_path(eval_dir)
    existing_entries: dict[str, Any] = {}
    if reg_path.is_file():
        raw = json.loads(reg_path.read_text(encoding="utf-8"))
        if isinstance(raw, Mapping) and isinstance(raw.get("entries"), Mapping):
            existing_entries = dict(raw["entries"])

    for rec in records:
        existing_entries[rec.registry_key] = rec.to_dict()

    payload = {
        "schema_version": CALIBRATION_SCHEMA_VERSION,
        "updated_at": _default_timestamp(),
        "entries": existing_entries,
    }
    _atomic_write_json(reg_path, payload, overwrite=True)
    return reg_path


def _best_lane_calibration_match(
    model_records: Sequence[CalibrationRecord],
    lane: str,
    expected_sha: str,
) -> CalibrationRecord | None:
    """Return the most recent calibration record for `lane` matching `expected_sha`."""
    exp_norm = expected_sha.strip().lower()
    matches = [
        rec
        for rec in model_records
        if rec.judge_prompt_sha256.strip().lower() == exp_norm
        or rec.lane_prompt_sha256.get(lane, "").strip().lower() == exp_norm
    ]
    if not matches:
        return None
    matches.sort(
        key=lambda r: (
            r.timestamp,
            r.judge_prompt_sha256.strip().lower() == exp_norm,
            r.calibration_id,
        ),
        reverse=True,
    )
    return matches[0]


def _resolve_model_calibration(
    model: str,
    judge_prompt_sha256: str,
    *,
    lane_prompt_sha256: Mapping[str, str] | None = None,
    eval_dir: Path = DEFAULT_EVAL_DIR,
    registry_records: Sequence[CalibrationRecord] | None = None,
) -> tuple[str, CalibrationRecord | None]:
    """Resolve calibration status for one `model` as `("passed" | "failed" | "uncalibrated", record)`.

    Checks exact `(judge_model, judge_prompt_sha256)` first. When `lane_prompt_sha256`
    is provided, also verifies that no constituent lane has a strictly newer failing
    Calibration Gate record, and when no exact bundle entry exists verifies that every
    requested lane has a passing Calibration Gate record matching that exact lane prompt
    SHA-256 (supporting both calibrated 3-lane subsets like `--lanes gender` and
    composition of separate single-lane calibrations).
    """
    all_records = (
        list(registry_records)
        if registry_records is not None
        else load_calibration_registry(eval_dir=eval_dir)
    )
    model_norm = model.strip().lower()
    sha_norm = judge_prompt_sha256.strip().lower()
    model_records = [
        rec for rec in all_records if rec.judge_model.strip().lower() == model_norm
    ]
    if not model_records:
        return "uncalibrated", None

    exact = next(
        (
            rec
            for rec in model_records
            if rec.judge_prompt_sha256.strip().lower() == sha_norm
        ),
        None,
    )
    if exact is not None:
        exact_covers_lanes = True
        if lane_prompt_sha256:
            if exact.lane_prompt_sha256:
                exact_covers_lanes = all(
                    exact.lane_prompt_sha256.get(lane, "").strip().lower()
                    == expected_sha.strip().lower()
                    for lane, expected_sha in lane_prompt_sha256.items()
                )
            elif any(
                _canonical_hook_lane(exact.task, lane) is not None
                for lane in lane_prompt_sha256
            ):
                exact_covers_lanes = False

        if exact_covers_lanes:
            if not exact.metrics.passed:
                return "failed", exact
            if lane_prompt_sha256:
                for lane, expected_sha in lane_prompt_sha256.items():
                    newest = _best_lane_calibration_match(
                        model_records, lane, expected_sha
                    )
                    if (
                        newest is not None
                        and newest.timestamp > exact.timestamp
                        and not newest.metrics.passed
                    ):
                        return "failed", newest
            return "passed", exact

    if not lane_prompt_sha256:
        return "uncalibrated", None

    matched_records: list[CalibrationRecord] = []
    failed_records: list[CalibrationRecord] = []
    missing_lane = False

    for lane, expected_sha in lane_prompt_sha256.items():
        best = _best_lane_calibration_match(model_records, lane, expected_sha)
        if best is None:
            missing_lane = True
            continue
        matched_records.append(best)
        if not best.metrics.passed:
            failed_records.append(best)

    if failed_records:
        return "failed", failed_records[0]
    if missing_lane or not matched_records:
        return "uncalibrated", None

    matched_records.sort(key=lambda r: (r.timestamp, r.calibration_id), reverse=True)
    return "passed", matched_records[0]


def check_judge_models_calibration(
    judge_models: Sequence[str],
    *,
    task: str = "memory_hooks",
    lanes: Sequence[str] | None = None,
    judge_prompt_sha256: str | None = None,
    lane_prompt_sha256: Mapping[str, str] | None = None,
    custom_system_prompt: str | None = None,
    judge_id: str = "",
    judge_prompt_version: str = "",
    self_judge_used: bool = False,
    eval_dir: Path = DEFAULT_EVAL_DIR,
) -> JudgeCalibrationCheck:
    """Check whether every model in `judge_models` passed the Calibration Gate for the target lanes/prompt."""
    models = tuple(str(m).strip() for m in judge_models if str(m).strip())
    eff_lane_shas: dict[str, str]
    if lane_prompt_sha256 is not None:
        eff_lane_shas = {str(k): str(v) for k, v in lane_prompt_sha256.items()}
    elif judge_prompt_sha256 is None and lanes:
        eff_lane_shas = compute_lane_judge_prompt_sha256s(
            task, lanes, custom_system_prompt=custom_system_prompt
        )
    else:
        eff_lane_shas = {}

    eff_prompt_sha = (
        judge_prompt_sha256
        if judge_prompt_sha256 is not None
        else compute_judge_prompt_sha256_for_lanes(
            task, lanes, custom_system_prompt=custom_system_prompt
        )
    )
    eff_prompt_version = judge_prompt_version
    if not eff_prompt_version:
        has_canonical = custom_system_prompt is None and any(
            _canonical_hook_lane(task, ln) is not None for ln in (lanes or ())
        )
        eff_prompt_version = (
            DEFAULT_LANE_AWARE_JUDGE_PROMPT_VERSIONS.get(task, f"{task}_judge_v2_lanes")
            if has_canonical
            else DEFAULT_JUDGE_PROMPT_VERSIONS.get(task, f"{task}_judge_v1")
        )

    registry_records = load_calibration_registry(eval_dir=eval_dir)
    records_by_model: dict[str, CalibrationRecord | None] = {}
    uncalibrated: list[str] = []
    failed: list[str] = []

    for model in models:
        status, rec = _resolve_model_calibration(
            model,
            eff_prompt_sha,
            lane_prompt_sha256=eff_lane_shas,
            eval_dir=eval_dir,
            registry_records=registry_records,
        )
        records_by_model[model] = rec
        if status == "uncalibrated":
            uncalibrated.append(model)
        elif status == "failed":
            failed.append(model)

    calibrated = (
        bool(models) and not self_judge_used and not uncalibrated and not failed
    )
    return JudgeCalibrationCheck(
        judge_id=judge_id,
        judge_models=models,
        judge_prompt_version=eff_prompt_version,
        judge_prompt_sha256=eff_prompt_sha,
        calibrated=calibrated,
        records_by_model=records_by_model,
        uncalibrated_models=tuple(uncalibrated),
        failed_models=tuple(failed),
        self_judge_used=self_judge_used,
    )


def require_calibrated_judge_models(
    judge_models: Sequence[str],
    *,
    task: str = "memory_hooks",
    lanes: Sequence[str] | None = None,
    judge_prompt_sha256: str | None = None,
    lane_prompt_sha256: Mapping[str, str] | None = None,
    custom_system_prompt: str | None = None,
    generator_model: str | None = None,
    allow_self_judge: bool = False,
    eval_dir: Path = DEFAULT_EVAL_DIR,
) -> JudgeCalibrationCheck:
    """Enforce self-judge blocking and Calibration Gate for a Cross-Model Judge or Judge Panel."""
    models = _normalize_judge_models(judge_models)
    self_judge_used = False
    if generator_model is not None:
        self_judge_used = assert_not_self_judge(
            models, generator_model, allow_self_judge=allow_self_judge
        )
        if self_judge_used:
            raise UncalibratedJudgeError(
                f"Same-model self-judging (--allow-self-judge) against generator '{generator_model}' "
                "is ineligible for automated gating or baseline promotion (ADR-0003). "
                "Use a distinct calibrated Cross-Model Judge or Judge Panel."
            )

    check = check_judge_models_calibration(
        models,
        task=task,
        lanes=lanes,
        judge_prompt_sha256=judge_prompt_sha256,
        lane_prompt_sha256=lane_prompt_sha256,
        custom_system_prompt=custom_system_prompt,
        self_judge_used=self_judge_used,
        eval_dir=eval_dir,
    )
    if not check.calibrated:
        parts: list[str] = []
        if check.uncalibrated_models:
            parts.append(
                f"uncalibrated model(s): {', '.join(check.uncalibrated_models)}"
            )
        if check.failed_models:
            parts.append(f"failed Calibration Gate: {', '.join(check.failed_models)}")
        detail = "; ".join(parts) or "no judge models recorded"
        raise UncalibratedJudgeError(
            f"Calibration Gate not satisfied for judge model(s) {', '.join(models)} "
            f"(prompt={check.judge_prompt_version}, sha256={check.judge_prompt_sha256[:12]}): "
            f"{detail}. Rate outputs with `anki-german eval rate` and pass "
            "`anki-german eval calibrate` before using this judge for automated gating or promotion."
        )
    return check


def check_judge_artifact_calibration(
    judge_result: JudgeRunResult,
    *,
    eval_dir: Path = DEFAULT_EVAL_DIR,
) -> JudgeCalibrationCheck:
    """Check whether every judge model in `judge_result` passed the Calibration Gate for its prompt."""
    return check_judge_models_calibration(
        judge_result.judge_models,
        task=judge_result.task,
        lanes=judge_result.lanes,
        judge_prompt_sha256=judge_result.judge_prompt_sha256,
        lane_prompt_sha256=judge_result.lane_prompt_sha256,
        judge_id=judge_result.judge_id,
        judge_prompt_version=judge_result.judge_prompt_version,
        self_judge_used=judge_result.self_judge_used,
        eval_dir=eval_dir,
    )


def require_calibrated_judge(
    judge_result: JudgeRunResult,
    *,
    eval_dir: Path = DEFAULT_EVAL_DIR,
) -> JudgeCalibrationCheck:
    """Enforce the Calibration Gate before allowing a judge artifact to drive automated gates."""
    if judge_result.self_judge_used:
        raise UncalibratedJudgeError(
            f"Judge artifact '{judge_result.judge_id}' was scored with same-model "
            f"self-judging (--allow-self-judge) against generator '{judge_result.generator_model}' "
            "and is ineligible for automated gating or baseline promotion (ADR-0003). "
            "Re-judge with a distinct calibrated Cross-Model Judge or Judge Panel."
        )
    check = check_judge_artifact_calibration(judge_result, eval_dir=eval_dir)
    if not check.calibrated:
        parts: list[str] = []
        if check.uncalibrated_models:
            parts.append(
                f"uncalibrated model(s): {', '.join(check.uncalibrated_models)}"
            )
        if check.failed_models:
            parts.append(f"failed Calibration Gate: {', '.join(check.failed_models)}")
        detail = "; ".join(parts) or "no judge models recorded"
        raise UncalibratedJudgeError(
            f"Calibration Gate not satisfied for judge '{judge_result.judge_id}' "
            f"(prompt={judge_result.judge_prompt_version}, sha256={judge_result.judge_prompt_sha256[:12]}): "
            f"{detail}. Rate outputs with `anki-german eval rate` and pass "
            "`anki-german eval calibrate` before using this judge for automated gating or promotion."
        )
    return check


def _generate_calibration_id(
    *,
    timestamp: str,
    judge_id: str,
    judge_model: str,
    prompt_sha256: str,
) -> str:
    ts_slug = re.sub(r"[^0-9TZ]", "", timestamp)
    judge_slug = re.sub(r"[^A-Za-z0-9]+", "-", judge_id.lower()).strip("-")[:18] or "j"
    model_slug = (
        re.sub(r"[^A-Za-z0-9]+", "-", judge_model.lower()).strip("-")[:20] or "judge"
    )
    return f"{ts_slug}_{judge_slug}_{model_slug}_{prompt_sha256[:8]}"


def _allocate_unique_calibration_path(
    calibrations_dir: Path, base_id: str
) -> tuple[str, Path]:
    candidate_id = base_id
    candidate_path = calibrations_dir / f"{candidate_id}.json"
    suffix = 2
    while candidate_path.exists():
        candidate_id = f"{base_id}-{suffix}"
        candidate_path = calibrations_dir / f"{candidate_id}.json"
        suffix += 1
    return candidate_id, candidate_path


def calibrate_judge_run(
    run_ref: str | Path,
    *,
    judge_id: str | None = None,
    ratings_path: Path | None = None,
    eval_dir: Path = DEFAULT_EVAL_DIR,
    task: str | None = None,
    timestamp: str | None = None,
) -> CalibrationRunResult:
    """Compute judge-vs-human agreement & rank correlation and record Calibration Gate pass/fail."""
    run_dir = resolve_eval_run_dir(run_ref, eval_dir=eval_dir, task=task)
    eval_run = load_eval_run(run_dir)
    manifest = eval_run.manifest

    if judge_id is not None:
        safe_jid = _validate_artifact_id(judge_id, label="judge_id")
        judge_res = load_judge_run(run_dir / "judges" / f"{safe_jid}.json")
    else:
        available_judges = list_judge_runs(run_dir)
        if not available_judges:
            raise EvalValidationError(
                [
                    (
                        f"No judge artifacts found in run {manifest.run_id}; "
                        "run `anki-german eval judge` first"
                    )
                ]
            )
        judge_res = available_judges[0]

    target_ratings_path = (
        Path(ratings_path)
        if ratings_path is not None
        else run_dir / "ratings" / "human_ratings.json"
    )
    if not target_ratings_path.is_file():
        raise EvalValidationError(
            [
                (
                    f"Human ratings file not found: {target_ratings_path}. "
                    "Generate a sheet and import ratings with `anki-german eval rate` first."
                )
            ]
        )
    human_dataset = load_human_ratings(target_ratings_path)
    if human_dataset.run_id != manifest.run_id:
        raise EvalValidationError(
            [
                (
                    f"Human ratings file {target_ratings_path} belongs to run "
                    f"{human_dataset.run_id!r}, not {manifest.run_id!r}"
                )
            ]
        )

    human_by_pair = {(r.canonical_key, r.lane): r for r in human_dataset.ratings}
    ts = timestamp or _default_timestamp()

    cal_records: list[CalibrationRecord] = []
    for model in judge_res.judge_models:
        pairs: list[CalibrationPair] = []
        for item in judge_res.items:
            h_rating = human_by_pair.get((item.canonical_key, item.lane))
            if h_rating is None:
                continue
            j_score = item.per_judge.get(model)
            if j_score is None or not j_score.valid:
                continue
            assert (
                j_score.accuracy is not None
                and j_score.memorability is not None
                and j_score.added_value is not None
                and j_score.verdict is not None
            )
            pairs.append(
                CalibrationPair(
                    canonical_key=item.canonical_key,
                    lane=item.lane,
                    judge_accuracy=j_score.accuracy,
                    judge_memorability=j_score.memorability,
                    judge_added_value=j_score.added_value,
                    judge_verdict=j_score.verdict,
                    human_accuracy=h_rating.accuracy,
                    human_memorability=h_rating.memorability,
                    human_added_value=h_rating.added_value,
                    human_verdict=h_rating.verdict,
                )
            )

        if not pairs:
            raise EvalValidationError(
                [
                    (
                        f"No overlapping valid judge scores and human ratings found for "
                        f"judge model {model!r} in run {manifest.run_id}"
                    )
                ]
            )

        metrics = compute_calibration_metrics(pairs)
        rated_lanes = tuple(sorted({p.lane for p in pairs}))
        if judge_res.lane_prompt_sha256:
            rated_lane_shas = {
                ln: judge_res.lane_prompt_sha256[ln]
                for ln in rated_lanes
                if ln in judge_res.lane_prompt_sha256
            }
        elif len(judge_res.lanes) == 1 and rated_lanes == judge_res.lanes:
            rated_lane_shas = {judge_res.lanes[0]: judge_res.judge_prompt_sha256}
        else:
            rated_lane_shas = {}

        uses_lane_aware_prompts = any(
            _canonical_hook_lane(manifest.task, ln) is not None
            for ln in judge_res.lanes
        )
        rec_prompt_sha = (
            _bundle_lane_prompt_sha256(rated_lane_shas)
            if (uses_lane_aware_prompts and rated_lane_shas)
            else judge_res.judge_prompt_sha256
        )
        base_cal_id = _generate_calibration_id(
            timestamp=ts,
            judge_id=judge_res.judge_id,
            judge_model=model,
            prompt_sha256=rec_prompt_sha,
        )
        cal_id, cal_artifact = _allocate_unique_calibration_path(
            run_dir / "calibrations", base_cal_id
        )
        rec = CalibrationRecord(
            schema_version=CALIBRATION_SCHEMA_VERSION,
            calibration_id=cal_id,
            run_id=manifest.run_id,
            task=manifest.task,
            judge_id=judge_res.judge_id,
            judge_model=model,
            judge_prompt_version=judge_res.judge_prompt_version,
            judge_prompt_sha256=rec_prompt_sha,
            rater=human_dataset.rater,
            ratings_path=target_ratings_path.as_posix(),
            timestamp=ts,
            metrics=metrics,
            artifact_path=cal_artifact,
            lanes=rated_lanes,
            lane_prompt_sha256=rated_lane_shas,
        )
        _atomic_write_json(cal_artifact, rec.to_dict(), overwrite=False)
        cal_records.append(rec)

    _upsert_calibration_registry(cal_records, eval_dir=eval_dir)
    unique_prompt_shas = {r.judge_prompt_sha256 for r in cal_records}
    run_prompt_sha = (
        next(iter(unique_prompt_shas))
        if len(unique_prompt_shas) == 1
        else judge_res.judge_prompt_sha256
    )
    return CalibrationRunResult(
        run_id=manifest.run_id,
        task=manifest.task,
        judge_id=judge_res.judge_id,
        judge_prompt_version=judge_res.judge_prompt_version,
        judge_prompt_sha256=run_prompt_sha,
        records=tuple(cal_records),
        all_passed=all(r.metrics.passed for r in cal_records),
    )


# ---------------------------------------------------------------------------
# Rich Renderers for Layer 2 Commands
# ---------------------------------------------------------------------------


def _fmt_opt_float(val: float | None, decimals: int = 2) -> str:
    if val is None:
        return "n/a"
    return f"{val:.{decimals}f}"


def _fmt_opt_pct(val: float | None) -> str:
    if val is None:
        return "n/a"
    return f"{val * 100:.1f}%"


def render_judge_run_summary(
    console: Any,
    result: JudgeRunResult,
    *,
    calibration: JudgeCalibrationCheck | None = None,
) -> None:
    """Render a concise Rich summary for `anki-german eval judge`."""
    from rich.table import Table

    label = "Judge Panel" if result.mode == "panel" else "Cross-Model Judge"
    console.print(
        f"[green]Saved {label} artifact:[/green] {result.artifact_path} "
        f"(run={result.run_id}, models={', '.join(result.judge_models)}, "
        f"judged={len(result.items)}, skipped_empty={result.skipped_empty_count})"
    )
    console.print(
        f"  Judge prompt: {result.judge_prompt_version} "
        f"(sha256={result.judge_prompt_sha256[:12]}) | "
        f"temp={result.judge_temperature}"
    )
    if result.self_judge_used:
        console.print(
            "  [yellow]WARNING: --allow-self-judge override used "
            f"(judge matched generator {result.generator_model}); "
            "ineligible for automated gating or baseline promotion.[/yellow]"
        )

    if calibration is not None:
        if calibration.self_judge_used:
            console.print(
                "  Calibration Gate: [red]SELF-JUDGED / NON-PROMOTABLE "
                "(re-judge with a distinct Cross-Model Judge or Judge Panel)[/red]"
            )
        elif calibration.calibrated:
            console.print("  Calibration Gate: [green]CALIBRATED (Gate PASSED)[/green]")
        else:
            console.print(
                "  Calibration Gate: [red]UNCALIBRATED (cannot satisfy automated gating checks)[/red]"
            )

    table = Table(title=f"Layer 2 {label} Scores ({result.judge_id})")
    table.add_column("Slice")
    table.add_column("Items", justify="right")
    table.add_column("Accuracy", justify="right")
    table.add_column("Memorability", justify="right")
    table.add_column("Added Value", justify="right")
    table.add_column("Composite", justify="right")
    table.add_column("Keep Rate", justify="right")
    table.add_column("Tie-Break", justify="right")

    def _add_row(name: str, sl: JudgeSliceMetrics) -> None:
        table.add_row(
            name,
            str(sl.item_count),
            _fmt_opt_float(sl.mean_accuracy),
            _fmt_opt_float(sl.mean_memorability),
            _fmt_opt_float(sl.mean_added_value),
            _fmt_opt_float(sl.mean_composite),
            _fmt_opt_pct(sl.keep_rate),
            str(sl.tie_break_count),
        )

    _add_row("overall", result.summary.overall)
    for model_name, m_slice in result.summary.by_model.items():
        _add_row(f"model:{model_name}", m_slice)
    for lane_name, l_slice in result.summary.by_lane.items():
        _add_row(f"lane:{lane_name}", l_slice)
    for stratum_name, s_slice in result.summary.by_stratum.items():
        _add_row(f"stratum:{stratum_name}", s_slice)
    console.print(table)

    if result.tie_break_items:
        console.print(
            f"[yellow]Flagged {len(result.tie_break_items)} item(s) for human tie-break:[/yellow]"
        )
        for item in result.tie_break_items[:15]:
            console.print(
                f"  - {item.canonical_key} ({item.lane}): "
                f"{', '.join(item.disagreement_reasons)}"
            )


def render_human_ratings_summary(console: Any, dataset: HumanRatingsDataset) -> None:
    """Render a concise Rich summary after importing human ratings JSON."""
    console.print(
        f"[green]Imported {len(dataset.ratings)} human rating(s)[/green] "
        f"for run '{dataset.run_id}' (rater={dataset.rater}) -> {dataset.saved_path}"
    )
    console.print(
        f"  Keep={dataset.keep_count}, Drop={dataset.drop_count} | "
        f"Accuracy={_fmt_opt_float(dataset.mean_accuracy)}, "
        f"Memorability={_fmt_opt_float(dataset.mean_memorability)}, "
        f"Added Value={_fmt_opt_float(dataset.mean_added_value)}, "
        f"Composite={_fmt_opt_float(dataset.mean_composite)}"
    )
    console.print(
        f"  Next step: run `anki-german eval calibrate {dataset.run_id}` to evaluate the Calibration Gate."
    )


def render_calibration_summary(console: Any, result: CalibrationRunResult) -> None:
    """Render a concise Rich Calibration Gate report for `anki-german eval calibrate`."""
    from rich.table import Table

    table = Table(
        title=f"Calibration Gate Results (run={result.run_id}, judge={result.judge_id})"
    )
    table.add_column("Judge Model")
    table.add_column("Prompt")
    table.add_column("N", justify="right")
    table.add_column("Agreement", justify="right")
    table.add_column("Cohen's Kappa", justify="right")
    table.add_column("Spearman rho", justify="right")
    table.add_column("Gate")

    for rec in result.records:
        m = rec.metrics
        gate_badge = "[green]PASSED[/green]" if m.passed else "[red]FAILED[/red]"
        table.add_row(
            rec.judge_model,
            f"{rec.judge_prompt_version} ({rec.judge_prompt_sha256[:8]})",
            str(m.sample_size),
            _fmt_opt_pct(m.percent_agreement),
            _fmt_opt_float(m.cohens_kappa, 3),
            _fmt_opt_float(m.spearman_rho, 3),
            gate_badge,
        )
    console.print(table)

    for rec in result.records:
        for warn in rec.metrics.warnings:
            console.print(f"  [yellow]WARN ({rec.judge_model}): {warn}[/yellow]")
        for reason in rec.metrics.failure_reasons:
            console.print(f"  [red]FAIL ({rec.judge_model}): {reason}[/red]")

    if result.all_passed:
        console.print(
            "[green]Calibration Gate PASSED: judge pair(s) recorded and eligible for automated gating.[/green]"
        )
    else:
        console.print(
            "[red]Calibration Gate FAILED: uncalibrated/failed judge cannot drive automated pruning or promotion.[/red]"
        )
