# v1.0 Release Readiness Remediation Specification

**Repository:** `wblakecaldwell/anki-german-roots-first`
**Wayfinder Map:** [v1.0 Release Readiness Audit & Remediation Spec](https://github.com/wblakecaldwell/anki-german-roots-first/issues/1)
**Sign-Off Ticket:** [Triage Contested (2/3) findings and sign off on the v1.0 Remediation Spec](https://github.com/wblakecaldwell/anki-german-roots-first/issues/12)
**Status:** Signed off by maintainer — ready for Phase 0 execution (read-only spec branch `spec/v1-remediation`; `main` remains untouched until Phase 0 begins).

---

## 1. Executive Summary & Audit Tally

Every stage of **German 5000: Roots First** completed 3-agent **Consensus Diagnosis** (`REQ-AUD-01`..`REQ-AUD-06`) — blind independent discovery, 3-agent verification of every deterministic audit script, and 3-agent independent adjudication — plus two primary-source research reports, one runnable UX/schema prototype bundle, and two maintainer decision-grilling tickets.

| Audit / Planning Ticket | Branch (Read-Only) | Confirmed (3/3) | Contested (2/3) | Dismissed (0/3 or 1/3) |
| --- | --- | ---: | ---: | ---: |
| [Verify upstream dataset, model, and uv.lock dependency licenses](https://github.com/wblakecaldwell/anki-german-roots-first/issues/2) | `research/upstream-licenses` | Research | — | — |
| [Identify open Goethe A1+A2 lemma baseline and best local Apple Silicon MLX German ASR model](https://github.com/wblakecaldwell/anki-german-roots-first/issues/3) | `research/baselines-asr` | Research | — | — |
| [Audit Wiktionary morphology compiler and noun/verb grammar](https://github.com/wblakecaldwell/anki-german-roots-first/issues/4) | `audit/wiktionary-morphology` | **23** | 0 | 5 |
| [Audit compound decomposition, root filtering, and spaced DAG ordering](https://github.com/wblakecaldwell/anki-german-roots-first/issues/5) | `audit/compounds-ordering` | **21** | **2** (resolved) | 6 |
| [Audit top-5,000 vocabulary selection, frequency folding, A1/A2 completeness, and obscenities](https://github.com/wblakecaldwell/anki-german-roots-first/issues/8) | `audit/vocab-selection` | **22** | 0 (+2 policy notes resolved) | 10 |
| [Run 100% local German ASR, acoustic checks, and audio pipeline audit across all 10,289 MP3s](https://github.com/wblakecaldwell/anki-german-roots-first/issues/9) | `audit/local-asr-audio` | **17** | 0 | 3 (+1 refuted premise) |
| [Audit card content, taste, excluded-root etymologies, templates, and verify-release](https://github.com/wblakecaldwell/anki-german-roots-first/issues/6) | `audit/card-content-verify` | **19** | 0 | 3 (+5 exclusions) |
| [Audit documentation split, audience boundaries, .apkg parity, and clean-room hygiene](https://github.com/wblakecaldwell/anki-german-roots-first/issues/7) | `audit/docs-parity-hygiene` | **16** | **1** (resolved) | 1 (Clean-Room PASS + 2 exclusions) |
| [Prototype deck/cards/*.yaml, deck/order.yaml, inspect-order, Rich --regenerate, and verify-pr UX](https://github.com/wblakecaldwell/anki-german-roots-first/issues/10) | `prototype/yaml-cli-ux` | Locked Schema/UX | — | — |
| [Decide optional --extra piper GPL policy and public git history cleanup](https://github.com/wblakecaldwell/anki-german-roots-first/issues/11) | *(decision ticket)* | Locked Policy | — | — |
| **Total Across All 6 Audits** | **10 read-only branches** | **118 Confirmed** | **3 Contested (100% resolved)** | **28 Dismissed guardrails** |

---

## 2. Maintainer Decisions Locked (Tickets #10, #11, #12)

### 2.1 Contested (2/3) Audit Resolutions (`REQ-AUD-03`, Ticket #12)

1. **`R06` (`Tritt|noun|m` -> `Rücktritt`, Ticket #5) — KEEP as Promotable Added Root:**
   - Under fixed Pass-2 case-preserving folding, `Tritt|noun|m` ranks `#13,024` (`<= 15,000`) and transparently decodes `Rücktritt` (*rück-* "back" + *Tritt* "step"). Keep `Tritt|noun|m` as an **Added Root** and ensure its `ExampleDE` clearly illustrates the `"step"` sense alongside `"kick"`.
2. **`R16` (`fernsehen|verb|sep` -> `Fernseher`, Ticket #5) — PROMOTE into 5,000 Core Entries:**
   - Include `fernsehen|verb|sep` (and other Goethe A1/A2 separable verbs artificially penalized in single-token corpora by clause splitting) in the 5,000 **Core Entries** under `REQ-VOC-06`. This keeps `REQ-ROOT-03`'s strict `<= 15,000` **Added Root** threshold completely carve-out-free.
3. **`F18` (4 conjugation-table CSS class names, Ticket #7) — RENAME during HTML renderer rewrite:**
   - Rename `.conj-table` -> `.gram-table`, `.conj-extra` -> `.gram-extra`, `.pronoun` -> `.gram-label`, and `.form` -> `.gram-val` in `export_apkg.py` / renderer code so `REQ-CODE-05` clean-room hygiene has zero prototype naming carryover. Keep Anki built-ins (`.card`, `.nightMode`) and generic classes (`.gender-*`, `.audio-row`, `.back-wrap`, `.word-main`) untouched.

### 2.2 Policy & Architecture Decisions (Tickets #10, #11, #12)

4. **Geographic Proper Names (`F02(a)`, Ticket #8 — `REQ-VOC-02`):** Keep the 5 major countries/continents (`Deutschland`, `Österreich`, `die Schweiz`, `Europa`, `Amerika`) via an explicit `REQ-VOC-02` carve-out alongside common-noun languages (`Deutsch`, `Englisch`, ...) and holidays (`Weihnachten`, `Ostern`). Drop all 6 city names (`Berlin`, `München`, `Hamburg`, `Köln`, `Frankfurt`, `Wien`), all 9 commercial brands, and all 25 city/state demonyms.
5. **Strict Classroom-Safe (PG) Lexicon Boundary (`F21(b)`, Ticket #8 — `REQ-VOC-09` vs `REQ-CARD-05`):** Exclude `#4066 Vergewaltigung` and `#4222 Selbstmord` from the 5,000 **Core Entries** (alongside already-removed Added Root `vergewaltigen`) so the deck contains zero sexual-violence or self-harm flashcards, backfilling those 2 slots with the next clean **Core Entries**. Retain neutral historical/news words (`Holocaust`, `Mord`, `Terror`, `Sex` with an academic/clinical example) under `REQ-VOC-09`.
6. **Piper GPL Removal & Attribution Scope (Ticket #11):** Remove `--extra piper`, `piper-tts`, and the entire Piper backend/CLI fallback (`uv.lock` becomes 100% GPL/AGPL-free across all extras). Remove per-card `.source-line` footers completely; place full 8-source attribution with links in `NOTICE.md`, `ATTRIBUTION.md`, `.apkg` deck description, and `LICENSE.md` (linking `NOTICE.md`).
7. **Card Source & Audio Bootstrap Strategy (Ticket #12 Q6):** Use **surgical migration + targeted regeneration** rather than a cold ~8-hour rebuild:
   - Migrate unchanged, verified-clean cards from `data/clean_content_cache.db` into structured `deck/cards/*.yaml` (zero raw HTML, coupled `example` and `story` blocks).
   - Re-key unchanged, 100% ASR-clean and acoustic-clean (`peak < 0.99`, `rms >= -29 dBFS`) MP3s from `data/audio_cache_qwen3_080x/` to the new 6-dimension `REQ-AUDI-07` hash.
   - Regenerate *only* new, modified, or audit-flagged cards (~500–900 cards) and MP3s (~600–1,000 clips), then run **100% full-deck deterministic validation + 100% full-deck local MLX German ASR + acoustic verification**.
8. **Sequencing of Git History Cleanup & Branch Protection (Tickets #11 & #12 Q7, Q10):**
   - Execute the commits 1+2 squash (`2a21fd5` + `350d2e1`), replay commits 3 (`3df2e8a`) and 4 (`87f6219`) intact, and rebase all 10 read-only reference branches (`research/*`, `audit/*`, `prototype/*`, `spec/*`) in **Phase 0** — *before* any remediation code commits and while `main` has no branch protection.
   - Enable GitHub `main` Branch Protection / Ruleset (requiring CPU CI + commit-pinned `local-hardware-verify` from `anki-german verify-pr <PR#>`) in **Phase 6** once CI and `verify-pr` are merged and verified.
9. **`deck/order.yaml` Sign-Off Criteria (`REQ-ROOT-11`, Ticket #12 Q8 Option A):**
   - **100% automated invariant checks** across all ~5,125 cards (`A1 Floor` untouched `#0001`–`#0100`, `Lead Time >= 80` everywhere, depth `<= 2` in `#0101`–`#0300`, depth `<= 3` deck-wide, 0 inversions, exact 5,000 Core Entries).
   - **Final 3-agent Consensus Diagnosis review** of 100% of the final ~120–131 **Added Roots** and `#0001`–`#0300` (escalating only 2/3 splits to the maintainer).
   - **Quick ~5-minute maintainer glance** over the final ~120–131 **Added Roots** via `anki-german inspect-order --with-compounds --origin added_root`, then stamp `sign_off: { signed_off_by, signed_off_at, order_sha256, core_count, added_root_count }` in `deck/order.yaml` (`verify-release` enforces exact `order_sha256` match).
10. **Schema & CLI UX Contract (Ticket #10):** Locked in [`prototype/yaml-cli-ux`](https://github.com/wblakecaldwell/anki-german-roots-first/tree/prototype/yaml-cli-ux/docs/prototype/yaml-cli-ux): 26 alphabetical shards `deck/cards/a.yaml`–`z.yaml` (`PyYAML`, zero raw HTML + balanced/terminated bold/italic Markdown unit tests, coupled `example`/`story`, left-to-right `parts`, structured `morphology`, `locked_fields`), index-based `deck/order.yaml`, `inspect-order --with-compounds`, responsive `grid-2x2`/`top-banner` Rich `regenerate` with coupled field-group cherry-picking and mandatory approval preview, and always-required `verify-pr <PR#>` (`Tier 0`/`1`/`2`).

---

## 3. Exact `docs/REQUIREMENTS.md` Amendments (Apply in Phase 1)

Apply these six agreed spec updates to `docs/REQUIREMENTS.md` at the start of Phase 1 (zero changes needed to `GLOSSARY.md`; `GLOSSARY.md` `_Avoid_` enforcement is scoped strictly to Developer/Auditor docs per Ticket #7):

| Requirement | Current Text (Summary) | Amended v1.0 Rule | Source Decision |
| --- | --- | --- | --- |
| `REQ-VOC-02` | "zero proper names, zero pure inflections, and zero Swiss `ss` duplicate spellings" | Add explicit carve-out: allow the 5 major countries/continents (`Deutschland`, `Österreich`, `die Schweiz`, `Europa`, `Amerika`) alongside common-noun languages and holidays; forbid all cities, person names, brands, city/state demonyms, pure inflections, and Swiss `ss` duplicates. | Ticket #12 Q4 |
| `REQ-VOC-09` | Top-5,000 clinical/historical/news headwords may remain with clinical glosses | Explicitly exclude sexual-violence and self-harm headwords (`Vergewaltigung`, `Selbstmord`) from the lexicon for strict **Classroom-Safe (PG)** (`REQ-CARD-05`) alignment. | Ticket #12 Q5 |
| `REQ-ROOT-11` | Maintainer must sign off on **Deck Order** (`deck/order.yaml`) before release packaging | Specify Option A sign-off: 100% automated invariant verification across all cards + 3-agent Consensus Diagnosis review of all final **Added Roots** and `#0001`–`#0300` (escalating only 2/3 splits) + quick maintainer review of the final **Added Roots** list + `order_sha256` stamp enforced by `verify-release`. | Ticket #12 Q8 |
| `REQ-CODE-07` | Fail CI on default-install GPL dependency | Enforce **zero GPL/AGPL across the entire `uv.lock`** (all extras), with wheel-`LICENSE` verification / explicit allowlist for `locate==1.1.1` (erroneous PyPI Trove classifier; wheel `LICENSE` is verbatim MIT). | Ticket #11 |
| `REQ-CODE-08` | Require `local-hardware-verify` when German audio text, `audio.py`, or `enrich.py` change | Require commit-pinned `local-hardware-verify` on **every** PR to `main` via local `anki-german verify-pr <PR#>` (Tier 0 offline-only for non-audio/non-pipeline PRs, Tier 1 Qwen3+ASR on changed cards, Tier 2 smoke tests with `--allow-code-changes` for `audio.py`/`enrich.py`), posting a sticky PR comment. | Ticket #10 |
| `REQ-LIC-04` | Optional `--extra piper` may remain only if cleared | Remove `--extra piper`, `piper-tts`, and the Piper backend completely; Apache 2.0 `Qwen3-TTS-12Hz-1.7B` is the sole built-in TTS backend. | Ticket #11 |
| `REQ-LIC-05` | Full 8-source attribution in legal docs, `.apkg` deck description, and card footers | Remove per-card `.source-line` footers completely; require all 8 upstream attributions with links in `NOTICE.md`, `ATTRIBUTION.md`, and the `.apkg` deck description (with `LICENSE.md` cross-referencing `NOTICE.md` for `wordfreq` sub-sources). | Ticket #11 |

---

## 4. Master Confirmed Defect Scope & Do-Not-Overcorrect Guardrails

Every confirmed item below MUST be fixed and covered by at least one regression test (`REQ-CODE-06`). Full per-word tables and root-cause line citations live in each linked audit report.

### 4.1 Wiktionary Compiler & Morphology (`src/anki_german/wiktionary.py` — 23 Confirmed)
Report: [`audit/wiktionary-morphology:docs/audit/wiktionary-morphology.md`](https://github.com/wblakecaldwell/anki-german-roots-first/blob/audit/wiktionary-morphology/docs/audit/wiktionary-morphology.md)
- **Noun grammar (`F01`–`F05`, `F19`, `F21`, `F22`):** Emit definite singular + definite plural forms and `adjectival: true` metadata for adjectival nouns (`16` sg + `51` pl); stop secondary `plural-only`/`uncountable` senses from erasing valid plurals (`29` nouns); assign `die` / `pl. only` without singular gender on true pluralia tantum (`5` nouns); remove false `N-Dekl.` from mixed/strong masculine nouns (`Autor`, `Typ`, `Star`, `Nerv`, `Oberst`); fix `_is_bad_form` stripping sole plurals (`12` nouns), Pass-2 declension bypass (`8` nouns: `Sport -> Sporte`, `Publikum -> Publika`, ...), orphan adj comparatives (`2`), `Teller` genitive typo (`des Tellers`), and `das Logo` gender priority.
- **Kaikki tag & headword filtering (`F06`–`F08`, `F20`, `F24a–d,f`):** Stop headword-qualifier/multi-head-template tag bleed dropping `März`, `Herz`, `Meter`, `das Gehalt` (`38`–`41` lemmas); keep regional entries that ALSO carry `"Germany"` (`7` lemmas); replace `all_sense_tags` set-intersection leak (`273` all-bad entries, `9` shipped multi-sense leaks + `ma`) with per-sense filtering; fix `form_of` first-sense dedup dropping `48` modern plural mappings (`Wege -> Weg`, `Sterne -> Stern`, ...); remove case-insensitive fallback in `is_modern_standalone_word()`; strip `slang`/`uncommon` glosses in `_extract_glosses()`; read `raw_tags` in `build_index()`; fix `_LEMMA_HEAD_TEMPLATES` (`de-prop`, `de-adjective`); fix `_detect_inflection_only()` dropping `alle` (`det`/`pron`).
- **Verb, pronoun & IPA accuracy (`F09`–`F18`, `F23`):** Prefer authoritative `de-verb` headword for preterite; fix 2sg sibilant form (`verstoßen -> du verstößt`); fix `-ern` 1sg present (`51` verbs, standard `-ere`/`-re` handling); fix `#0572 jungen` 1-row table; stop forcing optional-reflexive verbs to `sich <verb>` and include reflexive pronouns in reflexive conjugation tables; fix IPA selection/formatting (`note`, `Standard-German`, `_BAD_IPA_TAGS`, trailing hyphen, double-IPA, `[...]` vs `/.../`); fix `#0057 kein`/`#0033 sie` case tables and add missing declinable `DET`/`PRON` case tables; verify dual-auxiliary Bundesdeutsch accuracy and strong/weak verb separation.
- **Do-Not-Overcorrect Guardrails (5 Dismissed):** Keep legitimately all-senses-uncountable nouns (`Stress`, `Zucker`, `Kapital`, `Applaus`, `Pech`, `Verstand`, `Globalisierung`, `Konsum`, `Futter`); keep `N-Dekl.` on the 5 `-ns` nouns (`Name`, `Glaube`, `Gedanke`, `Wille`, `Funke`); keep `#3302 das Regime` (`REQ-VOC-09`).

### 4.2 Vocabulary Selection, Folding, Goethe A1+A2 & Taste (`src/anki_german/vocab.py` — 22 Confirmed + Q2/Q4/Q5)
Report: [`audit/vocab-selection:docs/audit/vocab-selection.md`](https://github.com/wblakecaldwell/anki-german-roots-first/blob/audit/vocab-selection/docs/audit/vocab-selection.md)
- **Structural pairs & filtering (`F01`–`F06`, Q4):** Restore `Gehalt|noun|n` ("salary") ahead of `Gehalt|noun|m`; restore all 4 `REQ-AUDI-06` dual-separability verb pairs (`umgehen`, `wiederholen`, `überlegen`, `übersetzen`); keep only the 5 approved countries/continents (`Deutschland`, `Österreich`, `die Schweiz`, `Europa`, `Amerika`) + languages + holidays and drop all 6 cities (`Berlin`, `München`, `Hamburg`, `Köln`, `Frankfurt`, `Wien`), 9 brands, 25 city/state demonyms, 2 Swiss `ss` duplicates (`ausser`, `Grösse`), Austrian/Swiss/regional leaks, and 30 proper-name/English-word homographs (`Johannes`, `Tesla`, `German`, ...).
- **Frequency folding & deduplication (`F07`–`F12`, `F15`–`F17`, `F22`):** Fix Pass 1 standalone-before-`form_of` hijacks and multi-target case-insensitive Zipf splitting (`verbracht -> verbrechen`, `fällt -> fällen`); fix 37 fem. `-e` adjectival nouns soaking plural/masc. frequency (and 7 `-er` twins); fix Pass 3 asymmetric `p_other` (`42` entries) and `p_self == 0` resurrection (`4`); strengthen Pass 2 sentence-initial discount (`25` spurious capitalized nouns, restore `hallo`, fix `nein` `#1,221`); narrow participial filter (`470` drops incl. `weiß`, `schlicht`, `gerecht`); remove hardcoded blocks (`Mal`, `Ihr`); fix `_POS_PRIORITY` (`27` hijacks) and 5 silent `_PREFERRED_POS_OVERRIDE` failures; fix `14` wrong-gender selections; add deterministic tiebreakers to `by_slot` (`29` ties) and `deduped.sort` (`16` ties) and remove `len(morph)` bias.
- **Closed A1 sets & Goethe A1+A2 `>= 95%` (`F13`–`F14`, Q2):** Achieve 100% on all 11 closed A1 sets (`März`, all numbers + un-hijack `null`/`eins`/`sieben`, colors `weiß`/`orange`/`rosa`/`lila`, `Ihr`/`einige`/`alle`/`ab`/`Mal`) and `>= 95%` lemma overlap against official Goethe A1+A2 PDFs (currently `82.82%`), including promoting `fernsehen|verb|sep` and other split Goethe A1/A2 separable verbs into **Core Entries** (Q2).
- **Classroom-Safe (PG) & gloss hygiene (`F18`–`F21`, Q5):** Strip all `vulgar`/`offensive`/`derogatory`/`pejorative`/`slang`/`euphemistic`/`rude` senses across all 36 Core + 3 Added Root secondary-gloss leaks; remove 6 crude-slang/nonstandard headwords (`geil`, `Bernd`, `festen`, `ma`, `Weib`, `Knast`), Added Root `vergewaltigen`, and Core Entries `#4066 Vergewaltigung` & `#4222 Selbstmord` (Q5); fix non-clinical glosses/examples on `Sex`, `Nazi`, `umbringen`, `Holocaust`.
- **Do-Not-Overcorrect Guardrails (10 Dismissed):** Retain languages, holidays, national demonyms, 6 lexicalized acronyms (`PC`, `CD`, `DJ`, `DVD`, `WLAN`, `SMS`), non-vulgar colloquialisms (`Maul`, `krass`, `blöd`, `doof`, `sexy` with clean glosses), and remaining neutral historical/news words under `REQ-VOC-09`.

### 4.3 Compound Decomposition, Root Filtering & Spaced Ordering (`src/anki_german/compounds.py`, `order.py` — 21 Confirmed + Q1)
Report: [`audit/compounds-ordering:docs/audit/compounds-ordering.md`](https://github.com/wblakecaldwell/anki-german-roots-first/blob/audit/compounds-ordering/docs/audit/compounds-ordering.md)
- **Strict Lead Time & A1 Floor (`F01`–`F03`):** Eliminate all `84` (`87` Production) Lead Time `< 80` violations (both early A1-clamped and mid/late rank-space drift) by scheduling in final queue-index space and shifting early compounds past `#0180` (`ADR-0002`); close latent A1 Floor breach at `order.py:356`; recursively decompose and schedule all **Added Roots** (`68/157` currently unanalyzed -> `5` inversions); enforce depth `<= 2` in `#0101`–`#0300` and depth `<= 3` deck-wide (capping `Unabhängigkeit` depth-4 chain via `scheduling_overrides.depth_capped_edges` while preserving linguistic `parts`).
- **Promotable Root filter (`F04`–`F06`, `F17`, Q1):** Replace case-blind `zipf >= 3.0` with case-preserving folded lemma rank `<= 15,000` (`REQ-ROOT-03`), dropping `~40` invalid Added Roots (`> 15,000`, case-inflated `>= 5x`, archaic/derogatory/regional/bound-only, fossil `Mahl`), moving `bedingt`/`gerecht` to Core, fixing `umstellen|sep`, `abhängen` ("to depend on"), and `Schirm` ("umbrella; screen, shield"), keeping `Tritt|noun|m` (`#13,024`, Q1), and excluding all 8 semantically drifted pulled-forward Core edges (`P01`–`P08`: `gemein`, `Hang`, `Schrank -> einschränken`, `zügig`, `manch`, `nötigen`, `fügen -> verfügen`, `scheiden -> entscheiden/unterscheiden`) plus leaked fossils (`Wirt`, `Mahl`, `Weile`) to **Excluded Root** (`Story`-only).
- **Analyzer & template precision (`F07`–`F16`, `F18`–`F21`):** Fix `_resolve_part_in_lexicon()` lookup order (`5` hijacks); add POS/separability/gender/sense-aware homograph resolution; fix directional `ein-` (`28` + `6` numeral) misresolving to `ein|article|`; enforce case-sensitive `is_modern_standalone_word()` (`11` prefixes); keep capitalized `Auto` out of `_BOUND_PREFIXES`; parse `com+`, `ety`/`etymon`, `surf`/`surface analysis` (`150` + `12` entries); strip foreign-language arguments (`grc:`, `la:`, `fr:`) & template syntax (`25`–`26` leaks); fix multi-template selection dropping affixes/bypassing fossil filters; fix `OPAQUE_FUNCTION_POS` (`zusammen`); render prefixes left of roots (`293` cards), populate all Excluded-Root glosses (`138/138`), display queue positions in `PrerequisiteFor` (`548/548`), blank `StorySource` when `Story` is empty (`172`).
- **Do-Not-Overcorrect Guardrails (6 Dismissed):** Keep `deverbal` (`53`) and `back-form` (`17`) as `Story`-only (never DAG prerequisites); keep `Gabe`, `bewähren`, and `wandeln` (verify reflexive `"to change/transform"` gloss); keep `überraschen -> rasch`, the `15` legitimate participial/agent/variant rewrites, and `weg`.

### 4.4 Card Content, Taste, Templates & `verify-release` (`enrich.py`, `export_apkg.py`, `verify.py` — 19 Confirmed + Q3)
Report: [`audit/card-content-verify:docs/audit/card-content-verify.md`](https://github.com/wblakecaldwell/anki-german-roots-first/blob/audit/card-content-verify/docs/audit/card-content-verify.md)
- **Content & US English (`F01`, `F02a`, `F03a`, `F04`–`F07`, `F18`):** Enforce US English spelling/idioms in prompt + deterministic QA (`24` primary + `17` secondary UK spellings; `36` + `2` UK idioms); rewrite all `6` PG violations (`Johannes`, `Mist`, `Sex`, `vergewaltigen`, `Selbstmord`, `erschießen`); fix `24` ungrammatical/wrong-valency/Swiss-`ss`/gender-mismatched `ExampleDE` cards, `9` lowercased language adjectives, `10` detached-prefix inseparable verbs, and `25` bolding bugs (`verify_example_de` must reject extra/partial/determiner bolds and verify both stem + prefix for separable verbs); strip `\x7f` control chars; fix `verify_quote` loopholes.
- **Excluded-Root Etymologies & Disambiguation (`F09`–`F16`, `F20`):** Populate `138/138` blank Excluded-Root glosses and missing stories (`#0475 Daten`, `4` quote-blanked, `#5118 Nationalpark`); enforce 3-element Excluded-Root story structure (`19` missing root name, `9` missing literal meaning), 1–2 sentences (`15` 3-sentence stories), `<= 40` words, zero Markdown (`2`), zero jargon/Dutch cognates (`2`+`2`), `>= 8`-char quotes (`8`), fix `#1073 Star` mnemonic; make `resolve_etymology_context()` POS-aware (fixing `#3230 Moderne` false `"to rot"` etymology); fix `DisambigHint` spoilers (`Not`, `inne`, `32` compound-in-`not:`, `27` reverse-root, `3` `> 48`c, `144` redundant POS, `359` unneeded) and `5` `ExampleEN` German leaks.
- **Renderer & Zero-Slack `verify-release` (`F17`, `F19`, Q3):** Fix dead `.sec:last-of-type`, `.is-prereq` override on `129` nouns, missing `is-prereq` on Prod back, duplicate `ExampleEN` on Prod back, missing `cefr-*` tags on `157` Added Roots, stale repo URLs, and 44 cache orphans; remove `.source-line` footers (Ticket #11); rename `.conj-table`/`.conj-extra`/`.pronoun`/`.form` -> `.gram-table`/`.gram-extra`/`.gram-label`/`.gram-val` (Q3); rewrite `verify.py` to **100% pass (0.0% slack)** across every invariant including `02 Production` `cards.due` parity, `html.unescape()` on `ExampleDE`, unindexed ZIP check, zero HTML / balanced Markdown, `order_sha256` match, and 15+ previously missing gates.
- **Do-Not-Overcorrect Guardrails (3 Dismissed + 5 Exclusions):** Do not alter US-acceptable variants (`F02b`), rank-based CEFR ceilings (`F08`, `0/5,157` violations), valid non-PG cards in `F03b` triage bucket, `7` genuine Dutch loanword histories, or `7` informative subtype POS hints in `DisambigHint`.

### 4.5 Local German ASR & Audio Pipeline (`src/anki_german/audio.py` — 17 Confirmed)
Report: [`audit/local-asr-audio:docs/audit/local-asr-audio.md`](https://github.com/wblakecaldwell/anki-german-roots-first/blob/audit/local-asr-audio/docs/audit/local-asr-audio.md)
- **Pipeline correctness (`F01`–`F12`, `F16`, `F20`):** Restrict `\bevent\.` pattern so `"Event"` never becomes `"eventuell"` (`F01`); strip ASCII DEL `\x7f` (`F02`); key dual-separability verb pairs (`umgehen`, `wiederholen`, `überlegen`, `übersetzen`) by separability with stress verification (`F03`, `REQ-AUDI-06`); implement 6-dimension `REQ-AUDI-07` cache key (`text`, `separability`, `voice_id`, `model_id`, `tempo`, `ref_audio_sha256`) (`F04`); fix duplicate trailing period after quotes (`F05`, `REQ-AUDI-08`); commit reproducible `qwen3_ref_b1_teacher.wav`, `.txt`, and VoiceDesign script with SHA-256 verification (`F06`, `REQ-AUDI-09`); remove Piper fallback & make Qwen3 the sole default (`F07`, Ticket #11); fix `19` ungrammatical `tts_word` inputs (`F08`); quarantine QA-failed clips instead of saving as valid, fail CLI exit code, stop `status.json` reset on resume, and handle `NaN` (`F09`); add `:level=false` to FFmpeg `alimiter=limit=0.95:level=false` so peaks stay `< 0.99` (`F10`); replace `> 500 B` silence check with active-RMS floor (`>= -29.0 dBFS` words / `>= -26.0 dBFS` sentences, fixing `#4044 sexy` at `-33.63 dBFS`, `F11`/`F16`); fold untracked `data/generate_qwen3_audio.py` into `src/anki_german/audio.py`, clean `87` cache orphans, integrate local MLX German ASR (`primeline/whisper-large-v3-turbo-german` + `primeline/whisper-large-v3-german` second opinion) into `src/anki_german/asr.py` (`F11`/`F12`); fix brittle `"080x" in vid_lower` pace check (`F20`).
- **Speech defects to regenerate & ASR-verify (`F13`–`F15`):** Regenerate all `35` Tier-1 + `8` Tier-2 word MP3s (`der Chip`, `der Button`, `der Schirm`, `der Schuh`, `der Kieler`, `beinhalten`, `der Gruß`, `das My`, `elf`, ...) and `12` (+1 borderline `#4216 House`) sentence MP3s (`2:2`, `My`, `First`, `Grußkarten`, `Harz`, `befehligt`, ...), spot-check `6` Tier-3 edge cases, and fix `11` broken/typo `ExampleDE` source texts.
- **Do-Not-Overcorrect Guardrails (3 Dismissed):** Keep audited article+noun liaison allowlist (`die Version`/`Vision`/`Fusion`/`Wiese`, `F17`), Swiss `ss` ASR normalization (`ß -> ss` in Whisper comparison, `F18`), and natural dialog pauses (`#0243 gerne`, `#0071 ja` regenerated only for `F05` trailing period, `F19`).

### 4.6 Documentation Split, Parity, Visuals & Hygiene (`README.md`, `docs/`, Legal Docs — 16 Confirmed + Q3)
Report: [`audit/docs-parity-hygiene:docs/audit/docs-parity-hygiene.md`](https://github.com/wblakecaldwell/anki-german-roots-first/blob/audit/docs-parity-hygiene/docs/audit/docs-parity-hygiene.md)
- **URLs, Legal & History (`F01`, `F07`, `F08`, `F12`):** Replace all `3` tracked + `6` `.apkg` stale `wblakecaldwell/anki-german` URLs; apply all 6 Ticket #11 legal/attribution fixes (`LICENSE.md` `deck/` + `tqdm`, `NOTICE.md` upstream `wordfreq` Twitter clause, clickable Google Books Ngrams link, zero Piper references); squash commits 1+2 in Phase 0 (`F07`).
- **Audience boundaries & Developer docs (`F03`, `F04`, `F09`–`F11`, `F13`–`F15`):** Remove `11` internal-jargon leaks from Learner docs (`README.md`, `docs/STUDY_GUIDE.md`); add Developer/Auditor hub links (`REQUIREMENTS.md`, `GLOSSARY.md`, `docs/adr/`) and eliminate current-vs-target contradictions; fix `14` `GLOSSARY.md` `_Avoid_` drifts in `docs/TECHNICAL.md` (exempting Learner prose); fix broken 4->6 col GFM table at `TECHNICAL.md:238`, `4` OOB/imprecise `file:line` citations, `early_rank_cutoff` attribution (`order.py`), undocumented heuristics, and numeric inaccuracies.
- **Parity & Visuals (`F02`, `F05`, `F06`, `F16`):** Reconcile all excluded-root prose (`der Wirt`, `das Wehr`, `das Haupt`, `Mahl`, `Weile`) and `README.md`/`STUDY_GUIDE.md` counts with the final `.apkg`; regenerate `docs/compound_wall.svg` (full `#5,001..#5,1xx` tail included, exact legend counts, `>= 10 px` callout clearance) and all 5 `docs/cards/*.png` screenshots directly from the verified v1.0 `.apkg`.
- **Clean-Room Verdict (`F17`):** **0/3 Dismissed (Unanimous CLEAN PASS)** across all 5 files in `../tainted/`, tracked repo, and git history.

---

## 5. Phased Execution Roadmap & Estimated Cost

| Phase | Scope & Deliverables | Key Requirements | Est. Compute / Human Time |
| --- | --- | --- | --- |
| **Phase 0: Git History Cleanup** | Squash commits `2a21fd5` + `350d2e1` into clean base commit; replay `3df2e8a` and `87f6219` intact; rebase all 10 read-only branches (`research/*`, `audit/*`, `prototype/yaml-cli-ux`, `spec/v1-remediation`) onto replayed commit 4; force-push before branch protection is enabled. | `REQ-LIC-07` | ~10 min (agent + git) |
| **Phase 1: Licensing, Piper Removal & Spec Amendments** | Remove `--extra piper`, `piper-tts`, and Piper backend/CLI flags; apply all 6 legal/attribution fixes (`LICENSE.md`, `NOTICE.md`, `ATTRIBUTION.md`, `export_apkg.py` URLs & Ngrams link); add `PyYAML`, `pytest`, `pytest-cov`, `ruff` to `pyproject.toml` & regenerate `uv.lock` (0 GPL/AGPL); apply the 7 `docs/REQUIREMENTS.md` amendments (§3). | `REQ-LIC-01..06`, `REQ-CODE-03` | ~30 min |
| **Phase 2: Core Deterministic Pipeline + Unit Tests** | Fix all 23 Wiktionary (`wiktionary.py`), 22 Vocab (`vocab.py`, + Q2 `fernsehen`, Q4 5-countries/drop-6-cities, Q5 drop `Vergewaltigung`/`Selbstmord`), and 21 Compounds/Ordering (`compounds.py`, `order.py`, + Q1 keep `Tritt`) confirmed defects; rebuild `wiktionary_v2.db`, `lexicon_5000.json`, `plan_5000.json`; write deterministic `tests/` enforcing `>= 90%` line coverage on each core module and `>= 1` regression test per confirmed defect. | `REQ-VOC-01..09`, `REQ-ROOT-01..09`, `REQ-CARD-02..04`, `REQ-CODE-04,06` | ~2–4 hr dev + ~5 min local build |
| **Phase 3: Card Source YAML, Deck Order & CLI UX** | Build `src/anki_german/store.py` (26 shards `deck/cards/a.yaml`–`z.yaml`, `PyYAML`, zero raw HTML + balanced/terminated Markdown tests, coupled `example`/`story`, `locked_fields`, `--refresh-grammar`), `deck/order.yaml` loader/writer/hasher (`order_sha256`), `inspect-order --with-compounds`, and responsive Rich `regenerate <key>` (coupled cherry-picking + approval preview); retire `data/clean_content_cache.db` from all runtime paths. | `REQ-SRC-01..10`, `REQ-ROOT-12` | ~2–3 hr dev + `pytest` (`>= 90%` on `store.py`) |
| **Phase 4: Surgical Card Bootstrap, LLM Regen & Order Sign-Off** | Fix `enrich.py` prompt/QA/POS-aware etymology/disambig clustering; migrate verified-clean unchanged cards from `data/clean_content_cache.db` -> `deck/cards/*.yaml`; run additive `generate-content` / targeted regen on ~500–900 new/changed/flagged cards (`gemma-4-31b-it`, `--concurrency 4`); run 100% automated order checks + final 3-agent Consensus Diagnosis review of final ~125 **Added Roots** and `#0001`–`#0300` -> maintainer ~5-min skim -> stamp `sign_off` (`order_sha256`) in `deck/order.yaml`. | `REQ-CARD-01..15`, `REQ-ROOT-11` | **~30–60 min local LLM** + ~5 min maintainer skim |
| **Phase 5: Audio Pipeline, Surgical MP3 Migration & 100% Local ASR** | Commit reproducible Qwen3 reference voice (`qwen3_ref_b1_teacher.wav`, `.txt`, VoiceDesign script, SHA-256); fix all 17 `audio.py` defects + build `src/anki_german/asr.py` (100% local MLX `primeline/whisper-large-v3-turbo-german` + `whisper-large-v3-german` second opinion); re-key ~9,300+ verified-clean unchanged MP3s to 6-dimension `REQ-AUDI-07` hash; synthesize ~600–1,000 new/changed/flagged clips; run **100% full-deck local ASR + acoustic sweep** until 0 confirmed defects remain. | `REQ-AUDI-01..09` | **~20–30 min Qwen3-TTS + ~30 min full ASR sweep** |
| **Phase 6: Renderer, Zero-Slack `verify-release`, `verify-pr`, CI & Branch Protection** | Rewrite `export_apkg.py` reading straight from `deck/` (remove `.source-line` footers, rename 4 CSS classes per Q3, fix template/CSS/tag bugs); rewrite `verify.py` (0.0% slack, all invariants + `02 Production` `cards.due` parity + `order_sha256`); build `anki-german verify-pr <PR#>` (`Tier 0/1/2` + sticky PR comment + commit-pinned `local-hardware-verify`); ship `.github/workflows/ci.yml` (`ruff`, `pytest --cov` `>= 85%`/`>= 90%`, YAML/order invariants, stale URLs, zero-GPL `uv.lock`); **enable GitHub `main` Branch Protection / Ruleset** (§7). | `REQ-AUD-07`, `REQ-ROOT-10`, `REQ-CODE-04,06,07,08`, `REQ-LIC-05,06` | ~2–3 hr dev + CI run |
| **Phase 7: Docs, Visuals, Final Verification & v1.0.0 Release** | Update `README.md`, `docs/STUDY_GUIDE.md`, `docs/TECHNICAL.md` (3-audience split, 0 jargon leaks, 0 `GLOSSARY.md` `_Avoid_` hits in dev docs, fixed tables/citations/metrics); regenerate `docs/compound_wall.svg` and all 5 `docs/cards/*.png` from the built `.apkg`; run fresh-clone ref-voice SHA-256 check, `uv run pytest --cov`, `anki-german verify-release` (0 failures), and cut GitHub Release `v1.0.0`. | `REQ-DOC-01..04`, `REQ-AUDI-09` | ~1–2 hr + ~15 min release check |

**Total Local GPU/ASR Compute Budget (Surgical Bootstrap, Q6):** **~1.5–2 hours** (~30–60 min Gemma 4 + ~20–30 min Qwen3-TTS + ~30 min full-deck local MLX ASR sweep), saving ~6+ hours vs. a cold rebuild while enforcing the exact same 100% zero-tolerance bar across every card and MP3.

### Phase 0 Exact Execution Checklist (`REQ-LIC-07`)
```bash
# 1. Verify working tree is clean and inspect current 4 commits on main
git status && git log --oneline -n 4
# Expected: 87f6219 (4), 3df2e8a (3), 350d2e1 (2), 2a21fd5 (1)

# 2. Create a local backup tag before rewriting (deleted locally after verification)
git branch backup/pre-squash-main main

# 3. Squash commits 1+2 (2a21fd5 + 350d2e1) into a clean root commit, replaying commits 3 & 4 intact:
#    Use an orphan commit from tree 350d2e1 (clean licensing/notices) as new commit 1,
#    then cherry-pick 3df2e8a (new commit 2) and 87f6219 (new commit 3).
git checkout --orphan clean-main 350d2e1
git commit -m "Initial release: German 5000 Roots First clean-room pipeline, Qwen3-TTS audio, and docs"
git cherry-pick 3df2e8a 87f6219

# 4. Rebase all 10 read-only reference branches onto new HEAD (replayed 87f6219)
for b in \
  research/upstream-licenses \
  research/baselines-asr \
  audit/wiktionary-morphology \
  audit/compounds-ordering \
  audit/vocab-selection \
  audit/local-asr-audio \
  audit/card-content-verify \
  audit/docs-parity-hygiene \
  prototype/yaml-cli-ux \
  spec/v1-remediation; do
  git rebase --onto clean-main 87f6219 "$b"
done

# 5. Fast-forward main to clean-main, verify zero references to 2a21fd5 / piper MIT claim, and force-push
git branch -f main clean-main && git checkout main && git branch -D clean-main
git log --all --grep="piper" -S "piper-tts (MIT" --oneline  # must be empty
git push --force-with-lease origin main \
  research/upstream-licenses research/baselines-asr \
  audit/wiktionary-morphology audit/compounds-ordering \
  audit/vocab-selection audit/local-asr-audio \
  audit/card-content-verify audit/docs-parity-hygiene \
  prototype/yaml-cli-ux spec/v1-remediation
git branch -D backup/pre-squash-main
```

---

## 6. Offline Test Suite (`pytest-cov`) & GitHub Actions CI Plan (`REQ-CODE-04,06,07`)

### 6.1 `tests/` Structure & Coverage Gates (`REQ-CODE-04,06`)
Add `[dependency-groups] dev = ["pytest>=8.3", "pytest-cov>=6.0", "ruff>=0.9"]` in `pyproject.toml`. All tests run 100% offline via `uv run pytest` using compact synthetic Kaikki/Leipzig/YAML fixtures (zero network, zero GPU, zero LLM):

- `tests/test_wiktionary.py` — `>= 90%` coverage on `wiktionary.py` (all 23 confirmed defects + 5 guardrails).
- `tests/test_vocab.py` — `>= 90%` coverage on `vocab.py` (all 22 confirmed defects, closed A1 sets, Goethe overlap fixture, Q2/Q4/Q5 rules).
- `tests/test_compounds.py` — `>= 90%` coverage on `compounds.py` (all analyzer/filter defects, Q1 `Tritt`, fossil exclusions, `com+`/`ety`/`surf`, directional `ein-`).
- `tests/test_order.py` — `>= 90%` coverage on `order.py` (A1 Floor `#0001`–`#0100`, strict Lead Time `>= 80` in queue space, recursive Added Roots, depth `<= 2` / `<= 3`, `scheduling_overrides`).
- `tests/test_store.py` — `>= 90%` coverage on `store.py` (26-shard alphabetical routing, deterministic sort, zero raw HTML tags, strictly balanced/terminated bold/italic Markdown, coupled `example`/`story`, `locked_fields` preservation on `--refresh-grammar`, `order_sha256` verification, additive-only `generate-content`, frozen `build-plan` guard).
- `tests/test_enrich.py` — prompt & deterministic QA gates (`verify_example_de` bolding, `verify_quote`, US English, PG filter, `\x7f` stripping, POS-aware etymology, `DisambigHint` spoiler/POS checks).
- `tests/test_audio.py` — 6-dimension `REQ-AUDI-07` cache key, dual-separability verb hashes, `\bevent\.`, duplicate trailing `.`, `alimiter=limit=0.95:level=false`, active-RMS floor, QA-fail quarantine, `asr.py` normalization & allowlist logic.
- `tests/test_export_apkg.py` — Markdown `**...**` -> `<b>...</b>` rendering, zero `.source-line` footers, renamed `.gram-*` classes, Production back template parity, `PrerequisiteFor` queue positions, `cefr-*` tags, repo URLs & Ngrams link.
- `tests/test_verify.py` — `>= 90%` coverage on `verify.py` (0.0% slack, `02 Production` `cards.due` parity, unindexed ZIP detection, `order_sha256` tamper failure, empty `Story` / non-empty `StorySource` failure).
- `tests/test_cli.py` — `inspect-order --with-compounds`, Rich `regenerate` non-TTY/scripted flows, `verify-pr` Tier 0/1/2 diff classification & sticky comment formatting, Qwen3 default CLI options.
- `tests/test_deck_invariants.py` — live offline validation of tracked `deck/cards/*.yaml` and `deck/order.yaml` (runs on every GitHub PR in < 5 seconds).
- `tests/test_hygiene.py` — zero stale `wblakecaldwell/anki-german` URLs (excluding `docs/audit/` if present), `uv.lock` zero-GPL/AGPL check with explicit `locate==1.1.1` wheel-`LICENSE` verification, Markdown table integrity.

**Enforced `pytest-cov` thresholds (`REQ-CODE-06`):**
- Overall `src/anki_german/`: **`>= 85%` line coverage** (`--cov-fail-under=85`).
- Per-module deterministic gate (enforced in CI via `coverage json` check script): **`>= 90%` line coverage** on each of `wiktionary.py`, `vocab.py`, `compounds.py`, `order.py`, `verify.py`, and `store.py`.

### 6.2 GitHub Actions Workflow (`.github/workflows/ci.yml`, `REQ-CODE-07`)
Triggers on `push` (all branches) and `pull_request` (`main`), running on standard `ubuntu-latest` CPU runners (`uv sync --frozen --dev`, zero GPU/LLM/network downloads):
1. **Lint & Format (`ruff`):** `uv run ruff check src tests` + `uv run ruff format --check src tests`.
2. **Unit Tests & Coverage:** `uv run pytest --cov=src/anki_german --cov-report=term-missing --cov-report=json --cov-fail-under=85`, followed by a 15-line Python gate asserting `>= 90.0%` line coverage on each of the 6 core deterministic modules.
3. **Deck Invariants:** `uv run pytest tests/test_deck_invariants.py tests/test_hygiene.py` (validates `deck/cards/*.yaml`, `deck/order.yaml`, zero raw HTML, balanced Markdown, A1 Floor, Lead Time `>= 80`, depth caps, zero stale repo URLs, zero GPL/AGPL across all of `uv.lock` with `locate==1.1.1` wheel-`LICENSE` verification).

---

## 7. Exact GitHub Branch Protection Configuration Steps (`REQ-CODE-08`, Execute in Phase 6)

Apply **in Phase 6** right after `.github/workflows/ci.yml` has passed at least once on `main` and `anki-german verify-pr <PR#>` has been tested on a smoke PR (so both status check contexts are registered by GitHub):

### Option A — Via `gh api` (GitHub Repository Ruleset on `main`, Recommended)
```bash
gh api --method POST repos/wblakecaldwell/anki-german-roots-first/rulesets \
  --input - <<'EOF'
{
  "name": "Protect main (v1.0 release & community PRs)",
  "target": "branch",
  "enforcement": "active",
  "conditions": {
    "ref_name": {
      "include": ["refs/heads/main"],
      "exclude": []
    }
  },
  "rules": [
    { "type": "deletion" },
    { "type": "non_fast_forward" },
    {
      "type": "pull_request",
      "parameters": {
        "required_approving_review_count": 0,
        "dismiss_stale_reviews_on_push": true,
        "require_code_owner_review": false,
        "require_last_push_approval": false,
        "required_review_thread_resolution": true
      }
    },
    {
      "type": "required_status_checks",
      "parameters": {
        "strict_required_status_checks_policy": true,
        "required_status_checks": [
          { "context": "ci" },
          { "context": "local-hardware-verify" }
        ]
      }
    }
  ]
}
EOF
```

### Option B — Via GitHub Web UI
1. Go to **Settings -> Rules -> Rulesets -> New ruleset -> New branch ruleset**.
2. Name: `Protect main (v1.0 release & community PRs)`, Enforcement: **Active**, Target: **Default branch (`main`)**.
3. Enable:
   - **Restrict deletions** and **Block force pushes**.
   - **Require a pull request before merging** (with **Require conversation resolution before merging**).
   - **Require status checks to pass** -> enable **Require branches to be up to date before merging**, and add both required checks:
     1. `ci` (from `.github/workflows/ci.yml` on GitHub-hosted `ubuntu-latest`)
     2. `local-hardware-verify` (commit-pinned status posted by maintainer running `uv run --extra qwen3 anki-german verify-pr <PR#>` on local Apple Silicon — no persistent self-hosted runner).
4. **Verify:** Open a test PR editing one card's `example.en` (Tier 0), verify GitHub blocks merge until both `ci` and `anki-german verify-pr <PR#>` report `success` on the latest `head_sha`, then confirm pushing a new commit resets `local-hardware-verify` until re-run on the new SHA.

---

## 8. Release Sign-Off Gate (`v1.0.0` Checklist)

Before tagging `v1.0.0` and uploading `german-5000-roots-first.apkg` to GitHub Releases:
- [ ] Phase 0 complete: commit `2a21fd5` unreachable from all branches on `origin`.
- [ ] Zero GPL/AGPL across entire `uv.lock`; `--extra piper` completely removed.
- [ ] `uv run ruff check src tests` and `uv run pytest --cov` pass (`>= 85%` overall, `>= 90%` on all 6 core deterministic modules, `>= 1` regression test per confirmed defect).
- [ ] `deck/cards/a.yaml`–`z.yaml` pass 100% zero-HTML, balanced-Markdown, and `REQ-CARD` checks.
- [ ] `deck/order.yaml` passes 100% automated invariants + final 3-agent Consensus review + maintainer quick skim + `order_sha256` stamp.
- [ ] 100% of bundled word and sentence MP3s pass local MLX `primeline/whisper-large-v3-turbo-german` (+ `whisper-large-v3-german` second opinion) and acoustic checks (`peak < 0.99`, active RMS above floor) with 0 confirmed speech defects.
- [ ] `anki-german verify-release` passes with **0 failures (0.0% slack)** across both `01 Recognition` and `02 Production`.
- [ ] Fresh-clone Qwen3 reference voice SHA-256 check passes (`REQ-AUDI-09`).
- [ ] `README.md`, `docs/STUDY_GUIDE.md`, `docs/TECHNICAL.md`, `docs/compound_wall.svg`, and all 5 `docs/cards/*.png` match the built `.apkg` with 0 stale URLs and 0 contradictions.
- [ ] GitHub `main` Branch Protection ruleset active and smoke-tested (`ci` + `local-hardware-verify`).
