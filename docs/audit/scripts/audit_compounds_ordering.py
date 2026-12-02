#!/usr/bin/env python3
"""Deterministic audit script for Wayfinder Ticket #5:
Audit src/anki_german/compounds.py, src/anki_german/order.py, data/plan_5000.json,
data/lexicon_5000.json, data/wiktionary_v2.db, and data/german-5000-roots-first.apkg
against REQ-ROOT-01..REQ-ROOT-12, REQ-CARD-09/12/13/14, REQ-AUD-07, and REQ-CODE-01.

Refined to incorporate all REQ-AUD-05 precision findings from 3 independent script verifiers.
Strictly read-only on repository source and data files.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import gzip
import html
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
from typing import Any
import zipfile

REPO = Path(__file__).resolve().parents[3]
if not (REPO / "src" / "anki_german").exists():
    REPO = Path.cwd()
sys.path.insert(0, str(REPO / "src"))


def _resolve_data_dir(explicit: str | None = None) -> Path:
    if explicit:
        p = Path(explicit).resolve()
        if (p / "plan_5000.json").exists():
            return p
    env_dir = os.environ.get("ANKI_GERMAN_DATA_DIR")
    if env_dir:
        p = Path(env_dir).resolve()
        if (p / "plan_5000.json").exists():
            return p
    for cand in (
        REPO / "data",
        REPO.parent / "repo" / "data",
        REPO.parent / "data",
    ):
        if (cand / "plan_5000.json").exists():
            return cand
    return REPO / "data"


from anki_german.compounds import (  # noqa: E402
    _BOUND_PREFIXES,
    _COMPOUND_FOSSIL_ROOTS,
    _OPAQUE_FOSSIL_ROOTS,
    _PREREQ_TEMPLATES,
    MIN_ROOT_ZIPF,
    OPAQUE_FUNCTION_POS,
    _clean_template_arg,
    _extract_from_template,
    _resolve_missing_wiki_entry,
    _resolve_part_in_lexicon,
)
from anki_german.vocab import (  # noqa: E402
    _ALLOWED_NAMES,
    _DUAL_SEP_VERBS,
    _FORCE_FOLD_INFLECTIONS,
    _GERMAN_WORD_RE,
    _META_NOUN_GLOSS_RE,
    _MULTI_GENDER_NOUNS,
    _TRUE_GERUND_NOUNS,
    _TRUE_PARTICIPIAL_ADJS,
    LexiconEntry,
    _select_entries_for_surface,
    load_leipzig_frequencies,
    make_canonical_key,
)
from anki_german.wiktionary import CORE_CONTRACTIONS, WiktionaryIndex  # noqa: E402
from wordfreq import top_n_list, zipf_frequency  # noqa: E402

# Hard REQ-ROOT-03 / REQ-ROOT-04 disqualifier sense tags (archaic, regional, derogatory, bound)
HARD_BAD_SENSE_TAGS = frozenset(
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
    }
)

# Softer style/register tags tracked separately so literary/rare are not conflated with archaic/derogatory
SOFT_REGISTER_TAGS = frozenset({"literary", "poetic", "rare", "uncommon"})

LANG_PREFIX_RE = re.compile(r"^[a-z]{2,4}(?:-[a-z0-9]+)*:")
PART_CELL_RE = re.compile(
    r'<div class="part-cell"><div class="part-word">(.*?)</div>'
    r'<div class="part-gloss mono">(.*?)</div></div>',
    re.DOTALL,
)
PREREQ_REF_RE = re.compile(r"^(.+?)\s*\(#(\d+)\)$")
KNOWN_UNHYPHENATED_SUFFIXES = frozenset(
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
        "los",
        "haft",
        "chen",
        "lein",
        "ieren",
    }
)


def load_apkg_tables(apkg_path: Path) -> dict[str, Any]:
    """Read notes, cards, decks, models from .apkg strictly read-only via temp copy."""
    with zipfile.ZipFile(apkg_path, "r") as zf:
        db_bytes = zf.read("collection.anki2")
    with tempfile.NamedTemporaryFile(suffix=".anki2") as tmp:
        tmp.write(db_bytes)
        tmp.flush()
        con = sqlite3.connect(f"file:{tmp.name}?mode=ro", uri=True)
        models_json, decks_json = con.execute("SELECT models, decks FROM col").fetchone()
        models = json.loads(models_json)
        decks = json.loads(decks_json)
        model_fields: dict[int, list[str]] = {
            int(mid): [f["name"] for f in sorted(m["flds"], key=lambda x: x["ord"])]
            for mid, m in models.items()
        }
        notes_rows = con.execute("SELECT id, guid, mid, flds, tags FROM notes ORDER BY id ASC").fetchall()
        cards_rows = con.execute(
            "SELECT id, nid, did, ord, type, queue, due, reps, lapses FROM cards ORDER BY did ASC, due ASC, id ASC"
        ).fetchall()
        con.close()

    notes_by_nid: dict[int, dict[str, str]] = {}
    notes_by_ckey: dict[str, dict[str, str]] = {}
    note_pos_by_ckey: dict[str, int] = {}
    for pos, (nid, _guid, mid, flds, _tags) in enumerate(notes_rows, start=1):
        fnames = model_fields[mid]
        vals = flds.split("\x1f")
        fmap = {name: (vals[i] if i < len(vals) else "") for i, name in enumerate(fnames)}
        notes_by_nid[nid] = fmap
        ckey = html.unescape(fmap.get("CanonicalKey", "").strip())
        if ckey:
            notes_by_ckey[ckey] = fmap
            note_pos_by_ckey[ckey] = pos

    recog_due_by_ckey: dict[str, int] = {}
    prod_due_by_ckey: dict[str, int] = {}
    recog_seq: list[str] = []
    prod_seq: list[str] = []
    recog_dues: list[int] = []
    prod_dues: list[int] = []
    for _cid, nid, did, ord_, _t, _q, due, _r, _l in cards_rows:
        fmap = notes_by_nid[nid]
        ckey = html.unescape(fmap.get("CanonicalKey", "").strip())
        dname = decks.get(str(did), {}).get("name", "")
        if ord_ == 0 or dname.endswith("::01 Recognition"):
            recog_due_by_ckey[ckey] = due
            recog_seq.append(ckey)
            recog_dues.append(due)
        elif ord_ == 1 or dname.endswith("::02 Production"):
            prod_due_by_ckey[ckey] = due
            prod_seq.append(ckey)
            prod_dues.append(due)

    return {
        "decks": decks,
        "notes_by_ckey": notes_by_ckey,
        "note_pos_by_ckey": note_pos_by_ckey,
        "recog_due_by_ckey": recog_due_by_ckey,
        "prod_due_by_ckey": prod_due_by_ckey,
        "recog_seq": recog_seq,
        "prod_seq": prod_seq,
        "recog_dues_contiguous": recog_dues == list(range(1, len(recog_dues) + 1)),
        "prod_dues_contiguous": prod_dues == list(range(1, len(prod_dues) + 1)),
    }


def build_folded_leipzig_tables(
    wiki: WiktionaryIndex,
    data_dir: Path,
) -> dict[str, Any]:
    """Replicate vocab.py's exact case-preserving Leipzig folding in memory (read-only).

    Computes THREE rank views:
      - raw_rank: exact-case + case-sensitive form_of folded probability (no Pass 2 discount)
      - vocab_corr_rank: exact vocab.py:949-960 Pass 2 discount (subtracts from total folded_prob)
      - fixed_corr_rank: corrected Pass 2 discount (subtracts only from ambiguous singular p_exact,
        preserving unambiguous plural/inflected probability such as Güter/Tritte/Süchte)
    Also tracks tokens dropped dynamically by vocab.py's participial-adjective filter.
    """
    leip_mixed = data_dir / "leipzig" / "deu_mixed-typical_2011_1M" / "deu_mixed-typical_2011_1M-words.txt"
    leip_news = data_dir / "leipzig" / "deu_news_2024_1M" / "deu_news_2024_1M-words.txt"
    leipzig_prob = load_leipzig_frequencies([(leip_mixed, 0.65), (leip_news, 0.35)])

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

    standalone_cache: dict[str, list[Any]] = {}
    dropped_by_participial_filter: set[str] = set()
    folded_prob: dict[str, float] = {}
    folded_sources: dict[str, list[tuple[str, float]]] = defaultdict(list)

    def get_standalone(tok: str) -> list[Any]:
        if tok not in standalone_cache:
            if tok in _FORCE_FOLD_INFLECTIONS:
                standalone_cache[tok] = []
                return []
            raw = wiki.lookup_exact(tok, include_inflections=False)
            selected = _select_entries_for_surface(tok, raw)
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
                    dropped_by_participial_filter.add(tok)
                    standalone_cache[tok] = []
                    return []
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

    for tok, prob in leipzig_prob.items():
        if not _GERMAN_WORD_RE.match(tok):
            continue
        if tok in _FORCE_FOLD_INFLECTIONS:
            tgt = _FORCE_FOLD_INFLECTIONS[tok]
            folded_prob[tgt] = folded_prob.get(tgt, 0.0) + prob
            folded_sources[tgt].append((tok, prob))
            continue
        entries = get_standalone(tok)
        if entries:
            folded_prob[tok] = folded_prob.get(tok, 0.0) + prob
            folded_sources[tok].append((tok, prob))
            continue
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
            folded_sources[tgt].append((tok, prob))
        elif len(valid_targets) > 1:
            weights = [max(1e-9, 10 ** (zipf_frequency(t.lower(), "de") - 9)) for t in valid_targets]
            wsum = sum(weights)
            for tgt, w in zip(valid_targets, weights):
                share = prob * (w / wsum)
                folded_prob[tgt] = folded_prob.get(tgt, 0.0) + share
                folded_sources[tgt].append((tok, share))

    for tok in list(candidate_surfaces):
        get_standalone(tok)

    vocab_corr_prob: dict[str, float] = {}
    fixed_corr_prob: dict[str, float] = {}
    for tok in list(candidate_surfaces | set(folded_prob.keys())):
        entries = get_standalone(tok)
        if not entries:
            continue
        p_fold = folded_prob.get(tok, 0.0)
        p_ex = leipzig_prob.get(tok, 0.0)
        p_inf = max(0.0, p_fold - p_ex)
        p_vocab = p_fold
        p_fixed = p_fold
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
                p_vocab = max(0.0, p_fold - discount * p_low)
                p_fixed = max(0.0, p_ex - discount * p_low) + p_inf
        vocab_corr_prob[tok] = p_vocab
        fixed_corr_prob[tok] = p_fixed

    raw_sorted = sorted(
        [(tok, p) for tok, p in folded_prob.items() if p > 0 and get_standalone(tok)],
        key=lambda x: (-x[1], x[0]),
    )
    raw_rank = {tok: i for i, (tok, _) in enumerate(raw_sorted, start=1)}

    vocab_corr_sorted = sorted(
        [(tok, p) for tok, p in vocab_corr_prob.items() if p > 0],
        key=lambda x: (-x[1], x[0]),
    )
    vocab_corr_rank = {tok: i for i, (tok, _) in enumerate(vocab_corr_sorted, start=1)}

    fixed_corr_sorted = sorted(
        [(tok, p) for tok, p in fixed_corr_prob.items() if p > 0],
        key=lambda x: (-x[1], x[0]),
    )
    fixed_corr_rank = {tok: i for i, (tok, _) in enumerate(fixed_corr_sorted, start=1)}

    # Also compute vocab.py Pass-3 blended rank
    scored_items: list[tuple[float, float, str, str, str]] = []
    seen_ckey: set[str] = set()
    for tok, entries in list(standalone_cache.items()):
        if not entries:
            continue
        wf_z = zipf_frequency(tok.lower(), "de")
        if wf_z < 2.2 and tok not in _ALLOWED_NAMES:
            continue
        p_self = vocab_corr_prob.get(tok, 0.0)
        other_case = tok.lower() if tok[0].isupper() else tok.capitalize()
        if tok[0].isupper() and tok != "Sie":
            p_other = leipzig_prob.get(other_case, 0.0)
        else:
            p_other = vocab_corr_prob.get(other_case, 0.0) if get_standalone(other_case) else 0.0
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
            if ckey in seen_ckey:
                continue
            seen_ckey.add(ckey)
            scored_items.append((base_score - 0.35 * idx, wf_z, e.word, e.pos, e.disambiguator))
    scored_items.sort(key=lambda x: (-x[0], -x[1], x[2], x[3], x[4]))
    blend_rank_by_ckey: dict[str, int] = {}
    blend_rank_by_word: dict[str, int] = {}
    for idx, (_sc, _wz, w, pos, dis) in enumerate(scored_items, start=1):
        ckey = make_canonical_key(w, pos, dis)
        blend_rank_by_ckey[ckey] = idx
        blend_rank_by_word.setdefault(w, idx)

    return {
        "leipzig_prob": leipzig_prob,
        "folded_prob": folded_prob,
        "vocab_corr_prob": vocab_corr_prob,
        "fixed_corr_prob": fixed_corr_prob,
        "folded_sources": folded_sources,
        "dropped_by_participial_filter": dropped_by_participial_filter,
        "raw_rank": raw_rank,
        "vocab_corr_rank": vocab_corr_rank,
        "fixed_corr_rank": fixed_corr_rank,
        "blend_rank_by_ckey": blend_rank_by_ckey,
        "blend_rank_by_word": blend_rank_by_word,
        "total_raw_ranked": len(raw_sorted),
        "total_vocab_corr_ranked": len(vocab_corr_sorted),
        "total_fixed_corr_ranked": len(fixed_corr_sorted),
    }


def scan_kaikki_senses_for_words(kaikki_gz: Path, target_words: set[str]) -> dict[str, list[dict[str, Any]]]:
    """Stream kaikki-german.jsonl.gz once to collect per-sense tags & glosses for target exact-case words."""
    out: dict[str, list[dict[str, Any]]] = defaultdict(list)
    if not kaikki_gz.exists():
        return out
    with gzip.open(kaikki_gz, "rt", encoding="utf-8") as fh:
        for line in fh:
            if '"word":' not in line:
                continue
            obj = json.loads(line)
            w = obj.get("word", "")
            if w not in target_words:
                continue
            pos = obj.get("pos", "")
            senses_summary = []
            for s in obj.get("senses") or []:
                senses_summary.append(
                    {
                        "glosses": (s.get("glosses") or [])[:2],
                        "tags": list(s.get("tags") or []),
                        "form_of": bool(s.get("form_of")),
                    }
                )
            head_tags = [ht["expansion"] for ht in (obj.get("head_templates") or []) if ht.get("expansion")]
            out[w].append({"pos": pos, "head_expansions": head_tags[:2], "senses": senses_summary})
    return out


def _dag_depth(key: str, deps: dict[str, list[str]], memo: dict[str, int], visiting: set[str] | None = None) -> int:
    if key in memo:
        return memo[key]
    if visiting is None:
        visiting = set()
    if key in visiting:
        return 0
    visiting.add(key)
    nbrs = deps.get(key, [])
    if not nbrs:
        visiting.remove(key)
        memo[key] = 0
        return 0
    d = 1 + max(_dag_depth(v, deps, memo, visiting) for v in nbrs)
    visiting.remove(key)
    memo[key] = d
    return d


def _longest_chain(key: str, deps: dict[str, list[str]], visiting: set[str] | None = None) -> list[str]:
    if visiting is None:
        visiting = set()
    if key in visiting:
        return [key]
    visiting.add(key)
    nbrs = deps.get(key, [])
    if not nbrs:
        visiting.remove(key)
        return [key]
    best: list[str] = []
    for v in nbrs:
        sub = _longest_chain(v, deps, visiting)
        if len(sub) > len(best):
            best = sub
    visiting.remove(key)
    return [key] + best


def _extract_surf_template(
    lemma: str,
    tmpl: dict[str, Any],
    lex_by_exact: dict[str, list[LexiconEntry]],
    wiki: WiktionaryIndex,
) -> tuple[list[str], list[str], list[str]] | None:
    """Handle standard {{surf|de|...}} as well as {{surf|+com|de|...}} and {{surf|+suf|de|...}}."""
    args = tmpl.get("args") or {}
    if args.get("1") == "de":
        return _extract_from_template(lemma, tmpl, lex_by_exact, wiki)
    a1 = str(args.get("1") or "")
    if a1 in {"+com", "+af", "+pre", "+suf", "+confix"} and args.get("2") == "de":
        mapped = {"+com": "compound", "+af": "affix", "+pre": "prefix", "+suf": "suffix", "+confix": "confix"}[a1]
        shifted: dict[str, Any] = {"name": mapped, "args": {"1": "de"}}
        si, di = 3, 2
        while str(si) in args:
            shifted["args"][str(di)] = args[str(si)]
            si += 1
            di += 1
        return _extract_from_template(lemma, shifted, lex_by_exact, wiki)
    return None


def _reconstruct_eff_ranks(items: list[dict[str, Any]], a1_floor: int = 100, lead_gap: int = 80) -> dict[str, float]:
    """Reconstruct exact order.py:346-360 backward eff_rank propagation to identify A1-clamped roots cleanly."""
    deps = {it["canonical_key"]: list(it["prereq_keys"]) for it in items}
    dependents: dict[str, list[str]] = {it["canonical_key"]: [] for it in items}
    in_deg: dict[str, int] = {it["canonical_key"]: 0 for it in items}
    for k, pks in deps.items():
        for pk in pks:
            if pk in dependents:
                dependents[pk].append(k)
                in_deg[k] += 1
    topo_q = [k for k, d in in_deg.items() if d == 0]
    tmp_deg = dict(in_deg)
    topo: list[str] = []
    while topo_q:
        u = topo_q.pop()
        topo.append(u)
        for v in dependents[u]:
            tmp_deg[v] -= 1
            if tmp_deg[v] == 0:
                topo_q.append(v)
    eff_rank: dict[str, float] = {
        it["canonical_key"]: float(it["freq_rank"] if it["freq_rank"] else 10**6)
        for it in items
    }
    for u in reversed(topo):
        u_eff = eff_rank[u]
        for pk in deps.get(u, []):
            if pk not in eff_rank:
                continue
            target = max(float(a1_floor), u_eff - float(lead_gap))
            if target < eff_rank[pk]:
                eff_rank[pk] = target
    return eff_rank


def run_audit(data_dir: Path, include_kaikki: bool = True) -> dict[str, Any]:
    plan_data = json.loads((data_dir / "plan_5000.json").read_text(encoding="utf-8"))
    lex_data = json.loads((data_dir / "lexicon_5000.json").read_text(encoding="utf-8"))
    items: list[dict[str, Any]] = plan_data["items"]
    by_ckey = {it["canonical_key"]: it for it in items}
    pos_by_ckey = {it["canonical_key"]: it["position"] for it in items}

    lex_entries = [LexiconEntry.from_dict(x) for x in lex_data]
    lex_by_exact: dict[str, list[LexiconEntry]] = defaultdict(list)
    for e in lex_entries:
        lex_by_exact[e.lemma].append(e)

    apkg = load_apkg_tables(data_dir / "german-5000-roots-first.apkg")
    wiki = WiktionaryIndex(data_dir / "wiktionary_v2.db")
    try:
        leip = build_folded_leipzig_tables(wiki, data_dir)

        report: dict[str, Any] = {
            "meta": plan_data["meta"],
            "counts": {
                "total_items": len(items),
                "core": sum(1 for x in items if x["origin"] == "core"),
                "pulled_forward": sum(1 for x in items if x["origin"] == "pulled_forward"),
                "added_missing": sum(1 for x in items if x["origin"] == "added_missing"),
                "promoted_or_added": sum(1 for x in items if x["origin"] in {"pulled_forward", "added_missing"}),
            },
        }

        # =====================================================================
        # C01: A1 Floor (#0001-#0100) [REQ-ROOT-07]
        # =====================================================================
        a1_non_core = [it for it in items if it["position"] <= 100 and it["origin"] != "core"]
        a1_with_prereqs = [
            {
                "position": it["position"],
                "canonical_key": it["canonical_key"],
                "freq_rank": it["freq_rank"],
                "prereq_keys": it["prereq_keys"],
                "prereq_positions": [pos_by_ckey[pk] for pk in it["prereq_keys"]],
            }
            for it in items
            if it["position"] <= 100 and it["prereq_keys"]
        ]
        report["C01_a1_floor"] = {
            "non_core_in_top_100": len(a1_non_core),
            "top_100_items_with_prereqs": a1_with_prereqs,
        }

        # =====================================================================
        # C02: Strict Lead Time >= 80 [REQ-ROOT-08, REQ-ROOT-09, REQ-ROOT-10]
        # =====================================================================
        a1_floor = int(plan_data["meta"].get("a1_floor", 100))
        lead_gap = int(plan_data["meta"].get("lead_gap", 80))
        eff_ranks = _reconstruct_eff_ranks(items, a1_floor=a1_floor, lead_gap=lead_gap)

        dependents_by_pk: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for it in items:
            for pk in it["prereq_keys"]:
                dependents_by_pk[pk].append(it)

        lt_viols_plan: list[dict[str, Any]] = []
        lt_viols_prod: list[dict[str, Any]] = []
        lt_hist = Counter()
        early_clamp_viols: list[dict[str, Any]] = []
        late_drift_viols: list[dict[str, Any]] = []

        for it in items:
            if it["origin"] not in {"pulled_forward", "added_missing"}:
                continue
            ck = it["canonical_key"]
            deps_list = sorted(dependents_by_pk.get(ck, []), key=lambda x: x["position"])
            if not deps_list:
                continue
            first_dep = deps_list[0]
            gap = first_dep["position"] - it["position"]
            if gap < lead_gap:
                lt_hist[gap] += 1
                is_clamped = eff_ranks.get(ck, 999999.0) <= float(a1_floor)
                rec = {
                    "root_key": ck,
                    "root_origin": it["origin"],
                    "root_pos": it["position"],
                    "root_freq_rank": it["freq_rank"],
                    "root_eff_rank": eff_ranks.get(ck),
                    "first_dep_key": first_dep["canonical_key"],
                    "first_dep_pos": first_dep["position"],
                    "first_dep_freq_rank": first_dep["freq_rank"],
                    "lead_time": gap,
                }
                lt_viols_plan.append(rec)
                if is_clamped:
                    early_clamp_viols.append(rec)
                else:
                    late_drift_viols.append(rec)

            # Check 02 Production cards.due Lead Time
            r_prod_due = apkg["prod_due_by_ckey"].get(ck)
            prod_deps = [d for d in deps_list if d["canonical_key"] in apkg["prod_due_by_ckey"]]
            if r_prod_due is not None and prod_deps:
                first_pdep = min(prod_deps, key=lambda d: apkg["prod_due_by_ckey"][d["canonical_key"]])
                pgap = apkg["prod_due_by_ckey"][first_pdep["canonical_key"]] - r_prod_due
                if pgap < lead_gap:
                    lt_viols_prod.append(
                        {
                            "root_key": ck,
                            "root_origin": it["origin"],
                            "prod_due": r_prod_due,
                            "first_dep_key": first_pdep["canonical_key"],
                            "first_dep_prod_due": apkg["prod_due_by_ckey"][first_pdep["canonical_key"]],
                            "prod_lead_time": pgap,
                            "plan_lead_time": gap,
                        }
                    )

        report["C02_lead_time"] = {
            "promoted_or_added_total": sum(1 for x in items if x["origin"] in {"pulled_forward", "added_missing"}),
            "plan_violations_total": len(lt_viols_plan),
            "plan_violations_pulled_forward": sum(1 for x in lt_viols_plan if x["root_origin"] == "pulled_forward"),
            "plan_violations_added_missing": sum(1 for x in lt_viols_plan if x["root_origin"] == "added_missing"),
            "early_a1_clamp_violations": len(early_clamp_viols),
            "late_rank_drift_violations": len(late_drift_viols),
            "min_lead_time": min((x["lead_time"] for x in lt_viols_plan), default=lead_gap),
            "histogram": dict(sorted(lt_hist.items())),
            "early_clamp_details": early_clamp_viols,
            "worst_late_drift_details": sorted(late_drift_viols, key=lambda x: (x["lead_time"], x["root_pos"]))[:15],
            "prod_subdeck_violations_total": len(lt_viols_prod),
            "prod_extra_violations": [x for x in lt_viols_prod if x["plan_lead_time"] >= lead_gap],
        }

        # =====================================================================
        # C03: Recursive Added Root Decomposition [REQ-ROOT-05]
        # =====================================================================
        added_items = [it for it in items if it["origin"] == "added_missing"]
        rec_prereq_tmpls: list[dict[str, Any]] = []
        rec_surf_only: list[dict[str, Any]] = []
        rec_ety_only: list[dict[str, Any]] = []
        rec_inversions: list[dict[str, Any]] = []
        rec_short_lt: list[dict[str, Any]] = []
        rec_missing_subroots: list[dict[str, Any]] = []
        rec_surf_missing_subroots: list[dict[str, Any]] = []
        rec_edges_for_depth: dict[str, list[str]] = defaultdict(list)

        for it in added_items:
            raw_entries = wiki.lookup_exact(it["lemma"], include_inflections=False)
            matching_entries = [
                e for e in raw_entries
                if e.pos == it["pos"] and (not it["disambiguator"] or e.disambiguator == it["disambiguator"])
            ] or raw_entries

            chosen = None
            chosen_tname = ""
            surf_chosen = None
            ety_chosen = None
            for we in matching_entries:
                for tmpl in we.etymology_templates:
                    tname = tmpl.get("name", "")
                    args = tmpl.get("args") or {}
                    if tname in _PREREQ_TEMPLATES:
                        ext = _extract_from_template(it["lemma"], tmpl, lex_by_exact, wiki)
                        if ext is not None:
                            if chosen is None or (len(ext[0]) >= 2 and len(chosen[0]) < 2):
                                chosen = ext
                                chosen_tname = tname
                            if chosen is not None and len(chosen[0]) >= 2:
                                break
                    elif tname in {"surf", "surface analysis", "com+", "af+", "pre+", "suf+"} and surf_chosen is None:
                        ext = _extract_surf_template(it["lemma"], tmpl, lex_by_exact, wiki)
                        if ext is not None:
                            surf_chosen = (ext, tname)
                    elif tname in {"ety", "etymon"} and args.get("1") == "de" and ety_chosen is None:
                        vals = [str(args.get(str(i), "")) for i in range(2, 15) if str(i) in args]
                        if any(v in {":af", ":com", ":pre", ":suf", ":confix"} for v in vals):
                            ety_chosen = (tname, vals)
                if chosen is not None and len(chosen[0]) >= 2:
                    break

            def _resolve_subparts(
                lex_parts: list[str],
                is_surf: bool,
            ) -> list[dict[str, Any]]:
                resolved_parts = []
                seen_pkeys: set[str] = set()
                for rp in lex_parts:
                    m, res = _resolve_part_in_lexicon(rp, lex_by_exact, wiki)
                    if m is not None and m.canonical_key != it["canonical_key"] and m.canonical_key not in seen_pkeys:
                        pk = m.canonical_key
                        seen_pkeys.add(pk)
                        p_pos = pos_by_ckey.get(pk)
                        resolved_parts.append({"raw": rp, "resolved": m.lemma, "ckey": pk, "in_plan_pos": p_pos, "kind": "core"})
                        if not is_surf:
                            rec_edges_for_depth[it["canonical_key"]].append(pk)
                            if p_pos is not None:
                                if p_pos > it["position"]:
                                    rec_inversions.append(
                                        {
                                            "added_root": it["canonical_key"],
                                            "added_pos": it["position"],
                                            "subroot": pk,
                                            "subroot_pos": p_pos,
                                            "delta": it["position"] - p_pos,
                                        }
                                    )
                                elif it["position"] - p_pos < lead_gap:
                                    rec_short_lt.append(
                                        {
                                            "added_root": it["canonical_key"],
                                            "added_pos": it["position"],
                                            "subroot": pk,
                                            "subroot_pos": p_pos,
                                            "gap": it["position"] - p_pos,
                                        }
                                    )
                    elif m is None:
                        we2 = _resolve_missing_wiki_entry(res, wiki)
                        if we2 is not None:
                            ck2 = make_canonical_key(we2.word, we2.pos, we2.disambiguator)
                            if ck2 == it["canonical_key"] or ck2 in seen_pkeys:
                                continue
                            seen_pkeys.add(ck2)
                            if ck2 in pos_by_ckey:
                                p_pos = pos_by_ckey[ck2]
                                resolved_parts.append({"raw": rp, "resolved": we2.word, "ckey": ck2, "in_plan_pos": p_pos, "kind": "added"})
                                if not is_surf:
                                    rec_edges_for_depth[it["canonical_key"]].append(ck2)
                                    if p_pos > it["position"]:
                                        rec_inversions.append(
                                            {
                                                "added_root": it["canonical_key"],
                                                "added_pos": it["position"],
                                                "subroot": ck2,
                                                "subroot_pos": p_pos,
                                                "delta": it["position"] - p_pos,
                                            }
                                        )
                                    elif it["position"] - p_pos < lead_gap:
                                        rec_short_lt.append(
                                            {
                                                "added_root": it["canonical_key"],
                                                "added_pos": it["position"],
                                                "subroot": ck2,
                                                "subroot_pos": p_pos,
                                                "gap": it["position"] - p_pos,
                                            }
                                        )
                            else:
                                wz = zipf_frequency(we2.word.lower(), "de")
                                rr = leip["raw_rank"].get(we2.word)
                                fr = leip["fixed_corr_rank"].get(we2.word)
                                rec_obj = {
                                    "added_root": it["canonical_key"],
                                    "added_pos": it["position"],
                                    "missing_subroot": ck2,
                                    "zipf": round(wz, 2),
                                    "raw_leipzig_rank": rr,
                                    "fixed_corr_rank": fr,
                                }
                                resolved_parts.append({"raw": rp, "resolved": we2.word, "ckey": ck2, "in_plan_pos": None, "kind": "missing", "zipf": round(wz, 2), "fixed_corr_rank": fr})
                                if wz >= MIN_ROOT_ZIPF or (fr is not None and fr <= 15_000):
                                    if is_surf:
                                        rec_surf_missing_subroots.append(rec_obj)
                                    else:
                                        rec_missing_subroots.append(rec_obj)
                return resolved_parts

            if chosen is not None:
                lex_parts, affixes, _linking = chosen
                rec_prereq_tmpls.append(
                    {
                        "canonical_key": it["canonical_key"],
                        "position": it["position"],
                        "template": chosen_tname,
                        "parts": _resolve_subparts(lex_parts, is_surf=False),
                        "affixes": affixes,
                    }
                )
            elif surf_chosen is not None:
                ext, tname = surf_chosen
                rec_surf_only.append(
                    {
                        "canonical_key": it["canonical_key"],
                        "position": it["position"],
                        "template": tname,
                        "parts": _resolve_subparts(ext[0], is_surf=True),
                        "affixes": ext[1],
                    }
                )
            elif ety_chosen is not None:
                rec_ety_only.append({"canonical_key": it["canonical_key"], "position": it["position"], "template": ety_chosen[0], "args": ety_chosen[1]})

        added_with_parts_html = sum(
            1 for it in added_items if apkg["notes_by_ckey"].get(it["canonical_key"], {}).get("PartsHTML", "").strip()
        )
        report["C03_recursive_added_roots"] = {
            "total_added_roots": len(added_items),
            "added_roots_with_parts_html_in_apkg": added_with_parts_html,
            "decomposable_via_prereq_templates": len(rec_prereq_tmpls),
            "decomposable_via_surf_only": len(rec_surf_only),
            "decomposable_via_ety_only": len(rec_ety_only),
            "decomposable_total_excl_ety": len(rec_prereq_tmpls) + len(rec_surf_only),
            "decomposable_total_incl_ety": len(rec_prereq_tmpls) + len(rec_surf_only) + len(rec_ety_only),
            "surf_only_list": [x["canonical_key"] for x in rec_surf_only],
            "ety_only_list": [x["canonical_key"] for x in rec_ety_only],
            "topological_inversions_count": len(rec_inversions),
            "topological_inversions": sorted(rec_inversions, key=lambda x: x["delta"]),
            "short_lead_time_count": len(rec_short_lt),
            "short_lead_time": rec_short_lt,
            "missing_subroots_prereq_templates": rec_missing_subroots,
            "missing_subroots_surf_only": rec_surf_missing_subroots,
        }

        # =====================================================================
        # C04: Chain Depth Bounds [REQ-ROOT-06]
        # =====================================================================
        curr_deps = {it["canonical_key"]: list(it["prereq_keys"]) for it in items}
        curr_memo: dict[str, int] = {}
        curr_depth_dist = Counter()
        curr_early_gt2 = []
        curr_deck_gt3 = []
        for it in items:
            ck = it["canonical_key"]
            d = _dag_depth(ck, curr_deps, curr_memo)
            curr_depth_dist[d] += 1
            if 101 <= it["position"] <= 300 and d > 2:
                curr_early_gt2.append({"key": ck, "pos": it["position"], "depth": d, "chain": _longest_chain(ck, curr_deps)})
            if d > 3:
                curr_deck_gt3.append({"key": ck, "pos": it["position"], "depth": d, "chain": _longest_chain(ck, curr_deps)})

        sim_deps = {k: list(v) for k, v in curr_deps.items()}
        for k, extra in rec_edges_for_depth.items():
            for pk in extra:
                if pk not in sim_deps[k] and pk != k:
                    sim_deps[k].append(pk)
        sim_memo: dict[str, int] = {}
        sim_depth_dist = Counter()
        sim_early_gt2 = []
        sim_deck_gt3 = []
        for it in items:
            ck = it["canonical_key"]
            d = _dag_depth(ck, sim_deps, sim_memo)
            sim_depth_dist[d] += 1
            if 101 <= it["position"] <= 300 and d > 2:
                sim_early_gt2.append({"key": ck, "pos": it["position"], "depth": d, "chain": _longest_chain(ck, sim_deps)})
            if d > 3:
                sim_deck_gt3.append({"key": ck, "pos": it["position"], "depth": d, "chain": _longest_chain(ck, sim_deps)})

        # Also prove depth-4 persists after removing buggy ab|adj| edge
        sim_deps_no_ab = {k: [pk for pk in v if pk != "ab|adj|"] for k, v in sim_deps.items()}
        sim_no_ab_memo: dict[str, int] = {}
        sim_no_ab_gt3 = [
            {"key": it["canonical_key"], "pos": it["position"], "depth": _dag_depth(it["canonical_key"], sim_deps_no_ab, sim_no_ab_memo), "chain": _longest_chain(it["canonical_key"], sim_deps_no_ab)}
            for it in items
            if _dag_depth(it["canonical_key"], sim_deps_no_ab, sim_no_ab_memo) > 3
        ]

        report["C04_chain_depth"] = {
            "current_depth_distribution": dict(sorted(curr_depth_dist.items())),
            "current_early_101_300_gt2": curr_early_gt2,
            "current_deck_gt3": curr_deck_gt3,
            "with_recursive_added_depth_distribution": dict(sorted(sim_depth_dist.items())),
            "with_recursive_early_101_300_gt2": sim_early_gt2,
            "with_recursive_deck_gt3": sim_deck_gt3,
            "with_recursive_deck_gt3_after_fixing_ab": sim_no_ab_gt3,
        }

        # =====================================================================
        # C05 & C06: Full Audit of ALL 157 Added Roots [REQ-ROOT-02/03/04]
        # =====================================================================
        added_words = {it["lemma"] for it in added_items} | {"Herz", "Automat", "Achtel"}
        kaikki_info = scan_kaikki_senses_for_words(data_dir / "kaikki-german.jsonl.gz", added_words) if include_kaikki else {}

        # Surface Kaikki headword-qualifier diagnostic for Herz, Automat, Achtel
        headword_qualifier_checks = {}
        for hw in ("Herz", "Automat", "Achtel"):
            w_entries = wiki.lookup_exact(hw, include_inflections=False)
            headword_qualifier_checks[hw] = [
                {
                    "pos": e.pos,
                    "head_expansion": e.head_expansion,
                    "all_sense_tags": e.all_sense_tags,
                    "gloss0": e.glosses[0] if e.glosses else "",
                    "selected_by_vocab": bool(_select_entries_for_surface(hw, [e])),
                }
                for e in w_entries
            ]

        rec_key_set = {x["canonical_key"] for x in rec_prereq_tmpls} | {x["canonical_key"] for x in rec_surf_only}
        added_audit_rows: list[dict[str, Any]] = []

        for it in added_items:
            w = it["lemma"]
            ck = it["canonical_key"]
            other_case = w.lower() if w[0].isupper() else w.capitalize()
            p_exact = leip["leipzig_prob"].get(w, 0.0)
            p_folded = leip["folded_prob"].get(w, 0.0)
            p_other = leip["leipzig_prob"].get(other_case, 0.0)
            r_raw = leip["raw_rank"].get(w)
            r_vocab_corr = leip["vocab_corr_rank"].get(w)
            r_fixed_corr = leip["fixed_corr_rank"].get(w)
            r_blend = leip["blend_rank_by_ckey"].get(ck) or leip["blend_rank_by_word"].get(w)
            case_ratio_exact = round(p_other / p_exact, 1) if p_exact > 0 else (99999.0 if p_other > 0 else 0.0)
            case_ratio_folded = round(p_other / p_folded, 1) if p_folded > 0 else (99999.0 if p_other > 0 else 0.0)
            is_participial_dropped = w in leip["dropped_by_participial_filter"]

            k_entries = [e for e in kaikki_info.get(w, []) if e["pos"] == it["pos"]]
            all_senses_hard_bad = False
            all_senses_soft_bad = False
            no_pred = False
            per_sense_hard_tags: list[str] = []
            per_sense_soft_tags: list[str] = []
            if k_entries:
                chosen_k = k_entries[0]
                if len(k_entries) > 1 and it["glosses"]:
                    g0 = it["glosses"][0].lower()
                    for ke in k_entries:
                        if any(g0[:20] in " ".join(s["glosses"]).lower() for s in ke["senses"]):
                            chosen_k = ke
                            break
                senses = [s for s in chosen_k["senses"] if not s["form_of"]] or chosen_k["senses"]
                if senses:
                    hard_per = [sorted(set(s["tags"]) & HARD_BAD_SENSE_TAGS) for s in senses]
                    soft_per = [sorted(set(s["tags"]) & SOFT_REGISTER_TAGS) for s in senses]
                    all_senses_hard_bad = all(bool(b) for b in hard_per)
                    all_senses_soft_bad = (not all_senses_hard_bad) and all(bool(h or s) for h, s in zip(hard_per, soft_per))
                    per_sense_hard_tags = sorted({t for b in hard_per for t in b})
                    per_sense_soft_tags = sorted({t for b in soft_per for t in b})
                    no_pred = any("no-predicative-form" in s["tags"] for s in senses)

            sources = sorted(leip["folded_sources"].get(w, []), key=lambda x: -x[1])
            top_src = sources[0] if sources else ("", 0.0)

            deps_list = sorted(dependents_by_pk.get(ck, []), key=lambda x: x["position"])
            lt = (deps_list[0]["position"] - it["position"]) if deps_list else None
            apkg_note = apkg["notes_by_ckey"].get(ck, {})

            flags: list[str] = []
            if is_participial_dropped:
                flags.append("VOCAB_PARTICIPIAL_FILTER_CONTRADICTION")
            else:
                if r_raw is None or r_raw > 15_000:
                    flags.append("RAW_LEIPZIG_GT_15K")
                if r_vocab_corr is None or r_vocab_corr > 15_000:
                    flags.append("VOCAB_CORR_GT_15K")
                if r_fixed_corr is None or r_fixed_corr > 15_000:
                    flags.append("FIXED_CORR_GT_15K")
            if case_ratio_folded >= 5.0:
                flags.append("CASE_INFLATED_FOLDED_5X")
            if all_senses_hard_bad:
                flags.append("ALL_SENSES_HARD_BAD_TAG")
            elif all_senses_soft_bad:
                flags.append("ALL_SENSES_SOFT_REGISTER_TAG")
            if no_pred:
                flags.append("BOUND_NO_PREDICATIVE")
            if w in _OPAQUE_FOSSIL_ROOTS or w in _COMPOUND_FOSSIL_ROOTS:
                flags.append("IN_OPAQUE_FOSSIL_LIST")
            if ck in rec_key_set:
                flags.append("NEEDS_RECURSION")
            if lt is not None and lt < lead_gap:
                flags.append(f"LT_LT_80:{lt}")

            added_audit_rows.append(
                {
                    "pos": it["position"],
                    "canonical_key": ck,
                    "lemma": w,
                    "pos_tag": it["pos"],
                    "zipf": it["zipf"],
                    "raw_rank": r_raw,
                    "vocab_corr_rank": r_vocab_corr,
                    "fixed_corr_rank": r_fixed_corr,
                    "blend_rank": r_blend,
                    "p_exact": p_exact,
                    "p_folded": p_folded,
                    "p_other": p_other,
                    "case_ratio_exact": case_ratio_exact,
                    "case_ratio_folded": case_ratio_folded,
                    "top_fold_source": top_src[0],
                    "all_senses_hard_bad": all_senses_hard_bad,
                    "all_senses_soft_bad": all_senses_soft_bad,
                    "hard_tags": per_sense_hard_tags,
                    "soft_tags": per_sense_soft_tags,
                    "no_predicative": no_pred,
                    "lead_time": lt,
                    "apkg_def": html.unescape(apkg_note.get("Definition", "")),
                    "dependents": [f"{d['lemma']} (#{d['position']})" for d in deps_list],
                    "flags": flags,
                }
            )

        report["C05_C06_added_roots_audit"] = {
            "total_added_roots": len(added_audit_rows),
            "raw_leipzig_gt_15k_excl_participial": sum(1 for r in added_audit_rows if "RAW_LEIPZIG_GT_15K" in r["flags"]),
            "vocab_corr_gt_15k_excl_participial": sum(1 for r in added_audit_rows if "VOCAB_CORR_GT_15K" in r["flags"]),
            "fixed_corr_gt_15k_excl_participial": sum(1 for r in added_audit_rows if "FIXED_CORR_GT_15K" in r["flags"]),
            "case_inflated_folded_5x_count": sum(1 for r in added_audit_rows if "CASE_INFLATED_FOLDED_5X" in r["flags"]),
            "all_senses_hard_bad_count": sum(1 for r in added_audit_rows if r["all_senses_hard_bad"]),
            "all_senses_soft_register_count": sum(1 for r in added_audit_rows if r["all_senses_soft_bad"]),
            "bound_no_predicative_count": sum(1 for r in added_audit_rows if r["no_predicative"]),
            "in_opaque_fossil_list": [r["canonical_key"] for r in added_audit_rows if "IN_OPAQUE_FOSSIL_LIST" in r["flags"]],
            "vocab_participial_contradiction": [r["canonical_key"] for r in added_audit_rows if "VOCAB_PARTICIPIAL_FILTER_CONTRADICTION" in r["flags"]],
            "headword_qualifier_checks": headword_qualifier_checks,
            "hard_or_soft_bad_list": [
                {
                    "key": r["canonical_key"],
                    "pos": r["pos"],
                    "hard_tags": r["hard_tags"],
                    "soft_tags": r["soft_tags"],
                    "def": r["apkg_def"],
                    "deps": r["dependents"],
                }
                for r in added_audit_rows
                if r["all_senses_hard_bad"] or r["all_senses_soft_bad"] or r["no_predicative"]
            ],
            "gt_15k_or_case_inflated": [
                {
                    "key": r["canonical_key"],
                    "pos": r["pos"],
                    "zipf": r["zipf"],
                    "raw_rank": r["raw_rank"],
                    "vocab_corr_rank": r["vocab_corr_rank"],
                    "fixed_corr_rank": r["fixed_corr_rank"],
                    "case_ratio_folded": r["case_ratio_folded"],
                    "def": r["apkg_def"],
                    "deps": r["dependents"],
                    "flags": r["flags"],
                }
                for r in added_audit_rows
                if any(f in r["flags"] for f in ("RAW_LEIPZIG_GT_15K", "FIXED_CORR_GT_15K", "CASE_INFLATED_FOLDED_5X"))
            ],
            "all_157_rows": added_audit_rows,
        }

        # =====================================================================
        # C07: Wrong Lookup Order (form_of / adjectival_noun before standalone)
        # Refined per REQ-AUD-05 to exclude legitimate participial/agent/variant
        # rewrites and include proper-name hijacks (Polen -> Pole).
        # =====================================================================
        legit_fof_tags = {"participle", "past", "present", "agent", "noun-from-verb", "alternative", "alt-of"}
        genuine_hijacks: list[dict[str, Any]] = []
        legit_rewrites: list[dict[str, Any]] = []
        for it in items:
            for p in it["lexical_parts"]:
                rp = p.get("raw_part", "")
                res = p.get("part", "")
                if not rp or rp == res:
                    continue
                if rp.lower() == res.lower():
                    continue
                raw_hits = wiki.lookup_exact(rp, include_inflections=False)
                modern_hits = [e for e in raw_hits if not e.is_archaic and e.pos not in {"prefix", "suffix", "affix"}]
                if not modern_hits:
                    continue
                # Check if rp is purely an adjectival noun normalized to its base adjective (e.g. Kranker -> krank)
                is_pure_adj_noun = all(e.morph.get("adjectival") for e in modern_hits)
                # Check if rp -> res is a legitimate participial, agent-noun, verbal-noun, or orthographic-variant link
                fofs = wiki.resolve_form_of_exact(rp, skip_archaic=True)
                matching_fof = [m for m in fofs if m.lemma == res]
                is_legit_morph = bool(
                    is_pure_adj_noun
                    or any(set(m.tags) & legit_fof_tags for m in matching_fof)
                    or all(
                        any(
                            g.lower().startswith(("agent noun of", "past participle of", "present participle of", "alternative form of"))
                            for g in e.glosses
                        )
                        for e in modern_hits
                        if e.glosses
                    )
                )
                rec = {
                    "word": it["canonical_key"],
                    "pos": it["position"],
                    "raw_part": rp,
                    "raw_part_wiki_poses": sorted({e.pos for e in modern_hits}),
                    "resolved_part": res,
                    "resolved_key": p.get("canonical_key", ""),
                    "resolved_gloss": p.get("part_gloss", ""),
                    "status": p.get("status", ""),
                }
                if is_legit_morph and rp not in lex_by_exact:
                    legit_rewrites.append(rec)
                else:
                    genuine_hijacks.append(rec)

        report["C07_lookup_order_hijacks"] = {
            "genuine_hijacks_count": len(genuine_hijacks),
            "genuine_hijacks": genuine_hijacks,
            "legitimate_morph_rewrites_excluded_count": len(legit_rewrites),
        }

        # =====================================================================
        # C08 & C09: Homograph Blindness, ein- -> article, ab- -> adj,
        #            is_modern_standalone_word() fallback, _BOUND_PREFIXES
        # =====================================================================
        ein_numeral_lemmas = {
            "einfach",
            "einsam",
            "einstimmig",
            "einzeln",
            "einzig",
            "Einheit",
            "einheitlich",
            "vereinbaren",
            "vereinen",
            "ähnlich",
        }
        ein_article_links: list[dict[str, Any]] = []
        ab_adj_links: list[dict[str, Any]] = []
        multi_entry_targets: list[dict[str, Any]] = []
        multi_lex_lemmas = {w for w, lst in lex_by_exact.items() if len(lst) >= 2}

        for it in items:
            for p in it["lexical_parts"]:
                pk = p.get("canonical_key", "")
                if pk == "ein|article|":
                    ein_article_links.append(
                        {
                            "word": it["canonical_key"],
                            "pos": it["position"],
                            "raw_part": p.get("raw_part") or p.get("part"),
                            "template": it["template_name"],
                            "is_numeral_sense": it["lemma"] in ein_numeral_lemmas,
                        }
                    )
                elif pk == "ab|adj|":
                    ab_adj_links.append({"word": it["canonical_key"], "pos": it["position"]})
                if p.get("part") in multi_lex_lemmas:
                    multi_entry_targets.append(
                        {
                            "word": it["canonical_key"],
                            "pos": it["position"],
                            "part": p.get("part"),
                            "chosen_key": pk,
                            "chosen_gloss": p.get("part_gloss", ""),
                        }
                    )

        fallback_prefix_hits: list[dict[str, Any]] = []
        bound_prefix_misfires: list[dict[str, Any]] = []
        for e in lex_entries:
            if e.pos in OPAQUE_FUNCTION_POS:
                continue
            for tmpl in e.etymology_templates:
                tname = tmpl.get("name", "")
                if tname not in _PREREQ_TEMPLATES:
                    continue
                args = tmpl.get("args") or {}
                if args.get("1") != "de":
                    continue
                raw_items = []
                idx = 2
                while str(idx) in args:
                    v = _clean_template_arg(str(args[str(idx)] or ""))
                    if v:
                        raw_items.append(v)
                    idx += 1
                if len(raw_items) < 2:
                    continue
                for i, item_tok in enumerate(raw_items):
                    is_pref_slot = (tname in {"prefix", "pre", "confix", "con"} and i == 0) or item_tok.endswith("-")
                    if is_pref_slot and not (item_tok.startswith("-") and item_tok.endswith("-")):
                        bare = item_tok.rstrip("-")
                        low = bare.lower()
                        if len(bare) >= 2 and low not in _BOUND_PREFIXES:
                            in_lex = (bare in lex_by_exact) or (low in lex_by_exact)
                            curr_ok = in_lex or wiki.is_modern_standalone_word(low) or wiki.is_modern_standalone_word(bare)
                            strict_exact_ok = in_lex or bool(
                                [x for x in wiki.lookup_exact(low, include_inflections=False) if not x.is_archaic and x.pos not in {"prefix", "suffix", "affix", "interfix", "name"}]
                            ) or bool(
                                [x for x in wiki.lookup_exact(bare, include_inflections=False) if not x.is_archaic and x.pos not in {"prefix", "suffix", "affix", "interfix", "name"}]
                            )
                            if curr_ok and not strict_exact_ok:
                                fallback_prefix_hits.append(
                                    {
                                        "word": e.canonical_key,
                                        "template": tname,
                                        "raw_token": item_tok,
                                        "bare": bare,
                                        "plan_parts": [p["part"] for p in by_ckey[e.canonical_key]["lexical_parts"]],
                                    }
                                )
                    # Strictly capitalized standalone noun swallowed by lowercase _BOUND_PREFIXES at i==0
                    if (
                        i == 0
                        and item_tok[0].isupper()
                        and not item_tok.startswith("-")
                        and not item_tok.endswith("-")
                        and item_tok.lower() in _BOUND_PREFIXES
                        and (item_tok in lex_by_exact)
                        and (f"{item_tok}-" in by_ckey[e.canonical_key]["bound_affixes"])
                    ):
                        bound_prefix_misfires.append(
                            {
                                "word": e.canonical_key,
                                "template": tname,
                                "token": item_tok,
                                "lex_matches": [x.canonical_key for x in lex_by_exact[item_tok]],
                                "plan_affixes": by_ckey[e.canonical_key]["bound_affixes"],
                            }
                        )

        seen_fb = set()
        dedup_fb = []
        for x in fallback_prefix_hits:
            k = (x["word"], x["bare"])
            if k not in seen_fb:
                seen_fb.add(k)
                dedup_fb.append(x)

        report["C08_C09_homographs_and_prefixes"] = {
            "ein_article_total": len(ein_article_links),
            "ein_article_directional_prefix": sum(1 for x in ein_article_links if not x["is_numeral_sense"]),
            "ein_article_numeral_sense": sum(1 for x in ein_article_links if x["is_numeral_sense"]),
            "ein_article_directional_words": [x["word"] for x in ein_article_links if not x["is_numeral_sense"]],
            "ein_article_numeral_words": [x["word"] for x in ein_article_links if x["is_numeral_sense"]],
            "ab_adj_total": len(ab_adj_links),
            "specific_homograph_checks": {
                "Umstellung": by_ckey.get("Umstellung|noun|f", {}).get("lexical_parts"),
                "Bandbreite": by_ckey.get("Bandbreite|noun|f", {}).get("lexical_parts"),
                "Achtelfinale": by_ckey.get("Achtelfinale|noun|n", {}).get("lexical_parts"),
                "achten": by_ckey.get("achten|verb|insep", {}).get("lexical_parts"),
                "Alltag": by_ckey.get("Alltag|noun|m", {}).get("lexical_parts"),
                "Generalsekretär": by_ckey.get("Generalsekretär|noun|m", {}).get("lexical_parts"),
                "Urkunde": by_ckey.get("Urkunde|noun|f", {}).get("lexical_parts"),
                "abhängen_apkg_def": html.unescape(apkg["notes_by_ckey"].get("abhängen|verb|sep", {}).get("Definition", "")),
            },
            "is_modern_standalone_fallback_hits_count": len(dedup_fb),
            "is_modern_standalone_fallback_hits": dedup_fb,
            "bound_prefixes_capitalized_misfires_count": len(bound_prefix_misfires),
            "bound_prefixes_capitalized_misfires": bound_prefix_misfires,
            "multi_entry_lex_targets_count": len(multi_entry_targets),
        }

        # =====================================================================
        # C10: Missed Wiktionary Templates [REQ-ROOT-01]
        # =====================================================================
        missed_by_tmpl: dict[str, list[dict[str, Any]]] = defaultdict(list)
        surf_inversions: list[dict[str, Any]] = []
        surf_missing_promotable: list[dict[str, Any]] = []
        com_plus_entries: list[dict[str, Any]] = []
        ety_compound_entries: list[dict[str, Any]] = []
        deverbal_inversions: list[dict[str, Any]] = []
        backform_inversions: list[dict[str, Any]] = []

        for e in lex_entries:
            if e.pos in OPAQUE_FUNCTION_POS:
                continue
            it = by_ckey[e.canonical_key]
            if it["kind"] != "simple":
                continue
            seen_cats: set[str] = set()
            for tmpl in e.etymology_templates:
                tname = tmpl.get("name", "")
                args = tmpl.get("args") or {}
                if tname in {"surf", "surface analysis"}:
                    if "surf" not in seen_cats:
                        ext = _extract_surf_template(e.lemma, tmpl, lex_by_exact, wiki)
                        if ext is not None:
                            seen_cats.add("surf")
                            missed_by_tmpl["surf"].append({"key": e.canonical_key, "pos": it["position"], "parts": ext[0], "affixes": ext[1]})
                            for rp in ext[0]:
                                m, res = _resolve_part_in_lexicon(rp, lex_by_exact, wiki)
                                if m is not None and m.canonical_key != e.canonical_key:
                                    p_pos = pos_by_ckey[m.canonical_key]
                                    if p_pos > it["position"]:
                                        surf_inversions.append(
                                            {"word": e.canonical_key, "word_pos": it["position"], "root": m.canonical_key, "root_pos": p_pos}
                                        )
                                elif m is None:
                                    we2 = _resolve_missing_wiki_entry(res, wiki)
                                    if we2 is not None:
                                        fr = leip["fixed_corr_rank"].get(we2.word)
                                        rr = leip["raw_rank"].get(we2.word)
                                        if (rr and rr <= 15_000) or (fr and fr <= 15_000):
                                            ck2 = make_canonical_key(we2.word, we2.pos, we2.disambiguator)
                                            surf_missing_promotable.append(
                                                {
                                                    "word": e.canonical_key,
                                                    "root": ck2,
                                                    "already_in_plan": ck2 in by_ckey,
                                                    "raw_rank": rr,
                                                    "fixed_corr_rank": fr,
                                                }
                                            )
                elif tname in {"com+", "af+", "pre+", "suf+"} and args.get("1") == "de":
                    if "plus_tmpl" not in seen_cats:
                        ext = _extract_from_template(e.lemma, tmpl, lex_by_exact, wiki)
                        if ext:
                            seen_cats.add("plus_tmpl")
                            com_plus_entries.append({"key": e.canonical_key, "pos": it["position"], "tname": tname, "parts": ext[0]})
                            missed_by_tmpl["com+"].append({"key": e.canonical_key, "pos": it["position"], "parts": ext[0]})
                elif tname in {"ety", "etymon"} and args.get("1") == "de":
                    vals = [str(args.get(str(i), "")) for i in range(2, 15) if str(i) in args]
                    if any(v in {":af", ":com", ":pre", ":suf", ":confix", ":compound", ":affix"} for v in vals):
                        if "ety" not in seen_cats:
                            seen_cats.add("ety")
                            ety_compound_entries.append({"key": e.canonical_key, "pos": it["position"], "tname": tname, "args": vals})
                            missed_by_tmpl["ety_af_com"].append({"key": e.canonical_key, "pos": it["position"], "args": vals})
                elif tname == "deverbal" and args.get("1") == "de":
                    if "deverbal" not in seen_cats:
                        seen_cats.add("deverbal")
                        base = _clean_template_arg(str(args.get("2", "")))
                        missed_by_tmpl["deverbal"].append({"key": e.canonical_key, "pos": it["position"], "base": base})
                        m, _ = _resolve_part_in_lexicon(base, lex_by_exact, wiki)
                        if m is not None and m.canonical_key != e.canonical_key and pos_by_ckey[m.canonical_key] > it["position"]:
                            deverbal_inversions.append({"word": e.canonical_key, "word_pos": it["position"], "root": m.canonical_key, "root_pos": pos_by_ckey[m.canonical_key]})
                elif tname in {"back-form", "back-formation", "bf", "back formation", "backformation"} and args.get("1") == "de":
                    if "back-form" not in seen_cats:
                        seen_cats.add("back-form")
                        base = _clean_template_arg(str(args.get("2", "")))
                        missed_by_tmpl["back-form"].append({"key": e.canonical_key, "pos": it["position"], "base": base})
                        m, _ = _resolve_part_in_lexicon(base, lex_by_exact, wiki)
                        if m is not None and m.canonical_key != e.canonical_key and pos_by_ckey[m.canonical_key] > it["position"]:
                            backform_inversions.append({"word": e.canonical_key, "word_pos": it["position"], "root": m.canonical_key, "root_pos": pos_by_ckey[m.canonical_key]})
                elif tname in {"nominalization", "nom"} and args.get("1") == "de":
                    if "nominalization" not in seen_cats:
                        seen_cats.add("nominalization")
                        missed_by_tmpl["nominalization"].append({"key": e.canonical_key, "pos": it["position"], "base": str(args.get("2", ""))})

        com_plus_keys = {x["key"] for x in com_plus_entries}
        ety_keys = {x["key"] for x in ety_compound_entries}
        report["C10_missed_templates"] = {
            "surf_simple_core_count": len(missed_by_tmpl["surf"]),
            "surf_direct_inversions_count": len(surf_inversions),
            "surf_direct_inversions_sample": surf_inversions[:15],
            "surf_missing_from_lexicon_15k_unique_roots": sorted({x["root"] for x in surf_missing_promotable}),
            "surf_missing_from_plan_15k_unique_roots": sorted({x["root"] for x in surf_missing_promotable if not x["already_in_plan"]}),
            "com_plus_count": len(com_plus_entries),
            "com_plus_entries": com_plus_entries,
            "ety_etymon_af_com_count": len(ety_compound_entries),
            "ety_etymon_af_com_entries": ety_compound_entries,
            "com_plus_and_ety_overlap_count": len(com_plus_keys & ety_keys),
            "com_plus_and_ety_union_count": len(com_plus_keys | ety_keys),
            "deverbal_count": len(missed_by_tmpl["deverbal"]),
            "deverbal_inversions_count": len(deverbal_inversions),
            "back_form_count": len(missed_by_tmpl["back-form"]),
            "back_form_inversions_count": len(backform_inversions),
            "nominalization_count": len(missed_by_tmpl["nominalization"]),
        }

        # =====================================================================
        # C11: Foreign-Language Leaks, Circumfixes, Slash Alts, Unhyphenated Suffixes
        # =====================================================================
        raw_colon_leaks: list[dict[str, Any]] = []
        lang_arg_foreign_leaks: list[dict[str, Any]] = []
        structural_syntax_leaks: list[dict[str, Any]] = []

        for e in lex_entries:
            it = by_ckey[e.canonical_key]
            if not it["lexical_parts"]:
                continue
            for p in it["lexical_parts"]:
                part_str = p.get("part", "")
                if LANG_PREFIX_RE.match(part_str):
                    raw_colon_leaks.append({"word": e.canonical_key, "pos": it["position"], "part": part_str, "status": p.get("status")})
                if " " in part_str or "/" in part_str or (
                    part_str in KNOWN_UNHYPHENATED_SUFFIXES and p.get("status") in {"archaic_or_bound", "skipped_low_freq"}
                ):
                    structural_syntax_leaks.append(
                        {"word": e.canonical_key, "pos": it["position"], "part": part_str, "status": p.get("status"), "kind": it["kind"]}
                    )
            seen_lang_leak: set[tuple[str, str]] = set()
            for tmpl in e.etymology_templates:
                if tmpl.get("name") != it["template_name"]:
                    continue
                args = tmpl.get("args") or {}
                if args.get("1") != "de":
                    continue
                for slot_i in range(1, 6):
                    lk = f"lang{slot_i}"
                    if lk in args and args[lk] and args[lk] != "de":
                        tok = _clean_template_arg(str(args.get(str(slot_i + 1), "")))
                        if tok and (args[lk], tok) not in seen_lang_leak and any(
                            (p.get("raw_part") or p.get("part")) == tok or p.get("part") == tok
                            for p in it["lexical_parts"]
                        ):
                            seen_lang_leak.add((args[lk], tok))
                            lang_arg_foreign_leaks.append(
                                {
                                    "word": e.canonical_key,
                                    "pos": it["position"],
                                    "lang": args[lk],
                                    "token": tok,
                                    "template": it["template_name"],
                                }
                            )

        report["C11_syntax_and_foreign_leaks"] = {
            "raw_colon_lang_prefix_leaks_count": len(raw_colon_leaks),
            "raw_colon_lang_prefix_leaks": raw_colon_leaks,
            "langN_foreign_arg_leaks_count": len(lang_arg_foreign_leaks),
            "langN_foreign_arg_leaks": lang_arg_foreign_leaks,
            "structural_syntax_leaks_count": len(structural_syntax_leaks),
            "structural_syntax_leaks": structural_syntax_leaks,
        }

        # =====================================================================
        # C12: Multi-Template Selection Bugs
        # =====================================================================
        multi_tmpl_cases: list[dict[str, Any]] = []
        for e in lex_entries:
            if e.pos in OPAQUE_FUNCTION_POS:
                continue
            valid_tmpls = []
            for tmpl in e.etymology_templates:
                tname = tmpl.get("name", "")
                if tname not in _PREREQ_TEMPLATES:
                    continue
                ext = _extract_from_template(e.lemma, tmpl, lex_by_exact, wiki)
                if ext is not None:
                    valid_tmpls.append((tname, ext))
            if len(valid_tmpls) >= 2:
                it = by_ckey[e.canonical_key]
                multi_tmpl_cases.append(
                    {
                        "word": e.canonical_key,
                        "pos": it["position"],
                        "chosen_parts": [p["part"] for p in it["lexical_parts"]],
                        "chosen_statuses": [p["status"] for p in it["lexical_parts"]],
                        "chosen_affixes": it["bound_affixes"],
                        "candidates": [{"tname": tn, "lex": ex[0], "aff": ex[1]} for tn, ex in valid_tmpls],
                    }
                )

        report["C12_multi_template_selection"] = {
            "entries_with_ge2_prereq_templates": len(multi_tmpl_cases),
            "notable_cases": [
                x for x in multi_tmpl_cases
                if any(st in {"archaic_or_bound", "skipped_low_freq"} for st in x["chosen_statuses"])
                or x["word"]
                in {
                    "aufmerksam|adj|",
                    "verpflichten|verb|insep",
                    "langweilig|adj|",
                    "vermuten|verb|insep",
                    "Entwickler|noun|m",
                    "Ausbildung|noun|f",
                    "kennzeichnen|verb|insep",
                    "Anführer|noun|m",
                }
            ],
        }

        # =====================================================================
        # C13: PartsHTML Prefix Ordering, Blank Glosses, Excluded-Root Story,
        #      and Empty Story with Non-Empty StorySource
        # =====================================================================
        prefix_after_root_cards: list[str] = []
        blank_gloss_cells: list[dict[str, Any]] = []
        blank_gloss_by_status = Counter()
        excluded_root_empty_story: list[dict[str, Any]] = []
        empty_story_with_source: list[str] = []

        for it in items:
            ck = it["canonical_key"]
            fmap = apkg["notes_by_ckey"].get(ck, {})
            parts_html = fmap.get("PartsHTML", "")
            story = html.unescape(fmap.get("Story", "")).strip()
            story_src = html.unescape(fmap.get("StorySource", "")).strip()

            if not story and story_src:
                empty_story_with_source.append(ck)

            excl_parts = [p for p in it["lexical_parts"] if p["status"] in {"skipped_low_freq", "skipped_opaque", "archaic_or_bound"}]
            if excl_parts and not story:
                excluded_root_empty_story.append({"word": ck, "pos": it["position"], "excluded_parts": excl_parts})

            if parts_html:
                cells = PART_CELL_RE.findall(parts_html)
                words_in_cells = [html.unescape(w) for w, _ in cells]
                glosses_in_cells = [html.unescape(g).strip() for _, g in cells]
                seen_root = False
                has_prefix_after_root = False
                for w_cell, g_cell in zip(words_in_cells, glosses_in_cells):
                    is_prefix = w_cell.endswith("-") and not w_cell.startswith("-") and g_cell == "affix"
                    is_suffix = w_cell.startswith("-") and g_cell == "affix"
                    if not is_prefix and not is_suffix:
                        seen_root = True
                    elif is_prefix and seen_root:
                        has_prefix_after_root = True
                    if not g_cell:
                        st = "unknown"
                        for p in it["lexical_parts"]:
                            if p["part"] == w_cell:
                                st = p["status"]
                                break
                        blank_gloss_by_status[st] += 1
                        blank_gloss_cells.append({"word": ck, "pos": it["position"], "part": w_cell, "status": st})
                if has_prefix_after_root:
                    prefix_after_root_cards.append(ck)

        report["C13_parts_html_and_story"] = {
            "prefix_after_root_cards": len(prefix_after_root_cards),
            "prefix_after_root_samples": prefix_after_root_cards[:10],
            "blank_gloss_cells_total": len(blank_gloss_cells),
            "blank_gloss_cards_unique": len({x["word"] for x in blank_gloss_cells}),
            "blank_gloss_by_status": dict(blank_gloss_by_status),
            "excluded_root_empty_story_count": len(excluded_root_empty_story),
            "excluded_root_empty_story": excluded_root_empty_story,
            "empty_story_with_nonempty_source_count": len(empty_story_with_source),
        }

        # =====================================================================
        # C14: PrerequisiteFor Queue Position Parity [REQ-CARD-13]
        # Reconciles displayed <=3 labels (27 notes >=200) vs all dependents (29 notes >=200)
        # =====================================================================
        prereq_for_notes = 0
        prereq_for_labels_total = 0
        prereq_for_labels_mismatched = 0
        prereq_for_notes_ge_200_displayed = 0
        prereq_for_notes_ge_200_all_deps = 0
        max_prereq_off = 0
        prereq_for_worst: list[dict[str, Any]] = []

        pos_by_lemma_rank: dict[tuple[str, int], int] = {
            (it["lemma"], it["freq_rank"]): it["position"]
            for it in items
            if it["freq_rank"] is not None
        }
        for it in items:
            ck = it["canonical_key"]
            pf = html.unescape(apkg["notes_by_ckey"].get(ck, {}).get("PrerequisiteFor", "")).strip()
            if not pf:
                continue
            prereq_for_notes += 1
            note_max_diff_displayed = 0
            for tok in [t.strip() for t in pf.split(",") if t.strip()]:
                if tok.startswith("+") and tok.endswith("more"):
                    continue
                m = PREREQ_REF_RE.match(tok)
                if not m:
                    continue
                prereq_for_labels_total += 1
                dep_lemma = m.group(1)
                shown_num = int(m.group(2))
                actual_pos = pos_by_lemma_rank.get((dep_lemma, shown_num))
                if actual_pos is not None and actual_pos != shown_num:
                    prereq_for_labels_mismatched += 1
                    diff = abs(actual_pos - shown_num)
                    note_max_diff_displayed = max(note_max_diff_displayed, diff)
                    max_prereq_off = max(max_prereq_off, diff)
                    prereq_for_worst.append(
                        {
                            "root": ck,
                            "root_pos": it["position"],
                            "dep_lemma": dep_lemma,
                            "shown_rank": shown_num,
                            "actual_pos": actual_pos,
                            "diff": diff,
                        }
                    )
            if note_max_diff_displayed >= 200:
                prereq_for_notes_ge_200_displayed += 1
            all_dep_diffs = [
                abs(d["position"] - d["freq_rank"])
                for d in dependents_by_pk.get(ck, [])
                if d["freq_rank"] is not None
            ]
            if all_dep_diffs and max(all_dep_diffs) >= 200:
                prereq_for_notes_ge_200_all_deps += 1

        report["C14_prerequisite_for"] = {
            "notes_with_prerequisite_for": prereq_for_notes,
            "labels_with_number_total": prereq_for_labels_total,
            "labels_mismatched_total": prereq_for_labels_mismatched,
            "notes_off_by_ge_200_displayed": prereq_for_notes_ge_200_displayed,
            "notes_off_by_ge_200_all_dependents": prereq_for_notes_ge_200_all_deps,
            "max_position_error": max_prereq_off,
            "worst_10": sorted(prereq_for_worst, key=lambda x: -x["diff"])[:10],
        }

        # =====================================================================
        # C15: .apkg Subdeck Topological & cards.due Parity [REQ-ROOT-10]
        # =====================================================================
        plan_seq = [it["canonical_key"] for it in items]
        expected_prod_seq = [it["canonical_key"] for it in items if it["make_prod"]]
        recog_exact_parity = apkg["recog_seq"] == plan_seq and apkg["recog_dues_contiguous"]
        prod_exact_parity = apkg["prod_seq"] == expected_prod_seq and apkg["prod_dues_contiguous"]

        recog_topo_viols = 0
        prod_topo_viols = 0
        for it in items:
            ck = it["canonical_key"]
            rd = apkg["recog_due_by_ckey"].get(ck)
            pd = apkg["prod_due_by_ckey"].get(ck)
            for pk in it["prereq_keys"]:
                prd = apkg["recog_due_by_ckey"].get(pk)
                if rd is not None and (prd is None or prd >= rd):
                    recog_topo_viols += 1
                ppd = apkg["prod_due_by_ckey"].get(pk)
                if pd is not None and ppd is not None and ppd >= pd:
                    prod_topo_viols += 1

        report["C15_apkg_parity"] = {
            "recog_cards": len(apkg["recog_seq"]),
            "prod_cards": len(apkg["prod_seq"]),
            "make_prod_false_items": [it["canonical_key"] for it in items if not it["make_prod"]],
            "recog_dues_contiguous": apkg["recog_dues_contiguous"],
            "prod_dues_contiguous": apkg["prod_dues_contiguous"],
            "recog_exact_sequence_parity": recog_exact_parity,
            "prod_exact_sequence_parity": prod_exact_parity,
            "recog_topo_violations": recog_topo_viols,
            "prod_topo_violations": prod_topo_viols,
        }

        # =====================================================================
        # C16: Pulled-Forward Core Entries Semantic Drift & OPAQUE_FUNCTION_POS
        # =====================================================================
        pulled_items = [it for it in items if it["origin"] == "pulled_forward"]
        pulled_in_fossil = [it["canonical_key"] for it in pulled_items if it["lemma"] in _OPAQUE_FOSSIL_ROOTS]
        opaque_blocked = [
            {"key": e.canonical_key, "pos": e.pos}
            for e in lex_entries
            if e.pos in OPAQUE_FUNCTION_POS and any(t.get("name") in _PREREQ_TEMPLATES for t in e.etymology_templates)
        ]
        report["C16_pulled_and_function_pos"] = {
            "pulled_forward_total": len(pulled_items),
            "pulled_forward_in_opaque_fossil_list": pulled_in_fossil,
            "zusammen_entry": {
                "pos": by_ckey["zusammen|adj|"]["pos"] if "zusammen|adj|" in by_ckey else None,
                "lexical_parts": by_ckey["zusammen|adj|"]["lexical_parts"] if "zusammen|adj|" in by_ckey else None,
            },
            "opaque_function_pos_with_prereq_templates": len(opaque_blocked),
            "opaque_function_pos_by_pos": dict(Counter(x["pos"] for x in opaque_blocked)),
        }

        # =====================================================================
        # C17: Static Code Audit of verify.py, order.py, export_apkg.py, cli.py
        # =====================================================================
        verify_src = (REPO / "src" / "anki_german" / "verify.py").read_text(encoding="utf-8")
        order_src = (REPO / "src" / "anki_german" / "order.py").read_text(encoding="utf-8")
        export_src = (REPO / "src" / "anki_german" / "export_apkg.py").read_text(encoding="utf-8")
        cli_src = (REPO / "src" / "anki_german" / "cli.py").read_text(encoding="utf-8")

        report["C17_code_and_cli_gates"] = {
            "verify_has_98pct_example_slack": "min_example_rate: float = 0.98" in verify_src,
            "verify_has_98pct_quote_slack": "min_quote_rate: float = 0.98" in verify_src,
            "verify_checks_prod_due_topo": "prod_due" in verify_src,
            "verify_checks_a1_floor": "a1_floor" in verify_src,
            "verify_checks_lead_time": "lead_gap" in verify_src or "lead_time" in verify_src,
            "verify_checks_chain_depth": "max_depth" in verify_src or "chain_depth" in verify_src,
            "verify_checks_prerequisite_for": "PrerequisiteFor" in verify_src,
            "verify_checks_parts_html": "PartsHTML" in verify_src,
            "verify_checks_story_source_empty_when_story_empty": "empty_story" in verify_src and "StorySource" in verify_src,
            "export_guards_story_source_on_nonempty_story": "story_text" in (
                next((ln for ln in export_src.splitlines() if "story_source =" in ln), "")
            ),
            "order_has_deck_wide_depth_3_cap": bool(
                re.search(r"max_depth\s*[:=]\s*3|deck_max_depth", order_src)
            ),
            "cli_has_inspect_order": "inspect-order" in cli_src,
            "deck_order_yaml_exists": (REPO / "deck" / "order.yaml").exists(),
        }

        # =====================================================================
        # C18: Post-Remediation Added Root Count Scenario Estimate (Map #1 Fog)
        # Reflects 3-agent consensus exclusions (3/3), fixed Pass-2 <= 15,000,
        # and newly unlocked <= 15,000 roots from recursion + F07/F05/F12.
        # =====================================================================
        unanimous_3of3_semantic_or_quality_drops = {
            # Unanimous 3/3 semantic drift / non-transparent / register / homograph exclusions inside <=15k:
            "edel|adj|",
            "Anstalt|noun|f",
            "währen|verb|insep",
            "winden|verb|insep",
            "wischen|verb|insep",
            "Glied|noun|n",
            "Fang|noun|m",
            "Sucht|noun|f",
            "Gut|noun|n",
            "Selbst|noun|n",
            "Leiden|noun|n",
            "Funke|noun|m",
            "Gunst|noun|f",
            "missen|verb|insep",
            "fechten|verb|insep",
            "wüst|adj|",
            "vergewaltigen|verb|insep",
            "Mahl|noun|n",
            "Weib|noun|n",
            "vorder|adj|",
            "Gemüt|noun|n",
        }
        contested_roots = {"Tritt|noun|m", "fernsehen|verb|sep"}  # 2/3 contested -> Ticket #12

        dropped_3of3 = set()
        for r in added_audit_rows:
            ck = r["canonical_key"]
            if ck in contested_roots:
                continue
            if (
                "FIXED_CORR_GT_15K" in r["flags"]
                or "VOCAB_PARTICIPIAL_FILTER_CONTRADICTION" in r["flags"]
                or r["all_senses_hard_bad"]
                or r["no_predicative"]
                or ck in unanimous_3of3_semantic_or_quality_drops
            ):
                dropped_3of3.add(ck)

        # Surviving current Added Roots (excl. the 2 contested roots counted separately)
        surviving_unanimous = len(added_audit_rows) - len(dropped_3of3) - len(contested_roots)

        # New <=15k roots unlocked by fixing:
        # - REQ-ROOT-05 recursion: staunen (#5,383), zögern (#5,148), Gier (#7,908 via surf)
        # - F07 lookup hijacks: betrügen (#7,014), dichten (#7,990)
        # - F05 headword qualifier: Automat (restored from archaic_or_bound; Herz goes to Core)
        # - F12 com+/ety: Hub (#12,548 for Hubschrauber)
        # - F12 transparent surf candidates (Fleiß, Sorgfalt, haften, verfassen, würdig, abrechnen, etc.)
        unlocked_non_surf = sorted(
            [
                "staunen|verb|insep",
                "zögern|verb|insep",
                "Gier|noun|f",
                "betrügen|verb|insep",
                "dichten|verb|insep",
                "Automat|noun|m",
                "Hub|noun|m",
            ]
        )
        surf_new_15k_unfiltered = sorted(
            {
                x["root"]
                for x in surf_missing_promotable
                if not x["already_in_plan"]
                and x["fixed_corr_rank"] is not None
                and x["fixed_corr_rank"] <= 15_000
            }
        )
        # Illustrative transparent subset of surf_new_15k (excluding opaque Kanzel/Sieb/Tracht/Bote/bedingen/resultieren)
        surf_new_transparent_est = [
            r for r in surf_new_15k_unfiltered
            if r not in {"Kanzel|noun|f", "Sieb|noun|n", "Tracht|noun|f", "Bote|noun|m", "bedingen|verb|insep", "resultieren|verb|insep"}
        ]

        report["C18_added_root_projection"] = {
            "note": "Illustrative scenario projection based on 3-agent consensus exclusions + fixed Pass-2 <=15,000 + unlocked roots; exact final count depends on Ticket #6 Core rebuild and Ticket #12 sign-off.",
            "current_added_roots": len(added_audit_rows),
            "dropped_3of3_or_moved_to_core": len(dropped_3of3),
            "contested_for_ticket_12": sorted(contested_roots),
            "surviving_unanimous_added_roots": surviving_unanimous,
            "unlocked_non_surf_le_15k": unlocked_non_surf,
            "surf_new_15k_unfiltered": surf_new_15k_unfiltered,
            "surf_new_transparent_est": surf_new_transparent_est,
            "projected_range_min": surviving_unanimous + len(unlocked_non_surf),
            "projected_range_max": surviving_unanimous + len(contested_roots) + len(unlocked_non_surf) + len(surf_new_transparent_est),
        }

        return report
    finally:
        wiki.close()


def print_summary(rep: dict[str, Any]) -> None:
    print("=== WAYFINDER TICKET #5 DETERMINISTIC AUDIT SUMMARY (VERIFIED v3) ===")
    print(f"Plan items: {rep['counts']}")
    print("\n[C01] A1 Floor (#0001-#0100):")
    print(f"  non-core in top 100: {rep['C01_a1_floor']['non_core_in_top_100']}")
    print(f"  top 100 items with prereqs: {rep['C01_a1_floor']['top_100_items_with_prereqs']}")

    c2 = rep["C02_lead_time"]
    print("\n[C02] Strict Lead Time >= 80:")
    print(f"  Plan/Recog violations: {c2['plan_violations_total']} / {c2['promoted_or_added_total']} "
          f"(pulled_forward={c2['plan_violations_pulled_forward']}, added_missing={c2['plan_violations_added_missing']})")
    print(f"    Early A1-clamp (eff_rank<=100): {c2['early_a1_clamp_violations']} | Late rank-drift: {c2['late_rank_drift_violations']} | min={c2['min_lead_time']}")
    print(f"    Histogram: {c2['histogram']}")
    print(f"  02 Production violations: {c2['prod_subdeck_violations_total']} (extra from MakeProd=False: {len(c2['prod_extra_violations'])})")

    c3 = rep["C03_recursive_added_roots"]
    print("\n[C03] Recursive Added Roots:")
    print(f"  Decomposable: {c3['decomposable_via_prereq_templates']} (_PREREQ_TEMPLATES) + {c3['decomposable_via_surf_only']} (surf-only) + {c3['decomposable_via_ety_only']} (ety-only) = {c3['decomposable_total_incl_ety']} / {c3['total_added_roots']}")
    print(f"  Added roots with PartsHTML in .apkg: {c3['added_roots_with_parts_html_in_apkg']}")
    print(f"  Topological inversions: {c3['topological_inversions_count']}")
    for inv in c3["topological_inversions"]:
        print(f"    - {inv['added_root']} (#{inv['added_pos']}) BEFORE {inv['subroot']} (#{inv['subroot_pos']}) [delta={inv['delta']}]")
    print(f"  Short Lead Time (<80): {c3['short_lead_time']}")
    print(f"  Missing subroots (_PREREQ_TEMPLATES): {c3['missing_subroots_prereq_templates']}")
    print(f"  Missing subroots (surf-only): {c3['missing_subroots_surf_only']}")

    c4 = rep["C04_chain_depth"]
    print("\n[C04] Chain Depth Bounds:")
    print(f"  Current depth dist: {c4['current_depth_distribution']} (early>2: {len(c4['current_early_101_300_gt2'])}, deck>3: {len(c4['current_deck_gt3'])})")
    print(f"  With recursive Added Roots: {c4['with_recursive_added_depth_distribution']} (early>2: {len(c4['with_recursive_early_101_300_gt2'])}, deck>3: {len(c4['with_recursive_deck_gt3'])})")
    for x in c4["with_recursive_deck_gt3_after_fixing_ab"]:
        print(f"    - DEPTH {x['depth']} (even after fixing ab-): {' -> '.join(x['chain'])}")

    c56 = rep["C05_C06_added_roots_audit"]
    print("\n[C05/C06] Added Roots Frequency & Quality Audit (all 157):")
    print(f"  raw Leipzig >15k: {c56['raw_leipzig_gt_15k_excl_participial']} | vocab_corr >15k: {c56['vocab_corr_gt_15k_excl_participial']} | fixed_corr >15k: {c56['fixed_corr_gt_15k_excl_participial']}")
    print(f"  case-inflated (folded) >=5x: {c56['case_inflated_folded_5x_count']}")
    print(f"  ALL senses hard-bad tag: {c56['all_senses_hard_bad_count']} | soft-register tag: {c56['all_senses_soft_register_count']} | bound no-predicative: {c56['bound_no_predicative_count']}")
    print(f"  in _OPAQUE_FOSSIL_ROOTS: {c56['in_opaque_fossil_list']}")
    print(f"  vocab participial contradiction: {c56['vocab_participial_contradiction']}")

    c7 = rep["C07_lookup_order_hijacks"]
    print(f"\n[C07] Lookup Order Hijacks: {c7['genuine_hijacks_count']} genuine hijacks ({c7['legitimate_morph_rewrites_excluded_count']} legitimate morph rewrites excluded)")
    for h in c7["genuine_hijacks"]:
        print(f"    - {h['word']} (#{h['pos']}): {h['raw_part']} {h['raw_part_wiki_poses']} -> {h['resolved_key']} ({h['resolved_gloss']})")

    c89 = rep["C08_C09_homographs_and_prefixes"]
    print("\n[C08/C09] Homographs & Prefix Fallbacks:")
    print(f"  ein|article| total={c89['ein_article_total']} (directional={c89['ein_article_directional_prefix']}, numeral={c89['ein_article_numeral_sense']})")
    print(f"  ab|adj| total={c89['ab_adj_total']}")
    print(f"  is_modern_standalone_word() fallback hits: {c89['is_modern_standalone_fallback_hits_count']}")
    print(f"  _BOUND_PREFIXES capitalized misfires: {c89['bound_prefixes_capitalized_misfires_count']} -> {[x['word'] for x in c89['bound_prefixes_capitalized_misfires']]}")

    c10 = rep["C10_missed_templates"]
    print("\n[C10] Missed Wiktionary Templates (simple Core Entries):")
    print(f"  surf: {c10['surf_simple_core_count']} (direct inversions={c10['surf_direct_inversions_count']}, missing from plan <=15k={len(c10['surf_missing_from_plan_15k_unique_roots'])})")
    print(f"  com+: {c10['com_plus_count']} | ety/etymon: {c10['ety_etymon_af_com_count']} | overlap={c10['com_plus_and_ety_overlap_count']} | union={c10['com_plus_and_ety_union_count']}")
    print(f"  deverbal: {c10['deverbal_count']} (inversions={c10['deverbal_inversions_count']}) [3/3 Story-only]")
    print(f"  back-form: {c10['back_form_count']} (inversions={c10['back_form_inversions_count']}) [3/3 Story-only]")
    print(f"  nominalization: {c10['nominalization_count']}")

    c11 = rep["C11_syntax_and_foreign_leaks"]
    print("\n[C11] Foreign & Syntax Leaks:")
    print(f"  Raw lang: prefix leaks: {c11['raw_colon_lang_prefix_leaks_count']}")
    print(f"  langN != 'de' leaks: {c11['langN_foreign_arg_leaks_count']}")
    print(f"  Structural syntax leaks: {c11['structural_syntax_leaks_count']}")

    c12 = rep["C12_multi_template_selection"]
    print(f"\n[C12] Multi-template selection: {c12['entries_with_ge2_prereq_templates']} entries with >=2 templates, {len(c12['notable_cases'])} notable")

    c13 = rep["C13_parts_html_and_story"]
    print("\n[C13] PartsHTML & Story:")
    print(f"  Prefix rendered AFTER root: {c13['prefix_after_root_cards']} cards")
    print(f"  Blank gloss cells: {c13['blank_gloss_cells_total']} cells across {c13['blank_gloss_cards_unique']} cards {c13['blank_gloss_by_status']}")
    print(f"  Excluded-root cards with empty Story: {c13['excluded_root_empty_story_count']}")
    print(f"  Empty Story with non-empty StorySource: {c13['empty_story_with_nonempty_source_count']}")

    c14 = rep["C14_prerequisite_for"]
    print("\n[C14] PrerequisiteFor Queue Positions:")
    print(f"  Mismatched labels: {c14['labels_mismatched_total']} / {c14['labels_with_number_total']} across {c14['notes_with_prerequisite_for']} notes "
          f"(off >=200: {c14['notes_off_by_ge_200_displayed']} displayed / {c14['notes_off_by_ge_200_all_dependents']} all-deps, max err={c14['max_position_error']})")

    c15 = rep["C15_apkg_parity"]
    print("\n[C15] .apkg Parity:")
    print(f"  Recog={c15['recog_cards']} (contiguous={c15['recog_dues_contiguous']}, exact={c15['recog_exact_sequence_parity']}, topo_viols={c15['recog_topo_violations']}) | "
          f"Prod={c15['prod_cards']} (contiguous={c15['prod_dues_contiguous']}, exact={c15['prod_exact_sequence_parity']}, topo_viols={c15['prod_topo_violations']})")

    c16 = rep["C16_pulled_and_function_pos"]
    print("\n[C16] Pulled-Forward & OPAQUE_FUNCTION_POS:")
    print(f"  Pulled-forward in _OPAQUE_FOSSIL_ROOTS: {c16['pulled_forward_in_opaque_fossil_list']}")
    print(f"  OPAQUE_FUNCTION_POS with prereq templates: {c16['opaque_function_pos_with_prereq_templates']} {c16['opaque_function_pos_by_pos']}")

    c17 = rep["C17_code_and_cli_gates"]
    print(f"\n[C17] Code & CLI Gates: {c17}")

    c18 = rep["C18_added_root_projection"]
    print("\n[C18] Post-Remediation Added Root Scenario Estimate:")
    print(f"  Current={c18['current_added_roots']}, Dropped(3/3)={c18['dropped_3of3_or_moved_to_core']}, Contested={c18['contested_for_ticket_12']}, "
          f"Surviving(unanimous)={c18['surviving_unanimous_added_roots']}, +Unlocked(non-surf)={len(c18['unlocked_non_surf_le_15k'])}, "
          f"+Surf(transparent est)={len(c18['surf_new_transparent_est'])}, Range={c18['projected_range_min']}..{c18['projected_range_max']}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Deterministic audit script for Wayfinder Ticket #5")
    parser.add_argument("--data-dir", default=None, help="Path to data/ directory")
    parser.add_argument("--json", action="store_true", help="Emit full JSON report to stdout")
    parser.add_argument("--skip-kaikki", action="store_true", help="Skip streaming kaikki-german.jsonl.gz")
    args = parser.parse_args()

    data_dir = _resolve_data_dir(args.data_dir)
    report = run_audit(data_dir, include_kaikki=not args.skip_kaikki)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print_summary(report)


if __name__ == "__main__":
    main()
