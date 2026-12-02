#!/usr/bin/env python3
"""Deterministic read-only audit script for Wayfinder Ticket #7.

Audits documentation split, audience boundaries, code-to-doc parity,
.apkg/chart/screenshot parity, Markdown/SVG rendering, canonical URLs,
upstream attributions, public git history, and clean-room separation
against REQ-DOC-01..04, REQ-LIC-05..07, REQ-CODE-02, REQ-CODE-03, and
REQ-CODE-05.

Strictly read-only on the repository, data directory, and ../tainted/.
Verified by 3 independent agents per REQ-AUD-05.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import html
import json
import re
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[3]
DATA_DIR = REPO / "data"
if not (DATA_DIR / "german-5000-roots-first.apkg").exists():
    alt = REPO.parent / "repo" / "data"
    if alt.exists():
        DATA_DIR = alt

TAINTED_DIR = REPO.parent / "tainted"

APKG_PATH = DATA_DIR / "german-5000-roots-first.apkg"
PLAN_PATH = DATA_DIR / "plan_5000.json"
CACHE_DB_PATH = DATA_DIR / "clean_content_cache.db"

BINARY_EXTS = {".png", ".jpg", ".gif", ".mp3", ".wav", ".onnx", ".apkg", ".gz", ".db"}


def _git_lines(args: list[str]) -> list[str]:
    proc = subprocess.run(
        ["git", "-C", str(REPO), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return [line for line in proc.stdout.splitlines() if line]


def _git_show(spec: str) -> str | None:
    proc = subprocess.run(
        ["git", "-C", str(REPO), "show", spec],
        capture_output=True,
        text=True,
    )
    return proc.stdout if proc.returncode == 0 else None


def _strip_html(text: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", text or "")).strip()


def _norm_text(text: str) -> str:
    s = _strip_html(text).lower()
    s = re.sub(r"[^\wäöüß]+", " ", s, flags=re.UNICODE)
    return re.sub(r"\s+", " ", s).strip()


def _load_apkg_db(apkg_path: Path, td: Path) -> tuple[sqlite3.Connection, dict[str, Any], dict[str, Any]]:
    with zipfile.ZipFile(apkg_path) as zf:
        zf.extract("collection.anki2", td)
    con = sqlite3.connect(f"file:{td / 'collection.anki2'}?mode=ro", uri=True)
    decks_json, models_json = con.execute("SELECT decks, models FROM col").fetchone()
    return con, json.loads(decks_json), json.loads(models_json)


def _ast_const_value(src: str, name: str) -> Any:
    """Safely extract a top-level literal/set/dict constant from Python source via AST."""
    tree = ast.parse(src)
    for node in tree.body:
        val = None
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and tgt.id == name:
                    val = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == name:
            val = node.value
        if val is not None:
            if isinstance(val, ast.Call) and isinstance(val.func, ast.Name) and val.func.id in {"frozenset", "set", "tuple", "list"} and val.args:
                val = val.args[0]
            try:
                return ast.literal_eval(val)
            except Exception:
                if isinstance(val, (ast.Set, ast.List, ast.Tuple)):
                    return [ast.unparse(e) for e in val.elts]
                if isinstance(val, ast.Dict):
                    return {ast.unparse(k): ast.unparse(v) for k, v in zip(val.keys, val.values) if k is not None}
    return None


# ---------------------------------------------------------------------------
# C01: Canonical repo URLs (REQ-LIC-06)
# ---------------------------------------------------------------------------
def check_c01_stale_urls(con: sqlite3.Connection, decks: dict[str, Any], models: dict[str, Any]) -> dict[str, Any]:
    stale_slug = "wblakecaldwell/" + "anki-german"
    stale_re = re.compile(re.escape(stale_slug) + r"(?![-/]roots-first)\b")
    tracked_hits: list[dict[str, Any]] = []
    meta_spec_hits: list[dict[str, Any]] = []

    for rel in _git_lines(["ls-files"]):
        if rel.startswith("docs/audit/"):
            continue
        p = REPO / rel
        if not p.is_file() or p.suffix.lower() in BINARY_EXTS:
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for m in stale_re.finditer(line):
                rec = {"file": rel, "line": lineno, "col": m.start() + 1, "text": line.strip()}
                if rel == "docs/REQUIREMENTS.md" and "REQ-LIC-06" in line:
                    meta_spec_hits.append(rec)
                else:
                    tracked_hits.append(rec)

    apkg_deck_hits: list[dict[str, Any]] = []
    for d in decks.values():
        desc = d.get("desc", "") or ""
        matches = stale_re.findall(desc)
        if matches:
            apkg_deck_hits.append({"deck": d.get("name"), "count": len(matches)})

    apkg_model_hits: list[dict[str, Any]] = []
    for m in models.values():
        for tmpl in m.get("tmpls", []):
            for key in ("qfmt", "afmt"):
                matches = stale_re.findall(tmpl.get(key, "") or "")
                if matches:
                    apkg_model_hits.append({"model": m.get("name"), "tmpl": tmpl.get("name"), "field": key, "count": len(matches)})

    apkg_note_hits = sum(1 for (flds,) in con.execute("SELECT flds FROM notes") if stale_re.search(flds))

    return {
        "tracked_stale_hits": tracked_hits,
        "tracked_stale_count": len(tracked_hits),
        "meta_spec_citations": meta_spec_hits,
        "apkg_deck_desc_hits": apkg_deck_hits,
        "apkg_deck_desc_total_links": sum(x["count"] for x in apkg_deck_hits),
        "apkg_model_hits": apkg_model_hits,
        "apkg_note_hits": apkg_note_hits,
    }


# ---------------------------------------------------------------------------
# C02: Upstream attributions & license disclosures (REQ-LIC-05, REQ-LIC-02)
# ---------------------------------------------------------------------------
def check_c02_attributions(decks: dict[str, Any], models: dict[str, Any]) -> dict[str, Any]:
    required_sources = {
        "Wiktionary/Kaikki": re.compile(r"wiktionary|kaikki", re.I),
        "wordfreq": re.compile(r"\bwordfreq\b", re.I),
        "SUBTLEX-DE": re.compile(r"subtlex-de", re.I),
        "OpenSubtitles": re.compile(r"opensubtitles", re.I),
        "Google Books Ngrams": re.compile(r"google books ngrams?", re.I),
        "Leipzig": re.compile(r"leipzig", re.I),
        "Qwen3-TTS": re.compile(r"qwen3-tts", re.I),
        "Gemma 4": re.compile(r"gemma[- ]?4", re.I),
    }

    license_txt = (REPO / "LICENSE.md").read_text(encoding="utf-8")
    notice_txt = (REPO / "NOTICE.md").read_text(encoding="utf-8")
    attrib_txt = (REPO / "ATTRIBUTION.md").read_text(encoding="utf-8")
    uv_lock_txt = (REPO / "uv.lock").read_text(encoding="utf-8")

    deck_descs = "\n".join(d.get("desc", "") or "" for d in decks.values())
    card_footers: list[str] = []
    for m in models.values():
        for tmpl in m.get("tmpls", []):
            afmt = tmpl.get("afmt", "") or ""
            fm = re.search(r'<div class="source-line[^"]*">(.+?)</div>', afmt, re.S)
            if fm:
                card_footers.append(_strip_html(fm.group(1)))
    footer_joined = "\n".join(card_footers)

    targets = {
        "LICENSE.md": license_txt,
        "NOTICE.md": notice_txt,
        "ATTRIBUTION.md": attrib_txt,
        "apkg_deck_desc": deck_descs,
        "apkg_card_footers": footer_joined,
    }

    matrix: dict[str, dict[str, bool]] = {}
    missing_by_target: dict[str, list[str]] = {}
    for tname, ttext in targets.items():
        row = {sname: bool(pat.search(ttext)) for sname, pat in required_sources.items()}
        matrix[tname] = row
        missing_by_target[tname] = [s for s, ok in row.items() if not ok]

    tqdm_in_lock = bool(re.search(r'name\s*=\s*"tqdm"', uv_lock_txt))
    tqdm_in_license = bool(re.search(r"\btqdm\b", license_txt))
    deck_dir_in_license = bool(re.search(r"\bdeck/", license_txt))
    twitter_clause = "and does not contain any content from after Twitter's sale."
    twitter_clause_in_notice = twitter_clause in notice_txt
    gbooks_link_in_deck_desc = "books.google.com/ngrams" in deck_descs

    return {
        "matrix": matrix,
        "missing_by_target": missing_by_target,
        "card_footer_samples": sorted(set(card_footers)),
        "tqdm_in_uv_lock": tqdm_in_lock,
        "tqdm_disclosed_in_license_md": tqdm_in_license,
        "deck_yaml_scope_in_license_md": deck_dir_in_license,
        "wordfreq_github_twitter_post_sale_clause_in_notice_md": twitter_clause_in_notice,
        "wordfreq_notice_note": "Matches PyPI wordfreq==3.1.1 METADATA verbatim; upstream GitHub rspeer/wordfreq NOTICE.md appends the post-sale Twitter clause.",
        "google_books_ngrams_hyperlinked_in_apkg_deck_desc": gbooks_link_in_deck_desc,
    }


# ---------------------------------------------------------------------------
# C03: Markdown tables, relative links, & anchors (REQ-DOC-04)
# ---------------------------------------------------------------------------
def _gfm_slug(heading: str) -> str:
    h = re.sub(r"`([^`]*)`", r"\1", heading)
    h = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", h)
    h = re.sub(r"[*_~]", "", h)
    h = h.strip().lower()
    h = re.sub(r"[^\w\s\-äöüß]", "", h, flags=re.UNICODE)
    h = h.replace(" ", "-")
    return h


def _split_gfm_table_row(line: str) -> list[str]:
    """Split a GFM table row on unescaped pipes (even inside backticks, per GFM spec)."""
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not (len(s) >= 2 and s[-2] == "\\" and (len(s) < 3 or s[-3] != "\\")):
        s = s[:-1]
    cells: list[str] = []
    buf: list[str] = []
    i = 0
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s) and s[i + 1] == "|":
            buf.append("|")
            i += 2
        elif s[i] == "|":
            cells.append("".join(buf))
            buf = []
            i += 1
        else:
            buf.append(s[i])
            i += 1
    cells.append("".join(buf))
    return cells


def check_c03_markdown_rendering() -> dict[str, Any]:
    md_files = [rel for rel in _git_lines(["ls-files"]) if rel.endswith(".md") and not rel.startswith("docs/audit/")]
    anchors_by_file: dict[str, set[str]] = {}

    for rel in md_files:
        text = (REPO / rel).read_text(encoding="utf-8")
        in_fence = False
        seen_counts: Counter[str] = Counter()
        slugs: set[str] = set()
        for line in text.splitlines():
            if re.match(r"^\s*(?:```|~~~)", line):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            hm = re.match(r"^#{1,6}\s+(.+?)\s*$", line)
            if hm:
                base = _gfm_slug(hm.group(1))
                c = seen_counts[base]
                seen_counts[base] += 1
                slugs.add(base if c == 0 else f"{base}-{c}")
        anchors_by_file[rel] = slugs

    broken_tables: list[dict[str, Any]] = []
    broken_links: list[dict[str, Any]] = []
    link_re = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")

    for rel in md_files:
        lines = (REPO / rel).read_text(encoding="utf-8").splitlines()
        in_fence = False
        expected_cols: int | None = None
        for idx, line in enumerate(lines, 1):
            if re.match(r"^\s*(?:```|~~~)", line):
                in_fence = not in_fence
                expected_cols = None
                continue
            if in_fence:
                continue

            stripped = line.strip()
            if stripped.startswith("|") and "|" in stripped[1:]:
                cols = len(_split_gfm_table_row(stripped))
                if expected_cols is None:
                    if idx < len(lines) and re.match(r"^\s*\|[\s:\-|]+\|\s*$", lines[idx]) and "-" in lines[idx]:
                        expected_cols = cols
                else:
                    if cols != expected_cols:
                        broken_tables.append(
                            {
                                "file": rel,
                                "line": idx,
                                "expected_cols": expected_cols,
                                "actual_cols": cols,
                                "snippet": stripped[:140],
                            }
                        )
            else:
                expected_cols = None

            line_no_code = re.sub(r"``[^`]*``|`[^`]*`", "", line)
            for lm in link_re.finditer(line_no_code):
                target = lm.group(1)
                if target.startswith(("http://", "https://", "mailto:")):
                    continue
                if target.startswith("#"):
                    if target[1:] not in anchors_by_file[rel]:
                        broken_links.append({"file": rel, "line": idx, "target": target, "reason": "missing_local_anchor"})
                    continue
                path_part, _, frag = target.partition("#")
                resolved = (REPO / rel).parent.joinpath(path_part).resolve()
                if not resolved.exists():
                    broken_links.append({"file": rel, "line": idx, "target": target, "reason": "missing_file"})
                elif frag and resolved.suffix == ".md":
                    try:
                        rel_target = str(resolved.relative_to(REPO))
                    except ValueError:
                        rel_target = ""
                    if rel_target in anchors_by_file and frag not in anchors_by_file[rel_target]:
                        broken_links.append({"file": rel, "line": idx, "target": target, "reason": "missing_target_anchor"})

    return {
        "md_files_checked": len(md_files),
        "broken_tables": broken_tables,
        "broken_links": broken_links,
    }


# ---------------------------------------------------------------------------
# C04: AST-verified code file:line citations (REQ-CODE-02, REQ-DOC-04)
# ---------------------------------------------------------------------------
def check_c04_line_citations() -> dict[str, Any]:
    cite_re = re.compile(r"\b([a-zA-Z0-9_]+\.py):(\d+)(?:[-–](\d+))?\b")
    py_files = {p.name: p for p in (REPO / "src" / "anki_german").glob("*.py")}
    py_sources = {name: p.read_text(encoding="utf-8") for name, p in py_files.items()}
    line_counts = {name: len(src.splitlines()) for name, src in py_sources.items()}
    ast_trees = {name: ast.parse(src) for name, src in py_sources.items()}

    # Build top-level symbol spans (functions/classes/assignments) per module
    symbols_by_file: dict[str, list[dict[str, Any]]] = {}
    for name, tree in ast_trees.items():
        syms: list[dict[str, Any]] = []
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                dec_start = min((d.lineno for d in node.decorator_list), default=node.lineno)
                syms.append(
                    {
                        "name": node.name,
                        "kind": type(node).__name__,
                        "start": node.lineno,
                        "dec_start": dec_start,
                        "end": node.end_lineno or node.lineno,
                    }
                )
            elif isinstance(node, ast.Assign):
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name):
                        syms.append(
                            {
                                "name": tgt.id,
                                "kind": "Assign",
                                "start": node.lineno,
                                "dec_start": node.lineno,
                                "end": node.end_lineno or node.lineno,
                            }
                        )
        symbols_by_file[name] = syms

    all_cites: list[dict[str, Any]] = []
    out_of_bounds: list[dict[str, Any]] = []
    imprecise: list[dict[str, Any]] = []

    for rel in [r for r in _git_lines(["ls-files"]) if r.endswith(".md") and not r.startswith("docs/audit/")]:
        lines = (REPO / rel).read_text(encoding="utf-8").splitlines()
        for lineno, line in enumerate(lines, 1):
            for m in cite_re.finditer(line):
                fname, start_s, end_s = m.group(1), m.group(2), m.group(3)
                if fname not in py_files:
                    continue
                start = int(start_s)
                end = int(end_s) if end_s else start
                total = line_counts[fname]
                rec = {
                    "doc": rel,
                    "doc_line": lineno,
                    "citation": m.group(0),
                    "file_lines": total,
                    "start": start,
                    "end": end,
                }
                all_cites.append(rec)

                # Check out-of-bounds
                if start < 1 or end > total or start > end:
                    # Also check if a function referenced in the next paragraph sits just before start
                    next_para = "\n".join(lines[lineno - 1 : min(len(lines), lineno + 3)])
                    omitted_syms = [
                        s["name"]
                        for s in symbols_by_file[fname]
                        if s["kind"] == "FunctionDef"
                        and s["end"] < start
                        and re.search(rf"\b{re.escape(s['name'])}\s*\(", next_para)
                    ]
                    out_of_bounds.append({**rec, "omitted_referenced_helpers": omitted_syms})
                    continue

                # AST boundary checks on valid-bounds multi-line citations
                syms = symbols_by_file[fname]
                # 1. Citation starts at a def/class line but stops just shy of the symbol's end_lineno (off-by-few truncation)
                for s in syms:
                    if s["kind"] in ("FunctionDef", "AsyncFunctionDef", "ClassDef"):
                        if start in (s["start"], s["dec_start"]) and 0 < (s["end"] - end) <= 5:
                            imprecise.append(
                                {
                                    **rec,
                                    "issue": "truncated_symbol",
                                    "note": f"{s['name']}() ends at line {s['end']}, after cited end {end}",
                                }
                            )
                # 2. Citation ends inside a top-level constant assignment after spanning one or more functions
                spanned_funcs = [s for s in syms if s["kind"] == "FunctionDef" and s["start"] >= start and s["end"] <= end]
                trailing_assigns = [
                    s for s in syms if s["kind"] == "Assign" and spanned_funcs and s["start"] > spanned_funcs[-1]["end"] and s["start"] <= end
                ]
                if trailing_assigns:
                    imprecise.append(
                        {
                            **rec,
                            "issue": "overshoots_into_unrelated_symbols",
                            "note": (
                                f"Last function {spanned_funcs[-1]['name']}() ends at line {spanned_funcs[-1]['end']}; "
                                f"range overshoots into {[a['name'] for a in trailing_assigns]}"
                            ),
                        }
                    )

    return {
        "total_citations": len(all_cites),
        "out_of_bounds": out_of_bounds,
        "imprecise_ranges": imprecise,
        "all_citations": all_cites,
    }


# ---------------------------------------------------------------------------
# C05: Code-to-doc parity & CLI defaults (REQ-CODE-02, REQ-CODE-03)
# ---------------------------------------------------------------------------
def check_c05_code_doc_parity(plan_items: list[dict[str, Any]], con: sqlite3.Connection) -> dict[str, Any]:
    src_dir = REPO / "src" / "anki_german"
    py_files = sorted(src_dir.glob("*.py"))
    loc_by_file = {p.name: len(p.read_text(encoding="utf-8").splitlines()) for p in py_files}

    cli_txt = (src_dir / "cli.py").read_text(encoding="utf-8")
    audio_txt = (src_dir / "audio.py").read_text(encoding="utf-8")
    export_txt = (src_dir / "export_apkg.py").read_text(encoding="utf-8")
    compounds_txt = (src_dir / "compounds.py").read_text(encoding="utf-8")
    order_txt = (src_dir / "order.py").read_text(encoding="utf-8")
    vocab_txt = (src_dir / "vocab.py").read_text(encoding="utf-8")
    enrich_txt = (src_dir / "enrich.py").read_text(encoding="utf-8")
    verify_txt = (src_dir / "verify.py").read_text(encoding="utf-8")

    def _click_option_default(src: str, func_name: str, opt_flag: str) -> str | None:
        tree = ast.parse(src)
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name == func_name:
                for dec in node.decorator_list:
                    if isinstance(dec, ast.Call) and dec.args:
                        flags = [a.value for a in dec.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
                        if opt_flag in flags:
                            for kw in dec.keywords:
                                if kw.arg == "default":
                                    if isinstance(kw.value, ast.Constant):
                                        return str(kw.value.value)
                                    return ast.unparse(kw.value)
        return None

    cli_backend_val = _click_option_default(cli_txt, "generate_audio_cmd", "--backend")
    cli_pkg_audio_val = _click_option_default(cli_txt, "package_apkg_cmd", "--audio-dir")
    audio_default_dir = re.search(r'DEFAULT_AUDIO_DIR\s*=\s*Path\("([^"]+)"\)', audio_txt)
    audio_default_voice = re.search(r'DEFAULT_VOICE_PATH\s*=\s*Path\("([^"]+)"\)', audio_txt)

    # AST identifier check for early_rank_cutoff / early_max_depth
    def _has_ast_arg_or_name(src: str, ident: str) -> bool:
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.arg) and node.arg == ident:
                return True
            if isinstance(node, ast.Name) and node.id == ident:
                return True
        return False

    early_in_compounds = _has_ast_arg_or_name(compounds_txt, "early_rank_cutoff") or _has_ast_arg_or_name(compounds_txt, "early_max_depth")
    early_in_order = _has_ast_arg_or_name(order_txt, "early_rank_cutoff") and _has_ast_arg_or_name(order_txt, "early_max_depth")

    vocab_tables = {}
    for k in [
        "_FORCE_FOLD_INFLECTIONS",
        "_TRUE_PARTICIPIAL_ADJS",
        "_TRUE_GERUND_NOUNS",
        "_EXCLUDED_POS",
        "_BAD_ALL_SENSE_TAGS",
        "_BLOCKED_FUNC_CAPITAL_NOUNS",
        "_POS_PRIORITY",
        "_PREFERRED_POS_OVERRIDE",
        "_ALLOWED_NAMES",
        "_PREFERRED_NOUN_GENDER",
        "_MULTI_GENDER_NOUNS",
        "_DUAL_SEP_VERBS",
        "UNTESTABLE_PROD_WORDS",
    ]:
        v = _ast_const_value(vocab_txt, k)
        vocab_tables[k] = len(v) if v is not None else None

    compounds_tables = {}
    for k in ["_BOUND_PREFIXES", "_LINKING_ELEMENTS", "_OPAQUE_FOSSIL_ROOTS", "_COMPOUND_FOSSIL_ROOTS"]:
        v = _ast_const_value(compounds_txt, k)
        compounds_tables[k] = len(v) if v is not None else None

    # Exact target check on enrich.py:1157 (gender_leak = it.pos == "noun" and ...)
    enrich_gender_guard = bool(re.search(r'gender_leak\s*=\s*it\.pos\s*==\s*"noun"', enrich_txt))
    enrich_gender_regex_m = re.search(r'r"\\b\(\?:([^"]+masc[^"]+)\)\\b"', enrich_txt)
    verify_mb_label = bool(re.search(r"exceeds .*MB limit", verify_txt))

    # Dual-auxiliary rendering order verified in BOTH plan_5000.json AND .apkg Conjugation HTML
    dual_aux_plan: Counter[str] = Counter()
    for it in plan_items:
        aux = (it.get("morph") or {}).get("auxiliaries") or []
        if len(aux) >= 2:
            key = "/".join("hat" if a == "haben" else ("ist" if a == "sein" else a) for a in aux)
            dual_aux_plan[key] += 1

    dual_aux_apkg: Counter[str] = Counter()
    for (flds,) in con.execute("SELECT flds FROM notes"):
        conj = flds.split("\x1f")[19]
        if "hat/ist" in conj:
            dual_aux_apkg["hat/ist"] += 1
        elif "ist/hat" in conj:
            dual_aux_apkg["ist/hat"] += 1

    # Continuous run count in clean_content_cache.db (both all-rows and in-plan-only)
    def _longest_run(timestamps: list[float], max_gap: float = 120.0) -> tuple[int, float]:
        if not timestamps:
            return 0, 0.0
        best_c, best_s, start = 0, 0.0, 0
        for i in range(1, len(timestamps)):
            if timestamps[i] - timestamps[i - 1] > max_gap:
                c = i - start
                if c > best_c:
                    best_c, best_s = c, timestamps[i - 1] - timestamps[start]
                start = i
        c = len(timestamps) - start
        if c > best_c:
            best_c, best_s = c, timestamps[-1] - timestamps[start]
        return best_c, round(best_s, 1)

    cont_all_rows, cont_all_sec = None, None
    cont_plan_rows, cont_plan_sec = None, None
    if CACHE_DB_PATH.exists():
        plan_keys = {it["canonical_key"] for it in plan_items}
        ccon = sqlite3.connect(f"file:{CACHE_DB_PATH}?mode=ro", uri=True)
        rows = ccon.execute("SELECT canonical_key, updated_at FROM content WHERE updated_at IS NOT NULL ORDER BY updated_at").fetchall()
        ccon.close()
        cont_all_rows, cont_all_sec = _longest_run([r[1] for r in rows])
        cont_plan_rows, cont_plan_sec = _longest_run([r[1] for r in rows if r[0] in plan_keys])

    return {
        "py_file_count": len(py_files),
        "total_loc": sum(loc_by_file.values()),
        "loc_by_file": loc_by_file,
        "cli_generate_audio_backend_default": cli_backend_val,
        "cli_package_apkg_audio_dir_default": cli_pkg_audio_val,
        "audio_DEFAULT_AUDIO_DIR": audio_default_dir.group(1) if audio_default_dir else None,
        "audio_DEFAULT_VOICE_PATH": audio_default_voice.group(1) if audio_default_voice else None,
        "export_apkg_uses_DEFAULT_AUDIO_DIR": "audio_dir: Path = DEFAULT_AUDIO_DIR" in export_txt,
        "early_rank_cutoff_in_compounds_py": early_in_compounds,
        "early_rank_cutoff_in_order_py": early_in_order,
        "vocab_has_wf_z_2_2_cutoff": "wf_z < 2.2" in vocab_txt,
        "vocab_has_contraction_0_15_bonus": "base_score += 0.15" in vocab_txt,
        "vocab_has_progressive_0_35_idx_offset": "0.35 * idx" in vocab_txt,
        "vocab_table_sizes": vocab_tables,
        "compounds_table_sizes": compounds_tables,
        "enrich_gender_leak_noun_only_guard": enrich_gender_guard,
        "enrich_gender_leak_regex": enrich_gender_regex_m.group(0) if enrich_gender_regex_m else None,
        "verify_uses_MB_label_for_MiB": verify_mb_label,
        "dual_aux_plan_counts": dict(dual_aux_plan),
        "dual_aux_apkg_counts": dict(dual_aux_apkg),
        "dual_aux_total": sum(dual_aux_apkg.values()),
        "cache_longest_continuous_run_all_rows": cont_all_rows,
        "cache_longest_continuous_run_in_plan_rows": cont_plan_rows,
        "cache_longest_continuous_run_sec": cont_all_sec,
        "cache_longest_continuous_run_s_per_word": round(cont_all_sec / cont_all_rows, 3) if cont_all_rows and cont_all_sec else None,
    }


# ---------------------------------------------------------------------------
# C06: docs/compound_wall.svg decoding & parity (REQ-DOC-03, REQ-DOC-04)
# ---------------------------------------------------------------------------
def check_c06_compound_wall_svg(plan_items: list[dict[str, Any]]) -> dict[str, Any]:
    svg_path = REPO / "docs" / "compound_wall.svg"
    svg_text = svg_path.read_text(encoding="utf-8")
    root = ET.fromstring(svg_text)
    ns = {"svg": "http://www.w3.org/2000/svg"}

    scale = 230.0 / 240.0
    color_map = {"#059669": "green", "#d97706": "amber", "#d92b1e": "red"}

    panel1_bars: dict[float, dict[str, int]] = {}
    panel2_bars: dict[float, dict[str, int]] = {}
    callout_bottom_y = None

    for rect in root.findall(".//svg:rect", ns):
        w = rect.attrib.get("width")
        x = float(rect.attrib.get("x", "0"))
        y = float(rect.attrib.get("y", "0"))
        h = float(rect.attrib.get("height", "0"))
        fill = rect.attrib.get("fill", "")
        if fill == "#ffffff" and x == 540.0:
            callout_bottom_y = y + h
        if w == "27.2" and fill in color_map:
            cnt = round(h / scale)
            bucket = color_map[fill]
            target = panel1_bars if x < 500 else panel2_bars
            target.setdefault(x, {"green": 0, "amber": 0, "red": 0})[bucket] = cnt

    p1_list = [panel1_bars[k] for k in sorted(panel1_bars)]
    p2_list = [panel2_bars[k] for k in sorted(panel2_bars)]

    def _classify(it: dict[str, Any], is_after: bool) -> str | None:
        if it.get("kind") not in ("compound", "derivation"):
            return None
        statuses = {p.get("status") for p in (it.get("lexical_parts") or [])}
        if not is_after and ({"behind", "missing"} & statuses):
            return "red"
        if {"skipped_low_freq", "archaic_or_bound", "skipped_opaque"} & statuses:
            return "amber"
        return "green"

    gt_before = [{"green": 0, "amber": 0, "red": 0} for _ in range(10)]
    gt_after = [{"green": 0, "amber": 0, "red": 0} for _ in range(11)]
    skipped_cards_total = 0
    red_shadowed_amber: list[str] = []

    for it in plan_items:
        statuses = {p.get("status") for p in (it.get("lexical_parts") or [])}
        is_comp = it.get("kind") in ("compound", "derivation")
        has_amber = bool({"skipped_low_freq", "archaic_or_bound", "skipped_opaque"} & statuses)
        has_red = bool({"behind", "missing"} & statuses)
        if is_comp and has_amber:
            skipped_cards_total += 1
            if has_red:
                red_shadowed_amber.append(it["lemma"])
        if it.get("origin") != "added_missing":
            cls = _classify(it, is_after=False)
            if cls:
                gt_before[(it["freq_rank"] - 1) // 500][cls] += 1
        cls_a = _classify(it, is_after=True)
        if cls_a:
            gt_after[(it["position"] - 1) // 500][cls_a] += 1

    min_callout_clearance = None
    if callout_bottom_y is not None:
        bars_under = [
            float(r.attrib["y"]) - callout_bottom_y
            for r in root.findall(".//svg:rect", ns)
            if r.attrib.get("width") == "27.2" and float(r.attrib["x"]) + 27.2 >= 540.0 and float(r.attrib["x"]) <= 762.0
        ]
        if bars_under:
            min_callout_clearance = round(min(bars_under), 2)

    legend_amber_m = re.search(r"no standalone card \((\d+) cards\)", svg_text)
    wall_label_m = re.search(r"THE WALL \([^)]+\)", svg_text)
    foot_m = re.search(r'class="foot">([^<]+)<', svg_text)

    return {
        "panel1_bar_count": len(p1_list),
        "panel2_bar_count": len(p2_list),
        "panel1_totals": {c: sum(b[c] for b in p1_list) for c in ("green", "amber", "red")},
        "panel1_total_cards": sum(sum(b.values()) for b in p1_list),
        "panel2_totals": {c: sum(b[c] for b in p2_list) for c in ("green", "amber", "red")},
        "panel2_total_cards": sum(sum(b.values()) for b in p2_list),
        "panel1_matches_plan_1_5000": p1_list == gt_before,
        "panel2_matches_plan_1_5000": p2_list == gt_after[:10],
        "truncated_tail_5001_5157": gt_after[10],
        "truncated_tail_total": sum(gt_after[10].values()),
        "true_skipped_cards_total": skipped_cards_total,
        "panel1_red_shadowed_amber_cards": red_shadowed_amber,
        "legend_claimed_amber_cards": int(legend_amber_m.group(1)) if legend_amber_m else None,
        "wall_highlight_label": wall_label_m.group(0) if wall_label_m else None,
        "footnote_text": foot_m.group(1) if foot_m else None,
        "callout_min_vertical_clearance_px": min_callout_clearance,
    }


# ---------------------------------------------------------------------------
# C07: Excluded-root & _OPAQUE_FOSSIL_ROOTS contradictions (REQ-DOC-03, H6.2)
# ---------------------------------------------------------------------------
def check_c07_excluded_root_contradictions(plan_items: list[dict[str, Any]], con: sqlite3.Connection) -> dict[str, Any]:
    readme_claimed = ["Magd", "Geselle", "Wirt", "Wehr", "Haupt", "Dings"]
    compounds_src = (REPO / "src" / "anki_german" / "compounds.py").read_text(encoding="utf-8")
    opaque_fossils = sorted(_ast_const_value(compounds_src, "_OPAQUE_FOSSIL_ROOTS") or [])

    by_lemma: dict[str, list[dict[str, Any]]] = {}
    for it in plan_items:
        by_lemma.setdefault(it["lemma"], []).append(
            {
                "position": it["position"],
                "canonical_key": it["canonical_key"],
                "origin": it["origin"],
                "freq_rank": it.get("freq_rank"),
                "needed_for": it.get("needed_for") or [],
            }
        )

    apkg_by_key: dict[str, dict[str, str]] = {}
    for (flds,) in con.execute("SELECT flds FROM notes"):
        f = flds.split("\x1f")
        apkg_by_key[f[23]] = {
            "queue_id": f[0],
            "freq_rank": f[1],
            "word": f[2],
            "definition": f[8],
            "prerequisite_for": f[12],
        }

    def _lookup(words: list[str]) -> dict[str, list[dict[str, Any]]]:
        out: dict[str, list[dict[str, Any]]] = {}
        for w in words:
            entries = [dict(e, apkg=apkg_by_key.get(e["canonical_key"])) for e in by_lemma.get(w, [])]
            out[w] = entries
        return out

    readme_res = _lookup(readme_claimed)
    fossil_res = _lookup(opaque_fossils)

    return {
        "readme_claimed_examples": readme_res,
        "readme_present_as_standalone": [w for w, v in readme_res.items() if v],
        "readme_promoted_as_prereq": [w for w, v in readme_res.items() if any(e["origin"] in ("pulled_forward", "added_missing") for e in v)],
        "opaque_fossil_roots_count": len(opaque_fossils),
        "opaque_fossil_roots_present_in_apkg": {w: v for w, v in fossil_res.items() if v},
        "opaque_fossil_roots_promoted_or_added": [
            w for w, v in fossil_res.items() if any(e["origin"] in ("pulled_forward", "added_missing") for e in v)
        ],
    }


# ---------------------------------------------------------------------------
# C08: .apkg & plan metric parity (REQ-DOC-03)
# ---------------------------------------------------------------------------
def check_c08_apkg_metrics(
    plan_obj: dict[str, Any],
    con: sqlite3.Connection,
    decks: dict[str, Any],
    models: dict[str, Any],
) -> dict[str, Any]:
    plan_items = plan_obj["items"]

    apkg_size = APKG_PATH.stat().st_size
    with zipfile.ZipFile(APKG_PATH) as zf:
        media_map = json.loads(zf.read("media"))
        mp3_infos = [zi for zi in zf.infolist() if zi.filename.isdigit()]
        word_mp3s = sum(1 for v in media_map.values() if v.startswith("ag5k_w_"))
        sent_mp3s = sum(1 for v in media_map.values() if v.startswith("ag5k_s_"))
        mp3_bytes = sum(zi.file_size for zi in mp3_infos)
        mp3_min = min(zi.file_size for zi in mp3_infos)
        mp3_max = max(zi.file_size for zi in mp3_infos)
        col_zi = zf.getinfo("collection.anki2")
        med_zi = zf.getinfo("media")

    note_rows = con.execute("SELECT flds FROM notes").fetchall()
    rec_cards = con.execute("SELECT COUNT(*) FROM cards WHERE ord = 0").fetchone()[0]
    prod_cards = con.execute("SELECT COUNT(*) FROM cards WHERE ord = 1").fetchone()[0]
    revlog_count = con.execute("SELECT COUNT(*) FROM revlog").fetchone()[0]

    non_empty_story = non_empty_story_source = orphan_story_source = 0
    non_empty_parts = non_empty_mnemonic = non_empty_conj = non_empty_disambig = 0
    wohnen_prereq_for = schauspiel_prereq_for = ""

    for (flds,) in note_rows:
        f = flds.split("\x1f")
        if f[9].strip():
            non_empty_disambig += 1
        if f[13].strip():
            non_empty_parts += 1
        if f[16].strip():
            non_empty_story += 1
        if f[17].strip():
            non_empty_mnemonic += 1
        if f[18].strip():
            non_empty_story_source += 1
            if not f[16].strip():
                orphan_story_source += 1
        if f[19].strip():
            non_empty_conj += 1
        if f[23] == "wohnen|verb|insep":
            wohnen_prereq_for = f[12]
        if f[23] == "Schauspiel|noun|n":
            schauspiel_prereq_for = f[12]

    dependents_by_prereq: dict[str, list[int]] = {}
    for it in plan_items:
        for pk in it.get("prereq_keys") or []:
            dependents_by_prereq.setdefault(pk, []).append(it["position"])

    first_dep_gaps: list[dict[str, Any]] = []
    for it in plan_items:
        if it["origin"] in ("pulled_forward", "added_missing"):
            deps = dependents_by_prereq.get(it["canonical_key"], [])
            if deps:
                first_dep = min(deps)
                first_dep_gaps.append(
                    {
                        "key": it["canonical_key"],
                        "origin": it["origin"],
                        "pos": it["position"],
                        "first_dep_pos": first_dep,
                        "lead_time": first_dep - it["position"],
                    }
                )
    gaps_sorted = sorted(x["lead_time"] for x in first_dep_gaps)
    sub_80 = [x for x in first_dep_gaps if x["lead_time"] < 80]
    sub_80_near_floor = [x for x in sub_80 if x["pos"] <= 110]
    sub_80_mid_late = [x for x in sub_80 if x["pos"] > 110]

    first_100 = plan_items[:100]
    first_250 = plan_items[:250]
    first_100_exact = sum(1 for it in first_100 if it["origin"] == "core" and it["position"] == it["freq_rank"])
    first_250_freq_le_250 = sum(1 for it in first_250 if (it.get("freq_rank") or 999999) <= 250)
    first_250_origin_core = sum(1 for it in first_250 if it["origin"] == "core")
    first_250_exact_pos = sum(1 for it in first_250 if it["origin"] == "core" and it["position"] == it["freq_rank"])

    behind_events = missing_events = words_with_behind = words_with_missing = words_with_either = 0
    for it in plan_items:
        if it["origin"] == "added_missing":
            continue
        parts = it.get("lexical_parts") or []
        b = sum(1 for p in parts if p.get("status") == "behind")
        m = sum(1 for p in parts if p.get("status") == "missing")
        behind_events += b
        missing_events += m
        if b:
            words_with_behind += 1
        if m:
            words_with_missing += 1
        if b or m:
            words_with_either += 1

    rec_qfmt_has_is_prereq = prod_afmt_has_is_prereq = False
    for m in models.values():
        for tmpl in m.get("tmpls", []):
            if tmpl.get("ord") == 0:
                rec_qfmt_has_is_prereq = "is-prereq" in (tmpl.get("qfmt") or "")
            elif tmpl.get("ord") == 1:
                prod_afmt_has_is_prereq = "is-prereq" in (tmpl.get("afmt") or "")

    return {
        "apkg_bytes": apkg_size,
        "apkg_mib": round(apkg_size / (1024 * 1024), 2),
        "mp3_total": len(mp3_infos),
        "mp3_words": word_mp3s,
        "mp3_sentences": sent_mp3s,
        "mp3_mib": round(mp3_bytes / (1024 * 1024), 2),
        "mp3_min_bytes": mp3_min,
        "mp3_max_bytes": mp3_max,
        "collection_anki2_comp_mib": round(col_zi.compress_size / (1024 * 1024), 2),
        "collection_anki2_raw_mib": round(col_zi.file_size / (1024 * 1024), 2),
        "media_manifest_comp_mib": round(med_zi.compress_size / (1024 * 1024), 2),
        "notes_total": len(note_rows),
        "cards_rec": rec_cards,
        "cards_prod": prod_cards,
        "cards_total": rec_cards + prod_cards,
        "revlog_count": revlog_count,
        "non_empty_parts": non_empty_parts,
        "non_empty_story": non_empty_story,
        "non_empty_story_source": non_empty_story_source,
        "orphan_story_source_with_empty_story": orphan_story_source,
        "non_empty_mnemonic": non_empty_mnemonic,
        "non_empty_conj": non_empty_conj,
        "non_empty_disambig": non_empty_disambig,
        "promoted_added_roots_count": len(first_dep_gaps),
        "lead_time_min": gaps_sorted[0],
        "lead_time_median": statistics.median(gaps_sorted),
        "lead_time_max": gaps_sorted[-1],
        "lead_time_sub_80_total": len(sub_80),
        "lead_time_sub_80_near_a1_floor": len(sub_80_near_floor),
        "lead_time_sub_80_mid_late_deck": len(sub_80_mid_late),
        "first_100_exact_pos": first_100_exact,
        "first_250_freq_rank_le_250": first_250_freq_le_250,
        "first_250_origin_core": first_250_origin_core,
        "first_250_exact_pos": first_250_exact_pos,
        "raw_inverted_words": words_with_either,
        "raw_behind_part_events": behind_events,
        "raw_missing_part_events": missing_events,
        "raw_behind_words": words_with_behind,
        "raw_missing_words": words_with_missing,
        "wohnen_prerequisite_for": wohnen_prereq_for,
        "schauspiel_prerequisite_for": schauspiel_prereq_for,
        "rec_qfmt_has_is_prereq": rec_qfmt_has_is_prereq,
        "prod_afmt_has_is_prereq": prod_afmt_has_is_prereq,
    }


# ---------------------------------------------------------------------------
# C09: Featured screenshot cards (.apkg defect verification) (REQ-DOC-03)
# ---------------------------------------------------------------------------
def check_c09_screenshot_cards(plan_items: list[dict[str, Any]], con: sqlite3.Connection) -> dict[str, Any]:
    featured = [
        "scheiden|verb|insep",
        "entscheiden|verb|insep",
        "Arbeiter|noun|m",
        "Mitarbeiter|noun|m",
        "wickeln|verb|insep",
        "entwickeln|verb|insep",
        "Entwicklung|noun|f",
        "Glied|noun|n",
        "Mitglied|noun|n",
        "Mädchen|noun|n",
        "Wirtschaft|noun|f",
    ]
    pos_by_lemma: dict[str, list[int]] = {}
    for it in plan_items:
        pos_by_lemma.setdefault(it["lemma"], []).append(it["position"])

    notes_by_key: dict[str, list[str]] = {}
    for (flds,) in con.execute("SELECT flds FROM notes"):
        f = flds.split("\x1f")
        if f[23] in featured:
            notes_by_key[f[23]] = f

    findings: list[dict[str, Any]] = []
    for k in featured:
        f = notes_by_key[k]
        prereq_for = f[12]
        parts_html = f[13]
        example_de = f[10]
        defects: list[str] = []

        for wm in re.finditer(r"([A-Za-zÄÖÜäöüß]+)\s*\(#(\d+)\)", prereq_for):
            w_name, shown_num = wm.group(1), int(wm.group(2))
            actual_positions = pos_by_lemma.get(w_name, [])
            if actual_positions and shown_num not in actual_positions:
                defects.append(f"PrerequisiteFor shows raw rank #{shown_num} for {w_name} (actual queue pos {actual_positions})")

        part_words = re.findall(r'<div class="part-word">([^<]+)</div>', parts_html)
        if len(part_words) >= 2 and any(w.endswith("-") for w in part_words[1:]) and not part_words[0].endswith("-"):
            defects.append(f"PartsHTML places prefix right of root: {part_words}")

        if '<div class="part-gloss mono"></div>' in parts_html:
            defects.append("PartsHTML contains blank gloss cell")

        if k == "wickeln|verb|insep" and re.search(r"\bein\.", _strip_html(example_de)):
            defects.append(f"ExampleDE uses separable verb einwickeln: {_strip_html(example_de)}")

        findings.append(
            {
                "key": k,
                "queue_id": f[0],
                "freq_rank": f[1],
                "word": f[2],
                "prerequisite_for": prereq_for,
                "part_words": part_words,
                "defects": defects,
            }
        )

    return {
        "featured_cards_checked": len(findings),
        "cards_with_defects": sum(1 for x in findings if x["defects"]),
        "details": findings,
    }


# ---------------------------------------------------------------------------
# C10: Learner-doc audience boundary leakage (REQ-DOC-01, REQ-DOC-02)
# ---------------------------------------------------------------------------
def check_c10_learner_leakage() -> dict[str, Any]:
    patterns = {
        "wordfreq_pkg": re.compile(r"`?wordfreq`?"),
        "zipf_threshold": re.compile(r"Zipf\s*>=\s*3\.0"),
        "qa_gate_jargon": re.compile(r"verbatim Wiktionary quote verification|Unverified etymology stories", re.I),
        "tts_model_internals": re.compile(r"Qwen3-TTS(?:\s+1\.7B)?|0\.80x"),
        "developer_piper_fallback": re.compile(r"Piper-Scratch"),
        "sqlite_due_column": re.compile(r"\bdue\s*=\s*1\.\.\d+"),
    }
    hits: list[dict[str, Any]] = []
    for rel in ["README.md", "docs/STUDY_GUIDE.md"]:
        for lineno, line in enumerate((REPO / rel).read_text(encoding="utf-8").splitlines(), 1):
            for pname, pat in patterns.items():
                if pat.search(line):
                    hits.append({"file": rel, "line": lineno, "category": pname, "snippet": line.strip()[:140]})
    return {"leak_hits": hits, "leak_count": len(hits)}


# ---------------------------------------------------------------------------
# C11: Developer/Auditor cross-links & current-vs-target contradictions
# ---------------------------------------------------------------------------
def check_c11_doc_architecture() -> dict[str, Any]:
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    tech = (REPO / "docs" / "TECHNICAL.md").read_text(encoding="utf-8")
    adr1 = (REPO / "docs" / "adr" / "0001-yaml-source-of-truth.md").read_text(encoding="utf-8")
    adr2 = (REPO / "docs" / "adr" / "0002-strict-lead-time-and-a1-floor.md").read_text(encoding="utf-8")
    reqs = (REPO / "docs" / "REQUIREMENTS.md").read_text(encoding="utf-8")
    order_py = (REPO / "src" / "anki_german" / "order.py").read_text(encoding="utf-8")

    return {
        "readme_links_requirements": "REQUIREMENTS.md" in readme,
        "readme_links_glossary": "GLOSSARY.md" in readme,
        "readme_links_adr": "docs/adr" in readme,
        "technical_links_requirements": "REQUIREMENTS.md" in tech,
        "technical_links_glossary": "GLOSSARY.md" in tech,
        "technical_links_adr": "adr/" in tech,
        "technical_mentions_clean_content_cache_db": "clean_content_cache.db" in tech,
        "adr1_retires_clean_content_cache_db": "retiring `data/clean_content_cache.db`" in adr1,
        "adr1_has_status_header": bool(re.search(r"^\*\*Status:\*\*|^Status:", adr1, re.I | re.M)),
        "adr2_has_status_header": bool(re.search(r"^\*\*Status:\*\*|^Status:", adr2, re.I | re.M)),
        "technical_documents_98pct_verify_slack": "98%" in tech,
        "requirements_bans_98pct_slack": "must not allow 98% slack" in reqs,
        "technical_documents_47_91_lead_range": "47–91" in tech,
        "adr2_requires_strict_ge_80": "Lead Time >= 80" in adr2,
        "order_py_disables_recursive_added_roots": "do NOT recursively synthesize" in order_py,
        "requirements_mandates_recursive_added_roots": "decompose and schedule **Added Roots** recursively" in reqs,
    }


# ---------------------------------------------------------------------------
# C12: GLOSSARY.md _Avoid_ terminology scan (audience-scoped, zero double-count)
# ---------------------------------------------------------------------------
def check_c12_glossary_avoid() -> dict[str, Any]:
    glossary_text = (REPO / "GLOSSARY.md").read_text(encoding="utf-8")
    avoid_terms: list[str] = []
    for line in glossary_text.splitlines():
        m = re.match(r"^_Avoid_:\s*(.+)$", line.strip())
        if m:
            for term in m.group(1).split(","):
                t = term.strip()
                if t:
                    avoid_terms.append(t)

    # Compile regexes directly from ALL 31 parsed GLOSSARY.md _Avoid_ terms
    # (sorted longest-first so compound matches don't double-count shorter substrings).
    compiled: list[tuple[str, re.Pattern[str]]] = []
    for term in sorted(avoid_terms, key=len, reverse=True):
        esc = re.escape(term).replace(r"\ ", r"[\s-]+")
        # Avoid matching unrelated verb "buffers" ("buffers media") on single-word "buffer"
        suffix = "" if term.lower() in {"buffer", "spacing"} else "s?"
        pat = re.compile(rf"\b{esc}{suffix}\b", re.I)
        compiled.append((term, pat))

    def _scan_file(rel: str) -> list[dict[str, Any]]:
        hits: list[dict[str, Any]] = []
        fence_lang: str | None = None
        for lineno, line in enumerate((REPO / rel).read_text(encoding="utf-8").splitlines(), 1):
            fm = re.match(r"^\s*(?:```|~~~)\s*(\w*)", line)
            if fm:
                fence_lang = None if fence_lang is not None else (fm.group(1).lower() or "plain")
                continue
            if fence_lang is not None and fence_lang != "mermaid":
                continue
            # Exclude proven false positive: "standard German frequency decks" (means typical frequency decks)
            scan_line = re.sub(r"\bstandard German frequency decks\b", "", line, flags=re.I)
            occupied: list[tuple[int, int]] = []
            for term, pat in compiled:
                for m in pat.finditer(scan_line):
                    # Skip generic "gap"/"buffer" when part of CLI flag (--lead-gap) or unrelated prose
                    if term.lower() in {"gap", "buffer"} and (m.start() > 0 and scan_line[m.start() - 1] in "-_"):
                        continue
                    span = (m.start(), m.end())
                    if any(not (span[1] <= a or span[0] >= b) for a, b in occupied):
                        continue
                    occupied.append(span)
                    hits.append({"line": lineno, "term": term, "matched": m.group(0)})
        return hits

    dev_auditor_files = ["docs/TECHNICAL.md"]
    learner_files = ["README.md", "docs/STUDY_GUIDE.md", "docs/compound_wall.svg"]
    legal_files = ["NOTICE.md"]

    dev_hits = {f: _scan_file(f) for f in dev_auditor_files}
    learner_hits = {f: _scan_file(f) for f in learner_files}
    legal_hits = {f: _scan_file(f) for f in legal_files}

    return {
        "glossary_avoid_terms_defined": len(avoid_terms),
        "dev_auditor_counts": {k: len(v) for k, v in dev_hits.items()},
        "dev_auditor_total": sum(len(v) for v in dev_hits.values()),
        "dev_auditor_details": dev_hits,
        "learner_informational_counts": {k: len(v) for k, v in learner_hits.items()},
        "legal_informational_counts": {k: len(v) for k, v in legal_hits.items()},
    }


# ---------------------------------------------------------------------------
# C13: Public git history license, URL, & clean-room audit (REQ-LIC-07)
# ---------------------------------------------------------------------------
def check_c13_git_history() -> dict[str, Any]:
    commits = _git_lines(["rev-list", "--reverse", "main"])
    stale_slug = "wblakecaldwell/" + "anki-german"
    stale_re = re.compile(re.escape(stale_slug) + r"(?![-/]roots-first)\b")
    tainted_re = re.compile(
        "|".join(["English-Deutsch", "enrichment_cache", "compounds-test", r"full_build\.log", r"deck\.apkg", "00 Already Learned"]),
        re.I,
    )
    audit_rows: list[dict[str, Any]] = []

    for sha in commits:
        short = sha[:7]
        subj = _git_lines(["show", "-s", "--format=%s", sha])[0]
        issues: list[str] = []

        notice = _git_show(f"{sha}:NOTICE.md") or ""
        attrib = _git_show(f"{sha}:ATTRIBUTION.md") or ""
        pyproject = _git_show(f"{sha}:pyproject.toml") or ""
        readme = _git_show(f"{sha}:README.md") or ""
        export_py = _git_show(f"{sha}:src/anki_german/export_apkg.py") or ""
        tech = _git_show(f"{sha}:docs/TECHNICAL.md") or ""

        if re.search(r"piper-tts`?\s*\(MIT License\)", notice, re.I):
            issues.append("NOTICE.md falsely labels GPL-3.0-or-later piper-tts as MIT License")
        core_deps_block = pyproject.split("[project.optional-dependencies]")[0]
        if "piper-tts" in core_deps_block:
            issues.append("pyproject.toml lists GPL-3.0-or-later piper-tts in default core dependencies")
        if "maiden name" in notice:
            issues.append("NOTICE.md misquotes Robyn Speer wordfreq NOTICE ('maiden name' paraphrase)")
        if "Twitter" not in notice:
            issues.append("NOTICE.md omits upstream wordfreq Twitter notice")
        elif "after Twitter's sale." not in notice:
            issues.append("NOTICE.md matches PyPI wordfreq==3.1.1 METADATA (lacks upstream GitHub post-sale Twitter clause)")
        if re.search(r"Shipped deck & media:.*Apache 2\.0", tech):
            issues.append("docs/TECHNICAL.md labels shipped deck/media as Apache 2.0 instead of CC BY-SA 4.0")
        if "Qwen3-TTS" in attrib and "CC BY-SA 4.0" not in (re.search(r".*Qwen3-TTS.*", attrib) or [""])[0]:
            issues.append("ATTRIBUTION.md omits CC BY-SA 4.0 bundled deck media license on Qwen3-TTS row")
        if stale_re.search(readme):
            issues.append("README.md contains stale repo URL")
        if stale_re.search(export_py):
            issues.append("src/anki_german/export_apkg.py contains stale repo URL")

        # Clean-room scan across ALL text files in this commit (REQ-LIC-07)
        tree_files = _git_lines(["ls-tree", "-r", "--name-only", sha])
        clean_room_hits = 0
        for rel in tree_files:
            if Path(rel).suffix.lower() in BINARY_EXTS:
                continue
            blob = _git_show(f"{sha}:{rel}") or ""
            if tainted_re.search(blob):
                clean_room_hits += 1

        audit_rows.append(
            {
                "commit": short,
                "subject": subj,
                "issues": issues,
                "clean_room_tainted_hits": clean_room_hits,
            }
        )

    return {
        "commits_audited": len(audit_rows),
        "commits_with_license_or_url_issues": sum(1 for r in audit_rows if r["issues"]),
        "commits_with_clean_room_violations": sum(1 for r in audit_rows if r["clean_room_tainted_hits"] > 0),
        "history": audit_rows,
    }


# ---------------------------------------------------------------------------
# C14: Clean-room separation audit vs ALL 5 files in ../tainted/ (REQ-CODE-05)
# ---------------------------------------------------------------------------
def _ngrams(text: str, n: int) -> set[tuple[str, ...]]:
    toks = _norm_text(text).split()
    if len(toks) < n:
        return set()
    return {tuple(toks[i : i + n]) for i in range(len(toks) - n + 1)}


def _extract_tainted_apkg(apkg_path: Path, td: Path) -> tuple[set[str], list[list[str]], set[str], list[str], bool]:
    """Return (guids, notes_fields, media_sha256s, css_list, media_decompressed_ok)."""
    guids: set[str] = set()
    notes_fields: list[list[str]] = []
    media_hashes: set[str] = set()
    css_list: list[str] = []
    media_decompressed_ok = True

    with zipfile.ZipFile(apkg_path) as zf:
        names = set(zf.namelist())
        db_file: Path | None = None
        if "collection.anki21b" in names:
            zstd_bin = shutil.which("zstd")
            if not zstd_bin:
                media_decompressed_ok = False
            else:
                zst_p = td / f"{apkg_path.stem}.zst"
                out_p = td / f"{apkg_path.stem}.sqlite"
                zst_p.write_bytes(zf.read("collection.anki21b"))
                subprocess.run([zstd_bin, "-d", "-f", "-q", str(zst_p), "-o", str(out_p)], check=True)
                db_file = out_p
        elif "collection.anki21" in names:
            zf.extract("collection.anki21", td)
            db_file = td / "collection.anki21"
        elif "collection.anki2" in names:
            zf.extract("collection.anki2", td)
            db_file = td / "collection.anki2"

        if db_file and db_file.exists():
            tcon = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
            for g, flds in tcon.execute("SELECT guid, flds FROM notes"):
                guids.add(g)
                notes_fields.append(flds.split("\x1f"))
            tables = {r[0] for r in tcon.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "col" in tables:
                row = tcon.execute("SELECT models FROM col").fetchone()
                if row and row[0]:
                    try:
                        for m in json.loads(row[0]).values():
                            if m.get("css"):
                                css_list.append(m["css"])
                    except Exception:
                        pass
            if "notetypes" in tables:
                for (cfg,) in tcon.execute("SELECT config FROM notetypes"):
                    if isinstance(cfg, bytes):
                        css_list.append(cfg.decode("utf-8", errors="ignore"))
            tcon.close()

        zstd_bin = shutil.which("zstd")
        zst_dir = td / f"media_{apkg_path.stem}"
        zst_dir.mkdir(exist_ok=True)
        zst_paths: list[Path] = []
        for zi in zf.infolist():
            if zi.filename.isdigit():
                blob = zf.read(zi.filename)
                if blob[:4] == b"\x28\xb5\x2f\xfd":
                    if zstd_bin:
                        zp = zst_dir / f"{zi.filename}.zst"
                        zp.write_bytes(blob)
                        zst_paths.append(zp)
                    else:
                        media_decompressed_ok = False
                else:
                    media_hashes.add(hashlib.sha256(blob).hexdigest())
        if zst_paths and zstd_bin:
            chunk_size = 500
            for i in range(0, len(zst_paths), chunk_size):
                chunk = zst_paths[i : i + chunk_size]
                subprocess.run([zstd_bin, "-d", "-q", "-f", "--rm", *[str(p) for p in chunk]], check=True)
            for p in zst_dir.iterdir():
                if p.is_file():
                    media_hashes.add(hashlib.sha256(p.read_bytes()).hexdigest())

    return guids, notes_fields, media_hashes, css_list, media_decompressed_ok


def check_c14_clean_room(con: sqlite3.Connection, models: dict[str, Any]) -> dict[str, Any]:
    forbidden_re = re.compile(
        "|".join(["English-Deutsch", "enrichment_cache", "compounds-test", r"full_build\.log", r"deck\.apkg", "00 Already Learned"]),
        re.I,
    )
    repo_hits: list[dict[str, Any]] = []
    for rel in _git_lines(["ls-files"]):
        if rel.startswith("docs/audit/"):
            continue
        p = REPO / rel
        if not p.is_file() or p.suffix.lower() in BINARY_EXTS:
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            if forbidden_re.search(line):
                repo_hits.append({"file": rel, "line": lineno, "text": line.strip()[:120]})

    if not TAINTED_DIR.exists():
        return {"tainted_dir_present": False, "repo_forbidden_hits": repo_hits}

    clean_guids: set[str] = set()
    clean_ex_de: set[str] = set()
    clean_ex_en: set[str] = set()
    clean_stories: set[str] = set()
    clean_mnem: set[str] = set()
    clean_ex_de_8g: set[tuple[str, ...]] = set()
    clean_story_8g: set[tuple[str, ...]] = set()

    for g, flds in con.execute("SELECT guid, flds FROM notes"):
        clean_guids.add(g)
        f = flds.split("\x1f")
        ex_de = _norm_text(f[10])
        ex_en = _norm_text(f[11])
        story = _norm_text(f[16])
        mnem = _norm_text(f[17])
        if ex_de:
            clean_ex_de.add(ex_de)
            clean_ex_de_8g |= _ngrams(ex_de, 8)
        if ex_en:
            clean_ex_en.add(ex_en)
        if len(story) >= 25:
            clean_stories.add(story)
            clean_story_8g |= _ngrams(story, 8)
        if len(mnem) >= 15:
            clean_mnem.add(mnem)

    with zipfile.ZipFile(APKG_PATH) as zf:
        clean_media_hashes = {hashlib.sha256(zf.read(zi.filename)).hexdigest() for zi in zf.infolist() if zi.filename.isdigit()}

    anki_builtin_classes = {"card", "nightMode"}
    clean_css = "\n".join(m.get("css", "") for m in models.values())
    clean_css_classes = set(re.findall(r"\.([a-zA-Z_-][a-zA-Z0-9_-]*)", clean_css))

    comparisons: dict[str, Any] = {}
    with tempfile.TemporaryDirectory() as td_s:
        td = Path(td_s)
        for apkg_name in ["deck.apkg", "english-deutsch-compounds.apkg", "compounds-test.apkg"]:
            tp = TAINTED_DIR / apkg_name
            if not tp.exists():
                continue
            t_guids, t_fields, t_media, t_css, decomp_ok = _extract_tainted_apkg(tp, td)
            t_all_norm: set[str] = set()
            t_all_8g: set[tuple[str, ...]] = set()
            for row in t_fields:
                for cell in row:
                    n = _norm_text(cell)
                    if n:
                        t_all_norm.add(n)
                        if len(n.split()) >= 8:
                            t_all_8g |= _ngrams(n, 8)

            t_css_classes = set(re.findall(r"\.([a-zA-Z_-][a-zA-Z0-9_-]*)", "\n".join(t_css)))
            shared_all = sorted(clean_css_classes & t_css_classes)
            shared_custom = sorted((clean_css_classes & t_css_classes) - anki_builtin_classes)

            comparisons[apkg_name] = {
                "tainted_notes": len(t_fields),
                "tainted_media_blobs": len(t_media),
                "media_decompressed_ok": decomp_ok,
                "guid_overlap": len(clean_guids & t_guids),
                "media_sha256_overlap": len(clean_media_hashes & t_media),
                "story_exact_overlap": len(clean_stories & t_all_norm),
                "mnemonic_exact_overlap": len(clean_mnem & t_all_norm),
                "example_de_exact_overlap": len(clean_ex_de & t_all_norm),
                "example_en_exact_overlap": len(clean_ex_en & t_all_norm),
                "example_de_8gram_overlap": len(clean_ex_de_8g & t_all_8g),
                "story_8gram_overlap": len(clean_story_8g & t_all_8g),
                "shared_css_classes_total": len(shared_all),
                "shared_css_classes_non_anki": shared_custom,
            }

        ec_db = TAINTED_DIR / "enrichment_cache.db"
        if ec_db.exists():
            econ = sqlite3.connect(f"file:{ec_db}?mode=ro", uri=True)
            t_stories: set[str] = set()
            t_mnems: set[str] = set()
            for story_raw, mnem_raw in econ.execute("SELECT story, mnemonic FROM enrichments"):
                s = _norm_text(story_raw or "")
                m = _norm_text(mnem_raw or "")
                if len(s) >= 25:
                    t_stories.add(s)
                if len(m) >= 15:
                    t_mnems.add(m)
            econ.close()
            comparisons["enrichment_cache.db"] = {
                "story_exact_overlap_ge25chars": len(clean_stories & t_stories),
                "clean_stories_ge25chars": len(clean_stories),
                "story_overlap_pct": round(100.0 * len(clean_stories & t_stories) / max(1, len(clean_stories)), 2),
                "mnemonic_exact_overlap_ge15chars": len(clean_mnem & t_mnems),
            }

        log_p = TAINTED_DIR / "full_build.log"
        if log_p.exists():
            log_txt = log_p.read_text(encoding="utf-8", errors="ignore")
            comparisons["full_build.log"] = {
                "size_bytes": log_p.stat().st_size,
                "mentions_author_prototype_script": "enrichment_cache" in log_txt or "english-deutsch-compounds" in log_txt,
            }

    return {
        "tainted_dir_present": True,
        "tainted_files_audited": sorted(comparisons.keys()),
        "repo_forbidden_hits": repo_hits,
        "comparisons": comparisons,
    }


def run_all() -> dict[str, Any]:
    plan_obj = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
    plan_items = plan_obj["items"]

    with tempfile.TemporaryDirectory() as td_s:
        con, decks, models = _load_apkg_db(APKG_PATH, Path(td_s))
        try:
            results = {
                "meta": {
                    "repo": str(REPO),
                    "data_dir": str(DATA_DIR),
                    "tainted_dir": str(TAINTED_DIR),
                    "head_commit": _git_lines(["rev-parse", "--short", "HEAD"])[0],
                },
                "C01_stale_urls": check_c01_stale_urls(con, decks, models),
                "C02_attributions": check_c02_attributions(decks, models),
                "C03_markdown_rendering": check_c03_markdown_rendering(),
                "C04_line_citations": check_c04_line_citations(),
                "C05_code_doc_parity": check_c05_code_doc_parity(plan_items, con),
                "C06_compound_wall_svg": check_c06_compound_wall_svg(plan_items),
                "C07_excluded_root_contradictions": check_c07_excluded_root_contradictions(plan_items, con),
                "C08_apkg_metrics": check_c08_apkg_metrics(plan_obj, con, decks, models),
                "C09_screenshot_cards": check_c09_screenshot_cards(plan_items, con),
                "C10_learner_leakage": check_c10_learner_leakage(),
                "C11_doc_architecture": check_c11_doc_architecture(),
                "C12_glossary_avoid": check_c12_glossary_avoid(),
                "C13_git_history": check_c13_git_history(),
                "C14_clean_room": check_c14_clean_room(con, models),
            }
        finally:
            con.close()
    return results


def _print_summary(res: dict[str, Any]) -> None:
    print(f"=== Ticket #7 Deterministic Audit ({res['meta']['head_commit']}) ===")
    c1 = res["C01_stale_urls"]
    print(
        f"[C01 Stale URLs] tracked={c1['tracked_stale_count']} "
        f"(meta_spec={len(c1['meta_spec_citations'])}), "
        f"apkg_deck_links={c1['apkg_deck_desc_total_links']} across {len(c1['apkg_deck_desc_hits'])} decks, "
        f"apkg_models={len(c1['apkg_model_hits'])}, apkg_notes={c1['apkg_note_hits']}"
    )
    c2 = res["C02_attributions"]
    print(
        f"[C02 Attributions] missing={c2['missing_by_target']} | "
        f"tqdm_in_lock={c2['tqdm_in_uv_lock']} tqdm_in_license={c2['tqdm_disclosed_in_license_md']} | "
        f"deck_in_license={c2['deck_yaml_scope_in_license_md']} | "
        f"github_twitter_clause={c2['wordfreq_github_twitter_post_sale_clause_in_notice_md']} | "
        f"gbooks_link_in_apkg={c2['google_books_ngrams_hyperlinked_in_apkg_deck_desc']}"
    )
    c3 = res["C03_markdown_rendering"]
    print(f"[C03 Markdown] files={c3['md_files_checked']} broken_tables={len(c3['broken_tables'])} broken_links={len(c3['broken_links'])}")
    for bt in c3["broken_tables"]:
        print(f"   table: {bt['file']}:{bt['line']} expected={bt['expected_cols']} actual={bt['actual_cols']}")
    c4 = res["C04_line_citations"]
    print(f"[C04 Line Citations] total={c4['total_citations']} out_of_bounds={len(c4['out_of_bounds'])} imprecise={len(c4['imprecise_ranges'])}")
    for oob in c4["out_of_bounds"]:
        print(f"   OOB: {oob['doc']}:{oob['doc_line']} -> {oob['citation']} (file has {oob['file_lines']} lines, omitted={oob['omitted_referenced_helpers']})")
    for imp in c4["imprecise_ranges"]:
        print(f"   IMPRECISE: {imp['doc']}:{imp['doc_line']} -> {imp['citation']} ({imp['issue']}: {imp['note']})")
    c5 = res["C05_code_doc_parity"]
    print(
        f"[C05 Code-Doc Parity] LOC={c5['total_loc']} ({c5['py_file_count']} files) | "
        f"cli_backend={c5['cli_generate_audio_backend_default']} pkg_audio={c5['cli_package_apkg_audio_dir_default']} | "
        f"early_in_compounds={c5['early_rank_cutoff_in_compounds_py']} early_in_order={c5['early_rank_cutoff_in_order_py']} | "
        f"enrich_noun_guard={c5['enrich_gender_leak_noun_only_guard']} | "
        f"dual_aux_apkg={c5['dual_aux_apkg_counts']} | "
        f"cont_run_all={c5['cache_longest_continuous_run_all_rows']} in_plan={c5['cache_longest_continuous_run_in_plan_rows']} ({c5['cache_longest_continuous_run_s_per_word']} s/w)"
    )
    c6 = res["C06_compound_wall_svg"]
    print(
        f"[C06 SVG Chart] P1={c6['panel1_total_cards']} {c6['panel1_totals']} (match={c6['panel1_matches_plan_1_5000']}, red_shadowed={len(c6['panel1_red_shadowed_amber_cards'])}) | "
        f"P2={c6['panel2_total_cards']} {c6['panel2_totals']} (match_1_5000={c6['panel2_matches_plan_1_5000']}) | "
        f"truncated_5001_5157={c6['truncated_tail_total']} {c6['truncated_tail_5001_5157']} | "
        f"legend_amber={c6['legend_claimed_amber_cards']} true_skipped={c6['true_skipped_cards_total']} | "
        f"callout_clearance={c6['callout_min_vertical_clearance_px']}px"
    )
    c7 = res["C07_excluded_root_contradictions"]
    print(
        f"[C07 Excluded Roots] readme_standalone={c7['readme_present_as_standalone']} readme_promoted={c7['readme_promoted_as_prereq']} | "
        f"all_20_fossils_promoted_or_added={c7['opaque_fossil_roots_promoted_or_added']}"
    )
    c8 = res["C08_apkg_metrics"]
    print(
        f"[C08 .apkg Metrics] {c8['notes_total']} notes, {c8['cards_total']} cards ({c8['cards_rec']} Rec + {c8['cards_prod']} Prod), "
        f"{c8['apkg_mib']} MiB, {c8['mp3_total']} MP3s ({c8['mp3_mib']} MiB) | "
        f"lead_time={c8['lead_time_min']}..{c8['lead_time_max']} (med {c8['lead_time_median']}, sub80={c8['lead_time_sub_80_total']}: "
        f"{c8['lead_time_sub_80_near_a1_floor']} floor + {c8['lead_time_sub_80_mid_late_deck']} mid/late) | "
        f"orphan_StorySource={c8['orphan_story_source_with_empty_story']} | "
        f"first250: freq<=250={c8['first_250_freq_rank_le_250']}, core={c8['first_250_origin_core']}, exact={c8['first_250_exact_pos']} | "
        f"prod_afmt_is_prereq={c8['prod_afmt_has_is_prereq']}"
    )
    c9 = res["C09_screenshot_cards"]
    print(f"[C09 Screenshot Cards] checked={c9['featured_cards_checked']} with_defects={c9['cards_with_defects']}")
    c10 = res["C10_learner_leakage"]
    print(f"[C10 Learner Leakage] hits={c10['leak_count']}")
    c11 = res["C11_doc_architecture"]
    print(
        f"[C11 Doc Architecture] readme_links_req/gloss/adr="
        f"{c11['readme_links_requirements']}/{c11['readme_links_glossary']}/{c11['readme_links_adr']} | "
        f"tech_links_req/gloss/adr="
        f"{c11['technical_links_requirements']}/{c11['technical_links_glossary']}/{c11['technical_links_adr']} | "
        f"recursive_added_roots_gap={c11['order_py_disables_recursive_added_roots'] and c11['requirements_mandates_recursive_added_roots']}"
    )
    c12 = res["C12_glossary_avoid"]
    print(
        f"[C12 Glossary Avoid] terms_defined={c12['glossary_avoid_terms_defined']} | "
        f"dev_auditor={c12['dev_auditor_counts']} | "
        f"learner_info={c12['learner_informational_counts']} | legal_info={c12['legal_informational_counts']}"
    )
    c13 = res["C13_git_history"]
    print(
        f"[C13 Git History] commits={c13['commits_audited']} "
        f"license_or_url_issues={c13['commits_with_license_or_url_issues']} "
        f"clean_room_violations={c13['commits_with_clean_room_violations']}"
    )
    c14 = res["C14_clean_room"]
    print(
        f"[C14 Clean-Room] tainted_present={c14['tainted_dir_present']} "
        f"files_audited={c14.get('tainted_files_audited')} "
        f"repo_forbidden_hits={len(c14['repo_forbidden_hits'])}"
    )
    if c14.get("comparisons"):
        d = c14["comparisons"].get("deck.apkg", {})
        print(
            f"   vs deck.apkg: guid={d.get('guid_overlap')} media={d.get('media_sha256_overlap')} "
            f"story={d.get('story_exact_overlap')} mnem={d.get('mnemonic_exact_overlap')} "
            f"ex_de={d.get('example_de_exact_overlap')} ex_de_8g={d.get('example_de_8gram_overlap')} "
            f"story_8g={d.get('story_8gram_overlap')} custom_css={len(d.get('shared_css_classes_non_anki', []))}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Deterministic audit for Ticket #7")
    parser.add_argument("--json", action="store_true", help="Output full JSON report")
    args = parser.parse_args()
    results = run_all()
    if args.json:
        print(json.dumps(results, indent=2, ensure_ascii=False))
    else:
        _print_summary(results)
    return 0


if __name__ == "__main__":
    sys.exit(main())
