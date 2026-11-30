"""Table 6 random-pair bootstrap: a thin entry point over ``project.claims.table6_random_pairs``."""

from __future__ import annotations

import sys
from pathlib import Path

# Anchor this checkout's package (see scripts/03_replicate.py).
_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "src") if (_ROOT / "src" / "project").exists() else str(_ROOT))

from project.claims.table6_random_pairs import main

if __name__ == "__main__":
    raise SystemExit(main())
