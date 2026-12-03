#!/usr/bin/env python3
"""Generate docs/compound_wall.svg and docs/cards/*.png directly from deck/ and the verified .apkg.

Usage:
    # Regenerate docs/compound_wall.svg from deck/order.yaml + deck/cards/*.yaml:
    uv run python scripts/generate_docs_visuals.py --svg-only

    # Regenerate both docs/compound_wall.svg and all 5 docs/cards/*.png from a built .apkg:
    uv run python scripts/generate_docs_visuals.py --apkg data/german-5000-roots-first.apkg
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sqlite3
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import chevron
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
CHROME_BIN = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")

PLAY_BUTTON_SVG = (
    '<span class="play-btn" aria-label="Audio">'
    '<svg viewBox="0 0 36 36" width="32" height="32">'
    '<circle cx="18" cy="18" r="16" fill="#f5f5f4"/>'
    '<polygon points="14.5,11.5 25,18 14.5,24.5" fill="#121212"/>'
    "</svg></span>"
)
PLAY_INLINE_SVG = (
    '<span class="play-btn-sm" aria-label="Sentence audio">'
    '<svg viewBox="0 0 28 28" width="22" height="22">'
    '<circle cx="14" cy="14" r="12.5" fill="#2a2a28" stroke="#444440" stroke-width="1"/>'
    '<polygon points="11.5,9 19.5,14 11.5,19" fill="#f5f5f4"/>'
    "</svg></span>"
)


@dataclass(frozen=True)
class ShowcaseCard:
    key: str
    caption: str


@dataclass(frozen=True)
class ShowcaseSpec:
    filename: str
    cards: tuple[ShowcaseCard, ...]
    show_arrows: bool
    width: int


SHOWCASE_SPECS: tuple[ShowcaseSpec, ...] = (
    ShowcaseSpec(
        filename="moved_regieren_regierung.png",
        cards=(
            ShowcaseCard("regieren|verb|insep", "Moved up from #3,689 → #0203"),
            ShowcaseCard(
                "Regierung|noun|f", "Arrives 95 cards (~4–5 days) later → #0298"
            ),
        ),
        show_arrows=True,
        width=1020,
    ),
    ShowcaseSpec(
        filename="moved_arbeiter_mitarbeiter.png",
        cards=(
            ShowcaseCard("Arbeiter|noun|m", "Moved up from #1,911 → #0301"),
            ShowcaseCard(
                "Mitarbeiter|noun|m", "Arrives 96 cards (~4–5 days) later → #0397"
            ),
        ),
        show_arrows=True,
        width=1020,
    ),
    ShowcaseSpec(
        filename="added_taeuschen_enttaeuschen.png",
        cards=(
            ShowcaseCard("täuschen|verb|insep", "Added modern root → #1604"),
            ShowcaseCard("enttäuschen|verb|insep", "+93 cards later (added) → #1697"),
            ShowcaseCard("enttäuscht|adj|", "+88 cards later → #1785"),
        ),
        show_arrows=True,
        width=1420,
    ),
    ShowcaseSpec(
        filename="added_lehren_lehrer.png",
        cards=(
            ShowcaseCard("lehren|verb|insep", "Added modern root → #0726"),
            ShowcaseCard("Lehrer|noun|m", "Arrives 90 cards (~4–5 days) later → #0816"),
        ),
        show_arrows=True,
        width=1020,
    ),
    ShowcaseSpec(
        filename="story_only_archaic.png",
        cards=(
            ShowcaseCard("Mädchen|noun|n", "No standalone card for archaic Magd"),
            ShowcaseCard(
                "Gesellschaft|noun|f", "No standalone card for historical Geselle"
            ),
        ),
        show_arrows=False,
        width=1020,
    ),
)


def _load_deck_yaml(
    repo_root: Path,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    order_doc = yaml.safe_load(
        (repo_root / "deck" / "order.yaml").read_text(encoding="utf-8")
    )
    cards: dict[str, dict[str, Any]] = {}
    for p in sorted((repo_root / "deck" / "cards").glob("*.yaml")):
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        cards.update(data.get("cards", data))
    return order_doc, cards


def generate_compound_wall_svg(repo_root: Path, out_path: Path) -> None:
    """Deterministically generate docs/compound_wall.svg from deck/order.yaml and deck/cards/*.yaml."""
    order_doc, cards = _load_deck_yaml(repo_root)
    order_items = order_doc["order"]
    item_by_key = {it["key"]: it for it in order_items}

    before_blocks = [{"green": 0, "amber": 0, "red": 0} for _ in range(10)]
    after_blocks = [{"green": 0, "amber": 0, "red": 0} for _ in range(11)]

    raw_inverted = 0
    red_shadowed_amber = 0
    pulled_forward = sum(1 for it in order_items if it["origin"] == "pulled_forward")
    added_roots = sum(1 for it in order_items if it["origin"] == "added_root")
    added_roots_with_parts = 0

    for idx, it in enumerate(order_items, start=1):
        key = it["key"]
        card = cards[key]
        parts = card.get("parts") or []
        if not parts:
            continue
        has_excluded = any(p.get("role") == "excluded" for p in parts)
        if it["origin"] == "added_root":
            added_roots_with_parts += 1

        # Panel 2 ("After"): 0 inversions across all 5,141 cards
        cls_after = "amber" if has_excluded else "green"
        after_blocks[(idx - 1) // 500][cls_after] += 1

        # Panel 1 ("Before"): 5,000 Core Entries in raw frequency order
        if it["origin"] != "added_root":
            fr = int(it["freq_rank"])
            is_inv = False
            for p in parts:
                if p.get("role") == "promotable" and p.get("ref") in item_by_key:
                    ref_it = item_by_key[p["ref"]]
                    if (
                        ref_it["origin"] == "added_root"
                        or int(ref_it["freq_rank"]) > fr
                    ):
                        is_inv = True
                        break
            if is_inv:
                raw_inverted += 1
                cls_before = "red"
                if has_excluded:
                    red_shadowed_amber += 1
            elif has_excluded:
                cls_before = "amber"
            else:
                cls_before = "green"
            before_blocks[(fr - 1) // 500][cls_before] += 1

    total_after_amber = sum(b["amber"] for b in after_blocks)

    # Geometry: generous Y ceiling (280) so Panel 2 callout clears all bars by >= 20 px
    svg_w = 1020
    svg_h = 462
    y_bottom = 342.0
    y_top = 96.0
    plot_h = y_bottom - y_top  # 246 px
    y_max = 280.0
    scale = plot_h / y_max

    p1_x0, p1_x1 = 62.0, 462.0
    p1_step = 40.0
    p1_bar_w = 27.2
    p1_labels = ["0.5k", "1k", "1.5k", "2k", "2.5k", "3k", "3.5k", "4k", "4.5k", "5k"]

    p2_x0, p2_x1 = 532.0, 972.0
    p2_step = 40.0
    p2_bar_w = 27.2
    p2_labels = [
        "0.5k",
        "1k",
        "1.5k",
        "2k",
        "2.5k",
        "3k",
        "3.5k",
        "4k",
        "4.5k",
        "5k",
        "5k+",
    ]

    lines: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {svg_w} {svg_h}" width="{svg_w}" height="{svg_h}">',
        "  <style>",
        "    .bg { fill: #f7f6f2; }",
        '    .title { font-family: "Helvetica Neue", -apple-system, BlinkMacSystemFont, sans-serif; font-size: 17px; font-weight: 800; fill: #141413; letter-spacing: -0.02em; }',
        '    .sub { font-family: "Helvetica Neue", -apple-system, BlinkMacSystemFont, sans-serif; font-size: 11.5px; fill: #6b6a66; }',
        '    .ptitle { font-family: "Helvetica Neue", -apple-system, BlinkMacSystemFont, sans-serif; font-size: 13.5px; font-weight: 700; fill: #141413; }',
        '    .psub { font-family: "Helvetica Neue", -apple-system, BlinkMacSystemFont, sans-serif; font-size: 11px; fill: #6b6a66; }',
        "    .tick { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 10px; fill: #6b6a66; }",
        "    .bar-num { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 9.5px; font-weight: 700; }",
        '    .annot { font-family: "Helvetica Neue", -apple-system, BlinkMacSystemFont, sans-serif; font-size: 10.5px; font-weight: 700; }',
        '    .legend { font-family: "Helvetica Neue", -apple-system, BlinkMacSystemFont, sans-serif; font-size: 11px; fill: #292927; }',
        '    .foot { font-family: "Helvetica Neue", -apple-system, BlinkMacSystemFont, sans-serif; font-size: 10.2px; fill: #575652; }',
        "  </style>",
        "",
        f'  <rect class="bg" x="0" y="0" width="{svg_w}" height="{svg_h}" rx="8"/>',
        f'  <rect x="0.5" y="0.5" width="{svg_w - 1}" height="{svg_h - 1}" rx="8" fill="none" stroke="#dedcd6"/>',
        "",
        '  <text x="28" y="31" class="title">Compounds &amp; Derivations in German: Frequency Order vs. Prerequisite Order</text>',
        '  <text x="28" y="48" class="sub">Each bar = compound &amp; derived content words per 500-card block (identical Y-axis &amp; color scale on both panels)</text>',
        f'  <line x1="28" y1="58" x2="{svg_w - 28}" y2="58" stroke="#141413" stroke-width="1.5"/>',
        "",
        f'  <text x="{int(p1_x0)}" y="79" class="ptitle">Before: Pure Frequency Order</text>',
        f'  <text x="{int(p1_x1)}" y="79" text-anchor="end" class="annot" fill="#b91c1c">{raw_inverted} arrive before a useful root</text>',
    ]

    # Grid lines for Panel 1
    for tick in (0, 70, 140, 210, 280):
        gy = y_bottom - tick * scale
        lines.append(
            f'  <line x1="{int(p1_x0)}" y1="{gy:.1f}" x2="{int(p1_x1)}" y2="{gy:.1f}" stroke="#e2dfd7" stroke-width="1"/>'
        )
        lines.append(
            f'  <text x="{int(p1_x0) - 8}" y="{gy + 3.5:.1f}" text-anchor="end" class="tick">{tick}</text>'
        )

    # Highlight box for blocks 2-3 (#501-#1,500)
    wall_x = p1_x0 + p1_step - 2.0
    wall_w = 2 * p1_step + 4.0
    lines.append(
        f'  <rect x="{wall_x:.1f}" y="{y_top:.0f}" width="{wall_w:.1f}" height="{plot_h:.0f}" fill="#d92b1e" opacity="0.06" rx="3"/>'
    )
    lines.append(
        f'  <text x="{wall_x + wall_w / 2:.1f}" y="{y_top + 15:.0f}" text-anchor="middle" class="annot" fill="#b91c1c">THE WALL (#501–#1,500)</text>'
    )

    # Panel 1 bars
    for i, b in enumerate(before_blocks):
        cx = p1_x0 + (i + 0.5) * p1_step
        bx = cx - p1_bar_w / 2
        cur_y = y_bottom
        for col_key, fill, op, rx in (
            ("green", "#059669", "0.72", ""),
            ("amber", "#d97706", "0.82", ""),
            ("red", "#d92b1e", "1.0", ' rx="1"'),
        ):
            cnt = b[col_key]
            if cnt <= 0:
                continue
            h = cnt * scale
            cur_y -= h
            op_attr = f' opacity="{op}"' if op != "1.0" else ""
            lines.append(
                f'  <rect x="{bx:.1f}" y="{cur_y:.1f}" width="{p1_bar_w:.1f}" height="{h:.1f}" fill="{fill}"{op_attr}{rx} data-count="{cnt}"/>'
            )
        if b["red"] > 0:
            lines.append(
                f'  <text x="{cx:.1f}" y="{cur_y - 4.0:.1f}" text-anchor="middle" class="bar-num" fill="#b91c1c">{b["red"]}</text>'
            )
        lines.append(
            f'  <text x="{cx:.1f}" y="{y_bottom + 16:.0f}" text-anchor="middle" class="tick">{p1_labels[i]}</text>'
        )

    lines.extend(
        [
            f'  <line x1="{int(p1_x0)}" y1="{y_bottom:.0f}" x2="{int(p1_x1)}" y2="{y_bottom:.0f}" stroke="#141413" stroke-width="1.3"/>',
            f'  <text x="{(p1_x0 + p1_x1) / 2:.1f}" y="{y_bottom + 34:.0f}" text-anchor="middle" class="psub">Card position (5,000 core words in 500-card blocks)</text>',
            f'  <text x="19" y="{(y_top + y_bottom) / 2:.1f}" text-anchor="middle" transform="rotate(-90 19 {(y_top + y_bottom) / 2:.1f})" class="psub">Compound &amp; derived cards</text>',
            "",
            f'  <text x="{int(p2_x0)}" y="79" class="ptitle">After: Spaced Prerequisite Order (This Deck)</text>',
            f'  <text x="{int(p2_x1)}" y="79" text-anchor="end" class="annot" fill="#059669">0 useful-root inversions</text>',
        ]
    )

    # Grid lines for Panel 2
    for tick in (0, 70, 140, 210, 280):
        gy = y_bottom - tick * scale
        lines.append(
            f'  <line x1="{int(p2_x0)}" y1="{gy:.1f}" x2="{int(p2_x1)}" y2="{gy:.1f}" stroke="#e2dfd7" stroke-width="1"/>'
        )
        lines.append(
            f'  <text x="{int(p2_x0) - 8}" y="{gy + 3.5:.1f}" text-anchor="end" class="tick">{tick}</text>'
        )

    # Subtle divider before partial tail block #5,001..#5,141
    tail_div_x = p2_x0 + 10 * p2_step
    lines.append(
        f'  <line x1="{tail_div_x:.1f}" y1="{y_top:.0f}" x2="{tail_div_x:.1f}" y2="{y_bottom:.0f}" stroke="#cfccc4" stroke-width="1" stroke-dasharray="3 3"/>'
    )

    # Panel 2 bars (all 11 blocks including #5,001..#5,141)
    for i, b in enumerate(after_blocks):
        cx = p2_x0 + (i + 0.5) * p2_step
        bx = cx - p2_bar_w / 2
        cur_y = y_bottom
        for col_key, fill, op, rx in (
            ("green", "#059669", "0.72", ""),
            ("amber", "#d97706", "0.82", ' rx="1"'),
        ):
            cnt = b[col_key]
            if cnt <= 0:
                continue
            h = cnt * scale
            cur_y -= h
            lines.append(
                f'  <rect x="{bx:.1f}" y="{cur_y:.1f}" width="{p2_bar_w:.1f}" height="{h:.1f}" fill="{fill}" opacity="{op}"{rx} data-count="{cnt}"/>'
            )
        lines.append(
            f'  <text x="{cx:.1f}" y="{y_bottom + 16:.0f}" text-anchor="middle" class="tick">{p2_labels[i]}</text>'
        )

    lines.extend(
        [
            f'  <line x1="{int(p2_x0)}" y1="{y_bottom:.0f}" x2="{int(p2_x1)}" y2="{y_bottom:.0f}" stroke="#141413" stroke-width="1.3"/>',
            f'  <text x="{(p2_x0 + p2_x1) / 2:.1f}" y="{y_bottom + 34:.0f}" text-anchor="middle" class="psub">Card position (all {len(order_items):,} cards; 5k+ = #5,001–#{len(order_items):,})</text>',
            "",
            '  <rect x="540" y="99" width="232" height="50" rx="4" fill="#ffffff" stroke="#dedcd6"/>',
            '  <text x="549" y="115" class="annot" fill="#141413">Strict ≥ 80-card (4–5 day) lead time:</text>',
            f'  <text x="549" y="130" class="psub">{pulled_forward} roots moved up · {added_roots} added</text>',
            '  <text x="549" y="143" class="psub">First 100 cards 100% unchanged</text>',
            "",
            '  <rect x="62" y="392" width="12" height="12" fill="#059669" opacity="0.72" rx="2"/>',
            '  <text x="80" y="402" class="legend">All roots already learned</text>',
            "",
            '  <rect x="262" y="392" width="12" height="12" fill="#d97706" opacity="0.82" rx="2"/>',
            f'  <text x="280" y="402" class="legend">Rare/archaic root — story only ({total_after_amber} cards in deck)</text>',
            "",
            '  <rect x="624" y="392" width="12" height="12" fill="#d92b1e" rx="2"/>',
            f'  <text x="642" y="402" class="legend">Useful root comes later — memorized blind ({raw_inverted} → 0)</text>',
            "",
            f'  <line x1="28" y1="416" x2="{svg_w - 28}" y2="416" stroke="#dedcd6" stroke-width="1"/>',
            '  <text x="28" y="433" class="foot">Not plotted: 233 fused function words (e.g. allerdings, überhaupt, trotzdem) and 3 fused content words (zufrieden, dementsprechend, Dankeschön) stay intact.</text>',
            f'  <text x="28" y="449" class="foot">Panel 1 shows the 5,000 core words ({red_shadowed_amber} red bars also include a story-only root). Panel 2 plots all {len(order_items):,} cards (including {added_roots_with_parts} decomposed added roots).</text>',
            "</svg>",
        ]
    )

    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _extract_apkg_model_and_notes(
    apkg_path: Path,
) -> tuple[str, str, str, list[str], dict[str, dict[str, str]]]:
    with zipfile.ZipFile(apkg_path) as zf, tempfile.TemporaryDirectory() as td:
        zf.extract("collection.anki2", td)
        con = sqlite3.connect(f"file:{Path(td) / 'collection.anki2'}?mode=ro", uri=True)
        models_json = con.execute("SELECT models FROM col").fetchone()[0]
        models = json.loads(models_json)
        model = next(iter(models.values()))
        css = model["css"]
        recog_tmpl = next(t for t in model["tmpls"] if t["ord"] == 0)
        qfmt = recog_tmpl["qfmt"]
        afmt = recog_tmpl["afmt"]
        field_names = [f["name"] for f in model["flds"]]

        notes: dict[str, dict[str, str]] = {}
        for (flds_raw,) in con.execute("SELECT flds FROM notes"):
            vals = flds_raw.split("\x1f")
            row = dict(zip(field_names, vals, strict=True))
            notes[row["CanonicalKey"]] = row
        con.close()
    return css, qfmt, afmt, field_names, notes


def _render_card_html(
    qfmt: str,
    afmt: str,
    fields: dict[str, str],
) -> str:
    # Prepare display fields: replace [sound:...] with crisp play button SVGs
    ctx = dict(fields)
    if ctx.get("WordAudio"):
        ctx["WordAudio"] = PLAY_BUTTON_SVG
    if ctx.get("SentenceAudio"):
        ctx["SentenceAudio"] = PLAY_INLINE_SVG

    front = chevron.render(qfmt, ctx)
    # Mustache triple-brace unescaped HTML is needed for PartsHTML/ExampleDE/Conjugation/Audio;
    # Anki treats {{Field}} as raw HTML, whereas chevron HTML-escapes double-braces.
    qfmt_raw = re.sub(r"\{\{([^{}#/!^>]+?)\}\}", r"{{{\1}}}", qfmt)
    afmt_raw = re.sub(r"\{\{([^{}#/!^>]+?)\}\}", r"{{{\1}}}", afmt)
    front = chevron.render(qfmt_raw, ctx)
    ctx_back = dict(ctx)
    ctx_back["FrontSide"] = front
    return chevron.render(afmt_raw, ctx_back)


def _screenshot_html_to_png(
    html_path: Path, png_path: Path, width: int, height: int
) -> None:
    if not CHROME_BIN.exists():
        raise RuntimeError(f"Google Chrome binary not found at {CHROME_BIN}")
    cmd = [
        str(CHROME_BIN),
        "--headless=new",
        "--disable-gpu",
        "--hide-scrollbars",
        "--force-device-scale-factor=2",
        f"--window-size={width},{height}",
        f"--screenshot={png_path}",
        html_path.as_uri(),
    ]
    subprocess.run(
        cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )


def _measure_html_height(html_path: Path, width: int) -> int:
    """Measure exact rendered scrollHeight via headless Chrome --dump-dom or generous capture + crop."""
    # Render a generous tall canvas and trim uniform outer margin cleanly, or use exact bounding height via JS
    cmd = [
        str(CHROME_BIN),
        "--headless=new",
        "--disable-gpu",
        "--virtual-time-budget=2000",
        f"--window-size={width},2400",
        "--dump-dom",
        html_path.as_uri(),
    ]
    proc = subprocess.run(cmd, check=True, capture_output=True, text=True)
    m = re.search(r'data-measured-height="(\d+)"', proc.stdout)
    if m:
        return int(m.group(1))
    return 760


def generate_card_screenshots(apkg_path: Path, out_dir: Path) -> None:
    """Render all 5 docs/cards/*.png screenshots straight from the verified .apkg."""
    css, qfmt, afmt, _, notes = _extract_apkg_model_and_notes(apkg_path)
    out_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as td_s:
        td = Path(td_s)
        for spec in SHOWCASE_SPECS:
            cols_html: list[str] = []
            for idx, sc in enumerate(spec.cards):
                row = notes.get(sc.key)
                if row is None:
                    raise KeyError(f"Showcase key {sc.key!r} not found in {apkg_path}")
                card_inner = _render_card_html(qfmt, afmt, row)
                cols_html.append(
                    '<div class="showcase-col">'
                    f'<div class="showcase-caption mono">{html.escape(sc.caption)}</div>'
                    f'<div class="card nightMode showcase-card">{card_inner}</div>'
                    "</div>"
                )
                if spec.show_arrows and idx < len(spec.cards) - 1:
                    cols_html.append('<div class="showcase-arrow">→</div>')

            doc_html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<style>
{css}
* {{ box-sizing: border-box; }}
html, body {{
  margin: 0;
  padding: 0;
  background: #0b0b0a;
  color: #f5f5f4;
  font-family: "Helvetica Neue", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  -webkit-font-smoothing: antialiased;
}}
.stage {{
  display: flex;
  align-items: stretch;
  justify-content: center;
  gap: 18px;
  padding: 26px 26px 30px;
  width: {spec.width}px;
}}
.showcase-col {{
  flex: 1 1 0;
  min-width: 0;
  display: flex;
  flex-direction: column;
}}
.showcase-caption {{
  font-size: 13px;
  color: #b5b4ae;
  margin-bottom: 10px;
  letter-spacing: 0.01em;
}}
.showcase-card {{
  flex: 1 1 auto;
  max-width: none;
  width: 100%;
  margin: 0;
  padding: 20px 20px 22px;
  background-color: #121212;
  border: 1px solid #2b2b28;
  border-radius: 10px;
}}
.showcase-arrow {{
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 24px;
  font-weight: 800;
  color: #ff4f38;
  padding-top: 24px;
  flex: 0 0 auto;
}}
.play-btn, .play-btn-sm {{
  display: inline-flex;
  align-items: center;
  vertical-align: middle;
}}
</style>
</head>
<body class="nightMode">
<div class="stage" id="stage">
{"".join(cols_html)}
</div>
<script>
const h = Math.ceil(document.getElementById('stage').getBoundingClientRect().height);
document.documentElement.setAttribute('data-measured-height', String(h));
</script>
</body>
</html>
"""
            html_file = td / f"{spec.filename}.html"
            html_file.write_text(doc_html, encoding="utf-8")
            height = _measure_html_height(html_file, spec.width)
            png_out = out_dir / spec.filename
            _screenshot_html_to_png(html_file, png_out, spec.width, height)
            print(
                f"Rendered {png_out.relative_to(REPO_ROOT)} ({spec.width}x{height} @2x)"
            )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Regenerate docs/compound_wall.svg and docs/cards/*.png from deck/ and .apkg."
    )
    parser.add_argument(
        "--svg-only",
        action="store_true",
        help="Only regenerate docs/compound_wall.svg from deck/ YAML.",
    )
    parser.add_argument(
        "--apkg",
        type=Path,
        default=REPO_ROOT / "data" / "german-5000-roots-first.apkg",
        help="Path to the verified v1.0 .apkg archive for card screenshots.",
    )
    args = parser.parse_args(argv)

    svg_out = REPO_ROOT / "docs" / "compound_wall.svg"
    generate_compound_wall_svg(REPO_ROOT, svg_out)
    print(f"Generated {svg_out.relative_to(REPO_ROOT)}")

    if not args.svg_only:
        generate_card_screenshots(args.apkg, REPO_ROOT / "docs" / "cards")
    return 0


if __name__ == "__main__":
    sys.exit(main())
