"""Schema views: a runner cohort cache read through the replication cache's schema.

The runner writes each cohort's ``monthly.parquet`` in the shared monthly schema
(``monthly_return``); the cost model reads the replication cache's ``table``/``sector``/``ret``
columns.  :func:`runner_view` builds a read-through copy: it symlinks the pairs, trades and
summaries and relabels ``monthly.parquet`` column for column, so no return is recomputed.
The comparison's identity check proves the relabelling changed nothing.

This is its own module so the costs manifest (``project.extension.compare``) can fingerprint
the transformation (:func:`project.extension.manifest.code_identity`) without also
fingerprinting the comparison's reporting code (#145).
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

#: The files linked unchanged from each source cohort.
LINKED_FILES = ("pairs.parquet", "w0_trades.parquet", "w1_trades.parquet", "summary.json")


def runner_view(source_root: Path, root: Path) -> Path:
    """Write the view of every cohort under ``source_root`` into ``root``; return ``root``."""
    for cohort_dir in sorted(Path(source_root).iterdir()):
        if not cohort_dir.is_dir():
            continue
        out = Path(root) / cohort_dir.name
        out.mkdir(parents=True, exist_ok=True)
        for name in LINKED_FILES:
            target = cohort_dir / name
            if not target.exists():
                continue
            link = out / name
            if link.is_symlink() or link.exists():
                link.unlink()
            link.symlink_to(target.resolve())
        monthly = pd.read_parquet(cohort_dir / "monthly.parquet")
        if "table" not in monthly.columns:
            monthly = monthly.rename(columns={"monthly_return": "ret"})
            monthly.insert(0, "table", "t1")
            monthly.insert(1, "sector", "")
        monthly.to_parquet(out / "monthly.parquet")
    return Path(root)
