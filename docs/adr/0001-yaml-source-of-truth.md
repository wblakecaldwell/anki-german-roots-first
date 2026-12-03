# YAML Source of Truth for Cards and Deck Order

**Status:** Implemented (v1.0)

We store all frozen card content in git-tracked, alphabetically sharded YAML files (`deck/cards/*.yaml`, the **Card Source**) and queue sequence in `deck/order.yaml` (**Deck Order**), retiring `data/clean_content_cache.db` as an intermediate content store. Community contributors edit cards directly via small GitHub PRs validated offline by CI, while `package-apkg`, `generate-audio`, and `verify-release` read straight from `deck/`.

## Considered Options

- **Keep SQLite (`data/clean_content_cache.db`) as the content store:** Gitignored binary SQLite files block community PRs, create opaque diffs, and cannot be reviewed or validated on GitHub without re-running local LLMs.
- **Keep both SQLite cache and exported YAML:** Maintaining two stores invites drift whenever a human edits YAML or a script regenerates SQLite. Writing newly generated cards directly into `deck/cards/*.yaml` preserves crash-resumability (by skipping existing `canonical_key`s) with a single source of truth.
- **Single mega-YAML or one file per card:** A single ~150k-line file breaks GitHub PR diff rendering and causes constant merge conflicts; 5,000+ individual files clutter the git tree. Sharding alphabetically by normalized lemma initial (`a.yaml`..`z.yaml`, sorted by `canonical_key`) keeps diffs small and ensures queue reordering never moves cards between files.

## Consequences

- Default pipeline sync (`generate-content`) is strictly additive: it generates only missing `canonical_key`s and never overwrites existing YAML entries.
- Intentional LLM rewrites use an interactive Rich terminal `--regenerate` workflow (3 fresh candidates compared side-by-side against the current card); intentional Wiktionary grammar refreshes use `--refresh-grammar` and skip any field listed in `locked_fields`.
- `deck/cards/*.yaml` store clean, structured data (conjugation maps, parts lists, plain text) instead of raw HTML; `export_apkg.py` renders Anki HTML/CSS deterministically at packaging time.
- `deck/cards/*.yaml` and `deck/order.yaml` are licensed under **CC BY-SA 4.0** alongside deck content. `data/wiktionary_v2.db` remains only as a gitignored local lookup index for Wiktionary dumps.
