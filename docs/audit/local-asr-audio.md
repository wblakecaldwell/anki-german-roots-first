# Local German ASR, Acoustic Checks & Audio Pipeline Audit (`audio.py`, `cli.py` & All 10,289 MP3s)

**Wayfinder Ticket:** [Run 100% local German ASR, acoustic checks, and audio pipeline audit across all 10,289 MP3s](https://github.com/wblakecaldwell/anki-german-roots-first/issues/9)  
**Parent Map:** [v1.0 Release Readiness Audit & Remediation Spec](https://github.com/wblakecaldwell/anki-german-roots-first/issues/1)  
**Requirements Audited:** `REQ-AUD-01`..`REQ-AUD-07`, `REQ-AUDI-01`..`REQ-AUDI-09`, `REQ-CODE-01`, `REQ-CODE-03` (plus cross-cutting `REQ-CARD-02`, `REQ-CARD-06`, `REQ-ROOT-10`, `REQ-LIC-03`, `REQ-LIC-04`, `REQ-LIC-06`)  
**Artifacts Audited:** `src/anki_german/audio.py` (807 lines), `src/anki_german/cli.py` (544 lines), `src/anki_german/export_apkg.py` (985 lines), `src/anki_german/verify.py` (431 lines), `src/anki_german/enrich.py`, `docs/TECHNICAL.md`, `.gitignore`, `data/generate_qwen3_audio.py`, `data/voices/`, `data/audio_cache_qwen3_080x/`, `data/plan_5000.json`, `data/wiktionary_v2.db`, and `data/german-5000-roots-first.apkg` (5,157 notes, 10,289 bundled MP3s: 5,153 word + 5,136 sentence)  
**Deterministic Script:** [`docs/audit/scripts/audit_audio_asr.py`](./scripts/audit_audio_asr.py) (independently verified by 3 isolated agents per `REQ-AUD-05`; strictly read-only on repo/data; local ASR caches under gitignored `data/eval/asr/`)

---

## 1. Methodology & Audit Protocol (`REQ-AUD-01`..`REQ-AUD-06`, `REQ-AUDI-02`)

1. **100% Local German ASR & Acoustic Scan (Zero Cloud Uploads, `REQ-AUDI-02`):**
   - Extracted and SHA-256-verified all **10,289 / 10,289 (100.0%)** bundled MP3s from `data/german-5000-roots-first.apkg` (`5,153` word + `5,136` sentence MP3s).
   - Ran deterministic in-process acoustic analysis (`miniaudio`, native 22,050 Hz mono float32) across all **10,289 / 10,289** clips (3.7 s total): duration, RMS dBFS, active-speech RMS dBFS, peak dBFS, clipping sample counts (`>= 0.99` and `>= 0.999`), leading/trailing silence, internal silence runs, and pre-pad tail energy.
   - Ran 50-clip calibration A/B check (`0.80x` raw shipped audio vs `atempo=1.25` speed-restored audio) confirming raw `0.80x` preserves clean German speech accurately without double-WSOLA artifacts (`23/25` raw words, `23/25` raw sentences; 3/4 diffs pure Swiss `ss`/`ph` orthography).
   - Transcribed **100% of all 10,289 clips** locally on Apple Silicon MLX (`mlx-audio==0.6.9`) using **`primeline/whisper-large-v3-turbo-german`** (Apache-2.0, 809M params) with strict audit decoding flags (`language="de"`, `task="transcribe"`, `temperature=0.0`, `condition_on_previous_text=False`, `return_timestamps=False`, `initial_prompt=None`) into resumable JSONL (`data/eval/asr/asr_turbo.jsonl`, flat 1.62 GB unified memory).
   - Re-transcribed **100% of flagged candidates (691 / 691 clips)** — every raw word mismatch, every `WER > 0` sentence clip, every dual-separability verb clip, and every acoustic outlier — locally with full 32-layer **`primeline/whisper-large-v3-german`** (Apache-2.0, 1.54B params) into `data/eval/asr/asr_v3_second_opinion.jsonl`.
   - Ran a targeted third-opinion `1.25x` speed-restored pass (`primeline/whisper-large-v3-german`) on all **117** non-spacing BOTH-model mismatches (`data/eval/asr/asr_v3_125x_check.jsonl`) to separate genuine TTS pronunciation/garble defects from isolated `0.80x` Whisper boundary quirks.
2. **Phase 1 — Blind Independent Discovery (3 isolated agents, zero access to `known-issues.md`):** Three independent auditors inspected all audio code, CLI defaults, caching, reproducibility, dual-separability pairs, and `.apkg` media/text invariants in parallel while local ASR ran. All three prior hypotheses in `known-issues.md` §5 (`H5.1`–`H5.3`) were independently rediscovered by **3/3** blind agents, alongside critical previously-unknown bugs (`\bevent\.` -> `eventuell`, `\x7f` DEL byte in `m\x7fde`, `alimiter` auto-level clipping, `> 500 B` pure-silence bypass, QA-failed clip silent persistence, and 87 cache orphans).
3. **Phase 3 — 3-Agent Script Verification & Independent Consensus Adjudication (`REQ-AUD-01`..`REQ-AUD-06`):** Three fresh isolated Script-Verifier & Adjudicator agents independently audited `docs/audit/scripts/audit_audio_asr.py`, caught precision flaws (omitted JSON detail arrays hiding `#1638 elf`, `t1_only_v3_match` precedence hiding 3 adjectival nouns, `#2550 fünfte` ordinal V3 match, non-homophones `in`/`ihn` & `im`/`ihm` & `nah`/`na`, missing `es`/`s` & `leihen`/`laien`, dead spacing duplicate, tautological post-pad edge checks, hardcoded C05 keys), verified every fix after re-running `--analyze-only`, and cast unanimous votes across all 20 docket items (`F01`–`F20`) and all prior hypotheses (`H0`, `H5.1`–`H5.3`).

### Consensus Tally Summary
- **Confirmed (3/3 unanimous): 17 defect items** (`F01`–`F16`, `F20`) -> enter the v1.0 Remediation Spec
- **Contested (2/3): 0 items** (zero escalations required for Ticket #12)
- **Dismissed (0/3 unanimous non-defects): 3 items** (`F17`, `F18`, `F19`) + **1 refuted premise (`H0`)** documented explicitly below

---

## 2. Prior Hypotheses Verdict (`known-issues.md` §5 & Line 3, `REQ-AUD-06`)

| Hypothesis | Blind Discovery | Final 3/3 Verdict | Verified Scope vs. Prior Claim |
| --- | --- | --- | --- |
| **H0** (`known-issues.md:3`: *"all 10,289 Qwen3-TTS MP3s valid with 0 missing/orphan/clipped files"*) | Refuted by acoustics + ASR | **DISMISSED / REFUTED (0/3)** | Only `.apkg` internal bijection (`0` missing, `0` orphan in ZIP, `0` decode errors) holds. Refuted on clipping & speech validity: **33** clips hit `>= 0.99` and **14** hit `>= 0.999` (`12` at exact `1.000000` / `0.00 dBFS`, `F10`), **2** shipped MP3s say `"eventuell"` for `"Event"` (`F01`), **1** says `"Emder"/"ämter"` from `\x7f` (`F02`), **2** dual-sep pairs collide (`F03`), **19** speak ungrammatical headwords/articles (`F08`), **35–42** word + **12–13** sentence MP3s have ASR-confirmed TTS speech defects (`F13`, `F14`), and `audio_cache_qwen3_080x/` holds **87** orphan MP3s (`F12`). |
| **H5.1** Reference voice missing on fresh clone + no VoiceDesign prompt/script | 3/3 blind | **CONFIRMED (3/3)** | `0` tracked voice/VoiceDesign files in `git ls-files`; `qwen3_ref_b1_teacher.wav` (181,892 B) and `.txt` (67 B) are excluded by `.gitignore:2,12`; no VoiceDesign script/prompt/seed exists anywhere in repo or history; `audio.py` performs zero SHA-256 verification (`F06`). |
| **H5.2** Dual-separability stress pairs share one word MP3 (`umgehen`, `wiederholen`) | 3/3 blind | **CONFIRMED (3/3) — expanded** | Confirmed both collisions (`umgehen` -> `ag5k_w_5d3c167c3d51.mp3`; `wiederholen` -> `ag5k_w_524c3facc7b7.mp3`), PLUS `überlegen` dodged collision only accidentally via `sich `, `übersetzen` is structurally unguarded, `audio.py:507` `base_seed` omits separability, AND `#2988 umgehen\|verb\|sep` has an inseparable `ExampleDE` missing `mit` (`F03`). |
| **H5.3** Cache-key omissions, duplicate `.` after closing quotes, Piper CLI defaults | 3/3 blind | **CONFIRMED (3/3) — expanded** | Confirmed all three: `audio_filename()` omits 4/6 required fields (`F04`), `prepare_tts_text()` appends duplicate `.` on `#0071 ja` & `#1310 nein` (`F05`), and CLI/API/packaging defaults still target optional GPL Piper across `cli.py`, `audio.py`, and `export_apkg.py` (`F07`). |

---

## 3. 100% Local German ASR & Acoustic Corpus Summary (`REQ-AUDI-01`..`REQ-AUDI-05`)

### 3.1 Full Corpus Coverage & Acoustic Baseline (`C01` & `C02`)

| Metric | Word MP3s (`ag5k_w_*`) | Sentence MP3s (`ag5k_s_*`) | Total |
| --- | ---: | ---: | ---: |
| Shipped in `.apkg` (`collection.anki2` <-> `media` bijection) | `5,153` (`5,157` notes, `4` shared) | `5,136` (`5,157` notes, `21` shared) | **`10,289`** (`0` missing, `0` orphan in ZIP) |
| `.apkg` vs `data/audio_cache_qwen3_080x/` SHA-256 parity | `5,153 / 5,153` | `5,136 / 5,136` | **`10,289 / 10,289`** (`0` diffs; `87` cache orphans on disk) |
| Decoded cleanly (`miniaudio`, 22,050 Hz mono) | `5,153` (`0` errors) | `5,136` (`0` errors) | **`10,289 / 10,289` (100.0%)** |
| Primary local ASR (`primeline/whisper-large-v3-turbo-german`) | `5,153` | `5,136` | **`10,289 / 10,289` (100.0%)** |
| Second-opinion local ASR (`primeline/whisper-large-v3-german`) | `238` | `453` | **`691 / 691` (100.0% of flagged/outlier/dual-sep)** |
| Third-opinion `1.25x` local ASR (`primeline/whisper-large-v3-german`) | `87` | `30` | **`117`** (non-spacing BOTH-model mismatches) |
| Duration (min / median / max) | `0.562 s / 1.265 s / 2.473 s` | `1.073 s / 3.063 s / 6.262 s` | `0.562 s .. 6.262 s` |
| RMS loudness (min / median / max) | `-33.63 / -20.63 / -11.01 dBFS` | `-24.67 / -16.22 / -10.84 dBFS` | `0` silent (`RMS < 0.005`); `6` words `< -30 dBFS` |
| Peak clipping (`>= 0.99` / `>= 0.999` / exact `1.0`) | `5 / 0 / 0` | `28 / 14 / 12` | **`33 >= 0.99` · `14 >= 0.999` · `12` at `0.00 dBFS`** |
| Global ASR anomalies (`C10`) | `0` empty · `0` boilerplate hallucinations · `1` non-Latin (`#0384 paar` -> `'带'`) | `0` empty · `0` boilerplate hallucinations · `0` non-Latin | **`0` `ß` chars emitted across all 3 passes** |

### 3.2 Complete Word MP3 ASR Breakdown (`5,153 / 5,153`, `C08`)

| Category | Count | % of 5,153 | Status / Interpretation |
| --- | ---: | ---: | --- |
| `exact_match` | `4,926` | `95.60%` | Clean exact match on primary ASR (0 V3 disagreements) |
| `asr_swiss_ss_artifact` | `74` | `1.44%` | Dismissed (`F18`): `primeline` emits `0` `ß` chars; 100% match after `ß -> ss` (caveat: `#1755 das Maß.` minimal pair) |
| `t1_only_v3_match` | `45` | `0.87%` | Single-model T1 slip resolved cleanly (`WER = 0`) by 32-layer V3 (incl. `#2550 fünfte.` -> V3 `'5.'`) |
| `homophone_allowlisted` | `20` | `0.39%` | Audited strict Bundesdeutsch IPA homophones / Duden doublets (Table 3.4) |
| `orthographic_spacing_variant` | `11` | `0.21%` | Audited Duden spacing doublets (`zurzeit`/`zur Zeit`, `sodass`/`so dass`, etc.) |
| `ungrammatical_input_adjectival_noun` | `9` | `0.17%` | **DEFECT (`F08`):** subset of the 16 definite adjectival nouns (`der Deutscher.` -> ASR heard `Der Deutsche.`) |
| `slow_080x_cleared_at_125x` | `6` | `0.12%` | `0.80x` slow-speech ASR artifact cleared cleanly at `1.25x` (`wider`, `die Sicht`, `du`, `längst`, `her`, `tief`) |
| `regional_or_near_homophone_asr` | `5` | `0.10%` | Documented Northern long `ä`/`e` & vocalized-r near-homophones (`Gewähr`/`gewähren`, `jener`, `Bord`, `nah`) |
| `article_noun_liaison_asr` | `4` | `0.08%` | Dismissed (`F17`): `die Version`/`Vision`/`Fusion`/`Wiese` -> `Diversion`/`Division`/`Diffusion`/`Devise` |
| `v3_only_t1_ss_match` | `2` | `0.04%` | T1 exact after `ß -> ss`, V3-only artifact (`#1502 draußen.`, `#5144 die Große.`) |
| `digit_ordinal_variant` | `1` | `0.02%` | `#0211 vier.` -> T1 `'4.'`, V3 `'vier'` |
| `v3_only_t1_digit_match` | `1` | `0.02%` | **FLAG FOR INSPECTION (`F13`):** `#1638 elf.` -> T1 `'11.'`, **V3 `'es.'`, 125x `'es.'`** |
| `tts_text_corruption` | `1` | `0.02%` | **DEFECT (`F01`):** `#2492 Event` (`das Event.` -> `das eventuell.`) |
| `confirmed_both_asr_mismatch` | `48` | `0.93%` | **DEFECT (`F13`):** **35** unanimous Tier-1 confirmed TTS defects + **7** likely articulation defects + **6** isolated-word ASR edge cases (Section 4, `F13`) |
| **Total** | **`5,153`** | **`100.00%`** | **100% accounted for** |

### 3.3 Complete Sentence MP3 ASR Breakdown (`5,136 / 5,136`, `C09`)

| Category | Count | % of 5,136 | Status / Interpretation |
| --- | ---: | ---: | --- |
| `exact_match` | `4,688` | `91.28%` | Clean exact `WER = 0.0` match on primary ASR |
| `asr_swiss_ss_artifact` | `363` | `7.07%` | Dismissed (`F18`): `primeline` emits `0` `ß` chars; 100% match after `ß -> ss` |
| `orthographic_spacing_variant` | `25` | `0.49%` | Audited Duden compound/hyphenation doublets (`Bio-Produkten`/`Bioprodukten`, `mithilfe`/`mit Hilfe`, etc.) |
| `t1_only_v3_match` | `13` | `0.25%` | Single-model T1 slip resolved cleanly (`WER = 0`) by V3 (note `#2899 Fakt` has ungrammatical `ExampleDE` -> `F15`) |
| `homophone_or_doublet_variant` | `9` | `0.18%` | Strict homophones / Duden doublets (`Stopp`/`Stop`, `wider`/`wieder`, `Klub`/`Club`, `fantastisch`/`phantastisch`, `lies`/`liess`, `Potenzial`/`Potential`, `rechten`/`rächten`; note `#0111 selbst` has ungrammatical `"Das selbst..."` -> `F15`) |
| `digit_ordinal_variant` | `6` | `0.12%` | Spoken German numbers <-> digits (`tausend`/`1000`, `fünfzig`/`50`, `zwanzig`/`20`, `sechsten`/`6.`) |
| `slow_080x_cleared_at_125x` | `3` | `0.06%` | Cleared cleanly at `1.25x` (`#3205 sorgfältig`, `#3424 quellen`, `#3017 Tonne`) |
| `asr_phrase_fusion_variant` | `2` | `0.04%` | Continuous-speech ASR fusion (`jeden Morgen Sport` -> `Morgensport`; `fremden Stadt` -> `Fremdenstadt`) |
| `regional_or_near_homophone_asr` | `2` | `0.04%` | `#2464 Gewähr` (`Gewehr` T1-only) & `#1850 Bord` (`Board` T1-only) |
| `v3_only_t1_ss_match` | `2` | `0.04%` | `#4414 Haustür` & `#0683 Tür` (`schließ die` -> T1 `schliess die`, V3 `schliesst die` coarticulation) |
| `control_char_corruption` | `1` | `0.02%` | **DEFECT (`F02`):** `#0715 bisschen` (`m\x7fde.` -> `"Emder."` / `"ämter."`) |
| `tts_text_corruption` | `1` | `0.02%` | **DEFECT (`F01`):** `#0902 Organisation` (`...großes Event.` -> `...großes eventuell.`) |
| `confirmed_both_asr_mismatch` | `21` | `0.41%` | **12** unanimous confirmed TTS speech defects (`F14`) + **1** borderline (`#4216 House`) + **1** colloquial ASR norm (`#4328 ma`) + **7** ungrammatical/typo `ExampleDE` texts (`F15`) |
| **Total** | **`5,136`** | **`100.00%`** | **100% accounted for** |

### 3.4 Audited German ASR Homophone Allowlist (`REQ-AUDI-03`, 3-Agent Verified)

Following 3-verifier review (`REQ-AUD-05`), non-homophones (`in`/`ihn`, `im`/`ihm`, `nah`/`na`) were purged from the strict IPA allowlist, missing exact IPA homophones (`es`/`s`, `leihen`/`laien`) were added, and Northern long `ä`/`e` mergers + vocalized-r conflations were segregated transparently:

- **Strict Standard Bundesdeutsch IPA Homophones (`STRICT_HOMOPHONE_SETS`, 54 sets — 20 words + 9 sentences triggered):**
  `{das, dass}`, `{seid, seit}`, `{wider, wieder}`, `{war, wahr}`, `{viel, fiel}`, `{mal, mahl}`, `{mehr, meer}`, `{man, mann}`, `{wer, wehr}`, `{wird, wirt}`, `{stadt, statt}`, `{tod, tot}`, `{rein, rhein, rain}`, `{heute, häute}`, `{lehre, leere}`, `{lehren, leeren}`, `{wahren, waren}`, `{währen, wären}`, `{lies, ließ, liess}`, `{leihen, laien}`, `{eh, e}`, `{es, s}`, `{oh, o}`, `{weh, w}`, `{lid, lied}`, `{stil, stiel}`, `{mine, miene}`, `{wal, wahl}`, `{ware, wahre}`, `{malen, mahlen}`, `{boot, bot}`, `{sohle, sole}`, `{waage, wage}`, `{grad, grat}`, `{rad, rat}`, `{bad, bat}`, `{bund, bunt}`, `{blog, block}`, `{wende, wände}`, `{fälle, felle}`, `{ställe, stelle}`, `{lärche, lerche}`, `{seite, saite}`, `{weise, waise}`, `{laib, leib}`, `{ferse, verse}`, `{leuten, läuten}`, `{rechten, rächten}`, and Duden doublets `{club, klub}`, `{house, haus}`, `{stopp, stop}`, `{fantasie, phantasie}`, `{fantastisch, phantastisch}`, `{potenzial, potential}`.
  - **Strict article rule:** For all 2-token noun clips (`der/die/das + Noun`), articles are NEVER allowlisted — an article mismatch is always flagged under `REQ-AUDI-05`.
- **Segregated Regional / Isolated-Word Near-Homophones (`REGIONAL_OR_NEAR_HOMOPHONE_SETS`, 7 sets — 5 words + 2 T1-only sents):**
  Northern/Central `/ɛː/ ~ /eː/` merger (`{gewähr, gewehr}`, `{gewähren, gewehren}`, `{ähre, ehre}`, `{bären, beeren}`), vocalized `-er`/`-a` (`{jener, jena}`), loanword `{bord, board}`, and emphatic `{nah, na}` (`#0528 nah` -> `Na.` — spot-check vowel length).
- **Strictly Excluded Minimal Pairs (MUST ALWAYS FLAG):** `in`/`ihn`, `im`/`ihm`, `den`/`denn`, `wen`/`wenn`, `Start`/`Staat`, `tun`/`Ton`, `Schluss`/`Schloss`, `Gruß`/`Gross`, `unterliegen`/`unterlegen`, `quellen`/`quälen`, `beinhalten`/`Bein halten`, `Harz`/`Herz`, `legt`/`liegt`, `Nachtisch`/`Nachttisch`, `reisen`/`reißen`, `Maße`/`Masse`.

---

## 4. Confirmed Findings (3/3 Unanimous — Enter v1.0 Remediation Spec)

### 4.1 Critical TTS Text Corruption & Control-Character Defects

#### F01: `_ABBREV_PATTERNS` case-insensitive `\bevent\.` corrupts German noun `"Event"` to `"eventuell"` in shipped MP3s
- **Vote:** 3/3 Confirmed | **Blind Discovery:** 3/3 | **Requirements:** `REQ-AUDI-05`, `REQ-AUDI-08`, `REQ-CODE-01`
- **Root Cause:** `src/anki_german/audio.py:59` defines `(re.compile(r"\bevent\.", re.IGNORECASE), "eventuell")`. Because `prepare_tts_text()` appends or preserves trailing periods, any sentence-final or word-clip occurrence of the capitalized German noun `Event` followed by `.` is rewritten to `eventuell` before hashing and TTS synthesis. Standard German uses `evtl.` (already on line 60), not `event.`.
- **Verified Impact (2 shipped MP3s — sole `_ABBREV_PATTERNS` hits across all 5,157 notes):**
  1. `#2492 Event|noun|n` (`ag5k_w_fe547d094035.mp3`): `das Event.` -> prepared **`das eventuell.`** -> T1=`'das eventuell.'`, V3=`'Das eventuell.'`.
  2. `#0902 Organisation|noun|f` (`ag5k_s_b7b826f54275.mp3`): `Die Organisation plant ein großes Event.` -> prepared **`Die Organisation plant ein großes eventuell.`** -> T1=`'Die Organisation plant ein grosses eventuell.'`, V3=`'Die Organisation plant ein grosses ev'`.
- **Remediation Spec:** Remove `(re.compile(r"\bevent\.", re.IGNORECASE), "eventuell")` from `_ABBREV_PATTERNS` (`audio.py:59`). Fix `audio.py:61` (`\s*€`) so prefix euro amounts (`€50`) insert trailing whitespace (`" Euro "`). Add unit tests ensuring `prepare_tts_text("das Event.") == "das Event."` and regenerate both MP3s.

#### F02: ASCII DEL (`\x7f`) in shipped `ExampleDE` (`m\x7fde`) escapes QA gate and garbles sentence MP3
- **Vote:** 3/3 Confirmed | **Blind Discovery:** 3/3 | **Requirements:** `REQ-AUDI-05`, `REQ-CARD-06`, `REQ-CODE-01`
- **Root Cause:** `src/anki_german/enrich.py:537` checks only `"\ufffd" in plain or any(ord(ch) < 32 for ch in plain)`, omitting `0x7f` (ASCII DEL, the exact Gemma 4 GBNF sampler artifact noted in `docs/TECHNICAL.md:228`) and C1 controls (`0x80..0x9F`). `prepare_tts_text()` (`audio.py:68`) also forwards control bytes verbatim to Qwen3-TTS.
- **Verified Impact (1 shipped note & MP3 — sole control-char hit across all 6 prose fields of all 5,157 notes):**
  - `#0715 bisschen|adv|` (`ag5k_s_abecf1880c2f.mp3`): `ExampleDE = 'Ich bin ein <b>bisschen</b> m\x7fde.'` -> T1=`'Ich bin ein bisschen Emder.'`, V3/125x=`'Ich bin ein bisschen ämter.'`.
- **Remediation Spec:** Update `enrich.py:537`, `verify.py`, and `prepare_tts_text()` (`audio.py:68`) to reject/flag all C0/DEL/C1 control chars (`ord(ch) < 32 or 127 <= ord(ch) <= 159 or ch == "\ufffd"`). Fix `#0715 bisschen` in Card Source YAML (`müde.`) and regenerate its sentence MP3.

### 4.2 Dual-Separability, Cache Keys, Punctuation, Reproducibility & CLI Defaults

#### F03: Dual-separability verb pairs collide on identical word MP3 filenames & lack stress differentiation (`H5.2`)
- **Vote:** 3/3 Confirmed | **Blind Discovery:** 3/3 | **Requirements:** `REQ-AUDI-06`, `REQ-AUDI-07`, `REQ-AUDI-05`
- **Root Cause:** `audio_filename()` (`audio.py:79-83`) hashes `f"{voice_id}|{kind}|{tts_text}"` without verb separability; `cli.py:365` and `export_apkg.py:754` pass bare `item.tts_word`; `_qwen3_synthesize_with_qa()` (`audio.py:507`) hashes `base_seed` without separability and feeds identical bare text to Qwen3-TTS with no stress cue. `verify.py` has no distinct-filename check for dual-separability pairs.
- **Verified Impact:**
  1. **`umgehen|verb|insep`** (`#1603`, `ʊmˈɡeːən`, "to avoid") & **`umgehen|verb|sep`** (`#2988`, `ˈʊmɡeːən`, "to deal with") **COLLIDE** on **`ag5k_w_5d3c167c3d51.mp3`**. Additionally, `#2988 umgehen|verb|sep` ships `ExampleDE = 'Wir müssen dieses Problem gemeinsam umgehen.'` (`ag5k_s_022199a28e59.mp3`) — missing required `mit` (`mit diesem Problem umgehen`), expressing inseparable "bypass"!
  2. **`wiederholen|verb|insep`** (`#2645`, `ˌviːdɐˈhoːlən`, "to repeat") & **`wiederholen|verb|sep`** (`#4718`, `ˈviːdɐˌhoːlən`, "to bring back") **COLLIDE** on **`ag5k_w_524c3facc7b7.mp3`**.
  3. **`überlegen|verb|insep`** (`#1867`, `sich überlegen.`, `ag5k_w_a6a9ae6b07f3.mp3`) vs **`überlegen|verb|sep`** (`#3411`, `überlegen.`, `ag5k_w_2a3eb3843d47.mp3`) avoided collision only accidentally because `insep` is reflexive (`sich `).
  4. **`übersetzen`** currently has only `übersetzen|verb|insep` (`#2189`, `ag5k_w_e6b574f58602.mp3`) in `plan_5000.json`; adding `übersetzen|verb|sep` will immediately collide.
- **Remediation Spec:** Include `separability` (`"sep"` / `"insep"` / `""`) in `audio_filename()` and `base_seed`. For dual-separability pairs (`umgehen`, `wiederholen`, `überlegen`, `übersetzen`, and any verb lemma with both `sep`/`insep` entries), synthesize distinct word clips using prosodic context/carrier-sliced or stress-verified generation (verifying acoustic syllable-energy/pitch peak on prefix for `sep` vs stem for `insep` + human spot-check), fix `#2988 umgehen|verb|sep` `ExampleDE` (`mit diesem Problem ... umgehen`), and enforce distinct word MP3 filenames for all dual-separability pairs in `verify.py`.

#### F04: Incomplete audio cache keys in `audio_filename()` and `calibrate_qwen3_gain()` (`H5.3`)
- **Vote:** 3/3 Confirmed | **Blind Discovery:** 3/3 | **Requirements:** `REQ-AUDI-07`, `REQ-CODE-01`
- **Root Cause:**
  1. `audio_filename()` (`audio.py:79-83`) hashes only `f"{voice_id}|{kind}|{tts_text}"`, omitting 4 of 6 mandatory `REQ-AUDI-07` dimensions: **`separability`**, **`model_id`**, **`tempo`**, and **`ref_audio_hash`**.
  2. `calibrate_qwen3_gain()` (`audio.py:560-564`) and `generate_qwen3_audio_batch()` (`audio.py:679-684`) omit `ref_audio_hash`, use permissive `.get("model", model_id)` / `.get("tempo", tempo)` defaults that match missing keys, write `gain_calibration.json` non-atomically (`write_text()` at lines 240 & 616), and allow `cli.py --limit N` (`cli.py:357` -> `audio.py:712-714`) to calibrate on tiny slices and permanently poison `gain_calibration.json`.
- **Remediation Spec:** Update `audio_filename()` to hash all 6 fields: `f"{voice_id}|{model_id}|{tempo:.3f}|{ref_audio_hash[:12]}|{kind}|{separability}|{tts_text}"` (keeping ASCII `ag5k_{w|s}_<sha256[:12]>.mp3`). Validate `gain_calibration.json` strictly on `(voice_id, model_id, tempo, ref_audio_hash, target_mean_db, sample_count >= 16)` with atomic `.tmp` + `os.replace()`, and calibrate over a fixed stratified seed sample rather than `items[:limit]`.

#### F05: `prepare_tts_text()` appends duplicate trailing periods after closing quotation marks (`H5.3`)
- **Vote:** 3/3 Confirmed | **Blind Discovery:** 3/3 | **Requirements:** `REQ-AUDI-08`
- **Root Cause:** `audio.py:74-75` (`if ensure_period and text and text[-1] not in ".!?": text += "."`) ignores closing quotes/brackets (`“”"»«’') ]`) and Unicode ellipsis `…`.
- **Verified Impact (2 shipped sentences out of 5,157):**
  1. `#0071 ja|intj|` (`ag5k_s_8fc83d3a1499.mp3`): `'„Kommst du mit?“ „Ja!“'` -> **`'„Kommst du mit?“ „Ja!“.'`**
  2. `#1310 nein|intj|` (`ag5k_s_f2287db6eef9.mp3`): `'„Kommst du mit?“ – „Nein, ich kann nicht.“'` -> **`'„Kommst du mit?“ – „Nein, ich kann nicht.“.'`**
- **Remediation Spec:** Strip trailing closing quotes/brackets (`text.rstrip('„“”"»«’\')]')`) before checking terminal `.!?…`; also unescape HTML entities before stripping tags (or strip only safe tags) and strip/reject control chars. Regenerate both MP3s.

#### F06: Qwen3 reference voice not reproducible from a fresh clone (`H5.1`)
- **Vote:** 3/3 Confirmed | **Blind Discovery:** 3/3 | **Requirements:** `REQ-AUDI-09`
- **Root Cause:** `.gitignore:2,12` excludes `data/` and `*.wav`. `git ls-files` contains **0** tracked reference voice or VoiceDesign files. No VoiceDesign `instruct` prompt, seed, or generation script exists anywhere in git history or `repo/data/`. `audio.py:703-707` performs zero SHA-256 verification and does not pin the HF model revision.
- **Verified Local Reference Assets (`repo/data/voices/`):**
  - `qwen3_ref_b1_teacher.wav`: `181,892` B (24 kHz mono 16-bit PCM, `3.788 s`), SHA-256 `a30dc755fc6e20afe0a75aa260d9b1806f8dedee46a258a673553627a0037dda`.
  - `qwen3_ref_b1_teacher.txt`: `67` B (`"Das ist eine schwere Entscheidung, aber ich mache das Fenster auf.\n"`), SHA-256 `9eb9aae72a2f00cbc66e720198cbb800f1ad9c288bcbaf8686f4535a6f147301`.
- **Remediation Spec:** Track the 178 KiB synthetic CC BY-SA 4.0 reference clip + `.txt` under `assets/voices/` (un-ignoring `assets/voices/qwen3_ref_b1_teacher.wav`) alongside a reproducible `scripts/design_reference_voice.py` documenting the VoiceDesign model revision (`f90d617701d9f7f4ca499291e0b57f2b3c2fd2ee`), `instruct` prompt, and seed; verify expected SHA-256 checksums on load in `audio.py` and pin `Base-8bit` commit revision (`e7dd0585652209fa0d7783659aad4e8a324de11c`).

#### F07: CLI, audio, and packaging defaults & help text target optional GPL Piper fallback instead of shipped Qwen3 voice (`H5.3`)
- **Vote:** 3/3 Confirmed | **Blind Discovery:** 3/3 | **Requirements:** `REQ-CODE-03`, `REQ-LIC-03`, `REQ-LIC-04`
- **Locations:** `cli.py:326-330,355` (`generate-audio --backend` defaults to `"piper"`), `cli.py:427,461-463` (`package-apkg` defaults to Piper `DEFAULT_AUDIO_DIR` & `DEFAULT_VOICE_PATH.stem`), `audio.py:1,21,79,391` (`audio_filename` defaults `voice_id=DEFAULT_VOICE_PATH.stem`), `export_apkg.py:669-670,682-684,898-907` (`package_clean_apkg` & `render_preview_html` default to Piper).
- **Remediation Spec:** Flip defaults and help text across `cli.py`, `audio.py`, and `export_apkg.py` to Qwen3 (`backend="qwen3"`, `DEFAULT_QWEN3_AUDIO_DIR`, `DEFAULT_QWEN3_VOICE_ID`, `DEFAULT_QWEN3_MODEL_ID`, `DEFAULT_QWEN3_TEMPO`), keeping Piper strictly opt-in (or removed pending Ticket #10 licensing verdict).

### 4.3 Pipeline QA, Acoustic Clipping, Loudness & Verification Gate Defects

#### F08: 19 ungrammatical `tts_word` inputs baked into shipped word MP3s
- **Vote:** 3/3 Confirmed | **Blind Discovery:** 3/3 | **Requirements:** `REQ-AUDI-05`, `REQ-CARD-02`
- **Root Cause:** `wiktionary.py:1149-1161` (`format_display_word()`) ignores `morph["definite_nom"]` on adjectival nouns and trusts singular `n`/`m` gender on 3 true plural-only nouns (matching Ticket #4 H1.1/H1.3 handoff).
- **Verified Impact (19 shipped word MP3s — dynamically derived in `C05`):**
  - **16 definite adjectival nouns (`der ...er.` / `das ...es.` instead of weak `-e`):**
    `#1163 Deutscher` (`ag5k_w_5d2f02edfffb.mp3`), `#1424 Neues` (`ag5k_w_dd420de14c98.mp3`), `#1783 Vorsitzender` (`ag5k_w_3ea1c3aa941f.mp3`), `#2045 Zweiter` (`ag5k_w_c6bfb804b917.mp3`), `#2213 Beamter` (`ag5k_w_10be4d4ce077.mp3`), `#3377 Einzelner` (`ag5k_w_2bb47473f454.mp3`), `#3492 Erster` (`ag5k_w_d4c16ea4d028.mp3`), `#3574 Toter` (`ag5k_w_c3d52e8f271b.mp3`), `#3758 Gleiches` (`ag5k_w_51eaa55d0925.mp3`), `#3867 Bestes` (`ag5k_w_6277c8bfc009.mp3`), `#4010 Grüner` (`ag5k_w_f334226231a4.mp3`), `#4292 Abgeordneter` (`ag5k_w_f2992fcb206f.mp3`), `#4481 Gutes` (`ag5k_w_3f9af5486147.mp3`), `#4571 Betroffener` (`ag5k_w_ad5e7b089ac0.mp3`), `#5006 Verantwortlicher` (`ag5k_w_c5abeda4607e.mp3`), `#5073 Bester` (`ag5k_w_8dfe47e2631b.mp3`). *(9 of these 16 were also auto-corrected by Whisper T1 in `C08`!)*
  - **3 plural-only nouns synthesized with wrong singular articles (`der`/`das` instead of `die`):**
    `#0475 Daten|noun|n` (`das Daten.`, `ag5k_w_7bb475812976.mp3`), `#3316 Menschenrechte|noun|n` (`das Menschenrechte.`, `ag5k_w_318513871c00.mp3`), `#4888 Stadtwerke|noun|m` (`der Stadtwerke.`, `ag5k_w_6e4bf3c4f34d.mp3`).
- **Remediation Spec:** Fix `format_display_word()` / `format_tts_word()` per Ticket #4 remediation, update Card Source YAML, and regenerate all 19 word MP3s.

#### F09: Qwen3 QA-failed clips silently persisted as valid cached MP3s, hidden from CLI exit status, `status.json` resets on resume, and `NaN` bypasses `rms < 0.008`
- **Vote:** 3/3 Confirmed | **Blind Discovery:** 3/3 | **Requirements:** `REQ-AUDI-01`, `REQ-CODE-01`
- **Root Cause:**
  1. When all 4 attempts fail `check_qwen3_qa()`, `generate_qwen3_audio_batch()` (`audio.py:741-763`) still encodes and writes `best_audio` to `out_path` without recording an error — subsequent runs treat it as a valid cached MP3 (`size > 500`), and `cli.py:412-420` neither displays `flagged_clips`/`retried_clips` nor exits non-zero.
  2. `status.json` (`audio.py:693-694,781-804`) overwrites cumulative counters with per-run totals (confirmed in `data/audio_cache_qwen3_080x/status.json`: `generated: 86, skipped: 10203, retried_clips: 0, flagged_clips: 0`, erasing history for the first 10,203 clips).
  3. `check_qwen3_qa()` (`audio.py:466-472`) omits `np.isfinite(audio).all()`; an all-`NaN` array evaluates `nan < 0.008 == False` and returns `(True, "ok", ...)`.
- **Remediation Spec:** Never persist QA-failed clips to the production cache path (write to `qa_rejected/` and record in `stats["errors"]` -> non-zero CLI exit); add `np.isfinite(audio).all()`, peak-clipping, and active-RMS floor checks to `check_qwen3_qa()`; make `status.json` accumulate or record per-run history clearly.

#### F10: FFmpeg `alimiter=limit=0.95` omits `level=false`, auto-leveling peaks right back to `0.00 dBFS`
- **Vote:** 3/3 Confirmed | **Blind Discovery:** 1/3 (confirmed 3/3 in Phase 3 via live FFmpeg + `acoustics.jsonl`) | **Requirements:** `REQ-AUDI-01`, `REQ-CODE-01`
- **Root Cause:** `audio.py:115` and `data/generate_qwen3_audio.py:124` pass `"alimiter=limit=0.95"` without `:level=false`. FFmpeg's `alimiter` defaults `level=true` (auto-level), multiplying output by `1/0.95` (+0.45 dB) back to `0.00 dBFS`, causing digital full-scale clipping after lossy 32 kbps MP3 encoding.
- **Verified Impact (`C02`):** **33** shipped MP3s have samples `>= 0.99`, and **14** sentence MP3s hit `>= 0.999` (**12** at exact `1.000000` / `0.00 dBFS`): `gefährden` (5 samples), `Verpackung` (4), `Kloster` (3), `flexibel` (3), `informieren` (2), `tanken`, `handeln`, `stunden`, `abwarten`, `spannen`, `Leistung`, `messen`, plus `verwechseln` & `Auslieferung` (`0.999969`).
- **Remediation Spec:** Change `audio.py:115` to `"alimiter=limit=0.95:level=false"` (verified via `ffmpeg` to cap peaks cleanly at `-0.4 dBFS`). Re-encode/regenerate at minimum the 14 clipped (`>= 0.999`) / 33 hot (`>= 0.99`) MP3s (or all regenerated clips under the new `REQ-AUDI-07` cache key).

#### F11: `> 500 B` guard passes pure silence, `verify.py` retains 98% slack & blind spots, and no local ASR module exists in `src/anki_german/`
- **Vote:** 3/3 Confirmed | **Blind Discovery:** 3/3 | **Requirements:** `REQ-AUD-07`, `REQ-AUDI-01`..`REQ-AUDI-06`, `REQ-ROOT-10`, `REQ-CODE-01`
- **Root Cause & Verified Evidence:**
  1. Because `_encode_pcm_to_mp3` appends 190 ms padding (`adelay=40,apad=0.15`) + MP3 headers, **0.01s of pure silence encodes to 539 B** (`C06`), bypassing the `<= 500` B guards in `audio.py:155,280,329,668`, `export_apkg.py:727`, and `verify.py:111`.
  2. `verify.py:73-74` retains `min_example_rate=0.98` and `min_quote_rate=0.98`, violating `REQ-AUD-07` (zero-slack 100% pass).
  3. `verify.py` performs zero MP3 decodability/acoustic checks (RMS, clipping, duration), zero dual-separability distinct-filename checks (`REQ-AUDI-06`), zero recomputed `[sound:...]` hash-parity checks (`REQ-AUDI-07`), zero unindexed extra-ZIP-entry checks, zero duplicate `CanonicalKey` checks (`verify.py:251`), and checks `cards.due` topological order only on Recognition (`ord == 0`), omitting Production (`ord == 1`, `verify.py:167-168,334-346`, `REQ-ROOT-10`).
  4. No local MLX German ASR verification module (`REQ-AUDI-02`..`04`) exists yet in `src/anki_german/`.
- **Remediation Spec:** Set `min_example_rate=1.0` and `min_quote_rate=1.0` in `verify.py`; add MP3 decode + acoustic gate (RMS floor, peak `< 0.999`, duration bounds), dual-separability distinct-MP3 gate, `[sound:...]` hash-parity & extra-ZIP checks, Production `cards.due` topological check; integrate `audit_audio_asr.py`'s local MLX Whisper verification loop into `anki-german verify-audio` / `verify-pr` (`REQ-CODE-08`).

#### F12: Untracked diverged generator `data/generate_qwen3_audio.py`, 87 cache-dir orphans, `OMP_NUM_THREADS` ordering & stale `mx.clear_cache()` comment
- **Vote:** 3/3 Confirmed | **Blind Discovery:** 3/3 | **Requirements:** `REQ-CODE-01`, `REQ-CODE-02`
- **Verified Evidence:**
  1. Shipped MP3s were generated by untracked `repo/data/generate_qwen3_audio.py` (hardcoded absolute local `REPO_ROOT` path at line 30, `adelay=40|40` vs `adelay=40`, `calibrate_gain` ignoring `model`/`tempo` and hardcoding `DEFAULT_TEMPO`, non-atomic `status.json` write).
  2. `data/audio_cache_qwen3_080x/` holds `10,376` MP3s vs `10,289` bundled = **87 orphan MP3s** (`43` word + `44` sentence from earlier builds; `0` orphans in `.apkg`).
  3. `audio.py:263-266` sets `os.environ.setdefault("OMP_NUM_THREADS", "1")` *after* `_import_piper_voice()` (too late if ONNX Runtime initializes threadpools on import).
  4. `audio.py:767` and `docs/TECHNICAL.md:274` claim `mlx-audio 0.6.9`'s `_generate_icl` omits `mx.clear_cache()`, whereas installed `mlx-audio==0.6.9` (`qwen3_tts.py:2502,2506,2567`) already calls `mx.clear_cache()` on all exit paths (stale comment/doc per `REQ-CODE-02`).
- **Remediation Spec:** Retire `data/generate_qwen3_audio.py` in favor of `anki-german generate-audio`; add `--prune-orphans` cache hygiene option; move `OMP_NUM_THREADS` before `_import_piper_voice()`; update stale `mx.clear_cache()` comment/doc; use `f"atempo={tempo:.4g}"` instead of `:.2f` (`audio.py:111`).

#### F16: Acoustic loudness outlier (`#4044 sexy|adj|` at `-33.63 dBFS`, 13.0 dB below word median)
- **Vote:** 3/3 Confirmed | **Blind Discovery:** 1/3 (confirmed 3/3 in Phase 3 via `acoustics.jsonl`) | **Requirements:** `REQ-AUDI-01`, `REQ-CODE-01`
- **Verified Evidence:** Word `rms_dbfs` across 5,153 clips has median `-20.63 dBFS` (SD `2.80 dB`). `#4044 sexy|adj|` (`ag5k_w_68ccc85120fa.mp3`) sits at **`rms_dbfs = -33.63 dBFS`** (4.65 SD / 13.0 dB below word median; `active_rms_dbfs = -31.53 dBFS`; `peak_dbfs = -15.67 dBFS`), perceptibly >2x quieter than neighboring cards. Five additional word clips sit between `-30.94` and `-30.04 dBFS` (`strikt`, `krass`, `skeptisch`, `eigens`, plus `vor` which also fails ASR under `F13`). `check_qwen3_qa()`'s `rms < 0.008` (`-41.9 dBFS`) floor is far too loose.
- **Remediation Spec:** Raise `check_qwen3_qa()` minimum active-RMS floor (e.g., `active_rms_dbfs >= -29.0 dBFS` / `rms >= 0.025` for words, `>= -26.0 dBFS` for sentences) and regenerate `#4044 sexy|adj|` (and re-check the 4 `-30..-31 dBFS` clips).

### 4.4 100% Local German ASR-Confirmed Speech Defects (`REQ-AUDI-03`..`REQ-AUDI-05`)

#### F13: ASR-confirmed word MP3 pronunciation, garble, truncation & English-accent defects
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-AUDI-03`, `REQ-AUDI-05`
- **Verified Evidence:** Across all 5,153 word MP3s (`C08`), `48` clips failed both primary Turbo (`0.80x`) and 32-layer V3 (`0.80x`) after removing exact matches, Swiss `ss` artifacts, strict/regional homophones, Duden spacing doublets, adjectival-noun input bugs, article liaison artifacts, and `1.25x`-cleared clips — plus **1** missed candidate (`#1638 elf`) where T1 matched `'11.'` while V3 and V3-125x both heard `'es.'`. All 3 verifiers independently separated these into three clear operational tiers:

  - **Tier 1 — High-Confidence Confirmed TTS Speech Defects (35 clips — MUST regenerate & ASR-verify):**
    | # | Card | MP3 Filename | Expected | Turbo (0.80x) | V3 (0.80x) | V3 (1.25x) | Defect Type |
    | ---: | --- | --- | --- | --- | --- | --- | --- |
    | 1 | `#0041 vor\|prep\|` | `ag5k_w_4ab21acea346.mp3` | `vor.` | `Four.` | `fuhr.` | `fuhr.` | Wrong vowel `/uː/` + quiet (`-30.0 dB`) |
    | 2 | `#0056 immer\|adv\|` | `ag5k_w_fdac0a27a6f8.mp3` | `immer.` | `Emma` | `Emma.` | `Emma.` | Wrong vowel `/ɪ/ -> /ɛ/` |
    | 3 | `#0167 tun\|verb\|insep` | `ag5k_w_41736e6d4ec8.mp3` | `tun.` | `Ton` | `ton` | `Ton.` | Wrong vowel `/uː/ -> /oː/` |
    | 4 | `#0384 paar\|det\|` | `ag5k_w_19d043313369.mp3` | `paar.` | `带` | `pa.` | `pa.` | Garble (only non-Latin CJK hit) |
    | 5 | `#0392 zehn\|num\|` | `ag5k_w_c76fa12d9d5c.mp3` | `zehn.` | `Szen` | `sehen.` | `sehen.` | Lost initial `/t/` affricate |
    | 6 | `#0438 meist\|adv\|` | `ag5k_w_d4be60cff317.mp3` | `meist.` | `Mais` | `m.` | `m.` | Dropped final `/t/` / collapsed |
    | 7 | `#0722 zählen\|verb\|insep` | `ag5k_w_79811acb51fe.mp3` | `zählen.` | `Zehn.` | `zehn` | `sehen.` | Dropped `/l/` syllable |
    | 8 | `#0812 Schluss\|noun\|m` | `ag5k_w_ab82fead3f63.mp3` | `der Schluss.` | `Der Schloss` | `Der Schloss` | `Der Schloss` | Wrong vowel `/ʊ/ -> /ɔ/` |
    | 9 | `#0977 schicken\|verb\|insep` | `ag5k_w_e016d3143d91.mp3` | `schicken.` | `Schickmann.` | `Segment!` | `Seg.` | Severe garble |
    | 10 | `#1133 fort\|adv\|` | `ag5k_w_b90c2c191e6e.mp3` | `fort.` | `Fahrt` | `Fahrt!` | `f.` | Wrong vowel `/ɔ/ -> /aː/` |
    | 11 | `#1375 vorne\|adv\|` | `ag5k_w_205fa3efe8a9.mp3` | `vorne.` | `Faune` | `Fahne!` | `Fahne!` | Wrong vowel / dropped `/r/` |
    | 12 | `#1797 einst\|adv\|` | `ag5k_w_b7daee5ea179.mp3` | `einst.` | `1.` | `eins` | `eins` | Dropped final `/t/` |
    | 13 | `#2212 Mühe\|noun\|f` | `ag5k_w_3fa26cd4735a.mp3` | `die Mühe.` | `Die Mür` | `die Myrrhe` | `Die Myrrhe` | Intrusive `/ʁ/` garble |
    | 14 | `#2506 hell\|adj\|` | `ag5k_w_4c63f3bbc4c1.mp3` | `hell.` | `Hey!` | `how` | `he` | Severe garble / dropped `/l/` |
    | 15 | `#2620 Gruß\|noun\|m` | `ag5k_w_5828e67a78d8.mp3` | `der Gruß.` | `Der Gross` | `der Gross.` | `Der Gr.` | Wrong vowel `/uː/ -> /oː/` (also `F14`) |
    | 16 | `#2783 Regie\|noun\|f` | `ag5k_w_022c2d993204.mp3` | `die Regie.` | `Dirigi.` | `dir.` | `dir.j.` | Severe garble |
    | 17 | `#2835 glatt\|adj\|` | `ag5k_w_2868b5423e43.mp3` | `glatt.` | `Blatt.` | `platt.` | `platt.` | Wrong initial consonant `/g/ -> /b,p/` |
    | 18 | `#2851 Schirm\|noun\|m` | `ag5k_w_b266341fd3b4.mp3` | `der Schirm.` | `Täschöm.` | `Tessium` | `Testschirm!` | Severe garble |
    | 19 | `#2984 Autorin\|noun\|f` | `ag5k_w_11d9a41debb2.mp3` | `die Autorin.` | `Die Autoren` | `Die Autoren` | `Die Autoren` | Wrong suffix `-in -> -en` |
    | 20 | `#3011 Schuh\|noun\|m` | `ag5k_w_b63610d52e57.mp3` | `der Schuh.` | `Tesshu` | `Tischu` | `Tischu` | Severe garble |
    | 21 | `#3047 allzu\|adv\|` | `ag5k_w_5d68a9c2416e.mp3` | `allzu.` | `Also.` | `Also.` | `Also.` | `/alt͡suː/ -> /alzoː/` |
    | 22 | `#3048 unterliegen\|verb\|insep` | `ag5k_w_3e2a817ac69c.mp3` | `unterliegen.` | `Unterlegen.` | `unterlegen.` | `Unterlegen!` | Wrong verb vowel `/iː/ -> /eː/` |
    | 23 | `#3264 mischen\|verb\|insep` | `ag5k_w_a033fc63222a.mp3` | `mischen.` | `Mission` | `missen` | `missen.` | `/ʃ/ -> /s/` or English `mission` |
    | 24 | `#3523 Van\|noun\|m` | `ag5k_w_015cb92803e3.mp3` | `der Van.` | `Der Wahn` | `der Wahn.` | `der Wahn.` | Wrong vowel `/vaːn/` for `/vɛn/` |
    | 25 | `#3827 beinhalten\|verb\|insep` | `ag5k_w_71dd8c544931.mp3` | `beinhalten.` | `Bein halten.` | `Bein halten.` | — | Compound misparse `/baɪ̯n/` vs `/bəˈʔɪn/` |
    | 26 | `#4106 entkommen\|verb\|insep` | `ag5k_w_821929c40e13.mp3` | `entkommen.` | `and common.` | `and common.` | `and kommen.` | English-accent artifact |
    | 27 | `#4161 Chip\|noun\|m` | `ag5k_w_33043b4095ea.mp3` | `der Chip.` | `Dead Ship` | `Dead Ship.` | `Dead Ship` | Severe garble + English accent |
    | 28 | `#4228 Lee\|noun\|f` | `ag5k_w_871d4f452103.mp3` | `die Lee.` | `Die Lie.` | `die Lieh.` | `Dili` | English `/liː/` for German `/leː/` |
    | 29 | `#4464 German\|noun\|n` | `ag5k_w_c0d350365415.mp3` | `das German.` | `Das Gärmen.` | `Das Germen.` | `Das Germen.` | English stress/vowel for `/ɡɛʁˈmaːn/` |
    | 30 | `#4533 inner\|adj\|` | `ag5k_w_a7ff67c58989.mp3` | `inner.` | `Enna.` | `n` | `n` | Wrong vowel / collapsed |
    | 31 | `#4902 Kieler\|noun\|m` | `ag5k_w_d1a0a08e82fe.mp3` | `der Kieler.` | `Tequila` | `Tequila.` | `Tequila` | Severe garble (`der Kieler` -> `Tequila`) |
    | 32 | `#4989 sprich\|particle\|` | `ag5k_w_ff3e08dc8b94.mp3` | `sprich.` | `Sprech!` | `Sprech!` | `Sprech!` | Wrong vowel `/ɪ/ -> /ɛ/` + quiet (`-28.4 dB`) |
    | 33 | `#5035 Watt\|noun\|n` | `ag5k_w_4639c9500721.mp3` | `das Watt.` | `Das ward.` | `Das war's.` | `Das war's.` | Garbled coda `/t/` |
    | 34 | `#5119 My\|noun\|n` | `ag5k_w_e1a4d628b2b7.mp3` | `das My.` | `Das Mai.` | `Das Mai.` | `Das Mai.` | English `/maɪ̯/` for German μ `/myː/` (also `F14`) |
    | 35 | `#5142 Button\|noun\|m` | `ag5k_w_28424839f234.mp3` | `der Button.` | `Tabaten.` | `Tabakken.` | `Zerbaten!` | Severe garble |

  - **Tier 2 — Likely Articulation / Monosyllable Defects (8 clips — spot-check & regenerate):**
    `#0002 und` (`ag5k_w_848346fba39b.mp3`: `On.`/`un.`, dropped `/t/`, 0.57s), `#0009 zu` (`ag5k_w_7dc1eedabd84.mp3`: `So.`/`z.`, `-28.8 dB`), `#0196 gar` (`ag5k_w_b604864605e0.mp3`: `K.`/`g.`/`k.`), `#0378 froh` (`ag5k_w_739400741952.mp3`: `Fro`/`fu`/`fuhr.`), `#0688 Start` (`ag5k_w_12da8b84ed79.mp3`: `Der Staat.` x3), `#1574 vierte` (`ag5k_w_75cad94090eb.mp3`: `Vierter.`/`v.`), `#3421 nahen` (`ag5k_w_4f18ce180bd6.mp3`: `Naan`/`nan`), PLUS `#1638 elf` (`ag5k_w_b97dad82ca54.mp3`, from `v3_only_t1_digit_match`: T1=`11.`, **V3=`es.`, 125x=`es.`**).
  - **Tier 3 — Low-Likelihood Isolated-Word ASR Edge Cases (6 clips — listen before regenerating):**
    `#0005 im` (`m`), `#0174 ob` (`Up.`/`op.` = `[ɔp]`), `#1861 Haar` (`Das H.`), `#2611 leihen` (`Laien` [exact homophone] / `Lion`), `#3173 schief` (`Sheaf`/`chief` = `[ʃiːf]`), `#5016 bar` (`Ba`/`ba`).
- **Remediation Spec:** Regenerate all 35 Tier-1 + 8 Tier-2 word MP3s using Qwen3-TTS with different deterministic retry seeds (or phonetic/carrier prompting for loanwords `Van`, `Chip`, `Button`, `Lee`, `German`, `My`, and `beinhalten`), gating every regenerated clip on 100% local ASR pass before acceptance! *(Note: several entries such as `My`, `German`, `Kieler`, `Lee`, `Van` may also be pruned/re-scoped by Ticket #5/#6 lexicon remediation — regenerate only cards surviving into final `deck/cards/*.yaml`.)*

#### F14: ASR-confirmed sentence MP3 pronunciation, score-misread, and slurring defects
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-AUDI-04`, `REQ-AUDI-05`
- **Verified Evidence:** Across all 5,136 sentence MP3s (`C09`), `21` clips landed in `confirmed_both_asr_mismatch`, splitting cleanly into **12 unanimous confirmed TTS speech defects** + **1 borderline (`#4216 House`)** (with 7 belonging to `F15` source text typos and 1 benign colloquial `#4328 ma`):

  | # | Card | MP3 Filename | Expected `ExampleDE` (plain) | ASR (T1 / V3 / 125x) | Defect Type |
  | ---: | --- | --- | --- | --- | --- |
  | 1 | `#1212 zugleich\|adv\|` | `ag5k_s_93e36fa2d34a.mp3` | `Ich kann nicht zugleich essen und sprechen.` | `sogleich` / `so gleich` / `so gleich` | Mispronounced target word `zugleich` |
  | 2 | `#1257 verzichten\|verb\|insep` | `ag5k_s_f13fc1e4dfde.mp3` | `Ich verzichte heute auf den Nachtisch.` | `Nachttisch` x3 | Minimal pair vowel/geminate error (`Nachtisch` -> `Nachttisch`) |
  | 3 | `#2370 Ausgleich\|noun\|m` | `ag5k_s_9e82c36abfe5.mp3` | `Das Tor zum 2:2 war der perfekte Ausgleich.` | `2.02` / `2.02.` / `2.02.` | Score `2:2` read as clock time (`2 Uhr 2`) instead of `zwei zu zwei` |
  | 4 | `#2850 Block\|noun\|m` | `ag5k_s_39d85391bdc4.mp3` | `Ich schreibe eine Notiz auf den Block.` | `auf dem Blog` x3 | Wrong spoken case (`den` -> `dem`) |
  | 5 | `#3966 Kai\|noun\|m` | `ag5k_s_35ac33c0632a.mp3` | `Das Schiff legt am Kai an.` | `liegt am Kai an` x3 | Wrong verb vowel (`legt` -> `liegt`) |
  | 6 | `#4235 Nagel\|noun\|m` | `ag5k_s_c4bc4a8da796.mp3` | `Ich muss den Nagel mit dem Hammer in die Wand schlagen.` | `Ich musste Nagel` x3 | Slurred/dropped article `den` |
  | 7 | `#4479 First\|noun\|m` | `ag5k_s_b14d0a6e3726.mp3` | `Die Katze läuft vorsichtig über den First des Hauses.` | `über den Först` x3 | English-accent `"first"` on target German `First` |
  | 8 | `#4735 Fass\|noun\|n` | `ag5k_s_bac6d1f1bae9.mp3` | `Der Winzer füllt den Wein in ein großes Fass.` | `den Weinen ein` x3 | Slurred/dropped preposition `in` |
  | 9 | `#4862 basteln\|verb\|insep` | `ag5k_s_4a48bf0e1ba5.mp3` | `Die Kinder basteln im Kindergarten schöne Grußkarten.` | `schöne Grosskarten` x3 | Wrong vowel `Gruß -> Gross` (same as `#2620`) |
  | 10 | `#4898 Harz\|noun\|n` | `ag5k_s_309cbf145249.mp3` | `Das Harz der Kiefer klebt an meinen Fingern.` | `Das Herz der Kiefer` x3 | Wrong vowel on target word `Harz -> Herz` |
  | 11 | `#4932 Major\|noun\|m` | `ag5k_s_236ced336cb7.mp3` | `Der Major befehligt die gesamte Kompanie.` | `befehle ich` x3 | Garbled verb / dropped `-t` |
  | 12 | `#5119 My\|noun\|n` | `ag5k_s_4bd4d5a477a5.mp3` | `Das My ist der zwölfte Buchstabe im griechischen Alphabet.` | `Das Mai` x3 | English-accent `/maɪ̯/` on target μ `/myː/` |
  | 13* | `#4216 House\|noun\|m` *(borderline)* | `ag5k_s_d83474572a86.mp3` | `Ich liebe es, zu House zu tanzen.` | `zu Hause` x3 | Spot-check for added schwa `-e` vs Whisper LM prior |

- **Remediation Spec:** Add sports-score expansion (`\b(\d+):(\d+)\b` -> `"{a} zu {b}"` when not a clock time / or spell `"zwei zu zwei"` in Card Source YAML for `#2370 Ausgleich`); regenerate all 12 confirmed (+ spot-check `#4216 House`) sentence MP3s with ASR-gated retries until `WER = 0.0`.

#### F15: ASR-surfaced & `.apkg`-verified ungrammatical/typo `ExampleDE` source texts (handoff to #8 + audio regen)
- **Vote:** 3/3 Confirmed | **Requirements:** `REQ-CARD-06`, `REQ-AUDI-05`
- **Verified Impact (11 cards — 9 surfaced by ASR + 2 verified directly in `.apkg`; regenerate sentence MP3s after Card Source YAML text fixes):**
  - 7 from `C09 confirmed_both_asr_mismatch`: `#0244 zweite` (`mein zweite Chance` -> `meine`), `#0557 dritte` (`mein dritte Kaffee` -> `dritter`), `#1783 Vorsitzender` (`Der Vorsitzender` -> `Der Vorsitzende`), `#2080 Bestand` (`Kaffebohnen` -> `Kaffeebohnen`), `#2663 Rund` (`Atleten` -> `Athleten` + bolds `Runde` instead of `Rund`), `#3426 nächster` (`Der nächster Zug` -> `Der nächste Zug`), `#4271 Buche` (`gepicktnickt` -> `gepicknickt`, causing TTS stutter `gepickt, Nickt.`).
  - 1 from `C09 homophone_or_doublet_variant`: `#0111 selbst` (`Das selbst der Chef weiß es.` — ungrammatical stray `Das`).
  - 1 from `C09 t1_only_v3_match`: `#2899 Fakt` (`Das ist eine bekannte Fakt.` — wrong feminine agreement for masculine `der Fakt`).
  - 2 `.apkg` text defects (matched `WER=0` in ASR): `#1517 Branche` (`IT- <b>Branche</b>` stray space after hyphen) and `#2129 West` (`der West` sharing `ag5k_s_c831d20a2d9f.mp3` with `Westen` and bolding `im <b>Westen</b>`).

#### F20: Stale `wblakecaldwell/anki-german` URLs in `.apkg` deck descriptions & brittle `"080x" in vid_lower` pace detection
- **Vote:** 3/3 Confirmed | **Blind Discovery:** 3/3 | **Requirements:** `REQ-LIC-06`, `REQ-CODE-01`
- **Locations:** `src/anki_german/export_apkg.py:70` (2 stale `wblakecaldwell/anki-german/blob/main/{LICENSE,NOTICE}.md` URLs embedded across all 3 deck descriptions in shipped `.apkg`) and `export_apkg.py:32` (`"080x" in vid_lower` substring check for `pace_note`).
- **Remediation Spec:** Update URLs to `wblakecaldwell/anki-german-roots-first` (coordinate with Ticket #10/#11) and pass explicit `tempo: float` to `_resolve_audio_attribution()`.

---

## 5. Contested Findings (2/3 — Escalated to Ticket #12)

**None (0 items).** All 20 docket items and all 4 prior hypotheses reached **3/3 unanimous consensus**.

---

## 6. Dismissed Findings (0/3 Unanimous Non-Defects — Excluded from Remediation)

| ID | Candidate | Vote | Evidence & Rationale |
| --- | --- | --- | --- |
| **F17** | Article+noun liaison ASR mismatches (`4` word clips: `die Version`->`Diversion`, `die Vision`->`Division`, `die Fusion`->`Diffusion`, `die Wiese`->`Devise`/`Divise`) | **0/3 Dismissed** | Normal duration (`0.79–1.26 s`) and loudness (`-17.4` to `-21.1 dBFS`). In isolated 2-word clips, unstressed `die` + labial `/v,f/` phonetically concatenates into high-frequency German `Di-/De-` words under Whisper. Not a confirmed TTS defect; keep in its own audited ASR liaison bucket (`_ARTICLE_NOUN_LIAISON_PAIRS`). |
| **F18** | `primeline` Whisper Swiss `ss` output (`74` words + `363` sentences matching 100% after `ß -> ss`) | **0/3 Dismissed** | Confirmed 100% ASR model tokenizer/training behavior: `primeline/whisper-large-v3*-german` emitted **0** `ß` characters across all 10,289 Turbo, 691 V3, and 117 V3-125x transcripts (`C10`). Not a TTS defect. Methodological caveat documented: `primeline` cannot audit long-vs-short vowel length on the single Swiss homograph `#1755 das Maß.` (`Das Mass`), though vowel-quality errors (`der Gruß` -> `Der Gross`) ARE caught. |
| **F19** | 2 long-internal-silence clips (`#0243 gerne` 820 ms; `#0071 ja` 720 ms) & 2 short-tail clips (`#2984 Autorin` sent 150 ms; `#2210 solange` word 170 ms) | **0/3 Dismissed** | `#0243 gerne` (`„Danke!“ – „Gerne!“, antwortete er.`) and `#0071 ja` (`„Kommst du mit?“ „Ja!“`) are natural two-speaker dialog pauses at `0.80x` pace (`#0071 ja` still regenerates under `F05` for duplicate `.`). `#2984 Autorin` sent and `#2210 solange` word have clean `apad=0.15` digital silence tails (`last_20ms_dbfs = -240.0`) and exact ASR transcripts. |

---

## 7. Script Verification Log (`REQ-AUD-05`, `docs/audit/scripts/audit_audio_asr.py`)

Three isolated verifiers independently read and executed `audit_audio_asr.py --analyze-only` against `german-5000-roots-first.apkg` and cached local JSONLs. Every defect they identified was patched and re-verified before finalizing the numbers above:

1. **Omitted JSON detail arrays (`v3_only_t1_ss_match`, `v3_only_t1_digit_match`):** All 3 verifiers caught that 6 clips were omitted from `audit_summary.json` detail lists, hiding `#1638 elf|num|` (`T1='11.'`, `V3='es.'`, `125x='es.'`). **Fixed:** every non-exact category (except `asr_swiss_ss_artifact`) is now exported transparently to JSON.
2. **Adjectival-noun precedence bug (`classify_word_clip`):** All 3 verifiers caught `t1_only_v3_match` running before `ungrammatical_input_adjectival_noun`, masking 3 adjectival nouns (`#2045 Zweiter`, `#3377 Einzelner`, `#3492 Erster`). **Fixed:** moved `ungrammatical_input_adjectival_noun` ahead of `t1_only_v3_match` (`6 -> 9`).
3. **Ordinal V3 match bug (`#2550 fünfte.`):** Verifier 1 caught `#2550 fünfte.` (`T1='Fünfter'`, `V3='5.'`, `125x='5.'`) overcounted in `confirmed_both_asr_mismatch`. **Fixed:** `t1_only_v3_match` and `slow_080x_cleared_at_125x` now call `is_digit_ordinal_only()`.
4. **Homophone allowlist tightening:** All 3 verifiers caught non-homophones (`in`/`ihn`, `im`/`ihm`, `nah`/`na`), missing exact IPA homophones (`es`/`s`, `leihen`/`laien`), and regional mergers (`Gewähr`/`Gewehr`, `jener`/`Jena`, `Bord`/`Board`). **Fixed:** purged `in`/`ihn` & `im`/`ihm`, added `es`/`s` & `leihen`/`laien`, and split `REGIONAL_OR_NEAR_HOMOPHONE_SETS` into its own audited bucket.
5. **Spacing whitelist cleanup:** All 3 verifiers caught duplicate `("extra zimmer", "extra zimmer")`, dead `("sodass", "so das")`, `("flüssig deutsch", "flüssigdeutsch")`, and single-span replacement. **Fixed:** word-boundary multi-span canonicalizer, `sodass`/`so das` handling, and separated `_ASR_PHRASE_FUSION_PAIRS` (`Morgen Sport`, `fremden Stadt`).
6. **Stale 690-vs-691 V3 cache gap:** Verifiers 2 & 3 caught `#2492 Event` missing from `asr_v3_second_opinion.jsonl`. **Fixed:** ran `--run-second-opinion` locally (1 clip, 1.5s -> `691 / 691`, V3=`'Das eventuell.'`).
7. **Other precision fixes:** True SHA-256 comparison in `C01` (`0` diffs), dynamic Wiktionary derivation of plural-only wrong-article nouns in `C05` (`Daten`, `Menschenrechte`, `Stadtwerke` — `0` hardcoded keys), full-field control-char scan in `C03`, pre-pad tail energy check + `statistics.median` in `C02`, fixed `hashlib.sha256` regex in `C06`, non-magic SHA-256 verification check in `C07`, and all-3-pass (`turbo`/`v3`/`v3_125`) anomaly scan in `C10`.

---

## 8. Implementation-Ready Regeneration Manifest & Cross-Ticket Handoffs

### Concrete Shipped MP3 Regeneration Scope (Pre-Lexicon-Pruning Deduplicated Counts)
- **Mandatory word MP3 regenerations:** `1` (`F01` `Event`) + `2` colliding pairs -> `4` distinct clips (`F03` `umgehen`/`wiederholen` + verify `überlegen`/`übersetzen`) + `19` (`F08` ungrammatical `tts_word`) + `35` Tier-1 (`F13`) + `8` Tier-2 (`F13` incl. `#1638 elf`) + `1` (`F16` `sexy`, plus optional 4 `< -30 dBFS`) = **~68 word MP3s** (before `REQ-AUDI-07` cache-key re-hash).
- **Mandatory sentence MP3 regenerations:** `1` (`F01` `Organisation`) + `1` (`F02` `bisschen`) + `1` (`F03` `umgehen|verb|sep`) + `2` (`F05` `ja`/`nein`) + `12` confirmed + `1` borderline (`F14`) + `11` (`F15` after `ExampleDE` fixes) + `14` clipped `>= 0.999` (`F10`, or global `alimiter=limit=0.95:level=false` re-encode) = **~43 sentence MP3s**.
- **Architecture alignment:** Under `REQ-AUDI-07` (new 6-dimension hash key) + `REQ-AUDI-09` (tracked reference voice) + `REQ-SRC-09` (Card Source YAML), `generate-audio` will automatically synthesize any modified/missing clips and run 100% local MLX German ASR + acoustic gating (`REQ-AUDI-01`..`05`) on every regenerated MP3 before packaging!

### Cross-Ticket Handoffs
- **To [Audit Wiktionary morphology compiler and noun/verb grammar](https://github.com/wblakecaldwell/anki-german-roots-first/issues/4) (closed):** Confirmed all 16 definite adjectival nouns + all 3 plural-only nouns (`das Daten.`, `das Menschenrechte.`, `der Stadtwerke.`) baked into shipped word MP3s (`F08`).
- **To [Audit lexicon selection, frequency folding, POS priority, and content taste](https://github.com/wblakecaldwell/anki-german-roots-first/issues/5) / [Audit LLM content, ExampleDE, disambiguation, card templates, and verify-release](https://github.com/wblakecaldwell/anki-german-roots-first/issues/8):**
  - `F02`: `#0715 bisschen` contains ASCII DEL `\x7f` (`m\x7fde`) because `enrich.py:537` only checks `ord(ch) < 32`.
  - `F03`: `#2988 umgehen|verb|sep` `ExampleDE` omits `mit` (inseparable usage).
  - `F15`: 11 broken/typo `ExampleDE` cards (`#0111 selbst`, `#0244 zweite`, `#0557 dritte`, `#1517 Branche`, `#1783 Vorsitzender`, `#2080 Bestand`, `#2129 West`, `#2663 Rund`, `#2899 Fakt`, `#3426 nächster`, `#4271 Buche`), plus `#2370 Ausgleich` (`2:2` -> `"zwei zu zwei"`).
  - `F11`: `verify.py` retains `0.98` slack (`REQ-AUD-07`) and skips Production `cards.due` topological verification (`REQ-ROOT-10`).
  - `F13`/`F14`: Several loanword/noise cards with English-accent/garble audio (`My`, `German`, `Kieler`, `Lee`, `Van`, `ma`) overlap with lexicon quality review.
- **To [Audit licensing, clean-room provenance, and git history](https://github.com/wblakecaldwell/anki-german-roots-first/issues/10) & [Audit documentation parity, charts, screenshots, and stale URLs](https://github.com/wblakecaldwell/anki-german-roots-first/issues/11):**
  - `F07`: Default CLI/API Piper fallback (`piper-tts`, GPL-3.0-or-later) violates `REQ-CODE-03` / `REQ-LIC-03`..`04`.
  - `F12`: Stale `mx.clear_cache()` claim in `docs/TECHNICAL.md:274` (`REQ-CODE-02`) and untracked `data/generate_qwen3_audio.py`.
  - `F20`: 2 stale `wblakecaldwell/anki-german` URLs in `export_apkg.py:70` baked into all 3 `.apkg` deck descriptions (`REQ-LIC-06`).
- **To [Triage Contested (2/3) findings and sign off on the v1.0 Remediation Spec](https://github.com/wblakecaldwell/anki-german-roots-first/issues/12):** **0 contested findings** from Ticket #9; all 17 confirmed defects are ready for remediation sign-off.
