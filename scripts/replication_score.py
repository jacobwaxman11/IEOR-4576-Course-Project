"""Score the replication against the paper from the generated check report.

Thin entry point: the logic is ``project.scoring``."""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src") if (_ROOT / "src" / "project").exists() else str(_ROOT))

from project.scoring import main  # after the sys.path line above

if __name__ == "__main__":
    raise SystemExit(main())
