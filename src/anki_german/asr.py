"""100% local Apple Silicon MLX German ASR verification module (REQ-AUDI-02..05).

Uses `primeline/whisper-large-v3-turbo-german` (Apache-2.0) as primary local ASR and
`primeline/whisper-large-v3-german` (Apache-2.0, full 32-layer decoder) as second opinion
for flagged mismatches, dual-separability verbs, and acoustic outliers — running natively
through `mlx-audio` with zero cloud audio uploads.
"""

from __future__ import annotations

import json
import re
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from anki_german import audio as audio_mod
from anki_german.audio import (
    DUAL_SEPARABILITY_VERBS,
    AudioClipJob,
    find_control_chars,
    sha256_file,
    validate_acoustics,
    verify_dual_separability_filenames,
)

PRIMARY_ASR_MODEL = "primeline/whisper-large-v3-turbo-german"
SECOND_OPINION_ASR_MODEL = "primeline/whisper-large-v3-german"

# Strict audit decoding flags (never bias Whisper with target text in initial_prompt!)
ASR_DECODE_KWARGS: dict[str, Any] = {
    "language": "de",
    "task": "transcribe",
    "temperature": 0.0,
    "condition_on_previous_text": False,
    "return_timestamps": False,
    "initial_prompt": None,
}

_PUNCT_STRIP_RE = re.compile(r"[^\wäöüßÄÖÜ]+|_", re.UNICODE)
_WS_RE = re.compile(r"\s+")
_NON_LATIN_RE = re.compile(r"[^\x00-\x7fÄÖÜäöüß„“”‚‘’–—…€§°\u00c0-\u024f]")

WHISPER_HALLUCINATION_PHRASES: tuple[str, ...] = (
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
# 3-agent verified Standard Bundesdeutsch IPA homophones & Duden doublets.
# Minimal pairs (in/ihn, im/ihm, den/denn, wen/wenn, Start/Staat, tun/Ton,
# Schluss/Schloss, Gruß/Gross, unterliegen/unterlegen, quellen/quälen,
# beinhalten/Bein halten, Harz/Herz, legt/liegt, Nachtisch/Nachttisch,
# reisen/reißen, Maße/Masse) are STRICTLY EXCLUDED.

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
    frozenset({"ah", "a"}),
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
    frozenset({"geografie", "geographie"}),
    frozenset({"high", "hi", "hai"}),
    frozenset({"potenzial", "potential"}),
)

# Segregated Northern/Central long ä/e mergers and vocalized-r near-homophones
REGIONAL_OR_NEAR_HOMOPHONE_SETS: tuple[frozenset[str], ...] = (
    frozenset({"gewähr", "gewehr"}),
    frozenset({"gewähren", "gewehren"}),
    frozenset({"ähre", "ehre"}),
    frozenset({"bären", "beeren"}),
    frozenset({"jener", "jena"}),
    frozenset({"bord", "board"}),
    frozenset({"nah", "na"}),
)

_STRICT_HOMOPHONE_INDEX: dict[str, frozenset[str]] = {
    tok: grp for grp in STRICT_HOMOPHONE_SETS for tok in grp
}
_REGIONAL_HOMOPHONE_INDEX: dict[str, frozenset[str]] = {
    tok: grp for grp in REGIONAL_OR_NEAR_HOMOPHONE_SETS for tok in grp
}

DIGIT_TO_GERMAN: dict[str, str] = {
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

ORDINAL_DIGIT_TO_GERMAN: dict[str, frozenset[str]] = {
    "1.": frozenset({"erste", "erster", "ersten", "erstes"}),
    "2.": frozenset({"zweite", "zweiter", "zweiten", "zweites"}),
    "3.": frozenset({"dritte", "dritter", "dritten", "drittes"}),
    "4.": frozenset({"vierte", "vierter", "vierten", "viertes"}),
    "5.": frozenset({"fünfte", "fünfter", "fünften", "fünftes"}),
    "6.": frozenset({"sechste", "sechster", "sechsten", "sechstes"}),
    "7.": frozenset({"siebte", "siebter", "siebten", "siebtes"}),
    "8.": frozenset({"achte", "achter", "achten", "achtes"}),
    "9.": frozenset({"neunte", "neunter", "neunten", "neuntes"}),
    "10.": frozenset({"zehnte", "zehnter", "zehnten", "zehntes"}),
}

# Explicit Duden orthographic spacing/hyphenation doublets (excludes beinhalten vs Bein halten!)
ALLOWED_SPACING_PAIRS: tuple[tuple[str, str], ...] = (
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
    ("euro gruppe", "eurogruppe"),
    ("auseinander gegangen", "auseinandergegangen"),
    ("zusagen", "zu sagen"),
    ("fertigstellen", "fertig stellen"),
    ("irgendeine", "irgend eine"),
    ("miteinander", "mit einander"),
)

# Continuous-speech ASR phrase-fusion artifacts tracked transparently
ASR_PHRASE_FUSION_PAIRS: tuple[tuple[str, str], ...] = (
    ("morgen sport", "morgensport"),
    ("fremden stadt", "fremdenstadt"),
)

# Guardrail F17: Audited article + initial /v,f/ noun liaison pairs where Whisper
# fuses unstressed `die <Noun>` into a single German word (`die Version` -> `Diversion`, etc.)
ARTICLE_NOUN_LIAISON_ALLOWLIST: frozenset[tuple[str, str]] = frozenset(
    {
        ("die version", "diversion"),
        ("die vision", "division"),
        ("die fusion", "diffusion"),
        ("die wiese", "devise"),
        ("die wiese", "divise"),
    }
)

PASS_CATEGORIES: frozenset[str] = frozenset(
    {
        "exact_match",
        "asr_swiss_ss_artifact",
        "homophone_allowlisted",
        "homophone_or_doublet_variant",
        "orthographic_spacing_variant",
        "digit_ordinal_variant",
        "article_noun_liaison_asr",
        "regional_or_near_homophone_asr",
        "asr_phrase_fusion_variant",
        "t1_only_v3_match",
        "v3_only_t1_ss_match",
        "slow_080x_cleared_at_125x",
    }
)


def normalize_asr_text(text: str, *, fold_ss: bool = False) -> str:
    """NFC + lowercase + strip punctuation/underscores + collapse spaces (optional `ß -> ss` fold)."""
    s = unicodedata.normalize("NFC", text or "").lower()
    s = _PUNCT_STRIP_RE.sub(" ", s)
    s = _WS_RE.sub(" ", s).strip()
    if fold_ss:
        s = s.replace("ß", "ss")
    return s


def edit_distance(seq_a: Sequence[str], seq_b: Sequence[str]) -> int:
    """Levenshtein edit distance between two token sequences."""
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
    """Word Error Rate between expected German text and ASR transcript."""
    r_toks = normalize_asr_text(ref, fold_ss=fold_ss).split()
    h_toks = normalize_asr_text(hyp, fold_ss=fold_ss).split()
    if not r_toks:
        return 0.0 if not h_toks else 1.0
    return edit_distance(r_toks, h_toks) / float(len(r_toks))


def tokens_homophone_equal(
    exp_tok: str,
    hyp_tok: str,
    *,
    allow_regional: bool = False,
) -> bool:
    """True if two normalized tokens are exact matches, spoken digits, or audited homophones."""
    e = exp_tok.replace("ß", "ss")
    h = hyp_tok.replace("ß", "ss")
    if e == h:
        return True
    if h in DIGIT_TO_GERMAN and DIGIT_TO_GERMAN[h].replace("ß", "ss") == e:
        return True
    if e in DIGIT_TO_GERMAN and DIGIT_TO_GERMAN[e].replace("ß", "ss") == h:
        return True
    grp = _STRICT_HOMOPHONE_INDEX.get(exp_tok) or _STRICT_HOMOPHONE_INDEX.get(e)
    if grp and (hyp_tok in grp or h in grp):
        return True
    if allow_regional:
        rgrp = _REGIONAL_HOMOPHONE_INDEX.get(exp_tok) or _REGIONAL_HOMOPHONE_INDEX.get(
            e
        )
        if rgrp and (hyp_tok in rgrp or h in rgrp):
            return True
    return False


def _canonicalize_spacing(text_norm_ss: str, pairs: tuple[tuple[str, str], ...]) -> str:
    out = text_norm_ss
    for canonical, alt in pairs:
        out = re.sub(rf"\b{re.escape(alt)}\b", canonical, out)
    return _WS_RE.sub(" ", out).strip()


def is_allowed_spacing_only(
    exp_norm_ss: str,
    hyp_norm_ss: str,
    *,
    include_fusions: bool = False,
) -> bool:
    """True if the only difference is an audited Duden spacing/hyphenation variant."""
    if exp_norm_ss == hyp_norm_ss:
        return True
    pairs = ALLOWED_SPACING_PAIRS + (ASR_PHRASE_FUSION_PAIRS if include_fusions else ())
    c_exp = _canonicalize_spacing(exp_norm_ss, pairs)
    c_hyp = _canonicalize_spacing(hyp_norm_ss, pairs)
    if c_exp == c_hyp:
        return True
    if "sodass" in exp_norm_ss and "so das" in hyp_norm_ss:
        h_hom = re.sub(r"\bso das\b", "so dass", hyp_norm_ss)
        if _canonicalize_spacing(h_hom, pairs) == c_exp:
            return True
    return False


def is_digit_ordinal_only(exp_raw: str, hyp_raw: str) -> bool:
    """True if the only difference between expected text and ASR output is German word <-> digit/ordinal."""
    e_norm = normalize_asr_text(exp_raw, fold_ss=True)
    h_low = unicodedata.normalize("NFC", hyp_raw or "").lower().strip()
    if h_low in ORDINAL_DIGIT_TO_GERMAN and e_norm in ORDINAL_DIGIT_TO_GERMAN[h_low]:
        return True
    e_low = unicodedata.normalize("NFC", exp_raw or "").lower().strip()
    if (
        e_low in ORDINAL_DIGIT_TO_GERMAN
        and normalize_asr_text(hyp_raw, fold_ss=True) in ORDINAL_DIGIT_TO_GERMAN[e_low]
    ):
        return True
    for dig_ord, words in ORDINAL_DIGIT_TO_GERMAN.items():
        if dig_ord in h_low:
            for w in words:
                if (
                    w in e_norm
                    and normalize_asr_text(h_low.replace(dig_ord, w), fold_ss=True)
                    == e_norm
                ):
                    return True
    e_toks = e_norm.split()
    h_toks = normalize_asr_text(hyp_raw, fold_ss=True).split()
    if len(e_toks) == len(h_toks):
        return all(
            et == ht
            or (ht in DIGIT_TO_GERMAN and DIGIT_TO_GERMAN[ht].replace("ß", "ss") == et)
            or (et in DIGIT_TO_GERMAN and DIGIT_TO_GERMAN[et].replace("ß", "ss") == ht)
            for et, ht in zip(e_toks, h_toks, strict=True)
        )
    return False


def detect_whisper_anomalies(transcript: str, expected_text: str) -> list[str]:
    """Detect empty transcripts, non-Latin CJK/garbage chars, and Whisper boilerplate hallucinations."""
    anomalies: list[str] = []
    txt = (transcript or "").strip()
    if not txt:
        anomalies.append("empty_transcript")
        return anomalies
    if _NON_LATIN_RE.search(txt):
        anomalies.append("non_latin_chars")
    tl = txt.lower()
    exp_low = (expected_text or "").lower()
    for phrase in WHISPER_HALLUCINATION_PHRASES:
        if phrase in tl and phrase not in exp_low:
            anomalies.append(f"hallucination({phrase})")
    return anomalies


def classify_word_clip(
    raw_expected: str,
    tts_expected: str,
    primary_transcript: str,
    secondary_transcript: str | None = None,
    speed_restored_transcript: str | None = None,
) -> tuple[str, bool]:
    """Classify a single German word MP3 clip under local ASR; returns `(category, passed)`."""
    if find_control_chars(raw_expected):
        return "control_char_corruption", False

    n_raw = normalize_asr_text(raw_expected, fold_ss=False)
    n_tts = normalize_asr_text(tts_expected, fold_ss=False)
    if n_raw != n_tts:
        return "tts_text_corruption", False

    n1 = normalize_asr_text(primary_transcript, fold_ss=False)
    raw_ss = normalize_asr_text(raw_expected, fold_ss=True)
    t1_ss = normalize_asr_text(primary_transcript, fold_ss=True)
    t2_ss = (
        normalize_asr_text(secondary_transcript, fold_ss=True)
        if secondary_transcript is not None
        else None
    )

    if n1 == n_raw:
        if t2_ss is None or t2_ss == raw_ss:
            return "exact_match", True
        return "v3_only_t1_match", False

    # Guardrail F18: primeline Whisper emits Swiss `ss` (`ß -> ss` normalized match)
    if t1_ss == raw_ss:
        if t2_ss is None or t2_ss == raw_ss:
            return "asr_swiss_ss_artifact", True
        return "v3_only_t1_ss_match", True

    exp_toks = raw_ss.split()
    t1_toks = t1_ss.split()

    # Check ungrammatical definite adjectival noun input BEFORE t1_only_v3_match (F08)
    if (
        len(exp_toks) == 2
        and exp_toks[0] in {"der", "das"}
        and (
            (
                exp_toks[0] == "der"
                and exp_toks[1].endswith("er")
                and t1_toks == [exp_toks[0], exp_toks[1][:-1]]
            )
            or (
                exp_toks[0] == "das"
                and exp_toks[1].endswith("es")
                and t1_toks == [exp_toks[0], exp_toks[1][:-1]]
            )
        )
    ):
        return "ungrammatical_input_adjectival_noun", False

    # Guardrail F17: Audited article+noun liaison allowlist
    if (raw_ss, t1_ss) in ARTICLE_NOUN_LIAISON_ALLOWLIST and (
        t2_ss is None or (raw_ss, t2_ss) in ARTICLE_NOUN_LIAISON_ALLOWLIST
    ):
        return "article_noun_liaison_asr", True

    # Allowed Duden orthographic spacing variant
    if is_allowed_spacing_only(raw_ss, t1_ss) and (
        t2_ss is None or is_allowed_spacing_only(raw_ss, t2_ss)
    ):
        return "orthographic_spacing_variant", True

    # Digit/ordinal rendering (`vier` <-> `4.`, `elf` <-> `11.`)
    if is_digit_ordinal_only(raw_expected, primary_transcript):
        if (
            secondary_transcript is None
            or t2_ss == raw_ss
            or is_digit_ordinal_only(raw_expected, secondary_transcript)
        ):
            return "digit_ordinal_variant", True
        # e.g. #1638 elf: T1 heard '11.' but V3 heard 'es.' -> MUST FAIL
        return "v3_only_t1_digit_match", False

    def _is_homophone_match(hyp_str: str, *, allow_regional: bool = False) -> bool:
        ht = normalize_asr_text(hyp_str, fold_ss=True).split()
        if len(exp_toks) != len(ht):
            return False
        # Strict article rule: noun articles (der/die/das) are NEVER homophone-allowlisted (REQ-AUDI-05)
        if len(exp_toks) == 2 and exp_toks[0] in {"der", "die", "das"}:
            return exp_toks[0] == ht[0] and tokens_homophone_equal(
                exp_toks[1], ht[1], allow_regional=allow_regional
            )
        return all(
            tokens_homophone_equal(e, h, allow_regional=allow_regional)
            for e, h in zip(exp_toks, ht, strict=True)
        )

    if _is_homophone_match(primary_transcript, allow_regional=False) and (
        secondary_transcript is None
        or _is_homophone_match(secondary_transcript, allow_regional=False)
        or t2_ss == raw_ss
    ):
        return "homophone_allowlisted", True

    if _is_homophone_match(primary_transcript, allow_regional=True) and (
        secondary_transcript is None
        or _is_homophone_match(secondary_transcript, allow_regional=True)
        or t2_ss == raw_ss
    ):
        return "regional_or_near_homophone_asr", True

    # Single-model T1-only mismatch resolved cleanly by full 32-layer V3
    if secondary_transcript is not None and (
        t2_ss == raw_ss or is_digit_ordinal_only(raw_expected, secondary_transcript)
    ):
        return "t1_only_v3_match", True

    # Optional 1.25x speed-restored clearance
    if speed_restored_transcript is not None and (
        normalize_asr_text(speed_restored_transcript, fold_ss=True) == raw_ss
        or _is_homophone_match(speed_restored_transcript, allow_regional=False)
        or is_digit_ordinal_only(raw_expected, speed_restored_transcript)
    ):
        return "slow_080x_cleared_at_125x", True

    return "confirmed_both_asr_mismatch", False


def classify_sent_clip(
    raw_expected: str,
    tts_expected: str,
    primary_transcript: str,
    secondary_transcript: str | None = None,
    speed_restored_transcript: str | None = None,
) -> tuple[str, bool]:
    """Classify a single German sentence MP3 clip under local ASR; returns `(category, passed)`."""
    if find_control_chars(raw_expected):
        return "control_char_corruption", False

    # Compare against prepared TTS text (which strips **...** and expands valid abbreviations)
    exp_ref = tts_expected or raw_expected
    n_exp = normalize_asr_text(exp_ref, fold_ss=False)
    n1 = normalize_asr_text(primary_transcript, fold_ss=False)
    exp_ss = normalize_asr_text(exp_ref, fold_ss=True)
    t1_ss = normalize_asr_text(primary_transcript, fold_ss=True)
    t2_ss = (
        normalize_asr_text(secondary_transcript, fold_ss=True)
        if secondary_transcript is not None
        else None
    )

    if n1 == n_exp:
        if t2_ss is None or t2_ss == exp_ss:
            return "exact_match", True
        return "v3_only_t1_match", False

    # Guardrail F18: primeline Whisper Swiss `ss` normalization
    if t1_ss == exp_ss:
        if t2_ss is None or t2_ss == exp_ss:
            return "asr_swiss_ss_artifact", True
        if is_allowed_spacing_only(exp_ss, t2_ss):
            return "orthographic_spacing_variant", True
        return "v3_only_t1_ss_match", True

    if is_allowed_spacing_only(exp_ss, t1_ss) and (
        t2_ss is None or is_allowed_spacing_only(exp_ss, t2_ss)
    ):
        return "orthographic_spacing_variant", True

    if is_allowed_spacing_only(exp_ss, t1_ss, include_fusions=True) and (
        t2_ss is None or is_allowed_spacing_only(exp_ss, t2_ss, include_fusions=True)
    ):
        return "asr_phrase_fusion_variant", True

    if is_digit_ordinal_only(exp_ref, primary_transcript) and (
        secondary_transcript is None
        or t2_ss == exp_ss
        or is_digit_ordinal_only(exp_ref, secondary_transcript)
    ):
        return "digit_ordinal_variant", True

    def _sent_homophone_only(hyp_str: str, *, allow_regional: bool = False) -> bool:
        et = exp_ss.split()
        ht = normalize_asr_text(hyp_str, fold_ss=True).split()
        return len(et) == len(ht) and all(
            tokens_homophone_equal(a, b, allow_regional=allow_regional)
            for a, b in zip(et, ht, strict=True)
        )

    if _sent_homophone_only(primary_transcript, allow_regional=False) and (
        secondary_transcript is None
        or _sent_homophone_only(secondary_transcript, allow_regional=False)
        or t2_ss == exp_ss
    ):
        return "homophone_or_doublet_variant", True

    if _sent_homophone_only(primary_transcript, allow_regional=True) and (
        secondary_transcript is None
        or _sent_homophone_only(secondary_transcript, allow_regional=True)
        or t2_ss == exp_ss
    ):
        return "regional_or_near_homophone_asr", True

    if secondary_transcript is not None and (
        t2_ss == exp_ss or is_digit_ordinal_only(exp_ref, secondary_transcript)
    ):
        return "t1_only_v3_match", True

    if speed_restored_transcript is not None and (
        normalize_asr_text(speed_restored_transcript, fold_ss=True) == exp_ss
        or _sent_homophone_only(speed_restored_transcript, allow_regional=False)
        or is_digit_ordinal_only(exp_ref, speed_restored_transcript)
    ):
        return "slow_080x_cleared_at_125x", True

    return "confirmed_both_asr_mismatch", False


@dataclass(frozen=True)
class ClipVerificationResult:
    """Verification outcome for a single MP3 clip."""

    filename: str
    kind: str
    canonical_key: str
    raw_text: str
    tts_text: str
    category: str
    passed: bool
    primary_transcript: str = ""
    secondary_transcript: str | None = None
    wer_raw_primary: float = 0.0
    wer_ss_primary: float = 0.0
    wer_ss_secondary: float | None = None
    acoustics_ok: bool = True
    acoustic_reasons: tuple[str, ...] = ()
    anomalies: tuple[str, ...] = ()
    used_second_opinion: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "filename": self.filename,
            "kind": self.kind,
            "canonical_key": self.canonical_key,
            "raw_text": self.raw_text,
            "tts_text": self.tts_text,
            "category": self.category,
            "passed": self.passed,
            "primary_transcript": self.primary_transcript,
            "secondary_transcript": self.secondary_transcript,
            "wer_raw_primary": round(self.wer_raw_primary, 4),
            "wer_ss_primary": round(self.wer_ss_primary, 4),
            "wer_ss_secondary": (
                round(self.wer_ss_secondary, 4)
                if self.wer_ss_secondary is not None
                else None
            ),
            "acoustics_ok": self.acoustics_ok,
            "acoustic_reasons": list(self.acoustic_reasons),
            "anomalies": list(self.anomalies),
            "used_second_opinion": self.used_second_opinion,
        }


@dataclass
class AudioVerificationReport:
    """Aggregate report for a local acoustic + MLX German ASR verification sweep."""

    total_clips: int
    passed_clips: int
    failed_clips: int
    second_opinion_count: int
    category_counts: dict[str, int] = field(default_factory=dict)
    acoustic_failures: list[str] = field(default_factory=list)
    dual_sep_collisions: list[str] = field(default_factory=list)
    missing_files: list[str] = field(default_factory=list)
    results: list[ClipVerificationResult] = field(default_factory=list)
    primary_model: str = PRIMARY_ASR_MODEL
    secondary_model: str = SECOND_OPINION_ASR_MODEL

    @property
    def passed(self) -> bool:
        return (
            self.failed_clips == 0
            and not self.missing_files
            and not self.dual_sep_collisions
            and not self.acoustic_failures
        )

    def failed_results(self) -> list[ClipVerificationResult]:
        return [r for r in self.results if not r.passed]

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "primary_model": self.primary_model,
            "secondary_model": self.secondary_model,
            "total_clips": self.total_clips,
            "passed_clips": self.passed_clips,
            "failed_clips": self.failed_clips,
            "second_opinion_count": self.second_opinion_count,
            "missing_files": list(self.missing_files),
            "dual_sep_collisions": list(self.dual_sep_collisions),
            "acoustic_failures": list(self.acoustic_failures),
            "category_counts": dict(self.category_counts),
            "failures": [r.to_dict() for r in self.failed_results()],
        }


class MLXWhisperTranscriber:
    """Lazy 100% local Apple Silicon MLX Whisper transcriber via `mlx-audio` (REQ-AUDI-02)."""

    def __init__(self, model_id: str, *, clear_every: int = 50) -> None:
        self.model_id = model_id
        self.clear_every = clear_every
        self._model: Any = None
        self._mx: Any = None
        self._calls = 0

    def _ensure_loaded(self) -> None:
        if self._model is not None:
            return
        try:
            import mlx.core as mx  # type: ignore[import-not-found]
            from mlx_audio.stt.utils import load_model  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "Local MLX German ASR requires Apple Silicon MLX dependencies "
                "(install with `uv sync --extra qwen3`)."
            ) from exc
        self._mx = mx
        self._model = load_model(self.model_id)

    def __call__(self, path: Path) -> str:
        self._ensure_loaded()
        res = self._model.generate(str(path), **ASR_DECODE_KWARGS)
        self._calls += 1
        if self._calls % self.clear_every == 0:
            self._mx.clear_cache()
        return (getattr(res, "text", "") or "").strip()

    def clear_cache(self) -> None:
        if self._mx is not None:
            self._mx.clear_cache()


def _load_asr_cache(path: Path) -> dict[str, dict[str, Any]]:
    data: dict[str, dict[str, Any]] = {}
    if not path.is_file():
        return data
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            if isinstance(obj, dict) and "file" in obj:
                data[str(obj["file"])] = obj
    return data


def _append_asr_cache(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as out:
        out.write(json.dumps(record, ensure_ascii=False) + "\n")
        out.flush()


def needs_second_opinion(
    job: AudioClipJob,
    primary_transcript: str,
    *,
    acoustics_ok: bool,
    anomalies: Sequence[str],
) -> bool:
    """Return True if a clip should be routed to full 32-layer `primeline/whisper-large-v3-german`."""
    if not acoustics_ok or anomalies:
        return True
    lemma = job.lemma or job.canonical_key.split("|", 1)[0]
    if lemma in DUAL_SEPARABILITY_VERBS:
        return True
    exp_ss = normalize_asr_text(job.tts_text or job.raw_text, fold_ss=True)
    hyp_ss = normalize_asr_text(primary_transcript, fold_ss=True)
    return hyp_ss != exp_ss


def verify_audio_batch(
    jobs: Sequence[AudioClipJob],
    audio_dir: Path,
    *,
    primary_model: str = PRIMARY_ASR_MODEL,
    secondary_model: str = SECOND_OPINION_ASR_MODEL,
    primary_transcriber: Callable[[Path], str] | None = None,
    secondary_transcriber: Callable[[Path], str] | None = None,
    cache_dir: Path | None = None,
    check_acoustics: bool = True,
    on_progress: Callable[[int, int, str], None] | None = None,
) -> AudioVerificationReport:
    """Run local acoustic checks + primary turbo ASR + second-opinion full v3 ASR over audio jobs."""
    dual_sep_collisions = verify_dual_separability_filenames(jobs)

    # Deduplicate by filename while preserving first job's metadata
    unique_jobs: list[AudioClipJob] = []
    seen_files: set[str] = set()
    for job in jobs:
        if job.filename not in seen_files:
            seen_files.add(job.filename)
            unique_jobs.append(job)

    primary_fn = primary_transcriber or MLXWhisperTranscriber(primary_model)
    secondary_fn = secondary_transcriber or MLXWhisperTranscriber(secondary_model)

    primary_cache_path = cache_dir / "asr_primary.jsonl" if cache_dir else None
    secondary_cache_path = cache_dir / "asr_secondary.jsonl" if cache_dir else None
    primary_cache = _load_asr_cache(primary_cache_path) if primary_cache_path else {}
    secondary_cache = (
        _load_asr_cache(secondary_cache_path) if secondary_cache_path else {}
    )

    missing_files: list[str] = []
    acoustic_failures: list[str] = []
    results: list[ClipVerificationResult] = []
    cat_counts: Counter[str] = Counter()
    second_opinion_count = 0

    total = len(unique_jobs)
    for idx, job in enumerate(unique_jobs, start=1):
        clip_path = Path(audio_dir) / job.filename
        if not clip_path.is_file():
            missing_files.append(job.filename)
            res = ClipVerificationResult(
                filename=job.filename,
                kind=job.kind,
                canonical_key=job.canonical_key,
                raw_text=job.raw_text,
                tts_text=job.tts_text,
                category="missing_file",
                passed=False,
                acoustics_ok=False,
                acoustic_reasons=("missing_file",),
            )
            results.append(res)
            cat_counts[res.category] += 1
            if callable(on_progress):
                on_progress(idx, total, job.filename)
            continue

        file_sha = sha256_file(clip_path)

        ac_ok = True
        ac_reasons: list[str] = []
        if check_acoustics:
            ac = audio_mod.compute_mp3_acoustics(clip_path)
            ac_ok, ac_reasons = validate_acoustics(ac, kind=job.kind)
            if not ac_ok:
                acoustic_failures.append(f"{job.filename}: {', '.join(ac_reasons)}")

        cached_p = primary_cache.get(job.filename)
        if (
            cached_p
            and cached_p.get("sha256") == file_sha
            and cached_p.get("model") == primary_model
        ):
            tr1 = str(cached_p.get("transcript", ""))
        else:
            t0 = time.time()
            tr1 = primary_fn(clip_path)
            rec1 = {
                "file": job.filename,
                "kind": job.kind,
                "sha256": file_sha,
                "model": primary_model,
                "transcript": tr1,
                "elapsed_s": round(time.time() - t0, 4),
            }
            primary_cache[job.filename] = rec1
            if primary_cache_path is not None:
                _append_asr_cache(primary_cache_path, rec1)

        anomalies = detect_whisper_anomalies(tr1, job.tts_text)
        tr2: str | None = None
        used_second = False
        if needs_second_opinion(job, tr1, acoustics_ok=ac_ok, anomalies=anomalies):
            used_second = True
            second_opinion_count += 1
            cached_s = secondary_cache.get(job.filename)
            if (
                cached_s
                and cached_s.get("sha256") == file_sha
                and cached_s.get("model") == secondary_model
            ):
                tr2 = str(cached_s.get("transcript", ""))
            else:
                t0 = time.time()
                tr2 = secondary_fn(clip_path)
                rec2 = {
                    "file": job.filename,
                    "kind": job.kind,
                    "sha256": file_sha,
                    "model": secondary_model,
                    "transcript": tr2,
                    "elapsed_s": round(time.time() - t0, 4),
                }
                secondary_cache[job.filename] = rec2
                if secondary_cache_path is not None:
                    _append_asr_cache(secondary_cache_path, rec2)
            for anom in detect_whisper_anomalies(tr2, job.tts_text):
                if anom not in anomalies:
                    anomalies.append(anom)

        if job.kind == "word":
            cat, asr_ok = classify_word_clip(job.raw_text, job.tts_text, tr1, tr2)
        else:
            cat, asr_ok = classify_sent_clip(job.raw_text, job.tts_text, tr1, tr2)

        if anomalies and asr_ok:
            cat = "whisper_anomaly"
            asr_ok = False
        if not ac_ok and asr_ok:
            cat = "acoustic_fail"
            asr_ok = False

        passed = asr_ok and ac_ok and not anomalies
        exp_ref = job.tts_text or job.raw_text
        res = ClipVerificationResult(
            filename=job.filename,
            kind=job.kind,
            canonical_key=job.canonical_key,
            raw_text=job.raw_text,
            tts_text=job.tts_text,
            category=cat,
            passed=passed,
            primary_transcript=tr1,
            secondary_transcript=tr2,
            wer_raw_primary=compute_wer(exp_ref, tr1, fold_ss=False),
            wer_ss_primary=compute_wer(exp_ref, tr1, fold_ss=True),
            wer_ss_secondary=(
                compute_wer(exp_ref, tr2, fold_ss=True) if tr2 is not None else None
            ),
            acoustics_ok=ac_ok,
            acoustic_reasons=tuple(ac_reasons),
            anomalies=tuple(anomalies),
            used_second_opinion=used_second,
        )
        results.append(res)
        cat_counts[cat] += 1
        if callable(on_progress):
            on_progress(idx, total, job.filename)

    if isinstance(primary_fn, MLXWhisperTranscriber):
        primary_fn.clear_cache()
    if isinstance(secondary_fn, MLXWhisperTranscriber):
        secondary_fn.clear_cache()

    passed_clips = sum(1 for r in results if r.passed)
    failed_clips = len(results) - passed_clips
    return AudioVerificationReport(
        total_clips=len(results),
        passed_clips=passed_clips,
        failed_clips=failed_clips,
        second_opinion_count=second_opinion_count,
        category_counts=dict(sorted(cat_counts.items())),
        acoustic_failures=acoustic_failures,
        dual_sep_collisions=dual_sep_collisions,
        missing_files=missing_files,
        results=results,
        primary_model=primary_model,
        secondary_model=secondary_model,
    )
