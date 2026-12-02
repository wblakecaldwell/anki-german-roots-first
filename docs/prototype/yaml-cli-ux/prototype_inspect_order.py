#!/usr/bin/env python3
"""PROTOTYPE (throwaway) — `anki-german inspect-order --with-compounds` (Ticket #10, REQ-ROOT-12).

Run with:
    uv run python prototype_inspect_order.py
    uv run python prototype_inspect_order.py --origin added_root
    uv run python prototype_inspect_order.py --key "Natur|noun|f"
    uv run python prototype_inspect_order.py --simulate-violation
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass

from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich.tree import Tree


@dataclass(frozen=True)
class OrderRow:
    position: int
    key: str
    display: str
    origin: str  # core | pulled_forward | added_root
    freq_rank: int | None
    lemma_rank: int | None
    dependents: tuple[tuple[str, int], ...]  # (display_word, dependent_position)
    prereqs: tuple[tuple[str, int], ...] = ()


SAMPLE_ROWS: list[OrderRow] = [
    OrderRow(
        position=101,
        key="recht|adj|",
        display="recht",
        origin="pulled_forward",
        freq_rank=291,
        lemma_rank=291,
        dependents=(("richtig", 181), ("rechtlich", 2379), ("regelrecht", 4078), ("gerecht", 2410)),
    ),
    OrderRow(
        position=102,
        key="mögen|verb|insep",
        display="mögen",
        origin="pulled_forward",
        freq_rank=534,
        lemma_rank=534,
        dependents=(("möglich", 182), ("Vermögen", 2063), ("ermöglichen", 1620)),
    ),
    OrderRow(
        position=103,
        key="wirken|verb|insep",
        display="wirken",
        origin="pulled_forward",
        freq_rank=655,
        lemma_rank=655,
        dependents=(("wirklich", 183), ("Wirkung", 952), ("wirksam", 3285), ("Auswirkung", 2144)),
    ),
    OrderRow(
        position=104,
        key="Natur|noun|f",
        display="die Natur",
        origin="pulled_forward",
        freq_rank=694,
        lemma_rank=694,
        dependents=(("natürlich", 184), ("Naturschutz", 4419)),
    ),
    OrderRow(
        position=105,
        key="eigen|adj|",
        display="eigen",
        origin="pulled_forward",
        freq_rank=1153,
        lemma_rank=1153,
        dependents=(("eigentlich", 185), ("Eigentum", 2704), ("Eigenschaft", 2934)),
    ),
    OrderRow(
        position=132,
        key="wickeln|verb|insep",
        display="wickeln",
        origin="added_root",
        freq_rank=None,
        lemma_rank=7840,
        dependents=(("entwickeln", 679), ("Entwickler", 2751), ("Entwicklung", 512)),
    ),
    OrderRow(
        position=145,
        key="deuten|verb|insep",
        display="deuten",
        origin="pulled_forward",
        freq_rank=2873,
        lemma_rank=2873,
        dependents=(("deutlich", 225), ("bedeuten", 857), ("eindeutig", 1205)),
    ),
    OrderRow(
        position=422,
        key="Not|noun|f",
        display="die Not",
        origin="pulled_forward",
        freq_rank=1648,
        lemma_rank=1648,
        dependents=(("notwendig", 754), ("Notfall", 2910), ("Notlage", 4512)),
    ),
]


def _origin_badge(origin: str) -> Text:
    if origin == "pulled_forward":
        return Text("pulled", style="bold cyan")
    if origin == "added_root":
        return Text("added", style="bold magenta")
    return Text("core", style="dim")


def _lead_style(lead: int, min_lead: int = 80) -> str:
    if lead < min_lead:
        return "bold red"
    if lead <= min_lead + 10:
        return "bold yellow"
    return "green"


def render_table(console: Console, rows: list[OrderRow], *, simulate_violation: bool = False) -> None:
    if simulate_violation:
        rows = list(rows)
        rows[3] = OrderRow(
            position=104,
            key="Natur|noun|f",
            display="die Natur",
            origin="pulled_forward",
            freq_rank=694,
            lemma_rank=694,
            dependents=(("natürlich", 151), ("Naturschutz", 4419)),
        )

    violations = 0
    min_lead_seen = 10**9
    for r in rows:
        for _, dep_pos in r.dependents:
            lead = dep_pos - r.position
            min_lead_seen = min(min_lead_seen, lead)
            if lead < 80:
                violations += 1

    status_color = "red" if violations else "green"
    status_label = f"FAIL ({violations} lead-time violation)" if violations else "PASS (0 violations)"

    console.print(
        Panel(
            f"[bold]Deck Order:[/bold] deck/order.yaml  ·  "
            f"[bold]Total:[/bold] 5,126 (5,000 Core + 126 Added Roots, 268 Pulled Forward)\n"
            f"[bold]A1 Floor (#0001–#0100):[/bold] [green]0 roots[/green]  ·  "
            f"[bold]Min Lead Time:[/bold] [{status_color}]+{min_lead_seen}[/{status_color}] (req >= +80)  ·  "
            f"[bold]Status:[/bold] [{status_color}]{status_label}[/{status_color}]",
            title="[bold]anki-german inspect-order --with-compounds[/bold] [dim](PROTOTYPE)[/dim]",
            border_style="cyan",
            padding=(0, 1),
        )
    )

    table = Table(box=box.SIMPLE_HEAVY, show_lines=False, pad_edge=False, expand=True)
    table.add_column("Pos", style="bold", justify="right", width=6, no_wrap=True)
    table.add_column("Origin", width=7, no_wrap=True)
    table.add_column("Root", style="bold white", width=16, no_wrap=True)
    table.add_column("Rank", justify="right", style="dim", width=8, no_wrap=True)
    table.add_column("Min Lead", justify="right", width=9, no_wrap=True)
    table.add_column("Dependent Compounds (Pos, Lead Time)", ratio=1)

    for r in rows:
        sorted_deps = sorted(r.dependents, key=lambda x: x[1])
        min_lead = min((pos - r.position for _, pos in sorted_deps), default=0)
        rank_str = f"#{r.freq_rank:,}" if r.freq_rank is not None else f"~{r.lemma_rank:,}"
        lead_text = Text(f"+{min_lead}", style=_lead_style(min_lead))
        if min_lead < 80:
            lead_text.append(" ✗", style="bold red")

        dep_chunks = Text()
        shown = sorted_deps[:4]
        for idx, (word, dep_pos) in enumerate(shown):
            lead = dep_pos - r.position
            if idx:
                dep_chunks.append("  ·  ", style="dim")
            dep_chunks.append(word, style="white")
            dep_chunks.append(f" (#{dep_pos:04d}, ", style="dim")
            dep_chunks.append(f"+{lead}", style=_lead_style(lead))
            dep_chunks.append(")", style="dim")
        if len(sorted_deps) > len(shown):
            dep_chunks.append(f"  +{len(sorted_deps) - len(shown)} more", style="dim italic")

        table.add_row(f"#{r.position:04d}", _origin_badge(r.origin), r.display, rank_str, lead_text, dep_chunks)

    console.print(table)


def render_key_tree(console: Console, row: OrderRow) -> None:
    tree = Tree(
        f"[bold white]#{row.position:04d} {row.display}[/bold white] "
        f"[dim]({row.key} · {row.origin} · freq #{row.freq_rank or f'~{row.lemma_rank}'})[/dim]"
    )
    branch = tree.add("[bold cyan]Dependent Compounds[/bold cyan]")
    for word, dep_pos in sorted(row.dependents, key=lambda x: x[1]):
        lead = dep_pos - row.position
        branch.add(f"[white]{word}[/white] [dim]#{dep_pos:04d}[/dim]  [{_lead_style(lead)}]lead +{lead}[/{_lead_style(lead)}]")
    console.print(Panel(tree, title="[bold]Root Lineage View[/bold]", border_style="cyan"))


def main() -> None:
    parser = argparse.ArgumentParser(description="Prototype inspect-order --with-compounds")
    parser.add_argument("--origin", choices=["all", "pulled_forward", "added_root"], default="all")
    parser.add_argument("--key", default=None, help="Inspect a single root canonical_key in tree view")
    parser.add_argument("--simulate-violation", action="store_true", help="Show red violation highlighting")
    parser.add_argument("--width", type=int, default=116)
    args = parser.parse_args()

    console = Console(width=args.width)
    rows = SAMPLE_ROWS
    if args.origin != "all":
        rows = [r for r in rows if r.origin == args.origin]

    if args.key:
        match = next((r for r in SAMPLE_ROWS if r.key == args.key), None)
        if not match:
            console.print(f"[red]Key not found in prototype sample: {args.key}[/red]")
            raise SystemExit(1)
        render_key_tree(console, match)
        return

    render_table(console, rows, simulate_violation=args.simulate_violation)


if __name__ == "__main__":
    main()
