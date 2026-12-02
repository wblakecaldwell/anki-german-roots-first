#!/usr/bin/env python3
"""Deterministic read-only audit script for Wayfinder Ticket #6.

Audits src/anki_german/enrich.py, src/anki_german/export_apkg.py,
src/anki_german/verify.py, and all 5,157 shipped notes in
data/german-5000-roots-first.apkg against REQ-CARD-01, REQ-CARD-05..15,
REQ-AUD-07, REQ-LIC-05..06, and REQ-CODE-01.

Strictly read-only on repository files and data/.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from html.parser import HTMLParser
import html
import json
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
from typing import Any
import zipfile

REPO = Path(__file__).resolve().parents[3]
DATA_DIR = REPO / "data"
if not DATA_DIR.exists() and (REPO.parent / "repo" / "data").exists():
    DATA_DIR = REPO.parent / "repo" / "data"

SRC_DIR = REPO / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from anki_german.enrich import (  # noqa: E402
    SYSTEM_PROMPT,
    ContentCache,
    cefr_band_for_rank,
    find_synonym_clusters,
)
from anki_german.order import PlanBundle  # noqa: E402
from anki_german.verify import verify_release  # noqa: E402
from anki_german.wiktionary import WiktionaryIndex  # noqa: E402

APKG_PATH = DATA_DIR / "german-5000-roots-first.apkg"
PLAN_PATH = DATA_DIR / "plan_5000.json"
CACHE_PATH = DATA_DIR / "clean_content_cache.db"
WIKI_PATH = DATA_DIR / "wiktionary_v2.db"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class _BalanceParser(HTMLParser):
    VOID_TAGS = frozenset({"br", "hr", "img", "input", "meta", "link"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.stack: list[str] = []
        self.errors: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t not in self.VOID_TAGS:
            self.stack.append(t)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self.VOID_TAGS:
            return
        if not self.stack or self.stack[-1] != t:
            self.errors.append(f"mismatched_end:{t}")
        else:
            self.stack.pop()

    def finalize(self) -> list[str]:
        errs = list(self.errors)
        if self.stack:
            errs.append(f"unclosed:{','.join(self.stack)}")
        return errs


def check_html_balanced(raw: str) -> list[str]:
    if not raw:
        return []
    p = _BalanceParser()
    p.feed(raw)
    p.close()
    return p.finalize()


def strip_tags(s: str) -> str:
    return re.sub(r"<[^>]+>", "", s or "")


def load_apkg() -> dict[str, Any]:
    with zipfile.ZipFile(APKG_PATH, "r") as zf:
        zip_names = set(zf.namelist())
        media_map: dict[str, str] = json.loads(zf.read("media").decode("utf-8"))
        unindexed_zip = sorted(zip_names - {"collection.anki2", "media"} - set(media_map.keys()))
        db_bytes = zf.read("collection.anki2")

    with tempfile.NamedTemporaryFile(suffix=".anki2") as tf:
        tf.write(db_bytes)
        tf.flush()
        con = sqlite3.connect(tf.name)
        models_json, decks_json = con.execute("SELECT models, decks FROM col").fetchone()
        models = json.loads(models_json)
        decks = json.loads(decks_json)
        model_fields: dict[int, list[str]] = {
            int(mid): [f["name"] for f in sorted(m["flds"], key=lambda x: x["ord"])]
            for mid, m in models.items()
        }
        raw_notes = con.execute("SELECT id, guid, mid, flds, tags FROM notes ORDER BY id ASC").fetchall()
        raw_cards = con.execute(
            "SELECT id, nid, did, ord, type, queue, due, reps, lapses FROM cards ORDER BY did ASC, due ASC, id ASC"
        ).fetchall()
        con.close()

    notes: list[dict[str, Any]] = []
    notes_by_ckey: dict[str, dict[str, Any]] = {}
    notes_by_nid: dict[int, dict[str, Any]] = {}
    for pos, (nid, guid, mid, flds_str, tags_str) in enumerate(raw_notes, start=1):
        fnames = model_fields[mid]
        vals = flds_str.split("\x1f")
        raw_map = {name: (vals[i] if i < len(vals) else "") for i, name in enumerate(fnames)}
        plain_map = {k: html.unescape(v) for k, v in raw_map.items()}
        rec = {
            "nid": nid,
            "guid": guid,
            "pos": pos,
            "tags": [t for t in tags_str.strip().split() if t],
            "raw": raw_map,
            "f": plain_map,
            "ckey": plain_map["CanonicalKey"].strip(),
            "qid": plain_map["QueueID"].strip(),
        }
        notes.append(rec)
        notes_by_ckey[rec["ckey"]] = rec
        notes_by_nid[nid] = rec

    return {
        "zip_names": zip_names,
        "media_map": media_map,
        "unindexed_zip": unindexed_zip,
        "models": models,
        "decks": decks,
        "notes": notes,
        "notes_by_ckey": notes_by_ckey,
        "notes_by_nid": notes_by_nid,
        "cards": raw_cards,
    }


def parse_parts_html(parts_html: str) -> list[tuple[str, str]]:
    """Extract (part_word, part_gloss) pairs in rendered DOM order from PartsHTML."""
    if not parts_html:
        return []
    cells = re.findall(
        r'<div class="part-cell">\s*<div class="part-word">(.*?)</div>\s*<div class="part-gloss mono">(.*?)</div>\s*</div>',
        parts_html,
        flags=re.DOTALL,
    )
    return [(html.unescape(w).strip(), html.unescape(g).strip()) for w, g in cells]


# ---------------------------------------------------------------------------
# C01: US English Spellings (REQ-CARD-01)
# ---------------------------------------------------------------------------

_STRICT_UK_SPELLINGS: tuple[str, ...] = (
    "colour", "colours", "coloured", "colouring", "colourful",
    "flavour", "flavours", "flavoured", "flavouring",
    "favour", "favours", "favoured", "favouring", "favourite", "favourites", "favourable", "unfavourable",
    "honour", "honours", "honoured", "honouring", "honourable", "dishonour", "dishonoured",
    "humour", "humours", "humoured",
    "labour", "labours", "laboured", "labourer", "labourers",
    "neighbour", "neighbours", "neighbouring", "neighbourhood", "neighbourhoods",
    "behaviour", "behaviours", "behavioural", "misbehaviour",
    "odour", "odours", "odourless",
    "rumour", "rumours", "rumoured",
    "savour", "savours", "savoured", "savoury",
    "vigour", "harbour", "harbours", "armour", "armoured", "parlour", "tumour", "tumours", "vapour", "valour", "clamour",
    "centre", "centres", "centred", "centring",
    "theatre", "theatres", "metre", "metres", "kilometre", "kilometres", "centimetre", "centimetres", "millimetre", "millimetres",
    "litre", "litres", "fibre", "fibres", "sombre", "spectre", "calibre", "sabre", "sabres", "meagre",
    "defence", "defences", "offence", "offences", "pretence", "licence", "licences",
    "practise", "practised", "practising",
    "catalogue", "catalogues", "catalogued",
    "programme", "programmes",
    "cheque", "cheques", "tyre", "tyres", "pyjamas", "kerb", "kerbs", "plough", "ploughs", "draught", "draughts",
    "mould", "moulds", "mouldy", "manoeuvre", "manoeuvres", "storey", "storeys",
    "grey", "greyish", "grey-haired", "cosy", "cosily", "cosiness",
    "mummy", "mummies", "mum",
    "traveller", "travellers", "travelling", "travelled",
    "cancelled", "cancelling", "modelling", "modelled", "labelling", "labelled", "jewellery", "marvellous",
    "combatting", "combatted", "focussed", "focussing", "biassed", "benefitted", "benefitting",
    "counselled", "counselling", "counsellor", "counsellors", "quarrelled", "signalled", "signalling", "fuelled", "fuelling",
    "skilful", "fulfil", "fulfils", "enrol", "enrols", "enrolment", "woollen",
    "judgement", "judgements", "acknowledgement", "ageing",
    "recognise", "recognises", "recognised", "recognising",
    "realise", "realises", "realised", "realising",
    "organise", "organises", "organised", "organising", "organisation", "organisations",
    "apologise", "apologises", "apologised", "criticise", "criticises", "criticised",
    "emphasise", "emphasises", "emphasised", "minimise", "maximise", "prioritise", "summarise", "specialise", "specialised",
    "analyse", "analyses", "analysed", "analysing", "paralyse", "paralysed", "catalyse",
    "paediatric", "oedema", "foetus", "diarrhoea", "anaemia", "anaesthesia", "oesophagus",
    "sceptic", "sceptical", "scepticism", "artefact", "artefacts", "aeroplane", "aeroplanes", "aluminium",
    "per cent",
)
_STRICT_UK_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(w) for w in sorted(set(_STRICT_UK_SPELLINGS), key=len, reverse=True)) + r")\b",
    re.IGNORECASE,
)

_BORDERLINE_UK_SPELLING_RE = re.compile(
    r"\b(?:whisky|whiskies|axe|axes|archaeological|archaeology|archaeologist|dialogue|dialogues|tonne|tonnes|towards|afterwards|backwards|forwards|upwards|downwards)\b",
    re.IGNORECASE,
)


def check_c01_us_spellings(apkg: dict[str, Any]) -> dict[str, Any]:
    primary_hits: list[dict[str, Any]] = []
    primary_cards: set[str] = set()
    borderline_primary: list[dict[str, Any]] = []
    secondary_hits: list[dict[str, Any]] = []

    for rec in apkg["notes"]:
        f = rec["f"]
        for fld in ("Definition", "ExampleEN"):
            txt = f[fld]
            for m in _STRICT_UK_RE.finditer(txt):
                primary_cards.add(rec["ckey"])
                primary_hits.append(
                    {"qid": rec["qid"], "ckey": rec["ckey"], "field": fld, "word": m.group(0), "text": txt}
                )
            for m in _BORDERLINE_UK_SPELLING_RE.finditer(txt):
                borderline_primary.append(
                    {"qid": rec["qid"], "ckey": rec["ckey"], "field": fld, "word": m.group(0), "text": txt}
                )

        for fld in ("Story", "Mnemonic", "DisambigHint"):
            txt = f[fld]
            for m in _STRICT_UK_RE.finditer(txt):
                w = m.group(0)
                if fld == "Story" and w.lower() in {"organisation", "analyses", "analyse"}:
                    continue
                secondary_hits.append(
                    {"qid": rec["qid"], "ckey": rec["ckey"], "field": fld, "word": w, "text": txt}
                )
        for pword, pgloss in parse_parts_html(rec["raw"]["PartsHTML"]):
            for m in _STRICT_UK_RE.finditer(pgloss):
                secondary_hits.append(
                    {"qid": rec["qid"], "ckey": rec["ckey"], "field": "PartsHTML", "word": m.group(0), "text": f"{pword}: {pgloss}"}
                )

    return {
        "strict_primary_occurrences": len(primary_hits),
        "strict_primary_cards": len(primary_cards),
        "strict_primary_list": primary_hits,
        "borderline_primary_occurrences": len(borderline_primary),
        "borderline_primary_list": borderline_primary,
        "secondary_occurrences": len(secondary_hits),
        "secondary_cards": len({x["ckey"] for x in secondary_hits}),
        "secondary_list": secondary_hits,
    }


# ---------------------------------------------------------------------------
# C02: UK Idioms & Lexical Variants (REQ-CARD-01)
# ---------------------------------------------------------------------------

_CLEAR_UK_IDIOMS: list[tuple[str, re.Pattern[str], Any]] = [
    ("grammar school (for Gymnasium)", re.compile(r"\bgrammar school\b", re.I), lambda r, t: True),
    ("petrol", re.compile(r"\bpetrol\b", re.I), lambda r, t: True),
    ("lorry", re.compile(r"\blorry\b", re.I), lambda r, t: True),
    ("bloke", re.compile(r"\bbloke\b", re.I), lambda r, t: True),
    ("motorway", re.compile(r"\bmotorway\b", re.I), lambda r, t: True),
    ("trousers", re.compile(r"\btrousers\b", re.I), lambda r, t: True),
    ("rubbish", re.compile(r"\brubbish\b", re.I), lambda r, t: True),
    ("Fancy a ...", re.compile(r"\bFancy a\b"), lambda r, t: True),
    ("high street", re.compile(r"\bhigh street\b", re.I), lambda r, t: True),
    ("mobile phone", re.compile(r"\bmobile phones?\b", re.I), lambda r, t: True),
    ("marquee (tent)", re.compile(r"\bmarquee\b", re.I), lambda r, t: "tent" in t.lower()),
    ("pitch (sports field)", re.compile(r"\bstorm the pitch\b", re.I), lambda r, t: True),
    ("to rent, to hire", re.compile(r"\bto rent,\s*to hire\b", re.I), lambda r, t: True),
    ("flat (apartment)", re.compile(r"\bapartment,\s*flat\b|\bflat,\s*apartment\b", re.I), lambda r, t: True),
    ("lift (elevator)", re.compile(r"\belevator,\s*lift\b|\blift,\s*elevator\b", re.I), lambda r, t: True),
    ("holiday(s) for vacation", re.compile(r"\b(?:holiday,\s*vacation|school holidays|summer holidays|winter holiday|during the holiday|forward to the holidays)\b", re.I), lambda r, t: True),
    ("football for soccer", re.compile(r"\b(?:world cup in football|football player|football team)\b", re.I), lambda r, t: True),
    ("at university (anarthrous)", re.compile(r"\bat university\b", re.I), lambda r, t: True),
    ("sweets (candy)", re.compile(r"\bgreedy for sweets\b", re.I), lambda r, t: True),
    ("tap (faucet)", re.compile(r"\btap,\s*faucet\b|\bturn off the tap\b", re.I), lambda r, t: True),
    ("bin (trash can)", re.compile(r"\bbin,\s*dumpster\b|\b(?:trash|waste) in(?:to)? the bin\b", re.I), lambda r, t: True),
    ("timetable (schedule)", re.compile(r"\btimetable,\s*schedule\b", re.I), lambda r, t: True),
    ("toilet (restroom)", re.compile(r"\bwhere is the toilet\b", re.I), lambda r, t: True),
    ("queue (line)", re.compile(r"\bline,\s*queue\b", re.I), lambda r, t: True),
]

_DISAMBIG_UK_IDIOMS = re.compile(r"\b(?:full stop|to hire/lease)\b", re.I)

_BORDERLINE_UK_IDIOMS: list[tuple[str, re.Pattern[str]]] = [
    ("cinema", re.compile(r"\bcinema\b", re.I)),
    ("autumn", re.compile(r"\bautumn\b", re.I)),
    ("railway", re.compile(r"\brailways?\b", re.I)),
    ("tram", re.compile(r"\btrams?\b", re.I)),
    ("pub", re.compile(r"\bpubs?\b", re.I)),
    ("cupboard", re.compile(r"\bcupboards?\b", re.I)),
    ("parcel", re.compile(r"\bparcels?\b", re.I)),
    ("rucksack", re.compile(r"\brucksacks?\b", re.I)),
    ("ground floor", re.compile(r"\bground floor\b", re.I)),
    ("mate", re.compile(r"\bmate\b", re.I)),
    ("banknote", re.compile(r"\bbanknotes?\b", re.I)),
]


def check_c02_uk_idioms(apkg: dict[str, Any]) -> dict[str, Any]:
    clear_hits: list[dict[str, Any]] = []
    clear_cards: set[str] = set()
    disambig_uk_hits: list[dict[str, Any]] = []
    borderline_counts: Counter[str] = Counter()
    borderline_hits: list[dict[str, Any]] = []

    for rec in apkg["notes"]:
        f = rec["f"]
        for fld in ("Definition", "ExampleEN"):
            txt = f[fld]
            for label, pat, pred in _CLEAR_UK_IDIOMS:
                if pat.search(txt) and pred(rec, txt):
                    clear_cards.add(rec["ckey"])
                    clear_hits.append(
                        {"qid": rec["qid"], "ckey": rec["ckey"], "field": fld, "label": label, "text": txt}
                    )
            for label, pat in _BORDERLINE_UK_IDIOMS:
                if pat.search(txt):
                    borderline_counts[label] += 1
                    borderline_hits.append(
                        {"qid": rec["qid"], "ckey": rec["ckey"], "field": fld, "label": label, "text": txt}
                    )
        dh = f["DisambigHint"]
        if dh and _DISAMBIG_UK_IDIOMS.search(dh):
            disambig_uk_hits.append({"qid": rec["qid"], "ckey": rec["ckey"], "hint": dh})

    return {
        "clear_occurrences": len(clear_hits),
        "clear_cards": len(clear_cards),
        "clear_list": clear_hits,
        "disambig_uk_idioms": disambig_uk_hits,
        "borderline_counts": dict(borderline_counts.most_common()),
        "borderline_occurrences": len(borderline_hits),
    }


# ---------------------------------------------------------------------------
# C03: Classroom-Safe (PG) Taste Scanner (REQ-CARD-05)
# ---------------------------------------------------------------------------

_PG_CLEAR_EN_REGEX = re.compile(
    r"\b(?:cock|penis|dick|fuck\w*|shit\w*|bullshit|bitch\w*|cunt|slut|whore|asshole|bastard|"
    r"rape[ds]?|raping|fellatio|having sex|suicide|shot\s+the\s+enemy\s+dead)\b",
    re.IGNORECASE,
)
_PG_CLEAR_DE_REGEX = re.compile(
    r"\b(?:vergewaltig\w*|haben\s+sex|selbstmord|suizid|erschoss\s+den\s+feind|fotze|hure|scheiß\w*|arschloch|fick\w*)\b",
    re.IGNORECASE,
)

_PG_SENSITIVE_EN_REGEX = re.compile(
    r"\b(?:nude|naked|sexy|sexual\w*|hell|vomit|throw up|hangover|whisky|whiskey|cannabis|cigarette|blood alcohol|"
    r"murder\w*|corpse|dead woman|dead body|killing|kill|assassination|"
    r"terrorist\w*|terrorism|hostage|bomb\w*|pistol\w*|bloody|revenge|"
    r"nazi\w*|holocaust|antisemit\w*|racism|communist|deport\w*)\b",
    re.IGNORECASE,
)
_PG_SENSITIVE_DE_REGEX = re.compile(
    r"\b(?:nackt\w*|sexy|sexuell\w*|hölle|geil\w*|maul\w*|übergeben|kater|promille|"
    r"cannabis|zigarette|mord\w*|mörder\w*|leiche|tötung|töten|umbringen|attentat|"
    r"terrorist\w*|terrorismus|geisel|bombe|abzug|pistole|blutig|rache|"
    r"nazi\w*|holocaust|antisemit\w*|rassismus|abschieb\w*)\b",
    re.IGNORECASE,
)

_POLITICIAN_PARTY_RE = re.compile(
    r"\b(?:trump|biden|obama|putin|merkel|scholz|habeck|baerbock|weidel|hitler|stalin|mao|"
    r"cdu|csu|spd|afd|fdp|linkspartei|grünen-partei|mag[ae])\b",
    re.IGNORECASE,
)


def check_c03_pg_taste(apkg: dict[str, Any]) -> dict[str, Any]:
    clear_hits: list[dict[str, Any]] = []
    sensitive_hits: list[dict[str, Any]] = []
    politician_hits: list[dict[str, Any]] = []

    for rec in apkg["notes"]:
        f = rec["f"]
        ex_de_plain = strip_tags(f["ExampleDE"])
        en_text = f"{f['Definition']} || {f['ExampleEN']}"
        m_clear = _PG_CLEAR_EN_REGEX.findall(en_text) + _PG_CLEAR_DE_REGEX.findall(ex_de_plain)
        if m_clear:
            clear_hits.append({
                "qid": rec["qid"],
                "ckey": rec["ckey"],
                "word": f["Word"],
                "def": f["Definition"],
                "ex_de": f["ExampleDE"],
                "ex_en": f["ExampleEN"],
                "matches": sorted(set(x.lower() for x in m_clear)),
            })
        else:
            m_sens = _PG_SENSITIVE_EN_REGEX.findall(en_text) + _PG_SENSITIVE_DE_REGEX.findall(ex_de_plain)
            if m_sens:
                sensitive_hits.append({
                    "qid": rec["qid"],
                    "ckey": rec["ckey"],
                    "word": f["Word"],
                    "def": f["Definition"],
                    "ex_de": f["ExampleDE"],
                    "ex_en": f["ExampleEN"],
                    "matches": sorted(set(x.lower() for x in m_sens)),
                })

        m_pol = _POLITICIAN_PARTY_RE.findall(f"{ex_de_plain} || {f['ExampleEN']}")
        if m_pol:
            politician_hits.append({
                "qid": rec["qid"],
                "ckey": rec["ckey"],
                "ex_de": f["ExampleDE"],
                "ex_en": f["ExampleEN"],
                "matches": m_pol,
            })

    return {
        "clear_pg_count": len(clear_hits),
        "clear_pg_list": clear_hits,
        "sensitive_triage_count": len(sensitive_hits),
        "sensitive_triage_list": sensitive_hits,
        "politician_party_hits": politician_hits,
    }


# ---------------------------------------------------------------------------
# C04 & C05: ExampleDE Grammar, Orthography, Separability & Bolding
# (REQ-CARD-06, REQ-CARD-07)
# ---------------------------------------------------------------------------

_LANGUAGE_ADJS = frozenset({
    "deutsch", "englisch", "französisch", "spanisch", "russisch",
    "chinesisch", "japanisch", "italienisch", "polnisch", "arabisch",
    "türkisch", "griechisch", "portugiesisch", "niederländisch", "lateinisch",
})

_SEP_PREFIX_SET = frozenset({
    "ab", "an", "auf", "aus", "bei", "dar", "ein", "empor", "entgegen",
    "fort", "her", "herab", "heran", "herauf", "heraus", "herbei", "herein",
    "herüber", "herum", "herunter", "hervor", "hin", "hinab", "hinauf",
    "hinaus", "hinein", "hinüber", "hinunter", "hinweg", "hinzu", "los",
    "mit", "nach", "nieder", "statt", "teil", "über", "um", "unter", "vor",
    "voran", "voraus", "vorbei", "vorher", "vorüber", "weg", "weiter",
    "wieder", "zu", "zurecht", "zurück", "zusammen",
})

_TRUE_SWISS_SS_RE = re.compile(
    r"\b(?:ausser|Ausser|Grösse|Grössen|Strasse|Strassen|gross|grosse|grossen|grosser|grosses|"
    r"heiss|heisse|heissen|Fuss|Fussball|Draussen|draussen|Massnahme|Massnahmen|schliessen|geniessen|fliessen|giessen|stossen|heissen)\b"
)
_PRE_1996_SZ_RE = re.compile(
    r"\b(?:daß|muß|mußte|mußten|läßt|wußte|wußten|paßt|paßte|faßt|faßte|haßt|haßte|fluß|schluß|kuß|nuß|biß|riß)\b",
    re.IGNORECASE,
)
_REFL_PRONS = frozenset({"mich", "mir", "dich", "dir", "sich", "uns", "euch"})
_CORREL_CONJS = frozenset({"sowohl", "weder", "entweder"})


def check_c04_c05_example_de(
    apkg: dict[str, Any],
    plan_by_ckey: dict[str, Any],
    wiki: WiktionaryIndex,
) -> dict[str, Any]:
    no_bold: list[str] = []
    empty_bold: list[str] = []
    partial_bold_spans: list[dict[str, str]] = []
    nonsep_multi_bold: list[dict[str, Any]] = []
    nonsep_multi_bold_defective: list[dict[str, Any]] = []
    sep_bold_anomalies: list[dict[str, Any]] = []
    multiword_bold: list[dict[str, Any]] = []
    multiword_bold_extraneous_noun: list[dict[str, Any]] = []
    detached_insep_verbs: list[dict[str, Any]] = []
    lowercase_lang_adjs: list[dict[str, Any]] = []
    swiss_ss_hits: list[dict[str, Any]] = []
    pre_1996_hits: list[dict[str, Any]] = []
    broken_dup_token_hits: list[dict[str, Any]] = []
    noun_gender_mismatches: list[dict[str, Any]] = []
    punct_or_cap_issues: list[dict[str, Any]] = []

    comp_exists_cache: dict[str, bool] = {}

    def is_sep_compound_in_wiki(pref: str, lemma: str) -> bool:
        cand = pref + lemma
        if cand not in comp_exists_cache:
            entries = wiki.lookup_exact(cand, include_inflections=False)
            comp_exists_cache[cand] = any(e.pos == "verb" and e.morph.get("separable") for e in entries)
        return comp_exists_cache[cand]

    for rec in apkg["notes"]:
        ckey = rec["ckey"]
        item = plan_by_ckey.get(ckey)
        if item is None:
            continue
        f = rec["f"]
        ex_de = f["ExampleDE"]
        plain = strip_tags(ex_de).strip()
        ex_en = f["ExampleEN"].strip()
        is_sep = item.pos == "verb" and bool((item.morph or {}).get("separable"))

        if plain and not plain[0].isupper() and plain[0] not in '„"»«':
            punct_or_cap_issues.append({"qid": rec["qid"], "ckey": ckey, "issue": "lowercase_start_de", "ex_de": ex_de})
        if plain and plain[-1] not in '.!?"“»«':
            punct_or_cap_issues.append({"qid": rec["qid"], "ckey": ckey, "issue": "missing_end_punct_de", "ex_de": ex_de})
        if "  " in plain:
            punct_or_cap_issues.append({"qid": rec["qid"], "ckey": ckey, "issue": "double_space_de", "ex_de": ex_de})

        m_ss = _TRUE_SWISS_SS_RE.findall(plain)
        if m_ss:
            swiss_ss_hits.append({"qid": rec["qid"], "ckey": ckey, "tokens": m_ss, "ex_de": ex_de})
        m_96 = _PRE_1996_SZ_RE.findall(plain)
        if m_96:
            pre_1996_hits.append({"qid": rec["qid"], "ckey": ckey, "tokens": m_96, "ex_de": ex_de})

        bold_spans = [(m.start(), m.end(), m.group(1)) for m in re.finditer(r"<b>(.*?)</b>", ex_de)]
        if not bold_spans:
            no_bold.append(f"#{rec['qid']} {ckey}")
        for st, en, inner in bold_spans:
            if not inner.strip():
                empty_bold.append(f"#{rec['qid']} {ckey}")
            before_ch = ex_de[st - 1] if st > 0 else ""
            after_ch = ex_de[en] if en < len(ex_de) else ""
            if (before_ch and before_ch.isalpha()) or (after_ch and after_ch.isalpha()):
                partial_bold_spans.append({"qid": rec["qid"], "ckey": ckey, "bold": inner, "ex_de": ex_de})
            if " " in inner.strip():
                entry = {"qid": rec["qid"], "ckey": ckey, "pos": item.pos, "bold": inner, "ex_de": ex_de}
                multiword_bold.append(entry)
                if item.pos == "noun":
                    multiword_bold_extraneous_noun.append(entry)

        # Non-separable multi-bold (sub-bucket defective vs stylistic reflexive/correlative/dual-sense)
        if not is_sep and len(bold_spans) >= 2:
            bolds = [b[2] for b in bold_spans]
            rec_mb = {"qid": rec["qid"], "ckey": ckey, "pos": item.pos, "bolds": bolds, "ex_de": ex_de}
            nonsep_multi_bold.append(rec_mb)
            is_correl = item.lemma.lower() in _CORREL_CONJS
            toks_low_all = re.findall(r"[a-zäöüß]+", plain.lower())
            is_refl_pair = item.pos == "verb" and any(b.lower() in _REFL_PRONS for b in bolds) and toks_low_all.count("sich") < 2
            is_valid_dual_adj = item.pos == "adj" and len(bolds) == 2 and bolds[0].lower() == bolds[1].lower() == item.lemma.lower()
            if not (is_correl or is_refl_pair or is_valid_dual_adj):
                nonsep_multi_bold_defective.append(rec_mb)

        # Separable verb bolding audit (check preposition_plus_fused_verb BEFORE second_bold_not_prefix!)
        if is_sep:
            pref = (item.morph or {}).get("sep_prefix", "")
            stem = (item.morph or {}).get("sep_stem", "")
            bolds = [b[2] for b in bold_spans]
            if len(bolds) > 2:
                sep_bold_anomalies.append({"qid": rec["qid"], "ckey": ckey, "issue": "gt2_bolds", "bolds": bolds, "ex_de": ex_de})
            elif len(bolds) == 2:
                b0, b1 = bolds[0], bolds[1]
                if bold_spans[0][1] == bold_spans[1][0]:
                    sep_bold_anomalies.append({"qid": rec["qid"], "ckey": ckey, "issue": "adjacent_split_bold", "bolds": bolds, "ex_de": ex_de})
                elif b0.lower() == pref.lower() and b1.lower().startswith(pref.lower()):
                    sep_bold_anomalies.append({"qid": rec["qid"], "ckey": ckey, "issue": "preposition_plus_fused_verb", "expected_prefix": pref, "bolds": bolds, "ex_de": ex_de})
                elif b1.lower() != pref.lower() and not (b0.lower() == pref.lower() and b1.lower().startswith(stem[:3].lower())):
                    sep_bold_anomalies.append({"qid": rec["qid"], "ckey": ckey, "issue": "second_bold_not_prefix", "expected_prefix": pref, "bolds": bolds, "ex_de": ex_de})

        # Inseparable / simple verb detached as separable compound verb
        if item.pos == "verb" and not is_sep:
            toks = re.findall(r"[A-Za-zÄÖÜäöüß]+", plain)
            if len(toks) >= 2:
                last_tok = toks[-1].lower()
                candidate_prefs: list[tuple[str, str]] = []
                if len(bold_spans) >= 2 and bold_spans[1][2].lower() in _SEP_PREFIX_SET:
                    candidate_prefs.append((bold_spans[1][2].lower(), "bolded_detached_prefix"))
                elif last_tok in _SEP_PREFIX_SET and last_tok != item.lemma.lower():
                    candidate_prefs.append((last_tok, "clause_final_detached_prefix"))
                for cp, how in candidate_prefs:
                    if is_sep_compound_in_wiki(cp, item.lemma):
                        detached_insep_verbs.append({
                            "qid": rec["qid"],
                            "ckey": ckey,
                            "lemma": item.lemma,
                            "detected_compound": cp + item.lemma,
                            "how": how,
                            "ex_de": ex_de,
                            "ex_en": ex_en,
                        })

        # Language adjective used as lowercase noun after lernen/sprechen/verstehen/können
        if item.pos == "adj" and item.lemma in _LANGUAGE_ADJS:
            if re.search(rf"\b(?:lerne|lernt|lernen|spreche|spricht|sprechen|verstehe|versteht|kann|können)\b.*\b{re.escape(item.lemma)}\b", plain):
                lowercase_lang_adjs.append({"qid": rec["qid"], "ckey": ckey, "ex_de": ex_de, "ex_en": ex_en})

        # Broken duplicate verb/reflexive token anomaly (exclude intentional dual-sense adjectives like sauer)
        toks_lower = [t.lower() for t in re.findall(r"[A-Za-zÄÖÜäöüß]+", plain)]
        if item.pos == "verb" and len(bold_spans) >= 2 and bold_spans[0][2].lower() == bold_spans[1][2].lower():
            broken_dup_token_hits.append({"qid": rec["qid"], "ckey": ckey, "token": bold_spans[0][2], "ex_de": ex_de})
        if toks_lower.count("sich") >= 2:
            broken_dup_token_hits.append({"qid": rec["qid"], "ckey": ckey, "token": "sich(x2)", "ex_de": ex_de})

        # Noun gender/determiner mismatch check (allows 0–1 intervening LOWERCASE adjective & checks m/f/n!)
        if item.pos == "noun":
            g = item.disambiguator or (item.morph or {}).get("gender", "")
            m_art = re.search(
                r"\b(?i:der|die|das|ein|eine|einen|einem|einer|eines|dieser|diese|dieses|diesen|diesem)\s+"
                r"(?:[a-zäöüß]+\s+)?<b>([^<]+)</b>",
                ex_de,
            )
            if m_art:
                art = re.match(r"[A-Za-z]+", m_art.group(0)).group(0).lower()  # type: ignore[union-attr]
                bword = m_art.group(1)
                if bword == item.lemma:
                    if g == "n" and (art == "einen" or (art in {"der", "dieser"} and m_art.start() == 0)):
                        noun_gender_mismatches.append({"qid": rec["qid"], "ckey": ckey, "word": f["Word"], "art": art, "ex_de": ex_de})
                    elif g == "m" and art in {"das", "dieses", "eine"}:
                        noun_gender_mismatches.append({"qid": rec["qid"], "ckey": ckey, "word": f["Word"], "art": art, "ex_de": ex_de})
                    elif g == "f" and art in {"das", "einen", "dieses", "diesen"}:
                        noun_gender_mismatches.append({"qid": rec["qid"], "ckey": ckey, "word": f["Word"], "art": art, "ex_de": ex_de})
                    elif g in {"m", "n"} and art == "die" and not (item.morph or {}).get("plural"):
                        noun_gender_mismatches.append({"qid": rec["qid"], "ckey": ckey, "word": f["Word"], "art": art, "ex_de": ex_de})

    return {
        "no_bold_count": len(no_bold),
        "empty_bold_count": len(empty_bold),
        "partial_bold_unique_cards": len({x["ckey"] for x in partial_bold_spans}),
        "partial_bold_spans": len(partial_bold_spans),
        "partial_bold_list": partial_bold_spans,
        "nonsep_multi_bold_total": len(nonsep_multi_bold),
        "nonsep_multi_bold_defective": len(nonsep_multi_bold_defective),
        "nonsep_multi_bold_defective_list": nonsep_multi_bold_defective,
        "sep_bold_anomalies_count": len(sep_bold_anomalies),
        "sep_bold_anomalies_list": sep_bold_anomalies,
        "multiword_bold_total": len(multiword_bold),
        "multiword_bold_extraneous_noun_count": len(multiword_bold_extraneous_noun),
        "multiword_bold_extraneous_noun_list": multiword_bold_extraneous_noun,
        "detached_insep_verbs_count": len(detached_insep_verbs),
        "detached_insep_verbs_list": detached_insep_verbs,
        "lowercase_lang_adjs_count": len(lowercase_lang_adjs),
        "lowercase_lang_adjs_list": lowercase_lang_adjs,
        "swiss_ss_count": len(swiss_ss_hits),
        "swiss_ss_list": swiss_ss_hits,
        "pre_1996_count": len(pre_1996_hits),
        "broken_dup_token_hits": broken_dup_token_hits,
        "noun_gender_mismatches_count": len(noun_gender_mismatches),
        "noun_gender_mismatches": noun_gender_mismatches,
        "punct_or_cap_issues": punct_or_cap_issues,
    }


# ---------------------------------------------------------------------------
# C06: CEFR Word-Count Ceilings & Balanced HTML (REQ-CARD-08)
# ---------------------------------------------------------------------------

def check_c06_cefr_and_html(apkg: dict[str, Any], plan_by_ckey: dict[str, Any]) -> dict[str, Any]:
    cefr_by_rank_viols: list[dict[str, Any]] = []
    cefr_by_pos_viols: list[dict[str, Any]] = []
    html_errors: list[dict[str, Any]] = []
    plain_html_leaks: list[dict[str, Any]] = []

    html_fields = ("ExampleDE", "PartsHTML", "Conjugation")
    plain_fields = ("Word", "WordSub", "IPA", "POS", "ProdPOS", "Definition", "DisambigHint", "ExampleEN", "PrerequisiteFor", "Story", "Mnemonic", "StorySource")

    for rec in apkg["notes"]:
        ckey = rec["ckey"]
        item = plan_by_ckey.get(ckey)
        if item is None:
            continue
        plain_de = strip_tags(rec["f"]["ExampleDE"]).strip()
        toks = re.findall(r"[A-Za-zÄÖÜäöüß]+", plain_de)
        n_toks = len(toks)
        _, max_by_rank = cefr_band_for_rank(item.freq_rank, item.position)
        _, max_by_pos = cefr_band_for_rank(None, item.position)

        if n_toks > max_by_rank:
            cefr_by_rank_viols.append({"qid": rec["qid"], "ckey": ckey, "n_toks": n_toks, "max": max_by_rank, "ex_de": rec["f"]["ExampleDE"]})
        if n_toks > max_by_pos:
            cefr_by_pos_viols.append({
                "qid": rec["qid"],
                "ckey": ckey,
                "position": item.position,
                "freq_rank": item.freq_rank,
                "n_toks": n_toks,
                "max_by_pos": max_by_pos,
                "max_by_rank": max_by_rank,
                "ex_de": rec["f"]["ExampleDE"],
            })

        for fld in html_fields:
            errs = check_html_balanced(rec["raw"][fld])
            if errs:
                html_errors.append({"qid": rec["qid"], "ckey": ckey, "field": fld, "errors": errs})
        for fld in plain_fields:
            val = rec["raw"][fld]
            if "<" in val or ">" in val:
                plain_html_leaks.append({"qid": rec["qid"], "ckey": ckey, "field": fld, "val": val})

    return {
        "cefr_by_rank_violations": len(cefr_by_rank_viols),
        "cefr_by_pos_violations": len(cefr_by_pos_viols),
        "cefr_by_pos_list": cefr_by_pos_viols,
        "html_balance_errors": len(html_errors),
        "plain_field_angle_bracket_leaks": len(plain_html_leaks),
    }


# ---------------------------------------------------------------------------
# C07, C08, C09: Excluded Root Etymologies & Story Quality
# (REQ-CARD-09, REQ-CARD-10, REQ-CARD-11)
# ---------------------------------------------------------------------------

_EXCLUDED_STATUSES = frozenset({"skipped_low_freq", "archaic_or_bound", "skipped_opaque"})
_MARKDOWN_RE = re.compile(r"(?:\*\*[^*]+\*\*|\*[^*\s][^*]*[^*\s]\*|`[^`]+`|\[[^\]]+\]\([^)]+\)|^#{1,6}\s)", re.MULTILINE)
_PIE_PGMC_RE = re.compile(
    r"(?:\bProto-Indo-European\b|\bProto-Germanic\b|\bProto-West\s+Germanic\b|\bUrindogermanisch\b|\bUrgermanisch\b|\bPIE\b|\*[a-zäöüāēīōūþð]{2,})",
    re.IGNORECASE,
)
_TEXTBOOK_JARGON_RE = re.compile(
    r"\b(?:Old English|Old High German|Middle High German|Middle Low German|Old Saxon|Old Norse|Gothic|Frisian)\b",
    re.IGNORECASE,
)
_DUTCH_COGNATE_RE = re.compile(r"\b(?:cognate|related)\b[^.]{0,30}\bDutch\b|\bDutch\s+word\b", re.IGNORECASE)
_DUTCH_ANY_RE = re.compile(r"\bDutch\b", re.IGNORECASE)
_MEANING_CUE_RE = re.compile(
    r"(?:meaning|means|meant|literally|word\s+for|from\s+the\s+root\s+for|signifying|denoting|translated\s+as|\([^)]{2,}\)|'[^']{2,}'|\"[^\"]{2,}\")",
    re.IGNORECASE,
)
_PROPER_PLACE_ROOTS = frozenset({
    "England", "Frankfurt", "Köln", "Bonn", "Dresden", "London", "Zürich", "Mainz", "Augsburg",
})
_TRANSLIT_EQUIV: dict[str, tuple[str, ...]] = {
    "δῆμος": ("demos",),
    "Prinzess": ("princesse", "prinzess"),
    "be- -en": ("be-",),
    "Spiel/spielen": ("spiel",),
    "Bericht erstatten": ("bericht", "erstatten"),
}


def count_sentences(text: str) -> int:
    t = (text or "").strip()
    if not t:
        return 0
    masked = re.sub(r"\b(?:e\.g|i\.e|etc|vs|cf|ca|St|Mr|Mrs|Dr|Prof)\.", "ABBR", t)
    masked = masked.replace("...", "ELLIPSIS")
    parts = [p.strip() for p in re.split(r"[.!?]+(?:\s+|$)", masked) if p.strip()]
    return len(parts)


def check_c07_c08_c09_etymology(apkg: dict[str, Any], plan_by_ckey: dict[str, Any]) -> dict[str, Any]:
    excl_cards: list[dict[str, Any]] = []
    excl_blank_gloss_cards: list[dict[str, Any]] = []
    excl_empty_story: list[dict[str, Any]] = []
    excl_missing_root_name_strict: list[dict[str, Any]] = []
    excl_missing_literal_meaning_strict: list[dict[str, Any]] = []
    excl_short_stories: list[dict[str, Any]] = []
    active_blank_gloss = 0

    all_stories = 0
    over_40_words: list[dict[str, Any]] = []
    over_2_sentences: list[dict[str, Any]] = []
    markdown_stories: list[dict[str, Any]] = []
    pie_stories: list[dict[str, Any]] = []
    textbook_jargon_stories: list[dict[str, Any]] = []
    dutch_cognate_stories: list[dict[str, Any]] = []
    dutch_loanword_stories: list[dict[str, Any]] = []
    short_story_sources: list[dict[str, Any]] = []
    quote_blanked_cards: list[dict[str, Any]] = []
    non_excl_comp_empty_story: list[dict[str, Any]] = []
    max_story_words = (0, "")

    for rec in apkg["notes"]:
        ckey = rec["ckey"]
        item = plan_by_ckey.get(ckey)
        if item is None:
            continue
        f = rec["f"]
        story = f["Story"].strip()
        story_src = f["StorySource"].strip()
        parts_cells = parse_parts_html(rec["raw"]["PartsHTML"])

        if "quote-blanked" in rec["tags"]:
            quote_blanked_cards.append({"qid": rec["qid"], "ckey": ckey, "kind": item.kind, "word": f["Word"]})

        excl_parts = [p for p in item.lexical_parts if p.get("status") in _EXCLUDED_STATUSES]
        active_parts = [p for p in item.lexical_parts if p.get("status") not in _EXCLUDED_STATUSES]
        for p in active_parts:
            if not (p.get("part_gloss") or "").strip():
                active_blank_gloss += 1

        if excl_parts:
            blank_in_html = [pw for pw, pg in parts_cells if not pg]
            excl_names = [p.get("part", "") for p in excl_parts]
            excl_cards.append({"qid": rec["qid"], "ckey": ckey, "excl_parts": excl_names, "statuses": [p.get("status") for p in excl_parts]})
            if blank_in_html:
                excl_blank_gloss_cards.append({"qid": rec["qid"], "ckey": ckey, "blank_parts": blank_in_html})
            if not story:
                excl_empty_story.append({"qid": rec["qid"], "ckey": ckey, "excl_parts": excl_names})
            else:
                story_low = story.lower()
                missing_names = []
                for en in excl_names:
                    clean_en = re.sub(r"^[a-z]{2,3}:", "", en)
                    ascii_en = clean_en.translate(str.maketrans("āēīōūĀĒĪŌŪéèê", "aeiouAEIOUeee")).lower()
                    cands = [clean_en.lower(), ascii_en] + list(_TRANSLIT_EQUIV.get(clean_en, ()))
                    if not any(c in story_low for c in cands):
                        missing_names.append(en)
                if missing_names:
                    excl_missing_root_name_strict.append({"qid": rec["qid"], "ckey": ckey, "missing": missing_names, "story": story})
                if not any(en in _PROPER_PLACE_ROOTS for en in excl_names) and not _MEANING_CUE_RE.search(story):
                    excl_missing_literal_meaning_strict.append({"qid": rec["qid"], "ckey": ckey, "excl_parts": excl_names, "story": story})
                if len(story.split()) < 12:
                    excl_short_stories.append({"qid": rec["qid"], "ckey": ckey, "words": len(story.split()), "excl_parts": excl_names, "story": story})
        elif item.kind in {"compound", "derivation"} and not story:
            non_excl_comp_empty_story.append({"qid": rec["qid"], "ckey": ckey, "kind": item.kind, "word": f["Word"]})

        if story:
            all_stories += 1
            wcount = len(story.split())
            if wcount > max_story_words[0]:
                max_story_words = (wcount, f"#{rec['qid']} {ckey}")
            if wcount > 40:
                over_40_words.append({"qid": rec["qid"], "ckey": ckey, "words": wcount, "story": story})
            scount = count_sentences(story)
            if scount > 2:
                over_2_sentences.append({
                    "qid": rec["qid"],
                    "ckey": ckey,
                    "sentences": scount,
                    "is_excluded_root": bool(excl_parts),
                    "story": story,
                })
            if _MARKDOWN_RE.search(story):
                markdown_stories.append({"qid": rec["qid"], "ckey": ckey, "story": story})
            # Strip Markdown italics before scanning for PIE *reconstructions so both can't mask each other
            story_no_md = re.sub(r"\*[A-Za-z]+\*", "", story)
            if _PIE_PGMC_RE.search(story_no_md):
                pie_stories.append({"qid": rec["qid"], "ckey": ckey, "story": story})
            if _TEXTBOOK_JARGON_RE.search(story):
                textbook_jargon_stories.append({"qid": rec["qid"], "ckey": ckey, "matches": _TEXTBOOK_JARGON_RE.findall(story), "story": story})
            if _DUTCH_ANY_RE.search(story):
                if _DUTCH_COGNATE_RE.search(story):
                    dutch_cognate_stories.append({"qid": rec["qid"], "ckey": ckey, "story": story})
                else:
                    dutch_loanword_stories.append({"qid": rec["qid"], "ckey": ckey, "story": story})
            if story_src and len(story_src) < 8:
                short_story_sources.append({"qid": rec["qid"], "ckey": ckey, "len": len(story_src), "story_source": story_src})

    moderne_story = apkg["notes_by_ckey"].get("Moderne|noun|f", {}).get("f", {}).get("Story", "")

    return {
        "excluded_root_cards_total": len(excl_cards),
        "excluded_blank_gloss_cards": len(excl_blank_gloss_cards),
        "active_parts_blank_gloss": active_blank_gloss,
        "excluded_empty_story_count": len(excl_empty_story),
        "excluded_empty_story_list": excl_empty_story,
        "excluded_missing_root_name_count": len(excl_missing_root_name_strict),
        "excluded_missing_root_name_list": excl_missing_root_name_strict,
        "excluded_missing_literal_meaning_count": len(excl_missing_literal_meaning_strict),
        "excluded_missing_literal_meaning_list": excl_missing_literal_meaning_strict,
        "excluded_short_stories_lt12_count": len(excl_short_stories),
        "excluded_short_stories_lt12_list": excl_short_stories,
        "quote_blanked_cards": quote_blanked_cards,
        "non_excl_comp_empty_story": non_excl_comp_empty_story,
        "all_stories_shipped": all_stories,
        "max_story_words": max_story_words,
        "over_40_words_count": len(over_40_words),
        "over_2_sentences_count": len(over_2_sentences),
        "over_2_sentences_excl_count": sum(1 for x in over_2_sentences if x["is_excluded_root"]),
        "over_2_sentences_list": over_2_sentences,
        "markdown_stories_count": len(markdown_stories),
        "markdown_stories_list": markdown_stories,
        "pie_pgmc_stories_count": len(pie_stories),
        "textbook_jargon_stories": textbook_jargon_stories,
        "dutch_cognate_stories": dutch_cognate_stories,
        "dutch_loanword_stories_count": len(dutch_loanword_stories),
        "short_story_sources_lt8": short_story_sources,
        "moderne_false_homograph_story": moderne_story,
    }


# ---------------------------------------------------------------------------
# C10: PartsHTML Prefix-Left Layout & Raw Wiktionary Syntax (REQ-CARD-12)
# ---------------------------------------------------------------------------

_LANG_CODE_RE = re.compile(r"^[a-z]{2,3}:")
_MACRON_RE = re.compile(r"[āēīōūĀĒĪŌŪéèêîôû]")
_UNHYPHENATED_AFFIX_SET = frozenset({
    "heit", "keit", "ung", "schaft", "tum", "nis", "chen", "lein", "ling",
    "lich", "bar", "sam", "haft", "los", "isch", "vize", "anti", "pseudo",
})


_FOREIGN_NON_MACRON_PARTS = frozenset({
    "financer", "critique", "critiquer", "comicus", "train", "garantir", "classique", "servir", "tragicus",
})


def check_c10_parts_html(apkg: dict[str, Any], wiki: WiktionaryIndex) -> dict[str, Any]:
    prefix_right_cards: list[dict[str, Any]] = []
    lang_code_leaks: list[dict[str, Any]] = []
    structural_syntax_leaks: list[dict[str, Any]] = []
    foreign_macron_parts: list[dict[str, Any]] = []
    other_non_german_foreign_parts: list[dict[str, Any]] = []
    total_with_parts = 0

    for rec in apkg["notes"]:
        cells = parse_parts_html(rec["raw"]["PartsHTML"])
        if not cells:
            continue
        total_with_parts += 1
        seen_non_prefix = False
        bad_prefixes: list[str] = []
        for pw, pg in cells:
            is_prefix = pw.endswith("-") and not pw.startswith("-")
            if is_prefix and seen_non_prefix:
                bad_prefixes.append(pw)
            if not is_prefix:
                seen_non_prefix = True
        if bad_prefixes:
            prefix_right_cards.append({"qid": rec["qid"], "ckey": rec["ckey"], "cells": cells})

        for pw, pg in cells:
            if _LANG_CODE_RE.match(pw):
                lang_code_leaks.append({"qid": rec["qid"], "ckey": rec["ckey"], "part": pw, "gloss": pg})
            elif "/" in pw or (" " in pw and not pw.startswith("-")) or (pw.lower() in _UNHYPHENATED_AFFIX_SET and not pg):
                structural_syntax_leaks.append({"qid": rec["qid"], "ckey": rec["ckey"], "part": pw, "gloss": pg})
            elif _MACRON_RE.search(pw) and not pg:
                foreign_macron_parts.append({"qid": rec["qid"], "ckey": rec["ckey"], "part": pw, "gloss": pg})
            elif not pg and pw.lower() in _FOREIGN_NON_MACRON_PARTS:
                other_non_german_foreign_parts.append({"qid": rec["qid"], "ckey": rec["ckey"], "part": pw, "gloss": pg})

    return {
        "total_cards_with_parts": total_with_parts,
        "prefix_right_count": len(prefix_right_cards),
        "prefix_right_samples": prefix_right_cards[:10],
        "lang_code_leaks": lang_code_leaks,
        "structural_syntax_leaks": structural_syntax_leaks,
        "foreign_macron_parts": foreign_macron_parts,
        "other_non_german_foreign_parts": other_non_german_foreign_parts,
    }


# ---------------------------------------------------------------------------
# C11: PrerequisiteFor Queue Positions vs Raw Freq Ranks (REQ-CARD-13)
# ---------------------------------------------------------------------------

def check_c11_prerequisite_for(apkg: dict[str, Any], plan_by_ckey: dict[str, Any]) -> dict[str, Any]:
    by_lemma: dict[str, list[tuple[int, int | None]]] = defaultdict(list)
    for item in plan_by_ckey.values():
        by_lemma[item.lemma].append((item.position, item.freq_rank))

    cards_with_prereq = 0
    total_labels = 0
    wrong_labels = 0
    matches_freq_rank = 0
    matches_queue_pos = 0
    max_delta = (0, "")
    off_ge_200 = 0
    samples: list[dict[str, Any]] = []

    for rec in apkg["notes"]:
        pf = rec["f"]["PrerequisiteFor"].strip()
        if not pf:
            continue
        cards_with_prereq += 1
        for m in re.finditer(r"([A-Za-zÄÖÜäöüß\-]+)\s*\(#(\d+)\)", pf):
            total_labels += 1
            lem, shown = m.group(1), int(m.group(2))
            cands = by_lemma.get(lem, [])
            pos_matches = any(p == shown for p, _ in cands)
            rank_matches = any(fr == shown for _, fr in cands)
            if pos_matches:
                matches_queue_pos += 1
            else:
                wrong_labels += 1
                if rank_matches:
                    matches_freq_rank += 1
                matched_pos = [p for p, fr in cands if fr == shown]
                if matched_pos:
                    delta = abs(matched_pos[0] - shown)
                    if delta >= 200:
                        off_ge_200 += 1
                    if delta > max_delta[0]:
                        max_delta = (delta, f"#{rec['qid']} {rec['ckey']} -> {lem} shown #{shown}, actual #{matched_pos[0]}")
                    if len(samples) < 8:
                        samples.append({"qid": rec["qid"], "ckey": rec["ckey"], "dep": lem, "shown": shown, "actual_pos": matched_pos[0]})

    return {
        "cards_with_prereq_for": cards_with_prereq,
        "total_labels": total_labels,
        "matches_queue_pos": matches_queue_pos,
        "wrong_labels": wrong_labels,
        "matches_raw_freq_rank": matches_freq_rank,
        "off_by_ge_200": off_ge_200,
        "max_delta": max_delta,
        "samples": samples,
    }


# ---------------------------------------------------------------------------
# C12: Empty Story <-> Empty StorySource Consistency (REQ-CARD-14)
# ---------------------------------------------------------------------------

def check_c12_story_source_consistency(apkg: dict[str, Any]) -> dict[str, Any]:
    empty_story_nonempty_src: list[dict[str, str]] = []
    nonempty_story_empty_src: list[dict[str, str]] = []
    for rec in apkg["notes"]:
        st = rec["f"]["Story"].strip()
        src = rec["f"]["StorySource"].strip()
        if not st and src:
            empty_story_nonempty_src.append({"qid": rec["qid"], "ckey": rec["ckey"], "story_source": src})
        elif st and not src:
            nonempty_story_empty_src.append({"qid": rec["qid"], "ckey": rec["ckey"], "story": st})
    return {
        "empty_story_nonempty_src_count": len(empty_story_nonempty_src),
        "empty_story_nonempty_src_samples": empty_story_nonempty_src[:10],
        "nonempty_story_empty_src_count": len(nonempty_story_empty_src),
    }


# ---------------------------------------------------------------------------
# C13: Card Templates, CSS, Deck Metadata & Tags (REQ-CARD-15, REQ-LIC-06)
# ---------------------------------------------------------------------------

def check_c13_templates_css_metadata(apkg: dict[str, Any]) -> dict[str, Any]:
    model = next(iter(apkg["models"].values()))
    css = model["css"]
    tmpls = {t["name"]: t for t in model["tmpls"]}
    recog = tmpls["Recognition (DE -> EN)"]
    prod = tmpls["Production (EN -> DE)"]

    prod_qfmt = prod["qfmt"]
    prod_afmt = prod["afmt"]
    prod_front_has_gender_class = "GenderClass" in prod_qfmt
    prod_front_has_prereq = "PrerequisiteFor" in prod_qfmt
    prod_front_has_pos_gender = "{{POS}}" in prod_qfmt

    prod_pos_leaks = [
        rec["ckey"]
        for rec in apkg["notes"]
        if any(tok in rec["f"]["ProdPOS"] for tok in ("MASC", "FEM", "NEUT", "PLURAL", "SEP"))
    ]

    has_sec_last_of_type = ".sec:last-of-type" in css
    source_line_follows_sec = '<div class="source-line mono">' in recog["afmt"] and recog["afmt"].endswith("</div>")

    idx_prereq = css.find(".is-prereq")
    idx_gender_der = css.find(".gender-der")
    prereq_overridden_by_gender = (idx_prereq != -1 and idx_gender_der != -1 and idx_prereq < idx_gender_der)
    prereq_noun_count = sum(
        1 for rec in apkg["notes"]
        if rec["f"]["PrerequisiteFor"].strip() and rec["f"]["GenderClass"].strip()
    )
    prod_back_has_is_prereq = "is-prereq" in prod_afmt
    prod_back_duplicates_ex_en = ("{{FrontSide}}" in prod_afmt and "{{ExampleEN}}" in prod_qfmt and "{{ExampleEN}}" in prod_afmt)

    stale_url_decks: list[str] = []
    for d in apkg["decks"].values():
        desc = d.get("desc", "")
        if re.search(r"wblakecaldwell/anki-german(?!/|-roots-first)|wblakecaldwell/anki-german/", desc):
            stale_url_decks.append(d["name"])

    footer_has_gemma = "gemma" in recog["afmt"].lower()
    added_missing_no_cefr = sum(
        1 for rec in apkg["notes"]
        if "origin-added_missing" in rec["tags"] and not any(t.startswith("cefr-") for t in rec["tags"])
    )
    no_prod_notes = [f"#{rec['qid']} {rec['ckey']}" for rec in apkg["notes"] if not rec["f"]["MakeProd"].strip()]

    return {
        "prod_front_has_gender_class": prod_front_has_gender_class,
        "prod_front_has_prereq": prod_front_has_prereq,
        "prod_front_has_full_pos": prod_front_has_pos_gender,
        "prod_pos_field_leaks": len(prod_pos_leaks),
        "dead_sec_last_of_type_css": has_sec_last_of_type and source_line_follows_sec,
        "prereq_css_overridden_by_gender": prereq_overridden_by_gender,
        "prereq_nouns_affected_by_css_override": prereq_noun_count,
        "prod_back_omits_is_prereq_class": not prod_back_has_is_prereq,
        "prod_back_duplicates_example_en": prod_back_duplicates_ex_en,
        "stale_repo_url_decks": stale_url_decks,
        "card_footer_mentions_gemma4": footer_has_gemma,
        "added_missing_missing_cefr_tag": added_missing_no_cefr,
        "make_prod_disabled_notes": no_prod_notes,
    }


# ---------------------------------------------------------------------------
# C14: DisambigHint Leaks, Redundant POS & Production Front ExampleEN Leaks
# (REQ-CARD-15)
# ---------------------------------------------------------------------------

_PURE_POS_HINTS = frozenset({
    "noun", "verb", "adj", "adj.", "adjective", "adv", "adv.", "adverb",
    "prep", "prep.", "preposition", "conj", "conj.", "conjunction",
    "pron", "pron.", "pronoun", "det", "determiner", "article", "num",
    "numeral", "particle", "interjection", "intj",
})

_POS_WORD_BY_PRODPOS: dict[str, re.Pattern[str]] = {
    "NOUN": re.compile(r"\bnoun\b", re.I),
    "VERB": re.compile(r"\bverb\b", re.I),
    "ADJ": re.compile(r"\b(?:adj\.?|adjective)\b", re.I),
    "ADV": re.compile(r"\b(?:adv\.?|adverb)\b", re.I),
    "PREP": re.compile(r"\b(?:prep\.?|preposition)\b", re.I),
    "CONJ": re.compile(r"\b(?:conj\.?|conjunction)\b", re.I),
    "PRON": re.compile(r"\b(?:pron\.?|pronoun)\b", re.I),
    "DET": re.compile(r"\b(?:det\.?|determiner)\b", re.I),
    "NUM": re.compile(r"\b(?:num\.?|numeral)\b", re.I),
    "ARTICLE": re.compile(r"\barticle\b", re.I),
}

_INFORMATIVE_SUBTYPE_RE = re.compile(
    r"\b(?:separable verb|inseparable verb|reflexive verb|subordinating conjunction|correlative conjunction|coordinating conjunction|"
    r"proper noun|collective noun|demonstrative pronoun|reflexive pronoun|relative pronoun|modal verb)\b",
    re.IGNORECASE,
)

_GRAM_GENDER_RE = re.compile(
    r"\b(?:masc\.?|fem\.?|neut\.?|masculine|feminine|neuter|der|die|das|den|dem|des)\b",
    re.IGNORECASE,
)

_ENGLISH_EXACT_COGNATES = frozenset({
    "fair", "global", "ideal", "optimal", "blind", "neutral", "transparent",
    "berliner", "pole", "londoner",
})


def check_c14_disambig_and_prod_leaks(
    apkg: dict[str, Any],
    plan_by_ckey: dict[str, Any],
) -> dict[str, Any]:
    total_hints = 0
    exact_target_leaks: list[dict[str, Any]] = []
    compound_target_leaks_in_not: list[dict[str, Any]] = []
    german_compound_leaks_outside_not: list[dict[str, Any]] = []
    english_cognate_clues_outside_not: list[dict[str, Any]] = []
    reverse_root_leaks: list[dict[str, Any]] = []
    gram_gender_leaks: list[dict[str, Any]] = []
    semantic_gender_notes: list[dict[str, Any]] = []
    pure_pos_hints: list[dict[str, Any]] = []
    redundant_embedded_pos_hints: list[dict[str, Any]] = []
    informative_subtype_pos_hints: list[dict[str, Any]] = []
    over_48_chars: list[dict[str, Any]] = []
    example_en_german_leaks: list[dict[str, Any]] = []

    for rec in apkg["notes"]:
        ckey = rec["ckey"]
        item = plan_by_ckey.get(ckey)
        if item is None:
            continue
        f = rec["f"]
        lemma = item.lemma
        lemma_l = lemma.lower()
        hint = f["DisambigHint"].strip()
        prod_pos = f["ProdPOS"].strip()

        if hint:
            total_hints += 1
            if len(hint) > 48:
                over_48_chars.append({"qid": rec["qid"], "ckey": ckey, "len": len(hint), "hint": hint})

            if re.search(rf"\b{re.escape(lemma)}\b", hint, re.IGNORECASE):
                exact_target_leaks.append({"qid": rec["qid"], "ckey": ckey, "hint": hint})

            not_m = re.search(r"\bnot:\s*(.*)$", hint, re.IGNORECASE)
            before_not = hint[: not_m.start()].strip() if not_m else hint
            after_not = not_m.group(1).strip() if not_m else ""

            if after_not:
                peers = [p.strip(" ,;.'\"()") for p in re.split(r"[,;/]", after_not) if p.strip()]
                for peer in peers:
                    pl = peer.lower()
                    if not pl or pl == lemma_l:
                        continue
                    if len(lemma_l) >= 3 and lemma_l in pl:
                        compound_target_leaks_in_not.append({
                            "qid": rec["qid"], "ckey": ckey, "lemma": lemma, "peer": peer, "hint": hint
                        })
                    elif len(pl) >= 3 and pl in lemma_l:
                        reverse_root_leaks.append({
                            "qid": rec["qid"], "ckey": ckey, "lemma": lemma, "peer": peer, "hint": hint
                        })

            if before_not and len(lemma_l) >= 3:
                for tok in re.findall(r"[A-Za-zÄÖÜäöüß]+", before_not):
                    tl = tok.lower()
                    if tl != lemma_l and lemma_l in tl:
                        if tl in {"automobile", "festival", "realistic"}:
                            english_cognate_clues_outside_not.append({
                                "qid": rec["qid"], "ckey": ckey, "lemma": lemma, "token": tok, "hint": hint
                            })
                        else:
                            german_compound_leaks_outside_not.append({
                                "qid": rec["qid"], "ckey": ckey, "lemma": lemma, "token": tok, "hint": hint
                            })

            if item.pos == "noun":
                if _GRAM_GENDER_RE.search(hint):
                    gram_gender_leaks.append({"qid": rec["qid"], "ckey": ckey, "hint": hint})
                elif re.search(r"\b(?:male|female)\b", hint, re.I):
                    semantic_gender_notes.append({"qid": rec["qid"], "ckey": ckey, "hint": hint})

            h_clean = hint.strip().lower().rstrip(".")
            if h_clean in _PURE_POS_HINTS or hint.strip().lower() in _PURE_POS_HINTS:
                pure_pos_hints.append({"qid": rec["qid"], "ckey": ckey, "prod_pos": prod_pos, "hint": hint})
            else:
                pos_re = _POS_WORD_BY_PRODPOS.get(prod_pos)
                if pos_re and pos_re.search(hint):
                    if _INFORMATIVE_SUBTYPE_RE.search(hint):
                        informative_subtype_pos_hints.append({"qid": rec["qid"], "ckey": ckey, "prod_pos": prod_pos, "hint": hint})
                    else:
                        redundant_embedded_pos_hints.append({"qid": rec["qid"], "ckey": ckey, "prod_pos": prod_pos, "hint": hint})

        # Production Front ExampleEN untranslated German / proper-name target leaks
        if f["MakeProd"].strip() and len(lemma) >= 3 and lemma_l not in _ENGLISH_EXACT_COGNATES:
            ex_en = f["ExampleEN"]
            if re.search(rf"\b{re.escape(lemma)}\b", ex_en):
                if re.search(r"[äöüÄÖÜß]", lemma) or (lemma[0].isupper() and lemma_l not in f["Definition"].lower()):
                    example_en_german_leaks.append({
                        "qid": rec["qid"], "ckey": ckey, "word": f["Word"], "def": f["Definition"], "ex_en": ex_en
                    })

    cache = ContentCache(CACHE_PATH)
    try:
        contents = cache.get_all_for_ver("gemma-4-31b-it:v5-clean")
    finally:
        cache.close()
    items_list = list(plan_by_ckey.values())
    clusters = find_synonym_clusters(items_list, contents)
    mixed_pos_clusters = 0
    purely_cross_pos_clusters = 0
    unnecessary_hint_items = 0
    over_8_clusters = []
    for gloss, grp in clusters.items():
        pos_counts = Counter(it.pos for it in grp)
        if len(pos_counts) > 1:
            mixed_pos_clusters += 1
            if all(c == 1 for c in pos_counts.values()):
                purely_cross_pos_clusters += 1
            unnecessary_hint_items += sum(1 for it in grp if pos_counts[it.pos] == 1)
        if len(grp) > 8:
            over_8_clusters.append((gloss, len(grp)))

    return {
        "total_disambig_hints": total_hints,
        "exact_target_leaks": exact_target_leaks,
        "compound_target_leaks_in_not_occurrences": len(compound_target_leaks_in_not),
        "compound_target_leaks_in_not_unique_cards": len({x["ckey"] for x in compound_target_leaks_in_not}),
        "compound_target_leaks_in_not_list": compound_target_leaks_in_not,
        "german_compound_leaks_outside_not": german_compound_leaks_outside_not,
        "english_cognate_clues_outside_not": english_cognate_clues_outside_not,
        "reverse_root_leaks_unique_cards": len({x["ckey"] for x in reverse_root_leaks}),
        "reverse_root_leaks_list": reverse_root_leaks,
        "gram_gender_leaks": gram_gender_leaks,
        "semantic_gender_notes": semantic_gender_notes,
        "pure_pos_hints_count": len(pure_pos_hints),
        "pure_pos_hints_samples": pure_pos_hints[:12],
        "redundant_embedded_pos_hints_count": len(redundant_embedded_pos_hints),
        "informative_subtype_pos_hints_excluded": len(informative_subtype_pos_hints),
        "redundant_pos_hints_true_total": len(pure_pos_hints) + len(redundant_embedded_pos_hints),
        "over_48_chars": over_48_chars,
        "example_en_german_leaks": example_en_german_leaks,
        "clusters_total": len(clusters),
        "mixed_pos_clusters": mixed_pos_clusters,
        "purely_cross_pos_clusters": purely_cross_pos_clusters,
        "unique_pos_items_given_unneeded_hints": unnecessary_hint_items,
        "clusters_gt_8_bypassing_llm": over_8_clusters,
    }


# ---------------------------------------------------------------------------
# C15: verify.py Live Run & Static Audit (REQ-AUD-07, REQ-CODE-01)
# ---------------------------------------------------------------------------

def check_c15_verify_py(apkg: dict[str, Any], plan_bundle: PlanBundle) -> dict[str, Any]:
    rep = verify_release(
        APKG_PATH,
        plan_path=PLAN_PATH,
        wiktionary_db=WIKI_PATH,
        require_audio=True,
    )

    prod_due_by_ckey: dict[str, int] = {}
    for _cid, nid, _did, ord_, _ctype, _queue, due, _reps, _lapses in apkg["cards"]:
        if ord_ == 1:
            ckey = apkg["notes_by_nid"][nid]["ckey"]
            prod_due_by_ckey[ckey] = due

    prod_topo_viols = 0
    for item in plan_bundle.items:
        d_self = prod_due_by_ckey.get(item.canonical_key)
        if d_self is None:
            continue
        for pk in item.prereq_keys:
            d_pre = prod_due_by_ckey.get(pk)
            if d_pre is not None and d_pre >= d_self:
                prod_topo_viols += 1

    # Verify full Production cards.due monotonicity against Deck Order
    expected_prod_keys = [it.canonical_key for it in plan_bundle.items if it.make_prod]
    actual_prod_keys = [k for k, _ in sorted(prod_due_by_ckey.items(), key=lambda kv: kv[1])]
    prod_exact_order_match = (expected_prod_keys == actual_prod_keys)

    escaped_entities_in_ex_de = [
        {"qid": rec["qid"], "ckey": rec["ckey"], "raw": rec["raw"]["ExampleDE"]}
        for rec in apkg["notes"]
        if any(ent in rec["raw"]["ExampleDE"] for ent in ("&quot;", "&#x27;", "&amp;"))
    ]

    verify_src = (REPO / "src" / "anki_german" / "verify.py").read_text(encoding="utf-8")
    static_checks = {
        "has_98_pct_example_slack": "min_example_rate: float = 0.98" in verify_src,
        "has_98_pct_quote_slack": "min_quote_rate: float = 0.98" in verify_src,
        "checks_prod_due_topo": "ord_ == 1" in verify_src,
        "unescapes_example_de": 'html.unescape(fmap.get("ExampleDE"' in verify_src,
        "checks_unindexed_zip_entries": "namelist" in verify_src,
        "checks_story_source_on_empty_story": ("StorySource" in verify_src and "if not story" in verify_src),
        "checks_parts_html": "PartsHTML" in verify_src,
        "checks_prereq_for": "PrerequisiteFor" in verify_src,
        "checks_disambig_hint": "DisambigHint" in verify_src,
        "checks_conjugation_html": "Conjugation" in verify_src,
        "checks_deck_desc_urls": "anki-german" in verify_src,
        "tests_dir_exists": (REPO / "tests").exists(),
    }

    return {
        "verify_release_passed_on_broken_apkg": rep.passed,
        "verify_release_failures": rep.failures,
        "verify_release_stats": rep.stats,
        "unindexed_zip_entries_in_apkg": apkg["unindexed_zip"],
        "prod_cards_due_topo_violations_actual": prod_topo_viols,
        "prod_cards_due_exact_deck_order_match": prod_exact_order_match,
        "raw_example_de_with_html_entities_count": len(escaped_entities_in_ex_de),
        "static_verify_py_checks": static_checks,
    }


# ---------------------------------------------------------------------------
# C16: enrich.py, export_apkg.py & clean_content_cache.db Static Audit
# ---------------------------------------------------------------------------

def check_c16_code_and_cache(apkg: dict[str, Any], plan_by_ckey: dict[str, Any]) -> dict[str, Any]:
    enrich_src = (REPO / "src" / "anki_german" / "enrich.py").read_text(encoding="utf-8")
    export_src = (REPO / "src" / "anki_german" / "export_apkg.py").read_text(encoding="utf-8")

    con = sqlite3.connect(CACHE_PATH)
    cache_rows = con.execute("SELECT canonical_key, model_prompt_ver, status FROM content").fetchall()
    disambig_rows = con.execute("SELECT canonical_key, model_prompt_ver FROM disambig_hints").fetchall()
    con.close()

    plan_keys = set(plan_by_ckey.keys())
    orphan_content = [(ck, v, st) for ck, v, st in cache_rows if ck not in plan_keys]
    status_counts = Counter(st for ck, _, st in cache_rows if ck in plan_keys)
    orphan_disambig = [ck for ck, _ in disambig_rows if ck not in plan_keys]

    word_audio_to_cards: dict[str, list[dict[str, str]]] = defaultdict(list)
    for rec in apkg["notes"]:
        wa = rec["f"]["WordAudio"].strip()
        if wa:
            word_audio_to_cards[wa].append({"qid": rec["qid"], "ckey": rec["ckey"], "word": rec["f"]["Word"]})
    shared_word_audio = {k: v for k, v in word_audio_to_cards.items() if len(v) > 1}
    dual_sep_audio_collisions = {
        k: v for k, v in shared_word_audio.items()
        if any("|verb|sep" in x["ckey"] for x in v) and any("|verb|insep" in x["ckey"] for x in v)
    }
    benign_homophone_audio = {k: v for k, v in shared_word_audio.items() if k not in dual_sep_audio_collisions}

    star_rec = apkg["notes_by_ckey"].get("Star|noun|m")
    star_mnemonic = star_rec["f"]["Mnemonic"] if star_rec else ""

    return {
        "cache_total_rows": len(cache_rows),
        "cache_orphan_rows": len(orphan_content),
        "cache_in_plan_status_counts": dict(status_counts),
        "cache_orphan_disambig_rows": len(orphan_disambig),
        "dual_separability_audio_collisions": dual_sep_audio_collisions,
        "benign_homophone_audio_shares": benign_homophone_audio,
        "star_false_mnemonic": star_mnemonic,
        "enrich_static": {
            "prompt_mentions_us_english": bool(re.search(r"\b(?:US English|American English)\b", SYSTEM_PROMPT)),
            "prompt_mentions_pg_classroom_safe": bool(
                re.search(r"\b(?:Classroom-Safe|profanity|vulgar)\b", SYSTEM_PROMPT, re.I)
                or re.search(r"\bPG\b", SYSTEM_PROMPT)
            ),
            "prompt_says_1_to_3_sentences": "1-to-3 sentence" in SYSTEM_PROMPT,
            "prompt_mentions_40_word_cap": "40 words" in SYSTEM_PROMPT,
            "prompt_bans_markdown": bool(re.search(r"\bmarkdown\b", SYSTEM_PROMPT, re.I)),
            "verify_example_de_strips_bold_before_match": 'plain = _HTML_TAG_RE.sub("", example_de' in enrich_src,
            "verify_example_de_allows_partial_adv_bold": "adverb_prefix_compound_match" in enrich_src,
            "verify_quote_allows_6_chars_vs_8_prompt": "len(src) < 6" in enrich_src,
            "verify_quote_empty_story_ignores_src": 'if not story.strip():\n        return True, "empty_story"' in enrich_src,
            "disambig_cluster_includes_pos": "by_gloss.setdefault((it.pos" in enrich_src or "by_gloss.setdefault((key, it.pos)" in enrich_src,
            "disambig_max_len_60_vs_48_prompt": "len(h) <= 60" in enrich_src,
            "disambig_skips_llm_gt_8": "len(group) <= 8" in enrich_src,
        },
        "export_static": {
            "parts_html_affixes_after_lexical_parts": "for p in item.lexical_parts:" in export_src and "for aff in item.bound_affixes:" in export_src,
            "story_source_ungated_on_story_text": "story_source = content.story_source if content.quote_verified else" in export_src,
            "stale_repo_url_in_export": "wblakecaldwell/anki-german/blob/main/" in export_src,
            "ships_quote_fail_silently": 'if content.status == "invalid" or not content.example_ok:' in export_src,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Deterministic Ticket #6 card content & verify audit")
    parser.add_argument("--json", action="store_true", help="Output full structured JSON")
    args = parser.parse_args()

    apkg = load_apkg()
    plan_bundle = PlanBundle.load(PLAN_PATH)
    plan_by_ckey = {it.canonical_key: it for it in plan_bundle.items}
    wiki = WiktionaryIndex(WIKI_PATH)
    try:
        results = {
            "meta": {
                "apkg_notes": len(apkg["notes"]),
                "apkg_cards": len(apkg["cards"]),
                "apkg_media": len(apkg["media_map"]),
                "plan_items": len(plan_bundle.items),
            },
            "C01_us_spellings": check_c01_us_spellings(apkg),
            "C02_uk_idioms": check_c02_uk_idioms(apkg),
            "C03_pg_taste": check_c03_pg_taste(apkg),
            "C04_C05_example_de": check_c04_c05_example_de(apkg, plan_by_ckey, wiki),
            "C06_cefr_and_html": check_c06_cefr_and_html(apkg, plan_by_ckey),
            "C07_C08_C09_etymology": check_c07_c08_c09_etymology(apkg, plan_by_ckey),
            "C10_parts_html": check_c10_parts_html(apkg, wiki),
            "C11_prerequisite_for": check_c11_prerequisite_for(apkg, plan_by_ckey),
            "C12_story_source_consistency": check_c12_story_source_consistency(apkg),
            "C13_templates_css_metadata": check_c13_templates_css_metadata(apkg),
            "C14_disambig_and_prod_leaks": check_c14_disambig_and_prod_leaks(apkg, plan_by_ckey),
            "C15_verify_py": check_c15_verify_py(apkg, plan_bundle),
            "C16_code_and_cache": check_c16_code_and_cache(apkg, plan_by_ckey),
        }
    finally:
        wiki.close()

    if args.json:
        print(json.dumps(results, indent=2, ensure_ascii=False))
        return

    print("=== Ticket #6 Deterministic Audit Summary (v4 — 3-Agent Verified per REQ-AUD-05) ===")
    print(f"Notes: {results['meta']['apkg_notes']} | Cards: {results['meta']['apkg_cards']} | Media: {results['meta']['apkg_media']}")
    print()

    c1 = results["C01_us_spellings"]
    print(f"[C01 US Spellings] strict primary: {c1['strict_primary_cards']} cards ({c1['strict_primary_occurrences']} occ) | borderline primary: {c1['borderline_primary_occurrences']} occ | secondary fields: {c1['secondary_cards']} cards ({c1['secondary_occurrences']} occ)")
    c2 = results["C02_uk_idioms"]
    print(f"[C02 UK Idioms] clear: {c2['clear_cards']} cards ({c2['clear_occurrences']} occ) | disambig UK: {len(c2['disambig_uk_idioms'])} | borderline: {c2['borderline_occurrences']} occ {c2['borderline_counts']}")
    c3 = results["C03_pg_taste"]
    print(f"[C03 PG Taste] clear PG hits: {c3['clear_pg_count']} | sensitive triage candidates: {c3['sensitive_triage_count']} | politician/party hits: {len(c3['politician_party_hits'])}")
    c45 = results["C04_C05_example_de"]
    print(f"[C04/C05 ExampleDE] no_bold={c45['no_bold_count']} empty_bold={c45['empty_bold_count']} partial_bold={c45['partial_bold_unique_cards']} cards ({c45['partial_bold_spans']} spans) nonsep_multi_bold={c45['nonsep_multi_bold_defective']}/{c45['nonsep_multi_bold_total']} sep_anomalies={c45['sep_bold_anomalies_count']} multiword_noun_bold={c45['multiword_bold_extraneous_noun_count']}/{c45['multiword_bold_total']}")
    print(f"   detached_insep_verbs={c45['detached_insep_verbs_count']} lowercase_lang_adjs={c45['lowercase_lang_adjs_count']} swiss_ss={c45['swiss_ss_count']} pre_1996={c45['pre_1996_count']} broken_dup_toks={len(c45['broken_dup_token_hits'])} noun_gender_mismatches={c45['noun_gender_mismatches_count']} punct_cap={len(c45['punct_or_cap_issues'])}")
    c6 = results["C06_cefr_and_html"]
    print(f"[C06 CEFR & HTML] cefr_by_rank_viols={c6['cefr_by_rank_violations']} cefr_by_pos_viols={c6['cefr_by_pos_violations']} html_balance_errs={c6['html_balance_errors']} plain_angle_leaks={c6['plain_field_angle_bracket_leaks']}")
    c789 = results["C07_C08_C09_etymology"]
    print(f"[C07-C09 Etymology] excl_total={c789['excluded_root_cards_total']} excl_blank_gloss={c789['excluded_blank_gloss_cards']} active_blank_gloss={c789['active_parts_blank_gloss']} excl_empty_story={c789['excluded_empty_story_count']}")
    print(f"   excl_missing_root_name={c789['excluded_missing_root_name_count']} excl_missing_literal_meaning={c789['excluded_missing_literal_meaning_count']} excl_lt12w={c789['excluded_short_stories_lt12_count']} quote_blanked={len(c789['quote_blanked_cards'])}")
    print(f"   stories={c789['all_stories_shipped']} max_words={c789['max_story_words']} >40w={c789['over_40_words_count']} >2sent={c789['over_2_sentences_count']} (excl={c789['over_2_sentences_excl_count']}) md={c789['markdown_stories_count']} pie={c789['pie_pgmc_stories_count']} textbook_jargon={len(c789['textbook_jargon_stories'])} dutch_cognates={len(c789['dutch_cognate_stories'])} (loanwords={c789['dutch_loanword_stories_count']}) src<8={len(c789['short_story_sources_lt8'])}")
    c10 = results["C10_parts_html"]
    print(f"[C10 PartsHTML] total={c10['total_cards_with_parts']} prefix_right={c10['prefix_right_count']} lang_code={len(c10['lang_code_leaks'])} structural={len(c10['structural_syntax_leaks'])} foreign_macrons={len(c10['foreign_macron_parts'])} other_foreign={len(c10['other_non_german_foreign_parts'])}")
    c11 = results["C11_prerequisite_for"]
    print(f"[C11 PrerequisiteFor] cards={c11['cards_with_prereq_for']} labels={c11['total_labels']} wrong={c11['wrong_labels']} raw_rank_matches={c11['matches_raw_freq_rank']} off>=200={c11['off_by_ge_200']} max_delta={c11['max_delta']}")
    c12 = results["C12_story_source_consistency"]
    print(f"[C12 StorySource] empty_story_nonempty_src={c12['empty_story_nonempty_src_count']} nonempty_story_empty_src={c12['nonempty_story_empty_src_count']}")
    c13 = results["C13_templates_css_metadata"]
    print(f"[C13 Templates/CSS] prod_front_spoilers=({c13['prod_front_has_gender_class']},{c13['prod_front_has_prereq']},{c13['prod_front_has_full_pos']},{c13['prod_pos_field_leaks']}) dead_sec_last={c13['dead_sec_last_of_type_css']} prereq_css_override={c13['prereq_css_overridden_by_gender']}({c13['prereq_nouns_affected_by_css_override']} nouns) prod_dup_en={c13['prod_back_duplicates_example_en']} stale_url_decks={len(c13['stale_repo_url_decks'])} footer_gemma={c13['card_footer_mentions_gemma4']} added_no_cefr={c13['added_missing_missing_cefr_tag']}")
    c14 = results["C14_disambig_and_prod_leaks"]
    print(f"[C14 DisambigHint] total={c14['total_disambig_hints']} exact_leaks={len(c14['exact_target_leaks'])} comp_in_not={c14['compound_target_leaks_in_not_unique_cards']} cards ({c14['compound_target_leaks_in_not_occurrences']} occ) german_out_not={len(c14['german_compound_leaks_outside_not'])} en_cognate_out_not={len(c14['english_cognate_clues_outside_not'])} rev_root={c14['reverse_root_leaks_unique_cards']} gram_gender={len(c14['gram_gender_leaks'])} sem_gender={len(c14['semantic_gender_notes'])} pure_pos={c14['pure_pos_hints_count']} red_emb_pos={c14['redundant_embedded_pos_hints_count']} (excl_subtypes={c14['informative_subtype_pos_hints_excluded']}) >48c={len(c14['over_48_chars'])} ex_en_leaks={len(c14['example_en_german_leaks'])}")
    print(f"   clusters={c14['clusters_total']} mixed_pos={c14['mixed_pos_clusters']} purely_cross_pos={c14['purely_cross_pos_clusters']} unneeded_items={c14['unique_pos_items_given_unneeded_hints']} >8_bypass={c14['clusters_gt_8_bypassing_llm']}")
    c15 = results["C15_verify_py"]
    print(f"[C15 verify.py] verify_release_passed={c15['verify_release_passed_on_broken_apkg']} unindexed_zip={len(c15['unindexed_zip_entries_in_apkg'])} prod_topo_viols={c15['prod_cards_due_topo_violations_actual']} prod_exact_order={c15['prod_cards_due_exact_deck_order_match']} raw_ex_de_html_entities={c15['raw_example_de_with_html_entities_count']}")
    c16 = results["C16_code_and_cache"]
    print(f"[C16 Code/Cache] cache_rows={c16['cache_total_rows']} orphans={c16['cache_orphan_rows']} statuses={c16['cache_in_plan_status_counts']} dual_sep_audio_collisions={len(c16['dual_separability_audio_collisions'])} benign_homophones={len(c16['benign_homophone_audio_shares'])} prompt_pg={c16['enrich_static']['prompt_mentions_pg_classroom_safe']} cluster_pos={c16['enrich_static']['disambig_cluster_includes_pos']}")


if __name__ == "__main__":
    main()
