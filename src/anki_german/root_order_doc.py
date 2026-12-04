"""Deterministic learner-facing Root Order reference Markdown generator (`docs/ROOT_ORDER.md`)."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from statistics import median

from anki_german.store import Card, DeckOrder, InspectRow, build_inspect_rows

DEFAULT_ROOT_ORDER_DOC_PATH = Path("docs/ROOT_ORDER.md")

_EXCLUDED_REASON_LABELS: dict[str, str] = {
    "low_freq": "Low frequency",
    "opaque": "Meaning drifted / opaque",
    "archaic": "Archaic or bound",
    "bound": "Archaic or bound",
}
_REASON_DISPLAY_ORDER: tuple[str, ...] = (
    "Low frequency",
    "Meaning drifted / opaque",
    "Archaic or bound",
)
_PAREN_CHUNK_RE = re.compile(r"\s*\([^()]*\)")


@dataclass(frozen=True)
class _ExcludedAppearance:
    position: int
    key: str
    display: str


@dataclass(frozen=True)
class _ExcludedRootRow:
    text: str
    gloss: str
    deck_positions: tuple[int, ...]
    reasons: tuple[str, ...]
    appearances: tuple[_ExcludedAppearance, ...]


def _shorten_excluded_gloss(raw_gloss: str, root_text: str) -> str:
    """Return a concise plain-English gloss suitable for a compact reference table cell."""
    text = " ".join(raw_gloss.split()).strip()
    if not text:
        return ""
    if text.casefold() == f"historical root ({root_text})".casefold():
        return "historical root"
    if len(text) > 48:
        stripped = text
        while True:
            nxt = _PAREN_CHUNK_RE.sub("", stripped)
            if nxt == stripped:
                break
            stripped = nxt
        stripped = re.sub(r"\s+([,;:!?])", r"\1", stripped)
        stripped = " ".join(stripped.split()).strip(" ;,")
        if stripped:
            text = stripped
    if len(text) > 52 and ";" in text:
        first_clause = text.split(";", 1)[0].strip(" ;,")
        if first_clause:
            text = first_clause
    if len(text) > 60 and "," in text:
        first_part = text.split(",", 1)[0].strip(" ;,")
        if first_part:
            text = first_part
    return text.strip(" ;,")


def _collect_excluded_roots(
    all_rows: list[InspectRow],
    cards: Mapping[str, Card],
) -> tuple[list[_ExcludedRootRow], int]:
    """Group excluded parts by exact case-sensitive root text in first-appearance queue order."""
    positions_by_lemma: dict[str, list[int]] = defaultdict(list)
    for row in all_rows:
        card = cards.get(row.key)
        if card is not None:
            positions_by_lemma[card.lemma].append(row.position)

    grouped_appearances: dict[str, list[_ExcludedAppearance]] = defaultdict(list)
    grouped_reasons: dict[str, set[str]] = defaultdict(set)
    grouped_gloss: dict[str, str] = {}
    cards_with_excluded: set[str] = set()

    for row in all_rows:
        card = cards.get(row.key)
        if card is None:
            continue
        seen_on_card: set[str] = set()
        for part in card.parts:
            if part.role != "excluded":
                continue
            cards_with_excluded.add(row.key)
            root_text = part.text
            if root_text not in grouped_gloss and part.gloss:
                grouped_gloss[root_text] = _shorten_excluded_gloss(
                    part.gloss, root_text
                )
            reason_label = _EXCLUDED_REASON_LABELS.get(
                part.reason or "", part.reason or "Excluded"
            )
            grouped_reasons[root_text].add(reason_label)
            if root_text not in seen_on_card:
                seen_on_card.add(root_text)
                grouped_appearances[root_text].append(
                    _ExcludedAppearance(
                        position=row.position,
                        key=row.key,
                        display=row.display,
                    )
                )

    excluded_rows: list[_ExcludedRootRow] = []
    for root_text, appearances in grouped_appearances.items():
        appearances_sorted = tuple(
            sorted(appearances, key=lambda app: (app.position, app.key))
        )
        reason_set = grouped_reasons[root_text]
        ordered_reasons = [r for r in _REASON_DISPLAY_ORDER if r in reason_set]
        ordered_reasons.extend(sorted(reason_set - set(_REASON_DISPLAY_ORDER)))
        excluded_rows.append(
            _ExcludedRootRow(
                text=root_text,
                gloss=grouped_gloss.get(root_text, ""),
                deck_positions=tuple(sorted(positions_by_lemma.get(root_text, ()))),
                reasons=tuple(ordered_reasons),
                appearances=appearances_sorted,
            )
        )

    excluded_rows.sort(
        key=lambda item: (item.appearances[0].position, item.text.casefold(), item.text)
    )
    return excluded_rows, len(cards_with_excluded)


def _escape_cell(text: str) -> str:
    """Sanitize inline text for safe inclusion inside a single GFM table cell."""
    collapsed = " ".join(text.split())
    return collapsed.replace("|", r"\|")


def _format_pos(pos: int) -> str:
    return f"`#{pos:04d}`"


def _format_rank(rank: int | None, *, prefix: str = "#") -> str:
    if rank is None:
        return "—"
    return f"`{prefix}{rank:,}`"


def _format_word_with_gloss(display: str, gloss: str) -> str:
    word_clean = _escape_cell(display)
    gloss_clean = _escape_cell(gloss)
    if gloss_clean:
        return f"**`{word_clean}`** *({gloss_clean})*"
    return f"**`{word_clean}`**"


def _format_word_at_pos(display: str, pos: int) -> str:
    return f"`{_escape_cell(display)}` (`#{pos:04d}`)"


def _format_dependents(row: InspectRow) -> str:
    if not row.dependents:
        return "—"
    return ", ".join(
        _format_word_at_pos(dep_disp, dep_pos)
        for _, dep_disp, dep_pos in row.dependents
    )


def _render_root_table_row(
    row: InspectRow,
    cards: Mapping[str, Card],
    *,
    rank_cell: str,
) -> str:
    card = cards.get(row.key)
    gloss = card.definition if card is not None else ""
    lead = _min_lead_time(row)
    lead_str = f"`+{lead}`" if lead is not None else "—"
    return (
        f"| {_format_pos(row.position)} "
        f"| {rank_cell} "
        f"| {lead_str} "
        f"| {_format_word_with_gloss(row.display, gloss)} "
        f"| {_format_dependents(row)} |"
    )


def _format_prereqs_with_lead(row: InspectRow) -> str:
    if not row.prereqs:
        return "—"
    return ", ".join(
        f"`{_escape_cell(p_disp)}` (`#{p_pos:04d}`, `+{row.position - p_pos}`)"
        for _, p_disp, p_pos in row.prereqs
    )


def _min_lead_time(row: InspectRow) -> int | None:
    if not row.dependents:
        return None
    return min(dep_pos - row.position for _, _, dep_pos in row.dependents)


def render_root_order_doc(
    manifest: DeckOrder,
    cards: Mapping[str, Card],
) -> str:
    """Render the complete learner-facing `docs/ROOT_ORDER.md` deterministically."""
    all_rows = build_inspect_rows(manifest, cards)
    policy = manifest.policy
    summary = manifest.compute_summary()

    moved_rows = [r for r in all_rows if r.origin == "pulled_forward"]
    added_rows = [r for r in all_rows if r.origin == "added_root"]
    early_threshold = policy.a1_floor + policy.min_lead_time
    delayed_early_rows = [
        r
        for r in all_rows
        if r.origin == "core"
        and r.freq_rank is not None
        and r.freq_rank <= early_threshold
        and r.position > early_threshold
        and any(p_pos > policy.a1_floor for _, _, p_pos in r.prereqs)
    ]
    excluded_rows, excluded_card_count = _collect_excluded_roots(all_rows, cards)

    root_leads = [
        lead
        for r in (*moved_rows, *added_rows)
        if (lead := _min_lead_time(r)) is not None
    ]
    median_lead_str = f"{median(root_leads):g}" if root_leads else "—"

    lines: list[str] = [
        "# Root Order Reference",
        "",
        (
            "This reference lists every root-ordering decision in **German 5000: Roots First** "
            f"(**{summary.total_count:,}** total notes: **{summary.core_count:,}** core words "
            f"+ **{summary.added_root_count:,}** added modern roots). "
            f"The first **{policy.a1_floor}** beginner cards stay 100% in their original order, "
            f"and every moved or added root appears at least **{policy.min_lead_time} cards** "
            f"(median **{median_lead_str} cards**) ahead of the first word built from it."
        ),
        "",
        f"- [1. Moved Existing Roots](#1-moved-existing-roots) — **{len(moved_rows):,}** core words moved earlier",
        f"- [2. Added Modern Roots](#2-added-modern-roots) — **{len(added_rows):,}** modern roots added as standalone cards",
        f"- [3. Delayed Early Compounds](#3-delayed-early-compounds) — **{len(delayed_early_rows):,}** early words shifted past `#{early_threshold:04d}`",
        f"- [4. Excluded Roots](#4-excluded-roots) — **{len(excluded_rows):,}** rare, archaic, or drifted roots across **{excluded_card_count:,}** cards",
        "",
        (
            "> **Core frequency rank vs. Corpus Lemma Rank:** "
            "Core frequency ranks (`1–5,000`) come from a blended spoken-and-written ranking "
            "that separates capitalized nouns from lowercase words and guarantees everyday beginner coverage. "
            "By contrast, **Corpus Lemma Rank** (shown for added modern roots) is an unfiltered "
            "written-corpus lemma rank (capped at `15,000`), so an added root can show a corpus lemma rank "
            "`<= 5,000` even though it fell outside the blended 5,000-word core list."
        ),
        "",
        "Back to [README](../README.md) · [Anki Setup & Study Guide](STUDY_GUIDE.md)",
        "",
        "---",
        "",
        "## 1. Moved Existing Roots",
        "",
        (
            f"**{len(moved_rows):,}** existing core words were moved earlier in the study queue "
            f"so each appears at least **{policy.min_lead_time} cards** ahead of the first word that uses it "
            "(sorted by current queue position)."
        ),
        "",
        "| Queue Pos | Original Rank | Lead Time | Root Word | Used By (Queue Pos) |",
        "| ---: | ---: | ---: | --- | --- |",
    ]

    for row in moved_rows:
        lines.append(
            _render_root_table_row(row, cards, rank_cell=_format_rank(row.freq_rank))
        )

    lines.extend(
        [
            "",
            "---",
            "",
            "## 2. Added Modern Roots",
            "",
            (
                f"**{len(added_rows):,}** modern German roots outside the 5,000-word core list "
                f"were added as standalone cards at least **{policy.min_lead_time} cards** "
                "ahead of the first word built from them (sorted by current queue position)."
            ),
            "",
            "| Queue Pos | Corpus Lemma Rank | Lead Time | Root Word | Used By (Queue Pos) |",
            "| ---: | ---: | ---: | --- | --- |",
        ]
    )

    for row in added_rows:
        lines.append(
            _render_root_table_row(
                row,
                cards,
                rank_cell=_format_rank(row.lemma_rank, prefix="~"),
            )
        )

    lines.extend(
        [
            "",
            "---",
            "",
            "## 3. Delayed Early Compounds",
            "",
            (
                f"**{len(delayed_early_rows):,}** high-frequency core words originally ranked inside "
                f"`#0001`–`#{early_threshold:04d}` were shifted past `#{early_threshold:04d}` "
                f"so the first **{policy.a1_floor}** beginner cards stay untouched while their "
                f"prerequisite roots still receive at least **{policy.min_lead_time} cards** of lead time "
                "(sorted by current queue position)."
            ),
            "",
            (
                "| Queue Pos | Original Rank | Delayed By | Word "
                "| Prerequisite Root (Queue Pos & Lead Time) |"
            ),
            "| ---: | ---: | ---: | --- | --- |",
        ]
    )

    for row in delayed_early_rows:
        card = cards.get(row.key)
        gloss = card.definition if card is not None else ""
        assert row.freq_rank is not None
        delay = row.position - row.freq_rank
        lines.append(
            f"| {_format_pos(row.position)} "
            f"| {_format_rank(row.freq_rank)} "
            f"| `+{delay}` "
            f"| {_format_word_with_gloss(row.display, gloss)} "
            f"| {_format_prereqs_with_lead(row)} |"
        )

    lines.extend(
        [
            "",
            "---",
            "",
            "## 4. Excluded Roots",
            "",
            (
                f"**{len(excluded_rows):,}** unique rare, archaic, bound, or semantically drifted roots "
                f"appear across **{excluded_card_count:,}** cards. Instead of cluttering the study queue "
                "with standalone cards or pulling drifted words early, their literal meaning and historical "
                "connection are explained directly on the back of each dependent card "
                "(sorted by first dependent card's queue position)."
            ),
            "",
            "| Excluded Root | Deck Status | Reason Excluded | Appears In (Queue Pos) |",
            "| --- | --- | --- | --- |",
        ]
    )

    for ex in excluded_rows:
        if ex.deck_positions:
            pos_list = ", ".join(f"#{p:04d}" for p in ex.deck_positions)
            deck_status = f"In deck ({pos_list})"
        else:
            deck_status = "Not added"
        reason_str = _escape_cell(", ".join(ex.reasons))
        appears_in = ", ".join(
            _format_word_at_pos(app.display, app.position) for app in ex.appearances
        )
        lines.append(
            f"| {_format_word_with_gloss(ex.text, ex.gloss)} "
            f"| {deck_status} "
            f"| {reason_str} "
            f"| {appears_in} |"
        )

    lines.extend(
        [
            "",
            (
                "> **Note on fused function words:** High-frequency adverbs, conjunctions, and "
                "prepositions built from historical compounds (such as `allerdings`, `überhaupt`, "
                "`trotzdem`, and `vielleicht`) are also kept intact as single entries rather than "
                "split into standalone historical roots."
            ),
        ]
    )

    return "\n".join(lines) + "\n"
