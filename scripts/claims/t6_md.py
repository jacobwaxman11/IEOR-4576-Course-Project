"""Table 6 markdown report: a thin entry point over ``project.claims.t6_md``."""

from __future__ import annotations

import sys
from pathlib import Path

# Anchor this checkout's package (see scripts/03_replicate.py).
_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "src") if (_ROOT / "src" / "project").exists() else str(_ROOT))

from project.claims.t6_md import render

if __name__ == "__main__":
    raise SystemExit(render(sys.argv[1], int(sys.argv[2])))
