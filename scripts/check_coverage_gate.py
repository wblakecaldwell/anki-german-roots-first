#!/usr/bin/env python3
"""Enforce REQ-CODE-06 line coverage thresholds from pytest-cov JSON output.

Asserts:
- Overall coverage across `src/anki_german/` >= 85.0%
- Each of the 6 core deterministic modules (`wiktionary.py`, `vocab.py`,
  `compounds.py`, `order.py`, `verify.py`, `store.py`) >= 90.0%
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

CORE_DETERMINISTIC_MODULES: tuple[str, ...] = (
    "src/anki_german/wiktionary.py",
    "src/anki_german/vocab.py",
    "src/anki_german/compounds.py",
    "src/anki_german/order.py",
    "src/anki_german/verify.py",
    "src/anki_german/store.py",
)

DEFAULT_MIN_OVERALL_PCT = 85.0
DEFAULT_MIN_CORE_PCT = 90.0


@dataclass(frozen=True)
class CoverageGateResult:
    """Result of evaluating pytest-cov JSON output against REQ-CODE-06 thresholds."""

    passed: bool
    overall_pct: float
    min_overall_pct: float
    min_core_pct: float
    module_pcts: dict[str, float | None]
    failures: list[str]


def _normalize_cov_path(raw: str) -> str:
    return raw.replace("\\", "/")


def _find_module_pct(files_map: dict[str, dict], target_rel: str) -> float | None:
    norm_target = _normalize_cov_path(target_rel)
    for raw_path, info in files_map.items():
        norm = _normalize_cov_path(raw_path)
        if norm == norm_target or norm.endswith("/" + norm_target):
            summary = info.get("summary") or {}
            pct = summary.get("percent_covered")
            if pct is not None:
                return float(pct)
    return None


def evaluate_coverage_gate(
    coverage_json_path: Path,
    *,
    min_overall_pct: float = DEFAULT_MIN_OVERALL_PCT,
    min_core_pct: float = DEFAULT_MIN_CORE_PCT,
    core_modules: Sequence[str] = CORE_DETERMINISTIC_MODULES,
) -> CoverageGateResult:
    """Evaluate a pytest-cov JSON report against overall and per-core-module thresholds."""
    data = json.loads(Path(coverage_json_path).read_text(encoding="utf-8"))
    overall_pct = float((data.get("totals") or {}).get("percent_covered", 0.0))
    files_map = data.get("files") or {}

    failures: list[str] = []
    if overall_pct < min_overall_pct:
        failures.append(
            f"Overall coverage {overall_pct:.2f}% is below minimum {min_overall_pct:.1f}%"
        )

    module_pcts: dict[str, float | None] = {}
    for mod in core_modules:
        pct = _find_module_pct(files_map, mod)
        module_pcts[mod] = pct
        if pct is None:
            failures.append(
                f"Core module {mod} is missing from coverage report {coverage_json_path}"
            )
        elif pct < min_core_pct:
            failures.append(
                f"Core module {mod} coverage {pct:.2f}% is below minimum {min_core_pct:.1f}%"
            )

    return CoverageGateResult(
        passed=not failures,
        overall_pct=overall_pct,
        min_overall_pct=min_overall_pct,
        min_core_pct=min_core_pct,
        module_pcts=module_pcts,
        failures=failures,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify overall (>=85%) and 6-core-module (>=90%) pytest-cov thresholds."
    )
    parser.add_argument(
        "coverage_json",
        nargs="?",
        default="coverage.json",
        help="Path to pytest-cov JSON report (default: coverage.json).",
    )
    parser.add_argument(
        "--min-overall",
        type=float,
        default=DEFAULT_MIN_OVERALL_PCT,
        help="Minimum overall coverage percent (default: 85.0).",
    )
    parser.add_argument(
        "--min-core",
        type=float,
        default=DEFAULT_MIN_CORE_PCT,
        help="Minimum per-core-module coverage percent (default: 90.0).",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    cov_path = Path(args.coverage_json)
    if not cov_path.is_file():
        print(f"ERROR: coverage JSON report not found: {cov_path}", file=sys.stderr)
        return 1

    res = evaluate_coverage_gate(
        cov_path,
        min_overall_pct=args.min_overall,
        min_core_pct=args.min_core,
    )

    print("REQ-CODE-06 Coverage Gate Report")
    print("--------------------------------")
    overall_status = "PASS" if res.overall_pct >= res.min_overall_pct else "FAIL"
    print(
        f"Overall src/anki_german/: {res.overall_pct:6.2f}% "
        f"(min {res.min_overall_pct:.1f}%) [{overall_status}]"
    )
    for mod, pct in res.module_pcts.items():
        if pct is None:
            print(f"  {mod:<32} MISSING  (min {res.min_core_pct:.1f}%) [FAIL]")
        else:
            st = "PASS" if pct >= res.min_core_pct else "FAIL"
            print(f"  {mod:<32} {pct:6.2f}%  (min {res.min_core_pct:.1f}%) [{st}]")

    if not res.passed:
        print("\nCoverage gate FAILED:", file=sys.stderr)
        for msg in res.failures:
            print(f"  - {msg}", file=sys.stderr)
        return 1

    print("\nCoverage gate PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
