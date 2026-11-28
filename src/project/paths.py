"""Repository paths, resolved from this file so scripts work from any directory.

Every default here is relative to the checkout: no absolute path is compiled in,
so the same tree runs from any directory on any machine.  A checkout can still
read a shared data tree instead of its own by naming it in the environment; a
checkout that keeps its own ``data/`` behaves exactly as before.

Environment variables
---------------------
GGR_SHARED_DATA_RAW
    A shared ``data/raw`` tree.  Read only when this checkout has no
    ``data/raw/crsp/crsp`` of its own and the shared tree has a ``crsp``
    directory.  Default: unset, so this checkout's own ``data/raw`` is used.
GGR_SHARED_PROCESSED
    A shared processed CRSP panel, the directory that holds ``daily/``.  Read
    only when this checkout has no ``data/processed/crsp/daily``.  Default:
    unset, so this checkout's own ``data/processed/crsp`` is used.
GGR_PROCESSED_DIR
    An explicit processed panel directory (a different data vintage).  Overrides
    both defaults and is stamped by ``project.data.processed_source_identity``.
    Default: unset.
GGR_SHARED_REPLICATION
    A shared replication cache root holding ``vol_common`` and the side caches.
    Scripts that read a cohort cache fall back to it when this checkout has
    none.  Default: unset, so ``data/processed/replication`` is used.
GGR_SHARED_DATA_ROOT
    A shared ``data`` tree for factor archives and review caches.  Default:
    unset, so this checkout's own ``data`` is used.
GGR_VENV_PYTHON
    The interpreter that ``run_benchmark`` and ``score_wrapper`` re-exec on.
    Default: ``sys.executable``, so no re-exec happens.
GGR_REPLICATION
    The replication cache root that ``scripts/experiments/conventions_865.py``
    reads.  Default: unset, so ``data/processed/replication`` is used.
"""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

#: A checkout that keeps its own data tree never consults the shared one.
_LOCAL_DATA_RAW = ROOT / "data" / "raw"
_SHARED_DATA_RAW = os.environ.get("GGR_SHARED_DATA_RAW")
_DATA_RAW = _LOCAL_DATA_RAW
if _SHARED_DATA_RAW:
    _SHARED_DATA_RAW = Path(_SHARED_DATA_RAW)
    if not (_DATA_RAW / "crsp" / "crsp").exists() and (_SHARED_DATA_RAW / "crsp").exists():
        _DATA_RAW = _SHARED_DATA_RAW
DATA_RAW = _DATA_RAW
WRDS_API_DIR = DATA_RAW / "wrds_api"
