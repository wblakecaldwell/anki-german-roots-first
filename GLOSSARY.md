# German 5000: Roots First

An open-licensed German Anki deck and clean-room build pipeline that schedules modern German root words ahead of the compound and derived words built from them.

## Language

### Audit & Verification

**Consensus Diagnosis**:
A verification finding evaluated by at least three independent agents inspecting the same scope in isolated contexts, classified as Confirmed (3/3 unanimous), Contested (2/3 majority, escalated for human decision), or Dismissed (1/3, dropped unless backed by reproducible deterministic proof).
_Avoid_: Single-agent audit, majority-only diagnosis

### Vocabulary & Linguistic Standards

**Core Entry**:
One of the 5,000 top-frequency modern German lemmas selected by the lexicon compiler, excluding any prerequisite roots added from outside the top 5,000.
_Avoid_: Base word, main card, top-5000 token

**Bundesdeutsch**:
Standard High German following post-1996 orthography with `ß`, excluding Austrian/Swiss regional variants and Swiss `ss` duplicates.
_Avoid_: Standard German, High German, DACH German

**Classroom-Safe (PG)**:
The content-taste standard prohibiting profanity, slurs, hate speech, sexual vulgarity, graphic violence, self-harm, and partisan politics in example sentences and card prose.
_Avoid_: Good taste, family-friendly, clean content

### Deck Ordering & Source Data

**A1 Floor**:
The first 100 positions of the deck queue (`#0001`–`#0100`), frozen as pure beginner vocabulary that promoted or added prerequisite roots must not enter.
_Avoid_: Beginner zone, top-100 buffer

**Lead Time**:
The card-position distance in queue order between a promoted or added prerequisite root and the first compound or derived word that depends on it, enforced as a strict minimum of 80 cards everywhere.
_Avoid_: Gap, spacing, buffer

**Promotable Root**:
A modern **Bundesdeutsch** root lemma that ranks inside the top 15,000 case-preserving folded lemmas, carries no archaic-only or bound-only status, and has a standalone meaning that helps learners decode its dependent compound.
_Avoid_: Valid root, modern root, useful root

**Promoted Root**:
A **Core Entry** that is a **Promotable Root** scheduled earlier in **Deck Order** ahead of its dependent compounds with at least 80 cards of **Lead Time**.
_Avoid_: Moved-up root, shifted root

**Added Root**:
A **Promotable Root** outside the 5,000 **Core Entries** that the pipeline adds as a standalone card ahead of its dependent compounds.
_Avoid_: Missing root, synthesized root, extra card

**Excluded Root**:
An archaic, bound, low-frequency, or semantically opaque root that is not promoted or added as a standalone prerequisite card, and is instead explained in the compound card's `Story & Etymology` and `PartsHTML`.
_Avoid_: Skipped part, fossil root, dropped root

**Card Source**:
The git-tracked, alphabetically sharded YAML files (`deck/cards/*.yaml`) that hold the canonical human-editable fields for every card after initial pipeline freeze.
_Avoid_: Content cache, card database, YAML dump

**Deck Order**:
The git-tracked queue manifest (`deck/order.yaml`) that defines the exact sequential presentation order of all cards, signed off by the maintainer and verified against **A1 Floor** and **Lead Time**.
_Avoid_: Plan file, queue list, schedule

### Local-AI Evaluation

**Golden Set**:
A curated, stratified sample of deck cards referenced from **Card Source** that serves as a fixed benchmark for evaluating local model prompts, parameters, and model choices.
_Avoid_: Test set, eval fixture, benchmark list

**Cross-Model Judge**:
A local evaluation model from a different model family than the generator, used to score generated card content without self-preference bias.
_Avoid_: Self-judge, same-model judge, LLM grader

**Judge Panel**:
Two or more independent **Cross-Model Judges** evaluating the same candidate outputs together for promotion checks, distinct from **Consensus Diagnosis**.
_Avoid_: Consensus judge, judge committee

**Calibration Gate**:
The required agreement check comparing a **Cross-Model Judge** against human ratings that must pass before that judge's scores can gate automated pruning or baseline promotion.
_Avoid_: Judge check, agreement test

### Memory Hooks

**Memory Hook**:
An optional, learner-facing retention cue on the back of a card that helps recall a non-obvious word, opaque compound, or unpredictable noun gender without inventing etymology.
_Avoid_: Memory trick, memory hint, rote cue

**Grounded Hook**:
A practical **Memory Hook** built from an everyday sound-alike, conceptual bridge, or real-world association, shown by default when present.
_Avoid_: Practical hook, sound hook, default mnemonic

**Vivid Scene**:
An opt-in **Memory Hook** using an interactive, bizarre, high-imagery mental scene to maximize recall for learners who want stronger imagery than a **Grounded Hook**.
_Avoid_: Wacky hook, absurd mnemonic, silly hook

**Gender Anchor**:
A concise **Memory Hook** exclusively for singular nouns with unpredictable grammatical gender or multi-gender homographs, pairing the noun with its definite article (`der`, `die`, or `das`).
_Avoid_: Gender hook, article mnemonic, gender hint
