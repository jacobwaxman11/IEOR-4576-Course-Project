"""The permnos a wide share filter adds to CRSP's ordinary common shares.

REVIEW_NOTES section 77's S7 reading widens the formation universe from the
shipped ``common`` filter (``securitytype EQTY`` / ``securitysubtype COM`` /
``sharetype NS``) to CRSP's other common-equity share classes: shares of
beneficial interest (``SB``) and ADRs (``AD``). The processed panel keeps only
the derived ``common`` flag, so the classes are recovered from the raw WRDS
daily extract and cached as one permno list the driver can read
(``--share-classes wide --share-classes-file``).

Scans the raw daily files a year at a time, over the exchanges the panel keeps
(N, A, Q), and writes per class how many permnos it adds.

    python scripts/experiments/share_class_map.py [--out PATH] [--classes SB,AD]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from project.data import UNIVERSE_EXCHANGES, WRDS_API_DIR

RAW_DIR = WRDS_API_DIR / "daily_stocks"
CLASSES = ("SB", "AD")
COLUMNS = ["permno", "primaryexch", "securitytype", "securitysubtype", "sharetype"]


def collect(raw_dir: Path = RAW_DIR, classes: tuple[str, ...] = CLASSES) -> pd.DataFrame:
    """One row per (permno, sharetype) of the added classes, on N/A/Q."""
    pieces = []
    for path in sorted(raw_dir.glob("*.parquet")):
        frame = pq.read_table(path, columns=COLUMNS).to_pandas()
        frame = frame[
            frame["primaryexch"].isin(UNIVERSE_EXCHANGES)
            & frame["securitytype"].eq("EQTY")
            & frame["securitysubtype"].eq("COM")
            & frame["sharetype"].isin(classes)
        ]
        if len(frame):
            pieces.append(frame[["permno", "sharetype"]].drop_duplicates())
    if not pieces:
        return pd.DataFrame({"permno": [], "sharetype": []})
    out = pd.concat(pieces, ignore_index=True).drop_duplicates()
    return out.sort_values(["sharetype", "permno"]).reset_index(drop=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", default=str(ROOT / "data" / "raw" / "shareclass_sb_ad.parquet"),
        help="where to write the permno map (default data/raw/shareclass_sb_ad.parquet)",
    )
    parser.add_argument(
        "--classes", default=",".join(CLASSES), metavar="LIST",
        help="comma-separated CRSP share types to add (default SB,AD); the reading "
             "splits them so the report can say which class carries the change",
    )
    args = parser.parse_args()
    classes = tuple(c.strip().upper() for c in args.classes.split(",") if c.strip())
    frame = collect(classes=classes)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    frame[["permno"]].drop_duplicates().to_parquet(out, index=False)
    counts = frame.groupby("sharetype")["permno"].nunique().to_dict()
    print(f"{len(frame['permno'].unique())} permnos added "
          f"({', '.join(f'{k}: {v}' for k, v in sorted(counts.items()))}) -> {out}")


if __name__ == "__main__":
    main()