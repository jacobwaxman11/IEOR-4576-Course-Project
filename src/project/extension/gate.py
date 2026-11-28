"""The factor gate: FF5 and one-month industry momentum for any monthly return series.

``report/proposal_trading_simulation.md`` section 4 ("Extend the gate") asks whether the
pairs portfolios' alpha survives a richer factor model: Fama and French's (2015) five
factors and Chen, Da and Zhao's (2019) one-month industry momentum. This module builds that
gate as a library and a CLI. Every monthly series in the shared schema
(``wait, portfolio, capital, month_end, monthly_return`` plus optional key columns such as
``method`` and ``scenario``) goes through the same regressions, so an extension's returns
can be compared with the replication's on the same footing.

The estimator is the replication's own: :func:`project.factors.factor_regression` and
:func:`project.factors.factor_tstats` (Newey-West; the lag count is
``extension.newey_west_lags``). This module never reimplements it.

Factor sets (``extension.gate.factor_sets``)
--------------------------------------------
``replication_current``
    The same Table 4 construction on today's archives: market, SMB, HML and momentum from
    :func:`project.factors.load_factors` (202608) with the losers-only reversal from
    :func:`project.factors.load_losers_only` (202608). The frame reaches back to 1927 and
    runs through 2026-08, so it covers the whole 1963-07..2026-08 extension sample. Listed
    first.
``replication``
    The replication's scored factors, exactly as ``scripts/03_replicate.py`` builds them for
    Table 4: French's 2005-vintage market, SMB, HML and momentum, with the losers-only
    reversal series that the scored Table 4 regresses in place of ST_Rev (the driver's
    defaults are ``--factor-vintage 2005`` and ``--reversal-factor losers_only``). This is
    the calibration: its intercepts and t-statistics equal the shipped ``table4.csv``. Its
    archive ends in 2005, so on a longer series its rows are marked ``coverage = partial``.
``ff5``
    Mkt-RF, SMB, HML, RMW and CMA from French's 2x3 five-factor file, plus momentum and
    ST_Rev from :func:`project.factors.load_factors` (today's vintage).
``ff5_ind``
    ``ff5`` plus one-month industry momentum: each month sort French's 49 value-weighted
    industries on the previous month's return, go long the top ``tail_share`` and short the
    bottom ``tail_share`` with equal weights, among industries valid in both months.

The FF5 and industry archives are French's 202609 CRSP build; the factor archives that
supply momentum and ST_Rev are the 202608 build, and the 2005 replication set reads the
2005 archives. Every output row records the archive vintages it was built from and a
``coverage`` flag: ``full`` when the factor set spans the series, else
``partial: factors end YYYY-MM``. A partial set never emits a row that starts after its
last month.

Outputs (``results/extension/gate``) are ``<label>_gate.csv`` with one row per factor set and
sample (full sample, subperiods, non-overlapping blocks), ``<label>_gate.md`` with the same
results in readable tables, and ``<label>_rolling_alpha.png`` with the rolling 60-month alpha.
"""

from __future__ import annotations

import argparse
import itertools
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from project.extension import ext_config, results_dir
from project.factors import (
    FRENCH_DIR,
    VINTAGE_2005_DIR,
    _french_text,
    _monthly_block,
    factor_regression,
    factor_tstats,
    load_factors,
    load_losers_only,
)
from project.paths import ROOT

#: French's 2x3 five-factor archive and the 49-industry archive (monthly files).
FF5_FILE = "F-F_Research_Data_5_Factors_2x3_CSV.zip"
INDUSTRY_FILE = "49_Industry_Portfolios_CSV.zip"
#: The replication's monthly series, written by ``make benchmark``.
DEFAULT_SERIES = ROOT / "results" / "replication" / "tables" / "monthly_returns.parquet"
#: The shared schema's portfolios and optional key columns.
PORTFOLIOS = ("top5", "top20", "101-120", "all")
KEY_COLUMNS = ("method", "scenario")
#: French marks missing returns with these values in both archives.
MISSING_VALUES = (-99.99, -999.0)
#: FF5 columns and the names the config uses.
FF5_RENAME = {"Mkt-RF": "mkt_rf", "SMB": "smb", "HML": "hml", "RMW": "rmw",
              "CMA": "cma", "RF": "rf"}
#: ``load_factors`` columns and the names the config uses.
LOAD_FACTOR_RENAME = {"market": "mkt_rf", "momentum": "mom", "reversal": "st_rev"}
_VINTAGE_RE = re.compile(r"(\d{6})\s+CRSP database")


def _read_monthly(path: Path, title: str | None = None) -> pd.DataFrame:
    """One monthly block of a French CSV in decimals, with ``-99.99`` / ``-999`` as NaN.

    The parsing is the replication's own (:func:`project.factors._monthly_block`), so the
    gate reads French's files exactly as ``project.factors`` does; only the missing-value
    marker, which the five-factor and industry files carry and the factor files do not, is
    handled here.
    """
    block = _monthly_block(_french_text(Path(path)), title)
    block.columns = [str(column).strip() for column in block.columns]
    return block.replace({value / 100.0: np.nan for value in MISSING_VALUES})


def archive_vintage(path: str | Path) -> str | None:
    """The ``YYYYMM`` CRSP build French's archive says it was created from."""
    first_line = _french_text(Path(path)).splitlines()[0]
    match = _VINTAGE_RE.search(first_line)
    return match.group(1) if match else None


def load_ff5(french_dir: str | Path | None = None) -> pd.DataFrame:
    """French's monthly FF5 2x3 factors, indexed by month end, in decimals.

    Columns are ``mkt_rf``, ``smb``, ``hml``, ``rmw``, ``cma`` and ``rf``. ``french_dir``
    defaults to ``ROOT/data/raw/french``; point it at a directory with the same archives
    until the FF5 files are committed there.
    """
    directory = Path(french_dir) if french_dir is not None else FRENCH_DIR
    block = _read_monthly(directory / FF5_FILE)
    missing = sorted(set(FF5_RENAME) - set(block.columns))
    if missing:
        raise ValueError(f"{directory / FF5_FILE} lacks columns {missing}")
    return block[list(FF5_RENAME)].rename(columns=FF5_RENAME)


def load_industries(french_dir: str | Path | None = None) -> pd.DataFrame:
    """French's 49 value-weighted industry portfolios, monthly, in decimals.

    The first monthly block of ``49_Industry_Portfolios_CSV.zip`` is the value-weighted one;
    its ``-99.99`` / ``-999`` markers become NaN. ``french_dir`` is as in :func:`load_ff5`.
    """
    directory = Path(french_dir) if french_dir is not None else FRENCH_DIR
    return _read_monthly(directory / INDUSTRY_FILE,
                         "Average Value Weighted Returns -- Monthly")


def _scored_factors(vintage: str) -> pd.DataFrame:
    """Table 4's construction on one factor vintage: market/SMB/HML/MOM plus losers-only."""
    base = load_factors(vintage=vintage)
    reversal = load_losers_only(vintage=vintage)
    frame = base[["market", "smb", "hml", "momentum"]].rename(columns=LOAD_FACTOR_RENAME)
    frame["st_rev"] = reversal.reindex(frame.index)
    return frame.dropna()


def replication_factors() -> pd.DataFrame:
    """The replication's scored five-factor frame: exactly the one behind ``table4.csv``.

    ``scripts/03_replicate.py`` defaults to ``--factor-vintage 2005`` and
    ``--reversal-factor losers_only``, so its scored reversal factor is the losers-only
    series the paper's Table 8 arithmetic implies, not French's ST_Rev. The frame is
    ``project.factors.load_factors(vintage="2005")`` with that reversal column substituted;
    it reproduces the shipped Table 4 to machine precision.
    """
    return _scored_factors("2005")


def replication_current_factors() -> pd.DataFrame:
    """The same Table 4 construction on today's archives (202608), through 2026-08.

    This is the set extension series are compared on: it keeps the scored reversal choice
    (losers-only) but reads today's market/SMB/HML, momentum and reversal archives, so it
    is not truncated in 2005. The frame starts in 1927, before the replication series.
    """
    return _scored_factors("current")


def ff5_factors(french_dir: str | Path | None = None) -> pd.DataFrame:
    """The FF5 factor set: five factors from the FF5 archive, MOM and ST_Rev from factors.

    The FF5 archive is the 202609 CRSP build; ``load_factors`` is asked for today's vintage
    explicitly (202608), so the frame does not depend on a global ``set_vintage`` call.
    """
    ff5 = load_ff5(french_dir)
    base = load_factors(vintage="current")[["momentum", "reversal"]].rename(
        columns=LOAD_FACTOR_RENAME)
    frame = ff5[["mkt_rf", "smb", "hml", "rmw", "cma"]].join(base, how="inner")
    return frame.dropna()


def industry_momentum_frame(industries: pd.DataFrame, *, sort_lag_months: int = 1,
                            tail_share: float = 0.30) -> pd.DataFrame:
    """One-month industry momentum and its leg counts, month by month.

    For each month ``t`` the industries are sorted on their month ``t - sort_lag_months``
    return; the top and bottom ``round(tail_share * n)`` (at least one, at most ``n // 2``)
    are held equal-weighted long and short. An industry enters the sort only when its
    returns in both months are valid, so the long and short legs are disjoint and never use
    a missing return. The returned frame has ``ind_mom`` (long minus short), ``n_long``,
    ``n_short`` and ``n_valid``.
    """
    returns = industries.sort_index()
    prior = returns.shift(sort_lag_months)
    rows = []
    for month in returns.index:
        previous, current = prior.loc[month], returns.loc[month]
        valid = previous.notna() & current.notna()
        n_valid = int(valid.sum())
        if n_valid < 2:
            rows.append((month, np.nan, 0, 0, n_valid))
            continue
        count = min(n_valid // 2, max(1, int(np.floor(n_valid * tail_share + 0.5))))
        ranked = previous[valid].sort_values(kind="mergesort")
        short, long = ranked.index[:count], ranked.index[-count:]
        rows.append((month, float(current[long].mean() - current[short].mean()),
                     count, count, n_valid))
    return pd.DataFrame(rows, columns=["month_end", "ind_mom", "n_long", "n_short",
                                       "n_valid"]).set_index("month_end")


def industry_momentum(industries: pd.DataFrame, *, sort_lag_months: int = 1,
                      tail_share: float = 0.30) -> pd.Series:
    """The ``ind_mom`` series of :func:`industry_momentum_frame`."""
    frame = industry_momentum_frame(industries, sort_lag_months=sort_lag_months,
                                    tail_share=tail_share)
    return frame["ind_mom"].dropna().rename("ind_mom")


def factor_frame(factor_set: str, french_dir: str | Path | None = None) -> pd.DataFrame:
    """The regression frame of one configured factor set, columns in config order."""
    config = ext_config("gate")
    if factor_set not in config["factor_sets"]:
        raise KeyError(f"unknown factor set {factor_set!r}; known: "
                       f"{sorted(config['factor_sets'])}")
    names = list(config["factor_sets"][factor_set])
    if factor_set == "replication":
        frame = replication_factors()
    elif factor_set == "replication_current":
        frame = replication_current_factors()
    else:
        frame = ff5_factors(french_dir)
        if "ind_mom" in names:
            frame = frame.assign(ind_mom=industry_momentum(
                load_industries(french_dir), **config["industry_momentum"]))
    missing = [name for name in names if name not in frame.columns]
    if missing:
        raise ValueError(f"factor set {factor_set!r} lacks columns {missing}")
    return frame[names].dropna()


def _vintages(*paths: Path) -> str | None:
    """The distinct CRSP builds of a group of archives, e.g. ``200508/200509``."""
    found = sorted({vintage for vintage in (archive_vintage(path) for path in paths)
                    if vintage})
    return "/".join(found) if found else None


def factor_vintages(factor_set: str, french_dir: str | Path | None = None) -> dict:
    """The CRSP build of every archive the factor set reads, for the output rows."""
    directory = Path(french_dir) if french_dir is not None else FRENCH_DIR
    if factor_set == "replication":
        return {"ff5_vintage": None, "industry_vintage": None,
                "factor_vintage": _vintages(
                    VINTAGE_2005_DIR / "F-F_Research_Data_Factors.zip",
                    VINTAGE_2005_DIR / "F-F_Momentum_Factor.zip")}
    if factor_set == "replication_current":
        return {"ff5_vintage": None, "industry_vintage": None,
                "factor_vintage": _vintages(
                    FRENCH_DIR / "F-F_Research_Data_Factors_CSV.zip",
                    FRENCH_DIR / "F-F_Momentum_Factor_CSV.zip",
                    FRENCH_DIR / "F-F_ST_Reversal_Factor_CSV.zip")}
    names = ext_config("gate")["factor_sets"][factor_set]
    return {
        "ff5_vintage": archive_vintage(directory / FF5_FILE),
        "factor_vintage": _vintages(
            FRENCH_DIR / "F-F_Research_Data_Factors_CSV.zip",
            FRENCH_DIR / "F-F_Momentum_Factor_CSV.zip",
            FRENCH_DIR / "F-F_ST_Reversal_Factor_CSV.zip"),
        "industry_vintage": (archive_vintage(directory / INDUSTRY_FILE)
                             if "ind_mom" in names else None),
    }


def _month_end(value: str) -> pd.Timestamp:
    """The month end a ``YYYY-MM`` config value names."""
    return pd.Timestamp(f"{value}-01") + pd.offsets.MonthEnd(0)


def _segments(index: pd.DatetimeIndex, breaks: list[str]) -> list[tuple]:
    """Full-sample subperiods split at the first month of each break inside the sample."""
    start, end = index.min(), index.max()
    cuts = sorted({_month_end(break_) for break_ in breaks
                   if start < _month_end(break_) <= end})
    bounds = [start, *cuts, end + pd.offsets.MonthEnd(1)]
    segments = []
    for left, right in itertools.pairwise(bounds):
        segment_end = right - pd.offsets.MonthEnd(1)
        if left <= segment_end:
            segments.append((left, segment_end))
    return segments


def _blocks(index: pd.DatetimeIndex, months: int) -> list[tuple]:
    """Non-overlapping blocks of ``months`` consecutive sample months (last may be short)."""
    return [(index[offset], index[min(offset + months, len(index)) - 1])
            for offset in range(0, len(index), months)]


def _period_label(start: pd.Timestamp, end: pd.Timestamp) -> str:
    return f"{start:%Y-%m}..{end:%Y-%m}"


def _regression_row(series: pd.Series, factors: pd.DataFrame, start: pd.Timestamp,
                    end: pd.Timestamp, *, factor_set: str, sample: str, lags: int,
                    threshold: float, vintages: dict) -> dict:
    """One gate row: alpha, its NW t, each beta and t, R2, N and the pass flag."""
    part = series[(series.index >= start) & (series.index <= end)]
    data = pd.concat([part.rename("y"), factors], axis=1, join="inner").dropna()
    row = {"factor_set": factor_set, "sample": sample,
           "period": _period_label(start, end), "start": start, "end": end, "n": len(data),
           **vintages}
    if len(data) <= factors.shape[1] + 1:
        row.update({"alpha": np.nan, "alpha_t": np.nan, "r2": np.nan, "pass": False})
        for name in factors.columns:
            row[name] = np.nan
            row[f"t_{name}"] = np.nan
        return row
    coef = factor_regression(part, factors)
    tstats = factor_tstats(part, factors, lags=lags)
    row.update({"alpha": float(coef["intercept"]), "alpha_t": float(tstats["intercept"]),
                "r2": float(coef["r2"]), "pass": bool(tstats["intercept"] >= threshold)})
    for name in factors.columns:
        row[name] = float(coef[name])
        row[f"t_{name}"] = float(tstats[name])
    return row


def gate_series(series: pd.Series, factors: pd.DataFrame, *, factor_set: str, lags: int,
                config: dict, vintages: dict | None = None) -> pd.DataFrame:
    """Gate one monthly series: full sample, subperiods and non-overlapping blocks.

    ``config`` is ``ext_config("gate")``; ``lags`` is ``ext_config()["newey_west_lags"]``.
    The samples cover only the months the series and the factor set share; when the factor
    set ends first every row carries ``coverage = "partial: factors end YYYY-MM"`` and no
    subperiod or block starts after the factor set's last month.
    """
    vintages = {} if vintages is None else dict(vintages)
    clean = pd.Series(series).dropna().sort_index()
    if clean.empty:
        raise ValueError("the series has no observations")
    if clean.index.has_duplicates:
        raise ValueError("the series has duplicate month ends")
    joined = pd.concat([clean.rename("y"), factors], axis=1, join="inner").dropna()
    if joined.empty:
        raise ValueError(f"factor set {factor_set!r} does not overlap the series")
    # The samples cover the months both the series and this factor set have, so a set with a
    # shorter archive (the replication's 2005 vintage) is labelled with its real span.
    index = pd.DatetimeIndex(joined.index)
    factor_end = pd.DatetimeIndex(factors.dropna().index).max()
    series_end = pd.DatetimeIndex(clean.index).max()
    coverage = ("full" if factor_end >= series_end
                else f"partial: factors end {factor_end:%Y-%m}")
    rows = [_regression_row(clean, factors, index.min(), index.max(), factor_set=factor_set,
                            sample="full", lags=lags,
                            threshold=config["alpha_t_threshold"], vintages=vintages)]
    for start, end in _segments(index, config["subperiod_breaks"]):
        rows.append(_regression_row(clean, factors, start, end, factor_set=factor_set,
                                    sample="subperiod", lags=lags,
                                    threshold=config["alpha_t_threshold"],
                                    vintages=vintages))
    for start, end in _blocks(index, config["rolling_block_months"]):
        rows.append(_regression_row(clean, factors, start, end, factor_set=factor_set,
                                    sample="block", lags=lags,
                                    threshold=config["alpha_t_threshold"],
                                    vintages=vintages))
    table = pd.DataFrame(rows)
    table["coverage"] = coverage
    return table


def rolling_alpha(series: pd.Series, factors: pd.DataFrame, *, window: int,
                  lags: int = 6) -> pd.Series:
    """Rolling ``window``-month alpha, indexed by the window's last month.

    Each window is a complete regression on the months both the series and the factors
    cover, so the estimate uses exactly ``window`` observations.
    """
    data = pd.concat([pd.Series(series).rename("y"), factors], axis=1,
                     join="inner").dropna()
    values = {}
    for offset in range(window, len(data) + 1):
        part = data.iloc[offset - window:offset]
        coef = factor_regression(part["y"], part[factors.columns])
        values[part.index[-1]] = float(coef["intercept"])
    return pd.Series(values, name="alpha")


def _ordered_columns(table: pd.DataFrame, key_columns: list[str]) -> pd.DataFrame:
    """Put the gate's columns in a stable order whatever factor sets the rows cover."""
    factor_names: list[str] = []
    for names in ext_config("gate")["factor_sets"].values():
        for name in names:
            if name not in factor_names:
                factor_names.append(name)
    head = ["portfolio", *key_columns, "factor_set", "coverage", "sample", "period", "start",
            "end", "n", "alpha", "alpha_t"]
    betas = [name for name in factor_names if name in table.columns]
    tstats = [f"t_{name}" for name in betas if f"t_{name}" in table.columns]
    tail = ["r2", "pass", "ff5_vintage", "factor_vintage", "industry_vintage"]
    ordered = ([column for column in head if column in table.columns] + betas + tstats
               + [column for column in tail if column in table.columns])
    return table[ordered + [column for column in table.columns if column not in ordered]]


def gate_frame(frame: pd.DataFrame, *, wait: int = 1, capital: str = "employed",
               portfolios: tuple[str, ...] = PORTFOLIOS,
               french_dir: str | Path | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Gate every (key group, portfolio) of one monthly-series frame.

    ``frame`` is the shared schema, optionally with ``method`` and/or ``scenario`` key
    columns; each distinct key combination is gated separately. Returns the gate table and
    the long rolling-alpha frame used for the figure.
    """
    required = {"wait", "portfolio", "capital", "month_end", "monthly_return"}
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError(f"the series frame lacks columns {missing}")
    subset = frame[(frame["wait"] == wait) & (frame["capital"] == capital)].copy()
    if subset.empty:
        available = sorted({(int(w), str(c)) for w, c in
                            zip(frame["wait"], frame["capital"])})
        raise ValueError(f"no rows for wait={wait}, capital={capital!r}; "
                         f"available: {available}")
    available_portfolios = set(subset["portfolio"].astype(str))
    absent = [name for name in portfolios if name not in available_portfolios]
    if absent:
        raise ValueError(f"portfolios {absent} absent from the series; "
                         f"available: {sorted(available_portfolios)}")
    subset = subset[subset["portfolio"].astype(str).isin(portfolios)]
    subset["month_end"] = pd.to_datetime(subset["month_end"])

    config = ext_config("gate")
    lags = int(ext_config()["newey_west_lags"])
    key_columns = [name for name in KEY_COLUMNS if name in frame.columns]
    if key_columns:
        groups = list(subset.groupby(key_columns, dropna=False, sort=True))
    else:
        groups = [((), subset)]

    tables, rolling = [], []
    warned: set[str] = set()
    for factor_set in config["factor_sets"]:
        factors = factor_frame(factor_set, french_dir)
        vintages = factor_vintages(factor_set, french_dir)
        for key, group in groups:
            key_values = dict(zip(key_columns, key if isinstance(key, tuple) else (key,)))
            for portfolio in portfolios:
                part = group[group["portfolio"].astype(str) == portfolio]
                series = part.set_index("month_end")["monthly_return"].sort_index().dropna()
                if series.empty:
                    continue
                if series.index.intersection(factors.index).empty:
                    if factor_set not in warned:
                        print(f"warning: factor set {factor_set!r} does not overlap the "
                              "series; skipped", file=sys.stderr)
                        warned.add(factor_set)
                    continue
                table = gate_series(series, factors, factor_set=factor_set, lags=lags,
                                    config=config, vintages=vintages)
                table.insert(0, "portfolio", portfolio)
                for column in reversed(key_columns):
                    table.insert(0, column, key_values[column])
                tables.append(table)
                values = rolling_alpha(series, factors,
                                       window=config["rolling_block_months"], lags=lags)
                if not values.empty:
                    rolling.append(pd.DataFrame({
                        **{column: key_values[column] for column in key_columns},
                        "portfolio": portfolio, "factor_set": factor_set,
                        "month_end": values.index, "alpha": values.to_numpy()}))
    if not tables:
        raise ValueError("no series to gate")
    gate_table = _ordered_columns(pd.concat(tables, ignore_index=True), key_columns)
    rolling_frame = (pd.concat(rolling, ignore_index=True) if rolling
                     else pd.DataFrame(columns=["portfolio", "factor_set", "month_end",
                                                "alpha"]))
    return gate_table, rolling_frame


def _display_path(path: str | Path) -> str:
    """A path relative to the checkout when it is inside it, else just its name."""
    path = Path(path)
    try:
        return str(path.resolve().relative_to(ROOT))
    except ValueError:
        return path.name


def _markdown_table(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    return lines


def render_markdown(table: pd.DataFrame, *, label: str, series_path: str | Path, wait: int,
                    capital: str, portfolios: tuple[str, ...]) -> str:
    """The human-readable gate report written beside the CSV."""
    config = ext_config("gate")
    lags = int(ext_config()["newey_west_lags"])
    lines = [
        f"# Factor gate: {label}",
        "",
        "The gate of `report/proposal_trading_simulation.md` section 4: the monthly series is",
        "regressed on the replication's factors (the 2005 vintage and today's archives), on",
        "Fama-French's five factors, and on the five factors plus one-month industry momentum.",
        "Alpha is monthly (decimal); its t-statistic is Newey-West. A sample passes when the",
        f"alpha t-statistic is at least the configured threshold ({config['alpha_t_threshold']}).",
        "",
        f"- Series: `{_display_path(series_path)}`",
        f"- Wait: {wait}; capital: {capital}; portfolios: {', '.join(portfolios)}",
        f"- Newey-West lags: {lags}",
        f"- Subperiod breaks: {', '.join(config['subperiod_breaks'])}",
        f"- Blocks and rolling window: {config['rolling_block_months']} months",
        (f"- Industry momentum: sort on t-{config['industry_momentum']['sort_lag_months']}, "
         f"tail share {config['industry_momentum']['tail_share']}"),
        "",
    ]
    vintages = table[["factor_set", "coverage", "ff5_vintage", "factor_vintage",
                      "industry_vintage"]]
    vintages = vintages.drop_duplicates().fillna("n/a")
    lines += ["## Factor sets, vintages and coverage", ""]
    lines += _markdown_table(
        ["factor set", "coverage", "FF5 archive", "factor archives", "industry archive"],
        [[row.factor_set, row.coverage, row.ff5_vintage, row.factor_vintage,
          row.industry_vintage] for row in vintages.itertuples(index=False)])
    lines += ["", "`replication` reads French's 2005 archives (the paper's vintage) and the",
              "losers-only reversal series the scored Table 4 uses; `replication_current` is",
              "the same construction on today's 202608 archives, so it covers the whole",
              "extension sample; `ff5` and `ff5_ind` read the 202609 FF5 archive and the",
              "202608 factor archives. `coverage` is `full` when the factor set spans the",
              "series, else `partial: factors end YYYY-MM`; a partial set emits no row that",
              "starts after its last month.", ""]

    keys = [key for key in KEY_COLUMNS
            if key in table.columns and table[key].notna().any()]
    header = [*keys, "factor set", "coverage", "sample", "period", "N", "alpha (bp)",
              "alpha t", "R2", "pass"]
    for portfolio in portfolios:
        part = table[table["portfolio"] == portfolio]
        if part.empty:
            continue
        lines += [f"## {portfolio}", "", "### Full sample and subperiods", ""]
        rows = []
        for _, row in part[part["sample"].isin(["full", "subperiod"])].iterrows():
            rows.append([*(row[key] for key in keys), row["factor_set"], row["coverage"],
                         row["sample"], row["period"], f"{row['n']:d}",
                         f"{row['alpha'] * 1e4:.2f}", f"{row['alpha_t']:.2f}",
                         f"{row['r2']:.3f}", "yes" if row["pass"] else "no"])
        lines += _markdown_table(header, rows)
        lines += ["", "### Non-overlapping blocks", ""]
        rows = []
        for _, row in part[part["sample"] == "block"].iterrows():
            rows.append([*(row[key] for key in keys), row["factor_set"], row["coverage"],
                         row["period"], f"{row['n']:d}", f"{row['alpha'] * 1e4:.2f}",
                         f"{row['alpha_t']:.2f}", f"{row['r2']:.3f}",
                         "yes" if row["pass"] else "no"])
        lines += _markdown_table(
            [*keys, "factor set", "coverage", "period", "N", "alpha (bp)", "alpha t", "R2",
             "pass"], rows)

        full = part[part["sample"] == "full"]
        factor_names: list[str] = []
        for names in config["factor_sets"].values():
            for name in names:
                if name in full.columns and name not in factor_names:
                    factor_names.append(name)
        present = [name for name in factor_names
                   if full[name].notna().any()]
        lines += ["", "### Full-sample loadings", ""]
        rows = []
        for _, row in full.iterrows():
            cells = [*(row[key] for key in keys), row["factor_set"], row["coverage"],
                     f"{row['alpha'] * 1e4:.2f} ({row['alpha_t']:.2f})"]
            cells += [f"{row[name] * 1e2:.2f} ({row['t_' + name]:.2f})"
                      if pd.notna(row[name]) else "n/a" for name in present]
            cells.append(f"{row['r2']:.3f}")
            rows.append(cells)
        lines += _markdown_table(
            [*keys, "factor set", "coverage", "alpha bp (t)",
             *[f"{name} (t)" for name in present], "R2"], rows)
        lines += [""]

    lines += [
        "## Notes",
        "",
        "- Alpha is the regression intercept in monthly decimal units; the table prints it in",
        "  basis points (1e-4). Loadings are printed in percent (1e-2) with their NW t in",
        "  parentheses.",
        "- `pass` is `alpha_t >= threshold` and is reported for every sample, not just the",
        "  full one.",
        "- `ind_mom` is long the top and short the bottom `tail_share` of the 49 industries,",
        "  equal-weighted, among industries with valid returns in both months (15 long and",
        "  15 short when all 49 are valid).",
        "- `replication` reads French's 2005 archives and `replication_current` the same",
        "  construction on today's archives; a set whose archive ends before the series is",
        "  marked `partial: factors end YYYY-MM` and stops at that month.",
        "- The rolling figure uses the same estimator over every `rolling_block_months`-month",
        "  window; the CSV carries the non-overlapping blocks.",
        "",
    ]
    return "\n".join(lines)


def plot_rolling(rolling: pd.DataFrame, path: str | Path, *, label: str,
                 window: int) -> Path:
    """Plot the rolling alpha, one panel per factor set and one line per portfolio."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    path = Path(path)
    factor_sets = list(dict.fromkeys(rolling["factor_set"]))
    key_columns = [name for name in KEY_COLUMNS if name in rolling.columns]
    if key_columns:
        groups = list(rolling.groupby(key_columns, dropna=False, sort=True))
    else:
        groups = [((), rolling)]
    figure, axes = plt.subplots(1, max(1, len(factor_sets)),
                                figsize=(4.6 * max(1, len(factor_sets)), 3.9),
                                sharey=True, squeeze=False)
    for axis, factor_set in zip(axes[0], factor_sets):
        for key, group in groups:
            key_values = dict(zip(key_columns, key if isinstance(key, tuple) else (key,)))
            suffix = ", ".join(f"{name}={value}" for name, value in key_values.items())
            part = group[group["factor_set"] == factor_set]
            for portfolio, series in part.groupby("portfolio"):
                series = series.sort_values("month_end")
                line_label = portfolio if not suffix else f"{portfolio} ({suffix})"
                axis.plot(series["month_end"], series["alpha"] * 1e4, lw=1.2,
                          label=line_label)
        axis.axhline(0.0, color="0.3", lw=0.8)
        axis.set_title(factor_set)
        axis.set_xlabel("Window end")
        axis.set_ylabel(f"{window}-month alpha (bp per month)")
        axis.grid(alpha=0.2)
    handles, labels = axes[0][0].get_legend_handles_labels()
    if handles:
        figure.legend(handles, labels, loc="lower center", ncol=min(4, len(labels)),
                      fontsize=8, frameon=False)
    figure.suptitle(f"Rolling {window}-month alpha: {label}")
    figure.tight_layout(rect=(0, 0.08 if handles else 0, 1, 0.95))
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(path, dpi=130)
    plt.close(figure)
    return path


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="04_extend.py gate",
        description="Gate a monthly return series on FF5 and industry momentum.")
    parser.add_argument("--series", default=str(DEFAULT_SERIES),
                        help="monthly returns parquet in the shared schema "
                             f"(default: {_display_path(DEFAULT_SERIES)})")
    parser.add_argument("--label", default=None,
                        help="name used for the output files (default: the series file stem)")
    parser.add_argument("--wait", type=int, default=1, help="wait to gate (default: 1)")
    parser.add_argument("--capital", default="employed",
                        help="capital basis to gate (default: employed)")
    parser.add_argument("--portfolios", default=",".join(PORTFOLIOS),
                        help=f"comma-separated portfolios (default: {','.join(PORTFOLIOS)})")
    parser.add_argument("--french-dir", default=None,
                        help="directory holding French's FF5 and 49-industry archives "
                             f"(default: {_display_path(FRENCH_DIR)})")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """``python scripts/04_extend.py gate --series ... --label ...``."""
    args = _parse_args(argv)
    series_path = Path(args.series).expanduser()
    label = args.label or series_path.stem
    portfolios = tuple(name.strip() for name in args.portfolios.split(",") if name.strip())
    if not series_path.exists():
        print(f"error: {series_path} not found; run `make benchmark` first, or pass "
              "--series", file=sys.stderr)
        return 2
    try:
        frame = pd.read_parquet(series_path)
        table, rolling = gate_frame(frame, wait=args.wait, capital=args.capital,
                                    portfolios=portfolios, french_dir=args.french_dir)
        tables_dir = results_dir("gate", "tables")
        figures_dir = results_dir("gate", "figures")
        csv_path = tables_dir / f"{label}_gate.csv"
        table.to_csv(csv_path, index=False)
        markdown_path = tables_dir / f"{label}_gate.md"
        markdown_path.write_text(render_markdown(
            table, label=label, series_path=series_path, wait=args.wait,
            capital=args.capital, portfolios=portfolios))
        figure_path = figures_dir / f"{label}_rolling_alpha.png"
        plot_rolling(rolling, figure_path, label=label,
                     window=int(ext_config("gate")["rolling_block_months"]))
    except (ValueError, KeyError, FileNotFoundError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    passed = int(table["pass"].sum())
    print(f"wrote {_display_path(csv_path)}, {_display_path(markdown_path)} and "
          f"{_display_path(figure_path)}")
    print(f"{len(table)} gate rows, {passed} passing alpha t >= "
          f"{ext_config('gate')['alpha_t_threshold']}")
    return 0
