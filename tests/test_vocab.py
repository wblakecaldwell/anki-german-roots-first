"""Offline deterministic unit & regression tests for src/anki_german/vocab.py (Ticket #15)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from anki_german.vocab import (
    LexiconEntry,
    _is_valid_learner_entry,
    _select_entries_for_surface,
    build_lexicon,
    load_leipzig_frequencies,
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


def _create_synthetic_wiki_db(
    db_path: Path,
    entries: list[WiktionaryEntry],
    form_ofs: list[tuple[str, str, str, list[str], bool]] | None = None,
) -> WiktionaryIndex:
    """Create a real SQLite WiktionaryIndex matching wiktionary.py's v2 schema."""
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
            INSERT INTO form_of (form_exact, form_lower, lemma, pos, tags, is_archaic_or_dialectal)
            VALUES (?, ?, ?, ?, ?, ?)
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


def _write_leipzig(path: Path, counts: dict[str, int]) -> Path:
    lines = [
        f"{idx}\t{tok}\t{cnt}\n"
        for idx, (tok, cnt) in enumerate(counts.items(), start=1)
    ]
    path.write_text("".join(lines), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Slice 1: F02(a)/Q4, F03, F04, F05, F12, F22#1, IPA delimiters, Guardrails #1-#5
# ---------------------------------------------------------------------------


def test_load_leipzig_accepts_hyphenated_and_accented_loanwords(tmp_path: Path) -> None:
    """F12: _GERMAN_WORD_RE accepts Café, E-Mail, S-Bahn, T-Shirt, E-Book, U-Bahn."""
    p = _write_leipzig(
        tmp_path / "words.txt",
        {
            "Café": 50,
            "E-Mail": 120,
            "S-Bahn": 40,
            "T-Shirt": 30,
            "E-Book": 25,
            "U-Bahn": 35,
            "-bad": 100,
            "bad-": 100,
            "a": 500,
            "123": 500,
        },
    )
    probs = load_leipzig_frequencies([(p, 1.0)])
    for ok in ("Café", "E-Mail", "S-Bahn", "T-Shirt", "E-Book", "U-Bahn"):
        assert ok in probs and probs[ok] > 0
    for bad in ("-bad", "bad-", "a", "123"):
        assert bad not in probs


def test_load_leipzig_rejects_nonpositive_weights(tmp_path: Path) -> None:
    p = _write_leipzig(tmp_path / "words.txt", {"Haus": 10})
    with pytest.raises(ValueError, match="positive"):
        load_leipzig_frequencies([(p, 0.0)])


def test_q4_allowed_names_keeps_5_countries_languages_holidays_drops_cities() -> None:
    """F02(a) + Q4 + Guardrails #1-#2: keep 5 countries/continents, languages, holidays; drop 6 cities + Asien/Afrika."""
    kept_names = [
        "Deutschland",
        "Österreich",
        "Schweiz",
        "Europa",
        "Amerika",
        "Deutsch",
        "Englisch",
        "Französisch",
        "Spanisch",
        "Italienisch",
        "Russisch",
        "Weihnachten",
        "Ostern",
    ]
    for w in kept_names:
        e = _make_entry(w, "name", glosses=[f"clean {w}"], morph={})
        assert _is_valid_learner_entry(e), f"{w} should be allowed under Q4"

    # Europa mythological princess must still be rejected
    europa_myth = _make_entry(
        "Europa", "name", glosses=["Europa (a Phoenician princess)"], morph={}
    )
    assert not _is_valid_learner_entry(europa_myth)

    dropped_places = [
        "Berlin",
        "München",
        "Hamburg",
        "Köln",
        "Frankfurt",
        "Wien",
        "Asien",
        "Afrika",
    ]
    for w in dropped_places:
        e = _make_entry(w, "name", glosses=[f"city/continent {w}"], morph={})
        assert not _is_valid_learner_entry(e), f"{w} must be excluded under Q4"


def test_f03_excludes_commercial_brands_and_city_demonyms_keeps_national_and_acronyms() -> (
    None
):
    """F03(a)-(b) + Guardrails #3-#4: drop 9 brands & 25 city/state demonyms; keep national demonyms & 6 acronyms."""
    brands = [
        ("Telekom", "f", ["telecommunications company"]),
        ("Mercedes", "m", ["a car of that brand"]),
        ("Opel", "m", ["a car manufactured by Opel"]),
        ("Audi", "m", ["a car made by Audi"]),
        ("Volkswagen", "m", ["a car of that brand"]),
        ("Samsung", "m", ["device produced by Samsung"]),
        ("Android", "m", ["mobile operating system"]),
        ("Sony", "m", ["device produced by Sony"]),
        ("Tesla", "n", ["tesla (SI unit)"]),
    ]
    for w, g, glosses in brands:
        e = _make_entry(w, "noun", glosses=glosses, morph={"gender": g})
        assert not _is_valid_learner_entry(e), f"Brand {w} must be rejected"

    city_demonyms = [
        "Berliner",
        "Wiener",
        "Hamburger",
        "Bayer",
        "Münchner",
        "Frankfurter",
        "Kölner",
        "Leipziger",
        "Stuttgarter",
        "Düsseldorfer",
        "Bremer",
        "Thüringer",
        "Hesse",
        "Salzburger",
        "Pariser",
        "Bonner",
        "Dresdner",
        "Londoner",
        "Zürcher",
        "Mainzer",
        "Augsburger",
        "Dortmunder",
        "Nürnberger",
        "Tiroler",
        "Kieler",
    ]
    for w in city_demonyms:
        e = _make_entry(
            w, "noun", glosses=[f"native or inhabitant of {w}"], morph={"gender": "m"}
        )
        assert not _is_valid_learner_entry(e), (
            f"City/state demonym {w} must be rejected"
        )

    # Guardrail #3: national/continental demonyms kept
    for w in (
        "Amerikaner",
        "Franzose",
        "Engländer",
        "Brite",
        "Österreicher",
        "Schweizer",
        "Europäer",
        "Deutscher",
    ):
        e = _make_entry(w, "noun", glosses=[f"citizen of {w}"], morph={"gender": "m"})
        assert _is_valid_learner_entry(e), f"National demonym {w} must be retained"

    # Guardrail #4: 6 lexicalized all-caps acronyms kept
    for w, g in [
        ("PC", "m"),
        ("CD", "f"),
        ("DJ", "m"),
        ("DVD", "f"),
        ("WLAN", "n"),
        ("SMS", "f"),
    ]:
        e = _make_entry(w, "noun", glosses=[f"{w} meaning"], morph={"gender": g})
        assert _is_valid_learner_entry(e), f"Acronym {w} must be retained"


def test_f04_f05_rejects_swiss_ss_regional_and_nonstandard_keeps_kanton() -> None:
    """F04 & F05 + Guardrail #5: reject ausser, Grösse, heuer, Spital, nochmal, ma, My, gezeichnet, Franken; keep Kanton."""
    # Even if has_clean_bundesdeutsch_sense were True, alt-of / Swiss gloss must reject
    ausser = _make_entry(
        "ausser",
        "prep",
        glosses=["Switzerland and Liechtenstein standard spelling of außer"],
        all_sense_tags=["alt-of"],
        has_clean_bundesdeutsch_sense=False,
    )
    groesse = _make_entry(
        "Grösse",
        "noun",
        glosses=["Switzerland and Liechtenstein standard spelling of Größe"],
        morph={"gender": "f"},
        all_sense_tags=["alt-of", "feminine"],
        has_clean_bundesdeutsch_sense=True,  # Test defense-in-depth even when flag is True
    )
    heuer = _make_entry(
        "heuer", "adv", glosses=["this year"], has_clean_bundesdeutsch_sense=False
    )
    spital = _make_entry(
        "Spital",
        "noun",
        glosses=["hospital"],
        morph={"gender": "n"},
        has_clean_bundesdeutsch_sense=False,
    )
    ma = _make_entry(
        "ma",
        "adv",
        glosses=["pronunciation spelling of mal"],
        all_sense_tags=["alt-of", "colloquial", "pronunciation-spelling"],
        has_clean_bundesdeutsch_sense=False,
    )
    nochmal = _make_entry(
        "nochmal", "adv", glosses=["once again"], all_sense_tags=["informal"]
    )
    my_entry = _make_entry(
        "My", "noun", glosses=["mu (Greek letter)"], morph={"gender": "n"}
    )
    gez = _make_entry(
        "gezeichnet", "adv", glosses=["signed; usually abbreviated as gez."]
    )
    franken = _make_entry(
        "Franken", "noun", glosses=["franc (Swiss currency)"], morph={"gender": "m"}
    )

    for bad in (ausser, groesse, heuer, spital, ma, nochmal, my_entry, gez, franken):
        assert not _is_valid_learner_entry(bad), f"{bad.word} must be rejected"

    # Guardrail #5: Kanton is standard Bundesdeutsch -> kept
    kanton = _make_entry(
        "Kanton",
        "noun",
        glosses=["canton (administrative division)"],
        morph={"gender": "m"},
    )
    assert _is_valid_learner_entry(kanton)


def test_f12_mal_and_ihr_are_not_blocked() -> None:
    """F12: Mal (noun) and Ihr (det) must pass _is_valid_learner_entry."""
    mal = _make_entry("Mal", "noun", glosses=["time, instance"], morph={"gender": "n"})
    ihr_det = _make_entry("Ihr", "det", glosses=["your (formal)"], morph={})
    sie_pron = _make_entry("Sie", "pron", glosses=["you (formal)"], morph={})
    assert _is_valid_learner_entry(mal)
    assert _is_valid_learner_entry(ihr_det)
    assert _is_valid_learner_entry(sie_pron)


def test_f22_1_untestable_prod_adv_and_ipa_delimiters_preserved() -> None:
    """F22#1 & #14 IPA F16 handoff: halt|adv| and eh|adv| get make_prod=False; Halt|noun|m stays True; IPA keeps /.../ & [...]."""
    halt_adv = _make_entry("halt", "adv", glosses=["just, simply"], ipa="/halt/")
    eh_adv = _make_entry("eh", "adv", glosses=["anyway"], ipa="[eː]")
    halt_noun = _make_entry(
        "Halt", "noun", glosses=["stop, hold"], morph={"gender": "m"}, ipa="/halt/"
    )
    mensch_noun = _make_entry(
        "Mensch", "noun", glosses=["human being"], morph={"gender": "m"}, ipa="/mɛnʃ/"
    )

    lex_halt_adv = make_lexicon_entry_from_wiki(halt_adv, rank=1, zipf=5.0, score=5.0)
    lex_eh_adv = make_lexicon_entry_from_wiki(eh_adv, rank=2, zipf=4.5, score=4.5)
    lex_halt_noun = make_lexicon_entry_from_wiki(halt_noun, rank=3, zipf=4.5, score=4.5)
    lex_mensch = make_lexicon_entry_from_wiki(mensch_noun, rank=4, zipf=5.5, score=5.5)

    assert lex_halt_adv.make_prod is False
    assert lex_eh_adv.make_prod is False
    assert lex_halt_noun.make_prod is True
    assert lex_mensch.make_prod is True
    assert lex_halt_adv.ipa == "/halt/"
    assert lex_eh_adv.ipa == "[eː]"
    assert lex_halt_noun.ipa == "/halt/"
    assert make_canonical_key("Haus", "noun", "n") == "Haus|noun|n"
    assert LexiconEntry.from_dict(lex_halt_adv.to_dict()) == lex_halt_adv


# ---------------------------------------------------------------------------
# Slice 2: F18, F19, F20, F21, Q5, Guardrails #7-#10 (Classroom-Safe PG & Gloss Hygiene)
# ---------------------------------------------------------------------------


def test_f20_q5_excludes_crude_slang_and_sexual_violence_self_harm_headwords() -> None:
    """F20 + Q5: exclude geil, Bernd, festen, ma, Weib, Knast, Vergewaltigung, Selbstmord, vergewaltigen."""
    excluded = [
        ("geil", "adj", {}, ["cool, awesome"]),
        ("Bernd", "noun", {"gender": "m"}, ["an anon"]),
        ("festen", "verb", {"separable": False}, ["to party"]),
        ("ma", "adv", {}, ["just"]),
        ("Weib", "noun", {"gender": "n"}, ["woman, broad"]),
        ("Knast", "noun", {"gender": "m"}, ["jail, the slammer"]),
        ("Vergewaltigung", "noun", {"gender": "f"}, ["rape"]),
        ("Selbstmord", "noun", {"gender": "m"}, ["suicide"]),
        ("vergewaltigen", "verb", {"separable": False}, ["to rape"]),
        ("Johannes", "noun", {"gender": "m"}, ["penis; cock"]),
    ]
    for w, pos, morph, glosses in excluded:
        e = _make_entry(w, pos, morph=morph, glosses=glosses)
        assert not _is_valid_learner_entry(e), f"{w} must be excluded under F20/Q5"


def test_f18_f19_f21_sanitizes_vulgar_slang_self_harm_secondary_glosses_and_preserves_guardrails() -> (
    None
):
    """F18, F19, F21 + Guardrails #7-#10: strip bad secondary glosses; keep clinical/neutral & mild colloquial words."""
    cases = [
        (
            "Mist",
            "noun",
            {"gender": "m"},
            ["manure (domestic animals' excrement)", "crap, bullshit"],
            ["manure (domestic animals' excrement)"],
        ),
        (
            "Sack",
            "noun",
            {"gender": "m"},
            ["sack (large bag)", "the sack; ellipsis of Hodensack (“scrotum”)"],
            ["sack (large bag)"],
        ),
        (
            "Gras",
            "noun",
            {"gender": "n"},
            ["grass (plant)", "weed, marijuana"],
            ["grass (plant)"],
        ),
        (
            "Haufen",
            "noun",
            {"gender": "m"},
            ["heap, pile", "feces, turd"],
            ["heap, pile"],
        ),
        (
            "heiß",
            "adj",
            {},
            ["hot (high temperature)", "hot; horny (sexually aroused)"],
            ["hot (high temperature)"],
        ),
        (
            "breit",
            "adj",
            {},
            ["broad, wide", "drunk or high on marijuana; stoned"],
            ["broad, wide"],
        ),
        (
            "französisch",
            "adj",
            {},
            ["French", "oral sex"],
            ["French"],
        ),
        (
            "Höhepunkt",
            "noun",
            {"gender": "m"},
            ["highlight; climax; high point", "orgasm, climax"],
            ["highlight; climax; high point"],
        ),
        (
            "Kunde",
            "noun",
            {"gender": "m"},
            [
                "customer, patron, client",
                "guy, bloke, (most often derogatory) a strange one",
            ],
            ["customer, patron, client"],
        ),
        (
            "stabil",
            "adj",
            {},
            ["stable", "dope, rad, fly"],
            ["stable"],
        ),
        (
            "Nazi",
            "noun",
            {"gender": "m"},
            [
                "a member of the Nazi Party; National Socialist",
                "a general, extremely strong insult",
            ],
            ["a member of the Nazi Party; National Socialist"],
        ),
        (
            "umbringen",
            "verb",
            {"separable": True},
            ["to kill, to murder", "to commit suicide"],
            ["to kill, to murder"],
        ),
        (
            "Tante",
            "noun",
            {"gender": "f"},
            ["aunt", "woman, broad"],
            ["aunt"],
        ),
        (
            "Ei",
            "noun",
            {"gender": "n"},
            ["egg", "testicle, ball"],
            ["egg"],
        ),
        (
            "Maul",
            "noun",
            {"gender": "n"},
            ["mouth of an animal", "(vulgar) human mouth"],
            ["mouth of an animal"],
        ),
        (
            "blöd",
            "adj",
            {},
            ["stupid, dim-witted", "damn"],
            ["stupid, dim-witted"],
        ),
        (
            "überlegen",
            "verb",
            {"separable": True},
            [
                "to lay something over something",
                "to spank someone (by bending them over one's knee)",
            ],
            ["to lay something over something"],
        ),
    ]
    for w, pos, morph, raw_glosses, expected in cases:
        e = _make_entry(w, pos, morph=morph, glosses=raw_glosses)
        selected = _select_entries_for_surface(w, [e])
        assert len(selected) == 1, f"{w} should remain valid after gloss sanitization"
        assert selected[0].glosses == expected, (
            f"Bad glosses leaked on {w}: {selected[0].glosses}"
        )

    # If ALL glosses are vulgar, entry must be dropped entirely
    all_vulgar = _make_entry(
        "Lügen", "noun", morph={"gender": "n"}, glosses=["bullshit (card game)"]
    )
    assert _select_entries_for_surface("Lügen", [all_vulgar]) == []

    # Guardrails #7-#10: retain krass, doof, sexy, Holocaust ("the Holocaust"), Mord, Terror, Sex, Aufstellung, Samen
    for w, pos, morph, g in [
        ("krass", "adj", {}, ["stark, extreme"]),
        ("doof", "adj", {}, ["stupid, dumb"]),
        ("sexy", "adj", {}, ["sexy"]),
        ("Sex", "noun", {"gender": "m"}, ["sex (sexual intercourse)", "sexuality"]),
        ("Mord", "noun", {"gender": "m"}, ["murder"]),
        ("Terror", "noun", {"gender": "m"}, ["terror"]),
        ("Aufstellung", "noun", {"gender": "f"}, ["erection, setup (of a building)"]),
        ("Samen", "noun", {"gender": "m"}, ["seed", "semen"]),
    ]:
        e = _make_entry(w, pos, morph=morph, glosses=g)
        sel = _select_entries_for_surface(w, [e])
        assert len(sel) == 1 and sel[0].glosses == g, (
            f"Guardrail {w} must be preserved cleanly"
        )

    # F21: Holocaust primary gloss should be "the Holocaust" (not lowercase "a holocaust")
    holo = _make_entry(
        "Holocaust", "noun", morph={"gender": "m"}, glosses=["a holocaust"]
    )
    sel_holo = _select_entries_for_surface("Holocaust", [holo])
    assert len(sel_holo) == 1
    assert sel_holo[0].glosses[0] == "the Holocaust"


# ---------------------------------------------------------------------------
# Slice 3: F01, F15, F16, F17, F22#3, F22#6 (POS, Gender, Deterministic Tiebreakers, Dual Pairs)
# ---------------------------------------------------------------------------


def test_f15_pos_priority_and_overrides_fix_hijacks_without_hurting_adjectives() -> (
    None
):
    """F15: Closed-class function words & numerals beat rare adj/verb; standard adjectives beat minor adv."""
    # ab: prep beats adj
    ab_sel = _select_entries_for_surface(
        "ab",
        [
            _make_entry("ab", "adj", glosses=["off, detached"], morph={}),
            _make_entry("ab", "prep", glosses=["from, starting at"], morph={}),
        ],
    )
    assert ab_sel[0].pos == "prep"

    # sieben: num beats verb ("to sift")
    sieben_sel = _select_entries_for_surface(
        "sieben",
        [
            _make_entry(
                "sieben", "verb", glosses=["to sift"], morph={"separable": False}
            ),
            _make_entry("sieben", "num", glosses=["seven"], morph={}),
        ],
    )
    assert sieben_sel[0].pos == "num"

    # eins & null: num beats adv/adj
    eins_sel = _select_entries_for_surface(
        "eins",
        [
            _make_entry("eins", "adv", glosses=["in agreement"], morph={}),
            _make_entry("eins", "num", glosses=["one"], morph={}),
        ],
    )
    assert eins_sel[0].pos == "num"
    null_sel = _select_entries_for_surface(
        "null",
        [
            _make_entry("null", "adj", glosses=["null, void"], morph={}),
            _make_entry("null", "num", glosses=["zero"], morph={}),
        ],
    )
    assert null_sel[0].pos == "num"

    # alle: det beats adj ("finished; gone"), and cleans grammatical form-of glosses
    alle_sel = _select_entries_for_surface(
        "alle",
        [
            _make_entry("alle", "adj", glosses=["finished; gone"], morph={}),
            _make_entry(
                "alle", "det", glosses=["nominative/accusative plural"], morph={}
            ),
        ],
    )
    assert alle_sel[0].pos == "det"
    assert "all" in alle_sel[0].glosses[0].lower()

    # entlang: prep wins AND borrows English meaning from sibling adv/postp when prep glosses are bracketed
    entlang_sel = _select_entries_for_surface(
        "entlang",
        [
            _make_entry("entlang", "adv", glosses=["along"], morph={}),
            _make_entry(
                "entlang",
                "prep",
                glosses=["[with genitive]", "[with dative]"],
                morph={},
            ),
            _make_entry(
                "entlang", "postp", glosses=["along; indicates movement"], morph={}
            ),
        ],
    )
    assert entlang_sel[0].pos == "prep"
    assert any("along" in g.lower() for g in entlang_sel[0].glosses)

    # modern, erwachsen, bescheiden: adj beats verb
    for w, vgloss, agloss in [
        ("modern", "to rot", "modern"),
        ("erwachsen", "to grow up", "adult, grown-up"),
        ("bescheiden", "to notify", "modest"),
    ]:
        sel = _select_entries_for_surface(
            w,
            [
                _make_entry(w, "verb", glosses=[vgloss], morph={"separable": False}),
                _make_entry(w, "adj", glosses=[agloss], morph={}),
            ],
        )
        assert sel[0].pos == "adj", f"{w} should select adj over verb"

    # Adverbs hijacked by rare adj: weg, hin, gar, eben, endlich, ziemlich, unbedingt, bloß, gerade, eigentlich, bar
    for w in (
        "weg",
        "hin",
        "gar",
        "eben",
        "endlich",
        "ziemlich",
        "unbedingt",
        "bloß",
        "gerade",
        "eigentlich",
        "bar",
    ):
        sel = _select_entries_for_surface(
            w,
            [
                _make_entry(w, "adj", glosses=["rare adj sense"], morph={}),
                _make_entry(w, "adv", glosses=["common adv sense"], morph={}),
            ],
        )
        assert sel[0].pos == "adv", f"{w} should select adv"

    # eh: adv ("anyway", modal particle) beats conj ("before")
    eh_sel = _select_entries_for_surface(
        "eh",
        [
            _make_entry("eh", "conj", glosses=["before"], morph={}),
            _make_entry("eh", "adv", glosses=["anyway"], morph={}),
        ],
    )
    assert eh_sel[0].pos == "adv"

    # Prepositions hijacked by adj: gemäß, bezüglich, inmitten
    for w in ("gemäß", "bezüglich", "inmitten"):
        sel = _select_entries_for_surface(
            w,
            [
                _make_entry(w, "adj", glosses=["rare adj"], morph={}),
                _make_entry(w, "prep", glosses=["common prep"], morph={}),
            ],
        )
        assert sel[0].pos == "prep", f"{w} should select prep"

    # Standard adjectives that also have a minor adv entry MUST stay adj!
    for w in ("schnell", "gut", "schön", "richtig", "einfach"):
        sel = _select_entries_for_surface(
            w,
            [
                _make_entry(w, "adv", glosses=["adverbial use"], morph={}),
                _make_entry(w, "adj", glosses=["adjective use"], morph={}),
            ],
        )
        assert sel[0].pos == "adj", f"Regular adjective {w} must remain adj"


def test_f16_f01_multi_gender_and_preferred_gender_without_uncountable_penalty() -> (
    None
):
    """F16 + F01: remove uncountable penalty; fix all wrong-gender & inverted multi-gender rankings."""
    # Uncountable feminine die Post beats countable masculine der Post ("forum post")
    post_sel = _select_entries_for_surface(
        "Post",
        [
            _make_entry(
                "Post",
                "noun",
                morph={"gender": "m"},
                glosses=["forum post", "second gloss"],
            ),
            _make_entry(
                "Post",
                "noun",
                morph={"gender": "f", "uncountable": True},
                glosses=["mail, post"],
            ),
        ],
    )
    assert len(post_sel) == 1 and post_sel[0].gender == "f"

    # Single-winner preferred genders
    single_cases = [
        ("Messer", "n", "m"),
        ("Stift", "m", "n"),
        ("Bord", "m", "n"),
        ("Militär", "n", "m"),
        ("Golf", "n", "m"),
        ("Service", "m", "n"),
        ("Plastik", "n", "f"),
        ("Böse", "n", "m"),
        ("Single", "m", "f"),
        ("Match", "n", "m"),
        ("Verdienst", "m", "n"),
    ]
    for w, good_g, bad_g in single_cases:
        sel = _select_entries_for_surface(
            w,
            [
                _make_entry(
                    w, "noun", morph={"gender": bad_g}, glosses=["wrong", "extra"]
                ),
                _make_entry(
                    w,
                    "noun",
                    morph={"gender": good_g, "uncountable": True},
                    glosses=["right"],
                ),
            ],
        )
        assert len(sel) == 1 and sel[0].gender == good_g, (
            f"{w} should select gender {good_g}"
        )

    # Multi-gender nouns: BOTH kept, preferred gender FIRST
    multi_cases = [
        ("Gehalt", "n", "m"),
        ("Steuer", "f", "n"),
        ("Schild", "n", "m"),
        ("See", "m", "f"),
        ("Erbe", "n", "m"),
        ("Band", "n", "m"),
    ]
    for w, first_g, second_g in multi_cases:
        sel = _select_entries_for_surface(
            w,
            [
                _make_entry(
                    w,
                    "noun",
                    morph={"gender": second_g},
                    glosses=["secondary", "extra"],
                ),
                _make_entry(w, "noun", morph={"gender": first_g}, glosses=["primary"]),
            ],
        )
        assert len(sel) == 2, f"{w} should keep both genders"
        assert sel[0].gender == first_g, (
            f"{w} should rank {first_g} ahead of {second_g}"
        )


def test_f17_f22_6_by_slot_and_deduped_sort_deterministic_and_semantic() -> None:
    """F17 + F22#6: deterministic regardless of SQLite row order; fixes Treffen, Französisch, Spanisch, abhängen, Star, Bank."""
    # Treffen: real definition ("a meeting") beats meta-gloss ("gerund of treffen") even with fewer morph keys
    t_gerund = _make_entry(
        "Treffen",
        "noun",
        morph={"gender": "n", "uncountable": True},
        glosses=["gerund of treffen"],
        etymology_text="etym",
    )
    t_real = _make_entry(
        "Treffen", "noun", morph={"gender": "n"}, glosses=["a meeting"]
    )
    assert _select_entries_for_surface("Treffen", [t_gerund, t_real])[0].glosses == [
        "a meeting"
    ]
    assert _select_entries_for_surface("Treffen", [t_real, t_gerund])[0].glosses == [
        "a meeting"
    ]

    # Französisch & Spanisch: language name entry beats slang/chess homograph regardless of order
    fr_lang = _make_entry(
        "Französisch", "name", morph={}, glosses=["French (language)"]
    )
    fr_slang = _make_entry(
        "Französisch",
        "noun",
        morph={"gender": "n", "uncountable": True},
        glosses=["French, fellatio"],
    )
    assert _select_entries_for_surface("Französisch", [fr_slang, fr_lang])[
        0
    ].glosses == ["French (language)"]
    assert _select_entries_for_surface("Französisch", [fr_lang, fr_slang])[
        0
    ].glosses == ["French (language)"]

    es_lang = _make_entry(
        "Spanisch", "name", morph={}, glosses=["the Spanish language"]
    )
    es_chess = _make_entry(
        "Spanisch",
        "noun",
        morph={"gender": "n", "uncountable": True},
        glosses=["Ruy Lopez (chess opening)"],
    )
    assert _select_entries_for_surface("Spanisch", [es_chess, es_lang])[0].glosses == [
        "the Spanish language"
    ]
    assert _select_entries_for_surface("Spanisch", [es_lang, es_chess])[0].glosses == [
        "the Spanish language"
    ]

    # abhängen: strong ("to depend") beats weak ("to take down") regardless of order
    ab_strong = _make_entry(
        "abhängen",
        "verb",
        morph={"separable": True, "verb_class": "strong", "preterite": "hing ab"},
        glosses=["to depend"],
    )
    ab_weak = _make_entry(
        "abhängen",
        "verb",
        morph={"separable": True, "verb_class": "weak", "preterite": "hängte ab"},
        glosses=["to take down", "to suspend"],
    )
    assert _select_entries_for_surface("abhängen", [ab_weak, ab_strong])[0].glosses == [
        "to depend"
    ]
    assert _select_entries_for_surface("abhängen", [ab_strong, ab_weak])[0].glosses == [
        "to depend"
    ]

    # Star ("celebrity, star" over "starling") and Bank ("bank (financial institution)" over "bench")
    star_bird = _make_entry(
        "Star",
        "noun",
        morph={"gender": "m"},
        glosses=["starling"],
        etymology_text="OHG",
    )
    star_celeb = _make_entry(
        "Star", "noun", morph={"gender": "m"}, glosses=["celebrity, star"]
    )
    assert _select_entries_for_surface("Star", [star_bird, star_celeb])[0].glosses == [
        "celebrity, star"
    ]
    assert _select_entries_for_surface("Star", [star_celeb, star_bird])[0].glosses == [
        "celebrity, star"
    ]

    bank_bench = _make_entry(
        "Bank",
        "noun",
        morph={"gender": "f"},
        glosses=["bench", "pew"],
        etymology_text="OHG",
    )
    bank_fin = _make_entry(
        "Bank",
        "noun",
        morph={"gender": "f"},
        glosses=["bank (financial institution)", "storage"],
    )
    assert _select_entries_for_surface("Bank", [bank_bench, bank_fin])[0].glosses == [
        "bank (financial institution)",
        "storage",
    ]
    assert _select_entries_for_surface("Bank", [bank_fin, bank_bench])[0].glosses == [
        "bank (financial institution)",
        "storage",
    ]

    # Exact tie in by_slot and deduped.sort must be 100% order-independent
    a = _make_entry("Kiste", "noun", morph={"gender": "f"}, glosses=["box"])
    b = _make_entry("Kiste", "noun", morph={"gender": "f"}, glosses=["crate"])
    assert _select_entries_for_surface("Kiste", [a, b]) == _select_entries_for_surface(
        "Kiste", [b, a]
    )

    m_n = _make_entry("Flur", "noun", morph={"gender": "m"}, glosses=["hallway"])
    f_n = _make_entry("Flur", "noun", morph={"gender": "f"}, glosses=["meadow"])
    assert _select_entries_for_surface(
        "Flur", [m_n, f_n]
    ) == _select_entries_for_surface("Flur", [f_n, m_n])


def test_f01_f22_3_dual_sep_verbs_ordering_and_pair_protection(tmp_path: Path) -> None:
    """F01 + F22#3: umgehen|sep ranks ahead of umgehen|insep; all 4 REQ-AUDI-06 pairs ship even near cutoff."""
    # Ordering: umgehen prefers sep first; übersetzen prefers insep first
    um_insep = _make_entry(
        "umgehen", "verb", morph={"separable": False}, glosses=["to avoid"]
    )
    um_sep = _make_entry(
        "umgehen", "verb", morph={"separable": True}, glosses=["to deal with"]
    )
    um_sel = _select_entries_for_surface("umgehen", [um_insep, um_sep])
    assert [e.disambiguator for e in um_sel] == ["sep", "insep"]

    ue_insep = _make_entry(
        "übersetzen", "verb", morph={"separable": False}, glosses=["to translate"]
    )
    ue_sep = _make_entry(
        "übersetzen", "verb", morph={"separable": True}, glosses=["to ferry across"]
    )
    ue_sel = _select_entries_for_surface("übersetzen", [ue_sep, ue_insep])
    assert [e.disambiguator for e in ue_sel] == ["insep", "sep"]

    # Pair protection in build_lexicon: übersetzen|sep is NOT evicted by -0.35 penalty when primary enters
    entries = [
        ue_insep,
        ue_sep,
        _make_entry("Haus", "noun", morph={"gender": "n"}, glosses=["house"]),
        _make_entry("Tisch", "noun", morph={"gender": "m"}, glosses=["table"]),
    ]
    wiki = _create_synthetic_wiki_db(tmp_path / "wiki.db", entries)
    leip = _write_leipzig(
        tmp_path / "leip.txt", {"Haus": 1000, "übersetzen": 100, "Tisch": 90}
    )
    try:
        lex = build_lexicon(wiki, [(leip, 1.0)], target_size=3)
    finally:
        wiki.close()
    keys = [x.canonical_key for x in lex]
    assert "übersetzen|verb|insep" in keys
    assert "übersetzen|verb|sep" in keys
    assert len(lex) == 3


# ---------------------------------------------------------------------------
# Slice 4: F06, F07, F08, F09, F10, F11, F22#2/#4/#5, Guardrail #6
# ---------------------------------------------------------------------------


def test_f06_proper_name_homograph_guard_and_guardrail_6_occupations(
    tmp_path: Path,
) -> None:
    """F06(a) + Guardrail #6: reject rare proper-name/English homographs; keep surname occupations with clean gloss."""
    entries = [
        # Rare given-name / place / English homographs colliding with pos='name' or English tokens
        _make_entry("Klaus", "name", morph={}, glosses=["a male given name"]),
        _make_entry(
            "Klaus",
            "noun",
            morph={"gender": "f", "plural": "Klausen"},
            glosses=["kloyz, small synagogue"],
        ),
        _make_entry("Horst", "name", morph={}, glosses=["a male given name"]),
        _make_entry(
            "Horst",
            "noun",
            morph={"gender": "m", "plural": "Horste"},
            glosses=["eagle's nest"],
        ),
        _make_entry(
            "German", "noun", morph={"gender": "n"}, glosses=["germane (GeH4)"]
        ),
        _make_entry("Kiel", "name", morph={}, glosses=["city in Schleswig-Holstein"]),
        _make_entry(
            "Kiel",
            "noun",
            morph={"gender": "m", "plural": "Kiele"},
            glosses=["keel of a ship"],
        ),
        # Guardrail #6: Everyday surname occupations MUST be retained (not banned)
        _make_entry("Koch", "name", morph={}, glosses=["a surname"]),
        _make_entry(
            "Koch",
            "noun",
            morph={"gender": "m", "plural": "Köche"},
            glosses=["cook, chef"],
        ),
        _make_entry("Schneider", "name", morph={}, glosses=["a surname"]),
        _make_entry(
            "Schneider",
            "noun",
            morph={"gender": "m", "plural": "Schneider"},
            glosses=["cutter", "tailor (person who makes clothes)"],
        ),
        _make_entry(
            "Haus", "noun", morph={"gender": "n", "plural": "Häuser"}, glosses=["house"]
        ),
    ]
    wiki = _create_synthetic_wiki_db(tmp_path / "wiki.db", entries)
    leip = _write_leipzig(
        tmp_path / "leip.txt",
        {
            "Haus": 5000,
            "Klaus": 4000,
            "Horst": 3500,
            "German": 3000,
            "Kiel": 3000,
            "Koch": 2000,
            "Köche": 200,
            "Schneider": 2000,
        },
    )
    try:
        lex = build_lexicon(wiki, [(leip, 1.0)], target_size=10)
    finally:
        wiki.close()
    lemmas = {x.lemma for x in lex}
    for bad in ("Klaus", "Horst", "German", "Kiel"):
        assert bad not in lemmas, (
            f"Proper-name/English homograph {bad} must be excluded"
        )
    assert "Koch" in lemmas
    assert "Schneider" in lemmas
    schneider = next(x for x in lex if x.lemma == "Schneider")
    assert "tailor" in schneider.glosses[0].lower()


def test_f07_pass1_blocks_obscure_adj_en_verb_and_noun_plural_and_gerund_hijacks(
    tmp_path: Path,
) -> None:
    """F07: Obscure adj -en verbs, noun plurals, pure gerunds, and pure inflections fold instead of hijacking."""
    entries = [
        # Adj -en hijacks vs genuine verb
        _make_entry("jung", "adj", morph={}, glosses=["young"]),
        _make_entry(
            "jungen",
            "verb",
            morph={
                "separable": False,
                "present": {"er": "jungt"},
                "preterite": "jungte",
                "participle": "gejungt",
            },
            glosses=["to give birth (of animals)"],
        ),
        _make_entry("lieb", "adj", morph={}, glosses=["dear, kind"]),
        _make_entry(
            "lieben",
            "verb",
            morph={
                "separable": False,
                "present": {"er": "liebt"},
                "preterite": "liebte",
                "participle": "geliebt",
            },
            glosses=["to love"],
        ),
        # Noun plural hijacks
        _make_entry(
            "Karte",
            "noun",
            morph={"gender": "f", "plural": "Karten"},
            glosses=["card, map, ticket"],
        ),
        _make_entry(
            "Karten",
            "noun",
            morph={"gender": "n", "uncountable": True},
            glosses=["card game"],
        ),
        _make_entry(
            "Rolle",
            "noun",
            morph={"gender": "f", "plural": "Rollen"},
            glosses=["role, roll"],
        ),
        _make_entry(
            "Rollen",
            "noun",
            morph={"gender": "n", "uncountable": True},
            glosses=["scroll lock"],
        ),
        _make_entry(
            "Zweck",
            "noun",
            morph={"gender": "m", "plural": "Zwecke"},
            glosses=["purpose"],
        ),
        _make_entry(
            "Zwecke",
            "noun",
            morph={"gender": "f", "plural": "Zwecken"},
            glosses=["thumbtack"],
        ),
        # Pure gerunds vs _TRUE_GERUND_NOUNS
        _make_entry(
            "wählen", "verb", morph={"separable": False}, glosses=["to choose, to vote"]
        ),
        _make_entry(
            "Wählen",
            "noun",
            morph={"gender": "n", "uncountable": True},
            glosses=["gerund of wählen"],
        ),
        _make_entry("Treffen", "noun", morph={"gender": "n"}, glosses=["a meeting"]),
        # Pure inflection leaks (imperative, comparative, finite verb)
        _make_entry(
            "lassen", "verb", morph={"separable": False}, glosses=["to let, to leave"]
        ),
        _make_entry("lass", "adj", morph={}, glosses=["tired, lazy"]),
        _make_entry("schlecht", "adj", morph={}, glosses=["bad"]),
        _make_entry("schlechter", "adv", morph={}, glosses=["worse"]),
        _make_entry(
            "stimmen",
            "verb",
            morph={"separable": False},
            glosses=["to be correct, to vote"],
        ),
        _make_entry("stimmt", "intj", morph={}, glosses=["right, true"]),
    ]
    form_ofs = [
        ("jungen", "jung", "adj", ["inflection", "plural"], False),
        ("lieben", "lieb", "adj", ["inflection", "plural"], False),
        ("Karten", "Karte", "noun", ["plural"], False),
        ("Rollen", "Rolle", "noun", ["plural"], False),
        ("Zwecke", "Zweck", "noun", ["plural"], False),
        ("Wählen", "wählen", "verb", ["gerund"], False),
        ("lass", "lassen", "verb", ["imperative", "singular"], False),
        ("schlechter", "schlecht", "adj", ["comparative"], False),
        ("stimmt", "stimmen", "verb", ["third-person", "singular", "present"], False),
    ]
    wiki = _create_synthetic_wiki_db(tmp_path / "wiki.db", entries, form_ofs)
    leip = _write_leipzig(
        tmp_path / "leip.txt",
        {
            "jung": 1000,
            "jungen": 2000,  # 100% declined adj, 0 verb paradigm evidence
            "lieb": 500,
            "lieben": 1000,
            "liebt": 900,
            "liebte": 300,
            "geliebt": 400,
            "Karte": 1000,
            "Karten": 1500,
            "Rolle": 1200,
            "Rollen": 800,
            "Zweck": 900,
            "Zwecke": 400,
            "wählen": 1000,
            "Wählen": 300,
            "Treffen": 1200,
            "lassen": 3000,
            "lass": 400,
            "schlecht": 1500,
            "schlechter": 800,
            "stimmen": 1200,
            "stimmt": 900,
        },
    )
    try:
        lex = build_lexicon(wiki, [(leip, 1.0)], target_size=20)
    finally:
        wiki.close()
    lemmas = {x.lemma for x in lex}
    for bad in (
        "jungen",
        "Karten",
        "Rollen",
        "Zwecke",
        "Wählen",
        "lass",
        "schlechter",
        "stimmt",
    ):
        assert bad not in lemmas, (
            f"Inflection hijack {bad} must fold instead of entering lexicon"
        )
    for good in (
        "jung",
        "lieben",
        "Karte",
        "Rolle",
        "Zweck",
        "wählen",
        "Treffen",
        "lassen",
        "schlecht",
        "stimmen",
    ):
        assert good in lemmas, f"Base lemma {good} must be preserved"


def test_f08_feminine_adjectival_nouns_fold_into_canonical_masculine_entry(
    tmp_path: Path,
) -> None:
    """F08: Feminine -e adjectival nouns (Deutsche, Tote, Jugendliche) fold into Deutscher, Toter, Jugendlicher."""
    entries = [
        _make_entry(
            "Deutsche",
            "noun",
            morph={"gender": "f", "adjectival": True},
            glosses=["German (female)"],
            all_sense_tags=["adjectival", "feminine", "form-of"],
        ),
        _make_entry(
            "Deutscher",
            "noun",
            morph={
                "gender": "m",
                "adjectival": True,
                "definite_nom": "der Deutsche",
                "plural": "Deutschen",
            },
            glosses=["German (male or unspecified)"],
            all_sense_tags=["adjectival", "masculine"],
        ),
        _make_entry(
            "Verletzte",
            "noun",
            morph={"gender": "f", "adjectival": True},
            glosses=["female injured (person)"],
            all_sense_tags=["adjectival", "feminine", "form-of"],
        ),
        _make_entry(
            "Verletzter",
            "noun",
            morph={
                "gender": "m",
                "adjectival": True,
                "definite_nom": "der Verletzte",
                "plural": "Verletzten",
            },
            glosses=["injured (person) (male or unspecified)"],
            all_sense_tags=["adjectival", "masculine"],
        ),
        # Feminine-only adjectival without -er twin (e.g. Rote) must NOT leak as "female Red"
        _make_entry(
            "Rote",
            "noun",
            morph={"gender": "f", "adjectival": True},
            glosses=["female Red (communist)"],
            all_sense_tags=["adjectival", "feminine"],
        ),
        # Non-adjectival regular feminine -e noun MUST stay!
        _make_entry(
            "Schule",
            "noun",
            morph={"gender": "f", "plural": "Schulen"},
            glosses=["school"],
        ),
    ]
    form_ofs = [
        ("Deutschen", "Deutscher", "noun", ["plural"], False),
        ("Verletzten", "Verletzter", "noun", ["plural"], False),
    ]
    wiki = _create_synthetic_wiki_db(tmp_path / "wiki.db", entries, form_ofs)
    leip = _write_leipzig(
        tmp_path / "leip.txt",
        {
            "Deutsche": 3000,
            "Deutschen": 4000,
            "Deutscher": 400,
            "Verletzte": 1200,
            "Verletzten": 800,
            "Verletzter": 100,
            "Rote": 1500,
            "Schule": 2000,
        },
    )
    try:
        lex = build_lexicon(wiki, [(leip, 1.0)], target_size=10)
    finally:
        wiki.close()
    lemmas = {x.lemma for x in lex}
    assert "Deutsche" not in lemmas
    assert "Verletzte" not in lemmas
    assert "Rote" not in lemmas
    assert "Deutscher" in lemmas
    assert "Verletzter" in lemmas
    assert "Schule" in lemmas


def test_f09_f22_4_case_preserving_multitarget_split_and_symmetric_p_other_no_zero_resurrection(
    tmp_path: Path,
) -> None:
    """F09 + F22#4: verbracht->verbringen (not verbrechen), fällt->fallen (not fällen), no polen/firmen/stunden leaks."""
    entries = [
        _make_entry(
            "verbringen",
            "verb",
            morph={"separable": False},
            glosses=["to spend (time)"],
        ),
        _make_entry(
            "verbrechen",
            "verb",
            morph={"separable": False},
            glosses=["to commit (a crime)"],
        ),
        _make_entry("Verbrechen", "noun", morph={"gender": "n"}, glosses=["crime"]),
        _make_entry("fallen", "verb", morph={"separable": False}, glosses=["to fall"]),
        _make_entry(
            "fällen", "verb", morph={"separable": False}, glosses=["to fell (a tree)"]
        ),
        _make_entry(
            "polen", "verb", morph={"separable": False}, glosses=["to polarize"]
        ),
        _make_entry("Polen", "name", morph={}, glosses=["Poland"]),
        _make_entry(
            "firmen",
            "verb",
            morph={"separable": False},
            glosses=["to confirm (Catholic)"],
        ),
        _make_entry(
            "Firma",
            "noun",
            morph={"gender": "f", "plural": "Firmen"},
            glosses=["company, firm"],
        ),
        _make_entry(
            "stunden", "verb", morph={"separable": False}, glosses=["to defer payment"]
        ),
        _make_entry(
            "Stunde",
            "noun",
            morph={"gender": "f", "plural": "Stunden"},
            glosses=["hour"],
        ),
        _make_entry("Haus", "noun", morph={"gender": "n"}, glosses=["house"]),
    ]
    form_ofs = [
        ("verbracht", "verbringen", "verb", ["past", "participle"], False),
        ("verbracht", "verbrechen", "verb", ["past", "participle"], False),
        ("fällt", "fallen", "verb", ["third-person", "present"], False),
        ("fällt", "fällen", "verb", ["third-person", "present"], False),
        ("Firmen", "Firma", "noun", ["plural"], False),
        ("Stunden", "Stunde", "noun", ["plural"], False),
    ]
    wiki = _create_synthetic_wiki_db(tmp_path / "wiki.db", entries, form_ofs)
    leip = _write_leipzig(
        tmp_path / "leip.txt",
        {
            "Haus": 5000,
            "Verbrechen": 2000,
            "verbringen": 1200,
            "verbracht": 1500,
            # verbrechen has 0 raw lowercase occurrences!
            "fallen": 2000,
            "fällt": 5000,
            "fällen": 5,
            "Polen": 5000,
            # polen has 0 raw lowercase occurrences!
            "Firma": 2000,
            "Firmen": 4000,
            # firmen has 0 raw lowercase occurrences!
            "Stunde": 2000,
            "Stunden": 6000,
            "stunden": 2,  # tiny lowercase vs massive Stunden!
        },
    )
    try:
        lex = build_lexicon(wiki, [(leip, 1.0)], target_size=6)
    finally:
        wiki.close()
    lemmas = [x.lemma for x in lex]
    assert "verbringen" in lemmas
    assert "fallen" in lemmas
    assert "Firma" in lemmas
    assert "Stunde" in lemmas
    for ghost in ("polen", "firmen", "verbrechen", "stunden", "fällen"):
        assert ghost not in lemmas, (
            f"Ghost/inflated verb {ghost} should not rank in top 6: {lemmas}"
        )


def test_f10_pass2_sentence_initial_folding_rescues_hallo_and_nein_blocks_spurious_nouns(
    tmp_path: Path,
) -> None:
    """F10: Hallo->hallo, Nein->nein, Zwei->zwei fold to lowercase; Somit/Leider/Hallo/Heute/Werden/Haben dropped."""
    entries = [
        _make_entry("hallo", "intj", morph={}, glosses=["hello"]),
        _make_entry("Hallo", "noun", morph={"gender": "n"}, glosses=["hullabaloo"]),
        _make_entry("nein", "intj", morph={}, glosses=["no"]),
        _make_entry("somit", "adv", morph={}, glosses=["thus, consequently"]),
        _make_entry(
            "Somit", "noun", morph={"gender": "m"}, glosses=["somite (embryology)"]
        ),
        _make_entry("leider", "adv", morph={}, glosses=["unfortunately"]),
        _make_entry("Leider", "noun", morph={"gender": "m"}, glosses=["sufferer"]),
        _make_entry("zwei", "num", morph={}, glosses=["two"]),
        _make_entry("Zwei", "noun", morph={"gender": "f"}, glosses=["the number two"]),
        _make_entry(
            "werden", "verb", morph={"separable": False}, glosses=["to become"]
        ),
        _make_entry("Werden", "noun", morph={"gender": "n"}, glosses=["becoming"]),
        _make_entry("Sie", "pron", morph={}, glosses=["you (formal)"]),
        _make_entry("sie", "pron", morph={}, glosses=["she, they"]),
        _make_entry("Ihr", "det", morph={}, glosses=["your (formal)"]),
        _make_entry("ihr", "pron", morph={}, glosses=["you (plural)"]),
    ]
    wiki = _create_synthetic_wiki_db(tmp_path / "wiki.db", entries)
    leip = _write_leipzig(
        tmp_path / "leip.txt",
        {
            "Hallo": 1800,
            "hallo": 30,
            "Nein": 6200,
            "nein": 480,
            "Somit": 600,
            "somit": 900,
            "Leider": 700,
            "leider": 1400,
            "Zwei": 1500,
            "zwei": 4000,
            "Werden": 800,
            "werden": 10000,
            "Sie": 8000,
            "sie": 12000,
            "Ihr": 5000,
            "ihr": 6000,
        },
    )
    try:
        lex = build_lexicon(wiki, [(leip, 1.0)], target_size=20)
    finally:
        wiki.close()
    by_lemma = {x.lemma: x for x in lex}
    assert "hallo" in by_lemma and by_lemma["hallo"].pos == "intj"
    assert "Hallo" not in by_lemma
    assert "nein" in by_lemma and by_lemma["nein"].pos == "intj"
    assert "Somit" not in by_lemma and "somit" in by_lemma
    assert "Leider" not in by_lemma and "leider" in by_lemma
    assert "Zwei" not in by_lemma and "zwei" in by_lemma
    assert "Werden" not in by_lemma and "werden" in by_lemma
    assert "Sie" in by_lemma and "Ihr" in by_lemma


def test_f11_narrowed_participial_filter_keeps_weiss_schlicht_gerecht_lexicalized_drops_passiert_galt(
    tmp_path: Path,
) -> None:
    """F11: Keep weiß, schlicht, gerecht, getrennt, besetzt; drop non-lexicalized passiert and non-attributive galt."""
    entries = [
        _make_entry("weiß", "adj", morph={}, glosses=["white"]),
        _make_entry(
            "weißen", "verb", morph={"separable": False}, glosses=["to whiten"]
        ),
        _make_entry("schlicht", "adj", morph={}, glosses=["plain, simple"]),
        _make_entry(
            "schleichen", "verb", morph={"separable": False}, glosses=["to sneak"]
        ),
        _make_entry(
            "gerecht", "adj", morph={"comparative": "gerechter"}, glosses=["just, fair"]
        ),
        _make_entry("rechen", "verb", morph={"separable": False}, glosses=["to rake"]),
        _make_entry("getrennt", "adj", morph={}, glosses=["separate, separated"]),
        _make_entry(
            "trennen", "verb", morph={"separable": False}, glosses=["to separate"]
        ),
        _make_entry("besetzt", "adj", morph={}, glosses=["occupied, busy"]),
        _make_entry(
            "besetzen", "verb", morph={"separable": False}, glosses=["to occupy"]
        ),
        _make_entry("passiert", "adj", morph={}, glosses=["sieved, strained"]),
        _make_entry(
            "passieren", "verb", morph={"separable": False}, glosses=["to happen"]
        ),
        _make_entry("galt", "adj", morph={}, glosses=["non-milch"]),
        _make_entry(
            "gelten",
            "verb",
            morph={"separable": False},
            glosses=["to apply, to be valid"],
        ),
    ]
    form_ofs = [
        ("weiß", "weißen", "verb", ["second-person", "singular", "imperative"], False),
        (
            "schlicht",
            "schleichen",
            "verb",
            ["second-person", "plural", "preterite"],
            False,
        ),
        ("gerecht", "rechen", "verb", ["past", "participle"], False),
        ("getrennt", "trennen", "verb", ["past", "participle"], False),
        ("besetzt", "besetzen", "verb", ["past", "participle"], False),
        ("passiert", "passieren", "verb", ["past", "participle"], False),
        (
            "galt",
            "gelten",
            "verb",
            ["first-person", "third-person", "preterite"],
            False,
        ),
    ]
    wiki = _create_synthetic_wiki_db(tmp_path / "wiki.db", entries, form_ofs)
    leip = _write_leipzig(
        tmp_path / "leip.txt",
        {
            "weiß": 3000,
            "weiße": 1200,
            "schlicht": 800,
            "schlichte": 400,
            "schlichten": 400,
            "schleichen": 200,
            "gerecht": 1000,
            "gerechte": 400,
            "rechen": 5,
            "getrennt": 900,
            "trennen": 1200,
            "besetzt": 850,
            "besetzen": 1000,
            "passiert": 2500,
            "passieren": 3000,
            "galt": 2000,
            "gelten": 3500,
        },
    )
    try:
        lex = build_lexicon(wiki, [(leip, 1.0)], target_size=20)
    finally:
        wiki.close()
    lemmas = {x.lemma for x in lex}
    for kept in ("weiß", "schlicht", "gerecht", "getrennt", "besetzt"):
        assert kept in lemmas, (
            f"Adjective {kept} must NOT be dropped by participial filter"
        )
    for dropped in ("passiert", "galt"):
        assert dropped not in lemmas, (
            f"Verb form homograph {dropped} must be filtered and folded"
        )


def test_f22_2_force_fold_inflections_complete_and_preserves_meinen(
    tmp_path: Path,
) -> None:
    """F22#2: Complete closed-class folding (habe, wirst, deren, wen, Ihre, eure, einigen) while preserving meinen."""
    entries = [
        _make_entry("haben", "verb", morph={"separable": False}, glosses=["to have"]),
        _make_entry("sein", "verb", morph={"separable": False}, glosses=["to be"]),
        _make_entry(
            "werden", "verb", morph={"separable": False}, glosses=["to become"]
        ),
        _make_entry("der", "article", morph={}, glosses=["the"]),
        _make_entry("wer", "pron", morph={}, glosses=["who"]),
        _make_entry("Ihr", "det", morph={}, glosses=["your (formal)"]),
        _make_entry("euer", "det", morph={}, glosses=["your (plural)"]),
        _make_entry("einig", "pron", morph={}, glosses=["some, a few"]),
        _make_entry(
            "meinen", "verb", morph={"separable": False}, glosses=["to mean, to think"]
        ),
    ]
    wiki = _create_synthetic_wiki_db(tmp_path / "wiki.db", entries)
    leip = _write_leipzig(
        tmp_path / "leip.txt",
        {
            "habe": 5000,
            "hast": 2000,
            "warst": 500,
            "wirst": 800,
            "deren": 2000,
            "wen": 800,
            "Ihre": 3000,
            "eure": 600,
            "einigen": 1500,
            "meinen": 2500,
        },
    )
    try:
        lex = build_lexicon(wiki, [(leip, 1.0)], target_size=20)
    finally:
        wiki.close()
    lemmas = {x.lemma for x in lex}
    assert "meinen" in lemmas, "meinen (verb 'to mean') must NOT be force-folded"
    for target in ("haben", "sein", "werden", "der", "wer", "Ihr", "euer", "einige"):
        assert target in lemmas, (
            f"Folded base {target} must receive frequency and enter lexicon"
        )


# ---------------------------------------------------------------------------
# Slice 5: F13 (All 11 Closed A1 Sets), Q2 / F22#7 (Separable Verbs), F14 (Goethe Fixture & Output JSON)
# ---------------------------------------------------------------------------


def test_f13_all_11_closed_a1_sets_guaranteed_with_correct_pos(tmp_path: Path) -> None:
    """F13: 100% coverage & exact dominant POS of all 11 closed A1 sets even when news Leipzig undercounts numerals/colors."""
    closed_specs: list[tuple[str, str, dict[str, Any]]] = []
    # 1. 12 Months
    for m in [
        "Januar",
        "Februar",
        "März",
        "April",
        "Mai",
        "Juni",
        "Juli",
        "August",
        "September",
        "Oktober",
        "November",
        "Dezember",
    ]:
        closed_specs.append((m, "noun", {"gender": "m"}))
    # 2. 7 Weekdays
    for d in [
        "Montag",
        "Dienstag",
        "Mittwoch",
        "Donnerstag",
        "Freitag",
        "Samstag",
        "Sonntag",
    ]:
        closed_specs.append((d, "noun", {"gender": "m"}))
    # 3. 4 Seasons
    for s in ["Frühling", "Sommer", "Herbst", "Winter"]:
        closed_specs.append((s, "noun", {"gender": "m"}))
    # 4 & 5. Numbers 0-20 + tens + 100 + 1000
    for n in [
        "null",
        "eins",
        "zwei",
        "drei",
        "vier",
        "fünf",
        "sechs",
        "sieben",
        "acht",
        "neun",
        "zehn",
        "elf",
        "zwölf",
        "dreizehn",
        "vierzehn",
        "fünfzehn",
        "sechzehn",
        "siebzehn",
        "achtzehn",
        "neunzehn",
        "zwanzig",
        "dreißig",
        "vierzig",
        "fünfzig",
        "sechzig",
        "siebzig",
        "achtzig",
        "neunzig",
        "hundert",
        "tausend",
    ]:
        closed_specs.append((n, "num", {}))
    # 6. 11 Basic Colors
    for c in [
        "rot",
        "blau",
        "grün",
        "gelb",
        "schwarz",
        "weiß",
        "grau",
        "braun",
        "orange",
        "rosa",
        "lila",
    ]:
        closed_specs.append((c, "adj", {}))
    # 7. 2 Articles
    closed_specs.extend([("der", "article", {}), ("ein", "article", {})])
    # 8. 17 Core Pronouns
    for p in [
        "ich",
        "du",
        "er",
        "sie",
        "es",
        "wir",
        "ihr",
        "Sie",
        "man",
        "sich",
        "wer",
        "was",
        "jemand",
        "niemand",
        "etwas",
        "nichts",
        "alles",
    ]:
        closed_specs.append((p, "pron", {}))
    # 9. 14 Core Determiners (note: ihr/sein have dual POS in _DUAL_POS_LOWER, einige synthesized from einig)
    for det_w, det_pos in [
        ("kein", "pron"),
        ("mein", "det"),
        ("dein", "det"),
        ("sein", "det"),
        ("ihr", "det"),
        ("unser", "det"),
        ("euer", "det"),
        ("Ihr", "det"),
        ("dieser", "pron"),
        ("jeder", "det"),
        ("welcher", "det"),
        ("all", "det"),
        ("alle", "det"),
    ]:
        closed_specs.append((det_w, det_pos, {}))
    # Add einig|pron so einige synthesizes cleanly, plus sein|verb
    closed_specs.append(("einig", "pron", {}))
    closed_specs.append(("sein", "verb", {"separable": False}))
    # 10. 27 Core Prepositions
    for pr in [
        "in",
        "an",
        "auf",
        "mit",
        "von",
        "zu",
        "für",
        "über",
        "unter",
        "vor",
        "nach",
        "bei",
        "aus",
        "um",
        "durch",
        "gegen",
        "ohne",
        "bis",
        "seit",
        "während",
        "wegen",
        "trotz",
        "zwischen",
        "neben",
        "hinter",
        "ab",
        "entlang",
    ]:
        closed_specs.append((pr, "prep", {}))
    # 11. 6 Modal Verbs
    for mv in ["können", "müssen", "wollen", "sollen", "dürfen", "mögen"]:
        closed_specs.append((mv, "verb", {"separable": False}))

    entries = [
        _make_entry(w, pos, morph=morph, glosses=[f"gloss {w}"])
        for w, pos, morph in closed_specs
    ]
    # Add competing hijack POS entries for sieben/eins/null/ab/alle
    entries.extend(
        [
            _make_entry(
                "sieben", "verb", morph={"separable": False}, glosses=["to sift"]
            ),
            _make_entry("eins", "adv", morph={}, glosses=["in agreement"]),
            _make_entry("null", "adj", morph={}, glosses=["null, void"]),
            _make_entry("ab", "adj", morph={}, glosses=["off, detached"]),
            _make_entry("alle", "adj", morph={}, glosses=["finished; gone"]),
        ]
    )
    # Add 15 high-frequency real German filler nouns that would otherwise crowd out low-Leipzig numerals/colors
    leip_counts: dict[str, int] = {}
    filler_nouns = [
        "Protokoll",
        "Kommentar",
        "Ergebnis",
        "Vertrag",
        "Projekt",
        "System",
        "Programm",
        "Problem",
        "Bereich",
        "Beispiel",
        "Thema",
        "Kapitel",
        "Dokument",
        "Institut",
        "Material",
    ]
    for idx, filler in enumerate(filler_nouns):
        entries.append(
            _make_entry(
                filler, "noun", morph={"gender": "n"}, glosses=[f"filler {idx}"]
            )
        )
        leip_counts[filler] = 8000 - idx * 50

    for w, _, _ in closed_specs:
        # Simulate news corpora writing 13..90 as digits and sparse colors
        if w in {
            "dreizehn",
            "vierzehn",
            "fünfzehn",
            "sechzehn",
            "siebzehn",
            "achtzehn",
            "neunzehn",
            "dreißig",
            "vierzig",
            "fünfzig",
            "sechzig",
            "siebzig",
            "achtzig",
            "neunzig",
            "orange",
            "rosa",
            "lila",
        }:
            leip_counts[w] = 1
        else:
            leip_counts[w] = 500
    leip_counts["einige"] = 500

    wiki = _create_synthetic_wiki_db(tmp_path / "wiki.db", entries)
    leip = _write_leipzig(tmp_path / "leip.txt", leip_counts)
    # Target size tightly fits the closed sets + a few fillers, forcing floor protection to kick in
    target = len(closed_specs) + 2
    try:
        lex = build_lexicon(wiki, [(leip, 1.0)], target_size=target)
    finally:
        wiki.close()

    by_lemma: dict[str, set[str]] = {}
    for x in lex:
        by_lemma.setdefault(x.lemma, set()).add(x.pos)

    assert len(lex) == target
    for w, expected_pos, _ in closed_specs:
        if w == "einig":
            continue
        assert w in by_lemma, f"Closed A1 word {w} missing from lexicon"
        assert expected_pos in by_lemma[w], (
            f"Closed A1 word {w} has wrong POS {by_lemma[w]} (expected {expected_pos})"
        )
    assert "einige" in by_lemma and by_lemma["einige"] & {"det", "pron"}


def test_q2_f22_7_separable_verbs_promoted_including_fernsehen_despite_capitalized_infinitive(
    tmp_path: Path,
) -> None:
    """Q2 + F22#7: fernsehen|verb|sep & split separable verbs get split-clause compensation & beat news-only filler."""
    entries = [
        _make_entry(
            "fernsehen",
            "verb",
            morph={"separable": True, "sep_prefix": "fern", "sep_stem": "sehen"},
            glosses=["to watch television"],
        ),
        _make_entry("Fernsehen", "noun", morph={"gender": "n"}, glosses=["television"]),
        _make_entry(
            "aufmachen",
            "verb",
            morph={"separable": True, "sep_prefix": "auf", "sep_stem": "machen"},
            glosses=["to open"],
        ),
        _make_entry(
            "Protokoll", "noun", morph={"gender": "n"}, glosses=["protocol, minutes"]
        ),
        _make_entry("Haus", "noun", morph={"gender": "n"}, glosses=["house"]),
    ]
    wiki = _create_synthetic_wiki_db(tmp_path / "wiki.db", entries)
    # fernsehen has tiny unigram count because main clauses split ("ich sehe fern") and Fernsehen is huge!
    leip = _write_leipzig(
        tmp_path / "leip.txt",
        {
            "Haus": 5000,
            "Fernsehen": 4000,
            "Protokoll": 80,
            "fernsehen": 12,
            "aufmachen": 25,
        },
    )
    try:
        lex = build_lexicon(wiki, [(leip, 1.0)], target_size=4)
    finally:
        wiki.close()
    keys = {x.canonical_key for x in lex}
    assert "fernsehen|verb|sep" in keys, (
        f"fernsehen|verb|sep must enter Core Entries: {keys}"
    )
    assert "aufmachen|verb|sep" in keys, (
        f"aufmachen|verb|sep must enter Core Entries: {keys}"
    )
    fern = next(x for x in lex if x.canonical_key == "fernsehen|verb|sep")
    assert fern.word_sub == "fern·sehen"


def test_f14_goethe_fixture_overlap_and_atomic_json_output(tmp_path: Path) -> None:
    """F14: Representative Goethe A1+A2 fixture achieves >= 95% overlap and writes valid JSON output."""
    goethe_fixture = [
        ("Café", "noun", {"gender": "n"}),
        ("E-Mail", "noun", {"gender": "f"}),
        ("S-Bahn", "noun", {"gender": "f"}),
        ("T-Shirt", "noun", {"gender": "n"}),
        ("März", "noun", {"gender": "m"}),
        ("Mal", "noun", {"gender": "n"}),
        ("Ihr", "det", {}),
        ("weiß", "adj", {}),
        ("orange", "adj", {}),
        ("rosa", "adj", {}),
        ("lila", "adj", {}),
        (
            "fernsehen",
            "verb",
            {"separable": True, "sep_prefix": "fern", "sep_stem": "sehen"},
        ),
        (
            "aufmachen",
            "verb",
            {"separable": True, "sep_prefix": "auf", "sep_stem": "machen"},
        ),
        ("hallo", "intj", {}),
        ("nein", "intj", {}),
        ("ab", "prep", {}),
        ("sieben", "num", {}),
        ("eins", "num", {}),
        ("null", "num", {}),
        (
            "Beamter",
            "noun",
            {"gender": "m", "adjectival": True, "definite_nom": "der Beamte"},
        ),
    ]
    entries = [
        _make_entry(w, pos, morph=m, glosses=[f"meaning {w}"])
        for w, pos, m in goethe_fixture
    ]
    # Add contractions & extra words to exercise output formatting paths
    entries.append(_make_entry("im", "contraction", morph={}, glosses=["in the"]))
    wiki = _create_synthetic_wiki_db(tmp_path / "wiki.db", entries)
    counts = {w: 300 for w, _, _ in goethe_fixture}
    counts["Hallo"] = 1000
    counts["Nein"] = 1000
    counts["im"] = 2000
    leip = _write_leipzig(tmp_path / "leip.txt", counts)
    out_json = tmp_path / "out" / "lexicon_5000.json"
    try:
        lex = build_lexicon(
            wiki, [(leip, 1.0)], target_size=len(entries), output_path=out_json
        )
    finally:
        wiki.close()

    assert out_json.exists()
    raw_loaded = json.loads(out_json.read_text(encoding="utf-8"))
    assert len(raw_loaded) == len(lex)
    assert [x["rank"] for x in raw_loaded] == list(range(1, len(lex) + 1))
    assert LexiconEntry.from_dict(raw_loaded[0]) == lex[0]

    lemmas = {x.lemma for x in lex}
    hits = sum(1 for w, _, _ in goethe_fixture if w in lemmas)
    assert hits / len(goethe_fixture) >= 0.95
    im_entry = next(x for x in lex if x.lemma == "im")
    assert im_entry.word_sub == "in + dem"


def test_live_audit_edge_cases_calendar_genitive_predicative_and_sentence_initial_non_nouns(
    tmp_path: Path,
) -> None:
    """Regression tests for edge cases caught during live verification:
    - August/Sonntag/Herbst survive proper-name guard (not killed as surnames)
    - Eis (genitive of Ei), Westen (West/Weste), Reifen (Reif) survive noun-plural guard
    - lange (adv) and schade (predicative adj) and Bitte (noun) survive inflection/sentence-initial guards
    - woher is NOT penalized by sentence-initial Woher (which is not a noun/name in Wiktionary)
    - weißen (verb 'weißt' collides with wissen) and Zwecke (plural 'Zwecken' is dat.pl of Zweck) are blocked
    """
    entries = [
        _make_entry(
            "August", "name", morph={}, glosses=["a male given name", "a surname"]
        ),
        _make_entry(
            "August",
            "noun",
            morph={"gender": "m", "plural": "Auguste"},
            glosses=["August"],
        ),
        _make_entry("Sonntag", "name", morph={}, glosses=["a surname"]),
        _make_entry(
            "Sonntag",
            "noun",
            morph={"gender": "m", "plural": "Sonntage"},
            glosses=["Sunday"],
        ),
        _make_entry("Herbst", "name", morph={}, glosses=["a surname"]),
        _make_entry(
            "Herbst",
            "noun",
            morph={"gender": "m", "plural": "Herbste"},
            glosses=["autumn"],
        ),
        _make_entry(
            "Ei", "noun", morph={"gender": "n", "plural": "Eier"}, glosses=["egg"]
        ),
        _make_entry(
            "Eis",
            "noun",
            morph={"gender": "n", "plural": "Eis"},
            glosses=["ice, ice cream"],
        ),
        _make_entry(
            "Weste", "noun", morph={"gender": "f", "plural": "Westen"}, glosses=["vest"]
        ),
        _make_entry(
            "Westen",
            "noun",
            morph={"gender": "m", "uncountable": True},
            glosses=["west"],
        ),
        _make_entry("lang", "adj", morph={}, glosses=["long"]),
        _make_entry("lange", "adv", morph={}, glosses=["for a long time"]),
        _make_entry("schaden", "verb", morph={"separable": False}, glosses=["to harm"]),
        _make_entry(
            "schade",
            "adj",
            morph={},
            all_sense_tags=["indeclinable", "predicative"],
            glosses=["a pity, a shame"],
        ),
        _make_entry(
            "Bitte",
            "noun",
            morph={"gender": "f", "plural": "Bitten"},
            glosses=["request"],
        ),
        _make_entry("bitte", "adv", morph={}, glosses=["please"]),
        _make_entry("woher", "adv", morph={}, glosses=["from where"]),
        _make_entry("weiß", "adj", morph={}, glosses=["white"]),
        _make_entry("wissen", "verb", morph={"separable": False}, glosses=["to know"]),
        _make_entry(
            "weißen",
            "verb",
            morph={
                "separable": False,
                "present": {"er": "weißt", "du": "weißt", "ich": "weiße"},
                "preterite": "weißte",
            },
            glosses=["to whiten"],
        ),
        _make_entry(
            "Zweck",
            "noun",
            morph={"gender": "m", "plural": "Zwecke"},
            glosses=["purpose"],
        ),
        _make_entry(
            "Zwecke",
            "noun",
            morph={"gender": "f", "plural": "Zwecken"},
            glosses=["thumbtack"],
        ),
    ]
    form_ofs = [
        ("Eis", "Ei", "noun", ["genitive", "singular"], False),
        ("Westen", "Weste", "noun", ["plural"], False),
        ("lange", "lang", "adj", ["accusative", "feminine"], False),
        ("schade", "schaden", "verb", ["first-person", "imperative"], False),
        ("weißen", "weiß", "adj", ["inflection", "plural"], False),
        ("weißt", "wissen", "verb", ["second-person", "singular", "present"], False),
        ("Zwecke", "Zweck", "noun", ["plural"], False),
        ("Zwecken", "Zweck", "noun", ["dative", "plural"], False),
    ]
    wiki = _create_synthetic_wiki_db(tmp_path / "wiki.db", entries, form_ofs)
    leip = _write_leipzig(
        tmp_path / "leip.txt",
        {
            "August": 2000,
            "Sonntag": 2500,
            "Herbst": 1000,
            "Ei": 500,
            "Eis": 1500,
            "Weste": 50,
            "Westen": 2000,
            "lang": 3000,
            "lange": 4000,
            "schaden": 600,
            "schade": 800,
            "Bitte": 1200,
            "Bitten": 200,
            "bitte": 2500,
            "Woher": 2800,
            "woher": 700,
            "weiß": 3000,
            "weißen": 1500,
            "weißt": 2000,
            "wissen": 4000,
            "Zweck": 1500,
            "Zwecke": 800,
            "Zwecken": 600,
        },
    )
    try:
        lex = build_lexicon(wiki, [(leip, 1.0)], target_size=30)
    finally:
        wiki.close()
    lemmas = {x.lemma for x in lex}
    for kept in (
        "August",
        "Sonntag",
        "Herbst",
        "Eis",
        "Westen",
        "lange",
        "schade",
        "Bitte",
        "woher",
    ):
        assert kept in lemmas, f"{kept} must survive into lexicon"
    for blocked in ("weißen", "Zwecke"):
        assert blocked not in lemmas, f"{blocked} must be filtered out"


def test_edge_branches_leipzig_parsing_vulgar_exemptions_swiss_ss_guard_and_everyday_floor(
    tmp_path: Path,
) -> None:
    """Cover malformed Leipzig lines, benign vulgarity exemptions, invalid entry branches, Swiss ss guard, and everyday floor."""
    # Malformed Leipzig lines (short line, non-integer count, zero count, empty file)
    bad_leip = tmp_path / "bad.txt"
    bad_leip.write_text(
        "short\n1\tHaus\tabc\n2\tHaus\t0\n3\tHaus\t10\n", encoding="utf-8"
    )
    empty_leip = tmp_path / "empty.txt"
    empty_leip.write_text("", encoding="utf-8")
    probs = load_leipzig_frequencies([(bad_leip, 0.5), (empty_leip, 0.5)])
    assert probs == {"Haus": 0.5}

    # _is_valid_learner_entry edge rejections
    assert not _is_valid_learner_entry(_make_entry("1bad", "noun"))
    assert not _is_valid_learner_entry(_make_entry("Haus", "noun", is_archaic=True))
    assert not _is_valid_learner_entry(
        _make_entry("Haus", "noun", is_inflection_only=True)
    )
    assert not _is_valid_learner_entry(_make_entry("Haus", "symbol"))
    assert not _is_valid_learner_entry(
        _make_entry("haus", "noun", morph={"gender": "n"})
    )
    assert not _is_valid_learner_entry(_make_entry("Haus", "noun", morph={}))
    assert not _is_valid_learner_entry(_make_entry("Schnell", "adj", morph={}))

    # Benign vs vulgar exemptions (rooster/cock, horny plate/horny, thorn prick/prick)
    rooster = _make_entry(
        "Hahn",
        "noun",
        morph={"gender": "m"},
        glosses=["rooster, cock", "cock (vulgar)"],
    )
    assert _select_entries_for_surface("Hahn", [rooster])[0].glosses == [
        "rooster, cock"
    ]
    horn = _make_entry(
        "Horn",
        "noun",
        morph={"gender": "n"},
        glosses=["horny plate", "horny (aroused)"],
    )
    assert _select_entries_for_surface("Horn", [horn])[0].glosses == ["horny plate"]
    stich = _make_entry(
        "Stich",
        "noun",
        morph={"gender": "m"},
        glosses=["prick (with a thorn)", "prick, jerk"],
    )
    assert _select_entries_for_surface("Stich", [stich])[0].glosses == [
        "prick (with a thorn)"
    ]

    # Swiss ss -> ß guard in build_lexicon + _EVERYDAY_LEARNER_CORE promotion + einige fallback from inflected entry
    entries = [
        _make_entry("Größe", "noun", morph={"gender": "f"}, glosses=["size, height"]),
        _make_entry(
            "Grösse",
            "noun",
            morph={"gender": "f"},
            glosses=["Switzerland and Liechtenstein standard spelling of Größe"],
            all_sense_tags=["alt-of"],
            has_clean_bundesdeutsch_sense=True,
        ),
        _make_entry(
            "einige", "pron", morph={}, glosses=["plural"], is_inflection_only=True
        ),
        _make_entry("Banane", "noun", morph={"gender": "f"}, glosses=["banana"]),
        _make_entry("Haus", "noun", morph={"gender": "n"}, glosses=["house"]),
        _make_entry("Protokoll", "noun", morph={"gender": "n"}, glosses=["protocol"]),
        _make_entry("Kommentar", "noun", morph={"gender": "m"}, glosses=["comment"]),
    ]
    wiki = _create_synthetic_wiki_db(tmp_path / "wiki.db", entries)
    leip = _write_leipzig(
        tmp_path / "leip.txt",
        {
            "Haus": 5000,
            "Protokoll": 4000,
            "Kommentar": 3000,
            "Größe": 2000,
            "Grösse": 2000,
            "Banane": 1,
            "einige": 100,
        },
    )
    try:
        lex = build_lexicon(wiki, [(leip, 1.0)], target_size=4)
    finally:
        wiki.close()
    lemmas = {x.lemma for x in lex}
    assert "Grösse" not in lemmas
    assert "Größe" in lemmas
    assert "Banane" in lemmas
    assert "einige" in lemmas


def test_ticket20_beginner_core_pos_and_gender_fixes() -> None:
    """Ticket #20 Consensus Diagnosis: Euro|noun|m, wo|adv|, allein|adv|, gerne|adv|."""
    # Euro: masculine currency (der Euro) beats feminine UEFA championship (die Euro)
    euro_sel = _select_entries_for_surface(
        "Euro",
        [
            _make_entry(
                "Euro",
                "noun",
                morph={"gender": "f", "uncountable": True},
                glosses=["Euro (UEFA European Football Championship)"],
                all_sense_tags=["feminine", "no-plural"],
            ),
            _make_entry(
                "Euro",
                "noun",
                morph={"gender": "m", "plural": "Euro"},
                glosses=["euro (currency)"],
                all_sense_tags=["masculine", "strong"],
            ),
        ],
    )
    assert len(euro_sel) == 1
    assert euro_sel[0].pos == "noun"
    assert euro_sel[0].disambiguator == "m"
    assert "currency" in euro_sel[0].glosses[0].lower()

    # wo: adverb ("where") beats colloquial conjunction ("when")
    wo_sel = _select_entries_for_surface(
        "wo",
        [
            _make_entry(
                "wo",
                "conj",
                morph={},
                glosses=["when"],
                all_sense_tags=["colloquial"],
            ),
            _make_entry(
                "wo",
                "adv",
                morph={},
                glosses=["where (at what place)", "where (at or in which place)"],
            ),
        ],
    )
    assert len(wo_sel) == 1
    assert wo_sel[0].pos == "adv"
    assert "where" in wo_sel[0].glosses[0].lower()

    # allein: adverb ("alone") beats conjunction ("only, but") and adjective
    allein_sel = _select_entries_for_surface(
        "allein",
        [
            _make_entry(
                "allein",
                "conj",
                morph={},
                glosses=["only, but"],
                all_sense_tags=["coordinating"],
            ),
            _make_entry(
                "allein",
                "adj",
                morph={},
                glosses=["alone"],
                all_sense_tags=["indeclinable", "predicative"],
            ),
            _make_entry(
                "allein",
                "adv",
                morph={},
                glosses=["alone", "only"],
            ),
        ],
    )
    assert len(allein_sel) == 1
    assert allein_sel[0].pos == "adv"
    assert "alone" in allein_sel[0].glosses[0].lower()

    # gerne: adverb ("gladly") beats interjection ("you're welcome"), even when Wiktionary tags it alt-of gern
    gerne_adv = _make_entry(
        "gerne",
        "adv",
        morph={},
        glosses=["alternative form of gern. (Both are roughly equally frequent.)"],
        all_sense_tags=["alt-of", "alternative"],
    )
    gerne_intj = _make_entry(
        "gerne",
        "intj",
        morph={},
        glosses=["don't mention it, not at all, you're welcome"],
    )
    assert _is_valid_learner_entry(gerne_adv)
    gerne_sel = _select_entries_for_surface("gerne", [gerne_intj, gerne_adv])
    assert len(gerne_sel) == 1
    assert gerne_sel[0].pos == "adv"
    assert "gladly" in gerne_sel[0].glosses[0].lower()
