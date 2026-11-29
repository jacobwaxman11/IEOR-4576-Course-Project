"""Score a cohort cache against the 1999 NBER draft's Tables I and II.

Thin entry point: the logic is ``project.edition1999``.
Usage:
    python scripts/edition_1999.py [--cohorts DIR] [--out PATH]
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src") if (_ROOT / "src" / "project").exists() else str(_ROOT))

from project.edition1999 import main  # after the sys.path line above

if __name__ == "__main__":
    raise SystemExit(main())
