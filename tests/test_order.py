"""Offline deterministic unit & regression tests for src/anki_german/order.py (Ticket #16)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from anki_german.compounds import analyze_lexicon
from anki_german.order import (
    PlanBundle,
    build_clean_plan,
    verify_order_invariants,
)
from anki_german.vocab import LexiconEntry, make_lexicon_entry_from_wiki
from anki_german.wiktionary import WiktionaryEntry, WiktionaryIndex


def _make_entry(
    word: str,
    pos: str = "noun",
    *,
    glosses: list[str] | None = None,
    ipa: str = "/test/",
    morph: dict[str, Any] | None = None,
    etymology_text: str = "",
    etymology_templates: list[dict[str, Any]] | None = None,
    is_archaic: bool = False,
    is_inflection_only: bool = False,
    sense_tags: list[str] | None = None,
    all_sense_tags: list[str] | None = None,
    head_expansion: str = "",
    has_clean_bundesdeutsch_sense: bool = True,
) -> WiktionaryEntry:
    if morph is None:
        if pos == "noun":
            morph = {"gender": "m"}
        elif pos == "verb":
            morph = {"separable": False}
        else:
            morph = {}
    return WiktionaryEntry(
        word=word,
        pos=pos,
        etymology_text=etymology_text,
        etymology_templates=etymology_templates or [],
        glosses=glosses if glosses is not None else [f"meaning of {word}"],
        ipa=ipa,
        is_archaic=is_archaic,
        is_inflection_only=is_inflection_only,
        morph=morph,
        sense_tags=sense_tags or [],
        all_sense_tags=all_sense_tags or [],
        head_expansion=head_expansion,
        has_clean_bundesdeutsch_sense=has_clean_bundesdeutsch_sense,
    )


def _create_wiki(
    tmp_path: Path,
    entries: list[WiktionaryEntry],
    form_ofs: list[tuple[str, str, str, list[str], bool]] | None = None,
    name: str = "wiki.db",
) -> WiktionaryIndex:
    db_path = tmp_path / name
    con = sqlite3.connect(db_path)
    con.execute(
        """
        CREATE TABLE entries (
            id INTEGER PRIMARY KEY,
            word TEXT NOT NULL,
            word_lower TEXT NOT NULL,
            pos TEXT NOT NULL,
            etymology_text TEXT NOT NULL,
            etymology_templates TEXT NOT NULL,
            glosses TEXT NOT NULL,
            ipa TEXT NOT NULL,
            is_archaic INTEGER NOT NULL DEFAULT 0,
            is_inflection_only INTEGER NOT NULL DEFAULT 0,
            morph_json TEXT NOT NULL DEFAULT '{}',
            sense_tags TEXT NOT NULL DEFAULT '[]',
            all_sense_tags TEXT NOT NULL DEFAULT '[]',
            head_expansion TEXT NOT NULL DEFAULT '',
            has_clean_bundesdeutsch_sense INTEGER NOT NULL DEFAULT 1
        )
        """
    )
    con.execute(
        """
        CREATE TABLE form_of (
            form_exact TEXT NOT NULL,
            form_lower TEXT NOT NULL,
            lemma TEXT NOT NULL,
            pos TEXT NOT NULL,
            tags TEXT NOT NULL,
            is_archaic_or_dialectal INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    for e in entries:
        con.execute(
            """
            INSERT INTO entries (
                word, word_lower, pos, etymology_text, etymology_templates,
                glosses, ipa, is_archaic, is_inflection_only, morph_json,
                sense_tags, all_sense_tags, head_expansion, has_clean_bundesdeutsch_sense
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                e.word,
                e.word.lower(),
                e.pos,
                e.etymology_text,
                json.dumps(e.etymology_templates, ensure_ascii=False),
                json.dumps(e.glosses, ensure_ascii=False),
                e.ipa,
                1 if e.is_archaic else 0,
                1 if e.is_inflection_only else 0,
                json.dumps(e.morph, ensure_ascii=False),
                json.dumps(e.sense_tags, ensure_ascii=False),
                json.dumps(e.all_sense_tags, ensure_ascii=False),
                e.head_expansion,
                1 if e.has_clean_bundesdeutsch_sense else 0,
            ),
        )
    for form_exact, lemma, pos, tags, is_arch in form_ofs or []:
        con.execute(
            """
            INSERT INTO form_of (
                form_exact, form_lower, lemma, pos, tags, is_archaic_or_dialectal
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                form_exact,
                form_exact.lower(),
                lemma,
                pos,
                json.dumps(tags, ensure_ascii=False),
                1 if is_arch else 0,
            ),
        )
    con.commit()
    con.close()
    return WiktionaryIndex(db_path)


def _make_filler_lexicon(
    count: int,
    *,
    overrides: dict[int, WiktionaryEntry] | None = None,
    non_prod_ranks: set[int] | None = None,
) -> tuple[list[WiktionaryEntry], list[LexiconEntry]]:
    """Create a synthetic lexicon of `count` entries with optional custom entries at specific ranks."""
    overrides = overrides or {}
    non_prod_ranks = non_prod_ranks or set()
    wiki_entries: list[WiktionaryEntry] = []
    lex: list[LexiconEntry] = []
    for r in range(1, count + 1):
        if r in overrides:
            we = overrides[r]
        elif r in non_prod_ranks:
            we = _make_entry(f"intj{r}", "intj", glosses=[f"interjection {r}"])
        else:
            we = _make_entry(
                f"Wort{r}", "noun", morph={"gender": "n"}, glosses=[f"word {r}"]
            )
        wiki_entries.append(we)
        le = make_lexicon_entry_from_wiki(
            we, rank=r, zipf=max(3.0, 6.0 - r * 0.005), score=6.0 - r * 0.005
        )
        if r in non_prod_ranks:
            le.make_prod = False
        lex.append(le)
    return wiki_entries, lex


def _prod_positions(bundle: PlanBundle) -> dict[str, int]:
    prod_pos: dict[str, int] = {}
    p = 0
    for it in bundle.items:
        if it.make_prod:
            p += 1
            prod_pos[it.canonical_key] = p
    return prod_pos


class TestStrictA1FloorAndLeadTimeF01:
    """F01 & ADR-0002: Strict A1 Floor (#0001..#0100) + Strict Lead Time >= 80 in Recognition & Production."""

    def test_early_compounds_shift_past_180_preserving_a1_floor_and_lead_time_80(
        self, tmp_path: Path
    ) -> None:
        overrides = {
            151: _make_entry(
                "natürlich",
                "adj",
                glosses=["natural"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "Natur", "3": "lich"}}
                ],
            ),
            160: _make_entry(
                "wirklich",
                "adj",
                glosses=["real, really"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "wirken", "3": "lich"}}
                ],
            ),
            164: _make_entry(
                "richtig",
                "adj",
                glosses=["correct"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "recht", "3": "ig"}}
                ],
            ),
            350: _make_entry(
                "Natur", "noun", morph={"gender": "f"}, glosses=["nature"]
            ),
            360: _make_entry("wirken", "verb", glosses=["to work, have an effect"]),
            370: _make_entry("recht", "adj", glosses=["right"]),
        }
        wiki_entries, lex = _make_filler_lexicon(450, overrides=overrides)
        ranks = {e.lemma: e.rank for e in lex}

        with _create_wiki(tmp_path, wiki_entries) as wiki:
            analyses = analyze_lexicon(lex, wiki, lemma_ranks=ranks)
            bundle = build_clean_plan(
                lex, analyses, wiki, lead_gap=80, a1_floor=100, lemma_ranks=ranks
            )

        ok, viols = verify_order_invariants(bundle)
        assert ok, f"Unexpected invariant violations: {viols}"

        # A1 Floor (#0001..#0100) is 100% pure core
        a1_items = [it for it in bundle.items if it.position <= 100]
        assert len(a1_items) == 100
        assert all(it.origin == "core" for it in a1_items)

        by_lemma = {it.lemma: it for it in bundle.items}
        for root_l, dep_l in [
            ("Natur", "natürlich"),
            ("wirken", "wirklich"),
            ("recht", "richtig"),
        ]:
            assert by_lemma[root_l].position >= 101
            assert by_lemma[root_l].origin == "pulled_forward"
            assert by_lemma[dep_l].position - by_lemma[root_l].position >= 80
            assert by_lemma[dep_l].position >= 181

    def test_latent_a1_floor_breach_blocked_when_rank_le_100_depends_on_rank_gt_100(
        self, tmp_path: Path
    ) -> None:
        overrides = {
            90: _make_entry(
                "Frühwort",
                "noun",
                morph={"gender": "n"},
                glosses=["early compound"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "Spätwurzel", "3": "er"}}
                ],
            ),
            240: _make_entry(
                "Spätwurzel", "noun", morph={"gender": "f"}, glosses=["late root"]
            ),
        }
        wiki_entries, lex = _make_filler_lexicon(350, overrides=overrides)
        ranks = {e.lemma: e.rank for e in lex}

        with _create_wiki(tmp_path, wiki_entries) as wiki:
            analyses = analyze_lexicon(lex, wiki, lemma_ranks=ranks)
            bundle = build_clean_plan(
                lex, analyses, wiki, lead_gap=80, a1_floor=100, lemma_ranks=ranks
            )

        # A1 Floor MUST remain 100% pure core!
        assert all(it.origin == "core" for it in bundle.items[:100])
        by_lemma = {it.lemma: it for it in bundle.items}
        assert by_lemma["Spätwurzel"].position >= 101
        assert by_lemma["Frühwort"].position - by_lemma["Spätwurzel"].position >= 80

    def test_mid_deck_drift_and_production_subdeck_lead_time_ge_80_with_non_prod_items(
        self, tmp_path: Path
    ) -> None:
        # Place several non-prod interjections AND multiple overlapping pulled roots in mid-deck
        overrides = {
            220: _make_entry(
                "KompositumA",
                "noun",
                morph={"gender": "n"},
                glosses=["compound A"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "WurzelA", "3": "ung"}}
                ],
            ),
            225: _make_entry(
                "KompositumB",
                "noun",
                morph={"gender": "n"},
                glosses=["compound B"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "WurzelB", "3": "ung"}}
                ],
            ),
            230: _make_entry(
                "KompositumC",
                "noun",
                morph={"gender": "n"},
                glosses=["compound C"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "WurzelC", "3": "ung"}}
                ],
            ),
            300: _make_entry(
                "Tastatur",
                "noun",
                morph={"gender": "f"},
                glosses=["keyboard"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "Taste", "3": "ur"}}
                ],
            ),
            340: _make_entry(
                "WurzelA", "noun", morph={"gender": "f"}, glosses=["root A"]
            ),
            345: _make_entry(
                "WurzelB", "noun", morph={"gender": "f"}, glosses=["root B"]
            ),
            350: _make_entry(
                "WurzelC", "noun", morph={"gender": "f"}, glosses=["root C"]
            ),
            380: _make_entry("Taste", "noun", morph={"gender": "f"}, glosses=["key"]),
        }
        non_prod = {155, 175, 195, 215, 240, 260, 280}
        wiki_entries, lex = _make_filler_lexicon(
            420, overrides=overrides, non_prod_ranks=non_prod
        )
        ranks = {e.lemma: e.rank for e in lex}

        with _create_wiki(tmp_path, wiki_entries) as wiki:
            analyses = analyze_lexicon(lex, wiki, lemma_ranks=ranks)
            bundle = build_clean_plan(
                lex, analyses, wiki, lead_gap=80, a1_floor=100, lemma_ranks=ranks
            )

        ok, viols = verify_order_invariants(bundle)
        assert ok, f"Unexpected invariant violations: {viols}"

        by_key = {it.canonical_key: it for it in bundle.items}
        prod_pos = _prod_positions(bundle)
        for it in bundle.items:
            for pk in it.prereq_keys:
                root = by_key[pk]
                if root.origin in {"pulled_forward", "added_missing"}:
                    assert it.position - root.position >= 80
                    if root.make_prod and it.make_prod:
                        assert prod_pos[it.canonical_key] - prod_pos[pk] >= 80


class TestRecursiveAddedRootsF02:
    """F02: Recursive decomposition & scheduling of Added Roots (0 inversions + sub-root discovery + lemma_rank)."""

    def test_added_root_decomposed_and_scheduled_after_its_own_core_and_added_subroots(
        self, tmp_path: Path
    ) -> None:
        overrides = {
            # Core compound depending on Added Root `enttäuschen`, which itself depends on late Core `täuschen`
            260: _make_entry(
                "Enttäuschung",
                "noun",
                morph={"gender": "f"},
                glosses=["disappointment"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "enttäuschen", "3": "ung"}}
                ],
            ),
            400: _make_entry("täuschen", "verb", glosses=["to deceive"]),
            # Core word depending on Added Root `erstaunen`, which depends on missing sub-root `staunen` (<= 15k)
            320: _make_entry(
                "erstaunlich",
                "adj",
                glosses=["astonishing"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "erstaunen", "3": "lich"}}
                ],
            ),
            # Core word depending on Added Root `verwirren`, whose sub-root `wirr` (#22,180 > 15k) must NOT be added
            330: _make_entry(
                "Verwirrung",
                "noun",
                morph={"gender": "f"},
                glosses=["confusion"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "verwirren", "3": "ung"}}
                ],
            ),
            # Core word depending on Added Root `wandeln` (Guardrail 5: modern reflexive gloss first)
            340: _make_entry(
                "verwandeln",
                "verb",
                glosses=["to transform"],
                etymology_templates=[
                    {"name": "pre", "args": {"1": "de", "2": "ver", "3": "wandeln"}}
                ],
            ),
        }
        wiki_entries, lex = _make_filler_lexicon(450, overrides=overrides)
        # Add non-core Wiktionary entries (Added Roots + sub-roots)
        wiki_entries.extend(
            [
                _make_entry(
                    "enttäuschen",
                    "verb",
                    glosses=["to disappoint"],
                    etymology_templates=[
                        {
                            "name": "pre",
                            "args": {"1": "de", "2": "ent", "3": "täuschen"},
                        }
                    ],
                ),
                _make_entry(
                    "erstaunen",
                    "verb",
                    glosses=["to astonish"],
                    etymology_templates=[
                        {"name": "pre", "args": {"1": "de", "2": "er", "3": "staunen"}}
                    ],
                ),
                _make_entry("staunen", "verb", glosses=["to be amazed"]),
                _make_entry(
                    "verwirren",
                    "verb",
                    glosses=["to confuse"],
                    etymology_templates=[
                        {"name": "pre", "args": {"1": "de", "2": "ver", "3": "wirr"}}
                    ],
                ),
                _make_entry("wirr", "adj", glosses=["confused, tangled"]),
                _make_entry(
                    "wandeln",
                    "verb",
                    glosses=["to wander, to stroll", "to change, transform"],
                ),
            ]
        )
        ranks = {e.lemma: e.rank for e in lex}
        ranks.update(
            {
                "enttäuschen": 6_500,
                "erstaunen": 7_100,
                "staunen": 5_384,
                "verwirren": 8_200,
                "wirr": 22_180,  # > 15,000 -> MUST NOT be added!
                "wandeln": 3_744,
            }
        )

        with _create_wiki(tmp_path, wiki_entries) as wiki:
            analyses = analyze_lexicon(lex, wiki, lemma_ranks=ranks)
            bundle = build_clean_plan(
                lex, analyses, wiki, lead_gap=80, a1_floor=100, lemma_ranks=ranks
            )

        ok, viols = verify_order_invariants(bundle)
        assert ok, f"Unexpected invariant violations: {viols}"

        by_lemma = {it.lemma: it for it in bundle.items}

        # 1. enttäuschen decomposed AND scheduled AFTER täuschen with >= 80 lead time!
        assert by_lemma["enttäuschen"].origin == "added_missing"
        assert by_lemma["enttäuschen"].kind == "derivation"
        assert by_lemma["enttäuschen"].lemma_rank == 6_500
        assert "ent-" in by_lemma["enttäuschen"].bound_affixes
        assert "täuschen|verb|insep" in by_lemma["enttäuschen"].prereq_keys
        assert by_lemma["enttäuschen"].position - by_lemma["täuschen"].position >= 80
        assert (
            by_lemma["Enttäuschung"].position - by_lemma["enttäuschen"].position >= 80
        )

        # 2. Recursive Added Root discovery: staunen -> erstaunen -> erstaunlich
        assert "staunen" in by_lemma
        assert by_lemma["staunen"].origin == "added_missing"
        assert by_lemma["staunen"].lemma_rank == 5_384
        assert by_lemma["erstaunen"].position - by_lemma["staunen"].position >= 80
        assert by_lemma["erstaunlich"].position - by_lemma["erstaunen"].position >= 80

        # 3. Sub-root wirr (> 15,000) excluded, NOT added to plan
        assert "wirr" not in by_lemma
        assert (
            by_lemma["verwirren"].lexical_parts[0].get("status") == "skipped_low_freq"
        )
        assert by_lemma["verwirren"].lexical_parts[0].get("part_gloss") != ""

        # 4. Guardrail 5: wandeln Added Root puts modern reflexive "to change, transform" first
        assert "wandeln" in by_lemma
        assert (
            "change" in by_lemma["wandeln"].glosses[0].lower()
            or "transform" in by_lemma["wandeln"].glosses[0].lower()
        )


class TestDepthCapsF03:
    """F03: Deck-wide DAG depth <= 3 and early-ramp (#0101..#0300) DAG depth <= 2 without rank exemptions."""

    def test_depth_4_chain_capped_deck_wide_while_preserving_lexical_parts(
        self, tmp_path: Path
    ) -> None:
        # Unabhängigkeit -> Abhängigkeit -> abhängig -> abhängen -> hängen (depth 4!)
        overrides = {
            350: _make_entry("hängen", "verb", glosses=["to hang"]),
            380: _make_entry(
                "abhängig",
                "adj",
                glosses=["dependent"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "abhängen", "3": "ig"}}
                ],
            ),
            410: _make_entry(
                "Abhängigkeit",
                "noun",
                morph={"gender": "f"},
                glosses=["dependence"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "abhängig", "3": "keit"}}
                ],
            ),
            440: _make_entry(
                "Unabhängigkeit",
                "noun",
                morph={"gender": "f"},
                glosses=["independence"],
                etymology_templates=[
                    {"name": "pre", "args": {"1": "de", "2": "un", "3": "Abhängigkeit"}}
                ],
            ),
        }
        wiki_entries, lex = _make_filler_lexicon(500, overrides=overrides)
        wiki_entries.append(
            _make_entry(
                "abhängen",
                "verb",
                morph={"separable": True},
                glosses=["to depend on"],
                etymology_templates=[
                    {"name": "af", "args": {"1": "de", "2": "ab-", "3": "hängen"}}
                ],
            )
        )
        ranks = {e.lemma: e.rank for e in lex}
        ranks["abhängen"] = 3_690

        with _create_wiki(tmp_path, wiki_entries) as wiki:
            analyses = analyze_lexicon(lex, wiki, lemma_ranks=ranks)
            bundle = build_clean_plan(
                lex, analyses, wiki, lead_gap=80, a1_floor=100, lemma_ranks=ranks
            )

        ok, viols = verify_order_invariants(bundle)
        assert ok, f"Unexpected invariant violations: {viols}"
        assert len(bundle.depth_capped_edges) >= 1

        # Verify max DAG depth <= 3 across ENTIRE deck
        deps_map = {it.canonical_key: list(it.prereq_keys) for it in bundle.items}
        memo: dict[str, int] = {}

        def _depth(k: str) -> int:
            if k not in memo:
                ps = deps_map.get(k, [])
                memo[k] = 0 if not ps else 1 + max(_depth(p) for p in ps)
            return memo[k]

        assert max(_depth(k) for k in deps_map) <= 3

        # Linguistic lexical_parts on Unabhängigkeit remain intact!
        by_lemma = {it.lemma: it for it in bundle.items}
        assert any(
            p["part"] == "Abhängigkeit"
            for p in by_lemma["Unabhängigkeit"].lexical_parts
        )

    def test_early_ramp_101_to_300_caps_depth_to_2_even_when_prereq_rank_is_earlier(
        self, tmp_path: Path
    ) -> None:
        # Kette0 (#20) -> Kette1 (#120) -> Kette2 (#190) -> Kette3 (#250):
        # Every prereq has pe.rank < e.rank, yet Kette3 lands in #101..#300 with depth 3!
        overrides = {
            20: _make_entry(
                "Kette0", "noun", morph={"gender": "f"}, glosses=["base 0"]
            ),
            120: _make_entry(
                "Kette1",
                "noun",
                morph={"gender": "f"},
                glosses=["derived 1"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "Kette0", "3": "ung"}}
                ],
            ),
            190: _make_entry(
                "Kette2",
                "noun",
                morph={"gender": "f"},
                glosses=["derived 2"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "Kette1", "3": "heit"}}
                ],
            ),
            250: _make_entry(
                "Kette3",
                "noun",
                morph={"gender": "f"},
                glosses=["derived 3"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "Kette2", "3": "keit"}}
                ],
            ),
        }
        wiki_entries, lex = _make_filler_lexicon(360, overrides=overrides)
        ranks = {e.lemma: e.rank for e in lex}

        with _create_wiki(tmp_path, wiki_entries) as wiki:
            analyses = analyze_lexicon(lex, wiki, lemma_ranks=ranks)
            bundle = build_clean_plan(
                lex,
                analyses,
                wiki,
                lead_gap=80,
                a1_floor=100,
                early_rank_cutoff=300,
                early_max_depth=2,
                lemma_ranks=ranks,
            )

        ok, viols = verify_order_invariants(bundle)
        assert ok, f"Unexpected invariant violations: {viols}"

        deps_map = {it.canonical_key: list(it.prereq_keys) for it in bundle.items}
        memo: dict[str, int] = {}

        def _depth(k: str) -> int:
            if k not in memo:
                ps = deps_map.get(k, [])
                memo[k] = 0 if not ps else 1 + max(_depth(p) for p in ps)
            return memo[k]

        for it in bundle.items:
            if 101 <= it.position <= 300:
                assert _depth(it.canonical_key) <= 2, (
                    f"{it.canonical_key} at #{it.position} has depth {_depth(it.canonical_key)}"
                )
        assert any(
            d["parent_key"] == "Kette3|noun|f" for d in bundle.depth_capped_edges
        )


class TestPrerequisiteForInvariantsAndDeckOrderF16F18F19:
    """F16 (needed_for queue positions), F18 (zero-slack verify_order_invariants), F19 (DeckOrder bridge & freeze guard)."""

    def test_f16_needed_for_displays_emitted_queue_positions_not_freq_rank(
        self, tmp_path: Path
    ) -> None:
        overrides = {
            151: _make_entry(
                "natürlich",
                "adj",
                glosses=["natural"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "Natur", "3": "lich"}}
                ],
            ),
            350: _make_entry(
                "Natur", "noun", morph={"gender": "f"}, glosses=["nature"]
            ),
            280: _make_entry(
                "Enttäuschung",
                "noun",
                morph={"gender": "f"},
                glosses=["disappointment"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "enttäuschen", "3": "ung"}}
                ],
            ),
            410: _make_entry("täuschen", "verb", glosses=["to deceive"]),
        }
        wiki_entries, lex = _make_filler_lexicon(440, overrides=overrides)
        wiki_entries.append(
            _make_entry(
                "enttäuschen",
                "verb",
                glosses=["to disappoint"],
                etymology_templates=[
                    {"name": "pre", "args": {"1": "de", "2": "ent", "3": "täuschen"}}
                ],
            )
        )
        ranks = {e.lemma: e.rank for e in lex}
        ranks["enttäuschen"] = 6_500

        with _create_wiki(tmp_path, wiki_entries) as wiki:
            analyses = analyze_lexicon(lex, wiki, lemma_ranks=ranks)
            bundle = build_clean_plan(
                lex, analyses, wiki, lead_gap=80, a1_floor=100, lemma_ranks=ranks
            )

        by_lemma = {it.lemma: it for it in bundle.items}
        # natürlich shifted past #180 (pos != freq_rank 151); needed_for MUST show exact emitted position!
        nat_pos = by_lemma["natürlich"].position
        assert nat_pos != 151
        assert f"natürlich (#{nat_pos})" in by_lemma["Natur"].needed_for

        # Added Root dependent enttäuschen ALSO gets (#position) in täuschen.needed_for!
        ent_pos = by_lemma["enttäuschen"].position
        assert f"enttäuschen (#{ent_pos})" in by_lemma["täuschen"].needed_for

    def test_f18_verify_order_invariants_catches_all_violation_classes(
        self, tmp_path: Path
    ) -> None:
        overrides = {
            250: _make_entry(
                "Kompositum",
                "noun",
                morph={"gender": "n"},
                glosses=["compound"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "Wurzel", "3": "ung"}}
                ],
            ),
            350: _make_entry("Wurzel", "noun", morph={"gender": "f"}, glosses=["root"]),
        }
        wiki_entries, lex = _make_filler_lexicon(400, overrides=overrides)
        ranks = {e.lemma: e.rank for e in lex}
        with _create_wiki(tmp_path, wiki_entries) as wiki:
            analyses = analyze_lexicon(lex, wiki, lemma_ranks=ranks)
            bundle = build_clean_plan(
                lex, analyses, wiki, lead_gap=80, a1_floor=100, lemma_ranks=ranks
            )

        ok, viols = verify_order_invariants(bundle)
        assert ok and viols == []

        # 1. Tamper A1 Floor: mark item #50 as pulled_forward
        bundle.items[49].origin = "pulled_forward"
        ok, viols = verify_order_invariants(bundle)
        assert not ok and any("A1 Floor" in v for v in viols)
        bundle.items[49].origin = "core"

        # 2. Tamper Lead Time < 80 on Wurzel -> Kompositum
        by_lemma = {it.lemma: it for it in bundle.items}
        wurzel = by_lemma["Wurzel"]
        komp = by_lemma["Kompositum"]
        orig_w_pos = wurzel.position
        wurzel.position = komp.position - 50
        ok, viols = verify_order_invariants(bundle)
        assert not ok and any("Lead Time" in v for v in viols)
        wurzel.position = orig_w_pos

        # 3. Tamper needed_for with stale freq_rank instead of emitted position
        orig_nf = list(wurzel.needed_for)
        wurzel.needed_for = ["Kompositum (#9999)"]
        ok, viols = verify_order_invariants(bundle)
        assert not ok and any("needed_for" in v for v in viols)
        wurzel.needed_for = orig_nf

        # 4. Tamper Excluded Root blank gloss
        komp.lexical_parts.append(
            {"part": "Fossil", "status": "skipped_opaque", "part_gloss": ""}
        )
        ok, viols = verify_order_invariants(bundle)
        assert not ok and any("blank gloss" in v for v in viols)
        komp.lexical_parts.pop()

    def test_cycle_breaking_roundtrip_and_deck_order_conversion(
        self, tmp_path: Path
    ) -> None:
        from anki_german.order import plan_bundle_to_deck_order
        from anki_german.store import validate_order

        # Mutual cycle between Alpha (#220) and Beta (#320) + Added Root Gamma (#7500)
        overrides = {
            220: _make_entry(
                "Alpha",
                "noun",
                morph={"gender": "f"},
                glosses=["alpha"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "Beta", "3": "ung"}}
                ],
            ),
            320: _make_entry(
                "Beta",
                "noun",
                morph={"gender": "f"},
                glosses=["beta"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "Alpha", "3": "ung"}}
                ],
            ),
            260: _make_entry(
                "Abgeleitet",
                "noun",
                morph={"gender": "n"},
                glosses=["derived"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "Gamma", "3": "heit"}}
                ],
            ),
        }
        wiki_entries, lex = _make_filler_lexicon(380, overrides=overrides)
        wiki_entries.append(
            _make_entry("Gamma", "noun", morph={"gender": "f"}, glosses=["gamma root"])
        )
        ranks = {e.lemma: e.rank for e in lex}
        ranks["Gamma"] = 7_500

        out_json = tmp_path / "plan.json"
        with _create_wiki(tmp_path, wiki_entries) as wiki:
            analyses = analyze_lexicon(lex, wiki, lemma_ranks=ranks)
            bundle = build_clean_plan(
                lex,
                analyses,
                wiki,
                lead_gap=80,
                a1_floor=100,
                lemma_ranks=ranks,
                output_path=out_json,
            )

        assert len(bundle.broken_cycles) == 1
        assert bundle.broken_cycles[0].dropped_from == "Beta|noun|f"
        assert bundle.broken_cycles[0].dropped_to == "Alpha|noun|f"

        # Round-trip save/load preserves lemma_rank, broken_cycles, and invariants
        loaded = PlanBundle.load(out_json)
        assert len(loaded.items) == len(bundle.items)
        gamma_loaded = next(it for it in loaded.items if it.lemma == "Gamma")
        assert gamma_loaded.lemma_rank == 7_500

        # Bridge to DeckOrder passes store.validate_order with 0 errors!
        manifest = plan_bundle_to_deck_order(loaded)
        res = validate_order(manifest)
        assert res.ok, f"DeckOrder validation failed: {res.errors}"
        assert manifest.summary.added_root_count == 1
        assert len(manifest.scheduling_overrides.broken_cycles) == 1
        gamma_order = next(e for e in manifest.order if e.key == "Gamma|noun|f")
        assert gamma_order.origin == "added_root"
        assert gamma_order.freq_rank is None
        assert gamma_order.lemma_rank == 7_500

    def test_f19_build_plan_cli_respects_frozen_order_guard(
        self, tmp_path: Path
    ) -> None:
        from click.testing import CliRunner

        from anki_german.cli import main

        order_yaml = tmp_path / "order.yaml"
        order_yaml.write_text("schema_version: 1\norder: []\n", encoding="utf-8")
        dummy_db = tmp_path / "wiki.db"
        dummy_db.write_bytes(b"")
        dummy_mixed = tmp_path / "mixed.txt"
        dummy_mixed.write_text("", encoding="utf-8")
        dummy_news = tmp_path / "news.txt"
        dummy_news.write_text("", encoding="utf-8")

        runner = CliRunner()
        result = runner.invoke(
            main,
            [
                "build-plan",
                "--wiktionary-db",
                str(dummy_db),
                "--leipzig-mixed",
                str(dummy_mixed),
                "--leipzig-news",
                str(dummy_news),
                "--order-out",
                str(order_yaml),
            ],
        )
        assert result.exit_code != 0
        assert "frozen" in result.output.lower()
