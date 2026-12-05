# 100% Local Cross-Model Evaluation Framework

**Status:** Implemented

Every Stage 2 prompt, temperature, and local model choice is evaluated through a three-layer, 100% local framework (deterministic rule checks, a calibrated **Cross-Model Judge** / **Judge Panel**, and blind pairwise A/B human review) operating over decoupled, frozen run artifacts under gitignored `data/eval/` and versioned **Golden Sets** under `evals/golden/` (**CC BY-SA 4.0**) that reference **Card Source** entries strictly by `canonical_key`. Cloud/frontier models write code, harnesses, and runbooks only and never generate or judge per-card deck outputs, preserving clean-room provenance, zero-cost reproducibility, and exact parity with full-deck local execution.

## Considered Options

- **Use frontier cloud APIs as LLM-as-a-judge:** Higher out-of-the-box judgment quality, but breaks the clean-room local reproducibility boundary (requiring paid API keys, risking silent cloud model deprecations, and creating Terms-of-Service ambiguity around curating a **CC BY-SA 4.0** dataset) and creates a mismatch between eval scoring and what can run locally at 5,141-card scale.
- **Allow the generator model to judge its own outputs in a fresh context:** Avoids loading a second local model, but suffers from documented self-preference bias where a model favors its own phrasing and token distribution even with an isolated context window.
- **Run generation, judging, and reporting in one monolithic command:** Simpler initial CLI, but makes it impossible to tighten a judge rubric, swap judge models, or run apples-to-apples comparisons against past runs without regenerating outputs under fresh LLM variance.
- **Snapshot full card text inside `evals/` or place golden sets under `tests/`:** Duplicating card fields drifts from **Card Source** ([ADR-0001](0001-yaml-source-of-truth.md)) whenever cards are edited; keeping deck-derived curated card metadata in `evals/` under **CC BY-SA 4.0** preserves the clean MIT (`src/`) vs. **CC BY-SA 4.0** (`deck/`, `evals/`, `docs/`) licensing boundary.

## Consequences

- Same-model judging (`judge_model == generator_model`) is blocked by default (requiring an explicit opt-in override), and no **Cross-Model Judge** or **Judge Panel** score may gate automated pruning or baseline promotion until that `(judge_model, judge_prompt)` passes the **Calibration Gate** against human ratings (`>= 80%` Keep/Drop agreement or Cohen's kappa `>= 0.60`, and Spearman correlation `>= 0.70`).
- Every run folder under `data/eval/` is immutable and records both explicit prompt version strings and automatic SHA-256 prompt and **Golden Set** fingerprints; only tiny aggregate champion summaries (`evals/baselines/<task>.yaml`) are committed to git via explicit promotion.
- The harness is task- and lane-agnostic (parameterized by task and output lane) so upcoming multi-lane memory hooks and future Stage 2 tasks plug in without locking the eval engine to a single YAML field name.
- Offline GitHub Actions CI stays 100% GPU-free with zero new third-party dependencies (running harness unit tests, **Golden Set** integrity checks, and deterministic Layer 1 checks against committed **Card Source**), while `anki-german verify-pr` treats prompt/generator code edits as Tier 2 (local hardware smoke check) and **Golden Set**-only edits as Tier 0.
- To keep day-to-day evaluation low-friction, an agent runbook (`docs/agents/eval-workflow.md`, linked from `AGENTS.md`) and `anki-german eval status` guide every experiment, calibration, blind A/B review, and promotion step.
