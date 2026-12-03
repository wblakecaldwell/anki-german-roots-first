"""German audio synthesis pipeline supporting PiperVoice (CC0 CPU) and optional Qwen3-TTS (Apache 2.0 MLX)."""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor, as_completed
import hashlib
import html
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from typing import Any

DEFAULT_VOICE_PATH = Path("data/voices/de_DE-thorsten_scratch-medium.onnx")
DEFAULT_AUDIO_DIR = Path("data/audio_cache")

# Optional Qwen3-TTS 1.7B-Base-8bit (Apple Silicon MLX, Apache 2.0) defaults
DEFAULT_QWEN3_MODEL_ID = "mlx-community/Qwen3-TTS-12Hz-1.7B-Base-8bit"
DEFAULT_QWEN3_REF_WAV = Path("data/voices/qwen3_ref_b1_teacher.wav")
DEFAULT_QWEN3_REF_TEXT = Path("data/voices/qwen3_ref_b1_teacher.txt")
DEFAULT_QWEN3_AUDIO_DIR = Path("data/audio_cache_qwen3_080x")
DEFAULT_QWEN3_VOICE_ID = "qwen3_ref_b1_teacher_080x"
DEFAULT_QWEN3_TEMPO = 0.80

FFMPEG_BIN = shutil.which("ffmpeg") or ("/opt/homebrew/bin/ffmpeg" if Path("/opt/homebrew/bin/ffmpeg").exists() else "ffmpeg")

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_VOL_MEAN_RE = re.compile(r"mean_volume:\s*([-+]?\d+(?:\.\d+)?)\s*dB")
_VOL_MAX_RE = re.compile(r"max_volume:\s*([-+]?\d+(?:\.\d+)?)\s*dB")
_ALPHA_RE = re.compile(r"[A-Za-zÄÖÜäöüß0-9]")

# Common German abbreviations expanded cleanly before TTS synthesis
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
    (re.compile(r"\bevent\.", re.IGNORECASE), "eventuell"),
    (re.compile(r"\bevtl\.", re.IGNORECASE), "eventuell"),
    (re.compile(r"\s*€"), " Euro"),
    (re.compile(r"%"), " Prozent"),
]


def prepare_tts_text(raw: str, *, ensure_period: bool = True) -> str:
    """Strip HTML tags/entities, expand German abbreviations, and normalize whitespace for clean TTS."""
    text = html.unescape(_HTML_TAG_RE.sub("", raw or "")).strip()
    # Remove learner middot stress indicator (e.g. "auf·machen" -> "aufmachen")
    text = text.replace("·", "")
    for pat, repl in _ABBREV_PATTERNS:
        text = pat.sub(repl, text)
    text = _WS_RE.sub(" ", text).strip()
    if ensure_period and text and text[-1] not in ".!?":
        text += "."
    return text


def audio_filename(kind: str, tts_text: str, voice_id: str = DEFAULT_VOICE_PATH.stem) -> str:
    """Deterministic ASCII, deck-namespaced, content-hashed MP3 filename."""
    prefix = "ag5k_w" if kind == "word" else "ag5k_s"
    digest = hashlib.sha256(f"{voice_id}|{kind}|{tts_text}".encode("utf-8")).hexdigest()[:12]
    return f"{prefix}_{digest}.mp3"


def _synthesize_pcm_bytes(voice: Any, text: str) -> tuple[bytes, int]:
    """Synthesize raw 16-bit mono PCM bytes using an already-loaded PiperVoice."""
    chunks = list(voice.synthesize(text))
    pcm = b"".join(c.audio_int16_bytes for c in chunks)
    sr = int(voice.config.sample_rate)
    return pcm, sr


def _encode_pcm_to_mp3(
    pcm: bytes,
    sample_rate: int,
    out_path: Path,
    *,
    gain_db: float,
    tempo: float = 1.0,
) -> int:
    """Pipe raw PCM directly into ffmpeg and write atomically to out_path; returns file size."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # Use .tmp.mp3 so ffmpeg knows output muxer format is mp3 without ambiguity
    tmp_path = out_path.with_name(f"{out_path.stem}.{os.getpid()}.tmp.mp3")
    gain_str = f"{gain_db:+.1f}dB"
    if not (0.5 <= tempo <= 2.0):
        raise ValueError(f"ffmpeg atempo must be in [0.5, 2.0], got {tempo}")
    af_parts: list[str] = []
    if abs(tempo - 1.0) > 1e-3:
        af_parts.append(f"atempo={tempo:.2f}")
    af_parts.extend(
        [
            f"volume={gain_str}",
            "alimiter=limit=0.95",
            "adelay=40",
            "apad=pad_dur=0.15",
        ]
    )
    af = ",".join(af_parts)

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
    proc = subprocess.run(cmd, input=pcm, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg failed ({proc.returncode}): {proc.stderr.decode('utf-8', 'replace')}")

    size = tmp_path.stat().st_size if tmp_path.exists() else 0
    if size <= 500:
        tmp_path.unlink(missing_ok=True)
        raise RuntimeError(f"Generated MP3 too small ({size} bytes) for {out_path.name}")

    os.replace(tmp_path, out_path)
    return size


def _import_piper_voice() -> Any:
    try:
        from piper import PiperVoice
    except ImportError as exc:
        raise RuntimeError(
            "Piper CPU TTS backend requires the optional `piper` extra (piper-tts, GPL-3.0-or-later). "
            "Install with: uv sync --extra piper"
        ) from exc
    return PiperVoice


def calibrate_voice_gain(
    voice_path: Path,
    sample_texts: list[str],
    *,
    target_mean_db: float = -18.0,
    max_boost_db: float = 9.0,
    cache_json: Path | None = None,
) -> float:
    """Calibrate fixed dB gain over ~20 representative German clips (never uses loudnorm)."""
    if cache_json and cache_json.exists():
        try:
            cached = json.loads(cache_json.read_text(encoding="utf-8"))
            if cached.get("voice") == voice_path.name and isinstance(cached.get("gain_db"), (int, float)):
                return float(cached["gain_db"])
        except Exception:
            pass

    PiperVoice = _import_piper_voice()

    voice = PiperVoice.load(str(voice_path))
    means: list[float] = []
    maxes: list[float] = []

    for raw in sample_texts[:20]:
        text = prepare_tts_text(raw)
        if not text:
            continue
        pcm, sr = _synthesize_pcm_bytes(voice, text)
        if not pcm:
            continue
        cmd = [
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
        ]
        proc = subprocess.run(cmd, input=pcm, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        stderr = proc.stderr.decode("utf-8", "replace")
        m_mean = _VOL_MEAN_RE.search(stderr)
        m_max = _VOL_MAX_RE.search(stderr)
        if m_mean:
            means.append(float(m_mean.group(1)))
        if m_max:
            maxes.append(float(m_max.group(1)))

    if not means:
        gain_db = 3.0
    else:
        avg_mean = sum(means) / len(means)
        # Compute fixed gain to reach target_mean_db, clamped cleanly so alimiter only catches brief peaks
        raw_gain = target_mean_db - avg_mean
        gain_db = round(max(-3.0, min(max_boost_db, raw_gain)), 1)

    if cache_json:
        cache_json.parent.mkdir(parents=True, exist_ok=True)
        cache_json.write_text(
            json.dumps(
                {
                    "voice": voice_path.name,
                    "sample_count": len(means),
                    "avg_mean_db": round(sum(means) / len(means), 2) if means else None,
                    "avg_max_db": round(sum(maxes) / len(maxes), 2) if maxes else None,
                    "gain_db": gain_db,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    return gain_db


# Process-pool worker state (PiperVoice loaded ONCE per worker process!)
_WORKER_VOICE: Any = None
_WORKER_GAIN_DB: float = 3.0


def _init_worker(voice_path_str: str, gain_db: float) -> None:
    global _WORKER_VOICE, _WORKER_GAIN_DB
    PiperVoice = _import_piper_voice()

    # Keep ONNX Runtime single-threaded inside each worker process so 4-6 processes don't fight over cores
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    _WORKER_VOICE = PiperVoice.load(voice_path_str)
    _WORKER_GAIN_DB = gain_db


def _worker_synth_batch(tasks: list[tuple[str, str]]) -> dict[str, Any]:
    """Synthesize a batch of (tts_text, output_path_str) clips in one worker process."""
    generated = 0
    skipped = 0
    total_bytes = 0
    errors: list[str] = []

    for tts_text, out_str in tasks:
        out_path = Path(out_str)
        if out_path.exists() and out_path.stat().st_size > 500:
            skipped += 1
            total_bytes += out_path.stat().st_size
            continue
        try:
            pcm, sr = _synthesize_pcm_bytes(_WORKER_VOICE, tts_text)
            sz = _encode_pcm_to_mp3(pcm, sr, out_path, gain_db=_WORKER_GAIN_DB)
            generated += 1
            total_bytes += sz
        except Exception as exc:
            errors.append(f"{out_path.name}: {exc}")

    return {
        "generated": generated,
        "skipped": skipped,
        "total_bytes": total_bytes,
        "errors": errors,
    }


def generate_audio_batch(
    clips: list[tuple[str, str]],  # [(kind, raw_text), ...]
    *,
    voice_path: Path = DEFAULT_VOICE_PATH,
    audio_dir: Path = DEFAULT_AUDIO_DIR,
    workers: int = 5,
    on_progress: Any = None,
) -> dict[str, Any]:
    """Synthesize all missing audio clips in parallel using persistent PiperVoice workers.

    Returns dict with generated, skipped, total_files, total_bytes, gain_db, errors.
    """
    audio_dir.mkdir(parents=True, exist_ok=True)
    voice_id = voice_path.stem

    # Deduplicate by target filename
    unique_jobs: dict[str, tuple[str, Path]] = {}
    for kind, raw_text in clips:
        tts_text = prepare_tts_text(raw_text, ensure_period=True)
        if not tts_text:
            continue
        fname = audio_filename(kind, tts_text, voice_id=voice_id)
        if fname not in unique_jobs:
            unique_jobs[fname] = (tts_text, audio_dir / fname)

    pending: list[tuple[str, str]] = []
    already_cached = 0
    cached_bytes = 0
    for fname, (tts_text, path) in unique_jobs.items():
        if path.exists() and path.stat().st_size > 500:
            already_cached += 1
            cached_bytes += path.stat().st_size
        else:
            pending.append((tts_text, str(path)))

    gain_cache = audio_dir / "gain_calibration.json"
    gain_db = 0.0
    if gain_cache.exists():
        try:
            cached = json.loads(gain_cache.read_text(encoding="utf-8"))
            if cached.get("voice") == voice_path.name and isinstance(cached.get("gain_db"), (int, float)):
                gain_db = float(cached["gain_db"])
        except Exception:
            pass

    stats: dict[str, Any] = {
        "total_unique": len(unique_jobs),
        "skipped": already_cached,
        "generated": 0,
        "total_bytes": cached_bytes,
        "gain_db": gain_db,
        "errors": [],
    }
    if not pending:
        return stats

    # Calibrate fixed voice gain on 20 representative clips (cached in audio_dir/gain_calibration.json)
    sample_texts = [t for _, (t, _) in list(unique_jobs.items())[:20]]
    gain_db = calibrate_voice_gain(
        voice_path,
        sample_texts,
        cache_json=gain_cache,
    )
    stats["gain_db"] = gain_db

    # Chunk into ~25-clip batches for low IPC overhead and smooth progress reporting
    batch_size = 25
    batches = [pending[i : i + batch_size] for i in range(0, len(pending), batch_size)]
    num_workers = max(1, min(workers, len(batches)))

    done_clips = already_cached
    with ProcessPoolExecutor(
        max_workers=num_workers,
        initializer=_init_worker,
        initargs=(str(voice_path), gain_db),
    ) as pool:
        futures = [pool.submit(_worker_synth_batch, b) for b in batches]
        for fut in as_completed(futures):
            res = fut.result()
            stats["generated"] += res["generated"]
            stats["skipped"] += res["skipped"]
            stats["total_bytes"] += res["total_bytes"]
            stats["errors"].extend(res["errors"])
            done_clips += res["generated"] + res["skipped"] + len(res["errors"])
            if callable(on_progress):
                on_progress(done_clips, len(unique_jobs), stats)

    return stats


# ---------------------------------------------------------------------------
# Optional Qwen3-TTS 1.7B-Base-8bit backend (Apple Silicon MLX, Apache 2.0)
# ---------------------------------------------------------------------------


def _import_qwen3_deps() -> tuple[Any, Any, Any, Any]:
    """Lazily import optional MLX / Qwen3-TTS dependencies so CPU/Linux Piper runs need no MLX."""
    try:
        import mlx.core as mx  # type: ignore[import-not-found]
        import numpy as np  # type: ignore[import-not-found]
        from mlx_audio.tts.utils import load_model  # type: ignore[import-not-found]
        from mlx_audio.utils import load_audio  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "Qwen3-TTS backend requires optional Apple Silicon MLX dependencies "
            "(install with `uv sync --extra qwen3` or `pip install mlx-audio==0.6.9 numpy`). "
            "Use `--backend piper` for CPU-only CC0 synthesis."
        ) from exc
    return mx, np, load_model, load_audio


def _float32_to_pcm16(audio: Any, np: Any) -> bytes:
    """Convert float32 [-1, 1] waveform to little-endian 16-bit signed PCM bytes."""
    clipped = np.clip(audio, -1.0, 1.0)
    return (clipped * 32767.0).astype("<i2").tobytes()


def _qwen3_synthesize_once(
    model: Any,
    ref_audio_mx: Any,
    ref_text: str,
    tts_text: str,
    *,
    max_tokens: int,
    temperature: float,
    np: Any,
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
        chunks.append(np.array(res.audio, dtype=np.float32))
        sr = int(res.sample_rate)
        toks += int(getattr(res, "token_count", 0) or 0)
    if not chunks:
        return np.zeros(0, dtype=np.float32), sr, toks
    audio = np.concatenate(chunks) if len(chunks) > 1 else chunks[0]
    return audio, sr, toks


def check_qwen3_qa(
    kind: str,
    tts_text: str,
    audio: Any,
    sr: int,
    token_count: int,
    max_tokens: int,
    *,
    np: Any | None = None,
) -> tuple[bool, str, float, float]:
    """Validate raw 1.0x Qwen3-TTS waveform for truncation, runaway generation, or silence."""
    if np is None:
        import numpy as np  # type: ignore[import-not-found]

    if audio.size == 0:
        return False, "empty_audio", 0.0, 0.0
    dur = float(audio.size) / float(sr)
    rms = float(math.sqrt(float(np.mean(audio.astype(np.float64) ** 2))))
    n_chars = max(1, len(_ALPHA_RE.findall(tts_text)))

    if token_count >= max_tokens - 2:
        return False, f"hit_max_tokens({token_count}/{max_tokens})", dur, rms
    if rms < 0.008:
        return False, f"too_quiet(rms={rms:.4f})", dur, rms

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
    np: Any,
    max_attempts: int = 4,
) -> tuple[Any, int, bool, str, int]:
    """Generate a Qwen3-TTS clip with deterministic seeded QA retries."""
    n_chars = max(1, len(_ALPHA_RE.findall(tts_text)))
    if kind == "word":
        max_tokens = max(55, min(140, int(n_chars * 2.8) + 40))
    else:
        max_tokens = max(90, min(320, int(n_chars * 2.5) + 70))

    temps = [0.80, 0.70, 0.60, 0.85]
    base_seed = int.from_bytes(hashlib.sha256(f"{kind}|{tts_text}".encode("utf-8")).digest()[:4], "big")

    best_audio = np.zeros(0, dtype=np.float32)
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
        ok, reason, dur, rms = check_qwen3_qa(kind, tts_text, audio, sr, toks, max_tokens, np=np)
        if ok:
            return audio, sr, True, "ok", attempt + 1

        target_dur = (n_chars * 0.065 + 0.35) if kind == "word" else (n_chars * 0.062 + 0.5)
        score = -abs(dur - target_dur) - (5.0 if rms < 0.008 else 0.0) - (5.0 if toks >= max_tokens - 2 else 0.0)
        if audio.size > 0 and score > best_score:
            best_score = score
            best_audio = audio
            best_sr = sr
            best_reason = reason

    return best_audio, best_sr, False, best_reason, max_attempts


def calibrate_qwen3_gain(
    model: Any,
    ref_audio_mx: Any,
    ref_text: str,
    sample_jobs: list[tuple[str, str]],
    *,
    cache_json: Path,
    voice_id: str,
    model_id: str = DEFAULT_QWEN3_MODEL_ID,
    tempo: float = DEFAULT_QWEN3_TEMPO,
    target_mean_db: float = -18.0,
    max_boost_db: float = 9.0,
    mx: Any,
    np: Any,
) -> float:
    """Calibrate fixed dB gain over ~16 representative clips for Qwen3-TTS (cached on disk)."""
    if cache_json.exists():
        try:
            cached = json.loads(cache_json.read_text(encoding="utf-8"))
            if (
                cached.get("voice") == voice_id
                and cached.get("model", model_id) == model_id
                and abs(float(cached.get("tempo", tempo)) - tempo) < 1e-3
                and isinstance(cached.get("gain_db"), (int, float))
            ):
                return float(cached["gain_db"])
        except Exception:
            pass

    means: list[float] = []
    maxes: list[float] = []
    for kind, tts_text in sample_jobs[:16]:
        audio, sr, ok, _, _ = _qwen3_synthesize_with_qa(
            model, ref_audio_mx, ref_text, kind, tts_text, mx=mx, np=np, max_attempts=2
        )
        if not ok or audio.size == 0:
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
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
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

    cache_json.parent.mkdir(parents=True, exist_ok=True)
    cache_json.write_text(
        json.dumps(
            {
                "voice": voice_id,
                "model": model_id,
                "tempo": tempo,
                "sample_count": len(means),
                "avg_mean_db": round(sum(means) / len(means), 2) if means else None,
                "avg_max_db": round(sum(maxes) / len(maxes), 2) if maxes else None,
                "gain_db": gain_db,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return gain_db


def generate_qwen3_audio_batch(
    clips: list[tuple[str, str]],  # [(kind, raw_text), ...]
    *,
    ref_wav: Path = DEFAULT_QWEN3_REF_WAV,
    ref_text_path: Path = DEFAULT_QWEN3_REF_TEXT,
    audio_dir: Path = DEFAULT_QWEN3_AUDIO_DIR,
    voice_id: str = DEFAULT_QWEN3_VOICE_ID,
    model_id: str = DEFAULT_QWEN3_MODEL_ID,
    tempo: float = DEFAULT_QWEN3_TEMPO,
    on_progress: Any = None,
) -> dict[str, Any]:
    """Synthesize missing audio clips using Qwen3-TTS 1.7B-Base-8bit (Apple Silicon MLX, Apache 2.0).

    Uses a single-pass pitch-preserving `ffmpeg atempo` filter on native 1.0x ICL output,
    deterministic waveform QA retries, and periodic `mx.clear_cache()` every 20 clips.
    """
    if not (0.5 <= tempo <= 2.0):
        raise ValueError(f"Qwen3 tempo must be in [0.5, 2.0], got {tempo}")
    audio_dir.mkdir(parents=True, exist_ok=True)

    # Deduplicate by content-hashed filename
    unique_jobs: dict[str, tuple[str, str, Path]] = {}
    for kind, raw_text in clips:
        tts_text = prepare_tts_text(raw_text, ensure_period=True)
        if not tts_text:
            continue
        fname = audio_filename(kind, tts_text, voice_id=voice_id)
        if fname not in unique_jobs:
            unique_jobs[fname] = (kind, tts_text, audio_dir / fname)

    pending: list[tuple[str, str, Path]] = []
    already_cached = 0
    cached_bytes = 0
    for kind, tts_text, path in unique_jobs.values():
        if path.exists() and path.stat().st_size > 500:
            already_cached += 1
            cached_bytes += path.stat().st_size
        else:
            pending.append((kind, tts_text, path))

    gain_cache = audio_dir / "gain_calibration.json"
    gain_db = 0.0
    if gain_cache.exists():
        try:
            cached = json.loads(gain_cache.read_text(encoding="utf-8"))
            if (
                cached.get("voice") == voice_id
                and cached.get("model", model_id) == model_id
                and abs(float(cached.get("tempo", tempo)) - tempo) < 1e-3
                and isinstance(cached.get("gain_db"), (int, float))
            ):
                gain_db = float(cached["gain_db"])
        except Exception:
            pass

    stats: dict[str, Any] = {
        "total_unique": len(unique_jobs),
        "skipped": already_cached,
        "generated": 0,
        "retried_clips": 0,
        "flagged_clips": 0,
        "total_bytes": cached_bytes,
        "gain_db": gain_db,
        "errors": [],
    }
    if not pending:
        return stats

    mx, np, load_model, load_audio = _import_qwen3_deps()
    if not ref_wav.exists():
        raise FileNotFoundError(f"Missing Qwen3 reference audio WAV: {ref_wav}")
    if not ref_text_path.exists():
        raise FileNotFoundError(f"Missing Qwen3 reference transcript: {ref_text_path}")
    ref_text = ref_text_path.read_text(encoding="utf-8").strip()

    model = load_model(model_id)
    ref_audio_mx = load_audio(str(ref_wav), sample_rate=model.sample_rate)

    all_jobs = [(kind, tts_text) for kind, tts_text, _ in unique_jobs.values()]
    cal_step = max(1, len(all_jobs) // 16)
    cal_samples = all_jobs[::cal_step][:16]
    gain_db = calibrate_qwen3_gain(
        model,
        ref_audio_mx,
        ref_text,
        cal_samples,
        cache_json=gain_cache,
        voice_id=voice_id,
        model_id=model_id,
        tempo=tempo,
        mx=mx,
        np=np,
    )
    stats["gain_db"] = gain_db
    mx.clear_cache()

    flagged_log = audio_dir / "qa_flagged.jsonl"
    status_file = audio_dir / "status.json"
    t0 = time.time()

    for idx, (kind, tts_text, out_path) in enumerate(pending, start=1):
        try:
            audio, sr, passed, reason, attempts = _qwen3_synthesize_with_qa(
                model, ref_audio_mx, ref_text, kind, tts_text, mx=mx, np=np, max_attempts=4
            )
            if attempts > 1:
                stats["retried_clips"] += 1
            if not passed:
                stats["flagged_clips"] += 1
                with flagged_log.open("a", encoding="utf-8") as fl:
                    fl.write(
                        json.dumps(
                            {
                                "file": out_path.name,
                                "kind": kind,
                                "text": tts_text,
                                "reason": reason,
                                "dur_raw": round(float(audio.size) / float(sr), 2) if audio.size else 0.0,
                            },
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
            if audio.size == 0:
                raise RuntimeError(f"Empty audio after {attempts} attempts ({reason})")

            pcm = _float32_to_pcm16(audio, np)
            sz = _encode_pcm_to_mp3(pcm, sr, out_path, gain_db=gain_db, tempo=tempo)
            stats["generated"] += 1
            stats["total_bytes"] += sz
        except Exception as exc:
            stats["errors"].append(f"{out_path.name}: {exc}")

        # Critical: _generate_icl omits mx.clear_cache() in mlx-audio 0.6.9
        if idx % 20 == 0:
            mx.clear_cache()

        done_clips = already_cached + stats["generated"] + len(stats["errors"])
        if callable(on_progress):
            on_progress(done_clips, len(unique_jobs), stats)

        if idx <= 5 or idx % 25 == 0 or idx == len(pending):
            elapsed = time.time() - t0
            rate = stats["generated"] / elapsed if elapsed > 0 and stats["generated"] > 0 else 0.0
            rem = len(pending) - idx
            eta_min = (rem / rate / 60.0) if rate > 0 else 0.0
            mem_gb = mx.get_active_memory() / 1e9
            tmp_status = status_file.with_suffix(".json.tmp")
            tmp_status.write_text(
                json.dumps(
                    {
                        "done": done_clips,
                        "total": len(unique_jobs),
                        "generated": stats["generated"],
                        "skipped": already_cached,
                        "retried_clips": stats["retried_clips"],
                        "flagged_clips": stats["flagged_clips"],
                        "errors": len(stats["errors"]),
                        "rate_per_sec": round(rate, 3),
                        "eta_minutes": round(eta_min, 1),
                        "total_mb": round(stats["total_bytes"] / (1024 * 1024), 2),
                        "active_mem_gb": round(mem_gb, 2),
                        "gain_db": gain_db,
                        "tempo": tempo,
                        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            os.replace(tmp_status, status_file)

    mx.clear_cache()
    return stats
