"""Replication driver for Gatev, Goetzmann and Rouwenhorst (2006).

Loops over monthly cohorts (12-month formation, 6-month trading, first trading
month 1963-07, last cohort 2002-12), simulates the 2-sigma pairs rule with
``wait`` in {0, 1}, aggregates overlapping cohorts to the strategy monthly
return, and writes Table 1, Table 2 Panels A and B, a universe summary and a
comparison against the paper's numbers.

Usage:
    .venv/bin/python scripts/03_replicate.py [--start 1963-07] [--end 2002-12]
        [--wait 0,1] [--workers N] [--limit-cohorts K] [--force]
        [--universe vol_common] [--aggregate-only] [--composition]

Every run is tied to a ``--universe`` variant (stage 2): cohorts are cached
under data/processed/replication/{NAME}/cohorts/ and tables written to
results/replication/{NAME}/tables/.  ``--aggregate-only`` regenerates the
tables from an existing cache and errors if any cohort is missing; the
archived stage-1 run is reachable with ``--universe price_common
--aggregate-only``.  ``--composition`` adds Table 2 Panel B, computed from the
cached pairs.parquet files plus the (stage-2) panel.

Per-cohort artifacts are cached (git-ignored), so reruns are incremental:
pass --force to rebuild.  The trading period is loaded from the full panel
regardless of the formation share filter, so a share-type change inside the
trading period does not cut a stock off early.
"""

from __future__ import annotations

import argparse
import calendar
import json
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

from project.data import formation_universe, load_daily, trading_calendar
from project.evaluation import (
    PORTFOLIOS,
    cohort_monthly,
    composition_stats,
    overlap_average,
    portfolio_daily,
    summary_stats,
    trading_stats,
)
from project.features import normalized_prices, select_pairs, select_pairs_within_groups
from project.models import simulate_cohort
from project.paths import ROOT
from project.plotting import plot_pair_trading_period
from project.sectors import SECTORS, earliest_known_sic, header_sic, sectors_for

PAPER_TABLE1: dict[str, dict[str, dict[str, float]]] = {
    "A": {
        "top5": {
            "mean": 0.01308, "nw_se": 0.00148, "t_stat": 8.84, "median": 0.01194,
            "std": 0.02280, "skew": 0.62, "kurtosis": 7.81, "min": -0.10573,
            "max": 0.14716, "share_negative": 0.26, "committed_mean": 0.00784,
        },
        "top20": {
            "mean": 0.01436, "nw_se": 0.00124, "t_stat": 11.56, "median": 0.01235,
            "std": 0.01688, "skew": 1.39, "kurtosis": 10.54, "min": -0.06629,
            "max": 0.13295, "share_negative": 0.15, "committed_mean": 0.00805,
        },
        "101-120": {
            "mean": 0.01081, "nw_se": 0.00094, "t_stat": 11.54, "median": 0.00955,
            "std": 0.01540, "skew": 1.34, "kurtosis": 10.30, "min": -0.03857,
            "max": 0.12684, "share_negative": 0.21, "committed_mean": 0.00679,
        },
        "all": {
            "mean": 0.01104, "nw_se": 0.00099, "t_stat": 11.16, "median": 0.00728,
            "std": 0.01670, "skew": 3.42, "kurtosis": 25.25, "min": -0.02721,
            "max": 0.17178, "share_negative": 0.17, "committed_mean": 0.00614,
        },
    },
    "B": {
        "top5": {
            "mean": 0.00745, "nw_se": 0.00119, "t_stat": 6.26, "median": 0.00699,
            "std": 0.02101, "skew": 0.34, "kurtosis": 10.64, "min": -0.12628,
            "max": 0.14350, "share_negative": 0.35, "committed_mean": 0.00463,
        },
        "top20": {
            "mean": 0.00895, "nw_se": 0.00096, "t_stat": 9.29, "median": 0.00690,
            "std": 0.01527, "skew": 1.45, "kurtosis": 16.13, "min": -0.08218,
            "max": 0.13490, "share_negative": 0.23, "committed_mean": 0.00520,
        },
        "101-120": {
            "mean": 0.00795, "nw_se": 0.00085, "t_stat": 9.40, "median": 0.00694,
            "std": 0.01438, "skew": 0.98, "kurtosis": 7.78, "min": -0.04266,
            "max": 0.10464, "share_negative": 0.28, "committed_mean": 0.00503,
        },
        "all": {
            "mean": 0.00715, "nw_se": 0.00090, "t_stat": 7.92, "median": 0.00411,
            "std": 0.01577, "skew": 3.32, "kurtosis": 25.66, "min": -0.02951,
            "max": 0.16325, "share_negative": 0.32, "committed_mean": 0.00396,
        },
    },
}

PAPER_TABLE2A: dict[str, dict[str, float]] = {
    "top5": {
        "avg_price_deviation_trigger": 0.04758,
        "avg_pairs_traded_per_period": 4.81,
        "avg_round_trips_per_pair": 2.02,
        "std_round_trips_per_pair": 0.62,
        "avg_time_open_months": 3.75,
        "std_time_open_months": 0.80,
    },
    "top20": {
        "avg_price_deviation_trigger": 0.05284,
        "avg_pairs_traded_per_period": 19.30,
        "avg_round_trips_per_pair": 1.96,
        "std_round_trips_per_pair": 0.40,
        "avg_time_open_months": 3.76,
        "std_time_open_months": 0.45,
    },
    "101-120": {
        "avg_price_deviation_trigger": 0.07560,
        "avg_pairs_traded_per_period": 19.41,
        "avg_round_trips_per_pair": 1.78,
        "std_round_trips_per_pair": 0.27,
        "avg_time_open_months": 3.98,
        "std_time_open_months": 0.38,
    },
    "all": {
        "avg_price_deviation_trigger": 0.16888,
        "avg_pairs_traded_per_period": 1944.22,
        "avg_round_trips_per_pair": 1.62,
        "std_round_trips_per_pair": 0.16,
        "avg_time_open_months": 3.97,
        "std_time_open_months": 0.17,
    },
}

PAPER_TABLE2B: dict[str, dict[str, float]] = {
    "top5": {
        "avg_size_decile": 2.54,
        "weight_top3_deciles": 0.78,
        "weight_top5_deciles": 0.91,
        "share_mixed_decile_pairs": 0.66,
        "avg_decile_diff_mixed_pairs": 0.97,
        "weight_utilities": 0.72,
        "weight_transportation": 0.02,
        "weight_financials": 0.11,
        "weight_industrials": 0.15,
        "share_mixed_sector_pairs": 0.20,
    },
    "top20": {
        "avg_size_decile": 2.71,
        "weight_top3_deciles": 0.74,
        "weight_top5_deciles": 0.91,
        "share_mixed_decile_pairs": 0.69,
        "avg_decile_diff_mixed_pairs": 0.97,
        "weight_utilities": 0.71,
        "weight_transportation": 0.02,
        "weight_financials": 0.13,
        "weight_industrials": 0.14,
        "share_mixed_sector_pairs": 0.22,
    },
    "101-120": {
        "avg_size_decile": 3.41,
        "weight_top3_deciles": 0.58,
        "weight_top5_deciles": 0.79,
        "share_mixed_decile_pairs": 0.75,
        "avg_decile_diff_mixed_pairs": 0.97,
        "weight_utilities": 0.32,
        "weight_transportation": 0.02,
        "weight_financials": 0.26,
        "weight_industrials": 0.40,
        "share_mixed_sector_pairs": 0.44,
    },
    "all": {
        "avg_size_decile": 4.57,
        "weight_top3_deciles": 0.40,
        "weight_top5_deciles": 0.62,
        "share_mixed_decile_pairs": 0.82,
        "avg_decile_diff_mixed_pairs": 0.98,
        "weight_utilities": 0.08,
        "weight_transportation": 0.03,
        "weight_financials": 0.16,
        "weight_industrials": 0.73,
        "share_mixed_sector_pairs": 0.33,
    },
}

PAPER_UNIVERSE = {
    "mean_stocks_per_cohort": 2317.0,
    "mean_pairs_per_cohort": 2057.0,
    "mean_pairs_opened_wait1": 1944.22,
}

PANEL_OF_WAIT = {0: "A", 1: "B"}

PAPER_TABLE3: dict[str, dict[str, list[float]]] = {
    "Utilities": {
        "top5": [0.00905, 7.37, 0.00829, 0.02154, 0.44, 13.67, -0.12347, 0.16563, 0.28],
        "top20": [0.01084, 10.26, 0.00938, 0.01645, 0.76, 12.38, -0.08750, 0.12730, 0.19],
        "101-120": [0.009256, 6.11, 0.00665, 0.02640, 0.66, 5.52, -0.07868, 0.12133, 0.35],
        "all": [0.01036, 10.51, 0.00969, 0.01472, 1.39, 12.74, -0.03519, 0.12878, 0.18],
    },
    "Transportation": {
        "top5": [0.00497, 2.98, 0.00594, 0.03892, -0.50, 4.98, -0.19570, 0.10961, 0.44],
        "top20": [0.00577, 4.26, 0.00547, 0.02942, -0.11, 5.00, -0.12467, 0.11099, 0.42],
        "all": [0.00440, 3.07, 0.00339, 0.02871, 0.53, 5.89, -0.12526, 0.13560, 0.44],
    },
    "Financials": {
        "top5": [0.00678, 4.79, 0.00557, 0.02598, 0.81, 6.37, -0.081988, 0.149291, 0.40],
        "top20": [0.00775, 7.60, 0.00615, 0.01792, 0.61, 6.48, -0.07810, 0.10638, 0.33],
        "101-120": [0.00854, 7.12, 0.00660, 0.02358, 1.98, 18.27, -0.100477, 0.195797, 0.32],
        "all": [0.00726, 7.62, 0.00511, 0.01808, 2.64, 21.21, -0.04452, 0.17211, 0.34],
    },
    "Industrials": {
        "top5": [0.00490, 4.11, 0.00292, 0.02361, 0.40, 4.94, -0.10016, 0.10546, 0.42],
        "top20": [0.00607, 6.93, 0.00547, 0.01601, 0.43, 4.75, -0.04786, 0.08022, 0.36],
        "101-120": [0.00664, 6.80, 0.00550, 0.01825, 0.94, 7.65, -0.05412, 0.11619, 0.35],
        "all": [0.00715, 7.52, 0.00397, 0.01672, 2.97, 20.95, -0.03431, 0.16072, 0.34],
    },
}
PAPER_TABLE3_ROWS = [
    "mean", "t_stat", "median", "std", "skew", "kurtosis", "min", "max", "share_negative",
]
PAPER_SECTOR_COUNTS = {"Utilities": 156, "Transportation": 61, "Financials": 371, "Industrials": 1729}
TABLE3_PORTFOLIOS = {
    "top5": range(1, 6), "top20": range(1, 21), "101-120": range(101, 121), "all": None,
}
TABLE3_CAPITALS = ("employed", "committed")

FIGURE1 = {
    "cohort": (1963, 8),
    "permnos": (12706, 14912),
    "labels": {12706: "Kennecott", 14912: "Uniroyal (U.S. Rubber)"},
    "paper_trades": [(7, 35), (46, 55), (74, 82), (86, 99), (108, 126)],
    "paper_start_level": 1.10,
    "day_tolerance": 3,
}

PRIMARY_UNIVERSE = "vol_common"
STEPS = ("tables", "table3", "figure1", "check")
_SIC_FALLBACKS: tuple[pd.Series, ...] = ()


def cohort_dir(universe: str) -> Path:
    return ROOT / "data" / "processed" / "replication" / universe / "cohorts"


def tables_dir(universe: str) -> Path:
    base = ROOT / "results" / "replication" / "tables"
    return base if universe == PRIMARY_UNIVERSE else base / universe


def figures_dir(universe: str) -> Path:
    base = ROOT / "results" / "replication" / "figures"
    return base if universe == PRIMARY_UNIVERSE else base / universe


def check_cache_normalization(universe: str, continued: bool, rebuild: bool) -> None:
    """Stamp the cohort cache with its trading normalization and refuse to mix them."""
    meta = cohort_dir(universe) / "cache_meta.json"
    want = "continued" if continued else "rebased"
    if meta.exists() and not rebuild:
        have = json.loads(meta.read_text())["normalization"]
        if have != want:
            raise SystemExit(
                f"{universe} cache was built with {have} normalization; "
                f"pass --normalization {have} or --force"
            )
        return
    meta.parent.mkdir(parents=True, exist_ok=True)
    meta.write_text(json.dumps({"normalization": want}) + "\n")


def shift_month(year: int, month: int, k: int) -> tuple[int, int]:
    """Shift (year, month) by k months."""
    idx = year * 12 + (month - 1) + k
    return idx // 12, idx % 12 + 1


def month_start(year: int, month: int) -> date:
    return date(year, month, 1)


def month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def cohort_months(start: tuple[int, int], end: tuple[int, int]) -> list[tuple[int, int]]:
    """All cohort first-trading months in [start, end] inclusive."""
    out = []
    y, m = start
    while (y, m) <= end:
        out.append((y, m))
        y, m = shift_month(y, m, 1)
    return out


@dataclass(frozen=True)
class Job:
    year: int
    month: int
    end: tuple[int, int]
    waits: tuple[int, ...]
    universe: str
    continued: bool = True


def build_cohort(job: Job) -> tuple[int, int]:
    """Build one cohort: formation universe, pair selection, trading simulation.

    Writes pairs.parquet plus per-wait pair_returns/trades/opened parquet files
    under cohort_dir(job.universe)/YYYY-MM/ and returns the cohort's (year, month).
    """
    form_start = month_start(*shift_month(job.year, job.month, -12))
    form_end = month_end(*shift_month(job.year, job.month, -1))
    universe = formation_universe(form_start, form_end, universe=job.universe)

    form = load_daily(form_start, form_end, ["permno", "date", "ret"])
    form["date"] = pd.to_datetime(form["date"])
    form = form[form["permno"].isin(set(universe))]
    returns_wide = form.pivot(index="date", columns="permno", values="ret").sort_index()
    prices = normalized_prices(returns_wide)
    pairs = select_pairs(prices)
    levels = prices.iloc[-1] if job.continued else None
    del returns_wide, prices, form

    trade_start_month = month_start(job.year, job.month)
    last_trade_month = shift_month(job.year, job.month, 5)
    trade_end_limit = min(
        month_end(*last_trade_month), month_end(job.end[0], job.end[1])
    )
    cal = trading_calendar(trade_start_month, trade_end_limit)
    if len(cal) == 0:
        raise ValueError(f"No trading days for cohort {job.year}-{job.month:02d}")
    trade_start, trade_end = cal[0].date(), cal[-1].date()

    pair_permnos = sorted(set(pairs["permno_1"]) | set(pairs["permno_2"]))
    trd = load_daily(trade_start, trade_end, ["permno", "date", "ret", "terminal"])
    trd["date"] = pd.to_datetime(trd["date"])
    trd = trd[trd["permno"].isin(pair_permnos)]
    trade_returns = trd.pivot(index="date", columns="permno", values="ret")
    terminal = trd.pivot(index="date", columns="permno", values="terminal")
    trade_returns = trade_returns.reindex(index=cal, columns=pair_permnos)
    terminal = terminal.reindex(index=cal, columns=pair_permnos)
    terminal = terminal.eq(True)
    del trd

    coh_dir = cohort_dir(job.universe) / f"{job.year:04d}-{job.month:02d}"
    coh_dir.mkdir(parents=True, exist_ok=True)
    pairs.to_parquet(coh_dir / "pairs.parquet")
    for wait in job.waits:
        result = simulate_cohort(pairs, trade_returns, terminal, wait=wait, start_levels=levels)
        result.pair_returns.to_parquet(coh_dir / f"w{wait}_pair_returns.parquet")
        result.trades.to_parquet(coh_dir / f"w{wait}_trades.parquet")
        result.opened.rename("opened").to_frame().to_parquet(coh_dir / f"w{wait}_opened.parquet")
        del result
    return job.year, job.month


def cohort_cache_complete(year: int, month: int, waits: tuple[int, ...], universe: str) -> bool:
    coh_dir = cohort_dir(universe) / f"{year:04d}-{month:02d}"
    if not (coh_dir / "pairs.parquet").exists():
        return False
    return all(
        (coh_dir / f"w{w}_pair_returns.parquet").exists()
        and (coh_dir / f"w{w}_trades.parquet").exists()
        and (coh_dir / f"w{w}_opened.parquet").exists()
        for w in waits
    )


class _LightPairReturns:
    """Duck-typed ``pair_returns`` carrying only ``.index`` and ``.columns``.

    trading_stats reads the trading calendar (index) and the available ranks
    (columns); dropping the values keeps per-cohort memory negligible.
    """

    def __init__(self, index: pd.Index, columns: pd.Index):
        self.index = index
        self.columns = columns


@dataclass
class _LightResult:
    """Duck-typed CohortResult for trading_stats (no pair-return values)."""

    pair_returns: _LightPairReturns
    opened: pd.Series
    trades: pd.DataFrame


def load_cohort_result(universe: str, year: int, month: int, wait: int, index_only: bool = False):
    """Rebuild a CohortResult-like object from the cohort cache."""
    coh_dir = cohort_dir(universe) / f"{year:04d}-{month:02d}"
    pr = pd.read_parquet(coh_dir / f"w{wait}_pair_returns.parquet")
    if index_only:
        pr = _LightPairReturns(pr.index, pr.columns)
    opened = pd.read_parquet(coh_dir / f"w{wait}_opened.parquet")["opened"]
    trades = pd.read_parquet(coh_dir / f"w{wait}_trades.parquet")
    return SimpleNamespace(pair_returns=pr, opened=opened, trades=trades)


CAPITALS = ("committed", "employed", "employed_literal")


def aggregate(
    cohorts: list[tuple[int, int]], waits: tuple[int, ...], end: tuple[int, int],
    universe: str,
) -> tuple[dict, dict]:
    """Aggregate cached cohorts to strategy monthly series and trading stats.

    Returns (monthly, trading) where monthly[wait][portfolio][capital] is the
    strategy's monthly return Series and trading[portfolio] is the Table 2
    Panel A Series (wait=1).
    """
    end_ts = pd.Timestamp(month_end(*end))
    monthly: dict[int, dict[str, dict[str, dict[pd.Timestamp, pd.Series]]]] = {
        w: {p: {c: {} for c in CAPITALS} for p in PORTFOLIOS} for w in waits
    }
    for year, month in cohorts:
        for wait in waits:
            for pname, ranks in PORTFOLIOS.items():
                result = load_cohort_result(universe, year, month, wait)
                for capital in CAPITALS:
                    daily = portfolio_daily(result, ranks, capital)
                    monthly[wait][pname][capital][
                        pd.Timestamp(year, month, 1) + pd.offsets.MonthEnd(0)
                    ] = cohort_monthly(daily)
                del result

    strategy: dict[int, dict[str, dict[str, pd.Series]]] = {
        w: {p: {} for p in PORTFOLIOS} for w in waits
    }
    for wait in waits:
        for pname in PORTFOLIOS:
            for capital in CAPITALS:
                strat = overlap_average(monthly[wait][pname][capital])
                strategy[wait][pname][capital] = strat[strat.index <= end_ts]

    trading: dict[str, pd.Series] = {}
    if 1 in waits:
        payloads: dict[tuple[int, int], dict] = {}
        for year, month in cohorts:
            sigma = pd.read_parquet(
                cohort_dir(universe) / f"{year:04d}-{month:02d}" / "pairs.parquet"
            ).set_index("rank")["sigma"]
            result = load_cohort_result(universe, year, month, 1, index_only=True)
            payloads[(year, month)] = {"result": result, "sigma": sigma}
        for pname, ranks in PORTFOLIOS.items():
            trading[pname] = trading_stats(payloads, ranks)
    return strategy, trading


def composition_averages(
    cohorts: list[tuple[int, int]], universe: str
) -> dict[str, pd.Series]:
    """Table 2 Panel B: cross-cohort mean of composition_stats per portfolio.

    Reads each cohort's cached pairs.parquet and the panel's market caps and
    SIC codes on the last trading day of the formation window.  Independent of
    ``wait``.  Primary size rows use NYSE common-stock breakpoints; the
    ``_allpanel`` rows use breakpoints from every panel row on that date.
    Sector weights use the PR #1 labels (dated SIC, else the stock's earliest
    known SIC, else the CIZ header SIC), as in Table 3.
    """
    per_portfolio: dict[str, dict[pd.Timestamp, pd.Series]] = {p: {} for p in PORTFOLIOS}
    fallbacks = (earliest_known_sic(), header_sic())
    for year, month in cohorts:
        pairs = pd.read_parquet(cohort_dir(universe) / f"{year:04d}-{month:02d}" / "pairs.parquet")
        form_start = month_start(*shift_month(year, month, -12))
        form_end = month_end(*shift_month(year, month, -1))
        cal = trading_calendar(form_start, form_end)
        if len(cal) == 0:
            raise ValueError(f"No formation days for cohort {year}-{month:02d}")
        end_date = cal[-1].date()
        row = load_daily(end_date, end_date, ["permno", "cap", "exch", "common", "siccd"])
        if "cap" not in row.columns or row["cap"].isna().all():
            raise SystemExit(
                "composition needs the stage-2 panel with a 'cap' column "
                "(worker F's rewrite); it is not available yet"
            )
        row = row.set_index("permno")
        caps = row["cap"].astype(float)
        info = {
            "pairs": pairs,
            "caps": caps,
            "nyse_caps": caps[row["exch"].eq("N") & row["common"].eq(True)],
            "all_caps": caps,
            "siccd": row["siccd"],
            "sectors": sectors_for(row["siccd"].fillna(0), *fallbacks),
        }
        stamp = pd.Timestamp(year, month, 1)
        for pname, ranks in PORTFOLIOS.items():
            per_portfolio[pname][stamp] = composition_stats(info, ranks)
    return {
        pname: pd.DataFrame(per_rank).mean(axis=1) for pname, per_rank in per_portfolio.items()
    }


def universe_summary(
    cohorts: list[tuple[int, int]], universe: str, waits: tuple[int, ...]
) -> pd.Series:
    """Universe/pair-count summary: stocks and pairs per cohort, pairs opened.

    Under the GGR pairing rule every eligible stock appears in (at least) its
    own pair, so the unique permnos across pairs.parquet are exactly the
    cohort's formation universe.  ``mean_pairs_opened_wait1`` is the mean
    number of pairs that open at least once under wait=1 (the paper's Table 2
    Panel A "all" count, 1944.22); NaN when wait=1 was not simulated.
    """
    stocks, npairs, opened_w1 = [], [], []
    for year, month in cohorts:
        pairs = pd.read_parquet(cohort_dir(universe) / f"{year:04d}-{month:02d}" / "pairs.parquet")
        stocks.append(int(pd.concat([pairs["permno_1"], pairs["permno_2"]]).nunique()))
        npairs.append(len(pairs))
        if 1 in waits:
            op = pd.read_parquet(
                cohort_dir(universe) / f"{year:04d}-{month:02d}" / "w1_opened.parquet"
            )
            opened_w1.append(int(op["opened"].sum()))
    return pd.Series(
        {
            "mean_stocks_per_cohort": float(np.mean(stocks)) if stocks else np.nan,
            "mean_pairs_per_cohort": float(np.mean(npairs)) if npairs else np.nan,
            "mean_pairs_opened_wait1": float(np.mean(opened_w1)) if opened_w1 else np.nan,
        }
    )


def write_outputs(
    strategy: dict,
    trading: dict,
    waits: tuple[int, ...],
    n_cohorts: int,
    out_dir: Path,
    composition: dict[str, pd.Series] | None = None,
    uni_summary: pd.Series | None = None,
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)

    frames = []
    for wait in waits:
        for pname in PORTFOLIOS:
            for capital in CAPITALS:
                s = strategy[wait][pname][capital]
                frames.append(
                    pd.DataFrame(
                        {
                            "wait": wait,
                            "portfolio": pname,
                            "capital": capital,
                            "month_end": s.index,
                            "monthly_return": s.to_numpy(),
                        }
                    )
                )
    pd.concat(frames, ignore_index=True).to_parquet(out_dir / "monthly_returns.parquet")

    if 0 in waits or 1 in waits:
        cols: dict[tuple[str, str], pd.Series] = {}
        for wait, panel in PANEL_OF_WAIT.items():
            if wait not in waits:
                continue
            for pname in PORTFOLIOS:
                employed = summary_stats(strategy[wait][pname]["employed"])
                committed = summary_stats(strategy[wait][pname]["committed"])
                row = employed.copy()
                row["committed_mean"] = committed["mean"]
                row["mean_employed_literal"] = summary_stats(
                    strategy[wait][pname]["employed_literal"]
                )["mean"]
                cols[(panel, pname)] = row
        table1 = pd.DataFrame(cols)
        table1.columns = pd.MultiIndex.from_tuples(table1.columns, names=["panel", "portfolio"])
        table1.index.name = "metric"
        table1.to_csv(out_dir / "table1.csv")

    if trading:
        t2 = pd.DataFrame(trading)
        t2.index.name = "statistic"
        t2.to_csv(out_dir / "table2_panelA.csv")

    if composition:
        t2b = pd.DataFrame(composition)
        t2b.index.name = "statistic"
        t2b.to_csv(out_dir / "table2_panelB.csv")

    if uni_summary is not None:
        uni = uni_summary.rename("value").to_frame()
        uni.index.name = "statistic"
        uni.to_csv(out_dir / "universe_summary.csv")

    write_comparison(strategy, trading, waits, n_cohorts, out_dir, composition, uni_summary)


def _fmt(value: float, paper: float) -> str:
    return f"{value:.5f} / {paper:.5f}" if pd.notna(value) else "NA"


def write_comparison(
    strategy: dict,
    trading: dict,
    waits: tuple[int, ...],
    n_cohorts: int,
    out_dir: Path,
    composition: dict[str, pd.Series] | None = None,
    uni_summary: pd.Series | None = None,
) -> None:
    lines = [
        "# Table 1 / Table 2: replication vs. paper",
        "",
        f"Cohorts: {n_cohorts} monthly cohorts, overlapping-averaged as in the paper.",
        "Replication values are rounded to 5 decimals (paper reports 5); the",
        "distribution rows use employed capital ('fully invested').",
        "",
    ]
    for wait, panel in PANEL_OF_WAIT.items():
        if wait not in waits:
            continue
        lines += [f"## Table 1 Panel {panel} ({'no waiting' if wait == 0 else '1-day waiting'})", ""]
        metrics = list(next(iter(PAPER_TABLE1[panel].values())).keys())
        header = "| metric | " + " | ".join(
            f"{p} (ours / paper)" for p in PORTFOLIOS
        ) + " |"
        lines += [header, "|" + "---|" * (len(PORTFOLIOS) + 1)]
        for metric in metrics:
            cells = []
            for pname in PORTFOLIOS:
                paper = PAPER_TABLE1[panel][pname][metric]
                if metric == "committed_mean":
                    ours = summary_stats(strategy[wait][pname]["committed"])["mean"]
                else:
                    ours = summary_stats(strategy[wait][pname]["employed"])[metric]
                cells.append(_fmt(ours, paper))
            lines.append(f"| {metric} | " + " | ".join(cells) + " |")
        lines.append("")
    if 0 in waits or 1 in waits:
        lines += [
            (
                "'Fully invested' = return on currently deployed capital (denominator ="
                " pairs with an open position); 'committed capital' = all selected pairs."
                " `mean_employed_literal` (table1.csv only) uses INTERFACES.md's literal"
                " denominator for comparison."
            ),
            "",
        ]
    if trading:
        lines += ["## Table 2 Panel A (1-day waiting)", ""]
        stats = list(next(iter(PAPER_TABLE2A.values())).keys())
        lines.append("| statistic | " + " | ".join(f"{p} (ours / paper)" for p in trading) + " |")
        lines.append("|" + "---|" * (len(trading) + 1))
        for stat in stats:
            cells = [_fmt(trading[pname][stat], PAPER_TABLE2A[pname][stat]) for pname in trading]
            lines.append(f"| {stat} | " + " | ".join(cells) + " |")
        lines.append("")
    if composition:
        lines += [
            "## Table 2 Panel B (composition; wait-independent)",
            "",
            "Size deciles use NYSE breakpoints (exch == 'N' and common share type)",
            "on the last trading day of the formation window, 1 = largest. The",
            "`_allpanel` rows (table2_panelB.csv only) use breakpoints from every",
            "panel row on that date. The paper's 'average decile difference for",
            "mixed pairs' (0.97 < 1) is ambiguous; `avg_decile_diff_all_pairs`",
            "(table2_panelB.csv only) is the average over all pairs.",
            "",
        ]
        stats = list(next(iter(PAPER_TABLE2B.values())).keys())
        header = "| statistic | " + " | ".join(f"{p} (ours / paper)" for p in composition) + " |"
        lines += [header, "|" + "---|" * (len(composition) + 1)]
        for stat in stats:
            cells = [
                _fmt(composition[pname][stat], PAPER_TABLE2B[pname][stat])
                for pname in composition
            ]
            lines.append(f"| {stat} | " + " | ".join(cells) + " |")
        lines.append("")
    if uni_summary is not None:
        lines += ["## Universe summary", ""]
        lines.append("| statistic | ours / paper |")
        lines.append("|---|---|")
        paper_notes = {
            "mean_stocks_per_cohort": "2,317 (Table 3 caption)",
            "mean_pairs_per_cohort": "2,057 (Table 9 note)",
            "mean_pairs_opened_wait1": "1,944.22 (Table 2 Panel A, all)",
        }
        for stat, paper in PAPER_UNIVERSE.items():
            ours = uni_summary[stat]
            cells = f"{ours:.2f} / {paper:.2f} ({paper_notes[stat]})" if pd.notna(ours) else (
                f"NA / {paper:.2f} ({paper_notes[stat]})"
            )
            lines.append(f"| {stat} | {cells} |")
        lines.append("")
    (out_dir / "table1_vs_paper.md").write_text("\n".join(lines))


def _init_sector_worker(fallbacks: tuple[pd.Series, ...]) -> None:
    global _SIC_FALLBACKS
    _SIC_FALLBACKS = fallbacks


def table3_cohort(job: Job) -> dict:
    """Table 3 for one cohort: pairs formed within each sector, traded with wait 1.

    Sector labels: dated SIC on the formation-end day, else the stock's earliest
    known SIC, else the CIZ header SIC (``project.sectors.sectors_for``).
    """
    form_start = month_start(*shift_month(job.year, job.month, -12))
    form_end = month_end(*shift_month(job.year, job.month, -1))
    universe = formation_universe(form_start, form_end, universe=job.universe)
    form = load_daily(form_start, form_end, ["permno", "date", "ret"])
    form = form[form["permno"].isin(set(universe))]
    prices = normalized_prices(form.pivot(index="date", columns="permno", values="ret").sort_index())
    end_day = trading_calendar(form_start, form_end)[-1].date()
    dated = load_daily(end_day, end_day, ["permno", "siccd"]).set_index("permno")["siccd"]
    groups = sectors_for(dated.reindex(universe).fillna(0), *_SIC_FALLBACKS)
    pairs = select_pairs_within_groups(prices, groups)
    levels = prices.iloc[-1] if job.continued else None
    del form, prices

    trade_end = min(month_end(*shift_month(job.year, job.month, 5)), month_end(*job.end))
    cal = trading_calendar(month_start(job.year, job.month), trade_end)
    permnos = sorted(set(pairs["permno_1"]) | set(pairs["permno_2"]))
    trd = load_daily(cal[0].date(), cal[-1].date(), ["permno", "date", "ret", "terminal"])
    trd["date"] = pd.to_datetime(trd["date"])
    trd = trd[trd["permno"].isin(permnos)]
    rets = trd.pivot(index="date", columns="permno", values="ret").reindex(index=cal, columns=permnos)
    term = (
        trd.pivot(index="date", columns="permno", values="terminal")
        .reindex(index=cal, columns=permnos)
        .eq(True)
    )

    out = {"cohort": (job.year, job.month), "counts": groups.value_counts().to_dict(), "monthly": {}}
    for sector in SECTORS:
        sector_pairs = pairs[pairs["group"] == sector].drop(columns="group")
        out["counts"][f"pairs_{sector}"] = len(sector_pairs)
        if sector_pairs.empty:
            continue
        result = simulate_cohort(sector_pairs, rets, term, wait=1, start_levels=levels)
        for pname, ranks in TABLE3_PORTFOLIOS.items():
            if ranks is not None and len(sector_pairs) < max(ranks):
                continue
            cols = list(result.pair_returns.columns) if ranks is None else list(ranks)
            for capital in TABLE3_CAPITALS:
                daily = portfolio_daily(result, cols, capital)
                out["monthly"][(sector, pname, capital)] = cohort_monthly(daily)
    return out


def run_table3(
    cohorts: list[tuple[int, int]], end: tuple[int, int], universe: str, continued: bool,
    workers: int,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Table 3 statistics (one row per sector, portfolio and capital) and sector counts."""
    jobs = [Job(y, m, end, (1,), universe, continued) for y, m in cohorts]
    fallbacks = (earliest_known_sic(), header_sic())
    if workers > 1:
        with ProcessPoolExecutor(workers, initializer=_init_sector_worker,
                                 initargs=(fallbacks,)) as pool:
            results = list(pool.map(table3_cohort, jobs))
    else:
        _init_sector_worker(fallbacks)
        results = [table3_cohort(job) for job in jobs]

    end_ts = pd.Timestamp(month_end(*end))
    rows = []
    for key in sorted({k for r in results for k in r["monthly"]}):
        months = {
            pd.Timestamp(*r["cohort"], 1) + pd.offsets.MonthEnd(0): r["monthly"][key]
            for r in results if key in r["monthly"]
        }
        strat = overlap_average(months)
        strat = strat[strat.index <= end_ts]
        stats = summary_stats(strat)
        stats["n_months"] = int(strat.notna().sum())
        stats["n_cohorts"] = len(months)
        rows.append({"sector": key[0], "portfolio": key[1], "capital": key[2], **stats.to_dict()})
    counts = pd.DataFrame([r["counts"] for r in results]).fillna(0)
    return pd.DataFrame(rows), counts


def write_table3(table: pd.DataFrame, counts: pd.DataFrame, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    table.to_csv(out_dir / "table3.csv", index=False)
    counts.mean().to_csv(out_dir / "table3_counts.csv", header=["mean_per_cohort"])


def figure1(universe: str, out_dir: Path) -> dict:
    """GGR Figure 1 from the cached wait-0 cohort: Kennecott vs Uniroyal, Aug 1963 - Jan 1964."""
    year, month = FIGURE1["cohort"]
    a, b = FIGURE1["permnos"]
    coh = cohort_dir(universe) / f"{year:04d}-{month:02d}"
    pairs = pd.read_parquet(coh / "pairs.parquet")
    hit = pairs[(pairs["permno_1"] == a) & (pairs["permno_2"] == b)]
    if hit.empty:
        raise SystemExit(f"Figure 1 pair {a}/{b} is not formed in the {universe} {year}-{month:02d} cohort")
    rank = int(hit["rank"].iloc[0])
    trades = pd.read_parquet(coh / "w0_trades.parquet")
    trades = trades[trades["rank"] == rank].sort_values("open_date")

    form_start = month_start(*shift_month(year, month, -12))
    form_end = month_end(*shift_month(year, month, -1))
    cal = trading_calendar(month_start(year, month), month_end(*shift_month(year, month, 5)))
    panel = load_daily(form_start, cal[-1].date(), ["permno", "date", "ret"])
    panel["date"] = pd.to_datetime(panel["date"])
    rets = panel[panel["permno"].isin([a, b])].pivot(index="date", columns="permno", values="ret")
    form_prices = normalized_prices(rets.loc[: pd.Timestamp(form_end), [a, b]])
    path = (1.0 + rets.reindex(cal)[[a, b]].fillna(0.0)).cumprod() * form_prices.iloc[-1]

    day = {d: i + 1 for i, d in enumerate(cal)}
    spans = [(day[pd.Timestamp(o)], day[pd.Timestamp(c)]) for o, c in
             zip(trades["open_date"], trades["close_date"])]
    is_open = pd.Series(False, index=cal)
    for o, c in spans:
        is_open.iloc[o:c] = True
    png = plot_pair_trading_period(
        path, is_open, FIGURE1["labels"], out_dir / "figure1.png",
        f"Figure 1 replication: pair rank {rank}, {len(spans)} trades, "
        f"day-0 levels {form_prices.iloc[-1, 0]:.3f} / {form_prices.iloc[-1, 1]:.3f}",
    )
    info = {
        "rank": rank,
        "sigma": float(hit["sigma"].iloc[0]),
        "start_levels": [round(float(v), 4) for v in form_prices.iloc[-1]],
        "trades": spans,
        "png": str(png.relative_to(ROOT)),
    }
    (out_dir / "figure1.json").write_text(json.dumps(info, indent=2) + "\n")
    return info


def _mark(ours: float, paper: float) -> str:
    if not np.isfinite(ours) or paper == 0:
        return ""
    gap = abs(ours / paper - 1)
    return "✓" if gap <= 0.10 else ("~" if gap <= 0.25 else "✗")


def _cell(ours: float, paper: float, pct: bool, tally: list) -> str:
    fmt = (lambda v: f"{100 * v:.2f}%") if pct else (lambda v: f"{v:.3g}")
    mark = _mark(ours, paper)
    tally.append(mark)
    return f"{fmt(ours)} / {fmt(paper)} {mark}" if np.isfinite(ours) else f"NA / {fmt(paper)}"


def _tally_line(tally: list) -> str:
    n = sum(m != "" for m in tally)
    return (f"Cells: {n}; ✓ {tally.count('✓')} (within 10%), ~ {tally.count('~')} "
            f"(within 25%), ✗ {tally.count('✗')}.")


PCT_STATS = {"mean", "nw_se", "median", "std", "min", "max", "committed_mean"}


def write_replication_check(out_dir: Path, fig_dir: Path, universe: str) -> Path:
    """Compare Figure 1 and Tables 1, 2 and 3 with the paper; writes replication_check.md."""
    lines = [
        f"# Replication check: GGR (2006) Figure 1 and Tables 1-3 ({universe})",
        "",
        "Cells show ours / paper. ✓ within 10% of the paper, ~ within 25%, ✗ further.",
        "",
    ]
    summary = []

    fig_file = fig_dir / "figure1.json"
    lines += ["## Figure 1 (Kennecott vs Uniroyal, trading Aug 1963 - Jan 1964, no wait)", ""]
    if fig_file.exists():
        fig = json.loads(fig_file.read_text())
        ours = [tuple(t) for t in fig["trades"]]
        paper = FIGURE1["paper_trades"]
        tol = FIGURE1["day_tolerance"]
        same = len(ours) == len(paper) and all(
            abs(o[0] - p[0]) <= tol and abs(o[1] - p[1]) <= tol for o, p in zip(ours, paper)
        )
        level_ok = all(abs(v / FIGURE1["paper_start_level"] - 1) <= 0.02 for v in fig["start_levels"])
        lines += [
            "| check | ours | paper | match |",
            "|---|---|---|---|",
            f"| pair formed (rank) | {fig['rank']} | top 5 | {'✓' if fig['rank'] <= 5 else '✗'} |",
            (f"| trades (open day, close day) | {ours} | {paper} (read off the chart) "
            f"| {'✓' if same else '✗'} (±{tol} days) |"),
            (f"| day-0 levels (formation end) | {fig['start_levels']} | about "
            f"{FIGURE1['paper_start_level']:.2f} | {'✓' if level_ok else '✗'} |"),
            "",
            f"Plot: `{fig['png']}`.",
            "",
        ]
        summary.append(f"Figure 1: {'reproduced' if same and level_ok else 'not reproduced'}")
    else:
        lines += ["Not run (`--steps figure1`).", ""]

    if (out_dir / "table1.csv").exists():
        t1 = pd.read_csv(out_dir / "table1.csv", header=[0, 1], index_col=0)
        tally: list = []
        for panel, title in (("A", "no wait"), ("B", "one-day wait")):
            lines += [f"## Table 1 Panel {panel} ({title})", "",
                      "| statistic | " + " | ".join(PORTFOLIOS) + " |",
                      "|---|" + "---|" * len(PORTFOLIOS)]
            for stat in PAPER_TABLE1[panel]["top5"]:
                cells = [_cell(float(t1[(panel, p)][stat]), PAPER_TABLE1[panel][p][stat],
                               stat in PCT_STATS, tally) for p in PORTFOLIOS]
                label = {"mean": "mean (fully invested)", "committed_mean": "mean (committed)"}
                lines.append(f"| {label.get(stat, stat)} | " + " | ".join(cells) + " |")
            lines.append("")
        lines += [_tally_line(tally), ""]
        summary.append("Table 1: " + _tally_line(tally))

    for fname, paper_tab, title in (
        ("table2_panelA.csv", PAPER_TABLE2A, "Table 2 Panel A (one-day wait)"),
        ("table2_panelB.csv", PAPER_TABLE2B, "Table 2 Panel B (composition)"),
    ):
        if not (out_dir / fname).exists():
            continue
        t2 = pd.read_csv(out_dir / fname, index_col=0)
        tally = []
        lines += [f"## {title}", "", "| statistic | " + " | ".join(PORTFOLIOS) + " |",
                  "|---|" + "---|" * len(PORTFOLIOS)]
        for stat in paper_tab["top5"]:
            cells = [_cell(float(t2.loc[stat, p]), paper_tab[p][stat], False, tally)
                     for p in PORTFOLIOS]
            lines.append(f"| {stat} | " + " | ".join(cells) + " |")
        lines += ["", _tally_line(tally), ""]
        summary.append(f"{title.split(' (')[0]}: " + _tally_line(tally))

    if (out_dir / "table3.csv").exists():
        t3 = pd.read_csv(out_dir / "table3.csv").set_index(["sector", "portfolio", "capital"])
        counts = pd.read_csv(out_dir / "table3_counts.csv", index_col=0)["mean_per_cohort"]
        tally = []
        lines += ["## Table 3 stocks per cohort", "", "| sector | ours / paper |", "|---|---|"]
        for sector in SECTORS:
            lines.append(f"| {sector} | {_cell(float(counts.get(sector, np.nan)), PAPER_SECTOR_COUNTS[sector], False, tally)} |")
        lines.append("")
        for sector, ports in PAPER_TABLE3.items():
            lines += [f"## Table 3: {sector} (fully invested, one-day wait)", "",
                      "| statistic | " + " | ".join(ports) + " |", "|---|" + "---|" * len(ports)]
            for i, stat in enumerate(PAPER_TABLE3_ROWS):
                cells = []
                for p in ports:
                    key = (sector, p, "employed")
                    ours = float(t3.loc[key, stat]) if key in t3.index else np.nan
                    cells.append(_cell(ours, ports[p][i], stat in PCT_STATS, tally))
                lines.append(f"| {stat} | " + " | ".join(cells) + " |")
            lines.append("")
        lines += [_tally_line(tally), ""]
        summary.append("Table 3: " + _tally_line(tally))

    lines[4:4] = ["## Summary", ""] + [f"- {s}" for s in summary] + [""]
    path = out_dir / "replication_check.md"
    path.write_text("\n".join(lines))
    return path


def parse_month(text: str) -> tuple[int, int]:
    y, m = text.split("-")
    return int(y), int(m)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", default="1963-07", help="first cohort month YYYY-MM")
    parser.add_argument("--end", default="2002-12", help="last cohort month YYYY-MM")
    parser.add_argument("--wait", default="0,1", help="comma-separated waits, e.g. 0,1")
    parser.add_argument("--workers", type=int, default=1, help="process pool size")
    parser.add_argument("--limit-cohorts", type=int, default=None, help="smoke test: first K cohorts")
    parser.add_argument("--force", action="store_true", help="rebuild cached cohorts")
    parser.add_argument(
        "--universe", default=PRIMARY_UNIVERSE,
        help="formation universe variant; non-primary variants write to a subfolder",
    )
    parser.add_argument(
        "--normalization", choices=("continued", "rebased"), default="continued",
        help="trading prices continue the formation normalization (default, as in GGR "
             "Figure 1) or are rebased to 1 on the first trading day",
    )
    parser.add_argument(
        "--aggregate-only", action="store_true",
        help="regenerate Tables 1 and 2 from the cohort cache; error if any cohort is missing",
    )
    parser.add_argument(
        "--steps", default=",".join(STEPS),
        help=f"comma-separated subset of {','.join(STEPS)}",
    )
    args = parser.parse_args()

    steps = [x.strip() for x in args.steps.split(",") if x.strip()]
    unknown = sorted(set(steps) - set(STEPS))
    if unknown:
        raise SystemExit(f"unknown steps: {unknown}; choose from {STEPS}")
    start = parse_month(args.start)
    end = parse_month(args.end)
    waits = tuple(int(w) for w in args.wait.split(","))
    continued = args.normalization == "continued"
    cohorts = cohort_months(start, end)
    if args.limit_cohorts is not None:
        cohorts = cohorts[: args.limit_cohorts]
    out_dir = tables_dir(args.universe)
    fig_dir = figures_dir(args.universe)

    if "tables" in steps:
        if args.aggregate_only:
            missing = [
                (y, m) for y, m in cohorts
                if not cohort_cache_complete(y, m, waits, args.universe)
            ]
            if missing:
                sample = ", ".join(f"{y}-{m:02d}" for y, m in missing[:10])
                raise SystemExit(
                    f"--aggregate-only: {len(missing)} cohorts missing from the "
                    f"{args.universe} cache (e.g. {sample}); build them first."
                )
            jobs = []
        else:
            jobs = [
                Job(y, m, end, waits, args.universe, continued)
                for y, m in cohorts
                if args.force or not cohort_cache_complete(y, m, waits, args.universe)
            ]
        check_cache_normalization(args.universe, continued, rebuild=args.force)
        print(
            f"universe={args.universe}: {len(cohorts)} cohorts, {len(jobs)} to build, "
            f"waits={waits}, workers={args.workers}"
        )
        if jobs:
            if args.workers > 1:
                with ProcessPoolExecutor(max_workers=args.workers) as pool:
                    for i, _ in enumerate(pool.map(build_cohort, jobs), 1):
                        if i % 25 == 0 or i == len(jobs):
                            print(f"  built {i}/{len(jobs)} cohorts", flush=True)
            else:
                for i, job in enumerate(jobs, 1):
                    build_cohort(job)
                    if i % 10 == 0 or i == len(jobs):
                        print(f"  built {i}/{len(jobs)} cohorts", flush=True)
        strategy, trading = aggregate(cohorts, waits, end, args.universe)
        composition = composition_averages(cohorts, args.universe)
        uni_summary = universe_summary(cohorts, args.universe, waits)
        write_outputs(strategy, trading, waits, len(cohorts), out_dir, composition, uni_summary)
        print(f"Tables 1 and 2 written to {out_dir}")

    if "table3" in steps:
        table, counts = run_table3(cohorts, end, args.universe, continued, args.workers)
        write_table3(table, counts, out_dir)
        print(f"Table 3 written to {out_dir}")

    if "figure1" in steps:
        check_cache_normalization(args.universe, continued, rebuild=False)
        info = figure1(args.universe, fig_dir)
        print(f"Figure 1: rank {info['rank']}, trades {info['trades']}, saved {info['png']}")

    if "check" in steps:
        path = write_replication_check(out_dir, fig_dir, args.universe)
        print(f"Replication check written to {path}")


if __name__ == "__main__":
    main()
