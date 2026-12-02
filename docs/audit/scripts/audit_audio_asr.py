#!/usr/bin/env python3
"""Deterministic local German ASR, acoustic, and audio pipeline audit for Ticket #9.

Strictly read-only on repository code and shipped data. Resumable eval caches
(extracted MP3s, acoustics JSONL, local MLX ASR JSONLs) are stored strictly under
`<DATA_DIR>/eval/asr/` (gitignored).

Usage:
  # Full 100% local acoustic + primary ASR + second-opinion ASR run (MLX venv):
  data/tts_test_venv/bin/python docs/audit/scripts/audit_audio_asr.py --run-asr

  # Instant deterministic analysis from cached local ASR + acoustics + repo/apkg:
  uv run python docs/audit/scripts/audit_audio_asr.py --analyze-only
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import html
import json
import math
from pathlib import Path
import re
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
import unicodedata
from typing import Any
import zipfile

REPO = Path(__file__).resolve().parents[3]
SRC_DIR = REPO / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

DATA_DIR = REPO / "data"
if not (DATA_DIR / "german-5000-roots-first.apkg").exists():
    _fallback = REPO.parent / "repo" / "data"
    if (_fallback / "german-5000-roots-first.apkg").exists():
        DATA_DIR = _fallback

APKG_PATH = DATA_DIR / "german-5000-roots-first.apkg"
PLAN_PATH = DATA_DIR / "plan_5000.json"
WIKI_DB_PATH = DATA_DIR / "wiktionary_v2.db"
CACHE_DB_PATH = DATA_DIR / "clean_content_cache.db"
AUDIO_CACHE_DIR = DATA_DIR / "audio_cache_qwen3_080x"
VOICES_DIR = DATA_DIR / "voices"
EVAL_DIR = DATA_DIR / "eval" / "asr"
CLIPS_DIR = EVAL_DIR / "clips"
ACOUSTICS_JSONL = EVAL_DIR / "acoustics.jsonl"
ASR_TURBO_JSONL = EVAL_DIR / "asr_turbo.jsonl"
ASR_V3_JSONL = EVAL_DIR / "asr_v3_second_opinion.jsonl"
ASR_V3_125X_JSONL = EVAL_DIR / "asr_v3_125x_check.jsonl"

PRIMARY_ASR_MODEL = "primeline/whisper-large-v3-turbo-german"
SECOND_OPINION_ASR_MODEL = "primeline/whisper-large-v3-german"

from anki_german.audio import (  # noqa: E402
    DEFAULT_AUDIO_DIR,
    DEFAULT_VOICE_PATH,
    prepare_tts_text,
)

_SOUND_RE = re.compile(r"\[sound:([^\]]+)\]")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_PUNCT_STRIP_RE = re.compile(r"[^\wäöüßÄÖÜ]+|_", re.UNICODE)
_WS_RE = re.compile(r"\s+")

_WHISPER_HALLUCINATION_PHRASES = (
    "untertitel",
    "amara.org",
    "vielen dank fürs zuschauen",
    "abonniert",
    "bis zum nächsten mal",
    "copyright",
    "wdr",
    "zdf",
)

# ---------------------------------------------------------------------------
# Audited German ASR Homophone & Orthographic Equivalence Tables (REQ-AUDI-03)
# ---------------------------------------------------------------------------
# Audited by 3 independent verifiers. Strict lexical homophones share identical
# Standard Bundesdeutsch IPA. Vowel-length minimal pairs (in/ihn, im/ihm,
# Start/Staat, tun/Ton, Schluss/Schloss, Gruß/Gross, unterliegen/unterlegen,
# quellen/quälen, beinhalten/Bein halten, Harz/Herz, legt/liegt, Nachtisch/
# Nachttisch) are STRICTLY EXCLUDED.

STRICT_HOMOPHONE_SETS: tuple[frozenset[str], ...] = (
    # Core high-frequency lexical homophones (identical Standard Bundesdeutsch IPA)
    frozenset({"das", "dass"}),
    frozenset({"seid", "seit"}),
    frozenset({"wider", "wieder"}),
    frozenset({"war", "wahr"}),
    frozenset({"viel", "fiel"}),
    frozenset({"mal", "mahl"}),
    frozenset({"mehr", "meer"}),
    frozenset({"man", "mann"}),
    frozenset({"wer", "wehr"}),
    frozenset({"wird", "wirt"}),
    frozenset({"stadt", "statt"}),
    frozenset({"tod", "tot"}),
    frozenset({"rein", "rhein", "rain"}),
    frozenset({"heute", "häute"}),
    # Length-marking h / ie / exact letter-name homophones
    frozenset({"lehre", "leere"}),
    frozenset({"lehren", "leeren"}),
    frozenset({"wahren", "waren"}),
    frozenset({"währen", "wären"}),
    frozenset({"lies", "ließ", "liess"}),
    frozenset({"leihen", "laien"}),
    frozenset({"eh", "e"}),
    frozenset({"es", "s"}),
    frozenset({"oh", "o"}),
    frozenset({"weh", "w"}),
    frozenset({"lid", "lied"}),
    frozenset({"stil", "stiel"}),
    frozenset({"mine", "miene"}),
    frozenset({"wal", "wahl"}),
    frozenset({"ware", "wahre"}),
    frozenset({"malen", "mahlen"}),
    frozenset({"boot", "bot"}),
    frozenset({"sohle", "sole"}),
    frozenset({"waage", "wage"}),
    # Auslautverhärtung & short ä/e homophones (identical /ɛ/ or devoiced coda)
    frozenset({"grad", "grat"}),
    frozenset({"rad", "rat"}),
    frozenset({"bad", "bat"}),
    frozenset({"bund", "bunt"}),
    frozenset({"blog", "block"}),
    frozenset({"wende", "wände"}),
    frozenset({"fälle", "felle"}),
    frozenset({"ställe", "stelle"}),
    frozenset({"lärche", "lerche"}),
    frozenset({"seite", "saite"}),
    frozenset({"weise", "waise"}),
    frozenset({"laib", "leib"}),
    frozenset({"ferse", "verse"}),
    frozenset({"leuten", "läuten"}),
    frozenset({"rechten", "rächten"}),
    # Loanword / Duden orthographic doublets (identical Bundesdeutsch IPA)
    frozenset({"club", "klub"}),
    frozenset({"house", "haus"}),
    frozenset({"stopp", "stop"}),
    frozenset({"fantasie", "phantasie"}),
    frozenset({"fantastisch", "phantastisch"}),
    frozenset({"potenzial", "potential"}),
)

# Explicitly separated regional long ä/e mergers (/ɛː/ ~ /eː/ in Northern/Central
# Bundesdeutsch) and isolated-word vocalized -er/-r near-homophone ASR conflations.
# Logged in their own audited category (`regional_or_near_homophone_asr`) rather
# than silently merged into strict IPA homophones.
REGIONAL_OR_NEAR_HOMOPHONE_SETS: tuple[frozenset[str], ...] = (
    frozenset({"gewähr", "gewehr"}),
    frozenset({"gewähren", "gewehren"}),
    frozenset({"ähre", "ehre"}),
    frozenset({"bären", "beeren"}),
    frozenset({"jener", "jena"}),
    frozenset({"bord", "board"}),
    frozenset({"nah", "na"}),
)

_STRICT_HOMOPHONE_INDEX: dict[str, frozenset[str]] = {}
for _grp in STRICT_HOMOPHONE_SETS:
    for _tok in _grp:
        _STRICT_HOMOPHONE_INDEX[_tok] = _grp

_REGIONAL_HOMOPHONE_INDEX: dict[str, frozenset[str]] = {}
for _grp in REGIONAL_OR_NEAR_HOMOPHONE_SETS:
    for _tok in _grp:
        _REGIONAL_HOMOPHONE_INDEX[_tok] = _grp

# German spoken numbers <-> ASR digit outputs
_DIGIT_TO_GERMAN: dict[str, str] = {
    "0": "null",
    "1": "eins",
    "2": "zwei",
    "3": "drei",
    "4": "vier",
    "5": "fünf",
    "6": "sechs",
    "7": "sieben",
    "8": "acht",
    "9": "neun",
    "10": "zehn",
    "11": "elf",
    "12": "zwölf",
    "20": "zwanzig",
    "30": "dreißig",
    "40": "vierzig",
    "50": "fünfzig",
    "60": "sechzig",
    "70": "siebzig",
    "80": "achtzig",
    "90": "neunzig",
    "100": "hundert",
    "1000": "tausend",
}

_ORDINAL_DIGIT_TO_GERMAN: dict[str, set[str]] = {
    "1.": {"erste", "erster", "ersten", "erstes"},
    "2.": {"zweite", "zweiter", "zweiten", "zweites"},
    "3.": {"dritte", "dritter", "dritten", "drittes"},
    "4.": {"vierte", "vierter", "vierten", "viertes"},
    "5.": {"fünfte", "fünfter", "fünften", "fünftes"},
    "6.": {"sechste", "sechster", "sechsten", "sechstes"},
    "7.": {"siebte", "siebter", "siebten", "siebtes"},
    "8.": {"achte", "achter", "achten", "achtes"},
    "9.": {"neunte", "neunter", "neunten", "neuntes"},
    "10.": {"zehnte", "zehnter", "zehnten", "zehntes"},
}

# Explicit Duden orthographic compound/hyphenation spacing doublets (strictly
# excluding phonetically/morphologically distinct splits like `beinhalten` vs `Bein halten`!)
_ALLOWED_SPACING_PAIRS: tuple[tuple[str, str], ...] = (
    ("zurzeit", "zur zeit"),
    ("zweimal", "zwei mal"),
    ("zugute", "zu gute"),
    ("soweit", "so weit"),
    ("zuhören", "zu hören"),
    ("weitaus", "weit aus"),
    ("zukommen", "zu kommen"),
    ("sodass", "so dass"),
    ("soviel", "so viel"),
    ("zuschauen", "zu schauen"),
    ("solange", "so lange"),
    ("zurecht rücken", "zurechtrücken"),
    ("bio produkten", "bioprodukten"),
    ("ein hundert", "einhundert"),
    ("mithilfe", "mit hilfe"),
    ("kennenzulernen", "kennen zu lernen"),
    ("homeoffice", "home office"),
    ("nochmal", "noch mal"),
    ("promille wert", "promillewert"),
    ("klimaschutz förderung", "klimaschutzförderung"),
    ("extra käse", "extrakäse"),
    ("extra zimmer", "extrazimmer"),
    ("umso", "um so"),
    ("erstmal", "erst mal"),
    ("wlans", "w lans"),
    ("informatik kurses", "informatikkurses"),
    ("internet angebot", "internetangebot"),
    ("weiter lesen", "weiterlesen"),
    ("bekanntgegeben", "bekannt gegeben"),
    ("hinzu bestellen", "hinzubestellen"),
    ("software programmen", "softwareprogrammen"),
    ("genauso", "genau so"),
)

# ASR continuous-speech phrase-fusion artifacts (not Duden doublets, tracked transparently)
_ASR_PHRASE_FUSION_PAIRS: tuple[tuple[str, str], ...] = (
    ("morgen sport", "morgensport"),
    ("fremden stadt", "fremdenstadt"),
)

# Article + initial /v,f/ noun liaison pairs where both Whisper models fused
# `die <Noun>` into a single German word (`die Version` -> `Diversion`, etc.)
_ARTICLE_NOUN_LIAISON_PAIRS: set[tuple[str, str]] = {
    ("die version", "diversion"),
    ("die vision", "division"),
    ("die fusion", "diffusion"),
    ("die wiese", "devise"),
    ("die wiese", "divise"),
}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def quick_basic_norm(text: str) -> str:
    """NFC + lowercase + strip punctuation/underscores + collapse spaces (preserves ß)."""
    s = unicodedata.normalize("NFC", text or "").lower()
    s = _PUNCT_STRIP_RE.sub(" ", s)
    return _WS_RE.sub(" ", s).strip()


def norm_with_ss_fold(text: str) -> str:
    return quick_basic_norm(text).replace("ß", "ss")


def edit_distance(seq_a: list[str], seq_b: list[str]) -> int:
    m, n = len(seq_a), len(seq_b)
    dp = list(range(n + 1))
    for i in range(1, m + 1):
        prev = dp[0]
        dp[0] = i
        for j in range(1, n + 1):
            cur = dp[j]
            cost = 0 if seq_a[i - 1] == seq_b[j - 1] else 1
            dp[j] = min(dp[j] + 1, dp[j - 1] + 1, prev + cost)
            prev = cur
    return dp[n]


def compute_wer(ref: str, hyp: str, *, fold_ss: bool = False) -> float:
    r_toks = (norm_with_ss_fold(ref) if fold_ss else quick_basic_norm(ref)).split()
    h_toks = (norm_with_ss_fold(hyp) if fold_ss else quick_basic_norm(hyp)).split()
    if not r_toks:
        return 0.0 if not h_toks else 1.0
    return edit_distance(r_toks, h_toks) / float(len(r_toks))


def tokens_homophone_equal(exp_tok: str, hyp_tok: str, *, allow_regional: bool = False) -> bool:
    e = exp_tok.replace("ß", "ss")
    h = hyp_tok.replace("ß", "ss")
    if e == h:
        return True
    if h in _DIGIT_TO_GERMAN and _DIGIT_TO_GERMAN[h].replace("ß", "ss") == e:
        return True
    if e in _DIGIT_TO_GERMAN and _DIGIT_TO_GERMAN[e].replace("ß", "ss") == h:
        return True
    grp = _STRICT_HOMOPHONE_INDEX.get(exp_tok) or _STRICT_HOMOPHONE_INDEX.get(e)
    if grp and (hyp_tok in grp or h in grp):
        return True
    if allow_regional:
        rgrp = _REGIONAL_HOMOPHONE_INDEX.get(exp_tok) or _REGIONAL_HOMOPHONE_INDEX.get(e)
        if rgrp and (hyp_tok in rgrp or h in rgrp):
            return True
    return False


def _canonicalize_spacing(text_norm_ss: str, pairs: tuple[tuple[str, str], ...]) -> str:
    """Apply all whitelisted spacing pairs using word boundaries (handles multi-span sentences)."""
    out = text_norm_ss
    for canonical, alt in pairs:
        out = re.sub(rf"\b{re.escape(alt)}\b", canonical, out)
    return _WS_RE.sub(" ", out).strip()


def is_allowed_spacing_only(exp_norm_ss: str, hyp_norm_ss: str, *, include_fusions: bool = False) -> bool:
    if exp_norm_ss == hyp_norm_ss:
        return True
    pairs = _ALLOWED_SPACING_PAIRS + (_ASR_PHRASE_FUSION_PAIRS if include_fusions else ())
    c_exp = _canonicalize_spacing(exp_norm_ss, pairs)
    c_hyp = _canonicalize_spacing(hyp_norm_ss, pairs)
    if c_exp == c_hyp:
        return True
    # Also handle spacing + strict homophone for `sodass` <-> `so das`
    if "sodass" in exp_norm_ss and "so das" in hyp_norm_ss:
        h_hom = re.sub(r"\bso das\b", "so dass", hyp_norm_ss)
        if _canonicalize_spacing(h_hom, pairs) == c_exp:
            return True
    return False


def is_digit_ordinal_only(exp_raw: str, hyp_raw: str) -> bool:
    """True if the only difference between exp and hyp is German word <-> digit/ordinal."""
    e_norm = norm_with_ss_fold(exp_raw)
    h_low = unicodedata.normalize("NFC", hyp_raw or "").lower().strip()
    if h_low in _ORDINAL_DIGIT_TO_GERMAN and e_norm in _ORDINAL_DIGIT_TO_GERMAN[h_low]:
        return True
    e_low = unicodedata.normalize("NFC", exp_raw or "").lower().strip()
    if e_low in _ORDINAL_DIGIT_TO_GERMAN and norm_with_ss_fold(hyp_raw) in _ORDINAL_DIGIT_TO_GERMAN[e_low]:
        return True
    for dig_ord, words in _ORDINAL_DIGIT_TO_GERMAN.items():
        if dig_ord in h_low:
            for w in words:
                if w in e_norm and norm_with_ss_fold(h_low.replace(dig_ord, w)) == e_norm:
                    return True
    e_toks = e_norm.split()
    h_toks = norm_with_ss_fold(hyp_raw).split()
    if len(e_toks) == len(h_toks):
        if all(
            et == ht
            or (ht in _DIGIT_TO_GERMAN and _DIGIT_TO_GERMAN[ht].replace("ß", "ss") == et)
            or (et in _DIGIT_TO_GERMAN and _DIGIT_TO_GERMAN[et].replace("ß", "ss") == ht)
            for et, ht in zip(e_toks, h_toks)
        ):
            return True
    return False


def load_apkg_manifest_and_notes() -> tuple[dict[str, str], list[dict[str, str]], dict[str, dict[str, Any]]]:
    """Read media manifest, all 5,157 notes, and clip->metadata map directly from shipped .apkg."""
    plan_by_key: dict[str, dict[str, Any]] = {}
    if PLAN_PATH.exists():
        plan = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
        for it in plan.get("items", []):
            plan_by_key[it["canonical_key"]] = it

    with zipfile.ZipFile(APKG_PATH, "r") as zf:
        media_map: dict[str, str] = json.loads(zf.read("media").decode("utf-8"))
        db_bytes = zf.read("collection.anki2")

    with tempfile.NamedTemporaryFile(suffix=".anki2") as tf:
        tf.write(db_bytes)
        tf.flush()
        con = sqlite3.connect(tf.name)
        models = json.loads(con.execute("SELECT models FROM col").fetchone()[0])
        model_fields = {
            int(mid): [f["name"] for f in sorted(m["flds"], key=lambda x: x["ord"])]
            for mid, m in models.items()
        }
        rows = con.execute("SELECT id, guid, mid, flds, tags FROM notes ORDER BY id ASC").fetchall()
        con.close()

    notes: list[dict[str, str]] = []
    clip_meta: dict[str, dict[str, Any]] = {}

    for nid, guid, mid, flds_str, tags in rows:
        fnames = model_fields[mid]
        vals = flds_str.split("\x1f")
        fmap = {name: (vals[i] if i < len(vals) else "") for i, name in enumerate(fnames)}
        fmap["_nid"] = str(nid)
        fmap["_guid"] = str(guid)
        fmap["_tags"] = str(tags)
        ckey = html.unescape(fmap.get("CanonicalKey", "")).strip()
        fmap["_ckey"] = ckey
        pit = plan_by_key.get(ckey, {})
        fmap["_tts_word"] = pit.get("tts_word") or html.unescape(fmap.get("Word", "")).replace("·", "")
        fmap["_plan_item"] = pit  # type: ignore[assignment]
        notes.append(fmap)

        wm = _SOUND_RE.search(fmap.get("WordAudio", ""))
        if wm:
            wf = wm.group(1)
            raw_word = fmap["_tts_word"]
            tts_word = prepare_tts_text(raw_word, ensure_period=True)
            entry = clip_meta.setdefault(
                wf,
                {"file": wf, "kind": "word", "tts_text": tts_word, "raw_texts": [], "notes": []},
            )
            if raw_word not in entry["raw_texts"]:
                entry["raw_texts"].append(raw_word)
            entry["notes"].append(
                {
                    "queue_id": fmap.get("QueueID", ""),
                    "ckey": ckey,
                    "word": html.unescape(fmap.get("Word", "")),
                    "word_sub": html.unescape(fmap.get("WordSub", "")),
                    "pos": html.unescape(fmap.get("POS", "")),
                    "tts_word": raw_word,
                    "ipa": html.unescape(fmap.get("IPA", "")),
                }
            )

        sm = _SOUND_RE.search(fmap.get("SentenceAudio", ""))
        if sm:
            sf = sm.group(1)
            raw_ex = fmap.get("ExampleDE", "")
            raw_ex_plain = html.unescape(_HTML_TAG_RE.sub("", raw_ex)).replace("·", "").strip()
            tts_ex = prepare_tts_text(raw_ex, ensure_period=True)
            entry = clip_meta.setdefault(
                sf,
                {"file": sf, "kind": "sent", "tts_text": tts_ex, "raw_texts": [], "notes": []},
            )
            if raw_ex_plain not in entry["raw_texts"]:
                entry["raw_texts"].append(raw_ex_plain)
            entry["notes"].append(
                {
                    "queue_id": fmap.get("QueueID", ""),
                    "ckey": ckey,
                    "word": html.unescape(fmap.get("Word", "")),
                    "example_de": raw_ex,
                    "example_de_plain": raw_ex_plain,
                    "example_en": html.unescape(fmap.get("ExampleEN", "")),
                }
            )

    return media_map, notes, clip_meta


def extract_all_clips(media_map: dict[str, str]) -> dict[str, tuple[Path, int, str]]:
    CLIPS_DIR.mkdir(parents=True, exist_ok=True)
    result: dict[str, tuple[Path, int, str]] = {}
    extracted_new = 0
    with zipfile.ZipFile(APKG_PATH, "r") as zf:
        for zip_idx, fname in sorted(media_map.items(), key=lambda kv: kv[1]):
            out_path = CLIPS_DIR / fname
            zi = zf.getinfo(zip_idx)
            if not out_path.exists() or out_path.stat().st_size != zi.file_size:
                raw = zf.read(zip_idx)
                out_path.write_bytes(raw)
                extracted_new += 1
                digest = sha256_bytes(raw)
                sz = len(raw)
            else:
                sz = out_path.stat().st_size
                digest = sha256_file(out_path)
            result[fname] = (out_path, sz, digest)
    print(f"[extract] {len(result)} clips verified in {CLIPS_DIR} ({extracted_new} newly extracted)", flush=True)
    return result


def compute_acoustics_for_clip(fname: str, kind: str, path: Path, size_bytes: int, digest: str) -> dict[str, Any]:
    import miniaudio  # type: ignore[import-not-found]
    import numpy as np  # type: ignore[import-not-found]

    try:
        dec = miniaudio.decode_file(
            str(path),
            output_format=miniaudio.SampleFormat.FLOAT32,
            nchannels=1,
            sample_rate=22050,
        )
        arr = np.frombuffer(dec.samples, dtype=np.float32)
        sr = int(dec.sample_rate)
    except Exception as exc:
        return {"file": fname, "kind": kind, "bytes": size_bytes, "sha256": digest, "decode_error": str(exc)}

    n = int(arr.size)
    dur_s = n / float(sr) if sr > 0 else 0.0
    if n == 0:
        return {
            "file": fname,
            "kind": kind,
            "bytes": size_bytes,
            "sha256": digest,
            "sample_rate": sr,
            "duration_s": 0.0,
            "rms": 0.0,
            "rms_dbfs": -120.0,
            "peak": 0.0,
            "peak_dbfs": -120.0,
            "decode_error": "zero_samples",
        }

    abs_arr = np.abs(arr)
    rms = float(np.sqrt(np.mean(arr.astype(np.float64) ** 2)))
    peak = float(np.max(abs_arr))
    rms_dbfs = 20.0 * math.log10(max(rms, 1e-12))
    peak_dbfs = 20.0 * math.log10(max(peak, 1e-12))
    clipped_99 = int(np.sum(abs_arr >= 0.99))
    clipped_999 = int(np.sum(abs_arr >= 0.999))

    frame_len = max(1, int(sr * 0.010))
    n_frames = n // frame_len
    if n_frames > 0:
        frames = arr[: n_frames * frame_len].reshape(n_frames, frame_len)
        frame_rms = np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1))
        active = np.where(frame_rms >= 0.0056234)[0]
        if active.size > 0:
            first_act = int(active[0])
            last_act = int(active[-1])
            leading_sil_ms = first_act * 10.0
            trailing_sil_ms = (n_frames - 1 - last_act) * 10.0
            speech_dur_s = (last_act - first_act + 1) * 0.010
            inner_sil = frame_rms[first_act : last_act + 1] < 0.0056234
            max_run = 0
            cur = 0
            for flag in inner_sil:
                if flag:
                    cur += 1
                    if cur > max_run:
                        max_run = cur
                else:
                    cur = 0
            max_internal_sil_ms = max_run * 10.0
            active_rms = float(np.sqrt(np.mean(frame_rms[first_act : last_act + 1] ** 2)))
            active_rms_dbfs = 20.0 * math.log10(max(active_rms, 1e-12))
            tail_start = max(first_act, last_act - 1)
            speech_tail_rms = float(np.sqrt(np.mean(frame_rms[tail_start : last_act + 1] ** 2)))
            speech_tail_dbfs = 20.0 * math.log10(max(speech_tail_rms, 1e-12))
        else:
            leading_sil_ms = dur_s * 1000.0
            trailing_sil_ms = dur_s * 1000.0
            speech_dur_s = 0.0
            max_internal_sil_ms = dur_s * 1000.0
            active_rms_dbfs = -120.0
            speech_tail_dbfs = -120.0
    else:
        leading_sil_ms = trailing_sil_ms = max_internal_sil_ms = 0.0
        speech_dur_s = dur_s
        active_rms_dbfs = speech_tail_dbfs = rms_dbfs

    edge_n = min(n, int(sr * 0.020))
    first_20_dbfs = 20.0 * math.log10(max(float(np.sqrt(np.mean(arr[:edge_n].astype(np.float64) ** 2))), 1e-12))
    last_20_dbfs = 20.0 * math.log10(max(float(np.sqrt(np.mean(arr[-edge_n:].astype(np.float64) ** 2))), 1e-12))

    return {
        "file": fname,
        "kind": kind,
        "bytes": size_bytes,
        "sha256": digest,
        "sample_rate": sr,
        "duration_s": round(dur_s, 4),
        "rms": round(rms, 6),
        "rms_dbfs": round(rms_dbfs, 2),
        "active_rms_dbfs": round(active_rms_dbfs, 2),
        "peak": round(peak, 6),
        "peak_dbfs": round(peak_dbfs, 2),
        "clipped_99": clipped_99,
        "clipped_999": clipped_999,
        "clipped_frac": round(clipped_999 / float(n), 6),
        "leading_silence_ms": round(leading_sil_ms, 1),
        "trailing_silence_ms": round(trailing_sil_ms, 1),
        "speech_dur_s": round(speech_dur_s, 3),
        "max_internal_silence_ms": round(max_internal_sil_ms, 1),
        "first_20ms_dbfs": round(first_20_dbfs, 2),
        "last_20ms_dbfs": round(last_20_dbfs, 2),
        "speech_tail_dbfs": round(speech_tail_dbfs, 2),
    }


def load_jsonl_by_file(path: Path) -> dict[str, dict[str, Any]]:
    data: dict[str, dict[str, Any]] = {}
    if not path.exists():
        return data
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            data[obj["file"]] = obj
    return data


def run_acoustics(
    clip_files: dict[str, tuple[Path, int, str]],
    clip_meta: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    EVAL_DIR.mkdir(parents=True, exist_ok=True)
    existing = load_jsonl_by_file(ACOUSTICS_JSONL)
    pending = [
        (fname, info)
        for fname, info in sorted(clip_files.items())
        if fname not in existing or existing[fname].get("sha256") != info[2]
    ]
    print(f"[acoustics] total={len(clip_files)}, cached={len(clip_files)-len(pending)}, pending={len(pending)}", flush=True)
    if not pending:
        return existing

    t0 = time.time()
    with ACOUSTICS_JSONL.open("a", encoding="utf-8") as out:
        for idx, (fname, (path, sz, digest)) in enumerate(pending, start=1):
            kind = clip_meta.get(fname, {}).get("kind", "word" if fname.startswith("ag5k_w_") else "sent")
            rec = compute_acoustics_for_clip(fname, kind, path, sz, digest)
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            existing[fname] = rec
            if idx % 2000 == 0 or idx == len(pending):
                out.flush()
                print(f"  [acoustics] {idx}/{len(pending)} in {time.time()-t0:.1f}s", flush=True)
    return existing


def run_local_asr_model(
    model_id: str,
    target_files: list[str],
    clip_files: dict[str, tuple[Path, int, str]],
    clip_meta: dict[str, dict[str, Any]],
    out_jsonl: Path,
) -> dict[str, dict[str, Any]]:
    EVAL_DIR.mkdir(parents=True, exist_ok=True)
    existing = load_jsonl_by_file(out_jsonl)
    pending = [
        fname
        for fname in target_files
        if fname not in existing or existing[fname].get("sha256") != clip_files[fname][2]
    ]
    print(
        f"[asr:{model_id}] target={len(target_files)}, cached={len(target_files)-len(pending)}, pending={len(pending)}",
        flush=True,
    )
    if not pending:
        return existing

    import mlx.core as mx  # type: ignore[import-not-found]
    from mlx_audio.stt.utils import load_model  # type: ignore[import-not-found]

    t_load = time.time()
    model = load_model(model_id)
    print(f"[asr:{model_id}] loaded locally in {time.time()-t_load:.1f}s", flush=True)

    t0 = time.time()
    with out_jsonl.open("a", encoding="utf-8") as out:
        for idx, fname in enumerate(pending, start=1):
            path, _sz, digest = clip_files[fname]
            kind = clip_meta.get(fname, {}).get("kind", "word" if fname.startswith("ag5k_w_") else "sent")
            tc0 = time.time()
            try:
                res = model.generate(
                    str(path),
                    language="de",
                    task="transcribe",
                    temperature=0.0,
                    condition_on_previous_text=False,
                    return_timestamps=False,
                    initial_prompt=None,
                )
                transcript = (res.text or "").strip()
                err = None
            except Exception as exc:
                transcript = ""
                err = str(exc)
            dt = time.time() - tc0
            rec: dict[str, Any] = {
                "file": fname,
                "kind": kind,
                "sha256": digest,
                "model": model_id,
                "transcript": transcript,
                "elapsed_s": round(dt, 4),
            }
            if err:
                rec["error"] = err
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            out.flush()
            existing[fname] = rec

            if idx % 50 == 0:
                mx.clear_cache()
            if idx <= 5 or idx % 250 == 0 or idx == len(pending):
                elapsed = time.time() - t0
                rate = idx / elapsed if elapsed > 0 else 0.0
                eta_min = ((len(pending) - idx) / rate / 60.0) if rate > 0 else 0.0
                mem_gb = mx.get_active_memory() / 1e9
                print(
                    f"  [asr:{model_id}] {idx:>5}/{len(pending)} ({idx/len(pending)*100:5.1f}%) "
                    f"rate={rate:.2f}/s mem={mem_gb:.2f}GB ETA={eta_min:.1f}m",
                    flush=True,
                )
    mx.clear_cache()
    return existing


def select_second_opinion_candidates(
    clip_meta: dict[str, dict[str, Any]],
    acoustics: dict[str, dict[str, Any]],
    turbo_asr: dict[str, dict[str, Any]],
) -> list[str]:
    cands: set[str] = set()
    dual_sep_lemmas = {"umgehen", "wiederholen", "überlegen", "übersetzen"}
    for fname, meta in clip_meta.items():
        for n in meta["notes"]:
            if n["ckey"].split("|")[0] in dual_sep_lemmas:
                cands.add(fname)
        ac = acoustics.get(fname, {})
        if (
            ac.get("decode_error")
            or ac.get("rms_dbfs", -20.0) < -30.0
            or ac.get("rms_dbfs", -20.0) > -10.0
            or ac.get("clipped_999", 0) > 10
            or ac.get("trailing_silence_ms", 150.0) < 100.0
            or ac.get("leading_silence_ms", 40.0) < 10.0
            or ac.get("last_20ms_dbfs", -80.0) > -35.0
            or ac.get("first_20ms_dbfs", -80.0) > -35.0
            or ac.get("speech_dur_s", 1.0) < 0.15
        ):
            cands.add(fname)
        tr = turbo_asr.get(fname, {}).get("transcript", "")
        raw_exp = meta["raw_texts"][0]
        if quick_basic_norm(tr) != quick_basic_norm(meta["tts_text"]) or quick_basic_norm(tr) != quick_basic_norm(raw_exp):
            cands.add(fname)
    return sorted(cands)


# ---------------------------------------------------------------------------
# Deterministic Audit Checks (C01..C10)
# ---------------------------------------------------------------------------


def classify_word_clip(
    fn: str,
    meta: dict[str, Any],
    tr1: str,
    tr2: str | None,
    tr3_125: str | None,
) -> tuple[str, dict[str, Any]]:
    """Classify a single word MP3 comparing against raw uncorrupted tts_word AND prepared tts_text."""
    raw_exp = meta["raw_texts"][0]
    tts_exp = meta["tts_text"]
    n_raw = quick_basic_norm(raw_exp)
    n_tts = quick_basic_norm(tts_exp)
    n1 = quick_basic_norm(tr1)

    info = {
        "file": fn,
        "queue_id": meta["notes"][0]["queue_id"],
        "ckey": meta["notes"][0]["ckey"],
        "raw_exp": raw_exp,
        "tts_exp": tts_exp,
        "t1": tr1,
        "v3": tr2,
        "v3_125": tr3_125,
    }

    if n_raw != n_tts:
        return "tts_text_corruption", info

    if n1 == n_raw:
        if tr2 is None or norm_with_ss_fold(tr2) == norm_with_ss_fold(raw_exp):
            return "exact_match", info
        return "v3_only_t1_match", info

    if norm_with_ss_fold(tr1) == norm_with_ss_fold(raw_exp):
        if tr2 is None or norm_with_ss_fold(tr2) == norm_with_ss_fold(raw_exp):
            return "asr_swiss_ss_artifact", info
        return "v3_only_t1_ss_match", info

    exp_toks = norm_with_ss_fold(raw_exp).split()
    t1_toks = norm_with_ss_fold(tr1).split()

    # Check ungrammatical definite adjectival noun input BEFORE t1_only_v3_match!
    if len(exp_toks) == 2 and exp_toks[0] in {"der", "das"} and (
        (exp_toks[0] == "der" and exp_toks[1].endswith("er") and t1_toks == [exp_toks[0], exp_toks[1][:-1]])
        or (exp_toks[0] == "das" and exp_toks[1].endswith("es") and t1_toks == [exp_toks[0], exp_toks[1][:-1]])
    ):
        return "ungrammatical_input_adjectival_noun", info

    # Article + initial V/F/W noun liaison (`die Version` -> `Diversion`, etc.)
    if (norm_with_ss_fold(raw_exp), norm_with_ss_fold(tr1)) in _ARTICLE_NOUN_LIAISON_PAIRS and (
        tr2 is None or (norm_with_ss_fold(raw_exp), norm_with_ss_fold(tr2)) in _ARTICLE_NOUN_LIAISON_PAIRS
    ):
        return "article_noun_liaison_asr", info

    # Allowed Duden orthographic spacing variant
    if is_allowed_spacing_only(norm_with_ss_fold(raw_exp), norm_with_ss_fold(tr1)) and (
        tr2 is None or is_allowed_spacing_only(norm_with_ss_fold(raw_exp), norm_with_ss_fold(tr2))
    ):
        return "orthographic_spacing_variant", info

    # Digit/ordinal rendering (`vier` <-> `4.`, `elf` <-> `11.`)
    if is_digit_ordinal_only(raw_exp, tr1):
        if tr2 is None or norm_with_ss_fold(tr2) == norm_with_ss_fold(raw_exp) or is_digit_ordinal_only(raw_exp, tr2):
            return "digit_ordinal_variant", info
        return "v3_only_t1_digit_match", info

    # Strict audited homophone allowlist (strict article match required for nouns!)
    def _is_homophone_match(hyp_str: str, *, allow_regional: bool = False) -> bool:
        ht = norm_with_ss_fold(hyp_str).split()
        if len(exp_toks) != len(ht):
            return False
        if len(exp_toks) == 2 and exp_toks[0] in {"der", "die", "das"}:
            return exp_toks[0] == ht[0] and tokens_homophone_equal(exp_toks[1], ht[1], allow_regional=allow_regional)
        return all(tokens_homophone_equal(e, h, allow_regional=allow_regional) for e, h in zip(exp_toks, ht))

    if _is_homophone_match(tr1, allow_regional=False) and (
        tr2 is None or _is_homophone_match(tr2, allow_regional=False) or norm_with_ss_fold(tr2) == norm_with_ss_fold(raw_exp)
    ):
        return "homophone_allowlisted", info

    if _is_homophone_match(tr1, allow_regional=True) and (
        tr2 is None or _is_homophone_match(tr2, allow_regional=True) or norm_with_ss_fold(tr2) == norm_with_ss_fold(raw_exp)
    ):
        return "regional_or_near_homophone_asr", info

    # Single-model T1-only mismatch resolved cleanly by full 32-layer V3 (including digit/ordinal match)
    if tr2 is not None and (
        norm_with_ss_fold(tr2) == norm_with_ss_fold(raw_exp) or is_digit_ordinal_only(raw_exp, tr2)
    ):
        return "t1_only_v3_match", info

    # 0.80x slow-speech artifact cleared at 1.25x speed by V3
    if tr3_125 is not None and (
        norm_with_ss_fold(tr3_125) == norm_with_ss_fold(raw_exp)
        or _is_homophone_match(tr3_125, allow_regional=False)
        or is_digit_ordinal_only(raw_exp, tr3_125)
    ):
        return "slow_080x_cleared_at_125x", info

    return "confirmed_both_asr_mismatch", info


def classify_sent_clip(
    fn: str,
    meta: dict[str, Any],
    tr1: str,
    tr2: str | None,
    tr3_125: str | None,
) -> tuple[str, dict[str, Any]]:
    raw_exp = meta["raw_texts"][0]
    tts_exp = meta["tts_text"]
    n_raw = quick_basic_norm(raw_exp)
    n_tts = quick_basic_norm(tts_exp)
    n1 = quick_basic_norm(tr1)
    wer_raw_t1 = round(compute_wer(raw_exp, tr1, fold_ss=False), 4)
    wer_ss_t1 = round(compute_wer(raw_exp, tr1, fold_ss=True), 4)
    wer_ss_v3 = round(compute_wer(raw_exp, tr2, fold_ss=True), 4) if tr2 is not None else None

    info = {
        "file": fn,
        "queue_id": meta["notes"][0]["queue_id"],
        "ckey": meta["notes"][0]["ckey"],
        "raw_exp": raw_exp,
        "tts_exp": tts_exp,
        "t1": tr1,
        "v3": tr2,
        "v3_125": tr3_125,
        "wer_raw_t1": wer_raw_t1,
        "wer_ss_t1": wer_ss_t1,
        "wer_ss_v3": wer_ss_v3,
    }

    if "\x7f" in raw_exp or any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in raw_exp):
        return "control_char_corruption", info
    if n_raw != n_tts:
        return "tts_text_corruption", info
    if n1 == n_raw:
        if tr2 is None or norm_with_ss_fold(tr2) == norm_with_ss_fold(raw_exp):
            return "exact_match", info
        return "v3_only_t1_match", info
    if norm_with_ss_fold(tr1) == norm_with_ss_fold(raw_exp):
        if tr2 is None or norm_with_ss_fold(tr2) == norm_with_ss_fold(raw_exp):
            return "asr_swiss_ss_artifact", info
        if is_allowed_spacing_only(norm_with_ss_fold(raw_exp), norm_with_ss_fold(tr2)):
            return "orthographic_spacing_variant", info
        return "v3_only_t1_ss_match", info
    if is_allowed_spacing_only(norm_with_ss_fold(raw_exp), norm_with_ss_fold(tr1)) and (
        tr2 is None or is_allowed_spacing_only(norm_with_ss_fold(raw_exp), norm_with_ss_fold(tr2))
    ):
        return "orthographic_spacing_variant", info
    if is_allowed_spacing_only(norm_with_ss_fold(raw_exp), norm_with_ss_fold(tr1), include_fusions=True) and (
        tr2 is None or is_allowed_spacing_only(norm_with_ss_fold(raw_exp), norm_with_ss_fold(tr2), include_fusions=True)
    ):
        return "asr_phrase_fusion_variant", info
    if is_digit_ordinal_only(raw_exp, tr1) and (
        tr2 is None or norm_with_ss_fold(tr2) == norm_with_ss_fold(raw_exp) or is_digit_ordinal_only(raw_exp, tr2)
    ):
        return "digit_ordinal_variant", info

    def _sent_homophone_only(hyp_str: str, *, allow_regional: bool = False) -> bool:
        et = norm_with_ss_fold(raw_exp).split()
        ht = norm_with_ss_fold(hyp_str).split()
        return len(et) == len(ht) and all(tokens_homophone_equal(a, b, allow_regional=allow_regional) for a, b in zip(et, ht))

    if _sent_homophone_only(tr1, allow_regional=False) and (
        tr2 is None or _sent_homophone_only(tr2, allow_regional=False) or norm_with_ss_fold(tr2) == norm_with_ss_fold(raw_exp)
    ):
        return "homophone_or_doublet_variant", info

    if _sent_homophone_only(tr1, allow_regional=True) and (
        tr2 is None or _sent_homophone_only(tr2, allow_regional=True) or norm_with_ss_fold(tr2) == norm_with_ss_fold(raw_exp)
    ):
        return "regional_or_near_homophone_asr", info

    if tr2 is not None and (
        norm_with_ss_fold(tr2) == norm_with_ss_fold(raw_exp) or is_digit_ordinal_only(raw_exp, tr2)
    ):
        return "t1_only_v3_match", info

    if tr3_125 is not None and (
        norm_with_ss_fold(tr3_125) == norm_with_ss_fold(raw_exp)
        or _sent_homophone_only(tr3_125, allow_regional=False)
        or is_digit_ordinal_only(raw_exp, tr3_125)
    ):
        return "slow_080x_cleared_at_125x", info

    return "confirmed_both_asr_mismatch", info


def _detect_plural_only_wrong_article_nouns(notes: list[dict[str, str]]) -> list[dict[str, str]]:
    """Dynamically identify plural-only nouns synthesized with a singular article (der/das)."""
    wiki_plural_only: set[str] = set()
    if WIKI_DB_PATH.exists():
        con = sqlite3.connect(f"file:{WIKI_DB_PATH}?mode=ro", uri=True)
        by_word: dict[str, list[set[str]]] = defaultdict(list)
        for word, all_sense_tags in con.execute(
            "SELECT word, all_sense_tags FROM entries WHERE pos='noun' AND is_inflection_only=0"
        ):
            ast = set(json.loads(all_sense_tags or "[]"))
            if "form-of" not in ast:
                by_word[word].append(ast)
        con.close()
        for word, tag_sets in by_word.items():
            # True plural-only noun: every non-form-of noun entry has 'plural' or 'plural-only' on all senses
            if tag_sets and all(("plural-only" in ts or "plural" in ts) for ts in tag_sets):
                wiki_plural_only.add(word)

    out = []
    for n in notes:
        parts = n["_ckey"].split("|")
        if len(parts) != 3 or parts[1] != "noun":
            continue
        lemma, _pos, _gender = parts
        tw = n["_tts_word"]
        if not tw.startswith(("der ", "das ")):
            continue
        if lemma in wiki_plural_only:
            out.append(
                {
                    "queue_id": n["QueueID"],
                    "ckey": n["_ckey"],
                    "tts_word": tw,
                    "word_sub": n["WordSub"],
                    "audio": n["WordAudio"],
                }
            )
    return out


def run_full_analysis(json_out: Path | None = None) -> dict[str, Any]:
    media_map, notes, clip_meta = load_apkg_manifest_and_notes()
    acoustics = load_jsonl_by_file(ACOUSTICS_JSONL)
    turbo_asr = load_jsonl_by_file(ASR_TURBO_JSONL)
    v3_asr = load_jsonl_by_file(ASR_V3_JSONL)
    v3_125 = load_jsonl_by_file(ASR_V3_125X_JSONL)

    report: dict[str, Any] = {
        "paths": {"repo": str(REPO), "data_dir": str(DATA_DIR), "apkg": str(APKG_PATH)},
        "counts": {
            "notes": len(notes),
            "bundled_media": len(media_map),
            "word_mp3s": sum(1 for v in media_map.values() if v.startswith("ag5k_w_")),
            "sent_mp3s": sum(1 for v in media_map.values() if v.startswith("ag5k_s_")),
            "acoustics_rows": len(acoustics),
            "turbo_asr_rows": len(turbo_asr),
            "v3_second_opinion_rows": len(v3_asr),
            "v3_125x_rows": len(v3_125),
        },
        "checks": {},
    }

    # --- C01: Manifest, bijection, ZIP hygiene, SHA-256 cache parity & drift (REQ-AUDI-01) ---
    with zipfile.ZipFile(APKG_PATH, "r") as zf:
        infos = {zi.filename: zi for zi in zf.infolist()}
        extra_zip = sorted(set(infos.keys()) - set(media_map.keys()) - {"collection.anki2", "media"})
        missing_zip = [f"{k}:{v}" for k, v in media_map.items() if k not in infos]
        small_zip = [f"{v}({infos[k].file_size}B)" for k, v in media_map.items() if k in infos and infos[k].file_size <= 500]
        dup_media_names = len(media_map.values()) - len(set(media_map.values()))
        apkg_sha256_mismatch = 0
        if AUDIO_CACHE_DIR.exists():
            for k, v in media_map.items():
                cp = AUDIO_CACHE_DIR / v
                if not cp.exists() or sha256_bytes(zf.read(k)) != sha256_file(cp):
                    apkg_sha256_mismatch += 1

    cache_mp3s = sorted(p.name for p in AUDIO_CACHE_DIR.glob("*.mp3")) if AUDIO_CACHE_DIR.exists() else []
    bundled_set = set(media_map.values())
    orphan_cache_mp3s = sorted(set(cache_mp3s) - bundled_set)
    shared_words = {fn: [n["ckey"] for n in m["notes"]] for fn, m in clip_meta.items() if m["kind"] == "word" and len(m["notes"]) > 1}
    shared_sents = {fn: [n["ckey"] for n in m["notes"]] for fn, m in clip_meta.items() if m["kind"] == "sent" and len(m["notes"]) > 1}

    report["checks"]["C01_manifest_and_cache"] = {
        "missing_zip_entries": len(missing_zip),
        "extra_zip_entries": len(extra_zip),
        "small_le_500b": len(small_zip),
        "dup_media_names": dup_media_names,
        "apkg_vs_cache_sha256_mismatch": apkg_sha256_mismatch,
        "cache_dir_mp3_count": len(cache_mp3s),
        "cache_dir_orphan_mp3s": len(orphan_cache_mp3s),
        "cache_dir_orphan_words": sum(1 for x in orphan_cache_mp3s if x.startswith("ag5k_w_")),
        "cache_dir_orphan_sents": sum(1 for x in orphan_cache_mp3s if x.startswith("ag5k_s_")),
        "qa_flagged_jsonl_exists": (AUDIO_CACHE_DIR / "qa_flagged.jsonl").exists(),
        "shared_word_mp3s": shared_words,
        "shared_sent_mp3_count": len(shared_sents),
        "shared_sent_extra_refs": sum(len(v) - 1 for v in shared_sents.values()),
    }

    # --- C02: Acoustic checks across all 10,289 clips (REQ-AUDI-01) ---
    decode_errors = [r["file"] for r in acoustics.values() if r.get("decode_error")]
    silent_clips = [r["file"] for r in acoustics.values() if r.get("rms", 1.0) < 0.005]
    very_quiet_clips = [
        {"file": r["file"], "kind": r["kind"], "ckey": clip_meta[r["file"]]["notes"][0]["ckey"], "rms_dbfs": r["rms_dbfs"], "active_rms_dbfs": r["active_rms_dbfs"], "peak_dbfs": r["peak_dbfs"]}
        for r in acoustics.values()
        if r.get("rms_dbfs", 0.0) < -30.0
    ]
    clipped_99 = [r for r in acoustics.values() if r.get("clipped_99", 0) > 0]
    clipped_999 = [
        {"file": r["file"], "kind": r["kind"], "ckey": clip_meta[r["file"]]["notes"][0]["ckey"], "peak": r["peak"], "clipped_999": r["clipped_999"]}
        for r in sorted(acoustics.values(), key=lambda x: (-x.get("clipped_999", 0), -x.get("peak", 0.0)))
        if r.get("clipped_999", 0) > 0
    ]
    # Note: ffmpeg `adelay=40,apad=0.15` forces digital silence at outer 20ms edges, so check pre-pad speech tail energy
    abrupt_pre_pad_tail = [
        {"file": r["file"], "kind": r["kind"], "ckey": clip_meta[r["file"]]["notes"][0]["ckey"], "trailing_silence_ms": r["trailing_silence_ms"], "speech_tail_dbfs": r["speech_tail_dbfs"]}
        for r in acoustics.values()
        if r.get("trailing_silence_ms", 999.0) <= 150.0 and r.get("speech_tail_dbfs", -99.0) > -24.0
    ]

    def _stats(arr: list[float]) -> dict[str, float]:
        s = sorted(arr)
        return {"min": round(s[0], 3), "median": round(float(statistics.median(s)), 3), "max": round(s[-1], 3)}

    w_ac = [r for r in acoustics.values() if r["kind"] == "word"]
    s_ac = [r for r in acoustics.values() if r["kind"] == "sent"]
    report["checks"]["C02_acoustics"] = {
        "total_decoded": len(acoustics),
        "decode_errors": len(decode_errors),
        "silent_clips_rms_lt_0005": len(silent_clips),
        "very_quiet_rms_lt_neg30_dbfs": sorted(very_quiet_clips, key=lambda x: x["rms_dbfs"]),
        "clipped_samples_ge_099_count": len(clipped_99),
        "clipped_samples_ge_0999_count": len(clipped_999),
        "clipped_samples_ge_0999_list": clipped_999,
        "abrupt_pre_pad_tail_count": len(abrupt_pre_pad_tail),
        "abrupt_pre_pad_tail_list": abrupt_pre_pad_tail[:10],
        "word_duration_s": _stats([r["duration_s"] for r in w_ac]) if w_ac else {},
        "word_rms_dbfs": _stats([r["rms_dbfs"] for r in w_ac]) if w_ac else {},
        "sent_duration_s": _stats([r["duration_s"] for r in s_ac]) if s_ac else {},
        "sent_rms_dbfs": _stats([r["rms_dbfs"] for r in s_ac]) if s_ac else {},
    }

    # --- C03: _ABBREV_PATTERNS & prepare_tts_text defects + full-field control-char scan ---
    event_corruptions = []
    dup_trailing_period = []
    ctrl_char_notes = []
    check_fields = ("Word", "Definition", "ExampleDE", "ExampleEN", "Story", "Mnemonic")
    for n in notes:
        q = n["QueueID"]
        ck = n["_ckey"]
        raw_w = n["_tts_word"]
        prep_w = prepare_tts_text(raw_w, ensure_period=True)
        if quick_basic_norm(raw_w) != quick_basic_norm(prep_w):
            event_corruptions.append({"kind": "word", "queue_id": q, "ckey": ck, "raw": raw_w, "prepared": prep_w, "audio": n["WordAudio"]})
        raw_ex_plain = html.unescape(_HTML_TAG_RE.sub("", n["ExampleDE"])).replace("·", "").strip()
        prep_ex = prepare_tts_text(n["ExampleDE"], ensure_period=True)
        if quick_basic_norm(raw_ex_plain) != quick_basic_norm(prep_ex):
            event_corruptions.append({"kind": "sent", "queue_id": q, "ckey": ck, "raw": raw_ex_plain, "prepared": prep_ex, "audio": n["SentenceAudio"]})
        if re.search(r'[.!?][„“”"»«’\')\]].$', prep_ex):
            dup_trailing_period.append({"queue_id": q, "ckey": ck, "raw": raw_ex_plain, "prepared": prep_ex, "audio": n["SentenceAudio"]})
        for fld in check_fields:
            val = html.unescape(_HTML_TAG_RE.sub("", n.get(fld, "")))
            bad_ctrls = [hex(ord(ch)) for ch in val if ord(ch) < 32 or 127 <= ord(ch) <= 159 or ch == "\ufffd"]
            if bad_ctrls:
                ctrl_char_notes.append({"queue_id": q, "ckey": ck, "field": fld, "raw": val, "codes": bad_ctrls, "audio": n["SentenceAudio"]})

    report["checks"]["C03_prepare_tts_and_text"] = {
        "abbrev_corruptions": event_corruptions,
        "duplicate_trailing_period": dup_trailing_period,
        "control_char_in_note_fields": ctrl_char_notes,
    }

    # --- C04: Dual-separability verb collisions & valency (REQ-AUDI-06) ---
    verbs_by_lemma: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for n in notes:
        parts = n["_ckey"].split("|")
        if len(parts) == 3 and parts[1] == "verb":
            verbs_by_lemma[parts[0]].append(
                {
                    "queue_id": n["QueueID"],
                    "ckey": n["_ckey"],
                    "sep": parts[2],
                    "tts_word": n["_tts_word"],
                    "word_audio": _SOUND_RE.search(n["WordAudio"]).group(1) if _SOUND_RE.search(n["WordAudio"]) else "",
                    "sent_audio": _SOUND_RE.search(n["SentenceAudio"]).group(1) if _SOUND_RE.search(n["SentenceAudio"]) else "",
                    "example_de": html.unescape(_HTML_TAG_RE.sub("", n["ExampleDE"])),
                }
            )
    dual_sep_pairs = {k: v for k, v in sorted(verbs_by_lemma.items()) if len(v) > 1}
    colliding_dual_sep = {k: v for k, v in dual_sep_pairs.items() if len({x["word_audio"] for x in v}) < len(v)}
    report["checks"]["C04_dual_separability"] = {
        "dual_sep_pairs_in_deck": dual_sep_pairs,
        "colliding_pairs": list(colliding_dual_sep.keys()),
        "übersetzen_entries_in_deck": verbs_by_lemma.get("übersetzen", []),
    }

    # --- C05: Ungrammatical tts_word MP3s (derived dynamically from morphology + Wiktionary) ---
    adj_noun_bad = []
    for n in notes:
        pit = n.get("_plan_item") or {}
        morph = pit.get("morph") or {}
        ck = n["_ckey"]
        parts = ck.split("|")
        if len(parts) == 3 and parts[1] == "noun":
            lemma, _pos, gender = parts
            tw = n["_tts_word"]
            if morph.get("adjectival") and (
                (gender == "m" and tw == f"der {lemma}." and lemma.endswith("er"))
                or (gender == "n" and tw == f"das {lemma}." and lemma.endswith("es"))
            ):
                adj_noun_bad.append({"queue_id": n["QueueID"], "ckey": ck, "tts_word": tw, "audio": n["WordAudio"]})
    plural_only_wrong_art = _detect_plural_only_wrong_article_nouns(notes)

    report["checks"]["C05_ungrammatical_tts_words"] = {
        "adjectival_noun_strong_definite_count": len(adj_noun_bad),
        "adjectival_noun_list": adj_noun_bad,
        "plural_only_wrong_article_count": len(plural_only_wrong_art),
        "plural_only_wrong_article_list": plural_only_wrong_art,
        "total_ungrammatical_word_mp3s": len(adj_noun_bad) + len(plural_only_wrong_art),
    }

    # --- C06: Cache-key & CLI default audit (REQ-AUDI-07, REQ-CODE-03) ---
    audio_src = (REPO / "src/anki_german/audio.py").read_text(encoding="utf-8")
    cli_src = (REPO / "src/anki_german/cli.py").read_text(encoding="utf-8")
    export_src = (REPO / "src/anki_german/export_apkg.py").read_text(encoding="utf-8")
    verify_src = (REPO / "src/anki_german/verify.py").read_text(encoding="utf-8")

    silence_mp3_bytes = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".mp3") as tf:
            subprocess.run(
                [
                    "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", "-t", "0.01",
                    "-af", "atempo=0.80,volume=+1.4dB,alimiter=limit=0.95,adelay=40,apad=pad_dur=0.15",
                    "-ar", "22050", "-ac", "1", "-codec:a", "libmp3lame", "-b:a", "32k",
                    tf.name,
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=True,
            )
            silence_mp3_bytes = Path(tf.name).stat().st_size
    except Exception:
        pass

    hash_line_m = re.search(r"digest\s*=\s*hashlib\.sha256\((.+)\)\.hexdigest", audio_src)
    report["checks"]["C06_code_cache_cli_defaults"] = {
        "audio_filename_hash_expr": hash_line_m.group(1) if hash_line_m else "",
        "audio_filename_default_voice": "DEFAULT_VOICE_PATH.stem" in audio_src.split("def audio_filename")[1][:200],
        "cli_generate_audio_default_piper": 'default="piper"' in cli_src,
        "cli_package_apkg_default_audio_dir_piper": "default=DEFAULT_AUDIO_DIR" in cli_src,
        "export_apkg_default_voice_piper": "voice_path: Path | None = DEFAULT_VOICE_PATH" in export_src,
        "alimiter_missing_level_false": '"alimiter=limit=0.95"' in audio_src,
        "verify_min_example_rate_098": "min_example_rate: float = 0.98" in verify_src,
        "verify_min_quote_rate_098": "min_quote_rate: float = 0.98" in verify_src,
        "silence_001s_mp3_bytes_bypasses_500b": silence_mp3_bytes,
        "export_apkg_stale_repo_urls": len(re.findall(r"wblakecaldwell/anki-german/blob", export_src)),
    }

    # --- C07: Fresh-clone reproducibility of Qwen3 reference voice (REQ-AUDI-09) ---
    tracked_files = subprocess.run(
        ["git", "-C", str(REPO), "ls-files"],
        stdout=subprocess.PIPE,
        text=True,
        check=True,
    ).stdout.splitlines()
    tracked_voices = [f for f in tracked_files if "qwen3_ref" in f or "voicedesign" in f.lower() or f.endswith(".wav")]
    ref_wav_path = VOICES_DIR / "qwen3_ref_b1_teacher.wav"
    ref_txt_path = VOICES_DIR / "qwen3_ref_b1_teacher.txt"
    qwen_batch_src = audio_src.split("def generate_qwen3_audio_batch")[1] if "def generate_qwen3_audio_batch" in audio_src else ""
    report["checks"]["C07_reproducibility"] = {
        "tracked_voice_or_voicedesign_files": tracked_voices,
        "ref_wav_exists_in_data": ref_wav_path.exists(),
        "ref_wav_bytes": ref_wav_path.stat().st_size if ref_wav_path.exists() else 0,
        "ref_wav_sha256": sha256_file(ref_wav_path) if ref_wav_path.exists() else None,
        "ref_txt_exists_in_data": ref_txt_path.exists(),
        "ref_txt_sha256": sha256_file(ref_txt_path) if ref_txt_path.exists() else None,
        "ref_txt_content": ref_txt_path.read_text(encoding="utf-8").strip() if ref_txt_path.exists() else None,
        "audio_py_verifies_ref_sha256": ("sha256" in qwen_batch_src and "ref_wav" in qwen_batch_src),
    }

    # --- C08 & C09 & C10: Full 100% Local German ASR Classification (5,153w + 5,136s) ---
    word_cats: dict[str, list[dict[str, Any]]] = defaultdict(list)
    sent_cats: dict[str, list[dict[str, Any]]] = defaultdict(list)
    eszett_counts = {"turbo": 0, "v3": 0, "v3_125": 0}
    empty_counts = {"turbo": 0, "v3": 0, "v3_125": 0}
    hallucination_hits = []
    non_latin_hits = []

    for fn, meta in sorted(clip_meta.items()):
        tr1 = turbo_asr.get(fn, {}).get("transcript", "")
        tr2 = v3_asr.get(fn, {}).get("transcript")
        tr3 = v3_125.get(fn, {}).get("v3_125")

        for pass_name, txt in (("turbo", tr1), ("v3", tr2), ("v3_125", tr3)):
            if txt is None:
                continue
            eszett_counts[pass_name] += txt.count("ß")
            if not txt.strip():
                empty_counts[pass_name] += 1
            tl = txt.lower()
            for ph in _WHISPER_HALLUCINATION_PHRASES:
                if ph in tl and ph not in meta["tts_text"].lower():
                    hallucination_hits.append({"file": fn, "pass": pass_name, "phrase": ph, "transcript": txt})
            if re.search(r"[^\x00-\x7fÄÖÜäöüß„“”‚‘’–—…€§°\u00c0-\u024f]", txt):
                non_latin_hits.append({"file": fn, "pass": pass_name, "ckey": meta["notes"][0]["ckey"], "exp": meta["raw_texts"][0], "transcript": txt})

        if meta["kind"] == "word":
            cat, info = classify_word_clip(fn, meta, tr1, tr2, tr3)
            word_cats[cat].append(info)
        else:
            cat, info = classify_sent_clip(fn, meta, tr1, tr2, tr3)
            sent_cats[cat].append(info)

    # Export EVERY non-exact category list transparently to JSON (zero hidden buckets!)
    word_report: dict[str, Any] = {
        "total_words": sum(len(v) for v in word_cats.values()),
        "category_counts": {k: len(v) for k, v in sorted(word_cats.items())},
    }
    for cat, items_list in sorted(word_cats.items()):
        if cat not in {"exact_match", "asr_swiss_ss_artifact"}:
            word_report[cat] = items_list
    report["checks"]["C08_asr_words_5153"] = word_report

    sent_report: dict[str, Any] = {
        "total_sents": sum(len(v) for v in sent_cats.values()),
        "category_counts": {k: len(v) for k, v in sorted(sent_cats.items())},
    }
    for cat, items_list in sorted(sent_cats.items()):
        if cat not in {"exact_match", "asr_swiss_ss_artifact"}:
            sent_report[cat] = items_list
    report["checks"]["C09_asr_sents_5136"] = sent_report

    report["checks"]["C10_asr_global_diagnostics"] = {
        "eszett_emitted_by_pass": eszett_counts,
        "empty_transcripts_by_pass": empty_counts,
        "hallucination_phrase_hits": hallucination_hits,
        "non_latin_transcript_hits": non_latin_hits,
    }

    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    # Crisp stdout summary
    print("=== TICKET #9 DETERMINISTIC AUDIT SUMMARY ===")
    print(f"Notes: {report['counts']['notes']} | Bundled MP3s: {report['counts']['bundled_media']} ({report['counts']['word_mp3s']}w + {report['counts']['sent_mp3s']}s)")
    print(f"Local Coverage: acoustics={report['counts']['acoustics_rows']}, turbo_asr={report['counts']['turbo_asr_rows']}, v3_second_opinion={report['counts']['v3_second_opinion_rows']}, v3_125x={report['counts']['v3_125x_rows']}")
    print(f"C01 Cache/Manifest: apkg_missing={report['checks']['C01_manifest_and_cache']['missing_zip_entries']}, apkg_extra={report['checks']['C01_manifest_and_cache']['extra_zip_entries']}, apkg_sha_diff={apkg_sha256_mismatch}, cache_orphans={report['checks']['C01_manifest_and_cache']['cache_dir_orphan_mp3s']}")
    print(f"C02 Acoustics: decode_err={len(decode_errors)}, silent={len(silent_clips)}, quiet<-30dB={len(very_quiet_clips)}, peak>=0.99={len(clipped_99)}, peak>=0.999={len(clipped_999)}")
    print(f"C03 prepare_tts_text: abbrev_corrupt={len(event_corruptions)}, dup_period={len(dup_trailing_period)}, ctrl_char={len(ctrl_char_notes)}")
    print(f"C04 Dual-sep collisions: {report['checks']['C04_dual_separability']['colliding_pairs']} (pairs in deck: {list(dual_sep_pairs.keys())})")
    print(f"C05 Ungrammatical tts_word MP3s: {report['checks']['C05_ungrammatical_tts_words']['total_ungrammatical_word_mp3s']} ({len(adj_noun_bad)} adj-nouns + {len(plural_only_wrong_art)} plural-only)")
    print(f"C06 Silence 0.01s MP3 bytes: {silence_mp3_bytes} B (bypasses >500 B gate!) | stale URLs: {report['checks']['C06_code_cache_cli_defaults']['export_apkg_stale_repo_urls']}")
    print(f"C07 Tracked ref voice/VoiceDesign files: {len(tracked_voices)}")
    print(f"C08 Word ASR (5,153): {word_report['category_counts']}")
    print(f"C09 Sent ASR (5,136): {sent_report['category_counts']}")
    print(f"C10 Global ASR: ß={eszett_counts}, empty={empty_counts}, hallucinations={len(hallucination_hits)}, non_latin={len(non_latin_hits)}")
    return report


def main() -> None:
    ap = argparse.ArgumentParser(description="Ticket #9 local German ASR, acoustic, and audio pipeline audit")
    ap.add_argument("--run-acoustics", action="store_true", help="Extract MP3s and run acoustic scan on all 10,289 clips")
    ap.add_argument("--run-asr", action="store_true", help="Run acoustics + primary turbo ASR + second-opinion v3 ASR locally")
    ap.add_argument("--run-second-opinion", action="store_true", help="Run second-opinion v3 ASR on flagged clips only")
    ap.add_argument("--analyze-only", action="store_true", help="Analyze cached local ASR/acoustics + repo/apkg invariants")
    ap.add_argument("--json-out", type=Path, default=None, help="Optional JSON summary output path (keep under data/eval/)")
    args = ap.parse_args()

    media_map, notes, clip_meta = load_apkg_manifest_and_notes()

    if args.run_acoustics or args.run_asr or args.run_second_opinion:
        clip_files = extract_all_clips(media_map)
        acoustics = run_acoustics(clip_files, clip_meta)
        if args.run_asr:
            all_files = sorted(clip_files.keys())
            turbo_asr = run_local_asr_model(PRIMARY_ASR_MODEL, all_files, clip_files, clip_meta, ASR_TURBO_JSONL)
            cands = select_second_opinion_candidates(clip_meta, acoustics, turbo_asr)
            print(f"[second-opinion] selected {len(cands)} candidate clips for {SECOND_OPINION_ASR_MODEL}", flush=True)
            run_local_asr_model(SECOND_OPINION_ASR_MODEL, cands, clip_files, clip_meta, ASR_V3_JSONL)
        elif args.run_second_opinion:
            turbo_asr = load_jsonl_by_file(ASR_TURBO_JSONL)
            cands = select_second_opinion_candidates(clip_meta, acoustics, turbo_asr)
            print(f"[second-opinion] selected {len(cands)} candidate clips for {SECOND_OPINION_ASR_MODEL}", flush=True)
            run_local_asr_model(SECOND_OPINION_ASR_MODEL, cands, clip_files, clip_meta, ASR_V3_JSONL)

    if args.analyze_only or not (args.run_acoustics or args.run_asr or args.run_second_opinion):
        run_full_analysis(json_out=args.json_out)


if __name__ == "__main__":
    main()
