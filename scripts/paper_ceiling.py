"""Re-count the values GGR (2006) print in their nine tables, from the article's text layer.

Thin entry point: the logic is ``project.ceiling``.
Usage:
    python scripts/paper_ceiling.py [--pdf PATH]
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src") if (_ROOT / "src" / "project").exists() else str(_ROOT))

from project.ceiling import main  # after the sys.path line above

if __name__ == "__main__":
    raise SystemExit(main())
