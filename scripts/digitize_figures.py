"""Digitize Figures 2 (monthly bars) and 3 (cumulative returns) of the RFS article.

Thin entry point: the logic is ``project.digitize``.
Usage:
    python scripts/digitize_figures.py [--pdf PATH] [--out DIR]
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src") if (_ROOT / "src" / "project").exists() else str(_ROOT))

from project.digitize import main  # after the sys.path line above

if __name__ == "__main__":
    raise SystemExit(main())
