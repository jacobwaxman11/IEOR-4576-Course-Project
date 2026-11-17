"""Score a Table 6 draw run with the check's own marks (CONTRACT_M part 2).

Reads one ``table6_random_pairs.py --mode run`` output directory, aggregates the
48 cells exactly as ``scripts/03_replicate.py::table6_from_cache`` does, and marks
each against the paper with the driver's ``_mark`` rule (within 10% check, within
25% tilde, else cross). Prints the tally and the fully-invested means.

Usage: python scripts/claims/table6_draws.py RUN_DIR [--reps 50]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "scripts"))
sys.path.insert(0, str(_ROOT / "scripts" / "claims"))

import importlib

driver = importlib.import_module("03_replicate")
import table6_report


def score(run_dir: Path, reps: int | None = None) -> dict:
    stamp = json.loads((run_dir / "run_params.json").read_text())
    reps = int(reps or stamp["reps"])
    stats, _diffs, _meta = table6_report.collect(run_dir, reps)
    frame = pd.DataFrame(index=list(driver.PAPER_TABLE6), columns=list(driver.TABLE6_PORTS),
                         dtype=float)
    for _, row in stats.iterrows():
        panel = driver.PANEL_OF_WAIT[int(row["wait"])]
        for stat in ("mean", "std", "median"):
            key = f"{panel}|{row['capital']}|{stat}"
            frame.loc[key, row["portfolio"]] = float(row[f"rep_{stat}"])
    tally = {"check": 0, "tilde": 0, "cross": 0}
    cells = {}
    for key in driver.PAPER_TABLE6:
        for port in driver.TABLE6_PORTS:
            ours = float(frame.loc[key, port])
            paper = float(driver.PAPER_TABLE6[key][port])
            mark = driver._mark(ours, paper)
            tally[{"✓": "check", "~": "tilde", "✗": "cross"}[mark]] += 1
            cells[f"{key}|{port}"] = (ours, paper, mark)
    score = tally["check"] + 0.5 * tally["tilde"]
    means = {}
    for panel in ("A", "B"):
        means[f"employed|{panel}"] = {p: np.nan for p in driver.TABLE6_PORTS}
    for _, row in stats.iterrows():
        if row["capital"] != "employed":
            continue
        panel = driver.PANEL_OF_WAIT[int(row["wait"])]
        means[f"employed|{panel}"][row["portfolio"]] = float(row["rep_mean"])
    return {"score": score, "tally": tally, "cells": cells, "means": means}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_dir")
    parser.add_argument("--reps", type=int, default=None)
    parser.add_argument("--json", default=None)
    args = parser.parse_args()
    out = score(Path(args.run_dir), args.reps)
    print(f"48-cell score {out['score']:.1f} "
          f"(check {out['tally']['check']}, tilde {out['tally']['tilde']}, "
          f"cross {out['tally']['cross']})")
    for key, value in out["means"].items():
        print(key + " " + " ".join(f"{100 * v:.3f}%" for v in value.values()))
    if args.json:
        Path(args.json).write_text(json.dumps(
            {"score": out["score"], "tally": out["tally"],
             "cells": {k: {"ours": v[0], "paper": v[1], "mark": v[2]}
                       for k, v in out["cells"].items()}}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())