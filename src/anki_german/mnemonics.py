"""Per-lane deterministic triage, shared Layer 1 QA, and dry-run preview for Memory Hooks (ADR-0004)."""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from rich.console import Console
from rich.table import Table

from anki_german.enrich import (
    count_sentences,
    verify_classroom_safe,
    verify_us_english,
)
from anki_german.store import (
    Card,
    _is_field_locked,
    validate_no_raw_html,
    validate_plain_text_no_markdown,
)
from anki_german.wiktionary import _ARTICLELESS_PROPER_NOUNS


@dataclass(frozen=True)
class LengthBounds:
    """Deterministic length limits for non-empty Memory Hook outputs."""

    min_chars: int = 12
    max_chars: int = 240
    max_words: int = 40
    max_sentences: int = 2


@dataclass(frozen=True)
class HookLaneConfig:
    """Configuration for one canonical Memory Hook lane."""

    name: str
    yaml_field: str
    anki_field: str
    badge: str
    label: str
    default_temperature: float
    length_bounds: LengthBounds


CANONICAL_HOOK_LANES: tuple[str, ...] = ("grounded", "vivid", "gender")

HOOK_LANES: dict[str, HookLaneConfig] = {
    "grounded": HookLaneConfig(
        name="grounded",
        yaml_field="mnemonic",
        anki_field="Mnemonic",
        badge="HK",
        label="Grounded Hook",
        default_temperature=0.35,
        length_bounds=LengthBounds(
            min_chars=12, max_chars=180, max_words=30, max_sentences=2
        ),
    ),
    "vivid": HookLaneConfig(
        name="vivid",
        yaml_field="hook_vivid",
        anki_field="HookVivid",
        badge="VS",
        label="Vivid Scene",
        default_temperature=0.70,
        length_bounds=LengthBounds(
            min_chars=12, max_chars=220, max_words=38, max_sentences=2
        ),
    ),
    "gender": HookLaneConfig(
        name="gender",
        yaml_field="hook_gender",
        anki_field="HookGender",
        badge="GN",
        label="Gender Anchor",
        default_temperature=0.35,
        length_bounds=LengthBounds(
            min_chars=12, max_chars=150, max_words=25, max_sentences=1
        ),
    ),
}


def parse_hook_lanes(raw: str | Sequence[str] | None) -> tuple[str, ...]:
    """Parse and validate a comma-separated string or sequence of canonical hook lane names."""
    if raw is None:
        return CANONICAL_HOOK_LANES
    if isinstance(raw, str):
        parts = [tok.strip().lower() for tok in raw.split(",") if tok.strip()]
    else:
        parts = [str(tok).strip().lower() for tok in raw if str(tok).strip()]

    if not parts:
        raise ValueError(
            "At least one Memory Hook lane is required "
            f"(valid: {', '.join(CANONICAL_HOOK_LANES)})."
        )

    seen: set[str] = set()
    ordered: list[str] = []
    for name in parts:
        if name not in HOOK_LANES:
            raise ValueError(
                f"Unknown Memory Hook lane {name!r} "
                f"(valid: {', '.join(CANONICAL_HOOK_LANES)})."
            )
        if name not in seen:
            seen.add(name)
            ordered.append(name)
    return tuple(ordered)


_SINGULAR_GENDER_TO_ARTICLE: dict[str, str] = {
    "m": "der",
    "f": "die",
    "n": "das",
}

_EARLY_DECK_HIGH_PRIORITY_CUTOFF = 500
_TRIVIAL_CLOSED_CLASS_POS: frozenset[str] = frozenset(
    {"article", "contraction", "intj", "num"}
)

FALSE_FRIENDS_WATCHLIST: frozenset[str] = frozenset(
    {
        # Golden Set false_friend stratum
        "aktuell",
        "bald",
        "bekommen",
        "brief",
        "chef",
        "eventuell",
        "fabrik",
        "fast",
        "gift",
        "gymnasium",
        "hell",
        "mist",
        # Additional classic German-English Falsche Freunde
        "also",
        "art",
        "bad",
        "brand",
        "brav",
        "dose",
        "fahrt",
        "gang",
        "hose",
        "hut",
        "kind",
        "konzern",
        "kraft",
        "lager",
        "mappe",
        "mode",
        "note",
        "ordner",
        "plakat",
        "probe",
        "prospekt",
        "rat",
        "rente",
        "rezept",
        "roman",
        "sensibel",
        "seriös",
        "spenden",
        "stark",
        "stock",
        "strand",
        "sympathisch",
        "tablett",
        "termin",
        "toll",
        "wand",
        "ware",
        "werbung",
    }
)

_FOLD_GERMAN_MAP = str.maketrans(
    {
        "ä": "a",
        "ö": "o",
        "ü": "u",
        "ß": "ss",
        "Ä": "a",
        "Ö": "o",
        "Ü": "u",
        "ẞ": "ss",
    }
)
_ASCII_WORD_RE = re.compile(r"[a-z]+")
_PAREN_RE = re.compile(r"\([^)]*\)")
_GLOSS_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "in",
        "into",
        "is",
        "it",
        "of",
        "off",
        "on",
        "one",
        "or",
        "out",
        "over",
        "the",
        "to",
        "up",
        "with",
    }
)


@dataclass(frozen=True)
class TriageDecision:
    """Deterministic per-(card, lane) routing decision."""

    canonical_key: str
    lane: str
    tier: str  # "skip_obvious" | "high_priority" | "standard_review"
    reason: str


@dataclass(frozen=True)
class DeckTriageContext:
    """Precomputed deck-wide context shared across all per-lane triage calls."""

    cards_by_key: Mapping[str, Card]
    multi_gender_noun_lemmas: frozenset[str]
    homograph_partners_by_lemma: Mapping[str, tuple[Card, ...]]
    order_positions: Mapping[str, int]


def _fold_german(text: str) -> str:
    return (text or "").strip().lower().translate(_FOLD_GERMAN_MAP)


def _singular_noun_gender(card: Card) -> str | None:
    if card.pos != "noun":
        return None
    morph = card.morphology if isinstance(card.morphology, Mapping) else {}
    gender = str(morph.get("gender") or "").strip()
    return gender if gender in _SINGULAR_GENDER_TO_ARTICLE else None


def build_deck_triage_context(
    cards: Mapping[str, Card] | Iterable[Card],
    *,
    order_positions: Mapping[str, int] | None = None,
) -> DeckTriageContext:
    """Precompute deck-wide homograph and lookup indices once for deterministic triage."""
    if isinstance(cards, Mapping):
        cards_by_key: dict[str, Card] = dict(cards)
    else:
        cards_by_key = {card.canonical_key: card for card in cards}

    genders_by_lemma: dict[str, set[str]] = {}
    cards_by_lemma: dict[str, list[Card]] = {}
    for card in cards_by_key.values():
        gender = _singular_noun_gender(card)
        if gender is None:
            continue
        genders_by_lemma.setdefault(card.lemma, set()).add(gender)
        cards_by_lemma.setdefault(card.lemma, []).append(card)

    multi_gender = frozenset(
        lemma for lemma, genders in genders_by_lemma.items() if len(genders) >= 2
    )
    homograph_partners: dict[str, tuple[Card, ...]] = {
        lemma: tuple(sorted(cards_by_lemma[lemma], key=lambda c: c.canonical_key))
        for lemma in sorted(multi_gender)
    }

    return DeckTriageContext(
        cards_by_key=cards_by_key,
        multi_gender_noun_lemmas=multi_gender,
        homograph_partners_by_lemma=homograph_partners,
        order_positions=dict(order_positions) if order_positions else {},
    )


def _is_false_friend(lemma: str) -> bool:
    raw = (lemma or "").strip().lower()
    return (
        raw in FALSE_FRIENDS_WATCHLIST or _fold_german(raw) in FALSE_FRIENDS_WATCHLIST
    )


def _is_exact_spelling_cognate(card: Card) -> bool:
    if _is_false_friend(card.lemma):
        return False
    folded = _fold_german(card.lemma)
    if len(folded) < 4 or not folded.isalpha():
        return False
    def_words = set(_ASCII_WORD_RE.findall(_fold_german(card.definition)))
    return folded in def_words


def _gloss_head_phrases(gloss: str) -> set[str]:
    cleaned = _PAREN_RE.sub(" ", gloss or "")
    heads: set[str] = set()
    for chunk in re.split(r"[,;/]", cleaned):
        toks = [
            tok
            for tok in _ASCII_WORD_RE.findall(chunk.lower())
            if tok not in _GLOSS_STOPWORDS and len(tok) >= 3
        ]
        if len(toks) == 1:
            heads.add(toks[0])
        elif len(toks) > 1:
            heads.add(" ".join(toks))
    return heads


def _is_literal_gloss_compound(card: Card, context: DeckTriageContext) -> bool:
    """Strictly detect transparent compounds whose promotable root glosses literally appear in definition."""
    if not card.parts:
        return False
    if any(p.role not in {"promotable", "affix", "linking"} for p in card.parts):
        return False
    promotable_parts = [p for p in card.parts if p.role == "promotable"]
    if len(promotable_parts) < 2:
        return False

    def_clean = _PAREN_RE.sub(" ", card.definition or "").lower()
    def_words = set(_ASCII_WORD_RE.findall(def_clean))
    if not def_words:
        return False

    matched_stems: set[str] = set()
    for part in promotable_parts:
        gloss = part.gloss or ""
        if not gloss and part.ref and part.ref in context.cards_by_key:
            gloss = context.cards_by_key[part.ref].definition
        heads = _gloss_head_phrases(gloss)
        if not heads:
            return False

        part_hit: str | None = None
        for head in sorted(heads, key=len, reverse=True):
            if head in matched_stems:
                continue
            if " " in head:
                if head in def_clean:
                    part_hit = head
                    break
            elif head in def_words or any(
                w.startswith(head) or w.endswith(head) for w in def_words
            ):
                part_hit = head
                break
        if part_hit is None:
            return False
        matched_stems.add(part_hit)

    return True


def _triage_meaning_lane(
    card: Card, lane: str, context: DeckTriageContext
) -> TriageDecision:
    if _is_exact_spelling_cognate(card):
        return TriageDecision(
            canonical_key=card.canonical_key,
            lane=lane,
            tier="skip_obvious",
            reason="exact_spelling_cognate",
        )
    if card.pos in _TRIVIAL_CLOSED_CLASS_POS and not (card.disambig_hint or "").strip():
        return TriageDecision(
            canonical_key=card.canonical_key,
            lane=lane,
            tier="skip_obvious",
            reason=f"trivial_closed_class:{card.pos}",
        )
    if _is_literal_gloss_compound(card, context):
        return TriageDecision(
            canonical_key=card.canonical_key,
            lane=lane,
            tier="skip_obvious",
            reason="literal_gloss_compound",
        )

    if _is_false_friend(card.lemma):
        return TriageDecision(
            canonical_key=card.canonical_key,
            lane=lane,
            tier="high_priority",
            reason="false_friend",
        )
    if card.story is None:
        return TriageDecision(
            canonical_key=card.canonical_key,
            lane=lane,
            tier="high_priority",
            reason="no_story",
        )
    if any(p.role == "excluded" for p in card.parts):
        return TriageDecision(
            canonical_key=card.canonical_key,
            lane=lane,
            tier="high_priority",
            reason="excluded_root",
        )
    pos = context.order_positions.get(card.canonical_key)
    if pos is not None and pos <= _EARLY_DECK_HIGH_PRIORITY_CUTOFF:
        return TriageDecision(
            canonical_key=card.canonical_key,
            lane=lane,
            tier="high_priority",
            reason="early_deck_non_cognate",
        )

    return TriageDecision(
        canonical_key=card.canonical_key,
        lane=lane,
        tier="standard_review",
        reason="standard_meaning_review",
    )


_RELIABLE_GENDER_SUFFIXES: tuple[tuple[str, str], ...] = (
    ("schaft", "f"),
    ("ismus", "m"),
    ("heit", "f"),
    ("keit", "f"),
    ("chen", "n"),
    ("lein", "n"),
    ("ment", "n"),
    ("ling", "m"),
    ("tät", "f"),
    ("ung", "f"),
    ("ion", "f"),
    ("enz", "f"),
    ("eur", "m"),
    ("ik", "f"),
    ("or", "m"),
)

BIOLOGICAL_GENDER_PERSON_NOUNS: dict[str, str] = {
    "Braut": "f",
    "Bräutigam": "m",
    "Bruder": "m",
    "Bube": "m",
    "Dame": "f",
    "Enkel": "m",
    "Enkelin": "f",
    "Frau": "f",
    "Herr": "m",
    "Junge": "m",
    "Kerl": "m",
    "König": "m",
    "Königin": "f",
    "Mann": "m",
    "Mutter": "f",
    "Neffe": "m",
    "Nichte": "f",
    "Oma": "f",
    "Onkel": "m",
    "Opa": "m",
    "Prinz": "m",
    "Prinzessin": "f",
    "Schwester": "f",
    "Sohn": "m",
    "Tante": "f",
    "Tochter": "f",
    "Vater": "m",
}


def _triage_gender_lane(card: Card, context: DeckTriageContext) -> TriageDecision:
    if card.pos != "noun":
        return TriageDecision(
            canonical_key=card.canonical_key,
            lane="gender",
            tier="skip_obvious",
            reason=f"non_noun:{card.pos}",
        )
    if card.lemma in _ARTICLELESS_PROPER_NOUNS:
        return TriageDecision(
            canonical_key=card.canonical_key,
            lane="gender",
            tier="skip_obvious",
            reason="articleless_proper_noun",
        )
    morph = card.morphology if isinstance(card.morphology, Mapping) else {}
    raw_gender = str(morph.get("gender") or "").strip()
    if raw_gender not in _SINGULAR_GENDER_TO_ARTICLE:
        return TriageDecision(
            canonical_key=card.canonical_key,
            lane="gender",
            tier="skip_obvious",
            reason=f"non_singular_gender:{raw_gender or 'missing'}",
        )

    if card.lemma in context.multi_gender_noun_lemmas:
        return TriageDecision(
            canonical_key=card.canonical_key,
            lane="gender",
            tier="high_priority",
            reason="multi_gender_homograph",
        )

    if card.parts:
        final_part = card.parts[-1]
        if final_part.role == "promotable" and final_part.ref:
            ref_card = context.cards_by_key.get(final_part.ref)
            if ref_card is not None and _singular_noun_gender(ref_card) == raw_gender:
                return TriageDecision(
                    canonical_key=card.canonical_key,
                    lane="gender",
                    tier="skip_obvious",
                    reason="inherited_compound_gender",
                )

    expected_bio = BIOLOGICAL_GENDER_PERSON_NOUNS.get(card.lemma)
    if expected_bio is not None and raw_gender == expected_bio:
        return TriageDecision(
            canonical_key=card.canonical_key,
            lane="gender",
            tier="skip_obvious",
            reason="biological_gender_person_noun",
        )

    low = card.lemma.lower()
    for suffix, expected_gender in _RELIABLE_GENDER_SUFFIXES:
        if low.endswith(suffix) and len(low) > len(suffix) + 1:
            if raw_gender == expected_gender:
                return TriageDecision(
                    canonical_key=card.canonical_key,
                    lane="gender",
                    tier="skip_obvious",
                    reason=f"reliable_suffix:-{suffix}",
                )
            return TriageDecision(
                canonical_key=card.canonical_key,
                lane="gender",
                tier="high_priority",
                reason=f"suffix_exception:-{suffix}",
            )

    if len(low) > 2 and low.endswith("e") and raw_gender != "f":
        return TriageDecision(
            canonical_key=card.canonical_key,
            lane="gender",
            tier="high_priority",
            reason="non_feminine_e_trap",
        )
    if len(low) > 3 and low.endswith("er") and raw_gender != "m":
        return TriageDecision(
            canonical_key=card.canonical_key,
            lane="gender",
            tier="high_priority",
            reason="non_masculine_er_trap",
        )

    return TriageDecision(
        canonical_key=card.canonical_key,
        lane="gender",
        tier="standard_review",
        reason="standard_gender_review",
    )


def triage_card_for_lane(
    card: Card,
    lane: str,
    context: DeckTriageContext,
) -> TriageDecision:
    """Deterministically route one (card, lane) to skip_obvious, high_priority, or standard_review."""
    if lane not in HOOK_LANES:
        raise ValueError(
            f"Unknown Memory Hook lane {lane!r} "
            f"(valid: {', '.join(CANONICAL_HOOK_LANES)})."
        )
    if lane in {"grounded", "vivid"}:
        return _triage_meaning_lane(card, lane, context)
    return _triage_gender_lane(card, context)


_ARTICLE_TOKEN_RE = re.compile(r"\b(der|die|das)\b", re.IGNORECASE)

_FABRICATED_ETYMOLOGY_RE = re.compile(
    r"\b(?:"
    r"comes?\s+from|came\s+from|"
    r"derived\s+from|derives?\s+from|"
    r"stems?\s+from|stemmed\s+from|"
    r"originates?\s+from|originated\s+from|"
    r"originally\s+meant|historically\s+meant|"
    r"cognate\s+with|shares?\s+a\s+root\s+with|"
    r"old\s+high\s+german|middle\s+high\s+german|old\s+english|"
    r"proto-germanic|proto-indo-european|"
    r"(?:latin|greek|french)\s+root|"
    r"from\s+(?:the\s+)?(?:latin|greek|french|old\s+german)|"
    r"etymologically"
    r")\b",
    re.IGNORECASE,
)


def check_no_fabricated_etymology(text: str) -> tuple[bool, str]:
    """Reject ungrounded or invented etymology phrasing in Memory Hook prose."""
    raw = (text or "").strip()
    if not raw:
        return True, "ok"
    m = _FABRICATED_ETYMOLOGY_RE.search(raw)
    if m:
        return False, f"fabricated_etymology:{m.group(0).lower()}"
    return True, "ok"


def check_gender_article_consistency(
    text: str,
    card: Card,
    *,
    is_multi_gender_homograph: bool = False,
) -> tuple[bool, str]:
    """Verify Gender Anchor noun scope and exact der/die/das consistency."""
    raw = (text or "").strip()
    if not raw:
        return True, "ok"

    if card.pos != "noun":
        return False, f"gender_anchor_non_noun:{card.pos}"
    if card.lemma in _ARTICLELESS_PROPER_NOUNS:
        return False, "gender_anchor_articleless_proper_noun"

    morph = card.morphology if isinstance(card.morphology, Mapping) else {}
    gender = str(morph.get("gender") or "").strip()
    expected_article = _SINGULAR_GENDER_TO_ARTICLE.get(gender)
    if expected_article is None:
        return False, f"gender_anchor_invalid_gender:{gender or 'missing'}"

    found_articles = {m.group(1).lower() for m in _ARTICLE_TOKEN_RE.finditer(raw)}
    if expected_article not in found_articles:
        return False, f"missing_article:{expected_article}"

    if not is_multi_gender_homograph:
        conflicting = sorted(found_articles - {expected_article})
        if conflicting:
            return False, f"conflicting_article:{','.join(conflicting)}"

    return True, "ok"


_BOILERPLATE_OPENER_RE = re.compile(
    r'^\s*["\'“”‘’(\[]*(?:just\s+)?think\s+(?:of|about)\b',
    re.IGNORECASE,
)
_HARD_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufffd]")
_EXTRA_MARKDOWN_RE = re.compile(
    r"`[^`]*`|^\s*#{1,6}\s+|^\s*[-*+]\s+|\[[^\]]+\]\([^)]+\)",
    re.MULTILINE,
)
_PROSE_TOKEN_RE = re.compile(r"[A-Za-zÄÖÜäöüß0-9]+")
_TRIVIAL_ANCHOR_PLACEHOLDERS: frozenset[str] = frozenset(
    {"none", "na", "n/a", "null", "nil", "skip", "empty"}
)
_OVERLAP_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "about",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "but",
        "by",
        "can",
        "das",
        "der",
        "die",
        "do",
        "does",
        "english",
        "for",
        "from",
        "german",
        "has",
        "have",
        "how",
        "if",
        "imagine",
        "in",
        "into",
        "is",
        "it",
        "its",
        "just",
        "like",
        "link",
        "mean",
        "meaning",
        "means",
        "not",
        "of",
        "on",
        "one",
        "or",
        "picture",
        "remember",
        "see",
        "so",
        "something",
        "someone",
        "that",
        "the",
        "their",
        "there",
        "think",
        "this",
        "to",
        "was",
        "were",
        "when",
        "which",
        "who",
        "with",
        "word",
        "you",
        "your",
    }
)


def is_boilerplate_opener(text: str) -> bool:
    """Detect formulaic 'Think of ...' / 'Think about ...' opener patterns."""
    raw = (text or "").strip()
    if not raw:
        return False
    return bool(_BOILERPLATE_OPENER_RE.match(raw))


def _normalize_prose(text: str) -> str:
    return " ".join(_PROSE_TOKEN_RE.findall((text or "").lower()))


def _content_tokens(text: str, *, exclude: set[str] | None = None) -> set[str]:
    excluded = exclude or set()
    return {
        tok
        for tok in _PROSE_TOKEN_RE.findall((text or "").lower())
        if tok not in _OVERLAP_STOPWORDS and tok not in excluded
    }


def check_hook_anchor(
    anchor: str,
    hook: str,
    card: Card,
    lane: str,
) -> tuple[bool, str]:
    """Verify non-empty concrete anchor for non-empty hooks, rejecting verbatim lemma/definition copies."""
    del lane  # Reserved for lane-specific anchor rules if needed later.
    if not (hook or "").strip():
        return True, "ok"

    raw_anchor = (anchor or "").strip()
    if not raw_anchor:
        return False, "missing_anchor"

    if raw_anchor.lower() in _TRIVIAL_ANCHOR_PLACEHOLDERS:
        return False, "trivial_anchor"

    norm_anchor = _normalize_prose(raw_anchor)
    if len(norm_anchor) < 2 or norm_anchor in _TRIVIAL_ANCHOR_PLACEHOLDERS:
        return False, "trivial_anchor"

    lemma_norms = {_normalize_prose(card.lemma), _normalize_prose(card.display_word)}
    lemma_norms.discard("")
    if norm_anchor in lemma_norms:
        return False, "anchor_copies_lemma"

    def_norms: set[str] = set()
    full_def_norm = _normalize_prose(card.definition)
    if full_def_norm:
        def_norms.add(full_def_norm)
    for sense in re.split(r"[;,/]", card.definition or ""):
        sense_norm = _normalize_prose(sense)
        if sense_norm:
            def_norms.add(sense_norm)
        stripped_sense = _normalize_prose(_PAREN_RE.sub(" ", sense))
        if stripped_sense:
            def_norms.add(stripped_sense)

    if norm_anchor in def_norms:
        return False, "anchor_copies_definition"

    return True, "ok"


def check_cross_lane_overlap(
    hook_a: str,
    hook_b: str,
    *,
    lemma: str,
    threshold: float = 0.50,
) -> tuple[float, bool]:
    """Compute symmetric content-token overlap between two lanes and flag overlap >= threshold."""
    a_clean = (hook_a or "").strip()
    b_clean = (hook_b or "").strip()
    if not a_clean or not b_clean:
        return 0.0, False

    norm_a = _normalize_prose(a_clean)
    norm_b = _normalize_prose(b_clean)
    if norm_a and norm_a == norm_b:
        return 1.0, True

    exclude = {tok for tok in _PROSE_TOKEN_RE.findall((lemma or "").lower())}
    tokens_a = _content_tokens(a_clean, exclude=exclude)
    tokens_b = _content_tokens(b_clean, exclude=exclude)
    if not tokens_a or not tokens_b:
        return 0.0, False

    shared = len(tokens_a & tokens_b)
    overlap = shared / min(len(tokens_a), len(tokens_b))
    rounded = round(overlap, 4)
    return rounded, overlap >= threshold


@dataclass(frozen=True)
class HookValidationResult:
    """Unified deterministic Layer 1 QA verdict for one candidate Memory Hook."""

    passed: bool
    failures: tuple[str, ...]
    lane: str
    hook: str
    anchor: str = ""
    boilerplate_opener: bool = False
    cross_lane_overlap: float = 0.0


def validate_hook_candidate(
    hook: str,
    *,
    card: Card,
    lane: str,
    anchor: str = "",
    require_anchor: bool = True,
    enforce_boilerplate_guard: bool = True,
    is_multi_gender_homograph: bool = False,
    peer_hook: str = "",
    cross_lane_threshold: float = 0.50,
    length_bounds: LengthBounds | None = None,
) -> HookValidationResult:
    """Run all shared Layer 1 deterministic QA checks on one candidate Memory Hook."""
    if lane not in HOOK_LANES:
        raise ValueError(
            f"Unknown Memory Hook lane {lane!r} "
            f"(valid: {', '.join(CANONICAL_HOOK_LANES)})."
        )

    unstripped = hook or ""
    raw = unstripped.strip()
    clean_anchor = (anchor or "").strip()
    if not raw:
        return HookValidationResult(
            passed=True,
            failures=(),
            lane=lane,
            hook="",
            anchor=clean_anchor,
            boilerplate_opener=False,
            cross_lane_overlap=0.0,
        )

    failures: list[str] = []

    if _HARD_CONTROL_CHAR_RE.search(unstripped):
        failures.append("invalid_control_chars")
    if validate_no_raw_html(raw):
        failures.append("raw_html")
    if validate_plain_text_no_markdown(raw) or _EXTRA_MARKDOWN_RE.search(raw):
        failures.append("markdown")

    us_ok, us_reason = verify_us_english(raw, field="example_en")
    if not us_ok:
        failures.append(us_reason)

    pg_ok, pg_reason = verify_classroom_safe("", raw, "", mnemonic=raw)
    if not pg_ok:
        failures.append(pg_reason)

    bounds = (
        length_bounds if length_bounds is not None else HOOK_LANES[lane].length_bounds
    )
    n_chars = len(raw)
    n_words = len(raw.split())
    n_sents = count_sentences(raw)
    if n_chars < bounds.min_chars:
        failures.append(f"length_too_short:{n_chars}<{bounds.min_chars}")
    if n_chars > bounds.max_chars:
        failures.append(f"length_too_long_chars:{n_chars}>{bounds.max_chars}")
    if n_words > bounds.max_words:
        failures.append(f"length_too_long_words:{n_words}>{bounds.max_words}")
    if n_sents > bounds.max_sentences:
        failures.append(f"too_many_sentences:{n_sents}>{bounds.max_sentences}")

    if require_anchor:
        anc_ok, anc_reason = check_hook_anchor(clean_anchor, raw, card, lane)
        if not anc_ok:
            failures.append(anc_reason)

    etym_ok, etym_reason = check_no_fabricated_etymology(raw)
    if not etym_ok:
        failures.append(etym_reason)

    boilerplate = is_boilerplate_opener(raw)
    if boilerplate and enforce_boilerplate_guard:
        failures.append("boilerplate_opener")

    if lane == "gender":
        art_ok, art_reason = check_gender_article_consistency(
            raw,
            card,
            is_multi_gender_homograph=is_multi_gender_homograph,
        )
        if not art_ok:
            failures.append(art_reason)

    overlap = 0.0
    if peer_hook and lane in {"grounded", "vivid"}:
        overlap, overlap_flagged = check_cross_lane_overlap(
            raw,
            peer_hook,
            lemma=card.lemma,
            threshold=cross_lane_threshold,
        )
        if overlap_flagged:
            failures.append(
                f"cross_lane_overlap:{overlap:.2f}>={cross_lane_threshold:.2f}"
            )

    return HookValidationResult(
        passed=not failures,
        failures=tuple(failures),
        lane=lane,
        hook=raw,
        anchor=clean_anchor,
        boilerplate_opener=boilerplate,
        cross_lane_overlap=overlap,
    )


validate_lane_hook = validate_hook_candidate

VALID_GENERATION_MODES: tuple[str, ...] = (
    "fill-missing",
    "refresh-weak",
    "audit-all",
)


@dataclass(frozen=True)
class LaneTriageSummary:
    """Aggregated deterministic triage counts for one Memory Hook lane."""

    lane: str
    total_cards: int
    already_populated: int
    locked: int
    eligible_for_mode: int
    skip_obvious: int
    high_priority: int
    standard_review: int
    reason_counts: dict[str, int]
    sample_high_priority: tuple[str, ...] = ()
    sample_skip_obvious: tuple[str, ...] = ()


@dataclass(frozen=True)
class TriagePreviewReport:
    """Dry-run deterministic triage preview across selected cards and lanes."""

    mode: str
    lanes: tuple[str, ...]
    total_deck_cards: int
    selected_cards: int
    multi_gender_homograph_lemmas: tuple[str, ...]
    by_lane: dict[str, LaneTriageSummary]
    decisions: tuple[TriageDecision, ...]


def build_triage_preview(
    cards: Mapping[str, Card] | Iterable[Card],
    *,
    order_positions: Mapping[str, int] | None = None,
    lanes: str | Sequence[str] | None = None,
    keys: Sequence[str] | None = None,
    limit: int | None = None,
    mode: str = "fill-missing",
) -> TriagePreviewReport:
    """Compute a zero-LLM deterministic per-lane triage breakdown over Card Source."""
    if mode not in VALID_GENERATION_MODES:
        raise ValueError(
            f"Unknown mode {mode!r} (valid: {', '.join(VALID_GENERATION_MODES)})."
        )
    if limit is not None and limit <= 0:
        raise ValueError(f"--limit must be a positive integer (got {limit}).")

    parsed_lanes = parse_hook_lanes(lanes)
    context = build_deck_triage_context(cards, order_positions=order_positions)

    if keys:
        requested: list[str] = []
        seen_keys: set[str] = set()
        for raw_key in keys:
            clean_key = raw_key.strip()
            if clean_key and clean_key not in seen_keys:
                seen_keys.add(clean_key)
                requested.append(clean_key)
        missing = [k for k in requested if k not in context.cards_by_key]
        if missing:
            raise ValueError(f"Unknown canonical_key(s): {', '.join(missing)}")
        selected_cards = [context.cards_by_key[k] for k in requested]
    else:
        ordered_keys = sorted(
            context.cards_by_key.keys(),
            key=lambda k: (context.order_positions.get(k, 10**9), k),
        )
        selected_cards = [context.cards_by_key[k] for k in ordered_keys]

    if limit is not None:
        selected_cards = selected_cards[:limit]

    all_decisions: list[TriageDecision] = []
    by_lane: dict[str, LaneTriageSummary] = {}

    for lane in parsed_lanes:
        cfg = HOOK_LANES[lane]
        already_populated = 0
        locked_count = 0
        eligible_count = 0
        skip_count = 0
        high_count = 0
        standard_count = 0
        reasons: Counter[str] = Counter()
        sample_high: list[str] = []
        sample_skip: list[str] = []

        for card in selected_cards:
            existing = (getattr(card, cfg.yaml_field) or "").strip()
            has_existing = bool(existing)
            if has_existing:
                already_populated += 1

            locked_set = frozenset(card.locked_fields)
            is_locked = _is_field_locked(cfg.yaml_field, locked_set)
            if is_locked:
                locked_count += 1

            if not is_locked:
                if mode == "fill-missing":
                    if not has_existing:
                        eligible_count += 1
                elif mode == "refresh-weak":
                    if not has_existing or is_boilerplate_opener(existing):
                        eligible_count += 1
                else:  # audit-all
                    eligible_count += 1

            decision = triage_card_for_lane(card, lane, context)
            all_decisions.append(decision)
            reasons[decision.reason] += 1
            if decision.tier == "skip_obvious":
                skip_count += 1
                if len(sample_skip) < 5:
                    sample_skip.append(card.canonical_key)
            elif decision.tier == "high_priority":
                high_count += 1
                if len(sample_high) < 5:
                    sample_high.append(card.canonical_key)
            else:
                standard_count += 1

        by_lane[lane] = LaneTriageSummary(
            lane=lane,
            total_cards=len(selected_cards),
            already_populated=already_populated,
            locked=locked_count,
            eligible_for_mode=eligible_count,
            skip_obvious=skip_count,
            high_priority=high_count,
            standard_review=standard_count,
            reason_counts=dict(reasons.most_common()),
            sample_high_priority=tuple(sample_high),
            sample_skip_obvious=tuple(sample_skip),
        )

    return TriagePreviewReport(
        mode=mode,
        lanes=parsed_lanes,
        total_deck_cards=len(context.cards_by_key),
        selected_cards=len(selected_cards),
        multi_gender_homograph_lemmas=tuple(sorted(context.multi_gender_noun_lemmas)),
        by_lane=by_lane,
        decisions=tuple(all_decisions),
    )


def render_triage_preview(console: Console, report: TriagePreviewReport) -> None:
    """Render a Rich per-lane deterministic triage breakdown for --dry-run."""
    console.print(
        f"[bold]Memory Hooks Triage Preview (--dry-run)[/bold] — "
        f"mode=[cyan]{report.mode}[/cyan], "
        f"selected=[bold]{report.selected_cards:,}[/bold]/{report.total_deck_cards:,} cards "
        "(0 LLM calls, 0 YAML writes)"
    )
    if report.multi_gender_homograph_lemmas:
        homographs = ", ".join(report.multi_gender_homograph_lemmas)
        console.print(
            f"[dim]Detected multi-gender homograph lemmas ({len(report.multi_gender_homograph_lemmas)}):[/dim] {homographs}"
        )

    table = Table(title="Per-Lane Deterministic Triage Breakdown")
    table.add_column("Lane", style="bold cyan", no_wrap=True)
    table.add_column("YAML Field", style="dim", no_wrap=True)
    table.add_column("Skip Obvious", justify="right")
    table.add_column("High Priority", justify="right", style="yellow")
    table.add_column("Standard Review", justify="right", style="green")
    table.add_column("Populated", justify="right")
    table.add_column("Locked", justify="right")
    table.add_column("Eligible", justify="right", style="bold")

    for lane in report.lanes:
        summary = report.by_lane[lane]
        cfg = HOOK_LANES[lane]
        total = max(summary.total_cards, 1)
        table.add_row(
            f"{lane} ({cfg.badge})",
            cfg.yaml_field,
            f"{summary.skip_obvious:,} ({100.0 * summary.skip_obvious / total:.1f}%)",
            f"{summary.high_priority:,} ({100.0 * summary.high_priority / total:.1f}%)",
            f"{summary.standard_review:,} ({100.0 * summary.standard_review / total:.1f}%)",
            f"{summary.already_populated:,}",
            f"{summary.locked:,}",
            f"{summary.eligible_for_mode:,}",
        )

    console.print(table)

    for lane in report.lanes:
        summary = report.by_lane[lane]
        top_reasons = ", ".join(
            f"{reason}={count:,}"
            for reason, count in list(summary.reason_counts.items())[:6]
        )
        console.print(f"[bold]{lane}[/bold] top reasons: {top_reasons}")


# ---------------------------------------------------------------------------
# Per-Lane Local-AI Prompts, Strict JSON Schemas & Fingerprints (ADR-0004)
# ---------------------------------------------------------------------------

LANE_PROMPT_TEMPLATE_VERSION = "v1"

_GROUNDED_ANCHOR_TYPES: tuple[str, ...] = (
    "sound_alike",
    "conceptual_bridge",
    "contrast",
    "compound_bridge",
    "none",
)

_GENDER_SCHEMA_ARTICLES: tuple[str, ...] = ("der", "die", "das", "")


class LLMChatRunner(Protocol):
    """Minimal OpenAI-compatible local LLM seam satisfied by `enrich.LLMRunner`."""

    def chat_json(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 450,
        response_format: dict[str, Any] | None = None,
    ) -> str: ...


def _require_canonical_lane(lane: str) -> HookLaneConfig:
    if lane not in HOOK_LANES:
        raise ValueError(
            f"Unknown Memory Hook lane {lane!r} "
            f"(valid: {', '.join(CANONICAL_HOOK_LANES)})."
        )
    return HOOK_LANES[lane]


_SHARED_HOOK_PROMPT_RULES = (
    "HARD RULES:\n"
    "- US ENGLISH ONLY: Use standard US English spelling and idioms.\n"
    "- STRICT Classroom-Safe (PG): No profanity, slurs, hate speech, sexual vulgarity, "
    "graphic violence, self-harm, or partisan politics.\n"
    "- PLAIN TEXT ONLY: Zero HTML tags and zero Markdown formatting (*, **, _, `, #).\n"
    "- NO FABRICATED ETYMOLOGY: Never claim a word 'comes from', 'derives from', 'stems from', "
    "'originally meant', is 'cognate with', or cites Old/Middle High German, Proto-Germanic, "
    "or Latin/Greek/French roots.\n"
    "- NO FORMULAIC OPENERS: Never start the hook with 'Think of ...' or 'Think about ...'.\n"
    "- CONCRETE ANCHOR REQUIRED: Whenever 'skip' is false and 'hook' is non-empty, 'anchor' "
    "MUST be a specific concrete cue word, image, or peg — never empty, never 'none', and "
    "never a verbatim copy of the German lemma or English definition.\n"
    "- SKIP WHEN UNNECESSARY: If no genuinely memorable cue adds value (e.g., an obvious "
    "English cognate or transparent compound), set 'skip' to true and leave 'hook' and "
    "'anchor' as empty strings (\"\")."
)


def build_lane_system_prompt(lane: str) -> str:
    """Build the dedicated system prompt for one canonical Memory Hook lane."""
    cfg = _require_canonical_lane(lane)
    bounds = cfg.length_bounds

    if lane == "grounded":
        return (
            "You are an expert German-for-English-learners memory writer creating a "
            "Grounded Hook (practical, realistic everyday memory bridge).\n\n"
            f"{_SHARED_HOOK_PROMPT_RULES}\n\n"
            "GROUNDED HOOK RULES:\n"
            "- Build a crisp, realistic sound-alike, conceptual bridge, false-friend contrast, "
            "or compound bridge linking the German form/sound directly to its English meaning.\n"
            "- Never merely restate the card's definition or paraphrase its existing etymology story.\n"
            f"- LENGTH: {bounds.min_chars}-{bounds.max_chars} chars, <= {bounds.max_words} words, "
            f"1-{bounds.max_sentences} crisp sentences.\n\n"
            "Return ONLY a strict JSON object with exact keys:\n"
            '  {"skip": boolean, "anchor": string, "anchor_type": '
            '"sound_alike"|"conceptual_bridge"|"contrast"|"compound_bridge"|"none", "hook": string}\n'
            'When skipping, set "skip": true, "anchor": "", "anchor_type": "none", "hook": "".'
        )

    if lane == "vivid":
        return (
            "You are an expert German-for-English-learners memory writer creating a "
            "Vivid Scene (concrete, interactive, bizarre, sensory mental movie).\n\n"
            f"{_SHARED_HOOK_PROMPT_RULES}\n\n"
            "VIVID SCENE RULES:\n"
            "- Craft an unforgettable, kinetic, visually exaggerated scene linking the German "
            "sound/form to the English meaning through an active 'scene_action'.\n"
            "- If an existing Grounded Hook is provided, pick a completely different concrete "
            "anchor and action so the Vivid Scene is genuinely distinct (never a paraphrase).\n"
            "- Never merely restate the card's definition or paraphrase its existing etymology story.\n"
            f"- LENGTH: {bounds.min_chars}-{bounds.max_chars} chars, <= {bounds.max_words} words, "
            f"1-{bounds.max_sentences} crisp sentences.\n\n"
            "Return ONLY a strict JSON object with exact keys:\n"
            '  {"skip": boolean, "anchor": string, "scene_action": string, "hook": string}\n'
            'When skipping, set "skip": true, "anchor": "", "scene_action": "", "hook": "".'
        )

    return (
        "You are an expert German-for-English-learners memory writer creating a "
        "Gender Anchor (locking in a singular German noun's exact definite article).\n\n"
        f"{_SHARED_HOOK_PROMPT_RULES}\n\n"
        "GENDER ANCHOR RULES:\n"
        "- Focus strictly on anchoring the noun's EXACT definite article (der, die, or das). "
        "Even when the noun is an English cognate in meaning (e.g., das Ende, die Butter), "
        "anchor the unexpected gender without wasting words explaining the meaning.\n"
        "- Include the exact target article (der, die, or das) in 'hook' and match it in 'article'.\n"
        "- Do NOT mention any conflicting article unless this noun is a multi-gender homograph "
        "and you are explicitly contrasting it with its homograph partner.\n"
        f"- LENGTH: {bounds.min_chars}-{bounds.max_chars} chars, <= {bounds.max_words} words, "
        f"strictly {bounds.max_sentences} crisp sentence.\n\n"
        "Return ONLY a strict JSON object with exact keys:\n"
        '  {"skip": boolean, "article": "der"|"die"|"das"|"", "anchor": string, "hook": string}\n'
        'When skipping, set "skip": true, "article": "", "anchor": "", "hook": "".'
    )


def build_lane_response_schema(lane: str) -> dict[str, Any]:
    """Build the strict OpenAI-compatible JSON schema enforcing mandatory anchor fields."""
    _require_canonical_lane(lane)

    if lane == "grounded":
        props: dict[str, Any] = {
            "skip": {"type": "boolean"},
            "anchor": {"type": "string"},
            "anchor_type": {"type": "string", "enum": list(_GROUNDED_ANCHOR_TYPES)},
            "hook": {"type": "string"},
        }
        required = ["skip", "anchor", "anchor_type", "hook"]
    elif lane == "vivid":
        props = {
            "skip": {"type": "boolean"},
            "anchor": {"type": "string"},
            "scene_action": {"type": "string"},
            "hook": {"type": "string"},
        }
        required = ["skip", "anchor", "scene_action", "hook"]
    else:
        props = {
            "skip": {"type": "boolean"},
            "article": {"type": "string", "enum": list(_GENDER_SCHEMA_ARTICLES)},
            "anchor": {"type": "string"},
            "hook": {"type": "string"},
        }
        required = ["skip", "article", "anchor", "hook"]

    return {
        "type": "json_schema",
        "json_schema": {
            "name": f"memory_hook_{lane}",
            "strict": True,
            "schema": {
                "type": "object",
                "properties": props,
                "required": required,
                "additionalProperties": False,
            },
        },
    }


def build_lane_user_prompt(
    card: Card,
    lane: str,
    triage: TriageDecision,
    *,
    existing_grounded: str = "",
    is_multi_gender_homograph: bool = False,
    homograph_partners: Sequence[Card] = (),
    position: int | None = None,
    etymology_context: str = "",
) -> str:
    """Render deterministic per-(card, lane) prompt context for local-AI generation."""
    cfg = _require_canonical_lane(lane)
    lines = [
        f"Lane: {lane} ({cfg.label})",
        f"Triage priority: {triage.tier} ({triage.reason})",
        f"Word: {card.display_word} (lemma: {card.lemma})",
        f"POS: {card.pos}",
    ]
    if position is not None:
        lines.append(f"Deck position: {position}")
    if card.ipa:
        lines.append(f"IPA: /{card.ipa}/")
    if card.morphology:
        morph_bits = [
            f"{k}={v}"
            for k, v in sorted(card.morphology.items())
            if isinstance(v, (str, bool, int)) and v != ""
        ]
        if morph_bits:
            lines.append(f"Morphology: {', '.join(morph_bits)}")
    if lane == "gender":
        gender = _singular_noun_gender(card)
        if gender is not None:
            lines.append(
                f"Target definite article: {_SINGULAR_GENDER_TO_ARTICLE[gender]}"
            )
    if card.parts:
        parts_str = " + ".join(
            f"{p.text} ({p.gloss})" if p.gloss else p.text for p in card.parts
        )
        lines.append(f"Parts: {parts_str}")
    lines.append(f"Definition: {card.definition}")
    if card.disambig_hint:
        lines.append(f"Disambiguation: {card.disambig_hint}")
    lines.append(f"Example DE: {card.example.de}")
    lines.append(f"Example EN: {card.example.en}")
    if card.story is not None and card.story.text:
        lines.append(f"Existing story (do not repeat): {card.story.text}")
    if etymology_context.strip():
        lines.append(f"Wiktionary context: {etymology_context.strip()}")
    if lane == "vivid" and existing_grounded.strip():
        lines.append(
            "Existing Grounded Hook (pick a completely different concrete anchor and scene; "
            f"do not paraphrase): {existing_grounded.strip()}"
        )
    if is_multi_gender_homograph:
        other_partners = [
            p for p in homograph_partners if p.canonical_key != card.canonical_key
        ]
        if other_partners:
            partner_bits = "; ".join(
                f"{p.display_word} = {p.definition}" for p in other_partners
            )
            lines.append(
                f"Multi-gender homograph partner(s) (contrast the article clearly): {partner_bits}"
            )
    return "\n".join(lines)


def compute_lane_prompt_sha256(lane: str) -> str:
    """Compute canonical SHA-256 fingerprint for one lane's system prompt and JSON schema."""
    _require_canonical_lane(lane)
    payload = {
        "lane": lane,
        "template_version": LANE_PROMPT_TEMPLATE_VERSION,
        "system_prompt": build_lane_system_prompt(lane),
        "response_schema": build_lane_response_schema(lane),
    }
    blob = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def compute_lanes_prompt_sha256(lanes: Sequence[str]) -> str:
    """Compute canonical SHA-256 fingerprint over an ordered sequence of canonical lanes."""
    parsed = parse_hook_lanes(lanes)
    payload = [
        {"lane": lane, "prompt_sha256": compute_lane_prompt_sha256(lane)}
        for lane in parsed
    ]
    blob = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class LaneGenerationResult:
    """Outcome of per-lane local-AI generation and shared Layer 1 QA."""

    canonical_key: str
    lane: str
    triage: TriageDecision
    hook: str
    anchor: str
    skipped: bool
    passed_qa: bool
    attempts: int
    retries: int
    temperature: float
    latency_s: float
    qa_failures: tuple[str, ...] = ()
    cross_lane_overlap: float = 0.0
    boilerplate_opener: bool = False
    raw_response: str = ""
    error: str | None = None
    anchor_type: str = ""
    scene_action: str = ""
    article: str = ""
    valid_json: bool = True


def _parse_lane_payload(
    raw_response: str,
    *,
    lane: str,
) -> tuple[dict[str, Any] | None, str | None]:
    """Strictly parse a per-lane JSON response object and validate required field types."""
    try:
        data = json.loads((raw_response or "").strip())
    except (json.JSONDecodeError, ValueError, TypeError) as exc:
        return None, f"json_error:{type(exc).__name__}"

    if not isinstance(data, dict):
        return None, "json_error:not_object"

    required_keys = ["skip", "anchor", "hook"]
    if lane == "grounded":
        required_keys.append("anchor_type")
    elif lane == "vivid":
        required_keys.append("scene_action")
    elif lane == "gender":
        required_keys.append("article")

    missing = [k for k in required_keys if k not in data]
    if missing:
        return None, f"missing_keys:{','.join(missing)}"

    if not isinstance(data["skip"], bool):
        return None, "invalid_type:skip"
    if not isinstance(data["anchor"], str):
        return None, "invalid_type:anchor"
    if not isinstance(data["hook"], str):
        return None, "invalid_type:hook"

    if lane == "grounded":
        anchor_type = data["anchor_type"]
        if (
            not isinstance(anchor_type, str)
            or anchor_type not in _GROUNDED_ANCHOR_TYPES
        ):
            return None, "invalid_value:anchor_type"
    elif lane == "vivid":
        if not isinstance(data["scene_action"], str):
            return None, "invalid_type:scene_action"
    elif lane == "gender":
        article = data["article"]
        if not isinstance(article, str) or article not in _GENDER_SCHEMA_ARTICLES:
            return None, "invalid_value:article"

    return data, None


def generate_lane_hook(
    card: Card,
    lane: str,
    *,
    context: DeckTriageContext | None = None,
    triage: TriageDecision | None = None,
    runner: LLMChatRunner | None = None,
    temperature: float | None = None,
    max_tokens: int = 320,
    max_attempts: int = 3,
    existing_grounded: str = "",
    etymology_context: str = "",
    cross_lane_threshold: float = 0.50,
    clock: Callable[[], float] = time.perf_counter,
) -> LaneGenerationResult:
    """Generate and Layer-1-validate one (card, lane) Memory Hook with QA-feedback retries."""
    cfg = _require_canonical_lane(lane)
    eff_temp = cfg.default_temperature if temperature is None else float(temperature)
    eff_max_attempts = max(1, int(max_attempts))

    ctx = (
        context
        if context is not None
        else build_deck_triage_context({card.canonical_key: card})
    )
    decision = triage if triage is not None else triage_card_for_lane(card, lane, ctx)

    if decision.tier == "skip_obvious":
        return LaneGenerationResult(
            canonical_key=card.canonical_key,
            lane=lane,
            triage=decision,
            hook="",
            anchor="",
            skipped=True,
            passed_qa=True,
            attempts=0,
            retries=0,
            temperature=eff_temp,
            latency_s=0.0,
        )

    if runner is None:
        raise ValueError(
            "An LLMChatRunner instance is required for non-skipped Memory Hook generation."
        )

    is_homograph = card.lemma in ctx.multi_gender_noun_lemmas
    partners = tuple(
        p
        for p in ctx.homograph_partners_by_lemma.get(card.lemma, ())
        if p.canonical_key != card.canonical_key
    )
    position = ctx.order_positions.get(card.canonical_key)

    system_prompt = build_lane_system_prompt(lane)
    user_prompt = build_lane_user_prompt(
        card,
        lane,
        decision,
        existing_grounded=existing_grounded,
        is_multi_gender_homograph=is_homograph,
        homograph_partners=partners,
        position=position,
        etymology_context=etymology_context,
    )
    response_schema = build_lane_response_schema(lane)
    messages: list[dict[str, str]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    t0 = clock()
    attempts_used = 0
    raw_response = ""
    last_failures: tuple[str, ...] = ()
    last_overlap = 0.0
    last_boilerplate = False
    last_error: str | None = None
    last_valid_json = True

    expected_gender = _singular_noun_gender(card) if lane == "gender" else None
    expected_article = (
        _SINGULAR_GENDER_TO_ARTICLE[expected_gender]
        if expected_gender is not None
        else ""
    )

    for attempt in range(eff_max_attempts):
        attempts_used = attempt + 1
        raw_response = runner.chat_json(
            messages,
            temperature=eff_temp,
            max_tokens=max_tokens,
            response_format=response_schema,
        )

        parsed, parse_err = _parse_lane_payload(raw_response, lane=lane)
        if parsed is None:
            last_valid_json = False
            last_error = parse_err
            last_failures = (parse_err or "invalid_json",)
            last_overlap = 0.0
            last_boilerplate = False
            if attempt < eff_max_attempts - 1:
                messages.append({"role": "assistant", "content": raw_response[:600]})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"Your reply failed strict JSON schema parsing ({parse_err}). "
                            "Return ONLY a valid JSON object matching the exact lane schema."
                        ),
                    }
                )
                continue
            break

        last_valid_json = True
        last_error = None

        skip_flag = bool(parsed["skip"])
        anchor_text = parsed["anchor"].strip()
        hook_raw = parsed["hook"]
        hook_clean = hook_raw.strip()
        anchor_type = str(parsed.get("anchor_type", "")).strip()
        scene_action = str(parsed.get("scene_action", "")).strip()
        article_val = str(parsed.get("article", "")).strip()

        if skip_flag and hook_clean:
            failures: list[str] = ["skip_true_with_non_empty_hook"]
            last_failures = tuple(failures)
            last_overlap = 0.0
            last_boilerplate = is_boilerplate_opener(hook_clean)
            if attempt < eff_max_attempts - 1:
                messages.append({"role": "assistant", "content": raw_response[:600]})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "Fix QA issue: skip_true_with_non_empty_hook. "
                            "If skipping, set 'skip': true and 'hook': ''; "
                            "otherwise set 'skip': false with a concrete 'anchor' and valid 'hook'."
                        ),
                    }
                )
                continue
            break

        if skip_flag or not hook_clean:
            elapsed = max(0.0, clock() - t0)
            return LaneGenerationResult(
                canonical_key=card.canonical_key,
                lane=lane,
                triage=decision,
                hook="",
                anchor="",
                skipped=True,
                passed_qa=True,
                attempts=attempts_used,
                retries=max(0, attempts_used - 1),
                temperature=eff_temp,
                latency_s=elapsed,
                raw_response=raw_response,
                anchor_type=anchor_type,
                scene_action=scene_action,
                article=article_val,
                valid_json=True,
            )

        schema_failures: list[str] = []
        if lane == "grounded" and anchor_type == "none":
            schema_failures.append("anchor_type_none_for_non_empty_hook")
        elif lane == "vivid" and not scene_action:
            schema_failures.append("missing_scene_action")
        elif lane == "gender" and expected_article and article_val != expected_article:
            schema_failures.append(
                f"schema_article_mismatch:{article_val or 'empty'}!={expected_article}"
            )

        qa = validate_hook_candidate(
            hook_raw,
            card=card,
            lane=lane,
            anchor=anchor_text,
            require_anchor=True,
            enforce_boilerplate_guard=True,
            is_multi_gender_homograph=is_homograph,
            peer_hook=(existing_grounded if lane == "vivid" else ""),
            cross_lane_threshold=cross_lane_threshold,
        )
        all_failures = tuple(schema_failures) + qa.failures
        last_failures = all_failures
        last_overlap = qa.cross_lane_overlap
        last_boilerplate = qa.boilerplate_opener

        if not all_failures:
            elapsed = max(0.0, clock() - t0)
            return LaneGenerationResult(
                canonical_key=card.canonical_key,
                lane=lane,
                triage=decision,
                hook=qa.hook,
                anchor=qa.anchor,
                skipped=False,
                passed_qa=True,
                attempts=attempts_used,
                retries=max(0, attempts_used - 1),
                temperature=eff_temp,
                latency_s=elapsed,
                qa_failures=(),
                cross_lane_overlap=qa.cross_lane_overlap,
                boilerplate_opener=qa.boilerplate_opener,
                raw_response=raw_response,
                anchor_type=anchor_type,
                scene_action=scene_action,
                article=article_val,
                valid_json=True,
            )

        if attempt < eff_max_attempts - 1:
            bullet_list = "\n- ".join(all_failures)
            messages.append({"role": "assistant", "content": raw_response[:600]})
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "Fix ALL Layer 1 QA issues below and return ONLY valid JSON "
                        f"matching the {lane} schema:\n- {bullet_list}"
                    ),
                }
            )

    elapsed = max(0.0, clock() - t0)
    return LaneGenerationResult(
        canonical_key=card.canonical_key,
        lane=lane,
        triage=decision,
        hook="",
        anchor="",
        skipped=False,
        passed_qa=False,
        attempts=attempts_used,
        retries=max(0, attempts_used - 1),
        temperature=eff_temp,
        latency_s=elapsed,
        qa_failures=last_failures,
        cross_lane_overlap=last_overlap,
        boilerplate_opener=last_boilerplate,
        raw_response=raw_response,
        error=last_error,
        valid_json=last_valid_json,
    )
