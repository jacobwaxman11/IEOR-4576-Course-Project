"""Table 6 control transcript to control.json: a thin entry point over ``project.claims.t6_control_json``."""

from __future__ import annotations

import sys
from pathlib import Path

# Anchor this checkout's package (see scripts/03_replicate.py).
_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "src") if (_ROOT / "src" / "project").exists() else str(_ROOT))

from project.claims.t6_control_json import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1], sys.argv[2]))
