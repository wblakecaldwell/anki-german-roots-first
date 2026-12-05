# Release Requirements (ASD-STE100)

This specification defines the mandatory release requirements for **German 5000: Roots First** (`wblakecaldwell/anki-german-roots-first`). Every sentence states one testable rule in ASD-STE100 Simplified Technical English. All bolded domain terms follow [GLOSSARY.md](../GLOSSARY.md).

---

## 1. Audit and Verification Protocol (`REQ-AUD`)

| ID | Requirement | Verification |
| --- | --- | --- |
| `REQ-AUD-01` | Every AI issue diagnosis must pass **Consensus Diagnosis** with at least three independent agents in isolated contexts. | Wayfinder audit records |
| `REQ-AUD-02` | The audit team must include every Confirmed (3/3) finding in the remediation specification. | Wayfinder audit records |
| `REQ-AUD-03` | The audit team must escalate every Contested (2/3) finding to the maintainer with all three positions and evidence. | Wayfinder audit records |
| `REQ-AUD-04` | The audit team must drop Dismissed (1/3) findings unless a reproducible deterministic check proves the defect for 3-agent re-evaluation. | Wayfinder audit records |
| `REQ-AUD-05` | Three independent agents must verify the logic and output of every deterministic audit script before the team trusts its result. | Consensus Diagnosis |
| `REQ-AUD-06` | The audit team must treat prior items in `known-issues.md` as unverified hypotheses and confirm each item through **Consensus Diagnosis**. | Consensus Diagnosis |
| `REQ-AUD-07` | The release gate `verify-release` must require 100% pass (zero failures) on every deterministic invariant and must not allow 98% slack. | `verify-release` + `pytest` |

---

## 2. Vocabulary Selection and Frequency Accuracy (`REQ-VOC`)

| ID | Requirement | Verification |
| --- | --- | --- |
| `REQ-VOC-01` | The deck must contain exactly 5,000 **Core Entries**, excluding **Added Roots**. | Deterministic script + Consensus Diagnosis |
| `REQ-VOC-02` | The lexicon must exclude all cities, person names, brands, city/state demonyms, pure inflections, and Swiss `ss` duplicate spellings, allowing only the 5 major countries/continents (`Deutschland`, `Österreich`, `die Schweiz`, `Europa`, `Amerika`) alongside common-noun languages and holidays. | Deterministic script + Consensus Diagnosis |
| `REQ-VOC-03` | The lexicon must exclude rare common-noun homographs that inherit frequency from filtered proper names or verb inflections. | Deterministic script + Consensus Diagnosis |
| `REQ-VOC-04` | The lexicon must follow **Bundesdeutsch** orthography with `ß` and must exclude Austrian-only or Swiss-only headwords. | Deterministic script + Consensus Diagnosis |
| `REQ-VOC-05` | The 5,000 **Core Entries** must include 100% of closed A1 sets: 12 months, 7 weekdays, 4 seasons, numbers 0–20/tens/100/1000, basic colors, core pronouns, articles, prepositions, and modal verbs. | Deterministic script |
| `REQ-VOC-06` | The 5,000 **Core Entries** must achieve at least 95% lemma overlap with an independent Goethe A1+A2 core German word list. | Deterministic script + Consensus Diagnosis |
| `REQ-VOC-07` | Each headword's assigned part of speech and primary English gloss must match the dominant modern German sense that drives its corpus frequency. | Consensus Diagnosis |
| `REQ-VOC-08` | The lexicon and English glosses must contain zero profanity, zero slurs, zero hate speech, zero sexual vulgarities, and zero crude slang. | Deterministic filter + Consensus Diagnosis |
| `REQ-VOC-09` | Neutral medical, anatomical, historical, and news headwords that rank in the top 5,000 may remain only with strictly clinical or neutral glosses, while sexual-violence and self-harm headwords (`Vergewaltigung`, `Selbstmord`) must be excluded from the lexicon for strict **Classroom-Safe (PG)** (`REQ-CARD-05`) alignment. | Deterministic filter + Consensus Diagnosis |

---

## 3. Root Decomposition, Filtering, and Ordering (`REQ-ROOT`)

| ID | Requirement | Verification |
| --- | --- | --- |
| `REQ-ROOT-01` | The compound analyzer must break every non-opaque compound and derivation into valid modern German root lemmas and affixes from Wiktionary. | Deterministic script + Consensus Diagnosis |
| `REQ-ROOT-02` | The analyzer must preserve exact letter case and part of speech when it resolves every root part and measures its frequency. | Deterministic script + `pytest` |
| `REQ-ROOT-03` | Every **Added Root** must qualify as a **Promotable Root**: rank `<= 15,000` in case-preserving folded lemmas, active **Bundesdeutsch** status, and semantically transparent meaning. | Deterministic script + Consensus Diagnosis |
| `REQ-ROOT-04` | The deck must contain zero archaic, bound-only, case-inflated, or semantically drifted standalone **Added Roots**. | Deterministic script + Consensus Diagnosis |
| `REQ-ROOT-05` | The pipeline must decompose and schedule **Added Roots** recursively under the same **Promotable Root** and **Lead Time** rules as **Core Entries**. | Deterministic script + `pytest` |
| `REQ-ROOT-06` | Prerequisite chains must not exceed depth 2 inside positions `#0101`–`#0300` and must not exceed depth 3 across the entire deck. | Deterministic script |
| `REQ-ROOT-07` | The scheduler must keep positions `#0001`–`#0100` (**A1 Floor**) 100% free of promoted or added prerequisite roots. | `verify-release` |
| `REQ-ROOT-08` | Every promoted or added **Promotable Root** must appear with **Lead Time** `>= 80` cards before its first dependent compound or derivation. | `verify-release` |
| `REQ-ROOT-09` | The scheduler must shift early compounds past `#0180` when necessary to satisfy both **A1 Floor** and **Lead Time** `>= 80`. | `verify-release` + `pytest` |
| `REQ-ROOT-10` | Both `01 Recognition` and `02 Production` subdecks must preserve exact topological order and `cards.due` parity with **Deck Order**. | `verify-release` |
| `REQ-ROOT-11` | **Deck Order** (`deck/order.yaml`) must pass 100% automated invariant verification across all cards, 3-agent **Consensus Diagnosis** review of all final **Added Roots** and `#0001`–`#0300` (escalating only 2/3 splits), and maintainer review of the final **Added Roots** list with an `order_sha256` sign-off stamp enforced by `verify-release`. | Automated invariants + Consensus Diagnosis + Maintainer sign-off |
| `REQ-ROOT-12` | The CLI must provide a command (`inspect-order --with-compounds`) that prints a denormalized view listing each root alongside its dependent compounds, positions, and **Lead Time**. | CLI test + `pytest` |

---

## 4. Card Linguistic Accuracy, Taste, and Etymology (`REQ-CARD`)

| ID | Requirement | Verification |
| --- | --- | --- |
| `REQ-CARD-01` | Every card must use consistent US English spelling and idioms in `Definition` and `ExampleEN`. | Consensus Diagnosis |
| `REQ-CARD-02` | Every card must display a grammatical **Bundesdeutsch** headword, article, plural, gender, and genitive or declension label (including definite adjectival nouns and `die` for plural-only nouns). | Deterministic script + Consensus Diagnosis |
| `REQ-CARD-03` | Secondary noun senses must not erase valid plurals or convert countable nouns into `plural-only` or `uncountable`. | Deterministic script + `pytest` |
| `REQ-CARD-04` | Every verb conjugation table and pronoun/article case table must match standard **Bundesdeutsch** morphology from Wiktionary with zero missing or ungrammatical forms. | Deterministic script + Consensus Diagnosis |
| `REQ-CARD-05` | Every `ExampleDE` and `ExampleEN` must satisfy **Classroom-Safe (PG)**: zero profanity, slurs, sexual content, graphic violence, self-harm, or partisan politics. | Deterministic filter + Consensus Diagnosis |
| `REQ-CARD-06` | Every `ExampleDE` must be idiomatic **Bundesdeutsch** with valid capitalization, valid punctuation, valid valency/reflexives, and the exact target word bolded. | `verify-release` + Consensus Diagnosis |
| `REQ-CARD-07` | Inseparable verbs in `ExampleDE` must not appear as detached separable-prefix verbs, and non-separable cards must not bold unrelated extra words. | `verify-release` + `pytest` |
| `REQ-CARD-08` | Every `ExampleDE` must obey its rank CEFR word-count ceiling (`<= 7` for `<= 500`, `<= 10` for `<= 1500`, `<= 13` for `<= 3000`, `<= 16` for `3001+`) and contain balanced HTML only. | `verify-release` |
| `REQ-CARD-09` | Every compound or derivation with an **Excluded Root** must include a non-empty, Wiktionary-verified `Story & Etymology` and non-blank glosses for all parts in `PartsHTML`. | `verify-release` + Consensus Diagnosis |
| `REQ-CARD-10` | Each **Excluded Root** explanation must state three elements: the historical or bound root, its literal meaning, and its connection to the modern word. | Consensus Diagnosis |
| `REQ-CARD-11` | Each **Excluded Root** explanation must stay within 1–2 sentences and `<= 40` words in plain English, with zero raw Markdown and zero Proto-Indo-European/Proto-Germanic reconstructions. | Deterministic script + Consensus Diagnosis |
| `REQ-CARD-12` | `PartsHTML` must display prefixes to the left of roots and must contain zero raw Wiktionary template syntax (`grc:`, `la:`, `fr:`, unhyphenated affixes). | `verify-release` + `pytest` |
| `REQ-CARD-13` | `PrerequisiteFor` must display final queue positions from **Deck Order**, not raw frequency ranks. | `verify-release` |
| `REQ-CARD-14` | Cards with empty `Story` must also have empty `StorySource`. | `verify-release` |
| `REQ-CARD-15` | Production fronts (`02 Production`) must hide noun gender color, gender labels, and `PrerequisiteFor`, and `DisambigHint` must never leak the target word, a compound containing the target, noun gender, or a redundant POS label. | `verify-release` + `pytest` |

---

## 5. German Speech and Audio Verification (`REQ-AUDI`)

| ID | Requirement | Verification |
| --- | --- | --- |
| `REQ-AUDI-01` | Every card must bundle valid, non-empty word and sentence MP3 files with zero missing, orphan, silent, clipped, or truncated clips. | `verify-release` + acoustic script |
| `REQ-AUDI-02` | A 100% local German ASR pipeline (zero cloud audio upload) must transcribe all 100% of bundled word and sentence MP3 clips. | Local ASR script |
| `REQ-AUDI-03` | Every word MP3 must match its normalized German article and headword under local ASR (with an explicit, audited homophone allowlist); every mismatch must be flagged for inspection. | Local ASR script + Consensus Diagnosis |
| `REQ-AUDI-04` | Every sentence MP3 with normalized `WER > 0` under local ASR must be flagged for inspection. | Local ASR script + Consensus Diagnosis |
| `REQ-AUDI-05` | The shipped release `.apkg` must contain zero confirmed pronunciation errors, wrong gender articles, garbles, truncations, or English-accent artifacts. | Local ASR + targeted inspection |
| `REQ-AUDI-06` | Dual-separability verb pairs (`umgehen`, `wiederholen`, `überlegen`, `übersetzen`) must hash to distinct word MP3 filenames keyed by separability and pass stress verification. | `verify-release` + targeted inspection |
| `REQ-AUDI-07` | Audio cache keys must include normalized text, separability (for verbs), voice ID, TTS model ID, tempo, and reference audio hash. | `pytest` |
| `REQ-AUDI-08` | `prepare_tts_text` must not append duplicate trailing periods after closing quotation marks or punctuation. | `pytest` |
| `REQ-AUDI-09` | The Qwen3 reference voice (`qwen3_ref_b1_teacher.wav`, `.txt`, and VoiceDesign prompt/script) must be reproducible from a fresh clone with verified SHA-256 checksums. | Fresh-clone verification |

---

## 6. Card Source and Deck Order YAML Architecture (`REQ-SRC`)

| ID | Requirement | Verification |
| --- | --- | --- |
| `REQ-SRC-01` | The repository must track canonical card data in alphabetically sharded YAML files (`deck/cards/*.yaml`, **Card Source**), sorted deterministically by `canonical_key`. | Schema check + `pytest` |
| `REQ-SRC-02` | The repository must track canonical queue sequence in `deck/order.yaml` (**Deck Order**), listing roots in their scheduled positions. | Schema check + `verify-release` |
| `REQ-SRC-03` | **Card Source** YAML must store clean, structured human-editable fields (conjugation maps, case tables, parts lists, plain text) and must contain zero raw HTML table/pill markup. | Schema check + `pytest` |
| `REQ-SRC-04` | The pipeline must retire `data/clean_content_cache.db` so **Card Source** and **Deck Order** are the sole canonical source of truth for content, audio synthesis, packaging, and verification. | Code audit + `pytest` |
| `REQ-SRC-05` | Default content-generation runs must operate additively: they must generate only missing `canonical_key`s into **Card Source** and must never overwrite existing YAML cards. | `pytest` |
| `REQ-SRC-06` | Re-running `build-plan` must not silently overwrite a frozen **Deck Order** (`deck/order.yaml`) unless the user passes an explicit update flag. | `pytest` |
| `REQ-SRC-07` | The CLI must provide an interactive Rich terminal `--regenerate` workflow that generates 3 fresh candidates per card, displays the current card alongside the 3 candidates, and lets the user pick a candidate, keep the original, generate 3 more, or exit. | CLI test + manual verification |
| `REQ-SRC-08` | Optional deterministic Wiktionary refreshes (`--refresh-grammar`) must skip every field listed in a card's `locked_fields` list. | `pytest` |
| `REQ-SRC-09` | `generate-audio` must read German text directly from **Card Source** and synthesize only MP3 files whose content hash is absent from cache. | `pytest` |
| `REQ-SRC-10` | Offline CI checks must validate **Card Source** and **Deck Order** on every GitHub PR without requiring an LLM, GPU, or network download. | `pytest` + CI workflow |

---

## 7. Pipeline Code, Methodology, and Testing (`REQ-CODE`)

| ID | Requirement | Verification |
| --- | --- | --- |
| `REQ-CODE-01` | Every stage in `src/anki_german/` must undergo deep methodology and implementation inspection under **Consensus Diagnosis**. | Consensus Diagnosis |
| `REQ-CODE-02` | Every heuristic, threshold, regex, and pipeline stage in `src/anki_german/` must match `docs/TECHNICAL.md` with zero undocumented behavior or stale citations. | Consensus Diagnosis |
| `REQ-CODE-03` | The CLI audio commands, defaults, and help text must target the shipped Apache 2.0 `Qwen3-TTS` release voice exclusively. | CLI test + code audit |
| `REQ-CODE-04` | The repository must include a deterministic offline `tests/` suite runnable via `uv run pytest` covering every pipeline stage, every invariant in this specification, and every confirmed defect class. | `uv run pytest` |
| `REQ-CODE-05` | `repo/` and the built `.apkg` must contain zero content or code copied from the out-of-scope `tainted/` directory. | Clean-room scan + Consensus Diagnosis |
| `REQ-CODE-06` | `pytest-cov` must enforce at least 85% overall line coverage across `src/anki_german/` and at least 90% line coverage on every deterministic core module (`wiktionary.py`, `vocab.py`, `compounds.py`, `order.py`, `verify.py`, and the YAML loader/validator), plus at least one regression test per confirmed defect. | `uv run pytest --cov` |
| `REQ-CODE-07` | A GitHub Actions workflow (`.github/workflows/ci.yml`) must run on every `push` and every `pull_request` using standard CPU runners and fail on any pytest/coverage failure, **Card Source**/**Deck Order** invariant violation, `ruff` violation, stale repo URL, or strong-copyleft GPL/AGPL dependency anywhere across `uv.lock` (all extras), with wheel-`LICENSE` verification for `locate==1.1.1` (verbatim MIT despite erroneous PyPI Trove classifier). | GitHub Actions CI + `pytest` |
| `REQ-CODE-08` | Every PR to `main` must pass a commit-pinned `local-hardware-verify` status posted by local `anki-german verify-pr <PR#>` (Tier 0 offline-only for non-audio/non-pipeline PRs, Tier 1 Qwen3+ASR on changed cards, Tier 2 smoke tests with `--allow-code-changes` for `audio.py`, `asr.py`, `assets/voices/*`, `enrich.py`, `regenerate.py`, `mnemonics.py`, `eval_engine.py`, `eval_judge.py`, and `evals/prompts/*`) along with a sticky PR findings comment, without using a persistent self-hosted runner. | CLI test + GitHub status check |

---

## 8. Licensing, Provenance, and Release Hygiene (`REQ-LIC`)

| ID | Requirement | Verification |
| --- | --- | --- |
| `REQ-LIC-01` | The audit team must independently verify upstream license terms for every dataset, AI/TTS model, and direct or transitive Python dependency in `uv.lock` against primary upstream sources. | Research + Consensus Diagnosis |
| `REQ-LIC-02` | Dual licensing (**MIT** for `src/`; **CC BY-SA 4.0** for the `.apkg`, `deck/` YAML, `evals/`, docs, visuals, and bundled media) must contain zero legal or ShareAlike incompatibilities across all included components. | Consensus Diagnosis |
| `REQ-LIC-03` | Default installs (`uv sync`) and release audio installs (`uv sync --extra qwen3`) must contain zero strong-copyleft (GPL/AGPL) dependencies. | `uv.lock` license scan |
| `REQ-LIC-04` | Apache 2.0 `Qwen3-TTS-12Hz-1.7B` must be the sole built-in TTS backend; `pyproject.toml`, `uv.lock`, `src/`, CLI options, and docs must contain zero `--extra piper`, `piper-tts`, or Piper backend code. | `uv.lock` license scan + `pytest` |
| `REQ-LIC-05` | All 8 required upstream attributions with clickable links (Wiktionary/Kaikki, `wordfreq`, SUBTLEX-DE, OpenSubtitles, Google Books Ngrams, Leipzig, Qwen3-TTS, Gemma 4) must appear accurately in `NOTICE.md`, `ATTRIBUTION.md`, and the `.apkg` deck description (with `LICENSE.md` cross-referencing `NOTICE.md` for `wordfreq` sub-sources), and per-card `.source-line` footers must be removed completely. | Deterministic check + `pytest` |
| `REQ-LIC-06` | All tracked files, docs, and `.apkg` metadata must reference `wblakecaldwell/anki-german-roots-first` and contain zero stale `wblakecaldwell/anki-german` URLs. | Deterministic grep + `verify-release` |
| `REQ-LIC-07` | The public release git history must contain zero inaccurate prior license claims or clean-room violations. | Git history audit |

---

## 9. Documentation Architecture and Parity (`REQ-DOC`)

| ID | Requirement | Verification |
| --- | --- | --- |
| `REQ-DOC-01` | Documentation must follow the three-audience split: **Learners** (`README.md`, `docs/STUDY_GUIDE.md`, `docs/ROOT_ORDER.md`), **Developers and Auditors** (`docs/TECHNICAL.md`, `docs/REQUIREMENTS.md`, `GLOSSARY.md`, `docs/adr/`), and **Legal and Compliance** (`LICENSE.md`, `NOTICE.md`, `ATTRIBUTION.md`). | Consensus Diagnosis |
| `REQ-DOC-02` | Learner documentation must not expose internal pipeline code details, and technical documentation must stay accurate for contributors and auditors. | Consensus Diagnosis |
| `REQ-DOC-03` | Every metric, card count, lead-time figure, example card, chart (`docs/compound_wall.svg`), and screenshot (`docs/cards/*.png`) across all docs must match the shipped `.apkg` with zero contradictions. | Deterministic check + Consensus Diagnosis |
| `REQ-DOC-04` | All Markdown tables, links, line citations, and SVG panels in repository docs must render cleanly without broken syntax or truncated data ranges. | Markdown/SVG audit + Consensus Diagnosis |
| `REQ-DOC-05` | The repository must maintain `docs/ROOT_ORDER.md` covering every **Promoted Root**, **Added Root**, delayed early **Core Entry**, and **Excluded Root**. Each entry must list its queue position or deck status, original or corpus rank, exclusion reason, and dependent cards. | `generate-root-order-doc` + `pytest` |
| `REQ-DOC-06` | An offline `pytest` check must verify exact byte-for-byte parity between `docs/ROOT_ORDER.md` and the deterministic generator output from **Card Source** and **Deck Order**. | `pytest` |
