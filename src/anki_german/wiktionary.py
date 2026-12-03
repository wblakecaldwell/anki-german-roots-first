"""Download, index, and query Kaikki.org's English-Wiktionary German JSONL extract (v2 morphology index)."""

from __future__ import annotations

from dataclasses import dataclass, field
import gzip
import html
import json
from pathlib import Path
import re
import sqlite3
from typing import Any

KAIKKI_GERMAN_URL = (
    "https://kaikki.org/dictionary/German/kaikki.org-dictionary-German.jsonl.gz"
)

_NON_LEMMA_POS = frozenset(
    {"prefix", "suffix", "affix", "interfix", "infix", "circumfix", "character", "punct", "symbol"}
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
        "Northern-Germany",
        "Southern-Germany",
        "Berlin",
        "Bavaria",
        "colloquial",
        "casual",
        "fast",
        "humorous",
        "nonstandard",
        "rare",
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
        "de-adv",
        "de-proper noun",
        "de-pron",
        "de-det",
        "de-prep",
        "de-conj",
        "de-num",
        "de-intj",
        "de-part",
    }
)
_META_GLOSS_RE = re.compile(
    r"^(?:agent noun of|gerund of|verbal noun of|inflection of|plural of|"
    r"feminine of|male equivalent of|female equivalent of|diminutive of|"
    r"alternative form of|alternative spelling of|comparative degree of|"
    r"superlative degree of|past participle of|present participle of|"
    r"first-person|second-person|third-person|obsolete form of|archaic form of|"
    r"dated form of|misspelling of|clipping of|abbreviation of|initialism of)\b",
    re.IGNORECASE,
)
_NOUN_GENDER_EXP_RE = re.compile(r"\s+(m|f|n|pl)\b")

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

    if pos == "contraction" or word in CORE_CONTRACTIONS:
        for ht in hts:
            if ht.get("name") == "head" and (ht.get("args") or {}).get("2") == "contraction":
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
            if h2 in {"comparative adverb", "superlative adverb"} and senses:
                if any("form-of" not in (s.get("tags") or []) for s in senses):
                    continue
            if h2 in _INFLECTION_HEAD_2:
                return True
            if h2 and " form" in h2:
                return True

    if has_lemma_template:
        return False

    if senses and all("form-of" in (s.get("tags") or []) for s in senses):
        return True

    return False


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


def _extract_ipa(sounds: list[dict[str, Any]]) -> str:
    """Prefer Standard/Germany phonemic IPA, excluding Austria/Switzerland/dated variants."""
    candidates: list[tuple[int, str]] = []
    for snd in sounds:
        ipa = (snd.get("ipa") or "").strip()
        if not ipa:
            continue
        tags = set(snd.get("tags") or [])
        raw_tags = set(snd.get("raw_tags") or [])
        all_t = tags | raw_tags
        if all_t & _BAD_IPA_TAGS:
            continue
        if any(
            bad in rt.lower()
            for rt in raw_tags
            for bad in ("austria", "switzer", "swiss", "dated", "archaic", "regional", "colloquial", "dialect")
        ):
            continue
        # Skip partial/ending-only IPA fragments like "[-t͡sən]"
        if ipa.startswith("[-") or ipa.startswith("/-"):
            continue
        is_phonemic = ipa.startswith("/") and ipa.endswith("/")
        has_standard = bool(all_t & {"Standard", "Germany", "standard"})
        is_untagged = not all_t
        score = 0
        if has_standard and is_phonemic:
            score = 0
        elif is_untagged and is_phonemic:
            score = 1
        elif is_phonemic:
            score = 2
        elif has_standard:
            score = 3
        elif is_untagged:
            score = 4
        else:
            score = 5
        candidates.append((score, ipa))

    if candidates:
        candidates.sort(key=lambda x: x[0])
        return candidates[0][1]

    # Fallback: any full IPA if everything was regionally tagged
    for snd in sounds:
        ipa = (snd.get("ipa") or "").strip()
        if ipa and not ipa.startswith("[-") and not ipa.startswith("/-"):
            return ipa
    return ""


def _extract_glosses(senses: list[dict[str, Any]]) -> list[str]:
    """Extract learner-friendly glosses, skipping meta/form-of glosses when real glosses exist."""
    real_glosses: list[str] = []
    fallback_glosses: list[str] = []

    for s in senses:
        tags = set(s.get("tags") or [])
        if tags & _ARCHAIC_TAGS:
            continue
        raw_glosses = s.get("glosses") or []
        if not raw_glosses:
            continue
        # Kaikki nests sub-glosses as [parent, child]; prefer the most specific leaf gloss
        g = raw_glosses[-1].strip()
        if not g:
            continue
        if _META_GLOSS_RE.match(g):
            # Extract real gloss after ";" or ":" if present (e.g. "gerund of essen; eating")
            if ";" in g:
                after = g.split(";", 1)[1].strip()
                if after and not _META_GLOSS_RE.match(after) and after not in real_glosses:
                    real_glosses.append(after)
                    continue
            elif ":" in g:
                after = g.split(":", 1)[1].strip()
                if after and not _META_GLOSS_RE.match(after) and after not in real_glosses:
                    real_glosses.append(after)
                    continue
            if g not in fallback_glosses:
                fallback_glosses.append(g)
        else:
            if g not in real_glosses:
                real_glosses.append(g)
        if len(real_glosses) >= 6:
            break

    if real_glosses:
        return real_glosses[:5]

    # If all non-archaic senses were empty, check all senses
    if not fallback_glosses:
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
) -> dict[str, Any]:
    morph: dict[str, Any] = {}
    exp = ""
    ht_arg1 = ""
    for ht in hts:
        if ht.get("name") == "de-noun":
            exp = ht.get("expansion") or ""
            ht_arg1 = str((ht.get("args") or {}).get("1") or "")
            break
    if not exp and hts:
        exp = hts[0].get("expansion") or ""

    all_s_tags: set[str] = set()
    for s in senses:
        all_s_tags.update(s.get("tags") or [])

    # Gender detection
    gender = ""
    # Check expansion right after headword (e.g. "Haus n (...)", "Eltern pl (...)")
    after_word = exp[len(word) :] if exp.startswith(word) else exp
    m_g = _NOUN_GENDER_EXP_RE.match(after_word)
    if m_g:
        gender = m_g.group(1)
    if not gender:
        if "plural-only" in all_s_tags or "plural only" in exp.lower():
            gender = "pl"
        elif "masculine" in all_s_tags:
            gender = "m"
        elif "feminine" in all_s_tags:
            gender = "f"
        elif "neuter" in all_s_tags:
            gender = "n"

    is_pluralia_tantum = (
        gender == "pl" or "plural-only" in all_s_tags or "plural only" in exp.lower()
    )
    is_uncountable = (
        "no-plural" in all_s_tags
        or "no plural" in exp.lower()
        or ("uncountable" in all_s_tags and "countable" not in all_s_tags)
    )
    is_adjectival = "adjectival" in all_s_tags or "(adjectival" in exp.lower()
    is_weak_masc = gender == "m" and (
        "weak" in all_s_tags
        or "(weak," in exp.lower()
        or "(weak)" in exp.lower()
        or ".weak" in ht_arg1.lower()
    )

    genitive = ""
    plural = ""
    definite_nom = ""
    definite_pl = ""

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

        if not genitive and tset == {"genitive"}:
            genitive = form_str
        elif not plural and tset == {"plural"}:
            plural = form_str
        elif not definite_nom and tset == {"definite", "nominative"}:
            definite_nom = form_str
        elif not definite_pl and tset == {"definite", "plural"}:
            definite_pl = form_str

    # Secondary pass on declension table rows if summary forms missing
    if not genitive or (not plural and not is_uncountable and not is_pluralia_tantum):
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
            if not genitive and "genitive" in tset and "singular" in tset and "plural" not in tset:
                genitive = form_str
            if (
                not plural
                and not is_uncountable
                and not is_pluralia_tantum
                and "nominative" in tset
                and "plural" in tset
                and "definite" in tset
            ):
                plural = form_str

    # Clean up definite plural if it has leading "die "
    if plural.startswith("die "):
        plural = plural[4:].strip()
    if definite_pl.startswith("die "):
        definite_pl = definite_pl[4:].strip()

    morph["gender"] = gender
    if genitive:
        morph["genitive"] = genitive
    if plural and not is_pluralia_tantum and not is_uncountable:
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


def _extract_verb_morph(
    word: str,
    hts: list[dict[str, Any]],
    forms: list[dict[str, Any]],
    senses: list[dict[str, Any]],
) -> dict[str, Any]:
    morph: dict[str, Any] = {}
    ht_arg1 = ""
    for ht in hts:
        if ht.get("name") == "de-verb":
            ht_arg1 = str((ht.get("args") or {}).get("1") or "")
            break

    # Separability: check "." BEFORE any "<" conjugation spec (e.g. "auf.machen", "über.setzen<sein,haben>")
    head_spec = ht_arg1.split("<", 1)[0].strip() if ht_arg1 else ""
    # Some de-verb templates wrap multiple specs in ((...)); inspect first spec
    if head_spec.startswith("(("):
        head_spec = head_spec.lstrip("(").split(",", 1)[0].split("<", 1)[0].strip()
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
    preterite_3s = ""
    preterite_head = ""
    participle = ""
    auxiliaries: list[str] = []

    for fm in forms:
        form_str = (fm.get("form") or "").strip()
        if not form_str or form_str in {"-", "—", "no-table-tags"}:
            continue
        tags = fm.get("tags") or []
        tset = set(tags)
        if "table-tags" in tset or "inflection-template" in tset:
            continue
        if "subordinate-clause" in tset or "subjunctive" in tset or "imperative" in tset:
            continue
        if "multiword-construction" in tset or "infinitive" in tset:
            continue
        if _is_bad_form(fm):
            continue

        # Auxiliaries
        if tset == {"auxiliary"} and form_str in {"haben", "sein"}:
            if form_str not in auxiliaries:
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

        # Indicative present 6 forms
        if "indicative" in tset and "present" in tset:
            if "singular" in tset:
                if "first-person" in tset and "ich" not in present:
                    present["ich"] = form_str
                elif "second-person" in tset and "du" not in present:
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

        # Indicative preterite 3sg (or 1sg)
        if (
            not preterite_3s
            and "indicative" in tset
            and "preterite" in tset
            and "singular" in tset
            and ("third-person" in tset or "first-person" in tset)
        ):
            preterite_3s = form_str

    # Fallback check: if present["er"] has a space like "macht auf" and word starts with prefix+stem, verify separable
    if not separable and "er" in present and " " in present["er"]:
        tokens = present["er"].split()
        if len(tokens) == 2 and word.lower().startswith(tokens[1].lower()) and len(tokens[1]) >= 2:
            separable = True
            sep_prefix = tokens[1]
            sep_stem = word[len(sep_prefix) :]

    # Check if inherently reflexive (all non-archaic senses tagged reflexive)
    active_senses = [s for s in senses if not (set(s.get("tags") or []) & _ARCHAIC_TAGS)]
    is_reflexive = bool(active_senses) and all(
        "reflexive" in (s.get("tags") or []) for s in active_senses
    )

    morph["separable"] = separable
    if separable:
        morph["sep_prefix"] = sep_prefix
        morph["sep_stem"] = sep_stem
    if present:
        morph["present"] = present
    pret = preterite_3s or preterite_head
    if pret:
        morph["preterite"] = pret
    if participle:
        morph["participle"] = participle
    if auxiliaries:
        morph["auxiliaries"] = auxiliaries
    if is_reflexive:
        morph["reflexive"] = True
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
    if comp:
        morph["comparative"] = comp
    if sup:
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
            head_expansion TEXT NOT NULL DEFAULT ''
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

            all_archaic = bool(senses)
            union_tags: set[str] = set()
            intersect_tags: set[str] | None = None
            seen_fof: set[tuple[str, str]] = set()

            for s in senses:
                stags = set(s.get("tags") or [])
                union_tags.update(stags)
                if intersect_tags is None:
                    intersect_tags = set(stags)
                else:
                    intersect_tags &= stags
                if not (stags & _ARCHAIC_TAGS):
                    all_archaic = False

                is_bad_fof = bool(stags & (_ARCHAIC_TAGS | {"dialectal", "regional", "nonstandard", "rare"}))
                for fof in s.get("form_of") or []:
                    target = (fof.get("word") or "").strip()
                    if target and target != word:
                        key = (target, pos)
                        if key not in seen_fof:
                            seen_fof.add(key)
                            form_batch.append(
                                (
                                    word,
                                    word.lower(),
                                    target,
                                    pos,
                                    json.dumps(sorted(stags), ensure_ascii=False),
                                    1 if is_bad_fof else 0,
                                )
                            )

            if len(form_batch) >= 20_000:
                con.executemany(
                    "INSERT INTO form_of (form_exact, form_lower, lemma, pos, tags, is_archaic_or_dialectal) VALUES (?, ?, ?, ?, ?, ?)",
                    form_batch,
                )
                inserted_forms += len(form_batch)
                form_batch.clear()

            # Skip pure inflection rows that carry no etymology (already indexed in form_of),
            # EXCEPT store them with is_inflection_only=1 if they have etymology or are short common words
            if is_inflection_only and not etym_text and not templates:
                continue

            glosses = _extract_glosses(senses)
            ipa = _extract_ipa(obj.get("sounds") or [])
            head_expansion = (hts[0].get("expansion") or "") if hts else ""

            morph: dict[str, Any] = {}
            if not is_inflection_only:
                if pos == "noun":
                    morph = _extract_noun_morph(word, hts, forms, senses)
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
                )
            )
            if len(entry_batch) >= 10_000:
                con.executemany(
                    """
                    INSERT INTO entries (
                        word, word_lower, pos, etymology_text, etymology_templates,
                        glosses, ipa, is_archaic, is_inflection_only, morph_json,
                        sense_tags, all_sense_tags, head_expansion
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                sense_tags, all_sense_tags, head_expansion
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
    con.commit()
    con.close()

    tmp_dst.replace(dst)
    return inserted_entries, inserted_forms


class WiktionaryIndex:
    """Fast read-only lookup over the local Kaikki German v2 morphology SQLite index."""

    _SELECT_COLS = (
        "word, pos, etymology_text, etymology_templates, glosses, ipa, "
        "is_archaic, is_inflection_only, morph_json, sense_tags, all_sense_tags, head_expansion"
    )

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self._con = sqlite3.connect(
            f"file:{self.db_path}?mode=ro", uri=True, check_same_thread=False
        )

    def close(self) -> None:
        self._con.close()

    def __enter__(self) -> WiktionaryIndex:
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
        )

    def lookup_exact(self, word: str, *, include_inflections: bool = False) -> list[WiktionaryEntry]:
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

    def lookup(self, word: str, *, include_inflections: bool = False) -> list[WiktionaryEntry]:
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

    def resolve_form_of_exact(self, word: str, *, skip_archaic: bool = True) -> list[FormOfMapping]:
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
        """True if Wiktionary has at least one modern, non-affix, non-inflection entry for `word`."""
        entries = self.lookup_exact(word, include_inflections=False)
        if not entries:
            entries = self.lookup(word, include_inflections=False)
        for e in entries:
            if e.pos in _NON_LEMMA_POS or e.is_archaic or e.is_inflection_only:
                continue
            all_t = set(e.all_sense_tags)
            if all_t & {"archaic", "obsolete", "dated", "historical", "dialectal", "rare", "misspelling"}:
                continue
            return True
        return False


# Deterministic mini case tables for core German pronouns and articles
_CASE_TABLES: dict[tuple[str, str], tuple[list[tuple[str, str]], str]] = {
    ("ich", "pron"): ([("Nom", "ich"), ("Akk", "mich"), ("Dat", "mir"), ("Gen", "meiner")], "1st sg. personal pronoun"),
    ("du", "pron"): ([("Nom", "du"), ("Akk", "dich"), ("Dat", "dir"), ("Gen", "deiner")], "2nd sg. informal pronoun"),
    ("er", "pron"): ([("Nom", "er"), ("Akk", "ihn"), ("Dat", "ihm"), ("Gen", "seiner")], "3rd sg. masc. pronoun"),
    ("sie", "pron"): (
        [("Nom", "sie (she / they)"), ("Akk", "sie"), ("Dat", "ihr / ihnen"), ("Gen", "ihrer")],
        "3rd sg. fem. / 3rd pl. pronoun",
    ),
    ("Sie", "pron"): ([("Nom", "Sie"), ("Akk", "Sie"), ("Dat", "Ihnen"), ("Gen", "Ihrer")], "Formal 'you' (sg. & pl.)"),
    ("es", "pron"): ([("Nom", "es"), ("Akk", "es"), ("Dat", "ihm"), ("Gen", "seiner")], "3rd sg. neut. pronoun"),
    ("wir", "pron"): ([("Nom", "wir"), ("Akk", "uns"), ("Dat", "uns"), ("Gen", "unser")], "1st pl. personal pronoun"),
    ("ihr", "pron"): ([("Nom", "ihr"), ("Akk", "euch"), ("Dat", "euch"), ("Gen", "euer")], "2nd pl. informal pronoun"),
    ("man", "pron"): ([("Nom", "man"), ("Akk", "einen"), ("Dat", "einem"), ("Gen", "—")], "Indefinite pronoun ('one')"),
    ("wer", "pron"): ([("Nom", "wer"), ("Akk", "wen"), ("Dat", "wem"), ("Gen", "wessen")], "Interrogative ('who')"),
    ("der", "article"): (
        [("Nom", "der / die / das / die"), ("Akk", "den / die / das / die"), ("Dat", "dem / der / dem / den"), ("Gen", "des / der / des / der")],
        "Definite article (m / f / n / pl)",
    ),
    ("ein", "article"): (
        [("Nom", "ein / eine / ein"), ("Akk", "einen / eine / ein"), ("Dat", "einem / einer / einem"), ("Gen", "eines / einer / eines")],
        "Indefinite article (m / f / n)",
    ),
    ("kein", "det"): (
        [("Nom", "kein / keine / kein / keine"), ("Akk", "keinen / keine / kein / keine"), ("Dat", "keinem / keiner / keinem / keinen"), ("Gen", "keines / keiner / keines / keiner")],
        "Negative article (m / f / n / pl)",
    ),
    ("kein", "pron"): (
        [("Nom", "kein / keine / kein / keine"), ("Akk", "keinen / keine / kein / keine"), ("Dat", "keinem / keiner / keinem / keinen"), ("Gen", "keines / keiner / keines / keiner")],
        "Negative article (m / f / n / pl)",
    ),
}

_AUX_3SG = {"haben": "hat", "sein": "ist"}


def render_verb_table_html(lemma: str, morph: dict[str, Any]) -> str:
    """Deterministically render a German verb's conjugation table into .conj-table HTML."""
    present: dict[str, str] = morph.get("present") or {}
    pret = morph.get("preterite") or ""
    part = morph.get("participle") or ""
    auxs: list[str] = morph.get("auxiliaries") or []
    separable = bool(morph.get("separable", False))
    sep_prefix = morph.get("sep_prefix") or ""
    sep_stem = morph.get("sep_stem") or ""

    rows_spec = [
        ("ich", present.get("ich", "")),
        ("wir", present.get("wir", "")),
        ("du", present.get("du", "")),
        ("ihr", present.get("ihr", "")),
        ("er/sie/es", present.get("er", "")),
        ("sie/Sie", present.get("sie", "")),
    ]
    rows_html = []
    for pron, form in rows_spec:
        if form:
            rows_html.append(
                f'<tr><td class="pronoun">{html.escape(pron)}</td>'
                f'<td class="form">{html.escape(form)}</td></tr>'
            )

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
        extras.append(f"trennbar: {html.escape(sep_prefix)}·{html.escape(sep_stem)}")

    parts: list[str] = []
    if rows_html:
        parts.append(f'<table class="conj-table"><tbody>{"".join(rows_html)}</tbody></table>')
    if extras:
        parts.append(f'<div class="conj-extra">{" &middot; ".join(extras)}</div>')
    return "".join(parts)


def render_case_table_html(word: str, pos: str) -> str:
    """Render deterministic mini case tables keyed strictly on (word, pos)."""
    spec = _CASE_TABLES.get((word, pos))
    if spec is None:
        return ""
    rows, note = spec
    rows_html = "".join(
        f'<tr><td class="pronoun">{html.escape(case)}</td>'
        f'<td class="form">{html.escape(forms)}</td></tr>'
        for case, forms in rows
    )
    return (
        f'<table class="conj-table"><tbody>{rows_html}</tbody></table>'
        f'<div class="conj-extra">{html.escape(note)}</div>'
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
        return " · ".join(parts)

    if is_uncount:
        if gen and gender in {"m", "n"}:
            parts.append(f"gen. des {gen}")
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
    # Always show irregular or umlauted comparisons, plus key high-frequency words
    is_regular = comp == f"{lemma}er" and (
        sup in {f"am {lemma}sten", f"am {lemma}esten", f"{lemma}sten", f"{lemma}esten"}
    )
    if is_regular and lemma not in {"viel", "gut", "gern", "hoch", "nah", "groß", "alt", "jung", "lang", "kurz", "oft", "bald"}:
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
        g = morph.get("gender") or ""
        art = {"m": "der", "f": "die", "n": "das", "pl": "die"}.get(g, "")
        if art:
            return f"{art} {lemma}", f"{art} {lemma}."
        return lemma, f"{lemma}."
    if pos == "verb" and morph.get("reflexive") and not lemma.startswith("sich "):
        return f"sich {lemma}", f"sich {lemma}."
    return lemma, f"{lemma}."
