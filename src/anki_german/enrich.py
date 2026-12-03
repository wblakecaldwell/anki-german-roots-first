"""LLM content generation, deterministic QA gates, and synonym disambiguation for Card Source YAML."""

from __future__ import annotations

import copy
import json
import os
import re
import threading
import time
import unicodedata
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any, Self

import httpx

from anki_german.order import PlannedItem
from anki_german.store import (
    Card,
    CardExample,
    CardPart,
    CardStory,
    validate_markdown_syntax,
    validate_no_raw_html,
    validate_plain_text_no_markdown,
)
from anki_german.wiktionary import WiktionaryIndex

PROMPT_VERSION = "v6-yaml"

_WS_RE = re.compile(r"\s+")
_SEE_REF_RE = re.compile(r"^See\s+([A-Za-zÄÖÜäöüß\-]+)\.?$", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_BOLD_MD_SPAN_RE = re.compile(r"\*\*([^*]+?)\*\*")
_WORD_TOK_RE = re.compile(r"[A-Za-zÄÖÜäöüß]+", re.UNICODE)
_REFLEXIVE_PRON_RE = re.compile(
    r"\b(?:mich|mir|dich|dir|sich|uns|euch)\b", re.IGNORECASE
)
_PAREN_RE = re.compile(r"\s*\([^)]*\)")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

SYSTEM_PROMPT = """You are an expert German-for-English-learners lexicographer and etymology writer.

GLOBAL RULES:
- US ENGLISH ONLY: Use standard US English spelling and idioms everywhere (e.g. color, flavor, defense, neighbor, gray, cozy, apartment, elevator, gasoline, pants, truck, vacation, soccer, faucet, trash can, cell phone, college-prep high school for Gymnasium). Never use British spellings or idioms (colour, flavour, defence, lorry, petrol, motorway, trousers, rubbish, mobile phone, flat, lift, grammar school, full stop).
- STRICT Classroom-Safe (PG): Never include profanity, slurs, hate speech, sexual vulgarity, graphic violence, self-harm/suicide, or real living politicians / partisan political parties in any field. For neutral historical, news, or clinical headwords, use dry, academic/clinical framing.
- PLAIN TEXT vs MARKDOWN: Use Markdown **...** bolding ONLY in example_de. Never use Markdown (*, **, _, `, #) or raw HTML tags in definition, example_en, story, mnemonic, word_sub_hint, or story_source.

Given a German headword, its part of speech, morphology, IPA, Wiktionary glosses, CEFR sentence length limit, word parts (if any), and Wiktionary etymology context, return a JSON object with exactly these 7 string keys:

1. "definition": A concise, everyday US English learner definition (2-6 words, e.g. "house, building" or "to open (a door, container)" or "to translate").
   - Grounded strictly in the provided Wiktionary glosses and matching the exact POS, gender, and separability shown.
   - Do NOT include grammatical boilerplate like "nominative masculine singular" or "class 6 strong".

2. "example_de": ONE natural, modern, everyday Bundesdeutsch (post-1996 ß orthography, never Swiss ss) sentence using the target word (matching its exact POS, gender/separability, and meaning).
   - Wrap ONLY the whole target word (or its conjugated/declined form) in Markdown **...** tags — never bold partial words, never bold articles/adjectives together with a noun (write "den **Rest**", NOT "**den Rest**"), and never bold unrelated words.
   - For a separable verb in main-clause order, bold BOTH the finite stem and its separated lowercase prefix (e.g. "Ich **mache** das Fenster **auf**."); for a fused infinitive/participle, bold the single fused verb (e.g. "Ich will das Fenster **aufmachen**.").
   - For an inseparable or simple verb, NEVER attach a detached separable prefix that turns it into a different compound verb (e.g. never turn "wickeln" into "wickle ... ein").
   - For language adjectives (deutsch, englisch, spanisch, etc.), use the inflected attributive adjective before a noun (e.g. "Ich lese ein **deutsches** Buch."), NEVER a lowercased noun after lernen/sprechen/verstehen.
   - STRICT word-count limit: obey the exact maximum word count given in the user prompt!
   - If the entry is marked reflexive, include the matching reflexive pronoun (mich/mir/dich/dir/sich/uns/euch).
   - Keep vocabulary appropriate for the CEFR level given.

3. "example_en": Natural, idiomatic US English translation of example_de (plain text, no HTML or Markdown, no untranslated German target word).

4. "word_sub_hint": Optional ultra-short grammar hint ONLY when high-value for learners (e.g. case/preposition government like "+ Dat", "+ Akk", "+ Gen", "auf + Akk", "an + Akk", "für + Akk", "über + Akk", "mit + Dat"). Return "" for most words where no extra government hint is needed. Never repeat plural forms or separable dots already shown.

5. "story": A crisp 1-2 sentence plain-English explanation (STRICT MAX 40 words, zero Markdown, zero HTML) written for a practical learner (NOT a linguistics textbook).
   - EXCLUDED ROOTS (marked [excluded] in Parts): You MUST write a non-empty 1-2 sentence story (<= 40 words) with all 3 elements: (1) name the excluded/historical/bound root, (2) state its literal meaning, and (3) explain how it connects to the modern German word.
   - COMPOUNDS & DERIVATIONS: Break down the pieces first, then explain WHY the word means what it does — especially when the modern meaning differs from what the literal parts imply.
   - TRANSPARENT COMPOUNDS: Keep to 1 crisp sentence with zero filler.
   - NO TEXTBOOK JARGON: Never write Proto-Indo-European/Proto-Germanic/PIE *reconstructions, Old/Middle High German, Middle Low German, Old English, Old Saxon, Old Norse, Gothic, Frisian, or gratuitous Dutch cognates (mention Dutch only when Wiktionary explicitly states the word was borrowed as a loanword from Dutch).
   - STRICT HONESTY RULE: NEVER claim an English word is a "cognate" unless that exact English word is explicitly named in the provided Wiktionary text. Never invent fake etymologies. If Wiktionary etymology is "(none available)", you MUST return "". Also return "" if Wiktionary only has ancient reconstructions with no meaning shift, no English cognate, and no clear modern German word family (unless the word has an Excluded Root).

6. "mnemonic": A high-signal 1-sentence plain-text memory hook (zero Markdown), OR "" when unnecessary.
   - Return "" if the word is an obvious English cognate OR a transparent compound whose parts make the meaning obvious.
   - Use everyday modern US English anchors (sound-alike from IPA, vivid bridge for opaque compounds). Never state false spelling claims or restate the definition.

7. "story_source": One single, CONTIGUOUS, verbatim substring (at least 8 characters, never truncated at an unclosed parenthesis) copied word-for-word from the provided Wiktionary etymology text (NO "..." ellipses, NO edits). If "story" is "" or Wiktionary etymology is "(none available)", return "".

Return ONLY valid JSON matching the schema."""

# ---------------------------------------------------------------------------
# Deterministic US English, Classroom-Safe (PG) & Control-Char QA
# ---------------------------------------------------------------------------

_STRICT_UK_SPELLINGS: tuple[str, ...] = (
    "colour",
    "colours",
    "coloured",
    "colouring",
    "colourful",
    "flavour",
    "flavours",
    "flavoured",
    "flavouring",
    "favour",
    "favours",
    "favoured",
    "favouring",
    "favourite",
    "favourites",
    "favourable",
    "unfavourable",
    "honour",
    "honours",
    "honoured",
    "honouring",
    "honourable",
    "dishonour",
    "dishonoured",
    "humour",
    "humours",
    "humoured",
    "labour",
    "labours",
    "laboured",
    "labourer",
    "labourers",
    "neighbour",
    "neighbours",
    "neighbouring",
    "neighbourhood",
    "neighbourhoods",
    "behaviour",
    "behaviours",
    "behavioural",
    "misbehaviour",
    "odour",
    "odours",
    "odourless",
    "rumour",
    "rumours",
    "rumoured",
    "savour",
    "savours",
    "savoured",
    "savoury",
    "vigour",
    "harbour",
    "harbours",
    "armour",
    "armoured",
    "parlour",
    "tumour",
    "tumours",
    "vapour",
    "valour",
    "clamour",
    "centre",
    "centres",
    "centred",
    "centring",
    "theatre",
    "theatres",
    "metre",
    "metres",
    "kilometre",
    "kilometres",
    "centimetre",
    "centimetres",
    "millimetre",
    "millimetres",
    "litre",
    "litres",
    "fibre",
    "fibres",
    "sombre",
    "spectre",
    "calibre",
    "sabre",
    "sabres",
    "meagre",
    "defence",
    "defences",
    "offence",
    "offences",
    "pretence",
    "licence",
    "licences",
    "practise",
    "practised",
    "practising",
    "catalogue",
    "catalogues",
    "catalogued",
    "programme",
    "programmes",
    "cheque",
    "cheques",
    "tyre",
    "tyres",
    "pyjamas",
    "kerb",
    "kerbs",
    "plough",
    "ploughs",
    "draught",
    "draughts",
    "mould",
    "moulds",
    "mouldy",
    "manoeuvre",
    "manoeuvres",
    "storey",
    "storeys",
    "grey",
    "greyish",
    "grey-haired",
    "cosy",
    "cosily",
    "cosiness",
    "mummy",
    "mummies",
    "mum",
    "traveller",
    "travellers",
    "travelling",
    "travelled",
    "cancelled",
    "cancelling",
    "modelling",
    "modelled",
    "labelling",
    "labelled",
    "jewellery",
    "marvellous",
    "combatting",
    "combatted",
    "focussed",
    "focussing",
    "biassed",
    "benefitted",
    "benefitting",
    "counselled",
    "counselling",
    "counsellor",
    "counsellors",
    "quarrelled",
    "signalled",
    "signalling",
    "fuelled",
    "fuelling",
    "skilful",
    "fulfil",
    "fulfils",
    "enrol",
    "enrols",
    "enrolment",
    "woollen",
    "judgement",
    "judgements",
    "acknowledgement",
    "ageing",
    "recognise",
    "recognises",
    "recognised",
    "recognising",
    "realise",
    "realises",
    "realised",
    "realising",
    "organise",
    "organises",
    "organised",
    "organising",
    "organisation",
    "organisations",
    "apologise",
    "apologises",
    "apologised",
    "criticise",
    "criticises",
    "criticised",
    "emphasise",
    "emphasises",
    "emphasised",
    "minimise",
    "maximise",
    "prioritise",
    "summarise",
    "specialise",
    "specialised",
    "analyse",
    "analyses",
    "analysed",
    "analysing",
    "paralyse",
    "paralysed",
    "catalyse",
    "paediatric",
    "oedema",
    "foetus",
    "diarrhoea",
    "anaemia",
    "anaesthesia",
    "oesophagus",
    "sceptic",
    "sceptical",
    "scepticism",
    "artefact",
    "artefacts",
    "aeroplane",
    "aeroplanes",
    "aluminium",
    "per cent",
)
_STRICT_UK_RE = re.compile(
    r"\b(?:"
    + "|".join(
        re.escape(w) for w in sorted(set(_STRICT_UK_SPELLINGS), key=len, reverse=True)
    )
    + r")\b",
    re.IGNORECASE,
)
_STORY_FOREIGN_CITATION_ALLOWLIST = frozenset({"organisation", "analyse", "analyses"})

_CLEAR_UK_IDIOMS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("grammar_school", re.compile(r"\bgrammar school\b", re.IGNORECASE)),
    ("petrol", re.compile(r"\bpetrol\b", re.IGNORECASE)),
    ("lorry", re.compile(r"\blorry\b", re.IGNORECASE)),
    ("bloke", re.compile(r"\bbloke\b", re.IGNORECASE)),
    ("motorway", re.compile(r"\bmotorway\b", re.IGNORECASE)),
    ("trousers", re.compile(r"\btrousers\b", re.IGNORECASE)),
    ("rubbish", re.compile(r"\brubbish\b", re.IGNORECASE)),
    ("fancy_a", re.compile(r"\bFancy a\b")),
    ("high_street", re.compile(r"\bhigh street\b", re.IGNORECASE)),
    ("mobile_phone", re.compile(r"\bmobile phones?\b", re.IGNORECASE)),
    (
        "marquee_tent",
        re.compile(r"\b(?:tent,\s*marquee|marquee,\s*tent)\b", re.IGNORECASE),
    ),
    ("storm_pitch", re.compile(r"\bstorm the pitch\b", re.IGNORECASE)),
    ("rent_hire", re.compile(r"\bto rent,\s*to hire\b", re.IGNORECASE)),
    (
        "flat_apartment",
        re.compile(r"\b(?:apartment,\s*flat|flat,\s*apartment)\b", re.IGNORECASE),
    ),
    (
        "lift_elevator",
        re.compile(r"\b(?:elevator,\s*lift|lift,\s*elevator)\b", re.IGNORECASE),
    ),
    (
        "holiday_vacation",
        re.compile(
            r"\b(?:holiday,\s*vacation|school holidays|summer holidays|winter holiday|"
            r"during the holiday|forward to the holidays)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "football_soccer",
        re.compile(
            r"\b(?:world cup in football|football player|football team)\b",
            re.IGNORECASE,
        ),
    ),
    ("at_university", re.compile(r"\bat university\b", re.IGNORECASE)),
    ("sweets_candy", re.compile(r"\bgreedy for sweets\b", re.IGNORECASE)),
    (
        "tap_faucet",
        re.compile(r"\b(?:tap,\s*faucet|turn off the tap)\b", re.IGNORECASE),
    ),
    (
        "bin_trash",
        re.compile(
            r"\b(?:bin,\s*dumpster|(?:trash|waste) in(?:to)? the bin)\b", re.IGNORECASE
        ),
    ),
    ("timetable_schedule", re.compile(r"\btimetable,\s*schedule\b", re.IGNORECASE)),
    ("toilet_restroom", re.compile(r"\bwhere is the toilet\b", re.IGNORECASE)),
    ("queue_line", re.compile(r"\bline,\s*queue\b", re.IGNORECASE)),
)
_DISAMBIG_UK_IDIOMS_RE = re.compile(r"\b(?:full stop|to hire/lease)\b", re.IGNORECASE)

_PG_CLEAR_EN_RE = re.compile(
    r"\b(?:cock|penis|dick|fuck\w*|shit\w*|bullshit|bitch\w*|cunt|slut|whore|asshole|bastard|"
    r"rape[ds]?|raping|fellatio|having sex|suicide|shot\s+the\s+enemy\s+dead)\b",
    re.IGNORECASE,
)
_PG_CLEAR_DE_RE = re.compile(
    r"\b(?:vergewaltig\w*|haben\s+sex|selbstmord|suizid|erschoss\s+den\s+feind|"
    r"fotze|hure|scheiß\w*|arschloch|fick\w*)\b",
    re.IGNORECASE,
)
_POLITICIAN_PARTY_RE = re.compile(
    r"\b(?:trump|biden|obama|putin|merkel|scholz|habeck|baerbock|weidel|hitler|stalin|mao|"
    r"cdu|csu|spd|afd|fdp|linkspartei|grünen-partei|mag[ae])\b",
    re.IGNORECASE,
)


def strip_control_chars(text: str) -> str:
    """Remove ASCII DEL (0x7f) and non-whitespace ASCII control characters, normalizing spaces."""
    if not text:
        return ""
    cleaned = _CONTROL_CHAR_RE.sub("", text)
    cleaned = cleaned.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    return _WS_RE.sub(" ", cleaned).strip()


def verify_us_english(text: str, *, field: str = "definition") -> tuple[bool, str]:
    """Enforce US English spelling and idioms while preserving US-acceptable F02b variants."""
    raw = (text or "").strip()
    if not raw:
        return True, "ok"

    for m in _STRICT_UK_RE.finditer(raw):
        word = m.group(0)
        if field == "story" and word.lower() in _STORY_FOREIGN_CITATION_ALLOWLIST:
            continue
        return False, f"uk_spelling:{word.lower()}"

    if field in {"definition", "example_en", "disambig_hint"}:
        for label, pat in _CLEAR_UK_IDIOMS:
            if pat.search(raw):
                return False, f"uk_idiom:{label}"
    if field == "disambig_hint":
        m_di = _DISAMBIG_UK_IDIOMS_RE.search(raw)
        if m_di:
            return False, f"uk_idiom:{m_di.group(0).lower()}"

    return True, "ok"


def verify_classroom_safe(
    definition: str,
    example_de: str,
    example_en: str,
    *,
    story: str = "",
    mnemonic: str = "",
) -> tuple[bool, str]:
    """Enforce strict Classroom-Safe (PG) rules (REQ-CARD-05) while preserving neutral F03b vocabulary."""
    de_plain = _BOLD_MD_SPAN_RE.sub(r"\1", _HTML_TAG_RE.sub("", example_de or ""))
    en_bundle = " || ".join(p for p in (definition, example_en, story, mnemonic) if p)

    m_en = _PG_CLEAR_EN_RE.search(en_bundle)
    if m_en:
        return False, f"pg_en:{m_en.group(0).lower()}"

    m_de = _PG_CLEAR_DE_RE.search(de_plain)
    if m_de:
        return False, f"pg_de:{m_de.group(0).lower()}"

    m_pol = _POLITICIAN_PARTY_RE.search(f"{de_plain} || {en_bundle}")
    if m_pol:
        return False, f"pg_politics:{m_pol.group(0).lower()}"

    return True, "ok"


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
Given a group of German words with the same part of speech that share a similar English meaning, return a JSON object mapping each German canonical_key to a very short US English disambiguation hint (STRICT MAX 48 characters) shown on the English front of the flashcard so the learner knows WHICH German word is expected without giving away the answer!
Rules:
- NEVER include the target German word itself, its stem, any German compound containing the target word, or any root contained inside the target word!
- NEVER include noun grammatical gender (der/die/das/masc/fem/neut) or redundant bare POS labels (noun/verb/adj/adv) — the card topbar already shows POS. Informative subtypes like "separable verb" or "subordinating conjunction" are allowed.
- NEVER repeat the English definition verbatim. Use US English only (no "full stop" or "to hire/lease").
- You MAY name unrelated competing German peers after "not:" (e.g. "formal · not: reden" or "to know a fact · not: kennen").
- Keep it crisp, helpful, plain text (no HTML/Markdown), and strictly <= 48 characters.
Return ONLY valid JSON object mapping canonical_key -> hint string."""


class TransportAbortError(RuntimeError):
    """Raised after consecutive transport/5xx failures so we abort cleanly without writing partial output."""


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


_TRANSLIT_CHARS: dict[str, str] = {
    # Old Germanic / Latin ligatures & special letters
    "þ": "th",
    "Þ": "Th",
    "ð": "d",
    "Ð": "D",
    "œ": "oe",
    "Œ": "Oe",
    "æ": "ae",
    "Æ": "Ae",
    "ø": "o",
    "Ø": "O",
    "ł": "l",
    "Ł": "L",
    "đ": "d",
    "Đ": "D",
    "ı": "i",
    # Greek alphabet (base letters; diacritics stripped via NFD before lookup)
    "α": "a",
    "Α": "A",
    "β": "b",
    "Β": "B",
    "γ": "g",
    "Γ": "G",
    "δ": "d",
    "Δ": "D",
    "ε": "e",
    "Ε": "E",
    "ζ": "z",
    "Ζ": "Z",
    "η": "e",
    "Η": "E",
    "θ": "th",
    "Θ": "Th",
    "ι": "i",
    "Ι": "I",
    "κ": "k",
    "Κ": "K",
    "λ": "l",
    "Λ": "L",
    "μ": "m",
    "Μ": "M",
    "ν": "n",
    "Ν": "N",
    "ξ": "x",
    "Ξ": "X",
    "ο": "o",
    "Ο": "O",
    "π": "p",
    "Π": "P",
    "ρ": "r",
    "Ρ": "R",
    "σ": "s",
    "ς": "s",
    "Σ": "S",
    "τ": "t",
    "Τ": "T",
    "υ": "y",
    "Υ": "Y",
    "φ": "ph",
    "Φ": "Ph",
    "χ": "ch",
    "Χ": "Ch",
    "ψ": "ps",
    "Ψ": "Ps",
    "ω": "o",
    "Ω": "O",
}

_EXCLUDED_STATUSES = frozenset(
    {"skipped_low_freq", "archaic_or_bound", "skipped_opaque"}
)
_STORY_MARKDOWN_RE = re.compile(
    r"(?:\*\*[^*]+\*\*|\*[^*\s][^*]*[^*\s]\*|`[^`]+`|\[[^\]]+\]\([^)]+\)|^#{1,6}\s)",
    re.MULTILINE,
)
_PIE_PGMC_RE = re.compile(
    r"(?:\bProto-Indo-European\b|\bProto-Germanic\b|\bProto-West\s+Germanic\b|"
    r"\bUrindogermanisch\b|\bUrgermanisch\b|\bPIE\b|\*[a-zäöüāēīōūþð]{2,})",
    re.IGNORECASE,
)
_TEXTBOOK_JARGON_RE = re.compile(
    r"\b(?:Old English|Old High German|Middle High German|Middle Low German|"
    r"Old Saxon|Old Norse|Gothic|Frisian)\b",
    re.IGNORECASE,
)
_DUTCH_COGNATE_RE = re.compile(
    r"\b(?:cognate|related)\b[^.]{0,30}\bDutch\b|\bDutch\s+word\b",
    re.IGNORECASE,
)
_MEANING_CUE_RE = re.compile(
    r"(?:meaning|means|meant|literally|word\s+for|from\s+the\s+root\s+for|"
    r"signifying|denoting|translated\s+as|\([^)]{2,}\)|'[^']{2,}'|\"[^\"]{2,}\")",
    re.IGNORECASE,
)
_PROPER_PLACE_ROOTS = frozenset(
    {
        "England",
        "Frankfurt",
        "Köln",
        "Bonn",
        "Dresden",
        "London",
        "Zürich",
        "Mainz",
        "Augsburg",
    }
)
_TRANSLIT_EQUIV: dict[str, tuple[str, ...]] = {
    "δῆμος": ("demos",),
    "Prinzess": ("princesse", "prinzess"),
    "be- -en": ("be-",),
    "Spiel/spielen": ("spiel",),
    "Bericht erstatten": ("bericht", "erstatten"),
}


def _clean_etym_text(text: str) -> str:
    """Normalize punctuation and transliterate Greek/Old-Germanic/diacritic glyphs while keeping German äöüß.

    Prevents silent deletion of non-ASCII bases (e.g. grc:δῆμος -> grc:demos, *þankōną -> *thankona,
    gehœren -> gehoeren) and avoids llama.cpp GBNF loops on rare multi-byte UTF-8 codepoints.
    """
    t = unicodedata.normalize("NFKC", strip_control_chars(text or ""))
    t = (
        t.replace("’", "'")
        .replace("‘", "'")
        .replace("“", '"')
        .replace("”", '"')
        .replace("„", '"')
    )
    t = t.replace("–", "-").replace("—", "-").replace("…", "...")
    out: list[str] = []
    for ch in t:
        if ch in _KEEP_GERMAN_CHARS:
            out.append(ch)
        elif ord(ch) < 128:
            if ord(ch) >= 32 and ord(ch) != 127:
                out.append(ch)
        elif ch in _TRANSLIT_CHARS:
            out.append(_TRANSLIT_CHARS[ch])
        else:
            decomp = unicodedata.normalize("NFD", ch)
            pieces: list[str] = []
            for c in decomp:
                if c in _TRANSLIT_CHARS:
                    pieces.append(_TRANSLIT_CHARS[c])
                elif ord(c) < 128 and ord(c) >= 32:
                    pieces.append(c)
            if pieces:
                out.append("".join(pieces))
    return _WS_RE.sub(" ", "".join(out)).strip()


def _normalize_for_quote_check(text: str) -> str:
    return _clean_etym_text(text)


def excluded_roots_for_item(item: PlannedItem) -> list[str]:
    """Return all Excluded Root surface names from `item.lexical_parts`."""
    out: list[str] = []
    for p in item.lexical_parts:
        status = p.get("status", "")
        role = p.get("role", "")
        if status in _EXCLUDED_STATUSES or role == "excluded":
            name = (p.get("part") or p.get("text") or "").strip()
            if name:
                out.append(name)
    return out


def _gloss_tokens(glosses: list[str]) -> set[str]:
    toks: set[str] = set()
    for g in glosses:
        for w in re.findall(r"[a-z]{4,}", (g or "").lower()):
            toks.add(w)
    return toks


def _select_best_wiki_entry(
    entries: list[Any],
    *,
    expected_pos: str | None = None,
    hint_glosses: list[str] | None = None,
) -> Any | None:
    """Pick the best matching Wiktionary entry with non-empty etymology using POS and gloss alignment."""
    candidates = [e for e in entries if getattr(e, "etymology_text", "")]
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]

    hint_toks = _gloss_tokens(hint_glosses or [])

    def _score(entry: Any) -> tuple[int, int, int]:
        pos_match = (
            1 if (expected_pos and getattr(entry, "pos", "") == expected_pos) else 0
        )
        entry_toks = _gloss_tokens(list(getattr(entry, "glosses", []) or []))
        # Count exact token overlap or strong shared 5-char stem (e.g. 'modernity' <-> 'modern')
        overlap = len(hint_toks & entry_toks)
        if not overlap and hint_toks and entry_toks:
            for ht in hint_toks:
                for et in entry_toks:
                    if len(et) >= 5 and (ht.startswith(et) or et.startswith(ht)):
                        overlap += 1
        # Slight tiebreak preference for non-obscure/longer etymology
        etym_len = min(len(getattr(entry, "etymology_text", "") or ""), 500)
        return (pos_match, overlap, etym_len)

    return max(candidates, key=_score)


def resolve_etymology_context(item: PlannedItem, wiki: WiktionaryIndex | None) -> str:
    """Return cleaned Wiktionary etymology plus POS-aware 1-hop base & Excluded Root etymology."""
    parts: list[str] = []
    base_etym = (item.etymology_text or "").strip()
    if base_etym:
        parts.append(_clean_etym_text(base_etym))

    if wiki is not None:
        # Each tuple: (word, expected_pos, hint_glosses)
        follow_specs: list[tuple[str, str | None, list[str]]] = []
        m = _SEE_REF_RE.match(base_etym)
        if m:
            follow_specs.append((m.group(1), None, list(item.glosses)))

        for p in item.lexical_parts:
            pw = (p.get("part") or p.get("text") or "").strip()
            if not pw:
                continue
            status = p.get("status", "")
            role = p.get("role", "")
            is_excluded = status in _EXCLUDED_STATUSES or role == "excluded"
            should_follow = is_excluded or (
                len(base_etym) < 40 and item.kind in {"derivation", "compound"}
            )
            if not should_follow:
                continue
            p_pos = p.get("part_pos") or p.get("pos")
            if not p_pos:
                ref = p.get("canonical_key") or p.get("ref") or ""
                if "|" in ref:
                    ref_parts = ref.split("|")
                    if len(ref_parts) >= 2 and ref_parts[1]:
                        p_pos = ref_parts[1]
            p_glosses: list[str] = []
            if p.get("part_gloss"):
                p_glosses.append(str(p["part_gloss"]))
            if p.get("gloss"):
                p_glosses.append(str(p["gloss"]))
            p_glosses.extend(item.glosses)
            follow_specs.append((pw, p_pos, p_glosses))

        seen = {item.lemma.lower()}
        for fw, expected_pos, hint_glosses in follow_specs:
            clean_fw = re.sub(r"^[a-z]{2,3}:", "", fw).strip()
            if not clean_fw or clean_fw.lower() in seen:
                continue
            seen.add(clean_fw.lower())
            entries = wiki.lookup_exact(
                clean_fw, include_inflections=False
            ) or wiki.lookup(clean_fw, include_inflections=False)
            best = _select_best_wiki_entry(
                entries, expected_pos=expected_pos, hint_glosses=hint_glosses
            )
            if best is not None and best.etymology_text:
                gloss = f" ({'; '.join(best.glosses[:2])})" if best.glosses else ""
                parts.append(
                    _clean_etym_text(
                        f"Base word {clean_fw}{gloss}: {best.etymology_text}"
                    )
                )

    return "\n".join(p for p in parts if p)


def _is_truncated_quote(src: str) -> bool:
    """Detect broken trailing-punctuation fragments such as 'ver- (' or 'From ver- ('."""
    s = src.strip()
    if not s:
        return True
    if s.endswith(("(", "[", "{", ":")):
        return True
    return s.count("(") > s.count(")") or s.count("[") > s.count("]")


def verify_quote(
    story_source: str,
    wiktionary_context: str,
    story: str = "",
    *,
    kind: str = "simple",
    has_excluded_root: bool = False,
) -> tuple[bool, str]:
    """Hardened deterministic check that story_source appears verbatim in Wiktionary context.

    Closes REQ-CARD-14 (empty story with non-empty source), enforces >= 8 char non-truncated quotes,
    closes the empty-etymology compound loophole, and requires verified stories on Excluded Root cards.
    """
    etym = _normalize_for_quote_check(wiktionary_context)
    src = _normalize_for_quote_check(story_source)

    if not story.strip():
        if src:
            return False, "nonempty_source_with_empty_story"
        if has_excluded_root:
            return False, "missing_story_for_excluded_root"
        return True, "empty_story"

    if not etym:
        if kind == "simple":
            return False, "story_without_etymology_for_simple_word"
        return False, "story_without_etymology"

    if not src or len(src) < 8:
        return False, "missing_or_too_short_story_source"

    if _is_truncated_quote(src):
        return False, "truncated_story_source"

    if src in etym:
        return True, "exact_match"

    if src.lower() in etym.lower():
        return True, "case_insensitive_match"

    return False, "quote_not_found_in_wiktionary"


def count_sentences(text: str) -> int:
    """Count sentences in English prose, ignoring common abbreviations and ellipses."""
    t = (text or "").strip()
    if not t:
        return 0
    masked = re.sub(r"\b(?:e\.g|i\.e|etc|vs|cf|ca|St|Mr|Mrs|Dr|Prof)\.", "ABBR", t)
    masked = masked.replace("...", "ELLIPSIS")
    parts = [p.strip() for p in re.split(r"[.!?]+(?:\s+|$)", masked) if p.strip()]
    return len(parts)


def verify_story(
    story: str,
    *,
    excluded_roots: list[str] | None = None,
) -> tuple[bool, str]:
    """Deterministic QA gate for Story prose (REQ-CARD-09, REQ-CARD-10, REQ-CARD-11)."""
    raw = (story or "").strip()
    excl = [r.strip() for r in (excluded_roots or []) if r and r.strip()]

    if not raw:
        if excl:
            return False, "missing_story_for_excluded_root"
        return True, "empty_story"

    if "\ufffd" in raw or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        return False, "invalid_chars_in_story"
    if validate_no_raw_html(raw):
        return False, "raw_html_in_story"
    if _STORY_MARKDOWN_RE.search(raw) or validate_plain_text_no_markdown(raw):
        return False, "markdown_in_story"

    words = raw.split()
    if len(words) > 40:
        return False, f"story_too_long:{len(words)}>40"
    n_sent = count_sentences(raw)
    if n_sent > 2:
        return False, f"story_too_many_sentences:{n_sent}>2"

    story_no_md = re.sub(r"\*[A-Za-z]+\*", "", raw)
    if _PIE_PGMC_RE.search(story_no_md):
        return False, "story_pie_or_pgmc_jargon"
    if _TEXTBOOK_JARGON_RE.search(raw):
        return False, "story_textbook_jargon"
    if _DUTCH_COGNATE_RE.search(raw):
        return False, "story_spurious_dutch_cognate"

    us_ok, us_reason = verify_us_english(raw, field="story")
    if not us_ok:
        return False, us_reason

    if excl:
        raw_low = raw.lower()
        for root_name in excl:
            clean_en = re.sub(r"^[a-z]{2,3}:", "", root_name).strip()
            translit_en = _clean_etym_text(clean_en).lower()
            ascii_en = clean_en.translate(
                str.maketrans("āēīōūĀĒĪŌŪéèê", "aeiouAEIOUeee")
            ).lower()
            cands = {clean_en.lower(), ascii_en, translit_en}
            cands.update(_TRANSLIT_EQUIV.get(clean_en, ()))
            cands = {c for c in cands if c}
            if not any(c in raw_low for c in cands):
                return False, f"excluded_story_missing_root:{root_name}"
        if not any(
            r in _PROPER_PLACE_ROOTS for r in excl
        ) and not _MEANING_CUE_RE.search(raw):
            return False, "excluded_story_missing_literal_meaning"
        if len(words) < 10:
            return False, f"excluded_story_too_short:{len(words)}<10"

    return True, "ok"


_LANGUAGE_ADJS = frozenset(
    {
        "deutsch",
        "englisch",
        "französisch",
        "spanisch",
        "russisch",
        "chinesisch",
        "japanisch",
        "italienisch",
        "polnisch",
        "arabisch",
        "türkisch",
        "griechisch",
        "portugiesisch",
        "niederländisch",
        "lateinisch",
    }
)

_SEP_PREFIX_SET = frozenset(
    {
        "ab",
        "an",
        "auf",
        "aus",
        "bei",
        "dar",
        "ein",
        "empor",
        "entgegen",
        "fort",
        "her",
        "herab",
        "heran",
        "herauf",
        "heraus",
        "herbei",
        "herein",
        "herüber",
        "herum",
        "herunter",
        "hervor",
        "hin",
        "hinab",
        "hinauf",
        "hinaus",
        "hinein",
        "hinüber",
        "hinunter",
        "hinweg",
        "hinzu",
        "los",
        "mit",
        "nach",
        "nieder",
        "statt",
        "teil",
        "über",
        "um",
        "unter",
        "vor",
        "voran",
        "voraus",
        "vorbei",
        "vorher",
        "vorüber",
        "weg",
        "weiter",
        "wieder",
        "zu",
        "zurecht",
        "zurück",
        "zusammen",
    }
)

_TRUE_SWISS_SS_RE = re.compile(
    r"\b(?:ausser|Ausser|Grösse|Grössen|Strasse|Strassen|gross|grosse|grossen|grosser|grosses|"
    r"heiss|heisse|heissen|Fuss|Fussball|Draussen|draussen|Massnahme|Massnahmen|"
    r"schliessen|geniessen|fliessen|giessen|stossen|heissen)\b"
)
_PRE_1996_SZ_RE = re.compile(
    r"\b(?:daß|muß|mußte|mußten|läßt|wußte|wußten|paßt|paßte|faßt|faßte|haßt|haßte|"
    r"fluß|schluß|kuß|nuß|biß|riß)\b",
    re.IGNORECASE,
)
_REFL_PRONS = frozenset({"mich", "mir", "dich", "dir", "sich", "uns", "euch"})
_CORREL_CONJS = frozenset({"sowohl", "weder", "entweder"})
_HTML_BOLD_SPAN_RE = re.compile(
    r"<\s*(?:b|strong)\s*>(.*?)<\s*/\s*(?:b|strong)\s*>", re.IGNORECASE
)
_NOUN_ARTICLE_BOLD_RE = re.compile(
    r"\b(?i:der|die|das|ein|eine|einen|einem|einer|eines|dieser|diese|dieses|diesen|diesem)\s+"
    r"(?:[a-zäöüß]+\s+)?\*\*([^*]+)\*\*"
)
_ENGLISH_EXACT_COGNATES = frozenset(
    {
        "fair",
        "global",
        "ideal",
        "optimal",
        "blind",
        "neutral",
        "transparent",
        "berliner",
        "pole",
        "londoner",
    }
)


def html_bold_to_markdown(example_de: str) -> str:
    """Convert balanced <b>/<strong> tags in example_de to canonical Markdown **...** bolding."""
    raw = strip_control_chars(example_de or "")
    if not raw:
        return ""
    return _HTML_BOLD_SPAN_RE.sub(r"**\1**", raw)


def _candidate_forms_for_item(
    item: PlannedItem, wiki: WiktionaryIndex | None
) -> set[str]:
    """Collect all valid exact-case surface forms for an item from morph + Wiktionary form_of."""
    forms: set[str] = {item.lemma}
    morph = item.morph or {}

    if item.pos == "noun":
        if morph.get("adjectival") or morph.get("genitive") == item.lemma + "s":
            adj_base: str | None = None
            if item.lemma.endswith(("er", "es", "en")) and len(item.lemma) >= 4:
                adj_base = item.lemma[:-1]
            elif item.lemma.endswith("e") and len(item.lemma) >= 3:
                adj_base = item.lemma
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
                    if tok[0].isupper():
                        forms.add(tok)
    elif item.pos == "verb":
        pres = morph.get("present") or {}
        if not pres and isinstance(morph.get("conjugation"), dict):
            pres = morph["conjugation"].get("present") or {}
        for v in pres.values():
            if isinstance(v, str) and v:
                forms.add(v)
        for k in ("preterite", "participle"):
            v = morph.get(k)
            if not v and isinstance(morph.get("conjugation"), dict):
                v = morph["conjugation"].get(k)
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
            base = item.lemma.removesuffix("e")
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
        "unser": {"unser", "unsere", "unseren", "unserem", "unserer", "unseres"},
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


def _normalize_example_de_bolding(example_de: str) -> tuple[bool, str, str]:
    """Validate ExampleDE markup (Markdown **...** or legacy HTML <b>...</b>) and normalize to **...**."""
    raw = example_de or ""
    if "&lt;" in raw or "&gt;" in raw:
        return False, "escaped_html_in_example", ""

    has_angle = "<" in raw or ">" in raw
    has_md = "*" in raw or "_" in raw

    if has_angle and has_md:
        return False, "mixed_html_and_markdown_in_example", ""

    if has_angle:
        html_ok, html_reason = check_example_de_html(raw)
        if not html_ok:
            return False, html_reason, ""
        # Check for adjacent split HTML bold tags like <b>hinzu</b><b>fügen</b>
        spans = list(_HTML_BOLD_SPAN_RE.finditer(raw))
        for i in range(len(spans) - 1):
            if spans[i].end() == spans[i + 1].start():
                return False, "adjacent_split_bold", ""
        normalized = _HTML_BOLD_SPAN_RE.sub(r"**\1**", raw)
        return True, "ok", normalized

    md_errs = validate_markdown_syntax(raw)
    if md_errs:
        return False, f"invalid_markdown:{md_errs[0]}", ""
    # Only **...** bold is allowed in example_de (no italic * or _ markers)
    stripped_bold = _BOLD_MD_SPAN_RE.sub("", raw)
    if "*" in stripped_bold or "_" in stripped_bold:
        return False, "non_bold_markdown_in_example", ""
    return True, "ok", raw


def _separable_stem_forms(item: PlannedItem, wiki: WiktionaryIndex | None) -> set[str]:
    morph = item.morph or {}
    stem = (morph.get("sep_stem") or "").strip()
    if not stem:
        return set()
    stem_forms: set[str] = {stem}
    pres = morph.get("present") or {}
    if not pres and isinstance(morph.get("conjugation"), dict):
        pres = morph["conjugation"].get("present") or {}
    for v in pres.values():
        if isinstance(v, str) and " " in v:
            stem_forms.add(v.split()[0])
    pret = morph.get("preterite") or ""
    if not pret and isinstance(morph.get("conjugation"), dict):
        pret = morph["conjugation"].get("preterite") or ""
    if isinstance(pret, str) and " " in pret:
        stem_forms.add(pret.split()[0])
    if wiki is not None:
        stem_forms.update(wiki.get_forms_for_lemma(stem))
    return stem_forms


def verify_example_de(
    item: PlannedItem,
    example_de: str,
    wiki: WiktionaryIndex | None,
) -> tuple[bool, str]:
    """Hardened deterministic QA gate for ExampleDE (REQ-CARD-06, REQ-CARD-07, REQ-CARD-08):
    - Accepts canonical Markdown **...** or balanced legacy HTML <b>...</b> (never mixed/malformed)
    - Rejects ASCII DEL (\\x7f), control chars, replacement char, Swiss ss, pre-1996 ß
    - Enforces rank-based CEFR word-count ceiling (F08 guardrail)
    - Validates bolded spans directly: exact whole-word bolding (no partial bold, no adjacent split bold,
      no extraneous determiner/adjective noun bolds, no unrelated extra bolds)
    - Validates target lemma match INSIDE bolded span(s), including separable stem + exact lowercase prefix
    - Rejects detached-prefix inseparable/simple verbs (via Wiktionary lookup, preserving #2697 schnellen)
    - Rejects lowercased language adjectives after lernen/sprechen/verstehen/können
    - Rejects broken duplicate verbs / double 'sich' while preserving dual-sense adjectives (#2959 sauer)
    - Validates noun gender/article agreement before bolded lemma
    """
    raw = example_de or ""
    if "\ufffd" in raw or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        return False, "invalid_chars_in_example"

    mk_ok, mk_reason, md_de = _normalize_example_de_bolding(raw)
    if not mk_ok:
        return False, mk_reason

    md_de = md_de.strip()
    plain = _BOLD_MD_SPAN_RE.sub(r"\1", md_de).strip()
    if not plain:
        return False, "empty_example"
    if "  " in plain:
        return False, "double_space_in_example"
    if not plain[0].isupper() and plain[0] not in '„"»«':
        return False, "lowercase_start_in_example"
    if plain[-1] not in '.!?"“»«':
        return False, "missing_end_punct_in_example"
    # German has no standalone single-letter lowercase words (catches rare tokenizer space-drop glitches)
    if re.search(r"(?:^|\s)[a-zäöüß](?:\s|$)", plain):
        return False, "broken_single_letter_token"

    m_swiss = _TRUE_SWISS_SS_RE.search(plain)
    if m_swiss:
        return False, f"swiss_ss:{m_swiss.group(0)}"
    m_pre96 = _PRE_1996_SZ_RE.search(plain)
    if m_pre96:
        return False, f"pre_1996_sz:{m_pre96.group(0)}"

    tokens = _WORD_TOK_RE.findall(plain)
    if not tokens:
        return False, "no_word_tokens"

    _, max_words = cefr_band_for_rank(item.freq_rank, item.position)
    if len(tokens) > max_words:
        return False, f"too_long:{len(tokens)}>{max_words}"

    # Extract bold spans with raw boundaries and plain-text character offsets
    bold_spans: list[tuple[int, int, str, int]] = []
    plain_cursor = 0
    raw_cursor = 0
    for m in _BOLD_MD_SPAN_RE.finditer(md_de):
        plain_cursor += m.start() - raw_cursor
        inner = m.group(1)
        bold_spans.append((m.start(), m.end(), inner, plain_cursor))
        plain_cursor += len(inner)
        raw_cursor = m.end()

    if not bold_spans:
        return False, "missing_bold_target"

    morph = item.morph or {}
    is_sep = item.pos == "verb" and bool(morph.get("separable"))
    is_noun = item.pos == "noun"
    is_cap_pron = item.lemma == "Sie"

    # Check every bold span for empty, partial-word, adjacent split, or multiword noun bolding
    for idx, (st, en, inner, _pstart) in enumerate(bold_spans):
        if not inner.strip():
            return False, "empty_bold_span"
        if idx + 1 < len(bold_spans) and en == bold_spans[idx + 1][0]:
            return False, "adjacent_split_bold"
        before_ch = md_de[st - 1] if st > 0 else ""
        after_ch = md_de[en] if en < len(md_de) else ""
        if (before_ch and before_ch.isalpha()) or (after_ch and after_ch.isalpha()):
            return False, f"partial_bold:{inner}"
        if is_noun and " " in inner.strip() and " " not in item.lemma:
            return False, f"multiword_noun_bold:{inner}"

    # Broken duplicate reflexive 'sich' or broken duplicate bolded verb (#3853 frischen, #4567 bahnen)
    toks_lower = [t.lower() for t in tokens]
    if toks_lower.count("sich") >= 2:
        return False, "duplicate_reflexive_sich"
    if (
        item.pos == "verb"
        and len(bold_spans) >= 2
        and bold_spans[0][2].lower() == bold_spans[1][2].lower()
    ):
        return False, "duplicate_bolded_verb"

    # Reflexive pronoun requirement
    if (
        item.pos == "verb"
        and morph.get("reflexive")
        and not _REFLEXIVE_PRON_RE.search(plain)
    ):
        return False, "missing_reflexive_pronoun"

    # Language adjective used ungrammatically as lowercase noun (#0215 deutsch etc.)
    if (
        item.pos == "adj"
        and item.lemma in _LANGUAGE_ADJS
        and re.search(
            rf"\b(?:lerne|lernt|lernen|spreche|spricht|sprechen|verstehe|versteht|kann|können)\b"
            rf".*\b{re.escape(item.lemma)}\b",
            plain,
        )
    ):
        return False, f"lowercase_language_adj:{item.lemma}"

    # Noun gender/article agreement check (#2899 Fakt, #1189 Moment, #1412 Gute, #3308 Level, #4038 Logo)
    if is_noun:
        g = item.disambiguator or morph.get("gender", "")
        m_art = _NOUN_ARTICLE_BOLD_RE.search(md_de)
        if m_art:
            art = re.match(r"[A-Za-z]+", m_art.group(0)).group(0).lower()  # type: ignore[union-attr]
            bword = m_art.group(1).strip()
            if bword == item.lemma:
                if g == "n" and (
                    art == "einen" or (art in {"der", "dieser"} and m_art.start() == 0)
                ):
                    return False, f"noun_gender_mismatch:{g}:{art}"
                if g == "m" and art in {"das", "dieses", "eine"}:
                    return False, f"noun_gender_mismatch:{g}:{art}"
                if g == "f" and art in {"das", "einen", "dieses", "diesen"}:
                    return False, f"noun_gender_mismatch:{g}:{art}"
                if g in {"m", "n"} and art == "die" and not morph.get("plural"):
                    return False, f"noun_gender_mismatch:{g}:{art}"

    # Detached-prefix inseparable/simple verb detection (F06, preserving #2697 schnellen)
    if item.pos == "verb" and not is_sep and wiki is not None and len(tokens) >= 2:
        candidate_prefs: list[str] = []
        if len(bold_spans) >= 2 and bold_spans[1][2].strip().lower() in _SEP_PREFIX_SET:
            candidate_prefs.append(bold_spans[1][2].strip().lower())
        last_tok = tokens[-1]
        if (
            last_tok.islower()
            and last_tok in _SEP_PREFIX_SET
            and last_tok != item.lemma.lower()
            and last_tok not in candidate_prefs
        ):
            candidate_prefs.append(last_tok)
        for cp in candidate_prefs:
            entries = wiki.lookup_exact(cp + item.lemma, include_inflections=False)
            if any(
                e.pos == "verb" and (e.morph or {}).get("separable") for e in entries
            ):
                return False, f"detached_prefix_inseparable_verb:{cp}{item.lemma}"

    valid_forms = _candidate_forms_for_item(item, wiki)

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
        return (
            not is_noun
            and not is_cap_pron
            and form[0].islower()
            and is_sentence_initial(char_start)
            and tok == form[0].upper() + form[1:]
        )

    def span_matches_any_form(inner: str, pstart: int, forms: set[str]) -> bool:
        inner_clean = inner.strip()
        for form in forms:
            if token_matches_form(inner_clean, pstart, form):
                return True
        return False

    # Separable verb bolding & target verification
    if is_sep:
        prefix = (morph.get("sep_prefix") or "").strip()
        stem = (morph.get("sep_stem") or "").strip()
        if len(bold_spans) > 2:
            return False, f"too_many_bolds_separable:{len(bold_spans)}"
        if len(bold_spans) == 1:
            inner0, pstart0 = bold_spans[0][2].strip(), bold_spans[0][3]
            if prefix and prefix.lower() not in inner0.lower():
                return False, f"separable_missing_prefix_bold:{inner0}"
            if span_matches_any_form(inner0, pstart0, valid_forms):
                return True, "exact_or_inflected_match"
            return False, f"target_not_found_in_bold:{item.lemma}"
        # Exactly 2 bold spans: must be finite stem + exact lowercase prefix (never capitalized noun!)
        b0, p0 = bold_spans[0][2].strip(), bold_spans[0][3]
        b1, p1 = bold_spans[1][2].strip(), bold_spans[1][3]
        if (
            prefix
            and b0.lower() == prefix.lower()
            and b1.lower().startswith(prefix.lower())
        ):
            return False, "separable_preposition_plus_fused_verb"
        if not prefix or b1 != prefix:
            return False, f"separable_second_bold_not_prefix:{b1}"
        if not stem:
            return False, f"separable_missing_stem_meta:{item.lemma}"
        stem_forms = _separable_stem_forms(item, wiki)
        if span_matches_any_form(b0, p0, stem_forms):
            return True, "separable_discontinuous_match"
        return False, f"separable_stem_not_matched:{b0}"

    # Non-separable cards: validate bold count and require target match INSIDE bolded span(s)
    if len(bold_spans) == 1:
        inner0, pstart0 = bold_spans[0][2].strip(), bold_spans[0][3]
        if span_matches_any_form(inner0, pstart0, valid_forms):
            return True, "exact_or_inflected_match"
        # Allow reflexive verb bolding "<verb> <refl>" or "<refl> <verb>" in one span
        if item.pos == "verb" and " " in inner0:
            parts = inner0.split()
            if len(parts) == 2 and any(p.lower() in _REFL_PRONS for p in parts):
                verb_part = parts[1] if parts[0].lower() in _REFL_PRONS else parts[0]
                verb_offset = pstart0 + (
                    len(parts[0]) + 1 if parts[0].lower() in _REFL_PRONS else 0
                )
                if span_matches_any_form(verb_part, verb_offset, valid_forms):
                    return True, "exact_or_inflected_match"
        return False, f"target_not_found_in_bold:{item.lemma}"

    if len(bold_spans) == 2:
        b0, p0 = bold_spans[0][2].strip(), bold_spans[0][3]
        b1, p1 = bold_spans[1][2].strip(), bold_spans[1][3]
        # 1. Correlative conjunctions (sowohl ... als auch, weder ... noch, entweder ... oder)
        if item.lemma.lower() in _CORREL_CONJS and (
            span_matches_any_form(b0, p0, valid_forms)
            or span_matches_any_form(b1, p1, valid_forms)
        ):
            return True, "correlative_conj_match"
        # 2. Reflexive verb bolding verb + reflexive pronoun separately
        if item.pos == "verb":
            if b0.lower() in _REFL_PRONS and span_matches_any_form(b1, p1, valid_forms):
                return True, "reflexive_verb_bold_match"
            if b1.lower() in _REFL_PRONS and span_matches_any_form(b0, p0, valid_forms):
                return True, "reflexive_verb_bold_match"
        # 3. Dual-sense identical adjective/adverb bolding (#2959 sauer guardrail)
        if (
            item.pos in {"adj", "adv"}
            and span_matches_any_form(b0, p0, valid_forms)
            and span_matches_any_form(b1, p1, valid_forms)
        ):
            return True, "dual_sense_match"

    return False, f"extra_bold_spans:{len(bold_spans)}"


def verify_example_en(
    item: PlannedItem,
    example_en: str,
    *,
    definition: str = "",
) -> tuple[bool, str]:
    """Deterministic QA gate for ExampleEN: non-empty plain US English with no German target leaks."""
    raw = example_en or ""
    if not raw.strip():
        return False, "empty_example_en"
    if "\ufffd" in raw or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        return False, "invalid_chars_in_example_en"
    if validate_no_raw_html(raw):
        return False, "raw_html_in_example_en"
    if validate_plain_text_no_markdown(raw):
        return False, "markdown_in_example_en"

    us_ok, us_reason = verify_us_english(raw, field="example_en")
    if not us_ok:
        return False, us_reason

    lemma = item.lemma
    lemma_l = lemma.lower()
    if (
        item.make_prod
        and len(lemma) >= 3
        and lemma_l not in _ENGLISH_EXACT_COGNATES
        and re.search(rf"\b{re.escape(lemma)}\b", raw)
    ):
        has_umlaut = bool(re.search(r"[äöüÄÖÜß]", lemma))
        in_def = lemma_l in (definition or "").lower()
        if has_umlaut or (lemma[0].isupper() and not in_def):
            return False, f"example_en_german_leak:{lemma}"

    return True, "ok"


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
        lines.append(
            "Reflexive: YES (must use mich/mir/dich/dir/sich/uns/euch in example_de)"
        )
    if item.glosses:
        lines.append(f"Wiktionary glosses: {'; '.join(item.glosses[:5])}")
    lines.append(f"Kind: {item.kind}")

    parts_desc: list[str] = []
    prefixes = [
        aff
        for aff in item.bound_affixes
        if aff.endswith("-") and not aff.startswith("-")
    ]
    suffixes = [
        aff
        for aff in item.bound_affixes
        if not (aff.endswith("-") and not aff.startswith("-"))
    ]
    for aff in prefixes:
        parts_desc.append(f"{aff} [prefix]")
    for p in item.lexical_parts:
        pt = p.get("part", "")
        pg = p.get("part_gloss", "")
        status = p.get("status", "")
        is_excl = status in _EXCLUDED_STATUSES or p.get("role") == "excluded"
        if not pg and wiki is not None and pt:
            es = wiki.lookup_exact(pt, include_inflections=False)
            best = _select_best_wiki_entry(
                es,
                expected_pos=p.get("part_pos") or p.get("pos"),
                hint_glosses=item.glosses,
            )
            if best is not None and best.glosses:
                pg = best.glosses[0]
            elif es and es[0].glosses:
                pg = es[0].glosses[0]
        label = f"{pt} ({pg})" if pg else pt
        if is_excl:
            label = f"{label} [excluded]"
        parts_desc.append(label)
    for aff in suffixes:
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
        raise TypeError("Expected JSON object")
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
    return isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code >= 500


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

        token = (
            api_key
            or os.environ.get("LM_API_TOKEN")
            or os.environ.get("OPENAI_API_KEY")
            or ""
        )
        self._headers = {"Content-Type": "application/json"}
        if token:
            self._headers["Authorization"] = f"Bearer {token}"
        self._client = httpx.Client(
            timeout=timeout,
            limits=httpx.Limits(max_connections=16, max_keepalive_connections=8),
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def wait_for_health(self, max_wait_s: float = 45.0) -> bool:
        """Poll /v1/models with exponential backoff until the server responds 200."""
        deadline = time.time() + max_wait_s
        delay = 1.0
        while time.time() < deadline:
            try:
                r = self._client.get(
                    f"{self.base_url}/models", headers=self._headers, timeout=5.0
                )
                if r.status_code == 200:
                    return True
            except httpx.HTTPError:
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
            except httpx.HTTPError as exc:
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


def _verify_definition(definition: str) -> tuple[bool, str]:
    raw = (definition or "").strip()
    if not raw:
        return False, "empty_definition"
    if validate_no_raw_html(raw):
        return False, "raw_html_in_definition"
    if validate_plain_text_no_markdown(raw):
        return False, "markdown_in_definition"
    return verify_us_english(raw, field="definition")


def _verify_mnemonic(mnemonic: str) -> tuple[bool, str]:
    raw = (mnemonic or "").strip()
    if not raw:
        return True, "ok"
    if validate_no_raw_html(raw):
        return False, "raw_html_in_mnemonic"
    if validate_plain_text_no_markdown(raw):
        return False, "markdown_in_mnemonic"
    return verify_us_english(raw, field="mnemonic")


def generate_item_content(
    item: PlannedItem,
    runner: LLMRunner,
    wiki: WiktionaryIndex | None,
    *,
    temperature: float | None = None,
    extra_user_instruction: str = "",
) -> ContentResult:
    """Generate and deterministically QA-verify all content fields for a single PlannedItem."""
    etym_context = resolve_etymology_context(item, wiki)
    excl_roots = excluded_roots_for_item(item)
    user_msg = build_content_user_prompt(item, etym_context, wiki)
    if extra_user_instruction:
        user_msg = f"{user_msg}\n\nAdditional guidance:\n{extra_user_instruction}"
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

    base_temp = 0.2 if temperature is None else temperature

    for attempt in range(3):
        raw_content = runner.chat_json(
            messages,
            temperature=base_temp if attempt == 0 else max(0.15, base_temp - 0.05),
            max_tokens=500,
            response_format=_RESPONSE_SCHEMA,
        )
        try:
            data = _parse_json_obj(raw_content)
            parsed = {
                "definition": strip_control_chars(str(data.get("definition", ""))),
                "example_de": html_bold_to_markdown(str(data.get("example_de", ""))),
                "example_en": strip_control_chars(str(data.get("example_en", ""))),
                "word_sub_hint": strip_control_chars(
                    str(data.get("word_sub_hint", ""))
                ),
                "story": strip_control_chars(str(data.get("story", ""))),
                "mnemonic": strip_control_chars(str(data.get("mnemonic", ""))),
                "story_source": strip_control_chars(str(data.get("story_source", ""))),
            }
        except (json.JSONDecodeError, ValueError, TypeError, KeyError) as exc:
            if attempt < 2:
                messages.append({"role": "assistant", "content": raw_content[:600]})
                messages.append(
                    {
                        "role": "user",
                        "content": f"Your reply was not valid JSON ({type(exc).__name__}). Return ONLY valid JSON with all 7 required string keys.",
                    }
                )
                continue
            if best_valid_core is not None and not excl_roots:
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
        def_ok, def_reason = _verify_definition(parsed["definition"])
        ex_de_ok, ex_de_reason = verify_example_de(item, parsed["example_de"], wiki)
        ex_en_ok, ex_en_reason = verify_example_en(
            item, parsed["example_en"], definition=parsed["definition"]
        )
        pg_ok, pg_reason = verify_classroom_safe(
            parsed["definition"],
            parsed["example_de"],
            parsed["example_en"],
            story=parsed["story"],
            mnemonic=parsed["mnemonic"],
        )
        mn_ok, mn_reason = _verify_mnemonic(parsed["mnemonic"])

        ex_ok = ex_de_ok and ex_en_ok and pg_ok
        if not ex_de_ok:
            ex_reason = ex_de_reason
        elif not ex_en_ok:
            ex_reason = ex_en_reason
        elif not pg_ok:
            ex_reason = pg_reason
        else:
            ex_reason = ex_de_reason

        st_ok, st_reason = verify_story(parsed["story"], excluded_roots=excl_roots)
        qt_ok, qt_reason = verify_quote(
            parsed["story_source"],
            etym_context,
            story=parsed["story"],
            kind=item.kind,
            has_excluded_root=bool(excl_roots),
        )
        q_ok = st_ok and qt_ok
        q_reason = st_reason if not st_ok else qt_reason

        core_ok = def_ok and ex_ok and mn_ok
        if core_ok and best_valid_core is None:
            best_valid_core = {
                "definition": parsed["definition"],
                "example_de": parsed["example_de"],
                "example_en": parsed["example_en"],
                "word_sub_hint": parsed["word_sub_hint"],
                "mnemonic": parsed["mnemonic"],
            }

        if core_ok and q_ok:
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
                issues.append(
                    f"definition failed QA ({def_reason}). Use concise plain US English."
                )
            if not ex_de_ok:
                _, max_w = cefr_band_for_rank(item.freq_rank, item.position)
                if ex_de_reason.startswith("too_long"):
                    issues.append(
                        f"example_de failed length check ({ex_de_reason}). Rewrite a shorter German sentence with AT MOST {max_w} words."
                    )
                elif ex_de_reason == "missing_reflexive_pronoun":
                    issues.append(
                        "example_de is missing a reflexive pronoun (mich/mir/dich/dir/sich/uns/euch). Include it."
                    )
                elif ex_de_reason.startswith("lowercase_language_adj"):
                    issues.append(
                        "Use this language adjective attributively before a noun (e.g. 'ein **deutsches** Buch'), NOT lowercased after lernen/sprechen."
                    )
                elif ex_de_reason.startswith("detached_prefix"):
                    issues.append(
                        f"example_de turned inseparable/simple verb {item.lemma!r} into a detached separable compound ({ex_de_reason}). Use the base verb alone."
                    )
                else:
                    issues.append(
                        f"example_de failed QA ({ex_de_reason}). Use {item.display_word!r} naturally in Bundesdeutsch and wrap ONLY the target word(s) in Markdown **...**."
                    )
            if not ex_en_ok:
                issues.append(
                    f"example_en failed QA ({ex_en_reason}). Write plain US English with no untranslated German target word."
                )
            if not pg_ok:
                issues.append(
                    f"Classroom-Safe (PG) violation ({pg_reason}). Remove profanity, vulgarity, graphic violence, self-harm, or partisan politics."
                )
            if not mn_ok:
                issues.append(
                    f"mnemonic failed QA ({mn_reason}). Use plain US English with zero Markdown."
                )
            if not q_ok:
                if not st_ok:
                    issues.append(
                        f"story failed QA ({st_reason}). Keep to 1-2 sentences, <= 40 words, plain US English, zero Markdown, zero textbook jargon/Dutch cognates"
                        + (
                            f", and include all 3 Excluded Root elements for {excl_roots}."
                            if excl_roots
                            else "."
                        )
                    )
                else:
                    if qt_reason.startswith("story_without_etymology"):
                        issues.append(
                            'Wiktionary etymology is empty: you MUST set both "story" and "story_source" to "".'
                        )
                    elif qt_reason == "nonempty_source_with_empty_story":
                        issues.append(
                            'If "story" is "", you MUST also set "story_source" to "".'
                        )
                    else:
                        issues.append(
                            f"story_source failed verbatim quote verification ({qt_reason}). "
                            "Copy ONE exact, contiguous substring (>= 8 chars, NO ellipses, NO unclosed punctuation) verbatim from the Wiktionary etymology above"
                            + (
                                " (required because this word has an Excluded Root)."
                                if excl_roots
                                else ', OR set both "story" and "story_source" to "".'
                            )
                        )
            messages.append({"role": "assistant", "content": raw_content})
            messages.append(
                {
                    "role": "user",
                    "content": "Fix these QA issues and return ONLY valid JSON:\n- "
                    + "\n- ".join(issues),
                }
            )

    # After 3 attempts: Excluded Root cards MUST NOT silently downgrade to quote_fail (REQ-CARD-09)
    if best_valid_core is not None and not excl_roots:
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

    return ContentResult(
        canonical_key=item.canonical_key,
        lemma=item.lemma,
        definition=last_parsed["definition"]
        or ("; ".join(item.glosses[:2]) if item.glosses else item.lemma),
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
    h = strip_control_chars(hint or "")
    if len(h) > 36:
        return ""
    if h.lower() in {"none", "n/a", "-", "—"}:
        return ""
    if validate_no_raw_html(h) or validate_plain_text_no_markdown(h):
        return ""
    return h


_EXCLUDED_STATUS_TO_REASON: dict[str, str] = {
    "skipped_low_freq": "low_freq",
    "skipped_opaque": "opaque",
    "archaic_or_bound": "archaic",
}

_UK_TO_US_REPLACEMENTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bharbour/harbor\b", re.IGNORECASE), "harbor"),
    (re.compile(r"\bcolour(s|ed|ing|ful)?\b", re.IGNORECASE), r"color\1"),
    (re.compile(r"\bflavour(s|ed|ing)?\b", re.IGNORECASE), r"flavor\1"),
    (re.compile(r"\bfavour(s|ed|ing|ite|ites|able)?\b", re.IGNORECASE), r"favor\1"),
    (re.compile(r"\bhonour(s|ed|ing|able)?\b", re.IGNORECASE), r"honor\1"),
    (re.compile(r"\bdishonour(s|ed)?\b", re.IGNORECASE), r"dishonor\1"),
    (re.compile(r"\bhumour(s|ed)?\b", re.IGNORECASE), r"humor\1"),
    (re.compile(r"\blabour(s|ed|er|ers)?\b", re.IGNORECASE), r"labor\1"),
    (
        re.compile(r"\bneighbour(s|ing|hood|hoods)?\b", re.IGNORECASE),
        r"neighbor\1",
    ),
    (re.compile(r"\bbehaviour(s|al)?\b", re.IGNORECASE), r"behavior\1"),
    (re.compile(r"\bodour(s|less)?\b", re.IGNORECASE), r"odor\1"),
    (re.compile(r"\bharbour(s)?\b", re.IGNORECASE), r"harbor\1"),
    (re.compile(r"\bfibre(s)?\b", re.IGNORECASE), r"fiber\1"),
    (re.compile(r"\bdefence(s)?\b", re.IGNORECASE), r"defense\1"),
    (re.compile(r"\boffence(s)?\b", re.IGNORECASE), r"offense\1"),
    (re.compile(r"\btravell(er|ers|ing|ed)\b", re.IGNORECASE), r"travel\1"),
    (re.compile(r"\bcancell(ed|ing)\b", re.IGNORECASE), r"cancel\1"),
    (re.compile(r"\bjudgement(s)?\b", re.IGNORECASE), r"judgment\1"),
    (re.compile(r"\bmetre(s)?\b", re.IGNORECASE), r"meter\1"),
    (re.compile(r"\blitre(s)?\b", re.IGNORECASE), r"liter\1"),
    (re.compile(r"\bcentre(s)?\b", re.IGNORECASE), r"center\1"),
    (re.compile(r"\btheatre(s)?\b", re.IGNORECASE), r"theater\1"),
    (re.compile(r"\bgrey\b", re.IGNORECASE), "gray"),
    (re.compile(r"\bcosy\b", re.IGNORECASE), "cozy"),
    (re.compile(r"\bper\s+cent\b", re.IGNORECASE), "percent"),
)


def normalize_us_english_spelling(text: str) -> str:
    """Normalize deterministic Wiktionary UK spellings in part glosses to US English."""
    out = text
    for pat, repl in _UK_TO_US_REPLACEMENTS:
        out = pat.sub(repl, out)
    return out


def _parts_from_planned_item(item: PlannedItem) -> list[CardPart]:
    """Build left-to-right CardPart list: prefixes -> lexical parts -> suffixes (REQ-CARD-12)."""
    parts: list[CardPart] = []
    prefixes = [
        aff
        for aff in item.bound_affixes
        if aff.endswith("-") and not aff.startswith("-")
    ]
    suffixes = [
        aff
        for aff in item.bound_affixes
        if not (aff.endswith("-") and not aff.startswith("-"))
    ]

    for aff in prefixes:
        parts.append(CardPart(text=aff, role="affix"))

    for lp in item.lexical_parts:
        text = strip_control_chars(str(lp.get("part") or lp.get("text") or ""))
        if not text:
            continue
        status = str(lp.get("status") or "")
        raw_gloss = strip_control_chars(
            str(lp.get("part_gloss") or lp.get("gloss") or "")
        )
        gloss = normalize_us_english_spelling(raw_gloss) or None
        ref = lp.get("canonical_key") or lp.get("ref")
        if status in _EXCLUDED_STATUSES or lp.get("role") == "excluded":
            reason = str(
                lp.get("reason") or _EXCLUDED_STATUS_TO_REASON.get(status, "low_freq")
            )
            parts.append(
                CardPart(text=text, role="excluded", reason=reason, gloss=gloss)
            )
        elif ref:
            parts.append(
                CardPart(text=text, role="promotable", ref=str(ref), gloss=gloss)
            )
        else:
            parts.append(CardPart(text=text, role="affix", gloss=gloss))

    for aff in suffixes:
        parts.append(CardPart(text=aff, role="affix"))

    return parts


def planned_item_to_card(
    item: PlannedItem,
    content: ContentResult,
    *,
    disambig_hint: str | None = None,
) -> Card:
    """Convert a PlannedItem + verified ContentResult into a canonical Card Source entry (zero raw HTML)."""
    story_block: CardStory | None = None
    if (
        content.quote_verified
        and content.story.strip()
        and content.story_source.strip()
    ):
        story_block = CardStory(
            text=strip_control_chars(content.story),
            wiktionary_quote=strip_control_chars(content.story_source),
        )

    clean_morph = copy.deepcopy(item.morph) if isinstance(item.morph, Mapping) else {}
    return Card(
        canonical_key=item.canonical_key,
        lemma=item.lemma,
        pos=item.pos,
        ipa=strip_control_chars(item.ipa or ""),
        morphology=clean_morph,
        word_sub_hint=_clean_word_sub_hint(content.word_sub_hint) or None,
        parts=_parts_from_planned_item(item),
        definition=strip_control_chars(content.definition),
        disambig_hint=strip_control_chars(disambig_hint) if disambig_hint else None,
        example=CardExample(
            de=html_bold_to_markdown(content.example_de),
            en=strip_control_chars(content.example_en),
        ),
        story=story_block,
        mnemonic=strip_control_chars(content.mnemonic) if content.mnemonic else None,
        make_prod=bool(item.make_prod),
    )


def card_to_content_result(card: Card) -> ContentResult:
    """Adapter converting a Card Source entry into a ContentResult for transitional callers."""
    return ContentResult(
        canonical_key=card.canonical_key,
        lemma=card.lemma,
        definition=card.definition,
        example_de=card.example.de,
        example_en=card.example.en,
        word_sub_hint=card.word_sub_hint or "",
        story=card.story.text if card.story is not None else "",
        mnemonic=card.mnemonic or "",
        story_source=card.story.wiktionary_quote if card.story is not None else "",
        quote_verified=True,
        quote_reason="card_source",
        example_ok=True,
        example_reason="card_source",
        status="ok",
    )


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
    contents: Mapping[str, ContentResult | Card],
) -> dict[tuple[str, str], list[PlannedItem]]:
    """Group testable items by (pos, normalized_primary_gloss); return clusters with >= 2 same-POS words."""
    by_gloss: dict[tuple[str, str], list[PlannedItem]] = {}
    for it in items:
        if not it.make_prod:
            continue
        res = contents.get(it.canonical_key)
        if not res or not res.definition:
            continue
        key = normalize_primary_gloss(res.definition, it.pos)
        if not key or len(key) < 2:
            continue
        by_gloss.setdefault((it.pos, key), []).append(it)

    clusters: dict[tuple[str, str], list[PlannedItem]] = {}
    for cluster_key, group in by_gloss.items():
        if len(group) >= 2:
            clusters[cluster_key] = group
    return clusters


_PURE_POS_HINTS = frozenset(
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
        "det",
        "determiner",
        "article",
        "num",
        "numeral",
        "particle",
        "interjection",
        "intj",
    }
)
_POS_WORD_BY_POS: dict[str, re.Pattern[str]] = {
    "noun": re.compile(r"\bnoun\b", re.IGNORECASE),
    "verb": re.compile(r"\bverb\b", re.IGNORECASE),
    "adj": re.compile(r"\b(?:adj\.?|adjective)\b", re.IGNORECASE),
    "adv": re.compile(r"\b(?:adv\.?|adverb)\b", re.IGNORECASE),
    "prep": re.compile(r"\b(?:prep\.?|preposition)\b", re.IGNORECASE),
    "conj": re.compile(r"\b(?:conj\.?|conjunction)\b", re.IGNORECASE),
    "pron": re.compile(r"\b(?:pron\.?|pronoun)\b", re.IGNORECASE),
    "det": re.compile(r"\b(?:det\.?|determiner)\b", re.IGNORECASE),
    "num": re.compile(r"\b(?:num\.?|numeral)\b", re.IGNORECASE),
    "article": re.compile(r"\barticle\b", re.IGNORECASE),
}
_INFORMATIVE_SUBTYPE_RE = re.compile(
    r"\b(?:separable verb|inseparable verb|reflexive verb|subordinating conjunction|"
    r"correlative conjunction|coordinating conjunction|proper noun|collective noun|"
    r"demonstrative pronoun|reflexive pronoun|relative pronoun|modal verb)\b",
    re.IGNORECASE,
)
_GRAM_GENDER_RE = re.compile(
    r"\b(?:masc\.?|fem\.?|neut\.?|masculine|feminine|neuter|der|die|das|den|dem|des)\b",
    re.IGNORECASE,
)
_DISAMBIG_EN_COGNATES = frozenset({"automobile", "festival", "realistic"})


def _peer_is_spoiler(lemma: str, peer: str) -> bool:
    ll = lemma.lower()
    pl = peer.lower()
    if not pl:
        return True
    if pl == ll:
        return True
    if len(ll) >= 3 and ll in pl:
        return True
    return len(pl) >= 3 and pl in ll


def validate_disambig_hint(
    hint: str,
    lemma: str,
    pos: str,
    *,
    definition: str = "",
) -> tuple[bool, str]:
    """Hardened QA validator for Production-front DisambigHint (REQ-CARD-15)."""
    h = (hint or "").strip()
    if not h:
        return False, "empty_disambig_hint"
    if len(h) > 48:
        return False, f"disambig_too_long:{len(h)}>48"
    if "\ufffd" in h or any(ord(ch) < 32 or ord(ch) == 127 for ch in h):
        return False, "invalid_chars_in_disambig"
    if validate_no_raw_html(h):
        return False, "raw_html_in_disambig"
    if validate_plain_text_no_markdown(h):
        return False, "markdown_in_disambig"

    us_ok, us_reason = verify_us_english(h, field="disambig_hint")
    if not us_ok:
        return False, us_reason

    if definition and h.lower() == definition.strip().lower():
        return False, "disambig_duplicates_definition"

    if pos == "noun" and _GRAM_GENDER_RE.search(h):
        return False, "disambig_noun_gender_leak"

    h_clean = h.lower().rstrip(".")
    if h_clean in _PURE_POS_HINTS or h.lower() in _PURE_POS_HINTS:
        return False, "disambig_pure_pos_hint"

    pos_re = _POS_WORD_BY_POS.get(pos.lower())
    if pos_re and pos_re.search(h) and not _INFORMATIVE_SUBTYPE_RE.search(h):
        return False, "disambig_redundant_pos_hint"

    lemma_l = lemma.lower()
    not_m = re.search(r"\bnot:\s*(.*)$", h, re.IGNORECASE)
    before_not = h[: not_m.start()].strip() if not_m else h
    after_not = not_m.group(1).strip() if not_m else ""

    # Exact target leak in prose before "not:" (avoids false positive on literal "not:" for lemma "Not")
    if before_not and re.search(rf"\b{re.escape(lemma)}\b", before_not, re.IGNORECASE):
        return False, f"disambig_exact_target_leak:{lemma}"

    # German compound leak outside "not:" (preserving English cognate allowlist)
    if before_not and len(lemma_l) >= 3:
        for tok in re.findall(r"[A-Za-zÄÖÜäöüß]+", before_not):
            tl = tok.lower()
            if tl != lemma_l and lemma_l in tl and tl not in _DISAMBIG_EN_COGNATES:
                return False, f"disambig_compound_leak:{tok}"

    # Peers inside "not:": reject exact, compound-containing-target, and reverse-root spoilers
    if after_not:
        peers = [
            p.strip(" ,;.'\"()") for p in re.split(r"[,;/]", after_not) if p.strip()
        ]
        for peer in peers:
            pl = peer.lower()
            if pl == lemma_l:
                return False, f"disambig_exact_target_leak:{peer}"
            if len(lemma_l) >= 3 and lemma_l in pl:
                return False, f"disambig_compound_spoiler_in_not:{peer}"
            if len(pl) >= 3 and pl in lemma_l:
                return False, f"disambig_reverse_root_spoiler_in_not:{peer}"

    return True, "ok"


def _deterministic_disambig_hint(
    target: PlannedItem,
    peers: list[PlannedItem],
    *,
    definition: str = "",
) -> str:
    """Validated fallback disambiguation hint without bare POS, gender, or compound/root spoilers."""
    others: list[str] = []
    for p in peers:
        if p.canonical_key == target.canonical_key:
            continue
        if _peer_is_spoiler(target.lemma, p.lemma):
            continue
        if p.lemma not in others:
            others.append(p.lemma)

    nuance = (
        "separable verb"
        if (target.pos == "verb" and target.morph.get("separable"))
        else ""
    )

    # Fit as many non-spoiler peers as possible within 48 characters
    for k in range(min(3, len(others)), 0, -1):
        not_str = f"not: {', '.join(others[:k])}"
        cand = f"{nuance} · {not_str}" if nuance else not_str
        if validate_disambig_hint(
            cand, target.lemma, target.pos, definition=definition
        )[0]:
            return cand

    if (
        nuance
        and validate_disambig_hint(
            nuance, target.lemma, target.pos, definition=definition
        )[0]
    ):
        return nuance
    return ""


def generate_disambig_hints(
    items: list[PlannedItem],
    contents: Mapping[str, ContentResult | Card],
    *,
    existing_hints: Mapping[str, str] | None = None,
    runner: LLMRunner | None = None,
    use_llm: bool = True,
    concurrency: int = 4,
    max_chunk_size: int = 8,
) -> dict[str, str]:
    """Generate validated DisambigHints for every same-POS synonym cluster (chunking > 8 items)."""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    existing: dict[str, str] = dict(existing_hints or {})
    clusters = find_synonym_clusters(items, contents)
    pending_clusters = [
        (cluster_key, group)
        for cluster_key, group in sorted(clusters.items())
        if not all(it.canonical_key in existing for it in group)
    ]
    if not pending_clusters:
        active_keys = {it.canonical_key for grp in clusters.values() for it in grp}
        return {k: v for k, v in existing.items() if k in active_keys}

    def solve_chunk(
        pos: str,
        gloss: str,
        chunk: list[PlannedItem],
        full_group: list[PlannedItem],
    ) -> dict[str, str]:
        llm_map: dict[str, str] = {}
        if use_llm and runner is not None:
            lines = [f"Shared English gloss ({pos}): {gloss!r}", "German entries:"]
            props: dict[str, Any] = {}
            req_keys: list[str] = []
            for it in chunk:
                res = contents[it.canonical_key]
                sep_tag = " (separable)" if it.morph.get("separable") else ""
                lines.append(
                    f"- {it.canonical_key} | word={it.lemma} | pos={it.pos}{sep_tag} | def={res.definition}"
                )
                props[it.canonical_key] = {"type": "string"}
                req_keys.append(it.canonical_key)
            other_peers = [p.lemma for p in full_group if p not in chunk]
            if other_peers:
                lines.append(
                    f"Additional competing peers in this cluster: {', '.join(other_peers)}"
                )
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
                    messages,
                    temperature=0.15,
                    max_tokens=320,
                    response_format=disambig_schema,
                )
                parsed = _parse_json_obj(raw)
                for it in chunk:
                    h = strip_control_chars(str(parsed.get(it.canonical_key, "")))
                    defn = contents[it.canonical_key].definition
                    if (
                        h
                        and validate_disambig_hint(
                            h, it.lemma, it.pos, definition=defn
                        )[0]
                    ):
                        llm_map[it.canonical_key] = h
            except TransportAbortError:
                raise
            except (json.JSONDecodeError, ValueError, KeyError, TypeError):
                pass

        out: dict[str, str] = {}
        for it in chunk:
            defn = contents[it.canonical_key].definition
            hint = llm_map.get(it.canonical_key) or _deterministic_disambig_hint(
                it, full_group, definition=defn
            )
            if hint:
                out[it.canonical_key] = hint
        return out

    def solve_cluster(
        cluster_key: tuple[str, str], group: list[PlannedItem]
    ) -> dict[str, str]:
        pos, gloss = cluster_key
        out: dict[str, str] = {}
        step = max(2, max_chunk_size)
        for i in range(0, len(group), step):
            chunk = group[i : i + step]
            out.update(solve_chunk(pos, gloss, chunk, group))
        return out

    workers = (
        max(1, min(concurrency, len(pending_clusters)))
        if (use_llm and runner is not None)
        else 1
    )
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(solve_cluster, ck, grp) for ck, grp in pending_clusters]
        for fut in as_completed(futs):
            res_map = fut.result()
            for k, v in res_map.items():
                if k not in existing:
                    existing[k] = v

    active_cluster_keys = {it.canonical_key for grp in clusters.values() for it in grp}
    return {k: v for k, v in existing.items() if k in active_cluster_keys}
