"""Build every pipeline input from the committed Git LFS files.

The repository ships the licensed inputs as they came from the vendor: the
CRSP daily stock export is one gzip archive cut into three consecutive byte
ranges, and the smaller exports (indexes, delisting, distributions, monthly
stocks, the mutual-fund series) are CSV files.  This module turns them into
exactly the files the pipeline reads, in the checkout's own git-ignored data
tree, so a checkout with no WRDS account and no shared cache can run the whole
pipeline from ``git lfs pull`` alone::

    python scripts/01_get_data.py --source lfs     # this module
    python scripts/02_build_dataset.py             # processed panel

What the web export cannot supply
---------------------------------
The vendor's web export is the same CRSP content as the WRDS tables the
pipeline was built on, with three differences this module handles explicitly:

``DlyCumFacPr`` / ``DlyCumFacShr``
    The web export has the daily factor (``DlyFacPrc``) but not the cumulative
    factors.  They are reconstructed up to one multiplicative constant per
    security: ``cum(t) = C / prod_{s<=t} factor(s)``.  ``C`` is the factor
    history before 1961, which the export does not carry.  For
    ``dlycumfacshr`` the daily factor comes from the committed distributions
    file (``1 + sum(disfacshr)`` on each ex-date, CRSP's own convention).  The
    only reader (the Table 9B volume adjustment) compares volumes inside one
    stock's window, where ``C`` cancels; we checked the within-security ratio
    against the shipped reference for every stock-day of 1984-1989 and 99.995%
    agree to 1e-9.

``SecurityHdrFlg`` and the header's ``UesIndustry`` / ``NasdCompNo`` /
``NasdDissUno``
    The export carries the first (on the header record) but not the last
    three.  They are written as null columns so the schema is unchanged; no
    reader uses them.

``MthCumFacPr`` / ``MthCumFacShr``
    Absent from the monthly export.  Written as null columns; no reader uses
    them (the factors the pipeline reads are the daily ones).

The daily export ends 2026-03-31 while the shipped reference runs to
2026-06-30; the quarterly rows are simply not in the committed file.  The
scored sample ends 2002, so the replication is unaffected.

Everything else is a straight projection: the export carries a superset of the
columns the readers select, so the builders select, cast and de-duplicate to
the reference schema.  ``data/metadata/lfs_inputs_check.json`` records the row
counts and per-year content hashes of the result.
"""

from __future__ import annotations

import ctypes
import datetime as dt
import gc
import hashlib
import json
import os
import resource
import time
from collections.abc import Callable, Iterable
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

from project.paths import ROOT

# --------------------------------------------------------------------------
# Committed inputs and local outputs (always this checkout, never the shared
# tree: the point of the LFS path is to build from the committed files).
# --------------------------------------------------------------------------
CRSP_DIR = ROOT / "data" / "raw" / "crsp"
GOYAL_DIR = ROOT / "data" / "raw" / "goyal_welch"
META_DIR = ROOT / "data" / "metadata"
RAW_DIR = ROOT / "data" / "raw" / "wrds_api"
PROCESSED_DAILY = ROOT / "data" / "processed" / "crsp" / "daily"

DAILY_PARTS = META_DIR / "daily_stocks_storage_parts.json"
DAILY_ARCHIVE = CRSP_DIR / "daily_stocks_1961_2026q1.csv.gz"
DAILY_INDEXES_CSV = CRSP_DIR / "daily_indexes_1961_2026q2.csv.gz"
DELISTING_CSV = CRSP_DIR / "delisting_1961_2026q2.csv.gz"
DISTRIBUTIONS_CSV = CRSP_DIR / "distributions_1961_2026q2.csv.gz"
MONTHLY_STOCKS_CSV = CRSP_DIR / "monthly_stocks_1961_2026q2.csv.gz"
DFSCX_CSV = CRSP_DIR / "dfscx_monthly_1981_2026q2.csv"
GOYAL_XLS = GOYAL_DIR / "PredictorData_original_2005.xls"

# --------------------------------------------------------------------------
# Schemas: the reference parquet files the readers were written against.
# --------------------------------------------------------------------------
DAILY_SOURCE = [
    "permno", "permco", "dlycaldt", "secinfostartdt", "secinfoenddt",
    "shrstartdt", "shrenddt", "primaryexch", "conditionaltype",
    "tradingstatusflg", "securitytype", "securitysubtype", "sharetype",
    "usincflg", "issuertype", "siccd", "naics", "ticker", "hdrcusip",
    "dlydelflg", "dlyprc", "dlyprcflg", "dlycap", "dlyret", "dlyretx",
    "dlyretmissflg", "dlyvol", "dlyclose", "dlylow", "dlyhigh", "dlybid",
    "dlyask", "dlyopen", "dlynumtrd", "dlyfacprc", "shrout",
]
DAILY_API = DAILY_SOURCE[:-1] + ["dlycumfacpr", "dlycumfacshr", "shrout"]
# CSV header -> API name.  The two cumulative factors are derived, not read.
DAILY_CSV = {
    "PERMNO": "permno", "PERMCO": "permco", "DlyCalDt": "dlycaldt",
    "SecInfoStartDt": "secinfostartdt", "SecInfoEndDt": "secinfoenddt",
    "ShrStartDt": "shrstartdt", "ShrEndDt": "shrenddt",
    "PrimaryExch": "primaryexch", "ConditionalType": "conditionaltype",
    "TradingStatusFlg": "tradingstatusflg", "SecurityType": "securitytype",
    "SecuritySubType": "securitysubtype", "ShareType": "sharetype",
    "USIncFlg": "usincflg", "IssuerType": "issuertype", "SICCD": "siccd",
    "NAICS": "naics", "Ticker": "ticker", "HdrCUSIP": "hdrcusip",
    "DlyDelFlg": "dlydelflg", "DlyPrc": "dlyprc", "DlyPrcFlg": "dlyprcflg",
    "DlyCap": "dlycap", "DlyRet": "dlyret", "DlyRetx": "dlyretx",
    "DlyRetMissFlg": "dlyretmissflg", "DlyVol": "dlyvol",
    "DlyClose": "dlyclose", "DlyLow": "dlylow", "DlyHigh": "dlyhigh",
    "DlyBid": "dlybid", "DlyAsk": "dlyask", "DlyOpen": "dlyopen",
    "DlyNumTrd": "dlynumtrd", "DlyFacPrc": "dlyfacprc", "ShrOut": "shrout",
}
# Security-header fields the daily rows also carry; the header is the last
# non-delisting record of each security.
HEADER_CSV = {
    "SecInfoStartDt": "secinfostartdt", "SecInfoEndDt": "secinfoenddt",
    "SecurityBegDt": "securitybegdt", "SecurityEndDt": "securityenddt",
    "SecurityHdrFlg": "securityhdrflg", "HdrCUSIP": "hdrcusip",
    "HdrCUSIP9": "hdrcusip9", "CUSIP": "cusip", "CUSIP9": "cusip9",
    "PrimaryExch": "primaryexch", "ConditionalType": "conditionaltype",
    "ExchangeTier": "exchangetier", "TradingStatusFlg": "tradingstatusflg",
    "SecurityNm": "securitynm", "ShareClass": "shareclass",
    "USIncFlg": "usincflg", "IssuerType": "issuertype",
    "SecurityType": "securitytype", "SecuritySubType": "securitysubtype",
    "ShareType": "sharetype", "SecurityActiveFlg": "securityactiveflg",
    "DelActionType": "delactiontype", "DelStatusType": "delstatustype",
    "DelReasonType": "delreasontype", "DelPaymentType": "delpaymenttype",
    "Ticker": "ticker", "TradingSymbol": "tradingsymbol",
    "PERMCO": "permco", "SICCD": "siccd", "NAICS": "naics",
    "ICBIndustry": "icbindustry", "IssuerNm": "issuernm",
}
HEADER_API = [
    "permno", "secinfostartdt", "secinfoenddt", "securitybegdt",
    "securityenddt", "securityhdrflg", "hdrcusip", "hdrcusip9", "cusip",
    "cusip9", "primaryexch", "conditionaltype", "exchangetier",
    "tradingstatusflg", "securitynm", "shareclass", "usincflg", "issuertype",
    "securitytype", "securitysubtype", "sharetype", "securityactiveflg",
    "delactiontype", "delstatustype", "delreasontype", "delpaymenttype",
    "ticker", "tradingsymbol", "permco", "siccd", "naics", "icbindustry",
    "uesindustry", "nasdcompno", "nasdissuno", "issuernm",
]
HEADER_MISSING = ("uesindustry", "nasdcompno", "nasdissuno")

MONTHLY_API = [
    "permno", "permco", "mthcaldt", "secinfostartdt", "secinfoenddt",
    "shrstartdt", "shrenddt", "primaryexch", "conditionaltype",
    "tradingstatusflg", "securitytype", "securitysubtype", "sharetype",
    "usincflg", "issuertype", "siccd", "naics", "ticker", "hdrcusip",
    "mthdelflg", "mthprc", "mthprcflg", "mthcap", "mthret", "mthretx",
    "mthretflg", "mthvol", "mthvolflg", "mthcumfacpr", "mthcumfacshr",
    "shrout",
]
MONTHLY_CSV = {
    "PERMNO": "permno", "PERMCO": "permco", "MthCalDt": "mthcaldt",
    "SecInfoStartDt": "secinfostartdt", "SecInfoEndDt": "secinfoenddt",
    "ShrStartDt": "shrstartdt", "ShrEndDt": "shrenddt",
    "PrimaryExch": "primaryexch", "ConditionalType": "conditionaltype",
    "TradingStatusFlg": "tradingstatusflg", "SecurityType": "securitytype",
    "SecuritySubType": "securitysubtype", "ShareType": "sharetype",
    "USIncFlg": "usincflg", "IssuerType": "issuertype", "SICCD": "siccd",
    "NAICS": "naics", "Ticker": "ticker", "HdrCUSIP": "hdrcusip",
    "MthDelFlg": "mthdelflg", "MthPrc": "mthprc", "MthPrcFlg": "mthprcflg",
    "MthCap": "mthcap", "MthRet": "mthret", "MthRetx": "mthretx",
    "MthRetFlg": "mthretflg", "MthVol": "mthvol", "MthVolFlg": "mthvolflg",
    "ShrOut": "shrout",
}
MONTHLY_MISSING = ("mthcumfacpr", "mthcumfacshr")

DELISTING_API = [
    "permno", "delistingdt", "deldtprc", "deldtprcflg", "delactiontype",
    "delstatustype", "delreasontype", "delpaymenttype", "delpermno",
    "delpermco", "delret", "delretmisstype", "delnextdt", "delnextprc",
    "delnextprcflg", "delamtdt", "deldivamt", "deldistype", "deldlydt",
]
DELISTING_COLS = {
    "permno": "permno", "delistingdt": "delistingdt", "deldtprc": "deldtprc",
    "deldtprcflg": "deldtprcflg", "delactiontype": "delactiontype",
    "delstatustype": "delstatustype", "delreasontype": "delreasontype",
    "delpaymenttype": "delpaymenttype", "delpermno": "delpermno",
    "delpermco": "delpermco", "delret": "delret",
    "delretmisstype": "delretmisstype", "delnextdt": "delnextdt",
    "delnextprc": "delnextprc", "delnextprcflg": "delnextprcflg",
    "delamtdt": "delamtdt", "deldivamt": "deldivamt",
    "deldistype": "deldistype", "deldlydt": "deldlydt",
}

INDEX_API = [
    "dlycaldt", "vwretd", "vwretx", "vwtotval", "vwusdval", "vwtotcnt",
    "vwusdcnt", "ewretd", "ewretx", "ewtotval", "ewusdval", "ewtotcnt",
    "ewusdcnt", "sprtrn", "spindx",
]

# --------------------------------------------------------------------------
# dtypes
# --------------------------------------------------------------------------
_DATE_COLS = {
    "dlycaldt", "secinfostartdt", "secinfoenddt", "shrstartdt", "shrenddt",
    "mthcaldt", "caldt", "securitybegdt", "securityenddt", "delistingdt", "delnextdt",
    "delamtdt", "deldlydt",
}
_INT_COLS = {
    "permno", "permco", "siccd", "shrout", "dlynumtrd", "vwtotcnt",
    "vwusdcnt", "ewtotcnt", "ewusdcnt", "delpermno", "delpermco",
    "nasdcompno", "nasdissuno",
}
_STRING_COLS = {
    "primaryexch", "conditionaltype", "tradingstatusflg", "securitytype",
    "securitysubtype", "sharetype", "usincflg", "issuertype", "naics",
    "ticker", "hdrcusip", "dlydelflg", "dlyprcflg", "dlyretmissflg",
    "mthdelflg", "mthprcflg", "mthretflg", "mthvolflg", "securityhdrflg",
    "hdrcusip9", "cusip", "cusip9", "exchangetier", "securitynm",
    "shareclass", "securityactiveflg", "delactiontype", "delstatustype",
    "delreasontype", "delpaymenttype", "tradingsymbol", "icbindustry",
    "uesindustry", "issuernm", "deldtprcflg", "delretmisstype",
    "delnextprcflg", "deldistype",
}


def _type(name: str) -> pa.DataType:
    if name in _DATE_COLS:
        return pa.date32()
    if name in _INT_COLS:
        return pa.int64()
    if name in _STRING_COLS:
        return pa.string()
    return pa.float64()


def _schema(names: Iterable[str]) -> pa.schema:
    return pa.schema([(n, _type(n)) for n in names])


DAILY_SCHEMA = _schema(DAILY_API)
HEADER_SCHEMA = _schema(HEADER_API)
MONTHLY_SCHEMA = _schema(MONTHLY_API)
DELISTING_SCHEMA = _schema(DELISTING_API)
INDEX_SCHEMA = _schema(INDEX_API)


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def _rss_mb() -> float:
    """Peak resident set size of this process, in MB."""
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def _trim_memory() -> None:
    """Hand freed arenas back to the OS.

    The importer converts CSV blocks into pandas frames with dozens of string
    columns; the allocators (glibc and Arrow's) keep those arenas resident even
    after the frame dies, so without this the peak grows with the rows read
    rather than with the block.
    """
    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass
    try:
        pa.default_memory_pool().release_unused()
    except (AttributeError, NotImplementedError):
        pass


def _sha256(path: Path, chunk: int = 8 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def _is_string_dtype(dtype: object) -> bool:
    """True for a column that holds strings, whatever pandas calls the dtype.

    The vendor's string columns arrive as one of: a plain ``object`` column
    (pandas 2, pyarrow's historical default), a pandas ``StringDtype`` (python
    or pyarrow storage; what Arrow's ``to_pandas()`` returns under pandas 3),
    or an ``ArrowDtype`` whose pyarrow type is ``string``/``large_string``.
    An exact ``dtype == object`` test only caught the first, which is why the
    markers leaked through under pandas 3.
    """
    if dtype == object or isinstance(dtype, pd.StringDtype):
        return True
    if isinstance(dtype, pd.ArrowDtype):
        arrow_type = dtype.pyarrow_dtype
        return pa.types.is_string(arrow_type) or pa.types.is_large_string(arrow_type)
    return False


def _null_markers(df: pd.DataFrame) -> pd.DataFrame:
    """The web export writes ``N/A`` or ``NA`` for a missing string.

    Only an exact cell value of ``N/A`` or ``NA`` becomes null: ``NAN``,
    ``na``, `` NA`` and ``NASDAQ`` stay as they are.  Empty cells are already
    null from the CSV read (``null_values=[""]``), not from this function.

    Only string columns are inspected.  Numeric and date columns are typed by
    ``_type`` (int64, float64, date32), so they can never match a marker and
    their values, dtypes and parquet schema are unchanged.
    """
    for col in df.columns:
        s = df[col]
        if not _is_string_dtype(s.dtype):
            continue
        mask = s.isin(["N/A", "NA"])
        if mask.any():
            df[col] = s.mask(mask)
    return df


def _cast_ints(df: pd.DataFrame) -> pd.DataFrame:
    for col in df.columns:
        if col in _INT_COLS and str(df[col].dtype) not in ("int64", "Int64"):
            df[col] = df[col].astype("Int64")
    return df


def _write_table(df: pd.DataFrame, schema: pa.schema, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    table = pa.Table.from_pandas(df, schema=schema, preserve_index=False)
    pq.write_table(table, path, compression="snappy")


def _read_csv(path: Path, columns: dict[str, str]) -> pd.DataFrame:
    """Read the selected CSV columns with the API names and types."""
    csv_names = list(columns)
    types = {c: _type(columns[c]) for c in csv_names}
    opts = pacsv.ConvertOptions(
        include_columns=csv_names, column_types=types,
        null_values=[""], strings_can_be_null=True,
    )
    table = pacsv.read_csv(path, convert_options=opts)
    df = table.rename_columns([columns[c] for c in table.column_names]).to_pandas()
    return _cast_ints(_null_markers(df))


# --------------------------------------------------------------------------
# 1. assemble the daily archive from its committed parts
# --------------------------------------------------------------------------
def assemble_daily_archive(dest: Path = DAILY_ARCHIVE,
                           manifest_path: Path = DAILY_PARTS,
                           force: bool = False,
                           log: Callable[[str], None] = print) -> Path:
    """Concatenate the byte-range parts, verify every checksum, refuse a mismatch.

    The parts are consecutive byte ranges of one gzip stream, not standalone
    gzip files, so they are copied in order.  Each part's size and sha256 are
    checked before it is used, and the assembled file's sha256 must equal the
    manifest's ``original_sha256``; any mismatch raises and leaves no output.
    """
    manifest = json.loads(Path(manifest_path).read_text())
    expected = manifest["original_sha256"]
    parts = [ROOT / p["file"] for p in manifest["parts"]]

    if dest.exists() and not force:
        if dest.stat().st_size == manifest["original_bytes"] and _sha256(dest) == expected:
            log(f"daily archive present and verified: {dest}")
            return dest
        log("daily archive present but does not match the manifest; rebuilding")

    for part, info in zip(parts, manifest["parts"]):
        if not part.exists():
            raise FileNotFoundError(f"missing daily archive part: {part}")
        size = part.stat().st_size
        if size != info["bytes"]:
            raise ValueError(
                f"{part.name}: size {size} != manifest {info['bytes']}")
        digest = _sha256(part)
        if digest != info["sha256"]:
            raise ValueError(
                f"{part.name}: sha256 {digest} != manifest {info['sha256']}")
        log(f"verified {part.name} ({size} bytes)")

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    h = hashlib.sha256()
    with open(tmp, "wb") as out:
        for part in parts:
            with open(part, "rb") as fh:
                for block in iter(lambda: fh.read(8 << 20), b""):
                    h.update(block)
                    out.write(block)
    if h.hexdigest() != expected:
        tmp.unlink(missing_ok=True)
        raise ValueError(
            f"assembled archive sha256 {h.hexdigest()} != manifest {expected}")
    os.replace(tmp, dest)
    log(f"assembled {dest} ({dest.stat().st_size} bytes, sha256 verified)")
    return dest


# --------------------------------------------------------------------------
# 2. daily stocks: the streaming build, and the security header
# --------------------------------------------------------------------------
def _share_factors(path: Path = DISTRIBUTIONS_CSV) -> dict[int, tuple[np.ndarray, np.ndarray]]:
    """Per permno, the cumulative product of CRSP's daily share factor.

    CRSP's factor on an ex-date is ``1 + sum(disfacshr)`` over that date's
    distribution rows (a 4:1 split has ``disfacshr = -0.75``).  Returns, per
    permno, the sorted ex-dates (days since epoch) and the running product.
    """
    dist = pd.read_csv(path, usecols=["permno", "disexdt", "disfacshr"],
                       dtype={"permno": "int64", "disexdt": "string",
                              "disfacshr": "float64"})
    ev = dist.groupby(["permno", "disexdt"], as_index=False)["disfacshr"].sum()
    ev["f"] = 1.0 + ev["disfacshr"]
    ev = ev[ev["f"].ne(1.0)].copy()
    # A zero factor is a total distribution; keep the series finite.
    ev["f"] = ev["f"].clip(lower=1e-12)
    ev["day"] = pd.to_datetime(ev["disexdt"]).values.astype("datetime64[D]").astype(np.int64)
    out: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    for permno, g in ev.sort_values("day").groupby("permno", sort=False):
        days = g["day"].to_numpy(np.int64)
        cp = np.concatenate([[1.0], np.cumprod(g["f"].to_numpy(float))])
        out[int(permno)] = (days, cp)
    return out


def import_daily_stocks(archive: Path = DAILY_ARCHIVE,
                        out_dir: Path = RAW_DIR / "daily_stocks",
                        header_path: Path = RAW_DIR / "security_info_header.parquet",
                        distributions: Path = DISTRIBUTIONS_CSV,
                        log: Callable[[str], None] = print) -> dict:
    """Stream the archive into per-year parquet plus the security header.

    Rows arrive sorted by permno then date, so one security is buffered at a
    time: that is what makes the cumulative factors (a running product) and
    the header (the security's last record) exact without holding the 102M-row
    file in memory.
    """
    shares = _share_factors(distributions)
    out_dir.mkdir(parents=True, exist_ok=True)
    header_path.parent.mkdir(parents=True, exist_ok=True)

    csv_names = list(dict.fromkeys([*DAILY_CSV, *HEADER_CSV]))
    types = {c: _type(DAILY_CSV.get(c) or HEADER_CSV[c]) for c in csv_names}
    opts = pacsv.ConvertOptions(
        include_columns=csv_names, column_types=types,
        null_values=[""], strings_can_be_null=True,
    )
    reader = pacsv.open_csv(archive, convert_options=opts,
                            read_options=pacsv.ReadOptions(block_size=8 << 20))

    writers: dict[int, pq.ParquetWriter] = {}
    year_buffers: dict[int, list[pa.Table]] = {}
    year_rows: dict[int, int] = {}
    header_rows: list[dict] = []
    pending: pa.Table | None = None
    finalized: set[int] = set()
    rows = 0

    def flush_year(year: int) -> None:
        """Write the buffered rows as one large row group.

        A row group per security would leave ~660k row groups and their
        footers in memory; ~20k rows keeps the count near 5k.
        """
        parts = year_buffers.pop(year, None)
        if not parts:
            return
        writer = writers.get(year)
        if writer is None:
            writer = pq.ParquetWriter(
                out_dir / f"{year}.parquet", DAILY_SCHEMA,
                compression="snappy", use_dictionary=False)
            writers[year] = writer
        writer.write_table(pa.concat_tables(parts))
        year_rows[year] = 0

    def emit(part: pa.Table, permno: int) -> None:
        nonlocal rows
        days = part["dlycaldt"].cast(pa.int32()).to_numpy(zero_copy_only=False)
        step = np.diff(days)
        if step.size and np.any(step < 0):
            where = int(np.flatnonzero(step < 0)[0])
            raise ValueError(
                f"permno {permno}: rows are not sorted by date "
                f"(out of order near row {where})")
        if step.size and np.any(step == 0):
            # The export repeats a security-day when several distributions
            # share the ex-date; the selected columns are then identical (the
            # WRDS download's SELECT DISTINCT collapses the same rows).
            keep = np.ones(days.size, dtype=bool)
            keep[1:] = step != 0
            part = part.filter(pa.array(keep))
            days = days[keep]
        fac = part["dlyfacprc"].cast(pa.float64()).fill_null(1.0).to_numpy(
            zero_copy_only=False)
        fac = np.where(np.isfinite(fac) & (fac > 0), fac, 1.0)
        cumpr = 1.0 / np.cumprod(fac)
        ev = shares.get(permno)
        if ev is None:
            cumshr = np.ones(len(days))
        else:
            exdays, cp = ev
            cumshr = 1.0 / cp[np.searchsorted(exdays, days, side="right")]

        # The header is the security's last non-delisting record, preferring
        # the row the export itself flags as the header record.
        live = np.flatnonzero(pc.fill_null(
            pc.invert(pc.equal(part["dlydelflg"], "Y")), False
        ).to_numpy(zero_copy_only=False))
        if live.size == 0:
            live = np.arange(part.num_rows)
        flagged = pc.fill_null(pc.equal(part["securityhdrflg"], "Y"), False
                               ).to_numpy(zero_copy_only=False)
        cand = live[flagged[live]]
        pick = int(cand[-1]) if cand.size else int(live[-1])
        record = part.slice(pick, 1).to_pylist()[0]
        header_rows.append({name: record.get(name) for name in HEADER_API})

        years = pc.year(part["dlycaldt"]).to_numpy(zero_copy_only=False)
        base = part.append_column("dlycumfacpr", pa.array(cumpr, pa.float64()))
        base = base.append_column("dlycumfacshr", pa.array(cumshr, pa.float64()))
        base = base.select(DAILY_API)
        for year in np.unique(years):
            year = int(year)
            sub = base.filter(pa.array(years == year))
            year_buffers.setdefault(year, []).append(sub)
            year_rows[year] = year_rows.get(year, 0) + sub.num_rows
            if year_rows[year] >= 20_000:
                flush_year(year)
        rows += len(days)

    def emit_security(part: pa.Table, permno: int) -> None:
        if permno in finalized:
            raise ValueError(
                f"permno {permno} appears after a later security: the "
                "export is not sorted by (permno, date)")
        finalized.add(permno)
        emit(part, permno)

    for batch in reader:
        # Stay in Arrow between blocks: only one security (~2k rows) becomes a
        # pandas frame at a time, so the Python-string churn that would other-
        # wise grow with the 102M-row archive is bounded by that frame.
        names = [DAILY_CSV.get(c) or HEADER_CSV[c] for c in batch.schema.names]
        table = pa.Table.from_batches([batch]).rename_columns(names)
        for name in _STRING_COLS:
            if name not in table.column_names:
                continue
            col = table[name]
            mask = pc.fill_null(
                pc.is_in(col, value_set=pa.array(["N/A", "NA"])), False)
            if pc.any(mask).as_py():
                table = table.set_column(
                    table.schema.get_field_index(name), name,
                    pc.if_else(mask, pa.scalar(None, col.type), col))
        if pending is not None:
            table = pa.concat_tables([pending, table])
        permnos = table["permno"].to_numpy(zero_copy_only=False)
        last = int(permnos[-1])
        n_last = int((permnos == last).sum())
        done = table.slice(0, table.num_rows - n_last)
        pending = table.slice(table.num_rows - n_last)
        if done.num_rows == 0:
            continue
        pn = done["permno"].to_numpy(zero_copy_only=False)
        cuts = np.flatnonzero(np.diff(pn)) + 1
        starts = np.concatenate([[0], cuts]).tolist()
        ends = np.concatenate([cuts, [len(pn)]]).tolist()
        for start, end in zip(starts, ends):
            emit_security(done.slice(int(start), int(end - start)), int(pn[start]))
        if len(finalized) % 1000 < 1:
            _trim_memory()
            log(f"  daily: {len(finalized)} securities, {rows:,} rows, "
                f"peak RSS {_rss_mb():.0f} MB, arrow "
                f"{pa.default_memory_pool().bytes_allocated() / 1e6:.0f} MB")

    if pending is not None and pending.num_rows:
        pn = pending["permno"].to_numpy(zero_copy_only=False)
        cuts = np.flatnonzero(np.diff(pn)) + 1
        starts = np.concatenate([[0], cuts]).tolist()
        ends = np.concatenate([cuts, [len(pn)]]).tolist()
        for start, end in zip(starts, ends):
            emit_security(pending.slice(int(start), int(end - start)),
                          int(pn[start]))
    for year in sorted(year_buffers):
        flush_year(year)
    for writer in writers.values():
        writer.close()

    header = pd.DataFrame(header_rows)
    for name in HEADER_API:
        if name not in header.columns:
            header[name] = None
    header = header[HEADER_API]
    _write_table(header, HEADER_SCHEMA, header_path)
    log(f"daily stocks: {rows:,} rows, {len(finalized):,} securities, "
        f"{len(writers)} yearly files; header: {len(header):,} rows")
    return {"rows": rows, "permnos": len(finalized),
            "years": sorted(writers), "header_rows": len(header)}


# --------------------------------------------------------------------------
# 3. the small CSV exports
# --------------------------------------------------------------------------
def import_daily_indexes(csv: Path = DAILY_INDEXES_CSV,
                         out: Path = RAW_DIR / "daily_indexes.parquet") -> dict:
    df = _read_csv(csv, {c: c for c in INDEX_API})
    _write_table(df[INDEX_API], INDEX_SCHEMA, out)
    return {"rows": len(df)}


def import_delisting(csv: Path = DELISTING_CSV,
                     out: Path = RAW_DIR / "delisting.parquet") -> dict:
    df = _read_csv(csv, DELISTING_COLS)
    _write_table(df[DELISTING_API], DELISTING_SCHEMA, out)
    return {"rows": len(df)}


def import_monthly_stocks(csv: Path = MONTHLY_STOCKS_CSV,
                          out: Path = RAW_DIR / "monthly_stocks.parquet",
                          log: Callable[[str], None] = print) -> dict:
    """Project the monthly export to the reference schema.

    The export is sorted by permno and month, so it is de-duplicated one
    security at a time (the vendor repeats rows; the WRDS download used
    ``SELECT DISTINCT``).
    """
    csv_names = list(MONTHLY_CSV)
    types = {c: _type(MONTHLY_CSV[c]) for c in csv_names}
    opts = pacsv.ConvertOptions(
        include_columns=csv_names, column_types=types,
        null_values=[""], strings_can_be_null=True,
    )
    reader = pacsv.open_csv(csv, convert_options=opts,
                            read_options=pacsv.ReadOptions(block_size=16 << 20))
    writer = pq.ParquetWriter(out, MONTHLY_SCHEMA, compression="snappy")
    pending: pd.DataFrame | None = None
    total = 0
    permnos = 0
    buffer: list[pa.Table] = []
    buffered = 0

    def emit(group: pd.DataFrame) -> None:
        nonlocal total, buffered
        group = group.sort_values("mthcaldt", kind="stable")
        group = group.drop_duplicates(subset=[c for c in MONTHLY_API
                                              if c not in MONTHLY_MISSING],
                                      keep="last")
        for name in MONTHLY_MISSING:
            group[name] = np.nan
        buffer.append(pa.Table.from_pandas(
            group[MONTHLY_API], schema=MONTHLY_SCHEMA, preserve_index=False))
        buffered += len(group)
        total += len(group)

    for batch in reader:
        table = pa.Table.from_batches([batch])
        frame = table.rename_columns(
            [MONTHLY_CSV[c] for c in table.column_names]).to_pandas()
        frame = _cast_ints(_null_markers(frame))
        if pending is not None:
            frame = pd.concat([pending, frame], ignore_index=True)
        last = int(frame["permno"].iloc[-1])
        done = frame[frame["permno"] != last]
        pending = frame[frame["permno"] == last]
        if done.empty:
            continue
        for _permno, group in done.groupby("permno", sort=False):
            emit(group)
            permnos += 1
        if buffered >= 250_000:
            writer.write_table(pa.concat_tables(buffer))
            buffer, buffered = [], 0
    if pending is not None and not pending.empty:
        for _permno, group in pending.groupby("permno", sort=False):
            emit(group)
            permnos += 1
    if buffer:
        writer.write_table(pa.concat_tables(buffer))
    writer.close()
    log(f"monthly stocks: {total:,} rows, {permnos:,} securities")
    return {"rows": total, "permnos": permnos}


def import_dfscx(csv: Path = DFSCX_CSV,
                 out: Path = RAW_DIR / "dfscx_monthly.parquet") -> dict:
    df = pd.read_csv(csv)
    df = df.rename(columns={c: c.lower() for c in df.columns})
    df["caldt"] = pd.to_datetime(df["caldt"]).dt.date
    for col in ("crsp_fundno", "mtna", "mret", "mnav"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df[["caldt", "crsp_fundno", "mtna", "mret", "mnav"]]
    _write_table(df, _schema(["caldt", "crsp_fundno", "mtna", "mret", "mnav"]), out)
    return {"rows": len(df)}


# --------------------------------------------------------------------------
# 4. the factor series the Ibbotson tables read
# --------------------------------------------------------------------------
def _goyal_monthly(path: Path = GOYAL_XLS) -> pd.DataFrame:
    if Path(path).suffix.lower() == ".csv":  # the unit tests use a small CSV
        gw = pd.read_csv(path)
    else:
        gw = pd.read_excel(path, sheet_name="Monthly")
    gw = gw[pd.to_numeric(gw["yyyymm"], errors="coerce").notna()].copy()
    gw["yyyymm"] = gw["yyyymm"].astype(int)
    gw["caldt"] = (pd.to_datetime(gw["yyyymm"].astype(str), format="%Y%m")
                   + pd.offsets.MonthEnd(0)).dt.date
    return gw


def import_sp500_monthly(goyal: Path = GOYAL_XLS,
                         out: Path = RAW_DIR / "sp500_monthly.parquet") -> dict:
    """The value-weighted S&P return from Goyal-Welch's ``CRSP_SPvw``.

    The WRDS ``crsp.msp500`` table is not in the committed files.  The paper's
    Table 4 sample ends 2002, inside the 2005 workbook's coverage; over
    1961-2005 ``CRSP_SPvw`` matches the shipped ``vwretd`` to 1.2e-3 (mean
    3.4e-5), and ``vwretx`` is the same series excluding dividends.
    """
    gw = _goyal_monthly(goyal)
    df = pd.DataFrame({
        "caldt": gw["caldt"],
        "vwretd": pd.to_numeric(gw["CRSP_SPvw"], errors="coerce"),
        "vwretx": pd.to_numeric(gw["CRSP_SPvwx"], errors="coerce"),
    }).dropna(subset=["vwretd"])
    df = df[df["caldt"] >= dt.date(1961, 1, 31)]
    _write_table(df, _schema(["caldt", "vwretd", "vwretx"]), out)
    return {"rows": len(df)}


def import_treasuries_monthly(goyal: Path = GOYAL_XLS,
                              out: Path = RAW_DIR / "treasuries_monthly.parquet") -> dict:
    """The 30-day bill return from Goyal-Welch's ``Rfree``.

    ``crsp.mcti`` is not in the committed files.  ``Rfree`` is the one-month
    bill rate (decimal); against the shipped ``t30ret`` over the Table 4
    sample its largest gap is 3.0e-3 (mean 3.5e-4), while ``tbl`` (the bill
    rate level) is off by up to 0.14, so ``Rfree`` is the right series.
    """
    gw = _goyal_monthly(goyal)
    df = pd.DataFrame({
        "caldt": gw["caldt"],
        "t30ret": pd.to_numeric(gw["Rfree"], errors="coerce"),
    }).dropna(subset=["t30ret"])
    df = df[df["caldt"] >= dt.date(1961, 1, 31)]
    _write_table(df, _schema(["caldt", "t30ret"]), out)
    return {"rows": len(df)}


# --------------------------------------------------------------------------
# 5. the SIC fallback cache (derived from the processed panel)
# --------------------------------------------------------------------------
def build_sic_fallback(log: Callable[[str], None] = print) -> dict:
    """Write the panel-derived SIC fallback cache the cohort build reads.

    The cohort build would create it on first use; building it here means
    every input exists after step 02.  It is a pure function of the processed
    panel (the earliest nonzero SIC per security).
    """
    from project.sectors import default_cache_path, earliest_known_sic

    path = default_cache_path()
    sic = earliest_known_sic(cache_path=path)
    log(f"sic fallback: {len(sic):,} securities -> {path}")
    return {"securities": len(sic), "path": str(path)}


# --------------------------------------------------------------------------
# 6. one command
# --------------------------------------------------------------------------
def build_all(force: bool = False,
              log: Callable[[str], None] | None = None) -> list[dict]:
    """Assemble and build every input; returns one timing record per step."""
    log = log or (lambda message: print(message, flush=True))
    steps: list[dict] = []

    def run(name: str, fn: Callable[[], dict]) -> None:
        start = time.time()
        log(f"[{name}] starting")
        info = fn() or {}
        elapsed = time.time() - start
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
        steps.append({"step": name, "seconds": round(elapsed, 1),
                      "max_rss_mb": round(peak), **info})
        log(f"[{name}] done in {elapsed:.1f}s (peak RSS {peak:.0f} MB)")

    run("assemble", lambda: {"archive": str(assemble_daily_archive(force=force, log=log))})
    run("daily_stocks", lambda: import_daily_stocks(log=log))
    run("daily_indexes", import_daily_indexes)
    run("delisting", import_delisting)
    run("monthly_stocks", lambda: import_monthly_stocks(log=log))
    run("dfscx", import_dfscx)
    run("sp500_monthly", import_sp500_monthly)
    run("treasuries_monthly", import_treasuries_monthly)
    return steps


if __name__ == "__main__":  # pragma: no cover - thin CLI
    build_all(force="--force" in os.sys.argv)
