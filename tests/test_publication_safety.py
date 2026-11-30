"""Repository-level guards against publishing licensed data or private metadata."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _tracked() -> list[str]:
    if not (ROOT / ".git").exists():
        pytest.skip("publication guard requires a source checkout")
    return subprocess.check_output(
        ["git", "ls-files"], cwd=ROOT, text=True,
    ).splitlines()


def test_no_licensed_crsp_payload_or_course_documents_are_tracked():
    names = _tracked()
    assert [name for name in names if name.startswith("data/raw/crsp/")] == [
        "data/raw/crsp/README.md"
    ]
    assert "extension_requirements.md" not in names
    assert "replication_assessment.md" not in names
    assert "pairs-trading-performance-of-a-relative-value-arbitrage-rule_final.pdf" not in names
    assert "report/replication/reference/NBER_w7032_1999_draft.pdf" not in names
    assert not any(
        name.endswith((".parquet", ".csv.gz", ".pgpass", ".pem", ".p12", ".pfx"))
        for name in names
    )

    attributes = (ROOT / ".gitattributes").read_text()
    assert not any(
        "filter=lfs" in line and "data/raw/crsp" in line
        for line in attributes.splitlines()
    )


def test_future_crsp_exports_are_ignored_without_reading_local_data():
    _tracked()
    for relative in ("data/raw/crsp/local.csv", "data/raw/crsp/local.csv.gz"):
        result = subprocess.run(
            ["git", "check-ignore", "-q", relative], cwd=ROOT, check=False,
        )
        assert result.returncode == 0, relative
    assert subprocess.run(
        ["git", "check-ignore", "-q", "data/raw/crsp/README.md"],
        cwd=ROOT, check=False,
    ).returncode == 1
    for relative in (
        "pairs-trading-performance-of-a-relative-value-arbitrage-rule_final.pdf",
        "report/replication/reference/NBER_w7032_1999_draft.pdf",
    ):
        assert subprocess.run(
            ["git", "check-ignore", "-q", relative], cwd=ROOT, check=False,
        ).returncode == 0, relative


def test_tracked_text_has_no_private_workstation_or_account_query_links():
    # Split markers so this guard's own source is not a positive finding.
    markers = [
        "/" + "home" + "/" + "congge" + "2026",
        "queen" + "fish",
        "query-manager/" + "query/",
        "worker" + "_done",
        "dispatch" + "-id",
    ]
    token = re.compile(
        r"(gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
        r"AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----)"
    )
    failures = []
    for name in _tracked():
        path = ROOT / name
        if path.suffix.lower() in {".pdf", ".pptx", ".xls", ".xlsx", ".zip", ".png"}:
            continue
        try:
            text = path.read_text()
        except (UnicodeDecodeError, OSError):
            continue
        for marker in markers:
            if marker in text:
                failures.append(f"{name}: private marker")
        if token.search(text):
            failures.append(f"{name}: credential-shaped token")
    assert not failures, failures
