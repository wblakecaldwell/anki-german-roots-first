"""Offline repository hygiene, licensing, and spec-baseline tests."""

from __future__ import annotations

import importlib.metadata as importlib_metadata
import re
import subprocess
import tomllib
from pathlib import Path

from click.testing import CliRunner

from anki_german import audio, export_apkg
from anki_german.cli import main as cli_main

REPO_ROOT = Path(__file__).resolve().parent.parent

# Primary-source verified SPDX licenses for every third-party package in uv.lock
# (see docs/research/upstream-licenses.md and wheel .dist-info/LICENSE inspection).
# Weak copyleft (LGPL-3.0-only, MPL-2.0) is permitted and disclosed in LICENSE.md;
# strong copyleft (GPL/AGPL) is strictly forbidden anywhere in uv.lock.
_AUDITED_LOCK_LICENSES: dict[str, str] = {
    # Default runtime dependencies (uv sync)
    "anyio": "MIT",
    "cached-property": "BSD-3-Clause",
    "certifi": "MPL-2.0",
    "chevron": "MIT",
    "click": "BSD-3-Clause",
    "frozendict": "LGPL-3.0-only",
    "ftfy": "Apache-2.0",
    "genanki": "MIT",
    "h11": "MIT",
    "httpcore": "BSD-3-Clause",
    "httpx": "BSD-3-Clause",
    "idna": "BSD-3-Clause",
    "langcodes": "MIT",
    "locate": "MIT",  # Wheel LICENSE is verbatim MIT; PyPI classifier is erroneous
    "markdown-it-py": "MIT",
    "mdurl": "MIT",
    "msgpack": "Apache-2.0",
    "pygments": "BSD-2-Clause",
    "pyyaml": "MIT",
    "regex": "Apache-2.0 AND CNRI-Python",
    "rich": "MIT",
    "typing-extensions": "PSF-2.0",
    "wcwidth": "MIT",
    "wordfreq": "Apache-2.0",  # Code Apache-2.0; bundled frequency data CC-BY-SA-4.0
    # Dev dependencies (uv sync --dev)
    "coverage": "Apache-2.0",
    "iniconfig": "MIT",
    "packaging": "Apache-2.0 OR BSD-2-Clause",
    "pluggy": "MIT",
    "pytest": "MIT",
    "pytest-cov": "MIT",
    "ruff": "MIT",
    # Release audio extra (uv sync --extra qwen3)
    "annotated-doc": "MIT",
    "annotated-types": "MIT",
    "cffi": "MIT-0",
    "charset-normalizer": "MIT",
    "colorama": "BSD-3-Clause",
    "filelock": "MIT",
    "fsspec": "BSD-3-Clause",
    "hf-xet": "Apache-2.0",
    "httpcore2": "BSD-3-Clause",
    "httpx2": "BSD-3-Clause",
    "httpx2-jsfetch": "BSD-3-Clause",
    "huggingface-hub": "Apache-2.0",
    "jinja2": "BSD-3-Clause",
    "kernels": "Apache-2.0",
    "markupsafe": "BSD-3-Clause",
    "miniaudio": "MIT",
    "mlx": "MIT",
    "mlx-audio": "MIT",
    "mlx-metal": "MIT",
    "numpy": "BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0",
    "pycparser": "BSD-3-Clause",
    "pydantic": "MIT",
    "pydantic-core": "MIT",
    "requests": "Apache-2.0",
    "safetensors": "Apache-2.0",
    "scipy": "BSD-3-Clause",
    "sentencepiece": "Apache-2.0",
    "shellingham": "ISC",
    "sounddevice": "MIT",
    "tokenizers": "Apache-2.0",
    "tomlkit": "MIT",
    "tqdm": "MPL-2.0 AND MIT",
    "transformers": "Apache-2.0",
    "truststore": "MIT",
    "typer": "MIT",
    "typing-inspection": "MIT",
    "urllib3": "MIT",
}

# Matches strong copyleft GPL / AGPL tokens while NOT matching LGPL (weak copyleft).
_STRONG_COPYLEFT_RE = re.compile(r"(?<![A-Za-z])(?:A?GPL)(?:[-_\s]|\b)", re.IGNORECASE)


def _normalize_pkg_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def test_pyproject_dependencies_and_extras() -> None:
    """PyYAML is a direct dep, dev tools are configured, qwen3 stays, and piper extra is gone."""
    pyproject = tomllib.loads(
        (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    )

    direct_deps = {
        _normalize_pkg_name(re.split(r"[<>=!~;\s\[]", dep, maxsplit=1)[0])
        for dep in pyproject["project"]["dependencies"]
    }
    assert "pyyaml" in direct_deps, "PyYAML must be declared in [project].dependencies"

    dev_deps = {
        _normalize_pkg_name(re.split(r"[<>=!~;\s\[]", dep, maxsplit=1)[0])
        for dep in pyproject.get("dependency-groups", {}).get("dev", [])
    }
    assert {"pytest", "pytest-cov", "ruff"}.issubset(dev_deps)

    extras = pyproject["project"].get("optional-dependencies", {})
    assert "qwen3" in extras, "qwen3 optional extra must remain intact"
    assert "piper" not in extras, "piper optional extra must be completely removed"
    for extra_name, reqs in extras.items():
        for req in reqs:
            assert "piper" not in req.lower(), (
                f"piper dependency found in extra {extra_name!r}: {req}"
            )


def test_uv_lock_zero_gpl_agpl_and_locate_mit_wheel() -> None:
    """Every package across all extras in uv.lock is GPL/AGPL-free, and locate==1.1.1 wheel LICENSE is MIT."""
    lock_data = tomllib.loads((REPO_ROOT / "uv.lock").read_text(encoding="utf-8"))
    packages = lock_data.get("package", [])
    assert packages, "uv.lock must contain resolved packages"

    unaudited: list[str] = []
    strong_copyleft: list[str] = []
    for pkg in packages:
        name = _normalize_pkg_name(pkg["name"])
        if name == "anki-german":
            provides = pkg.get("metadata", {}).get("provides-extras", [])
            assert "piper" not in provides, (
                "anki-german must not provide a piper extra in uv.lock"
            )
            assert "qwen3" in provides, (
                "anki-german must still provide the qwen3 extra in uv.lock"
            )
            continue

        assert "piper" not in name, f"Forbidden Piper package in uv.lock: {name}"
        if name not in _AUDITED_LOCK_LICENSES:
            unaudited.append(f"{name}=={pkg.get('version', '?')}")
            continue
        spdx = _AUDITED_LOCK_LICENSES[name]
        if _STRONG_COPYLEFT_RE.search(spdx):
            strong_copyleft.append(f"{name} ({spdx})")

    assert not unaudited, (
        f"Unaudited packages in uv.lock (verify upstream license before adding): {unaudited}"
    )
    assert not strong_copyleft, (
        f"Strong-copyleft GPL/AGPL packages found in uv.lock: {strong_copyleft}"
    )

    # Verify installed wheel metadata for every package in the active environment
    for dist in importlib_metadata.distributions():
        name = _normalize_pkg_name(dist.metadata["Name"])
        if name == "anki-german":
            continue
        if name == "locate":
            assert dist.version == "1.1.1"
            license_text = dist.read_text("LICENSE") or ""
            assert "MIT License" in license_text, (
                "locate==1.1.1 wheel LICENSE must be verbatim MIT"
            )
            assert "Permission is hereby granted, free of charge" in license_text
            assert not _STRONG_COPYLEFT_RE.search(license_text)
            continue

        lic_expr = dist.metadata.get("License-Expression") or ""
        lic_field = dist.metadata.get("License") or ""
        classifiers = [
            c for c in dist.metadata.get_all("Classifier", []) if "License" in c
        ]
        combined = "\n".join([lic_expr, lic_field, *classifiers])
        assert not _STRONG_COPYLEFT_RE.search(combined), (
            f"Installed distribution {name}=={dist.version} has strong-copyleft license metadata: {combined!r}"
        )


def _tracked_text_files() -> list[Path]:
    """Return git-tracked text files (excluding binary assets)."""
    proc = subprocess.run(
        ["git", "ls-files"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    binary_exts = {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".ico",
        ".mp3",
        ".wav",
        ".apkg",
        ".gz",
        ".db",
        ".onnx",
    }
    paths: list[Path] = []
    for rel in proc.stdout.splitlines():
        if not rel:
            continue
        p = REPO_ROOT / rel
        if p.is_file() and p.suffix.lower() not in binary_exts:
            paths.append(p)
    return paths


def test_cli_audio_and_packaging_use_qwen3_without_piper() -> None:
    """Qwen3-TTS is the sole audio backend; Piper symbols and CLI options are removed."""
    for removed_symbol in (
        "DEFAULT_VOICE_PATH",
        "_import_piper_voice",
        "_synthesize_pcm_bytes",
        "calibrate_voice_gain",
        "generate_audio_batch",
    ):
        assert not hasattr(audio, removed_symbol), (
            f"Piper symbol {removed_symbol} must be removed from audio.py"
        )

    assert audio.audio_filename("word", "das Haus.") == audio.audio_filename(
        "word", "das Haus.", voice_id=audio.DEFAULT_QWEN3_VOICE_ID
    )

    runner = CliRunner()
    gen_res = runner.invoke(cli_main, ["generate-audio", "--help"])
    assert gen_res.exit_code == 0, gen_res.output
    gen_help = gen_res.output
    assert "piper" not in gen_help.lower()
    assert "--backend" not in gen_help
    assert "--workers" not in gen_help
    assert "--voice " not in gen_help
    assert "qwen3" in gen_help.lower()

    pkg_res = runner.invoke(cli_main, ["package-apkg", "--help"])
    assert pkg_res.exit_code == 0, pkg_res.output
    pkg_help = pkg_res.output
    assert "piper" not in pkg_help.lower()
    assert "--voice " not in pkg_help

    # Verify click option defaults directly on commands
    gen_cmd = cli_main.commands["generate-audio"]
    gen_params = {p.name: p for p in gen_cmd.params}
    assert gen_params["audio_dir"].default == audio.DEFAULT_QWEN3_AUDIO_DIR
    assert gen_params["voice_id"].default == audio.DEFAULT_QWEN3_VOICE_ID

    pkg_cmd = cli_main.commands["package-apkg"]
    pkg_params = {p.name: p for p in pkg_cmd.params}
    assert pkg_params["audio_dir"].default == audio.DEFAULT_QWEN3_AUDIO_DIR
    assert pkg_params["voice_id"].default == audio.DEFAULT_QWEN3_VOICE_ID


def test_zero_piper_references_in_tracked_files() -> None:
    """No tracked code, lockfile, legal notice, or documentation references Piper or Thorsten-Voice."""
    banned_re = re.compile(r"piper|thorsten[-_]voice|thorsten_scratch", re.IGNORECASE)
    hits: list[str] = []
    for path in _tracked_text_files():
        rel = path.relative_to(REPO_ROOT).as_posix()
        if rel == "tests/test_hygiene.py" or rel.startswith("docs/audit/"):
            continue
        for lineno, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), start=1
        ):
            if rel == "docs/REQUIREMENTS.md" and line.startswith("| `REQ-LIC-04` |"):
                continue
            if banned_re.search(line):
                hits.append(f"{rel}:{lineno}: {line.strip()}")
    assert not hits, "Found forbidden Piper references:\n" + "\n".join(hits)


def test_zero_stale_repo_urls_in_tracked_files() -> None:
    """All tracked files reference wblakecaldwell/anki-german-roots-first with zero stale repo URLs."""
    stale_slug_re = re.compile(r"wblakecaldwell/anki-german(?![-/]roots-first)\b")
    hits: list[str] = []
    for path in _tracked_text_files():
        rel = path.relative_to(REPO_ROOT).as_posix()
        if rel == "tests/test_hygiene.py" or rel.startswith("docs/audit/"):
            continue
        for lineno, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), start=1
        ):
            if rel == "docs/REQUIREMENTS.md" and line.startswith("| `REQ-LIC-06` |"):
                continue
            if stale_slug_re.search(line):
                hits.append(f"{rel}:{lineno}: {line.strip()}")
    assert not hits, "Found stale repository URLs:\n" + "\n".join(hits)


def test_ticket_11_legal_and_attribution_docs() -> None:
    """LICENSE.md, NOTICE.md, and ATTRIBUTION.md include all Ticket #11 legal/attribution updates."""
    license_text = (REPO_ROOT / "LICENSE.md").read_text(encoding="utf-8")
    # 1. LICENSE.md includes deck/ YAML in CC BY-SA 4.0 scope
    assert "deck/" in license_text
    assert "deck/cards/*.yaml" in license_text
    assert "deck/order.yaml" in license_text
    # 2. LICENSE.md lists tqdm alongside frozendict and certifi in weak-copyleft disclosure
    assert "frozendict" in license_text and "LGPL-3.0-only" in license_text
    assert "certifi" in license_text and "MPL-2.0" in license_text
    assert "tqdm" in license_text and "MPL-2.0 AND MIT" in license_text
    # Cross-references NOTICE.md for wordfreq sub-sources
    assert "NOTICE.md" in license_text

    # 3. NOTICE.md matches upstream rspeer/wordfreq NOTICE.md verbatim (Twitter post-sale clause)
    notice_text = (REPO_ROOT / "NOTICE.md").read_text(encoding="utf-8")
    assert (
        "it does not display or republish any Twitter content, "
        "and does not contain any content from after Twitter's sale."
    ) in notice_text
    for required_source in (
        "English Wiktionary",
        "Kaikki.org",
        "wordfreq",
        "SUBTLEX-DE",
        "OpenSubtitles",
        "Google Books Ngrams",
        "http://books.google.com/ngrams",
        "Leipzig Corpora Collection",
        "Qwen3-TTS",
        "gemma-4-31b-it",
    ):
        assert required_source in notice_text, (
            f"Missing {required_source!r} in NOTICE.md"
        )

    # ATTRIBUTION.md includes all 8 upstream sources with links and zero Piper entries
    attrib_text = (REPO_ROOT / "ATTRIBUTION.md").read_text(encoding="utf-8")
    for required_source in (
        "https://en.wiktionary.org/",
        "https://kaikki.org/dictionary/German/",
        "https://github.com/rspeer/wordfreq",
        "http://crr.ugent.be/programs-data/subtitle-frequencies",
        "http://www.opensubtitles.org/",
        "http://books.google.com/ngrams",
        "https://wortschatz.uni-leipzig.de/en/download/German",
        "https://huggingface.co/Qwen",
        "https://huggingface.co/google/gemma-4-31B-it",
    ):
        assert required_source in attrib_text, (
            f"Missing link {required_source!r} in ATTRIBUTION.md"
        )


def test_export_apkg_legal_metadata_and_no_card_footers() -> None:
    """Deck description uses roots-first URLs and clickable Ngrams link; per-card .source-line footers are removed."""
    desc = export_apkg._build_deck_description(
        "German 5000: Roots First", audio.DEFAULT_QWEN3_VOICE_ID
    )

    # 4. Updated repo URLs (zero stale wblakecaldwell/anki-german links)
    assert (
        "https://github.com/wblakecaldwell/anki-german-roots-first/blob/main/LICENSE.md"
        in desc
    )
    assert (
        "https://github.com/wblakecaldwell/anki-german-roots-first/blob/main/NOTICE.md"
        in desc
    )
    assert not re.search(r"wblakecaldwell/anki-german(?![-/]roots-first)\b", desc)

    # 5. Clickable Google Books Ngrams link + Gemma 4 link
    assert '<a href="http://books.google.com/ngrams">Google Books Ngrams</a>' in desc
    assert (
        '<a href="https://huggingface.co/google/gemma-4-31B-it"><code>gemma-4-31b-it</code></a>'
        in desc
    )

    # All 8 required upstream attributions in .apkg deck description
    for required_source in (
        "English Wiktionary",
        "Kaikki.org",
        "wordfreq",
        "SUBTLEX-DE",
        "OpenSubtitles",
        "Google Books Ngrams",
        "Leipzig Corpora Collection",
        "Qwen3-TTS",
        "gemma-4-31b-it",
    ):
        assert required_source in desc, (
            f"Missing {required_source!r} in .apkg deck description"
        )

    # Per-card .source-line footers removed completely per Ticket #11 & REQ-LIC-05
    assert not hasattr(export_apkg, "_build_source_line_html")
    assert "source-line" not in export_apkg._CARD_CSS
    assert "source-line" not in export_apkg._build_recog_afmt()
    assert "source-line" not in export_apkg._build_prod_afmt()


def test_requirements_spec_v1_amendments() -> None:
    """All 7 locked v1.0 amendments from REMEDIATION_SPEC.md §3 are present in docs/REQUIREMENTS.md."""
    req_lines: dict[str, str] = {}
    for line in (
        (REPO_ROOT / "docs" / "REQUIREMENTS.md")
        .read_text(encoding="utf-8")
        .splitlines()
    ):
        m = re.match(r"^\|\s*`(REQ-[A-Z]+-\d+)`\s*\|", line)
        if m:
            req_lines[m.group(1)] = line

    # 1. REQ-VOC-02: 5 major countries/continents carve-out + bans
    voc02 = req_lines["REQ-VOC-02"]
    for tok in (
        "Deutschland",
        "Österreich",
        "die Schweiz",
        "Europa",
        "Amerika",
        "cities",
        "brands",
        "demonyms",
    ):
        assert tok in voc02, f"REQ-VOC-02 missing {tok!r}"

    # 2. REQ-VOC-09: excludes sexual-violence and self-harm headwords
    voc09 = req_lines["REQ-VOC-09"]
    for tok in ("Vergewaltigung", "Selbstmord", "Classroom-Safe (PG)"):
        assert tok in voc09, f"REQ-VOC-09 missing {tok!r}"

    # 3. REQ-ROOT-11: Option A sign-off with Consensus Diagnosis + order_sha256
    root11 = req_lines["REQ-ROOT-11"]
    for tok in (
        "Consensus Diagnosis",
        "Added Roots",
        "#0001",
        "#0300",
        "order_sha256",
        "verify-release",
    ):
        assert tok in root11, f"REQ-ROOT-11 missing {tok!r}"

    # 4. REQ-CODE-07: zero GPL/AGPL across entire uv.lock + locate==1.1.1 wheel LICENSE
    code07 = req_lines["REQ-CODE-07"]
    for tok in ("uv.lock", "GPL/AGPL", "locate==1.1.1", "MIT"):
        assert tok in code07, f"REQ-CODE-07 missing {tok!r}"
    assert "default-install GPL" not in code07

    # 5. REQ-CODE-08: commit-pinned local-hardware-verify on every PR (Tier 0/1/2 + sticky comment)
    code08 = req_lines["REQ-CODE-08"]
    for tok in (
        "verify-pr",
        "Every PR",
        "Tier 0",
        "Tier 1",
        "Tier 2",
        "--allow-code-changes",
        "sticky",
    ):
        assert tok in code08, f"REQ-CODE-08 missing {tok!r}"

    # 6. REQ-LIC-04: complete Piper removal; Qwen3-TTS sole built-in backend
    lic04 = req_lines["REQ-LIC-04"]
    for tok in (
        "Qwen3-TTS-12Hz-1.7B",
        "sole built-in TTS backend",
        "--extra piper",
        "piper-tts",
    ):
        assert tok in lic04, f"REQ-LIC-04 missing {tok!r}"
    assert "may remain" not in lic04

    # 7. REQ-LIC-05: no per-card .source-line footers; 8 sources with links in NOTICE, ATTRIBUTION, .apkg desc
    lic05 = req_lines["REQ-LIC-05"]
    for tok in (
        ".source-line",
        "NOTICE.md",
        "ATTRIBUTION.md",
        "LICENSE.md",
        "deck description",
    ):
        assert tok in lic05, f"REQ-LIC-05 missing {tok!r}"
    assert "and card footers" not in lic05
