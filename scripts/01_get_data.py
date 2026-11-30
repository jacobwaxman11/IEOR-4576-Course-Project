"""Build every input the replication and extensions need.

Thin entry point: the logic is ``project.wrds_inputs``.
Usage:
    python scripts/01_get_data.py [--only LIST] [--years A-B] [--timeout T] [--force]

Licensed CRSP data requires the caller's own authorized WRDS account and is
never downloaded from this public repository's Git history or LFS storage.
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src") if (_ROOT / "src" / "project").exists() else str(_ROOT))

from project.wrds_inputs import main  # after the sys.path line above

if __name__ == "__main__":
    raise SystemExit(main())
