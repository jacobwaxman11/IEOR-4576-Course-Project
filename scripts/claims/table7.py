"""Table 7 long/short book report: a thin entry point over ``project.claims.table7``.

``scripts/experiments`` import this name as a module, so the package module's
public names stay available here beside the command line.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Anchor this checkout's package (see scripts/03_replicate.py).
_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "src") if (_ROOT / "src" / "project").exists() else str(_ROOT))

from project.claims.table7 import *
from project.claims.table7 import main

if __name__ == "__main__":
    raise SystemExit(main())
