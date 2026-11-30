"""Pinned evaluator for the GGR replication-score campaign.

Thin entry point: the logic is ``project.score_wrapper``."""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src") if (_ROOT / "src" / "project").exists() else str(_ROOT))

from project.score_wrapper import main  # after the sys.path line above

if __name__ == "__main__":
    raise SystemExit(main())
