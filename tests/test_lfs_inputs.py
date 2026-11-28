"""The LFS builders: reference schema, factor reconstruction, part assembly.

These tests never touch the committed 4.4 GB archive: every builder is handed a
tiny synthetic CSV with the same header as the committed export, and the
assembly test uses two small byte-range parts with its own manifest.  That is
enough to pin the contract the pipeline depends on -- the columns, dtypes and
file layout each reader expects -- without the licensed data.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
from pathlib import Path

# project.paths resolves the shared tree at import time; keep the unit tests
# hermetic on a host where that tree is absent.
os.environ.setdefault("GGR_SHARED_DATA_RAW", "/nonexistent")
os.environ.setdefault("GGR_SHARED_PROCESSED", "/nonexistent")

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from project import lfs_inputs as L


# --------------------------------------------------------------------------
# synthetic inputs
# --------------------------------------------------------------------------
def _daily_base() -> dict[str, str]:
    return {
        "PERMNO": "10001", "PERMCO": "1000", "DlyCalDt": "1986-01-02",
        "SecInfoStartDt": "1985-01-01", "SecInfoEndDt": "1986-12-31",
        "ShrStartDt": "1985-01-01", "ShrEndDt": "1986-12-31",
        "PrimaryExch": "N", "ConditionalType": "RW",
        "TradingStatusFlg": "A", "SecurityType": "EQTY",
        "SecuritySubType": "COM", "ShareType": "NS", "USIncFlg": "Y",
        "IssuerType": "CORP", "SICCD": "3990", "NAICS": "0",
        "Ticker": "AAA", "HdrCUSIP": "12345610", "DlyDelFlg": "N",
        "DlyPrc": "10", "DlyPrcFlg": "", "DlyCap": "1000", "DlyRet": "0.01",
        "DlyRetx": "0.01", "DlyRetMissFlg": "", "DlyVol": "100",
        "DlyClose": "10", "DlyLow": "9", "DlyHigh": "11", "DlyBid": "9.9",
        "DlyAsk": "10.1", "DlyOpen": "10", "DlyNumTrd": "5",
        "DlyFacPrc": "1", "ShrOut": "100", "SecurityBegDt": "1985-01-01",
        "SecurityEndDt": "1986-12-31", "SecurityHdrFlg": "N",
        "HdrCUSIP9": "123456100", "CUSIP": "12345610",
        "CUSIP9": "123456100", "ExchangeTier": "NMS",
        "SecurityNm": "AAA CORP", "ShareClass": "", "SecurityActiveFlg": "Y",
        "DelActionType": "", "DelStatusType": "", "DelReasonType": "",
        "DelPaymentType": "", "TradingSymbol": "AAA",
        "ICBIndustry": "NOAVAIL", "IssuerNm": "AAA CORP",
    }


def _write_daily(path: Path, rows: list[dict]) -> None:
    cols = list(dict.fromkeys([*L.DAILY_CSV, *L.HEADER_CSV]))
    with open(path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=cols)
        writer.writeheader()
        writer.writerows(rows)


def _daily_rows() -> list[dict]:
    rows = [_daily_base()]
    split = _daily_base()
    split.update(DlyCalDt="1986-01-03", DlyPrc="2.5", DlyVol="400",
                 DlyRet="0", DlyRetx="0", DlyLow="2.4", DlyHigh="2.6",
                 DlyBid="2.4", DlyAsk="2.6", DlyOpen="2.5", DlyNumTrd="",
                 DlyFacPrc="0.25", ShrOut="400", SecurityHdrFlg="Y")
    rows.append(split)
    tail = _daily_base()
    tail.update(DlyCalDt="1986-01-06", DlyPrc="2.6", DlyRet="0.04",
                DlyRetx="0.04", DlyVol="50", DlyNumTrd="3", ShrOut="400")
    rows.append(tail)
    dead = _daily_base()
    dead.update(PERMNO="10002", PERMCO="1001", PrimaryExch="A",
                ConditionalType="N/A", Ticker="", DlyDelFlg="Y",
                DlyPrc="5", DlyRet="-0.5", DlyRetx="-0.5",
                DlyRetMissFlg="NA", DlyVol="10", DlyBid="", DlyAsk="",
                DlyNumTrd="1", SecurityEndDt="1986-01-02",
                SecurityHdrFlg="Y", SecurityActiveFlg="N",
                DelActionType="GDR", DelStatusType="VCL",
                DelReasonType="INSC", DelPaymentType="PRCF",
                TradingSymbol="BBB")
    rows.append(dead)
    return rows


def _build_daily(tmp_path: Path) -> tuple[Path, Path]:
    archive = tmp_path / "daily.csv"
    _write_daily(archive, _daily_rows())
    pd.DataFrame({"permno": [10001], "disexdt": ["1986-01-03"],
                  "disfacshr": [-0.75]}).to_csv(
        tmp_path / "distributions.csv", index=False)
    out = tmp_path / "raw" / "daily_stocks"
    header = tmp_path / "raw" / "security_info_header.parquet"
    L.import_daily_stocks(archive=archive, out_dir=out, header_path=header,
                          distributions=tmp_path / "distributions.csv",
                          log=lambda *_: None)
    return out, header


# --------------------------------------------------------------------------
# 1. the daily build and its readers
# --------------------------------------------------------------------------
def test_daily_build_matches_reference_schema(tmp_path):
    out, _ = _build_daily(tmp_path)
    schema = pq.read_schema(out / "1986.parquet")
    assert schema.names == L.DAILY_API
    types = dict(zip(schema.names, map(str, schema.types)))
    assert types["permno"] == "int64"
    assert types["dlycaldt"] == "date32[day]"
    assert types["dlyprc"] == "double"
    assert types["primaryexch"] == "string"
    assert types["shrout"] == "int64"


def test_daily_build_reconstructs_cumulative_factors(tmp_path):
    out, _ = _build_daily(tmp_path)
    panel = pd.read_parquet(out / "1986.parquet")
    row = panel[panel["dlycaldt"].astype(str) == "1986-01-03"].iloc[0]
    # A 4:1 split: the daily factor is 0.25, so the cumulative factor is 4.
    assert row["dlycumfacpr"] == pytest.approx(4.0)
    assert row["dlycumfacshr"] == pytest.approx(4.0)
    # The anchor is the security's first row, so the series starts at 1.
    first = panel[panel["permno"] == 10001].iloc[0]
    assert first["dlycumfacpr"] == pytest.approx(1.0)
    # A security with no distribution events keeps a flat series.
    other = panel[panel["permno"] == 10002].iloc[0]
    assert other["dlycumfacshr"] == pytest.approx(1.0)


def test_daily_build_normalises_null_markers(tmp_path):
    out, _ = _build_daily(tmp_path)
    panel = pd.read_parquet(out / "1986.parquet")
    dead = panel[panel["permno"] == 10002].iloc[0]
    assert dead["conditionaltype"] is None or pd.isna(dead["conditionaltype"])
    assert dead["ticker"] is None or pd.isna(dead["ticker"])
    # The web export writes "NA" for a missing code; the reference stores null.
    assert pd.isna(dead["dlyretmissflg"])
    assert pd.isna(dead["dlybid"])


def test_daily_header_is_one_row_per_security(tmp_path):
    _, header = _build_daily(tmp_path)
    frame = pd.read_parquet(header)
    assert list(frame.columns) == L.HEADER_API
    assert sorted(frame["permno"]) == [10001, 10002]
    # The header is the last non-delisting record flagged as the header.
    first = frame[frame["permno"] == 10001].iloc[0]
    assert str(first["secinfostartdt"]) == "1985-01-01"
    assert first["securityhdrflg"] == "Y"
    # Columns the web export lacks stay in the schema, as nulls.
    assert frame["uesindustry"].isna().all()
    assert frame["nasdcompno"].isna().all()


def test_daily_reader_columns_exist(tmp_path):
    """Table 9B reads four columns; the processed build reads thirteen."""
    out, header = _build_daily(tmp_path)
    daily = pq.read_table(out / "1986.parquet")
    for column in ("permno", "dlycaldt", "dlyvol", "dlycumfacshr"):
        assert column in daily.column_names
    assert {"permno", "siccd"} <= set(pq.read_schema(header).names)


# --------------------------------------------------------------------------
# 2. part assembly
# --------------------------------------------------------------------------
def _parts_manifest(tmp_path: Path, parts: list[bytes]) -> tuple[Path, Path]:
    paths = []
    entries = []
    for i, payload in enumerate(parts, start=1):
        part = tmp_path / f"archive.part-{i:03d}"
        part.write_bytes(payload)
        paths.append(part)
        entries.append({"file": str(part), "bytes": len(payload),
                        "sha256": hashlib.sha256(payload).hexdigest()})
    joined = b"".join(parts)
    manifest = {
        "original_file": str(tmp_path / "archive.csv.gz"),
        "original_bytes": len(joined),
        "original_sha256": hashlib.sha256(joined).hexdigest(),
        "parts": entries,
    }
    path = tmp_path / "parts.json"
    path.write_text(json.dumps(manifest))
    return path, tmp_path / "archive.csv.gz"


def test_assemble_concatenates_and_verifies(tmp_path):
    manifest, dest = _parts_manifest(tmp_path, [b"abc", b"def"])
    L.assemble_daily_archive(dest=dest, manifest_path=manifest, log=lambda *_: None)
    assert dest.read_bytes() == b"abcdef"


def test_assemble_refuses_a_corrupted_part(tmp_path):
    manifest, dest = _parts_manifest(tmp_path, [b"abc", b"def"])
    part = tmp_path / "archive.part-002"
    part.write_bytes(b"deX")
    with pytest.raises(ValueError, match="sha256"):
        L.assemble_daily_archive(dest=dest, manifest_path=manifest,
                                 log=lambda *_: None)
    assert not dest.exists()


def test_assemble_refuses_a_truncated_part(tmp_path):
    manifest, dest = _parts_manifest(tmp_path, [b"abc", b"def"])
    (tmp_path / "archive.part-001").write_bytes(b"ab")
    with pytest.raises(ValueError, match="size"):
        L.assemble_daily_archive(dest=dest, manifest_path=manifest,
                                 log=lambda *_: None)
    assert not dest.exists()


# --------------------------------------------------------------------------
# 3. the small CSV exports
# --------------------------------------------------------------------------
def test_daily_indexes_schema(tmp_path):
    path = tmp_path / "indexes.csv"
    row = {"dlycaldt": "1961-01-03", "vwretd": "-0.008631", "vwretx": "-0.0087",
           "vwtotval": "296613865", "vwusdval": "299026409",
           "vwtotcnt": "1107", "vwusdcnt": "1104", "ewretd": "-0.000662",
           "ewretx": "-0.000815", "ewtotval": "302046130",
           "ewusdval": "304463571", "ewtotcnt": "1114", "ewusdcnt": "1111",
           "sprtrn": "", "spindx": ""}
    with open(path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)
    out = tmp_path / "daily_indexes.parquet"
    assert L.import_daily_indexes(csv=path, out=out)["rows"] == 1
    schema = pq.read_schema(out)
    assert schema.names == L.INDEX_API
    assert str(schema.field("dlycaldt").type) == "date32[day]"
    assert str(schema.field("vwtotcnt").type) == "int64"


def test_delisting_schema(tmp_path):
    path = tmp_path / "delisting.csv"
    row = {c: "" for c in L.DELISTING_COLS}
    row.update(permno="10000", delistingdt="1987-06-11", deldtprc="0.21875",
               deldtprcflg="BA", delactiontype="GDR", delstatustype="VCL",
               delreasontype="INSC", delpaymenttype="PRCF", delpermno="0",
               delpermco="0", delret="0", delretmisstype="NA",
               delnextdt="1987-06-12", delnextprc="0.21875",
               delnextprcflg="DP", delamtdt="1987-06-12", deldivamt="0",
               deldistype="NO", deldlydt="1987-06-12")
    with open(path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)
    out = tmp_path / "delisting.parquet"
    assert L.import_delisting(csv=path, out=out)["rows"] == 1
    frame = pd.read_parquet(out)
    assert list(frame.columns) == L.DELISTING_API
    # The vendor writes "NA" for a missing code; the reference stores a null.
    assert pd.isna(frame.iloc[0]["delretmisstype"])


def test_monthly_schema_and_reader_columns(tmp_path):
    path = tmp_path / "monthly.csv"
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
    with open(path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)
    out = tmp_path / "monthly_stocks.parquet"
    assert L.import_monthly_stocks(csv=path, out=out, log=lambda *_: None)["rows"] == 1
    schema = pq.read_schema(out)
    assert schema.names == L.MONTHLY_API
    assert str(schema.field("mthcaldt").type) == "date32[day]"
    assert str(schema.field("shrout").type) == "int64"
    # The Ibbotson reader selects these eight; the schema must carry them.
    for column in ("permno", "mthcaldt", "primaryexch", "securitytype",
                   "sharetype", "mthcap", "mthret", "mthretx"):
        assert column in schema.names
    assert schema.field("mthcumfacpr").type == pa.float64()


def test_dfscx_schema_and_missing_return(tmp_path):
    path = tmp_path / "dfscx.csv"
    path.write_text(
        "ticker,caldt,crsp_fundno,mtna,mret,mnav\n"
        "DFSCX,1981-12-31,8296,1000000,R,10.5\n"
        "DFSCX,1982-01-31,8296,1100000,0.0123,10.6\n")
    out = tmp_path / "dfscx.parquet"
    assert L.import_dfscx(csv=path, out=out)["rows"] == 2
    frame = pd.read_parquet(out)
    assert list(frame.columns) == ["caldt", "crsp_fundno", "mtna", "mret", "mnav"]
    assert np.isnan(frame.iloc[0]["mret"])
    assert frame.iloc[1]["mret"] == pytest.approx(0.0123)


def test_goyal_factors_feed_the_table4_readers(tmp_path):
    path = tmp_path / "goyal.csv"
    path.write_text(
        "yyyymm,CRSP_SPvw,CRSP_SPvwx,Rfree\n"
        "196101,0.02,0.019,0.002\n"
        "196102,-0.01,-0.011,0.002\n"
        "196103,0.005,0.004,0.003\n")
    sp = tmp_path / "sp500.parquet"
    tb = tmp_path / "treasuries.parquet"
    L.import_sp500_monthly(goyal=path, out=sp)
    L.import_treasuries_monthly(goyal=path, out=tb)
    sp_frame = pd.read_parquet(sp)
    assert list(sp_frame.columns) == ["caldt", "vwretd", "vwretx"]
    assert str(sp_frame["caldt"].iloc[0]) == "1961-01-31"
    assert sp_frame["vwretd"].iloc[0] == pytest.approx(0.02)
    tb_frame = pd.read_parquet(tb)
    assert list(tb_frame.columns) == ["caldt", "t30ret"]
    assert tb_frame["t30ret"].iloc[2] == pytest.approx(0.003)
