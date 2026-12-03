"""Extract German compound/derivation parts from Wiktionary v2 for a clean-room lexicon."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from wordfreq import zipf_frequency

from anki_german.vocab import (
    _FORCE_FOLD_INFLECTIONS,
    _GERMAN_WORD_RE,
    _META_NOUN_GLOSS_RE,
    _SENTENCE_INITIAL_FOLD_TO_LOWER,
    _TRUE_GERUND_NOUNS,
    _TRUE_PARTICIPIAL_ADJS,
    LexiconEntry,
    _is_valid_learner_entry,
    _select_entries_for_surface,
    load_leipzig_frequencies,
    make_canonical_key,
)
from anki_german.wiktionary import WiktionaryEntry, WiktionaryIndex

# Common German linking letters (Fugenlaute)
_LINKING_ELEMENTS = frozenset(
    {"-s-", "-es-", "-n-", "-en-", "-er-", "-e-", "-ns-", "-ens-"}
)

# Wiktionary inline template modifiers like "ge-<pos:expressing the terminative aspect>"
_INLINE_MODIFIER_RE = re.compile(r"<([^:>]+):([^>]*)>")
_INLINE_ANY_MODIFIER_RE = re.compile(r"<[^>]+>")
_GLOSS_TOKEN_RE = re.compile(r"[a-z]{3,}")

_POS_HINT_MAP: dict[str, str] = {
    "n": "noun",
    "noun": "noun",
    "v": "verb",
    "verb": "verb",
    "a": "adj",
    "adj": "adj",
    "adjective": "adj",
    "adv": "adv",
    "adverb": "adv",
    "prep": "prep",
    "preposition": "prep",
    "det": "det",
    "determiner": "det",
    "pron": "pron",
    "pronoun": "pron",
    "num": "num",
    "numeral": "num",
}

_LEGIT_FORM_OF_TAGS: frozenset[str] = frozenset(
    {
        "participle",
        "past",
        "present",
        "agent",
        "noun-from-verb",
        "alternative",
        "alt-of",
    }
)
_LEGIT_META_GLOSS_PREFIXES: tuple[str, ...] = (
    "agent noun of",
    "past participle of",
    "present participle of",
    "alternative form of",
)

# Explicit homograph disambiguation when template glosses are absent or Core holds a different POS (F08, Ticket #20)
_PREFERRED_ROOT_CANONICAL: dict[tuple[str, str], str] = {
    ("umstellen", "Umstellung"): "umstellen|verb|sep",
    ("Band", "Bandbreite"): "Band|noun|n",
    ("laut", "Lautsprecher"): "laut|adj|",
    ("eben", "Ebene"): "eben|adj|",
}

# Preferred-POS pairs that should link if present in the lexicon, else demote to Excluded Root with clean sense gloss
_LEXICON_ONLY_PREFERRED_ROOTS: dict[tuple[str, str], str] = {
    ("eben", "Ebene"): "flat, level",
}

# Inseparable / bound German prefixes that should never be treated as standalone cards
_BOUND_PREFIXES = frozenset(
    {
        "be",
        "ge",
        "ver",
        "er",
        "ent",
        "emp",
        "zer",
        "miss",
        "un",
        "ur",
        "dar",
        "erz",
        "anti",
        "ex",
        "ko",
        "re",
        "de",
        "dis",
        "in",
        "kilo",
        "milli",
        "mikro",
        "mega",
        "giga",
        "bio",
        "neo",
        "pseudo",
        "sub",
        "super",
        "hyper",
        "inter",
        "trans",
        "poly",
        "mono",
        "auto",
        "tele",
        "foto",
        "photo",
        "elektro",
        "hydro",
        "thermo",
        "euro",
        "sozio",
        "öko",
        "psycho",
        # F09 & F10: Directional prefix ein- ("in, into") and bound lowercase prefixes
        "ein",
        "general",
        "vize",
        "haupt",
        "letzt",
    }
)

# Lowercase Wiktionary prefix tokens that represent transparent modern noun stems (F10)
_NOUN_STEM_PREFIXES = frozenset({"grund"})

# Function words occasionally mistagged as open-class POS (e.g. zusammen|adj|) — F20
_OPAQUE_FUNCTION_LEMMAS = frozenset({"zusammen"})

# Function-word POS whose etymological parts are explained in Story only (never pulled ahead as prerequisites)
OPAQUE_FUNCTION_POS = frozenset(
    {
        "adv",
        "conj",
        "prep",
        "pron",
        "particle",
        "intj",
        "article",
        "det",
        "contraction",
        "num",
    }
)

# Historical opaque fossil roots (unconditionally Story-only across BOTH compounds and derivations — F06)
_OPAQUE_FOSSIL_ROOTS = frozenset(
    {
        "Geselle",
        "Wirt",
        "Haupt",
        "Wehr",
        "Dings",
        "Bürge",
        "Knecht",
        "Weile",
        "Statt",
        "Fug",
        "Fuge",
        "Mahl",
        "Kunde",
        "Wesen",
        "Heit",
        "Tum",
        "Schaft",
        "Lich",
        "Gleich",
        "Magd",
    }
)

# Retained alias for compatibility; both sets are now enforced unconditionally
_COMPOUND_FOSSIL_ROOTS = frozenset({"Wehr", "Haupt", "Mahl", "Wirt", "Weile", "Kunde"})

# Audited pair-level semantic-opacity exclusions: (root_lemma, dependent_lemma) -> Story-only (F06, F12)
# Includes all 8 unanimous Pulled-Forward Core exclusions (P01..P08), drifted ahead/surf edges,
# and unanimous 3/3 semantically drifted Added Roots while preserving transparent sibling edges.
_OPAQUE_ROOT_PAIRS: frozenset[tuple[str, str]] = frozenset(
    {
        # P01: gemein ("mean, nasty") -> gemeinsam/Gemeinde/allgemein/Gemeinschaft
        ("gemein", "gemeinsam"),
        ("gemein", "Gemeinde"),
        ("gemein", "allgemein"),
        ("gemein", "Gemeinschaft"),
        ("gemein", "gemeinnützig"),
        # P02: Hang ("slope") -> Zusammenhang
        ("Hang", "Zusammenhang"),
        ("Hang", "zusammenhängen"),
        # P03: Schrank ("cupboard") -> einschränken/beschränken (KEEP Schrank -> Kühlschrank!)
        ("Schrank", "einschränken"),
        ("Schrank", "Einschränkung"),
        ("Schrank", "beschränken"),
        ("Schrank", "Beschränkung"),
        # P04: zügig ("brisk") -> großzügig ("generous")
        ("zügig", "großzügig"),
        # P05: manch ("many a") -> Menge ("amount, crowd")
        ("manch", "Menge"),
        # P06: nötigen ("coerce") -> benötigen ("need")
        ("nötigen", "benötigen"),
        # P07: fügen ("join") -> verfügen (KEEP fügen -> hinzufügen!)
        ("fügen", "verfügen"),
        ("fügen", "Verfügung"),
        # P08: scheiden ("divorce/separate") -> entscheiden/unterscheiden (KEEP scheiden -> Scheidung!)
        ("scheiden", "entscheiden"),
        ("scheiden", "unterscheiden"),
        ("scheiden", "Entscheidung"),
        ("scheiden", "Unterschied"),
        ("scheiden", "entscheidend"),
        ("scheiden", "unterschiedlich"),
        # Drifted ahead / core links (F06)
        ("Zeug", "zeugen"),
        ("Schild", "schildern"),
        ("Acht", "achten"),
        # Drifted diachronic surf edges (F12)
        ("Burg", "Bürger"),
        ("Rat", "Gerät"),
        ("Kanzel", "Kanzler"),
        ("Sieb", "sieben"),
        ("Tracht", "Eintracht"),
        ("Wesen", "wesentlich"),
        ("Bote", "Gebot"),
        ("Bote", "Angebot"),
        ("Bote", "Botschaft"),
        ("bedingen", "Bedingung"),
        ("resultieren", "Resultat"),
        ("universitär", "Universität"),
        # Unanimous 3/3 semantically drifted / archaic / non-PG Added Roots (F06)
        ("Glied", "Mitglied"),
        ("Anstalt", "veranstalten"),
        ("Anstalt", "Veranstaltung"),
        ("Gunst", "günstig"),
        ("Fang", "Umfang"),
        ("Leiden", "Leidenschaft"),
        ("missen", "vermissen"),
        ("winden", "überwinden"),
        ("edel", "Adler"),
        ("währen", "Währung"),
        ("wüst", "Wüste"),
        ("Funke", "Funk"),
        ("Gut", "Gutschein"),
        ("wischen", "erwischen"),
        ("vergewaltigen", "Vergewaltigung"),
        ("fechten", "Gefecht"),
        ("letzen", "verletzen"),
        ("leidig", "beleidigen"),
        ("stet", "stetig"),
        ("langen", "verlangen"),
        ("langen", "erlangen"),
        # Ticket #20 Consensus Diagnosis: opaque Added Roots & drifted/suppletive/wrong-POS Core edges
        ("wickeln", "entwickeln"),
        ("Steig", "Bahnsteig"),
        ("Hub", "Hubschrauber"),
        ("reichen", "reichlich"),
        ("minder", "Minderheit"),
        ("wenig", "Minderheit"),
        ("Satz", "Einsatz"),
        ("Satz", "Grundsatz"),
        ("Satz", "Gegensatz"),
        ("Satz", "Ansatz"),
        ("mögen", "möglich"),
        ("mögen", "Vermögen"),
        ("wohl", "Wohlstand"),
        ("dürfen", "bedürfen"),
    }
)

# Per-sense / all-sense disqualifier tags for Added Roots (F05: REQ-ROOT-03, REQ-ROOT-04)
_BAD_ADDED_ROOT_TAGS = frozenset(
    {
        "archaic",
        "obsolete",
        "dated",
        "historical",
        "dialectal",
        "regional",
        "Austria",
        "Austrian",
        "Switzerland",
        "Swiss",
        "Liechtenstein",
        "Southern-Germany",
        "Bavaria",
        "Northern-Germany",
        "Central-Germany",
        "Low-German",
        "pejorative",
        "derogatory",
        "vulgar",
        "offensive",
        "slang",
        "nonstandard",
        "proscribed",
        "eye-dialect",
        "no-predicative-form",
        "literary",
        "poetic",
        "rare",
        "uncommon",
    }
)

# Target Wiktionary etymology templates (F12: adds com+/af+/pre+/suf+/con+, ety/etymon, surf/surface analysis;
# Guardrails 1 & 2: deliberately EXCLUDES deverbal, back-form/back-formation, and univerbation/univ!)
_PREREQ_TEMPLATES = frozenset(
    {
        "compound",
        "com",
        "com+",
        "affix",
        "af",
        "af+",
        "prefix",
        "pre",
        "pre+",
        "suffix",
        "suf",
        "suf+",
        "confix",
        "con",
        "con+",
        "ety",
        "etymon",
        "surf",
        "surface analysis",
    }
)

_ETYMON_OPS: dict[str, str] = {
    ":af": "af",
    ":affix": "affix",
    ":com": "com",
    ":compound": "compound",
    ":pre": "pre",
    ":prefix": "prefix",
    ":suf": "suf",
    ":suffix": "suffix",
    ":con": "con",
    ":confix": "confix",
}

_SURF_SHIFT_OPS: dict[str, str] = {
    "+af": "af",
    "+affix": "affix",
    "+com": "com",
    "+compound": "compound",
    "+pre": "pre",
    "+prefix": "prefix",
    "+suf": "suf",
    "+suffix": "suffix",
    "+con": "con",
    "+confix": "confix",
}

_FOREIGN_LANG_PREFIX_RE = re.compile(r"^([a-z]{2,4}(?:-[a-z0-9]+)*):(.*)$")
_CIRCUMFIX_RE = re.compile(r"^([A-Za-zÄÖÜäöüß]+-)\s+(-[A-Za-zÄÖÜäöüß]+)$")

# Unhyphenated final derivational suffixes occasionally written without leading '-' (F13: Freiheit -> heit)
_UNHYPHENATED_SUFFIXES = frozenset(
    {
        "heit",
        "keit",
        "schaft",
        "ung",
        "tum",
        "lich",
        "ig",
        "isch",
        "bar",
        "sam",
        "haft",
        "chen",
        "lein",
        "ieren",
    }
)

# Overt final derivational suffixes used to detect suffix-dropping templates in F14 (e.g. aufmerksam -> -sam)
_OVERT_DERIV_SUFFIXES: tuple[str, ...] = (
    "schaft",
    "igkeit",
    "ieren",
    "heit",
    "keit",
    "lich",
    "isch",
    "haft",
    "chen",
    "lein",
    "ung",
    "tum",
    "bar",
    "sam",
    "los",
    "ig",
)

# Strict case-preserving folded lemma rank cap for Promotable Added Roots (REQ-ROOT-03)
MAX_PROMOTABLE_LEMMA_RANK = 15_000

# Legacy Zipf fallback used only when callers omit lemma_ranks in lightweight tests
MIN_ROOT_ZIPF = 3.0

# Curated gloss normalizations for retained Promotable Roots where Wiktionary's first gloss is archaic/narrow
_ROOT_GLOSS_OVERRIDES: dict[str, str] = {
    "wandeln": "to change, transform",
    "Schirm": "umbrella; screen, shield",
    "minder": "less, fewer",
}

PartStatus = Literal[
    "ahead",
    "behind",
    "missing",
    "skipped_low_freq",
    "skipped_opaque",
    "archaic_or_bound",
]
WordKind = Literal["compound", "derivation", "simple"]


@dataclass
class PartCheck:
    part: str  # Case-preserved German part lemma (or resolved base lemma)
    status: PartStatus
    canonical_key: str = ""  # Canonical key if resolved to a lexicon/synthesized entry
    raw_part: str = ""  # Original part token if normalized (e.g. Kranker -> krank)
    part_rank: int | None = None
    part_gloss: str = ""
    part_zipf: float = 0.0
    lemma_rank: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> PartCheck:
        return cls(
            part=d["part"],
            status=d["status"],
            canonical_key=d.get("canonical_key", ""),
            raw_part=d.get("raw_part", ""),
            part_rank=d.get("part_rank"),
            part_gloss=d.get("part_gloss", ""),
            part_zipf=d.get("part_zipf", 0.0),
            lemma_rank=d.get("lemma_rank"),
        )


def compute_folded_lemma_ranks_from_probs(
    wiki: WiktionaryIndex,
    leipzig_prob: Mapping[str, float],
) -> dict[str, int]:
    """Compute case-preserving folded lemma ranks (1..N) with fixed Pass-2 sentence-initial discount.

    Fixes F04: Pass 2 subtracts `discount * p_low` strictly from the ambiguous singular
    surface `p_exact = leipzig_prob.get(tok, 0.0)` while preserving unambiguous plural/inflected
    probability mass (`p_folded - p_exact`), so real nouns like `Tritt` (`Tritte`) keep accurate
    ranks while sentence-initial ghosts (`Schied`, `Selbst`) drop out cleanly.
    """
    standalone_cache: dict[str, list[WiktionaryEntry]] = {}
    folded_prob: dict[str, float] = {}

    def _get_standalone(tok: str) -> list[WiktionaryEntry]:
        if tok in standalone_cache:
            return standalone_cache[tok]
        if tok in _FORCE_FOLD_INFLECTIONS or tok in _SENTENCE_INITIAL_FOLD_TO_LOWER:
            standalone_cache[tok] = []
            return []
        raw = wiki.lookup_exact(tok, include_inflections=False)
        selected = _select_entries_for_surface(tok, raw)
        if not selected:
            standalone_cache[tok] = []
            return []

        # Fold verb participles (e.g., bewährt -> bewähren, verfasst -> verfassen) into their base verb
        if (
            len(selected) == 1
            and selected[0].pos == "adj"
            and tok.islower()
            and tok not in _TRUE_PARTICIPIAL_ADJS
        ):
            fofs = wiki.resolve_form_of_exact(tok, skip_archaic=True)
            if any(
                m.pos == "verb"
                and (
                    set(m.tags)
                    & {
                        "participle",
                        "past",
                        "preterite",
                        "third-person",
                        "second-person",
                    }
                )
                for m in fofs
            ):
                standalone_cache[tok] = []
                return []

        # Fold pure meta-gloss nouns ("gerund of...", "plural of...") into their base lemma
        if (
            len(selected) == 1
            and selected[0].pos == "noun"
            and tok[0].isupper()
            and tok not in _TRUE_GERUND_NOUNS
            and selected[0].glosses
            and all(_META_NOUN_GLOSS_RE.match(g.strip()) for g in selected[0].glosses)
        ):
            fofs = wiki.resolve_form_of_exact(tok, skip_archaic=True)
            if any(m.pos in {"noun", "adj", "verb"} and m.lemma != tok for m in fofs):
                standalone_cache[tok] = []
                return []

        standalone_cache[tok] = selected
        return selected

    for tok, prob in leipzig_prob.items():
        if prob <= 0.0 or not _GERMAN_WORD_RE.match(tok):
            continue
        if tok in _FORCE_FOLD_INFLECTIONS:
            tgt = _FORCE_FOLD_INFLECTIONS[tok]
            folded_prob[tgt] = folded_prob.get(tgt, 0.0) + prob
            continue
        if tok in _SENTENCE_INITIAL_FOLD_TO_LOWER:
            low = tok.lower()
            folded_prob[low] = folded_prob.get(low, 0.0) + prob
            continue
        if _get_standalone(tok):
            folded_prob[tok] = folded_prob.get(tok, 0.0) + prob
            continue

        fofs = wiki.resolve_form_of_exact(tok, skip_archaic=True)
        valid_targets: list[str] = []
        for m in fofs:
            if tok[0].isupper() != m.lemma[0].isupper():
                continue
            if _get_standalone(m.lemma) and m.lemma not in valid_targets:
                valid_targets.append(m.lemma)
        if len(valid_targets) == 1:
            tgt = valid_targets[0]
            folded_prob[tgt] = folded_prob.get(tgt, 0.0) + prob
        elif len(valid_targets) > 1:
            weights = [max(1e-12, leipzig_prob.get(t, 0.0)) for t in valid_targets]
            wsum = sum(weights)
            for tgt, w in zip(valid_targets, weights):
                folded_prob[tgt] = folded_prob.get(tgt, 0.0) + prob * (w / wsum)

    # Pass 2: Fixed sentence-initial capitalization discount applied strictly to p_exact
    corrected_prob: dict[str, float] = {}
    for tok, p_fold in folded_prob.items():
        if not _get_standalone(tok):
            continue
        p_ex = leipzig_prob.get(tok, 0.0)
        p_inf = max(0.0, p_fold - p_ex)
        p_corr = p_fold
        if tok[0].isupper() and tok not in {"Sie", "Ihr"}:
            low = tok.lower()
            p_low = leipzig_prob.get(low, 0.0)
            if p_low > 0.0:
                low_entries = _get_standalone(low)
                is_low_func = any(
                    e.pos
                    in {
                        "pron",
                        "article",
                        "det",
                        "conj",
                        "prep",
                        "adv",
                        "num",
                        "particle",
                        "contraction",
                        "intj",
                    }
                    for e in low_entries
                ) or (low in _FORCE_FOLD_INFLECTIONS)
                discount = 0.25 if is_low_func else 0.10
                p_corr = max(0.0, p_ex - discount * p_low) + p_inf
        if p_corr > 0.0:
            corrected_prob[tok] = p_corr

    ranked = sorted(corrected_prob.items(), key=lambda x: (-x[1], x[0]))
    return {tok: idx for idx, (tok, _) in enumerate(ranked, start=1)}


def compute_folded_lemma_ranks(
    wiki: WiktionaryIndex,
    leipzig_files: list[tuple[Path, float]],
) -> dict[str, int]:
    """Load Leipzig corpora and compute case-preserving folded lemma ranks (1..N)."""
    leipzig_prob = load_leipzig_frequencies(leipzig_files)
    return compute_folded_lemma_ranks_from_probs(wiki, leipzig_prob)


@dataclass
class WordAnalysis:
    canonical_key: str
    lemma: str
    pos: str
    disambiguator: str
    rank: int | None
    kind: WordKind
    template_name: str = ""
    lexical_parts: list[PartCheck] = field(default_factory=list)
    bound_affixes: list[str] = field(default_factory=list)
    linking: list[str] = field(default_factory=list)
    etymology_text: str = ""
    prereq_blocked_reason: str = ""  # Non-empty if function word / opaque

    @property
    def active_prereq_parts(self) -> list[PartCheck]:
        """Parts that participate in topological prerequisite ordering."""
        if self.prereq_blocked_reason:
            return []
        return [
            p
            for p in self.lexical_parts
            if p.status in {"ahead", "behind", "missing"} and p.canonical_key
        ]

    def to_dict(self) -> dict[str, Any]:
        return {
            "canonical_key": self.canonical_key,
            "lemma": self.lemma,
            "pos": self.pos,
            "disambiguator": self.disambiguator,
            "rank": self.rank,
            "kind": self.kind,
            "template_name": self.template_name,
            "lexical_parts": [p.to_dict() for p in self.lexical_parts],
            "bound_affixes": self.bound_affixes,
            "linking": self.linking,
            "etymology_text": self.etymology_text,
            "prereq_blocked_reason": self.prereq_blocked_reason,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> WordAnalysis:
        return cls(
            canonical_key=d["canonical_key"],
            lemma=d["lemma"],
            pos=d["pos"],
            disambiguator=d["disambiguator"],
            rank=d["rank"],
            kind=d["kind"],
            template_name=d.get("template_name", ""),
            lexical_parts=[PartCheck.from_dict(p) for p in d.get("lexical_parts", [])],
            bound_affixes=d.get("bound_affixes", []),
            linking=d.get("linking", []),
            etymology_text=d.get("etymology_text", ""),
            prereq_blocked_reason=d.get("prereq_blocked_reason", ""),
        )


@dataclass
class _ExtractedPart:
    text: str
    pos_hint: str = ""
    gloss_hint: str = ""
    id_hint: str = ""


def _parse_template_arg(val: str) -> tuple[str, str, str, str]:
    """Extract (clean_text, pos_hint, gloss_hint, id_hint) from a Wiktionary template arg."""
    pos_hint = ""
    gloss_hint = ""
    id_hint = ""
    for key, mval in _INLINE_MODIFIER_RE.findall(val):
        k_low = key.strip().lower()
        mv = mval.strip()
        if k_low == "pos" and not pos_hint:
            pos_hint = _POS_HINT_MAP.get(mv.lower(), mv.lower())
        elif k_low in {"t", "gloss"} and not gloss_hint:
            gloss_hint = mv
        elif k_low == "id" and not id_hint:
            id_hint = mv
    cleaned = _INLINE_ANY_MODIFIER_RE.sub("", val).strip()
    cleaned = cleaned.replace("[[", "").replace("]]", "")
    # Handle wiki piped links like "fahren|fährt"
    if "|" in cleaned:
        cleaned = cleaned.split("|", 1)[0]
    return cleaned.strip(), pos_hint, gloss_hint, id_hint


def _clean_template_arg(val: str) -> str:
    return _parse_template_arg(val)[0]


def _is_standalone_prefix(
    token: str,
    lex_by_exact: dict[str, list[LexiconEntry]],
    wiki: WiktionaryIndex,
) -> bool:
    """Strictly exact-case check for whether a prefix token is a standalone modern German word (F09, F10, F11)."""
    if len(token) < 2:
        return False
    # F11: Only match _BOUND_PREFIXES on lowercase tokens (never classify capitalized Auto/Foto as bound!)
    if token[0].islower() and token in _BOUND_PREFIXES:
        return False
    # F10: Genuine noun-stem prefixes (e.g. grund- -> Grund in Grundschule)
    if token in _NOUN_STEM_PREFIXES and token.capitalize() in lex_by_exact:
        return True
    # F10: Strictly exact-case lookup (no case-insensitive fallback!)
    if token in lex_by_exact:
        return not all(e.pos == "article" for e in lex_by_exact[token])
    return wiki.is_modern_standalone_word(token)


def _order_bound_affixes(affixes: list[str]) -> list[str]:
    """Order bound affixes left-to-right: prefixes (`be-`) before suffixes (`-en`) (F15)."""
    prefixes: list[str] = []
    suffixes: list[str] = []
    other: list[str] = []
    for a in affixes:
        if a.endswith("-") and not a.startswith("-"):
            if a not in prefixes:
                prefixes.append(a)
        elif a.startswith("-") and not a.endswith("-"):
            if a not in suffixes:
                suffixes.append(a)
        elif a not in other:
            other.append(a)
    return prefixes + other + suffixes


def _resolve_slash_alternative(
    token: str,
    word_lemma: str,
    lex_by_exact: dict[str, list[LexiconEntry]],
) -> str:
    """Resolve slash alternatives like 'Spiel/spielen' -> 'Spiel' cleanly (F13)."""
    opts = [o.strip() for o in token.split("/") if o.strip()]
    if not opts:
        return ""
    wlow = word_lemma.lower()
    in_lex_prefix = [
        o for o in opts if o in lex_by_exact and wlow.startswith(o.lower())
    ]
    if in_lex_prefix:
        return in_lex_prefix[0]
    in_lex = [o for o in opts if o in lex_by_exact]
    if in_lex:
        return in_lex[0]
    return opts[0]


def _extract_from_template_rich(
    word_lemma: str,
    tmpl: dict[str, Any],
    lex_by_exact: dict[str, list[LexiconEntry]],
    wiki: WiktionaryIndex,
) -> tuple[list[_ExtractedPart], list[str], list[str]] | None:
    """Extract (rich_lexical_parts, bound_affixes, linking) from modern German templates (F12, F13, F15)."""
    name = tmpl.get("name", "")
    args = tmpl.get("args") or {}

    eff_name = name
    start_idx = 2
    if name in {"ety", "etymon"}:
        if args.get("1") != "de":
            return None
        op = str(args.get("2") or "").strip().lower()
        if op not in _ETYMON_OPS:
            return None
        eff_name = _ETYMON_OPS[op]
        start_idx = 3
    elif name in {"surf", "surface analysis"}:
        arg1 = str(args.get("1") or "").strip()
        if arg1.startswith("+"):
            mapped = _SURF_SHIFT_OPS.get(arg1.lower())
            if not mapped or args.get("2") != "de":
                return None
            eff_name = mapped
            start_idx = 3
        elif arg1 == "de":
            eff_name = "surf"
            start_idx = 2
        else:
            return None
    else:
        if args.get("1") != "de":
            return None
        eff_name = name.rstrip("+")

    raw_items: list[_ExtractedPart] = []
    idx = start_idx
    slot = 1
    saw_foreign_or_invalid = False
    while str(idx) in args:
        raw_val = str(args[str(idx)] or "")
        # Reject broken Kaikki <LINK(...)> serialization (F13)
        if "<LINK(" in raw_val or raw_val.strip().startswith("[<LINK"):
            return None
        # F13: Check named lang{slot} != "de" (e.g., diskutieren lang1="la")
        lang_n = str(args.get(f"lang{slot}") or "").strip().lower()
        if lang_n and lang_n != "de":
            saw_foreign_or_invalid = True
            idx += 1
            slot += 1
            continue

        val, pos_h, gloss_h, id_h = _parse_template_arg(raw_val)
        if not gloss_h:
            gloss_h = str(
                args.get(f"t{slot}") or args.get(f"gloss{slot}") or ""
            ).strip()
        if not pos_h:
            raw_pos = str(args.get(f"pos{slot}") or "").strip().lower()
            pos_h = _POS_HINT_MAP.get(raw_pos, raw_pos)
        if not id_h:
            id_h = str(args.get(f"id{slot}") or "").strip()

        if val:
            # F13: Check inline lang: prefix (grc:δῆμος, la:redūcō, fr:organiser)
            m_lang = _FOREIGN_LANG_PREFIX_RE.match(val)
            if m_lang:
                lang_code, rest = m_lang.group(1), m_lang.group(2).strip()
                if lang_code != "de":
                    saw_foreign_or_invalid = True
                    idx += 1
                    slot += 1
                    continue
                val = rest
            if val:
                raw_items.append(
                    _ExtractedPart(
                        text=val, pos_hint=pos_h, gloss_hint=gloss_h, id_hint=id_h
                    )
                )
        idx += 1
        slot += 1

    if len(raw_items) < 2 and not (saw_foreign_or_invalid and raw_items):
        return None
    if not raw_items:
        return None

    lexical: list[_ExtractedPart] = []
    affixes: list[str] = []
    linking: list[str] = []

    for i, ep in enumerate(raw_items):
        item = ep.text

        # F13: Split circumfixes like "be- -en" into prefix "be-" + suffix "-en"
        m_circ = _CIRCUMFIX_RE.match(item)
        if m_circ:
            affixes.append(m_circ.group(1))
            affixes.append(m_circ.group(2))
            continue

        # F13: Skip multi-word phrasal bases containing whitespace (e.g., "Bericht erstatten")
        if " " in item:
            continue

        # F13: Resolve slash alternatives like "Spiel/spielen" -> "Spiel"
        if "/" in item:
            item = _resolve_slash_alternative(item, word_lemma, lex_by_exact)
            if not item:
                continue
            ep = _ExtractedPart(item, ep.pos_hint, ep.gloss_hint, ep.id_hint)

        if (
            item in _LINKING_ELEMENTS
            or (item.startswith("-") and item.endswith("-") and len(item) <= 5)
            or (
                0 < i < len(raw_items) - 1
                and item.lower() in {"s", "es", "n", "en", "er", "e", "ns", "ens"}
            )
        ):
            linking.append(item)
            continue

        if eff_name in {"prefix", "pre"} and i == 0:
            bare = item.rstrip("-")
            if _is_standalone_prefix(bare, lex_by_exact, wiki):
                resolved_bare = (
                    bare.capitalize() if bare in _NOUN_STEM_PREFIXES else bare
                )
                lexical.append(
                    _ExtractedPart(
                        resolved_bare, ep.pos_hint, ep.gloss_hint, ep.id_hint
                    )
                )
            else:
                affixes.append(bare + "-")
            continue

        if eff_name in {"suffix", "suf"} and i == len(raw_items) - 1:
            affixes.append("-" + item.lstrip("-"))
            continue

        if eff_name in {"confix", "con"}:
            if i == 0:
                bare = item.rstrip("-")
                if _is_standalone_prefix(bare, lex_by_exact, wiki):
                    resolved_bare = (
                        bare.capitalize() if bare in _NOUN_STEM_PREFIXES else bare
                    )
                    lexical.append(
                        _ExtractedPart(
                            resolved_bare, ep.pos_hint, ep.gloss_hint, ep.id_hint
                        )
                    )
                else:
                    affixes.append(bare + "-")
                continue
            if i == len(raw_items) - 1:
                affixes.append("-" + item.lstrip("-"))
                continue

        if item.startswith("-"):
            affixes.append(item)
        elif item.endswith("-"):
            bare = item.rstrip("-")
            if _is_standalone_prefix(bare, lex_by_exact, wiki):
                resolved_bare = (
                    bare.capitalize() if bare in _NOUN_STEM_PREFIXES else bare
                )
                lexical.append(
                    _ExtractedPart(
                        resolved_bare, ep.pos_hint, ep.gloss_hint, ep.id_hint
                    )
                )
            else:
                affixes.append(item)
        elif (
            i == len(raw_items) - 1
            and item.islower()
            and (
                item in _UNHYPHENATED_SUFFIXES
                or (
                    eff_name == "surf"
                    and item == "er"
                    and word_lemma.lower().endswith("er")
                )
            )
        ):
            # F13/F12: Normalize unhyphenated final suffixes (e.g., Freiheit 'heit' -> '-heit', Mieter 'er' -> '-er')
            affixes.append("-" + item)
        else:
            # F11: Match _BOUND_PREFIXES ONLY on lowercase tokens (keeps capitalized Auto/Foto as lexical nouns!)
            if item[0].islower() and item in _BOUND_PREFIXES and i == 0:
                affixes.append(item + "-")
            else:
                lexical.append(ep)

    lexical = [
        p
        for p in lexical
        if p.text != word_lemma and p.text.lower() != word_lemma.lower()
    ]
    if not lexical:
        return None
    return lexical, _order_bound_affixes(affixes), linking


def _extract_from_template(
    word_lemma: str,
    tmpl: dict[str, Any],
    lex_by_exact: dict[str, list[LexiconEntry]],
    wiki: WiktionaryIndex,
) -> tuple[list[str], list[str], list[str]] | None:
    """Extract (lexical_parts, bound_affixes, linking) from a single modern German template."""
    rich = _extract_from_template_rich(word_lemma, tmpl, lex_by_exact, wiki)
    if rich is None:
        return None
    lex_parts, affixes, linking = rich
    return [p.text for p in lex_parts], affixes, linking


def _gloss_tokens(texts: list[str]) -> set[str]:
    out: set[str] = set()
    for t in texts:
        for tok in _GLOSS_TOKEN_RE.findall((t or "").lower()):
            if tok not in {
                "the",
                "and",
                "for",
                "with",
                "from",
                "into",
                "that",
                "this",
                "one",
            }:
                out.add(tok)
    return out


def _gloss_overlap_score(cand_glosses: list[str], hint_tokens: set[str]) -> int:
    if not hint_tokens or not cand_glosses:
        return 0
    cand_toks = _gloss_tokens(cand_glosses)
    score = 2 * len(hint_tokens & cand_toks)
    for ht in hint_tokens:
        for ct in cand_toks:
            if (
                len(ht) >= 4
                and len(ct) >= 4
                and ht != ct
                and (ht.startswith(ct) or ct.startswith(ht))
            ):
                score += 1
    return score


def _pick_best_lex_hit(
    hits: list[LexiconEntry],
    *,
    parent_lemma: str = "",
    parent_glosses: list[str] | None = None,
    pos_hint: str = "",
    gloss_hint: str = "",
    id_hint: str = "",
) -> LexiconEntry:
    """Select the best homograph from `lex_by_exact` hits using POS, gloss, and separability cues (F08)."""
    if len(hits) == 1:
        return hits[0]

    part_lemma = hits[0].lemma
    pref_key = _PREFERRED_ROOT_CANONICAL.get((part_lemma, parent_lemma))
    if pref_key:
        for h in hits:
            if h.canonical_key == pref_key:
                return h

    hint_toks = _gloss_tokens([gloss_hint, id_hint])
    parent_toks = _gloss_tokens(parent_glosses or [])

    def _score(h: LexiconEntry) -> tuple[int, int, int, int, int, str]:
        pos_match = 1 if (pos_hint and h.pos == pos_hint) else 0
        g_overlap = _gloss_overlap_score(h.glosses, hint_toks)
        p_overlap = _gloss_overlap_score(h.glosses, parent_toks)
        # Prefer non-adjectival noun over adjectival homograph when gloss hints don't specify person
        non_adj_bonus = 0 if (h.pos == "noun" and h.morph.get("adjectival")) else 1
        return (
            pos_match,
            g_overlap,
            p_overlap,
            non_adj_bonus,
            -h.rank,
            h.canonical_key,
        )

    return max(hits, key=_score)


def _normalize_adjectival_noun_part(
    part: str,
    lex_by_exact: dict[str, list[LexiconEntry]],
    wiki: WiktionaryIndex,
) -> str:
    """Normalize adjectival-noun parts like 'Kranker' -> 'krank', 'Deutscher' -> 'deutsch'
    ONLY when `part` has NO non-adjectival noun entry in Wiktionary (F07: protects `Alter`).
    """
    if not part or not part[0].isupper():
        return part
    candidates: list[str] = []
    if part.endswith("er") and len(part) > 4:
        candidates.append(part[:-2].lower())
    if part.endswith("e") and len(part) > 3:
        candidates.append(part[:-1].lower())
    if part.endswith("es") and len(part) > 4:
        candidates.append(part[:-2].lower())

    # Check if part itself is PURELY an adjectival noun in Wiktionary (F07)
    part_entries = [
        e
        for e in wiki.lookup_exact(part, include_inflections=False)
        if not e.is_archaic and e.pos == "noun"
    ]
    if not part_entries or not all(e.morph.get("adjectival") for e in part_entries):
        return part

    for cand in candidates:
        lex_hits = lex_by_exact.get(cand)
        if lex_hits and any(x.pos == "adj" for x in lex_hits):
            return cand
        w_hits = wiki.lookup_exact(cand, include_inflections=False)
        if any(e.pos == "adj" and not e.is_archaic for e in w_hits):
            return cand
    return part


def _resolve_part_in_lexicon(
    part: str,
    lex_by_exact: dict[str, list[LexiconEntry]],
    wiki: WiktionaryIndex,
    *,
    parent_lemma: str = "",
    parent_glosses: list[str] | None = None,
    pos_hint: str = "",
    gloss_hint: str = "",
    id_hint: str = "",
) -> tuple[LexiconEntry | None, str]:
    """Resolve a template part to a lexicon entry preserving case and lookup priority (F07, F08)."""
    # Special homograph guard: Alltag -> All<t:all> ("all, every") must resolve to `all`, NOT `All` ("universe")
    if (
        part == "All"
        and gloss_hint
        and "all" in gloss_hint.lower()
        and "universe" not in gloss_hint.lower()
    ):
        low_hits = lex_by_exact.get("all")
        if low_hits:
            return (
                _pick_best_lex_hit(
                    low_hits,
                    parent_lemma=parent_lemma,
                    parent_glosses=parent_glosses,
                    pos_hint=pos_hint,
                    gloss_hint=gloss_hint,
                    id_hint=id_hint,
                ),
                "all",
            )

    # F09: Never resolve indefinite article `ein` ("a, an") as a compound/derivation root!
    if part == "ein":
        return None, part

    # 1. F07: Exact-case match in lexicon FIRST (before adjectival-noun normalization or form_of!)
    exact_hits = [e for e in lex_by_exact.get(part, []) if e.pos != "article"]
    pref_key = _PREFERRED_ROOT_CANONICAL.get((part, parent_lemma))
    if pref_key:
        for h in exact_hits:
            if h.canonical_key == pref_key:
                return h, part
        return None, part
    if exact_hits:
        return (
            _pick_best_lex_hit(
                exact_hits,
                parent_lemma=parent_lemma,
                parent_glosses=parent_glosses,
                pos_hint=pos_hint,
                gloss_hint=gloss_hint,
                id_hint=id_hint,
            ),
            part,
        )

    # 2. Pure adjectival noun normalization (Kranker -> krank; never collapses Alter because Alter|n exists!)
    norm_part = _normalize_adjectival_noun_part(part, lex_by_exact, wiki)
    if norm_part != part:
        norm_hits = lex_by_exact.get(norm_part)
        if norm_hits:
            return (
                _pick_best_lex_hit(
                    norm_hits,
                    parent_lemma=parent_lemma,
                    parent_glosses=parent_glosses,
                    pos_hint=pos_hint,
                    gloss_hint=gloss_hint,
                    id_hint=id_hint,
                ),
                norm_part,
            )

    # 3. F07: Case-sensitive form_of resolution ONLY if `norm_part` is NOT already a modern standalone
    # lemma/proper name (blocks Betrüger->betragen, Dichter->dicht, vereinen->ein, polnisch->Pole),
    # OR if the form_of link is a legitimate participial/agent-noun/variant rewrite (Guardrail 6).
    modern_hits = [
        e
        for e in wiki.lookup_exact(norm_part, include_inflections=False)
        if not e.is_archaic and e.pos not in {"prefix", "suffix", "affix"}
    ]
    all_meta_gloss = bool(modern_hits) and all(
        any(g.lower().startswith(_LEGIT_META_GLOSS_PREFIXES) for g in e.glosses)
        for e in modern_hits
        if e.glosses
    )
    fof_mappings = wiki.resolve_form_of_exact(norm_part, skip_archaic=True)
    for m in fof_mappings:
        cand = m.lemma
        if modern_hits:
            # Allow form_of rewrite when norm_part is a participle/agent/variant (e.g. gefangen->fangen, Geber->geben),
            # never when norm_part is a standalone verb/proper-name hijacked by subjunctive/inflection/plural!
            is_legit_morph = bool(set(m.tags) & _LEGIT_FORM_OF_TAGS) or all_meta_gloss
            is_verb_or_name = any(e.pos in {"verb", "name"} for e in modern_hits)
            if not is_legit_morph or (is_verb_or_name and not all_meta_gloss):
                continue
        c_hits = lex_by_exact.get(cand)
        if c_hits and wiki.is_modern_standalone_word(cand):
            return (
                _pick_best_lex_hit(
                    c_hits,
                    parent_lemma=parent_lemma,
                    parent_glosses=parent_glosses,
                    pos_hint=pos_hint,
                    gloss_hint=gloss_hint,
                    id_hint=id_hint,
                ),
                cand,
            )

    # 4. If lowercase prefix token wasn't found exact-case (e.g. "haus-" -> "haus"), check capitalized noun
    # ONLY when the lowercase token is not itself a standalone Wiktionary verb/adj/adv
    if norm_part.islower():
        low_entries = wiki.lookup_exact(norm_part, include_inflections=False)
        has_low_lemma = any(e.pos in {"verb", "adj", "adv"} for e in low_entries)
        if not has_low_lemma:
            cap = norm_part.capitalize()
            cap_hits = lex_by_exact.get(cap)
            if cap_hits:
                return (
                    _pick_best_lex_hit(
                        cap_hits,
                        parent_lemma=parent_lemma,
                        parent_glosses=parent_glosses,
                        pos_hint=pos_hint,
                        gloss_hint=gloss_hint,
                        id_hint=id_hint,
                    ),
                    cap,
                )

    return None, norm_part


def _is_clean_added_root_entry(entry: WiktionaryEntry) -> bool:
    """Return True if a WiktionaryEntry passes F05 Bundesdeutsch, register, and standalone checks."""
    if entry.is_archaic or entry.is_inflection_only:
        return False
    if not entry.has_clean_bundesdeutsch_sense:
        return False
    if set(entry.all_sense_tags) & _BAD_ADDED_ROOT_TAGS:
        return False
    return "no-predicative-form" not in set(entry.sense_tags)


def _pick_best_wiki_entry(
    entries: list[WiktionaryEntry],
    *,
    parent_lemma: str = "",
    parent_glosses: list[str] | None = None,
    pos_hint: str = "",
    gloss_hint: str = "",
    id_hint: str = "",
) -> WiktionaryEntry:
    if len(entries) == 1:
        return entries[0]
    part_lemma = entries[0].word
    pref_key = _PREFERRED_ROOT_CANONICAL.get((part_lemma, parent_lemma))
    if pref_key:
        for e in entries:
            if make_canonical_key(e.word, e.pos, e.disambiguator) == pref_key:
                return e
    hint_toks = _gloss_tokens([gloss_hint, id_hint])
    parent_toks = _gloss_tokens(parent_glosses or [])

    def _score(e: WiktionaryEntry) -> tuple[int, int, int, int, str]:
        pos_match = 1 if (pos_hint and e.pos == pos_hint) else 0
        g_overlap = _gloss_overlap_score(e.glosses, hint_toks)
        p_overlap = _gloss_overlap_score(e.glosses, parent_toks)
        strong_bonus = (
            1 if (e.pos == "verb" and e.morph.get("verb_class") == "strong") else 0
        )
        return (pos_match, g_overlap, p_overlap, strong_bonus, e.disambiguator)

    return max(entries, key=_score)


def _resolve_missing_wiki_entry(
    part: str,
    wiki: WiktionaryIndex,
    *,
    parent_lemma: str = "",
    parent_glosses: list[str] | None = None,
    pos_hint: str = "",
    gloss_hint: str = "",
    id_hint: str = "",
) -> WiktionaryEntry | None:
    """Resolve a modern standalone WiktionaryEntry for a part not in the 5,000-word lexicon.

    Preserves exact case (never capitalizing lowercase prefixes/stems into unrelated nouns)
    and enforces F05 Bundesdeutsch / register / bound-only filtering + F08 homograph scoring
    (including same-slot homographs like `dichten` "to compose" vs "to caulk").
    """

    def _pick_from_raw(
        word_key: str, raw_entries: list[WiktionaryEntry]
    ) -> WiktionaryEntry | None:
        # Check same-slot homographs BEFORE _select_entries_for_surface collapses them when gloss/pos hints exist!
        clean_raw = [
            e
            for e in raw_entries
            if _is_valid_learner_entry(e) and _is_clean_added_root_entry(e)
        ]
        if len(clean_raw) > 1 and (gloss_hint or id_hint or parent_glosses or pos_hint):
            hint_toks = _gloss_tokens([gloss_hint, id_hint])
            parent_toks = _gloss_tokens(parent_glosses or [])
            if any(
                _gloss_overlap_score(e.glosses, hint_toks) > 0
                or _gloss_overlap_score(e.glosses, parent_toks) > 0
                or (pos_hint and e.pos == pos_hint)
                for e in clean_raw
            ):
                return _pick_best_wiki_entry(
                    clean_raw,
                    parent_lemma=parent_lemma,
                    parent_glosses=parent_glosses,
                    pos_hint=pos_hint,
                    gloss_hint=gloss_hint,
                    id_hint=id_hint,
                )
        sel = [
            e
            for e in _select_entries_for_surface(word_key, raw_entries)
            if _is_clean_added_root_entry(e)
        ]
        if sel:
            return _pick_best_wiki_entry(
                sel,
                parent_lemma=parent_lemma,
                parent_glosses=parent_glosses,
                pos_hint=pos_hint,
                gloss_hint=gloss_hint,
                id_hint=id_hint,
            )
        return None

    raw = wiki.lookup_exact(part, include_inflections=False)
    hit = _pick_from_raw(part, raw)
    if hit is not None:
        return hit
    # Try case-sensitive form_of -> base lemma ONLY if `part` is not already a standalone modern word/name
    modern_raw = [
        e
        for e in raw
        if not e.is_archaic and e.pos not in {"prefix", "suffix", "affix"}
    ]
    if not modern_raw:
        for base in wiki.resolve_form_of(part, case_sensitive=True):
            raw_b = wiki.lookup_exact(base, include_inflections=False)
            hit_b = _pick_from_raw(base, raw_b)
            if hit_b is not None:
                return hit_b
    return None


def _lookup_excluded_gloss(
    resolved: str,
    raw_part: str,
    wiki: WiktionaryIndex,
    lex_by_exact: Mapping[str, list[LexiconEntry]],
    *,
    template_gloss: str = "",
) -> str:
    """Resolve a non-blank gloss for an Excluded Root (F15: 0 blank glosses)."""
    if template_gloss and template_gloss.strip():
        return template_gloss.strip()
    for cand in dict.fromkeys([resolved, raw_part]):
        if not cand:
            continue
        lex_hits = lex_by_exact.get(cand)
        if lex_hits and lex_hits[0].glosses:
            g = _preferred_root_gloss(cand, lex_hits[0].glosses)
            if g:
                return g
        for inc_infl in (False, True):
            for e in wiki.lookup_exact(cand, include_inflections=inc_infl):
                if e.glosses:
                    g = _preferred_root_gloss(cand, e.glosses)
                    if g:
                        return g
        for e in wiki.lookup(cand, include_inflections=True):
            if e.glosses:
                g = _preferred_root_gloss(e.word, e.glosses)
                if g:
                    return g
    return f"historical root ({resolved or raw_part})"


def _preferred_root_gloss(lemma: str, glosses: list[str]) -> str:
    """Return a clean primary gloss for a root, applying curated sense overrides when needed."""
    override = _ROOT_GLOSS_OVERRIDES.get(lemma)
    if override:
        return override
    for g in glosses:
        if g and g.strip():
            return g.strip()
    return ""


def _template_tier(tname: str) -> int:
    """Preference tier for Wiktionary template source: explicit > ety/etymon > surf."""
    if tname in {"surf", "surface analysis"}:
        return 0
    if tname in {"ety", "etymon"}:
        return 1
    return 2


def _has_overt_final_suffix(
    word_lemma: str, affixes: list[str], parts: list[PartCheck]
) -> bool:
    """Return True if a candidate template covers an overt derivational suffix at the end of `word_lemma`."""
    wlow = word_lemma.lower()
    for suf in _OVERT_DERIV_SUFFIXES:
        if len(wlow) <= len(suf) + 2 or not wlow.endswith(suf):
            continue
        if any(a.lstrip("-").lower() == suf for a in affixes):
            return True
        return bool(any(p.part.lower().endswith(suf) for p in parts))
    return True


def _evaluate_candidate_parts(
    entry: LexiconEntry,
    lex_parts: list[_ExtractedPart],
    lex_by_exact: dict[str, list[LexiconEntry]],
    wiki: WiktionaryIndex,
    *,
    lemma_ranks: Mapping[str, int] | None,
    max_root_rank: int,
) -> list[PartCheck]:
    """Resolve and classify all lexical parts of a single candidate template."""
    part_checks: list[PartCheck] = []
    seen_pkeys: set[str] = set()
    for ep in lex_parts:
        raw_part = ep.text
        match, resolved = _resolve_part_in_lexicon(
            raw_part,
            lex_by_exact,
            wiki,
            parent_lemma=entry.lemma,
            parent_glosses=entry.glosses,
            pos_hint=ep.pos_hint,
            gloss_hint=ep.gloss_hint,
            id_hint=ep.id_hint,
        )
        part_z = zipf_frequency(resolved.lower(), "de")

        # F09: Numeral/identity `ein` ("one") in einsam/einstimmig/vereinbaren/ähnlich -> Story-only, never ein|article|
        if raw_part == "ein" or resolved == "ein":
            part_checks.append(
                PartCheck(
                    part="ein",
                    status="skipped_opaque",
                    part_gloss=ep.gloss_hint or "one",
                    part_zipf=round(part_z, 3),
                )
            )
            continue

        # F06: Unconditional fossil check (compounds AND derivations) + audited pair-level semantic opacity
        is_opaque_fossil = (
            raw_part in _OPAQUE_FOSSIL_ROOTS
            or resolved in _OPAQUE_FOSSIL_ROOTS
            or raw_part in _COMPOUND_FOSSIL_ROOTS
            or resolved in _COMPOUND_FOSSIL_ROOTS
            or (resolved, entry.lemma) in _OPAQUE_ROOT_PAIRS
            or (raw_part, entry.lemma) in _OPAQUE_ROOT_PAIRS
        )
        if is_opaque_fossil:
            part_name = (
                raw_part if (raw_part, entry.lemma) in _OPAQUE_ROOT_PAIRS else resolved
            )
            part_checks.append(
                PartCheck(
                    part=part_name,
                    status="skipped_opaque",
                    raw_part=raw_part if part_name != raw_part else "",
                    part_gloss=_lookup_excluded_gloss(
                        part_name,
                        raw_part,
                        wiki,
                        lex_by_exact,
                        template_gloss=ep.gloss_hint,
                    ),
                    part_zipf=round(part_z, 3),
                    lemma_rank=lemma_ranks.get(part_name)
                    if lemma_ranks is not None
                    else None,
                )
            )
            continue

        if match is not None:
            if (
                match.canonical_key == entry.canonical_key
                or match.canonical_key in seen_pkeys
            ):
                continue
            seen_pkeys.add(match.canonical_key)

            status: PartStatus
            if entry.rank and entry.rank > 0 and match.rank < entry.rank:
                status = "ahead"
            elif lemma_ranks is not None:
                lr = lemma_ranks.get(match.lemma)
                status = (
                    "behind"
                    if (lr is not None and lr <= max_root_rank) or match.rank > 0
                    else "skipped_low_freq"
                )
            elif part_z >= MIN_ROOT_ZIPF:
                status = "behind"
            else:
                status = "skipped_low_freq"

            part_checks.append(
                PartCheck(
                    part=match.lemma,
                    status=status,
                    canonical_key=match.canonical_key
                    if status != "skipped_low_freq"
                    else "",
                    raw_part=raw_part if match.lemma != raw_part else "",
                    part_rank=match.rank,
                    part_gloss=_preferred_root_gloss(match.lemma, match.glosses)
                    or _lookup_excluded_gloss(
                        match.lemma,
                        raw_part,
                        wiki,
                        lex_by_exact,
                        template_gloss=ep.gloss_hint,
                    ),
                    part_zipf=round(part_z, 3),
                    lemma_rank=lemma_ranks.get(match.lemma)
                    if lemma_ranks is not None
                    else None,
                )
            )
        else:
            if (resolved, entry.lemma) in _LEXICON_ONLY_PREFERRED_ROOTS:
                part_checks.append(
                    PartCheck(
                        part=resolved,
                        status="skipped_opaque",
                        raw_part=raw_part if resolved != raw_part else "",
                        part_gloss=_LEXICON_ONLY_PREFERRED_ROOTS[
                            (resolved, entry.lemma)
                        ],
                        part_zipf=round(part_z, 3),
                        lemma_rank=lemma_ranks.get(resolved)
                        if lemma_ranks is not None
                        else None,
                    )
                )
                continue
            w_entry = _resolve_missing_wiki_entry(
                resolved,
                wiki,
                parent_lemma=entry.lemma,
                parent_glosses=entry.glosses,
                pos_hint=ep.pos_hint,
                gloss_hint=ep.gloss_hint,
                id_hint=ep.id_hint,
            )
            if w_entry is not None:
                w_zipf = zipf_frequency(w_entry.word.lower(), "de")
                w_gloss = _preferred_root_gloss(
                    w_entry.word, w_entry.glosses
                ) or _lookup_excluded_gloss(
                    w_entry.word,
                    raw_part,
                    wiki,
                    lex_by_exact,
                    template_gloss=ep.gloss_hint,
                )
                w_lemma_rank = (
                    lemma_ranks.get(w_entry.word) if lemma_ranks is not None else None
                )
                if lemma_ranks is not None:
                    passes_freq = (
                        w_lemma_rank is not None and w_lemma_rank <= max_root_rank
                    )
                else:
                    passes_freq = w_zipf >= MIN_ROOT_ZIPF
                if not passes_freq:
                    part_checks.append(
                        PartCheck(
                            part=w_entry.word,
                            status="skipped_low_freq",
                            raw_part=raw_part if w_entry.word != raw_part else "",
                            part_gloss=w_gloss,
                            part_zipf=round(w_zipf, 3),
                            lemma_rank=w_lemma_rank,
                        )
                    )
                    continue
                ckey = make_canonical_key(
                    w_entry.word, w_entry.pos, w_entry.disambiguator
                )
                if ckey == entry.canonical_key or ckey in seen_pkeys:
                    continue
                seen_pkeys.add(ckey)
                part_checks.append(
                    PartCheck(
                        part=w_entry.word,
                        status="missing",
                        canonical_key=ckey,
                        raw_part=raw_part if w_entry.word != raw_part else "",
                        part_gloss=w_gloss,
                        part_zipf=round(w_zipf, 3),
                        lemma_rank=w_lemma_rank,
                    )
                )
            else:
                # Rejected by F05 (archaic/derogatory/regional/bound/literary) or absent from Wiktionary
                excl_gloss = _lookup_excluded_gloss(
                    resolved,
                    raw_part,
                    wiki,
                    lex_by_exact,
                    template_gloss=ep.gloss_hint,
                )
                r_rank = lemma_ranks.get(resolved) if lemma_ranks is not None else None
                raw_wiki = wiki.lookup_exact(resolved, include_inflections=False)
                if raw_wiki and not any(
                    _is_clean_added_root_entry(e) for e in raw_wiki
                ):
                    excl_status: PartStatus = "archaic_or_bound"
                elif (
                    lemma_ranks is not None
                    and (r_rank is None or r_rank > max_root_rank)
                ) or (lemma_ranks is None and part_z < MIN_ROOT_ZIPF):
                    excl_status = "skipped_low_freq"
                else:
                    excl_status = "archaic_or_bound"
                part_checks.append(
                    PartCheck(
                        part=resolved,
                        status=excl_status,
                        raw_part=raw_part if resolved != raw_part else "",
                        part_gloss=excl_gloss,
                        part_zipf=round(part_z, 3),
                        lemma_rank=r_rank,
                    )
                )
    return part_checks


def _score_candidate_template(
    entry: LexiconEntry,
    tname: str,
    part_checks: list[PartCheck],
    affixes: list[str],
    *,
    any_preserves_suffix: bool,
) -> tuple[Any, ...]:
    """Score a candidate template for multi-template selection (F14)."""
    n_total = max(1, len(part_checks))
    n_core = sum(1 for p in part_checks if p.status in {"ahead", "behind"})
    n_active = sum(1 for p in part_checks if p.status in {"ahead", "behind", "missing"})
    n_bad = sum(
        1 for p in part_checks if p.status in {"archaic_or_bound", "skipped_opaque"}
    )
    n_low = sum(1 for p in part_checks if p.status == "skipped_low_freq")

    preserves_suffix = (
        1
        if (
            not any_preserves_suffix
            or _has_overt_final_suffix(entry.lemma, affixes, part_checks)
        )
        else 0
    )

    # Immediate direct-base derivation bonus: single clean Core Entry base + suffix
    # (e.g., Entwickler -> entwickeln + -er, langweilig -> Langeweile + -ig, Ausbildung -> ausbilden + -ung,
    #  Anführer -> anführen + -er, kennzeichnen -> Kennzeichen + -en)
    has_suffix = any(a.startswith("-") for a in affixes)
    is_direct_core_deriv = (
        1
        if (
            len(part_checks) == 1
            and n_core == 1
            and has_suffix
            and not any(a.endswith("-") for a in affixes)
            and len(part_checks[0].part) >= 5
        )
        else 0
    )

    clean_ratio = n_active / n_total
    core_ratio = n_core / n_total
    # Prefer clean active parts (and no opaque/archaic leaks), direct core derivation, then multi-part compound
    return (
        preserves_suffix,
        1 if n_bad == 0 else 0,
        is_direct_core_deriv,
        round(clean_ratio, 4),
        round(core_ratio, 4),
        -n_bad,
        -n_low,
        1 if len(part_checks) >= 2 else 0,
        _template_tier(tname),
    )


def analyze_entry(
    entry: LexiconEntry,
    lex_by_exact: dict[str, list[LexiconEntry]],
    wiki: WiktionaryIndex,
    *,
    lemma_ranks: Mapping[str, int] | None = None,
    max_root_rank: int = MAX_PROMOTABLE_LEMMA_RANK,
) -> WordAnalysis:
    """Analyze a single LexiconEntry (Core Entry or Added Root) for compound/derivation parts."""
    # F20: Block function-word POS and mistagged function lemmas (e.g. zusammen|adj|)
    if entry.pos in OPAQUE_FUNCTION_POS or entry.lemma in _OPAQUE_FUNCTION_LEMMAS:
        blocked_pos = "adv" if entry.lemma in _OPAQUE_FUNCTION_LEMMAS else entry.pos
        return WordAnalysis(
            canonical_key=entry.canonical_key,
            lemma=entry.lemma,
            pos=entry.pos,
            disambiguator=entry.disambiguator,
            rank=entry.rank if entry.rank and entry.rank > 0 else None,
            kind="simple",
            etymology_text=entry.etymology_text,
            prereq_blocked_reason=f"function_pos:{blocked_pos}",
        )

    candidates: list[tuple[str, list[PartCheck], list[str], list[str]]] = []
    for tmpl in entry.etymology_templates:
        tname = tmpl.get("name", "")
        if tname not in _PREREQ_TEMPLATES:
            continue
        extracted = _extract_from_template_rich(entry.lemma, tmpl, lex_by_exact, wiki)
        if extracted is None:
            continue
        lex_parts, aff, lnk = extracted
        pchecks = _evaluate_candidate_parts(
            entry,
            lex_parts,
            lex_by_exact,
            wiki,
            lemma_ranks=lemma_ranks,
            max_root_rank=max_root_rank,
        )
        if not pchecks:
            continue
        candidates.append((tname, pchecks, aff, lnk))

    part_checks: list[PartCheck] = []
    affixes: list[str] = []
    linking: list[str] = []
    chosen_tname = ""
    kind: WordKind = "simple"

    if candidates:
        any_preserves_suffix = any(
            _has_overt_final_suffix(entry.lemma, aff, pchecks)
            for _, pchecks, aff, _ in candidates
        )
        best = max(
            candidates,
            key=lambda c: _score_candidate_template(
                entry,
                c[0],
                c[1],
                c[2],
                any_preserves_suffix=any_preserves_suffix,
            ),
        )
        chosen_tname, part_checks, affixes, linking = best
        kind = "compound" if len(part_checks) >= 2 else "derivation"

    return WordAnalysis(
        canonical_key=entry.canonical_key,
        lemma=entry.lemma,
        pos=entry.pos,
        disambiguator=entry.disambiguator,
        rank=entry.rank if entry.rank and entry.rank > 0 else None,
        kind=kind,
        template_name=chosen_tname,
        lexical_parts=part_checks,
        bound_affixes=affixes,
        linking=linking,
        etymology_text=entry.etymology_text,
    )


def analyze_lexicon(
    lexicon: list[LexiconEntry],
    wiki: WiktionaryIndex,
    *,
    lemma_ranks: Mapping[str, int] | None = None,
    max_root_rank: int = MAX_PROMOTABLE_LEMMA_RANK,
) -> list[WordAnalysis]:
    """Analyze every LexiconEntry for compound/derivation prerequisites using composite canonical keys."""
    lex_by_exact: dict[str, list[LexiconEntry]] = {}
    for entry in lexicon:
        lex_by_exact.setdefault(entry.lemma, []).append(entry)

    return [
        analyze_entry(
            entry,
            lex_by_exact,
            wiki,
            lemma_ranks=lemma_ranks,
            max_root_rank=max_root_rank,
        )
        for entry in lexicon
    ]
