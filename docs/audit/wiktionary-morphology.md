# Wiktionary Morphology Compiler & Noun/Verb Grammar Audit (`wiktionary.py` & `.apkg`)

**Wayfinder Ticket:** [Audit Wiktionary morphology compiler and noun/verb grammar](https://github.com/wblakecaldwell/anki-german-roots-first/issues/4)  
**Parent Map:** [v1.0 Release Readiness Audit & Remediation Spec](https://github.com/wblakecaldwell/anki-german-roots-first/issues/1)  
**Requirements Audited:** `REQ-CARD-02`, `REQ-CARD-03`, `REQ-CARD-04`, `REQ-CODE-01` (plus upstream `REQ-VOC-02`, `REQ-VOC-04`, `REQ-VOC-05`, `REQ-VOC-06`, `REQ-VOC-07`, `REQ-VOC-08`, `REQ-ROOT-02`, `REQ-AUDI-05` impacts)  
**Artifacts Audited:** `src/anki_german/wiktionary.py` (1,161 lines) and consumers (`vocab.py`, `compounds.py`, `enrich.py`, `export_apkg.py`, `verify.py`), `data/german-5000-roots-first.apkg` (5,157 notes), `data/plan_5000.json`, `data/wiktionary_v2.db` (110,801 entries / 269,531 `form_of` rows), and `data/kaikki-german.jsonl.gz`  
**Deterministic Script:** [`docs/audit/scripts/audit_wiktionary.py`](./scripts/audit_wiktionary.py) (independently verified by 3 isolated agents per `REQ-AUD-05`)

---

## 1. Methodology & Audit Protocol (`REQ-AUD-01`..`REQ-AUD-06`)

1. **Blind Independent Discovery (3 isolated agents, zero access to `known-issues.md`):** Three independent agents inspected `src/anki_german/wiktionary.py`, `data/german-5000-roots-first.apkg`, `data/wiktionary_v2.db`, and `data/kaikki-german.jsonl.gz` in isolated contexts. All four prior hypotheses in `known-issues.md` §1 (`H1.1`–`H1.4`) were independently rediscovered blindly by **3/3** agents, alongside 20 additional candidate defect classes.
2. **Deterministic Audit Script & 3-Agent Verification (`REQ-AUD-05`):** A single reproducible script (`docs/audit/scripts/audit_wiktionary.py`) quantified every candidate defect across all 5,157 shipped notes, `wiktionary_v2.db`, and `kaikki-german.jsonl.gz`. Three fresh isolated Script-Verifier & Adjudicator agents independently audited all 14 checks (`C01`–`C14`), caught precision caveats (undercounts in `C04` and `C12`; false positives in `C02`, `C04`, `C05`, `C08`, `C12`, `C14`), and verified the refined counts.
3. **3-Agent Consensus Diagnosis Adjudication (`REQ-AUD-01`..`REQ-AUD-04`):** The same 3 fresh isolated adjudicators cast independent votes across all 24 docket items (`F01`–`F24`) and all 4 §1 prior hypotheses (`H1.1`–`H1.4`).

### Consensus Tally Summary
- **Confirmed (3/3 unanimous): 23 defect items** (enter the v1.0 Remediation Spec)
- **Contested (2/3): 0 items** (zero escalations required from Ticket #4)
- **Dismissed (0/3 unanimous non-defects / false positives): 5 explicit exclusions** documented below so remediation does not over-correct valid German

---

## 2. Prior Hypotheses Verdict (`known-issues.md` §1, `REQ-AUD-06`)

| Hypothesis | Blind Discovery | Final 3/3 Verdict | Verified Scope vs. Prior Claim |
| --- | --- | --- | --- |
| **H1.1** Adjectival nouns use ungrammatical headwords, TTS audio, and plurals | 3/3 blind | **CONFIRMED (3/3)** | Exact: **16** ungrammatical definite singular `Word`/TTS cards (`der Deutscher`, `der Beamter`, `das Neues`, etc.; **483** DB-wide), **51/52** ungrammatical definite plurals (`pl. die Deutsche`), plus **1** newly found missing-metadata card (`#4712 das Wesentliche`). |
| **H1.2** Secondary senses wipe out real plurals (`~45+` cards) | 3/3 blind | **CONFIRMED (3/3) — count refined to 29 (+2 `vocab.py`)** | Prior `~45+` estimate was overstated. Verified `wiktionary.py` defects: **6** countable nouns flipped to `pl. only` by `1/N` secondary senses (`Apfel`, `Eingang`, `Umstand`, `Mittel`, `Abzug`, `Reichtum`) + **1** dual-head `Weihnachten` + **22** partial-sense `uncountable` nouns (`Wort`, `Sonne`, `Angebot`, `Ohr`, etc.) = **29** `wiktionary.py` cards, plus **2** `vocab.py` multi-entry homograph collisions (`#0800 Treffen`, `#4657 Weiche`). The **7** all-senses-uncountable nouns (`Stress`, `Zucker`, `Kapital`, `Applaus`, `Pech`, `Verstand`, `Globalisierung`) and `Konsum`/`Futter` are legitimately uncountable and NOT defects. |
| **H1.3** Plural-only nouns keep singular gender | 3/3 blind | **CONFIRMED (3/3) — expanded 3 -> 5 cards** | Confirmed all 3 cited cards (`#0475 das Daten`, `#3316 das Menschenrechte`, `#4888 der Stadtwerke`) PLUS 2 additional feminine-mislabeled plural-only cards (`#1057 die Karten`, `#2807 die Bauarbeiten` tagged `NOUN · FEM`/`gender-die` instead of `NOUN · PLURAL`/`gender-pl`). DB-wide: **82** true pluralia tantum with non-`pl` gender (plus **15** false pluralia tantum from H1.2). |
| **H1.4** Kaikki headword-qualifier tag leak drops essential A1/A2 words | 3/3 blind | **CONFIRMED (3/3) — expanded scope** | All **12** cited words confirmed dropped (`Herz`, `März` [sole missing month -> `REQ-VOC-05`], `Meter`, `Kilometer`, `das Gehalt`, `Butter`, `Taxi`, `Drittel`, `Kompromiss`, `Joghurt`, `Cola`, `Bach`). Total: **38–41** dropped modern Bundesdeutsch lemmas (`zipf >= 3.5`, also incl. `E-Mail`, `Account`, `Service`, `das Münster`, `Plastik\|n`, `Zentimeter`, `Millimeter`, `Quadratmeter`, `Zubehör`, `Döner`, plus sense corruption on `Viertel`/`Achtel`), compounded by **7** additional lemmas dropped by inclusive `Germany`+regional filtering (`Bundesliga`, `Landtagswahl`, `Chefredakteur`, `Metzger`, `Joghurt`, `klingeln`, `Schreiner`) and a bonus `_NOUN_GENDER_EXP_RE` bug when a qualifier precedes gender (`E-Mail (predominantly) f`, `Joghurt (Germany) m`, `Bund (Germany, Switzerland) n`). |

---

## 3. Confirmed Findings (3/3 Unanimous — Enter Remediation Spec)

### Critical Severity (6 items)

#### F01 (`H1.1a`): Adjectival noun definite singular headwords & TTS audio
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-02`, `REQ-AUDI-05`, `REQ-CODE-01`
- **Root Cause:** `wiktionary.py:1149-1158` (`format_display_word`) concatenates `f"{art} {lemma}"` and ignores `morph["definite_nom"]` (already extracted at `wiktionary.py:424-425, 474-475`).
- **Verified Impact:** **16** `.apkg` cards (100% of masculine `-er` and neuter `-es` adjectival nouns; **483** DB-wide): `#1163 der Deutscher`, `#1424 das Neues`, `#1783 der Vorsitzender`, `#2045 der Zweiter`, `#2213 der Beamter`, `#3377 der Einzelner`, `#3492 der Erster`, `#3574 der Toter`, `#3758 das Gleiches`, `#3867 das Bestes`, `#4010 der Grüner`, `#4292 der Abgeordneter`, `#4481 das Gutes`, `#4571 der Betroffener`, `#5006 der Verantwortlicher`, `#5073 der Bester`. Also poisons `tts_word` and bundled word MP3s.
- **Remediation Spec:** In `format_display_word()`, when `morph.get("adjectival")` and `morph.get("definite_nom")` exist, return `(definite_nom, f"{definite_nom}.")`. Regenerate the 16 affected word MP3s.

#### F02 (`H1.1b`): Adjectival noun definite plurals + missing adjectival metadata
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-02`, `REQ-CODE-01`
- **Root Cause:** `_extract_noun_morph` (`wiktionary.py:422-427, 462-465`) prefers indefinite strong `plural` (`tset == {"plural"}`, e.g. `Deutsche`, `Beamte`) over `definite_pl` (`tset == {"definite", "plural"}`, e.g. `die Deutschen`, `die Beamten`), and `format_noun_sub` (`wiktionary.py:1084-1085`) unconditionally prepends `pl. die `. Separately, `#4712 das Wesentliche` uses a bare `head|de|noun` template without `adjectival` metadata and ships blank `WordSub`.
- **Verified Impact:** **51/52** adjectival nouns in `.apkg` (every countable adjectival noun: `#0254 pl. die Deutsche`, `#0909 pl. die Jugendliche`, `#2213 pl. die Beamte`, etc.) + **1** unflagged adjectival noun (`#4712 das Wesentliche`).
- **Remediation Spec:** For `is_adjectival` nouns, store `definite_pl` (stripped of leading `"die "`) as the plural displayed after `pl. die ` in `format_noun_sub()` (rendering `pl. die Deutschen`, `pl. die Beamten`). Handle uncountable/bare-template adjectival nouns (`Neues`, `Wesentliche`) cleanly (`adjectival noun · uncountable`).

#### F03 (`H1.2a`): Secondary `plural-only` sense erases valid plural and flips countable nouns to `pl. only`
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-02`, `REQ-CARD-03`, `REQ-CODE-01`
- **Root Cause:** `_extract_noun_morph` (`wiktionary.py:367-369, 388-390`) computes `all_s_tags` as the union across ALL senses and triggers `is_pluralia_tantum = True` if any single secondary sense carries `"plural-only"`, discarding the headword plural at lines `462-465` and emitting `pl. only (die <Singular>)` alongside singular articles.
- **Verified Impact:** **7** `.apkg` cards: **6** partial-sense corruptions (`#0772 Mittel` [1/6], `#1844 Eingang` [1/7 -> `pl. only (die Eingang)`], `#2764 Umstand` [1/2 -> `pl. only (die Umstand)`], `#3972 Abzug` [1/7], `#4019 Apfel` [1/4 -> `pl. only (die Apfel)`, stripping `Äpfel`!], `#4423 Reichtum` [1/4]) + **1** dual-head-template tag leak (`#1442 Weihnachten`, `n` + `pl (plural only)` -> `pl. only (die Weihnachten)`). **15** false pluralia tantum DB-wide.
- **Remediation Spec:** Set `is_pluralia_tantum = True` ONLY when the primary `de-noun` headword itself is plural-only (`gender == "pl"`, `"plural only"`, `"(plural)"`, and no singular genitive/plural paradigm), OR when ALL non-archaic senses are strictly `plural-only` (without `"often"`/`"sometimes"`) AND no headword plural exists. Represent `Weihnachten` accurately as a sg./pl. festival noun.

#### F04 (`H1.2b`): Secondary `uncountable` sense erases valid plural on countable nouns
- **Vote:** 3/3 Confirmed (with strict exclusion of genuinely uncountable nouns) | **Requirements:** `REQ-CARD-03`, `REQ-CODE-01`
- **Root Cause:** `_extract_noun_morph` (`wiktionary.py:391-395`) sets `is_uncountable = True` whenever `"uncountable" in all_s_tags and "countable" not in all_s_tags`. Because English Wiktionary leaves standard countable senses untagged, any single secondary uncountable sense erases the valid headword plural. Separately, `vocab.py:710` multi-entry deduplication allowed uncountable/gerund homographs to beat countable nouns on `#0800 Treffen` and `#4657 Weiche`.
- **Verified Impact:** **22** partial-sense countable nouns in `.apkg`: `#0309 Wort` (`Wörter`), `#0320 Sonne` (`Sonnen`), `#0390 Angebot` (`Angebote`), `#1020 See` (`Seen`), `#1194 Strom` (`Ströme`), `#1358 Brand` (`Brände`), `#1393 Lauf` (`Läufe`), `#1434 Realität` (`Realitäten`), `#1453 Presse` (`Pressen`), `#1668 Gewicht` (`Gewichte`), `#1716 Ausdruck` (`Ausdrücke`), `#1853 Spannung` (`Spannungen`), `#1915 Stoff` (`Stoffe`), `#2144 Ohr` (`Ohren`), `#2158 Bedenken` (`Bedenken`), `#2224 Vorlage` (`Vorlagen`), `#2616 Vereinigung` (`Vereinigungen`), `#2751 Abkommen` (`Abkommen`), `#2788 Salz` (`Salze`), `#2861 Rasse` (`Rassen`), `#4337 Pension` (`Pensionen`), `#4972 Weisheit` (`Weisheiten`) — plus **2** `vocab.py` homograph selection defects (`#0800 Treffen`, `#4657 Weiche`, deferred to Ticket #8).
- **Remediation Spec:** Set `is_uncountable = True` ONLY when `"no plural"` appears in the primary `de-noun` head expansion OR every non-archaic sense carries `"uncountable"` / `"no-plural"` (preserving valid `uncountable` status on the 7 all-senses-uncountable nouns `Stress`, `Zucker`, `Kapital`, `Applaus`, `Pech`, `Verstand`, `Globalisierung`, while restoring plurals on all 22 partial-sense nouns).

#### F05 (`H1.3`): True plural-only nouns given singular gender, article, POS, and GenderClass
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-02`, `REQ-AUDI-05`, `REQ-CODE-01`
- **Root Cause:** `_NOUN_GENDER_EXP_RE = re.compile(r"\s+(m|f|n|pl)\b")` (`wiktionary.py:127, 375-390`) captures `m`/`f`/`n` right before `pl` in `"Daten n pl (plural only)"` / `"Stadtwerke m (plural)"` and never overrides `gender` to `"pl"` when `is_pluralia_tantum` is True.
- **Verified Impact:** **5** `.apkg` cards (**3** with ungrammatical singular articles & TTS): `#0475 das Daten` (`NOUN · NEUT`, `gender-das`), `#3316 das Menschenrechte` (`NOUN · NEUT`, `gender-das`), `#4888 der Stadtwerke` (`NOUN · MASC`, `gender-der`, blank `WordSub`), `#1057 die Karten` (`NOUN · FEM`, `gender-die`), `#2807 die Bauarbeiten` (`NOUN · FEM`, `gender-die`). **82** true pluralia tantum DB-wide.
- **Remediation Spec:** Check for true plural-only status (`\s+(?:[mfn]\s+)?pl\b`, `"plural only"`, `"(plural)"`, or all senses `plural-only` without singular plural) BEFORE matching singular `m`/`f`/`n`, forcing `gender = "pl"` (`die`, `NOUN · PLURAL`, `gender-pl`). Regenerate affected word MP3s (`die Daten`, `die Menschenrechte`, `die Stadtwerke`).

#### F06 (`H1.4a`): Kaikki headword-qualifier & multi-head-template tag leakage dropping modern Bundesdeutsch lemmas (+ `_NOUN_GENDER_EXP_RE` parenthetical bug)
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-VOC-05`, `REQ-VOC-06`, `REQ-CODE-01`
- **Root Cause:** Upstream Kaikki propagates parenthetical qualifiers on alternate genders/genitives/diminutives in `head_templates[0]` (e.g., `Herz n (... or (very rare) Herzes)`, `Meter m or (dated) n`, `Gehalt n or (now only Austrian) m`, `Taxi n or (Switzerland, but rare) m`) and secondary `head_templates[1:]` (e.g., `März` obsolete weak template, `Bach f` obsolete, `Butter m` dialectal) onto EVERY `sense["tags"]` array. `build_index` (`wiktionary.py:713-726`) blindly sets `is_archaic` and `all_sense_tags` from `sense["tags"]`. Bonus bug: `_NOUN_GENDER_EXP_RE` (`wiktionary.py:127`) also fails when a parenthetical sits between headword and gender (`E-Mail (predominantly) f`, `Joghurt (Germany) m`, `Bund (Germany, Switzerland) n`).
- **Verified Impact:** **38–41** dropped modern Bundesdeutsch lemmas (`zipf >= 3.5`), including all 12 §1.4 probes: **`März`** (5.15, sole missing month -> `REQ-VOC-05` failure!), `Meter` (5.06), `Herz` (5.03), `Kilometer` (4.81), `Service` (4.61), `E-Mail` (4.61), `das Münster` (4.61), `Drittel` (4.44), `Account` (4.40), `das Gehalt` (4.38), `Bach` (4.33), `Zentimeter` (4.22), `Butter` (4.18), `Taxi` (4.15), `Cola` (4.09), `Match` (4.07), `Plastik|n` (4.05), `Kompromiss` (3.94), `Millimeter` (3.91), `Zubehör` (3.86), `Quadratmeter` (3.83), `Tattoo` (3.78), `Döner` (3.77), `Joghurt` (3.69) — plus sense corruption on `#1826 Viertel` and `#4463 Achtel` (primary senses killed -> shipped regional liter homographs).
- **Remediation Spec:** In `build_index()`, sanitize headword-leaked qualifier tags before computing `is_archaic` and per-sense cleanliness (cross-checking against `head_templates` qualifier clauses and sense-level leading parentheticals in `raw_glosses`). Update `_NOUN_GENDER_EXP_RE` to skip optional parentheticals like `(predominantly)` / `(Germany)` between headword and gender.

---

### High Severity (10 items)

#### F07 (`H1.4b`): Inclusive regional filtering rejects words that ALSO carry `"Germany"`
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-VOC-04`, `REQ-VOC-06`, `REQ-CODE-01`
- **Root Cause:** `vocab.py:643-646` (fed by `wiktionary.py`'s `all_sense_tags`) rejects any entry whose tags intersect `{"Austria", "Switzerland", "Southern-Germany", ...}` even when `"Germany"` is simultaneously present.
- **Verified Impact:** **7** genuine modern Bundesdeutsch lemmas (`zipf >= 3.5`) dropped: `Bundesliga` (4.75), `Landtagswahl` (3.97), `Chefredakteur` (3.78), `Metzger` (3.73), `Joghurt` (3.69), `klingeln` (3.69), `Schreiner` (3.52). (Excludes case-inflated regional `sturm|adj`.)
- **Remediation Spec:** Do not treat a sense/entry as regionally excluded when unrestricted `"Germany"` is co-present alongside `"Austria"`/`"Switzerland"` (still excluding sub-regional-only entries like `Southwestern`/`Bavaria`/`Swabia`).

#### F08: `all_sense_tags` set-intersection logic leaks entries with zero clean modern Bundesdeutsch senses
- **Vote:** 3/3 Confirmed (exempting neutral news word `#3302 das Regime`) | **Requirements:** `REQ-VOC-02`, `REQ-VOC-04`, `REQ-VOC-08`, `REQ-CODE-01`
- **Root Cause:** `build_index` (`wiktionary.py:715-726`) computes `all_sense_tags` as the set intersection across senses. When Sense 1 and Sense 2 carry *different* disqualifying tags (e.g., `obsolete` + `Switzerland`), the intersection contains neither.
- **Verified Impact:** **273** Kaikki entries globally; **9** confirmed zero-clean-sense multi-sense leaks in `.apkg`: Swiss `ss` duplicates `#2339 ausser` & `#2710 Grösse`, Austrian/Swiss/regional `#3556 heuer`, `#4912 Spital`, `#1826 Viertel` ("quarter liter"), `#4463 Achtel` ("eighth liter"), vulgar `#1983 geil`, derogatory/archaic `#3182 Weib`, rare/archaic `#2716 Süd` — plus **1** single-sense unfiltered leak `#4328 ma|adv|` (`pronunciation-spelling`).
- **Remediation Spec:** Replace/augment `all_sense_tags` intersection with a per-sense predicate `has_clean_bundesdeutsch_sense` (True iff at least one sense has zero disqualifying tags after F06 headword-leak sanitization and F07 `"Germany"` exemption). Exclude `pronunciation-spelling`; do NOT blanket-ban neutral news headwords like `Regime` (`REQ-VOC-09`) solely on a Wiktionary `derogatory` tag.

#### F09: Verb preterite extraction prefers conjugation table over authoritative `de-verb` headword
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-04`, `REQ-CODE-01`
- **Root Cause:** `_extract_verb_morph` (`wiktionary.py:568-575, 597`) sets `pret = preterite_3s or preterite_head` and accepts `first-person` alongside `third-person`.
- **Verified Impact:** **1** broken `.apkg` card (`#1931 abstimmen|verb|sep` -> **`Prät: stimme ab`** instead of **`stimmte ab`**); **95** Kaikki verb entries mismatch `head_pasts` DB-wide (e.g., `quellen -> quellte` vs `quoll`, `durchfallen -> fiel` vs `durchfiel`, and 1sg `mich` beating 3sg `sich` on reflexive idioms).
- **Remediation Spec:** Flip precedence to `pret = preterite_head or preterite_3s or preterite_1s`, separating `third-person` from `first-person` so 3sg always precedes 1sg in table fallback.

#### F10: Ungrammatical 2sg sibilant verb form (`#4007 verstoßen -> du: verstößtst`)
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-04`, `REQ-CODE-01`
- **Root Cause:** Upstream Kaikki emits impossible `verstößtst` first in `forms`; `_extract_verb_morph` (`wiktionary.py:549-550`) accepts it without morphological validation.
- **Verified Impact:** **1** `.apkg` card (`#4007 verstoßen|verb|insep` -> `du: verstößtst`, should be `verstößt`).
- **Remediation Spec:** Add a deterministic Bundesdeutsch 2sg sibilant-stem guard in `_extract_verb_morph()` rejecting impossible endings `(?:ßst|ßtst|ssst|zst|tzst|xst)$` (falling back to the next valid 2sg form or `present["er"]` -> `verstößt`), and enforce zero violations in `verify.py`.

#### F13: Optionally reflexive transitive/intransitive verbs falsely forced to `sich <verb>`
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-02`, `REQ-VOC-07`, `REQ-CODE-01`
- **Root Cause:** `_extract_verb_morph` (`wiktionary.py:586-589`) sets `is_reflexive = True` when every active sense includes `"reflexive"`, even when the same sense also carries `"transitive"`, `"intransitive"`, or `"ditransitive"`.
- **Verified Impact:** **7/17** `sich`-prefixed `.apkg` cards: `#1867 sich überlegen`, `#2228 sich anmelden`, `#2489 sich streiten`, `#3459 sich etablieren`, `#3855 sich waschen`, `#4205 sich baden`, `#4534 sich irren`. (Note: `#2872 weiten` and `#4864 verdoppeln` are also transitive in real German despite Wiktionary tagging only `reflexive` — flag for Card Source YAML review.)
- **Remediation Spec:** Mark `morph["reflexive"] = True` ONLY when ALL active senses carry `"reflexive"` AND NONE carry `{"transitive", "intransitive", "ditransitive", "often", "sometimes"}`.

#### F14: Reflexive verb conjugation tables omit reflexive pronouns
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-04`, `REQ-CODE-01`
- **Root Cause:** `render_verb_table_html` (`wiktionary.py:1007-1050`) never checks `morph.get("reflexive")`.
- **Verified Impact:** **17/17** `sich`-prefixed `.apkg` verbs render incomplete bare verb forms (e.g., `#3370 sich weigern` -> `ich weigre`, `#3034 sich erholen` -> `ich erhole`, `#3130 sich auswirken` -> `er/sie/es wirkt aus`).
- **Remediation Spec:** Extract `reflexive_case` (`"acc"` vs `"dat"`, derived from `"dative"` tag — critical for dative reflexives like `bahnen` -> `mir/dir/sich`) in `_extract_verb_morph`. In `render_verb_table_html()`, render the matching reflexive pronoun (`mich/dich/sich/uns/euch/sich` or `mir/dir/sich/uns/euch/sich`) after the finite verb and BEFORE any detached separable prefix (`wirkt sich aus`, `Prät: wirkte sich aus`, `Perf: hat sich ausgewirkt`).

#### F15: IPA selection & formatting defects (`note`, `Standard-German`, `_BAD_IPA_TAGS`, trailing hyphen, double-IPA)
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-02`, `REQ-CODE-01`
- **Root Cause:** `_extract_ipa` (`wiktionary.py:54-76, 248-296`) ignores `snd.get("note")`, omits `"Standard-German"` from `has_standard`, omits `Upper-German`/`Western`/`unstressed`/`inflected`/`plural` from `_BAD_IPA_TAGS`, unconditionally bans `Northern-Germany` (discarding standard Bundesdeutsch `-ig` `/ɪç/` on `wichtig`/`billig`), does not skip trailing-hyphen fragments (`-/`, `-]`), and does not split multi-transcription strings (`/.../ [...]`), which `vocab.py:816` `.strip("/[] ")` corrupts into unbalanced delimiters.
- **Verified Impact:** **14** distinct `.apkg` cards:
  - **2** broken unmatched delimiters: `#0222 Leute` (`/ˈlɔɪ.tə/ [ˈlɔe̠.t(ʰ)ə/`), `#3136 beseitigen` (`/bəˈzaɪ̯tɪɡn̩/ [bəˈzaɪ̯tɪɡŋ̩/`).
  - **1** trailing-hyphen stem fragment: `#3173 schief` (`/ʃiːf-/`).
  - **11** additional selection defects: `#0057 kein` (Swabian `/kɔɪ̯/` beat `Standard-German` `/kaɪ̯n/`), `#0370 allein` (Swabian `/(ʔ)əˈlɔɪ̯/` beat `/(ʔ)aˈlaɪn/`), `#0189 wichtig` (Saxon/Rhineland `/ˈvɪʃtɪʃ/`), `#2318 billig` (`Upper-German` `[ˈbɪlɪkʰ]`), `#1052 Vorschlag` (colloquial `/ˈfoːɐ̯ʃlax/`), `#2721 Papa` (obsolete/lofty `/paˈpaː/`), `#0724 überall` (`Western` `/ˌʏbɐˈʔal/`), `#0059 du` (`unstressed` `/du/`), `#0414 Österreich`, `#2443 Österreicher`, `#3905 österreichisch` (Austrian variants beating `Standard-German`). (Borderline note: `#2445 fernsehen` has `"Germany, official standard, but rare"` `/ˈfɛʁnˌzeː.ən/`.)
- **Remediation Spec:** In `_extract_ipa()`: (1) split multi-IPA strings to take the first valid `/.../` or `[...]` token; (2) skip trailing-hyphen fragments (`-/`, `-]`); (3) inspect `snd.get("note")` for dialectal/colloquial/obsolete qualifiers without penalizing inclusive standard notes (`"prescriptive standard"`, `"most of Germany"`, `"official standard"`); (4) add `"Standard-German"` to highest-priority standard tags; (5) add `Upper-German`, `Western`, `unstressed`, `inflected`, `plural` to `_BAD_IPA_TAGS`, stop hard-banning `Northern-Germany` (so Bundesdeutsch `-ig` `/ɪç/` beats Saxon/Upper-German), and exempt `"Germany" in tags` from Austria/Switzerland rejection (`Kai`).

#### F19: False `N-Dekl.` (`weak_masc`) labels on mixed/strong masculine nouns with `-s` genitives
- **Vote:** 3/3 Confirmed (for the 5 strong/mixed `-s` nouns; KEEP `N-Dekl.` on the 5 `-ns` nouns) | **Requirements:** `REQ-CARD-02`, `REQ-CODE-01`
- **Root Cause:** `_extract_noun_morph` (`wiktionary.py:397-402`) triggers `is_weak_masc = True` whenever `"weak" in all_s_tags`, firing on `mixed or weak` / `strong or weak` nouns whose weak declension is archaic/rare/proscribed.
- **Verified Impact:** **5** `.apkg` cards falsely labeled `N-Dekl.` alongside strong `-s` genitives: `#0987 Autor` (`des Autors`), `#0999 Typ` (`des Typs`), `#1073 Star` (`des Stars`), `#3428 Nerv` (`des Nervs`), `#4137 Oberst` (`des Obersts`).
- **Remediation Spec:** Set `is_weak_masc = True` ONLY when `gender == "m"`, primary declension in `head_expansion` is `weak` (excluding `mixed or weak` / `strong or weak`), AND `genitive` ends in `-n`, `-en`, or `-ns`. Explicitly **preserve** `N-Dekl.` on the 5 `-ns` nouns (`#0301 Name`, `#1092 Glaube`, `#1568 Gedanke`, `#2730 Wille`, `#3799 Funke`).

#### F20: `form_of` first-sense deduplication silently drops 48 modern German plural mappings
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CODE-01`, `REQ-VOC-02`, `REQ-VOC-03`
- **Root Cause:** `build_index` (`wiktionary.py:716, 728-744`) deduplicates `form_of` per `(target, pos)` on the first sense encountered; when an archaic/rare dative singular `-e` precedes the modern plural `-e`, only `is_archaic_or_dialectal = 1` is inserted and `resolve_form_of_exact(..., skip_archaic=True)` returns `[]`.
- **Verified Impact:** **48** DB-verified lost modern plural mappings, including `Wege -> Weg` (zipf 4.74), `Sterne -> Stern` (4.44), `Ereignisse -> Ereignis` (4.42), `Tode -> Tod` (4.40), `Könige -> König` (4.02), `Lande -> Land` (4.00), `Winde -> Wind` (3.64), `Schicksale -> Schicksal` (3.40), `Lichtjahre -> Lichtjahr` (3.32).
- **Remediation Spec:** Aggregate `form_of` per `(word, target, pos)` across ALL senses of an entry before insertion; set `is_archaic_or_dialectal = 0` and retain modern tags whenever ANY sense linking `(word -> target, pos)` is modern.

#### F22: Upstream Wiktionary genitive typo (`#3956 Teller`) & multi-gender first-match (`#4038 Logo`)
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-02`, `REQ-AUDI-05`
- **Root Cause:** Upstream Wiktionary `de-noun` typo `genitive Tellern` (while declension table has `Tellers`) passes unvalidated; `Logo m or n` puts marginal `m` before standard Bundesdeutsch `n`.
- **Verified Impact:** **2** `.apkg` cards: `#3956 der Teller` (`gen. des Tellern` -> must be `des Tellers`), `#4038 der Logo` -> must be **`das Logo`** (+ regenerate word MP3).
- **Remediation Spec:** Reject `gen == f"{lemma}n"` on non-weak masculine/neuter `-er` nouns (falling back to declension-table/regular `f"{lemma}s"` -> `Tellers`, enforced in `verify.py`), and add a small audited Bundesdeutsch gender preference table (`Logo -> n`) with regression tests.

---

### Medium Severity (6 items)

#### F11: Contracted `-re` 1sg present on all 51 `-ern` verbs (vs standard `-le` on `-eln` verbs)
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-04`
- **Root Cause:** Kaikki lists contracted `-re` before standard `-ere` in `forms`; `_extract_verb_morph` (`wiktionary.py:547-548`) takes first-match.
- **Verified Impact:** **51/51** `-ern` verbs in `.apkg` (`#0499 ändern -> ich ändre`, `#0591 feiern -> ich feire`, `#0846 erinnern -> ich erinnre`, `#1350 herausfordern -> ich fordre heraus`, `#3823 nähern -> ich nähre` [colliding with `nähren`!]). By contrast, all **22/22** `-eln` verbs (`ich handle`, `ich sammle`) ARE standard Bundesdeutsch.
- **Remediation Spec:** For `-ern` verbs, prefer uncontracted `-ere` 1sg present over contracted `-re` when both exist in `forms`; preserve standard contracted `-le` for `-eln` verbs.

#### F12: Incomplete 1-row verb conjugation table (`#0572 jungen`)
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-04`
- **Root Cause:** Kaikki has no conjugation table for the rare animal verb `jungen`; `_extract_verb_morph:563` populates only `present["er"]`. (`jungen` itself is an inflection hijack to be removed in Ticket #8/`vocab.py`.)
- **Verified Impact:** **1** `.apkg` card (`#0572 jungen|verb|insep`: 1/6 present rows, `er/sie/es: jungt`).
- **Remediation Spec:** Enforce a 6/6 present-row invariant in `verify.py` for all non-impersonal verbs (explicitly allowlisting only genuinely 3sg-impersonal verbs if ever included).

#### F17: Case table paradigm mismatch on `#0057 kein|pron|` & `#0033 sie|pron|`
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-04`
- **Root Cause:** `_CASE_TABLES` (`wiktionary.py:998-1001`) maps `("kein", "pron")` to the determiner paradigm (`Nom: kein / keine / kein / keine`, `"Negative article"`) instead of pronominal `keiner / keine / kein(e)s / keine`. `#0033 sie|pron|` has `Definition: "she, her"` while `_CASE_TABLES[("sie", "pron")]` (`wiktionary.py:976-979`) mixes 3sg.f and 3pl (`sie (she / they)`, `ihr / ihnen`).
- **Verified Impact:** **2** top-100 A1 cards (`#0057 kein|pron|`, `#0033 sie|pron|`).
- **Remediation Spec:** Give `("kein", "pron")` the true pronominal declension (`keiner / keine / keins / keine`, `"Negative pronoun"`) and align `#0057 kein` (`"no, not any"`) with `kein|det|` (coordinated with `vocab.py`). Align `#0033 sie|pron|`'s definition with its combined 3sg.f/3pl table (or clearly label sg vs pl rows).

#### F18: Missing case tables for declinable `DET` & `PRON` cards + 2-column CSS grid layout
- **Vote:** 3/3 Confirmed (scoped to declinable `DET`/`PRON`; indeclinables exempt) | **Requirements:** `REQ-CARD-04`
- **Root Cause:** `_CASE_TABLES` (`wiktionary.py:972-1002`) hardcodes only 14 keys; `export_apkg.py:364-368` applies `grid-template-columns: 1fr 1fr` to all `.conj-table tbody`, cramping 4-gender case rows.
- **Verified Impact:** `0/12` `DET` cards (incl. `mein`, `dein`, `sein`, `ihr`, `unser`, `euer`, `jeder`, `all`, `jeglicher`, `irgendein`, `viel`) and `27/38` `PRON` cards (incl. declinable `dieser`, `welcher`, `jener`, `jemand`, `niemand`, `sich`, `beide`, `mehrere`, `derselbe`, `derjenige`, `manch`, `solch`, `was`) have empty `Conjugation`. (~10 strictly indeclinable words like `etwas`, `nichts`, `einander`, `selber`, `paar` should remain table-free.)
- **Remediation Spec:** Expand deterministic case tables to cover all declinable `DET` and `PRON` cards (omitting indeclinables), and add a single-column CSS modifier (`.conj-table.case-table`) in `export_apkg.py` for 4-gender rows.

#### F21: `_is_bad_form` stripping sole plural (12 nouns) + Pass-2 declension bypass (8 nouns) + orphan adj comparatives (2 cards)
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-02`, `REQ-CODE-01`
- **Root Cause:** Pass 1 (`wiktionary.py:416-423`) strips `rare`/`uncommon` summary plurals via `_is_bad_form`, leaving 12 nouns with neither plural nor `uncountable` status, while Pass 2 (`wiktionary.py:430-451`) pulls untagged declension-table plurals for 8 other nouns whose summary plurals were all `rare`/`uncommon` (including `#2240 Furcht -> Fürchte` where `suppletive` plural was skipped by strict `tset == {"plural"}`). In `_extract_adj_morph`, stripping `rare`/`uncommon` regular comparisons left 2 adjectives with orphaned contracted comparatives and no superlative.
- **Verified Impact:** **22** `.apkg` cards: **12** blank-countability nouns (`Glaube`, `Haft`, `Hitze`, `Ersatz`, `Rassismus`, `Hardware`, `Kriminalität`, `Energiewende`, `Dankeschön`, `Silvester`, `Sozialismus`, `Express`), **8** Pass-2 bypass nouns (`Sport -> Sporte`, `Publikum -> Publika`, `Münster -> Münster`, `Furcht -> Fürchte`, `Versand -> Versände`, `Berücksichtigung`, `Biologie`, `Klassenerhalt`), and **2** orphan adj comparatives (`#0105 eigen -> eigner`, `#1447 willkommen -> willkommner`).
- **Remediation Spec:** When Pass 1 sees summary plural form(s) and rejects all of them as `rare`/`uncommon`, suppress Pass-2 declension-table fallback and mark the noun `uncountable` (or `pl. rare`) consistently across all 20 nouns. In `_extract_adj_morph`/`format_adj_sub`, never emit an orphaned comparative without a superlative.

#### F23: Dual-auxiliary Bundesdeutsch accuracy & strong/weak verb paradigm conflation
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-04`, `REQ-VOC-07`
- **Root Cause:** `_extract_verb_morph` (`wiktionary.py:529-532`) merges untagged conjugation-table auxiliary rows (re-introducing `rare` `haben` on `spazieren`) and preserves Kaikki's alphabetical `haben, sein` order (`aufstehen`/`fliehen`/`rennen` -> `hat/ist`) plus Southern/Austrian `sein` on static posture verbs (`stehen`/`liegen`/`sitzen`/`hängen`). Separately, `WiktionaryEntry.disambiguator` only uses `"sep"|"insep"`, collapsing strong/weak homographs (`#0935 hängen` pairs transitive weak example `"Ich hänge das Bild an die Wand."` with strong intransitive `hing / gehangen`; `#1004 abhängen` selects weak `"to take down"` over dominant strong `"to depend on"`).
- **Verified Impact:** **58** dual-aux verbs in `.apkg` (8 notable Bundesdeutsch issues: `stehen`, `liegen`, `sitzen`, `hängen`, `aufstehen`, `fliehen`, `rennen`, `spazieren`) + **2** strong/weak paradigm conflations (`#0935 hängen`, `#1004 abhängen`).
- **Remediation Spec:** Parse auxiliary qualifiers from `de-verb` head templates so `rare`/regional auxiliaries (`spazieren -> sein`) are not re-added by table rows; apply Bundesdeutsch standard auxiliaries for posture (`stehen`/`liegen`/`sitzen` -> `haben`) and core motion/change-of-state verbs (`aufstehen`/`fliehen`/`rennen` -> `sein`); align or split strong vs. weak paradigms on `hängen` and `abhängen` (coordinated with `vocab.py`/`enrich.py`).

---

### Low / Mixed Code-Hygiene Severity (2 items)

#### F16: Narrow phonetic `[...]` IPAs stripped & wrapped in `/.../` slashes + missing cross-POS IPA fallback
- **Vote:** 3/3 Confirmed (Low) | **Requirements:** `REQ-CARD-02`, `REQ-CODE-01`
- **Root Cause:** `vocab.py:816` calls `e.ipa.strip("/[] ")` and `export_apkg.py:417, 510` hardcodes `/{{IPA}}/`; no same-word cross-POS IPA fallback exists.
- **Verified Impact:** **544** `.apkg` cards wrap narrow phonetic `[...]` transcriptions in phonemic `/.../` slashes; **2** empty-IPA cards (`#0079 ihr|det|`, `#4246 Mars|noun|m`) have exact-case sibling POS entries with valid IPA (`/iːr/`, `/ˈmaʁs/`).
- **Remediation Spec:** Preserve exact `/.../` vs `[...]` delimiters in `IPA` (remove `.strip("/[] ")` and hardcoded `/` template wrappers), and add a guarded exact-case cross-POS IPA fallback for homophonous pairs (`ihr|det|`, `Mars|noun|m`).

#### F24 (`a, b, c, d, f`): `wiktionary.py` code & helper hygiene
- **Vote:** 3/3 Confirmed on sub-items `(a)`, `(b)`, `(c)`, `(d)`, `(f)` (sub-item `(e)` Dismissed 0/3)
  - **(a) `High` (`REQ-ROOT-02`):** `is_modern_standalone_word()` (`wiktionary.py:958-960`) falls back to case-insensitive `self.lookup()`, returning `True` for lowercase `haus`, `kind`, `wasser`, `buch`, `schule`, `stadt`, `tag`, `welt` (8/8). **Fix:** Default to exact-case `lookup_exact()` only.
  - **(b) `Medium` (`REQ-CODE-01`):** `_extract_glosses()` (`wiktionary.py:304-334`) only skips `_ARCHAIC_TAGS`, allowing `slang`/`uncommon` senses to take `glosses[0]` on `#1363 drauf` (`"high"`) and `#2744 erfassen`. **Fix:** Sort/deprioritize `slang`/`vulgar`/`uncommon`/non-Germany regional senses behind clean senses; add `ellipsis of` to `_META_GLOSS_RE`.
  - **(c) `Low` (`REQ-CODE-01`):** `build_index()` (`wiktionary.py:719`) ignores `raw_tags` (**19** Kaikki entries carry bad qualifiers exclusively in `raw_tags`). **Fix:** Inspect normalized cues in `raw_tags` alongside `tags`.
  - **(d) `Low` (`REQ-CODE-01`):** `_LEMMA_HEAD_TEMPLATES` (`wiktionary.py:102-117`) lists **7** zero-occurrence template names (`de-conj`, `de-det`, `de-intj`, `de-num`, `de-part`, `de-prep`, `de-pron`) and omits `de-prop` (162) and `de-adjective` (48). **Fix:** Sync with actual Kaikki German templates.
  - **(f) `High` for `alle` / `Low` for comment (`REQ-VOC-07`, `REQ-CODE-01`):** `_detect_inflection_only()` drops `alle` (`det`/`pron`, tagged `determiner form`/`pronoun form`), leaving colloquial `#0074 alle|adj|` (`"finished, gone"`) to hijack top-100 `"all, everyone"`, and line 755's comment (`"or are short common words"`) is unimplemented. **Fix:** Remove stale comment and coordinate with `vocab.py` (Ticket #8) to fold `alle -> all` or retain determiner/pronoun `alle`.

---

## 4. Dismissed Items (0/3 Unanimous — Explicitly Excluded from Remediation)

1. **`F04` 7 all-senses-uncountable nouns (`Stress`, `Zucker`, `Kapital`, `Applaus`, `Pech`, `Verstand`, `Globalisierung`):** 0/3 Confirmed. All active Wiktionary senses are `(usually) uncountable`; teaching learners `uncountable` is pedagogically superior to `pl. die Stresse` / `die Verstande`.
2. **`F04` `#3934 Konsum` ("consumption") & `#4470 Futter` ("animal feed"):** 0/3 Confirmed. Dominant senses are genuinely uncountable (countable siblings are unrelated homographs "GDR convenience store" and "coat lining").
3. **`F08` `#3302 das Regime`:** 0/3 Confirmed. Standard neutral news/political headword permissible under `REQ-VOC-09`; Wiktionary over-tags its primary sense `derogatory`.
4. **`F19` 5 mixed `-ns` nouns (`#0301 Name`, `#1092 Glaube`, `#1568 Gedanke`, `#2730 Wille`, `#3799 Funke`):** 0/3 Confirmed. Per Duden/DaF pedagogy, these 5 ARE the `-ns` subclass of N-Deklination (taking `-n` in accusative/dative singular) — **keep `N-Dekl.`**.
5. **`F24(e)` `_extract_verb_morph` `elif` on merged person tags (`wiktionary.py:547-559`):** 0/3 Confirmed. Verified **0** live non-skipped indicative present forms in `kaikki-german.jsonl.gz` carry merged person tags (all 10 carry `subordinate-clause` or `imperative` and are already skipped at line 521).

---

## 5. Deterministic Script Verification Log (`REQ-AUD-05`)

All 3 independent verifiers audited `audit_wiktionary.py` (`C01`–`C14`) and converged on identical precision refinements, all of which have been incorporated into the committed script [`docs/audit/scripts/audit_wiktionary.py`](./scripts/audit_wiktionary.py):
- `C01`, `C03` (`.apkg`), `C06` (`.apkg`), `C07`, `C09`, `C10`, `C11`, `C13`: verified 100% exact on first pass; added DB-wide `C03` split (82 true vs 15 C02-false) and DB-wide `C06` preterite mismatch count (95) + live merged-person filter (0).
- `C02`: restricted to `n_uncount > 0` (excluding proper names `Berlin`/`Amerika`), split `false_pluralia_tantum` into 6 partial-sense + 1 dual-head (`Weihnachten`), and separated 7 valid all-senses-uncountable nouns.
- `C04`: fixed benign domain-label parenthetical exclusion, added `"Austrian"`/`"Swiss"`, matched exact `(word, pos, gender)` keys, excluded `pos == "name"` and sub-regional `sturm|adj`, and added `_NOUN_GENDER_EXP_RE` parenthetical-before-gender check (`Bund`, `Joghurt`, `E-Mail`, `Mail`).
- `C05`: fixed `match_wikt_entry`/`match_raw_kaikki` to match on `wikt_entry.pos` and `gloss[0]`, eliminating false positives on `Englisch` and `Enkel` and accurately surfacing `Viertel`/`Achtel` regional liter homographs.
- `C08`: exempted inclusive standard notes (`prescriptive standard`, `most of Germany`, `official standard`) and `"Germany"`-co-tagged sounds (`Kai`), eliminating 5–6 false positives and surfacing `Österreich`.
- `C12`: fixed Pass-2 bypass detector to catch `#2240 Furcht -> Fürchte` (7 -> 8) and excluded valid N-Dekl. nouns (`Bayer`, `Bauer`) from `-ern` genitive typo check (3 -> 1: `Teller`).

## 6. Cross-Ticket Handoff Notes
- **For Ticket #8 (`vocab.py` audit):** `Treffen` & `Weiche` multi-entry homograph selection (`vocab.py:710`), `alle` (`det`/`pron` -> `all` folding), `jungen` adjective-inflection hijack, `hängen`/`abhängen` strong/weak dedup, `kein` (`det` vs `pron`) POS assignment, and downstream confirmation of F06/F07/F08 vocabulary impacts.
- **For Ticket #10 (Card Source YAML prototype):** Structured YAML schema should support `definite_nom`, `definite_pl`, `reflexive_case` (`acc`/`dat`), full case-table schema for declinable `DET`/`PRON`, and delimiter-preserving `ipa` (`/.../` vs `[...]`).
