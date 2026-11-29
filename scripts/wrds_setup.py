"""One-time WRDS credential setup. Run it yourself, in your own terminal.

Thin entry point: the logic is ``project.wrds_setup``."""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src") if (_ROOT / "src" / "project").exists() else str(_ROOT))

from project.wrds_setup import main  # after the sys.path line above

if __name__ == "__main__":
    raise SystemExit(main())
