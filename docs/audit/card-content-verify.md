# Card Content, Taste, Excluded-Root Etymologies, Templates & `verify-release` Audit (`enrich.py`, `export_apkg.py`, `verify.py` & `.apkg`)

**Wayfinder Ticket:** [Audit card content, taste, excluded-root etymologies, templates, and verify-release](https://github.com/wblakecaldwell/anki-german-roots-first/issues/6)  
**Parent Map:** [v1.0 Release Readiness Audit & Remediation Spec](https://github.com/wblakecaldwell/anki-german-roots-first/issues/1)  
**Requirements Audited:** `REQ-CARD-01`, `REQ-CARD-05`..`REQ-CARD-15`, `REQ-AUD-07`, `REQ-CODE-01` (plus cross-cutting `REQ-AUD-01`..`REQ-AUD-06`, `REQ-ROOT-10`, `REQ-AUDI-06`, `REQ-SRC-04`, `REQ-LIC-05`, `REQ-LIC-06`, `REQ-CODE-04`)  
**Artifacts Audited:** `src/anki_german/enrich.py` (1,192 lines), `src/anki_german/export_apkg.py` (985 lines), `src/anki_german/verify.py` (431 lines), `data/german-5000-roots-first.apkg` (5,157 notes / 10,311 cards / 10,289 MP3s), `data/plan_5000.json` (5,157 items), `data/clean_content_cache.db` (5,201 rows / 1,940 disambig hints), and `data/wiktionary_v2.db` (110,801 entries)  
**Deterministic Script:** [`docs/audit/scripts/audit_card_content.py`](./scripts/audit_card_content.py) (v4 — independently verified and signed off by 3 isolated agents per `REQ-AUD-05`)

---

## 1. Methodology & Audit Protocol (`REQ-AUD-01`..`REQ-AUD-06`)

1. **Blind Independent Discovery (3 isolated agents, zero access to `known-issues.md`):** Three independent agents inspected `src/anki_german/enrich.py`, `src/anki_german/export_apkg.py`, `src/anki_german/verify.py`, and all 5,157 shipped notes in `data/german-5000-roots-first.apkg` (plus `plan_5000.json`, `clean_content_cache.db`, and `wiktionary_v2.db`) in isolated contexts. All four prior hypotheses in `known-issues.md` §4 (`H4.1`–`H4.4`) were independently rediscovered blindly by **3/3** agents, alongside 16+ additional defect classes (including UK spellings/idioms, Classroom-Safe PG failures, `#0044 man` V2 word order, 9 lowercase language adjectives, 12 partial-word boldings, 3 separable bolding bugs, 15 3-sentence stories, dead CSS rules, and stale `.apkg` URLs).
2. **Deterministic Audit Script & 3-Agent Verification (`REQ-AUD-05`):** A single strictly read-only script (`docs/audit/scripts/audit_card_content.py`) quantified every testable invariant across all 5,157 shipped notes, `plan_5000.json`, `clean_content_cache.db`, and `wiktionary_v2.db` (`C01`–`C16`). Three fresh isolated Script-Verifier & Adjudicator agents independently audited every regex, branch, boolean, and count; caught 2 inverted/false-positive static booleans in `C16`, 1 unreachable `elif` branch in `C04/C05`, 3 missed noun-gender mismatches (`#2899 Fakt`, `#3308 Level`, `#4038 Logo`), 11 additional affected cards across `C01`/`C02`/`C14`, and 1 severe homograph etymology hallucination (`F20`: `#3230 Moderne`). All fixes were applied in v4 and unanimously signed off **3/3** before finalizing this report.
3. **3-Agent Consensus Diagnosis Adjudication (`REQ-AUD-01`..`REQ-AUD-04`):** The same 3 fresh isolated adjudicators cast independent `CONFIRM` / `DISMISS` votes across all 22 candidate docket items (`F01`, `F02a`, `F02b`, `F03a`, `F03b`, `F04`–`F20`) and all 4 §4 prior hypotheses (`H4.1`–`H4.4`).

### Consensus Tally Summary
- **Confirmed (3/3 unanimous): 19 defect items** (`F01`, `F02a`, `F03a`, `F04`–`F07`, `F09`–`F20`) — enter the v1.0 Remediation Spec
- **Contested (2/3): 0 items** (zero escalations required from Ticket #6 to Ticket #12)
- **Dismissed (0/3 or 1/3): 3 docket items** (`F02b` 0/3, `F08` 0/3, `F03b` 1/3) **+ 5 explicit sub-item exclusions** (`#2697 schnellen` 1/3, `#4221 Vergewaltigung` example 1/3, `#2959 sauer` 0/3, `7` Dutch loanword histories 0/3, `3` English cognates & `7` informative subtype POS hints in `DisambigHint` 0/3) documented explicitly in §4 so remediation does not over-correct valid cards.

---

## 2. Prior Hypotheses Verdict (`known-issues.md` §4, `REQ-AUD-06`)

| Hypothesis | Blind Discovery | Final 3/3 Verdict | Verified Scope vs. Prior Claim |
| --- | --- | --- | --- |
| **H4.1** `~16` broken or wrong-verb example sentences (`verify_example_de` misses detached separable prefixes, duplicated tokens, wrong valency) | 3/3 blind | **CONFIRMED (3/3) — expanded** | All 16 cited cards verified (`10` detached-prefix verbs `#0132 wickeln`..`#4071 reihen`, `2` broken duplicate-token verbs `#3853 frischen` & `#4567 bahnen`, `4` valency/idiom bugs `#0339 scheiden`, `#2988 umgehen\|sep`, `#4804 verzweifeln`, `#4903 verbrechen`). Actual scope is significantly broader: adds `#0044 man` V2 inversion bug, `9` lowercased language-adjective sentences (`F05`), `8` noun-gender mismatches incl. `#2899 Fakt` (`F04`), `2` Swiss `ss` (`#2339`, `#2710`), `#3813 Letztere`, `#3623 amerikanisch`, `#3495 Gleiche`, `#2780 Laune`, `#0097 weiter`, `#4328 ma`, `3` separable bolding bugs, and `12` partial-word bolding cards (`F07`). |
| **H4.2** `DisambigHint` Production-front spoilers (`\bNot\b`, `inne`, `33` compounds, `~40` redundant POS pills) | 3/3 blind | **CONFIRMED (3/3) — counts refined** | Confirmed `#0668 Not` (`not: Notfall`) and `#4790 inne` (`used in idioms (e.g., 'innehalten')`). Exact verified counts: **`32` unique cards (`33` peer hits)** leaking compounds in `not:` (incl. `#0668`), **`27` unique cards** leaking reverse roots in `not:` (incl. `#1137 niemals -> nie`, `#3134 Notfall -> Not`), **`49` pure bare-POS pills** (up from `~40`) + **`95` genuinely redundant embedded POS hints** (`144` total after excluding `7` informative subtype labels) driven by POS-blind clustering (`243` mixed-POS clusters / `359` unneeded hints), **`3`** hints `> 48` chars, and **`5`** verbatim German/proper-name `ExampleEN` leaks on `02 Production` fronts. |
| **H4.3** Card layout & prose nits (prefixes on right, `172` empty `Story` + stray `StorySource`, `2` Markdown stories, `1` Old English, `1` false mnemonic `Star`, `3` extra-word bolds) | 3/3 blind | **CONFIRMED (3/3) — expanded** | Every sub-claim verified verbatim: **`293`** prefix-right `PartsHTML` cards, **`172`** empty-`Story`/non-empty-`StorySource` notes, **`2`** raw Markdown `*italics*` stories (`#2484 korrekt`, `#5047 Defekt`), **`2`** historical-jargon stories (`#0888 Geburt` Old English + `#2326 tanzen` Middle Low German) + **`2`** gratuitous Dutch cognates (`#1835 niedrig`, `#4772 Opa`), **`1`** factually false mnemonic (`#1073 Star` falsely claims German `Star` is spelled differently from English `star`), and **`3`** unrelated extra bolds (`#0402 Raum`, `#0794 ständig`, `#4784 Maul`). Expanded with **`#3230 Moderne`** false homograph etymology (`F20`), **`15`** 3-sentence stories, **`138/138`** blank Excluded-Root glosses, **`#0475 Daten`** blank Excluded-Root story, and **`8`** `< 8`-char `StorySource` fragments (`#0603 verlassen`: `"ver- ("`). |
| **H4.4** `verify.py` blind spots & no `tests/` suite (`html.unescape`, Production `cards.due`, spoilers/Markdown/templates/unindexed ZIP, `0.98` slack) | 3/3 blind | **CONFIRMED (3/3) — expanded** | Confirmed live: `verify_release()` returns **`passed: True`, `0` failures, `0` warnings** on the defective shipped `.apkg`! Verified `min_example_rate=0.98` / `min_quote_rate=0.98` (`REQ-AUD-07` violation), missing `html.unescape()` on `ExampleDE` (`verify.py:368`), omitted `ord_ == 1` Production `cards.due` parity (`:167, :332`), omitted unindexed ZIP entry check (`:92–123`), silent skips when `plan_path`/`wiktionary_db` absent (`:310, :354`), `15+` missing deterministic release gates, and zero `tests/` directory (`REQ-CODE-04`). |

---

## 3. Confirmed (3/3 Unanimous) Findings & Remediation Specifications (`REQ-AUD-02`)

### Critical / High Severity (12 items)

#### F19: `verify.py` Permits `2%` Slack (`0.98`), Skips Production Parity & 15+ Release Invariants (False Pass on Shipped `.apkg`)
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-AUD-07`, `REQ-ROOT-10`, `REQ-CARD-01`, `REQ-CARD-05`..`REQ-CARD-15`, `REQ-LIC-06`, `REQ-AUDI-06`, `REQ-CODE-01`, `REQ-CODE-04`
- **Root Cause (`verify.py:73-74, 92-123, 162-190, 210-288, 310-425`):**
  1. Defaults `min_example_rate: float = 0.98` and `min_quote_rate: float = 0.98` (`:73–74`) directly violate `REQ-AUD-07` (must be `1.0` / zero failures).
  2. Tracks `recog_due_by_nid` only for `ord_ == 0` (`:162–168, 332–352`), never verifying `02 Production` (`ord_ == 1`) `cards.due` topological or Deck Order parity (`REQ-ROOT-10`).
  3. Passes raw HTML-escaped `ExampleDE` to `verify_example_de()` without `html.unescape()` (`:368–370`, latent entity-tokenization bug).
  4. Never checks for unindexed extra ZIP entries outside `{"collection.anki2", "media"} | set(media_map.keys())` (`:92–123`).
  5. Silently skips ALL plan/content/quote checks when `plan_path` is `None`/missing (`:310`) or `wiktionary_db` is `None`/missing (`:354`), never asserts both exact subdeck names exist (`:182–186`), silently overwrites duplicate `CanonicalKey`s (`:251`), and never checks `QueueID == f"{item.position:04d}"`.
  6. Omits deterministic release gates for US English (`REQ-CARD-01`), PG blocklist (`REQ-CARD-05`), target bolding/partial-bold/extra-bold/detached-insep/Swiss-`ss` (`REQ-CARD-06..07`), `PartsHTML` & `Conjugation` balanced HTML (`REQ-CARD-08`), Excluded-Root mandatory `Story` + non-blank `PartsHTML` glosses (`REQ-CARD-09`), `Story` length/sentences/Markdown/PIE (`REQ-CARD-11`), `PartsHTML` prefix-left & raw syntax (`REQ-CARD-12`), `PrerequisiteFor` queue positions (`REQ-CARD-13`), empty-`Story`/`StorySource` consistency (`REQ-CARD-14`), `02 Production` template & `DisambigHint` spoiler/POS checks (`REQ-CARD-15`), dual-separability word MP3 distinctness (`REQ-AUDI-06`), stale `wblakecaldwell/anki-german` URLs in `.apkg` deck descriptions (`REQ-LIC-06`), and has no `tests/` suite (`REQ-CODE-04`).
- **Verified Impact (`C15`):** Running `verify_release()` on `data/german-5000-roots-first.apkg` today returns **`passed=True` (`0` failures)** despite all 19 confirmed defect classes below. (Actual `.apkg` has `0` unindexed ZIP entries, `0` Production `cards.due` topo violations, exact Production Deck Order parity across `5,154` cards, and `0` raw HTML entities in `ExampleDE`.)
- **Remediation Spec:**
  1. Hard-require `min_example_rate = 1.0` and `min_quote_rate = 1.0` (remove slack defaults or assert `== 1.0`); fail if `plan_path`/`deck/order.yaml` or `wiktionary_db` is missing when verifying a release.
  2. Unescape `ExampleDE` before `verify_example_de` (while still checking raw HTML structure via `check_example_de_html` first); reject duplicate `CanonicalKey`s and verify `QueueID == f"{item.position:04d}"`.
  3. Verify contiguous `1..N` + topological + Lead Time `>= 80` + A1 Floor `#0001`–`#0100` + Deck Order parity on BOTH `::01 Recognition` (`ord=0`) and `::02 Production` (`ord=1`) subdecks, and assert both subdeck names exist.
  4. Verify zero unindexed ZIP entries and zero stale `wblakecaldwell/anki-german` URLs in `.apkg` deck descriptions and tracked files by default.
  5. Wire every deterministic check from `audit_card_content.py` (`C01`–`C16` invariant gates) directly into `verify_release()` with zero-failure enforcement, backed by offline `tests/test_verify.py` (`>= 90%` line coverage per `REQ-CODE-06`).

#### F18: `enrich.py` Prompt Gaps, `verify_example_de` Bolding Blindness, `verify_quote` Loopholes, Unicode Stripping & POS-Blind Disambiguation
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CODE-01`, `REQ-CARD-01`, `REQ-CARD-05`..`REQ-CARD-11`, `REQ-CARD-14`, `REQ-CARD-15`, `REQ-SRC-04`
- **Root Causes Verified (`enrich.py`, `C16`):**
  1. **`SYSTEM_PROMPT` (`:30–61`):** Contains ZERO instruction for US English (`REQ-CARD-01`), ZERO Classroom-Safe PG rule (`REQ-CARD-05`), ZERO 40-word cap, ZERO raw-Markdown ban, ZERO 3-element Excluded Root mandate (`REQ-CARD-10`), and explicitly asks for `"1-to-3 sentence"` stories (`:48`, contradicting `REQ-CARD-11`'s `1–2` sentences).
  2. **`verify_example_de()` (`:519–636`):** Strips all HTML tags at `:534` before matching — NEVER verifies that `<b>...</b>` exists, that the bolded token matches the target lemma, that partial words aren't bolded (`:620–623` even explicitly blesses `<b>auseinander</b>nehmen`!), that non-separable cards don't bold unrelated extra words, or that inseparable/simple verbs aren't detached as separable compounds. Line `:612` (`tok.lower() == prefix.lower()`) allows capitalized nouns (`Fest`, `Teil`, `Weg`) to satisfy separable prefix matching; `:560–580` rejects capitalized `Deutsch` on `pos == "adj"` (causing `F05`); `:414–420` only inflects `-e` adjectival nouns (missing `-er`/`-es`); `:471` omits `"unseres"`; `:966` omits `mir`/`dir` from reflexive retry feedback.
  3. **`verify_quote()` (`:371–405`):** Returns `(True, "empty_story")` at `:386–387` without rejecting non-empty `story_source` (`172` `REQ-CARD-14` violations); enforces `len(src) < 6` at `:396` vs prompt's `>= 8` (`:59, :981`, allowing `"ver- ("`); permits unverified stories on empty-etymology compounds (`:389–394`).
  4. **`_clean_etym_text()` (`:316–334`):** Silently deletes non-ASCII letters lacking ASCII NFD bases (`þ`, `ð`, `œ`, `æ`, Greek `δῆμος`), corrupting Wiktionary etymology context (`grc:δῆμος -> grc:`, `*þankōną -> *ankona`, `gehœren -> gehren`).
  5. **`resolve_etymology_context()` (`:341–368`):** Performs POS-blind `wiki.lookup_exact(fw, include_inflections=False)` at `:361` and breaks on the first entry (directly causing `#3230 Moderne` `F20`!), and only follows 1-hop base etymology when `len(base_etym) < 40 and item.kind == "derivation" and len(item.lexical_parts) == 1` (`:353`), skipping Excluded Roots in multi-part compounds.
  6. **`generate_item_content()` (`:843–1027`):** Drops JSON schema on final retry (`:875`), and silently blanks `story` with `status="quote_fail"` (`:993–1009`) even on Excluded-Root cards.
  7. **`find_synonym_clusters()` & `generate_disambig_hints()` (`:1039–1192`):** Clusters POS-blindly by gloss only (`:1064–1067` -> `243` mixed-POS clusters, `134` purely cross-POS, `359` unneeded hints); skips LLM for clusters `> 8` (`:1119`, `use` cluster of 10); checks only exact whole-word `\b{lemma}\b` (`:1156`, missing compounds/roots and ironically rejecting `Not` because of `"not:"`); falls back to unvalidated `_deterministic_disambig_hint()` (`:1076–1091, :1169`) which emits redundant POS prefixes and `#0668 Not -> "not: Notfall"`; allows `len(h) <= 60` (`:1160`) vs prompt's 48 chars; silently swallows non-transport exceptions (`:1164–1165`).
  8. **Stale cache drift (`clean_content_cache.db`):** Contains `5,201` rows vs `5,157` planned items (**`44` orphan rows** including invalid `Letzt|noun|f`), confirming retirement under `REQ-SRC-04`.
- **Remediation Spec:**
  1. Update `SYSTEM_PROMPT` to enforce US English (`REQ-CARD-01`), Classroom-Safe PG (`REQ-CARD-05`), `1–2 sentences` & `<= 40 words` plain English with zero Markdown and zero PIE/PGmc/OHG/MHG/OE/Dutch cognates (`REQ-CARD-11`), mandatory 3-element structure for Excluded Roots (`REQ-CARD-10`), and attributive usage for language adjectives (`F05`).
  2. Rewrite `verify_example_de()` to validate bolded spans directly (exact whole-word bolding, zero partial-word bolding, delete `:620–623` hack, target lemma matched INSIDE `<b>...</b>`, max 1 bold span on non-separable cards except explicit reflexive/correlative allowlist, exact stem+prefix bolding on separable verbs, reject detached separable-prefix compounds on non-separable verbs via Wiktionary lookup, reject Swiss `ss` and pre-1996 `ß`, check article-gender agreement on bolded nouns, and validate US English + PG blocklist on `Definition`/`ExampleEN`).
  3. Harden `verify_quote()`: reject `story_source != ""` when `story == ""` (`REQ-CARD-14`); enforce `len(src) >= 8` (`REQ-CARD-11`); require non-empty verified `Story` on every Excluded-Root card (`REQ-CARD-09`); enforce `<= 2` sentences, `<= 40` words, zero Markdown, zero PIE/PGmc/OE jargon.
  4. Fix `_clean_etym_text()` (transliterate/preserve Greek/Old-Germanic glyphs cleanly instead of deleting them) and `resolve_etymology_context()` (pass expected `part_pos` from `lexical_parts` so `Moderne` resolves `modern|adj` not `modern|verb`, and resolve 1-hop etymology for all Excluded Roots).
  5. Fix `find_synonym_clusters()` to key by `(it.pos, gloss)` (`REQ-CARD-15`), remove redundant POS prefixes from `_deterministic_disambig_hint()`, validate ALL hints (both LLM and deterministic) against exact target, compound-containing-target, reverse-root, noun gender, redundant POS, and `<= 48` chars, and retire `clean_content_cache.db` in favor of YAML **Card Source** (`REQ-SRC-01..04`).

#### F03a: Clear Classroom-Safe (PG) Violations in `Definition`, `ExampleDE` & `ExampleEN` (`6` Unanimous Cards)
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-05`, `REQ-VOC-08`, `REQ-VOC-09`
- **Verified Affected Cards (`C03`, `6` unanimous `REQ-CARD-05` violations):**
  1. **`#1784` `Johannes|noun|m` (`der Johannes`):** `Def="penis, cock"`, `DE="Er hat einen riesigen <b>Johannes</b>."`, `EN="He has a huge cock."` (explicit sexual vulgarity + proper-name homograph -> remove headword in Ticket #8 / `vocab.py`).
  2. **`#3703` `Mist|noun|m` (`der Mist`):** `DE="Das ist doch totaler <b>Mist</b>!"`, `EN="That is total bullshit!"` (profanity in `ExampleEN`; German `Mist` is mild "nonsense/junk").
  3. **`#1185` `Sex|noun|m` (`der Sex`):** `Def="sexual intercourse"`, `DE="Sie haben <b>Sex</b>."`, `EN="They are having sex."` (explicit sexual act; if retained under `REQ-VOC-09`, rewrite to strictly clinical/biological/educational framing).
  4. **`#4138` `vergewaltigen|verb|insep`:** `DE="Der Täter versuchte, die Frau zu <b>vergewaltigen</b>."`, `EN="The perpetrator attempted to rape the woman."` (depicts attempted sexual assault; remove or replace with strictly abstract legal statement if headword retained).
  5. **`#4375` `Selbstmord|noun|m`:** `DE="Die Polizei untersuchte den Fall von <b>Selbstmord</b> sehr genau."`, `EN="The police investigated the case of suicide very closely."` (explicit self-harm/suicide, banned by `REQ-CARD-05`).
  6. **`#4279` `erschießen|verb|insep`:** `DE="Der Soldat <b>erschoss</b> den Feind im Kampf."`, `EN="The soldier shot the enemy dead in battle."` (active lethal shooting depiction).
- *(Clean check: `0` real living politicians or partisan political parties appear anywhere in `ExampleDE`/`ExampleEN`. See §4 for `#4221 Vergewaltigung` and `F03b` triage notes.)*
- **Remediation Spec:** Add explicit Classroom-Safe (PG) rule to `SYSTEM_PROMPT`, add deterministic PG blocklist gate in `enrich.py` and `verify.py`, drop `#1784 Johannes` in `vocab.py` (Ticket #8), and rewrite/remove `#3703`, `#1185`, `#4138`, `#4375`, `#4279` (+ regenerate sentence MP3s).

#### F04: Ungrammatical, Garbled, Wrong-Valency, Swiss-`ss` & Gender/Sense-Mismatched `ExampleDE` Sentences (`24` Cards)
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-06`
- **Verified Affected Cards (`C04`, `24` unique cards):**
  - **Broken V2 word order / duplicated tokens (`3`):**
    - `#0044 man|pron|`: `"Hier <b>man</b> raucht nicht."` (ungrammatical V3; must be `"Hier raucht <b>man</b> nicht."`).
    - `#4567 bahnen|verb|insep`: `"Sich <b>bahnt</b> eine neue Lösung für das Problem langsam <b>sich</b>."` (garbled double `sich` + ungrammatical Vorfeld).
    - `#3853 frischen|verb|insep`: `"Die Arbeiter <b>frischen</b> das Roheisen im Ofen <b>frischen</b>."` (duplicate verb garble; also Ticket #8 vocab noise).
  - **Wrong valency / reflexive / idiomatic grammar (`8`):**
    - `#0339 scheiden|verb|insep`: `"Sie haben sich nach zehn Jahren <b>geschieden</b>."` (missing `lassen` -> `scheiden lassen` or `sind geschieden`).
    - `#2988 umgehen|verb|sep`: `"Wir müssen dieses Problem gemeinsam <b>umgehen</b>."` / `"We have to deal with..."` (separable `um·gehen` requires `mit + Dativ`; direct accusative means inseparable `umgehen` "avoid"!).
    - `#4804 verzweifeln|verb|insep`: `"Lass dich bitte nicht an dieser schwierigen Situation <b>verzweifeln</b>."` (ungrammatical `Lass dich ... verzweifeln`; must be `Verzweifle bitte nicht...`).
    - `#4903 verbrechen|verb|insep`: `"Niemand möchte sich gegen das Gesetz <b>verbrechen</b>."` (ungrammatical reflexive `sich verbrechen`; also 0-hit Ticket #8 hijack).
    - `#3813 Letztere|noun|f`: `"Ich mag Tee und Kaffee, aber <b>die Letztere</b> schmeckt mir besser."` (gender disagreement: `der Tee` and `der Kaffee` are both masculine!).
    - `#3623 amerikanisch|adj|`: `"Ich mag <b>amerikanisch</b>en Film."` (missing article on singular countable noun + partial bold).
    - `#3495 Gleiche|noun|f`: `"Sie sucht eine <b>Gleiche</b>, die ihre Leidenschaft für Kunst teilt."` (unidiomatic German).
    - `#2780 Laune|noun|f`: `"Sie hat heute eine sehr <b>gute Laune</b>."` (unidiomatic `eine` before `gute Laune` + extra bold `gute`).
  - **Orthography & non-standard Bundesdeutsch (`4`):**
    - `#0097 weiter|adv|`: `"Bitte <b>weiter</b> lesen!"` (`weiterlesen` preferred as one word).
    - `#2339 ausser|prep|`: `"Alle waren da <b>ausser</b> Max."` (Swiss `ss` -> `außer`; drop duplicate in Ticket #8).
    - `#2710 Grösse|noun|f`: `"Welche <b>Grösse</b> hat dieses Hemd?"` (Swiss `ss` -> `Größe`; drop duplicate in Ticket #8).
    - `#4328 ma|adv|`: `"Komm <b>ma</b> her!"` (non-standard colloquial clipping of `mal`; drop in Ticket #8).
  - **Noun gender / article / sense contradictions (`9`: `8` article mismatches in `C04` + `#3870 Muslime`):**
    - `#2899 Fakt|noun|m` (`der Fakt`): `"Das ist eine bekannte <b>Fakt</b>."` (ungrammatical feminine article + adj on masculine noun!).
    - `#1189 Moment|noun|n` (`das Moment`): `"Warten Sie bitte einen <b>Moment</b>."` (uses masculine `der Moment`, duplicating `#0526`).
    - `#1211 Service|noun|n` (`das Service`): `"Der <b>Service</b> im Hotel ist sehr gut."` (uses masculine `der Service` on neuter headword).
    - `#1412 Gute|noun|f` (`die Gute`): `"Man muss immer das <b>Gute</b> im Menschen sehen."` (uses neuter `das Gute` on feminine headword).
    - `#3308 Level|noun|m` (`der Level`): `"Ich habe endlich das nächste <b>Level</b> im Spiel erreicht."` (headword `der` vs example `das`).
    - `#4038 Logo|noun|m` (`der Logo`): `"Das neue <b>Logo</b> der Firma sieht sehr modern aus."` (headword `der` vs standard `das Logo`, Ticket #4 `F22`).
    - `#0475 Daten|noun|n` (`das Daten`) & `#4888 Stadtwerke|noun|m` (`der Stadtwerke`): plural `Die ...` vs mislabeled singular headwords (Ticket #4 `H1.3`).
    - `#3870 Muslime|noun|f` (`die Muslime`, `Def="Muslim women"`): uses generic plural `Die <b>Muslime</b>` (not feminine `Musliminnen`).
- **Remediation Spec:** Add Swiss `ss` (`_TRUE_SWISS_SS_RE`), pre-1996 `ß`, duplicate-verb/double-`sich`, and article-gender agreement gates to `verify_example_de()` and `verify.py`; fix upstream headword/gender bugs in Tickets #4/#8; regenerate all remaining affected `ExampleDE` cards + sentence MP3s.

#### F05: `9` Language-Adjective Cards Ungrammatically Lowercased as Noun Objects
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-06`
- **Root Cause (`enrich.py:560-580`):** `verify_example_de()` enforces exact lowercase matching on `pos == "adj"` mid-sentence, rejecting grammatical capitalized `Deutsch`/`Russisch` after `lernen` and forcing the LLM to output ungrammatical lowercase nouns violating Amtliche Rechtschreibung §58.
- **Verified Affected Cards (`C04`, `9` cards):** `#0215 deutsch`, `#1308 englisch`, `#1596 russisch`, `#1610 französisch`, `#2450 spanisch`, `#2886 chinesisch`, `#3483 japanisch`, `#4622 polnisch`, `#4662 arabisch` (e.g., `"Ich lerne <b>deutsch</b>."`, `"Ich lerne seit einem Jahr <b>spanisch</b>."`).
- **Remediation Spec:** Prompt and validate language adjectives in attributive adjective positions (e.g., `"Ich lese ein <b>deutsches</b> Buch."`, matching clean `#2549 italienisch`), and reject `lernen/sprechen/verstehen + lowercase language_adj` in `verify_example_de()` and `verify.py`.

#### F06: `10` Non-Separable / Simple Verbs Used as Detached Separable Compound Verbs
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-07`
- **Root Cause (`enrich.py:534-616`):** `verify_example_de()` checks only that the finite stem appears in `plain`, never checking whether a clause-final (or bolded) separable prefix combines with `item.lemma` into a different German separable verb.
- **Verified Affected Cards (`C05`, `10` cards):**
  - **5 with BOTH stem and detached prefix bolded:** `#0476 häufen` (`häuft ... auf` = `aufhäufen`), `#1218 bereiten` (`bereiten ... vor` = `vorbereiten`), `#2354 breiten` (`breiten ... aus` = `ausbreiten`), `#2542 kehren` (`kehrt ... um` = `umkehren`), `#3218 engen` (`engen ... ein` = `einengen`).
  - **5 with unbolded clause-final detached prefix:** `#0132 wickeln` (`wickle ... ein` = `einwickeln`, featured in README!), `#0624 erkennen` (`erkenne ... wieder` = `wiedererkennen`), `#2786 locken` (`lockt ... an` = `anlocken`), `#3973 lügen` (`lügst ... an` = `anlügen`), `#4071 reihen` (`reihen ... auf` = `aufreihen`).
- **Remediation Spec:** Add the Wiktionary-backed detached separable-compound detector from `audit_card_content.py` (`C05`) directly into `verify_example_de()` and `verify.py`, and regenerate all 10 cards + sentence MP3s.

#### F07: `ExampleDE` Bolding Defects (Extra Unrelated Bolds, Wrong Separable Bolds, Partial-Word Bolds & Extraneous Determiner Bolds)
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-06`, `REQ-CARD-07`
- **Root Cause (`enrich.py:534, 620-623`):** `verify_example_de()` strips `<b>` tags before matching and explicitly permits partial adverb bolding (`adverb_prefix_compound_match`).
- **Verified Impact (`C04/C05`):**
  1. **3 unrelated extra-word bolds on non-separable cards:** `#0402 Raum` (`Das <b>Zimmer</b> hat viel <b>Raum</b>.`), `#0794 ständig` (`Es <b>regnet</b> hier <b>ständig</b>.`), `#4784 Maul` (`Der Hund <b>mault</b> nicht, er öffnet einfach sein <b>Maul</b>.`) — part of **`10`** defective non-separable multi-bold cards (`3` extra bolds + `5` bolded detached prefixes + `2` broken duplicates; excluding `11` valid reflexive/correlative/dual-sense cards).
  2. **3 separable-verb bolding defects:** `#2468 vornehmen` (`Ich <b>nehme</b> mir vor, mehr Sport zu <b>treiben</b>.` — bolded `treiben` instead of `vor`!), `#4520 aussuchen` (`Du kannst dir ein Geschenk <b>aus</b> dem Regal <b>aussuchen</b>.` — bolded preposition `aus` + fused `aussuchen`!), `#4757 hinzufügen` (`<b>hinzu</b><b>fügen</b>` — split tags around fused infinitive).
  3. **12 partial-word bolding cards (`13` spans):** `#0108 neu` (`<b>neu</b>es`), `#0498 manch` (`<b>Manch</b>e`), `#0702 ernst` (`<b>ernst</b>es`), `#0940 total` (`<b>total</b>er`), `#1346 sozial` (`<b>sozial</b>e`), `#1856 abschließen` (`<b>ab</b>zu<b>schließen</b>`, 2 spans), `#2313 auseinander` (`<b>auseinander</b>nehmen`), `#2715 professionell` (`<b>professionell</b>en`), `#3389 sexuell` (`<b>sexuell</b>er`), `#3499 vielfach` (`<b>vielfach</b>e`), `#3623 amerikanisch` (`<b>amerikanisch</b>en`), `#4839 separat` (`<b>separat</b>e`).
  4. **7 extraneous non-target determiner/adjective noun bolds:** `#0652 Weise` (`<b>welche Weise</b>`), `#0745 Rest` (`<b>den Rest</b>`), `#1622 Ruf` (`<b>guten Ruf</b>`), `#2780 Laune` (`<b>gute Laune</b>`), `#3372 Böse` (`<b>der Böse</b>`), `#3758 Gleiches` (`<b>das Gleiche</b>`), `#3813 Letztere` (`<b>die Letztere</b>`).
- **Remediation Spec:** Enforce strict whole-word bolding inside `verify_example_de()` and `verify.py` (no letters adjacent to `<b>`/`</b>`, no adjacent `</b><b>`, bolded span(s) must match target forms only, delete `enrich.py:620-623` hack), fix bolding markup (zero audio regen needed for markup-only fixes) and rewrite `#2313 auseinander` / `#3623 amerikanisch` / `#3813 Letztere` / `#4784 Maul`.

#### F09: Excluded-Root Blank `PartsHTML` Glosses (`138/138` = 100%) & Missing Stories (`#0475 Daten`, `4` `quote-blanked`, `#5118 Nationalpark`)
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-09`
- **Root Cause (`export_apkg.py:556-566, 745`, `enrich.py:993-1009`):** `plan_5000.json` stores `part_gloss: ""` for all 138 Excluded-Root parts (`81` `skipped_low_freq`, `47` `archaic_or_bound`, `10` `skipped_opaque`), and `_format_parts_html()` emits empty `<div class="part-gloss mono"></div>`. Meanwhile `package_clean_apkg()` ships `status="quote_fail"` cards silently with blank stories (`4` cards tagged `quote-blanked`: `#0486 oben`, `#1428 äußern`, `#3120 Beschäftigung`, `#3133 Priester`), and `#0475 Daten` (`Data`, `archaic_or_bound`) + `#5118 Nationalpark` ship empty `Story`.
- **Verified Impact (`C07`):** **`138/138`** Excluded-Root cards (`100%`) have blank glosses in `PartsHTML` (`0` active parts have blank glosses); **`1`** Excluded-Root card (`#0475 Daten`) has empty `Story`; **`4`** `quote-blanked` cards + **`1`** compound (`#5118 Nationalpark`) have empty `Story`.
- **Remediation Spec:** Populate clean plain-English glosses for every Excluded Root in `compounds.py` / **Card Source** YAML (via Wiktionary lookup + curated archaic/bound gloss table — zero empty `<div class="part-gloss">` cells allowed); forbid packaging `status="quote_fail"` or empty-`Story` Excluded-Root cards in `export_apkg.py` and `verify.py`; populate `#0475 Daten` (if retained), `#3120 Beschäftigung`, `#5118 Nationalpark`, and fix the 3 remaining `quote-blanked` cards after fixing `_clean_etym_text()`.

#### F12: `PartsHTML` Prefix-Right Layout (`293` Cards) & Raw Wiktionary Template Syntax (`26` Parts)
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-12`
- **Root Cause (`export_apkg.py:554-576`, `compounds.py`):** `_format_parts_html()` appends all `item.lexical_parts` first and all `item.bound_affixes` second without placing prefixes (`aff.endswith("-")`) before roots (`293` cards, e.g., `#0188 erhalten`: `[halten] [er-]`, `#0214 entwickeln`: `[wickeln] [ent-]`, `#0976 Verantwortung`: `[Antwort] [ver-] [-ung]`). Raw Wiktionary tokens pass verbatim into `PartsHTML`.
- **Verified Impact (`C10`):** **`293`** prefix-right cards (`100%` of prefixed cards); **`4`** language-code leaks (`#1050 Demokratie: grc:δῆμος`, `#1681 reduzieren: la:redūcō`, `#1750 organisieren: fr:organiser`, `#1906 akzeptieren: la:accepto`); **`5`** structural/unhyphenated leaks (`#0979 Freiheit: heit`, `#2248 beeinflussen: be- -en`, `#3368 Berichterstattung: Bericht erstatten`, `#4168 Spielplatz: Spiel/spielen`, `#4789 Vizepräsident: vize`); **`8`** raw Latin/French macron parts (`discutiō`, `exsistō`, `prōdūcō`, `studeō`, `probō`, `īgnōrō`, `trānsportāre`, `interpréter`); **`9`** non-macron raw foreign parts (`financer`, `critique`, `critiquer`, `comicus`, `train`, `garantir`, `classique`, `servir`, `tragicus`).
- **Remediation Spec:** Partition `bound_affixes` in `_format_parts_html()` into `prefixes` (`endswith("-") and not startswith("-")`) -> `lexical_parts` -> `suffixes` (`startswith("-")`), normalize/clean foreign & Wiktionary syntax in `compounds.py` (Ticket #5 `F15`), and enforce prefix-left + zero raw-syntax regexes in `verify.py`.

#### F13: `PrerequisiteFor` Displays Raw `freq_rank` Instead of Queue Positions (`548/548` Labels = 100%)
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-13`
- **Root Cause (`order.py:437`, `export_apkg.py:619`):** `order.py:437` formats `label = f"{it.lemma} (#{it.freq_rank})"` using raw frequency rank instead of final queue `position`, and `export_apkg.py:619` emits it verbatim.
- **Verified Impact (`C11`):** **`548/548`** labels (`0` correct, `548` match raw `freq_rank`) across **`403/403`** prerequisite cards; **`27`** labels across `27` notes are off by `>= 200` positions (max delta **`3,498`**: `#0922 walten -> verwalten` shown `#4505`, actual `#1007`; `#0132 wickeln -> entwickeln` shown `#679`, actual `#214`).
- **Remediation Spec:** Compute `PrerequisiteFor` strictly from final `deck/order.yaml` queue positions at packaging time (`f"{dep.lemma} (#{dep.position})"`), and assert `100%` exact position match in `verify.py`.

#### F14: Empty `Story` Paired With Non-Empty `StorySource` (`172` Cards)
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-14`
- **Root Cause (`enrich.py:386-387`, `export_apkg.py:600-601`):** `verify_quote()` returns `(True, "empty_story")` without checking `story_source == ""`, and `_build_note_fields()` sets `story_source = content.story_source if content.quote_verified else ""` without gating on `bool(story_text.strip())`.
- **Verified Impact (`C12`):** **`172`** cards ship empty `Story` with stray non-empty `StorySource` (`0` cards have non-empty `Story` with empty `StorySource`).
- **Remediation Spec:** Reject `not story.strip() and src` in `verify_quote()`, gate `export_apkg.py:601` on `if (content.quote_verified and story_text.strip())`, and enforce `bool(Story) == bool(StorySource)` in `verify.py`.

#### F15: `DisambigHint` Target/Compound/Root Spoilers & `02 Production` `ExampleEN` Verbatim German Leaks
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-15`
- **Root Cause (`enrich.py:1076-1091, 1154-1170`):** `generate_disambig_hints()` checks only exact whole-word `\b{lemma}\b` (missing compounds and reverse roots, and ironically rejecting LLM hints for `#0668 Not` because `"not:"` matched `\bNot\b`), then falls back to unvalidated `_deterministic_disambig_hint()`; length check permits `<= 60` vs prompt's 48 chars.
- **Verified Impact (`C14`):**
  1. **`1` exact target leak:** `#0668 Not` (`"not: Notfall"` — leaks both `Not` and compound `Notfall`).
  2. **`1` German compound leak outside `not:`:** `#4790 inne` (`"used in idioms (e.g., 'innehalten')"`). *(3 English cognates `automobile`/`festival`/`realistic` dismissed in §4.)*
  3. **`32` unique cards (`33` peer hits) leaking a compound containing the target in `not:`** (incl. `#0668 Not`; e.g., `#0293 Zahl -> Anzahl`, `#0569 Bahn -> Eisenbahn`, `#0980 Dienst -> Dienstleistung`, `#2272 Hirn -> Gehirn`, `#2423 danken -> bedanken`, `#3300 trauen -> Vertrauen, vertrauen`, `#4529 Mahl -> Mahlzeit`).
  4. **`27` unique cards leaking the target's root in `not:`** (e.g., `#0942 Anzahl -> Zahl`, `#1137 niemals -> nie`, `#2352 Gehirn -> Hirn`, `#3134 Notfall -> Not`, `#4608 Mahlzeit -> Mahl`, `#4811 Eisenbahn -> Bahn`).
  5. **`3` length overruns `> 48` chars:** `#2668 Ausschuss` (`49`), `#4273 Mitarbeit` (`49`), `#4578 herausgeben` (`54`).
  6. **`5` `02 Production` front `ExampleEN` verbatim German/proper-name leaks:** `#1362 Klaus` (`"The Klaus is a small building."`), `#2518 Telekom` (`"I will call Telekom tomorrow."`), `#2688 Weiße` (`"I'll order a Berliner Weiße beer."`), `#4539 Don` (`"The Don is the head of the family."`), `#4701 Hugo` (`"In summer, my favorite thing to drink is a Hugo."`). *(Note: `#1362`, `#2518`, `#4539`, `#4701` are also Ticket #8 proper-name homographs.)*
  7. *(Clean check: `0` grammatical gender leaks `der/die/das/masc/fem/neut` in `DisambigHint`. Note `#2255 Beste` / `#5073 Bester` verbatim-duplicate `Definition` in `DisambigHint`.)*
- **Remediation Spec:** Reject any `DisambigHint` (LLM or deterministic) where any peer/token (length `>= 3`) contains `lemma` or is a substring root of `lemma`, or equals `Definition`, or exceeds `48` chars; enforce in `verify.py` alongside an `ExampleEN` target-word leak check.

#### F20: `#3230 Moderne` Ships a Factually False Homograph Etymology (POS-Blind `resolve_etymology_context` + `compounds.py` Link)
- **Vote:** 3/3 Confirmed (surfaced during Phase 3 verification) | **Requirements:** `REQ-CARD-09`, `REQ-CARD-10`, `REQ-CODE-01`
- **Root Cause (`enrich.py:361-366`, `compounds.py`):** `plan_5000.json` links `#3230 Moderne|noun|f` (`die Moderne`, "modernity, the modern era") to `modern|verb|insep` (`"to rot, to molder"`), AND `resolve_etymology_context()` (`enrich.py:361`) executes POS-blind `wiki.lookup_exact("modern", include_inflections=False)`, returning `[('verb', ['to rot, to molder'], 'From Moder ("moldiness").'), ('adj', ['modern'], 'From French moderne...')]` and breaking on `entries[0]` (the verb!).
- **Verified Impact (`C07`):** Shipped `.apkg` displays `PartsHTML: modern (to rot, to molder)` and `Story`: *"While it looks like the English word 'modern', this specific German root comes from 'modern' (to rot/molder), referring to the decay of old styles to make way for the new."* (`StorySource = 'From Moder ("moldiness")'`).
- **Remediation Spec:** Make `resolve_etymology_context()` POS-aware (prefer matching `part_pos` from `lexical_parts` and semantic alignment with `item.glosses` rather than blindly taking `entries[0]`), fix `compounds.py` homograph resolution for `Moderne -> modern|adj|` (handoff to Ticket #5), and regenerate `#3230 Moderne`'s `PartsHTML` and `Story`.

---

### Medium Severity (7 items)

#### F01: British/Commonwealth Spellings in `Definition`, `ExampleEN` & Secondary Prose (`24` Primary + `17` Secondary Cards)
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-01`
- **Root Cause (`enrich.py:30-61`):** `SYSTEM_PROMPT` never specifies US English spelling, and Wiktionary glosses carry UK spellings into `PartsHTML`.
- **Verified Affected Cards (`C01`):**
  - **24 primary cards (`33` occurrences in `Definition`/`ExampleEN`):** `#1837 Geschmack` (`flavour`), `#1934 Liter` (`litre`), `#2032 Verbrechen` (`offence`), `#2073 Mama` (`mummy`), `#2194 Verteidigung` (`defence` x2), `#2373 Handeln` (`behaviour`), `#2387 Nachbar` (`neighbour` x2), `#2596 Stock` (`storey`), `#2693 Reifen` (`tyre`), `#2762 gemütlich` (`cosy` x2), `#2914 Katalog` (`catalogue` x2), `#3147 Abwehr` (`defence` x2), `#3314 grau` (`grey` x2), `#3471 Geruch` (`odour`), `#3653 dementsprechend` (`cancelled`), `#3897 Reisende` (`traveller` x2), `#4006 Straftat` (`offence` x2), `#4069 Bekämpfung` (`combatting`), `#4122 Geschoss` (`storey`), `#4368 Beurteilung` (`judgement`), `#4419 Etage` (`storey`), `#4591 Schande` (`dishonour`), `#4808 Journal` (`programme`), `#5141 Verteidigungsminister` (`defence` x2).
  - **17 secondary cards (`20` occurrences):** `Story` (`#0437 Herr`: `grey-haired`; `#1380 ehrlich`: `honour` x2; `#2196 Humor`: `humour`; `#5141 Verteidigungsminister`: `defence`), `Mnemonic` (`#4359 Promille`: `per cent`), `DisambigHint` (`#4702 fechten`: `sabres`), and `PartsHTML` (`#0771 Grüne`: `colour`; `#0970 Flughafen`: `harbour`; `#1380 ehrlich`: `honour`; `#1809 Netzwerk`: `fibres`; `#3573 Nachbarschaft`: `neighbour`; `#4731 sympathisch`: `favour`; `#5141 Verteidigungsminister`: `defence`; plus `6` `Zug`-compound cards with `travelling`).
- **Remediation Spec:** Require US English in `SYSTEM_PROMPT`, add deterministic UK->US spelling check in `enrich.py` & `verify.py` (excluding cited foreign/German etymology tokens like French `organisation` or German `Analyse`), normalize `PartsHTML` glosses to US English, and fix all 24 primary + 17 secondary cards.

#### F02a: Clear British/Commonwealth Idioms in `Definition`, `ExampleEN` & `DisambigHint` (`36` + `2` Cards)
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-01`
- **Verified Affected Cards (`C02`):** **36 cards (`46` occurrences in `Definition`/`ExampleEN`) + `2` in `DisambigHint`:**
  - `grammar school` for German `Gymnasium` (in US English "grammar school" = elementary school!): `#2133 Gymnasium` (Def + ExEN).
  - `petrol`: `#2440 Super` (Def + ExEN), `#3876 Benzin` (Def).
  - `lorry`: `#4929 Lastwagen` (Def).
  - `bloke`: `#0999 Typ` (Def).
  - `motorway`: `#1781 Autobahn` (Def + ExEN).
  - `trousers`: `#2334 Hose` (Def + ExEN), `#4162 Jeans` (Def), `#4306 Manchester` (ExEN).
  - `rubbish`: `#2511 Müll` (Def), `#3703 Mist` (Def), `#4266 Quatsch` (Def).
  - `Fancy a ...`: `#4845 Kneipe` (`"Fancy a beer at the pub?"`).
  - `high street`: `#4751 Hauptstraße` (Def).
  - `mobile phone`: `#1261 Handy` (Def + ExEN).
  - `marquee` (tent): `#3192 Zelt` (`"tent, marquee"`).
  - `pitch` (sports field): `#3198 stürmen` (`"The angry fans storm the pitch."`).
  - `to hire` (rent): `#3306 mieten` (`"to rent, to hire"` + `DisambigHint: "to hire/lease (verb)"`).
  - `full stop`: `#5081 Stopp` (`DisambigHint: "the noun (e.g., a full stop)"`).
  - `flat` / `lift`: `#0450 Wohnung` (`apartment, flat`), `#4732 Aufzug` (`elevator, lift`).
  - `holiday(s)` for vacation: `#1024 Urlaub`, `#3208 Ferien` (x2), `#3836 zulegen`, `#4323 Ski`, `#4704 Sommerferien` (x2).
  - `football` for soccer: `#3729 Weltmeisterschaft`, `#4494 Fußballer` (x2), `#5155 Elf`.
  - `at university` (anarthrous): `#2309 studieren`.
  - `sweets` (candy): `#3792 gierig`.
  - `tap` (faucet): `#3349 Hahn` (Def + ExEN).
  - `bin` (trash can): `#3017 Tonne` (Def + ExEN), `#4265 Abfall` (ExEN).
  - `timetable` / `toilet` / `queue`: `#4477 Zeitplan`, `#3282 Toilette`, `#3268 Schlange`.
- **Remediation Spec:** Rewrite all 36 cards (+ `#5081` hint) to consistent US English idioms (`college-prep high school`, `gasoline`, `truck`, `guy`, `highway/freeway`, `pants`, `trash/nonsense`, `cell phone`, `vacation`, `soccer`, `faucet`, `trash can`, `field`, `restroom`, `period`) and enforce a clear-UK-idiom lint rule in `verify.py`.

#### F10: Excluded-Root `Story & Etymology` Missing 3-Element Structure
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-10`
- **Root Cause (`enrich.py:48-53`):** `SYSTEM_PROMPT` does not instruct the mandatory 3-element Excluded Root structure (historical/bound root + literal meaning + connection to modern word), and `resolve_etymology_context()` skips 1-hop lookup for multi-part compounds.
- **Verified Impact (`C08`):** Across the `138` Excluded-Root cards (`1` empty `#0475 Daten`), **`19`** non-empty stories omit the excluded root name (after transliterating `δῆμος -> demos` and normalizing Wiktionary syntax; ~12 genuine historical/bound root omissions such as `#1422 diskutieren`, `#1906 akzeptieren`, `#1921 produzieren`, `#2220 komisch`, `#2958 ignorieren`, `#2965 Herrschaft`, `#2979 herrlich`, `#3052 stetig`, `#3689 Kumpel`, `#4896 servieren`, `#5009 interpretieren`), **`9`** non-demonym stories omit any literal meaning cue (`#1422 diskutieren`, `#1589 finanzieren`, `#1681 reduzieren`, `#1825 existieren`, `#1906 akzeptieren`, `#2654 garantieren`, `#3409 optimistisch`, `#3689 Kumpel`, `#4954 tragisch`), and **`7`** stories are ultra-short `< 12`-word stubs (e.g., `#2654 garantieren`: `"This word is derived from the French word garantir."`).
- **Remediation Spec:** Add an explicit 3-element Excluded-Root template instruction to `SYSTEM_PROMPT` (`"Name the historical/bound root, state its literal meaning, and explain how it connects to the modern German word in 1–2 sentences (<= 40 words)"`), feed 1-hop Wiktionary etymology for excluded parts into `build_content_user_prompt()`, and regenerate all incomplete Excluded-Root stories.

#### F11: `Story` Format/Jargon Violations, False Mnemonic (`#1073 Star`) & Truncated `StorySource` Fragments
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-11`, `REQ-CODE-01`
- **Verified Impact (`C09`, `C16`):**
  1. **Raw Markdown in `Story` (`2` cards, violates `REQ-CARD-11`):** `#2484 korrekt` (`*correctus*`), `#5047 Defekt` (`*defectus*`).
  2. **3-sentence stories (`15` cards, all non-excluded compounds/derivations; `0/138` Excluded Roots exceed 2 sentences and `0/4,058` exceed 40 words):** `#0188 erhalten`, `#0784 verwenden`, `#1228 entsprechen`, `#1271 bezeichnen`, `#2956 überwinden`, `#2999 verzeichnen`, `#3027 verstecken`, `#3170 verbieten`, `#3657 befassen`, `#3698 vertreiben`, `#3812 einleiten`, `#3963 beruhen`, `#4143 vorsehen`, `#4527 ausbilden`, `#4613 aufrecht` — caused by `SYSTEM_PROMPT:48` asking for `"1-to-3 sentence"`.
  3. **Historical textbook jargon (`2` cards + `2` gratuitous Dutch cognates):** `#0888 Geburt` (`"Old English word gebyrd"`), `#2326 tanzen` (`"Middle Low German or Dutch"`), plus `#1835 niedrig` (`"Dutch word nederig"`) and `#4772 Opa` (`"Dutch word opa"`). *(0 PIE / Proto-Germanic reconstructions in shipped `.apkg`; 7 Dutch loanword histories dismissed in §4.)*
  4. **Factually false mnemonic (`1` card):** `#1073 Star` (`der Star`, `"starling (bird)"`): *"Don't confuse this bird with the English word 'star' (celebrity/celestial body), which is spelled and pronounced differently in German."* — FALSE: German `der Star` ("celebrity") is spelled identically (`Star`)!
  5. **Short/truncated `< 8`-char `StorySource` quotes (`8` cards, from `enrich.py:396` checking `< 6` vs prompt `>= 8`):** `#0603 verlassen` (`"ver- ("`, 6 chars — broken fragment!), `#2376 Miete` (`"reward"`), `#0040 können` (`"to know"`), `#0057 kein` (`"not any"`), `#0139 dazu` (`"da + zu"`), `#1622 Ruf` (`"to call"`), `#2563 umso` (`"um + so"`), `#3939 Faden` (`"embrace"`).
- **Remediation Spec:** Tighten `SYSTEM_PROMPT` to `1–2 sentences` & `<= 40 words` deck-wide, add regex gates for Markdown (`_MARKDOWN_RE`), PIE/PGmc (`_PIE_PGMC_RE`), and Old/Middle High German / Old English (`_TEXTBOOK_JARGON_RE`) in `enrich.py` and `verify.py`, raise `verify_quote` minimum quote length to `>= 8` chars (excluding truncated punctuation tails like `"("`), and fix the 2 Markdown stories, 2 textbook-jargon stories, `#1073 Star` (also Ticket #8 sense fix), `#0603 verlassen`, and 15 3-sentence stories.

#### F16: `DisambigHint` Redundant POS Labels (`49` Pure-POS + `95` Embedded-POS = `144` Defects) From POS-Blind Clustering
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-15`
- **Root Cause (`enrich.py:1052-1091`):** `find_synonym_clusters()` groups items strictly by `normalize_primary_gloss()` WITHOUT including `it.pos` in the cluster key, creating **`243` mixed-POS clusters** (`134` purely cross-POS) and assigning **`359` unneeded hints** to cards already disambiguated by `{{ProdPOS}}` in the Production topbar. `_deterministic_disambig_hint()` also prepends `nuance = target.pos` (affecting the 10-item `use` cluster that bypassed the LLM at `len(group) > 8`).
- **Verified Impact (`C14`):** **`49` pure bare-POS pills** (`noun`, `verb`, `adjective`, `adj.`, `adverb`, e.g., `#0105 eigen`, `#0118 heute`, `#0296 sorgen`, `#0349 Liebe`, `#0750 lieben`, `#1269 schlafen`) + **`95` genuinely redundant embedded POS hints** (e.g., `#0131 bleiben: "to remain (verb)"`, `#0181 Mensch: "person (noun)"`, `#0395 nutzen: "verb · not: Einsatz, verwenden, benutzen"` — even listing a noun peer for a verb!) = **`144`** confirmed redundant POS hints (excluding `7` valid grammatical subtype labels).
- **Remediation Spec:** Key `find_synonym_clusters()` by `(it.pos, normalized_gloss)` (eliminating all 134 purely cross-POS clusters and 359 unnecessary hints), remove bare POS prepending from `_deterministic_disambig_hint()`, remove `len(group) <= 8` LLM bypass (chunk large clusters instead), and reject pure-POS / redundant-POS hints in `verify.py`.

#### F17: `export_apkg.py` Card Template, CSS, Metadata & Packaging Bugs
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-15`, `REQ-LIC-05`, `REQ-LIC-06`, `REQ-AUDI-06`, `REQ-CODE-01`
- **Verified Clean on `02 Production` Front (`C13`):** `_PROD_QFMT` (`export_apkg.py:481–497`) cleanly omits `{{GenderClass}}`, `{{#PrerequisiteFor}}`, and `{{POS}}`, using gender-free `{{ProdPOS}}` (`0/5,157` field leaks) and `{{#MakeProd}}` gating (`3` untestable cards gated off: `#0072 doch`, `#3594 na`, `#3921 oh`).
- **Verified Defects (`C13`, `C16`):**
  1. **Stale GitHub URLs (`export_apkg.py:70`, `REQ-LIC-06`):** All **3** decks (`German 5000: Roots First`, `::01 Recognition`, `::02 Production`) link to `wblakecaldwell/anki-german/blob/main/{LICENSE,NOTICE}.md` instead of `wblakecaldwell/anki-german-roots-first`.
  2. **Missing `Gemma 4` in card `.source-line` footer (`export_apkg.py:84`, `REQ-LIC-05`):** Present in deck description (`:75`), omitted from card footer.
  3. **Dead CSS rule `.sec:last-of-type` (`export_apkg.py:274-278`):** `<div class="source-line mono">` is always a sibling `<div>` AFTER all `<div class="sec">` elements inside `.back-wrap`, so `.sec:last-of-type` NEVER matches, rendering a double horizontal line above `.source-line` on every card.
  4. **`.is-prereq` vs `.gender-*` CSS cascade collision (`export_apkg.py:145-153, 411, 504`):** `.gender-*` rules follow `.is-prereq` with equal/higher specificity, overriding the red prereq signal dot on all **`129`** prerequisite nouns on Recognition Front; Production Back (`:504`) omits `is-prereq` completely.
  5. **Duplicated `{{ExampleEN}}` on Production Back (`export_apkg.py:455, 494, 503`):** `{{FrontSide}}` renders `.prompt-en` (`{{ExampleEN}}`) and `_BACK_SECTIONS` renders `.ex-en` (`{{ExampleEN}}`) a second time.
  6. **Missing `cefr-*` tags on all `157` `added_missing` cards (`export_apkg.py:767-775`):** Only checks `if item.freq_rank is not None`, omitting CEFR band tags on every Added Root (should fall back to `item.position`, matching `cefr_band_for_rank`).
  7. **Silent shipping of `quote_fail` cards (`export_apkg.py:745`):** Refuses to package `status == "invalid"` but silently packages `status == "quote_fail"` (`4` cards tagged `quote-blanked`).
  8. **Dual-separability word MP3 hash collision (`export_apkg.py:725, 754`, `REQ-AUDI-06`):** `attach_audio("word", item.tts_word)` omits verb separability, causing `#1603`/`#2988 umgehen` (`ag5k_w_5d3c167c3d51.mp3`) and `#2645`/`#4718 wiederholen` (`ag5k_w_524c3facc7b7.mp3`) to collide *(handed off to Ticket #9 / `audio.py` + `export_apkg.py`)*.
- **Remediation Spec:** Update `:70` URLs to `anki-german-roots-first`; add `Gemma 4` to `_build_source_line_html`; wrap `.source-line` in `<footer class="source-line mono">` (so `.sec:last-of-type` matches the last `div.sec`!) or replace `:last-of-type` with a `.sections` wrapper; clarify `.is-prereq` dot semantics (keep noun gender color intentionally OR use a separate prereq badge/dot consistently on both Recognition and Production Back); hide duplicate `.ex-en` on Production Back via CSS (`.prod-back .ex-en { display: none; }`) or separate back partial; emit `cefr-*` tags via `cefr_band_for_rank(item.freq_rank, item.position)`; refuse `status == "quote_fail"` on packaging; pass `separability` into `audio_filename()` per Ticket #9.

---

## 4. Contested (2/3) & Dismissed (0/3 or 1/3) Findings (`REQ-AUD-03`, `REQ-AUD-04`)

### Contested (2/3) Items Escalated to Maintainer (Ticket #12)
- **None (`0` items).** Every single candidate finding reached either **3/3 Confirmed** (`19` items) or **0/3–1/3 Dismissed** (`3` docket items + `5` sub-item exclusions).

### Explicitly Dismissed Items (Excluded From Mandatory Remediation)

| Item | Consensus Vote | Evidence & Reason for Exclusion |
| --- | --- | --- |
| **`F02b`** Borderline US-acceptable English variants (`cinema`, `autumn`, `towards`/`afterwards`, `railway`, `tram`, `pub`, `cupboard`, `parcel`, `ground floor`, `mate`, `archaeological`, `dialogue`, `whisky`) | **0/3 Dismissed** (3/3 DISMISS) | All 3 adjudicators confirmed these are standard, dictionary-accepted US English words (or accurate translations of German cultural concepts like `Erdgeschoss` -> `ground floor`, `Straßenbahn` -> `tram`). Not `REQ-CARD-01` violations (optional style polish only; `#3781 pur` `whisky` may be rewritten voluntarily as part of general alcohol-example polish). |
| **`F08`** `5` pulled-forward roots exceeding A1 `<= 7` words by queue `position` (`#0145 deuten`, `#0199 regieren`, `#0334 fügen`, `#0363 stützen`, `#0378 froh`) | **0/3 Dismissed** (3/3 DISMISS) | `REQ-CARD-08` explicitly states *"its **rank** CEFR word-count ceiling"*, under which **`0/5,157`** cards fail (`cefr_by_rank_violations = 0`, `html_balance_errors = 0`). Switching `cefr_band_for_rank()` to `min(rank, position)` is an optional pedagogical enhancement, not a current defect. |
| **`F03b`** Blanket PG classification of `39` sensitive/news/everyday triage candidates | **1/3 Dismissed** (1 CONFIRM narrowed / 2 DISMISS) | Blanket classification over-reaches `REQ-CARD-05` and conflicts with `REQ-VOC-09` (neutral news/medical/historical vocabulary). Benign/neutral cards (`#2871 nackt` baby, `#5099 stillen`, `#4796 Holocaust`, `#2837 Hölle`, `#4310 Geisel`, `#4784 Maul` dog [fixed under `F07`], `#2938 Rassismus`, `#4134 Antisemitismus`) are **3/3 non-PG-defects**. Note: all 3 adjudicators independently noted `~8–10` avoidable-sense cards (`#3196 Akt` nude, `#2083 übergeben` vomit, `#3972 Abzug` gun trigger, `#4936 explodieren` bomb, `#4886 Kater` hangover, `#3781 pur` whisky, `#2651 Nazi` personal accusation, `#4919 abschieben` deport refugee, `#3003 Schlacht` bloody, `#2038 Rote`) as worthwhile optional quality rewrites when regenerating cards (several already touched by Tickets #4/#8). |
| **`#2697 schnellen`** (`Die Katze <b>schnellt</b> plötzlich auf die Maus zu.`) | **1/3 Dismissed** (1 CONFIRM / 2 DISMISS) | `auf + Akk + zu` is a valid German directional circumposition ("toward the mouse") with standalone verb `schnellen`; `zuschnellen` is absent from `wiktionary_v2.db`. Excluded from `F06`'s 10 confirmed detached verbs. |
| **`#4221 Vergewaltigung`** (`Die <b>Vergewaltigung</b> ist ein schweres Verbrechen.`) | **1/3 Dismissed** as example bug (1 CONFIRM / 2 DISMISS) | Sentence `"Rape is a serious crime."` is strictly legal/non-graphic news register compliant with `REQ-VOC-09` if the headword stays in the lexicon; whether to remove the headword itself is a vocabulary-selection policy call (Ticket #8 / Ticket #12). |
| **`#2959 sauer`** (`Die Zitrone schmeckt <b>sauer</b>, und mein Chef ist heute <b>sauer</b>.`) | **0/3 Dismissed** (3/3 DISMISS) | Grammatical, intentional dual-sense example (not a broken duplicate token like `#3853 frischen` or `#4567 bahnen`). |
| **`7` Dutch loanword histories** (`Aktie`, `Gas`, `tanzen`, `Tee`, `Flagge`, `Plakat`, `Schokolade`) | **0/3 Dismissed** (3/3 DISMISS) | Legitimate historical loanword etymologies (distinct from the `2` gratuitous Dutch cognates `#1835 niedrig` & `#4772 Opa` in `F11`). |
| **`3` English cognates & `7` informative subtype POS hints in `DisambigHint`** | **0/3 Dismissed** (3/3 DISMISS) | `#0261 Auto` (`automobile`), `#1878 Fest` (`festival`), `#2331 real` (`realistic`) are normal English words, not German compound leaks; `separable verb`, `subordinating conjunction`, `correlative conjunction`, `proper noun`, `collective noun`, `demonstrative pronoun` add genuine grammatical information beyond `ProdPOS`. |

---

## 5. Deterministic Script Verification Log (`REQ-AUD-05`)

Script: [`docs/audit/scripts/audit_card_content.py`](./scripts/audit_card_content.py) (v4 — strictly read-only, runs in ~3s on both main repo and worktrees).

| Check | Verifier Findings (v2 -> v4) | Final Verified v4 Output (`3/3` Signed Off) |
| --- | --- | --- |
| **C01** US Spellings | Verifier 1 caught 1 FN (`#4069 Bekämpfung: combatting`); added doubled-`t`/`s` UK patterns | **`24`** strict primary cards (**`33`** occ); **`20`** borderline occ; **`17`** secondary cards (**`20`** occ) |
| **C02** UK Idioms | Verifiers 1–3 caught 3 FNs (`#3192 Zelt: marquee`, `#3198 stürmen: pitch`, `#3306 mieten: to hire`), 2 `DisambigHint` UK idioms (`#3306`, `#5081`), and removed brittle hardcoded `ckey` predicates | **`36`** clear cards (**`46`** occ) + **`2`** `DisambigHint` UK idioms; **`40`** borderline occ |
| **C03** PG Taste | Split EN vs DE regexes (removing `dick`/`Schwanz` German FPs); trimmed noisy `sensitive` triggers (`trigger`, `breastfeed`, `drunk`) | **`7`** clear PG hits (`6` unanimous `F03a` + `#4221`); **`39`** sensitive triage candidates; **`0`** politician/party hits |
| **C04/C05** `ExampleDE` | Fixed unreachable `preposition_plus_fused_verb` branch (`#4520`), split `partial_bold` cards vs spans, removed `#2959 sauer` FP from `broken_dup_toks`, expanded noun gender check with lowercase intervening adj + `g == "m"` (`+3` true mismatches: `#2899`, `#3308`, `#4038`), sub-bucketed `nonsep_multi_bold` & `multiword_bold` | `no_bold=0`, `empty_bold=0`, `partial_bold=12 cards (13 spans)`, `nonsep_multi_bold=10/21`, `sep_anomalies=3`, `multiword_noun_bold=7/20`, `detached_insep=10`, `lowercase_lang_adjs=9`, `swiss_ss=2`, `pre_1996=0`, `broken_dup_toks=2`, `noun_gender_mismatches=8`, `punct_cap=0` |
| **C06** CEFR & HTML | Verified 3/3 exact | `cefr_by_rank=0`, `cefr_by_pos=5`, `html_balance_errs=0`, `plain_angle_leaks=0` |
| **C07–C09** Etymology | Removed place-name demonym & transliteration FPs (`δῆμος`, `Prinzess`, `be- -en`), stripped Markdown before PIE check, separated `2` Dutch cognates from `7` loanwords, added `#3230 Moderne` capture | `excl_total=138`, `excl_blank_gloss=138`, `excl_empty_story=1`, `excl_missing_root_name=19`, `excl_missing_literal_meaning=9`, `excl_lt12w=7`, `quote_blanked=4`, `stories=4058`, `max=40w`, `>40w=0`, `>2sent=15 (excl=0)`, `md=2`, `pie=0`, `textbook_jargon=2`, `dutch_cognates=2 (loanwords=7)`, `src<8=8` |
| **C10** `PartsHTML` | Generalized `_UNHYPHENATED_AFFIX_SET` and added non-macron foreign parts (`9`) | `total=1696`, `prefix_right=293`, `lang_code=4`, `structural=5`, `foreign_macrons=8`, `other_foreign=9` |
| **C11** `PrerequisiteFor` | Verified 3/3 exact (corrected `known-issues.md`'s `"29 notes"` to `27` displayed labels off `>= 200`) | `403` cards, `548/548` wrong (all match raw `freq_rank`), `27` off `>= 200`, max delta `3,498` |
| **C12** `StorySource` | Verified 3/3 exact | `172` empty-`Story`/non-empty-`StorySource`; `0` reverse |
| **C13** Templates/CSS | Verified 3/3 exact | `prod_front_spoilers=(False,False,False,0)`, `dead_sec_last=True`, `prereq_css_override=True (129 nouns)`, `prod_dup_en=True`, `stale_url_decks=3`, `footer_gemma=False`, `added_no_cefr=157`, `make_prod_disabled=3` |
| **C14** `DisambigHint` | Separated `1` German compound outside `not:` (`#4790`) from `3` English cognates; lowered `rev_root` & `ex_en_leaks` min len to `3` (`+2` `#1137`, `#3134`; `+1` `#4539 Don`); excluded `7` informative subtype POS hints | `total=1940`, `exact=1`, `comp_in_not=32 cards (33 occ)`, `german_out_not=1`, `rev_root=27`, `gram_gender=0`, `pure_pos=49`, `red_emb_pos=95` (`144` true total), `>48c=3`, `ex_en_leaks=5`, `mixed_pos_clusters=243` (`359` unneeded hints) |
| **C15** `verify.py` | Verified `prod_due` unpacking explicitly + added full Deck Order sequence equality check | `verify_release_passed=True`, `unindexed_zip=0`, `prod_topo_viols=0`, `prod_exact_order=True`, `raw_ex_de_html_entities=0` |
| **C16** Code & Cache | Fixed **2 critical static bugs** caught by 3/3 verifiers (`prompt_mentions_pg_classroom_safe` had matched local var `pg`; `disambig_cluster_includes_pos` had inverted logic) | `cache_rows=5201` (`44` orphans, `5153 ok`/`4 quote_fail`), `dual_sep_audio_collisions=2`, `prompt_pg=False`, `cluster_pos=False` |

---

## 6. Cross-Ticket Handoffs

- **To [Audit top-5,000 vocabulary selection, frequency folding, A1/A2 completeness, and obscenities](https://github.com/wblakecaldwell/anki-german-roots-first/issues/8) (`vocab.py`):**
  1. Remove vulgar proper-name homograph `#1784 Johannes`, proper-name/brand homographs `#1362 Klaus`, `#2518 Telekom`, `#4539 Don`, `#4701 Hugo`, Swiss `ss` duplicates `#2339 ausser` / `#2710 Grösse`, colloquial `#4328 ma`, 0-hit homograph `#4903 verbrechen`, `#3853 frischen`, and evaluate `#4138 vergewaltigen` / `#4221 Vergewaltigung` / `#4375 Selbstmord` / `#1073 Star` (celebrity vs starling) / `#3870 Muslime` / `#1189 Moment` / `#1211 Service` / `#1412 Gute` / `#2038 Rote`.
- **To [Audit Wiktionary morphology compiler and noun/verb grammar](https://github.com/wblakecaldwell/anki-german-roots-first/issues/4) (`wiktionary.py`):**
  - Confirmed downstream `ExampleDE` gender contradictions on `#0475 das Daten`, `#4888 der Stadtwerke`, `#4038 der Logo`, `#3308 der Level`, and `#2899 der Fakt` (note `#2899` itself is an LLM grammar bug `eine bekannte Fakt` on valid `der Fakt`).
- **To [Audit compound decomposition, root filtering, and spaced DAG ordering](https://github.com/wblakecaldwell/anki-german-roots-first/issues/5) (`compounds.py`, `order.py`):**
  1. Fix **`#3230 Moderne`** homograph link (`Moderne` linked to `modern|verb|insep` "to rot/molder" instead of `modern|adj|` "modern", `F20`).
  2. Integrate Ticket #6's confirmed specs for `_format_parts_html()` prefix-left layout (`F12`), `138/138` Excluded-Root gloss population (`F09`), `PrerequisiteFor` queue positions (`F13`), and `StorySource` consistency (`F14`).
- **To [Run 100% local German ASR, acoustic checks, and audio pipeline audit across all 10,289 MP3s](https://github.com/wblakecaldwell/anki-german-roots-first/issues/9) (`audio.py`):**
  - Confirmed **`2`** dual-separability word MP3 hash collisions (`#1603`/`#2988 umgehen`, `#2645`/`#4718 wiederholen`) from `export_apkg.py:725, 754` omitting separability (`REQ-AUDI-06`), plus sentence MP3 regeneration list for all rewritten `ExampleDE` cards (`F03a`, `F04`, `F05`, `F06`, `F07`).
- **To [Audit documentation split, audience boundaries, .apkg parity, and clean-room hygiene](https://github.com/wblakecaldwell/anki-german-roots-first/issues/7) (`LICENSE`/`NOTICE`/`docs/`):**
  - Confirmed stale `wblakecaldwell/anki-german` URLs on all 3 decks in `export_apkg.py:70` (`REQ-LIC-06`) and missing `Gemma 4` in card `.source-line` footer (`export_apkg.py:84`, `REQ-LIC-05`).
- **To [Prototype deck/cards/*.yaml, deck/order.yaml, inspect-order, Rich --regenerate, and verify-pr UX](https://github.com/wblakecaldwell/anki-german-roots-first/issues/10):**
  - Confirmed `44` orphan rows in `clean_content_cache.db` reinforcing retirement (`REQ-SRC-04`), and every deterministic gate in `verify.py` (`F19`) should run offline in GitHub Actions CI (`REQ-SRC-10`, `REQ-CODE-07`).
- **To [Triage Contested (2/3) findings and sign off on the v1.0 Remediation Spec](https://github.com/wblakecaldwell/anki-german-roots-first/issues/12):**
  - **0 Contested (2/3) items** escalated from Ticket #6; optional policy confirmation items noted transparently in §4 (`F03b` ~8–10 avoidable-sense polish rewrites, `F08` optional `min(rank, position)` A1 tightening).
