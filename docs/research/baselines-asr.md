# Research: Open Goethe A1+A2 Lemma Baseline and Local Apple Silicon MLX German ASR

- **Wayfinder Ticket:** [#3](https://github.com/wblakecaldwell/anki-german-roots-first/issues/3)
- **Requirements Covered:** `REQ-VOC-06` (Goethe A1+A2 >= 95% lemma overlap), `REQ-AUDI-02` through `REQ-AUDI-05` (100% local German ASR verification and audited homophone allowlist)
- **Date:** 2026-12-01
- **Verification Basis:** Primary sources only — live HTTP inspection of official Goethe-Institut PDFs (`pdftotext -bbox-layout`), GitHub API inspection of community datasets, Hugging Face model cards and `config.json` / `generation_config.json` metadata, direct source-code inspection of installed `mlx-audio==0.6.9`, and local hardware/audio-cache measurements on this Mac.

---

## Executive Summary & Recommendations

| Track | Primary Recommendation | Why |
| --- | --- | --- |
| **Part A: Goethe A1+A2 Lemma Baseline (`REQ-VOC-06`)** | Parse the two official Goethe-Institut PDFs directly on demand into an untracked local cache (`data/eval/goethe/`) via `pdftotext -bbox-layout`, combining **both** alphabetical inventories and thematic *Wortgruppen* (`A1 ∪ A2`). | Both official PDFs are live (HTTP 200), have clean selectable text layers (no OCR needed), and explicitly follow **Bundesdeutsch** orthography. Third-party GitHub extracts are either OCR-stemmed noise (`sprach-o-mat`) or unlicensed with parser defects (`goethe-institute-wordlist`). Expected baseline size: **~1,330–1,370 unique Bundesdeutsch lemmas**. |
| **Part B: Primary Local MLX German ASR (`REQ-AUDI-02`..`05`)** | **`primeline/whisper-large-v3-turbo-german`** (Apache-2.0, 809M params, 1.62 GB `model.safetensors`) run **natively via `mlx-audio==0.6.9`** (`mlx_audio.stt.load`) already pinned in `uv sync --extra qwen3`. | Best open-licensed German WER (**2.628%** aggregate; 2.070% MLS DE; 3.200% Common Voice 19 DE; 6.441% Tuda-De), explicit `language="de"` lock (vital for 5,153 single-word clips), cross-family independence from `Qwen3-TTS`, zero new Python dependencies, in-process MP3 decoding via `miniaudio`, and **~25–50 min** estimated runtime for all 10,289 clips (~6.12 hours of audio) on this Apple M5 Pro (48 GB). |
| **Part B: Second-Opinion ASR (Mismatches Only)** | **`primeline/whisper-large-v3-german`** (Apache-2.0, 1.54B params, 3.09 GB, 32-layer decoder) via `mlx-audio==0.6.9` on flagged mismatches only (~2–5 min). | Re-checking only the ~2%–5% flagged clips with the full 32-layer decoder separates real TTS pronunciation defects from single-model ASR quirks before Consensus Diagnosis. |

---

## Part A — Authoritative Goethe-Institut A1 & A2 German Lemma Baseline (`REQ-VOC-06`)

### 1. Official Primary-Source Word Lists (Verified Live)

Both official Goethe-Institut examination word lists are publicly downloadable as unencrypted, text-selectable PDFs (verified HTTP 200 `application/pdf` on 2026-12-01):

| Level | Official Publication | Direct Primary URL | Edition / Pages / Size | Verified SHA-256 |
| --- | --- | --- | --- | --- |
| **A1** | *Goethe-Zertifikat A1: Start Deutsch 1 — Wortliste* | `https://www.goethe.de/pro/relaunch/prf/de/A1_SD1_Wortliste_02.pdf` | `VS_02_280312` (2012, excerpt from Goethe-Institut / telc 2004), 29 pp., 712,341 bytes | `45fb648bc0ac02338f7898cae065953e320ab72ed0c14e13e0deffe6f1c5d64e` |
| **A2** | *Goethe-Zertifikat A2 — Wortliste* (Deutschprüfung für Jugendliche und Erwachsene) | `https://www.goethe.de/pro/relaunch/prf/de/Goethe-Zertifikat_A2_Wortliste.pdf` | `A2_Wortliste_04_050526` (© 2016 Goethe-Institut, ISBN `978-3-19-051868-5`, updated 2026-05-05), 32 pp., 1,252,100 bytes | `c9ca0c96c4adb252f253e1cc648b95ea031e417911565db07f7102bccdbdb19e` |

*(Note: `/en/A2_Wortliste.pdf` returns HTTP 404; both `/de/Goethe-Zertifikat_A2_Wortliste.pdf` and `/en/Goethe-Zertifikat_A2_Wortliste.pdf` return HTTP 200. Use the `/de/` canonical URLs above.)*

#### Linguistic Alignment with Our **Bundesdeutsch** Standard

The official A2 preface (*Vorwort*, p. 4) explicitly specifies the exact dialect standard required by `REQ-VOC-04`:

> *"Dem Wortschatz liegt die bundesdeutsche Standardvariante zugrunde. Unterschiedliche Standardvarianten aus den deutschsprachigen Ländern Österreich und der Schweiz werden nicht aufgeführt."*

It also documents two design principles that align directly with our roots-first deck philosophy:
- Transparent compounds are omitted unless lexicalized (e.g., *Kinderbett* omitted; *Kindergarten* included).
- Predictable verb-to-noun derivations (e.g., *der Drucker* from *drucken*) and feminine `-in` job/person forms (A1 *Vorwort*, p. 3: *"Weibliche Formen werden in der Regel nicht zusätzlich aufgelistet, neben der Lehrer ist beispielsweise auch die Lehrerin Teil des geforderten Wortschatzes"*) are not redundantly listed in A1, though A2 *Wortgruppen* lists feminine profession counterparts explicitly.

### 2. Evaluation of Third-Party Machine-Readable GitHub Extracts

We inspected the most cited open GitHub repositories containing parsed Goethe A1/A2 lists to test whether any clean, openly licensed machine-readable file could replace direct PDF extraction:

| Repository | License | Format & Contents | Primary-Source Inspection Verdict |
| --- | --- | --- | --- |
| [`technologiestiftung/sprach-o-mat`](https://github.com/technologiestiftung/sprach-o-mat) (`dictionary_a1a2b1_onlystems.csv`, 5,558 rows) | MIT (code) — also commits Goethe PDFs in `Dictionaries/` | CSV (`level`, `stem`) produced via `pdftools::pdf_ocr_text` + stemming | **Reject.** OCR artifacts and aggressive stemming corrupt headwords into non-lemmas (verified in file: `"abe"`, `"aben"`, `"abendess"`, `"abentev"`, `"abgegeb"`, `"abgebog"`). Cannot be used for clean lemma overlap. |
| [`ilkermeliksitki/goethe-institute-wordlist`](https://github.com/ilkermeliksitki/goethe-institute-wordlist) (`a1/*.tsv`, `a2/*.tsv`) | **None** (all rights reserved; commits Goethe PDFs and example sentences) | Letter-sharded TSVs (`word`, `sentence`, `translation`) | **Reject.** No open license, explicitly warns of missing words in `README.md`, and contains parser corruption in A2 where verb principal parts are split into fake entries (verified in `a2/a.tsv`: `abgeben(2)\tgibt ab`, `abgeben(3)\that abgegeben`). |

**Conclusion:** Direct deterministic parsing of the two official Goethe-Institut PDFs via Poppler `pdftotext -bbox-layout` (already installed at `/opt/homebrew/bin/pdftotext`) is cleaner, more auditable, more complete, and legally safer than relying on any third-party scrape.

### 3. Copyright & Clean-Room Usage Policy (Evaluation-Only Test Oracle)

The A2 PDF *Impressum* (p. 2) carries an explicit copyright notice:

> *"© 2016 Goethe-Institut 1. Auflage. Das Werk und seine Teile sind urheberrechtlich geschützt. Jede Verwertung in anderen als den gesetzlich zugelassenen Fällen bedarf deshalb der vorherigen schriftlichen Einwilligung des Goethe-Instituts. Hinweis zu § 52a UrhG: Weder das Werk noch seine Teile dürfen ohne eine solche Einwilligung überspielt, gespeichert und in ein Netzwerk eingespielt werden."*

Therefore, to keep `wblakecaldwell/anki-german-roots-first` 100% clean-room and compliant with `REQ-LIC-01`..`REQ-LIC-02`:
1. **Never commit** Goethe-Institut PDFs, example sentences, or copied CSV/TSV extracts into git or into the `.apkg` artifact.
2. **Never feed** Goethe-Institut example sentences or glosses into card generation.
3. **Evaluation-only test oracle:** Ticket #8 should implement a deterministic verification helper that downloads the two official PDFs on demand into a gitignored cache directory (`data/eval/goethe/`), verifies their pinned SHA-256 checksums above, extracts normalized lemmas in memory, and computes overlap against our 5,000 **Core Entries** (`REQ-VOC-06`: >= 95% overlap).

### 4. Exact PDF Structure, Extraction Method, and Normalization Rules

Direct bounding-box inspection (`pdftotext -bbox-layout`) of both PDFs revealed critical structural facts that naive text extraction misses:

1. **A2 is NOT a strict superset of A1 in the alphabetical list alone.**
   - Our dry-run extraction over alphabetical pages found **666** unique single-word lemmas in A1 (pp. 9–27) and **1,063** in A2 (pp. 8–32), with **513** in common and **153** present in A1 alphabetical but absent from A2 alphabetical!
   - Why? Two reasons:
     1. A2 moved closed sets out of the alphabetical list into its **Wortgruppen** (pp. 5–7), explicitly noting in *Vorwort* p. 4: *"Jeder Eintrag kommt entweder in einer der Wortgruppen oder in der alphabetischen Liste vor."* Words like *Arzt*, *Bruder*, *Eltern*, *Geschwister*, *Aufgabe*, *Beispiel*, *Durchsage* live only in A2 *Wortgruppen*.
     2. A small set of genuine A1-only lemmas (*Abflug*, *Absender*, *Anrede*, *Apartment*, *Appetit*, *Beamte*, *Durst*, *Ehemann*, *Einzelzimmer*, *Familienname*, *Familienstand*, *Geburtsjahr*, *Geburtsort*) appear in A1 but were dropped or replaced in A2.
   - **Rule:** The `REQ-VOC-06` oracle **must take the union** of all four inventories:
     `Goethe_A1_A2 = A1_alpha ∪ A1_wortgruppen ∪ A2_alpha ∪ A2_wortgruppen`.

2. **Exact Bounding-Box Column Geometry (`pdftotext -bbox-layout`):**
   - **A1 alphabetical (pp. 9–27):** Single-column layout. Headwords occupy `xMin ∈ [138, 230)` (`x ≈ 143.0` for main entries; `x ≈ 148.2` for indented derivative sub-entries like `die Antwort, -en` under `antworten`). Example sentences sit cleanly at `xMin ≈ 236.5`. Skip headers/footers (`yMin < 75` or `yMin > 770`) and single-letter section dividers (`A`..`Z`).
   - **A2 alphabetical (pp. 8–32):** Two-column layout!
     - Left headword column: word tokens with `xMin ∈ [30, 103)` (examples at `xMin ≈ 106.6`).
     - Right headword column: word tokens with `xMin ∈ [300, 372)` (examples at `xMin ≈ 375.5`).
     - **QuarkXPress frame-order caveat:** On page 8, `pdftotext -bbox-layout` emits `<line>` elements out of vertical order (`y=316.9` before `y=117.3`). **Always sort extracted lines within each `(page, column)` by `yMin` ascending** before grouping multi-line entries.
     - **Tight vertical entry-boundary note:** Use font-weight inspection (e.g., `pypdf` / `pdfplumber` bold span detection) or strict line-continuation rules (`dy < 12.2 pt`, or line starts with `hat `/`ist `/`war `/`wurde `, or previous line ends in `,`, `/`, `-`, `(`) to prevent adjacent entries (like `bekannt` followed by `der/die Bekannte, -n`) from merging.
   - **Thematic Wortgruppen:**
     - **A1 (pp. 6–8):** *Zahlen* (1–21, tens 30–90, 100, 1000, Million, Milliarde, ordinals), *Datum*, *Uhrzeit*, *Zeitmaße*, *Wochentage*, *Tageszeiten*, *Monate*, *Jahreszeiten*, *Währungen*, *Maße und Gewichte*, *Länder/Nationalitäten*, *Farben*, *Himmelsrichtungen*.
     - **A2 (pp. 5–7):** *Abkürzungen*, *Anweisungssprache zur Prüfung*, *Berufe*, *Familienmitglieder*, *Familienstand*, *Farben*, *Himmelsrichtungen*, *Länder und Nationalitäten*, *Schule und Schulfächer*, *Währungen und Maße*, *Zeitangaben* (*Feiertage*, *Jahreszeiten*, *Monate*, *Tageszeiten*, *Uhrzeit*, *Wochentage*, *Zeitmaße*, *Zahlen* 0–21, tens, 100, 1000, Million, ordinals, *erstens*..*viertens*, *einmal*..*viermal*).

3. **Deterministic Normalization Rules (Verified Against Real PDF Edge Cases):**
   - **Soft line-wrap dehyphenation:** Join narrow-column line wraps ending in `-` + lowercase continuation without hyphen or space (e.g., A2 `der Anruf-` + `beantworter, -` -> `Anrufbeantworter`; `Krankenschwes-` + `ter, -n` -> `Krankenschwester`).
   - **Article stripping:** Strip leading `der`, `die`, `das`, `der/die`, `die/der`, `der/das`, `die/das`; expand `der, die, das` to `{der, die, das}`.
   - **Plural & principal-part stripping:** Truncate at the first comma (removing `-n`, `-en`, `-e`, `-s`, `-¨e`, `¨-e`, `-Ä, e`, and A2 verb principal parts like `arbeitet, hat gearbeitet`, `fängt an, hat angefangen`). Drop orphaned cross-column auxiliary lines starting with `hat ` / `ist `.
   - **Reflexive normalization:** Strip `(sich)` and `sich` whether prefixed (A1: `(sich) anmelden`, `sich kümmern`) or suffixed (A2: `anmelden (sich),`, `ärgern (sich),`). Also include `sich` itself as a core pronoun lemma.
   - **Grammatical parentheticals:** Strip `(Sg.)`, `(sg.)`, `(pl.)`, `(Pl.)`, `(Celsius)`, `(z. B. ...)`, `(bekommen/geben/sagen)`.
   - **Optional-letter & optional-prefix parentheticals:**
     - `gern(e)` -> match either `gern` or `gerne` (count as 1 baseline concept satisfied if either is in the deck).
     - `(ein)hundert` -> `hundert`; `(ein)tausend` -> `tausend`; `Kilo(gramm)` -> `Kilogramm` / `Kilo`; `Kunst(erziehung)` -> `Kunst`; `Großmutter, ¨- (Oma)` -> `{Großmutter, Oma}`.
     - `(Kredit)-Karte, -n` -> `Karte` (and optionally `Kreditkarte`).
   - **Gender-pair splits:**
     - Slash-separated full forms (e.g., A1 `die Ehefrau, -en / der Ehemann`, `die Hausfrau, -en / der Hausmann`, `der Partner, - / die Partnerin, -nen`; A2 *Berufe* `Arzt, ¨-e / Ärztin, -nen`, `Kaufmann, Kaufleute / Kauffrau, -en`, `Krankenpfleger, - / Krankenschwester, -n`): extract **distinct lexical stems** (`Ehefrau`, `Ehemann`, `Arzt`, `Kaufmann`, `Kauffrau`, `Krankenpfleger`, `Krankenschwester`), while treating regular productive `-in` feminine derivatives (`Ärztin`, `Partnerin`, `Lehrerin`, `Verkäuferin`, etc.) as **equivalent to their base masculine profession lemma** if not separately listed as a Core Entry (or check both and report both raw and `-in`-folded overlap!).
   - **Exact 15 Stem-Hyphenated Determiners/Pronouns/Adjectives (found in A1+A2):**
     Map each stem entry deterministically to its canonical Wiktionary/deck citation lemma(s):

     | PDF Entry | Canonical Lemma Match Set |
     | --- | --- |
     | `all-` | `all`, `alle` |
     | `ander-` | `ander`, `andere`, `anderer` |
     | `best-` | `gut`, `beste` |
     | `dein-` | `dein` |
     | `dies-` | `dieser`, `diese`, `dieses`, `dies` |
     | `ein-` | `ein`, `eine`, `einer` |
     | `einig-` | `einige`, `einig` |
     | `einzel-` | `einzeln`, `einzelne` |
     | `jed-` | `jeder`, `jede`, `jedes` |
     | `letzt-` | `letzte`, `letzt` |
     | `lieb-` | `lieb` |
     | `meist-` | `meist`, `meiste`, `viel` |
     | `nächst-` | `nächste`, `nah` |
     | `unser-` | `unser` |
     | `welch-` | `welcher`, `welche`, `welches`, `welch` |

   - **Multi-word expressions & separable/phrasal predicates:**
     - Expressions built purely from already-covered function words (`an sein`, `auf sein`, `aus sein`, `weg sein`, `zu sein`, `was für ein`, `auf jeden/keinen Fall`, `auf Deutsch`, `am Wochenende`, `zum Beispiel`) are decomposed into their content lemmas or excluded as multi-word phrases (since **Core Entries** are single-word lemmas).
     - `weh tun` / `wehtun` -> `wehtun` (or `{weh, tun}`); `Rad fahren` -> `{Rad, fahren}`; `wie viel` -> `wieviel` / `{wie, viel}`; `die Pommes frites (pl.)` -> excluded as multi-word loan phrase (or matched on `Pommes`).
   - **Transparent Exclusions (per `REQ-VOC-02` zero proper names):**
     - Exclude proper-noun country/continent/city names from *Länder und Nationalitäten* (`Deutschland`, `Österreich`, `Schweiz`, `Luxemburg`, `Europa`, plus example countries `Türkei`, `Finnland`, `Mexiko`) while **keeping** common demonym/language adjectives (`deutsch`, `europäisch`, etc., where appropriate; note `Deutsch`/`Englisch` language nouns).
     - Exclude pure orthographic abbreviations (`ca.`, `d.h.`, `ICE`, `Lkw`, `PC`, `SMS`, `usw.`, `WC`, `z. B.`, `CD`, `m`, `cm`, `km`, `g`, `kg`, `l`) and compound example numbers (`einundzwanzig`, `hunderteins`, `zweihundert`, `zweitausendeins`) that are compositional numerals outside closed A1 sets (`REQ-VOC-05` already tests 0–20, tens, 100, 1000 separately).
   - **Synonym slash pairs:** For regional/register doublets (`Samstag/Sonnabend`, `Frühling/Frühjahr`, `Arbeitstag/Werktag`, `Neujahr/Silvester`, `getrennt/geschieden`), count the baseline slot as covered if the primary **Bundesdeutsch** headword (or either synonym) is present; for distinct concepts (`getrennt`, `geschieden`), check both.

### 5. Expected Total Unique Lemma Count for Ticket #8

| Subset | Empirical Count |
| --- | --- |
| A1 alphabetical unique single-word lemmas | 666 |
| A2 alphabetical unique single-word lemmas | 1,063 |
| Alphabetical union (`A1_alpha ∪ A2_alpha`) | **1,216** |
| Additional unique common lemmas from A1 + A2 thematic *Wortgruppen* (excluding proper country names, abbreviations, compositional numbers > 20, and redundant `-in` forms) | ~115–155 |
| **Total expected Goethe A1+A2 baseline (`REQ-VOC-06`)** | **~1,330–1,370 unique Bundesdeutsch lemmas** |

At `>= 95%` overlap over ~1,350 unique lemmas, our 5,000 **Core Entries** may miss at most **~67** Goethe A1+A2 lemmas (and Ticket #8 should print every missing lemma with its corpus frequency rank so the audit team can verify whether any missed item is a genuine lexicon bug vs. an expected low-frequency exam-instruction word like *Antwortbogen*).

---

## Part B — Best 100% Local Apple Silicon MLX German ASR Model (`REQ-AUDI-02`..`REQ-AUDI-05`)

### 1. Local Hardware, Installed Runtime, and Audio Corpus Inventory

Measured directly on this machine (2026-12-01):

- **Apple Silicon Hardware:** **Apple M5 Pro**, **18 CPU cores** (6 performance + 12 efficiency), **20 GPU cores** (Metal 4), **48 GiB unified memory** (`51,539,607,552` bytes), macOS 26.6.2.
- **Installed Python Environment (`data/tts_test_venv`):**
  - `mlx==0.32.5`, `mlx-metal==0.32.5`
  - `mlx-audio==0.6.9` (identical to the release TTS extra in `pyproject.toml`: `qwen3 = ["mlx-audio==0.6.9", "numpy>=1.26.0"]`)
  - `transformers==5.24.1`, `huggingface_hub==2.5.0`, `miniaudio==1.73`, `soundfile==0.14.0`, `numpy==2.5.5`, `scipy==1.18.1`, `sentencepiece==0.2.3`, `torch==2.15.0`
  - Built-in `mlx_audio.stt.models` already includes `whisper`, `parakeet`, `canary`, `qwen3_asr`, `voxtral`, `mms`, `wav2vec`, `granite_speech`, `sensevoice`, etc.
  - **Direct MP3 decoding verified:** `mlx_audio.stt.utils.load_audio(path, sr=16000)` decodes our bundled `22,050 Hz` mono `32 kbps` MP3 clips directly in-process via `miniaudio==1.73` to `16 kHz` mono `mx.float32` — **zero per-clip `ffmpeg` subprocess overhead**.
- **Hugging Face Cache (`~/.cache/huggingface/hub/`):** Currently holds **zero ASR models** (only Qwen3-TTS, Kokoro, FLUX, Gemma-3, LTX). First run will download the chosen ASR weights once (1.62 GB for our primary pick) and then run 100% offline (`local_files_only=True` / zero cloud audio upload).
- **Audio Corpus Profile (`data/audio_cache_qwen3_080x/`, 10,376 cached MP3s; 10,289 bundled in `.apkg`):**
  - Encoding (`src/anki_german/audio.py` lines 109–147): `ffmpeg` `atempo=0.80` (pitch-preserving WSOLA time-stretch), fixed gain + `alimiter=limit=0.95`, `adelay=40` (40 ms lead-in), `apad=pad_dur=0.15` (150 ms trail-out), `22,050 Hz` mono `libmp3lame` `32 kbps`.
  - **Word clips (`ag5k_w_*.mp3`, 5,153 bundled; n=100 sample):** mean **1.244s**, median **1.262s**, p90 **1.569s**, range **0.561s–1.767s** -> **~1.78 hours** total.
  - **Sentence clips (`ag5k_s_*.mp3`, 5,136 bundled; n=100 sample):** mean **3.045s**, median **2.985s**, p90 **4.063s**, range **1.674s–4.774s** -> **~4.34 hours** total.
  - **Combined bundled corpus (10,289 clips):** **~6.12 hours** total audio; **100% of clips are < 5 seconds long**.

### 2. Critical Compatibility Discovery in `mlx-audio==0.6.9` Source Code

Direct inspection of `mlx_audio/stt/models/whisper/whisper.py` (lines 306–320, 644–711, 791–848) and `mlx_audio/utils.py` (lines 184–211, 474–514) established two crucial engineering facts:

1. **`mlx-audio==0.6.9` loads Hugging Face Transformers Whisper checkpoints (`model.safetensors` + HF `config.json` + tokenizer/processor) natively on Apple Silicon MLX:**
   - `ModelDimensions.from_dict()` auto-maps Hugging Face Whisper configs (`d_model`, `encoder_layers`, `decoder_layers`, `num_mel_bins`).
   - `Model.sanitize()` auto-remaps `model.*` keys, transposes `Conv1d` kernels `(out, in, k)` -> `(out, k, in)`, and casts `bfloat16` -> `float16`.
   - `Model.post_load_hook()` loads `WhisperProcessor.from_pretrained()` and `alignment_heads` from `generation_config.json`.
2. **Legacy `mlx-whisper` repos (`weights.npz` / `weights.safetensors` without HF tokenizer files) FAIL in `mlx-audio==0.6.9`:**
   - `Whisper.get_tokenizer()` (lines 837–848) raises `ValueError("Processor not found. Make sure the model was loaded with a HuggingFace processor.")` when `WhisperProcessor.from_pretrained()` fails.
   - Therefore, `mlx-community/whisper-large-v3-turbo-german-f16`, `mlx-community/whisper-large-v3-turbo`, and `mlx-community/whisper-large-v3-mlx` (which omit HF tokenizer files) require installing the separate `mlx-whisper` package, whereas **`primeline/whisper-large-v3-turbo-german`** and **`primeline/whisper-large-v3-german`** ship full HF processor files + `model.safetensors` and work **out of the box inside our existing `mlx-audio==0.6.9` environment**.

### 3. Primary-Source Model Comparison (German WER, License, Speed, Fit)

| Model (Hugging Face ID) | Params / Disk Size | License | German WER (Primary Model Card / Paper) | `language="de"` Lock? | `mlx-audio==0.6.9` Native? | Est. RAM / Runtime (10,289 clips on M5 Pro) | Verdict |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **`primeline/whisper-large-v3-turbo-german`** | 809M / **1.62 GB** (`model.safetensors`) | **Apache-2.0** | **All: 2.628%** (MLS DE **2.070%**, CV19 DE **3.200%**, Tuda-De **6.441%**) *(source: HF card, `flozi00/asr-german-mixed-evals`)* | **Yes** | **Yes** (direct HF `sanitize()`) | ~2.5–3.2 GB / **~25–50 min** | **RECOMMENDED PRIMARY** |
| **`primeline/whisper-large-v3-german`** | 1.54B / **3.09 GB** (`model.safetensors`) | **Apache-2.0** | **All: 2.734%** (MLS DE 2.129%, CV19 DE 3.215%, Tuda-De 7.711%; CV15 DE 3.002% / CER 0.81%) *(source: HF card)* | **Yes** | **Yes** (direct HF `sanitize()`) | ~4.5–5.5 GB / ~60–115 min full (**~2–5 min** on flagged ~200–500 clips) | **RECOMMENDED SECOND OPINION** |
| `openai/whisper-large-v3-turbo` / `mlx-community/whisper-large-v3-turbo-asr-fp16` | 809M / 1.62 GB | MIT *(unlisted on mlx-community fork)* | All: 3.649% (MLS DE 3.203%, CV19 DE 3.849%, Tuda-De 8.300%) *(source: `primeline` eval table)* | Yes | Yes | ~2.5–3.2 GB / ~25–50 min | Good fallback, but +1.02 pp worse German WER than `primeline` |
| `openai/whisper-large-v3` | 1.55B / 3.09 GB | Apache-2.0 | All: 3.279% (MLS DE 2.832%, CV19 DE 3.484%, Tuda-De 7.884%) *(source: `primeline` eval table)* | Yes | Yes | ~4.5–5.5 GB / ~60–115 min | Slower and higher German WER than `primeline` turbo |
| `mlx-community/whisper-large-v3-turbo-german-f16` | 809M / 1.61 GB (`weights.npz`) | Apache-2.0 | Same weights as `primeline/whisper-large-v3-turbo-german` (2.628%) | Yes | **No** (no HF processor; needs `mlx-whisper`) | ~2.5–3.2 GB / ~25–50 min | Redundant; `primeline` loads directly in `mlx-audio` |
| `mlx-community/parakeet-tdt-0.6b-v3` (`nvidia/parakeet-tdt-0.6b-v3`) | 600M / 2.51 GB | CC-BY-4.0 | FLEURS DE **5.04%**, CoVoST2 DE **4.84%** *(source: NVIDIA HF card)*; Tuda-De ~7.05% | **No** (25-lang auto-LID only in `parakeet.py`) | Yes | ~3.0–3.5 GB / **~3–8 min** (no 30s padding) | **Not primary:** auto-LID risks misclassifying short isolated German words/cognates (`das Auto`, `die Bank`, `bar`, `das Baby`) + higher German WER |
| `mlx-community/Qwen3-ASR-1.7B-8bit` (`Qwen/Qwen3-ASR-1.7B`) | 1.7B / 2.47 GB | Apache-2.0 | FLEURS DE **3.92%**, Common Voice DE **5.85%**, MLS DE **6.05%** *(source: Qwen3-ASR Technical Report, arXiv:2601.21337)* | Yes | Yes | ~3.0–4.0 GB / ~15–30 min | **Not primary:** 2×–3× worse German WER on MLS/CV than `primeline` AND shares Qwen3 family with our TTS (`Qwen3-TTS`), reducing audit independence |
| `nvidia/canary-1b-v2` (community MLX ports) | 1.0B / ~1.5–3.9 GB | CC-BY-4.0 | FLEURS DE **4.40%**, CoVoST2 DE **5.53%** *(source: NVIDIA HF card)* | Yes | Community ports only | ~2.5–4.0 GB | Worse German WER than `primeline`; relies on unofficial MLX conversions |
| `nyrahealth/CrisperWhisper` | 1.54B / ~3.1 GB | **CC-BY-NC-4.0** | All: 2.662% (CV19 DE **1.927%**, Tuda-De **5.148%**, MLS DE 2.815%) | Yes | Yes | ~4.5–5.5 GB | **Disqualified** by non-commercial (`NC`) license for general open-project pipelines |
| `faster-whisper` (`CTranslate2`) | N/A (runtime) | MIT | Same weights as upstream Whisper | Yes | Separate runtime | CPU by default on macOS (`device="mps"` experimental) | **Unnecessary:** adds dependency and weaker Apple Silicon acceleration than native MLX (`mlx-audio`) |

### 4. Throughput & Runtime Math for 10,289 Short Clips

Why does our 6.12-hour corpus take **~25–50 minutes** on Whisper Large-v3-Turbo instead of the `6.12 h / 55× ≈ 6.7 min` headline RTF?

- **Fixed 30-second Whisper Encoder Window:** Verified in `mlx_audio/stt/models/whisper/whisper.py` lines 850–870 (`_prepare_audio` pads every input to `N_SAMPLES` = 30 seconds / 3,000 mel frames -> 1,500 encoder positions).
- Because all 10,289 clips are `0.56s–4.77s`, each clip still executes **one full 30-second encoder forward pass** plus a very short **4-layer Turbo decoder pass** (~2–6 tokens for single words, ~8–20 tokens for sentences).
- Published Apple Silicon MLX benchmarks (`vllm-mlx` / `mlx-audio` on M4 Max) report `whisper-large-v3-turbo` at **0.86s for a 47s clip** (2 × 30s windows + ~120 decoded tokens, ~55× real-time), vs. `1.96s` for `whisper-large-v3` (24× real-time).
- For short 1–5s clips (1 encoder window + tiny decode), per-clip latency on our **Apple M5 Pro (20-core GPU, Metal 4, 48 GB)** is estimated at **~0.15s–0.30s/clip**:
  - `10,289 clips × 0.15s ≈ 25.7 minutes` (optimistic)
  - `10,289 clips × 0.25s ≈ 42.9 minutes` (expected)
  - `10,289 clips × 0.30s ≈ 51.4 minutes` (conservative)
- **Resumability requirement for Ticket #11:** Write results incrementally as JSONL keyed by MP3 filename / SHA-256 so an interrupted run resumes instantly with zero rework, and keep the single model instance resident in memory across all 10,289 clips (`mx.clear_cache()` periodically if needed).

### 5. Install & Invocation Specification (Zero New Dependencies)

The primary ASR model runs directly in the project's existing Qwen3/MLX environment:

```bash
# Already installed in data/tts_test_venv, or reproducible via:
uv sync --extra qwen3
```

Minimal deterministic local transcription pattern (no cloud calls once cached):

```python
from mlx_audio.stt.utils import load_model

# Downloads ~1.62 GB once to ~/.cache/huggingface/hub/, then runs 100% locally offline
model = load_model("primeline/whisper-large-v3-turbo-german")

result = model.generate(
    "/path/to/ag5k_w_00004ac330e7.mp3",
    language="de",
    task="transcribe",
    temperature=0.0,                 # deterministic greedy decoding (no random fallback loops)
    condition_on_previous_text=False, # prevent cross-window repetition loops
    return_timestamps=False,          # skip timestamp alignment overhead on <5s clips
    initial_prompt=None,              # CRITICAL: never bias ASR with expected card text!
)
transcript = result.text.strip()
```

### 6. Critical Acoustic & Decoding Considerations (`0.80x` Tempo, Single Words, `initial_prompt`)

1. **`language="de"` is MANDATORY:** Never leave `language=None`. On 1.2-second isolated words like `"das Baby."`, `"die Bank."`, `"bar."`, `"der Name."`, or `"in."`, auto-language-ID frequently flips to English or Dutch.
2. **NEVER pass the target card text in `initial_prompt` or `hotwords`:**
   - Passing the expected German word or sentence into `initial_prompt` or `hotwords` primes Whisper's generative decoder to output the expected text **even when the TTS mispronounced, truncated, or garbled the audio**, defeating the purpose of `REQ-AUDI-02`..`REQ-AUDI-05`.
   - Keep `initial_prompt=None` and `hotwords=None` for the audit pass.
3. **`temperature=0.0`, `condition_on_previous_text=False`, `return_timestamps=False`:**
   - Whisper's default temperature fallback tuple `(0.0, 0.2, 0.4, 0.6, 0.8, 1.0)` can trigger noisy stochastic re-decoding on short 1-second single words whose log-prob or compression ratio crosses heuristic thresholds. Pinning `temperature=0.0` ensures 100% deterministic, reproducible audit output.
   - Disabling timestamps avoids unnecessary cross-attention DTW compute on clips that are all `< 5s`.
4. **Effect of `0.80x` Slowed Speech (`atempo=0.80`):**
   - Our shipped MP3s are slowed to `0.80x` via FFmpeg's pitch-preserving WSOLA `atempo=0.80` filter, which places speech rate around ~110–130 WPM — well within natural careful teacher/narration speech seen during Whisper training.
   - **Do NOT blindly speed audio back up (`atempo=1.25`) before ASR:** double time-stretching adds WSOLA phase artifacts and can mask genuine trailing truncations or stuttering in the shipped MP3.
   - **Recommended Ticket #11 calibration step:** Before launching the full 10,289-clip sweep, run a 2-minute A/B check on 50 clean spot-checked clips (25 words + 25 sentences) comparing raw `0.80x` MP3s vs. `atempo=1.25` speed-restored audio. Proceed with raw `0.80x` unless empirical false-positive WER is measurably worse on clean speech.
5. **Single-Word Hallucination & Trailing Silence Guard:**
   - Our MP3s have `40 ms` leading and `150 ms` trailing silence (`adelay=40, apad=pad_dur=0.15`), which is short enough not to trigger long-silence YouTube boilerplate hallucinations (`"Untertitel der Amara.org-Community"`, `"Vielen Dank fürs Zuschauen"`). Still, Ticket #11's normalizer should explicitly flag any clip whose transcript contains common Whisper silence hallucinations (`untertitel`, `vielen dank`, `abonniert`, `tschüss` when not expected) for immediate inspection.

### 7. Audited German ASR Homophone Allowlist Seed (`REQ-AUDI-03`)

In isolated spoken German (especially our 5,153 single-word clips with no sentence context), two distinct orthographic words with **identical standard Bundesdeutsch IPA pronunciation** cannot be distinguished by *any* acoustically faithful ASR model. Under `REQ-AUDI-03`, every word MP3 must match its normalized article + headword unless the pair is on an **explicit, audited homophone allowlist**.

#### A. True Standard Bundesdeutsch Lexical Homophones (Same Pronunciation, Different Spelling)

All pairs below share identical standard German pronunciation (accounting for standard word-final obstruent devoicing *Auslautverhärtung*, silent length-marking `h`, `ie` vs. `i`, `ä` vs. `e` merger in modern Standarddeutsch where applicable, and `v`/`f` = `/f/`):

| Category | Audited Homophone Equivalence Sets (lowercase canonical) |
| --- | --- |
| **High-Frequency Function / Core Pairs** | `{das, dass}`, `{seid, seit}`, `{wider, wieder}`, `{war, wahr}`, `{viel, fiel}`, `{mal, mahl}`, `{mehr, meer}`, `{in, ihn}`, `{im, ihm}`, `{man, mann}`, `{wer, wehr}`, `{wird, wirt}`, `{stadt, statt}`, `{tod, tot}`, `{weiß, weis}`, `{heute, häute}`, `{rein, rhein, rain}`, `{mein, main}` |
| **Length-Marking `h` / `ie` / Double-Vowel Pairs** | `{lehre, leere}`, `{lehren, leeren}`, `{malen, mahlen}`, `{wal, wahl}`, `{ware, wahre}`, `{waren, wahren}`, `{moor, mohr}`, `{boot, bot}`, `{sohle, sole}`, `{lid, lied}`, `{stil, stiel}`, `{mine, miene}`, `{fiber, fieber}`, `{uhr, ur}`, `{ton, thon}`, `{tor, thor}`, `{rede, reede}`, `{ähre, ehre}`, `{gewähr, gewehr}`, `{waage, wage}`, `{lies, ließ}`, `{tau, tau}`, `{moos, mos}` |
| **Auslautverhärtung (`d`/`t`, `g`/`k`, `b`/`p`) Pairs** | `{rad, rat}`, `{bad, bat}`, `{grad, grat}`, `{bund, bunt}`, `{wand, wand}`, `{band, bannt}`, `{feld, fällt}`, `{held, hält}`, `{leid, leit}`, `{weit, weiht}`, `{schneid, schneit}`, `{scheid, scheit}` |
| **`ai`/`ei`, `ä`/`e`, `äu`/`eu`, `v`/`f` Pairs** | `{seite, saite}`, `{weise, waise}`, `{laib, leib}`, `{lärche, lerche}`, `{bären, beeren}`, `{fälle, felle}`, `{ställe, stelle}`, `{wände, wende}`, `{ferse, verse}`, `{leuten, läuten}`, `{bläuen, bleuen}`, `{gräulich, greulich}` |

*(Strict exclusions — **DO NOT** allowlist near-homophones that differ in vowel length or consonant quality in Bundesdeutsch: e.g., `den`/`denn`, `wen`/`wenn`, `weg`/`Weg` [short vs. long /e/], `Saat`/`satt`, `raten`/`Ratten`, `Staat`/`Start`, `schon`/`schön`, `reisen`/`reißen`, `weisen`/`weißen`, `zeigen`/`zeugen`. Mismatches on those indicate genuine vowel-length or sibilant pronunciation errors and MUST be flagged!)*

#### B. Case-Only Homographs (Isolated Non-Article Word Clips)

For bare single-word clips without an article (e.g., `"essen."` vs. `"Essen."`, `"leben."` vs. `"Leben."`, `"arm."` vs. `"Arm."`, `"recht."` vs. `"Recht."`, `"morgen."` vs. `"Morgen."`, `"laut."` vs. `"Laut."`, `"gut."` vs. `"Gut."`, `"sie."` vs. `"Sie."`, `"ihr."` vs. `"Ihr."`, `"sein."` vs. `"Sein."`, `"wissen."` vs. `"Wissen."`, `"lachen."` vs. `"Lachen."`, `"ernst."` vs. `"Ernst."`, `"reich."` vs. `"Reich."`, `"schuld."` vs. `"Schuld."`, `"dank."` vs. `"Dank."`, `"paar."` vs. `"Paar."`), capitalization is acoustically unobservable.
- **Rule:** Perform **case-insensitive** comparison after stripping punctuation for `REQ-AUDI-03` / `REQ-AUDI-04`, while **strictly requiring exact article match** (`der` vs. `die` vs. `das`) on all noun clips so wrong gender articles (`REQ-AUDI-05`) are 100% caught.

#### C. Deterministic ASR Text Normalization Rules (Before WER / Exact Match)

To prevent false-positive flags on valid speech while preserving zero-slack error detection:
1. **Unicode & punctuation:** Normalize NFC, lowercase, strip leading/trailing punctuation (`.,!?;:„“"'–—-`), collapse whitespace.
2. **German number & symbol canonicalization:** Convert ASR digit outputs to spoken German words (e.g., `"3"` -> `"drei"`, `"20"` -> `"zwanzig"`, `"100"` -> `"hundert"`, `"1.000"` / `"1000"` -> `"tausend"`, `"%"` -> `"prozent"`, `"€"` -> `"euro"`) and expand standard abbreviations (`"z. b."` -> `"zum beispiel"`, `"d. h."` -> `"das heißt"`, `"usw."` -> `"und so weiter"`) mirroring `src/anki_german/audio.py` `_ABBREV_PATTERNS`.
3. **Strict `ß` preservation:** Do **not** blindly map `ß` -> `ss`! Because `ß` follows long vowels/diphthongs while `ss` follows short vowels (`Maße` vs. `Masse`, `Fuß` vs. `Fluss`, `weiß` vs. `weiss`), any `ß`/`ss` divergence in a word clip should be flagged unless it is on the audited homophone allowlist (e.g., Swiss-spelling artifact from ASR on an unambiguous word like `Straße`/`Strasse`, which should be logged separately so it can be audited rather than silently hidden).
4. **Word-clip article check:** For noun clips (`"der Hund."`, `"die Katze."`, `"das Haus."`), compare `(article, headword)` separately — an article mismatch (`"der"` heard as `"die"` or `"das"`) is **never** allowlisted (except `{das, dass}` on standalone conjunction `"dass."` vs. `"das."` where no noun follows) and is always flagged as high-severity under `REQ-AUDI-05`.

---

## Primary Sources Cited

1. Goethe-Institut, *Goethe-Zertifikat A1: Start Deutsch 1 — Wortliste* (`VS_02_280312`, 29 pp.): https://www.goethe.de/pro/relaunch/prf/de/A1_SD1_Wortliste_02.pdf
2. Goethe-Institut, *Goethe-Zertifikat A2 — Wortliste* (`A2_Wortliste_04_050526`, © 2016 Goethe-Institut, ISBN 978-3-19-051868-5, 32 pp.): https://www.goethe.de/pro/relaunch/prf/de/Goethe-Zertifikat_A2_Wortliste.pdf
3. Technologiestiftung Berlin, `sprach-o-mat` repository (inspected `README.md`, `dictionary_a1a2b1_onlystems.csv`): https://github.com/technologiestiftung/sprach-o-mat
4. `ilkermeliksitki/goethe-institute-wordlist` repository (inspected `README.md`, `a1/a.tsv`, `a2/a.tsv`): https://github.com/ilkermeliksitki/goethe-institute-wordlist
5. primeLine AI (Florian Zimmermeister), `primeline/whisper-large-v3-turbo-german` model card, `config.json`, `generation_config.json`, and `flozi00/asr-german-mixed-evals`: https://huggingface.co/primeline/whisper-large-v3-turbo-german
6. primeLine AI, `primeline/whisper-large-v3-german` model card: https://huggingface.co/primeline/whisper-large-v3-german
7. OpenAI, `openai/whisper-large-v3-turbo` and `openai/whisper-large-v3` model cards: https://huggingface.co/openai/whisper-large-v3-turbo and https://huggingface.co/openai/whisper-large-v3
8. NVIDIA, `nvidia/parakeet-tdt-0.6b-v3` model card & MLX port `mlx-community/parakeet-tdt-0.6b-v3`: https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3 and https://huggingface.co/mlx-community/parakeet-tdt-0.6b-v3
9. NVIDIA, `nvidia/canary-1b-v2` model card: https://huggingface.co/nvidia/canary-1b-v2
10. Qwen Team, `Qwen/Qwen3-ASR-1.7B` model card & Technical Report (`arXiv:2601.21337`): https://huggingface.co/Qwen/Qwen3-ASR-1.7B and https://arxiv.org/abs/2601.21337
11. Nyra Health, `nyrahealth/CrisperWhisper` model card (`CC-BY-NC-4.0`): https://huggingface.co/nyrahealth/CrisperWhisper
12. `mlx-audio` (`0.6.9`) source code (inspected locally in `data/tts_test_venv/lib/python3.12/site-packages/mlx_audio/stt/models/whisper/whisper.py`, `parakeet/parakeet.py`, `stt/utils.py`, `utils.py`): https://github.com/Blaizzy/mlx-audio
13. OpenNMT CTranslate2 macOS / MPS documentation: https://opennmt.net/CTranslate2/
