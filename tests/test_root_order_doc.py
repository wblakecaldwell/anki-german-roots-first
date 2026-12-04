"""Offline tests for deterministic learner Root Order doc generation (`docs/ROOT_ORDER.md`)."""

from __future__ import annotations

from pathlib import Path

from click.testing import CliRunner

from anki_german.cli import main as cli_main
from anki_german.root_order_doc import (
    DEFAULT_ROOT_ORDER_DOC_PATH,
    render_root_order_doc,
)
from anki_german.store import (
    ORDER_SCHEMA_VERSION,
    Card,
    CardExample,
    CardPart,
    DeckOrder,
    OrderEntry,
    OrderPolicy,
    OrderSignOff,
    OrderSummary,
    SchedulingOverrides,
    load_cards,
    load_order,
    save_cards,
    save_order,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _card(
    key: str,
    lemma: str,
    pos: str,
    definition: str,
    *,
    morphology: dict | None = None,
    parts: list[CardPart] | None = None,
) -> Card:
    return Card(
        canonical_key=key,
        lemma=lemma,
        pos=pos,
        ipa="a",
        morphology=morphology or {},
        parts=parts or [],
        definition=definition,
        example=CardExample(de=f"Das ist **{lemma}**.", en=f"That is {lemma}."),
    )


def _make_manifest(
    entries: list[OrderEntry],
    *,
    a1_floor: int = 1,
    min_lead_time: int = 2,
) -> DeckOrder:
    core_count = sum(1 for e in entries if e.origin in {"core", "pulled_forward"})
    pulled_count = sum(1 for e in entries if e.origin == "pulled_forward")
    added_count = sum(1 for e in entries if e.origin == "added_root")
    return DeckOrder(
        schema_version=ORDER_SCHEMA_VERSION,
        policy=OrderPolicy(
            a1_floor=a1_floor,
            min_lead_time=min_lead_time,
            max_depth_early=2,
            max_depth_deck=3,
        ),
        summary=OrderSummary(
            total_count=len(entries),
            core_count=core_count,
            pulled_forward_count=pulled_count,
            added_root_count=added_count,
        ),
        sign_off=OrderSignOff(),
        scheduling_overrides=SchedulingOverrides(),
        order=entries,
    )


def test_render_summary_header_and_moved_existing_roots_section() -> None:
    """Renders plain-English summary, corpus rank note, and Section 1 with zero truncation."""
    cards: dict[str, Card] = {
        "der|article|": _card("der|article|", "der", "article", "the"),
        "wohnen|verb|insep": _card(
            "wohnen|verb|insep", "wohnen", "verb", "to live, reside"
        ),
        "regieren|verb|insep": _card(
            "regieren|verb|insep", "regieren", "verb", "to govern"
        ),
    }
    wohn_deps = [
        ("Wohnung|noun|f", "Wohnung", "noun", {"gender": "f", "article": "die"}),
        ("bewohnen|verb|insep", "bewohnen", "verb", {}),
        ("Einwohner|noun|m", "Einwohner", "noun", {"gender": "m", "article": "der"}),
        ("Wohnzimmer|noun|n", "Wohnzimmer", "noun", {"gender": "n", "article": "das"}),
        ("Wohnort|noun|m", "Wohnort", "noun", {"gender": "m", "article": "der"}),
        (
            "Mitbewohner|noun|m",
            "Mitbewohner",
            "noun",
            {"gender": "m", "article": "der"},
        ),
    ]
    for key, lemma, pos, morph in wohn_deps:
        cards[key] = _card(
            key,
            lemma,
            pos,
            f"gloss {lemma}",
            morphology=morph,
            parts=[
                CardPart(
                    text="wohnen",
                    role="promotable",
                    ref="wohnen|verb|insep",
                    gloss="to live",
                )
            ],
        )
    cards["Regierung|noun|f"] = _card(
        "Regierung|noun|f",
        "Regierung",
        "noun",
        "government",
        morphology={"gender": "f", "article": "die"},
        parts=[
            CardPart(
                text="regieren",
                role="promotable",
                ref="regieren|verb|insep",
                gloss="to govern",
            )
        ],
    )

    entries = [
        OrderEntry(key="der|article|", origin="core", freq_rank=1),
        OrderEntry(key="regieren|verb|insep", origin="pulled_forward", freq_rank=3689),
        OrderEntry(key="wohnen|verb|insep", origin="pulled_forward", freq_rank=1224),
        OrderEntry(key="Regierung|noun|f", origin="core", freq_rank=287),
        OrderEntry(key="Wohnung|noun|f", origin="core", freq_rank=400),
        OrderEntry(key="bewohnen|verb|insep", origin="core", freq_rank=1500),
        OrderEntry(key="Einwohner|noun|m", origin="core", freq_rank=1600),
        OrderEntry(key="Wohnzimmer|noun|n", origin="core", freq_rank=1700),
        OrderEntry(key="Wohnort|noun|m", origin="core", freq_rank=1800),
        OrderEntry(key="Mitbewohner|noun|m", origin="core", freq_rank=1900),
    ]
    manifest = _make_manifest(entries, a1_floor=1, min_lead_time=2)

    md = render_root_order_doc(manifest, cards)

    # Summary header & Core rank vs. Corpus Lemma Rank explanation
    assert "# Root Order Reference" in md
    assert "1–5,000" in md
    assert "corpus lemma rank" in md.lower()
    assert "<= 5,000" in md

    # Section 1 heading & required columns
    assert "## 1. Moved Existing Roots" in md
    assert (
        "| Queue Pos | Original Rank | Lead Time | Root Word | Used By (Queue Pos) |"
        in md
    )

    # Sorted by current queue position ascending (#0002 regieren before #0003 wohnen)
    sec1 = md.split("## 1. Moved Existing Roots", 1)[1].split(
        "## 2. Added Modern Roots", 1
    )[0]
    pos_reg = sec1.index("`#0002`")
    pos_woh = sec1.index("`#0003`")
    assert pos_reg < pos_woh

    # Exact row details & zero truncation (all 6 dependents of wohnen listed)
    assert (
        "| `#0002` | `#3,689` | `+2` | **`regieren`** *(to govern)* "
        "| `die Regierung` (`#0004`) |"
    ) in sec1
    assert (
        "| `#0003` | `#1,224` | `+2` | **`wohnen`** *(to live, reside)* "
        "| `die Wohnung` (`#0005`), `bewohnen` (`#0006`), `der Einwohner` (`#0007`), "
        "`das Wohnzimmer` (`#0008`), `der Wohnort` (`#0009`), `der Mitbewohner` (`#0010`) |"
    ) in sec1
    assert "more" not in sec1.lower()


def test_render_added_modern_roots_section() -> None:
    """Renders Section 2 (Added Modern Roots) with Corpus Lemma Rank, Lead Time, and full dependents."""
    cards: dict[str, Card] = {
        "der|article|": _card("der|article|", "der", "article", "the"),
        "lehren|verb|insep": _card("lehren|verb|insep", "lehren", "verb", "to teach"),
        "täuschen|verb|insep": _card(
            "täuschen|verb|insep", "täuschen", "verb", "to deceive"
        ),
        "enttäuschen|verb|insep": _card(
            "enttäuschen|verb|insep",
            "enttäuschen",
            "verb",
            "to disappoint",
            parts=[
                CardPart(
                    text="täuschen",
                    role="promotable",
                    ref="täuschen|verb|insep",
                    gloss="to deceive",
                )
            ],
        ),
        "Lehrer|noun|m": _card(
            "Lehrer|noun|m",
            "Lehrer",
            "noun",
            "teacher",
            morphology={"gender": "m", "article": "der"},
            parts=[
                CardPart(
                    text="lehren",
                    role="promotable",
                    ref="lehren|verb|insep",
                    gloss="to teach",
                )
            ],
        ),
        "Lehrerin|noun|f": _card(
            "Lehrerin|noun|f",
            "Lehrerin",
            "noun",
            "female teacher",
            morphology={"gender": "f", "article": "die"},
            parts=[
                CardPart(
                    text="lehren",
                    role="promotable",
                    ref="lehren|verb|insep",
                    gloss="to teach",
                )
            ],
        ),
        "enttäuscht|adj|": _card(
            "enttäuscht|adj|",
            "enttäuscht",
            "adj",
            "disappointed",
            parts=[
                CardPart(
                    text="enttäuschen",
                    role="promotable",
                    ref="enttäuschen|verb|insep",
                    gloss="to disappoint",
                )
            ],
        ),
    }
    entries = [
        OrderEntry(key="der|article|", origin="core", freq_rank=1),
        OrderEntry(
            key="lehren|verb|insep",
            origin="added_root",
            freq_rank=None,
            lemma_rank=4753,
        ),
        OrderEntry(
            key="täuschen|verb|insep",
            origin="added_root",
            freq_rank=None,
            lemma_rank=8200,
        ),
        OrderEntry(
            key="enttäuschen|verb|insep",
            origin="added_root",
            freq_rank=None,
            lemma_rank=None,
        ),
        OrderEntry(key="Lehrer|noun|m", origin="core", freq_rank=766),
        OrderEntry(key="Lehrerin|noun|f", origin="core", freq_rank=2100),
        OrderEntry(key="enttäuscht|adj|", origin="core", freq_rank=1682),
    ]
    manifest = _make_manifest(entries, a1_floor=1, min_lead_time=2)

    md = render_root_order_doc(manifest, cards)

    assert "## 2. Added Modern Roots" in md
    sec2 = md.split("## 2. Added Modern Roots", 1)[1].split(
        "## 3. Delayed Early Compounds", 1
    )[0]
    assert (
        "| Queue Pos | Corpus Lemma Rank | Lead Time | Root Word | Used By (Queue Pos) |"
        in sec2
    )
    assert (
        "| `#0002` | `~4,753` | `+3` | **`lehren`** *(to teach)* "
        "| `der Lehrer` (`#0005`), `die Lehrerin` (`#0006`) |"
    ) in sec2
    assert (
        "| `#0003` | `~8,200` | `+1` | **`täuschen`** *(to deceive)* "
        "| `enttäuschen` (`#0004`) |"
    ) in sec2
    assert (
        "| `#0004` | — | `+3` | **`enttäuschen`** *(to disappoint)* "
        "| `enttäuscht` (`#0007`) |"
    ) in sec2
    assert sec2.index("`#0002`") < sec2.index("`#0003`") < sec2.index("`#0004`")


def test_render_delayed_early_compounds_section() -> None:
    """Renders Section 3 only for early Core Entries shifted past A1 floor + lead time by prereqs."""
    # a1_floor=2, min_lead_time=3 => threshold = #0005
    cards: dict[str, Card] = {
        "der|article|": _card("der|article|", "der", "article", "the"),
        "und|conj|": _card("und|conj|", "und", "conj", "and"),
        "Natur|noun|f": _card(
            "Natur|noun|f",
            "Natur",
            "noun",
            "nature",
            morphology={"gender": "f", "article": "die"},
        ),
        "wirken|verb|insep": _card(
            "wirken|verb|insep", "wirken", "verb", "to work, take effect"
        ),
        "mit|prep|": _card("mit|prep|", "mit", "prep", "with"),
        "außerdem|adv|": _card("außerdem|adv|", "außerdem", "adv", "moreover"),
        "natürlich|adj|": _card(
            "natürlich|adj|",
            "natürlich",
            "adj",
            "naturally, of course",
            parts=[
                CardPart(
                    text="Natur",
                    role="promotable",
                    ref="Natur|noun|f",
                    gloss="nature",
                )
            ],
        ),
        "wirklich|adj|": _card(
            "wirklich|adj|",
            "wirklich",
            "adj",
            "really, truly",
            parts=[
                CardPart(
                    text="wirken",
                    role="promotable",
                    ref="wirken|verb|insep",
                    gloss="to work",
                )
            ],
        ),
    }
    entries = [
        OrderEntry(key="der|article|", origin="core", freq_rank=1),
        OrderEntry(key="und|conj|", origin="core", freq_rank=2),
        OrderEntry(key="Natur|noun|f", origin="pulled_forward", freq_rank=689),
        OrderEntry(key="wirken|verb|insep", origin="pulled_forward", freq_rank=721),
        OrderEntry(key="mit|prep|", origin="core", freq_rank=3),
        # Nudged past #0005 without prereqs: must NOT appear in Section 3
        OrderEntry(key="außerdem|adv|", origin="core", freq_rank=5),
        # Delayed early compounds (freq_rank <= 5, pos > 5, prereq after A1 floor)
        OrderEntry(key="natürlich|adj|", origin="core", freq_rank=4),
        OrderEntry(key="wirklich|adj|", origin="core", freq_rank=5),
    ]
    manifest = _make_manifest(entries, a1_floor=2, min_lead_time=3)

    md = render_root_order_doc(manifest, cards)

    assert "## 3. Delayed Early Compounds" in md
    sec3 = md.split("## 3. Delayed Early Compounds", 1)[1]
    assert (
        "| Queue Pos | Original Rank | Delayed By | Word "
        "| Prerequisite Root (Queue Pos & Lead Time) |"
    ) in sec3
    assert (
        "| `#0007` | `#4` | `+3` | **`natürlich`** *(naturally, of course)* "
        "| `die Natur` (`#0003`, `+4`) |"
    ) in sec3
    assert (
        "| `#0008` | `#5` | `+3` | **`wirklich`** *(really, truly)* "
        "| `wirken` (`#0004`, `+4`) |"
    ) in sec3
    assert "außerdem" not in sec3
    assert sec3.index("`#0007`") < sec3.index("`#0008`")


def test_render_excluded_roots_section_and_toc() -> None:
    """Renders Section 4 with exact-case deck status, plain-English reasons, brief glosses, and fused-word note."""
    cards: dict[str, Card] = {
        "acht|num|": _card("acht|num|", "acht", "num", "eight"),
        "Mädchen|noun|n": _card(
            "Mädchen|noun|n",
            "Mädchen",
            "noun",
            "girl",
            morphology={"gender": "n", "article": "das"},
            parts=[
                CardPart(
                    text="Magd",
                    role="excluded",
                    reason="archaic",
                    gloss="maidservant",
                )
            ],
        ),
        "Wirtschaft|noun|f": _card(
            "Wirtschaft|noun|f",
            "Wirtschaft",
            "noun",
            "economy",
            morphology={"gender": "f", "article": "die"},
            parts=[
                CardPart(
                    text="Wirt",
                    role="excluded",
                    reason="opaque",
                    gloss="pubkeeper; innkeeper",
                )
            ],
        ),
        "beachten|verb|insep": _card(
            "beachten|verb|insep",
            "beachten",
            "verb",
            "to pay attention to",
            parts=[
                CardPart(
                    text="Acht",
                    role="excluded",
                    reason="bound",
                    gloss="attention | heed",
                )
            ],
        ),
        "Spanier|noun|m": _card(
            "Spanier|noun|m",
            "Spanier",
            "noun",
            "Spaniard",
            morphology={"gender": "m", "article": "der"},
            parts=[
                CardPart(
                    text="Spanien",
                    role="excluded",
                    reason="low_freq",
                    gloss="Spain (a country in Southern Europe, including most of the Iberian peninsula)",
                )
            ],
        ),
        "Landwirt|noun|m": _card(
            "Landwirt|noun|m",
            "Landwirt",
            "noun",
            "farmer",
            morphology={"gender": "m", "article": "der"},
            parts=[
                CardPart(
                    text="Wirt",
                    role="excluded",
                    reason="opaque",
                    gloss="host; caretaker",
                )
            ],
        ),
        "Wirt|noun|m": _card(
            "Wirt|noun|m",
            "Wirt",
            "noun",
            "innkeeper; host",
            morphology={"gender": "m", "article": "der"},
        ),
    }
    entries = [
        OrderEntry(key="acht|num|", origin="core", freq_rank=1),
        OrderEntry(key="Mädchen|noun|n", origin="core", freq_rank=2),
        OrderEntry(key="Wirtschaft|noun|f", origin="core", freq_rank=3),
        OrderEntry(key="beachten|verb|insep", origin="core", freq_rank=4),
        OrderEntry(key="Spanier|noun|m", origin="core", freq_rank=5),
        OrderEntry(key="Landwirt|noun|m", origin="core", freq_rank=6),
        OrderEntry(key="Wirt|noun|m", origin="core", freq_rank=7),
    ]
    manifest = _make_manifest(entries, a1_floor=1, min_lead_time=2)

    md = render_root_order_doc(manifest, cards)

    # Top jump links to all 4 sections
    for anchor in (
        "#1-moved-existing-roots",
        "#2-added-modern-roots",
        "#3-delayed-early-compounds",
        "#4-excluded-roots",
    ):
        assert f"({anchor})" in md

    assert "## 4. Excluded Roots" in md
    sec4 = md.split("## 4. Excluded Roots", 1)[1]
    assert "**4**" in sec4 and "**5**" in sec4
    assert (
        "| Excluded Root | Deck Status | Reason Excluded | Appears In (Queue Pos) |"
        in sec4
    )

    # Sorted by first dependent card's queue pos ascending: Magd (#0002) < Wirt (#0003) < Acht (#0004) < Spanien (#0005)
    assert (
        "| **`Magd`** *(maidservant)* | Not added | Archaic or bound "
        "| `das Mädchen` (`#0002`) |"
    ) in sec4
    assert (
        "| **`Wirt`** *(pubkeeper; innkeeper)* | In deck (#0007) | Meaning drifted / opaque "
        "| `die Wirtschaft` (`#0003`), `der Landwirt` (`#0006`) |"
    ) in sec4
    # Exact-case lookup: Acht must NOT match lowercase acht (#0001); pipe escaped cleanly
    assert (
        r"| **`Acht`** *(attention \| heed)* | Not added | Archaic or bound "
        "| `beachten` (`#0004`) |"
    ) in sec4
    # Verbose parenthetical shortened cleanly
    assert (
        "| **`Spanien`** *(Spain)* | Not added | Low frequency "
        "| `der Spanier` (`#0005`) |"
    ) in sec4
    assert (
        sec4.index("**`Magd`**")
        < sec4.index("**`Wirt`**")
        < sec4.index("**`Acht`**")
        < sec4.index("**`Spanien`**")
    )
    # Fused function words note
    assert "allerdings" in sec4
    assert "trotzdem" in sec4
    assert "vielleicht" in sec4


def test_render_excluded_gloss_cleanup_and_multi_deck_positions() -> None:
    """Normalizes redundant historical-root glosses, long clauses, and multi-entry deck status."""
    cards: dict[str, Card] = {
        "See|noun|m": _card(
            "See|noun|m",
            "See",
            "noun",
            "lake",
            morphology={"gender": "m", "article": "der"},
        ),
        "See|noun|f": _card(
            "See|noun|f",
            "See",
            "noun",
            "sea",
            morphology={"gender": "f", "article": "die"},
        ),
        "Angelegenheit|noun|f": _card(
            "Angelegenheit|noun|f",
            "Angelegenheit",
            "noun",
            "matter",
            morphology={"gender": "f", "article": "die"},
            parts=[
                CardPart(
                    text="angelegen",
                    role="excluded",
                    reason="low_freq",
                    gloss="historical root (angelegen)",
                )
            ],
        ),
        "Kanzler|noun|m": _card(
            "Kanzler|noun|m",
            "Kanzler",
            "noun",
            "chancellor",
            morphology={"gender": "m", "article": "der"},
            parts=[
                CardPart(
                    text="Kanzel",
                    role="excluded",
                    reason="opaque",
                    gloss="pulpit; raised, enclosed platform in a church from which a preacher preaches",
                )
            ],
        ),
        "Getränk|noun|n": _card(
            "Getränk|noun|n",
            "Getränk",
            "noun",
            "beverage",
            morphology={"gender": "n", "article": "das"},
            parts=[
                CardPart(
                    text="Trank",
                    role="excluded",
                    reason="low_freq",
                    gloss="a drink, generally mixed of several ingredients, and often for magical effect",
                )
            ],
        ),
        "Seemann|noun|m": _card(
            "Seemann|noun|m",
            "Seemann",
            "noun",
            "sailor",
            morphology={"gender": "m", "article": "der"},
            parts=[
                CardPart(
                    text="See",
                    role="excluded",
                    reason="opaque",
                    gloss="sea",
                )
            ],
        ),
    }
    entries = [
        OrderEntry(key="See|noun|m", origin="core", freq_rank=1),
        OrderEntry(key="See|noun|f", origin="core", freq_rank=2),
        OrderEntry(key="Angelegenheit|noun|f", origin="core", freq_rank=3),
        OrderEntry(key="Kanzler|noun|m", origin="core", freq_rank=4),
        OrderEntry(key="Getränk|noun|n", origin="core", freq_rank=5),
        OrderEntry(key="Seemann|noun|m", origin="core", freq_rank=6),
    ]
    manifest = _make_manifest(entries, a1_floor=1, min_lead_time=2)

    md = render_root_order_doc(manifest, cards)
    sec4 = md.split("## 4. Excluded Roots", 1)[1]

    assert "| **`angelegen`** *(historical root)* | Not added |" in sec4
    assert "| **`Kanzel`** *(pulpit)* | Not added |" in sec4
    assert "| **`Trank`** *(a drink)* | Not added |" in sec4
    assert "| **`See`** *(sea)* | In deck (#0001, #0002) |" in sec4


def test_cli_generate_root_order_doc_output_and_check(tmp_path: Path) -> None:
    """CLI writes deterministic Markdown to --output and --check enforces exact byte parity."""
    cards_dir = tmp_path / "deck" / "cards"
    order_path = tmp_path / "deck" / "order.yaml"
    out_path = tmp_path / "out" / "ROOT_ORDER.md"

    cards: dict[str, Card] = {
        "der|article|": _card("der|article|", "der", "article", "the"),
        "Natur|noun|f": _card(
            "Natur|noun|f",
            "Natur",
            "noun",
            "nature",
            morphology={"gender": "f", "article": "die"},
        ),
        "lehren|verb|insep": _card("lehren|verb|insep", "lehren", "verb", "to teach"),
        "natürlich|adj|": _card(
            "natürlich|adj|",
            "natürlich",
            "adj",
            "naturally",
            parts=[
                CardPart(
                    text="Natur",
                    role="promotable",
                    ref="Natur|noun|f",
                    gloss="nature",
                )
            ],
        ),
        "Lehrer|noun|m": _card(
            "Lehrer|noun|m",
            "Lehrer",
            "noun",
            "teacher",
            morphology={"gender": "m", "article": "der"},
            parts=[
                CardPart(
                    text="lehren",
                    role="promotable",
                    ref="lehren|verb|insep",
                    gloss="to teach",
                )
            ],
        ),
    }
    entries = [
        OrderEntry(key="der|article|", origin="core", freq_rank=1),
        OrderEntry(key="Natur|noun|f", origin="pulled_forward", freq_rank=689),
        OrderEntry(
            key="lehren|verb|insep",
            origin="added_root",
            freq_rank=None,
            lemma_rank=4753,
        ),
        OrderEntry(key="natürlich|adj|", origin="core", freq_rank=3),
        OrderEntry(key="Lehrer|noun|m", origin="core", freq_rank=766),
    ]
    manifest = _make_manifest(entries, a1_floor=1, min_lead_time=2)
    save_cards(cards, cards_dir)
    save_order(manifest, order_path, allow_overwrite=True)

    runner = CliRunner()

    # 1. --check fails non-zero when target file is missing
    missing_res = runner.invoke(
        cli_main,
        [
            "generate-root-order-doc",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--output",
            str(out_path),
            "--check",
        ],
    )
    assert missing_res.exit_code != 0
    assert not out_path.exists()

    # 2. Default write mode creates parent dir and writes exact deterministic output
    write_res = runner.invoke(
        cli_main,
        [
            "generate-root-order-doc",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--output",
            str(out_path),
        ],
    )
    assert write_res.exit_code == 0, write_res.output
    assert out_path.is_file()
    expected = render_root_order_doc(manifest, cards)
    assert out_path.read_bytes() == expected.encode("utf-8")

    # 3. --check exits 0 when target matches byte-for-byte
    ok_res = runner.invoke(
        cli_main,
        [
            "generate-root-order-doc",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--output",
            str(out_path),
            "--check",
        ],
    )
    assert ok_res.exit_code == 0, ok_res.output

    # 4. --check exits non-zero when target is stale (even by 1 byte)
    out_path.write_text(expected + "\n", encoding="utf-8")
    stale_res = runner.invoke(
        cli_main,
        [
            "generate-root-order-doc",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--output",
            str(out_path),
            "--check",
        ],
    )
    assert stale_res.exit_code != 0


def test_committed_root_order_doc_exact_byte_parity_and_counts() -> None:
    """Committed docs/ROOT_ORDER.md matches deterministic renderer byte-for-byte with exact v1.0 counts (REQ-DOC-05/06)."""
    cards = load_cards(REPO_ROOT / "deck" / "cards")
    manifest = load_order(REPO_ROOT / "deck" / "order.yaml")
    doc_path = REPO_ROOT / DEFAULT_ROOT_ORDER_DOC_PATH
    assert doc_path.is_file(), f"Missing committed Root Order doc: {doc_path}"

    expected = render_root_order_doc(manifest, cards)
    actual_bytes = doc_path.read_bytes()
    assert actual_bytes == expected.encode("utf-8"), (
        "Committed docs/ROOT_ORDER.md is out of date. "
        "Run `uv run anki-german generate-root-order-doc` to regenerate."
    )

    # Verify CLI --check agrees on the live committed repository files
    runner = CliRunner()
    res = runner.invoke(
        cli_main,
        [
            "generate-root-order-doc",
            "--cards-dir",
            str(REPO_ROOT / "deck" / "cards"),
            "--order",
            str(REPO_ROOT / "deck" / "order.yaml"),
            "--output",
            str(doc_path),
            "--check",
        ],
    )
    assert res.exit_code == 0, res.output

    # Verify exact row counts for all 4 sections against independent spec counts
    sec1 = expected.split("## 1. Moved Existing Roots", 1)[1].split(
        "## 2. Added Modern Roots", 1
    )[0]
    sec2 = expected.split("## 2. Added Modern Roots", 1)[1].split(
        "## 3. Delayed Early Compounds", 1
    )[0]
    sec3 = expected.split("## 3. Delayed Early Compounds", 1)[1].split(
        "## 4. Excluded Roots", 1
    )[0]
    sec4 = expected.split("## 4. Excluded Roots", 1)[1]

    def _data_rows(section: str) -> list[str]:
        rows = [
            line
            for line in section.splitlines()
            if line.startswith("| ") and not line.startswith("| ---")
        ]
        # Exclude the table header row
        return rows[1:]

    assert len(_data_rows(sec1)) == 257
    assert len(_data_rows(sec2)) == 141
    assert len(_data_rows(sec3)) == 3
    assert len(_data_rows(sec4)) == 146
    assert "**146**" in sec4 and "**161**" in sec4
    # Zero truncation anywhere in dependent lists
    assert "+1 more" not in expected and " more)" not in expected
