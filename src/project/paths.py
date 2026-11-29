"""Repository paths, resolved from this file so scripts work from any directory.

Every path here is inside this checkout: no absolute path is compiled in and no
path is read from the environment, so the same tree runs from any directory on
any machine.  A machine that keeps its data elsewhere points ``data/`` (or
``data/raw`` / ``data/processed``) at it with a symlink; see the README's setup
section.  Nothing here falls back to another tree.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

#: The data tree, split into the committed archives and the generated panels.
DATA_DIR = ROOT / "data"
DATA_RAW = DATA_DIR / "raw"
DATA_PROCESSED = DATA_DIR / "processed"

#: WRDS downloads and the CIZ security header, under the raw tree.
WRDS_API_DIR = DATA_RAW / "wrds_api"

#: The processed CRSP panel: one parquet per year under ``daily/``.
PROCESSED_CRSP_DIR = DATA_PROCESSED / "crsp"
PROCESSED_PANEL_DIR = PROCESSED_CRSP_DIR / "daily"

#: The shipped replication caches (``vol_common`` and the four side caches).
REPLICATION_DIR = DATA_PROCESSED / "replication"

#: The extension experiments' caches.
EXTENSION_DIR = DATA_PROCESSED / "extension"

#: The generated tables, figures and checks.
RESULTS_DIR = ROOT / "results"
