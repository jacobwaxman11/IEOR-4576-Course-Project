"""Parallel raw-WRDS panel builds are byte-identical to the serial build.

The fixtures are synthetic rows written as raw yearly Parquet files. No licensed
observations, browser archive, network access, or private LFS input is used.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from project import data as D
from project.node_limits import MAX_CORES

YEARS = [1990, 1991, 1992]


def _raw_year(year: int) -> pd.DataFrame:
    rows = []
    for permno in (10001, 10002):
        for day in (2, 3):
            rows.append({
                "permno": permno,
                "dlycaldt": dt.date(year, 1, day),
                "primaryexch": "N",
                "securitytype": "EQTY",
                "securitysubtype": "COM",
                "sharetype": "NS",
                "siccd": 4911,
                "dlydelflg": "N",
                "dlyprc": 10.0 + permno / 10000,
                "dlyprcflg": "TR",
                "dlyret": 0.01,
                "dlyvol": 1000.0,
                "dlycap": 50000.0,
            })
    return pd.DataFrame(rows)


def _write_raw_years(root: Path) -> None:
    root.mkdir()
    for year in YEARS:
        raw = _raw_year(year)
        table = pa.Table.from_pandas(raw[D._RAW_COLUMNS], preserve_index=False)
        index = table.schema.get_field_index("dlycaldt")
        table = table.set_column(
            index, pa.field("dlycaldt", pa.date32()),
            table.column("dlycaldt").cast(pa.date32()),
        )
        pq.write_table(table, root / f"{year}.parquet")


def _assert_same_files(left: Path, right: Path) -> None:
    names = sorted(path.name for path in left.glob("*.parquet"))
    assert names == [f"{year}.parquet" for year in YEARS]
    assert names == sorted(path.name for path in right.glob("*.parquet"))
    for name in names:
        assert (left / name).read_bytes() == (right / name).read_bytes(), name


def test_two_builders_write_the_serial_year_files(tmp_path, monkeypatch):
    raw = tmp_path / "raw"
    _write_raw_years(raw)
    monkeypatch.setattr(D, "RAW_DAILY_DIR", raw)
    outputs = {}
    for workers in (1, 2):
        out = tmp_path / f"processed{workers}"
        monkeypatch.setattr(D, "PROCESSED_DIR", out)
        if workers > 1:
            monkeypatch.setattr(
                D, "_build_years",
                lambda *args, **kwargs: (_ for _ in ()).throw(
                    AssertionError("multi-year parallel build ran in the parent")),
            )
        D.build_daily_panel(years=YEARS, force=True, workers=workers)
        outputs[workers] = out

    _assert_same_files(outputs[1], outputs[2])


def test_build_worker_count_stays_within_the_node_cap(monkeypatch):
    assert 1 <= D._build_workers() <= min(2, MAX_CORES)
    monkeypatch.setattr(D, "MAX_CORES", 1)
    assert D._build_workers() == 1
    monkeypatch.setattr(D, "MAX_CORES", 0)
    assert D._build_workers() == 1
