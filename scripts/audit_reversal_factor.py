"""Audit of the paper's short-term reversal factor (REVIEW_NOTES section 51).

Thin entry point: the logic is ``project.reversal_audit``.

Usage:
    python scripts/audit_reversal_factor.py [--out PATH] [--factor-vintage 2005|current]
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src") if (_ROOT / "src" / "project").exists() else str(_ROOT))

from project.reversal_audit import main  # after the sys.path line above

if __name__ == "__main__":
    raise SystemExit(main())
