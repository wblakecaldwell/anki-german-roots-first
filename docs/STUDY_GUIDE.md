# Anki Setup & Study Guide

This guide explains how to configure Anki so the deck's prerequisite ordering actually works as intended, and how to pace **Recognition (`DE -> EN`)** and **Production (`EN -> DE`)** without getting overwhelmed.

---

## 1. Verify Anki's card-ordering settings

Every card in this deck has an explicit sequential New card position (`#0001`–`#5141` in `01 Recognition` and `#0001`–`#5132` in `02 Production`) that places useful German roots at least 80 cards ahead of the compounds built from them. To make sure Anki follows that sequence instead of shuffling new cards:

1. Open **Deck Options** on the parent deck (`German 5000: Roots First`).
2. Under **Display Order**, verify:
   - **New card gather order:** `Deck` *(or `Ascending position`)*
   - **New card sort order:** `Order gathered` *(or `Card template, then order gathered`)*
   - **New/review order:** `Show after reviews` *(recommended so daily reviews always come first)*
3. Under **Burying**, turn **ON**:
   - **Bury new siblings**
   - **Bury review siblings**
   *(This guarantees you never see the Recognition and Production cards of the same word on the same day.)*
4. Under **FSRS** *(Anki 23.10+)*:
   - Enabling **FSRS** with default **0.90 desired retention** is strongly recommended over the legacy SM-2 scheduler—it typically reduces daily review volume by 20–30% for the same retention.

---

## 2. Study German Recognition first, English Production later

The deck is split into two subdecks:

- **`01 Recognition` (`DE -> EN`):** You see and hear German, and recall the English meaning.
- **`02 Production` (`EN -> DE`):** You see English (plus a gender-free part of speech and synonym hint if needed), and recall the German word and its article (`der` / `die` / `das`).

### Why clicking the parent deck alone only shows `01 Recognition` at first

With Anki's default `Deck` gather order, clicking the parent deck pulls new cards alphabetically from `01 Recognition` until the parent deck's daily new-card cap is reached. If both subdecks have the default limit of 20/day and the parent deck is also capped at 20/day, Anki will serve **only** `01 Recognition` until you finish all 5,141 words.

That is actually a useful starting point for week 1—and once you are ready to add Production, you can control both subdecks cleanly from the parent deck.

### Recommended pacing

#### Week 1: Build a Recognition head start
- **`01 Recognition`:** `15–20` new cards/day
- **`02 Production`:** `0` new cards/day

Starting with Recognition alone for your first 5–7 days puts you **~100–140 words ahead** in passive vocabulary. Because both subdecks begin at card `#0001`, this ensures that when you turn Production on, you are recalling words you have already seen and heard in German for a full week—never trying to produce a brand-new German word on the same day you first meet it.

#### Week 2 onward: Turn on `02 Production`
Pick whichever balance fits your daily review budget (and set the **Parent deck** new-card limit to the sum of both subdecks so clicking the parent deck feeds you both automatically):

- **Option A — Equal pace (`10` Recognition + `10` Production, Parent = `20`):**
  Maintains a steady ~100-card (~1–2 week) gap between Recognition and Production all the way through the deck.
- **Option B — Recognition-tilted (`15` Recognition + `5` Production, Parent = `20`):**
  Recommended if daily reviews start piling up.

### Why a Recognition-tilted ratio often works better

Active recall (`EN -> DE`) is roughly **2–3x more demanding** per card than passive recognition (`DE -> EN`). Recalling exact spelling, noun gender (`der` / `die` / `das`), and which synonym is expected produces more lapses—so `10` new Production cards typically generate as much daily review workload as `20–25` new Recognition cards.

It also reflects how languages are naturally acquired: your reading and listening vocabulary is always larger than your active speaking vocabulary. Letting `01 Recognition` move faster gets you reading and listening to real German sooner while keeping daily review time sustainable.

---

## 3. Reading the cards

### Recognition (`DE -> EN`)
- **Top bar:** Queue position (`#0298`), original frequency rank (`(FREQ #287)`), part of speech (`NOUN · MASC/FEM/NEUT/PLURAL`, `VERB`, `VERB · SEP`, `ADJ`, `PREP+ART`, etc.), and Standard German IPA.
- **Color dot:** Nouns always show their grammatical gender color: Blue = `der` (masculine), red = `die` (feminine), green = `das` (neuter), purple = plural-only (`die Eltern`). Non-noun moved or added prerequisite roots show a red signal dot, and **all** moved or added prerequisite roots display a red **`● Root for ...`** note right below the top bar explaining which upcoming words use them.
- **Back sections:**
  - **`01 PARTS`** *(compounds and derivations)*: The building blocks and affixes (with prefixes always shown to the left of their root).
  - **`01`/`02 STORY & ETYMOLOGY`**: Concise plain-English explanation grounded directly in Wiktionary (no Proto-Germanic textbook jargon).
  - **`01`/`02`/`03 MEMORY HOOK`** *(red-bordered box, shown only when genuinely helpful)*: A concrete association for non-obvious words or opaque compounds.
  - **`EX EXAMPLE`**: Level-matched modern German sentence (A1–B2) with the target word bolded and sentence audio.
  - **`GR GRAMMAR`**: 6-form present conjugation table + Präteritum, Perfekt, auxiliary, and separability for verbs, or case tables for core pronouns and articles.

### Production (`EN -> DE`)
- **Front (spoiler-free):** Neutral dot (no gender color), gender-free part of speech (`NOUN` instead of `NOUN · NEUT`), English definition, an optional **disambiguation hint pill** when multiple German words share that English meaning (e.g. `main clause order · not: weil` or `be acquainted with · not: wissen`), and the English example sentence as context.
- **Back:** Reveals the colored gender dot (or red signal dot for non-noun prerequisite roots), full gender/POS label, `● Root for ...` badge (if applicable), the German word with article/plural or usage hint, audio, and all back sections.
- **Automatic gating:** Untestable discourse particles and interjections (such as `doch`, `halt`, `oh`, `na`, `tja`) generate Recognition cards only so you are never asked to guess a filler particle from English.

---

## 4. Making the 80-card lead time work for you

Because useful roots arrive at least 80 cards ahead of their compounds:
- At **15–20 new Recognition cards/day**, you get **4–5 days** of normal Anki reviews on a root (like `regieren` at `#0203`) before the derived word (`die Regierung` at `#0298`) enters your queue.
- If you study **fewer** new cards/day (e.g. 10/day), you simply get ~8+ days of consolidation—still plenty of time for the root to feel familiar before the compound appears.
- Avoid suspending cards marked **`● Root for ...`** unless you already know them cold; those are the building blocks scheduled specifically for upcoming words.
