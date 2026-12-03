"""Export a clean-room German Anki .apkg with Swiss A2 templates, streaming ZIP packaging, and HTML previews."""

from __future__ import annotations

import hashlib
import html
import itertools
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time
from typing import Any
import zipfile

import genanki

from anki_german.audio import DEFAULT_AUDIO_DIR, DEFAULT_VOICE_PATH, audio_filename, prepare_tts_text
from anki_german.enrich import ContentResult
from anki_german.order import PlannedItem

DEFAULT_DECK_NAME = "German 5000: Roots First"


def _resolve_audio_attribution(voice_id: str) -> tuple[str, str, str]:
    """Return (summary_phrase, deck_description_sentence_html, footer_label) for a voice_id."""
    vid = (voice_id or "").strip()
    vid_lower = vid.lower()
    if vid_lower.startswith("qwen3"):
        pace_note = ", 0.80x learner pace" if "080x" in vid_lower else ""
        return (
            "bundled German audio",
            (
                "Bundled German audio synthesized with "
                '<a href="https://huggingface.co/Qwen"><code>Qwen3-TTS-12Hz-1.7B-Base</code></a> '
                '(<a href="https://www.apache.org/licenses/LICENSE-2.0">Apache 2.0</a> model; '
                "synthetic voice designed with <code>Qwen3-TTS-12Hz-1.7B-VoiceDesign</code>"
                f"{pace_note}) and distributed under CC BY-SA 4.0 as part of this deck."
            ),
            "Qwen3-TTS (Apache 2.0 model)",
        )
    if "thorsten_scratch" in vid_lower:
        return (
            "bundled CC0 German audio",
            (
                "Bundled German audio synthesized with "
                '<a href="https://huggingface.co/Thorsten-Voice/Piper-Scratch"><code>Thorsten-Voice/Piper-Scratch</code></a> '
                '(<code>de_DE-thorsten_scratch-medium</code>, <a href="https://creativecommons.org/publicdomain/zero/1.0/">CC0 1.0</a>).'
            ),
            "Thorsten-Voice CC0",
        )
    escaped = html.escape(vid or "local TTS")
    return (
        "bundled German audio",
        f"Bundled German audio synthesized with <code>{escaped}</code>.",
        escaped,
    )


def _build_deck_description(deck_name: str, voice_id: str) -> str:
    audio_summary, audio_desc_html, _ = _resolve_audio_attribution(voice_id)
    return f"""<div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; line-height: 1.55;">
<h3>{html.escape(deck_name)}</h3>
<p>5,000 core German words plus prerequisite roots ordered so compound and derived words appear <b>after</b> their building blocks, with Wiktionary-grounded etymology stories, memory hooks, CEFR-graded example sentences, conjugation/case tables, and {audio_summary}.</p>
<p><b>Subdecks:</b> Study <code>01 Recognition</code> (DE &rarr; EN) first, then unlock <code>02 Production</code> (EN &rarr; DE) at your own pace without back-to-back spoilers.</p>
<hr>
<p style="font-size: 12px; color: #666;">
<b>License:</b> <a href="https://creativecommons.org/licenses/by-sa/4.0/">CC BY-SA 4.0</a> (<a href="https://github.com/wblakecaldwell/anki-german/blob/main/LICENSE.md">LICENSE.md</a> &middot; <a href="https://github.com/wblakecaldwell/anki-german/blob/main/NOTICE.md">Full Third-Party Notices</a>).<br>
<b>Sources &amp; Attribution:</b>
Morphology, IPA, glosses, and etymology from <a href="https://en.wiktionary.org/">English Wiktionary</a> via <a href="https://kaikki.org/dictionary/German/">Kaikki.org</a> (<a href="https://creativecommons.org/licenses/by-sa/4.0/">CC BY-SA 4.0</a>, filtered &amp; modified).
Frequency data from <a href="https://github.com/rspeer/wordfreq"><code>wordfreq</code></a> by Robyn Speer (<a href="https://creativecommons.org/licenses/by-sa/4.0/">CC BY-SA 4.0</a>, combined &amp; modified; includes <a href="http://crr.ugent.be/programs-data/subtitle-frequencies">SUBTLEX-DE</a> by Marc Brysbaert et al. &mdash; SUBTLEX is freely available data &mdash; <a href="https://www.opensubtitles.org/">OpenSubtitles</a>, Wikipedia, Leeds Internet Corpus, ParaCrawl, and Google Books Ngrams) and the <a href="https://wortschatz.uni-leipzig.de/en/download/German">Leipzig Corpora Collection</a>, Leipzig University (Goldhahn, Eckart &amp; Quasthoff 2012; <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>, word-frequency lists modified &amp; folded; no corpus sentences included).
{audio_desc_html}
Original learner definitions, CEFR examples, stories, and mnemonics (generated with local <code>gemma-4-31b-it</code>, Apache 2.0 model) released under <a href="https://creativecommons.org/licenses/by-sa/4.0/">CC BY-SA 4.0</a>.
</p>
</div>"""


def _build_source_line_html(voice_id: str) -> str:
    _, _, footer_label = _resolve_audio_attribution(voice_id)
    return (
        '<div class="source-line mono">'
        f"CC BY-SA 4.0 &middot; Wiktionary/Kaikki &middot; wordfreq (incl. SUBTLEX-DE) &middot; Leipzig Corpora &middot; {footer_label}"
        "</div>"
    )


_BOLD_OPEN_TOKEN = "__AG_BOLD_OPEN__"
_BOLD_CLOSE_TOKEN = "__AG_BOLD_CLOSE__"


def _sanitize_example_de(raw: str) -> str:
    """Escape HTML while safely preserving <b>...</b> bolding around the target word."""
    s = (raw or "").strip()
    s = re.sub(r"<\s*b\s*>", _BOLD_OPEN_TOKEN, s, flags=re.IGNORECASE)
    s = re.sub(r"<\s*/\s*b\s*>", _BOLD_CLOSE_TOKEN, s, flags=re.IGNORECASE)
    s = re.sub(r"<\s*strong\s*>", _BOLD_OPEN_TOKEN, s, flags=re.IGNORECASE)
    s = re.sub(r"<\s*/\s*strong\s*>", _BOLD_CLOSE_TOKEN, s, flags=re.IGNORECASE)
    s = html.escape(s)
    s = s.replace(_BOLD_OPEN_TOKEN, "<b>").replace(_BOLD_CLOSE_TOKEN, "</b>")
    return s


def _stable_id(name: str) -> int:
    """Deterministic 31-bit positive integer ID for genanki models/decks."""
    digest = hashlib.sha256(name.encode("utf-8")).digest()
    return (int.from_bytes(digest[:4], "big") & 0x7FFFFFFF) or 1


# Swiss Signal A2 Theme (Light + Night Mode, Gender Dots, Spoiler-Free Production)
_CARD_CSS = """
.card {
  --bg: #f7f6f2;
  --fg: #141413;
  --muted: #6b6a66;
  --line: #dedcd6;
  --surface: #efede7;
  --signal: #d92b1e;
  --badge-bg: #e6e4dd;
  --badge-fg: #292927;
  --dot: #141413;
  font-family: "Helvetica Neue", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  font-size: 16px;
  line-height: 1.5;
  text-align: left;
  color: var(--fg);
  background-color: var(--bg);
  max-width: 560px;
  margin: 0 auto;
  padding: 18px 16px 24px;
  -webkit-font-smoothing: antialiased;
}
.card.nightMode, .card.night_mode, .nightMode .card, .night_mode .card {
  --bg: #121212;
  --fg: #f5f5f4;
  --muted: #9a9995;
  --line: #2e2e2c;
  --surface: #1c1c1a;
  --signal: #ff4f38;
  --badge-bg: #2a2a28;
  --badge-fg: #e5e4df;
  --dot: #f5f5f4;
}
.is-prereq { --dot: var(--signal); }
.gender-der { --dot: #2563eb; }
.gender-die { --dot: #e11d48; }
.gender-das { --dot: #059669; }
.gender-pl  { --dot: #7c3aed; }
.nightMode .gender-der, .night_mode .gender-der, .card.nightMode .gender-der, .card.night_mode .gender-der { --dot: #60a5fa; }
.nightMode .gender-die, .night_mode .gender-die, .card.nightMode .gender-die, .card.night_mode .gender-die { --dot: #fb7185; }
.nightMode .gender-das, .night_mode .gender-das, .card.nightMode .gender-das, .card.night_mode .gender-das { --dot: #34d399; }
.nightMode .gender-pl,  .night_mode .gender-pl,  .card.nightMode .gender-pl,  .card.night_mode .gender-pl  { --dot: #a78bfa; }

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

.topbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  font-size: 11px;
  color: var(--muted);
  padding-bottom: 9px;
  border-bottom: 2px solid var(--fg);
  letter-spacing: 0.04em;
}
.topbar-left {
  display: flex;
  align-items: center;
  gap: 7px;
  text-transform: uppercase;
}
.signal-dot {
  width: 7px;
  height: 7px;
  border-radius: 999px;
  background: var(--dot);
  display: inline-block;
  flex-shrink: 0;
}

.hero {
  padding: 16px 0 13px;
}
.prereq-tag {
  font-size: 11px;
  font-weight: 700;
  color: var(--signal);
  letter-spacing: 0.05em;
  text-transform: uppercase;
  margin-bottom: 5px;
}
.word-main {
  font-size: 32px;
  font-weight: 800;
  letter-spacing: -0.03em;
  line-height: 1.06;
  color: var(--fg);
}
.word-sub {
  font-size: 12px;
  color: var(--muted);
  margin-top: 5px;
}
.audio-row {
  margin-top: 8px;
}
.audio-inline {
  margin-top: 6px;
}
.prompt-def {
  font-size: 24px;
  font-weight: 700;
  letter-spacing: -0.02em;
  line-height: 1.18;
  color: var(--fg);
}
.disambig-pill {
  display: inline-block;
  margin-top: 8px;
  padding: 3px 8px;
  font-size: 11.5px;
  background: var(--surface);
  border: 1px solid var(--line);
  color: var(--muted);
  border-radius: 3px;
}
.prompt-en {
  font-size: 14px;
  color: var(--muted);
  margin-top: 8px;
}

.back-wrap {
  border-top: 1px solid var(--line);
  padding-top: 12px;
}
.meaning-hero {
  font-size: 20px;
  font-weight: 700;
  letter-spacing: -0.01em;
  color: var(--fg);
  margin-bottom: 13px;
}
.answer-hero {
  margin-bottom: 13px;
}
.answer-meta {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 11px;
  color: var(--muted);
  text-transform: uppercase;
  letter-spacing: 0.04em;
  margin-bottom: 5px;
}
.answer-word {
  font-size: 26px;
  font-weight: 800;
  letter-spacing: -0.03em;
  line-height: 1.08;
  color: var(--fg);
}

.sec {
  padding-bottom: 12px;
  border-bottom: 1px solid var(--line);
  margin-bottom: 12px;
}
.sec:last-of-type {
  border-bottom: none;
  margin-bottom: 0;
  padding-bottom: 0;
}
.sec-head {
  display: flex;
  align-items: center;
  gap: 7px;
  margin-bottom: 6px;
}
.sec-badge {
  font-size: 10px;
  font-weight: 700;
  padding: 1px 6px;
  background: var(--badge-bg);
  color: var(--badge-fg);
  letter-spacing: 0.04em;
}
.sec-title {
  font-size: 10.5px;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--fg);
}
.sec-body {
  font-size: 14.5px;
  line-height: 1.52;
  color: var(--fg);
}

.sec-hook {
  padding: 10px 12px;
  border-left: 3px solid var(--signal);
  border-bottom: none;
  background: var(--surface);
  margin-bottom: 12px;
}
.sec-hook .sec-badge {
  background: var(--signal);
  color: #ffffff;
}
.sec-hook .sec-title {
  color: var(--signal);
}

.parts-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
  background: var(--surface);
  border: 1px solid var(--line);
}
.part-cell {
  padding: 7px 10px;
  border-right: 1px solid var(--line);
  border-bottom: 1px solid var(--line);
}
.part-word {
  font-weight: 700;
  font-size: 15px;
  color: var(--fg);
}
.part-gloss {
  font-size: 11px;
  color: var(--muted);
  margin-top: 1px;
}

.ex-de {
  font-size: 14.5px;
  font-weight: 500;
  color: var(--fg);
}
.ex-de b {
  font-weight: 800;
  text-decoration: underline;
  text-decoration-color: var(--line);
  text-underline-offset: 2px;
}
.ex-en {
  font-size: 13px;
  color: var(--muted);
  margin-top: 2px;
}

.conj-table {
  width: 100%;
  border-collapse: collapse;
}
.conj-table tbody {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 2px 14px;
}
.conj-table tr {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 6px;
  padding: 3px 0;
  border-bottom: 1px solid var(--line);
}
.conj-table td {
  padding: 0;
}
.conj-table .pronoun {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 11px;
  color: var(--muted);
}
.conj-table .form {
  font-size: 13px;
  font-weight: 600;
  color: var(--fg);
  text-align: right;
}
.conj-extra {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  margin-top: 7px;
  padding-top: 6px;
  border-top: 1px dashed var(--line);
  font-size: 11px;
  color: var(--muted);
}

.source-line {
  margin-top: 14px;
  padding-top: 8px;
  border-top: 1px solid var(--line);
  font-size: 10px;
  color: var(--muted);
  opacity: 0.72;
}
"""

_RECOG_QFMT = """
<div class="card-shell {{GenderClass}} {{#PrerequisiteFor}}is-prereq{{/PrerequisiteFor}}">
  <div class="topbar mono">
    <span class="topbar-left">
      <span class="signal-dot"></span>
      <span>#{{QueueID}}{{#FreqRank}} (freq #{{FreqRank}}){{/FreqRank}} &middot; {{POS}}</span>
    </span>
    {{#IPA}}<span>/{{IPA}}/</span>{{/IPA}}
  </div>

  <div class="hero">
    {{#PrerequisiteFor}}<div class="prereq-tag mono">&#9679; Root for {{PrerequisiteFor}}</div>{{/PrerequisiteFor}}
    <div class="word-main">{{Word}}</div>
    {{#WordSub}}<div class="word-sub mono">{{WordSub}}</div>{{/WordSub}}
    {{#WordAudio}}<div class="audio-row">{{WordAudio}}</div>{{/WordAudio}}
  </div>
</div>
"""

_BACK_SECTIONS = """
  {{#PartsHTML}}
  <div class="sec">
    <div class="sec-head mono"><span class="sec-badge">01</span><span class="sec-title">Parts</span></div>
    <div>{{PartsHTML}}</div>
  </div>
  {{/PartsHTML}}

  {{#Story}}
  <div class="sec">
    <div class="sec-head mono"><span class="sec-badge">{{StoryNum}}</span><span class="sec-title">Story &amp; Etymology</span></div>
    <div class="sec-body">{{Story}}</div>
  </div>
  {{/Story}}

  {{#Mnemonic}}
  <div class="sec sec-hook">
    <div class="sec-head mono"><span class="sec-badge">{{HookNum}}</span><span class="sec-title">Memory Hook</span></div>
    <div class="sec-body">{{Mnemonic}}</div>
  </div>
  {{/Mnemonic}}

  {{#ExampleDE}}
  <div class="sec">
    <div class="sec-head mono"><span class="sec-badge">EX</span><span class="sec-title">Example</span></div>
    <div class="ex-de">{{ExampleDE}}</div>
    {{#ExampleEN}}<div class="ex-en">{{ExampleEN}}</div>{{/ExampleEN}}
    {{#SentenceAudio}}<div class="audio-inline">{{SentenceAudio}}</div>{{/SentenceAudio}}
  </div>
  {{/ExampleDE}}

  {{#Conjugation}}
  <div class="sec">
    <div class="sec-head mono"><span class="sec-badge">GR</span><span class="sec-title">Grammar</span></div>
    <div>{{Conjugation}}</div>
  </div>
  {{/Conjugation}}
"""

def _build_recog_afmt(source_line_html: str) -> str:
    return (
        "{{FrontSide}}"
        '<div class="back-wrap">'
        '<div class="meaning-hero">{{Definition}}</div>'
        + _BACK_SECTIONS
        + source_line_html
        + "</div>"
    )


# Spoiler-free Production front: NO {{GenderClass}}, NO {{#PrerequisiteFor}}, gender-free {{ProdPOS}},
# conditional {{#MakeProd}} gate, and {{DisambigHint}}!
_PROD_QFMT = """{{#MakeProd}}
<div class="card-shell">
  <div class="topbar mono">
    <span class="topbar-left">
      <span class="signal-dot"></span>
      <span>#{{QueueID}} &middot; {{ProdPOS}}</span>
    </span>
    <span>EN &rarr; DE</span>
  </div>

  <div class="hero">
    <div class="prompt-def">{{Definition}}</div>
    {{#DisambigHint}}<div class="disambig-pill mono">{{DisambigHint}}</div>{{/DisambigHint}}
    {{#ExampleEN}}<div class="prompt-en">{{ExampleEN}}</div>{{/ExampleEN}}
  </div>
</div>
{{/MakeProd}}"""


# Production back reveals colored gender dot + full POS (NOUN · MASC/FEM/NEUT) + PrerequisiteFor!
def _build_prod_afmt(source_line_html: str) -> str:
    return (
        "{{FrontSide}}"
        '<div class="back-wrap {{GenderClass}}">'
        '<div class="answer-hero">'
        '<div class="answer-meta mono"><span class="signal-dot"></span><span>{{POS}}</span></div>'
        '{{#PrerequisiteFor}}<div class="prereq-tag mono">&#9679; Root for {{PrerequisiteFor}}</div>{{/PrerequisiteFor}}'
        '<div class="answer-word">{{Word}}</div>'
        '{{#WordSub}}<div class="word-sub mono">{{WordSub}}</div>{{/WordSub}}'
        '{{#IPA}}<div class="word-sub mono">/{{IPA}}/</div>{{/IPA}}'
        '{{#WordAudio}}<div class="audio-row">{{WordAudio}}</div>{{/WordAudio}}'
        "</div>"
        + _BACK_SECTIONS
        + source_line_html
        + "</div>"
    )


_POS_LABELS: dict[str, tuple[str, str]] = {
    "verb": ("VERB", "VERB"),
    "adj": ("ADJ", "ADJ"),
    "adv": ("ADV", "ADV"),
    "prep": ("PREP", "PREP"),
    "conj": ("CONJ", "CONJ"),
    "pron": ("PRON", "PRON"),
    "article": ("ARTICLE", "ARTICLE"),
    "det": ("DET", "DET"),
    "num": ("NUM", "NUM"),
    "contraction": ("PREP+ART", "PREP+ART"),
    "particle": ("PARTICLE", "PARTICLE"),
    "intj": ("INTERJ", "INTERJ"),
}


def _gender_and_pos_labels(item: PlannedItem) -> tuple[str, str, str]:
    """Return (GenderClass, full_POS_with_gender, gender_free_ProdPOS)."""
    if item.pos == "noun":
        g = item.disambiguator or item.morph.get("gender", "")
        if g == "m":
            return "gender-der", "NOUN · MASC", "NOUN"
        if g == "f":
            return "gender-die", "NOUN · FEM", "NOUN"
        if g == "n":
            return "gender-das", "NOUN · NEUT", "NOUN"
        if g == "pl":
            return "gender-pl", "NOUN · PLURAL", "NOUN"
        return "", "NOUN", "NOUN"
    full, prod = _POS_LABELS.get(item.pos, (item.pos.upper(), item.pos.upper()))
    if item.pos == "verb" and item.morph.get("separable"):
        full = "VERB · SEP"
    return "", full, prod


def _format_parts_html(item: PlannedItem) -> str:
    cells: list[str] = []
    for p in item.lexical_parts:
        part = p.get("part", "")
        gloss = p.get("part_gloss", "")
        if not part:
            continue
        cells.append(
            f'<div class="part-cell">'
            f'<div class="part-word">{html.escape(part)}</div>'
            f'<div class="part-gloss mono">{html.escape(gloss)}</div>'
            f"</div>"
        )
    for aff in item.bound_affixes:
        cells.append(
            f'<div class="part-cell">'
            f'<div class="part-word">{html.escape(aff)}</div>'
            f'<div class="part-gloss mono">affix</div>'
            f"</div>"
        )
    if not cells:
        return ""
    return f'<div class="parts-grid">{"".join(cells)}</div>'


def _combine_word_sub(base_sub: str, llm_hint: str) -> str:
    b = (base_sub or "").strip()
    h = (llm_hint or "").strip()
    if not h:
        return b
    if not b:
        return h
    if h.lower() in b.lower():
        return b
    return f"{b} · {h}"


def _build_note_fields(
    item: PlannedItem,
    content: ContentResult,
    disambig_hint: str,
    word_audio_tag: str,
    sent_audio_tag: str,
) -> list[str]:
    gender_cls, pos_full, prod_pos = _gender_and_pos_labels(item)
    parts_html = _format_parts_html(item)
    story_text = content.story if content.quote_verified else ""
    story_source = content.story_source if content.quote_verified else ""
    story_num = "02" if parts_html else "01"
    hook_num = "03" if (parts_html and story_text) else ("02" if (parts_html or story_text) else "01")
    word_sub = _combine_word_sub(item.word_sub, content.word_sub_hint)

    return [
        f"{item.position:04d}",  # 0: QueueID (unique sequential sort field!)
        str(item.freq_rank) if item.freq_rank is not None else "",  # 1: FreqRank
        html.escape(item.display_word),  # 2: Word
        html.escape(word_sub),  # 3: WordSub
        html.escape(item.ipa),  # 4: IPA
        html.escape(pos_full),  # 5: POS (with gender)
        html.escape(prod_pos),  # 6: ProdPOS (gender-free!)
        gender_cls,  # 7: GenderClass
        html.escape(content.definition),  # 8: Definition
        html.escape(disambig_hint),  # 9: DisambigHint
        _sanitize_example_de(content.example_de),  # 10: ExampleDE
        html.escape(content.example_en),  # 11: ExampleEN
        html.escape(", ".join(item.needed_for)),  # 12: PrerequisiteFor
        parts_html,  # 13: PartsHTML
        story_num,  # 14: StoryNum
        hook_num,  # 15: HookNum
        html.escape(story_text),  # 16: Story
        html.escape(content.mnemonic),  # 17: Mnemonic
        html.escape(story_source),  # 18: StorySource
        item.grammar_html,  # 19: Conjugation (Grammar table)
        word_audio_tag,  # 20: WordAudio
        sent_audio_tag,  # 21: SentenceAudio
        "1" if item.make_prod else "",  # 22: MakeProd
        html.escape(item.canonical_key),  # 23: CanonicalKey
    ]


MODEL_FIELDS = [
    {"name": "QueueID"},
    {"name": "FreqRank"},
    {"name": "Word"},
    {"name": "WordSub"},
    {"name": "IPA"},
    {"name": "POS"},
    {"name": "ProdPOS"},
    {"name": "GenderClass"},
    {"name": "Definition"},
    {"name": "DisambigHint"},
    {"name": "ExampleDE"},
    {"name": "ExampleEN"},
    {"name": "PrerequisiteFor"},
    {"name": "PartsHTML"},
    {"name": "StoryNum"},
    {"name": "HookNum"},
    {"name": "Story"},
    {"name": "Mnemonic"},
    {"name": "StorySource"},
    {"name": "Conjugation"},
    {"name": "WordAudio"},
    {"name": "SentenceAudio"},
    {"name": "MakeProd"},
    {"name": "CanonicalKey"},
]


def package_clean_apkg(
    items: list[PlannedItem],
    contents: dict[str, ContentResult],
    disambig_hints: dict[str, str],
    output_path: str | Path,
    *,
    deck_name: str = DEFAULT_DECK_NAME,
    audio_dir: Path = DEFAULT_AUDIO_DIR,
    voice_path: Path | None = DEFAULT_VOICE_PATH,
    voice_id: str | None = None,
    require_audio: bool = True,
) -> dict[str, Any]:
    """Stream a verified clean-room .apkg to disk without loading MP3s into RAM.

    Creates two clean subdecks:
      - `<deck_name>::01 Recognition` (ord=0, sequential due=1..N)
      - `<deck_name>::02 Production`  (ord=1, sequential due=1..M, gated by MakeProd)
    """
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    resolved_voice_id = (voice_id or "").strip() or (
        voice_path.stem if voice_path is not None else DEFAULT_VOICE_PATH.stem
    )
    deck_description = _build_deck_description(deck_name, resolved_voice_id)
    source_line_html = _build_source_line_html(resolved_voice_id)
    recog_afmt = _build_recog_afmt(source_line_html)
    prod_afmt = _build_prod_afmt(source_line_html)

    recog_deck_name = f"{deck_name}::01 Recognition"
    prod_deck_name = f"{deck_name}::02 Production"
    root_did = _stable_id(deck_name)
    recog_did = _stable_id(recog_deck_name)
    prod_did = _stable_id(prod_deck_name)

    model_name = f"{deck_name} Swiss A2 Note"
    anki_model = genanki.Model(
        _stable_id(model_name),
        model_name,
        fields=MODEL_FIELDS,
        templates=[
            {"name": "Recognition (DE -> EN)", "qfmt": _RECOG_QFMT, "afmt": recog_afmt},
            {
                "name": "Production (EN -> DE)",
                "qfmt": _PROD_QFMT,
                "afmt": prod_afmt,
                "did": prod_did,
            },
        ],
        css=_CARD_CSS,
    )

    root_deck = genanki.Deck(root_did, deck_name, description=deck_description)
    recog_deck = genanki.Deck(recog_did, recog_deck_name, description=deck_description)
    prod_deck = genanki.Deck(prod_did, prod_deck_name, description=deck_description)

    media_paths: list[Path] = []
    seen_media: set[str] = set()
    missing_audio: list[str] = []

    def attach_audio(kind: str, raw_text: str) -> str:
        tts_text = prepare_tts_text(raw_text, ensure_period=True)
        if not tts_text:
            return ""
        fname = audio_filename(kind, tts_text, voice_id=resolved_voice_id)
        fpath = audio_dir / fname
        if not fpath.exists() or fpath.stat().st_size <= 500:
            missing_audio.append(fname)
            return ""
        if fname not in seen_media:
            seen_media.add(fname)
            media_paths.append(fpath)
        return f"[sound:{fname}]"

    note_count = 0
    prod_count = 0
    quote_pass = 0
    quote_fail = 0
    invalid_notes: list[str] = []

    for item in items:
        content = contents.get(item.canonical_key)
        if content is None:
            raise RuntimeError(f"Missing generated content for {item.canonical_key}")
        if content.status == "invalid" or not content.example_ok:
            invalid_notes.append(f"{item.canonical_key} ({content.status}:{content.example_reason})")
            continue

        if content.quote_verified:
            quote_pass += 1
        else:
            quote_fail += 1

        word_audio_tag = attach_audio("word", item.tts_word)
        sent_audio_tag = attach_audio("sent", content.example_de) if content.example_de else ""

        hint = disambig_hints.get(item.canonical_key, "") if item.make_prod else ""
        fields = _build_note_fields(item, content, hint, word_audio_tag, sent_audio_tag)

        tags = [
            f"origin-{item.origin}",
            f"pos-{item.pos}",
            f"kind-{item.kind}",
        ]
        if item.origin == "added_missing":
            tags.append("prereq-root-added")
        if item.freq_rank is not None:
            if item.freq_rank <= 500:
                tags.append("cefr-a1")
            elif item.freq_rank <= 1500:
                tags.append("cefr-a2")
            elif item.freq_rank <= 3000:
                tags.append("cefr-b1")
            else:
                tags.append("cefr-b2")
        if not content.quote_verified:
            tags.append("quote-blanked")

        note = genanki.Note(
            model=anki_model,
            fields=fields,
            tags=tags,
            guid=genanki.guid_for("anki-german-roots-first-v1", deck_name, item.canonical_key),
        )
        recog_deck.add_note(note)
        note_count += 1
        if item.make_prod:
            prod_count += 1

    if invalid_notes:
        raise RuntimeError(
            f"Refusing to package {len(invalid_notes)} invalid notes (run generate-content --retry-failed): {invalid_notes[:5]}"
        )
    if require_audio and missing_audio:
        raise RuntimeError(
            f"Missing {len(missing_audio)} audio files in {audio_dir} (first 5: {missing_audio[:5]})"
        )

    # Write collection.anki2 directly into a managed temp SQLite file, patch cards.did & cards.due in place,
    # then stream MP3s from disk ONCE using ZIP_STORED (zero RAM rewrite!).
    pkg = genanki.Package([root_deck, recog_deck, prod_deck])
    timestamp = time.time()
    id_gen = itertools.count(int(timestamp * 1000))

    with tempfile.NamedTemporaryFile(suffix=".anki2", delete=False) as tmp_db:
        db_path = Path(tmp_db.name)

    tmp_apkg = out.with_suffix(".apkg.tmp")
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        pkg.write_to_db(cursor, timestamp, id_gen)

        # Assign Card 0 (Recognition) -> recog_did (due=1..N) and Card 1 (Production) -> prod_did (due=1..M)
        # Preserve exact topological insertion order (ORDER BY nid ASC, ord ASC)
        rows = cursor.execute(
            "SELECT id, nid, ord FROM cards ORDER BY nid ASC, ord ASC"
        ).fetchall()

        recog_due = 0
        prod_due = 0
        updates: list[tuple[int, int, int]] = []
        for cid, _nid, ord_ in rows:
            if ord_ == 0:
                recog_due += 1
                updates.append((recog_did, recog_due, cid))
            else:
                prod_due += 1
                updates.append((prod_did, prod_due, cid))

        cursor.executemany("UPDATE cards SET did = ?, due = ? WHERE id = ?", updates)
        conn.commit()
        conn.close()

        # Stream into final .apkg zip ONCE:
        # ZIP_DEFLATED for collection.anki2 + media manifest, ZIP_STORED for pre-compressed MP3s!
        media_json = {str(idx): p.name for idx, p in enumerate(media_paths)}
        with zipfile.ZipFile(tmp_apkg, "w", compression=zipfile.ZIP_STORED) as zout:
            zout.write(db_path, "collection.anki2", compress_type=zipfile.ZIP_DEFLATED)
            zout.writestr(
                "media",
                json.dumps(media_json, ensure_ascii=False),
                compress_type=zipfile.ZIP_DEFLATED,
            )
            for idx, mpath in enumerate(media_paths):
                zout.write(mpath, str(idx), compress_type=zipfile.ZIP_STORED)

        os.replace(tmp_apkg, out)
    finally:
        db_path.unlink(missing_ok=True)
        if tmp_apkg.exists():
            tmp_apkg.unlink(missing_ok=True)

    apkg_bytes = out.stat().st_size
    return {
        "output": str(out),
        "notes": note_count,
        "recog_cards": recog_due,
        "prod_cards": prod_due,
        "media_files": len(media_paths),
        "apkg_bytes": apkg_bytes,
        "apkg_mb": round(apkg_bytes / (1024 * 1024), 2),
        "quote_pass": quote_pass,
        "quote_fail": quote_fail,
    }


def _render_mustache(template: str, fields: dict[str, str]) -> str:
    """Minimal Mustache renderer for Anki preview HTML (handles {{#F}}...{{/F}} and {{F}})."""
    out = template
    # Iteratively expand positive sections
    sec_re = re.compile(r"\{\{#(\w+)\}\}(.*?)\{\{/\1\}\}", re.DOTALL)
    for _ in range(5):
        changed = False

        def repl(m: re.Match[str]) -> str:
            nonlocal changed
            changed = True
            val = fields.get(m.group(1), "")
            return m.group(2) if val.strip() else ""

        out = sec_re.sub(repl, out)
        if not changed:
            break

    # Replace variables
    var_re = re.compile(r"\{\{(\w+)\}\}")
    return var_re.sub(lambda m: fields.get(m.group(1), ""), out)


def render_preview_html(
    items: list[PlannedItem],
    contents: dict[str, ContentResult],
    disambig_hints: dict[str, str],
    output_path: str | Path,
    *,
    title: str = "German 5000: Roots First — Spot-Check Preview",
    audio_dir: Path = DEFAULT_AUDIO_DIR,
    voice_path: Path | None = DEFAULT_VOICE_PATH,
    voice_id: str | None = None,
) -> Path:
    """Render stratified cards (Recognition Back + Production Front/Back) to a self-contained HTML spot-check page."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    resolved_voice_id = (voice_id or "").strip() or (
        voice_path.stem if voice_path is not None else DEFAULT_VOICE_PATH.stem
    )
    source_line_html = _build_source_line_html(resolved_voice_id)
    recog_afmt = _build_recog_afmt(source_line_html)
    prod_afmt = _build_prod_afmt(source_line_html)

    card_blocks: list[str] = []
    for item in items:
        content = contents.get(item.canonical_key)
        if content is None:
            continue

        w_tts = prepare_tts_text(item.tts_word, ensure_period=True)
        w_file = audio_filename("word", w_tts, voice_id=resolved_voice_id) if w_tts else ""
        s_tts = prepare_tts_text(content.example_de, ensure_period=True) if content.example_de else ""
        s_file = audio_filename("sent", s_tts, voice_id=resolved_voice_id) if s_tts else ""

        w_path = audio_dir / w_file if w_file else None
        s_path = audio_dir / s_file if s_file else None
        w_tag = f'<span class="mono" style="font-size:11px;color:#059669;">[audio: {w_file}]</span>' if (w_path and w_path.exists() and w_path.stat().st_size > 500) else ""
        s_tag = f'<span class="mono" style="font-size:11px;color:#059669;">[audio: {s_file}]</span>' if (s_path and s_path.exists() and s_path.stat().st_size > 500) else ""

        hint = disambig_hints.get(item.canonical_key, "") if item.make_prod else ""
        raw_fields = _build_note_fields(item, content, hint, w_tag, s_tag)
        fmap = {spec["name"]: raw_fields[i] for i, spec in enumerate(MODEL_FIELDS)}

        recog_front = _render_mustache(_RECOG_QFMT, fmap)
        recog_back = _render_mustache(recog_afmt.replace("{{FrontSide}}", recog_front), fmap)

        if item.make_prod:
            prod_front = _render_mustache(_PROD_QFMT, fmap)
            prod_back = _render_mustache(prod_afmt.replace("{{FrontSide}}", prod_front), fmap)
            prod_col = (
                f'<div class="preview-col"><div class="col-label">Production Front (EN &rarr; DE)</div>'
                f'<div class="card">{prod_front}</div>'
                f'<div class="col-label" style="margin-top:12px;">Production Back</div>'
                f'<div class="card">{prod_back}</div></div>'
            )
        else:
            prod_col = (
                '<div class="preview-col"><div class="col-label">Production Gated Off (MakeProd blank)</div>'
                '<div class="card" style="color:var(--muted);font-style:italic;">Untestable modal particle / interjection — Recognition card only.</div></div>'
            )

        status_badge = (
            f"status={content.status} · ex={content.example_reason} · quote={content.quote_reason} · key={item.canonical_key}"
        )
        card_blocks.append(
            f'<section class="card-pair">'
            f'<div class="pair-meta mono">{html.escape(status_badge)}</div>'
            f'<div class="pair-grid">'
            f'<div class="preview-col"><div class="col-label">Recognition Back (DE &rarr; EN)</div><div class="card">{recog_back}</div></div>'
            f"{prod_col}"
            f"</div></section>"
        )

    page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{html.escape(title)}</title>
<style>
body {{ background: #e8e6e0; margin: 0; padding: 24px; font-family: -apple-system, BlinkMacSystemFont, sans-serif; color: #141413; }}
h1 {{ max-width: 1200px; margin: 0 auto 20px; font-size: 22px; }}
.card-pair {{ max-width: 1200px; margin: 0 auto 28px; background: #fff; border: 1px solid #d5d3cc; padding: 16px; border-radius: 6px; }}
.pair-meta {{ font-size: 11px; color: #666; margin-bottom: 10px; }}
.pair-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 18px; align-items: start; }}
.col-label {{ font-size: 11px; text-transform: uppercase; letter-spacing: 0.06em; color: #555; margin-bottom: 6px; font-weight: 700; }}
.card {{ border: 1px solid #d5d3cc; border-radius: 4px; }}
{_CARD_CSS}
</style>
</head>
<body>
<h1>{html.escape(title)} ({len(card_blocks)} cards)</h1>
{"".join(card_blocks)}
</body>
</html>"""

    out.write_text(page, encoding="utf-8")
    return out
