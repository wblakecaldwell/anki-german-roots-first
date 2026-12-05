"""Offline CLI tests for `anki-german eval run`, `anki-german eval status`, and `benchmark-models`."""

from __future__ import annotations

import json
from pathlib import Path

import yaml
from click.testing import CliRunner

import anki_german.cli as cli_mod
import anki_german.eval_engine as eval_mod
from anki_german.cli import main
from anki_german.store import (
    ORDER_SCHEMA_VERSION,
    Card,
    CardExample,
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


def _seed_cli_eval_fixture(tmp_path: Path) -> tuple[Path, Path, Path]:
    cards_dir = tmp_path / "deck" / "cards"
    order_path = tmp_path / "deck" / "order.yaml"
    gs_path = tmp_path / "evals" / "golden" / "memory_hooks_v1.yaml"
    gs_path.parent.mkdir(parents=True, exist_ok=True)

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
            story=CardStory(
                text="From geben (to give): originally a dose given, later narrowed to poison.",
                wiktionary_quote="From geben, originally a dose given.",
            ),
            mnemonic="Never accept a suspicious birthday present in German—it means poison.",
        ),
    }
    save_cards(cards, cards_dir, write_all_shards=False)
    manifest = DeckOrder(
        schema_version=ORDER_SCHEMA_VERSION,
        policy=OrderPolicy(a1_floor=1, min_lead_time=1),
        summary=OrderSummary(
            total_count=2, core_count=2, pulled_forward_count=0, added_root_count=0
        ),
        sign_off=OrderSignOff(),
        scheduling_overrides=SchedulingOverrides(),
        order=[
            OrderEntry(key="Haus|noun|n", origin="core", freq_rank=120),
            OrderEntry(key="Gift|noun|n", origin="core", freq_rank=2800),
        ],
    )
    save_order(manifest, order_path)

    gs_path.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "task": "memory_hooks",
                "name": "memory_hooks_v1",
                "description": "CLI test Golden Set",
                "items": [
                    {
                        "canonical_key": "Haus|noun|n",
                        "stratum": "must_skip",
                        "expect": "must_skip",
                        "notes": "Obvious cognate.",
                    },
                    {
                        "canonical_key": "Gift|noun|n",
                        "stratum": "false_friend",
                        "expect": "must_generate",
                        "notes": "False friend.",
                    },
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    return cards_dir, order_path, gs_path


def test_cli_eval_run_card_source_and_refuses_duplicate_run_id(tmp_path: Path) -> None:
    cards_dir, order_path, gs_path = _seed_cli_eval_fixture(tmp_path)
    eval_dir = tmp_path / "data" / "eval"

    runner = CliRunner()
    res = runner.invoke(
        main,
        [
            "eval",
            "run",
            "--golden-set",
            str(gs_path),
            "--source",
            "card-source",
            "--lane",
            "mnemonic",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--eval-dir",
            str(eval_dir),
            "--run-id",
            "cs-baseline-1",
            "--width",
            "120",
        ],
    )
    assert res.exit_code == 0, res.output
    run_dir = eval_dir / "memory_hooks" / "cs-baseline-1"
    assert (run_dir / "manifest.json").is_file()
    assert (run_dir / "outputs.json").is_file()
    assert (run_dir / "layer1_scores.json").is_file()
    assert "cs-baseline-1" in res.output
    assert "5,141" in res.output

    # Re-running with same run_id must fail cleanly (immutable folder)
    dup = runner.invoke(
        main,
        [
            "eval",
            "run",
            "--golden-set",
            str(gs_path),
            "--source",
            "card-source",
            "--lane",
            "mnemonic",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--eval-dir",
            str(eval_dir),
            "--run-id",
            "cs-baseline-1",
        ],
    )
    assert dup.exit_code == 1
    assert "already exists" in dup.output.lower() or "overwrite" in dup.output.lower()


def test_cli_eval_run_local_llm_with_custom_prompt_file_and_multi_lane(
    tmp_path: Path, monkeypatch
) -> None:
    cards_dir, order_path, gs_path = _seed_cli_eval_fixture(tmp_path)
    eval_dir = tmp_path / "data" / "eval"
    prompt_file = tmp_path / "custom_prompt.txt"
    prompt_file.write_text(
        "Custom prompt for memory hooks evaluation.", encoding="utf-8"
    )

    class _MockEvalLLMRunner:
        def __init__(self, **kwargs) -> None:
            self.model = kwargs.get("model", "gemma-4-31b-it")

        def close(self) -> None:
            pass

        def chat_json(self, messages, **kwargs) -> str:
            user_prompt = messages[-1]["content"]
            if "lemma: Haus)" in user_prompt:
                return json.dumps({"sound_hook": "", "gender_hook": ""})
            if "lemma: Gift)" in user_prompt:
                return json.dumps(
                    {
                        "sound_hook": "Never accept a suspicious birthday present in German—it means poison.",
                        "gender_hook": "A neuter vial (das Gift) hides dangerous venom.",
                    }
                )
            raise AssertionError(f"Unexpected prompt: {user_prompt}")

    monkeypatch.setattr(eval_mod, "LLMRunner", _MockEvalLLMRunner)

    runner = CliRunner()
    res = runner.invoke(
        main,
        [
            "eval",
            "run",
            "--golden-set",
            str(gs_path),
            "--source",
            "local-llm",
            "--lane",
            "sound_hook",
            "--lane",
            "gender_hook",
            "--model",
            "qwen3-local-test",
            "--temperature",
            "0.25",
            "--prompt-version",
            "custom-v2",
            "--prompt-file",
            str(prompt_file),
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--eval-dir",
            str(eval_dir),
            "--run-id",
            "llm-cand-1",
            "--width",
            "120",
        ],
    )
    assert res.exit_code == 0, res.output
    manifest = json.loads(
        (eval_dir / "memory_hooks" / "llm-cand-1" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    assert manifest["generator_model"] == "qwen3-local-test"
    assert manifest["temperature"] == 0.25
    assert manifest["prompt_version"] == "custom-v2"
    assert manifest["lanes"] == ["sound_hook", "gender_hook"]


def test_cli_eval_status_empty_baseline_and_candidate_next_steps(
    tmp_path: Path,
) -> None:
    cards_dir, order_path, gs_path = _seed_cli_eval_fixture(tmp_path)
    eval_dir = tmp_path / "data" / "eval"
    baselines_dir = tmp_path / "evals" / "baselines"

    runner = CliRunner()

    # 1. Empty state -> plain-English guidance to run Card Source baseline
    empty_res = runner.invoke(
        main,
        [
            "eval",
            "status",
            "--eval-dir",
            str(eval_dir),
            "--baselines-dir",
            str(baselines_dir),
            "--width",
            "120",
        ],
    )
    assert empty_res.exit_code == 0, empty_res.output
    assert "no evaluation runs" in empty_res.output.lower()
    assert "next step" in empty_res.output.lower()

    # 2. Record a Card Source run -> status recommends evaluating a local model candidate
    run_res = runner.invoke(
        main,
        [
            "eval",
            "run",
            "--golden-set",
            str(gs_path),
            "--source",
            "card-source",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--eval-dir",
            str(eval_dir),
            "--run-id",
            "cs-run-1",
        ],
    )
    assert run_res.exit_code == 0, run_res.output

    cs_status = runner.invoke(
        main,
        [
            "eval",
            "status",
            "--eval-dir",
            str(eval_dir),
            "--baselines-dir",
            str(baselines_dir),
            "--width",
            "120",
        ],
    )
    assert cs_status.exit_code == 0, cs_status.output
    assert "cs-run-1" in cs_status.output
    assert "no committed baseline" in cs_status.output.lower()
    assert "local model" in cs_status.output.lower()

    # 3. Add a committed baseline YAML -> status displays baseline + compares against latest run
    baselines_dir.mkdir(parents=True, exist_ok=True)
    (baselines_dir / "memory_hooks.yaml").write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "task": "memory_hooks",
                "run_id": "champ-run-0",
                "lane": "mnemonic",
                "lanes": ["mnemonic"],
                "generator_model": "gemma-4-31b-it",
                "temperature": 0.2,
                "prompt_version": "memory_hooks_v1",
                "prompt_sha256": "a" * 64,
                "golden_set_path": str(gs_path),
                "golden_set_sha256": "b" * 64,
                "promoted_at": "2026-12-04T12:00:00Z",
                "layer1": {
                    "overall": {
                        "hard_qa_pass_rate": 1.0,
                        "must_skip_fp_rate": 0.0,
                        "must_generate_recall": 0.9,
                        "redundancy_rate": 0.05,
                        "mean_seconds_per_card": 1.5,
                        "projected_full_deck_hours": 2.14,
                    }
                },
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    with_base = runner.invoke(
        main,
        [
            "eval",
            "status",
            "--eval-dir",
            str(eval_dir),
            "--baselines-dir",
            str(baselines_dir),
            "--width",
            "120",
        ],
    )
    assert with_base.exit_code == 0, with_base.output
    assert "champ-run-0" in with_base.output
    assert "gemma-4-31b-it" in with_base.output
    assert "cs-run-1" in with_base.output


def test_benchmark_models_command_remains_intact() -> None:
    runner = CliRunner()
    res = runner.invoke(main, ["benchmark-models", "--help"])
    assert res.exit_code == 0, res.output
    assert "--plan" in res.output
    assert "--models" in res.output
    assert "--count" in res.output
    assert "benchmark-models" in cli_mod.main.commands


def test_cli_eval_status_reports_layer1_issues_and_clean_candidate_guidance(
    tmp_path: Path, monkeypatch
) -> None:
    cards_dir, order_path, gs_path = _seed_cli_eval_fixture(tmp_path)
    eval_dir = tmp_path / "data" / "eval"
    baselines_dir = tmp_path / "evals" / "baselines"

    class _FailingLLMRunner:
        def __init__(self, **kwargs) -> None:
            pass

        def close(self) -> None:
            pass

        def chat_json(self, messages, **kwargs) -> str:
            user_prompt = messages[1]["content"]
            if "lemma: Haus)" in user_prompt:
                # False positive on must_skip!
                return json.dumps({"mnemonic": "A warm house where you live happily."})
            return json.dumps(
                {
                    "mnemonic": "Never accept a suspicious birthday present—it means poison."
                }
            )

    monkeypatch.setattr(eval_mod, "LLMRunner", _FailingLLMRunner)

    runner = CliRunner()
    bad_run = runner.invoke(
        main,
        [
            "eval",
            "run",
            "--golden-set",
            str(gs_path),
            "--source",
            "local-llm",
            "--lane",
            "mnemonic",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--eval-dir",
            str(eval_dir),
            "--run-id",
            "cand-fp-1",
            "--max-attempts",
            "1",
        ],
    )
    assert bad_run.exit_code == 0, bad_run.output

    st_bad = runner.invoke(
        main,
        [
            "eval",
            "status",
            "--eval-dir",
            str(eval_dir),
            "--baselines-dir",
            str(baselines_dir),
            "--width",
            "120",
        ],
    )
    assert st_bad.exit_code == 0, st_bad.output
    assert "layer 1 issues" in st_bad.output.lower()
    assert "must-skip fp" in st_bad.output.lower()

    # Now run a clean local candidate (with a later timestamp by using auto or fresh run)
    class _CleanLLMRunner:
        def __init__(self, **kwargs) -> None:
            pass

        def close(self) -> None:
            pass

        def chat_json(self, messages, **kwargs) -> str:
            user_prompt = messages[1]["content"]
            if "lemma: Haus)" in user_prompt:
                return json.dumps({"memory": ""})
            return json.dumps(
                {
                    "memory": "Never accept a suspicious birthday present—it means poison."
                }
            )

    monkeypatch.setattr(eval_mod, "LLMRunner", _CleanLLMRunner)
    eval_dir_clean = tmp_path / "data" / "eval_clean"
    good_run = runner.invoke(
        main,
        [
            "eval",
            "run",
            "--golden-set",
            str(gs_path),
            "--source",
            "local-llm",
            "--lane",
            "memory=mnemonic",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--eval-dir",
            str(eval_dir_clean),
            "--run-id",
            "cand-clean-1",
        ],
    )
    assert good_run.exit_code == 0, good_run.output

    st_good = runner.invoke(
        main,
        [
            "eval",
            "status",
            "--eval-dir",
            str(eval_dir_clean),
            "--baselines-dir",
            str(baselines_dir),
            "--width",
            "120",
        ],
    )
    assert st_good.exit_code == 0, st_good.output
    assert "passed layer 1 checks" in st_good.output.lower()


def test_cli_eval_status_flags_zero_must_generate_recall(
    tmp_path: Path, monkeypatch
) -> None:
    cards_dir, order_path, gs_path = _seed_cli_eval_fixture(tmp_path)
    eval_dir = tmp_path / "data" / "eval_zero_recall"
    baselines_dir = tmp_path / "evals" / "baselines"

    class _AllSkipLLMRunner:
        def __init__(self, **kwargs) -> None:
            pass

        def close(self) -> None:
            pass

        def chat_json(self, messages, **kwargs) -> str:
            return json.dumps({"mnemonic": ""})

    monkeypatch.setattr(eval_mod, "LLMRunner", _AllSkipLLMRunner)

    runner = CliRunner()
    res = runner.invoke(
        main,
        [
            "eval",
            "run",
            "--golden-set",
            str(gs_path),
            "--source",
            "local-llm",
            "--lane",
            "mnemonic",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--eval-dir",
            str(eval_dir),
            "--run-id",
            "zero-recall-1",
        ],
    )
    assert res.exit_code == 0, res.output

    st = runner.invoke(
        main,
        [
            "eval",
            "status",
            "--eval-dir",
            str(eval_dir),
            "--baselines-dir",
            str(baselines_dir),
            "--width",
            "120",
        ],
    )
    assert st.exit_code == 0, st.output
    assert "layer 1 issues" in st.output.lower()
    assert "must-gen recall 0.0%" in st.output.lower()


def test_cli_eval_judge_panel_rate_calibrate_and_status_end_to_end(
    tmp_path: Path, monkeypatch
) -> None:
    import anki_german.eval_judge as judge_mod

    cards_dir, order_path, gs_path = _seed_cli_eval_fixture(tmp_path)
    # Add two more cards so calibration has 3 non-empty items with varying scores
    from anki_german.store import load_cards, load_order

    cards = load_cards(cards_dir)
    cards["Schild|noun|n"] = Card(
        canonical_key="Schild|noun|n",
        lemma="Schild",
        pos="noun",
        ipa="ʃɪlt",
        morphology={"gender": "n", "article": "das"},
        definition="sign, nameplate",
        example=CardExample(
            de="Das **Schild** hängt dort.", en="The sign hangs there."
        ),
        mnemonic="A flat neuter street sign hangs on a post.",
    )
    cards["Krankenhaus|noun|n"] = Card(
        canonical_key="Krankenhaus|noun|n",
        lemma="Krankenhaus",
        pos="noun",
        ipa="ˈkʁaŋkn̩haʊ̯s",
        morphology={"gender": "n", "article": "das"},
        definition="hospital",
        example=CardExample(
            de="Er liegt im **Krankenhaus**.", en="He is in the hospital."
        ),
        mnemonic="A sick-house is a hospital.",
    )
    save_cards(cards, cards_dir, write_all_shards=False)

    order = load_order(order_path)
    order.order.extend(
        [
            OrderEntry(key="Schild|noun|n", origin="core", freq_rank=2100),
            OrderEntry(key="Krankenhaus|noun|n", origin="core", freq_rank=900),
        ]
    )
    order.summary = OrderSummary(
        total_count=4, core_count=4, pulled_forward_count=0, added_root_count=0
    )
    save_order(order, order_path, allow_overwrite=True)

    gs_raw = yaml.safe_load(gs_path.read_text(encoding="utf-8"))
    gs_raw["items"].extend(
        [
            {
                "canonical_key": "Schild|noun|n",
                "stratum": "gender_pair",
                "expect": "must_generate",
                "notes": "Gender pair.",
            },
            {
                "canonical_key": "Krankenhaus|noun|n",
                "stratum": "compound",
                "expect": "optional",
                "notes": "Transparent compound.",
            },
        ]
    )
    gs_path.write_text(yaml.safe_dump(gs_raw, sort_keys=False), encoding="utf-8")

    eval_dir = tmp_path / "data" / "eval"
    baselines_dir = tmp_path / "evals" / "baselines"

    class _MockGenAndJudgeRunner:
        def __init__(self, **kwargs) -> None:
            self.model = kwargs.get("model", "gemma-4-31b-it")

        def close(self) -> None:
            pass

        def chat_json(self, messages, **kwargs) -> str:
            usr = messages[1]["content"]
            if "Candidate output (" not in usr:
                # Generator call
                if "lemma: Haus)" in usr:
                    return json.dumps({"mnemonic": ""})
                if "lemma: Gift)" in usr:
                    return json.dumps(
                        {
                            "mnemonic": "Never accept a suspicious birthday gift in German—it means poison."
                        }
                    )
                if "lemma: Schild)" in usr:
                    return json.dumps(
                        {
                            "mnemonic": "A flat neuter street sign (das Schild) sits on a post."
                        }
                    )
                return json.dumps(
                    {"mnemonic": "Picture a sick-house where doctors treat patients."}
                )

            # Judge call
            if self.model == "qwen3-32b-local":
                if "lemma: Gift)" in usr:
                    return json.dumps(
                        {
                            "accuracy": 5,
                            "memorability": 5,
                            "added_value": 5,
                            "verdict": "keep",
                            "rationale": "Strong false-friend warning.",
                        }
                    )
                if "lemma: Schild)" in usr:
                    return json.dumps(
                        {
                            "accuracy": 4,
                            "memorability": 4,
                            "added_value": 4,
                            "verdict": "keep",
                            "rationale": "Clear gender hook.",
                        }
                    )
                return json.dumps(
                    {
                        "accuracy": 3,
                        "memorability": 2,
                        "added_value": 1,
                        "verdict": "drop",
                        "rationale": "Redundant compound explanation.",
                    }
                )
            # Second panel judge disagrees on Krankenhaus verdict
            if "lemma: Gift)" in usr:
                return json.dumps(
                    {
                        "accuracy": 5,
                        "memorability": 5,
                        "added_value": 4,
                        "verdict": "keep",
                        "rationale": "Memorable poison image.",
                    }
                )
            if "lemma: Schild)" in usr:
                return json.dumps(
                    {
                        "accuracy": 4,
                        "memorability": 4,
                        "added_value": 4,
                        "verdict": "keep",
                        "rationale": "Useful gender reminder.",
                    }
                )
            return json.dumps(
                {
                    "accuracy": 4,
                    "memorability": 3,
                    "added_value": 3,
                    "verdict": "keep",
                    "rationale": "Reasonable visual cue.",
                }
            )

    monkeypatch.setattr(eval_mod, "LLMRunner", _MockGenAndJudgeRunner)
    monkeypatch.setattr(judge_mod, "LLMRunner", _MockGenAndJudgeRunner)

    runner = CliRunner()

    # 1. `eval run --judge` shortcut with self-judge blocked by default
    blocked = runner.invoke(
        main,
        [
            "eval",
            "run",
            "--golden-set",
            str(gs_path),
            "--model",
            "gemma-4-31b-it",
            "--judge",
            "--judge-model",
            "gemma-4-31b-it",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--eval-dir",
            str(eval_dir),
            "--run-id",
            "should-not-create",
        ],
    )
    assert blocked.exit_code == 1
    assert "allow-self-judge" in blocked.output.lower()
    assert not (eval_dir / "memory_hooks" / "should-not-create").exists()

    # 2. `eval run --judge --judge-model qwen3-32b-local` succeeds and writes both run & judge
    run_and_judge = runner.invoke(
        main,
        [
            "eval",
            "run",
            "--golden-set",
            str(gs_path),
            "--model",
            "gemma-4-31b-it",
            "--judge",
            "--judge-model",
            "qwen3-32b-local",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--eval-dir",
            str(eval_dir),
            "--run-id",
            "cand-l2-1",
            "--width",
            "120",
        ],
    )
    assert run_and_judge.exit_code == 0, run_and_judge.output
    assert "cross-model judge" in run_and_judge.output.lower()
    assert "uncalibrated" in run_and_judge.output.lower()

    # 3. `eval judge --judge-models m1,m2` runs 2-model Judge Panel and flags disagreement
    panel_res = runner.invoke(
        main,
        [
            "eval",
            "judge",
            "cand-l2-1",
            "--judge-models",
            "qwen3-32b-local,mistral-24b-local",
            "--cards-dir",
            str(cards_dir),
            "--eval-dir",
            str(eval_dir),
            "--judge-id",
            "panel-cli-1",
            "--width",
            "120",
        ],
    )
    assert panel_res.exit_code == 0, panel_res.output
    assert "judge panel" in panel_res.output.lower()
    assert "tie-break" in panel_res.output.lower()
    assert "verdict_mismatch" in panel_res.output

    # 4. `eval rate` generates static HTML rating sheet
    rate_gen = runner.invoke(
        main,
        [
            "eval",
            "rate",
            "cand-l2-1",
            "--cards-dir",
            str(cards_dir),
            "--eval-dir",
            str(eval_dir),
            "--width",
            "120",
        ],
    )
    assert rate_gen.exit_code == 0, rate_gen.output
    sheet_path = (
        eval_dir / "memory_hooks" / "cand-l2-1" / "ratings" / "rating_sheet.html"
    )
    assert sheet_path.is_file()

    # 5. `eval rate --import` imports downloaded JSON human ratings
    human_json = tmp_path / "human_export.json"
    human_json.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "run_id": "cand-l2-1",
                "task": "memory_hooks",
                "rater": "blake",
                "ratings": [
                    {
                        "canonical_key": "Gift|noun|n",
                        "lane": "mnemonic",
                        "accuracy": 5,
                        "memorability": 5,
                        "added_value": 5,
                        "verdict": "keep",
                    },
                    {
                        "canonical_key": "Schild|noun|n",
                        "lane": "mnemonic",
                        "accuracy": 4,
                        "memorability": 4,
                        "added_value": 4,
                        "verdict": "keep",
                    },
                    {
                        "canonical_key": "Krankenhaus|noun|n",
                        "lane": "mnemonic",
                        "accuracy": 3,
                        "memorability": 2,
                        "added_value": 1,
                        "verdict": "drop",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    rate_imp = runner.invoke(
        main,
        [
            "eval",
            "rate",
            "cand-l2-1",
            "--import",
            str(human_json),
            "--eval-dir",
            str(eval_dir),
            "--width",
            "120",
        ],
    )
    assert rate_imp.exit_code == 0, rate_imp.output
    assert "imported 3 human rating" in rate_imp.output.lower()

    # 6. `eval calibrate` against panel fails exit code 1 because mistral disagreed on verdict (66.7%)
    cal_panel = runner.invoke(
        main,
        [
            "eval",
            "calibrate",
            "cand-l2-1",
            "--judge-id",
            "panel-cli-1",
            "--eval-dir",
            str(eval_dir),
            "--width",
            "120",
        ],
    )
    assert cal_panel.exit_code == 1, cal_panel.output
    assert "failed" in cal_panel.output.lower()

    # 7. `eval calibrate` against single qwen3 judge passes exit code 0
    single_judge_files = [
        p.stem
        for p in (eval_dir / "memory_hooks" / "cand-l2-1" / "judges").glob("*.json")
        if p.stem != "panel-cli-1"
    ]
    assert len(single_judge_files) == 1
    cal_single = runner.invoke(
        main,
        [
            "eval",
            "calibrate",
            "cand-l2-1",
            "--judge-id",
            single_judge_files[0],
            "--eval-dir",
            str(eval_dir),
            "--width",
            "120",
        ],
    )
    assert cal_single.exit_code == 0, cal_single.output
    assert "passed" in cal_single.output.lower()

    # 8. `eval status` shows Calibration Gate registry
    st = runner.invoke(
        main,
        [
            "eval",
            "status",
            "--eval-dir",
            str(eval_dir),
            "--baselines-dir",
            str(baselines_dir),
            "--width",
            "140",
        ],
    )
    assert st.exit_code == 0, st.output
    assert "calibration gate registry" in st.output.lower()
    assert "qwen3-32b-local" in st.output
    assert "mistral-24b-local" in st.output


def test_cli_eval_compare_blind_ab_reveal_promote_and_status(
    tmp_path: Path, monkeypatch: object
) -> None:
    cards_dir, order_path, gs_path = _seed_cli_eval_fixture(tmp_path)
    eval_dir = tmp_path / "data" / "eval"
    baselines_dir = tmp_path / "evals" / "baselines"

    # Seed two runs: card-source baseline + local LLM candidate
    class _FakeLLM:
        def __init__(self, *args: object, **kwargs: object) -> None:
            self.model = str(kwargs.get("model", ""))

        def close(self) -> None:
            return None

        def chat_json(
            self,
            messages: list[dict[str, str]],
            *,
            temperature: float = 0.2,
            max_tokens: int = 450,
            response_format: dict[str, object] | None = None,
        ) -> str:
            user_prompt = next(
                (m["content"] for m in messages if m.get("role") == "user"), ""
            )
            if "qwen3-judge" in self.model:
                return json.dumps(
                    {
                        "accuracy": 5,
                        "memorability": 5,
                        "added_value": 4,
                        "verdict": "keep",
                        "rationale": "Sharp false-friend memory hook.",
                    }
                )
            if "lemma: Haus)" in user_prompt:
                return json.dumps({"mnemonic": ""})
            return json.dumps(
                {
                    "mnemonic": (
                        "Never unwrap a German birthday Gift—a skull bottle warns you it is poison."
                    )
                }
            )

    monkeypatch.setattr(eval_mod, "LLMRunner", _FakeLLM)  # type: ignore[attr-defined]
    import anki_german.eval_judge as judge_mod

    monkeypatch.setattr(judge_mod, "LLMRunner", _FakeLLM)  # type: ignore[attr-defined]

    runner = CliRunner()

    # 1. Record Card Source baseline run and promote it (Layer 1 only, unjudged)
    r_base = runner.invoke(
        main,
        [
            "eval",
            "run",
            "--golden-set",
            str(gs_path),
            "--source",
            "card-source",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--eval-dir",
            str(eval_dir),
            "--run-id",
            "cs-base-1",
            "--width",
            "120",
        ],
    )
    assert r_base.exit_code == 0, r_base.output

    p_base = runner.invoke(
        main,
        [
            "eval",
            "promote",
            "cs-base-1",
            "--eval-dir",
            str(eval_dir),
            "--baselines-dir",
            str(baselines_dir),
            "--notes",
            "Initial Card Source baseline",
            "--width",
            "120",
        ],
    )
    assert p_base.exit_code == 0, p_base.output
    assert (baselines_dir / "memory_hooks.yaml").is_file()
    assert "promoted champion baseline" in p_base.output.lower()

    # 2. Run local LLM candidate with an uncalibrated Cross-Model Judge
    r_cand = runner.invoke(
        main,
        [
            "eval",
            "run",
            "--golden-set",
            str(gs_path),
            "--source",
            "local-llm",
            "--model",
            "gemma-4-31b-it",
            "--prompt-version",
            "memory_hooks_v2",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--eval-dir",
            str(eval_dir),
            "--run-id",
            "cand-v2",
            "--judge",
            "--judge-model",
            "qwen3-judge",
            "--width",
            "120",
        ],
    )
    assert r_cand.exit_code == 0, r_cand.output

    # 3. `eval promote cand-v2` MUST fail because qwen3-judge is uncalibrated
    p_uncal = runner.invoke(
        main,
        [
            "eval",
            "promote",
            "cand-v2",
            "--eval-dir",
            str(eval_dir),
            "--baselines-dir",
            str(baselines_dir),
            "--width",
            "120",
        ],
    )
    assert p_uncal.exit_code == 1, p_uncal.output
    assert "calibration gate" in p_uncal.output.lower()

    # 4. `eval status` displays committed baseline cs-base-1 alongside latest candidate cand-v2
    st = runner.invoke(
        main,
        [
            "eval",
            "status",
            "--eval-dir",
            str(eval_dir),
            "--baselines-dir",
            str(baselines_dir),
            "--width",
            "140",
        ],
    )
    assert st.exit_code == 0, st.output
    assert "cs-base-1" in st.output
    assert "cand-v2" in st.output
    assert "latest candidate" in st.output.lower()

    # 5. `eval compare cand-v2` compares against committed baseline automatically
    cmp_base = runner.invoke(
        main,
        [
            "eval",
            "compare",
            "cand-v2",
            "--eval-dir",
            str(eval_dir),
            "--baselines-dir",
            str(baselines_dir),
            "--width",
            "140",
        ],
    )
    assert cmp_base.exit_code == 0, cmp_base.output
    assert "cs-base-1" in cmp_base.output
    assert "cand-v2" in cmp_base.output
    assert "layer 1 metric diff" in cmp_base.output.lower()
    assert "layer 2 judge metric diff" in cmp_base.output.lower()

    # 6. `eval compare cs-base-1 cand-v2 --html` generates Blind A/B HTML + separate key
    html_out = tmp_path / "blind_review.html"
    key_out = tmp_path / "blinding_key.json"
    cmp_html = runner.invoke(
        main,
        [
            "eval",
            "compare",
            "cs-base-1",
            "cand-v2",
            "--html",
            "--seed",
            "99",
            "--comparison-id",
            "cli_cmp_1",
            "--output",
            str(html_out),
            "--key-output",
            str(key_out),
            "--cards-dir",
            str(cards_dir),
            "--eval-dir",
            str(eval_dir),
            "--baselines-dir",
            str(baselines_dir),
            "--width",
            "140",
        ],
    )
    assert cmp_html.exit_code == 0, cmp_html.output
    assert html_out.is_file()
    assert key_out.is_file()
    html_body = html_out.read_text(encoding="utf-8")
    assert "cs-base-1" not in html_body
    assert "cand-v2" not in html_body

    # 7. Export simulated votes and run `eval compare --reveal <votes.json> --key <key.json>`
    key_payload = json.loads(key_out.read_text(encoding="utf-8"))
    slot_a = key_payload["items"][0]["slot_a"]
    pick_cand = "A" if slot_a == "right" else "B"
    votes_json = tmp_path / "votes.json"
    votes_json.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "comparison_id": "cli_cmp_1",
                "task": "memory_hooks",
                "reviewer": "blake",
                "votes": [
                    {
                        "canonical_key": "Gift|noun|n",
                        "lane": "mnemonic",
                        "choice": pick_cand,
                        "notes": "Candidate hook is more vivid.",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    rev = runner.invoke(
        main,
        [
            "eval",
            "compare",
            "--reveal",
            str(votes_json),
            "--key",
            str(key_out),
            "--eval-dir",
            str(eval_dir),
            "--width",
            "140",
        ],
    )
    assert rev.exit_code == 0, rev.output
    assert "blind a/b reveal" in rev.output.lower()
    assert "cand-v2" in rev.output
    assert "100.0%" in rev.output
    assert "Candidate hook is more vivid." in rev.output


def test_cli_eval_run_three_lane_canonical_hooks_and_temp_overrides(
    tmp_path: Path, monkeypatch
) -> None:
    cards_dir, order_path, gs_path = _seed_cli_eval_fixture(tmp_path)
    eval_dir = tmp_path / "data" / "eval"
    recorded_temps: dict[str, list[float]] = {}

    class _MockThreeLaneRunner:
        def __init__(self, **kwargs) -> None:
            self.model = kwargs.get("model", "gemma-4-31b-it")

        def close(self) -> None:
            pass

        def chat_json(self, messages, **kwargs) -> str:
            usr = messages[1]["content"]
            temp = float(kwargs.get("temperature", 0.0))
            for lane in ("grounded", "vivid", "gender"):
                if f"Lane: {lane}" in usr:
                    recorded_temps.setdefault(lane, []).append(temp)
                    if "lemma: Haus)" in usr:
                        if lane == "grounded":
                            return json.dumps(
                                {
                                    "skip": True,
                                    "anchor": "",
                                    "anchor_type": "none",
                                    "hook": "",
                                }
                            )
                        if lane == "vivid":
                            return json.dumps(
                                {
                                    "skip": True,
                                    "anchor": "",
                                    "scene_action": "",
                                    "hook": "",
                                }
                            )
                        return json.dumps(
                            {
                                "skip": True,
                                "article": "",
                                "anchor": "",
                                "hook": "",
                            }
                        )
                    if lane == "grounded":
                        return json.dumps(
                            {
                                "skip": False,
                                "anchor": "wrapped vial",
                                "anchor_type": "contrast",
                                "hook": "Never accept a wrapped German Gift—it is poison, not a present.",
                            }
                        )
                    if lane == "vivid":
                        return json.dumps(
                            {
                                "skip": False,
                                "anchor": "neon scorpion",
                                "scene_action": "leaping out of ribbon",
                                "hook": "A neon scorpion leaps out of a birthday ribbon hissing Gift for poison.",
                            }
                        )
                    return json.dumps(
                        {
                            "skip": False,
                            "article": "das",
                            "anchor": "glass flask",
                            "hook": "Seal the toxic glass flask tightly as neuter das Gift.",
                        }
                    )
            raise AssertionError(f"Unexpected user prompt: {usr}")

    monkeypatch.setattr(eval_mod, "LLMRunner", _MockThreeLaneRunner)

    runner = CliRunner()
    res = runner.invoke(
        main,
        [
            "eval",
            "run",
            "--golden-set",
            str(gs_path),
            "--source",
            "local-llm",
            "--lane",
            "grounded=mnemonic",
            "--lane",
            "vivid=hook_vivid",
            "--lane",
            "gender=hook_gender",
            "--temp-vivid",
            "0.85",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--eval-dir",
            str(eval_dir),
            "--run-id",
            "three-lane-cli-1",
            "--width",
            "120",
        ],
    )
    assert res.exit_code == 0, res.output
    manifest = json.loads(
        (eval_dir / "memory_hooks" / "three-lane-cli-1" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    assert manifest["lanes"] == ["grounded", "vivid", "gender"]
    assert manifest["lane_temperatures"] == {
        "grounded": 0.35,
        "vivid": 0.85,
        "gender": 0.35,
    }
    assert set(recorded_temps["grounded"]) == {0.35}
    assert set(recorded_temps["vivid"]) == {0.85}
    assert set(recorded_temps["gender"]) == {0.35}
