"""Offline repository hygiene, licensing, and spec-baseline tests."""

from __future__ import annotations

import ast
import importlib.metadata as importlib_metadata
import re
import subprocess
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

import yaml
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
_STRONG_COPYLEFT_RE = re.compile(
    r"(?<![A-Za-z])(?:A?GPL)(?:v?\d|[-_\s]|\b)", re.IGNORECASE
)
_GNU_GPL_FULL_RE = re.compile(
    r"GNU\s+(?:Affero\s+)?General\s+Public\s+License", re.IGNORECASE
)
_GCC_EXCEPTION_RE = re.compile(
    r"GPL(?:[-_\s]*\d(?:\.\d)?)?[-_\s]*with[-_\s]*GCC[-_\s]*exception|"
    r"GCC\s+Runtime\s+Library\s+Exception",
    re.IGNORECASE,
)


def _normalize_pkg_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _has_strong_copyleft_metadata(
    *,
    lic_expr: str,
    lic_field: str,
    classifiers: list[str],
) -> bool:
    """Return True if wheel metadata indicates a strong-copyleft (GPL/AGPL) license.

    When PEP 639 ``License-Expression`` is present, it is the authoritative SPDX
    expression; long multi-line ``License:`` payloads (e.g. SciPy's bundled
    ``LICENSES_bundled.txt`` referencing LGPL-2.1 or GCC runtime exceptions) are
    only scanned when ``License-Expression`` is absent and after removing
    ``GPL-...-with-GCC-exception`` clauses.
    """
    authoritative = "\n".join([lic_expr, *classifiers])
    if _STRONG_COPYLEFT_RE.search(authoritative) or _GNU_GPL_FULL_RE.search(
        authoritative
    ):
        return True

    if lic_expr.strip():
        return False

    # Legacy packages without PEP 639 License-Expression:
    # If classifiers explicitly declare a non-copyleft OSI license AND License: is
    # a multi-line full bundled license text (e.g. scipy's BSD-3-Clause + bundled
    # LGPL/GCC-exception notices), inspect only the package's own top license header
    # (before bundled third-party sections) plus sanitized text.
    cleaned_field = _GCC_EXCEPTION_RE.sub("", lic_field)
    if (
        len(cleaned_field) > 400
        and any("BSD License" in c or "MIT License" in c for c in classifiers)
        and re.search(
            r"\b(?:BSD-3-Clause|BSD License|MIT License)\b|"
            r"Redistribution and use in source and binary forms",
            cleaned_field[:400],
            re.IGNORECASE,
        )
    ):
        return bool(
            _STRONG_COPYLEFT_RE.search(cleaned_field[:400])
            or _GNU_GPL_FULL_RE.search(cleaned_field[:400])
        )

    return bool(
        _STRONG_COPYLEFT_RE.search(cleaned_field)
        or _GNU_GPL_FULL_RE.search(cleaned_field)
    )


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
        assert not _has_strong_copyleft_metadata(
            lic_expr=lic_expr,
            lic_field=lic_field,
            classifiers=classifiers,
        ), (
            f"Installed distribution {name}=={dist.version} has strong-copyleft "
            f"license metadata: expr={lic_expr!r} classifiers={classifiers!r}"
        )


def test_strong_copyleft_metadata_handles_lgpl_and_scipy_bundled_text() -> None:
    """GPL/AGPL are rejected while LGPL and SciPy's BSD-3-Clause bundled notices pass."""
    # Strong copyleft MUST fail
    assert _has_strong_copyleft_metadata(
        lic_expr="GPL-3.0-or-later", lic_field="", classifiers=[]
    )
    assert _has_strong_copyleft_metadata(
        lic_expr="AGPL-3.0-only", lic_field="", classifiers=[]
    )
    assert _has_strong_copyleft_metadata(
        lic_expr="",
        lic_field="",
        classifiers=[
            "License :: OSI Approved :: GNU General Public License v3 (GPLv3)"
        ],
    )
    assert _has_strong_copyleft_metadata(lic_expr="", lic_field="GPLv3", classifiers=[])
    # Weak copyleft LGPL MUST pass
    assert not _has_strong_copyleft_metadata(
        lic_expr="LGPL-2.1-only", lic_field="", classifiers=[]
    )
    assert not _has_strong_copyleft_metadata(
        lic_expr="LGPL-3.0-only",
        lic_field="",
        classifiers=[
            "License :: OSI Approved :: GNU Lesser General Public License v3 (LGPLv3)"
        ],
    )
    # SciPy PEP 639 License-Expression: BSD-3-Clause with bundled LGPL/GCC-exception text
    scipy_bundled = (
        "Copyright (c) 2001-2002 Enthought, Inc. BSD-3-Clause License.\n"
        + ("Permissive BSD license text. " * 20)
        + "\nBundled third-party notices: LGPL-2.1 and GPL-3.0-with-GCC-exception."
    )
    assert not _has_strong_copyleft_metadata(
        lic_expr="BSD-3-Clause",
        lic_field=scipy_bundled,
        classifiers=["License :: OSI Approved :: BSD License"],
    )
    # SciPy legacy METADATA without License-Expression (BSD header + long bundled text)
    assert not _has_strong_copyleft_metadata(
        lic_expr="",
        lic_field=scipy_bundled,
        classifiers=["License :: OSI Approved :: BSD License"],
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
    assert "Zipf >= 3.0" not in notice_text
    assert "case-preserving folded lemma rank `<= 15,000`" in notice_text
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
    assert "110,803" in attrib_text
    assert "110,801" not in attrib_text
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
        "mnemonics.py",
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


def _split_gfm_table_row(line: str) -> list[str]:
    """Split a GFM table row on unescaped pipes (even inside backticks, per GFM spec)."""
    s = line.strip()
    s = s.removeprefix("|")
    if s.endswith("|") and not (
        len(s) >= 2 and s[-2] == "\\" and (len(s) < 3 or s[-3] != "\\")
    ):
        s = s[:-1]
    cells: list[str] = []
    buf: list[str] = []
    i = 0
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s) and s[i + 1] == "|":
            buf.append("|")
            i += 2
        elif s[i] == "|":
            cells.append("".join(buf))
            buf = []
            i += 1
        else:
            buf.append(s[i])
            i += 1
    cells.append("".join(buf))
    return cells


def _gfm_heading_anchors(text: str) -> set[str]:
    """Compute GitHub Flavored Markdown heading anchors for a Markdown document."""
    anchors: set[str] = set()
    counts: dict[str, int] = {}
    in_fence = False
    for line in text.splitlines():
        if re.match(r"^\s*(?:```|~~~)", line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = re.match(r"^#{1,6}\s+(.+?)\s*#*\s*$", line)
        if not m:
            continue
        heading = m.group(1)
        # Strip Markdown links [label](url) -> label and inline emphasis/code delimiters
        heading = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", heading)
        heading = heading.replace("`", "").replace("**", "").replace("*", "")
        slug = heading.strip().lower()
        slug = re.sub(r"[^\w\s-]", "", slug)
        slug = re.sub(r"\s", "-", slug)
        idx = counts.get(slug, 0)
        counts[slug] = idx + 1
        anchors.add(slug if idx == 0 else f"{slug}-{idx}")
    return anchors


def test_markdown_tables_and_local_links_valid() -> None:
    """All GFM Markdown tables have consistent column counts and all local image/doc links and anchors exist."""
    adr_rels = sorted(
        p.relative_to(REPO_ROOT).as_posix()
        for p in (REPO_ROOT / "docs" / "adr").glob("*.md")
    )
    assert "docs/adr/0003-local-cross-model-eval-framework.md" in adr_rels
    assert "docs/adr/0004-multi-lane-memory-hooks.md" in adr_rels
    doc_rels = [
        "README.md",
        "AGENTS.md",
        "docs/STUDY_GUIDE.md",
        "docs/ROOT_ORDER.md",
        "docs/TECHNICAL.md",
        "docs/REQUIREMENTS.md",
        "docs/agents/eval-workflow.md",
        "GLOSSARY.md",
        *adr_rels,
    ]
    link_re = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
    broken_tables: list[str] = []
    broken_links: list[str] = []
    anchor_cache: dict[Path, set[str]] = {}

    def _anchors_for(target_file: Path) -> set[str]:
        if target_file not in anchor_cache:
            anchor_cache[target_file] = _gfm_heading_anchors(
                target_file.read_text(encoding="utf-8")
            )
        return anchor_cache[target_file]

    for rel in doc_rels:
        path = REPO_ROOT / rel
        assert path.is_file(), f"Missing doc: {rel}"
        lines = path.read_text(encoding="utf-8").splitlines()
        in_fence = False
        expected_cols: int | None = None
        for idx, line in enumerate(lines, start=1):
            if re.match(r"^\s*(?:```|~~~)", line):
                in_fence = not in_fence
                expected_cols = None
                continue
            if in_fence:
                continue

            stripped = line.strip()
            if stripped.startswith("|") and "|" in stripped[1:]:
                cols = len(_split_gfm_table_row(stripped))
                if expected_cols is None:
                    if (
                        idx < len(lines)
                        and re.match(r"^\s*\|[\s:\-|]+\|\s*$", lines[idx])
                        and "-" in lines[idx]
                    ):
                        expected_cols = cols
                elif cols != expected_cols:
                    broken_tables.append(
                        f"{rel}:{idx} expected {expected_cols} cols, got {cols}"
                    )
            else:
                expected_cols = None

            line_no_code = re.sub(r"``[^`]*``|`[^`]*`", "", line)
            for lm in link_re.finditer(line_no_code):
                target = lm.group(1)
                if target.startswith(("http://", "https://", "mailto:")):
                    continue
                if target.startswith("#"):
                    fragment = target[1:]
                    if fragment not in _anchors_for(path.resolve()):
                        broken_links.append(f"{rel}:{idx} -> {target} (missing anchor)")
                    continue
                path_part, _, fragment = target.partition("#")
                resolved = (path.parent / path_part).resolve()
                if not resolved.exists():
                    broken_links.append(f"{rel}:{idx} -> {target}")
                elif (
                    fragment
                    and resolved.is_file()
                    and resolved.suffix.lower() == ".md"
                    and fragment not in _anchors_for(resolved)
                ):
                    broken_links.append(
                        f"{rel}:{idx} -> {target} (missing anchor #{fragment})"
                    )

    assert not broken_tables, "Broken GFM tables:\n" + "\n".join(broken_tables)
    assert not broken_links, "Broken local Markdown links:\n" + "\n".join(broken_links)


def test_learner_docs_zero_internal_jargon_leaks() -> None:
    """Learner docs (README.md, docs/STUDY_GUIDE.md, docs/ROOT_ORDER.md) contain zero internal pipeline/DB/model jargon."""
    leak_patterns: dict[str, re.Pattern[str]] = {
        "wordfreq_pkg": re.compile(r"`?wordfreq`?"),
        "zipf_threshold": re.compile(r"\bZipf\b", re.IGNORECASE),
        "qa_gate_jargon": re.compile(
            r"verbatim Wiktionary quote verification|Unverified etymology stories",
            re.IGNORECASE,
        ),
        "tts_model_internals": re.compile(r"Qwen3-TTS(?:\s+1\.7B)?|0\.80x"),
        "sqlite_due_column": re.compile(r"\bdue\s*=\s*1\.\.\d+"),
        "internal_pipeline_jargon": re.compile(
            r"\b(?:canonical_key|SQLite|YAML|Kaikki|MLX|Wiktionary DB)\b|"
            r"\bDAG\b|\btopological\b",
        ),
    }
    hits: list[str] = []
    for rel in ("README.md", "docs/STUDY_GUIDE.md", "docs/ROOT_ORDER.md"):
        for lineno, line in enumerate(
            (REPO_ROOT / rel).read_text(encoding="utf-8").splitlines(), start=1
        ):
            for cat, pat in leak_patterns.items():
                if pat.search(line):
                    hits.append(f"{rel}:{lineno} [{cat}]: {line.strip()}")
    assert not hits, "Learner doc internal-jargon leaks found:\n" + "\n".join(hits)


def test_compound_wall_svg_matches_deck_order_and_clearance() -> None:
    """docs/compound_wall.svg plots all 5,141 cards (11 Panel 2 bars), exact counts, and >= 10 px clearance."""
    svg_path = REPO_ROOT / "docs" / "compound_wall.svg"
    svg_text = svg_path.read_text(encoding="utf-8")
    root = ET.fromstring(svg_text)
    ns = {"svg": "http://www.w3.org/2000/svg"}

    # Load ground truth from deck/order.yaml + deck/cards/*.yaml
    order_doc = yaml.safe_load(
        (REPO_ROOT / "deck" / "order.yaml").read_text(encoding="utf-8")
    )
    order_items = order_doc["order"]
    cards: dict[str, dict] = {}
    for p in sorted((REPO_ROOT / "deck" / "cards").glob("*.yaml")):
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        cards.update(data.get("cards", data))

    expected_after_total = sum(1 for c in cards.values() if c.get("parts"))
    expected_after_amber = sum(
        1
        for c in cards.values()
        if any(part.get("role") == "excluded" for part in (c.get("parts") or []))
    )

    # Verify wall highlight fixed off-by-one (#501–#1,500)
    assert "THE WALL (#501–#1,500)" in svg_text, (
        "Wall highlight must be labeled THE WALL (#501–#1,500)"
    )
    assert "THE WALL (#500" not in svg_text

    # Verify exact v1.0 legend/callout counts
    assert "257 roots moved up · 141 added" in svg_text
    assert "403" in svg_text
    assert str(expected_after_amber) in svg_text

    # Verify Panel 2 includes 11 bars (no truncation of #5,001..#5,141)
    p1_bars: set[float] = set()
    p2_bars: set[float] = set()
    callout_rect: tuple[float, float, float, float] | None = None
    bar_rects: list[tuple[float, float, float]] = []

    for rect in root.findall(".//svg:rect", ns):
        fill = rect.attrib.get("fill", "")
        x = float(rect.attrib.get("x", "0"))
        y = float(rect.attrib.get("y", "0"))
        w = float(rect.attrib.get("width", "0"))
        h = float(rect.attrib.get("height", "0"))
        if fill == "#ffffff" and x >= 500:
            callout_rect = (x, y, x + w, y + h)
        if fill in {"#059669", "#d97706", "#d92b1e"} and 15.0 <= w <= 35.0 and h > 0:
            bar_rects.append((x, y, w))
            if x < 500:
                p1_bars.add(round(x, 1))
            else:
                p2_bars.add(round(x, 1))

    assert len(p1_bars) == 10, f"Expected 10 Panel 1 bars, found {len(p1_bars)}"
    assert len(p2_bars) == 11, (
        f"Expected 11 Panel 2 bars (including #5,001..#{len(order_items)} tail), found {len(p2_bars)}"
    )

    # Verify Panel 2 callout vertical clearance >= 10 px over every bar under it
    assert callout_rect is not None, "Missing Panel 2 callout box"
    cx1, _, cx2, cy2 = callout_rect
    clearances = [
        y - cy2 for (bx, y, bw) in bar_rects if (bx + bw) >= cx1 and bx <= cx2
    ]
    assert clearances, "No bars found beneath Panel 2 callout box"
    assert min(clearances) >= 10.0, (
        f"Panel 2 callout clearance {min(clearances):.2f}px < 10.0px"
    )

    # Verify Panel 2 plotted count matches expected_after_total via data-count attributes
    p2_data_counts = [
        int(rect.attrib["data-count"])
        for rect in root.findall(".//svg:rect", ns)
        if "data-count" in rect.attrib and float(rect.attrib.get("x", "0")) >= 500
    ]
    assert sum(p2_data_counts) == expected_after_total, (
        f"Panel 2 bar sum {sum(p2_data_counts)} != expected {expected_after_total}"
    )


def test_developer_docs_zero_glossary_avoid_drift() -> None:
    """Developer & Auditor docs (docs/TECHNICAL.md, docs/adr/*.md) contain zero GLOSSARY.md _Avoid_ terms."""
    glossary_text = (REPO_ROOT / "GLOSSARY.md").read_text(encoding="utf-8")
    avoid_terms: list[str] = []
    for line in glossary_text.splitlines():
        m = re.match(r"^_Avoid_:\s*(.+)$", line.strip())
        if m:
            for term in m.group(1).split(","):
                t = term.strip()
                if t:
                    avoid_terms.append(t)
    assert avoid_terms, "GLOSSARY.md must define _Avoid_ terms"

    compiled: list[tuple[str, re.Pattern[str]]] = []
    for term in sorted(avoid_terms, key=len, reverse=True):
        esc = re.escape(term).replace(r"\ ", r"[\s-]+")
        suffix = "" if term.lower() in {"buffer", "spacing"} else "s?"
        compiled.append((term, re.compile(rf"\b{esc}{suffix}\b", re.IGNORECASE)))

    hits: list[str] = []
    adr_rels = sorted(
        p.relative_to(REPO_ROOT).as_posix()
        for p in (REPO_ROOT / "docs" / "adr").glob("*.md")
    )
    assert "docs/adr/0003-local-cross-model-eval-framework.md" in adr_rels
    assert "docs/adr/0004-multi-lane-memory-hooks.md" in adr_rels
    dev_docs = [
        "AGENTS.md",
        "docs/TECHNICAL.md",
        "docs/agents/eval-workflow.md",
        *adr_rels,
    ]
    for rel in dev_docs:
        fence_lang: str | None = None
        for lineno, line in enumerate(
            (REPO_ROOT / rel).read_text(encoding="utf-8").splitlines(), start=1
        ):
            fm = re.match(r"^\s*(?:```|~~~)\s*(\w*)", line)
            if fm:
                fence_lang = (
                    None if fence_lang is not None else (fm.group(1).lower() or "plain")
                )
                continue
            if fence_lang is not None and fence_lang != "mermaid":
                continue
            # Strip inline code spans (CLI flags like `--lead-gap` or historical file names)
            scan_line = re.sub(r"`[^`]*`", "", line)
            occupied: list[tuple[int, int]] = []
            for term, pat in compiled:
                for m in pat.finditer(scan_line):
                    if (
                        term.lower() in {"gap", "buffer"}
                        and m.start() > 0
                        and scan_line[m.start() - 1] in "-_"
                    ):
                        continue
                    span = (m.start(), m.end())
                    if any(not (span[1] <= a or span[0] >= b) for a, b in occupied):
                        continue
                    occupied.append(span)
                    hits.append(
                        f"{rel}:{lineno}: _Avoid_ term {term!r} matched {m.group(0)!r} in: {line.strip()[:120]}"
                    )

    assert not hits, (
        "GLOSSARY.md _Avoid_ terminology drift in Developer & Auditor docs:\n"
        + "\n".join(hits)
    )


def test_developer_docs_hub_links_adr_status_and_valid_code_citations() -> None:
    """Developer docs include hub links, ADR status headers, v1.0 parity, and valid code citations."""
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    tech = (REPO_ROOT / "docs" / "TECHNICAL.md").read_text(encoding="utf-8")
    adr1 = (REPO_ROOT / "docs" / "adr" / "0001-yaml-source-of-truth.md").read_text(
        encoding="utf-8"
    )
    adr2 = (
        REPO_ROOT / "docs" / "adr" / "0002-strict-lead-time-and-a1-floor.md"
    ).read_text(encoding="utf-8")
    adr3 = (
        REPO_ROOT / "docs" / "adr" / "0003-local-cross-model-eval-framework.md"
    ).read_text(encoding="utf-8")
    adr4 = (REPO_ROOT / "docs" / "adr" / "0004-multi-lane-memory-hooks.md").read_text(
        encoding="utf-8"
    )
    eval_runbook = (REPO_ROOT / "docs" / "agents" / "eval-workflow.md").read_text(
        encoding="utf-8"
    )

    # Hub links (F10 + ADR-0003 / ADR-0004 / eval runbook)
    for token in ("docs/REQUIREMENTS.md", "GLOSSARY.md", "docs/adr/"):
        assert token in readme, f"README.md missing hub link {token!r}"
    for token in (
        "REQUIREMENTS.md",
        "GLOSSARY.md",
        "adr/",
        "adr/0003-local-cross-model-eval-framework.md",
        "adr/0004-multi-lane-memory-hooks.md",
        "agents/eval-workflow.md",
        "mnemonics.py::generate_mnemonics",
        "cli.py::generate_mnemonics_cmd",
        "store.py::update_card_hooks_in_store",
        "eval_engine.py::run_eval",
        "eval_judge.py::judge_eval_run",
        "eval_compare.py::promote_eval_run",
        "verify_pr.py::select_stratified_eval_smoke_items",
    ):
        assert token in tech, f"docs/TECHNICAL.md missing reference {token!r}"

    # ADR status headers (every ADR under docs/adr/*.md, with ADR-0003 & ADR-0004 Implemented)
    for adr_name, adr_text in (
        ("ADR-0001", adr1),
        ("ADR-0002", adr2),
        ("ADR-0003", adr3),
        ("ADR-0004", adr4),
    ):
        assert re.search(
            r"^\*\*Status:\*\*|^Status:", adr_text, re.IGNORECASE | re.MULTILINE
        ), f"{adr_name} missing Status header"
    assert re.search(r"^\*\*Status:\*\*\s*Implemented\b", adr3, re.MULTILINE), (
        "ADR-0003 must have Status: Implemented"
    )
    assert re.search(r"^\*\*Status:\*\*\s*Implemented\b", adr4, re.MULTILINE), (
        "ADR-0004 must have Status: Implemented"
    )

    # Local-AI eval runbook documents the three-lane Memory Hook eval & generation workflow
    for token in (
        "--lane grounded=mnemonic",
        "--lane vivid=hook_vivid",
        "--lane gender=hook_gender",
        "eval judge",
        "eval calibrate",
        "generate-mnemonics",
        "mnemonics.py",
    ):
        assert token in eval_runbook, (
            f"docs/agents/eval-workflow.md missing reference {token!r}"
        )

    # Zero stale pre-v1.0 contradictions in TECHNICAL.md
    assert "47–91" not in tech, "Stale pre-v1.0 47–91 lead-time range in TECHNICAL.md"
    assert "min_example_rate >= 98%" not in tech, (
        "Stale 98% verify-release slack in TECHNICAL.md"
    )
    assert "--overwrite-order" not in tech, (
        "Stale --overwrite-order flag in TECHNICAL.md (must use --order-out deck/order.yaml --force-update)"
    )
    assert "deck/cards/" in tech and "deck/order.yaml" in tech

    # Verify all module.py:line and module.py::symbol citations in TECHNICAL.md exist
    src_dir = REPO_ROOT / "src" / "anki_german"
    py_files = {p.name: p for p in src_dir.glob("*.py")}
    py_lines: dict[str, int] = {}
    py_symbols: dict[str, set[str]] = {}
    for name, p in py_files.items():
        source = p.read_text(encoding="utf-8")
        py_lines[name] = len(source.splitlines())
        tree = ast.parse(source)
        syms: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                syms.add(node.name)
            elif isinstance(node, ast.Assign):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        syms.add(t.id)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                syms.add(node.target.id)
        py_symbols[name] = syms

    bad_cites: list[str] = []
    line_cite_re = re.compile(r"\b([a-zA-Z0-9_]+\.py):(\d+)(?:[-–](\d+))?\b")
    sym_cite_re = re.compile(r"\b([a-zA-Z0-9_]+\.py)::([a-zA-Z_][a-zA-Z0-9_]*)\b")
    for lineno, line in enumerate(tech.splitlines(), start=1):
        for m in line_cite_re.finditer(line):
            fname, s, e = m.group(1), int(m.group(2)), int(m.group(3) or m.group(2))
            if fname in py_lines and (s < 1 or e > py_lines[fname] or s > e):
                bad_cites.append(
                    f"TECHNICAL.md:{lineno}: {m.group(0)} out of bounds (file has {py_lines[fname]} lines)"
                )
        for m in sym_cite_re.finditer(line):
            fname, sym = m.group(1), m.group(2)
            if fname not in py_symbols:
                bad_cites.append(f"TECHNICAL.md:{lineno}: unknown module {fname}")
            elif sym not in py_symbols[fname]:
                bad_cites.append(
                    f"TECHNICAL.md:{lineno}: symbol {sym!r} not found in {fname}"
                )
    assert not bad_cites, "Invalid code citations in docs/TECHNICAL.md:\n" + "\n".join(
        bad_cites
    )


def test_zero_prototype_css_classes_in_src() -> None:
    """Zero prototype CSS classes (.conj-table/.conj-extra/.pronoun/.form) emitted anywhere in src/anki_german/."""
    proto_css_re = re.compile(
        r"(?:\.(?:conj-table|conj-extra|pronoun|form)\b|"
        r"class=[\"'][^\"']*\b(?:conj-table|conj-extra|pronoun|form)\b)"
    )
    hits: list[str] = []
    for path in sorted((REPO_ROOT / "src" / "anki_german").glob("*.py")):
        rel = path.relative_to(REPO_ROOT).as_posix()
        for lineno, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), start=1
        ):
            # Allow verify.py's explicit negative-assertion regex & failure message checking their absence
            if rel == "src/anki_german/verify.py" and (
                "conj-table|conj-extra|pronoun|form" in line
                or "un-renamed prototype CSS classes" in line
            ):
                continue
            if proto_css_re.search(line):
                hits.append(f"{rel}:{lineno}: {line.strip()}")
    assert not hits, (
        "Prototype CSS class carryover found in src/anki_german/ (must use .gram-table/.gram-extra/.gram-label/.gram-val):\n"
        + "\n".join(hits)
    )


def test_root_order_doc_requirements_glossary_and_cross_links() -> None:
    """Ticket #28: REQ-DOC-01/05/06, GLOSSARY Promoted Root, README deep-links, and TECHNICAL workflow."""
    req_lines: dict[str, str] = {}
    for line in (
        (REPO_ROOT / "docs" / "REQUIREMENTS.md")
        .read_text(encoding="utf-8")
        .splitlines()
    ):
        m = re.match(r"^\|\s*`(REQ-[A-Z]+-\d+)`\s*\|", line)
        if m:
            req_lines[m.group(1)] = line

    # REQ-DOC-01 lists docs/ROOT_ORDER.md under Learners
    doc01 = req_lines["REQ-DOC-01"]
    assert "docs/ROOT_ORDER.md" in doc01

    # REQ-DOC-05 requires generated learner reference doc with canonical bolded glossary terms
    assert "REQ-DOC-05" in req_lines, "docs/REQUIREMENTS.md missing REQ-DOC-05"
    doc05 = req_lines["REQ-DOC-05"]
    for tok in (
        "docs/ROOT_ORDER.md",
        "**Promoted Root**",
        "**Added Root**",
        "**Core Entry**",
        "**Excluded Root**",
    ):
        assert tok in doc05, f"REQ-DOC-05 missing {tok!r}"

    # REQ-DOC-06 requires offline pytest exact parity check from Card Source and Deck Order
    assert "REQ-DOC-06" in req_lines, "docs/REQUIREMENTS.md missing REQ-DOC-06"
    doc06 = req_lines["REQ-DOC-06"]
    for tok in ("pytest", "docs/ROOT_ORDER.md", "**Card Source**", "**Deck Order**"):
        assert tok in doc06, f"REQ-DOC-06 missing {tok!r}"

    # GLOSSARY.md defines Promoted Root with canonical _Avoid_ terms and zero drift in REQUIREMENTS.md
    glossary = (REPO_ROOT / "GLOSSARY.md").read_text(encoding="utf-8")
    assert "**Promoted Root**:" in glossary
    assert "_Avoid_: Moved-up root, shifted root" in glossary
    req_text = (REPO_ROOT / "docs" / "REQUIREMENTS.md").read_text(encoding="utf-8")
    assert not re.search(
        r"\b(?:moved[\s-]+up|shifted)[\s-]+roots?\b", req_text, re.IGNORECASE
    )

    # README.md cross-links docs/ROOT_ORDER.md in top quick-links, 3 subsections, and bottom docs list
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    top_section = readme.split("---", 1)[0]
    assert "docs/ROOT_ORDER.md" in top_section, (
        "README.md top quick-links missing docs/ROOT_ORDER.md"
    )
    moved_section = readme.split("### Moving existing root words earlier", 1)[1].split(
        "### Adding missing modern roots", 1
    )[0]
    assert "docs/ROOT_ORDER.md#1-moved-existing-roots" in moved_section
    added_section = readme.split("### Adding missing modern roots", 1)[1].split(
        "## Why we exclude archaic and obscure roots", 1
    )[0]
    assert "docs/ROOT_ORDER.md#2-added-modern-roots" in added_section
    excluded_section = readme.split("## Why we exclude archaic and obscure roots", 1)[
        1
    ].split("## Additional deck features", 1)[0]
    assert "docs/ROOT_ORDER.md#4-excluded-roots" in excluded_section
    bottom_section = readme.split("## Documentation & licensing", 1)[1]
    assert "docs/ROOT_ORDER.md" in bottom_section

    # docs/TECHNICAL.md references ROOT_ORDER.md and generate-root-order-doc workflow
    tech = (REPO_ROOT / "docs" / "TECHNICAL.md").read_text(encoding="utf-8")
    assert "ROOT_ORDER.md" in tech
    assert "generate-root-order-doc" in tech
    assert "root_order_doc.py::render_root_order_doc" in tech
    assert "cli.py::generate_root_order_doc_cmd" in tech


def test_evals_cc_by_sa_licensing_boundary() -> None:
    """Ticket #33: LICENSE.md and licensing summaries cover evals/ under CC BY-SA 4.0 while keeping src/ MIT."""
    license_text = (REPO_ROOT / "LICENSE.md").read_text(encoding="utf-8")
    cc_section, mit_section = license_text.split(
        "## Build Pipeline Source Code — MIT License", 1
    )

    assert "evals/" in cc_section
    assert "evals/golden/*.yaml" in cc_section
    assert "evals/baselines/*.yaml" in cc_section
    assert "CC BY-SA 4.0" in cc_section
    assert "deck/" in cc_section

    assert "src/" in mit_section
    assert "evals/" not in mit_section

    req_text = (REPO_ROOT / "docs" / "REQUIREMENTS.md").read_text(encoding="utf-8")
    lic02_lines = [
        line for line in req_text.splitlines() if line.startswith("| `REQ-LIC-02` |")
    ]
    assert len(lic02_lines) == 1
    assert "`evals/`" in lic02_lines[0]
    assert "`src/`" in lic02_lines[0]

    tech_text = (REPO_ROOT / "docs" / "TECHNICAL.md").read_text(encoding="utf-8")
    assert "`evals/`" in tech_text


def test_eval_workflow_runbook_and_agents_hub() -> None:
    """Ticket #36: AGENTS.md links docs/agents/eval-workflow.md covering all 5 eval decision trees."""
    agents_text = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "docs/agents/eval-workflow.md" in agents_text
    assert "eval status" in agents_text

    runbook_path = REPO_ROOT / "docs" / "agents" / "eval-workflow.md"
    assert runbook_path.is_file(), "docs/agents/eval-workflow.md must exist"
    runbook = runbook_path.read_text(encoding="utf-8")

    for required_token in (
        "Calibration Gate",
        "Cross-Model Judge",
        "Judge Panel",
        "Golden Set",
        "Card Source",
        "eval status",
        "eval run",
        "eval judge",
        "eval rate",
        "eval calibrate",
        "eval compare",
        "--html",
        "--reveal",
        "eval promote",
        "evals/baselines/",
        "verify-pr",
        "--allow-code-changes",
        "evals/golden/",
        "Tier 0",
        "Tier 2",
        "80%",
        "0.60",
        "0.70",
    ):
        assert required_token in runbook, (
            f"docs/agents/eval-workflow.md missing {required_token!r}"
        )
