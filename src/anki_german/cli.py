"""Clean-room 4-stage CLI for building the CC BY-SA 4.0 German 5,000-word Anki deck."""

from __future__ import annotations

import json
import time
from pathlib import Path

import click
from rich.console import Console
from rich.table import Table

from anki_german.audio import (
    DEFAULT_QWEN3_AUDIO_DIR,
    DEFAULT_QWEN3_MODEL_ID,
    DEFAULT_QWEN3_REF_TEXT,
    DEFAULT_QWEN3_REF_WAV,
    DEFAULT_QWEN3_TEMPO,
    DEFAULT_QWEN3_VOICE_ID,
    generate_qwen3_audio_batch,
)
from anki_german.compounds import analyze_lexicon
from anki_german.enrich import (
    LLMRunner,
    TransportAbortError,
    card_to_content_result,
    find_synonym_clusters,
    generate_disambig_hints,
    generate_item_content,
    planned_item_to_card,
)
from anki_german.export_apkg import package_clean_apkg, render_preview_html
from anki_german.order import PlanBundle, build_clean_plan, verify_order_invariants
from anki_german.regenerate import run_regenerate_session
from anki_german.store import (
    DEFAULT_CARDS_DIR,
    DEFAULT_ORDER_PATH,
    add_missing_cards,
    load_cards,
    load_order,
    render_inspect_order,
    strip_markdown_bold,
    upsert_card,
    validate_card,
)
from anki_german.verify import verify_release
from anki_german.vocab import build_lexicon
from anki_german.wiktionary import WiktionaryIndex, build_index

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
def build_plan_cmd(
    wiktionary_db: Path,
    lexicon_out: Path,
    plan_out: Path,
    size: int,
    lead_gap: int,
    a1_floor: int,
    leipzig_mixed: Path,
    leipzig_news: Path,
) -> None:
    """Stage 1b: Build case-preserving 5,000-word lexicon and freeze cycle-safe plan_5000.json."""
    t0 = time.time()
    leipzig_files = [(leipzig_mixed, 0.65), (leipzig_news, 0.35)]
    with WiktionaryIndex(wiktionary_db) as wiki:
        lexicon = build_lexicon(
            wiki, leipzig_files, target_size=size, output_path=lexicon_out
        )
        analyses = analyze_lexicon(lexicon, wiki)
        bundle = build_clean_plan(
            lexicon,
            analyses,
            wiki,
            lead_gap=lead_gap,
            a1_floor=a1_floor,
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

    m = bundle.meta
    console.print(
        f"[green]Frozen {plan_out} in {time.time() - t0:.1f}s:[/green] "
        f"total={m['total_count']} (core={m['core_count']}, pulled_forward={m['pulled_forward_count']}, "
        f"added_missing={m['added_missing_count']}, broken_cycles={m['broken_cycle_count']}, "
        f"depth_capped={m['depth_capped_count']}, violations=0)"
    )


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
    "--plan", type=click.Path(exists=True, path_type=Path), default=DEFAULT_PLAN_PATH
)
@click.option(
    "--cards-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=DEFAULT_CARDS_DIR,
    help="Card Source YAML shards directory (deck/cards).",
)
@click.option(
    "--audio-dir",
    type=click.Path(path_type=Path),
    default=DEFAULT_QWEN3_AUDIO_DIR,
    help="Output directory for MP3 cache.",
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
@click.option("--limit", type=int, default=0)
def generate_audio_cmd(
    plan: Path,
    cards_dir: Path,
    audio_dir: Path,
    ref_audio: Path,
    ref_text: Path,
    voice_id: str,
    qwen3_model: str,
    tempo: float,
    limit: int,
) -> None:
    """Stage 3: Synthesize German MP3 audio via Qwen3-TTS (Apache 2.0 MLX) reading from Card Source YAML."""
    bundle = PlanBundle.load(plan)
    items = bundle.items[:limit] if limit > 0 else bundle.items
    cards = load_cards(cards_dir)

    clips: list[tuple[str, str]] = []
    for it in items:
        clips.append(("word", it.tts_word))
        card = cards.get(it.canonical_key)
        if card and card.example.de:
            clips.append(("sent", strip_markdown_bold(card.example.de)))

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
                f"size={st['total_bytes'] / (1024 * 1024):.1f}MB ETA={eta_s:.0f}s",
                flush=True,
            )

    stats = generate_qwen3_audio_batch(
        clips,
        ref_wav=ref_audio,
        ref_text_path=ref_text,
        audio_dir=audio_dir,
        voice_id=voice_id,
        model_id=qwen3_model,
        tempo=tempo,
        on_progress=on_prog,
    )

    mb = stats["total_bytes"] / (1024 * 1024)
    console.print(
        f"[green]Audio stage (qwen3) complete in {time.time() - t0:.1f}s:[/green] "
        f"unique={stats['total_unique']}, generated={stats['generated']}, skipped={stats['skipped']}, "
        f"gain={stats['gain_db']:+.1f}dB, total_size={mb:.1f}MB, errors={len(stats['errors'])}"
    )
    if stats["errors"]:
        for err in stats["errors"][:10]:
            console.print(f"  [red]{err}[/red]")
        raise SystemExit(1)


@main.command("package-apkg")
@click.option(
    "--plan", type=click.Path(exists=True, path_type=Path), default=DEFAULT_PLAN_PATH
)
@click.option(
    "--cards-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=DEFAULT_CARDS_DIR,
    help="Card Source YAML shards directory (deck/cards).",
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
@click.option("--preview-html", type=click.Path(path_type=Path), default=None)
@click.option("--preview-count", type=int, default=50)
def package_apkg_cmd(
    plan: Path,
    cards_dir: Path,
    audio_dir: Path,
    voice_id: str,
    output: Path,
    deck_name: str,
    limit: int,
    preview_html: Path | None,
    preview_count: int,
) -> None:
    """Stage 4a: Package verified Card Source YAML + bundled German audio into a standalone .apkg."""
    bundle = PlanBundle.load(plan)
    items = bundle.items[:limit] if limit > 0 else bundle.items
    resolved_voice_id = (voice_id or "").strip() or DEFAULT_QWEN3_VOICE_ID

    cards = load_cards(cards_dir)
    contents = {k: card_to_content_result(c) for k, c in cards.items()}
    disambig_hints = {k: c.disambig_hint for k, c in cards.items() if c.disambig_hint}

    t0 = time.time()
    stats = package_clean_apkg(
        items,
        contents,
        disambig_hints,
        output,
        deck_name=deck_name,
        audio_dir=audio_dir,
        voice_id=resolved_voice_id,
        require_audio=True,
    )
    console.print(
        f"[green]Packaged {output} in {time.time() - t0:.1f}s:[/green] "
        f"notes={stats['notes']}, recog={stats['recog_cards']}, prod={stats['prod_cards']}, "
        f"media={stats['media_files']}, size={stats['apkg_mb']} MB, "
        f"quote_pass={stats['quote_pass']}, quote_fail={stats['quote_fail']}"
    )

    if preview_html is not None:
        # Stratified sample across the entire range
        n = len(items)
        if n <= preview_count:
            sample = items
        else:
            step = (n - 1) / max(1, preview_count - 1)
            idxs = sorted({round(i * step) for i in range(preview_count)})
            sample = [items[i] for i in idxs]
        render_preview_html(
            sample,
            contents,
            disambig_hints,
            preview_html,
            title=f"{deck_name} — Spot Check",
            audio_dir=audio_dir,
            voice_id=resolved_voice_id,
        )
        console.print(
            f"[green]Rendered {len(sample)} stratified preview cards to {preview_html}[/green]"
        )


@main.command("verify-release")
@click.argument("apkg", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--plan", type=click.Path(exists=True, path_type=Path), default=DEFAULT_PLAN_PATH
)
@click.option(
    "--wiktionary-db",
    type=click.Path(exists=True, path_type=Path),
    default=DEFAULT_WIKTIONARY_DB,
)
@click.option(
    "--repo-root", type=click.Path(exists=True, path_type=Path), default=Path(".")
)
@click.option(
    "--forbidden-pattern",
    multiple=True,
    help="Optional pattern(s) that must not appear in tracked repo files.",
)
def verify_release_cmd(
    apkg: Path,
    plan: Path,
    wiktionary_db: Path,
    repo_root: Path,
    forbidden_pattern: tuple[str, ...],
) -> None:
    """Stage 4b: Verify all release invariants on a built .apkg and repository hygiene."""
    report = verify_release(
        apkg,
        plan_path=plan,
        wiktionary_db=wiktionary_db,
        repo_root=repo_root,
        forbidden_patterns=forbidden_pattern,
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
    console.print("[green]RELEASE VERIFICATION PASSED (0 critical failures)[/green]")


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


if __name__ == "__main__":
    main()
