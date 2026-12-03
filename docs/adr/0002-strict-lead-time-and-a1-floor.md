# Strict 80-Card Lead Time With Preserved A1 Floor

**Status:** Implemented (v1.0)

Every promoted or added prerequisite root must appear at least 80 card positions before its first dependent compound or derived word (**Lead Time >= 80**), while positions `#0001`–`#0100` (**A1 Floor**) remain frozen pure beginner vocabulary. When a compound near `#0101`–`#0180` depends on a root, the scheduler moves the dependent compound later (past `#0180`) rather than shrinking **Lead Time** below 80 or pushing the root into the **A1 Floor**.

## Considered Options

- **Clamp `eff_rank` at `a1_floor = 100` without delaying the compound (previous behavior):** Preserved the **A1 Floor** but compressed **Lead Time** down to 47 cards (e.g., `Natur #104 -> natürlich #151`), violating the 4–5 day spaced-repetition consolidation window promised to learners.
- **Allow roots to enter `#0001`–`#0100`:** Preserved `>= 80` **Lead Time** but displaced essential first-week A1 beginner words (`der`, `sein`, `haben`, etc.) with lower-frequency roots.

## Consequences

- Both invariants (**A1 Floor** untouched and **Lead Time >= 80** everywhere) hold simultaneously with zero exceptions and are enforced strictly by `verify-release`.
- A small number of compounds originally ranked between `#0101` and `#0180` shift slightly later in the queue so their roots can sit at `#0101+` with a full 80-card lead.
