# Local-AI Evaluation Workflow Runbook

Step-by-step operational guide for coding agents driving the 100% local evaluation framework ([ADR-0003](../adr/0003-local-cross-model-eval-framework.md)) and three-lane **Memory Hook** workflow ([ADR-0004](../adr/0004-multi-lane-memory-hooks.md)) on behalf of the maintainer without requiring manual CLI memorization.

All domain vocabulary follows [GLOSSARY.md](../../GLOSSARY.md): **Card Source**, **Golden Set**, **Cross-Model Judge**, **Judge Panel**, **Calibration Gate**, **Memory Hook**, **Grounded Hook**, **Vivid Scene**, and **Gender Anchor**.

## Non-Negotiable Guardrails

1. **100% local generation & judging:** Cloud/frontier coding agents write code, prompts, harnesses, and runbooks only. Never generate or score per-card deck outputs using cloud APIs — every generation and **Cross-Model Judge** / **Judge Panel** run executes against a local OpenAI-compatible server (`http://127.0.0.1:1234/v1` by default).
2. **Start every session with `eval status`:** Run `uv run anki-german eval status` first to inspect committed baselines (`evals/baselines/<task>.yaml`), recent immutable runs under `data/eval/`, calibration status, and the recommended next step.
3. **Immutable run folders & clean-room licensing:** Never hand-edit or commit `data/eval/` artifacts (gitignored). Commit only **Golden Sets** (`evals/golden/*.yaml`, referencing **Card Source** strictly by `canonical_key`) and promoted champion summaries (`evals/baselines/<task>.yaml`) under **CC BY-SA 4.0**; pipeline code under `src/` stays **MIT**.
4. **No uncalibrated or same-model gating:** Same-model judging is blocked by default (`--allow-self-judge` is diagnostic-only and is rejected during baseline promotion). A `(judge_model, judge_prompt_sha256)` pair must pass the **Calibration Gate** before gating automated pruning or baseline promotion.

---

## Decision Tree 1: First-Time Calibration Gate Setup

Run this once per `(judge_model, judge_prompt)` before trusting Layer 2 scores for pruning or baseline promotion.

```text
Start -> uv run anki-german eval status
  ├─ No Card Source baseline run yet?
  │    -> Run zero-LLM Card Source baseline (Step 1)
  ├─ No local candidate run yet?
  │    -> Run local candidate on Golden Set (Step 2)
  ├─ Candidate has no Cross-Model Judge / Judge Panel artifact?
  │    -> Score with Cross-Model Judge from a different model family (Step 3)
  ├─ No imported human ratings for that run?
  │    -> Generate static HTML rating sheet, hand path to maintainer, import JSON (Step 4)
  └─ Ratings imported -> Run Calibration Gate (Step 5)
       ├─ PASS (>= 80% Keep/Drop agreement OR Cohen's kappa >= 0.60, AND Spearman >= 0.70)
       │    -> Judge is calibrated; proceed to Decision Tree 2 / 3 / 4
       └─ FAIL
            -> Inspect confusion matrix & per-dimension Spearman scores;
               tighten --judge-prompt-file or swap Cross-Model Judge model;
               re-run Step 3 on the SAME frozen run (do NOT regenerate) and re-run Step 5
```

### Exact Commands

```bash
# 0. Inspect current state
uv run anki-german eval status

# 1. Zero-LLM Layer 1 baseline against committed Card Source (three canonical Memory Hook lanes)
uv run anki-german eval run \
  --golden-set evals/golden/memory_hooks_v1.yaml \
  --source card-source \
  --lane grounded=mnemonic \
  --lane vivid=hook_vivid \
  --lane gender=hook_gender

# 2. Run local candidate model across all three lanes (defaults: grounded=0.35, vivid=0.70, gender=0.35)
uv run anki-german eval run \
  --golden-set evals/golden/memory_hooks_v1.yaml \
  --model gemma-4-31b-it \
  --lane grounded=mnemonic \
  --lane vivid=hook_vivid \
  --lane gender=hook_gender \
  --prompt-version memory_hooks_v2

# 3. Score non-empty outputs with a lane-aware Cross-Model Judge (different model family)
#    Or pass --judge-models <model_a>,<model_b> for a Judge Panel
#    (Optionally filter lanes via repeatable `--lane grounded` / `--lane vivid` / `--lane gender`)
uv run anki-german eval judge <run_id> \
  --judge-model <cross-model-id>

# 4. Generate static HTML rating sheet (~40 stratified non-empty outputs by default)
uv run anki-german eval rate <run_id>
# -> Give the maintainer the exact HTML path printed (data/eval/<task>/<run_id>/ratings/rating_sheet.html).
# -> Once the maintainer exports ratings JSON, import it:
uv run anki-german eval rate <run_id> --import <downloaded_human_ratings.json>

# 5. Enforce Calibration Gate (>= 80% agreement or kappa >= 0.60, AND Spearman >= 0.70; >= 30 items recommended)
#    Passing registers both the multi-lane bundle and per-lane prompt fingerprints for `generate-mnemonics`
uv run anki-german eval calibrate <run_id>
```

---

## Decision Tree 2: Testing a Prompt, Temperature, or Local Model Tweak

Use this loop whenever iterating on a Stage 2 prompt, sampling temperature, output lane mapping, or local generator model.

```text
Start -> uv run anki-german eval status
  ├─ Run candidate experiment into a new immutable folder (eval run)
  ├─ Check Layer 1 deterministic report:
  │    ├─ Hard QA < 100%, must_skip FP > 0%, or must_generate recall dropped?
  │    │    -> Inspect data/eval/<task>/<run_id>/outputs.jsonl & layer1_summary.json;
  │    │       fix prompt/parameters and re-run (skip Layer 2 until Layer 1 is clean)
  │    └─ Layer 1 clean -> Score with calibrated Cross-Model Judge (or Judge Panel for promotion)
  │         ├─ Judge Panel flagged tie-break disagreements?
  │         │    -> Review tie-break items with maintainer
  │         └─ Compare candidate against committed baseline or another frozen run (eval compare --slices)
  │              ├─ Clear regression -> Keep champion; iterate
  │              └─ Competitive or improved -> Proceed to Decision Tree 3 (Blind A/B review)
```

### Exact Commands

```bash
# Run three-lane Memory Hook candidate (override per-lane temps with --temp-grounded / --temp-vivid / --temp-gender)
uv run anki-german eval run \
  --golden-set evals/golden/memory_hooks_v1.yaml \
  --model gemma-4-31b-it \
  --lane grounded=mnemonic \
  --lane vivid=hook_vivid \
  --lane gender=hook_gender \
  --temp-grounded 0.35 \
  --temp-vivid 0.70 \
  --temp-gender 0.35 \
  --prompt-version memory_hooks_v2

# Or test a custom prompt file (pass --prompt-file / --temperature / repeatable --lane):
uv run anki-german eval run \
  --golden-set evals/golden/memory_hooks_v1.yaml \
  --model gemma-4-31b-it \
  --temperature 0.15 \
  --prompt-version memory_hooks_custom \
  --prompt-file <path/to/prompt.txt>

# Optional one-step shortcut to run Layer 1 + calibrated Cross-Model Judge immediately:
# add `--judge --judge-model <calibrated-judge>` (or `--judge-models <m1>,<m2>`).

# Otherwise judge the frozen run separately (single Cross-Model Judge or 2+ Judge Panel):
uv run anki-german eval judge <candidate_run_id> \
  --judge-model <calibrated-judge>
# For promotion-grade changes, use a calibrated Judge Panel:
uv run anki-german eval judge <candidate_run_id> \
  --judge-models <calibrated-judge-1>,<calibrated-judge-2>

# Diff candidate vs committed baseline (with per-lane & per-stratum slices):
uv run anki-german eval compare <candidate_run_id> --slices
# Or diff two arbitrary frozen runs:
uv run anki-german eval compare <left_run_id> <right_run_id> --slices
```

---

## Decision Tree 3: Running Blind A/B Human Review

Run Blind A/B review before promoting a new champion baseline or launching a full-deck regeneration.

```text
Start -> Candidate passed Layer 1 and calibrated Layer 2 comparison
  ├─ Generate static Blind A/B HTML page + separate blinding_key.json (--html --diff-only)
  │    -> Never reveal which side is A or B to the maintainer; blinding_key.json stays separate
  ├─ Give the maintainer the exact HTML path; wait for exported votes JSON
  │    -> Maintainer votes in browser via keyboard shortcuts: A / B / T (tie) / X (both bad)
  └─ Unblind and tally win rates (eval compare --reveal <votes.json>)
       ├─ Candidate wins cleanly (and Layer 1 + calibrated Layer 2 clean)
       │    -> Proceed to Decision Tree 4 (Promote baseline)
       └─ Tie or loss
            -> Keep current champion; inspect losing strata and iterate
```

### Exact Commands

```bash
# Generate Blind A/B HTML comparing candidate against committed baseline (omit identical cards via --diff-only)
uv run anki-german eval compare <candidate_run_id> --html --diff-only

# Or compare two specific frozen runs directly:
uv run anki-german eval compare <baseline_run_id> <candidate_run_id> --html --diff-only

# After maintainer exports votes JSON from the HTML page, reveal win rates & per-stratum breakdown:
uv run anki-german eval compare --reveal <ab_votes_<comparison_id>.json>
```

---

## Decision Tree 4: Promoting a Winning Baseline

Only compact aggregate metrics and provenance metadata are committed to git under `evals/baselines/<task>.yaml` (never raw card outputs).

```text
Start -> Candidate passed Layer 1 + calibrated Cross-Model Judge / Judge Panel + Blind A/B review
  ├─ Promoting a calibrated local candidate?
  │    -> Run `eval promote <candidate_run_id> --require-judge --notes "..."`
  │       (Automatically enforces Calibration Gate and blocks self-judged artifacts)
  ├─ Recording an initial Layer-1-only Card Source snapshot before calibration?
  │    -> Run `eval promote <card_source_run_id> --layer1-only --notes "..."`
  └─ Confirm `git status` shows only compact `evals/baselines/<task>.yaml` (never `data/eval/`)
```

### Exact Commands

```bash
# Promote a calibrated candidate atomically to evals/baselines/<task>.yaml
uv run anki-german eval promote <candidate_run_id> \
  --require-judge \
  --notes "Concise summary of prompt/model win and Blind A/B result"

# Or promote Layer-1-only Card Source snapshot explicitly omitting Layer 2 scores:
uv run anki-german eval promote <card_source_run_id> \
  --layer1-only \
  --notes "Initial Card Source Layer 1 baseline"

# Once the Cross-Model Judge passes the Calibration Gate and baseline is promoted,
# run dedicated Memory Hook generation or targeted rewrites (ADR-0004):
uv run anki-german generate-mnemonics --mode fill-missing --dry-run --limit 20
uv run anki-german generate-mnemonics \
  --mode audit-all \
  --model gemma-4-31b-it \
  --judge-model <calibrated-judge>
uv run anki-german generate-mnemonics \
  --mode audit-all \
  --keys "See|noun|m,See|noun|f" \
  --judge-model <calibrated-judge>
```

---

## Decision Tree 5: Running `verify-pr` Before Merging

Every PR to `main` requires the commit-pinned `local-hardware-verify` status check from `anki-german verify-pr <PR#>`.

```text
Start -> Ensure clean checkout at exact PR head_sha (`gh pr checkout <PR#>`)
         (verify-pr guards deck/, evals/, src/, tests/, and scripts/ for clean tracked state)
  ├─ Check what files changed in the PR:
  │    ├─ Only evals/golden/*.yaml, evals/baselines/*.yaml, docs, eval_compare.py, or non-audio/non-prompt code?
  │    │    -> Tier 0 (offline only — zero LLM or TTS required)
  │    │       Run: `uv run anki-german verify-pr <PR#>`
  │    ├─ Audio-bearing Card Source fields changed (lemma, pos, example.de, tts_override, spoken morphology)?
  │    │    -> Tier 1 (Qwen3-TTS + local MLX German ASR on changed clips only)
  │    │       Run: `uv run --extra qwen3 anki-german verify-pr <PR#>`
  │    └─ Pipeline code changed?
  │         ├─ LLM prompt/generator modules (enrich.py, regenerate.py, mnemonics.py, eval_engine.py, eval_judge.py, evals/prompts/*)
  │         │    -> Tier 2: requires explicit `--allow-code-changes` after inspecting PR diff;
  │         │       runs 12-card stratified Golden Set eval smoke (+ 10-card enrich smoke if enrich.py changed)
  │         │       Run: `uv run anki-german verify-pr <PR#> --allow-code-changes`
  │         └─ Audio/ASR pipeline (audio.py, asr.py, assets/voices/*)
  │              -> Tier 2: requires `--allow-code-changes` + `--extra qwen3`;
  │                 runs 20-card stratified Qwen3+ASR smoke + dual-separability check
  │                 Run: `uv run --extra qwen3 anki-german verify-pr <PR#> --allow-code-changes`
  └─ Confirm sticky PR comment (`<!-- anki-german:verify-pr -->`) and green `local-hardware-verify` status on head_sha
```

### Exact Commands

```bash
# Preview tier classification, comment, and status payload with zero GitHub writes
uv run anki-german verify-pr <PR#> --dry-run

# Tier 0 (e.g., Golden Set-only PR under evals/golden/*.yaml)
uv run anki-german verify-pr <PR#>

# Tier 2 for LLM prompt/generator PR (local OpenAI-compatible LLM server running)
uv run anki-german verify-pr <PR#> --allow-code-changes

# Optional custom Golden Set or smoke slice size (default: evals/golden/memory_hooks_v1.yaml, 12 cards)
uv run anki-german verify-pr <PR#> \
  --allow-code-changes \
  --golden-set evals/golden/memory_hooks_v1.yaml \
  --eval-smoke-count 12
```
