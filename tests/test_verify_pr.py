"""Offline tests for verify-pr, CI workflow YAML, and the 6-module coverage gate."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
COVERAGE_GATE_SCRIPT = REPO_ROOT / "scripts" / "check_coverage_gate.py"


def _load_coverage_gate_module():
    spec = importlib.util.spec_from_file_location(
        "check_coverage_gate", COVERAGE_GATE_SCRIPT
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _write_cov_json(
    path: Path,
    *,
    overall: float = 90.0,
    overrides: dict[str, float] | None = None,
    omit: set[str] | None = None,
) -> Path:
    core = {
        "src/anki_german/wiktionary.py": 94.0,
        "src/anki_german/vocab.py": 95.0,
        "src/anki_german/compounds.py": 91.0,
        "src/anki_german/order.py": 92.0,
        "src/anki_german/verify.py": 94.0,
        "src/anki_german/store.py": 97.0,
    }
    if overrides:
        core.update(overrides)
    for k in omit or set():
        core.pop(k, None)

    payload = {
        "totals": {"percent_covered": overall},
        "files": {
            fname: {"summary": {"percent_covered": pct}} for fname, pct in core.items()
        },
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_coverage_gate_passes_when_overall_and_all_six_core_modules_meet_thresholds(
    tmp_path: Path,
) -> None:
    mod = _load_coverage_gate_module()
    cov_path = _write_cov_json(tmp_path / "coverage.json", overall=91.2)
    result = mod.evaluate_coverage_gate(cov_path)
    assert result.passed is True
    assert result.failures == []
    assert result.overall_pct == 91.2
    assert len(result.module_pcts) == 6
    assert mod.main([str(cov_path)]) == 0


def test_coverage_gate_fails_when_any_core_module_below_90(tmp_path: Path) -> None:
    mod = _load_coverage_gate_module()
    cov_path = _write_cov_json(
        tmp_path / "coverage.json",
        overall=89.5,
        overrides={"src/anki_german/order.py": 89.9},
    )
    result = mod.evaluate_coverage_gate(cov_path)
    assert result.passed is False
    assert any("order.py" in msg for msg in result.failures)
    assert mod.main([str(cov_path)]) == 1


def test_coverage_gate_fails_when_overall_below_85_or_core_module_missing(
    tmp_path: Path,
) -> None:
    mod = _load_coverage_gate_module()
    cov_low = _write_cov_json(tmp_path / "cov_low.json", overall=84.9)
    res_low = mod.evaluate_coverage_gate(cov_low)
    assert res_low.passed is False
    assert any("overall" in msg.lower() for msg in res_low.failures)
    assert mod.main([str(cov_low)]) == 1

    cov_missing = _write_cov_json(
        tmp_path / "cov_missing.json",
        overall=92.0,
        omit={"src/anki_german/store.py"},
    )
    res_missing = mod.evaluate_coverage_gate(cov_missing)
    assert res_missing.passed is False
    assert any("store.py" in msg for msg in res_missing.failures)
    assert mod.main([str(cov_missing)]) == 1


# ---------------------------------------------------------------------------
# Slice 2: GitHub Actions CPU CI workflow & branch protection helper script
# ---------------------------------------------------------------------------


def test_ci_workflow_yaml_enforces_req_code_07_and_branch_protection_context() -> None:
    import yaml

    ci_path = REPO_ROOT / ".github" / "workflows" / "ci.yml"
    assert ci_path.is_file(), ".github/workflows/ci.yml must exist"
    wf = yaml.safe_load(ci_path.read_text(encoding="utf-8"))
    assert isinstance(wf, dict)

    # PyYAML 1.1 parses bare `on:` as boolean True
    triggers = wf.get("on") if "on" in wf else wf.get(True)
    assert isinstance(triggers, dict), "CI workflow must define triggers"
    assert "push" in triggers, "CI must trigger on push (all branches)"
    # push and pull_request should not restrict to a subset of branches
    assert triggers["push"] in (None, {}) or "branches" not in triggers["push"]
    assert "pull_request" in triggers, "CI must trigger on pull_request (all branches)"
    assert (
        triggers["pull_request"] in (None, {})
        or "branches" not in triggers["pull_request"]
    )

    jobs = wf.get("jobs") or {}
    assert "ci" in jobs, "Job id must be `ci` to match Branch Protection context"
    ci_job = jobs["ci"]
    assert ci_job.get("name", "ci") == "ci"
    assert ci_job["runs-on"] == "ubuntu-latest"

    steps = ci_job.get("steps") or []
    uses_list = [str(s.get("uses", "")) for s in steps]
    run_blob = "\n".join(str(s.get("run", "")) for s in steps)

    assert any(u.startswith("actions/checkout@") for u in uses_list)
    assert any(u.startswith("astral-sh/setup-uv@") for u in uses_list)
    assert "uv sync --frozen --dev" in run_blob
    assert "--extra qwen3" not in run_blob, "CPU CI must never install GPU extras"
    assert "uv run ruff check src tests" in run_blob
    assert "uv run ruff format --check src tests" in run_blob
    assert "--cov=src/anki_german" in run_blob
    assert "--cov-report=json" in run_blob
    assert "--cov-fail-under=85" in run_blob
    assert "scripts/check_coverage_gate.py" in run_blob
    # Full pytest suite collects deck invariants & hygiene tests in one non-redundant pass
    assert (REPO_ROOT / "tests" / "test_deck_invariants.py").is_file()
    assert (REPO_ROOT / "tests" / "test_hygiene.py").is_file()
    assert run_blob.count("uv run pytest") == 1
    assert "--ignore" not in run_blob


def test_branch_protection_helper_script_matches_remediation_spec_section_7() -> None:
    script = REPO_ROOT / "scripts" / "enable_branch_protection.sh"
    assert script.is_file(), "scripts/enable_branch_protection.sh must exist"
    text = script.read_text(encoding="utf-8")
    assert "repos/wblakecaldwell/anki-german-roots-first/rulesets" in text
    assert '"context": "ci"' in text
    assert '"context": "local-hardware-verify"' in text
    assert '"strict_required_status_checks_policy": true' in text
    assert '"required_review_thread_resolution": true' in text
    assert "--apply" in text


# ---------------------------------------------------------------------------
# Slice 3: Per-card YAML field diffing & Tier 0 / 1 / 2 PR classification
# ---------------------------------------------------------------------------


def _card_shard_yaml(cards: dict[str, dict]) -> str:
    import yaml

    return yaml.safe_dump(
        {"schema_version": 1, "cards": cards},
        sort_keys=False,
        allow_unicode=True,
    )


def _sample_noun_card(**overrides: object) -> dict:
    base: dict = {
        "lemma": "Farbe",
        "pos": "noun",
        "ipa": "ˈfaʁbə",
        "morphology": {"gender": "f", "article": "die", "plural": "Farben"},
        "definition": "color, paint",
        "example": {"de": "Die **Farbe** ist hell.", "en": "The color is bright."},
        "story": {
            "text": "From older German for hue.",
            "wiktionary_quote": "from Middle High German varwe",
        },
        "mnemonic": "Think far-bright color.",
        "disambig_hint": "hue · not: Ton",
        "locked_fields": [],
    }
    base.update(overrides)
    return base


def _sample_verb_card(**overrides: object) -> dict:
    base: dict = {
        "lemma": "umgehen",
        "pos": "verb",
        "ipa": "ˈʊmˌɡeːən",
        "morphology": {"separable": True, "auxiliaries": ["sein"]},
        "definition": "to handle, to deal with",
        "example": {
            "de": "Er **geht** gut damit **um**.",
            "en": "He handles it well.",
        },
    }
    base.update(overrides)
    return base


def test_tier0_non_audio_card_fields_and_non_pipeline_files() -> None:
    from anki_german.verify_pr import classify_pr_changes, diff_card_shards

    base_y = _card_shard_yaml({"Farbe|noun|f": _sample_noun_card()})
    head_card = _sample_noun_card(
        definition="color, dye",
        example={"de": "Die **Farbe** ist hell.", "en": "The color is very bright."},
        story={
            "text": "Comes from older German for hue.",
            "wiktionary_quote": "from Middle High German varwe",
        },
        mnemonic="New plain mnemonic.",
        disambig_hint="paint · not: Lack",
        locked_fields=["definition"],
        morphology={
            "gender": "f",
            "article": "die",
            "plural": "Farben",
            "genitive": "der Farbe",
        },
    )
    head_y = _card_shard_yaml({"Farbe|noun|f": head_card})

    diffs = diff_card_shards("deck/cards/f.yaml", base_y, head_y)
    assert len(diffs) == 1
    d = diffs[0]
    assert d.canonical_key == "Farbe|noun|f"
    assert d.change_type == "modified"
    assert "definition" in d.changed_fields
    assert "example.en" in d.changed_fields
    assert "story.text" in d.changed_fields
    assert "mnemonic" in d.changed_fields
    assert "disambig_hint" in d.changed_fields
    assert "locked_fields" in d.changed_fields
    assert "morphology.genitive" in d.changed_fields
    assert d.audio_clips == ()

    cls = classify_pr_changes(
        [
            "deck/cards/f.yaml",
            "README.md",
            "src/anki_german/order.py",
            "tests/test_order.py",
        ],
        diffs,
    )
    assert cls.tier == 0
    assert cls.audio_clips == ()
    assert cls.run_audio_smoke is False
    assert cls.run_enrich_smoke is False
    assert cls.requires_code_approval is False


def test_tier1_audio_bearing_fields_detect_exact_clips() -> None:
    from anki_german.verify_pr import classify_pr_changes, diff_card_shards

    # 1. example.de change -> only `sent` clip
    base_y = _card_shard_yaml({"Farbe|noun|f": _sample_noun_card()})
    head_sent = _sample_noun_card(
        example={"de": "Diese **Farbe** gefällt mir.", "en": "I like this color."}
    )
    diffs_sent = diff_card_shards(
        "deck/cards/f.yaml", base_y, _card_shard_yaml({"Farbe|noun|f": head_sent})
    )
    assert len(diffs_sent) == 1
    assert diffs_sent[0].audio_clips == ("sent",)
    cls_sent = classify_pr_changes(["deck/cards/f.yaml"], diffs_sent)
    assert cls_sent.tier == 1
    assert cls_sent.audio_clips == (("Farbe|noun|f", "sent"),)
    assert cls_sent.requires_code_approval is False

    # 2. morphology article / separability / lemma / pos / tts_override -> `word` clip
    head_art = _sample_noun_card(
        morphology={"gender": "n", "article": "das", "plural": "Farben"}
    )
    diffs_art = diff_card_shards(
        "deck/cards/f.yaml", base_y, _card_shard_yaml({"Farbe|noun|f": head_art})
    )
    assert diffs_art[0].audio_clips == ("word",)

    base_v = _card_shard_yaml({"umgehen|verb|sep": _sample_verb_card()})
    head_v = _card_shard_yaml(
        {
            "umgehen|verb|sep": _sample_verb_card(
                morphology={"separable": False, "auxiliaries": ["haben"]}
            )
        }
    )
    diffs_v = diff_card_shards("deck/cards/u.yaml", base_v, head_v)
    assert diffs_v[0].audio_clips == ("word",)

    # 3. tts_override dict: word only vs sent only vs string override
    head_ovr_sent = _sample_noun_card(tts_override={"sent": "Die Farbe ist sehr hell."})
    diffs_ovr_sent = diff_card_shards(
        "deck/cards/f.yaml", base_y, _card_shard_yaml({"Farbe|noun|f": head_ovr_sent})
    )
    assert diffs_ovr_sent[0].audio_clips == ("sent",)

    head_ovr_word = _sample_noun_card(tts_override="die Farbe")
    diffs_ovr_word = diff_card_shards(
        "deck/cards/f.yaml", base_y, _card_shard_yaml({"Farbe|noun|f": head_ovr_word})
    )
    assert diffs_ovr_word[0].audio_clips == ("word",)

    # 4. Added card triggers both word + sent; removed card triggers neither
    diffs_add = diff_card_shards("deck/cards/f.yaml", _card_shard_yaml({}), base_y)
    assert diffs_add[0].change_type == "added"
    assert diffs_add[0].audio_clips == ("word", "sent")

    diffs_rm = diff_card_shards("deck/cards/f.yaml", base_y, _card_shard_yaml({}))
    assert diffs_rm[0].change_type == "removed"
    assert diffs_rm[0].audio_clips == ()


def test_tier2_pipeline_audio_asr_voices_and_enrich_classification() -> None:
    from anki_german.verify_pr import classify_pr_changes

    cls_audio = classify_pr_changes(
        ["src/anki_german/audio.py", "tests/test_audio.py"], []
    )
    assert cls_audio.tier == 2
    assert cls_audio.run_audio_smoke is True
    assert cls_audio.run_enrich_smoke is False
    assert cls_audio.requires_code_approval is True
    assert cls_audio.pipeline_code_files == ("src/anki_german/audio.py",)

    cls_asr = classify_pr_changes(["src/anki_german/asr.py"], [])
    assert cls_asr.tier == 2
    assert cls_asr.run_audio_smoke is True
    assert cls_asr.requires_code_approval is True

    cls_voice = classify_pr_changes(["assets/voices/qwen3_ref_b1_teacher.wav"], [])
    assert cls_voice.tier == 2
    assert cls_voice.run_audio_smoke is True
    assert cls_voice.requires_code_approval is True

    cls_enrich = classify_pr_changes(["src/anki_german/enrich.py"], [])
    assert cls_enrich.tier == 2
    assert cls_enrich.run_audio_smoke is False
    assert cls_enrich.run_enrich_smoke is True
    assert cls_enrich.requires_code_approval is True

    cls_both = classify_pr_changes(
        ["src/anki_german/audio.py", "src/anki_german/enrich.py"], []
    )
    assert cls_both.tier == 2
    assert cls_both.run_audio_smoke is True
    assert cls_both.run_enrich_smoke is True
    assert cls_both.requires_code_approval is True


# ---------------------------------------------------------------------------
# Slice 4: Sticky PR comment formatting & GitHub CLI client (create/update/status)
# ---------------------------------------------------------------------------


def test_format_pr_comment_includes_sticky_marker_tier_cards_asr_table_sha_and_timestamp() -> (
    None
):
    from anki_german.verify_pr import (
        STICKY_COMMENT_MARKER,
        ASRCheckRow,
        CardDiff,
        EnrichCheckRow,
        PRMetadata,
        VerifyPRReport,
        classify_pr_changes,
        format_pr_comment,
    )

    pr = PRMetadata(
        pr_number=42,
        title="Fix ExampleDE valency for bahnen",
        head_sha="a1b2c3d4e5f678901234567890abcdef12345678",
        base_ref="main",
        base_sha="0000111122223333444455556666777788889999",
        head_ref="fix/bahnen",
        url="https://github.com/wblakecaldwell/anki-german-roots-first/pull/42",
        repo="wblakecaldwell/anki-german-roots-first",
        changed_files=("deck/cards/b.yaml",),
    )
    diffs = (
        CardDiff(
            canonical_key="bahnen|verb|insep",
            shard_path="deck/cards/b.yaml",
            change_type="modified",
            changed_fields=("example.de", "example.en"),
            audio_clips=("sent",),
        ),
    )
    cls = classify_pr_changes(pr.changed_files, diffs)
    report = VerifyPRReport(
        pr=pr,
        classification=cls,
        verified_at="2026-12-03T16:45:00Z",
        deck_valid=True,
        deck_errors=(),
        pytest_passed=True,
        pytest_summary="322 passed",
        asr_rows=(
            ASRCheckRow(
                canonical_key="bahnen|verb|insep",
                clip_kind="sent",
                text="Das Wasser bahnt sich einen Weg.",
                transcript="Das Wasser bahnt sich einen Weg.",
                wer=0.0,
                duration_s=3.42,
                peak=0.891,
                rms_dbfs=-18.4,
                passed=True,
                status="PASS",
            ),
        ),
        enrich_rows=(
            EnrichCheckRow(
                canonical_key="Natur|noun|f",
                status="ok",
                example_ok=True,
                quote_ok=True,
                passed=True,
                details="ok",
            ),
        ),
        passed=True,
        status_state="success",
        status_description="PASS: 1/1 changed German clips verified via Qwen3 + local MLX ASR",
    )

    body = format_pr_comment(report)
    assert body.startswith(STICKY_COMMENT_MARKER)
    assert "✅ PASS" in body
    assert "`a1b2c3d`" in body
    assert "a1b2c3d4e5f678901234567890abcdef12345678" in body
    assert "2026-12-03T16:45:00Z" in body
    assert "Tier 1" in body
    assert r"bahnen\|verb\|insep" in body
    assert "example.de" in body
    assert "Das Wasser bahnt sich einen Weg." in body
    assert "-18.4 dBFS" in body
    assert r"Natur\|noun\|f" in body
    assert "`local-hardware-verify`" in body


def test_github_client_fetches_pr_upserts_sticky_comment_and_posts_status() -> None:
    from anki_german.verify_pr import (
        DEFAULT_REPO,
        STATUS_CONTEXT,
        STICKY_COMMENT_MARKER,
        CommandResult,
        GitHubClient,
    )

    calls: list[tuple[list[str], str | None]] = []
    existing_comments: list[dict] = [
        {
            "id": 100,
            "body": "Unrelated reviewer comment",
            "html_url": "https://example/100",
        }
    ]

    def fake_runner(argv: list[str], stdin_text: str | None = None) -> CommandResult:
        calls.append((list(argv), stdin_text))
        joined = " ".join(argv)
        if f"repos/{DEFAULT_REPO}/pulls/42/files" in joined:
            return CommandResult(
                0,
                json.dumps(
                    [{"filename": "deck/cards/f.yaml"}, {"filename": "README.md"}]
                ),
                "",
            )
        if f"repos/{DEFAULT_REPO}/pulls/42" in joined:
            return CommandResult(
                0,
                json.dumps(
                    {
                        "number": 42,
                        "title": "Fix spelling",
                        "html_url": f"https://github.com/{DEFAULT_REPO}/pull/42",
                        "head": {"sha": "abc1234def5678", "ref": "fix/typo"},
                        "base": {"sha": "00011122233344", "ref": "main"},
                    }
                ),
                "",
            )
        if (
            f"repos/{DEFAULT_REPO}/issues/42/comments" in joined
            and "--method" not in argv
        ):
            return CommandResult(0, json.dumps(existing_comments), "")
        if f"repos/{DEFAULT_REPO}/issues/42/comments" in joined and "POST" in argv:
            payload = json.loads(stdin_text or "{}")
            created = {
                "id": 555,
                "body": payload["body"],
                "html_url": f"https://github.com/{DEFAULT_REPO}/pull/42#issuecomment-555",
            }
            existing_comments.append(created)
            return CommandResult(0, json.dumps(created), "")
        if f"repos/{DEFAULT_REPO}/issues/comments/555" in joined and "PATCH" in argv:
            payload = json.loads(stdin_text or "{}")
            existing_comments[-1]["body"] = payload["body"]
            return CommandResult(0, json.dumps(existing_comments[-1]), "")
        if f"repos/{DEFAULT_REPO}/statuses/abc1234def5678" in joined and "POST" in argv:
            return CommandResult(0, json.dumps({"state": "success"}), "")
        raise AssertionError(f"Unexpected gh command: {argv}")

    gh = GitHubClient(repo=DEFAULT_REPO, runner=fake_runner)
    pr = gh.fetch_pr_metadata(42)
    assert pr.pr_number == 42
    assert pr.head_sha == "abc1234def5678"
    assert pr.base_ref == "main"
    assert pr.changed_files == ("README.md", "deck/cards/f.yaml")

    # 1st upsert creates a new comment
    url1 = gh.upsert_sticky_comment(42, f"{STICKY_COMMENT_MARKER}\nFirst run")
    assert url1.endswith("#issuecomment-555")
    assert any(
        "POST" in argv and "issues/42/comments" in " ".join(argv) for argv, _ in calls
    )

    # 2nd upsert finds comment #555 by marker and PATCHes it in place
    url2 = gh.upsert_sticky_comment(42, f"{STICKY_COMMENT_MARKER}\nSecond run")
    assert url2 == url1
    assert any(
        "PATCH" in argv and "issues/comments/555" in " ".join(argv) for argv, _ in calls
    )
    assert existing_comments[-1]["body"].endswith("Second run")

    # Commit status payload is pinned to head_sha and enforces <= 140 char description
    long_desc = "x" * 200
    payload = gh.post_commit_status(
        "abc1234def5678",
        state="success",
        description=long_desc,
        target_url=url2,
    )
    assert payload["context"] == STATUS_CONTEXT
    assert payload["state"] == "success"
    assert payload["target_url"] == url2
    assert len(payload["description"]) <= 140


# ---------------------------------------------------------------------------
# Slice 5: End-to-end run_verify_pr (Tier 0/1/2, --allow-code-changes, dry-run)
# ---------------------------------------------------------------------------


def _build_mini_deck_for_verify_pr(tmp_path: Path) -> tuple[Path, Path]:
    from anki_german.store import (
        ORDER_SCHEMA_VERSION,
        Card,
        CardExample,
        DeckOrder,
        OrderEntry,
        OrderPolicy,
        OrderSignOff,
        OrderSummary,
        SchedulingOverrides,
        save_cards,
        save_order,
    )

    cards_dir = tmp_path / "deck" / "cards"
    order_path = tmp_path / "deck" / "order.yaml"

    cards: dict[str, Card] = {
        "Farbe|noun|f": Card(
            canonical_key="Farbe|noun|f",
            lemma="Farbe",
            pos="noun",
            ipa="ˈfaʁbə",
            morphology={"gender": "f", "article": "die", "plural": "Farben"},
            definition="color, paint",
            example=CardExample(
                de="Die **Farbe** ist hell.", en="The color is bright."
            ),
        ),
        "umgehen|verb|sep": Card(
            canonical_key="umgehen|verb|sep",
            lemma="umgehen",
            pos="verb",
            ipa="ˈʊmˌɡeːən",
            morphology={"separable": True, "auxiliaries": ["sein"]},
            definition="to deal with, to handle",
            example=CardExample(
                de="Er **geht** gut damit **um**.", en="He handles it well."
            ),
        ),
        "umgehen|verb|insep": Card(
            canonical_key="umgehen|verb|insep",
            lemma="umgehen",
            pos="verb",
            ipa="ʊmˈɡeːən",
            morphology={"separable": False, "auxiliaries": ["haben"]},
            definition="to bypass, to avoid",
            example=CardExample(
                de="Wir **umgehen** das Problem.", en="We bypass the problem."
            ),
        ),
    }
    # Add 22 more simple cards so stratified 20-card audio & 10-card enrich selection are tested at full size
    for i in range(1, 23):
        lemma = f"Wort{i:02d}"
        key = f"{lemma}|noun|n"
        cards[key] = Card(
            canonical_key=key,
            lemma=lemma,
            pos="noun",
            ipa="vɔʁt",
            morphology={"gender": "n", "article": "das"},
            definition=f"word number {i}",
            example=CardExample(
                de=f"Das **{lemma}** ist kurz.", en=f"The word {i} is short."
            ),
        )

    ordered_keys = ["Farbe|noun|f", "umgehen|verb|sep", "umgehen|verb|insep"] + [
        f"Wort{i:02d}|noun|n" for i in range(1, 23)
    ]
    entries = [
        OrderEntry(key=k, origin="core", freq_rank=idx)
        for idx, k in enumerate(ordered_keys, start=1)
    ]
    manifest = DeckOrder(
        schema_version=ORDER_SCHEMA_VERSION,
        policy=OrderPolicy(
            a1_floor=1, min_lead_time=1, max_depth_early=2, max_depth_deck=3
        ),
        summary=OrderSummary(
            total_count=len(entries),
            core_count=len(entries),
            pulled_forward_count=0,
            added_root_count=0,
        ),
        sign_off=OrderSignOff(),
        scheduling_overrides=SchedulingOverrides(),
        order=entries,
    )
    save_cards(cards, cards_dir, write_all_shards=False)
    save_order(manifest, order_path)
    return cards_dir, order_path


def _make_fake_gh(
    *,
    pr_number: int,
    head_sha: str,
    base_sha: str,
    changed_files: list[str],
    initial_comments: list[dict] | None = None,
):
    from anki_german.verify_pr import DEFAULT_REPO, CommandResult, GitHubClient

    status_posts: list[dict] = []
    comment_writes: list[tuple[str, str, str]] = []  # (method, endpoint, body)
    comments = list(initial_comments or [])

    def runner(argv: list[str], stdin_text: str | None = None) -> CommandResult:
        joined = " ".join(argv)
        if f"pulls/{pr_number}/files" in joined:
            return CommandResult(
                0, json.dumps([{"filename": f} for f in changed_files]), ""
            )
        if f"pulls/{pr_number}" in joined:
            return CommandResult(
                0,
                json.dumps(
                    {
                        "number": pr_number,
                        "title": f"PR #{pr_number}",
                        "html_url": f"https://github.com/{DEFAULT_REPO}/pull/{pr_number}",
                        "head": {"sha": head_sha, "ref": "feature"},
                        "base": {"sha": base_sha, "ref": "main"},
                    }
                ),
                "",
            )
        if f"issues/{pr_number}/comments" in joined and "--method" not in argv:
            return CommandResult(0, json.dumps(comments), "")
        if f"issues/{pr_number}/comments" in joined and "POST" in argv:
            body = json.loads(stdin_text or "{}")["body"]
            cid = 900 + len(comments)
            url = (
                f"https://github.com/{DEFAULT_REPO}/pull/{pr_number}#issuecomment-{cid}"
            )
            rec = {"id": cid, "body": body, "html_url": url}
            comments.append(rec)
            comment_writes.append(("POST", f"issues/{pr_number}/comments", body))
            return CommandResult(0, json.dumps(rec), "")
        if "issues/comments/" in joined and "PATCH" in argv:
            body = json.loads(stdin_text or "{}")["body"]
            endpoint = argv[-3] if "--input" in argv else argv[-1]
            url = f"https://github.com/{DEFAULT_REPO}/pull/{pr_number}#issuecomment-777"
            comment_writes.append(("PATCH", endpoint, body))
            return CommandResult(
                0, json.dumps({"id": 777, "body": body, "html_url": url}), ""
            )
        if f"statuses/{head_sha}" in joined and "POST" in argv:
            payload = json.loads(stdin_text or "{}")
            status_posts.append(payload)
            return CommandResult(0, json.dumps(payload), "")
        raise AssertionError(f"Unexpected gh argv: {argv}")

    client = GitHubClient(repo=DEFAULT_REPO, runner=runner)
    return client, status_posts, comment_writes


def _make_fake_git(*, head_sha: str, dirty_status: str = "", head_rc: int = 0):
    from anki_german.verify_pr import CommandResult

    def runner(argv: list[str], stdin_text: str | None = None) -> CommandResult:
        if "rev-parse" in argv and "HEAD" in argv:
            return CommandResult(
                head_rc,
                f"{head_sha}\n" if head_rc == 0 else "",
                "" if head_rc == 0 else "not a git repo",
            )
        if "status" in argv and "--porcelain" in argv:
            return CommandResult(0, dirty_status, "")
        return CommandResult(128, "", f"unexpected git command: {argv}")

    return runner


def test_run_verify_pr_tier0_transitions_pending_to_success_and_updates_sticky_comment(
    tmp_path: Path,
) -> None:
    from anki_german.verify_pr import STICKY_COMMENT_MARKER, run_verify_pr

    cards_dir, order_path = _build_mini_deck_for_verify_pr(tmp_path)
    base_y = _card_shard_yaml({"Farbe|noun|f": _sample_noun_card(definition="colour")})
    head_y = _card_shard_yaml({"Farbe|noun|f": _sample_noun_card(definition="color")})

    gh, statuses, comment_writes = _make_fake_gh(
        pr_number=43,
        head_sha="99887766554433221100",
        base_sha="00000000000000000000",
        changed_files=["deck/cards/f.yaml"],
        initial_comments=[
            {
                "id": 777,
                "body": f"{STICKY_COMMENT_MARKER}\nold run",
                "html_url": "https://github.com/wblakecaldwell/anki-german-roots-first/pull/43#issuecomment-777",
            }
        ],
    )

    audio_called = False

    def fail_if_audio_called(jobs):
        nonlocal audio_called
        audio_called = True
        return []

    report = run_verify_pr(
        43,
        cards_dir=cards_dir,
        order_path=order_path,
        gh_client=gh,
        git_runner=_make_fake_git(head_sha="99887766554433221100"),
        file_loader=lambda ref, path: (
            base_y if ref == "00000000000000000000" else head_y
        ),
        pytest_runner=lambda: (True, "322 passed"),
        audio_verifier=fail_if_audio_called,
        now_iso=lambda: "2026-12-03T17:00:00Z",
    )

    assert report.passed is True
    assert report.classification.tier == 0
    assert audio_called is False
    assert [s["state"] for s in statuses] == ["pending", "success"]
    assert statuses[-1]["target_url"].endswith("#issuecomment-777")
    assert len(comment_writes) == 1
    assert comment_writes[0][0] == "PATCH"
    assert STICKY_COMMENT_MARKER in comment_writes[0][2]


def test_run_verify_pr_tier1_runs_only_changed_clips_and_reports_failure_on_asr_fail(
    tmp_path: Path,
) -> None:
    from anki_german.verify_pr import ASRCheckRow, run_verify_pr

    cards_dir, order_path = _build_mini_deck_for_verify_pr(tmp_path)
    base_y = _card_shard_yaml({"Farbe|noun|f": _sample_noun_card()})
    head_y = _card_shard_yaml(
        {
            "Farbe|noun|f": _sample_noun_card(
                example={"de": "Die **Farbe** leuchtet.", "en": "The color glows."}
            )
        }
    )

    gh, statuses, comment_writes = _make_fake_gh(
        pr_number=44,
        head_sha="11223344556677889900",
        base_sha="aaaaaaaaaaaaaaaaaaaa",
        changed_files=["deck/cards/f.yaml"],
    )

    received_jobs = []

    def fake_audio_verifier(jobs):
        received_jobs.extend(jobs)
        return [
            ASRCheckRow(
                canonical_key=j.canonical_key,
                clip_kind=j.kind,
                text=j.tts_text,
                transcript="Die Fabe leuchtet",
                wer=0.33,
                duration_s=2.1,
                peak=0.88,
                rms_dbfs=-19.0,
                passed=False,
                status="FAIL (ASR mismatch)",
            )
            for j in jobs
        ]

    report = run_verify_pr(
        44,
        cards_dir=cards_dir,
        order_path=order_path,
        gh_client=gh,
        git_runner=_make_fake_git(head_sha="11223344556677889900"),
        file_loader=lambda ref, path: (
            base_y if ref == "aaaaaaaaaaaaaaaaaaaa" else head_y
        ),
        pytest_runner=lambda: (True, "322 passed"),
        audio_verifier=fake_audio_verifier,
    )

    assert report.classification.tier == 1
    assert [(j.canonical_key, j.kind) for j in received_jobs] == [
        ("Farbe|noun|f", "sent")
    ]
    assert report.passed is False
    assert [s["state"] for s in statuses] == ["pending", "failure"]
    assert comment_writes[0][0] == "POST"
    assert "❌ FAIL" in comment_writes[0][2]


def test_run_verify_pr_tier2_refuses_without_allow_code_changes_and_runs_smoke_when_allowed(
    tmp_path: Path,
) -> None:
    import pytest

    from anki_german.verify_pr import (
        ASRCheckRow,
        EnrichCheckRow,
        UntrustedCodeChangesError,
        run_verify_pr,
    )

    cards_dir, order_path = _build_mini_deck_for_verify_pr(tmp_path)
    gh, statuses, comment_writes = _make_fake_gh(
        pr_number=45,
        head_sha="deadbeef000011112222",
        base_sha="bbbbbbbbbbbbbbbbbbbb",
        changed_files=["src/anki_german/audio.py", "src/anki_german/enrich.py"],
    )

    # Without --allow-code-changes: MUST refuse before posting status or running checks
    with pytest.raises(UntrustedCodeChangesError, match="--allow-code-changes"):
        run_verify_pr(
            45,
            cards_dir=cards_dir,
            order_path=order_path,
            gh_client=gh,
            allow_code_changes=False,
            pytest_runner=lambda: (_ for _ in ()).throw(
                AssertionError("should not run")
            ),
        )
    assert statuses == []
    assert comment_writes == []

    # With --allow-code-changes: runs 20-card audio smoke (incl. dual-sep), 10-card enrich smoke,
    # and stratified Golden Set eval smoke
    mini_golden = _write_mini_golden_set(tmp_path)
    seen_audio_keys: list[str] = []
    seen_enrich_keys: list[str] = []
    seen_eval_keys: list[str] = []

    def fake_audio(jobs):
        seen_audio_keys.extend(j.canonical_key for j in jobs)
        return [
            ASRCheckRow(
                canonical_key=j.canonical_key,
                clip_kind=j.kind,
                text=j.tts_text,
                transcript=j.tts_text,
                wer=0.0,
                duration_s=1.2,
                peak=0.85,
                rms_dbfs=-18.5,
                passed=True,
                status="PASS",
            )
            for j in jobs
        ]

    def fake_enrich(cards):
        seen_enrich_keys.extend(c.canonical_key for c in cards)
        return [
            EnrichCheckRow(
                canonical_key=c.canonical_key,
                status="ok",
                example_ok=True,
                quote_ok=True,
                passed=True,
            )
            for c in cards
        ]

    from anki_german.verify_pr import EvalSmokeCheckRow

    def fake_eval(items):
        seen_eval_keys.extend(it.card.canonical_key for it in items)
        return [
            EvalSmokeCheckRow(
                canonical_key=it.card.canonical_key,
                stratum=it.golden.stratum,
                expect=it.golden.expect,
                generated=it.golden.expect != "must_skip",
                hard_qa_ok=True,
                passed=True,
                details="ok",
            )
            for it in items
        ]

    report = run_verify_pr(
        45,
        cards_dir=cards_dir,
        order_path=order_path,
        golden_set_path=mini_golden,
        eval_smoke_count=6,
        gh_client=gh,
        git_runner=_make_fake_git(head_sha="deadbeef000011112222"),
        allow_code_changes=True,
        pytest_runner=lambda: (True, "322 passed"),
        audio_verifier=fake_audio,
        enrich_verifier=fake_enrich,
        eval_verifier=fake_eval,
    )
    assert report.passed is True
    assert report.classification.tier == 2
    # 20 distinct cards (each word+sent -> 40 jobs) including both umgehen|verb|sep & insep
    assert len(set(seen_audio_keys)) == 20
    assert "umgehen|verb|sep" in seen_audio_keys
    assert "umgehen|verb|insep" in seen_audio_keys
    assert len(seen_enrich_keys) == 10
    assert len(seen_eval_keys) == 6
    assert [s["state"] for s in statuses] == ["pending", "success"]


def test_run_verify_pr_dry_run_makes_zero_github_writes(tmp_path: Path) -> None:
    from io import StringIO

    from rich.console import Console

    from anki_german.verify_pr import STICKY_COMMENT_MARKER, run_verify_pr

    cards_dir, order_path = _build_mini_deck_for_verify_pr(tmp_path)
    gh, statuses, comment_writes = _make_fake_gh(
        pr_number=46,
        head_sha="fedcba9876543210",
        base_sha="cccccccccccccccc",
        changed_files=["README.md"],
    )

    buf = StringIO()
    con = Console(file=buf, width=120, force_terminal=False)
    report = run_verify_pr(
        46,
        cards_dir=cards_dir,
        order_path=order_path,
        gh_client=gh,
        git_runner=_make_fake_git(head_sha="fedcba9876543210"),
        dry_run=True,
        pytest_runner=lambda: (True, "322 passed"),
        console=con,
    )

    assert report.dry_run is True
    assert report.passed is True
    assert statuses == []
    assert comment_writes == []
    rendered = buf.getvalue()
    assert STICKY_COMMENT_MARKER in rendered
    assert "local-hardware-verify" in rendered


def test_github_client_fetch_file_at_ref_decodes_base64_and_default_loader_fallback() -> (
    None
):
    import base64

    from anki_german.verify_pr import (
        DEFAULT_REPO,
        CommandResult,
        GitHubClient,
        _default_file_loader,
    )

    sample = "schema_version: 1\ncards: {}\n"
    b64 = base64.b64encode(sample.encode("utf-8")).decode("ascii")

    def fake_gh(argv: list[str], stdin_text: str | None = None) -> CommandResult:
        joined = " ".join(argv)
        if "contents/deck/cards/a.yaml?ref=abc123" in joined:
            return CommandResult(
                0, json.dumps({"encoding": "base64", "content": b64}), ""
            )
        return CommandResult(1, "", "404 Not Found")

    gh = GitHubClient(repo=DEFAULT_REPO, runner=fake_gh)
    assert gh.fetch_file_at_ref("abc123", "deck/cards/a.yaml") == sample
    assert gh.fetch_file_at_ref("abc123", "deck/cards/missing.yaml") is None

    # Default file loader falls back from failing `git show` to GitHub API
    loader = _default_file_loader(
        gh, cmd_runner=lambda argv, stdin: CommandResult(128, "", "not in local git")
    )
    assert loader("abc123", "deck/cards/a.yaml") == sample
    assert loader("abc123", "deck/cards/missing.yaml") is None


def test_run_verify_pr_reports_failure_on_pytest_or_deck_errors_and_renders_asr_table(
    tmp_path: Path,
) -> None:
    from io import StringIO

    from rich.console import Console

    from anki_german.verify_pr import (
        ASRCheckRow,
        render_verify_pr_report,
        run_verify_pr,
    )

    cards_dir, order_path = _build_mini_deck_for_verify_pr(tmp_path)
    gh, statuses, comment_writes = _make_fake_gh(
        pr_number=47,
        head_sha="5555666677778888",
        base_sha="1111222233334444",
        changed_files=["README.md"],
    )

    # require_sign_off=True on unsigned fixture triggers deck validation failure AND pytest fails
    report = run_verify_pr(
        47,
        cards_dir=cards_dir,
        order_path=order_path,
        gh_client=gh,
        git_runner=_make_fake_git(head_sha="5555666677778888"),
        require_sign_off=True,
        pytest_runner=lambda: (False, "1 failed, 321 passed"),
    )
    assert report.passed is False
    assert report.deck_valid is False
    assert report.pytest_passed is False
    assert [s["state"] for s in statuses] == ["pending", "failure"]
    assert "deck invariants failed" in statuses[-1]["description"]
    assert "pytest failed" in statuses[-1]["description"]
    assert "❌ FAIL" in comment_writes[0][2]

    # Also verify Rich table rendering with ASR rows
    from dataclasses import replace

    with_asr = replace(
        report,
        asr_rows=(
            ASRCheckRow(
                canonical_key="Farbe|noun|f",
                clip_kind="word",
                text="die Farbe.",
                transcript="die Farbe",
                wer=0.0,
                duration_s=1.05,
                peak=0.86,
                rms_dbfs=-19.2,
                passed=True,
                status="PASS",
            ),
        ),
    )
    buf = StringIO()
    render_verify_pr_report(
        Console(file=buf, width=120, force_terminal=False), with_asr
    )
    out = buf.getvalue()
    assert "Farbe|noun|f" in out
    assert "die Farbe" in out


def test_run_verify_pr_refuses_when_local_head_mismatches_pr_head_sha(
    tmp_path: Path,
) -> None:
    import pytest

    from anki_german.verify_pr import CheckoutMismatchError, run_verify_pr

    cards_dir, order_path = _build_mini_deck_for_verify_pr(tmp_path)
    gh, statuses, comment_writes = _make_fake_gh(
        pr_number=51,
        head_sha="aaaaaaaaaaaaaaaaaaaa11111111111111111111",
        base_sha="0000000000000000000000000000000000000000",
        changed_files=["README.md"],
    )

    with pytest.raises(CheckoutMismatchError, match="gh pr checkout 51"):
        run_verify_pr(
            51,
            cards_dir=cards_dir,
            order_path=order_path,
            gh_client=gh,
            git_runner=_make_fake_git(
                head_sha="bbbbbbbbbbbbbbbbbbbb22222222222222222222"
            ),
            pytest_runner=lambda: (_ for _ in ()).throw(
                AssertionError("pytest must not run on mismatched HEAD")
            ),
        )
    assert statuses == []
    assert comment_writes == []


def test_run_verify_pr_refuses_when_tracked_tree_is_dirty(tmp_path: Path) -> None:
    import pytest

    from anki_german.verify_pr import CheckoutMismatchError, run_verify_pr

    cards_dir, order_path = _build_mini_deck_for_verify_pr(tmp_path)
    head_sha = "cccccccccccccccccccc33333333333333333333"
    gh, statuses, comment_writes = _make_fake_gh(
        pr_number=52,
        head_sha=head_sha,
        base_sha="0000000000000000000000000000000000000000",
        changed_files=["README.md"],
    )

    with pytest.raises(CheckoutMismatchError, match=r"deck/cards/f\.yaml"):
        run_verify_pr(
            52,
            cards_dir=cards_dir,
            order_path=order_path,
            gh_client=gh,
            git_runner=_make_fake_git(
                head_sha=head_sha,
                dirty_status=" M deck/cards/f.yaml\n",
            ),
            pytest_runner=lambda: (_ for _ in ()).throw(
                AssertionError("pytest must not run on dirty tree")
            ),
        )
    assert statuses == []
    assert comment_writes == []


def test_run_verify_pr_succeeds_when_local_head_matches_and_tree_is_clean(
    tmp_path: Path,
) -> None:
    from anki_german.verify_pr import run_verify_pr

    cards_dir, order_path = _build_mini_deck_for_verify_pr(tmp_path)
    head_sha = "dddddddddddddddddddd44444444444444444444"
    gh, statuses, comment_writes = _make_fake_gh(
        pr_number=53,
        head_sha=head_sha,
        base_sha="0000000000000000000000000000000000000000",
        changed_files=["README.md"],
    )

    report = run_verify_pr(
        53,
        cards_dir=cards_dir,
        order_path=order_path,
        gh_client=gh,
        git_runner=_make_fake_git(head_sha=head_sha, dirty_status=""),
        pytest_runner=lambda: (True, "322 passed"),
    )
    assert report.passed is True
    assert [s["state"] for s in statuses] == ["pending", "success"]
    assert len(comment_writes) == 1


def test_verify_pr_reuses_shared_audio_job_and_override_helpers() -> None:
    from anki_german.audio import (
        build_card_audio_job,
        extract_sent_override,
        extract_word_override,
    )
    from anki_german.store import Card, CardExample
    from anki_german.verify_pr import build_audio_jobs_for_clips

    assert extract_word_override("die Farbe") == "die Farbe"
    assert extract_word_override({"word": "das Haus"}) == "das Haus"
    assert extract_sent_override({"sent": "A"}) == "A"
    assert extract_sent_override({"sentence": "B"}) == "B"
    assert extract_sent_override({"example": "C"}) == "C"

    cards = {
        "Farbe|noun|f": Card(
            canonical_key="Farbe|noun|f",
            lemma="Farbe",
            pos="noun",
            ipa="/ˈfaʁbə/",
            morphology={"gender": "f"},
            definition="color",
            example=CardExample(
                de="Die **Farbe** ist hell.", en="The color is bright."
            ),
            tts_override={"example": "Die Farbe ist sehr hell."},
        ),
        "umgehen|verb|sep": Card(
            canonical_key="umgehen|verb|sep",
            lemma="umgehen",
            pos="verb",
            ipa="/ˈʊmˌɡeːən/",
            morphology={"separable": True},
            definition="to deal with",
            example=CardExample(de="Er **geht** damit **um**.", en="He deals with it."),
        ),
    }

    jobs = build_audio_jobs_for_clips(
        cards,
        [("Farbe|noun|f", "sent"), ("umgehen|verb|sep", "word")],
    )
    assert jobs == [
        build_card_audio_job(cards["Farbe|noun|f"], "sent"),
        build_card_audio_job(cards["umgehen|verb|sep"], "word"),
    ]
    assert jobs[0].raw_text == "Die Farbe ist sehr hell."
    assert jobs[1].separability == "sep"


def test_format_pr_comment_caps_bulk_tables_below_github_limit_and_surfaces_failures() -> (
    None
):
    from anki_german.verify_pr import (
        COMMENT_SAFE_MAX_CHARS,
        GITHUB_COMMENT_MAX_CHARS,
        ASRCheckRow,
        CardDiff,
        PRClassification,
        PRMetadata,
        VerifyPRReport,
        format_pr_comment,
    )

    diffs = tuple(
        CardDiff(
            shard_path="deck/cards/a.yaml",
            canonical_key=f"Wort{i}|noun|m",
            change_type="added",
            changed_fields=("lemma", "example.de"),
            audio_clips=("word", "sent"),
        )
        for i in range(600)
    )
    asr_rows = tuple(
        ASRCheckRow(
            canonical_key=f"Wort{i}|noun|m",
            clip_kind="word",
            text=f"der Wort{i}.",
            transcript=f"der Wort{i}.",
            wer=0.0,
            duration_s=0.8,
            peak=0.7,
            rms_dbfs=-22.0,
            passed=True,
            status="PASS",
        )
        for i in range(1200)
    ) + (
        ASRCheckRow(
            canonical_key="BrokenClip|noun|m",
            clip_kind="word",
            text="der BrokenClip.",
            transcript="der Falsch.",
            wer=1.0,
            duration_s=0.9,
            peak=0.8,
            rms_dbfs=-21.0,
            passed=False,
            status="FAIL (asr_mismatch)",
        ),
    )
    report = VerifyPRReport(
        pr=PRMetadata(
            pr_number=26,
            title="Bulk v1.0 PR",
            head_sha="297ba88ec7216ee53baa8282b97cdcfac016a387",
            base_ref="main",
            base_sha="e2b9f45",
            head_ref="integration/v1-remediation",
            url="https://github.com/wblakecaldwell/anki-german-roots-first/pull/26",
            repo="wblakecaldwell/anki-german-roots-first",
            changed_files=tuple(
                f"deck/cards/{chr(97 + (i % 26))}_{i}.yaml" for i in range(60)
            ),
        ),
        classification=PRClassification(
            tier=2,
            tier_label="Tier 2 (Bulk Smoke)",
            changed_files=tuple(
                f"deck/cards/{chr(97 + (i % 26))}_{i}.yaml" for i in range(60)
            ),
            card_diffs=diffs,
            audio_clips=tuple((f"Wort{i}|noun|m", "word") for i in range(600)),
            pipeline_code_files=("src/anki_german/audio.py",),
            run_audio_smoke=True,
            run_enrich_smoke=False,
            requires_code_approval=True,
        ),
        verified_at="2026-12-03T18:05:00Z",
        deck_valid=True,
        deck_errors=(),
        pytest_passed=True,
        pytest_summary="357 passed",
        asr_rows=asr_rows,
        enrich_rows=(),
        passed=False,
        status_state="failure",
        status_description="FAIL (Tier 2): 1/1201 audio/ASR clips failed",
    )

    body = format_pr_comment(report)
    assert len(body) <= COMMENT_SAFE_MAX_CHARS < GITHUB_COMMENT_MAX_CHARS
    assert "BrokenClip\\|noun\\|m" in body
    assert "FAIL (asr_mismatch)" in body
    assert "600 total" in body
    assert "1,200/1,201 passed" in body
    assert "Status check `local-hardware-verify` set to **`failure`**" in body


# ---------------------------------------------------------------------------
# Slice 6 (Issue #36): Golden Set Tier 0, LLM prompt/generator Tier 2 eval
# smoke, and evals/ clean-checkout guard
# ---------------------------------------------------------------------------


def test_golden_set_only_and_eval_compare_prs_remain_tier0() -> None:
    from anki_german.verify_pr import classify_pr_changes

    cls_golden = classify_pr_changes(["evals/golden/memory_hooks_v1.yaml"], [])
    assert cls_golden.tier == 0
    assert cls_golden.run_audio_smoke is False
    assert cls_golden.run_enrich_smoke is False
    assert cls_golden.run_eval_smoke is False
    assert cls_golden.requires_code_approval is False
    assert cls_golden.pipeline_code_files == ()

    cls_golden_and_baseline = classify_pr_changes(
        [
            "evals/golden/memory_hooks_v1.yaml",
            "evals/baselines/memory_hooks.yaml",
            "src/anki_german/eval_compare.py",
            "docs/agents/eval-workflow.md",
        ],
        [],
    )
    assert cls_golden_and_baseline.tier == 0
    assert cls_golden_and_baseline.run_eval_smoke is False
    assert cls_golden_and_baseline.requires_code_approval is False


def test_llm_prompt_and_generator_modules_classify_as_tier2_eval_smoke() -> None:
    from anki_german.verify_pr import classify_pr_changes

    for rel in (
        "src/anki_german/eval_engine.py",
        "src/anki_german/eval_judge.py",
        "src/anki_german/mnemonics.py",
        "src/anki_german/regenerate.py",
        "evals/prompts/memory_hooks_v2.txt",
    ):
        cls = classify_pr_changes([rel], [])
        assert cls.tier == 2, f"{rel} must classify as Tier 2"
        assert cls.run_eval_smoke is True, f"{rel} must enable run_eval_smoke"
        assert cls.run_audio_smoke is False
        assert cls.run_enrich_smoke is False
        assert cls.requires_code_approval is True
        assert cls.pipeline_code_files == (rel,)
        assert "Eval Smoke" in cls.tier_label

    # enrich.py triggers both enrichment smoke and stratified Golden Set eval smoke
    cls_enrich = classify_pr_changes(["src/anki_german/enrich.py"], [])
    assert cls_enrich.tier == 2
    assert cls_enrich.run_enrich_smoke is True
    assert cls_enrich.run_eval_smoke is True
    assert cls_enrich.requires_code_approval is True
    assert cls_enrich.pipeline_code_files == ("src/anki_german/enrich.py",)


def test_verify_local_checkout_guards_evals_alongside_deck_src_tests_scripts() -> None:
    import pytest

    from anki_german.verify_pr import (
        CHECKOUT_CLEAN_PATHS,
        CheckoutMismatchError,
        CommandResult,
        verify_local_checkout,
    )

    assert set(CHECKOUT_CLEAN_PATHS) >= {"deck", "evals", "src", "tests", "scripts"}

    seen_argvs: list[list[str]] = []

    def recording_git(argv: list[str], stdin_text: str | None = None) -> CommandResult:
        seen_argvs.append(list(argv))
        if "rev-parse" in argv:
            return CommandResult(0, "abc123def456\n", "")
        if "status" in argv and "--porcelain" in argv:
            return CommandResult(0, " M evals/golden/memory_hooks_v1.yaml\n", "")
        return CommandResult(1, "", "unexpected")

    with pytest.raises(
        CheckoutMismatchError, match=r"evals/golden/memory_hooks_v1\.yaml"
    ):
        verify_local_checkout(
            "abc123def456",
            pr_number=36,
            cmd_runner=recording_git,
        )

    status_calls = [argv for argv in seen_argvs if "status" in argv]
    assert len(status_calls) == 1
    assert "evals" in status_calls[0]
    assert "deck" in status_calls[0]
    assert "src" in status_calls[0]
    assert "tests" in status_calls[0]
    assert "scripts" in status_calls[0]


def _write_mini_golden_set(tmp_path: Path) -> Path:
    import yaml

    items = [
        {
            "canonical_key": "Farbe|noun|f",
            "stratum": "must_skip",
            "expect": "must_skip",
            "notes": "Negative control 1",
        },
        {
            "canonical_key": "Wort01|noun|n",
            "stratum": "must_skip",
            "expect": "must_skip",
            "notes": "Negative control 2",
        },
        {
            "canonical_key": "umgehen|verb|sep",
            "stratum": "no_story_root",
            "expect": "must_generate",
            "lane_expects": {"gender": "must_skip"},
            "notes": "Generate target 1",
        },
        {
            "canonical_key": "umgehen|verb|insep",
            "stratum": "no_story_root",
            "expect": "must_generate",
            "lane_expects": {"gender": "must_skip"},
            "notes": "Generate target 2",
        },
        {
            "canonical_key": "Wort02|noun|n",
            "stratum": "false_friend",
            "expect": "must_generate",
            "lane_expects": {"gender": "optional"},
            "notes": "False friend 1",
        },
        {
            "canonical_key": "Wort03|noun|n",
            "stratum": "false_friend",
            "expect": "must_generate",
            "lane_expects": {"gender": "optional"},
            "notes": "False friend 2",
        },
        {
            "canonical_key": "Wort04|noun|n",
            "stratum": "unpredictable_gender",
            "expect": "optional",
            "notes": "Gender 1",
        },
        {
            "canonical_key": "Wort05|noun|n",
            "stratum": "unpredictable_gender",
            "expect": "optional",
            "notes": "Gender 2",
        },
    ]
    path = tmp_path / "evals" / "golden" / "mini_v1.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "task": "memory_hooks",
                "name": "mini_v1",
                "description": "Mini stratified Golden Set for verify-pr tests",
                "items": items,
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    return path


def test_select_stratified_eval_smoke_items_covers_all_strata_deterministically() -> (
    None
):
    from collections import Counter

    from anki_german.eval_engine import load_golden_set
    from anki_german.verify_pr import select_stratified_eval_smoke_items

    golden = load_golden_set(REPO_ROOT / "evals" / "golden" / "memory_hooks_v1.yaml")

    slice_12 = select_stratified_eval_smoke_items(golden, count=12)
    assert len(slice_12) == 12
    assert len({it.canonical_key for it in slice_12}) == 12
    counts_12 = Counter(it.stratum for it in slice_12)
    assert len(counts_12) == 6
    assert set(counts_12.values()) == {2}
    # Deterministic across repeated calls
    assert slice_12 == select_stratified_eval_smoke_items(golden, count=12)

    slice_15 = select_stratified_eval_smoke_items(golden, count=15)
    assert len(slice_15) == 15
    counts_15 = Counter(it.stratum for it in slice_15)
    assert len(counts_15) == 6
    assert set(counts_15.values()) == {2, 3}

    import pytest

    with pytest.raises(ValueError, match="eval_smoke_count"):
        select_stratified_eval_smoke_items(golden, count=0)
    with pytest.raises(ValueError, match="eval_smoke_count"):
        select_stratified_eval_smoke_items(golden, count=-3)
    assert len(select_stratified_eval_smoke_items(golden, count=200)) == len(
        golden.items
    )


def test_run_verify_pr_tier2_eval_smoke_pass_and_fail_behavior(tmp_path: Path) -> None:
    from io import StringIO

    import pytest
    from rich.console import Console

    from anki_german.verify_pr import (
        EvalSmokeCheckRow,
        UntrustedCodeChangesError,
        run_verify_pr,
    )

    cards_dir, order_path = _build_mini_deck_for_verify_pr(tmp_path)
    mini_golden = _write_mini_golden_set(tmp_path)
    head_sha = "1234567890abcdef1234567890abcdef12345678"

    gh, statuses, comment_writes = _make_fake_gh(
        pr_number=60,
        head_sha=head_sha,
        base_sha="0" * 40,
        changed_files=["src/anki_german/eval_engine.py"],
    )

    # 1. Refused without --allow-code-changes
    with pytest.raises(UntrustedCodeChangesError, match="eval_engine.py"):
        run_verify_pr(
            60,
            cards_dir=cards_dir,
            order_path=order_path,
            golden_set_path=mini_golden,
            gh_client=gh,
            allow_code_changes=False,
        )
    assert statuses == []
    assert comment_writes == []

    # 2. Passing stratified eval smoke transitions pending -> success & renders comment + Rich table
    seen_strata: list[str] = []

    def fake_eval_pass(items):
        seen_strata.extend(it.golden.stratum for it in items)
        return [
            EvalSmokeCheckRow(
                canonical_key=it.card.canonical_key,
                stratum=it.golden.stratum,
                expect=it.golden.expect,
                generated=it.golden.expect != "must_skip",
                hard_qa_ok=True,
                passed=True,
                details="ok",
            )
            for it in items
        ]

    buf = StringIO()
    report_ok = run_verify_pr(
        60,
        cards_dir=cards_dir,
        order_path=order_path,
        golden_set_path=mini_golden,
        eval_smoke_count=4,
        gh_client=gh,
        git_runner=_make_fake_git(head_sha=head_sha),
        allow_code_changes=True,
        pytest_runner=lambda: (True, "412 passed"),
        eval_verifier=fake_eval_pass,
        console=Console(file=buf, width=120, force_terminal=False),
    )
    assert report_ok.passed is True
    assert report_ok.classification.tier == 2
    assert report_ok.classification.run_eval_smoke is True
    assert len(report_ok.eval_smoke_rows) == 4
    assert len(set(seen_strata)) == 4
    assert [s["state"] for s in statuses] == ["pending", "success"]
    assert "4 eval smoke cards" in statuses[-1]["description"]
    assert "Local Stratified Golden Set Eval Smoke Checks" in comment_writes[0][2]
    assert "Eval Smoke" in buf.getvalue()

    # 3. Failing eval smoke card transitions pending -> failure
    gh_fail, statuses_fail, comments_fail = _make_fake_gh(
        pr_number=61,
        head_sha=head_sha,
        base_sha="0" * 40,
        changed_files=["src/anki_german/eval_judge.py"],
    )

    def fake_eval_fail(items):
        rows = []
        for idx, it in enumerate(items):
            ok = idx != 0
            rows.append(
                EvalSmokeCheckRow(
                    canonical_key=it.card.canonical_key,
                    stratum=it.golden.stratum,
                    expect=it.golden.expect,
                    generated=True,
                    hard_qa_ok=ok,
                    passed=ok,
                    details="ok" if ok else "must_skip_fp",
                )
            )
        return rows

    report_fail = run_verify_pr(
        61,
        cards_dir=cards_dir,
        order_path=order_path,
        golden_set_path=mini_golden,
        eval_smoke_count=4,
        gh_client=gh_fail,
        git_runner=_make_fake_git(head_sha=head_sha),
        allow_code_changes=True,
        pytest_runner=lambda: (True, "412 passed"),
        eval_verifier=fake_eval_fail,
    )
    assert report_fail.passed is False
    assert [s["state"] for s in statuses_fail] == ["pending", "failure"]
    assert "1/4 eval smoke cards failed" in statuses_fail[-1]["description"]
    assert "❌ FAIL" in comments_fail[0][2]
    assert "must_skip_fp" in comments_fail[0][2]


def test_default_eval_verifier_runs_layer1_checks_offline_with_fake_llm(
    tmp_path: Path,
) -> None:
    from anki_german.eval_engine import load_golden_set, resolve_golden_items
    from anki_german.verify_pr import _default_eval_verifier

    cards_dir, order_path = _build_mini_deck_for_verify_pr(tmp_path)
    mini_golden = _write_mini_golden_set(tmp_path)
    golden = load_golden_set(mini_golden)
    resolved = resolve_golden_items(golden, cards_dir=cards_dir, order_path=order_path)[
        :3
    ]

    seen_calls: list[tuple[str, str, float]] = []

    class CanonicalThreeLaneFakeLLM:
        def chat_json(
            self,
            messages,
            *,
            temperature: float = 0.2,
            max_tokens: int = 450,
            response_format=None,
        ) -> str:
            usr = messages[1]["content"]
            schema_name = (
                response_format["json_schema"]["name"]
                if isinstance(response_format, dict)
                and "json_schema" in response_format
                else ""
            )
            seen_calls.append((schema_name, usr, temperature))

            # Card 0: Farbe|noun|f (must_skip) -> clean skip on all invoked lanes
            if "lemma: Farbe)" in usr:
                if "Lane: grounded" in usr:
                    return json.dumps(
                        {"skip": True, "anchor": "", "anchor_type": "none", "hook": ""}
                    )
                if "Lane: vivid" in usr:
                    return json.dumps(
                        {"skip": True, "anchor": "", "scene_action": "", "hook": ""}
                    )
                return json.dumps(
                    {"skip": True, "anchor": "", "article": "", "hook": ""}
                )

            # Card 1: Wort01|noun|n (must_skip) -> spurious grounded hook triggers must_skip_fp
            if "lemma: Wort01)" in usr:
                if "Lane: grounded" in usr:
                    return json.dumps(
                        {
                            "skip": False,
                            "anchor": "label tag",
                            "anchor_type": "conceptual_bridge",
                            "hook": "A bold label tag spells out Wort01 on the front cover.",
                        }
                    )
                if "Lane: vivid" in usr:
                    return json.dumps(
                        {"skip": True, "anchor": "", "scene_action": "", "hook": ""}
                    )
                return json.dumps(
                    {"skip": True, "anchor": "", "article": "", "hook": ""}
                )

            # Card 2: umgehen|verb|sep (must_generate on grounded+vivid; gender skipped by triage!)
            if "lemma: umgehen)" in usr:
                if "Lane: grounded" in usr:
                    return json.dumps(
                        {
                            "skip": False,
                            "anchor": "workshop tools",
                            "anchor_type": "conceptual_bridge",
                            "hook": "Separable umgehen means handling workshop tools with steady control.",
                        }
                    )
                if "Lane: vivid" in usr:
                    return json.dumps(
                        {
                            "skip": False,
                            "anchor": "juggling chef",
                            "scene_action": "juggles",
                            "hook": "A calm chef juggles hot pans while smoothly dealing with dinner rush.",
                        }
                    )
                raise AssertionError(
                    "Deterministic triage must skip gender lane on verb umgehen"
                )

            raise AssertionError(f"Unexpected prompt: {usr}")

    verifier = _default_eval_verifier(
        task="memory_hooks",
        llm_runner=CanonicalThreeLaneFakeLLM(),
    )
    rows = verifier(resolved)
    assert len(rows) == 3

    # Verify mnemonics.py per-lane schemas & temperatures were exercised
    schema_names = {s for s, _, _ in seen_calls}
    assert schema_names == {
        "memory_hook_grounded",
        "memory_hook_vivid",
        "memory_hook_gender",
    }
    # Deterministic triage skipped gender on verb umgehen (not_noun) while running gender on nouns
    gender_prompts = [usr for s, usr, _ in seen_calls if s == "memory_hook_gender"]
    assert all("lemma: umgehen)" not in p for p in gender_prompts)
    assert any("lemma: Farbe)" in p for p in gender_prompts)
    assert any("lemma: Wort01)" in p for p in gender_prompts)
    # Per-lane canonical temperatures (grounded=0.35, vivid=0.70, gender=0.35)
    temps_by_schema = {s: t for s, _, t in seen_calls}
    assert temps_by_schema["memory_hook_grounded"] == 0.35
    assert temps_by_schema["memory_hook_vivid"] == 0.70
    assert temps_by_schema["memory_hook_gender"] == 0.35

    assert rows[0].passed is True
    assert rows[0].generated is False
    assert rows[1].passed is False
    assert rows[1].generated is True
    assert "must_skip_fp" in rows[1].details
    assert rows[2].passed is True
    assert rows[2].generated is True

    # Explicit non-canonical lane still falls back to execute_local_llm_eval
    legacy_calls: list[str] = []

    class LegacyFakeLLM:
        def chat_json(self, messages, **kwargs) -> str:
            legacy_calls.append(messages[1]["content"])
            return json.dumps({"mnemonic": ""})

    legacy_rows = _default_eval_verifier(
        task="memory_hooks",
        lanes=("mnemonic",),
        llm_runner=LegacyFakeLLM(),
    )(resolved[:1])
    assert len(legacy_calls) == 1
    assert len(legacy_rows) == 1
    assert legacy_rows[0].passed is True


def test_verify_pr_cli_exposes_golden_set_and_eval_smoke_count_options() -> None:
    from click.testing import CliRunner

    from anki_german.cli import main as cli_main

    runner = CliRunner()
    res = runner.invoke(cli_main, ["verify-pr", "--help"])
    assert res.exit_code == 0, res.output
    assert "--golden-set" in res.output
    assert "--eval-smoke-count" in res.output
    assert "--allow-code-changes" in res.output
    assert "eval_engine.py" in res.output


def test_run_verify_pr_golden_set_only_pr_runs_tier0_without_llm(
    tmp_path: Path,
) -> None:
    from anki_german.verify_pr import run_verify_pr

    cards_dir, order_path = _build_mini_deck_for_verify_pr(tmp_path)
    head_sha = "abcdef1234567890abcdef1234567890abcdef12"
    gh, statuses, comment_writes = _make_fake_gh(
        pr_number=62,
        head_sha=head_sha,
        base_sha="0" * 40,
        changed_files=["evals/golden/memory_hooks_v1.yaml"],
    )

    report = run_verify_pr(
        62,
        cards_dir=cards_dir,
        order_path=order_path,
        gh_client=gh,
        git_runner=_make_fake_git(head_sha=head_sha),
        pytest_runner=lambda: (True, "420 passed"),
        eval_verifier=lambda items: (_ for _ in ()).throw(
            AssertionError("Tier 0 Golden Set PR must not run local LLM eval smoke")
        ),
    )
    assert report.passed is True
    assert report.classification.tier == 0
    assert report.classification.run_eval_smoke is False
    assert report.eval_smoke_rows == ()
    assert [s["state"] for s in statuses] == ["pending", "success"]
    assert len(comment_writes) == 1


def test_default_eval_verifier_fails_when_must_generate_cards_return_empty(
    tmp_path: Path,
) -> None:
    """Regression: a broken prompt returning '' on every card (0% recall) must FAIL Tier 2 eval smoke."""
    from anki_german.eval_engine import load_golden_set, resolve_golden_items
    from anki_german.verify_pr import _default_eval_verifier, run_verify_pr

    cards_dir, order_path = _build_mini_deck_for_verify_pr(tmp_path)
    mini_golden = _write_mini_golden_set(tmp_path)
    golden = load_golden_set(mini_golden)
    resolved = resolve_golden_items(golden, cards_dir=cards_dir, order_path=order_path)

    class AlwaysEmptyLLM:
        def chat_json(
            self,
            messages,
            *,
            temperature: float = 0.2,
            max_tokens: int = 450,
            response_format=None,
        ) -> str:
            usr = messages[1]["content"]
            if "Lane: grounded" in usr:
                return json.dumps(
                    {"skip": True, "anchor": "", "anchor_type": "none", "hook": ""}
                )
            if "Lane: vivid" in usr:
                return json.dumps(
                    {"skip": True, "anchor": "", "scene_action": "", "hook": ""}
                )
            if "Lane: gender" in usr:
                return json.dumps(
                    {"skip": True, "anchor": "", "article": "", "hook": ""}
                )
            return json.dumps({"mnemonic": ""})

    verifier = _default_eval_verifier(
        task="memory_hooks",
        llm_runner=AlwaysEmptyLLM(),
    )
    rows = verifier(resolved)
    assert len(rows) == len(resolved)

    must_skip_rows = [r for r in rows if r.expect == "must_skip"]
    must_gen_rows = [r for r in rows if r.expect == "must_generate"]
    optional_rows = [r for r in rows if r.expect == "optional"]
    assert must_skip_rows and must_gen_rows and optional_rows

    assert all(r.passed for r in must_skip_rows)
    assert all(r.passed for r in optional_rows)
    assert all(not r.passed for r in must_gen_rows)
    assert all(r.hard_qa_ok for r in must_gen_rows)
    assert all("missed_must_generate" in r.details for r in must_gen_rows)

    # End-to-end Tier 2 verify-pr must report failure on 0% recall
    head_sha = "deadbeef1234567890abcdef1234567890abcdef"
    gh, statuses, comments = _make_fake_gh(
        pr_number=63,
        head_sha=head_sha,
        base_sha="0" * 40,
        changed_files=["evals/prompts/memory_hooks_v2.txt"],
    )
    report = run_verify_pr(
        63,
        cards_dir=cards_dir,
        order_path=order_path,
        golden_set_path=mini_golden,
        eval_smoke_count=4,
        gh_client=gh,
        git_runner=_make_fake_git(head_sha=head_sha),
        allow_code_changes=True,
        pytest_runner=lambda: (True, "420 passed"),
        eval_verifier=_default_eval_verifier(
            task="memory_hooks",
            llm_runner=AlwaysEmptyLLM(),
        ),
    )
    assert report.passed is False
    assert [s["state"] for s in statuses] == ["pending", "failure"]
    assert "eval smoke cards failed" in statuses[-1]["description"]
    assert "missed_must_generate" in comments[0][2]


def test_verify_pr_rejects_non_positive_eval_smoke_count_cli_and_api(
    tmp_path: Path,
) -> None:
    """Regression: --eval-smoke-count <= 0 or 0 selected eval rows must raise, never silently pass."""
    import pytest
    from click.testing import CliRunner

    from anki_german.cli import main as cli_main
    from anki_german.verify_pr import run_verify_pr

    cards_dir, order_path = _build_mini_deck_for_verify_pr(tmp_path)
    mini_golden = _write_mini_golden_set(tmp_path)

    # 1. Click CLI rejects 0 and negative values before running anything
    runner = CliRunner()
    for bad_count in ("0", "-5"):
        res = runner.invoke(
            cli_main,
            [
                "verify-pr",
                "64",
                "--cards-dir",
                str(cards_dir),
                "--order",
                str(order_path),
                "--golden-set",
                str(mini_golden),
                "--eval-smoke-count",
                bad_count,
            ],
        )
        assert res.exit_code == 2, res.output
        assert "eval-smoke-count" in res.output.lower()

    # 2. Python API rejects eval_smoke_count <= 0
    head_sha = "feedface1234567890abcdef1234567890abcdef"
    gh, statuses, comments = _make_fake_gh(
        pr_number=64,
        head_sha=head_sha,
        base_sha="0" * 40,
        changed_files=["src/anki_german/eval_engine.py"],
    )
    for bad_int in (0, -2):
        with pytest.raises(ValueError, match="eval_smoke_count"):
            run_verify_pr(
                64,
                cards_dir=cards_dir,
                order_path=order_path,
                golden_set_path=mini_golden,
                eval_smoke_count=bad_int,
                gh_client=gh,
                git_runner=_make_fake_git(head_sha=head_sha),
                allow_code_changes=True,
                pytest_runner=lambda: (True, "420 passed"),
            )
    assert statuses == []
    assert comments == []

    # 3. If run_eval_smoke=True yields 0 rows from eval_verifier, run_verify_pr must raise ValueError
    gh_empty, _, _ = _make_fake_gh(
        pr_number=65,
        head_sha=head_sha,
        base_sha="0" * 40,
        changed_files=["src/anki_german/eval_engine.py"],
    )
    with pytest.raises(ValueError, match="0"):
        run_verify_pr(
            65,
            cards_dir=cards_dir,
            order_path=order_path,
            golden_set_path=mini_golden,
            eval_smoke_count=4,
            gh_client=gh_empty,
            git_runner=_make_fake_git(head_sha=head_sha),
            allow_code_changes=True,
            pytest_runner=lambda: (True, "420 passed"),
            eval_verifier=lambda items: [],
        )
