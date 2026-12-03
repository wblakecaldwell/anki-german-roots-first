"""German audio synthesis pipeline powered by Qwen3-TTS (Apache 2.0 MLX)."""

from __future__ import annotations

import contextlib
import hashlib
import html
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from array import array
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Qwen3-TTS 1.7B-Base-8bit (Apple Silicon MLX, Apache 2.0) defaults
DEFAULT_QWEN3_MODEL_ID = "mlx-community/Qwen3-TTS-12Hz-1.7B-Base-8bit"
DEFAULT_QWEN3_MODEL_REVISION = "e7dd0585652209fa0d7783659aad4e8a324de11c"
DEFAULT_QWEN3_VOICEDESIGN_MODEL_ID = (
    "mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign-8bit"
)
DEFAULT_QWEN3_VOICEDESIGN_REVISION = "f90d617701d9f7f4ca499291e0b57f2b3c2fd2ee"
DEFAULT_QWEN3_REF_WAV = Path("assets/voices/qwen3_ref_b1_teacher.wav")
DEFAULT_QWEN3_REF_TEXT = Path("assets/voices/qwen3_ref_b1_teacher.txt")
EXPECTED_QWEN3_REF_WAV_SHA256 = (
    "a30dc755fc6e20afe0a75aa260d9b1806f8dedee46a258a673553627a0037dda"
)
EXPECTED_QWEN3_REF_TEXT_SHA256 = (
    "9eb9aae72a2f00cbc66e720198cbb800f1ad9c288bcbaf8686f4535a6f147301"
)
DEFAULT_QWEN3_AUDIO_DIR = Path("data/audio_cache_qwen3_080x")
DEFAULT_QWEN3_VOICE_ID = "qwen3_ref_b1_teacher_080x"
DEFAULT_QWEN3_TEMPO = 0.80


def sha256_file(path: Path) -> str:
    """Compute hex SHA-256 digest of a file on disk."""
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def resolve_reference_voice_paths(
    ref_wav: Path = DEFAULT_QWEN3_REF_WAV,
    ref_text_path: Path = DEFAULT_QWEN3_REF_TEXT,
) -> tuple[Path, Path]:
    """Resolve committed reference voice paths relative to CWD or repository root."""
    repo_root = Path(__file__).resolve().parents[2]
    resolved_wav = Path(ref_wav)
    if not resolved_wav.exists() and not resolved_wav.is_absolute():
        candidate = repo_root / resolved_wav
        if candidate.exists():
            resolved_wav = candidate
    resolved_txt = Path(ref_text_path)
    if not resolved_txt.exists() and not resolved_txt.is_absolute():
        candidate = repo_root / resolved_txt
        if candidate.exists():
            resolved_txt = candidate
    return resolved_wav, resolved_txt


def verify_reference_voice(
    ref_wav: Path = DEFAULT_QWEN3_REF_WAV,
    ref_text_path: Path = DEFAULT_QWEN3_REF_TEXT,
    *,
    expected_wav_sha256: str | None = None,
    expected_text_sha256: str | None = None,
) -> tuple[str, str]:
    """Verify Qwen3 reference voice WAV + transcript exist and match expected SHA-256 digests.

    When loading the default committed `qwen3_ref_b1_teacher.wav` / `.txt`, enforces the
    canonical `REQ-AUDI-09` SHA-256 digests automatically unless explicitly overridden.
    Returns `(wav_sha256, ref_text_stripped)`.
    """
    wav_path, txt_path = resolve_reference_voice_paths(ref_wav, ref_text_path)
    if not wav_path.is_file():
        raise FileNotFoundError(f"Missing Qwen3 reference audio WAV: {wav_path}")
    if not txt_path.is_file():
        raise FileNotFoundError(f"Missing Qwen3 reference transcript: {txt_path}")

    default_wav, default_txt = resolve_reference_voice_paths()
    if expected_wav_sha256 is None and wav_path.resolve() == default_wav.resolve():
        expected_wav_sha256 = EXPECTED_QWEN3_REF_WAV_SHA256
    if expected_text_sha256 is None and txt_path.resolve() == default_txt.resolve():
        expected_text_sha256 = EXPECTED_QWEN3_REF_TEXT_SHA256

    actual_wav_sha = sha256_file(wav_path)
    if expected_wav_sha256 is not None and actual_wav_sha != expected_wav_sha256:
        raise ValueError(
            f"Reference WAV SHA-256 mismatch for {wav_path}: "
            f"expected {expected_wav_sha256}, got {actual_wav_sha}"
        )

    actual_txt_sha = sha256_file(txt_path)
    if expected_text_sha256 is not None and actual_txt_sha != expected_text_sha256:
        raise ValueError(
            f"Reference transcript SHA-256 mismatch for {txt_path}: "
            f"expected {expected_text_sha256}, got {actual_txt_sha}"
        )

    ref_text = txt_path.read_text(encoding="utf-8").strip()
    if not ref_text:
        raise ValueError(f"Reference transcript is empty: {txt_path}")
    return actual_wav_sha, ref_text


FFMPEG_BIN = shutil.which("ffmpeg") or (
    "/opt/homebrew/bin/ffmpeg"
    if Path("/opt/homebrew/bin/ffmpeg").exists()
    else "ffmpeg"
)

_HTML_TAG_RE = re.compile(r"</?[a-zA-Z][^>]*>")
_MD_BOLD_RE = re.compile(r"\*\*([^*\n]+)\*\*")
_MD_ITALIC_RE = re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ufffd]")
_WS_RE = re.compile(r"\s+")
_VOL_MEAN_RE = re.compile(r"mean_volume:\s*([-+]?\d+(?:\.\d+)?)\s*dB")
_VOL_MAX_RE = re.compile(r"max_volume:\s*([-+]?\d+(?:\.\d+)?)\s*dB")
_ALPHA_RE = re.compile(r"[A-Za-zÄÖÜäöüß0-9]")
_TRAILING_CLOSERS = "„“”\"»«›‹’')]"
_ARTICLELESS_PROPER_NOUNS: frozenset[str] = frozenset(
    {
        "Deutschland",
        "Österreich",
        "Europa",
        "Amerika",
        "Weihnachten",
        "Ostern",
    }
)

# Common German abbreviations and symbols expanded cleanly before TTS synthesis
# Note: Standard German abbreviates "eventuell" as "evtl.", NEVER "event." (which corrupts "Event.").
_ABBREV_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bz\.\s*B\.", re.IGNORECASE), "zum Beispiel"),
    (re.compile(r"\bd\.\s*h\.", re.IGNORECASE), "das heißt"),
    (re.compile(r"\bu\.\s*a\.", re.IGNORECASE), "unter anderem"),
    (re.compile(r"\bv\.\s*a\.", re.IGNORECASE), "vor allem"),
    (re.compile(r"\bo\.\s*Ä\.", re.IGNORECASE), "oder Ähnliches"),
    (re.compile(r"\bbzw\.", re.IGNORECASE), "beziehungsweise"),
    (re.compile(r"\bca\.", re.IGNORECASE), "circa"),
    (re.compile(r"\busw\.", re.IGNORECASE), "und so weiter"),
    (re.compile(r"\betc\.", re.IGNORECASE), "et cetera"),
    (re.compile(r"\bMio\."), "Millionen"),
    (re.compile(r"\bMrd\."), "Milliarden"),
    (re.compile(r"\bNr\."), "Nummer"),
    (re.compile(r"\bDr\."), "Doktor"),
    (re.compile(r"\bProf\."), "Professor"),
    (re.compile(r"\bStr\."), "Straße"),
    (re.compile(r"\bStd\."), "Stunden"),
    (re.compile(r"\bMin\."), "Minuten"),
    (re.compile(r"\bTel\."), "Telefon"),
    (re.compile(r"\binkl\.", re.IGNORECASE), "inklusive"),
    (re.compile(r"\bggf\.", re.IGNORECASE), "gegebenenfalls"),
    (re.compile(r"\bevtl\.", re.IGNORECASE), "eventuell"),
    # Prefix euro (€50 -> Euro 50) before suffix euro (50 € -> 50 Euro)
    (re.compile(r"€\s*(\d)"), r"Euro \1"),
    (re.compile(r"\s*€"), " Euro"),
    (re.compile(r"%"), " Prozent"),
    # Single-digit sports scores (e.g. 2:2 -> 2 zu 2) while leaving clock times (14:30, 8:00) intact
    (re.compile(r"\b([0-9]):([0-9])\b(?!\s*Uhr)"), r"\1 zu \2"),
]


def find_control_chars(text: str) -> list[str]:
    """Return hex codepoints of any C0, ASCII DEL (0x7f), C1 (0x80-0x9f), or U+FFFD chars."""
    return [
        hex(ord(ch))
        for ch in (text or "")
        if ord(ch) < 32 or 127 <= ord(ch) <= 159 or ch == "\ufffd"
    ]


def prepare_tts_text(
    raw: str,
    *,
    ensure_period: bool = True,
    strict_controls: bool = False,
) -> str:
    """Strip HTML/Markdown markup, control chars, expand German abbreviations, and normalize punctuation."""
    src = raw or ""
    if strict_controls:
        bad = find_control_chars(src)
        if bad:
            raise ValueError(
                f"TTS input contains forbidden control character(s): {bad}"
            )

    text = _HTML_TAG_RE.sub("", src)
    text = html.unescape(text)
    text = _MD_BOLD_RE.sub(r"\1", text)
    text = _MD_ITALIC_RE.sub(r"\1", text)
    # Remove learner middot stress indicator (e.g. "auf·machen" -> "aufmachen")
    text = text.replace("·", "")
    # Strip C0/DEL/C1/replacement control bytes so they never reach TTS
    text = _CONTROL_CHAR_RE.sub("", text)
    for pat, repl in _ABBREV_PATTERNS:
        text = pat.sub(repl, text)
    text = _WS_RE.sub(" ", text).strip()
    if ensure_period and text:
        core = text.rstrip(_TRAILING_CLOSERS)
        if core and core[-1] not in ".!?…":
            text += "."
    return text


def format_tts_word(
    lemma: str,
    pos: str,
    morphology: Mapping[str, Any] | None = None,
    *,
    tts_override: str | Mapping[str, str] | None = None,
) -> str:
    """Return grammatical Bundesdeutsch spoken headword (`tts_word`) for a card or lemma.

    Handles definite weak adjectival nouns (`der Deutsche.`, `das Neue.`, ...),
    plural-only nouns (`die Daten.`, `die Menschenrechte.`, `die Stadtwerke.`),
    articleless country/holiday nouns, reflexive verbs, and explicit `tts_override`.
    """
    if isinstance(tts_override, str) and tts_override.strip():
        return prepare_tts_text(tts_override, ensure_period=True)
    if isinstance(tts_override, Mapping):
        word_ovr = tts_override.get("word")
        if isinstance(word_ovr, str) and word_ovr.strip():
            return prepare_tts_text(word_ovr, ensure_period=True)

    morph = morphology or {}
    clean_lemma = lemma.strip()

    if pos == "noun":
        # Plural-only nouns ALWAYS take plural article `die`, never stale singular `der`/`das` (F08)
        gender = str(morph.get("gender") or "").strip()
        plural_val = str(morph.get("plural") or "").strip().lower()
        is_plural_only = (
            bool(morph.get("plural_only"))
            or gender == "pl"
            or plural_val in {"pl. only", "plural only", "plural-only"}
        )
        if is_plural_only:
            return prepare_tts_text(f"die {clean_lemma}", ensure_period=True)

        # Definite adjectival nouns take weak `-e` inflection (`der Deutsche.`, `das Neue.`) (F08)
        if morph.get("adjectival"):
            def_nom = morph.get("definite_nom") or morph.get("definite_sg")
            if isinstance(def_nom, str) and def_nom.strip():
                def_str = def_nom.strip()
                if def_str.startswith(("der ", "die ", "das ")):
                    return prepare_tts_text(def_str, ensure_period=True)
                art = str(
                    morph.get("article")
                    or {"m": "der", "f": "die", "n": "das"}.get(gender, "")
                ).strip()
                prefix = f"{art} " if art else ""
                return prepare_tts_text(f"{prefix}{def_str}", ensure_period=True)

            art = str(
                morph.get("article")
                or {"m": "der", "f": "die", "n": "das"}.get(gender, "")
            ).strip()
            if (gender == "m" or art == "der") and clean_lemma.endswith("er"):
                return prepare_tts_text(f"der {clean_lemma[:-1]}", ensure_period=True)
            if (gender == "n" or art == "das") and clean_lemma.endswith("es"):
                return prepare_tts_text(f"das {clean_lemma[:-1]}", ensure_period=True)
            if art:
                return prepare_tts_text(f"{art} {clean_lemma}", ensure_period=True)
            return prepare_tts_text(clean_lemma, ensure_period=True)

        if clean_lemma in _ARTICLELESS_PROPER_NOUNS:
            return prepare_tts_text(clean_lemma, ensure_period=True)

        art = str(
            morph.get("article")
            or {"m": "der", "f": "die", "n": "das", "pl": "die"}.get(gender, "")
        ).strip()
        if art:
            return prepare_tts_text(f"{art} {clean_lemma}", ensure_period=True)
        return prepare_tts_text(clean_lemma, ensure_period=True)

    if pos == "verb":
        refl = morph.get("reflexive")
        if refl is True and not clean_lemma.startswith("sich "):
            return prepare_tts_text(f"sich {clean_lemma}", ensure_period=True)
        return prepare_tts_text(clean_lemma, ensure_period=True)

    return prepare_tts_text(clean_lemma, ensure_period=True)


SENT_OVERRIDE_KEYS: tuple[str, ...] = ("sent", "sentence", "example")


def extract_word_override(tts_override: Any) -> str | None:
    """Return explicit word TTS override string from a string or mapping, if present."""
    if isinstance(tts_override, str) and tts_override.strip():
        return tts_override.strip()
    if isinstance(tts_override, Mapping):
        val = tts_override.get("word")
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def extract_sent_override(tts_override: Any) -> str | None:
    """Return explicit sentence TTS override string accepting ('sent', 'sentence', 'example')."""
    if isinstance(tts_override, Mapping):
        for ovr_key in SENT_OVERRIDE_KEYS:
            val = tts_override.get(ovr_key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return None


def card_tts_word(card: Any) -> str:
    """Compute the grammatical spoken headword (`tts_word`) directly from a `store.Card`."""
    return format_tts_word(
        card.lemma,
        card.pos,
        card.morphology,
        tts_override=getattr(card, "tts_override", None),
    )


def card_tts_sentence(card: Any) -> str:
    """Return raw German sentence text (applying sentence `tts_override` if set) from a `store.Card`."""
    sent_ovr = extract_sent_override(getattr(card, "tts_override", None))
    if sent_ovr is not None:
        return sent_ovr
    return str(card.example.de)


def build_card_audio_job(
    card: Any,
    kind: str,
    *,
    voice_id: str = DEFAULT_QWEN3_VOICE_ID,
    model_id: str = DEFAULT_QWEN3_MODEL_ID,
    tempo: float = DEFAULT_QWEN3_TEMPO,
    ref_audio_sha256: str = EXPECTED_QWEN3_REF_WAV_SHA256,
) -> AudioClipJob | None:
    """Build a single deterministic `AudioClipJob` (`word` or `sent`) from a `store.Card`."""
    if kind == "word":
        sep = extract_separability(card.canonical_key, card.pos, card.morphology)
        raw_text = card_tts_word(card)
    elif kind == "sent":
        sep = ""
        raw_text = card_tts_sentence(card)
    else:
        return None

    tts_text = prepare_tts_text(raw_text, ensure_period=True)
    if not tts_text:
        return None

    return AudioClipJob(
        kind=kind,
        raw_text=raw_text,
        tts_text=tts_text,
        filename=audio_filename(
            kind,
            tts_text,
            voice_id=voice_id,
            separability=sep,
            model_id=model_id,
            tempo=tempo,
            ref_audio_sha256=ref_audio_sha256,
        ),
        separability=sep,
        canonical_key=card.canonical_key,
        lemma=card.lemma,
    )


DUAL_SEPARABILITY_VERBS: frozenset[str] = frozenset(
    {"umgehen", "wiederholen", "überlegen", "übersetzen"}
)


@dataclass(frozen=True)
class AudioClipJob:
    """Single deduplicatable German TTS synthesis / verification clip derived from Card Source."""

    kind: str  # "word" | "sent"
    raw_text: str
    tts_text: str
    filename: str
    separability: str = ""
    canonical_key: str = ""
    lemma: str = ""


def extract_separability(
    canonical_key: str,
    pos: str = "",
    morphology: Mapping[str, Any] | None = None,
) -> str:
    """Return `'sep'`, `'insep'`, or `''` for verb separability keying (REQ-AUDI-06)."""
    parts = (canonical_key or "").split("|")
    effective_pos = pos or (parts[1] if len(parts) >= 2 else "")
    if effective_pos != "verb":
        return ""
    if len(parts) >= 3 and parts[2] in {"sep", "insep"}:
        return parts[2]
    if morphology and "separable" in morphology:
        return "sep" if bool(morphology["separable"]) else "insep"
    return ""


def compute_synthesis_seed(
    kind: str,
    tts_text: str,
    *,
    separability: str = "",
) -> int:
    """Deterministic 31-bit synthesis seed keyed by kind, separability, and normalized text."""
    digest = hashlib.sha256(f"{kind}|{separability}|{tts_text}".encode()).digest()
    return int.from_bytes(digest[:4], "big") & 0x7FFFFFFF


def audio_filename(
    kind: str,
    tts_text: str,
    voice_id: str = DEFAULT_QWEN3_VOICE_ID,
    *,
    separability: str = "",
    model_id: str = DEFAULT_QWEN3_MODEL_ID,
    tempo: float = DEFAULT_QWEN3_TEMPO,
    ref_audio_sha256: str = EXPECTED_QWEN3_REF_WAV_SHA256,
) -> str:
    """Deterministic ASCII, deck-namespaced, 6-dimension content-hashed MP3 filename (REQ-AUDI-07)."""
    prefix = "ag5k_w" if kind == "word" else "ag5k_s"
    ref_short = (ref_audio_sha256 or EXPECTED_QWEN3_REF_WAV_SHA256)[:12]
    payload = f"{voice_id}|{model_id}|{tempo:.3f}|{ref_short}|{kind}|{separability}|{tts_text}"
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]
    return f"{prefix}_{digest}.mp3"


def collect_audio_jobs_from_store(
    cards_dir: Path | None = None,
    order_path: Path | None = None,
    *,
    voice_id: str = DEFAULT_QWEN3_VOICE_ID,
    model_id: str = DEFAULT_QWEN3_MODEL_ID,
    tempo: float = DEFAULT_QWEN3_TEMPO,
    ref_audio_sha256: str = EXPECTED_QWEN3_REF_WAV_SHA256,
    limit: int = 0,
) -> list[AudioClipJob]:
    """Read German word + sentence audio jobs directly from Card Source YAML & Deck Order (REQ-SRC-09)."""
    from anki_german.store import (
        DEFAULT_CARDS_DIR,
        DEFAULT_ORDER_PATH,
        load_cards,
        load_order,
    )

    cdir = cards_dir if cards_dir is not None else DEFAULT_CARDS_DIR
    opath = order_path if order_path is not None else DEFAULT_ORDER_PATH
    cards = load_cards(cdir)
    if opath.exists():
        manifest = load_order(opath)
        ordered_keys = [e.key for e in manifest.order if e.key in cards]
    else:
        ordered_keys = sorted(cards.keys())
    if limit > 0:
        ordered_keys = ordered_keys[:limit]

    jobs: list[AudioClipJob] = []
    for key in ordered_keys:
        card = cards[key]
        for kind in ("word", "sent"):
            job = build_card_audio_job(
                card,
                kind,
                voice_id=voice_id,
                model_id=model_id,
                tempo=tempo,
                ref_audio_sha256=ref_audio_sha256,
            )
            if job is not None:
                jobs.append(job)
    return jobs


def verify_dual_separability_filenames(jobs: Sequence[AudioClipJob]) -> list[str]:
    """Return error messages for any dual-separability verb lemma whose sep/insep word MP3s collide."""
    by_lemma: dict[str, dict[str, set[str]]] = {}
    for job in jobs:
        if job.kind != "word" or not job.separability:
            continue
        lemma = job.lemma or job.canonical_key.split("|", 1)[0]
        by_lemma.setdefault(lemma, {}).setdefault(job.separability, set()).add(
            job.filename
        )

    errors: list[str] = []
    for lemma, sep_map in sorted(by_lemma.items()):
        if "sep" in sep_map and "insep" in sep_map:
            overlap = sep_map["sep"] & sep_map["insep"]
            if overlap:
                errors.append(
                    f"Dual-separability verb {lemma!r} sep/insep word MP3 collision: {sorted(overlap)}"
                )
    return errors


def _as_float_samples(samples: Any) -> list[float]:
    """Convert a numpy array or Python sequence of samples into a list of Python floats."""
    if hasattr(samples, "tolist"):
        raw = samples.tolist()
        if isinstance(raw, list):
            return [float(x) for x in raw]
    return [float(x) for x in samples]


def estimate_prefix_stem_energy_ratio_db(
    samples: Any,
    sr: int,
    *,
    prefix_fraction: float = 0.40,
    active_threshold: float = 0.0056234,
) -> float:
    """Estimate acoustic prefix-vs-stem RMS energy ratio (dB) over active speech frames (F03).

    Positive dB indicates stronger energy in the prefix portion (separable stress);
    negative dB indicates stronger energy in the stem portion (inseparable stress).
    """
    vals = _as_float_samples(samples)
    if not vals or sr <= 0:
        return 0.0
    frame_len = max(1, int(sr * 0.010))
    n_frames = len(vals) // frame_len
    if n_frames > 0:
        active_idxs: list[int] = []
        for idx in range(n_frames):
            seg = vals[idx * frame_len : (idx + 1) * frame_len]
            frms = math.sqrt(sum(x * x for x in seg) / len(seg))
            if frms >= active_threshold:
                active_idxs.append(idx)
        if active_idxs:
            start = active_idxs[0] * frame_len
            end = (active_idxs[-1] + 1) * frame_len
            active_vals = vals[start:end]
        else:
            active_vals = vals
    else:
        active_vals = vals

    split = max(1, min(len(active_vals) - 1, int(len(active_vals) * prefix_fraction)))
    pref = active_vals[:split]
    stem = active_vals[split:]
    if not pref or not stem:
        return 0.0
    pref_rms = math.sqrt(sum(x * x for x in pref) / len(pref))
    stem_rms = math.sqrt(sum(x * x for x in stem) / len(stem))
    return 20.0 * math.log10(max(pref_rms, 1e-12) / max(stem_rms, 1e-12))


MIN_ACTIVE_RMS_DBFS_WORD = -29.0
MIN_ACTIVE_RMS_DBFS_SENT = -26.0
ACTIVE_FRAME_THRESHOLD = 0.0056234  # -45 dBFS active-speech frame gate
MAX_PEAK_LINEAR = 0.99


@dataclass(frozen=True)
class ClipAcoustics:
    """Deterministic acoustic measurements for a mono float32 waveform or decoded MP3."""

    sample_rate: int
    duration_s: float
    rms: float
    rms_dbfs: float
    active_rms_dbfs: float
    peak: float
    peak_dbfs: float
    clipped_99: int = 0
    clipped_999: int = 0
    speech_dur_s: float = 0.0
    leading_silence_ms: float = 0.0
    trailing_silence_ms: float = 0.0
    max_internal_silence_ms: float = 0.0
    has_non_finite: bool = False
    decode_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "sample_rate": self.sample_rate,
            "duration_s": round(self.duration_s, 4),
            "rms": round(self.rms, 6),
            "rms_dbfs": round(self.rms_dbfs, 2),
            "active_rms_dbfs": round(self.active_rms_dbfs, 2),
            "peak": round(self.peak, 6),
            "peak_dbfs": round(self.peak_dbfs, 2),
            "clipped_99": self.clipped_99,
            "clipped_999": self.clipped_999,
            "speech_dur_s": round(self.speech_dur_s, 3),
            "leading_silence_ms": round(self.leading_silence_ms, 1),
            "trailing_silence_ms": round(self.trailing_silence_ms, 1),
            "max_internal_silence_ms": round(self.max_internal_silence_ms, 1),
            "has_non_finite": self.has_non_finite,
            "decode_error": self.decode_error,
        }


def _compute_signal_stats(
    samples: Any,
    frame_len: int,
) -> tuple[int, bool, float, float, int, int, list[float]]:
    """Return `(n, has_non_finite, rms, peak, clipped_99, clipped_999, frame_rms_list)`."""
    if hasattr(samples, "dtype") and hasattr(samples, "size"):
        with contextlib.suppress(ImportError):
            import numpy as np  # type: ignore[import-not-found]

            arr = np.asarray(samples, dtype=np.float32).reshape(-1)
            n = int(arr.size)
            if n == 0:
                return 0, False, 0.0, 0.0, 0, 0, []
            if not bool(np.isfinite(arr).all()):
                return n, True, 0.0, 0.0, 0, 0, []
            abs_arr = np.abs(arr)
            rms = float(np.sqrt(np.mean(arr.astype(np.float64) ** 2)))
            peak = float(np.max(abs_arr))
            n_frames = n // frame_len
            frame_rms_list = (
                np.sqrt(
                    np.mean(
                        arr[: n_frames * frame_len]
                        .reshape(n_frames, frame_len)
                        .astype(np.float64)
                        ** 2,
                        axis=1,
                    )
                ).tolist()
                if n_frames > 0
                else []
            )
            return (
                n,
                False,
                rms,
                peak,
                int(np.sum(abs_arr >= 0.99)),
                int(np.sum(abs_arr >= 0.999)),
                frame_rms_list,
            )

    vals = _as_float_samples(samples)
    n = len(vals)
    if n == 0:
        return 0, False, 0.0, 0.0, 0, 0, []

    sq_sum = 0.0
    peak = 0.0
    clipped_99 = 0
    clipped_999 = 0
    for x in vals:
        if not math.isfinite(x):
            return n, True, 0.0, 0.0, 0, 0, []
        ax = abs(x)
        sq_sum += x * x
        peak = max(peak, ax)
        if ax >= 0.99:
            clipped_99 += 1
            if ax >= 0.999:
                clipped_999 += 1

    rms = math.sqrt(sq_sum / n)
    n_frames = n // frame_len
    frame_rms_list = []
    for fi in range(n_frames):
        base = fi * frame_len
        seg_sq = sum(vals[j] * vals[j] for j in range(base, base + frame_len))
        frame_rms_list.append(math.sqrt(seg_sq / frame_len))
    return n, False, rms, peak, clipped_99, clipped_999, frame_rms_list


def compute_pcm_acoustics(
    samples: Any,
    sr: int,
    *,
    active_threshold: float = ACTIVE_FRAME_THRESHOLD,
) -> ClipAcoustics:
    """Compute RMS, active-speech RMS dBFS, peak clipping, and silence stats on mono float32 samples."""
    if sr <= 0:
        return ClipAcoustics(
            sample_rate=sr,
            duration_s=0.0,
            rms=0.0,
            rms_dbfs=-120.0,
            active_rms_dbfs=-120.0,
            peak=0.0,
            peak_dbfs=-120.0,
            decode_error="invalid_sample_rate",
        )

    frame_len = max(1, int(sr * 0.010))
    n, has_non_finite, rms, peak, clipped_99, clipped_999, frame_rms_list = (
        _compute_signal_stats(samples, frame_len)
    )
    dur_s = n / float(sr)
    if n == 0:
        return ClipAcoustics(
            sample_rate=sr,
            duration_s=0.0,
            rms=0.0,
            rms_dbfs=-120.0,
            active_rms_dbfs=-120.0,
            peak=0.0,
            peak_dbfs=-120.0,
            decode_error="zero_samples",
        )
    if has_non_finite:
        return ClipAcoustics(
            sample_rate=sr,
            duration_s=dur_s,
            rms=0.0,
            rms_dbfs=-120.0,
            active_rms_dbfs=-120.0,
            peak=0.0,
            peak_dbfs=-120.0,
            has_non_finite=True,
        )

    rms_dbfs = 20.0 * math.log10(max(rms, 1e-12))
    peak_dbfs = 20.0 * math.log10(max(peak, 1e-12))
    n_frames = len(frame_rms_list)
    if n_frames > 0:
        active_indices = [
            fi for fi, frms in enumerate(frame_rms_list) if frms >= active_threshold
        ]
        if active_indices:
            first_act = active_indices[0]
            last_act = active_indices[-1]
            leading_sil_ms = first_act * 10.0
            trailing_sil_ms = (n_frames - 1 - last_act) * 10.0
            speech_dur_s = (last_act - first_act + 1) * 0.010
            max_run = 0
            cur = 0
            span_sq = 0.0
            span_count = last_act - first_act + 1
            for fi in range(first_act, last_act + 1):
                frms = frame_rms_list[fi]
                span_sq += frms * frms
                if frms < active_threshold:
                    cur += 1
                    max_run = max(max_run, cur)
                else:
                    cur = 0
            max_internal_sil_ms = max_run * 10.0
            active_rms = math.sqrt(span_sq / span_count)
            active_rms_dbfs = 20.0 * math.log10(max(active_rms, 1e-12))
        else:
            leading_sil_ms = dur_s * 1000.0
            trailing_sil_ms = dur_s * 1000.0
            speech_dur_s = 0.0
            max_internal_sil_ms = dur_s * 1000.0
            active_rms_dbfs = -120.0
    else:
        leading_sil_ms = trailing_sil_ms = max_internal_sil_ms = 0.0
        speech_dur_s = dur_s if rms >= active_threshold else 0.0
        active_rms_dbfs = rms_dbfs if rms >= active_threshold else -120.0

    return ClipAcoustics(
        sample_rate=sr,
        duration_s=dur_s,
        rms=rms,
        rms_dbfs=rms_dbfs,
        active_rms_dbfs=active_rms_dbfs,
        peak=peak,
        peak_dbfs=peak_dbfs,
        clipped_99=clipped_99,
        clipped_999=clipped_999,
        speech_dur_s=speech_dur_s,
        leading_silence_ms=leading_sil_ms,
        trailing_silence_ms=trailing_sil_ms,
        max_internal_silence_ms=max_internal_sil_ms,
    )


def decode_mp3_to_float32(path: Path, *, sample_rate: int = 22050) -> tuple[Any, int]:
    """Decode an MP3 file to mono float32 samples using `miniaudio` if installed, else `ffmpeg`."""
    try:
        import miniaudio  # type: ignore[import-not-found]
        import numpy as np  # type: ignore[import-not-found]

        dec = miniaudio.decode_file(
            str(path),
            output_format=miniaudio.SampleFormat.FLOAT32,
            nchannels=1,
            sample_rate=sample_rate,
        )
        return np.frombuffer(dec.samples, dtype=np.float32), int(dec.sample_rate)
    except ImportError:
        pass

    cmd = [
        FFMPEG_BIN,
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(path),
        "-f",
        "s16le",
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        "pipe:1",
    ]
    proc = subprocess.run(cmd, capture_output=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"ffmpeg decode failed ({proc.returncode}): {proc.stderr.decode('utf-8', 'replace')}"
        )
    pcm_arr = array("h")
    pcm_arr.frombytes(proc.stdout)
    return [s / 32768.0 for s in pcm_arr], sample_rate


def compute_mp3_acoustics(path: Path) -> ClipAcoustics:
    """Decode an MP3 file and compute its acoustic metrics, capturing decode failures cleanly."""
    try:
        samples, sr = decode_mp3_to_float32(path)
    except Exception as exc:  # noqa: BLE001
        return ClipAcoustics(
            sample_rate=0,
            duration_s=0.0,
            rms=0.0,
            rms_dbfs=-120.0,
            active_rms_dbfs=-120.0,
            peak=0.0,
            peak_dbfs=-120.0,
            decode_error=str(exc),
        )
    return compute_pcm_acoustics(samples, sr)


def validate_acoustics(
    ac: ClipAcoustics,
    *,
    kind: str,
    min_word_dbfs: float = MIN_ACTIVE_RMS_DBFS_WORD,
    min_sent_dbfs: float = MIN_ACTIVE_RMS_DBFS_SENT,
    max_peak: float = MAX_PEAK_LINEAR,
) -> tuple[bool, list[str]]:
    """Validate decoded clip acoustics against active-RMS floors and peak clipping limits.

    Natural dialog pauses (`max_internal_silence_ms`) are NOT rejected (Guardrail F19).
    """
    reasons: list[str] = []
    if ac.decode_error:
        reasons.append(f"decode_error({ac.decode_error})")
        return False, reasons
    if ac.has_non_finite:
        reasons.append("non_finite_samples")
        return False, reasons
    if ac.duration_s <= 0.15:
        reasons.append(f"too_short_duration({ac.duration_s:.3f}s)")
    if ac.speech_dur_s < 0.05:
        reasons.append(f"silent_clip(speech_dur={ac.speech_dur_s:.3f}s)")
    floor_dbfs = min_word_dbfs if kind == "word" else min_sent_dbfs
    if ac.active_rms_dbfs < floor_dbfs:
        reasons.append(
            f"active_rms_below_floor({ac.active_rms_dbfs:.2f}dBFS<{floor_dbfs:.1f}dBFS)"
        )
    if ac.peak >= max_peak:
        reasons.append(f"peak_clipped(peak={ac.peak:.4f}>={max_peak:.2f})")
    return len(reasons) == 0, reasons


def is_valid_cached_mp3(path: Path, *, kind: str) -> bool:
    """Return True iff `path` exists, decodes cleanly, and passes active-RMS + peak clipping checks (F11)."""
    if not path.is_file() or path.stat().st_size == 0:
        return False
    ac = compute_mp3_acoustics(path)
    ok, _ = validate_acoustics(ac, kind=kind)
    return ok


def format_pace_note(tempo: float | None = None) -> str:
    """Format explicit playback pace description from numeric `tempo` (F20; never parses voice_id)."""
    if tempo is None or abs(tempo - 1.0) <= 1e-3:
        return ""
    if tempo < 1.0:
        return f", {tempo:.2f}x learner pace"
    return f", {tempo:.2f}x pace"


def describe_audio_attribution(
    voice_id: str = DEFAULT_QWEN3_VOICE_ID,
    *,
    tempo: float = DEFAULT_QWEN3_TEMPO,
    model_id: str = DEFAULT_QWEN3_MODEL_ID,
) -> tuple[str, str]:
    """Return `(summary_phrase, deck_description_html)` using explicit numeric `tempo` (F20)."""
    vid = (voice_id or "").strip()
    pace_note = format_pace_note(tempo)
    if vid.lower().startswith("qwen3") or "qwen3" in (model_id or "").lower():
        return (
            "bundled German audio",
            (
                "Bundled German audio synthesized with "
                '<a href="https://huggingface.co/Qwen"><code>Qwen3-TTS-12Hz-1.7B-Base</code></a> '
                '(<a href="https://www.apache.org/licenses/LICENSE-2.0">Apache 2.0</a> model; '
                "synthetic voice designed with <code>Qwen3-TTS-12Hz-1.7B-VoiceDesign</code>"
                f"{pace_note}) and distributed under CC BY-SA 4.0 as part of this deck."
            ),
        )
    escaped = html.escape(vid or "local TTS")
    return (
        "bundled German audio",
        f"Bundled German audio synthesized with <code>{escaped}</code>{pace_note}.",
    )


def build_ffmpeg_audio_filter(
    gain_db: float, tempo: float = DEFAULT_QWEN3_TEMPO
) -> str:
    """Build single-pass FFmpeg audio filter with `alimiter=limit=0.95:level=false` (F10, F12)."""
    if not (0.5 <= tempo <= 2.0):
        raise ValueError(f"ffmpeg atempo must be in [0.5, 2.0], got {tempo}")
    gain_str = f"{gain_db:+.1f}dB"
    af_parts: list[str] = []
    if abs(tempo - 1.0) > 1e-3:
        af_parts.append(f"atempo={tempo:.4g}")
    af_parts.extend(
        [
            f"volume={gain_str}",
            "alimiter=limit=0.95:level=false",
            "adelay=40",
            "apad=pad_dur=0.15",
        ]
    )
    return ",".join(af_parts)


def _encode_pcm_to_mp3(
    pcm: bytes,
    sample_rate: int,
    out_path: Path,
    *,
    gain_db: float,
    tempo: float = DEFAULT_QWEN3_TEMPO,
    kind: str | None = None,
    validate_output: bool = True,
    _peak_backoff_attempted: bool = False,
) -> int:
    """Pipe raw PCM directly into ffmpeg and write atomically to out_path; returns file size."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # Use .tmp.mp3 so ffmpeg knows output muxer format is mp3 without ambiguity
    tmp_path = out_path.with_name(f"{out_path.stem}.{os.getpid()}.tmp.mp3")
    af = build_ffmpeg_audio_filter(gain_db=gain_db, tempo=tempo)

    cmd = [
        FFMPEG_BIN,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "s16le",
        "-ar",
        str(sample_rate),
        "-ac",
        "1",
        "-i",
        "pipe:0",
        "-af",
        af,
        "-ar",
        "22050",
        "-ac",
        "1",
        "-codec:a",
        "libmp3lame",
        "-b:a",
        "32k",
        str(tmp_path),
    ]
    proc = subprocess.run(cmd, input=pcm, capture_output=True, check=False)
    if proc.returncode != 0:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise RuntimeError(
            f"ffmpeg failed ({proc.returncode}): {proc.stderr.decode('utf-8', 'replace')}"
        )

    size = tmp_path.stat().st_size if tmp_path.exists() else 0
    if size == 0:
        tmp_path.unlink(missing_ok=True)
        raise RuntimeError(f"Generated MP3 is empty for {out_path.name}")

    if validate_output and kind is not None:
        ac = compute_mp3_acoustics(tmp_path)
        ok, reasons = validate_acoustics(ac, kind=kind)
        if not ok:
            tmp_path.unlink(missing_ok=True)
            # Lossy 32 kbps MP3 encoding can occasionally add ~0.5 dB inter-sample overshoot
            # on sharp transients right after alimiter=limit=0.95:level=false; back off once.
            if (
                not _peak_backoff_attempted
                and len(reasons) == 1
                and reasons[0].startswith("peak_clipped(")
            ):
                return _encode_pcm_to_mp3(
                    pcm,
                    sample_rate,
                    out_path,
                    gain_db=round(gain_db - 2.0, 1),
                    tempo=tempo,
                    kind=kind,
                    validate_output=validate_output,
                    _peak_backoff_attempted=True,
                )
            raise RuntimeError(
                f"Encoded MP3 failed acoustic gate for {out_path.name}: {', '.join(reasons)}"
            )

    os.replace(tmp_path, out_path)
    return size


# ---------------------------------------------------------------------------
# Qwen3-TTS 1.7B-Base-8bit backend (Apple Silicon MLX, Apache 2.0)
# ---------------------------------------------------------------------------


def _import_qwen3_deps() -> tuple[Any, Any, Any, Any]:
    """Lazily import Apple Silicon MLX / Qwen3-TTS dependencies so non-audio commands need no MLX."""
    try:
        import mlx.core as mx  # type: ignore[import-not-found]
        import numpy as np  # type: ignore[import-not-found]
        from mlx_audio.tts.utils import load_model  # type: ignore[import-not-found]
        from mlx_audio.utils import load_audio  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "Qwen3-TTS backend requires Apple Silicon MLX dependencies "
            "(install with `uv sync --extra qwen3` or `pip install mlx-audio==0.6.9 numpy`)."
        ) from exc
    return mx, np, load_model, load_audio


def _float32_to_pcm16(audio: Any, np: Any | None = None) -> bytes:
    """Convert float32 [-1, 1] waveform to little-endian 16-bit signed PCM bytes."""
    if np is not None and hasattr(audio, "dtype"):
        clipped = np.clip(audio, -1.0, 1.0)
        return (clipped * 32767.0).astype("<i2").tobytes()
    vals = _as_float_samples(audio)
    pcm = array("h", (int(max(-1.0, min(1.0, x)) * 32767.0) for x in vals))
    if sys.byteorder != "little":
        pcm.byteswap()
    return pcm.tobytes()


CALIBRATION_SEED_CLIPS: tuple[tuple[str, str], ...] = (
    ("word", "das Haus."),
    ("word", "die Entscheidung."),
    ("word", "der Bahnhof."),
    ("word", "aufmachen."),
    ("word", "natürlich."),
    ("word", "die Wissenschaft."),
    ("word", "verstehen."),
    ("word", "der Schlüssel."),
    ("sent", "Das ist eine schwere Entscheidung, aber ich mache das Fenster auf."),
    ("sent", "Der Zug kommt pünktlich am Bahnhof an."),
    ("sent", "Wir sprechen heute über ein wichtiges Thema."),
    ("sent", "Die Kinder spielen fröhlich im Garten hinter dem Haus."),
    ("sent", "Ich habe meinen Schlüssel auf dem Tisch vergessen."),
    ("sent", "Kannst du mir bitte das neue Buch zeigen?"),
    ("sent", "Am Wochenende fahren wir zusammen ans Meer."),
    ("sent", "Diese Erklärung hilft mir, das Wort besser zu merken."),
)


def _sample_len(audio: Any) -> int:
    if hasattr(audio, "size"):
        return int(audio.size)
    return len(audio)


def _qwen3_synthesize_once(
    model: Any,
    ref_audio_mx: Any,
    ref_text: str,
    tts_text: str,
    *,
    max_tokens: int,
    temperature: float,
    np: Any | None = None,
) -> tuple[Any, int, int]:
    """Run one Qwen3-TTS ICL synthesis pass and return (float32_audio, sample_rate, token_count)."""
    chunks: list[Any] = []
    sr = 24000
    toks = 0
    for res in model.generate(
        text=tts_text,
        ref_audio=ref_audio_mx,
        ref_text=ref_text,
        lang_code="german",
        temperature=temperature,
        max_tokens=max_tokens,
        verbose=False,
    ):
        if np is not None:
            chunks.append(np.array(res.audio, dtype=np.float32))
        else:
            chunks.append(_as_float_samples(res.audio))
        sr = int(res.sample_rate)
        toks += int(getattr(res, "token_count", 0) or 0)
    if not chunks:
        if np is not None:
            return np.zeros(0, dtype=np.float32), sr, toks
        return [], sr, toks
    if np is not None:
        audio = np.concatenate(chunks) if len(chunks) > 1 else chunks[0]
        return audio, sr, toks
    merged: list[float] = []
    for ch in chunks:
        merged.extend(ch)
    return merged, sr, toks


def check_qwen3_qa(
    kind: str,
    tts_text: str,
    audio: Any,
    sr: int,
    token_count: int,
    max_tokens: int,
    *,
    gain_db: float = 0.0,
    np: Any | None = None,
) -> tuple[bool, str, float, float]:
    """Validate raw 1.0x Qwen3-TTS waveform for NaN/Inf, active-RMS floor, truncation, or runaway."""
    del np  # compute_pcm_acoustics automatically uses numpy when available or pure Python otherwise
    ac = compute_pcm_acoustics(audio, sr)
    if ac.decode_error == "zero_samples":
        return False, "empty_audio", 0.0, 0.0
    if ac.decode_error:
        return False, ac.decode_error, 0.0, 0.0
    if ac.has_non_finite:
        return False, "non_finite_samples", ac.duration_s, 0.0

    dur = ac.duration_s
    rms = ac.rms
    n_chars = max(1, len(_ALPHA_RE.findall(tts_text)))

    if token_count >= max_tokens - 2:
        return False, f"hit_max_tokens({token_count}/{max_tokens})", dur, rms
    if ac.speech_dur_s < 0.05:
        return False, f"silent_audio(speech_dur={ac.speech_dur_s:.3f}s)", dur, rms

    floor_dbfs = (
        MIN_ACTIVE_RMS_DBFS_WORD if kind == "word" else MIN_ACTIVE_RMS_DBFS_SENT
    )
    effective_active_dbfs = ac.active_rms_dbfs + gain_db
    if effective_active_dbfs < floor_dbfs:
        return (
            False,
            f"too_quiet(active_rms={effective_active_dbfs:.2f}dBFS<{floor_dbfs:.1f}dBFS)",
            dur,
            rms,
        )

    if kind == "word":
        min_dur = max(0.22, n_chars * 0.022)
        max_dur = max(2.6, n_chars * 0.16 + 1.1)
    else:
        min_dur = max(0.55, n_chars * 0.026)
        max_dur = max(4.8, n_chars * 0.13 + 2.5)

    if dur < min_dur:
        return False, f"too_short({dur:.2f}s<{min_dur:.2f}s)", dur, rms
    if dur > max_dur:
        return False, f"too_long({dur:.2f}s>{max_dur:.2f}s)", dur, rms
    return True, "ok", dur, rms


def _qwen3_synthesize_with_qa(
    model: Any,
    ref_audio_mx: Any,
    ref_text: str,
    kind: str,
    tts_text: str,
    *,
    mx: Any,
    np: Any | None = None,
    separability: str = "",
    gain_db: float = 0.0,
    max_attempts: int = 4,
) -> tuple[Any, int, bool, str, int]:
    """Generate a Qwen3-TTS clip with deterministic separability-aware seeded QA retries."""
    n_chars = max(1, len(_ALPHA_RE.findall(tts_text)))
    if kind == "word":
        max_tokens = max(55, min(140, int(n_chars * 2.8) + 40))
    else:
        max_tokens = max(90, min(320, int(n_chars * 2.5) + 70))

    temps = [0.80, 0.70, 0.60, 0.85]
    base_seed = compute_synthesis_seed(kind, tts_text, separability=separability)

    best_audio: Any = np.zeros(0, dtype=np.float32) if np is not None else []
    best_sr = 24000
    best_reason = "no_attempt"
    best_score = -1e9

    for attempt in range(max_attempts):
        mx.random.seed((base_seed + attempt * 1009) & 0x7FFFFFFF)
        temp = temps[attempt % len(temps)]
        audio, sr, toks = _qwen3_synthesize_once(
            model,
            ref_audio_mx,
            ref_text,
            tts_text,
            max_tokens=max_tokens,
            temperature=temp,
            np=np,
        )
        ok, reason, dur, _rms = check_qwen3_qa(
            kind,
            tts_text,
            audio,
            sr,
            toks,
            max_tokens,
            gain_db=gain_db,
            np=np,
        )
        if ok:
            return audio, sr, True, "ok", attempt + 1

        target_dur = (
            (n_chars * 0.065 + 0.35) if kind == "word" else (n_chars * 0.062 + 0.5)
        )
        score = (
            -abs(dur - target_dur)
            - (10.0 if "non_finite" in reason else 0.0)
            - (5.0 if "quiet" in reason or "silent" in reason else 0.0)
            - (5.0 if toks >= max_tokens - 2 else 0.0)
        )
        if _sample_len(audio) > 0 and score > best_score:
            best_score = score
            best_audio = audio
            best_sr = sr
            best_reason = reason
        elif best_reason == "no_attempt":
            best_reason = reason

    return best_audio, best_sr, False, best_reason, max_attempts


def _read_valid_gain_calibration(
    cache_json: Path,
    *,
    voice_id: str,
    model_id: str,
    tempo: float,
    ref_audio_sha256: str,
    target_mean_db: float = -18.0,
    min_samples: int = 16,
) -> float | None:
    """Strictly validate cached `gain_calibration.json` across all 6 dimensions (F04)."""
    if not cache_json.is_file():
        return None
    with contextlib.suppress(OSError, ValueError, TypeError):
        cached = json.loads(cache_json.read_text(encoding="utf-8"))
        if not isinstance(cached, dict):
            return None
        cached_tempo = cached.get("tempo")
        cached_target = cached.get("target_mean_db")
        cached_count = cached.get("sample_count")
        cached_gain = cached.get("gain_db")
        if (
            cached.get("voice") == voice_id
            and cached.get("model") == model_id
            and cached.get("ref_audio_sha256") == ref_audio_sha256
            and isinstance(cached_tempo, (int, float))
            and abs(float(cached_tempo) - tempo) < 1e-3
            and isinstance(cached_target, (int, float))
            and abs(float(cached_target) - target_mean_db) < 1e-3
            and isinstance(cached_count, int)
            and cached_count >= min_samples
            and isinstance(cached_gain, (int, float))
            and math.isfinite(float(cached_gain))
        ):
            return float(cached_gain)
    return None


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def calibrate_qwen3_gain(
    model: Any,
    ref_audio_mx: Any,
    ref_text: str,
    sample_jobs: Sequence[tuple[str, str]],
    *,
    cache_json: Path,
    voice_id: str,
    model_id: str = DEFAULT_QWEN3_MODEL_ID,
    tempo: float = DEFAULT_QWEN3_TEMPO,
    ref_audio_sha256: str = EXPECTED_QWEN3_REF_WAV_SHA256,
    target_mean_db: float = -18.0,
    max_boost_db: float = 9.0,
    mx: Any,
    np: Any | None = None,
) -> float:
    """Calibrate fixed dB gain over 16 stratified clips for Qwen3-TTS (strictly cached & atomic)."""
    cached_gain = _read_valid_gain_calibration(
        cache_json,
        voice_id=voice_id,
        model_id=model_id,
        tempo=tempo,
        ref_audio_sha256=ref_audio_sha256,
        target_mean_db=target_mean_db,
        min_samples=16,
    )
    if cached_gain is not None:
        return cached_gain

    # Always calibrate over >= 16 stratified clips (fixed seeds prevent `--limit` poisoning, F04)
    if len(sample_jobs) >= 16:
        step = max(1, len(sample_jobs) // 16)
        chosen: list[tuple[str, str]] = list(sample_jobs[::step][:16])
    else:
        chosen = list(CALIBRATION_SEED_CLIPS)

    means: list[float] = []
    maxes: list[float] = []
    for kind, tts_text in chosen:
        audio, sr, ok, _, _ = _qwen3_synthesize_with_qa(
            model,
            ref_audio_mx,
            ref_text,
            kind,
            tts_text,
            mx=mx,
            np=np,
            max_attempts=2,
        )
        if not ok or _sample_len(audio) == 0:
            continue
        pcm = _float32_to_pcm16(audio, np)
        proc = subprocess.run(
            [
                FFMPEG_BIN,
                "-hide_banner",
                "-f",
                "s16le",
                "-ar",
                str(sr),
                "-ac",
                "1",
                "-i",
                "pipe:0",
                "-af",
                "volumedetect",
                "-f",
                "null",
                "-",
            ],
            input=pcm,
            capture_output=True,
            check=False,
        )
        stderr = proc.stderr.decode("utf-8", "replace")
        m_mean = _VOL_MEAN_RE.search(stderr)
        m_max = _VOL_MAX_RE.search(stderr)
        if m_mean:
            means.append(float(m_mean.group(1)))
        if m_max:
            maxes.append(float(m_max.group(1)))

    if not means:
        gain_db = 0.0
    else:
        avg_mean = sum(means) / len(means)
        gain_db = round(max(-3.0, min(max_boost_db, target_mean_db - avg_mean)), 1)

    if len(means) >= 16:
        _atomic_write_json(
            cache_json,
            {
                "voice": voice_id,
                "model": model_id,
                "tempo": tempo,
                "ref_audio_sha256": ref_audio_sha256,
                "target_mean_db": target_mean_db,
                "sample_count": len(means),
                "avg_mean_db": round(sum(means) / len(means), 2),
                "avg_max_db": round(sum(maxes) / len(maxes), 2) if maxes else None,
                "gain_db": gain_db,
            },
        )
    return gain_db


def prune_orphan_mp3s(
    audio_dir: Path,
    expected_filenames: set[str],
    *,
    dry_run: bool = False,
) -> list[Path]:
    """Identify (and optionally delete) unreferenced top-level `.mp3` files in `audio_dir` (F12)."""
    root = Path(audio_dir)
    if not root.is_dir():
        return []
    orphans = sorted(
        p
        for p in root.glob("*.mp3")
        if p.is_file() and p.name not in expected_filenames
    )
    if not dry_run:
        for p in orphans:
            p.unlink(missing_ok=True)
    return orphans


def _load_qwen3_model_pinned(
    load_model: Any,
    model_id: str,
    revision: str | None = None,
) -> Any:
    """Load Qwen3-TTS model, resolving pinned Hugging Face revision when available (REQ-AUDI-09)."""
    resolved_target = model_id
    if revision is None and model_id == DEFAULT_QWEN3_MODEL_ID:
        revision = DEFAULT_QWEN3_MODEL_REVISION
    if revision and not Path(model_id).exists():
        with contextlib.suppress(Exception):
            from huggingface_hub import snapshot_download  # type: ignore[import-not-found]

            resolved_target = snapshot_download(repo_id=model_id, revision=revision)
    return load_model(resolved_target)


def _read_prior_status(status_file: Path) -> dict[str, int]:
    """Read prior cumulative status counters so resumes preserve full run history (F09)."""
    defaults = {
        "run_count": 0,
        "cumulative_generated": 0,
        "cumulative_retried_clips": 0,
        "cumulative_flagged_clips": 0,
        "cumulative_quarantined": 0,
        "cumulative_errors": 0,
    }
    if not status_file.is_file():
        return defaults
    with contextlib.suppress(OSError, ValueError, TypeError):
        raw = json.loads(status_file.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {
                "run_count": int(
                    raw.get("run_count", 1 if raw.get("generated") else 0)
                ),
                "cumulative_generated": int(
                    raw.get("cumulative_generated", raw.get("generated", 0))
                ),
                "cumulative_retried_clips": int(
                    raw.get("cumulative_retried_clips", raw.get("retried_clips", 0))
                ),
                "cumulative_flagged_clips": int(
                    raw.get("cumulative_flagged_clips", raw.get("flagged_clips", 0))
                ),
                "cumulative_quarantined": int(
                    raw.get("cumulative_quarantined", raw.get("quarantined", 0))
                ),
                "cumulative_errors": int(
                    raw.get("cumulative_errors", raw.get("errors", 0))
                ),
            }
    return defaults


def generate_qwen3_audio_batch(
    clips: Sequence[AudioClipJob | tuple[str, str] | tuple[str, str, str]],
    *,
    ref_wav: Path = DEFAULT_QWEN3_REF_WAV,
    ref_text_path: Path = DEFAULT_QWEN3_REF_TEXT,
    expected_wav_sha256: str | None = None,
    expected_text_sha256: str | None = None,
    audio_dir: Path = DEFAULT_QWEN3_AUDIO_DIR,
    voice_id: str = DEFAULT_QWEN3_VOICE_ID,
    model_id: str = DEFAULT_QWEN3_MODEL_ID,
    model_revision: str | None = None,
    tempo: float = DEFAULT_QWEN3_TEMPO,
    prune_orphans: bool = False,
    on_progress: Any = None,
) -> dict[str, Any]:
    """Synthesize missing audio clips using Qwen3-TTS 1.7B-Base-8bit (Apple Silicon MLX, Apache 2.0).

    Enforces REQ-AUDI-09 reference voice SHA-256 verification, 6-dimension REQ-AUDI-07
    cache keys, active-RMS acoustic cache validation, `alimiter=limit=0.95:level=false`,
    QA-fail quarantine into `qa_rejected/`, and cumulative `status.json` resume history.
    """
    if not (0.5 <= tempo <= 2.0):
        raise ValueError(f"Qwen3 tempo must be in [0.5, 2.0], got {tempo}")
    audio_dir.mkdir(parents=True, exist_ok=True)

    resolved_wav, resolved_txt = resolve_reference_voice_paths(ref_wav, ref_text_path)
    ref_audio_sha256, ref_text = verify_reference_voice(
        resolved_wav,
        resolved_txt,
        expected_wav_sha256=expected_wav_sha256,
        expected_text_sha256=expected_text_sha256,
    )

    # Deduplicate by 6-dimension content-hashed filename
    unique_jobs: dict[str, tuple[str, str, str, Path]] = {}
    for entry in clips:
        if isinstance(entry, AudioClipJob):
            kind = entry.kind
            tts_text = entry.tts_text or prepare_tts_text(
                entry.raw_text, ensure_period=True
            )
            sep = entry.separability
        elif len(entry) == 3:
            kind, raw_text, sep = entry
            tts_text = prepare_tts_text(raw_text, ensure_period=True)
        else:
            kind, raw_text = entry
            sep = ""
            tts_text = prepare_tts_text(raw_text, ensure_period=True)
        if not tts_text:
            continue
        fname = audio_filename(
            kind,
            tts_text,
            voice_id=voice_id,
            separability=sep,
            model_id=model_id,
            tempo=tempo,
            ref_audio_sha256=ref_audio_sha256,
        )
        if fname not in unique_jobs:
            unique_jobs[fname] = (kind, tts_text, sep, audio_dir / fname)

    pruned_orphans: list[Path] = []
    if prune_orphans:
        pruned_orphans = prune_orphan_mp3s(audio_dir, set(unique_jobs.keys()))

    pending: list[tuple[str, str, str, Path]] = []
    already_cached = 0
    cached_bytes = 0
    for kind, tts_text, sep, path in unique_jobs.values():
        if is_valid_cached_mp3(path, kind=kind):
            already_cached += 1
            cached_bytes += path.stat().st_size
        else:
            pending.append((kind, tts_text, sep, path))

    gain_cache = audio_dir / "gain_calibration.json"
    cached_gain = _read_valid_gain_calibration(
        gain_cache,
        voice_id=voice_id,
        model_id=model_id,
        tempo=tempo,
        ref_audio_sha256=ref_audio_sha256,
    )
    gain_db = cached_gain if cached_gain is not None else 0.0

    stats: dict[str, Any] = {
        "total_unique": len(unique_jobs),
        "skipped": already_cached,
        "generated": 0,
        "retried_clips": 0,
        "flagged_clips": 0,
        "quarantined": 0,
        "pruned_orphans": len(pruned_orphans),
        "total_bytes": cached_bytes,
        "gain_db": gain_db,
        "ref_audio_sha256": ref_audio_sha256,
        "errors": [],
    }
    if not pending:
        return stats

    mx, np, load_model, load_audio = _import_qwen3_deps()
    model = _load_qwen3_model_pinned(load_model, model_id, revision=model_revision)
    ref_audio_mx = load_audio(str(resolved_wav), sample_rate=model.sample_rate)

    all_jobs = [(kind, tts_text) for kind, tts_text, _, _ in unique_jobs.values()]
    gain_db = calibrate_qwen3_gain(
        model,
        ref_audio_mx,
        ref_text,
        all_jobs,
        cache_json=gain_cache,
        voice_id=voice_id,
        model_id=model_id,
        tempo=tempo,
        ref_audio_sha256=ref_audio_sha256,
        mx=mx,
        np=np,
    )
    stats["gain_db"] = gain_db
    mx.clear_cache()

    flagged_log = audio_dir / "qa_flagged.jsonl"
    quarantine_dir = audio_dir / "qa_rejected"
    status_file = audio_dir / "status.json"
    prior = _read_prior_status(status_file)
    run_number = prior["run_count"] + 1
    t0 = time.time()

    for idx, (kind, tts_text, sep, out_path) in enumerate(pending, start=1):
        try:
            audio, sr, passed, reason, attempts = _qwen3_synthesize_with_qa(
                model,
                ref_audio_mx,
                ref_text,
                kind,
                tts_text,
                mx=mx,
                np=np,
                separability=sep,
                gain_db=gain_db,
                max_attempts=4,
            )
            if attempts > 1:
                stats["retried_clips"] += 1
            if not passed:
                stats["flagged_clips"] += 1
                stats["quarantined"] += 1
                ac_fail = (
                    compute_pcm_acoustics(audio, sr) if _sample_len(audio) > 0 else None
                )
                quarantine_path = quarantine_dir / out_path.name
                # Never persist QA-failed clip to production cache; quarantine for inspection (F09)
                if (
                    ac_fail is not None
                    and not ac_fail.has_non_finite
                    and not ac_fail.decode_error
                ):
                    with contextlib.suppress(Exception):
                        pcm = _float32_to_pcm16(audio, np)
                        _encode_pcm_to_mp3(
                            pcm,
                            sr,
                            quarantine_path,
                            gain_db=gain_db,
                            tempo=tempo,
                            kind=None,
                            validate_output=False,
                        )
                with flagged_log.open("a", encoding="utf-8") as fl:
                    fl.write(
                        json.dumps(
                            {
                                "file": out_path.name,
                                "quarantined_path": str(quarantine_path),
                                "kind": kind,
                                "separability": sep,
                                "text": tts_text,
                                "reason": reason,
                                "dur_raw": round(ac_fail.duration_s, 2)
                                if ac_fail
                                else 0.0,
                            },
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
                stats["errors"].append(
                    f"{out_path.name}: QA failed after {attempts} attempts ({reason}) [quarantined]"
                )
            else:
                pcm = _float32_to_pcm16(audio, np)
                sz = _encode_pcm_to_mp3(
                    pcm,
                    sr,
                    out_path,
                    gain_db=gain_db,
                    tempo=tempo,
                    kind=kind,
                    validate_output=True,
                )
                stats["generated"] += 1
                stats["total_bytes"] += sz
        except Exception as exc:  # noqa: BLE001
            stats["errors"].append(f"{out_path.name}: {exc}")

        # Periodic MLX cache flush keeps unified memory flat across multi-thousand-clip runs
        # (mlx-audio 0.6.9 also flushes inside `_generate_icl`).
        if idx % 20 == 0:
            mx.clear_cache()

        done_clips = already_cached + stats["generated"] + len(stats["errors"])
        if callable(on_progress):
            on_progress(done_clips, len(unique_jobs), stats)

        if idx <= 5 or idx % 25 == 0 or idx == len(pending):
            elapsed = time.time() - t0
            rate = (
                stats["generated"] / elapsed
                if elapsed > 0 and stats["generated"] > 0
                else 0.0
            )
            rem = len(pending) - idx
            eta_min = (rem / rate / 60.0) if rate > 0 else 0.0
            mem_gb = mx.get_active_memory() / 1e9
            _atomic_write_json(
                status_file,
                {
                    "run_count": run_number,
                    "done": done_clips,
                    "total": len(unique_jobs),
                    "generated": stats["generated"],
                    "skipped": already_cached,
                    "retried_clips": stats["retried_clips"],
                    "flagged_clips": stats["flagged_clips"],
                    "quarantined": stats["quarantined"],
                    "errors": len(stats["errors"]),
                    "cumulative_generated": prior["cumulative_generated"]
                    + stats["generated"],
                    "cumulative_retried_clips": prior["cumulative_retried_clips"]
                    + stats["retried_clips"],
                    "cumulative_flagged_clips": prior["cumulative_flagged_clips"]
                    + stats["flagged_clips"],
                    "cumulative_quarantined": prior["cumulative_quarantined"]
                    + stats["quarantined"],
                    "cumulative_errors": prior["cumulative_errors"]
                    + len(stats["errors"]),
                    "rate_per_sec": round(rate, 3),
                    "eta_minutes": round(eta_min, 1),
                    "total_mb": round(stats["total_bytes"] / (1024 * 1024), 2),
                    "active_mem_gb": round(mem_gb, 2),
                    "gain_db": gain_db,
                    "tempo": tempo,
                    "ref_audio_sha256": ref_audio_sha256,
                    "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                },
            )

    mx.clear_cache()
    return stats
