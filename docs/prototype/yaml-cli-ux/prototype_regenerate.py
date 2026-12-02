#!/usr/bin/env python3
"""PROTOTYPE (throwaway) — Interactive Rich `anki-german regenerate <key>` (Ticket #10, REQ-SRC-07).

Features demonstrated:
- Auto layout: 2x2 grid on wide screens (>= 110 cols), stacked top-banner on narrow screens.
- Whole-card pick ([1]/[2]/[3]) OR coupled field-group cherry-picking ([c]):
    * `example` ALWAYS moves `example.de` + `example.en` together
    * `story` ALWAYS moves `story.text` + `story.wiktionary_quote` together
- Mandatory final preview + diff confirmation ([y] Approve & write / [n] Back) before any file edit.

Run interactively:
    uv run python prototype_regenerate.py

Render non-interactively (including cherry-pick + approval preview demo):
    uv run python prototype_regenerate.py --demo-preview
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass

from rich import box
from rich.console import Console, Group
from rich.panel import Panel
from rich.prompt import Prompt
from rich.table import Table
from rich.text import Text


@dataclass(frozen=True)
class ExamplePair:
    de: str
    en: str


@dataclass(frozen=True)
class StoryBlock:
    text: str
    wiktionary_quote: str


@dataclass(frozen=True)
class CandidateCard:
    label: str
    definition: str
    example: ExamplePair
    story: StoryBlock | None
    mnemonic: str
    disambig_hint: str
    qa_badges: tuple[tuple[str, str], ...]


CARD_HEADER = {
    "canonical_key": "notwendig|adj|",
    "display_word": "notwendig",
    "shard": "deck/cards/n.yaml",
    "position": "#0754",
    "cefr_cap": 10,
    "model": "gemma-4-31b-it",
}

CURRENT = CandidateCard(
    label="0: CURRENT (deck/cards/n.yaml)",
    definition="necessary, essential",
    example=ExamplePair(
        de="Ein Pass ist für die Reise **notwendig**.",
        en="A passport is necessary for the trip.",
    ),
    story=StoryBlock(
        text="Combines Not (need/distress) and wendig (agile). Originally something needed to avert a crisis.",
        wiktionary_quote="necessary to avert the distress",
    ),
    mnemonic="Think of needing to be agile (wendig) during a time of need (Not).",
    disambig_hint="formal · not: nötig",
    qa_badges=(("7/10w OK", "green"), ("Quote OK", "green"), ("PG OK", "green"), ("US-EN OK", "green")),
)

BATCHES: list[list[CandidateCard]] = [
    [
        CandidateCard(
            label="1: CANDIDATE [1]",
            definition="necessary, required",
            example=ExamplePair(
                de="Für diesen Job ist viel Erfahrung **notwendig**.",
                en="A lot of experience is necessary for this job.",
            ),
            story=StoryBlock(
                text="Built from Not (need, distress) and wendig (turning away): originally what is needed to avert distress.",
                wiktionary_quote="necessary to avert the distress",
            ),
            mnemonic="Something so urgent (Not) you must turn (wenden) to handle it.",
            disambig_hint="formal · not: nötig",
            qa_badges=(("7/10w OK", "green"), ("Quote OK", "green"), ("PG OK", "green"), ("US-EN OK", "green")),
        ),
        CandidateCard(
            label="2: CANDIDATE [2]",
            definition="essential, unavoidable",
            example=ExamplePair(
                de="Gute Vorbereitung ist vor der Prüfung **notwendig**.",
                en="Good preparation is essential before the exam.",
            ),
            story=StoryBlock(
                text="Combines Not (distress) and the rare root wendig (turning away), literally turning away a crisis.",
                wiktionary_quote="necessary to avert the distress",
            ),
            mnemonic="",
            disambig_hint="formal · not: nötig",
            qa_badges=(("7/10w OK", "green"), ("Quote OK", "green"), ("PG OK", "green"), ("US-EN OK", "green")),
        ),
        CandidateCard(
            label="3: CANDIDATE [3]",
            definition="necessary, indispensable",
            example=ExamplePair(
                de="Eine schnelle Entscheidung ist jetzt wirklich **notwendig**.",
                en="A quick decision is really necessary now.",
            ),
            story=StoryBlock(
                text="From Not (need) + wendig (agile/turning), describing action required to avert trouble.",
                wiktionary_quote="necessary to avert the distress",
            ),
            mnemonic="In an emergency (Not), staying agile (wendig) is necessary.",
            disambig_hint="formal · not: nötig",
            qa_badges=(("7/10w OK", "green"), ("Quote OK", "green"), ("PG OK", "green"), ("WARN: alt def", "yellow")),
        ),
    ],
    [
        CandidateCard(
            label="1: CANDIDATE [1] (Batch 2)",
            definition="necessary, essential",
            example=ExamplePair(
                de="Wasser ist für alle Menschen **notwendig**.",
                en="Water is essential for all people.",
            ),
            story=StoryBlock(
                text="Pairs Not (need, distress) with rare wendig (turning away) — originally what averts a crisis.",
                wiktionary_quote="necessary to avert the distress",
            ),
            mnemonic="Without it you face Not (distress).",
            disambig_hint="formal · not: nötig",
            qa_badges=(("6/10w OK", "green"), ("Quote OK", "green"), ("PG OK", "green"), ("US-EN OK", "green")),
        ),
        CandidateCard(
            label="2: CANDIDATE [2] (Batch 2)",
            definition="necessary, needed",
            example=ExamplePair(
                de="Manchmal sind kleine Änderungen im Plan **notwendig**.",
                en="Sometimes small changes to the plan are necessary.",
            ),
            story=StoryBlock(
                text="Built from Not (distress) + wendig (turning away): literally what turns away an urgent need.",
                wiktionary_quote="necessary to avert the distress",
            ),
            mnemonic="",
            disambig_hint="formal · not: nötig",
            qa_badges=(("7/10w OK", "green"), ("Quote OK", "green"), ("PG OK", "green"), ("US-EN OK", "green")),
        ),
        CandidateCard(
            label="3: CANDIDATE [3] (Batch 2)",
            definition="necessary, essential",
            example=ExamplePair(
                de="Für das Konzert ist eine Karte **notwendig**.",
                en="A ticket is necessary for the concert.",
            ),
            story=StoryBlock(
                text="Combines Not (need) and wendig (turning away) — originally an action required to avert distress.",
                wiktionary_quote="necessary to avert the distress",
            ),
            mnemonic="Turning (wendig) away a crisis (Not) is essential.",
            disambig_hint="formal · not: nötig",
            qa_badges=(("7/10w OK", "green"), ("Quote OK", "green"), ("PG OK", "green"), ("US-EN OK", "green")),
        ),
    ],
]


def _render_bold_md(text: str) -> Text:
    out = Text()
    for idx, chunk in enumerate(text.split("**")):
        out.append(chunk, style="bold underline yellow" if idx % 2 == 1 else "white")
    return out


def _card_panel(card: CandidateCard, *, border_style: str, compact: bool = False) -> Panel:
    badges = Text()
    for i, (txt, st) in enumerate(card.qa_badges):
        if i:
            badges.append(" ")
        badges.append(f"[{txt}]", style=st)

    grid = Table.grid(padding=(0, 1))
    grid.add_column(style="bold dim", width=9 if compact else 10, no_wrap=True)
    grid.add_column(ratio=1)
    grid.add_row("Def", Text(card.definition, style="bold white"))
    grid.add_row("Ex DE", _render_bold_md(card.example.de))
    grid.add_row("Ex EN", Text(card.example.en, style="bright_white"))
    if card.story:
        grid.add_row("Story", Text(card.story.text, style="white"))
        grid.add_row("Quote", Text(f'"{card.story.wiktionary_quote}"', style="dim italic"))
    else:
        grid.add_row("Story", Text("—", style="dim"))
    grid.add_row("Hook", Text(card.mnemonic or "—", style="cyan" if card.mnemonic else "dim"))
    grid.add_row("Hint", Text(card.disambig_hint or "—", style="magenta" if card.disambig_hint else "dim"))
    grid.add_row("QA", badges)

    return Panel(grid, title=f"[bold]{card.label}[/bold]", border_style=border_style, box=box.ROUNDED, padding=(0, 1))


def render_screen(console: Console, current: CandidateCard, candidates: list[CandidateCard], batch_num: int, layout: str) -> None:
    resolved_layout = ("grid-2x2" if console.width >= 110 else "top-banner") if layout == "auto" else layout

    header = Panel(
        f"[bold white]{CARD_HEADER['display_word']}[/bold white]  "
        f"[dim]({CARD_HEADER['canonical_key']} · {CARD_HEADER['position']} · {CARD_HEADER['shard']} · "
        f"CEFR <= {CARD_HEADER['cefr_cap']}w · model={CARD_HEADER['model']} · Batch {batch_num})[/dim]",
        title=f"[bold cyan]anki-german regenerate[/bold cyan] [dim](PROTOTYPE · layout={resolved_layout})[/dim]",
        border_style="cyan",
        padding=(0, 1),
    )
    console.print(header)

    if resolved_layout == "grid-2x2":
        row1 = Table.grid(expand=True, padding=(0, 1))
        row1.add_column(ratio=1)
        row1.add_column(ratio=1)
        row1.add_row(
            _card_panel(current, border_style="bright_blue", compact=True),
            _card_panel(candidates[0], border_style="green", compact=True),
        )
        row2 = Table.grid(expand=True, padding=(0, 1))
        row2.add_column(ratio=1)
        row2.add_column(ratio=1)
        row2.add_row(
            _card_panel(candidates[1], border_style="white", compact=True),
            _card_panel(candidates[2], border_style="white", compact=True),
        )
        console.print(row1)
        console.print(row2)
    else:
        console.print(_card_panel(current, border_style="bright_blue"))
        for idx, cand in enumerate(candidates, start=1):
            console.print(_card_panel(cand, border_style="green" if idx == 1 else "white"))

    controls = Panel(
        r"[bold green]\[1][/bold green] Pick #1   "
        r"[bold green]\[2][/bold green] Pick #2   "
        r"[bold green]\[3][/bold green] Pick #3   "
        r"[bold magenta]\[c][/bold magenta] Cherry-pick field groups   "
        r"[bold yellow]\[m][/bold yellow] 3 more   "
        r"[bold cyan]\[k][/bold cyan] Keep   "
        r"[bold red]\[q][/bold red] Quit",
        border_style="dim",
        padding=(0, 1),
    )
    console.print(controls)


def compose_cherry_pick(
    sources: list[CandidateCard],
    *,
    def_src: int,
    example_src: int,
    story_src: int,
    mnemonic_src: int,
    hint_src: int,
) -> tuple[CandidateCard, dict[str, int]]:
    """Compose a candidate while keeping coupled fields atomic (example.de+en, story.text+wiktionary_quote)."""
    origins = {
        "definition": def_src,
        "example (de + en)": example_src,
        "story (text + wiktionary_quote)": story_src,
        "mnemonic": mnemonic_src,
        "disambig_hint": hint_src,
    }
    merged = CandidateCard(
        label="FINAL PREVIEW (Pending Approval)",
        definition=sources[def_src].definition,
        example=sources[example_src].example,      # Atomic pair: de + en always travel together
        story=sources[story_src].story,            # Atomic pair: text + wiktionary_quote always travel together
        mnemonic=sources[mnemonic_src].mnemonic,
        disambig_hint=sources[hint_src].disambig_hint,
        qa_badges=(("7/10w OK", "green"), ("Quote OK", "green"), ("PG OK", "green"), ("US-EN OK", "green")),
    )
    return merged, origins


def render_approval_preview(
    console: Console,
    current: CandidateCard,
    proposed: CandidateCard,
    origins: dict[str, int] | None = None,
) -> None:
    diff_lines: list[Text] = []
    if proposed.definition != current.definition:
        diff_lines.append(Text(f"  - definition: {current.definition}", style="red"))
        diff_lines.append(Text(f"  + definition: {proposed.definition}", style="green"))
    if proposed.example != current.example:
        diff_lines.append(Text(f"  - example.de: {current.example.de}", style="red"))
        diff_lines.append(Text(f"  + example.de: {proposed.example.de}", style="green"))
        diff_lines.append(Text(f"  - example.en: {current.example.en}", style="red"))
        diff_lines.append(Text(f"  + example.en: {proposed.example.en}", style="green"))
    if proposed.story != current.story:
        old_s = current.story.text if current.story else "(none)"
        new_s = proposed.story.text if proposed.story else "(none)"
        diff_lines.append(Text(f"  - story.text: {old_s}", style="red"))
        diff_lines.append(Text(f"  + story.text: {new_s}", style="green"))
        old_q = current.story.wiktionary_quote if current.story else "(none)"
        new_q = proposed.story.wiktionary_quote if proposed.story else "(none)"
        if old_q != new_q:
            diff_lines.append(Text(f"  - story.wiktionary_quote: {old_q}", style="red"))
            diff_lines.append(Text(f"  + story.wiktionary_quote: {new_q}", style="green"))
    if proposed.mnemonic != current.mnemonic:
        diff_lines.append(Text(f"  - mnemonic: {current.mnemonic or '(none)'}", style="red"))
        diff_lines.append(Text(f"  + mnemonic: {proposed.mnemonic or '(none)'}", style="green"))
    if proposed.disambig_hint != current.disambig_hint:
        diff_lines.append(Text(f"  - disambig_hint: {current.disambig_hint or '(none)'}", style="red"))
        diff_lines.append(Text(f"  + disambig_hint: {proposed.disambig_hint or '(none)'}", style="green"))

    if not diff_lines:
        diff_lines.append(Text("  (No changes vs. current card)", style="dim"))

    audio_note = (
        Text("Audio impact: example.de changed -> sentence MP3 hash invalidated (re-synthesized on next generate-audio / verify-pr).", style="yellow")
        if proposed.example.de != current.example.de
        else Text("Audio impact: German text unchanged -> existing MP3 clips remain valid.", style="green")
    )

    body_parts: list = [_card_panel(proposed, border_style="bold yellow")]
    if origins:
        summary = ", ".join(f"{k}=#{v}" for k, v in origins.items())
        body_parts.append(Text(f"Field sources (0=Current, 1-3=Candidates): {summary}", style="dim"))
    body_parts.append(Text(f"Diff against {CARD_HEADER['shard']} ({CARD_HEADER['canonical_key']}):", style="bold white"))
    body_parts.extend(diff_lines)
    body_parts.append(audio_note)

    console.print(
        Panel(
            Group(*body_parts),
            title="[bold yellow]Preview & Approve Before Writing[/bold yellow]",
            border_style="yellow",
            padding=(0, 1),
        )
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Prototype interactive Rich regenerate UI")
    parser.add_argument("--layout", choices=["auto", "grid-2x2", "top-banner"], default="auto")
    parser.add_argument("--demo-preview", action="store_true", help="Non-interactive demo of cherry-pick + approval preview")
    args = parser.parse_args()

    console = Console()
    batch_idx = 0

    if args.demo_preview:
        candidates = BATCHES[0]
        sources = [CURRENT, *candidates]
        merged, origins = compose_cherry_pick(
            sources,
            def_src=0,       # Keep Current definition
            example_src=2,   # Take Candidate 2's coupled example (de + en)
            story_src=1,     # Take Candidate 1's coupled story (text + wiktionary_quote)
            mnemonic_src=0,  # Keep Current mnemonic
            hint_src=0,      # Keep Current disambig_hint
        )
        render_approval_preview(console, CURRENT, merged, origins=origins)
        return

    while True:
        candidates = BATCHES[batch_idx % len(BATCHES)]
        sources = [CURRENT, *candidates]
        render_screen(console, CURRENT, candidates, batch_num=batch_idx + 1, layout=args.layout)
        choice = Prompt.ask("Action", choices=["1", "2", "3", "c", "m", "k", "q"], default="k")

        if choice == "m":
            batch_idx += 1
            console.print("[yellow]Generating 3 fresh candidates (temperature +0.15, steering away from prior batch)...[/yellow]\n")
            continue
        if choice == "k":
            console.print("[cyan]Kept current card unchanged.[/cyan]")
            return
        if choice == "q":
            console.print("[dim]Exited without saving.[/dim]")
            return

        origins = None
        if choice in {"1", "2", "3"}:
            picked = candidates[int(choice) - 1]
            proposed = CandidateCard(
                label=f"FINAL PREVIEW — Candidate [{choice}] (Pending Approval)",
                definition=picked.definition,
                example=picked.example,
                story=picked.story,
                mnemonic=picked.mnemonic,
                disambig_hint=picked.disambig_hint,
                qa_badges=picked.qa_badges,
            )
        else:
            console.print("[bold magenta]Cherry-pick coupled field groups (0=Current, 1=Cand 1, 2=Cand 2, 3=Cand 3):[/bold magenta]")
            def_src = int(Prompt.ask("  definition", choices=["0", "1", "2", "3"], default="0"))
            ex_src = int(Prompt.ask("  example (de + en together)", choices=["0", "1", "2", "3"], default="1"))
            st_src = int(Prompt.ask("  story (text + wiktionary_quote together)", choices=["0", "1", "2", "3"], default="1"))
            mn_src = int(Prompt.ask("  mnemonic", choices=["0", "1", "2", "3"], default="0"))
            hi_src = int(Prompt.ask("  disambig_hint", choices=["0", "1", "2", "3"], default="0"))
            proposed, origins = compose_cherry_pick(
                sources,
                def_src=def_src,
                example_src=ex_src,
                story_src=st_src,
                mnemonic_src=mn_src,
                hint_src=hi_src,
            )

        render_approval_preview(console, CURRENT, proposed, origins=origins)
        approve = Prompt.ask("Approve and write to YAML?", choices=["y", "n"], default="n")
        if approve == "y":
            console.print(f"[bold green]Approved! (Prototype: would write {CARD_HEADER['canonical_key']} to {CARD_HEADER['shard']})[/bold green]")
            return
        console.print("[yellow]Returned to candidate view — nothing written.[/yellow]\n")


if __name__ == "__main__":
    main()
