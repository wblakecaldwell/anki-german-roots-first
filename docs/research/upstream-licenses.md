# Primary-Source Upstream License Audit

**Ticket:** [#2 — Verify upstream dataset, model, and uv.lock dependency licenses](https://github.com/wblakecaldwell/anki-german-roots-first/issues/2)  
**Requirements covered:** `REQ-LIC-01`, `REQ-LIC-02`, `REQ-LIC-03`, `REQ-LIC-04` (plus cross-findings for `REQ-LIC-05`, `REQ-LIC-06`, `REQ-CODE-03`, `REQ-CODE-07`)  
**Verification date:** 2026-12-01  
**Method:** Direct inspection of primary upstream sources — official repository `LICENSE`/`NOTICE`/`COPYING` files, HuggingFace API metadata and model cards at pinned commits, Wiktionary MediaWiki API (`Wiktionary:Copyrights`), PyPI JSON metadata at pinned `uv.lock` versions, installed wheel `.dist-info` license files, Creative Commons 4.0 legal code, and FSF GNU GPL FAQ.

---

## Executive Summary

| Audit Area | Requirement | Verdict | Key Finding |
| --- | --- | --- | --- |
| Upstream datasets (Wiktionary/Kaikki, `wordfreq==3.1.1`, Leipzig) | `REQ-LIC-01`, `REQ-LIC-02` | **PASS (minor `NOTICE.md` sync needed)** | All sources permit commercial redistribution under **CC BY-SA 4.0** with attribution. SUBTLEX-DE carries explicit email permission from Marc Brysbaert for non-academic/any-purpose use via `wordfreq`. Zero NC conflicts. |
| AI & TTS models (`gemma-4-31B-it`, `Qwen3-TTS-12Hz-1.7B`, `Piper-Scratch`) | `REQ-LIC-01`, `REQ-LIC-02` | **PASS** | `google/gemma-4-31B-it` is pure **Apache-2.0** (verified verbatim at `ai.google.dev/gemma/docs/gemma_4_license`; no Gemma Terms of Use addendum). All 4 Qwen3-TTS repos are **Apache-2.0**. `Thorsten-Voice/Piper-Scratch` is **CC0-1.0** trained 100% from scratch (SHA-256 verified). |
| Default (`uv sync`) + `--extra qwen3` Python deps (62 packages) | `REQ-LIC-01`, `REQ-LIC-03` | **PASS (update `LICENSE.md` for `tqdm`)** | **Zero GPL/AGPL dependencies** across all 62 packages (verified including bundled C/C++ libs in `numpy`, `scipy`, `miniaudio`, `sounddevice`). Three weak-copyleft transitive packages: `frozendict` (`LGPL-3.0-only`), `certifi` (`MPL-2.0`), and **`tqdm` (`MPL-2.0 AND MIT`, currently omitted from `LICENSE.md`)**. |
| Optional `--extra piper` (7 packages; 5 unique) | `REQ-LIC-04` | **ACTION RECOMMENDED (Remove or isolate via CLI subprocess)** | `piper-tts==1.8.0` (`OHF-Voice/piper1-gpl`) is **GPL-3.0-or-later** (embeds `espeak-ng`, GPL-3.0-or-later) and is currently imported **in-process** (`from piper import PiperVoice`) in `src/anki_german/audio.py`. Legally MIT-compatible (one-way MIT -> GPL-3.0+), and synthesized MP3s are not GPL, but bundling/distributing `anki-german[piper]` triggers GPL-3.0+ for the combined runtime and leaves a GPL package in `uv.lock`. **Recommend removing `--extra piper`** (or invoking `piper` solely as an external CLI subprocess outside `uv.lock`). |
| Dual licensing (MIT `src/` + CC BY-SA 4.0 content/media/docs) | `REQ-LIC-02` | **PASS (add `deck/` to `LICENSE.md`)** | Legally coherent with zero ShareAlike conflicts. MIT `src/` contains no Wiktionary/CC BY-SA material; CC BY 4.0 + CC0 1.0 + Apache 2.0 outputs compose cleanly into CC BY-SA 4.0. |

### Actionable Gaps Identified for Remediation

1. **`LICENSE.md` line 32 (`REQ-LIC-05`):** Add `tqdm==4.70.1` (`MPL-2.0 AND MIT`, transitive via `mlx-audio`/`huggingface-hub`/`transformers`) alongside `frozendict` (`LGPL-3.0-only`) and `certifi` (`MPL-2.0`) in the weak-copyleft disclosure for `--extra qwen3`.
2. **`LICENSE.md` line 5 (`REQ-LIC-02`):** Explicitly include `deck/` (`deck/cards/*.yaml`, `deck/order.yaml`) in the CC BY-SA 4.0 scope sentence when ADR-0001 lands.
3. **`NOTICE.md` line 51 (`REQ-LIC-05`):** Sync the verbatim `wordfreq` Twitter notice by appending `, and does not contain any content from after Twitter's sale.` from upstream `rspeer/wordfreq` `NOTICE.md`, and optionally note the additional v3.x German frequency domains documented in `wordfreq` `README.md` (NewsCrawl 2014, GlobalVoices, OSCAR, Reddit).
4. **`src/anki_german/export_apkg.py` line 70 (`REQ-LIC-06`):** Update stale links `https://github.com/wblakecaldwell/anki-german/blob/main/LICENSE.md` and `NOTICE.md` to `wblakecaldwell/anki-german-roots-first`.
5. **CI license scanner note (`REQ-CODE-07`):** `locate==1.1.1` (transitive via `wordfreq`) has an erroneous PyPI classifier `License :: Other/Proprietary License`, while its wheel's actual `locate-1.1.1.dist-info/LICENSE` is verbatim **MIT License**. Any automated CI license gate must inspect wheel `LICENSE` text or allowlist `locate==1.1.1` with citation.
6. **`--extra piper` decision (`REQ-LIC-04`, `REQ-CODE-03`):** Escalate to Consensus Diagnosis / maintainer to **remove `--extra piper` from `pyproject.toml`/`uv.lock`** (cleanest; makes `uv.lock` 100% GPL-free across all extras) or, if CPU fallback is still desired, replace in-process `from piper import PiperVoice` with an external `piper` CLI subprocess call (matching `ffmpeg`) and drop `piper-tts` from `uv.lock`.

---

## 1. Upstream Datasets (`REQ-LIC-01`, `REQ-LIC-02`)

### 1.1 English Wiktionary via Kaikki.org (`wiktextract`)

- **Primary sources verified:**
  - English Wiktionary `Wiktionary:Copyrights` via Wikimedia API (`https://en.wiktionary.org/w/api.php?action=parse&page=Wiktionary:Copyrights&prop=wikitext&format=json`)
  - Kaikki.org German dictionary (`https://kaikki.org/dictionary/German/`) and raw data page (`https://kaikki.org/dictionary/rawdata.html`)
  - `tatuylonen/wiktextract` `LICENSE` (`https://raw.githubusercontent.com/tatuylonen/wiktextract/master/LICENSE`)
- **Verified license terms:**
  - **Wiktionary text:** Dual-licensed under **CC BY-SA 4.0** (`https://creativecommons.org/licenses/by-sa/4.0/`) and **GNU Free Documentation License (GFDL)** v1.1+ (with no Invariant Sections, Front-Cover Texts, or Back-Cover Texts). Reusers may elect CC BY-SA 4.0 alone.
  - **`wiktextract` code:** **MIT License** (`Copyright (c) 2018-2020 Tatu Ylonen`), with test files under Wiktionary's CC BY-SA / GFDL license.
  - **Kaikki.org JSONL extracts:** Derived from English Wiktionary dumps and therefore governed by Wiktionary's CC BY-SA 4.0 / GFDL terms.
- **Commercial redistribution & ShareAlike compatibility:**
  - **Commercial use:** Permitted under CC BY-SA 4.0.
  - **ShareAlike:** Triggered because the deck adapts and incorporates Wiktionary glosses, morphology, IPA, and etymology data. Distributing the compiled deck (`.apkg`), `deck/` YAML, and docs under **CC BY-SA 4.0** satisfies ShareAlike completely.
  - **Attribution:** Must credit English Wiktionary contributors, link to CC BY-SA 4.0, indicate modifications made, and cite Tatu Ylonen / Kaikki.org (`wiktextract`, LREC 2022).
- **Risk checks:**
  - *Third-party fair-use quotes in Wiktionary:* `Wiktionary:Copyrights` notes that some Wiktionary entries quote contemporary copyrighted literary sentences under fair use. `anki-german` extracts only structured linguistic metadata (morphology, IPA, glosses, etymology templates/text) and generates fresh original learner example sentences — zero Wiktionary example quotations are redistributed.
  - *Operational note (non-legal):* `https://kaikki.org/dictionary/German/` now displays a banner stating that the post-processed per-language JSONL download is *"DEPRECATED, will be removed in the near future"* in favor of the raw dump at `https://kaikki.org/dictionary/rawdata.html`. Licensing is identical, but future Wiktionary refreshes may need to stream-filter the raw English dump.

### 1.2 `wordfreq==3.1.1` (`rspeer/wordfreq`)

- **Primary sources verified:**
  - `rspeer/wordfreq` `LICENSE.txt` (`https://raw.githubusercontent.com/rspeer/wordfreq/master/LICENSE.txt` and installed `wordfreq-3.1.1.dist-info/LICENSE.txt`)
  - `rspeer/wordfreq` `NOTICE.md` (`https://raw.githubusercontent.com/rspeer/wordfreq/master/NOTICE.md`)
  - `rspeer/wordfreq` `README.md` (`https://raw.githubusercontent.com/rspeer/wordfreq/master/README.md`)
  - `LuminosoInsight/exquisite-corpus` `Snakefile` (`https://raw.githubusercontent.com/LuminosoInsight/exquisite-corpus/master/Snakefile`)
- **Verified license terms:**
  - **Code:** **Apache License 2.0** (`Copyright 2022 Robyn Speer`). (`LICENSE.txt` explicitly states: *"This license applies to the code only. See NOTICE.md for particular details about the licensing of the code and the data."*)
  - **Bundled frequency data (`wordfreq/data/large_de.msgpack.gz`, `small_de.msgpack.gz`):** **CC BY-SA 4.0** (`https://creativecommons.org/licenses/by-sa/4.0/`).
  - **Mandatory naming condition (`NOTICE.md`):** *"Robyn Speer must be credited as Robyn Speer, which is her maiden name, used on academic work... Crediting Robyn Speer by a different name than one of the above is a serious violation of the license, in which case you do not have permission to use, copy, or redistribute wordfreq."* Current `NOTICE.md`, `ATTRIBUTION.md`, and `export_apkg.py` satisfy this strictly.
  - **CSV stripping warning (`README.md`):** Upstream advises against converting `wordfreq` into a bare CSV that strips attribution/license metadata. `anki-german` does not redistribute raw `wordfreq` frequency tables and embeds full CC BY-SA 4.0 + Robyn Speer + SUBTLEX-DE notices in `NOTICE.md`, `ATTRIBUTION.md`, and `.apkg` deck metadata.
- **Sub-corpus verification for German (`de`):**
  Per `wordfreq` `README.md` ("Sources and supported languages"), German (`de`) aggregates **7 source domains** (`WP`, `Subs`, `News`, `Books`, `Web`, `Twitter`, `Reddit`), compiled via `LuminosoInsight/exquisite-corpus`:

| Sub-corpus (German `de`) | Upstream License / Terms | Commercial & CC BY-SA 4.0 Compatibility |
| --- | --- | --- |
| **SUBTLEX-DE** (Brysbaert et al., 2011; Ghent Univ. CRR) | Standalone release was academic/research-only, **but** Robyn Speer obtained explicit email permission from Marc Brysbaert to distribute SUBTLEX lists inside `wordfreq` **"to be used for any purpose, not just for academic use"** subject to two conditions: (1) credit SUBTLEX authors, and (2) keep clear that SUBTLEX is freely available data ("similar to the Creative Commons Attribution-ShareAlike license"). | **Compatible** with commercial CC BY-SA 4.0 redistribution, provided both conditions are preserved in `NOTICE.md` and `.apkg` attribution (already present in both). |
| **OPUS OpenSubtitles 2018** (`opus.nlpl.eu` / `opensubtitles.org`) | Attributable to OpenSubtitles (`http://www.opensubtitles.org/`). Underlying subtitles derive from movies/TV, but `wordfreq` retains only unigram token frequency counts (non-copyrightable statistical facts; zero dialogue/sentences redistributed). | **Compatible** for derived vocabulary selection/ranking; retain OpenSubtitles attribution. |
| **Wikipedia** | CC BY-SA 3.0 / 4.0 | **Compatible** (native CC BY-SA). |
| **Leeds Internet Corpus** (Univ. of Leeds) | Creative Commons (CC BY) frequency lists | **Compatible** (CC BY -> CC BY-SA 4.0 one-way compatible). |
| **ParaCrawl** (`paracrawl.eu`) | CC0 1.0 Public Domain Dedication | **Compatible**. |
| **Google Books Ngrams (2012)** (`books.google.com/ngrams`) | *"Ngram Viewer graphs and data may be freely used for any purpose, although acknowledgement of Google Books Ngram Viewer as the source, and inclusion of a link to http://books.google.com/ngrams, would be appreciated."* (CC BY 3.0) | **Compatible**; retain acknowledgement & link. |
| **Twitter word statistics** | Aggregated token-frequency statistics from pre-sale Twitter streaming API; zero tweets or Twitter content displayed or republished. | **Compatible** (pure aggregate statistics, no republished Twitter content). |
| **News (NewsCrawl 2014, OPUS GlobalVoices), Web (OSCAR), Reddit (Pushshift 2007–2017)** | Listed in `wordfreq` `README.md` / `exquisite-corpus/Snakefile` for German (`de`); reduced solely to unigram frequencies inside `wordfreq`'s CC BY-SA 4.0 data files. | **Compatible** as aggregated frequency statistics consumed via `wordfreq` under CC BY-SA 4.0. |

- **Minor documentation discrepancy found:** Our `NOTICE.md` line 51 ends at `it does not display or republish any Twitter content.`, omitting the final clause present in upstream `wordfreq` `NOTICE.md`: `, and does not contain any content from after Twitter's sale.` Syncing the exact verbatim block is recommended.

### 1.3 Leipzig Corpora Collection (`deu_mixed-typical_2011_1M`, `deu_news_2024_1M`)

- **Primary sources verified:**
  - Leipzig Corpora Collection / Wortschatz Leipzig (`https://wortschatz.uni-leipzig.de/en/download/German`, citation Goldhahn, Eckart & Quasthoff, LREC 2012) and official catalog/dataset license records. *(Note: `wortschatz.uni-leipzig.de` currently sits behind an Anubis proof-of-work anti-bot gate, which was not bypassed; license terms were verified against official catalog records and project documentation.)*
  - Local pipeline inputs verified in `repo/data/leipzig/`: only `deu_mixed-typical_2011_1M-words.txt` and `deu_news_2024_1M-words.txt` are stored/read — zero `*-sentences.txt` files are present, read, or redistributed.
- **Verified license terms:**
  - Downloadable text corpora packages from the Leipzig Corpora Collection are licensed under **Creative Commons Attribution 4.0 International (CC BY 4.0)** (`https://creativecommons.org/licenses/by/4.0/`).
  - Commercial use is permitted; attribution to Leipzig Corpora Collection / Leipzig University and citation of Goldhahn, Eckart & Quasthoff (2012) are required.
  - Web-portal / API usage restrictions apply only to interactive web querying, not to the CC BY 4.0 downloadable corpus packages.
- **CC BY-SA 4.0 compatibility:** Under Creative Commons compatibility rules (`https://creativecommons.org/faq/`), **CC BY 4.0 is cleanly one-way compatible with CC BY-SA 4.0** (CC BY 4.0 material may be adapted and redistributed as part of a CC BY-SA 4.0 work, preserving upstream CC BY 4.0 attribution). Zero conflict.

---

## 2. AI & TTS Models (`REQ-LIC-01`, `REQ-LIC-02`)

| Model | Primary Source Verified | Verified Revision / SHA-256 | License | Gated? | Output / Commercial Restrictions |
| --- | --- | --- | --- | --- | --- |
| `google/gemma-4-31B-it` | HuggingFace API & `README.md` (`https://huggingface.co/google/gemma-4-31B-it`); official Google DeepMind license page (`https://ai.google.dev/gemma/docs/gemma_4_license`) | HEAD verified `842da3794eaa0b77d5f08bae87a17459d91ff475` | **Apache-2.0** (pure verbatim Apache 2.0, Sections 1–9) | No (`gated: False`) | **None.** Unlike Gemma 1/2/3 (which used custom Gemma Terms of Use + Prohibited Use Policy), Gemma 4's official license page contains solely the standard Apache License 2.0 ending at `END OF TERMS AND CONDITIONS`. |
| `Qwen/Qwen3-TTS-12Hz-1.7B-Base` | HuggingFace API & `README.md` (`https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base`); `QwenLM/Qwen3-TTS` `LICENSE` | HEAD verified `fd4b254389122332181a7c3db7f27e918eec64e3` | **Apache-2.0** (no `NOTICE` file) | No (`gated: False`) | **None.** |
| `Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign` | HuggingFace API & `README.md` (`https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign`) | HEAD verified `5ecdb67327fd37bb2e042aab12ff7391903235d3` | **Apache-2.0** | No (`gated: False`) | **None.** Reference voice `qwen3_ref_b1_teacher.wav` is synthetically designed with zero third-party human speaker recordings. |
| `mlx-community/Qwen3-TTS-12Hz-1.7B-Base-8bit` | HuggingFace API & `README.md` at pinned commit (`https://huggingface.co/mlx-community/Qwen3-TTS-12Hz-1.7B-Base-8bit`) | Pinned commit `e7dd0585652209fa0d7783659aad4e8a324de11c` verified exact | **Apache-2.0** (MLX 8-bit conversion of upstream `Qwen/Qwen3-TTS-12Hz-1.7B-Base`) | No (`gated: False`) | **None.** |
| `mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign-8bit` | HuggingFace API & `README.md` at pinned commit (`https://huggingface.co/mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign-8bit`) | Pinned commit `f90d617701d9f7f4ca499291e0b57f2b3c2fd2ee` verified exact | **Apache-2.0** (MLX 8-bit conversion of upstream `Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign`) | No (`gated: False`) | **None.** |
| `Thorsten-Voice/Piper-Scratch` (`de_DE-thorsten_scratch-medium`) | HuggingFace API, tree metadata & `README.md` at pinned commit (`https://huggingface.co/Thorsten-Voice/Piper-Scratch`); `OHF-Voice/piper1-gpl` `docs/LICENSING.md` | Pinned commit `d3a970797980dbc61b50bba8852a1728426d46bc` verified exact; `.onnx` LFS SHA-256 `96704e8b515096e84662182599e6c955eb3c5a10341b15619c18eff92ef83f75` matches `NOTICE.md`/`ATTRIBUTION.md` | **CC0-1.0** (voice weights only) | No (`gated: False`) | **Voice weights: None** (trained 100% from scratch on Thorsten Müller's CC0 2022.10 German dataset; avoids `en_US-lessac` research-only Blizzard 2013 warmstart checkpoint). **Runtime caveat:** requires `piper-tts` (`GPL-3.0-or-later`), analyzed in Section 4.2. |

**Note on AI-generated outputs & CC BY-SA 4.0:** Neither Apache 2.0 nor CC0 1.0 imposes output-licensing restrictions or commercial prohibitions. The repository does not redistribute any model weights; generated learner prose and synthesized MP3 audio are released under **CC BY-SA 4.0** (to the extent copyright or *sui generis* database rights apply to the selection, arrangement, and human-curated edits).

---

## 3. Complete `uv.lock` Python Dependency License Audit (`REQ-LIC-01`, `REQ-LIC-03`)

Parsed `uv.lock` completely using Python `tomllib`:
- **68 total entries** (`anki-german==0.1.0` MIT + **67 third-party packages**; **0 unreached**).
- Every package was verified against its exact pinned version on PyPI (`https://pypi.org/pypi/<name>/<ver>/json`), installed wheel `.dist-info` license files, and/or upstream GitHub `LICENSE`/`LICENCE`/`COPYING` files.

### 3.1 Summary by Install Profile

| Install Profile | Total 3rd-Party Packages | Permissive | Weak Copyleft (LGPL / MPL) | Strong Copyleft (GPL / AGPL) | `REQ-LIC-03` Status |
| --- | --- | --- | --- | --- | --- |
| Default (`uv sync`) | **24** | 22 | **2** (`frozendict` LGPL-3.0-only, `certifi` MPL-2.0) | **0** | **PASS** |
| Release audio (`uv sync --extra qwen3`) | **62** (24 default + 38 qwen3) | 59 | **3** (`frozendict`, `certifi`, **`tqdm` MPL-2.0 AND MIT**) | **0** | **PASS** |
| Optional CPU fallback (`uv sync --extra piper`) | **31** (24 default + 7 piper) | 28 | **2** (`frozendict`, `certifi`) | **1** (`piper-tts` **GPL-3.0-or-later**) | Opt-in only (`REQ-LIC-04`) |

### 3.2 Default Install (`uv sync` — 24 Packages)

| Package | Version | Direct / Via | Verified License (SPDX) | Category | Primary Source |
| --- | --- | --- | --- | --- | --- |
| `anyio` | `4.16.0` | via `httpx` | `MIT` | Permissive | PyPI `license_expression` + wheel `LICENSE` |
| `cached-property` | `2.0.1` | via `genanki` | `BSD-3-Clause` | Permissive | Wheel `cached_property-2.0.1.dist-info/LICENSE` |
| `certifi` | `2026.11.20` | via `httpx`, `httpcore` | **`MPL-2.0`** | **Weak copyleft** | PyPI + wheel `licenses/LICENSE` |
| `chevron` | `0.14.0` | via `genanki` | `MIT` | Permissive | PyPI + wheel `LICENSE` |
| `click` | `8.5.1` | **Direct** | `BSD-3-Clause` | Permissive | PyPI `license_expression` + wheel `LICENSE.txt` |
| `frozendict` | `2.5.1` | via `genanki` | **`LGPL-3.0-only`** | **Weak copyleft** | PyPI `license_expression` + wheel `licenses/LICENSE.txt` |
| `ftfy` | `6.3.1` | via `wordfreq` | `Apache-2.0` | Permissive | PyPI + wheel `LICENSE.txt` |
| `genanki` | `0.13.1` | **Direct** | `MIT` | Permissive | PyPI + wheel `LICENSE.txt` |
| `h11` | `0.16.0` | via `httpcore` | `MIT` | Permissive | PyPI + wheel `LICENSE.txt` |
| `httpcore` | `1.0.9` | via `httpx` | `BSD-3-Clause` | Permissive | PyPI `license_expression` + wheel `LICENSE.md` |
| `httpx` | `0.29.0` | **Direct** | `BSD-3-Clause` | Permissive | PyPI `license_expression` + wheel `LICENSE.md` |
| `idna` | `3.20` | via `httpx`, `anyio` | `BSD-3-Clause` | Permissive | PyPI `license_expression` + wheel `LICENSE.md` |
| `langcodes` | `3.5.1` | via `wordfreq` | `MIT` | Permissive | Wheel `langcodes-3.5.1.dist-info/licenses/LICENSE.txt` |
| `locate` | `1.1.1` | via `wordfreq` | `MIT` *(see note 1)* | Permissive | Wheel `locate-1.1.1.dist-info/LICENSE` (verbatim MIT) |
| `markdown-it-py` | `4.3.0` | via `rich` | `MIT` | Permissive | Wheel `licenses/LICENSE` + `LICENSE.markdown-it` |
| `mdurl` | `0.1.2` | via `markdown-it-py` | `MIT` | Permissive | Wheel `mdurl-0.1.2.dist-info/LICENSE` |
| `msgpack` | `1.2.4` | via `wordfreq` | `Apache-2.0` | Permissive | PyPI `license_expression` + wheel `COPYING` |
| `pygments` | `2.21.0` | via `rich` | `BSD-2-Clause` | Permissive | PyPI `license_expression` + wheel `LICENSE` |
| `pyyaml` | `6.0.4` | via `genanki` | `MIT` | Permissive | PyPI + wheel `LICENSE` |
| `regex` | `2026.11.30` | via `wordfreq` | `Apache-2.0 AND CNRI-Python` | Permissive | PyPI `license_expression` + wheel `LICENSE.txt` |
| `rich` | `15.0.0` | **Direct** | `MIT` | Permissive | PyPI + wheel `LICENSE` |
| `typing-extensions` | `4.16.0` | via `anyio` | `PSF-2.0` | Permissive | PyPI `license_expression` + wheel `LICENSE` |
| `wcwidth` | `0.9.5` | via `wordfreq` | `MIT` | Permissive | Wheel `wcwidth-0.9.5.dist-info/licenses/LICENSE` |
| `wordfreq` | `3.1.1` | **Direct** | `Apache-2.0` (code) / `CC-BY-SA-4.0` (data) | Permissive (code) / CC BY-SA 4.0 (data) | Upstream `LICENSE.txt` + `NOTICE.md` |

> **Note 1 (`locate==1.1.1` PyPI classifier bug):** On PyPI, `locate==1.1.1` (`github.com/AutoActuary/locate`) carries the Trove classifier `License :: Other/Proprietary License` and an empty `license` field. Direct inspection of `locate-1.1.1.dist-info/LICENSE` inside the distributed wheel confirms it is verbatim **MIT License** (`Copyright (c) 2020 Locate`). Automated CI license scanners (`REQ-CODE-07`) must handle this false positive explicitly.

### 3.3 Release Audio Extra (`--extra qwen3` — 38 Additional Packages)

| Package | Version | Direct / Via | Verified License (SPDX) | Category | Primary Source |
| --- | --- | --- | --- | --- | --- |
| `annotated-doc` | `0.0.7` | via `typer` | `MIT` | Permissive | PyPI `license_expression` |
| `annotated-types` | `0.8.0` | via `pydantic` | `MIT` | Permissive | PyPI `license_expression` |
| `cffi` | `2.1.1` | via `miniaudio`, `sounddevice` | `MIT-0` | Permissive | PyPI `license_expression` |
| `charset-normalizer` | `3.5.3` | via `requests` | `MIT` | Permissive | PyPI `license` |
| `colorama` | `0.4.6` | via `tqdm` (platform marker) | `BSD-3-Clause` | Permissive | Upstream `tartley/colorama` `LICENSE.txt` |
| `filelock` | `4.3.2` | via `huggingface-hub` | `MIT` | Permissive | PyPI `license_expression` |
| `fsspec` | `2026.9.0` | via `huggingface-hub` | `BSD-3-Clause` | Permissive | PyPI `license_expression` |
| `hf-xet` | `1.8.0` | via `huggingface-hub` | `Apache-2.0` | Permissive | PyPI + `huggingface/xet-core` `LICENSE` |
| `httpcore2` | `2.17.0` | via `httpx2` | `BSD-3-Clause` | Permissive | PyPI `license_expression` |
| `httpx2` | `2.17.0` | via `huggingface-hub` | `BSD-3-Clause` | Permissive | PyPI `license_expression` |
| `httpx2-jsfetch` | `1.0` | via `httpx2` | `BSD-3-Clause` | Permissive | PyPI `license_expression` |
| `huggingface-hub` | `2.5.0` | via `mlx-audio`, `transformers` | `Apache-2.0` | Permissive | PyPI `license` + classifier |
| `jinja2` | `3.1.6` | via `transformers` | `BSD-3-Clause` | Permissive | Upstream `pallets/jinja` `LICENSE.txt` |
| `kernels` | `0.19.1` | via `transformers` | `Apache-2.0` | Permissive | PyPI + `huggingface/kernels` GitHub license |
| `markupsafe` | `3.0.4` | via `jinja2` | `BSD-3-Clause` | Permissive | PyPI `license_expression` |
| `miniaudio` | `1.73` | via `mlx-audio` | `MIT` *(embeds miniaudio + stb_vorbis, MIT/Public Domain)* | Permissive | PyPI `license_expression` + `irmen/pyminiaudio` `LICENSE` |
| `mlx` | `0.32.5` | via `mlx-audio` | `MIT` | Permissive | PyPI + `ml-explore/mlx` `LICENSE` |
| `mlx-audio` | `0.6.9` | **Direct (`qwen3`)** | `MIT` | Permissive | PyPI `license_expression` + `Blaizzy/mlx-audio` `LICENSE` |
| `mlx-metal` | `0.32.5` | via `mlx` | `MIT` | Permissive | PyPI `license` |
| `numpy` | `2.5.5` | **Direct (`qwen3`)** *(shared w/ `piper`)* | `BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0` | Permissive | PyPI `license_expression` + wheel `licenses/` |
| `packaging` | `26.4` | via `huggingface-hub`, `transformers` *(shared w/ `piper`)* | `Apache-2.0 OR BSD-2-Clause` | Permissive | PyPI `license_expression` + wheel `licenses/` |
| `pycparser` | `3.12` | via `cffi` | `BSD-3-Clause` | Permissive | PyPI `license_expression` |
| `pydantic` | `2.14.4` | via `mlx-audio` | `MIT` | Permissive | PyPI `license_expression` |
| `pydantic-core` | `2.50.5` | via `pydantic` | `MIT` | Permissive | PyPI `license_expression` |
| `requests` | `2.34.2` | via `mlx-audio` | `Apache-2.0` | Permissive | PyPI `license` + classifier |
| `safetensors` | `0.8.0` | via `transformers`, `mlx-audio` | `Apache-2.0` | Permissive | Upstream `huggingface/safetensors` `LICENSE` |
| `scipy` | `1.18.1` | via `mlx-audio` | `BSD-3-Clause` *(bundled libs all permissive: MIT/BSD/BSL-1.0/Qhull/Apache-2.0 WITH LLVM-exception)* | Permissive | Upstream `scipy/scipy` `LICENSE.txt` + `LICENSES_bundled.txt` |
| `sentencepiece` | `0.2.3` | via `mlx-audio` | `Apache-2.0` | Permissive | PyPI `license_expression` |
| `shellingham` | `1.5.4` | via `typer` | `ISC` | Permissive | PyPI `license` + classifier |
| `sounddevice` | `0.5.6` | via `mlx-audio` | `MIT` *(PortAudio is MIT)* | Permissive | PyPI `license_expression` + `spatialaudio/python-sounddevice` `LICENSE` |
| `tokenizers` | `0.23.3` | via `transformers` | `Apache-2.0` | Permissive | Upstream `huggingface/tokenizers` `LICENSE` |
| `tomlkit` | `0.15.3` | via `mlx-audio` | `MIT` | Permissive | PyPI `license_expression` |
| `tqdm` | `4.70.1` | via `mlx-audio`, `huggingface-hub`, `transformers` | **`MPL-2.0 AND MIT`** | **Weak copyleft** | PyPI `license` + upstream `tqdm/tqdm` `LICENCE` |
| `transformers` | `5.25.0` | via `mlx-audio` | `Apache-2.0` | Permissive | PyPI `license` |
| `truststore` | `0.10.5` | via `httpx2` | `MIT` | Permissive | PyPI `license_expression` |
| `typer` | `0.29.3` | via `huggingface-hub`, `transformers` | `MIT` | Permissive | PyPI `license_expression` |
| `typing-inspection` | `0.4.5` | via `pydantic` | `MIT` | Permissive | PyPI `license_expression` |
| `urllib3` | `2.8.0` | via `requests` | `MIT` | Permissive | PyPI `license_expression` |

> **Note 2 (`tqdm==4.70.1` missing from `LICENSE.md`):** Upstream `tqdm/tqdm` `LICENCE` explicitly licenses Casper da Costa-Luis's contributions across all files (`*`) under **MPL-2.0** (with original contributions MIT), giving SPDX `MPL-2.0 AND MIT`. Like `certifi`, MPL-2.0 is file-level weak copyleft and fully compatible with MIT `src/`, but `LICENSE.md` line 32 currently omits `tqdm` when enumerating weak-copyleft transitive dependencies in `--extra qwen3`.

### 3.4 Optional CPU Fallback Extra (`--extra piper` — 7 Additional Packages; 5 Unique)

| Package | Version | Direct / Via | Verified License (SPDX) | Category | Primary Source |
| --- | --- | --- | --- | --- | --- |
| `flatbuffers` | `25.12.19` | via `onnxruntime` | `Apache-2.0` | Permissive | PyPI + `google/flatbuffers` GitHub license |
| `numpy` | `2.5.5` | via `onnxruntime` *(shared w/ `qwen3`)* | `BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0` | Permissive | PyPI `license_expression` + wheel `licenses/` |
| `onnxruntime` | `1.32.0` | via `piper-tts` | `MIT` | Permissive | PyPI + wheel `onnxruntime/LICENSE` |
| `packaging` | `26.4` | via `onnxruntime` *(shared w/ `qwen3`)* | `Apache-2.0 OR BSD-2-Clause` | Permissive | PyPI `license_expression` + wheel `licenses/` |
| `pathvalidate` | `3.3.1` | via `piper-tts` | `MIT` | Permissive | PyPI + wheel `licenses/LICENSE` |
| `piper-tts` | `1.8.0` | **Direct (`piper`)** | **`GPL-3.0-or-later`** *(embeds `espeak-ng` GPL-3.0+, plus `g2pW` Apache-2.0)* | **Strong copyleft (GPL)** | PyPI + wheel `licenses/COPYING` + `OHF-Voice/piper1-gpl` `COPYING` |
| `protobuf` | `7.36.2` | via `onnxruntime` | `BSD-3-Clause` | Permissive | PyPI + wheel `LICENSE` |

---

## 4. Dual-Licensing Coherence & Optional GPL Boundary (`REQ-LIC-02`, `REQ-LIC-04`)

### 4.1 Legal Coherence of MIT (`src/`) + CC BY-SA 4.0 (`.apkg`, `deck/` YAML, Docs, Visuals, Media)

**Verdict: Legally coherent with zero ShareAlike or copyleft incompatibilities.**

1. **Content & data composition under CC BY-SA 4.0:**
   - Wiktionary / Kaikki (`CC BY-SA 4.0`) + `wordfreq` data (`CC BY-SA 4.0`, incorporating SUBTLEX-DE under Brysbaert's any-purpose email grant) + Leipzig Corpora (`CC BY 4.0`, one-way compatible with CC BY-SA 4.0 per Creative Commons 4.0 compatibility rules) + Gemma 4 / Qwen3-TTS outputs (`Apache-2.0` models, unencumbered outputs) + original human/AI-assisted prose and visuals all combine validly into a single **CC BY-SA 4.0** release artifact (`.apkg`), tracked `deck/` YAML (`Card Source` / `Deck Order`), documentation, visuals, and bundled MP3 media.
   - None of the upstream components carry NonCommercial (`NC`) or NoDerivatives (`ND`) restrictions.
2. **Boundary between MIT `src/` and CC BY-SA 4.0 deck content:**
   - `src/anki_german/` consists of original Python build scripts and original Swiss A2 HTML/CSS card templates (`export_apkg.py`); it contains zero verbatim Wiktionary entries or CC BY-SA datasets.
   - Incorporating MIT-licensed template text from `export_apkg.py` into the compiled CC BY-SA 4.0 `.apkg` is expressly permitted by MIT (permissive one-way compatibility) and does **not** force `src/` to become CC BY-SA 4.0.
   - Conversely, running MIT scripts over CC BY-SA 4.0 input data produces CC BY-SA 4.0 output artifacts without imposing CC BY-SA 4.0 onto the scripts themselves.
3. **Weak-copyleft transitive dependencies (`frozendict` LGPL-3.0-only, `certifi` MPL-2.0, `tqdm` MPL-2.0 AND MIT):**
   - `anki-german` distributes only its own Python source code (no vendored copies or bundled binaries of dependencies; users install third-party wheels from PyPI via `uv sync`).
   - Even if a downstream user bundles `anki-german` with its dependencies into an application or container:
     - **LGPL-3.0-only (`frozendict`)**: Section 4 permits combining an unmodified LGPL-3.0 library dynamically with an MIT Application (retaining MIT on the Application) so long as the user can replace the LGPL library (trivially satisfied in Python virtual environments / standard wheel installs) and LGPL notice/source offer is preserved.
     - **MPL-2.0 (`certifi`, `tqdm`)**: Section 3.3 explicitly permits combining unmodified MPL-2.0 files into a Larger Work under MIT, provided the MPL-2.0 files themselves remain under MPL-2.0 with notices intact.
4. **External `ffmpeg` subprocess:**
   - `src/anki_german/audio.py` invokes `ffmpeg` strictly via `subprocess.run([FFMPEG_BIN, ...])` over standard input pipes — an arm's-length separate-process boundary (`fork`/`exec`), which under FSF's GPL FAQ does not create a derivative/combined work of `src/`, and MP3 audio outputs are not subject to `ffmpeg`'s license.

### 4.2 Legal & Practical Analysis of Optional `--extra piper` (`piper-tts`, GPL-3.0-or-later) (`REQ-LIC-04`)

#### Current Implementation Boundary
In `src/anki_german/audio.py` (lines 163–171, 191–193, 263–267):
- `piper-tts>=1.8.0` is declared in `pyproject.toml` under `[project.optional-dependencies] piper` and locked in `uv.lock`.
- `audio.py` performs a lazy **in-process Python `import`** (`from piper import PiperVoice`) and invokes `PiperVoice.load(...)` and `voice.synthesize(...)` directly inside the same Python process address space.
- Additionally, `audio.py` lines 1, 18–19, 79, and 300–387 still expose Piper as the module-level default voice/directory (`DEFAULT_VOICE_PATH = Path("data/voices/de_DE-thorsten_scratch-medium.onnx")`), which also conflicts with `REQ-CODE-03`.

#### Legal Analysis (Primary Sources: FSF GNU GPL FAQ & `OHF-Voice/piper1-gpl` `docs/LICENSING.md`)
1. **Synthesized MP3 audio outputs:** **Not covered by GPL-3.0.** Under FSF's GPL FAQ (*"Is there some way that I can GPL the output people get from use of my program?"*), program output is not covered by the GPL unless the output copies substantial portions of the GPL program's own code. Synthesizing German speech waveforms from CC0 ONNX weights produces data outputs unaffected by `piper-tts`'s GPL-3.0-or-later license.
2. **MIT `src/` distributed standalone (without `piper-tts`):** **Legally valid as MIT.** Distributing MIT-licensed Python source code on GitHub without bundling `piper-tts` does not convert `src/` to GPL-3.0.
3. **Combined Work when `--extra piper` IS installed and executed:** Under FSF's GPL FAQ (*"Mere aggregation"* / *"GPL plugins and modules"*), importing a GPL-3.0 library in-process (`from piper import PiperVoice`) and calling its Python APIs in shared memory forms a **single Combined Work** with `piper-tts`.
   - **Compatibility:** Because MIT is **GPL-3.0-compatible** (one-way), there is no legal *conflict* — distributing the combined environment (`anki-german` + `piper-tts`) is lawful **if and only if** the combined work as a whole is distributed under **GPL-3.0-or-later** (which preserves MIT on `src/`'s individual files while subjecting the distributed bundle to GPL-3.0-or-later compliance).
   - **Practical friction:** Keeping `piper-tts` in `pyproject.toml` and `uv.lock` means:
     1. Anyone running `uv sync --all-extras` or packaging a container with all extras pulls in a **GPL-3.0-or-later** runtime linked in-process.
     2. Automated SBOM / `uv.lock` license scanners (including enterprise/downstream auditors and CI gates) will flag `uv.lock` for containing a `GPL-3.0-or-later` entry unless explicitly filtered per-extra.
     3. Meanwhile, `Thorsten-Voice/Piper-Scratch` is **not** used in the shipped release `.apkg` (which ships Qwen3-TTS 1.7B, Apache 2.0), and Thorsten Müller's own model card labels `Piper-Scratch` *"experimental (v0.1)... pronunciation and stress of some words are noticeably weaker"*.

#### Evaluation of Alternatives for `REQ-LIC-04`

| Option | Legal Posture | Practical / Audio Trade-off | Recommendation |
| --- | --- | --- | --- |
| **A. Remove `--extra piper` & `piper-tts` completely from `pyproject.toml` / `uv.lock`** | **Cleanest possible:** `uv.lock` is **100% GPL/AGPL-free across every extra**; zero in-process GPL linking boundary anywhere in `src/`. | Release deck already uses Apache 2.0 `Qwen3-TTS-12Hz-1.7B` exclusively (`REQ-CODE-03`). Linux/CPU rebuilders can either use upstream PyTorch `Qwen/Qwen3-TTS-12Hz-1.7B-Base` (Apache 2.0) or keep an external TTS hook outside `uv.lock`. | **RECOMMENDED** |
| **B. Keep Piper CPU fallback via external `piper` CLI subprocess only (remove `piper-tts` from `pyproject.toml` / `uv.lock`)** | **Clean:** `uv.lock` becomes 100% GPL/AGPL-free; invoking an externally installed `piper` binary via `subprocess.run(["piper", ...])` establishes an arm's-length `fork`/`exec` pipe boundary identical to `ffmpeg` (separate program under FSF GPL FAQ). | Preserves fast CPU fallback for users who separately install `piper` CLI (`uvx`/`pipx`), while keeping zero GPL code in `uv.lock` and zero in-process GPL imports in `src/`. | **Strong runner-up** if CPU fallback must stay |
| **C. Replace `piper-tts` with a permissive CPU German TTS library (`sherpa-onnx`, `kokoro-onnx`)** | **Trap / Non-viable drop-in:** `k2-fsa/sherpa-onnx` v2.0+ is pure Apache 2.0 *only* because it **removed `espeak-ng` / `piper-phonemize` (GPL-3.0)**! Running Piper VITS German ONNX models still requires German IPA phonemization (which pulls `espeak-ng` GPL-3.0 back in unless a separate permissive German G2P lexicon is built). Kokoro-82M lacks native release-grade German support and also relies on `espeak-ng` fallback. | High engineering complexity for lower quality than Qwen3-TTS, without genuinely avoiding `espeak-ng` for Piper ONNX models. | **Not recommended** |
| **D. Retain opt-in `--extra piper` with in-process lazy import** | **Legally permissible** (MIT is one-way compatible with GPL-3.0+; audio outputs are not GPL), provided it is strictly non-default (`REQ-CODE-03`), clearly documented, and never bundled in release artifacts. | Leaves `GPL-3.0-or-later` inside `uv.lock`, requires per-extra exceptions in CI license scanners, and retains an unused experimental voice path (`v0.1`) in `audio.py`. | Acceptable only if Consensus Diagnosis rejects A and B |

---

## 5. Primary Source Index

1. **English Wiktionary Copyrights:** `https://en.wiktionary.org/wiki/Wiktionary:Copyrights` (queried via MediaWiki API)
2. **Kaikki.org German & Raw Data:** `https://kaikki.org/dictionary/German/`, `https://kaikki.org/dictionary/rawdata.html`
3. **`wiktextract` License:** `https://raw.githubusercontent.com/tatuylonen/wiktextract/master/LICENSE`
4. **`wordfreq` License, Notice, & README:** `https://raw.githubusercontent.com/rspeer/wordfreq/master/LICENSE.txt`, `https://raw.githubusercontent.com/rspeer/wordfreq/master/NOTICE.md`, `https://raw.githubusercontent.com/rspeer/wordfreq/master/README.md`
5. **`exquisite-corpus` German Source Manifest:** `https://raw.githubusercontent.com/LuminosoInsight/exquisite-corpus/master/Snakefile`
6. **Leipzig Corpora Collection:** `https://wortschatz.uni-leipzig.de/en/download/German` (Goldhahn, Eckart & Quasthoff, LREC 2012, CC BY 4.0)
7. **Google DeepMind Gemma 4 31B IT:** `https://huggingface.co/google/gemma-4-31B-it`, `https://ai.google.dev/gemma/docs/gemma_4_license`
8. **Qwen3-TTS 1.7B Upstream & MLX Quantizations:**
   - `https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base`
   - `https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign`
   - `https://huggingface.co/mlx-community/Qwen3-TTS-12Hz-1.7B-Base-8bit` (commit `e7dd0585652209fa0d7783659aad4e8a324de11c`)
   - `https://huggingface.co/mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign-8bit` (commit `f90d617701d9f7f4ca499291e0b57f2b3c2fd2ee`)
   - `https://raw.githubusercontent.com/QwenLM/Qwen3-TTS/main/LICENSE`
9. **Thorsten-Voice Piper-Scratch & `piper1-gpl`:**
   - `https://huggingface.co/Thorsten-Voice/Piper-Scratch` (commit `d3a970797980dbc61b50bba8852a1728426d46bc`)
   - `https://raw.githubusercontent.com/OHF-Voice/piper1-gpl/main/COPYING`
   - `https://raw.githubusercontent.com/OHF-Voice/piper1-gpl/main/docs/LICENSING.md`
   - `https://raw.githubusercontent.com/OHF-Voice/piper1-gpl/main/docs/COMMERCIAL_USE.md`
10. **PyPI JSON API & Upstream Package Licenses:** `https://pypi.org/pypi/<package>/<version>/json` for all 67 packages in `uv.lock`, plus upstream `tqdm/tqdm` `LICENCE`, `scipy/scipy` `LICENSES_bundled.txt`, `irmen/pyminiaudio` `LICENSE`, `spatialaudio/python-sounddevice` `LICENSE`, `ml-explore/mlx` `LICENSE`, `Blaizzy/mlx-audio` `LICENSE`, `huggingface/xet-core` `LICENSE`, and installed wheel `.dist-info` license texts (`locate`, `frozendict`, `certifi`, `wordfreq`, `onnxruntime`, `piper-tts`, `regex`, `protobuf`).
11. **Creative Commons Compatibility & Legal Code:** `https://creativecommons.org/licenses/by-sa/4.0/legalcode`, `https://creativecommons.org/faq/`
12. **FSF GNU GPL FAQ:** `https://www.gnu.org/licenses/gpl-faq.en.html`
