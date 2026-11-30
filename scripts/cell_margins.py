"""Per-cell margins for the scored tables: how far is each cell from the next grade?

Thin entry point: the logic is ``project.margins``.
Usage:
    python scripts/cell_margins.py [--tables DIR] [--csv PATH] [--within X] [--top N]
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src") if (_ROOT / "src" / "project").exists() else str(_ROOT))

from project.margins import main  # after the sys.path line above

if __name__ == "__main__":
    raise SystemExit(main())
