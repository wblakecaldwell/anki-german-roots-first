"""Clean-room 4-stage CLI for building the CC BY-SA 4.0 German 5,000-word Anki deck."""

from __future__ import annotations

import json
from pathlib import Path
import time

import click
from rich.console import Console
from rich.table import Table

from anki_german.audio import (
    DEFAULT_AUDIO_DIR,
    DEFAULT_QWEN3_AUDIO_DIR,
    DEFAULT_QWEN3_MODEL_ID,
    DEFAULT_QWEN3_REF_TEXT,
    DEFAULT_QWEN3_REF_WAV,
    DEFAULT_QWEN3_TEMPO,
    DEFAULT_QWEN3_VOICE_ID,
    DEFAULT_VOICE_PATH,
    generate_audio_batch,
    generate_qwen3_audio_batch,
)
from anki_german.compounds import analyze_lexicon
from anki_german.enrich import (
    PROMPT_VERSION,
    ContentCache,
    LLMRunner,
    TransportAbortError,
    find_synonym_clusters,
    generate_disambig_hints,
    generate_item_content,
)
from anki_german.export_apkg import package_clean_apkg, render_preview_html
from anki_german.order import PlanBundle, build_clean_plan, verify_order_invariants
from anki_german.verify import verify_release
from anki_german.vocab import build_lexicon
from anki_german.wiktionary import WiktionaryIndex, build_index

console = Console()

DEFAULT_WIKTIONARY_DB = Path("data/wiktionary_v2.db")
DEFAULT_LEXICON_PATH = Path("data/lexicon_5000.json")
DEFAULT_PLAN_PATH = Path("data/plan_5000.json")
DEFAULT_CACHE_DB = Path("data/clean_content_cache.db")
DEFAULT_LEIPZIG_MIXED = Path("data/leipzig/deu_mixed-typical_2011_1M/deu_mixed-typical_2011_1M-words.txt")
DEFAULT_LEIPZIG_NEWS = Path("data/leipzig/deu_news_2024_1M/deu_news_2024_1M-words.txt")


@click.group()
def main() -> None:
    """Clean-room CC BY-SA 4.0 German 5,000-word Anki deck builder."""


@main.command("index-wiktionary")
@click.argument("jsonl_gz", type=click.Path(exists=True, path_type=Path), default=Path("data/kaikki-german.jsonl.gz"))
@click.option("--db", type=click.Path(path_type=Path), default=DEFAULT_WIKTIONARY_DB)
def index_wiktionary_cmd(jsonl_gz: Path, db: Path) -> None:
    """Stage 1a: Build extended Wiktionary v2 morphology SQLite index."""
    t0 = time.time()
    ne, nf = build_index(jsonl_gz, db)
    console.print(
        f"[green]Indexed {ne:,} entries and {nf:,} case-sensitive form_of rows into {db} in {time.time() - t0:.1f}s[/green]"
    )


@main.command("build-plan")
@click.option("--wiktionary-db", type=click.Path(exists=True, path_type=Path), default=DEFAULT_WIKTIONARY_DB)
@click.option("--lexicon-out", type=click.Path(path_type=Path), default=DEFAULT_LEXICON_PATH)
@click.option("--plan-out", type=click.Path(path_type=Path), default=DEFAULT_PLAN_PATH)
@click.option("--size", type=int, default=5000)
@click.option("--lead-gap", type=int, default=80, help="Target cards of lead time before a dependent compound.")
@click.option("--a1-floor", type=int, default=100, help="Protect the first N core A1 words from root pull-forwards.")
@click.option("--leipzig-mixed", type=click.Path(exists=True, path_type=Path), default=DEFAULT_LEIPZIG_MIXED)
@click.option("--leipzig-news", type=click.Path(exists=True, path_type=Path), default=DEFAULT_LEIPZIG_NEWS)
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
        lexicon = build_lexicon(wiki, leipzig_files, target_size=size, output_path=lexicon_out)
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
        console.print(f"[red]Ordering invariants FAILED ({len(viols)} violations)[/red]")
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
@click.option("--plan", type=click.Path(exists=True, path_type=Path), default=DEFAULT_PLAN_PATH)
@click.option("--wiktionary-db", type=click.Path(exists=True, path_type=Path), default=DEFAULT_WIKTIONARY_DB)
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
    sample_indices = [0, 4, 13, 18, 40, 140, 180, 326, 423, 540, 690, 980, 1400, 1900, 2500, 3100, 3700, 4200, 4700, 5050]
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
@click.option("--plan", type=click.Path(exists=True, path_type=Path), default=DEFAULT_PLAN_PATH)
@click.option("--wiktionary-db", type=click.Path(exists=True, path_type=Path), default=DEFAULT_WIKTIONARY_DB)
@click.option("--cache-db", type=click.Path(path_type=Path), default=DEFAULT_CACHE_DB)
@click.option("--base-url", default="http://127.0.0.1:1234/v1")
@click.option("--model", default="gemma-4-31b-it")
@click.option("--concurrency", type=int, default=4, help="Parallel LM Studio requests (matches PARALLEL setting).")
@click.option("--limit", type=int, default=0, help="If > 0, only process the first N planned items (vertical slice).")
@click.option("--skip-disambig", is_flag=True, default=False)
@click.option("--retry-failed", is_flag=True, default=False, help="Re-run cached items whose status != 'ok'.")
def generate_content_cmd(
    plan: Path,
    wiktionary_db: Path,
    cache_db: Path,
    base_url: str,
    model: str,
    concurrency: int,
    limit: int,
    skip_disambig: bool,
    retry_failed: bool,
) -> None:
    """Stage 2: Crash-safe LLM content generation + QA gates + synonym disambiguation."""
    from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
    import threading

    bundle = PlanBundle.load(plan)
    items = bundle.items[:limit] if limit > 0 else bundle.items
    ver_key = f"{model}:{PROMPT_VERSION}"

    t0 = time.time()
    cached_hits = 0
    generated = 0
    ok_cnt = 0
    q_fail_cnt = 0
    inv_cnt = 0

    with ContentCache(cache_db) as cache, LLMRunner(base_url=base_url, model=model) as runner:
        existing_map = cache.get_all_for_ver(ver_key)
        pending = []
        for item in items:
            ex = existing_map.get(item.canonical_key)
            if ex is not None and (not retry_failed or ex.status == "ok"):
                cached_hits += 1
                if ex.status == "ok":
                    ok_cnt += 1
                elif ex.status == "quote_fail":
                    q_fail_cnt += 1
                else:
                    inv_cnt += 1
            else:
                pending.append(item)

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
                    # Prime all worker slots
                    for _ in range(workers):
                        nxt = next(pending_iter, None)
                        if nxt is not None:
                            in_flight.add(pool.submit(process_one, nxt))

                    while in_flight:
                        done_futs, in_flight = wait(in_flight, return_when=FIRST_COMPLETED)
                        for fut in done_futs:
                            it, res = fut.result()
                            cache.put(ver_key, res)
                            generated += 1
                            if res.status == "ok":
                                ok_cnt += 1
                            elif res.status == "quote_fail":
                                q_fail_cnt += 1
                            else:
                                inv_cnt += 1

                            done_total = cached_hits + generated
                            if generated <= 5 or generated % 25 == 0 or done_total == len(items):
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
                console.print(f"[red]Clean abort (cache unpoisoned): {exc}[/red]")
                raise SystemExit(2)
            finally:
                for w in wikis_opened:
                    w.close()

        if not skip_disambig:
            all_contents = cache.get_all_for_ver(ver_key)
            clusters = find_synonym_clusters(items, all_contents)
            print(
                f"\nRunning synonym-collision pass over {len(clusters)} clusters...",
                flush=True,
            )
            hints = generate_disambig_hints(
                items, all_contents, cache, ver_key, runner, use_llm=True, concurrency=concurrency
            )
            print(f"Disambiguated {len(hints)} entries across {len(clusters)} synonym clusters.", flush=True)

    elapsed = time.time() - t0
    console.print(
        f"[green]Content stage complete in {elapsed / 60:.1f}m:[/green] "
        f"total={len(items)}, generated={generated}, cached={cached_hits}, "
        f"ok={ok_cnt}, quote_fail={q_fail_cnt}, invalid={inv_cnt}"
    )


@main.command("generate-audio")
@click.option("--plan", type=click.Path(exists=True, path_type=Path), default=DEFAULT_PLAN_PATH)
@click.option("--cache-db", type=click.Path(exists=True, path_type=Path), default=DEFAULT_CACHE_DB)
@click.option("--model", default="gemma-4-31b-it")
@click.option(
    "--backend",
    type=click.Choice(["piper", "qwen3"], case_sensitive=False),
    default="piper",
    help="TTS backend: 'piper' (fast CC0 CPU) or 'qwen3' (optional Apple Silicon MLX Apache 2.0).",
)
@click.option("--voice", type=click.Path(path_type=Path), default=None, help="Piper .onnx voice path (piper backend).")
@click.option("--audio-dir", type=click.Path(path_type=Path), default=None, help="Output directory for MP3 cache.")
@click.option("--workers", type=int, default=5, help="Parallel Piper worker processes (piper backend).")
@click.option("--ref-audio", type=click.Path(path_type=Path), default=DEFAULT_QWEN3_REF_WAV, help="Reference WAV (qwen3 backend).")
@click.option("--ref-text", type=click.Path(path_type=Path), default=DEFAULT_QWEN3_REF_TEXT, help="Reference transcript (qwen3 backend).")
@click.option("--voice-id", default=DEFAULT_QWEN3_VOICE_ID, help="Voice hash namespace (qwen3 backend).")
@click.option("--qwen3-model", default=DEFAULT_QWEN3_MODEL_ID, help="HuggingFace MLX model ID (qwen3 backend).")
@click.option("--tempo", type=float, default=DEFAULT_QWEN3_TEMPO, help="Pitch-preserving ffmpeg atempo (qwen3 backend).")
@click.option("--limit", type=int, default=0)
def generate_audio_cmd(
    plan: Path,
    cache_db: Path,
    model: str,
    backend: str,
    voice: Path | None,
    audio_dir: Path | None,
    workers: int,
    ref_audio: Path,
    ref_text: Path,
    voice_id: str,
    qwen3_model: str,
    tempo: float,
    limit: int,
) -> None:
    """Stage 3: Synthesize German MP3 audio via PiperVoice (CC0 CPU) or Qwen3-TTS (Apache 2.0 MLX)."""
    bundle = PlanBundle.load(plan)
    items = bundle.items[:limit] if limit > 0 else bundle.items
    ver_key = f"{model}:{PROMPT_VERSION}"

    with ContentCache(cache_db) as cache:
        contents = cache.get_all_for_ver(ver_key)

    clips: list[tuple[str, str]] = []
    for it in items:
        clips.append(("word", it.tts_word))
        res = contents.get(it.canonical_key)
        if res and res.example_de:
            clips.append(("sent", res.example_de))

    t0 = time.time()
    backend_low = backend.lower()

    def on_prog(done: int, total: int, st: dict) -> None:
        step = 25 if backend_low == "qwen3" else 200
        if st["generated"] <= 5 or done % step == 0 or done == total:
            elapsed = time.time() - t0
            rate = st["generated"] / elapsed if elapsed > 0 and st["generated"] > 0 else 0
            rem = total - done
            eta_s = rem / rate if rate > 0 else 0
            print(
                f"  [audio/{backend_low} {done:>5}/{total}] gen={st['generated']} skip={st['skipped']} "
                f"size={st['total_bytes'] / (1024 * 1024):.1f}MB ETA={eta_s:.0f}s",
                flush=True,
            )

    if backend_low == "qwen3":
        target_dir = audio_dir if audio_dir is not None else DEFAULT_QWEN3_AUDIO_DIR
        stats = generate_qwen3_audio_batch(
            clips,
            ref_wav=ref_audio,
            ref_text_path=ref_text,
            audio_dir=target_dir,
            voice_id=voice_id,
            model_id=qwen3_model,
            tempo=tempo,
            on_progress=on_prog,
        )
    else:
        voice_path = voice if voice is not None else DEFAULT_VOICE_PATH
        if not voice_path.exists():
            raise click.ClickException(f"Piper voice file does not exist: {voice_path}")
        target_dir = audio_dir if audio_dir is not None else DEFAULT_AUDIO_DIR
        stats = generate_audio_batch(
            clips,
            voice_path=voice_path,
            audio_dir=target_dir,
            workers=workers,
            on_progress=on_prog,
        )

    mb = stats["total_bytes"] / (1024 * 1024)
    console.print(
        f"[green]Audio stage ({backend_low}) complete in {time.time() - t0:.1f}s:[/green] "
        f"unique={stats['total_unique']}, generated={stats['generated']}, skipped={stats['skipped']}, "
        f"gain={stats['gain_db']:+.1f}dB, total_size={mb:.1f}MB, errors={len(stats['errors'])}"
    )
    if stats["errors"]:
        for err in stats["errors"][:10]:
            console.print(f"  [red]{err}[/red]")
        raise SystemExit(1)


@main.command("package-apkg")
@click.option("--plan", type=click.Path(exists=True, path_type=Path), default=DEFAULT_PLAN_PATH)
@click.option("--cache-db", type=click.Path(exists=True, path_type=Path), default=DEFAULT_CACHE_DB)
@click.option("--model", default="gemma-4-31b-it")
@click.option("--audio-dir", type=click.Path(path_type=Path), default=DEFAULT_AUDIO_DIR)
@click.option(
    "--voice",
    type=click.Path(path_type=Path),
    default=None,
    help="Optional voice path whose stem sets voice_id when --voice-id is omitted.",
)
@click.option(
    "--voice-id",
    default=None,
    help="Voice hash namespace (e.g. 'qwen3_ref_b1_teacher_080x' or Piper voice stem). Takes precedence over --voice.",
)
@click.option("-o", "--output", type=click.Path(path_type=Path), default=Path("data/german-5000-roots-first.apkg"))
@click.option("--deck-name", default="German 5000: Roots First")
@click.option("--limit", type=int, default=0)
@click.option("--preview-html", type=click.Path(path_type=Path), default=None)
@click.option("--preview-count", type=int, default=50)
def package_apkg_cmd(
    plan: Path,
    cache_db: Path,
    model: str,
    audio_dir: Path,
    voice: Path | None,
    voice_id: str | None,
    output: Path,
    deck_name: str,
    limit: int,
    preview_html: Path | None,
    preview_count: int,
) -> None:
    """Stage 4a: Package verified notes + bundled German audio into a standalone .apkg and optional spot-check HTML."""
    bundle = PlanBundle.load(plan)
    items = bundle.items[:limit] if limit > 0 else bundle.items
    ver_key = f"{model}:{PROMPT_VERSION}"
    resolved_voice_id = (voice_id or "").strip() or (
        voice.stem if voice is not None else DEFAULT_VOICE_PATH.stem
    )

    with ContentCache(cache_db) as cache:
        contents = cache.get_all_for_ver(ver_key)
        disambig_hints = cache.get_disambig_hints(ver_key)

    t0 = time.time()
    stats = package_clean_apkg(
        items,
        contents,
        disambig_hints,
        output,
        deck_name=deck_name,
        audio_dir=audio_dir,
        voice_path=voice,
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
            voice_path=voice,
            voice_id=resolved_voice_id,
        )
        console.print(f"[green]Rendered {len(sample)} stratified preview cards to {preview_html}[/green]")


@main.command("verify-release")
@click.argument("apkg", type=click.Path(exists=True, path_type=Path))
@click.option("--plan", type=click.Path(exists=True, path_type=Path), default=DEFAULT_PLAN_PATH)
@click.option("--wiktionary-db", type=click.Path(exists=True, path_type=Path), default=DEFAULT_WIKTIONARY_DB)
@click.option("--repo-root", type=click.Path(exists=True, path_type=Path), default=Path("."))
@click.option("--forbidden-pattern", multiple=True, help="Optional pattern(s) that must not appear in tracked repo files.")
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


if __name__ == "__main__":
    main()
