"""Table 9 Panel B: pairs trading with short recalls on high-volume days.

GGR (2006) section 3.9, PDF pp. 824-825: "We use high volume as proxy for
divergence of opinion and perform pairs trading under recalls, where we simulate
recalls on the short positions, and subsequent closing of the pairs position, on
days with high volume. High-volume days are defined as days on which daily
volume exceeds average daily volume over the 18 months (both split-adjusted) by
more than one standard deviation."

The script re-simulates the shipped wait-one-day rule cohort by cohort from the
existing cohort cache (its ``pairs.parquet``), adds the recall flags of\n``project.recalls``, and simulates three times: with the effect off (the\ncontrol, which must reproduce the cached trades and our shipped monthly\nreturns), with recalls on the paper's literal 18-month window (primary), and
with recalls on the 12 formation months only (the documented alternative).

Everything is derived from inputs already in the repository:

  * pair formation -- the cached ``pairs.parquet`` of every cohort (no rebuild);
  * returns and delisting flags -- the processed CRSP daily panel;
  * split-adjusted daily volume -- ``dlyvol * dlycumfacshr``, read per year from
    ``data/raw/wrds_api/daily_stocks/<year>.parquet`` with a column projection
    and a date/permno filter (no panel rebuild).

Nothing is written outside ``--out-root`` and the two report files. In
particular the shared cohort cache and ``sic_fallback*`` are only ever read.

REPRODUCE (the one command; deterministic, no random seed anywhere)
    python scripts/claims/table9b_recalls.py run --workers 8

``run`` builds every cohort incrementally under ``--out-root`` and then writes
``report/replication/claims/TABLE9B.md`` and
``report/replication/claims/table9b_results.csv``.
"""

from __future__ import annotations

import argparse
import calendar
import datetime as dt
import json
import os
import subprocess
import sys
import time
from collections import OrderedDict
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import ClassVar

# One BLAS/OpenMP thread per process, as in scripts/03_replicate.py: the day loop
# is small and the parallelism that matters is one cohort per process.
for _var in (
    "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS", "NUMBA_NUM_THREADS", "VECLIB_MAXIMUM_THREADS",
):
    os.environ.setdefault(_var, "1")

import numba
import numpy as np
import pandas as pd

from project.claims import data_path, pdftxt
from project.data import (
    PROCESSED_DIR,
    RAW_DAILY_DIR,
    load_daily,
    pin_arrow_threads,
    trading_calendar,
)
from project.evaluation import (
    PORTFOLIOS,
    overlap_average,
    portfolio_monthly,
    summary_stats,
)
from project.features import normalized_prices
from project.models import (
    kernel_trades,
    prepare_cohort_arrays,
    simulate_cohort,
    simulate_prepared_cohort,
)
from project.paths import ROOT
from project.recalls import (
    adjusted_volume,
    high_volume_days,
    rolling_volume_thresholds,
    volume_thresholds,
)

PRIMARY_UNIVERSE = "vol_common"
WAIT = 1
#: The cache stamp the shared cohort cache was built with (cache_meta.json).
SHORT_WEIGHTS = "position"

#: Statistics in Table 9 order, with the paper's own row labels.
STAT_ROWS = [
    ("mean", "Mean monthly return (fully invested)"),
    ("nw_se", "Standard error (Newey-West)"),
    ("t_stat", "t-Statistic"),
    ("median", "Median"),
    ("std", "Standard deviation"),
    ("skew", "Skewness"),
    ("kurtosis", "Kurtosis"),
    ("min", "Minimum"),
    ("max", "Maximum"),
    ("share_negative", "Observations with excess return < 0"),
    ("committed_mean", "Mean excess return on committed capital"),
]
PCT_STATS = {"mean", "nw_se", "median", "std", "min", "max", "committed_mean"}
#: The rows the claim is really about: level, precision, significance, central
#: tendency, dispersion and the committed-capital mean.
KEY_ROWS = ("mean", "nw_se", "t_stat", "median", "std", "committed_mean")

RUN_OFF = "off"
RUN_REARM = "rearm"
RUN_IMMEDIATE = "immediate"
RUN_LOCK = "lock"
RUN_WINDOW = "rearm_form12"
RUNS = (RUN_OFF, RUN_REARM, RUN_IMMEDIATE, RUN_LOCK, RUN_WINDOW)
SHIPPED = "shipped"
RUN_LABELS = {
    RUN_OFF: "control: no recalls (threshold = infinity)",
    RUN_REARM: "recalls, re-entry only on a new episode (primary)",
    RUN_IMMEDIATE: "recalls, immediate re-entry on the open divergence (alternative)",
    RUN_LOCK: "recalls, no re-entry for the cohort (alternative)",
    RUN_WINDOW: "recalls, re-arm plus the 12 formation month volume window (variant)",
    SHIPPED: "our shipped Table 1 Panel B (no recalls)",
}

#: Recall readings measured for REVIEW_NOTES section 74. R0 is the shipped one.
READING_CONTROL = "R0"
READINGS = ("R0", "R1", "R2", "R3", "R4", "R5")
READING_LABELS = {
    "R0": "shipped reading (control): threshold over the cohort's 18 months, "
          "flag on t closes at the close of t+1, short leg only",
    "R1": "a flag on day t closes the pair at day t's close, under the one-day wait too",
    "R2": "the threshold over the 18 months ending the day before t (rolling)",
    "R3": "R1 and R2 together",
    "R4": "a flag counts only on a day the short leg's price falls (sensitivity)",
    "R5": "a flag on either leg (sensitivity; the rule says the short positions)",
}


def reading_features(reading: str) -> dict[str, bool]:
    """The four switches a reading sets, all False on the shipped reading."""
    if reading not in READINGS:
        raise ValueError(f"unknown reading {reading!r}; choose from {READINGS}")
    return {
        "immediate": reading in ("R1", "R3"),
        "rolling": reading in ("R2", "R3"),
        "fall_only": reading == "R4",
        "either": reading == "R5",
    }

REPORT_DIR = ROOT / "report" / "replication" / "claims"
PAPER_TARGETS_FILE = data_path("table9b_paper.json")


# --------------------------------------------------------------------------- #
# calendar helpers (the driver's, so a cohort means exactly the same window)
# --------------------------------------------------------------------------- #
def shift_month(year: int, month: int, k: int) -> tuple[int, int]:
    idx = year * 12 + (month - 1) + k
    return idx // 12, idx % 12 + 1


def month_end(year: int, month: int) -> dt.date:
    return dt.date(year, month, calendar.monthrange(year, month)[1])


def parse_month(text: str) -> tuple[int, int]:
    year, month = text.split("-")
    return int(year), int(month)


def cohort_class(year: int, month: int, end: tuple[int, int]) -> tuple[dt.date, ...]:
    """(formation start, formation end, first trading day, capped trading end)."""
    form_start = dt.date(shift_month(year, month, -12)[0], shift_month(year, month, -12)[1], 1)
    form_end = month_end(*shift_month(year, month, -1))
    trade_start = dt.date(year, month, 1)
    trade_end = min(month_end(*shift_month(year, month, 5)), month_end(*end))
    return form_start, form_end, trade_start, trade_end


def cohort_months(start: tuple[int, int], end: tuple[int, int]) -> list[tuple[int, int]]:
    months, year, month = [], start[0], start[1]
    while (year, month) <= end:
        months.append((year, month))
        year, month = shift_month(year, month, 1)
    return months


# --------------------------------------------------------------------------- #
# per-cohort inputs
# --------------------------------------------------------------------------- #
def formation_levels(permnos: list[int], start: dt.date, end: dt.date) -> pd.Series:
    """Normalized price at the close of the last formation day (the engine's ``start_levels``).

    ``build_cohort`` passes ``normalized_prices(formation returns).iloc[-1]``,
    which is per-stock arithmetic: the product of ``1 + r`` over the window's
    second to last rows. The pivot is reindexed to the formation calendar -- the
    full universe's, since every eligible stock has a row on every day of it --
    so reading only the pair legs gives the same number to the last bit.
    """
    days = trading_calendar(start, end)
    frame = load_daily(start, end, ["permno", "date", "ret"], permnos=permnos)
    wide = frame.pivot(index="date", columns="permno", values="ret").reindex(
        index=days, columns=permnos
    )
    return normalized_prices(wide).iloc[-1]


def _positions_by_permno(frame: pd.DataFrame) -> tuple[dict[int, np.ndarray], np.ndarray]:
    """Row positions of each permno plus the frame's dates as datetime64."""
    groups = {int(key): np.asarray(pos, dtype=np.int64)
              for key, pos in frame.groupby("permno", sort=False).indices.items()}
    return groups, frame["date"].to_numpy()


def _select_year_rows(frame: pd.DataFrame, groups: dict[int, np.ndarray], dates: np.ndarray,
                      wanted: np.ndarray, start_ts: pd.Timestamp, end_ts: pd.Timestamp) -> pd.DataFrame:
    """Rows of one sorted year for the requested permnos and date interval.

    The full-year boolean scan costs milliseconds per cohort and is repeated hundreds
    of times.  Row lookup uses the permno groups cached with the year; sorting the
    selected integer positions restores the year's ``(date, permno)`` row order.
    """
    start64, end64 = start_ts.to_datetime64(), end_ts.to_datetime64()
    pieces = []
    for permno in wanted:
        rows = groups.get(int(permno))
        if rows is None:
            continue
        day = dates[rows]
        pieces.append(rows[(day >= start64) & (day <= end64)])
    if not pieces:
        return frame.iloc[[]]
    rows = np.concatenate(pieces)
    rows.sort()
    return frame.iloc[rows]



@numba.njit(cache=True)
def _fill_wide_kernel(values, rows, cols, out):
    """Scatter one long column into its dense matrix in input row order."""
    for i in range(values.shape[0]):
        out[rows[i], cols[i]] = values[i]


@numba.njit(cache=True)
def _fill_counted_wide_kernel(values, rows, cols, out, counts):
    """Scatter one column and count observations per stock-day in one pass."""
    for i in range(values.shape[0]):
        row = rows[i]
        col = cols[i]
        out[row, col] = values[i]
        if counts[row, col] < 255:
            counts[row, col] += 1



def _year_wide_fast(frame: pd.DataFrame, year: int, columns: dict[str, tuple],
                    include_counts: bool = False) -> dict:
    """Dense year matrices using small direct lookup tables.

    CRSP permnos and day-of-year are dense enough that direct lookup beats two
    million binary searches and hash-table ``unique`` calls.  The date axis is the
    exchange calendar; empty calendar sessions, if a source ever omitted one, carry
    the fill values and therefore do not change any reindexed cohort output.
    """
    frame_dates = frame["date"].to_numpy()
    frame_permnos = np.ascontiguousarray(frame["permno"].to_numpy())
    start_day = np.datetime64(dt.date(year, 1, 1)).astype("datetime64[D]").astype(np.int64)
    day_numbers = (frame_dates.astype("datetime64[D]").astype(np.int64) - start_day)
    try:
        dates = trading_calendar(dt.date(year, 1, 1), dt.date(year, 12, 31)).to_numpy()
    except FileNotFoundError:
        # The non-data test environment uses small synthetic yearly files without the
        # licensed exchange-calendar input.  Dense production panels still require the
        # real calendar, but these files can use their own date axis exactly as the
        # reference implementation did.
        return _year_wide(frame, columns, include_counts=include_counts)
    day_lookup = np.full(367, -1, dtype=np.int64)
    calendar_days = dates.astype("datetime64[D]").astype(np.int64) - start_day
    day_lookup[calendar_days] = np.arange(len(dates), dtype=np.int64)
    if len(day_numbers) == 0 or day_numbers.min() < 0 or day_numbers.max() >= len(day_lookup):
        return _year_wide(frame, columns, include_counts=include_counts)
    rows = day_lookup[day_numbers]

    max_permno = int(frame_permnos.max(initial=-1))
    if max_permno < 0 or max_permno > 1_000_000 or rows.min() < 0:
        return _year_wide(frame, columns, include_counts=include_counts)
    present = np.zeros(max_permno + 1, dtype=np.bool_)
    present[frame_permnos] = True
    permnos = np.flatnonzero(present)
    permno_lookup = np.full(max_permno + 1, -1, dtype=np.int64)
    permno_lookup[permnos] = np.arange(len(permnos), dtype=np.int64)
    cols = permno_lookup[frame_permnos]

    out = {"dates": dates, "permnos": permnos}
    counts = None
    if include_counts:
        counts = np.zeros((len(dates), len(permnos)), dtype=np.uint8)
        out["counts"] = counts
    for column, (fill_value, dtype) in columns.items():
        wide = np.full((len(dates), len(permnos)), fill_value, dtype=dtype)
        values = np.ascontiguousarray(frame[column].to_numpy())
        if counts is None:
            _fill_wide_kernel(values, rows, cols, wide)
        else:
            _fill_counted_wide_kernel(values, rows, cols, wide, counts)
        out[column] = wide
    return out


def _year_wide(frame: pd.DataFrame, columns: dict[str, tuple],
               include_counts: bool = False) -> dict:
    """Dense ``(panel date x panel permno)`` arrays of one sorted year.

    Building the dense layout once per worker-year replaces hundreds of repeated
    million-row boolean scans and pivots.  Missing cells use each column's fill value.
    A uint8 count matrix records duplicate source rows so the volume path can preserve
    its conflicting-observation contract for the selected subset.
    """
    dates = np.sort(frame["date"].to_numpy().copy())
    dates = np.unique(dates)
    permnos = np.sort(frame["permno"].to_numpy().copy())
    permnos = np.unique(permnos)
    rows = np.searchsorted(dates, frame["date"].to_numpy())
    cols = np.searchsorted(permnos, frame["permno"].to_numpy())
    out = {"dates": dates, "permnos": permnos}
    counts = None
    if include_counts:
        counts = np.zeros((len(dates), len(permnos)), dtype=np.uint8)
        out["counts"] = counts
    for column, (fill_value, dtype) in columns.items():
        wide = np.full((len(dates), len(permnos)), fill_value, dtype=dtype)
        values = np.ascontiguousarray(frame[column].to_numpy())
        if counts is None:
            _fill_wide_kernel(values, rows, cols, wide)
        else:
            _fill_counted_wide_kernel(values, rows, cols, wide, counts)
        out[column] = wide
    return out


def _slice_wide(wide: dict, calendar, permnos: list[int], column: str,
                fill_value=np.nan, dtype=np.float64) -> np.ndarray:
    """One year-wide matrix reindexed exactly as the cohort pivot/reindex did."""
    calendar64 = pd.DatetimeIndex(calendar).to_numpy()
    wanted = np.asarray(permnos)
    out = np.full((len(calendar64), len(wanted)), fill_value, dtype=dtype)
    if len(calendar64) == 0 or len(wanted) == 0:
        return out
    dates = wide["dates"]
    lo = np.searchsorted(dates, calendar64[0], side="left")
    hi = np.searchsorted(dates, calendar64[-1], side="right")
    if lo >= hi:
        return out
    source_dates = dates[lo:hi]
    cal_pos = np.searchsorted(calendar64, source_dates)
    cal_ok = (cal_pos < len(calendar64)) & (calendar64[np.minimum(cal_pos, len(calendar64) - 1)] == source_dates)
    cal_pos = cal_pos[cal_ok]
    source_rows = lo + np.flatnonzero(cal_ok)
    if len(cal_pos) == 0:
        return out
    source_cols_all = np.searchsorted(wide["permnos"], wanted)
    in_range = source_cols_all < len(wide["permnos"])
    col_ok = np.zeros(len(wanted), dtype=bool)
    col_ok[in_range] = wide["permnos"][source_cols_all[in_range]] == wanted[in_range]
    if not col_ok.any():
        return out
    dest_cols = np.flatnonzero(col_ok)
    source_cols = source_cols_all[col_ok]
    out[np.ix_(cal_pos, dest_cols)] = wide[column][np.ix_(source_rows, source_cols)]
    return out


def _slice_wide_years(cached_years: list[dict], calendar, permnos: list[int], column: str,
                      fill_value=np.nan, dtype=np.float64) -> np.ndarray:
    """Concatenate year-wide slices on an exact output calendar."""
    calendar64 = pd.DatetimeIndex(calendar).to_numpy()
    out = np.full((len(calendar64), len(permnos)), fill_value, dtype=dtype)
    if len(calendar64) == 0:
        return out
    for wide in cached_years:
        dates = wide["dates"]
        overlap = (dates[-1] >= calendar64[0]) and (dates[0] <= calendar64[-1])
        if not overlap:
            continue
        # Reuse the same output rows for every year; non-overlapping source rows simply
        # leave their cells at the fill value.
        piece = _slice_wide(wide, calendar64, permnos, column, fill_value, dtype)
        present = ~np.isnan(piece) if np.issubdtype(np.dtype(dtype), np.floating) else piece != fill_value
        out[present] = piece[present]
    return out


#: Per-worker processed-panel years for ``price_inputs``.  The four columns of
#: one year are much smaller than the raw quote/volume files, and adjacent
#: cohorts re-read almost the same contiguous window.
_PRICE_YEAR_CACHE: OrderedDict[tuple, tuple] = OrderedDict()
_PRICE_YEAR_CACHE_SIZE = 3
_PRICE_COLUMNS = ["permno", "date", "ret", "terminal"]


def _price_year_frame(year: int) -> tuple:
    """One processed year's price columns, sorted once and cached per worker."""
    path = PROCESSED_DIR / f"{year}.parquet"
    stat = path.stat()
    key = (str(path.resolve()), year, stat.st_size, stat.st_mtime_ns)
    hit = _PRICE_YEAR_CACHE.get(key)
    if hit is not None:
        _PRICE_YEAR_CACHE.move_to_end(key)
        return hit
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    table = pq.read_table(path, columns=_PRICE_COLUMNS)
    date_index = table.schema.get_field_index("date")
    table = table.set_column(date_index, "date", pc.cast(table["date"], pa.timestamp("ns")))
    frame = table.to_pandas(self_destruct=True)
    wide = _year_wide_fast(frame, year, {"ret": (np.nan, np.float64), "terminal": (False, np.bool_)})
    # The dense matrix is the hot path; permno groups were only used by an older
    # long-frame selector and cost a substantial fraction of every cold year.
    cached = (frame, None, None, wide)
    for stale_key in [k for k in _PRICE_YEAR_CACHE if k[:2] == key[:2]]:
        _PRICE_YEAR_CACHE.pop(stale_key, None)
    _PRICE_YEAR_CACHE[key] = cached
    while len(_PRICE_YEAR_CACHE) > _PRICE_YEAR_CACHE_SIZE:
        _PRICE_YEAR_CACHE.popitem(last=False)
    return cached


def load_price_panel(permnos: list[int], start: dt.date, end: dt.date) -> pd.DataFrame:
    """``load_daily(..., price columns, permnos=...)`` with per-year caching."""
    start_ts, end_ts = pd.Timestamp(start), pd.Timestamp(end)
    years = [
        year for year in range(start_ts.year, end_ts.year + 1)
        if (PROCESSED_DIR / f"{year}.parquet").exists()
    ]
    wanted = pd.Index(sorted({int(p) for p in permnos}))
    if not years or wanted.empty:
        return pd.DataFrame(columns=_PRICE_COLUMNS)
    pieces = []
    for year in years:
        frame, _groups, _dates, _wide = _price_year_frame(year)
        rows = frame.loc[
            frame["permno"].isin(wanted)
            & frame["date"].between(start_ts, end_ts, inclusive="both")
        ]
        if not rows.empty:
            pieces.append(rows)
    if not pieces:
        return pd.DataFrame(columns=_PRICE_COLUMNS)
    return pd.concat(pieces, ignore_index=True, copy=False)


def _wide_array(frame: pd.DataFrame, dates, permnos: list[int], column: str,
                fill_value=np.nan, dtype=np.float64) -> np.ndarray:
    """The pivot/reindex matrix of one long column, built by integer indexing.

    The input has at most one row per ``(date, permno)``.  Avoiding pandas'
    general-purpose pivot machinery is the main Table 9B win: those pivots
    repeatedly factorized and sorted the same small panels in every cohort.
    """
    dates = pd.DatetimeIndex(dates)
    out = np.full((len(dates), len(permnos)), fill_value, dtype=dtype)
    if frame.empty:
        return out
    rows = dates.get_indexer(frame["date"])
    cols = pd.Index(permnos).get_indexer(frame["permno"])
    keep = (rows >= 0) & (cols >= 0)
    out[rows[keep], cols[keep]] = frame[column].to_numpy()[keep]
    return out


def price_inputs(
    permnos: list[int], form_start: dt.date, form_end: dt.date,
    trade_start: dt.date, trade_end: dt.date,
) -> tuple[pd.Series, pd.DatetimeIndex, pd.DataFrame, pd.DataFrame]:
    """Formation levels and trading inputs from one scan of the contiguous panel.

    The two windows touch disjoint dates but usually the same yearly parquet files;
    reading them together halves the processed-panel I/O of every cohort.  The
    pivots and reindexes are exactly ``formation_levels`` and ``trading_inputs``.
    """
    frame = load_price_panel(permnos, form_start, trade_end)
    form_end_ts = pd.Timestamp(form_end)
    trade_start_ts = pd.Timestamp(trade_start)
    formation = frame.loc[frame["date"] <= form_end_ts]
    form_days = trading_calendar(form_start, form_end)
    levels = normalized_prices(pd.DataFrame(
        _wide_array(formation, form_days, permnos, "ret"),
        index=form_days, columns=permnos,
    )).iloc[-1]

    trading = frame.loc[frame["date"] >= trade_start_ts]
    days = trading_calendar(trade_start, trade_end)
    if len(days) == 0:
        raise ValueError(f"no trading days in {trade_start}..{trade_end}")
    rets = pd.DataFrame(
        _wide_array(trading, days, permnos, "ret"), index=days, columns=permnos)
    # Missing terminal rows become False under the original pivot's .eq(True),
    # so a boolean fill value is exactly that result.
    term = pd.DataFrame(
        _wide_array(trading, days, permnos, "terminal", fill_value=False, dtype=bool),
        index=days, columns=permnos)
    return levels, days, rets, term


def price_inputs_fast(
    permnos: list[int], form_start: dt.date, form_end: dt.date,
    trade_start: dt.date, trade_end: dt.date,
) -> tuple[pd.Series, pd.DatetimeIndex, pd.DataFrame, pd.DataFrame]:
    """``price_inputs`` from the cached dense year matrices rather than long scans."""
    years = sorted({form_start.year, form_end.year, trade_start.year, trade_end.year} |
                   set(range(form_start.year, trade_end.year + 1)))
    cached = [_price_year_frame(year)[3] for year in years
              if (PROCESSED_DIR / f"{year}.parquet").exists()]
    form_days = trading_calendar(form_start, form_end)
    formation = _slice_wide_years(cached, form_days, permnos, "ret")
    growth = np.nan_to_num(formation, nan=0.0) + 1.0
    prices = np.cumprod(growth, axis=0)
    level_values = prices[-1] / prices[0]
    levels = pd.Series(level_values, index=pd.Index(permnos), name=form_days[-1])

    days = trading_calendar(trade_start, trade_end)
    if len(days) == 0:
        raise ValueError(f"no trading days in {trade_start}..{trade_end}")
    rets = pd.DataFrame(
        _slice_wide_years(cached, days, permnos, "ret"), index=days, columns=permnos)
    term = pd.DataFrame(
        _slice_wide_years(cached, days, permnos, "terminal", fill_value=False, dtype=np.bool_),
        index=days, columns=permnos)
    return levels, days, rets, term


def trading_inputs(
    permnos: list[int], start: dt.date, end: dt.date
) -> tuple[pd.DatetimeIndex, pd.DataFrame, pd.DataFrame]:
    """Trading calendar plus wide (dates x permno) returns and terminal flags."""
    days = trading_calendar(start, end)
    if len(days) == 0:
        raise ValueError(f"no trading days in {start}..{end}")
    frame = load_daily(days[0], days[-1], ["permno", "date", "ret", "terminal"], permnos=permnos)
    rets = frame.pivot(index="date", columns="permno", values="ret").reindex(
        index=days, columns=permnos
    )
    term = (
        frame.pivot(index="date", columns="permno", values="terminal")
        .reindex(index=days, columns=permnos)
        .eq(True)
    )
    return days, rets, term


#: Per-process adjusted-volume years. Consecutive cohorts share almost all of
#: their eighteen-month volume window, so the shard worker keeps the three
#: calendar years such a window can touch rather than re-scanning them monthly.
_VOLUME_YEAR_CACHE: OrderedDict[tuple, tuple] = OrderedDict()
_VOLUME_YEAR_CACHE_SIZE = 3


def _volume_year_frame(raw_dir: Path, year: int) -> tuple:
    """One raw year's adjusted volume, cached by file identity in this process."""
    path = raw_dir / f"{year}.parquet"
    stat = path.stat()
    key = (str(raw_dir.resolve()), year, stat.st_size, stat.st_mtime_ns)
    hit = _VOLUME_YEAR_CACHE.get(key)
    if hit is not None:
        _VOLUME_YEAR_CACHE.move_to_end(key)
        return hit
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    table = pq.read_table(path, columns=VolumeSource.COLUMNS)
    date_index = table.schema.get_field_index("dlycaldt")
    table = table.set_column(date_index, "dlycaldt", pc.cast(table["dlycaldt"], pa.timestamp("ns")))
    frame = table.to_pandas(self_destruct=True)
    frame["adjvol"] = adjusted_volume(frame["dlyvol"], frame["dlycumfacshr"])
    frame["date"] = frame["dlycaldt"]
    frame = frame.loc[:, ["permno", "date", "adjvol"]]
    wide = _year_wide_fast(frame, year, {"adjvol": (np.nan, np.float64)}, include_counts=True)
    cached = (frame, None, None, wide)
    for stale_key in [k for k in _VOLUME_YEAR_CACHE if k[:2] == key[:2]]:
        _VOLUME_YEAR_CACHE.pop(stale_key, None)
    _VOLUME_YEAR_CACHE[key] = cached
    while len(_VOLUME_YEAR_CACHE) > _VOLUME_YEAR_CACHE_SIZE:
        _VOLUME_YEAR_CACHE.popitem(last=False)
    return cached


class VolumeSource:
    """Split-adjusted daily volume of a cohort's legs, read per year from the raw files."""

    COLUMNS: ClassVar[list[str]] = ["permno", "dlycaldt", "dlyvol", "dlycumfacshr"]

    def __init__(self, raw_dir: Path | str | None = None):
        self.raw_dir = Path(raw_dir) if raw_dir else Path(RAW_DAILY_DIR)

    def window(self, permnos: list[int], start: dt.date, end: dt.date) -> pd.DataFrame:
        """Long ``(permno, date, adjvol)`` over [start, end] for the requested legs."""
        files = [
            self.raw_dir / f"{year}.parquet"
            for year in range(start.year, end.year + 1)
        ]
        missing = [str(path) for path in files if not path.exists()]
        if missing:
            raise FileNotFoundError("Table 9B requires split-adjusted volume inputs; missing "
                                    + ", ".join(missing))
        empty = pd.DataFrame({"permno": pd.Series(dtype="int64"),
                              "date": pd.Series(dtype="datetime64[ns]"),
                              "adjvol": pd.Series(dtype="float64")})
        wanted = pd.Index(sorted({int(p) for p in permnos}))
        if wanted.empty:
            return empty
        start_ts, end_ts = pd.Timestamp(start), pd.Timestamp(end)
        pieces = []
        for year in range(start.year, end.year + 1):
            frame, _groups, _dates, _wide = _volume_year_frame(self.raw_dir, year)
            rows = frame.loc[
                frame["permno"].isin(wanted)
                & frame["date"].between(start_ts, end_ts, inclusive="both")
            ]
            if not rows.empty:
                pieces.append(rows)
        if not pieces:
            return empty
        return pd.concat(pieces, ignore_index=True, copy=False)


def volume_wide_fast(raw_dir: Path | str | None, permnos: list[int],
                     start: dt.date, end: dt.date) -> tuple[pd.DataFrame, int]:
    """The cohort's wide adjusted volume direct from cached dense year matrices.

    Returns ``(wide, long-row-count)``.  If a selected stock-day has duplicate source
    rows, fall back to the long-frame path so identical duplicates are accepted and
    conflicting duplicates raise exactly as ``volume_wide`` does.
    """
    source = VolumeSource(raw_dir)
    start64, end64 = np.datetime64(start), np.datetime64(end)
    wanted = np.asarray(permnos)
    pieces: list[np.ndarray] = []
    date_pieces: list[np.ndarray] = []
    row_count = 0
    duplicated = False
    for year in range(start.year, end.year + 1):
        wide = _volume_year_frame(source.raw_dir, year)[3]
        dates = wide["dates"]
        lo = np.searchsorted(dates, start64, side="left")
        hi = np.searchsorted(dates, end64, side="right")
        if lo >= hi:
            continue
        source_cols_all = np.searchsorted(wide["permnos"], wanted)
        in_range = source_cols_all < len(wide["permnos"])
        col_ok = np.zeros(len(wanted), dtype=bool)
        col_ok[in_range] = wide["permnos"][source_cols_all[in_range]] == wanted[in_range]
        rows = np.arange(lo, hi)
        counts = np.zeros((len(rows), len(wanted)), dtype=np.uint8)
        if col_ok.any():
            dest_cols = np.flatnonzero(col_ok)
            source_cols = source_cols_all[col_ok]
            counts[:, dest_cols] = wide["counts"][np.ix_(rows, source_cols)]
        row_count += int(counts.sum())
        duplicated = duplicated or bool((counts > 1).any())
        piece = np.full((len(rows), len(wanted)), np.nan)
        if col_ok.any():
            piece[:, dest_cols] = wide["adjvol"][np.ix_(rows, source_cols)]
        pieces.append(piece)
        date_pieces.append(dates[lo:hi])
    if duplicated:
        volume = source.window(permnos, start, end)
        return volume_wide(volume, permnos), len(volume)
    if not pieces:
        return pd.DataFrame(columns=permnos).astype(float), 0
    matrix = np.concatenate(pieces, axis=0)
    dates = pd.DatetimeIndex(np.concatenate(date_pieces))
    return pd.DataFrame(matrix, index=dates, columns=permnos), row_count


def volume_wide(volume: pd.DataFrame, permnos: list[int]) -> pd.DataFrame:
    """(days x permno) split-adjusted volume; one row per stock-day."""
    if volume.empty:
        return pd.DataFrame(columns=permnos).astype(float)
    dates = pd.DatetimeIndex(np.sort(volume["date"].unique()))
    rows = dates.get_indexer(volume["date"])
    cols = pd.Index(permnos).get_indexer(volume["permno"])
    keep = (rows >= 0) & (cols >= 0)
    if not keep.all():
        rows, cols = rows[keep], cols[keep]
        values = volume["adjvol"].to_numpy()[keep]
    else:
        values = volume["adjvol"].to_numpy()
    keys = rows.astype(np.int64) * len(permnos) + cols.astype(np.int64)
    order = np.argsort(keys, kind="stable")
    sorted_keys = keys[order]
    duplicate_starts = np.flatnonzero(sorted_keys[1:] == sorted_keys[:-1]) + 1
    for pos in duplicate_starts:
        first = order[pos - 1]
        current = order[pos]
        same = values[current] == values[first]
        same |= np.isnan(values[current]) & np.isnan(values[first])
        if not same:
            raise ValueError("Conflicting adjusted volume observations")
    wide = np.full((len(dates), len(permnos)), np.nan)
    wide[rows, cols] = values
    return pd.DataFrame(wide, index=dates, columns=permnos)


def recall_flags_from_wide(
    wide: pd.DataFrame,
    permnos: list[int],
    trading_days: pd.DatetimeIndex,
    stats_end: dt.date | None = None,
    sd_multiple: float = 1.0,
    rolling: bool = False,
    returns: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Wide (trading dates x permno) bool: the short leg's high-volume days.

    ``volume`` is the cohort's eighteen-month window; the threshold is that
    window's mean plus one standard deviation per stock, or its first
    ``stats_end`` days when the alternative "formation months" window is asked
    for. Days with no recorded volume (every Nasdaq row before November 1982,
    every day a stock has no row) are False: there is no average to exceed.

    ``rolling`` replaces that single threshold with the mean and standard
    deviation of the eighteen months ending the day before each day flagged
    (``project.recalls.rolling_volume_thresholds``), which needs ``volume`` to
    reach back eighteen months before the first trading day. ``returns``, when
    given, keeps a flag only on a day that stock's price falls.
    """
    if wide.empty:
        return pd.DataFrame(False, index=trading_days, columns=permnos)
    days = wide.reindex(index=trading_days)
    if rolling:
        limits = rolling_volume_thresholds(wide, trading_days, sd_multiple)
        flags = high_volume_days(days, thresholds=limits)
    else:
        stats = wide if stats_end is None else wide.loc[wide.index <= pd.Timestamp(stats_end)]
        flags = high_volume_days(days, thresholds=volume_thresholds(stats, sd_multiple))
    flags = flags.astype(bool)
    if returns is not None:
        falls = pd.DataFrame(returns).astype("float64").reindex(
            index=trading_days, columns=permnos
        ).lt(0.0)
        flags = flags & falls.fillna(False)
    return flags


def recall_flags(
    volume: pd.DataFrame,
    permnos: list[int],
    trading_days: pd.DatetimeIndex,
    stats_end: dt.date | None = None,
    sd_multiple: float = 1.0,
    rolling: bool = False,
    returns: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Wide high-volume flags of a long volume frame; see ``recall_flags_from_wide``."""
    return recall_flags_from_wide(
        volume_wide(volume, permnos), permnos, trading_days,
        stats_end=stats_end, sd_multiple=sd_multiple, rolling=rolling, returns=returns,
    )


# --------------------------------------------------------------------------- #
# one cohort
# --------------------------------------------------------------------------- #
@dataclass
class Config:
    cache_root: str
    out_root: str
    end: tuple[int, int] = (2002, 12)
    raw_dir: str = ""
    force: bool = False
    #: the paper's "more than one standard deviation"; other multiples are a sensitivity
    sd_multiple: float = 1.0
    #: the recall reading of REVIEW_NOTES section 74; R0 is the shipped one
    reading: str = READING_CONTROL


def cohort_cache_dir(cfg: Config, year: int, month: int) -> Path:
    return Path(cfg.cache_root) / "cohorts" / f"{year:04d}-{month:02d}"


def cohort_out_dir(cfg: Config, year: int, month: int) -> Path:
    return Path(cfg.out_root) / "cohorts" / f"{year:04d}-{month:02d}"


@numba.njit(cache=True, error_model="numpy")
def _compound_monthly_kernel(values, periods):
    """Month products in input row order within each month, sorted by month."""
    if values.shape[0] == 0:
        return np.empty(0, dtype=np.int64), np.empty(0)
    lo = periods[0]
    hi = periods[0]
    for i in range(periods.shape[0]):
        lo = min(lo, periods[i])
        hi = max(hi, periods[i])
    size = int(hi - lo + 1)
    prod = np.ones(size)
    present = np.zeros(size, dtype=np.bool_)
    for i in range(values.shape[0]):
        if not np.isnan(values[i]):
            slot = int(periods[i] - lo)
            prod[slot] *= 1.0 + values[i]
            present[slot] = True
    count = 0
    for i in range(size):
        if present[i]:
            count += 1
    keys = np.empty(count, dtype=np.int64)
    out = np.empty(count)
    at = 0
    for i in range(size):
        if present[i]:
            keys[at] = i + lo
            out[at] = prod[i] - 1.0
            at += 1
    return keys, out


def _month_periods(index) -> np.ndarray:
    """Integer month keys (year * 12 + month - 1), cheap enough to reuse."""
    index = pd.DatetimeIndex(index)
    return (index.year.to_numpy() * 12 + index.month.to_numpy() - 1).astype(np.int64)


def _compound_monthly(values, index, periods=None) -> pd.Series:
    """``cohort_monthly``'s arithmetic without pandas groupby fixed costs."""
    if periods is None:
        periods = _month_periods(index)
    keys, out = _compound_monthly_kernel(np.asarray(values, dtype=float), periods)
    return pd.Series(
        out,
        index=pd.DatetimeIndex([
            pd.Period(year=int(key) // 12, month=int(key) % 12 + 1, freq="M")
            .to_timestamp(how="end").normalize()
            for key in keys
        ]),
        dtype=float,
    )


class ResultMonthly:
    """Monthly series of one engine result, reusing its wide numeric blocks.

    ``portfolio_monthly`` slices and materialises the same five
    ``(days x pairs)`` frames for every portfolio and capital.  One cohort has
    thousands of pair columns but only six trading months, so keeping the blocks
    once and repeating exactly the same NumPy reductions is a large constant-factor
    win.  If a lightweight result lacks the engine's trade log/leg values, callers
    fall back to ``portfolio_monthly``.
    """

    def __init__(self, result=None, *, kernel_result=None, index=None, columns=None):
        self.result = result
        if kernel_result is None:
            self.index = pd.DatetimeIndex(result.pair_returns.index)
            self.columns = list(result.pair_returns.columns)
            self.pay = result.pair_payoffs.to_numpy(dtype=float)
            self.lpay = result.long_payoffs.to_numpy(dtype=float)
            self.lval = result.long_values.to_numpy(dtype=float)
            self.spay = result.short_payoffs.to_numpy(dtype=float)
            self.sval = result.short_values.to_numpy(dtype=float)
            self.qval = result.short_position_values.to_numpy(dtype=float)
            self.has_trades = getattr(result, "trades", None) is not None and len(result.trades) > 0
        else:
            # Table 9B uses the raw kernel arrays directly.  The reductions below are
            # the same NumPy calls in the same column order as the pandas path, but the
            # five recall scenarios no longer pay the fixed cost of seven wide frames each.
            (_pair_ret, self.pay, self.lpay, self.lval, self.spay, self.sval,
             self.qval) = kernel_result[:7]
            self.index = pd.DatetimeIndex(index)
            self.columns = list(columns)
            self.has_trades = len(kernel_result[8]) > 0
        self.position = {column: i for i, column in enumerate(self.columns)}
        self.periods = _month_periods(self.index)

    def _slice(self, ranks) -> slice | None:
        """Column slice of the selected ranks, or None when not a contiguous block."""
        if ranks is None:
            return slice(0, len(self.columns))
        positions = [self.position[col] for col in ranks if col in self.position]
        if not positions:
            return slice(0, 0)
        if positions != list(range(positions[0], positions[-1] + 1)):
            return None
        return slice(positions[0], positions[-1] + 1)

    def monthly(self, ranks, capital: str) -> pd.Series:
        """Exactly ``portfolio_monthly(..., capital, "position")`` for engine results."""
        if capital not in ("employed", "committed"):
            return portfolio_monthly(self.result, ranks, capital, SHORT_WEIGHTS)
        selected = self._slice(ranks)
        if selected is None:
            return portfolio_monthly(self.result, ranks, capital, SHORT_WEIGHTS)
        n_sel = selected.stop - selected.start
        if n_sel == 0:
            return pd.Series(dtype=float)
        if capital == "committed" and self.has_trades:
            daily = np.nansum(self.pay[:, selected], axis=1) / n_sel
            return _compound_monthly(daily, self.index, self.periods)

        lp = self.lpay[:, selected].sum(axis=1)
        lv_raw = self.lval[:, selected]
        sp_raw = self.spay[:, selected]
        sv_raw = self.sval[:, selected]
        spos = self.qval[:, selected]
        stock_ret = sp_raw / np.where(sv_raw > 0, sv_raw, 1.0)
        sp = (spos * stock_ret).sum(axis=1)
        sv = spos.sum(axis=1)
        n_open = ((lv_raw > 0) | (sv_raw > 0)).sum(axis=1).astype(float)
        lv = lv_raw.sum(axis=1)
        with np.errstate(invalid="ignore", divide="ignore"):
            long_ret = np.where(lv > 0, lp / lv, 0.0)
            short_ret = np.where(sv > 0, sp / sv, 0.0)
        if capital == "committed":
            scale = n_open / n_sel
            long_ret, short_ret = long_ret * scale, short_ret * scale
        else:
            live = n_open > 0
            long_ret = np.where(live, long_ret, np.nan)
            short_ret = np.where(live, short_ret, np.nan)
        return (_compound_monthly(long_ret, self.index, self.periods)
                - _compound_monthly(short_ret, self.index, self.periods))


def monthly_rows(run: str, portfolio: str, capital: str, monthly: pd.Series) -> list[dict]:
    return [
        {"run": run, "portfolio": portfolio, "capital": capital, "month_end": ts, "ret": float(v)}
        for ts, v in monthly.items()
    ]


def trade_counts(trades: pd.DataFrame, short_no_volume: set[int]) -> dict:
    """Trade-log counts and payoff sums by reason and era (1983 = Nasdaq volume starts)."""
    out: dict = {"trades": len(trades)}
    reason_values = trades["reason"].to_numpy()
    payoff_values = trades["payoff"].to_numpy(dtype=float)
    for reason in np.unique(reason_values):
        mask = reason_values == reason
        out[f"n_{reason}"] = int(mask.sum())
        out[f"payoff_{reason}"] = float(payoff_values[mask].sum())
    close = trades["close_date"].to_numpy()
    open_dates = trades["open_date"].to_numpy()
    pre = close < np.datetime64("1983-01-01")
    recalled_values = reason_values == "recalled"
    recalled = int(recalled_values.sum())
    out["trades_pre1983"] = int(pre.sum())
    out["recalled_pre1983"] = int((pre & recalled_values).sum())
    out["trades_post1983"] = int(len(trades) - out["trades_pre1983"])
    out["recalled_post1983"] = recalled - out["recalled_pre1983"]
    out["trades_short_without_volume"] = int(
        np.isin(trades["short_permno"].to_numpy(), list(short_no_volume)).sum()
    )
    out["open_days"] = int(
        ((close - open_dates) / np.timedelta64(1, "D")).sum()
    )
    return out


def control_check(trades: pd.DataFrame, monthlies: dict,
                  cfg: Config, year: int, month: int) -> dict:
    """Compare the control run with the shipped cache: trade log and monthly returns."""
    cache = cohort_cache_dir(cfg, year, month)
    out: dict = {}
    want_trades = pd.read_parquet(cache / "w1_trades.parquet")
    out["trades_identical"] = bool(
        len(want_trades) == len(trades)
        and want_trades.reset_index(drop=True).equals(trades.reset_index(drop=True))
    )
    want = pd.read_parquet(cache / "monthly.parquet")
    want = want[(want["table"] == "t1") & (want["wait"] == WAIT)]
    gap = 0.0
    miss = 0
    for pname in PORTFOLIOS:
        for capital in ("employed", "committed"):
            monthly = monthlies[(pname, capital)]
            got = pd.Series(monthly.to_numpy(), index=pd.DatetimeIndex(monthly.index))
            part = want[(want["portfolio"] == pname) & (want["capital"] == capital)]
            ref = pd.Series(part["ret"].to_numpy(), index=pd.DatetimeIndex(part["month_end"]))
            ref = ref.reindex(got.index)
            miss += int(ref.isna().sum())
            if ref.notna().any():
                gap = max(gap, float(np.max(np.abs(got[ref.notna()] - ref[ref.notna()]))))
    out["month_gap"] = gap
    out["month_missing"] = miss
    return out


def build_cohort(cfg: Config, year: int, month: int) -> dict:
    """Re-simulate one cohort under every run and cache its monthly returns."""
    features = reading_features(cfg.reading)
    pairs = pd.read_parquet(cohort_cache_dir(cfg, year, month) / "pairs.parquet")
    permnos = sorted(set(pairs["permno_1"]) | set(pairs["permno_2"]))
    form_start, form_end, trade_start, trade_end = cohort_class(year, month, cfg.end)

    levels, days, rets, term = price_inputs_fast(
        permnos, form_start, form_end, trade_start, trade_end)
    # The rolling reading compares a day with the 18 months before it, so its
    # volume has to reach back 18 months from the first trading day; on the
    # shipped reading that start is exactly the formation start, as before.
    vol_year, vol_month = shift_month(trade_start.year, trade_start.month,
                                      -18 if features["rolling"] else -12)
    wide, volume_rows = volume_wide_fast(
        cfg.raw_dir, permnos, dt.date(vol_year, vol_month, 1), trade_end)

    own = wide.loc[(wide.index >= pd.Timestamp(form_start))
                   & (wide.index <= pd.Timestamp(trade_end))]
    thresholds = volume_thresholds(own, cfg.sd_multiple)
    no_volume = {int(p) for p in thresholds.index[thresholds.isna()]}
    rearm_flags = recall_flags_from_wide(
        wide, permnos, days, sd_multiple=cfg.sd_multiple,
        rolling=features["rolling"], returns=rets if features["fall_only"] else None,
    )
    if cfg.reading == READING_CONTROL:
        runs = RUNS
        flags = {
            RUN_OFF: None,
            RUN_REARM: rearm_flags,
            RUN_IMMEDIATE: rearm_flags,
            RUN_LOCK: rearm_flags,
            RUN_WINDOW: recall_flags_from_wide(wide, permnos, days, stats_end=form_end,
                                               sd_multiple=cfg.sd_multiple),
        }
    else:
        # a reading moves the primary run only; the shipped alternatives stay out
        runs = (RUN_OFF, RUN_REARM)
        flags = {RUN_OFF: None, RUN_REARM: rearm_flags}
    rearm_runs = (RUN_REARM, RUN_WINDOW)
    lock_runs = (RUN_LOCK,)

    prepared = prepare_cohort_arrays(pairs, rets, term, levels)
    aligned: dict[str, np.ndarray | None] = {}
    for run in runs:
        frame = flags[run]
        if frame is None:
            aligned[run] = None
        else:
            aligned[run] = (pd.DataFrame(frame)
                            .reindex(index=days, columns=prepared.permnos)
                            .fillna(False).to_numpy(dtype=bool))

    rows: list[dict] = []
    counts: dict[str, dict] = {}
    control: dict = {}
    off_monthlies: dict = {}
    for run in runs:
        kernel_result = simulate_prepared_cohort(
            prepared, wait=WAIT, recall=aligned[run],
            recall_rearm=run in rearm_runs, recall_lock=run in lock_runs,
            recall_immediate=features["immediate"] and run == RUN_REARM,
            recall_either=features["either"] and run == RUN_REARM,
        )
        trades = kernel_trades(prepared, kernel_result)
        computer = ResultMonthly(kernel_result=kernel_result,
                                 index=days, columns=prepared.ranks)
        for pname, ranks in PORTFOLIOS.items():
            for capital in ("employed", "committed"):
                monthly = computer.monthly(ranks, capital)
                if run == RUN_OFF:
                    off_monthlies[(pname, capital)] = monthly
                rows += monthly_rows(run, pname, capital, monthly)
        counts[run] = trade_counts(trades, no_volume)
        if run == RUN_OFF:
            control = control_check(trades, off_monthlies, cfg, year, month)

    out_dir = cohort_out_dir(cfg, year, month)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "summary.json").unlink(missing_ok=True)
    pd.DataFrame(rows, columns=["run", "portfolio", "capital", "month_end", "ret"]).to_parquet(
        out_dir / "monthly.parquet"
    )
    summary = {
        "cohort": f"{year:04d}-{month:02d}",
        "pairs": len(pairs),
        "legs": len(permnos),
        "legs_without_volume": len(no_volume),
        "formation": [str(form_start), str(form_end)],
        "trading": [str(trade_start), str(trade_end)],
        "volume_rows": volume_rows,
        "reading": cfg.reading,
        "reading_features": features,
        "recall_days": {
            run: int(flags[run].to_numpy().sum()) for run in (RUN_REARM, RUN_WINDOW)
            if flags.get(run) is not None
        },
        "trades": counts,
        "control": control,
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, default=float) + "\n")
    return summary


def cohort_complete(cfg: Config, year: int, month: int) -> bool:
    return (cohort_out_dir(cfg, year, month) / "summary.json").exists()


# --------------------------------------------------------------------------- #
# shard runner (plain subprocesses; never multiprocessing: /dev/shm is read-only)
# --------------------------------------------------------------------------- #
def build_shard(path: Path) -> int:
    payload = json.loads(path.read_text())
    cfg = Config(**payload["config"])
    cfg.end = tuple(cfg.end)  # type: ignore[assignment]
    pin_arrow_threads()
    failures = 0
    for year, month in payload["jobs"]:
        started = time.time()
        try:
            summary = build_cohort(cfg, year, month)
        except Exception as exc:  # noqa: BLE001 - reported, never swallowed
            failures += 1
            print(f"[fail] {year}-{month:02d}: {type(exc).__name__}: {exc}", file=sys.stderr)
            continue
        print(
            f"[built] {year}-{month:02d} pairs={summary['pairs']} "
            f"recall_days={summary['recall_days'][RUN_REARM]} "
            f"trades={summary['trades'][RUN_REARM]['trades']} "
            f"recalled={summary['trades'][RUN_REARM].get('n_recalled', 0)} "
            f"control={'ok' if summary['control'].get('trades_identical') else 'DIFF'} "
            f"{time.time() - started:.1f}s",
            flush=True,
        )
    return 1 if failures else 0


def run_jobs(cfg: Config, jobs: list[tuple[int, int]], workers: int) -> None:
    """Build ``jobs`` in ``workers`` child processes: contiguous blocks, one shard file each."""
    if not jobs:
        return
    shard_dir = Path(cfg.out_root) / "shards"
    shard_dir.mkdir(parents=True, exist_ok=True)
    workers = max(1, min(workers, len(jobs)))
    # Later cohorts scan much larger years and cost several times the earliest
    # ones.  Pair-file size is a cheap proxy for that cost.  Contiguous
    # approximately equal-weight blocks both balance the shards and preserve the
    # per-year panel caches; round-robin shards throw most of that locality away.
    weights = np.ones(len(jobs))
    for index, (year, month) in enumerate(jobs):
        try:
            weights[index] = max(1, (cohort_cache_dir(cfg, year, month) / "pairs.parquet").stat().st_size)
        except OSError:
            pass
    cumulative = np.cumsum(weights)
    total = float(cumulative[-1])
    cuts = [0]
    for shard in range(1, workers):
        target = total * shard / workers
        cut = int(np.searchsorted(cumulative, target, side="left"))
        cut = max(cuts[-1], min(cut, len(jobs) - (workers - shard)))
        cuts.append(cut)
    cuts.append(len(jobs))
    blocks = [jobs[cuts[index]:cuts[index + 1]] for index in range(workers)]
    size = max(len(block) for block in blocks)
    print(f"building {len(jobs)} cohorts in {len(blocks)} shards of <= {size}", flush=True)
    started = time.time()
    running = []
    for index, block in enumerate(blocks):
        path = shard_dir / f"shard-{index:03d}.json"
        path.write_text(json.dumps({"config": asdict(cfg), "jobs": block}) + "\n")
        entry_point = ROOT / "scripts" / "claims" / "table9b_recalls.py"
        running.append(
            (subprocess.Popen([sys.executable, str(entry_point), "shard", str(path)]),
             path)
        )
    failures = [path.name for process, path in running if process.wait() != 0]
    if failures:
        raise SystemExit(f"{len(failures)} of {len(running)} shards failed: {failures}")
    print(f"built {len(jobs)} cohorts in {time.time() - started:.1f}s wall", flush=True)


# --------------------------------------------------------------------------- #
# aggregation
# --------------------------------------------------------------------------- #
def strategy_series(frame: pd.DataFrame, end_ts: pd.Timestamp) -> pd.Series:
    """Overlap-average one portfolio's cohort months into the strategy series."""
    months = {
        cohort: pd.Series(group["ret"].to_numpy(), index=pd.DatetimeIndex(group["month_end"]))
        for cohort, group in frame.groupby("cohort", sort=True)
    }
    series = overlap_average(months)
    return series[series.index <= end_ts]


def panel_stats(
    frame: pd.DataFrame, end_ts: pd.Timestamp, capital_key: str = "capital"
) -> pd.DataFrame:
    """Statistics x portfolio for one capital convention, with the committed mean row."""
    out = {}
    for capital in ("employed", "committed"):
        part = frame[frame[capital_key] == capital]
        out[capital] = pd.DataFrame(
            {
                pname: summary_stats(strategy_series(part[part["portfolio"] == pname], end_ts))
                for pname in PORTFOLIOS
            }
        )
    employed = out["employed"]
    employed.loc["committed_mean"] = out["committed"].loc["mean"]
    return employed.loc[[key for key, _ in STAT_ROWS]]


def load_run_frame(cfg: Config, cohorts: list[tuple[int, int]]) -> pd.DataFrame:
    frames = []
    for year, month in cohorts:
        frame = pd.read_parquet(cohort_out_dir(cfg, year, month) / "monthly.parquet")
        frame["cohort"] = pd.Timestamp(year, month, 1) + pd.offsets.MonthEnd(0)
        frames.append(frame)
    return pd.concat(frames, ignore_index=True)


def load_shipped_frame(cfg: Config, cohorts: list[tuple[int, int]]) -> pd.DataFrame:
    """Our shipped Table 1 Panel B series: the shared cache's own monthly rows."""
    frames = []
    for year, month in cohorts:
        frame = pd.read_parquet(cohort_cache_dir(cfg, year, month) / "monthly.parquet")
        frame = frame[(frame["table"] == "t1") & (frame["wait"] == WAIT)]
        frame["cohort"] = pd.Timestamp(year, month, 1) + pd.offsets.MonthEnd(0)
        frames.append(frame.loc[:, ["portfolio", "capital", "month_end", "ret", "cohort"]])
    return pd.concat(frames, ignore_index=True)


def load_summaries(cfg: Config, cohorts: list[tuple[int, int]]) -> list[dict]:
    return [
        json.loads((cohort_out_dir(cfg, year, month) / "summary.json").read_text())
        for year, month in cohorts
    ]


def mark(ours: float, paper: float) -> str:
    """The replication check's mark: ✓ within 10% of the paper, ~ within 25%."""
    if ours is None or not np.isfinite(ours) or not np.isfinite(paper) or paper == 0:
        return ""
    gap = abs(ours / paper - 1)
    return "✓" if gap <= 0.10 else ("~" if gap <= 0.25 else "✗")


def fmt(value: float, pct: bool) -> str:
    if value is None or not np.isfinite(value):
        return "NA"
    return f"{100 * value:.2f}%" if pct else f"{value:.3f}"


def tally_line(marks: list[str]) -> str:
    n = sum(m != "" for m in marks)
    return (
        f"Cells: {n}; ✓ {marks.count('✓')} (within 10%), ~ {marks.count('~')} (within 25%), "
        f"✗ {marks.count('✗')}."
    )

# --------------------------------------------------------------------------- #
# outputs
# --------------------------------------------------------------------------- #
def recall_share(summaries: list[dict], run: str, era: str) -> tuple[int, int]:
    trades = sum(s["trades"][run][f"trades_{era}"] for s in summaries)
    recalled = sum(s["trades"][run][f"recalled_{era}"] for s in summaries)
    return recalled, trades


def control_totals(summaries: list[dict]) -> dict:
    identical = sum(1 for s in summaries if s["control"].get("trades_identical"))
    gaps = [s["control"].get("month_gap", float("nan")) for s in summaries]
    return {
        "n": len(summaries),
        "identical": identical,
        "worst": float(np.nanmax(gaps)) if gaps else float("nan"),
        "missing": sum(s["control"].get("month_missing", 0) for s in summaries),
    }


def declines(shipped: pd.DataFrame, ours: pd.DataFrame, paper: dict,
             row: str = "mean") -> dict[str, tuple[float, float]]:
    """(our bp change, the paper's bp change) for one return row of each portfolio."""
    out = {}
    for pname in PORTFOLIOS:
        ours_bp = (float(shipped.loc[row, pname]) - float(ours.loc[row, pname])) * 1e4
        paper_bp = (paper["table1_panel_b"][pname][row]
                    - paper["table9_panel_b"][pname][row]) * 1e4
        out[pname] = (ours_bp, paper_bp)
    return out


def same_sign_and_order(ours_bp: float, paper_bp: float) -> bool:
    """True when our change has the paper's sign and is within a factor of two."""
    if ours_bp * paper_bp <= 0:
        return False
    ratio = abs(ours_bp / paper_bp)
    return 0.5 <= ratio <= 2.0


def compare_block(
    frame: pd.DataFrame, target: dict, heading: str, marks: list[str]
) -> list[str]:
    lines = [f"### {heading}", "", "| statistic | " + " | ".join(PORTFOLIOS) + " |",
             "|---|" + "---|" * len(PORTFOLIOS)]
    for key, label in STAT_ROWS:
        cells = []
        for pname in PORTFOLIOS:
            ours = float(frame.loc[key, pname])
            paper = target[pname][key]
            got = mark(ours, paper)
            marks.append(got)
            cells.append(f"{fmt(ours, key in PCT_STATS)} / {fmt(paper, key in PCT_STATS)} {got}"
                         .strip())
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    return lines


def write_csv(tables: dict[str, pd.DataFrame], path: Path) -> Path:
    rows = []
    for run, frame in tables.items():
        for key, _ in STAT_ROWS:
            for pname in PORTFOLIOS:
                rows.append({"run": run, "portfolio": pname, "statistic": key,
                             "value": float(frame.loc[key, pname])})
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(path, index=False, float_format="%.10g")
    return path


def _bp_list(panel1: dict, panel9: dict) -> str:
    parts = [f"{(panel1[p]['mean'] - panel9[p]['mean']) * 1e4:.1f}" for p in PORTFOLIOS]
    return ", ".join(parts)


# --------------------------------------------------------------------------- #
# hand check: one recall-closed trade, end to end
# --------------------------------------------------------------------------- #
def write_report(
    cfg: Config,
    cohorts: list[tuple[int, int]],
    tables: dict[str, pd.DataFrame],
    summaries: list[dict],
    paper: dict,
    runtime: float,
    workers: int,
) -> Path:
    """Write report/replication/claims/TABLE9B.md from the run's own numbers."""
    shipped = tables[SHIPPED]
    readings = [(RUN_REARM, "primary: re-entry only on a new episode"),
                (RUN_IMMEDIATE, "alternative: immediate re-entry"),
                (RUN_LOCK, "alternative: no re-entry in the cohort")]
    rows = [("mean", "fully invested"), ("committed_mean", "committed capital")]
    panel_b = paper["table9_panel_b"]
    panel_b1 = paper["table1_panel_b"]
    control = control_totals(summaries)
    pdf = ROOT / "pairs-trading-performance-of-a-relative-value-arbitrage-rule_final.pdf"
    pdf_lines = pdftxt.paper_lines(str(pdf))
    quote = pdftxt.quote(pdf_lines, "The second test is motivated",
                         "opportunity cost of short recalls")
    panel_block = pdftxt.table9_panel_b(pdf_lines)
    changes = {(run, row): declines(shipped, tables[run], paper, row)
               for run, _ in readings for row in ("mean", "committed_mean")}
    marks: dict[str, list[str]] = {}
    blocks = []
    for run, label in readings:
        got: list[str] = []
        blocks.append("\n".join(compare_block(tables[run], panel_b, label, got)))
        marks[run] = got
    window_got: list[str] = []
    window_block = "\n".join(compare_block(
        tables[RUN_WINDOW], panel_b, "variant: re-arm plus the 12-month volume window",
        window_got))
    low = min(d for d, _ in changes[(RUN_REARM, "mean")].values())
    high = max(d for d, _ in changes[(RUN_REARM, "mean")].values())
    gains = sum(1 for d, _ in changes[(RUN_REARM, "mean")].values() if d > 0)
    key_marks = {run: [mark(float(tables[run].loc[r, p]), panel_b[p][r])
                       for r in KEY_ROWS for p in PORTFOLIOS]
                 for run, _ in readings}
    t_stats = {run: min(float(tables[run].loc["t_stat", p]) for p in PORTFOLIOS)
               for run, _ in readings}
    levels = {run: {p: float(tables[run].loc["mean", p]) for p in PORTFOLIOS}
              for run, _ in readings}
    part_a = all(t_stats[run] > 2.0 for run, _ in readings) and all(
        levels[run][p] > 0 for run, _ in readings for p in PORTFOLIOS)
    legs = sum(s["legs"] for s in summaries)
    off_trades = sum(s["trades"][RUN_OFF]["trades"] for s in summaries)
    trade_count = sum(s["trades"][RUN_REARM]["trades"] for s in summaries)
    closed_shares = {}
    for run, _ in readings:
        hits = sum(s["trades"][run].get("n_recalled", 0) for s in summaries)
        total = sum(s["trades"][run]["trades"] for s in summaries)
        closed_shares[run] = hits / total if total else float("nan")
    flagged = sum(s["recall_days"][RUN_REARM] for s in summaries)
    hold = sum(s["trades"][RUN_REARM].get("open_days", 0)
               for s in summaries) / trade_count if trade_count else float("nan")
    off_hold = sum(s["trades"][RUN_OFF].get("open_days", 0)
                   for s in summaries) / off_trades if off_trades else float("nan")
    leg_days = legs * 126
    flagged_share = flagged / leg_days if leg_days else float("nan")
    closed = sum(s["trades"][RUN_REARM].get("n_recalled", 0) for s in summaries)
    closed_share = closed / trade_count if trade_count else float("nan")
    pre_hit, pre_all = recall_share(summaries, RUN_REARM, "pre1983")
    post_hit, post_all = recall_share(summaries, RUN_REARM, "post1983")
    win_pre, win_pre_all = recall_share(summaries, RUN_WINDOW, "pre1983")
    win_post, win_post_all = recall_share(summaries, RUN_WINDOW, "post1983")
    blind = sum(s["legs_without_volume"] for s in summaries)
    short_blind = sum(s["trades"][RUN_REARM]["trades_short_without_volume"] for s in summaries)
    payoff = sum(sum(v for k, v in s["trades"][RUN_REARM].items() if k.startswith("payoff_"))
                 for s in summaries)
    payoff_off = sum(sum(v for k, v in s["trades"][RUN_OFF].items() if k.startswith("payoff_"))
                     for s in summaries)
    command = f"python scripts/claims/table9b_recalls.py run --workers {workers}"
    runtime_text = f"{runtime:.0f}" if np.isfinite(runtime) else "unrecorded"

    lines: list[str] = [
        "# Table 9 Panel B: short recalls on high volume",
        "",
        "Two-part claim (GGR 2006, section 3.9, Table 9 Panel B, PDF pp. 824-825).",
        "(a) With short recalls the profits \"remain large and positive\", and the",
        "Newey-West t-statistics stay significant. (b) The profits \"decline",
        "slightly by 4-13 bp per month\" against the same rule without recalls",
        "(Table 1 Panel B). Part (b) is measured as a change against our own",
        "Table 1 Panel B, on both return rows the paper prints.",
        "",
        f"Generated by `{command}`, {len(cohorts)} cohorts, {runtime_text} s of",
        f"cohort building at {workers} workers. Deterministic: no random number is",
        "drawn anywhere. The CSV beside this file holds every statistic in long",
        "form.",
        "",
        f"## 0. Read this first: {closed_share:.0%} of closes are recalls",
        "",
        "The paper's threshold flags a high-volume day on about",
        f"{flagged_share:.0%} of a stock's days, which is not a rare event: a",
        "position held a fortnight meets one almost surely, and the expected life",
        f"of a trade is {hold:.0f} calendar days under recalls against {off_hold:.0f}",
        f"without. So the rule makes this a short-horizon strategy -- {closed:,} of",
        f"{trade_count:,} recall-run trades ({closed_share:.0%}), 64-79% across the",
        "three readings, end on a recall.",
        "",
        "That matters for how re-entry is treated. A recall close is not only an",
        "exit: an immediate re-entry is a close-and-reopen that resets both legs to",
        "equal value, a rebalancing, and in **our** engine the fully-invested row",
        "values the book of open positions and divides the day's change by it, so a",
        "re-based book keeps earning on a fresh position while the closed position's",
        "accumulated profit or loss leaves the series. That property of our measure,",
        "not any claim about the paper's code, is why the fully-invested row below",
        "moves differently from the committed row. The paper's \"decline slightly\"",
        "also implies far fewer recalls than this threshold generates in our data,",
        "and we cannot verify what their implementation did, so the recall",
        "frequency is a caveat on the test, not a finding about the paper.",
        "",
        "## 1. The paper's text, quoted from the PDF",
        "",
        quote,
        "",
        "Table 9 Panel B (p. 825), verbatim:",
        "",
        panel_block,
        "",
        "The paper's note fixes the reading: \"Panel B reports the summary",
        "statistics for the rule that waits one day before opening and closing the",
        "position\", 474 monthly observations, July 1963 to December 2002,",
        "Newey-West standard errors with six lags, absolute kurtosis. Both return",
        "rows therefore carry a comparable cell in Table 1 Panel B:",
        f"fully invested {fmt(panel_b1['top5']['mean'], True)} to",
        f"{_bp_list(panel_b1, panel_b)} bp of decline, and committed capital",
        (f"{fmt(panel_b1['top5']['committed_mean'], True)} / "
        f"{fmt(panel_b1['top20']['committed_mean'], True)} / "
        f"{fmt(panel_b1['101-120']['committed_mean'], True)} / "
        f"{fmt(panel_b1['all']['committed_mean'], True)} against Panel B's "
        f"{fmt(panel_b['top5']['committed_mean'], True)} / "
        f"{fmt(panel_b['top20']['committed_mean'], True)} / "
        f"{fmt(panel_b['101-120']['committed_mean'], True)} / "
        f"{fmt(panel_b['all']['committed_mean'], True)}, i.e. about "
        f"{_bp_list_row(panel_b1, panel_b, 'committed_mean')} bp of decline."),
        "So the paper's own number is 4-13 bp on fully invested and about 16-21 bp",
        "on committed capital: part (b) is tested against both.",
        "",
        "## 2. Method",
        "",
        "| step | what this run does | where |",
        "|---|---|---|",
        "| pairs | the shipped cohorts' formed pairs, read from the cache | pairs.parquet |",
        "| prices | processed daily returns, 6 trading months, continued normalization | project.data |",
        "| volume | dlyvol * dlycumfacshr, read per year with a filter | raw daily_stocks |",
        "| high-volume day | volume > mean + 1 sd over the cohort's 18 months | project.recalls |",
        "| recall | an open position whose SHORT leg is flagged closes the pair | project.models |",
        "| timing | flag on day t, close at the close of day t+1 | project.models |",
        "| control | the same path with recall=None | section 3 |",
        "",
        "### Ambiguities and the reading chosen",
        "",
        "1. **Re-entry (primary, set at review of the first version of this",
        "   report).** A recalled short is a returned borrow, so the position ends;",
        "   the pair may only be re-entered after the spread has come back inside",
        "   two sigma and a *new* divergence fires. The first version let a recalled",
        "   pair re-open the next day on the divergence that was already open, which",
        "   is a rebalance rather than a recall; that reading is now reported as an",
        "   alternative, together with no re-entry at all.",
        "2. **Which 18 months.** The 12 formation plus the 6 trading months, as the",
        "   text says (the 12-month-only variant is in the CSV and section 4).",
        "3. **Timing.** The table's wait-one-day rule applies to recalls too.",
        "4. **Which days enter the average.** Every recorded volume, zeros included;",
        "   a missing volume never flags; population sd (ddof=0).",
        "5. **Splits.** Day volume and the 18-month average are both adjusted.",
        "6. **Sample end.** The last six cohorts' window is cut by December 2002.",
        "",
        "## 3. Control run: with the effect off, the shipped numbers return exactly",
        "",
        f"* {control['identical']} of {control['n']} cohorts reproduce their cached",
        "  w1_trades.parquet row for row with recall=None.",
        f"* Worst monthly difference {control['worst']:.2e} over",
        (f"  {control['n'] * len(PORTFOLIOS) * 2} portfolio-months, "
        f"{control['missing']} unmatched."),
        "",
        "The control is the shipped series rather than a re-implementation of it,",
        "so every difference below is the recall effect.",
        "",
    ]

    lines += [
        "## 4. Our Table 9 Panel B next to the paper's, under all three readings",
        "",
        "Cells are ours / paper; a check mark is within 10%, a tilde within 25%,",
        "a cross further, shown but not counted (this claim is unscored).",
        "",
        blocks[0],
        "",
        tally_line(marks[RUN_REARM]),
        "",
        blocks[1],
        "",
        tally_line(marks[RUN_IMMEDIATE]),
        "",
        blocks[2],
        "",
        tally_line(marks[RUN_LOCK]),
        "",
        window_block,
        "",
        tally_line(window_got),
        "",
        "## 5. The effect: the change against our own baseline, both return rows",
        "",
        "Each cell is our change / the paper's change, in bp of the monthly, for",
        "the reading in the row and the return row named in the first column. A",
        "check mark means our change has the paper's sign and is within a factor of",
        "two of its size; a cross means it does not.",
        "",
        "| reading | return row | top5 | top20 | 101-120 | all |",
        "|---|---|---|---|---|---|",
    ]
    effect_marks: list[str] = []
    for run, label in readings:
        for row, row_label in rows:
            cells = []
            for pname in PORTFOLIOS:
                ours_bp, paper_bp = changes[(run, row)][pname]
                ok = same_sign_and_order(ours_bp, paper_bp)
                effect_marks.append("✓" if ok else "✗")
                cells.append(f"{ours_bp:+.1f} / {paper_bp:+.1f} " + ("✓" if ok else "✗"))
            lines.append(f"| {label} | {row_label} | " + " | ".join(cells) + " |")
    lines += ["", (f"Cells agreeing in sign and order of magnitude: "
                  f"{effect_marks.count('✓')} of {len(effect_marks)} (✓ = 1; a tally,"),
              "not a score). The paper's own changes are 4-13 bp on fully invested",
              "and about 16-21 bp on committed capital.",
              "",
              (f"On the primary reading the fully-invested change runs {low:+.1f} to "
              f"{high:+.1f} bp"),
              f"and {gains} of the four portfolios move the way the paper's do; the",
              (f"committed-capital change runs "
              f"{min(d for d, _ in changes[(RUN_REARM, 'committed_mean')].values()):+.1f} to "
              f"{max(d for d, _ in changes[(RUN_REARM, 'committed_mean')].values()):+.1f} bp"),
              "against the paper's about 16-21 bp. Per round trip the realised",
              f"payoff goes from {payoff_off / off_trades:.4f} to "
              f"{payoff / trade_count:.4f} dollars on the primary reading, "
              + ("lower, the paper's direction at the trade level."
                 if payoff / trade_count < payoff_off / off_trades else
                 "higher, so the trade-level direction does not match either."),
              "",
              "## 6. Recall activity, and the Nasdaq gap",
              "",
              "| era | trades closed by a recall | trades | share |",
              "|---|---|---|---|",
              (f"| before 1983, 18-month window | {pre_hit:,} | {pre_all:,} | "
              f"{pre_hit / max(pre_all, 1):.1%} |"),
              (f"| from 1983, 18-month window | {post_hit:,} | {post_all:,} | "
              f"{post_hit / max(post_all, 1):.1%} |"),
              (f"| before 1983, 12-month window | {win_pre:,} | {win_pre_all:,} | "
              f"{win_pre / max(win_pre_all, 1):.1%} |"),
              (f"| from 1983, 12-month window | {win_post:,} | {win_post_all:,} | "
              f"{win_post / max(win_post_all, 1):.1%} |"),
              "",
              "Nasdaq has no volume before November 1982 (dlyvol is null on every",
              "Nasdaq row), so a pre-1983 Nasdaq short can never be a high-volume day",
              "and its pair is never recalled; NYSE and AMEX recalls do fire then,",
              "which is why the pre-1983 share is smaller but not zero. Across the",
              f"cohorts {blind:,} of {legs:,} legs ({blind / max(legs, 1):.1%}) have no",
              f"recorded volume at all and {short_blind:,} of {trade_count:,} recall-run",
              f"trades ({short_blind / max(trade_count, 1):.1%}) are short such a stock.",
              "",
              ]

    primary_fi = changes[(RUN_REARM, "mean")]
    primary_cc = changes[(RUN_REARM, "committed_mean")]
    fi_ok = sum(1 for d, p in primary_fi.values() if same_sign_and_order(d, p))
    cc_ok = sum(1 for d, p in primary_cc.values() if same_sign_and_order(d, p))
    part_b_fi = ("replicated" if fi_ok >= 3 else
                 "replicated in part" if fi_ok == 2 else "not replicated")
    part_b_cc = ("replicated" if cc_ok >= 3 else
                 "replicated in part" if cc_ok == 2 else "not replicated")
    per_reading = []
    for run, label in readings:
        fi = sum(1 for d, q in changes[(run, "mean")].values() if same_sign_and_order(d, q))
        cc = sum(1 for d, q in changes[(run, "committed_mean")].values()
                 if same_sign_and_order(d, q))
        per_reading.append(f"{label}: fully invested {fi}/4, committed {cc}/4")
    per_reading_line = "; ".join(per_reading)
    key_line = "; ".join(
        f"{label}: {key_marks[run].count('✓')}/{len(key_marks[run])} within 10%, "
        f"{sum(m in ('✓', '~') for m in key_marks[run])}/{len(key_marks[run])} within 25%"
        for run, label in readings)
    t_line = ", ".join(f"{label.split(':')[0]} {t_stats[run]:.2f}" for run, label in readings)
    lines += [
        "## 7. Verdict, part by part",
        "",
        "### (a) \"profits remain large and positive\", with significant t-statistics",
        "",
        ("**Replicated.** " if part_a else "**Not replicated.** ")
        + "On every one of the three readings the four portfolios keep a positive",
        "mean monthly return and a six-lag Newey-West t-statistic above 2. The",
        f"lowest t per reading: {t_line} (the paper's lowest is 5.39).",
        "Levels on the primary reading: "
        + ", ".join(f"{p} {fmt(levels[RUN_REARM][p], True)}" for p in PORTFOLIOS)
        + " against the paper's "
        + " / ".join(fmt(panel_b[p]["mean"], True) for p in PORTFOLIOS) + ".",
        "",
        "### (b) the size of the decline against Table 1 Panel B",
        "",
        f"* **Fully invested: {part_b_fi}.** Our change is {low:+.1f} to {high:+.1f} bp",
        f"  on the primary reading ({fi_ok} of 4 portfolios in the paper's sign and",
        "  order of magnitude) against the paper's 4-13 bp.",
        (f"* **Committed capital: {part_b_cc}.** Our change is "
        f"{min(d for d, _ in primary_cc.values()):+.1f} to "
        f"{max(d for d, _ in primary_cc.values()):+.1f} bp ({cc_ok} of 4) against the"),
        "  paper's about 16-21 bp.",
        "",
        "Portfolios whose change has both the paper's sign and its order of",
        f"magnitude: {per_reading_line}.",
        "",
        "The reason the two rows disagree is in section 0 and is a property of our",
        "fully-invested measure, not evidence about the paper's code: it values the",
        "open book, so a re-based (re-opened) position earns on a fresh stake while",
        "the closed position's accumulated P&L leaves the series. The committed row",
        "also loses that accumulated P&L, which is why it is the stricter of the two,",
        "but it divides by the selected pairs rather than by the open book, so a",
        "re-opened pair cannot inflate it.",
        "",
        "### Key cells, all three readings",
        "",
        key_line + ".",
        "",
        "The cells that miss are the distribution's tail rows -- skewness, kurtosis",
        "and the two extremes -- which our Tables 1 and 3 also miss, for the known",
        "reason of our universe's era split and return tails.",
        "",
        "## 8. Limitations",
        "",
        "* Share volume is the paper's proxy for divergence of opinion, not",
        "  D'Avolio's data on actual recalls or loan fees.",
        "* The recall frequency this threshold generates (section 0) is far above",
        "  what the paper's \"decline slightly\" implies, and we cannot check their",
        "  implementation.",
        "* The pre-1983 subsample cannot fire Nasdaq recalls.",
        "* Our universe filters, the all-pair portfolio's size and the short weight",
        "  are our reading of the paper, identical in both columns of section 5.",
        "",
        "## 9. Reproduce",
        "",
        "```",
        command,
        "```",
        "",
        "Outputs: this file, `table9b_results.csv` beside it, and the per-cohort",
        f"cache under `--out-root`. Runtime {runtime_text} s of cohort building at",
        f"{workers} workers; `table` alone regenerates this report from a finished",
        "cache without rebuilding.",
        "",
    ]
    # a threshold other than the paper's is a sensitivity run: its report stays in its out-root
    path = (REPORT_DIR if cfg.sd_multiple == 1.0 else Path(cfg.out_root)) / "TABLE9B.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _bp_list_row(panel1: dict, panel9: dict, row: str) -> str:
    return ", ".join(f"{(panel1[p][row] - panel9[p][row]) * 1e4:.1f}" for p in PORTFOLIOS)


def reading_metrics(
    root: str,
    cohorts: list[tuple[int, int]],
    cfg: Config,
    paper: dict,
    shipped: pd.DataFrame | None,
) -> dict:
    """Score one finished reading run against Table 9 Panel B and Table 1 Panel B.

    The 44 cells are the eleven statistics of the table times the four
    portfolios, marked with this script's ``mark`` -- the replication check's
    ``_mark`` rule: a check mark within 10% of the paper's cell, a tilde within
    25%, score = check marks + half the tildes. ``declines`` gives the change
    against our own Table 1 Panel B in bp, beside the paper's own change.
    """
    run_cfg = replace(cfg, out_root=str(root))
    end_ts = pd.Timestamp(month_end(*cfg.end))
    frame = load_run_frame(run_cfg, cohorts)
    ours = panel_stats(frame[frame["run"] == RUN_REARM], end_ts)
    summaries = load_summaries(run_cfg, cohorts)
    marks: list[str] = []
    for key, _ in STAT_ROWS:
        for pname in PORTFOLIOS:
            marks.append(mark(float(ours.loc[key, pname]),
                              paper["table9_panel_b"][pname][key]))
    hits = sum(s["trades"][RUN_REARM].get("n_recalled", 0) for s in summaries)
    total = sum(s["trades"][RUN_REARM]["trades"] for s in summaries)
    return {
        "reading": summaries[0].get("reading", "?"),
        "root": str(root),
        "cohorts": len(cohorts),
        "table": ours,
        "marks": marks,
        "score": marks.count("✓") + 0.5 * marks.count("~"),
        "counts": (marks.count("✓"), marks.count("~"), marks.count("✗")),
        "declines": declines(shipped, ours, paper, "mean") if shipped is not None else {},
        "committed": (declines(shipped, ours, paper, "committed_mean")
                      if shipped is not None else {}),
        "recall_share": hits / total if total else float("nan"),
        "trades": total,
        "recalled": hits,
    }


def write_readings_report(metrics: list[dict], paper: dict, path: Path) -> Path:
    """Write the reading comparison page (TABLE9B_READINGS.md) from finished runs."""
    paper_bp = {p: (paper["table9_panel_b"][p]["mean"]
                    - paper["table1_panel_b"][p]["mean"]) * 1e4 for p in PORTFOLIOS}
    lines = [
        "# Table 9 Panel B: the recall readings of REVIEW_NOTES section 74",
        "",
        "Every reading below is a finished 474-cohort run of",
        "`scripts/claims/table9b_recalls.py run --reading <id>`; the run directory",
        "is named in the last column. The cells are the paper's own statistics",
        "marked with the replication check's rule (`_mark`): a check mark within",
        "10% of the printed cell, a tilde within 25%, score = check marks + half",
        "the tildes over the table's 44 cells. The shipped reading (R0) is the",
        "control and must reproduce the shipped 10 / 16 / 18 = 18.0.",
        "",
        "| id | reading | ✓ | ~ | ✗ | score of 44 | recall share | run |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for m in metrics:
        lines.append(
            f"| {m['reading']} | {READING_LABELS.get(m['reading'], '')} | "
            f"{m['counts'][0]} | {m['counts'][1]} | {m['counts'][2]} | "
            f"{m['score']:.1f} | {m['recall_share']:.1%} | `{m['root']}` |")
    lines += [
        "",
        "## The change against our own Table 1 Panel B (fully invested, bp)",
        "",
        "Each row is a reading minus our own Table 1 Panel B for the same four",
        "portfolios; the paper row is its Table 9 Panel B minus its Table 1 Panel B:",
        "",
        "| id | " + " | ".join(PORTFOLIOS) + " |",
        "|---|" + "---|" * len(PORTFOLIOS),
        "| paper | " + " | ".join(f"{paper_bp[p]:+.1f}" for p in PORTFOLIOS) + " |",
    ]
    for m in metrics:
        if not m["declines"]:
            continue
        cells = " | ".join(f"{-m['declines'][p][0]:+.1f}" for p in PORTFOLIOS)
        lines.append(f"| {m['reading']} | {cells} |")
    lines += [
        "",
        "Both rows are reading minus baseline, in bp, so a negative number is",
        "a decline once recalls are on -- the sign the paper reports.",
        "",
        "## Committed capital (bp), for reference",
        "",
        "| id | " + " | ".join(PORTFOLIOS) + " |",
        "|---|" + "---|" * len(PORTFOLIOS),
        "| paper | " + " | ".join(f"{m_bp:+.1f}" for m_bp in
                                  ((paper["table9_panel_b"][p]["committed_mean"]
                                    - paper["table1_panel_b"][p]["committed_mean"]) * 1e4
                                    for p in PORTFOLIOS)) + " |",
    ]
    for m in metrics:
        if not m["committed"]:
            continue
        cells = " | ".join(f"{-m['committed'][p][0]:+.1f}" for p in PORTFOLIOS)
        lines.append(f"| {m['reading']} | {cells} |")
    lines += ["", ("Reproduce with `python scripts/claims/table9b_recalls.py readings"
                " --roots <root,R0>,<root,R1>,...` and `run --reading <id>`."), ""]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def readings_command(args) -> int:
    """Rebuild the reading page from finished per-reading out-roots."""
    cfg = config_from_args(args)
    stop = parse_month(args.stop) if args.stop else cfg.end
    cohorts = cohort_months(parse_month(args.start), stop)
    paper = json.loads(PAPER_TARGETS_FILE.read_text())
    missing = [(root, y, m) for root in args.roots for y, m in cohorts
               if not (Path(root) / "cohorts" / f"{y:04d}-{m:02d}" / "summary.json").exists()]
    if missing:
        raise SystemExit(f"{len(missing)} cohorts missing (first: {missing[0]})")
    shipped = panel_stats(load_shipped_frame(cfg, cohorts), pd.Timestamp(month_end(*cfg.end)))
    metrics = [reading_metrics(root, cohorts, cfg, paper, shipped) for root in args.roots]
    path = write_readings_report(metrics, paper, Path(args.report))
    for m in metrics:
        print(f"{m['reading']:3s} score {m['score']:5.1f} of 44  "
              f"({m['counts'][0]} / {m['counts'][1]} / {m['counts'][2]})  "
              f"recall share {m['recall_share']:.1%}  {m['root']}")
    print(f"wrote {path}")
    return 0


def handcheck(cfg: Config, year: int, month: int, rank: int | None = None) -> str:
    """Print one recall close with the volume reading that caused it."""
    pairs = pd.read_parquet(cohort_cache_dir(cfg, year, month) / "pairs.parquet")
    permnos = sorted(set(pairs["permno_1"]) | set(pairs["permno_2"]))
    form_start, form_end, trade_start, trade_end = cohort_class(year, month, cfg.end)
    levels = formation_levels(permnos, form_start, form_end)
    days, rets, term = trading_inputs(permnos, trade_start, trade_end)
    volume = VolumeSource(cfg.raw_dir).window(permnos, form_start, trade_end)
    flags = recall_flags(volume, permnos, days)
    off = simulate_cohort(pairs, rets, term, wait=WAIT, start_levels=levels)
    on = simulate_cohort(pairs, rets, term, wait=WAIT, start_levels=levels, recall=flags)

    recalled = on.trades[on.trades["reason"] == "recalled"]
    if recalled.empty:
        return f"{year}-{month:02d}: no recall closed a trade"
    row = recalled.iloc[0] if rank is None else recalled[recalled["rank"] == rank].iloc[0]
    same = off.trades[(off.trades["rank"] == row["rank"])
                      & (off.trades["open_day"] == row["open_day"])]
    wide = volume_wide(volume, permnos)
    thresholds = volume_thresholds(wide)
    short = int(row["short_permno"])
    close_day = int(row["close_day"])
    trigger = close_day - 1
    series = wide[short]
    window = series.loc[series.index <= pd.Timestamp(trade_end)]
    out = [
        (f"cohort {year}-{month:02d}, pair rank {int(row['rank'])}: "
        f"long {int(row['long_permno'])}, short {short} (the short leg is the recall leg)"),
        (f"  without recalls: open {row['open_date'].date()}, "
        f"close {same['close_date'].iloc[0].date() if len(same) else 'n/a'} "
        f"({same['reason'].iloc[0] if len(same) else 'n/a'}), "
        f"payoff {(same['payoff'].iloc[0] if len(same) else float('nan')):+.4f}"),
        (f"  with recalls:    open {row['open_date'].date()}, close {row['close_date'].date()} "
        f"(recalled), payoff {row['payoff']:+.4f}"),
        (f"  volume window {form_start} .. {trade_end}: {int(window.notna().sum())} recorded days, "
        f"mean {series.mean():,.0f}, mean+1sd = {thresholds[short]:,.0f}"),
        (f"  trigger day {days[trigger].date()}: adjusted volume "
        f"{series.loc[days[trigger]]:,.0f} "
        f"({'above' if flags.loc[days[trigger], short] else 'below'} the threshold), "
        f"z = {(series.loc[days[trigger]] - series.mean()) / series.std(ddof=0):.2f}"),
        (f"  the close lands on {days[close_day].date()}, the day after the flag, "
        "which is the table's wait-one-day timing"),
    ]
    before = series.loc[window.index[-6:]] if len(window) else series
    out.append("  last six recorded volumes of the short leg in the window: "
               + ", ".join(f"{ts.date()}={v:,.0f}" for ts, v in before.items()[-6:]))
    return "\n".join(out)


# --------------------------------------------------------------------------- #
# command line
# --------------------------------------------------------------------------- #
def build_tables(cfg: Config, cohorts: list[tuple[int, int]]) -> dict[str, pd.DataFrame]:
    end_ts = pd.Timestamp(month_end(*cfg.end))
    frames = load_run_frame(cfg, cohorts)
    tables = {run: panel_stats(frames[frames["run"] == run], end_ts)
              for run in RUNS if bool((frames["run"] == run).any())}
    tables[SHIPPED] = panel_stats(load_shipped_frame(cfg, cohorts), end_ts)
    return tables


def build_meta_path(cfg: Config) -> Path:
    return Path(cfg.out_root) / "build_meta.json"


def record_build_meta(cfg: Config, runtime: float, workers: int) -> None:
    """Remember the cohort build's wall time so a later `table` run can report it."""
    build_meta_path(cfg).parent.mkdir(parents=True, exist_ok=True)
    build_meta_path(cfg).write_text(
        json.dumps({"runtime_seconds": float(runtime), "workers": int(workers)}) + "\n"
    )


def read_build_meta(cfg: Config, runtime: float, workers: int) -> tuple[float, int]:
    """The run's own timing, or the last build's if this is a `table`-only run."""
    if np.isfinite(runtime):
        return runtime, workers
    path = build_meta_path(cfg)
    if not path.exists():
        return float("nan"), workers
    meta = json.loads(path.read_text())
    return float(meta.get("runtime_seconds", float("nan"))), int(meta.get("workers", workers))


def write_outputs(
    cfg: Config, cohorts: list[tuple[int, int]], runtime: float, workers: int
) -> None:
    runtime, workers = read_build_meta(cfg, runtime, workers)
    tables = build_tables(cfg, cohorts)
    summaries = load_summaries(cfg, cohorts)
    paper = json.loads(PAPER_TARGETS_FILE.read_text())
    # only the shipped reading writes the shipped page; every other reading is
    # a sensitivity whose tables and page stay in its own out-root
    scored = cfg.sd_multiple == 1.0 and cfg.reading == READING_CONTROL
    report_dir = REPORT_DIR if scored else Path(cfg.out_root)
    csv_path = write_csv(tables, report_dir / "table9b_results.csv")
    if scored:
        report_path = write_report(cfg, cohorts, tables, summaries, paper, runtime, workers)
    else:
        metrics = [reading_metrics(str(cfg.out_root), cohorts, cfg, paper, tables[SHIPPED])]
        report_path = write_readings_report(metrics, paper, report_dir / "READING.md")
    for run, frame in tables.items():
        print(f"{run:9s} " + " ".join(f"{p}={100 * float(frame.loc['mean', p]):.3f}%"
                                      for p in PORTFOLIOS))
    print(f"wrote {csv_path}\nwrote {report_path}")


def config_from_args(args) -> Config:
    cache_root = Path(args.cache_root) if args.cache_root else (
        ROOT / "data" / "processed" / "replication" / PRIMARY_UNIVERSE
    )
    out_root = Path(args.out_root) if args.out_root else (
        ROOT / ".private" / "table9b-recalls"
    )
    return Config(
        cache_root=str(cache_root.resolve()),
        out_root=str(out_root.resolve()),
        end=parse_month(args.end),
        raw_dir=args.raw_dir or "",
        force=args.force,
        sd_multiple=float(args.sd_multiple),
        reading=args.reading,
    )


def add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--cache-root", default=None,
                        help="directory holding the shipped cohort cache (.../vol_common; "
                             "default data/processed/replication/vol_common)")
    parser.add_argument("--out-root", default=None,
                        help="where this run writes its per-cohort cache "
                             "(default .private/table9b-recalls)")
    parser.add_argument("--end", default="2002-12",
                        help="sample end YYYY-MM: caps the last cohorts' trading window "
                             "(the paper's sample ends 2002-12)")
    parser.add_argument("--stop", default=None,
                        help="last cohort to build (default: the sample end); --end still "
                             "caps the trading window, so a short smoke run keeps it unchanged")
    parser.add_argument("--raw-dir", default=None,
                        help="raw daily_stocks directory (default data/raw/wrds_api/daily_stocks)")
    parser.add_argument("--force", action="store_true", help="rebuild cached cohorts")
    parser.add_argument("--sd-multiple", type=float, default=1.0,
                        help="high-volume threshold: mean + this many standard deviations "
                             "(the paper's rule is 1.0; other values are a sensitivity whose "
                             "report and CSV are written under --out-root)")
    parser.add_argument("--reading", default=READING_CONTROL, choices=READINGS,
                        help="the recall reading of REVIEW_NOTES section 74 (default R0, the "
                             "shipped one; any other reading moves the primary run only and "
                             "writes its tables under --out-root)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    run_parser = sub.add_parser("run", help="build every cohort and write the report")
    add_common(run_parser)
    run_parser.add_argument("--workers", type=int, default=8, help="cohort subprocesses")
    run_parser.add_argument("--start", default="1963-07", help="first cohort month YYYY-MM")

    table_parser = sub.add_parser("table", help="rebuild the tables from a finished cohort cache")
    add_common(table_parser)
    table_parser.add_argument("--start", default="1963-07")
    table_parser.add_argument("--workers", type=int, default=8)

    readings_parser = sub.add_parser(
        "readings", help="score several finished reading runs and write the page")
    add_common(readings_parser)
    readings_parser.add_argument("--roots", required=True,
                                 help="comma-separated finished out-root dirs, one reading each")
    readings_parser.add_argument("--report", required=True, help="the markdown page to write")
    readings_parser.add_argument("--start", default="1963-07", help="first cohort month")

    check_parser = sub.add_parser("handcheck", help="print one recall close with its volume")
    add_common(check_parser)
    check_parser.add_argument("cohort", help="cohort month YYYY-MM")
    check_parser.add_argument("--rank", type=int, default=None)

    shard_parser = sub.add_parser("shard", help="internal: build one shard file's cohorts")
    shard_parser.add_argument("path")

    args = parser.parse_args(argv)
    if args.command == "shard":
        return build_shard(Path(args.path))

    if args.command == "readings":
        args.roots = [r.strip() for r in args.roots.split(",") if r.strip()]
        return readings_command(args)

    cfg = config_from_args(args)
    if args.command == "handcheck":
        year, month = parse_month(args.cohort)
        print(handcheck(cfg, year, month, args.rank))
        return 0

    stop = parse_month(args.stop) if args.stop else cfg.end
    cohorts = cohort_months(parse_month(args.start), stop)
    missing = [c for c in cohorts if not cohort_complete(cfg, c[0], c[1])]
    if args.command == "table":
        if missing:
            sample = ", ".join(f"{y}-{m:02d}" for y, m in missing[:5])
            raise SystemExit(f"{len(missing)} cohorts missing from {cfg.out_root} (e.g. {sample})")
        write_outputs(cfg, cohorts, float("nan"), args.workers)
        return 0

    jobs = [c for c in cohorts if cfg.force or not cohort_complete(cfg, c[0], c[1])]
    print(f"{len(cohorts)} cohorts, {len(jobs)} to build, workers={args.workers}", flush=True)
    started = time.time()
    run_jobs(cfg, jobs, args.workers)
    runtime = time.time() - started
    record_build_meta(cfg, runtime, args.workers)
    write_outputs(cfg, cohorts, runtime, args.workers)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
