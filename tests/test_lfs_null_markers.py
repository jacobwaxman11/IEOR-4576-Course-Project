"""Vendor null markers become null whatever the string dtype is.

The vendor's web export writes ``N/A`` or ``NA`` for a missing string.  PR #122's
``test_delisting_schema`` failed under pandas 3 because Arrow's ``to_pandas()``
returns a pandas ``StringDtype`` column there, while ``_null_markers`` only
masked columns whose dtype was exactly ``object``.  These tests build the same
frames with ``object``, pandas ``StringDtype`` (python and pyarrow storage) and
``ArrowDtype(string)``, so they pin the behaviour on pandas 2 and pandas 3
alike rather than on whichever dtype the installed pandas happens to return.

Only an exact cell value of ``N/A`` or ``NA`` is a marker: ``NAN``, ``na``,
`` NA`` and ``NASDAQ`` are valid strings and must survive.  Empty cells are
already null at the Arrow CSV boundary (``null_values=[""]``), not here.
"""

from __future__ import annotations

import csv
import os
from pathlib import Path

# project.paths resolves the shared tree at import time; keep these tests
# hermetic on a host where that tree is absent (same guard as test_lfs_inputs).
os.environ.setdefault("GGR_SHARED_DATA_RAW", "/nonexistent")
os.environ.setdefault("GGR_SHARED_PROCESSED", "/nonexistent")

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.csv as pacsv
import pytest

from project import lfs_inputs as L

# Every string representation a reader can hand to _null_markers: a plain
# object column (pandas 2 / pyarrow's historical default), the pandas string
# dtype in both storages, and an Arrow-backed string column.
STRING_DTYPES = [
    pytest.param(object, id="object"),
    pytest.param("string", id="string"),
    pytest.param(pd.StringDtype(storage="python"), id="string-python"),
    pytest.param(pd.StringDtype(storage="pyarrow"), id="string-pyarrow"),
    pytest.param(pd.ArrowDtype(pa.string()), id="arrow-string"),
]

MARKERS = ["N/A", "NA"]
# Values that look like markers but are not exactly one: all must survive.
NEAR_MISSES = ["NAN", "na", " NA", "NASDAQ", "GDR"]


# --------------------------------------------------------------------------
# _null_markers: dtype-independent, exact-match only
# --------------------------------------------------------------------------
@pytest.mark.parametrize("dtype", STRING_DTYPES)
def test_every_marker_becomes_null_in_every_string_dtype(dtype):
    values = [*MARKERS, *NEAR_MISSES, ""]
    frame = pd.DataFrame({"code": pd.Series(values, dtype=dtype)})

    out = L._null_markers(frame)

    assert pd.isna(out["code"].iloc[0])
    assert pd.isna(out["code"].iloc[1])
    for i, value in enumerate(NEAR_MISSES, start=len(MARKERS)):
        assert out["code"].iloc[i] == value
        assert not pd.isna(out["code"].iloc[i])
    assert out["code"].iloc[-1] == ""  # empty is not a marker here
    # The mask normalises values; it does not change the column's dtype.
    assert out["code"].dtype == frame["code"].dtype


@pytest.mark.parametrize("dtype", STRING_DTYPES)
def test_null_markers_leaves_non_string_columns_alone(dtype):
    frame = pd.DataFrame({
        "code": pd.Series(["NA", "NAN"], dtype=dtype),
        "price": np.array([1.5, np.nan]),
        "permno": np.array([10001, 10002], dtype="int64"),
        "caldt": pd.to_datetime(["1961-01-03", "1961-01-04"]),
    })
    before = frame.copy(deep=True)

    out = L._null_markers(frame)

    pd.testing.assert_series_equal(out["price"], before["price"])
    pd.testing.assert_series_equal(out["permno"], before["permno"])
    pd.testing.assert_series_equal(out["caldt"], before["caldt"])
    assert pd.isna(out["code"].iloc[0])
    assert out["code"].iloc[1] == "NAN"


def test_type_never_reads_a_numeric_column_as_a_string():
    """A numeric column is int64/float64/date32, so it can never hold a marker.

    ``_null_markers`` only inspects string columns, so every column ``_type``
    types as numeric or date is outside the mask by construction.
    """
    for name in sorted({*L.DELISTING_API, *L.INDEX_API}):
        arrow_type = L._type(name)
        if name in L._STRING_COLS:
            assert pa.types.is_string(arrow_type), name
        else:
            assert not pa.types.is_string(arrow_type), name
    # The columns the failing test exercises.
    assert L._type("delretmisstype") == pa.string()
    assert L._type("delret") == pa.float64()
    assert L._type("permno") == pa.int64()


# --------------------------------------------------------------------------
# the delisting reader from PR #122's failing test
# --------------------------------------------------------------------------
def _delisting_row(**over: str) -> dict[str, str]:
    row = {c: "" for c in L.DELISTING_COLS}
    row.update(permno="10000", delistingdt="1987-06-11", deldtprc="0.21875",
               deldtprcflg="BA", delactiontype="GDR", delstatustype="VCL",
               delreasontype="INSC", delpaymenttype="PRCF", delpermno="0",
               delpermco="0", delret="0", delretmisstype="NA",
               delnextdt="1987-06-12", delnextprc="0.21875",
               delnextprcflg="DP", delamtdt="1987-06-12", deldivamt="0",
               deldistype="NO", deldlydt="1987-06-12")
    row.update(over)
    return row


def _write_csv(path: Path, columns, rows: list[dict]) -> None:
    with open(path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(columns))
        writer.writeheader()
        writer.writerows(rows)


def _read_delisting_as_frame(path: Path) -> pd.DataFrame:
    """Read the CSV the way ``_read_csv`` does, without the normalisation."""
    csv_names = list(L.DELISTING_COLS)
    opts = pacsv.ConvertOptions(
        include_columns=csv_names,
        column_types={c: L._type(L.DELISTING_COLS[c]) for c in csv_names},
        null_values=[""], strings_can_be_null=True,
    )
    table = pacsv.read_csv(path, convert_options=opts)
    return table.rename_columns(
        [L.DELISTING_COLS[c] for c in table.column_names]).to_pandas()


def test_delisting_marker_is_null_when_the_column_is_string_dtype(tmp_path):
    """The failing case: Arrow returns StringDtype, not object, under pandas 3.

    Force the vendor column to pandas ``StringDtype`` (what ``to_pandas()``
    gives on pandas 3) and check ``_null_markers`` still nulls the marker.
    """
    path = tmp_path / "delisting.csv"
    _write_csv(path, L.DELISTING_COLS,
               [_delisting_row(delretmisstype="NA")])
    frame = _read_delisting_as_frame(path)
    assert frame["delretmisstype"].iloc[0] == "NA"  # unnormalised on purpose
    for dtype in ("string", pd.ArrowDtype(pa.string())):
        forced = frame.copy()
        forced["delretmisstype"] = forced["delretmisstype"].astype(dtype)
        assert isinstance(forced["delretmisstype"].dtype,
                          (pd.StringDtype, pd.ArrowDtype))
        out = L._null_markers(forced)
        assert pd.isna(out["delretmisstype"].iloc[0])


def test_import_delisting_when_arrow_returns_string_dtype(tmp_path, monkeypatch):
    """End to end with the dtype Arrow's ``to_pandas()`` gives under pandas 3.

    ``pyarrow.csv.read_csv`` is wrapped so the frame it returns has pandas
    ``StringDtype`` string columns instead of ``object``.  ``import_delisting``
    must still write the vendor marker as null; this is the path PR #122's
    ``test_delisting_schema`` exercises under pandas 3.
    """
    path = tmp_path / "delisting.csv"
    _write_csv(path, L.DELISTING_COLS, [_delisting_row(delretmisstype="NA")])

    class _StringDtypeTable:
        """A pyarrow table whose ``to_pandas`` returns StringDtype columns."""

        def __init__(self, table, names=()):
            self._table = table
            self._names = list(names)

        @property
        def column_names(self):
            return self._table.column_names

        def rename_columns(self, names):
            return _StringDtypeTable(self._table.rename_columns(names), names)

        def to_pandas(self):
            frame = self._table.to_pandas()
            for name in self._names:
                if name in L._STRING_COLS:
                    frame[name] = frame[name].astype("string")
            return frame

    real_read_csv = L.pacsv.read_csv
    monkeypatch.setattr(
        L.pacsv, "read_csv",
        lambda *args, **kwargs: _StringDtypeTable(real_read_csv(*args, **kwargs)))

    out = tmp_path / "delisting.parquet"
    assert L.import_delisting(csv=path, out=out)["rows"] == 1
    frame = pd.read_parquet(out)
    assert pd.isna(frame.iloc[0]["delretmisstype"])
    assert frame.iloc[0]["delstatustype"] == "VCL"


def test_import_delisting_normalises_markers_and_keeps_near_misses(tmp_path):
    path = tmp_path / "delisting.csv"
    _write_csv(path, L.DELISTING_COLS, [
        _delisting_row(delretmisstype="NA"),
        _delisting_row(permno="10001", delretmisstype="N/A"),
        _delisting_row(permno="10002", delretmisstype="NAN"),
        _delisting_row(permno="10003", delretmisstype="NASDAQ"),
        _delisting_row(permno="10004", delretmisstype=" NA"),
    ])
    out = tmp_path / "delisting.parquet"
    assert L.import_delisting(csv=path, out=out)["rows"] == 5

    frame = pd.read_parquet(out).set_index("permno").sort_index()
    assert pd.isna(frame.loc[10000, "delretmisstype"])
    assert pd.isna(frame.loc[10001, "delretmisstype"])
    assert frame.loc[10002, "delretmisstype"] == "NAN"
    assert frame.loc[10003, "delretmisstype"] == "NASDAQ"
    assert frame.loc[10004, "delretmisstype"] == " NA"
    # The numeric column is untouched.
    assert frame.loc[10000, "delret"] == pytest.approx(0.0)


# --------------------------------------------------------------------------
# the monthly reader
# --------------------------------------------------------------------------
def _monthly_row(**over: str) -> dict[str, str]:
    row = {c: "" for c in L.MONTHLY_CSV}
    row.update(PERMNO="10001", PERMCO="1000", MthCalDt="1961-01-31",
               SecInfoStartDt="1961-01-31", SecInfoEndDt="1961-12-31",
               ShrStartDt="1961-01-01", ShrEndDt="1961-12-31",
               PrimaryExch="N", ConditionalType="N/A",
               TradingStatusFlg="A", SecurityType="EQTY",
               SecuritySubType="COM", ShareType="NS", USIncFlg="Y",
               IssuerType="CORP", SICCD="3990", NAICS="0", Ticker="AAA",
               HdrCUSIP="12345610", MthDelFlg="N", MthPrc="10",
               MthCap="1000", MthRet="0.01", MthRetx="0.01",
               MthVol="100", ShrOut="100")
    row.update(over)
    return row


def test_import_monthly_stocks_normalises_string_markers(tmp_path):
    path = tmp_path / "monthly.csv"
    _write_csv(path, L.MONTHLY_CSV, [
        _monthly_row(ConditionalType="N/A", Ticker="NA"),
        _monthly_row(MthCalDt="1961-02-28", ConditionalType="RW",
                     Ticker="NAN"),
        _monthly_row(MthCalDt="1961-03-31", ConditionalType=" NA",
                     Ticker="NASDAQ"),
    ])
    out = tmp_path / "monthly_stocks.parquet"
    assert L.import_monthly_stocks(csv=path, out=out,
                                   log=lambda *_: None)["rows"] == 3

    frame = pd.read_parquet(out)
    assert list(frame.columns) == L.MONTHLY_API
    dates = pd.to_datetime(frame["mthcaldt"]).dt.strftime("%Y-%m-%d").tolist()
    assert dates == ["1961-01-31", "1961-02-28", "1961-03-31"]
    jan, feb, mar = frame.iloc[0], frame.iloc[1], frame.iloc[2]
    assert pd.isna(jan["conditionaltype"])
    assert pd.isna(jan["ticker"])
    assert feb["conditionaltype"] == "RW"
    assert feb["ticker"] == "NAN"
    assert mar["conditionaltype"] == " NA"
    assert mar["ticker"] == "NASDAQ"
    # Numeric fields keep their values and dtype.
    assert frame["mthprc"].tolist() == [10.0, 10.0, 10.0]
    assert frame["mthret"].iloc[0] == pytest.approx(0.01)
