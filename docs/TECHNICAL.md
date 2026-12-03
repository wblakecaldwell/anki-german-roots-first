# Technical Implementation (`anki-german`)

`anki-german` compiles a **5,157-note (10,311-card), 100% clean-room German frequency Anki deck** through a **4-stage resumable CLI pipeline** (`7,225` lines of Python across 10 files in `src/anki_german/`).

**Core engineering thesis:** *Deterministic data, morphology, and graph compilers own everything factual; the local LLM is sandboxed strictly inside deterministic verification gates for learner prose.* Grammar tables, noun genders, verb separability, case-preserving frequency ranks, prerequisite DAG ordering, audio gain, card templates, and release verification never rely on unverified LLM output.

| Metric | Verified Release Value (`data/german-5000-roots-first.apkg`) |
| --- | --- |
| Codebase | `7,225` LOC (`src/anki_german/*.py`), Python 3.12+, MIT licensed |
| Deck artifact | `92.44 MiB` (`5,157` notes · `10,311` cards · `10,289` Qwen3-TTS `0.80x` MP3s) |
| Subdecks | `::01 Recognition` (`5,157`, `due 1..5157`) · `::02 Production` (`5,154`, `due 1..5154`) |
| Prerequisite ordering | `420` raw frequency inversions -> **`0` violations** (`246` moved + `157` synthesized) |
| Lead time to first dependent | Median **`82` cards** (`IQR 80–86`, range `47–91` across `403` promoted/added roots) |
| Content QA pass rates | `99.92%` full `ok` (`5,153/5,157`) · **`100.0%` `ExampleDE` (`5,157/5,157`, `0` malformed HTML)** · **`0` unverified stories shipped** |
| Disambiguation & tables | `801` synonym clusters (`1,940` hints) · `1,067` deterministic grammar tables · `419` mnemonics (`8.1%`) |
| Licensing | Code (`src/`): **MIT** · Shipped deck, docs & bundled media: **CC BY-SA 4.0** (upstream sources: CC BY-SA 4.0 / CC BY 4.0 / Apache 2.0 models; optional `--extra piper` CPU fallback uses CC0 1.0 voice + GPL-3.0+ `piper-tts`) |

---

## 1. System Architecture & Clean-Room Boundaries

Every intermediate artifact lives under `data/` (gitignored) and is written atomically (`*.tmp` -> `os.replace()` or SQLite WAL transactions) so any stage can be interrupted, inspected, and resumed cleanly without corrupting upstream state.

```mermaid
flowchart TD
    K["kaikki-german.jsonl.gz\n(94.69 MiB · CC BY-SA 4.0)"] --> S1A["Stage 1a: index-wiktionary\n(wiktionary.py)"]
    S1A --> WDB[("data/wiktionary_v2.db\n110,801 entries · 269,531 form_of\n157.59 MiB")]

    WF["wordfreq 3.1.1\n(55% · SUBTLEX-DE + web)"] --> S1B["Stage 1b: build-plan\n(vocab.py + compounds.py + order.py)"]
    LP["Leipzig 1M mixed 2011 (65%)\n+ news 2024 (35%) · 45% weight"] --> S1B
    WDB --> S1B
    S1B --> LEX["data/lexicon_5000.json\n(5,000 case-preserved lemmas)"]
    LEX --> PLAN["data/plan_5000.json\n(Frozen 5,157-item DAG queue)"]

    PLAN --> S2["Stage 2: generate-content\n(enrich.py · gemma-4-31b-it)\nDeterministic QA + Synonym Pass"]
    WDB --> S2
    S2 --> CDB[("data/clean_content_cache.db\nSQLite WAL · content + disambig_hints")]

    PLAN --> S3["Stage 3: generate-audio\n(audio.py · Qwen3-TTS MLX 0.80x or Piper CC0)\nFixed calibrated gain + ffmpeg MP3"]
    CDB --> S3
    S3 --> MP3["data/audio_cache_qwen3_080x/\n10,289 hashed MP3s (90.05 MiB)"]

    PLAN --> S4["Stage 4: package-apkg\n(export_apkg.py)\ngenanki.write_to_db + streaming ZIP_STORED"]
    CDB --> S4
    MP3 --> S4
    S4 --> APKG["data/german-5000-roots-first.apkg\n(92.44 MiB)"]
    S4 --> HTML["data/spot_check.html\n(50-card stratified audit)"]

    APKG --> VER["Stage 4b: verify-release\n(verify.py)\nIndependent DB, media & DAG audit"]
    PLAN --> VER
```

### Clean-Room Provenance & Licensing Boundary

Every upstream input was chosen specifically to avoid share-alike incompatibilities, non-commercial model weights, or redistributed copyrighted corpus text:

| Upstream Asset | Role | License | Pinned Artifact / Boundary |
| --- | --- | --- | --- |
| Kaikki.org / English Wiktionary | Morphology, IPA, glosses, etymology templates, `form_of` | **CC BY-SA 4.0** / GFDL (used under CC BY-SA 4.0) | `data/kaikki-german.jsonl.gz` (`94.69 MiB`, `2026-11-29`, SHA-256 `e16ea346...`) -> `data/wiktionary_v2.db` (`157.59 MiB`) |
| `wordfreq==3.1.1` (Robyn Speer) | General & spoken German Zipf (includes SUBTLEX-DE, OpenSubtitles, Wikipedia, ParaCrawl, Google Books Ngrams) | **CC BY-SA 4.0** data / **Apache 2.0** code | Pinned in `uv.lock`; verbatim upstream notices preserved in `NOTICE.md` |
| Leipzig Corpora Collection | Case-preserving surface counts (`*-words.txt` **only**; zero corpus sentences redistributed) | **CC BY 4.0** | `deu_mixed-typical_2011_1M-words.txt` (`10.91 MiB`) + `deu_news_2024_1M-words.txt` (`15.91 MiB`) |
| `Qwen/Qwen3-TTS-12Hz-1.7B` (`mlx-community` 8-bit) | **Shipped release Stage 3 German TTS** (`--backend qwen3`, `0.80x` learner pace; zero third-party voice recordings) | **Apache 2.0** model (bundled audio distributed under **CC BY-SA 4.0**) | `Base-8bit` commit `e7dd0585652209fa0d7783659aad4e8a324de11c`<br>`VoiceDesign-8bit` commit `f90d617701d9f7f4ca499291e0b57f2b3c2fd2ee`<br>Ref WAV SHA-256: `a30dc755fc6e20afe0a75aa260d9b1806f8dedee46a258a673553627a0037dda` |
| `Thorsten-Voice/Piper-Scratch` (`de_DE-thorsten_scratch-medium`) | **Optional fast CPU fallback TTS** (`uv sync --extra piper`, `--backend piper`, trained 100% from scratch on CC0) | **CC0 1.0** voice / **GPL-3.0-or-later** optional `piper-tts` runtime | HF commit `d3a970797980dbc61b50bba8852a1728426d46bc`<br>`.onnx` SHA-256: `96704e8b515096e84662182599e6c955eb3c5a10341b15619c18eff92ef83f75`<br>`.onnx.json` SHA-256: `d5909431612ff35daa899ed89c26fffa0de037a64559a9e4aecd80c7fddb9c41` |
| Local `gemma-4-31b-it` generation | Original learner definitions, CEFR examples, etymology summaries, mnemonics, disambiguation hints | **Apache 2.0** model -> outputs released under **CC BY-SA 4.0** | Stored in `data/clean_content_cache.db`, gated against Wiktionary ground truth |

---

## 2. End-to-End Trace: One Word Family Through All 4 Stages

Tracing `entscheiden` ("to decide") alongside its pulled-forward root `scheiden` ("to divorce / separate") and the 3-hop chain `wickeln -> entwickeln -> Entwicklung` shows how the pipeline's contracts connect from raw JSONL to packaged SQLite:

| Stage | Artifact / Contract | `scheiden\|verb\|insep` (Root) | `entscheiden\|verb\|insep` (Derived) |
| --- | --- | --- | --- |
| **1a. Wiktionary** | `wiktionary_v2.db` | `de-verb` has no `.` before `<` -> `insep`, IPA `ˈʃaɪ̯dən`, strong forms (`schied`, `geschieden`, `hat/ist`) | `af\|de\|ent-\|scheiden`, `insep`, IPA `ʔɛntˈʃaɪ̯dn̩`, strong forms (`entschied`, `entschieden`, `hat`) |
| **1b. Lexicon** | `lexicon_5000.json` | Blended frequency rank **`#3,493`** (`Zipf = 3.89`) | Blended frequency rank **`#403`** (`Zipf = 4.91`) |
| **1c. Spaced DAG** | `plan_5000.json` | Deadline `403 - 80 = 323` -> scheduled at **`pos = 339`** (`origin = "pulled_forward"`) | Scheduled at **`pos = 426`** (`origin = "core"`, **87-card lead gap** after `scheiden`) |
| **2. LLM + QA** | `clean_content_cache.db` | `"to divorce"` · `Sie haben sich nach zehn Jahren <b>geschieden</b>.` · verified quote `English shed` · disambig `"verb"` | `"to decide"` · `Ich <b>entscheide</b> mich für dieses Buch.` (A1 `<= 7` words) · verified quote `ent- + scheiden` · disambig `"to make a choice · not: beschließen"` |
| **3. Audio** | `data/audio_cache_qwen3_080x/` | `ag5k_w_c41bad06ad49.mp3` · `ag5k_s_b234d9eb84ff.mp3` | `ag5k_w_2ef6c90bb1b7.mp3` · `ag5k_s_b756024c3268.mp3` |
| **4. Packaging** | `german-5000-roots-first.apkg` | `QueueID = 0339`, `FreqRank = 3493`, `MakeProd = 1`, `due = 339` (Rec) / `due = 338` (Prod) | `QueueID = 0426`, `FreqRank = 403`, `MakeProd = 1`, `PartsHTML` links `scheiden` + `ent-`, `Conjugation` HTML table |

In the same pass, `Entwicklung` (`#285`, `Zipf = 5.18`) depends on `entwickeln` (`#679`, `Zipf = 4.63`), which depends on `wickeln` (outside top 5,000, `Zipf = 3.28 >= 3.0`). Stage 1c synthesizes `wickeln|verb|insep` directly from `wiktionary_v2.db` with full verb morphology and spaces the entire 3-hop chain cleanly above `a1_floor = 100`: **`wickeln` (`#132`) -> `entwickeln` (`#214`, +82) -> `Entwicklung` (`#299`, +85)**.

---

## 3. Stage 1a: Wiktionary v2 Morphology Compiler (`src/anki_german/wiktionary.py`)

Raw Kaikki Wiktionary dumps are noisy: inflected verb forms share top-level pages with real lemmas, Austrian/Swiss/archaic variants sit alongside standard High German, and verb conjugation rows mix main-clause forms with subordinate-clause and modal-auxiliary constructions. `wiktionary.py` compiles `kaikki-german.jsonl.gz` once into a compact, case-sensitive SQLite index (`data/wiktionary_v2.db`, `157.59 MiB`).

### SQLite Schema (`wiktionary.py:636-680`)

| Table | Rows | Columns & Indexes | Purpose |
| --- | ---: | --- | --- |
| `entries` | `110,801` | `id`, `word`, `word_lower`, `pos`, `etymology_text`, `etymology_templates`, `glosses`, `ipa`, `is_archaic`, `is_inflection_only`, `morph_json`, `sense_tags`, `all_sense_tags`, `head_expansion` · Indexes on `word`, `word_lower` | Modern/historical German lemma metadata, cleaned morphology JSON, IPA, and etymology templates (`904` inflection rows with etymology stored with `is_inflection_only=1`; pure inflection rows without etymology are dropped) |
| `form_of` | `269,531` | `form_exact`, `form_lower`, `lemma`, `pos`, `tags`, `is_archaic_or_dialectal` · Indexes on `form_exact`, `form_lower`, `lemma` | Case-sensitive inflection -> lemma mapping (`693` rows flagged `is_archaic_or_dialectal=1`) used by both frequency folding (Stage 1b) and `ExampleDE` validation (Stage 2) |

### Failure Modes & Deterministic Compiler Rules

| Failure Mode in Raw Wiktionary | Deterministic Rule in `wiktionary.py` |
| --- | --- |
| Inflected forms (`war`, `bin`, `ging`) masquerading as standalone lemmas, while real nouns (`Essen`, `Schwimmen`, `Beamte`, `Deutsche`), contractions (`im`, `am`, `zum`, `zur`, `beim`, `ins`, `ans`, `vom`), and lexicalized comparative/superlative adverbs (`weiter`, `höchst`) carry `form-of` tags | `_detect_inflection_only()` checks `head_templates` (`name == "head"` with `args["2"]` in `_INFLECTION_HEAD_2` or `" form" in h2`), explicitly protects `_LEMMA_HEAD_TEMPLATES` (`de-noun`, etc.), 8 `CORE_CONTRACTIONS`, and `comparative/superlative adverb` entries that carry non-`form-of` standalone senses (`weiter`, `höchst`), and falls back to all-senses-`form-of`. |
| Case-insensitive folding merges distinct German words (`Waren` "goods" vs. `waren` "were") or folds into archaic/obsolete targets | Two-layer guard: (1) `form_of` indexes `form_exact` (`Waren -> Ware`, `waren -> sein`) and flags archaic/dialectal `form_of` rows (`is_archaic_or_dialectal=1`, e.g., `Hause -> Hausen`, `Falle -> Fall` archaic dat., `Euch -> Ihr`); (2) `is_modern_standalone_word()` rejects targets with `is_archaic=1` (`Sekunden -> Sekunda`, `Schönen -> Schöne`, `jährige -> jährig`). |
| Polysemous words dropped because a single sense is tagged archaic/regional | Indexes **both** the union (`sense_tags`) and intersection (`all_sense_tags`) across senses, so a word is treated as archaic/regional/colloquial only when *every* sense carries that tag. |
| Separable vs. inseparable verb misdetection (`gehen<ging,gegangen.sein>` contains a `.` inside `<...>`) | `_extract_verb_morph()` strips `((...))` multi-spec wrappers and checks for `.` strictly **before** `<` in `de-verb` `args["1"]` (`auf.machen`, `über.setzen<sein,haben>` = separable; `gehen<...>` = inseparable), falling back to 2-token `present["er"]`. Excludes `subordinate-clause`, `subjunctive`, `imperative`, `multiword-construction`, and `raw_tags` containing `"auxiliary"` (`worden`, modal double infinitives). |
| Regional/archaic noun plurals, missing N-Deklination, or meta `"gerund of..."` glosses | `_is_bad_form()` strips 28 bad/regional tags (`archaic`, `obsolete`, `dated`, `rare`, `Austria`, `Switzerland`, `poetic`, etc.). `_extract_noun_morph()` captures gender (`m`/`f`/`n`/`pl`), genitive, plural, `pluralia_tantum` (`Eltern`, `Leute`), `uncountable` (`Hunger`, `Obst`), `weak_masc` N-Deklination (`Herr`, `Mensch`, `Name`), and `adjectival`. `_extract_glosses()` salvages real glosses after `;` or `:` inside meta glosses (e.g., `"gerund of essen; eating"`). |
| Austrian/Swiss IPA leaking onto standard German cards | `_extract_ipa()` uses a 6-tier preference scorer prioritizing Standard/Germany phonemic IPA and demoting regional/dated variants. |

**Deterministic HTML renderers (`wiktionary.py`):** Conjugation tables (`render_verb_table_html`, showing 6 present indicative forms, Präteritum, Perfekt participle, and single/dual auxiliaries rendered as `hat`/`ist`/`hat/ist` across `58` dual-auxiliary verbs), irregular/umlauted comparatives & superlatives across **`adj`, `adv`, and `det`** (`gut`, `viel`, `gern`, `nah`), and 14 POS-strict `Nom/Akk/Dat/Gen` mini case tables (`_CASE_TABLES`, keyed strictly on `(word, pos)` so `ihr|det|` never inherits `ihr|pron|`'s table while `kein|pron|` stays covered) are generated purely from `wiktionary_v2.db` — producing **`1,067` deterministic grammar tables** in the shipped deck.

---

## 4. Stage 1b: Case-Preserving Lexicon & Composite Keys (`src/anki_german/vocab.py`)

**The hard problem:** `wordfreq` has unmatched spoken-German signal (via SUBTLEX-DE and OpenSubtitles), **but lowercases every token**. In German, lowercasing collapses nouns onto verbs and adjectives (`Macht`/`macht`, `Essen`/`essen`, `Morgen`/`morgen`, `Sie`/`sie`) and lets sentence-initial capitalization in news corpora inflate capitalized homographs of high-frequency verbs (`Habe`, `Muss`, `Soll`, `Würde`).

### 3-Pass Case-Preserving Frequency Model (`vocab.py:826-1020`)

`build_lexicon` blends `wordfreq` (**55%**) with two case-preserving Leipzig 1M corpora (**45%** total: `65%` `deu_mixed-typical_2011_1M` + `35%` `deu_news_2024_1M`) through three deterministic passes:

```text
Pass 1 — Case-Sensitive Inflection Folding (vocab.py:900-939)
  • Closed-class _FORCE_FOLD_INFLECTIONS (90 forms: die/das/den -> der, war/bin -> sein,
    Tage/Tagen -> Tag, Einer/Eine -> ein) fold directly to base lemma.
  • Single-entry lowercase adj homographs that are also verb participles (passiert, gestellt,
    bekämpft) fold into their verb UNLESS whitelisted in _TRUE_PARTICIPIAL_ADJS (42 words:
    bekannt, verheiratet, zufrieden, überzeugt, ...).
  • Pure meta-gloss nouns ("gerund of ...", "agent noun of ...") that collide with a capitalized
    singular noun inflection (Bilder -> Bild, Zahlen -> Zahl, Fällen -> Fall, Herzen -> Herz)
    fold into the singular noun UNLESS whitelisted in _TRUE_GERUND_NOUNS (Treffen, Wohnen, Rauchen, ...).
  • Remaining tokens absent from get_standalone(tok) fold via case-sensitive form_of(tok);
    multi-lemma ambiguities split probability mass proportionally by wordfreq prior 10**(zipf - 9).

Pass 2 — Sentence-Initial Capitalization Discount (vocab.py:941-960)
  • For each capitalized token T with lowercase twin low = T.lower() having raw Leipzig p_low > 0:
      discount = 0.25 if (low is standalone function POS or low in _FORCE_FOLD_INFLECTIONS) else 0.10
      p_self   = max(0.0, p_cap - discount * p_low)

Pass 3 — Asymmetric Case-Share Zipf Split & Blend (vocab.py:962-1002)
  • For uppercase nouns (except "Sie"): p_other = raw_leipzig[low]   (catches inflections like habe/muss)
    For lowercase words & "Sie":        p_other = corrected_leipzig[Cap] (only if Cap is standalone)
  • If p_self > 0 and p_other > 0:
      case_share = p_self / (p_self + p_other)
      wf_z_adj   = wf_z + log10(max(0.02, case_share))
    Else if p_self == 0 and p_other > 0:
      wf_z_adj   = wf_z - 2.0
  • leip_z     = log10(p_self) + 9.0   (fallback: max(1.0, wf_z_adj - 1.2) when p_self == 0)
  • base_score = 0.55 * wf_z_adj + 0.45 * leip_z
```

**Worked contrast on real corpus numbers (`lexicon_5000.json`):**
- **`Habe` (noun, "belongings") vs. `habe` (verb):** Shares case-folded `wordfreq` Zipf `6.33` with `habe` (`raw_leipzig_p = 1.23e-3`). Because `Habe`'s raw Leipzig count (`1.74e-5`) is mostly sentence-initial `"Habe ..."`, Pass 2 subtracts `0.10 * 1.23e-3` -> clamps `p_self = 0.0`, Pass 3 applies `-2.0`, and `Habe` drops cleanly out of the top 5,000.
- **`Macht` (noun, "power") vs. `macht` / `machen`:** `Macht` (`raw_leipzig_p = 8.09e-5`) survives Pass 2 against `macht` (`4.30e-4`, folded into `machen` `#66`), splits its case-folded `wordfreq` Zipf `5.85` via `case_share`, and lands accurately at **`Macht|noun|f` (`#1,189`)**.

### Composite Canonical Keys & Preserved Homographs

Every downstream stage keys entries by **`f"{lemma}|{pos}|{disambiguator}"`**, where `disambiguator` is `m`/`f`/`n`/`pl` for nouns, `sep`/`insep` for verbs, and `""` otherwise. Secondary homograph senses receive a `-0.35` score offset (with deterministic tie-breaking by preferred gender, gloss count, etymology presence, and gender/disambiguator):

| Category | Verified Shipped Pairs in `lexicon_5000.json` |
| --- | --- |
| Case pairs | `Macht\|noun\|f` (`#1189`) / `machen\|verb\|insep` (`#66`) · `Essen\|noun\|n` (`#480`) / `essen\|verb\|insep` (`#1013`) · `Morgen\|noun\|m` (`#463`) / `morgen\|adv\|` (`#848`) · `Sie\|pron\|` (`#19`) / `sie\|pron\|` (`#33`) |
| Multi-gender nouns | `See` (`f` `#958` / `m` `#1970`) · `Band` (`m` `#535` / `n` `#1182` / `f` `#2352`) · `Leiter` (`f` / `m`) · `Moment` (`m` / `n`) · `Schild` (`n` / `m`) · `Steuer` (`f` / `n`) |
| Dual-separability verbs | `umgehen` (`insep` `#1493` / `sep` `#2868`) · `überlegen` (`insep` `#1753` / `sep` `#3283`) · `wiederholen` (`insep` `#2522` / `sep` `#4561`) *(for `übersetzen`, `insep` `#4021` cleared the top-5,000 cutoff after the `-0.35` secondary offset)* |
| Dual-POS function words | `sein` (`verb\|insep` / `det\|`) · `ihr` (`pron\|` / `det\|`) |

---

## 5. Stage 1c: Beginner-Ramp Gating & Spaced Prerequisite DAG (`compounds.py`, `order.py`)

**The hard problem:** In raw frequency order, **`420` core words** appear before at least one modern root that builds them (`entscheiden` `#403` before `scheiden` `#3,493`; `Entwicklung` `#285` before `entwickeln` `#679` and `wickeln` outside the top 5,000). Naive fixes fail in three ways:
1. Expanding *every* Wiktionary etymology drags obscure/archaic roots (`Magd`, `Wirt`, `Geselle`, `Wehr`) or fused function words (`vielleicht`, `trotzdem`) into the A1 deck.
2. Building edges only on `"behind"`/`"missing"` parts causes pulled-forward chains to silently leapfrog `"ahead"` roots, introducing new inversions.
3. Greedy DFS insertion drops a root at card `#417` immediately before its compound at `#418`, causing same-session interference instead of spaced consolidation.

### Beginner-Ramp Gating (`compounds.py`)

`compounds.py` parses German etymology templates (`compound/com`, `affix/af`, `prefix/pre`, `suffix/suf`, `confix/con`) and gates every candidate prerequisite before it enters the DAG:

| Gating Rule | Mechanism & Exact Empirical Count (`plan_5000.json`) |
| --- | --- |
| **Modern frequency floor** | `MIN_ROOT_ZIPF = 3.0` (~top 15k modern German, `compounds.py:123`), evaluated on the resolved base lemma. Measured across all `157` synthesized roots: `Zipf` spans `3.00` to `6.09`. |
| **Exact-case root resolution** | `_resolve_part_in_lexicon()` and `_resolve_missing_wiki_entry()` preserve exact case (`lookup_exact` + case-sensitive `form_of`) and never case-flip lowercase verbs/adjs/advs into unrelated capitalized nouns (`graben -> Graben`, `werken -> Werken`, `ober -> Ober`, `letzt -> Letzt`). |
| **Function words & univerbations untouched** | `OPAQUE_FUNCTION_POS` (`adv`, `conj`, `prep`, `pron`, `particle`, `intj`, `article`, `det`, `contraction`, `num`) and `univerbation`/`univ` templates are never expanded as prerequisites (`189` function words + `3` non-function univerbations `zufrieden`, `dementsprechend`, `Dankeschön` = `192` words kept intact). |
| **Skipped rare / archaic / opaque roots** | **`138`** content cards have one or more etymology roots intentionally skipped from standalone prerequisite promotion (still shown on the card back): **`81`** `skipped_low_freq` parts (`Zipf < 3.0`), **`47`** `archaic_or_bound` parts, and **`10`** cards blocked by `_OPAQUE_FOSSIL_ROOTS` / `_COMPOUND_FOSSIL_ROOTS` (`Gesellschaft`, `Mädchen`, `Wirtschaft`, `Feuerwehr`, `Hauptstadt`, `hauptsächlich`, `behaupten`, `Hauptbahnhof`, `Hauptsache`, `Hauptstraße`). |
| **Adjectival-noun normalization** | `_normalize_adjectival_noun_part()` maps nominalized adjective stems back to base adjectives (`Kranker -> krank` for `Krankenhaus`, linking `Haus\|noun\|n` + `krank\|adj\|`). |
| **Early-rank depth cap** | `early_rank_cutoff = 300`, `early_max_depth = 2` caps multi-hop chains in the beginner ramp (`0` edges needed trimming; max depth `<= 2` in first 300, max depth `3` across full 5,157). |

### Cycle-Safe Spaced Topological Scheduler (`order.py`)

```mermaid
flowchart LR
    W["wickeln|verb|insep\n(missing · Zipf 3.28)\neff = max(100, 205 - 80) = 125\nFinal pos: #132"] -->|"gap = 82 cards"| E["entwickeln|verb|insep\n(raw #679)\neff = max(100, 285 - 80) = 205\nFinal pos: #214"]
    E -->|"gap = 85 cards"| N["Entwicklung|noun|f\n(raw #285)\neff = 285\nFinal pos: #299"]
```

1. **Synthesize missing modern roots:** Every in-scope missing root (`157` items) is materialized via `make_lexicon_entry_from_wiki()` with full Wiktionary v2 morphology and glosses (`0` empty glosses).
2. **Full-graph cycle breaking & orphan pruning:** Builds the dependency graph over **all** active in-plan lexical parts (`ahead`, `behind`, and `missing`), runs iterative 3-color DFS (`_find_one_cycle` / `_break_cycles`), breaking any cycle on the least-frequent node (`0` cycles found), and prunes any synthesized roots orphaned by cycle-breaking or depth-capping.
3. **Two-pass reverse-topological deadline propagation:** Establishes an initial topological order, then sweeps in reverse topological order:
   ```text
   eff_rank[prereq] = min(eff_rank[prereq], max(a1_floor, eff_rank[parent] - lead_gap))
   ```
   With `lead_gap = 80` and `a1_floor = 100`, positions `#1..#100` remain 100% pure A1 core vocabulary (`0` promoted/synthesized roots in `#1..#100`).
4. **Kahn's min-heap emission + independent verification:** Emits cards using a priority queue keyed by `(eff_rank, orig_rank, canonical_key)`, asserts exact node count, runs `verify_order_invariants()`, and atomically freezes `data/plan_5000.json`.

**Measured scheduling outcome** (visualized empirically in [docs/compound_wall.svg](compound_wall.svg)):
- **Queue size:** `5,157` notes (`4,754` unmoved core + `246` `pulled_forward` core [`222` resolving `behind` inversions + `24` already-ahead roots nudged earlier for the 80-card lead gap] + `157` `added_missing` roots = only `+3.1%` deck growth).
- **Ordering guarantee:** `420` raw frequency inversions -> **`0` violations**.
- **Measured lead time:** Across all **`403`** promoted/synthesized roots, the distance to each root's **first dependent** has median **`82` cards** (`IQR 80–86`, range `47–91`; `pulled_forward` median `84`, `added_missing` median `81`; the `47`-card floor is `Natur #104 -> natürlich #151`, clamped by `a1_floor = 100`). Across all **`616`** outgoing DAG edges from those roots (including later secondary compounds), median lead time is **`86` cards**.

---

## 6. Stage 2: Crash-Safe LLM Content Pipeline & Deterministic QA (`src/anki_german/enrich.py`)

Stage 2 treats the local LLM as an **untrusted text generator** inside a crash-safe SQLite WAL loop with strict deterministic verification gates.

### Local Model Selection (`cli.py:124-182`)

`anki-german benchmark-models` prints a Rich comparison table evaluating 20 stratified words (separable verbs, weak masculine nouns, homographs, compounds, contractions) against all automated QA gates:

| Model (Local LM Studio, OpenAI-compatible `/v1`) | Serial Benchmark (`20` words) | Automated QA Pass | Decision |
| --- | ---: | ---: | --- |
| **`gemma-4-31b-it`** (`chat_template_kwargs={"enable_thinking": False}`) | `7.95 s/word` serial -> **`3.65 s/word`** sustained at `--concurrency 4` | `20 / 20` | **Selected** — markedly stronger German idiomaticity, exact `<b>` bolding, and zero textbook-jargon leakage |
| `qwen3-vl-30b-a3b-instruct-mlx` | `2.11 s/word` serial | `20 / 20` | Fast, but noticeably weaker German register and prompt adherence on qualitative audit |
| `mistral-small-24b-instruct-2501` | Benchmarked (`20` words) | `20 / 20` | Weaker etymology/definition crispness than Gemma 4 31B |

*Throughput note:* Production sustained throughput measured directly from `clean_content_cache.db` timestamps across the 4,511-word continuous run at `--concurrency 4` is **`3.65 s/word`** (~986 words/hr, a `2.18x` speedup over serial `7.95 s/word`). `chat_template_kwargs={"enable_thinking": False}` is sent with an automatic HTTP 400 retry fallback.

### The GBNF UTF-8 Sampler Loop Fix (`enrich.py`)

**Failure mode:** Under `llama.cpp` JSON-schema constrained decoding (`response_format: json_schema` with 7 required string keys), `gemma-4-31b-it` periodically entered infinite `\u007f` control-character loops whenever Wiktionary etymology text contained rare multi-byte Unicode / PIE characters (`ū`, `ē`, `þ`, `h₁`, curly quotes `“”`).

**Two-layer defense:**
1. `_clean_etym_text()` normalizes smart punctuation via Unicode `NFKC` and strips non-German diacritics via per-character `NFD` decomposition while explicitly preserving `_KEEP_GERMAN_CHARS = frozenset("äöüÄÖÜß")`. Crucially, the exact same sanitizer is applied to both the prompt context (`resolve_etymology_context`) and the quote verifier (`_normalize_for_quote_check`).
2. Retries lower temperature from `0.2 -> 0.15` on both retry attempts (Attempts 1 and 2); on **Attempt 2** (the final attempt), `generate_item_content()` also drops `response_format=_RESPONSE_SCHEMA` and parses the JSON object via `_parse_json_obj()` (stripping any `<think>...</think>` blocks or markdown fences) as an explicit escape hatch.

### Deterministic QA Gates & Partial-Success Preservation

| QA Gate | Deterministic Rules (`enrich.py`) | Failure Recovery | Verified Deck Result |
| --- | --- | --- | --- |
| **`verify_example_de`** + **`check_example_de_html`** | Enforces strict balanced `<b>`/`<strong>` markup only (zero malformed, unclosed, or escaped HTML tags); enforces CEFR max word count by rank (`<=500`: `<=7`, `<=1500`: `<=10`, `<=3000`: `<=13`, `3001+`: `<=16`); rejects control/`\ufffd` chars and standalone lowercase single-letter German fragments (`r"(?:^|\s)[a-zäöüß](?:\s|$)"`); requires whole-word Unicode match against exact-case lemma + morphology + `wiktionary_v2.db` `form_of` + 20 hardcoded pronoun/article paradigms + regular adj/adjectival/nominalized-adj (`-e` -> `-es`/`-en`/`-em`/`-er`) declensions + separable `zu`-infinitives (`aufzumachen`); allows sentence/quote-boundary capitalization (`[.!?„"»«:]`) for non-nouns (including multi-word forms); matches discontinuous separable verbs (`stem ... prefix`, **`100`** cards) and explicitly bolded separable adverb prefixes (`<b>auseinander</b>nehmen`); requires reflexive pronoun (`mich\|mir\|dich\|dir\|sich\|uns\|euch`) for reflexive verbs. | Up to 3 total attempts (1 initial + 2 retries) with exact failure reason fed back to prompt. | **`5,157 / 5,157` (`100.0%`)** pass (`0` malformed HTML). |
| **`verify_quote`** + **1-hop context** | `resolve_etymology_context()` enriches `"See <word>."` references and short (`< 40` char) single-part derivations 1 hop into `wiktionary_v2.db`. Prompt requests a verbatim `>= 8`-char excerpt; `verify_quote()` deterministically enforces a contiguous `>= 6`-char normalized match in Wiktionary text. **Empty-etymology loophole closed:** `kind == "simple"` with empty Wiktionary etymology *must* return `story == ""`. | **Partial-core preservation:** As soon as `definition` + `example_de` + `example_en` pass on any attempt, they are snapshotted in `best_valid_core`. If all attempts fail *only* `verify_quote` (or if Attempt 2 returns invalid JSON after a valid core was saved), valid core fields are kept and `story`/`story_source` are blanked (`status="quote_fail"`), with defense-in-depth re-checking at `export_apkg.py`. | **`5,153 / 5,157` (`99.92%`)** raw cache pass (`4,058` verified stories; `4` `quote_fail` blanked) -> **`100.0%` (`0` unverified stories shipped)**. |

### Crash-Safe Concurrency & Cache Isolation (`enrich.py`, `cli.py`)
- **Schema (`data/clean_content_cache.db`):** SQLite WAL (`PRAGMA journal_mode=WAL; synchronous=NORMAL; busy_timeout=30000;`) with two tables: `content` (PK `(canonical_key, model_prompt_ver)`, where `model_prompt_ver = "gemma-4-31b-it:v5-clean"`, `status IN ('ok', 'quote_fail', 'invalid')`) and `disambig_hints` (PK `(canonical_key, model_prompt_ver)`).
- **Zero write contention:** Worker threads in the `--concurrency 4` rolling window (`concurrent.futures.wait(..., return_when=FIRST_COMPLETED)`) each hold a `threading.local()` read-only `WiktionaryIndex` (`mode=ro`, tracked under `wikis_lock` for clean teardown), `LLMRunner` protects shared transport state with a `threading.Lock()`, and **all** `cache.put()` writes execute strictly on the main thread.
- **No cache poisoning:** Transport errors (`ConnectError`, timeouts, HTTP 5xx) trigger exponential backoff + `/v1/models` health-check polling (`wait_for_health`). Exhausted retries or 5 consecutive transport failures raise `TransportAbortError` and exit cleanly (code `2`) without writing partial/empty rows to cache.

### Post-Generation Synonym Collision Disambiguation (`enrich.py:1052-1200`)
When multiple testable (`MakeProd=1`) cards share an English prompt (e.g., `"to know"` -> `wissen` vs. `kennen`, or cross-POS pairs like `"when"` -> `wenn` conj. vs. `wann` adv.), `find_synonym_clusters()` normalizes each primary English gloss (`normalize_primary_gloss()` strips `"to "` for verbs and `"a/an/the "` for nouns, clustering **`801` clusters / `1,940` shipped hints**). For clusters of `<= 8` words, a strict per-cluster `json_schema` call generates concise `DisambigHint` pills (larger clusters use deterministic fallback), guarded by regex anti-leak filters that reject any hint `> 60` chars, containing the target lemma (`\b{lemma}\b`), or leaking noun gender (`masc|fem|neut|der|die|das`), flushing to `disambig_hints` in 50-cluster batches and pruning stale rows via `prune_disambig_hints()`.

---

## 7. Stage 3: Dual-Backend German Audio Pipeline (`src/anki_german/audio.py`)

`src/anki_german/audio.py` and `anki-german generate-audio --backend [qwen3|piper]` support two clean-room local TTS backends sharing the exact same text normalization (`prepare_tts_text`), content-hashed ASCII filename contract (`ag5k_w_<sha256[:12]>.mp3`, `ag5k_s_<sha256[:12]>.mp3`), atomic `os.replace()` writer, and `ffmpeg` 22.05 kHz mono 32 kbps MP3 encoder (`alimiter=limit=0.95`, 40 ms lead-in, 150 ms trailing pad):

| Dimension | Shipped Release (`--backend qwen3`) | Optional CPU Fallback (`--backend piper`) |
| --- | --- | --- |
| Model & License | `mlx-community/Qwen3-TTS-12Hz-1.7B-Base-8bit` (**Apache 2.0** model; bundled MP3s under **CC BY-SA 4.0**) | `Thorsten-Voice/Piper-Scratch` (`de_DE-thorsten_scratch-medium`, **CC0 1.0** voice) |
| Optional Dependency | Apple Silicon MLX (`uv sync --extra qwen3`, `mlx-audio==0.6.9`, MIT) — lazily imported | Optional `uv sync --extra piper` (`piper-tts>=1.8.0`, **GPL-3.0-or-later**) — lazily imported |
| Voice Design | Two-stage: `1.7B-VoiceDesign-8bit` German female teacher clip -> frozen golden reference WAV (`qwen3_ref_b1_teacher.wav`, zero third-party voice recordings) -> `1.7B-Base-8bit` ICL cloning | Single pretrained CC0 German male voice |
| Speaking Pace | Synthesized at native `1.00x` from unstretched ref, then single pitch-preserving `ffmpeg atempo=0.80` pass (`3.79 s -> 4.71 s`) | Native `1.00x` |
| Calibrated Fixed Gain | **`+1.4 dB`** (16-clip `volumedetect`, mean `-19.35 dB`, peak `-5.08 dB`, targeting `-18.0 dB` mean) | **`-1.9 dB`** (20-clip `volumedetect`, mean `-16.12 dB`) |
| QA & Retries | Autoregressive waveform QA (`check_qwen3_qa`: duration/char, `RMS >= 0.008`, `token_count < max_tokens - 2`) + up to 4 seeded attempts (`0` QA flags across all `10,289` shipped clips) | Deterministic ONNX + `size > 500` B |
| Throughput & Size | `~1.8–2.1 clips/sec` (~80–95 min full deck, `3.18 GB` steady RAM via `mx.clear_cache()` every 20 clips) · **`90.05 MiB`** (`10,289` clips) | `~24.5 clips/sec` (~7 min, 5 `ProcessPoolExecutor` workers with `OMP_NUM_THREADS=1`) · `~77.5 MiB` |

### Key Audio Engineering Decisions
1. **German TTS normalization (`audio.py:38-76`):** Nouns are synthesized with definite article + trailing period (`"das Haus."`) from clean `tts_word`; German abbreviations (`z.B.`, `d.h.`, `bzw.`, `usw.`, `ca.`, `€`, `%`, etc.) expand via `_ABBREV_PATTERNS` before synthesis.
2. **Why fixed calibrated gain instead of `loudnorm`:** EBU R128 dynamic `loudnorm` pumps background noise and distorts envelope levels on 0.5-second single-word clips. Both backends run `ffmpeg volumedetect` once over representative clips, cache the fixed gain in `gain_calibration.json` (keyed by voice, model, and tempo), and apply a single-pass filter graph:
   ```text
   -af "atempo=0.80,volume=+1.4dB,alimiter=limit=0.95,adelay=40,apad=pad_dur=0.15"
   -ar 22050 -ac 1 -codec:a libmp3lame -b:a 32k
   ```
   The `40 ms` lead-in and `150 ms` trailing pad prevent mobile Bluetooth / AnkiMobile audio clipping.
3. **Single-pass `atempo=0.80` beats cloning from a pre-stretched reference:** Cloning directly from a pre-slowed (`0.80x`) reference WAV causes autoregressive TTS to drift back toward native pace and risks double time-stretching artifacts. Synthesizing at native `1.00x` from the clean `3.79 s` reference (`"Das ist eine schwere Entscheidung, aber ich mache das Fenster auf."`) and applying one pitch-preserving `atempo=0.80` pass cleanly preserves both timbre and target learner pace.
4. **Deterministic waveform QA & `mlx-audio 0.6.9` Metal memory-leak fix:** Every raw `1.0x` Qwen3 waveform is checked against character-scaled duration bounds, `RMS >= 0.008`, and `token_count < max_tokens - 2`, using up to 4 total attempts (1 initial + 3 retries) with SHA-256-derived seeds across temperatures `[0.80, 0.70, 0.60, 0.85]`. Because `mlx-audio 0.6.9`'s `_generate_icl` omits `mx.clear_cache()`, `generate_qwen3_audio_batch()` calls `mx.clear_cache()` every 20 clips to hold Apple Silicon unified memory flat at `3.18 GB`.

---

## 8. Stage 4: Swiss A2 Note Model, Streaming `.apkg` Packaging & Release Gates (`export_apkg.py`, `verify.py`)

### Parameterized Voice Attribution (`export_apkg.py:27-90`)
`_resolve_audio_attribution(voice_id)` inspects `--voice-id` (or `--voice`'s stem) so deck descriptions (`_build_deck_description`, complete with clickable CC BY-SA 4.0, CC BY 4.0, upstream source, SUBTLEX-DE, OpenSubtitles, Leipzig, and `NOTICE.md` links) and card footers (`_build_source_line_html`) automatically emit **Qwen3-TTS (Apache 2.0 model)** attribution for Qwen3 builds and **Thorsten-Voice CC0** attribution for Piper builds.

### 24-Field Note Schema (`export_apkg.py:634-660`)

Deterministic 31-bit `_stable_id()` values and canonical GUIDs (`genanki.guid_for("anki-german-roots-first-v1", deck_name, item.canonical_key)`) ensure re-imports update existing Anki notes cleanly without resetting review history:

| # | Field | Producer | Purpose / Guardrails |
| ---: | --- | --- | --- |
| 0 | `QueueID` | Stage 4 | Unique zero-padded sort key (`0001..5157`) — guarantees zero Field-0 collisions |
| 1 | `FreqRank` | Stage 1b/1c | Raw corpus frequency rank (`""` for the `157` synthesized roots) |
| 2–4 | `Word`, `WordSub`, `IPA` | Stage 1a + 2 | Headword (with article for nouns), deterministic noun/adj subtitle + optional LLM `word_sub_hint` (`417` cards), Standard Germany IPA |
| 5–7 | `POS`, `ProdPOS`, `GenderClass` | Stage 1a/4 | Full POS (`NOUN · NEUT`, `VERB · SEP`, `PREP+ART`), **gender-free** `ProdPOS` (`NOUN`) for Production fronts, CSS gender color class (consistent across Light & Night Mode) |
| 8–9 | `Definition`, `DisambigHint` | Stage 2 | Learner English gloss + spoiler-free synonym disambiguation pill (`1,940` cards) |
| 10–11 | `ExampleDE`, `ExampleEN` | Stage 2 + 4 | Validated by `check_example_de_html()` and sanitized via `_sanitize_example_de()` to preserve balanced `<b>...</b>` target bolding while escaping all other HTML |
| 12–13 | `PrerequisiteFor`, `PartsHTML` | Stage 1c | Upcoming compounds unlocked by this root; morphological breakdown pills (`1,696` cards) |
| 14–18 | `StoryNum`, `HookNum`, `Story`, `Mnemonic`, `StorySource` | Stage 2 + 4 | Dynamically computed gapless section numbers (`01`/`02`/`03`), verified etymology story (`4,058`), selective mnemonic (`419`), verbatim Wiktionary citation |
| 19 | `Conjugation` | Stage 1a | Deterministic HTML conjugation or `Nom/Akk/Dat/Gen` case table (`1,067` cards) |
| 20–21 | `WordAudio`, `SentenceAudio` | Stage 3 | `[sound:ag5k_w_...mp3]` and `[sound:ag5k_s_...mp3]` |
| 22–23 | `MakeProd`, `CanonicalKey` | Stage 1b/4 | Production gate (`"1"` for `5,154` notes; `""` for untestable particles/interjections `doch`, `na`, `oh`) and composite key |

**Spoiler-free Production engineering (`export_apkg.py`):** `_PROD_QFMT` is gated by `{{#MakeProd}}...{{/MakeProd}}`, omits `{{GenderClass}}` (neutral dot instead of blue/red/green gender color), renders gender-free `{{ProdPOS}}` instead of `{{POS}}`, moves `{{PrerequisiteFor}}` to the back, and surfaces `{{DisambigHint}}` only when a synonym collision exists.

### Zero-RAM Streaming `.apkg` Packaging (`export_apkg.py:662-867`)
Rather than relying on `genanki.Package.write_to_file()` (which buffers media and yields unpredictable `due` numbers across subdecks), `package_clean_apkg()`:
1. Refuses to package any note with `status == "invalid"` or `not example_ok`.
2. Calls `pkg.write_to_db(cursor, timestamp, id_gen)` directly into a managed temporary SQLite file.
3. Runs an explicit `UPDATE cards SET did = ?, due = ?` pass ordered by `(nid ASC, ord ASC)`, assigning `ord=0` to `::01 Recognition` (`due = 1..5157`) and `ord=1` to `::02 Production` (`due = 1..5154`).
4. Streams the archive in a single pass via `zipfile.ZipFile` (`ZIP_DEFLATED` for `collection.anki2` and `media`; **`ZIP_STORED`** for all `10,289` pre-compressed MP3s — zero wasted deflate CPU, ~`0.7–1.5 s` total) and atomically swaps into place via `os.replace()`.
5. Optionally emits a self-contained 50-card stratified HTML audit page (`--preview-html data/spot_check.html`) using a minimal bundled Mustache renderer (`render_preview_html`).

**Binary `MiB` size breakdown of `data/german-5000-roots-first.apkg` (`96,934,119` bytes = `92.44 MiB`):**
- `10,289` `ZIP_STORED` Qwen3-TTS `0.80x` MP3s (`5,153` words + `5,136` sentences): **`90.05 MiB`** (`94,424,301` B; min `2,734` B, max `25,513` B)
- `collection.anki2` (`ZIP_DEFLATED`): **`1.46 MiB`** compressed (`5.09 MiB` raw SQLite)
- `media` JSON manifest (`ZIP_DEFLATED`): **`0.11 MiB`** compressed
- ZIP central directory & entry headers: **`~0.82 MiB`**

### Independent Release Verification Gate (`src/anki_german/verify.py`)

`anki-german verify-release` independently unpacks the built `.apkg` and asserts every invariant:

| Gate (`verify.py:65-431`) | Threshold / Assertion | Measured Release Result |
| --- | --- | --- |
| Archive size | `< 220 MiB` | `92.44 MiB` (PASS) |
| Exact plan parity & GUID/Field-0 uniqueness | `0` missing/extra plan notes, `0` duplicate GUIDs, `0` duplicate `QueueID`s | `0` / `0` / `0` (PASS) |
| Subdecks, scheduling & `MakeProd` parity | 2 subdecks (`ord=0` Rec, `ord=1` Prod), exact contiguous `due = 1..N`, `0` dirty cards, `0` `revlog` rows | `5,157` + `5,154` = `10,311`, `0` violations (PASS) |
| `[sound:...]` <-> media bijection & coverage | `100%` non-empty `WordAudio`/`SentenceAudio`, `0` missing, `0` orphan, all `> 500` B | `10,289 / 10,289`, min `2,734` B (PASS) |
| Topological DAG order | `0` violations in `plan_5000.json`, `.apkg` note order, AND Recognition `cards.due` | `0` / `0` / `0` (PASS) |
| Core fields & HTML well-formedness | `0` empty `Word`/`POS`/`CanonicalKey`/`Definition`/`ExampleDE`/`ExampleEN`; `0` malformed/unbalanced `ExampleDE` HTML | `0` / `0` (PASS) |
| `ExampleDE` & `Quote` QA rates | `min_example_rate >= 98%`, `min_quote_rate >= 98%`, `0` unverified stories | **`100.0%` (`5,157/5,157`)**, `100.0%` shipped (`99.92%` raw cache), `0` unverified (PASS) |
| Clean-room repo scan (optional) | `--forbidden-pattern <regex>` via `re.search()` across `git ls-files` tracked text files | `0` matches (PASS) |

---

## 9. Empirical Release Scorecard

| Dimension | Exact Count | Notes |
| --- | ---: | --- |
| Total notes / cards | `5,157` / `10,311` | `5,157` Recognition + `5,154` Production (`doch`, `na`, `oh` Rec-only) |
| LLM cache status (`clean_content_cache.db`, in-plan) | `5,153` `ok` (`99.92%`) | `4` `quote_fail` (`oben`, `äußern`, `Beschäftigung`, `Priester` — definitions & examples kept, `story` blanked safely) · **`0` `invalid`** |
| `ExampleDE` QA verification | `5,157 / 5,157` (`100.0%`) | `0` malformed/unbalanced HTML; verified independently on the packaged `.apkg` by `verify-release` |
| Shipped verified stories | `4,058` (`78.7%`) | `4,050` exact + `8` case-insensitive substring matches · **`0` unverified** |
| Mnemonics / Gov. hints / Parts / Grammar tables | `419` / `417` / `1,696` / `1,067` | Selective discipline: mnemonics only on `8.1%` of cards |
| Synonym clusters / `DisambigHint` pills | `801` / `1,940` | `100%` guarded against target-word and noun-gender leaks; stale rows pruned |
| Bundled Qwen3-TTS `0.80x` MP3s | `10,289` (`90.05 MiB`) | `5,153` words + `5,136` sentences · `0` QA flags |

---

## 10. Rebuilding & Extending From Scratch

### Prerequisites
- Python 3.12+, [`uv`](https://docs.astral.sh/uv/), and `ffmpeg`
- Local OpenAI-compatible LLM server (e.g., LM Studio serving `gemma-4-31b-it` at `http://127.0.0.1:1234/v1` with `PARALLEL=4`)
- Open datasets placed under `data/` (gitignored):
  - `data/kaikki-german.jsonl.gz` from [Kaikki.org](https://kaikki.org/dictionary/German/)
  - `data/leipzig/deu_mixed-typical_2011_1M/deu_mixed-typical_2011_1M-words.txt` and `data/leipzig/deu_news_2024_1M/deu_news_2024_1M-words.txt` from [Leipzig Corpora Collection](https://wortschatz.uni-leipzig.de/en/download/German)
  - For **Qwen3-TTS** (Apple Silicon, Apache 2.0): `uv sync --extra qwen3` + a reference clip `data/voices/qwen3_ref_b1_teacher.wav` (+ `.txt` containing `"Das ist eine schwere Entscheidung, aber ich mache das Fenster auf."`), either downloaded from the GitHub Release assets or synthesized via `mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign-8bit`
  - For **optional CPU-only Piper fallback** (CC0 1.0 voice, GPL-3.0+ `piper-tts` runtime): `uv sync --extra piper` + `data/voices/de_DE-thorsten_scratch-medium.onnx` (+ `.onnx.json`) from [`Thorsten-Voice/Piper-Scratch`](https://huggingface.co/Thorsten-Voice/Piper-Scratch)

### Full Resumable Pipeline Commands

```bash
uv sync

# Stage 1: Index Wiktionary v2 morphology & freeze spaced prerequisite DAG
uv run anki-german index-wiktionary data/kaikki-german.jsonl.gz
uv run anki-german build-plan --lead-gap 80 --a1-floor 100

# Optional: benchmark local LLM candidates on 20 stratified words
uv run anki-german benchmark-models --models gemma-4-31b-it,qwen3-vl-30b-a3b-instruct-mlx

# Stage 2: Generate content + deterministic QA + synonym disambiguation
# (Resumable via SQLite WAL; wrap with `caffeinate -dims` on macOS; use `--limit 20` for a vertical slice)
uv run anki-german generate-content --model gemma-4-31b-it --concurrency 4
# Optional retry pass for non-ok rows:
# uv run anki-german generate-content --model gemma-4-31b-it --concurrency 4 --retry-failed

# Stage 3A (Release Voice): Synthesize Qwen3-TTS 1.7B-Base-8bit 0.80x MP3s (Apple Silicon MLX, Apache 2.0)
uv run --extra qwen3 anki-german generate-audio --backend qwen3 --model gemma-4-31b-it

# Stage 3B (Optional CPU Fallback): Synthesize Piper-Scratch CC0 MP3s (5 CPU workers, ~7 min)
# uv run --extra piper anki-german generate-audio --backend piper --model gemma-4-31b-it --workers 5

# Stage 4: Stream-package .apkg + 50-card stratified HTML spot-check & verify all invariants
uv run anki-german package-apkg --model gemma-4-31b-it \
  --voice-id qwen3_ref_b1_teacher_080x \
  --audio-dir data/audio_cache_qwen3_080x \
  -o data/german-5000-roots-first.apkg \
  --preview-html data/spot_check.html --preview-count 50
uv run anki-german verify-release data/german-5000-roots-first.apkg
# Optional clean-room repo hygiene scan (regex over git-tracked text files):
# uv run anki-german verify-release data/german-5000-roots-first.apkg --forbidden-pattern "REGEX"
```
