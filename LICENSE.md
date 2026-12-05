# License

## Deck Content, Evaluation Datasets, Documentation & Visuals — CC BY-SA 4.0

The compiled **German 5000: Roots First** Anki deck (`german-5000-roots-first.apkg`), tracked card source and ordering data (`deck/`, including `deck/cards/*.yaml` and `deck/order.yaml`), curated evaluation datasets and baselines (`evals/`, including `evals/golden/*.yaml` and `evals/baselines/*.yaml`), its lexicon ordering, morphological extracts, Wiktionary-grounded etymology stories, memory hooks, CEFR-graded example sentences, compiled card templates, bundled media, and repository documentation and visuals (`README.md`, `docs/`, including `docs/compound_wall.svg` and `docs/cards/*.png`) are licensed under the **Creative Commons Attribution-ShareAlike 4.0 International License (CC BY-SA 4.0)**.

- Human-readable summary: <https://creativecommons.org/licenses/by-sa/4.0/>
- Full legal code: <https://creativecommons.org/licenses/by-sa/4.0/legalcode>

Under the terms of CC BY-SA 4.0, you are free to:
- **Share** — copy and redistribute the material in any medium or format for any purpose, even commercially.
- **Adapt** — remix, transform, and build upon the material for any purpose, even commercially.

Under the following terms:
- **Attribution** — You must give appropriate credit (see [NOTICE.md](NOTICE.md) and [ATTRIBUTION.md](ATTRIBUTION.md)), provide a link to the license, and indicate if changes were made.
- **ShareAlike** — If you remix, transform, or build upon the material, you must distribute your contributions under the same license as the original (CC BY-SA 4.0).

> **Note on AI-assisted content & synthesized audio:** Original learner definitions, example sentences, stories, mnemonics, and disambiguation hints were generated with local `gemma-4-31b-it` (Apache 2.0 model) and verified by deterministic QA gates; bundled German audio was synthesized with `Qwen3-TTS-12Hz-1.7B` (Apache 2.0 model). To the extent copyright or *sui generis* database rights apply to those outputs or their selection and arrangement, they are released under **CC BY-SA 4.0** as part of the deck.

## Build Pipeline Source Code — MIT License

Copyright (c) 2026 Blake Caldwell

Permission is hereby granted, free of charge, to any person obtaining a copy of the Python build scripts and tooling in `src/` (including template-generation code in `src/anki_german/export_apkg.py`, collectively the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

> **Notes:**
> - Output decks produced by running the Software incorporate CC BY-SA 4.0 and CC BY 4.0 data from English Wiktionary (via Kaikki.org), `wordfreq` (including SUBTLEX-DE, OpenSubtitles, Google Books Ngrams, Wikipedia, Leeds Internet Corpus, ParaCrawl, and Twitter statistics — see [NOTICE.md](NOTICE.md) for verbatim upstream `wordfreq` notices), and the Leipzig Corpora Collection, and must therefore be distributed under **CC BY-SA 4.0** with the full attributions in [NOTICE.md](NOTICE.md) and [ATTRIBUTION.md](ATTRIBUTION.md).
> - All Python installations across `uv.lock` — default (`uv sync`), development (`uv sync --dev`), and release audio (`uv sync --extra qwen3`) — contain zero strong-copyleft (GPL/AGPL) dependencies (only permissive packages plus three weak-copyleft transitive dependencies: `frozendict` **LGPL-3.0-only** via `genanki`, `certifi` **MPL-2.0** via `httpx`/`requests`, and `tqdm` **MPL-2.0 AND MIT** via `--extra qwen3`).
