#!/usr/bin/env python3
"""PROTOTYPE (throwaway) — `anki-german verify-pr <PR#>` flow (Ticket #10, REQ-CODE-08).

Simulates changed-file + card-field diff classification, local Apple Silicon Qwen3 + MLX ASR checks,
structured GitHub PR comment generation, and commit-pinned `local-hardware-verify` status payload.

Run with:
    uv run python prototype_verify_pr.py --scenario card-audio
    uv run python prototype_verify_pr.py --scenario english-only
    uv run python prototype_verify_pr.py --scenario pipeline-audio
"""

from __future__ import annotations

import argparse
import json

from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.table import Table


SCENARIOS = {
    "card-audio": {
        "pr_number": 42,
        "title": "Fix ExampleDE valency for `bahnen` and typo in `notwendig`",
        "head_sha": "a1b2c3d4e5f678901234567890abcdef12345678",
        "changed_files": ["deck/cards/b.yaml", "deck/cards/n.yaml"],
        "tier": "Tier 1 — Card German Audio Text Changed",
        "affected_cards": [
            {"key": "bahnen|verb|insep", "fields": ["example_de", "example_en"], "clips": ["sent"]},
            {"key": "notwendig|adj|", "fields": ["example_de"], "clips": ["sent"]},
        ],
        "asr_results": [
            {
                "key": "bahnen|verb|insep",
                "clip": "sent",
                "text": "Das Wasser bahnt sich einen Weg durch den Wald.",
                "asr": "Das Wasser bahnt sich einen Weg durch den Wald.",
                "wer": 0.0,
                "dur_s": 3.42,
                "peak": 0.891,
                "rms_db": -18.4,
                "status": "PASS",
            },
            {
                "key": "notwendig|adj|",
                "clip": "sent",
                "text": "Ein Pass ist für die Reise notwendig.",
                "asr": "Ein Pass ist für die Reise notwendig.",
                "wer": 0.0,
                "dur_s": 2.95,
                "peak": 0.874,
                "rms_db": -18.7,
                "status": "PASS",
            },
        ],
        "verdict": "success",
        "description": "PASS: 2/2 changed German clips synthesized (Qwen3) & verified via local MLX ASR (0 acoustic/WER errors)",
    },
    "english-only": {
        "pr_number": 43,
        "title": "Fix British spelling 'colour' -> 'color' on Farbe card",
        "head_sha": "99887766554433221100ffeeddccbbaa99887766",
        "changed_files": ["deck/cards/f.yaml"],
        "tier": "Tier 0 — Offline Only (No German Audio / Pipeline Code Changed)",
        "affected_cards": [
            {"key": "Farbe|noun|f", "fields": ["definition", "example_en"], "clips": []},
        ],
        "asr_results": [],
        "verdict": "success",
        "description": "PASS (Tier 0): No German audio text, audio.py, or enrich.py changed; offline invariants passed",
    },
    "pipeline-audio": {
        "pr_number": 44,
        "title": "Fix ffmpeg alimiter :level=false in audio.py",
        "head_sha": "deadbeef1234567890abcdef1234567890abcdef",
        "changed_files": ["src/anki_german/audio.py", "tests/test_audio.py"],
        "tier": "Tier 2 — Pipeline Audio Code Changed (20-Card Stratified Smoke + Dual-Sep Check)",
        "affected_cards": [],
        "asr_results": [
            {
                "key": "umgehen|verb|sep",
                "clip": "word",
                "text": "umgehen.",
                "asr": "umgehen",
                "wer": 0.0,
                "dur_s": 1.18,
                "peak": 0.912,
                "rms_db": -18.2,
                "status": "PASS",
            },
            {
                "key": "der Chip (smoke #14/20)",
                "clip": "word",
                "text": "der Chip.",
                "asr": "der Schiff",
                "wer": 0.5,
                "dur_s": 1.04,
                "peak": 0.905,
                "rms_db": -18.5,
                "status": "FAIL (ASR mismatch)",
            },
        ],
        "verdict": "failure",
        "description": "FAIL: 1/20 stratified audio smoke clips failed local MLX ASR check (see PR comment)",
    },
}


def build_pr_comment(sc: dict) -> str:
    short_sha = sc["head_sha"][:7]
    badge = "✅ PASS" if sc["verdict"] == "success" else "❌ FAIL"
    lines = [
        "<!-- anki-german:verify-pr -->",
        f"## Local Hardware PR Verification — {badge}",
        "",
        f"- **Verified commit:** `{short_sha}` (`{sc['head_sha']}`)",
        f"- **Trigger tier:** {sc['tier']}",
        f"- **Changed files:** {', '.join(f'`{f}`' for f in sc['changed_files'])}",
        "- **Local stack:** Apple Silicon MLX · `Qwen3-TTS-12Hz-1.7B-Base` (0.80x) · `primeline/whisper-large-v3-turbo-german` (100% local, zero cloud upload)",
        "",
    ]
    if sc["asr_results"]:
        lines.extend(
            [
                "### Audio Synthesis, Acoustic & Local German ASR Checks",
                "",
                "| Card | Clip | Dur | Peak | RMS | Local ASR Transcript | WER | Result |",
                "| --- | --- | ---: | ---: | ---: | --- | ---: | --- |",
            ]
        )
        for r in sc["asr_results"]:
            lines.append(
                f"| `{r['key']}` | {r['clip']} | {r['dur_s']:.2f}s | {r['peak']:.3f} | {r['rms_db']:.1f} dBFS | `{r['asr']}` | {r['wer']:.2f} | **{r['status']}** |"
            )
        lines.append("")
    else:
        lines.append("_No German audio-bearing fields, `audio.py`, or `enrich.py` changed — local TTS/ASR synthesis skipped._\n")

    lines.extend(
        [
            "### Offline Invariants",
            "- YAML schema & `locked_fields`: PASS",
            "- A1 Floor (`#0001–#0100`) & Lead Time `>= 80`: PASS",
            "- `uv run pytest`: PASS",
            "",
            f"_Status check `local-hardware-verify` set to **`{sc['verdict']}`** on commit `{short_sha}`._",
        ]
    )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Prototype verify-pr <PR#> flow")
    parser.add_argument("--scenario", choices=list(SCENARIOS.keys()), default="card-audio")
    parser.add_argument("--width", type=int, default=118)
    args = parser.parse_args()

    sc = SCENARIOS[args.scenario]
    console = Console(width=args.width)
    short_sha = sc["head_sha"][:7]

    console.print(
        Panel(
            f"[bold]PR #{sc['pr_number']}:[/bold] {sc['title']}\n"
            f"[bold]Commit:[/bold] [cyan]{short_sha}[/cyan]  ·  "
            f"[bold]Tier:[/bold] {sc['tier']}\n"
            f"[bold]Files:[/bold] {', '.join(sc['changed_files'])}",
            title="[bold cyan]anki-german verify-pr[/bold cyan] [dim](PROTOTYPE)[/dim]",
            border_style="cyan",
            padding=(0, 1),
        )
    )

    if sc["asr_results"]:
        tbl = Table(title="Local Hardware Checks (Qwen3-TTS + Acoustic + MLX Whisper German)", box=box.SIMPLE_HEAVY, expand=True)
        tbl.add_column("Card / Clip", style="bold", no_wrap=True)
        tbl.add_column("Acoustic", style="dim", no_wrap=True)
        tbl.add_column("Local ASR Transcript", ratio=1)
        tbl.add_column("WER", justify="right", no_wrap=True)
        tbl.add_column("Result", no_wrap=True)
        for r in sc["asr_results"]:
            style = "bold green" if r["status"] == "PASS" else "bold red"
            tbl.add_row(
                f"{r['key']} ({r['clip']})",
                f"{r['dur_s']:.2f}s · pk {r['peak']:.2f} · {r['rms_db']:.1f}dB",
                r["asr"],
                f"{r['wer']:.2f}",
                f"[{style}]{r['status']}[/{style}]",
            )
        console.print(tbl)

    status_payload = {
        "endpoint": f"POST repos/wblakecaldwell/anki-german-roots-first/statuses/{sc['head_sha']}",
        "body": {
            "state": sc["verdict"],
            "context": "local-hardware-verify",
            "description": sc["description"],
            "target_url": f"https://github.com/wblakecaldwell/anki-german-roots-first/pull/{sc['pr_number']}#issuecomment-123456789",
        },
    }

    console.print(
        Panel(
            json.dumps(status_payload, indent=2),
            title="[bold]GitHub Commit Status API Contract (Commit-Pinned)[/bold]",
            border_style="green" if sc["verdict"] == "success" else "red",
        )
    )

    console.print(
        Panel(
            build_pr_comment(sc),
            title="[bold]Structured GitHub PR Comment Template[/bold]",
            border_style="dim",
        )
    )


if __name__ == "__main__":
    main()
