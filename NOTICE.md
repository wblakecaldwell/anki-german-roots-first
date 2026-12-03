# Third-Party Notices & Data Attribution

Every data element in the compiled **German 5000: Roots First** Anki deck (`german-5000-roots-first.apkg`) is sourced exclusively from **CC BY-SA 4.0**, **CC BY 4.0**, **Apache 2.0**, **CC0 1.0**, or freshly generated original content. The compiled deck and bundled media are distributed under **CC BY-SA 4.0**.

---

## 1. English Wiktionary via Kaikki.org (CC BY-SA 4.0 / GFDL)

- **Source:** English Wiktionary contributors (<https://en.wiktionary.org/>), extracted as structured JSONL by Tatu Ylonen's `wiktextract` / Kaikki.org (<https://kaikki.org/dictionary/German/>).
- **Citation:** Tatu Ylonen (2022). *Wiktextract: Wiktionary as Machine-Readable Structured Data.* Proceedings of the 13th Conference on Language Resources and Evaluation (LREC 2022), pp. 1317–1325.
- **License:** Dual-licensed under Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0, <https://creativecommons.org/licenses/by-sa/4.0/>) and GNU Free Documentation License (GFDL); used and redistributed here under **CC BY-SA 4.0**.
- **Modifications made:** Filtered out pure inflection-only entries, archaic/dialectal/regional variants, and non-learner noise; extracted structured German noun morphology (gender, genitive, plural, pluralia tantum, uncountable, N-Deklination), verb separability and conjugation tables, comparative/superlative forms, Standard German IPA, glosses, and etymology templates/text; used verbatim etymology excerpts as grounding context for learner-facing stories.

---

## 2. `wordfreq` by Robyn Speer (CC BY-SA 4.0 data / Apache 2.0 code)

- **Author & Citation:** Robyn Speer (2022). *rspeer/wordfreq: v3.0* (v3.0.2). Zenodo. <https://doi.org/10.5281/zenodo.7199437> · <https://github.com/rspeer/wordfreq>
- **License:** Code under Apache License 2.0; included frequency data files under Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0), <https://creativecommons.org/licenses/by-sa/4.0/>.
- **Modifications made:** Combined `wordfreq` German Zipf frequencies with case-preserving Leipzig Corpora counts to rank the top 5,000 modern German lemmas and gate compound prerequisite promotion (`Zipf >= 3.0`).

### Upstream `wordfreq` License & Data Notices (from `wordfreq==3.1.1` / `rspeer/wordfreq`)

> `wordfreq` is freely redistributable under the Apache license (see `LICENSE.txt`), and it includes data files that may be redistributed under a Creative Commons Attribution-ShareAlike 4.0 license (<https://creativecommons.org/licenses/by-sa/4.0/>).
>
> Robyn Speer must be credited as Robyn Speer (not by any other name) on derivative and academic work.
>
> `wordfreq` contains data extracted from Google Books Ngrams (<http://books.google.com/ngrams>) and Google Books Syntactic Ngrams (<http://commondatastorage.googleapis.com/books/syntactic-ngrams/index.html>). The terms of use of this data are:
>
>     Ngram Viewer graphs and data may be freely used for any purpose, although
>     acknowledgement of Google Books Ngram Viewer as the source, and inclusion
>     of a link to http://books.google.com/ngrams, would be appreciated.
>
> `wordfreq` also contains data derived from the following Creative Commons-licensed sources:
>
> - The Leeds Internet Corpus, from the University of Leeds Centre for Translation Studies (<http://corpus.leeds.ac.uk/list.html>)
> - Wikipedia, the free encyclopedia (<http://www.wikipedia.org>)
> - ParaCrawl, a multilingual Web crawl (<https://paracrawl.eu>)
>
> It contains data from OPUS OpenSubtitles 2018 (<http://opus.nlpl.eu/OpenSubtitles.php>), whose data originates from the OpenSubtitles project (<http://www.opensubtitles.org/>) and may be used with attribution to OpenSubtitles.
>
> It contains data from various SUBTLEX word lists: SUBTLEX-US, SUBTLEX-UK, SUBTLEX-CH, SUBTLEX-DE, and SUBTLEX-NL, created by Marc Brysbaert et al. (see citations below) and available at <http://crr.ugent.be/programs-data/subtitle-frequencies>.
>
> I (Robyn Speer) have obtained permission by e-mail from Marc Brysbaert to distribute these wordlists in wordfreq, to be used for any purpose, not just for academic use, under these conditions:
>
> - Wordfreq and code derived from it must credit the SUBTLEX authors.
> - It must remain clear that SUBTLEX is freely available data.
>
> These terms are similar to the Creative Commons Attribution-ShareAlike license.
>
> Some additional data was collected by a custom application that watches the streaming Twitter API, in accordance with Twitter's Developer Agreement & Policy. This software gives statistics about words that are commonly used on Twitter; it does not display or republish any Twitter content.

*SUBTLEX-DE citation:* Brysbaert, M., Buchmeier, M., Conrad, M., Jacobs, A. M., Bölte, J., & Böhl, A. (2011). The word frequency effect: A review of recent developments and implications for the choice of frequency estimates in German. *Experimental Psychology*, 58, 412–424.

---

## 3. Leipzig Corpora Collection (CC BY 4.0)

- **Source:** Leipzig Corpora Collection / Wortschatz Leipzig, Leipzig University (<https://wortschatz.uni-leipzig.de/en/download/German>).
- **Datasets used:**
  - `deu_mixed-typical_2011_1M` (`deu_mixed-typical_2011_1M-words.txt`, 65% weight)
  - `deu_news_2024_1M` (`deu_news_2024_1M-words.txt`, 35% weight)
- **Citation:** D. Goldhahn, T. Eckart & U. Quasthoff (2012): *Building Large Monolingual Dictionaries at the Leipzig Corpora Collection: From 100 to 200 Languages.* Proceedings of the 8th International Language Resources and Evaluation (LREC'12), pp. 759–765.
- **License:** Creative Commons Attribution 4.0 International (CC BY 4.0), <https://creativecommons.org/licenses/by/4.0/>.
- **Modifications made:** Extracted case-preserving German word frequency counts (`*-words.txt` only; zero corpus sentences read, prompted, or redistributed), folded case-sensitive inflections into base lemmas, and combined with `wordfreq` to disambiguate capitalized German nouns from lowercase words.

---

## 4. Bundled German TTS Audio — Qwen3-TTS 1.7B (Apache 2.0 Model; Audio Distributed Under CC BY-SA 4.0)

- **Voice Models:** Alibaba Qwen Team's `Qwen3-TTS-12Hz-1.7B` family, quantized for Apple Silicon MLX via `mlx-community`:
  - Synthesis model: [`mlx-community/Qwen3-TTS-12Hz-1.7B-Base-8bit`](https://huggingface.co/mlx-community/Qwen3-TTS-12Hz-1.7B-Base-8bit) (pinned commit `e7dd0585652209fa0d7783659aad4e8a324de11c`)
  - Reference voice design: [`mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign-8bit`](https://huggingface.co/mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign-8bit) (pinned commit `f90d617701d9f7f4ca499291e0b57f2b3c2fd2ee`)
- **Reference Voice Clip:** Synthesized natively via `VoiceDesign` (zero third-party speaker recordings), locked to `qwen3_ref_b1_teacher.wav` (SHA-256: `a30dc755fc6e20afe0a75aa260d9b1806f8dedee46a258a673553627a0037dda`) for consistent speaker timbre across all bundled clips.
- **Model License:** Apache License 2.0 (<https://www.apache.org/licenses/LICENSE-2.0>). Bundled MP3 files are distributed as part of the deck under **CC BY-SA 4.0**.
- **Synthesis & Post-Processing:** `mlx-audio==0.6.9` (MIT License) + `ffmpeg` (invoked as external subprocess; single-pass pitch-preserving `atempo=0.80` learner pace, fixed calibrated gain `+1.4 dB`, limiter `0.95`, 40 ms lead-in, 150 ms trailing pad, 22.05 kHz mono 32 kbps MP3).

### Optional CPU Fallback Voice — Thorsten-Voice Piper-Scratch (CC0 1.0 Voice / Optional GPL-3.0+ Runtime)

- **Voice Model:** `Thorsten-Voice/Piper-Scratch` — `de_DE-thorsten_scratch-medium` (supported via optional `uv sync --extra piper` and `uv run --extra piper anki-german generate-audio --backend piper` for fast CPU-only rebuilds; **not** used in the shipped Qwen3 release deck).
- **Training Lineage:** Trained 100% from scratch on Thorsten Müller's CC0 German voice dataset (no non-commercial checkpoint lineage).
- **HuggingFace Repository:** <https://huggingface.co/Thorsten-Voice/Piper-Scratch>
- **Pinned Commit Hash:** `d3a970797980dbc61b50bba8852a1728426d46bc`
- **File SHA-256 Checksums:**
  - `de_DE-thorsten_scratch-medium.onnx`: `96704e8b515096e84662182599e6c955eb3c5a10341b15619c18eff92ef83f75`
  - `de_DE-thorsten_scratch-medium.onnx.json`: `d5909431612ff35daa899ed89c26fffa0de037a64559a9e4aecd80c7fddb9c41`
- **Voice License:** Creative Commons Zero v1.0 Universal (CC0 1.0 Public Domain Dedication), <https://creativecommons.org/publicdomain/zero/1.0/>.
- **Optional Synthesis Runtime:** `piper-tts>=1.8.0` (`OHF-Voice/piper1-gpl`, **GPL-3.0-or-later**, embeds `espeak-ng` GPL-3.0+; installed only when opting into `--extra piper`; synthesized MP3 audio outputs are not subject to GPL) + `ffmpeg` (fixed calibrated gain `-1.9 dB`, limiter `0.95`, 22.05 kHz mono 32 kbps MP3).

---

## 5. Original Generated Learner Content (CC BY-SA 4.0)

- **Generation Model:** Google DeepMind's [`gemma-4-31b-it`](https://huggingface.co/google/gemma-4-31B-it) (Apache License 2.0, <https://www.apache.org/licenses/LICENSE-2.0>), run locally with thinking disabled and deterministic QA verification gates.
- **Content & Licensing:** Concise learner English definitions, original CEFR-graded German/English example sentences, Wiktionary-grounded etymology stories, memory hooks, synonym disambiguation hints, and Swiss A2 card templates were freshly generated for this project and are released under **CC BY-SA 4.0**.
