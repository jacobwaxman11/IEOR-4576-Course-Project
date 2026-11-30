"""Recall diagnostic for claim 20 (b): a thin entry point over ``project.claims.recall_diagnostic``."""

from __future__ import annotations

import sys
from pathlib import Path

# Anchor this checkout's package (see scripts/03_replicate.py).
_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "src") if (_ROOT / "src" / "project").exists() else str(_ROOT))

from project.claims.recall_diagnostic import main

if __name__ == "__main__":
    raise SystemExit(main())
