"""WRDS access for CRSP and related libraries.

Credentials live only in ``~/.pgpass`` (mode 600), written once by
``scripts/wrds_setup.py``. Nothing here accepts or prints a password, and the
username is read from ``WRDS_USERNAME`` or from the WRDS line in ``~/.pgpass``.
Each new connection may trigger a Duo push to the account holder's phone, so
open one connection per task and reuse it.
"""

from __future__ import annotations

import datetime
import os
import re
import stat
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path

import numpy as np
import pandas as pd

from project.node_limits import MAX_CORES
from project.paths import PROCESSED_PANEL_DIR, ROOT, WRDS_API_DIR

WRDS_HOST = "wrds-pgdata.wharton.upenn.edu"
WRDS_PORT = 9737
WRDS_DB = "wrds"
SETUP_HINT = "Run `.venv/bin/python scripts/wrds_setup.py` in your own terminal first."


def pgpass_path() -> Path:
    return Path(os.environ.get("PGPASSFILE", Path.home() / ".pgpass"))


def _split_pgpass(line: str) -> list[str]:
    """Split a .pgpass line on unescaped colons and unescape each field."""
    fields, cur, escaped = [], [], False
    for ch in line.rstrip("\n"):
        if escaped:
            cur.append(ch)
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == ":":
            fields.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    fields.append("".join(cur))
    return fields


def wrds_username() -> str:
    """Username from WRDS_USERNAME, else from the WRDS entry in ~/.pgpass."""
    if os.environ.get("WRDS_USERNAME"):
        return os.environ["WRDS_USERNAME"]
    path = pgpass_path()
    if path.exists():
        for line in path.read_text().splitlines():
            fields = _split_pgpass(line)
            if len(fields) == 5 and fields[0] == WRDS_HOST and fields[2] in (WRDS_DB, "*"):
                return fields[3]
    raise RuntimeError(f"No WRDS entry found in {path}. {SETUP_HINT}")


def wrds_connection(statement_timeout: str | None = None, verbose: bool = False):
    """Open a WRDS connection that authenticates from ~/.pgpass only.

    ``wrds.Connection()`` falls back to interactive username/password prompts
    when .pgpass authentication fails, which would hang a non-interactive
    worker. This connects without that fallback and raises instead.
    ``statement_timeout`` (e.g. ``"15min"``) caps each server-side query; it is
    set here because ``raw_sql`` only accepts statements that return rows.
    """
    import sqlalchemy as sa
    import wrds

    path = pgpass_path()
    if not path.exists():
        raise RuntimeError(f"{path} not found. {SETUP_HINT}")
    if path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise RuntimeError(f"{path} must be private: run `chmod 600 {path}`.")
    db = wrds.Connection(wrds_username=wrds_username(), autoconnect=False, verbose=verbose)
    try:
        db._Connection__make_sa_engine_conn(raise_err=True)
    except sa.exc.SQLAlchemyError as err:
        raise RuntimeError(f"WRDS login failed (Duo declined or timed out?): {err}") from None
    if statement_timeout is not None:
        if not re.fullmatch(r"\d+\s*(ms|s|min|h)?", statement_timeout):
            raise ValueError(f"Bad statement_timeout {statement_timeout!r}; use e.g. '15min'.")
        db.connection.execute(sa.text(f"set statement_timeout = '{statement_timeout}'"))
    db.load_library_list()
    return db


def query_to_parquet(db, sql: str, name: str, **kwargs) -> pd.DataFrame:
    """Run ``sql`` and save the result to the git-ignored data/raw/wrds_api/."""
    df = db.raw_sql(sql, **kwargs)
    WRDS_API_DIR.mkdir(parents=True, exist_ok=True)
    out = WRDS_API_DIR / f"{name}.parquet"
    df.to_parquet(out, index=False)
    print(f"saved {len(df):,} rows to {out.relative_to(ROOT)}")
    return df


def pin_arrow_threads() -> None:
    """Give pyarrow one CPU thread and one I/O thread per process.

    ``to_table`` on a dataset otherwise runs with ``os.cpu_count()`` threads in
    every process, so a four-worker rebuild runs eighty arrow threads competing
    for the same rows: a filtered scan that takes 15 ms alone took 10 s under
    four-way concurrency. The scans here are small (a few dozen row groups), and
    the parallelism that matters is across cohorts, one process each.

    Call this in a cohort worker (the pool initialiser and the fork child), not
    at import: it is a process-wide setting, and the parent driver, the tests and
    a `load_summaries`/`--aggregate-only` read all want the default thread count
    for their one large sequential read.
    """
    try:
        import pyarrow as pa

        pa.set_cpu_count(1)
        pa.set_io_thread_count(1)
    except (ImportError, AttributeError):  # pragma: no cover - arrow always present here
        pass


#: The panel ``load_daily`` reads. It is this checkout's own processed tree, or
#: the tree a run points it at directly (tests do that to stage a panel).
PROCESSED_DIR = PROCESSED_PANEL_DIR
_DEFAULT_PROCESSED_DIR = PROCESSED_PANEL_DIR


def processed_source_identity() -> dict | None:
    """Stamp a panel that ``PROCESSED_DIR`` moves off the default, by its manifest.

    A path alone does not identify a data vintage, so a run against another panel
    is stamped with the sha256 of its ``source.json`` and its return convention.
    The default panel returns ``None``: existing CIZ cache stamps remain readable.
    """
    if Path(PROCESSED_DIR) == _DEFAULT_PROCESSED_DIR:
        return None
    import hashlib
    import json

    path = Path(PROCESSED_DIR) / "source.json"
    if not path.exists():
        raise FileNotFoundError(f"Explicit processed panel requires provenance: {path}")
    payload = path.read_bytes()
    manifest = json.loads(payload)
    return {"manifest_sha256": hashlib.sha256(payload).hexdigest(),
            "return_convention": manifest["return_convention"]}


DAILY_INDEX_FILE = WRDS_API_DIR / "daily_indexes.parquet"
RAW_DAILY_DIR = WRDS_API_DIR / "daily_stocks"

UNIVERSE_EXCHANGES = ("N", "A", "Q")
PROCESSED_COLUMNS = [
    "permno", "date", "ret", "terminal", "siccd", "exch", "cap",
    "tr", "prc_ok", "vol_zero", "vol_pos", "common", "ns",
]
_RAW_COLUMNS = [
    "permno", "dlycaldt", "primaryexch", "securitytype", "securitysubtype",
    "sharetype", "siccd", "dlydelflg", "dlyprc", "dlyprcflg", "dlyret",
    "dlyvol", "dlycap",
]

UNIVERSES: dict[str, tuple[str, str]] = {
    "vol_common": ("vol_nonzero", "common"),
    "volpos_common": ("vol_pos", "common"),
    "vol_ns": ("vol_nonzero", "ns"),
    "price_common": ("tr", "common"),
}

_DAY_RULES = {
    "tr": lambda p: p["tr"],
    "vol_nonzero": lambda p: p["prc_ok"] & ~p["vol_zero"],
    "vol_pos": lambda p: p["prc_ok"] & p["vol_pos"],
}
_SHARE_FILTERS = {
    "common": lambda p: p["common"],
    "ns": lambda p: p["ns"],
}


def universe_flags(panel: pd.DataFrame, universe: str) -> pd.Series:
    """Row-level bool Series: share filter AND day rule for ``universe``.

    Pure function of a v2 processed panel (must contain the flag columns).
    An unknown universe name raises ``KeyError`` (via ``UNIVERSES``).
    """
    day_rule, share_filter = UNIVERSES[universe]
    return _DAY_RULES[day_rule](panel) & _SHARE_FILTERS[share_filter](panel)


def day_rule_flags(panel: pd.DataFrame, universe: str) -> pd.Series:
    """Row-level bool Series: the day rule of ``universe`` alone, no share filter.

    Used by the share-class reading (REVIEW_NOTES section 77), which widens the
    share filter and must give the added classes exactly the day rule the
    shipped universe gives its own.
    """
    day_rule, _share_filter = UNIVERSES[universe]
    return _DAY_RULES[day_rule](panel)


def _universe_panel_columns(universe: str) -> list[str]:
    """The processed columns needed to evaluate ``universe`` row flags."""
    day_rule, share_filter = UNIVERSES[universe]
    day_cols = {
        "tr": ["tr"],
        "vol_nonzero": ["prc_ok", "vol_zero"],
        "vol_pos": ["prc_ok", "vol_pos"],
    }[day_rule]
    return ["permno", *day_cols, share_filter]


def formation_columns(universe: str = "vol_common",
                      max_stale_share: float | None = None) -> list[str]:
    """The processed columns ``formation_universe`` reads, in request order.

    One rule for both callers -- the plain read and the driver's preloaded
    panel -- so a new column in the eligibility rule cannot reach one and be
    missing from the other. ``max_stale_share`` adds the volume flags the
    near-frozen-quote filter needs.
    """
    extra = ["vol_zero", "vol_pos"] if max_stale_share is not None else []
    return list(dict.fromkeys([*_universe_panel_columns(universe), "ret", *extra]))


def _clean_year(raw: pd.DataFrame) -> pd.DataFrame:
    """Keep every N/A/Q row of any share type, plus delisting rows, and derive the v2 columns.

    Pure function of a raw frame (columns of ``_RAW_COLUMNS``); unit-tested in
    isolation so tests do not need files. The share filters are deferred to
    `universe_flags`/`formation_universe` so the panel can serve all four
    universe variants (METHOD.md, stage 2).

    CIZ dates a stock's delisting row (``dlydelflg == 'Y'``) after its last
    trade and gives it ``primaryexch == 'X'``; it carries the delisting return.
    Those rows are kept whatever their exchange so the trading engine applies
    the delisting return, but their day-rule flags are False: a delisting row
    is never an eligible trading day.
    """
    on_exchange = raw["primaryexch"].isin(UNIVERSE_EXCHANGES)
    df = raw.loc[on_exchange | raw["dlydelflg"].eq("Y")]
    on_exchange = on_exchange.loc[df.index]

    dup = df.duplicated(["permno", "dlycaldt"])
    if dup.any():
        sample = df.loc[dup, ["permno", "dlycaldt"]].head()
        raise ValueError(f"duplicate (permno, dlycaldt) keys in raw data:\n{sample}")

    terminal = df["dlydelflg"].eq("Y")
    ret = df["dlyret"].astype("float64")
    ret = ret.mask(terminal & ret.isna(), 0.0)

    return (
        pd.DataFrame(
            {
                "permno": df["permno"].astype("int64"),
                "date": pd.to_datetime(df["dlycaldt"]),
                "ret": ret,
                "terminal": terminal,
                "siccd": df["siccd"].astype("float64").fillna(0.0).astype("int64"),
                "exch": df["primaryexch"].astype("string"),
                "cap": df["dlycap"].astype("float64"),
                "tr": on_exchange & df["dlyprcflg"].eq("TR") & df["dlyprc"].gt(0),
                "prc_ok": on_exchange & df["dlyprc"].notna() & df["dlyprc"].abs().gt(0),
                "vol_zero": df["dlyvol"].eq(0),
                "vol_pos": on_exchange & df["dlyvol"].gt(0),
                "common": (
                    df["securitytype"].eq("EQTY")
                    & df["securitysubtype"].eq("COM")
                    & df["sharetype"].eq("NS")
                ),
                "ns": df["sharetype"].eq("NS"),
            }
        )
        .sort_values(["date", "permno"], kind="stable")
        .reset_index(drop=True)
    )


def _write_processed(df: pd.DataFrame, path: Path) -> None:
    """Write a processed year frame, keeping `date` as arrow date32."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    table = pa.Table.from_pandas(df[PROCESSED_COLUMNS], preserve_index=False)
    date_idx = table.schema.get_field_index("date")
    table = table.set_column(
        date_idx, pa.field("date", pa.date32()), table.column("date").cast(pa.date32())
    )
    pq.write_table(table, path)


_BUILD_WORKER_CODE = (
    "import sys; from pathlib import Path; import project.data as d; "
    "d.RAW_DAILY_DIR = Path(sys.argv[3]); d.PROCESSED_DIR = Path(sys.argv[4]); "
    "d._build_years([int(x) for x in sys.argv[1].split(',')], sys.argv[2] == '1')"
)


def _build_year(year: int, force: bool) -> None:
    """Clean one raw year into data/processed/crsp/daily/{year}.parquet."""
    import pyarrow.parquet as pq

    src = RAW_DAILY_DIR / f"{year}.parquet"
    out = PROCESSED_DIR / f"{year}.parquet"
    if not src.exists():
        print(f"[skip] {year}: {src.name} not found")
        return
    if out.exists() and not force:
        print(f"[skip] {year}: already built (use force=True to rebuild)")
        return
    raw = pq.read_table(src, columns=_RAW_COLUMNS).to_pandas()
    n_in = len(raw)
    clean = _clean_year(raw)
    del raw
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    _write_processed(clean, out)
    print(f"[built] {year}: {n_in:,} raw rows -> {len(clean):,} universe rows")


def _build_years(years: Iterable[int], force: bool) -> None:
    for year in years:
        _build_year(year, force)


def _build_workers() -> int:
    """How many year-builders to run at once.

    A builder holds a whole raw year while it cleans and sorts it, and the
    recent years are the largest (about 1.5 GB at the peak), so the count is
    bounded by the 4.5 GiB process-tree budget before it is bounded by cores:
    two builders keep the tree under 3 GiB, four would not.
    """
    try:
        cpus = len(os.sched_getaffinity(0))
    except AttributeError:  # pragma: no cover - non-Linux
        cpus = os.cpu_count() or 1
    return max(1, min(2, cpus, MAX_CORES))


def build_daily_panel(years: range | None = None, force: bool = False,
                      workers: int | None = None) -> None:
    """Raw -> data/processed/crsp/daily/{YYYY}.parquet, one year at a time.

    The years are independent files, so a full rebuild cleans two of them at
    once in subprocesses; the per-year print order is then not the year order.
    A single requested year (``--years 2001``, or a test) stays in this process.
    """
    if years is None:
        years = sorted(
            int(p.stem) for p in RAW_DAILY_DIR.glob("*.parquet") if p.stem.isdigit()
        )
    todo = [year for year in years
            if (RAW_DAILY_DIR / f"{year}.parquet").exists()
            and (force or not (PROCESSED_DIR / f"{year}.parquet").exists())]
    todo_set = set(todo)
    skipped = [year for year in years if year not in todo_set]
    workers = _build_workers() if workers is None else workers
    if len(todo) <= 1 or workers <= 1:
        _build_years(todo, force)
    else:
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join(
            p for p in [str(Path(__file__).resolve().parents[1]), env.get("PYTHONPATH", "")]
            if p)
        procs = [subprocess.Popen(
            [sys.executable, "-c", _BUILD_WORKER_CODE,
             ",".join(str(y) for y in todo[k::workers]), "1" if force else "0",
             str(RAW_DAILY_DIR), str(PROCESSED_DIR)],
            stdin=subprocess.DEVNULL, env=env) for k in range(workers)]
        for proc in procs:
            if proc.wait() != 0:
                raise RuntimeError(
                    f"daily panel builder exited with status {proc.returncode}")
    for year in skipped:
        if not (RAW_DAILY_DIR / f"{year}.parquet").exists():
            print(f"[skip] {year}: {year}.parquet not found")
        else:
            print(f"[skip] {year}: already built (use force=True to rebuild)")


def _as_date(value) -> datetime.date:
    if isinstance(value, datetime.date):
        return value
    return pd.Timestamp(value).date()


def _year_files(start: datetime.date, end: datetime.date) -> list[Path]:
    return [
        PROCESSED_DIR / f"{year}.parquet"
        for year in range(start.year, end.year + 1)
        if (PROCESSED_DIR / f"{year}.parquet").exists()
    ]


def load_daily(start, end, columns: list[str] | None = None,
               permnos: Iterable[int] | None = None) -> pd.DataFrame:
    """Long panel for [start, end] from the processed files (only needed years).

    Reads only the per-year parquet files that intersect the window and applies
    the date filter inside pyarrow. Returns columns in the requested order;
    `date` is a datetime64[ns] column. Sorted by (date, permno).

    ``permnos`` restricts the read to those securities (a pushdown filter, so
    the matching rows are the only ones materialised). The trading window of a
    cohort needs about 1,500 pair legs of the whole panel, and reading them
    instead of the full window is the difference between a few megabytes and
    half a gigabyte per cohort.
    """
    import pyarrow.dataset as ds

    start_d, end_d = _as_date(start), _as_date(end)
    files = _year_files(start_d, end_d)
    if not files:
        return pd.DataFrame(columns=columns if columns else PROCESSED_COLUMNS)

    wanted = list(columns) if columns else list(PROCESSED_COLUMNS)
    dataset = ds.dataset(files, format="parquet")
    flt = (ds.field("date") >= start_d) & (ds.field("date") <= end_d)
    if permnos is not None:
        wanted_permnos = sorted({int(x) for x in permnos})
        if not wanted_permnos:
            return pd.DataFrame(columns=wanted)
        flt = flt & ds.field("permno").isin(wanted_permnos)
    read_cols = wanted if "date" in wanted else ["date", *wanted]
    # self_destruct frees each arrow buffer as it is converted, so the peak of
    # a read is one column's worth rather than the whole table plus its pandas
    # copy: concurrent cohorts then fit in far less memory.
    df = dataset.to_table(filter=flt, columns=read_cols, use_threads=False).to_pandas(
        self_destruct=True)
    df["date"] = pd.to_datetime(df["date"])
    df = df[wanted]
    sort_keys = [c for c in ("date", "permno") if c in df.columns]
    if sort_keys:
        df = df.sort_values(sort_keys, kind="stable")
    return df.reset_index(drop=True)


_CALENDAR_CACHE: dict[tuple, pd.DatetimeIndex] = {}


def trading_calendar(start, end) -> pd.DatetimeIndex:
    """Trading dates in [start, end], taken from the daily index file.

    The index file is read once per process and sliced from an in-memory array:
    a cohort asks for its formation and its trading window, so the same file
    would otherwise be parsed thousands of times in a full rebuild. The result
    is named ``date``, as the ``pd.Series(..., name="date")`` it replaced was:
    a frame reindexed to an unnamed index takes that name, so the name a caller
    sees (and any artifact it writes) must not depend on this rewrite.
    """
    global _CALENDAR_CACHE
    # The cached array is keyed by the index file's identity as well as the
    # window: a test (or a re-download) that swaps DAILY_INDEX_FILE must not read
    # a calendar built from the previous file.
    try:
        stat = DAILY_INDEX_FILE.stat()
        source = (str(DAILY_INDEX_FILE), stat.st_size, stat.st_mtime_ns)
    except OSError:
        source = (str(DAILY_INDEX_FILE), None, None)
    if _CALENDAR_CACHE.get("source") != source:
        import pyarrow.parquet as pq

        column = pq.read_table(DAILY_INDEX_FILE, columns=["dlycaldt"]).column("dlycaldt")
        values = np.asarray(column.to_numpy(zero_copy_only=False), dtype="datetime64[ns]")
        _CALENDAR_CACHE = {"source": source, "dates": np.sort(values)}
    key = (source, _as_date(start), _as_date(end))
    hit = _CALENDAR_CACHE.get(key)
    if hit is not None:
        return hit
    dates = _CALENDAR_CACHE["dates"]
    start_ts, end_ts = np.datetime64(key[1]), np.datetime64(key[2])
    lo = int(np.searchsorted(dates, start_ts, side="left"))
    hi = int(np.searchsorted(dates, end_ts, side="right"))
    window = pd.DatetimeIndex(dates[lo:hi], name="date")
    if len(_CALENDAR_CACHE) > 4096:
        for stale in [k for k in list(_CALENDAR_CACHE) if k not in ("source", "dates")][:3072]:
            _CALENDAR_CACHE.pop(stale, None)
    _CALENDAR_CACHE[key] = window
    return window


def formation_universe(
    start, end, universe: str = "vol_common", max_stale_share: float | None = None,
    panel: pd.DataFrame | None = None, extra_permnos=None,
) -> pd.Index:
    """PERMNOs eligible per METHOD.md §2.1 over [start, end].

    A stock qualifies when it has a row on every calendar date of the window,
    and that row passes the share filter and the day rule of ``universe``;
    implemented as a qualifying-row count compared with the number of calendar
    days (no per-stock loop). Defaults to the primary ``vol_common`` variant;
    ``universe="price_common"`` reproduces the stage-1 rule exactly.

    A stock whose daily return is zero on every day of the window is also
    excluded: its price never moved, so there is no evidence it traded (in
    practice a pre-1983 Nasdaq stock quoted at an unchanged bid/ask with no
    volume field). Its normalized price is constant, so two such stocks would
    pair at a distance of exactly zero and take the top ranks.

    ``max_stale_share`` (default ``None``: no limit) extends that rule to
    near-frozen quotes: a stock is also excluded when more than that share of
    the window's days carry no recorded volume (neither zero nor positive) and
    an unchanged price.

    ``extra_permnos`` (default ``None``: nobody) admits stocks the share filter
    of ``universe`` rejects, on the same day rule and the same frozen-quote
    rules: the share-class reading of REVIEW_NOTES section 77 adds CRSP's
    shares-of-beneficial-interest and ADR classes to ``common``.
    """
    n_days = len(trading_calendar(start, end))
    if n_days == 0:
        return pd.Index([], name="permno")
    columns = formation_columns(universe, max_stale_share)
    if panel is None:
        panel = load_daily(start, end, columns)
    else:
        missing = [c for c in columns if c not in panel.columns]
        if missing:
            raise KeyError(f"preloaded panel lacks {missing} needed by universe {universe!r}")
    flags = universe_flags(panel, universe)
    if extra_permnos is not None and len(extra_permnos):
        extra = panel["permno"].isin(set(pd.Index(extra_permnos).tolist()))
        flags = flags | (extra & day_rule_flags(panel, universe))
    # The preloaded frame is the driver's formation window, the biggest object a
    # cohort holds; narrowing it with ``panel[columns]`` first would copy it
    # whole, which is what this path exists to avoid. ``universe_flags`` only
    # reads named columns, so the frame passes through and the one copy taken is
    # the masked, narrow selection below.
    rows = panel.loc[flags, columns]
    counts = rows.groupby("permno").size()
    moved = rows["ret"].fillna(0.0).ne(0.0).groupby(rows["permno"]).any()
    full = counts[counts == n_days].index
    keep = full[moved.reindex(full, fill_value=False).to_numpy()]
    if max_stale_share is not None:
        stale_day = ~rows["vol_zero"] & ~rows["vol_pos"] & rows["ret"].fillna(0.0).eq(0.0)
        share = stale_day.groupby(rows["permno"]).mean()
        keep = keep[(share.reindex(keep, fill_value=0.0) <= max_stale_share).to_numpy()]
    return pd.Index(keep.sort_values(), name="permno")


SECURITY_HEADER_FILE = WRDS_API_DIR / "security_info_header.parquet"


def issuer_map(path: Path = SECURITY_HEADER_FILE) -> pd.Series:
    """Per permno, the CRSP permco of its issuer (the CIZ security header).

    Two share classes of one company have different permnos and one permco.
    Raises ``FileNotFoundError`` (with the download step to run) if the header
    file is missing, and ``ValueError`` if it holds more than one row for a permno.
    """
    if not path.exists():
        raise FileNotFoundError(
            f"{path} not found: run scripts/01_get_data.py to download the CIZ security header"
        )
    hdr = pd.read_parquet(path, columns=["permno", "permco"])
    if hdr["permno"].duplicated().any():
        raise ValueError(f"{path.name} has more than one row per permno")
    permco = pd.to_numeric(hdr["permco"], errors="coerce")
    return pd.Series(permco.to_numpy(), index=hdr["permno"].to_numpy(), name="permco").astype(
        "float64"
    )
