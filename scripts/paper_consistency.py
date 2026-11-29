"""Arithmetic checks of the paper's own printed tables against each other.

Thin entry point: the logic is ``project.consistency``.
Usage:
    python scripts/paper_consistency.py [--json PATH] [--factor-vintage 2005|current]
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src") if (_ROOT / "src" / "project").exists() else str(_ROOT))

from project.consistency import main  # after the sys.path line above

if __name__ == "__main__":
    raise SystemExit(main())
