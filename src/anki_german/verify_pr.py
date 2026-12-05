"""Local hardware PR verification workflow (`anki-german verify-pr <PR#>`, REQ-CODE-08).

Inspects PR diffs at per-card YAML field granularity, classifies into Tier 0/1/2,
runs offline invariants and (when required) local Apple Silicon Qwen3-TTS + MLX German ASR
or local LLM smoke checks, posts/updates a sticky structured PR comment, and sets the
commit-pinned `local-hardware-verify` GitHub status check on `head_sha`.
"""

from __future__ import annotations

import base64
import json
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from anki_german.asr import (
    PRIMARY_ASR_MODEL,
    SECOND_OPINION_ASR_MODEL,
    verify_audio_batch,
)
from anki_german.audio import (
    DEFAULT_QWEN3_AUDIO_DIR,
    DEFAULT_QWEN3_MODEL_ID,
    DEFAULT_QWEN3_REF_TEXT,
    DEFAULT_QWEN3_REF_WAV,
    DEFAULT_QWEN3_TEMPO,
    DEFAULT_QWEN3_VOICE_ID,
    DUAL_SEPARABILITY_VERBS,
    EXPECTED_QWEN3_REF_WAV_SHA256,
    AudioClipJob,
    build_card_audio_job,
    compute_mp3_acoustics,
    extract_sent_override,
    extract_separability,
    extract_word_override,
    format_tts_word,
    generate_qwen3_audio_batch,
    verify_reference_voice,
)
from anki_german.eval_engine import (
    GoldenSet,
    GoldenSetItem,
    LaneSpec,
    LLMChatRunner,
    ResolvedEvalItem,
    build_eval_user_prompt,
    default_system_prompt,
    execute_canonical_hooks_eval,
    execute_local_llm_eval,
    load_golden_set,
    resolve_golden_items,
)
from anki_german.mnemonics import (
    CANONICAL_HOOK_LANES,
    HOOK_LANES,
    DeckTriageContext,
    build_deck_triage_context,
)
from anki_german.store import (
    DEFAULT_CARDS_DIR,
    DEFAULT_ORDER_PATH,
    Card,
    DeckOrder,
    load_cards,
    load_order,
    validate_deck,
)

DEFAULT_REPO = "wblakecaldwell/anki-german-roots-first"
STATUS_CONTEXT = "local-hardware-verify"
STICKY_COMMENT_MARKER = "<!-- anki-german:verify-pr -->"

AUDIO_PIPELINE_FILES: frozenset[str] = frozenset(
    {
        "src/anki_german/audio.py",
        "src/anki_german/asr.py",
    }
)
AUDIO_VOICE_ASSETS_PREFIX = "assets/voices/"
ENRICH_PIPELINE_FILES: frozenset[str] = frozenset(
    {
        "src/anki_german/enrich.py",
    }
)
EVAL_PIPELINE_FILES: frozenset[str] = frozenset(
    {
        "src/anki_german/enrich.py",
        "src/anki_german/regenerate.py",
        "src/anki_german/eval_engine.py",
        "src/anki_german/eval_judge.py",
        "src/anki_german/mnemonics.py",
    }
)
EVAL_PROMPTS_PREFIX = "evals/prompts/"
DEFAULT_EVAL_GOLDEN_SET = Path("evals/golden/memory_hooks_v1.yaml")
DEFAULT_EVAL_SMOKE_COUNT = 12

_AUDIO_MORPHOLOGY_KEYS: frozenset[str] = frozenset(
    {
        "gender",
        "article",
        "plural",
        "plural_only",
        "adjectival",
        "definite_nom",
        "definite_sg",
        "reflexive",
        "separable",
    }
)

_YAML_SAFE_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


class UntrustedCodeChangesError(RuntimeError):
    """Raised when Tier 2 pipeline code changed without `--allow-code-changes`."""


class CheckoutMismatchError(RuntimeError):
    """Raised when local git HEAD != PR head_sha or tracked deck/evals/src/tests/scripts tree is dirty."""


CHECKOUT_CLEAN_PATHS: tuple[str, ...] = ("deck", "evals", "src", "tests", "scripts")


@dataclass(frozen=True)
class CardDiff:
    """Per-card field-level diff extracted from a changed `deck/cards/*.yaml` shard."""

    canonical_key: str
    shard_path: str
    change_type: str  # "added" | "modified" | "removed"
    changed_fields: tuple[str, ...]
    audio_clips: tuple[str, ...]  # subset of ("word", "sent")


@dataclass(frozen=True)
class PRClassification:
    """Deterministic Tier 0 / 1 / 2 classification for a PR diff."""

    tier: int
    tier_label: str
    changed_files: tuple[str, ...]
    card_diffs: tuple[CardDiff, ...]
    audio_clips: tuple[tuple[str, str], ...]
    run_audio_smoke: bool
    run_enrich_smoke: bool
    requires_code_approval: bool
    pipeline_code_files: tuple[str, ...]
    run_eval_smoke: bool = False


def _normalize_repo_path(path: str) -> str:
    return path.replace("\\", "/").lstrip("./")


def is_card_shard_path(path: str) -> bool:
    norm = _normalize_repo_path(path)
    return norm.startswith("deck/cards/") and norm.endswith(".yaml")


def _parse_shard_cards(yaml_text: str | None) -> dict[str, dict[str, Any]]:
    if not yaml_text or not yaml_text.strip():
        return {}
    parsed = yaml.load(yaml_text, Loader=_YAML_SAFE_LOADER)
    if not isinstance(parsed, Mapping):
        return {}
    cards = parsed.get("cards")
    if not isinstance(cards, Mapping):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for key, val in cards.items():
        if isinstance(key, str) and isinstance(val, Mapping):
            out[key] = dict(val)
    return out


def _flatten_card_fields(card: Mapping[str, Any]) -> dict[str, Any]:
    """Flatten nested dict sections (`example`, `story`, `morphology`) to dotted keys."""
    flat: dict[str, Any] = {}
    for k, v in card.items():
        if k in {"example", "story", "morphology"} and isinstance(v, Mapping):
            for sk, sv in v.items():
                flat[f"{k}.{sk}"] = sv
        else:
            flat[k] = v
    return flat


def _card_word_audio_signature(
    canonical_key: str, card: Mapping[str, Any]
) -> tuple[str, str, bool | None]:
    lemma = str(card.get("lemma") or "")
    pos = str(card.get("pos") or "")
    morph = card.get("morphology")
    morph_map = morph if isinstance(morph, Mapping) else {}
    tts_override = card.get("tts_override")
    spoken = format_tts_word(lemma, pos, morph_map, tts_override=tts_override)
    sep = extract_separability(canonical_key, pos, morph_map)
    morph_sep = bool(morph_map["separable"]) if "separable" in morph_map else None
    return spoken, sep, morph_sep


def _detect_modified_card_clips(
    canonical_key: str,
    base_card: Mapping[str, Any],
    head_card: Mapping[str, Any],
    changed_fields: Sequence[str],
) -> tuple[str, ...]:
    changed_set = set(changed_fields)
    need_word = False
    need_sent = False

    if "lemma" in changed_set or "pos" in changed_set:
        need_word = True

    if "example.de" in changed_set:
        need_sent = True

    if "tts_override" in changed_set:
        base_ovr = base_card.get("tts_override")
        head_ovr = head_card.get("tts_override")
        if extract_word_override(base_ovr) != extract_word_override(head_ovr):
            need_word = True
        if extract_sent_override(base_ovr) != extract_sent_override(head_ovr):
            need_sent = True
        if not need_word and not need_sent and base_ovr != head_ovr:
            need_word = True

    if any(
        f.startswith("morphology.") and f.split(".", 1)[1] in _AUDIO_MORPHOLOGY_KEYS
        for f in changed_set
    ) and _card_word_audio_signature(
        canonical_key, base_card
    ) != _card_word_audio_signature(canonical_key, head_card):
        need_word = True

    clips: list[str] = []
    if need_word:
        clips.append("word")
    if need_sent:
        clips.append("sent")
    return tuple(clips)


def diff_card_shards(
    shard_path: str,
    base_yaml: str | None,
    head_yaml: str | None,
) -> list[CardDiff]:
    """Compare base vs head Card Source YAML shard at per-card field granularity."""
    norm_path = _normalize_repo_path(shard_path)
    base_cards = _parse_shard_cards(base_yaml)
    head_cards = _parse_shard_cards(head_yaml)

    diffs: list[CardDiff] = []
    for key in sorted(set(base_cards) | set(head_cards)):
        in_base = key in base_cards
        in_head = key in head_cards
        if not in_base and in_head:
            head_flat = _flatten_card_fields(head_cards[key])
            diffs.append(
                CardDiff(
                    canonical_key=key,
                    shard_path=norm_path,
                    change_type="added",
                    changed_fields=tuple(sorted(head_flat.keys())),
                    audio_clips=("word", "sent"),
                )
            )
        elif in_base and not in_head:
            base_flat = _flatten_card_fields(base_cards[key])
            diffs.append(
                CardDiff(
                    canonical_key=key,
                    shard_path=norm_path,
                    change_type="removed",
                    changed_fields=tuple(sorted(base_flat.keys())),
                    audio_clips=(),
                )
            )
        else:
            b_card = base_cards[key]
            h_card = head_cards[key]
            if b_card == h_card:
                continue
            b_flat = _flatten_card_fields(b_card)
            h_flat = _flatten_card_fields(h_card)
            changed = tuple(
                sorted(
                    k
                    for k in set(b_flat) | set(h_flat)
                    if b_flat.get(k) != h_flat.get(k)
                )
            )
            clips = _detect_modified_card_clips(key, b_card, h_card, changed)
            diffs.append(
                CardDiff(
                    canonical_key=key,
                    shard_path=norm_path,
                    change_type="modified",
                    changed_fields=changed,
                    audio_clips=clips,
                )
            )
    return diffs


def classify_pr_changes(
    changed_files: Sequence[str],
    shard_diffs: Sequence[CardDiff],
) -> PRClassification:
    """Classify a PR into Tier 0 (offline), Tier 1 (changed audio cards), or Tier 2 (pipeline smoke)."""
    norm_files = tuple(sorted({_normalize_repo_path(f) for f in changed_files if f}))

    audio_pipeline_hits = [
        f
        for f in norm_files
        if f in AUDIO_PIPELINE_FILES or f.startswith(AUDIO_VOICE_ASSETS_PREFIX)
    ]
    enrich_pipeline_hits = [f for f in norm_files if f in ENRICH_PIPELINE_FILES]
    eval_pipeline_hits = [
        f
        for f in norm_files
        if f in EVAL_PIPELINE_FILES or f.startswith(EVAL_PROMPTS_PREFIX)
    ]
    pipeline_code_files = tuple(
        sorted(set(audio_pipeline_hits + enrich_pipeline_hits + eval_pipeline_hits))
    )

    run_audio_smoke = bool(audio_pipeline_hits)
    run_enrich_smoke = bool(enrich_pipeline_hits)
    run_eval_smoke = bool(eval_pipeline_hits)

    audio_clips: list[tuple[str, str]] = []
    seen_clips: set[tuple[str, str]] = set()
    for diff in shard_diffs:
        for clip_kind in diff.audio_clips:
            pair = (diff.canonical_key, clip_kind)
            if pair not in seen_clips:
                seen_clips.add(pair)
                audio_clips.append(pair)

    if run_audio_smoke or run_enrich_smoke or run_eval_smoke:
        parts: list[str] = []
        if run_audio_smoke:
            parts.append("20-Card Stratified Qwen3+ASR Smoke + Dual-Sep Check")
        if run_enrich_smoke:
            parts.append("10-Card Local LLM Enrichment Smoke")
        if run_eval_smoke:
            parts.append(
                f"{DEFAULT_EVAL_SMOKE_COUNT}-Card Stratified Golden Set Eval Smoke"
            )
        tier = 2
        tier_label = f"Tier 2 — Pipeline Code Changed ({' & '.join(parts)})"
        requires_code_approval = True
    elif audio_clips:
        tier = 1
        tier_label = "Tier 1 — Card German Audio Text Changed"
        requires_code_approval = False
    else:
        tier = 0
        tier_label = "Tier 0 — Offline Only (No German Audio / Pipeline Code Changed)"
        requires_code_approval = False

    return PRClassification(
        tier=tier,
        tier_label=tier_label,
        changed_files=norm_files,
        card_diffs=tuple(shard_diffs),
        audio_clips=tuple(audio_clips),
        run_audio_smoke=run_audio_smoke,
        run_enrich_smoke=run_enrich_smoke,
        requires_code_approval=requires_code_approval,
        pipeline_code_files=pipeline_code_files,
        run_eval_smoke=run_eval_smoke,
    )


# ---------------------------------------------------------------------------
# PR Metadata, Verification Report, Sticky Comment Formatter & GitHub Client
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CommandResult:
    """Outcome of executing an external CLI command (`gh`, `git`, `pytest`)."""

    returncode: int
    stdout: str
    stderr: str


CommandRunner = Callable[[list[str], str | None], CommandResult]


def default_command_runner(
    argv: list[str], stdin_text: str | None = None
) -> CommandResult:
    """Execute a subprocess cleanly without shell interpolation."""
    proc = subprocess.run(
        argv,
        input=stdin_text,
        capture_output=True,
        text=True,
        check=False,
    )
    return CommandResult(
        returncode=proc.returncode,
        stdout=proc.stdout,
        stderr=proc.stderr,
    )


@dataclass(frozen=True)
class PRMetadata:
    """Pull request metadata fetched via GitHub CLI."""

    pr_number: int
    title: str
    head_sha: str
    base_ref: str
    base_sha: str
    head_ref: str
    url: str
    repo: str
    changed_files: tuple[str, ...]


@dataclass(frozen=True)
class ASRCheckRow:
    """Single audio synthesis + acoustic + local MLX German ASR check row."""

    canonical_key: str
    clip_kind: str  # "word" | "sent"
    text: str
    transcript: str
    wer: float
    duration_s: float
    peak: float
    rms_dbfs: float
    passed: bool
    status: str


@dataclass(frozen=True)
class EnrichCheckRow:
    """Single local LLM enrichment smoke check row."""

    canonical_key: str
    status: str
    example_ok: bool
    quote_ok: bool
    passed: bool
    details: str = ""


@dataclass(frozen=True)
class EvalSmokeCheckRow:
    """Single stratified Golden Set local eval smoke check row."""

    canonical_key: str
    stratum: str
    expect: str
    generated: bool
    hard_qa_ok: bool
    passed: bool
    details: str = ""
    missed_must_generate: bool = False


@dataclass(frozen=True)
class VerifyPRReport:
    """Complete structured output of an `anki-german verify-pr <PR#>` run."""

    pr: PRMetadata
    classification: PRClassification
    verified_at: str
    deck_valid: bool
    deck_errors: tuple[str, ...]
    pytest_passed: bool
    pytest_summary: str
    asr_rows: tuple[ASRCheckRow, ...]
    enrich_rows: tuple[EnrichCheckRow, ...]
    passed: bool
    status_state: str  # "success" | "failure"
    status_description: str
    comment_url: str | None = None
    dry_run: bool = False
    eval_smoke_rows: tuple[EvalSmokeCheckRow, ...] = ()


GITHUB_COMMENT_MAX_CHARS = 65_536
COMMENT_SAFE_MAX_CHARS = 60_000
COMMENT_MAX_CHANGED_FILES = 30
COMMENT_MAX_CARD_DIFF_ROWS = 50
COMMENT_MAX_PASSING_ASR_ROWS = 50


def _sanitize_md_cell(text: str) -> str:
    return (text or "").replace("|", "\\|").replace("\n", " ").strip()


def format_pr_comment(report: VerifyPRReport) -> str:
    """Render the sticky structured PR comment (`<!-- anki-german:verify-pr -->`).

    Caps large tables (always surfacing 100% of failures first) so bulk PRs stay
    strictly below GitHub's 65,536-character issue comment limit.
    """
    short_sha = report.pr.head_sha[:7]
    badge = "✅ PASS" if report.passed else "❌ FAIL"
    changed_files = report.classification.changed_files
    if len(changed_files) > COMMENT_MAX_CHANGED_FILES:
        shown_files = ", ".join(
            f"`{f}`" for f in changed_files[:COMMENT_MAX_CHANGED_FILES]
        )
        changed_files_str = (
            f"{shown_files} _(+{len(changed_files) - COMMENT_MAX_CHANGED_FILES} more; "
            f"{len(changed_files)} total)_"
        )
    else:
        changed_files_str = ", ".join(f"`{f}`" for f in changed_files) or "_(none)_"

    lines: list[str] = [
        STICKY_COMMENT_MARKER,
        f"## Local Hardware PR Verification — {badge}",
        "",
        f"- **Verified commit:** `{short_sha}` (`{report.pr.head_sha}`)",
        f"- **Trigger tier:** {report.classification.tier_label}",
        f"- **Verified at:** `{report.verified_at}`",
        f"- **Changed files:** {changed_files_str}",
        "- **Local stack:** Apple Silicon MLX · `Qwen3-TTS-12Hz-1.7B-Base` (0.80x) · `primeline/whisper-large-v3-turbo-german` (100% local, zero cloud upload)",
        "",
    ]

    if report.classification.card_diffs:
        total_diffs = len(report.classification.card_diffs)
        shown_diffs = report.classification.card_diffs[:COMMENT_MAX_CARD_DIFF_ROWS]
        lines.extend(
            [
                f"### Changed Cards & Fields ({total_diffs:,})",
                "",
                "| Card | Change | Changed Fields | Audio Clips |",
                "| --- | --- | --- | --- |",
            ]
        )
        for d in shown_diffs:
            fields_str = ", ".join(f"`{f}`" for f in d.changed_fields[:8])
            if len(d.changed_fields) > 8:
                fields_str += f" (+{len(d.changed_fields) - 8} more)"
            clips_str = ", ".join(d.audio_clips) if d.audio_clips else "_none_"
            lines.append(
                f"| `{_sanitize_md_cell(d.canonical_key)}` | {d.change_type} | {fields_str} | {clips_str} |"
            )
        if total_diffs > COMMENT_MAX_CARD_DIFF_ROWS:
            omitted = total_diffs - COMMENT_MAX_CARD_DIFF_ROWS
            lines.append(
                f"\n_… and {omitted:,} more changed card(s) omitted ({total_diffs:,} total)._"
            )
        lines.append("")

    if report.asr_rows:
        total_asr = len(report.asr_rows)
        failed_asr = [r for r in report.asr_rows if not r.passed]
        passed_asr = [r for r in report.asr_rows if r.passed]
        shown_asr = failed_asr + passed_asr[:COMMENT_MAX_PASSING_ASR_ROWS]
        lines.extend(
            [
                f"### Audio Synthesis, Acoustic & Local German ASR Checks ({len(passed_asr):,}/{total_asr:,} passed)",
                "",
                "| Card | Clip | Dur | Peak | RMS | Local ASR Transcript | WER | Result |",
                "| --- | --- | ---: | ---: | ---: | --- | ---: | --- |",
            ]
        )
        for r in shown_asr:
            lines.append(
                f"| `{_sanitize_md_cell(r.canonical_key)}` | {r.clip_kind} | {r.duration_s:.2f}s | "
                f"{r.peak:.3f} | {r.rms_dbfs:.1f} dBFS | `{_sanitize_md_cell(r.transcript)}` | "
                f"{r.wer:.2f} | **{_sanitize_md_cell(r.status)}** |"
            )
        if len(passed_asr) > COMMENT_MAX_PASSING_ASR_ROWS:
            omitted_asr = len(passed_asr) - COMMENT_MAX_PASSING_ASR_ROWS
            lines.append(
                f"\n_… and {omitted_asr:,} more passing clip(s) omitted ({len(passed_asr):,}/{total_asr:,} passed, {len(failed_asr):,} failed)._"
            )
        lines.append("")
    elif (
        not report.classification.run_audio_smoke
        and not report.classification.audio_clips
    ):
        lines.append(
            "_No German audio-bearing fields, `audio.py`, `asr.py`, or `assets/voices/*` changed — local TTS/ASR synthesis skipped._\n"
        )

    if report.enrich_rows:
        lines.extend(
            [
                "### Local LLM Enrichment Smoke Checks",
                "",
                "| Card | Status | ExampleDE | Quote | Result |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for er in report.enrich_rows:
            res_lbl = "PASS" if er.passed else "FAIL"
            lines.append(
                f"| `{_sanitize_md_cell(er.canonical_key)}` | `{_sanitize_md_cell(er.status)}` | "
                f"{'PASS' if er.example_ok else 'FAIL'} | {'PASS' if er.quote_ok else 'FAIL'} | **{res_lbl}** |"
            )
        lines.append("")

    if report.eval_smoke_rows:
        eval_passed = sum(1 for r in report.eval_smoke_rows if r.passed)
        eval_total = len(report.eval_smoke_rows)
        lines.extend(
            [
                f"### Local Stratified Golden Set Eval Smoke Checks ({eval_passed:,}/{eval_total:,} passed)",
                "",
                "| Card | Stratum | Expect | Generated | Hard QA | Result | Details |",
                "| --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        for sr in report.eval_smoke_rows:
            res_lbl = "PASS" if sr.passed else "FAIL"
            lines.append(
                f"| `{_sanitize_md_cell(sr.canonical_key)}` | `{_sanitize_md_cell(sr.stratum)}` | "
                f"`{_sanitize_md_cell(sr.expect)}` | {'yes' if sr.generated else 'no'} | "
                f"{'PASS' if sr.hard_qa_ok else 'FAIL'} | **{res_lbl}** | "
                f"{_sanitize_md_cell(sr.details) or 'ok'} |"
            )
        lines.append("")

    deck_lbl = (
        "PASS" if report.deck_valid else f"FAIL ({len(report.deck_errors)} error(s))"
    )
    pytest_lbl = "PASS" if report.pytest_passed else "FAIL"
    footer_lines = [
        "### Offline Invariants",
        f"- YAML Card Source & Deck Order (`validate_deck`): **{deck_lbl}**",
        f"- `pytest` ({_sanitize_md_cell(report.pytest_summary)}): **{pytest_lbl}**",
    ]
    if report.deck_errors:
        for err in report.deck_errors[:10]:
            footer_lines.append(f"  - `{_sanitize_md_cell(err)}`")
    footer_lines.extend(
        [
            "",
            f"_Status check `{STATUS_CONTEXT}` set to **`{report.status_state}`** on commit `{short_sha}`._",
        ]
    )
    footer = "\n".join(footer_lines)
    body = "\n".join(lines) + "\n" + footer
    if len(body) > COMMENT_SAFE_MAX_CHARS:
        notice = "\n\n_… comment truncated to fit GitHub's 65,536-character limit._\n\n"
        budget = max(0, COMMENT_SAFE_MAX_CHARS - len(footer) - len(notice))
        prefix = "\n".join(lines)[:budget].rsplit("\n", 1)[0]
        body = prefix + notice + footer
    return body


def _truncate_status_description(text: str, limit: int = 140) -> str:
    clean = " ".join((text or "").split())
    if len(clean) <= limit:
        return clean
    return clean[: limit - 1].rstrip() + "…"


def _parse_json_list(raw: str) -> list[dict[str, Any]]:
    data = json.loads(raw) if raw.strip() else []
    if not isinstance(data, list):
        return []
    items: list[dict[str, Any]] = []
    for entry in data:
        if isinstance(entry, list):
            items.extend(x for x in entry if isinstance(x, dict))
        elif isinstance(entry, dict):
            items.append(entry)
    return items


class GitHubClient:
    """Thin injectable wrapper around `gh api` for PR metadata, sticky comments, and commit status."""

    def __init__(
        self,
        *,
        repo: str = DEFAULT_REPO,
        runner: CommandRunner | None = None,
    ) -> None:
        self.repo = repo
        self.runner: CommandRunner = runner or default_command_runner

    def _gh_api(
        self,
        endpoint: str,
        *,
        method: str | None = None,
        payload: Mapping[str, Any] | None = None,
        paginate: bool = False,
        headers: Sequence[str] = (),
    ) -> str:
        argv = ["gh", "api"]
        if method:
            argv.extend(["--method", method])
        if paginate:
            argv.extend(["--paginate", "--slurp"])
        for hdr in headers:
            argv.extend(["-H", hdr])
        argv.append(endpoint)
        stdin_text: str | None = None
        if payload is not None:
            argv.extend(["--input", "-"])
            stdin_text = json.dumps(payload, ensure_ascii=False)
        res = self.runner(argv, stdin_text)
        if res.returncode != 0:
            raise RuntimeError(
                f"gh api failed (exit {res.returncode}) for {endpoint}: {res.stderr.strip() or res.stdout.strip()}"
            )
        return res.stdout

    def fetch_pr_metadata(self, pr_number: int) -> PRMetadata:
        pr_raw = self._gh_api(f"repos/{self.repo}/pulls/{pr_number}")
        pr_data = json.loads(pr_raw)
        files_raw = self._gh_api(
            f"repos/{self.repo}/pulls/{pr_number}/files", paginate=True
        )
        file_entries = _parse_json_list(files_raw)
        changed_files = tuple(
            sorted(
                {
                    _normalize_repo_path(str(f["filename"]))
                    for f in file_entries
                    if f.get("filename")
                }
            )
        )
        return PRMetadata(
            pr_number=int(pr_data.get("number", pr_number)),
            title=str(pr_data.get("title") or ""),
            head_sha=str((pr_data.get("head") or {}).get("sha") or ""),
            base_ref=str((pr_data.get("base") or {}).get("ref") or "main"),
            base_sha=str((pr_data.get("base") or {}).get("sha") or ""),
            head_ref=str((pr_data.get("head") or {}).get("ref") or ""),
            url=str(
                pr_data.get("html_url")
                or f"https://github.com/{self.repo}/pull/{pr_number}"
            ),
            repo=self.repo,
            changed_files=changed_files,
        )

    def fetch_file_at_ref(self, ref: str, repo_path: str) -> str | None:
        norm = _normalize_repo_path(repo_path)
        try:
            raw = self._gh_api(f"repos/{self.repo}/contents/{norm}?ref={ref}")
        except RuntimeError:
            return None
        data = json.loads(raw)
        if not isinstance(data, Mapping) or "content" not in data:
            return None
        if data.get("encoding") == "base64":
            return base64.b64decode(str(data["content"])).decode("utf-8")
        return str(data["content"])

    def upsert_sticky_comment(self, pr_number: int, body: str) -> str:
        comments_raw = self._gh_api(
            f"repos/{self.repo}/issues/{pr_number}/comments", paginate=True
        )
        comments = _parse_json_list(comments_raw)
        existing_id: int | None = None
        for comment in comments:
            if STICKY_COMMENT_MARKER in str(comment.get("body") or ""):
                existing_id = int(comment["id"])
                break

        if existing_id is not None:
            resp_raw = self._gh_api(
                f"repos/{self.repo}/issues/comments/{existing_id}",
                method="PATCH",
                payload={"body": body},
            )
        else:
            resp_raw = self._gh_api(
                f"repos/{self.repo}/issues/{pr_number}/comments",
                method="POST",
                payload={"body": body},
            )
        resp = json.loads(resp_raw) if resp_raw.strip() else {}
        return str(
            resp.get("html_url") or f"https://github.com/{self.repo}/pull/{pr_number}"
        )

    def post_commit_status(
        self,
        head_sha: str,
        *,
        state: str,
        description: str,
        target_url: str | None = None,
        context: str = STATUS_CONTEXT,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "state": state,
            "context": context,
            "description": _truncate_status_description(description),
        }
        if target_url:
            payload["target_url"] = target_url
        self._gh_api(
            f"repos/{self.repo}/statuses/{head_sha}",
            method="POST",
            payload=payload,
        )
        return payload


# ---------------------------------------------------------------------------
# Stratified Tier 2 Smoke Selectors, Hardware Runners & End-to-End Orchestrator
# ---------------------------------------------------------------------------

FileLoader = Callable[[str, str], str | None]


def _ordered_card_keys(cards: Mapping[str, Card], order: DeckOrder | None) -> list[str]:
    if order is not None:
        return [e.key for e in order.order if e.key in cards]
    return sorted(cards.keys())


def _sample_evenly(keys: Sequence[str], k: int) -> list[str]:
    if k <= 0 or not keys:
        return []
    if len(keys) <= k:
        return list(keys)
    if k == 1:
        return [keys[0]]
    step = (len(keys) - 1) / (k - 1)
    chosen: list[str] = []
    seen: set[int] = set()
    for i in range(k):
        idx = min(len(keys) - 1, round(i * step))
        while idx in seen and idx + 1 < len(keys):
            idx += 1
        seen.add(idx)
        chosen.append(keys[idx])
    return chosen


def select_stratified_audio_smoke_cards(
    cards: Mapping[str, Card],
    order: DeckOrder | None = None,
    *,
    count: int = 20,
) -> list[Card]:
    """Deterministically select up to `count` cards for Tier 2 audio smoke (incl. dual-sep pairs)."""
    ordered = _ordered_card_keys(cards, order)
    if not ordered or count <= 0:
        return []

    selected: list[str] = []
    seen: set[str] = set()

    # Always prioritize dual-separability verb pairs (REQ-AUDI-06)
    for key in ordered:
        card = cards[key]
        if (
            card.pos == "verb"
            and card.lemma in DUAL_SEPARABILITY_VERBS
            and key not in seen
            and len(selected) < count
        ):
            selected.append(key)
            seen.add(key)

    remaining_slots = count - len(selected)
    if remaining_slots > 0:
        pool = [k for k in ordered if k not in seen]
        for key in _sample_evenly(pool, remaining_slots):
            selected.append(key)
            seen.add(key)

    return [cards[k] for k in selected]


def select_stratified_enrich_smoke_cards(
    cards: Mapping[str, Card],
    order: DeckOrder | None = None,
    *,
    count: int = 10,
) -> list[Card]:
    """Deterministically select up to `count` diverse cards for Tier 2 LLM enrichment smoke."""
    ordered = _ordered_card_keys(cards, order)
    if not ordered or count <= 0:
        return []
    chosen_keys = _sample_evenly(ordered, count)
    return [cards[k] for k in chosen_keys]


def select_stratified_eval_smoke_items(
    golden_set: GoldenSet,
    *,
    count: int = DEFAULT_EVAL_SMOKE_COUNT,
) -> list[GoldenSetItem]:
    """Deterministically select up to `count` stratified items spanning every Golden Set stratum."""
    if count < 1:
        raise ValueError(f"eval_smoke_count must be >= 1, got {count}")
    if not golden_set.items:
        return []
    if len(golden_set.items) <= count:
        return list(golden_set.items)

    strata_order: list[str] = []
    by_stratum: dict[str, list[GoldenSetItem]] = {}
    for item in golden_set.items:
        if item.stratum not in by_stratum:
            strata_order.append(item.stratum)
            by_stratum[item.stratum] = []
        by_stratum[item.stratum].append(item)

    quotas: dict[str, int] = dict.fromkeys(strata_order, 0)
    remaining = count
    while remaining > 0:
        progressed = False
        for stratum in strata_order:
            if remaining <= 0:
                break
            if quotas[stratum] < len(by_stratum[stratum]):
                quotas[stratum] += 1
                remaining -= 1
                progressed = True
        if not progressed:
            break

    selected: list[GoldenSetItem] = []
    for stratum in strata_order:
        k = quotas[stratum]
        if k <= 0:
            continue
        bucket = by_stratum[stratum]
        key_to_item = {it.canonical_key: it for it in bucket}
        picked_keys = _sample_evenly([it.canonical_key for it in bucket], k)
        selected.extend(key_to_item[key] for key in picked_keys)
    return selected


def build_audio_jobs_for_clips(
    cards: Mapping[str, Card],
    clip_pairs: Sequence[tuple[str, str]],
    *,
    voice_id: str = DEFAULT_QWEN3_VOICE_ID,
    model_id: str = DEFAULT_QWEN3_MODEL_ID,
    tempo: float = DEFAULT_QWEN3_TEMPO,
    ref_audio_sha256: str = EXPECTED_QWEN3_REF_WAV_SHA256,
) -> list[AudioClipJob]:
    """Build exact `AudioClipJob` objects for a sequence of `(canonical_key, clip_kind)` pairs."""
    jobs: list[AudioClipJob] = []
    seen: set[tuple[str, str]] = set()
    for key, kind in clip_pairs:
        if (key, kind) in seen:
            continue
        card = cards.get(key)
        if card is None:
            continue
        seen.add((key, kind))
        job = build_card_audio_job(
            card,
            kind,
            voice_id=voice_id,
            model_id=model_id,
            tempo=tempo,
            ref_audio_sha256=ref_audio_sha256,
        )
        if job is not None:
            jobs.append(job)
    return jobs


def verify_local_checkout(
    expected_head_sha: str,
    *,
    pr_number: int,
    cmd_runner: CommandRunner = default_command_runner,
    repo_root: Path | None = None,
) -> str:
    """Verify local git HEAD == `expected_head_sha` and tracked deck/evals/src/tests/scripts are clean."""
    git_prefix = ["git", "-C", str(repo_root)] if repo_root is not None else ["git"]
    head_res = cmd_runner([*git_prefix, "rev-parse", "HEAD"], None)
    if head_res.returncode != 0:
        detail = head_res.stderr.strip() or head_res.stdout.strip()
        raise CheckoutMismatchError(
            f"Unable to verify local git HEAD (exit {head_res.returncode}: {detail}). "
            f"Run `gh pr checkout {pr_number}` from a clean git checkout before running verify-pr."
        )
    actual_sha = head_res.stdout.strip()
    if not expected_head_sha or actual_sha != expected_head_sha:
        raise CheckoutMismatchError(
            f"Local git HEAD ({actual_sha[:12] or 'unknown'}) does not match PR #{pr_number} "
            f"head_sha ({expected_head_sha[:12] or 'unknown'}). "
            f"Run `gh pr checkout {pr_number}` before running verify-pr."
        )

    status_res = cmd_runner(
        [
            *git_prefix,
            "status",
            "--porcelain",
            "--untracked-files=no",
            "--",
            *CHECKOUT_CLEAN_PATHS,
        ],
        None,
    )
    if status_res.returncode != 0:
        detail = status_res.stderr.strip() or status_res.stdout.strip()
        raise CheckoutMismatchError(
            f"Unable to check local working tree status (exit {status_res.returncode}: {detail}). "
            f"Run `gh pr checkout {pr_number}` from a clean git checkout."
        )
    dirty_lines = [ln.strip() for ln in status_res.stdout.splitlines() if ln.strip()]
    if dirty_lines:
        preview = ", ".join(dirty_lines[:5])
        suffix = f" (+{len(dirty_lines) - 5} more)" if len(dirty_lines) > 5 else ""
        paths_label = "/".join(CHECKOUT_CLEAN_PATHS)
        raise CheckoutMismatchError(
            f"Local tracked working tree is dirty under {paths_label} ({preview}{suffix}). "
            f"Commit/stash local changes and run `gh pr checkout {pr_number}` before running verify-pr."
        )
    return actual_sha


def _default_file_loader(
    gh_client: GitHubClient,
    cmd_runner: CommandRunner = default_command_runner,
) -> FileLoader:
    def _load(ref: str, repo_path: str) -> str | None:
        norm = _normalize_repo_path(repo_path)
        res = cmd_runner(["git", "show", f"{ref}:{norm}"], None)
        if res.returncode == 0:
            return res.stdout
        return gh_client.fetch_file_at_ref(ref, norm)

    return _load


def _default_pytest_runner(
    cmd_runner: CommandRunner = default_command_runner,
) -> Callable[[], tuple[bool, str]]:
    def _run() -> tuple[bool, str]:
        res = cmd_runner(["uv", "run", "pytest", "-q"], None)
        lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
        summary = lines[-1] if lines else f"exit {res.returncode}"
        return res.returncode == 0, summary

    return _run


def _default_audio_verifier(
    *,
    audio_dir: Path,
    ref_wav: Path = DEFAULT_QWEN3_REF_WAV,
    ref_text: Path = DEFAULT_QWEN3_REF_TEXT,
    voice_id: str = DEFAULT_QWEN3_VOICE_ID,
    model_id: str = DEFAULT_QWEN3_MODEL_ID,
    tempo: float = DEFAULT_QWEN3_TEMPO,
    primary_asr_model: str = PRIMARY_ASR_MODEL,
    secondary_asr_model: str = SECOND_OPINION_ASR_MODEL,
) -> Callable[[Sequence[AudioClipJob]], list[ASRCheckRow]]:
    def _verify(jobs: Sequence[AudioClipJob]) -> list[ASRCheckRow]:
        if not jobs:
            return []
        generate_qwen3_audio_batch(
            jobs,
            ref_wav=ref_wav,
            ref_text_path=ref_text,
            audio_dir=audio_dir,
            voice_id=voice_id,
            model_id=model_id,
            tempo=tempo,
        )
        report = verify_audio_batch(
            jobs,
            audio_dir,
            cache_dir=audio_dir / ".asr_cache",
            primary_model=primary_asr_model,
            secondary_model=secondary_asr_model,
        )
        rows: list[ASRCheckRow] = []
        for res in report.results:
            clip_path = audio_dir / res.filename
            dur_s, peak, rms_db = 0.0, 0.0, -99.0
            if clip_path.is_file():
                ac = compute_mp3_acoustics(clip_path)
                dur_s = ac.duration_s
                peak = ac.peak
                rms_db = ac.active_rms_dbfs
            status = "PASS" if res.passed else f"FAIL ({res.category})"
            rows.append(
                ASRCheckRow(
                    canonical_key=res.canonical_key,
                    clip_kind=res.kind,
                    text=res.tts_text,
                    transcript=res.secondary_transcript or res.primary_transcript,
                    wer=res.wer_ss_secondary
                    if res.wer_ss_secondary is not None
                    else res.wer_ss_primary,
                    duration_s=dur_s,
                    peak=peak,
                    rms_dbfs=rms_db,
                    passed=res.passed,
                    status=status,
                )
            )
        return rows

    return _verify


def _default_enrich_verifier(
    *,
    base_url: str = "http://127.0.0.1:1234/v1",
    model: str = "gemma-4-31b-it",
) -> Callable[[Sequence[Card]], list[EnrichCheckRow]]:
    def _verify(cards: Sequence[Card]) -> list[EnrichCheckRow]:
        from anki_german.enrich import LLMRunner, generate_item_content
        from anki_german.regenerate import card_to_planned_item

        rows: list[EnrichCheckRow] = []
        with LLMRunner(base_url=base_url, model=model) as runner:
            for card in cards:
                item = card_to_planned_item(card)
                res = generate_item_content(item, runner, None)
                passed = res.status == "ok" and res.example_ok and res.quote_verified
                rows.append(
                    EnrichCheckRow(
                        canonical_key=card.canonical_key,
                        status=res.status,
                        example_ok=res.example_ok,
                        quote_ok=res.quote_verified,
                        passed=passed,
                        details=res.example_reason or res.quote_reason,
                    )
                )
        return rows

    return _verify


def _default_eval_verifier(
    *,
    task: str = "memory_hooks",
    lanes: Sequence[LaneSpec | str] | None = None,
    base_url: str = "http://127.0.0.1:1234/v1",
    model: str = "gemma-4-31b-it",
    temperature: float | None = None,
    lane_temperatures: Mapping[str, float] | None = None,
    max_tokens: int = 450,
    max_attempts: int = 3,
    llm_runner: LLMChatRunner | None = None,
    triage_context: DeckTriageContext | None = None,
) -> Callable[[Sequence[ResolvedEvalItem]], list[EvalSmokeCheckRow]]:
    def _verify(items: Sequence[ResolvedEvalItem]) -> list[EvalSmokeCheckRow]:
        import time

        if not items:
            return []
        eff_lanes: Sequence[LaneSpec | str] = (
            lanes
            if lanes is not None
            else (CANONICAL_HOOK_LANES if task == "memory_hooks" else ("mnemonic",))
        )
        lane_specs = tuple(
            lane if isinstance(lane, LaneSpec) else LaneSpec(name=str(lane).strip())
            for lane in eff_lanes
        )
        use_canonical_hooks = (
            task == "memory_hooks"
            and bool(lane_specs)
            and all(spec.name in HOOK_LANES for spec in lane_specs)
        )
        if use_canonical_hooks:
            eff_ctx = triage_context or build_deck_triage_context(
                {it.card.canonical_key: it.card for it in items},
                order_positions={
                    it.card.canonical_key: it.position
                    for it in items
                    if it.position is not None
                },
            )
            eff_temps = {
                spec.name: (
                    float(lane_temperatures[spec.name])
                    if lane_temperatures is not None and spec.name in lane_temperatures
                    else float(temperature)
                    if temperature is not None
                    else HOOK_LANES[spec.name].default_temperature
                )
                for spec in lane_specs
            }
            records = execute_canonical_hooks_eval(
                items,
                lane_specs,
                triage_context=eff_ctx,
                model=model,
                base_url=base_url,
                lane_temperatures=eff_temps,
                max_tokens=max_tokens,
                max_attempts=max_attempts,
                llm_runner=llm_runner,
                clock=time.perf_counter,
            )
        else:
            eff_temp = 0.2 if temperature is None else float(temperature)
            sys_prompt = default_system_prompt(task, lane_specs)
            rendered_pairs = [
                (
                    it.card.canonical_key,
                    sys_prompt,
                    build_eval_user_prompt(it, task=task, lanes=lane_specs),
                )
                for it in items
            ]
            records = execute_local_llm_eval(
                items,
                rendered_pairs,
                lane_specs,
                task=task,
                model=model,
                base_url=base_url,
                temperature=eff_temp,
                max_tokens=max_tokens,
                max_attempts=max_attempts,
                llm_runner=llm_runner,
                clock=time.perf_counter,
            )

        rows: list[EvalSmokeCheckRow] = []
        for it, rec in zip(items, records, strict=True):
            checks = list(rec.lane_checks.values())
            multi_lane = len(checks) > 1
            hard_qa_ok = (
                bool(checks)
                and rec.error is None
                and all(chk.hard_qa_pass for chk in checks)
            )
            generated = any(chk.generated for chk in checks)
            must_skip_fp = any(chk.false_positive for chk in checks)
            missed_must_gen = any(chk.missed_must_generate for chk in checks)
            issues: list[str] = []
            if rec.error:
                issues.append(rec.error)
            for lane_name, chk in rec.lane_checks.items():
                prefix = f"{lane_name}:" if multi_lane else ""
                issues.extend(f"{prefix}{fail}" for fail in chk.hard_qa_failures)
                if chk.false_positive:
                    issues.append(f"{prefix}must_skip_fp")
                if chk.missed_must_generate:
                    issues.append(f"{prefix}missed_must_generate")
            passed = hard_qa_ok and not must_skip_fp and not missed_must_gen
            rows.append(
                EvalSmokeCheckRow(
                    canonical_key=it.card.canonical_key,
                    stratum=it.golden.stratum,
                    expect=it.golden.expect,
                    generated=generated,
                    hard_qa_ok=hard_qa_ok,
                    passed=passed,
                    details="; ".join(issues) if issues else "ok",
                    missed_must_generate=missed_must_gen,
                )
            )
        return rows

    return _verify


def _build_status_description(
    classification: PRClassification,
    *,
    deck_valid: bool,
    pytest_passed: bool,
    asr_rows: Sequence[ASRCheckRow],
    enrich_rows: Sequence[EnrichCheckRow],
    passed: bool,
    eval_smoke_rows: Sequence[EvalSmokeCheckRow] = (),
) -> str:
    if passed:
        if classification.tier == 0:
            return "PASS (Tier 0): No German audio or pipeline code changed; offline invariants & pytest passed"
        if classification.tier == 1:
            return (
                f"PASS (Tier 1): {len(asr_rows)}/{len(asr_rows)} changed German clips "
                "verified via Qwen3 + local MLX ASR"
            )
        parts: list[str] = []
        if asr_rows:
            parts.append(f"{len(asr_rows)} audio smoke clips")
        if enrich_rows:
            parts.append(f"{len(enrich_rows)} LLM smoke cards")
        if eval_smoke_rows:
            parts.append(f"{len(eval_smoke_rows)} eval smoke cards")
        return f"PASS (Tier 2): {', '.join(parts) or 'pipeline smoke'} verified locally"

    reasons: list[str] = []
    if not deck_valid:
        reasons.append("deck invariants failed")
    if not pytest_passed:
        reasons.append("pytest failed")
    asr_fails = sum(1 for r in asr_rows if not r.passed)
    if asr_fails:
        reasons.append(f"{asr_fails}/{len(asr_rows)} audio/ASR clips failed")
    enrich_fails = sum(1 for r in enrich_rows if not r.passed)
    if enrich_fails:
        reasons.append(f"{enrich_fails}/{len(enrich_rows)} LLM smoke cards failed")
    eval_fails = sum(1 for r in eval_smoke_rows if not r.passed)
    if eval_fails:
        reasons.append(f"{eval_fails}/{len(eval_smoke_rows)} eval smoke cards failed")
    return _truncate_status_description(
        f"FAIL (Tier {classification.tier}): {'; '.join(reasons)} (see PR comment)"
    )


def render_verify_pr_report(console: Console, report: VerifyPRReport) -> None:
    """Render a Rich terminal summary of the verify-pr run (and dry-run payloads when enabled)."""
    short_sha = report.pr.head_sha[:7]
    console.print(
        Panel(
            f"[bold]PR #{report.pr.pr_number}:[/bold] {report.pr.title}\n"
            f"[bold]Commit:[/bold] [cyan]{short_sha}[/cyan]  ·  "
            f"[bold]Tier:[/bold] {report.classification.tier_label}\n"
            f"[bold]Files:[/bold] {', '.join(report.classification.changed_files) or '(none)'}",
            title="[bold cyan]anki-german verify-pr[/bold cyan]"
            + (" [yellow](DRY RUN)[/yellow]" if report.dry_run else ""),
            border_style="cyan",
            padding=(0, 1),
        )
    )

    if report.asr_rows:
        failed_asr = [r for r in report.asr_rows if not r.passed]
        passed_asr = [r for r in report.asr_rows if r.passed]
        shown_asr = failed_asr + passed_asr[:COMMENT_MAX_PASSING_ASR_ROWS]
        tbl = Table(
            title=(
                f"Local Hardware Checks ({len(passed_asr):,}/{len(report.asr_rows):,} passed)"
            ),
            box=box.SIMPLE_HEAVY,
            expand=True,
        )
        tbl.add_column("Card / Clip", style="bold", no_wrap=True)
        tbl.add_column("Acoustic", style="dim", no_wrap=True)
        tbl.add_column("Local ASR Transcript", ratio=1)
        tbl.add_column("WER", justify="right", no_wrap=True)
        tbl.add_column("Result", no_wrap=True)
        for r in shown_asr:
            style = "bold green" if r.passed else "bold red"
            tbl.add_row(
                f"{r.canonical_key} ({r.clip_kind})",
                f"{r.duration_s:.2f}s · pk {r.peak:.2f} · {r.rms_dbfs:.1f}dB",
                r.transcript,
                f"{r.wer:.2f}",
                f"[{style}]{r.status}[/{style}]",
            )
        console.print(tbl)

    if report.eval_smoke_rows:
        eval_passed = sum(1 for r in report.eval_smoke_rows if r.passed)
        eval_tbl = Table(
            title=(
                f"Local Eval Smoke Checks ({eval_passed:,}/{len(report.eval_smoke_rows):,} passed)"
            ),
            box=box.SIMPLE_HEAVY,
            expand=True,
        )
        eval_tbl.add_column("Card", style="bold", no_wrap=True)
        eval_tbl.add_column("Stratum", style="dim", no_wrap=True)
        eval_tbl.add_column("Expect", no_wrap=True)
        eval_tbl.add_column("Gen", no_wrap=True)
        eval_tbl.add_column("Result", no_wrap=True)
        eval_tbl.add_column("Details", ratio=1)
        for sr in report.eval_smoke_rows:
            style = "bold green" if sr.passed else "bold red"
            eval_tbl.add_row(
                sr.canonical_key,
                sr.stratum,
                sr.expect,
                "yes" if sr.generated else "no",
                f"[{style}]{'PASS' if sr.passed else 'FAIL'}[/{style}]",
                sr.details or "ok",
            )
        console.print(eval_tbl)

    if report.dry_run:
        status_payload = {
            "endpoint": f"POST repos/{report.pr.repo}/statuses/{report.pr.head_sha}",
            "body": {
                "state": report.status_state,
                "context": STATUS_CONTEXT,
                "description": report.status_description,
                "target_url": report.comment_url
                or f"{report.pr.url}#issuecomment-dry-run",
            },
        }
        console.print(
            Panel(
                json.dumps(status_payload, indent=2),
                title="[bold]GitHub Commit Status API Payload (Dry Run)[/bold]",
                border_style="green" if report.passed else "red",
            )
        )
        console.print(
            Panel(
                format_pr_comment(report),
                title="[bold]Sticky GitHub PR Comment Body (Dry Run)[/bold]",
                border_style="dim",
            )
        )


def run_verify_pr(
    pr_number: int,
    *,
    repo: str = DEFAULT_REPO,
    cards_dir: Path = DEFAULT_CARDS_DIR,
    order_path: Path = DEFAULT_ORDER_PATH,
    audio_dir: Path = DEFAULT_QWEN3_AUDIO_DIR,
    ref_wav: Path = DEFAULT_QWEN3_REF_WAV,
    ref_text: Path = DEFAULT_QWEN3_REF_TEXT,
    voice_id: str = DEFAULT_QWEN3_VOICE_ID,
    qwen3_model: str = DEFAULT_QWEN3_MODEL_ID,
    tempo: float = DEFAULT_QWEN3_TEMPO,
    llm_base_url: str = "http://127.0.0.1:1234/v1",
    llm_model: str = "gemma-4-31b-it",
    golden_set_path: Path = DEFAULT_EVAL_GOLDEN_SET,
    eval_smoke_count: int = DEFAULT_EVAL_SMOKE_COUNT,
    allow_code_changes: bool = False,
    dry_run: bool = False,
    require_sign_off: bool = False,
    repo_root: Path | None = None,
    gh_client: GitHubClient | None = None,
    git_runner: CommandRunner | None = None,
    file_loader: FileLoader | None = None,
    pytest_runner: Callable[[], tuple[bool, str]] | None = None,
    audio_verifier: Callable[[Sequence[AudioClipJob]], list[ASRCheckRow]] | None = None,
    enrich_verifier: Callable[[Sequence[Card]], list[EnrichCheckRow]] | None = None,
    eval_verifier: Callable[[Sequence[ResolvedEvalItem]], list[EvalSmokeCheckRow]]
    | None = None,
    now_iso: Callable[[], str] | None = None,
    console: Console | None = None,
) -> VerifyPRReport:
    """Execute end-to-end Tier 0/1/2 PR verification, sticky comment upsert, and commit status reporting."""
    if eval_smoke_count < 1:
        raise ValueError(f"eval_smoke_count must be >= 1, got {eval_smoke_count}")

    gh = gh_client or GitHubClient(repo=repo)
    cmd_runner = git_runner or default_command_runner
    loader = file_loader or _default_file_loader(gh, cmd_runner=cmd_runner)
    run_pytest = pytest_runner or _default_pytest_runner()
    timestamp_fn = now_iso or (lambda: datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))

    pr = gh.fetch_pr_metadata(pr_number)

    all_diffs: list[CardDiff] = []
    base_ref_or_sha = pr.base_sha or pr.base_ref
    for path in pr.changed_files:
        if not is_card_shard_path(path):
            continue
        base_yaml = loader(base_ref_or_sha, path)
        head_yaml = loader(pr.head_sha, path)
        all_diffs.extend(diff_card_shards(path, base_yaml, head_yaml))

    classification = classify_pr_changes(pr.changed_files, all_diffs)

    # Security guardrail (REQ-CODE-08): refuse untrusted Tier 2 pipeline code execution without opt-in
    if classification.requires_code_approval and not allow_code_changes:
        files_list = ", ".join(classification.pipeline_code_files)
        raise UntrustedCodeChangesError(
            f"Refusing to execute untrusted Tier 2 pipeline code changes ({files_list}) "
            "without explicit approval. Inspect the PR diff and re-run with --allow-code-changes."
        )

    # Checkout guardrail (REQ-CODE-08): refuse to verify/stamp pr.head_sha from mismatched or dirty checkout
    verify_local_checkout(
        pr.head_sha,
        pr_number=pr.pr_number,
        cmd_runner=cmd_runner,
        repo_root=repo_root,
    )

    if not dry_run:
        gh.post_commit_status(
            pr.head_sha,
            state="pending",
            description=f"Running local hardware verification (Tier {classification.tier})...",
            target_url=pr.url,
        )

    deck_res = validate_deck(cards_dir, order_path, require_sign_off=require_sign_off)
    pytest_passed, pytest_summary = run_pytest()

    asr_rows: list[ASRCheckRow] = []
    enrich_rows: list[EnrichCheckRow] = []
    eval_smoke_rows: list[EvalSmokeCheckRow] = []

    if (
        classification.tier == 1
        or classification.run_audio_smoke
        or classification.run_enrich_smoke
        or classification.run_eval_smoke
    ):
        cards = load_cards(cards_dir)
        order = load_order(order_path) if order_path.exists() else None

        clip_pairs: list[tuple[str, str]] = list(classification.audio_clips)
        if classification.run_audio_smoke:
            smoke_cards = select_stratified_audio_smoke_cards(cards, order, count=20)
            for sc in smoke_cards:
                clip_pairs.append((sc.canonical_key, "word"))
                clip_pairs.append((sc.canonical_key, "sent"))

        if clip_pairs:
            ref_sha = EXPECTED_QWEN3_REF_WAV_SHA256
            if audio_verifier is None:
                ref_sha, _ = verify_reference_voice(ref_wav, ref_text)
            jobs = build_audio_jobs_for_clips(
                cards,
                clip_pairs,
                voice_id=voice_id,
                model_id=qwen3_model,
                tempo=tempo,
                ref_audio_sha256=ref_sha,
            )
            verify_audio_fn = audio_verifier or _default_audio_verifier(
                audio_dir=audio_dir,
                ref_wav=ref_wav,
                ref_text=ref_text,
                voice_id=voice_id,
                model_id=qwen3_model,
                tempo=tempo,
            )
            asr_rows = list(verify_audio_fn(jobs))

        if classification.run_enrich_smoke:
            smoke_enrich_cards = select_stratified_enrich_smoke_cards(
                cards, order, count=10
            )
            verify_enrich_fn = enrich_verifier or _default_enrich_verifier(
                base_url=llm_base_url,
                model=llm_model,
            )
            enrich_rows = list(verify_enrich_fn(smoke_enrich_cards))

        if classification.run_eval_smoke:
            golden_set = load_golden_set(golden_set_path)
            smoke_items = select_stratified_eval_smoke_items(
                golden_set, count=eval_smoke_count
            )
            if not smoke_items:
                raise ValueError(
                    f"Tier 2 eval smoke selected 0 items from Golden Set {golden_set_path}"
                )
            sliced_golden = replace(golden_set, items=tuple(smoke_items))
            resolved_smoke = resolve_golden_items(
                sliced_golden,
                cards_dir=cards_dir,
                order_path=order_path if order_path.exists() else None,
            )
            verify_eval_fn = eval_verifier or _default_eval_verifier(
                task=golden_set.task,
                base_url=llm_base_url,
                model=llm_model,
                triage_context=build_deck_triage_context(
                    cards,
                    order_positions=order.position_map(),
                ),
            )
            eval_smoke_rows = list(verify_eval_fn(resolved_smoke))
            if not eval_smoke_rows:
                raise ValueError(
                    f"Tier 2 eval smoke produced 0 check rows for Golden Set {golden_set_path}"
                )

    passed = (
        deck_res.ok
        and pytest_passed
        and all(r.passed for r in asr_rows)
        and all(r.passed for r in enrich_rows)
        and all(r.passed for r in eval_smoke_rows)
    )
    status_state = "success" if passed else "failure"
    status_description = _build_status_description(
        classification,
        deck_valid=deck_res.ok,
        pytest_passed=pytest_passed,
        asr_rows=asr_rows,
        enrich_rows=enrich_rows,
        eval_smoke_rows=eval_smoke_rows,
        passed=passed,
    )

    verified_at = timestamp_fn()
    draft_report = VerifyPRReport(
        pr=pr,
        classification=classification,
        verified_at=verified_at,
        deck_valid=deck_res.ok,
        deck_errors=tuple(deck_res.errors),
        pytest_passed=pytest_passed,
        pytest_summary=pytest_summary,
        asr_rows=tuple(asr_rows),
        enrich_rows=tuple(enrich_rows),
        passed=passed,
        status_state=status_state,
        status_description=status_description,
        comment_url=None,
        dry_run=dry_run,
        eval_smoke_rows=tuple(eval_smoke_rows),
    )

    comment_url: str | None = None
    if not dry_run:
        comment_body = format_pr_comment(draft_report)
        comment_url = gh.upsert_sticky_comment(pr.pr_number, comment_body)
        gh.post_commit_status(
            pr.head_sha,
            state=status_state,
            description=status_description,
            target_url=comment_url,
        )

    final_report = VerifyPRReport(
        pr=draft_report.pr,
        classification=draft_report.classification,
        verified_at=draft_report.verified_at,
        deck_valid=draft_report.deck_valid,
        deck_errors=draft_report.deck_errors,
        pytest_passed=draft_report.pytest_passed,
        pytest_summary=draft_report.pytest_summary,
        asr_rows=draft_report.asr_rows,
        enrich_rows=draft_report.enrich_rows,
        passed=draft_report.passed,
        status_state=draft_report.status_state,
        status_description=draft_report.status_description,
        comment_url=comment_url,
        dry_run=dry_run,
        eval_smoke_rows=draft_report.eval_smoke_rows,
    )

    if console is not None:
        render_verify_pr_report(console, final_report)

    return final_report
