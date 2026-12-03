"""Download, index, and query Kaikki.org's English-Wiktionary German JSONL extract (v2 morphology index)."""

from __future__ import annotations

import gzip
import html
import json
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Self

KAIKKI_GERMAN_URL = (
    "https://kaikki.org/dictionary/German/kaikki.org-dictionary-German.jsonl.gz"
)

_NON_LEMMA_POS = frozenset(
    {
        "prefix",
        "suffix",
        "affix",
        "interfix",
        "infix",
        "circumfix",
        "character",
        "punct",
        "symbol",
    }
)
_ARCHAIC_TAGS = frozenset({"archaic", "obsolete", "historical", "dated"})
_DIALECT_OR_BAD_FORM_TAGS = frozenset(
    {
        "archaic",
        "obsolete",
        "dated",
        "historical",
        "nonstandard",
        "colloquial",
        "uncommon",
        "rare",
        "regional",
        "dialectal",
        "proscribed",
        "misspelling",
        "poetic",
        "humorous",
        "eye-dialect",
        "slang",
        "vulgar",
        "Austria",
        "Switzerland",
        "Swiss",
        "Austrian",
        "Southern-Germany",
        "Northern-Germany",
        "Bavaria",
        "Berlin",
        "Central-Germany",
        "East-Central-Germany",
        "Low-German",
    }
)
_BAD_IPA_TAGS = frozenset(
    {
        "Austria",
        "Switzerland",
        "Swiss",
        "Austrian",
        "dated",
        "archaic",
        "obsolete",
        "regional",
        "dialectal",
        "Southern-Germany",
        "Upper-German",
        "Western",
        "Southern",
        "Central",
        "Alemannic",
        "Ruhrgebiet",
        "Berlin",
        "Bavaria",
        "colloquial",
        "casual",
        "fast",
        "humorous",
        "nonstandard",
        "rare",
        "unstressed",
        "inflected",
        "plural",
    }
)
_IPA_GERMANY_EXEMPT_TAGS = frozenset({"Austria", "Austrian", "Switzerland", "Swiss"})
_SAFE_STANDARD_IPA_NOTES = (
    "prescriptive standard",
    "most of germany",
    "official standard",
)
_BAD_IPA_NOTE_CUES = (
    "swabian",
    "sachsen",
    "rheinland",
    "obsolete",
    "lofty",
    "colloquial",
    "austrian",
    "bavaria",
    "dialect",
    "regional",
    "nonstandard",
    "alemannic",
    "swiss",
    "switzerland",
    "unstressed",
)
_SINGLE_IPA_TOKEN_RE = re.compile(r"(/[^/]+/|\[[^\]]+\])")
_COMPATIBLE_IPA_POS_PAIRS = frozenset(
    {
        frozenset({"det", "pron"}),
        frozenset({"noun", "name"}),
        frozenset({"adj", "adv"}),
        frozenset({"prep", "adv"}),
        frozenset({"conj", "adv"}),
        frozenset({"det", "article"}),
        frozenset({"pron", "article"}),
    }
)
_INFLECTION_HEAD_2 = frozenset(
    {
        "verb form",
        "noun form",
        "adjective form",
        "pronoun form",
        "article form",
        "determiner form",
        "numeral form",
        "participle",
        "past participle",
        "present participle",
        "comparative adjective",
        "superlative adjective",
        "comparative adverb",
        "superlative adverb",
        "inflected form",
        "preposition form",
        "contraction form",
        "adverb form",
        "proper noun form",
        "gerund",
        "mutated noun",
    }
)
_LEMMA_HEAD_TEMPLATES = frozenset(
    {
        "de-noun",
        "de-verb",
        "de-adj",
        "de-adjective",
        "de-adv",
        "de-proper noun",
        "de-prop",
    }
)
_CORE_STANDALONE_INFLECTED_LEMMAS = frozenset({("alle", "det"), ("alle", "pron")})
_META_GLOSS_RE = re.compile(
    r"^(?:agent noun of|gerund of|verbal noun of|inflection of|plural of|"
    r"feminine of|male equivalent of|female equivalent of|diminutive of|"
    r"alternative form of|alternative spelling of|comparative degree of|"
    r"superlative degree of|past participle of|present participle of|"
    r"first-person|second-person|third-person|obsolete form of|archaic form of|"
    r"dated form of|misspelling of|clipping of|abbreviation of|initialism of|"
    r"ellipsis of)\b",
    re.IGNORECASE,
)
_HEADWORD_QUALIFIER_RE = re.compile(
    r"\([^)]*(?:rare|dated|obsolete|archaic|uncommon|dialect|switzerland|swiss|"
    r"austria|austrian|southern|proscribed|nonstandard|regional|colloquial)",
    re.IGNORECASE,
)
_HEADWORD_LEAKABLE_TAG_CUES: dict[str, tuple[str, ...]] = {
    "archaic": ("archaic",),
    "obsolete": ("obsolete",),
    "dated": ("dated",),
    "historical": ("historical",),
    "dialectal": ("dialect",),
    "regional": ("regional",),
    "nonstandard": ("nonstandard",),
    "proscribed": ("proscribed",),
    "rare": ("rare",),
    "uncommon": ("uncommon",),
    "colloquial": ("colloquial",),
    "Austria": ("austria",),
    "Austrian": ("austria",),
    "Switzerland": ("switzer", "swiss"),
    "Swiss": ("switzer", "swiss"),
    "Southern-Germany": ("southern",),
    "southern-Germany": ("southern",),
}
_HEADWORD_LEAKABLE_TAGS = frozenset(_HEADWORD_LEAKABLE_TAG_CUES.keys())
_RAW_TAG_CUES: tuple[tuple[str, str], ...] = (
    ("archaic", "archaic"),
    ("obsolete", "obsolete"),
    ("dated", "dated"),
    ("historical", "historical"),
    ("austria", "Austria"),
    ("switzer", "Switzerland"),
    ("swiss", "Switzerland"),
    ("dialect", "dialectal"),
    ("regional", "regional"),
    ("vulgar", "vulgar"),
    ("slang", "slang"),
    ("derogatory", "derogatory"),
    ("nonstandard", "nonstandard"),
    ("proscribed", "proscribed"),
    ("uncommon", "uncommon"),
    ("rare", "rare"),
)
_SUBREGIONAL_GERMANY_EXCLUDE_TAGS = frozenset(
    {
        "Southwestern",
        "Northwestern",
        "Bavaria",
        "Swabia",
        "Eastern",
        "Low-German",
        "Berlin",
    }
)
_REGIONAL_EXEMPT_WITH_GERMANY_TAGS = frozenset(
    {
        "Austria",
        "Austrian",
        "Switzerland",
        "Swiss",
        "Liechtenstein",
        "Southern-Germany",
        "southern-Germany",
        "regional",
    }
)
_DISQUALIFYING_SENSE_TAGS = frozenset(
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
        "southern-Germany",
        "Bavaria",
        "Swabia",
        "Southwestern",
        "Northwestern",
        "Eastern",
        "Low-German",
        "Berlin",
        "nonstandard",
        "proscribed",
        "misspelling",
        "eye-dialect",
        "pronunciation-spelling",
        "vulgar",
        "slang",
        "derogatory",
        "rare",
        "uncommon",
    }
)
_DEROGATORY_NEWS_EXEMPT = frozenset({"Regime"})
_DEPRIORITIZED_GLOSS_TAGS = frozenset(
    {
        "slang",
        "vulgar",
        "uncommon",
        "rare",
        "derogatory",
        "nonstandard",
        "proscribed",
        "dialectal",
        "regional",
        "Austria",
        "Austrian",
        "Switzerland",
        "Swiss",
        "Liechtenstein",
        "Southern-Germany",
        "southern-Germany",
        "Bavaria",
        "Swabia",
    }
)
_NOUN_GENDER_EXP_RE = re.compile(r"^(?:\s*\([^)]*\))*\s+(m|f|n|pl)\b")
_NOUN_PLURAL_EXP_RE = re.compile(r"^(?:\s*\([^)]*\))*\s+(?:[mfn]\s+)?pl\b")
_DECL_TABLE_TAGS = frozenset(
    {
        "nominative",
        "genitive",
        "dative",
        "accusative",
        "definite",
        "indefinite",
        "table-tags",
        "inflection-template",
    }
)
# Audited Bundesdeutsch gender preference when Wiktionary lists a marginal gender first
_BUNDESDEUTSCH_PREFERRED_GENDER: dict[str, str] = {
    "Logo": "n",
}

CORE_CONTRACTIONS = frozenset({"im", "am", "zum", "zur", "beim", "ins", "ans", "vom"})


@dataclass(frozen=True)
class WiktionaryEntry:
    word: str
    pos: str
    etymology_text: str
    etymology_templates: list[dict[str, Any]]
    glosses: list[str]
    ipa: str
    is_archaic: bool = False
    is_inflection_only: bool = False
    morph: dict[str, Any] = field(default_factory=dict)
    sense_tags: list[str] = field(default_factory=list)
    all_sense_tags: list[str] = field(default_factory=list)
    head_expansion: str = ""
    has_clean_bundesdeutsch_sense: bool = True

    @property
    def gender(self) -> str:
        return str(self.morph.get("gender", ""))

    @property
    def separable(self) -> bool:
        return bool(self.morph.get("separable", False))

    @property
    def disambiguator(self) -> str:
        if self.pos == "noun":
            return self.gender or ""
        if self.pos == "verb":
            return "sep" if self.separable else "insep"
        return ""


@dataclass(frozen=True)
class FormOfMapping:
    form_exact: str
    lemma: str
    pos: str
    tags: list[str]
    is_archaic_or_dialectal: bool = False


def _detect_inflection_only(
    obj: dict[str, Any],
    senses: list[dict[str, Any]],
) -> bool:
    """Return True if this Kaikki entry is strictly an inflected form (war/bin/ging),
    while preserving real de-noun entries tagged form-of (Essen, Schwimmen, Beamte, Deutsche)
    and core preposition+article contractions (im, am, zum, zur, beim, ins, ans, vom).
    """
    word = obj.get("word") or ""
    pos = obj.get("pos") or ""
    hts = obj.get("head_templates") or []

    if (word, pos) in _CORE_STANDALONE_INFLECTED_LEMMAS:
        return False

    if pos == "contraction" or word in CORE_CONTRACTIONS:
        for ht in hts:
            if (
                ht.get("name") == "head"
                and (ht.get("args") or {}).get("2") == "contraction"
            ):
                return False
        if pos == "contraction":
            return False

    has_lemma_template = False
    for ht in hts:
        name = ht.get("name", "")
        args = ht.get("args") or {}
        if name in _LEMMA_HEAD_TEMPLATES:
            has_lemma_template = True
        if name == "head":
            h2 = (args.get("2") or "").strip().lower()
            if (
                h2 in {"comparative adverb", "superlative adverb"}
                and senses
                and any("form-of" not in (s.get("tags") or []) for s in senses)
            ):
                continue
            if h2 in _INFLECTION_HEAD_2:
                return True
            if h2 and " form" in h2:
                return True

    if has_lemma_template:
        return False

    return bool(senses and all("form-of" in (s.get("tags") or []) for s in senses))


def _is_bad_form(fm: dict[str, Any]) -> bool:
    tags = set(fm.get("tags") or [])
    raw_tags = set(fm.get("raw_tags") or [])
    all_t = tags | raw_tags
    if all_t & _DIALECT_OR_BAD_FORM_TAGS:
        return True
    for rt in raw_tags:
        low = rt.lower()
        if any(
            bad in low
            for bad in (
                "archaic",
                "obsolete",
                "dated",
                "rare",
                "uncommon",
                "colloquial",
                "nonstandard",
                "regional",
                "austria",
                "switzerland",
                "dialect",
                "slang",
                "poetic",
                "auxiliary",
            )
        ):
            return True
    return False


def _extract_first_ipa_token(raw_ipa: str) -> str:
    """Return the first balanced /.../ or [...] IPA token, rejecting stem/ending fragments (F15)."""
    text = raw_ipa.strip()
    if not text:
        return ""
    m = _SINGLE_IPA_TOKEN_RE.search(text)
    if m:
        token = m.group(1).strip()
    elif any(ch in text for ch in "/[]"):
        # Reject malformed/unbalanced delimiters like "/ˈmɔaɪ̯" or "mɔˈaɪ̯/"
        return ""
    else:
        token = text
    if token.startswith(("[-", "/-")) or token.endswith(("-]", "-/")):
        return ""
    return token


def _extract_ipa(sounds: list[dict[str, Any]]) -> str:
    """Prefer Standard-German/Germany phonemic IPA, excluding Austria/Switzerland/dialect/dated
    variants while respecting safe standard notes and preserving exact /.../ vs [...] delimiters."""
    candidates: list[tuple[int, str]] = []
    for snd in sounds:
        ipa = _extract_first_ipa_token(snd.get("ipa") or "")
        if not ipa:
            continue
        tags = set(snd.get("tags") or [])
        raw_tags = set(snd.get("raw_tags") or [])
        all_t = tags | raw_tags
        note = (snd.get("note") or "").strip()
        note_low = note.lower()

        bad_tags = _BAD_IPA_TAGS
        if "Germany" in all_t:
            bad_tags = bad_tags - _IPA_GERMANY_EXEMPT_TAGS
        if all_t & bad_tags:
            continue
        if any(
            bad in rt.lower()
            for rt in raw_tags
            for bad in (
                "austria",
                "switzer",
                "swiss",
                "dated",
                "archaic",
                "regional",
                "colloquial",
                "dialect",
            )
            if not ("Germany" in all_t and bad in {"austria", "switzer", "swiss"})
        ):
            continue
        if (
            note_low
            and not any(ok in note_low for ok in _SAFE_STANDARD_IPA_NOTES)
            and any(bad in note_low for bad in _BAD_IPA_NOTE_CUES)
        ):
            continue

        is_phonemic = ipa.startswith("/") and ipa.endswith("/")
        has_std_german = "Standard-German" in all_t
        has_standard = has_std_german or bool(
            all_t & {"Standard", "Germany", "standard"}
        )
        is_untagged = not all_t and not note_low
        if has_std_german and is_phonemic:
            score = 0
        elif has_standard and is_phonemic:
            score = 1
        elif is_untagged and is_phonemic:
            score = 2
        elif is_phonemic:
            score = 3
        elif has_std_german:
            score = 4
        elif has_standard:
            score = 5
        elif is_untagged:
            score = 6
        else:
            score = 7
        candidates.append((score, ipa))

    if candidates:
        candidates.sort(key=lambda x: x[0])
        return candidates[0][1]

    # Fallback: any valid full IPA token if everything was regionally/colloquially tagged
    for snd in sounds:
        ipa = _extract_first_ipa_token(snd.get("ipa") or "")
        if ipa:
            return ipa
    return ""


def _normalize_sense_tags(sense: dict[str, Any]) -> set[str]:
    """Combine structured sense tags with normalized qualifier cues from raw_tags (F24c)."""
    stags = set(sense.get("tags") or [])
    for rt in sense.get("raw_tags") or []:
        low = str(rt).lower()
        for cue, canonical in _RAW_TAG_CUES:
            if cue in low:
                stags.add(canonical)
    return stags


def _sanitize_entry_senses(
    hts: list[dict[str, Any]],
    senses: list[dict[str, Any]],
) -> list[tuple[dict[str, Any], set[str]]]:
    """Return per-sense sanitized tag sets after F06 headword-leak removal & F07 Germany exemption."""
    if not senses:
        return []

    raw_tag_sets = [_normalize_sense_tags(s) for s in senses]
    raw_intersect = set(raw_tag_sets[0])
    for ts in raw_tag_sets[1:]:
        raw_intersect &= ts

    exp0 = (hts[0].get("expansion") or "") if hts else ""
    may_have_hw_leak = len(hts) > 1 or bool(_HEADWORD_QUALIFIER_RE.search(exp0))
    leak_candidates = (
        (raw_intersect & _HEADWORD_LEAKABLE_TAGS) if may_have_hw_leak else set()
    )

    result: list[tuple[dict[str, Any], set[str]]] = []
    for s, orig_tags in zip(senses, raw_tag_sets, strict=True):
        stags = set(orig_tags)
        if leak_candidates:
            rgs = s.get("raw_glosses") or s.get("glosses") or []
            rg0 = rgs[0].strip() if rgs else ""
            rg_low = rg0.lower()
            is_spelling_meta = any(
                p in rg_low
                for p in (
                    "spelling of ",
                    "archaic form of ",
                    "obsolete form of ",
                    "misspelling of ",
                )
            )
            if not is_spelling_meta:
                m_paren = re.match(r"^\(([^)]*)\)", rg0)
                paren_low = m_paren.group(1).lower() if m_paren else ""
                for tag in leak_candidates:
                    cues = _HEADWORD_LEAKABLE_TAG_CUES[tag]
                    if not any(c in paren_low for c in cues):
                        stags.discard(tag)

        # F07: Retain entries carrying unrestricted "Germany" alongside Austria/Switzerland
        if "Germany" in stags and not (stags & _SUBREGIONAL_GERMANY_EXCLUDE_TAGS):
            stags -= _REGIONAL_EXEMPT_WITH_GERMANY_TAGS

        result.append((s, stags))
    return result


def _is_clean_bundesdeutsch_sense(word: str, stags: set[str]) -> bool:
    """True iff a sanitized sense carries zero disqualifying Bundesdeutsch tags (F08)."""
    bad = _DISQUALIFYING_SENSE_TAGS
    if word in _DEROGATORY_NEWS_EXEMPT:
        bad = bad - {"derogatory"}
    return not bool(stags & bad)


def _extract_glosses(
    senses: list[dict[str, Any]],
    sanitized_tags: list[set[str]] | None = None,
) -> list[str]:
    """Extract learner-friendly glosses, stripping/deprioritizing slang, vulgar, uncommon,
    and meta/form-of glosses when clean senses exist (F24b)."""
    clean_real: list[str] = []
    clean_meta: list[str] = []
    deprioritized: list[str] = []

    tag_list = (
        sanitized_tags
        if sanitized_tags is not None
        else [_normalize_sense_tags(s) for s in senses]
    )

    for s, tags in zip(senses, tag_list, strict=True):
        if tags & _ARCHAIC_TAGS:
            continue
        raw_glosses = s.get("glosses") or []
        if not raw_glosses:
            continue
        # Kaikki nests sub-glosses as [parent, child]; prefer the most specific leaf gloss
        g = raw_glosses[-1].strip()
        if not g:
            continue
        is_deprio = bool(tags & _DEPRIORITIZED_GLOSS_TAGS)
        if _META_GLOSS_RE.match(g):
            # Extract real gloss after ";" or ":" if present (e.g. "gerund of essen; eating")
            extracted = ""
            if ";" in g:
                after = g.split(";", 1)[1].strip()
                if after and not _META_GLOSS_RE.match(after):
                    extracted = after
            elif ":" in g:
                after = g.split(":", 1)[1].strip()
                if after and not _META_GLOSS_RE.match(after):
                    extracted = after
            if extracted:
                bucket = deprioritized if is_deprio else clean_real
                if extracted not in bucket:
                    bucket.append(extracted)
            else:
                bucket = deprioritized if is_deprio else clean_meta
                if g not in bucket:
                    bucket.append(g)
        else:
            bucket = deprioritized if is_deprio else clean_real
            if g not in bucket:
                bucket.append(g)

    if clean_real:
        return clean_real[:5]
    if clean_meta:
        return clean_meta[:5]
    if deprioritized:
        return deprioritized[:5]

    # If all non-archaic senses were empty, fall back to all senses
    fallback_glosses: list[str] = []
    for s in senses:
        for g in s.get("glosses") or []:
            g = g.strip()
            if g and g not in fallback_glosses:
                fallback_glosses.append(g)
            if len(fallback_glosses) >= 5:
                break
    return fallback_glosses[:5]


def _extract_noun_morph(
    word: str,
    hts: list[dict[str, Any]],
    forms: list[dict[str, Any]],
    senses: list[dict[str, Any]],
    etym_text: str = "",
) -> dict[str, Any]:
    morph: dict[str, Any] = {}
    exp = ""
    has_de_noun = False
    for ht in hts:
        if ht.get("name") == "de-noun":
            exp = ht.get("expansion") or ""
            has_de_noun = True
            break
    if not exp and hts:
        exp = hts[0].get("expansion") or ""

    all_s_tags: set[str] = set()
    for s in senses:
        all_s_tags.update(s.get("tags") or [])
    active_senses = [
        s for s in senses if not (set(s.get("tags") or []) & _ARCHAIC_TAGS)
    ]
    if not active_senses:
        active_senses = list(senses)

    exp_low = exp.lower()
    after_word = exp.removeprefix(word)
    has_sg_head_pl = "plural " in exp_low and "plural only" not in exp_low

    # F03 & F05: True pluralia tantum check BEFORE singular gender match
    exp_is_plural_only = (
        "plural only" in exp_low
        or "(plural)" in exp_low
        or bool(_NOUN_PLURAL_EXP_RE.match(after_word))
    )
    all_senses_strict_pt = bool(active_senses) and all(
        "plural-only" in (s.get("tags") or [])
        and not ({"often", "sometimes"} & set(s.get("tags") or []))
        for s in active_senses
    )
    is_pluralia_tantum = exp_is_plural_only or (
        all_senses_strict_pt and not has_sg_head_pl
    )

    # Gender detection
    gender = ""
    if is_pluralia_tantum:
        gender = "pl"
    else:
        m_g = _NOUN_GENDER_EXP_RE.match(after_word)
        if m_g:
            gender = m_g.group(1)
        if not gender:
            if "masculine" in all_s_tags:
                gender = "m"
            elif "feminine" in all_s_tags:
                gender = "f"
            elif "neuter" in all_s_tags:
                gender = "n"
        # F22: Audited Bundesdeutsch gender preference for multi-gender headwords (e.g. Logo m or n -> n)
        pref_gender = _BUNDESDEUTSCH_PREFERRED_GENDER.get(word)
        if pref_gender and pref_gender != gender:
            gender_name = {"m": "masculine", "f": "feminine", "n": "neuter"}.get(
                pref_gender, ""
            )
            if gender_name in all_s_tags or re.search(
                rf"\bor\s+{pref_gender}\b", after_word
            ):
                gender = pref_gender

    # F04: Only uncountable when primary head says "no plural" OR all active senses are uncountable
    all_senses_uncountable = bool(active_senses) and all(
        {"uncountable", "no-plural"} & set(s.get("tags") or []) for s in active_senses
    )
    is_uncountable = ("no plural" in exp_low) or all_senses_uncountable
    is_adjectival = "adjectival" in all_s_tags or "(adjectival" in exp_low
    if (
        not is_adjectival
        and not has_de_noun
        and not forms
        and gender == "n"
        and word.endswith("e")
    ):
        stem_low = word[:-1].lower()
        if (stem_low and stem_low in etym_text.lower()) or any(
            "nominalization of " in g.lower()
            for s in senses
            for g in (s.get("glosses") or [])
        ):
            is_adjectival = True
            is_uncountable = True

    # F19: Primary declension is weak only when "(weak..." starts the declension clause
    # (excluding "mixed or weak" / "strong or weak"). Validated against genitive below.
    primary_is_weak = (
        bool(re.search(r"\(weak\b", exp_low))
        and "mixed or weak" not in exp_low
        and "strong or weak" not in exp_low
    )

    genitive = ""
    plural = ""
    definite_nom = ""
    definite_pl = ""
    saw_summary_plural = False
    saw_rare_summary_plural = False

    for fm in forms:
        form_str = (fm.get("form") or "").strip()
        if not form_str or form_str in {"-", "—", "no-table-tags"}:
            continue
        tags = fm.get("tags") or []
        if "table-tags" in tags or "inflection-template" in tags:
            continue
        tset = set(tags)
        raw_tset = set(fm.get("raw_tags") or [])

        # F21: Track summary plural forms (before _is_bad_form filtering)
        if "plural" in tset and not (tset & _DECL_TABLE_TAGS):
            saw_summary_plural = True
            if ({"rare", "uncommon"} & (tset | raw_tset)) or any(
                k in rt.lower() for rt in raw_tset for k in ("rare", "uncommon")
            ):
                saw_rare_summary_plural = True

        if _is_bad_form(fm):
            continue

        if not genitive and tset == {"genitive"}:
            # F22: Reject upstream Wiktionary typo gen == f"{word}n" on non-weak -er nouns (e.g. Teller -> Tellern)
            if (
                gender in {"m", "n"}
                and word.endswith("er")
                and not primary_is_weak
                and form_str == f"{word}n"
            ):
                continue
            genitive = form_str
        elif not plural and tset == {"plural"}:
            plural = form_str
        elif not definite_nom and tset == {"definite", "nominative"}:
            definite_nom = form_str
        elif not definite_pl and tset == {"definite", "plural"}:
            definite_pl = form_str

    # F21: If Pass 1 saw summary plural(s) and rejected all of them as rare/uncommon,
    # suppress Pass-2 declension-table fallback and mark the noun uncountable.
    suppress_pass2_plural = (
        not plural
        and not definite_pl
        and saw_summary_plural
        and saw_rare_summary_plural
    )
    if suppress_pass2_plural:
        is_uncountable = True

    # Secondary pass on declension table rows if summary forms missing
    if not genitive or (
        not plural
        and not is_uncountable
        and not is_pluralia_tantum
        and not suppress_pass2_plural
    ):
        for fm in forms:
            form_str = (fm.get("form") or "").strip()
            if not form_str or form_str in {"-", "—", "no-table-tags"}:
                continue
            tags = fm.get("tags") or []
            if "table-tags" in tags or "inflection-template" in tags:
                continue
            if _is_bad_form(fm):
                continue
            tset = set(tags)
            if (
                not genitive
                and "genitive" in tset
                and "singular" in tset
                and "plural" not in tset
            ):
                if (
                    gender in {"m", "n"}
                    and word.endswith("er")
                    and not primary_is_weak
                    and form_str == f"{word}n"
                ):
                    continue
                genitive = form_str
            if (
                not plural
                and not is_uncountable
                and not is_pluralia_tantum
                and not suppress_pass2_plural
                and "nominative" in tset
                and "plural" in tset
                and "definite" in tset
            ):
                plural = form_str

    # F19: Confirm weak masculine N-Dekl. only with -n/-en/-ns genitive
    is_weak_masc = (
        gender == "m"
        and primary_is_weak
        and bool(genitive)
        and genitive.endswith(("n", "ns"))
    )

    # Clean up definite plural if it has leading "die "
    if plural.startswith("die "):
        plural = plural[4:].strip()
    if definite_pl.startswith("die "):
        definite_pl = definite_pl[4:].strip()

    morph["gender"] = gender
    if genitive:
        morph["genitive"] = genitive
    if is_adjectival:
        if definite_pl and not is_pluralia_tantum and not is_uncountable:
            morph["plural"] = definite_pl
            morph["definite_pl"] = f"die {definite_pl}"
        elif plural and not is_pluralia_tantum and not is_uncountable:
            morph["plural"] = plural
    elif plural and not is_pluralia_tantum and not is_uncountable:
        morph["plural"] = plural
    elif definite_pl and not is_pluralia_tantum and not is_uncountable:
        morph["plural"] = definite_pl
    if is_pluralia_tantum:
        morph["pluralia_tantum"] = True
    if is_uncountable and "plural" not in morph:
        morph["uncountable"] = True
    if is_weak_masc:
        morph["weak_masc"] = True
    if is_adjectival:
        morph["adjectival"] = True
        if definite_nom:
            morph["definite_nom"] = definite_nom
    return morph


_IMPOSSIBLE_2SG_SIBILANT_RE = re.compile(r"(?:ßst|ßtst|ssst|zst|tzst|xst)$")
_SIBILANT_3SG_RE = re.compile(r"(?:ß|ss|z|tz|x)t$")
_NON_REFLEXIVE_VALENCY_TAGS = frozenset(
    {"transitive", "intransitive", "ditransitive", "often", "sometimes"}
)
_DATIVE_REFLEXIVE_VERBS = frozenset({"bahnen"})
_BUNDESDEUTSCH_VERB_AUX_OVERRIDE: dict[str, list[str]] = {
    "stehen": ["haben"],
    "liegen": ["haben"],
    "sitzen": ["haben"],
    "hängen": ["haben"],
    "aufstehen": ["sein"],
    "fliehen": ["sein"],
    "rennen": ["sein"],
}
_BAD_AUX_QUALIFIER_RE = re.compile(
    r"\([^)]*(?:rare|uncommon|archaic|obsolete|dated|regional|dialect|austria|switzerland|southern)\)\s+(haben|sein)\b",
    re.IGNORECASE,
)


def _complete_weak_present(
    word: str,
    present: dict[str, str],
    *,
    separable: bool,
    sep_prefix: str,
    sep_stem: str,
) -> dict[str, str]:
    """Synthesize missing 6-row present forms for a regular weak verb lacking a Kaikki table (F12)."""
    base = sep_stem if (separable and sep_stem) else word
    suffix = f" {sep_prefix}" if (separable and sep_prefix) else ""
    if base.endswith(("ern", "eln")):
        stem = base[:-1]
    elif base.endswith("en"):
        stem = base[:-2]
    else:
        return present

    if not stem:
        return present

    if stem.endswith(("s", "ss", "ß", "z", "tz", "x")):
        du_form = f"{stem}t{suffix}"
    elif stem.endswith(("t", "d")):
        du_form = f"{stem}est{suffix}"
    else:
        du_form = f"{stem}st{suffix}"

    er_form = present.get("er") or (
        f"{stem}et{suffix}" if stem.endswith(("t", "d")) else f"{stem}t{suffix}"
    )
    completed = dict(present)
    completed.setdefault("ich", f"{stem}e{suffix}")
    completed.setdefault("du", du_form)
    completed.setdefault("er", er_form)
    completed.setdefault("wir", f"{base}{suffix}")
    completed.setdefault("ihr", er_form)
    completed.setdefault("sie", f"{base}{suffix}")
    return completed


def _extract_verb_morph(
    word: str,
    hts: list[dict[str, Any]],
    forms: list[dict[str, Any]],
    senses: list[dict[str, Any]],
) -> dict[str, Any]:
    morph: dict[str, Any] = {}
    ht_arg1 = ""
    exp = ""
    for ht in hts:
        if ht.get("name") == "de-verb":
            ht_arg1 = str((ht.get("args") or {}).get("1") or "")
            exp = ht.get("expansion") or ""
            break
    exp_low = exp.lower()

    # F23: Extract verb conjugation class (strong vs weak vs irregular)
    verb_class = ""
    m_cls = re.search(r"\(([^,)]+)", exp_low)
    if m_cls:
        cls_clause = m_cls.group(1).strip()
        if "strong" in cls_clause:
            verb_class = "strong"
        elif "weak" in cls_clause:
            verb_class = "weak"
        elif "irregular" in cls_clause:
            verb_class = "irregular"

    # Separability: check "." BEFORE any "<" conjugation spec (e.g. "auf.machen", "über.setzen<sein,haben>")
    head_spec = ht_arg1.split("<", 1)[0].strip() if ht_arg1 else ""
    # Some de-verb templates wrap multiple specs in ((...)); inspect first spec
    if head_spec.startswith("(("):
        head_spec = (
            head_spec.lstrip("(").split(",", 1)[0].split("<", 1)[0].rstrip(")").strip()
        )
    separable = "." in head_spec and not head_spec.startswith(".")
    sep_prefix = ""
    sep_stem = ""
    if separable:
        parts = head_spec.rsplit(".", 1)
        sep_prefix = parts[0].replace(".", "").strip()
        sep_stem = parts[1].strip()
        if not sep_prefix or not sep_stem:
            separable = False

    present: dict[str, str] = {}
    ich_candidates: list[str] = []
    saw_impossible_2sg = False
    preterite_head = ""
    preterite_3s = ""
    preterite_1s = ""
    participle = ""
    auxiliaries: list[str] = []
    rejected_auxs: set[str] = set()

    # F23: Pre-reject auxiliaries explicitly marked rare/regional in de-verb head expansion
    if "auxiliary " in exp_low:
        aux_clause = exp_low.split("auxiliary ", 1)[1]
        for m_bad_aux in _BAD_AUX_QUALIFIER_RE.finditer(aux_clause):
            rejected_auxs.add(m_bad_aux.group(1).lower())

    for fm in forms:
        form_str = (fm.get("form") or "").strip()
        if not form_str or form_str in {"-", "—", "no-table-tags"}:
            continue
        tags = fm.get("tags") or []
        tset = set(tags)
        if "table-tags" in tset or "inflection-template" in tset:
            continue
        if (
            "subordinate-clause" in tset
            or "subjunctive" in tset
            or "imperative" in tset
        ):
            continue
        if "multiword-construction" in tset or "infinitive" in tset:
            continue
        if _is_bad_form(fm):
            # F23: Remember rare/regional auxiliaries so untagged table rows cannot re-add them
            if "auxiliary" in tset and form_str in {"haben", "sein"}:
                rejected_auxs.add(form_str)
            continue

        # Auxiliaries
        if tset == {"auxiliary"} and form_str in {"haben", "sein"}:
            if form_str not in rejected_auxs and form_str not in auxiliaries:
                auxiliaries.append(form_str)
            continue

        # Past participle (excluding "as an auxiliary verb", already filtered in _is_bad_form)
        if not participle and "participle" in tset and "past" in tset:
            participle = form_str
            continue

        # Headword past summary
        if not preterite_head and tset == {"past"}:
            preterite_head = form_str
            continue

        # Indicative present 6 forms (Guardrail 5: preserve elif structure)
        if "indicative" in tset and "present" in tset:
            if "singular" in tset:
                if "first-person" in tset:
                    if form_str not in ich_candidates:
                        ich_candidates.append(form_str)
                elif "second-person" in tset and "du" not in present:
                    # F10: Reject impossible sibilant 2sg forms (e.g. verstößtst)
                    if _IMPOSSIBLE_2SG_SIBILANT_RE.search(form_str.split()[0]):
                        saw_impossible_2sg = True
                    else:
                        present["du"] = form_str
                elif "third-person" in tset and "er" not in present:
                    present["er"] = form_str
            elif "plural" in tset:
                if "first-person" in tset and "wir" not in present:
                    present["wir"] = form_str
                elif "second-person" in tset and "ihr" not in present:
                    present["ihr"] = form_str
                elif "third-person" in tset and "sie" not in present:
                    present["sie"] = form_str
            continue

        # Headword 3sg present fallback
        if tset == {"present", "singular", "third-person"} and "er" not in present:
            present["er"] = form_str
            continue

        # F09: Separate indicative preterite 3sg vs 1sg so 3sg always precedes 1sg
        if "indicative" in tset and "preterite" in tset and "singular" in tset:
            if "third-person" in tset and not preterite_3s:
                preterite_3s = form_str
            elif "first-person" in tset and not preterite_1s:
                preterite_1s = form_str

    # F11: For -ern verbs, prefer uncontracted -ere 1sg present over contracted -re;
    # for -eln verbs, preserve standard contracted -le (first candidate).
    if ich_candidates:
        if word.endswith("ern"):
            preferred_ich = next(
                (c for c in ich_candidates if c.split()[0].endswith("ere")),
                ich_candidates[0],
            )
            present["ich"] = preferred_ich
        else:
            present["ich"] = ich_candidates[0]

    # F10: If an impossible sibilant 2sg form was skipped (verstößtst), align du with er (verstößt)
    if saw_impossible_2sg and "er" in present:
        er_tok = present["er"].split()[0]
        if "du" not in present or (
            present["du"] != present["er"] and _SIBILANT_3SG_RE.search(er_tok)
        ):
            present["du"] = present["er"]

    # Fallback check: if present["er"] has a space like "macht auf" and word starts with prefix+stem, verify separable
    if not separable and "er" in present and " " in present["er"]:
        tokens = present["er"].split()
        if (
            len(tokens) == 2
            and word.lower().startswith(tokens[1].lower())
            and len(tokens[1]) >= 2
        ):
            separable = True
            sep_prefix = tokens[1]
            sep_stem = word[len(sep_prefix) :]

    active_senses = [
        s for s in senses if not (set(s.get("tags") or []) & _ARCHAIC_TAGS)
    ]
    all_active_tags = {t for s in active_senses for t in (s.get("tags") or [])}

    # F12: Complete 6/6 present table for regular weak non-impersonal verbs missing a table (e.g. jungen)
    if (
        len(present) == 1
        and "er" in present
        and verb_class == "weak"
        and "irregular" not in exp_low
        and "impersonal" not in all_active_tags
    ):
        present = _complete_weak_present(
            word,
            present,
            separable=separable,
            sep_prefix=sep_prefix,
            sep_stem=sep_stem,
        )

    # F13: Inherently reflexive ONLY when all active senses carry "reflexive" AND NONE carry
    # transitive/intransitive/ditransitive/often/sometimes.
    is_reflexive = bool(active_senses) and all(
        "reflexive" in (s.get("tags") or [])
        and not (_NON_REFLEXIVE_VALENCY_TAGS & set(s.get("tags") or []))
        for s in active_senses
    )

    # F23: Apply Bundesdeutsch standard auxiliaries for posture & core motion verbs,
    # and honor primary sense [auxiliary sein/haben] cues on other dual-aux verbs.
    if word in _BUNDESDEUTSCH_VERB_AUX_OVERRIDE and auxiliaries:
        auxiliaries = list(_BUNDESDEUTSCH_VERB_AUX_OVERRIDE[word])
    elif len(auxiliaries) == 2 and active_senses:
        g0 = " ".join(
            active_senses[0].get("raw_glosses") or active_senses[0].get("glosses") or []
        ).lower()
        if "[auxiliary sein]" in g0:
            auxiliaries = ["sein", "haben"]
        elif "[auxiliary haben]" in g0:
            auxiliaries = ["haben", "sein"]

    morph["separable"] = separable
    if separable:
        morph["sep_prefix"] = sep_prefix
        morph["sep_stem"] = sep_stem
    if verb_class:
        morph["verb_class"] = verb_class
    if present:
        morph["present"] = present
    # F09: Authoritative de-verb headword beats table rows; 3sg beats 1sg
    pret = preterite_head or preterite_3s or preterite_1s
    if pret:
        morph["preterite"] = pret
    if participle:
        morph["participle"] = participle
    if auxiliaries:
        morph["auxiliaries"] = auxiliaries
    if is_reflexive:
        morph["reflexive"] = True
        is_dat_refl = ("dative" in all_active_tags) or (word in _DATIVE_REFLEXIVE_VERBS)
        morph["reflexive_case"] = "dat" if is_dat_refl else "acc"
    return morph


def _extract_adj_morph(
    forms: list[dict[str, Any]],
) -> dict[str, Any]:
    morph: dict[str, Any] = {}
    comp = ""
    sup = ""
    for fm in forms:
        form_str = (fm.get("form") or "").strip()
        if not form_str or form_str in {"-", "—", "no-table-tags"}:
            continue
        tags = fm.get("tags") or []
        tset = set(tags)
        if "table-tags" in tset or "inflection-template" in tset:
            continue
        if _is_bad_form(fm):
            continue
        if not comp and tset == {"comparative"}:
            comp = form_str
        elif not sup and tset == {"superlative"}:
            sup = form_str
    if comp and sup:
        morph["comparative"] = comp
        morph["superlative"] = sup
    elif sup:
        morph["superlative"] = sup
    return morph


def build_index(jsonl_gz_path: str | Path, db_path: str | Path) -> tuple[int, int]:
    """Stream kaikki-german.jsonl.gz into an extended v2 morphology SQLite database."""
    src = Path(jsonl_gz_path)
    dst = Path(db_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp_dst = dst.with_suffix(".db.tmp")
    if tmp_dst.exists():
        tmp_dst.unlink()

    con = sqlite3.connect(tmp_dst)
    con.execute("PRAGMA journal_mode=OFF")
    con.execute("PRAGMA synchronous=OFF")
    con.execute(
        """
        CREATE TABLE entries (
            id INTEGER PRIMARY KEY,
            word TEXT NOT NULL,
            word_lower TEXT NOT NULL,
            pos TEXT NOT NULL,
            etymology_text TEXT NOT NULL,
            etymology_templates TEXT NOT NULL,
            glosses TEXT NOT NULL,
            ipa TEXT NOT NULL,
            is_archaic INTEGER NOT NULL DEFAULT 0,
            is_inflection_only INTEGER NOT NULL DEFAULT 0,
            morph_json TEXT NOT NULL DEFAULT '{}',
            sense_tags TEXT NOT NULL DEFAULT '[]',
            all_sense_tags TEXT NOT NULL DEFAULT '[]',
            head_expansion TEXT NOT NULL DEFAULT '',
            has_clean_bundesdeutsch_sense INTEGER NOT NULL DEFAULT 1
        )
        """
    )
    con.execute(
        """
        CREATE TABLE form_of (
            form_exact TEXT NOT NULL,
            form_lower TEXT NOT NULL,
            lemma TEXT NOT NULL,
            pos TEXT NOT NULL,
            tags TEXT NOT NULL,
            is_archaic_or_dialectal INTEGER NOT NULL DEFAULT 0
        )
        """
    )

    entry_batch: list[tuple] = []
    form_batch: list[tuple] = []
    inserted_entries = 0
    inserted_forms = 0

    with gzip.open(src, "rt", encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            obj = json.loads(line)
            word = (obj.get("word") or "").strip()
            if not word:
                continue

            pos = (obj.get("pos") or "").strip()
            senses = obj.get("senses") or []
            hts = obj.get("head_templates") or []
            forms = obj.get("forms") or []
            etym_text = (obj.get("etymology_text") or "").strip()
            raw_templates = obj.get("etymology_templates") or []
            templates = [
                {
                    "name": t.get("name", ""),
                    "args": t.get("args", {}),
                    "expansion": t.get("expansion", ""),
                }
                for t in raw_templates
                if t.get("name")
            ]

            is_inflection_only = _detect_inflection_only(obj, senses)

            sanitized_senses = _sanitize_entry_senses(hts, senses)
            all_archaic = bool(sanitized_senses)
            has_clean_sense = False
            union_tags: set[str] = set()
            intersect_tags: set[str] | None = None
            entry_fof: dict[tuple[str, str], tuple[set[str], bool]] = {}

            for s, stags in sanitized_senses:
                union_tags.update(stags)
                if intersect_tags is None:
                    intersect_tags = set(stags)
                else:
                    intersect_tags &= stags
                if not (stags & _ARCHAIC_TAGS):
                    all_archaic = False
                if _is_clean_bundesdeutsch_sense(word, stags):
                    has_clean_sense = True

                # F20: Aggregate form_of across ALL senses so modern mappings supersede archaic/rare
                is_bad_fof = bool(
                    stags
                    & (_ARCHAIC_TAGS | {"dialectal", "regional", "nonstandard", "rare"})
                )
                for fof in s.get("form_of") or []:
                    target = (fof.get("word") or "").strip()
                    if target and target != word:
                        key = (target, pos)
                        prev = entry_fof.get(key)
                        if prev is None:
                            entry_fof[key] = (set(stags), is_bad_fof)
                        else:
                            prev_tags, prev_bad = prev
                            if prev_bad and not is_bad_fof:
                                entry_fof[key] = (set(stags), False)
                            elif prev_bad == is_bad_fof:
                                prev_tags.update(stags)

            for (target, fpos), (ftags, fbad) in entry_fof.items():
                form_batch.append(
                    (
                        word,
                        word.lower(),
                        target,
                        fpos,
                        json.dumps(sorted(ftags), ensure_ascii=False),
                        1 if fbad else 0,
                    )
                )

            if len(form_batch) >= 20_000:
                con.executemany(
                    "INSERT INTO form_of (form_exact, form_lower, lemma, pos, tags, is_archaic_or_dialectal) VALUES (?, ?, ?, ?, ?, ?)",
                    form_batch,
                )
                inserted_forms += len(form_batch)
                form_batch.clear()

            # Skip pure inflection rows that carry no etymology (already indexed in form_of)
            if is_inflection_only and not etym_text and not templates:
                continue

            glosses = _extract_glosses(senses, [st for _, st in sanitized_senses])
            ipa = _extract_ipa(obj.get("sounds") or [])
            head_expansion = (hts[0].get("expansion") or "") if hts else ""

            morph: dict[str, Any] = {}
            if not is_inflection_only:
                if pos == "noun":
                    morph = _extract_noun_morph(
                        word, hts, forms, senses, etym_text=etym_text
                    )
                elif pos == "verb":
                    morph = _extract_verb_morph(word, hts, forms, senses)
                elif pos in {"adj", "adv", "det"}:
                    morph = _extract_adj_morph(forms)

            entry_batch.append(
                (
                    word,
                    word.lower(),
                    pos,
                    etym_text,
                    json.dumps(templates, ensure_ascii=False),
                    json.dumps(glosses, ensure_ascii=False),
                    ipa,
                    1 if all_archaic else 0,
                    1 if is_inflection_only else 0,
                    json.dumps(morph, ensure_ascii=False),
                    json.dumps(sorted(union_tags), ensure_ascii=False),
                    json.dumps(sorted(intersect_tags or set()), ensure_ascii=False),
                    head_expansion[:300],
                    1 if has_clean_sense else 0,
                )
            )
            if len(entry_batch) >= 10_000:
                con.executemany(
                    """
                    INSERT INTO entries (
                        word, word_lower, pos, etymology_text, etymology_templates,
                        glosses, ipa, is_archaic, is_inflection_only, morph_json,
                        sense_tags, all_sense_tags, head_expansion, has_clean_bundesdeutsch_sense
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    entry_batch,
                )
                inserted_entries += len(entry_batch)
                entry_batch.clear()

    if entry_batch:
        con.executemany(
            """
            INSERT INTO entries (
                word, word_lower, pos, etymology_text, etymology_templates,
                glosses, ipa, is_archaic, is_inflection_only, morph_json,
                sense_tags, all_sense_tags, head_expansion, has_clean_bundesdeutsch_sense
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            entry_batch,
        )
        inserted_entries += len(entry_batch)
    if form_batch:
        con.executemany(
            "INSERT INTO form_of (form_exact, form_lower, lemma, pos, tags, is_archaic_or_dialectal) VALUES (?, ?, ?, ?, ?, ?)",
            form_batch,
        )
        inserted_forms += len(form_batch)

    con.execute("CREATE INDEX idx_entries_word ON entries(word)")
    con.execute("CREATE INDEX idx_entries_word_lower ON entries(word_lower)")
    con.execute("CREATE INDEX idx_form_of_exact ON form_of(form_exact)")
    con.execute("CREATE INDEX idx_form_of_lower ON form_of(form_lower)")
    con.execute("CREATE INDEX idx_form_of_lemma ON form_of(lemma)")

    # F16: Guarded exact-case cross-POS IPA fallback for homophonous pairs (e.g. ihr|det|, Mars|noun|)
    missing_ipa_rows = con.execute(
        "SELECT id, word, pos FROM entries WHERE ipa = '' AND is_inflection_only = 0 AND is_archaic = 0"
    ).fetchall()
    ipa_updates: list[tuple[str, int]] = []
    for row_id, word, pos in missing_ipa_rows:
        siblings = con.execute(
            "SELECT pos, ipa FROM entries WHERE word = ? AND ipa != '' AND is_inflection_only = 0 AND is_archaic = 0",
            (word,),
        ).fetchall()
        compat_ipas = [
            sib_ipa
            for sib_pos, sib_ipa in siblings
            if sib_pos == pos or frozenset({pos, sib_pos}) in _COMPATIBLE_IPA_POS_PAIRS
        ]
        if compat_ipas:
            # Prefer phonemic /.../ if available
            phonemic = [p for p in compat_ipas if p.startswith("/") and p.endswith("/")]
            ipa_updates.append((phonemic[0] if phonemic else compat_ipas[0], row_id))
    if ipa_updates:
        con.executemany("UPDATE entries SET ipa = ? WHERE id = ?", ipa_updates)

    con.commit()
    con.close()

    tmp_dst.replace(dst)
    return inserted_entries, inserted_forms


class WiktionaryIndex:
    """Fast read-only lookup over the local Kaikki German v2 morphology SQLite index."""

    _SELECT_COLS = (
        "word, pos, etymology_text, etymology_templates, glosses, ipa, "
        "is_archaic, is_inflection_only, morph_json, sense_tags, all_sense_tags, "
        "head_expansion, has_clean_bundesdeutsch_sense"
    )

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self._con = sqlite3.connect(
            f"file:{self.db_path}?mode=ro", uri=True, check_same_thread=False
        )

    def close(self) -> None:
        self._con.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    @staticmethod
    def _row_to_entry(r: tuple) -> WiktionaryEntry:
        return WiktionaryEntry(
            word=r[0],
            pos=r[1],
            etymology_text=r[2],
            etymology_templates=json.loads(r[3]),
            glosses=json.loads(r[4]),
            ipa=r[5],
            is_archaic=bool(r[6]),
            is_inflection_only=bool(r[7]),
            morph=json.loads(r[8]) if r[8] else {},
            sense_tags=json.loads(r[9]) if r[9] else [],
            all_sense_tags=json.loads(r[10]) if r[10] else [],
            head_expansion=r[11] or "",
            has_clean_bundesdeutsch_sense=bool(r[12]) if len(r) > 12 else True,
        )

    def lookup_exact(
        self, word: str, *, include_inflections: bool = False
    ) -> list[WiktionaryEntry]:
        """Look up entries matching exact case only."""
        if include_inflections:
            rows = self._con.execute(
                f"SELECT {self._SELECT_COLS} FROM entries WHERE word = ?",
                (word,),
            ).fetchall()
        else:
            rows = self._con.execute(
                f"SELECT {self._SELECT_COLS} FROM entries WHERE word = ? AND is_inflection_only = 0",
                (word,),
            ).fetchall()
        return [self._row_to_entry(r) for r in rows]

    def lookup(
        self, word: str, *, include_inflections: bool = False
    ) -> list[WiktionaryEntry]:
        """Look up entries matching exact case first, falling back to case-insensitive."""
        entries = self.lookup_exact(word, include_inflections=include_inflections)
        if entries:
            return entries
        if include_inflections:
            rows = self._con.execute(
                f"SELECT {self._SELECT_COLS} FROM entries WHERE word_lower = ?",
                (word.lower(),),
            ).fetchall()
        else:
            rows = self._con.execute(
                f"SELECT {self._SELECT_COLS} FROM entries WHERE word_lower = ? AND is_inflection_only = 0",
                (word.lower(),),
            ).fetchall()
        return [self._row_to_entry(r) for r in rows]

    def resolve_form_of_exact(
        self, word: str, *, skip_archaic: bool = True
    ) -> list[FormOfMapping]:
        """Case-sensitive form_of lookup (e.g. 'Waren' -> Ware, 'waren' -> sein)."""
        if skip_archaic:
            rows = self._con.execute(
                "SELECT form_exact, lemma, pos, tags, is_archaic_or_dialectal "
                "FROM form_of WHERE form_exact = ? AND is_archaic_or_dialectal = 0",
                (word,),
            ).fetchall()
        else:
            rows = self._con.execute(
                "SELECT form_exact, lemma, pos, tags, is_archaic_or_dialectal "
                "FROM form_of WHERE form_exact = ?",
                (word,),
            ).fetchall()
        return [
            FormOfMapping(
                form_exact=r[0],
                lemma=r[1],
                pos=r[2],
                tags=json.loads(r[3]),
                is_archaic_or_dialectal=bool(r[4]),
            )
            for r in rows
        ]

    def resolve_form_of(self, word: str, *, case_sensitive: bool = True) -> list[str]:
        """Return candidate modern base lemmas if `word` is an inflected form."""
        mappings = self.resolve_form_of_exact(word, skip_archaic=True)
        if not mappings and not case_sensitive:
            rows = self._con.execute(
                "SELECT DISTINCT lemma FROM form_of WHERE form_lower = ? AND is_archaic_or_dialectal = 0",
                (word.lower(),),
            ).fetchall()
            lemmas = [r[0] for r in rows]
        else:
            lemmas = list(dict.fromkeys(m.lemma for m in mappings))
        # Filter out archaic/dialectal target lemmas
        clean: list[str] = []
        for lem in lemmas:
            if self.is_modern_standalone_word(lem):
                clean.append(lem)
        return clean

    def get_forms_for_lemma(self, lemma: str) -> set[str]:
        """Return all known exact-case inflected forms for `lemma` from the form_of table."""
        rows = self._con.execute(
            "SELECT DISTINCT form_exact FROM form_of WHERE lemma = ?",
            (lemma,),
        ).fetchall()
        return {r[0] for r in rows}

    def is_modern_standalone_word(self, word: str) -> bool:
        """True if Wiktionary has at least one modern, clean, exact-case, non-affix,
        non-inflection entry for `word` (F08, F24a)."""
        entries = self.lookup_exact(word, include_inflections=False)
        for e in entries:
            if e.pos in _NON_LEMMA_POS or e.is_archaic or e.is_inflection_only:
                continue
            if not e.has_clean_bundesdeutsch_sense:
                continue
            all_t = set(e.all_sense_tags)
            if all_t & {
                "archaic",
                "obsolete",
                "dated",
                "historical",
                "dialectal",
                "rare",
                "misspelling",
            }:
                continue
            return True
        return False


def _ein_word_rows(stem: str, *, include_plural: bool = True) -> list[tuple[str, str]]:
    """Build standard ein-word determiner case rows (mein, dein, sein, ihr, unser, euer, kein, ...)."""
    e_stem = stem[:-2] + "r" if stem == "euer" else stem
    if include_plural:
        return [
            ("Nom", f"{stem} / {e_stem}e / {stem} / {e_stem}e"),
            ("Akk", f"{e_stem}en / {e_stem}e / {stem} / {e_stem}e"),
            ("Dat", f"{e_stem}em / {e_stem}er / {e_stem}em / {e_stem}en"),
            ("Gen", f"{e_stem}es / {e_stem}er / {e_stem}es / {e_stem}er"),
        ]
    return [
        ("Nom", f"{stem} / {e_stem}e / {stem}"),
        ("Akk", f"{e_stem}en / {e_stem}e / {stem}"),
        ("Dat", f"{e_stem}em / {e_stem}er / {e_stem}em"),
        ("Gen", f"{e_stem}es / {e_stem}er / {e_stem}es"),
    ]


def _der_word_rows(stem: str, *, include_plural: bool = True) -> list[tuple[str, str]]:
    """Build standard der-word declension rows (dieser, welcher, jener, jeder, all, ...)."""
    if include_plural:
        return [
            ("Nom", f"{stem}er / {stem}e / {stem}es / {stem}e"),
            ("Akk", f"{stem}en / {stem}e / {stem}es / {stem}e"),
            ("Dat", f"{stem}em / {stem}er / {stem}em / {stem}en"),
            ("Gen", f"{stem}es / {stem}er / {stem}es / {stem}er"),
        ]
    return [
        ("Nom", f"{stem}er / {stem}e / {stem}es"),
        ("Akk", f"{stem}en / {stem}e / {stem}es"),
        ("Dat", f"{stem}em / {stem}er / {stem}em"),
        ("Gen", f"{stem}es / {stem}er / {stem}es"),
    ]


# Deterministic mini case tables for German pronouns, determiners, and articles (F17, F18)
_CASE_TABLES: dict[tuple[str, str], tuple[list[tuple[str, str]], str]] = {
    ("ich", "pron"): (
        [("Nom", "ich"), ("Akk", "mich"), ("Dat", "mir"), ("Gen", "meiner")],
        "1st sg. personal pronoun",
    ),
    ("du", "pron"): (
        [("Nom", "du"), ("Akk", "dich"), ("Dat", "dir"), ("Gen", "deiner")],
        "2nd sg. informal pronoun",
    ),
    ("er", "pron"): (
        [("Nom", "er"), ("Akk", "ihn"), ("Dat", "ihm"), ("Gen", "seiner")],
        "3rd sg. masc. pronoun",
    ),
    ("sie", "pron"): (
        [
            ("Nom", "sie (she) / sie (they)"),
            ("Akk", "sie (her) / sie (them)"),
            ("Dat", "ihr (to her) / ihnen (to them)"),
            ("Gen", "ihrer (hers / theirs)"),
        ],
        "3rd sg. fem. ('she') / 3rd pl. ('they')",
    ),
    ("Sie", "pron"): (
        [("Nom", "Sie"), ("Akk", "Sie"), ("Dat", "Ihnen"), ("Gen", "Ihrer")],
        "Formal 'you' (sg. & pl.)",
    ),
    ("es", "pron"): (
        [("Nom", "es"), ("Akk", "es"), ("Dat", "ihm"), ("Gen", "seiner")],
        "3rd sg. neut. pronoun",
    ),
    ("wir", "pron"): (
        [("Nom", "wir"), ("Akk", "uns"), ("Dat", "uns"), ("Gen", "unser")],
        "1st pl. personal pronoun",
    ),
    ("ihr", "pron"): (
        [("Nom", "ihr"), ("Akk", "euch"), ("Dat", "euch"), ("Gen", "euer")],
        "2nd pl. informal pronoun",
    ),
    ("sich", "pron"): (
        [("Nom", "—"), ("Akk", "sich"), ("Dat", "sich"), ("Gen", "seiner / ihrer")],
        "3rd-person reflexive pronoun (sg. & pl.)",
    ),
    ("man", "pron"): (
        [("Nom", "man"), ("Akk", "einen"), ("Dat", "einem"), ("Gen", "—")],
        "Indefinite pronoun ('one')",
    ),
    ("wer", "pron"): (
        [("Nom", "wer"), ("Akk", "wen"), ("Dat", "wem"), ("Gen", "wessen")],
        "Interrogative ('who')",
    ),
    ("was", "pron"): (
        [
            ("Nom", "was"),
            ("Akk", "was"),
            ("Dat", "— (womit / wozu)"),
            ("Gen", "wessen"),
        ],
        "Interrogative / relative pronoun ('what')",
    ),
    ("jemand", "pron"): (
        [
            ("Nom", "jemand"),
            ("Akk", "jemand(en)"),
            ("Dat", "jemand(em)"),
            ("Gen", "jemandes"),
        ],
        "Indefinite pronoun ('someone')",
    ),
    ("niemand", "pron"): (
        [
            ("Nom", "niemand"),
            ("Akk", "niemand(en)"),
            ("Dat", "niemand(em)"),
            ("Gen", "niemandes"),
        ],
        "Indefinite pronoun ('no one')",
    ),
    ("irgendwer", "pron"): (
        [
            ("Nom", "irgendwer"),
            ("Akk", "irgendwen"),
            ("Dat", "irgendwem"),
            ("Gen", "—"),
        ],
        "Indefinite pronoun ('somebody')",
    ),
    ("jedermann", "pron"): (
        [
            ("Nom", "jedermann"),
            ("Akk", "jedermann"),
            ("Dat", "jedermann"),
            ("Gen", "jedermanns"),
        ],
        "Indefinite pronoun ('everyone')",
    ),
    ("der", "article"): (
        [
            ("Nom", "der / die / das / die"),
            ("Akk", "den / die / das / die"),
            ("Dat", "dem / der / dem / den"),
            ("Gen", "des / der / des / der"),
        ],
        "Definite article (m / f / n / pl)",
    ),
    ("der", "pron"): (
        [
            ("Nom", "der / die / das / die"),
            ("Akk", "den / die / das / die"),
            ("Dat", "dem / der / dem / denen"),
            ("Gen", "dessen / deren / dessen / deren"),
        ],
        "Demonstrative / relative pronoun (m / f / n / pl)",
    ),
    ("ein", "article"): (
        _ein_word_rows("ein", include_plural=False),
        "Indefinite article (m / f / n)",
    ),
    ("einer", "pron"): (
        [
            ("Nom", "einer / eine / eins"),
            ("Akk", "einen / eine / eins"),
            ("Dat", "einem / einer / einem"),
            ("Gen", "eines / einer / eines"),
        ],
        "Indefinite pronoun ('one'; m / f / n)",
    ),
    ("kein", "det"): (_ein_word_rows("kein"), "Negative article (m / f / n / pl)"),
    ("kein", "pron"): (
        [
            ("Nom", "keiner / keine / keins / keine"),
            ("Akk", "keinen / keine / keins / keine"),
            ("Dat", "keinem / keiner / keinem / keinen"),
            ("Gen", "keines / keiner / keines / keiner"),
        ],
        "Negative pronoun (m / f / n / pl)",
    ),
    # Possessive determiners
    ("mein", "det"): (
        _ein_word_rows("mein"),
        "Possessive determiner ('my'; m / f / n / pl)",
    ),
    ("dein", "det"): (
        _ein_word_rows("dein"),
        "Possessive determiner ('your', sg.; m / f / n / pl)",
    ),
    ("sein", "det"): (
        _ein_word_rows("sein"),
        "Possessive determiner ('his / its'; m / f / n / pl)",
    ),
    ("ihr", "det"): (
        _ein_word_rows("ihr"),
        "Possessive determiner ('her / their'; m / f / n / pl)",
    ),
    ("Ihr", "det"): (
        _ein_word_rows("Ihr"),
        "Possessive determiner ('your', formal; m / f / n / pl)",
    ),
    ("unser", "det"): (
        _ein_word_rows("unser"),
        "Possessive determiner ('our'; m / f / n / pl)",
    ),
    ("euer", "det"): (
        _ein_word_rows("euer"),
        "Possessive determiner ('your', pl.; m / f / n / pl)",
    ),
    ("irgendein", "det"): (
        _ein_word_rows("irgendein", include_plural=False),
        "Indefinite determiner ('some / any'; m / f / n)",
    ),
    # Declinable der-words & quantifiers (det & pron)
    ("jeder", "det"): (
        _der_word_rows("jed", include_plural=False),
        "Distributive determiner ('every / each'; m / f / n)",
    ),
    ("jeder", "pron"): (
        _der_word_rows("jed", include_plural=False),
        "Distributive pronoun ('everyone / each'; m / f / n)",
    ),
    ("all", "det"): (_der_word_rows("all"), "Quantifier ('all'; m / f / n / pl)"),
    ("all", "pron"): (_der_word_rows("all"), "Quantifier ('all'; m / f / n / pl)"),
    ("alle", "det"): (_der_word_rows("all"), "Quantifier ('all'; m / f / n / pl)"),
    ("alle", "pron"): (_der_word_rows("all"), "Quantifier ('all'; m / f / n / pl)"),
    ("jeglicher", "det"): (
        _der_word_rows("jeglich"),
        "Determiner ('any / every'; m / f / n / pl)",
    ),
    ("jeglicher", "pron"): (
        _der_word_rows("jeglich"),
        "Pronoun ('any / every'; m / f / n / pl)",
    ),
    ("viel", "det"): (
        _der_word_rows("viel"),
        "Quantifier ('much / many'; m / f / n / pl)",
    ),
    ("viel", "pron"): (
        _der_word_rows("viel"),
        "Quantifier ('much / many'; m / f / n / pl)",
    ),
    ("einige", "det"): (
        _der_word_rows("einig"),
        "Quantifier ('some / several'; m / f / n / pl)",
    ),
    ("einige", "pron"): (
        _der_word_rows("einig"),
        "Quantifier ('some / several'; m / f / n / pl)",
    ),
    ("dieser", "det"): (
        _der_word_rows("dies"),
        "Demonstrative ('this / these'; m / f / n / pl)",
    ),
    ("dieser", "pron"): (
        _der_word_rows("dies"),
        "Demonstrative ('this / these'; m / f / n / pl)",
    ),
    ("welcher", "det"): (
        _der_word_rows("welch"),
        "Interrogative / relative ('which'; m / f / n / pl)",
    ),
    ("welcher", "pron"): (
        _der_word_rows("welch"),
        "Interrogative / relative ('which'; m / f / n / pl)",
    ),
    ("jener", "det"): (
        _der_word_rows("jen"),
        "Demonstrative ('that / those'; m / f / n / pl)",
    ),
    ("jener", "pron"): (
        _der_word_rows("jen"),
        "Demonstrative ('that / those'; m / f / n / pl)",
    ),
    ("manch", "det"): (
        _der_word_rows("manch"),
        "Indefinite ('many a / some'; m / f / n / pl)",
    ),
    ("manch", "pron"): (
        _der_word_rows("manch"),
        "Indefinite ('many a / some'; m / f / n / pl)",
    ),
    ("mancher", "det"): (
        _der_word_rows("manch"),
        "Indefinite ('many a / some'; m / f / n / pl)",
    ),
    ("mancher", "pron"): (
        _der_word_rows("manch"),
        "Indefinite ('many a / some'; m / f / n / pl)",
    ),
    ("solch", "det"): (
        _der_word_rows("solch"),
        "Demonstrative ('such'; m / f / n / pl)",
    ),
    ("solch", "pron"): (
        _der_word_rows("solch"),
        "Demonstrative ('such'; m / f / n / pl)",
    ),
    ("solcher", "det"): (
        _der_word_rows("solch"),
        "Demonstrative ('such'; m / f / n / pl)",
    ),
    ("solcher", "pron"): (
        _der_word_rows("solch"),
        "Demonstrative ('such'; m / f / n / pl)",
    ),
    ("beide", "pron"): (
        [("Nom", "beide"), ("Akk", "beide"), ("Dat", "beiden"), ("Gen", "beider")],
        "Plural pronoun ('both')",
    ),
    ("beide", "det"): (
        [("Nom", "beide"), ("Akk", "beide"), ("Dat", "beiden"), ("Gen", "beider")],
        "Plural determiner ('both')",
    ),
    ("mehrere", "pron"): (
        [
            ("Nom", "mehrere"),
            ("Akk", "mehrere"),
            ("Dat", "mehreren"),
            ("Gen", "mehrerer"),
        ],
        "Plural quantifier ('several')",
    ),
    ("mehrere", "det"): (
        [
            ("Nom", "mehrere"),
            ("Akk", "mehrere"),
            ("Dat", "mehreren"),
            ("Gen", "mehrerer"),
        ],
        "Plural quantifier ('several')",
    ),
    ("derselbe", "pron"): (
        [
            ("Nom", "derselbe / dieselbe / dasselbe / dieselben"),
            ("Akk", "denselben / dieselbe / dasselbe / dieselben"),
            ("Dat", "demselben / derselben / demselben / denselben"),
            ("Gen", "desselben / derselben / desselben / derselben"),
        ],
        "Demonstrative ('the same'; m / f / n / pl)",
    ),
    ("derselbe", "det"): (
        [
            ("Nom", "derselbe / dieselbe / dasselbe / dieselben"),
            ("Akk", "denselben / dieselbe / dasselbe / dieselben"),
            ("Dat", "demselben / derselben / demselben / denselben"),
            ("Gen", "desselben / derselben / desselben / derselben"),
        ],
        "Demonstrative ('the same'; m / f / n / pl)",
    ),
    ("derjenige", "pron"): (
        [
            ("Nom", "derjenige / diejenige / dasjenige / diejenigen"),
            ("Akk", "denjenigen / diejenige / dasjenige / diejenigen"),
            ("Dat", "demjenigen / derjenigen / demjenigen / denjenigen"),
            ("Gen", "desjenigen / derjenigen / desjenigen / derjenigen"),
        ],
        "Demonstrative ('the one who'; m / f / n / pl)",
    ),
    ("derjenige", "det"): (
        [
            ("Nom", "derjenige / diejenige / dasjenige / diejenigen"),
            ("Akk", "denjenigen / diejenige / dasjenige / diejenigen"),
            ("Dat", "demjenigen / derjenigen / demjenigen / denjenigen"),
            ("Gen", "desjenigen / derjenigen / desjenigen / derjenigen"),
        ],
        "Demonstrative ('the one who'; m / f / n / pl)",
    ),
}

_AUX_3SG = {"haben": "hat", "sein": "ist"}
_REFL_PRONS = {
    "acc": {
        "ich": "mich",
        "du": "dich",
        "er": "sich",
        "wir": "uns",
        "ihr": "euch",
        "sie": "sich",
    },
    "dat": {
        "ich": "mir",
        "du": "dir",
        "er": "sich",
        "wir": "uns",
        "ihr": "euch",
        "sie": "sich",
    },
}


def _insert_reflexive_pronoun(form: str, refl_pron: str, *, separable: bool) -> str:
    """Insert reflexive pronoun after finite verb and before any detached separable prefix (F14)."""
    if not form or not refl_pron:
        return form
    tokens = form.split()
    if refl_pron in tokens:
        return form
    if separable and len(tokens) >= 2:
        return f"{tokens[0]} {refl_pron} {' '.join(tokens[1:])}"
    return f"{form} {refl_pron}"


def render_verb_table_html(lemma: str, morph: dict[str, Any]) -> str:
    """Deterministically render a German verb's conjugation table into .gram-table HTML."""
    present: dict[str, str] = morph.get("present") or {}
    pret = morph.get("preterite") or ""
    part = morph.get("participle") or ""
    auxs: list[str] = morph.get("auxiliaries") or []
    separable = bool(morph.get("separable", False))
    sep_prefix = morph.get("sep_prefix") or ""
    sep_stem = morph.get("sep_stem") or ""
    is_reflexive = bool(morph.get("reflexive", False))
    refl_case = morph.get("reflexive_case") or "acc"
    refl_map = _REFL_PRONS.get(refl_case, _REFL_PRONS["acc"])

    rows_spec = [
        ("ich", "ich", present.get("ich", "")),
        ("wir", "wir", present.get("wir", "")),
        ("du", "du", present.get("du", "")),
        ("ihr", "ihr", present.get("ihr", "")),
        ("er/sie/es", "er", present.get("er", "")),
        ("sie/Sie", "sie", present.get("sie", "")),
    ]
    rows_html = []
    for pron_label, pron_key, form in rows_spec:
        if form:
            rendered = (
                _insert_reflexive_pronoun(form, refl_map[pron_key], separable=separable)
                if is_reflexive
                else form
            )
            rows_html.append(
                f'<tr><td class="gram-label">{html.escape(pron_label)}</td>'
                f'<td class="gram-val">{html.escape(rendered)}</td></tr>'
            )

    extras: list[str] = []
    if pret:
        rendered_pret = (
            _insert_reflexive_pronoun(pret, "sich", separable=separable)
            if is_reflexive
            else pret
        )
        extras.append(f"Prät: {html.escape(rendered_pret)}")
    if part:
        if auxs:
            aux_str = "/".join(_AUX_3SG.get(a, a) for a in auxs[:2])
            perf_str = f"{aux_str} sich {part}" if is_reflexive else f"{aux_str} {part}"
            extras.append(f"Perf: {html.escape(perf_str)}")
        else:
            extras.append(f"Part. II: {html.escape(part)}")
    if separable and sep_prefix and sep_stem:
        extras.append(f"trennbar: {html.escape(sep_prefix)}·{html.escape(sep_stem)}")

    parts: list[str] = []
    if rows_html:
        parts.append(
            f'<table class="gram-table"><tbody>{"".join(rows_html)}</tbody></table>'
        )
    if extras:
        parts.append(f'<div class="gram-extra">{" &middot; ".join(extras)}</div>')
    return "".join(parts)


def render_case_table_html(word: str, pos: str) -> str:
    """Render deterministic mini case tables keyed strictly on (word, pos)."""
    spec = _CASE_TABLES.get((word, pos))
    if spec is None:
        return ""
    rows, note = spec
    rows_html = "".join(
        f'<tr><td class="gram-label">{html.escape(case)}</td>'
        f'<td class="gram-val">{html.escape(forms)}</td></tr>'
        for case, forms in rows
    )
    return (
        f'<table class="gram-table case-table"><tbody>{rows_html}</tbody></table>'
        f'<div class="gram-extra">{html.escape(note)}</div>'
    )


def format_noun_sub(lemma: str, morph: dict[str, Any]) -> str:
    """Deterministic learner subtitle for German nouns from structured Wiktionary morphology."""
    if morph.get("pluralia_tantum"):
        return f"pl. only (die {lemma})"
    parts: list[str] = []
    gen = morph.get("genitive") or ""
    pl = morph.get("plural") or ""
    gender = morph.get("gender") or ""
    is_weak = bool(morph.get("weak_masc"))
    is_uncount = bool(morph.get("uncountable"))
    is_adj = bool(morph.get("adjectival"))

    if is_adj:
        parts.append("adjectival noun")
        if pl:
            parts.append(f"pl. die {pl}")
        elif is_uncount:
            parts.append("uncountable")
        return " · ".join(parts)

    if is_uncount:
        if gen and gender in {"m", "n"}:
            parts.append(f"gen. des {gen}")
        if is_weak:
            parts.append("N-Dekl.")
        parts.append("uncountable")
        return " · ".join(parts)

    if pl:
        parts.append(f"pl. die {pl}")
    if is_weak:
        if gen:
            parts.append(f"gen. des {gen}")
        parts.append("N-Dekl.")
    elif gen and gender in {"m", "n"} and gen not in {f"{lemma}s", f"{lemma}es"}:
        parts.append(f"gen. des {gen}")
    return " · ".join(parts)


def format_adj_sub(lemma: str, morph: dict[str, Any]) -> str:
    """Format comparative/superlative subtitle for adjectives/adverbs when irregular or useful."""
    comp = (morph.get("comparative") or "").strip()
    sup = (morph.get("superlative") or "").strip()
    if not comp and not sup:
        return ""
    if comp and not sup:
        return ""
    # Always show irregular or umlauted comparisons, plus key high-frequency words
    is_regular = comp == f"{lemma}er" and (
        sup in {f"am {lemma}sten", f"am {lemma}esten", f"{lemma}sten", f"{lemma}esten"}
    )
    if is_regular and lemma not in {
        "viel",
        "gut",
        "gern",
        "hoch",
        "nah",
        "groß",
        "alt",
        "jung",
        "lang",
        "kurz",
        "oft",
        "bald",
    }:
        return ""
    bits = []
    if comp:
        bits.append(comp)
    if sup:
        bits.append(sup if sup.startswith("am ") else f"am {sup}")
    return " · ".join(bits)


_ARTICLELESS_PROPER_NOUNS = frozenset(
    {
        "Deutsch",
        "Englisch",
        "Französisch",
        "Spanisch",
        "Italienisch",
        "Russisch",
        "Deutschland",
        "Österreich",
        "Europa",
        "Amerika",
        "Asien",
        "Afrika",
        "Berlin",
        "Wien",
        "München",
        "Hamburg",
        "Weihnachten",
        "Ostern",
    }
)


def format_display_word(lemma: str, pos: str, morph: dict[str, Any]) -> tuple[str, str]:
    """Return (display_word, tts_word) for a lexicon entry."""
    if pos == "noun":
        if lemma in _ARTICLELESS_PROPER_NOUNS:
            return lemma, f"{lemma}."
        if morph.get("adjectival") and morph.get("definite_nom"):
            def_nom = str(morph["definite_nom"]).strip()
            if def_nom:
                return def_nom, f"{def_nom}."
        g = morph.get("gender") or ""
        art = {"m": "der", "f": "die", "n": "das", "pl": "die"}.get(g, "")
        if art:
            return f"{art} {lemma}", f"{art} {lemma}."
        return lemma, f"{lemma}."
    if pos == "verb" and morph.get("reflexive") and not lemma.startswith("sich "):
        return f"sich {lemma}", f"sich {lemma}."
    return lemma, f"{lemma}."
