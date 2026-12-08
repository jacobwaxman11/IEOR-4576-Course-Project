"""Build every input the replication and extensions need.

    .venv/bin/python scripts/01_get_data.py
    .venv/bin/python scripts/01_get_data.py --only daily_stocks --years 1961-1965

Licensed CRSP observations are never shipped by the public repository. Each
researcher downloads them with their own authorized WRDS subscription. WRDS
tables come through one connection via ``project.data.wrds_connection`` and are
streamed with server-side COPY, then stored as Parquet under the git-ignored
``data/raw/wrds_api/``. Public files (French library, Goyal-Welch) go to the
git-ignored ``data/raw/public/``. Existing outputs are skipped, so an
interrupted run resumes where it stopped.

A manifest with row counts, date bounds, a content fingerprint, SHA-256 and the
exact SQL is written to ``data/raw/wrds_api/manifest.json``. The committed
reference manifest under ``data/metadata/`` is never overwritten by a download.
Those records identify the data vintage; a later vendor release must be reviewed
as a new vintage rather than silently treated as the same input.

A WRDS table is identified by its rows, not by its file's bytes. The queries
use ``SELECT DISTINCT`` without ``ORDER BY``, so the server picks the row order
and two downloads of the same release can differ byte for byte; the Parquet
bytes also depend on the writer. :func:`content_fingerprint` hashes the rows as a
multiset, and ``--verify-reference`` recomputes it from the files on disk.
Public files are byte-exact downloads and are still compared by SHA-256.

Choices informed by the curated acquisition review in `report/DATA_REVIEW.md`:
- Stock data come from the quarterly library ``crsp_q_stock``; the annual
  ``crsp`` library ends a quarter or two earlier.
- The daily/monthly WRDS views append distribution columns, which repeats a
  security-day when several distributions share an ex-date. Those columns are
  not selected (distributions are downloaded separately) and rows are
  de-duplicated with SELECT DISTINCT. Rows that still repeat a key come from
  intra-day security-info or share-history changes and are resolved in
  02_build_dataset.py.
- ``dlyret`` already holds the delisting return on the ``dlydelflg = 'Y'`` row,
  so ``stkdelists.delret`` must not be compounded on top of the daily panel.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import tempfile
import time
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv
import pyarrow.parquet as pq
import yaml

from project.data import wrds_connection
from project.paths import DATA_RAW, ROOT, WRDS_API_DIR

PUBLIC_DIR = DATA_RAW / "public"
MANIFEST = WRDS_API_DIR / "manifest.json"
MANIFEST_REFERENCE = ROOT / "data" / "metadata" / "wrds_api_manifest.json"

DAILY_COLUMNS = [
    "permno",
    "permco",
    "dlycaldt",
    "secinfostartdt",
    "secinfoenddt",
    "shrstartdt",
    "shrenddt",
    "primaryexch",
    "conditionaltype",
    "tradingstatusflg",
    "securitytype",
    "securitysubtype",
    "sharetype",
    "usincflg",
    "issuertype",
    "siccd",
    "naics",
    "ticker",
    "hdrcusip",
    "dlydelflg",
    "dlyprc",
    "dlyprcflg",
    "dlycap",
    "dlyret",
    "dlyretx",
    "dlyretmissflg",
    "dlyvol",
    "dlyclose",
    "dlylow",
    "dlyhigh",
    "dlybid",
    "dlyask",
    "dlyopen",
    "dlynumtrd",
    "dlyfacprc",
    "dlycumfacpr",
    "dlycumfacshr",
    "shrout",
]
MONTHLY_COLUMNS = [
    "permno",
    "permco",
    "mthcaldt",
    "secinfostartdt",
    "secinfoenddt",
    "shrstartdt",
    "shrenddt",
    "primaryexch",
    "conditionaltype",
    "tradingstatusflg",
    "securitytype",
    "securitysubtype",
    "sharetype",
    "usincflg",
    "issuertype",
    "siccd",
    "naics",
    "ticker",
    "hdrcusip",
    "mthdelflg",
    "mthprc",
    "mthprcflg",
    "mthcap",
    "mthret",
    "mthretx",
    "mthretflg",
    "mthvol",
    "mthvolflg",
    "mthcumfacpr",
    "mthcumfacshr",
    "shrout",
]

FRENCH_URL = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/"
FRENCH_FILES = [
    "F-F_Research_Data_Factors_CSV.zip",
    "F-F_Research_Data_Factors_daily_CSV.zip",
    "F-F_Momentum_Factor_CSV.zip",
    "F-F_Momentum_Factor_daily_CSV.zip",
    "F-F_ST_Reversal_Factor_CSV.zip",
    "F-F_ST_Reversal_Factor_daily_CSV.zip",
    "10_Portfolios_Prior_1_0_CSV.zip",
    "10_Portfolios_Prior_1_0_Daily_CSV.zip",
    "F-F_Research_Data_5_Factors_2x3_CSV.zip",
    "F-F_Research_Data_5_Factors_2x3_daily_CSV.zip",
    "49_Industry_Portfolios_CSV.zip",
    "49_Industry_Portfolios_daily_CSV.zip",
]


def wrds_tables(start: str) -> dict[str, tuple[str, str, tuple[str, str]]]:
    """name -> (sql, date column, (library, table) for column types); all but the daily panel."""

    def cols(c):
        return ", ".join(c)

    return {
        "monthly_stocks": (
            (
                f"SELECT DISTINCT {cols(MONTHLY_COLUMNS)} FROM crsp_q_stock.wrds_msfv2_query "
                f"WHERE mthcaldt >= '{start}'"
            ),
            "mthcaldt",
            ("crsp_q_stock", "wrds_msfv2_query"),
        ),
        "delisting": (
            f"SELECT * FROM crsp_q_stock.stkdelists WHERE delistingdt >= '{start}'",
            "delistingdt",
            ("crsp_q_stock", "stkdelists"),
        ),
        "distributions": (
            f"SELECT * FROM crsp_q_stock.stkdistributions WHERE disexdt >= '{start}'",
            "disexdt",
            ("crsp_q_stock", "stkdistributions"),
        ),
        "security_info_header": (
            "SELECT * FROM crsp_q_stock.stksecurityinfohdr",
            "securityenddt",
            ("crsp_q_stock", "stksecurityinfohdr"),
        ),
        "daily_indexes": (
            f"SELECT * FROM crsp_q_stock.wrds_dailyindexret_query WHERE dlycaldt >= '{start}'",
            "dlycaldt",
            ("crsp_q_stock", "wrds_dailyindexret_query"),
        ),
        "monthly_indexes": (
            f"SELECT * FROM crsp_q_stock.wrds_monthlyindexret_query WHERE mthcaldt >= '{start}'",
            "mthcaldt",
            ("crsp_q_stock", "wrds_monthlyindexret_query"),
        ),
        "sp500_monthly": (
            f"SELECT * FROM crsp.msp500 WHERE caldt >= '{start}'",
            "caldt",
            ("crsp", "msp500"),
        ),
        "treasuries_monthly": (
            f"SELECT * FROM crsp.mcti WHERE caldt >= '{start}'",
            "caldt",
            ("crsp", "mcti"),
        ),
        "size_deciles_monthly": (
            f"SELECT * FROM crsp.msix WHERE caldt >= '{start}'",
            "caldt",
            ("crsp", "msix"),
        ),
        "dfscx_monthly": (
            "SELECT * FROM crsp_q_mutualfunds.monthly_tna_ret_nav WHERE crsp_fundno = '008296'",
            "caldt",
            ("crsp_q_mutualfunds", "monthly_tna_ret_nav"),
        ),
        "ff_factors_daily": (
            f"SELECT * FROM ff.factors_daily WHERE date >= '{start}'",
            "date",
            ("ff", "factors_daily"),
        ),
        "ff_factors_monthly": (
            f"SELECT * FROM ff.factors_monthly WHERE date >= '{start}'",
            "date",
            ("ff", "factors_monthly"),
        ),
    }


def arrow_type(pg_type: str) -> pa.DataType:
    t = pg_type.upper()
    if "DATE" in t and "TIME" not in t:
        return pa.date32()
    if "TIMESTAMP" in t:
        return pa.timestamp("us")
    if any(k in t for k in ("DOUBLE", "FLOAT", "REAL", "NUMERIC", "DECIMAL")):
        return pa.float64()
    if any(k in t for k in ("INT", "SERIAL")):
        return pa.int64()
    if "BOOL" in t:
        return pa.bool_()
    return pa.string()


class Downloader:
    def __init__(self, timeout: str):
        print("Connecting to WRDS; approve the Duo push on your phone...", flush=True)
        self.db = wrds_connection(statement_timeout=timeout)
        self.raw = self.db.connection.connection
        self._types: dict[tuple[str, str], dict[str, pa.DataType]] = {}
        print("Connected.", flush=True)

    def types(self, library: str, table: str) -> dict[str, pa.DataType]:
        key = (library, table)
        if key not in self._types:
            desc = self.db.describe_table(library, table)
            self._types[key] = {r["name"]: arrow_type(str(r["type"])) for _, r in desc.iterrows()}
        return self._types[key]

    def copy_to_parquet(self, sql: str, out: Path, schema_src: tuple[str, str]) -> pa.Table:
        """Stream ``sql`` with server-side COPY into a typed Parquet file.

        The file appears at ``out`` only once it is complete: it is written to
        ``<out>.partial``, its row count is read back and checked, and then it is
        renamed into place. An interrupted run leaves no file at ``out`` (so a
        resumed run downloads it again) and no temporary CSV behind.
        """
        types = self.types(*schema_src)
        partial = out.with_name(out.name + ".partial")
        fd, tmp_name = tempfile.mkstemp(suffix=".csv", dir=out.parent)
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w") as tmp, self.raw.cursor() as cur:
                cur.copy_expert(f"COPY ({sql}) TO STDOUT WITH CSV HEADER", tmp)
            with tmp_path.open() as fh:
                header = fh.readline().strip().split(",")
            table = pacsv.read_csv(
                tmp_path,
                convert_options=pacsv.ConvertOptions(
                    column_types={c: types.get(c, pa.string()) for c in header},
                    strings_can_be_null=True,
                ),
            )
            pq.write_table(table, partial, compression="zstd")
            written = pq.ParquetFile(partial).metadata.num_rows
            if written != table.num_rows:
                raise RuntimeError(f"{partial}: wrote {written} rows, expected {table.num_rows}")
            os.replace(partial, out)
        finally:
            tmp_path.unlink(missing_ok=True)
            partial.unlink(missing_ok=True)
        return table

    def close(self):
        self.db.close()


#: The method behind :func:`content_fingerprint`; part of every fingerprint, so a change of
#: method can never be mistaken for a change of data.
CONTENT_FINGERPRINT_METHOD = "rows-multiset-v1"

#: Reference fields compared for a WRDS table: what the rows are, never how the file stores them.
WRDS_FIELDS = ("rows", "columns", "first_date", "last_date", "sql", "content_sha256")
#: Reference fields compared for a public file, which is a byte-exact download.
PUBLIC_FIELDS = ("url", "bytes", "sha256")

_FNV_PRIME = np.uint64(1099511628211)
#: The hash a null takes in any column, so a null never equals a filled-in value.
_NULL_HASH = np.uint64(0x9E3779B97F4A7C15)


def _column_hashes(column: pa.ChunkedArray | pa.Array) -> np.ndarray:
    """A stable 64-bit hash per row of one column.

    Strings are dictionary-encoded and each distinct value is hashed once (pandas'
    ``hash_array``), so a column of a few thousand tickers over millions of rows costs one
    gather.  Dates and timestamps are hashed as their integer values, booleans as 0/1.  A
    null hashes to :data:`_NULL_HASH` whatever the column's type.
    """
    if isinstance(column, pa.ChunkedArray):
        column = column.combine_chunks()
    kind = column.type
    if pa.types.is_string(kind) or pa.types.is_large_string(kind) or pa.types.is_binary(kind):
        encoded = pc.dictionary_encode(column)
        uniques = pd.util.hash_array(encoded.dictionary.to_numpy(zero_copy_only=False),
                                     categorize=False)
        if len(uniques):
            values = uniques[pc.fill_null(encoded.indices, 0).to_numpy(zero_copy_only=False)]
        else:
            values = np.zeros(len(column), dtype=np.uint64)
    else:
        if pa.types.is_date32(kind):
            column = column.cast(pa.int32())
        elif pa.types.is_date64(kind) or pa.types.is_timestamp(kind):
            column = column.cast(pa.int64())
        elif pa.types.is_boolean(kind):
            column = column.cast(pa.int8())
        zero = 0.0 if pa.types.is_floating(column.type) else 0
        values = pd.util.hash_array(pc.fill_null(column, zero).to_numpy(zero_copy_only=False))
    nulls = column.is_null().to_numpy(zero_copy_only=False)
    return np.where(nulls, _NULL_HASH, values)


def content_fingerprint(table: pa.Table) -> str:
    """SHA-256 of a table's rows as a multiset, independent of row order and file encoding.

    Each row gets a 64-bit hash that mixes its columns in column order (pandas' stable
    ``hash_array`` per column); the row hashes are sorted and hashed together with the method
    name and the schema (column names and types).  Two tables have the same fingerprint when
    they hold the same rows under the same schema, whatever order the server returned them in
    and however the Parquet file was written.
    """
    digest = hashlib.sha256(CONTENT_FINGERPRINT_METHOD.encode())
    digest.update(str(table.schema.remove_metadata()).encode())
    rows = np.zeros(table.num_rows, dtype=np.uint64)
    for column in table.columns:
        rows = (rows * _FNV_PRIME) ^ _column_hashes(column)
    rows.sort()
    digest.update(rows.astype("<u8", copy=False).tobytes())
    return digest.hexdigest()


def table_identity(table: pa.Table, date_col: str | None) -> dict:
    """The order-independent identity of a WRDS table: shape, date bounds and content."""
    dates = table.column(date_col) if date_col and date_col in table.column_names else None
    return {
        "rows": table.num_rows,
        "columns": table.num_columns,
        "first_date": str(pc.min(dates)) if dates is not None else None,
        "last_date": str(pc.max(dates)) if dates is not None else None,
        "content_sha256": content_fingerprint(table),
    }


def date_column(name: str) -> str | None:
    """The date column a manifest entry's bounds come from (for entries that do not name it)."""
    if name.startswith("daily_stocks/"):
        return "dlycaldt"
    spec = wrds_tables("1900-01-01").get(name)
    return spec[1] if spec else None


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def record(manifest: dict, name: str, path: Path, table: pa.Table, date_col: str, sql: str):
    manifest[name] = {
        "file": str(path.relative_to(ROOT)),
        **table_identity(table, date_col),
        "date_column": date_col,
        "bytes": path.stat().st_size,
        "sha256": sha256(path),
        "sql": sql,
        "downloaded_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }


def save_manifest(manifest: dict):
    """Write the local acquisition receipt without changing reference provenance."""
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")


def reference_differences(reference: dict, candidate: dict) -> list[str]:
    """One readable difference per changed/missing acquisition-manifest field.

    A WRDS table is compared on :data:`WRDS_FIELDS` (rows, schema size, date bounds, SQL and
    the order-independent content fingerprint); its file size and file SHA-256 are recorded
    but not compared, because they change with the row order the server chose and with the
    Parquet writer.  A public file (an entry with a ``url``) is compared on
    :data:`PUBLIC_FIELDS`, byte for byte.  Acquisition timestamps are never compared.
    """
    differences = []
    for name in sorted(set(reference) | set(candidate)):
        if name not in reference:
            differences.append(f"{name}: not in the reference manifest")
            continue
        if name not in candidate:
            differences.append(f"{name}: missing from the local download")
            continue
        fields = PUBLIC_FIELDS if "url" in reference[name] else WRDS_FIELDS
        for field in fields:
            old = reference[name].get(field)
            new = candidate[name].get(field)
            if old != new:
                differences.append(f"{name}: {field} differs ({old!r} != {new!r})")
    return differences


def local_identity(name: str, reference_entry: dict, local_entry: dict) -> dict | None:
    """What the file on disk holds, in the reference entry's terms; ``None`` when it is absent.

    The data fields are recomputed from the file itself, so the check covers the data a run
    will read, not a receipt.  Only the SQL and the source URL, which a file cannot show,
    come from the local manifest written at download time.
    """
    path = ROOT / reference_entry["file"]
    if not path.is_file():
        return None
    if "url" in reference_entry:
        return {"url": local_entry.get("url"), "bytes": path.stat().st_size,
                "sha256": sha256(path)}
    col = reference_entry.get("date_column") or date_column(name)
    return {**table_identity(pq.read_table(path), col), "sql": local_entry.get("sql")}


def verify_reference() -> int:
    """Compare the local acquisition's files with the committed reference vintage."""
    if not MANIFEST.exists():
        print(f"error: no local manifest at {MANIFEST}; run `make data` first", flush=True)
        return 2
    if not MANIFEST_REFERENCE.exists():
        print(f"error: no reference manifest at {MANIFEST_REFERENCE}", flush=True)
        return 2
    reference = json.loads(MANIFEST_REFERENCE.read_text())
    local = json.loads(MANIFEST.read_text())
    print(f"checking {len(reference)} reference entries against the files on disk ...",
          flush=True)
    candidate = {name: entry for name, entry in local.items() if name not in reference}
    for name, entry in reference.items():
        found = local_identity(name, entry, local.get(name, {}))
        if found is not None:
            candidate[name] = found
    differences = reference_differences(reference, candidate)
    if differences:
        print(f"data vintage differs in {len(differences)} field(s):")
        for difference in differences:
            print(f"  {difference}")
        print("Review this as a new data vintage; do not overwrite the reference silently.")
        return 1
    print(f"data vintage matches the reference in {len(reference)} manifest entries")
    return 0


def download_public(manifest: dict, force: bool):
    sources = [(PUBLIC_DIR / "french" / f, FRENCH_URL + f) for f in FRENCH_FILES]
    gw = json.loads((ROOT / "data/metadata/goyal_welch_download.json").read_text())
    sources += [(PUBLIC_DIR / "goyal_welch" / e["name"], e["source"]) for e in gw]
    for path, url in sources:
        if path.exists() and not force:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = resp.read()
        path.write_bytes(data)
        manifest[f"public/{path.parent.name}/{path.name}"] = {
            "file": str(path.relative_to(ROOT)),
            "url": url,
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "downloaded_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        }
        print(f"public  {path.relative_to(ROOT)}  {len(data):,} bytes", flush=True)


def main(argv: list[str] | None = None) -> int:
    cfg = yaml.safe_load((ROOT / "configs/config.yaml").read_text())
    start = cfg["sample"]["acquisition_start"]
    names = ["daily_stocks", *wrds_tables(start), "public"]

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--only", help=f"comma list from: {', '.join(names)}")
    ap.add_argument("--years", help="daily panel years, e.g. 1961-2026 (default: start..today)")
    ap.add_argument("--timeout", default="60min", help="server statement_timeout")
    ap.add_argument("--force", action="store_true", help="re-download existing outputs")
    ap.add_argument("--verify-reference", action="store_true",
                    help="compare the local files with the reference; no download/WRDS connection")
    ap.add_argument("--source", choices=("wrds",), default="wrds",
                    help="download from WRDS and the public source URLs (the only public mode)")
    args = ap.parse_args(argv)
    if args.verify_reference:
        return verify_reference()

    only = set(args.only.split(",")) if args.only else set(names)
    unknown = only - set(names)
    if unknown:
        ap.error(f"unknown dataset(s): {', '.join(sorted(unknown))}")
    first, last = int(start[:4]), dt.date.today().year
    if args.years:
        a, _, b = args.years.partition("-")
        first, last = int(a), int(b or a)

    WRDS_API_DIR.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {}

    if "public" in only:
        download_public(manifest, args.force)
        save_manifest(manifest)

    tables = {k: v for k, v in wrds_tables(start).items() if k in only}
    if not tables and "daily_stocks" not in only:
        return 0
    dl = Downloader(args.timeout)
    try:
        for name, (sql, date_col, src) in tables.items():
            out = WRDS_API_DIR / f"{name}.parquet"
            if out.exists() and not args.force:
                continue
            t0 = time.time()
            table = dl.copy_to_parquet(sql, out, src)
            record(manifest, name, out, table, date_col, sql)
            save_manifest(manifest)
            print(f"{name:22s} {table.num_rows:>12,} rows  {time.time() - t0:6.0f}s", flush=True)

        if "daily_stocks" in only:
            daily_dir = WRDS_API_DIR / "daily_stocks"
            daily_dir.mkdir(exist_ok=True)
            for year in range(first, last + 1):
                out = daily_dir / f"{year}.parquet"
                if out.exists() and not args.force:
                    continue
                sql = (
                    f"SELECT DISTINCT {', '.join(DAILY_COLUMNS)} "
                    "FROM crsp_q_stock.wrds_dsfv2_query "
                    f"WHERE dlycaldt BETWEEN '{year}-01-01' AND '{year}-12-31'"
                )
                t0 = time.time()
                table = dl.copy_to_parquet(sql, out, ("crsp_q_stock", "wrds_dsfv2_query"))
                if table.num_rows == 0:
                    out.unlink()
                    print(f"daily_stocks {year}: no rows (beyond latest vintage)", flush=True)
                    continue
                record(manifest, f"daily_stocks/{year}", out, table, "dlycaldt", sql)
                save_manifest(manifest)
                print(
                    f"daily_stocks {year}  {table.num_rows:>10,} rows  "
                    f"{out.stat().st_size / 1e6:7.1f} MB  {time.time() - t0:5.0f}s",
                    flush=True,
                )
    finally:
        dl.close()
    print("Done. Manifest:", MANIFEST.relative_to(ROOT))
    return 0
