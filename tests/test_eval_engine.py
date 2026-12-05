"""Offline unit tests for the task- and lane-agnostic eval engine (ADR-0003)."""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

import pytest
import yaml

from anki_german.eval_engine import (
    CardEvalRecord,
    EvalValidationError,
    ImmutableRunExistsError,
    LaneSpec,
    LengthBounds,
    compute_layer1_summary,
    evaluate_lane_output,
    list_eval_runs,
    load_eval_run,
    load_golden_set,
    resolve_golden_items,
    run_eval,
    validate_golden_set_balance,
)
from anki_german.store import (
    ORDER_SCHEMA_VERSION,
    Card,
    CardExample,
    CardPart,
    CardStory,
    DeckOrder,
    OrderEntry,
    OrderPolicy,
    OrderSignOff,
    OrderSummary,
    SchedulingOverrides,
    save_cards,
    save_order,
)


def _seed_mini_deck(tmp_path: Path) -> tuple[Path, Path]:
    cards_dir = tmp_path / "deck" / "cards"
    order_path = tmp_path / "deck" / "order.yaml"
    cards = {
        "Haus|noun|n": Card(
            canonical_key="Haus|noun|n",
            lemma="Haus",
            pos="noun",
            ipa="haʊ̯s",
            morphology={"gender": "n", "article": "das"},
            definition="house, building",
            example=CardExample(de="Das **Haus** ist groß.", en="The house is big."),
            mnemonic=None,
        ),
        "Schild|noun|n": Card(
            canonical_key="Schild|noun|n",
            lemma="Schild",
            pos="noun",
            ipa="ʃɪlt",
            morphology={"gender": "n", "article": "das"},
            definition="sign, nameplate",
            example=CardExample(
                de="Das **Schild** hängt dort.", en="The sign hangs there."
            ),
            story=CardStory(
                text="Originally a heraldic shield displayed outside inns as a signpost.",
                wiktionary_quote="From heraldic shield displayed on inns.",
            ),
            mnemonic="A flat neuter street sign (das Schild) sits on a post, unlike a masculine knight's shield.",
        ),
        "Gift|noun|n": Card(
            canonical_key="Gift|noun|n",
            lemma="Gift",
            pos="noun",
            ipa="ɡɪft",
            morphology={"gender": "n", "article": "das"},
            definition="poison, venom",
            example=CardExample(
                de="Das **Gift** wirkt schnell.", en="The poison acts quickly."
            ),
            parts=[
                CardPart(
                    text="geben",
                    role="excluded",
                    reason="opaque",
                    gloss="to give",
                )
            ],
            story=CardStory(
                text="From geben (to give): originally a dose given as medicine, later narrowed to poison.",
                wiktionary_quote="From geben, originally a dose given.",
            ),
            mnemonic="Never accept a suspicious gift in German—it means poison.",
        ),
    }
    save_cards(cards, cards_dir, write_all_shards=False)
    manifest = DeckOrder(
        schema_version=ORDER_SCHEMA_VERSION,
        policy=OrderPolicy(a1_floor=1, min_lead_time=1),
        summary=OrderSummary(
            total_count=3, core_count=3, pulled_forward_count=0, added_root_count=0
        ),
        sign_off=OrderSignOff(),
        scheduling_overrides=SchedulingOverrides(),
        order=[
            OrderEntry(key="Haus|noun|n", origin="core", freq_rank=120),
            OrderEntry(key="Schild|noun|n", origin="core", freq_rank=2100),
            OrderEntry(key="Gift|noun|n", origin="core", freq_rank=2800),
        ],
    )
    save_order(manifest, order_path)
    return cards_dir, order_path


def _seed_mini_wiki(tmp_path: Path) -> Path:
    wiki_path = tmp_path / "wiktionary.db"
    con = sqlite3.connect(wiki_path)
    con.execute(
        "CREATE TABLE entries (id INTEGER PRIMARY KEY, word TEXT NOT NULL, word_lower TEXT NOT NULL, "
        "pos TEXT NOT NULL, etymology_text TEXT NOT NULL, etymology_templates TEXT NOT NULL, "
        "glosses TEXT NOT NULL, ipa TEXT NOT NULL, is_archaic INTEGER NOT NULL DEFAULT 0, "
        "is_inflection_only INTEGER NOT NULL DEFAULT 0, morph_json TEXT NOT NULL DEFAULT '{}', "
        "sense_tags TEXT NOT NULL DEFAULT '[]', all_sense_tags TEXT NOT NULL DEFAULT '[]', "
        "head_expansion TEXT NOT NULL DEFAULT '', has_clean_bundesdeutsch_sense INTEGER NOT NULL DEFAULT 1)"
    )
    con.execute(
        "CREATE TABLE form_of (form_exact TEXT NOT NULL, form_lower TEXT NOT NULL, lemma TEXT NOT NULL, "
        "pos TEXT NOT NULL, tags TEXT NOT NULL, is_archaic_or_dialectal INTEGER NOT NULL DEFAULT 0)"
    )
    con.execute(
        "INSERT INTO entries (word, word_lower, pos, etymology_text, etymology_templates, glosses, ipa) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            "Gift",
            "gift",
            "noun",
            "Originally meant a gift or dose given, from geben.",
            "[]",
            '["poison", "toxin"]',
            "ɡɪft",
        ),
    )
    con.commit()
    con.close()
    return wiki_path


def test_load_golden_set_parses_lane_overrides_and_sha256(tmp_path: Path) -> None:
    gs_path = tmp_path / "memory_hooks_v1.yaml"
    payload = {
        "schema_version": 1,
        "task": "memory_hooks",
        "name": "memory_hooks_v1",
        "description": "Mini stratified golden set",
        "items": [
            {
                "canonical_key": "Haus|noun|n",
                "stratum": "must_skip",
                "expect": "must_skip",
                "notes": "Obvious English cognate.",
            },
            {
                "canonical_key": "Schild|noun|n",
                "stratum": "unpredictable_gender",
                "expect": "must_generate",
                "lane_expects": {
                    "sound_hook": "optional",
                    "gender_hook": "must_generate",
                },
                "notes": "Multi-gender homograph.",
            },
        ],
    }
    raw_text = yaml.safe_dump(payload, sort_keys=False)
    gs_path.write_text(raw_text, encoding="utf-8")

    gs = load_golden_set(gs_path)

    assert gs.task == "memory_hooks"
    assert gs.name == "memory_hooks_v1"
    assert gs.sha256 == hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
    assert len(gs.items) == 2
    assert gs.items[0].expect_for_lane("mnemonic") == "must_skip"
    assert gs.items[1].expect_for_lane("mnemonic") == "must_generate"
    assert gs.items[1].expect_for_lane("sound_hook") == "optional"
    assert gs.items[1].expect_for_lane("gender_hook") == "must_generate"


def test_load_golden_set_rejects_duplicates_bad_expect_and_duplicated_prose(
    tmp_path: Path,
) -> None:
    dup_path = tmp_path / "dup.yaml"
    dup_path.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "task": "memory_hooks",
                "items": [
                    {
                        "canonical_key": "Haus|noun|n",
                        "stratum": "a",
                        "expect": "must_skip",
                    },
                    {
                        "canonical_key": "Haus|noun|n",
                        "stratum": "b",
                        "expect": "must_skip",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(EvalValidationError, match="Duplicate canonical_key"):
        load_golden_set(dup_path)

    bad_exp = tmp_path / "bad_expect.yaml"
    bad_exp.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "task": "memory_hooks",
                "items": [
                    {"canonical_key": "Haus|noun|n", "stratum": "a", "expect": "always"}
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(EvalValidationError, match="expect"):
        load_golden_set(bad_exp)

    prose_leak = tmp_path / "prose.yaml"
    prose_leak.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "task": "memory_hooks",
                "items": [
                    {
                        "canonical_key": "Haus|noun|n",
                        "stratum": "a",
                        "expect": "must_skip",
                        "definition": "house",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(EvalValidationError, match="definition"):
        load_golden_set(prose_leak)


def _write_golden_yaml(path: Path, items: list[dict[str, object]]) -> Path:
    path.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "task": "memory_hooks",
                "items": items,
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    return path


def test_load_golden_set_rejects_unknown_item_fields(tmp_path: Path) -> None:
    extra_field = _write_golden_yaml(
        tmp_path / "extra.yaml",
        [
            {
                "canonical_key": "Haus|noun|n",
                "stratum": "must_skip",
                "expect": "must_skip",
                "notes": "Obvious cognate.",
                "lemma": "Haus",
            }
        ],
    )
    with pytest.raises(EvalValidationError, match="lemma"):
        load_golden_set(extra_field)


def test_validate_golden_set_balance_enforces_strata_quotas_totals_and_notes(
    tmp_path: Path,
) -> None:
    gs_path = _write_golden_yaml(
        tmp_path / "balanced.yaml",
        [
            {
                "canonical_key": "A|noun|m",
                "stratum": "must_skip",
                "expect": "must_skip",
                "notes": "Cognate A.",
            },
            {
                "canonical_key": "B|noun|m",
                "stratum": "must_skip",
                "expect": "must_skip",
                "notes": "Cognate B.",
            },
            {
                "canonical_key": "C|noun|f",
                "stratum": "false_friend",
                "expect": "must_generate",
                "notes": "False friend C.",
            },
            {
                "canonical_key": "D|noun|n",
                "stratum": "false_friend",
                "expect": "must_generate",
                "notes": "False friend D.",
            },
        ],
    )
    gs = load_golden_set(gs_path)

    counts = validate_golden_set_balance(
        gs,
        required_strata=("must_skip", "false_friend"),
        min_per_stratum=2,
        max_per_stratum=3,
        min_total=4,
        max_total=6,
        require_notes=True,
    )
    assert counts == {"must_skip": 2, "false_friend": 2}

    # Missing required stratum
    with pytest.raises(EvalValidationError, match="missing required stratum"):
        validate_golden_set_balance(
            gs,
            required_strata=("must_skip", "false_friend", "no_story_root"),
            min_per_stratum=1,
        )

    # Unexpected extra stratum
    with pytest.raises(EvalValidationError, match="unexpected stratum"):
        validate_golden_set_balance(
            gs,
            required_strata=("must_skip",),
            min_per_stratum=1,
        )

    # Per-stratum min/max and total bounds
    with pytest.raises(EvalValidationError, match="below minimum"):
        validate_golden_set_balance(
            gs,
            required_strata=("must_skip", "false_friend"),
            min_per_stratum=3,
        )
    with pytest.raises(EvalValidationError, match="exceeds maximum"):
        validate_golden_set_balance(
            gs,
            required_strata=("must_skip", "false_friend"),
            max_per_stratum=1,
        )
    with pytest.raises(EvalValidationError, match="total item count"):
        validate_golden_set_balance(
            gs,
            required_strata=("must_skip", "false_friend"),
            min_total=5,
        )
    with pytest.raises(EvalValidationError, match="exceeds maximum 3"):
        validate_golden_set_balance(
            gs,
            required_strata=("must_skip", "false_friend"),
            max_total=3,
        )

    # Missing note when require_notes=True
    blank_note_path = _write_golden_yaml(
        tmp_path / "blank_note.yaml",
        [
            {
                "canonical_key": "A|noun|m",
                "stratum": "must_skip",
                "expect": "must_skip",
                "notes": "   ",
            }
        ],
    )
    with pytest.raises(EvalValidationError, match="notes"):
        validate_golden_set_balance(
            load_golden_set(blank_note_path),
            required_strata=("must_skip",),
            min_per_stratum=1,
            require_notes=True,
        )


def test_resolve_golden_items_joins_card_source_order_and_optional_wiktionary(
    tmp_path: Path,
) -> None:
    cards_dir, order_path = _seed_mini_deck(tmp_path)
    wiki_path = _seed_mini_wiki(tmp_path)
    gs_path = tmp_path / "gs.yaml"
    gs_path.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "task": "memory_hooks",
                "items": [
                    {
                        "canonical_key": "Haus|noun|n",
                        "stratum": "must_skip",
                        "expect": "must_skip",
                        "notes": "Cognate",
                    },
                    {
                        "canonical_key": "Gift|noun|n",
                        "stratum": "false_friend",
                        "expect": "must_generate",
                        "notes": "False friend",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    gs = load_golden_set(gs_path)
    resolved = resolve_golden_items(
        gs,
        cards_dir=cards_dir,
        order_path=order_path,
        wiktionary_db=wiki_path,
    )

    assert [r.card.canonical_key for r in resolved] == ["Haus|noun|n", "Gift|noun|n"]
    assert resolved[0].position == 1
    assert resolved[0].freq_rank == 120
    assert resolved[1].position == 3
    assert resolved[1].freq_rank == 2800
    assert "originally meant a gift" in resolved[1].etymology_context.lower()
    assert resolved[1].wiktionary_glosses == ("poison", "toxin")


def test_resolve_golden_items_raises_on_missing_card_source_key(tmp_path: Path) -> None:
    cards_dir, order_path = _seed_mini_deck(tmp_path)
    gs_path = tmp_path / "missing.yaml"
    gs_path.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "task": "memory_hooks",
                "items": [
                    {
                        "canonical_key": "Ghost|noun|m",
                        "stratum": "false_friend",
                        "expect": "must_generate",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    gs = load_golden_set(gs_path)
    with pytest.raises(EvalValidationError, match="Ghost\\|noun\\|m"):
        resolve_golden_items(gs, cards_dir=cards_dir, order_path=order_path)


def test_evaluate_lane_output_checks_all_hard_qa_rules() -> None:
    card = Card(
        canonical_key="Gift|noun|n",
        lemma="Gift",
        pos="noun",
        ipa="ɡɪft",
        definition="poison, venom",
        example=CardExample(
            de="Das **Gift** wirkt schnell.", en="The poison acts quickly."
        ),
        story=CardStory(
            text="From geben (to give): originally a dose given as medicine, later narrowed to poison.",
            wiktionary_quote="From geben, originally a dose given.",
        ),
    )
    lane = LaneSpec(
        name="mnemonic",
        length_bounds=LengthBounds(
            min_chars=12, max_chars=180, max_words=30, max_sentences=2
        ),
    )

    good = evaluate_lane_output(
        "Never accept a suspicious birthday present in German—it means poison.",
        card=card,
        expect="must_generate",
        valid_json=True,
        lane_spec=lane,
    )
    assert good.hard_qa_pass is True
    assert good.hard_qa_failures == ()
    assert good.redundant_any is False
    assert good.false_positive is False
    assert good.missed_must_generate is False

    bad_html = evaluate_lane_output(
        "Remember <b>Gift</b> means deadly poison in German.",
        card=card,
        expect="must_generate",
        valid_json=True,
        lane_spec=lane,
    )
    assert bad_html.no_html_or_markdown is False
    assert bad_html.hard_qa_pass is False

    bad_md = evaluate_lane_output(
        "Think of a **toxic** surprise when you hear Gift.",
        card=card,
        expect="must_generate",
        valid_json=True,
        lane_spec=lane,
    )
    assert bad_md.no_html_or_markdown is False
    assert bad_md.hard_qa_pass is False

    bad_uk = evaluate_lane_output(
        "Picture a bright green colour warning label on a bottle of Gift.",
        card=card,
        expect="must_generate",
        valid_json=True,
        lane_spec=lane,
    )
    assert bad_uk.us_english_ok is False
    assert bad_uk.hard_qa_pass is False

    bad_pg = evaluate_lane_output(
        "That bastard politician handed out Gift at the rally.",
        card=card,
        expect="must_generate",
        valid_json=True,
        lane_spec=lane,
    )
    assert bad_pg.classroom_safe_ok is False
    assert bad_pg.hard_qa_pass is False

    too_short = evaluate_lane_output(
        "Bad gift.",
        card=card,
        expect="must_generate",
        valid_json=True,
        lane_spec=lane,
    )
    assert too_short.length_bounds_ok is False
    assert too_short.hard_qa_pass is False

    bad_json = evaluate_lane_output(
        "",
        card=card,
        expect="must_generate",
        valid_json=False,
        lane_spec=lane,
    )
    assert bad_json.valid_json is False
    assert bad_json.hard_qa_pass is False
    assert bad_json.missed_must_generate is True


def test_evaluate_lane_output_flags_definition_and_story_redundancy() -> None:
    card = Card(
        canonical_key="Gift|noun|n",
        lemma="Gift",
        pos="noun",
        ipa="ɡɪft",
        definition="poison, venom",
        example=CardExample(
            de="Das **Gift** wirkt schnell.", en="The poison acts quickly."
        ),
        story=CardStory(
            text="From geben (to give): originally a dose given as medicine, later narrowed to poison.",
            wiktionary_quote="From geben, originally a dose given.",
        ),
    )

    def_restatement = evaluate_lane_output(
        "Remember that Gift means poison and venom.",
        card=card,
        expect="must_generate",
    )
    assert def_restatement.redundant_with_definition is True
    assert def_restatement.redundant_any is True

    story_restatement = evaluate_lane_output(
        "From geben to give, originally a dose given as medicine, later narrowed to poison.",
        card=card,
        expect="must_generate",
    )
    assert story_restatement.redundant_with_story is True
    assert story_restatement.redundant_any is True


def test_compute_layer1_summary_aggregates_overall_stratum_and_lane_metrics() -> None:
    card_haus = Card(
        canonical_key="Haus|noun|n",
        lemma="Haus",
        pos="noun",
        ipa="haʊ̯s",
        definition="house, building",
        example=CardExample(de="Das **Haus** ist groß.", en="The house is big."),
    )
    card_gift = Card(
        canonical_key="Gift|noun|n",
        lemma="Gift",
        pos="noun",
        ipa="ɡɪft",
        definition="poison, venom",
        example=CardExample(
            de="Das **Gift** wirkt schnell.", en="The poison acts quickly."
        ),
    )
    card_schild = Card(
        canonical_key="Schild|noun|n",
        lemma="Schild",
        pos="noun",
        ipa="ʃɪlt",
        definition="sign, nameplate",
        example=CardExample(
            de="Das **Schild** hängt dort.", en="The sign hangs there."
        ),
    )

    # Multi-lane records: sound_hook + gender_hook
    records = [
        CardEvalRecord(
            canonical_key="Haus|noun|n",
            stratum="must_skip",
            attempts=1,
            retries=0,
            latency_s=1.0,
            lane_checks={
                "sound_hook": evaluate_lane_output(
                    "",
                    card=card_haus,
                    expect="must_skip",
                    lane_spec=LaneSpec("sound_hook"),
                ),
                "gender_hook": evaluate_lane_output(
                    "Unnecessary hook about a neuter roof.",
                    card=card_haus,
                    expect="must_skip",
                    lane_spec=LaneSpec("gender_hook"),
                ),
            },
        ),
        CardEvalRecord(
            canonical_key="Gift|noun|n",
            stratum="false_friend",
            attempts=2,
            retries=1,
            latency_s=2.0,
            lane_checks={
                "sound_hook": evaluate_lane_output(
                    "Never accept a suspicious birthday present in German—it means poison.",
                    card=card_gift,
                    expect="must_generate",
                    lane_spec=LaneSpec("sound_hook"),
                ),
                "gender_hook": evaluate_lane_output(
                    "",
                    card=card_gift,
                    expect="optional",
                    lane_spec=LaneSpec("gender_hook"),
                ),
            },
        ),
        CardEvalRecord(
            canonical_key="Schild|noun|n",
            stratum="unpredictable_gender",
            attempts=1,
            retries=0,
            latency_s=3.0,
            lane_checks={
                "sound_hook": evaluate_lane_output(
                    "Picture a bright colour street sign hanging outside.",
                    card=card_schild,
                    expect="must_generate",
                    lane_spec=LaneSpec("sound_hook"),
                ),
                "gender_hook": evaluate_lane_output(
                    "",
                    card=card_schild,
                    expect="must_generate",
                    lane_spec=LaneSpec("gender_hook"),
                ),
            },
        ),
    ]

    report = compute_layer1_summary(records, lanes=("sound_hook", "gender_hook"))

    # Overall: 3 cards, 6 card-lane evals
    ov = report.overall
    assert ov.card_count == 3
    assert ov.evaluation_count == 6
    assert ov.must_skip_count == 2
    assert ov.must_skip_false_positives == 1
    assert ov.must_skip_fp_rate == pytest.approx(0.5)
    assert ov.must_generate_count == 3
    assert ov.must_generate_hits == 2
    assert ov.must_generate_recall == pytest.approx(2 / 3)
    # 5 of 6 pass hard QA (Schild sound_hook fails US English 'colour')
    assert ov.hard_qa_pass_count == 5
    assert ov.hard_qa_pass_rate == pytest.approx(5 / 6)
    assert ov.hard_qa_breakdown["us_english_only"] == 1
    # 1 of 3 cards retried
    assert ov.retry_card_count == 1
    assert ov.total_retries == 1
    assert ov.retry_rate == pytest.approx(1 / 3)
    # Latencies [1.0, 2.0, 3.0]: mean = 2.0, linear p95 = 2.9, 5141-card ETA = 10282.0s
    assert ov.mean_seconds_per_card == pytest.approx(2.0)
    assert ov.p95_seconds_per_card == pytest.approx(2.9)
    assert ov.projected_full_deck_cards == 5141
    assert ov.projected_full_deck_seconds == pytest.approx(10282.0)
    assert ov.projected_full_deck_hours == pytest.approx(10282.0 / 3600.0)

    # Per-lane checks
    assert set(report.by_lane.keys()) == {"sound_hook", "gender_hook"}
    assert report.by_lane["sound_hook"].must_skip_fp_rate == pytest.approx(0.0)
    assert report.by_lane["gender_hook"].must_skip_fp_rate == pytest.approx(1.0)
    assert report.by_lane["sound_hook"].must_generate_recall == pytest.approx(1.0)
    assert report.by_lane["gender_hook"].must_generate_recall == pytest.approx(0.0)

    # Per-stratum checks
    assert set(report.by_stratum.keys()) == {
        "must_skip",
        "false_friend",
        "unpredictable_gender",
    }
    assert report.by_stratum["must_skip"].must_skip_fp_rate == pytest.approx(0.5)
    assert report.by_stratum["false_friend"].retry_rate == pytest.approx(1.0)
    assert report.by_stratum["unpredictable_gender"].hard_qa_pass_rate == pytest.approx(
        0.5
    )


class _FakeLLMRunner:
    """Deterministic fake OpenAI-compatible local LLM boundary adapter."""

    def __init__(self, responses_by_lemma: dict[str, list[str]]) -> None:
        self._responses = {k: list(v) for k, v in responses_by_lemma.items()}
        self.calls: list[dict[str, object]] = []

    def chat_json(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 450,
        response_format: dict[str, object] | None = None,
    ) -> str:
        self.calls.append(
            {
                "messages": list(messages),
                "temperature": temperature,
                "max_tokens": max_tokens,
                "response_format": response_format,
            }
        )
        user_text = messages[1]["content"]
        for lemma, queue in self._responses.items():
            if f"lemma: {lemma})" in user_text:
                return queue.pop(0)
        raise AssertionError(f"Unexpected LLM prompt: {user_text}")


def _write_mini_golden_set(tmp_path: Path) -> Path:
    gs_path = tmp_path / "evals" / "golden" / "memory_hooks_v1.yaml"
    gs_path.parent.mkdir(parents=True, exist_ok=True)
    gs_path.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "task": "memory_hooks",
                "name": "memory_hooks_v1",
                "description": "Mini eval golden set",
                "items": [
                    {
                        "canonical_key": "Haus|noun|n",
                        "stratum": "must_skip",
                        "expect": "must_skip",
                        "notes": "Obvious cognate.",
                    },
                    {
                        "canonical_key": "Schild|noun|n",
                        "stratum": "unpredictable_gender",
                        "expect": "must_generate",
                        "lane_expects": {"gender_hook": "must_generate"},
                        "notes": "Neuter vs masculine homograph.",
                    },
                    {
                        "canonical_key": "Gift|noun|n",
                        "stratum": "false_friend",
                        "expect": "must_generate",
                        "notes": "False friend meaning poison.",
                    },
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    return gs_path


def test_run_eval_card_source_mode_writes_immutable_manifest_and_scores(
    tmp_path: Path,
) -> None:
    cards_dir, order_path = _seed_mini_deck(tmp_path)
    gs_path = _write_mini_golden_set(tmp_path)
    eval_dir = tmp_path / "data" / "eval"

    result = run_eval(
        golden_set_path=gs_path,
        task="memory_hooks",
        lanes=(LaneSpec("mnemonic"),),
        source_mode="card_source",
        cards_dir=cards_dir,
        order_path=order_path,
        eval_dir=eval_dir,
        run_id="baseline-card-source-001",
        git_info=("abc1234deadbeef", False),
        timestamp="2026-12-04T15:00:00Z",
    )

    run_dir = eval_dir / "memory_hooks" / "baseline-card-source-001"
    assert result.run_dir == run_dir
    assert (run_dir / "manifest.json").is_file()
    assert (run_dir / "outputs.json").is_file()
    assert (run_dir / "layer1_scores.json").is_file()

    # Round-trip load through public seam
    reloaded = load_eval_run(run_dir)
    assert reloaded.manifest.run_id == "baseline-card-source-001"
    assert reloaded.manifest.task == "memory_hooks"
    assert reloaded.manifest.lane == "mnemonic"
    assert reloaded.manifest.lanes == ("mnemonic",)
    assert reloaded.manifest.source_mode == "card_source"
    assert reloaded.manifest.generator_model == "card_source"
    assert reloaded.manifest.temperature is None
    assert reloaded.manifest.prompt_version == "card_source"
    assert len(reloaded.manifest.prompt_sha256) == 64
    assert reloaded.manifest.golden_set_sha256 == load_golden_set(gs_path).sha256
    assert reloaded.manifest.git_sha == "abc1234deadbeef"
    assert reloaded.manifest.git_dirty is False
    assert reloaded.manifest.timestamp == "2026-12-04T15:00:00Z"

    # Haus has mnemonic=None (skipped), Schild and Gift have mnemonics -> 0% FP, 100% recall
    assert reloaded.layer1.overall.must_skip_fp_rate == pytest.approx(0.0)
    assert reloaded.layer1.overall.must_generate_recall == pytest.approx(1.0)
    assert reloaded.layer1.overall.hard_qa_pass_rate == pytest.approx(1.0)
    assert reloaded.layer1.overall.retry_rate == pytest.approx(0.0)

    # Immutable run folder refuses overwrite
    with pytest.raises(ImmutableRunExistsError):
        run_eval(
            golden_set_path=gs_path,
            task="memory_hooks",
            lanes=(LaneSpec("mnemonic"),),
            source_mode="card_source",
            cards_dir=cards_dir,
            order_path=order_path,
            eval_dir=eval_dir,
            run_id="baseline-card-source-001",
            git_info=("abc1234deadbeef", False),
            timestamp="2026-12-04T15:00:00Z",
        )


def test_run_eval_local_llm_retries_fingerprints_prompt_and_lists_runs(
    tmp_path: Path,
) -> None:
    import json

    cards_dir, order_path = _seed_mini_deck(tmp_path)
    gs_path = _write_mini_golden_set(tmp_path)
    eval_dir = tmp_path / "data" / "eval"

    # Gift fails JSON on attempt 1, succeeds on attempt 2 -> 1 retry out of 3 cards
    fake_llm_1 = _FakeLLMRunner(
        {
            "Haus": [json.dumps({"sound_hook": "", "gender_hook": ""})],
            "Schild": [
                json.dumps(
                    {
                        "sound_hook": "Picture a shiny street sign shouting directions.",
                        "gender_hook": "A flat neuter street sign (das Schild) sits on a post.",
                    }
                )
            ],
            "Gift": [
                "not valid json {{{",
                json.dumps(
                    {
                        "sound_hook": "Never accept a suspicious birthday present in German—it means poison.",
                        "gender_hook": "A neuter vial (das Gift) hides dangerous venom.",
                    }
                ),
            ],
        }
    )

    ticks = iter([0.0, 1.0, 1.0, 2.5, 2.5, 5.0])

    run1 = run_eval(
        golden_set_path=gs_path,
        task="memory_hooks",
        lanes=(LaneSpec("sound_hook"), LaneSpec("gender_hook")),
        source_mode="local_llm",
        llm_runner=fake_llm_1,
        model="qwen3-30b-local",
        temperature=0.3,
        prompt_version="mh-multi-v1",
        system_prompt="Prompt A: generate concise US English hooks.",
        cards_dir=cards_dir,
        order_path=order_path,
        eval_dir=eval_dir,
        run_id="run-a",
        git_info=("1111111", True),
        timestamp="2026-12-04T15:10:00Z",
        clock=lambda: next(ticks),
    )

    assert run1.manifest.generator_model == "qwen3-30b-local"
    assert run1.manifest.temperature == 0.3
    assert run1.manifest.prompt_version == "mh-multi-v1"
    assert run1.manifest.git_dirty is True
    assert run1.manifest.lanes == ("sound_hook", "gender_hook")
    assert run1.layer1.overall.retry_card_count == 1
    assert run1.layer1.overall.total_retries == 1
    assert run1.layer1.overall.retry_rate == pytest.approx(1 / 3)
    assert run1.layer1.overall.must_skip_fp_rate == pytest.approx(0.0)
    assert run1.layer1.overall.must_generate_recall == pytest.approx(1.0)
    assert run1.layer1.overall.hard_qa_pass_rate == pytest.approx(1.0)
    # Latencies: 1.0, 1.5, 2.5 -> mean = 5/3
    assert run1.layer1.overall.mean_seconds_per_card == pytest.approx(5.0 / 3.0)

    # Editing prompt text changes prompt_sha256 automatically even with same prompt_version
    fake_llm_2 = _FakeLLMRunner(
        {
            "Haus": [json.dumps({"sound_hook": "", "gender_hook": ""})],
            "Schild": [
                json.dumps(
                    {
                        "sound_hook": "Picture a shiny street sign shouting directions.",
                        "gender_hook": "A flat neuter street sign (das Schild) sits on a post.",
                    }
                )
            ],
            "Gift": [
                json.dumps(
                    {
                        "sound_hook": "Never accept a suspicious birthday present in German—it means poison.",
                        "gender_hook": "A neuter vial (das Gift) hides dangerous venom.",
                    }
                )
            ],
        }
    )
    run2 = run_eval(
        golden_set_path=gs_path,
        task="memory_hooks",
        lanes=(LaneSpec("sound_hook"), LaneSpec("gender_hook")),
        source_mode="local_llm",
        llm_runner=fake_llm_2,
        model="qwen3-30b-local",
        temperature=0.3,
        prompt_version="mh-multi-v1",
        system_prompt="Prompt B: edited wording changes SHA-256 fingerprint.",
        cards_dir=cards_dir,
        order_path=order_path,
        eval_dir=eval_dir,
        run_id="run-b",
        git_info=("2222222", False),
        timestamp="2026-12-04T15:20:00Z",
    )

    assert run2.manifest.prompt_sha256 != run1.manifest.prompt_sha256

    listed = list_eval_runs(eval_dir, task="memory_hooks")
    assert [r.manifest.run_id for r in listed] == ["run-b", "run-a"]


def test_run_eval_retries_on_hard_qa_failure_and_supports_custom_task_and_card_field_mapping(
    tmp_path: Path,
) -> None:
    import json

    cards_dir, order_path = _seed_mini_deck(tmp_path)
    gs_path = tmp_path / "custom_task.yaml"
    gs_path.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "task": "etymology_polish",
                "items": [
                    {
                        "canonical_key": "Gift|noun|n",
                        "stratum": "false_friend",
                        "expect": "must_generate",
                        "notes": "Custom task check.",
                    }
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    eval_dir = tmp_path / "data" / "eval"

    # Attempt 1 fails UK English QA ('colour'), attempt 2 fixes it
    fake_llm = _FakeLLMRunner(
        {
            "Gift": [
                json.dumps(
                    {
                        "polished": "A dark green colour bottle warns that Gift means poison."
                    }
                ),
                json.dumps(
                    {
                        "polished": "A dark green color bottle warns that Gift means poison."
                    }
                ),
            ]
        }
    )

    llm_run = run_eval(
        golden_set_path=gs_path,
        lanes=(LaneSpec("polished"),),
        source_mode="local_llm",
        llm_runner=fake_llm,
        model="gemma-4-31b-it",
        temperature=0.2,
        cards_dir=cards_dir,
        order_path=order_path,
        eval_dir=eval_dir,
    )

    assert llm_run.manifest.task == "etymology_polish"
    assert llm_run.manifest.prompt_version == "etymology_polish_v1"
    assert llm_run.layer1.overall.retry_card_count == 1
    assert llm_run.layer1.overall.hard_qa_pass_rate == pytest.approx(1.0)
    assert len(fake_llm.calls) == 2

    # Card Source dotted field mapping (e.g. lane 'story_lane' -> Card.story.text)
    cs_run = run_eval(
        golden_set_path=gs_path,
        lanes=(LaneSpec("story_lane", card_field="story.text"),),
        source_mode="card_source",
        cards_dir=cards_dir,
        order_path=order_path,
        eval_dir=eval_dir,
        run_id="story-field-baseline",
    )
    assert cs_run.records[0].lane_checks["story_lane"].generated is True
    assert "geben" in cs_run.records[0].lane_checks["story_lane"].output


def test_evaluate_lane_output_upper_bounds_extra_markdown_and_self_redundancy() -> None:
    card = Card(
        canonical_key="Gift|noun|n",
        lemma="Gift",
        pos="noun",
        ipa="ɡɪft",
        definition="poison, venom",
        example=CardExample(
            de="Das **Gift** wirkt schnell.", en="The poison acts quickly."
        ),
        story=CardStory(
            text="From geben (to give): originally a dose given as medicine, later narrowed to poison.",
            wiktionary_quote="From geben, originally a dose given.",
        ),
    )
    lane = LaneSpec(
        name="mnemonic",
        length_bounds=LengthBounds(
            min_chars=12, max_chars=80, max_words=12, max_sentences=2
        ),
    )

    too_many_chars = evaluate_lane_output(
        "A" * 85, card=card, expect="must_generate", lane_spec=lane
    )
    assert too_many_chars.length_bounds_ok is False
    assert any(
        f.startswith("length_too_long_chars:") for f in too_many_chars.hard_qa_failures
    )

    too_many_words = evaluate_lane_output(
        "one two three four five six seven eight nine ten eleven twelve thirteen",
        card=card,
        expect="must_generate",
        lane_spec=lane,
    )
    assert too_many_words.length_bounds_ok is False
    assert any(
        f.startswith("length_too_long_words:") for f in too_many_words.hard_qa_failures
    )

    too_many_sents = evaluate_lane_output(
        "First crisp clue. Second crisp clue. Third extra clue.",
        card=card,
        expect="must_generate",
        lane_spec=lane,
    )
    assert too_many_sents.length_bounds_ok is False
    assert any(
        f.startswith("too_many_sentences:") for f in too_many_sents.hard_qa_failures
    )

    for bad_md_text in (
        "Use `Gift` carefully because it means poison.",
        "See [poison](https://example.com) for the full meaning.",
        "Intro line\n# Heading inside a hook",
    ):
        chk = evaluate_lane_output(
            bad_md_text, card=card, expect="must_generate", lane_spec=lane
        )
        assert chk.no_html_or_markdown is False
        assert "markdown" in chk.hard_qa_failures

    ctrl_chk = evaluate_lane_output(
        "Watch out for\x7f hidden poison inside a German gift.",
        card=card,
        expect="must_generate",
        lane_spec=lane,
    )
    assert ctrl_chk.no_html_or_markdown is False
    assert "invalid_control_chars" in ctrl_chk.hard_qa_failures

    # Lanes evaluating definition or story.text directly must not self-flag redundancy
    def_lane_chk = evaluate_lane_output(
        "poison, venom",
        card=card,
        expect="must_generate",
        lane_spec=LaneSpec("definition"),
    )
    assert def_lane_chk.redundant_with_definition is False

    story_lane_chk = evaluate_lane_output(
        card.story.text,  # type: ignore[union-attr]
        card=card,
        expect="must_generate",
        lane_spec=LaneSpec("story_eval", card_field="story.text"),
    )
    assert story_lane_chk.redundant_with_story is False


def test_run_eval_strict_json_constant_temperature_and_single_attempt_schema(
    tmp_path: Path,
) -> None:
    import json

    cards_dir, order_path = _seed_mini_deck(tmp_path)
    gs_path = tmp_path / "single.yaml"
    gs_path.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "task": "memory_hooks",
                "items": [
                    {
                        "canonical_key": "Gift|noun|n",
                        "stratum": "false_friend",
                        "expect": "must_generate",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    eval_dir = tmp_path / "data" / "eval"

    # 1. max_attempts=1 still sends response_format schema and rejects markdown-fenced JSON
    fenced_llm = _FakeLLMRunner(
        {"Gift": ['```json\n{"mnemonic": "Poisonous surprise present."}\n```']}
    )
    r1 = run_eval(
        golden_set_path=gs_path,
        lanes=(LaneSpec("mnemonic"),),
        source_mode="local_llm",
        llm_runner=fenced_llm,
        temperature=0.35,
        max_attempts=1,
        cards_dir=cards_dir,
        order_path=order_path,
        eval_dir=eval_dir,
        run_id="strict-json-single-attempt",
    )
    assert fenced_llm.calls[0]["response_format"] is not None
    assert fenced_llm.calls[0]["temperature"] == 0.35
    assert r1.records[0].lane_checks["mnemonic"].valid_json is False
    assert r1.layer1.overall.hard_qa_pass_rate == pytest.approx(0.0)

    # 2. Control chars and multiline markdown inside JSON are NOT stripped before QA,
    #    and retries preserve the exact manifest temperature
    ctrl_then_clean = _FakeLLMRunner(
        {
            "Gift": [
                json.dumps({"mnemonic": "Line one\n# Markdown heading\x7f poison."}),
                json.dumps(
                    {
                        "mnemonic": "Never accept a suspicious birthday present—it means poison."
                    }
                ),
            ]
        }
    )
    r2 = run_eval(
        golden_set_path=gs_path,
        lanes=(LaneSpec("mnemonic"),),
        source_mode="local_llm",
        llm_runner=ctrl_then_clean,
        temperature=0.35,
        max_attempts=2,
        cards_dir=cards_dir,
        order_path=order_path,
        eval_dir=eval_dir,
        run_id="constant-temp-retry",
    )
    assert [c["temperature"] for c in ctrl_then_clean.calls] == [0.35, 0.35]
    assert r2.records[0].retries == 1
    assert r2.layer1.overall.hard_qa_pass_rate == pytest.approx(1.0)


def test_public_execute_local_llm_eval_and_status_self_judge_with_baseline(
    tmp_path: Path,
) -> None:
    """Public execute_local_llm_eval works cleanly and render_eval_status marks self-judged candidates non-promotable."""
    import json

    from rich.console import Console

    from anki_german.eval_engine import (
        CommittedBaseline,
        EvalStatusSummary,
        RunJudgeStatus,
        TaskEvalStatus,
        _recommend_next_step_for_task,
        build_eval_user_prompt,
        default_system_prompt,
        execute_local_llm_eval,
        load_golden_set,
        render_eval_status,
        resolve_golden_items,
    )

    cards_dir, order_path = _seed_mini_deck(tmp_path)
    gs_path = tmp_path / "mini.yaml"
    gs_path.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "task": "memory_hooks",
                "items": [
                    {
                        "canonical_key": "Gift|noun|n",
                        "stratum": "false_friend",
                        "expect": "must_generate",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    golden = load_golden_set(gs_path)
    resolved = resolve_golden_items(golden, cards_dir=cards_dir, order_path=order_path)
    lanes = (LaneSpec("mnemonic"),)
    sys_p = default_system_prompt("memory_hooks", lanes)
    pairs = [
        (
            it.card.canonical_key,
            sys_p,
            build_eval_user_prompt(it, task="memory_hooks", lanes=lanes),
        )
        for it in resolved
    ]
    fake_llm = _FakeLLMRunner(
        {
            "Gift": [
                json.dumps(
                    {
                        "mnemonic": "Never open a suspicious German Gift—it contains poison."
                    }
                )
            ]
        }
    )
    records = execute_local_llm_eval(
        resolved,
        pairs,
        lanes,
        task="memory_hooks",
        model="gemma-4-31b-it",
        base_url="http://127.0.0.1:1234/v1",
        temperature=0.2,
        max_tokens=450,
        max_attempts=2,
        llm_runner=fake_llm,
    )
    assert len(records) == 1
    assert records[0].lane_checks["mnemonic"].hard_qa_pass is True

    # Verify Latest Candidate line and next step when a baseline exists and candidate is self-judged
    eval_dir = tmp_path / "data" / "eval"
    cand_run = run_eval(
        golden_set_path=gs_path,
        lanes=lanes,
        source_mode="local_llm",
        llm_runner=_FakeLLMRunner(
            {
                "Gift": [
                    json.dumps(
                        {
                            "mnemonic": "Never open a suspicious German Gift—it contains poison."
                        }
                    )
                ]
            }
        ),
        model="qwen3-32b-local",
        cards_dir=cards_dir,
        order_path=order_path,
        eval_dir=eval_dir,
        run_id="cand-self-1",
        timestamp="2026-12-04T18:00:00Z",
    )
    baseline = CommittedBaseline(
        task="memory_hooks",
        run_id="base-1",
        lane="mnemonic",
        lanes=("mnemonic",),
        generator_model="gemma-4-31b-it",
        temperature=0.2,
        prompt_version="v1",
        prompt_sha256="a" * 64,
        golden_set_path=str(gs_path),
        golden_set_sha256=golden.sha256,
        promoted_at="2026-12-04T17:00:00Z",
        run_timestamp="2026-12-04T17:00:00Z",
        hard_qa_pass_rate=1.0,
        must_skip_fp_rate=0.0,
        must_generate_recall=1.0,
        redundancy_rate=0.0,
        mean_seconds_per_card=0.5,
        projected_full_deck_hours=0.7,
        path=tmp_path / "evals" / "baselines" / "memory_hooks.yaml",
    )
    self_rj = RunJudgeStatus(
        judge_id="self-j1",
        mode="single",
        judge_models=("qwen3-32b-local",),
        judge_prompt_version="v1",
        judge_prompt_sha256="b" * 64,
        mean_composite=4.8,
        keep_rate=1.0,
        tie_break_count=0,
        calibrated=False,
        uncalibrated_models=(),
        failed_models=(),
        self_judge_used=True,
    )
    rec = _recommend_next_step_for_task(
        "memory_hooks",
        baseline,
        [cand_run],
        latest_run_judge=self_rj,
        active_judge=self_rj,
        active_judge_run_id="cand-self-1",
    )
    assert "eval promote" not in rec.lower()
    assert "non-promotable" in rec.lower()
    assert "eval judge cand-self-1" in rec.lower()

    summary = EvalStatusSummary(
        eval_dir=eval_dir,
        baselines_dir=tmp_path / "evals" / "baselines",
        tasks=(
            TaskEvalStatus(
                task="memory_hooks",
                baseline=baseline,
                latest_runs=(cand_run,),
                recommended_next_step=rec,
                run_judges={"cand-self-1": self_rj},
                active_judge=self_rj,
                active_judge_run_id="cand-self-1",
                active_judge_calibrated=False,
            ),
        ),
        recommended_next_step=rec,
    )
    con = Console(record=True, width=160)
    render_eval_status(con, summary)
    rendered = con.export_text().lower()
    assert "latest candidate:" in rendered
    assert "self-judge / non-promotable" in rendered
    assert "self/non-promotable" in rendered


def test_evaluate_lane_output_shared_layer1_qa_and_legacy_deserialization() -> None:
    from anki_german.eval_engine import LaneCheckResult
    from anki_german.mnemonics import HOOK_LANES

    # Canonical LaneSpecs automatically resolve lane LengthBounds and YAML card_field
    assert LaneSpec("grounded").length_bounds == HOOK_LANES["grounded"].length_bounds
    assert LaneSpec("grounded").resolved_card_field == "mnemonic"
    assert LaneSpec("vivid").length_bounds == HOOK_LANES["vivid"].length_bounds
    assert LaneSpec("vivid").resolved_card_field == "hook_vivid"
    assert LaneSpec("gender").length_bounds == HOOK_LANES["gender"].length_bounds
    assert LaneSpec("gender").resolved_card_field == "hook_gender"
    custom_bounds = LengthBounds(
        min_chars=5, max_chars=99, max_words=15, max_sentences=1
    )
    assert (
        LaneSpec("grounded", length_bounds=custom_bounds).length_bounds == custom_bounds
    )
    assert LaneSpec("sound_hook").resolved_card_field == "sound_hook"

    schild = Card(
        canonical_key="Schild|noun|n",
        lemma="Schild",
        pos="noun",
        ipa="ʃɪlt",
        morphology={"gender": "n", "article": "das"},
        definition="sign, nameplate",
        example=CardExample(
            de="Das **Schild** hängt dort.", en="The sign hangs there."
        ),
    )

    # 1. Fabricated etymology is hard-rejected
    fake_etym = evaluate_lane_output(
        "Schild comes from Old High German for a wooden board.",
        card=schild,
        expect="must_generate",
        lane_spec=LaneSpec("grounded"),
    )
    assert fake_etym.no_fabricated_etymology_ok is False
    assert fake_etym.hard_qa_pass is False
    assert any(
        f.startswith("fabricated_etymology:") for f in fake_etym.hard_qa_failures
    )

    # 2. Gender article consistency on gender lane + homograph contrast allowance
    missing_art = evaluate_lane_output(
        "A flat street sign sits on a shiny metal post.",
        card=schild,
        expect="must_generate",
        lane_spec=LaneSpec("gender"),
    )
    assert missing_art.gender_article_ok is False
    assert missing_art.hard_qa_pass is False

    conflict_non_homograph = evaluate_lane_output(
        "Das Schild is a sign, unlike der Schild for a shield.",
        card=schild,
        expect="must_generate",
        lane_spec=LaneSpec("gender"),
        is_multi_gender_homograph=False,
    )
    assert conflict_non_homograph.gender_article_ok is False

    contrast_homograph = evaluate_lane_output(
        "Das Schild is a sign, unlike der Schild for a shield.",
        card=schild,
        expect="must_generate",
        lane_spec=LaneSpec("gender"),
        is_multi_gender_homograph=True,
        anchor="metal signpost",
        triage_tier="high_priority",
    )
    assert contrast_homograph.gender_article_ok is True
    assert contrast_homograph.hard_qa_pass is True
    assert contrast_homograph.anchor == "metal signpost"
    assert contrast_homograph.triage_tier == "high_priority"

    # 3. Boilerplate "Think of ..." is non-blocking in card_source mode, hard-fail in generation mode
    think_text = "Think of a bright neon street sign glowing on a post."
    cs_chk = evaluate_lane_output(
        think_text,
        card=schild,
        expect="must_generate",
        lane_spec=LaneSpec("grounded"),
        enforce_generation_guards=False,
    )
    assert cs_chk.boilerplate_opener is True
    assert cs_chk.hard_qa_pass is True

    gen_chk = evaluate_lane_output(
        think_text,
        card=schild,
        expect="must_generate",
        lane_spec=LaneSpec("grounded"),
        enforce_generation_guards=True,
    )
    assert gen_chk.boilerplate_opener is True
    assert gen_chk.hard_qa_pass is False
    assert "boilerplate_opener" in gen_chk.hard_qa_failures

    # 4. Cross-lane overlap >= 0.50 fails in generation mode
    overlap_chk = evaluate_lane_output(
        "A neon street sign glowing brightly on a post.",
        card=schild,
        expect="must_generate",
        lane_spec=LaneSpec("vivid"),
        enforce_generation_guards=True,
        cross_lane_overlap=0.75,
    )
    assert overlap_chk.cross_lane_overlap == 0.75
    assert overlap_chk.hard_qa_pass is False
    assert any(
        f.startswith("cross_lane_overlap:") for f in overlap_chk.hard_qa_failures
    )

    # 5. Legacy v1 outputs.json LaneCheckResult dict deserializes with safe defaults
    legacy_payload = {
        "lane": "mnemonic",
        "expect": "must_generate",
        "output": "A bright street sign glows on a post.",
        "generated": True,
        "valid_json": True,
        "no_html_or_markdown": True,
        "us_english_ok": True,
        "classroom_safe_ok": True,
        "length_bounds_ok": True,
        "hard_qa_pass": True,
        "hard_qa_failures": [],
        "definition_overlap": 0.1,
        "story_overlap": 0.0,
        "redundant_with_definition": False,
        "redundant_with_story": False,
        "redundant_any": False,
        "false_positive": False,
        "missed_must_generate": False,
    }
    reloaded = LaneCheckResult.from_dict(legacy_payload)
    assert reloaded.no_fabricated_etymology_ok is True
    assert reloaded.gender_article_ok is True
    assert reloaded.boilerplate_opener is False
    assert reloaded.anchor == ""
    assert reloaded.cross_lane_overlap == 0.0
    assert reloaded.triage_tier == ""


def test_run_eval_three_lane_local_llm_uses_triage_per_lane_temps_anchors_and_dedup(
    tmp_path: Path,
) -> None:
    import json

    cards_dir = tmp_path / "deck" / "cards"
    order_path = tmp_path / "deck" / "order.yaml"
    cards = {
        "Winter|noun|m": Card(
            canonical_key="Winter|noun|m",
            lemma="Winter",
            pos="noun",
            ipa="ˈvɪntɐ",
            morphology={"gender": "m", "article": "der"},
            definition="winter",
            example=CardExample(
                de="Der **Winter** ist kalt.", en="The winter is cold."
            ),
        ),
        "See|noun|m": Card(
            canonical_key="See|noun|m",
            lemma="See",
            pos="noun",
            ipa="zeː",
            morphology={"gender": "m", "article": "der"},
            definition="lake",
            example=CardExample(de="Der **See** ist tief.", en="The lake is deep."),
        ),
        "See|noun|f": Card(
            canonical_key="See|noun|f",
            lemma="See",
            pos="noun",
            ipa="zeː",
            morphology={"gender": "f", "article": "die"},
            definition="sea, ocean",
            example=CardExample(de="Die **See** ist rau.", en="The sea is rough."),
        ),
        "Gift|noun|n": Card(
            canonical_key="Gift|noun|n",
            lemma="Gift",
            pos="noun",
            ipa="ɡɪft",
            morphology={"gender": "n", "article": "das"},
            definition="poison, venom",
            example=CardExample(
                de="Das **Gift** wirkt schnell.", en="The poison acts quickly."
            ),
        ),
    }
    save_cards(cards, cards_dir, write_all_shards=False)
    manifest = DeckOrder(
        schema_version=ORDER_SCHEMA_VERSION,
        policy=OrderPolicy(a1_floor=1, min_lead_time=1),
        summary=OrderSummary(
            total_count=4, core_count=4, pulled_forward_count=0, added_root_count=0
        ),
        sign_off=OrderSignOff(),
        scheduling_overrides=SchedulingOverrides(),
        order=[
            OrderEntry(key="Winter|noun|m", origin="core", freq_rank=200),
            OrderEntry(key="See|noun|m", origin="core", freq_rank=600),
            OrderEntry(key="See|noun|f", origin="core", freq_rank=700),
            OrderEntry(key="Gift|noun|n", origin="core", freq_rank=1200),
        ],
    )
    save_order(manifest, order_path)

    gs_path = tmp_path / "three_lane_golden.yaml"
    gs_path.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "task": "memory_hooks",
                "name": "three_lane_mini",
                "items": [
                    {
                        "canonical_key": "Winter|noun|m",
                        "stratum": "must_skip",
                        "expect": "must_skip",
                        "notes": "Exact spelling cognate.",
                    },
                    {
                        "canonical_key": "See|noun|m",
                        "stratum": "unpredictable_gender",
                        "expect": "must_generate",
                        "lane_expects": {
                            "grounded": "must_generate",
                            "vivid": "must_generate",
                            "gender": "must_generate",
                        },
                        "notes": "Multi-gender homograph.",
                    },
                    {
                        "canonical_key": "Gift|noun|n",
                        "stratum": "false_friend",
                        "expect": "must_generate",
                        "lane_expects": {
                            "gender": "optional",
                        },
                        "notes": "Classic false friend.",
                    },
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    class _ThreeLaneFakeRunner:
        def __init__(self) -> None:
            self.calls: list[dict[str, object]] = []

        def chat_json(
            self,
            messages: list[dict[str, str]],
            *,
            temperature: float = 0.2,
            max_tokens: int = 450,
            response_format: dict[str, object] | None = None,
        ) -> str:
            self.calls.append(
                {
                    "messages": [dict(m) for m in messages],
                    "temperature": temperature,
                    "response_format": response_format,
                }
            )
            user_prompt = messages[1]["content"]
            if "lemma: Winter)" in user_prompt:
                assert "Lane: gender" in user_prompt, (
                    "Winter grounded/vivid must be skipped by triage with zero LLM calls"
                )
                return json.dumps(
                    {"skip": True, "article": "", "anchor": "", "hook": ""}
                )
            if "lemma: See)" in user_prompt:
                if "Lane: grounded" in user_prompt:
                    return json.dumps(
                        {
                            "skip": False,
                            "anchor": "alpine dock",
                            "anchor_type": "conceptual_bridge",
                            "hook": "Stand on an alpine dock to view der See, a calm freshwater lake.",
                        }
                    )
                if "Lane: vivid" in user_prompt:
                    # Must receive freshly generated grounded hook in user prompt
                    assert "Stand on an alpine dock" in user_prompt
                    return json.dumps(
                        {
                            "skip": False,
                            "anchor": "neon submarine",
                            "scene_action": "splashing ducks",
                            "hook": "A neon submarine pops out of a mountain lake splashing startled ducks.",
                        }
                    )
                if "Lane: gender" in user_prompt:
                    assert "die See" in user_prompt
                    return json.dumps(
                        {
                            "skip": False,
                            "article": "der",
                            "anchor": "bearded skipper",
                            "hook": "A bearded skipper crosses der See (lake), contrasting with die See (ocean).",
                        }
                    )
            if "lemma: Gift)" in user_prompt:
                if "Lane: grounded" in user_prompt:
                    return json.dumps(
                        {
                            "skip": False,
                            "anchor": "wrapped flask",
                            "anchor_type": "contrast",
                            "hook": "Never accept a wrapped birthday flask labeled Gift—in German it means poison.",
                        }
                    )
                if "Lane: vivid" in user_prompt:
                    # Always emits boilerplate "Think of ..." -> exhausts retries and fails closed
                    return json.dumps(
                        {
                            "skip": False,
                            "anchor": "green potion",
                            "scene_action": "bubbling wildly",
                            "hook": "Think of a green potion bubbling over a ribbon box.",
                        }
                    )
                if "Lane: gender" in user_prompt:
                    return json.dumps(
                        {
                            "skip": False,
                            "article": "das",
                            "anchor": "glass vial",
                            "hook": "Seal the toxic glass vial tightly as neuter das Gift.",
                        }
                    )
            raise AssertionError(f"Unexpected prompt: {user_prompt}")

    fake = _ThreeLaneFakeRunner()
    eval_dir = tmp_path / "data" / "eval"

    # Pass vivid BEFORE grounded to verify grounded still runs before vivid for context
    res = run_eval(
        golden_set_path=gs_path,
        task="memory_hooks",
        lanes=(LaneSpec("vivid"), LaneSpec("grounded"), LaneSpec("gender")),
        source_mode="local_llm",
        llm_runner=fake,
        model="gemma-4-31b-it",
        cards_dir=cards_dir,
        order_path=order_path,
        eval_dir=eval_dir,
        run_id="three-lane-run-1",
        git_info=("abc1234", False),
        timestamp="2026-12-05T02:00:00Z",
    )

    reloaded = load_eval_run(res.run_dir)
    assert reloaded.manifest.lanes == ("vivid", "grounded", "gender")
    assert reloaded.manifest.temperature is None
    assert reloaded.manifest.lane_temperatures == {
        "vivid": 0.70,
        "grounded": 0.35,
        "gender": 0.35,
    }

    by_key = {rec.canonical_key: rec for rec in reloaded.records}
    # Winter: grounded & vivid skipped via triage (0 LLM calls), gender skipped by model (1 call)
    winter_rec = by_key["Winter|noun|m"]
    assert winter_rec.attempts == 1
    assert winter_rec.lane_checks["grounded"].triage_tier == "skip_obvious"
    assert winter_rec.lane_checks["vivid"].triage_tier == "skip_obvious"
    assert winter_rec.lane_checks["gender"].triage_tier == "standard_review"
    assert winter_rec.lane_checks["grounded"].output == ""
    assert winter_rec.lane_checks["vivid"].output == ""
    assert winter_rec.lane_checks["gender"].output == ""

    # See: all 3 lanes pass with anchors and triage_tier recorded
    see_rec = by_key["See|noun|m"]
    assert see_rec.attempts == 3
    assert see_rec.lane_checks["grounded"].anchor == "alpine dock"
    assert see_rec.lane_checks["vivid"].anchor == "neon submarine"
    assert see_rec.lane_checks["gender"].anchor == "bearded skipper"
    assert see_rec.lane_checks["gender"].triage_tier == "high_priority"
    assert see_rec.lane_checks["gender"].hard_qa_pass is True

    # Gift: vivid failed closed to "" after 3 attempts with boilerplate_opener recorded
    gift_rec = by_key["Gift|noun|n"]
    assert gift_rec.lane_checks["grounded"].hard_qa_pass is True
    assert gift_rec.lane_checks["vivid"].output == ""
    assert gift_rec.lane_checks["vivid"].generated is False
    assert gift_rec.lane_checks["vivid"].hard_qa_pass is False
    assert "boilerplate_opener" in gift_rec.lane_checks["vivid"].hard_qa_failures
    assert reloaded.layer1.by_lane["vivid"].hard_qa_breakdown["boilerplate_opener"] == 1
    assert reloaded.layer1.by_lane["grounded"].hard_qa_pass_rate == 1.0
    assert reloaded.layer1.by_lane["gender"].hard_qa_pass_rate == 1.0

    # Verify per-lane temperatures passed to runner (0.35 for grounded/gender, 0.70 for vivid)
    temps_by_lane: dict[str, set[float]] = {}
    for call in fake.calls:
        usr = call["messages"][1]["content"]  # type: ignore[index]
        for ln in ("grounded", "vivid", "gender"):
            if f"Lane: {ln}" in usr:
                temps_by_lane.setdefault(ln, set()).add(float(call["temperature"]))  # type: ignore[arg-type]
    assert temps_by_lane == {"grounded": {0.35}, "vivid": {0.70}, "gender": {0.35}}

    # Explicit temperature override applies across canonical lanes
    fake_override = _ThreeLaneFakeRunner()
    res_ovr = run_eval(
        golden_set_path=gs_path,
        task="memory_hooks",
        lanes=("grounded", "gender"),
        source_mode="local_llm",
        llm_runner=fake_override,
        model="gemma-4-31b-it",
        temperature=0.42,
        cards_dir=cards_dir,
        order_path=order_path,
        eval_dir=eval_dir,
        run_id="three-lane-run-override",
        git_info=("abc1234", False),
        timestamp="2026-12-05T02:05:00Z",
    )
    assert res_ovr.manifest.temperature == 0.42
    assert {call["temperature"] for call in fake_override.calls} == {0.42}
