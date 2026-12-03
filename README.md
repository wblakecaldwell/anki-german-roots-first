# German 5000: Roots First

A free, open-licensed (**CC BY-SA 4.0**) 5,000-word German Anki deck built from scratch so learners study root words before the compound and derived words built from them.

> **A quick note from the author:** I am learning German myself, not a linguist or German teacher. I built this deck after hitting a frustrating wall in standard frequency-ordered decks—where longer compound and derived words kept appearing long before their simpler roots—and wanted a cleaner, openly licensed deck built around how German actually puts words together.

- **Download the deck:** [Latest GitHub Release](https://github.com/wblakecaldwell/anki-german/releases/latest) *(5,157 notes and 10,289 offline German MP3s in one `.apkg`)*
- **How to study this deck:** [Anki Setup & Study Guide](docs/STUDY_GUIDE.md) *(recommended Anki settings and Recognition -> Production pacing)*
- **How it's built:** [Technical Implementation](docs/TECHNICAL.md) *(4-stage clean-room pipeline, QA gates, and rebuild commands)*
- **Licenses & credits:** Deck content, docs, and visuals are [CC BY-SA 4.0](LICENSE.md); build scripts are [MIT](LICENSE.md). Full notices in [NOTICE.md](NOTICE.md) and [ATTRIBUTION.md](ATTRIBUTION.md).

---

## The problem with standard German frequency decks

Most Anki decks order vocabulary strictly from most frequent to least frequent. That works well for the first few hundred cards (`der`, `und`, `sein`, `haben`, `machen`), which are mostly short, indivisible words.

Around **card 500**, however, the structure of German changes what frequency order feels like:

![Compounds and derivations in German: frequency order vs. prerequisite order](docs/compound_wall.svg)

German forms a large share of its everyday vocabulary by combining smaller words (`Mitarbeiter` = *with* + *worker*) and deriving word families from a single root (`wohnen` -> `Wohnung`, `regieren` -> `Regierung`, `scheiden` -> `entscheiden`). Measuring all 5,000 core words in this deck against Wiktionary's German etymology data shows two clear patterns:

1. **Compounds and derivations double after card 500.** Between cards 251 and 500, only **14%** of words are compounds or derivations. Between cards 501 and 1,000, that rises to **26%**, and by cards 4,001–5,000 it reaches **42%** (1,696 words across the full 5,000-word list). The share of words with 10 or more letters nearly triples after card 500 as well.
2. **Nearly half appear before their root.** Between cards 251 and 1,500, **44–47%** of compounds and derivations appear *before* their simpler German root. Across the full 5,000-word list, **420 words** appear before a useful modern root:
   - **261 times**, the root is in the top 5,000, but far later — a median of **736 cards later** (and up to **4,010 cards later**).
   - **168 times**, the root does not appear in the top 5,000 at all, even though it remains a standard modern German word.

As a result, learners studying in strict frequency order have to memorize derived words in isolation, only encountering the simpler root hundreds or thousands of cards later.

---

## Our root-ordering strategy

We inspect Wiktionary's German word-part data for every entry and ensure that any **useful modern root** appears roughly **80 cards before** the first word built from it.

This resolves all **420** out-of-order words while leaving the first **100** beginner cards **100% unchanged** (and the first 250 cards 95.6% unchanged). The total deck grows by only **3.1%** (5,157 notes instead of 5,000).

### Why ~80 cards earlier instead of immediately before?

Placing `scheiden` at card 417 and `entscheiden` at card 418 satisfies prerequisite order on paper, but it does not match how spaced repetition works in practice. When a root and its compound appear in the same 20-card session, the learner has not yet consolidated the root — they are learning two unfamiliar, similar-looking words simultaneously, which increases interference (especially in 3-step chains such as `wickeln -> entwickeln -> Entwicklung`).

An **80-card lead time** corresponds to roughly **4–5 days of study** at 15–20 new cards per day. By the time `entscheiden` is introduced, `scheiden` has already gone through several days of reviews, making the derived word much easier to recognize and retain.

Every moved or added root displays a small **`● Root for ...`** note on the front so learners know why it appears early. On the back of each compound or derived word, the card shows a **Parts** breakdown, a concise **Story & Etymology** grounded in Wiktionary, and a **Memory Hook** where helpful. *(The card previews below are condensed for readability; actual Anki cards also include conjugation/case tables, sentence audio buttons, and the attribution footer.)*

### Moving existing root words earlier (`246` roots)

When a root already exists later in the top 5,000 (or sits too close to its compound), we move it ~80 cards ahead of the first word that depends on it.

#### Example 1: `scheiden` (`#3,493`) -> `entscheiden` (`#403`)
In strict frequency order, **`entscheiden`** (*to decide*) appears at card 403, while **`scheiden`** (*to separate / divorce*) does not appear until card **3,493** — more than 3,000 cards later. Here, **`scheiden`** is introduced at card **339**, and **`entscheiden`** follows **87 cards (~4–5 days) later** at card **426**:

![scheiden moved up ahead of entscheiden](docs/cards/moved_scheiden_entscheiden.png)

#### Example 2: `der Arbeiter` (`#1,940`) -> `der Mitarbeiter` (`#354`)

![der Arbeiter moved up ahead of der Mitarbeiter](docs/cards/moved_arbeiter_mitarbeiter.png)

Additional examples of roots moved earlier:

| Root moved earlier | Original rank -> Queue position | Cards earlier | Unlocks |
| --- | --- | ---: | --- |
| `ordnen` *(to arrange / put in order)* | `#4,709` -> `#0910` | **3,799** | `Ordnung`, `ordentlich`, `zuordnen` |
| `verwalten` *(to manage / administer)* | `#4,505` -> `#1007` | **3,498** | `Verwaltung` |
| `das Schauspiel` *(play / drama)* | `#4,728` -> `#1408` | **3,320** | `Schauspieler` |
| `regieren` *(to govern)* | `#3,340` -> `#0199` | **3,141** | `Regierung` |
| `stützen` *(to prop up / support)* | `#3,327` -> `#0363` | **2,964** | `unterstützen` |
| `wohnen` *(to live / reside)* | `#1,200` -> `#0365` | **835** | `Wohnung`, `Einwohner`, `Wohnzimmer` |

---

### Adding missing modern roots (`157` new cards)

Some high-frequency German words are built from standard modern roots that fall outside the top 5,000 lemmas. When a missing root is still common in modern German (roughly top 15,000, `wordfreq` Zipf >= 3.0), we add a complete card for it — with morphology, conjugation table, example sentence, story, and audio — ~80 cards ahead of the word that uses it.

#### Example 1: `wickeln` *(added)* -> `entwickeln` (`#679`) -> `die Entwicklung` (`#285`)
In a standard frequency list, `die Entwicklung` (*development*) appears at `#285`, `entwickeln` (*to develop*) appears 394 cards later at `#679`, and `wickeln` (*to wrap*) is absent altogether. In this deck, each step is spaced ~4–5 days apart (`#132` -> `#214` -> `#299`):

![wickeln added ahead of entwickeln and die Entwicklung](docs/cards/added_wickeln_entwickeln.png)

#### Example 2: `das Glied` *(added)* -> `das Mitglied` (`#481`)

![das Glied added ahead of das Mitglied](docs/cards/added_glied_mitglied.png)

*(Other modern roots added this way include `der Zusatz` for `zusätzlich`, `hindern` for `verhindern`, `häufen` for `häufig`, and `zuschauen` for `der Zuschauer`.)*

---

## Why we exclude archaic and obscure roots

Promoting every historical root listed in Wiktionary creates a clear problem: beginners end up reviewing archaic or low-frequency words they will rarely encounter in modern German.

Without filtering:
- **`das Mädchen`** (*girl*, `#411`) would introduce **`die Magd`** (*maidservant* — archaic).
- **`die Gesellschaft`** (*society / company*, `#334`) would introduce **`der Geselle`** (*journeyman*).
- **`die Wirtschaft`** (*economy*, `#511`) would introduce **`der Wirt`** (*innkeeper*).
- **`die Feuerwehr`** (*fire department*, `#884`) would introduce **`Wehr`** (*archaic defense / river weir*).
- **`allerdings`** (*however*, `#137`) would introduce **`Dings`** (*thingamajig*).

To avoid cluttering the deck with low-value vocabulary, we apply three rules:
1. **Modern frequency threshold (`Zipf >= 3.0`):** Roots outside roughly the top 15,000 modern German words are not promoted or added (skipping 81 low-frequency parts and 47 archaic or bound-only stems).
2. **Opaque historical bases:** Fossilized roots such as `Magd`, `Geselle`, `Wirt`, `Wehr`, and `Haupt` — whose standalone meanings are archaic or have drifted far from the modern word — are not promoted as standalone prerequisite cards. Together with rule #1, these account for the **138** content cards whose obscure/archaic roots get no standalone prerequisite card.
3. **Fused function words:** High-frequency adverbs, conjunctions, and prepositions (`189` words, including `allerdings`, `überhaupt`, `trotzdem`, and `vielleicht`) are kept as single entries rather than decomposed into historical roots.

**The etymology is still preserved on the card.** Rather than adding standalone flashcards for `die Magd` or `der Wirt`, the historical connection is explained directly on the back of the modern word (in `Parts` and `Story & Etymology`):

![das Mädchen and die Wirtschaft without standalone cards for archaic roots](docs/cards/story_only_archaic.png)

*(Fused function words such as `allerdings` are handled the same way: kept as a single card with the `aller + Dings` origin noted on the back.)*

---

## Additional deck features

- **Separate Recognition (`DE -> EN`) and Production (`EN -> DE`) subdecks:** Study German recognition first and enable English-to-German production at your own pace. See the [Anki Setup & Study Guide](docs/STUDY_GUIDE.md) for recommended settings.
- **Spoiler-free Production fronts & synonym hints:** English-to-German fronts hide noun gender colors and `Root for ...` labels, exclude untestable discourse particles like `doch`, and display short hints across **801 synonym groups (1,940 cards)** (for example, `weil` shows `verb-final order · not: denn`; `kennen` shows `be acquainted with · not: wissen`).
- **Case-preserving ranking & distinct homographs:** Capitalized nouns and lowercase words stay cleanly separated (`Macht` / `machen`, `Essen` / `essen`, `Morgen` / `morgen`, `Sie` / `sie`), alongside gender homographs (`der See` / `die See`) and separable vs. inseparable verbs.
- **Structured grammar tables & noun forms:** Plurals, genitives, plural-only nouns (`die Eltern`), uncountables, weak masculine nouns (`N-Dekl.`), 6-form verb conjugation tables, and pronoun/article case tables extracted from Wiktionary.
- **CEFR-graded examples & verified etymologies:** Original example sentences scaled by frequency band (A1–B2), with verbatim Wiktionary quote verification (`0` unverified stories shipped).
- **Bundled offline German audio:** All **10,289** word and sentence MP3s are embedded in the `.apkg` (consistent neural German female voice synthesized with Qwen3-TTS 1.7B, Apache 2.0 model, slowed to `0.80x` learner pace; bundled media distributed under CC BY-SA 4.0), working offline on desktop, iOS, and Android.

---

## Deck at a glance

| Metric | Value |
| --- | --- |
| Notes | **5,157** (5,000 core + 157 added roots; 246 roots moved ~80 cards earlier) |
| Cards | **10,311** (`5,157` Recognition + `5,154` Production) |
| Download size | **92.44 MiB** (includes 10,289 Qwen3-TTS MP3s = 90.05 MiB) |
| Out-of-order modern roots | **0** |
| Unverified etymology stories | **0** |
| Synonym groups disambiguated | **801 groups** (1,940 cards) |

---

## Documentation & licensing

- **[Anki Setup & Study Guide](docs/STUDY_GUIDE.md)** — How to configure Anki so card order is preserved, how to stagger Recognition and Production, and how to read each section of a card.
- **[Technical Implementation](docs/TECHNICAL.md)** — How the clean-room 4-stage pipeline works, QA verification gates, and how to rebuild the deck from scratch.
- **[LICENSE.md](LICENSE.md)**, **[NOTICE.md](NOTICE.md)**, and **[ATTRIBUTION.md](ATTRIBUTION.md)** — Full CC BY-SA 4.0 / MIT terms, Wiktionary/Kaikki, `wordfreq` (including SUBTLEX-DE), Leipzig Corpora, and Qwen3-TTS (Apache 2.0 model) / optional Piper-Scratch (CC0 1.0 voice) provenance.
