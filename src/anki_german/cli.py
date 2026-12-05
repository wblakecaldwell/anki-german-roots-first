"""Clean-room 4-stage CLI for building the CC BY-SA 4.0 German 5,000-word Anki deck."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import click
from rich.console import Console
from rich.table import Table

from anki_german.asr import (
    PRIMARY_ASR_MODEL,
    SECOND_OPINION_ASR_MODEL,
    verify_audio_batch,
)
from anki_german.audio import (
    DEFAULT_QWEN3_AUDIO_DIR,
    DEFAULT_QWEN3_MODEL_ID,
    DEFAULT_QWEN3_REF_TEXT,
    DEFAULT_QWEN3_REF_WAV,
    DEFAULT_QWEN3_TEMPO,
    DEFAULT_QWEN3_VOICE_ID,
    collect_audio_jobs_from_store,
    generate_qwen3_audio_batch,
    verify_reference_voice,
)
from anki_german.compounds import analyze_lexicon, compute_folded_lemma_ranks
from anki_german.enrich import (
    LLMRunner,
    TransportAbortError,
    find_synonym_clusters,
    generate_disambig_hints,
    generate_item_content,
    planned_item_to_card,
)
from anki_german.eval_compare import (
    DEFAULT_AB_SEED,
    compare_eval_runs,
    generate_blind_ab_review,
    promote_eval_run,
    render_blind_ab_reveal,
    render_compare_report,
    render_promote_result,
    reveal_blind_ab_votes,
)
from anki_german.eval_engine import (
    DEFAULT_BASELINES_DIR,
    DEFAULT_EVAL_DIR,
    EvalError,
    build_eval_status,
    parse_lane_option,
    render_eval_run_summary,
    render_eval_status,
    run_eval,
)
from anki_german.eval_judge import (
    DEFAULT_RATING_SAMPLE_SIZE,
    DEFAULT_RATING_SEED,
    assert_not_self_judge,
    calibrate_judge_run,
    check_judge_artifact_calibration,
    generate_rating_sheet,
    import_human_ratings,
    judge_eval_run,
    parse_judge_model_options,
    render_calibration_summary,
    render_human_ratings_summary,
    render_judge_run_summary,
)
from anki_german.export_apkg import package_clean_apkg, render_preview_html
from anki_german.mnemonics import (
    CANONICAL_HOOK_LANES,
    DEFAULT_GENERATOR_BASE_URL,
    DEFAULT_GENERATOR_MODEL,
    DEFAULT_JUDGE_TEMPERATURE,
    DEFAULT_PROGRESS_LEDGER_PATH,
    HOOK_LANES,
    VALID_GENERATION_MODES,
    JudgeKeepThresholds,
    build_triage_preview,
    generate_mnemonics,
    parse_hook_lanes,
    render_generation_summary,
    render_triage_preview,
)
from anki_german.order import (
    PlanBundle,
    build_clean_plan,
    plan_bundle_to_deck_order,
    verify_order_invariants,
)
from anki_german.regenerate import run_regenerate_session
from anki_german.root_order_doc import (
    DEFAULT_ROOT_ORDER_DOC_PATH,
    render_root_order_doc,
)
from anki_german.store import (
    DEFAULT_CARDS_DIR,
    DEFAULT_ORDER_PATH,
    Card,
    FrozenOrderError,
    RefreshGrammarReport,
    StoreError,
    add_missing_cards,
    load_cards,
    load_order,
    refresh_grammar_in_store,
    render_inspect_order,
    save_order,
    upsert_card,
    validate_card,
)
from anki_german.verify import verify_release
from anki_german.verify_pr import (
    DEFAULT_EVAL_GOLDEN_SET,
    DEFAULT_EVAL_SMOKE_COUNT,
    DEFAULT_REPO,
    CheckoutMismatchError,
    UntrustedCodeChangesError,
    run_verify_pr,
)
from anki_german.vocab import build_lexicon
from anki_german.wiktionary import WiktionaryEntry, WiktionaryIndex, build_index

console = Console()

DEFAULT_WIKTIONARY_DB = Path("data/wiktionary_v2.db")
DEFAULT_LEXICON_PATH = Path("data/lexicon_5000.json")
DEFAULT_PLAN_PATH = Path("data/plan_5000.json")
DEFAULT_LEIPZIG_MIXED = Path(
    "data/leipzig/deu_mixed-typical_2011_1M/deu_mixed-typical_2011_1M-words.txt"
)
DEFAULT_LEIPZIG_NEWS = Path("data/leipzig/deu_news_2024_1M/deu_news_2024_1M-words.txt")


@click.group()
def main() -> None:
    """Clean-room CC BY-SA 4.0 German 5,000-word Anki deck builder."""


@main.command("index-wiktionary")
@click.argument(
    "jsonl_gz",
    type=click.Path(exists=True, path_type=Path),
    default=Path("data/kaikki-german.jsonl.gz"),
)
@click.option("--db", type=click.Path(path_type=Path), default=DEFAULT_WIKTIONARY_DB)
def index_wiktionary_cmd(jsonl_gz: Path, db: Path) -> None:
    """Stage 1a: Build extended Wiktionary v2 morphology SQLite index."""
    t0 = time.time()
    ne, nf = build_index(jsonl_gz, db)
    console.print(
        f"[green]Indexed {ne:,} entries and {nf:,} case-sensitive form_of rows into {db} in {time.time() - t0:.1f}s[/green]"
    )


def _select_wiktionary_entry_for_card(
    card: Card, wiki: WiktionaryIndex
) -> WiktionaryEntry | None:
    entries = wiki.lookup_exact(card.lemma, include_inflections=False)
    pos_matches = [e for e in entries if e.pos == card.pos]
    if not pos_matches:
        return None
    parts = card.canonical_key.split("|", 2)
    disamb = parts[2] if len(parts) == 3 else ""
    candidates = (
        [e for e in pos_matches if e.disambiguator == disamb] if disamb else pos_matches
    ) or pos_matches
    candidates.sort(
        key=lambda e: (
            0 if (e.has_clean_bundesdeutsch_sense and not e.is_archaic) else 1,
            0 if not e.is_archaic else 1,
        )
    )
    return candidates[0]


def _collect_wiktionary_grammar_updates(
    cards: Mapping[str, Card], wiki: WiktionaryIndex
) -> dict[str, dict[str, Any]]:
    updates: dict[str, dict[str, Any]] = {}
    for key, card in sorted(cards.items()):
        entry = _select_wiktionary_entry_for_card(card, wiki)
        if entry is None:
            continue
        payload: dict[str, Any] = {}
        if entry.ipa:
            payload["ipa"] = entry.ipa
        if entry.morph:
            payload["morphology"] = dict(entry.morph)
        if payload:
            updates[key] = payload
    return updates


def _run_refresh_grammar(
    wiki: WiktionaryIndex,
    cards_dir: Path,
    *,
    dry_run: bool = False,
) -> RefreshGrammarReport:
    cards = load_cards(cards_dir)
    updates = _collect_wiktionary_grammar_updates(cards, wiki)
    report = refresh_grammar_in_store(cards_dir, updates, dry_run=dry_run)
    mode_tag = " (dry-run)" if dry_run else ""
    console.print(
        f"[green]Grammar refresh{mode_tag}:[/green] "
        f"updated_cards={len(report.updated_cards)}, "
        f"skipped_locked={len(report.skipped_locked)}, "
        f"checked={len(cards)}"
    )
    return report


@main.command("build-plan")
@click.option(
    "--wiktionary-db",
    type=click.Path(exists=True, path_type=Path),
    default=DEFAULT_WIKTIONARY_DB,
)
@click.option(
    "--lexicon-out", type=click.Path(path_type=Path), default=DEFAULT_LEXICON_PATH
)
@click.option("--plan-out", type=click.Path(path_type=Path), default=DEFAULT_PLAN_PATH)
@click.option("--size", type=int, default=5000)
@click.option(
    "--lead-gap",
    type=int,
    default=80,
    help="Target cards of lead time before a dependent compound.",
)
@click.option(
    "--a1-floor",
    type=int,
    default=100,
    help="Protect the first N core A1 words from root pull-forwards.",
)
@click.option(
    "--leipzig-mixed",
    type=click.Path(exists=True, path_type=Path),
    default=DEFAULT_LEIPZIG_MIXED,
)
@click.option(
    "--leipzig-news",
    type=click.Path(exists=True, path_type=Path),
    default=DEFAULT_LEIPZIG_NEWS,
)
@click.option(
    "--order-out",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Optional Deck Order YAML path (e.g. deck/order.yaml); protected by frozen-order guard.",
)
@click.option(
    "--force-update",
    is_flag=True,
    default=False,
    help="Allow overwriting an existing frozen deck/order.yaml.",
)
@click.option(
    "--cards-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=DEFAULT_CARDS_DIR,
    help="Card Source YAML shards directory (used with --refresh-grammar).",
)
@click.option(
    "--refresh-grammar",
    is_flag=True,
    default=False,
    help="Deterministically refresh unlocked Wiktionary IPA & morphology fields in --cards-dir (skips locked_fields, REQ-SRC-08).",
)
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Preview --refresh-grammar changes without modifying YAML shards.",
)
def build_plan_cmd(
    wiktionary_db: Path,
    lexicon_out: Path,
    plan_out: Path,
    size: int,
    lead_gap: int,
    a1_floor: int,
    leipzig_mixed: Path,
    leipzig_news: Path,
    order_out: Path | None,
    force_update: bool,
    cards_dir: Path,
    refresh_grammar: bool,
    dry_run: bool,
) -> None:
    """Stage 1b: Build case-preserving 5,000-word lexicon and freeze cycle-safe plan_5000.json."""
    # REQ-SRC-06: Enforce frozen-order guard BEFORE doing any work if order_out already exists
    if order_out is not None and order_out.exists() and not force_update:
        console.print(
            f"[red]Refusing to overwrite frozen Deck Order at {order_out}. "
            "Pass --force-update to intentionally regenerate.[/red]"
        )
        raise SystemExit(1)

    t0 = time.time()
    leipzig_files = [(leipzig_mixed, 0.65), (leipzig_news, 0.35)]
    with WiktionaryIndex(wiktionary_db) as wiki:
        lexicon = build_lexicon(
            wiki, leipzig_files, target_size=size, output_path=lexicon_out
        )
        lemma_ranks = compute_folded_lemma_ranks(wiki, leipzig_files)
        analyses = analyze_lexicon(lexicon, wiki, lemma_ranks=lemma_ranks)
        bundle = build_clean_plan(
            lexicon,
            analyses,
            wiki,
            lead_gap=lead_gap,
            a1_floor=a1_floor,
            lemma_ranks=lemma_ranks,
            output_path=plan_out,
        )
        ok, viols = verify_order_invariants(bundle)

        if not ok:
            console.print(
                f"[red]Ordering invariants FAILED ({len(viols)} violations)[/red]"
            )
            for v in viols[:10]:
                console.print(f"  - {v}")
            raise SystemExit(1)

        if order_out is not None:
            manifest = plan_bundle_to_deck_order(bundle)
            try:
                save_order(manifest, order_out, allow_overwrite=force_update)
            except FrozenOrderError as exc:
                console.print(f"[red]{exc}[/red]")
                raise SystemExit(1) from None

        if refresh_grammar:
            _run_refresh_grammar(wiki, cards_dir, dry_run=dry_run)

    m = bundle.meta
    console.print(
        f"[green]Frozen {plan_out} in {time.time() - t0:.1f}s:[/green] "
        f"total={m['total_count']} (core={m['core_count']}, pulled_forward={m['pulled_forward_count']}, "
        f"added_missing={m['added_missing_count']}, broken_cycles={m['broken_cycle_count']}, "
        f"depth_capped={m['depth_capped_count']}, violations=0)"
    )


@main.command("refresh-grammar")
@click.option(
    "--wiktionary-db",
    type=click.Path(exists=True, path_type=Path),
    default=DEFAULT_WIKTIONARY_DB,
    help="Path to local Wiktionary v2 SQLite morphology index.",
)
@click.option(
    "--cards-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=DEFAULT_CARDS_DIR,
    help="Path to Card Source YAML shards directory (deck/cards).",
)
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Preview deterministic grammar updates without modifying YAML shards.",
)
def refresh_grammar_cmd(
    wiktionary_db: Path,
    cards_dir: Path,
    dry_run: bool,
) -> None:
    """Deterministically refresh unlocked Wiktionary IPA & morphology fields in Card Source YAML (REQ-SRC-08)."""
    with WiktionaryIndex(wiktionary_db) as wiki:
        _run_refresh_grammar(wiki, cards_dir, dry_run=dry_run)


@main.command("benchmark-models")
@click.option(
    "--plan", type=click.Path(exists=True, path_type=Path), default=DEFAULT_PLAN_PATH
)
@click.option(
    "--wiktionary-db",
    type=click.Path(exists=True, path_type=Path),
    default=DEFAULT_WIKTIONARY_DB,
)
@click.option("--base-url", default="http://127.0.0.1:1234/v1")
@click.option("--models", default="gemma-4-31b-it,qwen3-vl-30b-a3b-instruct-mlx")
@click.option("--count", type=int, default=20)
def benchmark_models_cmd(
    plan: Path,
    wiktionary_db: Path,
    base_url: str,
    models: str,
    count: int,
) -> None:
    """Benchmark candidate local LLMs on diverse words from plan_5000.json."""
    bundle = PlanBundle.load(plan)
    # Pick 20 diverse words across ranks, POS, compounds, separable verbs, weak nouns, contractions
    sample_indices = [
        0,
        4,
        13,
        18,
        40,
        140,
        180,
        326,
        423,
        540,
        690,
        980,
        1400,
        1900,
        2500,
        3100,
        3700,
        4200,
        4700,
        5050,
    ]
    sample = [bundle.items[i] for i in sample_indices if i < len(bundle.items)][:count]
    if not sample:
        raise click.BadParameter("--count must be >= 1 and plan must be non-empty")
    model_list = [m.strip() for m in models.split(",") if m.strip()]

    table = Table(title=f"Model Benchmark ({len(sample)} diverse words)")
    table.add_column("Model")
    table.add_column("Sec/Word", justify="right")
    table.add_column("5k ETA (hrs)", justify="right")
    table.add_column("OK", justify="right")
    table.add_column("ExDE Pass", justify="right")
    table.add_column("Quote Pass", justify="right")

    with WiktionaryIndex(wiktionary_db) as wiki:
        for mdl in model_list:
            console.print(f"\n[bold]Benchmarking {mdl}...[/bold]")
            ok_cnt = 0
            ex_cnt = 0
            q_cnt = 0
            with LLMRunner(base_url=base_url, model=mdl) as runner:
                # Warmup 1 call (not timed) so model load time doesn't skew per-word latency
                _ = generate_item_content(sample[0], runner, wiki)
                t0 = time.time()
                for idx, it in enumerate(sample, start=1):
                    res = generate_item_content(it, runner, wiki)
                    if res.status == "ok":
                        ok_cnt += 1
                    if res.example_ok:
                        ex_cnt += 1
                    if res.quote_verified:
                        q_cnt += 1
                    if idx <= 4:
                        print(
                            f"  [{idx:>2}/{len(sample)}] {it.display_word:<16} | def={res.definition[:35]:<35} | ex={res.example_de[:45]} | ok={res.status} q={res.quote_reason}",
                            flush=True,
                        )
            elapsed = time.time() - t0
            sec_per = elapsed / len(sample)
            eta_hrs = (sec_per * len(bundle.items)) / 3600.0
            table.add_row(
                mdl,
                f"{sec_per:.2f}s",
                f"{eta_hrs:.2f}h",
                f"{ok_cnt}/{len(sample)}",
                f"{ex_cnt}/{len(sample)}",
                f"{q_cnt}/{len(sample)}",
            )

    console.print(table)


@main.command("generate-content")
@click.option(
    "--plan", type=click.Path(exists=True, path_type=Path), default=DEFAULT_PLAN_PATH
)
@click.option(
    "--wiktionary-db",
    type=click.Path(exists=True, path_type=Path),
    default=DEFAULT_WIKTIONARY_DB,
)
@click.option(
    "--cards-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=DEFAULT_CARDS_DIR,
    help="Card Source YAML shards directory (deck/cards).",
)
@click.option("--base-url", default="http://127.0.0.1:1234/v1")
@click.option("--model", default="gemma-4-31b-it")
@click.option(
    "--concurrency",
    type=int,
    default=4,
    help="Parallel LM Studio requests (matches PARALLEL setting).",
)
@click.option(
    "--limit",
    type=int,
    default=0,
    help="If > 0, only process the first N planned items (vertical slice).",
)
@click.option("--skip-disambig", is_flag=True, default=False)
def generate_content_cmd(
    plan: Path,
    wiktionary_db: Path,
    cards_dir: Path,
    base_url: str,
    model: str,
    concurrency: int,
    limit: int,
    skip_disambig: bool,
) -> None:
    """Stage 2: Strictly additive LLM content generation directly into Card Source YAML (deck/cards/*.yaml)."""
    import threading
    from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

    bundle = PlanBundle.load(plan)
    items = bundle.items[:limit] if limit > 0 else bundle.items

    t0 = time.time()
    existing_cards = load_cards(cards_dir)
    skipped_existing = 0
    generated = 0
    ok_cnt = 0
    q_fail_cnt = 0
    inv_cnt = 0

    pending = []
    for item in items:
        if item.canonical_key in existing_cards:
            skipped_existing += 1
        else:
            pending.append(item)

    with LLMRunner(base_url=base_url, model=model) as runner:
        if pending:
            tls = threading.local()
            wikis_opened: list[WiktionaryIndex] = []
            wikis_lock = threading.Lock()

            def get_wiki() -> WiktionaryIndex:
                w = getattr(tls, "wiki", None)
                if w is None:
                    w = WiktionaryIndex(wiktionary_db)
                    tls.wiki = w
                    with wikis_lock:
                        wikis_opened.append(w)
                return w

            def process_one(it):
                return it, generate_item_content(it, runner, get_wiki())

            try:
                workers = max(1, min(concurrency, len(pending)))
                pending_iter = iter(pending)
                in_flight: set = set()
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    for _ in range(workers):
                        nxt = next(pending_iter, None)
                        if nxt is not None:
                            in_flight.add(pool.submit(process_one, nxt))

                    while in_flight:
                        done_futs, in_flight = wait(
                            in_flight, return_when=FIRST_COMPLETED
                        )
                        for fut in done_futs:
                            it, res = fut.result()
                            generated += 1
                            if res.status == "ok":
                                ok_cnt += 1
                                card = planned_item_to_card(it, res)
                                errs = validate_card(card)
                                if not errs:
                                    added, _ = add_missing_cards([card], cards_dir)
                                    if added:
                                        existing_cards[card.canonical_key] = card
                                else:
                                    inv_cnt += 1
                                    ok_cnt -= 1
                            elif res.status == "quote_fail":
                                q_fail_cnt += 1
                            else:
                                inv_cnt += 1

                            done_total = skipped_existing + generated
                            if (
                                generated <= 5
                                or generated % 25 == 0
                                or done_total == len(items)
                            ):
                                elapsed = time.time() - t0
                                rate = generated / elapsed if elapsed > 0 else 0
                                rem = len(pending) - generated
                                eta_m = (rem / rate / 60.0) if rate > 0 else 0.0
                                print(
                                    f"[{done_total:>4}/{len(items)}] {it.display_word:<20} status={res.status:<10} "
                                    f"ex={res.example_reason:<24} q={res.quote_reason:<16} gen={generated} ETA={eta_m:.1f}m",
                                    flush=True,
                                )

                            nxt = next(pending_iter, None)
                            if nxt is not None:
                                in_flight.add(pool.submit(process_one, nxt))
            except TransportAbortError as exc:
                console.print(f"[red]Clean abort (Card Source unpoisoned): {exc}[/red]")
                raise SystemExit(2) from None
            finally:
                for w in wikis_opened:
                    w.close()

        if not skip_disambig:
            all_cards = load_cards(cards_dir)
            clusters = find_synonym_clusters(items, all_cards)
            existing_hints = {
                k: c.disambig_hint for k, c in all_cards.items() if c.disambig_hint
            }
            print(
                f"\nRunning synonym-collision pass over {len(clusters)} same-POS clusters...",
                flush=True,
            )
            hints = generate_disambig_hints(
                items,
                all_cards,
                existing_hints=existing_hints,
                runner=runner,
                use_llm=True,
                concurrency=concurrency,
            )
            hints_written = 0
            for ckey, hint in hints.items():
                card = all_cards.get(ckey)
                if card is None or card.disambig_hint:
                    continue
                card.disambig_hint = hint
                upsert_card(card, cards_dir, allow_overwrite=True)
                hints_written += 1
            print(
                f"Disambiguated {len(hints)} entries ({hints_written} newly written) across {len(clusters)} synonym clusters.",
                flush=True,
            )

    elapsed = time.time() - t0
    console.print(
        f"[green]Content stage complete in {elapsed / 60:.1f}m:[/green] "
        f"total={len(items)}, generated={generated}, skipped_existing={skipped_existing}, "
        f"ok={ok_cnt}, quote_fail={q_fail_cnt}, invalid={inv_cnt}"
    )


@main.command("generate-audio")
@click.option(
    "--cards-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=DEFAULT_CARDS_DIR,
    help="Path to Card Source YAML shards directory (deck/cards).",
)
@click.option(
    "--order",
    "order_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=DEFAULT_ORDER_PATH,
    help="Path to Deck Order manifest (deck/order.yaml).",
)
@click.option(
    "--audio-dir",
    type=click.Path(path_type=Path),
    default=DEFAULT_QWEN3_AUDIO_DIR,
    help="Output directory for Qwen3-TTS MP3 cache.",
)
@click.option(
    "--ref-audio",
    type=click.Path(path_type=Path),
    default=DEFAULT_QWEN3_REF_WAV,
    help="Reference WAV for Qwen3-TTS (SHA-256 verified on load).",
)
@click.option(
    "--ref-text",
    type=click.Path(path_type=Path),
    default=DEFAULT_QWEN3_REF_TEXT,
    help="Reference transcript for Qwen3-TTS.",
)
@click.option(
    "--voice-id",
    default=DEFAULT_QWEN3_VOICE_ID,
    help="Voice hash namespace for Qwen3-TTS.",
)
@click.option(
    "--qwen3-model",
    default=DEFAULT_QWEN3_MODEL_ID,
    help="HuggingFace MLX model ID for Qwen3-TTS.",
)
@click.option(
    "--tempo",
    type=float,
    default=DEFAULT_QWEN3_TEMPO,
    help="Pitch-preserving ffmpeg atempo for Qwen3-TTS.",
)
@click.option(
    "--prune-orphans",
    is_flag=True,
    default=False,
    help="Delete unreferenced orphan .mp3 files in --audio-dir before synthesis.",
)
@click.option("--limit", type=int, default=0)
def generate_audio_cmd(
    cards_dir: Path,
    order_path: Path,
    audio_dir: Path,
    ref_audio: Path,
    ref_text: Path,
    voice_id: str,
    qwen3_model: str,
    tempo: float,
    prune_orphans: bool,
    limit: int,
) -> None:
    """Stage 3: Synthesize German MP3 audio from Card Source YAML via Qwen3-TTS (Apache 2.0 MLX)."""
    ref_sha256, _ = verify_reference_voice(ref_audio, ref_text)
    jobs = collect_audio_jobs_from_store(
        cards_dir=cards_dir,
        order_path=order_path,
        voice_id=voice_id,
        model_id=qwen3_model,
        tempo=tempo,
        ref_audio_sha256=ref_sha256,
        limit=limit,
    )

    t0 = time.time()

    def on_prog(done: int, total: int, st: dict) -> None:
        if st["generated"] <= 5 or done % 25 == 0 or done == total:
            elapsed = time.time() - t0
            rate = (
                st["generated"] / elapsed if elapsed > 0 and st["generated"] > 0 else 0
            )
            rem = total - done
            eta_s = rem / rate if rate > 0 else 0
            print(
                f"  [audio/qwen3 {done:>5}/{total}] gen={st['generated']} skip={st['skipped']} "
                f"retry={st['retried_clips']} flag={st['flagged_clips']} "
                f"size={st['total_bytes'] / (1024 * 1024):.1f}MB ETA={eta_s:.0f}s",
                flush=True,
            )

    stats = generate_qwen3_audio_batch(
        jobs,
        ref_wav=ref_audio,
        ref_text_path=ref_text,
        audio_dir=audio_dir,
        voice_id=voice_id,
        model_id=qwen3_model,
        tempo=tempo,
        prune_orphans=prune_orphans,
        on_progress=on_prog,
    )

    mb = stats["total_bytes"] / (1024 * 1024)
    console.print(
        f"[green]Audio stage (qwen3) complete in {time.time() - t0:.1f}s:[/green] "
        f"unique={stats['total_unique']}, generated={stats['generated']}, skipped={stats['skipped']}, "
        f"retried={stats['retried_clips']}, flagged={stats['flagged_clips']}, "
        f"quarantined={stats.get('quarantined', 0)}, pruned={stats.get('pruned_orphans', 0)}, "
        f"gain={stats['gain_db']:+.1f}dB, total_size={mb:.1f}MB, errors={len(stats['errors'])}"
    )
    if (
        stats["errors"]
        or stats.get("flagged_clips", 0) > 0
        or stats.get("quarantined", 0) > 0
    ):
        for err in stats["errors"][:10]:
            console.print(f"  [red]{err}[/red]")
        raise SystemExit(1)


@main.command("verify-audio")
@click.option(
    "--cards-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=DEFAULT_CARDS_DIR,
    help="Path to Card Source YAML shards directory (deck/cards).",
)
@click.option(
    "--order",
    "order_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=DEFAULT_ORDER_PATH,
    help="Path to Deck Order manifest (deck/order.yaml).",
)
@click.option(
    "--audio-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=DEFAULT_QWEN3_AUDIO_DIR,
    help="Directory containing synthesized Qwen3-TTS MP3 clips.",
)
@click.option(
    "--ref-audio",
    type=click.Path(path_type=Path),
    default=DEFAULT_QWEN3_REF_WAV,
    help="Reference WAV used for 6-dimension REQ-AUDI-07 filename hashing.",
)
@click.option(
    "--ref-text",
    type=click.Path(path_type=Path),
    default=DEFAULT_QWEN3_REF_TEXT,
    help="Reference transcript for Qwen3-TTS.",
)
@click.option("--voice-id", default=DEFAULT_QWEN3_VOICE_ID)
@click.option("--qwen3-model", default=DEFAULT_QWEN3_MODEL_ID)
@click.option("--tempo", type=float, default=DEFAULT_QWEN3_TEMPO)
@click.option(
    "--primary-model",
    default=PRIMARY_ASR_MODEL,
    help="Primary local MLX German ASR model ID.",
)
@click.option(
    "--secondary-model",
    default=SECOND_OPINION_ASR_MODEL,
    help="Second-opinion local MLX German ASR model ID.",
)
@click.option(
    "--cache-dir",
    type=click.Path(path_type=Path),
    default=Path("data/eval/asr"),
    help="Directory for resumable local ASR JSONL caches.",
)
@click.option(
    "--json-out",
    type=click.Path(path_type=Path),
    default=None,
    help="Optional JSON report output path.",
)
@click.option("--limit", type=int, default=0)
def verify_audio_cmd(
    cards_dir: Path,
    order_path: Path,
    audio_dir: Path,
    ref_audio: Path,
    ref_text: Path,
    voice_id: str,
    qwen3_model: str,
    tempo: float,
    primary_model: str,
    secondary_model: str,
    cache_dir: Path,
    json_out: Path | None,
    limit: int,
) -> None:
    """Verify Qwen3-TTS MP3s via acoustic checks and 100% local MLX German ASR."""
    ref_sha256, _ = verify_reference_voice(ref_audio, ref_text)
    jobs = collect_audio_jobs_from_store(
        cards_dir=cards_dir,
        order_path=order_path,
        voice_id=voice_id,
        model_id=qwen3_model,
        tempo=tempo,
        ref_audio_sha256=ref_sha256,
        limit=limit,
    )

    t0 = time.time()
    report = verify_audio_batch(
        jobs,
        audio_dir,
        primary_model=primary_model,
        secondary_model=secondary_model,
        cache_dir=cache_dir,
    )
    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(
            json.dumps(report.to_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    console.print(
        f"Audio ASR verification in {time.time() - t0:.1f}s: "
        f"total={report.total_clips}, passed={report.passed_clips}, failed={report.failed_clips}, "
        f"second_opinion={report.second_opinion_count}, missing={len(report.missing_files)}, "
        f"acoustic_fails={len(report.acoustic_failures)}"
    )
    console.print(f"Categories: {report.category_counts}")
    if not report.passed:
        console.print("[red]AUDIO VERIFICATION FAILED:[/red]")
        for col in report.dual_sep_collisions[:10]:
            console.print(f"  - [red]{col}[/red]")
        for fail in report.failed_results()[:20]:
            console.print(
                f"  - {fail.filename} ({fail.canonical_key}) [{fail.category}]: "
                f"exp={fail.tts_text!r} t1={fail.primary_transcript!r} v3={fail.secondary_transcript!r}"
            )
        raise SystemExit(1)
    console.print("[green]AUDIO VERIFICATION PASSED (0 failures)[/green]")


@main.command("package-apkg")
@click.option(
    "--cards-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=DEFAULT_CARDS_DIR,
    help="Path to Card Source YAML shards directory (deck/cards).",
)
@click.option(
    "--order",
    "order_path",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=DEFAULT_ORDER_PATH,
    help="Path to Deck Order manifest (deck/order.yaml).",
)
@click.option(
    "--audio-dir", type=click.Path(path_type=Path), default=DEFAULT_QWEN3_AUDIO_DIR
)
@click.option(
    "--voice-id",
    default=DEFAULT_QWEN3_VOICE_ID,
    help="Voice hash namespace (default: 'qwen3_ref_b1_teacher_080x').",
)
@click.option(
    "-o",
    "--output",
    type=click.Path(path_type=Path),
    default=Path("data/german-5000-roots-first.apkg"),
)
@click.option("--deck-name", default="German 5000: Roots First")
@click.option("--limit", type=int, default=0)
@click.option(
    "--require-sign-off",
    is_flag=True,
    default=False,
    help="Require valid sign_off.order_sha256 on deck/order.yaml before packaging.",
)
@click.option(
    "--no-require-audio",
    is_flag=True,
    default=False,
    help="Allow packaging without bundled MP3 files (for offline layout checks).",
)
@click.option("--preview-html", type=click.Path(path_type=Path), default=None)
@click.option("--preview-count", type=int, default=50)
def package_apkg_cmd(
    cards_dir: Path,
    order_path: Path,
    audio_dir: Path,
    voice_id: str,
    output: Path,
    deck_name: str,
    limit: int,
    require_sign_off: bool,
    no_require_audio: bool,
    preview_html: Path | None,
    preview_count: int,
) -> None:
    """Stage 4a: Package verified Card Source YAML + bundled German audio into a standalone .apkg."""
    resolved_voice_id = (voice_id or "").strip() or DEFAULT_QWEN3_VOICE_ID
    t0 = time.time()
    stats = package_clean_apkg(
        cards_dir,
        order_path,
        output,
        deck_name=deck_name,
        audio_dir=audio_dir,
        voice_id=resolved_voice_id,
        require_audio=not no_require_audio,
        require_sign_off=require_sign_off,
        limit=limit,
    )
    console.print(
        f"[green]Packaged {output} in {time.time() - t0:.1f}s:[/green] "
        f"notes={stats['notes']}, recog={stats['recog_cards']}, prod={stats['prod_cards']}, "
        f"media={stats['media_files']}, size={stats['apkg_mib']} MiB, "
        f"stories={stats['stories_included']}"
    )

    if preview_html is not None:
        render_preview_html(
            cards_dir,
            order_path,
            preview_html,
            title=f"{deck_name} — Spot Check",
            audio_dir=audio_dir,
            voice_id=resolved_voice_id,
            limit=preview_count,
        )
        console.print(
            f"[green]Rendered stratified preview cards to {preview_html}[/green]"
        )


@main.command("verify-release")
@click.argument("apkg", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--cards-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=DEFAULT_CARDS_DIR,
    help="Path to Card Source YAML shards directory (deck/cards).",
)
@click.option(
    "--order",
    "order_path",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=DEFAULT_ORDER_PATH,
    help="Path to Deck Order manifest (deck/order.yaml).",
)
@click.option(
    "--wiktionary-db",
    type=click.Path(exists=True, path_type=Path),
    default=None,
    help="Optional local wiktionary_v2.db for additional form_of and quote verification.",
)
@click.option(
    "--repo-root", type=click.Path(exists=True, path_type=Path), default=Path(".")
)
@click.option(
    "--forbidden-pattern",
    multiple=True,
    help="Optional pattern(s) that must not appear in tracked repo files.",
)
@click.option(
    "--allow-unsigned",
    is_flag=True,
    default=False,
    help="Allow verifying an unsigned deck/order.yaml (release builds must be signed).",
)
@click.option(
    "--no-require-audio",
    is_flag=True,
    default=False,
    help="Skip bundled audio presence requirement.",
)
def verify_release_cmd(
    apkg: Path,
    cards_dir: Path,
    order_path: Path,
    wiktionary_db: Path | None,
    repo_root: Path,
    forbidden_pattern: tuple[str, ...],
    allow_unsigned: bool,
    no_require_audio: bool,
) -> None:
    """Stage 4b: Verify all release invariants on a built .apkg with 0.0% slack."""
    report = verify_release(
        apkg,
        cards_dir=cards_dir,
        order_path=order_path,
        wiktionary_db=wiktionary_db,
        repo_root=repo_root,
        forbidden_patterns=forbidden_pattern,
        require_audio=not no_require_audio,
        require_sign_off=not allow_unsigned,
    )
    console.print(json.dumps(report.stats, indent=2))
    if report.warnings:
        for w in report.warnings:
            console.print(f"[yellow]WARN: {w}[/yellow]")
    if not report.passed:
        console.print("[red]RELEASE VERIFICATION FAILED:[/red]")
        for f in report.failures:
            console.print(f"  - {f}")
        raise SystemExit(1)
    console.print("[green]RELEASE VERIFICATION PASSED (0 failures)[/green]")


@main.command("inspect-order")
@click.option(
    "--cards-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=DEFAULT_CARDS_DIR,
    help="Path to Card Source shards directory (deck/cards).",
)
@click.option(
    "--order",
    "order_path",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=DEFAULT_ORDER_PATH,
    help="Path to Deck Order manifest (deck/order.yaml).",
)
@click.option(
    "--with-compounds",
    is_flag=True,
    default=False,
    help="Render denormalized root table with dependent compounds, positions, and Lead Time.",
)
@click.option(
    "--origin",
    type=click.Choice(["all", "core", "pulled_forward", "added_root"]),
    default="all",
    help="Filter displayed entries by Deck Order origin.",
)
@click.option(
    "--key",
    default=None,
    help="Inspect a single canonical_key in Root Lineage Tree view.",
)
@click.option(
    "--violations-only",
    is_flag=True,
    default=False,
    help="Show only rows with A1 Floor or Lead Time violations.",
)
@click.option("--limit", type=int, default=0, help="Limit displayed rows (0 = all).")
@click.option(
    "--width", type=int, default=None, help="Optional Rich console width override."
)
def inspect_order_cmd(
    cards_dir: Path,
    order_path: Path,
    with_compounds: bool,
    origin: str,
    key: str | None,
    violations_only: bool,
    limit: int,
    width: int | None,
) -> None:
    """Inspect Deck Order (`deck/order.yaml`) with roots, dependent compounds, and Lead Time."""
    out_console = Console(width=width) if width is not None else console
    manifest = load_order(order_path)
    cards = load_cards(cards_dir)
    try:
        render_inspect_order(
            out_console,
            manifest,
            cards,
            with_compounds=with_compounds,
            origin=origin,
            key=key,
            violations_only=violations_only,
            limit=limit,
            order_label=str(order_path),
        )
    except KeyError:
        out_console.print(
            f"[red]Key not found in Deck Order ({order_path}): {key}[/red]"
        )
        raise SystemExit(1) from None


@main.command("generate-root-order-doc")
@click.option(
    "--cards-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=DEFAULT_CARDS_DIR,
    help="Path to Card Source YAML shards directory (deck/cards).",
)
@click.option(
    "--order",
    "order_path",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=DEFAULT_ORDER_PATH,
    help="Path to Deck Order manifest (deck/order.yaml).",
)
@click.option(
    "--output",
    "-o",
    "output_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=DEFAULT_ROOT_ORDER_DOC_PATH,
    help="Destination path for generated learner Root Order Markdown (default: docs/ROOT_ORDER.md).",
)
@click.option(
    "--check",
    is_flag=True,
    default=False,
    help="Verify --output matches generated Markdown byte-for-byte without modifying it.",
)
def generate_root_order_doc_cmd(
    cards_dir: Path,
    order_path: Path,
    output_path: Path,
    check: bool,
) -> None:
    """Deterministically generate (or --check) learner Root Order reference doc (docs/ROOT_ORDER.md)."""
    manifest = load_order(order_path)
    cards = load_cards(cards_dir)
    rendered_bytes = render_root_order_doc(manifest, cards).encode("utf-8")

    if check:
        if not output_path.is_file():
            console.print(
                f"[red]Root Order doc is missing: {output_path}. "
                "Run `anki-german generate-root-order-doc` to generate it.[/red]"
            )
            raise SystemExit(1)
        existing_bytes = output_path.read_bytes()
        if existing_bytes != rendered_bytes:
            console.print(
                f"[red]Root Order doc is out of date: {output_path}. "
                "Run `anki-german generate-root-order-doc` to regenerate it.[/red]"
            )
            raise SystemExit(1)
        console.print(f"[green]Root Order doc is up to date: {output_path}[/green]")
        return

    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_suffix(output_path.suffix + ".tmp")
    tmp_path.write_bytes(rendered_bytes)
    tmp_path.replace(output_path)
    console.print(
        f"[green]Generated Root Order doc:[/green] {output_path} ({len(rendered_bytes):,} bytes)"
    )


@main.command("regenerate")
@click.argument("canonical_key")
@click.option(
    "--cards-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=DEFAULT_CARDS_DIR,
    help="Card Source YAML shards directory (deck/cards).",
)
@click.option(
    "--order",
    "order_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=DEFAULT_ORDER_PATH,
    help="Optional Deck Order manifest (deck/order.yaml) for position & CEFR cap display.",
)
@click.option(
    "--wiktionary-db",
    type=click.Path(dir_okay=False, path_type=Path),
    default=DEFAULT_WIKTIONARY_DB,
    help="Optional local Wiktionary SQLite index for etymology/form QA.",
)
@click.option("--base-url", default="http://127.0.0.1:1234/v1")
@click.option("--model", default="gemma-4-31b-it")
@click.option(
    "--layout",
    type=click.Choice(["auto", "grid-2x2", "top-banner"]),
    default="auto",
    help="Candidate comparison layout (`auto` selects grid-2x2 >= 110 cols, else top-banner).",
)
@click.option(
    "--width", type=int, default=None, help="Optional Rich console width override."
)
def regenerate_cmd(
    canonical_key: str,
    cards_dir: Path,
    order_path: Path,
    wiktionary_db: Path,
    base_url: str,
    model: str,
    layout: str,
    width: int | None,
) -> None:
    """Interactively regenerate one Card Source entry with side-by-side Rich comparison & mandatory diff approval."""
    out_console = Console(width=width) if width is not None else console
    cards = load_cards(cards_dir)
    card = cards.get(canonical_key)
    if card is None:
        out_console.print(
            f"[red]Canonical key not found in Card Source ({cards_dir}): {canonical_key}[/red]"
        )
        raise SystemExit(1)

    manifest = load_order(order_path) if order_path.exists() else None
    wiki = WiktionaryIndex(wiktionary_db) if wiktionary_db.exists() else None
    try:
        with LLMRunner(base_url=base_url, model=model) as runner:
            run_regenerate_session(
                card,
                cards_dir=cards_dir,
                console=out_console,
                runner=runner,
                order=manifest,
                wiki=wiki,
                layout=layout,
                model=model,
            )
    except TransportAbortError as exc:
        out_console.print(f"[red]LLM transport error: {exc}[/red]")
        raise SystemExit(2) from None
    finally:
        if wiki is not None:
            wiki.close()


@main.command("verify-pr")
@click.argument("pr_number", type=int)
@click.option(
    "--repo",
    default=DEFAULT_REPO,
    help="GitHub owner/repo slug (default: wblakecaldwell/anki-german-roots-first).",
)
@click.option(
    "--cards-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=DEFAULT_CARDS_DIR,
    help="Path to Card Source YAML shards directory (deck/cards).",
)
@click.option(
    "--order",
    "order_path",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=DEFAULT_ORDER_PATH,
    help="Path to Deck Order manifest (deck/order.yaml).",
)
@click.option(
    "--audio-dir",
    type=click.Path(path_type=Path),
    default=DEFAULT_QWEN3_AUDIO_DIR,
    help="Directory for Qwen3-TTS MP3 cache.",
)
@click.option(
    "--ref-audio",
    type=click.Path(path_type=Path),
    default=DEFAULT_QWEN3_REF_WAV,
    help="Reference WAV for Qwen3-TTS.",
)
@click.option(
    "--ref-text",
    type=click.Path(path_type=Path),
    default=DEFAULT_QWEN3_REF_TEXT,
    help="Reference transcript for Qwen3-TTS.",
)
@click.option("--voice-id", default=DEFAULT_QWEN3_VOICE_ID)
@click.option("--qwen3-model", default=DEFAULT_QWEN3_MODEL_ID)
@click.option("--tempo", type=float, default=DEFAULT_QWEN3_TEMPO)
@click.option("--llm-base-url", default="http://127.0.0.1:1234/v1")
@click.option("--llm-model", default="gemma-4-31b-it")
@click.option(
    "--golden-set",
    "golden_set_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=DEFAULT_EVAL_GOLDEN_SET,
    help="Path to Golden Set YAML used for Tier 2 LLM prompt/generator eval smoke.",
)
@click.option(
    "--eval-smoke-count",
    type=click.IntRange(min=1),
    default=DEFAULT_EVAL_SMOKE_COUNT,
    help="Stratified Golden Set cards to run for Tier 2 eval smoke (default: 12; must be >= 1).",
)
@click.option(
    "--allow-code-changes",
    is_flag=True,
    default=False,
    help=(
        "Explicitly allow executing Tier 2 pipeline code edits "
        "(audio.py, asr.py, enrich.py, regenerate.py, eval_engine.py, eval_judge.py, "
        "mnemonics.py, assets/voices/*, evals/prompts/*)."
    ),
)
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Run classification and checks locally, printing comment & status payload without calling GitHub write APIs.",
)
@click.option(
    "--require-sign-off",
    is_flag=True,
    default=False,
    help="Require valid sign_off.order_sha256 on deck/order.yaml during deck validation.",
)
@click.option(
    "--width", type=int, default=None, help="Optional Rich console width override."
)
def verify_pr_cmd(
    pr_number: int,
    repo: str,
    cards_dir: Path,
    order_path: Path,
    audio_dir: Path,
    ref_audio: Path,
    ref_text: Path,
    voice_id: str,
    qwen3_model: str,
    tempo: float,
    llm_base_url: str,
    llm_model: str,
    golden_set_path: Path,
    eval_smoke_count: int,
    allow_code_changes: bool,
    dry_run: bool,
    require_sign_off: bool,
    width: int | None,
) -> None:
    """Verify a GitHub PR locally (Tier 0/1/2), post sticky findings comment, and set `local-hardware-verify` status."""
    out_console = Console(width=width) if width is not None else console
    try:
        report = run_verify_pr(
            pr_number,
            repo=repo,
            cards_dir=cards_dir,
            order_path=order_path,
            audio_dir=audio_dir,
            ref_wav=ref_audio,
            ref_text=ref_text,
            voice_id=voice_id,
            qwen3_model=qwen3_model,
            tempo=tempo,
            llm_base_url=llm_base_url,
            llm_model=llm_model,
            golden_set_path=golden_set_path,
            eval_smoke_count=eval_smoke_count,
            allow_code_changes=allow_code_changes,
            dry_run=dry_run,
            require_sign_off=require_sign_off,
            console=out_console,
        )
    except UntrustedCodeChangesError as exc:
        out_console.print(f"[red]{exc}[/red]")
        raise SystemExit(2) from None
    except CheckoutMismatchError as exc:
        out_console.print(f"[red]{exc}[/red]")
        raise SystemExit(1) from None
    except (RuntimeError, EvalError, ValueError) as exc:
        out_console.print(f"[red]verify-pr error: {exc}[/red]")
        raise SystemExit(1) from None

    if not report.passed:
        raise SystemExit(1)


@main.group("eval")
def eval_group() -> None:
    """100% local evaluation engine for Stage 2 prompts, parameters, and local models (ADR-0003)."""


@eval_group.command("run")
@click.option(
    "--golden-set",
    "golden_set_path",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    required=True,
    help="Path to versioned Golden Set YAML (e.g. evals/golden/memory_hooks_v1.yaml).",
)
@click.option(
    "--task",
    default=None,
    help="Optional task name override (defaults to Golden Set's 'task').",
)
@click.option(
    "--lane",
    "lanes",
    multiple=True,
    default=("mnemonic",),
    help="Output lane(s) to evaluate (repeatable; supports '<lane>=<card_field>' mapping).",
)
@click.option(
    "--source",
    "source_mode",
    type=click.Choice(["local-llm", "card-source"]),
    default="local-llm",
    help="Evaluate a live local OpenAI-compatible model ('local-llm') or zero-LLM Card Source fields ('card-source').",
)
@click.option(
    "--cards-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=DEFAULT_CARDS_DIR,
    help="Path to Card Source YAML shards directory (deck/cards).",
)
@click.option(
    "--order",
    "order_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=DEFAULT_ORDER_PATH,
    help="Optional Deck Order manifest (deck/order.yaml).",
)
@click.option(
    "--wiktionary-db",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Optional local Wiktionary v2 SQLite index for etymology context.",
)
@click.option(
    "--eval-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=DEFAULT_EVAL_DIR,
    help="Root directory for immutable eval runs (default: data/eval).",
)
@click.option(
    "--run-id",
    default=None,
    help="Optional explicit run ID (immutable; refuses to overwrite if already present).",
)
@click.option("--base-url", default="http://127.0.0.1:1234/v1")
@click.option("--model", default="gemma-4-31b-it")
@click.option(
    "--temperature",
    type=float,
    default=None,
    help="Optional global temperature override (defaults to 0.2, or 0.35/0.70/0.35 per canonical Memory Hook lane).",
)
@click.option(
    "--temp-grounded",
    type=float,
    default=None,
    help="Optional temperature override for the grounded lane (default: 0.35).",
)
@click.option(
    "--temp-vivid",
    type=float,
    default=None,
    help="Optional temperature override for the vivid lane (default: 0.70).",
)
@click.option(
    "--temp-gender",
    type=float,
    default=None,
    help="Optional temperature override for the gender lane (default: 0.35).",
)
@click.option(
    "--prompt-version",
    default=None,
    help="Explicit prompt version string recorded in manifest.json.",
)
@click.option(
    "--prompt-file",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Optional text file containing a custom system prompt.",
)
@click.option("--max-attempts", type=int, default=3)
@click.option(
    "--judge",
    "run_judge",
    is_flag=True,
    default=False,
    help="Shortcut: immediately score non-empty outputs with a Cross-Model Judge or Judge Panel after saving the run.",
)
@click.option(
    "--judge-model",
    default=None,
    help="Single local Cross-Model Judge ID (used with --judge).",
)
@click.option(
    "--judge-models",
    default=None,
    help="Comma-separated 2+ local judge model IDs for a Judge Panel (used with --judge).",
)
@click.option(
    "--judge-base-url",
    default=None,
    help="Optional OpenAI-compatible base URL for judge calls (defaults to --base-url).",
)
@click.option(
    "--judge-temperature",
    type=float,
    default=0.0,
    help="Temperature for Layer 2 judge scoring (default: 0.0).",
)
@click.option(
    "--judge-prompt-version",
    default=None,
    help="Optional explicit judge prompt version string.",
)
@click.option(
    "--judge-prompt-file",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Optional custom judge system prompt text file.",
)
@click.option(
    "--allow-self-judge",
    is_flag=True,
    default=False,
    help="Explicitly allow judging a run with the same model that generated it.",
)
@click.option(
    "--width", type=int, default=None, help="Optional Rich console width override."
)
def eval_run_cmd(
    golden_set_path: Path,
    task: str | None,
    lanes: tuple[str, ...],
    source_mode: str,
    cards_dir: Path,
    order_path: Path,
    wiktionary_db: Path | None,
    eval_dir: Path,
    run_id: str | None,
    base_url: str,
    model: str,
    temperature: float | None,
    temp_grounded: float | None,
    temp_vivid: float | None,
    temp_gender: float | None,
    prompt_version: str | None,
    prompt_file: Path | None,
    max_attempts: int,
    run_judge: bool,
    judge_model: str | None,
    judge_models: str | None,
    judge_base_url: str | None,
    judge_temperature: float,
    judge_prompt_version: str | None,
    judge_prompt_file: Path | None,
    allow_self_judge: bool,
    width: int | None,
) -> None:
    """Run a task- and lane-agnostic local evaluation and write an immutable run folder + Layer 1 scores."""
    out_console = Console(width=width) if width is not None else console
    norm_source = "card_source" if source_mode == "card-source" else "local_llm"
    resolved_order = order_path if order_path.exists() else None
    custom_prompt = (
        prompt_file.read_text(encoding="utf-8") if prompt_file is not None else None
    )
    custom_judge_prompt = (
        judge_prompt_file.read_text(encoding="utf-8")
        if judge_prompt_file is not None
        else None
    )
    lane_temps: dict[str, float] = {}
    if temp_grounded is not None:
        lane_temps["grounded"] = temp_grounded
    if temp_vivid is not None:
        lane_temps["vivid"] = temp_vivid
    if temp_gender is not None:
        lane_temps["gender"] = temp_gender
    try:
        parsed_judge_models: tuple[str, ...] | None = None
        if run_judge:
            parsed_judge_models = parse_judge_model_options(judge_model, judge_models)
            if norm_source == "local_llm":
                assert_not_self_judge(
                    parsed_judge_models,
                    model,
                    allow_self_judge=allow_self_judge,
                )

        lane_specs = tuple(parse_lane_option(raw) for raw in lanes)
        result = run_eval(
            golden_set_path=golden_set_path,
            task=task,
            lanes=lane_specs,
            source_mode=norm_source,
            cards_dir=cards_dir,
            order_path=resolved_order,
            wiktionary_db=wiktionary_db,
            eval_dir=eval_dir,
            run_id=run_id,
            model=model,
            base_url=base_url,
            temperature=temperature,
            lane_temperatures=lane_temps or None,
            max_attempts=max_attempts,
            prompt_version=prompt_version,
            system_prompt=custom_prompt,
        )
    except EvalError as exc:
        out_console.print(f"[red]{exc}[/red]")
        raise SystemExit(1) from None
    except TransportAbortError as exc:
        out_console.print(f"[red]LLM transport error: {exc}[/red]")
        raise SystemExit(2) from None

    render_eval_run_summary(out_console, result)

    if run_judge and parsed_judge_models is not None:
        try:
            judge_result = judge_eval_run(
                result.run_dir,
                judge_models=parsed_judge_models,
                allow_self_judge=allow_self_judge,
                cards_dir=cards_dir,
                eval_dir=eval_dir,
                base_url=judge_base_url or base_url,
                judge_temperature=judge_temperature,
                max_attempts=max_attempts,
                judge_prompt_version=judge_prompt_version,
                judge_system_prompt=custom_judge_prompt,
            )
        except EvalError as exc:
            out_console.print(f"[red]{exc}[/red]")
            raise SystemExit(1) from None
        except TransportAbortError as exc:
            out_console.print(f"[red]LLM transport error: {exc}[/red]")
            raise SystemExit(2) from None
        cal_chk = check_judge_artifact_calibration(judge_result, eval_dir=eval_dir)
        render_judge_run_summary(out_console, judge_result, calibration=cal_chk)


@eval_group.command("judge")
@click.argument("run_ref")
@click.option(
    "--judge-model",
    default=None,
    help="Single local Cross-Model Judge ID.",
)
@click.option(
    "--judge-models",
    default=None,
    help="Comma-separated 2+ local model IDs for a Judge Panel (e.g. m1,m2).",
)
@click.option(
    "--allow-self-judge",
    is_flag=True,
    default=False,
    help="Explicitly allow judging a run with the same model that generated it.",
)
@click.option(
    "--lane",
    "lanes",
    multiple=True,
    help="Optional lane filter (repeatable; defaults to all lanes in the run).",
)
@click.option(
    "--cards-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=DEFAULT_CARDS_DIR,
    help="Path to Card Source YAML shards directory (deck/cards).",
)
@click.option(
    "--eval-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=DEFAULT_EVAL_DIR,
    help="Root directory for saved immutable eval runs (default: data/eval).",
)
@click.option(
    "--task",
    default=None,
    help="Optional task disambiguator when RUN_REF is a bare run_id.",
)
@click.option("--base-url", default="http://127.0.0.1:1234/v1")
@click.option("--temperature", type=float, default=0.0)
@click.option(
    "--judge-prompt-version",
    default=None,
    help="Explicit judge prompt version string recorded in the judge artifact.",
)
@click.option(
    "--judge-prompt-file",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Optional text file containing a custom judge system prompt.",
)
@click.option(
    "--judge-id",
    default=None,
    help="Optional explicit judge artifact ID (immutable; refuses overwrite).",
)
@click.option("--max-attempts", type=int, default=3)
@click.option(
    "--width", type=int, default=None, help="Optional Rich console width override."
)
def eval_judge_cmd(
    run_ref: str,
    judge_model: str | None,
    judge_models: str | None,
    allow_self_judge: bool,
    lanes: tuple[str, ...],
    cards_dir: Path,
    eval_dir: Path,
    task: str | None,
    base_url: str,
    temperature: float,
    judge_prompt_version: str | None,
    judge_prompt_file: Path | None,
    judge_id: str | None,
    max_attempts: int,
    width: int | None,
) -> None:
    """Score non-empty outputs in a frozen eval run with a Cross-Model Judge or Judge Panel."""
    out_console = Console(width=width) if width is not None else console
    custom_prompt = (
        judge_prompt_file.read_text(encoding="utf-8")
        if judge_prompt_file is not None
        else None
    )
    try:
        parsed_models = parse_judge_model_options(judge_model, judge_models)
        result = judge_eval_run(
            run_ref,
            judge_models=parsed_models,
            allow_self_judge=allow_self_judge,
            lanes=lanes if lanes else None,
            cards_dir=cards_dir,
            eval_dir=eval_dir,
            task=task,
            base_url=base_url,
            judge_temperature=temperature,
            max_attempts=max_attempts,
            judge_prompt_version=judge_prompt_version,
            judge_system_prompt=custom_prompt,
            judge_id=judge_id,
        )
    except EvalError as exc:
        out_console.print(f"[red]{exc}[/red]")
        raise SystemExit(1) from None
    except TransportAbortError as exc:
        out_console.print(f"[red]LLM transport error: {exc}[/red]")
        raise SystemExit(2) from None

    cal_chk = check_judge_artifact_calibration(result, eval_dir=eval_dir)
    render_judge_run_summary(out_console, result, calibration=cal_chk)


@eval_group.command("rate")
@click.argument("run_ref")
@click.option(
    "--import",
    "import_path",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Import exported JSON human ratings instead of generating an HTML rating sheet.",
)
@click.option(
    "--sample",
    "sample_size",
    type=int,
    default=DEFAULT_RATING_SAMPLE_SIZE,
    help="Stratified sample size for the HTML rating sheet (0 = all non-empty outputs; default: 40).",
)
@click.option(
    "--seed",
    type=int,
    default=DEFAULT_RATING_SEED,
    help="Deterministic sampling seed (default: 42).",
)
@click.option(
    "--lane",
    "lanes",
    multiple=True,
    help="Optional lane filter when generating an HTML rating sheet.",
)
@click.option(
    "-o",
    "--output",
    "output_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Optional destination path for the generated static HTML rating sheet.",
)
@click.option(
    "--rater",
    default=None,
    help="Optional rater name override when importing human ratings JSON.",
)
@click.option(
    "--overwrite",
    is_flag=True,
    default=False,
    help="Allow replacing an existing rating_sheet.html or human_ratings.json.",
)
@click.option(
    "--cards-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=DEFAULT_CARDS_DIR,
    help="Path to Card Source YAML shards directory (deck/cards).",
)
@click.option(
    "--eval-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=DEFAULT_EVAL_DIR,
    help="Root directory for saved immutable eval runs (default: data/eval).",
)
@click.option(
    "--task",
    default=None,
    help="Optional task disambiguator when RUN_REF is a bare run_id.",
)
@click.option(
    "--width", type=int, default=None, help="Optional Rich console width override."
)
def eval_rate_cmd(
    run_ref: str,
    import_path: Path | None,
    sample_size: int,
    seed: int,
    lanes: tuple[str, ...],
    output_path: Path | None,
    rater: str | None,
    overwrite: bool,
    cards_dir: Path,
    eval_dir: Path,
    task: str | None,
    width: int | None,
) -> None:
    """Generate a self-contained static HTML rating sheet or import exported human ratings JSON."""
    out_console = Console(width=width) if width is not None else console
    try:
        if import_path is not None:
            dataset = import_human_ratings(
                run_ref,
                import_path,
                eval_dir=eval_dir,
                task=task,
                rater=rater,
                overwrite=overwrite,
            )
            render_human_ratings_summary(out_console, dataset)
            return

        sheet = generate_rating_sheet(
            run_ref,
            cards_dir=cards_dir,
            eval_dir=eval_dir,
            task=task,
            lanes=lanes if lanes else None,
            sample_size=sample_size if sample_size > 0 else None,
            seed=seed,
            output_path=output_path,
            overwrite=overwrite,
        )
    except EvalError as exc:
        out_console.print(f"[red]{exc}[/red]")
        raise SystemExit(1) from None

    out_console.print(
        f"[green]Generated self-contained HTML rating sheet:[/green] {sheet.html_path} "
        f"({sheet.selected_count} of {sheet.total_non_empty} non-empty outputs, seed={sheet.seed})"
    )
    out_console.print(
        f"  Open {sheet.html_path} in any browser, rate outputs, export JSON, then import with:\n"
        f"  `anki-german eval rate {sheet.run_id} --import <downloaded.json>`"
    )


@eval_group.command("calibrate")
@click.argument("run_ref")
@click.option(
    "--judge-id",
    default=None,
    help="Optional judge artifact ID to calibrate (defaults to latest judge artifact on the run).",
)
@click.option(
    "--ratings",
    "ratings_path",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Optional path to imported human ratings JSON (defaults to <run_dir>/ratings/human_ratings.json).",
)
@click.option(
    "--eval-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=DEFAULT_EVAL_DIR,
    help="Root directory for saved immutable eval runs (default: data/eval).",
)
@click.option(
    "--task",
    default=None,
    help="Optional task disambiguator when RUN_REF is a bare run_id.",
)
@click.option(
    "--width", type=int, default=None, help="Optional Rich console width override."
)
def eval_calibrate_cmd(
    run_ref: str,
    judge_id: str | None,
    ratings_path: Path | None,
    eval_dir: Path,
    task: str | None,
    width: int | None,
) -> None:
    """Compute judge-vs-human agreement, Cohen's kappa, and Spearman rho and enforce the Calibration Gate."""
    out_console = Console(width=width) if width is not None else console
    try:
        cal_res = calibrate_judge_run(
            run_ref,
            judge_id=judge_id,
            ratings_path=ratings_path,
            eval_dir=eval_dir,
            task=task,
        )
    except EvalError as exc:
        out_console.print(f"[red]{exc}[/red]")
        raise SystemExit(1) from None

    render_calibration_summary(out_console, cal_res)
    if not cal_res.all_passed:
        raise SystemExit(1)


@eval_group.command("compare")
@click.argument("first_run", required=False, default=None)
@click.argument("second_run", required=False, default=None)
@click.option(
    "--html",
    "generate_html",
    is_flag=True,
    default=False,
    help="Generate a self-contained static Blind A/B HTML review page + separate blinding key.",
)
@click.option(
    "--reveal",
    "reveal_path",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Unblind exported Blind A/B vote JSON against the saved blinding key and report win rates.",
)
@click.option(
    "--key",
    "key_path",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Optional explicit blinding_key.json path for --reveal (otherwise auto-located under --eval-dir).",
)
@click.option(
    "--seed",
    type=int,
    default=DEFAULT_AB_SEED,
    help="Deterministic per-card A/B flip seed for --html (default: 42).",
)
@click.option(
    "--lane",
    "lanes",
    multiple=True,
    help="Optional lane filter for --html (repeatable; defaults to overlapping lanes).",
)
@click.option(
    "--diff-only",
    is_flag=True,
    default=False,
    help="With --html, omit cards where both runs produced identical text.",
)
@click.option(
    "-o",
    "--output",
    "output_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Optional destination path for the generated Blind A/B HTML page.",
)
@click.option(
    "--key-output",
    "key_output_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Optional destination path for the separate blinding_key.json.",
)
@click.option(
    "--comparison-id",
    default=None,
    help="Optional explicit comparison ID for --html.",
)
@click.option(
    "--overwrite",
    is_flag=True,
    default=False,
    help="Allow replacing an existing Blind A/B HTML page or blinding key.",
)
@click.option(
    "--left-judge-id",
    default=None,
    help="Optional explicit judge artifact ID for the left run.",
)
@click.option(
    "--right-judge-id",
    default=None,
    help="Optional explicit judge artifact ID for the right run.",
)
@click.option(
    "--slices",
    is_flag=True,
    default=False,
    help="Also print per-lane and per-stratum metric diff tables.",
)
@click.option(
    "--cards-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=DEFAULT_CARDS_DIR,
    help="Path to Card Source YAML shards directory (deck/cards).",
)
@click.option(
    "--eval-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=DEFAULT_EVAL_DIR,
    help="Root directory for saved immutable eval runs (default: data/eval).",
)
@click.option(
    "--baselines-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=DEFAULT_BASELINES_DIR,
    help="Directory containing committed champion baselines (default: evals/baselines).",
)
@click.option(
    "--task",
    default=None,
    help="Optional task disambiguator when run arguments are bare run IDs.",
)
@click.option(
    "--width", type=int, default=None, help="Optional Rich console width override."
)
def eval_compare_cmd(
    first_run: str | None,
    second_run: str | None,
    generate_html: bool,
    reveal_path: Path | None,
    key_path: Path | None,
    seed: int,
    lanes: tuple[str, ...],
    diff_only: bool,
    output_path: Path | None,
    key_output_path: Path | None,
    comparison_id: str | None,
    overwrite: bool,
    left_judge_id: str | None,
    right_judge_id: str | None,
    slices: bool,
    cards_dir: Path,
    eval_dir: Path,
    baselines_dir: Path,
    task: str | None,
    width: int | None,
) -> None:
    """Diff metrics between runs (or vs. baseline), generate Blind A/B HTML, or --reveal votes."""
    out_console = Console(width=width) if width is not None else console
    if reveal_path is not None and generate_html:
        out_console.print("[red]Cannot combine --reveal with --html.[/red]")
        raise SystemExit(1)

    try:
        if reveal_path is not None:
            reveal_report = reveal_blind_ab_votes(
                reveal_path,
                key_path=key_path,
                eval_dir=eval_dir,
            )
            render_blind_ab_reveal(out_console, reveal_report)
            return

        if first_run is None:
            out_console.print(
                "[red]Specify `<candidate_run_id>` (compare vs committed baseline), "
                "`<left_run_id> <right_run_id>`, or `--reveal <votes.json>`.[/red]"
            )
            raise SystemExit(1)

        report = compare_eval_runs(
            first_run,
            second_run,
            eval_dir=eval_dir,
            baselines_dir=baselines_dir,
            task=task,
            left_judge_id=left_judge_id,
            right_judge_id=right_judge_id,
        )
        render_compare_report(out_console, report, show_slices=slices)

        if generate_html:
            sheet = generate_blind_ab_review(
                first_run,
                second_run,
                cards_dir=cards_dir,
                eval_dir=eval_dir,
                baselines_dir=baselines_dir,
                task=task,
                lanes=lanes if lanes else None,
                seed=seed,
                diff_only=diff_only,
                output_path=output_path,
                key_output_path=key_output_path,
                comparison_id=comparison_id,
                overwrite=overwrite,
            )
            out_console.print(
                f"\n[green]Generated Blind A/B HTML review:[/green] {sheet.html_path} "
                f"({sheet.item_count} cards, seed={sheet.seed}, comparison={sheet.comparison_id})"
            )
            out_console.print(f"  Blinding key (kept separate): {sheet.key_path}")
            out_console.print(
                f"  Open {sheet.html_path} in any browser, vote with A/B/T/X, export JSON, then reveal:\n"
                f"  `anki-german eval compare --reveal <ab_votes_{sheet.comparison_id}.json>`"
            )
    except EvalError as exc:
        out_console.print(f"[red]{exc}[/red]")
        raise SystemExit(1) from None


@eval_group.command("promote")
@click.argument("run_ref")
@click.option(
    "--judge-id",
    default=None,
    help="Optional explicit calibrated judge artifact ID to record in the baseline.",
)
@click.option(
    "--layer1-only",
    is_flag=True,
    default=False,
    help="Record Layer 1 aggregate metrics only (omitting Layer 2 judge scores completely).",
)
@click.option(
    "--require-judge",
    is_flag=True,
    default=False,
    help="Require a Calibration-Gate-passed Cross-Model Judge or Judge Panel artifact.",
)
@click.option(
    "--notes",
    default="",
    help="Optional short promotion note stored in evals/baselines/<task>.yaml.",
)
@click.option(
    "--eval-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=DEFAULT_EVAL_DIR,
    help="Root directory for saved immutable eval runs (default: data/eval).",
)
@click.option(
    "--baselines-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=DEFAULT_BASELINES_DIR,
    help="Directory for committed champion baselines (default: evals/baselines).",
)
@click.option(
    "--task",
    default=None,
    help="Optional task disambiguator when RUN_REF is a bare run_id.",
)
@click.option(
    "--width", type=int, default=None, help="Optional Rich console width override."
)
def eval_promote_cmd(
    run_ref: str,
    judge_id: str | None,
    layer1_only: bool,
    require_judge: bool,
    notes: str,
    eval_dir: Path,
    baselines_dir: Path,
    task: str | None,
    width: int | None,
) -> None:
    """Promote a frozen eval run into compact git-tracked `evals/baselines/<task>.yaml`."""
    out_console = Console(width=width) if width is not None else console
    try:
        result = promote_eval_run(
            run_ref,
            eval_dir=eval_dir,
            baselines_dir=baselines_dir,
            task=task,
            judge_id=judge_id,
            include_judge=not layer1_only,
            require_judge=require_judge,
            notes=notes,
        )
    except EvalError as exc:
        out_console.print(f"[red]{exc}[/red]")
        raise SystemExit(1) from None

    render_promote_result(out_console, result)


@eval_group.command("status")
@click.option(
    "--eval-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=DEFAULT_EVAL_DIR,
    help="Root directory for saved immutable eval runs (default: data/eval).",
)
@click.option(
    "--baselines-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=DEFAULT_BASELINES_DIR,
    help="Directory containing committed champion baselines (default: evals/baselines).",
)
@click.option(
    "--task",
    default=None,
    help="Optional task filter.",
)
@click.option(
    "--limit",
    type=int,
    default=5,
    help="Maximum number of latest runs to display per task.",
)
@click.option(
    "--width", type=int, default=None, help="Optional Rich console width override."
)
def eval_status_cmd(
    eval_dir: Path,
    baselines_dir: Path,
    task: str | None,
    limit: int,
    width: int | None,
) -> None:
    """Summarize latest local eval runs, committed baselines, and recommended next step."""
    out_console = Console(width=width) if width is not None else console
    status = build_eval_status(
        eval_dir=eval_dir,
        baselines_dir=baselines_dir,
        task=task,
        limit=limit,
    )
    render_eval_status(out_console, status)


@main.command("generate-mnemonics")
@click.option(
    "--mode",
    type=click.Choice(VALID_GENERATION_MODES, case_sensitive=False),
    default="fill-missing",
    show_default=True,
    help="Generation/audit mode for Memory Hooks.",
)
@click.option(
    "--lanes",
    default=",".join(CANONICAL_HOOK_LANES),
    show_default=True,
    help="Comma-separated Memory Hook lanes to inspect or generate (grounded,vivid,gender).",
)
@click.option(
    "--keys",
    default=None,
    help="Optional comma-separated canonical_key filter for targeted previews or rewrites.",
)
@click.option(
    "--cards-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=DEFAULT_CARDS_DIR,
    show_default=True,
    help="Canonical Card Source shard directory.",
)
@click.option(
    "--order",
    "order_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=DEFAULT_ORDER_PATH,
    show_default=True,
    help="Deck Order manifest used for queue-position prioritization.",
)
@click.option(
    "--limit",
    type=int,
    default=None,
    help="Optional maximum number of cards to inspect or process in Deck Order.",
)
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Preview per-lane deterministic triage with zero LLM calls and zero YAML writes.",
)
@click.option(
    "--base-url",
    default=DEFAULT_GENERATOR_BASE_URL,
    show_default=True,
    help="Local OpenAI-compatible LLM endpoint for Memory Hook generation.",
)
@click.option(
    "--model",
    default=DEFAULT_GENERATOR_MODEL,
    show_default=True,
    help="Local generator model ID for Memory Hook generation.",
)
@click.option(
    "--temp-grounded",
    type=float,
    default=HOOK_LANES["grounded"].default_temperature,
    show_default=True,
    help="Sampling temperature for Grounded Hook generation.",
)
@click.option(
    "--temp-vivid",
    type=float,
    default=HOOK_LANES["vivid"].default_temperature,
    show_default=True,
    help="Sampling temperature for Vivid Scene generation.",
)
@click.option(
    "--temp-gender",
    type=float,
    default=HOOK_LANES["gender"].default_temperature,
    show_default=True,
    help="Sampling temperature for Gender Anchor generation.",
)
@click.option(
    "--max-attempts",
    type=int,
    default=3,
    show_default=True,
    help="Maximum attempts (1 initial + retries) per lane generation or judge call.",
)
@click.option(
    "--judge-model",
    "judge_models",
    multiple=True,
    help="Calibrated Cross-Model Judge model ID (repeat flag for a Judge Panel).",
)
@click.option(
    "--judge-base-url",
    default=None,
    help="Optional OpenAI-compatible endpoint for the Cross-Model Judge (defaults to --base-url).",
)
@click.option(
    "--judge-temperature",
    type=float,
    default=DEFAULT_JUDGE_TEMPERATURE,
    show_default=True,
    help="Cold sampling temperature for Cross-Model Judge scoring.",
)
@click.option(
    "--min-accuracy",
    type=float,
    default=4.0,
    show_default=True,
    help="Minimum judge accuracy mean (1-5) required to keep a hook.",
)
@click.option(
    "--min-memorability",
    type=float,
    default=3.0,
    show_default=True,
    help="Minimum judge memorability mean (1-5) required to keep a hook.",
)
@click.option(
    "--min-added-value",
    type=float,
    default=3.0,
    show_default=True,
    help="Minimum judge added_value mean (1-5) required to keep a hook.",
)
@click.option(
    "--min-composite",
    type=float,
    default=3.67,
    show_default=True,
    help="Minimum judge composite mean (1-5) required to keep a hook.",
)
@click.option(
    "--eval-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=DEFAULT_EVAL_DIR,
    show_default=True,
    help="Local eval directory containing the Calibration Gate registry.",
)
@click.option(
    "--allow-self-judge",
    is_flag=True,
    default=False,
    help="Explicitly allow judging with the same model as --model (still requires --allow-uncalibrated-write to mutate Card Source).",
)
@click.option(
    "--skip-judge",
    is_flag=True,
    default=False,
    help="Skip Cross-Model Judge gating (allowed in --dry-run; blocked on Card Source writes without --allow-uncalibrated-write).",
)
@click.option(
    "--allow-uncalibrated-write",
    is_flag=True,
    default=False,
    help="Explicit opt-in override allowing Card Source writes with an uncalibrated judge or --skip-judge.",
)
@click.option(
    "--progress-ledger",
    type=click.Path(dir_okay=False, path_type=Path),
    default=DEFAULT_PROGRESS_LEDGER_PATH,
    show_default=True,
    help="Gitignored JSONL progress ledger for crash-resumable multi-hour runs.",
)
@click.option(
    "--no-resume",
    is_flag=True,
    default=False,
    help="Ignore existing progress ledger entries and re-evaluate selected slots.",
)
@click.option(
    "--width",
    type=int,
    default=None,
    help="Optional Rich console width override.",
)
def generate_mnemonics_cmd(
    mode: str,
    lanes: str,
    keys: str | None,
    cards_dir: Path,
    order_path: Path,
    limit: int | None,
    dry_run: bool,
    base_url: str,
    model: str,
    temp_grounded: float,
    temp_vivid: float,
    temp_gender: float,
    max_attempts: int,
    judge_models: tuple[str, ...],
    judge_base_url: str | None,
    judge_temperature: float,
    min_accuracy: float,
    min_memorability: float,
    min_added_value: float,
    min_composite: float,
    eval_dir: Path,
    allow_self_judge: bool,
    skip_judge: bool,
    allow_uncalibrated_write: bool,
    progress_ledger: Path,
    no_resume: bool,
    width: int | None,
) -> None:
    """Preview per-lane Memory Hook triage (--dry-run) or run dedicated local-AI hook generation."""
    out_console = Console(width=width) if width is not None else console

    try:
        parsed_lanes = parse_hook_lanes(lanes)
    except ValueError as exc:
        out_console.print(f"[red]{exc}[/red]")
        raise SystemExit(1) from None

    parsed_keys = (
        [k.strip() for k in keys.split(",") if k.strip()] if keys is not None else None
    )

    if dry_run:
        try:
            cards = load_cards(cards_dir)
            order_positions = (
                load_order(order_path).position_map() if order_path.is_file() else {}
            )
            preview = build_triage_preview(
                cards,
                order_positions=order_positions,
                lanes=parsed_lanes,
                keys=parsed_keys,
                limit=limit,
                mode=mode.lower(),
            )
        except (ValueError, StoreError, FileNotFoundError) as exc:
            out_console.print(f"[red]{exc}[/red]")
            raise SystemExit(1) from None

        render_triage_preview(out_console, preview)
        return

    try:
        thresholds = JudgeKeepThresholds(
            min_accuracy=min_accuracy,
            min_memorability=min_memorability,
            min_added_value=min_added_value,
            min_composite=min_composite,
        )
        lane_temps = {
            "grounded": temp_grounded,
            "vivid": temp_vivid,
            "gender": temp_gender,
        }
        report = generate_mnemonics(
            cards_dir=cards_dir,
            order_path=order_path if order_path.is_file() else None,
            mode=mode.lower(),
            lanes=parsed_lanes,
            keys=parsed_keys,
            limit=limit,
            dry_run=False,
            base_url=base_url,
            model=model,
            lane_temperatures=lane_temps,
            max_attempts=max_attempts,
            judge_models=judge_models,
            judge_base_url=judge_base_url,
            judge_temperature=judge_temperature,
            thresholds=thresholds,
            eval_dir=eval_dir,
            allow_self_judge=allow_self_judge,
            skip_judge=skip_judge,
            allow_uncalibrated_write=allow_uncalibrated_write,
            progress_ledger=progress_ledger,
            resume=not no_resume,
        )
    except (ValueError, EvalError, StoreError, FileNotFoundError) as exc:
        out_console.print(f"[red]{exc}[/red]")
        raise SystemExit(1) from None
    except TransportAbortError as exc:
        out_console.print(f"[red]LLM transport error: {exc}[/red]")
        raise SystemExit(2) from None

    render_generation_summary(out_console, report)


if __name__ == "__main__":
    main()
