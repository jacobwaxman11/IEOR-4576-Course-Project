"""The README's documentation contract.

Four properties are pinned here:

- every relative link and committed path in ``README.md`` exists;
- the team section holds four placeholders and no UNI, and the previous names
  live only inside the HTML comment;
- every generated block names a source file that a script in the results map
  produces;
- no result-like number appears outside a generated block.

The generated outputs (``eval/``, ``results/``) are git-ignored build products,
so their existence checks skip on a fresh clone; run ``make benchmark``, the E1
and gate commands first to exercise them.
"""

from __future__ import annotations

import fnmatch
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"

LINK = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
CODE = re.compile(r"`([^`\n]+)`")
GENERATED = re.compile(
    r"<!-- generated:(?P<name>[\w-]+) -->\n(?P<body>.*?)\n<!-- /generated:(?P=name) -->",
    re.DOTALL,
)
COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
RESULTS_MAP = re.compile(r"^## Results map\n(?P<body>.*?)(?=^## )", re.DOTALL | re.MULTILINE)
PREVIOUS_NAMES = ("Jared", "Jacob", "Eiko", "Hao")
#: Paths a checkout builds locally and never commits (see .gitignore).
GENERATED_PREFIXES = (
    "results/",
    "eval/",
    "data/processed/",
    "data/interim/",
    "data/raw/wrds_api",
    "data/raw/public",
    ".private/",
)
#: Root files whose bare name is a path even without a slash.
ROOT_FILES = {"README.md", "Makefile", "pyproject.toml", "conftest.py"}
PATH_SUFFIXES = {
    ".md", ".py", ".csv", ".json", ".parquet", ".png", ".yaml", ".yml",
    ".toml", ".zip", ".xls", ".xlsx", ".txt", ".pdf",
}
COMMAND_WORDS = {"make", "python", "pip", "git", "source", "export", "pytest", "cd"}


def _text() -> str:
    return README.read_text(encoding="utf-8")


def _relative_links(text: str) -> list[str]:
    links = []
    for target in LINK.findall(text):
        target = target.strip()
        if target.startswith(("http://", "https://", "mailto:", "#")):
            continue
        target = target.split("#", 1)[0]
        if target:
            links.append(target)
    return links


def _looks_like_path(span: str) -> bool:
    span = span.strip()
    if not span or " " in span:
        return False
    if span.startswith(("~", "$", "/", "-", "http://", "https://")):
        return False
    if any(mark in span for mark in "<>*"):
        return False
    if re.fullmatch(r"[A-Z][A-Z0-9_]+", span):
        return False
    first = span.split("/", 1)[0]
    if first in COMMAND_WORDS:
        return False
    return "/" in span or span in ROOT_FILES or Path(span).suffix in PATH_SUFFIXES


def _code_paths(text: str) -> list[str]:
    # Link labels and targets are checked by ``test_relative_links_exist``; a label
    # such as `GAPS.md` is relative to the page it links, not to the repository root.
    text = re.sub(r"\[[^\]]*\]\([^)]+\)", " ", text)
    return [span for span in CODE.findall(text) if _looks_like_path(span)]


def _is_generated(path: str) -> bool:
    return path.startswith(GENERATED_PREFIXES)


def test_relative_links_exist() -> None:
    missing = [link for link in _relative_links(_text()) if not (ROOT / link).exists()]
    assert not missing, f"README links to missing paths: {missing}"


def test_committed_paths_exist() -> None:
    missing = [path for path in _code_paths(_text())
               if not (ROOT / path).exists() and not _is_generated(path)]
    assert not missing, f"README names missing repository paths: {missing}"


def test_team_placeholders_and_no_uni() -> None:
    text = _text()
    rows = re.findall(r"^\| \[Name (\d)\] \| \[UNI (\d)\] \|$", text, re.MULTILINE)
    assert [name for name, _ in rows] == ["1", "2", "3", "4"], (
        "the team table must have four '[Name i] | [UNI i]' placeholder rows")
    assert [uni for _, uni in rows] == ["1", "2", "3", "4"]

    prose = COMMENT.sub("", text)
    for name in PREVIOUS_NAMES:
        assert name not in prose, f"previous team member {name!r} appears outside the comment"

    without_placeholders = re.sub(r"\[UNI \d\]", "", text)
    assert "UNI" not in without_placeholders, "a UNI appears outside the placeholders"
    assert not re.search(r"\b[A-Z]{2,4}\d{3,5}\b", text), "README looks like it contains a UNI"


def test_generated_blocks_name_results_map_sources() -> None:
    text = _text()
    section = RESULTS_MAP.search(text)
    assert section, "README has no '## Results map' section"
    map_paths = {span.strip() for span in CODE.findall(section.group("body"))
                 if span.strip().startswith(("results/", "eval/"))}
    assert map_paths, "the results map names no results/ or eval/ output"

    blocks = GENERATED.findall(text)
    assert {name for name, _ in blocks} == {"score", "replication", "e1", "gate"}
    for name, body in blocks:
        sources = [span.strip() for span in CODE.findall(body)
                   if span.strip().startswith(("results/", "eval/"))]
        assert sources, f"generated block {name!r} names no source file"
        for source in sources:
            assert any(fnmatch.fnmatch(source, pattern) for pattern in map_paths), (
                f"generated block {name!r} names {source!r}, which no results-map script produces")


#: Numbers that are not results: versions, sizes, run times, years, the paper's
#: citation, exhibit labels, the course number and the team placeholders.
_ALLOWED_PATTERNS = (
            r"IEOR[\s-]+E?4576",
            r"Python\s+>?=?\s*\d+\.\d+(?:\.\d+)?",
            r"\b\d+(?:\.\d+)?\s?(?:GB|MB|GiB)\b",
            r"\b\d+\s?min\s+\d+\s?s\b",
            r"\b\d+(?:\.\d+)?\s?(?:s|min)\b",
            r"\b(?:19|20)\d{2}-(?:19|20)\d{2}\b",
            r"\b(?:19|20)\d{2}-\d{2}-\d{2}\b",
            r"\b(?:19|20)\d{2}-\d{2}\b",
            r"\b(?:19|20)\d{2}\b",
            r"\b\d+\(\d+\)",
            r"\b\d{3,4}-\d{3,4}\b",
            (
                r"\b(?:Tables?|Figures?)\s+\d+[A-Z]?"
                r"(?:(?:\s*[-,]\s*|\s+and\s+)\d+[A-Z]?)*"
            ),
            r"\bE[123]\b",
            r"\bS[0-3]\b",
            r"\bFF5\b",
            r"\b2x3\b",
            r"\btop[- ]?(?:5|20)\b",
            r"\b101-120\b",
            r"\[(?:Name|UNI)\s+\d\]",
)
ALLOWED_NUMBER = re.compile("|".join(_ALLOWED_PATTERNS))


def test_no_result_numbers_outside_generated_blocks() -> None:
    text = GENERATED.sub("", _text())
    text = COMMENT.sub("", text)
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)  # fenced commands and tree
    text = CODE.sub(" ", text)
    for line in text.splitlines():
        line = re.sub(r"^\s*\d+\.\s+", "", line)  # markdown ordered-list marker
        residue = ALLOWED_NUMBER.sub(" ", line)
        found = re.findall(r"\d[\d.,%]*", residue)
        assert not found, (
            f"result-like number(s) {found} outside a generated block: {line.strip()!r}"
        )


def test_generated_blocks_are_current() -> None:
    required = [
        ROOT / "eval" / "score.json",
        ROOT / "results" / "replication" / "tables" / "table1.csv",
        ROOT / "results" / "extension" / "e1" / "tables" / "table1_side_by_side.csv",
        ROOT / "results" / "extension" / "gate" / "tables" / "monthly_returns_gate.csv",
    ]
    missing = [str(path.relative_to(ROOT)) for path in required if not path.exists()]
    if missing:
        pytest.skip(f"pipeline outputs absent ({', '.join(missing)}); run the reproduce steps")
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "docs_sync.py"), "--readme", "--check"],
        cwd=ROOT, capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
