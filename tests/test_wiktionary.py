"""Offline regression and coverage test suite for src/anki_german/wiktionary.py.

Uses compact synthetic Kaikki JSONL.gz fixtures to test all 23 confirmed
Wiktionary morphology defects (F01-F24) and all 5 Do-Not-Overcorrect guardrails
through public seams (build_index, WiktionaryIndex, format_*, render_*).
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

from anki_german.wiktionary import (
    WiktionaryIndex,
    build_index,
    format_adj_sub,
    format_display_word,
    format_noun_sub,
    render_case_table_html,
    render_verb_table_html,
)


def _build_fixture_index(
    tmp_path: Path, entries: list[dict[str, Any]]
) -> WiktionaryIndex:
    gz_path = tmp_path / "kaikki.jsonl.gz"
    db_path = tmp_path / "wiktionary.db"
    with gzip.open(gz_path, "wt", encoding="utf-8") as fh:
        for obj in entries:
            fh.write(json.dumps(obj, ensure_ascii=False) + "\n")
    build_index(gz_path, db_path)
    return WiktionaryIndex(db_path)


# ---------------------------------------------------------------------------
# Slice 1: F01 & F02 — Adjectival nouns (definite singular, definite plural,
# uncountable & bare-template adjectival nouns)
# ---------------------------------------------------------------------------


def test_f01_f02_adjectival_noun_definite_singular_and_plural(tmp_path: Path) -> None:
    """F01 & F02: Countable adjectival nouns emit definite singular display/TTS
    ('der Deutsche') and definite weak plural ('pl. die Deutschen')."""
    entries = [
        {
            "word": "Deutscher",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "+", "f": "+"},
                    "expansion": (
                        "Deutscher m (adjectival, definite nominative der Deutsche, "
                        "genitive (des) Deutschen, plural Deutsche, "
                        "definite plural die Deutschen, feminine Deutsche)"
                    ),
                }
            ],
            "senses": [
                {"tags": ["adjectival", "masculine"], "glosses": ["German (male)"]}
            ],
            "forms": [
                {"form": "der Deutsche", "tags": ["definite", "nominative"]},
                {"form": "Deutschen", "tags": ["genitive"]},
                {"form": "Deutsche", "tags": ["plural"]},
                {"form": "die Deutschen", "tags": ["definite", "plural"]},
            ],
        }
    ]
    with _build_fixture_index(tmp_path, entries) as idx:
        res = idx.lookup_exact("Deutscher")
        assert len(res) == 1
        e = res[0]
        assert e.morph["adjectival"] is True
        assert e.morph["definite_nom"] == "der Deutsche"
        assert e.morph["plural"] == "Deutschen"
        assert format_display_word(e.word, e.pos, e.morph) == (
            "der Deutsche",
            "der Deutsche.",
        )
        assert format_noun_sub(e.word, e.morph) == "adjectival noun · pl. die Deutschen"


def test_f01_f02_uncountable_and_bare_template_adjectival_nouns(tmp_path: Path) -> None:
    """F01 & F02: Neuter uncountable ('Neues' -> 'das Neue') and bare-template
    adjectival nouns ('Wesentliche' -> 'das Wesentliche') emit clean subtitles."""
    entries = [
        {
            "word": "Neues",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "+.sg"},
                    "expansion": (
                        "Neues n (adjectival, definite nominative das Neue, "
                        "genitive (des) Neuen, no plural)"
                    ),
                }
            ],
            "senses": [
                {
                    "tags": ["adjectival", "neuter", "no-plural"],
                    "glosses": ["nominalization of neues: something new"],
                }
            ],
            "forms": [
                {"form": "das Neue", "tags": ["definite", "nominative"]},
                {"form": "Neuen", "tags": ["genitive"]},
            ],
        },
        {
            "word": "Wesentliche",
            "pos": "noun",
            "etymology_text": "From wesentlich.",
            "head_templates": [
                {
                    "name": "head",
                    "args": {"1": "de", "2": "noun", "g": "n"},
                    "expansion": "Wesentliche n",
                }
            ],
            "senses": [{"tags": ["neuter"], "glosses": ["gist, nitty-gritty"]}],
            "forms": [],
        },
    ]
    with _build_fixture_index(tmp_path, entries) as idx:
        neues = idx.lookup_exact("Neues")[0]
        assert format_display_word(neues.word, neues.pos, neues.morph) == (
            "das Neue",
            "das Neue.",
        )
        assert (
            format_noun_sub(neues.word, neues.morph) == "adjectival noun · uncountable"
        )

        wes = idx.lookup_exact("Wesentliche")[0]
        assert wes.morph.get("adjectival") is True
        assert wes.morph.get("uncountable") is True
        assert format_display_word(wes.word, wes.pos, wes.morph) == (
            "das Wesentliche",
            "das Wesentliche.",
        )
        assert format_noun_sub(wes.word, wes.morph) == "adjectival noun · uncountable"


# ---------------------------------------------------------------------------
# Slice 2: F03, F04, F05 + Guardrails 1 & 2 — Countability & pluralia tantum
# ---------------------------------------------------------------------------


def test_f03_secondary_plural_only_sense_and_weihnachten_keep_plural(
    tmp_path: Path,
) -> None:
    """F03: A single secondary plural-only sense (Apfel) or dual head (Weihnachten)
    must NOT flip a countable noun to pluralia_tantum or erase its plural."""
    entries = [
        {
            "word": "Apfel",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "m,,^"},
                    "expansion": "Apfel m (strong, genitive Apfels, plural Äpfel)",
                }
            ],
            "senses": [
                {"tags": ["masculine", "strong"], "glosses": ["apple (fruit)"]},
                {
                    "tags": [
                        "euphemistic",
                        "masculine",
                        "plural",
                        "plural-only",
                        "strong",
                    ],
                    "glosses": ["breasts"],
                },
            ],
            "forms": [
                {"form": "Apfels", "tags": ["genitive"]},
                {"form": "Äpfel", "tags": ["plural"]},
            ],
        },
        {
            "word": "Weihnachten",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "n,-:s,-"},
                    "expansion": (
                        "Weihnachten n (strong, genitive Weihnachten or Weihnachtens, "
                        "plural Weihnachten)"
                    ),
                },
                {
                    "name": "de-noun",
                    "args": {"1": "p"},
                    "expansion": "Weihnachten pl (plural only)",
                },
            ],
            "senses": [
                {
                    "tags": [
                        "in-plural",
                        "neuter",
                        "often",
                        "plural",
                        "plural-only",
                        "strong",
                    ],
                    "glosses": ["Christmas"],
                }
            ],
            "forms": [
                {"form": "Weihnachten", "tags": ["genitive"]},
                {"form": "Weihnachten", "tags": ["plural"]},
            ],
        },
    ]
    with _build_fixture_index(tmp_path, entries) as idx:
        apfel = idx.lookup_exact("Apfel")[0]
        assert not apfel.morph.get("pluralia_tantum")
        assert apfel.gender == "m"
        assert apfel.morph["plural"] == "Äpfel"
        assert format_noun_sub(apfel.word, apfel.morph) == "pl. die Äpfel"

        weih = idx.lookup_exact("Weihnachten")[0]
        assert not weih.morph.get("pluralia_tantum")
        assert weih.gender == "n"
        assert weih.morph["plural"] == "Weihnachten"
        assert format_display_word(weih.word, weih.pos, weih.morph) == (
            "Weihnachten",
            "Weihnachten.",
        )


def test_f04_secondary_uncountable_keeps_plural_but_guardrail_all_uncountable_preserved(
    tmp_path: Path,
) -> None:
    """F04 & Guardrails 1-2: Partial-sense uncountable (Wort) keeps plural;
    all-senses-uncountable (Stress) and no-plural head (Konsum, Futter) remain uncountable."""
    entries = [
        {
            "word": "Wort",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "n,(e)s,^er:e"},
                    "expansion": "Wort n (strong, genitive Wortes or Worts, plural Wörter or Worte)",
                }
            ],
            "senses": [
                {"tags": ["neuter", "strong"], "glosses": ["word"]},
                {
                    "tags": ["neuter", "strong", "uncountable"],
                    "glosses": ["speech, promise"],
                },
            ],
            "forms": [
                {"form": "Wortes", "tags": ["genitive"]},
                {"form": "Wörter", "tags": ["plural"]},
            ],
        },
        {
            "word": "Stress",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "m"},
                    "expansion": "Stress m (strong, genitive Stresses, plural Stresse)",
                }
            ],
            "senses": [
                {
                    "tags": ["masculine", "strong", "uncountable", "usually"],
                    "glosses": ["stress"],
                },
                {
                    "tags": [
                        "colloquial",
                        "masculine",
                        "strong",
                        "uncountable",
                        "usually",
                    ],
                    "glosses": ["dispute"],
                },
            ],
            "forms": [
                {"form": "Stresses", "tags": ["genitive"]},
                {"form": "Stresse", "tags": ["plural"]},
            ],
        },
        {
            "word": "Konsum",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "m.sg"},
                    "expansion": "Konsum m (strong, genitive Konsums, no plural)",
                }
            ],
            "senses": [
                {
                    "tags": ["masculine", "no-plural", "strong"],
                    "glosses": ["consumption"],
                },
            ],
            "forms": [{"form": "Konsums", "tags": ["genitive"]}],
        },
        {
            "word": "Futter",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "n.sg"},
                    "expansion": "Futter n (strong, genitive Futters, no plural)",
                }
            ],
            "senses": [
                {"tags": ["neuter", "no-plural", "strong"], "glosses": ["animal feed"]},
            ],
            "forms": [{"form": "Futters", "tags": ["genitive"]}],
        },
    ]
    with _build_fixture_index(tmp_path, entries) as idx:
        wort = idx.lookup_exact("Wort")[0]
        assert not wort.morph.get("uncountable")
        assert wort.morph["plural"] == "Wörter"

        for w in ("Stress", "Konsum", "Futter"):
            e = idx.lookup_exact(w)[0]
            assert e.morph.get("uncountable") is True, (
                f"{w} must stay uncountable (guardrail)"
            )
            assert "plural" not in e.morph


def test_f05_true_pluralia_tantum_forced_to_pl_gender(tmp_path: Path) -> None:
    """F05: True plural-only nouns (Daten, Stadtwerke, Karten, Bauarbeiten) must get
    gender='pl', pluralia_tantum=True, display 'die <Word>', and 'pl. only (die <Word>)'."""
    entries = [
        {
            "word": "Daten",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "np"},
                    "expansion": "Daten n pl (plural only)",
                }
            ],
            "senses": [
                {"tags": ["neuter", "plural", "plural-only"], "glosses": ["data"]}
            ],
            "forms": [{"form": "Daten", "tags": ["definite", "nominative", "plural"]}],
        },
        {
            "word": "Stadtwerke",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "head",
                    "args": {"1": "de", "2": "noun", "g": "m", "3": "plural"},
                    "expansion": "Stadtwerke m (plural)",
                }
            ],
            "senses": [
                {
                    "tags": ["masculine", "plural"],
                    "glosses": ["city utility companies"],
                },
            ],
            "forms": [],
        },
        {
            "word": "Bauarbeiten",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "fp"},
                    "expansion": "Bauarbeiten f pl (plural only)",
                }
            ],
            "senses": [
                {
                    "tags": ["feminine", "plural", "plural-only"],
                    "glosses": ["construction works"],
                }
            ],
            "forms": [
                {"form": "Bauarbeiten", "tags": ["definite", "nominative", "plural"]}
            ],
        },
    ]
    with _build_fixture_index(tmp_path, entries) as idx:
        for w in ("Daten", "Stadtwerke", "Bauarbeiten"):
            e = idx.lookup_exact(w)[0]
            assert e.gender == "pl", f"{w} must have gender='pl', got {e.gender!r}"
            assert e.disambiguator == "pl"
            assert e.morph.get("pluralia_tantum") is True
            assert format_display_word(e.word, e.pos, e.morph) == (
                f"die {w}",
                f"die {w}.",
            )
            assert format_noun_sub(e.word, e.morph) == f"pl. only (die {w})"


# ---------------------------------------------------------------------------
# Slice 3: F19, F21, F22 + Guardrail 4 — N-Dekl., rare plurals & orphan adj,
# Teller genitive typo & Logo gender priority
# ---------------------------------------------------------------------------


def test_f19_remove_false_ndekl_on_mixed_strong_keep_ns_guardrail(
    tmp_path: Path,
) -> None:
    """F19 & Guardrail 4: Mixed/strong masculine -s nouns (Autor, Typ, Star, Nerv, Oberst)
    must NOT be marked weak_masc/N-Dekl.; -ns nouns (Name, Glaube, Gedanke, Wille, Funke)
    and pure weak nouns (Mensch) MUST keep weak_masc/N-Dekl."""
    entries = [
        {
            "word": "Autor",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "((<m,s,en>,<m.weak.[rare, proscribed]>))"},
                    "expansion": (
                        "Autor m (mixed or weak, genitive Autors or (rare, proscribed) Autoren, "
                        "plural Autoren)"
                    ),
                }
            ],
            "senses": [{"tags": ["masculine", "mixed", "weak"], "glosses": ["author"]}],
            "forms": [
                {"form": "Autors", "tags": ["genitive"]},
                {"form": "Autoren", "tags": ["genitive", "proscribed", "rare"]},
                {"form": "Autoren", "tags": ["plural"]},
            ],
        },
        {
            "word": "Oberst",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "((<m>,<m.weak>))"},
                    "expansion": (
                        "Oberst m (strong or weak, genitive Obersts or Obersten, "
                        "plural Oberste or Obersten)"
                    ),
                }
            ],
            "senses": [
                {"tags": ["masculine", "strong", "weak"], "glosses": ["colonel"]}
            ],
            "forms": [
                {"form": "Obersts", "tags": ["genitive"]},
                {"form": "Obersten", "tags": ["genitive"]},
                {"form": "Oberste", "tags": ["plural"]},
            ],
        },
        {
            "word": "Name",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "m,ns.weak"},
                    "expansion": "Name m (weak, genitive Namens, plural Namen)",
                }
            ],
            "senses": [{"tags": ["masculine", "weak"], "glosses": ["name"]}],
            "forms": [
                {"form": "Namens", "tags": ["genitive"]},
                {"form": "Namen", "tags": ["plural"]},
            ],
        },
        {
            "word": "Glaube",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "m,ns,+[rare].weak"},
                    "expansion": "Glaube m (weak, genitive Glaubens, plural (rare) Glauben)",
                }
            ],
            "senses": [{"tags": ["masculine", "weak"], "glosses": ["belief, faith"]}],
            "forms": [
                {"form": "Glaubens", "tags": ["genitive"]},
                {"form": "Glauben", "tags": ["plural", "rare"]},
                {
                    "form": "Glauben",
                    "tags": ["definite", "nominative", "plural", "rare"],
                },
            ],
        },
    ]
    with _build_fixture_index(tmp_path, entries) as idx:
        for w in ("Autor", "Oberst"):
            e = idx.lookup_exact(w)[0]
            assert not e.morph.get("weak_masc"), f"{w} must not be weak_masc"
            assert "N-Dekl." not in format_noun_sub(e.word, e.morph)

        name = idx.lookup_exact("Name")[0]
        assert name.morph.get("weak_masc") is True
        assert "N-Dekl." in format_noun_sub(name.word, name.morph)
        assert "gen. des Namens" in format_noun_sub(name.word, name.morph)

        glaube = idx.lookup_exact("Glaube")[0]
        assert glaube.morph.get("weak_masc") is True
        assert glaube.morph.get("uncountable") is True
        sub = format_noun_sub(glaube.word, glaube.morph)
        assert "N-Dekl." in sub
        assert "uncountable" in sub
        assert "gen. des Glaubens" in sub


def test_f21_rare_plural_blocks_pass2_bypass_and_orphan_adj_comparative(
    tmp_path: Path,
) -> None:
    """F21: When all summary plurals are rare/uncommon (Sport, Publikum, Furcht, Hitze),
    suppress Pass-2 declension bypass and mark uncountable. Suppress orphan adj comparatives."""
    entries = [
        {
            "word": "Sport",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "m,s:es,e[rare]"},
                    "expansion": "Sport m (strong, genitive Sports or Sportes, plural (rare) Sporte)",
                }
            ],
            "senses": [{"tags": ["masculine", "strong"], "glosses": ["sport"]}],
            "forms": [
                {"form": "Sports", "tags": ["genitive"]},
                {"form": "Sporte", "tags": ["plural", "rare"]},
                {"form": "Sporte", "tags": ["definite", "nominative", "plural"]},
            ],
        },
        {
            "word": "Furcht",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "f,^e[very rare]:Befürchtungen[by suppletion]"},
                    "expansion": (
                        "Furcht f (genitive Furcht, plural (very rare) Fürchte or "
                        "(by suppletion) Befürchtungen)"
                    ),
                }
            ],
            "senses": [{"tags": ["feminine"], "glosses": ["fear"]}],
            "forms": [
                {"form": "Furcht", "tags": ["genitive"]},
                {"form": "Fürchte", "tags": ["plural", "rare"]},
                {"form": "Befürchtungen", "tags": ["plural", "suppletive"]},
                {"form": "Fürchte", "tags": ["definite", "nominative", "plural"]},
            ],
        },
        {
            "word": "Hitze",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "f,n[rare]"},
                    "expansion": "Hitze f (genitive Hitze, plural (rare) Hitzen)",
                }
            ],
            "senses": [{"tags": ["feminine"], "glosses": ["heat"]}],
            "forms": [
                {"form": "Hitze", "tags": ["genitive"]},
                {"form": "Hitzen", "tags": ["plural", "rare"]},
            ],
        },
        {
            "word": "eigen",
            "pos": "adj",
            "head_templates": [{"name": "de-adj", "args": {}, "expansion": "eigen"}],
            "senses": [{"glosses": ["own"]}],
            "forms": [
                {"form": "eigener", "tags": ["comparative", "rare"]},
                {"form": "eigner", "tags": ["comparative"]},
                {"form": "am eigensten", "tags": ["rare", "superlative"]},
            ],
        },
    ]
    with _build_fixture_index(tmp_path, entries) as idx:
        for w in ("Sport", "Furcht", "Hitze"):
            e = idx.lookup_exact(w)[0]
            assert "plural" not in e.morph, f"{w} must not leak rare/Pass-2 plural"
            assert e.morph.get("uncountable") is True, f"{w} must be marked uncountable"

        eigen = idx.lookup_exact("eigen")[0]
        assert "comparative" not in eigen.morph
        assert format_adj_sub(eigen.word, eigen.morph) == ""
        assert format_adj_sub("eigen", {"comparative": "eigner"}) == ""


def test_f22_teller_genitive_typo_and_logo_gender_priority(tmp_path: Path) -> None:
    """F22: Reject 'Tellern' genitive typo on non-weak -er noun Teller (keeping weak Bauer/Bayer),
    and select Bundesdeutsch neuter gender 'n' for Logo ('das Logo')."""
    entries = [
        {
            "word": "Teller",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "m,n"},
                    "expansion": "Teller m (strong, genitive Tellern, plural Teller)",
                },
                {
                    "name": "de-noun",
                    "args": {"1": "n"},
                    "expansion": "Teller n (strong, genitive Tellers, plural Teller)",
                },
            ],
            "senses": [{"tags": ["strong"], "glosses": ["plate, dish"]}],
            "forms": [
                {"form": "Tellern", "tags": ["genitive"]},
                {"form": "Teller", "tags": ["plural"]},
                {"form": "Tellers", "tags": ["genitive"]},
            ],
        },
        {
            "word": "Bayer",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "m,n.weak"},
                    "expansion": "Bayer m (weak, genitive Bayern, plural Bayern)",
                }
            ],
            "senses": [{"tags": ["masculine", "weak"], "glosses": ["Bavarian"]}],
            "forms": [
                {"form": "Bayern", "tags": ["genitive"]},
                {"form": "Bayern", "tags": ["plural"]},
            ],
        },
        {
            "word": "Logo",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "m:n,s,s"},
                    "expansion": "Logo m or n (strong, genitive Logos, plural Logos)",
                }
            ],
            "senses": [
                {"tags": ["masculine", "neuter", "strong"], "glosses": ["logo"]}
            ],
            "forms": [
                {"form": "Logos", "tags": ["genitive"]},
                {"form": "Logos", "tags": ["plural"]},
            ],
        },
    ]
    with _build_fixture_index(tmp_path, entries) as idx:
        teller = idx.lookup_exact("Teller")[0]
        assert teller.gender == "m"
        assert teller.morph["genitive"] == "Tellers"
        assert "Tellern" not in format_noun_sub(teller.word, teller.morph)

        bayer = idx.lookup_exact("Bayer")[0]
        assert bayer.morph["genitive"] == "Bayern"
        assert bayer.morph.get("weak_masc") is True

        logo = idx.lookup_exact("Logo")[0]
        assert logo.gender == "n"
        assert format_display_word(logo.word, logo.pos, logo.morph) == (
            "das Logo",
            "das Logo.",
        )


# ---------------------------------------------------------------------------
# Slice 4: F06, F07, F08, F20, F24(a-d,f) + Guardrail 3 — Kaikki filtering,
# tag sanitization, form_of dedup, glosses, raw_tags, head templates, alle
# ---------------------------------------------------------------------------


def test_f06_headword_tag_leak_sanitization_and_paren_before_gender(
    tmp_path: Path,
) -> None:
    """F06: Headword-qualifier and multi-head-template tag leakage must not drop
    März, Herz, Meter, das Gehalt, E-Mail, Joghurt, Bund, Butter, Taxi, Viertel."""
    entries = [
        {
            "word": "März",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "m,-[predominant]:es[less common]"},
                    "expansion": (
                        "März m (strong, genitive (predominant) März or "
                        "(less common) Märzes, plural Märze)"
                    ),
                },
                {
                    "name": "de-noun",
                    "args": {"1": "m.weak"},
                    "expansion": "März m (weak, genitive Märzen, plural Märzen)",
                },
            ],
            "senses": [
                {
                    "tags": ["masculine", "obsolete", "strong", "weak"],
                    "raw_glosses": [
                        "March (the third month of the Gregorian calendar)"
                    ],
                    "glosses": ["March (the third month of the Gregorian calendar)"],
                }
            ],
            "forms": [
                {"form": "März", "tags": ["genitive"]},
                {"form": "Märze", "tags": ["plural"]},
            ],
        },
        {
            "word": "Herz",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "n,ens:es[very rare].weak"},
                    "expansion": (
                        "Herz n (weak, genitive Herzens or (very rare) Herzes, plural Herzen)"
                    ),
                }
            ],
            "senses": [
                {
                    "tags": ["also", "neuter", "rare"],
                    "raw_glosses": ["heart"],
                    "glosses": ["heart"],
                },
                {
                    "tags": ["also", "neuter", "rare"],
                    "raw_glosses": ["(card games) hearts"],
                    "glosses": ["hearts"],
                },
            ],
            "forms": [
                {"form": "Herzens", "tags": ["genitive"]},
                {"form": "Herzen", "tags": ["plural"]},
            ],
        },
        {
            "word": "Meter",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "m:n[dated]"},
                    "expansion": (
                        "Meter m or (dated, formerly in technical usage) n "
                        "(strong, genitive Meters, plural Meter)"
                    ),
                }
            ],
            "senses": [
                {
                    "tags": ["dated", "masculine", "neuter", "strong"],
                    "raw_glosses": ["meter (unit of length)"],
                    "glosses": ["meter (unit of length)"],
                }
            ],
            "forms": [
                {"form": "Meters", "tags": ["genitive"]},
                {"form": "Meter", "tags": ["plural"]},
            ],
        },
        {
            "word": "Gehalt",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "n:m[now only Austrian],s:es,^er"},
                    "expansion": (
                        "Gehalt n or (now only Austrian) m "
                        "(strong, genitive Gehalts or Gehaltes, plural Gehälter)"
                    ),
                }
            ],
            "senses": [
                {
                    "tags": ["Austrian", "masculine", "neuter", "strong"],
                    "raw_glosses": ["salary"],
                    "glosses": ["salary"],
                },
                {
                    "tags": ["Austrian", "archaic", "masculine", "neuter", "strong"],
                    "raw_glosses": ["(archaic outside compounds) pension, annuity"],
                    "glosses": ["pension, annuity"],
                },
            ],
            "forms": [
                {"form": "Gehalts", "tags": ["genitive"]},
                {"form": "Gehälter", "tags": ["plural"]},
            ],
        },
        {
            "word": "E-Mail",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "f[predominantly],s"},
                    "expansion": "E-Mail (predominantly) f (genitive E-Mail, plural E-Mails)",
                },
                {
                    "name": "de-noun",
                    "args": {
                        "1": "n[alternatively in southern Germany, Austria and Switzerland]"
                    },
                    "expansion": (
                        "E-Mail (alternatively in southern Germany, Austria and Switzerland) n "
                        "(strong, genitive E-Mails, plural E-Mails)"
                    ),
                },
            ],
            "senses": [
                {
                    "tags": [
                        "Austria",
                        "Southern-Germany",
                        "Switzerland",
                        "feminine",
                        "neuter",
                        "regional",
                        "strong",
                    ],
                    "raw_glosses": ["e-mail (system; letter)"],
                    "glosses": ["e-mail (system; letter)"],
                }
            ],
            "forms": [
                {"form": "E-Mail", "tags": ["genitive"]},
                {"form": "E-Mails", "tags": ["plural"]},
            ],
        },
        {
            "word": "Bund",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "n[Germany, Switzerland]:m[Austria],es:s"},
                    "expansion": (
                        "Bund (Germany, Switzerland) n or (Austria) m "
                        "(strong, genitive Bundes or Bunds, plural Bunde)"
                    ),
                }
            ],
            "senses": [
                {
                    "tags": [
                        "Austria",
                        "Germany",
                        "Switzerland",
                        "masculine",
                        "neuter",
                        "strong",
                    ],
                    "raw_glosses": ["bunch"],
                    "glosses": ["bunch"],
                }
            ],
            "forms": [
                {"form": "Bundes", "tags": ["genitive"]},
                {"form": "Bunde", "tags": ["plural"]},
            ],
        },
    ]
    with _build_fixture_index(tmp_path, entries) as idx:
        for w, expected_g in [
            ("März", "m"),
            ("Herz", "n"),
            ("Meter", "m"),
            ("Gehalt", "n"),
            ("E-Mail", "f"),
            ("Bund", "n"),
        ]:
            e = idx.lookup_exact(w)[0]
            assert e.gender == expected_g, (
                f"{w}: expected gender {expected_g}, got {e.gender}"
            )
            assert e.is_archaic is False, f"{w} must not be marked archaic"
            assert e.has_clean_bundesdeutsch_sense is True, (
                f"{w} must have clean Bundesdeutsch sense"
            )
            assert not (
                set(e.all_sense_tags)
                & {"obsolete", "dated", "rare", "Austrian", "Austria", "Switzerland"}
            )
            assert idx.is_modern_standalone_word(w) is True


def test_f07_germany_plus_regional_retained_subregional_only_rejected(
    tmp_path: Path,
) -> None:
    """F07: Entries tagged 'Germany' alongside 'Austria'/'Switzerland' (Bundesliga, klingeln,
    Metzger) are retained; sub-regional-only ('Eastern', 'Germany') entries are rejected."""
    entries = [
        {
            "word": "Bundesliga",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "f,Bundesligen"},
                    "expansion": "Bundesliga f (genitive Bundesliga, plural Bundesligen)",
                }
            ],
            "senses": [
                {
                    "tags": ["Austria", "Germany", "feminine"],
                    "raw_glosses": ["(sports, Germany, Austria) national league"],
                    "glosses": ["national league"],
                }
            ],
            "forms": [{"form": "Bundesligen", "tags": ["plural"]}],
        },
        {
            "word": "klingeln",
            "pos": "verb",
            "head_templates": [
                {
                    "name": "de-verb",
                    "args": {},
                    "expansion": "klingeln (weak, third-person singular present klingelt, past tense klingelte, past participle geklingelt, auxiliary haben)",
                }
            ],
            "senses": [
                {
                    "tags": ["Germany", "Switzerland", "especially", "weak"],
                    "raw_glosses": ["(especially Germany, Switzerland) to ring"],
                    "glosses": ["to ring"],
                }
            ],
            "forms": [],
        },
        {
            "word": "Konsum",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "m,,s"},
                    "expansion": "Konsum m (strong, genitive Konsums, plural Konsums)",
                }
            ],
            "senses": [
                {
                    "tags": ["Eastern", "Germany", "masculine", "strong"],
                    "raw_glosses": ["(Eastern Germany) convenience store"],
                    "glosses": ["convenience store"],
                }
            ],
            "forms": [{"form": "Konsums", "tags": ["plural"]}],
        },
    ]
    with _build_fixture_index(tmp_path, entries) as idx:
        for w in ("Bundesliga", "klingeln"):
            e = idx.lookup_exact(w)[0]
            assert e.has_clean_bundesdeutsch_sense is True
            assert not (set(e.all_sense_tags) & {"Austria", "Switzerland"})

        konsum_gdr = idx.lookup_exact("Konsum")[0]
        assert konsum_gdr.has_clean_bundesdeutsch_sense is False


def test_f08_per_sense_cleanliness_catches_intersection_leaks_preserves_regime(
    tmp_path: Path,
) -> None:
    """F08 & Guardrail 3: Per-sense predicate rejects multi-sense all-bad entries
    (ausser, heuer, Spital, Weib) and pronunciation-spelling (ma), while preserving
    neutral news headword das Regime."""
    entries = [
        {
            "word": "ausser",
            "pos": "prep",
            "head_templates": [
                {
                    "name": "head",
                    "args": {"1": "de", "2": "preposition"},
                    "expansion": "ausser",
                }
            ],
            "senses": [
                {
                    "tags": ["alt-of", "obsolete"],
                    "raw_glosses": ["obsolete spelling of außer"],
                    "glosses": ["obsolete spelling of außer"],
                },
                {
                    "tags": ["Liechtenstein", "Switzerland", "alt-of", "standard"],
                    "raw_glosses": [
                        "Switzerland and Liechtenstein standard spelling of außer"
                    ],
                    "glosses": [
                        "Switzerland and Liechtenstein standard spelling of außer"
                    ],
                },
            ],
        },
        {
            "word": "heuer",
            "pos": "adv",
            "head_templates": [{"name": "de-adv", "args": {}, "expansion": "heuer"}],
            "senses": [
                {
                    "tags": ["Austria", "Bavaria"],
                    "raw_glosses": ["(Austria, Bavaria) this year"],
                    "glosses": ["this year"],
                },
                {
                    "tags": ["uncommon"],
                    "raw_glosses": ["(uncommon) nowadays"],
                    "glosses": ["nowadays"],
                },
            ],
        },
        {
            "word": "Weib",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "n"},
                    "expansion": "Weib n (strong, genitive Weibs, plural Weiber)",
                }
            ],
            "senses": [
                {
                    "tags": ["derogatory", "neuter", "often", "strong"],
                    "raw_glosses": ["(now often derogatory) woman, broad"],
                    "glosses": ["woman, broad"],
                },
                {
                    "tags": ["archaic", "neuter", "strong"],
                    "raw_glosses": ["(now archaic) woman, wife"],
                    "glosses": ["woman, wife"],
                },
            ],
        },
        {
            "word": "ma",
            "pos": "adv",
            "head_templates": [
                {"name": "head", "args": {"1": "de", "2": "adverbs"}, "expansion": "ma"}
            ],
            "senses": [
                {
                    "tags": ["alt-of", "colloquial", "pronunciation-spelling"],
                    "raw_glosses": ["(colloquial) pronunciation spelling of mal"],
                    "glosses": ["pronunciation spelling of mal"],
                },
            ],
        },
        {
            "word": "Regime",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "n,,-:s[less common]"},
                    "expansion": "Regime n (strong, genitive Regimes, plural Regime or (less common) Regimes)",
                }
            ],
            "senses": [
                {
                    "tags": ["derogatory", "neuter", "strong", "usually"],
                    "raw_glosses": ["(usually derogatory) regime (government)"],
                    "glosses": ["regime (government)"],
                },
                {
                    "tags": ["neuter", "obsolete", "strong"],
                    "raw_glosses": ["(obsolete) system, regimen"],
                    "glosses": ["system, regimen"],
                },
            ],
            "forms": [
                {"form": "Regimes", "tags": ["genitive"]},
                {"form": "Regime", "tags": ["plural"]},
            ],
        },
    ]
    with _build_fixture_index(tmp_path, entries) as idx:
        for bad in ("ausser", "heuer", "Weib", "ma"):
            e = idx.lookup_exact(bad)[0]
            assert e.has_clean_bundesdeutsch_sense is False, (
                f"{bad} must fail per-sense cleanliness"
            )
            assert idx.is_modern_standalone_word(bad) is False

        regime = idx.lookup_exact("Regime")[0]
        assert regime.has_clean_bundesdeutsch_sense is True
        assert idx.is_modern_standalone_word("Regime") is True


def test_f20_form_of_aggregates_all_senses_preserving_modern_plurals(
    tmp_path: Path,
) -> None:
    """F20: Modern plural form_of mappings (Wege -> Weg, Sterne -> Stern) must survive
    when an archaic/rare dative singular sense appears first."""
    entries = [
        {
            "word": "Weg",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "m"},
                    "expansion": "Weg m (strong, genitive Weges, plural Wege)",
                }
            ],
            "senses": [{"tags": ["masculine", "strong"], "glosses": ["way, path"]}],
        },
        {
            "word": "Wege",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "head",
                    "args": {"1": "de", "2": "noun form"},
                    "expansion": "Wege",
                }
            ],
            "senses": [
                {
                    "tags": ["dative", "form-of", "rare", "singular"],
                    "glosses": ["(rare) dative singular of Weg"],
                    "form_of": [{"word": "Weg"}],
                },
                {
                    "tags": ["form-of", "nominative", "plural"],
                    "glosses": ["nominative plural of Weg"],
                    "form_of": [{"word": "Weg"}],
                },
                {
                    "tags": ["accusative", "form-of", "plural"],
                    "glosses": ["accusative plural of Weg"],
                    "form_of": [{"word": "Weg"}],
                },
            ],
        },
        {
            "word": "Stern",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "m"},
                    "expansion": "Stern m (strong, genitive Sterns, plural Sterne)",
                }
            ],
            "senses": [{"tags": ["masculine", "strong"], "glosses": ["star"]}],
        },
        {
            "word": "Sterne",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "head",
                    "args": {"1": "de", "2": "noun form"},
                    "expansion": "Sterne",
                }
            ],
            "senses": [
                {
                    "tags": ["archaic", "dative", "form-of", "singular"],
                    "glosses": ["(archaic) dative singular of Stern"],
                    "form_of": [{"word": "Stern"}],
                },
                {
                    "tags": ["form-of", "nominative", "plural"],
                    "glosses": ["nominative plural of Stern"],
                    "form_of": [{"word": "Stern"}],
                },
            ],
        },
    ]
    with _build_fixture_index(tmp_path, entries) as idx:
        wege = idx.resolve_form_of_exact("Wege", skip_archaic=True)
        assert len(wege) == 1
        assert wege[0].lemma == "Weg"
        assert wege[0].is_archaic_or_dialectal is False
        assert "plural" in wege[0].tags

        sterne = idx.resolve_form_of_exact("Sterne", skip_archaic=True)
        assert len(sterne) == 1
        assert sterne[0].lemma == "Stern"
        assert idx.resolve_form_of("Sterne") == ["Stern"]


def test_f24_case_sensitive_standalone_glosses_raw_tags_templates_and_alle(
    tmp_path: Path,
) -> None:
    """F24(a,b,c,d,f): Exact-case is_modern_standalone_word; strip slang/uncommon glosses &
    ellipsis meta-gloss; read raw_tags; support de-prop/de-adjective; retain alle (det/pron)."""
    entries = [
        {
            "word": "Haus",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "n"},
                    "expansion": "Haus n (strong, genitive Hauses, plural Häuser)",
                }
            ],
            "senses": [{"tags": ["neuter", "strong"], "glosses": ["house"]}],
        },
        {
            "word": "drauf",
            "pos": "adv",
            "head_templates": [{"name": "de-adv", "args": {}, "expansion": "drauf"}],
            "senses": [
                {
                    "tags": ["alt-of", "alternative", "informal"],
                    "glosses": ["alternative form of darauf"],
                },
                {"tags": ["slang"], "glosses": ["high"]},
            ],
        },
        {
            "word": "erfassen",
            "pos": "verb",
            "head_templates": [
                {
                    "name": "de-verb",
                    "args": {},
                    "expansion": "erfassen (weak, third-person singular present erfasst, past tense erfasste, past participle erfasst, auxiliary haben)",
                }
            ],
            "senses": [
                {
                    "tags": ["formal", "transitive", "uncommon", "weak"],
                    "glosses": ["to grasp, to grip"],
                },
                {
                    "tags": ["transitive", "weak"],
                    "glosses": ["to realize, to comprehend"],
                },
                {
                    "tags": ["abbreviation", "ellipsis"],
                    "glosses": ["ellipsis of Daten erfassen"],
                },
            ],
        },
        {
            "word": "Jänner",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "m"},
                    "expansion": "Jänner m (strong, genitive Jänners, plural Jänner)",
                }
            ],
            "senses": [
                {
                    "tags": ["masculine", "strong"],
                    "raw_tags": ["Austria"],
                    "glosses": ["January"],
                }
            ],
        },
        {
            "word": "bunt",
            "pos": "adj",
            "head_templates": [
                {"name": "de-adjective", "args": {}, "expansion": "bunt"}
            ],
            "senses": [{"tags": ["form-of"], "glosses": ["colorful"]}],
        },
        {
            "word": "Alpen",
            "pos": "name",
            "head_templates": [
                {"name": "de-prop", "args": {}, "expansion": "Alpen pl"}
            ],
            "senses": [{"tags": ["form-of"], "glosses": ["Alps"]}],
        },
        {
            "word": "all",
            "pos": "det",
            "head_templates": [
                {
                    "name": "head",
                    "args": {"1": "de", "2": "determiner"},
                    "expansion": "all",
                }
            ],
            "senses": [{"glosses": ["all"]}],
        },
        {
            "word": "alle",
            "pos": "det",
            "head_templates": [
                {
                    "name": "head",
                    "args": {"1": "de", "2": "determiner form"},
                    "expansion": "alle",
                }
            ],
            "senses": [
                {
                    "tags": ["form-of", "plural"],
                    "glosses": ["inflection of all:"],
                    "form_of": [{"word": "all"}],
                }
            ],
        },
        {
            "word": "alle",
            "pos": "pron",
            "head_templates": [
                {
                    "name": "head",
                    "args": {"1": "de", "2": "pronoun form"},
                    "expansion": "alle",
                }
            ],
            "senses": [
                {
                    "tags": ["form-of", "plural"],
                    "glosses": ["inflection of all:"],
                    "form_of": [{"word": "all"}],
                }
            ],
        },
    ]
    with _build_fixture_index(tmp_path, entries) as idx:
        # F24(a): Exact case only
        assert idx.is_modern_standalone_word("Haus") is True
        assert idx.is_modern_standalone_word("haus") is False

        # F24(b): Strip slang/uncommon/ellipsis behind clean glosses
        drauf = idx.lookup_exact("drauf")[0]
        assert drauf.glosses == ["alternative form of darauf"]
        erfassen = idx.lookup_exact("erfassen")[0]
        assert erfassen.glosses == ["to realize, to comprehend"]

        # F24(c): raw_tags normalized into sense cleanliness
        jaenner = idx.lookup_exact("Jänner")[0]
        assert jaenner.has_clean_bundesdeutsch_sense is False
        assert "Austria" in jaenner.all_sense_tags

        # F24(d): de-adjective & de-prop recognized as lemma templates
        assert len(idx.lookup_exact("bunt")) == 1
        assert len(idx.lookup_exact("Alpen")) == 1

        # F24(f): alle (det/pron) retained as non-inflection-only AND still in form_of
        alle_entries = idx.lookup_exact("alle")
        assert {e.pos for e in alle_entries} == {"det", "pron"}
        assert idx.resolve_form_of("alle") == ["all"]


# ---------------------------------------------------------------------------
# Slice 5: F09, F10, F11, F12, F13, F14, F23 — Verb preterite, 2sg sibilant,
# -ern/-eln 1sg, 6-row weak completion, reflexive verbs, dual auxiliaries
# ---------------------------------------------------------------------------


def test_f09_verb_preterite_prefers_headword_then_3s_then_1s(tmp_path: Path) -> None:
    """F09: Authoritative de-verb headword preterite (stimmte ab, quoll) beats
    corrupt/mismatched table rows; 3sg beats 1sg when headword is absent."""
    entries = [
        {
            "word": "abstimmen",
            "pos": "verb",
            "head_templates": [
                {
                    "name": "de-verb",
                    "args": {"1": "ab.stimmen"},
                    "expansion": (
                        "abstimmen (weak, third-person singular present stimmt ab, "
                        "past tense stimmte ab, past participle abgestimmt, auxiliary haben)"
                    ),
                }
            ],
            "senses": [{"tags": ["intransitive", "weak"], "glosses": ["to vote"]}],
            "forms": [
                {"form": "stimmte ab", "tags": ["past"]},
                {"form": "abgestimmt", "tags": ["participle", "past"]},
                {"form": "haben", "tags": ["auxiliary"]},
                {
                    "form": "stimme ab",
                    "tags": ["first-person", "indicative", "preterite", "singular"],
                },
            ],
        },
        {
            "word": "begeben",
            "pos": "verb",
            "head_templates": [
                {
                    "name": "de-verb",
                    "args": {},
                    "expansion": "begeben (strong, auxiliary haben)",
                }
            ],
            "senses": [{"tags": ["strong"], "glosses": ["to proceed"]}],
            "forms": [
                {
                    "form": "begab mich",
                    "tags": ["first-person", "indicative", "preterite", "singular"],
                },
                {
                    "form": "begab sich",
                    "tags": ["third-person", "indicative", "preterite", "singular"],
                },
            ],
        },
    ]
    with _build_fixture_index(tmp_path, entries) as idx:
        abst = idx.lookup_exact("abstimmen")[0]
        assert abst.morph["preterite"] == "stimmte ab"
        assert abst.separable is True
        assert abst.disambiguator == "sep"

        beg = idx.lookup_exact("begeben")[0]
        assert beg.morph["preterite"] == "begab sich"


def test_f10_f11_f12_verb_sibilant_2sg_ern_eln_1sg_and_weak_table_completion(
    tmp_path: Path,
) -> None:
    """F10: verstoßen -> du verstößt (never verstößtst).
    F11: -ern prefers uncontracted -ere (ändern -> ändere, herausfordern -> fordere heraus);
    -eln preserves standard -le (handeln -> handle).
    F12: Regular weak verb missing table (jungen) gets full 6/6 present rows."""
    entries = [
        {
            "word": "verstoßen",
            "pos": "verb",
            "head_templates": [
                {
                    "name": "de-verb",
                    "args": {},
                    "expansion": (
                        "verstoßen (class 7 strong, third-person singular present verstößt, "
                        "past tense verstieß, past participle verstoßen, auxiliary haben)"
                    ),
                }
            ],
            "senses": [
                {
                    "tags": ["class-7", "intransitive", "strong"],
                    "glosses": ["to violate"],
                }
            ],
            "forms": [
                {"form": "verstößt", "tags": ["present", "singular", "third-person"]},
                {"form": "verstieß", "tags": ["past"]},
                {"form": "verstoßen", "tags": ["participle", "past"]},
                {"form": "haben", "tags": ["auxiliary"]},
                {
                    "form": "verstoße",
                    "tags": ["first-person", "indicative", "present", "singular"],
                },
                {
                    "form": "verstößtst",
                    "tags": ["indicative", "present", "second-person", "singular"],
                },
                {
                    "form": "verstoßt",
                    "tags": ["indicative", "present", "second-person", "singular"],
                },
                {
                    "form": "verstößt",
                    "tags": ["indicative", "present", "singular", "third-person"],
                },
                {
                    "form": "verstoßen",
                    "tags": ["first-person", "indicative", "plural", "present"],
                },
                {
                    "form": "verstoßt",
                    "tags": ["indicative", "plural", "present", "second-person"],
                },
                {
                    "form": "verstoßen",
                    "tags": ["indicative", "plural", "present", "third-person"],
                },
            ],
        },
        {
            "word": "ändern",
            "pos": "verb",
            "head_templates": [
                {
                    "name": "de-verb",
                    "args": {},
                    "expansion": "ändern (weak, auxiliary haben)",
                }
            ],
            "senses": [{"tags": ["transitive", "weak"], "glosses": ["to change"]}],
            "forms": [
                {
                    "form": "ändre",
                    "tags": ["first-person", "indicative", "present", "singular"],
                },
                {
                    "form": "ändere",
                    "tags": ["first-person", "indicative", "present", "singular"],
                },
                {
                    "form": "änderst",
                    "tags": ["second-person", "indicative", "present", "singular"],
                },
                {
                    "form": "ändert",
                    "tags": ["third-person", "indicative", "present", "singular"],
                },
            ],
        },
        {
            "word": "herausfordern",
            "pos": "verb",
            "head_templates": [
                {
                    "name": "de-verb",
                    "args": {"1": "heraus.fordern"},
                    "expansion": "herausfordern (weak, auxiliary haben)",
                }
            ],
            "senses": [{"tags": ["transitive", "weak"], "glosses": ["to challenge"]}],
            "forms": [
                {
                    "form": "fordre heraus",
                    "tags": ["first-person", "indicative", "present", "singular"],
                },
                {
                    "form": "fordere heraus",
                    "tags": ["first-person", "indicative", "present", "singular"],
                },
            ],
        },
        {
            "word": "handeln",
            "pos": "verb",
            "head_templates": [
                {
                    "name": "de-verb",
                    "args": {},
                    "expansion": "handeln (weak, auxiliary haben)",
                }
            ],
            "senses": [{"tags": ["intransitive", "weak"], "glosses": ["to act"]}],
            "forms": [
                {
                    "form": "handle",
                    "tags": ["first-person", "indicative", "present", "singular"],
                },
                {
                    "form": "handele",
                    "tags": ["first-person", "indicative", "present", "singular"],
                },
            ],
        },
        {
            "word": "jungen",
            "pos": "verb",
            "head_templates": [
                {
                    "name": "de-verb",
                    "args": {},
                    "expansion": (
                        "jungen (weak, third-person singular present jungt, "
                        "past tense jungte, past participle gejungt, auxiliary haben)"
                    ),
                }
            ],
            "senses": [
                {
                    "tags": ["intransitive", "weak"],
                    "glosses": ["to give birth (animals)"],
                }
            ],
            "forms": [
                {"form": "jungt", "tags": ["present", "singular", "third-person"]},
                {"form": "jungte", "tags": ["past"]},
                {"form": "gejungt", "tags": ["participle", "past"]},
                {"form": "haben", "tags": ["auxiliary"]},
            ],
        },
    ]
    with _build_fixture_index(tmp_path, entries) as idx:
        verst = idx.lookup_exact("verstoßen")[0]
        assert verst.morph["present"]["du"] == "verstößt"

        aend = idx.lookup_exact("ändern")[0]
        assert aend.morph["present"]["ich"] == "ändere"

        hf = idx.lookup_exact("herausfordern")[0]
        assert hf.morph["present"]["ich"] == "fordere heraus"

        hand = idx.lookup_exact("handeln")[0]
        assert hand.morph["present"]["ich"] == "handle"

        jung = idx.lookup_exact("jungen")[0]
        assert jung.morph["present"] == {
            "ich": "junge",
            "du": "jungst",
            "er": "jungt",
            "wir": "jungen",
            "ihr": "jungt",
            "sie": "jungen",
        }
        table_html = render_verb_table_html(jung.word, jung.morph)
        assert table_html.count("<tr>") == 6


def test_f13_f14_optional_vs_true_reflexive_and_reflexive_table_pronouns(
    tmp_path: Path,
) -> None:
    """F13: Optionally reflexive verbs (überlegen, waschen) are NOT marked reflexive.
    F14: True reflexive verbs (erholen, auswirken, einbilden) render acc/dat reflexive
    pronouns in present, Prät, and Perf (before detached separable prefixes)."""
    entries = [
        {
            "word": "überlegen",
            "pos": "verb",
            "head_templates": [
                {
                    "name": "de-verb",
                    "args": {},
                    "expansion": "überlegen (weak, auxiliary haben)",
                }
            ],
            "senses": [
                {
                    "tags": ["dative", "reflexive", "transitive", "weak"],
                    "glosses": ["to consider"],
                }
            ],
            "forms": [],
        },
        {
            "word": "waschen",
            "pos": "verb",
            "head_templates": [
                {
                    "name": "de-verb",
                    "args": {},
                    "expansion": "waschen (class 6 strong, auxiliary haben)",
                }
            ],
            "senses": [
                {
                    "tags": [
                        "ditransitive",
                        "intransitive",
                        "reflexive",
                        "strong",
                        "transitive",
                    ],
                    "glosses": ["to wash"],
                }
            ],
            "forms": [],
        },
        {
            "word": "auswirken",
            "pos": "verb",
            "head_templates": [
                {
                    "name": "de-verb",
                    "args": {"1": "aus.wirken"},
                    "expansion": (
                        "auswirken (weak, third-person singular present wirkt aus, "
                        "past tense wirkte aus, past participle ausgewirkt, auxiliary haben)"
                    ),
                }
            ],
            "senses": [
                {
                    "tags": ["archaic", "transitive", "weak"],
                    "glosses": ["(archaic) to finish"],
                },
                {"tags": ["reflexive", "weak"], "glosses": ["to have an effect"]},
            ],
            "forms": [
                {
                    "form": "wirke aus",
                    "tags": ["first-person", "indicative", "present", "singular"],
                },
                {
                    "form": "wirkst aus",
                    "tags": ["second-person", "indicative", "present", "singular"],
                },
                {
                    "form": "wirkt aus",
                    "tags": ["third-person", "indicative", "present", "singular"],
                },
                {
                    "form": "wirken aus",
                    "tags": ["first-person", "indicative", "plural", "present"],
                },
                {
                    "form": "wirkt aus",
                    "tags": ["second-person", "indicative", "plural", "present"],
                },
                {
                    "form": "wirken aus",
                    "tags": ["third-person", "indicative", "plural", "present"],
                },
                {"form": "wirkte aus", "tags": ["past"]},
                {"form": "ausgewirkt", "tags": ["participle", "past"]},
                {"form": "haben", "tags": ["auxiliary"]},
            ],
        },
        {
            "word": "einbilden",
            "pos": "verb",
            "head_templates": [
                {
                    "name": "de-verb",
                    "args": {"1": "ein.bilden"},
                    "expansion": (
                        "einbilden (weak, third-person singular present bildet ein, "
                        "past tense bildete ein, past participle eingebildet, auxiliary haben)"
                    ),
                }
            ],
            "senses": [
                {"tags": ["dative", "reflexive", "weak"], "glosses": ["to imagine"]}
            ],
            "forms": [
                {
                    "form": "bilde ein",
                    "tags": ["first-person", "indicative", "present", "singular"],
                },
                {
                    "form": "bildest ein",
                    "tags": ["second-person", "indicative", "present", "singular"],
                },
                {
                    "form": "bildet ein",
                    "tags": ["third-person", "indicative", "present", "singular"],
                },
                {
                    "form": "bilden ein",
                    "tags": ["first-person", "indicative", "plural", "present"],
                },
                {
                    "form": "bildet ein",
                    "tags": ["second-person", "indicative", "plural", "present"],
                },
                {
                    "form": "bilden ein",
                    "tags": ["third-person", "indicative", "plural", "present"],
                },
                {"form": "bildete ein", "tags": ["past"]},
                {"form": "eingebildet", "tags": ["participle", "past"]},
                {"form": "haben", "tags": ["auxiliary"]},
            ],
        },
    ]
    with _build_fixture_index(tmp_path, entries) as idx:
        for w in ("überlegen", "waschen"):
            e = idx.lookup_exact(w)[0]
            assert not e.morph.get("reflexive"), f"{w} must not be forced reflexive"
            assert format_display_word(e.word, e.pos, e.morph) == (w, f"{w}.")

        ausw = idx.lookup_exact("auswirken")[0]
        assert ausw.morph["reflexive"] is True
        assert ausw.morph["reflexive_case"] == "acc"
        assert format_display_word(ausw.word, ausw.pos, ausw.morph) == (
            "sich auswirken",
            "sich auswirken.",
        )
        html_ausw = render_verb_table_html(ausw.word, ausw.morph)
        assert "wirke mich aus" in html_ausw
        assert "wirkst dich aus" in html_ausw
        assert "wirkt sich aus" in html_ausw
        assert "wirken uns aus" in html_ausw
        assert "wirkt euch aus" in html_ausw
        assert "Prät: wirkte sich aus" in html_ausw
        assert "Perf: hat sich ausgewirkt" in html_ausw

        einb = idx.lookup_exact("einbilden")[0]
        assert einb.morph["reflexive"] is True
        assert einb.morph["reflexive_case"] == "dat"
        html_einb = render_verb_table_html(einb.word, einb.morph)
        assert "bilde mir ein" in html_einb
        assert "bildest dir ein" in html_einb
        assert "bildet sich ein" in html_einb
        assert "Prät: bildete sich ein" in html_einb
        assert "Perf: hat sich eingebildet" in html_einb


def test_f23_dual_auxiliaries_and_strong_weak_verb_class(tmp_path: Path) -> None:
    """F23: Rare/regional auxiliaries not re-added by table rows (spazieren -> sein);
    Bundesdeutsch posture (stehen -> haben) and motion (aufstehen, fliehen, rennen -> sein);
    distinct strong vs weak verb_class metadata on hängen/abhängen."""
    entries = [
        {
            "word": "spazieren",
            "pos": "verb",
            "head_templates": [
                {
                    "name": "de-verb",
                    "args": {"1": "<sein,haben[rare]>"},
                    "expansion": (
                        "spazieren (weak, third-person singular present spaziert, "
                        "past tense spazierte, past participle spaziert, "
                        "auxiliary sein or (rare) haben)"
                    ),
                }
            ],
            "senses": [{"tags": ["weak"], "glosses": ["to take a walk"]}],
            "forms": [
                {"form": "sein", "tags": ["auxiliary"]},
                {"form": "haben", "tags": ["auxiliary", "rare"]},
                {"form": "sein", "tags": ["auxiliary"]},
                {"form": "haben", "tags": ["auxiliary"]},
                {"form": "spaziert", "tags": ["participle", "past"]},
            ],
        },
        {
            "word": "stehen",
            "pos": "verb",
            "head_templates": [
                {
                    "name": "de-verb",
                    "args": {},
                    "expansion": "stehen (irregular strong, past tense stand, past participle gestanden, auxiliary haben or sein)",
                }
            ],
            "senses": [{"tags": ["intransitive", "strong"], "glosses": ["to stand"]}],
            "forms": [
                {"form": "haben", "tags": ["auxiliary"]},
                {"form": "sein", "tags": ["auxiliary"]},
                {"form": "gestanden", "tags": ["participle", "past"]},
            ],
        },
        {
            "word": "aufstehen",
            "pos": "verb",
            "head_templates": [
                {
                    "name": "de-verb",
                    "args": {"1": "auf.stehen"},
                    "expansion": "aufstehen (irregular strong, auxiliary haben or sein)",
                }
            ],
            "senses": [
                {
                    "tags": ["intransitive", "strong"],
                    "glosses": ["to get up [auxiliary sein]"],
                }
            ],
            "forms": [
                {"form": "haben", "tags": ["auxiliary"]},
                {"form": "sein", "tags": ["auxiliary"]},
                {"form": "aufgestanden", "tags": ["participle", "past"]},
            ],
        },
        {
            "word": "abhängen",
            "pos": "verb",
            "head_templates": [
                {
                    "name": "de-verb",
                    "args": {"1": "ab.hängen<hing,gehangen>"},
                    "expansion": "abhängen (class 7 strong, past tense hing ab, past participle abgehangen, auxiliary haben)",
                }
            ],
            "senses": [
                {
                    "tags": ["class-7", "intransitive", "strong"],
                    "glosses": ["to depend on"],
                }
            ],
            "forms": [
                {"form": "hing ab", "tags": ["past"]},
                {"form": "abgehangen", "tags": ["participle", "past"]},
                {"form": "haben", "tags": ["auxiliary"]},
            ],
        },
        {
            "word": "abhängen",
            "pos": "verb",
            "head_templates": [
                {
                    "name": "de-verb",
                    "args": {"1": "ab.hängen"},
                    "expansion": "abhängen (weak, past tense hängte ab, past participle abgehängt, auxiliary haben)",
                }
            ],
            "senses": [{"tags": ["transitive", "weak"], "glosses": ["to take down"]}],
            "forms": [
                {"form": "hängte ab", "tags": ["past"]},
                {"form": "abgehängt", "tags": ["participle", "past"]},
                {"form": "haben", "tags": ["auxiliary"]},
            ],
        },
    ]
    with _build_fixture_index(tmp_path, entries) as idx:
        spaz = idx.lookup_exact("spazieren")[0]
        assert spaz.morph["auxiliaries"] == ["sein"]

        steh = idx.lookup_exact("stehen")[0]
        assert steh.morph["auxiliaries"] == ["haben"]

        aufst = idx.lookup_exact("aufstehen")[0]
        assert aufst.morph["auxiliaries"] == ["sein"]

        abh = idx.lookup_exact("abhängen")
        assert len(abh) == 2
        classes = {e.morph.get("verb_class"): e.morph.get("preterite") for e in abh}
        assert classes == {"strong": "hing ab", "weak": "hängte ab"}


# ---------------------------------------------------------------------------
# Slice 6: F15, F16, F17, F18 — IPA selection/formatting, cross-POS fallback,
# case tables for kein/sie & declinable DET/PRON, plus index query coverage
# ---------------------------------------------------------------------------


def test_f15_ipa_splitting_trailing_hyphen_notes_standard_german_and_bad_tags(
    tmp_path: Path,
) -> None:
    """F15: Split multi-IPA strings (Leute, beseitigen); skip trailing hyphen (schief);
    filter bad notes while allowing safe standard notes; prioritize Standard-German;
    keep Northern-Germany -ig (wichtig, billig); exempt Germany+Switzerland (Kai)
    while rejecting Western (überall) and unstressed (du)."""
    entries = [
        {
            "word": "Leute",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "p"},
                    "expansion": "Leute pl (plural only)",
                }
            ],
            "senses": [{"tags": ["plural-only"], "glosses": ["people"]}],
            "sounds": [{"ipa": "/ˈlɔɪ.tə/ [ˈlɔe̠.t(ʰ)ə]"}],
        },
        {
            "word": "beseitigen",
            "pos": "verb",
            "head_templates": [
                {
                    "name": "de-verb",
                    "args": {},
                    "expansion": "beseitigen (weak, auxiliary haben)",
                }
            ],
            "senses": [{"tags": ["weak"], "glosses": ["to remove"]}],
            "sounds": [{"ipa": "/bəˈzaɪ̯tɪɡn̩/ [bəˈzaɪ̯tɪɡŋ̩]"}],
        },
        {
            "word": "schief",
            "pos": "adj",
            "head_templates": [{"name": "de-adj", "args": {}, "expansion": "schief"}],
            "senses": [{"glosses": ["crooked"]}],
            "sounds": [
                {"ipa": "/ʃiːf-/", "tags": ["standard", "inflected"]},
                {"ipa": "/ʃiːf/"},
            ],
        },
        {
            "word": "kein",
            "pos": "pron",
            "head_templates": [
                {
                    "name": "head",
                    "args": {"1": "de", "2": "pronoun"},
                    "expansion": "kein",
                }
            ],
            "senses": [{"glosses": ["none"]}],
            "sounds": [
                {"ipa": "/kɔɪ̯/", "note": "Swabian"},
                {"ipa": "/kaɪ̯n/", "tags": ["Standard-German"]},
            ],
        },
        {
            "word": "wichtig",
            "pos": "adj",
            "head_templates": [{"name": "de-adj", "args": {}, "expansion": "wichtig"}],
            "senses": [{"glosses": ["important"]}],
            "sounds": [
                {"ipa": "/ˈvɪçtɪç/", "tags": ["Northern-Germany"]},
                {"ipa": "/ˈvɪʃtɪʃ/", "note": "Sachsen, Rheinland"},
                {"ipa": "/ˈvɪçtɪk/", "tags": ["Austria", "Southern-Germany"]},
            ],
        },
        {
            "word": "billig",
            "pos": "adj",
            "head_templates": [{"name": "de-adj", "args": {}, "expansion": "billig"}],
            "senses": [{"glosses": ["cheap"]}],
            "sounds": [
                {"ipa": "[ˈbɪlɪç]", "tags": ["Northern-Germany"]},
                {"ipa": "[ˈbɪlɪkʰ]", "tags": ["Upper-German"]},
            ],
        },
        {
            "word": "Vorschlag",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "m"},
                    "expansion": "Vorschlag m (strong, genitive Vorschlags, plural Vorschläge)",
                }
            ],
            "senses": [{"tags": ["masculine", "strong"], "glosses": ["proposal"]}],
            "sounds": [
                {"ipa": "[ˈfoːɐ̯ʃlaːk]", "tags": ["standard"]},
                {"ipa": "/ˈfoːɐ̯ʃlax/", "note": "northern Germany; chiefly colloquial"},
            ],
        },
        {
            "word": "Papa",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "m"},
                    "expansion": "Papa m (strong, genitive Papas, plural Papas)",
                }
            ],
            "senses": [{"tags": ["masculine", "strong"], "glosses": ["dad"]}],
            "sounds": [
                {"ipa": "/ˈpapa/", "tags": ["often"]},
                {"ipa": "/paˈpaː/", "note": "obsolete, lofty"},
            ],
        },
        {
            "word": "überall",
            "pos": "adv",
            "head_templates": [{"name": "de-adv", "args": {}, "expansion": "überall"}],
            "senses": [{"glosses": ["everywhere"]}],
            "sounds": [
                {"ipa": "/ˌyːbɐˈʔal/", "note": "without phrasal stress"},
                {"ipa": "/ˌyːbəˈʁal/", "tags": ["Austria", "Southern-Germany"]},
                {"ipa": "/ˌʏbɐˈʔal/", "tags": ["Germany", "Western"]},
            ],
        },
        {
            "word": "du",
            "pos": "pron",
            "head_templates": [
                {"name": "head", "args": {"1": "de", "2": "pronoun"}, "expansion": "du"}
            ],
            "senses": [{"glosses": ["you"]}],
            "sounds": [
                {"ipa": "/duː/", "tags": ["stressed"]},
                {"ipa": "/du/", "tags": ["standard", "unstressed"]},
            ],
        },
        {
            "word": "Österreich",
            "pos": "name",
            "head_templates": [
                {"name": "de-proper noun", "args": {}, "expansion": "Österreich n"}
            ],
            "senses": [{"tags": ["neuter"], "glosses": ["Austria"]}],
            "sounds": [
                {"ipa": "/ˈøːstəˌʁaɪç/", "tags": ["Northern", "Standard-German"]},
                {"ipa": "/ˈøːstɐˌʁaɪ̯ç/"},
                {
                    "ipa": "[ˈøːstɐˌraɪ̯ç]",
                    "note": "Austrian German and some German German",
                },
            ],
        },
        {
            "word": "Kai",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "m"},
                    "expansion": "Kai m (strong, genitive Kais, plural Kais)",
                }
            ],
            "senses": [{"tags": ["masculine", "strong"], "glosses": ["quay"]}],
            "sounds": [
                {"ipa": "/kaɪ̯/", "tags": ["Germany", "Switzerland"]},
                {"ipa": "/keː/", "tags": ["Austria"]},
            ],
        },
        {
            "word": "fernsehen",
            "pos": "verb",
            "head_templates": [
                {
                    "name": "de-verb",
                    "args": {"1": "fern.sehen"},
                    "expansion": "fernsehen (strong, auxiliary haben)",
                }
            ],
            "senses": [{"tags": ["strong"], "glosses": ["to watch TV"]}],
            "sounds": [
                {"ipa": "/ˈfɛʁnˌzeː.ən/", "note": "Germany, official standard"},
            ],
        },
    ]
    expected = {
        "Leute": "/ˈlɔɪ.tə/",
        "beseitigen": "/bəˈzaɪ̯tɪɡn̩/",
        "schief": "/ʃiːf/",
        "kein": "/kaɪ̯n/",
        "wichtig": "/ˈvɪçtɪç/",
        "billig": "[ˈbɪlɪç]",
        "Vorschlag": "[ˈfoːɐ̯ʃlaːk]",
        "Papa": "/ˈpapa/",
        "überall": "/ˌyːbɐˈʔal/",
        "du": "/duː/",
        "Österreich": "/ˈøːstəˌʁaɪç/",
        "Kai": "/kaɪ̯/",
        "fernsehen": "/ˈfɛʁnˌzeː.ən/",
    }
    with _build_fixture_index(tmp_path, entries) as idx:
        for w, exp_ipa in expected.items():
            e = idx.lookup_exact(w)[0]
            assert e.ipa == exp_ipa, f"{w}: expected {exp_ipa!r}, got {e.ipa!r}"


def test_f16_cross_pos_ipa_fallback_preserves_delimiters_and_exact_case(
    tmp_path: Path,
) -> None:
    """F16: Exact-case compatible sibling POS populates empty IPA (ihr|det| <- ihr|pron|,
    Mars|noun| <- Mars|name|) while preserving exact /.../ vs [...] delimiters."""
    entries = [
        {
            "word": "ihr",
            "pos": "pron",
            "head_templates": [
                {
                    "name": "head",
                    "args": {"1": "de", "2": "pronoun"},
                    "expansion": "ihr",
                }
            ],
            "senses": [{"glosses": ["you (plural)"]}],
            "sounds": [{"ipa": "/iːr/", "tags": ["standard"]}],
        },
        {
            "word": "ihr",
            "pos": "det",
            "head_templates": [
                {
                    "name": "head",
                    "args": {"1": "de", "2": "determiner"},
                    "expansion": "ihr",
                }
            ],
            "senses": [{"glosses": ["her, their"]}],
            "sounds": [],
        },
        {
            "word": "Mars",
            "pos": "name",
            "head_templates": [
                {"name": "de-proper noun", "args": {}, "expansion": "Mars m"}
            ],
            "senses": [{"tags": ["masculine"], "glosses": ["Mars (planet)"]}],
            "sounds": [{"ipa": "/ˈmaʁs/"}],
        },
        {
            "word": "Mars",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "m"},
                    "expansion": "Mars m (strong, genitive Mars, plural Marsen)",
                }
            ],
            "senses": [
                {
                    "tags": ["masculine", "strong"],
                    "glosses": ["fighting top (nautical)"],
                }
            ],
            "sounds": [],
        },
    ]
    with _build_fixture_index(tmp_path, entries) as idx:
        ihr_det = next(e for e in idx.lookup_exact("ihr") if e.pos == "det")
        assert ihr_det.ipa == "/iːr/"
        mars_noun = next(e for e in idx.lookup_exact("Mars") if e.pos == "noun")
        assert mars_noun.ipa == "/ˈmaʁs/"


def test_f17_f18_case_tables_for_kein_sie_and_declinable_det_pron() -> None:
    """F17: kein|pron| has true pronominal declension (keiner/keine/keins/keine) and sie|pron|
    clearly distinguishes sg.f vs pl.
    F18: Declinable DET/PRON words get case tables with case-table class; indeclinables stay empty."""
    kein_pron = render_case_table_html("kein", "pron")
    assert "keiner / keine / keins / keine" in kein_pron
    assert "Negative pronoun" in kein_pron
    assert "case-table" in kein_pron

    kein_det = render_case_table_html("kein", "det")
    assert "kein / keine / kein / keine" in kein_det
    assert "Negative article" in kein_det

    sie_pron = render_case_table_html("sie", "pron")
    assert "sie (she)" in sie_pron
    assert "sie (they)" in sie_pron
    assert "ihr (to her)" in sie_pron
    assert "ihnen (to them)" in sie_pron

    declinable_cases = [
        ("mein", "det"),
        ("dein", "det"),
        ("sein", "det"),
        ("ihr", "det"),
        ("unser", "det"),
        ("euer", "det"),
        ("jeder", "det"),
        ("all", "det"),
        ("alle", "det"),
        ("jeglicher", "det"),
        ("irgendein", "det"),
        ("viel", "det"),
        ("einige", "det"),
        ("dieser", "pron"),
        ("welcher", "pron"),
        ("jener", "pron"),
        ("jemand", "pron"),
        ("niemand", "pron"),
        ("sich", "pron"),
        ("beide", "pron"),
        ("mehrere", "pron"),
        ("derselbe", "pron"),
        ("derjenige", "pron"),
        ("manch", "pron"),
        ("solch", "pron"),
        ("was", "pron"),
    ]
    for word, pos in declinable_cases:
        tbl = render_case_table_html(word, pos)
        assert tbl, f"Missing case table for ({word!r}, {pos!r})"
        assert 'class="gram-table case-table"' in tbl
        assert 'class="gram-label"' in tbl
        assert 'class="gram-val"' in tbl
        assert 'class="gram-extra"' in tbl
        for old_cls in ("conj-table", "conj-extra", 'class="pronoun"', 'class="form"'):
            assert old_cls not in tbl

    for indecl in ("etwas", "nichts", "einander", "selber", "paar"):
        assert render_case_table_html(indecl, "pron") == ""
        assert render_case_table_html(indecl, "det") == ""


def test_index_queries_contractions_and_formatting_helpers(tmp_path: Path) -> None:
    """Exercise remaining public WiktionaryIndex query paths and formatters for >=90% coverage."""
    entries = [
        {
            "word": "im",
            "pos": "contraction",
            "head_templates": [
                {
                    "name": "head",
                    "args": {"1": "de", "2": "contraction"},
                    "expansion": "im",
                }
            ],
            "senses": [
                {"tags": ["alt-of"], "glosses": ["contraction of in dem: in the"]}
            ],
        },
        {
            "word": "gehen",
            "pos": "verb",
            "etymology_text": "From Old High German gān.",
            "etymology_templates": [
                {
                    "name": "inh",
                    "args": {"1": "de", "2": "goh", "3": "gān"},
                    "expansion": "OHG gān",
                }
            ],
            "head_templates": [
                {
                    "name": "de-verb",
                    "args": {},
                    "expansion": "gehen (irregular strong, past tense ging, past participle gegangen, auxiliary sein)",
                }
            ],
            "senses": [{"tags": ["intransitive", "strong"], "glosses": ["to go"]}],
            "forms": [
                {"form": "ging", "tags": ["past"]},
                {"form": "gegangen", "tags": ["participle", "past"]},
                {"form": "sein", "tags": ["auxiliary"]},
            ],
        },
        {
            "word": "ging",
            "pos": "verb",
            "etymology_text": "Preterite of gehen.",
            "head_templates": [
                {
                    "name": "head",
                    "args": {"1": "de", "2": "verb form"},
                    "expansion": "ging",
                }
            ],
            "senses": [
                {
                    "tags": ["first-person", "form-of", "preterite", "singular"],
                    "glosses": ["first-person singular preterite of gehen"],
                    "form_of": [{"word": "gehen"}],
                }
            ],
        },
        {
            "word": "gut",
            "pos": "adj",
            "head_templates": [{"name": "de-adj", "args": {}, "expansion": "gut"}],
            "senses": [{"glosses": ["good"]}],
            "forms": [
                {"form": "besser", "tags": ["comparative"]},
                {"form": "am besten", "tags": ["superlative"]},
            ],
        },
        {
            "word": "klein",
            "pos": "adj",
            "head_templates": [{"name": "de-adj", "args": {}, "expansion": "klein"}],
            "senses": [{"glosses": ["small"]}],
            "forms": [
                {"form": "kleiner", "tags": ["comparative"]},
                {"form": "am kleinsten", "tags": ["superlative"]},
            ],
        },
    ]
    with _build_fixture_index(tmp_path, entries) as idx:
        assert len(idx.lookup_exact("im")) == 1
        assert len(idx.lookup("GEHEN")) == 1
        assert len(idx.lookup_exact("ging", include_inflections=False)) == 0
        assert len(idx.lookup_exact("ging", include_inflections=True)) == 1
        assert len(idx.lookup("GING", include_inflections=True)) == 1
        assert idx.resolve_form_of("GING", case_sensitive=False) == ["gehen"]
        assert idx.resolve_form_of_exact("ging", skip_archaic=False)[0].lemma == "gehen"
        assert idx.get_forms_for_lemma("gehen") == {"ging"}

        gut = idx.lookup_exact("gut")[0]
        assert format_adj_sub(gut.word, gut.morph) == "besser · am besten"
        klein = idx.lookup_exact("klein")[0]
        assert format_adj_sub(klein.word, klein.morph) == ""
        assert format_display_word("Haus", "noun", {}) == ("Haus", "Haus.")
        assert format_display_word("gut", "adj", {}) == ("gut", "gut.")


def test_edge_cases_glosses_ipa_fallback_pass2_noun_and_verb_helpers(
    tmp_path: Path,
) -> None:
    """Cover real behavioral edge cases: raw_tags form filtering, unclosed/fallback IPA,
    semicolon/colon meta-gloss extraction, all-archaic gloss fallback, Pass-2 noun table
    extraction, comparative adverb non-form-of, and weak dental/sibilant verb completion."""
    entries = [
        # Meta-gloss with ";" and ":", plus raw_tags bad form, plus Pass-2 table genitive/plural
        {
            "word": "Herzog",
            "pos": "noun",
            "head_templates": [],
            "senses": [
                {"tags": ["masculine"], "glosses": ["gerund of führen; duke"]},
                {"tags": ["masculine"], "glosses": ["diminutive of Fürst: nobleman"]},
            ],
            "forms": [
                {
                    "form": "Herzogen",
                    "tags": ["genitive"],
                    "raw_tags": ["archaic usage"],
                },
                {"form": "Herzogs", "tags": ["genitive", "singular"]},
                {"form": "die Herzöge", "tags": ["definite", "nominative", "plural"]},
            ],
            "sounds": [
                {"ipa": "/ˈhɛʁtsoːk"},  # malformed unclosed delimiter -> skipped
                {"ipa": "[ˈhɛʁtsoːk]", "tags": ["Austria"]},  # all-regional fallback
            ],
        },
        # All-archaic entry (exercises fallback glosses) & raw_tags IPA filtering
        {
            "word": "Oheim",
            "pos": "noun",
            "head_templates": [
                {
                    "name": "de-noun",
                    "args": {"1": "m"},
                    "expansion": "Oheim m (strong, genitive Oheims, plural Oheime)",
                }
            ],
            "senses": [{"tags": ["archaic", "masculine"], "glosses": ["uncle"]}],
            "sounds": [
                {"ipa": "/ˈoːhaɪ̯m/", "raw_tags": ["Austria dialect"]},
                {"ipa": "[ˈoːhaɪ̯m]"},
            ],
        },
        # Comparative adverb with non-form-of sense (kept as lemma) + form-of-only entry (skipped)
        {
            "word": "eher",
            "pos": "adv",
            "head_templates": [
                {
                    "name": "head",
                    "args": {"1": "de", "2": "comparative adverb"},
                    "expansion": "eher",
                }
            ],
            "senses": [{"tags": [], "glosses": ["rather, sooner"]}],
        },
        {
            "word": "schneller",
            "pos": "adv",
            "head_templates": [
                {
                    "name": "head",
                    "args": {"1": "de", "2": "adverb form"},
                    "expansion": "schneller",
                }
            ],
            "senses": [{"tags": ["form-of"], "glosses": ["comparative of schnell"]}],
        },
        # Separable verb detected via space in present["er"] + dental weak completion + dual aux [auxiliary haben]
        {
            "word": "aufarbeiten",
            "pos": "verb",
            "head_templates": [
                {
                    "name": "de-verb",
                    "args": {"1": "((auf.arbeiten))"},
                    "expansion": "aufarbeiten (weak, third-person singular present arbeitet auf, past tense arbeitete auf, past participle aufgearbeitet, auxiliary haben or sein)",
                }
            ],
            "senses": [
                {
                    "tags": ["transitive", "weak"],
                    "glosses": ["to process [auxiliary haben]"],
                }
            ],
            "forms": [
                {
                    "form": "arbeitet auf",
                    "tags": ["present", "singular", "third-person"],
                },
                {"form": "aufgearbeitet", "tags": ["participle", "past"]},
                {"form": "sein", "tags": ["auxiliary"]},
                {"form": "haben", "tags": ["auxiliary"]},
            ],
        },
        # Weak sibilant verb missing table -> du uses -t instead of -st
        {
            "word": "faxen",
            "pos": "verb",
            "head_templates": [
                {
                    "name": "de-verb",
                    "args": {},
                    "expansion": "faxen (weak, third-person singular present faxt, auxiliary haben)",
                }
            ],
            "senses": [{"tags": ["transitive", "weak"], "glosses": ["to fax"]}],
            "forms": [
                {"form": "faxt", "tags": ["present", "singular", "third-person"]}
            ],
        },
        # Irregular verb_class + 1sg preterite fallback
        {
            "word": "tun",
            "pos": "verb",
            "head_templates": [
                {
                    "name": "de-verb",
                    "args": {},
                    "expansion": "tun (irregular, auxiliary haben)",
                }
            ],
            "senses": [{"tags": ["transitive"], "glosses": ["to do"]}],
            "forms": [
                {
                    "form": "tat",
                    "tags": ["first-person", "indicative", "preterite", "singular"],
                },
            ],
        },
        # Superlative-only adjective
        {
            "word": "erst",
            "pos": "adj",
            "head_templates": [{"name": "de-adj", "args": {}, "expansion": "erst"}],
            "senses": [{"glosses": ["first"]}],
            "forms": [{"form": "am ersten", "tags": ["superlative"]}],
        },
    ]
    with _build_fixture_index(tmp_path, entries) as idx:
        herzog = idx.lookup_exact("Herzog")[0]
        assert herzog.gender == "m"
        assert herzog.morph["genitive"] == "Herzogs"
        assert herzog.morph["plural"] == "Herzöge"
        assert herzog.glosses == ["duke", "nobleman"]
        assert herzog.ipa == "[ˈhɛʁtsoːk]"
        assert format_noun_sub(
            "Herz", {"gender": "n", "genitive": "Herzens", "plural": "Herzen"}
        ) == ("pl. die Herzen · gen. des Herzens")

        oheim = idx.lookup_exact("Oheim")[0]
        assert oheim.is_archaic is True
        assert oheim.glosses == ["uncle"]
        assert oheim.ipa == "[ˈoːhaɪ̯m]"

        eher = idx.lookup_exact("eher")[0]
        assert eher.disambiguator == ""
        assert idx.lookup_exact("schneller") == []

        aufarb = idx.lookup_exact("aufarbeiten")[0]
        assert aufarb.separable is True
        assert aufarb.morph["present"]["du"] == "arbeitest auf"
        assert aufarb.morph["auxiliaries"] == ["haben", "sein"]

        fax = idx.lookup_exact("faxen")[0]
        assert fax.morph["present"]["du"] == "faxt"

        tun = idx.lookup_exact("tun")[0]
        assert tun.morph["verb_class"] == "irregular"
        assert tun.morph["preterite"] == "tat"

        erst = idx.lookup_exact("erst")[0]
        assert erst.morph == {"superlative": "am ersten"}
        assert format_adj_sub("erst", erst.morph) == "am ersten"

        # Part. II without auxiliaries in render_verb_table_html
        no_aux_html = render_verb_table_html("faxen", {"participle": "gefaxt"})
        assert "Part. II: gefaxt" in no_aux_html
