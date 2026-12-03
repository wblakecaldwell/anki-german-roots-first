#!/usr/bin/env python3
"""Reproducible Qwen3-TTS VoiceDesign script and SHA-256 verifier for the reference voice (REQ-AUDI-09).

The committed 178 KiB synthetic reference clip (`assets/voices/qwen3_ref_b1_teacher.wav`)
and transcript (`assets/voices/qwen3_ref_b1_teacher.txt`) are released under CC BY-SA 4.0
and serve as the canonical in-context learning (ICL) voice prompt for
`mlx-community/Qwen3-TTS-12Hz-1.7B-Base-8bit`.

Usage:
    # Verify committed reference voice checksums (100% offline, default):
    uv run python scripts/design_reference_voice.py --verify-only

    # Synthesize a fresh synthetic VoiceDesign candidate locally on Apple Silicon MLX:
    uv run --extra qwen3 python scripts/design_reference_voice.py --synthesize --out-dir data/voices/candidate
"""

from __future__ import annotations

import argparse
import sys
import wave
from pathlib import Path

from anki_german.audio import (
    DEFAULT_QWEN3_REF_TEXT,
    DEFAULT_QWEN3_REF_WAV,
    DEFAULT_QWEN3_VOICEDESIGN_MODEL_ID,
    DEFAULT_QWEN3_VOICEDESIGN_REVISION,
    EXPECTED_QWEN3_REF_TEXT_SHA256,
    EXPECTED_QWEN3_REF_WAV_SHA256,
    resolve_reference_voice_paths,
    sha256_file,
    verify_reference_voice,
)

VOICE_DESIGN_INSTRUCT = (
    "A clear, warm, articulate native German language teacher speaking standard "
    "Bundesdeutsch with crisp pronunciation, steady moderate pacing, and clean "
    "studio acoustics suitable for B1 learners."
)
VOICE_DESIGN_REF_TEXT = (
    "Das ist eine schwere Entscheidung, aber ich mache das Fenster auf."
)
VOICE_DESIGN_SEED = 20261201
VOICE_DESIGN_TEMPERATURE = 0.70


def synthesize_reference_voice(
    out_dir: Path,
    *,
    model_id: str = DEFAULT_QWEN3_VOICEDESIGN_MODEL_ID,
    revision: str = DEFAULT_QWEN3_VOICEDESIGN_REVISION,
    instruct: str = VOICE_DESIGN_INSTRUCT,
    text: str = VOICE_DESIGN_REF_TEXT,
    seed: int = VOICE_DESIGN_SEED,
    temperature: float = VOICE_DESIGN_TEMPERATURE,
) -> tuple[Path, Path]:
    """Synthesize a synthetic reference voice WAV + transcript using Qwen3-TTS VoiceDesign on MLX."""
    try:
        import mlx.core as mx  # type: ignore[import-not-found]
        import numpy as np  # type: ignore[import-not-found]
        from huggingface_hub import snapshot_download  # type: ignore[import-not-found]
        from mlx_audio.tts.utils import load_model  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "VoiceDesign synthesis requires Apple Silicon MLX dependencies "
            "(install with `uv sync --extra qwen3`)."
        ) from exc

    local_dir = snapshot_download(repo_id=model_id, revision=revision)
    model = load_model(local_dir)
    mx.random.seed(seed)

    chunks = []
    sr = 24000
    for res in model.generate_voice_design(
        text=text,
        instruct=instruct,
        language="German",
        temperature=temperature,
        verbose=False,
    ):
        chunks.append(np.array(res.audio, dtype=np.float32))
        sr = int(res.sample_rate)

    if not chunks:
        raise RuntimeError("VoiceDesign synthesis produced empty audio")
    waveform = np.concatenate(chunks) if len(chunks) > 1 else chunks[0]
    pcm16 = (np.clip(waveform, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()

    out_dir.mkdir(parents=True, exist_ok=True)
    wav_path = out_dir / DEFAULT_QWEN3_REF_WAV.name
    txt_path = out_dir / DEFAULT_QWEN3_REF_TEXT.name

    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16)
    txt_path.write_text(f"{text}\n", encoding="utf-8")
    mx.clear_cache()
    return wav_path, txt_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify or synthesize the Qwen3-TTS reference voice asset (REQ-AUDI-09)."
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Verify committed reference voice WAV and transcript SHA-256 digests offline.",
    )
    parser.add_argument(
        "--synthesize",
        action="store_true",
        help="Run local Apple Silicon MLX VoiceDesign synthesis into --out-dir.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("data/voices/candidate"),
        help="Output directory when running --synthesize.",
    )
    parser.add_argument("--seed", type=int, default=VOICE_DESIGN_SEED)
    args = parser.parse_args(argv)

    if args.synthesize:
        wav_path, txt_path = synthesize_reference_voice(args.out_dir, seed=args.seed)
        print(f"Synthesized {wav_path} (sha256={sha256_file(wav_path)})")
        print(f"Transcript  {txt_path} (sha256={sha256_file(txt_path)})")
        return 0

    # Default mode: offline SHA-256 verification of committed reference voice assets
    ref_wav, ref_txt = resolve_reference_voice_paths()
    wav_sha, ref_text = verify_reference_voice(
        ref_wav,
        ref_txt,
        expected_wav_sha256=EXPECTED_QWEN3_REF_WAV_SHA256,
        expected_text_sha256=EXPECTED_QWEN3_REF_TEXT_SHA256,
    )
    print(f"OK reference WAV:  {ref_wav} (sha256={wav_sha})")
    print(f"OK reference text: {ref_txt} ({ref_text!r})")
    print(
        f"Pinned VoiceDesign model: {DEFAULT_QWEN3_VOICEDESIGN_MODEL_ID}@{DEFAULT_QWEN3_VOICEDESIGN_REVISION}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
