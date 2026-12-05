"""Interactive Rich `anki-german regenerate <key>` workflow for Card Source YAML (REQ-SRC-07)."""

from __future__ import annotations

import copy
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import click
from rich import box
from rich.console import Console, Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from anki_german.enrich import (
    LLMRunner,
    cefr_band_for_rank,
    generate_item_content,
    resolve_etymology_context,
    strip_control_chars,
    validate_disambig_hint,
    verify_classroom_safe,
    verify_example_de,
    verify_example_en,
    verify_quote,
    verify_story,
    verify_us_english,
)
from anki_german.order import PlannedItem
from anki_german.store import (
    Card,
    CardExample,
    CardStory,
    DeckOrder,
    shard_letter_for_key,
    shard_path,
    strip_markdown_bold,
    upsert_card,
    validate_card,
)
from anki_german.wiktionary import WiktionaryIndex

_WORD_TOK_RE = re.compile(r"[A-Za-zÄÖÜäöüß]+", re.UNICODE)

PromptFn = Callable[[str, Sequence[str], str], str]


@dataclass(frozen=True)
class CardMeta:
    """Header metadata shown in the Rich regenerate view."""

    canonical_key: str
    display_word: str
    shard_label: str
    position: int | None
    cefr_cap: int
    model: str


@dataclass(frozen=True)
class RegenCandidate:
    """Single candidate (or Current card) displayed in the regenerate comparison UI."""

    label: str
    definition: str
    example: CardExample
    story: CardStory | None
    mnemonic: str | None
    disambig_hint: str | None
    qa_badges: tuple[tuple[str, str], ...]


def resolve_layout(console_width: int, layout: str = "auto") -> str:
    """Resolve `auto` layout to `grid-2x2` on wide screens (>= 110 cols) or `top-banner` otherwise."""
    if layout == "auto":
        return "grid-2x2" if console_width >= 110 else "top-banner"
    return layout


def card_to_planned_item(
    card: Card,
    *,
    position: int = 1000,
    freq_rank: int | None = None,
    wiki: WiktionaryIndex | None = None,
) -> PlannedItem:
    """Build a `PlannedItem` view from a `Card` so deterministic QA & LLM prompts reuse one pipeline."""
    disambiguator = ""
    key_parts = card.canonical_key.split("|")
    if len(key_parts) >= 3:
        disambiguator = key_parts[2]

    etym_text = ""
    glosses: list[str] = [card.definition] if card.definition else []
    if wiki is not None:
        entries = wiki.lookup_exact(card.lemma, include_inflections=False)
        for entry in entries:
            if entry.pos == card.pos:
                if entry.etymology_text:
                    etym_text = entry.etymology_text
                if entry.glosses:
                    glosses = list(entry.glosses)
                break
        if not etym_text and entries:
            etym_text = entries[0].etymology_text or ""
    if not etym_text and card.story is not None and card.story.wiktionary_quote:
        etym_text = card.story.wiktionary_quote

    lexical_parts: list[dict[str, Any]] = []
    bound_affixes: list[str] = []
    for p in card.parts:
        if p.role == "promotable":
            lexical_parts.append(
                {
                    "part": p.text,
                    "canonical_key": p.ref or "",
                    "status": "promoted",
                    "part_gloss": p.gloss or "",
                }
            )
        elif p.role == "excluded":
            lexical_parts.append(
                {
                    "part": p.text,
                    "role": "excluded",
                    "reason": p.reason or "low_freq",
                    "status": "skipped_low_freq",
                    "part_gloss": p.gloss or "",
                }
            )
        elif p.role == "affix":
            bound_affixes.append(p.text)

    kind = "simple"
    if len(lexical_parts) >= 2:
        kind = "compound"
    elif lexical_parts or bound_affixes:
        kind = "derivation"

    return PlannedItem(
        position=position,
        canonical_key=card.canonical_key,
        lemma=card.lemma,
        pos=card.pos,
        disambiguator=disambiguator,
        origin="core",
        freq_rank=freq_rank,
        zipf=4.0,
        display_word=card.display_word,
        tts_word=card.display_word,
        word_sub=card.word_sub_hint or "",
        ipa=card.ipa,
        glosses=glosses,
        morph=copy.deepcopy(card.morphology),
        grammar_html="",
        etymology_text=etym_text,
        make_prod=card.make_prod,
        kind=kind,
        template_name="",
        lexical_parts=lexical_parts,
        bound_affixes=bound_affixes,
    )


def compute_qa_badges(
    item: PlannedItem,
    *,
    definition: str,
    example: CardExample,
    story: CardStory | None,
    mnemonic: str | None,
    disambig_hint: str | None,
    etym_context: str,
    wiki: WiktionaryIndex | None,
) -> tuple[tuple[str, str], ...]:
    """Run deterministic QA gates on a candidate and return color-coded Rich badges."""
    badges: list[tuple[str, str]] = []
    _, max_w = cefr_band_for_rank(item.freq_rank, item.position)
    n_words = len(_WORD_TOK_RE.findall(strip_markdown_bold(example.de)))

    ex_de_ok, _ = verify_example_de(item, example.de, wiki)
    ex_en_ok, _ = verify_example_en(item, example.en, definition=definition)
    if ex_de_ok and ex_en_ok:
        badges.append((f"{n_words}/{max_w}w OK", "green"))
    else:
        badges.append((f"{n_words}/{max_w}w FAIL", "red"))

    excl_roots = [
        p.get("part", "")
        for p in item.lexical_parts
        if p.get("role") == "excluded" or p.get("status") == "skipped_low_freq"
    ]
    st_text = story.text if story is not None else ""
    st_quote = story.wiktionary_quote if story is not None else ""
    st_ok, _ = verify_story(st_text, excluded_roots=excl_roots)
    qt_ok, _ = verify_quote(
        st_quote,
        etym_context,
        story=st_text,
        kind=item.kind,
        has_excluded_root=bool(excl_roots),
    )
    if st_ok and qt_ok:
        badges.append(("Quote OK", "green"))
    else:
        badges.append(("Quote WARN", "yellow"))

    pg_ok, _ = verify_classroom_safe(
        definition,
        example.de,
        example.en,
        story=st_text,
        mnemonic=mnemonic or "",
    )
    badges.append(("PG OK", "green") if pg_ok else ("PG FAIL", "red"))

    us_checks = [
        verify_us_english(definition, field="definition")[0],
        verify_us_english(example.en, field="example_en")[0],
        verify_us_english(st_text, field="story")[0],
        verify_us_english(mnemonic or "", field="mnemonic")[0],
    ]
    if disambig_hint:
        us_checks.append(
            validate_disambig_hint(
                disambig_hint, item.lemma, item.pos, definition=definition
            )[0]
        )
    badges.append(("US-EN OK", "green") if all(us_checks) else ("US-EN WARN", "yellow"))
    return tuple(badges)


def card_to_candidate(
    card: Card,
    *,
    label: str,
    item: PlannedItem,
    etym_context: str,
    wiki: WiktionaryIndex | None,
) -> RegenCandidate:
    """Wrap a `Card` as a `RegenCandidate` with live deterministic QA badges."""
    badges = compute_qa_badges(
        item,
        definition=card.definition,
        example=card.example,
        story=card.story,
        mnemonic=card.mnemonic,
        disambig_hint=card.disambig_hint,
        etym_context=etym_context,
        wiki=wiki,
    )
    return RegenCandidate(
        label=label,
        definition=card.definition,
        example=card.example,
        story=card.story,
        mnemonic=card.mnemonic,
        disambig_hint=card.disambig_hint,
        qa_badges=badges,
    )


def _memory_hooks_preserved_note(canonical_key: str) -> str:
    return (
        "Memory hooks preserved "
        f"(use 'anki-german generate-mnemonics --keys {canonical_key}' to rewrite hooks)."
    )


def compose_cherry_pick(
    sources: Sequence[RegenCandidate],
    *,
    def_src: int,
    example_src: int,
    story_src: int,
    hint_src: int,
    mnemonic_src: int | None = None,
    qa_badges: tuple[tuple[str, str], ...] = (),
) -> tuple[RegenCandidate, dict[str, int]]:
    """Compose a candidate keeping coupled field groups atomic (`example.de+en`, `story.text+quote`).

    Memory Hooks are preserved untouched from the current card (`sources[0]`).
    """
    del mnemonic_src  # Memory Hooks are owned by `generate-mnemonics` (ADR-0004).
    origins = {
        "definition": def_src,
        "example (de + en)": example_src,
        "story (text + wiktionary_quote)": story_src,
        "disambig_hint": hint_src,
    }
    merged = RegenCandidate(
        label="FINAL PREVIEW (Pending Approval)",
        definition=sources[def_src].definition,
        example=sources[example_src].example,
        story=sources[story_src].story,
        mnemonic=sources[0].mnemonic,
        disambig_hint=sources[hint_src].disambig_hint,
        qa_badges=qa_badges or sources[example_src].qa_badges,
    )
    return merged, origins


def apply_candidate_to_card(card: Card, candidate: RegenCandidate) -> Card:
    """Apply an approved `RegenCandidate` to a `Card`, preserving grammar/parts/hooks/locked metadata."""
    return Card(
        canonical_key=card.canonical_key,
        lemma=card.lemma,
        pos=card.pos,
        ipa=card.ipa,
        morphology=copy.deepcopy(card.morphology),
        word_sub_hint=card.word_sub_hint,
        parts=list(card.parts),
        definition=strip_control_chars(candidate.definition),
        disambig_hint=(
            strip_control_chars(candidate.disambig_hint)
            if candidate.disambig_hint
            else None
        ),
        example=CardExample(
            de=strip_control_chars(candidate.example.de),
            en=strip_control_chars(candidate.example.en),
        ),
        story=(
            CardStory(
                text=strip_control_chars(candidate.story.text),
                wiktionary_quote=strip_control_chars(candidate.story.wiktionary_quote),
            )
            if candidate.story is not None
            else None
        ),
        mnemonic=card.mnemonic,
        hook_vivid=card.hook_vivid,
        hook_gender=card.hook_gender,
        tts_override=copy.deepcopy(card.tts_override),
        make_prod=card.make_prod,
        locked_fields=list(card.locked_fields),
    )


def _render_bold_md(text: str) -> Text:
    out = Text()
    for idx, chunk in enumerate(text.split("**")):
        out.append(chunk, style="bold underline yellow" if idx % 2 == 1 else "white")
    return out


def _card_panel(
    cand: RegenCandidate, *, border_style: str, compact: bool = False
) -> Panel:
    badges = Text()
    for i, (txt, st) in enumerate(cand.qa_badges):
        if i:
            badges.append(" ")
        badges.append(f"[{txt}]", style=st)

    grid = Table.grid(padding=(0, 1))
    grid.add_column(style="bold dim", width=9 if compact else 10, no_wrap=True)
    grid.add_column(ratio=1)
    grid.add_row("Def", Text(cand.definition, style="bold white"))
    grid.add_row("Ex DE", _render_bold_md(cand.example.de))
    grid.add_row("Ex EN", Text(cand.example.en, style="bright_white"))
    if cand.story is not None:
        grid.add_row("Story", Text(cand.story.text, style="white"))
        grid.add_row(
            "Quote", Text(f'"{cand.story.wiktionary_quote}"', style="dim italic")
        )
    else:
        grid.add_row("Story", Text("—", style="dim"))
    grid.add_row(
        "Hint",
        Text(
            cand.disambig_hint or "—", style="magenta" if cand.disambig_hint else "dim"
        ),
    )
    grid.add_row("QA", badges)

    return Panel(
        grid,
        title=f"[bold]{cand.label}[/bold]",
        border_style=border_style,
        box=box.ROUNDED,
        padding=(0, 1),
    )


def render_candidate_screen(
    console: Console,
    meta: CardMeta,
    current: RegenCandidate,
    candidates: Sequence[RegenCandidate],
    *,
    batch_num: int = 1,
    layout: str = "auto",
) -> str:
    """Render the responsive comparison screen (`grid-2x2` >= 110 cols, else `top-banner`)."""
    resolved_layout = resolve_layout(console.width, layout)
    pos_str = f"#{meta.position:04d} · " if meta.position is not None else ""

    header = Panel(
        f"[bold white]{meta.display_word}[/bold white]  "
        f"[dim]({meta.canonical_key} · {pos_str}{meta.shard_label} · "
        f"CEFR <= {meta.cefr_cap}w · model={meta.model} · Batch {batch_num})[/dim]",
        title=f"[bold cyan]anki-german regenerate[/bold cyan] [dim](layout={resolved_layout})[/dim]",
        border_style="cyan",
        padding=(0, 1),
    )
    console.print(header)

    if resolved_layout == "grid-2x2" and len(candidates) >= 3:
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
            console.print(
                _card_panel(cand, border_style="green" if idx == 1 else "white")
            )

    controls = Panel(
        r"[bold green]\[1][/bold green] Pick #1   "
        r"[bold green]\[2][/bold green] Pick #2   "
        r"[bold green]\[3][/bold green] Pick #3   "
        r"[bold magenta]\[c][/bold magenta] Cherry-pick field groups   "
        r"[bold yellow]\[m][/bold yellow] 3 more   "
        r"[bold cyan]\[k][/bold cyan] Keep   "
        r"[bold red]\[q][/bold red] Quit"
        f"\n[dim]{_memory_hooks_preserved_note(meta.canonical_key)}[/dim]",
        border_style="dim",
        padding=(0, 1),
    )
    console.print(controls)
    return resolved_layout


def render_approval_preview(
    console: Console,
    meta: CardMeta,
    current: RegenCandidate,
    proposed: RegenCandidate,
    *,
    origins: dict[str, int] | None = None,
) -> None:
    """Render mandatory Final Preview + Diff + Audio Impact confirmation panel before YAML write."""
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
            diff_lines.append(
                Text(f"  + story.wiktionary_quote: {new_q}", style="green")
            )
    if (proposed.disambig_hint or "") != (current.disambig_hint or ""):
        diff_lines.append(
            Text(f"  - disambig_hint: {current.disambig_hint or '(none)'}", style="red")
        )
        diff_lines.append(
            Text(
                f"  + disambig_hint: {proposed.disambig_hint or '(none)'}",
                style="green",
            )
        )

    if not diff_lines:
        diff_lines.append(Text("  (No changes vs. current card)", style="dim"))

    audio_note = (
        Text(
            "Audio impact: example.de changed -> sentence MP3 hash invalidated "
            "(re-synthesized on next generate-audio / verify-pr).",
            style="yellow",
        )
        if proposed.example.de != current.example.de
        else Text(
            "Audio impact: German text unchanged -> existing MP3 clips remain valid.",
            style="green",
        )
    )

    body_parts: list[Any] = [_card_panel(proposed, border_style="bold yellow")]
    if origins:
        summary = ", ".join(f"{k}=#{v}" for k, v in origins.items())
        body_parts.append(
            Text(f"Field sources (0=Current, 1-3=Candidates): {summary}", style="dim")
        )
    body_parts.append(
        Text(
            f"Diff against {meta.shard_label} ({meta.canonical_key}):",
            style="bold white",
        )
    )
    body_parts.extend(diff_lines)
    body_parts.append(audio_note)
    body_parts.append(
        Text(_memory_hooks_preserved_note(meta.canonical_key), style="dim")
    )

    console.print(
        Panel(
            Group(*body_parts),
            title="[bold yellow]Preview & Approve Before Writing[/bold yellow]",
            border_style="yellow",
            padding=(0, 1),
        )
    )


def generate_candidate_batch(
    card: Card,
    *,
    item: PlannedItem,
    etym_context: str,
    runner: LLMRunner,
    wiki: WiktionaryIndex | None,
    batch_num: int,
    prior_examples: list[str],
    count: int = 3,
) -> list[RegenCandidate]:
    """Generate `count` fresh candidates with bumped temperature and steering away from prior examples."""
    base_temp = min(0.95, 0.35 + 0.15 * max(0, batch_num - 1))
    candidates: list[RegenCandidate] = []
    batch_seen: list[str] = list(prior_examples)

    for idx in range(1, count + 1):
        guidance_lines = [
            f"Generate fresh candidate #{idx} (batch {batch_num}) with a distinct, natural everyday German example sentence."
        ]
        if batch_seen:
            avoid_list = "; ".join(f'"{ex}"' for ex in batch_seen[-6:])
            guidance_lines.append(
                f"Avoid repeating or closely paraphrasing these prior examples: {avoid_list}"
            )
        res = generate_item_content(
            item,
            runner,
            wiki,
            temperature=min(0.95, base_temp + 0.05 * (idx - 1)),
            extra_user_instruction="\n".join(guidance_lines),
        )
        story_block = (
            CardStory(text=res.story, wiktionary_quote=res.story_source)
            if (res.quote_verified and res.story.strip() and res.story_source.strip())
            else None
        )
        example = CardExample(de=res.example_de, en=res.example_en)
        if example.de:
            batch_seen.append(strip_markdown_bold(example.de))
        badges = compute_qa_badges(
            item,
            definition=res.definition,
            example=example,
            story=story_block,
            mnemonic=None,
            disambig_hint=card.disambig_hint,
            etym_context=etym_context,
            wiki=wiki,
        )
        batch_tag = f" (Batch {batch_num})" if batch_num > 1 else ""
        candidates.append(
            RegenCandidate(
                label=f"{idx}: CANDIDATE [{idx}]{batch_tag}",
                definition=res.definition,
                example=example,
                story=story_block,
                mnemonic=card.mnemonic,
                disambig_hint=card.disambig_hint,
                qa_badges=badges,
            )
        )
    return candidates


def _default_prompt(prompt_text: str, choices: Sequence[str], default: str) -> str:
    return str(
        click.prompt(
            prompt_text,
            type=click.Choice(list(choices), case_sensitive=False),
            default=default,
        )
    ).lower()


def run_regenerate_session(
    card: Card,
    *,
    cards_dir: Path,
    console: Console,
    runner: LLMRunner,
    order: DeckOrder | None = None,
    wiki: WiktionaryIndex | None = None,
    layout: str = "auto",
    model: str = "gemma-4-31b-it",
    prompt_fn: PromptFn | None = None,
) -> Card | None:
    """Run the interactive Rich regenerate loop and write to Card Source YAML only upon explicit approval."""
    ask = prompt_fn or _default_prompt

    position: int | None = None
    freq_rank: int | None = None
    if order is not None:
        pos_map = order.position_map()
        entry_map = order.entry_map()
        position = pos_map.get(card.canonical_key)
        entry = entry_map.get(card.canonical_key)
        if entry is not None:
            freq_rank = entry.freq_rank

    item = card_to_planned_item(
        card,
        position=position if position is not None else 1000,
        freq_rank=freq_rank,
        wiki=wiki,
    )
    _, cefr_cap = cefr_band_for_rank(item.freq_rank, item.position)
    etym_context = resolve_etymology_context(item, wiki)
    letter = shard_letter_for_key(card.canonical_key)
    shard_file = shard_path(cards_dir, letter)
    shard_label = f"{cards_dir.name}/{shard_file.name}"
    meta = CardMeta(
        canonical_key=card.canonical_key,
        display_word=card.display_word,
        shard_label=shard_label,
        position=position,
        cefr_cap=cefr_cap,
        model=model,
    )

    current = card_to_candidate(
        card,
        label=f"0: CURRENT ({shard_label})",
        item=item,
        etym_context=etym_context,
        wiki=wiki,
    )

    batch_num = 1
    prior_examples: list[str] = [strip_markdown_bold(card.example.de)]
    candidates = generate_candidate_batch(
        card,
        item=item,
        etym_context=etym_context,
        runner=runner,
        wiki=wiki,
        batch_num=batch_num,
        prior_examples=prior_examples,
    )
    for c in candidates:
        if c.example.de:
            prior_examples.append(strip_markdown_bold(c.example.de))

    while True:
        sources = [current, *candidates]
        render_candidate_screen(
            console,
            meta,
            current,
            candidates,
            batch_num=batch_num,
            layout=layout,
        )
        choice = ask("Action", ["1", "2", "3", "c", "m", "k", "q"], "k")

        if choice == "m":
            batch_num += 1
            console.print(
                "[yellow]Generating 3 fresh candidates (temperature +0.15, steering away from prior batch)...[/yellow]\n"
            )
            candidates = generate_candidate_batch(
                card,
                item=item,
                etym_context=etym_context,
                runner=runner,
                wiki=wiki,
                batch_num=batch_num,
                prior_examples=prior_examples,
            )
            for c in candidates:
                if c.example.de:
                    prior_examples.append(strip_markdown_bold(c.example.de))
            continue

        if choice == "k":
            console.print("[cyan]Kept current card unchanged.[/cyan]")
            return None

        if choice == "q":
            console.print("[dim]Exited without saving.[/dim]")
            return None

        origins: dict[str, int] | None = None
        if choice in {"1", "2", "3"}:
            picked = candidates[int(choice) - 1]
            proposed = RegenCandidate(
                label=f"FINAL PREVIEW — Candidate [{choice}] (Pending Approval)",
                definition=picked.definition,
                example=picked.example,
                story=picked.story,
                mnemonic=card.mnemonic,
                disambig_hint=picked.disambig_hint,
                qa_badges=picked.qa_badges,
            )
        else:
            console.print(
                "[bold magenta]Cherry-pick coupled field groups (0=Current, 1=Cand 1, 2=Cand 2, 3=Cand 3):[/bold magenta]"
            )
            console.print(
                f"[dim]{_memory_hooks_preserved_note(meta.canonical_key)}[/dim]"
            )
            def_src = int(ask("  definition", ["0", "1", "2", "3"], "0"))
            ex_src = int(ask("  example (de + en together)", ["0", "1", "2", "3"], "1"))
            st_src = int(
                ask(
                    "  story (text + wiktionary_quote together)",
                    ["0", "1", "2", "3"],
                    "1",
                )
            )
            hi_src = int(ask("  disambig_hint", ["0", "1", "2", "3"], "0"))
            draft_badges = compute_qa_badges(
                item,
                definition=sources[def_src].definition,
                example=sources[ex_src].example,
                story=sources[st_src].story,
                mnemonic=card.mnemonic,
                disambig_hint=sources[hi_src].disambig_hint,
                etym_context=etym_context,
                wiki=wiki,
            )
            proposed, origins = compose_cherry_pick(
                sources,
                def_src=def_src,
                example_src=ex_src,
                story_src=st_src,
                hint_src=hi_src,
                qa_badges=draft_badges,
            )

        render_approval_preview(console, meta, current, proposed, origins=origins)
        approve = ask("Approve and write to YAML?", ["y", "n"], "n")
        if approve == "y":
            updated = apply_candidate_to_card(card, proposed)
            errs = validate_card(updated)
            if errs:
                console.print(
                    f"[red]Refusing to write invalid card ({len(errs)} error(s)): {'; '.join(errs[:3])}[/red]"
                )
                continue
            written = upsert_card(updated, cards_dir, allow_overwrite=True)
            console.print(
                f"[bold green]Approved and wrote {updated.canonical_key} to {written}[/bold green]"
            )
            return updated

        console.print(
            "[yellow]Returned to candidate view — nothing written.[/yellow]\n"
        )
