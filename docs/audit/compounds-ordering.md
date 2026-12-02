# Compound Decomposition, Root Filtering & Spaced DAG Ordering Audit (`compounds.py`, `order.py`, `plan_5000.json` & `.apkg`)

**Wayfinder Ticket:** [Audit compound decomposition, root filtering, and spaced DAG ordering](https://github.com/wblakecaldwell/anki-german-roots-first/issues/5)  
**Parent Map:** [v1.0 Release Readiness Audit & Remediation Spec](https://github.com/wblakecaldwell/anki-german-roots-first/issues/1)  
**Requirements Audited:** `REQ-ROOT-01`..`REQ-ROOT-12`, `REQ-CODE-01` (plus downstream/adjacent `REQ-CARD-09`, `REQ-CARD-12`, `REQ-CARD-13`, `REQ-CARD-14`, `REQ-AUD-07`, `REQ-VOC-01`, `REQ-VOC-04`, `REQ-VOC-08`, `REQ-VOC-09`, `REQ-SRC-02`, `REQ-SRC-06`)  
**Artifacts Audited:** `src/anki_german/compounds.py` (563 lines), `src/anki_german/order.py` (520 lines), and interactions with `wiktionary.py`, `vocab.py`, `export_apkg.py`, `verify.py`, `cli.py`; `data/plan_5000.json` (5,157 items: 4,754 `core`, 246 `pulled_forward`, 157 `added_missing`), `data/lexicon_5000.json` (5,000 Core Entries), `data/wiktionary_v2.db`, `data/kaikki-german.jsonl.gz`, `data/leipzig/` (1M mixed 2011 + 1M news 2024), and `data/german-5000-roots-first.apkg` (5,157 notes, 10,311 cards)  
**Deterministic Script:** [`docs/audit/scripts/audit_compounds_ordering.py`](./scripts/audit_compounds_ordering.py) (independently verified and refined across all 18 checks `C01`–`C18` by 3 isolated agents per `REQ-AUD-05`)

---

## 1. Methodology & Audit Protocol (`REQ-AUD-01`..`REQ-AUD-06`)

1. **Blind Independent Discovery (3 isolated agents, zero access to `known-issues.md`):** Three independent discovery agents audited `compounds.py`, `order.py`, `plan_5000.json`, `lexicon_5000.json`, `wiktionary_v2.db`, `kaikki-german.jsonl.gz`, `leipzig/`, and `german-5000-roots-first.apkg` in isolated contexts. All five prior hypotheses in `known-issues.md` §3 (`H3.1`–`H3.5`) were independently rediscovered blindly by **3/3** agents, alongside 16 additional defect classes (including **79** mid/late-deck Lead Time violations beyond ADR 0002's 5 A1-clamped roots, a **depth-4 chain** triggered by `REQ-ROOT-05`, **150** missed `surf` / **12** `com+`/`ety` compounds, `_BOUND_PREFIXES` turning `Auto` into `Auto-`, and `548/548` mismatched `PrerequisiteFor` labels).
2. **Deterministic Audit Script & 3-Agent Verification (`REQ-AUD-05`):** A strictly read-only deterministic script (`docs/audit/scripts/audit_compounds_ordering.py`) quantified every defect across all 18 checks (`C01`–`C18`). Three **fresh** isolated Script-Verifier & Adjudicator agents independently audited every check against primary files, caught precision bugs (`C07` 12 false-positive morph rewrites + `polnisch` false negative; `C08` `ähnlich` numeral misclassification; `C09` `weg` false positive; `C03` missing `surf` sub-root `Gier`; `C05/C06` Pass-2 over-discounting of unambiguous plurals `Güter`/`Tritte`; `C10` `Bewegung` `+suf` & `com+`/`ety` overlap; `C14` `27` displayed vs `29` all-dependents reconciliation), and verified the refined v3 script counts.
3. **3-Agent Consensus Diagnosis Adjudication (`REQ-AUD-01`..`REQ-AUD-04`):** The same 3 fresh isolated adjudicators cast independent `CONFIRM`/`DISMISS` votes on all 5 prior hypotheses (`H3.1`–`H3.5`), all 21 defect items (`F01`–`F21`), and individual `EXCLUDE`/`KEEP`/`FIX` votes on 18 borderline Added Roots (`R01`–`R18`) and 8 borderline Pulled-Forward Core Roots (`P01`–`P08`).

### Consensus Tally Summary
- **Confirmed (3/3 unanimous): 21 defect items (`F01`–`F21`)** — enter the v1.0 Remediation Spec, including:
  - **42 / 157** current Added Roots unanimously removed or moved to Core (**40** excluded as `> 15,000`, case-inflated, archaic/derogatory/regional/bound-only, or semantically drifted + **2** moved to Core Entries: `bedingt`, `gerecht`)
  - **3 / 157** current Added Roots unanimously kept with mandatory sense/homograph fixes (`umstellen|verb|insep -> sep`, `abhängen|verb|sep` `"to take down" -> "to depend on"`, `Schirm` gloss expanded to `"umbrella; screen, shield"`)
  - **8 / 8** borderline Pulled-Forward Core Root edges unanimously excluded (`P01`–`P08`, Story-only)
- **Contested (2/3): 2 individual root decisions** escalated to the maintainer in [Triage Contested (2/3) findings and sign off on the v1.0 Remediation Spec](https://github.com/wblakecaldwell/anki-german-roots-first/issues/12) (`REQ-AUD-03`):
  1. **`R06` (`Tritt|noun|m` -> `Rücktritt`)**: 2/3 KEEP vs 1/3 EXCLUDE
  2. **`R16` (`fernsehen|verb|sep` -> `Fernseher`)**: 0/3 EXCLUDE (unanimous valuable Goethe A1 verb), 2/3 FIX (promote into Core via `REQ-VOC-06`) vs 1/3 KEEP via separable-verb carve-out (policy tension with strict single-token `<= 15,000` rank `20,151`)
- **Dismissed (0/3 unanimous non-defects / remediation exclusions): 6 explicit exclusions** recorded in §5 so remediation does not over-correct valid German or invert learner order.

---

## 2. Prior Hypotheses Verdict (`known-issues.md` §3, `REQ-AUD-06`)

| Hypothesis | Blind Discovery | Final 3/3 Verdict | Verified Scope vs. Prior Claim |
| --- | --- | --- | --- |
| **H3.1** Case-blind `wordfreq` + blind homograph picking synthesize bogus Added Roots (`Schied`, `Stieg`, `schränken`, `umstellen\|insep`, `artig`, `Band\|m` for `Bandbreite`) | 3/3 blind | **CONFIRMED (3/3) — expanded scope** | All 6 cited examples confirmed (`Band\|noun\|m` is a Core Entry homograph pick rather than an Added Root, still confirmed buggy). Full verified scope: **23** Added Roots fail fixed case-preserving folded rank `<= 15,000` (excl. `bedingt`/`gerecht`), **3** fail hard per-sense bad tags (`Weib`, `vorder`, `Achtel`), **1** literary-only (`Gemüt`), **2** wrong verb homographs (`umstellen\|insep`, `abhängen` `"to take down"`), and **15+** semantically drifted. |
| **H3.2** Wrong lookup order hijacks real roots (`Betrüger -> betragen`, `Dichter -> dicht`, `Zeitalter -> alt`) | 3/3 blind | **CONFIRMED (3/3) — expanded 3 -> 5 hijacks** | All 3 cited hijacks confirmed, PLUS **2** newly discovered hijacks: **`vereinen`** (`einen -> ein\|article\|`) and **`polnisch`** (`Polen -> Pole\|noun\|m`). (`überraschen -> rasch` and 15 participial/agent-noun/variant rewrites are NOT lookup-order hijacks.) |
| **H3.3** Directional prefix `ein-` ("in, into") misresolved to `ein` ("a, an") on 28+ cards | 3/3 blind | **CONFIRMED (3/3) — exact count 28 + 6** | Exact total: **34** cards link to `ein\|article\|` (`"a, an"`): **28** directional `ein-` prefixes (`Eindruck`, `Einfluss`, `Einwohner`, `einkaufen`, `einrichten`, etc.) + **6** numeral/identity `ein` (`einfach`, `einsam`, `einstimmig`, `vereinbaren`, `vereinen`, `ähnlich`). |
| **H3.4** 5 recursive ordering inversions on `added_missing` roots (+ 61 missing `PartsHTML`) | 3/3 blind | **CONFIRMED (3/3) — expanded scope** | Exact match on all **5** inversions (`enttäuschen` -2,957, `auseinandersetzen` -486, `beleuchten` -319, `voraussetzen` -178, `entschädigen` -34) and **61** `_PREREQ_TEMPLATES` Added Roots (**67** incl. `surf`-only, **68** incl. `ety`-only; **0/157** have `PartsHTML`). Also found **1** short Lead Time (`abhängen` after `hängen`, gap `69`), **4** missing sub-roots (`staunen`, `zögern`, `wirr`, plus `Gier` via `surf`), and an immediate **depth-4 chain** (`Unabhängigkeit`) violating `REQ-ROOT-06` once enabled. |
| **H3.5** Raw Wiktionary syntax & formatting issues (7 raw leaks, 138 blank glosses, `PrerequisiteFor` off by 200–3,498 on 29 notes, drifted `gemein` / `Mahl`) | 3/3 blind | **CONFIRMED (3/3) — exact counts refined** | **8** raw/structural syntax leaks (**4** raw `lang:` prefixes `grc:δῆμος`/`la:redūcō`/`fr:organiser`/`la:accepto` + **4** structural `heit`/`be- -en`/`Bericht erstatten`/`Spiel/spielen`) PLUS **17** unprefixed `langN != "de"` Latin/French/English leaks (`25` total). **138** blank gloss cells across **138** cards (exact). **`PrerequisiteFor` is mismatched on ALL 548 / 548 displayed numbered labels across ALL 403 notes** (`27` notes off `>= 200` on displayed `<= 3` labels / `29` notes off `>= 200` across all dependents incl. `+N more`, max error `3,498` on `walten -> verwalten`). Drifted `gemein` (`#4351 -> #273`) and fossil `Mahl` (`Mahlzeit`) both confirmed, plus `Wirt -> Landwirt`, `Weile -> langweilig`, `Urkunde -> Kunde`, and `P01`–`P08`. |

---

## 3. Confirmed Defects & Remediation Spec (`F01`–`F21`, 3/3 Unanimous)

### 3A. Spaced DAG Ordering, Lead Time, A1 Floor, Recursive Added Roots & Depth Caps

#### F01: 84 / 403 Promoted & Added Roots Violate Strict Lead Time `>= 80` (`87 / 403` in `02 Production`) + Latent A1 Floor Breach Risk
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-ROOT-07`, `REQ-ROOT-08`, `REQ-ROOT-09`, `REQ-ROOT-10` (ADR 0002)
- **Root Cause (`order.py:346-380`):**
  1. **A1-floor clamp without shifting early compounds (`order.py:356`):** `target = max(float(a1_floor), u_eff - float(lead_gap))` pins roots at `eff_rank = 100.0` while leaving compounds at `freq_rank <= 180` unshifted.
  2. **Rank-space subtraction instead of emitted queue-position enforcement (`order.py:351-379`):** Subtracting `80` in raw `freq_rank` coordinates fails whenever intervening core words in `(u_eff - 80, u_eff)` were already pulled earlier for prior compounds, shrinking actual queue distance `pos[u] - pos[pk]` to `74–79` cards anywhere in the deck.
  3. **Latent A1 Floor breach (`order.py:356, 362-365`):** Current `#0001`–`#0100` has `0` non-core cards only by coincidence because all 100 top-100 words have `in_deg == 0` (except `#90 einfach -> #4 ein`). If any `rank <= 100` word ever depends on a `rank > 100` root `pk`, holding back the `rank <= 100` word (`rem_deg > 0`) opens a slot in `#1..#100`, allowing clamped `eff_rank[pk] = 100.0` to pop into `#0100` with `Lead Time = 1`.
  4. **`02 Production` subdeck compression:** `3` items with `MakeProd=False` (`doch|particle|`, `na|intj|`, `oh|intj|`) omit Production cards (`5,154` vs `5,157`), squeezing `3` additional `gap = 80` roots down to `79` in `02 Production`.
- **Verified Impact (`C01`, `C02`):**
  - **`84 / 403`** promoted/added roots violate `Lead Time < 80` in `plan_5000.json` / `01 Recognition` (`42` `pulled_forward`, `42` `added_missing`; histogram `{47:1, 57:1, 63:1, 71:1, 74:1, 75:3, 76:8, 77:14, 78:31, 79:23}`):
    - **5 Early A1-clamped violations (`eff_rank <= 100.0`):** `Natur` (`#104 -> natürlich #151`, **LT=47**), `wirken` (`#103 -> wirklich #160`, **LT=57**), `recht` (`#101 -> richtig #164`, **LT=63**), `mögen` (`#102 -> möglich #173`, **LT=71**), `eigen` (`#105 -> eigentlich #182`, **LT=77**).
    - **79 Mid/late-deck rank-space drift violations (LT `74–79` across `#0804`–`#5077`):** worst include `Taste` (`#4333 -> Tastatur #4407`, LT=74), `stürmen` (`#3198 -> Stürmer #3273`, LT=75), `strafen` (`#4327 -> bestrafen #4402`, LT=75), `Biologie` (`#5077 -> biologisch #5152`, LT=75).
  - **`87 / 403`** violate `Lead Time < 80` in `02 Production` `cards.due` (`+3` extra: `währen`, `Wirt`, `Stich` compressed `80 -> 79` by `na #3594` and `oh #3921`).
- **Remediation Spec:** Replace rank-space heuristic emission in `order.py:346-380` with a **position-enforced two-heap cooldown scheduler**:
  1. **Hard A1 Floor lock:** For `next_pos <= a1_floor` (`1..100`), ONLY pure `origin == "core"` nodes with `in_deg == 0` are eligible to pop. Promoted (`pulled_forward`) and `added_missing` roots have `min_emit_pos[k] >= a1_floor + 1` (`101`).
  2. **Backward deadline seeding with floor-aware forward lift:** Seed `eff_rank` in reverse topological order using `u_min = max(u_eff, a1_floor + 1 + lead_gap * has_promoted_prereq_depth)` so roots needed by early compounds land right at `#0101+` and their dependents naturally target `#0181+`.
  3. **Exact queue-position cooldown gate during emission:** Maintain a `ready` min-heap (keyed by `(eff_rank[k], orig_rank, k)`) and a `cooldown` min-heap (keyed by `(min_emit_pos[k], k)`). When node `u` is emitted at `pos = len(ordered) + 1`, for every dependent `v` of `u`: if `u` is `pulled_forward` or `added_missing`, set `min_emit_pos[v] = max(min_emit_pos[v], pos + lead_gap)` (and if `v` also requires `02 Production` parity `>= 80`, add `1` for every non-`make_prod` card emitted between `pos` and release, or track `prod_pos` alongside `recog_pos`!). Only move `v` from `cooldown` into `ready` once `rem_deg[v] == 0` AND `next_pos >= min_emit_pos[v]` (and `next_prod_pos >= min_prod_pos[v]` if `v.make_prod`).
  4. Assert `0` A1 Floor violations and `0` Lead Time `< 80` violations in both `order.py:verify_order_invariants()` and `verify.py`.

#### F02: Zero Recursive Decomposition & Scheduling of Added Roots (`68 / 157` Unanalyzed -> `5` Topological Inversions)
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-ROOT-05`, `REQ-ROOT-01`
- **Root Cause (`order.py:220-257`):** Step 1 explicitly declines to analyze synthesized `added_missing` roots and inserts a hardcoded stub `WordAnalysis(..., kind="simple", lexical_parts=[], bound_affixes=[])`.
- **Verified Impact (`C03`):**
  - **0 / 157** Added Roots have `PartsHTML` in the shipped `.apkg`.
  - **61 / 157** Added Roots are decomposable via `_PREREQ_TEMPLATES` (**67** incl. `6` `surf`-only: `hindern`, `aufführen`, `flüssig`, `gierig`, `vollziehen`, `verzweifeln`; **68** incl. `ety`-only `Achtel`).
  - **5 Direct Topological Inversions** (Added Root appears BEFORE its own modern root in the shipped deck):
    1. `enttäuschen|verb|insep` (`#1711`) appears **2,957 cards BEFORE** `täuschen|verb|insep` (`#4668`)
    2. `auseinandersetzen|verb|sep` (`#1827`) appears **486 cards BEFORE** `auseinander|adv|` (`#2313`)
    3. `beleuchten|verb|insep` (`#3989`) appears **319 cards BEFORE** `leuchten|verb|insep` (`#4308`)
    4. `voraussetzen|verb|sep` (`#1463`) appears **178 cards BEFORE** `voraus|adv|` (`#1641`)
    5. `entschädigen|verb|insep` (`#3999`) appears **34 cards BEFORE** `schädigen|verb|insep` (`#4033`, another Added Root!)
  - **1 Short Lead Time:** `abhängen|verb|sep` (`#1004`) sits only **69 cards** after `hängen|verb|insep` (`#935`).
  - **4 Missing Sub-Roots:** `erstaunen -> staunen` (fixed corr rank `#5,384`), `verzögern -> zögern` (`#5,149`), `gierig -> Gier` (`#7,910` via `surf`), and `verwirren -> wirr` (`#22,180`, excluded under `<= 15,000`).
- **Remediation Spec:** Run `analyze_entry()` iteratively in a fixed-point worklist loop over every newly added Promotable Root under the exact same Promotable Root filter (`<= 15,000` case-preserving folded rank, Bundesdeutsch, semantic transparency), cycle-breaking, depth caps (`F03`), and Lead Time `>= 80` scheduler (`F01`), populating `PartsHTML`, `prereq_keys`, and `needed_for` for Added Roots identically to Core Entries.

#### F03: Missing Deck-Wide Depth `<= 3` Cap & Broken Early-Ramp `#0101`–`#0300` Depth `<= 2` Cap
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-ROOT-06`, `REQ-CODE-01`
- **Root Cause (`order.py:276-310`):**
  1. **Zero deck-wide depth `<= 3` cap:** `order.py` never caps chain depth beyond `early_rank_cutoff = 300`.
  2. **Checks raw `e.rank <= 300` instead of final queue position `#0101`–`#0300`:** Misses `13` pulled/added items landing inside `#0101`–`#0300` whose raw `freq_rank` is `> 300` or `None`.
  3. **Skips `pe.rank < e.rank` (`order.py:289-291`):** Fails to detect depth-3 chains inside `#0101`–`#0300` when a naturally-earlier prereq itself has depth 2.
- **Verified Impact (`C04`):** Current depth distribution `{0: 3571, 1: 1298, 2: 268, 3: 20}` stays `<= 3` ONLY because Added Roots are un-decomposed (`F02`). Enabling `REQ-ROOT-05` immediately creates a **depth-4 violation**: `Unabhängigkeit|noun|f -> Abhängigkeit|noun|f -> abhängig|adj| -> abhängen|verb|sep -> hängen|verb|insep` (depth `4` even after removing buggy `ab|adj|`).
- **Remediation Spec:** Enforce `depth <= 3` across the entire DAG after cycle breaking (trimming the deepest/lowest-ROI transitive edge first, e.g., trimming `abhängen -> hängen` or `Unabhängigkeit -> Abhängigkeit` with `Story` explanation), AND verify/enforce `depth <= 2` across all nodes landing in final emitted positions `#0101`–`#0300` without exempting `pe.rank < e.rank`.

---

### 3B. Case-Preserving Frequency Gating, Register/Bound Filtering & Semantic Transparency

#### F04: Case-Blind `wordfreq` Gate (`zipf_frequency(w.lower()) >= 3.0`) Admits Case-Inflated & `> 15,000` Added Roots
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-ROOT-02`, `REQ-ROOT-03`, `REQ-ROOT-04`
- **Root Cause (`compounds.py:455, 503`, `order.py:238`, `vocab.py:949-960`):**
  1. `compounds.py` discards `vocab.py`'s case-preserving folded Leipzig lemma table and gates roots on case-folded `wordfreq.zipf_frequency(w.lower(), "de") >= 3.0`.
  2. **Co-discovered `vocab.py:949-960` Pass-2 bug:** `vocab.py` subtracts `discount * leipzig_prob[low]` from the **entire** `folded_prob[tok]` instead of only from the ambiguous singular `leipzig_prob[tok]`, falsely wiping out unambiguous plural mass (`Güter`, `Tritte`) to `0.0`. Fixing Pass 2 to `max(0.0, p_exact - discount * p_low) + (p_folded - p_exact)` restores accurate folded ranks (`Gut` `#6,376`, `Tritt` `#13,024`) while cleanly rejecting sentence-initial ghosts (`Selbst` `None`, `Sucht` `#25,480`, `Stieg` `#37,653`, `Wuchs` `#35,208`, `Schied` `None`, `fechten` `#15,001`).
- **Verified Impact (`C05`):** **`23` Added Roots** (excluding `bedingt`/`gerecht`, see `F17`) fail `fixed_corr_rank <= 15,000` (`21` fail even undiscounted `raw_rank <= 15,000`), and **`12`** are case-inflated `>= 5x` on folded probability (`Schied` `"asp (fish)"`, `Stieg` `"footpath"`, `Wuchs`, `werken`, `Lade`, `Selbst`, `Sucht`, `Trank`, etc.). (Note: `währen` at `#5,078` has ~26–34% contribution from `gewährt`, so it stays `<= 15k` and is excluded under `F06` semantic drift rather than `F04`; `missen` is inflection-inflated by `misst` from `messen` and excluded under `F05`/`F06`.)
- **Remediation Spec:** Fix `vocab.py:949-960` Pass-2 discount to apply strictly to `p_exact`, export the full case-preserving folded-lemma rank table (`rank_by_exact_lemma`, `1..N`) from `vocab.py` into `analyze_lexicon()` (`compounds.py`), and strictly enforce `folded_lemma_rank <= 15,000` (`REQ-ROOT-03`) for every Added Root.

#### F05: Non-Bundesdeutsch, Archaic/Derogatory, Bound-Only & Kaikki Headword-Qualifier Filtering Bugs
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-ROOT-03`, `REQ-ROOT-04`, `REQ-VOC-04`, `REQ-VOC-08`
- **Root Cause (`wiktionary.py:718-726`, `vocab.py:643-662`):**
  1. **`all_sense_tags` intersection bug:** Computing the intersection across senses allows `Weib` (Sense 1 `derogatory` `"woman, broad"`, Sense 2 `archaic` `"woman, wife"`) to pass with `all_sense_tags = ["neuter", "strong"]`.
  2. **Missing disqualifier tags:** `_BAD_ALL_SENSE_TAGS` omits `no-predicative-form` (admitting bound attributive-only `vorder`, `0` standalone Leipzig hits) and `literary` (`Gemüt`).
  3. **Kaikki headword-qualifier leakage (also #4 `H1.4`):** Alternate-gender/genitive headword qualifiers leak into every sense's tags, rejecting Bundesdeutsch `Herz` (`rare`), `Automat` (`uncommon` neuter variant -> marked `archaic_or_bound` on `automatisch`), and standard `Achtel` (`"eighth"`, `Switzerland`/`regional` masculine variant) — causing `Achtelfinale` to select the Austrian/Bavarian wine-measure homograph **`das Achtel` = `"one-eighth liter"`** (`raw #23,320`)!
- **Verified Impact (`C06`):** `3` Added Roots fail hard per-sense disqualifiers (`Weib` `archaic/derogatory`, `vorder` `no-predicative-form`, `Achtel` `Austria/Bavaria/Southern-Germany/regional`), `1` fails all-senses `literary` (`Gemüt`), and `Herz`/`Automat` are falsely rejected as `archaic_or_bound`.
- **Remediation Spec:** Fix Kaikki headword-qualifier leakage in `wiktionary.py` (per Ticket #4 `H1.4`), replace the `all_sense_tags` intersection check with a per-sense check rejecting any entry where **every** non-`form_of` sense carries a hard disqualifier tag (`archaic`, `obsolete`, `dated`, `historical`, `derogatory`, `pejorative`, `vulgar`, `regional`, `dialectal`, `Austria`, `Switzerland`, `Bavaria`, `Southern-Germany`, `no-predicative-form`) or `literary`-only status for Added Roots.

#### F06: Semantically Drifted & Fossil Roots Admitted in Both Added Roots & Pulled-Forward Core Entries
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-ROOT-03`, `REQ-ROOT-04`
- **Root Cause (`compounds.py:77-105, 459-462`):** `_OPAQUE_FOSSIL_ROOTS` is ONLY checked when `is_suffix_deriv` is True (`compounds.py:460`), letting `Mahl` (`Mahlzeit`), `Wirt` (`Landwirt`), `Weile` (`langweilig`), and `Kunde` (`Urkunde`) slip through; and no semantic-transparency check exists for Added Roots or Pulled-Forward Core Roots.
- **Verified Impact (Complete 3-Agent Consensus Audit of All 157 Added Roots & 246 Pulled-Forward Core Roots):**
  - **42 / 157 Added Roots Unanimously Removed or Moved to Core (3/3):**

| # | Pos | Canonical Key | Zipf | Raw / Fixed-Corr Rank | Dependent(s) | 3/3 Consensus Action & Reason |
| ---: | ---: | --- | ---: | ---: | --- | --- |
| 1 | `#0424` | `Glied\|noun\|n` | 3.54 | `8,673 / 8,595` | `Mitglied` | **EXCLUDE (3/3)** — semantic drift / anatomical sense (`R01`) |
| 2 | `#0559` | `Anstalt\|noun\|f` | 3.93 | `7,502 / 7,437` | `veranstalten` | **EXCLUDE (3/3)** — semantic drift (`"institution/asylum"`) |
| 3 | `#0735` | `bedingt\|adj\|` | 4.30 | *(filtered)* | `unbedingt` | **MOVE TO CORE (3/3)** — `vocab.py` participial contradiction (`F17`) |
| 4 | `#0922` | `walten\|verb\|insep` | 3.40 | `16,346 / 16,213` | `verwalten` | **EXCLUDE (3/3)** — `> 15,000` + elevated/archaic |
| 5 | `#1179` | `Gunst\|noun\|f` | 3.62 | `8,231 / 8,160` | `günstig` | **EXCLUDE (3/3)** — formal/drifted vs `"cheap"` (`R10`) |
| 6 | `#1577` | `Geleit\|noun\|n` | 3.09 | `21,376 / 21,196` | `begleiten` | **EXCLUDE (3/3)** — `> 15,000` + dated/formal |
| 7 | `#1720` | `artig\|adj\|` | 3.40 | `15,735 / 15,605` | `großartig` | **EXCLUDE (3/3)** — `> 15,000` + semantic drift (`"well-behaved"`) |
| 8 | `#1929` | `vorder\|adj\|` | 3.32 | `4,804 / 4,757` | `Vordergrund` | **EXCLUDE (3/3)** — bound attributive-only (`no-predicative-form`) |
| 9 | `#1963` | `Fang\|noun\|m` | 4.02 | `9,389 / 9,335` | `Umfang` | **EXCLUDE (3/3)** — semantic drift (`"catch"` vs `"scope"`, `R02`) |
| 10 | `#2164` | `Leiden\|noun\|n` | 4.68 | `5,174 / 6,770` | `Leidenschaft` | **EXCLUDE (3/3)** — learned Latin calque drift; `leiden` is Core (`R07`) |
| 11 | `#2167` | `Schied\|noun\|m` | 3.51 | `None / None` | `Abschied` | **EXCLUDE (3/3)** — case-inflated (`schied`), `"asp (fish)"`! |
| 12 | `#2232` | `ledig\|adj\|` | 3.23 | `17,431 / 17,281` | `erledigen` | **EXCLUDE (3/3)** — `> 15,000` + semantic drift (`"unmarried"`) |
| 13 | `#2311` | `weben\|verb\|insep` | 3.02 | `16,905 / 16,759` | `Weber` | **EXCLUDE (3/3)** — `> 15,000` (`Weber` surname-inflated) |
| 14 | `#2391` | `gerecht\|adj\|` | 4.37 | *(filtered)* | `Gerechtigkeit` | **MOVE TO CORE (3/3)** — `vocab.py` participial contradiction (`F17`) |
| 15 | `#2421` | `missen\|verb\|insep` | 3.37 | `11,421 / 11,315` | `vermissen` | **EXCLUDE (3/3)** — idiom-bound/rare + `misst`-inflated (`R12`) |
| 16 | `#2564` | `Wuchs\|noun\|m` | 4.10 | `18,645 / 35,208` | `Nachwuchs` | **EXCLUDE (3/3)** — `> 15,000` + case-inflated (`wuchs`) |
| 17 | `#2574` | `werken\|verb\|insep` | 4.27 | `45,279 / 44,660` | `Werkstatt` | **EXCLUDE (3/3)** — `> 15,000` + case-inflated (`Werken`) + dated |
| 18 | `#2682` | `Gemüt\|noun\|n` | 3.37 | `6,289 / 6,227` | `gemütlich` | **EXCLUDE (3/3)** — all senses `literary` + semantic drift (`F05`) |
| 19 | `#2876` | `winden\|verb\|insep` | 3.33 | `13,815 / 13,714` | `überwinden` | **EXCLUDE (3/3)** — semantic drift (`"to twist"` vs `"overcome"`) |
| 20 | `#3058` | `auffassen\|verb\|sep` | 3.07 | `23,388 / 23,187` | `Auffassung` | **EXCLUDE (3/3)** — `> 15,000` |
| 21 | `#3065` | `schränken\|verb\|insep` | 3.17 | `20,868 / 20,692` | `beschränken` | **EXCLUDE (3/3)** — `> 15,000` + archaic/drifted (`"put crosswise"`) |
| 22 | `#3182` | `Weib\|noun\|n` | 3.96 | `13,370 / 13,268` | `weiblich`, `Weibchen` | **EXCLUDE (3/3)** — all senses `archaic` or `derogatory` (`F05`) |
| 23 | `#3277` | `Pol\|noun\|m` | 4.11 | `22,094 / 21,901` | `polen` | **EXCLUDE (3/3)** — `> 15,000` (pulled by bogus Core `polen`) |
| 24 | `#3435` | `Trank\|noun\|m` | 3.71 | `16,916 / 18,075` | `Getränk` | **EXCLUDE (3/3)** — `> 15,000` + case-inflated (`trank`) + archaic |
| 25 | `#3563` | `edel\|adj\|` | 3.65 | `5,655 / 5,601` | `Adler` | **EXCLUDE (3/3)** — semantically opaque (`"noble"` -> `"eagle"`) |
| 26 | `#3566` | `Stieg\|noun\|m` | 4.45 | `32,789 / 37,653` | `Abstieg` | **EXCLUDE (3/3)** — `> 15,000` + case-inflated (`stieg`) + drift |
| 27 | `#3579` | `Nachtrag\|noun\|m` | 3.69 | `18,224 / 18,071` | `nachträglich` | **EXCLUDE (3/3)** — `> 15,000` |
| 28 | `#3584` | `währen\|verb\|insep` | 3.09 | `5,125 / 5,078` | `Währung` | **EXCLUDE (3/3)** — archaic/elevated + semantic drift (`"currency"`) |
| 29 | `#3674` | `Sucht\|noun\|f` | 5.03 | `6,243 / 25,480` | `Sehnsucht` | **EXCLUDE (3/3)** — fixed corr `> 15,000` + semantic drift (`R04`) |
| 30 | `#3745` | `wüst\|adj\|` | 3.22 | `14,887 / 14,770` | `Wüste` | **EXCLUDE (3/3)** — razor-edge + drifted (`"messy/chaotic"`, `R15`) |
| 31 | `#3752` | `zeitig\|adj\|` | 3.25 | `20,418 / 20,243` | `vorzeitig` | **EXCLUDE (3/3)** — `> 15,000` + dated/regional |
| 32 | `#3799` | `Funke\|noun\|m` | 3.57 | `6,232 / 6,170` | `Funk` | **EXCLUDE (3/3)** — opaque spark-gap history (`R09`) |
| 33 | `#3959` | `Gut\|noun\|n` | 6.09 | `1,700 / 6,376` | `Gutschein` | **EXCLUDE (3/3)** — wrong sense (`Gutschein` from `gut`, `R05`) |
| 34 | `#4138` | `vergewaltigen\|verb\|insep` | 3.56 | `7,613 / 7,543` | `Vergewaltigung` | **EXCLUDE (3/3)** — PG risk (`REQ-CARD-05`); `Gewalt` is Core (`R17`) |
| 35 | `#4179` | `wischen\|verb\|insep` | 3.46 | `10,487 / 10,398` | `erwischen` | **EXCLUDE (3/3)** — semantic drift (`"to wipe"` vs `"to catch"`) |
| 36 | `#4463` | `Achtel\|noun\|n` | 3.00 | `23,320 / 23,117` | `Achtelfinale` | **EXCLUDE (3/3)** — `> 15,000` + Austrian/Bavarian `"1/8 liter wine"` |
| 37 | `#4529` | `Mahl\|noun\|n` | 3.31 | `14,833 / 14,712` | `Mahlzeit` | **EXCLUDE (3/3)** — in `_OPAQUE_FOSSIL_ROOTS`, leaked on compound |
| 38 | `#4532` | `Selbst\|noun\|n` | 5.90 | `1,269 / None` | `Selbstbewusstsein` | **EXCLUDE (3/3)** — `100%` case-inflated; `selbst` is Core |
| 39 | `#4702` | `fechten\|verb\|insep` | 3.18 | `15,121 / 15,001` | `Gefecht` | **EXCLUDE (3/3)** — `> 15,000` + drifted (`"to fence"`, `R14`) |
| 40 | `#4782` | `Sekretär\|noun\|m` | 3.68 | `16,532 / 16,396` | `Generalsekretär` | **EXCLUDE (3/3)** — `> 15,000` |
| 41 | `#4926` | `Brauer\|noun\|m` | 3.35 | `16,529 / 16,394` | `Brauerei` | **EXCLUDE (3/3)** — `> 15,000` |
| 42 | `#5049` | `Lade\|noun\|f` | 3.85 | `27,072 / 31,508` | `Schublade` | **EXCLUDE (3/3)** — `> 15,000` + case-inflated (`lade`) + dated |

  - **3 / 157 Added Roots Unanimously Kept with Mandatory Fix (3/3):**
    1. `umstellen|verb|insep` (`#3452`) -> **FIX to `umstellen|verb|sep`** (`"to rearrange/switch over"` for `Umstellung`, `F08`).
    2. `abhängen|verb|sep` (`#1004`) -> **FIX sense** from `"to take down"` to `"to depend on"` for `abhängig` (`R18`, `F08`, `vocab.py:703-713`).
    3. `Schirm|noun|m` (`#2851`) -> **FIX gloss** from `"umbrella, peak"` to `"umbrella; screen, shield"` for `Bildschirm` (`R08`).
  - **8 / 8 Borderline Pulled-Forward Core Root Edges Unanimously Excluded (3/3, Story-only):**
    - `P01` `gemein -> gemeinsam/Gemeinde/allgemein/Gemeinschaft` (pulled `#4351 -> #273`)
    - `P02` `Hang -> Zusammenhang` (pulled `#4190 -> #799`)
    - `P03` `Schrank -> einschränken` (keep transparent `Schrank -> Kühlschrank`)
    - `P04` `zügig -> großzügig` (pulled `#4608 -> #3669`)
    - `P05` `manch -> Menge` (pulled `#2313 -> #498`)
    - `P06` `nötigen -> benötigen` (pulled `#3212 -> #1348`)
    - `P07` `fügen -> verfügen` (pulled `#3823 -> #334`; keep transparent `fügen -> hinzufügen`)
    - `P08` `scheiden -> entscheiden/unterscheiden` (pulled `#3493 -> #339`; keep transparent `scheiden -> Scheidung`)
    - Plus fossil-list bypasses: `Wirt -> Landwirt`, `Weile -> langweilig`, `Kunde -> Urkunde`, and drifted ahead links `Zeug -> zeugen`, `Schild -> schildern`.
- **Remediation Spec:** Apply `_OPAQUE_FOSSIL_ROOTS` unconditionally (both compounds and derivations), add an audited pair-level semantic-opacity exclusion table `(root_lemma, dependent_lemma)` for all 3/3 excluded edges above (converting them to `skipped_opaque` with `Story & Etymology`), and freeze the final schedule into `deck/order.yaml` (`REQ-ROOT-11`).

#### F17: `vocab.py` vs. `compounds.py` Participial-Adjective Contradiction (`bedingt`, `gerecht`)
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-VOC-01`, `REQ-ROOT-02`, `REQ-CODE-01`
- **Root Cause (`vocab.py:862-877` vs. `compounds.py:381`):** `vocab.py` deletes `bedingt` (`bedingen`) and `gerecht` (Wiktionary `form_of` of archaic `rechen`!) from the 5,000 Core Entries via its participial-adjective filter; `compounds.py` bypasses that filter and re-adds both as `added_missing`.
- **Verified Impact (`C05`):** Exactly **2** Added Roots (`#0735 bedingt|adj|`, `#2391 gerecht|adj|`).
- **Remediation Spec:** Add `bedingt` and `gerecht` to `_TRUE_PARTICIPIAL_ADJS` in `vocab.py` (so they enter Core Entries naturally) and unify standalone-lemma eligibility across `vocab.py` and `compounds.py`.

---

### 3C. Wiktionary Etymology Parsing, Lookup Order, Homographs & Prefixes

#### F07: Wrong Lookup Order in `_resolve_part_in_lexicon()` Hijacks 5 Real Roots
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-ROOT-01`, `REQ-ROOT-02`
- **Root Cause (`compounds.py:345-358`):** `_normalize_adjectival_noun_part()` runs BEFORE exact-case lexicon lookup (`line 346`), and `wiki.resolve_form_of()` runs BEFORE checking whether `norm_part` is already a modern standalone Wiktionary lemma (`line 354`).
- **Verified Impact (`C07`, refined after removing 15 legitimate morph rewrites):** **5** genuine lookup-order hijacks:
  1. `Betrüger|noun|m` (`#5041`): `betrügen` (`"to cheat"`) -> **`betragen|verb|insep`** (`"to amount to"`, via Konjunktiv II `form_of`)
  2. `Dichter|noun|m` (`#4175`): `dichten` (`"to compose poetry"`) -> **`dicht|adj|`** (`"dense, tight"`)
  3. `vereinen|verb|insep` (`#3236`): `einen` (`"to unite"`) -> **`ein|article|`** (`"a, an"`)
  4. `Zeitalter|noun|n` (`#4053`): `Alter` (`"age, era"`, already a Core Entry!) -> **`alt|adj|`** (`"old"`)
  5. `polnisch|adj|` (`#4622`): `Polen` (`"Poland"`) -> **`Pole|noun|m`** (`"Polish person"`)
- **Remediation Spec:** In `_resolve_part_in_lexicon()`: (1) check exact-case `lex_by_exact` FIRST; (2) run `_normalize_adjectival_noun_part()` ONLY if `part` has no non-adjectival noun entry; (3) call `resolve_form_of()` ONLY if `norm_part` is NOT already a modern standalone Wiktionary lemma/proper name (or restrict `form_of` to legitimate participial/agent-noun/plural/variant tags).

#### F08: Homograph Blindness (POS, Separability, Gender, Sense) in Root Resolution & `vocab.py:703-713`
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-ROOT-02`, `REQ-ROOT-04`
- **Root Cause (`compounds.py:204, 351, 381-383`, `vocab.py:703-713, 728-732`):** `_clean_template_arg()` strips `<pos:...>`, `<t:...>`, `<id:...>` modifiers; `_resolve_part_in_lexicon()` blindly picks `min(hits, key=rank)`; `_resolve_missing_wiki_entry()` blindly picks `sel[0]` (where `_DUAL_SEP_VERBS` sorts `insep` BEFORE `sep`); and `vocab.py:703-713` (`by_slot`) deduplicates same-`(pos, disambiguator)` entries by gloss count.
- **Verified Impact (`C08`):**
  - `Umstellung|noun|f` -> **`umstellen|verb|insep`** (`"to surround"`) instead of `umstellen|verb|sep` (`"to rearrange/switch over"`)
  - `abhängig|adj|` -> **`abhängen|verb|sep`** (`"to take down"`) instead of `"to depend on"` (`vocab.py:703-713`)
  - `Bandbreite|noun|f` -> **`Band|noun|m`** (`"book volume"`) instead of `Band|noun|n` (`"band, ribbon"`)
  - `achten|verb|insep` -> **`Acht|noun|f`** (`"the number eight"`, pulled forward 1,591 positions to `#1549`!)
  - `Alltag|noun|m` -> **`All|noun|n`** (`"the universe, cosmos"`, pulled forward 582 positions!)
  - `Urkunde|noun|f` -> **`Kunde|noun|m`** (`"customer"`, instead of archaic `die Kunde` `"knowledge"`)
  - `Achtelfinale|noun|n` -> **`Achtel|noun|n`** (`"one-eighth liter of wine"`, Austrian/Bavarian)
  - **`32` cards** link separable prefix `ab-` to **`ab|adj|`** (`"off, detached"`, upstream `vocab.py` POS priority bug)
- **Remediation Spec:** Preserve template `<pos:...>`, `<t:...>`, `<id:...>`, `posN`, `tN`, `glossN` metadata during extraction and match candidate POS, gender, separability, and gloss overlap rather than blind `min(rank)`/`sel[0]`. Fix `ab` POS in `vocab.py` (Ticket #6) and fix same-slot homograph disambiguation for `abhängen` (`vocab.py:703-713`).

#### F09: Separable Directional Prefix `ein-` ("in, into") Misresolved to `ein|article|` ("a, an")
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-ROOT-01`, `REQ-ROOT-02`, `REQ-CARD-12`
- **Root Cause (`compounds.py:222, 264, 290`):** Stripping `-` from prefix `ein-` matches `lex_by_exact["ein"] = ein|article|`.
- **Verified Impact (`C08`):** **`34` cards** total = **`28` directional `ein-`** (`Eindruck`, `Einfluss`, `Einwohner`, `einrichten`, `einführen`, `einsetzen`, `einstellen`, `einkaufen`, `einbrechen`, `einverstanden`, etc.) + **`6` numeral/identity `ein`** (`einfach`, `einsam`, `einstimmig`, `vereinbaren`, `vereinen`, `ähnlich`).
- **Remediation Spec:** Treat verbal/nominal prefix `ein-` (`item == "ein-"` or first slot of `prefix`/`pre`/`af` on verbs/deverbal nouns, excluding numeral `ein` `"one"`) as a bound directional prefix `ein-` with gloss `"in, into"` (never `ein|article|`).

#### F10: Cross-Ticket Interaction (`#4 F24b`) — `is_modern_standalone_word()` Case-Insensitive Fallback Corrupts 11 Prefixes
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-ROOT-02`, `REQ-CODE-01`
- **Root Cause (`wiktionary.py:956-968`, `compounds.py:224, 362-369`):** `is_modern_standalone_word(low)` falls back to case-insensitive `self.lookup()`, returning `True` for lowercase prefixes whenever a capitalized noun exists.
- **Verified Impact (`C09`):** **`11` compounds** corrupted: `Generalsekretär` (`general- -> General|noun|m` `"military officer"`), `Vizepräsident` (`vize- -> vize` blank gloss), `letztendlich` (`letzt- -> letzt` blank gloss), `haupt-` x5 (`Hauptstadt`, `hauptsächlich`, `Hauptbahnhof`, `Hauptsache`, `Hauptstraße`), and `grund-` x3 (`Grundschule`, `Grundgesetz`, `Grundsatz`).
- **Remediation Spec:** Fix `wiktionary.py:is_modern_standalone_word()` to use strictly exact-case `lookup_exact()` (per #4 `F24b`), and explicitly handle genuine noun-stem compounds like `Grund-` via exact noun matching without allowing `general-`/`vize-`/`letzt-`/`haupt-` case flips.

#### F11: `_BOUND_PREFIXES` Case-Insensitive Check Turns Capitalized Noun `Auto` Into Bound Affix `Auto-`
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-ROOT-01`, `REQ-ROOT-02`
- **Root Cause (`compounds.py:21-69, 296`):** `if item.lower() in _BOUND_PREFIXES and i == 0:` ignores letter case and includes standalone words (`auto`, `foto`, `super`, `in`).
- **Verified Impact (`C09`):** **`2` compounds** (`Autobahn|noun|f`, `Autofahrer|noun|m`) turn capitalized `Auto` into affix `Auto-` (`kind="derivation"`) instead of linking to Core Entry `Auto|noun|n` (`#250`).
- **Remediation Spec:** Only match `_BOUND_PREFIXES` on lowercase tokens (`item.islower()`) and never classify a capitalized standalone noun in `lex_by_exact` (`Auto`, `Foto`) as a bound prefix.

#### F12: Missing Wiktionary Etymology Templates (`com+`, `ety`/`etymon`, `surf`/`surface analysis`)
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-ROOT-01`
- **Root Cause (`compounds.py:107-120`):** `_PREREQ_TEMPLATES` omits `com+`/`af+`/`pre+`/`suf+`, Wiktionary's newer `ety`/`etymon` (`:af`/`:com`/`:pre`/`:suf`), and `surf`/`surface analysis`.
- **Verified Impact (`C10`):**
  - **`com+` (`6`) + `ety`/`etymon` (`11`, `5` overlap -> `12` unique, `10` clean German):** misses classic compounds **`Wochenende`**, **`Stadtteil`**, **`Feiertag`**, **`Geschäftsstelle`**, **`Kunststoff`**, **`Hubschrauber`**, **`Anzeige`**, **`beseitigen`**, **`europäisch`**, **`Europäer`** (skipping Latin `zitieren` and bound-only `Psychologie`).
  - **`surf`/`surface analysis` (`150` simple Core Entries incl. `Bewegung` `+suf`, `+6` Added Roots):** misses **22 direct topological inversions** (e.g., `Richtung #345 -> richten #521`, `erklären #397 -> klären #1690`, `Erfahrung #553 -> erfahren #655`, `Bildung #587 -> bilden #665`, `international #713 -> national #1901`, `Gesundheit #1265 -> gesund #1356`, `traurig #1564 -> Trauer #3356`, `Mischung #2023 -> mischen #3264`, `Mieter #2543 -> mieten #3306`, `entschuldigen #3092 -> schuldig #3246`) and **15** missing `<= 15,000` roots not yet in plan (`Fleiß`, `Sorgfalt`, `haften`, `verfassen`, `würdig`, `abrechnen`, etc.).
- **Remediation Spec:** Add `com+`/`af+`/`pre+`/`suf+`, German `:af`/`:com`/`:pre`/`:suf` inside `ety`/`etymon`, and `surf`/`surface analysis` (supporting `+com`/`+suf` shift syntax) — **strictly gated** by the same fossil + semantic-transparency filters (`F06`) so opaque diachronic `surf` entries (`Bürger -> Burg`, `Gerät -> Rat`, `Kanzler -> Kanzel`, `sieben -> Sieb`, `Eintracht -> Tracht`, `wesentlich -> Wesen`) stay Story-only. **Do NOT add `deverbal` (`53`) or `back-form` (`17`) to DAG ordering** (3/3 Dismissed — see §5).

#### F13: Foreign-Language Template Arguments & Structural Syntax Leak Into `lexical_parts` and `PartsHTML`
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-ROOT-01`, `REQ-CARD-12`
- **Root Cause (`compounds.py:203-304`):** `_extract_from_template()` never checks `lang1`/`lang2 != "de"` named args, never rejects inline `lang:` prefixes, and does not parse circumfixes, slash alternatives, unhyphenated suffixes, or multi-word bases.
- **Verified Impact (`C11`):** **`25` leaked tokens** across shipped cards:
  - **4 raw `lang:` prefixes in `.apkg` `PartsHTML`:** `Demokratie` (`grc:δῆμος`), `reduzieren` (`la:redūcō`), `organisieren` (`fr:organiser`), `akzeptieren` (`la:accepto`).
  - **17 unprefixed foreign tokens (`langN != "de"`):** `diskutieren` (`discutiō`), `kritisch` (`critique`), `testen` (`test -> Test|noun|m`), `existieren` (`exsistō`), `kritisieren` (`critiquer`), `produzieren` (`prōdūcō`), `finanzieren` (`financer`), `komisch` (`comicus`), `trainieren` (`train`), `studieren` (`studeō`), `garantieren` (`garantir`), `probieren` (`probō`), `ignorieren` (`īgnōrō`), `transportieren` (`trānsportāre`), `servieren` (`servir`), `tragisch` (`tragicus`), `interpretieren` (`interpréter`).
  - **4 structural syntax leaks:** `Freiheit` (`heit`), `beeinflussen` (`be- -en`), `Berichterstattung` (`Bericht erstatten`), `Spielplatz` (`Spiel/spielen`).
- **Remediation Spec:** Reject/route to `Story`-only any slot with `lang{i} != "de"` or `^[a-z]{2,4}(-[a-z0-9]+)*:`; split circumfixes (`be- -en` -> `be-` + `-en`), resolve slash alternatives (`Spiel/spielen` -> `Spiel`), normalize final unhyphenated suffixes (`heit` -> `-heit`), and skip multi-word bases cleanly.

#### F14: Multi-Template Selection Bug (`compounds.py:433-437`) Drops Affixes, Skips Core Roots & Bypasses Fossil Filters
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-ROOT-01`, `REQ-CODE-01`
- **Root Cause (`compounds.py:433-437`):** Greedy preference for any template with `len(lex_parts) >= 2` (and stopping immediately on the first such template) overrides better immediate morphological templates.
- **Verified Impact (`C12`):** `21` Core Entries have `>= 2` valid `_PREREQ_TEMPLATES`, with **`8` concrete regressions**: `aufmerksam` (picks `auf + merken`, **dropping `-sam`**), `verpflichten` (picks bound `pflichten` over Core `Pflicht`), `vermuten` (picks `muten` over Core `Mut`), `langweilig` (picks `lang + Weile + -ig` over `Langeweile + -ig`, bypassing `_OPAQUE_FOSSIL_ROOTS`), `Entwickler` (picks `ent- + wickeln + -er` over Core `entwickeln + -er`), `Ausbildung` (`aus + Bildung` over `ausbilden + -ung`), `kennzeichnen` (`kennen + zeichnen` over `Kennzeichen + -en`), and `Anführer` (`an + Führer` over `anführen + -er`).
- **Remediation Spec:** Score candidate templates by (1) highest fraction of lexical parts resolving cleanly to modern Core/Promotable roots (penalizing `archaic_or_bound`/`skipped_low_freq`/`skipped_opaque`), (2) preferring immediate direct-base derivation when the base is a Core Entry (e.g., `entwickeln + -er`, `Langeweile + -ig`, `ausbilden + -ung`, `Pflicht`), and (3) never selecting a template that drops an overt final suffix (`-sam`).

#### F20: `OPAQUE_FUNCTION_POS` Edge Cases (`zusammen` POS Bug & Transparent Derived Function Words)
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-ROOT-01`, `REQ-CODE-01`
- **Root Cause (`vocab.py` / `compounds.py:72-74, 407`):** `zusammen` (`#203`) is mistagged `pos="adj"` in `lexicon_5000.json`, bypassing `OPAQUE_FUNCTION_POS` and rendering `zu` + blank-gloss `sammen` in `PartsHTML`. Meanwhile, `157` function words (`133 adv`, `13 prep`, `7 conj`, `4 pron`) are completely blocked by `OPAQUE_FUNCTION_POS`.
- **Remediation Spec:** Fix `zusammen` to `pos="adv"` in `vocab.py` (Ticket #6). Keep `OPAQUE_FUNCTION_POS` blocking all prerequisite pull-forwards and Added Roots (zero scheduling impact), while optionally allowing display-only `PartsHTML` on transparent Core-only derived function words (`aufgrund`, `hinsichtlich`, `anlässlich`, `anstelle`) when all roots are already ahead.

---

### 3D. Card Rendering (`PartsHTML`, `PrerequisiteFor`, `StorySource`), Verification & CLI

#### F15: `PartsHTML` Renders Prefixes to the RIGHT of Roots (`293` Cards), Leaves `138` Blank Glosses & `1` Excluded-Root Card Has Empty `Story`
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-09`, `REQ-CARD-12`
- **Root Cause (`export_apkg.py:554-576`, `compounds.py:464-545`):** `_format_parts_html()` loops over all `lexical_parts` before all `bound_affixes`, putting every prefix (`be-`, `ver-`, `ent-`, `er-`, `un-`, etc.) to the RIGHT of its root; `compounds.py` leaves `part_gloss=""` for every excluded part (`skipped_low_freq`, `skipped_opaque`, `archaic_or_bound`).
- **Verified Impact (`C13`):** **`293` cards** render prefixes after roots; **`138` cells across `138` cards** have blank glosses (`81` `skipped_low_freq`, `10` `skipped_opaque`, `47` `archaic_or_bound`); **`1` Excluded-Root card** (`#475 Daten|noun|n`, excluded part `Data`) ships with an empty `Story`.
- **Remediation Spec:** Preserve morpheme order (render prefixes ending in `-` to the LEFT of lexical parts, suffixes starting with `-` to the RIGHT); populate `part_gloss` for every Excluded Root from Wiktionary template `tN`/`glossN` args or Wiktionary glosses (never blank); enforce non-empty `Story` on every card with an Excluded Root.

#### F16: `PrerequisiteFor` Displays Raw `freq_rank` Instead of Deck Order `position` (`548 / 548` Labels Wrong)
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-13`
- **Root Cause (`order.py:437`):** `label = f"{it.lemma} (#{it.freq_rank})" if it.freq_rank else it.lemma` formats raw `freq_rank` instead of `it.position` (and omits `(#pos)` entirely for `added_missing` dependents).
- **Verified Impact (`C14`):** **`548 / 548` (100%)** displayed numbered labels across all **`403`** prerequisite roots are wrong (`27` notes off `>= 200` on displayed labels / `29` notes off `>= 200` across all dependents incl. `+N more`; worst error: `walten -> verwalten` shows `#4505` instead of `#1007`, off by **3,498 cards**!).
- **Remediation Spec:** Change `order.py:437` to `label = f"{it.lemma} (#{it.position})"` (ordered by dependent `position` ascending) and verify exact parity in `verify.py`.

#### F18: `verify.py` Permits `2%` Slack (`0.98`) & Omits 7 Mandatory Release Invariants (Incl. `02 Production` `cards.due` Parity)
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-AUD-07`, `REQ-ROOT-06..10`, `REQ-CARD-09/12/13/14`
- **Root Cause (`verify.py:73-74, 162-169, 310-409`, `order.py:479-520`):** Defaults `min_example_rate = 0.98`, `min_quote_rate = 0.98`; checks `cards.due` topological order ONLY on `ord_ == 0` (`01 Recognition`), never `02 Production` (`ord_ == 1`); omits gates for A1 Floor, Lead Time `>= 80`, chain depth (`<= 2` in `#0101`–`#0300`, `<= 3` deck-wide), `PrerequisiteFor`, `PartsHTML` (prefix order, raw syntax, blank glosses), and `StorySource`.
- **Verified Impact (`C15`, `C17`):** Current `.apkg` passes `0` topo violations empirically in both subdecks (`5,157` Recog, `5,154` Prod), but `verify-release` passed despite `84` Lead Time violations (`87` in Prod), `293` backwards prefixes, `138` blank glosses, `548` wrong `PrerequisiteFor` numbers, `172` stray `StorySource` values, and `1` Excluded-Root card with empty `Story`.
- **Remediation Spec:** Set `min_example_rate = 1.0`, `min_quote_rate = 1.0`, add contiguous `1..M` + topological + Lead Time checks for BOTH `01 Recognition` and `02 Production`, and add zero-failure gates for every invariant above in both `verify_order_invariants()` and `verify_release()`.

#### F19: Missing CLI Command `inspect-order --with-compounds` & Frozen `deck/order.yaml` Workflow
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-ROOT-11`, `REQ-ROOT-12`, `REQ-SRC-02`, `REQ-SRC-06`
- **Root Cause (`cli.py`):** Only 7 CLI commands exist (`inspect-order` absent); `build-plan` writes directly to gitignored `data/plan_5000.json` without a freeze guard for `deck/order.yaml`.
- **Remediation Spec:** Implement `deck/order.yaml` persistence + freeze guard (`--force-update` required to overwrite frozen order) and add `anki-german inspect-order --with-compounds` printing every root, origin, position, dependent compounds, chain depth, and Lead Time (highlighting violations).

#### F21: `export_apkg.py:600-601` Emits Non-Empty `StorySource` on `172` Cards With Empty `Story`
- **Vote:** 3/3 Confirmed (independently surfaced by all 3 verifiers in Phase 3) | **Requirements:** `REQ-CARD-14`
- **Root Cause (`export_apkg.py:600-601`):** `story_source = content.story_source if content.quote_verified else ""` ignores whether `story_text` is empty (`verify_quote()` returns `(True, "empty_story")` for empty stories).
- **Verified Impact (`C13`):** **`172` notes** in `.apkg` have empty `Story` paired with non-empty `StorySource`.
- **Remediation Spec:** Change `export_apkg.py:601` to `story_source = content.story_source if (content.quote_verified and story_text.strip()) else ""` and enforce `REQ-CARD-14` in `verify.py`.

---

## 4. Contested (2/3) Findings Escalated to Maintainer (`REQ-AUD-03` -> Ticket #12)

Both items below are escalated cleanly to [Triage Contested (2/3) findings and sign off on the v1.0 Remediation Spec](https://github.com/wblakecaldwell/anki-german-roots-first/issues/12) with all three independent adjudicator positions and verified data:

### Contested #1 — `R06`: `Tritt|noun|m` (`#2335`) as Added Root for `Rücktritt` (`#2415`)
- **Verified Metrics:** `zipf = 4.75`, raw folded Leipzig rank `#6,482`, `vocab.py` buggy Pass-2 rank `None`, **fixed Pass-2 folded rank `#13,024 <= 15,000`** (`p_exact = 5.62e-06`, unambiguous plural `Tritte`/`Tritten` `= 2.49e-06`; opposite-case verb `tritt` `= 9.02e-05`, folded case ratio `11.1x`). Shipped `.apkg` def: `"step, kick"`.
- **Vote Split:** **2/3 KEEP** (Verifiers 2 & 3) vs **1/3 EXCLUDE** (Verifier 1).
- **Positions:**
  - **Verifier 2 (`KEEP`):** `rück-` ("back") + `Tritt` ("step") -> `Rücktritt` ("stepping back / resignation") is 100% transparent, and `Tritt` genuinely passes `<= 15,000` (`#13,024`) once `vocab.py`'s Pass-2 over-discounting bug is fixed.
  - **Verifier 3 (`KEEP`):** Active B1/B2 noun (`#13,024` under fixed Pass-2), transparently decodes `Rücktritt`; recommend an example sentence illustrating `"step"` alongside `"kick"`.
  - **Verifier 1 (`EXCLUDE`):** Lowercase verb `tritt` dominates 11x–16x, `treten` (`"to step"`) is already a Core Entry, and standalone `Tritt` primarily evokes `"kick"`; explaining `Rück + Tritt (from treten)` in `Rücktritt`'s Story avoids an extra single-dependent card.
- **Maintainer Decision Needed:** Keep `Tritt|noun|m` as a Promotable Added Root (`#13,024 <= 15,000` under fixed Pass 2) OR exclude it to `Story`-only?

### Contested #2 — `R16`: `fernsehen|verb|sep` (`#2445`) as Added Root vs. Core Promotion for `Fernseher` (`#2525`)
- **Verified Metrics:** `zipf = 4.72` (partially boosted by Core noun `Fernsehen` `#1120`), raw folded Leipzig rank `#20,151`, fixed Pass-2 rank `#19,968` (**fails single-token `<= 15,000` strictly because separable verbs split in German clauses**, e.g., `ich sehe abends fern`). Iconic Goethe A1 core verb (`REQ-VOC-06`), 100% transparent for `Fernseher`.
- **Vote Split:** **0/3 EXCLUDE (unanimous valuable Goethe A1 verb!)**, split on **mechanism under `REQ-ROOT-03`**: **2/3 FIX (promote into Core Entries via `REQ-VOC-06` Goethe A1+A2 / separable-verb handling)** (Verifiers 1 & 3) vs **1/3 KEEP as Added Root via explicit separable-verb carve-out (or EXCLUDE if `<= 15,000` single-token has zero carve-outs)** (Verifier 2).
- **Maintainer Decision Needed:** (A) Promote `fernsehen` into the 5,000 Core Entries under Ticket #6 (`REQ-VOC-06` Goethe A1+A2) so `REQ-ROOT-03`'s `<= 15,000` rule needs zero carve-outs, (B) keep `fernsehen` as an explicit A1 separable-verb Added Root exception, or (C) enforce single-token `<= 15,000` strictly and exclude `fernsehen` (linking `Fernseher` to `fern` + `sehen` / Core `Fernsehen`)?

---

## 5. Dismissed (0/3) Non-Defects & Explicit Remediation Exclusions (`REQ-AUD-04`)

Recorded explicitly so implementation does NOT over-correct valid German or introduce regressions:
1. **`deverbal` templates (`53` Core Entries) — 0/3 for DAG promotion:** Unanimously excluded from prerequisite ordering (`Story`-only). Zero-derivation/ablaut nouns are often far more basic than or drifted from source verbs (`Erfolg #281 <- erfolgen #582`, `Opfer #472 <- opfern #4322`, `Beruf #1240 <- berufen #2209`, `Verkehr <- verkehren`).
2. **`back-form` / `back-formation` templates (`17` Core Entries) — 0/3 for DAG promotion:** Unanimously excluded from prerequisite ordering (`Story`-only). Back-formations literally invert intuitive synchronic roots-first order (`Ausland <- Ausländer`, `Wahnsinn <- wahnsinnig`).
3. **`Gabe|noun|f` (`R03`, `#7,654`) — 0/3 EXCLUDE (unanimous KEEP):** Active Bundesdeutsch unlocking **5** Core compounds (`Angabe`, `Abgabe`, `Vorgabe`, `Übergabe`, `Vergabe`).
4. **`bewähren|verb|insep` (`R13`, `#4,620`) — 0/3 EXCLUDE (unanimous KEEP):** High-frequency modern Bundesdeutsch (`sich bewähren`, `bewährt`) transparently decoding `Bewährung`.
5. **`wandeln|verb|insep` (`R11`, `#3,744`) — 0/3 EXCLUDE (2 KEEP / 1 gloss-FIX):** High-frequency modern Bundesdeutsch (`sich wandeln` = `"to change/transform"`) transparently decoding `verwandeln`. Keep as Promotable Root and verify card gloss presents modern reflexive `"to change/transform"` rather than archaic `"to wander"`.
6. **Non-hijack morphological rewrites & false positives:** `überraschen -> rasch` (`raschen` has no standalone Wiktionary entry), the `15` legitimate participial/agent-noun/variant `form_of` rewrites (`gefangen -> fangen`, `verändert -> verändern`, `Geber -> geben`, `Kunft -> kommen`, `Funken -> Funke`), and `weg|adj|` (`com|de|in|Weg`, already `kind="simple"` with `bound_affixes=[]`) are NOT code bugs.

---

## 6. Deterministic Audit Script Verification Log (`REQ-AUD-05`)

All 18 checks in [`docs/audit/scripts/audit_compounds_ordering.py`](./scripts/audit_compounds_ordering.py) were independently verified by 3 fresh agents. Every bug or caveat found in v2 was patched and re-verified in v3:

| Check | v2 Verifier Findings | v3 Fix Applied & Final Verified Value |
| --- | --- | --- |
| **C01** A1 Floor | Verified; static plan check only (latent bug in `order.py:356` noted) | `0` non-core in `#0001`–`#0100`; `1` top-100 item with prereq (`#90 einfach -> #4 ein`) |
| **C02** Lead Time `>= 80` | Verified counts; magic constant `pos <= 105` brittle | Replaced with exact reconstructed `eff_rank <= a1_floor`: **`84 / 403`** (`5` A1-clamped + `79` rank-drift, min `47`); **`87 / 403`** in `02 Production` (`+3` extra) |
| **C03** Recursive Added Roots | Missed resolving `6` `surf`-only Added Roots (`Gier`) & `ety`-only (`Achtel`) | Added `surf` & `ety` resolution + `seen_pkeys`: **`61` `_PREREQ_TEMPLATES` + `6` `surf` + `1` `ety` = `68 / 157`**; `5` inversions; `1` short LT (`69`); **`4`** missing sub-roots (`staunen`, `zögern`, `wirr`, **`Gier`**) |
| **C04** Chain Depth | `_longest_chain` lacked cycle guard; showed `ab\|adj\|` path | Added cycle guard + proved depth-4 persists without `ab\|adj\|`: `Unabhängigkeit -> Abhängigkeit -> abhängig -> abhängen -> hängen` |
| **C05/C06** Added Roots Audit | Replicated `vocab.py`'s Pass-2 over-discounting on plurals (`Güter`/`Tritte`); `p_other/p_exact` false flags on verbs; mixed `literary` with hard disqualifiers; dead Kaikki lookup | Added `fixed_corr_rank` alongside `vocab_corr_rank` & `raw_rank`, `case_ratio_folded`, dynamic participial detection, hard-vs-soft tag split, and surfaced `Herz`/`Automat`/`Achtel` diagnostics: **`23` `fixed_corr > 15k`**, **`12` folded case-inflated `>= 5x`**, **`3` hard-bad**, **`1` soft-register**, **`1` bound `no-predicative`** |
| **C07** Lookup Hijacks | **12 false positives** (legit participial/agent/variant rewrites) + **1 false negative** (`polnisch: Polen -> Pole`) | Excluded legit `form_of` morph rewrites & included `pos="name"`: exact **`5`** genuine hijacks (`Betrüger`, `Dichter`, `vereinen`, `Zeitalter`, `polnisch`) |
| **C08/C09** Homographs & Prefixes | Missed `ähnlich` in numeral `ein` (`29+5` -> `28+6`); `weg` false positive in `_BOUND_PREFIXES` (`3` -> `2`); missed `Urkunde` & `abhängen` | Fixed all three: **`28` directional + `6` numeral = `34`** `ein\|article\|`; **`32`** `ab\|adj\|`; **`11`** `is_modern_standalone_word()` fallback hits; **`2`** capitalized `_BOUND_PREFIXES` misfires (`Autobahn`, `Autofahrer`) |
| **C10** Missed Templates | Missed `surf +suf` (`Bewegung`), `backformation` (`Phase`), and `com+`/`ety` 5-entry overlap | Added `+suf` & `backformation` + explicit overlap/union: **`150` `surf`** (`22` inversions, `15` missing from plan `<= 15k`), **`6` `com+` / `11` `ety` (`5` overlap -> `12` union)**, `53` `deverbal`, `17` `back-form`, `9` `nominalization` |
| **C11** Foreign & Syntax Leaks | `break` after first matching template; v3 suffix list caught `los` on `losgehen`/`loswerden` | Removed `break` & gated unhyphenated suffixes on excluded status: **`4` raw `lang:`**, **`17` `langN != "de"`**, **`4` structural** (`heit`, `be- -en`, `Bericht erstatten`, `Spiel/spielen`) |
| **C12** Multi-Template | Verified; added `Ausbildung`, `kennzeichnen`, `Anführer` | **`21`** entries with `>= 2` templates, **`8`** notable regressions |
| **C13** `PartsHTML` & `Story` | Verified 3/3 | **`293`** prefix-after-root cards, **`138`** blank gloss cells across **`138`** cards, **`1`** Excluded-Root empty `Story` (`Daten`), **`172`** empty `Story` with non-empty `StorySource` |
| **C14** `PrerequisiteFor` | Reconciled `27` displayed vs `29` all-dependents (`>= 200` off) | Reports both: **`548 / 548`** labels wrong across **`403`** notes (**`27`** displayed / **`29`** all-dependents off `>= 200`, max `3,498`) |
| **C15** `.apkg` Parity | Verified; added explicit contiguous `1..N` assertion | Recog `5,157` (contiguous=True, exact=True, `0` topo viols); Prod `5,154` (contiguous=True, exact=True, `0` topo viols) |
| **C16** Pulled & Func POS | Verified 3/3 | `246` pulled-forward (`2` in `_OPAQUE_FOSSIL_ROOTS`: `Weile`, `Wirt`); `zusammen\|adj\|`; `157` blocked `OPAQUE_FUNCTION_POS` |
| **C17** Code & CLI Gates | Verified; added `export_apkg.py:601` & `verify.py` `StorySource` checks | All `13` static code checks verified |
| **C18** Added Root Projection | Replaced arbitrary v2 list with 3/3 consensus drops + fixed Pass-2 + unlocked roots | Scenario range: **`120–131` Added Roots** (down from `157`) — see §7 |

---

## 7. Post-Remediation Added Root Projection (`C18`, Map #1 Fog & `REQ-ROOT-11`)

Starting from the current **`157`** Added Roots in `plan_5000.json`:
- **Minus `42`** unanimously removed/moved-to-Core (`40` excluded under `F04`/`F05`/`F06` + `2` moved to Core: `bedingt`, `gerecht`) -> **`115`** remaining (`113` unanimous + `2` contested: `Tritt`, `fernsehen`).
- **Plus `7`** non-`surf` Promotable Roots (`<= 15,000`) newly unlocked by fixing `F02`/`F05`/`F07`/`F12`: `staunen` (`#5,384`), `zögern` (`#5,149`), `Gier` (`#7,910`), `betrügen` (`#7,014`), `dichten` (`#7,990`), `Automat`, and `Hub` (`#12,548`, if transparent for `Hubschrauber`). *(Note: `Herz` moves into the 5,000 Core Entries under Ticket #4 `H1.4`.)*
- **Plus `0–9`** transparent `surf` Promotable Roots (`<= 15,000`, e.g., `Fleiß`, `Sorgfalt`, `haften`, `verfassen`, `würdig`, `abrechnen`, excluding opaque `Kanzel`, `Sieb`, `Tracht`, `Bote`, `bedingen`, `resultieren`).
- **Projected Post-Remediation Added Root Count:** **`~120–131` Added Roots** (total deck size **`~5,120–5,131` notes**, subject to exact Core Entry shifts from Ticket #6 and Ticket #12 maintainer sign-off on `deck/order.yaml`).

---

## 8. Cross-Ticket Handoffs

- **To [Audit vocabulary selection, frequency folding, and PG content hygiene](https://github.com/wblakecaldwell/anki-german-roots-first/issues/6) (`vocab.py`):**
  1. Fix `vocab.py:949-960` Pass-2 sentence-initial discount so it subtracts `discount * p_low` strictly from `p_exact` (preserving unambiguous plural mass like `Güter`, `Tritte`), and export the full case-preserving folded-lemma rank table for `compounds.py` (`F04`).
  2. Fix `vocab.py:703-713` `by_slot` gloss-count deduplication that overwrote `abhängen|verb|sep` (`"to depend on"`) with `"to take down"` (`F08`).
  3. Add `bedingt` and `gerecht` to `_TRUE_PARTICIPIAL_ADJS` (`F17`), fix `zusammen` POS from `adj` to `adv` (`F20`), fix `ab` POS from `adj` to `prep`/`adv` (`F08`), and evaluate promoting Goethe A1 `fernsehen` into Core (`R16`).
- **To [Audit enrichment QA, card rendering, clean-room separation, and verify.py](https://github.com/wblakecaldwell/anki-german-roots-first/issues/7) (`enrich.py`, `export_apkg.py`, `verify.py`):**
  1. Fix `_format_parts_html()` (`export_apkg.py:554-576`) prefix-after-root bug (`293` cards, `F15`), `export_apkg.py:601` `StorySource` guard (`172` cards, `F21`), and `enrich.py` blank `Story` on Excluded-Root card `Daten` (`F15`).
  2. Harden `verify.py` to `100%` pass (`min_example_rate=1.0`, `min_quote_rate=1.0`) and add all missing deterministic gates (`F18`).
- **To [Design YAML Card Source, Deck Order, interactive regeneration, and CI](https://github.com/wblakecaldwell/anki-german-roots-first/issues/11):**
  - Include `deck/order.yaml` freeze guard and `anki-german inspect-order --with-compounds` CLI design (`F19`, `REQ-ROOT-11`, `REQ-ROOT-12`).
- **To [Triage Contested (2/3) findings and sign off on the v1.0 Remediation Spec](https://github.com/wblakecaldwell/anki-german-roots-first/issues/12):**
  - Escalate the **2 Contested (2/3) root decisions** (`R06`: `Tritt|noun|m`; `R16`: `fernsehen|verb|sep`) plus final `deck/order.yaml` sign-off (`REQ-ROOT-11`).
