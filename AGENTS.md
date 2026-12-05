## Agent skills

### Issue tracker

Issues, specs, and wayfinder maps are tracked as GitHub Issues in `wblakecaldwell/anki-german-roots-first` via `gh`. See `docs/agents/issue-tracker.md`.

### Triage labels

Default five-role triage vocabulary (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`). See `docs/agents/triage-labels.md`.

### Domain docs

Single-context layout (`GLOSSARY.md` and `docs/adr/` at the repo root, created lazily when needed). See `docs/agents/domain.md`.

### Local-AI evaluation workflow

100% local three-layer evaluation harness for Stage 2 prompts, parameters, and local models ([ADR-0003](docs/adr/0003-local-cross-model-eval-framework.md)). Always start by running `uv run anki-german eval status` and follow the step-by-step decision trees (first-time **Calibration Gate**, prompt/temperature/model experiments, Blind A/B review, baseline promotion, and `verify-pr`) in [docs/agents/eval-workflow.md](docs/agents/eval-workflow.md).
