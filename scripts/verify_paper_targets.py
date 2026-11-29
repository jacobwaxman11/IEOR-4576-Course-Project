"""Verify the paper targets typed into ``03_replicate.py`` against the PDF itself.

Thin entry point: the logic is ``project.paper_targets``.
Usage:
    python scripts/verify_paper_targets.py [--pdf PATH]
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src") if (_ROOT / "src" / "project").exists() else str(_ROOT))

from project.paper_targets import main  # after the sys.path line above

if __name__ == "__main__":
    raise SystemExit(main())
