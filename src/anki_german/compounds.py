"""Extract German compound/derivation parts from Wiktionary v2 for a clean-room lexicon."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re
from typing import Any, Literal

from wordfreq import zipf_frequency

from anki_german.vocab import LexiconEntry, _select_entries_for_surface, make_canonical_key
from anki_german.wiktionary import WiktionaryEntry, WiktionaryIndex

# Common German linking letters (Fugenlaute)
_LINKING_ELEMENTS = frozenset({"-s-", "-es-", "-n-", "-en-", "-er-", "-e-", "-ns-", "-ens-"})

# Wiktionary inline template modifiers like "ge-<pos:expressing the terminative aspect>"
_INLINE_MODIFIER_RE = re.compile(r"<[^>]+>")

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
    }
)

# Function-word POS whose etymological parts are explained in Story only (never pulled ahead as prerequisites)
OPAQUE_FUNCTION_POS = frozenset(
    {"adv", "conj", "prep", "pron", "particle", "intj", "article", "det", "contraction", "num"}
)

# Historical opaque fossil roots in suffix/derivation templates (keep in Story only, never promote/synthesize)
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

# Historical fossil roots whose standalone modern meaning has diverged or become archaic even in compounds
# (e.g. Feuerwehr -> das Wehr "river dam/weir", Hauptstadt -> das Haupt "archaic head/chief")
_COMPOUND_FOSSIL_ROOTS = frozenset({"Wehr", "Haupt"})

# Target Wiktionary etymology templates (deliberately excludes univerbation/univ for prerequisite ordering!)
_PREREQ_TEMPLATES = frozenset(
    {
        "compound",
        "com",
        "affix",
        "af",
        "prefix",
        "pre",
        "suffix",
        "suf",
        "confix",
        "con",
    }
)

# Minimum wordfreq Zipf frequency (~top 15k modern German) to promote or synthesize a root
MIN_ROOT_ZIPF = 3.0

PartStatus = Literal["ahead", "behind", "missing", "skipped_low_freq", "skipped_opaque", "archaic_or_bound"]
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

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> PartCheck:
        return cls(**d)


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
        return [p for p in self.lexical_parts if p.status in {"ahead", "behind", "missing"} and p.canonical_key]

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


def _clean_template_arg(val: str) -> str:
    cleaned = _INLINE_MODIFIER_RE.sub("", val).strip()
    cleaned = cleaned.replace("[[", "").replace("]]", "")
    # Handle wiki piped links like "fahren|fährt"
    if "|" in cleaned:
        cleaned = cleaned.split("|", 1)[0]
    return cleaned.strip()


def _is_standalone_prefix(
    token: str,
    lex_by_exact: dict[str, list[LexiconEntry]],
    wiki: WiktionaryIndex,
) -> bool:
    if len(token) < 2:
        return False
    low = token.lower()
    if low in _BOUND_PREFIXES:
        return False
    if token in lex_by_exact or low in lex_by_exact:
        return True
    return wiki.is_modern_standalone_word(low) or wiki.is_modern_standalone_word(token)


def _extract_from_template(
    word_lemma: str,
    tmpl: dict[str, Any],
    lex_by_exact: dict[str, list[LexiconEntry]],
    wiki: WiktionaryIndex,
) -> tuple[list[str], list[str], list[str]] | None:
    """Extract (lexical_parts, bound_affixes, linking) from a single modern German template."""
    name = tmpl.get("name", "")
    args = tmpl.get("args") or {}
    if args.get("1") != "de":
        return None

    raw_items: list[str] = []
    idx = 2
    while str(idx) in args:
        val = _clean_template_arg(str(args[str(idx)] or ""))
        if val:
            raw_items.append(val)
        idx += 1

    if len(raw_items) < 2:
        return None

    lexical: list[str] = []
    affixes: list[str] = []
    linking: list[str] = []

    for i, item in enumerate(raw_items):
        if (
            item in _LINKING_ELEMENTS
            or (item.startswith("-") and item.endswith("-") and len(item) <= 5)
            or (0 < i < len(raw_items) - 1 and item.lower() in {"s", "es", "n", "en", "er", "e", "ns", "ens"})
        ):
            linking.append(item)
            continue

        if name in {"prefix", "pre"} and i == 0:
            bare = item.rstrip("-")
            if _is_standalone_prefix(bare, lex_by_exact, wiki):
                lexical.append(bare)
            else:
                affixes.append(bare + "-")
            continue

        if name in {"suffix", "suf"} and i == len(raw_items) - 1:
            affixes.append("-" + item.lstrip("-"))
            continue

        if name in {"confix", "con"}:
            if i == 0:
                bare = item.rstrip("-")
                if _is_standalone_prefix(bare, lex_by_exact, wiki):
                    lexical.append(bare)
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
                lexical.append(bare)
            else:
                affixes.append(item)
        else:
            if item.lower() in _BOUND_PREFIXES and i == 0:
                affixes.append(item + "-")
            else:
                lexical.append(item)

    lexical = [p for p in lexical if p != word_lemma and p.lower() != word_lemma.lower()]
    if not lexical:
        return None
    return lexical, affixes, linking


def _normalize_adjectival_noun_part(
    part: str,
    lex_by_exact: dict[str, list[LexiconEntry]],
    wiki: WiktionaryIndex,
) -> str:
    """Normalize adjectival-noun parts like 'Kranker' -> 'krank', 'Deutscher' -> 'deutsch' when the adj exists."""
    if not part or not part[0].isupper():
        return part
    candidates: list[str] = []
    if part.endswith("er") and len(part) > 4:
        candidates.append(part[:-2].lower())
    if part.endswith("e") and len(part) > 3:
        candidates.append(part[:-1].lower())
    if part.endswith("es") and len(part) > 4:
        candidates.append(part[:-2].lower())

    # Check if part itself is an adjectival noun in Wiktionary
    part_entries = wiki.lookup_exact(part, include_inflections=False)
    is_adj_noun = any(e.morph.get("adjectival") for e in part_entries)
    if not is_adj_noun:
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
) -> tuple[LexiconEntry | None, str]:
    """Resolve a template part to a lexicon entry preserving case (never collapsing case pairs blindly)."""
    # 1. Normalize adjectival noun (Kranker -> krank) first
    norm_part = _normalize_adjectival_noun_part(part, lex_by_exact, wiki)

    # 2. Exact-case match in lexicon
    hits = lex_by_exact.get(norm_part)
    if hits:
        return min(hits, key=lambda x: x.rank), norm_part

    # 3. Try case-sensitive form_of resolution (e.g. 'genannt' -> 'nennen', 'Kinder' -> 'Kind')
    for cand in wiki.resolve_form_of(norm_part, case_sensitive=True):
        c_hits = lex_by_exact.get(cand)
        if c_hits:
            return min(c_hits, key=lambda x: x.rank), cand

    # 4. If lowercase prefix token wasn't found exact-case (e.g. "haus-" -> "haus"), check capitalized noun
    # ONLY when the lowercase token is not itself a standalone Wiktionary verb/adj/adv
    # (prevents wrong-POS case flips like graben -> Graben, strafen -> Strafen, werken -> Werken).
    if norm_part.islower():
        low_entries = wiki.lookup_exact(norm_part, include_inflections=False)
        has_low_lemma = any(e.pos in {"verb", "adj", "adv"} for e in low_entries)
        if not has_low_lemma:
            cap = norm_part.capitalize()
            cap_hits = lex_by_exact.get(cap)
            if cap_hits:
                return min(cap_hits, key=lambda x: x.rank), cap

    return None, norm_part


def _resolve_missing_wiki_entry(part: str, wiki: WiktionaryIndex) -> WiktionaryEntry | None:
    """Resolve a modern standalone WiktionaryEntry for a part not in the 5,000-word lexicon.

    Preserves exact case (never capitalizing lowercase prefixes/stems into unrelated nouns
    such as ober -> Ober, trachten -> Trachten, letzt -> Letzt, or vize -> Vize).
    """
    raw = wiki.lookup_exact(part, include_inflections=False)
    sel = _select_entries_for_surface(part, raw)
    if sel:
        return sel[0]
    # Try case-sensitive form_of -> base lemma
    for base in wiki.resolve_form_of(part, case_sensitive=True):
        raw = wiki.lookup_exact(base, include_inflections=False)
        sel = _select_entries_for_surface(base, raw)
        if sel:
            return sel[0]
    return None


def analyze_lexicon(
    lexicon: list[LexiconEntry],
    wiki: WiktionaryIndex,
) -> list[WordAnalysis]:
    """Analyze every LexiconEntry for compound/derivation prerequisites using composite canonical keys."""
    lex_by_exact: dict[str, list[LexiconEntry]] = {}
    for entry in lexicon:
        lex_by_exact.setdefault(entry.lemma, []).append(entry)

    results: list[WordAnalysis] = []

    for entry in lexicon:
        # Function words (adv, conj, prep, pron, particle, intj, article, det, contraction):
        # never pull/synthesize their etymological fossils ahead! Still keep etymology_text for Story.
        if entry.pos in OPAQUE_FUNCTION_POS:
            results.append(
                WordAnalysis(
                    canonical_key=entry.canonical_key,
                    lemma=entry.lemma,
                    pos=entry.pos,
                    disambiguator=entry.disambiguator,
                    rank=entry.rank,
                    kind="simple",
                    etymology_text=entry.etymology_text,
                    prereq_blocked_reason=f"function_pos:{entry.pos}",
                )
            )
            continue

        chosen_parts: tuple[list[str], list[str], list[str]] | None = None
        chosen_tname = ""

        for tmpl in entry.etymology_templates:
            tname = tmpl.get("name", "")
            if tname not in _PREREQ_TEMPLATES:
                continue
            extracted = _extract_from_template(entry.lemma, tmpl, lex_by_exact, wiki)
            if extracted is None:
                continue
            lex_parts, aff, lnk = extracted
            if chosen_parts is None or (len(lex_parts) >= 2 and len(chosen_parts[0]) < 2):
                chosen_parts = (lex_parts, aff, lnk)
                chosen_tname = tname
            if len(chosen_parts[0]) >= 2:
                break

        part_checks: list[PartCheck] = []
        affixes: list[str] = []
        linking: list[str] = []
        kind: WordKind = "simple"

        if chosen_parts is not None:
            lex_parts, affixes, linking = chosen_parts
            kind = "compound" if len(lex_parts) >= 2 else "derivation"

            is_suffix_deriv = chosen_tname in {"suffix", "suf"} or (
                kind == "derivation" and any(a.startswith("-") for a in affixes)
            )

            seen_pkeys: set[str] = set()
            for raw_part in lex_parts:
                match, resolved = _resolve_part_in_lexicon(raw_part, lex_by_exact, wiki)
                part_z = zipf_frequency(resolved.lower(), "de")

                # Protect against opaque suffix fossils (Geselle -> Gesellschaft, Wirt -> Wirtschaft, etc.)
                # and archaic compound fossils (Wehr -> Feuerwehr, Haupt -> Hauptstadt)
                is_opaque_fossil = (
                    (is_suffix_deriv and (raw_part in _OPAQUE_FOSSIL_ROOTS or resolved in _OPAQUE_FOSSIL_ROOTS))
                    or (raw_part in _COMPOUND_FOSSIL_ROOTS or resolved in _COMPOUND_FOSSIL_ROOTS)
                )
                if is_opaque_fossil:
                    part_checks.append(
                        PartCheck(
                            part=resolved,
                            status="skipped_opaque",
                            raw_part=raw_part if resolved != raw_part else "",
                            part_zipf=round(part_z, 3),
                        )
                    )
                    continue

                if match is not None:
                    if match.canonical_key == entry.canonical_key or match.canonical_key in seen_pkeys:
                        continue
                    seen_pkeys.add(match.canonical_key)

                    # Zipf gate: do not pull forward a low-frequency part (< 3.0) if it's behind
                    status: PartStatus
                    if match.rank < entry.rank:
                        status = "ahead"
                    elif part_z >= MIN_ROOT_ZIPF:
                        status = "behind"
                    else:
                        status = "skipped_low_freq"

                    part_checks.append(
                        PartCheck(
                            part=match.lemma,
                            status=status,
                            canonical_key=match.canonical_key,
                            raw_part=raw_part if match.lemma != raw_part else "",
                            part_rank=match.rank,
                            part_gloss=match.glosses[0] if match.glosses else "",
                            part_zipf=round(part_z, 3),
                        )
                    )
                else:
                    # Not in the 5,000-word lexicon -> resolve modern base lemma first, then check Zipf >= 3.0
                    w_entry = _resolve_missing_wiki_entry(resolved, wiki)
                    if w_entry is not None:
                        w_zipf = zipf_frequency(w_entry.word.lower(), "de")
                        if w_zipf < MIN_ROOT_ZIPF:
                            part_checks.append(
                                PartCheck(
                                    part=w_entry.word,
                                    status="skipped_low_freq",
                                    raw_part=raw_part if w_entry.word != raw_part else "",
                                    part_zipf=round(w_zipf, 3),
                                )
                            )
                            continue
                        ckey = make_canonical_key(w_entry.word, w_entry.pos, w_entry.disambiguator)
                        if ckey == entry.canonical_key or ckey in seen_pkeys:
                            continue
                        seen_pkeys.add(ckey)
                        part_checks.append(
                            PartCheck(
                                part=w_entry.word,
                                status="missing",
                                canonical_key=ckey,
                                raw_part=raw_part if w_entry.word != raw_part else "",
                                part_gloss=w_entry.glosses[0] if w_entry.glosses else "",
                                part_zipf=round(w_zipf, 3),
                            )
                        )
                    elif part_z < MIN_ROOT_ZIPF:
                        part_checks.append(
                            PartCheck(
                                part=resolved,
                                status="skipped_low_freq",
                                raw_part=raw_part if resolved != raw_part else "",
                                part_zipf=round(part_z, 3),
                            )
                        )
                    else:
                        part_checks.append(
                            PartCheck(
                                part=resolved,
                                status="archaic_or_bound",
                                raw_part=raw_part if resolved != raw_part else "",
                                part_zipf=round(part_z, 3),
                            )
                        )

        results.append(
            WordAnalysis(
                canonical_key=entry.canonical_key,
                lemma=entry.lemma,
                pos=entry.pos,
                disambiguator=entry.disambiguator,
                rank=entry.rank,
                kind=kind,
                template_name=chosen_tname,
                lexical_parts=part_checks,
                bound_affixes=affixes,
                linking=linking,
                etymology_text=entry.etymology_text,
            )
        )

    return results
