"""Validate and export aggregate reports with a checksum receipt.

This checks the publication bundle, not the provenance of licensed observations.
It does not authenticate the authors' factors or replace a historical rebuild.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from io import BytesIO
from pathlib import Path

import numpy as np
import pandas as pd

PORTFOLIOS = ("top5", "top20", "101-120", "all")
TABLES = (
    "figure4.csv", "holdout_1999.csv", "reversal_alternative.csv", "table1.csv",
    "table1_vs_paper.md", "table2_panelA.csv", "table2_panelB.csv", "table3.csv",
    "table3_counts.csv", "table4.csv", "table4_equity_premium.csv", "table5_var.csv",
    "table5b_daily.csv", "table7.csv", "table7_reversal_alternative.csv",
    "table8_factor_sd.csv", "table8_subperiod.csv", "universe_summary.csv",
)
FIGURES = ("figure1.json", "figure1.png", "figure2.png", "figure3.png", "figure4.png",
           "figure4_rolling.csv")
ARTIFACTS = tuple(f"tables/{p}" for p in TABLES) + tuple(f"figures/{p}" for p in FIGURES)
MONTHLY = "tables/monthly_returns.csv"


def digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def validate_aggregates(monthly: pd.DataFrame, table1: pd.DataFrame,
                        table7: pd.DataFrame) -> dict:
    """Enforce the full calendar and Tables 1/7 identities before any copies."""
    columns = {"wait", "portfolio", "capital", "month_end", "monthly_return"}
    if set(monthly.columns) != columns:
        raise ValueError("Expected aggregate monthly-return columns only")
    dates = pd.date_range("1963-07-31", "2002-12-31", freq="ME")
    expected = {(w, p, c) for w in (0, 1) for p in PORTFOLIOS
                for c in ("employed", "committed")}
    if len(monthly) != len(dates) * len(expected):
        raise ValueError("Expected exactly 16 complete monthly-return series")
    if monthly[["wait", "portfolio", "capital"]].isna().any().any():
        raise ValueError("Missing monthly-return series identifiers")
    groups = dict(tuple(monthly.groupby(["wait", "portfolio", "capital"])))
    if set(groups) != expected:
        raise ValueError("Publication requires all 16 primary portfolio series")
    for (wait, portfolio, capital), group in groups.items():
        ordered = group.sort_values("month_end")
        if not pd.DatetimeIndex(pd.to_datetime(ordered.month_end)).equals(dates):
            raise ValueError(f"Incomplete or duplicate monthly sample: {wait}/{portfolio}/{capital}")
        if not np.isfinite(ordered.monthly_return).all():
            raise ValueError("Nonfinite aggregate monthly returns")
        metric = "mean" if capital == "employed" else "committed_mean"
        published = table1.loc[metric, ("A" if wait == 0 else "B", portfolio)]
        if not np.isclose(ordered.monthly_return.mean(), published, rtol=0, atol=1e-12):
            raise ValueError("Table 1 and monthly returns come from inconsistent runs")
    long = table7.loc["long: mean monthly return", list(PORTFOLIOS)].to_numpy(float)
    short = table7.loc["short: mean monthly return", list(PORTFOLIOS)].to_numpy(float)
    net = table1.loc["mean", [("B", p) for p in PORTFOLIOS]].to_numpy(float)
    if not np.allclose(long - short, net, rtol=0, atol=1e-12):
        raise ValueError("Table 1B does not equal Table 7 long minus short")
    return {"months": len(dates), "series": len(expected),
            "table1_table7_max_gap": float(np.max(np.abs(long - short - net)))}


def check_tally(text: str) -> dict:
    """The full published check must carry every cell and a consistent score."""
    marks = [m for line in text.splitlines() if line.startswith("|")
             for cell in line.split("|") if " / " in cell
             for m in re.findall(r"(✓|~|✗)\s*$", cell)]
    score = marks.count("✓") + marks.count("~") / 2
    header = re.search(r"^- Score: ([\d.]+) of (\d+) compared cells", text, re.M)
    if not header or len(marks) != 865 or (float(header[1]), int(header[2])) != (score, len(marks)):
        raise ValueError("Publication requires the complete, consistently scored 865-cell check")
    return {"score": score, "cells": len(marks)}


def export(run: Path, destination: Path) -> dict:
    """Preflight an allowlist; copy no stock data, trades, or unknown files.

    Hashes record exactly which aggregates were copied. Numerical validation covers
    monthly coverage, Table 1 means and the Table 7 mean identity. It does not certify
    that every factor regression or side cache shares one specification.
    """
    run, destination = Path(run), Path(destination)
    contents = {p: (run / p).read_bytes() for p in ARTIFACTS}
    check = (run / "tables/replication_check.md").read_bytes()
    tally = check_tally(check.decode())
    source = run / "tables/monthly_returns.parquet"
    source_bytes = source.read_bytes()
    monthly = pd.read_parquet(BytesIO(source_bytes))
    columns = {"wait", "portfolio", "capital", "month_end", "monthly_return"}
    if set(monthly.columns) != columns:
        raise ValueError("Expected aggregate monthly-return columns only")
    # Extra capital sensitivities remain local, as in the previous PR's exporter.
    monthly = monthly[monthly.capital.isin(["employed", "committed"])]
    validation = validate_aggregates(
        monthly, pd.read_csv(BytesIO(contents["tables/table1.csv"]), header=[0, 1], index_col=0),
        pd.read_csv(BytesIO(contents["tables/table7.csv"]), index_col=0))
    source_hashes = {p: digest(b) for p, b in contents.items()}
    source_hashes["tables/monthly_returns.parquet"] = digest(source_bytes)
    source_hashes["tables/replication_check.md"] = digest(check)
    contents[MONTHLY] = monthly.to_csv(index=False).encode()
    manifest = {"format": 1, "validation": {**validation, **tally},
                "source_sha256": source_hashes,
                "published_sha256": {p: digest(b) for p, b in contents.items()},
                "check_sha256": digest(check)}
    # No writes until every required source and numerical check passes.
    for name, content in contents.items():
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    (destination.parent / "REPLICATION_CHECK.md").write_bytes(check)
    (destination / "manifest.json").write_text(json.dumps(manifest, indent=2, allow_nan=False) + "\n")
    verify(destination)
    return manifest


def verify(destination: Path) -> dict:
    """Read back the receipt; fail if a published artifact was changed or removed."""
    destination = Path(destination)
    manifest = json.loads((destination / "manifest.json").read_text())
    expected = set(ARTIFACTS) | {MONTHLY}
    if manifest.get("format") != 1 or set(manifest["published_sha256"]) != expected:
        raise ValueError("Publication manifest has an unexpected artifact set")
    for name, sha in manifest["published_sha256"].items():
        if digest((destination / name).read_bytes()) != sha:
            raise ValueError(f"Published artifact checksum mismatch: {name}")
    if digest((destination.parent / "REPLICATION_CHECK.md").read_bytes()) != manifest["check_sha256"]:
        raise ValueError("Published check checksum mismatch")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if not args.verify and args.run is None:
        parser.error("--run is required for export")
    result = verify(args.destination) if args.verify else export(args.run, args.destination)
    print(json.dumps(result["validation"], sort_keys=True))


if __name__ == "__main__":
    main()
