"""Clean-room YAML -> Anki .apkg renderer with Swiss A2 templates, streaming ZIP packaging, and HTML previews."""

from __future__ import annotations

import hashlib
import html
import itertools
import json
import os
import re
import sqlite3
import tempfile
import time
import zipfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import genanki

from anki_german.audio import (
    DEFAULT_QWEN3_AUDIO_DIR,
    DEFAULT_QWEN3_VOICE_ID,
    audio_filename,
    card_tts_word,
    extract_sent_override,
    extract_separability,
    prepare_tts_text,
)
from anki_german.store import (
    Card,
    CardPart,
    DeckOrder,
    OrderEntry,
    build_effective_edges,
    load_cards,
    load_order,
    markdown_bold_to_html,
    strip_markdown_bold,
    validate_card,
    validate_cards_dir,
    validate_order,
)
from anki_german.wiktionary import _CASE_TABLES, format_adj_sub, format_noun_sub

DEFAULT_DECK_NAME = "German 5000: Roots First"

_AUX_3SG = {"haben": "hat", "sein": "ist"}
_TEMPO_IN_VOICE_RE = re.compile(r"(?:^|[_-])(\d)(\d{2})x(?:$|[_-])")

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


def _resolve_audio_attribution(
    voice_id: str,
    *,
    tempo: float | None = None,
) -> tuple[str, str]:
    """Return (summary_phrase, deck_description_sentence_html) for a voice_id."""
    vid = (voice_id or "").strip()
    vid_lower = vid.lower()
    if vid_lower.startswith("qwen3"):
        pace_note = ""
        if tempo is not None:
            if abs(tempo - 1.0) > 1e-3:
                pace_note = f", {tempo:.2f}x learner pace"
        else:
            m = _TEMPO_IN_VOICE_RE.search(vid_lower)
            if m:
                parsed = int(m.group(1)) + int(m.group(2)) / 100.0
                if abs(parsed - 1.0) > 1e-3:
                    pace_note = f", {parsed:.2f}x learner pace"
        return (
            "bundled German audio",
            (
                "Bundled German audio synthesized with "
                '<a href="https://huggingface.co/Qwen"><code>Qwen3-TTS-12Hz-1.7B-Base</code></a> '
                '(<a href="https://www.apache.org/licenses/LICENSE-2.0">Apache 2.0</a> model; '
                "synthetic voice designed with <code>Qwen3-TTS-12Hz-1.7B-VoiceDesign</code>"
                f"{pace_note}) and distributed under CC BY-SA 4.0 as part of this deck."
            ),
        )
    escaped = html.escape(vid or "local TTS")
    return (
        "bundled German audio",
        f"Bundled German audio synthesized with <code>{escaped}</code>.",
    )


def _build_deck_description(
    deck_name: str,
    voice_id: str,
    *,
    tempo: float | None = None,
) -> str:
    """Build the .apkg deck description with all 8 required upstream attributions and clickable links."""
    audio_summary, audio_desc_html = _resolve_audio_attribution(voice_id, tempo=tempo)
    return f"""<div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; line-height: 1.55;">
<h3>{html.escape(deck_name)}</h3>
<p>5,000 core German words plus prerequisite roots ordered so compound and derived words appear <b>after</b> their building blocks, with Wiktionary-grounded etymology stories, memory hooks, CEFR-graded example sentences, conjugation/case tables, and {audio_summary}.</p>
<p><b>Subdecks:</b> Study <code>01 Recognition</code> (DE &rarr; EN) first, then unlock <code>02 Production</code> (EN &rarr; DE) at your own pace without back-to-back spoilers.</p>
<hr>
<p style="font-size: 12px; color: #666;">
<b>License:</b> <a href="https://creativecommons.org/licenses/by-sa/4.0/">CC BY-SA 4.0</a> (<a href="https://github.com/wblakecaldwell/anki-german-roots-first/blob/main/LICENSE.md">LICENSE.md</a> &middot; <a href="https://github.com/wblakecaldwell/anki-german-roots-first/blob/main/NOTICE.md">Full Third-Party Notices</a>).<br>
<b>Sources &amp; Attribution:</b>
Morphology, IPA, glosses, and etymology from <a href="https://en.wiktionary.org/">English Wiktionary</a> via <a href="https://kaikki.org/dictionary/German/">Kaikki.org</a> (<a href="https://creativecommons.org/licenses/by-sa/4.0/">CC BY-SA 4.0</a>, filtered &amp; modified).
Frequency data from <a href="https://github.com/rspeer/wordfreq"><code>wordfreq</code></a> by Robyn Speer (<a href="https://creativecommons.org/licenses/by-sa/4.0/">CC BY-SA 4.0</a>, combined &amp; modified; includes <a href="http://crr.ugent.be/programs-data/subtitle-frequencies">SUBTLEX-DE</a> by Marc Brysbaert et al. &mdash; SUBTLEX is freely available data &mdash; <a href="https://www.opensubtitles.org/">OpenSubtitles</a>, Wikipedia, Leeds Internet Corpus, ParaCrawl, and <a href="http://books.google.com/ngrams">Google Books Ngrams</a>) and the <a href="https://wortschatz.uni-leipzig.de/en/download/German">Leipzig Corpora Collection</a>, Leipzig University (Goldhahn, Eckart &amp; Quasthoff 2012; <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>, word-frequency lists modified &amp; folded; no corpus sentences included).
{audio_desc_html}
Original learner definitions, CEFR examples, stories, and mnemonics (generated with local <a href="https://huggingface.co/google/gemma-4-31B-it"><code>gemma-4-31b-it</code></a>, Apache 2.0 model) released under <a href="https://creativecommons.org/licenses/by-sa/4.0/">CC BY-SA 4.0</a>.
</p>
</div>"""


def _stable_id(name: str) -> int:
    """Deterministic 31-bit positive integer ID for genanki models/decks."""
    digest = hashlib.sha256(name.encode("utf-8")).digest()
    return (int.from_bytes(digest[:4], "big") & 0x7FFFFFFF) or 1


# Swiss Signal A2 Theme (Light + Night Mode, Gender Dots, Spoiler-Free Production, Clean-Room .gram-* Classes)
_CARD_CSS = """
/* Learner visibility toggles: change any value to `none` to hide that Memory Hook lane globally. */
.card {
  --show-hook-grounded: block;
  --show-hook-gender: block;
  --show-hook-vivid: block;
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
/* Nouns always keep their grammatical gender dot; non-noun prerequisite roots display the red signal dot. */
.gender-der { --dot: #2563eb; }
.gender-die { --dot: #e11d48; }
.gender-das { --dot: #059669; }
.gender-pl  { --dot: #7c3aed; }
.nightMode .gender-der, .night_mode .gender-der, .card.nightMode .gender-der, .card.night_mode .gender-der { --dot: #60a5fa; }
.nightMode .gender-die, .night_mode .gender-die, .card.nightMode .gender-die, .card.night_mode .gender-die { --dot: #fb7185; }
.nightMode .gender-das, .night_mode .gender-das, .card.nightMode .gender-das, .card.night_mode .gender-das { --dot: #34d399; }
.nightMode .gender-pl,  .night_mode .gender-pl,  .card.nightMode .gender-pl,  .card.night_mode .gender-pl  { --dot: #a78bfa; }
.is-prereq:not(.gender-der):not(.gender-die):not(.gender-das):not(.gender-pl) { --dot: var(--signal); }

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
.prod-back .ex-en {
  display: none;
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
.back-sections .sec:last-child {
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
.sec-hook-grounded {
  display: var(--show-hook-grounded);
}
.sec-hook .sec-badge {
  background: var(--signal);
  color: #ffffff;
}
.sec-hook .sec-title {
  color: var(--signal);
}
.sec-hook-gender {
  display: var(--show-hook-gender);
  padding: 9px 12px;
  border-left: 3px solid var(--dot);
  border-bottom: none;
  background: var(--surface);
  margin-bottom: 12px;
}
.sec-hook-gender .sec-badge {
  background: var(--dot);
  color: #ffffff;
}
.nightMode .sec-hook-gender .sec-badge,
.night_mode .sec-hook-gender .sec-badge,
.card.nightMode .sec-hook-gender .sec-badge,
.card.night_mode .sec-hook-gender .sec-badge {
  color: #121212;
}
.sec-hook-gender .sec-title {
  color: var(--dot);
}
.sec-hook-vivid {
  display: var(--show-hook-vivid);
  padding: 0;
  border: 1px solid var(--line);
  border-left: 3px solid var(--muted);
  background: var(--surface);
  margin-bottom: 12px;
}
.hook-drawer summary {
  list-style: none;
  cursor: pointer;
  padding: 9px 12px;
  margin-bottom: 0;
  user-select: none;
}
.hook-drawer summary::-webkit-details-marker {
  display: none;
}
.hook-drawer summary::before {
  content: "▸";
  font-size: 11px;
  color: var(--muted);
  transition: transform 0.12s ease;
}
.hook-drawer[open] summary::before {
  content: "▾";
}
.hook-drawer .drawer-hint {
  margin-left: auto;
  font-size: 10px;
  color: var(--muted);
  letter-spacing: 0.04em;
  text-transform: uppercase;
}
.hook-drawer[open] .drawer-hint {
  display: none;
}
.hook-drawer .sec-body {
  padding: 0 12px 10px;
  border-top: 1px solid var(--line);
  padding-top: 8px;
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

.gram-table {
  width: 100%;
  border-collapse: collapse;
}
.gram-table tbody {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 2px 14px;
}
.gram-table tr {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 6px;
  padding: 3px 0;
  border-bottom: 1px solid var(--line);
}
.gram-table td {
  padding: 0;
}
.gram-table .gram-label {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 11px;
  color: var(--muted);
}
.gram-table .gram-val {
  font-size: 13px;
  font-weight: 600;
  color: var(--fg);
  text-align: right;
}
.gram-extra {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  margin-top: 7px;
  padding-top: 6px;
  border-top: 1px dashed var(--line);
  font-size: 11px;
  color: var(--muted);
}
"""

_RECOG_QFMT = """
<div class="card-shell {{GenderClass}} {{#PrerequisiteFor}}is-prereq{{/PrerequisiteFor}}">
  <div class="topbar mono">
    <span class="topbar-left">
      <span class="signal-dot"></span>
      <span>#{{QueueID}}{{#FreqRank}} (freq #{{FreqRank}}){{/FreqRank}} &middot; {{POS}}</span>
    </span>
    {{#IPA}}<span>{{IPA}}</span>{{/IPA}}
  </div>

  <div class="hero">
    {{#PrerequisiteFor}}<div class="prereq-tag mono">&#9679; Root for {{PrerequisiteFor}}</div>{{/PrerequisiteFor}}
    <div class="word-main">{{Word}}</div>
    {{#WordSub}}<div class="word-sub mono">{{WordSub}}</div>{{/WordSub}}
    {{#WordAudio}}<div class="audio-row">{{WordAudio}}</div>{{/WordAudio}}
  </div>
</div>
"""


def _build_back_sections(*, include_example_en: bool) -> str:
    ex_en_line = (
        '\n    {{#ExampleEN}}<div class="ex-en">{{ExampleEN}}</div>{{/ExampleEN}}'
        if include_example_en
        else ""
    )
    return f"""
<div class="back-sections">
  {{{{#PartsHTML}}}}
  <div class="sec">
    <div class="sec-head mono"><span class="sec-badge">01</span><span class="sec-title">Parts</span></div>
    <div>{{{{PartsHTML}}}}</div>
  </div>
  {{{{/PartsHTML}}}}

  {{{{#Story}}}}
  <div class="sec">
    <div class="sec-head mono"><span class="sec-badge">{{{{StoryNum}}}}</span><span class="sec-title">Story &amp; Etymology</span></div>
    <div class="sec-body">{{{{Story}}}}</div>
  </div>
  {{{{/Story}}}}

  {{{{#Mnemonic}}}}
  <div class="sec sec-hook sec-hook-grounded">
    <div class="sec-head mono"><span class="sec-badge">HK</span><span class="sec-title">Memory Hook</span></div>
    <div class="sec-body">{{{{Mnemonic}}}}</div>
  </div>
  {{{{/Mnemonic}}}}

  {{{{#HookGender}}}}
  <div class="sec sec-hook-gender">
    <div class="sec-head mono"><span class="sec-badge">GN</span><span class="sec-title">Gender Anchor</span></div>
    <div class="sec-body">{{{{HookGender}}}}</div>
  </div>
  {{{{/HookGender}}}}

  {{{{#HookVivid}}}}
  <div class="sec sec-hook-vivid">
    <details class="hook-drawer">
      <summary class="sec-head mono"><span class="sec-badge">VS</span><span class="sec-title">Vivid Scene</span><span class="drawer-hint">tap to reveal</span></summary>
      <div class="sec-body">{{{{HookVivid}}}}</div>
    </details>
  </div>
  {{{{/HookVivid}}}}

  {{{{#ExampleDE}}}}
  <div class="sec">
    <div class="sec-head mono"><span class="sec-badge">EX</span><span class="sec-title">Example</span></div>
    <div class="ex-de">{{{{ExampleDE}}}}</div>{ex_en_line}
    {{{{#SentenceAudio}}}}<div class="audio-inline">{{{{SentenceAudio}}}}</div>{{{{/SentenceAudio}}}}
  </div>
  {{{{/ExampleDE}}}}

  {{{{#Conjugation}}}}
  <div class="sec">
    <div class="sec-head mono"><span class="sec-badge">GR</span><span class="sec-title">Grammar</span></div>
    <div>{{{{Conjugation}}}}</div>
  </div>
  {{{{/Conjugation}}}}
</div>
"""


def _build_recog_afmt() -> str:
    return (
        "{{FrontSide}}"
        '<div class="back-wrap {{GenderClass}}">'
        '<div class="meaning-hero">{{Definition}}</div>'
        + _build_back_sections(include_example_en=True)
        + "</div>"
    )


# Spoiler-free Production front: NO {{GenderClass}}, NO {{#PrerequisiteFor}}, gender-free {{ProdPOS}},
# conditional {{#MakeProd}} gate, and {{DisambigHint}}.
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


# Production back reveals colored gender dot (or red signal dot for non-noun prereqs) + full POS + PrerequisiteFor,
# without duplicating {{ExampleEN}} already shown on FrontSide.
def _build_prod_afmt() -> str:
    return (
        "{{FrontSide}}"
        '<div class="back-wrap prod-back {{GenderClass}} {{#PrerequisiteFor}}is-prereq{{/PrerequisiteFor}}">'
        '<div class="answer-hero">'
        '<div class="answer-meta mono"><span class="signal-dot"></span><span>{{POS}}</span></div>'
        '{{#PrerequisiteFor}}<div class="prereq-tag mono">&#9679; Root for {{PrerequisiteFor}}</div>{{/PrerequisiteFor}}'
        '<div class="answer-word">{{Word}}</div>'
        '{{#WordSub}}<div class="word-sub mono">{{WordSub}}</div>{{/WordSub}}'
        '{{#IPA}}<div class="word-sub mono">{{IPA}}</div>{{/IPA}}'
        '{{#WordAudio}}<div class="audio-row">{{WordAudio}}</div>{{/WordAudio}}'
        "</div>" + _build_back_sections(include_example_en=False) + "</div>"
    )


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
    {"name": "HookVivid"},
    {"name": "HookGender"},
]


def _key_disambiguator(canonical_key: str) -> str:
    parts = canonical_key.split("|", 2)
    return parts[2] if len(parts) == 3 else ""


def card_display_word(card: Card) -> str:
    """Return the learner-facing German headword (article + noun or sich + reflexive verb)."""
    if (
        card.pos == "verb"
        and card.morphology.get("reflexive")
        and not card.lemma.startswith("sich ")
    ):
        return f"sich {card.lemma}"
    return card.display_word


def card_tts_text(card: Card, kind: str) -> str:
    """Return raw German text fed into `prepare_tts_text` for a card's word or sentence clip."""
    if kind == "word":
        return card_tts_word(card)
    sent_ovr = extract_sent_override(card.tts_override)
    if sent_ovr is not None:
        return sent_ovr
    return strip_markdown_bold(card.example.de)


def card_verb_separability(card: Card) -> str:
    """Return `'sep'`, `'insep'`, or `''` matching `audio.extract_separability` (REQ-AUDI-06)."""
    return extract_separability(card.canonical_key, card.pos, card.morphology)


def resolve_card_audio_filename(
    card: Card,
    kind: str,
    *,
    voice_id: str | None = None,
    model_id: str | None = None,
    tempo: float | None = None,
    ref_audio_sha256: str | None = None,
    audio_filename_fn: Callable[..., str] | None = None,
) -> str:
    """Resolve deterministic MP3 filename for a Card's word or sentence clip (REQ-AUDI-06/07)."""
    raw_text = card_tts_text(card, kind)
    tts_text = prepare_tts_text(raw_text, ensure_period=True)
    if not tts_text:
        return ""

    resolved_voice_id = (voice_id or "").strip() or DEFAULT_QWEN3_VOICE_ID
    sep = card_verb_separability(card) if kind == "word" else ""
    fn = audio_filename_fn or audio_filename

    kwargs: dict[str, Any] = {
        "voice_id": resolved_voice_id,
        "separability": sep,
    }
    if model_id is not None:
        kwargs["model_id"] = model_id
    if tempo is not None:
        kwargs["tempo"] = tempo
    if ref_audio_sha256 is not None:
        kwargs["ref_audio_sha256"] = ref_audio_sha256

    return fn(kind, tts_text, **kwargs)


def _gender_and_pos_labels(card: Card) -> tuple[str, str, str]:
    """Return (GenderClass, full_POS_with_gender, gender_free_ProdPOS)."""
    if card.pos == "noun":
        g = _key_disambiguator(card.canonical_key) or str(
            card.morphology.get("gender", "")
        )
        if g == "m":
            return "gender-der", "NOUN · MASC", "NOUN"
        if g == "f":
            return "gender-die", "NOUN · FEM", "NOUN"
        if g == "n":
            return "gender-das", "NOUN · NEUT", "NOUN"
        if g == "pl":
            return "gender-pl", "NOUN · PLURAL", "NOUN"
        return "", "NOUN", "NOUN"
    full, prod = _POS_LABELS.get(card.pos, (card.pos.upper(), card.pos.upper()))
    if card.pos == "verb" and card.morphology.get("separable"):
        full = "VERB · SEP"
    return "", full, prod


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


def _format_ipa_display(raw_ipa: str) -> str:
    """Return IPA with a single pair of phonemic (/.../) or phonetic ([...]) delimiters."""
    ipa = (raw_ipa or "").strip()
    if not ipa:
        return ""
    if (ipa.startswith("/") and ipa.endswith("/")) or (
        ipa.startswith("[") and ipa.endswith("]")
    ):
        return ipa
    return f"/{ipa}/"


def _format_card_word_sub(card: Card) -> str:
    morph = dict(card.morphology)
    if morph.get("declension") == "weak_masc":
        morph["weak_masc"] = True
    base = ""
    if card.pos == "noun":
        base = format_noun_sub(card.lemma, morph)
    elif card.pos in {"adj", "adv"}:
        base = format_adj_sub(card.lemma, morph)
    return _combine_word_sub(base, card.word_sub_hint or "")


def _is_prefix_part(part: CardPart) -> bool:
    return (
        part.role == "affix"
        and part.text.endswith("-")
        and not part.text.startswith("-")
    )


def _is_suffix_part(part: CardPart) -> bool:
    return (
        part.role == "affix"
        and part.text.startswith("-")
        and not part.text.endswith("-")
    )


def format_parts_html(card: Card, cards_by_key: Mapping[str, Card]) -> str:
    """Render `card.parts` into a Swiss A2 `.parts-grid` with prefixes strictly to the left of roots."""
    if not card.parts:
        return ""

    prefixes: list[CardPart] = []
    middle: list[CardPart] = []
    suffixes: list[CardPart] = []
    for part in card.parts:
        if _is_prefix_part(part):
            prefixes.append(part)
        elif _is_suffix_part(part):
            suffixes.append(part)
        else:
            middle.append(part)

    ordered_parts = prefixes + middle + suffixes
    cells: list[str] = []
    for part in ordered_parts:
        text = part.text.strip()
        if not text:
            continue
        gloss = (part.gloss or "").strip()
        if not gloss:
            if part.role == "promotable" and part.ref and part.ref in cards_by_key:
                gloss = cards_by_key[part.ref].definition.strip()
            elif part.role == "affix":
                if _is_prefix_part(part):
                    gloss = "prefix"
                elif _is_suffix_part(part):
                    gloss = "suffix"
                else:
                    gloss = "affix"
            elif part.role == "linking":
                gloss = "linking element"
        cells.append(
            f'<div class="part-cell">'
            f'<div class="part-word">{html.escape(text)}</div>'
            f'<div class="part-gloss mono">{html.escape(gloss)}</div>'
            f"</div>"
        )
    if not cells:
        return ""
    return f'<div class="parts-grid">{"".join(cells)}</div>'


def render_grammar_html(card: Card) -> str:
    """Deterministically render verb conjugations or case tables using clean-room `.gram-*` classes."""
    morph = card.morphology or {}

    if card.pos == "verb":
        present = morph.get("present") or {}
        pret = str(morph.get("preterite") or "").strip()
        part = str(morph.get("participle") or "").strip()
        auxs = [str(a) for a in (morph.get("auxiliaries") or []) if a]
        separable = bool(morph.get("separable", False))
        sep_prefix = str(morph.get("sep_prefix") or "").strip()
        sep_stem = str(morph.get("sep_stem") or "").strip()

        rows_spec = [
            ("ich", str(present.get("ich", "")).strip()),
            ("wir", str(present.get("wir", "")).strip()),
            ("du", str(present.get("du", "")).strip()),
            ("ihr", str(present.get("ihr", "")).strip()),
            ("er/sie/es", str(present.get("er", "")).strip()),
            ("sie/Sie", str(present.get("sie", "")).strip()),
        ]
        rows_html = [
            f'<tr><td class="gram-label">{html.escape(pron)}</td>'
            f'<td class="gram-val">{html.escape(form)}</td></tr>'
            for pron, form in rows_spec
            if form
        ]

        extras: list[str] = []
        if pret:
            extras.append(f"Prät: {html.escape(pret)}")
        if part:
            if auxs:
                aux_str = "/".join(_AUX_3SG.get(a, a) for a in auxs[:2])
                extras.append(f"Perf: {html.escape(aux_str)} {html.escape(part)}")
            else:
                extras.append(f"Part. II: {html.escape(part)}")
        if separable and sep_prefix and sep_stem:
            extras.append(
                f"trennbar: {html.escape(sep_prefix)}·{html.escape(sep_stem)}"
            )

        out: list[str] = []
        if rows_html:
            out.append(
                f'<table class="gram-table"><tbody>{"".join(rows_html)}</tbody></table>'
            )
        if extras:
            out.append(f'<div class="gram-extra">{" &middot; ".join(extras)}</div>')
        return "".join(out)

    # Structured case_table in morphology (or deterministic fallback from _CASE_TABLES)
    case_rows: list[tuple[str, str]] = []
    case_note = str(morph.get("case_note") or "").strip()
    raw_ct = morph.get("case_table")
    if isinstance(raw_ct, Mapping):
        if "rows" in raw_ct and isinstance(raw_ct["rows"], list):
            for row in raw_ct["rows"]:
                if isinstance(row, Mapping):
                    c = str(row.get("case") or row.get("label") or "").strip()
                    v = str(row.get("form") or row.get("value") or "").strip()
                    if c and v:
                        case_rows.append((c, v))
                elif isinstance(row, list | tuple) and len(row) == 2:
                    case_rows.append((str(row[0]).strip(), str(row[1]).strip()))
            if not case_note and raw_ct.get("note"):
                case_note = str(raw_ct["note"]).strip()
        else:
            for k, v in raw_ct.items():
                if k == "note":
                    if not case_note:
                        case_note = str(v).strip()
                    continue
                if v:
                    case_rows.append((str(k).strip(), str(v).strip()))
    elif isinstance(raw_ct, list):
        for row in raw_ct:
            if isinstance(row, Mapping):
                c = str(row.get("case") or row.get("label") or "").strip()
                v = str(row.get("form") or row.get("value") or "").strip()
                if c and v:
                    case_rows.append((c, v))
            elif isinstance(row, list | tuple) and len(row) == 2:
                case_rows.append((str(row[0]).strip(), str(row[1]).strip()))
    else:
        spec = _CASE_TABLES.get((card.lemma, card.pos))
        if spec is not None:
            case_rows, case_note = spec

    if not case_rows:
        return ""
    rows_html = "".join(
        f'<tr><td class="gram-label">{html.escape(case)}</td>'
        f'<td class="gram-val">{html.escape(forms)}</td></tr>'
        for case, forms in case_rows
    )
    table_html = f'<table class="gram-table"><tbody>{rows_html}</tbody></table>'
    if case_note:
        return f'{table_html}<div class="gram-extra">{html.escape(case_note)}</div>'
    return table_html


def compute_prerequisite_for_map(
    manifest: DeckOrder,
    cards: Mapping[str, Card],
    *,
    max_shown: int = 3,
) -> dict[str, str]:
    """Compute formatted `PrerequisiteFor` strings with 4-digit queue positions (`#0042`)."""
    pos_by_key = manifest.position_map()
    _, dependents_by_key = build_effective_edges(manifest, cards)

    out: dict[str, str] = {}
    for entry in manifest.order:
        if entry.origin not in {"pulled_forward", "added_root"}:
            continue
        dep_keys = dependents_by_key.get(entry.key, [])
        if not dep_keys:
            continue
        ordered_deps = sorted(
            (pos_by_key[dk], dk) for dk in dep_keys if dk in pos_by_key
        )
        labels: list[str] = []
        for dep_pos, dk in ordered_deps:
            dep_card = cards.get(dk)
            dep_lemma = dep_card.lemma if dep_card is not None else dk.split("|", 1)[0]
            label = f"{dep_lemma} (#{dep_pos:04d})"
            if label not in labels:
                labels.append(label)
        if len(labels) > max_shown:
            extra = len(labels) - max_shown
            labels = labels[:max_shown] + [f"+{extra} more"]
        out[entry.key] = ", ".join(labels)
    return out


def infer_card_kind(card: Card) -> str:
    """Infer tag kind ('simple', 'derivation', or 'compound') from structured `card.parts`."""
    if not card.parts:
        return "simple"
    root_count = sum(1 for p in card.parts if p.role in {"promotable", "excluded"})
    has_affix = any(p.role == "affix" for p in card.parts)
    if has_affix and root_count <= 1:
        return "derivation"
    return "compound"


def cefr_tag_for_entry(entry: OrderEntry, position: int) -> str:
    """Return `cefr-{a1,a2,b1,b2}` for every entry, falling back to queue position for Added Roots."""
    rank = entry.freq_rank if entry.freq_rank is not None else position
    if rank <= 500:
        return "cefr-a1"
    if rank <= 1500:
        return "cefr-a2"
    if rank <= 3000:
        return "cefr-b1"
    return "cefr-b2"


def _build_note_fields(
    entry: OrderEntry,
    position: int,
    card: Card,
    cards_by_key: Mapping[str, Card],
    prereq_for: str,
    word_audio_tag: str,
    sent_audio_tag: str,
) -> list[str]:
    gender_cls, pos_full, prod_pos = _gender_and_pos_labels(card)
    parts_html = format_parts_html(card, cards_by_key)

    story_text = ""
    story_source = ""
    if card.story is not None and card.story.text.strip():
        story_text = card.story.text.strip()
        story_source = card.story.wiktionary_quote.strip()

    story_num = "02" if parts_html else "01"
    hook_num = (
        "03"
        if (parts_html and story_text)
        else ("02" if (parts_html or story_text) else "01")
    )
    word_sub = _format_card_word_sub(card)
    disambig_hint = (card.disambig_hint or "").strip() if card.make_prod else ""
    example_de_html = markdown_bold_to_html(card.example.de)
    grammar_html = render_grammar_html(card)

    return [
        f"{position:04d}",  # 0: QueueID (unique sequential sort field)
        str(entry.freq_rank) if entry.freq_rank is not None else "",  # 1: FreqRank
        html.escape(card_display_word(card)),  # 2: Word
        html.escape(word_sub),  # 3: WordSub
        html.escape(_format_ipa_display(card.ipa)),  # 4: IPA
        html.escape(pos_full),  # 5: POS (with gender)
        html.escape(prod_pos),  # 6: ProdPOS (gender-free)
        gender_cls,  # 7: GenderClass
        html.escape(card.definition),  # 8: Definition
        html.escape(disambig_hint),  # 9: DisambigHint
        example_de_html,  # 10: ExampleDE
        html.escape(card.example.en),  # 11: ExampleEN
        html.escape(prereq_for),  # 12: PrerequisiteFor
        parts_html,  # 13: PartsHTML
        story_num,  # 14: StoryNum
        hook_num,  # 15: HookNum
        html.escape(story_text),  # 16: Story
        html.escape((card.mnemonic or "").strip()),  # 17: Mnemonic
        html.escape(story_source),  # 18: StorySource
        grammar_html,  # 19: Conjugation (Grammar table)
        word_audio_tag,  # 20: WordAudio
        sent_audio_tag,  # 21: SentenceAudio
        "1" if card.make_prod else "",  # 22: MakeProd
        html.escape(card.canonical_key),  # 23: CanonicalKey
        html.escape((card.hook_vivid or "").strip()),  # 24: HookVivid
        html.escape((card.hook_gender or "").strip()),  # 25: HookGender
    ]


def _load_and_validate_inputs(
    cards_source: Path | Mapping[str, Card],
    order_source: Path | DeckOrder,
    *,
    require_sign_off: bool = False,
) -> tuple[dict[str, Card], DeckOrder]:
    if isinstance(cards_source, Path):
        cards_res = validate_cards_dir(cards_source)
        if not cards_res.ok:
            raise RuntimeError(
                f"Card Source validation failed ({len(cards_res.errors)} error(s)): "
                f"{cards_res.errors[:5]}"
            )
        cards = load_cards(cards_source)
    else:
        cards = dict(cards_source)
        card_errors: list[str] = []
        for card in cards.values():
            card_errors.extend(validate_card(card))
        if card_errors:
            raise RuntimeError(
                f"Card Source validation failed ({len(card_errors)} error(s)): "
                f"{card_errors[:5]}"
            )

    manifest = (
        load_order(order_source) if isinstance(order_source, Path) else order_source
    )
    order_res = validate_order(manifest, cards, require_sign_off=require_sign_off)
    if not order_res.ok:
        raise RuntimeError(
            f"Deck Order validation failed ({len(order_res.errors)} error(s)): "
            f"{order_res.errors[:5]}"
        )
    return cards, manifest


def package_clean_apkg(
    cards_source: Path | Mapping[str, Card],
    order_source: Path | DeckOrder,
    output_path: str | Path,
    *,
    deck_name: str = DEFAULT_DECK_NAME,
    audio_dir: Path = DEFAULT_QWEN3_AUDIO_DIR,
    voice_id: str | None = None,
    model_id: str | None = None,
    tempo: float | None = None,
    ref_audio_sha256: str | None = None,
    audio_filename_fn: Callable[..., str] | None = None,
    require_audio: bool = True,
    require_sign_off: bool = False,
    limit: int = 0,
) -> dict[str, Any]:
    """Stream a verified clean-room .apkg directly from Card Source YAML and Deck Order.

    Creates two clean subdecks:
      - `<deck_name>::01 Recognition` (ord=0, sequential due=1..N)
      - `<deck_name>::02 Production`  (ord=1, sequential due=1..M, gated by MakeProd)
    """
    cards, manifest = _load_and_validate_inputs(
        cards_source, order_source, require_sign_off=require_sign_off
    )
    prereq_for_map = compute_prerequisite_for_map(manifest, cards)

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    resolved_voice_id = (voice_id or "").strip() or DEFAULT_QWEN3_VOICE_ID
    deck_description = _build_deck_description(
        deck_name, resolved_voice_id, tempo=tempo
    )
    recog_afmt = _build_recog_afmt()
    prod_afmt = _build_prod_afmt()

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

    def attach_audio(card: Card, kind: str) -> str:
        fname = resolve_card_audio_filename(
            card,
            kind,
            voice_id=resolved_voice_id,
            model_id=model_id,
            tempo=tempo,
            ref_audio_sha256=ref_audio_sha256,
            audio_filename_fn=audio_filename_fn,
        )
        if not fname:
            return ""
        fpath = Path(audio_dir) / fname
        if not fpath.exists() or fpath.stat().st_size <= 500:
            missing_audio.append(fname)
            return ""
        if fname not in seen_media:
            seen_media.add(fname)
            media_paths.append(fpath)
        return f"[sound:{fname}]"

    selected_entries = manifest.order[:limit] if limit > 0 else manifest.order
    note_count = 0
    prod_count = 0
    stories_included = 0

    for pos, entry in enumerate(selected_entries, start=1):
        card = cards[entry.key]
        word_audio_tag = attach_audio(card, "word")
        sent_audio_tag = attach_audio(card, "sent")

        prereq_for = prereq_for_map.get(entry.key, "")
        fields = _build_note_fields(
            entry, pos, card, cards, prereq_for, word_audio_tag, sent_audio_tag
        )
        if fields[16]:  # Story
            stories_included += 1

        tags = [
            f"origin-{entry.origin}",
            f"pos-{card.pos}",
            f"kind-{infer_card_kind(card)}",
            cefr_tag_for_entry(entry, pos),
        ]
        if entry.origin == "added_root":
            tags.append("prereq-root-added")

        note = genanki.Note(
            model=anki_model,
            fields=fields,
            tags=tags,
            guid=genanki.guid_for(
                "anki-german-roots-first-v1", deck_name, card.canonical_key
            ),
        )
        recog_deck.add_note(note)
        note_count += 1
        if card.make_prod:
            prod_count += 1

    if require_audio and missing_audio:
        raise RuntimeError(
            f"Missing {len(missing_audio)} audio files in {audio_dir} (first 5: {missing_audio[:5]})"
        )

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
    apkg_mib = round(apkg_bytes / (1024 * 1024), 2)
    return {
        "output": str(out),
        "notes": note_count,
        "recog_cards": recog_due,
        "prod_cards": prod_due,
        "media_files": len(media_paths),
        "apkg_bytes": apkg_bytes,
        "apkg_mib": apkg_mib,
        "stories_included": stories_included,
    }


def _render_mustache(template: str, fields: Mapping[str, str]) -> str:
    """Minimal Mustache renderer for Anki preview HTML (handles {{#F}}...{{/F}} and {{F}})."""
    out = template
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

    var_re = re.compile(r"\{\{(\w+)\}\}")
    return var_re.sub(lambda m: fields.get(m.group(1), ""), out)


def render_preview_html(
    cards_source: Path | Mapping[str, Card],
    order_source: Path | DeckOrder,
    output_path: str | Path,
    *,
    title: str = "German 5000: Roots First — Spot-Check Preview",
    audio_dir: Path = DEFAULT_QWEN3_AUDIO_DIR,
    voice_id: str | None = None,
    model_id: str | None = None,
    tempo: float | None = None,
    ref_audio_sha256: str | None = None,
    audio_filename_fn: Callable[..., str] | None = None,
    limit: int = 50,
) -> Path:
    """Render stratified cards (Recognition Back + Production Front/Back) to a self-contained HTML page."""
    cards, manifest = _load_and_validate_inputs(
        cards_source, order_source, require_sign_off=False
    )
    prereq_for_map = compute_prerequisite_for_map(manifest, cards)

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    resolved_voice_id = (voice_id or "").strip() or DEFAULT_QWEN3_VOICE_ID
    recog_afmt = _build_recog_afmt()
    prod_afmt = _build_prod_afmt()

    indexed = list(enumerate(manifest.order, start=1))
    if limit > 0 and len(indexed) > limit:
        step = (len(indexed) - 1) / max(1, limit - 1)
        idxs = sorted({round(i * step) for i in range(limit)})
        sample = [indexed[i] for i in idxs]
    else:
        sample = indexed

    card_blocks: list[str] = []
    for pos, entry in sample:
        card = cards[entry.key]
        w_file = resolve_card_audio_filename(
            card,
            "word",
            voice_id=resolved_voice_id,
            model_id=model_id,
            tempo=tempo,
            ref_audio_sha256=ref_audio_sha256,
            audio_filename_fn=audio_filename_fn,
        )
        s_file = resolve_card_audio_filename(
            card,
            "sent",
            voice_id=resolved_voice_id,
            model_id=model_id,
            tempo=tempo,
            ref_audio_sha256=ref_audio_sha256,
            audio_filename_fn=audio_filename_fn,
        )
        w_path = Path(audio_dir) / w_file if w_file else None
        s_path = Path(audio_dir) / s_file if s_file else None
        w_tag = (
            f'<span class="mono" style="font-size:11px;color:#059669;">[audio: {html.escape(w_file)}]</span>'
            if (w_path and w_path.exists() and w_path.stat().st_size > 500)
            else ""
        )
        s_tag = (
            f'<span class="mono" style="font-size:11px;color:#059669;">[audio: {html.escape(s_file)}]</span>'
            if (s_path and s_path.exists() and s_path.stat().st_size > 500)
            else ""
        )

        raw_fields = _build_note_fields(
            entry,
            pos,
            card,
            cards,
            prereq_for_map.get(entry.key, ""),
            w_tag,
            s_tag,
        )
        fmap = {spec["name"]: raw_fields[i] for i, spec in enumerate(MODEL_FIELDS)}

        recog_front = _render_mustache(_RECOG_QFMT, fmap)
        recog_back = _render_mustache(
            recog_afmt.replace("{{FrontSide}}", recog_front), fmap
        )

        if card.make_prod:
            prod_front = _render_mustache(_PROD_QFMT, fmap)
            prod_back = _render_mustache(
                prod_afmt.replace("{{FrontSide}}", prod_front), fmap
            )
            prod_col = (
                f'<div class="preview-col"><div class="col-label">Production Front (EN &rarr; DE)</div>'
                f'<div class="card">{prod_front}</div>'
                f'<div class="col-label" style="margin-top:12px;">Production Back</div>'
                f'<div class="card">{prod_back}</div></div>'
            )
        else:
            prod_col = (
                '<div class="preview-col"><div class="col-label">Production Gated Off (MakeProd blank)</div>'
                '<div class="card" style="color:var(--muted);font-style:italic;">'
                "Untestable modal particle / interjection — Recognition card only.</div></div>"
            )

        status_badge = f"#{pos:04d} · origin={entry.origin} · key={card.canonical_key}"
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
