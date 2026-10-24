"""The typed paper targets must equal the published article's own numbers."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "verify_paper_targets.py"
PDF = ROOT / "pairs-trading-performance-of-a-relative-value-arbitrage-rule_final.pdf"

pytestmark = pytest.mark.skipif(
    shutil.which("pdftotext") is None or not PDF.exists(),
    reason="needs pdftotext and the published article at the repository root",
)


def test_typed_targets_match_the_published_article() -> None:
    out = subprocess.run([sys.executable, str(SCRIPT)], cwd=ROOT,
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "all typed paper values agree" in out.stdout
