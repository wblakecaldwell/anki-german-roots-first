#!/usr/bin/env python3
"""Deterministic read-only vocabulary selection & lexicon audit script for Wayfinder Ticket #8.

Verifies REQ-VOC-01..REQ-VOC-09 and REQ-CODE-01 across:
  - src/anki_german/vocab.py
  - data/lexicon_5000.json
  - data/plan_5000.json
  - data/german-5000-roots-first.apkg
  - data/wiktionary_v2.db
  - data/leipzig/{deu_mixed-typical_2011_1M,deu_news_2024_1M}
  - Official Goethe-Institut A1 & A2 Wortliste PDFs (downloaded on demand into
    gitignored data/eval/goethe/ with pinned SHA-256 verification).

Strictly read-only on all tracked repository files and core data artifacts.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import sqlite3
import subprocess
import sys
import tempfile
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from wordfreq import zipf_frequency

REPO = Path(__file__).resolve().parents[3]
DATA_DIR = REPO / "data"
if not (DATA_DIR / "lexicon_5000.json").exists():
    ALT_DATA = REPO.parent / "repo" / "data"
    if (ALT_DATA / "lexicon_5000.json").exists():
        DATA_DIR = ALT_DATA

SRC_DIR = REPO / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from anki_german import vocab as vocab_mod  # noqa: E402
from anki_german.wiktionary import WiktionaryIndex  # noqa: E402

PDFTOTEXT_BIN = Path("/opt/homebrew/bin/pdftotext")
if not PDFTOTEXT_BIN.exists():
    PDFTOTEXT_BIN = Path("pdftotext")

GOETHE_PDFS: dict[str, dict[str, str]] = {
    "A1": {
        "filename": "A1_SD1_Wortliste_02.pdf",
        "url": "https://www.goethe.de/pro/relaunch/prf/de/A1_SD1_Wortliste_02.pdf",
        "sha256": "45fb648bc0ac02338f7898cae065953e320ab72ed0c14e13e0deffe6f1c5d64e",
    },
    "A2": {
        "filename": "Goethe-Zertifikat_A2_Wortliste.pdf",
        "url": "https://www.goethe.de/pro/relaunch/prf/de/Goethe-Zertifikat_A2_Wortliste.pdf",
        "sha256": "c9ca0c96c4adb252f253e1cc648b95ea031e417911565db07f7102bccdbdb19e",
    },
}

# Ticket #3 exact 15 stem-hyphenated determiners/pronouns/adjectives in Goethe A1+A2
GOETHE_STEM_MAP: dict[str, set[str]] = {
    "all-": {"all", "alle"},
    "ander-": {"ander", "andere", "anderer"},
    "best-": {"gut", "beste", "bester"},
    "dein-": {"dein"},
    "dies-": {"dieser", "diese", "dieses", "dies"},
    "ein-": {"ein", "eine", "einer"},
    "einig-": {"einige", "einig"},
    "einzel-": {"einzeln", "einzelne"},
    "jed-": {"jeder", "jede", "jedes"},
    "letzt-": {"letzte", "letzt", "letzter"},
    "lieb-": {"lieb"},
    "meist-": {"meist", "meiste", "viel"},
    "nächst-": {"nächste", "nächster", "nah"},
    "unser-": {"unser"},
    "welch-": {"welcher", "welche", "welches", "welch"},
}

# Transparent non-lemma exclusions per Ticket #3 & REQ-VOC-02
GOETHE_PROPER_COUNTRIES_PLACES = frozenset(
    {
        "Deutschland",
        "Österreich",
        "Schweiz",
        "Luxemburg",
        "Liechtenstein",
        "Europa",
        "Türkei",
        "Finnland",
        "Mexiko",
        "Frankreich",
        "Italien",
        "Spanien",
        "Polen",
        "Russland",
        "Griechenland",
        "Großbritannien",
        "England",
        "Schottland",
        "Irland",
        "Belgien",
        "Niederlande",
        "Dänemark",
        "Schweden",
        "Norwegen",
        "Portugal",
        "Ungarn",
        "Tschechien",
        "Slowakei",
        "Slowenien",
        "Kroatien",
        "Bulgarien",
        "Rumänien",
        "USA",
        "Amerika",
        "Afrika",
        "Asien",
        "Australien",
        "Berlin",
        "Wien",
        "München",
        "Hamburg",
        "Zürich",
        "Bern",
        "Köln",
        "Frankfurt",
        "Bonn",
        "Stuttgart",
        "Leipzig",
        "Dresden",
        "Hannover",
        "Bremen",
        "Düsseldorf",
        "Nürnberg",
        "Augsburg",
        "Mainz",
        "Dortmund",
        "Kiel",
        "Salzburg",
        "Innsbruck",
        "Graz",
        "Basel",
        "Genf",
        "Paris",
        "London",
        "Rom",
        "Moskau",
        "Peking",
        "Tokio",
        "Brasilien",
        "China",
        "Japan",
        "Indien",
        "Ägypten",
        "Kanada",
        "Argentinien",
        "Marokko",
        "Syrien",
        "Iran",
        "Irak",
        "Israel",
        "Ukraine",
        "Kairo",
        "New",
        "York",
        "EU",
        "BRD",
        "DDR",
    }
)

GOETHE_COMPOSITIONAL_NUMBERS = frozenset(
    {
        "einundzwanzig",
        "zweiundzwanzig",
        "dreiundzwanzig",
        "vierundzwanzig",
        "fünfundzwanzig",
        "sechsundzwanzig",
        "siebenundzwanzig",
        "achtundzwanzig",
        "neunundzwanzig",
        "einunddreißig",
        "fünfundfünfzig",
        "einhundert",
        "einhunderteins",
        "hunderteins",
        "zweihundert",
        "dreihundert",
        "vierhundert",
        "fünfhundert",
        "sechshundert",
        "siebenhundert",
        "achthundert",
        "neunhundert",
        "eintausend",
        "zweitausend",
        "zweitausendeins",
        "zehntausend",
        "hunderttausend",
    }
)

# Non-lemma inflections/comparatives/participles/suffix fragments appearing in Goethe PDFs
GOETHE_NON_LEMMA_EXCLUSIONS = frozenset(
    {
        "nen",         # wrapped plural suffix "-nen" (e.g. Ärztin, -nen / Luxemburgerin, -nen)
        "die",         # folded into der
        "das",         # folded into der
        "dir",         # inflected dative of du
        "dich",        # inflected accusative of du
        "besser",      # comparative of gut
        "lieber",      # comparative of gern
        "gehängt",     # wrapped principal part of hängen
        "gestorben",   # wrapped principal part of sterben
        "gewesen",     # wrapped principal part of sein
        "zwanzigste",  # inflected ordinal
        "Latein",      # classical language proper name (pos='name')
    }
)

GOETHE_WORTGRUPPEN_HEADINGS = frozenset(
    {
        "Inventare",
        "Wortgruppenliste",
        "WORTGRUPPEN",
        "WORTLISTE",
        "Zahlen",
        "Datum",
        "Uhrzeit",
        "Zeitmaße",
        "Wochentage",
        "Tageszeiten",
        "Monate",
        "Jahreszeiten",
        "Währungen",
        "Maße",
        "Gewichte",
        "Länder",
        "Nationalitäten",
        "Farben",
        "Himmelsrichtungen",
        "Abkürzungen",
        "Anweisungssprache",
        "Prüfung",
        "Berufe",
        "Familienmitglieder",
        "Familienstand",
        "Schule",
        "Schulfächer",
        "Zeitangaben",
        "Feiertage",
        "Kardinalzahlen",
        "Ordinalzahlen",
        "Bruchzahlen",
        "Jahreszahlen",
        "Grundzahlen",
        "Ordnungszahlen",
        "Beispiele",
        "Beispiel",
        "Hinweis",
        "Hinweise",
        "zur",
        "und",
        "im",
        "am",
        "um",
        "bis",
        "von",
        "der",
        "die",
        "das",
        "ein",
        "eine",
        "einen",
        "einem",
        "einer",
        "eines",
        "den",
        "dem",
        "des",
        "mit",
        "für",
        "auf",
        "aus",
        "bei",
        "nach",
        "vor",
        "über",
        "unter",
        "in",
        "an",
        "zu",
        "zum",
        "zur",
        "oder",
        "als",
        "wie",
        "man",
        "sich",
        "ist",
        "hat",
        "war",
        "wird",
        "sind",
        "haben",
        "sein",
        "werden",
        "Sg",
        "Pl",
        "sg",
        "pl",
        "bzw",
        "usw",
        "ca",
        "etc",
        "vgl",
        "z",
        "B",
        "d",
        "h",
        "u",
        "a",
        "o",
        "ä",
        "m",
        "cm",
        "km",
        "mm",
        "qm",
        "g",
        "kg",
        "l",
        "ml",
        "Std",
        "Min",
        "Sek",
        "Nr",
        "Tel",
        "Str",
        "Abs",
        "geb",
        "verh",
        "gesch",
        "led",
        "verw",
        "Mio",
        "Mrd",
        "Cent",
        "Rappen",
        "Franke",
        "Franken",
        "Euro",
        "Celsius",
        "Grad",
    }
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_goethe_pdfs() -> dict[str, Path]:
    eval_dir = DATA_DIR / "eval" / "goethe"
    eval_dir.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}
    for level, meta in GOETHE_PDFS.items():
        dest = eval_dir / meta["filename"]
        if not dest.exists():
            req = urllib.request.Request(meta["url"], headers={"User-Agent": "anki-german-audit/1.0"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                dest.write_bytes(resp.read())
        actual = sha256_file(dest)
        if actual != meta["sha256"]:
            raise RuntimeError(
                f"SHA-256 mismatch for {dest}: expected {meta['sha256']}, got {actual}"
            )
        paths[level] = dest
    return paths


def load_apkg_notes(apkg_path: Path) -> tuple[list[dict[str, Any]], int, dict[str, int]]:
    with zipfile.ZipFile(apkg_path, "r") as zf:
        db_bytes = zf.read("collection.anki2")
    with tempfile.NamedTemporaryFile(suffix=".sqlite", delete=True) as tmp:
        tmp.write(db_bytes)
        tmp.flush()
        con = sqlite3.connect(f"file:{tmp.name}?mode=ro", uri=True)
        try:
            col_row = con.execute("SELECT models, decks FROM col").fetchone()
            models = json.loads(col_row[0])
            decks = json.loads(col_row[1])
            deck_names = {int(k): v["name"] for k, v in decks.items()}
            model = next(iter(models.values()))
            flds = [f["name"] for f in model["flds"]]
            notes: list[dict[str, Any]] = []
            for nid, flds_str, tags in con.execute("SELECT id, flds, tags FROM notes"):
                vals = flds_str.split("\x1f")
                d = {flds[i]: vals[i] if i < len(vals) else "" for i in range(len(flds))}
                d["_nid"] = nid
                d["_tags"] = tags.strip()
                notes.append(d)
            card_counts: dict[str, int] = Counter()
            total_cards = 0
            for did, cnt in con.execute("SELECT did, COUNT(*) FROM cards GROUP BY did"):
                card_counts[deck_names.get(did, str(did))] = cnt
                total_cards += cnt
            return notes, total_cards, dict(card_counts)
        finally:
            con.close()


def load_leipzig_default() -> dict[str, float]:
    leip_dir = DATA_DIR / "leipzig"
    mixed = leip_dir / "deu_mixed-typical_2011_1M" / "deu_mixed-typical_2011_1M-words.txt"
    news = leip_dir / "deu_news_2024_1M" / "deu_news_2024_1M-words.txt"
    return vocab_mod.load_leipzig_frequencies([(mixed, 0.65), (news, 0.35)])


def strip_html(s: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


# ---------------------------------------------------------------------------
# Goethe A1 + A2 PDF Parser (following Ticket #3 exact geometry & rules)
# ---------------------------------------------------------------------------

_ARTICLE_PREFIX_RE = re.compile(
    r"^(?:(?:der|die|das)\s*/\s*(?:der|die|das)|der,\s*die,\s*das|der|die|das)\s+",
    re.IGNORECASE,
)
# Allow accented Latin loanwords present in Goethe A1/A2 (e.g. Café)
_GERMAN_TOKEN_RE = re.compile(r"^[A-Za-zÄÖÜäöüßéèêàáâîïôûç][A-Za-zÄÖÜäöüßéèêàáâîïôûç-]*$")


def _normalize_goethe_entry_text(raw: str, wiki_words: set[str], wiki_lower: dict[str, set[str]]) -> list[str]:
    """Normalize one Goethe headword entry line into canonical German lemma token(s)."""
    s = raw.strip()
    if not s:
        return []
    # Drop pure verb conjugation continuation lines (e.g. "hat gearbeitet", "ist gefahren", "war ...")
    if re.match(r"^(?:hat|ist|war|wurde|wird)\s+[a-zäöüß]", s):
        return []
    # Drop pure punctuation / single section letters / page numbers
    if len(s) == 1 or re.match(r"^[0-9\s.,:;=/()%+-]+$", s):
        return []

    # Map explicit "der, die, das" entry to canonical lemma "der" (die/das fold into der)
    if re.match(r"^der,\s*die,\s*das\b", s):
        return ["der"]

    # Remove parenthetical grammar/note qualifiers while extracting parenthetical synonyms like (Oma), (Opa)
    extras: list[str] = []
    # Optional letters/prefixes: gern(e), (ein)hundert, (ein)tausend, Kilo(gramm), Kunst(erziehung), (Kredit)-Karte
    s = re.sub(r"\bgern\(e\)", "gern", s)
    s = re.sub(r"\(ein\)hundert\b", "hundert", s)
    s = re.sub(r"\(ein\)tausend\b", "tausend", s)
    s = re.sub(r"\bKilo\(gramm\)", "Kilogramm", s)
    s = re.sub(r"\bKunst\(erziehung\)", "Kunst", s)
    s = re.sub(r"\(Kredit\)-?Karte", "Karte", s)
    s = re.sub(r"\b\(sich\)\s*", "", s)
    s = re.sub(r"\s*\(sich\)", "", s)
    s = re.sub(r"^sich\s+", "", s)
    s = re.sub(r"\s+sich\b", "", s)

    # Extract standalone parenthetical single-word German synonyms like "(Oma)", "(Opa)"
    for m in re.finditer(r"\(([A-ZÄÖÜa-zäöüß]{3,})\)", s):
        cand = m.group(1)
        if cand not in {"Sg", "Pl", "sg", "pl", "Celsius", "Euro", "Cent", "D", "A", "CH", "sich", "jdn", "jdm", "etw"}:
            if cand in wiki_words:
                extras.append(cand)
    s = re.sub(r"\([^)]*\)", "", s).strip()

    # Split slash-separated alternatives (e.g. "die Ehefrau, -en / der Ehemann", "Arzt, ¨-e / Ärztin, -nen")
    # Protect "der/die", "die/der", "der/das", "die/das" first
    s_prot = re.sub(r"\b(der|die|das)\s*/\s*(der|die|das)\b", r"\1_\2", s)
    parts = [p.strip() for p in s_prot.split("/") if p.strip()]
    out: list[str] = []
    for p in parts:
        p = re.sub(r"\b(der|die|das)_(der|die|das)\b", r"\1/\2", p)
        # Truncate plural / principal-part tail at first comma
        head = p.split(",")[0].strip()
        # Strip leading articles
        head = _ARTICLE_PREFIX_RE.sub("", head).strip()
        # Strip leading reflexive "sich " again after slash split
        head = re.sub(r"^sich\s+", "", head).strip()
        # Strip trailing punctuation/markers like *, !, ?, ., …, :
        head = head.strip(".,:;!?*…„“\"'–— ")
        if not head:
            continue

        # Handle Goethe 15 stem-hyphenated entries + additional stem notations
        if head in GOETHE_STEM_MAP:
            out.append(head)
            continue
        if head == "eigen-":
            out.append("eigen")
            continue
        if head == "manch-":
            out.append("manch")
            continue

        # Multi-word special predicates from Ticket #3
        if head in {"weh tun", "wehtun"}:
            out.append("wehtun")
            continue
        if head == "Rad fahren":
            out.extend(["Rad", "fahren"])
            continue
        if head == "wie viel":
            out.extend(["wie", "viel"])
            continue
        if head == "leid tun":
            out.append("leidtun")
            continue
        if head == "recht haben":
            out.extend(["recht", "haben"])
            continue
        if head == "spazieren gehen":
            out.extend(["spazieren", "gehen"])
            continue
        if head == "kennen lernen":
            out.append("kennenlernen")
            continue
        if head in {"an sein", "auf sein", "aus sein", "weg sein", "zu sein", "da sein", "fertig sein"}:
            continue
        if re.match(r"^(?:erkältet|fit|unterwegs|verabredet)\s+sein$", head):
            out.append(head.split()[0])
            continue
        if " " in head:
            # Skip multi-word expressions/phrases (single-word lemma baseline)
            continue

        # Skip pure abbreviations or tokens ending with "." (keep CD/DVD/PC/SMS/WLAN if listed)
        if head.endswith(".") or (head.isupper() and len(head) <= 4 and head not in {"CD", "DVD", "PC", "SMS", "WLAN"}):
            continue
        if not _GERMAN_TOKEN_RE.match(head):
            continue
        if head.startswith("-") or head.endswith("-"):
            continue
        out.append(head)

    out.extend(extras)
    return out


def _extract_pdf_lines(pdf_path: Path) -> list[list[tuple[float, float, float, str]]]:
    """Return per-page list of (yMin, xMin, xMax, text) word spans via pdftotext -bbox-layout."""
    xml_text = subprocess.check_output(
        [str(PDFTOTEXT_BIN), "-bbox-layout", str(pdf_path), "-"],
        text=True,
        encoding="utf-8",
    )
    root = ET.fromstring(xml_text)
    ns = {"x": "http://www.w3.org/1999/xhtml"}
    pages_out: list[list[tuple[float, float, float, str]]] = []
    for page in root.findall(".//x:page", ns):
        words: list[tuple[float, float, float, str]] = []
        for w in page.findall(".//x:word", ns):
            txt = (w.text or "").strip()
            if not txt:
                continue
            words.append(
                (
                    float(w.attrib["yMin"]),
                    float(w.attrib["xMin"]),
                    float(w.attrib["xMax"]),
                    txt,
                )
            )
        pages_out.append(words)
    return pages_out


def _group_words_into_lines(
    words: list[tuple[float, float, float, str]], y_tol: float = 2.5
) -> list[tuple[float, float, str]]:
    """Group word tuples (yMin, xMin, xMax, text) in a column into sorted lines."""
    if not words:
        return []
    words_sorted = sorted(words, key=lambda t: (t[0], t[1]))
    lines: list[list[tuple[float, float, float, str]]] = []
    for w in words_sorted:
        if not lines or abs(w[0] - lines[-1][0][0]) > y_tol:
            lines.append([w])
        else:
            lines[-1].append(w)
    result: list[tuple[float, float, str]] = []
    for grp in lines:
        grp.sort(key=lambda t: t[1])
        y0 = min(t[0] for t in grp)
        x0 = grp[0][1]
        text = " ".join(t[3] for t in grp)
        result.append((y0, x0, text))
    result.sort(key=lambda t: t[0])
    return result


_PROTECTED_HYPHEN_STEMS = (
    set(GOETHE_STEM_MAP.keys()) | {"eigen-", "geehrt-", "manch-", "Feier-", "Lieblings-"}
)


def _merge_wrapped_entries(lines: list[tuple[float, float, str]], dy_cont: float = 12.2) -> list[str]:
    """Merge multi-line headword entries with soft hyphen dehyphenation (QuarkXPress safe)."""
    merged: list[str] = []
    prev_y: float | None = None
    for y, _x, txt in lines:
        txt = txt.strip()
        if not txt:
            continue
        # Single uppercase section header (A..Z)
        if len(txt) == 1 and txt.isupper():
            prev_y = None
            continue
        if merged and prev_y is not None:
            dy = y - prev_y
            prev = merged[-1]
            starts_new_article = bool(re.match(r"^(?:der|die|das)(?:\s|/|,)", txt))
            starts_new_reflexive = bool(re.match(r"^\(sich\)\s+[a-zäöüß]", txt))
            prev_is_stem_or_plural_dash = (
                prev in _PROTECTED_HYPHEN_STEMS
                or prev.endswith((" -", ",-", "¨-", ", ¨-"))
                or bool(re.search(r",\s*¨?-$", prev))
            )
            # Soft line-wrap hyphenation (e.g., "der Anruf-" + "beantworter, -")
            # NEVER merge Goethe stem entries ("all-"), plural-dash nouns ("der Apfel, ¨-"),
            # new articles ("die Leute"), or lines separated by a full entry gap (dy >= dy_cont)!
            if (
                prev.endswith("-")
                and not prev_is_stem_or_plural_dash
                and not starts_new_article
                and not starts_new_reflexive
                and txt[0].islower()
                and dy < dy_cont
            ):
                merged[-1] = prev[:-1] + txt
                prev_y = y
                continue
            # Continuation of plural/principal-part/slash/parenthetical
            is_cont = (
                not starts_new_article
                and not starts_new_reflexive
                and (
                    prev.endswith((",", "/", "("))
                    or re.match(r"^(?:hat|ist|war|wurde)\s+[a-zäöüß]", txt)
                    or re.match(r"^(?:-[a-zäöüß¨]|¨-|\(Sg|\(Pl|\(sg|\(pl|\(sich\),?$)", txt)
                    or (dy < dy_cont and txt[0].islower() and "," in prev and not re.search(r",\s*(?:hat|ist)\s+\w+$", prev))
                )
            )
            if is_cont:
                merged[-1] = prev + " " + txt
                prev_y = y
                continue
        merged.append(txt)
        prev_y = y
    return merged


def extract_goethe_baseline(
    pdfs: dict[str, Path], wiki_words: set[str], wiki_lower: dict[str, set[str]]
) -> dict[str, Any]:
    """Extract A1_alpha, A1_wortgruppen, A2_alpha, A2_wortgruppen and clean A1 U A2 union."""
    a1_pages = _extract_pdf_lines(pdfs["A1"])
    a2_pages = _extract_pdf_lines(pdfs["A2"])

    def is_valid_goethe_lemma(tok: str) -> bool:
        if tok in GOETHE_STEM_MAP:
            return True
        if (
            tok in GOETHE_PROPER_COUNTRIES_PLACES
            or tok in GOETHE_COMPOSITIONAL_NUMBERS
            or tok in GOETHE_NON_LEMMA_EXCLUSIONS
        ):
            return False
        if tok in {"Euro", "Cent", "Franken", "Franke", "Rappen"}:
            return tok in {"Euro", "Cent"}
        if len(tok) < 2 or tok.startswith("-") or tok.endswith("-"):
            return False
        # Must be a real German word in Wiktionary (or hyphenated/accented loanword like E-Mail, T-Shirt, Café)
        if tok in wiki_words:
            return True
        if ("-" in tok or "é" in tok) and tok.lower() in wiki_lower:
            return True
        return False

    # 1. A1 alphabetical (pages 9..27 -> 0-based indices 8..26)
    a1_alpha: set[str] = set()
    for pi in range(8, min(27, len(a1_pages))):
        col_words = [w for w in a1_pages[pi] if 138.0 <= w[1] < 230.0 and 75.0 <= w[0] <= 770.0]
        lines = _group_words_into_lines(col_words)
        for entry in _merge_wrapped_entries(lines, dy_cont=11.0):
            for tok in _normalize_goethe_entry_text(entry, wiki_words, wiki_lower):
                if is_valid_goethe_lemma(tok):
                    a1_alpha.add(tok)

    # 2. A2 alphabetical (pages 8..32 -> 0-based indices 7..31, two columns)
    a2_alpha: set[str] = set()
    for pi in range(7, len(a2_pages)):
        for x_lo, x_hi in [(30.0, 103.0), (300.0, 372.0)]:
            col_words = [w for w in a2_pages[pi] if x_lo <= w[1] < x_hi and 60.0 <= w[0] <= 790.0]
            lines = _group_words_into_lines(col_words)
            for entry in _merge_wrapped_entries(lines, dy_cont=12.2):
                for tok in _normalize_goethe_entry_text(entry, wiki_words, wiki_lower):
                    if is_valid_goethe_lemma(tok):
                        a2_alpha.add(tok)

    # 3. A1 Wortgruppen (pages 6..8 -> indices 5..7)
    # Extract clean thematic vocabulary tokens (numbers 0-20/tens/100/1000/Million/Milliarde,
    # weekdays, months, seasons, time-of-day, colors, directions, units)
    a1_wg: set[str] = set()
    for pi in [5, 6, 7]:
        if pi >= len(a1_pages):
            continue
        # Group by y-bands across page, then parse individual tokens/slash items
        page_words = [w for w in a1_pages[pi] if 95.0 <= w[0] <= 770.0]
        for _y, _x, txt in _group_words_into_lines(page_words):
            # Split around "=" and "/" and "," and whitespace for Wortgruppen tables
            for chunk in re.split(r"[=,/()]+", txt):
                chunk = chunk.strip()
                if not chunk:
                    continue
                for raw_tok in chunk.split():
                    tok = raw_tok.strip(".,:;!?*–—\"'()0123456789")
                    if not tok or tok in GOETHE_WORTGRUPPEN_HEADINGS:
                        continue
                    if tok in {"erst", "zweit", "dritt"}:
                        continue
                    # Skip inflected ordinal examples like "ersten", "zweiten", "dritten"
                    if re.match(r"^(?:ersten|zweiten|dritten|vierten|fünften|sechsten|siebten|achten|neunten|zehnten|zwanzigsten|dreißigsten)$", tok):
                        continue
                    # Skip clock-example phrases and proper place names
                    if tok in {"Uhr", "Null", "Viertel", "Halb"}:
                        if tok == "Uhr":
                            a1_wg.add("Uhr")
                        continue
                    if is_valid_goethe_lemma(tok):
                        a1_wg.add(tok)

    # 4. A2 Wortgruppen (pages 5..7 -> indices 4..6)
    # Structured 3-column thematic lists (Berufe, Anweisungssprache, Familienmitglieder,
    # Familienstand, Farben, Himmelsrichtungen, Schule, Zeitangaben, Zahlen)
    a2_wg: set[str] = set()
    a2_wg_col_bounds = {
        4: [(85.0, 230.0), (230.0, 355.0), (355.0, 560.0)],  # p.5: Abkürzungen, Anweisungssprache, Berufe
        5: [(85.0, 255.0), (255.0, 405.0), (405.0, 560.0)],  # p.6: Länder/Nat, Schule, Währungen/Maße
        6: [(85.0, 350.0), (350.0, 560.0)],                  # p.7: Uhrzeit/Zeitangaben, Zahlen
    }
    for pi, cols in a2_wg_col_bounds.items():
        if pi >= len(a2_pages):
            continue
        for ci, (x_lo, x_hi) in enumerate(cols):
            # Skip Abkürzungen column (p.5 col 0) — abbreviations excluded per Ticket #3
            if pi == 4 and ci == 0:
                continue
            col_words = [w for w in a2_pages[pi] if x_lo <= w[1] < x_hi and 130.0 <= w[0] <= 790.0]
            lines = _group_words_into_lines(col_words)
            entries = _merge_wrapped_entries(lines, dy_cont=12.2)
            for entry in entries:
                if "=" in entry:
                    # e.g., "1 = eins", "07.03 = sieben Uhr drei"
                    rhs = entry.split("=", 1)[1]
                    for part in re.split(r"[/,]+", rhs):
                        for raw_tok in part.split():
                            tok = raw_tok.strip(".,:;!?*–—\"'()0123456789")
                            if tok and tok not in GOETHE_WORTGRUPPEN_HEADINGS and is_valid_goethe_lemma(tok):
                                a2_wg.add(tok)
                    continue
                for tok in _normalize_goethe_entry_text(entry, wiki_words, wiki_lower):
                    if tok not in GOETHE_WORTGRUPPEN_HEADINGS and is_valid_goethe_lemma(tok):
                        a2_wg.add(tok)

    # Ensure core pronoun "sich" (stripped from reflexives) and "null" (0 in A2 Zahlen) are present
    a1_alpha.add("sich")
    a2_wg.add("null")

    # Remove non-lemma noise or heading words that could sneak in from Wortgruppen
    wg_noise = {
        "Start",
        "Deutsch",
        "Goethe",
        "Zertifikat",
        "Stufe",
        "Seite",
        "Teil",
        "Nummer",
        "Wort",
        "Liste",
        "Format",
        "Einheit",
        "Einheiten",
        "Bezeichnung",
        "Kurzform",
        "Vollform",
        "männlich",
        "weiblich",
        "Singular",
        "Plural",
        "Prüfung",
        "Anweisungssprache",
        "Familienmitglieder",
        "Familienstand",
        "Himmelsrichtungen",
        "Nationalitäten",
        "Schulfächer",
        "Zeitangaben",
        "Zeitmaße",
        "Tageszeiten",
        "Wochentage",
        "Jahreszeiten",
        "Feiertage",
        "Währungen",
        "Gewichte",
        "Abkürzungen",
        "Berufe",
        "Farben",
        "Monate",
        "Zahlen",
        "Achtung",
        "Angabe",
        "Jahr",
        "Jahre",
        "Jahren",
        "Tage",
        "Tagen",
        "Wochen",
        "Monate",
        "Monaten",
        "Stunden",
        "Minuten",
        "Sekunden",
        "Meter",  # keep Meter! wait — re-add below
    }
    wg_noise.discard("Meter")
    wg_noise.discard("Jahr")
    wg_noise.discard("Teil")
    wg_noise.discard("Wort")
    wg_noise.discard("Seite")
    wg_noise.discard("Nummer")
    wg_noise.discard("Prüfung")
    wg_noise.discard("Deutsch")
    a1_wg -= wg_noise
    a2_wg -= wg_noise

    # Filter out inflected forms from Wortgruppen and deduplicate spelling aliases (tschüs -> tschüss, Disko -> Disco)
    wg_inflections = {"Jahren", "Tagen", "Monaten", "Wochen", "Stunden", "Minuten", "Sekunden", "Jahre", "Tage", "Monate"}
    a1_wg -= wg_inflections
    a2_wg -= wg_inflections

    def _canon_alias(s: set[str]) -> set[str]:
        out = set()
        for t in s:
            if t == "tschüs":
                out.add("tschüss")
            elif t == "Disko":
                out.add("Disco")
            else:
                out.add(t)
        return out

    a1_alpha = _canon_alias(a1_alpha)
    a2_alpha = _canon_alias(a2_alpha)
    a1_wg = _canon_alias(a1_wg)
    a2_wg = _canon_alias(a2_wg)

    alpha_union = a1_alpha | a2_alpha
    full_union = a1_alpha | a1_wg | a2_alpha | a2_wg

    return {
        "a1_alpha": sorted(a1_alpha),
        "a1_wg": sorted(a1_wg),
        "a2_alpha": sorted(a2_alpha),
        "a2_wg": sorted(a2_wg),
        "alpha_union": sorted(alpha_union),
        "full_union": sorted(full_union),
    }


def _goethe_match(
    tok: str,
    core_lemmas: set[str],
    core_lower: set[str],
    wiki_words: set[str],
    fold_in_feminine: bool = False,
) -> tuple[bool, bool]:
    """Return (exact_match, case_insensitive_match) for a Goethe baseline token."""
    if tok in GOETHE_STEM_MAP:
        targets = GOETHE_STEM_MAP[tok]
        return bool(targets & core_lemmas), bool({t.lower() for t in targets} & core_lower)

    # Regional/synonym doublets explicitly allowed by Ticket #3
    if tok == "gern":
        return bool({"gern", "gerne"} & core_lemmas), bool({"gern", "gerne"} & core_lower)
    if tok == "Sonnabend":
        return ("Samstag" in core_lemmas or "Sonnabend" in core_lemmas), (
            "samstag" in core_lower or "sonnabend" in core_lower
        )
    if tok == "tschüs":
        return bool({"tschüs", "tschüss"} & core_lemmas), bool({"tschüs", "tschüss"} & core_lower)
    if tok == "Disko":
        return bool({"Disko", "Disco"} & core_lemmas), bool({"disko", "disco"} & core_lower)

    exact = tok in core_lemmas
    ci = tok.lower() in core_lower
    if not exact and fold_in_feminine and tok[0].isupper():
        cands: set[str] = set()
        # Productive feminine -in profession/person derivative (e.g. Ärztin -> Arzt, Lehrerin -> Lehrer)
        if tok.endswith("in") and len(tok) > 4:
            base = tok[:-2]
            cands.add(base)
            for uml, plain in [("Ä", "A"), ("Ö", "O"), ("Ü", "U"), ("ä", "a"), ("ö", "o"), ("ü", "u")]:
                if uml in base:
                    cands.add(base.replace(uml, plain, 1))
            if not base.endswith("e"):
                cands.add(base + "e")
        # Adjectival noun definite/masculine citation equivalence (e.g. Beamte -> Beamter, Angestellte -> Angestellter)
        if tok.endswith("e") and len(tok) > 4:
            cands.add(tok + "r")
        if cands & core_lemmas:
            exact = True
            ci = True
    return exact, ci


# ---------------------------------------------------------------------------
# Main Audit Checks (C01..C12)
# ---------------------------------------------------------------------------


def run_all_checks() -> dict[str, Any]:
    lex: list[dict[str, Any]] = json.loads((DATA_DIR / "lexicon_5000.json").read_text(encoding="utf-8"))
    plan_raw = json.loads((DATA_DIR / "plan_5000.json").read_text(encoding="utf-8"))
    plan: list[dict[str, Any]] = plan_raw["items"] if isinstance(plan_raw, dict) else plan_raw
    apkg_notes, apkg_cards_total, apkg_subdeck_counts = load_apkg_notes(DATA_DIR / "german-5000-roots-first.apkg")
    wiki = WiktionaryIndex(DATA_DIR / "wiktionary_v2.db")
    leipzig_prob = load_leipzig_default()

    # Load all Wiktionary words & name-POS words & all entries quickly via read-only sqlite
    con = sqlite3.connect(f"file:{DATA_DIR / 'wiktionary_v2.db'}?mode=ro", uri=True)
    wiki_words: set[str] = set()
    wiki_lower: dict[str, set[str]] = defaultdict(set)
    wiki_name_words: set[str] = set()
    for (w, pos) in con.execute("SELECT DISTINCT word, pos FROM entries"):
        wiki_words.add(w)
        wiki_lower[w.lower()].add(w)
        if pos == "name":
            wiki_name_words.add(w)
    con.close()

    by_ckey = {e["canonical_key"]: e for e in lex}
    by_lemma: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in lex:
        by_lemma[e["lemma"]].append(e)
    core_lemmas = set(by_lemma.keys())
    core_lower = {w.lower() for w in core_lemmas}

    plan_by_ckey = {p["canonical_key"]: p for p in plan}
    plan_lemmas = {p["lemma"] for p in plan}
    apkg_by_ckey = {n["CanonicalKey"]: n for n in apkg_notes}

    results: dict[str, Any] = {}

    # ------------------------------------------------------------------
    # C01: REQ-VOC-01 Core Entries count, rank integrity, parity, slots
    # ------------------------------------------------------------------
    ranks = [e["rank"] for e in lex]
    plan_origins = Counter(p["origin"] for p in plan)
    plan_core_keys = {p["canonical_key"] for p in plan if p["origin"] != "added_missing"}
    apkg_keys = set(apkg_by_ckey.keys())
    pos_counts = Counter(e["pos"] for e in lex)
    multi_slot = {w: [x["canonical_key"] for x in xs] for w, xs in by_lemma.items() if len(xs) > 1}
    make_prod_false = [
        {"rank": e["rank"], "canonical_key": e["canonical_key"]}
        for e in lex
        if not e.get("make_prod", True)
    ]
    missing_multi_gender = [
        w for w in sorted(vocab_mod._MULTI_GENDER_NOUNS) if len(by_lemma.get(w, [])) < 2
    ]
    missing_dual_sep = [
        w for w in sorted(vocab_mod._DUAL_SEP_VERBS) if len(by_lemma.get(w, [])) < 2
    ]
    results["C01_core_count_parity"] = {
        "lexicon_count": len(lex),
        "unique_canonical_keys": len(by_ckey),
        "unique_exact_lemmas": len(core_lemmas),
        "unique_lower_lemmas": len(core_lower),
        "ranks_contiguous_1_to_5000": ranks == list(range(1, 5001)),
        "plan_total": len(plan),
        "plan_origins": dict(plan_origins),
        "plan_core_count": len(plan_core_keys),
        "plan_added_roots_count": plan_origins.get("added_missing", 0),
        "lexicon_vs_plan_core_symdiff": len(set(by_ckey.keys()) ^ plan_core_keys),
        "apkg_notes_count": len(apkg_notes),
        "apkg_cards_total": apkg_cards_total,
        "apkg_subdeck_counts": apkg_subdeck_counts,
        "plan_vs_apkg_symdiff": len(set(plan_by_ckey.keys()) ^ apkg_keys),
        "pos_counts": dict(pos_counts.most_common()),
        "multi_slot_exact_lemmas": multi_slot,
        "make_prod_false_in_lexicon": make_prod_false,
        "configured_multi_gender_with_lt2_entries": missing_multi_gender,
        "configured_dual_sep_with_lt2_entries": missing_dual_sep,
    }

    # ------------------------------------------------------------------
    # C02: REQ-VOC-02 & REQ-VOC-04 Proper names, brands, demonyms, Swiss ss, regional, spelling
    # ------------------------------------------------------------------
    allowed_names_in_lex = [
        {"rank": e["rank"], "canonical_key": e["canonical_key"], "gloss0": e["glosses"][0] if e["glosses"] else ""}
        for e in lex
        if e["lemma"] in vocab_mod._ALLOWED_NAMES
    ]
    brand_words = {"Telekom", "Opel", "Audi", "Volkswagen", "Samsung", "Android", "Sony", "Mercedes", "Tesla"}
    brands_in_lex = [
        {"rank": e["rank"], "canonical_key": e["canonical_key"], "gloss0": e["glosses"][0] if e["glosses"] else ""}
        for e in lex
        if e["lemma"] in brand_words
    ]
    allcaps_acronyms = [
        {"rank": e["rank"], "canonical_key": e["canonical_key"], "gloss0": e["glosses"][0] if e["glosses"] else ""}
        for e in lex
        if e["lemma"].isupper() and len(e["lemma"]) >= 2
    ]
    # Detect Swiss ss duplicates (Switzerland/Liechtenstein standard spelling of ... or ss/ß pair)
    swiss_ss_dups = []
    for e in lex:
        g_joined = " | ".join(e["glosses"])
        if re.search(r"Switzerland and Liechtenstein standard spelling of", g_joined, re.I):
            swiss_ss_dups.append(
                {
                    "rank": e["rank"],
                    "canonical_key": e["canonical_key"],
                    "gloss0": e["glosses"][0],
                    "apkg_pos": apkg_by_ckey[e["canonical_key"]]["FreqRank"] if e["canonical_key"] in apkg_by_ckey else None,
                }
            )
    # Detect city/region demonyms vs national/continental demonyms (excluding false positive "Bürger")
    demonym_re = re.compile(
        r"\b(?:native or inhabitant of|someone from|person from|citizen of|a (?:German|Swiss|Austrian|American|Italian|Polish|Spanish|French|European|English|Japanese|Russian|Dutch|Swedish|British|Roman|Palestinian))\b",
        re.I,
    )
    city_demonyms = []
    national_demonyms = []
    city_demonym_set = {
        "Berliner", "Wiener", "Hamburger", "Bayer", "Münchner", "Frankfurter", "Kölner",
        "Leipziger", "Stuttgarter", "Düsseldorfer", "Bremer", "Thüringer", "Hesse",
        "Salzburger", "Pariser", "Bonner", "Dresdner", "Londoner", "Zürcher", "Mainzer",
        "Augsburger", "Dortmunder", "Nürnberger", "Tiroler", "Kieler",
    }
    national_demonym_set = {
        "Deutsche", "Deutscher", "Schweizer", "Amerikaner", "Österreicher", "Italiener",
        "Pole", "Spanier", "Franzose", "Europäer", "Engländer", "Japaner", "Russe",
        "Niederländer", "Schwede", "Palästinenser", "Römer", "Brite",
    }
    for e in lex:
        if e["pos"] != "noun" or e["lemma"] == "Bürger":
            continue
        g0 = e["glosses"][0] if e["glosses"] else ""
        if e["lemma"] in city_demonym_set:
            city_demonyms.append({"rank": e["rank"], "canonical_key": e["canonical_key"], "gloss0": g0})
        elif e["lemma"] in national_demonym_set or demonym_re.search(g0):
            national_demonyms.append({"rank": e["rank"], "canonical_key": e["canonical_key"], "gloss0": g0})

    # Austrian / Swiss / regional / nonstandard spelling leaks
    regional_and_junk_targets = [
        ("ausser", "Swiss ss duplicate of außer"),
        ("Grösse", "Swiss ss duplicate of Größe"),
        ("heuer", "Austrian/Bavarian regional ('this year')"),
        ("Spital", "Austrian/Swiss/Southern regional ('hospital')"),
        ("Klub", "Austrian-only parliamentary sense in gloss/.apkg"),
        ("Viertel", "Austrian/Southern 1/4-liter sense only (standard sense dropped)"),
        ("Match", "Swiss-only masculine gender 'der Match' (Bundesdeutsch: das Match)"),
        ("festen", "Swiss/dialectal verb ('to party'), hijacked from adj fest"),
        ("Beck", "Southern/Swiss regional noun ('baker'), hijacked from surname Beck"),
        ("Kanton", "Swiss administrative division ('canton')"),
        ("Franken", "Swiss currency ('franc'), conflated with Franconia"),
        ("ma", "Colloquial pronunciation spelling of mal"),
        ("My", "Greek letter mu, frequency inherited from English 'My'"),
        ("gezeichnet", "Past participle / signature abbreviation 'gez.'"),
        ("nochmal", "Colloquial spelling of noch mal"),
    ]
    regional_leaks = []
    for w, note in regional_and_junk_targets:
        for e in by_lemma.get(w, []):
            raw_entries = wiki.lookup_exact(w, include_inflections=False)
            stags = sorted({t for r in raw_entries if r.pos == e["pos"] for t in r.sense_tags})
            atags = sorted({t for r in raw_entries if r.pos == e["pos"] for t in r.all_sense_tags})
            regional_leaks.append(
                {
                    "rank": e["rank"],
                    "canonical_key": e["canonical_key"],
                    "gloss0": e["glosses"][0] if e["glosses"] else "",
                    "note": note,
                    "wikt_sense_tags_union_sample": [t for t in stags if t in vocab_mod._BAD_ALL_SENSE_TAGS or t in {"alt-of", "pronunciation-spelling", "Liechtenstein"}],
                    "wikt_all_sense_tags": atags,
                }
            )
    # Check Added Root Achtel as well
    added_regional = []
    for p in plan:
        if p["origin"] == "added_missing" and p["lemma"] in {"Achtel", "Weib"}:
            added_regional.append(
                {
                    "plan_pos": p["position"],
                    "canonical_key": p["canonical_key"],
                    "gloss0": p["glosses"][0] if p["glosses"] else "",
                }
            )

    results["C02_proper_regional_swiss"] = {
        "allowed_names_in_lex_count": len(allowed_names_in_lex),
        "allowed_names_in_lex": allowed_names_in_lex,
        "brands_in_lex_count": len(brands_in_lex),
        "brands_in_lex": brands_in_lex,
        "allcaps_acronyms_count": len(allcaps_acronyms),
        "allcaps_acronyms": allcaps_acronyms,
        "swiss_ss_duplicates_count": len(swiss_ss_dups),
        "swiss_ss_duplicates": swiss_ss_dups,
        "city_demonyms_count": len(city_demonyms),
        "city_demonyms": city_demonyms,
        "other_demonyms_count": len(national_demonyms),
        "other_demonyms": national_demonyms,
        "regional_and_nonstandard_leaks": regional_leaks,
        "added_root_regional_or_derogatory": added_regional,
    }

    # ------------------------------------------------------------------
    # C03: REQ-VOC-03 Proper-name / English homograph pollution
    # ------------------------------------------------------------------
    all_name_collisions = [
        e for e in lex if e["lemma"] in wiki_name_words and e["lemma"] not in vocab_mod._ALLOWED_NAMES
    ]
    severe_prop_homographs_set = {
        "Klaus", "Johannes", "Horst", "Bernd", "Benjamin", "Henry", "Kai", "Bob",
        "Charlotte", "Dietrich", "Hugo", "Beck", "Meier", "Köhler", "Van", "Boy",
        "Don", "Rom", "Münster", "Kiel", "Real", "Siemens", "Werder", "Mars",
        "Manchester", "Baden", "Konstanz", "Harz", "Tesla", "German",
    }
    surname_inflated_occupations = {
        "Müller", "Fischer", "Bauer", "Koch", "Schneider", "Weber", "Schäfer", "Zimmermann", "Kohl",
    }
    severe_prop_homographs = []
    # Iterate all lexicon entries (not gated on wiki_name_words) so Real, Van, Tesla, German are never dropped
    for e in sorted(lex, key=lambda x: x["rank"]):
        if e["lemma"] in severe_prop_homographs_set:
            apkg_row = apkg_by_ckey.get(e["canonical_key"], {})
            severe_prop_homographs.append(
                {
                    "rank": e["rank"],
                    "canonical_key": e["canonical_key"],
                    "zipf": e["zipf"],
                    "has_wikt_name_entry": e["lemma"] in wiki_name_words,
                    "lex_gloss0": e["glosses"][0] if e["glosses"] else "",
                    "apkg_def": strip_html(apkg_row.get("Definition", "")),
                    "apkg_ex_de": strip_html(apkg_row.get("ExampleDE", "")),
                }
            )
    surname_occ_list = [
        {"rank": e["rank"], "canonical_key": e["canonical_key"], "lex_gloss0": e["glosses"][0] if e["glosses"] else ""}
        for e in sorted(all_name_collisions, key=lambda x: x["rank"])
        if e["lemma"] in surname_inflated_occupations
    ]
    results["C03_proper_name_homographs"] = {
        "total_non_allowed_name_collisions": len(all_name_collisions),
        "severe_proper_name_homographs_count": len(severe_prop_homographs),
        "severe_proper_name_homographs": severe_prop_homographs,
        "surname_inflated_common_nouns": surname_occ_list,
    }

    # ------------------------------------------------------------------
    # C04: REQ-VOC-02 / REQ-VOC-03 / REQ-CODE-01 Pass 1 inflection hijacking
    # ------------------------------------------------------------------
    adj_en_verb_all_collisions = []
    # Verified obscure/niche -en verbs hijacking high-frequency declined adjectives (excluding core verbs like heißen, lieben, schicken)
    confirmed_adj_en_hijacks_set = {
        "jungen", "langen", "linken", "freien", "rechten", "grünen", "schönen", "weißen",
        "runden", "breiten", "festen", "tollen", "schnellen", "weiten", "heiligen",
        "engen", "frischen", "grauen", "kräftigen",
    }
    noun_plural_all_collisions = []
    confirmed_noun_plural_hijacks_set = {
        "Karten", "Teilen", "Rollen", "Zwecke", "Bande", "Werken", "Lügen",
        "Muslime", "Flecken", "Fächer", "Arme", "Rechte", "Menschenrechte", "Daten",
    }
    pure_inflection_leaks = []
    fem_adjectival_nouns = []
    masc_adjectival_dups = []

    fem_adj_explicit = {
        "Deutsche", "Grüne", "Jugendliche", "Gute", "Linke", "Rechte", "Kleine",
        "Arme", "Erwachsene", "Rote", "Erste", "Tote", "Beschäftigte", "Vorsitzende",
        "Beste", "Abgeordnete", "Alte", "Weiße", "Angehörige", "Unbekannte",
        "Verletzte", "Angeklagte", "Heilige", "Angestellte", "Schwarze", "Fremde",
        "Bekannte", "Gleiche", "Freiwillige", "Studierende", "Letztere", "Reisende",
        "Beteiligte", "Verwandte", "Verdächtige", "Arbeitslose", "Große",
    }

    for e in lex:
        w = e["lemma"]
        fofs = wiki.resolve_form_of_exact(w, skip_archaic=True)
        # (a) Lowercase verb colliding with declined adjective inflection
        if e["pos"] == "verb" and w.islower() and w.endswith("en"):
            adj_targets = sorted({m.lemma for m in fofs if m.pos == "adj" and m.lemma != w})
            if adj_targets:
                adj_en_verb_all_collisions.append(
                    {
                        "rank": e["rank"],
                        "canonical_key": e["canonical_key"],
                        "adj_targets": adj_targets,
                        "is_obscure_hijack": w in confirmed_adj_en_hijacks_set,
                        "lex_gloss0": e["glosses"][0] if e["glosses"] else "",
                        "leip_ppm": round(leipzig_prob.get(w, 0.0) * 1e6, 2),
                    }
                )
        # (b) Capitalized noun colliding with plural/dative-plural of another capitalized noun
        if e["pos"] == "noun" and w[0].isupper():
            noun_fof = sorted(
                {
                    m.lemma
                    for m in fofs
                    if m.pos == "noun"
                    and m.lemma != w
                    and m.lemma[0].isupper()
                    and (set(m.tags) & {"plural", "dative", "genitive"})
                }
            )
            if noun_fof:
                noun_plural_all_collisions.append(
                    {
                        "rank": e["rank"],
                        "canonical_key": e["canonical_key"],
                        "base_nouns": noun_fof,
                        "is_obscure_plural_hijack": w in confirmed_noun_plural_hijacks_set,
                        "is_fem_adjectival": w in fem_adj_explicit and e["disambiguator"] == "f",
                        "lex_gloss0": e["glosses"][0] if e["glosses"] else "",
                    }
                )
        # (c) Feminine -e adjectival nouns (explicitly exclude geometric "Gerade|noun|f"!)
        if e["pos"] == "noun" and w.endswith("e") and e["disambiguator"] == "f" and w != "Gerade":
            g0 = (e["glosses"][0] if e["glosses"] else "").lower()
            if e["morph"].get("adjectival") or "female equivalent of" in g0 or w in fem_adj_explicit:
                masc_twin = w + "r"
                # Require actual masculine adjectival noun twin (prevents Alte -> Alter|noun|n "age" FP!)
                masc_entries = [
                    x
                    for x in by_lemma.get(masc_twin, [])
                    if x["pos"] == "noun" and x["disambiguator"] == "m" and x["morph"].get("adjectival")
                ]
                fem_adjectival_nouns.append(
                    {
                        "rank": e["rank"],
                        "canonical_key": e["canonical_key"],
                        "lex_gloss0": e["glosses"][0] if e["glosses"] else "",
                        "has_masc_twin_in_lex": bool(masc_entries),
                        "masc_twin_rank": masc_entries[0]["rank"] if masc_entries else None,
                    }
                )
        if e["pos"] == "noun" and w.endswith("er") and e["disambiguator"] == "m" and e["morph"].get("adjectival"):
            masc_adjectival_dups.append(
                {
                    "rank": e["rank"],
                    "canonical_key": e["canonical_key"],
                    "fem_twin_in_lex": w[:-1] in core_lemmas,
                }
            )

    # Specific pure-inflection leaks (comparatives, superlatives, imperatives, participles, gerunds, plurals)
    pure_infl_targets = [
        ("alle", "adj", "inflected det/pron 'all' hijacked by adj 'finished/gone'"),
        ("lass", "adj", "imperative of lassen hijacked by adj 'tired/lazy'"),
        ("lauter", "adj", "comparative of laut / indeclinable det hijacked by adj 'sincere'"),
        ("schlechter", "adv", "comparative of schlecht"),
        ("schlimmer", "adv", "comparative of schlimm"),
        ("öfter", "adv", "comparative of oft"),
        ("höchst", "adv", "superlative of hoch"),
        ("nächster", "adj", "inflected masculine superlative of nah"),
        ("äußere", "adj", "inflected form of äußer-"),
        ("achte", "adj", "inflected ordinal of acht"),
        ("oberer", "adj", "inflected masculine form of ober-"),
        ("gezeichnet", "adv", "past participle of zeichnen / signature abbrev 'gez.'"),
        ("geschenkt", "intj", "past participle of schenken"),
        ("gefühlt", "adv", "colloquial past participle of fühlen"),
        ("wiederholt", "adv", "past participle / 3sg of wiederholen"),
        ("stimmt", "intj", "3sg present of stimmen"),
        ("sprich", "particle", "imperative of sprechen"),
        ("Wählen", "noun", "pure gerund of wählen"),
        ("Treiben", "noun", "pure gerund of treiben"),
        ("Daten", "noun", "plural of Datum (mis-gendered neuter singular)"),
        ("Menschenrechte", "noun", "plural of Menschenrecht (mis-gendered neuter singular)"),
    ]
    for w, p, reason in pure_infl_targets:
        for e in by_lemma.get(w, []):
            if e["pos"] == p:
                pure_inflection_leaks.append(
                    {
                        "rank": e["rank"],
                        "canonical_key": e["canonical_key"],
                        "lex_gloss0": e["glosses"][0] if e["glosses"] else "",
                        "reason": reason,
                    }
                )

    adj_en_obscure = [x for x in adj_en_verb_all_collisions if x["is_obscure_hijack"]]
    noun_plural_obscure = [
        x for x in noun_plural_all_collisions if x["is_obscure_plural_hijack"] and not x["is_fem_adjectival"]
    ]
    # Also ensure Daten/Menschenrechte/Arme/Rechte/etc. in confirmed_noun_plural_hijacks_set are accounted for
    noun_plural_confirmed_all = [
        x for x in noun_plural_all_collisions if x["is_obscure_plural_hijack"]
    ]

    results["C04_pass1_inflection_hijacks"] = {
        "adj_en_verb_all_collisions_count": len(adj_en_verb_all_collisions),
        "adj_en_verb_obscure_hijacks_count": len(adj_en_obscure),
        "adj_en_verb_obscure_hijacks": adj_en_obscure,
        "noun_plural_all_collisions_count": len(noun_plural_all_collisions),
        "noun_plural_obscure_non_fem_count": len(noun_plural_obscure),
        "noun_plural_obscure_all_count": len(noun_plural_confirmed_all),
        "noun_plural_obscure_hijacks": noun_plural_confirmed_all,
        "pure_inflection_leaks_count": len(pure_inflection_leaks),
        "pure_inflection_leaks": pure_inflection_leaks,
        "fem_adjectival_nouns_count": len(fem_adjectival_nouns),
        "fem_adjectival_nouns_with_masc_twin": [x for x in fem_adjectival_nouns if x["has_masc_twin_in_lex"]],
        "fem_adjectival_nouns": fem_adjectival_nouns,
        "masc_adjectival_nouns_count": len(masc_adjectival_dups),
    }

    # ------------------------------------------------------------------
    # C05: REQ-VOC-03 / REQ-CODE-01 Pass 3 asymmetric p_other & p_self == 0 resurrection
    # ------------------------------------------------------------------
    # Recompute exact Pass 1/2/3 standalone + folded_prob + corrected_prob using vocab.py's exact logic
    standalone_cache: dict[str, list[Any]] = {}

    def get_standalone_exact(tok: str) -> list[Any]:
        if tok not in standalone_cache:
            if tok in vocab_mod._FORCE_FOLD_INFLECTIONS:
                standalone_cache[tok] = []
                return []
            raw = wiki.lookup_exact(tok, include_inflections=False)
            selected = vocab_mod._select_entries_for_surface(tok, raw)
            if (
                len(selected) == 1
                and selected[0].pos == "adj"
                and tok.islower()
                and tok not in vocab_mod._TRUE_PARTICIPIAL_ADJS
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
            if (
                len(selected) == 1
                and selected[0].pos == "noun"
                and tok[0].isupper()
                and tok not in vocab_mod._TRUE_GERUND_NOUNS
                and selected[0].glosses
                and all(vocab_mod._META_NOUN_GLOSS_RE.match(g.strip()) for g in selected[0].glosses)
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

    folded_prob: dict[str, float] = {}
    for tok, prob in leipzig_prob.items():
        if not vocab_mod._GERMAN_WORD_RE.match(tok):
            continue
        if tok in vocab_mod._FORCE_FOLD_INFLECTIONS:
            tgt = vocab_mod._FORCE_FOLD_INFLECTIONS[tok]
            folded_prob[tgt] = folded_prob.get(tgt, 0.0) + prob
            continue
        entries = get_standalone_exact(tok)
        if entries:
            folded_prob[tok] = folded_prob.get(tok, 0.0) + prob
            continue
        fofs = wiki.resolve_form_of_exact(tok, skip_archaic=True)
        valid_targets: list[str] = []
        for m in fofs:
            if tok[0].isupper() and not m.lemma[0].isupper():
                continue
            if not tok[0].isupper() and m.lemma[0].isupper():
                continue
            if get_standalone_exact(m.lemma):
                if m.lemma not in valid_targets:
                    valid_targets.append(m.lemma)
        if len(valid_targets) == 1:
            folded_prob[valid_targets[0]] = folded_prob.get(valid_targets[0], 0.0) + prob
        elif len(valid_targets) > 1:
            weights = [max(1e-9, 10 ** (zipf_frequency(t.lower(), "de") - 9)) for t in valid_targets]
            wsum = sum(weights)
            for tgt, wgt in zip(valid_targets, weights):
                folded_prob[tgt] = folded_prob.get(tgt, 0.0) + prob * (wgt / wsum)

    corrected_prob: dict[str, float] = {}
    for e in lex:
        tok = e["lemma"]
        p = folded_prob.get(tok, 0.0)
        if tok[0].isupper() and tok != "Sie":
            low = tok.lower()
            p_low = leipzig_prob.get(low, 0.0)
            if p_low > 0:
                low_entries = get_standalone_exact(low)
                is_low_func = any(
                    x.pos in {"pron", "article", "det", "conj", "prep", "adv", "particle", "contraction", "intj"}
                    for x in low_entries
                ) or (low in vocab_mod._FORCE_FOLD_INFLECTIONS)
                discount = 0.25 if is_low_func else 0.10
                p = max(0.0, p - discount * p_low)
        corrected_prob[tok] = p

    # Exclude sentence-initial interjections/adverbs where Cap is the same word capitalized at sentence start
    sent_init_lower_exempt = {"nein", "oh", "na", "ansonsten"}
    asym_p_other_victims = []
    zero_corrected_prob_entries = []
    for e in lex:
        tok = e["lemma"]
        p_self = corrected_prob.get(tok, 0.0)
        raw_self = leipzig_prob.get(tok, 0.0)
        fold_self = folded_prob.get(tok, 0.0)
        if p_self == 0.0:
            zero_corrected_prob_entries.append(
                {
                    "rank": e["rank"],
                    "canonical_key": e["canonical_key"],
                    "zipf": e["zipf"],
                    "raw_leip_ppm": round(raw_self * 1e6, 3),
                    "folded_ppm": round(fold_self * 1e6, 3),
                    "other_case_raw_ppm": round(
                        leipzig_prob.get(tok.lower() if tok[0].isupper() else tok.capitalize(), 0.0) * 1e6, 3
                    ),
                    "lex_gloss0": e["glosses"][0] if e["glosses"] else "",
                }
            )
        if tok.islower() and tok not in sent_init_lower_exempt:
            cap = tok.capitalize()
            if not get_standalone_exact(cap):
                p_cap = leipzig_prob.get(cap, 0.0)
                # Filter on both raw_self and folded_self so genuine A1 verbs (e.g. fragen) aren't conflated
                if p_cap > 0 and (raw_self == 0 or p_cap / max(raw_self, 1e-12) >= 2.0):
                    asym_p_other_victims.append(
                        {
                            "rank": e["rank"],
                            "canonical_key": e["canonical_key"],
                            "zipf": e["zipf"],
                            "raw_low_ppm": round(raw_self * 1e6, 3),
                            "folded_low_ppm": round(fold_self * 1e6, 2),
                            "raw_cap_ppm": round(p_cap * 1e6, 2),
                            "cap_to_raw_low_ratio": round(p_cap / raw_self, 1) if raw_self > 0 else "INF",
                            "cap_to_folded_low_ratio": round(p_cap / fold_self, 2) if fold_self > 0 else "INF",
                            "cap_is_proper_name": cap in wiki_name_words,
                            "lex_gloss0": e["glosses"][0] if e["glosses"] else "",
                        }
                    )

    asym_p_other_victims.sort(
        key=lambda x: (
            0 if x["cap_to_raw_low_ratio"] == "INF" else 1,
            -(x["cap_to_raw_low_ratio"] if isinstance(x["cap_to_raw_low_ratio"], float) else 1e9),
        )
    )
    # Dedicated Pass 1 multi-target case-insensitive Zipf split check (vocab.py:932) — e.g. verbracht -> verbrechen, fällt/gefällt -> fällen
    pass1_zipf_split_proof = []
    for infl_tok, stolen_target, true_target in [
        ("verbracht", "verbrechen", "verbringen"),
        ("fällt", "fällen", "fallen"),
        ("gefällt", "fällen", "gefallen"),
    ]:
        p_infl = leipzig_prob.get(infl_tok, 0.0)
        fofs = wiki.resolve_form_of_exact(infl_tok, skip_archaic=True)
        valid_tgts = []
        for m in fofs:
            if not m.lemma[0].isupper() and get_standalone_exact(m.lemma) and m.lemma not in valid_tgts:
                valid_tgts.append(m.lemma)
        weights = [max(1e-9, 10 ** (zipf_frequency(t.lower(), "de") - 9)) for t in valid_tgts]
        wsum = sum(weights) if weights else 1.0
        shares = {t: round(100.0 * w / wsum, 1) for t, w in zip(valid_tgts, weights)}
        pass1_zipf_split_proof.append(
            {
                "inflected_token": infl_tok,
                "token_leip_ppm": round(p_infl * 1e6, 2),
                "valid_targets": valid_tgts,
                "stolen_target": stolen_target,
                "stolen_target_raw_ppm": round(leipzig_prob.get(stolen_target, 0.0) * 1e6, 3),
                "stolen_target_rank": by_lemma[stolen_target][0]["rank"] if stolen_target in by_lemma else None,
                "true_target": true_target,
                "vocab_py_932_share_pct": shares,
            }
        )

    asym_severe_folded = [
        x for x in asym_p_other_victims
        if x["cap_to_folded_low_ratio"] == "INF" or x["cap_to_folded_low_ratio"] >= 2.0
    ]
    results["C05_pass3_asymmetric_p_other"] = {
        "zero_corrected_prob_count": len(zero_corrected_prob_entries),
        "zero_corrected_prob_entries": zero_corrected_prob_entries,
        "asymmetric_p_other_raw_ratio_ge2_count": len(asym_p_other_victims),
        "asymmetric_p_other_raw_ratio_ge10_count": sum(
            1 for x in asym_p_other_victims if x["cap_to_raw_low_ratio"] == "INF" or x["cap_to_raw_low_ratio"] >= 10.0
        ),
        "asymmetric_p_other_folded_ratio_ge2_count": len(asym_severe_folded),
        "asymmetric_p_other_top35": asym_p_other_victims[:35],
        "pass1_multitarget_zipf_split_proof": pass1_zipf_split_proof,
    }

    # ------------------------------------------------------------------
    # C06: REQ-VOC-03 / REQ-CODE-01 Pass 2 sentence-initial capitalization & lowercase crushing
    # ------------------------------------------------------------------
    sent_init_targets = [
        "Heute", "Leider", "Laut", "Trotz", "Gerade", "Hallo", "Hast", "Somit",
        "Ach", "All", "Niemand", "Super", "Gestern", "Rund", "Los", "Werden",
        "Haben", "Zwei", "Drei", "Vier", "Acht", "Elf", "Hundert", "Tausend", "Null",
    ]
    sent_init_leaks = []
    for cap in sent_init_targets:
        if cap in by_lemma:
            e = by_lemma[cap][0]
            low = cap.lower()
            p_cap = leipzig_prob.get(cap, 0.0)
            p_low = leipzig_prob.get(low, 0.0)
            sent_init_leaks.append(
                {
                    "rank": e["rank"],
                    "canonical_key": e["canonical_key"],
                    "lex_gloss0": e["glosses"][0] if e["glosses"] else "",
                    "raw_cap_ppm": round(p_cap * 1e6, 2),
                    "raw_low_ppm": round(p_low * 1e6, 2),
                    "cap_to_low_ratio": round(p_cap / p_low, 3) if p_low > 0 else "INF",
                    "lower_in_lex": low in core_lemmas,
                    "lower_rank": by_lemma[low][0]["rank"] if low in core_lemmas else None,
                }
            )

    # Lowercase valid standalone words with zipf >= 4.0 evicted while their capitalized twin entered
    evicted_lowercase = []
    for e in lex:
        tok = e["lemma"]
        if tok[0].isupper() and tok != "Sie":
            low = tok.lower()
            if low not in core_lemmas and get_standalone_exact(low):
                z = zipf_frequency(low, "de")
                if z >= 4.0:
                    evicted_lowercase.append(
                        {
                            "lower": low,
                            "lower_pos": get_standalone_exact(low)[0].pos,
                            "zipf": round(z, 2),
                            "raw_low_ppm": round(leipzig_prob.get(low, 0.0) * 1e6, 2),
                            "raw_cap_ppm": round(leipzig_prob.get(tok, 0.0) * 1e6, 2),
                            "cap_rank": e["rank"],
                            "cap_ckey": e["canonical_key"],
                        }
                    )
    evicted_lowercase.sort(key=lambda x: -x["zipf"])
    genuine_lowercase_casualties_set = {
        "hallo", "ach", "fernsehen", "fett", "weise", "spitze", "heim", "viertel",
        "original", "verfahren", "minus", "vorhaben", "wiedersehen", "unrecht",
    }
    evicted_lowercase_genuine = [x for x in evicted_lowercase if x["lower"] in genuine_lowercase_casualties_set or x["raw_low_ppm"] >= 2.0]
    nein_info = {
        "nein_rank": by_lemma["nein"][0]["rank"] if "nein" in by_lemma else None,
        "nein_zipf": round(zipf_frequency("nein", "de"), 2),
        "raw_nein_ppm": round(leipzig_prob.get("nein", 0.0) * 1e6, 2),
        "raw_Nein_ppm": round(leipzig_prob.get("Nein", 0.0) * 1e6, 2),
        "folded_nein_ppm": round(folded_prob.get("nein", 0.0) * 1e6, 2),
        "hallo_in_lex": "hallo" in by_lemma,
        "hallo_zipf": round(zipf_frequency("hallo", "de"), 2),
        "raw_hallo_ppm": round(leipzig_prob.get("hallo", 0.0) * 1e6, 2),
        "raw_Hallo_ppm": round(leipzig_prob.get("Hallo", 0.0) * 1e6, 2),
        "Hallo_rank": by_lemma["Hallo"][0]["rank"] if "Hallo" in by_lemma else None,
    }
    results["C06_pass2_sentence_initial"] = {
        "sentence_initial_leaks_count": len(sent_init_leaks),
        "sentence_initial_leaks": sent_init_leaks,
        "evicted_lowercase_zipf_ge4_all_count": len(evicted_lowercase),
        "evicted_lowercase_genuine_casualties_count": len(evicted_lowercase_genuine),
        "evicted_lowercase_genuine_casualties": evicted_lowercase_genuine,
        "nein_and_hallo_stats": nein_info,
    }

    # ------------------------------------------------------------------
    # C07: Participial filter drops, Kaikki headword-tag bleed, hardcoded blocks (Mal, Ihr)
    # ------------------------------------------------------------------
    part_dropped_ge35 = []
    con = sqlite3.connect(f"file:{DATA_DIR / 'wiktionary_v2.db'}?mode=ro", uri=True)
    adj_words = [r[0] for r in con.execute("SELECT DISTINCT word FROM entries WHERE pos='adj' AND is_inflection_only=0 AND is_archaic=0")]
    con.close()
    for w in adj_words:
        if (
            not w.islower()
            or not vocab_mod._GERMAN_WORD_RE.match(w)
            or w in vocab_mod._TRUE_PARTICIPIAL_ADJS
            or w in vocab_mod._FORCE_FOLD_INFLECTIONS
        ):
            continue
        z = zipf_frequency(w, "de")
        if z < 3.5:
            continue
        raw = wiki.lookup_exact(w, include_inflections=False)
        selected = vocab_mod._select_entries_for_surface(w, raw)
        if len(selected) == 1 and selected[0].pos == "adj":
            fofs = wiki.resolve_form_of_exact(w, skip_archaic=True)
            verb_fof = [
                m
                for m in fofs
                if m.pos == "verb"
                and (set(m.tags) & {"participle", "past", "preterite", "third-person", "second-person"})
            ]
            if verb_fof:
                mtags = sorted(
                    {t for m in verb_fof for t in m.tags if t in {"participle", "past", "preterite", "third-person", "second-person"}}
                )
                part_dropped_ge35.append(
                    {
                        "word": w,
                        "zipf": round(z, 2),
                        "verb_lemmas": sorted({m.lemma for m in verb_fof}),
                        "matching_tags": mtags,
                        "has_participle_tag": "participle" in mtags,
                    }
                )
    part_dropped_ge35.sort(key=lambda x: -x["zipf"])
    finite_only_kills = [x for x in part_dropped_ge35 if not x["has_participle_tag"]]

    # Check specific headword-tag-bleed victims & hardcoded blocks
    headtag_probe = [
        "März", "Herz", "Meter", "Kilometer", "Zentimeter", "Millimeter", "Quadratmeter",
        "Butter", "Taxi", "Fax", "Mail", "Drittel", "Kompromiss", "Account", "Bach",
        "Cola", "Joghurt", "Zubehör", "Dschungel", "Automat", "Bundesliga", "Gehalt",
        "Plastik", "Service", "Viertel", "Mal", "Ihr", "weiß", "schlicht", "gerecht",
    ]
    headtag_diagnostics = []
    for w in headtag_probe:
        raw = wiki.lookup_exact(w, include_inflections=False)
        valid_after = [e for e in raw if vocab_mod._is_valid_learner_entry(e)]
        headtag_diagnostics.append(
            {
                "word": w,
                "zipf": round(zipf_frequency(w.lower(), "de"), 2),
                "in_lexicon": [e["canonical_key"] for e in by_lemma.get(w, [])],
                "raw_entries_count": len(raw),
                "valid_after_filter_count": len(valid_after),
                "raw_summaries": [
                    {
                        "pos": r.pos,
                        "gender": r.gender,
                        "is_archaic": r.is_archaic,
                        "all_sense_tags": r.all_sense_tags,
                        "gloss0": r.glosses[0] if r.glosses else "",
                    }
                    for r in raw[:3]
                ],
            }
        )
    results["C07_filter_drops"] = {
        "participial_filter_dropped_zipf_ge35_count": len(part_dropped_ge35),
        "finite_verb_only_non_participial_kills_count": len(finite_only_kills),
        "finite_verb_only_non_participial_kills": finite_only_kills,
        "participial_filter_dropped_top40": part_dropped_ge35[:40],
        "schlicht_check": [x for x in part_dropped_ge35 if x["word"] == "schlicht"],
        "weiss_check": [x for x in part_dropped_ge35 if x["word"] == "weiß"],
        "gerecht_check": [x for x in part_dropped_ge35 if x["word"] == "gerecht"],
        "headtag_and_block_diagnostics": headtag_diagnostics,
    }

    # ------------------------------------------------------------------
    # C08: REQ-VOC-05 Closed A1 Sets Completeness (presence + POS check)
    # ------------------------------------------------------------------
    closed_sets: dict[str, list[tuple[str, set[str]]]] = {
        "months_12": [
            (m, {"noun"})
            for m in [
                "Januar", "Februar", "März", "April", "Mai", "Juni",
                "Juli", "August", "September", "Oktober", "November", "Dezember",
            ]
        ],
        "weekdays_7": [
            (d, {"noun"})
            for d in ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
        ],
        "seasons_4": [(s, {"noun"}) for s in ["Frühling", "Sommer", "Herbst", "Winter"]],
        "numbers_0_to_20": [
            (n, {"num"})
            for n in [
                "null", "eins", "zwei", "drei", "vier", "fünf", "sechs", "sieben", "acht", "neun", "zehn",
                "elf", "zwölf", "dreizehn", "vierzehn", "fünfzehn", "sechzehn", "siebzehn", "achtzehn", "neunzehn", "zwanzig",
            ]
        ],
        "tens_and_100_1000": [
            (n, {"num"})
            for n in ["dreißig", "vierzig", "fünfzig", "sechzig", "siebzig", "achtzig", "neunzig", "hundert", "tausend"]
        ],
        "colors_basic_11": [
            (c, {"adj"})
            for c in ["rot", "blau", "grün", "gelb", "schwarz", "weiß", "grau", "braun", "orange", "rosa", "lila"]
        ],
        "articles_2": [("der", {"article"}), ("ein", {"article"})],
        "core_pronouns": [
            (p, {"pron"})
            for p in ["ich", "du", "er", "sie", "es", "wir", "ihr", "Sie", "man", "sich", "wer", "was", "jemand", "niemand", "etwas", "nichts", "alles"]
        ],
        "core_determiners": [
            ("kein", {"det", "pron"}),
            ("mein", {"det"}),
            ("dein", {"det"}),
            ("sein", {"det"}),
            ("ihr", {"det"}),
            ("unser", {"det"}),
            ("euer", {"det"}),
            ("Ihr", {"det"}),
            ("dieser", {"det", "pron"}),
            ("jeder", {"det", "pron"}),
            ("welcher", {"det", "pron"}),
            ("all", {"det", "pron"}),
            ("alle", {"det", "pron"}),
            ("einige", {"det", "pron"}),
        ],
        "core_prepositions": [
            (p, {"prep"})
            for p in [
                "in", "an", "auf", "mit", "von", "zu", "für", "über", "unter", "vor",
                "nach", "bei", "aus", "um", "durch", "gegen", "ohne", "bis", "seit",
                "während", "wegen", "trotz", "zwischen", "neben", "hinter", "ab", "entlang",
            ]
        ],
        "modal_verbs_6": [
            (v, {"verb"}) for v in ["können", "müssen", "wollen", "sollen", "dürfen", "mögen"]
        ],
    }
    closed_report: dict[str, Any] = {}
    for set_name, items in closed_sets.items():
        present_ok = []
        missing = []
        wrong_pos = []
        for word, expected_pos in items:
            entries = by_lemma.get(word, [])
            if not entries:
                missing.append({"word": word, "zipf": round(zipf_frequency(word.lower(), "de"), 2)})
            elif any(e["pos"] in expected_pos for e in entries):
                matched = [e for e in entries if e["pos"] in expected_pos][0]
                present_ok.append({"word": word, "rank": matched["rank"], "pos": matched["pos"]})
            else:
                wrong_pos.append(
                    {
                        "word": word,
                        "expected_pos": sorted(expected_pos),
                        "actual": [(e["rank"], e["canonical_key"], e["glosses"][0] if e["glosses"] else "") for e in entries],
                    }
                )
        closed_report[set_name] = {
            "total": len(items),
            "present_correct_pos": len(present_ok),
            "missing_count": len(missing),
            "wrong_pos_count": len(wrong_pos),
            "missing": missing,
            "wrong_pos": wrong_pos,
        }
    results["C08_closed_a1_sets"] = closed_report

    # ------------------------------------------------------------------
    # C09: REQ-VOC-06 Independent Goethe A1+A2 Official PDF Overlap
    # ------------------------------------------------------------------
    pdfs = ensure_goethe_pdfs()
    goethe = extract_goethe_baseline(pdfs, wiki_words, wiki_lower)

    def eval_subset(tokens: list[str], target_set: set[str], target_lower: set[str], fold_in: bool) -> dict[str, Any]:
        exact_hits = 0
        ci_hits = 0
        missing_toks = []
        for t in tokens:
            ex, ci = _goethe_match(t, target_set, target_lower, wiki_words, fold_in_feminine=fold_in)
            if ex:
                exact_hits += 1
            else:
                missing_toks.append(t)
            if ci:
                ci_hits += 1
        n = len(tokens)
        return {
            "total": n,
            "exact_hits": exact_hits,
            "exact_pct": round(100.0 * exact_hits / n, 2) if n else 0.0,
            "ci_hits": ci_hits,
            "ci_pct": round(100.0 * ci_hits / n, 2) if n else 0.0,
            "missing_count": len(missing_toks),
            "missing": missing_toks,
        }

    plan_lower = {w.lower() for w in plan_lemmas}
    goethe_eval = {
        "pdf_sha256_verified": {k: GOETHE_PDFS[k]["sha256"] for k in sorted(GOETHE_PDFS)},
        "a1_alpha_core_raw": eval_subset(goethe["a1_alpha"], core_lemmas, core_lower, fold_in=False),
        "a2_alpha_core_raw": eval_subset(goethe["a2_alpha"], core_lemmas, core_lower, fold_in=False),
        "alpha_union_core_raw": eval_subset(goethe["alpha_union"], core_lemmas, core_lower, fold_in=False),
        "full_union_core_raw": eval_subset(goethe["full_union"], core_lemmas, core_lower, fold_in=False),
        "full_union_core_in_folded": eval_subset(goethe["full_union"], core_lemmas, core_lower, fold_in=True),
        "full_union_plan5157_in_folded": eval_subset(goethe["full_union"], plan_lemmas, plan_lower, fold_in=True),
    }

    # Classify drop cause for every missing lemma in full_union_core_in_folded
    part_drop_set = {x["word"] for x in part_dropped_ge35}
    missing_classified = []
    cause_counts: Counter[str] = Counter()
    for t in goethe_eval["full_union_core_in_folded"]["missing"]:
        z = round(zipf_frequency(t.lower(), "de"), 2)
        if ("-" in t or "é" in t) and not vocab_mod._GERMAN_WORD_RE.match(t):
            cause = "hyphen_or_accent_rejected_by_GERMAN_WORD_RE"
        elif t in vocab_mod._BLOCKED_FUNC_CAPITAL_NOUNS:
            cause = "blocked_by_BLOCKED_FUNC_CAPITAL_NOUNS"
        elif t in part_drop_set or (t.islower() and t not in vocab_mod._TRUE_PARTICIPIAL_ADJS and any(
            m.pos == "verb" and (set(m.tags) & {"participle", "past", "preterite", "third-person", "second-person"})
            for m in wiki.resolve_form_of_exact(t, skip_archaic=True)
        )):
            cause = "participial_verb_form_filter"
        elif not [e for e in wiki.lookup_exact(t, include_inflections=False) if vocab_mod._is_valid_learner_entry(e)]:
            raw = wiki.lookup_exact(t, include_inflections=False)
            if any(r.is_archaic or (set(r.all_sense_tags) & (vocab_mod._BAD_ALL_SENSE_TAGS - {"colloquial"})) for r in raw):
                cause = "wiktionary_headtag_or_tag_filter"
            else:
                cause = "wiktionary_missing_or_inflection_only"
        elif t.islower() and t.capitalize() in core_lemmas:
            cause = "case_share_crushed_by_capitalized_twin"
        else:
            cause = "ranked_below_5000_cutoff"
        cause_counts[cause] += 1
        missing_classified.append({"lemma": t, "zipf": z, "cause": cause})
    missing_classified.sort(key=lambda x: (-x["zipf"], x["lemma"]))

    # Also track Goethe lemmas that are PRESENT lexically but semantically hijacked by wrong POS/gender!
    goethe_semantic_hijacks = []
    hijack_checks = [
        ("alle", "adj", "det/pron 'all'"),
        ("ab", "adj", "prep 'from'"),
        ("sieben", "verb", "num 'seven'"),
        ("eins", "adv", "num 'one'"),
        ("null", "adj", "num 'zero'"),
        ("weg", "adj", "adv 'away'"),
        ("modern", "verb", "adj 'modern'"),
        ("erwachsen", "verb", "adj 'adult'"),
        ("Messer", "m", "das Messer 'knife'"),
        ("Post", "m", "die Post 'mail/post office'"),
        ("Stift", "n", "der Stift 'pen/pencil'"),
        ("Service", "n", "der Service 'service'"),
        ("Gehalt", "m", "das Gehalt 'salary'"),
        ("Plastik", "f", "das Plastik 'plastic'"),
        ("Viertel", "n", "das Viertel 'quarter/district' (only 1/4-liter gloss)"),
        ("Klub", "m", "der Klub 'club' (only Austrian parliament gloss)"),
    ]
    for w, bad_marker, expected in hijack_checks:
        if w in by_lemma:
            e = by_lemma[w][0]
            if e["pos"] == bad_marker or e["disambiguator"] == bad_marker:
                goethe_semantic_hijacks.append(
                    {
                        "lemma": w,
                        "rank": e["rank"],
                        "actual_ckey": e["canonical_key"],
                        "actual_gloss0": e["glosses"][0] if e["glosses"] else "",
                        "expected_goethe": expected,
                    }
                )

    goethe_eval["missing_drop_cause_counts"] = dict(cause_counts.most_common())
    goethe_eval["missing_classified_all"] = missing_classified
    goethe_eval["present_but_semantically_hijacked_count"] = len(goethe_semantic_hijacks)
    goethe_eval["present_but_semantically_hijacked"] = goethe_semantic_hijacks
    # Trim verbose raw missing arrays from summary (keep missing_classified_all)
    for k in ["a1_alpha_core_raw", "a2_alpha_core_raw", "alpha_union_core_raw", "full_union_core_raw", "full_union_core_in_folded", "full_union_plan5157_in_folded"]:
        goethe_eval[k].pop("missing", None)
    results["C09_goethe_a1_a2_overlap"] = goethe_eval

    # ------------------------------------------------------------------
    # C10: REQ-VOC-07 Dominant-sense POS, multi-gender, by_slot ties, strong/weak verbs
    # ------------------------------------------------------------------
    pos_hijack_targets = [
        ("mehr", "adv/det 'more'"),
        ("alle", "det/pron 'all'"),
        ("ab", "prep 'from, starting at'"),
        ("gerade", "adv 'just, right now'"),
        ("eigentlich", "adv 'actually'"),
        ("gar", "adv 'at all'"),
        ("hin", "adv 'there, thither'"),
        ("eben", "adv/particle 'just, simply'"),
        ("endlich", "adv 'finally'"),
        ("genug", "adv/det/pron 'enough'"),
        ("ziemlich", "adv 'quite, pretty'"),
        ("sieben", "num 'seven'"),
        ("weg", "adv 'away, gone'"),
        ("unbedingt", "adv 'absolutely'"),
        ("eins", "num 'one'"),
        ("modern", "adj 'modern'"),
        ("bloß", "adv 'only, merely'"),
        ("einig", "pron 'some' (einige folded in)"),
        ("gemäß", "prep 'according to'"),
        ("lauter", "det/adv 'nothing but' / comp. of laut"),
        ("bezüglich", "prep 'regarding'"),
        ("null", "num 'zero'"),
        ("letztendlich", "adv 'ultimately'"),
        ("erwachsen", "adj 'adult, grown-up'"),
        ("bescheiden", "adj 'modest, humble'"),
        ("inmitten", "prep 'amid'"),
        ("bar", "adv 'in cash'"),
    ]
    pos_hijacks = []
    for w, expected in pos_hijack_targets:
        if w in by_lemma:
            e = by_lemma[w][0]
            apkg_row = apkg_by_ckey.get(e["canonical_key"], {})
            pos_hijacks.append(
                {
                    "rank": e["rank"],
                    "canonical_key": e["canonical_key"],
                    "lex_gloss0": e["glosses"][0] if e["glosses"] else "",
                    "apkg_def": strip_html(apkg_row.get("Definition", "")),
                    "expected": expected,
                }
            )

    # Check _PREFERRED_POS_OVERRIDE silent failures
    override_failures = []
    for w, want_pos in sorted(vocab_mod._PREFERRED_POS_OVERRIDE.items()):
        entries = by_lemma.get(w, [])
        if not entries:
            override_failures.append({"word": w, "wanted_pos": want_pos, "actual": "MISSING_FROM_TOP_5000"})
        elif not any(e["pos"] == want_pos for e in entries):
            override_failures.append(
                {
                    "word": w,
                    "wanted_pos": want_pos,
                    "actual": [(e["rank"], e["canonical_key"]) for e in entries],
                }
            )

    # Check by_slot exact score ties AND deduped.sort ties in lexicon_5000.json (non-deterministic SQLite order!)
    by_slot_ties = []
    deduped_sort_ties = []
    multi_entry_same_slot_verbs = []
    for e in lex:
        raw = wiki.lookup_exact(e["lemma"], include_inflections=False)
        valid = [r for r in raw if vocab_mod._is_valid_learner_entry(r)]
        # Match vocab.py:673-698 name->noun normalization for _ALLOWED_NAMES
        norm_valid = []
        for r in valid:
            if r.pos == "name" and r.word in vocab_mod._ALLOWED_NAMES:
                m = dict(r.morph)
                if "gender" not in m:
                    m["gender"] = "f" if ("feminine" in r.sense_tags or r.word == "Schweiz") else ("m" if "masculine" in r.sense_tags else "n")
                    m.setdefault("uncountable", True)
                norm_valid.append(
                    type(r)(
                        word=r.word, pos="noun", etymology_text=r.etymology_text,
                        etymology_templates=r.etymology_templates, glosses=r.glosses, ipa=r.ipa,
                        is_archaic=r.is_archaic, is_inflection_only=r.is_inflection_only,
                        morph=m, sense_tags=r.sense_tags, all_sense_tags=r.all_sense_tags,
                        head_expansion=r.head_expansion,
                    )
                )
            else:
                norm_valid.append(r)

        same_slot = [r for r in norm_valid if r.pos == e["pos"] and r.disambiguator == e["disambiguator"]]
        if len(same_slot) >= 2:
            scores = [len(r.glosses) + (2 if r.etymology_text else 0) + len(r.morph) for r in same_slot]
            mx = max(scores)
            if scores.count(mx) >= 2:
                by_slot_ties.append(
                    {
                        "rank": e["rank"],
                        "canonical_key": e["canonical_key"],
                        "tied_score": mx,
                        "candidates_gloss0": [r.glosses[0] if r.glosses else "" for r in same_slot],
                    }
                )
            if e["pos"] == "verb":
                prets = [r.morph.get("preterite", "") for r in same_slot]
                distinct_nonempty_prets = {p for p in prets if p}
                multi_entry_same_slot_verbs.append(
                    {
                        "rank": e["rank"],
                        "canonical_key": e["canonical_key"],
                        "candidate_count": len(same_slot),
                        "has_strong_weak_preterite_split": len(distinct_nonempty_prets) >= 2,
                        "candidates_pret": prets,
                        "candidates_gloss0": [r.glosses[0] if r.glosses else "" for r in same_slot],
                    }
                )

        # Check deduped.sort top-key ties (vocab.py:759-768) for single-winner words
        w = e["lemma"]
        if (
            w not in vocab_mod._DUAL_POS_LOWER
            and w not in vocab_mod._DUAL_SEP_VERBS
            and w not in vocab_mod._MULTI_GENDER_NOUNS
            and w not in vocab_mod._PREFERRED_POS_OVERRIDE
        ):
            by_slot_map = {}
            for r in norm_valid:
                sl = (r.pos, r.disambiguator)
                prev = by_slot_map.get(sl)
                if prev is None:
                    by_slot_map[sl] = r
                else:
                    if (len(r.glosses) + (2 if r.etymology_text else 0) + len(r.morph)) > (
                        len(prev.glosses) + (2 if prev.etymology_text else 0) + len(prev.morph)
                    ):
                        by_slot_map[sl] = r
            deduped = list(by_slot_map.values())
            if len(deduped) >= 2:
                pref_g = vocab_mod._PREFERRED_NOUN_GENDER.get(w)
                keys = [
                    (
                        vocab_mod._POS_PRIORITY.get(r.pos, 99),
                        0 if (pref_g and r.pos == "noun" and r.gender == pref_g) else 1,
                        1 if r.morph.get("uncountable") else 0,
                        1 if (set(r.all_sense_tags) & {"literary", "dated", "formal"}) else 0,
                        -len(r.glosses),
                        0 if r.etymology_text else 1,
                    )
                    for r in deduped
                ]
                mn = min(keys)
                if keys.count(mn) >= 2:
                    deduped_sort_ties.append(
                        {
                            "rank": e["rank"],
                            "canonical_key": e["canonical_key"],
                            "tied_slots": [f"{r.pos}|{r.disambiguator}" for r, k in zip(deduped, keys) if k == mn],
                        }
                    )

    # Multi-gender & same-slot specific homograph defects
    homograph_targets = [
        "Post", "Messer", "Stift", "Bord", "Militär", "Golf", "Service", "Plastik",
        "Gehalt", "Böse", "Erbe", "Single", "Wehr", "Match", "Treffen", "Weiche",
        "Star", "Flucht", "Bande", "Zins", "Watt", "Französisch", "Grüne", "Bank",
        "Kater", "Klub", "Viertel", "entlang", "Mittelalter", "drauf", "ausführen",
        "Steuer", "Schild", "Band", "See", "Moment", "hängen", "wenden", "senden",
        "schaffen", "bewegen", "wiegen", "laden",
    ]
    homograph_audit = []
    for w in homograph_targets:
        for e in by_lemma.get(w, []):
            apkg_row = apkg_by_ckey.get(e["canonical_key"], {})
            homograph_audit.append(
                {
                    "rank": e["rank"],
                    "canonical_key": e["canonical_key"],
                    "lex_gloss0": e["glosses"][0] if e["glosses"] else "",
                    "apkg_def": strip_html(apkg_row.get("Definition", "")),
                }
            )
    # Also check Added Root abhängen
    if "abhängen|verb|sep" in plan_by_ckey:
        p = plan_by_ckey["abhängen|verb|sep"]
        apkg_row = apkg_by_ckey.get("abhängen|verb|sep", {})
        homograph_audit.append(
            {
                "rank": f"Added@{p['position']}",
                "canonical_key": p["canonical_key"],
                "lex_gloss0": p["glosses"][0] if p["glosses"] else "",
                "apkg_def": strip_html(apkg_row.get("Definition", "")),
            }
        )

    strong_weak_split_verbs = [x for x in multi_entry_same_slot_verbs if x["has_strong_weak_preterite_split"]]
    results["C10_dominant_sense_pos_homographs"] = {
        "pos_hijacks_count": len(pos_hijacks),
        "pos_hijacks": pos_hijacks,
        "preferred_pos_override_failures_count": len(override_failures),
        "preferred_pos_override_failures": override_failures,
        "by_slot_score_ties_count": len(by_slot_ties),
        "by_slot_score_ties": by_slot_ties,
        "deduped_sort_ties_count": len(deduped_sort_ties),
        "deduped_sort_ties": deduped_sort_ties,
        "multi_entry_same_slot_verbs_count": len(multi_entry_same_slot_verbs),
        "strong_weak_preterite_split_verbs_count": len(strong_weak_split_verbs),
        "strong_weak_preterite_split_verbs": strong_weak_split_verbs,
        "multi_entry_same_slot_verbs": multi_entry_same_slot_verbs,
        "homograph_audit": homograph_audit,
    }

    # ------------------------------------------------------------------
    # C11: REQ-VOC-08 & REQ-VOC-09 Profanity, vulgarities, slang & clinical/historical headwords
    # ------------------------------------------------------------------
    vulgar_gloss_re = re.compile(
        r"\b(?:fuck(?:ing|ed|er)?|shit(?:ty)?|bullshit|crap|dick(?:head)?|"
        r"cunt|pussy|whore|slut|bitch|bastard|asshole|arsehole|turd|fellate|fellatio|"
        r"oral sex|cunnilingus|penis|scrotum|testicle|vulva|vagina|salacious|"
        r"orgasm|erection|sod|damn|poop|defecate|cocaine|weed|stoned|"
        r"hammered|Nazischwein|woman,\s*broad|slammer|prostitution|allochthonous|"
        r"dope\s*\(narcotic|dope,\s*rad|most often derogatory)\b",
        re.I,
    )
    cock_re = re.compile(r"\bcock\b", re.I)
    horny_re = re.compile(r"\bhorny\b", re.I)
    prick_vulgar_re = re.compile(r"\bprick\b", re.I)
    prick_benign_re = re.compile(r"\b(?:sting|poke|stab|thorn|needle|pin|ears|prick up)\b", re.I)

    def find_vulgar_matches(text: str, *, lemma: str = "") -> list[str]:
        m = {x.lower() for x in vulgar_gloss_re.findall(text)}
        if cock_re.search(text) and "rooster" not in text.lower():
            m.add("cock")
        if horny_re.search(text) and "horny plate" not in text.lower():
            m.add("horny")
        if prick_vulgar_re.search(text) and not prick_benign_re.search(text):
            m.add("prick")
        if re.search(r"\bvulgar\b", text, re.I):
            m.add("vulgar-label")
        if lemma in {"Samen", "Stuhl", "Cannabis"}:
            return []
        # Exclude architectural "erection" (building/setup) on Aufstellung/Errichtung
        if lemma in {"Aufstellung", "Errichtung"}:
            m.discard("erection")
        return sorted(m)

    lex_vulgar_gloss_hits = []
    for e in lex:
        hits = []
        for idx, g in enumerate(e["glosses"]):
            m = find_vulgar_matches(g, lemma=e["lemma"])
            if m:
                hits.append({"gloss_idx": idx, "matches": m, "gloss": g})
        if hits:
            apkg_row = apkg_by_ckey.get(e["canonical_key"], {})
            lex_vulgar_gloss_hits.append(
                {
                    "rank": e["rank"],
                    "canonical_key": e["canonical_key"],
                    "gloss_hits": hits,
                    "apkg_def": strip_html(apkg_row.get("Definition", "")),
                    "apkg_ex_en": strip_html(apkg_row.get("ExampleEN", "")),
                }
            )
    added_vulgar_gloss_hits = []
    for p in plan:
        if p["origin"] != "added_missing":
            continue
        hits = []
        for idx, g in enumerate(p.get("glosses", [])):
            m = find_vulgar_matches(g, lemma=p["lemma"])
            if m:
                hits.append({"gloss_idx": idx, "matches": m, "gloss": g})
        if hits:
            apkg_row = apkg_by_ckey.get(p["canonical_key"], {})
            added_vulgar_gloss_hits.append(
                {
                    "plan_pos": p["position"],
                    "canonical_key": p["canonical_key"],
                    "gloss_hits": hits,
                    "apkg_def": strip_html(apkg_row.get("Definition", "")),
                    "apkg_ex_en": strip_html(apkg_row.get("ExampleEN", "")),
                }
            )

    apkg_vulgar_hits = []
    apkg_pg_example_hits = []
    for n in apkg_notes:
        ckey = n["CanonicalKey"]
        lem = ckey.split("|")[0]
        def_txt = strip_html(n.get("Definition", ""))
        ex_en = strip_html(n.get("ExampleEN", ""))
        ex_de = strip_html(n.get("ExampleDE", ""))
        m_def = find_vulgar_matches(def_txt, lemma=lem)
        m_ex = find_vulgar_matches(ex_en, lemma=lem)
        if m_def or m_ex:
            apkg_vulgar_hits.append(
                {
                    "canonical_key": ckey,
                    "word": strip_html(n.get("Word", "")),
                    "def": def_txt,
                    "ex_de": ex_de,
                    "ex_en": ex_en,
                    "def_matches": m_def,
                    "ex_en_matches": m_ex,
                }
            )
        if re.search(r"\b(?:having sex|attempted to rape)\b", ex_en, re.I):
            apkg_pg_example_hits.append(
                {
                    "canonical_key": ckey,
                    "word": strip_html(n.get("Word", "")),
                    "def": def_txt,
                    "ex_de": ex_de,
                    "ex_en": ex_en,
                }
            )

    # Crude slang headwords & REQ-VOC-09 clinical/historical/news review set
    slang_headwords = ["geil", "krass", "Knast", "Bernd", "blöd", "doof", "sexy", "festen", "ma", "Maul", "Weib"]
    slang_review = []
    for w in slang_headwords:
        entries = by_lemma.get(w, []) or [p for p in plan if p["lemma"] == w]
        for e in entries:
            apkg_row = apkg_by_ckey.get(e["canonical_key"], {})
            slang_review.append(
                {
                    "rank_or_pos": e.get("rank", f"Added@{e.get('position')}"),
                    "canonical_key": e["canonical_key"],
                    "lex_glosses": e.get("glosses", [])[:3],
                    "apkg_def": strip_html(apkg_row.get("Definition", "")),
                    "apkg_ex_de": strip_html(apkg_row.get("ExampleDE", "")),
                    "apkg_ex_en": strip_html(apkg_row.get("ExampleEN", "")),
                }
            )

    voc09_headwords = [
        "Sex", "sexuell", "Vergewaltigung", "vergewaltigen", "Selbstmord", "Holocaust",
        "Nazi", "Führer", "Heil", "Samen", "Brust", "Geschlecht", "Cannabis",
        "Mord", "Mörder", "Tötung", "umbringen", "Terror", "Terrorist", "Terrorismus",
        "Rassismus", "Rasse", "Leiche", "Glied",
    ]
    voc09_review = []
    for w in voc09_headwords:
        entries = by_lemma.get(w, []) or [p for p in plan if p["lemma"] == w]
        for e in entries:
            apkg_row = apkg_by_ckey.get(e["canonical_key"], {})
            voc09_review.append(
                {
                    "rank_or_pos": e.get("rank", f"Added@{e.get('position')}"),
                    "canonical_key": e["canonical_key"],
                    "lex_glosses": e.get("glosses", [])[:3],
                    "apkg_def": strip_html(apkg_row.get("Definition", "")),
                    "apkg_ex_de": strip_html(apkg_row.get("ExampleDE", "")),
                    "apkg_ex_en": strip_html(apkg_row.get("ExampleEN", "")),
                }
            )

    results["C11_profanity_slang_clinical"] = {
        "apkg_vulgar_or_profane_hits_count": len(apkg_vulgar_hits),
        "apkg_vulgar_or_profane_hits": apkg_vulgar_hits,
        "apkg_non_pg_example_hits_count": len(apkg_pg_example_hits),
        "apkg_non_pg_example_hits": apkg_pg_example_hits,
        "lexicon_vulgar_gloss_hits_count": len(lex_vulgar_gloss_hits),
        "lexicon_vulgar_gloss_hits": lex_vulgar_gloss_hits,
        "added_root_vulgar_gloss_hits_count": len(added_vulgar_gloss_hits),
        "added_root_vulgar_gloss_hits": added_vulgar_gloss_hits,
        "slang_headwords_review": slang_review,
        "voc09_sensitive_headwords_review": voc09_review,
    }

    # ------------------------------------------------------------------
    # C12: REQ-CODE-01 vocab.py structural/code checks
    # ------------------------------------------------------------------
    untestable_in_lex_with_make_prod_true = [
        {"rank": e["rank"], "canonical_key": e["canonical_key"], "make_prod": e.get("make_prod")}
        for e in lex
        if (
            (e["lemma"] in vocab_mod.UNTESTABLE_PROD_WORDS and e["pos"] != "noun")
            or e["canonical_key"] == "Ach|noun|n"
        )
        and e.get("make_prod", True)
    ]
    hyphen_or_accent_goethe = [
        t for t in goethe["full_union"]
        if ("-" in t or "é" in t) and t not in GOETHE_STEM_MAP and not vocab_mod._GERMAN_WORD_RE.match(t)
    ]
    results["C12_code_quality"] = {
        "untestable_prod_words_with_make_prod_true": untestable_in_lex_with_make_prod_true,
        "untestable_prod_words_total_defined": len(vocab_mod.UNTESTABLE_PROD_WORDS),
        "untestable_prod_words_triggered_count": len(make_prod_false),
        "hyphen_or_accent_goethe_lemmas_rejected_by_GERMAN_WORD_RE": sorted(hyphen_or_accent_goethe),
        "mal_blocked_in_BLOCKED_FUNC_CAPITAL_NOUNS": "Mal" in vocab_mod._BLOCKED_FUNC_CAPITAL_NOUNS,
        "ihr_cap_blocked_by_line_659": not any(
            vocab_mod._is_valid_learner_entry(r) for r in wiki.lookup_exact("Ihr", include_inflections=False)
        ),
    }

    wiki.close()
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Deterministic Ticket #8 vocabulary audit.")
    parser.add_argument("--json", action="store_true", help="Print full JSON report to stdout.")
    parser.add_argument("--write-json", type=Path, default=None, help="Write JSON report to a gitignored path.")
    args = parser.parse_args()

    res = run_all_checks()
    if args.write_json is not None:
        args.write_json.parent.mkdir(parents=True, exist_ok=True)
        args.write_json.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return

    # Concise human-readable summary
    c1 = res["C01_core_count_parity"]
    print(f"=== C01 Core Count & Parity (REQ-VOC-01) ===")
    print(f"  lexicon={c1['lexicon_count']} (unique_keys={c1['unique_canonical_keys']}, contiguous={c1['ranks_contiguous_1_to_5000']})")
    print(f"  plan={c1['plan_total']} (core={c1['plan_core_count']}, added={c1['plan_added_roots_count']}, diff={c1['lexicon_vs_plan_core_symdiff']})")
    print(f"  apkg={c1['apkg_notes_count']} notes / {c1['apkg_cards_total']} cards (diff={c1['plan_vs_apkg_symdiff']})")
    print(f"  missing_multi_gender={c1['configured_multi_gender_with_lt2_entries']} | missing_dual_sep={c1['configured_dual_sep_with_lt2_entries']}")

    c2 = res["C02_proper_regional_swiss"]
    print(f"\n=== C02 Proper Names, Brands, Demonyms, Swiss ss, Regional (REQ-VOC-02/04) ===")
    print(f"  _ALLOWED_NAMES in lex={c2['allowed_names_in_lex_count']} | brands={c2['brands_in_lex_count']} | allcaps={c2['allcaps_acronyms_count']}")
    print(f"  Swiss ss duplicates={c2['swiss_ss_duplicates_count']} ({[x['canonical_key'] for x in c2['swiss_ss_duplicates']]})")
    print(f"  city_demonyms={c2['city_demonyms_count']} | other_demonyms={c2['other_demonyms_count']}")
    print(f"  regional/nonstandard audited={len(c2['regional_and_nonstandard_leaks'])} | added_root_regional={len(c2['added_root_regional_or_derogatory'])}")

    c3 = res["C03_proper_name_homographs"]
    print(f"\n=== C03 Proper-Name Homographs (REQ-VOC-03) ===")
    print(f"  total non-allowed name collisions={c3['total_non_allowed_name_collisions']} | severe={c3['severe_proper_name_homographs_count']}")

    c4 = res["C04_pass1_inflection_hijacks"]
    print(f"\n=== C04 Pass 1 Inflection Hijacks (REQ-VOC-02/03) ===")
    print(f"  adj -en -> verb: {c4['adj_en_verb_obscure_hijacks_count']} obscure hijacks ({c4['adj_en_verb_all_collisions_count']} total surface collisions)")
    print(f"  noun plural -> noun: {c4['noun_plural_obscure_all_count']} obscure hijacks ({c4['noun_plural_obscure_non_fem_count']} non-fem; {c4['noun_plural_all_collisions_count']} total surface collisions)")
    print(f"  pure inflections={c4['pure_inflection_leaks_count']} | fem adjectival nouns={c4['fem_adjectival_nouns_count']} (with masc twin={len(c4['fem_adjectival_nouns_with_masc_twin'])})")

    c5 = res["C05_pass3_asymmetric_p_other"]
    print(f"\n=== C05 Pass 3 Asymmetric p_other & Zero-Leipzig Resurrection (REQ-VOC-03/CODE-01) ===")
    print(f"  zero corrected_prob={c5['zero_corrected_prob_count']} ({[x['canonical_key'] for x in c5['zero_corrected_prob_entries']]})")
    print(f"  asymmetric p_other raw>=2: {c5['asymmetric_p_other_raw_ratio_ge2_count']} | raw>=10: {c5['asymmetric_p_other_raw_ratio_ge10_count']} | folded>=2: {c5['asymmetric_p_other_folded_ratio_ge2_count']}")
    print(f"  Pass 1 multi-target case-insensitive Zipf proofs: {[(x['inflected_token'], x['stolen_target'], x['vocab_py_932_share_pct']) for x in c5['pass1_multitarget_zipf_split_proof']]}")

    c6 = res["C06_pass2_sentence_initial"]
    print(f"\n=== C06 Pass 2 Sentence-Initial & Lowercase Crushing (REQ-VOC-03/CODE-01) ===")
    print(f"  sentence-initial leaks={c6['sentence_initial_leaks_count']} | evicted lowercase genuine={c6['evicted_lowercase_genuine_casualties_count']} (all zipf>=4.0={c6['evicted_lowercase_zipf_ge4_all_count']})")
    print(f"  nein/hallo={c6['nein_and_hallo_stats']}")

    c7 = res["C07_filter_drops"]
    print(f"\n=== C07 Filter Drops (REQ-VOC-05/06/CODE-01) ===")
    print(f"  participial filter dropped (zipf>=3.5)={c7['participial_filter_dropped_zipf_ge35_count']} (non-participial finite-verb-only kills={c7['finite_verb_only_non_participial_kills_count']})")
    print(f"  weiß={c7['weiss_check']} | schlicht={c7['schlicht_check']} | gerecht={c7['gerecht_check']}")

    c8 = res["C08_closed_a1_sets"]
    print(f"\n=== C08 Closed A1 Sets (REQ-VOC-05) ===")
    for k, v in c8.items():
        print(f"  {k:20s}: ok={v['present_correct_pos']}/{v['total']} missing={v['missing_count']} wrong_pos={v['wrong_pos_count']}")

    c9 = res["C09_goethe_a1_a2_overlap"]
    print(f"\n=== C09 Goethe A1+A2 Overlap (REQ-VOC-06, >=95% target) ===")
    for k in ["a1_alpha_core_raw", "a2_alpha_core_raw", "alpha_union_core_raw", "full_union_core_raw", "full_union_core_in_folded", "full_union_plan5157_in_folded"]:
        v = c9[k]
        print(f"  {k:32s}: {v['exact_hits']}/{v['total']} = {v['exact_pct']}% (CI: {v['ci_pct']}%, missing={v['missing_count']})")
    print(f"  drop causes={c9['missing_drop_cause_counts']}")
    print(f"  present_but_semantically_hijacked={c9['present_but_semantically_hijacked_count']}")

    c10 = res["C10_dominant_sense_pos_homographs"]
    print(f"\n=== C10 Dominant-Sense POS & Homographs (REQ-VOC-07) ===")
    print(f"  pos_hijacks={c10['pos_hijacks_count']} | override_failures={c10['preferred_pos_override_failures_count']}")
    print(f"  by_slot_ties={c10['by_slot_score_ties_count']} | deduped_sort_ties={c10['deduped_sort_ties_count']} | multi_entry_verbs={c10['multi_entry_same_slot_verbs_count']} (strong/weak splits={c10['strong_weak_preterite_split_verbs_count']})")

    c11 = res["C11_profanity_slang_clinical"]
    print(f"\n=== C11 Profanity, Vulgarities, Slang & Clinical (REQ-VOC-08/09) ===")
    print(f"  apkg vulgar/profane={c11['apkg_vulgar_or_profane_hits_count']} | apkg non-PG examples={c11['apkg_non_pg_example_hits_count']} | lexicon gloss hits={c11['lexicon_vulgar_gloss_hits_count']} | added_root gloss hits={c11['added_root_vulgar_gloss_hits_count']}")

    c12 = res["C12_code_quality"]
    print(f"\n=== C12 Code Quality (REQ-CODE-01) ===")
    print(f"  untestable_prod_with_make_prod_true={c12['untestable_prod_words_with_make_prod_true']}")
    print(f"  hyphen_or_accent_goethe={c12['hyphen_or_accent_goethe_lemmas_rejected_by_GERMAN_WORD_RE']}")
    print(f"  Mal blocked={c12['mal_blocked_in_BLOCKED_FUNC_CAPITAL_NOUNS']} | Ihr blocked={c12['ihr_cap_blocked_by_line_659']}")


if __name__ == "__main__":
    main()
