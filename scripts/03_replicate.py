"""Replication driver for Gatev, Goetzmann and Rouwenhorst (2006).

Thin entry point: the driver itself is ``project.replicate``.

Usage:
    .venv/bin/python scripts/03_replicate.py [--steps tables,table3,figure1,check]
        [--start 1963-07] [--end 2002-12] [--wait 0,1] [--workers N]
        [--limit-cohorts K] [--force] [--universe vol_common]
        [--normalization continued|rebased] [--aggregate-only]
        [--same-issuer exclude|allow] [--max-stale-share SHARE|none]
        [--telephone-sic 4811|481x] [--waste-sic industrials|utilities]
        [--trigger-sigma rms|std] [--size-deciles-top N] [--long-delisting-loss]

Cohorts are cached under data/processed/replication/{NAME}/cohorts/, stamped
with their trading normalization, cache format and formation options in
cache_meta.json. Outputs
go to results/replication/tables/ and results/replication/figures/ for the
primary universe and to a {NAME} subfolder for other variants. Reruns are
incremental; --force rebuilds every cohort; --aggregate-only only reads a
complete, matching cache.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Anchor this checkout's package: an editable install pins its .pth to one
# absolute path, so a copy of this repository must not silently import the
# original checkout's code. The package sits at the repository root in some
# checkouts and under src/ in others, so anchor whichever exists.
_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src") if (_ROOT / "src" / "project").exists() else str(_ROOT))

from project.replicate import main  # after the sys.path line above

if __name__ == "__main__":
    main()
