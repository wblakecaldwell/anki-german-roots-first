"""Task- and lane-agnostic local evaluation engine, frozen manifests, and Layer 1 deterministic checks (ADR-0003)."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from anki_german.enrich import (
    LLMRunner,
    count_sentences,
    resolve_etymology_context,
    verify_classroom_safe,
    verify_us_english,
)
from anki_german.mnemonics import (
    HOOK_LANES,
    DeckTriageContext,
    build_deck_triage_context,
    build_lane_system_prompt,
    build_lane_user_prompt,
    check_cross_lane_overlap,
    check_gender_article_consistency,
    check_no_fabricated_etymology,
    compute_lanes_prompt_sha256,
    generate_lane_hook,
    is_boilerplate_opener,
    triage_card_for_lane,
)
from anki_german.mnemonics import LengthBounds as _LengthBounds
from anki_german.mnemonics import LLMChatRunner as _LLMChatRunner
from anki_german.regenerate import card_to_planned_item
from anki_german.store import (
    DEFAULT_CARDS_DIR,
    DEFAULT_ORDER_PATH,
    Card,
    load_cards,
    load_order,
    validate_no_raw_html,
    validate_plain_text_no_markdown,
)
from anki_german.wiktionary import WiktionaryIndex

GOLDEN_SET_SCHEMA_VERSION = 1
EVAL_RUN_SCHEMA_VERSION = 1
FULL_DECK_CARD_COUNT = 5141

DEFAULT_EVAL_DIR = Path("data/eval")
DEFAULT_BASELINES_DIR = Path("evals/baselines")

VALID_EXPECTATIONS: frozenset[str] = frozenset(
    {"must_skip", "must_generate", "optional"}
)
ALLOWED_GOLDEN_ITEM_FIELDS: frozenset[str] = frozenset(
    {"canonical_key", "stratum", "expect", "lane_expects", "notes"}
)
FORBIDDEN_GOLDEN_PROSE_FIELDS: frozenset[str] = frozenset(
    {
        "definition",
        "example",
        "example_de",
        "example_en",
        "story",
        "story_source",
        "mnemonic",
        "hook_vivid",
        "hook_gender",
        "parts",
        "ipa",
        "morphology",
    }
)

_YAML_SAFE_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


class EvalError(Exception):
    """Base error for local evaluation engine operations."""


class EvalValidationError(EvalError):
    """Raised when a Golden Set, baseline, or eval configuration fails validation."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = list(errors)
        preview = "; ".join(self.errors[:5])
        suffix = f" (+{len(self.errors) - 5} more)" if len(self.errors) > 5 else ""
        super().__init__(
            f"Eval validation failed ({len(self.errors)} error(s)): {preview}{suffix}"
        )


class ImmutableRunExistsError(EvalError):
    """Raised when attempting to write to an eval run folder that already exists."""


@dataclass(frozen=True)
class GoldenSetItem:
    """Single Golden Set reference pointing strictly to Card Source via canonical_key."""

    canonical_key: str
    stratum: str
    expect: str
    notes: str = ""
    lane_expects: dict[str, str] = field(default_factory=dict)

    def expect_for_lane(self, lane: str) -> str:
        """Return the effective expectation for `lane` (per-lane override or default)."""
        return self.lane_expects.get(lane, self.expect)


@dataclass(frozen=True)
class GoldenSet:
    """Loaded, validated Golden Set along with its file path and SHA-256 fingerprint."""

    schema_version: int
    task: str
    name: str
    description: str
    path: Path
    sha256: str
    items: tuple[GoldenSetItem, ...]


@dataclass(frozen=True)
class ResolvedEvalItem:
    """Golden Set entry resolved live against Card Source, Deck Order, and optional Wiktionary."""

    golden: GoldenSetItem
    card: Card
    position: int | None
    freq_rank: int | None
    origin: str | None
    etymology_context: str
    wiktionary_glosses: tuple[str, ...]


def load_golden_set(path: Path) -> GoldenSet:
    """Load, validate, and SHA-256-fingerprint a Golden Set YAML file."""
    target = Path(path)
    raw_bytes = target.read_bytes()
    digest = hashlib.sha256(raw_bytes).hexdigest()
    raw = yaml.load(raw_bytes.decode("utf-8"), Loader=_YAML_SAFE_LOADER)
    if not isinstance(raw, Mapping):
        raise EvalValidationError(
            [f"{target}: top-level YAML document must be a mapping"]
        )

    errors: list[str] = []
    schema_version = raw.get("schema_version")
    if schema_version != GOLDEN_SET_SCHEMA_VERSION:
        errors.append(
            f"{target}: unsupported schema_version {schema_version!r} "
            f"(expected {GOLDEN_SET_SCHEMA_VERSION})"
        )

    task = raw.get("task")
    if not isinstance(task, str) or not task.strip():
        errors.append(f"{target}: 'task' must be a non-empty string")
        task = ""
    else:
        task = task.strip()

    name_raw = raw.get("name")
    if name_raw is None:
        name = target.stem
    elif isinstance(name_raw, str) and name_raw.strip():
        name = name_raw.strip()
    else:
        errors.append(f"{target}: 'name' must be a non-empty string when provided")
        name = target.stem

    desc_raw = raw.get("description", "")
    if not isinstance(desc_raw, str):
        errors.append(f"{target}: 'description' must be a string")
        description = ""
    else:
        description = desc_raw.strip()

    items_raw = raw.get("items")
    if not isinstance(items_raw, list) or not items_raw:
        errors.append(f"{target}: 'items' must be a non-empty list")
        raise EvalValidationError(errors)

    parsed_items: list[GoldenSetItem] = []
    seen_keys: set[str] = set()
    for idx, entry in enumerate(items_raw):
        ctx = f"{target}: items[{idx}]"
        if not isinstance(entry, Mapping):
            errors.append(f"{ctx}: must be a mapping")
            continue

        for forbidden in sorted(FORBIDDEN_GOLDEN_PROSE_FIELDS):
            if forbidden in entry:
                errors.append(
                    f"{ctx}: forbidden duplicated Card Source field {forbidden!r} "
                    "(Golden Set entries must reference Card Source strictly by canonical_key)"
                )

        unknown_fields = sorted(
            str(k)
            for k in entry
            if k not in ALLOWED_GOLDEN_ITEM_FIELDS
            and k not in FORBIDDEN_GOLDEN_PROSE_FIELDS
        )
        for unknown in unknown_fields:
            errors.append(
                f"{ctx}: unexpected Golden Set field {unknown!r}; "
                f"allowed fields are {sorted(ALLOWED_GOLDEN_ITEM_FIELDS)}"
            )

        ckey = entry.get("canonical_key")
        if not isinstance(ckey, str) or not ckey.strip():
            errors.append(f"{ctx}: 'canonical_key' must be a non-empty string")
            continue
        ckey = ckey.strip()
        if ckey in seen_keys:
            errors.append(f"{ctx}: Duplicate canonical_key {ckey!r}")
            continue
        seen_keys.add(ckey)

        stratum = entry.get("stratum")
        if not isinstance(stratum, str) or not stratum.strip():
            errors.append(f"{ctx} ({ckey}): 'stratum' must be a non-empty string")
            stratum = ""
        else:
            stratum = stratum.strip()

        expect = entry.get("expect")
        if not isinstance(expect, str) or expect not in VALID_EXPECTATIONS:
            errors.append(
                f"{ctx} ({ckey}): invalid 'expect' {expect!r}; "
                f"expected one of {sorted(VALID_EXPECTATIONS)}"
            )
            expect = "optional"

        notes_raw = entry.get("notes", "")
        if not isinstance(notes_raw, str):
            errors.append(f"{ctx} ({ckey}): 'notes' must be a string")
            notes = ""
        else:
            notes = notes_raw.strip()

        lane_expects_raw = entry.get("lane_expects")
        lane_expects: dict[str, str] = {}
        if lane_expects_raw is not None:
            if not isinstance(lane_expects_raw, Mapping):
                errors.append(f"{ctx} ({ckey}): 'lane_expects' must be a mapping")
            else:
                for lane_name, lane_exp in lane_expects_raw.items():
                    if not isinstance(lane_name, str) or not lane_name.strip():
                        errors.append(
                            f"{ctx} ({ckey}): lane_expects key must be a non-empty string"
                        )
                        continue
                    if (
                        not isinstance(lane_exp, str)
                        or lane_exp not in VALID_EXPECTATIONS
                    ):
                        errors.append(
                            f"{ctx} ({ckey}): invalid lane_expects[{lane_name!r}]={lane_exp!r}; "
                            f"expected one of {sorted(VALID_EXPECTATIONS)}"
                        )
                        continue
                    lane_expects[lane_name.strip()] = lane_exp

        parsed_items.append(
            GoldenSetItem(
                canonical_key=ckey,
                stratum=stratum,
                expect=expect,
                notes=notes,
                lane_expects=lane_expects,
            )
        )

    if errors:
        raise EvalValidationError(errors)

    return GoldenSet(
        schema_version=GOLDEN_SET_SCHEMA_VERSION,
        task=task,
        name=name,
        description=description,
        path=target,
        sha256=digest,
        items=tuple(parsed_items),
    )


def validate_golden_set_balance(
    golden_set: GoldenSet,
    *,
    required_strata: Sequence[str] | set[str] | frozenset[str] | None = None,
    min_per_stratum: int = 1,
    max_per_stratum: int | None = None,
    min_total: int | None = None,
    max_total: int | None = None,
    require_notes: bool = False,
) -> dict[str, int]:
    """Validate Golden Set stratum presence, per-stratum quotas, total size, and notes."""
    counts: dict[str, int] = {}
    for item in golden_set.items:
        counts[item.stratum] = counts.get(item.stratum, 0) + 1

    errors: list[str] = []
    total = len(golden_set.items)
    if min_total is not None and total < min_total:
        errors.append(
            f"{golden_set.path}: total item count {total} is below minimum {min_total}"
        )
    if max_total is not None and total > max_total:
        errors.append(
            f"{golden_set.path}: total item count {total} exceeds maximum {max_total}"
        )

    if required_strata is not None:
        required_set = set(required_strata)
        for stratum in sorted(required_set):
            if stratum not in counts:
                errors.append(
                    f"{golden_set.path}: missing required stratum {stratum!r}"
                )
        for stratum in sorted(set(counts) - required_set):
            errors.append(f"{golden_set.path}: unexpected stratum {stratum!r}")

    for stratum, count in sorted(counts.items()):
        if count < min_per_stratum:
            errors.append(
                f"{golden_set.path}: stratum {stratum!r} count {count} is below minimum {min_per_stratum}"
            )
        if max_per_stratum is not None and count > max_per_stratum:
            errors.append(
                f"{golden_set.path}: stratum {stratum!r} count {count} exceeds maximum {max_per_stratum}"
            )

    if require_notes:
        for item in golden_set.items:
            if not item.notes.strip():
                errors.append(
                    f"{golden_set.path}: item {item.canonical_key!r} is missing non-empty 'notes'"
                )

    if errors:
        raise EvalValidationError(errors)

    return counts


def _resolve_golden_items_with_context(
    golden_set: GoldenSet,
    *,
    cards_dir: Path = DEFAULT_CARDS_DIR,
    order_path: Path | None = DEFAULT_ORDER_PATH,
    wiktionary_db: Path | None = None,
) -> tuple[list[ResolvedEvalItem], DeckTriageContext]:
    """Resolve Golden Set items and return the full-deck `DeckTriageContext` in one load."""
    cards = load_cards(cards_dir)
    missing = [
        item.canonical_key
        for item in golden_set.items
        if item.canonical_key not in cards
    ]
    if missing:
        raise EvalValidationError(
            [
                f"Golden Set {golden_set.path} references missing Card Source canonical_key(s): "
                + ", ".join(missing)
            ]
        )

    positions: dict[str, int] = {}
    order_entries = {}
    if order_path is not None:
        manifest = load_order(order_path)
        positions = manifest.position_map()
        order_entries = manifest.entry_map()

    triage_ctx = build_deck_triage_context(cards, order_positions=positions)

    wiki = WiktionaryIndex(wiktionary_db) if wiktionary_db is not None else None
    try:
        resolved: list[ResolvedEvalItem] = []
        for gitem in golden_set.items:
            card = cards[gitem.canonical_key]
            pos = positions.get(gitem.canonical_key)
            oentry = order_entries.get(gitem.canonical_key)
            freq_rank = oentry.freq_rank if oentry is not None else None
            origin = oentry.origin if oentry is not None else None
            planned = card_to_planned_item(
                card,
                position=pos if pos is not None else 1000,
                freq_rank=freq_rank,
                wiki=wiki,
            )
            etym_ctx = resolve_etymology_context(planned, wiki)
            glosses = tuple(planned.glosses) if planned.glosses else (card.definition,)
            resolved.append(
                ResolvedEvalItem(
                    golden=gitem,
                    card=card,
                    position=pos,
                    freq_rank=freq_rank,
                    origin=origin,
                    etymology_context=etym_ctx,
                    wiktionary_glosses=glosses,
                )
            )
        return resolved, triage_ctx
    finally:
        if wiki is not None:
            wiki.close()


def resolve_golden_items(
    golden_set: GoldenSet,
    *,
    cards_dir: Path = DEFAULT_CARDS_DIR,
    order_path: Path | None = DEFAULT_ORDER_PATH,
    wiktionary_db: Path | None = None,
) -> list[ResolvedEvalItem]:
    """Resolve Golden Set items directly from Card Source, Deck Order, and optional Wiktionary DB."""
    resolved, _ = _resolve_golden_items_with_context(
        golden_set,
        cards_dir=cards_dir,
        order_path=order_path,
        wiktionary_db=wiktionary_db,
    )
    return resolved


# ---------------------------------------------------------------------------
# Layer 1 Deterministic Checks & Metric Aggregations
# ---------------------------------------------------------------------------

_EXTRA_MARKDOWN_RE = re.compile(
    r"(?:`[^`]+`|\[[^\]]+\]\([^)]+\)|^#{1,6}\s)", re.MULTILINE
)
_HARD_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufffd]")
_TOKEN_RE = re.compile(r"[A-Za-zÄÖÜäöüß]{2,}", re.UNICODE)
_OVERLAP_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "because",
        "by",
        "can",
        "das",
        "der",
        "die",
        "english",
        "for",
        "from",
        "german",
        "has",
        "have",
        "in",
        "into",
        "is",
        "it",
        "its",
        "literally",
        "mean",
        "meaning",
        "means",
        "of",
        "on",
        "or",
        "remember",
        "so",
        "that",
        "the",
        "think",
        "this",
        "to",
        "was",
        "were",
        "which",
        "with",
        "word",
        "you",
        "your",
    }
)
_DEFINITION_OVERLAP_THRESHOLD = 0.65
_STORY_OVERLAP_THRESHOLD = 0.60


LengthBounds = _LengthBounds
LLMChatRunner = _LLMChatRunner


@dataclass(frozen=True)
class LaneSpec:
    """Lane-agnostic specification for one evaluated output lane."""

    name: str
    card_field: str | None = None
    length_bounds: LengthBounds | None = None

    def __post_init__(self) -> None:
        if self.length_bounds is None:
            default_bounds = (
                HOOK_LANES[self.name].length_bounds
                if self.name in HOOK_LANES
                else LengthBounds()
            )
            object.__setattr__(self, "length_bounds", default_bounds)

    @property
    def resolved_card_field(self) -> str:
        if self.card_field is not None:
            return self.card_field
        if self.name in HOOK_LANES:
            return HOOK_LANES[self.name].yaml_field
        return self.name


@dataclass(frozen=True)
class LaneCheckResult:
    """Deterministic Layer 1 check outcomes for one (card, lane) output."""

    lane: str
    expect: str
    output: str
    generated: bool
    valid_json: bool
    no_html_or_markdown: bool
    us_english_ok: bool
    classroom_safe_ok: bool
    length_bounds_ok: bool
    hard_qa_pass: bool
    hard_qa_failures: tuple[str, ...]
    definition_overlap: float
    story_overlap: float
    redundant_with_definition: bool
    redundant_with_story: bool
    redundant_any: bool
    false_positive: bool
    missed_must_generate: bool
    no_fabricated_etymology_ok: bool = True
    gender_article_ok: bool = True
    boilerplate_opener: bool = False
    anchor: str = ""
    cross_lane_overlap: float = 0.0
    triage_tier: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "lane": self.lane,
            "expect": self.expect,
            "output": self.output,
            "generated": self.generated,
            "valid_json": self.valid_json,
            "no_html_or_markdown": self.no_html_or_markdown,
            "us_english_ok": self.us_english_ok,
            "classroom_safe_ok": self.classroom_safe_ok,
            "length_bounds_ok": self.length_bounds_ok,
            "hard_qa_pass": self.hard_qa_pass,
            "hard_qa_failures": list(self.hard_qa_failures),
            "definition_overlap": self.definition_overlap,
            "story_overlap": self.story_overlap,
            "redundant_with_definition": self.redundant_with_definition,
            "redundant_with_story": self.redundant_with_story,
            "redundant_any": self.redundant_any,
            "false_positive": self.false_positive,
            "missed_must_generate": self.missed_must_generate,
            "no_fabricated_etymology_ok": self.no_fabricated_etymology_ok,
            "gender_article_ok": self.gender_article_ok,
            "boilerplate_opener": self.boilerplate_opener,
            "anchor": self.anchor,
            "cross_lane_overlap": self.cross_lane_overlap,
            "triage_tier": self.triage_tier,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> LaneCheckResult:
        return cls(
            lane=str(data["lane"]),
            expect=str(data["expect"]),
            output=str(data["output"]),
            generated=bool(data["generated"]),
            valid_json=bool(data["valid_json"]),
            no_html_or_markdown=bool(data["no_html_or_markdown"]),
            us_english_ok=bool(data["us_english_ok"]),
            classroom_safe_ok=bool(data["classroom_safe_ok"]),
            length_bounds_ok=bool(data["length_bounds_ok"]),
            hard_qa_pass=bool(data["hard_qa_pass"]),
            hard_qa_failures=tuple(str(x) for x in data.get("hard_qa_failures", ())),
            definition_overlap=float(data["definition_overlap"]),
            story_overlap=float(data["story_overlap"]),
            redundant_with_definition=bool(data["redundant_with_definition"]),
            redundant_with_story=bool(data["redundant_with_story"]),
            redundant_any=bool(data["redundant_any"]),
            false_positive=bool(data["false_positive"]),
            missed_must_generate=bool(data["missed_must_generate"]),
            no_fabricated_etymology_ok=bool(
                data.get("no_fabricated_etymology_ok", True)
            ),
            gender_article_ok=bool(data.get("gender_article_ok", True)),
            boilerplate_opener=bool(data.get("boilerplate_opener", False)),
            anchor=str(data.get("anchor", "")),
            cross_lane_overlap=float(data.get("cross_lane_overlap", 0.0)),
            triage_tier=str(data.get("triage_tier", "")),
        )


@dataclass(frozen=True)
class CardEvalRecord:
    """Per-card evaluation output, latency, retries, and per-lane Layer 1 checks."""

    canonical_key: str
    stratum: str
    attempts: int
    retries: int
    latency_s: float
    lane_checks: dict[str, LaneCheckResult]
    raw_response: str = ""
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "canonical_key": self.canonical_key,
            "stratum": self.stratum,
            "attempts": self.attempts,
            "retries": self.retries,
            "latency_s": round(self.latency_s, 6),
            "lane_checks": {k: v.to_dict() for k, v in self.lane_checks.items()},
            "raw_response": self.raw_response,
            "error": self.error,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> CardEvalRecord:
        checks_raw = data.get("lane_checks") or {}
        return cls(
            canonical_key=str(data["canonical_key"]),
            stratum=str(data["stratum"]),
            attempts=int(data["attempts"]),
            retries=int(data["retries"]),
            latency_s=float(data["latency_s"]),
            lane_checks={
                str(k): LaneCheckResult.from_dict(v) for k, v in checks_raw.items()
            },
            raw_response=str(data.get("raw_response", "")),
            error=None if data.get("error") is None else str(data["error"]),
        )


@dataclass(frozen=True)
class Layer1Metrics:
    """Aggregated Layer 1 deterministic metrics for an overall, stratum, or lane slice."""

    card_count: int
    evaluation_count: int
    generated_count: int
    must_skip_count: int
    must_skip_false_positives: int
    must_skip_fp_rate: float | None
    must_generate_count: int
    must_generate_hits: int
    must_generate_recall: float | None
    hard_qa_pass_count: int
    hard_qa_pass_rate: float
    hard_qa_breakdown: dict[str, int]
    redundant_with_definition_count: int
    redundant_with_story_count: int
    redundant_any_count: int
    redundancy_rate: float
    retry_card_count: int
    total_retries: int
    retry_rate: float
    mean_seconds_per_card: float
    p95_seconds_per_card: float
    projected_full_deck_cards: int
    projected_full_deck_seconds: float
    projected_full_deck_hours: float
    boilerplate_opener_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "card_count": self.card_count,
            "evaluation_count": self.evaluation_count,
            "generated_count": self.generated_count,
            "must_skip_count": self.must_skip_count,
            "must_skip_false_positives": self.must_skip_false_positives,
            "must_skip_fp_rate": self.must_skip_fp_rate,
            "must_generate_count": self.must_generate_count,
            "must_generate_hits": self.must_generate_hits,
            "must_generate_recall": self.must_generate_recall,
            "hard_qa_pass_count": self.hard_qa_pass_count,
            "hard_qa_pass_rate": self.hard_qa_pass_rate,
            "hard_qa_breakdown": dict(self.hard_qa_breakdown),
            "redundant_with_definition_count": self.redundant_with_definition_count,
            "redundant_with_story_count": self.redundant_with_story_count,
            "redundant_any_count": self.redundant_any_count,
            "redundancy_rate": self.redundancy_rate,
            "retry_card_count": self.retry_card_count,
            "total_retries": self.total_retries,
            "retry_rate": self.retry_rate,
            "mean_seconds_per_card": self.mean_seconds_per_card,
            "p95_seconds_per_card": self.p95_seconds_per_card,
            "projected_full_deck_cards": self.projected_full_deck_cards,
            "projected_full_deck_seconds": self.projected_full_deck_seconds,
            "projected_full_deck_hours": self.projected_full_deck_hours,
            "boilerplate_opener_count": self.boilerplate_opener_count,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Layer1Metrics:
        return cls(
            card_count=int(data["card_count"]),
            evaluation_count=int(data["evaluation_count"]),
            generated_count=int(data["generated_count"]),
            must_skip_count=int(data["must_skip_count"]),
            must_skip_false_positives=int(data["must_skip_false_positives"]),
            must_skip_fp_rate=(
                None
                if data.get("must_skip_fp_rate") is None
                else float(data["must_skip_fp_rate"])
            ),
            must_generate_count=int(data["must_generate_count"]),
            must_generate_hits=int(data["must_generate_hits"]),
            must_generate_recall=(
                None
                if data.get("must_generate_recall") is None
                else float(data["must_generate_recall"])
            ),
            hard_qa_pass_count=int(data["hard_qa_pass_count"]),
            hard_qa_pass_rate=float(data["hard_qa_pass_rate"]),
            hard_qa_breakdown={
                str(k): int(v) for k, v in (data.get("hard_qa_breakdown") or {}).items()
            },
            redundant_with_definition_count=int(
                data["redundant_with_definition_count"]
            ),
            redundant_with_story_count=int(data["redundant_with_story_count"]),
            redundant_any_count=int(data["redundant_any_count"]),
            redundancy_rate=float(data["redundancy_rate"]),
            retry_card_count=int(data["retry_card_count"]),
            total_retries=int(data["total_retries"]),
            retry_rate=float(data["retry_rate"]),
            mean_seconds_per_card=float(data["mean_seconds_per_card"]),
            p95_seconds_per_card=float(data["p95_seconds_per_card"]),
            projected_full_deck_cards=int(data["projected_full_deck_cards"]),
            projected_full_deck_seconds=float(data["projected_full_deck_seconds"]),
            projected_full_deck_hours=float(data["projected_full_deck_hours"]),
            boilerplate_opener_count=int(data.get("boilerplate_opener_count", 0)),
        )


@dataclass(frozen=True)
class Layer1Report:
    """Full Layer 1 summary broken down overall, per stratum, and per lane."""

    overall: Layer1Metrics
    by_stratum: dict[str, Layer1Metrics]
    by_lane: dict[str, Layer1Metrics]

    def to_dict(self) -> dict[str, Any]:
        return {
            "overall": self.overall.to_dict(),
            "by_stratum": {k: v.to_dict() for k, v in self.by_stratum.items()},
            "by_lane": {k: v.to_dict() for k, v in self.by_lane.items()},
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Layer1Report:
        return cls(
            overall=Layer1Metrics.from_dict(data["overall"]),
            by_stratum={
                str(k): Layer1Metrics.from_dict(v)
                for k, v in (data.get("by_stratum") or {}).items()
            },
            by_lane={
                str(k): Layer1Metrics.from_dict(v)
                for k, v in (data.get("by_lane") or {}).items()
            },
        )


def _content_tokens(text: str, *, exclude: set[str] | None = None) -> set[str]:
    excluded = exclude or set()
    tokens: set[str] = set()
    for tok in _TOKEN_RE.findall((text or "").lower()):
        if tok in _OVERLAP_STOPWORDS or tok in excluded:
            continue
        tokens.add(tok)
    return tokens


def _normalize_prose(text: str) -> str:
    return " ".join(_TOKEN_RE.findall((text or "").lower()))


def _compute_overlap(
    output: str,
    reference: str,
    *,
    lemma: str,
    threshold: float,
    min_shared_tokens: int = 1,
    min_verbatim_chars: int | None = None,
) -> tuple[float, bool]:
    out_clean = output.strip()
    ref_clean = reference.strip()
    if not out_clean or not ref_clean:
        return 0.0, False

    norm_out = _normalize_prose(out_clean)
    norm_ref = _normalize_prose(ref_clean)
    if norm_out and norm_out == norm_ref:
        return 1.0, True

    exclude = {lemma.lower()} if lemma else set()
    out_tokens = _content_tokens(out_clean, exclude=exclude)
    ref_tokens = _content_tokens(ref_clean, exclude=exclude)

    overlap = 0.0
    shared = 0
    if out_tokens and ref_tokens:
        shared = len(out_tokens & ref_tokens)
        overlap = shared / len(out_tokens)

    verbatim_copy = (
        min_verbatim_chars is not None
        and len(norm_ref) >= min_verbatim_chars
        and norm_ref in norm_out
    )
    flagged = verbatim_copy or (shared >= min_shared_tokens and overlap >= threshold)
    return round(overlap, 4), flagged


def evaluate_lane_output(
    output_text: str,
    *,
    card: Card,
    expect: str,
    valid_json: bool = True,
    lane_spec: LaneSpec | None = None,
    enforce_generation_guards: bool = False,
    is_multi_gender_homograph: bool = False,
    anchor: str = "",
    triage_tier: str = "",
    cross_lane_overlap: float = 0.0,
    cross_lane_threshold: float = 0.50,
) -> LaneCheckResult:
    """Run all Layer 1 deterministic checks on one (card, lane) output."""
    spec = lane_spec if lane_spec is not None else LaneSpec(name="default")
    unstripped = output_text or ""
    raw = unstripped.strip()
    generated = bool(raw)
    failures: list[str] = []

    if not valid_json:
        failures.append("invalid_json")

    no_html_or_md = True
    if generated:
        has_bad_chars = bool(_HARD_CONTROL_CHAR_RE.search(unstripped))
        has_html = bool(validate_no_raw_html(raw))
        has_md = bool(validate_plain_text_no_markdown(raw)) or bool(
            _EXTRA_MARKDOWN_RE.search(raw)
        )
        if has_bad_chars or has_html or has_md:
            no_html_or_md = False
            if has_html:
                failures.append("raw_html")
            if has_md:
                failures.append("markdown")
            if has_bad_chars:
                failures.append("invalid_control_chars")

    us_ok = True
    if generated:
        us_ok, us_reason = verify_us_english(raw, field="example_en")
        if not us_ok:
            failures.append(us_reason)

    pg_ok = True
    if generated:
        pg_ok, pg_reason = verify_classroom_safe("", raw, "", mnemonic=raw)
        if not pg_ok:
            failures.append(pg_reason)

    bounds = spec.length_bounds if spec.length_bounds is not None else LengthBounds()
    length_ok = True
    if generated:
        n_chars = len(raw)
        n_words = len(raw.split())
        n_sents = count_sentences(raw)
        if n_chars < bounds.min_chars:
            length_ok = False
            failures.append(f"length_too_short:{n_chars}<{bounds.min_chars}")
        if n_chars > bounds.max_chars:
            length_ok = False
            failures.append(f"length_too_long_chars:{n_chars}>{bounds.max_chars}")
        if n_words > bounds.max_words:
            length_ok = False
            failures.append(f"length_too_long_words:{n_words}>{bounds.max_words}")
        if n_sents > bounds.max_sentences:
            length_ok = False
            failures.append(f"too_many_sentences:{n_sents}>{bounds.max_sentences}")

    no_fab_etym_ok = True
    if generated:
        no_fab_etym_ok, etym_reason = check_no_fabricated_etymology(raw)
        if not no_fab_etym_ok:
            failures.append(etym_reason)

    gender_art_ok = True
    if generated and spec.name == "gender":
        gender_art_ok, art_reason = check_gender_article_consistency(
            raw,
            card,
            is_multi_gender_homograph=is_multi_gender_homograph,
        )
        if not gender_art_ok:
            failures.append(art_reason)

    boilerplate = is_boilerplate_opener(raw) if generated else False
    boilerplate_ok = not (boilerplate and enforce_generation_guards)
    if not boilerplate_ok:
        failures.append("boilerplate_opener")

    rounded_overlap = round(float(cross_lane_overlap), 4) if generated else 0.0
    cross_lane_ok = not (
        generated
        and enforce_generation_guards
        and rounded_overlap >= cross_lane_threshold
    )
    if not cross_lane_ok:
        failures.append(
            f"cross_lane_overlap:{rounded_overlap:.2f}>={cross_lane_threshold:.2f}"
        )

    hard_qa_pass = (
        valid_json
        and no_html_or_md
        and us_ok
        and pg_ok
        and length_ok
        and no_fab_etym_ok
        and gender_art_ok
        and boilerplate_ok
        and cross_lane_ok
    )

    card_field = spec.resolved_card_field
    if card_field == "definition":
        def_overlap, red_def = 0.0, False
    else:
        def_overlap, red_def = _compute_overlap(
            raw,
            card.definition,
            lemma=card.lemma,
            threshold=_DEFINITION_OVERLAP_THRESHOLD,
            min_shared_tokens=1,
            min_verbatim_chars=None,
        )

    story_text = card.story.text if card.story is not None else ""
    if card_field in {"story", "story.text"}:
        story_overlap, red_story = 0.0, False
    else:
        story_overlap, red_story = _compute_overlap(
            raw,
            story_text,
            lemma=card.lemma,
            threshold=_STORY_OVERLAP_THRESHOLD,
            min_shared_tokens=3,
            min_verbatim_chars=20,
        )

    return LaneCheckResult(
        lane=spec.name,
        expect=expect,
        output=raw,
        generated=generated,
        valid_json=valid_json,
        no_html_or_markdown=no_html_or_md,
        us_english_ok=us_ok,
        classroom_safe_ok=pg_ok,
        length_bounds_ok=length_ok,
        hard_qa_pass=hard_qa_pass,
        hard_qa_failures=tuple(failures),
        definition_overlap=def_overlap,
        story_overlap=story_overlap,
        redundant_with_definition=red_def,
        redundant_with_story=red_story,
        redundant_any=red_def or red_story,
        false_positive=(expect == "must_skip" and generated),
        missed_must_generate=(expect == "must_generate" and not generated),
        no_fabricated_etymology_ok=no_fab_etym_ok,
        gender_article_ok=gender_art_ok,
        boilerplate_opener=boilerplate,
        anchor=(anchor or "").strip(),
        cross_lane_overlap=rounded_overlap,
        triage_tier=(triage_tier or "").strip(),
    )


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    rank = (pct / 100.0) * (len(ordered) - 1)
    lo = math.floor(rank)
    hi = math.ceil(rank)
    if lo == hi:
        return float(ordered[lo])
    frac = rank - lo
    return float(ordered[lo] + frac * (ordered[hi] - ordered[lo]))


def _aggregate_metrics(
    records: Sequence[CardEvalRecord],
    checks: Sequence[LaneCheckResult],
    *,
    deck_size: int = FULL_DECK_CARD_COUNT,
) -> Layer1Metrics:
    card_count = len(records)
    eval_count = len(checks)
    generated_count = sum(1 for c in checks if c.generated)

    must_skip_checks = [c for c in checks if c.expect == "must_skip"]
    must_skip_count = len(must_skip_checks)
    must_skip_fps = sum(1 for c in must_skip_checks if c.false_positive)
    must_skip_fp_rate = (
        round(must_skip_fps / must_skip_count, 6) if must_skip_count > 0 else None
    )

    must_gen_checks = [c for c in checks if c.expect == "must_generate"]
    must_gen_count = len(must_gen_checks)
    must_gen_hits = sum(1 for c in must_gen_checks if c.generated)
    must_gen_recall = (
        round(must_gen_hits / must_gen_count, 6) if must_gen_count > 0 else None
    )

    hard_qa_pass_count = sum(1 for c in checks if c.hard_qa_pass)
    hard_qa_pass_rate = (
        round(hard_qa_pass_count / eval_count, 6) if eval_count > 0 else 1.0
    )
    breakdown = {
        "valid_json": sum(1 for c in checks if not c.valid_json),
        "no_html_or_markdown": sum(1 for c in checks if not c.no_html_or_markdown),
        "us_english_only": sum(1 for c in checks if not c.us_english_ok),
        "classroom_safe_pg": sum(1 for c in checks if not c.classroom_safe_ok),
        "length_bounds": sum(1 for c in checks if not c.length_bounds_ok),
        "no_fabricated_etymology": sum(
            1 for c in checks if not c.no_fabricated_etymology_ok
        ),
        "gender_article_consistency": sum(1 for c in checks if not c.gender_article_ok),
        "boilerplate_opener": sum(
            1 for c in checks if "boilerplate_opener" in c.hard_qa_failures
        ),
        "cross_lane_overlap": sum(
            1
            for c in checks
            if any(f.startswith("cross_lane_overlap:") for f in c.hard_qa_failures)
        ),
        "anchor_or_schema": sum(
            1
            for c in checks
            if any(
                f
                in {
                    "missing_anchor",
                    "trivial_anchor",
                    "anchor_copies_lemma",
                    "anchor_copies_definition",
                    "anchor_type_none_for_non_empty_hook",
                    "missing_scene_action",
                    "skip_true_with_non_empty_hook",
                }
                or f.startswith("schema_article_mismatch:")
                for f in c.hard_qa_failures
            )
        ),
    }
    boilerplate_count = sum(1 for c in checks if c.boilerplate_opener)

    red_def = sum(1 for c in checks if c.redundant_with_definition)
    red_story = sum(1 for c in checks if c.redundant_with_story)
    red_any = sum(1 for c in checks if c.redundant_any)
    redundancy_rate = (
        round(red_any / generated_count, 6) if generated_count > 0 else 0.0
    )

    retry_cards = sum(1 for r in records if r.retries > 0)
    total_retries = sum(r.retries for r in records)
    retry_rate = round(retry_cards / card_count, 6) if card_count > 0 else 0.0

    latencies = [r.latency_s for r in records]
    mean_s = (sum(latencies) / len(latencies)) if latencies else 0.0
    p95_s = _percentile(latencies, 95.0)
    proj_s = mean_s * deck_size
    proj_h = proj_s / 3600.0

    return Layer1Metrics(
        card_count=card_count,
        evaluation_count=eval_count,
        generated_count=generated_count,
        must_skip_count=must_skip_count,
        must_skip_false_positives=must_skip_fps,
        must_skip_fp_rate=must_skip_fp_rate,
        must_generate_count=must_gen_count,
        must_generate_hits=must_gen_hits,
        must_generate_recall=must_gen_recall,
        hard_qa_pass_count=hard_qa_pass_count,
        hard_qa_pass_rate=hard_qa_pass_rate,
        hard_qa_breakdown=breakdown,
        redundant_with_definition_count=red_def,
        redundant_with_story_count=red_story,
        redundant_any_count=red_any,
        redundancy_rate=redundancy_rate,
        retry_card_count=retry_cards,
        total_retries=total_retries,
        retry_rate=retry_rate,
        mean_seconds_per_card=round(mean_s, 6),
        p95_seconds_per_card=round(p95_s, 6),
        projected_full_deck_cards=deck_size,
        projected_full_deck_seconds=round(proj_s, 6),
        projected_full_deck_hours=round(proj_h, 6),
        boilerplate_opener_count=boilerplate_count,
    )


def compute_layer1_summary(
    records: Sequence[CardEvalRecord],
    *,
    lanes: Sequence[str],
    deck_size: int = FULL_DECK_CARD_COUNT,
) -> Layer1Report:
    """Compute overall, per-stratum, and per-lane Layer 1 deterministic metrics."""
    lane_order = list(lanes)
    all_checks = [
        rec.lane_checks[lane]
        for rec in records
        for lane in lane_order
        if lane in rec.lane_checks
    ]
    overall = _aggregate_metrics(records, all_checks, deck_size=deck_size)

    strata_order: list[str] = []
    by_stratum_recs: dict[str, list[CardEvalRecord]] = {}
    for rec in records:
        if rec.stratum not in by_stratum_recs:
            strata_order.append(rec.stratum)
            by_stratum_recs[rec.stratum] = []
        by_stratum_recs[rec.stratum].append(rec)

    by_stratum: dict[str, Layer1Metrics] = {}
    for stratum in strata_order:
        s_recs = by_stratum_recs[stratum]
        s_checks = [
            rec.lane_checks[lane]
            for rec in s_recs
            for lane in lane_order
            if lane in rec.lane_checks
        ]
        by_stratum[stratum] = _aggregate_metrics(s_recs, s_checks, deck_size=deck_size)

    by_lane: dict[str, Layer1Metrics] = {}
    for lane in lane_order:
        l_checks = [rec.lane_checks[lane] for rec in records if lane in rec.lane_checks]
        by_lane[lane] = _aggregate_metrics(records, l_checks, deck_size=deck_size)

    return Layer1Report(overall=overall, by_stratum=by_stratum, by_lane=by_lane)


# ---------------------------------------------------------------------------
# Prompt Rendering, Fingerprinting, Runner & Immutable Run Store
# ---------------------------------------------------------------------------

DEFAULT_PROMPT_VERSIONS: dict[str, str] = {
    "memory_hooks": "memory_hooks_v1",
}
VALID_SOURCE_MODES: frozenset[str] = frozenset({"local_llm", "card_source"})
_RUN_ID_SAFE_RE = re.compile(r"^[A-Za-z0-9._-]+$")


@dataclass(frozen=True)
class RunManifest:
    """Frozen provenance manifest written to `data/eval/<task>/<run_id>/manifest.json`."""

    schema_version: int
    run_id: str
    task: str
    lane: str
    lanes: tuple[str, ...]
    source_mode: str
    prompt_version: str
    prompt_sha256: str
    system_prompt_sha256: str
    golden_set_path: str
    golden_set_name: str
    golden_set_sha256: str
    generator_model: str
    temperature: float | None
    git_sha: str
    git_dirty: bool
    timestamp: str
    item_count: int
    deck_size: int
    lane_temperatures: dict[str, float] | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "task": self.task,
            "lane": self.lane,
            "lanes": list(self.lanes),
            "source_mode": self.source_mode,
            "prompt_version": self.prompt_version,
            "prompt_sha256": self.prompt_sha256,
            "system_prompt_sha256": self.system_prompt_sha256,
            "golden_set_path": self.golden_set_path,
            "golden_set_name": self.golden_set_name,
            "golden_set_sha256": self.golden_set_sha256,
            "generator_model": self.generator_model,
            "temperature": self.temperature,
            "git_sha": self.git_sha,
            "git_dirty": self.git_dirty,
            "timestamp": self.timestamp,
            "item_count": self.item_count,
            "deck_size": self.deck_size,
        }
        if self.lane_temperatures is not None:
            payload["lane_temperatures"] = {
                str(k): float(v) for k, v in self.lane_temperatures.items()
            }
        return payload

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> RunManifest:
        lane, lanes = _parse_lanes_field(data)
        temp_raw = data.get("temperature")
        lane_temps_raw = data.get("lane_temperatures")
        lane_temps = (
            {str(k): float(v) for k, v in lane_temps_raw.items()}
            if isinstance(lane_temps_raw, Mapping)
            else None
        )
        return cls(
            schema_version=int(data.get("schema_version", EVAL_RUN_SCHEMA_VERSION)),
            run_id=str(data["run_id"]),
            task=str(data["task"]),
            lane=lane,
            lanes=lanes,
            source_mode=str(data["source_mode"]),
            prompt_version=str(data["prompt_version"]),
            prompt_sha256=str(data["prompt_sha256"]),
            system_prompt_sha256=str(data.get("system_prompt_sha256", "")),
            golden_set_path=str(data["golden_set_path"]),
            golden_set_name=str(data.get("golden_set_name", "")),
            golden_set_sha256=str(data["golden_set_sha256"]),
            generator_model=str(data["generator_model"]),
            temperature=None if temp_raw is None else float(temp_raw),
            git_sha=str(data["git_sha"]),
            git_dirty=bool(data["git_dirty"]),
            timestamp=str(data["timestamp"]),
            item_count=int(data["item_count"]),
            deck_size=int(data.get("deck_size", FULL_DECK_CARD_COUNT)),
            lane_temperatures=lane_temps,
        )


def _parse_lanes_field(
    data: Mapping[str, Any], *, default_lane: str | None = None
) -> tuple[str, tuple[str, ...]]:
    lanes_raw = data.get("lanes")
    if isinstance(lanes_raw, list) and lanes_raw:
        lanes = tuple(str(x) for x in lanes_raw)
    else:
        fallback = data.get("lane") if data.get("lane") is not None else default_lane
        lanes = (str(fallback),)
    lane = str(data.get("lane") or (lanes[0] if len(lanes) == 1 else ",".join(lanes)))
    return lane, lanes


@dataclass(frozen=True)
class EvalRunResult:
    """In-memory handle for a completed or loaded frozen eval run."""

    run_dir: Path
    manifest: RunManifest
    records: tuple[CardEvalRecord, ...]
    layer1: Layer1Report


def default_system_prompt(task: str, lanes: Sequence[LaneSpec]) -> str:
    """Build a lane-parameterized default system prompt for `task`."""
    lane_names = [lane.name for lane in lanes]
    keys_desc = ", ".join(f'"{name}"' for name in lane_names)
    if task == "memory_hooks":
        return (
            "You are an expert German-for-English-learners memory-hook writer.\n\n"
            "GLOBAL RULES:\n"
            "- US ENGLISH ONLY: Use standard US English spelling and idioms.\n"
            "- STRICT Classroom-Safe (PG): No profanity, slurs, hate speech, sexual vulgarity, "
            "graphic violence, self-harm, or partisan politics.\n"
            "- PLAIN TEXT ONLY: Zero HTML tags and zero Markdown formatting (*, **, _, `, #).\n"
            "- CONCISE: Keep each non-empty hook to 1-2 crisp sentences (<= 240 chars, <= 40 words).\n"
            '- SKIP WHEN UNNECESSARY: Return "" for obvious English cognates or transparent compounds '
            "whose parts already make the meaning obvious.\n"
            "- NEVER simply restate the card's definition or repeat its etymology story.\n\n"
            f"Return ONLY a valid JSON object with exact string keys: {keys_desc}."
        )
    return (
        f"You are an expert German-for-English-learners content generator for task '{task}'.\n\n"
        "GLOBAL RULES:\n"
        "- US ENGLISH ONLY and STRICT Classroom-Safe (PG).\n"
        "- PLAIN TEXT ONLY: Zero HTML tags and zero Markdown formatting.\n"
        '- Return "" for any output lane that should be skipped for this card.\n\n'
        f"Return ONLY a valid JSON object with exact string keys: {keys_desc}."
    )


def build_eval_user_prompt(
    resolved: ResolvedEvalItem,
    *,
    task: str,
    lanes: Sequence[LaneSpec],
) -> str:
    """Render deterministic per-card prompt context from Card Source + Deck Order + Wiktionary."""
    card = resolved.card
    lines = [
        f"Task: {task}",
        f"Output lanes: {', '.join(lane.name for lane in lanes)}",
        f"Word: {card.display_word} (lemma: {card.lemma})",
        f"POS: {card.pos}",
    ]
    if card.ipa:
        lines.append(f"IPA: /{card.ipa}/")
    if card.morphology:
        morph_bits = [
            f"{k}={v}"
            for k, v in sorted(card.morphology.items())
            if isinstance(v, (str, bool, int)) and v != ""
        ]
        if morph_bits:
            lines.append(f"Morphology: {', '.join(morph_bits)}")
    if card.parts:
        parts_str = " + ".join(
            f"{p.text} ({p.gloss})" if p.gloss else p.text for p in card.parts
        )
        lines.append(f"Parts: {parts_str}")
    lines.append(f"Definition: {card.definition}")
    lines.append(f"Example DE: {card.example.de}")
    lines.append(f"Example EN: {card.example.en}")
    if card.story is not None and card.story.text:
        lines.append(f"Existing story: {card.story.text}")
    if resolved.etymology_context:
        lines.append(f"Wiktionary etymology: {resolved.etymology_context}")
    return "\n".join(lines)


def compute_prompt_sha256(
    rendered_prompts: Sequence[tuple[str, str, str]],
) -> str:
    """Compute canonical SHA-256 fingerprint over all rendered (key, system, user) prompts."""
    payload = [
        {"canonical_key": key, "system": sys_p, "user": usr_p}
        for key, sys_p, usr_p in rendered_prompts
    ]
    blob = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _build_response_schema(task: str, lanes: Sequence[LaneSpec]) -> dict[str, Any]:
    lane_names = [lane.name for lane in lanes]
    safe_name = re.sub(r"[^A-Za-z0-9_]+", "_", f"eval_{task}").strip("_") or "eval_task"
    return {
        "type": "json_schema",
        "json_schema": {
            "name": safe_name,
            "strict": True,
            "schema": {
                "type": "object",
                "properties": {name: {"type": "string"} for name in lane_names},
                "required": lane_names,
                "additionalProperties": False,
            },
        },
    }


def extract_card_field(card: Card, field_path: str) -> str:
    """Extract a string field (including dotted paths like `story.text`) from a `Card`."""
    cur: Any = card
    for part in field_path.split("."):
        if cur is None:
            return ""
        if isinstance(cur, Mapping):
            if part not in cur:
                raise EvalValidationError(
                    [f"Card {card.canonical_key}: unknown field path {field_path!r}"]
                )
            cur = cur[part]
        elif hasattr(cur, part):
            cur = getattr(cur, part)
        else:
            raise EvalValidationError(
                [f"Card {card.canonical_key}: unknown field path {field_path!r}"]
            )
    if cur is None:
        return ""
    if not isinstance(cur, str):
        raise EvalValidationError(
            [
                (
                    f"Card {card.canonical_key}: field {field_path!r} resolved to "
                    f"{type(cur).__name__}, expected string or None"
                )
            ]
        )
    return cur


def detect_git_state(repo_root: Path | None = None) -> tuple[str, bool]:
    """Return `(git_sha, is_dirty)` for the current repository, or `('unknown', False)`."""
    cwd = str(repo_root) if repo_root is not None else None
    try:
        sha_proc = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        status_proc = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        return sha_proc.stdout.strip() or "unknown", bool(status_proc.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        return "unknown", False


def _default_timestamp() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _generate_run_id(
    *,
    timestamp: str,
    model: str,
    prompt_sha256: str,
) -> str:
    ts_slug = re.sub(r"[^0-9TZ]", "", timestamp)
    model_slug = re.sub(r"[^A-Za-z0-9]+", "-", model.lower()).strip("-")[:28] or "run"
    return f"{ts_slug}_{model_slug}_{prompt_sha256[:8]}"


def _validate_run_id(run_id: str) -> str:
    cleaned = run_id.strip()
    if (
        not cleaned
        or ".." in cleaned
        or "/" in cleaned
        or "\\" in cleaned
        or not _RUN_ID_SAFE_RE.match(cleaned)
    ):
        raise EvalValidationError(
            [
                f"Invalid run_id {run_id!r}: use only ASCII letters, digits, '.', '_', '-'"
            ]
        )
    return cleaned


def _parse_strict_json_object(content: str) -> dict[str, Any]:
    """Parse raw model reply strictly as a JSON object (no prose/fence stripping)."""
    data = json.loads((content or "").strip())
    if not isinstance(data, dict):
        raise TypeError("Expected JSON object")
    return data


def _check_all_lanes(
    resolved: ResolvedEvalItem,
    lanes: Sequence[LaneSpec],
    outputs: Mapping[str, str],
    *,
    valid_json: bool,
    enforce_generation_guards: bool = False,
    is_multi_gender_homograph: bool = False,
    triage_tiers: Mapping[str, str] | None = None,
    anchors: Mapping[str, str] | None = None,
) -> dict[str, LaneCheckResult]:
    grounded_out = outputs.get("grounded", "")
    vivid_out = outputs.get("vivid", "")
    gv_overlap = 0.0
    if grounded_out.strip() and vivid_out.strip():
        gv_overlap, _ = check_cross_lane_overlap(
            vivid_out,
            grounded_out,
            lemma=resolved.card.lemma,
        )

    return {
        lane.name: evaluate_lane_output(
            outputs.get(lane.name, ""),
            card=resolved.card,
            expect=resolved.golden.expect_for_lane(lane.name),
            valid_json=valid_json,
            lane_spec=lane,
            enforce_generation_guards=enforce_generation_guards,
            is_multi_gender_homograph=is_multi_gender_homograph,
            anchor=(anchors or {}).get(lane.name, ""),
            triage_tier=(triage_tiers or {}).get(lane.name, ""),
            cross_lane_overlap=(gv_overlap if lane.name == "vivid" else 0.0),
        )
        for lane in lanes
    }


def _check_from_lane_generation_result(
    resolved: ResolvedEvalItem,
    spec: LaneSpec,
    gen_res: Any,
    *,
    is_multi_gender_homograph: bool = False,
) -> LaneCheckResult:
    """Convert a `mnemonics.LaneGenerationResult` into a Layer 1 `LaneCheckResult`."""
    expect = resolved.golden.expect_for_lane(spec.name)
    if gen_res.passed_qa:
        return evaluate_lane_output(
            gen_res.hook,
            card=resolved.card,
            expect=expect,
            valid_json=True,
            lane_spec=spec,
            enforce_generation_guards=True,
            is_multi_gender_homograph=is_multi_gender_homograph,
            anchor=gen_res.anchor,
            triage_tier=gen_res.triage.tier,
            cross_lane_overlap=gen_res.cross_lane_overlap,
        )

    failures = tuple(gen_res.qa_failures) or (
        (gen_res.error,) if gen_res.error else ("generation_failed",)
    )
    no_html_or_md = not any(
        f in {"raw_html", "markdown", "invalid_control_chars"} for f in failures
    )
    us_ok = not any("uk_" in f.lower() or "british" in f.lower() for f in failures)
    pg_ok = not any(
        "classroom" in f.lower()
        or "profanity" in f.lower()
        or "pg" in f.lower()
        or "politic" in f.lower()
        or "slur" in f.lower()
        or "vulgar" in f.lower()
        or "graphic" in f.lower()
        for f in failures
    )
    length_ok = not any(
        f.startswith(("length_too_short:", "length_too_long_", "too_many_sentences:"))
        for f in failures
    )
    no_fab_etym_ok = not any(f.startswith("fabricated_etymology:") for f in failures)
    gender_art_ok = not any(
        f.startswith(
            (
                "gender_anchor_",
                "missing_article:",
                "conflicting_article:",
                "schema_article_mismatch:",
            )
        )
        for f in failures
    )
    return LaneCheckResult(
        lane=spec.name,
        expect=expect,
        output="",
        generated=False,
        valid_json=bool(gen_res.valid_json),
        no_html_or_markdown=no_html_or_md,
        us_english_ok=us_ok,
        classroom_safe_ok=pg_ok,
        length_bounds_ok=length_ok,
        hard_qa_pass=False,
        hard_qa_failures=failures,
        definition_overlap=0.0,
        story_overlap=0.0,
        redundant_with_definition=False,
        redundant_with_story=False,
        redundant_any=False,
        false_positive=False,
        missed_must_generate=(expect == "must_generate"),
        no_fabricated_etymology_ok=no_fab_etym_ok,
        gender_article_ok=gender_art_ok,
        boilerplate_opener=bool(gen_res.boilerplate_opener),
        anchor="",
        cross_lane_overlap=round(float(gen_res.cross_lane_overlap), 4),
        triage_tier=gen_res.triage.tier,
    )


def _assert_run_dir_absent(run_dir: Path) -> None:
    if run_dir.exists():
        raise ImmutableRunExistsError(
            f"Refusing to overwrite existing immutable eval run directory: {run_dir}"
        )


def _evaluate_card_with_llm(
    resolved: ResolvedEvalItem,
    *,
    system_prompt: str,
    user_prompt: str,
    lanes: Sequence[LaneSpec],
    runner: LLMChatRunner,
    temperature: float,
    max_tokens: int,
    max_attempts: int,
    response_schema: dict[str, Any],
    clock: Callable[[], float],
    enforce_generation_guards: bool = False,
    is_multi_gender_homograph: bool = False,
) -> CardEvalRecord:
    messages: list[dict[str, str]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    t0 = clock()
    raw_response = ""
    last_checks: dict[str, LaneCheckResult] = {}
    last_error: str | None = None
    attempts_used = 0

    for attempt in range(max_attempts):
        attempts_used = attempt + 1
        use_schema = attempt == 0 or attempt < max_attempts - 1
        raw_response = runner.chat_json(
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format=response_schema if use_schema else None,
        )

        parsed_outputs: dict[str, str] | None = None
        parse_err: str | None = None
        try:
            data = _parse_strict_json_object(raw_response)
            extracted: dict[str, str] = {}
            missing_keys = [lane.name for lane in lanes if lane.name not in data]
            if missing_keys:
                parse_err = f"missing_keys:{','.join(missing_keys)}"
            else:
                for lane in lanes:
                    val = data[lane.name]
                    if val is None:
                        extracted[lane.name] = ""
                    elif isinstance(val, str):
                        extracted[lane.name] = val
                    else:
                        parse_err = f"non_string_lane:{lane.name}"
                        break
                if parse_err is None:
                    parsed_outputs = extracted
        except (json.JSONDecodeError, ValueError, TypeError, KeyError) as exc:
            parse_err = f"json_error:{type(exc).__name__}"

        if parsed_outputs is None:
            last_error = parse_err
            last_checks = _check_all_lanes(
                resolved,
                lanes,
                {},
                valid_json=False,
                enforce_generation_guards=enforce_generation_guards,
                is_multi_gender_homograph=is_multi_gender_homograph,
            )
            if attempt < max_attempts - 1:
                messages.append({"role": "assistant", "content": raw_response[:600]})
                lane_keys = ", ".join(f'"{lane.name}"' for lane in lanes)
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"Your reply failed JSON parsing ({parse_err}). "
                            f"Return ONLY valid JSON with string keys: {lane_keys}."
                        ),
                    }
                )
                continue
            break

        last_error = None
        last_checks = _check_all_lanes(
            resolved,
            lanes,
            parsed_outputs,
            valid_json=True,
            enforce_generation_guards=enforce_generation_guards,
            is_multi_gender_homograph=is_multi_gender_homograph,
        )
        if all(chk.hard_qa_pass for chk in last_checks.values()):
            break

        if attempt < max_attempts - 1:
            issues = [
                f"{lane_name}: {', '.join(chk.hard_qa_failures)}"
                for lane_name, chk in last_checks.items()
                if not chk.hard_qa_pass
            ]
            messages.append({"role": "assistant", "content": raw_response[:600]})
            messages.append(
                {
                    "role": "user",
                    "content": "Fix these QA issues and return ONLY valid JSON:\n- "
                    + "\n- ".join(issues),
                }
            )

    elapsed = max(0.0, clock() - t0)
    return CardEvalRecord(
        canonical_key=resolved.card.canonical_key,
        stratum=resolved.golden.stratum,
        attempts=attempts_used,
        retries=max(0, attempts_used - 1),
        latency_s=elapsed,
        lane_checks=last_checks,
        raw_response=raw_response,
        error=last_error,
    )


def _write_immutable_run_dir(
    run_dir: Path,
    *,
    manifest: RunManifest,
    records: Sequence[CardEvalRecord],
    layer1: Layer1Report,
) -> None:
    _assert_run_dir_absent(run_dir)
    run_dir.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = run_dir.parent / f".{run_dir.name}.tmp-{os.getpid()}-{time.time_ns()}"
    tmp_dir.mkdir(parents=True, exist_ok=False)
    try:
        (tmp_dir / "manifest.json").write_text(
            json.dumps(manifest.to_dict(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        outputs_payload = {
            "schema_version": EVAL_RUN_SCHEMA_VERSION,
            "run_id": manifest.run_id,
            "task": manifest.task,
            "lanes": list(manifest.lanes),
            "records": [rec.to_dict() for rec in records],
        }
        (tmp_dir / "outputs.json").write_text(
            json.dumps(outputs_payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        layer1_payload = {
            "schema_version": EVAL_RUN_SCHEMA_VERSION,
            "run_id": manifest.run_id,
            "task": manifest.task,
            **layer1.to_dict(),
        }
        (tmp_dir / "layer1_scores.json").write_text(
            json.dumps(layer1_payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        _assert_run_dir_absent(run_dir)
        try:
            tmp_dir.rename(run_dir)
        except OSError as exc:
            if run_dir.exists():
                raise ImmutableRunExistsError(
                    f"Refusing to overwrite existing immutable eval run directory: {run_dir}"
                ) from exc
            raise
    except BaseException:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise


def _execute_card_source_eval(
    resolved_items: Sequence[ResolvedEvalItem],
    lane_specs: Sequence[LaneSpec],
    *,
    clock: Callable[[], float],
    triage_context: DeckTriageContext | None = None,
) -> list[CardEvalRecord]:
    records: list[CardEvalRecord] = []
    for resolved in resolved_items:
        t0 = clock()
        outputs = {
            spec.name: extract_card_field(resolved.card, spec.resolved_card_field)
            for spec in lane_specs
        }
        is_homograph = (
            resolved.card.lemma in triage_context.multi_gender_noun_lemmas
            if triage_context is not None
            else False
        )
        triage_tiers: dict[str, str] = {}
        if triage_context is not None:
            for spec in lane_specs:
                if spec.name in HOOK_LANES:
                    triage_tiers[spec.name] = triage_card_for_lane(
                        resolved.card, spec.name, triage_context
                    ).tier
        lane_checks = _check_all_lanes(
            resolved,
            lane_specs,
            outputs,
            valid_json=True,
            enforce_generation_guards=False,
            is_multi_gender_homograph=is_homograph,
            triage_tiers=triage_tiers,
        )
        elapsed = max(0.0, clock() - t0)
        records.append(
            CardEvalRecord(
                canonical_key=resolved.card.canonical_key,
                stratum=resolved.golden.stratum,
                attempts=0,
                retries=0,
                latency_s=elapsed,
                lane_checks=lane_checks,
            )
        )
    return records


def execute_canonical_hooks_eval(
    resolved_items: Sequence[ResolvedEvalItem],
    lane_specs: Sequence[LaneSpec],
    *,
    triage_context: DeckTriageContext,
    model: str,
    base_url: str,
    lane_temperatures: Mapping[str, float],
    max_tokens: int,
    max_attempts: int,
    llm_runner: LLMChatRunner | None = None,
    clock: Callable[[], float] = time.perf_counter,
) -> list[CardEvalRecord]:
    """Run independent per-lane local-AI Memory Hook generation with triage and anchor schemas."""
    owned_runner: LLMRunner | None = None
    active_runner: LLMChatRunner
    if llm_runner is not None:
        active_runner = llm_runner
    else:
        owned_runner = LLMRunner(base_url=base_url, model=model)
        active_runner = owned_runner

    spec_by_name = {spec.name: spec for spec in lane_specs}
    exec_order = [spec.name for spec in lane_specs]
    if "grounded" in spec_by_name and "vivid" in spec_by_name:
        g_idx = exec_order.index("grounded")
        v_idx = exec_order.index("vivid")
        if v_idx < g_idx:
            exec_order.remove("grounded")
            exec_order.insert(v_idx, "grounded")

    records: list[CardEvalRecord] = []
    try:
        for resolved in resolved_items:
            t0 = clock()
            is_homograph = (
                resolved.card.lemma in triage_context.multi_gender_noun_lemmas
            )
            results_by_lane: dict[str, Any] = {}
            checks_by_lane: dict[str, LaneCheckResult] = {}
            raw_by_lane: dict[str, str] = {}
            lane_errors: list[str] = []

            for lane_name in exec_order:
                spec = spec_by_name[lane_name]
                existing_grounded = ""
                if lane_name == "vivid":
                    if "grounded" in results_by_lane:
                        existing_grounded = results_by_lane["grounded"].hook
                    else:
                        existing_grounded = (resolved.card.mnemonic or "").strip()

                gen_res = generate_lane_hook(
                    resolved.card,
                    lane_name,
                    context=triage_context,
                    runner=active_runner,
                    temperature=lane_temperatures[lane_name],
                    max_tokens=max_tokens,
                    max_attempts=max(1, max_attempts),
                    existing_grounded=existing_grounded,
                    etymology_context=resolved.etymology_context,
                )
                results_by_lane[lane_name] = gen_res
                checks_by_lane[lane_name] = _check_from_lane_generation_result(
                    resolved,
                    spec,
                    gen_res,
                    is_multi_gender_homograph=is_homograph,
                )
                if gen_res.raw_response:
                    raw_by_lane[lane_name] = gen_res.raw_response
                if gen_res.error:
                    lane_errors.append(f"{lane_name}:{gen_res.error}")

            elapsed = max(0.0, clock() - t0)
            ordered_checks = {
                spec.name: checks_by_lane[spec.name] for spec in lane_specs
            }
            total_attempts = sum(r.attempts for r in results_by_lane.values())
            total_retries = sum(r.retries for r in results_by_lane.values())
            raw_blob = (
                json.dumps(raw_by_lane, ensure_ascii=False)
                if len(lane_specs) > 1
                else raw_by_lane.get(lane_specs[0].name, "")
            )
            records.append(
                CardEvalRecord(
                    canonical_key=resolved.card.canonical_key,
                    stratum=resolved.golden.stratum,
                    attempts=total_attempts,
                    retries=total_retries,
                    latency_s=elapsed,
                    lane_checks=ordered_checks,
                    raw_response=raw_blob,
                    error="; ".join(lane_errors) if lane_errors else None,
                )
            )
    finally:
        if owned_runner is not None:
            owned_runner.close()
    return records


def execute_local_llm_eval(
    resolved_items: Sequence[ResolvedEvalItem],
    rendered_pairs: Sequence[tuple[str, str, str]],
    lane_specs: Sequence[LaneSpec],
    *,
    task: str,
    model: str,
    base_url: str,
    temperature: float,
    max_tokens: int,
    max_attempts: int,
    llm_runner: LLMChatRunner | None = None,
    clock: Callable[[], float] = time.perf_counter,
    triage_context: DeckTriageContext | None = None,
) -> list[CardEvalRecord]:
    """Run local OpenAI-compatible LLM evaluation across resolved items and lanes."""
    response_schema = _build_response_schema(task, lane_specs)
    enforce_guards = task == "memory_hooks"
    owned_runner: LLMRunner | None = None
    active_runner: LLMChatRunner
    if llm_runner is not None:
        active_runner = llm_runner
    else:
        owned_runner = LLMRunner(base_url=base_url, model=model)
        active_runner = owned_runner
    records: list[CardEvalRecord] = []
    try:
        for resolved, (_, sys_p, usr_p) in zip(
            resolved_items, rendered_pairs, strict=True
        ):
            is_homograph = (
                resolved.card.lemma in triage_context.multi_gender_noun_lemmas
                if triage_context is not None
                else False
            )
            records.append(
                _evaluate_card_with_llm(
                    resolved,
                    system_prompt=sys_p,
                    user_prompt=usr_p,
                    lanes=lane_specs,
                    runner=active_runner,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    max_attempts=max(1, max_attempts),
                    response_schema=response_schema,
                    clock=clock,
                    enforce_generation_guards=enforce_guards,
                    is_multi_gender_homograph=is_homograph,
                )
            )
    finally:
        if owned_runner is not None:
            owned_runner.close()
    return records


_execute_local_llm_eval = execute_local_llm_eval


def run_eval(
    *,
    golden_set_path: Path,
    task: str | None = None,
    lanes: Sequence[LaneSpec | str] = ("mnemonic",),
    source_mode: str = "local_llm",
    cards_dir: Path = DEFAULT_CARDS_DIR,
    order_path: Path | None = DEFAULT_ORDER_PATH,
    wiktionary_db: Path | None = None,
    eval_dir: Path = DEFAULT_EVAL_DIR,
    run_id: str | None = None,
    model: str = "gemma-4-31b-it",
    base_url: str = "http://127.0.0.1:1234/v1",
    temperature: float | None = None,
    lane_temperatures: Mapping[str, float] | None = None,
    max_tokens: int = 450,
    max_attempts: int = 3,
    prompt_version: str | None = None,
    system_prompt: str | None = None,
    llm_runner: LLMChatRunner | None = None,
    deck_size: int = FULL_DECK_CARD_COUNT,
    git_info: tuple[str, bool] | None = None,
    timestamp: str | None = None,
    clock: Callable[[], float] = time.perf_counter,
) -> EvalRunResult:
    """Execute an evaluation run against a Golden Set and persist an immutable run folder."""
    if source_mode not in VALID_SOURCE_MODES:
        raise EvalValidationError(
            [
                f"Invalid source_mode {source_mode!r}; expected one of {sorted(VALID_SOURCE_MODES)}"
            ]
        )

    lane_specs: list[LaneSpec] = []
    seen_lanes: set[str] = set()
    for lane in lanes:
        spec = lane if isinstance(lane, LaneSpec) else LaneSpec(name=str(lane).strip())
        if not spec.name:
            raise EvalValidationError(["Lane names must be non-empty strings"])
        if spec.name in seen_lanes:
            raise EvalValidationError([f"Duplicate lane name: {spec.name!r}"])
        seen_lanes.add(spec.name)
        lane_specs.append(spec)
    if not lane_specs:
        raise EvalValidationError(["At least one output lane is required"])

    golden_set = load_golden_set(golden_set_path)
    resolved_task = (task or golden_set.task).strip()
    if not resolved_task:
        raise EvalValidationError(["Task name must be non-empty"])

    resolved_items, triage_ctx = _resolve_golden_items_with_context(
        golden_set,
        cards_dir=cards_dir,
        order_path=order_path,
        wiktionary_db=wiktionary_db,
    )

    lane_names = tuple(spec.name for spec in lane_specs)
    ts = timestamp or _default_timestamp()
    git_sha, git_dirty = git_info if git_info is not None else detect_git_state()

    def _resolve_run_dir(eff_model: str, prompt_sha: str) -> tuple[str, Path]:
        resolved_run_id = _validate_run_id(
            run_id
            if run_id is not None
            else _generate_run_id(
                timestamp=ts, model=eff_model, prompt_sha256=prompt_sha
            )
        )
        target_dir = Path(eval_dir) / resolved_task / resolved_run_id
        _assert_run_dir_absent(target_dir)
        return resolved_run_id, target_dir

    eff_lane_temps: dict[str, float] | None = None
    use_canonical_hooks_pipeline = (
        source_mode == "local_llm"
        and resolved_task == "memory_hooks"
        and system_prompt is None
        and all(spec.name in HOOK_LANES for spec in lane_specs)
    )

    if source_mode == "card_source":
        eff_model = "card_source"
        eff_temp: float | None = None
        eff_prompt_version = prompt_version or "card_source"
        descriptor = f"card_source:{resolved_task}:" + ",".join(
            f"{s.name}={s.resolved_card_field}" for s in lane_specs
        )
        sys_prompt_sha = hashlib.sha256(descriptor.encode("utf-8")).hexdigest()
        rendered_pairs = [
            (r.card.canonical_key, descriptor, r.card.canonical_key)
            for r in resolved_items
        ]
        prompt_sha = compute_prompt_sha256(rendered_pairs)
        eff_run_id, run_dir = _resolve_run_dir(eff_model, prompt_sha)
        records = _execute_card_source_eval(
            resolved_items,
            lane_specs,
            clock=clock,
            triage_context=triage_ctx,
        )
    elif use_canonical_hooks_pipeline:
        eff_model = model.strip() or "gemma-4-31b-it"
        per_lane_temp_overrides = dict(lane_temperatures or {})
        eff_lane_temps = {}
        for spec in lane_specs:
            if spec.name in per_lane_temp_overrides:
                eff_lane_temps[spec.name] = float(per_lane_temp_overrides[spec.name])
            elif temperature is not None:
                eff_lane_temps[spec.name] = float(temperature)
            else:
                eff_lane_temps[spec.name] = HOOK_LANES[spec.name].default_temperature
        unique_temps = set(eff_lane_temps.values())
        eff_temp = next(iter(unique_temps)) if len(unique_temps) == 1 else None
        eff_prompt_version = prompt_version or "memory_hooks_3lane_v1"
        sys_prompt_sha = compute_lanes_prompt_sha256(lane_names)

        rendered_pairs = []
        for r in resolved_items:
            is_homograph = r.card.lemma in triage_ctx.multi_gender_noun_lemmas
            partners = tuple(
                p
                for p in triage_ctx.homograph_partners_by_lemma.get(r.card.lemma, ())
                if p.canonical_key != r.card.canonical_key
            )
            for spec in lane_specs:
                decision = triage_card_for_lane(r.card, spec.name, triage_ctx)
                rendered_pairs.append(
                    (
                        f"{r.card.canonical_key}::{spec.name}",
                        build_lane_system_prompt(spec.name),
                        build_lane_user_prompt(
                            r.card,
                            spec.name,
                            decision,
                            existing_grounded=(
                                (r.card.mnemonic or "").strip()
                                if spec.name == "vivid"
                                else ""
                            ),
                            is_multi_gender_homograph=is_homograph,
                            homograph_partners=partners,
                            position=r.position,
                            etymology_context=r.etymology_context,
                        ),
                    )
                )
        prompt_sha = compute_prompt_sha256(rendered_pairs)
        eff_run_id, run_dir = _resolve_run_dir(eff_model, prompt_sha)
        records = execute_canonical_hooks_eval(
            resolved_items,
            lane_specs,
            triage_context=triage_ctx,
            model=eff_model,
            base_url=base_url,
            lane_temperatures=eff_lane_temps,
            max_tokens=max_tokens,
            max_attempts=max_attempts,
            llm_runner=llm_runner,
            clock=clock,
        )
    else:
        eff_model = model.strip() or "gemma-4-31b-it"
        eff_temp = 0.2 if temperature is None else float(temperature)
        eff_prompt_version = prompt_version or DEFAULT_PROMPT_VERSIONS.get(
            resolved_task, f"{resolved_task}_v1"
        )
        eff_system_prompt = (
            system_prompt
            if system_prompt is not None
            else default_system_prompt(resolved_task, lane_specs)
        )
        sys_prompt_sha = hashlib.sha256(eff_system_prompt.encode("utf-8")).hexdigest()
        rendered_pairs = [
            (
                r.card.canonical_key,
                eff_system_prompt,
                build_eval_user_prompt(r, task=resolved_task, lanes=lane_specs),
            )
            for r in resolved_items
        ]
        prompt_sha = compute_prompt_sha256(rendered_pairs)
        eff_run_id, run_dir = _resolve_run_dir(eff_model, prompt_sha)
        records = execute_local_llm_eval(
            resolved_items,
            rendered_pairs,
            lane_specs,
            task=resolved_task,
            model=eff_model,
            base_url=base_url,
            temperature=eff_temp,
            max_tokens=max_tokens,
            max_attempts=max_attempts,
            llm_runner=llm_runner,
            clock=clock,
            triage_context=triage_ctx,
        )

    layer1 = compute_layer1_summary(records, lanes=lane_names, deck_size=deck_size)
    manifest = RunManifest(
        schema_version=EVAL_RUN_SCHEMA_VERSION,
        run_id=eff_run_id,
        task=resolved_task,
        lane=lane_names[0] if len(lane_names) == 1 else ",".join(lane_names),
        lanes=lane_names,
        source_mode=source_mode,
        prompt_version=eff_prompt_version,
        prompt_sha256=prompt_sha,
        system_prompt_sha256=sys_prompt_sha,
        golden_set_path=Path(golden_set_path).as_posix(),
        golden_set_name=golden_set.name,
        golden_set_sha256=golden_set.sha256,
        generator_model=eff_model,
        temperature=eff_temp,
        git_sha=git_sha,
        git_dirty=git_dirty,
        timestamp=ts,
        item_count=len(records),
        deck_size=deck_size,
        lane_temperatures=eff_lane_temps,
    )
    _write_immutable_run_dir(run_dir, manifest=manifest, records=records, layer1=layer1)
    return EvalRunResult(
        run_dir=run_dir,
        manifest=manifest,
        records=tuple(records),
        layer1=layer1,
    )


def load_eval_run(run_dir: Path) -> EvalRunResult:
    """Load an immutable saved eval run folder back into typed structures."""
    root = Path(run_dir)
    manifest_path = root / "manifest.json"
    outputs_path = root / "outputs.json"
    layer1_path = root / "layer1_scores.json"
    for req in (manifest_path, outputs_path, layer1_path):
        if not req.is_file():
            raise EvalValidationError(
                [f"Incomplete eval run folder {root}: missing {req.name}"]
            )

    manifest_raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    outputs_raw = json.loads(outputs_path.read_text(encoding="utf-8"))
    layer1_raw = json.loads(layer1_path.read_text(encoding="utf-8"))

    manifest = RunManifest.from_dict(manifest_raw)
    records = tuple(
        CardEvalRecord.from_dict(rec) for rec in (outputs_raw.get("records") or [])
    )
    layer1 = Layer1Report.from_dict(layer1_raw)
    return EvalRunResult(
        run_dir=root, manifest=manifest, records=records, layer1=layer1
    )


def list_eval_runs(
    eval_dir: Path = DEFAULT_EVAL_DIR,
    *,
    task: str | None = None,
) -> list[EvalRunResult]:
    """Discover saved eval runs under `eval_dir`, sorted newest timestamp first."""
    root = Path(eval_dir)
    if not root.exists():
        return []
    task_dirs: list[Path]
    if task is not None:
        tdir = root / task
        task_dirs = [tdir] if tdir.is_dir() else []
    else:
        task_dirs = sorted(
            p
            for p in root.iterdir()
            if p.is_dir()
            and p.name not in {"calibrations", "comparisons"}
            and not p.name.startswith(".")
        )

    runs: list[EvalRunResult] = []
    for tdir in task_dirs:
        for candidate in sorted(p for p in tdir.iterdir() if p.is_dir()):
            if (candidate / "manifest.json").is_file() and (
                candidate / "layer1_scores.json"
            ).is_file():
                runs.append(load_eval_run(candidate))

    runs.sort(
        key=lambda r: (r.manifest.timestamp, r.manifest.run_id),
        reverse=True,
    )
    return runs


# ---------------------------------------------------------------------------
# Committed Baselines, Status Summary & Rich Formatting
# ---------------------------------------------------------------------------


def _opt_float_field(src: Mapping[str, Any], key: str) -> float | None:
    val = src.get(key)
    return None if val is None else float(val)


def _opt_int_field(src: Mapping[str, Any], key: str) -> int | None:
    val = src.get(key)
    return None if val is None else int(val)


def _copy_nested_mapping(raw: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(raw, Mapping):
        return {}
    return {str(k): dict(v) for k, v in raw.items() if isinstance(v, Mapping)}


@dataclass(frozen=True)
class BaselineLayer2Summary:
    """Compact calibrated Layer 2 judge summary stored inside a committed baseline YAML."""

    judge_id: str
    mode: str
    judge_models: tuple[str, ...]
    judge_prompt_version: str
    judge_prompt_sha256: str
    calibration_gate_passed: bool
    mean_accuracy: float | None
    mean_memorability: float | None
    mean_added_value: float | None
    mean_composite: float | None
    keep_rate: float | None
    tie_break_count: int
    disagreement_rate: float
    by_lane: dict[str, dict[str, Any]] = field(default_factory=dict)
    by_stratum: dict[str, dict[str, Any]] = field(default_factory=dict)
    calibrated_models: dict[str, dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> BaselineLayer2Summary:
        summary = data.get("summary")
        overall = (
            summary.get("overall")
            if isinstance(summary, Mapping)
            and isinstance(summary.get("overall"), Mapping)
            else {}
        )
        by_lane_raw = summary.get("by_lane") if isinstance(summary, Mapping) else None
        by_stratum_raw = (
            summary.get("by_stratum") if isinstance(summary, Mapping) else None
        )

        models_raw = data.get("judge_models")
        models = (
            tuple(str(m) for m in models_raw) if isinstance(models_raw, list) else ()
        )
        return cls(
            judge_id=str(data.get("judge_id") or ""),
            mode=str(data.get("mode") or ("panel" if len(models) > 1 else "single")),
            judge_models=models,
            judge_prompt_version=str(data.get("judge_prompt_version") or ""),
            judge_prompt_sha256=str(data.get("judge_prompt_sha256") or ""),
            calibration_gate_passed=bool(data.get("calibration_gate_passed", False)),
            mean_accuracy=_opt_float_field(overall, "mean_accuracy"),
            mean_memorability=_opt_float_field(overall, "mean_memorability"),
            mean_added_value=_opt_float_field(overall, "mean_added_value"),
            mean_composite=_opt_float_field(overall, "mean_composite"),
            keep_rate=_opt_float_field(overall, "keep_rate"),
            tie_break_count=int(overall.get("tie_break_count", 0)),
            disagreement_rate=float(overall.get("disagreement_rate", 0.0)),
            by_lane=_copy_nested_mapping(by_lane_raw),
            by_stratum=_copy_nested_mapping(by_stratum_raw),
            calibrated_models=_copy_nested_mapping(data.get("calibrated_models")),
        )


@dataclass(frozen=True)
class CommittedBaseline:
    """Compact champion baseline summary committed under `evals/baselines/<task>.yaml`."""

    task: str
    run_id: str
    lane: str
    lanes: tuple[str, ...]
    generator_model: str
    temperature: float | None
    prompt_version: str
    prompt_sha256: str
    golden_set_path: str
    golden_set_sha256: str
    promoted_at: str
    hard_qa_pass_rate: float | None
    must_skip_fp_rate: float | None
    must_generate_recall: float | None
    redundancy_rate: float | None
    mean_seconds_per_card: float | None
    projected_full_deck_hours: float | None
    path: Path
    schema_version: int = 1
    source_mode: str = ""
    golden_set_name: str = ""
    system_prompt_sha256: str = ""
    git_sha: str = ""
    git_dirty: bool = False
    run_timestamp: str = ""
    notes: str = ""
    retry_rate: float | None = None
    p95_seconds_per_card: float | None = None
    card_count: int | None = None
    layer1_by_lane: dict[str, dict[str, Any]] = field(default_factory=dict)
    layer1_by_stratum: dict[str, dict[str, Any]] = field(default_factory=dict)
    layer2: BaselineLayer2Summary | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], *, path: Path) -> CommittedBaseline:
        task = str(data.get("task") or path.stem)
        lane, lanes = _parse_lanes_field(data, default_lane="mnemonic")
        layer1 = data.get("layer1")
        overall = (
            layer1.get("overall")
            if isinstance(layer1, Mapping)
            and isinstance(layer1.get("overall"), Mapping)
            else {}
        )
        by_lane_raw = layer1.get("by_lane") if isinstance(layer1, Mapping) else None
        by_stratum_raw = (
            layer1.get("by_stratum") if isinstance(layer1, Mapping) else None
        )
        layer2_raw = data.get("layer2")
        layer2 = (
            BaselineLayer2Summary.from_dict(layer2_raw)
            if isinstance(layer2_raw, Mapping)
            else None
        )

        return cls(
            task=task,
            run_id=str(data.get("run_id") or "unknown"),
            lane=lane,
            lanes=lanes,
            generator_model=str(data.get("generator_model") or "unknown"),
            temperature=_opt_float_field(data, "temperature"),
            prompt_version=str(data.get("prompt_version") or "unknown"),
            prompt_sha256=str(data.get("prompt_sha256") or ""),
            golden_set_path=str(data.get("golden_set_path") or ""),
            golden_set_sha256=str(data.get("golden_set_sha256") or ""),
            promoted_at=str(data.get("promoted_at") or ""),
            hard_qa_pass_rate=_opt_float_field(overall, "hard_qa_pass_rate"),
            must_skip_fp_rate=_opt_float_field(overall, "must_skip_fp_rate"),
            must_generate_recall=_opt_float_field(overall, "must_generate_recall"),
            redundancy_rate=_opt_float_field(overall, "redundancy_rate"),
            mean_seconds_per_card=_opt_float_field(overall, "mean_seconds_per_card"),
            projected_full_deck_hours=_opt_float_field(
                overall, "projected_full_deck_hours"
            ),
            path=path,
            schema_version=int(data.get("schema_version", 1)),
            source_mode=str(data.get("source_mode") or ""),
            golden_set_name=str(data.get("golden_set_name") or ""),
            system_prompt_sha256=str(data.get("system_prompt_sha256") or ""),
            git_sha=str(data.get("git_sha") or ""),
            git_dirty=bool(data.get("git_dirty", False)),
            run_timestamp=str(data.get("run_timestamp") or ""),
            notes=str(data.get("notes") or ""),
            retry_rate=_opt_float_field(overall, "retry_rate"),
            p95_seconds_per_card=_opt_float_field(overall, "p95_seconds_per_card"),
            card_count=_opt_int_field(overall, "card_count"),
            layer1_by_lane=_copy_nested_mapping(by_lane_raw),
            layer1_by_stratum=_copy_nested_mapping(by_stratum_raw),
            layer2=layer2,
        )


@dataclass(frozen=True)
class RunJudgeStatus:
    """Compact Layer 2 judge + Calibration Gate snapshot for one saved eval run."""

    judge_id: str
    mode: str
    judge_models: tuple[str, ...]
    judge_prompt_version: str
    judge_prompt_sha256: str
    mean_composite: float | None
    keep_rate: float | None
    tie_break_count: int
    calibrated: bool
    uncalibrated_models: tuple[str, ...]
    failed_models: tuple[str, ...]
    self_judge_used: bool = False


@dataclass(frozen=True)
class CalibrationSummaryEntry:
    """Typed Calibration Gate registry entry surfaced by `anki-german eval status`."""

    judge_model: str
    judge_prompt_version: str
    judge_prompt_sha256: str
    passed: bool
    percent_agreement: float
    cohens_kappa: float | None
    spearman_rho: float | None
    sample_size: int
    timestamp: str


@dataclass(frozen=True)
class TaskEvalStatus:
    """Status snapshot for one eval task combining committed baseline, runs, and judge calibration."""

    task: str
    baseline: CommittedBaseline | None
    latest_runs: tuple[EvalRunResult, ...]
    recommended_next_step: str
    run_judges: dict[str, RunJudgeStatus] = field(default_factory=dict)
    active_judge: RunJudgeStatus | None = None
    active_judge_run_id: str | None = None
    active_judge_calibrated: bool = False


@dataclass(frozen=True)
class EvalStatusSummary:
    """Top-level summary printed by `anki-german eval status`."""

    eval_dir: Path
    baselines_dir: Path
    tasks: tuple[TaskEvalStatus, ...]
    recommended_next_step: str
    calibrated_judges: tuple[CalibrationSummaryEntry, ...] = ()


def load_committed_baselines(
    baselines_dir: Path = DEFAULT_BASELINES_DIR,
    *,
    task: str | None = None,
) -> dict[str, CommittedBaseline]:
    """Load committed champion baseline summaries from `evals/baselines/<task>.yaml`."""
    root = Path(baselines_dir)
    if not root.exists():
        return {}
    baselines: dict[str, CommittedBaseline] = {}
    for path in sorted(root.glob("*.yaml")):
        raw = yaml.load(path.read_text(encoding="utf-8"), Loader=_YAML_SAFE_LOADER)
        if not isinstance(raw, Mapping):
            continue
        base = CommittedBaseline.from_dict(raw, path=path)
        if task is not None and base.task != task:
            continue
        baselines[base.task] = base
    return baselines


def _recommend_next_step_for_task(
    task: str,
    baseline: CommittedBaseline | None,
    runs: Sequence[EvalRunResult],
    *,
    latest_run_judge: RunJudgeStatus | None = None,
    active_judge: RunJudgeStatus | None = None,
    active_judge_run_id: str | None = None,
) -> str:
    if not runs:
        if baseline is not None:
            return (
                f"Committed baseline '{baseline.run_id}' exists for '{task}', "
                "but no local runs are saved yet. Run `anki-german eval run` to evaluate a new candidate."
            )
        return (
            f"No evaluation runs found for '{task}'. Start with a zero-LLM Card Source baseline: "
            "`anki-german eval run --golden-set <path> --source card-source`."
        )

    latest = runs[0]
    ov = latest.layer1.overall
    has_qa_issue = ov.hard_qa_pass_rate < 1.0
    has_fp_issue = ov.must_skip_fp_rate is not None and ov.must_skip_fp_rate > 0.0
    has_recall_issue = (
        ov.must_generate_recall is not None and ov.must_generate_recall < 1.0
    )

    if has_qa_issue or has_fp_issue or has_recall_issue:
        details: list[str] = []
        if has_qa_issue:
            details.append(f"Hard QA {ov.hard_qa_pass_rate * 100:.1f}%")
        if has_fp_issue and ov.must_skip_fp_rate is not None:
            details.append(f"Must-Skip FP {ov.must_skip_fp_rate * 100:.1f}%")
        if has_recall_issue and ov.must_generate_recall is not None:
            details.append(f"Must-Gen Recall {ov.must_generate_recall * 100:.1f}%")
        return (
            f"Latest run '{latest.manifest.run_id}' has Layer 1 issues ({', '.join(details)}). "
            "Tighten the prompt or inspect failing outputs, then re-run `anki-german eval run` before judging or promoting."
        )

    if latest_run_judge is not None and latest_run_judge.self_judge_used:
        models_label = ", ".join(latest_run_judge.judge_models)
        return (
            f"Latest run '{latest.manifest.run_id}' was scored with same-model self-judging "
            f"({models_label} via --allow-self-judge) and is NON-PROMOTABLE for automated gating. "
            f"Re-judge with a distinct Cross-Model Judge or Judge Panel "
            f"(`anki-german eval judge {latest.manifest.run_id} --judge-model <cross-model>` "
            "or `--judge-models <m1>,<m2>`) before promoting."
        )

    if latest_run_judge is not None and not latest_run_judge.calibrated:
        models_label = ", ".join(latest_run_judge.judge_models)
        reason = (
            "failed Calibration Gate"
            if latest_run_judge.failed_models
            else "is UNCALIBRATED"
        )
        return (
            f"Active Cross-Model Judge ({models_label}, prompt {latest_run_judge.judge_prompt_version}) "
            f"on '{latest.manifest.run_id}' {reason} and cannot satisfy automated gating checks. "
            f"Run `anki-german eval rate {latest.manifest.run_id}` to rate outputs and "
            f"`anki-german eval calibrate {latest.manifest.run_id}` to pass the Calibration Gate."
        )

    if latest_run_judge is not None and latest_run_judge.tie_break_count > 0:
        return (
            f"Calibrated Judge Panel for '{latest.manifest.run_id}' flagged "
            f"{latest_run_judge.tie_break_count} disagreement item(s) for human tie-break. "
            "Review the tie-break queue before deciding whether to promote."
        )

    if (
        latest_run_judge is None
        and active_judge is not None
        and active_judge.self_judge_used
        and active_judge_run_id is not None
    ):
        models_label = ", ".join(active_judge.judge_models)
        return (
            f"Latest run '{latest.manifest.run_id}' has not been judged yet, and the most recent "
            f"judge artifact on '{active_judge_run_id}' ({models_label}) used --allow-self-judge "
            "(NON-PROMOTABLE). Judge the latest run with a distinct Cross-Model Judge or Judge Panel: "
            f"`anki-german eval judge {latest.manifest.run_id} --judge-model <cross-model>` "
            "or `--judge-models <m1>,<m2>`."
        )

    if (
        latest_run_judge is None
        and active_judge is not None
        and not active_judge.calibrated
        and active_judge_run_id is not None
    ):
        models_label = ", ".join(active_judge.judge_models)
        reason = (
            "failed Calibration Gate"
            if active_judge.failed_models
            else "is UNCALIBRATED"
        )
        return (
            f"Latest run '{latest.manifest.run_id}' has not been judged yet, and active judge "
            f"({models_label}, run '{active_judge_run_id}') {reason} and cannot satisfy automated gating. "
            f"Calibrate via `anki-german eval rate {active_judge_run_id}` + "
            f"`anki-german eval calibrate {active_judge_run_id}`, or judge the latest run with "
            f"`anki-german eval judge {latest.manifest.run_id} --judge-model <cross-model>`."
        )

    if all(r.manifest.source_mode == "card_source" for r in runs):
        if baseline is not None and latest.manifest.run_id != baseline.run_id:
            return (
                f"Card Source run '{latest.manifest.run_id}' is recorded alongside committed baseline "
                f"'{baseline.run_id}'. Run a local model candidate with `anki-german eval run --golden-set "
                f"{latest.manifest.golden_set_path} --model <local-model>` to compare."
            )
        return (
            f"Card Source baseline '{latest.manifest.run_id}' is recorded and clean. "
            f"Next, evaluate a local model candidate with `anki-german eval run --golden-set "
            f"{latest.manifest.golden_set_path} --model <local-model>`."
        )

    if baseline is None:
        if latest_run_judge is not None and latest_run_judge.calibrated:
            return (
                f"Latest candidate '{latest.manifest.run_id}' passed Layer 1 checks and was scored by "
                f"calibrated judge ({', '.join(latest_run_judge.judge_models)}). "
                f"Promote with `anki-german eval promote {latest.manifest.run_id}` to record evals/baselines/{task}.yaml."
            )
        return (
            f"Latest candidate '{latest.manifest.run_id}' passed Layer 1 checks, and no committed baseline "
            f"exists yet for '{task}'. Run `anki-german eval judge {latest.manifest.run_id} --judge-model <cross-model>` "
            f"(and calibrate) before promoting with `anki-german eval promote {latest.manifest.run_id}`."
        )

    if latest.manifest.run_id != baseline.run_id:
        if latest_run_judge is None:
            return (
                f"Candidate '{latest.manifest.run_id}' is newer than committed baseline '{baseline.run_id}' "
                f"and has not been judged yet. Run `anki-german eval judge {latest.manifest.run_id} "
                f"--judge-model <cross-model>` or diff Layer 1 with `anki-german eval compare {latest.manifest.run_id}`."
            )
        return (
            f"Candidate '{latest.manifest.run_id}' is newer than committed baseline '{baseline.run_id}'. "
            f"Compare via `anki-german eval compare {latest.manifest.run_id}` (add `--html` for Blind A/B review) "
            f"before promoting with `anki-german eval promote {latest.manifest.run_id}`."
        )

    return (
        f"Committed baseline '{baseline.run_id}' matches the latest run. "
        "Change a prompt, temperature, or local model and run `anki-german eval run` to test a new candidate."
    )


def build_eval_status(
    *,
    eval_dir: Path = DEFAULT_EVAL_DIR,
    baselines_dir: Path = DEFAULT_BASELINES_DIR,
    task: str | None = None,
    limit: int = 5,
) -> EvalStatusSummary:
    """Inspect saved runs, committed baselines, and Layer 2 Calibration Gate status."""
    from anki_german.eval_judge import (
        check_judge_artifact_calibration,
        list_judge_runs,
        load_calibration_registry,
    )

    runs = list_eval_runs(eval_dir, task=task)
    baselines = load_committed_baselines(baselines_dir, task=task)
    registry = load_calibration_registry(eval_dir=eval_dir)
    cal_summaries = tuple(
        CalibrationSummaryEntry(
            judge_model=rec.judge_model,
            judge_prompt_version=rec.judge_prompt_version,
            judge_prompt_sha256=rec.judge_prompt_sha256,
            passed=rec.metrics.passed,
            percent_agreement=rec.metrics.percent_agreement,
            cohens_kappa=rec.metrics.cohens_kappa,
            spearman_rho=rec.metrics.spearman_rho,
            sample_size=rec.metrics.sample_size,
            timestamp=rec.timestamp,
        )
        for rec in registry
    )

    runs_by_task: dict[str, list[EvalRunResult]] = {}
    for run in runs:
        runs_by_task.setdefault(run.manifest.task, []).append(run)

    task_names = sorted(set(runs_by_task.keys()) | set(baselines.keys()))
    if not task_names:
        return EvalStatusSummary(
            eval_dir=Path(eval_dir),
            baselines_dir=Path(baselines_dir),
            tasks=(),
            recommended_next_step=(
                "No evaluation runs found yet. Start by recording a zero-LLM Card Source baseline: "
                "`anki-german eval run --golden-set evals/golden/memory_hooks_v1.yaml --source card-source`."
            ),
            calibrated_judges=cal_summaries,
        )

    task_statuses: list[TaskEvalStatus] = []
    for tname in task_names:
        t_runs = runs_by_task.get(tname, [])[: max(1, limit)]
        t_base = baselines.get(tname)
        run_judges: dict[str, RunJudgeStatus] = {}
        active_judge: RunJudgeStatus | None = None
        active_judge_run_id: str | None = None
        for run in t_runs:
            j_runs = list_judge_runs(run.run_dir)
            if not j_runs:
                continue
            latest_j = j_runs[0]
            cal_chk = check_judge_artifact_calibration(latest_j, eval_dir=eval_dir)
            rj = RunJudgeStatus(
                judge_id=latest_j.judge_id,
                mode=latest_j.mode,
                judge_models=latest_j.judge_models,
                judge_prompt_version=latest_j.judge_prompt_version,
                judge_prompt_sha256=latest_j.judge_prompt_sha256,
                mean_composite=latest_j.summary.overall.mean_composite,
                keep_rate=latest_j.summary.overall.keep_rate,
                tie_break_count=latest_j.summary.overall.tie_break_count,
                calibrated=cal_chk.calibrated,
                uncalibrated_models=cal_chk.uncalibrated_models,
                failed_models=cal_chk.failed_models,
                self_judge_used=latest_j.self_judge_used,
            )
            run_judges[run.manifest.run_id] = rj
            if active_judge is None:
                active_judge = rj
                active_judge_run_id = run.manifest.run_id

        latest_run_judge = run_judges.get(t_runs[0].manifest.run_id) if t_runs else None
        t_next = _recommend_next_step_for_task(
            tname,
            t_base,
            t_runs,
            latest_run_judge=latest_run_judge,
            active_judge=active_judge,
            active_judge_run_id=active_judge_run_id,
        )
        task_statuses.append(
            TaskEvalStatus(
                task=tname,
                baseline=t_base,
                latest_runs=tuple(t_runs),
                recommended_next_step=t_next,
                run_judges=run_judges,
                active_judge=active_judge,
                active_judge_run_id=active_judge_run_id,
                active_judge_calibrated=(
                    active_judge.calibrated if active_judge is not None else False
                ),
            )
        )

    return EvalStatusSummary(
        eval_dir=Path(eval_dir),
        baselines_dir=Path(baselines_dir),
        tasks=tuple(task_statuses),
        recommended_next_step=task_statuses[0].recommended_next_step,
        calibrated_judges=cal_summaries,
    )


def parse_lane_option(raw: str) -> LaneSpec:
    """Parse `--lane <name>` or `--lane <name>=<card_field>` into a `LaneSpec`."""
    text = raw.strip()
    if not text:
        raise EvalValidationError(["--lane value must be non-empty"])
    if "=" in text:
        name, field_path = text.split("=", 1)
        name = name.strip()
        field_path = field_path.strip()
        if not name or not field_path:
            raise EvalValidationError(
                [f"Invalid --lane mapping {raw!r}; expected '<lane>=<card_field>'"]
            )
        return LaneSpec(name=name, card_field=field_path)
    return LaneSpec(name=text)


def _fmt_pct(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value * 100:.1f}%"


def _fmt_eta(hours: float | None) -> str:
    if hours is None:
        return "n/a"
    if hours < 0.01:
        return f"{hours * 3600:.1f}s"
    return f"{hours:.2f}h"


def render_eval_run_summary(console: Any, result: EvalRunResult) -> None:
    """Render a concise Rich summary for a completed `anki-german eval run`."""
    from rich.table import Table

    m = result.manifest
    ov = result.layer1.overall
    console.print(
        f"[green]Saved immutable eval run:[/green] {result.run_dir} "
        f"(task={m.task}, lanes={','.join(m.lanes)}, source={m.source_mode}, model={m.generator_model})"
    )
    console.print(
        f"  Prompt: {m.prompt_version} (sha256={m.prompt_sha256[:12]}) | "
        f"Golden Set: {m.golden_set_name} (sha256={m.golden_set_sha256[:12]}) | "
        f"Git: {m.git_sha[:10]}{' [dirty]' if m.git_dirty else ''}"
    )

    table = Table(
        title=f"Layer 1 Metrics ({m.run_id} · {ov.card_count} cards · 5,141-card ETA {_fmt_eta(ov.projected_full_deck_hours)})"
    )
    table.add_column("Slice")
    table.add_column("Cards", justify="right")
    table.add_column("Hard QA", justify="right")
    table.add_column("Must-Skip FP", justify="right")
    table.add_column("Must-Gen Recall", justify="right")
    table.add_column("Redundant", justify="right")
    table.add_column("Retry", justify="right")
    table.add_column("Mean / p95 s", justify="right")

    def _add_row(label: str, metrics: Layer1Metrics) -> None:
        table.add_row(
            label,
            str(metrics.card_count),
            _fmt_pct(metrics.hard_qa_pass_rate),
            _fmt_pct(metrics.must_skip_fp_rate),
            _fmt_pct(metrics.must_generate_recall),
            _fmt_pct(metrics.redundancy_rate),
            _fmt_pct(metrics.retry_rate),
            f"{metrics.mean_seconds_per_card:.2f}s / {metrics.p95_seconds_per_card:.2f}s",
        )

    _add_row("overall", ov)
    for lane_name, l_metrics in result.layer1.by_lane.items():
        _add_row(f"lane:{lane_name}", l_metrics)
    for stratum_name, s_metrics in result.layer1.by_stratum.items():
        _add_row(f"stratum:{stratum_name}", s_metrics)

    console.print(table)


def render_eval_status(console: Any, status: EvalStatusSummary) -> None:
    """Render a plain-English Rich summary for `anki-german eval status`."""
    from rich.table import Table

    if not status.tasks:
        console.print(
            "[yellow]No evaluation runs or committed baselines found.[/yellow]"
        )
        console.print(
            f"[bold]Recommended next step:[/bold] {status.recommended_next_step}"
        )
        return

    for tstat in status.tasks:
        console.print(f"\n[bold]Task: {tstat.task}[/bold]")
        if tstat.baseline is None:
            console.print(
                f"  Baseline: [yellow]No committed baseline yet[/yellow] "
                f"(expected at {status.baselines_dir / f'{tstat.task}.yaml'})"
            )
        else:
            b = tstat.baseline
            judge_part = ""
            if b.layer2 is not None:
                b_comp = (
                    f"{b.layer2.mean_composite:.2f}/5"
                    if b.layer2.mean_composite is not None
                    else "n/a"
                )
                b_tag = "CAL" if b.layer2.calibration_gate_passed else "UNCAL"
                judge_part = (
                    f" | Judge={b_comp} (Keep {_fmt_pct(b.layer2.keep_rate)}, {b_tag})"
                )
            console.print(
                f"  Baseline: [green]{b.run_id}[/green] | model={b.generator_model} | "
                f"prompt={b.prompt_version} | lane={b.lane} | "
                f"Hard QA={_fmt_pct(b.hard_qa_pass_rate)} | "
                f"Must-Skip FP={_fmt_pct(b.must_skip_fp_rate)} | "
                f"Must-Gen Recall={_fmt_pct(b.must_generate_recall)} | "
                f"5,141 ETA={_fmt_eta(b.projected_full_deck_hours)}{judge_part}"
            )
            latest_cand = next(
                (
                    r
                    for r in tstat.latest_runs
                    if r.manifest.run_id != b.run_id
                    and (not b.run_timestamp or r.manifest.timestamp >= b.run_timestamp)
                ),
                None,
            )
            if latest_cand is not None:
                cm = latest_cand.manifest
                cov = latest_cand.layer1.overall
                cand_j = tstat.run_judges.get(cm.run_id)
                cand_j_part = ""
                if cand_j is not None and cand_j.mean_composite is not None:
                    if cand_j.self_judge_used:
                        cand_j_tag = "SELF-JUDGE / NON-PROMOTABLE"
                    elif cand_j.calibrated:
                        cand_j_tag = "CAL"
                    else:
                        cand_j_tag = "UNCAL"
                    cand_j_part = (
                        f" | Judge={cand_j.mean_composite:.2f}/5 ({cand_j_tag})"
                    )
                console.print(
                    f"  Latest Candidate: [cyan]{cm.run_id}[/cyan] | model={cm.generator_model} | "
                    f"prompt={cm.prompt_version} | lane={cm.lane} | "
                    f"Hard QA={_fmt_pct(cov.hard_qa_pass_rate)} | "
                    f"Must-Skip FP={_fmt_pct(cov.must_skip_fp_rate)} | "
                    f"Must-Gen Recall={_fmt_pct(cov.must_generate_recall)} | "
                    f"5,141 ETA={_fmt_eta(cov.projected_full_deck_hours)}{cand_j_part}"
                )

        if tstat.active_judge is not None:
            aj = tstat.active_judge
            models_str = ", ".join(aj.judge_models)
            run_suffix = (
                f" | run={tstat.active_judge_run_id}"
                if tstat.active_judge_run_id
                else ""
            )
            if aj.self_judge_used:
                cal_badge = (
                    "[red]SELF-JUDGED / NON-PROMOTABLE "
                    "(cannot satisfy automated gating; re-judge with a distinct Cross-Model Judge or Judge Panel)[/red]"
                )
            elif aj.calibrated:
                cal_badge = "[green]CALIBRATED (Gate PASSED)[/green]"
            elif aj.failed_models:
                cal_badge = (
                    "[red]CALIBRATION FAILED (cannot satisfy automated gating)[/red]"
                )
            else:
                cal_badge = "[red]UNCALIBRATED (cannot satisfy automated gating)[/red]"
            console.print(
                f"  Active Cross-Model Judge: {models_str}{run_suffix} | "
                f"prompt={aj.judge_prompt_version} ({aj.judge_prompt_sha256[:8]}) | "
                f"Calibration Gate: {cal_badge}"
            )
        else:
            console.print(
                "  Active Cross-Model Judge: [yellow]None run yet (uncalibrated)[/yellow]"
            )

        if tstat.latest_runs:
            table = Table(title=f"Latest Runs ({tstat.task})")
            table.add_column("Run ID")
            table.add_column("Model / Source")
            table.add_column("Lanes")
            table.add_column("Prompt")
            table.add_column("Hard QA", justify="right")
            table.add_column("Skip FP", justify="right")
            table.add_column("Gen Recall", justify="right")
            table.add_column("Redund.", justify="right")
            table.add_column("Mean s", justify="right")
            table.add_column("5,141 ETA", justify="right")
            table.add_column("Judge", justify="right")
            for run in tstat.latest_runs:
                rm = run.manifest
                rov = run.layer1.overall
                rj = tstat.run_judges.get(rm.run_id)
                if rj is None:
                    judge_cell = "—"
                else:
                    comp_s = (
                        f"{rj.mean_composite:.2f}/5"
                        if rj.mean_composite is not None
                        else "n/a"
                    )
                    if rj.self_judge_used:
                        tag = "SELF/NON-PROMOTABLE"
                    elif rj.calibrated:
                        tag = "CAL"
                    else:
                        tag = "UNCAL"
                    tb = f" TB:{rj.tie_break_count}" if rj.tie_break_count > 0 else ""
                    judge_cell = f"{comp_s} [{tag}]{tb}"
                run_id_label = (
                    f"{rm.run_id} [baseline]"
                    if tstat.baseline is not None and rm.run_id == tstat.baseline.run_id
                    else rm.run_id
                )
                table.add_row(
                    run_id_label,
                    rm.generator_model,
                    ",".join(rm.lanes),
                    rm.prompt_version,
                    _fmt_pct(rov.hard_qa_pass_rate),
                    _fmt_pct(rov.must_skip_fp_rate),
                    _fmt_pct(rov.must_generate_recall),
                    _fmt_pct(rov.redundancy_rate),
                    f"{rov.mean_seconds_per_card:.2f}s",
                    _fmt_eta(rov.projected_full_deck_hours),
                    judge_cell,
                )
            console.print(table)
        else:
            console.print("  Saved runs: none")

        console.print(
            f"  [bold]Recommended next step:[/bold] {tstat.recommended_next_step}"
        )

    if status.calibrated_judges:
        cal_table = Table(title="Calibration Gate Registry")
        cal_table.add_column("Judge Model")
        cal_table.add_column("Prompt")
        cal_table.add_column("N", justify="right")
        cal_table.add_column("Agree", justify="right")
        cal_table.add_column("Kappa", justify="right")
        cal_table.add_column("Spearman", justify="right")
        cal_table.add_column("Gate")
        for entry in status.calibrated_judges:
            gate_txt = "[green]PASSED[/green]" if entry.passed else "[red]FAILED[/red]"
            kappa_s = (
                "n/a" if entry.cohens_kappa is None else f"{entry.cohens_kappa:.3f}"
            )
            sp_s = "n/a" if entry.spearman_rho is None else f"{entry.spearman_rho:.3f}"
            cal_table.add_row(
                entry.judge_model,
                f"{entry.judge_prompt_version} ({entry.judge_prompt_sha256[:8]})",
                str(entry.sample_size),
                _fmt_pct(entry.percent_agreement),
                kappa_s,
                sp_s,
                gate_txt,
            )
        console.print(cal_table)
