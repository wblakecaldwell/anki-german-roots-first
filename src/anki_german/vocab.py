"""Build a clean-room, case-preserving 5,000-word German lexicon from wordfreq + Leipzig Corpora + Wiktionary v2."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import math
from pathlib import Path
import re
from typing import Any

from wordfreq import top_n_list, zipf_frequency

from anki_german.wiktionary import (
    CORE_CONTRACTIONS,
    WiktionaryEntry,
    WiktionaryIndex,
    format_adj_sub,
    format_display_word,
    format_noun_sub,
    render_case_table_html,
    render_verb_table_html,
)

# Valid modern German word token (pure alphabetic, min length 2)
_GERMAN_WORD_RE = re.compile(r"^[A-Za-zÄÖÜäöüß]{2,}$")

_EXCLUDED_POS = frozenset(
    {
        "name",
        "prefix",
        "suffix",
        "affix",
        "interfix",
        "infix",
        "circumfix",
        "character",
        "punct",
        "symbol",
        "letter",
        "phrase",
        "proverb",
        "abbrev",
        "romanization",
        "combining_form",
    }
)

# Everyday proper-like nouns worth keeping in a 5,000-word German learner deck
_ALLOWED_NAMES = frozenset(
    {
        "Deutsch",
        "Englisch",
        "Französisch",
        "Spanisch",
        "Italienisch",
        "Russisch",
        "Deutschland",
        "Österreich",
        "Schweiz",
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

# Entries where ALL senses carry one of these tags are filtered out as non-core/noise
_BAD_ALL_SENSE_TAGS = frozenset(
    {
        "archaic",
        "obsolete",
        "dated",
        "historical",
        "regional",
        "dialectal",
        "pejorative",
        "derogatory",
        "vulgar",
        "offensive",
        "slang",
        "clipping",
        "abbreviation",
        "initialism",
        "acronym",
        "misspelling",
        "nonstandard",
        "rare",
        "uncommon",
        "Austria",
        "Switzerland",
        "Swiss",
        "Austrian",
        "Bavaria",
        "Northern-Germany",
        "Southern-Germany",
        "Low-German",
        "Central-Germany",
        "letter",
        "surname",
        "given-name",
        "toponym",
        "demonym",
        "eye-dialect",
        "proscribed",
        "poetic",
        "jocular",
        "humorous",
        "euphemistic",
        "colloquial",
    }
)

_BAD_GLOSS_RE = re.compile(
    r"^(?:misspelling of|alternative spelling of|alternative form of|obsolete form of|"
    r"archaic form of|dated form of|eye dialect of|abbreviation of|initialism of|acronym of|"
    r"clipping of|short for|a surname|a male given name|a female given name|a diminutive of|"
    r"a municipality|a town in|a city in|a village in|a river in|a district of|"
    r"the \w+ letter of|letter of the|name of the letter|inflection of)\b",
    re.IGNORECASE,
)

# Meta-gloss nouns ("gerund of ...", "agent noun of ...") that should fold into a capitalized
# singular noun when the surface form is actually a plural/inflection of that noun (e.g. Bilder -> Bild).
_META_NOUN_GLOSS_RE = re.compile(
    r"^(?:gerund of|agent noun of|verbal noun of|plural of)\b",
    re.IGNORECASE,
)

# Genuine high-frequency nominalized infinitives to keep standalone even if Wiktionary has meta-glosses
_TRUE_GERUND_NOUNS = frozenset(
    {"Treffen", "Wohnen", "Rauchen", "Essen", "Leben", "Wissen", "Schreiben", "Lesen"}
)

# Classic German gender homographs where both genders are distinct everyday words
_MULTI_GENDER_NOUNS = frozenset({"See", "Band", "Leiter", "Schild", "Steuer", "Gehalt", "Moment"})

# Classic German dual-behavior (separable vs inseparable) verbs
_DUAL_SEP_VERBS = frozenset(
    {"übersetzen", "umfahren", "umgehen", "wiederholen", "überlegen", "unterstellen", "durchfahren", "umstellen"}
)

# Classic lowercase dual-POS function words where both POS are essential A1/A2 words
_DUAL_POS_LOWER: dict[str, list[str]] = {
    "sein": ["verb", "det"],
    "ihr": ["pron", "det"],
}

# Core closed-class inflected forms that should fold into their base lemma
# (rather than matching rare homograph verbs/pronouns like "einen" = "to unite" or "einer" = pron)
_FORCE_FOLD_INFLECTIONS: dict[str, str] = {
    "die": "der",
    "das": "der",
    "den": "der",
    "dem": "der",
    "des": "der",
    "eine": "ein",
    "einen": "ein",
    "einem": "ein",
    "einer": "ein",
    "eines": "ein",
    "keine": "kein",
    "keinen": "kein",
    "keinem": "kein",
    "keiner": "kein",
    "keines": "kein",
    "meine": "mein",
    "meinem": "mein",
    "meiner": "mein",
    "meines": "mein",
    "deine": "dein",
    "deinen": "dein",
    "deinem": "dein",
    "deiner": "dein",
    "seine": "sein",
    "seinen": "sein",
    "seinem": "sein",
    "seiner": "sein",
    "seines": "sein",
    "ihre": "ihr",
    "ihren": "ihr",
    "ihrem": "ihr",
    "ihrer": "ihr",
    "ihres": "ihr",
    "unsere": "unser",
    "unseren": "unser",
    "unserem": "unser",
    "unserer": "unser",
    "diese": "dieser",
    "diesen": "dieser",
    "diesem": "dieser",
    "dieses": "dieser",
    "jede": "jeder",
    "jeden": "jeder",
    "jedem": "jeder",
    "jedes": "jeder",
    "welche": "welcher",
    "welchen": "welcher",
    "welchem": "welcher",
    "welches": "welcher",
    "mir": "ich",
    "mich": "ich",
    "dir": "du",
    "dich": "du",
    "ihn": "er",
    "ihm": "er",
    "ihnen": "sie",
    "Ihnen": "Sie",
    "uns": "wir",
    "euch": "ihr",
    "war": "sein",
    "waren": "sein",
    "ist": "sein",
    "sind": "sein",
    "bin": "sein",
    "bist": "sein",
    "seid": "sein",
    "wäre": "sein",
    "wären": "sein",
    "gewesen": "sein",
    "hat": "haben",
    "hatte": "haben",
    "hatten": "haben",
    "hätte": "haben",
    "gehabt": "haben",
    "wird": "werden",
    "wurde": "werden",
    "wurden": "werden",
    "würde": "werden",
    "würden": "werden",
    "geworden": "werden",
    "worden": "werden",
    "Tage": "Tag",
    "Tagen": "Tag",
    "Andere": "anderer",
    "Anderen": "anderer",
    "Einer": "ein",
    "Eine": "ein",
    "Einen": "ein",
    "Einem": "ein",
    "Eines": "ein",
}

# Genuine lexicalized participial adjectives that SHOULD stay standalone (not fold into their verb)
_TRUE_PARTICIPIAL_ADJS = frozenset(
    {
        "bekannt",
        "beliebt",
        "bereit",
        "berühmt",
        "beschäftigt",
        "besorgt",
        "betroffen",
        "bewusst",
        "entscheidend",
        "enttäuscht",
        "erfahren",
        "geeignet",
        "gespannt",
        "interessiert",
        "kompliziert",
        "überrascht",
        "überzeugt",
        "verantwortlich",
        "verboten",
        "verheiratet",
        "verletzt",
        "verliebt",
        "verrückt",
        "verschieden",
        "versteckt",
        "vertraut",
        "zufrieden",
        "ausgezeichnet",
        "begeistert",
        "geboren",
        "gewohnt",
        "dringend",
        "spannend",
        "laufend",
        "entsprechend",
        "ausreichend",
        "bedeutend",
        "bestimmt",
        "gelungen",
        "geschlossen",
        "geöffnet",
        "vergangen",
    }
)

# Rare/niche capitalized nouns whose surface matches a high-frequency lowercase function word
# (e.g. "Es" = E-flat musical note, "Ich" = psychological ego, "As" = A-flat, "Des" = D-flat)
_BLOCKED_FUNC_CAPITAL_NOUNS = frozenset(
    {
        "Es",
        "Ich",
        "Du",
        "Er",
        "Wir",
        "Ihr",
        "As",
        "Des",
        "Ges",
        "Aber",
        "Und",
        "Oder",
        "Denn",
        "Weil",
        "Wenn",
        "Dass",
        "Als",
        "Wie",
        "Nicht",
        "Auch",
        "Noch",
        "Nur",
        "Doch",
        "Schon",
        "Sehr",
        "Mehr",
        "Ohne",
        "Gegen",
        "Durch",
        "Unter",
        "Über",
        "Nach",
        "Vor",
        "Bei",
        "Aus",
        "Mit",
        "Von",
        "Für",
        "Auf",
        "Bis",
        "Seit",
        "Um",
        "Zu",
        "An",
        "In",
        "Am",
        "Im",
        "Zum",
        "Zur",
        "Beim",
        "Ins",
        "Ans",
        "Vom",
        "Ja",
        "Nein",
        "Man",
        "Wer",
        "Was",
        "Wo",
        "Wann",
        "Warum",
        "Hier",
        "Dort",
        "Jetzt",
        "Dann",
        "Immer",
        "Nie",
        "Mal",
        "So",
    }
)

# Clean contraction subtitle labels
_CONTRACTION_SUBS: dict[str, str] = {
    "im": "in + dem",
    "am": "an + dem",
    "zum": "zu + dem",
    "zur": "zu + der",
    "beim": "bei + dem",
    "ins": "in + das",
    "ans": "an + das",
    "vom": "von + dem",
}

# Preferred POS priority when deduplicating same-case homographs (adv ahead of conj!)
_POS_PRIORITY: dict[str, int] = {
    "noun": 1,
    "verb": 2,
    "adj": 3,
    "article": 4,
    "pron": 5,
    "det": 6,
    "prep": 7,
    "adv": 8,
    "conj": 9,
    "num": 10,
    "contraction": 11,
    "particle": 12,
    "intj": 13,
    "postp": 14,
}

# Explicit POS overrides for ultra-common words where Wiktionary lists a secondary POS first
_PREFERRED_POS_OVERRIDE: dict[str, str] = {
    "ja": "intj",
    "nein": "intj",
    "danke": "intj",
    "hallo": "intj",
    "bitte": "adv",
    "doch": "particle",
    "mal": "adv",
    "noch": "adv",
    "so": "adv",
    "nur": "adv",
    "trotzdem": "adv",
    "deshalb": "adv",
    "darum": "adv",
    "daher": "adv",
    "also": "adv",
    "weiter": "adv",
    "viel": "det",
    "gut": "adj",
    "der": "article",
    "ein": "article",
    "kein": "det",
    "all": "det",
    "alle": "det",
    "alles": "pron",
    "dieser": "det",
    "jeder": "det",
    "mein": "det",
    "dein": "det",
    "unser": "det",
    "euer": "det",
    "was": "pron",
    "wer": "pron",
    "man": "pron",
    "es": "pron",
    "ich": "pron",
    "du": "pron",
    "er": "pron",
    "sie": "pron",
    "Sie": "pron",
    "wir": "pron",
    "sich": "pron",
    "als": "conj",
    "wie": "conj",
    "wenn": "conj",
    "weil": "conj",
    "dass": "conj",
    "aber": "conj",
    "oder": "conj",
    "und": "conj",
    "denn": "conj",
    "ob": "conj",
    "sondern": "conj",
    "obwohl": "conj",
    "bevor": "conj",
    "nachdem": "conj",
    "falls": "conj",
    "damit": "conj",
    "sodass": "conj",
    "solange": "conj",
    "sobald": "conj",
    "indem": "conj",
    "wobei": "conj",
    "in": "prep",
    "an": "prep",
    "auf": "prep",
    "mit": "prep",
    "von": "prep",
    "zu": "prep",
    "für": "prep",
    "über": "prep",
    "unter": "prep",
    "vor": "prep",
    "nach": "prep",
    "bei": "prep",
    "aus": "prep",
    "um": "prep",
    "durch": "prep",
    "gegen": "prep",
    "ohne": "prep",
    "bis": "prep",
    "seit": "prep",
    "während": "prep",
    "wegen": "prep",
    "trotz": "prep",
    "zwischen": "prep",
    "neben": "prep",
    "hinter": "prep",
    "im": "contraction",
    "am": "contraction",
    "zum": "contraction",
    "zur": "contraction",
    "beim": "contraction",
    "ins": "contraction",
    "ans": "contraction",
    "vom": "contraction",
}

# Explicit gender override for nouns with a minor secondary gender (e.g. Morgen m = morning vs n = tomorrow)
_PREFERRED_NOUN_GENDER: dict[str, str] = {
    "Morgen": "m",
    "Teil": "m",
    "Tor": "n",
    "Band": "m",
}

# Modal particles / pure interjections that are untestable on EN -> DE Production cards
UNTESTABLE_PROD_WORDS = frozenset(
    {
        "ach",
        "aha",
        "äh",
        "ähm",
        "au",
        "aua",
        "boah",
        "bravo",
        "doch",
        "eh",
        "ey",
        "gell",
        "halt",
        "he",
        "hey",
        "hm",
        "hmm",
        "huch",
        "igitt",
        "jawohl",
        "mensch",
        "na",
        "naja",
        "nanu",
        "ne",
        "nö",
        "oh",
        "oha",
        "pfui",
        "puh",
        "tja",
        "uff",
        "wow",
    }
)


def make_canonical_key(lemma: str, pos: str, disambiguator: str = "") -> str:
    """Composite canonical key preserving case, POS, and gender/separability disambiguator."""
    return f"{lemma}|{pos}|{disambiguator}"


@dataclass
class LexiconEntry:
    canonical_key: str
    lemma: str  # Case-preserved headword
    pos: str
    disambiguator: str  # m/f/n/pl for nouns; sep/insep for verbs; "" otherwise
    rank: int  # 1..5000 frequency rank
    zipf: float
    score: float
    display_word: str
    tts_word: str
    word_sub: str
    ipa: str
    glosses: list[str]
    morph: dict[str, Any] = field(default_factory=dict)
    grammar_html: str = ""
    etymology_text: str = ""
    etymology_templates: list[dict[str, Any]] = field(default_factory=list)
    make_prod: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> LexiconEntry:
        return cls(**d)


def load_leipzig_frequencies(word_files: list[tuple[Path, float]]) -> dict[str, float]:
    """Load case-preserving relative frequencies from Leipzig Corpora `*-words.txt` files."""
    combined: dict[str, float] = {}
    total_weight = sum(w for _, w in word_files)
    if total_weight <= 0:
        raise ValueError("Leipzig corpus weights must sum to a positive number")

    for path, weight in word_files:
        counts: dict[str, int] = {}
        total_tokens = 0
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                parts = line.rstrip("\n").split("\t")
                if len(parts) < 3:
                    continue
                tok = parts[1].strip()
                if not _GERMAN_WORD_RE.match(tok):
                    continue
                try:
                    cnt = int(parts[2])
                except ValueError:
                    continue
                if cnt <= 0:
                    continue
                counts[tok] = counts.get(tok, 0) + cnt
                total_tokens += cnt

        if total_tokens == 0:
            continue
        norm_w = weight / total_weight
        for tok, cnt in counts.items():
            combined[tok] = combined.get(tok, 0.0) + norm_w * (cnt / total_tokens)

    return combined


def _is_valid_learner_entry(e: WiktionaryEntry) -> bool:
    """True if this WiktionaryEntry is a clean modern German headword suitable for learners."""
    if not _GERMAN_WORD_RE.match(e.word):
        return False
    if e.is_inflection_only or e.is_archaic:
        return False

    if e.word in CORE_CONTRACTIONS and e.pos == "contraction":
        return True

    if e.pos == "noun" and e.word in _BLOCKED_FUNC_CAPITAL_NOUNS:
        return False

    if e.pos in _EXCLUDED_POS:
        if e.pos == "name" and e.word in _ALLOWED_NAMES:
            if e.word == "Europa" and e.glosses and "princess" in e.glosses[0].lower():
                return False
            return True
        return False

    if not e.glosses:
        return False

    all_t = set(e.all_sense_tags)
    strict_bad = _BAD_ALL_SENSE_TAGS - {"colloquial"}
    if all_t & strict_bad:
        return False
    if "colloquial" in all_t and zipf_frequency(e.word.lower(), "de") < 4.5:
        return False

    if all(_BAD_GLOSS_RE.match(g) for g in e.glosses):
        return False

    if e.pos == "noun":
        if not e.word[0].isupper():
            return False
        if not e.gender:
            return False
    else:
        if e.word[0].isupper() and e.word != "Sie" and e.word not in _ALLOWED_NAMES:
            return False

    return True


def _select_entries_for_surface(word: str, entries: list[WiktionaryEntry]) -> list[WiktionaryEntry]:
    """Select clean, deduplicated Wiktionary entries for an exact-case surface word."""
    valid = [e for e in entries if _is_valid_learner_entry(e)]
    if not valid:
        return []

    normalized: list[WiktionaryEntry] = []
    for e in valid:
        if e.pos == "name" and e.word in _ALLOWED_NAMES:
            morph = dict(e.morph)
            if "gender" not in morph:
                if "feminine" in e.sense_tags or e.word == "Schweiz":
                    morph["gender"] = "f"
                elif "masculine" in e.sense_tags:
                    morph["gender"] = "m"
                else:
                    morph["gender"] = "n"
                morph.setdefault("uncountable", True)
            normalized.append(
                WiktionaryEntry(
                    word=e.word,
                    pos="noun",
                    etymology_text=e.etymology_text,
                    etymology_templates=e.etymology_templates,
                    glosses=e.glosses,
                    ipa=e.ipa,
                    is_archaic=e.is_archaic,
                    is_inflection_only=e.is_inflection_only,
                    morph=morph,
                    sense_tags=e.sense_tags,
                    all_sense_tags=e.all_sense_tags,
                    head_expansion=e.head_expansion,
                )
            )
        else:
            normalized.append(e)

    # Deduplicate by (pos, disambiguator)
    by_slot: dict[tuple[str, str], WiktionaryEntry] = {}
    for e in normalized:
        slot = (e.pos, e.disambiguator)
        prev = by_slot.get(slot)
        if prev is None:
            by_slot[slot] = e
        else:
            prev_score = len(prev.glosses) + (2 if prev.etymology_text else 0) + len(prev.morph)
            cur_score = len(e.glosses) + (2 if e.etymology_text else 0) + len(e.morph)
            if cur_score > prev_score:
                by_slot[slot] = e

    deduped = list(by_slot.values())

    if word in _DUAL_POS_LOWER:
        wanted_pos = _DUAL_POS_LOWER[word]
        chosen = []
        for wp in wanted_pos:
            matches = [e for e in deduped if e.pos == wp]
            if matches:
                matches.sort(key=lambda e: (-len(e.glosses), 0 if e.etymology_text else 1, e.disambiguator))
                chosen.append(matches[0])
        if chosen:
            return chosen

    if word in _DUAL_SEP_VERBS:
        verbs = [e for e in deduped if e.pos == "verb"]
        if len(verbs) >= 2:
            verbs.sort(key=lambda e: (0 if not e.separable else 1, -len(e.glosses), e.disambiguator))
            return verbs[:2]

    if word in _MULTI_GENDER_NOUNS:
        nouns = [e for e in deduped if e.pos == "noun" and e.gender in {"m", "f", "n"}]
        nouns = [n for n in nouns if not (set(n.all_sense_tags) & {"dated", "literary", "archaic"})]
        if len(nouns) >= 2:
            # Prefer common gender first, with deterministic tie-breaking by gloss count & gender
            pref_g = _PREFERRED_NOUN_GENDER.get(word)
            nouns.sort(
                key=lambda n: (
                    0 if (pref_g and n.gender == pref_g) else 1,
                    -len(n.glosses),
                    0 if n.etymology_text else 1,
                    n.gender,
                )
            )
            return nouns

    override_pos = _PREFERRED_POS_OVERRIDE.get(word)
    if override_pos:
        matches = [e for e in deduped if e.pos == override_pos]
        if matches:
            matches.sort(key=lambda e: (-len(e.glosses), 0 if e.etymology_text else 1, e.disambiguator))
            return [matches[0]]

    # If multiple noun genders remain for a non-multi-gender noun (e.g. Morgen m vs n), pick best
    pref_g = _PREFERRED_NOUN_GENDER.get(word)
    deduped.sort(
        key=lambda e: (
            _POS_PRIORITY.get(e.pos, 99),
            0 if (pref_g and e.pos == "noun" and e.gender == pref_g) else 1,
            1 if e.morph.get("uncountable") else 0,
            1 if (set(e.all_sense_tags) & {"literary", "dated", "formal"}) else 0,
            -len(e.glosses),
            0 if e.etymology_text else 1,
        )
    )
    return [deduped[0]]


def make_lexicon_entry_from_wiki(
    e: WiktionaryEntry,
    *,
    rank: int,
    zipf: float,
    score: float,
) -> LexiconEntry:
    """Build a fully populated LexiconEntry with deterministic morphology and grammar HTML."""
    disamb = e.disambiguator
    ckey = make_canonical_key(e.word, e.pos, disamb)
    display_word, tts_word = format_display_word(e.word, e.pos, e.morph)

    word_sub = ""
    grammar_html = ""
    if e.pos == "noun":
        word_sub = format_noun_sub(e.word, e.morph)
    elif e.pos == "verb":
        grammar_html = render_verb_table_html(e.word, e.morph)
        if e.morph.get("separable") and e.morph.get("sep_prefix") and e.morph.get("sep_stem"):
            word_sub = f"{e.morph['sep_prefix']}·{e.morph['sep_stem']}"
    elif e.pos in {"adj", "adv", "det"}:
        word_sub = format_adj_sub(e.word, e.morph)
        if e.pos == "det":
            grammar_html = render_case_table_html(e.word, e.pos)
    elif e.pos in {"pron", "article"}:
        grammar_html = render_case_table_html(e.word, e.pos)
    elif e.pos == "contraction":
        word_sub = _CONTRACTION_SUBS.get(e.word, "")

    make_prod = True
    if e.pos in {"particle", "intj"} and e.word.lower() in UNTESTABLE_PROD_WORDS:
        make_prod = False

    return LexiconEntry(
        canonical_key=ckey,
        lemma=e.word,
        pos=e.pos,
        disambiguator=disamb,
        rank=rank,
        zipf=round(zipf, 3),
        score=round(score, 4),
        display_word=display_word,
        tts_word=tts_word,
        word_sub=word_sub,
        ipa=e.ipa.strip("/[] "),
        glosses=e.glosses[:5],
        morph=e.morph,
        grammar_html=grammar_html,
        etymology_text=e.etymology_text,
        etymology_templates=e.etymology_templates,
        make_prod=make_prod,
    )


def build_lexicon(
    wiki: WiktionaryIndex,
    leipzig_files: list[tuple[Path, float]],
    *,
    target_size: int = 5000,
    output_path: Path | None = None,
) -> list[LexiconEntry]:
    """Build the clean-room case-preserving top-N German lexicon."""
    leipzig_prob = load_leipzig_frequencies(leipzig_files)

    wf_top = top_n_list("de", 45_000)
    top_leipzig = sorted(leipzig_prob.items(), key=lambda x: -x[1])[:55_000]

    candidate_surfaces: set[str] = set()
    for tok, _ in top_leipzig:
        if _GERMAN_WORD_RE.match(tok):
            candidate_surfaces.add(tok)
    for w in wf_top:
        if _GERMAN_WORD_RE.match(w):
            candidate_surfaces.add(w)
            candidate_surfaces.add(w.capitalize())
    for core in CORE_CONTRACTIONS | _ALLOWED_NAMES | _MULTI_GENDER_NOUNS | _DUAL_SEP_VERBS:
        candidate_surfaces.add(core)

    standalone_cache: dict[str, list[WiktionaryEntry]] = {}
    folded_prob: dict[str, float] = {}

    def get_standalone(tok: str) -> list[WiktionaryEntry]:
        if tok not in standalone_cache:
            if tok in _FORCE_FOLD_INFLECTIONS:
                standalone_cache[tok] = []
                return []
            raw = wiki.lookup_exact(tok, include_inflections=False)
            selected = _select_entries_for_surface(tok, raw)
            # Filter out non-lexicalized participial adjective homographs
            # (e.g. "passiert" = sieved, "gestellt" = staged, "bekämpft" = combated, "übersetzt" = translated)
            if (
                len(selected) == 1
                and selected[0].pos == "adj"
                and tok.islower()
                and tok not in _TRUE_PARTICIPIAL_ADJS
            ):
                fofs = wiki.resolve_form_of_exact(tok, skip_archaic=True)
                verb_fof = [
                    m
                    for m in fofs
                    if m.pos == "verb"
                    and (set(m.tags) & {"participle", "past", "preterite", "third-person", "second-person"})
                ]
                if verb_fof:
                    standalone_cache[tok] = []
                    return []
            # Filter out rare Wiktionary gerund/agent-noun homographs that hijack high-frequency
            # capitalized plural/dative-plural nouns (e.g. Bilder -> Bild, Zahlen -> Zahl, Fällen -> Fall)
            if (
                len(selected) == 1
                and selected[0].pos == "noun"
                and tok[0].isupper()
                and tok not in _TRUE_GERUND_NOUNS
                and selected[0].glosses
                and all(_META_NOUN_GLOSS_RE.match(g.strip()) for g in selected[0].glosses)
            ):
                fofs = wiki.resolve_form_of_exact(tok, skip_archaic=True)
                noun_fof = [
                    m
                    for m in fofs
                    if m.pos in {"noun", "adj"} and m.lemma != tok and m.lemma[0].isupper()
                ]
                if noun_fof:
                    standalone_cache[tok] = []
                    return []
            standalone_cache[tok] = selected
        return standalone_cache[tok]

    # Pass 1: Fold inflected forms case-sensitively into their modern base lemmas
    for tok, prob in leipzig_prob.items():
        if not _GERMAN_WORD_RE.match(tok):
            continue

        # Explicit closed-class inflection folding (einen -> ein, einer -> ein, war -> sein, etc.)
        if tok in _FORCE_FOLD_INFLECTIONS:
            tgt = _FORCE_FOLD_INFLECTIONS[tok]
            folded_prob[tgt] = folded_prob.get(tgt, 0.0) + prob
            continue

        entries = get_standalone(tok)
        if entries:
            folded_prob[tok] = folded_prob.get(tok, 0.0) + prob
            continue

        # Not a standalone lemma -> try case-sensitive form_of folding!
        fofs = wiki.resolve_form_of_exact(tok, skip_archaic=True)
        valid_targets: list[str] = []
        for m in fofs:
            if tok[0].isupper() and not m.lemma[0].isupper():
                continue
            if not tok[0].isupper() and m.lemma[0].isupper():
                continue
            if get_standalone(m.lemma):
                if m.lemma not in valid_targets:
                    valid_targets.append(m.lemma)

        if len(valid_targets) == 1:
            tgt = valid_targets[0]
            folded_prob[tgt] = folded_prob.get(tgt, 0.0) + prob
        elif len(valid_targets) > 1:
            weights = [max(1e-9, 10 ** (zipf_frequency(t.lower(), "de") - 9)) for t in valid_targets]
            wsum = sum(weights)
            for tgt, w in zip(valid_targets, weights):
                folded_prob[tgt] = folded_prob.get(tgt, 0.0) + prob * (w / wsum)

    # Ensure all candidate surfaces are resolved into standalone_cache before Pass 2/3
    for tok in list(candidate_surfaces):
        get_standalone(tok)

    # Pass 2: Sentence-initial capitalization correction for capitalized nouns colliding with lowercase words
    # (including lowercase verb/pronoun inflections like habe/muss/soll/würde/einer/andere!)
    corrected_prob: dict[str, float] = {}
    for tok in list(candidate_surfaces | set(folded_prob.keys())):
        entries = get_standalone(tok)
        if not entries:
            continue
        p = folded_prob.get(tok, 0.0)
        if tok[0].isupper() and tok != "Sie":
            low = tok.lower()
            p_low = leipzig_prob.get(low, 0.0)
            if p_low > 0:
                low_entries = get_standalone(low)
                is_low_func = any(
                    e.pos in {"pron", "article", "det", "conj", "prep", "adv", "particle", "contraction", "intj"}
                    for e in low_entries
                ) or (low in _FORCE_FOLD_INFLECTIONS)
                discount = 0.25 if is_low_func else 0.10
                p = max(0.0, p - discount * p_low)
        corrected_prob[tok] = p

    # Pass 3: Score every valid standalone entry combining wordfreq + Leipzig
    scored_items: list[tuple[float, float, WiktionaryEntry]] = []
    seen_canonical: set[str] = set()

    for tok, entries in list(standalone_cache.items()):
        if not entries:
            continue
        wf_z = zipf_frequency(tok.lower(), "de")
        if wf_z < 2.2 and tok not in _ALLOWED_NAMES:
            continue

        p_self = corrected_prob.get(tok, 0.0)
        other_case = tok.lower() if tok[0].isupper() else tok.capitalize()
        # Use raw Leipzig probability of the opposite case (even if it's an inflection like habe/muss/soll/würde!)
        # so capitalized nouns never inherit 100% of a high-frequency lowercase verb/function-word's wordfreq!
        if tok[0].isupper() and tok != "Sie":
            p_other = leipzig_prob.get(other_case, 0.0)
        else:
            p_other = corrected_prob.get(other_case, 0.0) if get_standalone(other_case) else 0.0

        if p_self > 0 and p_other > 0:
            case_share = p_self / (p_self + p_other)
            wf_z_adj = wf_z + math.log10(max(0.02, case_share))
        elif p_self == 0 and p_other > 0:
            wf_z_adj = wf_z - 2.0
        else:
            wf_z_adj = wf_z

        leip_z = (math.log10(p_self) + 9.0) if p_self > 0 else max(1.0, wf_z_adj - 1.2)
        base_score = 0.55 * wf_z_adj + 0.45 * leip_z

        if tok in CORE_CONTRACTIONS:
            base_score += 0.15

        for idx, e in enumerate(entries):
            ckey = make_canonical_key(e.word, e.pos, e.disambiguator)
            if ckey in seen_canonical:
                continue
            seen_canonical.add(ckey)
            item_score = base_score - (0.35 * idx)
            scored_items.append((item_score, wf_z, e))

    scored_items.sort(key=lambda x: (-x[0], -x[1], x[2].word, x[2].pos, x[2].disambiguator))

    top_entries: list[LexiconEntry] = []
    for rank, (score, wf_z, e) in enumerate(scored_items[:target_size], start=1):
        top_entries.append(make_lexicon_entry_from_wiki(e, rank=rank, zipf=wf_z, score=score))

    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = output_path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps([x.to_dict() for x in top_entries], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp.replace(output_path)

    return top_entries
