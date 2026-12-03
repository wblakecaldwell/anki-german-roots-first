"""Crash-safe LLM content generation, deterministic QA gates, and synonym disambiguation."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
import unicodedata
from typing import Any

import httpx

from anki_german.order import PlannedItem
from anki_german.wiktionary import WiktionaryIndex

PROMPT_VERSION = "v5-clean"

_WS_RE = re.compile(r"\s+")
_SEE_REF_RE = re.compile(r"^See\s+([A-Za-zÄÖÜäöüß\-]+)\.?$", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WORD_TOK_RE = re.compile(r"[A-Za-zÄÖÜäöüß]+", re.UNICODE)
_REFLEXIVE_PRON_RE = re.compile(r"\b(?:mich|mir|dich|dir|sich|uns|euch)\b", re.IGNORECASE)
_PAREN_RE = re.compile(r"\s*\([^)]*\)")

SYSTEM_PROMPT = """You are an expert German-for-English-learners lexicographer and etymology writer.

Given a German headword, its part of speech, morphology, IPA, Wiktionary glosses, CEFR sentence length limit, word parts (if any), and Wiktionary etymology context, return a JSON object with exactly these 7 string keys:

1. "definition": A concise, everyday English learner definition (2-6 words, e.g. "house, building" or "to open (a door, container)" or "to translate").
   - Grounded strictly in the provided Wiktionary glosses and matching the exact POS, gender, and separability shown.
   - Do NOT include grammatical boilerplate like "nominative masculine singular" or "class 6 strong".

2. "example_de": ONE natural, modern, everyday German sentence using the target word (matching its exact POS, gender/separability, and meaning).
   - Wrap the target word (or its conjugated/declined form; for a separable verb, wrap both the verb stem and its separated prefix, e.g. "Ich <b>mache</b> das Fenster <b>auf</b>.") in <b>...</b> tags.
   - STRICT word-count limit: obey the exact maximum word count given in the user prompt!
   - If the entry is marked reflexive, include the matching reflexive pronoun (mich/mir/dich/dir/sich/uns/euch).
   - Keep vocabulary appropriate for the CEFR level given.

3. "example_en": Natural, idiomatic English translation of example_de (plain text, no HTML tags).

4. "word_sub_hint": Optional ultra-short grammar hint ONLY when high-value for learners (e.g. case/preposition government like "+ Dat", "+ Akk", "+ Gen", "auf + Akk", "an + Akk", "für + Akk", "über + Akk", "mit + Dat"). Return "" for most words where no extra government hint is needed. Never repeat plural forms or separable dots already shown.

5. "story": A crisp 1-to-3 sentence plain-English explanation written for a practical learner (NOT a linguistics textbook).
   - COMPOUNDS & DERIVATIONS: Break down the pieces first, then explain WHY the word means what it does — especially when the modern meaning differs from what the literal parts imply (the semantic bridge).
   - MODERN GERMAN WORD FAMILY: Name recognizable modern German sibling/root words when supported by Wiktionary.
   - TRANSPARENT COMPOUNDS: Keep to 1 crisp sentence with zero filler.
   - NO TEXTBOOK JARGON: Never write Proto-Germanic/PIE *reconstructions, Old/Middle High German spellings, Old English spellings, or Dutch/Frisian/Gothic cognates.
   - STRICT HONESTY RULE: NEVER claim an English word is a "cognate" unless that exact English word is explicitly named in the provided Wiktionary text. Never invent fake etymologies. If Kind is "simple" AND Wiktionary etymology is "(none available)", you MUST return "". Also return "" if Wiktionary only has ancient reconstructions with no meaning shift, no English cognate, and no clear modern German word family.

6. "mnemonic": A high-signal 1-sentence memory hook, OR "" when unnecessary.
   - Return "" if the word is an obvious English cognate OR a transparent compound whose parts make the meaning obvious.
   - Use everyday modern English anchors (sound-alike from IPA, vivid bridge for opaque compounds). Never use filler restating the definition.

7. "story_source": One single, CONTIGUOUS, verbatim substring (at least 8 characters) copied word-for-word from the provided Wiktionary etymology text (NO "..." ellipses, NO edits). If "story" is "" or Wiktionary etymology is "(none available)", return "".

Return ONLY valid JSON matching the schema."""

_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "json_schema",
    "json_schema": {
        "name": "german_card_content",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "definition": {"type": "string"},
                "example_de": {"type": "string"},
                "example_en": {"type": "string"},
                "word_sub_hint": {"type": "string"},
                "story": {"type": "string"},
                "mnemonic": {"type": "string"},
                "story_source": {"type": "string"},
            },
            "required": [
                "definition",
                "example_de",
                "example_en",
                "word_sub_hint",
                "story",
                "mnemonic",
                "story_source",
            ],
            "additionalProperties": False,
        },
    },
}

_DISAMBIG_SYSTEM_PROMPT = """You disambiguate German synonyms for English-to-German flashcard prompts.
Given a group of German words that share a similar English meaning, return a JSON object mapping each German canonical_key to a very short disambiguation hint (max 48 characters) shown on the English front of the flashcard so the learner knows WHICH German word is expected without giving away the answer!
Rules:
- NEVER include the target German word itself (or its stem) in its own hint!
- You MAY name the other competing German words after "not:" (e.g. "verb-final conj. · not: denn, da" or "to know a fact · not: kennen" or "formal · not: reden").
- Keep it crisp, helpful, and under 48 characters.
Return ONLY valid JSON object mapping canonical_key -> hint string."""


class TransportAbortError(RuntimeError):
    """Raised after consecutive transport/5xx failures so we abort cleanly without poisoning cache."""


@dataclass(frozen=True)
class ContentResult:
    canonical_key: str
    lemma: str
    definition: str
    example_de: str
    example_en: str
    word_sub_hint: str
    story: str
    mnemonic: str
    story_source: str
    quote_verified: bool
    quote_reason: str
    example_ok: bool
    example_reason: str
    status: str  # ok | quote_fail | invalid

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ContentCache:
    """Crash-safe SQLite WAL cache for clean generated card content and disambiguation hints."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._con = sqlite3.connect(self.db_path, timeout=30.0)
        self._con.execute("PRAGMA journal_mode=WAL")
        self._con.execute("PRAGMA synchronous=NORMAL")
        self._con.execute("PRAGMA busy_timeout=30000")
        self._con.execute(
            """
            CREATE TABLE IF NOT EXISTS content (
                canonical_key TEXT NOT NULL,
                model_prompt_ver TEXT NOT NULL,
                lemma TEXT NOT NULL,
                definition TEXT NOT NULL,
                example_de TEXT NOT NULL,
                example_en TEXT NOT NULL,
                word_sub_hint TEXT NOT NULL,
                story TEXT NOT NULL,
                mnemonic TEXT NOT NULL,
                story_source TEXT NOT NULL,
                quote_verified INTEGER NOT NULL,
                quote_reason TEXT NOT NULL,
                example_ok INTEGER NOT NULL,
                example_reason TEXT NOT NULL,
                status TEXT NOT NULL,
                updated_at REAL NOT NULL,
                PRIMARY KEY (canonical_key, model_prompt_ver)
            )
            """
        )
        self._con.execute(
            """
            CREATE TABLE IF NOT EXISTS disambig_hints (
                canonical_key TEXT NOT NULL,
                model_prompt_ver TEXT NOT NULL,
                disambig_hint TEXT NOT NULL,
                PRIMARY KEY (canonical_key, model_prompt_ver)
            )
            """
        )
        self._con.commit()

    def close(self) -> None:
        self._con.close()

    def __enter__(self) -> ContentCache:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def get(self, canonical_key: str, model_prompt_ver: str) -> ContentResult | None:
        row = self._con.execute(
            """
            SELECT canonical_key, lemma, definition, example_de, example_en, word_sub_hint,
                   story, mnemonic, story_source, quote_verified, quote_reason,
                   example_ok, example_reason, status
            FROM content
            WHERE canonical_key = ? AND model_prompt_ver = ?
            """,
            (canonical_key, model_prompt_ver),
        ).fetchone()
        if not row:
            return None
        return ContentResult(
            canonical_key=row[0],
            lemma=row[1],
            definition=row[2],
            example_de=row[3],
            example_en=row[4],
            word_sub_hint=row[5],
            story=row[6],
            mnemonic=row[7],
            story_source=row[8],
            quote_verified=bool(row[9]),
            quote_reason=row[10],
            example_ok=bool(row[11]),
            example_reason=row[12],
            status=row[13],
        )

    def put(self, model_prompt_ver: str, res: ContentResult) -> None:
        self._con.execute(
            """
            INSERT OR REPLACE INTO content (
                canonical_key, model_prompt_ver, lemma, definition, example_de, example_en,
                word_sub_hint, story, mnemonic, story_source, quote_verified, quote_reason,
                example_ok, example_reason, status, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                res.canonical_key,
                model_prompt_ver,
                res.lemma,
                res.definition,
                res.example_de,
                res.example_en,
                res.word_sub_hint,
                res.story,
                res.mnemonic,
                res.story_source,
                1 if res.quote_verified else 0,
                res.quote_reason,
                1 if res.example_ok else 0,
                res.example_reason,
                res.status,
                time.time(),
            ),
        )
        self._con.commit()

    def get_all_for_ver(self, model_prompt_ver: str) -> dict[str, ContentResult]:
        rows = self._con.execute(
            """
            SELECT canonical_key, lemma, definition, example_de, example_en, word_sub_hint,
                   story, mnemonic, story_source, quote_verified, quote_reason,
                   example_ok, example_reason, status
            FROM content
            WHERE model_prompt_ver = ?
            """,
            (model_prompt_ver,),
        ).fetchall()
        out: dict[str, ContentResult] = {}
        for row in rows:
            out[row[0]] = ContentResult(
                canonical_key=row[0],
                lemma=row[1],
                definition=row[2],
                example_de=row[3],
                example_en=row[4],
                word_sub_hint=row[5],
                story=row[6],
                mnemonic=row[7],
                story_source=row[8],
                quote_verified=bool(row[9]),
                quote_reason=row[10],
                example_ok=bool(row[11]),
                example_reason=row[12],
                status=row[13],
            )
        return out

    def get_disambig_hints(self, model_prompt_ver: str) -> dict[str, str]:
        rows = self._con.execute(
            "SELECT canonical_key, disambig_hint FROM disambig_hints WHERE model_prompt_ver = ?",
            (model_prompt_ver,),
        ).fetchall()
        return {r[0]: r[1] for r in rows}

    def put_disambig_hints(self, model_prompt_ver: str, hints: dict[str, str]) -> None:
        self._con.executemany(
            "INSERT OR REPLACE INTO disambig_hints (canonical_key, model_prompt_ver, disambig_hint) VALUES (?, ?, ?)",
            [(k, model_prompt_ver, v) for k, v in hints.items()],
        )
        self._con.commit()

    def prune_disambig_hints(self, model_prompt_ver: str, valid_keys: set[str]) -> int:
        rows = self._con.execute(
            "SELECT canonical_key FROM disambig_hints WHERE model_prompt_ver = ?",
            (model_prompt_ver,),
        ).fetchall()
        stale = [r[0] for r in rows if r[0] not in valid_keys]
        if stale:
            self._con.executemany(
                "DELETE FROM disambig_hints WHERE model_prompt_ver = ? AND canonical_key = ?",
                [(model_prompt_ver, k) for k in stale],
            )
            self._con.commit()
        return len(stale)


def cefr_band_for_rank(rank: int | None, position: int) -> tuple[str, int]:
    """Return (CEFR_label, max_words) for example_de."""
    r = rank if (rank is not None and rank > 0) else position
    if r <= 500:
        return "A1", 7
    if r <= 1500:
        return "A2", 10
    if r <= 3000:
        return "B1", 13
    return "B2", 16


_KEEP_GERMAN_CHARS = frozenset("äöüÄÖÜß")


def _clean_etym_text(text: str) -> str:
    """Normalize smart punctuation and strip exotic Latin/PIE macrons/diacritics while keeping German äöüß.

    Prevents llama.cpp GBNF JSON-schema samplers from looping on rare multi-byte UTF-8 codepoints
    (e.g. ū, ē, þ, h₁, “, ”) when quoting verbatim from Wiktionary etymology.
    """
    t = unicodedata.normalize("NFKC", text or "")
    t = t.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"').replace("„", '"')
    t = t.replace("–", "-").replace("—", "-").replace("…", "...")
    out: list[str] = []
    for ch in t:
        if ch in _KEEP_GERMAN_CHARS or ord(ch) < 128:
            out.append(ch)
        else:
            decomp = unicodedata.normalize("NFD", ch)
            ascii_base = "".join(c for c in decomp if ord(c) < 128)
            if ascii_base:
                out.append(ascii_base)
    return _WS_RE.sub(" ", "".join(out)).strip()


def _normalize_for_quote_check(text: str) -> str:
    return _clean_etym_text(text)


def resolve_etymology_context(item: PlannedItem, wiki: WiktionaryIndex | None) -> str:
    """Return the word's cleaned Wiktionary etymology plus 1-hop referenced base etymology when helpful."""
    parts: list[str] = []
    base_etym = (item.etymology_text or "").strip()
    if base_etym:
        parts.append(_clean_etym_text(base_etym))

    if wiki is not None:
        follow_words: list[str] = []
        m = _SEE_REF_RE.match(base_etym)
        if m:
            follow_words.append(m.group(1))
        if len(base_etym) < 40 and item.kind == "derivation" and len(item.lexical_parts) == 1:
            follow_words.append(item.lexical_parts[0]["part"])

        seen = {item.lemma.lower()}
        for fw in follow_words:
            if fw.lower() in seen:
                continue
            seen.add(fw.lower())
            entries = wiki.lookup_exact(fw, include_inflections=False) or wiki.lookup(fw, include_inflections=False)
            for e in entries:
                if e.etymology_text:
                    gloss = f" ({'; '.join(e.glosses[:2])})" if e.glosses else ""
                    parts.append(_clean_etym_text(f"Base word {fw}{gloss}: {e.etymology_text}"))
                    break

    return "\n".join(p for p in parts if p)


def verify_quote(
    story_source: str,
    wiktionary_context: str,
    story: str = "",
    *,
    kind: str = "simple",
) -> tuple[bool, str]:
    """Hardened deterministic check that story_source appears verbatim in Wiktionary context.

    Closes the empty-etymology loophole: 'simple' words with empty Wiktionary etymology
    MUST return story == "".
    """
    etym = _normalize_for_quote_check(wiktionary_context)
    src = _normalize_for_quote_check(story_source)

    if not story.strip():
        return True, "empty_story"

    if not etym:
        if kind == "simple":
            return False, "story_without_etymology_for_simple_word"
        if src:
            return False, "cited_source_when_etymology_empty"
        return True, "compound_parts_only_no_etym_text"

    if not src or len(src) < 6:
        return False, "missing_or_too_short_story_source"

    if src in etym:
        return True, "exact_match"

    if src.lower() in etym.lower():
        return True, "case_insensitive_match"

    return False, "quote_not_found_in_wiktionary"


def _candidate_forms_for_item(item: PlannedItem, wiki: WiktionaryIndex | None) -> set[str]:
    """Collect all valid exact-case surface forms for an item from morph + Wiktionary form_of."""
    forms: set[str] = {item.lemma}
    morph = item.morph or {}

    if item.pos == "noun":
        if item.lemma.endswith("e") and (
            morph.get("adjectival") or morph.get("genitive") == item.lemma + "s"
        ):
            forms.add(item.lemma + "n")
            forms.add(item.lemma + "m")
            forms.add(item.lemma + "r")
            forms.add(item.lemma + "s")
        for k in ("genitive", "plural", "definite_nom"):
            v = morph.get(k)
            if isinstance(v, str) and v:
                for tok in v.split():
                    if tok[0].isupper():
                        forms.add(tok)
    elif item.pos == "verb":
        pres = morph.get("present") or {}
        for v in pres.values():
            if isinstance(v, str) and v:
                forms.add(v)
        for k in ("preterite", "participle"):
            v = morph.get(k)
            if isinstance(v, str) and v:
                forms.add(v)
        # Also include zu-infinitive for separable verbs (aufzumachen)
        if morph.get("separable") and morph.get("sep_prefix") and morph.get("sep_stem"):
            forms.add(f"{morph['sep_prefix']}zu{morph['sep_stem']}")
    elif item.pos in {"adj", "adv", "det"}:
        for k in ("comparative", "superlative"):
            v = morph.get(k)
            if isinstance(v, str) and v:
                for tok in v.split():
                    if tok != "am":
                        forms.add(tok)
        # Regular German adjective endings (-e, -en, -er, -es, -em)
        if item.pos in {"adj", "det"} and item.lemma.islower():
            base = item.lemma[:-1] if item.lemma.endswith("e") else item.lemma
            for end in ("e", "en", "er", "es", "em"):
                forms.add(base + end)

    if wiki is not None:
        forms.update(wiki.get_forms_for_lemma(item.lemma))

    # For core articles/pronouns, include full paradigm forms
    _EXTRA_PARADIGMS: dict[str, set[str]] = {
        "der": {"der", "die", "das", "den", "dem", "des"},
        "ein": {"ein", "eine", "einen", "einem", "einer", "eines"},
        "kein": {"kein", "keine", "keinen", "keinem", "keiner", "keines"},
        "ich": {"ich", "mich", "mir", "meiner"},
        "du": {"du", "dich", "dir", "deiner"},
        "er": {"er", "ihn", "ihm", "seiner"},
        "sie": {"sie", "ihr", "ihnen", "ihrer"},
        "Sie": {"Sie", "Ihnen", "Ihrer"},
        "es": {"es", "ihm", "seiner"},
        "wir": {"wir", "uns", "unser"},
        "ihr": {"ihr", "euch", "euer", "ihre", "ihren", "ihrem", "ihrer", "ihres"},
        "mein": {"mein", "meine", "meinen", "meinem", "meiner", "meines"},
        "dein": {"dein", "deine", "deinen", "deinem", "deiner", "deines"},
        "sein": {"sein", "seine", "seinen", "seinem", "seiner", "seines"},
        "unser": {"unser", "unsere", "unseren", "unserem", "unserer"},
        "dieser": {"dieser", "diese", "dieses", "diesen", "diesem"},
        "jeder": {"jeder", "jede", "jedes", "jeden", "jedem"},
        "welcher": {"welcher", "welche", "welches", "welchen", "welchem"},
        "man": {"man", "einen", "einem"},
        "wer": {"wer", "wen", "wem", "wessen"},
    }
    if item.lemma in _EXTRA_PARADIGMS and item.pos in {"article", "pron", "det"}:
        forms.update(_EXTRA_PARADIGMS[item.lemma])

    return forms


_ALLOWED_BOLD_TAG_RE = re.compile(r"^<\s*(/?)\s*(?:b|strong)\s*>$", re.IGNORECASE)


def check_example_de_html(example_de: str) -> tuple[bool, str]:
    """Validate that ExampleDE contains only well-formed, balanced <b>/<strong> tags and no escaped tags."""
    raw = example_de or ""
    if "&lt;" in raw or "&gt;" in raw:
        return False, "escaped_html_in_example"
    depth = 0
    pos = 0
    for m in _HTML_TAG_RE.finditer(raw):
        between = raw[pos : m.start()]
        if "<" in between or ">" in between:
            return False, "stray_angle_bracket"
        tag_m = _ALLOWED_BOLD_TAG_RE.match(m.group(0))
        if not tag_m:
            return False, f"malformed_html_tag:{m.group(0)}"
        is_close = bool(tag_m.group(1))
        if is_close:
            depth -= 1
            if depth < 0:
                return False, "unbalanced_bold_tag"
        else:
            depth += 1
            if depth > 1:
                return False, "nested_bold_tag"
        pos = m.end()
    tail = raw[pos:]
    if "<" in tail or ">" in tail:
        return False, "stray_angle_bracket"
    if depth != 0:
        return False, "unclosed_bold_tag"
    return True, "ok"


def verify_example_de(
    item: PlannedItem,
    example_de: str,
    wiki: WiktionaryIndex | None,
) -> tuple[bool, str]:
    """Deterministic QA gate for ExampleDE:
    - Valid balanced <b>...</b> markup only (no malformed or unclosed HTML tags)
    - Non-empty, within CEFR max word count
    - Case-sensitive whole-word Unicode matching (allowing sentence-initial capitalization for non-nouns)
    - Discontinuous matching for separable verbs (prefix.stem)
    - Reflexive pronoun presence for reflexive verbs
    """
    html_ok, html_reason = check_example_de_html(example_de)
    if not html_ok:
        return False, html_reason
    plain = _HTML_TAG_RE.sub("", example_de or "").strip()
    if not plain:
        return False, "empty_example"
    if "\ufffd" in plain or any(ord(ch) < 32 for ch in plain):
        return False, "invalid_chars_in_example"
    # German has no standalone single-letter lowercase words (catches rare tokenizer space-drop glitches like "m cckig")
    if re.search(r"(?:^|\s)[a-zäöüß](?:\s|$)", plain):
        return False, "broken_single_letter_token"

    tokens = _WORD_TOK_RE.findall(plain)
    if not tokens:
        return False, "no_word_tokens"

    _, max_words = cefr_band_for_rank(item.freq_rank, item.position)
    if len(tokens) > max_words:
        return False, f"too_long:{len(tokens)}>{max_words}"

    morph = item.morph or {}

    # Reflexive pronoun requirement
    if item.pos == "verb" and morph.get("reflexive"):
        if not _REFLEXIVE_PRON_RE.search(plain):
            return False, "missing_reflexive_pronoun"

    # Build allowed exact tokens
    valid_forms = _candidate_forms_for_item(item, wiki)
    is_noun = item.pos == "noun"
    is_cap_pron = item.lemma == "Sie"

    # Check direct match (case-sensitive, allowing capitalization after sentence/quote boundary for lowercase non-nouns)
    token_spans = [(m.group(0), m.start()) for m in _WORD_TOK_RE.finditer(plain)]

    def is_sentence_initial(char_start: int) -> bool:
        before = plain[:char_start].rstrip()
        if not before:
            return True
        return before[-1] in '.!?„"»«:'

    def token_matches_form(tok: str, char_start: int, form: str) -> bool:
        if not form:
            return False
        if tok == form:
            return True
        if not is_noun and not is_cap_pron and form[0].islower() and is_sentence_initial(char_start):
            if tok == form[0].upper() + form[1:]:
                return True
        return False

    for tok, char_start in token_spans:
        for form in valid_forms:
            if " " in form:
                continue
            if token_matches_form(tok, char_start, form):
                return True, "exact_or_inflected_match"

    # Discontinuous matching for separable verbs (e.g. "Ich mache das Fenster auf.")
    if item.pos == "verb" and morph.get("separable"):
        prefix = (morph.get("sep_prefix") or "").strip()
        stem = (morph.get("sep_stem") or "").strip()
        if prefix and stem:
            stem_forms: set[str] = {stem}
            # Collect finite stem tokens from present/preterite (e.g. "macht auf" -> "macht")
            for v in (morph.get("present") or {}).values():
                if isinstance(v, str) and " " in v:
                    stem_forms.add(v.split()[0])
            pret = morph.get("preterite") or ""
            if " " in pret:
                stem_forms.add(pret.split()[0])
            if wiki is not None:
                stem_forms.update(wiki.get_forms_for_lemma(stem))

            # Find finite stem token followed later by standalone prefix token
            stem_positions = [
                i
                for i, (tok, cstart) in enumerate(token_spans)
                if any(token_matches_form(tok, cstart, sf) for sf in stem_forms)
            ]
            prefix_positions = [
                i for i, (tok, _) in enumerate(token_spans) if tok == prefix or tok.lower() == prefix.lower()
            ]
            if stem_positions and prefix_positions:
                if any(pp > sp for sp in stem_positions for pp in prefix_positions):
                    return True, "separable_discontinuous_match"

    # Also allow separable adverbial prefixes fused into an infinitive/participle when explicitly bolded
    # (e.g. "<b>auseinander</b>nehmen" for lemma "auseinander")
    if item.pos == "adv" and len(item.lemma) >= 6 and item.lemma.islower():
        cap_lemma = item.lemma[0].upper() + item.lemma[1:]
        if re.search(rf"<b>(?:{re.escape(item.lemma)}|{re.escape(cap_lemma)})</b>[a-zäöüß]+", example_de or ""):
            return True, "adverb_prefix_compound_match"

    # Also check multi-word forms (e.g. "am besten" / sentence-initial "Am besten")
    for form in valid_forms:
        if " " in form:
            if re.search(rf"\b{re.escape(form)}\b", plain):
                return True, "multiword_form_match"
            if not is_noun and not is_cap_pron and form[0].islower():
                cap_form = form[0].upper() + form[1:]
                m_cap = re.search(rf"\b{re.escape(cap_form)}\b", plain)
                if m_cap and is_sentence_initial(m_cap.start()):
                    return True, "multiword_form_match"

    return False, f"target_not_found:{item.lemma}"


def build_content_user_prompt(
    item: PlannedItem,
    etym_context: str,
    wiki: WiktionaryIndex | None,
) -> str:
    cefr, max_words = cefr_band_for_rank(item.freq_rank, item.position)
    lines = [
        f"Word: {item.display_word} (lemma: {item.lemma})",
        f"POS: {item.pos}" + (f" ({item.disambiguator})" if item.disambiguator else ""),
        f"CEFR Band: {cefr} (STRICT MAX {max_words} words in example_de!)",
    ]
    if item.word_sub:
        lines.append(f"Morphology subtitle: {item.word_sub}")
    if item.ipa:
        lines.append(f"IPA: /{item.ipa}/")
    if item.morph.get("separable"):
        lines.append(
            f"Separable verb: YES ({item.morph.get('sep_prefix', '')}·{item.morph.get('sep_stem', '')})"
        )
    elif item.pos == "verb":
        lines.append("Separable verb: NO (inseparable)")
    if item.morph.get("reflexive"):
        lines.append("Reflexive: YES (must use mich/mir/dich/dir/sich/uns/euch in example_de)")
    if item.glosses:
        lines.append(f"Wiktionary glosses: {'; '.join(item.glosses[:5])}")
    lines.append(f"Kind: {item.kind}")

    parts_desc: list[str] = []
    for p in item.lexical_parts:
        pt = p.get("part", "")
        pg = p.get("part_gloss", "")
        if not pg and wiki is not None and pt:
            es = wiki.lookup_exact(pt, include_inflections=False)
            if es and es[0].glosses:
                pg = es[0].glosses[0]
        parts_desc.append(f"{pt} ({pg})" if pg else pt)
    for aff in item.bound_affixes:
        parts_desc.append(f"{aff} [affix]")
    if parts_desc:
        lines.append(f"Parts: {' + '.join(parts_desc)}")
    if item.linking:
        lines.append(f"Linking letters: {', '.join(item.linking)}")

    lines.append(
        f"Wiktionary etymology:\n{etym_context if etym_context else '(none available)'}"
    )
    return "\n".join(lines)


def _parse_json_obj(content: str) -> dict[str, Any]:
    text = (content or "").strip()
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        text = text[start : end + 1]
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("Expected JSON object")
    return data


def _is_transport_error(exc: Exception) -> bool:
    if isinstance(
        exc,
        (
            httpx.ConnectError,
            httpx.ReadTimeout,
            httpx.WriteTimeout,
            httpx.ConnectTimeout,
            httpx.RemoteProtocolError,
            httpx.PoolTimeout,
        ),
    ):
        return True
    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code >= 500:
        return True
    return False


class LLMRunner:
    """Single reused httpx.Client with exponential backoff, /v1/models health wait, and clean abort."""

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:1234/v1",
        model: str = "gemma-4-31b-it",
        api_key: str | None = None,
        timeout: float = 120.0,
        max_consecutive_transport_failures: int = 5,
        disable_thinking_mode: str = "auto",  # auto | chat_template_kwargs | reasoning_effort | none
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.max_consecutive_transport_failures = max_consecutive_transport_failures
        self.disable_thinking_mode = disable_thinking_mode
        self._consecutive_transport_failures = 0
        self._state_lock = threading.Lock()

        token = api_key or os.environ.get("LM_API_TOKEN") or os.environ.get("OPENAI_API_KEY") or ""
        self._headers = {"Content-Type": "application/json"}
        if token:
            self._headers["Authorization"] = f"Bearer {token}"
        self._client = httpx.Client(
            timeout=timeout,
            limits=httpx.Limits(max_connections=16, max_keepalive_connections=8),
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> LLMRunner:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def wait_for_health(self, max_wait_s: float = 45.0) -> bool:
        """Poll /v1/models with exponential backoff until the server responds 200."""
        deadline = time.time() + max_wait_s
        delay = 1.0
        while time.time() < deadline:
            try:
                r = self._client.get(f"{self.base_url}/models", headers=self._headers, timeout=5.0)
                if r.status_code == 200:
                    return True
            except Exception:
                pass
            time.sleep(min(delay, max(0.5, deadline - time.time())))
            delay = min(delay * 2.0, 10.0)
        return False

    def chat_json(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 450,
        response_format: dict[str, Any] | None = None,
    ) -> str:
        """Execute one chat completion call with transport retry/backoff (NEVER swallowed into cache)."""
        payload: dict[str, Any] = {
            "model": self.model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "messages": messages,
        }
        if response_format is not None:
            payload["response_format"] = response_format

        # Explicitly disable thinking/reasoning mode on LM Studio models
        with self._state_lock:
            thinking_mode = self.disable_thinking_mode
        if thinking_mode == "chat_template_kwargs":
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        elif thinking_mode == "reasoning_effort":
            payload["reasoning_effort"] = "none"
        elif thinking_mode == "auto":
            # LM Studio accepts chat_template_kwargs={"enable_thinking": False} on Gemma/Qwen
            # and reasoning_effort="none" on reasoning-capable endpoints; send chat_template_kwargs
            # and gracefully fall back if 400.
            payload["chat_template_kwargs"] = {"enable_thinking": False}

        url = f"{self.base_url}/chat/completions"

        for transport_attempt in range(3):
            try:
                resp = self._client.post(url, headers=self._headers, json=payload)
                if resp.status_code == 400 and "chat_template_kwargs" in payload:
                    # Fallback if a backend rejects chat_template_kwargs
                    payload.pop("chat_template_kwargs", None)
                    with self._state_lock:
                        self.disable_thinking_mode = "none"
                    resp = self._client.post(url, headers=self._headers, json=payload)
                resp.raise_for_status()
                with self._state_lock:
                    self._consecutive_transport_failures = 0
                data = resp.json()
                return str(data["choices"][0]["message"]["content"] or "")
            except Exception as exc:
                if _is_transport_error(exc):
                    with self._state_lock:
                        self._consecutive_transport_failures += 1
                        consec = self._consecutive_transport_failures
                    if consec >= self.max_consecutive_transport_failures:
                        raise TransportAbortError(
                            f"Aborted after {consec} consecutive transport failures: {exc}"
                        ) from exc
                    if transport_attempt < 2:
                        time.sleep(2.0 * (transport_attempt + 1))
                        self.wait_for_health(max_wait_s=30.0)
                        continue
                    raise TransportAbortError(
                        f"Exhausted 3 transport retries for {self.model}: {exc}"
                    ) from exc
                raise
        raise TransportAbortError("Exhausted transport retries")


def generate_item_content(
    item: PlannedItem,
    runner: LLMRunner,
    wiki: WiktionaryIndex | None,
) -> ContentResult:
    """Generate and QA-verify all content fields for a single PlannedItem."""
    etym_context = resolve_etymology_context(item, wiki)
    user_msg = build_content_user_prompt(item, etym_context, wiki)
    messages: list[dict[str, str]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_msg},
    ]

    best_valid_core: dict[str, str] | None = None
    last_parsed: dict[str, str] = {
        "definition": "",
        "example_de": "",
        "example_en": "",
        "word_sub_hint": "",
        "story": "",
        "mnemonic": "",
        "story_source": "",
    }
    ex_ok, ex_reason = False, "not_run"
    q_ok, q_reason = False, "not_run"

    for attempt in range(3):
        # On attempt 2 (final retry), omit GBNF response_format schema to avoid rare llama.cpp UTF-8 loops on ü/ä/ö
        raw_content = runner.chat_json(
            messages,
            temperature=0.2 if attempt == 0 else 0.15,
            max_tokens=500,
            response_format=_RESPONSE_SCHEMA if attempt < 2 else None,
        )
        try:
            data = _parse_json_obj(raw_content)
            parsed = {
                "definition": str(data.get("definition", "")).strip(),
                "example_de": str(data.get("example_de", "")).strip(),
                "example_en": str(data.get("example_en", "")).strip(),
                "word_sub_hint": str(data.get("word_sub_hint", "")).strip(),
                "story": str(data.get("story", "")).strip(),
                "mnemonic": str(data.get("mnemonic", "")).strip(),
                "story_source": str(data.get("story_source", "")).strip(),
            }
        except Exception as exc:
            if attempt < 2:
                messages.append({"role": "assistant", "content": raw_content[:600]})
                messages.append(
                    {
                        "role": "user",
                        "content": f"Your reply was not valid JSON ({type(exc).__name__}). Return ONLY valid JSON with all 7 required string keys.",
                    }
                )
                continue
            if best_valid_core is not None:
                q_reason = f"json_error:{type(exc).__name__}"
                break
            return ContentResult(
                canonical_key=item.canonical_key,
                lemma=item.lemma,
                definition="; ".join(item.glosses[:2]) if item.glosses else item.lemma,
                example_de="",
                example_en="",
                word_sub_hint="",
                story="",
                mnemonic="",
                story_source="",
                quote_verified=False,
                quote_reason=f"json_error:{type(exc).__name__}",
                example_ok=False,
                example_reason="json_error",
                status="invalid",
            )

        last_parsed = parsed
        def_ok = bool(parsed["definition"]) and bool(parsed["example_en"])
        ex_ok, ex_reason = verify_example_de(item, parsed["example_de"], wiki)
        q_ok, q_reason = verify_quote(
            parsed["story_source"], etym_context, story=parsed["story"], kind=item.kind
        )

        # Preserve valid definition/example as soon as they pass!
        if def_ok and ex_ok and best_valid_core is None:
            best_valid_core = {
                "definition": parsed["definition"],
                "example_de": parsed["example_de"],
                "example_en": parsed["example_en"],
                "word_sub_hint": parsed["word_sub_hint"],
                "mnemonic": parsed["mnemonic"],
            }

        if def_ok and ex_ok and q_ok:
            return ContentResult(
                canonical_key=item.canonical_key,
                lemma=item.lemma,
                definition=parsed["definition"],
                example_de=parsed["example_de"],
                example_en=parsed["example_en"],
                word_sub_hint=_clean_word_sub_hint(parsed["word_sub_hint"]),
                story=parsed["story"],
                mnemonic=parsed["mnemonic"],
                story_source=parsed["story_source"],
                quote_verified=True,
                quote_reason=q_reason,
                example_ok=True,
                example_reason=ex_reason,
                status="ok",
            )

        # Build targeted retry feedback
        if attempt < 2:
            issues: list[str] = []
            if not def_ok:
                issues.append("definition and example_en must both be non-empty.")
            if not ex_ok:
                _, max_w = cefr_band_for_rank(item.freq_rank, item.position)
                if ex_reason.startswith("too_long"):
                    issues.append(
                        f"example_de failed length check ({ex_reason}). Rewrite a shorter German sentence with AT MOST {max_w} words."
                    )
                elif ex_reason == "missing_reflexive_pronoun":
                    issues.append(
                        "example_de is missing a reflexive pronoun (mich/dich/sich/uns/euch). Include it."
                    )
                else:
                    issues.append(
                        f"example_de did not contain the target word {item.lemma!r} in valid German form ({ex_reason}). "
                        f"Use {item.display_word!r} naturally in example_de and wrap it in <b>...</b>."
                    )
            if not q_ok:
                if q_reason == "story_without_etymology_for_simple_word":
                    issues.append(
                        'Wiktionary etymology is empty and this is a simple word: you MUST set both "story" and "story_source" to "".'
                    )
                else:
                    issues.append(
                        f"story_source failed verbatim quote verification ({q_reason}). "
                        "Either copy ONE exact, contiguous substring (>= 8 chars, NO ellipses) verbatim from the Wiktionary etymology above into story_source, "
                        'OR set both "story" and "story_source" to "".'
                    )
            messages.append({"role": "assistant", "content": raw_content})
            messages.append(
                {
                    "role": "user",
                    "content": "Fix these QA issues and return ONLY valid JSON:\n- " + "\n- ".join(issues),
                }
            )

    # After 3 attempts: if definition & example passed, keep them and blank unverified story!
    if best_valid_core is not None:
        return ContentResult(
            canonical_key=item.canonical_key,
            lemma=item.lemma,
            definition=best_valid_core["definition"],
            example_de=best_valid_core["example_de"],
            example_en=best_valid_core["example_en"],
            word_sub_hint=_clean_word_sub_hint(best_valid_core["word_sub_hint"]),
            story="",
            mnemonic=best_valid_core["mnemonic"],
            story_source="",
            quote_verified=False,
            quote_reason=q_reason,
            example_ok=True,
            example_reason="preserved_valid_core",
            status="quote_fail",
        )

    # Fallback if example_de still failed after 3 attempts
    return ContentResult(
        canonical_key=item.canonical_key,
        lemma=item.lemma,
        definition=last_parsed["definition"] or ("; ".join(item.glosses[:2]) if item.glosses else item.lemma),
        example_de=last_parsed["example_de"],
        example_en=last_parsed["example_en"],
        word_sub_hint=_clean_word_sub_hint(last_parsed["word_sub_hint"]),
        story=last_parsed["story"] if q_ok else "",
        mnemonic=last_parsed["mnemonic"],
        story_source=last_parsed["story_source"] if q_ok else "",
        quote_verified=q_ok,
        quote_reason=q_reason,
        example_ok=ex_ok,
        example_reason=ex_reason,
        status="invalid",
    )


def _clean_word_sub_hint(hint: str) -> str:
    h = (hint or "").strip()
    if len(h) > 36:
        return ""
    if h.lower() in {"none", "n/a", "-", "—"}:
        return ""
    return h


def normalize_primary_gloss(definition: str, pos: str = "") -> str:
    """Normalize primary English gloss for synonym-collision clustering."""
    s = _PAREN_RE.sub("", definition or "").strip().lower()
    # Take first sense before comma or semicolon
    s = re.split(r"[,;/]", s, maxsplit=1)[0].strip()
    if pos == "verb" and s.startswith("to "):
        s = s[3:].strip()
    if pos == "noun":
        s = re.sub(r"^(?:a|an|the)\s+", "", s).strip()
    s = re.sub(r"[^a-z0-9\s\-]", "", s).strip()
    return _WS_RE.sub(" ", s)


def find_synonym_clusters(
    items: list[PlannedItem],
    contents: dict[str, ContentResult],
) -> dict[str, list[PlannedItem]]:
    """Group testable items by normalized primary English gloss; return clusters with >= 2 German words."""
    by_gloss: dict[str, list[PlannedItem]] = {}
    for it in items:
        if not it.make_prod:
            continue
        res = contents.get(it.canonical_key)
        if not res or not res.definition:
            continue
        key = normalize_primary_gloss(res.definition, it.pos)
        if not key or len(key) < 2:
            continue
        by_gloss.setdefault(key, []).append(it)

    clusters: dict[str, list[PlannedItem]] = {}
    for gloss, group in by_gloss.items():
        if len(group) >= 2:
            clusters[gloss] = group
    return clusters


def _deterministic_disambig_hint(target: PlannedItem, peers: list[PlannedItem]) -> str:
    """Fallback deterministic disambiguation hint without leaking gender or target lemma."""
    others = [p.lemma for p in peers if p.canonical_key != target.canonical_key and p.lemma != target.lemma]
    others = list(dict.fromkeys(others))[:3]
    # Note: NEVER leak noun gender on EN->DE front! Only show gender-free POS or sep/insep nuance.
    nuance = ""
    if target.pos == "verb" and target.morph.get("separable"):
        nuance = "separable verb"
    elif target.pos == "verb":
        nuance = "verb"
    elif target.pos != "noun":
        nuance = target.pos
    if others:
        not_str = f"not: {', '.join(others)}"
        return f"{nuance} · {not_str}" if nuance else not_str
    return nuance


def generate_disambig_hints(
    items: list[PlannedItem],
    contents: dict[str, ContentResult],
    cache: ContentCache,
    model_prompt_ver: str,
    runner: LLMRunner | None = None,
    *,
    use_llm: bool = True,
    concurrency: int = 4,
) -> dict[str, str]:
    """Generate and cache DisambigHint for every synonym cluster with >= 2 German words."""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    existing = cache.get_disambig_hints(model_prompt_ver)
    clusters = find_synonym_clusters(items, contents)
    pending_clusters = [
        (gloss, group)
        for gloss, group in sorted(clusters.items())
        if not all(it.canonical_key in existing for it in group)
    ]
    if not pending_clusters:
        return existing

    def solve_cluster(gloss: str, group: list[PlannedItem]) -> dict[str, str]:
        llm_map: dict[str, str] = {}
        if use_llm and runner is not None and len(group) <= 8:
            lines = [f"Shared English gloss: {gloss!r}", "German entries:"]
            props: dict[str, Any] = {}
            req_keys: list[str] = []
            for it in group:
                res = contents[it.canonical_key]
                pos_safe = "noun" if it.pos == "noun" else it.pos
                sep_tag = " (separable)" if it.morph.get("separable") else ""
                lines.append(
                    f"- {it.canonical_key} | word={it.lemma} | pos={pos_safe}{sep_tag} | def={res.definition}"
                )
                props[it.canonical_key] = {"type": "string"}
                req_keys.append(it.canonical_key)
            disambig_schema = {
                "type": "json_schema",
                "json_schema": {
                    "name": "disambig_hints",
                    "strict": True,
                    "schema": {
                        "type": "object",
                        "properties": props,
                        "required": req_keys,
                        "additionalProperties": False,
                    },
                },
            }
            messages = [
                {"role": "system", "content": _DISAMBIG_SYSTEM_PROMPT},
                {"role": "user", "content": "\n".join(lines)},
            ]
            try:
                raw = runner.chat_json(
                    messages, temperature=0.15, max_tokens=320, response_format=disambig_schema
                )
                parsed = _parse_json_obj(raw)
                for it in group:
                    h = str(parsed.get(it.canonical_key, "")).strip()
                    target_word_re = re.compile(rf"\b{re.escape(it.lemma)}\b", re.IGNORECASE)
                    gender_leak = it.pos == "noun" and bool(
                        re.search(r"\b(?:masc|fem|neut|masculine|feminine|neuter|der|die|das)\b", h, re.IGNORECASE)
                    )
                    if h and len(h) <= 60 and not target_word_re.search(h) and not gender_leak:
                        llm_map[it.canonical_key] = h
            except TransportAbortError:
                raise
            except Exception:
                pass

        out: dict[str, str] = {}
        for it in group:
            out[it.canonical_key] = llm_map.get(it.canonical_key) or _deterministic_disambig_hint(it, group)
        return out

    new_hints: dict[str, str] = {}
    workers = max(1, min(concurrency, len(pending_clusters))) if (use_llm and runner is not None) else 1
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(solve_cluster, g, grp) for g, grp in pending_clusters]
        done = 0
        for fut in as_completed(futs):
            res_map = fut.result()
            new_hints.update(res_map)
            existing.update(res_map)
            done += 1
            if done % 50 == 0 or done == len(pending_clusters):
                cache.put_disambig_hints(model_prompt_ver, new_hints)
                new_hints.clear()
                print(f"  [disambig {done:>4}/{len(pending_clusters)} clusters]", flush=True)

    if new_hints:
        cache.put_disambig_hints(model_prompt_ver, new_hints)

    active_cluster_keys = {it.canonical_key for grp in clusters.values() for it in grp}
    cache.prune_disambig_hints(model_prompt_ver, active_cluster_keys)
    return {k: v for k, v in existing.items() if k in active_cluster_keys}
