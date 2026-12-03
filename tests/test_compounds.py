"""Offline deterministic unit & regression tests for src/anki_german/compounds.py (Ticket #16)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from anki_german.compounds import (
    MAX_PROMOTABLE_LEMMA_RANK,
    PartCheck,
    WordAnalysis,
    analyze_entry,
    analyze_lexicon,
    compute_folded_lemma_ranks_from_probs,
)
from anki_german.vocab import (
    LexiconEntry,
    make_canonical_key,
    make_lexicon_entry_from_wiki,
)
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


def _make_lex(
    entry: WiktionaryEntry,
    *,
    rank: int,
    zipf: float = 4.5,
) -> LexiconEntry:
    return make_lexicon_entry_from_wiki(entry, rank=rank, zipf=zipf, score=zipf)


class TestFoldedLemmaRanksAndF04:
    """F04 + Q1 (Tritt) + Guardrails (Gabe, bewähren, wandeln)."""

    def test_fixed_pass2_preserves_unambiguous_plurals_and_drops_sentence_initial_ghosts(
        self, tmp_path: Path
    ) -> None:
        entries = [
            _make_entry(
                "Tritt", "noun", glosses=["step", "kick"], morph={"gender": "m"}
            ),
            _make_entry("treten", "verb", glosses=["to step"]),
            _make_entry(
                "Schied", "noun", glosses=["asp (fish)"], morph={"gender": "m"}
            ),
            _make_entry("scheiden", "verb", glosses=["to separate"]),
            _make_entry("bewähren", "verb", glosses=["to prove oneself"]),
            _make_entry("bewährt", "adj", glosses=["proven, tried and tested"]),
        ]
        form_ofs = [
            ("Tritte", "Tritt", "noun", ["plural"], False),
            ("tritt", "treten", "verb", ["third-person", "present"], False),
            ("schied", "scheiden", "verb", ["preterite"], False),
            ("bewährt", "bewähren", "verb", ["participle", "past"], False),
        ]
        leipzig_prob = {
            "tritt": 9.0e-5,
            "Tritt": 5.6e-6,  # wiped out by 0.10 * 9e-5 = 9e-6 if discounted on total folded
            "Tritte": 2.5e-6,  # unambiguous plural mass preserved by fixed Pass 2!
            "schied": 8.0e-5,
            "Schied": 1.0e-6,  # pure sentence-initial ghost -> wiped to 0.0 -> unranked!
            "bewähren": 1.7e-6,
            "bewährt": 1.1e-5,  # participle folds into bewähren -> ranks high!
            "treten": 4.0e-5,
            "scheiden": 3.0e-5,
        }
        with _create_wiki(tmp_path, entries, form_ofs) as wiki:
            ranks = compute_folded_lemma_ranks_from_probs(wiki, leipzig_prob)

        assert "Tritt" in ranks
        assert "Schied" not in ranks
        assert ranks["bewähren"] < ranks["Tritt"]

    def test_strict_15000_rank_gate_keeps_tritt_gabe_bewaehren_wandeln_and_rejects_gt_15000(
        self, tmp_path: Path
    ) -> None:
        assert MAX_PROMOTABLE_LEMMA_RANK == 15_000
        entries = [
            _make_entry(
                "Rücktritt",
                "noun",
                morph={"gender": "m"},
                glosses=["resignation"],
                etymology_templates=[
                    {
                        "name": "af",
                        "args": {"1": "de", "2": "rück-", "3": "Tritt", "t2": "step"},
                    }
                ],
            ),
            _make_entry(
                "Tritt", "noun", morph={"gender": "m"}, glosses=["step", "kick"]
            ),
            _make_entry(
                "Gefecht",
                "noun",
                morph={"gender": "n"},
                glosses=["battle, skirmish"],
                etymology_templates=[
                    {"name": "af", "args": {"1": "de", "2": "ge-", "3": "fechten"}}
                ],
            ),
            _make_entry("fechten", "verb", glosses=["to fence"]),
            _make_entry(
                "Abschied",
                "noun",
                morph={"gender": "m"},
                glosses=["farewell"],
                etymology_templates=[
                    {"name": "af", "args": {"1": "de", "2": "ab-", "3": "Schied"}}
                ],
            ),
            _make_entry(
                "Schied", "noun", morph={"gender": "m"}, glosses=["asp (fish)"]
            ),
            _make_entry(
                "Abgabe",
                "noun",
                morph={"gender": "f"},
                glosses=["submission, tax"],
                etymology_templates=[
                    {"name": "af", "args": {"1": "de", "2": "ab-", "3": "Gabe"}}
                ],
            ),
            _make_entry(
                "Gabe", "noun", morph={"gender": "f"}, glosses=["gift, talent"]
            ),
            _make_entry(
                "Bewährung",
                "noun",
                morph={"gender": "f"},
                glosses=["probation"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "bewähren", "3": "ung"}}
                ],
            ),
            _make_entry("bewähren", "verb", glosses=["to prove oneself"]),
            _make_entry(
                "verwandeln",
                "verb",
                glosses=["to transform"],
                etymology_templates=[
                    {"name": "pre", "args": {"1": "de", "2": "ver", "3": "wandeln"}}
                ],
            ),
            _make_entry(
                "wandeln",
                "verb",
                glosses=["to wander, to stroll", "to change, transform"],
            ),
        ]
        lex = [
            _make_lex(entries[0], rank=2400),
            _make_lex(entries[2], rank=4700),
            _make_lex(entries[4], rank=2100),
            _make_lex(entries[6], rank=1800),
            _make_lex(entries[8], rank=3900),
            _make_lex(entries[10], rank=2600),
        ]
        lemma_ranks = {
            "Tritt": 13_024,
            "fechten": 15_001,
            # Schied absent (None)
            "Gabe": 7_654,
            "bewähren": 4_620,
            "wandeln": 3_744,
        }
        with _create_wiki(tmp_path, entries) as wiki:
            analyses = {
                a.lemma: a for a in analyze_lexicon(lex, wiki, lemma_ranks=lemma_ranks)
            }

        # Q1: Tritt|noun|m kept as missing promotable root with lemma_rank=13024
        tritt_part = analyses["Rücktritt"].lexical_parts[0]
        assert tritt_part.status == "missing"
        assert tritt_part.canonical_key == make_canonical_key("Tritt", "noun", "m")
        assert tritt_part.lemma_rank == 13_024

        # F04: fechten (#15,001 & drifted -> skipped_opaque), Schied (None -> skipped_low_freq),
        # and Brauer (#16,394 > 15,000 -> skipped_low_freq) all rejected with non-blank glosses
        fechten_part = analyses["Gefecht"].lexical_parts[0]
        assert fechten_part.status == "skipped_opaque"
        assert fechten_part.part_gloss != ""

        schied_part = next(
            p for p in analyses["Abschied"].lexical_parts if p.part == "Schied"
        )
        assert schied_part.status == "skipped_low_freq"
        assert schied_part.part_gloss != ""

        # Guardrails 3, 4, 5: Gabe, bewähren, wandeln kept as missing promotable roots
        assert analyses["Abgabe"].lexical_parts[-1].status == "missing"
        assert analyses["Abgabe"].lexical_parts[-1].canonical_key == "Gabe|noun|f"

        assert analyses["Bewährung"].lexical_parts[0].status == "missing"
        assert (
            analyses["Bewährung"].lexical_parts[0].canonical_key
            == "bewähren|verb|insep"
        )

        wandeln_part = analyses["verwandeln"].lexical_parts[0]
        assert wandeln_part.status == "missing"
        assert wandeln_part.canonical_key == "wandeln|verb|insep"
        assert (
            "change" in wandeln_part.part_gloss.lower()
            or "transform" in wandeln_part.part_gloss.lower()
        )


class TestRegisterBoundAndSemanticOpacityF05F06:
    """F05 (per-sense bad tags, bound-only, literary) & F06 (unconditional fossils + P01..P08 + drifted Added Roots)."""

    def test_f05_rejects_derogatory_bound_regional_literary_added_roots(
        self, tmp_path: Path
    ) -> None:
        entries = [
            _make_entry(
                "weiblich",
                "adj",
                glosses=["female"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "Weib", "3": "lich"}}
                ],
            ),
            _make_entry(
                "Weib",
                "noun",
                morph={"gender": "n"},
                glosses=["woman, broad"],
                has_clean_bundesdeutsch_sense=False,
                sense_tags=["archaic", "derogatory"],
                all_sense_tags=["neuter"],
            ),
            _make_entry(
                "Vordergrund",
                "noun",
                morph={"gender": "m"},
                glosses=["foreground"],
                etymology_templates=[
                    {"name": "com", "args": {"1": "de", "2": "vorder", "3": "Grund"}}
                ],
            ),
            _make_entry(
                "vorder",
                "adj",
                glosses=["front, forward"],
                all_sense_tags=["no-predicative-form", "not-comparable"],
                sense_tags=["no-predicative-form", "not-comparable"],
            ),
            _make_entry(
                "Grund", "noun", morph={"gender": "m"}, glosses=["ground, reason"]
            ),
            _make_entry(
                "gemütlich",
                "adj",
                glosses=["cozy"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "Gemüt", "3": "lich"}}
                ],
            ),
            _make_entry(
                "Gemüt",
                "noun",
                morph={"gender": "n"},
                glosses=["feeling, mind"],
                all_sense_tags=["literary", "neuter"],
                sense_tags=["literary", "neuter"],
            ),
            _make_entry(
                "Achtelfinale",
                "noun",
                morph={"gender": "n"},
                glosses=["round of 16"],
                etymology_templates=[
                    {
                        "name": "com",
                        "args": {
                            "1": "de",
                            "2": "Achtel",
                            "3": "Finale",
                            "t1": "eighth",
                        },
                    }
                ],
            ),
            _make_entry(
                "Achtel",
                "noun",
                morph={"gender": "n"},
                glosses=["one-eighth liter of wine"],
                has_clean_bundesdeutsch_sense=False,
                sense_tags=["Austria", "Bavaria", "regional"],
                all_sense_tags=["neuter"],
            ),
            _make_entry("Finale", "noun", morph={"gender": "n"}, glosses=["final"]),
        ]
        lex = [
            _make_lex(entries[0], rank=3000),
            _make_lex(entries[2], rank=1900),
            _make_lex(entries[4], rank=400),
            _make_lex(entries[5], rank=2600),
            _make_lex(entries[7], rank=4400),
            _make_lex(entries[9], rank=2000),
        ]
        ranks = {"Weib": 13_268, "vorder": 4_757, "Gemüt": 6_227, "Achtel": 10_000}
        with _create_wiki(tmp_path, entries) as wiki:
            analyses = {
                a.lemma: a for a in analyze_lexicon(lex, wiki, lemma_ranks=ranks)
            }

        for dep, root in [
            ("weiblich", "Weib"),
            ("Vordergrund", "vorder"),
            ("gemütlich", "Gemüt"),
            ("Achtelfinale", "Achtel"),
        ]:
            part = next(p for p in analyses[dep].lexical_parts if p.part == root)
            assert part.status == "archaic_or_bound", (
                f"{dep} -> {root} got {part.status}"
            )
            assert part.canonical_key == ""
            assert part.part_gloss != ""

    def test_f06_unconditional_fossils_and_p01_to_p08_demoted_while_transparent_edges_kept(
        self, tmp_path: Path
    ) -> None:
        entries = [
            # Unconditional fossils in compounds (Mahlzeit, Landwirt, Urkunde)
            _make_entry("Mahl", "noun", morph={"gender": "n"}, glosses=["meal"]),
            _make_entry("Zeit", "noun", morph={"gender": "f"}, glosses=["time"]),
            _make_entry(
                "Mahlzeit",
                "noun",
                morph={"gender": "f"},
                glosses=["mealtime"],
                etymology_templates=[
                    {
                        "name": "af",
                        "args": {"1": "de", "2": "Mahl", "t1": "meal", "3": "Zeit"},
                    }
                ],
            ),
            _make_entry(
                "Wirt", "noun", morph={"gender": "m"}, glosses=["host, innkeeper"]
            ),
            _make_entry(
                "Land", "noun", morph={"gender": "n"}, glosses=["land, country"]
            ),
            _make_entry(
                "Landwirt",
                "noun",
                morph={"gender": "m"},
                glosses=["farmer"],
                etymology_templates=[
                    {"name": "com", "args": {"1": "de", "2": "Land", "3": "Wirt"}}
                ],
            ),
            # P01..P08 Core Roots + drifted & transparent dependents
            _make_entry("gemein", "adj", glosses=["mean, nasty"]),
            _make_entry(
                "gemeinsam",
                "adj",
                glosses=["together, common"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "gemein", "3": "sam"}}
                ],
            ),
            _make_entry(
                "Hang", "noun", morph={"gender": "m"}, glosses=["slope, inclination"]
            ),
            _make_entry(
                "Zusammenhang",
                "noun",
                morph={"gender": "m"},
                glosses=["context, connection"],
                etymology_templates=[
                    {"name": "com", "args": {"1": "de", "2": "zusammen", "3": "Hang"}}
                ],
            ),
            _make_entry(
                "Schrank", "noun", morph={"gender": "m"}, glosses=["cupboard, closet"]
            ),
            _make_entry("kühl", "adj", glosses=["cool"]),
            _make_entry(
                "einschränken",
                "verb",
                morph={"separable": True},
                glosses=["to restrict"],
                etymology_templates=[
                    {
                        "name": "af",
                        "args": {"1": "de", "2": "ein-", "3": "Schrank", "4": "-en"},
                    }
                ],
            ),
            _make_entry(
                "Kühlschrank",
                "noun",
                morph={"gender": "m"},
                glosses=["refrigerator"],
                etymology_templates=[
                    {"name": "com", "args": {"1": "de", "2": "kühl", "3": "Schrank"}}
                ],
            ),
            _make_entry("zügig", "adj", glosses=["swift, brisk"]),
            _make_entry("groß", "adj", glosses=["big"]),
            _make_entry(
                "großzügig",
                "adj",
                glosses=["generous"],
                etymology_templates=[
                    {"name": "com", "args": {"1": "de", "2": "groß", "3": "zügig"}}
                ],
            ),
            _make_entry("manch", "det", glosses=["many a"]),
            _make_entry(
                "Menge",
                "noun",
                morph={"gender": "f"},
                glosses=["amount, crowd"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "manch", "3": "e"}}
                ],
            ),
            _make_entry("nötigen", "verb", glosses=["to coerce, force"]),
            _make_entry(
                "benötigen",
                "verb",
                glosses=["to require, need"],
                etymology_templates=[
                    {"name": "pre", "args": {"1": "de", "2": "be", "3": "nötigen"}}
                ],
            ),
            _make_entry("fügen", "verb", glosses=["to join, add"]),
            _make_entry(
                "verfügen",
                "verb",
                glosses=["to have at one's disposal"],
                etymology_templates=[
                    {"name": "pre", "args": {"1": "de", "2": "ver", "3": "fügen"}}
                ],
            ),
            _make_entry(
                "hinzufügen",
                "verb",
                morph={"separable": True},
                glosses=["to add"],
                etymology_templates=[
                    {"name": "pre", "args": {"1": "de", "2": "hinzu", "3": "fügen"}}
                ],
            ),
            _make_entry("scheiden", "verb", glosses=["to separate, divorce"]),
            _make_entry(
                "entscheiden",
                "verb",
                glosses=["to decide"],
                etymology_templates=[
                    {"name": "pre", "args": {"1": "de", "2": "ent", "3": "scheiden"}}
                ],
            ),
            _make_entry(
                "Scheidung",
                "noun",
                morph={"gender": "f"},
                glosses=["divorce"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "scheiden", "3": "ung"}}
                ],
            ),
            # Drifted Added Roots (even with rank <= 15,000)
            _make_entry(
                "Glied", "noun", morph={"gender": "n"}, glosses=["limb, member"]
            ),
            _make_entry(
                "Mitglied",
                "noun",
                morph={"gender": "n"},
                glosses=["member"],
                etymology_templates=[
                    {"name": "com", "args": {"1": "de", "2": "mit", "3": "Glied"}}
                ],
            ),
            _make_entry("Zeug", "noun", morph={"gender": "n"}, glosses=["stuff"]),
            _make_entry(
                "zeugen",
                "verb",
                glosses=["to testify, beget"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "Zeug", "3": "en"}}
                ],
            ),
        ]
        lex = [
            _make_lex(entries[1], rank=80),  # Zeit
            _make_lex(entries[2], rank=4500),  # Mahlzeit
            _make_lex(entries[3], rank=3800),  # Wirt
            _make_lex(entries[4], rank=120),  # Land
            _make_lex(entries[5], rank=2900),  # Landwirt
            _make_lex(entries[6], rank=4351),  # gemein
            _make_lex(entries[7], rank=350),  # gemeinsam
            _make_lex(entries[8], rank=4190),  # Hang
            _make_lex(entries[9], rank=800),  # Zusammenhang
            _make_lex(entries[10], rank=2800),  # Schrank
            _make_lex(entries[11], rank=1500),  # kühl
            _make_lex(entries[12], rank=1600),  # einschränken
            _make_lex(entries[13], rank=2100),  # Kühlschrank
            _make_lex(entries[14], rank=4608),  # zügig
            _make_lex(entries[15], rank=90),  # groß
            _make_lex(entries[16], rank=3669),  # großzügig
            _make_lex(entries[17], rank=2313),  # manch
            _make_lex(entries[18], rank=500),  # Menge
            _make_lex(entries[19], rank=3212),  # nötigen
            _make_lex(entries[20], rank=1348),  # benötigen
            _make_lex(entries[21], rank=3823),  # fügen
            _make_lex(entries[22], rank=410),  # verfügen
            _make_lex(entries[23], rank=1700),  # hinzufügen
            _make_lex(entries[24], rank=3493),  # scheiden
            _make_lex(entries[25], rank=420),  # entscheiden
            _make_lex(entries[26], rank=2900),  # Scheidung
            _make_lex(entries[28], rank=520),  # Mitglied
            _make_lex(entries[29], rank=2300),  # Zeug
            _make_lex(entries[30], rank=4600),  # zeugen
        ]
        ranks = {"Mahl": 14_712, "Glied": 8_595}
        for e in lex:
            ranks[e.lemma] = e.rank

        with _create_wiki(tmp_path, entries) as wiki:
            analyses = {
                a.lemma: a for a in analyze_lexicon(lex, wiki, lemma_ranks=ranks)
            }

        # All fossils & P01..P08 & drifted edges -> skipped_opaque with non-blank gloss & no prereq link
        opaque_pairs = [
            ("Mahlzeit", "Mahl"),
            ("Landwirt", "Wirt"),
            ("gemeinsam", "gemein"),
            ("Zusammenhang", "Hang"),
            ("einschränken", "Schrank"),
            ("großzügig", "zügig"),
            ("Menge", "manch"),
            ("benötigen", "nötigen"),
            ("verfügen", "fügen"),
            ("entscheiden", "scheiden"),
            ("Mitglied", "Glied"),
            ("zeugen", "Zeug"),
        ]
        for dep, root in opaque_pairs:
            part = next(p for p in analyses[dep].lexical_parts if p.part == root)
            assert part.status == "skipped_opaque", (
                f"{dep} -> {root} expected skipped_opaque, got {part.status}"
            )
            assert part.canonical_key == ""
            assert part.part_gloss != ""
            assert root not in [ap.part for ap in analyses[dep].active_prereq_parts]

        # Transparent edges preserved!
        for dep, root in [
            ("Kühlschrank", "Schrank"),
            ("hinzufügen", "fügen"),
            ("Scheidung", "scheiden"),
        ]:
            part = next(p for p in analyses[dep].lexical_parts if p.part == root)
            assert part.status in {"ahead", "behind"}, (
                f"{dep} -> {root} should remain transparent"
            )
            assert part.canonical_key != ""


class TestLookupOrderAndHomographsF07F08:
    """F07 (5 lookup-order hijacks + Guardrail 6) & F08 (POS/separability/gender/sense homograph resolution)."""

    def test_f07_blocks_all_5_lookup_hijacks_while_preserving_legit_rewrites_and_ueberraschen(
        self, tmp_path: Path
    ) -> None:
        entries = [
            # 1. Betrüger -> betrügen (not betragen via Konjunktiv II)
            _make_entry(
                "Betrüger",
                "noun",
                morph={"gender": "m"},
                glosses=["fraudster"],
                etymology_templates=[
                    {"name": "af", "args": {"1": "de", "2": "betrügen", "3": "-er"}}
                ],
            ),
            _make_entry("betrügen", "verb", glosses=["to cheat, deceive"]),
            _make_entry("betragen", "verb", glosses=["to amount to"]),
            # 2. Dichter -> dichten (not dicht)
            _make_entry(
                "Dichter",
                "noun",
                morph={"gender": "m"},
                glosses=["poet"],
                etymology_templates=[
                    {"name": "af", "args": {"1": "de", "2": "dichten", "3": "-er"}}
                ],
            ),
            _make_entry("dichten", "verb", glosses=["to compose poetry"]),
            _make_entry("dicht", "adj", glosses=["dense, tight"]),
            # 3. vereinen -> einen (not ein|article|)
            _make_entry(
                "vereinen",
                "verb",
                glosses=["to unite"],
                etymology_templates=[
                    {"name": "af", "args": {"1": "de", "2": "ver-", "3": "einen"}}
                ],
            ),
            _make_entry("einen", "verb", glosses=["to unite"]),
            _make_entry("ein", "article", glosses=["a, an"]),
            # 4. Zeitalter -> Alter|noun|n (not alt|adj|)
            _make_entry(
                "Zeitalter",
                "noun",
                morph={"gender": "n"},
                glosses=["era, age"],
                etymology_templates=[
                    {
                        "name": "com",
                        "args": {
                            "1": "de",
                            "2": "Zeit",
                            "3": "Alter",
                            "t1": "time",
                            "t2": "age",
                        },
                    }
                ],
            ),
            _make_entry("Zeit", "noun", morph={"gender": "f"}, glosses=["time"]),
            _make_entry(
                "Alter", "noun", morph={"gender": "n"}, glosses=["age, old age"]
            ),
            _make_entry(
                "Alter",
                "noun",
                morph={"gender": "m", "adjectival": True},
                glosses=["old man, dude"],
            ),
            _make_entry("alt", "adj", glosses=["old"]),
            # 5. polnisch -> Polen (not Pole|noun|m)
            _make_entry(
                "polnisch",
                "adj",
                glosses=["Polish"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "Polen", "3": "isch"}}
                ],
            ),
            _make_entry("Polen", "name", morph={"gender": "n"}, glosses=["Poland"]),
            _make_entry(
                "Pole", "noun", morph={"gender": "m"}, glosses=["Polish person"]
            ),
            # Guardrail 6: überraschen -> rasch & legitimate rewrites (gefangen -> fangen, Geber -> geben, Kranker -> krank)
            _make_entry(
                "überraschen",
                "verb",
                glosses=["to surprise"],
                etymology_templates=[
                    {"name": "pre", "args": {"1": "de", "2": "über", "3": "raschen"}}
                ],
            ),
            _make_entry("rasch", "adj", glosses=["quick, swift"]),
            _make_entry(
                "Gefangener",
                "noun",
                morph={"gender": "m", "adjectival": True},
                glosses=["prisoner"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "gefangen", "3": "er"}}
                ],
            ),
            _make_entry(
                "gefangen", "adj", glosses=["past participle of fangen", "captive"]
            ),
            _make_entry("fangen", "verb", glosses=["to catch"]),
            _make_entry(
                "Arbeitgeber",
                "noun",
                morph={"gender": "m"},
                glosses=["employer"],
                etymology_templates=[
                    {"name": "com", "args": {"1": "de", "2": "Arbeit", "3": "Geber"}}
                ],
            ),
            _make_entry("Arbeit", "noun", morph={"gender": "f"}, glosses=["work"]),
            _make_entry(
                "Geber", "noun", morph={"gender": "m"}, glosses=["agent noun of geben"]
            ),
            _make_entry("geben", "verb", glosses=["to give"]),
            _make_entry(
                "Krankenhaus",
                "noun",
                morph={"gender": "n"},
                glosses=["hospital"],
                etymology_templates=[
                    {"name": "com", "args": {"1": "de", "2": "Kranker", "3": "Haus"}}
                ],
            ),
            _make_entry(
                "Kranker",
                "noun",
                morph={"gender": "m", "adjectival": True},
                glosses=["sick person"],
            ),
            _make_entry("krank", "adj", glosses=["sick"]),
            _make_entry("Haus", "noun", morph={"gender": "n"}, glosses=["house"]),
        ]
        form_ofs = [
            ("betrügen", "betragen", "verb", ["subjunctive", "preterite"], False),
            ("dichten", "dicht", "adj", ["inflection", "dative"], False),
            ("einen", "ein", "article", ["accusative", "masculine"], False),
            ("Polen", "Pole", "noun", ["plural"], False),
            ("raschen", "rasch", "adj", ["inflection"], False),
            ("gefangen", "fangen", "verb", ["participle", "past"], False),
            ("Geber", "geben", "verb", ["agent", "noun-from-verb"], False),
        ]
        lex = [
            _make_lex(entries[0], rank=4900),  # Betrüger
            _make_lex(entries[2], rank=1200),  # betragen
            _make_lex(entries[3], rank=4100),  # Dichter
            _make_lex(entries[5], rank=1400),  # dicht
            _make_lex(entries[6], rank=3200),  # vereinen
            _make_lex(entries[8], rank=4),  # ein|article|
            _make_lex(entries[9], rank=3900),  # Zeitalter
            _make_lex(entries[10], rank=80),  # Zeit
            _make_lex(entries[11], rank=400),  # Alter|noun|n
            _make_lex(entries[13], rank=150),  # alt
            _make_lex(entries[14], rank=4600),  # polnisch
            _make_lex(entries[16], rank=3500),  # Pole
            _make_lex(entries[17], rank=3500),  # überraschen
            _make_lex(entries[18], rank=900),  # rasch
            _make_lex(entries[19], rank=4200),  # Gefangener
            _make_lex(entries[21], rank=700),  # fangen
            _make_lex(entries[22], rank=2200),  # Arbeitgeber
            _make_lex(entries[23], rank=200),  # Arbeit
            _make_lex(entries[25], rank=50),  # geben
            _make_lex(entries[26], rank=1800),  # Krankenhaus
            _make_lex(entries[28], rank=600),  # krank
            _make_lex(entries[29], rank=120),  # Haus
        ]
        ranks = {"betrügen": 7_014, "dichten": 7_990, "einen": 25_000}
        for e in lex:
            ranks[e.lemma] = e.rank

        with _create_wiki(tmp_path, entries, form_ofs) as wiki:
            analyses = {
                a.lemma: a for a in analyze_lexicon(lex, wiki, lemma_ranks=ranks)
            }

        # All 5 hijacks fixed!
        assert analyses["Betrüger"].lexical_parts[0].part == "betrügen"
        assert (
            analyses["Betrüger"].lexical_parts[0].canonical_key == "betrügen|verb|insep"
        )
        assert analyses["Dichter"].lexical_parts[0].part == "dichten"
        assert (
            analyses["Dichter"].lexical_parts[0].canonical_key == "dichten|verb|insep"
        )
        assert analyses["vereinen"].lexical_parts[0].canonical_key != "ein|article|"
        assert analyses["vereinen"].lexical_parts[0].part == "einen"
        zeitalter_parts = {p.part: p for p in analyses["Zeitalter"].lexical_parts}
        assert "Alter" in zeitalter_parts
        assert "alt" not in zeitalter_parts
        assert analyses["polnisch"].lexical_parts[0].canonical_key != "Pole|noun|m"
        assert analyses["polnisch"].lexical_parts[0].part == "Polen"

        # Guardrail 6: überraschen -> rasch & legit morph rewrites preserved!
        assert any(
            p.canonical_key == "rasch|adj|"
            for p in analyses["überraschen"].lexical_parts
        )
        assert any(
            p.canonical_key == "fangen|verb|insep"
            for p in analyses["Gefangener"].lexical_parts
        )
        assert any(
            p.canonical_key == "geben|verb|insep"
            for p in analyses["Arbeitgeber"].lexical_parts
        )
        assert any(
            p.canonical_key == "krank|adj|"
            for p in analyses["Krankenhaus"].lexical_parts
        )

    def test_f08_homograph_resolution_picks_right_separability_gender_and_sense(
        self, tmp_path: Path
    ) -> None:
        entries = [
            # Umstellung -> umstellen|verb|sep ("to rearrange"), NOT insep ("to surround") even if insep ranks higher!
            _make_entry(
                "Umstellung",
                "noun",
                morph={"gender": "f"},
                glosses=["conversion, changeover, rearrangement"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "umstellen", "3": "ung"}}
                ],
            ),
            _make_entry(
                "umstellen",
                "verb",
                morph={"separable": False},
                glosses=["to surround"],
            ),
            _make_entry(
                "umstellen",
                "verb",
                morph={"separable": True, "sep_prefix": "um", "sep_stem": "stellen"},
                glosses=["to rearrange, switch over"],
            ),
            # Bandbreite -> Band|noun|n ("band, ribbon"), NOT Band|noun|m ("book volume") even if m ranks higher!
            _make_entry(
                "Bandbreite",
                "noun",
                morph={"gender": "f"},
                glosses=["bandwidth, range"],
                etymology_templates=[
                    {
                        "name": "com",
                        "args": {
                            "1": "de",
                            "2": "Band",
                            "t1": "band, tape",
                            "3": "Breite",
                            "t2": "width",
                        },
                    }
                ],
            ),
            _make_entry(
                "Band", "noun", morph={"gender": "m"}, glosses=["volume, book"]
            ),
            _make_entry(
                "Band", "noun", morph={"gender": "n"}, glosses=["band, ribbon, tape"]
            ),
            _make_entry("Breite", "noun", morph={"gender": "f"}, glosses=["width"]),
            # abhängen: strong "to depend on" beats weak "to take down"
            _make_entry(
                "abhängig",
                "adj",
                glosses=["dependent"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "abhängen", "3": "ig"}}
                ],
            ),
            _make_entry(
                "abhängen",
                "verb",
                morph={"separable": True, "verb_class": "weak"},
                glosses=["to take down"],
            ),
            _make_entry(
                "abhängen",
                "verb",
                morph={"separable": True, "verb_class": "strong"},
                glosses=["to depend (on)"],
            ),
            # achten -> Acht (t1="attention") must be skipped_opaque, NOT Acht ("eight")!
            _make_entry(
                "achten",
                "verb",
                glosses=["to pay attention, respect"],
                etymology_templates=[
                    {
                        "name": "suf",
                        "args": {"1": "de", "2": "Acht", "t1": "attention", "3": "en"},
                    }
                ],
            ),
            _make_entry(
                "Acht", "noun", morph={"gender": "f"}, glosses=["the number eight"]
            ),
            # Alltag -> all ("every, all"), NOT All ("universe, cosmos")!
            _make_entry(
                "Alltag",
                "noun",
                morph={"gender": "m"},
                glosses=["everyday life"],
                etymology_templates=[
                    {
                        "name": "com",
                        "args": {
                            "1": "de",
                            "2": "All",
                            "t1": "all",
                            "3": "Tag",
                            "t2": "day",
                        },
                    }
                ],
            ),
            _make_entry(
                "All", "noun", morph={"gender": "n"}, glosses=["universe, cosmos"]
            ),
            _make_entry("all", "det", glosses=["all, every"]),
            _make_entry("Tag", "noun", morph={"gender": "m"}, glosses=["day"]),
        ]
        lex = [
            _make_lex(entries[0], rank=3600),  # Umstellung
            _make_lex(entries[1], rank=3800),  # umstellen|insep (higher rank!)
            _make_lex(entries[2], rank=3950),  # umstellen|sep
            _make_lex(entries[3], rank=4100),  # Bandbreite
            _make_lex(entries[4], rank=500),  # Band|m (higher rank!)
            _make_lex(entries[5], rank=550),  # Band|n
            _make_lex(entries[6], rank=2200),  # Breite
            _make_lex(entries[7], rank=1700),  # abhängig
            _make_lex(entries[10], rank=1600),  # achten
            _make_lex(entries[11], rank=3100),  # Acht (eight)
            _make_lex(entries[12], rank=1500),  # Alltag
            _make_lex(entries[13], rank=2100),  # All (universe)
            _make_lex(entries[14], rank=95),  # all (det)
            _make_lex(entries[15], rank=110),  # Tag
        ]
        ranks = {"abhängen": 3_690}
        for e in lex:
            ranks[e.lemma] = e.rank

        with _create_wiki(tmp_path, entries) as wiki:
            analyses = {
                a.lemma: a for a in analyze_lexicon(lex, wiki, lemma_ranks=ranks)
            }

        assert (
            analyses["Umstellung"].lexical_parts[0].canonical_key
            == "umstellen|verb|sep"
        )
        band_part = next(
            p for p in analyses["Bandbreite"].lexical_parts if p.part == "Band"
        )
        assert band_part.canonical_key == "Band|noun|n"

        abh_part = analyses["abhängig"].lexical_parts[0]
        assert abh_part.canonical_key == "abhängen|verb|sep"
        assert "depend" in abh_part.part_gloss.lower()

        acht_part = analyses["achten"].lexical_parts[0]
        assert acht_part.status == "skipped_opaque"
        assert acht_part.canonical_key == ""
        assert "attention" in acht_part.part_gloss.lower()

        alltag_keys = [p.canonical_key for p in analyses["Alltag"].lexical_parts]
        assert "All|noun|n" not in alltag_keys
        assert "Tag|noun|m" in alltag_keys


class TestPrefixesDirectionalEinAndFunctionPosF09F10F11F20:
    """F09 (directional ein- & numeral ein), F10 (case-sensitive prefix), F11 (Auto & weg), F20 (zusammen)."""

    def test_f09_directional_ein_and_numeral_ein_never_resolve_to_article(
        self, tmp_path: Path
    ) -> None:
        entries = [
            _make_entry("ein", "article", glosses=["a, an"]),
            _make_entry("eins", "num", glosses=["one"]),
            _make_entry(
                "Druck", "noun", morph={"gender": "m"}, glosses=["pressure, print"]
            ),
            _make_entry("kaufen", "verb", glosses=["to buy"]),
            _make_entry(
                "Stimme", "noun", morph={"gender": "f"}, glosses=["voice, vote"]
            ),
            _make_entry(
                "Eindruck",
                "noun",
                morph={"gender": "m"},
                glosses=["impression"],
                etymology_templates=[
                    {"name": "affix", "args": {"1": "de", "2": "ein-", "3": "Druck"}}
                ],
            ),
            _make_entry(
                "einkaufen",
                "verb",
                morph={"separable": True},
                glosses=["to shop"],
                etymology_templates=[
                    {"name": "prefix", "args": {"1": "de", "2": "ein", "3": "kaufen"}}
                ],
            ),
            _make_entry(
                "einfach",
                "adj",
                glosses=["simple"],
                etymology_templates=[
                    {"name": "affix", "args": {"1": "de", "2": "ein-", "3": "-fach"}}
                ],
            ),
            _make_entry(
                "einstimmig",
                "adj",
                glosses=["unanimous"],
                etymology_templates=[
                    {
                        "name": "af",
                        "args": {
                            "1": "de",
                            "2": "ein",
                            "t1": "one",
                            "3": "Stimme",
                            "4": "-ig",
                        },
                    }
                ],
            ),
            _make_entry(
                "einsam",
                "adj",
                glosses=["lonely"],
                etymology_templates=[
                    {"name": "suffix", "args": {"1": "de", "2": "ein", "3": "sam"}}
                ],
            ),
            _make_entry(
                "vereinbaren",
                "verb",
                glosses=["to agree upon"],
                etymology_templates=[
                    {
                        "name": "com",
                        "args": {
                            "1": "de",
                            "2": "ver-",
                            "3": "ein",
                            "4": "-bar",
                            "5": "-en",
                        },
                    }
                ],
            ),
        ]
        lex = [_make_lex(e, rank=(i + 1) * 50) for i, e in enumerate(entries)]
        ranks = {e.lemma: e.rank for e in lex}

        with _create_wiki(tmp_path, entries) as wiki:
            analyses = {
                a.lemma: a for a in analyze_lexicon(lex, wiki, lemma_ranks=ranks)
            }

        # Directional ein- stays in bound_affixes, NEVER links to ein|article|
        assert "ein-" in analyses["Eindruck"].bound_affixes
        assert all(
            p.canonical_key != "ein|article|"
            for p in analyses["Eindruck"].lexical_parts
        )
        assert "ein-" in analyses["einkaufen"].bound_affixes
        assert all(
            p.canonical_key != "ein|article|"
            for p in analyses["einkaufen"].lexical_parts
        )

        # Numeral/identity ein NEVER links to ein|article| ("a, an")
        for w in ("einfach", "einstimmig", "einsam", "vereinbaren"):
            assert all(
                p.canonical_key != "ein|article|" for p in analyses[w].lexical_parts
            ), f"{w} linked to ein|article|"

    def test_f10_f11_f20_case_sensitive_prefixes_auto_weg_and_zusammen(
        self, tmp_path: Path
    ) -> None:
        entries = [
            _make_entry(
                "General", "noun", morph={"gender": "m"}, glosses=["military general"]
            ),
            _make_entry(
                "Sekretär", "noun", morph={"gender": "m"}, glosses=["secretary"]
            ),
            _make_entry(
                "Präsident", "noun", morph={"gender": "m"}, glosses=["president"]
            ),
            _make_entry("Stadt", "noun", morph={"gender": "f"}, glosses=["city"]),
            _make_entry(
                "Grund", "noun", morph={"gender": "m"}, glosses=["ground, basis"]
            ),
            _make_entry("Schule", "noun", morph={"gender": "f"}, glosses=["school"]),
            _make_entry("Auto", "noun", morph={"gender": "n"}, glosses=["car"]),
            _make_entry("Bahn", "noun", morph={"gender": "f"}, glosses=["rail, track"]),
            _make_entry("Weg", "noun", morph={"gender": "m"}, glosses=["way, path"]),
            _make_entry("zu", "prep", glosses=["to"]),
            _make_entry(
                "Generalsekretär",
                "noun",
                morph={"gender": "m"},
                glosses=["secretary-general"],
                etymology_templates=[
                    {
                        "name": "af",
                        "args": {"1": "de", "2": "general-", "3": "Sekretär"},
                    }
                ],
            ),
            _make_entry(
                "Vizepräsident",
                "noun",
                morph={"gender": "m"},
                glosses=["vice president"],
                etymology_templates=[
                    {
                        "name": "prefix",
                        "args": {
                            "1": "de",
                            "2": "vize",
                            "3": "Präsident",
                            "gloss1": "vice",
                        },
                    }
                ],
            ),
            _make_entry(
                "Hauptstadt",
                "noun",
                morph={"gender": "f"},
                glosses=["capital city"],
                etymology_templates=[
                    {
                        "name": "prefix",
                        "args": {
                            "1": "de",
                            "2": "haupt",
                            "t1": "main, chief",
                            "3": "Stadt",
                        },
                    }
                ],
            ),
            _make_entry(
                "Grundschule",
                "noun",
                morph={"gender": "f"},
                glosses=["elementary school"],
                etymology_templates=[
                    {
                        "name": "prefix",
                        "args": {"1": "de", "2": "grund", "t1": "basic", "3": "Schule"},
                    }
                ],
            ),
            _make_entry(
                "Autobahn",
                "noun",
                morph={"gender": "f"},
                glosses=["highway"],
                etymology_templates=[
                    {"name": "compound", "args": {"1": "de", "2": "Auto", "3": "Bahn"}}
                ],
            ),
            _make_entry(
                "weg",
                "adv",
                glosses=["away, gone"],
                etymology_templates=[
                    {"name": "com", "args": {"1": "de", "2": "in", "3": "Weg"}}
                ],
            ),
            # F20: zusammen mistagged as adj in lexicon must still be blocked as opaque function word!
            _make_entry(
                "zusammen",
                "adj",
                glosses=["together"],
                etymology_templates=[
                    {
                        "name": "prefix",
                        "args": {"1": "de", "2": "zu", "3": "sammen", "t2": "together"},
                    }
                ],
            ),
        ]
        lex = [_make_lex(e, rank=(i + 1) * 100) for i, e in enumerate(entries)]
        ranks = {e.lemma: e.rank for e in lex}

        with _create_wiki(tmp_path, entries) as wiki:
            analyses = {
                a.lemma: a for a in analyze_lexicon(lex, wiki, lemma_ranks=ranks)
            }

        # F10: general-, vize-, haupt- stay bound prefixes; grund- matches Grund|noun|m
        assert "general-" in analyses["Generalsekretär"].bound_affixes
        assert all(
            p.part != "General" for p in analyses["Generalsekretär"].lexical_parts
        )
        assert "vize-" in analyses["Vizepräsident"].bound_affixes
        assert "haupt-" in analyses["Hauptstadt"].bound_affixes
        assert any(
            p.canonical_key == "Grund|noun|m"
            for p in analyses["Grundschule"].lexical_parts
        )

        # F11: Capitalized Auto resolves to Auto|noun|n, NOT bound prefix Auto-
        assert analyses["Autobahn"].kind == "compound"
        assert "Auto-" not in analyses["Autobahn"].bound_affixes
        assert any(
            p.canonical_key == "Auto|noun|n" for p in analyses["Autobahn"].lexical_parts
        )

        # Guardrail 6: weg stays simple with empty bound_affixes
        assert analyses["weg"].kind == "simple"
        assert analyses["weg"].bound_affixes == []

        # F20: zusammen blocked as opaque function word even when pos=="adj"
        assert analyses["zusammen"].kind == "simple"
        assert analyses["zusammen"].lexical_parts == []
        assert analyses["zusammen"].prereq_blocked_reason.startswith("function_pos:")


class TestTemplatesForeignSyntaxMultiTemplateF12F13F14F15:
    """F12 (com+/ety/surf + deverbal/back-form guardrails), F13 (foreign/syntax leaks), F14 (multi-template), F15 (order & glosses)."""

    def test_f12_parses_com_plus_ety_surf_and_excludes_deverbal_and_backform(
        self, tmp_path: Path
    ) -> None:
        entries = [
            _make_entry("Woche", "noun", morph={"gender": "f"}, glosses=["week"]),
            _make_entry("Ende", "noun", morph={"gender": "n"}, glosses=["end"]),
            _make_entry("Europa", "noun", morph={"gender": "n"}, glosses=["Europe"]),
            _make_entry("bewegen", "verb", glosses=["to move"]),
            _make_entry("richten", "verb", glosses=["to direct"]),
            _make_entry("mieten", "verb", glosses=["to rent"]),
            _make_entry("er", "pron", glosses=["he"]),
            _make_entry("Burg", "noun", morph={"gender": "f"}, glosses=["castle"]),
            _make_entry("erfolgen", "verb", glosses=["to take place"]),
            _make_entry(
                "Ausländer", "noun", morph={"gender": "m"}, glosses=["foreigner"]
            ),
            _make_entry(
                "Wochenende",
                "noun",
                morph={"gender": "n"},
                glosses=["weekend"],
                etymology_templates=[
                    {
                        "name": "com+",
                        "args": {"1": "de", "2": "Woche", "3": "-n-", "4": "Ende"},
                    }
                ],
            ),
            _make_entry(
                "europäisch",
                "adj",
                glosses=["European"],
                etymology_templates=[
                    {
                        "name": "etymon",
                        "args": {
                            "1": "de",
                            "2": ":af",
                            "3": "Europa<id:Europe>",
                            "4": "-isch",
                        },
                    }
                ],
            ),
            _make_entry(
                "Bewegung",
                "noun",
                morph={"gender": "f"},
                glosses=["movement"],
                etymology_templates=[
                    {
                        "name": "surf",
                        "args": {"1": "+suf", "2": "de", "3": "bewegen", "4": "ung"},
                    }
                ],
            ),
            _make_entry(
                "Richtung",
                "noun",
                morph={"gender": "f"},
                glosses=["direction"],
                etymology_templates=[
                    {"name": "surf", "args": {"1": "de", "2": "richten", "3": "-ung"}}
                ],
            ),
            _make_entry(
                "Mieter",
                "noun",
                morph={"gender": "m"},
                glosses=["tenant"],
                etymology_templates=[
                    {"name": "surf", "args": {"1": "de", "2": "mieten", "3": "er"}}
                ],
            ),
            _make_entry(
                "Bürger",
                "noun",
                morph={"gender": "m"},
                glosses=["citizen"],
                etymology_templates=[
                    {"name": "surf", "args": {"1": "de", "2": "Burg", "3": "-er"}}
                ],
            ),
            # Guardrails 1 & 2: deverbal and back-form must NEVER enter DAG
            _make_entry(
                "Erfolg",
                "noun",
                morph={"gender": "m"},
                glosses=["success"],
                etymology_templates=[
                    {"name": "deverbal", "args": {"1": "de", "2": "erfolgen"}}
                ],
            ),
            _make_entry(
                "Ausland",
                "noun",
                morph={"gender": "n"},
                glosses=["abroad"],
                etymology_templates=[
                    {"name": "back-form", "args": {"1": "de", "2": "Ausländer"}}
                ],
            ),
        ]
        lex = [_make_lex(e, rank=(i + 1) * 100) for i, e in enumerate(entries)]
        ranks = {e.lemma: e.rank for e in lex}

        with _create_wiki(tmp_path, entries) as wiki:
            analyses = {
                a.lemma: a for a in analyze_lexicon(lex, wiki, lemma_ranks=ranks)
            }

        assert {p.part for p in analyses["Wochenende"].lexical_parts} == {
            "Woche",
            "Ende",
        }
        assert analyses["Wochenende"].linking == ["-n-"]
        assert [p.part for p in analyses["europäisch"].lexical_parts] == ["Europa"]
        assert analyses["europäisch"].bound_affixes == ["-isch"]
        assert [p.part for p in analyses["Bewegung"].lexical_parts] == ["bewegen"]
        assert analyses["Bewegung"].bound_affixes == ["-ung"]
        assert [p.part for p in analyses["Richtung"].lexical_parts] == ["richten"]
        # Mieter surf(mieten, er): 'er' must become suffix '-er', NEVER pronoun 'er' ("he")!
        assert [p.part for p in analyses["Mieter"].lexical_parts] == ["mieten"]
        assert analyses["Mieter"].bound_affixes == ["-er"]
        # Opaque diachronic surf: Bürger -> Burg is skipped_opaque
        assert analyses["Bürger"].lexical_parts[0].status == "skipped_opaque"
        assert analyses["Bürger"].active_prereq_parts == []
        # Guardrails 1 & 2: deverbal & back-form stay simple (story-only)
        assert analyses["Erfolg"].kind == "simple"
        assert analyses["Erfolg"].active_prereq_parts == []
        assert analyses["Ausland"].kind == "simple"
        assert analyses["Ausland"].active_prereq_parts == []

    def test_f13_and_f15_strips_foreign_args_and_structural_syntax_and_orders_affixes(
        self, tmp_path: Path
    ) -> None:
        entries = [
            _make_entry("frei", "adj", glosses=["free"]),
            _make_entry(
                "Einfluss", "noun", morph={"gender": "m"}, glosses=["influence"]
            ),
            _make_entry("Spiel", "noun", morph={"gender": "n"}, glosses=["game, play"]),
            _make_entry("spielen", "verb", glosses=["to play"]),
            _make_entry(
                "Platz", "noun", morph={"gender": "m"}, glosses=["place, square"]
            ),
            _make_entry(
                "Demokratie",
                "noun",
                morph={"gender": "f"},
                glosses=["democracy"],
                etymology_templates=[
                    {
                        "name": "af",
                        "args": {
                            "1": "de",
                            "2": "grc:δῆμος",
                            "t1": "people",
                            "3": "-kratie",
                        },
                    }
                ],
            ),
            _make_entry(
                "diskutieren",
                "verb",
                glosses=["to discuss"],
                etymology_templates=[
                    {
                        "name": "af",
                        "args": {
                            "1": "de",
                            "lang1": "la",
                            "2": "discutiō",
                            "3": "-ieren",
                        },
                    }
                ],
            ),
            _make_entry(
                "Freiheit",
                "noun",
                morph={"gender": "f"},
                glosses=["freedom"],
                etymology_templates=[
                    {
                        "name": "af",
                        "args": {
                            "1": "de",
                            "2": "frei",
                            "3": "heit",
                            "t1": "free",
                            "t2": "-hood",
                        },
                    }
                ],
            ),
            _make_entry(
                "beeinflussen",
                "verb",
                glosses=["to influence"],
                etymology_templates=[
                    {"name": "af", "args": {"1": "de", "2": "Einfluss", "3": "be- -en"}}
                ],
            ),
            _make_entry(
                "Berichterstattung",
                "noun",
                morph={"gender": "f"},
                glosses=["reporting, coverage"],
                etymology_templates=[
                    {
                        "name": "suf",
                        "args": {"1": "de", "2": "Bericht erstatten", "3": "ung"},
                    }
                ],
            ),
            _make_entry(
                "Spielplatz",
                "noun",
                morph={"gender": "m"},
                glosses=["playground"],
                etymology_templates=[
                    {
                        "name": "ety",
                        "args": {
                            "1": "de",
                            "2": ":af",
                            "3": "[<LINK(['Spiel']){} >, '/', <LINK(['spielen']){} >, '<t:play>']",
                            "4": "Platz<t:place>",
                        },
                    },
                    {
                        "name": "affix",
                        "args": {"1": "de", "2": "Spiel/spielen", "3": "Platz"},
                    },
                ],
            ),
            _make_entry(
                "Daten",
                "noun",
                morph={"gender": "pl", "pluralia_tantum": True},
                glosses=["data"],
                etymology_templates=[
                    {"name": "af", "args": {"1": "de", "2": "Data", "3": "-en"}}
                ],
            ),
        ]
        lex = [_make_lex(e, rank=(i + 1) * 100) for i, e in enumerate(entries)]
        ranks = {e.lemma: e.rank for e in lex}

        with _create_wiki(tmp_path, entries) as wiki:
            analyses = {
                a.lemma: a for a in analyze_lexicon(lex, wiki, lemma_ranks=ranks)
            }

        # Foreign args completely excluded from lexical_parts (no grc: or discutiō leaks!)
        assert analyses["Demokratie"].kind == "simple"
        assert analyses["Demokratie"].lexical_parts == []
        assert analyses["diskutieren"].kind == "simple"
        assert analyses["diskutieren"].lexical_parts == []

        # Freiheit: unhyphenated 'heit' normalized to '-heit' in bound_affixes
        assert [p.part for p in analyses["Freiheit"].lexical_parts] == ["frei"]
        assert analyses["Freiheit"].bound_affixes == ["-heit"]

        # beeinflussen: circumfix 'be- -en' split into prefix 'be-' BEFORE suffix '-en' (F13 + F15)
        assert [p.part for p in analyses["beeinflussen"].lexical_parts] == ["Einfluss"]
        assert analyses["beeinflussen"].bound_affixes == ["be-", "-en"]

        # Berichterstattung: multi-word 'Bericht erstatten' skipped cleanly
        assert analyses["Berichterstattung"].kind == "simple"
        assert analyses["Berichterstattung"].lexical_parts == []

        # Spielplatz: slash alternative resolved cleanly to Spiel + Platz (ignoring broken <LINK> ety!)
        assert [p.part for p in analyses["Spielplatz"].lexical_parts] == [
            "Spiel",
            "Platz",
        ]

        # Daten -> Data (excluded root) must have a non-blank gloss (F15)
        assert analyses["Daten"].lexical_parts[0].part == "Data"
        assert analyses["Daten"].lexical_parts[0].part_gloss != ""

    def test_f14_multi_template_scoring_picks_immediate_core_base_and_preserves_suffixes(
        self, tmp_path: Path
    ) -> None:
        entries = [
            _make_entry("merken", "verb", glosses=["to notice"]),
            _make_entry(
                "aufmerken",
                "verb",
                morph={"separable": True},
                glosses=["to pay attention"],
            ),
            _make_entry("auf", "prep", glosses=["on, up"]),
            _make_entry("entwickeln", "verb", glosses=["to develop"]),
            _make_entry("wickeln", "verb", glosses=["to wrap"]),
            _make_entry(
                "Langeweile", "noun", morph={"gender": "f"}, glosses=["boredom"]
            ),
            _make_entry("lang", "adj", glosses=["long"]),
            _make_entry("Weile", "noun", morph={"gender": "f"}, glosses=["while"]),
            _make_entry("Pflicht", "noun", morph={"gender": "f"}, glosses=["duty"]),
            _make_entry("Mut", "noun", morph={"gender": "m"}, glosses=["courage"]),
            _make_entry(
                "ausbilden",
                "verb",
                morph={"separable": True},
                glosses=["to train, educate"],
            ),
            _make_entry(
                "Bildung", "noun", morph={"gender": "f"}, glosses=["education"]
            ),
            _make_entry("aus", "prep", glosses=["out of"]),
            _make_entry(
                "anführen", "verb", morph={"separable": True}, glosses=["to lead"]
            ),
            _make_entry(
                "Führer", "noun", morph={"gender": "m"}, glosses=["leader, guide"]
            ),
            _make_entry("an", "prep", glosses=["at, on"]),
            _make_entry(
                "aufmerksam",
                "adj",
                glosses=["attentive"],
                etymology_templates=[
                    {
                        "name": "af",
                        "args": {
                            "1": "de",
                            "2": "aufmerken",
                            "gloss1": "to observe",
                            "3": "-sam",
                        },
                    },
                    {"name": "af", "args": {"1": "de", "2": "auf-", "3": "merken"}},
                ],
            ),
            _make_entry(
                "Entwickler",
                "noun",
                morph={"gender": "m"},
                glosses=["developer"],
                etymology_templates=[
                    {
                        "name": "af",
                        "args": {"1": "de", "2": "ent-", "3": "wickeln", "4": "-er"},
                    },
                    {"name": "af", "args": {"1": "de", "2": "entwickeln", "3": "-er"}},
                ],
            ),
            _make_entry(
                "langweilig",
                "adj",
                glosses=["boring"],
                etymology_templates=[
                    {"name": "af", "args": {"1": "de", "2": "Langeweile", "3": "-ig"}},
                    {
                        "name": "af",
                        "args": {"1": "de", "2": "lang", "3": "Weile", "4": "-ig"},
                    },
                ],
            ),
            _make_entry(
                "verpflichten",
                "verb",
                glosses=["to obligate"],
                etymology_templates=[
                    {"name": "pre", "args": {"1": "de", "2": "ver", "3": "pflichten"}},
                    {
                        "name": "af",
                        "args": {"1": "de", "2": "ver-", "3": "Pflicht", "4": "-en"},
                    },
                ],
            ),
            _make_entry(
                "vermuten",
                "verb",
                glosses=["to suspect, suppose"],
                etymology_templates=[
                    {"name": "prefix", "args": {"1": "de", "2": "ver", "3": "muten"}},
                    {"name": "suffix", "args": {"1": "de", "2": "Mut", "3": "-en"}},
                ],
            ),
            _make_entry(
                "Ausbildung",
                "noun",
                morph={"gender": "f"},
                glosses=["training, apprenticeship"],
                etymology_templates=[
                    {"name": "affix", "args": {"1": "de", "2": "aus-", "3": "Bildung"}},
                    {
                        "name": "affix",
                        "args": {"1": "de", "2": "ausbilden", "3": "-ung"},
                    },
                ],
            ),
            _make_entry(
                "Anführer",
                "noun",
                morph={"gender": "m"},
                glosses=["leader"],
                etymology_templates=[
                    {"name": "suffix", "args": {"1": "de", "2": "anführen", "3": "er"}},
                    {"name": "prefix", "args": {"1": "de", "2": "an", "3": "Führer"}},
                ],
            ),
        ]
        lex = [
            _make_lex(e, rank=(i + 1) * 100)
            for i, e in enumerate(entries)
            if e.word not in {"aufmerken", "wickeln"}
        ]
        ranks = {"aufmerken": 30_000, "wickeln": 12_000}
        for e in lex:
            ranks[e.lemma] = e.rank

        with _create_wiki(tmp_path, entries) as wiki:
            analyses = {
                a.lemma: a for a in analyze_lexicon(lex, wiki, lemma_ranks=ranks)
            }

        # aufmerksam must preserve '-sam' (not drop it by picking auf + merken!)
        assert "-sam" in analyses["aufmerksam"].bound_affixes
        # Entwickler must pick immediate Core base entwickeln + -er
        assert [p.part for p in analyses["Entwickler"].lexical_parts] == ["entwickeln"]
        # langweilig must pick immediate Core base Langeweile + -ig (never Weile!)
        assert [p.part for p in analyses["langweilig"].lexical_parts] == ["Langeweile"]
        # verpflichten must pick Core Pflicht over bound pflichten
        assert [p.part for p in analyses["verpflichten"].lexical_parts] == ["Pflicht"]
        # vermuten must pick Core Mut over bound muten
        assert [p.part for p in analyses["vermuten"].lexical_parts] == ["Mut"]
        # Ausbildung must pick immediate Core base ausbilden + -ung
        assert [p.part for p in analyses["Ausbildung"].lexical_parts] == ["ausbilden"]
        # Anführer must pick immediate Core base anführen + -er
        assert [p.part for p in analyses["Anführer"].lexical_parts] == ["anführen"]

    def test_same_slot_added_root_homograph_and_opaque_surf_exclusions(
        self, tmp_path: Path
    ) -> None:
        entries = [
            # dichten has TWO same-slot (verb, insep) rows; Dichter (t1='to compose') MUST pick 'to compose', NOT 'to caulk'!
            _make_entry(
                "Dichter",
                "noun",
                morph={"gender": "m"},
                glosses=["poet"],
                etymology_templates=[
                    {
                        "name": "af",
                        "args": {
                            "1": "de",
                            "2": "dichten",
                            "t1": "to compose",
                            "3": "-er",
                        },
                    }
                ],
            ),
            _make_entry(
                "dichten", "verb", glosses=["to caulk, seal (prevent leakage)"]
            ),
            _make_entry(
                "dichten", "verb", glosses=["to compose (a text, almost always poetry)"]
            ),
            # Opaque surf / drifted Added Roots must be excluded to skipped_opaque
            _make_entry(
                "Universität",
                "noun",
                morph={"gender": "f"},
                glosses=["university"],
                etymology_templates=[
                    {
                        "name": "surf",
                        "args": {"1": "de", "2": "universitär", "3": "-ität"},
                    }
                ],
            ),
            _make_entry("universitär", "adj", glosses=["varsity, university-related"]),
            _make_entry(
                "Botschaft",
                "noun",
                morph={"gender": "f"},
                glosses=["message, embassy"],
                etymology_templates=[
                    {"name": "surf", "args": {"1": "de", "2": "Bote", "3": "-schaft"}}
                ],
            ),
            _make_entry("Bote", "noun", morph={"gender": "m"}, glosses=["messenger"]),
            _make_entry(
                "verlangen",
                "verb",
                glosses=["to demand"],
                etymology_templates=[
                    {"name": "pre", "args": {"1": "de", "2": "ver", "3": "langen"}}
                ],
            ),
            _make_entry("langen", "verb", glosses=["to reach, grab"]),
        ]
        lex = [
            _make_lex(entries[0], rank=3900),
            _make_lex(entries[3], rank=700),
            _make_lex(entries[5], rank=1600),
            _make_lex(entries[7], rank=1200),
        ]
        ranks = {
            "dichten": 7_925,
            "universitär": 14_882,
            "Bote": 13_453,
            "langen": 1_238,
        }
        with _create_wiki(tmp_path, entries) as wiki:
            analyses = {
                a.lemma: a for a in analyze_lexicon(lex, wiki, lemma_ranks=ranks)
            }

        dicht_part = analyses["Dichter"].lexical_parts[0]
        assert dicht_part.status == "missing"
        assert "compose" in dicht_part.part_gloss.lower()
        assert "caulk" not in dicht_part.part_gloss.lower()

        for dep in ("Universität", "Botschaft", "verlangen"):
            assert analyses[dep].lexical_parts[0].status == "skipped_opaque"
            assert analyses[dep].active_prereq_parts == []


class TestSerializationConfixFallbackAndEdgeCases:
    """Additional edge-case & public-seam tests for serialization, confix, file-based ranks, and fallbacks."""

    def test_word_analysis_and_part_check_dict_roundtrip_and_blocked_prereqs(
        self,
    ) -> None:
        pc = PartCheck(
            part="Tritt",
            status="missing",
            canonical_key="Tritt|noun|m",
            part_gloss="step",
            part_zipf=4.75,
            lemma_rank=12_967,
        )
        assert PartCheck.from_dict(pc.to_dict()) == pc

        wa = WordAnalysis(
            canonical_key="Rücktritt|noun|m",
            lemma="Rücktritt",
            pos="noun",
            disambiguator="m",
            rank=2426,
            kind="derivation",
            template_name="af",
            lexical_parts=[pc],
            bound_affixes=["rück-"],
            linking=[],
            etymology_text="rück- + Tritt",
        )
        assert WordAnalysis.from_dict(wa.to_dict()) == wa
        assert len(wa.active_prereq_parts) == 1

        wa_blocked = WordAnalysis(
            canonical_key="zusammen|adj|",
            lemma="zusammen",
            pos="adj",
            disambiguator="",
            rank=181,
            kind="simple",
            lexical_parts=[pc],
            prereq_blocked_reason="function_pos:adv",
        )
        assert wa_blocked.active_prereq_parts == []

    def test_compute_folded_lemma_ranks_from_leipzig_files_and_multi_target_folding(
        self, tmp_path: Path
    ) -> None:
        from anki_german.compounds import compute_folded_lemma_ranks

        entries = [
            _make_entry("sein", "verb", glosses=["to be"]),
            _make_entry("hallo", "intj", glosses=["hello"]),
            _make_entry("Kind", "noun", morph={"gender": "n"}, glosses=["child"]),
            _make_entry("fallen", "verb", glosses=["to fall"]),
            _make_entry("fällen", "verb", glosses=["to fell"]),
            _make_entry(
                "Gehen", "noun", morph={"gender": "n"}, glosses=["gerund of gehen"]
            ),
            _make_entry("gehen", "verb", glosses=["to go"]),
            _make_entry("Sie", "pron", glosses=["you (formal)"]),
            _make_entry("der", "article", glosses=["the"]),
            _make_entry(
                "Der", "noun", morph={"gender": "m"}, glosses=["rare capital homograph"]
            ),
        ]
        form_ofs = [
            ("Kinder", "Kind", "noun", ["plural"], False),
            ("fällt", "fallen", "verb", ["third-person", "present"], False),
            ("fällt", "fällen", "verb", ["third-person", "present"], False),
            ("Gehen", "gehen", "verb", ["verbal-noun"], False),
        ]
        leip_file = tmp_path / "words.txt"
        leip_file.write_text(
            "1\tist\t5000\n2\tHallo\t1200\n3\tKind\t800\n4\tKinder\t600\n5\tfallen\t700\n6\tfällen\t100\n7\tfällt\t500\n8\tgehen\t900\n9\tGehen\t50\n10\tSie\t2000\n11\tder\t8000\n12\tDer\t400\n13\t12345\t999",
            encoding="utf-8",
        )
        with _create_wiki(tmp_path, entries, form_ofs) as wiki:
            ranks = compute_folded_lemma_ranks(wiki, [(leip_file, 1.0)])

        assert "sein" in ranks
        assert "hallo" in ranks
        assert "Kind" in ranks
        assert ranks["fallen"] < ranks["fällen"]
        assert "Der" not in ranks  # 400 - 0.25*8000 <= 0 -> dropped cleanly!

    def test_confix_inline_modifiers_zipf_fallback_and_excluded_gloss_fallbacks(
        self, tmp_path: Path
    ) -> None:
        from anki_german.compounds import _clean_template_arg, _extract_from_template

        assert (
            _clean_template_arg("[[fahren|fährt]]<t:drive><pos:verb><id:motion>")
            == "fahren"
        )

        entries = [
            _make_entry("Brauer", "noun", morph={"gender": "m"}, glosses=["brewer"]),
            _make_entry(
                "Stamm", "noun", morph={"gender": "m"}, glosses=["stem, trunk"]
            ),
            _make_entry("Haus", "noun", morph={"gender": "n"}, glosses=["house"]),
            _make_entry("tragen", "verb", glosses=["to carry"]),
            _make_entry(
                "Brauerei",
                "noun",
                morph={"gender": "f"},
                glosses=["brewery"],
                etymology_templates=[
                    {"name": "suf", "args": {"1": "de", "2": "Brauer", "3": "ei"}}
                ],
            ),
            _make_entry(
                "Geologie",
                "noun",
                morph={"gender": "f"},
                glosses=["geology"],
                etymology_templates=[
                    {
                        "name": "confix",
                        "args": {"1": "de", "2": "geo", "3": "Stamm", "4": "logie"},
                    }
                ],
            ),
            _make_entry(
                "Haustür",
                "noun",
                morph={"gender": "f"},
                glosses=["front door"],
                etymology_templates=[
                    {"name": "confix", "args": {"1": "de", "2": "Haus", "3": "tür"}}
                ],
            ),
            _make_entry(
                "Fantasiewort",
                "noun",
                morph={"gender": "n"},
                glosses=["fantasy word"],
                etymology_templates=[
                    {
                        "name": "af",
                        "args": {
                            "1": "de",
                            "2": "de:Uraltstamm",
                            "3": "-wort",
                            "pos1": "noun",
                        },
                    }
                ],
            ),
            _make_entry(
                "Vortrag",
                "noun",
                morph={"gender": "m"},
                glosses=["lecture"],
                etymology_templates=[
                    {
                        "name": "surf",
                        "args": {"1": "+pre", "2": "de", "3": "vor", "4": "tragen"},
                    },
                    {
                        "name": "ety",
                        "args": {"1": "de", "2": ":inh", "3": "gmh:vortrac"},
                    },
                    {"name": "surf", "args": {"1": "fr", "2": "foo", "3": "bar"}},
                    {"name": "af", "args": {"1": "en", "2": "foo", "3": "bar"}},
                ],
            ),
            _make_entry("vor", "prep", glosses=["before, in front of"]),
            _make_entry(
                "Stammhaus",
                "noun",
                morph={"gender": "n"},
                glosses=["ancestral home"],
                etymology_templates=[
                    {"name": "prefix", "args": {"1": "de", "2": "haus", "3": "Stamm"}}
                ],
            ),
        ]
        lex = [
            _make_lex(entries[1], rank=500),  # Stamm
            _make_lex(entries[2], rank=100),  # Haus
            _make_lex(entries[3], rank=200),  # tragen
            _make_lex(entries[4], rank=4500),  # Brauerei
            _make_lex(entries[5], rank=4600),  # Geologie
            _make_lex(entries[6], rank=4700),  # Haustür
            _make_lex(entries[7], rank=4800),  # Fantasiewort
            _make_lex(entries[8], rank=1200),  # Vortrag
            _make_lex(entries[9], rank=60),  # vor
            _make_lex(entries[10], rank=3000),  # Stammhaus
        ]
        lex_by_exact = {e.lemma: [e] for e in lex}

        with _create_wiki(tmp_path, entries) as wiki:
            # Test legacy _extract_from_template wrapper
            extracted = _extract_from_template(
                "Geologie",
                {
                    "name": "confix",
                    "args": {"1": "de", "2": "geo", "3": "Stamm", "4": "logie"},
                },
                lex_by_exact,
                wiki,
            )
            assert extracted == (["Stamm"], ["geo-", "-logie"], [])

            # Test strict >15,000 rejection on Brauerei -> Brauer (#16,394)
            a_brau = analyze_entry(
                lex[3], lex_by_exact, wiki, lemma_ranks={"Brauer": 16_394}
            )
            assert a_brau.lexical_parts[0].status == "skipped_low_freq"
            assert a_brau.lexical_parts[0].part_gloss == "brewer"

            # Test legacy Zipf fallback when lemma_ranks=None
            a_brau_zipf = analyze_entry(lex[3], lex_by_exact, wiki, lemma_ranks=None)
            assert a_brau_zipf.lexical_parts[0].part == "Brauer"

            # Test confix with standalone first part (Haus) + unknown suffix (-tür)
            a_haus = analyze_entry(
                lex[5], lex_by_exact, wiki, lemma_ranks={"Haus": 100}
            )
            assert a_haus.lexical_parts[0].canonical_key == "Haus|noun|n"
            assert a_haus.bound_affixes == ["-tür"]

            # Test de: prefix stripping + historical fallback gloss when part not in Wiktionary at all
            a_fant = analyze_entry(lex[6], lex_by_exact, wiki, lemma_ranks={})
            assert a_fant.lexical_parts[0].part == "Uraltstamm"
            assert a_fant.lexical_parts[0].part_gloss != ""

            # Test +pre shift in surf & skipping non-German/non-affix ety/surf templates
            a_vor = analyze_entry(
                lex[7], lex_by_exact, wiki, lemma_ranks={"vor": 60, "tragen": 200}
            )
            assert {p.part for p in a_vor.lexical_parts} == {"vor", "tragen"}

            # Test F10 exact-case prefix (haus stays bound prefix haus-, never silently flips case!)
            a_sh = analyze_entry(
                lex[9], lex_by_exact, wiki, lemma_ranks={"Haus": 100, "Stamm": 500}
            )
            assert "haus-" in a_sh.bound_affixes
            assert [p.part for p in a_sh.lexical_parts] == ["Stamm"]


class TestTicket20ConsensusDiagnosisFixes:
    """Ticket #20: 8 unanimous (3/3) + 4 contested (2/3) DAG/root fixes."""

    def test_demotes_opaque_added_roots_and_drifted_core_edges(
        self, tmp_path: Path
    ) -> None:
        entries = [
            # 1. Opaque Added Roots: wickeln -> entwickeln, Steig -> Bahnsteig, Hub -> Hubschrauber
            _make_entry("wickeln", "verb", glosses=["to wrap, wind around, coil"]),
            _make_entry(
                "entwickeln",
                "verb",
                glosses=["to develop"],
                etymology_templates=[
                    {
                        "name": "prefix",
                        "args": {
                            "1": "de",
                            "2": "ent",
                            "3": "wickeln",
                            "t1": "un-",
                            "t2": "to wrap",
                        },
                    }
                ],
            ),
            _make_entry("Bahn", "noun", morph={"gender": "f"}, glosses=["train, rail"]),
            _make_entry(
                "Steig",
                "noun",
                morph={"gender": "m"},
                glosses=["climb (steep upward path)"],
            ),
            _make_entry(
                "Bahnsteig",
                "noun",
                morph={"gender": "m"},
                glosses=["train platform"],
                etymology_templates=[
                    {"name": "com", "args": {"1": "de", "2": "Bahn", "3": "Steig"}}
                ],
            ),
            _make_entry("Hub", "noun", morph={"gender": "m"}, glosses=["lift, stroke"]),
            _make_entry("Schraube", "noun", morph={"gender": "f"}, glosses=["screw"]),
            _make_entry(
                "Hubschrauber",
                "noun",
                morph={"gender": "m"},
                glosses=["helicopter"],
                etymology_templates=[
                    {
                        "name": "com+",
                        "args": {
                            "1": "de",
                            "2": "Hub<t:lift>",
                            "3": "Schraube<t:screw>",
                            "4": "-er",
                        },
                    }
                ],
            ),
            # 2. Suppletive & semantically drifted Core edges
            _make_entry("wenig", "adj", glosses=["little, few"]),
            _make_entry(
                "minder",
                "adj",
                glosses=["comparative degree of wenig"],
                is_inflection_only=True,
                all_sense_tags=["comparative", "form-of", "formal"],
            ),
            _make_entry(
                "Minderheit",
                "noun",
                morph={"gender": "f"},
                glosses=["minority"],
                etymology_templates=[
                    {"name": "af", "args": {"1": "de", "2": "minder", "3": "-heit"}}
                ],
            ),
            _make_entry("Satz", "noun", morph={"gender": "m"}, glosses=["sentence"]),
            _make_entry(
                "Grund", "noun", morph={"gender": "m"}, glosses=["ground, reason"]
            ),
            _make_entry("gegen", "prep", glosses=["against"]),
            _make_entry("an", "prep", glosses=["on, at"]),
            _make_entry(
                "Einsatz",
                "noun",
                morph={"gender": "m"},
                glosses=["deployment, use"],
                etymology_templates=[
                    {
                        "name": "surface analysis",
                        "args": {"1": "de", "2": "ein-", "3": "Satz"},
                    }
                ],
            ),
            _make_entry(
                "Grundsatz",
                "noun",
                morph={"gender": "m"},
                glosses=["principle, tenet"],
                etymology_templates=[
                    {"name": "prefix", "args": {"1": "de", "2": "grund", "3": "Satz"}}
                ],
            ),
            _make_entry(
                "Gegensatz",
                "noun",
                morph={"gender": "m"},
                glosses=["contrast, opposite"],
                etymology_templates=[
                    {
                        "name": "affix",
                        "args": {
                            "1": "de",
                            "2": "gegen-",
                            "3": "Satz",
                            "gloss2": "set",
                        },
                    }
                ],
            ),
            _make_entry(
                "Ansatz",
                "noun",
                morph={"gender": "m"},
                glosses=["approach, attempt"],
                etymology_templates=[
                    {"name": "prefix", "args": {"1": "de", "2": "an", "3": "Satz"}}
                ],
            ),
            _make_entry("mögen", "verb", glosses=["to like"]),
            _make_entry(
                "möglich",
                "adj",
                glosses=["possible"],
                etymology_templates=[
                    {"name": "suffix", "args": {"1": "de", "2": "mögen", "3": "-lich"}}
                ],
            ),
            _make_entry(
                "Vermögen",
                "noun",
                morph={"gender": "n"},
                glosses=["wealth, fortune"],
                etymology_templates=[
                    {
                        "name": "prefix",
                        "args": {
                            "1": "de",
                            "2": "ver",
                            "3": "mögen",
                            "t2": "to like, want to",
                        },
                    }
                ],
            ),
            _make_entry("wohl", "adv", glosses=["probably, presumably"]),
            _make_entry(
                "Stand", "noun", morph={"gender": "m"}, glosses=["state, status"]
            ),
            _make_entry(
                "Wohlstand",
                "noun",
                morph={"gender": "m"},
                glosses=["prosperity, wealth"],
                etymology_templates=[
                    {"name": "af", "args": {"1": "de", "2": "wohl", "3": "Stand"}}
                ],
            ),
            _make_entry("dürfen", "verb", glosses=["to be allowed to, may"]),
            _make_entry(
                "bedürfen",
                "verb",
                glosses=["to require, to need"],
                etymology_templates=[
                    {"name": "surf", "args": {"1": "de", "2": "be-", "3": "dürfen"}}
                ],
            ),
        ]
        form_ofs = [
            ("minder", "wenig", "adj", ["comparative", "form-of", "formal"], False)
        ]
        lex = [
            _make_lex(entries[1], rank=785),  # entwickeln
            _make_lex(entries[2], rank=450),  # Bahn
            _make_lex(entries[4], rank=4859),  # Bahnsteig
            _make_lex(entries[7], rank=3513),  # Hubschrauber
            _make_lex(entries[8], rank=176),  # wenig
            _make_lex(entries[10], rank=3622),  # Minderheit
            _make_lex(entries[11], rank=748),  # Satz
            _make_lex(entries[12], rank=300),  # Grund
            _make_lex(entries[13], rank=80),  # gegen
            _make_lex(entries[14], rank=20),  # an
            _make_lex(entries[15], rank=344),  # Einsatz
            _make_lex(entries[16], rank=4011),  # Grundsatz
            _make_lex(entries[17], rank=1294),  # Gegensatz
            _make_lex(entries[18], rank=1715),  # Ansatz
            _make_lex(entries[19], rank=636),  # mögen
            _make_lex(entries[20], rank=177),  # möglich
            _make_lex(entries[21], rank=2059),  # Vermögen
            _make_lex(entries[22], rank=146),  # wohl
            _make_lex(entries[23], rank=500),  # Stand
            _make_lex(entries[24], rank=4296),  # Wohlstand
            _make_lex(entries[25], rank=222),  # dürfen
            _make_lex(entries[26], rank=4422),  # bedürfen
        ]
        ranks = {
            "wickeln": 8214,
            "Steig": 10681,
            "Hub": 12500,
            "Schraube": 5684,
            **{e.lemma: e.rank for e in lex},
        }
        with _create_wiki(tmp_path, entries, form_ofs) as wiki:
            analyses = {
                a.lemma: a for a in analyze_lexicon(lex, wiki, lemma_ranks=ranks)
            }

        demoted_expectations = [
            ("entwickeln", "wickeln"),
            ("Bahnsteig", "Steig"),
            ("Hubschrauber", "Hub"),
            ("Minderheit", "minder"),
            ("Einsatz", "Satz"),
            ("Grundsatz", "Satz"),
            ("Gegensatz", "Satz"),
            ("Ansatz", "Satz"),
            ("möglich", "mögen"),
            ("Vermögen", "mögen"),
            ("Wohlstand", "wohl"),
            ("bedürfen", "dürfen"),
        ]
        for dep, root in demoted_expectations:
            parts = analyses[dep].lexical_parts
            match = [p for p in parts if p.part == root]
            assert match, f"Expected Excluded Root {root!r} on {dep}, got {parts}"
            assert match[0].status == "skipped_opaque", (
                f"{dep} -> {root} expected skipped_opaque, got {match[0].status}"
            )
            assert match[0].canonical_key == ""
            assert match[0].part_gloss != ""
            assert root not in [ap.part for ap in analyses[dep].active_prereq_parts]

        # Ensure Minderheit does NOT link to wenig|adj|
        assert all(
            ap.canonical_key != "wenig|adj|"
            for ap in analyses["Minderheit"].active_prereq_parts
        )
        # Ensure transparent sibling roots remain active!
        assert any(
            ap.canonical_key == "Bahn|noun|f"
            for ap in analyses["Bahnsteig"].active_prereq_parts
        )
        assert any(
            ap.canonical_key == "Schraube|noun|f"
            for ap in analyses["Hubschrauber"].active_prereq_parts
        )
        assert any(
            ap.canonical_key == "Stand|noun|m"
            for ap in analyses["Wohlstand"].active_prereq_parts
        )
        assert any(
            ap.canonical_key == "Grund|noun|m"
            for ap in analyses["Grundsatz"].active_prereq_parts
        )

    def test_fixes_wrong_pos_links_lautsprecher_ebene_and_reichlich(
        self, tmp_path: Path
    ) -> None:
        entries = [
            # Lautsprecher -> laut|adj| (NOT laut|prep|)
            _make_entry("laut", "prep", glosses=["according to"]),
            _make_entry("laut", "adj", glosses=["loud, noisy"]),
            _make_entry("Sprecher", "noun", morph={"gender": "m"}, glosses=["speaker"]),
            _make_entry(
                "Lautsprecher",
                "noun",
                morph={"gender": "m"},
                glosses=["loudspeaker"],
                etymology_templates=[
                    {
                        "name": "compound",
                        "args": {
                            "1": "de",
                            "2": "laut",
                            "3": "Sprecher",
                            "t1": "loud",
                            "t2": "speaker",
                        },
                    }
                ],
            ),
            # Ebene -> NOT eben|adv| (link eben|adj| if in lexicon, else Excluded Root eben "flat, level")
            _make_entry("eben", "adv", glosses=["just, simply"]),
            _make_entry("eben", "adj", glosses=["flat, smooth, even (of a surface)"]),
            _make_entry(
                "Ebene",
                "noun",
                morph={"gender": "f"},
                glosses=["plane", "plains, flatland"],
                etymology_templates=[
                    {
                        "name": "surf",
                        "args": {
                            "1": "de",
                            "2": "eben",
                            "3": "-e",
                            "pos2": "noun-forming suffix",
                        },
                    }
                ],
            ),
            # reichlich -> reich|adj| (NOT reichen|verb|insep), while ausreichen keeps reichen|verb|insep
            _make_entry("reich", "adj", glosses=["rich, wealthy"]),
            _make_entry("reichen", "verb", glosses=["to reach, to hand, to suffice"]),
            _make_entry(
                "reichlich",
                "adj",
                glosses=["plentiful, abundant"],
                etymology_templates=[
                    {
                        "name": "surface analysis",
                        "args": {"1": "de", "2": "reich", "t1": "rich", "3": "-lich"},
                    },
                    {
                        "name": "suffix",
                        "args": {
                            "1": "de",
                            "2": "reichen",
                            "t1": "to suffice",
                            "3": "-lich",
                        },
                    },
                ],
            ),
            _make_entry(
                "ausreichen",
                "verb",
                morph={"separable": True},
                glosses=["to suffice, to be enough"],
                etymology_templates=[
                    {"name": "prefix", "args": {"1": "de", "2": "aus", "3": "reichen"}}
                ],
            ),
            _make_entry("aus", "prep", glosses=["out of, from"]),
        ]
        # Scenario A: real lexicon state (laut|prep| & eben|adv| in Core; laut|adj| & eben|adj| absent from Core)
        lex_a = [
            _make_lex(entries[0], rank=239),  # laut|prep|
            _make_lex(entries[2], rank=800),  # Sprecher
            _make_lex(entries[3], rank=4479),  # Lautsprecher
            _make_lex(entries[4], rank=266),  # eben|adv|
            _make_lex(entries[6], rank=1286),  # Ebene
            _make_lex(entries[7], rank=1477),  # reich|adj|
            _make_lex(entries[8], rank=701),  # reichen|verb|insep
            _make_lex(entries[9], rank=2533),  # reichlich
            _make_lex(entries[10], rank=1200),  # ausreichen
            _make_lex(entries[11], rank=30),  # aus
        ]
        ranks = {e.lemma: e.rank for e in lex_a}
        with _create_wiki(tmp_path, entries) as wiki:
            an_a = {a.lemma: a for a in analyze_lexicon(lex_a, wiki, lemma_ranks=ranks)}

            # Lautsprecher links to laut|adj| (as promotable missing root), NOT laut|prep|
            ls_laut = next(
                p for p in an_a["Lautsprecher"].lexical_parts if p.part == "laut"
            )
            assert ls_laut.canonical_key == "laut|adj|"
            assert ls_laut.status == "missing"

            # Ebene does NOT link to eben|adv|; becomes Excluded Root eben ("flat, level")
            eb_part = next(p for p in an_a["Ebene"].lexical_parts if p.part == "eben")
            assert eb_part.status == "skipped_opaque"
            assert eb_part.canonical_key == ""
            assert "flat" in eb_part.part_gloss.lower()

            # reichlich links to reich|adj| (NOT reichen|verb|insep)
            rl_part = an_a["reichlich"].lexical_parts[0]
            assert rl_part.canonical_key == "reich|adj|"
            assert rl_part.status == "ahead"
            # ausreichen still links to reichen|verb|insep
            assert any(
                p.canonical_key == "reichen|verb|insep"
                for p in an_a["ausreichen"].lexical_parts
            )

            # Scenario B: if eben|adj| IS in the lexicon, Ebene links directly to eben|adj|
            lex_b = [*lex_a, _make_lex(entries[5], rank=900)]  # eben|adj|
            an_b = {a.lemma: a for a in analyze_lexicon(lex_b, wiki, lemma_ranks=ranks)}
            eb_part_b = next(p for p in an_b["Ebene"].lexical_parts if p.part == "eben")
            assert eb_part_b.canonical_key == "eben|adj|"
            assert eb_part_b.status == "ahead"
