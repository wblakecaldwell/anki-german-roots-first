# Technical Implementation (`anki-german`)

`anki-german` compiles a **5,141-note (10,273-card), 100% clean-room Bundesdeutsch frequency Anki deck** from git-tracked **Card Source** YAML shards (`deck/cards/a.yaml`–`z.yaml`) and a signed **Deck Order** manifest (`deck/order.yaml`) through a resumable CLI pipeline (`30,896` lines of Python across 18 modules in `src/anki_german/`).

**Core engineering thesis:** *Deterministic data, morphology, and graph compilers own everything factual; the local LLM is sandboxed strictly inside deterministic verification gates for learner prose.* Grammar tables, noun genders, verb separability, case-preserving frequency ranks, prerequisite DAG ordering, audio gain, local German ASR verification, card templates, and zero-slack release verification never rely on unverified LLM output.

### Developer & Auditor Documentation Hub

All bolded domain terms follow [GLOSSARY.md](../GLOSSARY.md) (strictly enforced across Developer & Auditor docs; Learner prose in `README.md`, `docs/STUDY_GUIDE.md`, and `docs/ROOT_ORDER.md` is exempt):

- **[Release Requirements (ASD-STE100)](REQUIREMENTS.md)** — Testable v1.0 requirements (`REQ-AUD`, `REQ-VOC`, `REQ-ROOT`, `REQ-CARD`, `REQ-AUDI`, `REQ-SRC`, `REQ-CODE`, `REQ-LIC`, `REQ-DOC`)
- **[Domain Glossary](../GLOSSARY.md)** — Canonical project vocabulary (**Core Entry**, **Bundesdeutsch**, **Classroom-Safe (PG)**, **A1 Floor**, **Lead Time**, **Promotable Root**, **Promoted Root**, **Added Root**, **Excluded Root**, **Card Source**, **Deck Order**, **Consensus Diagnosis**, **Golden Set**, **Cross-Model Judge**, **Judge Panel**, **Calibration Gate**, **Memory Hook**, **Grounded Hook**, **Vivid Scene**, **Gender Anchor**)
- **[Root Order Reference](ROOT_ORDER.md)** — Deterministically generated learner reference doc (`root_order_doc.py::render_root_order_doc`, `cli.py::generate_root_order_doc_cmd`) listing all **Promoted Roots**, **Added Roots**, delayed early **Core Entries**, and **Excluded Roots** (`REQ-DOC-05`, `REQ-DOC-06`)
- **[ADR-0001: YAML Source of Truth](adr/0001-yaml-source-of-truth.md)** — Alphabetically sharded `deck/cards/*.yaml` + `deck/order.yaml` retiring SQLite intermediate stores
- **[ADR-0002: Strict 80-Card Lead Time & A1 Floor](adr/0002-strict-lead-time-and-a1-floor.md)** — Simultaneous `#0001`–`#0100` **A1 Floor** freeze and strict `>= 80` **Lead Time** everywhere
- **[ADR-0003: 100% Local Cross-Model Evaluation Framework](adr/0003-local-cross-model-eval-framework.md)** — Three-layer local evaluation harness over immutable `data/eval/` artifacts and **CC BY-SA 4.0** **Golden Sets** (`evals/golden/*.yaml`)
- **[ADR-0004: Three-Lane Memory Hooks & Dedicated Local Pipeline](adr/0004-multi-lane-memory-hooks.md)** — Dedicated 100% local-AI **Memory Hook** generator (`mnemonics.py`, `anki-german generate-mnemonics`), flat 3-lane **Card Source** fields (`mnemonic`, `hook_vivid`, `hook_gender`), and backwards-compatible 26-field pure HTML+CSS Anki templates
- **[Agent Evaluation Runbook](agents/eval-workflow.md)** — Step-by-step decision trees (linked from [AGENTS.md](../AGENTS.md)) for **Calibration Gate** setup, three-lane **Memory Hook** evals, prompt/model experiments, Blind A/B reviews, baseline promotion, and `verify-pr`
- **[Licensing & Provenance](../LICENSE.md)** — Dual licensing (**MIT** for `src/`; **CC BY-SA 4.0** for `deck/`, `evals/`, `.apkg`, docs, visuals, and bundled media), full third-party notices in [NOTICE.md](../NOTICE.md) and [ATTRIBUTION.md](../ATTRIBUTION.md)

| Metric | Verified v1.0 Release Value (`data/german-5000-roots-first.apkg`) |
| --- | --- |
| Codebase | `30,896` LOC across `18` modules (`src/anki_german/*.py`), Python 3.12+, **MIT** |
| Source of truth | `26` YAML shards (`deck/cards/a.yaml`–`z.yaml`) + signed `deck/order.yaml` (`order_sha256` verified) |
| Deck artifact | `91.93 MiB` (`5,141` notes · `10,273` cards · `10,261` Qwen3-TTS `0.80x` MP3s = `89.53 MiB`) |
| Subdecks | `::01 Recognition` (`5,141`, `due 1..5141`) · `::02 Production` (`5,132`, `due 1..5132`) |
| Prerequisite ordering | `403` raw frequency inversions -> **`0` violations** (`5,000` **Core Entries** [`257` pulled forward] + `141` **Added Roots**) |
| **Lead Time** to first dependent | Strict minimum **`80` cards**, median **`93` cards** (`IQR 90–96`, range `80–106` across `398` promoted/added roots; **`0` sub-80 violations**; **A1 Floor** `#0001`–`#0100` 100% untouched) |
| Content & audio verification | **`0` failures (0.0% slack)** across `verify-release`, 100% local MLX German ASR (`10,261 / 10,261` clips), `3,988` Wiktionary-verified stories (`0` unverified) |
| Disambiguation & tables | `668` synonym clusters (`1,540` `DisambigHint` pills) · `1,082` deterministic grammar tables · `425` mnemonics (`8.3%`) · `1,868` parts breakdowns (`161` with **Excluded Roots**) |
| Licensing | `src/`: **MIT** · `deck/`, `evals/`, `.apkg`, docs, visuals & bundled media: **CC BY-SA 4.0** · zero GPL/AGPL across all of `uv.lock` |

---

## 1. System Architecture & Clean-Room Boundaries

Canonical **Card Source** (`deck/cards/*.yaml`) and **Deck Order** (`deck/order.yaml`) live in git under **CC BY-SA 4.0** ([ADR-0001](adr/0001-yaml-source-of-truth.md)). Heavy raw corpora, local lookup indexes (`data/wiktionary_v2.db`), audio synthesis caches (`data/audio_cache_qwen3_080x/`), and packaged `.apkg` artifacts live under `data/` (gitignored) and are written atomically (`*.tmp` -> `os.replace()`).

```mermaid
flowchart TD
    K["kaikki-german.jsonl.gz\n(CC BY-SA 4.0)"] --> S1A["Stage 1a: index-wiktionary\n(wiktionary.py)"]
    S1A --> WDB[("data/wiktionary_v2.db\n110,803 entries · 269,531 form_of\n161.52 MiB")]

    WF["wordfreq 3.1.1\n(65% weight · SUBTLEX-DE + web)"] --> S1B["Stage 1b: build-plan\n(vocab.py + compounds.py + order.py)"]
    LP["Leipzig 1M mixed 2011 (65%)\n+ news 2024 (35%) · 35% weight"] --> S1B
    WDB --> S1B
    S1B --> ORD["deck/order.yaml\n(Signed Deck Order · 5,141 entries\norder_sha256 verified)"]

    ORD --> S2["Stage 2: generate-content / regenerate / generate-mnemonics\n(enrich.py + regenerate.py + mnemonics.py · gemma-4-31b-it)\n6-key core lexicography + 3-lane Memory Hooks + Deterministic QA"]
    WDB --> S2
    S2 --> YAML["deck/cards/a.yaml .. z.yaml\n(Canonical Card Source · zero HTML\nstructured morphology + coupled blocks)"]

    YAML --> S3["Stage 3: generate-audio + verify-audio\n(audio.py + asr.py · Qwen3-TTS 0.80x)\n6-dim hash + MLX German Whisper ASR"]
    ORD --> S3
    REF["assets/voices/qwen3_ref_b1_teacher.wav\n(Committed VoiceDesign ref + SHA-256)"] --> S3
    S3 --> MP3["data/audio_cache_qwen3_080x/\n10,261 verified MP3s (89.53 MiB)"]

    YAML --> S4["Stage 4a: package-apkg\n(export_apkg.py)\ngenanki.write_to_db + streaming ZIP_STORED"]
    ORD --> S4
    MP3 --> S4
    S4 --> APKG["data/german-5000-roots-first.apkg\n(91.93 MiB)"]

    APKG --> VER["Stage 4b: verify-release\n(verify.py · 0.0% slack)\nRec + Prod DB, media, DAG & content audit"]
    YAML --> VER
    ORD --> VER
    WDB --> VER
```

### Clean-Room Provenance & Licensing Boundary

Every upstream input was audited against primary upstream license texts to prevent ShareAlike incompatibilities, non-commercial model restrictions, or redistributed copyrighted corpus text:

| Upstream Asset | Role | License | Pinned Artifact / Boundary |
| --- | --- | --- | --- |
| Kaikki.org / English Wiktionary | Morphology, IPA, glosses, etymology templates, `form_of` | **CC BY-SA 4.0** / GFDL (used under CC BY-SA 4.0) | `data/kaikki-german.jsonl.gz` -> `data/wiktionary_v2.db` (`161.52 MiB`) |
| `wordfreq==3.1.1` (Robyn Speer) | General & spoken German Zipf (SUBTLEX-DE, OpenSubtitles, Wikipedia, Leeds, ParaCrawl, Google Books Ngrams) | **CC BY-SA 4.0** data / **Apache 2.0** code | Pinned in `uv.lock`; verbatim upstream GitHub `NOTICE.md` preserved in `NOTICE.md` |
| Leipzig Corpora Collection | Case-preserving surface counts (`*-words.txt` **only**; zero corpus sentences redistributed) | **CC BY 4.0** | `deu_mixed-typical_2011_1M-words.txt` + `deu_news_2024_1M-words.txt` |
| `Qwen/Qwen3-TTS-12Hz-1.7B` (`mlx-community` 8-bit) | Sole built-in Stage 3 German TTS backend (`0.80x` learner pace; zero third-party voice recordings) | **Apache 2.0** model (bundled audio distributed under **CC BY-SA 4.0**) | `Base-8bit` + `VoiceDesign-8bit` pinned revisions; committed `assets/voices/qwen3_ref_b1_teacher.wav` SHA-256 `a30dc755fc6e20afe0a75aa260d9b1806f8dedee46a258a673553627a0037dda` |
| `primeline/whisper-large-v3-turbo-german` & `whisper-large-v3-german` | 100% local Apple Silicon MLX German ASR verification (zero cloud audio upload) | **MIT** / open weights (verification only; not redistributed) | Invoked by `anki-german verify-audio` and `verify-pr` Tier 1/2 (`asr.py`) |
| Local `gemma-4-31b-it` generation | Original **Classroom-Safe (PG)** learner definitions, CEFR examples, etymology summaries, mnemonics, disambiguation hints | **Apache 2.0** model -> outputs committed in `deck/cards/*.yaml` under **CC BY-SA 4.0** | Strictly additive writes gated against Wiktionary ground truth |

---

## 2. End-to-End Trace: Word Families Through All Stages

Tracing pulled-forward `regieren` ("to govern") -> `die Regierung` ("government") alongside the recursive **Added Root** 3-hop chain `täuschen` -> `enttäuschen` -> `enttäuscht` demonstrates every pipeline contract from raw Kaikki JSONL to packaged SQLite:

| Stage | Artifact / Contract | `regieren\|verb\|insep` (Pulled-Forward Root) | `Regierung\|noun\|f` (Derived **Core Entry**) |
| --- | --- | --- | --- |
| **1a. Wiktionary** | `wiktionary_v2.db` | `de-verb` has no `.` before `<` -> `insep`, IPA `/ʁeˈɡiːʁən/`, weak forms (`regierte`, `regiert`, `hat`) | `af\|de\|regieren\|-ung`, feminine noun, pl. `die Regierungen`, IPA `/reˈɡiːrʊŋ/` |
| **1b. Lexicon** | `vocab.py::build_lexicon` | Blended frequency rank **`#3,689`** | Blended frequency rank **`#287`** |
| **1c. Spaced DAG** | `deck/order.yaml` | Scheduled at **`pos = #0203`** (`origin = pulled_forward`) | Scheduled at **`pos = #0298`** (`origin = core`, **95-card Lead Time** after `regieren`) |
| **2. Card Source** | `deck/cards/r.yaml` | `"to govern"` · `Wer wird das Land in der nächsten Periode **regieren**?` · quote `borrowed from Old French reger` | `"government, administration"` · `Die **Regierung** plant neue Gesetze.` (A1 `<= 7` words) · quote `equivalent to regieren (“to reign”) + -ung` |
| **3. Audio + ASR** | `data/audio_cache_qwen3_080x/` | `ag5k_w_dc8a018a2d8f.mp3` · `ag5k_s_2a894f6a9065.mp3` | `ag5k_w_1a0ec4983b1a.mp3` · `ag5k_s_b55d46d927d0.mp3` |
| **4. Packaging** | `german-5000-roots-first.apkg` | `QueueID = 0203`, `FreqRank = 3689`, `PrerequisiteFor = Regierung (#0298)`, `.gram-table` conjugation | `QueueID = 0298`, `FreqRank = 287`, `Word = die Regierung`, `PartsHTML` (`regieren` + `-ung`) |

In the same pass, **Core Entry** `enttäuscht|adj|` (raw rank `#1,682`) depends on **Added Root** `enttäuschen|verb|insep`, which recursively decomposes into **Added Root** `täuschen|verb|insep` (`REQ-ROOT-05`). Both **Added Roots** rank inside the top 15,000 case-preserving folded lemmas (`MAX_PROMOTABLE_LEMMA_RANK = 15000`), and `order.py::build_clean_plan` spaces the entire 3-hop chain cleanly with strict **Lead Time** `>= 80`: **`täuschen` (`#1604`) -> `enttäuschen` (`#1697`, +93) -> `enttäuscht` (`#1785`, +88)**.

---

## 3. Stage 1a: Wiktionary v2 Morphology Compiler (`src/anki_german/wiktionary.py`)

Raw Kaikki Wiktionary dumps mix inflected forms with real lemmas, Austrian/Swiss/archaic variants with **Bundesdeutsch**, and subordinate-clause verb forms with main-clause conjugations. `wiktionary.py::build_index` compiles `kaikki-german.jsonl.gz` into a case-sensitive SQLite index (`data/wiktionary_v2.db`, `161.52 MiB`).

### SQLite Schema (`wiktionary.py::WiktionaryIndex`)

| Table | Rows | Columns & Indexes | Purpose |
| --- | ---: | --- | --- |
| `entries` | `110,803` | `id`, `word`, `word_lower`, `pos`, `etymology_text`, `etymology_templates`, `glosses`, `ipa`, `is_archaic`, `is_inflection_only`, `morph_json`, `sense_tags`, `all_sense_tags`, `head_expansion` · Indexes on `word`, `word_lower` | Modern/historical German lemma metadata, cleaned morphology JSON, IPA, and etymology templates (`904` inflection rows with etymology stored with `is_inflection_only=1`; pure inflection rows without etymology are dropped) |
| `form_of` | `269,531` | `form_exact`, `form_lower`, `lemma`, `pos`, `tags`, `is_archaic_or_dialectal` · Indexes on `form_exact`, `form_lower`, `lemma` | Case-sensitive inflection -> lemma mapping (`635` rows flagged `is_archaic_or_dialectal=1`) used by frequency folding (Stage 1b) and `ExampleDE` validation (Stage 2) |

### Deterministic Compiler Rules (`wiktionary.py`)

| Failure Mode in Raw Wiktionary | Deterministic Rule in `wiktionary.py` |
| --- | --- |
| Inflected forms (`war`, `bin`, `ging`) masquerading as lemmas while real nouns (`Essen`, `Beamte`, `Deutsche`), contractions (`CORE_CONTRACTIONS`, 8 entries), and standalone lemmas (`alle`, `weiter`, `höchst`) carry `form-of` tags | `wiktionary.py::_detect_inflection_only` inspects `head_templates` against `_INFLECTION_HEAD_2` (`21` tags), protects `_LEMMA_HEAD_TEMPLATES` (`7` templates incl. `de-noun`, `de-prop`, `de-adjective`), `CORE_CONTRACTIONS` (`8`), and `_CORE_STANDALONE_INFLECTED_LEMMAS` (`2`), and reads `raw_tags` alongside `tags`. |
| Headword-qualifier tag bleed dropping lemmas (`März`, `Herz`, `Meter`, `das Gehalt`) or regional entries that ALSO carry `"Germany"` | Filters headword-qualifier noise (`_HEADWORD_QUALIFIER_RE`, `_HEADWORD_LEAKABLE_TAG_CUES` `17`), retains regional entries co-tagged `"Germany"` (`_REGIONAL_EXEMPT_WITH_GERMANY_TAGS` `8`), and evaluates disqualifying tags per-sense (`_DISQUALIFYING_SENSE_TAGS` `30`) rather than leaking via set intersection. |
| Case-insensitive folding merging distinct words (`Waren` vs. `waren`) or archaic targets | `form_of` indexes `form_exact` without case-insensitive fallback in `is_modern_standalone_word()` and retains modern plural mappings during `form_of` deduplication (`Wege -> Weg`, `Sterne -> Stern`). |
| Secondary `plural-only`/`uncountable` senses erasing valid noun plurals; adjectival nouns lacking definite forms; false `N-Dekl.` on strong/mixed masculines | `wiktionary.py::_extract_noun_morph` emits `adjectival: true` + `definite_nom` / `definite_pl` for adjectival nouns (`der Deutsche`, `die Deutschen`), assigns `die` / `pluralia_tantum` to true plural-only nouns (`Eltern`, `Leute`), restricts `weak_masc` `N-Dekl.` strictly to weak masculine & `-ns` nouns, and filters `_DIALECT_OR_BAD_FORM_TAGS` (`28`) without stripping sole valid plurals (`_is_bad_form`). |
| Separable vs. inseparable verb misdetection, wrong 2sg sibilant forms, optional-reflexive pollution, or wrong auxiliaries | `wiktionary.py::_extract_verb_morph` prefers `de-verb` headword forms, checks `.` strictly before `<` for separability, fixes `-ern` 1sg and sibilant 2sg (`_IMPOSSIBLE_2SG_SIBILANT_RE`), keeps optional reflexives non-reflexive (`_NON_REFLEXIVE_VALENCY_TAGS` `5`), includes reflexive pronouns in true reflexive tables, and applies `_BUNDESDEUTSCH_VERB_AUX_OVERRIDE` (`7`). |
| Austrian/Swiss IPA or `slang`/`uncommon` glosses leaking onto **Bundesdeutsch** cards | `wiktionary.py::_extract_ipa` scores phonemic **Bundesdeutsch** IPA against `_BAD_IPA_TAGS` (`27`), `_SAFE_STANDARD_IPA_NOTES` (`3`), and `_BAD_IPA_NOTE_CUES` (`15`). `wiktionary.py::_extract_glosses` strips `_DEPRIORITIZED_GLOSS_TAGS` (`18`) and salvages real glosses from meta-glosses. |

**Deterministic grammar renderers (`export_apkg.py::render_grammar_html`, `wiktionary.py::render_verb_table_html`):** Verb conjugation tables (6 present indicative forms, Präteritum, Perfekt participle, single/dual auxiliaries across **`59`** dual-auxiliary verbs: **`36` `hat/ist` + `23` `ist/hat`**), irregular/umlauted comparatives & superlatives (`adj`, `adv`, `det`), and **`64`** POS-strict `Nom/Akk/Dat/Gen` case tables (`wiktionary.py::_CASE_TABLES`, covering declinable `PRON` and `DET` entries) are rendered deterministically — producing **`1,082` grammar tables** in the v1.0 deck.

---

## 4. Stage 1b: Case-Preserving Lexicon & Composite Keys (`src/anki_german/vocab.py`)

**The hard problem:** `wordfreq` provides strong spoken-German coverage (SUBTLEX-DE + OpenSubtitles) **but lowercases every token**, collapsing German nouns onto verbs/adjectives (`Macht`/`macht`, `Essen`/`essen`, `Morgen`/`morgen`, `Sie`/`sie`) while news capitalization inflates capitalized homographs of high-frequency verbs (`Habe`, `Muss`, `Soll`, `Würde`).

### 3-Pass Case-Preserving Frequency Model (`vocab.py::build_lexicon`)

`vocab.py::build_lexicon` blends `wordfreq` (**65%**) with two case-preserving Leipzig 1M corpora (**35%** total: `65%` `deu_mixed-typical_2011_1M` + `35%` `deu_news_2024_1M`) through three deterministic passes:

```text
Pass 1 — Case-Sensitive Inflection Folding
  • Closed-class _FORCE_FOLD_INFLECTIONS (133 forms) fold directly to base lemmas.
  • Single-entry lowercase adjective homographs that are also verb participles fold into
    their verb UNLESS whitelisted in _TRUE_PARTICIPIAL_ADJS (57 words).
  • Meta-gloss nouns colliding with capitalized singular noun inflections fold into the
    singular noun UNLESS whitelisted in _TRUE_GERUND_NOUNS (8 words).
  • Remaining tokens fold via exact-case form_of(tok) without hijacking standalone entries
    or letting feminine -e adjectival nouns soak plural/masculine frequency; multi-target
    ambiguities split probability mass proportionally by wordfreq prior.

Pass 2 — Sentence-Initial Capitalization Discount
  • For each capitalized token T with lowercase twin low = T.lower() having raw Leipzig p_low > 0:
      discount = 0.45 if (low is function POS or in _FORCE_FOLD_INFLECTIONS) else 0.15
      p_self   = max(0.0, p_cap - discount * p_low)

Pass 3 — Symmetric Case-Share Zipf Split, Pre-Filter & Blend
  • Hard Zipf pre-filter: drop tokens with wf_z < 2.2 (unless in _ALLOWED_NAMES, 13 entries).
  • Symmetric raw Leipzig p_other for BOTH upper- and lower-case twins; NEVER resurrect
    entries with p_self == 0 when opposite-case p_other > 0.
  • If p_self > 0 and p_other > 0:
      case_share = p_self / (p_self + p_other)
      wf_z_adj   = wf_z + log10(max(0.02, case_share))
  • leip_z     = log10(p_self) + 9.0   (fallback when p_self == 0)
  • base_score = 0.65 * wf_z_adj + 0.35 * leip_z
  • Adjustments: +0.15 for CORE_CONTRACTIONS, +0.25 for _EVERYDAY_LEARNER_CORE / A1 floor
    protections, -0.30 demotion where applicable, and progressive -0.35 * idx multi-sense
    offset (0.0 for 1st sense, -0.35 for 2nd sense, -0.70 for 3rd sense such as Band|noun|f).
```

### Curated Filtering, A1/A2 Completeness & Taste Tables (`vocab.py`)

| Rule / Curated Table | Size | Role (`REQ-VOC-01`..`REQ-VOC-09`) |
| --- | ---: | --- |
| `_A1_CLOSED_SET_FLOOR` & `_EVERYDAY_LEARNER_CORE` | `129` / `234` | Guarantees 100% coverage of all 11 closed A1 sets (months, weekdays, seasons, numbers, colors, core pronouns/articles/prepositions/modals) and `>= 95%` Goethe A1+A2 lemma overlap (including split separable verbs such as `fernsehen\|verb\|sep`). |
| `_ALLOWED_NAMES` / `_EXCLUDED_BRAND_LEMMAS` / `_EXCLUDED_CITY_STATE_DEMONYMS` / `_EXCLUDED_PROPER_NAME_ENGLISH_HOMOGRAPHS` | `13` / `9` / `25` / `31` | Permits the 5 approved countries/continents (`Deutschland`, `Österreich`, `die Schweiz`, `Europa`, `Amerika`), common-noun languages, and holidays while dropping all cities (`Berlin`, `München`, `Hamburg`, `Köln`, `Frankfurt`, `Wien`), commercial brands, city/state demonyms, and proper-name/English homographs (`REQ-VOC-02`). |
| `_EXCLUDED_PG_AND_SLANG_LEMMAS` & `_EXCLUDED_NONSTANDARD_LEMMAS` | `10` / `6` | Enforces **Classroom-Safe (PG)** lexicon boundaries (`REQ-VOC-08`, `REQ-VOC-09`): removes crude slang/nonstandard forms and excludes sexual-violence / self-harm headwords (`Vergewaltigung`, `Selbstmord`). |
| `_PREFERRED_POS_OVERRIDE` / `_POS_PRIORITY` / `_EXCLUDED_POS` / `_BLOCKED_FUNC_CAPITAL_NOUNS` / `_BAD_ALL_SENSE_TAGS` | `127` / `14` / `16` / `68` / `43` | Deterministic POS selection, exclusion of function-word capitalized homographs, and tag filtering with deterministic tiebreakers across `by_slot` and final sorting. |
| `_MULTI_GENDER_NOUNS` / `_PREFERRED_NOUN_GENDER` / `_DUAL_SEP_VERBS` / `UNTESTABLE_PROD_WORDS` | `8` / `24` / `8` / `33` | Preserves all multi-gender nouns (including `Gehalt\|noun\|n` ahead of `Gehalt\|noun\|m`), all 4 `REQ-AUDI-06` dual-separability verb pairs, and gates untestable discourse particles/interjections (`9` shipped Recognition-only cards: `doch`, `halt`, `oh`, `na`, `ach`, `eh`, `naja`, `wow`, `tja`). |

### Composite Canonical Keys & Preserved Homographs

Every downstream stage keys entries by **`f"{lemma}|{pos}|{disambiguator}"`** (`m`/`f`/`n`/`pl` for nouns, `sep`/`insep` for verbs, `""` otherwise):

| Category | Verified Shipped Pairs in `deck/order.yaml` |
| --- | --- |
| Case pairs | `Macht\|noun\|f` (`#2238`) / `machen\|verb\|insep` (`#0068`) · `Essen\|noun\|n` (`#0471`) / `essen\|verb\|insep` (`#1023`) · `Morgen\|noun\|m` (`#0491`) / `morgen\|adv\|` (`#0850`) · `Sie\|pron\|` (`#0012`) / `sie\|pron\|` (`#0017`) |
| Multi-gender nouns | `See` (`m` `#1007` / `f` `#1046`) · `Band` (`n` `#0543` / `m` `#0578` / `f` `#0611`) · `Gehalt` (`n` `#2344` / `m` `#2418`) · `Leiter` (`m` `#1234` / `f` `#1288`) · `Moment` (`m` `#0509` / `n` `#0537`) · `Schild` (`n` `#2564` / `m` `#2646`) · `Steuer` (`f` `#1737` / `n` `#1800`) |
| Dual-separability verbs | `umgehen` (`sep` `#1015` / `insep` `#1052`) · `überlegen` (`insep` `#1245` / `sep` `#1300`) · `wiederholen` (`insep` `#1310` / `sep` `#1374`) · `übersetzen` (`insep` `#2057` / `sep` `#4078`) |
| Dual-POS function words | `sein` (`verb\|insep` `#0016` / `det\|` `#0019`) · `ihr` (`pron\|` `#0046` / `det\|` `#0048`) |

---

## 5. Stage 1c: Root Decomposition & Spaced Prerequisite DAG (`compounds.py`, `order.py`)

**The hard problem:** In raw frequency order, **`403` Core Entries** appear before at least one **Promotable Root** (`255` with a root later in the top 5,000; `148` with a root outside the top 5,000). Expanding every Wiktionary etymology drags archaic or drifted roots into the beginner queue, whereas naive greedy insertion places roots immediately adjacent to their compounds or shrinks **Lead Time** below 80 near the **A1 Floor**.

### Root Filtering & Decomposition (`compounds.py`)

`compounds.py` parses Wiktionary German etymology templates (`_PREREQ_TEMPLATES`, `19` templates including `compound`/`com`/`com+`, `affix`/`af`, `prefix`/`pre`, `suffix`/`suf`, `confix`/`con`, `etymon`/`ety`, `surf`/`surface analysis`), strips foreign-language prefixes (`grc:`, `la:`, `fr:`), and classifies every part as `promotable`, `excluded`, `affix`, or `linking`:

| Gating Rule | Mechanism & Exact v1.0 Empirical Count (`deck/`) |
| --- | --- |
| **Promotable Root rank floor** | `compounds.py::MAX_PROMOTABLE_LEMMA_RANK = 15000` (case-preserving folded lemma rank `<= 15,000`, `REQ-ROOT-03`), rejecting archaic/regional/bound-only stems (`_BAD_ADDED_ROOT_TAGS`, `29` tags). Produces **`141` Added Roots**. |
| **Exact-case & POS-aware resolution** | `compounds.py::_resolve_part_in_lexicon` and `compounds.py::_resolve_missing_wiki_entry` preserve exact case and POS/separability/gender, prevent directional `ein-` from misresolving to `ein\|article\|`, and keep capitalized `Auto` outside `_BOUND_PREFIXES` (`50` entries) and `_LINKING_ELEMENTS` (`8` entries). |
| **Function words & univerbations untouched** | `compounds.py::OPAQUE_FUNCTION_POS` (`10` POS tags) and `univerbation`/`univ` templates are never expanded as prerequisites (`233` fused function words + `3` non-function univerbations `zufrieden`, `dementsprechend`, `Dankeschön` = `236` intact entries). |
| **Excluded Roots (story-only)** | `_OPAQUE_FOSSIL_ROOTS` (`20`), `_COMPOUND_FOSSIL_ROOTS` (`6`, consistently gating both compounds and derivations so `Wirt`, `Haupt`, `Mahl`, `Weile` never leak), and `_OPAQUE_ROOT_PAIRS` (`72`, blocking semantically drifted edges such as `scheiden -> entscheiden`) route opaque, archaic, and low-frequency roots to `role: excluded` with non-blank glosses. Across the v1.0 deck: **`161` cards** (`163` excluded parts: `75` `low_freq`, `65` `opaque`, `23` `archaic`). |
| **Adjectival-noun normalization** | `compounds.py::_normalize_adjectival_noun_part` maps nominalized adjective stems back to base adjectives (`Kranker -> krank` for `Krankenhaus`). |

### Strict Spaced Topological Scheduler (`order.py::build_clean_plan`)

```mermaid
flowchart LR
    T["täuschen|verb|insep\n(Added Root)\nFinal pos: #1604"] -->|"Lead Time = 93 cards"| ET["enttäuschen|verb|insep\n(Added Root)\nFinal pos: #1697"]
    ET -->|"Lead Time = 88 cards"| ETD["enttäuscht|adj|\n(Core Entry · raw #1682)\nFinal pos: #1785"]
```

1. **Recursive Added Root expansion (`REQ-ROOT-05`):** Every **Added Root** (`141` items) is recursively decomposed and scheduled under the exact same **Promotable Root** and **Lead Time** rules as **Core Entries** (`63` of `141` **Added Roots** themselves carry `parts` breakdowns).
2. **Early-rank & deck-wide depth caps (`order.py::build_clean_plan`):** `early_rank_cutoff = 300`, `early_max_depth = 2` enforces max prerequisite depth `<= 2` inside `#0101`–`#0300`, and `max_depth_deck = 3` enforces max depth `<= 3` deck-wide via `scheduling_overrides.depth_capped_edges` (`2` edges capped in v1.0: `Unabhängigkeit -> Abhängigkeit` and `Bundesverfassungsgericht -> Verfassungsgericht`, preserving linguistic `parts` while keeping chain depth `<= 3`).
3. **Full-graph cycle breaking & orphan pruning:** `order.py::_find_one_cycle` / `order.py::_break_cycles` run iterative 3-color DFS over all active edges (`0` cycles found in v1.0) and prune any orphaned **Added Roots**.
4. **Simultaneous A1 Floor & Strict `>= 80` Lead Time ([ADR-0002](adr/0002-strict-lead-time-and-a1-floor.md)):** Places cards in final queue-index space so `#0001`–`#0100` (**A1 Floor**) stays 100% pure beginner vocabulary (`100/100` exact positions) AND every promoted or added prerequisite root satisfies **Lead Time** `>= 80` (`REQ-ROOT-07`, `REQ-ROOT-08`, `REQ-ROOT-09`), shifting early dependents past `#0180` when needed (for example, `Natur` `#0103` -> `natürlich` `#0183`, **Lead Time** `= 80`).
5. **Deterministic emission & cryptographic sign-off:** `order.py::verify_order_invariants` asserts zero violations; `store.py::compute_order_sha256` seals `deck/order.yaml` with `sign_off.order_sha256` after automated invariant checks, 3-agent **Consensus Diagnosis**, and maintainer review via `anki-german inspect-order --with-compounds` (`REQ-ROOT-11`, `REQ-ROOT-12`).

**Measured v1.0 scheduling outcome** (visualized empirically in [docs/compound_wall.svg](compound_wall.svg)):
- **Queue size:** `5,141` notes (`4,743` unmoved **Core Entries** + `257` pulled-forward **Core Entries** + `141` **Added Roots** = `+2.8%` growth).
- **Ordering guarantee:** `403` raw frequency inversions -> **`0` violations** across **Deck Order**, `.apkg` notes, `01 Recognition` `cards.due`, and `02 Production` `cards.due`.
- **Measured Lead Time:** Across all **`398`** promoted/added roots, distance to the first dependent has strict minimum **`80` cards**, median **`93` cards** (`IQR 90–96`, range `80–106`; pulled-forward median `94`, **Added Root** median `91`; **`0` sub-80 violations**). Across all **`670`** outgoing DAG edges, median **Lead Time** is **`97.5` cards**.

---

## 6. Card Source YAML Architecture & Interactive CLI (`store.py`, `regenerate.py`, `cli.py`)

Per [ADR-0001](adr/0001-yaml-source-of-truth.md), `data/clean_content_cache.db` is completely retired. All canonical card fields live in 26 alphabetically sharded YAML files (`deck/cards/a.yaml`–`z.yaml`) validated by `store.py::validate_cards_dir` and `store.py::validate_deck`:

- **Deterministic sharding (`store.py::save_cards` / `store.py::load_cards`):** Folded German initial (`ä->a`, `ö->o`, `ü->u`, `ß->s`) routes each card to `a.yaml`–`z.yaml`, sorted strictly by `canonical_key`. Queue reordering in `deck/order.yaml` never moves cards between files.
- **Zero raw HTML & balanced Markdown (`store.py::validate_card`):** Rejects raw HTML tags (`<b>`, `<div>`, etc.), enforces balanced/terminated `**...**` target bolding in `example.de`, requires coupled `example: {de, en}` and `story: {text, wiktionary_quote}` blocks, requires non-blank glosses on all **Excluded Root** parts, rejects raw HTML/Markdown/control characters across all three optional flat **Memory Hook** fields (`mnemonic`, `hook_vivid`, `hook_gender`) while restricting `hook_gender` to singular `der`/`die`/`das` nouns, and rejects any ordering fields (`position`, `origin`, `freq_rank`) inside card shards.
- **Strictly additive writes & grammar locking (`store.py::add_missing_cards`, `store.py::refresh_grammar_in_store`, `store.py::update_card_hooks_in_store`, `cli.py::refresh_grammar_cmd`):** Default `generate-content` only inserts missing `canonical_key`s and never overwrites existing YAML cards (`REQ-SRC-05`); deterministic Wiktionary refreshes (`anki-german build-plan --refresh-grammar` or `anki-german refresh-grammar`, both supporting `--dry-run`) skip any field listed in `locked_fields` (`REQ-SRC-08`), and `store.py::update_card_hooks_in_store` atomically writes only unlocked **Memory Hook** fields (`store.py::HOOK_YAML_FIELDS`) per shard.
- **Interactive Rich regeneration (`regenerate.py::run_regenerate_session`):** `anki-german regenerate <key>` generates 3 fresh core-lexicography candidates side-by-side in responsive `grid-2x2` or `top-banner` layouts with live QA badges, coupled field-group cherry-picking (`definition`, `example`, `story`, `disambig_hint`), and a mandatory diff approval preview before writing to `deck/cards/*.yaml` (`REQ-SRC-07`). Per [ADR-0004](adr/0004-multi-lane-memory-hooks.md), `regenerate.py::apply_candidate_to_card` and `regenerate.py::compose_cherry_pick` always preserve existing `mnemonic`, `hook_vivid`, and `hook_gender` untouched and direct targeted hook rewrites to `anki-german generate-mnemonics --keys <canonical_key>`.
- **Deterministic learner Root Order doc (`root_order_doc.py::render_root_order_doc`, `cli.py::generate_root_order_doc_cmd`, `REQ-DOC-05`, `REQ-DOC-06`):** `anki-german generate-root-order-doc` (with `--output` and byte-for-byte `--check`, writing atomically via `*.tmp` -> `Path.replace`) joins **Deck Order** and **Card Source** via `store.py::build_inspect_rows` into four study-order tables: **Promoted Roots** (`origin == "pulled_forward"`), **Added Roots** (`origin == "added_root"`), delayed early **Core Entries** (`origin == "core"`, `freq_rank <= a1_floor + min_lead_time`, `position > a1_floor + min_lead_time`, and `any(p_pos > a1_floor)`), and **Excluded Roots** (`root_order_doc.py::_collect_excluded_roots`). Excluded roots are grouped by exact case-sensitive `part.text`, matched against exact-case `card.lemma` (`In deck (#NNNN)` vs. `Not added`), mapped through `root_order_doc.py::_EXCLUDED_REASON_LABELS` (`low_freq`, `opaque`, `archaic`, `bound`), and shortened by `root_order_doc.py::_shorten_excluded_gloss` (normalizing `historical root (<word>)`, iteratively stripping parentheticals via `root_order_doc.py::_PAREN_CHUNK_RE` and punctuation-space cleanup `r"\s+([,;:!?])"` when `len > 48`, then trimming at `;` when `> 52` and `,` when `> 60`).

---

## 7. Stage 2: LLM Content Pipeline, Three-Lane Memory Hooks & Deterministic QA (`enrich.py`, `mnemonics.py`)

Stage 2 treats the local LLM (`gemma-4-31b-it` via local OpenAI-compatible `/v1` endpoint, evaluated with `cli.py::benchmark_models_cmd`) as an **untrusted text generator** sandboxed inside strict deterministic QA gates before writing directly into **Card Source** YAML. Per [ADR-0004](adr/0004-multi-lane-memory-hooks.md), core lexicography (`enrich.py::generate_item_content`, strictly 6 JSON keys: `definition`, `example_de`, `example_en`, `word_sub_hint`, `story`, `story_source`, leaving **Memory Hook** fields empty for new cards) is completely decoupled from the dedicated three-lane **Memory Hook** pipeline (`mnemonics.py`).

### Dedicated Three-Lane Memory Hooks Pipeline (`src/anki_german/mnemonics.py`)

All **Memory Hook** generation, auditing, and targeted rewrites run exclusively through `anki-german generate-mnemonics` (`cli.py::generate_mnemonics_cmd` -> `mnemonics.py::generate_mnemonics`):

- **Three opt-in lanes (`mnemonics.py::HOOK_LANES`):**
  - **Grounded Hook** (`grounded` -> YAML `mnemonic` -> Anki `Mnemonic`, default temp `0.35`, `12–180` chars / `<= 30` words / `<= 2` sentences)
  - **Vivid Scene** (`vivid` -> YAML `hook_vivid` -> Anki `HookVivid`, default temp `0.70`, `12–220` chars / `<= 38` words / `<= 2` sentences)
  - **Gender Anchor** (`gender` -> YAML `hook_gender` -> Anki `HookGender`, default temp `0.35`, `12–150` chars / `<= 25` words / `1` sentence, restricted to singular `der`/`die`/`das` nouns)
- **Deterministic per-lane triage (`mnemonics.py::build_deck_triage_context`, `mnemonics.py::triage_card_for_lane`, `mnemonics.py::build_triage_preview`):** Classifies each `(card, lane)` slot offline into `skip_obvious`, `high_priority`, or `standard_review` (filtering exact spelling-match cognates, trivial closed-class words, literal-gloss transparent compounds, predictable gender suffixes, inherited-gender compounds, and biological-gender person nouns while prioritizing non-story roots, **Excluded Root** compounds, *Falsche Freunde*, multi-gender homographs, and `-e`/`-er`/suffix gender traps). Previewable with zero LLM calls via `--dry-run`.
- **Per-lane local-AI generation & shared Layer 1 QA (`mnemonics.py::generate_lane_hook`, `mnemonics.py::validate_hook_candidate`):** Issues one strict-JSON call per active lane with a mandatory concrete `anchor` field (`mnemonics.py::check_hook_anchor`), shared plain-text / US English / **Classroom-Safe (PG)** checks (`enrich.py::verify_us_english`, `enrich.py::verify_classroom_safe`), anti-fabricated-etymology (`mnemonics.py::check_no_fabricated_etymology`), anti-`"Think of ..."` boilerplate opener enforcement (`mnemonics.py::is_boilerplate_opener`), **Gender Anchor** article consistency (`mnemonics.py::check_gender_article_consistency`), and `< 0.50` cross-lane overlap dedup between `grounded` and `vivid` (`mnemonics.py::check_cross_lane_overlap`), failing closed to `""` after up to `max_attempts` retries.
- **Calibrated cold Cross-Model Judge pruning & crash-resumable ledger (`mnemonics.py::judge_hook_candidate`, `mnemonics.py::load_progress_ledger`, `mnemonics.py::append_progress_ledger_entry`):** Enforces `eval_judge.py::assert_not_self_judge` and `eval_judge.py::require_calibrated_judge_models` before mutating **Card Source** (blocking `--skip-judge` writes unless `--allow-uncalibrated-write` is explicitly passed), keeps only candidates meeting `mnemonics.py::JudgeKeepThresholds` (`verdict == "keep"`, `accuracy >= 4`, `memorability >= 3`, `added_value >= 3`, composite `>= 3.67`), writes unlocked fields atomically via `store.py::update_card_hooks_in_store`, and logs every evaluated `(canonical_key, lane)` decision (including intentional `""` skips) into the gitignored `data/mnemonics_progress.jsonl` ledger for crash-safe resumption across `--mode fill-missing`, `refresh-weak`, and `audit-all`.

### GBNF UTF-8 Sanitizer & Escape Hatch (`enrich.py::_clean_etym_text`, `enrich.py::generate_item_content`)

To prevent `llama.cpp` JSON-schema `\u007f` control-character loops on rare PIE/Unicode Wiktionary strings (`ū`, `ē`, `þ`, `h₁`, smart quotes), `_clean_etym_text()` normalizes punctuation via `NFKC` and strips non-German diacritics via per-character `NFD` while preserving `äöüÄÖÜß` (and strips any `\x7f` control characters). Retries drop temperature (`0.2 -> 0.15`) and drop `response_format` JSON schema on the final attempt as a fallback parsed via `_parse_json_obj()`.

### Deterministic QA Gates (`enrich.py`)

| QA Gate | Deterministic Rules (`enrich.py`) | Failure Recovery | Verified v1.0 Result |
| --- | --- | --- | --- |
| **`verify_example_de`** + **`check_example_de_html`** | Enforces balanced `**...**` (Markdown in YAML) / `<b>...</b>` (rendered HTML) with exact target-word bolding (no extra/partial/determiner bolds; verifies both stem and prefix for discontinuous separable verbs; rejects detached-prefix inseparable verbs); enforces CEFR word-count ceilings by rank (`<=500`: `<=7`, `<=1500`: `<=10`, `<=3000`: `<=13`, `3001+`: `<=16`); rejects control/`\ufffd` chars, Swiss `ss` orthography errors, UK English spellings/idioms, **Classroom-Safe (PG)** violations, and standalone lowercase single-letter fragments (`r"(?:^\|\s)[a-zäöüß](?:\s\|$)"`); requires reflexive pronoun (`mich\|mir\|dich\|dir\|sich\|uns\|euch`) on reflexive verbs and exact-case lemma/morphology/`form_of` match. | Up to 3 attempts with exact failure reason fed back to prompt. | **`5,141 / 5,141` (`100.0%`)** pass (`0` errors). |
| **`verify_quote`** + **POS-aware `resolve_etymology_context`** | Resolves `"See <word>."` and short derivations 1 hop into `wiktionary_v2.db` with POS matching (preventing cross-POS false etymologies). Enforces verbatim `>= 8`-char Wiktionary quotes, 1–2 sentences, `<= 40` words, zero Markdown, zero PIE/Proto-Germanic jargon, and 3-element explanations (historical root, literal meaning, modern connection) for every **Excluded Root** card. Closes empty-etymology loophole (`StorySource` must be empty whenever `Story` is empty). | Partial-core preservation (`best_valid_core`) if only story quote fails; defense-in-depth verification in `verify.py`. | **`3,988`** verified stories · **`0` unverified stories** · **`161/161` Excluded Root** cards populated. |
| **Synonym disambiguation (`enrich.py::find_synonym_clusters`, `enrich.py::normalize_primary_gloss`)** | Normalizes primary glosses (`to `, `a/an/the `) across testable `MakeProd=1` cards (`668` clusters / `1,540` shipped hints). Anti-leak filters reject hints `> 48` chars, leaking the target lemma or any compound containing it, redundant POS labels, and — strictly when `pos == "noun"` — noun-gender leaks (`r"\b(?:masc\.?\|fem\.?\|neut\.?\|masculine\|feminine\|neuter\|der\|die\|das\|den\|dem\|des)\b"`). | Per-cluster schema call (`<= 8` words) with deterministic fallback; verified by `verify-release`. | **`668` clusters / `1,540` hints** (`0` spoiler/gender leaks). |

### 100% Local Cross-Model Evaluation Framework (`eval_engine.py`, `eval_judge.py`, `eval_compare.py`)

Per [ADR-0003](adr/0003-local-cross-model-eval-framework.md), every Stage 2 prompt edit, temperature tweak, and local model choice is evaluated locally across three decoupled layers without cloud LLM calls or new third-party dependencies:

| Layer | Modules & Key Symbols | Contract & Artifacts |
| --- | --- | --- |
| **Layer 1: Deterministic Engine & Golden Sets** | `eval_engine.py::load_golden_set`, `eval_engine.py::resolve_golden_items`, `eval_engine.py::evaluate_lane_output`, `eval_engine.py::execute_local_llm_eval`, `eval_engine.py::compute_layer1_summary`, `eval_engine.py::run_eval`, `eval_engine.py::build_eval_status` | Parameterized by task and output lane (`--lane`, repeatable with `<lane>=<card_field>` mapping; e.g., `--lane grounded=mnemonic --lane vivid=hook_vivid --lane gender=hook_gender` for three-lane **Memory Hooks**, automatically executing `mnemonics.py::generate_lane_hook` with per-lane triage and default temperatures `0.35`/`0.70`/`0.35`). Curated **CC BY-SA 4.0** **Golden Sets** (`evals/golden/memory_hooks_v1.yaml`, 72 cards across 6 strata) reference **Card Source** strictly by `canonical_key`. Writes immutable gitignored runs under `data/eval/<task>/<run_id>/` (`manifest.json` with SHA-256 prompt & **Golden Set** fingerprints, `outputs.json`, `layer1_scores.json`). Supports `--source card-source` for zero-LLM baselines. Hard QA enforces strict JSON, zero HTML/Markdown/control chars, US English, **Classroom-Safe (PG)**, anti-fabricated-etymology, **Gender Anchor** article consistency, cross-lane overlap `< 0.50`, generation-mode anti-boilerplate opener checks, and per-lane `eval_engine.py::LengthBounds`. Redundancy detection flags definition overlap `>= 0.65` (`eval_engine.py::_DEFINITION_OVERLAP_THRESHOLD`, `min_shared_tokens = 1`) and story overlap `>= 0.60` (`eval_engine.py::_STORY_OVERLAP_THRESHOLD`, `min_shared_tokens = 3`) or verbatim story copy `>= 20` chars (`min_verbatim_chars = 20`). |
| **Layer 2: Cross-Model Judge, Judge Panel & Calibration Gate** | `eval_judge.py::default_judge_system_prompt`, `eval_judge.py::assert_not_self_judge`, `eval_judge.py::judge_eval_run`, `eval_judge.py::generate_rating_sheet`, `eval_judge.py::import_human_ratings`, `eval_judge.py::calibrate_judge_run`, `eval_judge.py::check_judge_artifact_calibration`, `eval_judge.py::require_calibrated_judge`, `eval_judge.py::require_calibrated_judge_models` | Scores non-empty outputs from frozen runs with a lane-aware local **Cross-Model Judge** (`--judge-model`) or 2+ model **Judge Panel** (`--judge-models`), tailoring evaluation rubrics across `grounded`, `vivid`, and `gender` lanes while blocking identical generator/judge models by default (artifacts scored with `--allow-self-judge` set `self_judge_used = True` and are rejected by `check_judge_artifact_calibration` and `require_calibrated_judge` for automated gating/promotion). **Judge Panel** disagreement flags human tie-break whenever Keep/Drop verdicts diverge, any 1–5 dimension spread reaches `>= 2` (`eval_judge.py::PANEL_DIMENSION_DISAGREEMENT_DELTA = 2`), or composite spread reaches `>= 1.5` (`eval_judge.py::PANEL_COMPOSITE_DISAGREEMENT_DELTA = 1.5`). Static HTML rating sheets (`eval rate`) capture human ground truth for the pure-stdlib **Calibration Gate** (`eval calibrate`: `>= 80%` Keep/Drop agreement or Cohen's kappa `>= 0.60`, and Spearman correlation `>= 0.70`), registering both bundle and per-lane prompt fingerprints for `generate-mnemonics`. |
| **Layer 3: Metric Diff, Blind A/B Review & Promotion** | `eval_compare.py::compare_eval_runs`, `eval_compare.py::generate_blind_ab_review`, `eval_compare.py::reveal_blind_ab_votes`, `eval_compare.py::promote_eval_run` | Diffs Layer 1 + Layer 2 metrics (`eval compare --slices`), generates self-contained Blind A/B HTML with a separate `blinding_key.json` (`--html --diff-only`, `--reveal`), and atomically promotes calibrated champions into compact git-tracked `evals/baselines/<task>.yaml` (`eval promote`, enforcing `eval_judge.py::require_calibrated_judge` and refusing `--allow-self-judge` artifacts). |

See [docs/agents/eval-workflow.md](agents/eval-workflow.md) for the step-by-step agent decision trees.

---

## 8. Stage 3: German Audio Synthesis & 100% Local MLX ASR (`audio.py`, `asr.py`)

`audio.py` and `anki-german generate-audio` synthesize German MP3s exclusively with Apache 2.0 **Qwen3-TTS** (`mlx-community/Qwen3-TTS-12Hz-1.7B-Base-8bit`), reading German text directly from **Card Source** YAML (`audio.py::collect_audio_jobs_from_store`).

### Key Audio & ASR Engineering Decisions

1. **6-Dimension Cache Key & Dual-Separability Verbs (`audio.py::audio_filename`, `REQ-AUDI-06`, `REQ-AUDI-07`):** Content-hashed filenames (`ag5k_w_<sha256[:12]>.mp3`, `ag5k_s_<sha256[:12]>.mp3`) hash all 6 dimensions: normalized German text, verb separability (`sep`/`insep` so `umgehen`, `wiederholen`, `überlegen`, `übersetzen` produce distinct word MP3s), `voice_id`, `model_id`, `tempo`, and `ref_audio_sha256`.
2. **Reproducible Committed Reference Voice (`scripts/design_reference_voice.py`, `REQ-AUDI-09`):** The synthetic female **Bundesdeutsch** teacher reference (`assets/voices/qwen3_ref_b1_teacher.wav`, 178 KiB + `.txt` `"Das ist eine schwere Entscheidung, aber ich mache das Fenster auf."`) is committed in git and verified offline against `audio.py::EXPECTED_QWEN3_REF_WAV_SHA256` (`a30dc755fc6e20afe0a75aa260d9b1806f8dedee46a258a673553627a0037dda`).
3. **Text Normalization (`audio.py::prepare_tts_text`, `REQ-AUDI-08`):** Expands German abbreviations (`z.B.`, `d.h.`, `bzw.`, `usw.`, `ca.`, `€`, `%`, with `\bevent\.` constrained so `"Event"` never expands to `"eventuell"`), strips `\x7f`, prepends definite articles for countable nouns (respecting `wiktionary.py::_ARTICLELESS_PROPER_NOUNS` and adjectival `definite_nom`), and avoids appending duplicate periods after closing quotes or punctuation.
4. **Calibrated Fixed Gain & Anti-Clipping Limiter (`audio.py::generate_qwen3_audio_batch`):** Synthesizes at native `1.00x`, then encodes via a single-pass FFmpeg filter graph:
   ```text
   -af "atempo=0.80,volume=+1.4dB,alimiter=limit=0.95:level=false,adelay=40,apad=pad_dur=0.15"
   -ar 22050 -ac 1 -codec:a libmp3lame -b:a 32k
   ```
   Using `alimiter=limit=0.95:level=false` prevents post-limiter auto-level gain boosts so peaks stay strictly `< 0.99`. Waveform QA (`audio.py::check_qwen3_qa`) enforces character-scaled duration bounds, active-RMS floors (`>= -29.0 dBFS` words / `>= -26.0 dBFS` sentences), NaN checks, quarantine on QA failure, and `mx.clear_cache()` every 20 clips to keep unified memory flat (`~3.2 GB`).
5. **100% Local MLX German ASR (`asr.py::MLXWhisperTranscriber`, `REQ-AUDI-02`..`REQ-AUDI-05`):** `anki-german verify-audio` transcribes 100% of bundled MP3s locally with `asr.py::PRIMARY_ASR_MODEL` (`primeline/whisper-large-v3-turbo-german`) and resolves any mismatch with `asr.py::SECOND_OPINION_ASR_MODEL` (`primeline/whisper-large-v3-german`), normalizing Swiss `ß -> ss` and applying explicit audited homophone allowlists (`asr.py::STRICT_HOMOPHONE_SETS`, `asr.py::REGIONAL_OR_NEAR_HOMOPHONE_SETS`). All `10,261` shipped MP3s (`5,139` word + `5,122` sentence) pass with **0 confirmed speech defects**.

---

## 9. Stage 4: Renderer, Streaming `.apkg`, Zero-Slack `verify-release` & CI (`export_apkg.py`, `verify.py`, `verify_pr.py`)

### Swiss A2 Note Model & Clean-Room Templates (`export_apkg.py`)

- **Clean-room CSS & zero card footers:** Uses `.gram-table`, `.gram-extra`, `.gram-label`, and `.gram-val` (`REQ-CODE-05`); per-card `.source-line` footers are removed completely, with all 8 clickable upstream attributions placed in `_build_deck_description` (`export_apkg.py::_resolve_audio_attribution`, `export_apkg.py::_build_deck_description`, `REQ-LIC-05`).
- **Spoiler-free Production & fixed visual parity:** `_PROD_QFMT` hides noun gender color, `POS` gender, and `PrerequisiteFor`; `_build_prod_afmt` adds `is-prereq` for non-noun prerequisite roots and omits duplicate `ExampleEN`; `.is-prereq:not(.gender-*)` preserves noun gender dots; `.back-sections .sec:last-child` cleanly drops the trailing divider; IPA renders with single `/.../` or `[...]` delimiters; and `card_display_word` renders definite articles (`der`/`die`/`das`) and adjectival `definite_nom` forms cleanly across all nouns.
- **26-Field Note Schema (`export_apkg.py::MODEL_FIELDS`, [ADR-0004](adr/0004-multi-lane-memory-hooks.md)):** Indices `0..23` stay frozen for v1.0 compatibility (`HookNum` at 15, `Mnemonic` at 17), with `HookVivid` (index 24) and `HookGender` (index 25) appended strictly at the end while preserving deterministic 31-bit `export_apkg.py::_stable_id` values and canonical GUIDs (`genanki.guid_for("anki-german-roots-first-v1", deck_name, canonical_key)`) so learners can upgrade in place without losing review history or regenerating audio. Back templates render `HK` (**Grounded Hook**, expanded), `GN` (**Gender Anchor**, gender-tinted via `--dot`, expanded), and `VS` (**Vivid Scene**, collapsed inside native `<details>`) strictly on card backs with `--show-hook-grounded`/`--show-hook-gender`/`--show-hook-vivid` CSS toggles and zero JavaScript. `PrerequisiteFor` displays final **Deck Order** queue positions (`REQ-CARD-13`), `PartsHTML` (`export_apkg.py::format_parts_html`) renders prefixes strictly left of roots (`REQ-CARD-12`), and every note receives its band `cefr-*` tag (including all `141` **Added Roots**).

### Zero-RAM Streaming `.apkg` Packaging (`export_apkg.py::package_clean_apkg`)

`package_clean_apkg()` validates `deck/cards/*.yaml` and `deck/order.yaml`, writes SQLite directly via `pkg.write_to_db()`, assigns exact contiguous `due` numbers across `::01 Recognition` (`1..5141`) and `::02 Production` (`1..5132`), streams all `10,261` pre-compressed MP3s with `ZIP_STORED` (~`1.4 s` total), atomically swaps the archive via `os.replace()`, and optionally generates a stratified HTML preview (`export_apkg.py::render_preview_html`).

**Binary `MiB` breakdown of `data/german-5000-roots-first.apkg` (`91.93 MiB`):**
- `10,261` `ZIP_STORED` Qwen3-TTS `0.80x` MP3s (`5,139` word + `5,122` sentence): **`89.53 MiB`** (`min 2,316 B`, `max 25,513 B`)
- `collection.anki2` (`ZIP_DEFLATED`): **`1.46 MiB`** compressed (`5.18 MiB` raw SQLite)
- `media` JSON manifest (`ZIP_DEFLATED`): **`0.11 MiB`** compressed
- ZIP central directory & entry headers: **`~0.82 MiB`**

### Zero-Slack Release Gate (`verify.py::verify_release`, `REQ-AUD-07`)

`anki-german verify-release` enforces **100.0% pass (0.0% slack, zero failures)** across every invariant:

| Gate (`verify.py::verify_release`) | Assertion (0.0% Slack) | Measured v1.0 Result |
| --- | --- | --- |
| Archive size & ZIP hygiene | `< 220 MiB`, `0` unindexed ZIP entries | `91.93 MiB`, `0` unindexed (PASS) |
| **Card Source** & **Deck Order** parity | `0` YAML schema/HTML/Markdown errors, exact `order_sha256` match, `0` missing/extra notes, `0` duplicate GUIDs/keys/`QueueID`s | `0` / `0` / `0` / `0` (PASS) |
| Subdecks & `cards.due` parity (`REQ-ROOT-10`) | `::01 Recognition` (`5,141`) & `::02 Production` (`5,132`) match **Deck Order** 1:1 with contiguous `due = 1..N`, `0` dirty cards, `0` `revlog` rows | `5,141` + `5,132` = `10,273`, `0` violations (PASS) |
| `[sound:...]` <-> media bijection & dual-sep audio | `100%` non-empty `WordAudio`/`SentenceAudio`, `0` missing, `0` orphan, distinct word MP3s across dual-separability verb pairs (`5` pairs checked) | `10,261 / 10,261`, `0` missing/orphan (PASS) |
| Topological DAG, **A1 Floor** & **Lead Time** | `0` violations across `deck/order.yaml`, `.apkg` notes, Recognition `cards.due`, and Production `cards.due`; `#0001`–`#0100` frozen; `Lead Time >= 80` everywhere | `0` / `0` / `0` / `0` (PASS) |
| Content, templates, CSS & URLs | Exact 26-field `MODEL_FIELDS` sequence, `0` front-side **Memory Hook** spoilers, `0` `<script` tags, `<details>` + `--show-hook-*` CSS switches present, `0` malformed/unbalanced HTML, `0` `ExampleDE` bolding/orthography/CEFR/PG/UK defects, `0` unverified stories, `0` orphan `StorySource`, `0` fabricated etymology or gender-article errors in hooks, `0` blank **Excluded Root** glosses, `0` `.source-line` footers, `0` prototype CSS classes, `0` stale pre-rename repository URLs (`REQ-LIC-06`); plus non-blocking hook coverage telemetry | `0` errors (PASS) |

### Offline CI & Local Hardware PR Gate (`.github/workflows/ci.yml`, `verify_pr.py`)

- **GitHub Actions CPU CI (`ci`):** Runs on every `push` and `pull_request` on `ubuntu-latest` with zero LLM/GPU/network downloads: `uv run ruff check src tests scripts`, `uv run ruff format --check src tests scripts`, `uv run pytest --cov=src/anki_german --cov-report=json --cov-fail-under=85`, `scripts/check_coverage_gate.py` (`>= 90.0%` line coverage on each of `wiktionary.py`, `vocab.py`, `compounds.py`, `order.py`, `store.py`, `verify.py`), live `deck/` invariant validation (`tests/test_deck_invariants.py`), committed **Golden Set** integrity & zero-LLM Layer 1 baseline checks (`tests/test_golden_sets.py`), exact `docs/ROOT_ORDER.md` parity (`tests/test_root_order_doc.py`, `REQ-DOC-06`), and repository/license/doc hygiene (`tests/test_hygiene.py`, including zero GPL/AGPL across `uv.lock` with `locate==1.1.1` wheel-`LICENSE` MIT verification and **ADR-0001**..**ADR-0004** status/link/glossary-drift checks).
- **Local Hardware PR Gate (`cli.py::verify_pr_cmd`, `verify_pr.py::classify_pr_changes`, `verify_pr.py::select_stratified_eval_smoke_items`, `REQ-CODE-08`):** `anki-german verify-pr <PR#>` guards `deck/`, `evals/`, `src/`, `tests/`, and `scripts/` for a clean checkout at PR `head_sha` (`verify_pr.py::CHECKOUT_CLEAN_PATHS`), classifies PR diffs into **Tier 0** (offline-only for non-audio/non-pipeline PRs, including **Golden Set**-only `evals/golden/*.yaml` PRs and hook-only YAML edits), **Tier 1** (Qwen3 synthesis + local MLX ASR on changed cards), or **Tier 2** (requiring `--allow-code-changes`: 20-card audio/ASR smoke for `audio.py`/`asr.py`/`assets/voices/*`, and 12-card stratified **Golden Set** eval smoke for LLM prompt/generator modules `enrich.py`/`regenerate.py`/`mnemonics.py`/`eval_engine.py`/`eval_judge.py`/`evals/prompts/*`, plus 10-card enrichment smoke when `enrich.py` changes), posts a sticky PR findings comment, and sets the commit-pinned `local-hardware-verify` status check required by `main` branch protection.

---

## 10. CLI Commands & Rebuilding From Scratch

### Prerequisites
- Python 3.12+, [`uv`](https://docs.astral.sh/uv/), and `ffmpeg`
- For offline testing, packaging from tracked `deck/` YAML, or inspecting **Deck Order**: `uv sync --dev` (no LLM or GPU required)
- For full rebuilds or audio synthesis:
  - Open datasets placed under `data/` (gitignored): `data/kaikki-german.jsonl.gz` ([Kaikki.org](https://kaikki.org/dictionary/German/)) and Leipzig `*-words.txt` files ([Leipzig Corpora Collection](https://wortschatz.uni-leipzig.de/en/download/German))
  - Local OpenAI-compatible LLM server serving `gemma-4-31b-it` at `http://127.0.0.1:1234/v1` (Stage 2)
  - Apple Silicon MLX (`uv sync --extra qwen3`) for Stage 3 Qwen3-TTS synthesis & local MLX German ASR verification

### Key CLI Workflows

```bash
# Install dependencies & run offline test/hygiene/coverage suite
uv sync --dev
uv run ruff check src tests scripts
uv run pytest --cov=src/anki_german --cov-report=json --cov-fail-under=85
uv run python scripts/check_coverage_gate.py coverage.json
uv run python scripts/design_reference_voice.py --verify-only

# Inspect signed Deck Order alongside dependent compounds and Lead Time
uv run anki-german inspect-order --with-compounds --origin added_root

# Generate or verify exact parity of docs/ROOT_ORDER.md from Card Source and Deck Order (REQ-DOC-05/06)
uv run anki-german generate-root-order-doc
uv run anki-german generate-root-order-doc --check

# Interactively regenerate a single Card Source entry (3 candidates + diff approval)
uv run anki-german regenerate "Arbeiter|noun|m" --model gemma-4-31b-it

# Stage 1: Index Wiktionary v2 morphology & build Deck Order (pass --order-out deck/order.yaml --force-update to replace frozen order)
uv run anki-german index-wiktionary data/kaikki-german.jsonl.gz
uv run anki-german build-plan --lead-gap 80 --a1-floor 100

# Refresh unlocked Wiktionary IPA & morphology fields in deck/cards/*.yaml (skips locked_fields; supports --dry-run)
uv run anki-german refresh-grammar --wiktionary-db data/wiktionary_v2.db --cards-dir deck/cards --dry-run
uv run anki-german build-plan --refresh-grammar --cards-dir deck/cards --dry-run

# Stage 2: Strictly additive 6-key LLM core content generation into deck/cards/*.yaml
uv run anki-german generate-content --model gemma-4-31b-it --concurrency 4

# Stage 2b: Dedicated three-lane Memory Hooks triage preview, targeted rewrite, or calibrated generation (ADR-0004)
uv run anki-german generate-mnemonics --mode fill-missing --dry-run --limit 20
uv run anki-german generate-mnemonics --mode audit-all --keys "See|noun|m,See|noun|f" --judge-model <calibrated-judge>
uv run anki-german generate-mnemonics --mode audit-all --model gemma-4-31b-it --judge-model <calibrated-judge>

# Stage 3: Synthesize Qwen3-TTS 0.80x MP3s & run 100% local MLX German ASR verification
uv run --extra qwen3 anki-german generate-audio
uv run --extra qwen3 anki-german verify-audio

# Stage 4: Stream-package .apkg from deck/ & run zero-slack verify-release
uv run anki-german package-apkg --cards-dir deck/cards --order deck/order.yaml \
  --audio-dir data/audio_cache_qwen3_080x -o data/german-5000-roots-first.apkg
uv run anki-german verify-release data/german-5000-roots-first.apkg \
  --cards-dir deck/cards --order deck/order.yaml --wiktionary-db data/wiktionary_v2.db

# Local-AI Evaluation Framework (ADR-0003 & ADR-0004; see docs/agents/eval-workflow.md)
uv run anki-german eval status
uv run anki-german eval run --golden-set evals/golden/memory_hooks_v1.yaml --source card-source \
  --lane grounded=mnemonic --lane vivid=hook_vivid --lane gender=hook_gender
uv run anki-german eval run --golden-set evals/golden/memory_hooks_v1.yaml --model gemma-4-31b-it \
  --lane grounded=mnemonic --lane vivid=hook_vivid --lane gender=hook_gender
uv run anki-german eval judge <run_id> --judge-model <cross-model-id>
uv run anki-german eval rate <run_id>
uv run anki-german eval rate <run_id> --import <human_ratings.json>
uv run anki-german eval calibrate <run_id>
uv run anki-german eval compare <candidate_run_id> --slices --html --diff-only
uv run anki-german eval compare --reveal <ab_votes.json>
uv run anki-german eval promote <candidate_run_id> --require-judge --notes "Prompt win"

# PR verification gate (Tier 0/1/2 + sticky PR comment + commit-pinned local-hardware-verify)
uv run --extra qwen3 anki-german verify-pr <PR_NUMBER>
uv run anki-german verify-pr <PR_NUMBER> --allow-code-changes
```
