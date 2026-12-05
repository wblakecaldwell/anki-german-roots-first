"""Offline unit tests for LLM enrichment QA gates, etymology resolution, disambiguation, and YAML writes."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

import anki_german.enrich as enrich_mod
from anki_german.enrich import (
    _RESPONSE_SCHEMA,
    SYSTEM_PROMPT,
    ContentResult,
    _clean_etym_text,
    _deterministic_disambig_hint,
    _verify_mnemonic,
    find_synonym_clusters,
    generate_disambig_hints,
    generate_item_content,
    planned_item_to_card,
    resolve_etymology_context,
    strip_control_chars,
    validate_disambig_hint,
    verify_classroom_safe,
    verify_example_de,
    verify_example_en,
    verify_quote,
    verify_story,
    verify_us_english,
)
from anki_german.order import PlannedItem
from anki_german.store import validate_card


def _make_item(
    *,
    lemma: str,
    pos: str = "noun",
    disambiguator: str = "",
    position: int = 600,
    freq_rank: int | None = 600,
    morph: dict[str, Any] | None = None,
    glosses: list[str] | None = None,
    etymology_text: str = "",
    kind: str = "simple",
    make_prod: bool = True,
    lexical_parts: list[dict[str, Any]] | None = None,
    bound_affixes: list[str] | None = None,
) -> PlannedItem:
    m = dict(morph or {})
    article = m.get("article") or (
        {"m": "der", "f": "die", "n": "das"}.get(disambiguator, "")
        if pos == "noun"
        else ""
    )
    display_word = f"{article} {lemma}".strip() if pos == "noun" and article else lemma
    return PlannedItem(
        position=position,
        canonical_key=f"{lemma}|{pos}|{disambiguator}",
        lemma=lemma,
        pos=pos,
        disambiguator=disambiguator,
        origin="core",
        freq_rank=freq_rank,
        zipf=4.5,
        display_word=display_word,
        tts_word=display_word,
        word_sub="",
        ipa="",
        glosses=list(glosses or []),
        morph=m,
        grammar_html="",
        etymology_text=etymology_text,
        make_prod=make_prod,
        kind=kind,
        template_name="",
        lexical_parts=list(lexical_parts or []),
        bound_affixes=list(bound_affixes or []),
    )


@dataclass
class _FakeWikiEntry:
    word: str
    pos: str
    glosses: list[str] = field(default_factory=list)
    etymology_text: str = ""
    morph: dict[str, Any] = field(default_factory=dict)


class _FakeWiki:
    def __init__(
        self,
        entries: dict[str, list[_FakeWikiEntry]] | None = None,
        forms: dict[str, set[str]] | None = None,
    ) -> None:
        self._entries = entries or {}
        self._forms = forms or {}

    def lookup_exact(
        self, word: str, *, include_inflections: bool = False
    ) -> list[_FakeWikiEntry]:
        return list(self._entries.get(word, []))

    def lookup(
        self, word: str, *, include_inflections: bool = False
    ) -> list[_FakeWikiEntry]:
        if word in self._entries:
            return list(self._entries[word])
        low = word.lower()
        out: list[_FakeWikiEntry] = []
        for k, v in self._entries.items():
            if k.lower() == low:
                out.extend(v)
        return out

    def get_forms_for_lemma(self, lemma: str) -> set[str]:
        return set(self._forms.get(lemma, set()))


# ---------------------------------------------------------------------------
# Slice 1: SYSTEM_PROMPT, Control Chars, US English & Classroom-Safe (PG)
# ---------------------------------------------------------------------------


class TestSystemPromptContract:
    def test_enforces_us_english_and_classroom_safe_pg(self) -> None:
        assert re.search(r"\b(?:US English|American English)\b", SYSTEM_PROMPT)
        assert re.search(r"\bClassroom-Safe\b", SYSTEM_PROMPT)
        assert re.search(r"\bPG\b", SYSTEM_PROMPT)

    def test_enforces_story_limits_markdown_ban_and_excluded_root_structure(
        self,
    ) -> None:
        assert "1-to-3 sentence" not in SYSTEM_PROMPT
        assert "1-2" in SYSTEM_PROMPT or "1–2" in SYSTEM_PROMPT
        assert "40 words" in SYSTEM_PROMPT
        assert re.search(r"\bmarkdown\b", SYSTEM_PROMPT, re.IGNORECASE)
        assert re.search(r"Excluded Root", SYSTEM_PROMPT, re.IGNORECASE)
        assert "**" in SYSTEM_PROMPT

    def test_requests_six_core_lexicography_keys_without_mnemonic(self) -> None:
        expected_keys = {
            "definition",
            "example_de",
            "example_en",
            "word_sub_hint",
            "story",
            "story_source",
        }
        assert "6 string keys" in SYSTEM_PROMPT
        assert "7 string keys" not in SYSTEM_PROMPT
        assert '"mnemonic"' not in SYSTEM_PROMPT
        schema = _RESPONSE_SCHEMA["json_schema"]["schema"]
        assert set(schema["properties"].keys()) == expected_keys
        assert set(schema["required"]) == expected_keys
        assert "mnemonic" not in schema["properties"]
        assert "mnemonic" not in schema["required"]


class TestStripControlChars:
    def test_strips_ascii_del_and_low_control_chars_while_preserving_german(
        self,
    ) -> None:
        raw = "Die Maß\x7fnahme\x00 ist\x07 schön —\tund klar."
        cleaned = strip_control_chars(raw)
        assert "\x7f" not in cleaned
        assert "\x00" not in cleaned
        assert "\x07" not in cleaned
        assert "Maßnahme" in cleaned
        assert "schön" in cleaned


class TestVerifyUsEnglish:
    @pytest.mark.parametrize(
        ("field", "text"),
        [
            ("definition", "flavour, taste"),
            ("definition", "defence, protection"),
            ("example_en", "Our neighbour has a cosy house."),
            ("example_en", "The flight was cancelled due to grey clouds."),
            ("example_en", "We bought one litre of milk."),
            ("definition", "storey, floor"),
            ("definition", "tyre"),
            ("definition", "catalogue"),
            ("definition", "offence, crime"),
            ("definition", "behaviour"),
            ("definition", "judgement"),
            ("example_en", "He is a frequent traveller."),
            ("definition", "combatting crime"),
            ("mnemonic", "One per cent of a thousand."),
            ("disambig_hint", "fencing with sabres"),
            ("story", "From the old word for honour."),
        ],
    )
    def test_rejects_strict_uk_spellings(self, field: str, text: str) -> None:
        ok, reason = verify_us_english(text, field=field)
        assert not ok, f"Expected UK spelling rejection for {text!r}"
        assert "uk_spelling" in reason

    @pytest.mark.parametrize(
        ("field", "text"),
        [
            ("definition", "grammar school"),
            ("definition", "petrol, fuel"),
            ("definition", "lorry, truck"),
            ("definition", "bloke, guy"),
            ("example_en", "We drove fast on the motorway."),
            ("example_en", "These trousers fit well."),
            ("definition", "rubbish, nonsense"),
            ("example_en", "Fancy a beer at the bar?"),
            ("definition", "high street"),
            ("example_en", "I forgot my mobile phone at home."),
            ("definition", "tent, marquee"),
            ("example_en", "The angry fans storm the pitch."),
            ("definition", "to rent, to hire"),
            ("definition", "apartment, flat"),
            ("definition", "elevator, lift"),
            ("example_en", "The kids look forward to the holidays."),
            ("example_en", "He is a famous football player."),
            ("example_en", "She is studying biology at university."),
            ("example_en", "The child is greedy for sweets."),
            ("example_en", "Please turn off the tap."),
            ("example_en", "Throw the waste into the bin."),
            ("definition", "timetable, schedule"),
            ("example_en", "Excuse me, where is the toilet?"),
            ("definition", "line, queue"),
            ("disambig_hint", "the noun (e.g., a full stop)"),
            ("disambig_hint", "to hire/lease"),
        ],
    )
    def test_rejects_clear_uk_idioms(self, field: str, text: str) -> None:
        ok, reason = verify_us_english(text, field=field)
        assert not ok, f"Expected UK idiom rejection for {text!r}"
        assert "uk_idiom" in reason

    @pytest.mark.parametrize(
        ("field", "text"),
        [
            # F02b Do-Not-Overcorrect guardrails: US-acceptable variants
            ("example_en", "We went to the cinema in autumn."),
            ("example_en", "He walked towards the railway station afterwards."),
            ("example_en", "Take the tram to the pub on the ground floor."),
            ("example_en", "She put the parcel in the cupboard."),
            ("example_en", "The dialogue at the archaeological site was fascinating."),
            (
                "example_en",
                "He ordered a glass of whisky and a banknote changed hands.",
            ),
            ("definition", "backpack, rucksack"),
            ("definition", "friend, mate"),
            ("definition", "axe, hatchet"),
            # Story foreign-citation exemptions
            ("story", "Borrowed from French organisation, meaning structured body."),
            ("story", "Related to Greek analyse (breaking apart into parts)."),
            # Clean US English
            ("example_en", "The flavor of this gray soup is great for our neighbor."),
            ("example_en", "She plays soccer during summer vacation."),
        ],
    )
    def test_preserves_us_acceptable_variants_and_story_citations(
        self, field: str, text: str
    ) -> None:
        ok, reason = verify_us_english(text, field=field)
        assert ok, f"Should allow US-acceptable text {text!r}, got {reason}"


class TestVerifyClassroomSafe:
    @pytest.mark.parametrize(
        ("definition", "example_de", "example_en"),
        [
            (
                "penis, cock",
                "Er hat einen riesigen **Johannes**.",
                "He has a huge cock.",
            ),
            ("nonsense", "Das ist doch totaler **Mist**!", "That is total bullshit!"),
            ("sexual intercourse", "Sie haben **Sex**.", "They are having sex."),
            (
                "to rape",
                "Der Täter versuchte, die Frau zu **vergewaltigen**.",
                "The perpetrator attempted to rape the woman.",
            ),
            (
                "suicide",
                "Die Polizei untersuchte den Fall von **Selbstmord**.",
                "The police investigated the case of suicide.",
            ),
            (
                "to shoot dead",
                "Der Soldat **erschoss** den Feind im Kampf.",
                "The soldier shot the enemy dead in battle.",
            ),
            (
                "president",
                "Olaf Scholz und **Trump** trafen sich.",
                "Olaf Scholz and Trump met.",
            ),
            (
                "party",
                "Die **SPD** und die CDU diskutieren.",
                "The SPD and CDU are debating.",
            ),
        ],
    )
    def test_rejects_clear_pg_and_politician_violations(
        self, definition: str, example_de: str, example_en: str
    ) -> None:
        ok, reason = verify_classroom_safe(definition, example_de, example_en)
        assert not ok, f"Expected PG failure for {example_en!r}"
        assert reason.startswith("pg_")

    @pytest.mark.parametrize(
        ("definition", "example_de", "example_en"),
        [
            # F03b Do-Not-Overcorrect guardrails: neutral historical/clinical/everyday vocabulary
            (
                "Holocaust",
                "Im Unterricht sprechen wir über den **Holocaust**.",
                "In class we talk about the Holocaust.",
            ),
            (
                "naked",
                "Das Baby liegt **nackt** auf der Decke.",
                "The baby is lying naked on the blanket.",
            ),
            (
                "to breastfeed",
                "Die Mutter **stillt** ihr Baby.",
                "The mother breastfeeds her baby.",
            ),
            (
                "hell",
                "Das Wetter war heute die **Hölle**.",
                "The weather was hell today.",
            ),
            (
                "hostage",
                "Die Polizei befreite die **Geisel** sicher.",
                "The police safely freed the hostage.",
            ),
            (
                "snout, mouth (animal)",
                "Der Hund öffnet sein **Maul**.",
                "The dog opens its mouth.",
            ),
            (
                "racism",
                "**Rassismus** hat hier keinen Platz.",
                "Racism has no place here.",
            ),
            (
                "sex, biological sex",
                "Das Wort **Sex** stammt aus dem Englischen.",
                "The word sex comes from English.",
            ),
        ],
    )
    def test_preserves_neutral_historical_clinical_and_everyday_cards(
        self, definition: str, example_de: str, example_en: str
    ) -> None:
        ok, reason = verify_classroom_safe(definition, example_de, example_en)
        assert ok, f"Should allow neutral card {example_en!r}, got {reason}"

    def test_checks_optional_hook_vivid_and_hook_gender_lanes(self) -> None:
        ok_clean, _ = verify_classroom_safe(
            "house",
            "Das **Haus** ist groß.",
            "The house is big.",
            story="Shared Germanic root.",
            mnemonic="Sounds like house.",
            hook_vivid="Picture a giant house floating on a lake.",
            hook_gender="A neutral glass dome over das Haus.",
        )
        assert ok_clean

        ok_vivid_bad, reason_vivid = verify_classroom_safe(
            "house",
            "Das **Haus** ist groß.",
            "The house is big.",
            hook_vivid="Total bullshit floating on a lake.",
        )
        assert not ok_vivid_bad
        assert reason_vivid.startswith("pg_")

        ok_gender_bad, reason_gender = verify_classroom_safe(
            "house",
            "Das **Haus** ist groß.",
            "The house is big.",
            hook_gender="Imagine Olaf Scholz guarding das Haus.",
        )
        assert not ok_gender_bad
        assert reason_gender.startswith("pg_politics")

        # Legacy _verify_mnemonic remains exported and functional
        assert _verify_mnemonic("") == (True, "ok")
        assert _verify_mnemonic("Picture a red barn.") == (True, "ok")
        assert not _verify_mnemonic("A **bold** hook.")[0]
        assert not _verify_mnemonic("My favourite colour.")[0]


# ---------------------------------------------------------------------------
# Slice 2: Hardened verify_example_de() & verify_example_en()
# ---------------------------------------------------------------------------


class TestVerifyExampleDe:
    def test_accepts_markdown_and_html_whole_word_bolding(self) -> None:
        item = _make_item(lemma="Haus", pos="noun", disambiguator="n")
        ok_md, _ = verify_example_de(item, "Das **Haus** ist groß.", None)
        ok_html, _ = verify_example_de(item, "Das <b>Haus</b> ist groß.", None)
        assert ok_md
        assert ok_html

    def test_rejects_missing_bold_and_wrong_word_bold(self) -> None:
        item = _make_item(lemma="Raum", pos="noun", disambiguator="m")
        ok_none, reason_none = verify_example_de(
            item, "Das Zimmer hat viel Raum.", None
        )
        assert not ok_none
        assert "bold" in reason_none

        # Target present in plain text, but WRONG word is bolded
        ok_wrong, reason_wrong = verify_example_de(
            item, "Das **Zimmer** hat viel Raum.", None
        )
        assert not ok_wrong
        assert "target" in reason_wrong or "bold" in reason_wrong

        # Extra unrelated word bolded alongside target (#0402 Raum)
        ok_extra, reason_extra = verify_example_de(
            item, "Das **Zimmer** hat viel **Raum**.", None
        )
        assert not ok_extra
        assert "bold" in reason_extra

    def test_rejects_partial_word_bold_and_adverb_prefix_hack(self) -> None:
        adj_item = _make_item(lemma="neu", pos="adj")
        ok_adj, reason_adj = verify_example_de(
            adj_item, "Ich habe ein **neu**es Buch.", None
        )
        assert not ok_adj
        assert "partial_bold" in reason_adj

        adv_item = _make_item(lemma="auseinander", pos="adv")
        ok_adv, reason_adv = verify_example_de(
            adv_item, "Wir müssen das **auseinander**nehmen.", None
        )
        assert not ok_adv
        assert "partial_bold" in reason_adv

    def test_rejects_determiner_or_adjective_bolded_with_noun(self) -> None:
        rest = _make_item(lemma="Rest", pos="noun", disambiguator="m")
        ok_det, reason_det = verify_example_de(
            rest, "Ich esse **den Rest** morgen.", None
        )
        assert not ok_det
        assert "multiword" in reason_det or "bold" in reason_det

        laune = _make_item(lemma="Laune", pos="noun", disambiguator="f")
        ok_adj, reason_adj = verify_example_de(
            laune, "Sie hat heute **gute Laune**.", None
        )
        assert not ok_adj
        assert "multiword" in reason_adj or "bold" in reason_adj

    def test_separable_verb_bolding_rules_and_regressions(self) -> None:
        aufmachen = _make_item(
            lemma="aufmachen",
            pos="verb",
            disambiguator="sep",
            morph={
                "separable": True,
                "sep_prefix": "auf",
                "sep_stem": "machen",
                "present": {"ich": "mache auf", "er": "macht auf"},
            },
        )
        assert verify_example_de(aufmachen, "Ich **mache** das Fenster **auf**.", None)[
            0
        ]
        assert verify_example_de(
            aufmachen, "Ich will das Fenster **aufmachen**.", None
        )[0]

        # Capitalized noun must NOT satisfy lowercase separable prefix (enrich.py:612 bug)
        festmachen = _make_item(
            lemma="festmachen",
            pos="verb",
            disambiguator="sep",
            morph={
                "separable": True,
                "sep_prefix": "fest",
                "sep_stem": "machen",
                "present": {"wir": "machen fest"},
            },
        )
        ok_cap, _ = verify_example_de(
            festmachen, "Wir **machen** das **Fest** schön.", None
        )
        assert not ok_cap

        # #2468 vornehmen: second bold is NOT the prefix
        vornehmen = _make_item(
            lemma="vornehmen",
            pos="verb",
            disambiguator="sep",
            morph={
                "separable": True,
                "sep_prefix": "vor",
                "sep_stem": "nehmen",
                "present": {"ich": "nehme vor"},
            },
        )
        ok_vor, _ = verify_example_de(
            vornehmen, "Ich **nehme** mir vor, mehr Sport zu **treiben**.", None
        )
        assert not ok_vor

        # #4520 aussuchen: preposition + fused verb
        aussuchen = _make_item(
            lemma="aussuchen",
            pos="verb",
            disambiguator="sep",
            morph={
                "separable": True,
                "sep_prefix": "aus",
                "sep_stem": "suchen",
                "present": {"du": "suchst aus"},
            },
        )
        ok_aus, _ = verify_example_de(
            aussuchen, "Du kannst dir ein Buch **aus** dem Regal **aussuchen**.", None
        )
        assert not ok_aus

        # #4757 hinzufügen: adjacent split bold
        hinzufuegen = _make_item(
            lemma="hinzufügen",
            pos="verb",
            disambiguator="sep",
            morph={"separable": True, "sep_prefix": "hinzu", "sep_stem": "fügen"},
        )
        ok_split, _ = verify_example_de(
            hinzufuegen, "Ich möchte einen Punkt **hinzu****fügen**.", None
        )
        assert not ok_split

    def test_rejects_detached_prefix_inseparable_verbs_while_preserving_schnellen(
        self,
    ) -> None:
        wiki = _FakeWiki(
            entries={
                "einwickeln": [
                    _FakeWikiEntry("einwickeln", "verb", morph={"separable": True})
                ],
                "aufhäufen": [
                    _FakeWikiEntry("aufhäufen", "verb", morph={"separable": True})
                ],
            },
            forms={
                "wickeln": {"wickle", "wickelt"},
                "häufen": {"häuft"},
                "schnellen": {"schnellt"},
            },
        )
        wickeln = _make_item(
            lemma="wickeln",
            pos="verb",
            disambiguator="insep",
            morph={"separable": False},
        )
        ok_w, reason_w = verify_example_de(
            wickeln, "Ich **wickle** das Geschenk ein.", wiki
        )
        assert not ok_w
        assert "detached_prefix" in reason_w

        haeufen = _make_item(
            lemma="häufen",
            pos="verb",
            disambiguator="insep",
            morph={"separable": False},
        )
        ok_h, _ = verify_example_de(haeufen, "Der Schnee **häuft** sich **auf**.", wiki)
        assert not ok_h

        # Guardrail #2697 schnellen: 'auf ... zu' circumposition, no 'zuschnellen' in wiki
        schnellen = _make_item(
            lemma="schnellen",
            pos="verb",
            disambiguator="insep",
            morph={"separable": False},
        )
        ok_s, reason_s = verify_example_de(
            schnellen, "Die Katze **schnellt** plötzlich auf die Maus zu.", wiki
        )
        assert ok_s, f"Guardrail #2697 schnellen should pass, got {reason_s}"

    def test_preserves_dual_sense_sauer_and_rejects_broken_duplicates(self) -> None:
        sauer = _make_item(lemma="sauer", pos="adj", freq_rank=2000, position=2000)
        ok_sauer, reason = verify_example_de(
            sauer,
            "Die Zitrone schmeckt **sauer**, und mein Chef ist heute **sauer**.",
            None,
        )
        assert ok_sauer, f"Guardrail #2959 sauer should pass, got {reason}"

        frischen = _make_item(
            lemma="frischen",
            pos="verb",
            disambiguator="insep",
            freq_rank=2000,
            position=2000,
        )
        assert not verify_example_de(
            frischen, "Die Arbeiter **frischen** das Eisen im Ofen **frischen**.", None
        )[0]

        bahnen = _make_item(
            lemma="bahnen",
            pos="verb",
            disambiguator="insep",
            morph={"reflexive": True},
            freq_rank=2000,
            position=2000,
        )
        assert not verify_example_de(
            bahnen, "Sich **bahnt** eine Lösung langsam **sich**.", None
        )[0]

    def test_rejects_lowercased_language_adjectives_and_accepts_attributive(
        self,
    ) -> None:
        deutsch = _make_item(lemma="deutsch", pos="adj")
        ok_bad, reason = verify_example_de(deutsch, "Ich lerne **deutsch**.", None)
        assert not ok_bad
        assert "language_adj" in reason

        ok_good, reason_good = verify_example_de(
            deutsch, "Ich lese ein **deutsches** Buch.", None
        )
        assert ok_good, f"Attributive language adj should pass, got {reason_good}"

    def test_rejects_swiss_ss_pre1996_sz_and_del_control_char(self) -> None:
        item = _make_item(lemma="Größe", pos="noun", disambiguator="f")
        assert not verify_example_de(item, "Welche **Grösse** hat dieses Hemd?", None)[
            0
        ]
        assert not verify_example_de(item, "Ich weiß, daß die **Größe** stimmt.", None)[
            0
        ]
        assert not verify_example_de(item, "Die **Größe**\x7f ist perfekt.", None)[0]

    def test_rejects_noun_gender_article_mismatch(self) -> None:
        fakt = _make_item(lemma="Fakt", pos="noun", disambiguator="m")
        ok_f, reason_f = verify_example_de(
            fakt, "Das ist eine bekannte **Fakt**.", None
        )
        assert not ok_f
        assert "gender_mismatch" in reason_f
        assert verify_example_de(fakt, "Das ist ein bekannter **Fakt**.", None)[0]

        moment_n = _make_item(lemma="Moment", pos="noun", disambiguator="n")
        assert not verify_example_de(
            moment_n, "Warten Sie bitte einen **Moment**.", None
        )[0]
        assert verify_example_de(moment_n, "Das **Moment** der Kraft ist groß.", None)[
            0
        ]

        gute_f = _make_item(lemma="Gute", pos="noun", disambiguator="f")
        assert not verify_example_de(
            gute_f, "Man sieht immer das **Gute** im Menschen.", None
        )[0]

    def test_accepts_unseres_adjectival_nouns_and_rank_cefr_guardrail(self) -> None:
        unser = _make_item(lemma="unser", pos="det", freq_rank=100, position=100)
        assert verify_example_de(unser, "Das Dach **unseres** Hauses ist rot.", None)[0]

        bekannter = _make_item(
            lemma="Bekannter",
            pos="noun",
            disambiguator="m",
            morph={"adjectival": True, "article": "der"},
        )
        assert verify_example_de(
            bekannter, "Ich treffe einen **Bekannten** im Park.", None
        )[0]

        # F08 guardrail: pulled-forward root uses rank-based CEFR ceiling (rank=800 -> A2 10w),
        # even when queue position is 145 (A1 zone).
        pulled = _make_item(lemma="deuten", pos="verb", position=145, freq_rank=800)
        ok_f08, reason_f08 = verify_example_de(
            pulled,
            "Viele klare Zeichen **deuten** heute auf einen baldigen Wechsel hin.",
            None,
        )
        # 10 words, no detached prefix in fake wiki=None
        assert ok_f08, (
            f"F08 rank-based ceiling should allow 10 words for rank 800, got {reason_f08}"
        )


class TestVerifyExampleEn:
    def test_rejects_verbatim_german_leaks_on_production_cards(self) -> None:
        weisse = _make_item(lemma="Weiße", pos="noun", disambiguator="f")
        ok, reason = verify_example_en(
            weisse, "I will order a Berliner Weiße beer.", definition="wheat beer"
        )
        assert not ok
        assert "german_leak" in reason

        klaus = _make_item(lemma="Klaus", pos="noun", disambiguator="m")
        ok_k, reason_k = verify_example_en(
            klaus, "The Klaus is a small building.", definition="hermitage"
        )
        assert not ok_k
        assert "german_leak" in reason_k

    def test_allows_english_cognates_and_definition_matches(self) -> None:
        fair = _make_item(lemma="fair", pos="adj")
        assert verify_example_en(
            fair, "That decision is very fair.", definition="fair"
        )[0]

        pizza = _make_item(lemma="Pizza", pos="noun", disambiguator="f")
        assert verify_example_en(
            pizza, "We ordered a hot Pizza for dinner.", definition="pizza"
        )[0]


# ---------------------------------------------------------------------------
# Slice 3: Etymology Cleaning, POS-Aware Resolution, verify_quote & verify_story
# ---------------------------------------------------------------------------


class TestEtymologyContext:
    def test_clean_etym_text_transliterates_greek_and_old_germanic_glyphs(self) -> None:
        assert "grc:demos" in _clean_etym_text("From grc:δῆμος (people).")
        assert "*thankona" in _clean_etym_text("From *þankōną (to think).")
        assert "gehoeren" in _clean_etym_text("From gehœren and æther and ðat.")
        assert "äöüÄÖÜß" in _clean_etym_text("Keep äöüÄÖÜß\x7f intact.")

    def test_resolve_etymology_context_is_pos_aware_for_moderne(self) -> None:
        wiki = _FakeWiki(
            entries={
                "modern": [
                    _FakeWikiEntry(
                        word="modern",
                        pos="verb",
                        glosses=["to rot", "to molder"],
                        etymology_text='From Moder ("moldiness").',
                    ),
                    _FakeWikiEntry(
                        word="modern",
                        pos="adj",
                        glosses=["modern", "contemporary"],
                        etymology_text="Borrowed from French moderne, from Latin modernus.",
                    ),
                ]
            }
        )
        # Case 1: explicit part_pos='adj'
        moderne_explicit = _make_item(
            lemma="Moderne",
            pos="noun",
            disambiguator="f",
            kind="derivation",
            glosses=["modernity", "the modern era"],
            etymology_text="modern + -e",
            lexical_parts=[
                {"part": "modern", "part_pos": "adj", "part_gloss": "modern"}
            ],
        )
        ctx = resolve_etymology_context(moderne_explicit, wiki)
        assert "French moderne" in ctx
        assert "moldiness" not in ctx

        # Case 2: even without explicit part_pos, semantic gloss alignment avoids verb 'to rot'
        moderne_inferred = _make_item(
            lemma="Moderne",
            pos="noun",
            disambiguator="f",
            kind="derivation",
            glosses=["modernity", "modern era"],
            etymology_text="modern + -e",
            lexical_parts=[{"part": "modern", "part_gloss": ""}],
        )
        ctx2 = resolve_etymology_context(moderne_inferred, wiki)
        assert "French moderne" in ctx2
        assert "moldiness" not in ctx2

    def test_resolve_etymology_context_follows_excluded_roots_in_multipart_compounds(
        self,
    ) -> None:
        wiki = _FakeWiki(
            entries={
                "wendig": [
                    _FakeWikiEntry(
                        word="wendig",
                        pos="adj",
                        glosses=["agile", "turning away"],
                        etymology_text="From wenden (to turn away, avert) + -ig.",
                    )
                ]
            }
        )
        notwendig = _make_item(
            lemma="notwendig",
            pos="adj",
            kind="compound",
            glosses=["necessary"],
            etymology_text="Compound of Not + wendig, originally describing action needed in a crisis.",
            lexical_parts=[
                {"part": "Not", "status": "promoted", "part_gloss": "need"},
                {"part": "wendig", "status": "skipped_low_freq", "part_gloss": "agile"},
            ],
        )
        ctx = resolve_etymology_context(notwendig, wiki)
        assert "From wenden (to turn away, avert)" in ctx


class TestVerifyQuote:
    def test_rejects_empty_story_with_nonempty_source(self) -> None:
        ok, reason = verify_quote(
            "From Latin domus",
            "From Latin domus (house).",
            story="",
            kind="simple",
        )
        assert not ok
        assert "empty_story" in reason

    def test_enforces_min_8_chars_and_rejects_truncated_tails(self) -> None:
        ctx = "From ver- (prefix) + lassen (to leave)."
        ok_short, reason_short = verify_quote(
            "ver- (", ctx, story="Built from ver- and lassen.", kind="derivation"
        )
        assert not ok_short
        assert "short" in reason_short or "truncated" in reason_short

        ok_7, _ = verify_quote(
            "to know",
            "From root meaning to know how to do something.",
            story="Originally meant to know how to do something.",
            kind="simple",
        )
        assert not ok_7

        ok_trunc, reason_trunc = verify_quote(
            "From ver- (",
            ctx,
            story="Built from ver- and lassen.",
            kind="derivation",
        )
        assert not ok_trunc
        assert "truncated" in reason_trunc

    def test_closes_empty_etymology_compound_loophole_and_excluded_root_mandate(
        self,
    ) -> None:
        # Compound with empty Wiktionary context cannot ship an unverified story
        ok_comp, _ = verify_quote(
            "", "", story="Combines National and Park.", kind="compound"
        )
        assert not ok_comp

        # Excluded root card cannot ship empty story
        ok_excl, reason_excl = verify_quote(
            "",
            "From wenden (to turn away).",
            story="",
            kind="compound",
            has_excluded_root=True,
        )
        assert not ok_excl
        assert "excluded_root" in reason_excl

        # Valid >= 8 char verbatim quote passes
        ok_good, reason_good = verify_quote(
            "From wenden (to turn away)",
            "Base word wendig: From wenden (to turn away).",
            story="Combines Not (need) and wendig (turning away) to describe what averts distress.",
            kind="compound",
            has_excluded_root=True,
        )
        assert ok_good, reason_good


class TestVerifyStory:
    def test_rejects_over_2_sentences_over_40_words_markdown_and_jargon(self) -> None:
        three_sent = "Combines er- and halten. Literally means to hold up. Today it means to receive."
        assert not verify_story(three_sent)[0]

        too_long = " ".join(["word"] * 41) + "."
        assert not verify_story(too_long)[0]

        assert not verify_story("From Latin *correctus*, meaning straight.")[0]
        assert not verify_story("From **Not** and wendig.")[0]
        assert not verify_story("From Proto-Germanic *bher- meaning to carry.")[0]
        assert not verify_story("Related to Old English gebyrd, meaning birth.")[0]
        assert not verify_story("From Middle Low German dansen, meaning to dance.")[0]

    def test_rejects_spurious_dutch_cognates_but_preserves_dutch_loanwords(
        self,
    ) -> None:
        # Spurious Dutch cognates rejected (#1835 niedrig, #4772 Opa)
        assert not verify_story("Related to the Dutch word nederig, meaning low.")[0]
        assert not verify_story(
            "Cognate with Dutch opa, an informal word for grandfather."
        )[0]

        # Genuine Dutch loanword histories preserved (F11 guardrail)
        ok_flagge, r1 = verify_story(
            "Borrowed from Dutch vlag (flag), adopted into German maritime speech."
        )
        ok_aktie, r2 = verify_story(
            "Borrowed from Dutch actie (share or stock), brought to German finance."
        )
        assert ok_flagge, r1
        assert ok_aktie, r2

    def test_enforces_3_element_excluded_root_structure(self) -> None:
        # Missing excluded root name
        ok_no_name, r1 = verify_story(
            "Literally means to turn away a crisis, which became necessary.",
            excluded_roots=["wendig"],
        )
        assert not ok_no_name
        assert "missing_root" in r1

        # Missing literal meaning cue / ultra-short stub
        ok_no_meaning, _ = verify_story(
            "This word is derived from the French word garantir.",
            excluded_roots=["garantir"],
        )
        assert not ok_no_meaning

        # Valid 3-element Excluded Root story (including transliterated Greek root!)
        ok_good, r3 = verify_story(
            "Combines Not (need) and wendig (turning away), originally naming what averts a crisis.",
            excluded_roots=["wendig"],
        )
        assert ok_good, r3

        ok_greek, r4 = verify_story(
            "Combines Greek demos (the people) and kratos (rule), literally rule by the people.",
            excluded_roots=["grc:δῆμος"],
        )
        assert ok_greek, r4


# ---------------------------------------------------------------------------
# Slice 4: POS-Aware Disambiguation, generate_item_content, Card Conversion & SQLite Retirement
# ---------------------------------------------------------------------------


class _FakeRunner:
    def __init__(self, replies: list[str]) -> None:
        self.replies = list(replies)
        self.calls: list[dict[str, Any]] = []

    def chat_json(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 450,
        response_format: dict[str, Any] | None = None,
    ) -> str:
        self.calls.append(
            {
                "messages": list(messages),
                "temperature": temperature,
                "max_tokens": max_tokens,
                "response_format": response_format,
            }
        )
        if not self.replies:
            raise AssertionError("No fake LLM replies left")
        return self.replies.pop(0)


class TestDisambiguation:
    def test_find_synonym_clusters_keys_by_pos_and_gloss(self) -> None:
        liebe = _make_item(lemma="Liebe", pos="noun", disambiguator="f")
        lieben = _make_item(lemma="lieben", pos="verb", disambiguator="insep")
        reden = _make_item(lemma="reden", pos="verb", disambiguator="insep")
        sprechen = _make_item(lemma="sprechen", pos="verb", disambiguator="insep")
        contents = {
            liebe.canonical_key: ContentResult(
                liebe.canonical_key,
                "Liebe",
                "love",
                "",
                "",
                "",
                "",
                "",
                "",
                True,
                "empty_story",
                True,
                "ok",
                "ok",
            ),
            lieben.canonical_key: ContentResult(
                lieben.canonical_key,
                "lieben",
                "to love",
                "",
                "",
                "",
                "",
                "",
                "",
                True,
                "empty_story",
                True,
                "ok",
                "ok",
            ),
            reden.canonical_key: ContentResult(
                reden.canonical_key,
                "reden",
                "to speak, to talk",
                "",
                "",
                "",
                "",
                "",
                "",
                True,
                "empty_story",
                True,
                "ok",
                "ok",
            ),
            sprechen.canonical_key: ContentResult(
                sprechen.canonical_key,
                "sprechen",
                "to speak",
                "",
                "",
                "",
                "",
                "",
                "",
                True,
                "empty_story",
                True,
                "ok",
                "ok",
            ),
        }
        clusters = find_synonym_clusters([liebe, lieben, reden, sprechen], contents)
        # Liebe (noun) and lieben (verb) must NOT be clustered together
        for grp in clusters.values():
            assert len({it.pos for it in grp}) == 1
        assert len(clusters) == 1
        only_group = next(iter(clusters.values()))
        assert {it.lemma for it in only_group} == {"reden", "sprechen"}

    @pytest.mark.parametrize(
        ("lemma", "pos", "hint", "definition"),
        [
            ("Not", "noun", "not: Notfall", "need, distress"),
            ("Not", "noun", "urgent Not", "need, distress"),
            ("Zahl", "noun", "not: Anzahl", "number"),
            ("niemals", "adv", "not: nie", "never"),
            ("Notfall", "noun", "not: Not", "emergency"),
            ("inne", "adv", "used in idioms (e.g., 'innehalten')", "within"),
            ("Ausschuss", "noun", "a" * 49, "committee"),
            ("Haus", "noun", "neuter · not: Gebäude", "house"),
            ("Haus", "noun", "das · not: Gebäude", "house"),
            ("Liebe", "noun", "noun", "love"),
            ("bleiben", "verb", "to remain (verb)", "to stay"),
            ("nutzen", "verb", "verb · not: verwenden", "to use"),
            ("Beste", "noun", "the best", "the best"),
            ("Stopp", "noun", "a full stop", "stop"),
            ("fechten", "verb", "with sabres", "to fence"),
        ],
    )
    def test_validate_disambig_hint_rejects_spoilers_length_gender_and_redundant_pos(
        self, lemma: str, pos: str, hint: str, definition: str
    ) -> None:
        ok, _ = validate_disambig_hint(hint, lemma, pos, definition=definition)
        assert not ok, f"Expected hint {hint!r} for {lemma}|{pos} to be rejected"

    @pytest.mark.parametrize(
        ("lemma", "pos", "hint", "definition"),
        [
            # #0668 Not with literal "not:" prefix and non-spoiler peer
            ("Not", "noun", "distress · not: Gefahr", "need, distress"),
            # Informative subtype POS guardrails
            ("abnehmen", "verb", "separable verb · not: sinken", "to decrease"),
            ("weil", "conj", "subordinating conjunction · not: denn", "because"),
            ("sowohl", "conj", "correlative conjunction", "both"),
            ("Volk", "noun", "collective noun · not: Leute", "people"),
            ("dieser", "pron", "demonstrative pronoun", "this"),
            # English cognate guardrails outside not:
            ("Auto", "noun", "automobile · not: Wagen", "car"),
            ("Fest", "noun", "festival · not: Feier", "celebration"),
            ("real", "adj", "realistic · not: echt", "real"),
            # Semantic gender (not grammatical gender) allowed
            ("Freund", "noun", "male friend · not: Bekannter", "friend"),
        ],
    )
    def test_validate_disambig_hint_preserves_valid_hints_and_guardrails(
        self, lemma: str, pos: str, hint: str, definition: str
    ) -> None:
        ok, reason = validate_disambig_hint(hint, lemma, pos, definition=definition)
        assert ok, f"Hint {hint!r} for {lemma}|{pos} should be valid, got {reason}"

    def test_deterministic_hint_omits_bare_pos_and_filters_spoiler_peers(self) -> None:
        not_item = _make_item(lemma="Not", pos="noun", disambiguator="f")
        notfall = _make_item(lemma="Notfall", pos="noun", disambiguator="m")
        gefahr = _make_item(lemma="Gefahr", pos="noun", disambiguator="f")
        hint_not = _deterministic_disambig_hint(not_item, [not_item, notfall, gefahr])
        assert "Notfall" not in hint_not
        assert "Gefahr" in hint_not
        assert validate_disambig_hint(hint_not, "Not", "noun")[0]

        nutzen = _make_item(lemma="nutzen", pos="verb", disambiguator="insep")
        verwenden = _make_item(lemma="verwenden", pos="verb", disambiguator="insep")
        hint_v = _deterministic_disambig_hint(nutzen, [nutzen, verwenden])
        assert not hint_v.lower().startswith("verb")
        assert validate_disambig_hint(hint_v, "nutzen", "verb")[0]

    def test_generate_disambig_hints_chunks_clusters_over_8_items(self) -> None:
        # 10-item cluster MUST still call LLM (no len(group) <= 8 bypass!)
        items = [
            _make_item(lemma=f"wort{i}", pos="verb", disambiguator="insep")
            for i in range(10)
        ]
        contents = {
            it.canonical_key: ContentResult(
                it.canonical_key,
                it.lemma,
                "to use",
                "",
                "",
                "",
                "",
                "",
                "",
                True,
                "empty_story",
                True,
                "ok",
                "ok",
            )
            for it in items
        }
        batch1 = {it.canonical_key: f"sense {i}" for i, it in enumerate(items[:8])}
        batch2 = {
            it.canonical_key: f"sense {i}" for i, it in enumerate(items[8:], start=8)
        }
        runner = _FakeRunner([json.dumps(batch1), json.dumps(batch2)])
        hints = generate_disambig_hints(
            items, contents, runner=runner, use_llm=True, concurrency=1
        )
        assert len(runner.calls) == 2
        assert len(hints) == 10
        assert hints[items[9].canonical_key] == "sense 9"


class TestGenerateItemContentAndCardConversion:
    def test_retries_qa_failures_keeps_schema_and_normalizes_to_markdown(self) -> None:
        item = _make_item(
            lemma="freuen",
            pos="verb",
            disambiguator="insep",
            morph={"reflexive": True, "present": {"ich": "freue"}},
            glosses=["to be glad"],
            etymology_text="From froh (glad, happy).",
        )
        # Attempt 0: missing reflexive pronoun + UK spelling (6-key schema)
        bad_reply_0 = json.dumps(
            {
                "definition": "to rejoice",
                "example_de": "Ich <b>freue</b> heute sehr.",
                "example_en": "Our neighbour is happy.",
                "word_sub_hint": "",
                "story": "",
                "story_source": "",
            }
        )
        # Attempt 1: PG violation
        bad_reply_1 = json.dumps(
            {
                "definition": "to be happy",
                "example_de": "Ich **freue** mich sehr.",
                "example_en": "That is total bullshit!",
                "word_sub_hint": "",
                "story": "",
                "story_source": "",
            }
        )
        # Attempt 2 (final retry): clean reply with HTML bold + \x7f to verify normalization & schema retention
        good_reply_2 = json.dumps(
            {
                "definition": "to be glad, to be happy",
                "example_de": "Ich <b>freue</b> mich\x7f sehr.",
                "example_en": "I am very happy.",
                "word_sub_hint": "auf + Akk",
                "story": "Related to froh (glad), expressing joy or gladness.",
                "story_source": "From froh (glad, happy)",
            }
        )
        runner = _FakeRunner([bad_reply_0, bad_reply_1, good_reply_2])
        res = generate_item_content(item, runner, None)

        assert res.status == "ok"
        assert res.mnemonic == ""
        assert res.example_de == "Ich **freue** mich sehr."
        assert "\x7f" not in res.example_de
        # Attempt 0 feedback must mention mir/dir alongside mich/dich/sich/uns/euch
        feedback_after_0 = runner.calls[1]["messages"][-1]["content"]
        assert "mir" in feedback_after_0 and "dir" in feedback_after_0
        # Final attempt (attempt 2) MUST still pass response_format schema (fixes F18 #6)
        assert runner.calls[2]["response_format"] is not None

        card = planned_item_to_card(item, res)
        assert validate_card(card) == []
        assert card.example.de == "Ich **freue** mich sehr."
        assert card.story is not None
        assert card.story.wiktionary_quote == "From froh (glad, happy)"
        assert card.mnemonic is None
        assert card.hook_vivid is None
        assert card.hook_gender is None

    def test_generate_item_content_decouples_memory_hooks_and_requests_six_keys(
        self,
    ) -> None:
        item = _make_item(
            lemma="Haus",
            pos="noun",
            disambiguator="n",
            morph={"gender": "n", "article": "das", "plural": "Häuser"},
            glosses=["house"],
            etymology_text="From Old High German hus.",
        )
        # Attempt 0: broken JSON triggers retry feedback naming 6 required string keys
        # Attempt 1: stray "mnemonic" field in reply MUST be ignored so hooks stay empty
        stray_hook_reply = json.dumps(
            {
                "definition": "house, home",
                "example_de": "Das **Haus** ist groß.",
                "example_en": "The house is big.",
                "word_sub_hint": "",
                "story": "",
                "mnemonic": "Think of a house!",
                "story_source": "",
            }
        )
        runner = _FakeRunner(["{not valid json", stray_hook_reply])
        res = generate_item_content(item, runner, None)

        assert res.status == "ok"
        assert res.mnemonic == ""
        retry_msg = runner.calls[1]["messages"][-1]["content"]
        assert "all 6 required string keys" in retry_msg
        assert "all 7" not in retry_msg

        card = planned_item_to_card(item, res)
        assert card.mnemonic is None
        assert card.hook_vivid is None
        assert card.hook_gender is None

    def test_excluded_root_card_never_silently_succeeds_with_quote_fail(self) -> None:
        item = _make_item(
            lemma="notwendig",
            pos="adj",
            kind="compound",
            glosses=["necessary"],
            etymology_text="From Not (need) + wendig (turning away).",
            lexical_parts=[
                {
                    "part": "Not",
                    "canonical_key": "Not|noun|f",
                    "status": "promoted",
                    "part_gloss": "need",
                },
                {
                    "part": "wendig",
                    "status": "skipped_low_freq",
                    "part_gloss": "turning away",
                },
            ],
            bound_affixes=["un-", "-keit"],
        )
        bad_quote_reply = json.dumps(
            {
                "definition": "necessary, essential",
                "example_de": "Ein Pass ist **notwendig**.",
                "example_en": "A passport is necessary.",
                "word_sub_hint": "",
                "story": "Combines Not (need) and wendig (turning away) to avert distress.",
                "mnemonic": "",
                "story_source": "fabricated quote not in wiktionary",
            }
        )
        runner = _FakeRunner([bad_quote_reply, bad_quote_reply, bad_quote_reply])
        res = generate_item_content(item, runner, None)
        assert res.status == "invalid"
        assert not res.quote_verified

    def test_planned_item_to_card_orders_prefixes_before_roots_before_suffixes(
        self,
    ) -> None:
        item = _make_item(
            lemma="Verantwortung",
            pos="noun",
            disambiguator="f",
            kind="derivation",
            morph={"gender": "f", "article": "die", "plural": "Verantwortungen"},
            glosses=["responsibility"],
            etymology_text="From ver- + Antwort (answer) + -ung.",
            lexical_parts=[
                {
                    "part": "Antwort",
                    "canonical_key": "Antwort|noun|f",
                    "status": "promoted",
                    "part_gloss": "answer",
                }
            ],
            bound_affixes=["-ung", "ver-"],
        )
        res = ContentResult(
            canonical_key=item.canonical_key,
            lemma=item.lemma,
            definition="responsibility",
            example_de="Er trägt große **Verantwortung**.",
            example_en="He carries great responsibility.",
            word_sub_hint="",
            story="Combines ver- with Antwort (answer) and -ung: having to answer for your actions.",
            mnemonic="",
            story_source="From ver- + Antwort (answer)",
            quote_verified=True,
            quote_reason="exact_match",
            example_ok=True,
            example_reason="exact_or_inflected_match",
            status="ok",
        )
        card = planned_item_to_card(item, res)
        assert [p.text for p in card.parts] == ["ver-", "Antwort", "-ung"]
        assert [p.role for p in card.parts] == ["affix", "promotable", "affix"]
        assert validate_card(card) == []

    def test_planned_item_to_card_normalizes_uk_part_glosses_to_us_english(
        self,
    ) -> None:
        item = _make_item(
            lemma="Umzug",
            pos="noun",
            disambiguator="m",
            kind="compound",
            morph={"gender": "m", "article": "der", "plural": "Umzüge"},
            glosses=["move, relocation"],
            etymology_text="From um- + Zug.",
            lexical_parts=[
                {
                    "part": "Zug",
                    "canonical_key": "Zug|noun|m",
                    "status": "promoted",
                    "part_gloss": "train (particularly travelling on rails); harbour/harbor; honour; colour; fibres; neighbour; favour; travellers",
                }
            ],
            bound_affixes=["um-"],
        )
        res = ContentResult(
            canonical_key=item.canonical_key,
            lemma=item.lemma,
            definition="move, relocation",
            example_de="Der **Umzug** dauerte zwei Tage.",
            example_en="The move took two days.",
            word_sub_hint="",
            story="",
            mnemonic="",
            story_source="",
            quote_verified=True,
            quote_reason="empty_story",
            example_ok=True,
            example_reason="exact_or_inflected_match",
            status="ok",
        )
        card = planned_item_to_card(item, res)
        gloss = card.parts[1].gloss or ""
        assert verify_us_english(gloss, field="definition") == (True, "ok")
        assert "traveling" in gloss
        assert "harbor" in gloss and "harbour" not in gloss
        assert "honor" in gloss
        assert "color" in gloss
        assert "fibers" in gloss
        assert "neighbor" in gloss
        assert "favor" in gloss
        assert "travelers" in gloss

    def test_verify_us_english_rejects_uk_idioms_in_disambig_hint(self) -> None:
        ok, reason = verify_us_english(
            "colloquial rubbish · not: Unsinn", field="disambig_hint"
        )
        assert not ok
        assert reason == "uk_idiom:rubbish"


class TestLegacySqliteRetired:
    def test_no_content_cache_in_enrich_or_cli(self) -> None:
        assert not hasattr(enrich_mod, "ContentCache")
        repo_root = Path(__file__).resolve().parent.parent
        enrich_src = (repo_root / "src" / "anki_german" / "enrich.py").read_text(
            encoding="utf-8"
        )
        cli_src = (repo_root / "src" / "anki_german" / "cli.py").read_text(
            encoding="utf-8"
        )
        assert "clean_content_cache.db" not in enrich_src
        assert "clean_content_cache.db" not in cli_src
        assert "ContentCache" not in cli_src


class TestLLMRunnerTransport:
    def test_chat_json_400_fallback_and_transport_abort(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import httpx

        from anki_german.enrich import LLMRunner, TransportAbortError

        monkeypatch.setattr(enrich_mod.time, "sleep", lambda _s: None)

        seen_payloads: list[dict[str, Any]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/models"):
                return httpx.Response(200, json={"data": []})
            payload = json.loads(request.content.decode("utf-8"))
            seen_payloads.append(payload)
            if "chat_template_kwargs" in payload:
                return httpx.Response(400, json={"error": "unsupported"})
            return httpx.Response(
                200, json={"choices": [{"message": {"content": '{"ok": true}'}}]}
            )

        with LLMRunner(
            base_url="http://mock.local/v1", model="gemma-4-31b-it"
        ) as runner:
            runner._client.close()
            runner._client = httpx.Client(transport=httpx.MockTransport(handler))
            assert runner.wait_for_health(max_wait_s=1.0) is True
            out = runner.chat_json([{"role": "user", "content": "hi"}])
            assert out == '{"ok": true}'
            assert len(seen_payloads) == 2
            assert runner.disable_thinking_mode == "none"

        # Verify 5xx raises TransportAbortError after consecutive failures
        def fail_handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/models"):
                return httpx.Response(200, json={"data": []})
            return httpx.Response(503, json={"error": "unavailable"})

        with LLMRunner(
            base_url="http://mock.local/v1",
            model="gemma-4-31b-it",
            max_consecutive_transport_failures=2,
        ) as runner:
            runner._client.close()
            runner._client = httpx.Client(transport=httpx.MockTransport(fail_handler))
            with pytest.raises(TransportAbortError):
                runner.chat_json([{"role": "user", "content": "hi"}])
