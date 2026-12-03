"""End-to-end release verification for the clean-room German 5,000 .apkg and repository hygiene."""

from __future__ import annotations

from dataclasses import dataclass, field
import html
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile
from typing import Any
import zipfile

from anki_german.enrich import (
    check_example_de_html,
    resolve_etymology_context,
    verify_example_de,
    verify_quote,
)
from anki_german.order import PlanBundle, verify_order_invariants
from anki_german.wiktionary import WiktionaryIndex

_SOUND_TAG_RE = re.compile(r"\[sound:([^\]]+)\]")


@dataclass
class VerificationReport:
    passed: bool
    stats: dict[str, Any] = field(default_factory=dict)
    failures: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _iter_repo_text_files(repo_root: Path) -> list[Path]:
    """Return git-tracked text files under repo_root (falling back to filtered rglob if not a git repo)."""
    skip_suffixes = {".pyc", ".pyo", ".onnx", ".mp3", ".wav", ".db", ".apkg", ".gz", ".png", ".jpg", ".pt", ".bin"}
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "ls-files", "-z"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        )
        files = []
        for raw_rel in proc.stdout.decode("utf-8", "ignore").split("\x00"):
            if not raw_rel:
                continue
            p = repo_root / raw_rel
            if p.is_file() and p.suffix.lower() not in skip_suffixes:
                files.append(p)
        return files
    except Exception:
        skip_dirs = {".git", ".venv", "data", "__pycache__", ".pytest_cache", ".ruff_cache"}
        out: list[Path] = []
        for p in repo_root.rglob("*"):
            if any(part in skip_dirs for part in p.parts):
                continue
            if p.is_file() and p.suffix.lower() not in skip_suffixes:
                out.append(p)
        return out


def verify_release(
    apkg_path: Path,
    *,
    plan_path: Path | None = None,
    wiktionary_db: Path | None = None,
    repo_root: Path | None = None,
    forbidden_patterns: tuple[str, ...] = (),
    max_size_mb: float = 220.0,
    min_example_rate: float = 0.98,
    min_quote_rate: float = 0.98,
    require_audio: bool = True,
) -> VerificationReport:
    """Verify every release invariant on a built .apkg archive."""
    failures: list[str] = []
    warnings: list[str] = []
    stats: dict[str, Any] = {}

    if not apkg_path.exists():
        return VerificationReport(passed=False, failures=[f"Missing .apkg: {apkg_path}"])

    size_bytes = apkg_path.stat().st_size
    size_mb = size_bytes / (1024 * 1024)
    stats["apkg_mb"] = round(size_mb, 2)
    if size_mb >= max_size_mb:
        failures.append(f".apkg size {size_mb:.2f} MB exceeds {max_size_mb:.0f} MB limit")

    # 1. Inspect ZIP archive, media manifest, and media sizes
    with zipfile.ZipFile(apkg_path, "r") as zf:
        infos = {zi.filename: zi for zi in zf.infolist()}
        if "collection.anki2" not in infos:
            failures.append("Missing collection.anki2 in .apkg")
            return VerificationReport(passed=False, stats=stats, failures=failures)
        if "media" not in infos:
            failures.append("Missing media manifest in .apkg")
            return VerificationReport(passed=False, stats=stats, failures=failures)

        media_map: dict[str, str] = json.loads(zf.read("media").decode("utf-8"))
        bundled_media_names: set[str] = set()
        small_media: list[str] = []
        missing_zip_entries: list[str] = []

        for idx_str, fname in media_map.items():
            bundled_media_names.add(fname)
            zi = infos.get(idx_str)
            if zi is None:
                missing_zip_entries.append(f"{idx_str}:{fname}")
            elif zi.file_size <= 500:
                small_media.append(f"{fname} ({zi.file_size}B)")

        if missing_zip_entries:
            failures.append(
                f"{len(missing_zip_entries)} media manifest entries missing from zip: {missing_zip_entries[:5]}"
            )
        if small_media:
            failures.append(
                f"{len(small_media)} bundled media files <= 500 bytes: {small_media[:5]}"
            )

        db_bytes = zf.read("collection.anki2")

    # 2. Inspect SQLite notes, cards, decks, scheduling, GUIDs, fields, HTML, and [sound:...] bijection
    with tempfile.NamedTemporaryFile(suffix=".anki2") as tmp:
        tmp.write(db_bytes)
        tmp.flush()
        con = sqlite3.connect(tmp.name)

        models_json, decks_json = con.execute("SELECT models, decks FROM col").fetchone()
        models = json.loads(models_json)
        decks = json.loads(decks_json)
        model_fields: dict[int, list[str]] = {}
        for mid_str, m in models.items():
            model_fields[int(mid_str)] = [f["name"] for f in sorted(m["flds"], key=lambda x: x["ord"])]

        notes_rows = con.execute("SELECT id, guid, mid, flds, tags FROM notes ORDER BY id ASC").fetchall()
        cards_rows = con.execute(
            "SELECT id, nid, did, ord, type, queue, due, reps, lapses FROM cards ORDER BY did ASC, due ASC, id ASC"
        ).fetchall()
        revlog_count = con.execute("SELECT COUNT(*) FROM revlog").fetchone()[0]
        con.close()

    stats["notes"] = len(notes_rows)
    stats["cards"] = len(cards_rows)
    stats["media_files"] = len(bundled_media_names)
    stats["revlog_rows"] = revlog_count
    if revlog_count > 0:
        failures.append(f"Found {revlog_count} non-empty revlog rows in release .apkg")

    # Check 0 duplicate GUIDs
    guids = [r[1] for r in notes_rows]
    dup_guids = len(guids) - len(set(guids))
    stats["duplicate_guids"] = dup_guids
    if dup_guids > 0:
        failures.append(f"Found {dup_guids} duplicate note GUIDs")

    # Check subdecks, sequential due, clean new-card scheduling, and ord->subdeck assignment
    dues_by_did: dict[int, list[int]] = {}
    ords_by_did: dict[int, set[int]] = {}
    recog_due_by_nid: dict[int, int] = {}
    dirty_cards = 0
    for _cid, nid, did, ord_, ctype, queue, due, reps, lapses in cards_rows:
        dues_by_did.setdefault(did, []).append(due)
        ords_by_did.setdefault(did, set()).add(ord_)
        if ord_ == 0:
            recog_due_by_nid[nid] = due
        if (ctype, queue, reps, lapses) != (0, 0, 0, 0):
            dirty_cards += 1

    stats["dirty_scheduling_cards"] = dirty_cards
    if dirty_cards > 0:
        failures.append(f"Found {dirty_cards} cards with non-new scheduling state (type/queue/reps/lapses != 0)")

    non_seq_decks = 0
    for did, dues in dues_by_did.items():
        expected = list(range(1, len(dues) + 1))
        if dues != expected:
            non_seq_decks += 1
            failures.append(f"Deck {did} cards.due is not sequential 1..{len(dues)}")
        dname = decks.get(str(did), {}).get("name", "")
        if dname.endswith("::01 Recognition") and ords_by_did.get(did) != {0}:
            failures.append(f"Recognition subdeck {dname!r} contains unexpected template ords: {ords_by_did.get(did)}")
        if dname.endswith("::02 Production") and ords_by_did.get(did) != {1}:
            failures.append(f"Production subdeck {dname!r} contains unexpected template ords: {ords_by_did.get(did)}")
    stats["subdecks_checked"] = len(dues_by_did)
    stats["non_sequential_decks"] = non_seq_decks
    if len(dues_by_did) != 2:
        failures.append(f"Expected 2 populated subdecks (Recognition + Production), found {len(dues_by_did)}")

    # Parse notes into dicts by CanonicalKey
    referenced_media: set[str] = set()
    empty_word = 0
    empty_pos = 0
    empty_ckey = 0
    empty_def = 0
    empty_ex_de = 0
    empty_ex_en = 0
    empty_word_audio = 0
    empty_sent_audio = 0
    bad_example_html: list[str] = []
    expected_prod_cards = 0
    dup_sort_field = 0
    seen_sort: set[str] = set()
    note_by_ckey: dict[str, dict[str, str]] = {}
    apkg_pos_by_ckey: dict[str, int] = {}
    apkg_due_by_ckey: dict[str, int] = {}

    for pos, (nid, _guid, mid, flds_str, _tags) in enumerate(notes_rows, start=1):
        fnames = model_fields.get(mid, [])
        vals = flds_str.split("\x1f")
        fmap = {name: (vals[i] if i < len(vals) else "") for i, name in enumerate(fnames)}

        sort_val = vals[0] if vals else ""
        if sort_val in seen_sort:
            dup_sort_field += 1
        seen_sort.add(sort_val)

        if not fmap.get("Word", "").strip():
            empty_word += 1
        if not fmap.get("POS", "").strip():
            empty_pos += 1
        if not fmap.get("Definition", "").strip():
            empty_def += 1
        raw_ex_de = fmap.get("ExampleDE", "")
        if not raw_ex_de.strip():
            empty_ex_de += 1
        else:
            ok_html, reason_html = check_example_de_html(raw_ex_de)
            if not ok_html:
                bad_example_html.append(f"{fmap.get('CanonicalKey', '?')}: {reason_html} ({raw_ex_de})")
        if not fmap.get("ExampleEN", "").strip():
            empty_ex_en += 1
        if require_audio:
            if not fmap.get("WordAudio", "").strip():
                empty_word_audio += 1
            if not fmap.get("SentenceAudio", "").strip():
                empty_sent_audio += 1
        if fmap.get("MakeProd", "").strip():
            expected_prod_cards += 1

        for fld_val in vals:
            for m in _SOUND_TAG_RE.finditer(fld_val):
                referenced_media.add(m.group(1))

        ckey = html.unescape(fmap.get("CanonicalKey", "").strip())
        if not ckey:
            empty_ckey += 1
        else:
            note_by_ckey[ckey] = fmap
            apkg_pos_by_ckey[ckey] = pos
            if nid in recog_due_by_nid:
                apkg_due_by_ckey[ckey] = recog_due_by_nid[nid]

    stats["duplicate_sort_fields"] = dup_sort_field
    stats["empty_word"] = empty_word
    stats["empty_pos"] = empty_pos
    stats["empty_canonical_key"] = empty_ckey
    stats["empty_definition"] = empty_def
    stats["empty_example_de"] = empty_ex_de
    stats["empty_example_en"] = empty_ex_en
    stats["empty_word_audio"] = empty_word_audio
    stats["empty_sentence_audio"] = empty_sent_audio
    stats["malformed_example_html"] = len(bad_example_html)
    stats["expected_prod_cards"] = expected_prod_cards

    if dup_sort_field > 0:
        failures.append(f"Found {dup_sort_field} duplicate Field-0 QueueID sort keys")
    if empty_word > 0:
        failures.append(f"Found {empty_word} notes with empty Word")
    if empty_pos > 0:
        failures.append(f"Found {empty_pos} notes with empty POS")
    if empty_ckey > 0:
        failures.append(f"Found {empty_ckey} notes with empty CanonicalKey")
    if empty_def > 0:
        failures.append(f"Found {empty_def} notes with empty Definition")
    if empty_ex_de > 0:
        failures.append(f"Found {empty_ex_de} notes with empty ExampleDE")
    if empty_ex_en > 0:
        failures.append(f"Found {empty_ex_en} notes with empty ExampleEN")
    if empty_word_audio > 0:
        failures.append(f"Found {empty_word_audio} notes with empty WordAudio")
    if empty_sent_audio > 0:
        failures.append(f"Found {empty_sent_audio} notes with empty SentenceAudio")
    if bad_example_html:
        failures.append(f"Found {len(bad_example_html)} notes with malformed ExampleDE HTML: {bad_example_html[:5]}")

    expected_total_cards = len(notes_rows) + expected_prod_cards
    if len(cards_rows) != expected_total_cards:
        failures.append(
            f"Card count mismatch: found {len(cards_rows)}, expected {expected_total_cards} "
            f"({len(notes_rows)} Recognition + {expected_prod_cards} Production)"
        )

    # Check 100% bijection between [sound:...] tags and bundled media
    missing_refs = referenced_media - bundled_media_names
    orphan_media = bundled_media_names - referenced_media
    stats["referenced_media"] = len(referenced_media)
    stats["missing_media_refs"] = len(missing_refs)
    stats["orphan_media_files"] = len(orphan_media)
    if require_audio and len(notes_rows) > 0 and len(bundled_media_names) == 0:
        failures.append("No audio files bundled in .apkg")
    if missing_refs:
        failures.append(f"{len(missing_refs)} [sound:...] references missing from bundle: {sorted(missing_refs)[:5]}")
    if orphan_media:
        failures.append(f"{len(orphan_media)} bundled media files not referenced by any note: {sorted(orphan_media)[:5]}")

    # 3. Verify plan parity, topological invariants (on both notes and cards.due), ExampleDE, and quote QA
    if plan_path is not None and plan_path.exists():
        bundle = PlanBundle.load(plan_path)
        plan_ok, plan_viols = verify_order_invariants(bundle)
        stats["plan_violations"] = len(plan_viols)
        if not plan_ok:
            failures.append(f"Plan topological invariant check failed ({len(plan_viols)}): {plan_viols[:5]}")

        plan_keys = {item.canonical_key for item in bundle.items}
        apkg_keys = set(note_by_ckey.keys())
        missing_plan_notes = sorted(plan_keys - apkg_keys)
        extra_apkg_notes = sorted(apkg_keys - plan_keys)
        stats["missing_plan_notes"] = len(missing_plan_notes)
        stats["extra_apkg_notes"] = len(extra_apkg_notes)
        if missing_plan_notes:
            failures.append(
                f"Missing {len(missing_plan_notes)} planned notes from .apkg: {missing_plan_notes[:5]}"
            )
        if extra_apkg_notes:
            failures.append(
                f"Found {len(extra_apkg_notes)} unexpected notes in .apkg not in plan: {extra_apkg_notes[:5]}"
            )

        # Check topological order directly on both note insertion order and Recognition cards.due!
        apkg_topo_viols = 0
        apkg_due_topo_viols = 0
        for item in bundle.items:
            p_self = apkg_pos_by_ckey.get(item.canonical_key)
            d_self = apkg_due_by_ckey.get(item.canonical_key)
            if p_self is None:
                continue
            for pk in item.prereq_keys:
                p_pre = apkg_pos_by_ckey.get(pk)
                if p_pre is None or p_pre >= p_self:
                    apkg_topo_viols += 1
                d_pre = apkg_due_by_ckey.get(pk)
                if d_self is not None and (d_pre is None or d_pre >= d_self):
                    apkg_due_topo_viols += 1
        stats["apkg_topo_violations"] = apkg_topo_viols
        stats["apkg_due_topo_violations"] = apkg_due_topo_viols
        if apkg_topo_viols > 0:
            failures.append(f"Found {apkg_topo_viols} topological violations in .apkg note order")
        if apkg_due_topo_viols > 0:
            failures.append(f"Found {apkg_due_topo_viols} topological violations in Recognition cards.due order")

        wiki = WiktionaryIndex(wiktionary_db) if (wiktionary_db and wiktionary_db.exists()) else None
        try:
            ex_checked = 0
            ex_pass = 0
            ex_fail_samples: list[str] = []
            q_checked = 0
            q_pass = 0
            stories_shipped = 0
            unverified_shipped_stories = 0

            for item in bundle.items:
                fmap = note_by_ckey.get(item.canonical_key)
                if fmap is None:
                    continue
                raw_ex_de = fmap.get("ExampleDE", "")
                ex_checked += 1
                ok_ex, reason_ex = verify_example_de(item, raw_ex_de, wiki)
                if ok_ex:
                    ex_pass += 1
                elif len(ex_fail_samples) < 10:
                    ex_fail_samples.append(f"{item.canonical_key}: {reason_ex} ({raw_ex_de})")

                story = html.unescape(fmap.get("Story", ""))
                story_src = html.unescape(fmap.get("StorySource", ""))
                if story.strip():
                    stories_shipped += 1
                etym_ctx = resolve_etymology_context(item, wiki)
                q_checked += 1
                ok_q, _reason_q = verify_quote(story_src, etym_ctx, story=story, kind=item.kind)
                if ok_q:
                    q_pass += 1
                elif story.strip():
                    unverified_shipped_stories += 1

            if ex_checked:
                ex_rate = ex_pass / ex_checked
                stats["example_pass_rate"] = round(ex_rate, 4)
                stats["example_pass"] = ex_pass
                stats["example_total"] = ex_checked
                if ex_rate < min_example_rate:
                    failures.append(
                        f"ExampleDE presence pass rate {ex_rate:.2%} < {min_example_rate:.0%} (samples: {ex_fail_samples[:5]})"
                    )
            if q_checked:
                q_rate = q_pass / q_checked
                stats["stories_shipped"] = stories_shipped
                stats["quote_pass_rate"] = round(q_rate, 4)
                stats["unverified_shipped_stories"] = unverified_shipped_stories
                if unverified_shipped_stories > 0:
                    failures.append(f"Found {unverified_shipped_stories} unverified stories shipped in .apkg!")
                if q_rate < min_quote_rate:
                    failures.append(f"Quote verification pass rate {q_rate:.2%} < {min_quote_rate:.0%}")
        finally:
            if wiki is not None:
                wiki.close()

    # 4. Optional repo hygiene check for caller-supplied forbidden regex patterns across tracked repo files
    if repo_root is not None and repo_root.exists() and forbidden_patterns:
        compiled = [(pat, re.compile(pat)) for pat in forbidden_patterns]
        hits: list[str] = []
        for path in _iter_repo_text_files(repo_root):
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            for pat_str, pat_re in compiled:
                if pat_re.search(text):
                    hits.append(f"{path.relative_to(repo_root)}:{pat_str}")
        stats["repo_cleanroom_violations"] = len(hits)
        if hits:
            failures.append(f"Clean-room repo check found forbidden references: {hits[:10]}")

    return VerificationReport(
        passed=(len(failures) == 0),
        stats=stats,
        failures=failures,
        warnings=warnings,
    )
