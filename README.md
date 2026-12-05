# German 5000: Roots First

A free, open-licensed (**CC BY-SA 4.0**) 5,000-word German Anki deck built from scratch so learners study root words before the compound and derived words built from them.

> **A quick note from the author:** I am learning German myself, not a linguist or German teacher. I built this deck after hitting a frustrating wall in standard frequency-ordered decks—where longer compound and derived words kept appearing long before their simpler roots—and wanted a cleaner, openly licensed deck built around how German actually puts words together.

- **Download the deck:** [Latest GitHub Release](https://github.com/wblakecaldwell/anki-german-roots-first/releases/latest) *(5,141 notes and 10,261 offline German MP3s in one ~92 MiB `.apkg`)*
- **How to study this deck:** [Anki Setup & Study Guide](docs/STUDY_GUIDE.md) *(recommended Anki settings and Recognition -> Production pacing)*
- **Complete root-order reference:** [Root Order Reference](docs/ROOT_ORDER.md) *(full tables of all 257 moved roots, 141 added roots, 3 delayed early compounds, and 146 excluded roots)*
- **How it's built:** [Technical Implementation](docs/TECHNICAL.md) *(clean-room build architecture, quality checks, and contributor workflow)*
- **Licenses & credits:** Deck content, evaluation datasets, docs, and visuals are [CC BY-SA 4.0](LICENSE.md); build scripts are [MIT](LICENSE.md). Full notices in [NOTICE.md](NOTICE.md) and [ATTRIBUTION.md](ATTRIBUTION.md).

---

## The problem with standard German frequency decks

Most Anki decks order vocabulary strictly from most frequent to least frequent. That works well for the first few hundred cards (`der`, `und`, `sein`, `haben`, `machen`), which are mostly short, indivisible words.

Around **card 500**, however, the structure of German changes what frequency order feels like:

![Compounds and derivations in German: frequency order vs. prerequisite order](docs/compound_wall.svg)

German forms a large share of its everyday vocabulary by combining smaller words (`Mitarbeiter` = *with* + *worker*) and deriving word families from a single root (`wohnen` -> `Wohnung`, `regieren` -> `Regierung`, `lehren` -> `Lehrer`). Measuring all 5,000 core words in this deck against Wiktionary's German etymology data shows two clear patterns:

1. **Compounds and derivations double after card 500.** Between cards 251 and 500, only **14%** of words are compounds or derivations. Between cards 501 and 1,000, that jumps to **29%**, and by cards 4,001–5,000 it reaches **45%** (`1,805` words across the full 5,000-word core list). The share of words with 10 or more letters nearly triples after card 500 as well.
2. **Roughly two-fifths appear before their root.** Between cards 1 and 1,500, **34–43%** of compounds and derivations appear *before* their simpler German root. Across the full 5,000-word core list, **403 words** appear before a useful modern root:
   - **255 words** have a root that appears in the top 5,000, but far later — a median of **727 cards later** (and up to **3,730 cards later**).
   - **148 words** depend on a modern German root that does not appear in the top 5,000 at all.

As a result, learners studying in strict frequency order have to memorize derived words in isolation, only encountering the simpler root hundreds or thousands of cards later.

---

## Our root-ordering strategy

We inspect Wiktionary's German word-part data for every entry and guarantee that every **useful modern root** appears at least **80 cards before** the first word built from it (median **93 cards** ahead).

This resolves all **403** out-of-order words while keeping the first **100** beginner cards **100% in their exact original order** (and **97.2%** of the first 250 cards drawn from the original top 250). The total deck grows by only **2.8%** (`5,141` notes instead of `5,000`).

### Why at least 80 cards earlier instead of immediately before?

Placing `regieren` at card 297 and `die Regierung` at card 298 satisfies prerequisite order on paper, but it does not match how spaced repetition works in practice. When a root and its compound appear in the same 20-card session, the learner has not yet consolidated the root — they are learning two unfamiliar, similar-looking words simultaneously, which increases interference (especially in 3-step chains such as `täuschen -> enttäuschen -> enttäuscht`).

A **minimum 80-card lead time** corresponds to roughly **4–5 days of study** at 15–20 new cards per day. By the time `die Regierung` is introduced, `regieren` has already gone through several days of reviews, making the derived word much easier to recognize and retain.

Every moved or added root displays a small **`● Root for ...`** note on the front so learners know why it appears early. On the back of each compound or derived word, the card shows a **Parts** breakdown, a concise **Story & Etymology** verified against Wiktionary, a **Memory Hook** where helpful, a level-matched example sentence with audio, and a compact **Grammar** table for verbs and core pronouns/articles.

### Moving existing root words earlier (`257` roots)

When a root already exists later in the top 5,000 (or sits too close to its compound), we move it at least 80 cards ahead of the first word that depends on it.

#### Example 1: `regieren` (`#3,689`) -> `die Regierung` (`#287`)
In strict frequency order, **`die Regierung`** (*government*) appears at card 287, while **`regieren`** (*to govern*) does not appear until card **3,689** — more than 3,400 cards later. Here, **`regieren`** is introduced at card **203**, and **`die Regierung`** follows **95 cards (~4–5 days) later** at card **298**:

![regieren moved up ahead of die Regierung](docs/cards/moved_regieren_regierung.png)

#### Example 2: `der Arbeiter` (`#1,911`) -> `der Mitarbeiter` (`#379`)

![der Arbeiter moved up ahead of der Mitarbeiter](docs/cards/moved_arbeiter_mitarbeiter.png)

Additional examples of roots moved earlier:

| Root moved earlier | Original rank -> Queue position | Cards earlier | Unlocks |
| --- | --- | ---: | --- |
| `stützen` *(to support / prop up)* | `#3,857` -> `#0381` | **3,476** | `unterstützen` |
| `binden` *(to tie or bind)* | `#3,939` -> `#0497` | **3,442** | `verbinden`, `Bindung` |
| `das Schauspiel` *(theatrical play / drama)* | `#4,724` -> `#1433` | **3,291** | `Schauspieler` |
| `zuschauen` *(to watch / look on)* | `#4,235` -> `#0955` | **3,280** | `Zuschauer` |
| `deuten` *(to interpret or point)* | `#3,224` -> `#0141` | **3,083** | `deutlich`, `bedeuten`, `eindeutig` |
| `wohnen` *(to live / reside)* | `#1,224` -> `#0364` | **860** | `Wohnung`, `bewohnen`, `Einwohner`, `+4 more` |

*See the full list of all 257 entries in [Root Order Reference — Moved Existing Roots](docs/ROOT_ORDER.md#1-moved-existing-roots) (plus the [3 delayed early compounds](docs/ROOT_ORDER.md#3-delayed-early-compounds)).*

---

### Adding missing modern roots (`141` new cards)

Some high-frequency German words are built from everyday modern roots that fall just outside the top 5,000 words. When a missing root still ranks inside roughly the top 15,000 modern German words, we add a complete card for it — with grammar table, example sentence, story, and audio — at least 80 cards ahead of the word that uses it (and when an added root itself has a simpler modern root, we schedule that chain step by step too).

#### Example 1: `täuschen` *(added)* -> `enttäuschen` *(added)* -> `enttäuscht` (`#1,682`)
In a standard frequency list, `enttäuscht` (*disappointed*) appears at `#1,682`, while neither `enttäuschen` (*to disappoint*) nor its root `täuschen` (*to deceive*) appears in the top 5,000. In this deck, each step is spaced ~4–5 days apart (`#1604` -> `#1697` -> `#1785`):

![täuschen and enttäuschen added ahead of enttäuscht](docs/cards/added_taeuschen_enttaeuschen.png)

#### Example 2: `lehren` *(added)* -> `der Lehrer` (`#766`)

![lehren added ahead of der Lehrer](docs/cards/added_lehren_lehrer.png)

*(Other modern roots added this way include `der Zusatz` for `zusätzlich`, `ordnen` for `die Ordnung`, `hindern` for `verhindern`, `häufen` for `häufig`, and `verwalten` for `die Verwaltung`. See all 141 in [Root Order Reference — Added Modern Roots](docs/ROOT_ORDER.md#2-added-modern-roots).)*

---

## Why we exclude archaic and obscure roots

Promoting every historical root listed in Wiktionary creates a clear problem: beginners end up reviewing archaic, rare, or drifted words they will rarely encounter in modern German.

Without filtering:
- **`das Mädchen`** (*girl*, `#393`) would add **`die Magd`** (*maidservant* — archaic).
- **`die Gesellschaft`** (*society / company*, `#323`) would add **`der Geselle`** (*journeyman*).
- **`die Feuerwehr`** (*fire department*, `#1,023`) would add **`Wehr`** (*archaic defense*).
- **`allerdings`** (*however*, `#133`) would add **`Dings`** (*thingamajig*).
- **`die Wirtschaft`** (*economy*, `#522`) would pull **`der Wirt`** (*innkeeper*, `#4,492`) nearly 4,000 cards early — and **`die Hauptstadt`** would pull **`das Haupt`** (*archaic head*, `#4,415`) thousands of cards early — even though those words have drifted far from the modern meaning.

To avoid cluttering the deck with low-value prerequisites, we apply three rules:
1. **Modern frequency threshold:** Roots outside roughly the top 15,000 modern German words are never added or promoted early (keeping `75` low-frequency parts and `23` archaic stems out of the prerequisite queue).
2. **Opaque or drifted historical bases:** Roots such as `Magd`, `Geselle`, `Wehr`, and `Mahl` get no standalone card at all, and drifted core words such as `der Wirt` (`#4634`) and `das Haupt` (`#4554`) stay unpromoted in their normal late-deck positions instead of jumping ahead of `die Wirtschaft` or `die Hauptstadt`. Together with rule #1, these account for the **161** cards (`163` parts) whose rare, archaic, or drifted roots are explained in story only.
3. **Fused function words:** High-frequency adverbs, conjunctions, and prepositions (`233` words, including `allerdings`, `überhaupt`, `trotzdem`, and `vielleicht`, plus `3` fused content words `zufrieden`, `dementsprechend`, and `Dankeschön`) stay intact as single entries rather than being split into historical roots.

**The etymology is still preserved on the card.** Rather than adding standalone flashcards for `die Magd` or `der Geselle`, the historical connection and literal meaning are explained directly on the back of the modern word (in `Parts` and `Story & Etymology`):

![das Mädchen and die Gesellschaft without standalone cards for archaic roots](docs/cards/story_only_archaic.png)

*(Fused function words such as `allerdings` are handled the same way: kept as a single card with the `aller + Dings` origin noted on the back. Browse all 146 excluded roots in [Root Order Reference — Excluded Roots](docs/ROOT_ORDER.md#4-excluded-roots).)*

---

## Additional deck features

- **Separate Recognition (`DE -> EN`) and Production (`EN -> DE`) subdecks:** Study German recognition first and enable English-to-German production at your own pace. See the [Anki Setup & Study Guide](docs/STUDY_GUIDE.md) for recommended settings.
- **Spoiler-free Production fronts & synonym hints:** English-to-German fronts hide noun gender colors and `Root for ...` labels, exclude untestable discourse particles like `doch`, `halt`, and `na`, and display short hints across **668 synonym groups (1,540 cards)** (for example, `denn` shows `main clause order · not: weil`; `kennen` shows `be acquainted with · not: wissen`).
- **Case-preserving ranking & distinct homographs:** Capitalized nouns and lowercase words stay cleanly separated (`Macht` / `machen`, `Essen` / `essen`, `Morgen` / `morgen`, `Sie` / `sie`), alongside gender homographs (`der See` / `die See`, `das Gehalt` / `der Gehalt`) and separable vs. inseparable verbs (`umgehen`, `wiederholen`, `überlegen`, `übersetzen`).
- **Structured grammar tables & noun forms:** Plurals, genitives, plural-only nouns (`die Eltern`), uncountables, weak masculine nouns (`N-Dekl.`), 6-form verb conjugation tables, and pronoun/article case tables extracted from Wiktionary.
- **Level-matched examples & Wiktionary-verified stories:** Original classroom-safe US English definitions and German example sentences scaled by frequency band (A1–B2), with every etymology story verified against Wiktionary (`3,988` verified stories).
- **Bundled offline German audio:** All **10,261** word and sentence MP3s are embedded in the `.apkg` using a clear, slightly slower neural German voice verified across 100% of clips, working completely offline on desktop, iOS, and Android.

---

## Deck at a glance

| Metric | Value |
| --- | --- |
| Notes | **5,141** (5,000 core words + 141 added roots; 257 roots moved >= 80 cards earlier) |
| Cards | **10,273** (`5,141` Recognition + `5,132` Production) |
| Download size | **91.93 MiB** (includes 10,261 offline German MP3s = 89.53 MiB) |
| Out-of-order modern roots | **0** |
| Minimum root lead time | **80 cards** (median **93 cards**; first 100 cards 100% unchanged) |
| Synonym groups disambiguated | **668 groups** (1,540 cards) |

---

## Documentation & licensing

- **[Anki Setup & Study Guide](docs/STUDY_GUIDE.md)** — How to configure Anki so card order is preserved, how to stagger Recognition and Production, and how to read each section of a card.
- **[Root Order Reference](docs/ROOT_ORDER.md)** — Complete tables of all 257 moved roots, 141 added modern roots, 3 delayed early compounds, and 146 excluded roots.
- **[Technical Implementation](docs/TECHNICAL.md)** — Architecture, build pipeline, verification gates, and contributor workflow.
- **Specification & Decisions:** [Release Requirements](docs/REQUIREMENTS.md), [Domain Glossary](GLOSSARY.md), and [Architecture Decision Records](docs/adr/).
- **Licensing & Provenance:** [LICENSE.md](LICENSE.md), [NOTICE.md](NOTICE.md), and [ATTRIBUTION.md](ATTRIBUTION.md) — Full CC BY-SA 4.0 / MIT terms and upstream dictionary, frequency, and voice attributions.
