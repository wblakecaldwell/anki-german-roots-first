"""Zero-slack end-to-end release verifier for the clean-room German 5,000 .apkg and Card Source YAML."""

from __future__ import annotations

import html
import json
import re
import sqlite3
import subprocess
import tempfile
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from anki_german.enrich import (
    _GRAM_GENDER_RE as _NOUN_GENDER_LEAK_RE,
)
from anki_german.enrich import (
    _POLITICIAN_PARTY_RE,
    _SEE_REF_RE,
    _clean_etym_text,
)
from anki_german.export_apkg import (
    MODEL_FIELDS,
    compute_prerequisite_for_map,
    resolve_card_audio_filename,
)
from anki_german.mnemonics import (
    check_gender_article_consistency,
    check_no_fabricated_etymology,
)
from anki_german.store import (
    DEFAULT_CARDS_DIR,
    DEFAULT_ORDER_PATH,
    Card,
    DeckOrder,
    OrderEntry,
    StoreError,
    build_effective_edges,
    load_cards,
    load_order,
    validate_cards_dir,
    validate_order,
)
from anki_german.wiktionary import WiktionaryIndex

_SOUND_TAG_RE = re.compile(r"\[sound:([^\]]+)\]")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_ALLOWED_BOLD_TAG_RE = re.compile(r"^<\s*(/?)\s*b\s*>$", re.IGNORECASE)
_BOLD_SPAN_RE = re.compile(r"<b>(.*?)</b>", re.IGNORECASE | re.DOTALL)
_PARTIAL_BOLD_RE = re.compile(r"[A-Za-zÄÖÜäöüß]<b>|</b>[A-Za-zÄÖÜäöüß]", re.IGNORECASE)
_SPLIT_BOLD_RE = re.compile(r"</b><b>", re.IGNORECASE)
_WORD_TOK_RE = re.compile(r"[A-Za-zÄÖÜäöüß]+")
_SINGLE_LOWER_TOK_RE = re.compile(r"(?:^|\s)[a-zäöüß](?:\s|$)")
_REFLEXIVE_PRONS = frozenset({"sich", "mich", "mir", "dich", "dir", "uns", "euch"})
_CORREL_CONJ_PARTNERS: dict[str, frozenset[str]] = {
    "sowohl": frozenset({"als auch", "als", "auch"}),
    "weder": frozenset({"noch"}),
    "entweder": frozenset({"oder"}),
}

_STALE_REPO_SLUG = "wblakecaldwell/" + "anki-german"
_STALE_REPO_URL_RE = re.compile(rf"{re.escape(_STALE_REPO_SLUG)}(?![-/]roots-first)\b")
_PROTOTYPE_CSS_RE = re.compile(
    r"(?:\.(?:conj-table|conj-extra|pronoun|form)\b|class=[\"'][^\"']*\b(?:conj-table|conj-extra|pronoun|form)\b)"
)
_CEFR_TAG_RE = re.compile(r"^cefr-(?:a1|a2|b1|b2)$")

_REQUIRED_ATTRIBUTION_SNIPPETS: tuple[str, ...] = (
    "English Wiktionary",
    "Kaikki.org",
    "wordfreq",
    "SUBTLEX-DE",
    "OpenSubtitles",
    "Google Books Ngrams",
    "http://books.google.com/ngrams",
    "Leipzig Corpora Collection",
    "Qwen3-TTS",
    "gemma-4-31b-it",
)

# Unambiguous British/Commonwealth spellings (F01) — excludes F02b US-acceptable variants.
_UK_SPELLING_RE = re.compile(
    r"\b(?:"
    r"flavour\w*|colour\w*|honour\w*|dishonour\w*|humour\w*|odour\w*|labour\w*|"
    r"neighbour\w*|behaviour\w*|favour\w*|defence\w*|offence\w*|"
    r"litres?|metres?|centres?|theatres?|storeys?|tyres?|cosy|"
    r"catalogues?|programmes?|grey(?:er|est|-haired)?|cancelled|cancelling|"
    r"travellers?|travelling|travelled|combatting|judgements?|sabres?|fibres?|"
    r"per\s+cent"
    r")\b",
    re.IGNORECASE,
)

# Clear British/Commonwealth idioms (F02a) — excludes F02b (cinema, autumn, towards, tram, pub, etc.).
_UK_IDIOM_RE = re.compile(
    r"\b(?:"
    r"grammar\s+school|petrol|lorry|lorries|bloke|motorway|trousers|rubbish|"
    r"fancy\s+a\b|high\s+street|mobile\s+phone|full\s+stop"
    r")\b",
    re.IGNORECASE,
)

# Classroom-Safe (PG) clear violations (F03a / REQ-CARD-05) — excludes F03b neutral historical/news words.
_PG_ENGLISH_RE = re.compile(
    r"\b(?:"
    r"bullshit|fuck\w*|shit\w*|bitch\w*|asshole|cock|penis|"
    r"sexual\s+intercourse|having\s+sex|rape[ds]?|raping|suicide|shot\s+\w+\s+dead"
    r")\b",
    re.IGNORECASE,
)
_PG_GERMAN_RE = re.compile(
    r"\b(?:Selbstmord|Vergewaltigung|vergewaltig\w*|Scheiße|Arschloch|Fick\w*)\b",
    re.IGNORECASE,
)

# Unambiguous Swiss `ss` spellings where Bundesdeutsch requires `ß` (F04).
_SWISS_SS_RE = re.compile(
    r"\b(?:"
    r"ausser(?:dem|halb|gewöhnlich\w*|ordentlich\w*)?|"
    r"gr[öo]ss(?:e|en|er|es|te|ten|ter|tes|ere|eren|erer|eres)|"
    r"strass(?:e|en)|heiss(?:t|en|e|er|es)|weiss(?:t|e|en|er|es)|"
    r"schliess(?:t|en|e|lich)|geniess(?:t|en)|fussball|spass|draussen"
    r")\b",
    re.IGNORECASE,
)

# Lowercase language adjectives used ungrammatically as noun objects (F05).
_LOWER_LANG_OBJ_RE = re.compile(
    r"\b(?:lerne|lernst|lernt|lernen|spreche|sprichst|spricht|sprechen|"
    r"verstehe|verstehst|versteht|verstehen)\b[^.!?]{0,25}"
    r"\b(deutsch|englisch|russisch|französisch|spanisch|chinesisch|japanisch|polnisch|arabisch|italienisch)\b"
    r"(?=\s*[.!?,;]|$)"
)

# Story hygiene regexes (F11 / REQ-CARD-11).
_STORY_MARKDOWN_RE = re.compile(
    r"(?:\*\*[^*]+\*\*|\*[^*\s][^*]*\*|__[^_]+__|_[^_\s][^_]*_)"
)
_STORY_JARGON_RE = re.compile(
    r"(?:\bProto-Indo-European\b|\bProto-Germanic\b|\bPIE\b|"
    r"\bOld\s+English\b|\bOld\s+High\s+German\b|\bMiddle\s+High\s+German\b|\bMiddle\s+Low\s+German\b|"
    r"\*[a-zäöüßþðōāēīū]{2,})",
    re.IGNORECASE,
)

# Raw Wiktionary template syntax in PartsHTML (F12 / REQ-CARD-12).
_RAW_WIKT_PART_RE = re.compile(
    r"(?:\b(?:grc|la|fr|en|gmh|goh|nl|it|es):|[āēīōūĀĒĪŌŪ]|/|^[a-z]+-\s+-[a-z]+$)"
)

# PartsHTML cell extractors
_PART_CELL_RE = re.compile(
    r'<div class="part-cell">\s*<div class="part-word">(.*?)</div>\s*'
    r'<div class="part-gloss mono">(.*?)</div>\s*</div>',
    re.DOTALL,
)

# DisambigHint hygiene regexes (F15, F16 / REQ-CARD-15)
_BARE_POS_HINTS = frozenset(
    {
        "noun",
        "verb",
        "adj",
        "adj.",
        "adjective",
        "adv",
        "adv.",
        "adverb",
        "prep",
        "prep.",
        "preposition",
        "conj",
        "conj.",
        "conjunction",
        "pron",
        "pron.",
        "pronoun",
        "article",
        "det",
        "determiner",
        "num",
        "numeral",
        "particle",
        "interjection",
    }
)
_REDUNDANT_EMBEDDED_POS_RE = re.compile(
    r"(?:\((?:noun|verb|adj\.?|adjective|adv\.?|adverb|prep\.?|conj\.?|pron\.?)\)|"
    r"^(?:noun|verb|adjective|adverb)\s*[·:;,-])",
    re.IGNORECASE,
)
_ENGLISH_COGNATE_ALLOWLIST: dict[str, frozenset[str]] = {
    "auto": frozenset({"automobile", "automatic", "automotive"}),
    "fest": frozenset({"festival", "festive"}),
    "real": frozenset({"realistic", "reality", "realize"}),
}

_SEPARABLE_PREFIXES = frozenset(
    {
        "ab",
        "an",
        "auf",
        "aus",
        "bei",
        "ein",
        "fest",
        "fort",
        "heim",
        "her",
        "hin",
        "los",
        "mit",
        "nach",
        "nieder",
        "statt",
        "teil",
        "um",
        "vor",
        "weg",
        "weiter",
        "wieder",
        "zu",
        "zurück",
        "zusammen",
    }
)
_KNOWN_DETACHED_COMPOUNDS = frozenset(
    {
        "einwickeln",
        "wiedererkennen",
        "anlocken",
        "anlügen",
        "aufreihen",
        "aufhäufen",
        "vorbereiten",
        "ausbreiten",
        "umkehren",
        "einengen",
    }
)

_VOID_HTML_TAGS = frozenset({"br", "hr", "img", "meta", "link", "input"})
_NON_ADJ_VERBS = frozenset(
    {
        "ist",
        "sind",
        "war",
        "waren",
        "wird",
        "werden",
        "wurde",
        "wurden",
        "hat",
        "haben",
        "hatte",
        "hatten",
        "kann",
        "können",
        "muss",
        "müssen",
        "soll",
        "sollen",
        "will",
        "wollen",
        "darf",
        "dürfen",
        "mag",
        "mögen",
        "heißt",
        "heißen",
        "bleibt",
        "bleiben",
        "bisschen",
        "paar",
        "wenig",
    }
)
_TAG_PARSE_RE = re.compile(r"<(/?)([a-zA-Z][a-zA-Z0-9-]*)(?:\s[^<>]*?)?(/?)>")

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
    "unser": {"unser", "unsere", "unseren", "unserem", "unserer", "unseres"},
    "dieser": {"dieser", "diese", "dieses", "diesen", "diesem"},
    "jeder": {"jeder", "jede", "jedes", "jeden", "jedem"},
    "welcher": {"welcher", "welche", "welches", "welchen", "welchem"},
    "man": {"man", "einen", "einem"},
    "wer": {"wer", "wen", "wem", "wessen"},
}


@dataclass
class VerificationReport:
    passed: bool
    stats: dict[str, Any] = field(default_factory=dict)
    failures: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _cefr_max_words(freq_rank: int | None, position: int) -> int:
    rank = freq_rank if freq_rank is not None else position
    if rank <= 500:
        return 7
    if rank <= 1500:
        return 10
    if rank <= 3000:
        return 13
    return 16


def _check_balanced_html(fragment: str) -> tuple[bool, str]:
    """Check arbitrary rendered HTML fragment (`PartsHTML`/`Conjugation`) for balanced tags."""
    if not fragment:
        return True, "ok"
    stack: list[str] = []
    pos = 0
    for m in _TAG_PARSE_RE.finditer(fragment):
        between = fragment[pos : m.start()]
        if "<" in between or ">" in between:
            return False, "stray_angle_bracket"
        is_close = bool(m.group(1))
        tag = m.group(2).lower()
        self_closing = bool(m.group(3)) or tag in _VOID_HTML_TAGS
        if is_close:
            if not stack or stack[-1] != tag:
                return False, f"mismatched_closing_tag:</{tag}>"
            stack.pop()
        elif not self_closing:
            stack.append(tag)
        pos = m.end()
    tail = fragment[pos:]
    if "<" in tail or ">" in tail:
        return False, "stray_angle_bracket"
    if stack:
        return False, f"unclosed_tag:<{stack[-1]}>"
    return True, "ok"


def _check_example_de_html(raw: str) -> tuple[bool, str]:
    """Validate raw ExampleDE HTML allows only well-formed, non-nested `<b>...</b>` tags."""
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
            return False, f"disallowed_html_tag:{m.group(0)}"
        if tag_m.group(1):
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


def _candidate_forms_for_card(card: Card, wiki: WiktionaryIndex | None) -> set[str]:
    """Collect valid exact-case surface forms for `card` from morphology + optional Wiktionary."""
    forms: set[str] = {card.lemma}
    morph = card.morphology or {}

    if card.pos == "noun":
        if morph.get("adjectival") or morph.get("genitive") == card.lemma + "s":
            adj_base: str | None = None
            if card.lemma.endswith(("er", "es", "en")) and len(card.lemma) >= 4:
                adj_base = card.lemma[:-1]
            elif card.lemma.endswith("e") and len(card.lemma) >= 3:
                adj_base = card.lemma
            if adj_base is not None:
                forms.update(
                    {
                        adj_base,
                        adj_base + "n",
                        adj_base + "m",
                        adj_base + "r",
                        adj_base + "s",
                    }
                )
        for k in ("genitive", "plural", "definite_nom"):
            v = morph.get(k)
            if isinstance(v, str) and v:
                for tok in v.split():
                    if tok and tok[0].isupper():
                        forms.add(tok)
    elif card.pos == "verb":
        pres = morph.get("present") or {}
        if isinstance(pres, Mapping):
            for v in pres.values():
                if isinstance(v, str) and v:
                    forms.add(v)
                    if " " in v:
                        forms.add(v.split()[0])
        for k in ("preterite", "participle"):
            v = morph.get(k)
            if isinstance(v, str) and v:
                forms.add(v)
                if " " in v:
                    forms.add(v.split()[0])
        if morph.get("separable") and morph.get("sep_prefix") and morph.get("sep_stem"):
            forms.add(f"{morph['sep_prefix']}zu{morph['sep_stem']}")
    elif card.pos in {"adj", "adv", "det"}:
        for k in ("comparative", "superlative"):
            v = morph.get(k)
            if isinstance(v, str) and v:
                for tok in v.split():
                    if tok != "am":
                        forms.add(tok)
        if card.pos in {"adj", "det"} and card.lemma.islower():
            base = card.lemma.removesuffix("e")
            for end in ("e", "en", "er", "es", "em"):
                forms.add(base + end)

    if wiki is not None:
        forms.update(wiki.get_forms_for_lemma(card.lemma))
        if card.pos == "verb" and morph.get("separable") and morph.get("sep_stem"):
            forms.update(wiki.get_forms_for_lemma(str(morph["sep_stem"])))

    if card.lemma in _EXTRA_PARADIGMS and card.pos in {"article", "pron", "det"}:
        forms.update(_EXTRA_PARADIGMS[card.lemma])

    return forms


def _matches_form(
    tok: str,
    forms: set[str],
    *,
    allow_cap: bool,
) -> bool:
    if tok in forms:
        return True
    if allow_cap and tok and tok[0].isupper():
        low_first = tok[0].lower() + tok[1:]
        if low_first in forms:
            return True
    return False


def _verify_example_de(
    card: Card,
    entry: OrderEntry,
    position: int,
    raw_ex_de: str,
    wiki: WiktionaryIndex | None,
) -> list[str]:
    """Zero-slack deterministic verification of rendered `ExampleDE` (REQ-CARD-06..08, F04..F07, F19.3)."""
    key = card.canonical_key
    errors: list[str] = []

    html_ok, html_reason = _check_example_de_html(raw_ex_de)
    if not html_ok:
        return [f"{key}: ExampleDE malformed HTML ({html_reason})"]

    # F19.3: Unescape HTML entities AFTER validating raw HTML tags
    unescaped = html.unescape(raw_ex_de).strip()
    if "\ufffd" in unescaped or any(ord(ch) < 32 or ord(ch) == 127 for ch in unescaped):
        errors.append(f"{key}: ExampleDE contains invalid or control characters")

    plain = _HTML_TAG_RE.sub("", unescaped).strip()
    if not plain:
        return [f"{key}: ExampleDE is empty"]

    if _SINGLE_LOWER_TOK_RE.search(plain):
        errors.append(f"{key}: ExampleDE has broken single-letter lowercase token")

    tokens = _WORD_TOK_RE.findall(plain)
    if not tokens:
        return [f"{key}: ExampleDE contains no word tokens"]

    # CEFR rank-based word-count ceiling (REQ-CARD-08; respects F08 rank-based guardrail)
    max_words = _cefr_max_words(entry.freq_rank, position)
    if len(tokens) > max_words:
        errors.append(
            f"{key}: ExampleDE too_long word count ({len(tokens)} > {max_words})"
        )

    # Orthography: Swiss `ss` & lowercase language adjectives (F04, F05)
    m_ss = _SWISS_SS_RE.search(plain)
    if m_ss:
        errors.append(
            f"{key}: ExampleDE uses Swiss ss spelling {m_ss.group(0)!r} instead of Bundesdeutsch ß"
        )
    m_lang = _LOWER_LANG_OBJ_RE.search(plain)
    if m_lang:
        errors.append(
            f"{key}: ExampleDE uses lowercase language adjective {m_lang.group(1)!r} as noun object"
        )

    # Duplicate-token garbles (#3853 frischen, #4567 bahnen)
    low_tokens = [t.lower() for t in tokens]
    if low_tokens.count("sich") >= 2:
        errors.append(f"{key}: ExampleDE contains garbled duplicate 'sich'")

    # Bolding structure checks (F07)
    if _PARTIAL_BOLD_RE.search(unescaped):
        errors.append(f"{key}: ExampleDE contains partial-word bolding ({unescaped})")
    if _SPLIT_BOLD_RE.search(unescaped):
        errors.append(
            f"{key}: ExampleDE contains adjacent split bold tags ({unescaped})"
        )

    spans = [m.group(1).strip() for m in _BOLD_SPAN_RE.finditer(unescaped)]
    if not spans or any(not sp for sp in spans):
        errors.append(f"{key}: ExampleDE must bold the target word with <b>...</b>")
        return errors

    morph = card.morphology or {}
    is_noun = card.pos == "noun"
    is_sep = card.pos == "verb" and bool(morph.get("separable"))
    allow_cap = not is_noun and card.lemma != "Sie"
    valid_forms = _candidate_forms_for_card(card, wiki)

    if is_noun and " " not in card.lemma and any(" " in sp for sp in spans):
        errors.append(
            f"{key}: ExampleDE bolds extra determiner/adjective around noun ({spans!r})"
        )

    if is_sep:
        sep_prefix = str(morph.get("sep_prefix") or "").strip().lower()
        sep_stem = str(morph.get("sep_stem") or "").strip()
        stem_forms = set(valid_forms)
        if sep_stem:
            stem_forms.add(sep_stem)
        if len(spans) == 1:
            sp = spans[0]
            if sep_prefix and sep_prefix not in sp.lower():
                errors.append(
                    f"{key}: separable verb ExampleDE bolds {sp!r} without prefix {sep_prefix!r}"
                )
            elif not _matches_form(sp, valid_forms, allow_cap=True):
                errors.append(
                    f"{key}: separable verb ExampleDE bold span {sp!r} does not match target forms"
                )
        elif len(spans) == 2:
            if not sep_prefix or not any(sp.lower() == sep_prefix for sp in spans):
                errors.append(
                    f"{key}: separable verb ExampleDE bolds {spans!r} without matching prefix {sep_prefix!r}"
                )
            else:
                other = [sp for sp in spans if sp.lower() != sep_prefix]
                if not other or not _matches_form(other[0], stem_forms, allow_cap=True):
                    errors.append(
                        f"{key}: separable verb ExampleDE bolds non-stem token {spans!r}"
                    )
        else:
            errors.append(
                f"{key}: separable verb ExampleDE has invalid bold span count ({len(spans)})"
            )
    else:
        # Non-separable card: every bolded span must be target (or reflexive pron on verb / correlative partner)
        correl_partners = _CORREL_CONJ_PARTNERS.get(card.lemma.lower(), frozenset())
        for sp in spans:
            sp_tokens = _WORD_TOK_RE.findall(sp)
            if not sp_tokens:
                errors.append(f"{key}: ExampleDE has empty bold span")
                continue
            if card.pos == "verb" and sp.lower() in _REFLEXIVE_PRONS:
                continue
            if correl_partners and sp.lower() in correl_partners:
                continue
            if _matches_form(sp, valid_forms, allow_cap=allow_cap):
                continue
            if not any(
                _matches_form(tok, valid_forms, allow_cap=allow_cap)
                for tok in sp_tokens
            ):
                errors.append(
                    f"{key}: ExampleDE bolds non-target token {sp!r} (expected form of {card.lemma!r})"
                )

    # Noun gender / article agreement on bolded singular noun (F04)
    if is_noun and not morph.get("pluralia_tantum"):
        gender = str(morph.get("gender") or card.canonical_key.split("|")[2])
        plural_form = str(morph.get("plural") or "")
        is_pl_same = plural_form == card.lemma
        m_art = re.search(
            r"(?:^|[.!?]\s+|\s)((?:[Dd]er|[Dd]ie|[Dd]as|[Ee]in|[Ee]ine|[Ee]inen))\s+"
            r"(?:([a-zäöüß]{2,}(?:e|en|er|es|em))\s+)?<b>("
            + re.escape(card.lemma)
            + r")</b>",
            unescaped,
        )
        if m_art and (
            m_art.group(2) is None or m_art.group(2).lower() not in _NON_ADJ_VERBS
        ):
            art = m_art.group(1).lower()
            is_sent_start = m_art.start() == 0 or unescaped[
                : m_art.start()
            ].rstrip().endswith((".", "!", "?"))
            bad_gender = (
                (
                    gender == "m"
                    and (art in {"eine", "das"} or (art == "die" and not is_pl_same))
                )
                or (
                    gender == "f"
                    and (
                        art in {"das", "ein", "einen"}
                        or (art == "der" and is_sent_start)
                    )
                )
                or (
                    gender == "n"
                    and (
                        art in {"eine", "einen"}
                        or (art == "der" and is_sent_start)
                        or (art == "die" and not is_pl_same)
                    )
                )
            )
            if bad_gender:
                errors.append(
                    f"{key}: ExampleDE article-gender mismatch ({art!r} before {gender!r} noun {card.lemma!r})"
                )

    # Detached separable-prefix compound on non-separable verb (F06 / REQ-CARD-07)
    if card.pos == "verb" and not is_sep:
        m_end = re.search(r"\b([a-zäöüß]+)\s*[.!?]$", plain)
        if m_end:
            tail_tok = m_end.group(1)
            if tail_tok in _SEPARABLE_PREFIXES:
                cand_compound = f"{tail_tok}{card.lemma}"
                is_circumposition_zu = tail_tok == "zu" and bool(
                    re.search(r"\bauf\b.+\bzu[.!?]$", plain, re.IGNORECASE)
                )
                if not is_circumposition_zu:
                    found_detached = False
                    if wiki is not None:
                        hits = wiki.lookup_exact(
                            cand_compound, include_inflections=False
                        )
                        if any(e.pos == "verb" for e in hits):
                            found_detached = True
                    elif cand_compound in _KNOWN_DETACHED_COMPOUNDS:
                        found_detached = True
                    if found_detached:
                        errors.append(
                            f"{key}: ExampleDE uses non-separable verb as detached separable compound {cand_compound!r}"
                        )

    return errors


def _count_sentences(text: str) -> int:
    cleaned = re.sub(r"\b(?:e\.g|i\.e|vs|lit|ca|etc|Dr|Mr|Mrs|Ms)\.", "ABBR", text)
    cleaned = cleaned.replace("...", "ELLIPSIS")
    parts = [p.strip() for p in re.split(r"[.!?]+(?:\s+|$)", cleaned) if p.strip()]
    return len(parts)


def _check_story_and_source(
    card: Card,
    story: str,
    story_source: str,
    wiki: WiktionaryIndex | None,
) -> list[str]:
    key = card.canonical_key
    errors: list[str] = []
    has_story = bool(story.strip())
    has_source = bool(story_source.strip())

    # REQ-CARD-14 / F14: exact coupling
    if has_story != has_source:
        errors.append(
            f"{key}: Story/StorySource mismatch (Story empty={not has_story}, StorySource empty={not has_source})"
        )

    # REQ-CARD-09 / F09: Excluded Root MUST have non-empty Story
    has_excluded = any(p.role == "excluded" for p in card.parts)
    if has_excluded and not has_story:
        errors.append(
            f"{key}: card with Excluded Root must have a non-empty Story & Etymology"
        )

    if not has_story:
        return errors

    words = story.split()
    if len(words) > 40:
        errors.append(f"{key}: Story exceeds 40-word limit ({len(words)} words)")

    sent_count = _count_sentences(story)
    if sent_count > 2:
        errors.append(f"{key}: Story exceeds 2 sentences ({sent_count} sentences)")

    if _STORY_MARKDOWN_RE.search(story):
        errors.append(f"{key}: Story contains raw Markdown formatting ({story!r})")

    m_jargon = _STORY_JARGON_RE.search(story)
    if m_jargon:
        errors.append(
            f"{key}: Story contains forbidden historical/PIE jargon ({m_jargon.group(0)!r})"
        )

    src_clean = story_source.strip()
    if len(src_clean) < 8 or src_clean.endswith(("(", "[", "{")):
        errors.append(
            f"{key}: StorySource is too short or truncated ({src_clean!r}, must be >= 8 chars)"
        )

    if wiki is not None and src_clean:
        etym_blobs: list[str] = []
        for e in wiki.lookup_exact(card.lemma, include_inflections=False):
            if e.etymology_text:
                etym_blobs.append(_clean_etym_text(e.etymology_text))
                m_see = _SEE_REF_RE.match(e.etymology_text.strip())
                if m_see:
                    for se in wiki.lookup_exact(
                        m_see.group(1), include_inflections=False
                    ) or wiki.lookup(m_see.group(1), include_inflections=False):
                        if se.etymology_text:
                            gloss = (
                                f" ({'; '.join(se.glosses[:2])})" if se.glosses else ""
                            )
                            etym_blobs.append(
                                _clean_etym_text(
                                    f"Base word {m_see.group(1)}{gloss}: {se.etymology_text}"
                                )
                            )
        for p in card.parts:
            if p.role in {"promotable", "excluded"}:
                for e in wiki.lookup_exact(
                    p.text, include_inflections=False
                ) or wiki.lookup(p.text, include_inflections=False):
                    if e.etymology_text:
                        gloss = f" ({'; '.join(e.glosses[:2])})" if e.glosses else ""
                        etym_blobs.append(
                            _clean_etym_text(
                                f"Base word {p.text}{gloss}: {e.etymology_text}"
                            )
                        )
        if etym_blobs:
            combined = " ".join(etym_blobs).lower()
            norm_src = _clean_etym_text(src_clean).lower()
            if norm_src not in combined:
                errors.append(
                    f"{key}: StorySource quote {src_clean!r} not verified in Wiktionary etymology"
                )

    return errors


def _check_parts_html(card: Card, parts_html: str) -> list[str]:
    key = card.canonical_key
    errors: list[str] = []
    if not parts_html.strip():
        if card.parts:
            errors.append(f"{key}: PartsHTML is empty despite structured card.parts")
        return errors

    bal_ok, bal_reason = _check_balanced_html(parts_html)
    if not bal_ok:
        errors.append(f"{key}: PartsHTML unbalanced HTML ({bal_reason})")

    cells = _PART_CELL_RE.findall(parts_html)
    if not cells:
        errors.append(f"{key}: PartsHTML contains no valid .part-cell items")
        return errors

    seen_non_prefix = False
    for raw_word, raw_gloss in cells:
        word = html.unescape(raw_word).strip()
        gloss = html.unescape(raw_gloss).strip()
        if not gloss:
            errors.append(f"{key}: PartsHTML has blank gloss cell for part {word!r}")
        is_prefix = word.endswith("-") and not word.startswith("-")
        if is_prefix and seen_non_prefix:
            errors.append(
                f"{key}: PartsHTML places prefix {word!r} to the right of a root"
            )
        if not is_prefix:
            seen_non_prefix = True
        if _RAW_WIKT_PART_RE.search(word):
            errors.append(
                f"{key}: PartsHTML contains raw Wiktionary syntax in part {word!r}"
            )

    return errors


def _check_disambig_hint(
    card: Card,
    hint: str,
    definition: str,
) -> list[str]:
    key = card.canonical_key
    h = hint.strip()
    if not h:
        return []
    errors: list[str] = []

    if len(h) > 48:
        errors.append(f"{key}: DisambigHint exceeds 48 chars ({len(h)} chars: {h!r})")

    if h.lower() == definition.strip().lower():
        errors.append(f"{key}: DisambigHint duplicates Definition verbatim ({h!r})")

    if h.lower() in _BARE_POS_HINTS or _REDUNDANT_EMBEDDED_POS_RE.search(h):
        errors.append(f"{key}: DisambigHint contains redundant bare POS label ({h!r})")

    if card.pos == "noun" and _NOUN_GENDER_LEAK_RE.search(h):
        errors.append(f"{key}: DisambigHint leaks noun grammatical gender ({h!r})")

    lemma_low = card.lemma.lower()
    allowed_cognates = _ENGLISH_COGNATE_ALLOWLIST.get(lemma_low, frozenset())

    # Check every word token in DisambigHint (excluding the cue word "not" before ":")
    hint_body = re.sub(r"\bnot\s*:", " ", h, flags=re.IGNORECASE)
    for tok in _WORD_TOK_RE.findall(hint_body):
        t_low = tok.lower()
        if t_low in allowed_cognates:
            continue
        if t_low == lemma_low:
            errors.append(
                f"{key}: DisambigHint leaks exact target lemma {card.lemma!r} ({h!r})"
            )
            break
        if len(lemma_low) >= 3 and lemma_low in t_low:
            errors.append(
                f"{key}: DisambigHint leaks compound containing target {card.lemma!r}: {tok!r}"
            )
            break

    # Check reverse-root leaks in `not: ...` peers (e.g., Anzahl -> not: Zahl)
    m_not = re.search(r"\bnot\s*:\s*(.+)$", h, flags=re.IGNORECASE)
    if m_not:
        for peer in _WORD_TOK_RE.findall(m_not.group(1)):
            p_low = peer.lower()
            if len(p_low) >= 3 and p_low != lemma_low and p_low in lemma_low:
                errors.append(
                    f"{key}: DisambigHint leaks reverse root {peer!r} of {card.lemma!r} in not-list"
                )
                break

    return errors


def _check_taste_and_us_english(
    card: Card,
    fmap: Mapping[str, str],
) -> list[str]:
    key = card.canonical_key
    errors: list[str] = []

    en_fields = (
        ("Definition", html.unescape(fmap.get("Definition", ""))),
        ("ExampleEN", html.unescape(fmap.get("ExampleEN", ""))),
        ("DisambigHint", html.unescape(fmap.get("DisambigHint", ""))),
        ("Story", html.unescape(fmap.get("Story", ""))),
        ("Mnemonic", html.unescape(fmap.get("Mnemonic", ""))),
        ("HookVivid", html.unescape(fmap.get("HookVivid", ""))),
        ("HookGender", html.unescape(fmap.get("HookGender", ""))),
    )
    for fname, val in en_fields:
        if not val.strip():
            continue
        m_uk = _UK_SPELLING_RE.search(val)
        if m_uk:
            errors.append(
                f"{key}: {fname} uses UK spelling {m_uk.group(0)!r} (US English required)"
            )
        if fname in {"Definition", "ExampleEN", "DisambigHint"}:
            m_id = _UK_IDIOM_RE.search(val)
            if m_id:
                errors.append(
                    f"{key}: {fname} uses UK idiom {m_id.group(0)!r} (US English required)"
                )
        m_pg = _PG_ENGLISH_RE.search(val)
        if m_pg:
            errors.append(
                f"{key}: {fname} violates Classroom-Safe (PG) standard ({m_pg.group(0)!r})"
            )
        m_pol = _POLITICIAN_PARTY_RE.search(val)
        if m_pol:
            errors.append(
                f"{key}: {fname} violates Classroom-Safe (PG) partisan politics standard ({m_pol.group(0)!r})"
            )

    # PartsHTML gloss cells must also use US English spelling
    for _raw_w, raw_g in _PART_CELL_RE.findall(fmap.get("PartsHTML", "")):
        g_text = html.unescape(raw_g)
        m_uk = _UK_SPELLING_RE.search(g_text)
        if m_uk:
            errors.append(f"{key}: PartsHTML gloss uses UK spelling {m_uk.group(0)!r}")

    # German PG check on Word and ExampleDE
    for fname in ("Word", "ExampleDE"):
        plain = _HTML_TAG_RE.sub("", html.unescape(fmap.get(fname, "")))
        m_pg_de = _PG_GERMAN_RE.search(plain)
        if m_pg_de:
            errors.append(
                f"{key}: {fname} violates Classroom-Safe (PG) standard ({m_pg_de.group(0)!r})"
            )
        m_pol_de = _POLITICIAN_PARTY_RE.search(plain)
        if m_pol_de:
            errors.append(
                f"{key}: {fname} violates Classroom-Safe (PG) partisan politics standard ({m_pol_de.group(0)!r})"
            )

    return errors


def _check_memory_hooks(
    card: Card,
    fmap: Mapping[str, str],
    *,
    is_multi_gender_homograph: bool = False,
) -> list[str]:
    """Verify anti-fabricated-etymology across all 3 hook lanes and Gender Anchor article consistency."""
    key = card.canonical_key
    errors: list[str] = []
    for fname in ("Mnemonic", "HookVivid", "HookGender"):
        val = html.unescape(fmap.get(fname, ""))
        if not val.strip():
            continue
        ok_etym, reason_etym = check_no_fabricated_etymology(val)
        if not ok_etym:
            errors.append(f"{key}: {fname} failed QA ({reason_etym})")

    gender_hook = html.unescape(fmap.get("HookGender", ""))
    if gender_hook.strip():
        ok_art, reason_art = check_gender_article_consistency(
            gender_hook,
            card,
            is_multi_gender_homograph=is_multi_gender_homograph,
        )
        if not ok_art:
            errors.append(f"{key}: HookGender failed QA ({reason_art})")
    return errors


def _iter_repo_text_files(repo_root: Path) -> list[Path]:
    """Return git-tracked text files under repo_root (falling back to filtered rglob if not a git repo)."""
    skip_suffixes = {
        ".pyc",
        ".pyo",
        ".onnx",
        ".mp3",
        ".wav",
        ".db",
        ".apkg",
        ".gz",
        ".png",
        ".jpg",
        ".pt",
        ".bin",
    }
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "ls-files", "-z"],
            capture_output=True,
            check=True,
        )
        files = []
        for raw_rel in proc.stdout.decode("utf-8", "ignore").split("\x00"):
            if not raw_rel:
                continue
            p = repo_root / raw_rel
            if p.is_file() and p.suffix.lower() not in skip_suffixes:
                files.append(p)
        return files
    except (OSError, subprocess.SubprocessError):
        skip_dirs = {
            ".git",
            ".venv",
            "data",
            "__pycache__",
            ".pytest_cache",
            ".ruff_cache",
        }
        out: list[Path] = []
        for p in repo_root.rglob("*"):
            if any(part in skip_dirs for part in p.parts):
                continue
            if p.is_file() and p.suffix.lower() not in skip_suffixes:
                out.append(p)
        return out


def verify_release(
    apkg_path: Path,
    *,
    cards_dir: Path = DEFAULT_CARDS_DIR,
    order_path: Path = DEFAULT_ORDER_PATH,
    wiktionary_db: Path | None = None,
    repo_root: Path | None = None,
    forbidden_patterns: tuple[str, ...] = (),
    max_size_mib: float = 220.0,
    require_audio: bool = True,
    require_sign_off: bool = True,
) -> VerificationReport:
    """Verify every release invariant on a built .apkg archive with 0.0% slack (REQ-AUD-07)."""
    failures: list[str] = []
    warnings: list[str] = []
    stats: dict[str, Any] = {}

    apkg_path = Path(apkg_path)
    cards_dir = Path(cards_dir)
    order_path = Path(order_path)

    if not apkg_path.exists():
        return VerificationReport(
            passed=False, failures=[f"Missing .apkg: {apkg_path}"]
        )

    size_bytes = apkg_path.stat().st_size
    size_mib = size_bytes / (1024 * 1024)
    stats["apkg_mib"] = round(size_mib, 2)
    if size_mib >= max_size_mib:
        failures.append(
            f".apkg size {size_mib:.2f} MiB exceeds {max_size_mib:.2f} MiB limit"
        )

    # 1. Validate canonical Card Source YAML & Deck Order manifest (no silent skips!)
    cards: dict[str, Card] = {}
    manifest: DeckOrder | None = None

    if not cards_dir.exists():
        failures.append(f"Missing Card Source directory (cards_dir): {cards_dir}")
    else:
        cards_res = validate_cards_dir(cards_dir)
        stats["card_source_errors"] = len(cards_res.errors)
        if not cards_res.ok:
            failures.append(
                f"Card Source validation failed ({len(cards_res.errors)}): {cards_res.errors[:5]}"
            )
        else:
            cards = load_cards(cards_dir)

    if not order_path.exists():
        failures.append(f"Missing Deck Order manifest (order_path): {order_path}")
    else:
        try:
            manifest = load_order(order_path)
        except (OSError, StoreError, ValueError) as exc:
            failures.append(f"Failed to load Deck Order ({order_path}): {exc}")
        else:
            order_res = validate_order(
                manifest,
                cards if cards else None,
                require_sign_off=require_sign_off,
            )
            stats["order_invariant_errors"] = len(order_res.errors)
            if not order_res.ok:
                failures.append(
                    f"Deck Order validation failed ({len(order_res.errors)}): {order_res.errors[:5]}"
                )

    # 2. Inspect ZIP archive, media manifest, media sizes, and unindexed ZIP entries
    with zipfile.ZipFile(apkg_path, "r") as zf:
        infos = {zi.filename: zi for zi in zf.infolist()}
        if "collection.anki2" not in infos:
            failures.append("Missing collection.anki2 in .apkg")
            return VerificationReport(passed=False, stats=stats, failures=failures)
        if "media" not in infos:
            failures.append("Missing media manifest in .apkg")
            return VerificationReport(passed=False, stats=stats, failures=failures)

        media_map: dict[str, str] = json.loads(zf.read("media").decode("utf-8"))
        expected_zip_entries = {"collection.anki2", "media"} | set(media_map.keys())
        unindexed_zip = sorted(set(infos.keys()) - expected_zip_entries)
        stats["unindexed_zip_entries"] = len(unindexed_zip)
        if unindexed_zip:
            failures.append(
                f"Found {len(unindexed_zip)} unindexed ZIP entries in .apkg: {unindexed_zip[:5]}"
            )

        bundled_media_names: set[str] = set()
        small_media: list[str] = []
        missing_zip_entries: list[str] = []

        for idx_str, fname in media_map.items():
            bundled_media_names.add(fname)
            zi = infos.get(idx_str)
            if zi is None:
                missing_zip_entries.append(f"{idx_str}:{fname}")
            elif zi.file_size <= 500:
                small_media.append(f"{fname} ({zi.file_size}B)")

        if missing_zip_entries:
            failures.append(
                f"{len(missing_zip_entries)} media manifest entries missing from zip: {missing_zip_entries[:5]}"
            )
        if small_media:
            failures.append(
                f"{len(small_media)} bundled media files <= 500 bytes: {small_media[:5]}"
            )

        db_bytes = zf.read("collection.anki2")

    # 3. Inspect SQLite models, templates, CSS, decks, notes, cards, scheduling & revlog
    with tempfile.NamedTemporaryFile(suffix=".anki2") as tmp:
        tmp.write(db_bytes)
        tmp.flush()
        con = sqlite3.connect(tmp.name)

        models_json, decks_json = con.execute(
            "SELECT models, decks FROM col"
        ).fetchone()
        models = json.loads(models_json)
        decks = json.loads(decks_json)
        model_fields: dict[int, list[str]] = {}
        for mid_str, m in models.items():
            model_fields[int(mid_str)] = [
                f["name"] for f in sorted(m["flds"], key=lambda x: x["ord"])
            ]

        notes_rows = con.execute(
            "SELECT id, guid, mid, flds, tags FROM notes ORDER BY id ASC"
        ).fetchall()
        cards_rows = con.execute(
            "SELECT id, nid, did, ord, type, queue, due, reps, lapses FROM cards ORDER BY did ASC, due ASC, id ASC"
        ).fetchall()
        revlog_count = con.execute("SELECT COUNT(*) FROM revlog").fetchone()[0]
        con.close()

    stats["notes"] = len(notes_rows)
    stats["cards"] = len(cards_rows)
    stats["media_files"] = len(bundled_media_names)
    stats["revlog_rows"] = revlog_count
    if revlog_count > 0:
        failures.append(f"Found {revlog_count} non-empty revlog rows in release .apkg")

    # 3a. Deck description hygiene: 0 stale repo URLs, full 8-source attribution + clickable Ngrams link
    for d in decks.values():
        dname = d.get("name", "")
        if dname == "Default":
            continue
        desc = d.get("desc", "") or ""
        if _STALE_REPO_URL_RE.search(desc):
            failures.append(
                f"Deck {dname!r} description contains stale repository URL (must use wblakecaldwell/anki-german-roots-first)"
            )
        for req_src in _REQUIRED_ATTRIBUTION_SNIPPETS:
            if req_src not in desc:
                failures.append(
                    f"Deck {dname!r} description missing required attribution {req_src!r}"
                )

    # 3b. Template, schema & CSS hygiene (REQ-LIC-05, REQ-CODE-05 Q3, REQ-CARD-15, F17, ADR-0004)
    expected_model_fields = [f["name"] for f in MODEL_FIELDS]
    for m in models.values():
        actual_fields = [
            f["name"] for f in sorted(m.get("flds", []), key=lambda x: x.get("ord", 0))
        ]
        if actual_fields != expected_model_fields:
            failures.append(
                f"Model fields mismatch: expected {len(expected_model_fields)} MODEL_FIELDS "
                f"{expected_model_fields!r}, found {actual_fields!r}"
            )
        css = m.get("css", "") or ""
        if "source-line" in css:
            failures.append(
                "Model CSS still contains forbidden .source-line footer styling"
            )
        if _PROTOTYPE_CSS_RE.search(css):
            failures.append(
                "Model CSS contains un-renamed prototype CSS classes (.conj-table/.conj-extra/.pronoun/.form)"
            )
        if _STALE_REPO_URL_RE.search(css):
            failures.append("Model CSS contains stale repository URL")
        for css_toggle in (
            "--show-hook-grounded",
            "--show-hook-gender",
            "--show-hook-vivid",
        ):
            if css_toggle not in css:
                failures.append(
                    f"Model CSS missing required Memory Hook toggle {css_toggle!r}"
                )
        tmpls = sorted(m.get("tmpls", []), key=lambda t: t.get("ord", 0))
        if len(tmpls) != 2:
            failures.append(
                f"Expected 2 card templates (Recognition + Production), found {len(tmpls)}"
            )
        else:
            recog_tmpl, prod_tmpl = tmpls[0], tmpls[1]
            for label, t in (("Recognition", recog_tmpl), ("Production", prod_tmpl)):
                for part_name in ("qfmt", "afmt"):
                    txt = t.get(part_name, "") or ""
                    if "source-line" in txt:
                        failures.append(
                            f"{label} template {part_name} contains forbidden .source-line footer"
                        )
                    if _STALE_REPO_URL_RE.search(txt):
                        failures.append(
                            f"{label} template {part_name} contains stale repository URL"
                        )
                    if "<script" in txt.lower():
                        failures.append(
                            f"{label} template {part_name} contains forbidden <script> tag (zero-JS invariant)"
                        )
                q_txt = t.get("qfmt", "") or ""
                a_txt = t.get("afmt", "") or ""
                for hook_tok in (
                    "{{Mnemonic}}",
                    "{{#Mnemonic}}",
                    "{{HookVivid}}",
                    "{{#HookVivid}}",
                    "{{HookGender}}",
                    "{{#HookGender}}",
                ):
                    if hook_tok in q_txt:
                        failures.append(
                            f"{label} front template leaks Memory Hook spoiler {hook_tok}"
                        )
                if "<details" not in a_txt.lower() or "{{HookVivid}}" not in a_txt:
                    failures.append(
                        f"{label} back template must render {{HookVivid}} inside a native <details> drawer"
                    )
            prod_q = prod_tmpl.get("qfmt", "") or ""
            prod_a = prod_tmpl.get("afmt", "") or ""
            for forbidden_tok in (
                "{{GenderClass}}",
                "{{#PrerequisiteFor}}",
                "{{PrerequisiteFor}}",
                "{{POS}}",
            ):
                if forbidden_tok in prod_q:
                    failures.append(f"Production front template leaks {forbidden_tok}")
            if "{{ProdPOS}}" not in prod_q or "{{#MakeProd}}" not in prod_q:
                failures.append(
                    "Production front template must use gender-free {{ProdPOS}} and {{#MakeProd}} gate"
                )
            if "is-prereq" not in prod_a:
                failures.append("Production back template is missing is-prereq class")
            if "{{ExampleEN}}" in prod_a:
                failures.append(
                    "Production back template duplicates {{ExampleEN}} already shown on FrontSide"
                )

    # 3c. Duplicate GUIDs & clean scheduling & subdeck/due verification
    guids = [r[1] for r in notes_rows]
    dup_guids = len(guids) - len(set(guids))
    stats["duplicate_guids"] = dup_guids
    if dup_guids > 0:
        failures.append(f"Found {dup_guids} duplicate note GUIDs")

    dues_by_did: dict[int, list[int]] = {}
    ords_by_did: dict[int, set[int]] = {}
    recog_due_by_nid: dict[int, int] = {}
    prod_due_by_nid: dict[int, int] = {}
    dirty_cards = 0

    for _cid, nid, did, ord_, ctype, queue, due, reps, lapses in cards_rows:
        dues_by_did.setdefault(did, []).append(due)
        ords_by_did.setdefault(did, set()).add(ord_)
        if ord_ == 0:
            recog_due_by_nid[nid] = due
        elif ord_ == 1:
            prod_due_by_nid[nid] = due
        if (ctype, queue, reps, lapses) != (0, 0, 0, 0):
            dirty_cards += 1

    stats["dirty_scheduling_cards"] = dirty_cards
    if dirty_cards > 0:
        failures.append(
            f"Found {dirty_cards} cards with non-new scheduling state (type/queue/reps/lapses != 0)"
        )

    saw_recog_deck = False
    saw_prod_deck = False
    non_seq_decks = 0
    for did, dues in dues_by_did.items():
        expected = list(range(1, len(dues) + 1))
        if dues != expected:
            non_seq_decks += 1
            failures.append(f"Deck {did} cards.due is not sequential 1..{len(dues)}")
        dname = decks.get(str(did), {}).get("name", "")
        if dname.endswith("::01 Recognition"):
            saw_recog_deck = True
            if ords_by_did.get(did) != {0}:
                failures.append(
                    f"Recognition subdeck {dname!r} contains unexpected template ords: {ords_by_did.get(did)}"
                )
        elif dname.endswith("::02 Production"):
            saw_prod_deck = True
            if ords_by_did.get(did) != {1}:
                failures.append(
                    f"Production subdeck {dname!r} contains unexpected template ords: {ords_by_did.get(did)}"
                )
    stats["subdecks_checked"] = len(dues_by_did)
    stats["non_sequential_decks"] = non_seq_decks
    if len(dues_by_did) != 2 or not (saw_recog_deck and saw_prod_deck):
        failures.append(
            "Expected both ::01 Recognition and ::02 Production populated subdecks"
        )

    # 4. Parse notes & check structural fields, tags, audio bijection, and duplicate CanonicalKeys
    referenced_media: set[str] = set()
    note_by_ckey: dict[str, dict[str, str]] = {}
    tags_by_ckey: dict[str, set[str]] = {}
    apkg_pos_by_ckey: dict[str, int] = {}
    recog_due_by_ckey: dict[str, int] = {}
    prod_due_by_ckey: dict[str, int] = {}

    dup_sort_field = 0
    dup_ckeys: list[str] = []
    seen_sort: set[str] = set()
    expected_prod_cards = 0
    missing_cefr_tags: list[str] = []
    quote_blanked_notes: list[str] = []
    proto_conj_notes: list[str] = []
    bad_conj_html: list[str] = []
    grounded_hooks = 0
    vivid_scenes = 0
    gender_anchors = 0
    any_hook_notes = 0
    neither_story_nor_hook_notes = 0

    empty_counts: dict[str, int] = {
        "Word": 0,
        "POS": 0,
        "ProdPOS": 0,
        "CanonicalKey": 0,
        "Definition": 0,
        "ExampleDE": 0,
        "ExampleEN": 0,
        "WordAudio": 0,
        "SentenceAudio": 0,
    }

    for pos, (nid, _guid, mid, flds_str, tags_str) in enumerate(notes_rows, start=1):
        fnames = model_fields.get(mid, [])
        vals = flds_str.split("\x1f")
        fmap = {
            name: (vals[i] if i < len(vals) else "") for i, name in enumerate(fnames)
        }
        tag_set = {t for t in tags_str.split() if t}

        sort_val = vals[0] if vals else ""
        if sort_val in seen_sort:
            dup_sort_field += 1
        seen_sort.add(sort_val)

        for req_field in (
            "Word",
            "POS",
            "ProdPOS",
            "Definition",
            "ExampleDE",
            "ExampleEN",
        ):
            if not fmap.get(req_field, "").strip():
                empty_counts[req_field] += 1
        if require_audio:
            if not fmap.get("WordAudio", "").strip():
                empty_counts["WordAudio"] += 1
            if not fmap.get("SentenceAudio", "").strip():
                empty_counts["SentenceAudio"] += 1

        if fmap.get("MakeProd", "").strip():
            expected_prod_cards += 1

        for fld_val in vals:
            if _STALE_REPO_URL_RE.search(fld_val):
                failures.append(
                    f"Note #{pos:04d} contains stale repository URL in field data"
                )
            for m in _SOUND_TAG_RE.finditer(fld_val):
                referenced_media.add(m.group(1))

        ckey = html.unescape(fmap.get("CanonicalKey", "").strip())
        if not ckey:
            empty_counts["CanonicalKey"] += 1
        elif ckey in note_by_ckey:
            dup_ckeys.append(ckey)
        else:
            note_by_ckey[ckey] = fmap
            tags_by_ckey[ckey] = tag_set
            apkg_pos_by_ckey[ckey] = pos
            if nid in recog_due_by_nid:
                recog_due_by_ckey[ckey] = recog_due_by_nid[nid]
            if nid in prod_due_by_nid:
                prod_due_by_ckey[ckey] = prod_due_by_nid[nid]

        if not any(_CEFR_TAG_RE.match(t) for t in tag_set):
            missing_cefr_tags.append(ckey or f"#{pos:04d}")
        if "quote-blanked" in tag_set:
            quote_blanked_notes.append(ckey or f"#{pos:04d}")

        conj_html = fmap.get("Conjugation", "")
        if conj_html:
            if _PROTOTYPE_CSS_RE.search(conj_html):
                proto_conj_notes.append(ckey or f"#{pos:04d}")
            ok_c, reason_c = _check_balanced_html(conj_html)
            if not ok_c:
                bad_conj_html.append(f"{ckey}: {reason_c}")

        has_grounded = bool(fmap.get("Mnemonic", "").strip())
        has_vivid = bool(fmap.get("HookVivid", "").strip())
        has_gender = bool(fmap.get("HookGender", "").strip())
        has_story = bool(fmap.get("Story", "").strip())
        if has_grounded:
            grounded_hooks += 1
        if has_vivid:
            vivid_scenes += 1
        if has_gender:
            gender_anchors += 1
        has_any_hook = has_grounded or has_vivid or has_gender
        if has_any_hook:
            any_hook_notes += 1
        elif not has_story:
            neither_story_nor_hook_notes += 1

    stats["duplicate_sort_fields"] = dup_sort_field
    stats["grounded_hooks"] = grounded_hooks
    stats["vivid_scenes"] = vivid_scenes
    stats["gender_anchors"] = gender_anchors
    stats["any_hook_notes"] = any_hook_notes
    stats["any_hook_pct"] = (
        round(any_hook_notes / len(notes_rows) * 100.0, 2) if notes_rows else 0.0
    )
    stats["neither_story_nor_hook_notes"] = neither_story_nor_hook_notes
    stats["duplicate_canonical_keys"] = len(dup_ckeys)
    stats["expected_prod_cards"] = expected_prod_cards
    for fname, cnt in empty_counts.items():
        stats[f"empty_{fname.lower()}"] = cnt
        if cnt > 0:
            failures.append(f"Found {cnt} notes with empty {fname}")

    if dup_sort_field > 0:
        failures.append(f"Found {dup_sort_field} duplicate Field-0 QueueID sort keys")
    if dup_ckeys:
        failures.append(
            f"Found {len(dup_ckeys)} duplicate CanonicalKeys in .apkg: {dup_ckeys[:5]}"
        )
    if missing_cefr_tags:
        failures.append(
            f"Found {len(missing_cefr_tags)} notes missing cefr-* tag: {missing_cefr_tags[:5]}"
        )
    if quote_blanked_notes:
        failures.append(
            f"Found {len(quote_blanked_notes)} notes tagged quote-blanked: {quote_blanked_notes[:5]}"
        )
    if proto_conj_notes:
        failures.append(
            f"Found {len(proto_conj_notes)} Conjugation fields with prototype CSS classes: {proto_conj_notes[:5]}"
        )
    if bad_conj_html:
        failures.append(
            f"Found {len(bad_conj_html)} unbalanced Conjugation HTML fields: {bad_conj_html[:5]}"
        )

    expected_total_cards = len(notes_rows) + expected_prod_cards
    if len(cards_rows) != expected_total_cards:
        failures.append(
            f"Card count mismatch: found {len(cards_rows)}, expected {expected_total_cards} "
            f"({len(notes_rows)} Recognition + {expected_prod_cards} Production)"
        )

    # Audio 100% bijection
    missing_refs = referenced_media - bundled_media_names
    orphan_media = bundled_media_names - referenced_media
    stats["referenced_media"] = len(referenced_media)
    stats["missing_media_refs"] = len(missing_refs)
    stats["orphan_media_files"] = len(orphan_media)
    if require_audio and len(notes_rows) > 0 and len(bundled_media_names) == 0:
        failures.append("No audio files bundled in .apkg")
    if missing_refs:
        failures.append(
            f"{len(missing_refs)} [sound:...] references missing from bundle: {sorted(missing_refs)[:5]}"
        )
    if orphan_media:
        failures.append(
            f"{len(orphan_media)} bundled media files not referenced by any note: {sorted(orphan_media)[:5]}"
        )

    # REQ-AUDI-06: Dual-separability verb pairs must hash to distinct WordAudio filenames
    sep_pairs_checked = 0
    for ckey, fmap in note_by_ckey.items():
        parts = ckey.split("|")
        if len(parts) == 3 and parts[1] == "verb" and parts[2] == "sep":
            insep_key = f"{parts[0]}|verb|insep"
            if insep_key in note_by_ckey:
                sep_pairs_checked += 1
                a_sep = fmap.get("WordAudio", "").strip()
                a_insep = note_by_ckey[insep_key].get("WordAudio", "").strip()
                if a_sep and a_insep and a_sep == a_insep:
                    failures.append(
                        f"Dual-separability verb pair {parts[0]!r} shares identical WordAudio {a_sep!r}"
                    )
    stats["dual_sep_pairs_checked"] = sep_pairs_checked

    # 5. Cross-check .apkg against Deck Order & Card Source with 0.0% slack
    if manifest is not None and cards:
        order_keys = [e.key for e in manifest.order]
        order_key_set = set(order_keys)
        apkg_key_set = set(note_by_ckey.keys())

        missing_notes = sorted(order_key_set - apkg_key_set)
        extra_notes = sorted(apkg_key_set - order_key_set)
        stats["missing_order_notes"] = len(missing_notes)
        stats["extra_apkg_notes"] = len(extra_notes)
        if missing_notes:
            failures.append(
                f"Missing {len(missing_notes)} Deck Order notes from .apkg: {missing_notes[:5]}"
            )
        if extra_notes:
            failures.append(
                f"Found {len(extra_notes)} unexpected notes in .apkg not in Deck Order: {extra_notes[:5]}"
            )

        # Exact Recognition & Production cards.due parity with Deck Order (REQ-ROOT-10)
        recog_seq = [
            k for k, _ in sorted(recog_due_by_ckey.items(), key=lambda x: x[1])
        ]
        expected_prod_seq = [
            e.key for e in manifest.order if e.key in cards and cards[e.key].make_prod
        ]
        prod_seq = [k for k, _ in sorted(prod_due_by_ckey.items(), key=lambda x: x[1])]
        recog_exact = recog_seq == order_keys
        prod_exact = prod_seq == expected_prod_seq
        stats["recog_order_exact_match"] = recog_exact
        stats["prod_order_exact_match"] = prod_exact
        if not recog_exact:
            failures.append(
                "01 Recognition cards.due sequence does not match Deck Order 1:1"
            )
        if not prod_exact:
            failures.append(
                "02 Production cards.due sequence does not match Deck Order 1:1"
            )

        # Topological order on notes, Recognition cards.due, AND Production cards.due
        prereqs_by_key, _ = build_effective_edges(manifest, cards)
        note_topo_viols = 0
        recog_topo_viols = 0
        prod_topo_viols = 0
        for e in manifest.order:
            p_self = apkg_pos_by_ckey.get(e.key)
            r_self = recog_due_by_ckey.get(e.key)
            pr_self = prod_due_by_ckey.get(e.key)
            for pk in prereqs_by_key.get(e.key, []):
                p_pre = apkg_pos_by_ckey.get(pk)
                if p_self is not None and (p_pre is None or p_pre >= p_self):
                    note_topo_viols += 1
                r_pre = recog_due_by_ckey.get(pk)
                if r_self is not None and (r_pre is None or r_pre >= r_self):
                    recog_topo_viols += 1
                pr_pre = prod_due_by_ckey.get(pk)
                if pr_self is not None and pr_pre is not None and pr_pre >= pr_self:
                    prod_topo_viols += 1
        stats["apkg_note_topo_violations"] = note_topo_viols
        stats["apkg_recog_due_topo_violations"] = recog_topo_viols
        stats["apkg_prod_due_topo_violations"] = prod_topo_viols
        if note_topo_viols:
            failures.append(
                f"Found {note_topo_viols} topological violations in note order"
            )
        if recog_topo_viols:
            failures.append(
                f"Found {recog_topo_viols} topological violations in 01 Recognition cards.due"
            )
        if prod_topo_viols:
            failures.append(
                f"Found {prod_topo_viols} topological violations in 02 Production cards.due"
            )

        # Expected PrerequisiteFor with 4-digit queue positions (REQ-CARD-13)
        expected_prereq_for = compute_prerequisite_for_map(manifest, cards)

        wiki = (
            WiktionaryIndex(wiktionary_db)
            if (wiktionary_db is not None and Path(wiktionary_db).exists())
            else None
        )
        try:
            genders_by_lemma: dict[str, set[str]] = {}
            for c in cards.values():
                if c.pos == "noun":
                    g = str((c.morphology or {}).get("gender") or "").strip()
                    if g in {"m", "f", "n"}:
                        genders_by_lemma.setdefault(c.lemma, set()).add(g)
            multi_gender_lemmas = frozenset(
                lem for lem, gs in genders_by_lemma.items() if len(gs) >= 2
            )

            content_errors: list[str] = []
            for pos, entry in enumerate(manifest.order, start=1):
                card = cards.get(entry.key)
                fmap = note_by_ckey.get(entry.key)
                if card is None or fmap is None:
                    continue

                # Exact QueueID check
                expected_qid = f"{pos:04d}"
                actual_qid = fmap.get("QueueID", "").strip()
                if actual_qid != expected_qid:
                    content_errors.append(
                        f"{entry.key}: QueueID {actual_qid!r} != expected {expected_qid!r}"
                    )

                # PrerequisiteFor exact queue position check (REQ-CARD-13)
                actual_pf = html.unescape(fmap.get("PrerequisiteFor", "").strip())
                exp_pf = expected_prereq_for.get(entry.key, "")
                if actual_pf != exp_pf:
                    content_errors.append(
                        f"{entry.key}: PrerequisiteFor {actual_pf!r} != expected {exp_pf!r}"
                    )

                # ExampleDE zero-slack verification (with html.unescape!)
                raw_ex_de = fmap.get("ExampleDE", "")
                if raw_ex_de.strip():
                    content_errors.extend(
                        _verify_example_de(card, entry, pos, raw_ex_de, wiki)
                    )

                # Story & StorySource verification
                story_txt = html.unescape(fmap.get("Story", ""))
                story_src = html.unescape(fmap.get("StorySource", ""))
                content_errors.extend(
                    _check_story_and_source(card, story_txt, story_src, wiki)
                )

                # PartsHTML verification
                content_errors.extend(
                    _check_parts_html(card, fmap.get("PartsHTML", ""))
                )

                # DisambigHint verification
                hint_txt = html.unescape(fmap.get("DisambigHint", ""))
                def_txt = html.unescape(fmap.get("Definition", ""))
                content_errors.extend(_check_disambig_hint(card, hint_txt, def_txt))

                # US English & Classroom-Safe PG checks
                content_errors.extend(_check_taste_and_us_english(card, fmap))

                # Three-lane Memory Hooks QA (anti-fabricated-etymology + Gender Anchor article consistency)
                content_errors.extend(
                    _check_memory_hooks(
                        card,
                        fmap,
                        is_multi_gender_homograph=(
                            card.pos == "noun" and card.lemma in multi_gender_lemmas
                        ),
                    )
                )

            stats["content_invariant_errors"] = len(content_errors)
            if content_errors:
                failures.extend(content_errors[:25])
                if len(content_errors) > 25:
                    failures.append(
                        f"... and {len(content_errors) - 25} more content invariant errors"
                    )
        finally:
            if wiki is not None:
                wiki.close()

    # 6. Repo hygiene check: stale repo URLs (always when repo_root given) + caller forbidden patterns
    if repo_root is not None and Path(repo_root).exists():
        root = Path(repo_root)
        compiled = [(pat, re.compile(pat)) for pat in forbidden_patterns]
        stale_hits: list[str] = []
        forbidden_hits: list[str] = []
        for path in _iter_repo_text_files(root):
            rel = path.relative_to(root).as_posix()
            if rel == "tests/test_hygiene.py" or rel.startswith("docs/audit/"):
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                warnings.append(f"Skipped unreadable repo file: {rel}")
                continue
            for lineno, line in enumerate(text.splitlines(), start=1):
                if rel == "docs/REQUIREMENTS.md" and line.startswith(
                    "| `REQ-LIC-06` |"
                ):
                    continue
                if _STALE_REPO_URL_RE.search(line):
                    stale_hits.append(f"{rel}:{lineno}")
            for pat_str, pat_re in compiled:
                if pat_re.search(text):
                    forbidden_hits.append(f"{rel}:{pat_str}")
        stats["repo_stale_url_hits"] = len(stale_hits)
        stats["repo_cleanroom_violations"] = len(forbidden_hits)
        if stale_hits:
            failures.append(
                f"Repo check found stale repository URLs (must use wblakecaldwell/anki-german-roots-first): {stale_hits[:10]}"
            )
        if forbidden_hits:
            failures.append(
                f"Clean-room repo check found forbidden references: {forbidden_hits[:10]}"
            )

    # Keep reference to resolve_card_audio_filename available for external callers if needed
    _ = resolve_card_audio_filename

    return VerificationReport(
        passed=(len(failures) == 0),
        stats=stats,
        failures=failures,
        warnings=warnings,
    )
