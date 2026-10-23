"""Repository paths, resolved from this file so scripts work from any directory.

A checkout can run against a shared data tree instead of its own: when the
local ``data/raw`` is absent, the pinned sibling cache is used by absolute
path. Behaviour is unchanged in a checkout that keeps its own data tree.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_SHARED_DATA_RAW = Path(
    "/home/congge2026/orca/workspaces/IEOR4576_Final_Paper/queenfish/data/raw"
)

_DATA_RAW = ROOT / "data" / "raw"
if not (_DATA_RAW / "crsp" / "crsp").exists() and (_SHARED_DATA_RAW / "crsp").exists():
    _DATA_RAW = _SHARED_DATA_RAW
DATA_RAW = _DATA_RAW
WRDS_API_DIR = DATA_RAW / "wrds_api"
