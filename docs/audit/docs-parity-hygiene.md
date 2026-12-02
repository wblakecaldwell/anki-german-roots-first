# Documentation Split, Audience Boundaries, `.apkg` Parity, & Clean-Room Hygiene Audit

**Wayfinder Ticket:** [Audit documentation split, audience boundaries, .apkg parity, and clean-room hygiene](https://github.com/wblakecaldwell/anki-german-roots-first/issues/7)  
**Parent Map:** [v1.0 Release Readiness Audit & Remediation Spec](https://github.com/wblakecaldwell/anki-german-roots-first/issues/1)  
**Requirements Audited:** `REQ-DOC-01`, `REQ-DOC-02`, `REQ-DOC-03`, `REQ-DOC-04`, `REQ-LIC-05`, `REQ-LIC-06`, `REQ-LIC-07`, `REQ-CODE-02`, `REQ-CODE-03`, `REQ-CODE-05` (plus `REQ-AUD-01..06`, `REQ-LIC-02`, and surfaced cross-ticket impacts for `REQ-CARD-06/07/09/12/13/14`, `REQ-ROOT-04/05/08`)  
**Artifacts Audited:** All 14 repository Markdown docs (`README.md`, `docs/STUDY_GUIDE.md`, `docs/TECHNICAL.md`, `docs/REQUIREMENTS.md`, `GLOSSARY.md`, `docs/adr/*`, `LICENSE.md`, `NOTICE.md`, `ATTRIBUTION.md`, `AGENTS.md`, `docs/agents/*`), `docs/compound_wall.svg`, all 5 `docs/cards/*.png` screenshots (inspected visually), `src/anki_german/*.py` (`10` files, `7,225` LOC), `pyproject.toml`, `uv.lock`, `data/german-5000-roots-first.apkg` (`5,157` notes / `10,311` cards / `10,289` MP3s), `data/plan_5000.json`, `data/lexicon_5000.json`, `data/clean_content_cache.db`, `data/wiktionary_v2.db`, all 4 commits on `main` (`2a21fd5`, `350d2e1`, `3df2e8a`, `87f6219`), and all 5 read-only clean-room reference files in `../tainted/` (`deck.apkg`, `english-deutsch-compounds.apkg`, `compounds-test.apkg`, `enrichment_cache.db`, `full_build.log`).  
**Upstream License Input:** Incorporated verified findings from [Verify upstream dataset, model, and uv.lock dependency licenses](https://github.com/wblakecaldwell/anki-german-roots-first/issues/2) (`research/upstream-licenses:docs/research/upstream-licenses.md`).  
**Deterministic Script:** [`docs/audit/scripts/audit_docs_parity.py`](./scripts/audit_docs_parity.py) (independently verified and hardened by 3 isolated agents per `REQ-AUD-05`).

---

## 1. Methodology & Audit Protocol (`REQ-AUD-01`..`REQ-AUD-06`)

1. **Blind Independent Discovery (3 isolated agents, zero access to `known-issues.md`):** Three fresh independent discovery auditors inspected all tracked docs, visuals (`docs/compound_wall.svg`, `docs/cards/*.png`), legal notices, `src/anki_german/*.py`, `data/german-5000-roots-first.apkg`, all 4 commits in public git history, and `../tainted/` in isolated contexts without reading `known-issues.md`. Three of the four prior hypotheses in `known-issues.md` §6 (`H6.1`, `H6.3`, `H6.4`) were rediscovered blindly by **3/3** agents, alongside 14 additional candidate defect classes. Prior hypothesis `H6.2` (`der Wirt` standalone-card contradiction) was caught during Phase 2 cross-check and expanded deterministically to uncover two additional leaked `_OPAQUE_FOSSIL_ROOTS` (`Mahl` and `Weile`) plus standalone core cards `Wehr` and `Haupt`.
2. **Deterministic Audit Script & 3-Agent Verification (`REQ-AUD-05`):** A single strictly read-only script (`docs/audit/scripts/audit_docs_parity.py`, checks `C01`–`C14`) reproduced and quantified every testable check. Three **fresh** isolated Script-Verifier & Adjudicator agents independently audited every check, caught real script bugs (`C04` hardcoded imprecise-range detection missing `cli.py:124-182`, `C05` false-target regex on `enrich.py`, `C07` checking only 6 README examples instead of all 20 `_OPAQUE_FOSSIL_ROOTS`, `C12` dead `avoid_terms` loop + double-counting + `README.md:14` false positive, `C13` missing git-history clean-room scan, `C14` skipping 3 of 5 `tainted/` files and counting `.card`/`.nightMode`, and future CI self-matching in `C01`/`C14`). Every bug was patched and re-verified before final tallying.
3. **3-Agent Consensus Diagnosis Adjudication (`REQ-AUD-01`..`REQ-AUD-04`):** The same 3 fresh isolated adjudicators independently inspected primary evidence and cast explicit `CONFIRM` or `DISMISS` votes across all 18 docket items (`F01`–`F18`) and all 4 §6 prior hypotheses (`H6.1`–`H6.4`).

### Consensus Tally Summary
- **Confirmed (3/3 unanimous): 16 defect items (`F01`–`F16`)** — enter the v1.0 Remediation Spec (`F11` unanimously scoped to Developer & Auditor docs only, exempting Learner plain English).
- **Contested (2/3 majority): 1 item (`F18`)** — escalated to maintainer with all 3 independent positions and evidence for [Triage Contested (2/3) findings and sign off on the v1.0 Remediation Spec](https://github.com/wblakecaldwell/anki-german-roots-first/issues/12) (`REQ-AUD-03`).
- **Dismissed (0/3 unanimous non-defects / clean passes): 1 docket item (`F17`: Clean-Room Separation — 0/3 CLEAN PASS) + 2 explicit scope exclusions** documented below so remediation does not over-correct valid prose or Anki built-in CSS classes.

---

## 2. Prior Hypotheses Verdict (`known-issues.md` §6, `REQ-AUD-06`)

| Hypothesis | Blind Discovery | Final 3/3 Verdict | Verified Scope vs. Prior Claim |
| --- | --- | --- | --- |
| **H6.1** Repo rename URLs (`wblakecaldwell/anki-german`) | 3/3 blind | **CONFIRMED (3/3)** | Exact: **3** stale tracked URL hits (`README.md:7`, `src/anki_german/export_apkg.py:70` x2) and **6** embedded stale links across all **3** decks inside `data/german-5000-roots-first.apkg` (`col.decks`). Zero in `.apkg` models or notes. (`docs/REQUIREMENTS.md:135` intentionally quotes the banned slug in `REQ-LIC-06`.) |
| **H6.2** `der Wirt` standalone-card contradiction (`#3587`) | 0/3 blind (caught in Phase 2) | **CONFIRMED (3/3) — expanded scope** | Confirmed `der Wirt` (`Wirt\|noun\|m`) is a standalone `pulled_forward` prerequisite card at **`#3587`** (`PrerequisiteFor: Landwirt (#3533)`), flatly contradicting `README.md:97,103,106` and `docs/cards/story_only_archaic.png`. **Expanded:** `das Wehr` (`#4880`, `core`) and `das Haupt` (`#4946`, `core`) are also standalone core cards in `.apkg`, AND scanning all 20 `_OPAQUE_FOSSIL_ROOTS` in `compounds.py` surfaced **2 additional promoted/added fossil roots** leaking through the exact same compound-vs-derivation loophole: **`das Mahl`** (`#4529`, `added_missing` for `Mahlzeit`) and **`die Weile`** (`#2337`, `pulled_forward` for `langweilig`). |
| **H6.3** Markdown, line-citation, SVG, & screenshot nits | 3/3 blind | **CONFIRMED (3/3) — expanded scope** | Confirmed all 4 sub-claims: (a) `docs/TECHNICAL.md:238` has 2 unescaped `\|` pipes breaking a 4-col GFM row into 6 cols; (b) 2 out-of-bounds citations (`vocab.py:826-1020` [1,019 lines], `enrich.py:1052-1200` [1,192 lines, omitting `normalize_primary_gloss` at 1039]) **plus 2 imprecise ranges** (`export_apkg.py:27-90` overshooting into `_BOLD_*_TOKEN`, and newly caught `cli.py:124-182` truncating `benchmark_models_cmd` ending at line `183`); (c) `docs/compound_wall.svg` Panel 2 silently drops `#5,001..#5,157` (**62** cards: `56` green + `6` amber) + legend/footnote/label/clearance bugs; (d) all 5 `docs/cards/*.png` visually reproduce live `.apkg` defects and require regeneration. |
| **H6.4** Pre-release git history commit `2a21fd5` | 3/3 blind | **CONFIRMED (3/3) — expanded scope** | Confirmed `2a21fd5:NOTICE.md:74` falsely labels GPL-3.0-or-later `piper-tts` as `(MIT License)`. **Expanded:** `2a21fd5` also shipped `piper-tts>=1.8.0` as a **default core dependency** (`pyproject.toml:14`), misquoted Robyn Speer's `wordfreq` NOTICE (`"maiden name"` paraphrase), omitted the `wordfreq` Twitter notice, labeled shipped deck/media as `Apache 2.0` (`TECHNICAL.md:16`, `ATTRIBUTION.md`), and all 4 commits (`2a21fd5`, `350d2e1`, `3df2e8a`, `87f6219`) carry stale `wblakecaldwell/anki-german` URLs. **Zero** clean-room violations exist in any commit (`0/4`). Critical handoff to [Decide optional --extra piper GPL policy and public git history cleanup](https://github.com/wblakecaldwell/anki-german-roots-first/issues/11). |

---

## 3. Confirmed Findings Entering the v1.0 Remediation Spec (3/3 Unanimous)

### F01: Stale repository URLs (`wblakecaldwell/anki-german`) in tracked files and shipped `.apkg`
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-LIC-06`, `REQ-CODE-07`
- **Root Cause:** Repository was renamed to `wblakecaldwell/anki-german-roots-first`, leaving legacy links in `README.md` and `src/anki_german/export_apkg.py` that were baked into the shipped `.apkg` deck descriptions.
- **Verified Impact (`C01`):**
  - `README.md:7`: `[Latest GitHub Release](https://github.com/wblakecaldwell/anki-german/releases/latest)` (1 stale URL).
  - `src/anki_german/export_apkg.py:70`: links to `.../wblakecaldwell/anki-german/blob/main/LICENSE.md` and `.../NOTICE.md` (2 stale URLs).
  - `data/german-5000-roots-first.apkg` (`collection.anki2` -> `col.decks`): all 3 decks (`German 5000: Roots First`, `::01 Recognition`, `::02 Production`) embed both stale URLs (**6** stale links inside `.apkg`; `0` in card templates or note fields).
- **Remediation Spec:** Replace all 3 tracked occurrences with `wblakecaldwell/anki-german-roots-first`, rebuild `.apkg`, and add a CI check in `.github/workflows/ci.yml` (`REQ-CODE-07`) plus a `verify-release` check (`REQ-LIC-06`) that rejects `wblakecaldwell/anki-german(?![-/]roots-first)\b` across tracked files (exempting `docs/REQUIREMENTS.md:135`'s negative rule text and `docs/audit/` historical reports) and all `.apkg` deck descriptions/templates/notes.

---

### F02: Excluded-root standalone-card contradiction (`der Wirt`, `das Wehr`, `das Haupt`, plus leaked `_OPAQUE_FOSSIL_ROOTS` `Mahl` & `Weile`)
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-DOC-03`, cross-ref `REQ-ROOT-04`
- **Root Cause:** `src/anki_german/compounds.py:460` applies `_OPAQUE_FOSSIL_ROOTS` (20 roots, including `Wirt`, `Mahl`, `Weile`) only to suffix derivations (`is_suffix_deriv`), while `_COMPOUND_FOSSIL_ROOTS` contains only `{"Wehr", "Haupt"}`. Consequently, `Wirt|noun|m` (`freq_rank = 4300`) was promoted as a `pulled_forward` prerequisite card at `#3587` for `Landwirt (#3533)`, while `README.md:97,103,106` and `docs/cards/story_only_archaic.png` assert there is no standalone/promoted card for `der Wirt`. Additionally, `das Wehr` (`#4880`, `core`) and `das Haupt` (`#4946`, `core`) exist as standalone core entries in `.apkg`, and two more `_OPAQUE_FOSSIL_ROOTS` (`Mahl|noun|n` `#4529` `added_missing` for `Mahlzeit`, `Weile|noun|f` `#2337` `pulled_forward` for `langweilig`) leaked through the same compound path.
- **Verified Impact (`C07`):**
  - `Wirt|noun|m`: `#3587` (`pulled_forward` from `#4300`, `PrerequisiteFor: Landwirt (#3533)`) — directly falsifies `README.md:103,106` and `story_only_archaic.png` (`"No standalone card for fossil Wirt"`).
  - `Wehr|noun|n`: `#4880` (`core`, `freq_rank = 4725`, `Definition = "dam, weir"`) and `Haupt|noun|n`: `#4946` (`core`, `freq_rank = 4786`, `Definition = "head; chief"`) — unpromoted core cards (making `README.md:98` `"would introduce Wehr"` misleading without clarification).
  - Additional leaked `_OPAQUE_FOSSIL_ROOTS`: `Mahl|noun|n` (`#4529`, `added_missing` for `Mahlzeit (#4456)`) and `Weile|noun|f` (`#2337`, `pulled_forward` for `langweilig (#2297)`), plus unpromoted core cards `Kunde` (`#926`) and `Wesen` (`#2366`).
  - Verified genuinely absent from `.apkg`: `Magd`, `Geselle`, `Dings`.
- **Remediation Spec:** (1) Coordinate with [Audit compound decomposition, root filtering, and spaced DAG scheduler](https://github.com/wblakecaldwell/anki-german-roots-first/issues/5) to ensure `compounds.py` handles compound-vs-derivation fossil gating consistently (`Wirt`, `Mahl`, `Weile`); (2) in `README.md:94-108` and regenerated `docs/cards/story_only_archaic.png`, distinguish clearly between **"never added or promoted as a prerequisite for this compound"** vs. **"not present anywhere in the 5,000 core words"** (and pick genuinely absent examples such as `die Magd` for `das Mädchen` and `der Geselle` for `die Gesellschaft` for the "no standalone card" visual).

---

### F03: Broken GFM Markdown table in `docs/TECHNICAL.md:238`
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-DOC-04`
- **Root Cause:** `docs/TECHNICAL.md:238` (4-column QA gate table) contains two unescaped `|` characters inside an inline code regex span: `` `r"(?:^|\s)[a-zäöüß](?:\s|$)"` ``. Under GitHub-Flavored Markdown (GFM), unescaped `|` splits table cells even inside backtick spans, turning the 4-column row into **6 columns** and pushing `Failure Recovery` and `Verified Deck Result` off the right edge of the table (by contrast, `mich\|mir\|dich\|dir\|sich\|uns\|euch` later on the same line is properly escaped).
- **Verified Impact (`C03`):** `1` broken GFM table row across all 14 Markdown files (`0` broken relative links, `0` broken anchors).
- **Remediation Spec:** Escape both pipes (`\|`) inside the regex span on `docs/TECHNICAL.md:238` -> `` `r"(?:^\|\s)[a-zäöüß](?:\s\|$)"` `` (matching the escaped pipes already used on the same line), and add GFM table-column parity validation to offline CI.

---

### F04: Out-of-bounds and imprecise `file:line` citations in `docs/TECHNICAL.md`
- **Vote:** 3/3 Confirmed (expanded in Phase 3 to include `cli.py:124-182`) | **Requirements:** `REQ-CODE-02`, `REQ-DOC-04`
- **Verified Impact (`C04` — AST-verified across all 13 `file.py:line` citations):**
  1. **Out of bounds (`docs/TECHNICAL.md:115`):** cites `vocab.py:826-1020`, but `src/anki_german/vocab.py` has **1,019 lines** (line 1020 does not exist).
  2. **Out of bounds + omitted helper (`docs/TECHNICAL.md:246`):** cites `enrich.py:1052-1200`, but `src/anki_german/enrich.py` has **1,192 lines** AND the same paragraph describes `normalize_primary_gloss()` which begins at **`enrich.py:1039`**.
  3. **Truncated function (`docs/TECHNICAL.md:214` — caught in Phase 3):** cites `cli.py:124-182` for `benchmark_models_cmd()`, stopping 1 line early before its final executable statement `console.print(table)` at **`cli.py:183`**.
  4. **Overshoots into unrelated symbols (`docs/TECHNICAL.md:280`):** cites `export_apkg.py:27-90` for Parameterized Voice Attribution, but `_build_source_line_html()` ends at line **86**; lines `89–90` are unrelated HTML sanitizer tokens (`_BOLD_OPEN_TOKEN`, `_BOLD_CLOSE_TOKEN`).
- **Remediation Spec:** Prefer durable symbol names (`module.py::func_name`) or auto-verified line ranges in `docs/TECHNICAL.md` when updating for v1.0, and validate every `file.py:A-B` citation against actual line counts and AST symbol bounds in offline CI.

---

### F05: `docs/compound_wall.svg` Panel 2 truncates cards `#5,001..#5,157`, contradicts its legend, and has footnote/label/clearance flaws
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-DOC-03`, `REQ-DOC-04`
- **Verified Impact (`C06` — decoded directly from SVG `<rect>` XML heights at `230/240 px/card` against `plan_5000.json`):**
  1. **Silent tail truncation (`docs/compound_wall.svg:102-131`):** Panel 1 ("Before", 10 bars `#1..#5,000`) sums to **`1,696`** (`1,142` green + `134` amber + `420` red — 100% exact match to `plan_5000.json`). Panel 2 ("After") also draws only **10 bars (`0.5k`–`5k`, `#1..#5,000`)**, summing to **`1,634`** (`1,502` green + `132` amber + `0` red) and **silently dropping all 62 compound/derived cards (`56` green + `6` amber) in positions `#5,001..#5,157`**!
  2. **Self-contradicting amber legend (`docs/compound_wall.svg:144`):** Legend claims `Rare/archaic root — no standalone card (138 cards)`, whereas Panel 1 plots **`134`** amber cards (`4` cards — `notwendig`, `Werkstatt`, `Adler`, `Funk` — carry both red and amber parts and are shadowed by red: `134 + 4 = 138`) and Panel 2 plots only **`132`** amber cards (`6` amber cards are truncated in `#5,001..#5,157`: `132 + 6 = 138`).
  3. **Incomplete footnote (`docs/compound_wall.svg:150` & `README.md:104`):** Footnote states `Not plotted: 189 fused function words...`, omitting the **3** non-function univerbations (`zufrieden`, `dementsprechend`, `Dankeschön`; total `192` per `docs/TECHNICAL.md:181`).
  4. **Off-by-one highlight label (`docs/compound_wall.svg:34-35`):** Shaded box covers blocks 2–3 (`#501–#1,500`) but is labeled `THE WALL (#500–#1,500)`.
  5. **Tight callout clearance (`docs/compound_wall.svg:135`):** White callout box bottom (`y = 149.0`) clears bar `2.5k` top (`y = 152.5`) by only **`3.5 px`**.
- **Remediation Spec:** Regenerate `docs/compound_wall.svg` directly from the v1.0 `deck/order.yaml` via a tracked deterministic script: include an 11th bar (`5.2k` or `5k+`, clearly marked as partial block `#5,001..#N`, or normalize as % of block) so Panel 2 plots 100% of deck cards (`total == Panel 1`), align legend/footnote counts (`189` function words + `3` univerbations, noting red precedence if kept), fix `#501–#1,500`, and increase Panel 2 headroom so callout clearance is `>= 12 px`.

---

### F06: All 5 `docs/cards/*.png` screenshots bake in live `.apkg` defects and require post-rebuild regeneration
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-DOC-03` (cross-ref `REQ-CARD-06`, `REQ-CARD-07`, `REQ-CARD-09`, `REQ-CARD-12`, `REQ-CARD-13`)
- **Verified Impact (`C09` + visual inspection of all 5 PNGs):** Every visible field across all 10 rendered cards in `docs/cards/*.png` matches `data/german-5000-roots-first.apkg` verbatim — which means all 5 shipped screenshots prominently display live defects that will be fixed in v1.0:
  - `moved_scheiden_entscheiden.png`: `scheiden` shows raw frequency ranks (`#403`, `#1364`, `#4077`) instead of queue positions (`#0426`, `#1466`, `#4232`); `entscheiden` puts prefix `ent-` to the right of `scheiden`; `scheiden` example (`"Sie haben sich nach zehn Jahren geschieden."`) is awkward/missing `lassen`.
  - `moved_arbeiter_mitarbeiter.png`: `der Arbeiter` shows raw rank `(#354)` instead of queue `#0374`.
  - `added_wickeln_entwickeln.png`: `wickeln` and `entwickeln` show raw ranks (`#679`, `#2751`, `#285`); `entwickeln` puts `ent-` to the right of `wickeln`; `wickeln` example (`"Ich wickle das Geschenk ein."`) uses separable verb `einwickeln`; `die Entwicklung` story spells French `développement` unaccented (`developpement`).
  - `added_glied_mitglied.png`: `das Glied` shows raw rank `(#481)` instead of queue `#0510`.
  - `story_only_archaic.png`: `Magd` and `Wirt` cells render completely blank glosses (`<div class="part-gloss mono"></div>`); top-right overlay claims `"No standalone card for fossil Wirt"` (false — `der Wirt` is `#3587`).
- **Remediation Spec:** Regenerate all 5 `docs/cards/*.png` screenshots deterministically from the rebuilt v1.0 `.apkg` after all `REQ-CARD-*`, `REQ-ROOT-*`, and `F02` remediations land, and assert zero screenshot-to-`.apkg` drift before release.

---

### F07: Public git history contains inaccurate prior license claims and stale repo URLs (Handoff to Ticket #11)
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-LIC-07`, `REQ-LIC-06`
- **Verified Impact (`C13` — all 4 commits on `main` audited):**
  - **Commit `2a21fd5`** (*"Initial release: German 5000 Roots First pipeline, Qwen3-TTS audio, and docs"*):
    1. `2a21fd5:NOTICE.md:74`: **Falsely labeled GPL-3.0-or-later `piper-tts` as `(MIT License)`**.
    2. `2a21fd5:pyproject.toml:14`: Shipped GPL-3.0-or-later `"piper-tts>=1.8.0"` in **default core `[project].dependencies`** (with no `license = "MIT"` and no GPL/weak-copyleft disclosure in `LICENSE.md`).
    3. `2a21fd5:NOTICE.md:22-41`: Claimed verbatim `wordfreq` NOTICE while paraphrasing it (inserting unsourced `"which is her maiden name"`) and omitting Google Books terms and the Twitter notice.
    4. `2a21fd5:docs/TECHNICAL.md:16` and `2a21fd5:ATTRIBUTION.md`: Labeled shipped deck/media as `Apache 2.0` instead of `Apache 2.0 model / CC BY-SA 4.0 bundled deck media`.
    5. `2a21fd5:README.md:7`: Contained stale `wblakecaldwell/anki-german` URL.
  - **Commits `350d2e1`, `3df2e8a`, `87f6219`:** Fixed the `2a21fd5` `piper-tts` MIT falsehood and core-dep placement, but retained stale `wblakecaldwell/anki-german` URLs (`README.md:7`, `export_apkg.py:70`) and omitted `tqdm` (`MPL-2.0 AND MIT`) from `LICENSE.md:32`.
  - **Clean-room git history check (`C13`):** **0 / 4 commits** contain any clean-room violation or forbidden tainted identifier.
- **Remediation Spec (Handoff to [Decide optional --extra piper GPL policy and public git history cleanup](https://github.com/wblakecaldwell/anki-german-roots-first/issues/11)):** Because `2a21fd5` remains reachable on public `main`, literal compliance with `REQ-LIC-07` requires deciding in Ticket #11 whether to (a) squash/orphan-reset pre-v1.0 public history onto a clean single v1.0 release root commit before tagging `v1.0.0`, or (b) keep history intact and explicitly narrow `REQ-LIC-07` to released tags/HEAD with a public correction note.

---

### F08: Upstream attribution & license disclosure gaps across `LICENSE.md`, `NOTICE.md`, and `.apkg` metadata
- **Vote:** 3/3 Confirmed (with sub-part nuance documented below) | **Requirements:** `REQ-LIC-05`, `REQ-LIC-02`
- **Verified Impact (`C02`, cross-verified with Ticket #2's upstream license audit):**
  1. **`LICENSE.md:5` (`REQ-LIC-02` — 3/3 unambiguous):** CC BY-SA 4.0 scope omits `deck/` (`deck/cards/*.yaml`, `deck/order.yaml` per `ADR-0001`).
  2. **`LICENSE.md:32` (`REQ-LIC-05` — 3/3 unambiguous):** Weak-copyleft disclosure for `uv sync` / `--extra qwen3` lists `frozendict` (`LGPL-3.0-only`) and `certifi` (`MPL-2.0`), but **omits `tqdm==4.70.1` (`MPL-2.0 AND MIT`)** present in `uv.lock` under `--extra qwen3`.
  3. **`.apkg` deck description (`src/anki_german/export_apkg.py:73` — 3/3 unambiguous):** Lists all 8 required sources, but leaves `Google Books Ngrams` unlinked while upstream terms request linking `http://books.google.com/ngrams` (and every sibling source on line 73 is already linked).
  4. **`NOTICE.md:51` (`REQ-LIC-05` — 3/3 minor sync):** Matches `wordfreq==3.1.1` PyPI `METADATA` verbatim, but omits the closing clause `, and does not contain any content from after Twitter's sale.` present in upstream GitHub `rspeer/wordfreq` `NOTICE.md`. Syncing to upstream `NOTICE.md` ensures strict Apache 2.0 §4(d) parity.
  5. **Sub-part nuance — inline sub-sources in `LICENSE.md:31` & 1-line `.apkg` card footers (`export_apkg.py:84`):** Currently `LICENSE.md:31` delegates to `NOTICE.md` (omitting `SUBTLEX-DE`, `OpenSubtitles`, `Google Books Ngrams` inline) and `.apkg` card footers read `CC BY-SA 4.0 · Wiktionary/Kaikki · wordfreq (incl. SUBTLEX-DE) · Leipzig Corpora · Qwen3-TTS (Apache 2.0 model)` (omitting `OpenSubtitles`, `Google Books Ngrams`, `Gemma 4`). While legally linking to `NOTICE.md` / `.apkg` deck description suffices (Adjudicator 1 cautioned against bloating mobile card footers), `REQ-LIC-05` currently mandates all 8 sources on all 5 surfaces.
- **Remediation Spec:** (1) Update `LICENSE.md:5` (add `deck/`), `LICENSE.md:32` (add `tqdm` `MPL-2.0 AND MIT`), `NOTICE.md:51` (append post-sale Twitter clause), and `export_apkg.py:73` (hyperlink `http://books.google.com/ngrams`); (2) for `LICENSE.md:31` and `export_apkg.py:84`, either add a concise parenthetical (`wordfreq [incl. SUBTLEX-DE, OpenSubtitles, Google Books Ngrams]` + `Gemma 4`) to satisfy `REQ-LIC-05` verbatim (~45 extra chars) OR amend `REQ-LIC-05` in Ticket #12 to distinguish full notice surfaces (`NOTICE.md`, `ATTRIBUTION.md`, `.apkg` deck description) from summary footers.

---

### F09: Internal pipeline, SQLite, model, and developer-fallback jargon leaked into Learner docs
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-DOC-01`, `REQ-DOC-02`
- **Verified Impact (`C10` — 11 hits across Learner docs):**
  - `docs/STUDY_GUIDE.md:9`: ``(`due = 1..5157` in `01 Recognition` and `due = 1..5154` in `02 Production`)`` exposes raw Anki SQLite column name `due` instead of Anki UI terminology ("New card position `#0001`–`#5157`").
  - `README.md:75, 102`: exposes internal Python package and cutoff syntax (`` `wordfreq` Zipf >= 3.0 ``).
  - `README.md:120, 133`: exposes internal Stage 2 QA terminology (`verbatim Wiktionary quote verification`, `Unverified etymology stories`).
  - `README.md:121, 131`: exposes TTS parameter size, license split, and `atempo` factor (`Qwen3-TTS 1.7B, Apache 2.0 model, slowed to 0.80x learner pace`) inside learner feature bullets instead of plain learner phrasing ("clear, slightly slower neural German voice").
  - `README.md:142`: exposes developer-only `--extra piper` fallback (`optional Piper-Scratch (CC0 1.0 voice)`) on the learner landing page even though Piper is not in the `.apkg` learners download.
- **Remediation Spec:** Rewrite these passages in plain learner English ("roughly top 15,000 modern German words", "verified against Wiktionary", "slightly slower German voice", "sequential card positions `#0001`–`#5157`") and keep `wordfreq` Zipf thresholds, model parameter sizes/`0.80x` tempo, QA gate names, SQLite `due` columns, and optional fallback TTS details strictly inside `docs/TECHNICAL.md`, `NOTICE.md`, and `ATTRIBUTION.md`.

---

### F10: Missing Developer & Auditor hub links and unlabeled current-checkpoint vs. v1.0-target contradictions
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-DOC-01`, `REQ-DOC-02`
- **Verified Impact (`C11`):**
  - **Missing hub links:** Neither `README.md` (`:7-10`, `:138-142`) nor `docs/TECHNICAL.md` contains ANY link to `docs/REQUIREMENTS.md`, `GLOSSARY.md`, or `docs/adr/` (`0001-yaml-source-of-truth.md`, `0002-strict-lead-time-and-a1-floor.md`), even though `REQ-DOC-01` designates them core Developer & Auditor docs.
  - **Unlabeled contradictions:** Both ADRs lack a `Status:` header and are written in present tense (`"We store all frozen card content in... deck/cards/*.yaml"`, `"Lead Time >= 80... hold simultaneously with zero exceptions"`), directly contradicting `docs/TECHNICAL.md` across **4** active behaviors: (1) SQLite `clean_content_cache.db` vs `ADR-0001` YAML `deck/`; (2) `47–91` lead time (`84` sub-80 roots) vs `ADR-0002` strict `>= 80`; (3) `verify.py` `>= 98%` slack (`TECHNICAL.md:329`) vs `REQ-AUD-07` 100% pass; (4) `order.py:221` non-recursive Added Roots vs `REQ-ROOT-05` recursive decomposition.
- **Remediation Spec:** (1) Add a `Developer & Auditor Documentation` index block in `docs/TECHNICAL.md` (and a concise link in `README.md:138-142`) linking `docs/REQUIREMENTS.md`, `GLOSSARY.md`, and `docs/adr/`; (2) add explicit `Status: Accepted (Target v1.0 — pending implementation)` headers to both ADRs until implemented, then update `docs/TECHNICAL.md` in lockstep when v1.0 lands so zero contradictions remain.

---

### F11: `GLOSSARY.md` `_Avoid_` terminology drift in Developer & Auditor documentation
- **Vote:** 3/3 Confirmed **SCOPED STRICTLY TO DEVELOPER & AUDITOR DOCS** (3/3 unanimous exemption of Learner docs & `NOTICE.md`) | **Requirements:** `REQ-DOC-01`
- **Verified Impact (`C12` — all 31 `GLOSSARY.md` `_Avoid_` terms scanned, zero double-counting):**
  - **`docs/TECHNICAL.md` (`14` confirmed hits):** `synthesized roots` (L179, L195, L200, L206, L290 -> **Added Roots**), `missing root` (L194 -> **Added Root**), `modern root(s)` (L168, L194 -> **Promotable Root**), `lead gap` / `gap = 82/85` (L76, L190, L191, L204 -> **Lead Time**), `High German` (L87 -> **Bundesdeutsch**), `standard German` (L105 -> **Bundesdeutsch**).
  - **Explicit 3/3 Scope Boundary (DO NOT enforce on Learner docs):** All 3 adjudicators independently rejected forcing internal spec vocabulary (`Bundesdeutsch`, `Promotable Root`, `Added Root`) onto Learners in `README.md` or `docs/STUDY_GUIDE.md` (where natural English like `"modern root"` or `"Standard German"` is clearer and preserves `REQ-DOC-01`/`REQ-DOC-02` audience separation). Only unify `docs/STUDY_GUIDE.md:81` (`"root buffer"` -> `"lead time"`, matching `README.md:43`) and remove inaccurate `"fossil"` wording under `F02`/`F06`. Also confirmed `README.md:14` (`"standard German frequency decks"`) is a non-defect (means "typical frequency decks").
- **Remediation Spec:** Align all 14 hits in `docs/TECHNICAL.md` with `GLOSSARY.md` canonical terms (**Bundesdeutsch**, **Lead Time**, **Promotable Root**, **Added Root**, **Excluded Root**, **Core Entry**, **Card Source**, **Deck Order**), and keep `GLOSSARY.md` enforcement in CI scoped strictly to Developer & Auditor docs (`docs/TECHNICAL.md`, `docs/REQUIREMENTS.md`, `docs/adr/`).

---

### F12: CLI & packaging defaults still target optional GPL `--extra piper` instead of shipped Qwen3 release voice
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CODE-02`, `REQ-CODE-03`
- **Verified Impact (`C05`):**
  - `src/anki_german/cli.py:326-330`: `generate-audio --backend` defaults to **`"piper"`**, with help text calling `'piper'` `(fast CC0 CPU)` and `'qwen3'` `(optional Apple Silicon MLX Apache 2.0)`.
  - `src/anki_german/cli.py:427, 461-463`: `package-apkg --audio-dir` defaults to `DEFAULT_AUDIO_DIR` (`data/audio_cache`, Piper's cache) and falls back `resolved_voice_id` to `DEFAULT_VOICE_PATH.stem` (`de_DE-thorsten_scratch-medium`).
  - `src/anki_german/audio.py:1, 18-19` & `src/anki_german/export_apkg.py:668-669, 898-899`: module docstrings and function defaults also point to Piper.
- **Remediation Spec:** Flip all CLI, `audio.py`, and `export_apkg.py` defaults and help strings to target the shipped Qwen3 release voice (`backend="qwen3"`, `DEFAULT_QWEN3_AUDIO_DIR`, `DEFAULT_QWEN3_VOICE_ID`), coordinated with Ticket #11's decision on whether to remove `--extra piper` altogether.

---

### F13: Wrong module attribution in `docs/TECHNICAL.md:173, 184` for `early_rank_cutoff` and `early_max_depth`
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CODE-02`
- **Verified Impact (`C05`):** `docs/TECHNICAL.md:173, 184` lists `early_rank_cutoff = 300`, `early_max_depth = 2` inside the `### Beginner-Ramp Gating (compounds.py)` table. AST verification confirms **0 occurrences** in `src/anki_german/compounds.py`; both parameters and depth-capping logic live exclusively in **`src/anki_german/order.py:209-210`**.
- **Remediation Spec:** Move the `early_rank_cutoff` / `early_max_depth` documentation row from the `compounds.py` table into the `order.py` scheduler section with accurate citation `order.py::build_clean_plan`.

---

### F14: Undocumented heuristics, scoring bonuses, thresholds, and curated tables in `src/anki_german/*.py`
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CODE-02`
- **Verified Impact (`C05`):**
  - `src/anki_german/vocab.py:970`: Hard Zipf pre-filter `wf_z < 2.2 and tok not in _ALLOWED_NAMES` (`19` entries) omitted from Pass 3 pseudocode (`TECHNICAL.md:137-147`).
  - `src/anki_german/vocab.py:993-994`: `+0.15` score bonus for `CORE_CONTRACTIONS` omitted from Pass 3 pseudocode.
  - `src/anki_german/vocab.py:1001`: Progressive **`-0.35 * idx`** multi-sense penalty (`-0.35` for 2nd sense, `-0.70` for 3rd sense like `Band|noun|f`), whereas `docs/TECHNICAL.md:155` documents only a flat `-0.35` offset.
  - Undocumented curated tables & rules: `vocab.py` (`_PREFERRED_POS_OVERRIDE` `95`, `_BLOCKED_FUNC_CAPITAL_NOUNS` `69`, `_BAD_ALL_SENSE_TAGS` `40`, `UNTESTABLE_PROD_WORDS` `33`, `_EXCLUDED_POS` `16`, `_POS_PRIORITY` `14`, `_DUAL_SEP_VERBS` `8`, `_MULTI_GENDER_NOUNS` `7` [doc omits `Gehalt`], `_TRUE_GERUND_NOUNS` `8`, `_PREFERRED_NOUN_GENDER` `4`); `compounds.py` (`_BOUND_PREFIXES` `45`, `_LINKING_ELEMENTS` `8`, `_OPAQUE_FOSSIL_ROOTS` `20` suffix-only scope vs `_COMPOUND_FOSSIL_ROOTS` `2`).
  - `src/anki_german/enrich.py:1157-1159`: Gender-leak filter applies only when `it.pos == "noun"` and checks full words `masculine|feminine|neuter` in addition to `masc|fem|neut|der|die|das` (`TECHNICAL.md:247` omits the `noun`-only guard and full words).
  - `src/anki_german/verify.py:86-89` (and `export_apkg.py:862`): Divides by `1024 * 1024` (binary MiB) but formats log/error strings with `"MB"` (`exceeds 220 MB limit`), whereas `TECHNICAL.md:323` says `MiB`.
- **Remediation Spec:** Update `docs/TECHNICAL.md` during the v1.0 pipeline rebuild so every active heuristic, cutoff, progressive offset, curated table (and count/role), and `noun`-only guard matches code 1:1; standardize binary size labels in `verify.py` / `export_apkg.py` to `"MiB"`.

---

### F15: Quantitative precision inaccuracies in `docs/TECHNICAL.md`
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CODE-02`, `REQ-DOC-03`
- **Verified Impact (`C05`, `C08`):**
  1. `docs/TECHNICAL.md:107`: Claims all `58` dual-auxiliary verbs render as `hat/ist`. Verified in both `plan_5000.json` and `.apkg` `Conjugation` HTML: **`49` render as `hat/ist` and `9` render as `ist/hat`** (`eingehen`, `flüchten`, `schwimmen`, `auftauchen`, `eintreten`, `spazieren`, `abschieben`, `schweben`, `ablaufen`).
  2. `docs/TECHNICAL.md:224`: Cites a `4,511-word` continuous run; measured from `clean_content_cache.db` `updated_at` timestamps (gap `<= 60s` or `<= 120s`), the continuous run has **`4,510` total rows** (`4,471` in-plan rows) over `16,477.3 s` (`3.654 s/word`).
  3. `docs/TECHNICAL.md:206`: Mentions only the `47`-card `a1_floor` clamp (`Natur #104 -> natürlich #151`) without disclosing that **`84` of `403` promoted/added roots (20.8%)** have Lead Time `< 80` cards (`5` near `a1_floor` at `#101..#105` plus **`79` mid/late-deck roots** displaced to `74–79` cards). (Note: strict `ADR-0002` remediation in Ticket #5 will bring sub-80 roots to `0` for v1.0.)
- **Remediation Spec:** Fix all three figures when regenerating `docs/TECHNICAL.md` metrics against the rebuilt v1.0 `.apkg` (which will also replace the `47–91` range with strict `Lead Time >= 80` once `ADR-0002` lands).

---

### F16: Learner-doc parity discrepancies in `README.md`, `docs/STUDY_GUIDE.md`, and Production back template
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-DOC-03`
- **Verified Impact (`C08`):**
  1. **`README.md:37` (`"first 250 cards 95.6% unchanged"`):** Immediately follows `"first 100 beginner cards 100% unchanged"` (which IS exact positional identity: `100/100` have `position == freq_rank`). In `#1..#250`, however, only **`100/250` (`40.0%`)** keep their exact position; `239/250` (`95.6%`) is only set-membership (`freq_rank <= 250`), and `238/250` (`95.2%`) have `origin == "core"` (`halten` `#177 -> #107` was pulled forward inside `#1..#250`).
  2. **`README.md:25-27` (`420 words` vs `261 + 168 = 429`):** Lists `420 words` followed by sub-bullets `261 times` and `168 times` (`= 429`) without explaining that those are root-occurrence counts across `254` behind-words and `166` missing-words (with `9` multi-root words: `7` having 2 behind parts + `2` having 2 missing parts).
  3. **`README.md:69` (`wohnen` row):** Lists `Unlocks: Wohnung, Einwohner, Wohnzimmer`, omitting `+3 more` present on the `.apkg` card (`6` unlocked words total).
  4. **`docs/STUDY_GUIDE.md:66, 76` vs `.apkg` Template 1 (`Production`) `AFMT`:** `export_apkg.py:411` adds `{{#PrerequisiteFor}}is-prereq{{/PrerequisiteFor}}` on Recognition cards (showing a red signal dot for non-noun prerequisite roots per `STUDY_GUIDE.md:66`), whereas `export_apkg.py:505` omits `is-prereq` from Production backs (`<div class="back-wrap {{GenderClass}}">`), leaving non-noun prerequisite roots with a neutral gray dot on Production backs.
- **Remediation Spec:** (1) Reword `README.md:37` accurately (e.g., `"95%+ of the first 250 cards come from the original top 250"` after v1.0 rebuild); (2) clarify `261` / `168` as root occurrences (or report word counts `254` / `166`); (3) add `+3 more` (or refreshed v1.0 count) to the `wohnen` row; (4) add `{{#PrerequisiteFor}}is-prereq{{/PrerequisiteFor}}` to `_PROD_AFMT`'s `.back-wrap` in `export_apkg.py` so Production backs match Recognition cards and `docs/STUDY_GUIDE.md`.

---

## 4. Contested Finding Escalated to Maintainer (2/3 Majority — `REQ-AUD-03`)

Per `REQ-AUD-03`, the following **1** contested item is escalated verbatim with all three independent positions for maintainer resolution in [Triage Contested (2/3) findings and sign off on the v1.0 Remediation Spec](https://github.com/wblakecaldwell/anki-german-roots-first/issues/12).

### F18: Rename 4 shared conjugation-table CSS class names (`.conj-table`, `.conj-extra`, `.pronoun`, `.form`) for strict clean-room hygiene
- **Vote:** **2/3 CONTESTED** (`CONFIRM` x2: Adjudicators 1 & 3; `DISMISS` x1: Adjudicator 2) | **Requirement:** `REQ-CODE-05`
- **Primary Evidence (`C14`):** `src/anki_german/export_apkg.py:360-391` and `src/anki_german/wiktionary.py:1029-1066` emit zero copied CSS rules from third-party `tainted/deck.apkg` (completely original Swiss A2 CSS-variable grid layout vs classic table padding/hex colors in `deck.apkg`). However, out of `12` overlapping CSS class names (`2` mandatory Anki built-ins `.card`/`.nightMode` + `6` generic `.gender-der/die/das`, `.audio-row`, `.back-wrap`, `.word-main` + `4` conjugation-table classes), the exact 4-class DOM skeleton `<table class="conj-table">...<td class="pronoun">...<td class="form">...</table><div class="conj-extra">` matches `tainted/deck.apkg` as a naming carryover from the author's earlier Nov 30 prototype (`tainted/english-deutsch-compounds.apkg`).
- **All Three Positions:**
  - **Adjudicator 1 (`CONFIRM` — Low-Severity Clean-Room Hygiene):** Proved via side-by-side DOM inspection that the 4-class conjugation skeleton is a concrete naming carryover from the author's prototype styling `tainted/deck.apkg`. Not a copyright violation (`F17` is CLEAN PASS), but renaming these classes (e.g., `ag-*` Swiss A2 prefix) during the `ADR-0001` template refactor is trivial, zero-risk, and makes `REQ-CODE-05` hygiene airtight.
  - **Adjudicator 3 (`CONFIRM` — Low-Severity Hygiene, scoped strictly to 4 classes):** Confirmed the identical 4-class DOM tuple (`conj-table`, `conj-extra`, `pronoun`, `form`). Explicitly ruled that Anki built-ins (`.card`, `.nightMode`) must NOT be renamed and generic classes (`gender-*`, `audio-row`, `back-wrap`, `word-main`) are non-defects. Renaming just the 4 conjugation classes (~10 lines) during the v1.0 YAML HTML renderer refactor eliminates even superficial naming lineage.
  - **Adjudicator 2 (`DISMISS` — Non-Defect / Optional Polish Only):** Zero CSS rules or declarations were copied from `tainted/deck.apkg`, and short functional CSS class names (`.conj-table`, `.pronoun`, `.form`) are non-copyrightable identifiers that do not violate `REQ-CODE-05`. Treating this as a defect overstates clean-room risk; if desired, treat strictly as an optional cosmetic polish note rather than a remediation defect.
- **Decision Needed in Ticket #12:** Confirm whether to include renaming `.conj-table`, `.conj-extra`, `.pronoun`, `.form` (e.g., to `.gram-table`, `.gram-extra`, `.gram-label`, `.gram-val`) in the v1.0 `export_apkg.py` / `wiktionary.py` HTML renderer refactor, or drop as cosmetic.

---

## 5. Dismissed Findings & Explicit Exclusions (0/3 Unanimous — `REQ-AUD-04`)

1. **`F17` (`REQ-CODE-05` — Clean-Room Content, Audio, GUID, & Code Separation) — 0/3 DISMISSED (Unanimous CLEAN PASS):**
   - Independently verified across ALL 5 files in `../tainted/` (`deck.apkg`, `english-deutsch-compounds.apkg`, `compounds-test.apkg`, `enrichment_cache.db`, `full_build.log`), all tracked repo files, and all 4 commits in git history (`C13`, `C14`):
     - **vs. third-party `tainted/deck.apkg` (`5,009` notes, `12,295` decompressed zstd media blobs):** `0` GUID overlap, `0` media SHA-256 overlap, `0` Story exact overlap, `0` Mnemonic exact overlap, `0` `ExampleDE` 8-gram overlap, `0` `Story` 8-gram overlap. The `20` exact normalized `ExampleDE` (`0.39%`) and `13` `ExampleEN` (`0.25%`) matches are 100% 3–7 word universal A1 textbook clichés (`"Berlin ist die Hauptstadt von Deutschland."`, `"Die Kinder spielen im Garten."`, `"Danke für deine Hilfe!"`, `"Das Jahr hat zwölf Monate."`).
     - **vs. author's own Nov 30 prototypes (`english-deutsch-compounds.apkg` [5,163 notes], `compounds-test.apkg` [49 notes], `enrichment_cache.db`, `full_build.log`):** `0` GUID overlap, `0` media overlap, `0` `ExampleDE` 8-gram overlap; small exact story overlap (`34 / 4,039 = 0.84%` vs `enrichment_cache.db`, `66` vs `english-deutsch-compounds.apkg`, `2` vs `compounds-test.apkg`) consists of short formulaic Wiktionary-derived sentences generated independently by the same local `gemma-4-31b-it` model (`v4` vs `v5-clean`).
     - **Tracked repo & git history:** `0` forbidden tainted identifiers across all tracked files and all 4 commits on `main`.
2. **Explicit Exclusion — `GLOSSARY.md` `_Avoid_` Enforcement on Learner Docs & `README.md:14` False Positive (0/3):**
   - All 3 adjudicators rejected forcing internal domain vocabulary (`Bundesdeutsch`, `Promotable Root`, `Added Root`) onto Learner prose in `README.md` or `docs/STUDY_GUIDE.md`, and confirmed `README.md:14` (`"The problem with standard German frequency decks"`) uses `"standard"` to modify `"frequency decks"`, not dialect *Bundesdeutsch*.
3. **Explicit Exclusion — Mandatory Anki & Generic CSS Classes (0/3):**
   - All 3 adjudicators confirmed `.card` and `.nightMode` (mandatory Anki runtime classes) and generic functional classes (`.gender-der/die/das`, `.audio-row`, `.back-wrap`, `.word-main`) are non-defects and must not be renamed.

---

## 6. Deterministic Audit Script Verification Log (`REQ-AUD-05`)

Script: [`docs/audit/scripts/audit_docs_parity.py`](./scripts/audit_docs_parity.py) (14 read-only checks `C01`–`C14`, runs in ~5 seconds against `REPO`, `DATA_DIR`, and `TAINTED_DIR`).

| Check | Verifier Audit Outcome | Fixes Applied & Re-Verified |
| --- | --- | --- |
| **`C01`** (`stale_urls`) | Exact counts (`3` tracked, `1` meta-spec, `6` `.apkg` deck links); flagged future CI self-match once script is tracked. | Excluded `docs/audit/` from self-scan, split literal slug, and added column offset for multi-hit lines (`export_apkg.py:70`). |
| **`C02`** (`attributions`) | Exact matrix & boolean disclosures; caught nuance that `NOTICE.md:51` matches PyPI `wordfreq==3.1.1` `METADATA` verbatim while upstream GitHub `NOTICE.md` adds the post-sale Twitter clause. | Clarified field label & note (`wordfreq_github_twitter_post_sale_clause_in_notice_md`). |
| **`C03`** (`markdown_rendering`) | Exact (`14` files, `1` broken table `TECHNICAL.md:238` [4->6 cols], `0` broken links). | Hardened fence check (`~~~`), separator dash requirement, double-backtick inline-code stripping, `\\|` escape edge case, and GFM space-to-hyphen slugging. |
| **`C04`** (`line_citations`) | Caught hardcoded `export_apkg.py:27-90` check missing `cli.py:124-182` (truncates `benchmark_models_cmd` ending at `183`) and omitted helper `normalize_primary_gloss` (`1039`). | Replaced hardcoding with AST symbol-span verification across all modules — now deterministically catches all **2** OOB + **2** imprecise citations (`vocab.py:826-1020`, `enrich.py:1052-1200`, `cli.py:124-182`, `export_apkg.py:27-90`). |
| **`C05`** (`code_doc_parity`) | Exact LOC/CLI/counts; caught false-target regex `if\s+it\.pos\s*==\s*"noun"` matching `enrich.py:1125` instead of `1157`, duplicate `import ast`, and omitted `_TRUE_GERUND_NOUNS`. | Fixed regex to `gender_leak\s*=\s*it\.pos\s*==\s*"noun"`, removed duplicate import, added `_TRUE_GERUND_NOUNS`, verified `.apkg` `Conjugation` HTML directly (`49` `hat/ist` + `9` `ist/hat`), and reported both all-rows (`4,510`) and in-plan (`4,471`) continuous runs. |
| **`C06`** (`compound_wall_svg`) | Exact XML bar decoding (`P1=1,696`, `P2=1,634`, tail `62`, clearance `3.5 px`). | Removed dead variable `panel2_min_bar_y` and surfaced the `4` Panel 1 red-shadowed amber cards (`notwendig`, `Werkstatt`, `Adler`, `Funk`). |
| **`C07`** (`excluded_roots`) | Exact on 6 README words; caught coverage gap omitting remaining 14 `_OPAQUE_FOSSIL_ROOTS`. | Extended via AST to audit all **20** `_OPAQUE_FOSSIL_ROOTS`, deterministically surfacing `Mahl` (`#4529`) and `Weile` (`#2337`) alongside `Wirt` (`#3587`). |
| **`C08`** (`apkg_metrics`) | Exact across all 28 `.apkg`/plan metrics. | Switched median calculation to `statistics.median`. |
| **`C09`** (`screenshot_cards`) | Exact (`8/11` featured cards with live `.apkg` defects). | Generalized right-side prefix detector beyond 2-part cards (`any(w.endswith("-") for w in part_words[1:])`). |
| **`C10`** (`learner_leakage`) | Exact (`11` hits across `README.md` & `STUDY_GUIDE.md`). | Verified unchanged. |
| **`C11`** (`doc_architecture`) | Exact across all 14 booleans; flagged `REQ-ROOT-05` vs `order.py:221` gap. | Added `order_py_disables_recursive_added_roots` + `requirements_mandates_recursive_added_roots` check and anchored `Status:` header regex. |
| **`C12`** (`glossary_avoid`) | Caught dead `avoid_terms` loop, overlapping double-counts, `README.md:14` false positive, and missing mermaid `gap = 82/85`. | Rewrote completely using all 31 parsed `GLOSSARY.md` terms (longest-first non-overlapping), scanning mermaid labels, excluding `"standard German frequency decks"` & verb `"buffers"`, and separating Dev/Auditor (`14`) from Learner/Legal informational counts. |
| **`C13`** (`git_history`) | Exact on license/URL checks; caught missing git-history clean-room scan (`REQ-LIC-07`) and `2a21fd5:ATTRIBUTION.md`. | Added full-tree clean-room scan across all 4 commits (`0` violations) + `ATTRIBUTION.md` check + accurate PyPI vs GitHub `wordfreq` Twitter note. |
| **`C14`** (`clean_room`) | Exact on `deck.apkg` & `enrichment_cache.db`; caught skipped 3 `tainted/` files, `.card`/`.nightMode` overcount, missing `collection.anki21`, and future CI self-match. | Expanded to audit ALL **5** `tainted/` files (`deck.apkg`, `english-deutsch-compounds.apkg`, `compounds-test.apkg`, `enrichment_cache.db`, `full_build.log`), excluded `docs/audit/`, added `collection.anki21` & `media_decompressed_ok` flag, and separated Anki built-ins from custom CSS classes (`10` non-Anki). |

---

## 7. Cross-Ticket Handoffs & Verified Clean-Pass Summary

### Cross-Ticket Handoffs
- **To [Decide optional --extra piper GPL policy and public git history cleanup](https://github.com/wblakecaldwell/anki-german-roots-first/issues/11):** Commit `2a21fd5` on public `main` contains verified inaccurate license claims (`piper-tts` mislabeled MIT while shipped as a default GPL-3.0+ dependency, misquoted `wordfreq` NOTICE, `Apache 2.0` deck/media) and all 4 commits carry stale `wblakecaldwell/anki-german` URLs (`F07`), while `0/4` commits have clean-room violations. Decision required on squashing/resetting pre-v1.0 public history before tagging `v1.0.0`.
- **To [Triage Contested (2/3) findings and sign off on the v1.0 Remediation Spec](https://github.com/wblakecaldwell/anki-german-roots-first/issues/12):**
  1. **Contested (2/3):** `F18` — whether to rename the 4 shared conjugation-table CSS class names (`.conj-table`, `.conj-extra`, `.pronoun`, `.form`) during the v1.0 template refactor.
  2. **Policy clarity note inside Confirmed `F08`:** Whether to expand compact 1-line `.apkg` card footers (`export_apkg.py:84`) and `LICENSE.md:31` inline with `OpenSubtitles`, `Google Books Ngrams`, `Gemma 4`, `SUBTLEX-DE` to satisfy `REQ-LIC-05` verbatim, or amend `REQ-LIC-05` to distinguish full notice surfaces (`NOTICE.md`, `ATTRIBUTION.md`, `.apkg` deck description) from summary footers.
- **To [Audit compound decomposition, root filtering, and spaced DAG scheduler](https://github.com/wblakecaldwell/anki-german-roots-first/issues/5):** `F02` / `C07` surfaced 3 `_OPAQUE_FOSSIL_ROOTS` (`Wirt` `#3587`, `Mahl` `#4529`, `Weile` `#2337`) promoted/added via compound words because `compounds.py:460` restricts `_OPAQUE_FOSSIL_ROOTS` to suffix derivations; `C08` confirmed `84` sub-80 lead-time roots (`5` floor + `79` mid/late); `C11` flagged `order.py:221` non-recursive Added Roots vs `REQ-ROOT-05`.
- **To [Audit card enrichment, disambiguation hints, templates, and release verifier](https://github.com/wblakecaldwell/anki-german-roots-first/issues/6):** `C08` confirmed `172` `.apkg` notes with empty `Story` and non-empty `StorySource` (`REQ-CARD-14`) and `export_apkg.py:505` Template 1 `AFMT` missing `is-prereq` (`F16`); `C09` confirmed all 5 `docs/cards/*.png` screenshots expose live `PrerequisiteFor` raw ranks (`REQ-CARD-13`), right-side prefixes (`REQ-CARD-12`), blank excluded-root glosses (`REQ-CARD-09`), and `wickeln`/`einwickeln` (`REQ-CARD-06/07`).

### Verified Clean-Pass Baseline (No Action Needed Beyond Post-Rebuild Stat Refresh)
- **Clean-room separation (`REQ-CODE-05`):** Zero content, audio, GUID, or code copying from `../tainted/` (`F17`, 0/3).
- **Markdown links & anchors (`REQ-DOC-04`):** `0` broken relative links and `0` broken internal anchors across all 14 `.md` files (`C03`).
- **Current-checkpoint binary, hash, & scorecard parity:** `7,225` LOC across `10` Python files; `.apkg` `96,934,119` B (`92.44 MiB`), `10,289` `ZIP_STORED` MP3s (`90.05 MiB`, min `2,734` B, max `25,513` B), `5,157` notes / `10,311` cards (`5,157` Rec + `5,154` Prod), `0` `revlog`; `wiktionary_v2.db` (`157.59 MiB`, `110,801` entries, `269,531` `form_of`); all pinned SHA-256 hashes (`kaikki-german.jsonl.gz`, `qwen3_ref_b1_teacher.wav`, Piper `.onnx`/`.onnx.json`), gain calibrations (`+1.4 dB` / `-1.9 dB`), and model benchmarks (`7.95 s/w`, `2.11 s/w`) match docs exactly (and will simply be refreshed once the v1.0 deck is rebuilt).
