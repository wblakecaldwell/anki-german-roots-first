# Throwaway Prototype Bundle: Card Source YAML, Deck Order, and CLI UX (Ticket #10)

> **Status:** Throwaway primary-source prototype captured on `prototype/yaml-cli-ux` (never merged to `main`).
> **Resolves:** [Prototype deck/cards/*.yaml, deck/order.yaml, inspect-order, Rich --regenerate, and verify-pr UX](https://github.com/wblakecaldwell/anki-german-roots-first/issues/10) (`REQ-SRC-01`..`REQ-SRC-10`, `REQ-ROOT-12`, `REQ-CODE-08`).

## Files

- `sample_cards.yaml` — Locked **Card Source** (`deck/cards/a.yaml`–`z.yaml`) YAML schema covering noun, separable verb, Excluded+Promotable compound, prefixed derivation, `locked_fields`, and pronoun case table.
- `sample_order.yaml` — Locked **Deck Order** (`deck/order.yaml`) index-based manifest and `scheduling_overrides`.
- `prototype_inspect_order.py` — Runnable Rich prototype for `anki-german inspect-order --with-compounds` (table + `--key` lineage tree).
- `prototype_regenerate.py` — Runnable interactive Rich prototype for `anki-german regenerate <key>` (auto `grid-2x2` / `top-banner`, whole-card pick, coupled field-group cherry-picking, mandatory approval preview + diff).
- `prototype_verify_pr.py` — Runnable prototype for `anki-german verify-pr <PR#>` (Tier 0/1/2 diff classification, sticky PR comment template, commit-pinned `local-hardware-verify` status contract).

## Locked Schema & UX Decisions

1. **Card Source (`deck/cards/a.yaml`–`z.yaml`):**
   - 26 alphabetical shards folding `Ä/ä -> a`, `Ö/ö -> o`, `Ü/ü -> u`, `ß -> s`, top-level `schema_version: 1` + `cards:` mapping sorted deterministically by `canonical_key`.
   - Zero queue-ordering metadata (`position`, `origin`, `freq_rank`, `prerequisite_for`) inside card files — derived from `deck/order.yaml` + `parts` at build/package/verify time.
   - **Zero raw HTML anywhere in YAML**; `example.de` uses Markdown `**word**` bolding converted deterministically to `<b>...</b>` in `export_apkg.py` and stripped in `audio.py`.
   - **Mandatory offline unit tests + CI gates:** (a) zero raw HTML tags anywhere in `deck/cards/*.yaml`, (b) all bold/italic Markdown markup (`**...**`, `*...*`, `_..._`) is strictly balanced and properly terminated (no unmatched delimiters, no empty spans, no stray Markdown in plain-text-only fields like `story.text`, `definition`, `example.en`, `mnemonic`), and (c) valid target-word bolding in `example.de`.
   - **Coupled parent objects:**
     - `example: { de, en }` (both required together)
     - `story: { text, wiktionary_quote }` (optional block; when present both required — structurally eliminates empty-`Story` / non-empty-`StorySource` leaks per `REQ-CARD-14`)
   - Left-to-right `parts:` list (`role: promotable | excluded | affix | linking`, `ref` for promotable roots, `reason` + non-blank `gloss` for excluded roots).
   - Structured `morphology` maps (noun `gender`/`article`/`plural`/`genitive`/`declension`; verb `separable`/`sep_prefix`/`sep_stem`/`reflexive`/`auxiliaries`/`conjugation`; adj `comparative`/`superlative`; pron/art/det `case_table`).
   - Optional `tts_override`, optional `make_prod` (default `true`), optional `locked_fields` (dotted field paths skipped by `--refresh-grammar`), direct `PyYAML` dependency in `pyproject.toml`.
2. **Deck Order (`deck/order.yaml`) + `inspect-order --with-compounds`:**
   - Index-based `order:` list (1-based index = `#QueueID`, no hardcoded `position:` integer) with 1-line flow entries `{key, origin, freq_rank}` (plus `lemma_rank` for `added_root`).
   - `scheduling_overrides:` holds `broken_cycles` and `depth_capped_edges` so card `parts` remain linguistically accurate.
   - `anki-german inspect-order --with-compounds` renders summary header + Rich table (`Pos`, `Origin`, `Root`, `Rank`, `Min Lead`, `Dependent Compounds (Pos, Lead Time)`) + `--key <canonical_key>` lineage tree view + `--origin` / violation highlighting.
3. **Interactive Rich `anki-german regenerate <key>` (`REQ-SRC-07`):**
   - Auto layout: `grid-2x2` on wide terminals (`>= 110` cols), `top-banner` fallback on narrow screens.
   - Supports `[1]`/`[2]`/`[3]` whole-card selection, `[c]` coupled field-group cherry-picking (`definition`, `example (de + en)`, `story (text + wiktionary_quote)`, `mnemonic`, `disambig_hint`), `[m]` generate 3 more, `[k]` keep, `[q]` quit.
   - Mandatory **Final Preview + Diff + Audio Impact** confirmation (`[y]` approve & write / `[n]` return to candidates) before modifying YAML.
4. **Local Hardware PR Verification (`anki-german verify-pr <PR#>`, `REQ-CODE-08`):**
   - Simple single-path branch protection: `main` always requires the `local-hardware-verify` commit status, posted by running `anki-german verify-pr <PR#>` locally (no extra CI bypass workflow, no persistent self-hosted runner).
   - Per-card field-level diff classification: Tier 0 (offline invariants + `pytest` for non-audio PRs), Tier 1 (local Qwen3-TTS + acoustic + MLX Whisper German ASR on changed German audio-bearing card fields), Tier 2 (20-card stratified Qwen3+ASR smoke for `audio.py` or 10-card local LLM smoke for `enrich.py`; requires `--allow-code-changes` for untrusted fork code edits).
   - Posts/updates a sticky structured PR comment (`<!-- anki-german:verify-pr -->`) and sets commit-pinned `local-hardware-verify` (`pending` -> `success` / `failure`) via `POST repos/{owner}/{repo}/statuses/{head_sha}` linking straight to the comment.

## Re-running the Prototypes

```bash
uv run python docs/prototype/yaml-cli-ux/prototype_inspect_order.py
uv run python docs/prototype/yaml-cli-ux/prototype_inspect_order.py --key "Natur|noun|f"
uv run python docs/prototype/yaml-cli-ux/prototype_regenerate.py
uv run python docs/prototype/yaml-cli-ux/prototype_verify_pr.py --scenario card-audio
```
