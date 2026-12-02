#!/usr/bin/env python3
"""Deterministic audit script for Wayfinder Ticket #4:
Audit src/anki_german/wiktionary.py and shipped data/german-5000-roots-first.apkg
against REQ-CARD-02, REQ-CARD-03, REQ-CARD-04, and REQ-CODE-01.

Refined to incorporate all REQ-AUD-05 precision findings from 3 independent script verifiers.
Strictly read-only on repo/ data and source files.
"""

from __future__ import annotations

import argparse
import gzip
import html
import json
import re
import sqlite3
import sys
import tempfile
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[3]
if not (REPO / "src" / "anki_german").exists():
    REPO = Path.cwd()
sys.path.insert(0, str(REPO / "src"))

from anki_german.wiktionary import (  # noqa: E402
    _ARCHAIC_TAGS,
    _BAD_IPA_TAGS,
    _CASE_TABLES,
    _LEMMA_HEAD_TEMPLATES,
    _NOUN_GENDER_EXP_RE,
    WiktionaryIndex,
    _is_bad_form,
)
from wordfreq import zipf_frequency  # noqa: E402

APKG_PATH = REPO / "data" / "german-5000-roots-first.apkg"
WIKT_DB_PATH = REPO / "data" / "wiktionary_v2.db"
KAIKKI_GZ_PATH = REPO / "data" / "kaikki-german.jsonl.gz"
PLAN_PATH = REPO / "data" / "plan_5000.json"

STRICT_BAD_SENSE_TAGS = frozenset(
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
        "Swabia",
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

BAD_LEADING_PAREN_RE = re.compile(
    r"^\([^)]*(?:archaic|obsolete|dated|historical|rare|uncommon|dialect|switzerland|swiss|austria|austrian|southern|bavaria|swabia|proscribed|nonstandard|regional|colloquial|slang|vulgar|derogatory|misspelling)",
    re.I,
)


def load_apkg_notes() -> list[dict[str, str]]:
    with zipfile.ZipFile(APKG_PATH) as zf:
        db_name = "collection.anki21" if "collection.anki21" in zf.namelist() else "collection.anki2"
        with tempfile.TemporaryDirectory() as td:
            p = zf.extract(db_name, td)
            con = sqlite3.connect(p)
            models = json.loads(con.execute("SELECT models FROM col").fetchone()[0])
            model = next(iter(models.values()))
            fnames = [f["name"] for f in model["flds"]]
            notes = []
            for (flds_raw,) in con.execute("SELECT flds FROM notes"):
                vals = flds_raw.split("\x1f")
                notes.append(dict(zip(fnames, vals)))
            con.close()
    notes.sort(key=lambda n: int(n["QueueID"]))
    return notes


def load_plan() -> dict[str, dict[str, Any]]:
    data = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
    items = data["items"] if isinstance(data, dict) and "items" in data else data
    return {it["canonical_key"]: it for it in items}


def parse_conj_table(conj_html: str) -> tuple[dict[str, str], str]:
    rows = dict(
        re.findall(
            r'<tr><td class="pronoun">(.*?)</td><td class="form">(.*?)</td></tr>',
            conj_html,
        )
    )
    rows = {html.unescape(k): html.unescape(v) for k, v in rows.items()}
    m = re.search(r'<div class="conj-extra">(.*?)</div>', conj_html)
    extra = html.unescape(m.group(1)) if m else ""
    return rows, extra


def _extract_primary_gender_from_exp(word: str, exp: str) -> str:
    after_word = exp[len(word) :] if exp.startswith(word) else exp
    # Also allow optional parenthetical qualifier between headword and gender (e.g. "E-Mail (predominantly) f")
    after_word = re.sub(r"^\s*\([^)]*\)", "", after_word)
    m_g = _NOUN_GENDER_EXP_RE.match(after_word)
    return m_g.group(1) if m_g else ""


def load_kaikki_index(needed_words: set[str], apkg_keys: set[str]) -> tuple[dict[tuple[str, str], list[dict[str, Any]]], dict[str, Any]]:
    raw_by_wp: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)

    head_tpl_counts: Counter[str] = Counter()
    raw_tags_only_bad = 0
    merged_verb_person_live = 0
    merged_verb_person_skipped = 0

    fof_agg: dict[tuple[str, str, str], dict[str, Any]] = {}
    hw_leak_candidates: list[dict[str, Any]] = []
    hw_paren_before_gender: list[dict[str, Any]] = []
    all_bad_intersection_leaks: list[dict[str, Any]] = []
    db_pret_mismatches = 0

    fof_bad_tags = _ARCHAIC_TAGS | {"dialectal", "regional", "nonstandard", "rare"}
    hw_leak_bad_tags = (
        _ARCHAIC_TAGS
        | {
            "dialectal",
            "regional",
            "nonstandard",
            "proscribed",
            "rare",
            "uncommon",
            "Austria",
            "Austrian",
            "Switzerland",
            "Swiss",
            "Southern-Germany",
        }
    )

    with gzip.open(KAIKKI_GZ_PATH, "rt", encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            obj = json.loads(line)
            word = (obj.get("word") or "").strip()
            pos = (obj.get("pos") or "").strip()
            senses = obj.get("senses") or []
            hts = obj.get("head_templates") or []
            forms = obj.get("forms") or []

            if word in needed_words:
                raw_by_wp[(word, pos)].append(obj)

            for ht in hts:
                nm = ht.get("name", "")
                if nm.startswith("de-"):
                    head_tpl_counts[nm] += 1

            # raw_tags containing bad qualifiers absent from tags
            has_raw_bad = False
            for s in senses:
                stags = set(s.get("tags") or [])
                rtags = set(s.get("raw_tags") or [])
                if rtags:
                    for rt in rtags:
                        low = rt.lower()
                        if any(
                            k in low
                            for k in (
                                "archaic",
                                "obsolete",
                                "dated",
                                "austria",
                                "switzer",
                                "swiss",
                                "dialect",
                                "regional",
                                "vulgar",
                                "slang",
                                "derogatory",
                            )
                        ) and not (stags & STRICT_BAD_SENSE_TAGS):
                            has_raw_bad = True
                            break
            if has_raw_bad:
                raw_tags_only_bad += 1

            # Merged verb person tags (separating live indicative vs already-skipped subordinate/imperative)
            if pos == "verb":
                head_pasts = []
                pret_3s_or_1s = ""
                for fm in forms:
                    tset = set(fm.get("tags") or [])
                    if "indicative" in tset and "present" in tset:
                        persons = tset & {"first-person", "second-person", "third-person"}
                        if len(persons) > 1:
                            if tset & {"subordinate-clause", "subjunctive", "imperative", "multiword-construction", "infinitive"}:
                                merged_verb_person_skipped += 1
                            else:
                                merged_verb_person_live += 1
                    fstr = (fm.get("form") or "").strip()
                    if not fstr or fstr in {"-", "—", "no-table-tags"} or _is_bad_form(fm):
                        continue
                    if tset & {"table-tags", "inflection-template", "subordinate-clause", "subjunctive", "imperative", "multiword-construction", "infinitive"}:
                        continue
                    if tset == {"past"}:
                        head_pasts.append(fstr)
                    if not pret_3s_or_1s and "indicative" in tset and "preterite" in tset and "singular" in tset and ("third-person" in tset or "first-person" in tset):
                        pret_3s_or_1s = fstr
                if head_pasts and pret_3s_or_1s and pret_3s_or_1s not in head_pasts:
                    db_pret_mismatches += 1

            # form_of first-sense dedup bug
            seen_in_entry: set[tuple[str, str]] = set()
            for s in senses:
                stags = set(s.get("tags") or [])
                is_bad = bool(stags & fof_bad_tags)
                for fof in s.get("form_of") or []:
                    target = (fof.get("word") or "").strip()
                    if target and target != word:
                        k3 = (word, target, pos)
                        rec = fof_agg.get(k3)
                        if rec is None:
                            rec = {
                                "any_modern_in_kaikki": False,
                                "any_modern_kept_by_build_index": False,
                                "first_tags": sorted(stags),
                                "modern_tags": None,
                            }
                            fof_agg[k3] = rec
                        if not is_bad:
                            rec["any_modern_in_kaikki"] = True
                            if rec["modern_tags"] is None:
                                rec["modern_tags"] = sorted(stags)
                        k2 = (target, pos)
                        if k2 not in seen_in_entry:
                            seen_in_entry.add(k2)
                            if not is_bad:
                                rec["any_modern_kept_by_build_index"] = True

            # Headword-qualifier tag leakage on modern non-proper-name lemmas
            if senses and hts:
                exp0 = hts[0].get("expansion") or ""
                has_multi_ht = len(hts) > 1

                # Bonus check: parenthetical qualifier sitting right between headword and gender (breaks _NOUN_GENDER_EXP_RE)
                if pos == "noun" and exp0.startswith(word):
                    after = exp0[len(word) :]
                    if not _NOUN_GENDER_EXP_RE.match(after) and re.match(r"^\s*\([^)]+\)\s+(m|f|n|pl)\b", after):
                        zf_g = zipf_frequency(word, "de")
                        if zf_g >= 3.5:
                            hw_paren_before_gender.append({"word": word, "zipf": round(zf_g, 2), "head_expansion": exp0[:140]})

                intersect_tags: set[str] | None = None
                for s in senses:
                    stags = set(s.get("tags") or [])
                    intersect_tags = set(stags) if intersect_tags is None else (intersect_tags & stags)
                intersect_tags = intersect_tags or set()
                bad_in_all = intersect_tags & hw_leak_bad_tags

                if (
                    bad_in_all
                    and " " not in word
                    and not word.startswith("-")
                    and pos not in {"name", "suffix", "prefix", "affix", "character", "punct", "symbol"}
                ):
                    all_alt_or_form = all(
                        ({"alt-of", "form-of", "misspelling", "obsolete"} & set(s.get("tags") or []))
                        and (s.get("alt_of") or s.get("form_of") or "spelling of " in " ".join(s.get("glosses") or []).lower())
                        for s in senses
                    )
                    if not all_alt_or_form:
                        any_clean_raw_gloss = False
                        for s in senses:
                            rgs = s.get("raw_glosses") or s.get("glosses") or []
                            if not rgs:
                                continue
                            rg0 = rgs[0].strip()
                            rg_low = rg0.lower()
                            if any(
                                p in rg_low
                                for p in (
                                    "standard spelling of ",
                                    "formerly standard spelling of ",
                                    "nonstandard spelling of ",
                                    "archaic form of ",
                                    "obsolete form of ",
                                    "misspelling of ",
                                )
                            ):
                                continue
                            # Allow benign domain labels like "(fractional number)", "(beverage)", "(computing, Internet)";
                            # only reject leading parentheticals containing an actual disqualifying qualifier!
                            if not BAD_LEADING_PAREN_RE.match(rg0):
                                any_clean_raw_gloss = True
                                break
                        if any_clean_raw_gloss and (
                            has_multi_ht
                            or re.search(
                                r"\([^)]*(?:rare|dated|obsolete|archaic|uncommon|dialect|Switzerland|Swiss|Austria|Austrian|Southern|proscribed|nonstandard|regional|colloquial)",
                                exp0,
                                re.I,
                            )
                        ):
                            zf = zipf_frequency(word, "de")
                            if zf >= 3.5:
                                gender = _extract_primary_gender_from_exp(word, exp0) if pos == "noun" else ""
                                ck_guess = f"{word}|{pos}|{gender}" if pos == "noun" else f"{word}|{pos}|"
                                # Check exact (word, pos, gender) presence in apkg (or any disamb for non-nouns)
                                in_apkg = (
                                    ck_guess in apkg_keys
                                    if pos == "noun" and gender
                                    else any(k.startswith(f"{word}|{pos}|") for k in apkg_keys)
                                )
                                if not in_apkg:
                                    hw_leak_candidates.append(
                                        {
                                            "word": word,
                                            "pos": pos,
                                            "gender": gender,
                                            "zipf": round(zf, 2),
                                            "bad_in_all": sorted(bad_in_all),
                                            "head_expansion": exp0[:160],
                                            "num_head_templates": len(hts),
                                            "raw_gloss_0": (senses[0].get("raw_glosses") or senses[0].get("glosses") or [""])[0][:100],
                                        }
                                    )

                # All-bad-sense intersection leak
                if len(senses) >= 2:
                    per_sense_bad = [bool(set(s.get("tags") or []) & STRICT_BAD_SENSE_TAGS) for s in senses]
                    if all(per_sense_bad) and not (intersect_tags & STRICT_BAD_SENSE_TAGS):
                        all_bad_intersection_leaks.append(
                            {
                                "word": word,
                                "pos": pos,
                                "intersect_tags": sorted(intersect_tags),
                                "per_sense_bad_tags": [
                                    sorted(set(s.get("tags") or []) & STRICT_BAD_SENSE_TAGS) for s in senses
                                ],
                            }
                        )

    fof_lost = [
        {"form_exact": k[0], "lemma": k[1], "pos": k[2], "first_tags": v["first_tags"], "modern_tags": v["modern_tags"]}
        for k, v in fof_agg.items()
        if v["any_modern_in_kaikki"] and not v["any_modern_kept_by_build_index"]
    ]
    fof_lost.sort(key=lambda x: -zipf_frequency(x["form_exact"], "de"))

    # Deduplicate hw_leak_candidates by (word, pos, gender)
    seen_hw = set()
    hw_dedup = []
    for x in sorted(hw_leak_candidates, key=lambda r: -r["zipf"]):
        k = (x["word"], x["pos"], x["gender"])
        if k not in seen_hw:
            seen_hw.add(k)
            hw_dedup.append(x)

    stats = {
        "head_tpl_counts": dict(head_tpl_counts.most_common()),
        "raw_tags_only_bad_entries": raw_tags_only_bad,
        "merged_verb_person_live": merged_verb_person_live,
        "merged_verb_person_skipped": merged_verb_person_skipped,
        "db_pret_mismatches": db_pret_mismatches,
        "fof_lost_modern_mappings": fof_lost,
        "hw_leak_dropped_dedup": hw_dedup,
        "hw_paren_before_gender": hw_paren_before_gender,
        "all_bad_intersection_leaks_count": len(all_bad_intersection_leaks),
    }
    return raw_by_wp, stats


def match_wikt_entry(idx: WiktionaryIndex, ck: str, plan_item: dict[str, Any] | None) -> Any:
    lemma, pos, disamb = ck.split("|")
    entries = idx.lookup_exact(lemma, include_inflections=False)
    same_pos = [e for e in entries if e.pos == pos]
    # vocab.py promotes language proper names (e.g. Englisch, Deutsch) from pos='name' to pos='noun'
    if not same_pos and pos == "noun":
        same_pos = [e for e in entries if e.pos == "name"]
    if not same_pos:
        return None
    if disamb:
        matching = [e for e in same_pos if e.disambiguator == disamb]
        if matching:
            same_pos = matching
    if len(same_pos) == 1:
        return same_pos[0]
    if plan_item:
        pg = plan_item.get("glosses") or []
        pm = plan_item.get("morph") or {}
        for e in same_pos:
            if pg and e.glosses and e.glosses[0] == pg[0]:
                return e
        for e in same_pos:
            if e.morph == pm:
                return e
    same_pos.sort(key=lambda e: len(e.glosses) + (2 if e.etymology_text else 0) + len(e.morph), reverse=True)
    return same_pos[0]


def match_raw_kaikki(raw_by_wp: dict[tuple[str, str], list[dict[str, Any]]], ck: str, wikt_entry: Any, plan_item: dict[str, Any] | None) -> dict[str, Any] | None:
    lemma, pos, _ = ck.split("|")
    target_pos = wikt_entry.pos if wikt_entry is not None else pos
    raw_list = raw_by_wp.get((lemma, target_pos), [])
    if not raw_list and pos == "noun":
        raw_list = raw_by_wp.get((lemma, "name"), [])
    if not raw_list:
        return None
    if len(raw_list) == 1:
        return raw_list[0]
    if wikt_entry is not None:
        pg = (plan_item or {}).get("glosses") or wikt_entry.glosses or []
        # Prefer exact match on BOTH head_expansion and gloss[0]
        for obj in raw_list:
            hts = obj.get("head_templates") or []
            exp = (hts[0].get("expansion") or "")[:300] if hts else ""
            s_glosses = [g.strip() for s in (obj.get("senses") or []) for g in (s.get("glosses") or [])]
            if exp == wikt_entry.head_expansion and pg and any(pg[0] in g for g in s_glosses):
                return obj
        for obj in raw_list:
            hts = obj.get("head_templates") or []
            exp = (hts[0].get("expansion") or "")[:300] if hts else ""
            if exp == wikt_entry.head_expansion:
                return obj
    return raw_list[0]


def run_audit() -> dict[str, Any]:
    notes = load_apkg_notes()
    plan = load_plan()
    idx = WiktionaryIndex(WIKT_DB_PATH)

    apkg_keys = {n["CanonicalKey"] for n in notes}
    apkg_lemmas = {n["CanonicalKey"].split("|")[0] for n in notes}
    extra_probes = {
        "März", "Herz", "Meter", "Kilometer", "Zentimeter", "Millimeter", "Quadratmeter",
        "Gehalt", "Butter", "Taxi", "Drittel", "Kompromiss", "Joghurt", "Cola", "Bach",
        "Account", "Mail", "E-Mail", "Bundesliga", "klingeln", "Metzger", "Schreiner",
        "Landtagswahl", "Chefredakteur", "alle", "Teller", "verstoßen", "abstimmen",
        "Logo", "Münster", "ausser", "Grösse", "heuer", "Spital", "geil", "Weib",
        "Viertel", "Achtel", "Englisch", "Enkel", "Furcht",
    }
    raw_by_wp, kaikki_stats = load_kaikki_index(apkg_lemmas | extra_probes, apkg_keys)
    db_con = sqlite3.connect(WIKT_DB_PATH)

    results: dict[str, Any] = {
        "meta": {
            "total_apkg_notes": len(notes),
            "pos_counts": dict(Counter(n["CanonicalKey"].split("|")[1] for n in notes)),
        }
    }

    # C01: Adjectival nouns
    adj_nouns_all, adj_bad_word, adj_bad_plural, adj_missing_meta = [], [], [], []
    for n in notes:
        ck = n["CanonicalKey"]
        lemma, pos, disamb = ck.split("|")
        if pos != "noun":
            continue
        p = plan.get(ck) or {}
        morph = p.get("morph") or {}
        we = match_wikt_entry(idx, ck, p)
        raw = match_raw_kaikki(raw_by_wp, ck, we, p)
        if morph.get("adjectival"):
            adj_nouns_all.append(ck)
            def_nom = morph.get("definite_nom", "")
            if def_nom and n["Word"] != def_nom:
                adj_bad_word.append({"qid": n["QueueID"], "ck": ck, "shipped_word": n["Word"], "expected_definite_nom": def_nom})
            def_pl = ""
            if raw:
                for fm in raw.get("forms") or []:
                    if set(fm.get("tags") or []) == {"definite", "plural"} and not _is_bad_form(fm):
                        def_pl = (fm.get("form") or "").strip().removeprefix("die ").strip()
                        break
            shipped_pl = morph.get("plural", "")
            if shipped_pl and def_pl and shipped_pl != def_pl:
                adj_bad_plural.append({"qid": n["QueueID"], "ck": ck, "shipped_sub": n["WordSub"], "shipped_pl": shipped_pl, "expected_def_pl": def_pl})
        elif raw:
            exp = ((raw.get("head_templates") or [{}])[0].get("expansion") or "")
            s_glosses = " ".join(g for s in (raw.get("senses") or []) for g in (s.get("glosses") or []))
            if ("adjectival" in exp.lower() or "nominalization of" in s_glosses.lower()) and not any(morph.get(k) for k in ("plural", "uncountable", "pluralia_tantum")):
                adj_missing_meta.append({"qid": n["QueueID"], "ck": ck, "word": n["Word"], "sub": n["WordSub"], "exp": exp})

    db_adj_bad = 0
    for (w, m_json) in db_con.execute("SELECT word, morph_json FROM entries WHERE pos='noun' AND is_archaic=0 AND is_inflection_only=0"):
        m = json.loads(m_json) if m_json else {}
        if m.get("adjectival") and m.get("definite_nom"):
            art = {"m": "der", "f": "die", "n": "das", "pl": "die"}.get(m.get("gender", ""), "")
            if art and f"{art} {w}" != m["definite_nom"]:
                db_adj_bad += 1

    results["C01_adjectival_nouns"] = {
        "total_adjectival_nouns_in_apkg": len(adj_nouns_all),
        "ungrammatical_definite_word_count": len(adj_bad_word),
        "ungrammatical_definite_word": adj_bad_word,
        "ungrammatical_definite_plural_count": len(adj_bad_plural),
        "ungrammatical_definite_plural_sample": adj_bad_plural[:10],
        "missing_adjectival_metadata": adj_missing_meta,
        "db_wide_adjectival_definite_nom_mismatches": db_adj_bad,
    }

    # C02: Secondary sense plural erasure
    false_pt_partial, false_pt_dual_head, uncount_partial, uncount_all_valid, multi_entry_homograph = [], [], [], [], []
    for n in notes:
        ck = n["CanonicalKey"]
        lemma, pos, disamb = ck.split("|")
        if pos != "noun":
            continue
        p = plan.get(ck) or {}
        morph = p.get("morph") or {}
        we = match_wikt_entry(idx, ck, p)
        raw = match_raw_kaikki(raw_by_wp, ck, we, p)
        if not raw:
            continue
        raw_pl = ""
        for fm in raw.get("forms") or []:
            if set(fm.get("tags") or []) == {"plural"} and not _is_bad_form(fm):
                raw_pl = (fm.get("form") or "").strip()
                break
        hts = raw.get("head_templates") or []
        exp = next((ht.get("expansion") or "" for ht in hts if ht.get("name") == "de-noun"), (hts[0].get("expansion") or "") if hts else "")
        senses = raw.get("senses") or []
        n_senses = len(senses)
        n_pl_only = sum(1 for s in senses if "plural-only" in (s.get("tags") or []))
        n_uncount = sum(1 for s in senses if {"uncountable", "no-plural"} & set(s.get("tags") or []))

        if morph.get("pluralia_tantum") and raw_pl and "plural only" not in exp.lower():
            rec = {"qid": n["QueueID"], "ck": ck, "word": n["Word"], "sub": n["WordSub"], "kaikki_plural": raw_pl, "pl_only_senses": f"{n_pl_only}/{n_senses}"}
            if n_pl_only < n_senses:
                false_pt_partial.append(rec)
            else:
                false_pt_dual_head.append(rec)
        elif morph.get("uncountable") and raw_pl and "no plural" not in exp.lower() and n_uncount > 0:
            rec = {"qid": n["QueueID"], "ck": ck, "word": n["Word"], "sub": n["WordSub"], "kaikki_plural": raw_pl, "uncount_senses": f"{n_uncount}/{n_senses}"}
            if n_uncount < n_senses:
                uncount_partial.append(rec)
            else:
                uncount_all_valid.append(rec)
        elif morph.get("uncountable") and not raw_pl:
            siblings = [e for e in idx.lookup_exact(lemma, include_inflections=False) if e.pos == "noun" and e.gender == disamb and e.morph.get("plural") and not e.is_archaic]
            if siblings:
                multi_entry_homograph.append(
                    {"qid": n["QueueID"], "ck": ck, "word": n["Word"], "def": n["Definition"], "sub": n["WordSub"], "countable_sibling_plural": siblings[0].morph.get("plural"), "countable_sibling_glosses": siblings[0].glosses[:2]}
                )

    results["C02_secondary_sense_plural_erasure"] = {
        "false_pluralia_tantum_partial_sense_count": len(false_pt_partial),
        "false_pluralia_tantum_dual_head_count": len(false_pt_dual_head),
        "false_pluralia_tantum_total": len(false_pt_partial) + len(false_pt_dual_head),
        "false_pluralia_tantum": false_pt_partial + false_pt_dual_head,
        "uncountable_partial_sense_with_plural_count": len(uncount_partial),
        "uncountable_partial_sense_with_plural": uncount_partial,
        "uncountable_all_senses_valid_not_defect_count": len(uncount_all_valid),
        "multi_entry_uncountable_siblings_for_vocab_review": multi_entry_homograph,
    }

    # C03: True pluralia tantum with singular gender
    bad_pt_gender = []
    for n in notes:
        ck = n["CanonicalKey"]
        lemma, pos, disamb = ck.split("|")
        if pos != "noun":
            continue
        p = plan.get(ck) or {}
        we = match_wikt_entry(idx, ck, p)
        exp = we.head_expansion if we else ""
        raw = match_raw_kaikki(raw_by_wp, ck, we, p)
        senses = (raw.get("senses") or []) if raw else []
        all_pt = bool(senses) and all("plural-only" in (s.get("tags") or []) for s in senses)
        has_sg_head_pl = "plural " in exp.lower() and "plural only" not in exp.lower()
        is_true_pt = ("plural only" in exp.lower()) or ("(plural)" in exp.lower()) or (all_pt and not has_sg_head_pl)
        if is_true_pt and disamb != "pl":
            bad_pt_gender.append({"qid": n["QueueID"], "ck": ck, "word": n["Word"], "pos": n["POS"], "gender_class": n["GenderClass"], "sub": n["WordSub"], "head_expansion": exp})

    db_pt_true_non_pl = 0
    db_pt_false_c02_non_pl = 0
    for (m_json, exp) in db_con.execute("SELECT morph_json, head_expansion FROM entries WHERE pos='noun' AND is_archaic=0 AND is_inflection_only=0"):
        m = json.loads(m_json) if m_json else {}
        if m.get("pluralia_tantum") and m.get("gender") != "pl":
            if "plural only" in (exp or "").lower() or "(plural)" in (exp or "").lower() or "plural " not in (exp or "").lower():
                db_pt_true_non_pl += 1
            else:
                db_pt_false_c02_non_pl += 1

    results["C03_pluralia_tantum_singular_gender"] = {
        "apkg_count": len(bad_pt_gender),
        "apkg_cards": bad_pt_gender,
        "db_wide_true_pluralia_tantum_non_pl": db_pt_true_non_pl,
        "db_wide_false_c02_pluralia_tantum_non_pl": db_pt_false_c02_non_pl,
    }

    # C04: Headword-qualifier tag leakage & inclusive Germany+regional rejection
    known_s14_words = ["Herz", "März", "Meter", "Kilometer", "Gehalt", "Butter", "Taxi", "Drittel", "Kompromiss", "Joghurt", "Cola", "Bach"]
    s14_probe = []
    for w in known_s14_words:
        in_apkg = [n["CanonicalKey"] for n in notes if n["CanonicalKey"].split("|")[0] == w]
        wikt_rows = [{"pos": e.pos, "gender": e.gender, "is_archaic": e.is_archaic, "all_sense_tags": e.all_sense_tags, "head_expansion": e.head_expansion[:120]} for e in idx.lookup_exact(w, include_inflections=False)]
        s14_probe.append({"word": w, "zipf": round(zipf_frequency(w, "de"), 2), "in_apkg": in_apkg, "wikt_entries": wikt_rows})

    germany_regional_dropped = []
    for (w, pos, ast_json) in db_con.execute("SELECT word, pos, all_sense_tags FROM entries WHERE is_archaic=0 AND is_inflection_only=0"):
        ast = set(json.loads(ast_json)) if ast_json else set()
        if "Germany" in ast and (ast & {"Austria", "Switzerland", "Southern-Germany"}) and not (ast & {"Southwestern", "Northwestern", "Bavaria", "Swabia"}):
            zf = zipf_frequency(w, "de")
            if zf >= 3.5 and w not in apkg_lemmas:
                germany_regional_dropped.append({"word": w, "pos": pos, "zipf": round(zf, 2), "all_sense_tags": sorted(ast)})
    germany_regional_dropped.sort(key=lambda r: -r["zipf"])

    results["C04_headword_qualifier_tag_leakage"] = {
        "dropped_zipf_ge_3_5_count": len(kaikki_stats["hw_leak_dropped_dedup"]),
        "dropped_zipf_ge_3_5": kaikki_stats["hw_leak_dropped_dedup"],
        "paren_before_gender_zipf_ge_3_5": kaikki_stats["hw_paren_before_gender"],
        "s14_hypothesis_probe": s14_probe,
        "germany_plus_regional_dropped_zipf_ge_3_5_count": len(germany_regional_dropped),
        "germany_plus_regional_dropped_zipf_ge_3_5": germany_regional_dropped,
    }

    # C05: all_sense_tags set-intersection leak
    apkg_intersection_evasion, apkg_single_sense_bad = [], []
    for n in notes:
        ck = n["CanonicalKey"]
        lemma, pos, _ = ck.split("|")
        p = plan.get(ck) or {}
        we = match_wikt_entry(idx, ck, p)
        raw = match_raw_kaikki(raw_by_wp, ck, we, p)
        if not raw:
            continue
        senses = raw.get("senses") or []
        if not senses:
            continue
        per_sense_bad = [sorted(set(s.get("tags") or []) & STRICT_BAD_SENSE_TAGS) for s in senses]
        if all(per_sense_bad):
            intersect = set(senses[0].get("tags") or [])
            for s in senses[1:]:
                intersect &= set(s.get("tags") or [])
            rec = {"qid": n["QueueID"], "ck": ck, "word": n["Word"], "def": n["Definition"], "all_sense_tags_intersect": sorted(intersect), "per_sense_bad_tags": per_sense_bad}
            if len(senses) >= 2 and not (intersect & STRICT_BAD_SENSE_TAGS):
                apkg_intersection_evasion.append(rec)
            else:
                apkg_single_sense_bad.append(rec)

    results["C05_all_sense_tags_intersection_leak"] = {
        "kaikki_global_count": kaikki_stats["all_bad_intersection_leaks_count"],
        "apkg_true_intersection_evasion_count": len(apkg_intersection_evasion),
        "apkg_true_intersection_evasion_cards": apkg_intersection_evasion,
        "apkg_single_sense_unfiltered_count": len(apkg_single_sense_bad),
        "apkg_single_sense_unfiltered_cards": apkg_single_sense_bad,
    }

    # C06: Verb conjugation defects
    pret_mismatches, sibilant_2sg, incomplete_verbs, ern_1sg, eln_1sg = [], [], [], [], []
    for n in notes:
        ck = n["CanonicalKey"]
        lemma, pos, _ = ck.split("|")
        if pos != "verb":
            continue
        rows, extra = parse_conj_table(n["Conjugation"])
        p = plan.get(ck) or {}
        morph = p.get("morph") or {}
        we = match_wikt_entry(idx, ck, p)
        raw = match_raw_kaikki(raw_by_wp, ck, we, p)
        if len(rows) < 6:
            incomplete_verbs.append({"qid": n["QueueID"], "ck": ck, "rows": rows, "extra": extra})
        du_verb = rows.get("du", "").split()[0] if rows.get("du") else ""
        if re.search(r"(?:ßst|ßtst|ssst|zst|tzst|xst)$", du_verb):
            sibilant_2sg.append({"qid": n["QueueID"], "ck": ck, "du": rows.get("du")})
        if raw:
            head_pasts = [(fm.get("form") or "").strip() for fm in (raw.get("forms") or []) if set(fm.get("tags") or []) == {"past"} and not _is_bad_form(fm)]
            shipped_pret = morph.get("preterite", "")
            if head_pasts and shipped_pret and shipped_pret not in head_pasts:
                pret_mismatches.append({"qid": n["QueueID"], "ck": ck, "shipped_pret": shipped_pret, "head_pasts": head_pasts, "ich": rows.get("ich")})
        ich_verb = rows.get("ich", "").split()[0] if rows.get("ich") else ""
        if lemma.endswith("ern") and ich_verb.endswith("re") and not ich_verb.endswith("ere"):
            ern_1sg.append({"qid": n["QueueID"], "ck": ck, "ich": rows.get("ich")})
        if lemma.endswith("eln") and ich_verb.endswith("le") and not ich_verb.endswith("ele"):
            eln_1sg.append({"qid": n["QueueID"], "ck": ck, "ich": rows.get("ich")})

    results["C06_verb_conjugation_defects"] = {
        "pret_head_mismatches_apkg_count": len(pret_mismatches),
        "pret_head_mismatches_apkg": pret_mismatches,
        "pret_head_mismatches_kaikki_db_wide": kaikki_stats["db_pret_mismatches"],
        "sibilant_2sg_errors_count": len(sibilant_2sg),
        "sibilant_2sg_errors": sibilant_2sg,
        "incomplete_present_verbs_count": len(incomplete_verbs),
        "incomplete_present_verbs": incomplete_verbs,
        "ern_contracted_1sg_count": len(ern_1sg),
        "eln_contracted_1sg_count": len(eln_1sg),
        "kaikki_merged_verb_person_live": kaikki_stats["merged_verb_person_live"],
        "kaikki_merged_verb_person_already_skipped": kaikki_stats["merged_verb_person_skipped"],
    }

    # C07: Reflexive verbs
    sich_all, sich_non_refl, sich_missing_pron = [], [], []
    for n in notes:
        ck = n["CanonicalKey"]
        lemma, pos, _ = ck.split("|")
        if pos != "verb":
            continue
        p = plan.get(ck) or {}
        morph = p.get("morph") or {}
        if morph.get("reflexive") or n["Word"].startswith("sich "):
            we = match_wikt_entry(idx, ck, p)
            raw = match_raw_kaikki(raw_by_wp, ck, we, p)
            active = [s for s in (raw.get("senses") or []) if not (set(s.get("tags") or []) & _ARCHAIC_TAGS)] if raw else []
            non_refl = sorted({t for s in active for t in (s.get("tags") or []) if t in {"transitive", "intransitive", "ditransitive"}})
            is_dat = any("dative" in (s.get("tags") or []) for s in active)
            rec = {"qid": n["QueueID"], "ck": ck, "word": n["Word"], "def": n["Definition"], "non_refl_transitivity": non_refl, "dative_reflexive": is_dat}
            sich_all.append(rec)
            if non_refl:
                sich_non_refl.append(rec)
            if not any(pr in n["Conjugation"] for pr in ("mich", "mir", "sich")):
                sich_missing_pron.append(ck)

    results["C07_reflexive_verbs"] = {
        "total_sich_prefixed_verbs": len(sich_all),
        "also_transitive_or_intransitive_count": len(sich_non_refl),
        "also_transitive_or_intransitive": sich_non_refl,
        "table_missing_reflexive_pronoun_count": len(sich_missing_pron),
        "dative_reflexive_verbs": [x["ck"] for x in sich_all if x["dative_reflexive"]],
    }

    # C08: IPA selection & formatting
    ipa_broken, ipa_hyphen, ipa_phonetic, ipa_empty = [], [], 0, 0
    ipa_empty_sib, ipa_issues = [], []
    BAD_NOTE_WORDS = ("swabian", "sachsen", "rheinland", "obsolete", "lofty", "colloquial", "austrian", "bavaria", "dialect", "regional", "nonstandard")
    SAFE_STANDARD_NOTES = ("prescriptive standard", "most of germany", "official standard")
    BAD_EXTRA_TAGS = {"Upper-German", "Western", "Southern", "Central", "Alemannic", "Ruhrgebiet", "unstressed", "inflected", "plural"}

    for n in notes:
        ck = n["CanonicalKey"]
        lemma, pos, _ = ck.split("|")
        ipa = n["IPA"]
        p = plan.get(ck) or {}
        we = match_wikt_entry(idx, ck, p)
        raw = match_raw_kaikki(raw_by_wp, ck, we, p)
        if not ipa:
            ipa_empty += 1
            sibs = [e for e in idx.lookup_exact(lemma, include_inflections=False) if e.ipa]
            if sibs:
                ipa_empty_sib.append({"qid": n["QueueID"], "ck": ck, "sibling_pos": sibs[0].pos, "sibling_ipa": sibs[0].ipa})
            continue
        if "/" in ipa or "[" in ipa or "]" in ipa:
            ipa_broken.append({"qid": n["QueueID"], "ck": ck, "ipa": ipa})
        if ipa.endswith("-"):
            ipa_hyphen.append({"qid": n["QueueID"], "ck": ck, "ipa": ipa})
        if we and we.ipa.startswith("[") and we.ipa.endswith("]"):
            ipa_phonetic += 1
        if raw:
            sounds = raw.get("sounds") or []
            matched_snd = next((s for s in sounds if we and (s.get("ipa") or "").strip() == we.ipa), None)
            std_german = [(s.get("ipa") or "").strip() for s in sounds if "Standard-German" in (s.get("tags") or []) and (s.get("ipa") or "").strip()]
            if matched_snd is not None:
                m_note = (matched_snd.get("note") or "").strip()
                m_tags = set(matched_snd.get("tags") or []) | set(matched_snd.get("raw_tags") or [])
                reasons = []
                if m_note and not any(ok in m_note.lower() for ok in SAFE_STANDARD_NOTES) and any(k in m_note.lower() for k in BAD_NOTE_WORDS):
                    reasons.append(f"note={m_note!r}")
                if m_tags & BAD_EXTRA_TAGS:
                    reasons.append(f"extra_bad_tags={sorted(m_tags & BAD_EXTRA_TAGS)}")
                if std_german and we.ipa not in std_german:
                    reasons.append(f"beat_by_non_Standard-German (avail={std_german})")
                if reasons:
                    ipa_issues.append({"qid": n["QueueID"], "ck": ck, "shipped_ipa": ipa, "tags": sorted(m_tags), "note": m_note, "reasons": reasons})

    results["C08_ipa_selection_and_formatting"] = {
        "broken_unmatched_delimiters_count": len(ipa_broken),
        "broken_unmatched_delimiters": ipa_broken,
        "trailing_hyphen_fragments_count": len(ipa_hyphen),
        "trailing_hyphen_fragments": ipa_hyphen,
        "phonetic_brackets_wrapped_as_phonemic_count": ipa_phonetic,
        "empty_ipa_total": ipa_empty,
        "empty_ipa_with_same_word_sibling_pos": ipa_empty_sib,
        "confirmed_selection_defects_count": len(ipa_issues),
        "confirmed_selection_defects": ipa_issues,
    }

    # C09: Case tables
    pda = defaultdict(lambda: {"total": 0, "with_table": 0, "without_table": 0})
    for n in notes:
        _, pos, _ = n["CanonicalKey"].split("|")
        if pos in {"pron", "det", "article"}:
            pda[pos]["total"] += 1
            pda[pos]["with_table" if n["Conjugation"].strip() else "without_table"] += 1
    results["C09_case_tables_pron_det"] = {"counts": dict(pda)}

    # C10: N-Dekl.
    ndekl_strong, ndekl_ns = [], []
    for n in notes:
        ck = n["CanonicalKey"]
        _, pos, _ = ck.split("|")
        if pos != "noun":
            continue
        morph = (plan.get(ck) or {}).get("morph") or {}
        if morph.get("weak_masc"):
            gen = morph.get("genitive", "")
            if gen.endswith("ns"):
                ndekl_ns.append({"qid": n["QueueID"], "ck": ck, "sub": n["WordSub"], "gen": gen})
            elif gen.endswith("s"):
                ndekl_strong.append({"qid": n["QueueID"], "ck": ck, "sub": n["WordSub"], "gen": gen})
    results["C10_false_weak_masc_ndekl"] = {
        "false_strong_or_mixed_s_count": len(ndekl_strong),
        "false_strong_or_mixed_s": ndekl_strong,
        "valid_mixed_ns_count": len(ndekl_ns),
        "valid_mixed_ns": ndekl_ns,
    }

    # C11: form_of first-sense dedup
    db_fof_lost = []
    for item in kaikki_stats["fof_lost_modern_mappings"]:
        active = idx.resolve_form_of_exact(item["form_exact"], skip_archaic=True)
        if not any(m.lemma == item["lemma"] and m.pos == item["pos"] for m in active):
            db_fof_lost.append({**item, "zipf": round(zipf_frequency(item["form_exact"], "de"), 2)})
    results["C11_form_of_first_sense_dedup"] = {"db_verified_lost_modern_mappings_count": len(db_fof_lost), "top_15": db_fof_lost[:15]}

    # C12: _is_bad_form, Pass-2 bypass, orphan adj, Teller typo
    nouns_no_pl, pass2_bypass, adj_orphan, er_gen_typos = [], [], [], []
    for n in notes:
        ck = n["CanonicalKey"]
        lemma, pos, disamb = ck.split("|")
        p = plan.get(ck) or {}
        morph = p.get("morph") or {}
        we = match_wikt_entry(idx, ck, p)
        raw = match_raw_kaikki(raw_by_wp, ck, we, p)
        if pos == "noun":
            if not any(morph.get(k) for k in ("plural", "uncountable", "pluralia_tantum", "adjectival")):
                rare_pls = [fm.get("form") for fm in ((raw or {}).get("forms") or []) if "plural" in (fm.get("tags") or []) and {"rare", "uncommon"} & (set(fm.get("tags") or []) | set(fm.get("raw_tags") or []))]
                nouns_no_pl.append({"qid": n["QueueID"], "ck": ck, "sub": n["WordSub"], "due_to_rare_uncommon": bool(rare_pls)})
            elif morph.get("plural") and raw:
                summary_pls = [
                    fm for fm in (raw.get("forms") or [])
                    if "plural" in (fm.get("tags") or [])
                    and not (set(fm.get("tags") or []) & {"nominative", "genitive", "dative", "accusative", "definite", "indefinite", "table-tags", "inflection-template"})
                ]
                has_pass1_clean_pl = any(set(fm.get("tags") or []) == {"plural"} and not _is_bad_form(fm) for fm in summary_pls)
                has_rare_uncommon_pl = any({"rare", "uncommon"} & (set(fm.get("tags") or []) | set(fm.get("raw_tags") or [])) for fm in summary_pls)
                if summary_pls and not has_pass1_clean_pl and has_rare_uncommon_pl:
                    pass2_bypass.append({"qid": n["QueueID"], "ck": ck, "sub": n["WordSub"]})
            gen = morph.get("genitive", "")
            if disamb in {"m", "n"} and lemma.endswith("er") and gen == f"{lemma}n" and not morph.get("weak_masc"):
                er_gen_typos.append({"qid": n["QueueID"], "ck": ck, "word": n["Word"], "sub": n["WordSub"]})
        elif pos == "adj":
            if morph.get("comparative") and not morph.get("superlative"):
                adj_orphan.append({"qid": n["QueueID"], "ck": ck, "sub": n["WordSub"]})

    results["C12_is_bad_form_and_upstream_typos"] = {
        "nouns_missing_pl_and_uncountable_count": len(nouns_no_pl),
        "nouns_missing_pl_due_to_rare_uncommon_count": sum(1 for x in nouns_no_pl if x["due_to_rare_uncommon"]),
        "pass2_bypassed_rare_uncommon_plural_count": len(pass2_bypass),
        "pass2_bypassed_rare_uncommon_plural": pass2_bypass,
        "adj_orphan_comparative_count": len(adj_orphan),
        "adj_orphan_comparative": adj_orphan,
        "non_weak_er_noun_ern_genitive_typos_count": len(er_gen_typos),
        "non_weak_er_noun_ern_genitive_typos": er_gen_typos,
    }

    # C13: Auxiliaries & homographs
    dual_aux = [n["CanonicalKey"] for n in notes if n["CanonicalKey"].split("|")[1] == "verb" and len(((plan.get(n["CanonicalKey"]) or {}).get("morph") or {}).get("auxiliaries") or []) >= 2]
    results["C13_auxiliaries_homographs_gender"] = {"dual_aux_verb_count": len(dual_aux)}

    # C14: Misc methodology
    case_probe = {w: idx.is_modern_standalone_word(w) for w in ["haus", "kind", "wasser", "buch", "schule", "stadt", "tag", "welt"]}
    unused_tpls = sorted(t for t in _LEMMA_HEAD_TEMPLATES if kaikki_stats["head_tpl_counts"].get(t, 0) == 0)
    missing_tpls = {k: v for k, v in kaikki_stats["head_tpl_counts"].items() if k not in _LEMMA_HEAD_TEMPLATES and v >= 20}
    results["C14_misc_methodology"] = {
        "is_modern_standalone_word_lowercase_nouns_all_true": all(case_probe.values()),
        "unused_lemma_head_templates_count": len(unused_tpls),
        "unused_lemma_head_templates": unused_tpls,
        "missing_frequent_de_head_templates": missing_tpls,
        "kaikki_raw_tags_only_bad_entries": kaikki_stats["raw_tags_only_bad_entries"],
    }

    idx.close()
    db_con.close()
    return results


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json-out", type=Path, default=None)
    args = ap.parse_args()
    res = run_audit()
    if args.json_out:
        args.json_out.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Wrote full JSON report to {args.json_out}")
    for k, v in res.items():
        if k == "meta":
            print(f"META: {v}")
            continue
        summary = {sk: sv for sk, sv in v.items() if isinstance(sv, (int, bool, str)) or (isinstance(sv, dict) and len(sv) <= 6)}
        print(f"\n[{k}] {json.dumps(summary, ensure_ascii=False)}")


if __name__ == "__main__":
    main()
