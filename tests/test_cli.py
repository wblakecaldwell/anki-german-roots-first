"""Offline CLI tests for `anki-german inspect-order` and store CLI workflows."""

from __future__ import annotations

from pathlib import Path

from click.testing import CliRunner

from anki_german.cli import main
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
    save_cards,
    save_order,
)


def _write_inspect_fixture(
    tmp_path: Path,
    *,
    violate_lead: bool = False,
    violate_a1: bool = False,
) -> tuple[Path, Path]:
    cards_dir = tmp_path / "deck" / "cards"
    order_path = tmp_path / "deck" / "order.yaml"

    cards: dict[str, Card] = {
        "der|article|": Card(
            canonical_key="der|article|",
            lemma="der",
            pos="article",
            ipa="deːɐ̯",
            definition="the",
            example=CardExample(de="**Der** Tag beginnt.", en="The day begins."),
        ),
        "Natur|noun|f": Card(
            canonical_key="Natur|noun|f",
            lemma="Natur",
            pos="noun",
            ipa="naˈtuːɐ̯",
            morphology={"gender": "f", "article": "die"},
            definition="nature",
            example=CardExample(de="Die **Natur** erwacht.", en="Nature awakens."),
        ),
        "wickeln|verb|insep": Card(
            canonical_key="wickeln|verb|insep",
            lemma="wickeln",
            pos="verb",
            ipa="ˈvɪkl̩n",
            morphology={"separable": False, "auxiliaries": ["haben"]},
            definition="to wrap, to wind",
            example=CardExample(
                de="Sie **wickelt** den Schal um.", en="She wraps the scarf."
            ),
        ),
    }

    nat_deps = [
        "natürlich",
        "Naturschutz",
        "Naturrecht",
        "Naturwissenschaft",
        "Naturkraft",
    ]
    for w in nat_deps:
        pos_tag = "adj" if w == "natürlich" else "noun"
        disamb = "" if pos_tag == "adj" else "f"
        key = f"{w}|{pos_tag}|{disamb}"
        cards[key] = Card(
            canonical_key=key,
            lemma=w,
            pos=pos_tag,
            ipa="na",
            morphology={"gender": "f", "article": "die"} if pos_tag == "noun" else {},
            parts=[
                CardPart(
                    text="Natur", role="promotable", ref="Natur|noun|f", gloss="nature"
                )
            ],
            definition=f"gloss for {w}",
            example=CardExample(de=f"Das ist **{w}**.", en=f"That is {w}."),
        )

    cards["entwickeln|verb|insep"] = Card(
        canonical_key="entwickeln|verb|insep",
        lemma="entwickeln",
        pos="verb",
        ipa="ɛntˈvɪkl̩n",
        parts=[
            CardPart(
                text="wickeln",
                role="promotable",
                ref="wickeln|verb|insep",
                gloss="to wrap",
            )
        ],
        definition="to develop",
        example=CardExample(
            de="Wir **entwickeln** eine Idee.", en="We develop an idea."
        ),
    )

    # Place entries with controllable policy (a1_floor=1, min_lead_time=3)
    entries = [
        OrderEntry(key="der|article|", origin="core", freq_rank=1),
        OrderEntry(key="Natur|noun|f", origin="pulled_forward", freq_rank=694),
        OrderEntry(
            key="wickeln|verb|insep",
            origin="added_root",
            freq_rank=None,
            lemma_rank=7840,
        ),
        OrderEntry(key="natürlich|adj|", origin="core", freq_rank=143),
        OrderEntry(key="Naturschutz|noun|f", origin="core", freq_rank=2100),
        OrderEntry(key="Naturrecht|noun|f", origin="core", freq_rank=2200),
        OrderEntry(key="Naturwissenschaft|noun|f", origin="core", freq_rank=2300),
        OrderEntry(key="Naturkraft|noun|f", origin="core", freq_rank=2400),
        OrderEntry(key="entwickeln|verb|insep", origin="core", freq_rank=679),
    ]
    if not violate_lead:
        # Insert filler core word so Natur (#2) -> natürlich (#5) has lead +3 >= 3
        cards["und|conj|"] = Card(
            canonical_key="und|conj|",
            lemma="und",
            pos="conj",
            ipa="ʊnt",
            definition="and",
            example=CardExample(de="Tag **und** Nacht.", en="Day and night."),
        )
        entries.insert(3, OrderEntry(key="und|conj|", origin="core", freq_rank=3))

    a1_floor = 2 if violate_a1 else 1
    manifest = DeckOrder(
        schema_version=ORDER_SCHEMA_VERSION,
        policy=OrderPolicy(
            a1_floor=a1_floor, min_lead_time=3, max_depth_early=2, max_depth_deck=3
        ),
        summary=OrderSummary(
            total_count=len(entries),
            core_count=sum(
                1 for e in entries if e.origin in {"core", "pulled_forward"}
            ),
            pulled_forward_count=1,
            added_root_count=1,
        ),
        sign_off=OrderSignOff(),
        scheduling_overrides=SchedulingOverrides(),
        order=entries,
    )
    save_cards(cards, cards_dir)
    save_order(manifest, order_path)
    return cards_dir, order_path


def test_cli_inspect_order_with_compounds_pass_and_overflow(tmp_path: Path) -> None:
    cards_dir, order_path = _write_inspect_fixture(tmp_path)
    runner = CliRunner()
    result = runner.invoke(
        main,
        [
            "inspect-order",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--with-compounds",
            "--width",
            "140",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "PASS (0 violations)" in result.output
    assert "die Natur" in result.output
    assert "wickeln" in result.output
    assert "~7,840" in result.output
    assert "+1 more" in result.output
    assert "entwickeln" in result.output


def test_cli_inspect_order_origin_filter(tmp_path: Path) -> None:
    cards_dir, order_path = _write_inspect_fixture(tmp_path)
    runner = CliRunner()
    result = runner.invoke(
        main,
        [
            "inspect-order",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--with-compounds",
            "--origin",
            "added_root",
            "--width",
            "140",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "wickeln" in result.output
    assert "die Natur" not in result.output


def test_cli_inspect_order_highlights_lead_time_and_a1_violations(
    tmp_path: Path,
) -> None:
    cards_dir, order_path = _write_inspect_fixture(
        tmp_path, violate_lead=True, violate_a1=True
    )
    runner = CliRunner()
    result = runner.invoke(
        main,
        [
            "inspect-order",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--with-compounds",
            "--violations-only",
            "--width",
            "140",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "FAIL" in result.output
    assert "✗" in result.output
    assert "die Natur" in result.output
    assert "wickeln" not in result.output


def test_cli_inspect_order_key_lineage_tree_and_missing_key(tmp_path: Path) -> None:
    cards_dir, order_path = _write_inspect_fixture(tmp_path)
    runner = CliRunner()

    ok_res = runner.invoke(
        main,
        [
            "inspect-order",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--key",
            "entwickeln|verb|insep",
            "--width",
            "120",
        ],
    )
    assert ok_res.exit_code == 0, ok_res.output
    assert "Root Lineage View" in ok_res.output
    assert "Prerequisites" in ok_res.output
    assert "wickeln" in ok_res.output

    root_res = runner.invoke(
        main,
        [
            "inspect-order",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--key",
            "Natur|noun|f",
            "--width",
            "120",
        ],
    )
    assert root_res.exit_code == 0, root_res.output
    assert "Dependent Compounds" in root_res.output
    assert "natürlich" in root_res.output

    missing_res = runner.invoke(
        main,
        [
            "inspect-order",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--key",
            "DoesNotExist|noun|m",
        ],
    )
    assert missing_res.exit_code == 1
    assert "not found" in missing_res.output.lower()


def test_cli_inspect_order_default_view_without_with_compounds(tmp_path: Path) -> None:
    cards_dir, order_path = _write_inspect_fixture(tmp_path)
    runner = CliRunner()
    result = runner.invoke(
        main,
        [
            "inspect-order",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--limit",
            "3",
            "--width",
            "120",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "der|article|" in result.output
    assert "Natur|noun|f" in result.output
    assert "wickeln|verb|insep" in result.output


def test_cli_package_apkg_and_verify_release_from_yaml(tmp_path: Path) -> None:
    from anki_german import export_apkg
    from anki_german.store import load_cards, load_order, stamp_order_sign_off

    cards_dir, order_path = _write_inspect_fixture(tmp_path)
    # Stamp sign-off so verify-release passes strictly by default
    manifest = stamp_order_sign_off(
        load_order(order_path),
        signed_off_by="maintainer",
        signed_off_at="2026-12-02T00:00:00Z",
    )
    save_order(manifest, order_path, allow_overwrite=True)

    # Fix wickeln example & present morphology so verify-release passes strictly
    cards = load_cards(cards_dir)
    cards["wickeln|verb|insep"].morphology["present"] = {"er": "wickelt"}
    cards["wickeln|verb|insep"].example = CardExample(
        de="Sie **wickelt** den Schal fest.", en="She wraps the scarf tightly."
    )
    save_cards(cards, cards_dir)

    audio_dir = tmp_path / "audio_cache"
    audio_dir.mkdir()
    for entry in manifest.order:
        card = cards[entry.key]
        for kind in ("word", "sent"):
            fname = export_apkg.resolve_card_audio_filename(card, kind)
            if fname:
                (audio_dir / fname).write_bytes(b"ID3" + (b"\xff\xfb\x90\x00" * 180))

    out_apkg = tmp_path / "out.apkg"
    preview_html = tmp_path / "preview.html"
    clean_repo = tmp_path / "repo"
    clean_repo.mkdir()
    (clean_repo / "README.md").write_text("Clean repo\n", encoding="utf-8")

    runner = CliRunner()
    pkg_res = runner.invoke(
        main,
        [
            "package-apkg",
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--audio-dir",
            str(audio_dir),
            "-o",
            str(out_apkg),
            "--preview-html",
            str(preview_html),
            "--preview-count",
            "5",
        ],
    )
    assert pkg_res.exit_code == 0, pkg_res.output
    assert out_apkg.exists()
    assert preview_html.exists()
    assert "MiB" in pkg_res.output

    ver_res = runner.invoke(
        main,
        [
            "verify-release",
            str(out_apkg),
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--repo-root",
            str(clean_repo),
        ],
    )
    assert ver_res.exit_code == 0, ver_res.output
    assert "RELEASE VERIFICATION PASSED" in ver_res.output

    # Tampering with order.yaml must fail verify-release with exit_code == 1
    manifest.order[-1], manifest.order[-2] = manifest.order[-2], manifest.order[-1]
    save_order(manifest, order_path, allow_overwrite=True)
    bad_res = runner.invoke(
        main,
        [
            "verify-release",
            str(out_apkg),
            "--cards-dir",
            str(cards_dir),
            "--order",
            str(order_path),
            "--repo-root",
            str(clean_repo),
        ],
    )
    assert bad_res.exit_code == 1
    assert "RELEASE VERIFICATION FAILED" in bad_res.output
    assert "order_sha256" in bad_res.output
