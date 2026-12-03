"""Offline unit tests for Qwen3-TTS audio pipeline and local MLX German ASR verifier."""

from __future__ import annotations

from pathlib import Path

import pytest

from anki_german import audio

REPO_ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# Seam 1: Reproducible Reference Voice Asset & SHA-256 Verification (REQ-AUDI-09, F06)
# ---------------------------------------------------------------------------


def test_committed_reference_voice_assets_match_expected_sha256() -> None:
    """Fresh-clone reference voice WAV, transcript, and VoiceDesign script exist with verified SHA-256."""
    ref_wav, ref_txt = audio.resolve_reference_voice_paths()
    assert ref_wav.is_file(), f"Missing tracked reference WAV: {ref_wav}"
    assert ref_txt.is_file(), f"Missing tracked reference transcript: {ref_txt}"

    wav_sha, ref_text = audio.verify_reference_voice(ref_wav, ref_txt)
    assert wav_sha == audio.EXPECTED_QWEN3_REF_WAV_SHA256
    assert (
        ref_text == "Das ist eine schwere Entscheidung, aber ich mache das Fenster auf."
    )
    assert (REPO_ROOT / "scripts" / "design_reference_voice.py").is_file()


def test_verify_reference_voice_rejects_tampered_wav_or_text(tmp_path: Path) -> None:
    """SHA-256 verification raises ValueError if reference WAV or transcript is corrupted."""
    bad_wav = tmp_path / "qwen3_ref_b1_teacher.wav"
    bad_txt = tmp_path / "qwen3_ref_b1_teacher.txt"
    bad_wav.write_bytes(b"RIFFcorrupted-wav-payload")
    bad_txt.write_text(
        "Das ist eine schwere Entscheidung, aber ich mache das Fenster auf.\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        audio.verify_reference_voice(
            bad_wav,
            bad_txt,
            expected_wav_sha256=audio.EXPECTED_QWEN3_REF_WAV_SHA256,
        )

    good_wav, _ = audio.resolve_reference_voice_paths()
    bad_txt.write_text("Tampered transcript.\n", encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        audio.verify_reference_voice(
            good_wav,
            bad_txt,
            expected_wav_sha256=audio.EXPECTED_QWEN3_REF_WAV_SHA256,
            expected_text_sha256=audio.EXPECTED_QWEN3_REF_TEXT_SHA256,
        )


# ---------------------------------------------------------------------------
# Seam 2: Text Normalization & 19 tts_word Grammar Fixes (F01, F02, F05, F08, F14)
# ---------------------------------------------------------------------------


def test_prepare_tts_text_never_expands_event_and_fixes_euro_and_scores() -> None:
    """F01/F14: Event. never becomes eventuell, €50 spaces cleanly, 2:2 expands without breaking 14:30."""
    assert audio.prepare_tts_text("das Event.") == "das Event."
    assert (
        audio.prepare_tts_text("Die Organisation plant ein großes **Event**.")
        == "Die Organisation plant ein großes Event."
    )
    # Standard German abbreviation evtl. still expands
    assert (
        audio.prepare_tts_text("Das klappt evtl. morgen.")
        == "Das klappt eventuell morgen."
    )
    # Prefix and suffix euro signs
    assert (
        audio.prepare_tts_text("Das kostet €50 am Tag.") == "Das kostet Euro 50 am Tag."
    )
    assert audio.prepare_tts_text("Das kostet 50 €.") == "Das kostet 50 Euro."
    # Sports score vs clock time
    assert (
        audio.prepare_tts_text("Das Tor zum 2:2 war der perfekte **Ausgleich**.")
        == "Das Tor zum 2 zu 2 war der perfekte Ausgleich."
    )
    assert (
        audio.prepare_tts_text("Der Zug fährt um 14:30 Uhr ab.")
        == "Der Zug fährt um 14:30 Uhr ab."
    )


def test_prepare_tts_text_strips_control_chars_markdown_and_middot() -> None:
    """F02/REQ-SRC-09: Strips \\x7f, C0/C1/U+FFFD, Markdown **...**, HTML tags, and middot."""
    raw = "Ich bin ein **bisschen** m\x7fde.\x00\x85\ufffd"
    assert audio.find_control_chars(raw) == ["0x7f", "0x0", "0x85", "0xfffd"]
    assert audio.prepare_tts_text(raw) == "Ich bin ein bisschen mde."
    with pytest.raises(ValueError, match="control character"):
        audio.prepare_tts_text(raw, strict_controls=True)

    assert (
        audio.prepare_tts_text("Sie **macht** das Fenster **auf**.")
        == "Sie macht das Fenster auf."
    )
    assert audio.prepare_tts_text("auf·machen") == "aufmachen."
    assert audio.prepare_tts_text("Ich &amp; <b>du</b>.") == "Ich & du."


def test_prepare_tts_text_no_duplicate_period_after_closing_quotes() -> None:
    """F05/REQ-AUDI-08: Never appends duplicate trailing period after closing quotes, brackets, or ellipsis."""
    assert audio.prepare_tts_text("„Kommst du mit?“ „Ja!“") == "„Kommst du mit?“ „Ja!“"
    assert (
        audio.prepare_tts_text("„Kommst du mit?“ – „Nein, ich kann nicht.“")
        == "„Kommst du mit?“ – „Nein, ich kann nicht.“"
    )
    assert audio.prepare_tts_text('Er rief: "Hilfe!"') == 'Er rief: "Hilfe!"'
    assert audio.prepare_tts_text("Er wartete …") == "Er wartete …"
    assert audio.prepare_tts_text("Er sagte: „Hallo“") == "Er sagte: „Hallo“."
    assert audio.prepare_tts_text("das Haus") == "das Haus."


@pytest.mark.parametrize(
    ("lemma", "gender", "expected"),
    [
        # All 16 definite adjectival nouns from audit F08
        ("Deutscher", "m", "der Deutsche."),
        ("Neues", "n", "das Neue."),
        ("Vorsitzender", "m", "der Vorsitzende."),
        ("Zweiter", "m", "der Zweite."),
        ("Beamter", "m", "der Beamte."),
        ("Einzelner", "m", "der Einzelne."),
        ("Erster", "m", "der Erste."),
        ("Toter", "m", "der Tote."),
        ("Gleiches", "n", "das Gleiche."),
        ("Bestes", "n", "das Beste."),
        ("Grüner", "m", "der Grüne."),
        ("Abgeordneter", "m", "der Abgeordnete."),
        ("Gutes", "n", "das Gute."),
        ("Betroffener", "m", "der Betroffene."),
        ("Verantwortlicher", "m", "der Verantwortliche."),
        ("Bester", "m", "der Beste."),
    ],
)
def test_format_tts_word_fixes_all_16_adjectival_nouns(
    lemma: str, gender: str, expected: str
) -> None:
    """F08: All 16 definite adjectival nouns speak weak -e form instead of strong -er/-es."""
    morph_without_def = {"gender": gender, "adjectival": True}
    assert audio.format_tts_word(lemma, "noun", morph_without_def) == expected

    art = "der" if gender == "m" else "das"
    morph_with_def = {
        "gender": gender,
        "article": art,
        "adjectival": True,
        "definite_nom": expected[:-1],
    }
    assert audio.format_tts_word(lemma, "noun", morph_with_def) == expected


@pytest.mark.parametrize(
    ("lemma", "stale_gender", "expected"),
    [
        # All 3 plural-only nouns from audit F08
        ("Daten", "n", "die Daten."),
        ("Menschenrechte", "n", "die Menschenrechte."),
        ("Stadtwerke", "m", "die Stadtwerke."),
    ],
)
def test_format_tts_word_fixes_all_3_plural_only_nouns(
    lemma: str, stale_gender: str, expected: str
) -> None:
    """F08: Plural-only nouns speak plural article `die` even if stale singular gender exists."""
    assert (
        audio.format_tts_word(
            lemma, "noun", {"gender": "pl", "article": "die", "plural_only": True}
        )
        == expected
    )
    assert (
        audio.format_tts_word(
            lemma, "noun", {"gender": stale_gender, "plural_only": True}
        )
        == expected
    )
    assert (
        audio.format_tts_word(
            lemma, "noun", {"gender": stale_gender, "plural": "pl. only"}
        )
        == expected
    )


def test_format_tts_word_handles_countries_reflexives_and_override() -> None:
    """Articleless countries omit article, die Schweiz keeps die, tts_override takes precedence."""
    assert (
        audio.format_tts_word("Deutschland", "noun", {"gender": "n"}) == "Deutschland."
    )
    assert (
        audio.format_tts_word("Schweiz", "noun", {"gender": "f", "article": "die"})
        == "die Schweiz."
    )
    assert (
        audio.format_tts_word("freuen", "verb", {"reflexive": True}) == "sich freuen."
    )
    assert (
        audio.format_tts_word("My", "noun", {"gender": "n"}, tts_override="das Mü.")
        == "das Mü."
    )
    assert (
        audio.format_tts_word(
            "My", "noun", {"gender": "n"}, tts_override={"word": "das Mü"}
        )
        == "das Mü."
    )


# ---------------------------------------------------------------------------
# Seam 3: 6-Dimension Cache Key, Dual-Separability Verbs & Store Loading (F03, F04, REQ-SRC-09)
# ---------------------------------------------------------------------------


def test_audio_filename_changes_across_all_six_req_audi_07_dimensions() -> None:
    """F04/REQ-AUDI-07: Changing any of text, separability, voice_id, model_id, tempo, or ref_audio_sha256 alters hash."""
    base = audio.audio_filename(
        "word",
        "umgehen.",
        voice_id=audio.DEFAULT_QWEN3_VOICE_ID,
        separability="sep",
        model_id=audio.DEFAULT_QWEN3_MODEL_ID,
        tempo=0.80,
        ref_audio_sha256=audio.EXPECTED_QWEN3_REF_WAV_SHA256,
    )
    assert base.startswith("ag5k_w_") and base.endswith(".mp3")

    variants = {
        "text": audio.audio_filename("word", "aufgehen.", separability="sep"),
        "separability": audio.audio_filename("word", "umgehen.", separability="insep"),
        "voice_id": audio.audio_filename(
            "word", "umgehen.", voice_id="custom_voice", separability="sep"
        ),
        "model_id": audio.audio_filename(
            "word",
            "umgehen.",
            separability="sep",
            model_id="mlx-community/Qwen3-TTS-other",
        ),
        "tempo": audio.audio_filename(
            "word", "umgehen.", separability="sep", tempo=0.90
        ),
        "ref_audio_sha256": audio.audio_filename(
            "word",
            "umgehen.",
            separability="sep",
            ref_audio_sha256="0" * 64,
        ),
        "kind": audio.audio_filename("sent", "umgehen.", separability="sep"),
    }
    for dim, fn in variants.items():
        assert fn != base, f"Changing dimension {dim!r} failed to change audio_filename"


@pytest.mark.parametrize(
    "lemma",
    ["umgehen", "wiederholen", "überlegen", "übersetzen"],
)
def test_all_four_dual_separability_verb_pairs_hash_and_seed_distinctly(
    lemma: str,
) -> None:
    """F03/REQ-AUDI-06: All 4 dual-separability verb pairs produce distinct filenames and synthesis seeds."""
    fn_sep = audio.audio_filename("word", f"{lemma}.", separability="sep")
    fn_insep = audio.audio_filename("word", f"{lemma}.", separability="insep")
    assert fn_sep != fn_insep, f"{lemma} sep and insep collided on {fn_sep}"

    seed_sep = audio.compute_synthesis_seed("word", f"{lemma}.", separability="sep")
    seed_insep = audio.compute_synthesis_seed("word", f"{lemma}.", separability="insep")
    assert seed_sep != seed_insep, f"{lemma} sep and insep collided on synthesis seed"


def test_collect_audio_jobs_from_card_source_yaml_and_verify_dual_sep(
    tmp_path: Path,
) -> None:
    """REQ-SRC-09 & F03: Collects word + sentence jobs straight from deck/cards/*.yaml + deck/order.yaml."""
    from anki_german.store import (
        ORDER_SCHEMA_VERSION,
        Card,
        CardExample,
        DeckOrder,
        OrderEntry,
        OrderPolicy,
        OrderSignOff,
        OrderSummary,
        SchedulingOverrides,
        save_cards,
        save_order,
    )

    cards_dir = tmp_path / "deck" / "cards"
    order_path = tmp_path / "deck" / "order.yaml"
    cards = {
        "umgehen|verb|sep": Card(
            canonical_key="umgehen|verb|sep",
            lemma="umgehen",
            pos="verb",
            ipa="ˈʊmˌɡeːən",
            morphology={"separable": True},
            definition="to deal with",
            example=CardExample(
                de="Wir **gehen** gut mit diesem Problem **um**.",
                en="We deal well with this problem.",
            ),
        ),
        "umgehen|verb|insep": Card(
            canonical_key="umgehen|verb|insep",
            lemma="umgehen",
            pos="verb",
            ipa="ʊmˈɡeːən",
            morphology={"separable": False},
            definition="to avoid",
            example=CardExample(
                de="Sie **umgehen** das Hindernis.",
                en="They avoid the obstacle.",
            ),
        ),
        "Deutscher|noun|m": Card(
            canonical_key="Deutscher|noun|m",
            lemma="Deutscher",
            pos="noun",
            ipa="ˈdɔɪ̯tʃɐ",
            morphology={"gender": "m", "article": "der", "adjectival": True},
            definition="German person",
            example=CardExample(
                de="Der **Deutsche** wohnt in Berlin.",
                en="The German lives in Berlin.",
            ),
        ),
    }
    entries = [
        OrderEntry(key="umgehen|verb|insep", origin="core", freq_rank=10),
        OrderEntry(key="umgehen|verb|sep", origin="core", freq_rank=20),
        OrderEntry(key="Deutscher|noun|m", origin="core", freq_rank=30),
    ]
    manifest = DeckOrder(
        schema_version=ORDER_SCHEMA_VERSION,
        policy=OrderPolicy(),
        summary=OrderSummary(
            total_count=3, core_count=3, pulled_forward_count=0, added_root_count=0
        ),
        sign_off=OrderSignOff(),
        scheduling_overrides=SchedulingOverrides(),
        order=entries,
    )
    save_cards(cards, cards_dir)
    save_order(manifest, order_path)

    jobs = audio.collect_audio_jobs_from_store(cards_dir, order_path)
    by_key_kind = {(j.canonical_key, j.kind): j for j in jobs}
    assert by_key_kind[("Deutscher|noun|m", "word")].tts_text == "der Deutsche."
    assert (
        by_key_kind[("umgehen|verb|sep", "sent")].tts_text
        == "Wir gehen gut mit diesem Problem um."
    )
    assert (
        by_key_kind[("umgehen|verb|sep", "word")].filename
        != by_key_kind[("umgehen|verb|insep", "word")].filename
    )
    assert by_key_kind[("umgehen|verb|sep", "word")].separability == "sep"
    assert by_key_kind[("umgehen|verb|insep", "word")].separability == "insep"
    assert audio.verify_dual_separability_filenames(jobs) == []


def test_dual_separability_prefix_stem_energy_ratio_distinguishes_stress() -> None:
    """F03: Acoustic stress helper distinguishes prefix-stressed (`sep`) vs stem-stressed (`insep`) clips."""
    sr = 1000
    # Separable: strong prefix (0.4 amplitude, first 400ms), softer stem (0.1 amplitude, next 600ms)
    sep_wave = [0.4 if i % 2 == 0 else -0.4 for i in range(400)] + [
        0.1 if i % 2 == 0 else -0.1 for i in range(600)
    ]
    # Inseparable: softer prefix (0.1 amplitude), stronger stem (0.4 amplitude)
    insep_wave = [0.1 if i % 2 == 0 else -0.1 for i in range(400)] + [
        0.4 if i % 2 == 0 else -0.4 for i in range(600)
    ]
    assert audio.estimate_prefix_stem_energy_ratio_db(sep_wave, sr) > 3.0
    assert audio.estimate_prefix_stem_energy_ratio_db(insep_wave, sr) < -3.0


# ---------------------------------------------------------------------------
# Seam 4: FFmpeg Limiter, Active-RMS Floors, NaN Guard, Clipping & Pace Attribution
# ---------------------------------------------------------------------------


def _make_sine_like(n_samples: int, amp: float) -> list[float]:
    """Deterministic alternating waveform with exact RMS == amp and peak == amp."""
    return [amp if (i % 2 == 0) else -amp for i in range(n_samples)]


def test_build_ffmpeg_audio_filter_sets_level_false_and_atempo_precision() -> None:
    """F10 & F12: alimiter includes :level=false (caps peaks < 0.99) and atempo uses :.4g."""
    af = audio.build_ffmpeg_audio_filter(gain_db=1.4, tempo=0.80)
    parts = af.split(",")
    assert "alimiter=limit=0.95:level=false" in parts
    assert "alimiter=limit=0.95" not in parts
    assert "atempo=0.8" in parts
    assert "volume=+1.4dB" in parts
    assert "adelay=40" in parts
    assert "apad=pad_dur=0.15" in parts

    af_fine = audio.build_ffmpeg_audio_filter(gain_db=0.0, tempo=0.875)
    assert "atempo=0.875" in af_fine.split(",")

    af_unit = audio.build_ffmpeg_audio_filter(gain_db=0.0, tempo=1.0)
    assert all(not p.startswith("atempo=") for p in af_unit.split(","))

    with pytest.raises(ValueError, match="atempo"):
        audio.build_ffmpeg_audio_filter(gain_db=0.0, tempo=0.40)


def test_check_qwen3_qa_rejects_nan_silence_and_enforces_active_rms_floors() -> None:
    """F09/F11/F16: Rejects NaN/Inf, pure silence, and clips below -29 dBFS (word) / -26 dBFS (sent)."""
    sr = 24000
    # 1. NaN must NEVER pass QA (previously bypassed `rms < 0.008` because `nan < 0.008` is False)
    nan_wave = [float("nan")] * sr
    ok, reason, _, _ = audio.check_qwen3_qa("word", "das Haus.", nan_wave, sr, 20, 80)
    assert not ok
    assert "non_finite" in reason

    inf_wave = [float("inf")] * sr
    ok_inf, reason_inf, _, _ = audio.check_qwen3_qa(
        "word", "das Haus.", inf_wave, sr, 20, 80
    )
    assert not ok_inf
    assert "non_finite" in reason_inf

    # 2. Pure silence fails active-RMS floor
    silent_wave = [0.0] * sr
    ok_sil, reason_sil, _, _ = audio.check_qwen3_qa(
        "word", "das Haus.", silent_wave, sr, 20, 80
    )
    assert not ok_sil
    assert "quiet" in reason_sil or "silent" in reason_sil

    # 3. Quiet word (-31.5 dBFS like #4044 sexy) fails word floor (-29.0 dBFS)
    amp_neg31_5 = 10.0 ** (-31.5 / 20.0)
    quiet_word = _make_sine_like(sr, amp_neg31_5)
    ok_qw, reason_qw, _, _ = audio.check_qwen3_qa(
        "word", "sexy.", quiet_word, sr, 20, 80
    )
    assert not ok_qw
    assert "quiet" in reason_qw

    # Clean word at -20 dBFS passes
    amp_neg20 = 10.0 ** (-20.0 / 20.0)
    good_word = _make_sine_like(sr, amp_neg20)
    ok_gw, reason_gw, _, _ = audio.check_qwen3_qa(
        "word", "sexy.", good_word, sr, 20, 80
    )
    assert ok_gw, reason_gw

    # 4. Quiet sentence at -28.0 dBFS fails sentence floor (-26.0 dBFS)
    amp_neg28 = 10.0 ** (-28.0 / 20.0)
    quiet_sent = _make_sine_like(sr * 2, amp_neg28)
    ok_qs, reason_qs, _, _ = audio.check_qwen3_qa(
        "sent", "Das ist ein kurzer Satz.", quiet_sent, sr, 40, 150
    )
    assert not ok_qs
    assert "quiet" in reason_qs

    # Clean sentence at -16 dBFS passes
    amp_neg16 = 10.0 ** (-16.0 / 20.0)
    good_sent = _make_sine_like(sr * 2, amp_neg16)
    ok_gs, reason_gs, _, _ = audio.check_qwen3_qa(
        "sent", "Das ist ein kurzer Satz.", good_sent, sr, 40, 150
    )
    assert ok_gs, reason_gs


def test_validate_acoustics_rejects_silence_and_clipping_but_allows_dialog_pauses() -> (
    None
):
    """F10/F11/F16/F19: Rejects silence & peak >= 0.99; allows natural dialog pauses (820ms)."""
    sr = 22050
    # Pure silence fails even if duration is 0.5s
    sil_ac = audio.compute_pcm_acoustics([0.0] * (sr // 2), sr)
    sil_ok, sil_reasons = audio.validate_acoustics(sil_ac, kind="word")
    assert not sil_ok
    assert any("active_rms" in r or "silent" in r for r in sil_reasons)

    # Clipped waveform (peak >= 0.99) fails
    clipped_wave = _make_sine_like(sr, 0.995)
    clip_ac = audio.compute_pcm_acoustics(clipped_wave, sr)
    clip_ok, clip_reasons = audio.validate_acoustics(clip_ac, kind="sent")
    assert not clip_ok
    assert any("peak" in r or "clip" in r for r in clip_reasons)

    # F19 guardrail: Natural 2-speaker dialog pause (820ms internal silence, -16 dBFS active speech, peak 0.5) PASSES
    amp = 10.0 ** (-16.0 / 20.0)
    dialog_wave = (
        _make_sine_like(int(sr * 0.6), amp)
        + [0.0] * int(sr * 0.82)
        + _make_sine_like(int(sr * 0.8), amp)
    )
    dlg_ac = audio.compute_pcm_acoustics(dialog_wave, sr)
    assert dlg_ac.max_internal_silence_ms >= 800.0
    dlg_ok, dlg_reasons = audio.validate_acoustics(dlg_ac, kind="sent")
    assert dlg_ok, f"Natural dialog pause falsely rejected: {dlg_reasons}"


def test_is_valid_cached_mp3_rejects_large_silent_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F11: A > 500 B pure-silence MP3 is rejected by active-RMS validation instead of passing size > 500."""
    fake_mp3 = tmp_path / "ag5k_w_deadbeef0001.mp3"
    fake_mp3.write_bytes(b"\xff\xfb" + b"\x00" * 600)  # > 500 bytes

    # Mock MP3 decoder to return pure silence
    monkeypatch.setattr(
        audio, "decode_mp3_to_float32", lambda _p: ([0.0] * 11025, 22050)
    )
    assert not audio.is_valid_cached_mp3(fake_mp3, kind="word")

    # Mock MP3 decoder to return clean speech at -18 dBFS
    amp = 10.0 ** (-18.0 / 20.0)
    monkeypatch.setattr(
        audio, "decode_mp3_to_float32", lambda _p: (_make_sine_like(22050, amp), 22050)
    )
    assert audio.is_valid_cached_mp3(fake_mp3, kind="word")


def test_pace_detection_uses_explicit_tempo_not_voice_id_substring() -> None:
    """F20: Pace attribution inspects explicit `tempo: float`, never brittle `'080x' in vid_lower`."""
    assert audio.format_pace_note(0.80) == ", 0.80x learner pace"
    assert audio.format_pace_note(0.85) == ", 0.85x learner pace"
    assert audio.format_pace_note(1.0) == ""

    # Voice ID without "080x" still gets learner pace when tempo=0.80
    _, desc_custom = audio.describe_audio_attribution(
        "qwen3_custom_teacher", tempo=0.80
    )
    assert "0.80x learner pace" in desc_custom

    # Voice ID containing "080x" does NOT falsely claim 0.80x when tempo=1.0
    _, desc_unit = audio.describe_audio_attribution(
        "qwen3_ref_b1_teacher_080x", tempo=1.0
    )
    assert "0.80x" not in desc_unit


# ---------------------------------------------------------------------------
# Seam 5: QA Quarantine, Strict Gain Calibration, status.json Resume & Orphan Pruning (F04, F09, F12)
# ---------------------------------------------------------------------------


class _FakeMXRandom:
    def __init__(self) -> None:
        self.seeds: list[int] = []

    def seed(self, s: int) -> None:
        self.seeds.append(s)


class _FakeMX:
    def __init__(self) -> None:
        self.random = _FakeMXRandom()
        self.clear_count = 0

    def clear_cache(self) -> None:
        self.clear_count += 1

    def get_active_memory(self) -> float:
        return 1.2e9


class _FakeGenResult:
    def __init__(
        self, samples: list[float], sr: int = 24000, token_count: int = 25
    ) -> None:
        self.audio = samples
        self.sample_rate = sr
        self.token_count = token_count


class _FakeQwenModel:
    sample_rate = 24000

    def __init__(self, generator_fn: object) -> None:
        self._fn = generator_fn

    def generate(self, *, text: str, **kwargs: object) -> list[_FakeGenResult]:
        return self._fn(text, **kwargs)  # type: ignore[operator]


def test_calibrate_qwen3_gain_validates_all_dimensions_and_refuses_stale_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F04: gain_calibration.json strictly requires matching voice, model, tempo, ref_audio_sha256, target_mean_db, sample_count>=16."""
    cache_json = tmp_path / "gain_calibration.json"
    # Stale cache missing ref_audio_sha256 and with sample_count < 16 must NOT be trusted
    cache_json.write_text(
        '{"voice": "v1", "model": "m1", "tempo": 0.80, "sample_count": 4, "gain_db": 7.7}',
        encoding="utf-8",
    )

    amp = 10.0 ** (-20.0 / 20.0)
    fake_model = _FakeQwenModel(
        lambda text, **_kw: [
            _FakeGenResult(
                _make_sine_like(24000 * (2 if len(text) > 25 else 1), amp),
                sr=24000,
                token_count=20,
            )
        ]
    )
    fake_mx = _FakeMX()

    class _FakeProc:
        returncode = 0
        stderr = b"mean_volume: -20.0 dB\nmax_volume: -6.0 dB\n"

    monkeypatch.setattr(audio.subprocess, "run", lambda *a, **kw: _FakeProc())
    gain = audio.calibrate_qwen3_gain(
        fake_model,
        ref_audio_mx=b"ref",
        ref_text="ref",
        sample_jobs=[
            ("word", "das Haus.")
        ],  # tiny slice; should use fixed 16-clip stratified seeds
        cache_json=cache_json,
        voice_id="v1",
        model_id="m1",
        tempo=0.80,
        ref_audio_sha256="a" * 64,
        mx=fake_mx,
        np=None,
    )
    assert gain == 2.0  # target -18.0 - (-20.0)
    saved = __import__("json").loads(cache_json.read_text(encoding="utf-8"))
    assert saved["ref_audio_sha256"] == "a" * 64
    assert saved["sample_count"] == 16
    assert saved["target_mean_db"] == -18.0

    # Different ref_audio_sha256 MUST invalidate the cache
    gain_cached = audio.calibrate_qwen3_gain(
        None,  # proves cache hit when all 6 dimensions match
        ref_audio_mx=b"ref",
        ref_text="ref",
        sample_jobs=[],
        cache_json=cache_json,
        voice_id="v1",
        model_id="m1",
        tempo=0.80,
        ref_audio_sha256="a" * 64,
        mx=fake_mx,
        np=None,
    )
    assert gain_cached == 2.0


def test_generate_qwen3_batch_quarantines_qa_failures_and_preserves_status_on_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F09: QA-failed clips go to qa_rejected/ (never production cache), record errors, and status.json accumulates across runs."""
    audio_dir = tmp_path / "audio_cache"
    ref_wav, ref_txt = audio.resolve_reference_voice_paths()
    fake_mx = _FakeMX()
    amp_ok = 10.0 ** (-18.0 / 20.0)
    amp_quiet = 10.0 ** (-35.0 / 20.0)

    # Pre-seed valid gain calibration matching default reference voice
    audio_dir.mkdir(parents=True, exist_ok=True)
    (audio_dir / "gain_calibration.json").write_text(
        __import__("json").dumps(
            {
                "voice": audio.DEFAULT_QWEN3_VOICE_ID,
                "model": audio.DEFAULT_QWEN3_MODEL_ID,
                "tempo": audio.DEFAULT_QWEN3_TEMPO,
                "ref_audio_sha256": audio.EXPECTED_QWEN3_REF_WAV_SHA256,
                "target_mean_db": -18.0,
                "sample_count": 16,
                "gain_db": 0.0,
            }
        ),
        encoding="utf-8",
    )

    def _gen(text: str, **_kw: object) -> list[_FakeGenResult]:
        if "leise" in text:
            return [
                _FakeGenResult(
                    _make_sine_like(24000, amp_quiet), sr=24000, token_count=20
                )
            ]
        return [
            _FakeGenResult(_make_sine_like(24000, amp_ok), sr=24000, token_count=20)
        ]

    fake_model = _FakeQwenModel(_gen)
    monkeypatch.setattr(
        audio,
        "_import_qwen3_deps",
        lambda: (
            fake_mx,
            None,
            lambda _m: fake_model,
            lambda _p, sample_rate=24000: b"ref",
        ),
    )

    # Mock ffmpeg encode + decode so test is 100% offline without spawning ffmpeg
    def _fake_encode(
        pcm: bytes,
        sample_rate: int,
        out_path: Path,
        *,
        gain_db: float,
        tempo: float = audio.DEFAULT_QWEN3_TEMPO,
        kind: str | None = None,
        validate_output: bool = True,
    ) -> int:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"ID3" + b"\x00" * 1024)
        return out_path.stat().st_size

    monkeypatch.setattr(audio, "_encode_pcm_to_mp3", _fake_encode)
    monkeypatch.setattr(
        audio,
        "is_valid_cached_mp3",
        lambda p, *, kind: p.is_file() and p.stat().st_size > 0,
    )

    # Run 1: one passing clip ("das Haus.") + one failing quiet clip ("leise.")
    stats1 = audio.generate_qwen3_audio_batch(
        [("word", "das Haus."), ("word", "leise.")],
        ref_wav=ref_wav,
        ref_text_path=ref_txt,
        audio_dir=audio_dir,
    )
    good_fn = audio.audio_filename("word", "das Haus.")
    bad_fn = audio.audio_filename("word", "leise.")
    assert stats1["generated"] == 1
    assert stats1["quarantined"] == 1
    assert stats1["flagged_clips"] == 1
    assert len(stats1["errors"]) == 1
    assert (audio_dir / good_fn).is_file()
    assert not (audio_dir / bad_fn).exists(), (
        "QA-failed clip must NEVER be saved to production cache!"
    )
    assert (audio_dir / "qa_rejected" / bad_fn).is_file()

    # Run 2 (resume): add a new passing clip ("der Baum.") — status.json must preserve Run 1 history!
    stats2 = audio.generate_qwen3_audio_batch(
        [("word", "das Haus."), ("word", "der Baum.")],
        ref_wav=ref_wav,
        ref_text_path=ref_txt,
        audio_dir=audio_dir,
    )
    assert stats2["skipped"] == 1
    assert stats2["generated"] == 1
    assert stats2["errors"] == []

    status = __import__("json").loads(
        (audio_dir / "status.json").read_text(encoding="utf-8")
    )
    assert status["run_count"] == 2
    assert status["cumulative_generated"] == 2
    assert status["cumulative_quarantined"] == 1
    assert status["cumulative_flagged_clips"] == 1


def test_prune_orphan_mp3s_removes_only_unreferenced_cache_files(
    tmp_path: Path,
) -> None:
    """F12: Orphan MP3 pruning deletes stale cache files while keeping active clips and qa_rejected/."""
    keep = tmp_path / "ag5k_w_111111111111.mp3"
    orphan = tmp_path / "ag5k_w_999999999999.mp3"
    rejected = tmp_path / "qa_rejected" / "ag5k_w_deadbeef0000.mp3"
    keep.write_bytes(b"keep")
    orphan.write_bytes(b"orphan")
    rejected.parent.mkdir(parents=True, exist_ok=True)
    rejected.write_bytes(b"rej")

    dry = audio.prune_orphan_mp3s(tmp_path, {keep.name}, dry_run=True)
    assert dry == [orphan]
    assert orphan.exists()

    removed = audio.prune_orphan_mp3s(tmp_path, {keep.name}, dry_run=False)
    assert removed == [orphan]
    assert not orphan.exists()
    assert keep.exists()
    assert rejected.exists()


# ---------------------------------------------------------------------------
# Seam 6: Local MLX German ASR Verifier, Normalization, Guardrails & Routing (REQ-AUDI-02..05)
# ---------------------------------------------------------------------------


def test_asr_normalization_ss_fold_and_wer() -> None:
    """F18 guardrail: normalize_asr_text preserves ß when fold_ss=False and maps ß->ss when fold_ss=True."""
    from anki_german import asr

    assert (
        asr.normalize_asr_text("Die Straße ist groß!", fold_ss=False)
        == "die straße ist groß"
    )
    assert (
        asr.normalize_asr_text("Die Straße ist groß!", fold_ss=True)
        == "die strasse ist gross"
    )
    assert (
        asr.compute_wer("Die Straße ist groß.", "Die Strasse ist gross.", fold_ss=False)
        > 0.0
    )
    assert (
        asr.compute_wer("Die Straße ist groß.", "Die Strasse ist gross.", fold_ss=True)
        == 0.0
    )

    cat_w, ok_w = asr.classify_word_clip(
        "die Straße.", "die Straße.", "Die Strasse.", "Die Strasse."
    )
    assert cat_w == "asr_swiss_ss_artifact"
    assert ok_w is True

    cat_s, ok_s = asr.classify_sent_clip(
        "Ich weiß es nicht.", "Ich weiß es nicht.", "Ich weiss es nicht."
    )
    assert cat_s == "asr_swiss_ss_artifact"
    assert ok_s is True


@pytest.mark.parametrize(
    ("expected", "transcript"),
    [
        ("die Version.", "Diversion."),
        ("die Vision.", "Division."),
        ("die Fusion.", "Diffusion."),
        ("die Wiese.", "Devise."),
        ("die Wiese.", "Divise."),
    ],
)
def test_asr_article_noun_liaison_allowlist_guardrail(
    expected: str, transcript: str
) -> None:
    """F17 guardrail: Audited article+noun liaison allowlist passes transparently in its own bucket."""
    from anki_german import asr

    cat, ok = asr.classify_word_clip(expected, expected, transcript, transcript)
    assert cat == "article_noun_liaison_asr"
    assert ok is True


def test_asr_homophone_allowlist_strict_inclusions_and_minimal_pair_exclusions() -> (
    None
):
    """REQ-AUDI-03/05: Strict IPA homophones pass; minimal pairs and wrong noun articles MUST FAIL."""
    from anki_german import asr

    # Strict homophones pass
    for exp, hyp in (
        ("das.", "dass."),
        ("seid.", "seit."),
        ("wider.", "wieder."),
        ("leihen.", "Laien."),
        ("der Rat.", "der Rad."),
    ):
        cat, ok = asr.classify_word_clip(exp, exp, hyp, hyp)
        assert cat == "homophone_allowlisted", (exp, hyp, cat)
        assert ok is True

    # Strictly excluded minimal pairs MUST FAIL
    for exp, hyp in (
        ("in.", "ihn."),
        ("im.", "ihm."),
        ("der Start.", "der Staat."),
        ("tun.", "Ton."),
        ("der Schluss.", "der Schloss."),
        ("der Gruß.", "der Gross."),
        ("unterliegen.", "unterlegen."),
        ("beinhalten.", "Bein halten."),
        ("der Chip.", "Dead Ship."),
    ):
        cat, ok = asr.classify_word_clip(exp, exp, hyp, hyp)
        assert cat == "confirmed_both_asr_mismatch", (exp, hyp, cat)
        assert ok is False

    # Wrong noun gender article is NEVER allowlisted (REQ-AUDI-05)
    _cat_art, ok_art = asr.classify_word_clip(
        "der Haus.", "der Haus.", "das Haus.", "das Haus."
    )
    assert ok_art is False

    # #1638 elf: T1='11.' (digit match) but V3='es.' MUST FAIL!
    cat_elf, ok_elf = asr.classify_word_clip("elf.", "elf.", "11.", "es.")
    assert cat_elf == "v3_only_t1_digit_match"
    assert ok_elf is False

    # Ungrammatical definite adjectival noun input flagged BEFORE t1_only_v3_match
    cat_adj, ok_adj = asr.classify_word_clip(
        "der Deutscher.", "der Deutscher.", "Der Deutsche.", "Der Deutscher."
    )
    assert cat_adj == "ungrammatical_input_adjectival_noun"
    assert ok_adj is False


def test_asr_primary_to_second_opinion_routing_and_decode_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-AUDI-02..05: Primary turbo routes mismatches + dual-sep clips to full v3 second opinion with mocked MLX backends."""
    from anki_german import asr

    assert asr.PRIMARY_ASR_MODEL == "primeline/whisper-large-v3-turbo-german"
    assert asr.SECOND_OPINION_ASR_MODEL == "primeline/whisper-large-v3-german"
    assert asr.ASR_DECODE_KWARGS["language"] == "de"
    assert asr.ASR_DECODE_KWARGS["initial_prompt"] is None
    assert asr.ASR_DECODE_KWARGS["temperature"] == 0.0
    assert asr.ASR_DECODE_KWARGS["condition_on_previous_text"] is False

    audio_dir = tmp_path / "audio_cache"
    audio_dir.mkdir()
    jobs = [
        audio.AudioClipJob(
            kind="word",
            raw_text="das Haus.",
            tts_text="das Haus.",
            filename=audio.audio_filename("word", "das Haus."),
            canonical_key="Haus|noun|n",
            lemma="Haus",
        ),
        audio.AudioClipJob(
            kind="word",
            raw_text="die Straße.",
            tts_text="die Straße.",
            filename=audio.audio_filename("word", "die Straße."),
            canonical_key="Straße|noun|f",
            lemma="Straße",
        ),
        audio.AudioClipJob(
            kind="word",
            raw_text="der Baum.",
            tts_text="der Baum.",
            filename=audio.audio_filename("word", "der Baum."),
            canonical_key="Baum|noun|m",
            lemma="Baum",
        ),
        audio.AudioClipJob(
            kind="word",
            raw_text="umgehen.",
            tts_text="umgehen.",
            filename=audio.audio_filename("word", "umgehen.", separability="sep"),
            separability="sep",
            canonical_key="umgehen|verb|sep",
            lemma="umgehen",
        ),
        audio.AudioClipJob(
            kind="sent",
            raw_text="Ich verzichte heute auf den Nachtisch.",
            tts_text="Ich verzichte heute auf den Nachtisch.",
            filename=audio.audio_filename(
                "sent", "Ich verzichte heute auf den Nachtisch."
            ),
            canonical_key="verzichten|verb|insep",
            lemma="verzichten",
        ),
    ]
    for j in jobs:
        (audio_dir / j.filename).write_bytes(b"ID3" + j.filename.encode("utf-8"))

    # Mock acoustic check as clean so test focuses on ASR routing
    clean_ac = audio.ClipAcoustics(
        sample_rate=22050,
        duration_s=1.2,
        rms=0.1,
        rms_dbfs=-20.0,
        active_rms_dbfs=-18.0,
        peak=0.6,
        peak_dbfs=-4.4,
        speech_dur_s=0.9,
    )
    monkeypatch.setattr(audio, "compute_mp3_acoustics", lambda _p: clean_ac)

    primary_calls: list[str] = []
    secondary_calls: list[str] = []
    primary_map = {
        jobs[0].filename: "das Haus.",  # exact -> should NOT invoke second opinion
        jobs[1].filename: "die Strasse.",  # ss fold -> should NOT invoke second opinion
        jobs[2].filename: "der Raum.",  # T1 slip -> routes to V3, V3 clears!
        jobs[3].filename: "umgehen.",  # dual-sep -> ALWAYS routed to V3!
        jobs[
            4
        ].filename: "Ich verzichte heute auf den Nachttisch.",  # real defect -> both fail!
    }
    secondary_map = {
        jobs[2].filename: "der Baum.",  # clears T1 slip (`t1_only_v3_match`)
        jobs[3].filename: "umgehen.",  # confirms dual-sep
        jobs[4].filename: "Ich verzichte heute auf den Nachttisch.",  # confirms defect
    }

    def _primary(path: Path) -> str:
        primary_calls.append(path.name)
        return primary_map[path.name]

    def _secondary(path: Path) -> str:
        secondary_calls.append(path.name)
        return secondary_map[path.name]

    report = asr.verify_audio_batch(
        jobs,
        audio_dir,
        primary_transcriber=_primary,
        secondary_transcriber=_secondary,
        cache_dir=tmp_path / "asr_cache",
    )
    assert len(primary_calls) == 5
    # Only jobs[2] (T1 mismatch), jobs[3] (dual-sep), jobs[4] (sent mismatch) go to second opinion!
    assert set(secondary_calls) == {
        jobs[2].filename,
        jobs[3].filename,
        jobs[4].filename,
    }
    assert report.total_clips == 5
    assert report.passed_clips == 4
    assert report.failed_clips == 1
    assert report.passed is False
    by_fn = {r.filename: r for r in report.results}
    assert by_fn[jobs[0].filename].category == "exact_match"
    assert by_fn[jobs[1].filename].category == "asr_swiss_ss_artifact"
    assert by_fn[jobs[2].filename].category == "t1_only_v3_match"
    assert by_fn[jobs[4].filename].category == "confirmed_both_asr_mismatch"

    # Re-running with same cache_dir reuses cached JSONL transcripts (0 new ASR invocations!)
    primary_calls.clear()
    secondary_calls.clear()
    report_cached = asr.verify_audio_batch(
        jobs,
        audio_dir,
        primary_transcriber=_primary,
        secondary_transcriber=_secondary,
        cache_dir=tmp_path / "asr_cache",
    )
    assert primary_calls == []
    assert secondary_calls == []
    assert report_cached.failed_clips == 1


def test_asr_detects_whisper_hallucinations_and_non_latin_garbles() -> None:
    """REQ-AUDI-05: Detects CJK non-Latin garbles (`带`) and Whisper boilerplate hallucinations."""
    from anki_german import asr

    assert asr.detect_whisper_anomalies("带", "paar.") == ["non_latin_chars"]
    assert asr.detect_whisper_anomalies("", "paar.") == ["empty_transcript"]
    assert any(
        "hallucination" in a
        for a in asr.detect_whisper_anomalies(
            "Vielen Dank fürs Zuschauen!", "das Haus."
        )
    )
    assert asr.detect_whisper_anomalies("das Haus.", "das Haus.") == []


# ---------------------------------------------------------------------------
# Seam 7: CLI `generate-audio` (Card Source YAML + non-zero QA exit) & `verify-audio`
# ---------------------------------------------------------------------------


def _write_minimal_deck(tmp_path: Path) -> tuple[Path, Path]:
    from anki_german.store import (
        ORDER_SCHEMA_VERSION,
        Card,
        CardExample,
        DeckOrder,
        OrderEntry,
        OrderPolicy,
        OrderSignOff,
        OrderSummary,
        SchedulingOverrides,
        save_cards,
        save_order,
    )

    cards_dir = tmp_path / "deck" / "cards"
    order_path = tmp_path / "deck" / "order.yaml"
    cards = {
        "Haus|noun|n": Card(
            canonical_key="Haus|noun|n",
            lemma="Haus",
            pos="noun",
            ipa="haʊ̯s",
            morphology={"gender": "n", "article": "das"},
            definition="house",
            example=CardExample(de="Das **Haus** ist groß.", en="The house is big."),
        )
    }
    manifest = DeckOrder(
        schema_version=ORDER_SCHEMA_VERSION,
        policy=OrderPolicy(),
        summary=OrderSummary(
            total_count=1, core_count=1, pulled_forward_count=0, added_root_count=0
        ),
        sign_off=OrderSignOff(),
        scheduling_overrides=SchedulingOverrides(),
        order=[OrderEntry(key="Haus|noun|n", origin="core", freq_rank=1)],
    )
    save_cards(cards, cards_dir)
    save_order(manifest, order_path)
    return cards_dir, order_path


def test_cli_generate_audio_reads_card_source_yaml_and_exits_nonzero_on_qa_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-SRC-09 & F09: generate-audio reads deck/cards/*.yaml and exits non-zero when QA fails."""
    from click.testing import CliRunner

    from anki_german import cli

    cards_dir, order_path = _write_minimal_deck(tmp_path)
    audio_dir = tmp_path / "audio_out"
    ref_wav, ref_txt = audio.resolve_reference_voice_paths()

    captured: dict[str, object] = {}

    def _fake_batch(clips: object, **kwargs: object) -> dict[str, object]:
        captured["clips"] = list(clips)  # type: ignore[arg-type]
        captured["kwargs"] = kwargs
        return {
            "total_unique": 2,
            "generated": 1,
            "skipped": 0,
            "retried_clips": 1,
            "flagged_clips": 1,
            "quarantined": 1,
            "pruned_orphans": 0,
            "total_bytes": 2048,
            "gain_db": 1.2,
            "errors": ["ag5k_w_bad.mp3: QA failed [quarantined]"],
        }

    monkeypatch.setattr(cli, "generate_qwen3_audio_batch", _fake_batch)

    runner = CliRunner()
    res = runner.invoke(
        cli.main,
        [
            "generate-audio",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--audio-dir",
            str(audio_dir),
            "--ref-audio",
            str(ref_wav),
            "--ref-text",
            str(ref_txt),
            "--prune-orphans",
        ],
    )
    assert res.exit_code == 1
    assert "flagged=1" in res.output or "quarantined=1" in res.output
    clips_arg = captured["clips"]
    assert isinstance(clips_arg, list) and len(clips_arg) == 2
    assert clips_arg[0].tts_text == "das Haus."
    assert clips_arg[1].tts_text == "Das Haus ist groß."
    assert captured["kwargs"]["prune_orphans"] is True  # type: ignore[index]


def test_cli_verify_audio_passes_and_fails_with_json_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-AUDI-02..05: `anki-german verify-audio` runs local ASR verifier and exits 0/1 accordingly."""
    from click.testing import CliRunner

    from anki_german import asr, cli

    cards_dir, order_path = _write_minimal_deck(tmp_path)
    audio_dir = tmp_path / "audio_out"
    audio_dir.mkdir()
    ref_wav, ref_txt = audio.resolve_reference_voice_paths()
    json_out = tmp_path / "report.json"

    pass_report = asr.AudioVerificationReport(
        total_clips=2,
        passed_clips=2,
        failed_clips=0,
        second_opinion_count=0,
        category_counts={"exact_match": 2},
    )
    monkeypatch.setattr(cli, "verify_audio_batch", lambda *a, **kw: pass_report)

    runner = CliRunner()
    ok_res = runner.invoke(
        cli.main,
        [
            "verify-audio",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--audio-dir",
            str(audio_dir),
            "--ref-audio",
            str(ref_wav),
            "--ref-text",
            str(ref_txt),
            "--json-out",
            str(json_out),
        ],
    )
    assert ok_res.exit_code == 0, ok_res.output
    assert json_out.is_file()
    assert (
        __import__("json").loads(json_out.read_text(encoding="utf-8"))["passed"] is True
    )

    fail_report = asr.AudioVerificationReport(
        total_clips=2,
        passed_clips=1,
        failed_clips=1,
        second_opinion_count=1,
        category_counts={"exact_match": 1, "confirmed_both_asr_mismatch": 1},
        results=[
            asr.ClipVerificationResult(
                filename="ag5k_w_bad.mp3",
                kind="word",
                canonical_key="Haus|noun|n",
                raw_text="das Haus.",
                tts_text="das Haus.",
                category="confirmed_both_asr_mismatch",
                passed=False,
                primary_transcript="der Maus.",
                secondary_transcript="der Maus.",
            )
        ],
    )
    monkeypatch.setattr(cli, "verify_audio_batch", lambda *a, **kw: fail_report)
    fail_res = runner.invoke(
        cli.main,
        [
            "verify-audio",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--audio-dir",
            str(audio_dir),
            "--ref-audio",
            str(ref_wav),
            "--ref-text",
            str(ref_txt),
        ],
    )
    assert fail_res.exit_code == 1
    assert "confirmed_both_asr_mismatch" in fail_res.output


def test_encode_pcm_to_mp3_invokes_ffmpeg_with_level_false_and_enforces_acoustic_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F10 & F11: _encode_pcm_to_mp3 passes alimiter=limit=0.95:level=false and rejects failed acoustics."""
    seen_cmds: list[list[str]] = []

    def _fake_run(cmd: list[str], **_kw: object) -> object:
        seen_cmds.append(cmd)
        out_file = Path(cmd[-1])
        out_file.write_bytes(b"ID3" + b"\x00" * 1024)

        class _Res:
            returncode = 0
            stderr = b""

        return _Res()

    monkeypatch.setattr(audio.subprocess, "run", _fake_run)
    clean_ac = audio.ClipAcoustics(
        sample_rate=22050,
        duration_s=1.0,
        rms=0.1,
        rms_dbfs=-20.0,
        active_rms_dbfs=-18.0,
        peak=0.7,
        peak_dbfs=-3.1,
        speech_dur_s=0.8,
    )
    monkeypatch.setattr(audio, "compute_mp3_acoustics", lambda _p: clean_ac)

    out_path = tmp_path / "ag5k_w_test.mp3"
    pcm = audio._float32_to_pcm16(_make_sine_like(2400, 0.2))
    sz = audio._encode_pcm_to_mp3(
        pcm, 24000, out_path, gain_db=1.4, tempo=0.80, kind="word"
    )
    assert sz > 500
    assert out_path.is_file()
    af_idx = seen_cmds[0].index("-af") + 1
    assert "alimiter=limit=0.95:level=false" in seen_cmds[0][af_idx]

    # Clipped output must be rejected and NOT promoted to out_path
    clipped_ac = audio.ClipAcoustics(
        sample_rate=22050,
        duration_s=1.0,
        rms=0.2,
        rms_dbfs=-14.0,
        active_rms_dbfs=-14.0,
        peak=1.0,
        peak_dbfs=0.0,
        clipped_99=5,
        clipped_999=3,
        speech_dur_s=0.8,
    )
    monkeypatch.setattr(audio, "compute_mp3_acoustics", lambda _p: clipped_ac)
    bad_out = tmp_path / "ag5k_w_clipped.mp3"
    with pytest.raises(RuntimeError, match="peak_clipped"):
        audio._encode_pcm_to_mp3(
            pcm, 24000, bad_out, gain_db=1.4, tempo=0.80, kind="word"
        )
    assert not bad_out.exists()


def test_asr_sentence_and_word_classification_buckets_and_missing_acoustics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Covers spacing, phrase fusion, digit/ordinal, regional homophones, 1.25x clearance, control chars, missing & acoustic failures."""
    from anki_german import asr

    # Control char corruption (#0715 bisschen)
    assert asr.classify_sent_clip(
        "Ich bin ein bisschen m\x7fde.",
        "Ich bin ein bisschen mde.",
        "Ich bin ein bisschen Emder.",
    ) == (
        "control_char_corruption",
        False,
    )
    # Duden spacing variant & sodass <-> so das
    assert asr.classify_word_clip("zurzeit.", "zurzeit.", "zur Zeit.") == (
        "orthographic_spacing_variant",
        True,
    )
    assert asr.classify_sent_clip(
        "Es regnet, sodass wir bleiben.",
        "Es regnet, sodass wir bleiben.",
        "Es regnet, so das wir bleiben.",
    ) == (
        "orthographic_spacing_variant",
        True,
    )
    # Phrase fusion variant
    assert asr.classify_sent_clip(
        "Ich mache jeden Morgen Sport.",
        "Ich mache jeden Morgen Sport.",
        "Ich mache jeden Morgensport.",
    ) == (
        "asr_phrase_fusion_variant",
        True,
    )
    # Digit / ordinal variants
    assert asr.classify_word_clip("vier.", "vier.", "4.", "vier.") == (
        "digit_ordinal_variant",
        True,
    )
    assert asr.classify_word_clip("fünfte.", "fünfte.", "Fünfter.", "5.") == (
        "t1_only_v3_match",
        True,
    )
    assert asr.classify_sent_clip(
        "Ich habe tausend Euro.", "Ich habe tausend Euro.", "Ich habe 1000 Euro."
    ) == (
        "digit_ordinal_variant",
        True,
    )
    # Regional near-homophones
    assert asr.classify_word_clip(
        "die Gewähr.", "die Gewähr.", "die Gewehr.", "die Gewehr."
    ) == (
        "regional_or_near_homophone_asr",
        True,
    )
    assert asr.classify_sent_clip(
        "Ich bin an Bord.", "Ich bin an Bord.", "Ich bin an Board."
    ) == (
        "regional_or_near_homophone_asr",
        True,
    )
    # Sentence strict homophone
    assert asr.classify_sent_clip(
        "Der Klub ist offen.", "Der Klub ist offen.", "Der Club ist offen."
    ) == (
        "homophone_or_doublet_variant",
        True,
    )
    # 1.25x speed-restored clearance
    assert asr.classify_word_clip(
        "wider.", "wider.", "wie da.", "wie da.", "wieder."
    ) == (
        "slow_080x_cleared_at_125x",
        True,
    )
    assert asr.classify_sent_clip(
        "Er liest sorgfältig.",
        "Er liest sorgfältig.",
        "Er liest sorgfalt.",
        "Er liest sorgfalt.",
        "Er liest sorgfältig.",
    ) == (
        "slow_080x_cleared_at_125x",
        True,
    )

    # Missing file + acoustic failure + whisper anomaly in verify_audio_batch
    audio_dir = tmp_path / "aud"
    audio_dir.mkdir()
    j_missing = audio.AudioClipJob(
        "word",
        "fehlt.",
        "fehlt.",
        "ag5k_w_missing.mp3",
        canonical_key="fehlt|verb|insep",
    )
    j_quiet = audio.AudioClipJob(
        "word", "sexy.", "sexy.", "ag5k_w_quiet.mp3", canonical_key="sexy|adj|"
    )
    j_garble = audio.AudioClipJob(
        "word", "paar.", "paar.", "ag5k_w_garble.mp3", canonical_key="paar|det|"
    )
    (audio_dir / j_quiet.filename).write_bytes(b"quiet")
    (audio_dir / j_garble.filename).write_bytes(b"garble")

    quiet_ac = audio.ClipAcoustics(
        22050, 1.0, 0.02, -33.6, -31.5, 0.16, -15.7, speech_dur_s=0.6
    )
    ok_ac = audio.ClipAcoustics(
        22050, 1.0, 0.1, -20.0, -18.0, 0.5, -6.0, speech_dur_s=0.6
    )
    monkeypatch.setattr(
        audio,
        "compute_mp3_acoustics",
        lambda p: quiet_ac if p.name == j_quiet.filename else ok_ac,
    )

    rep = asr.verify_audio_batch(
        [j_missing, j_quiet, j_garble],
        audio_dir,
        primary_transcriber=lambda p: "sexy." if p.name == j_quiet.filename else "带",
        secondary_transcriber=lambda p: (
            "sexy." if p.name == j_quiet.filename else "pa."
        ),
    )
    assert rep.passed is False
    assert rep.missing_files == [j_missing.filename]
    assert len(rep.acoustic_failures) == 1
    by_fn = {r.filename: r for r in rep.results}
    assert by_fn[j_quiet.filename].category == "acoustic_fail"
    assert by_fn[j_garble.filename].anomalies == ("non_latin_chars",)
    assert rep.to_dict()["failed_clips"] == 3


def test_verify_dual_separability_filenames_detects_collision() -> None:
    """F03: verify_dual_separability_filenames flags any colliding sep/insep word MP3."""
    j1 = audio.AudioClipJob(
        "word",
        "umgehen.",
        "umgehen.",
        "ag5k_w_same.mp3",
        separability="sep",
        canonical_key="umgehen|verb|sep",
        lemma="umgehen",
    )
    j2 = audio.AudioClipJob(
        "word",
        "umgehen.",
        "umgehen.",
        "ag5k_w_same.mp3",
        separability="insep",
        canonical_key="umgehen|verb|insep",
        lemma="umgehen",
    )
    errs = audio.verify_dual_separability_filenames([j1, j2])
    assert len(errs) == 1
    assert "umgehen" in errs[0]


def test_encode_pcm_to_mp3_peak_backoff_recovers_intersample_overshoot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Lossy MP3 overshoot >= 0.99 after alimiter retries once at gain_db - 2.0 and succeeds."""
    seen_afs: list[str] = []

    def _fake_run(cmd: list[str], **_kw: object) -> object:
        seen_afs.append(cmd[cmd.index("-af") + 1])
        Path(cmd[-1]).write_bytes(b"ID3" + b"\x00" * 1024)

        class _Res:
            returncode = 0
            stderr = b""

        return _Res()

    monkeypatch.setattr(audio.subprocess, "run", _fake_run)
    clipped_ac = audio.ClipAcoustics(
        22050, 1.0, 0.2, -14.0, -14.0, 1.0, 0.0, clipped_99=2, speech_dur_s=0.8
    )
    clean_ac = audio.ClipAcoustics(
        22050, 1.0, 0.16, -15.9, -15.8, 0.85, -1.4, clipped_99=0, speech_dur_s=0.8
    )
    calls = {"n": 0}

    def _fake_ac(_p: Path) -> audio.ClipAcoustics:
        calls["n"] += 1
        return clipped_ac if calls["n"] == 1 else clean_ac

    monkeypatch.setattr(audio, "compute_mp3_acoustics", _fake_ac)

    out_path = tmp_path / "ag5k_s_overshoot.mp3"
    pcm = audio._float32_to_pcm16(_make_sine_like(2400, 0.2))
    sz = audio._encode_pcm_to_mp3(
        pcm, 24000, out_path, gain_db=1.9, tempo=0.80, kind="sent"
    )
    assert sz > 500
    assert out_path.is_file()
    assert len(seen_afs) == 2
    assert "volume=+1.9dB" in seen_afs[0]
    assert "volume=-0.1dB" in seen_afs[1]


def test_asr_duden_homophone_and_spacing_additions() -> None:
    """Duden spelling/spacing doublets and exact Bundesdeutsch IPA homophones pass ASR."""
    from anki_german import asr

    assert asr.classify_word_clip(
        "die Geografie.", "die Geografie.", "Die Geographie", "Die Geographie"
    ) == (
        "homophone_allowlisted",
        True,
    )
    assert asr.classify_sent_clip(
        "In der Schule lernen wir viel über die Geografie von Europa.",
        "In der Schule lernen wir viel über die Geografie von Europa.",
        "In der Schule lernen wir viel über die Geographie von Europa.",
        "In der Schule lernen wir viel über die Geographie von Europa.",
    ) == ("homophone_or_doublet_variant", True)
    assert asr.classify_word_clip("high.", "high.", "Hi.", "hai") == (
        "homophone_allowlisted",
        True,
    )
    assert asr.classify_word_clip("ah.", "ah.", "a.", "a.") == (
        "homophone_allowlisted",
        True,
    )
    assert asr.classify_word_clip(
        "die Euro-Gruppe.", "die Euro-Gruppe.", "Die Eurogruppe", "Die Eurogruppe."
    ) == (
        "orthographic_spacing_variant",
        True,
    )
    assert asr.classify_word_clip("zusagen.", "zusagen.", "zu sagen.", "zu sagen.") == (
        "orthographic_spacing_variant",
        True,
    )
    assert asr.classify_word_clip(
        "fertigstellen.", "fertigstellen.", "Fertig stellen.", "fertig stellen."
    ) == ("orthographic_spacing_variant", True)
    assert asr.classify_sent_clip(
        "Die beiden Freunde sind leider auseinander gegangen.",
        "Die beiden Freunde sind leider auseinander gegangen.",
        "Die beiden Freunde sind leider auseinandergegangen.",
        "Die beiden Freunde sind leider auseinandergegangen.",
    ) == ("orthographic_spacing_variant", True)
    assert asr.classify_sent_clip(
        "Hast du irgend eine Idee, wie wir das lösen können?",
        "Hast du irgend eine Idee, wie wir das lösen können?",
        "Hast du irgendeine Idee, wie wir das lösen können?",
        "Hast du irgendeine Idee, wie wir das lösen können?",
    ) == ("orthographic_spacing_variant", True)
    assert asr.classify_sent_clip(
        "Wir sind nur sehr entfernt mit einander verwandt.",
        "Wir sind nur sehr entfernt mit einander verwandt.",
        "Wir sind nur sehr entfernt miteinander verwandt.",
        "Wir sind nur sehr entfernt miteinander verwandt.",
    ) == ("orthographic_spacing_variant", True)
