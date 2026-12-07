"""Explicit trading costs: S0-S3 net returns and the break-even spread.

The proposal (``report/proposal_trading_simulation.md``, section 3 "Extend: explicit
net-return model") adds frictions to the paper's trading rule one at a time.  The team
fixed the reduced form on 2026-11-28:

===== ==========================================================================
S0    wait 0, gross: trade at the close of the signal day (the paper's Table 1 A)
S1    wait 1, gross: trade at the close of the next day (the paper's Table 1 B)
S2    S1 + bid-ask spread + commissions
S3    S2 + a borrow fee on the short leg
===== ==========================================================================

There is no price impact, no short-sale ban and no recall: those are separate
experiments.  This module is the library the later tasks reuse on other cohort caches
(E1's 2003-2026 cache, E2/E3); nothing in it is specific to the replication's sample.

Spread per stock and day
------------------------
The sources are tried in the order of ``spread_sources`` in the ``costs`` config block
and the first usable one wins; the choice is recorded per stock-day.

``crsp_quoted``
    ``(ask - bid) / midpoint`` from CRSP's closing quotes.  A quote is used only when
    ``0 < bid < ask`` and the spread is under :data:`MAX_QUOTE_SPREAD` (50%) of the
    midpoint.  The cap is what removes the stale and crossed quotes the raw file
    carries: in 1990 the 99th percentile of the unfiltered quoted spread is 100% and
    5% of quotes are over 50%, which are two-day-old or sub-penny quotes rather than a
    cost a $1 trade would pay.  CRSP's missing markers (0, negative, or absent) fail
    ``bid > 0`` and fall through to the next source.  A *negative* ``dlyprc`` means the
    day had no trade and CRSP reports the bid-ask average as the price; the quote
    itself is still that day's closing quote, so it is used as-is and ``dlyprc`` is
    never read.
``corwin_schultz``
    The Corwin and Schultz (2012) two-day high-low estimator,
    ``S = 2(e^a - 1)/(1 + e^a)`` with ``a = (sqrt(2b) - sqrt(b))/k - sqrt(g/k)``,
    ``k = 3 - 2 sqrt(2)``, ``b = ln(H_t/L_t)^2 + ln(H_{t-1}/L_{t-1})^2`` and
    ``g = ln(max(H_t, H_{t-1}) / min(L_t, L_{t-1}))^2``.  Day ``t`` uses days ``t-1`` and
    ``t``, so an execution day's estimate never looks forward.  Negative estimates are
    set to 0, as the authors recommend.  A day with no trade has no high or low in CRSP
    and falls through.
``roll``
    Roll (1984): ``2 sqrt(-cov(r_t, r_{t-1}))`` over the cohort's *formation* window,
    one number per stock used for every day of its trading window; 0 when the
    covariance is not negative.  Fewer than :data:`MIN_ROLL_OBS` return pairs leaves the
    stock with no estimate, recorded as ``none`` and costed at 0.

Commission per trade date
-------------------------
One-way, in basis points of the value traded, from ``commission_one_way_bp``: 70 bp
through 1975-04 (fixed commissions, until May Day 1975); from 1975-05-01 linear down to
10 bp at 2002-12-31; 5 bp from 2003-01-01.  The interpolation is on calendar days.

The accounting contract
-----------------------
Every net series is rebuilt from the engine's own book, on the wait-1 trades and per
cohort, portfolio (the four masks) and capital base.  ``t`` is a position in the cohort's
trading calendar ``cal``; the cohort is ``project.models.simulate_cohort``'s.

1. **The engine's book.**  Trade ``k`` is on the book on the days
   ``open_day < t <= close_day``: it opens at the close of ``open_day``, earns its first
   return on ``open_day + 1`` and exits at the close of ``close_day``.  Its start-of-day
   values on day ``t`` are ``L[k, t-1]`` (the long leg), ``S[k, t-1]`` (the shorted
   stock's buy-and-hold value) and ``Q[k, t-1]`` (the short position's own value,
   ``Q <- max(Q (1 - r_short), 0)``), all 1 on the trade's first day on the book.
   Every trade in the current caches holds at least one day
   (``close_day - open_day >= 1``); a cache that does not raises.

2. **Gross, rebuilt.**  The engine's daily series are reconstructed from those values
   exactly as ``project.evaluation`` does with ``short_weights="position"``:

   * committed: ``sum_k pi[k,t] / N``, ``N`` the portfolio's selected-pair count,
     compounded within the month (``cohort_monthly``);
   * employed: long book ``sum_k dL[k,t] / sum_k L[k,t-1]``; short book
     ``sum_k Q[k,t-1] r[k,t] / sum_k Q[k,t-1]``; a day with no position on the book is
     NaN and skipped; each book is compounded within the month and the short month is
     subtracted from the long month, each compounded by ``cohort_monthly``.

   With every cost at zero these rebuilt cohort rows equal the cohort's cached
   ``monthly.parquet`` rows (table ``t1``, wait 1, each portfolio and capital) and have
   exactly the same months.

3. **Cost dollars**, on the engine's $1-per-leg trade (the same dollars as ``pi``):

   * entry: at the open day's rates (half the spread of each leg plus the one-way
     commission), on $1 per leg, **charged on day ``open_day + 1``**, the first day the
     position is on the book;
   * exit: at the close day's rates, on the leg's close-of-day value (``L[k,close]``,
     ``S[k,close]``, the value traded), charged on ``close_day``;
   * borrow (S3 only): ``fee_bp / 1e4 / 360 x S[k, t-1]`` for every calendar day of the
     interval ``(cal[t-1], cal[t]]``, on every day ``t`` the trade is on the book
     (``open_day < t <= close_day``).  The shorted stock's value is the dollar liability
     the fee is charged on.  Weekends and holidays therefore accrue (Friday to Monday is
     three days); the 360-day year is the Actual/360 money-market convention.

   **The month split (#158).**  The interval is split at calendar month boundaries, so a
   weekend or holiday that straddles a month end charges each day to the month it is in:

   * the days in the month of ``cal[t]`` -- from the first of that month, or from
     ``cal[t-1] + 1`` when the previous close is in the same month, through ``cal[t]`` --
     are charged on day ``t``, as before;
   * the days in an earlier month -- from ``cal[t-1] + 1`` (or the first of that month)
     through that month's last calendar day -- are a **month-end accrual**: dated the
     last calendar day of that month, at the same daily fee, on the same value
     ``S[k, t-1]`` and for the same trades (those on the book on day ``t``).  An interval
     that crosses more than one month boundary gives each month its own accrual.

   **Compounding.**  A month-end accrual is one more compounding step in its month,
   after that month's last trading day and with zero gross return: the daily series gets
   an extra row dated the month end, which ``cohort_monthly`` compounds into that month.
   Its factor is ``(1 - sum_k B[k] / N)`` for ``committed`` (``B`` the accrual's dollars,
   ``N`` the selected-pair count) and, for ``employed``, 1 on the long book and
   ``(1 + sum_k B[k] Q[k,t-1] / S[k,t-1] / sum_k Q[k,t-1])`` on the short book: day
   ``t``'s weights and denominator, the same ``Q / S`` conversion as every other short
   cost.  The step is live when day ``t`` is live.

   **Months.**  Net rows keep exactly the months of the cohort's gross rows.  A
   month-end accrual whose month has no gross row for that portfolio and capital (for
   ``employed``, no live day in that month) is charged on day ``t`` instead, the
   one-day-per-trading-step reading; ``cohort_costs`` counts those fallbacks.

   **Totals.**  Each trade's total borrow dollars over its life are unchanged: the
   split only moves days between months.

   ``cal`` is mandatory in every function that accrues borrow (``trade_costs``,
   ``net_monthly`` and the helpers): there is no one-day-per-trading-step path, so a
   caller cannot silently restore one.  A calendar whose length is not the number of
   days still raises.

4. **Net daily series.**  Costs are subtracted inside the day, then aggregated exactly as
   in 2:

   * committed: ``(sum_k pi[k,t] - sum_k C[k,t]) / N``, ``C`` all of the trade's cost
     dollars that day (both legs);
   * employed: long book ``(sum_k dL[k,t] - sum_k CL[k,t]) / sum_k L[k,t-1]``; short book
     ``(sum_k Q[k,t-1] r[k,t] + sum_k CS[k,t] Q[k,t-1] / S[k,t-1]) / sum_k Q[k,t-1]``.
     A short cost raises the short book's return, which the portfolio subtracts.  It is
     converted to the position's weight by ``Q/S`` exactly as the engine converts the
     stock's dollar payoff ``S r`` to the book's ``Q r``.  A short whose ``Q`` is floored
     at zero carries no weight and no cost in the employed short book, as in the engine.

   S2 uses spread + commission, S3 adds borrow.  Each cohort gives net monthly rows with
   the same schema and the same months as its gross rows; the strategy series is
   ``project.table7.strategy_series`` over those rows, the same call that builds gross.

5. **Components.**  ``info["drags"]`` keeps one monthly series per
   ``(portfolio, capital, component)``, component in spread / commission / borrow, defined
   sequentially on the cohort's gross months so that they add up exactly:

   * spread = gross - net(spread only);
   * commission = net(spread only) - S2;
   * borrow = S2 - S3.

   They are indexed by exactly the months of the cohort's gross rows: no extra zero rows.
   The overlap average of ``gross - sum of components`` therefore equals the overlap
   average of the S3 rows, and E3's ``net_series`` equals the cost model's S3.

6. **Stress grid.**  Compounding makes the net series non-linear in the spread and the
   fee, so ``_stress`` recomputes each grid point from the per-cohort daily arrays rather
   than scaling the components; ``cohort_costs`` returns those points' cohort rows.

7. **Per-trade columns.**  ``per_trade`` keeps ``long_value``, ``short_value``,
   ``cost_spread``, ``cost_commission``, ``cost_borrow`` and ``cost_total`` in dollars of
   the trade (E3's net label is ``payoff - cost_total`` summed by pair).  Only the borrow
   changes there with the calendar-day accrual; ``_cohort_rows`` keeps its definitions.

Portfolios
----------
A portfolio is reported for a cohort only when the selection kept at least as many pairs
as the portfolio's largest rank (5, 20, 120); ``all`` is reported whenever there is a
pair.  This is the runner's rule (``runner._portfolio_ranks``) and
:func:`reported_portfolios` is its one copy here.  Every per-portfolio output -- the S0-S3
rows, the components, the stress grid, the unit-spread exposure and its round-trip counts,
and ``cohort_returns`` -- is built only for the reported portfolios, so a 102-pair cohort
has no ``101-120`` row instead of a two-pair one.  When a cohort directory carries a
runner ``summary.json`` with a ``portfolios`` list, :func:`cohort_costs` checks the rule
against it and raises if the two differ.

The break-even estimand
-----------------------
The **break-even effective spread** of a portfolio, capital basis and period is the
uniform full spread ``s`` that, charged as ``s/2`` on every leg at every execution, on the
value traded, with no commission and no borrow, makes the period's mean monthly net return
zero.  In the cost model's own linear form (first order in ``s``),

    s* = sum_m G_m / sum_m U_m

over the months ``m`` of the period, where

* ``G_m`` is the strategy's overlap-averaged S1 (gross, wait one) return in month ``m``;
* ``U_m`` is the overlap-averaged **unit-spread exposure** in month ``m``.  Per cohort it is
  the monthly spread drag a uniform full spread of 1 would cause: ``spread = 1``
  everywhere, commission 0, borrow 0, through :func:`_cost_dollars` and
  :func:`_portfolio_day_series`, summed within the month on the cohort's gross months, then
  overlap-averaged through :func:`project.table7.strategy_series` exactly as ``G``.

Numerator and denominator therefore come from the same cohorts, months, portfolio and
capital basis, and the ratio is a ratio of matched sums -- not a return over raw trade
counts.  Each decade's row also reports:

* ``net_at_breakeven``: the compounded mean monthly net at ``s*``, via
  :func:`scenario_monthly` with ``spread_scale = s*`` on the unit-spread series.  It is
  close to zero and measures the linearisation;
* ``implied_spread = sum_m (S0_m - S1_m) / sum_m U_m``, the paper's own S0 - S1 reading
  over the same exposure;
* for information, ``round_trips`` (trades executing in the decade, by the open date's
  decade), ``active_pairs`` (distinct ``(cohort, rank)`` pairs with at least one trade
  executing in the decade) and ``round_trips_per_pair`` -- counted per **portfolio**, not
  top 20 for every row;
* the sums ``gross_sum``, ``exposure_sum``, ``s0_minus_s1_sum`` and ``n_months``, so a
  pooled value can be rebuilt from the table.

**Pooling** (``compare.breakeven_table``): a decade covered by both the replication and E1
gets ``(gross_sum_rep + gross_sum_e1) / (exposure_sum_rep + exposure_sum_e1)``, never a
month-weighted average of the two ratios.  Pooling ratios is invalid when their turnover
denominators differ; the gross return and the exposure are combined first.

Usage
-----
``python scripts/04_extend.py costs [--cohorts-root DIR] [--start YYYY-MM]
[--end YYYY-MM] [--label NAME]``; the default is the replication's cache,
1963-07..2002-12, label ``replication``.  Outputs go to
``results/extension/costs/{tables,figures}``.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import pickle
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numba
import numpy as np
import pandas as pd

from project.data import PROCESSED_DIR, RAW_DAILY_DIR, trading_calendar
from project.evaluation import summary_stats
from project.extension import ext_config, manifest, results_dir
from project.node_limits import MAX_CORES, cap_workers
from project.paths import REPLICATION_DIR, ROOT
from project.table7 import strategy_series

# --------------------------------------------------------------------------------------
# Conventions
# --------------------------------------------------------------------------------------
#: Scenario order of the proposal's table.
SCENARIOS = ("S0", "S1", "S2", "S3")
#: Execution convention of each scenario: S0 trades on the signal day, the rest wait a day.
SCENARIO_WAIT = {"S0": 0, "S1": 1, "S2": 1, "S3": 1}
#: Portfolios and capitals the replication reports (``project.evaluation.PORTFOLIOS``).
PORTFOLIOS = ("top5", "top20", "101-120", "all")
CAPITALS = ("committed", "employed")
#: Pair ranks of each portfolio; ``None`` is every pair.
PORTFOLIO_RANKS: dict[str, range | None] = {
    "top5": range(1, 6),
    "top20": range(1, 21),
    "101-120": range(101, 121),
    "all": None,
}
#: Cost components, in the order S2 and S3 add them.
COMPONENTS = ("spread", "commission", "borrow")
#: The three spread estimators, in the order the config names them.
SPREAD_SOURCES = ("crsp_quoted", "corwin_schultz", "roll")
#: A quoted spread is usable only under this fraction of the midpoint.
MAX_QUOTE_SPREAD = 0.5
#: ``3 - 2 sqrt(2)``: the constant of the Corwin-Schultz (2012) estimator.
_CS_K = 3.0 - 2.0 * np.sqrt(2.0)
#: Return pairs the Roll estimator needs over the formation window.
MIN_ROLL_OBS = 20
#: Newey-West lags of the t-statistics (the paper's six).
DEFAULT_NW_LAGS = 6
#: Months per year, for the annualised Sharpe ratio of a monthly series.
MONTHS_PER_YEAR = 12
#: Days of trading calendar read before the window, so day 0 has a ``t-1``.
_LOOKBACK_DAYS = 20
#: A cohort directory is ``YYYY-MM``.
_COHORT_DIR = re.compile(r"\d{4}-\d{2}\Z")
#: Cohorts per shard file, as in ``runner`` and ``ml``: small shards surface a failure early.
SHARD_COHORTS = 12
#: Trade-log columns the cache writes (``project.models.TRADE_COLUMNS``).
TRADE_COLUMNS = ("rank", "open_date", "close_date", "reason", "long_permno",
                 "short_permno", "payoff", "open_day", "close_day")


# --------------------------------------------------------------------------------------
# Commissions
# --------------------------------------------------------------------------------------
def _month_bounds(label: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    """First and last day of a ``YYYY-MM`` config label."""
    period = pd.Period(str(label), freq="M")
    return period.start_time.normalize(), period.end_time.normalize()


def commission_one_way_bp(dates, schedule: dict) -> np.ndarray:
    """One-way commission in basis points for each trade date.

    ``schedule`` is the ``commission_one_way_bp`` config block: ``fixed_bp`` through the
    last day of ``fixed_until``; a straight line from ``fixed_bp`` on the first day after
    it down to ``linear_to_bp`` on the last day of ``linear_to_date``; ``after_bp`` from
    the next day on.  The interpolation is on calendar days, so 1975-05-01 is 70 bp,
    2002-12-31 is 10 bp and 2003-01-02 is 5 bp.
    """
    index = pd.DatetimeIndex(pd.to_datetime(list(np.atleast_1d(dates)))).normalize()
    fixed_bp = float(schedule["fixed_bp"])
    linear_to_bp = float(schedule["linear_to_bp"])
    after_bp = float(schedule["after_bp"])
    _, fixed_end = _month_bounds(schedule["fixed_until"])
    linear_start = fixed_end + pd.DateOffset(days=1)
    _, linear_end = _month_bounds(schedule["linear_to_date"])
    span = float((linear_end - linear_start).days)
    if span > 0:
        elapsed = np.asarray((index - linear_start).days, dtype=float)
        fraction = np.clip(elapsed / span, 0.0, 1.0)
    else:  # pragma: no cover - a degenerate schedule, kept total
        fraction = np.ones(len(index))
    linear = fixed_bp + (linear_to_bp - fixed_bp) * fraction
    return np.where(
        index <= fixed_end, fixed_bp, np.where(index <= linear_end, linear, after_bp)
    ).astype(float)


# --------------------------------------------------------------------------------------
# Spread estimators
# --------------------------------------------------------------------------------------
def quoted_spread(bid, ask, max_spread: float = MAX_QUOTE_SPREAD) -> np.ndarray:
    """CRSP closing quoted spread over the midpoint; NaN where the quote is unusable.

    A quote is used when ``0 < bid < ask`` and ``(ask - bid) / midpoint < max_spread``.
    CRSP's missing markers (0, negative, or absent) fail the positivity test, and a
    spread of 50% or more is a stale or crossed quote rather than a cost a $1 trade
    would pay.
    """
    bid = np.asarray(bid, dtype=float)
    ask = np.asarray(ask, dtype=float)
    midpoint = 0.5 * (bid + ask)
    with np.errstate(invalid="ignore", divide="ignore"):
        spread = (ask - bid) / midpoint
    ok = (
        np.isfinite(bid)
        & np.isfinite(ask)
        & (bid > 0.0)
        & (ask > bid)
        & np.isfinite(spread)
        & (spread < max_spread)
    )
    return np.where(ok, spread, np.nan)



@numba.njit(cache=True, error_model="numpy")
def _corwin_schultz_kernel(high, low, out):
    """Scalar Corwin-Schultz estimates in the reference formula's operation order."""
    for t in range(high.shape[0]):
        for j in range(high.shape[1]):
            h = high[t, j]
            lo = low[t, j]
            usable = (np.isfinite(h) and np.isfinite(lo) and h > 0.0 and lo > 0.0
                      and h >= lo)
            if not usable:
                out[t, j] = np.nan
                continue
            ph = high[t - 1, j] if t > 0 else np.nan
            pl = low[t - 1, j] if t > 0 else np.nan
            prev_usable = (np.isfinite(ph) and np.isfinite(pl) and ph > 0.0 and pl > 0.0
                           and ph >= pl)
            if not prev_usable:
                out[t, j] = np.nan
                continue
            beta = np.log(h / lo) ** 2 + np.log(ph / pl) ** 2
            gamma = np.log(max(h, ph) / min(lo, pl)) ** 2
            alpha = (np.sqrt(2.0 * beta) - np.sqrt(beta)) / _CS_K - np.sqrt(gamma / _CS_K)
            clipped = min(50.0, max(-50.0, alpha))
            estimate = 2.0 * (np.exp(clipped) - 1.0) / (1.0 + np.exp(clipped))
            if alpha < 0.0:
                estimate = 0.0
            out[t, j] = estimate if np.isfinite(estimate) else np.nan


def corwin_schultz_spread(high, low) -> np.ndarray:
    """Corwin and Schultz (2012) two-day high-low spread, date-sorted along axis 0.

    Row ``t`` uses the highs and lows of rows ``t-1`` and ``t``, so an execution day's
    estimate never uses data after it.  Negative estimates are set to 0, as the authors
    recommend.  A row without both a high and a low is NaN, which lets the caller fall
    through to the next source.
    """
    high = np.asarray(high, dtype=float)
    low = np.asarray(low, dtype=float)
    if high.ndim == 1:
        high = high[:, None]
    if low.ndim == 1:
        low = low[:, None]
    if high.shape != low.shape:
        raise ValueError(f"high {high.shape} and low {low.shape} must have one shape")
    # exp(alpha) overflows only for absurd ranges, and the estimator is bounded by 2.
    out = np.empty_like(high, dtype=float)
    _corwin_schultz_kernel(np.ascontiguousarray(high), np.ascontiguousarray(low), out)
    return out


def roll_spread(returns) -> np.ndarray:
    """Roll (1984) spread per column: ``2 sqrt(-cov(r_t, r_{t-1}))``, 0 if cov >= 0.

    ``returns`` is (dates x stocks) over the formation window, date-sorted.  Missing
    returns count as no change, the engine's convention.  A column with fewer than
    :data:`MIN_ROLL_OBS` return pairs is NaN -- no estimate at all, which the caller
    records as ``none`` rather than as a zero spread.
    """
    values = np.asarray(returns, dtype=float)
    if values.ndim == 1:
        values = values[:, None]
    values = np.where(np.isfinite(values), values, 0.0)
    current, lagged = values[1:], values[:-1]
    pairs = current.shape[0]
    out = np.full(values.shape[1], np.nan)
    if pairs < MIN_ROLL_OBS:
        return out
    current = current - current.mean(axis=0)
    lagged = lagged - lagged.mean(axis=0)
    covariance = (current * lagged).sum(axis=0) / (pairs - 1)
    return 2.0 * np.sqrt(np.maximum(-covariance, 0.0))



@numba.njit(cache=True)
def _fill_dense_kernel(values, rows, cols, out):
    """Scatter a year's long column into its dense stock-day matrix."""
    for i in range(values.shape[0]):
        out[rows[i], cols[i]] = values[i]


def _dense_year_fast(frame_dates: np.ndarray, frame_permnos: np.ndarray,
                     year: int, columns: dict[str, np.ndarray]) -> dict:
    """Dense ``(trading day x permno)`` matrices using direct lookup tables."""
    frame_permnos = np.ascontiguousarray(frame_permnos)
    start_day = np.datetime64(pd.Timestamp(year=year, month=1, day=1).date()).astype("datetime64[D]").astype(np.int64)
    day_numbers = frame_dates.astype("datetime64[D]").astype(np.int64) - start_day
    dates = trading_calendar(pd.Timestamp(year=year, month=1, day=1).date(),
                             pd.Timestamp(year=year, month=12, day=31).date()).to_numpy()
    day_lookup = np.full(367, -1, dtype=np.int64)
    day_lookup[dates.astype("datetime64[D]").astype(np.int64) - start_day] = np.arange(len(dates), dtype=np.int64)
    if len(day_numbers) == 0 or day_numbers.min() < 0 or day_numbers.max() >= len(day_lookup):
        raise ValueError(f"panel year {year}: date outside its calendar year")
    rows = day_lookup[day_numbers]
    if len(rows) and rows.min() < 0:
        raise ValueError(f"panel year {year}: non-trading date in a cached panel")
    max_permno = int(frame_permnos.max(initial=-1))
    if max_permno < 0 or max_permno > 1_000_000:
        raise ValueError(f"panel year {year}: invalid permno range")
    present = np.zeros(max_permno + 1, dtype=np.bool_)
    present[frame_permnos] = True
    permnos = np.flatnonzero(present)
    permno_lookup = np.full(max_permno + 1, -1, dtype=np.int64)
    permno_lookup[permnos] = np.arange(len(permnos), dtype=np.int64)
    cols = permno_lookup[frame_permnos]
    out = {"dates": dates, "permnos": permnos}
    for column, values in columns.items():
        wide = np.full((len(dates), len(permnos)), np.nan, dtype=np.float64)
        _fill_dense_kernel(np.ascontiguousarray(values, dtype=np.float64), rows, cols, wide)
        out[column] = wide
    return out



@numba.njit(cache=True)
def _copy_dense_slice_kernel(source, out, source_rows, source_cols, dest_rows, dest_cols):
    """Copy a reindexed stock-day block without a temporary advanced-index array."""
    for i in range(len(source_rows)):
        for j in range(len(source_cols)):
            out[dest_rows[i], dest_cols[j]] = source[source_rows[i], source_cols[j]]


def _slice_dense_years(cached_years: list[dict], calendar, permnos, column: str) -> np.ndarray:
    """Reindex dense year matrices on ``calendar x permnos`` without a long frame."""
    calendar64 = pd.DatetimeIndex(calendar).to_numpy()
    wanted = np.asarray(permnos)
    out = np.full((len(calendar64), len(wanted)), np.nan, dtype=np.float64)
    if len(calendar64) == 0 or len(wanted) == 0:
        return out
    for wide in cached_years:
        dates = wide["dates"]
        if dates[-1] < calendar64[0] or dates[0] > calendar64[-1]:
            continue
        lo = np.searchsorted(dates, calendar64[0], side="left")
        hi = np.searchsorted(dates, calendar64[-1], side="right")
        if lo >= hi:
            continue
        source_dates = dates[lo:hi]
        cal_pos = np.searchsorted(calendar64, source_dates)
        ok = cal_pos < len(calendar64)
        source_rows = lo + np.flatnonzero(ok)
        cal_pos = cal_pos[ok]
        if len(cal_pos) == 0:
            continue
        source_cols_all = np.searchsorted(wide["permnos"], wanted)
        in_range = source_cols_all < len(wide["permnos"])
        col_ok = np.zeros(len(wanted), dtype=bool)
        col_ok[in_range] = wide["permnos"][source_cols_all[in_range]] == wanted[in_range]
        if not col_ok.any():
            continue
        dest_cols = np.flatnonzero(col_ok)
        source_cols = source_cols_all[col_ok]
        _copy_dense_slice_kernel(wide[column], out, source_rows, source_cols, cal_pos, dest_cols)
    return out



@numba.njit(cache=True)
def _quote_extract_kernel(date_days, starts, ends, permno_pos, wanted_pos,
                          day_lookup, prc, bid, ask, high, low,
                          out_high, out_low, out_bid, out_ask):
    """Extract quote columns from permno-major year storage."""
    for j in range(len(wanted_pos)):
        pos = wanted_pos[j]
        if pos < 0:
            continue
        start = starts[pos]
        end = ends[pos]
        for i in range(start, end):
            day = date_days[i]
            if day >= 0 and day < len(day_lookup):
                row = day_lookup[day]
                if row >= 0:
                    out_high[row, j] = high[i]
                    out_low[row, j] = low[i]
                    out_bid[row, j] = bid[i]
                    out_ask[row, j] = ask[i]


def _quote_year_index(columns: dict[str, np.ndarray]) -> dict:
    """Permno-major row ranges and arrays of one raw quote year."""
    permnos = np.ascontiguousarray(columns["permno"], dtype=np.int64)
    if len(permnos) == 0:
        return {"permnos": permnos, "starts": permnos, "ends": permnos}
    if (permnos[1:] < permnos[:-1]).any():
        raise ValueError("raw quote year is not permno-major")
    change = np.flatnonzero(permnos[1:] != permnos[:-1]) + 1
    starts = np.concatenate(([0], change)).astype(np.int64)
    ends = np.concatenate((change, [len(permnos)])).astype(np.int64)
    unique = permnos[starts]
    max_permno = int(unique.max(initial=-1))
    lookup = np.full(max_permno + 1, -1, dtype=np.int64)
    lookup[unique] = np.arange(len(unique), dtype=np.int64)
    raw_dates = columns["date"]
    dates = (raw_dates.astype("datetime64[D]").astype(np.int64)
             if raw_dates.dtype.kind == "M" else raw_dates.astype(np.int64))
    date_days = np.ascontiguousarray(dates)
    return {
        "permnos": unique, "starts": starts, "ends": ends, "lookup": lookup,
        "date_days": date_days,
        # Rows are permno-major, not globally date sorted: the first/last row cannot
        # bound the year.  These extrema are the overlap test's actual date range.
        "first_day": int(date_days.min()) if len(date_days) else 0,
        "last_day": int(date_days.max()) if len(date_days) else -1,
        "dlyprc": np.ascontiguousarray(columns["dlyprc"], dtype=np.float64),
        "dlybid": np.ascontiguousarray(columns["dlybid"], dtype=np.float64),
        "dlyask": np.ascontiguousarray(columns["dlyask"], dtype=np.float64),
        "dlyhigh": np.ascontiguousarray(columns["dlyhigh"], dtype=np.float64),
        "dlylow": np.ascontiguousarray(columns["dlylow"], dtype=np.float64),
    }


def _slice_quote_years(indexed_years: list[dict], calendar, permnos) -> dict[str, np.ndarray]:
    """Wide high/low/bid/ask matrices direct from permno-major quote years."""
    calendar_days = pd.DatetimeIndex(calendar).to_numpy().astype("datetime64[D]").astype(np.int64)
    wanted = np.asarray(permnos, dtype=np.int64)
    shape = (len(calendar_days), len(wanted))
    out = {name: np.full(shape, np.nan) for name in ("dlyhigh", "dlylow", "dlybid", "dlyask")}
    if not len(calendar_days) or not len(wanted):
        return out
    lo_day = int(calendar_days[0])
    span = int(calendar_days[-1] - calendar_days[0] + 1)
    base_lookup = np.full(span + 2, -1, dtype=np.int64)
    base_lookup[calendar_days - lo_day] = np.arange(len(calendar_days), dtype=np.int64)
    for indexed in indexed_years:
        if len(indexed["date_days"]) == 0:
            continue
        first = int(indexed["first_day"])
        last = int(indexed["last_day"])
        if last < lo_day or first > calendar_days[-1]:
            continue
        # Rebase dates at the first requested day; out-of-window rows are skipped by
        # the kernel's bounds check before the lookup is read.
        rebased = indexed["date_days"] - lo_day
        max_day = int(rebased.max()) + 2 if len(rebased) else 1
        direct = np.full(max_day + 1, -1, dtype=np.int64)
        valid = (rebased >= 0) & (rebased < span)
        direct[rebased[valid]] = base_lookup[rebased[valid]]
        wanted_pos = indexed["lookup"][wanted] if int(wanted.max(initial=-1)) < len(indexed["lookup"]) else np.full(len(wanted), -1, dtype=np.int64)
        if int(wanted.max(initial=-1)) >= len(indexed["lookup"]):
            in_range = wanted < len(indexed["lookup"])
            wanted_pos = np.full(len(wanted), -1, dtype=np.int64)
            candidates = np.flatnonzero(in_range)
            wanted_pos[candidates] = indexed["lookup"][wanted[candidates]]
        _quote_extract_kernel(
            rebased, indexed["starts"], indexed["ends"], indexed["lookup"], wanted_pos,
            direct, indexed["dlyprc"], indexed["dlybid"], indexed["dlyask"],
            indexed["dlyhigh"], indexed["dlylow"],
            out["dlyhigh"], out["dlylow"], out["dlybid"], out["dlyask"],
        )
    return out

# --------------------------------------------------------------------------------------
# Panel access
# --------------------------------------------------------------------------------------
_COST_PANEL_DIR = PROCESSED_DIR.parents[1] / "cost_panels"


#: Layout version of the memory-mapped arrays and their metadata.  Bump it when the
#: array names, dtypes, axis meanings or transformation contract change.
_COST_PANEL_LAYOUT_VERSION = 1


def _panel_cache_manifest(source: Path, layout: str) -> dict:
    """The exact provenance contract under which one derived panel may be reused."""
    from importlib.metadata import version

    source_identity = manifest.file_identity(source)
    code = manifest.code_identity(["project.extension.costs"])
    array_layout = {"version": _COST_PANEL_LAYOUT_VERSION}
    runtime = {
        "python": ".".join(str(part) for part in sys.version_info[:3]),
        "numba": numba.__version__,
        "numpy": np.__version__,
        "pandas": pd.__version__,
        "pyarrow": version("pyarrow"),
    }
    wanted = manifest.build(
        f"cost-panel-{layout}",
        source=source_identity,
        code=code,
        layout=array_layout,
        runtime=runtime,
    )
    # The manifest machine compares the digests above.  Keep the underlying identities
    # beside them as well so a research artifact remains auditable without reversing a
    # digest or trusting an external log.
    wanted["provenance"] = {
        "source": source_identity,
        "code": code,
        "layout": array_layout,
        "runtime": runtime,
    }
    return wanted


def _panel_cache_valid(directory: Path, source: Path, layout: str) -> bool:
    """Whether a memory-mapped panel cache exactly matches source, code and layout.

    The source identity is the extension manifest machinery's full-content sha256, not
    metadata: a same-size edit with a restored mtime must not resurrect stale arrays.
    The manifest also pins this module's source and the array layout/runtime contract.
    """
    try:
        return manifest.is_current(directory / "source.json", _panel_cache_manifest(source, layout))
    except (OSError, ValueError):
        return False


def _write_panel_cache(directory: Path, source: Path, arrays: dict[str, np.ndarray],
                       layout: str) -> None:
    """Atomically write one year's arrays as individually memory-mappable ``.npy`` files."""
    import fcntl

    directory.parent.mkdir(parents=True, exist_ok=True)
    lock_path = directory.parent / f".{directory.name}.lock"
    with lock_path.open("w") as lock_handle:
        fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX)
        # Another shard may have built the same boundary year while this one read its
        # source parquet.  In that common case there is nothing left to write.
        if _panel_cache_valid(directory, source, layout):
            return
        tmp = Path(tempfile.mkdtemp(prefix=f".{directory.name}-", dir=directory.parent))
        try:
            for name, array in arrays.items():
                with (tmp / f"{name}.npy").open("wb") as handle:
                    np.save(handle, array)
            manifest.write(tmp / "source.json", _panel_cache_manifest(source, layout))
            if directory.exists():
                shutil.rmtree(directory)
            os.replace(tmp, directory)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise


def _mmap_panel_arrays(directory: Path, names: tuple[str, ...]) -> dict[str, np.ndarray]:
    """Read-only memory maps of one cached panel; no array payload copy or decompression."""
    return {
        name: np.load(directory / f"{name}.npy", mmap_mode="r", allow_pickle=False)
        for name in names
    }


_QUOTE_COLUMNS = ["permno", "date", "dlyprc", "dlybid", "dlyask", "dlyhigh", "dlylow"]
_QUOTE_RAW_COLUMNS = ["permno", "dlycaldt", "dlyprc", "dlybid", "dlyask", "dlyhigh", "dlylow"]
# Consecutive cohorts share almost all of their roughly fifteen-month quote window.
# Three years are the most such a window can touch; this is per shard worker.
_QUOTE_YEAR_CACHE: OrderedDict[tuple, tuple] = OrderedDict()
_QUOTE_YEAR_CACHE_SIZE = 3


def _empty_quote_frame() -> pd.DataFrame:
    """An empty quote frame with the scan implementation's output dtypes."""
    return pd.DataFrame({
        "permno": pd.Series(dtype="int64"),
        "date": pd.Series(dtype="datetime64[ns]"),
        "dlyprc": pd.Series(dtype="float64"),
        "dlybid": pd.Series(dtype="float64"),
        "dlyask": pd.Series(dtype="float64"),
        "dlyhigh": pd.Series(dtype="float64"),
        "dlylow": pd.Series(dtype="float64"),
    })


def _permno_major(columns: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """The year's rows ordered by ``(permno, date)``, as :func:`_quote_year_index` needs.

    The WRDS download is ``SELECT DISTINCT`` with no ``ORDER BY``, so the server
    decides the row order: one pull can come back permno-major and the next in
    another order.  The values are the same either way; only their order is fixed
    here.  A year already in order is returned unchanged.
    """
    permnos = columns["permno"]
    if len(permnos) < 2:
        return columns
    dates = columns["date"]
    if not (permnos[1:] < permnos[:-1]).any():
        same = permnos[1:] == permnos[:-1]
        if not (same & (dates[1:] < dates[:-1])).any():
            return columns
    order = np.lexsort((dates, permnos))
    return {name: np.ascontiguousarray(values[order]) for name, values in columns.items()}


def _quote_year_frame(path: Path, year: int) -> tuple:
    """One raw year's quote columns, cached as memory-mapped NumPy arrays."""
    stat = path.stat()
    key = (str(path.resolve()), year, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino)
    hit = _QUOTE_YEAR_CACHE.get(key)
    if hit is not None:
        _QUOTE_YEAR_CACHE.move_to_end(key)
        return hit

    cache_dir = _COST_PANEL_DIR / "quotes" / str(year)
    names = ("permno", "date", "dlyprc", "dlybid", "dlyask", "dlyhigh", "dlylow")
    if _panel_cache_valid(cache_dir, path, "quotes"):
        columns = _mmap_panel_arrays(cache_dir, names)
    else:
        import pyarrow.parquet as pq

        table = pq.read_table(path, columns=_QUOTE_RAW_COLUMNS)

        def column(name: str) -> np.ndarray:
            return np.ascontiguousarray(table[name].combine_chunks().to_numpy(zero_copy_only=False))

        date = column("dlycaldt").astype("datetime64[D]").astype(np.int64)
        columns = {
            "permno": column("permno"), "date": date,
            "dlyprc": column("dlyprc"), "dlybid": column("dlybid"),
            "dlyask": column("dlyask"), "dlyhigh": column("dlyhigh"),
            "dlylow": column("dlylow"),
        }
        columns = _permno_major(columns)
        try:
            _write_panel_cache(cache_dir, path, columns, "quotes")
            columns = _mmap_panel_arrays(cache_dir, names)
        except OSError:
            # Cache generation must never make the cost run fail; uncached arrays are exact.
            pass

    cached = (None, _quote_year_index(columns))
    for stale_key in [k for k in _QUOTE_YEAR_CACHE if k[:2] == key[:2]]:
        _QUOTE_YEAR_CACHE.pop(stale_key, None)
    _QUOTE_YEAR_CACHE[key] = cached
    while len(_QUOTE_YEAR_CACHE) > _QUOTE_YEAR_CACHE_SIZE:
        _QUOTE_YEAR_CACHE.popitem(last=False)
    return cached


def read_quotes(start, end, permnos) -> pd.DataFrame:
    """CRSP quote and range columns for ``permnos`` over ``[start, end]``.

    Only the years the window touches are opened.  Their seven columns are cached
    per worker because adjacent monthly cohorts re-read almost the same window.
    """
    wanted = pd.Index(sorted({int(p) for p in permnos}))
    start_ts, end_ts = pd.Timestamp(start), pd.Timestamp(end)
    files = [
        RAW_DAILY_DIR / f"{year}.parquet"
        for year in range(start_ts.year, end_ts.year + 1)
    ]
    files = [path for path in files if path.exists()]
    if wanted.empty or not files:
        return _empty_quote_frame()
    pieces = []
    start_day = np.datetime64(start_ts.date()).astype("datetime64[D]").astype(np.int64)
    end_day = np.datetime64(end_ts.date()).astype("datetime64[D]").astype(np.int64)
    for path in files:
        _frame, indexed = _quote_year_frame(path, int(path.stem))
        row_permnos = np.repeat(indexed["permnos"], indexed["ends"] - indexed["starts"])
        keep = (
            np.isin(row_permnos, wanted.to_numpy(np.int64))
            & (indexed["date_days"] >= start_day)
            & (indexed["date_days"] <= end_day)
        )
        rows = np.flatnonzero(keep)
        if len(rows):
            pieces.append(pd.DataFrame({
                "permno": row_permnos[rows],
                "date": indexed["date_days"][rows].astype("datetime64[D]").astype("datetime64[ns]"),
                "dlyprc": indexed["dlyprc"][rows],
                "dlybid": indexed["dlybid"][rows],
                "dlyask": indexed["dlyask"][rows],
                "dlyhigh": indexed["dlyhigh"][rows],
                "dlylow": indexed["dlylow"][rows],
            }))
    if not pieces:
        return _empty_quote_frame()
    return pd.concat(pieces, ignore_index=True, copy=False)


_RETURN_COLUMNS = ["permno", "date", "ret"]
_RETURN_YEAR_CACHE: OrderedDict[tuple, tuple] = OrderedDict()
_RETURN_YEAR_CACHE_SIZE = 3


def _return_year_frame(year: int) -> tuple:
    """One processed year's dense return matrix as a memory-mapped cache."""
    path = PROCESSED_DIR / f"{year}.parquet"
    stat = path.stat()
    key = (str(path.resolve()), year, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino)
    hit = _RETURN_YEAR_CACHE.get(key)
    if hit is not None:
        _RETURN_YEAR_CACHE.move_to_end(key)
        return hit

    cache_dir = _COST_PANEL_DIR / "returns" / str(year)
    names = ("dates", "permnos", "ret")
    if _panel_cache_valid(cache_dir, path, "returns"):
        arrays = _mmap_panel_arrays(cache_dir, names)
        dense = {"dates": arrays["dates"], "permnos": arrays["permnos"], "ret": arrays["ret"]}
    else:
        import pyarrow.parquet as pq

        table = pq.read_table(path, columns=_RETURN_COLUMNS)

        def column(name: str) -> np.ndarray:
            return np.ascontiguousarray(table[name].combine_chunks().to_numpy(zero_copy_only=False))

        dense = _dense_year_fast(column("date"), column("permno"), year, {"ret": column("ret")})
        try:
            _write_panel_cache(cache_dir, path, {
                "dates": dense["dates"], "permnos": dense["permnos"], "ret": dense["ret"]
            }, "returns")
            arrays = _mmap_panel_arrays(cache_dir, names)
            dense = {"dates": arrays["dates"], "permnos": arrays["permnos"], "ret": arrays["ret"]}
        except OSError:
            pass

    cached = (None, dense)
    for stale_key in [k for k in _RETURN_YEAR_CACHE if k[:2] == key[:2]]:
        _RETURN_YEAR_CACHE.pop(stale_key, None)
    _RETURN_YEAR_CACHE[key] = cached
    while len(_RETURN_YEAR_CACHE) > _RETURN_YEAR_CACHE_SIZE:
        _RETURN_YEAR_CACHE.popitem(last=False)
    return cached


def read_returns(start, end, permnos) -> pd.DataFrame:
    """The engine's own daily returns for ``permnos`` over ``[start, end]``.

    ``project.data.load_daily`` on the processed panel: the same ``ret`` column
    ``simulate_cohort`` reads, with the permno pushdown filter.
    """
    start_ts, end_ts = pd.Timestamp(start), pd.Timestamp(end)
    wanted = pd.Index(sorted({int(p) for p in permnos}))
    if wanted.empty:
        return pd.DataFrame(columns=_RETURN_COLUMNS)
    pieces = []
    for year in range(start_ts.year, end_ts.year + 1):
        path = PROCESSED_DIR / f"{year}.parquet"
        if not path.exists():
            continue
        import pyarrow.parquet as pq

        frame = pq.read_table(path, columns=_RETURN_COLUMNS).to_pandas(self_destruct=True)
        frame["date"] = frame["date"].astype("datetime64[ns]")
        rows = frame.loc[
            frame["permno"].isin(wanted)
            & frame["date"].between(start_ts, end_ts, inclusive="both")
        ]
        if not rows.empty:
            pieces.append(rows)
    if not pieces:
        return pd.DataFrame(columns=_RETURN_COLUMNS)
    return pd.concat(pieces, ignore_index=True, copy=False)


# Panel accessor identity is a deliberate test seam.  Production uses the dense yearly
# caches below; monkeypatched accessors switch cohort construction back to the exact
# long-frame reference path.
_DEFAULT_READ_RETURNS = read_returns
_DEFAULT_READ_QUOTES = read_quotes


# --------------------------------------------------------------------------------------
# Spread panel
# --------------------------------------------------------------------------------------
def _wide(frame: pd.DataFrame, dates, permnos, column: str) -> np.ndarray:
    """``frame`` as a (len(dates) x len(permnos)) float array, NaN where absent."""
    dates = pd.DatetimeIndex(dates)
    permnos = list(permnos)
    wide = np.full((len(dates), len(permnos)), np.nan)
    if frame.empty:
        return wide
    rows = dates.get_indexer(frame["date"])
    cols = pd.Index(permnos).get_indexer(frame["permno"])
    keep = (rows >= 0) & (cols >= 0)
    wide[rows[keep], cols[keep]] = frame[column].to_numpy(dtype=float)[keep]
    return wide



def spread_panel_arrays(high: np.ndarray, low: np.ndarray, bid: np.ndarray,
                        ask: np.ndarray, formation: np.ndarray, dates, permnos,
                        sources=SPREAD_SOURCES) -> tuple[np.ndarray, np.ndarray]:
    """``spread_panel`` estimator combination from already-wide inputs."""
    unknown = [name for name in sources if name not in SPREAD_SOURCES]
    if unknown:
        raise ValueError(f"unknown spread sources {unknown}; known: {SPREAD_SOURCES}")
    shape = (len(pd.DatetimeIndex(dates)), len(permnos))
    roll = roll_spread(formation) if formation.size else np.full(len(permnos), np.nan)
    estimates = {
        "crsp_quoted": quoted_spread(bid, ask),
        "corwin_schultz": corwin_schultz_spread(high, low),
        "roll": np.broadcast_to(roll, shape),
    }
    spread = np.zeros(shape)
    source = np.full(shape, -1, dtype=np.int8)
    for name in sources:
        value = estimates[name]
        take = (source < 0) & np.isfinite(value)
        spread[take] = value[take]
        source[take] = SPREAD_SOURCES.index(name)
    return spread, source


def spread_panel(quotes: pd.DataFrame, formation_returns: pd.DataFrame, dates,
                 permnos, sources=SPREAD_SOURCES, formation_dates=None
                 ) -> tuple[np.ndarray, np.ndarray]:
    """Spread per stock and day, and which source produced it.

    ``dates`` must start at least one trading day before the first day whose spread is
    needed (the Corwin-Schultz estimator reads ``t-1``); callers slice the leading rows
    off afterwards.  ``sources`` is the config's ``spread_sources`` order, restricted to
    the estimators this module implements; an unknown name raises.
    ``formation_dates`` (default: the returns' own dates) aligns the Roll estimator's
    ``(r_t, r_{t-1})`` pairs on the formation calendar, so a stock-day missing from the
    panel counts as no change instead of shifting the lags.

    Returns ``(spread, source)``: a (days x stocks) float array of spreads as a fraction
    of the midpoint, and an int8 array of the same shape indexing
    :data:`SPREAD_SOURCES`, ``-1`` for ``none`` (a stock-day with no usable estimate and
    so a zero cost).
    """
    unknown = [name for name in sources if name not in SPREAD_SOURCES]
    if unknown:
        raise ValueError(f"unknown spread sources {unknown}; known: {SPREAD_SOURCES}")
    dates = pd.DatetimeIndex(dates)
    permnos = [int(p) for p in permnos]
    shape = (len(dates), len(permnos))

    if quotes.empty:
        high = low = bid = ask = np.full(shape, np.nan)
    else:
        high = _wide(quotes, dates, permnos, "dlyhigh")
        low = _wide(quotes, dates, permnos, "dlylow")
        bid = _wide(quotes, dates, permnos, "dlybid")
        ask = _wide(quotes, dates, permnos, "dlyask")

    if formation_returns.empty:
        roll = np.full(len(permnos), np.nan)
    else:
        formation = formation_returns.pivot(index="date", columns="permno", values="ret")
        if formation_dates is not None:
            formation = formation.reindex(index=pd.DatetimeIndex(formation_dates))
        roll = roll_spread(formation.reindex(columns=permnos).to_numpy(float))

    estimates = {
        "crsp_quoted": quoted_spread(bid, ask),
        "corwin_schultz": corwin_schultz_spread(high, low),
        "roll": np.broadcast_to(roll, shape),
    }
    spread = np.zeros(shape)
    source = np.full(shape, -1, dtype=np.int8)
    for name in sources:
        value = estimates[name]
        take = (source < 0) & np.isfinite(value)
        spread[take] = value[take]
        source[take] = SPREAD_SOURCES.index(name)
    return spread, source


# --------------------------------------------------------------------------------------
# Costs of one cohort's trades
# --------------------------------------------------------------------------------------
def reported_portfolios(n_pairs: int) -> tuple[str, ...]:
    """The portfolios the engine reports for a selection that kept ``n_pairs`` pairs.

    The runner's rule (``runner._portfolio_ranks``): a ranked portfolio is reported only
    when the selection kept at least as many pairs as the portfolio's largest rank (5, 20,
    120); ``all`` is reported whenever there is a pair.  A 12-pair selection therefore has
    no ``top20``, and a 102-pair one has no ``101-120``: a partial portfolio would not be
    comparable with the same portfolio under another method, and the engine writes no row
    for it.
    """
    return tuple(
        name for name in PORTFOLIOS
        if n_pairs > 0 and (PORTFOLIO_RANKS[name] is None
                            or n_pairs >= max(PORTFOLIO_RANKS[name]))
    )


def selected_counts(n_pairs: int) -> dict[str, int]:
    """Number of pairs each portfolio selects: the engine's committed denominator ``N``.

    A portfolio the cohort does not report (:func:`reported_portfolios`) counts 0, so the
    per-portfolio outputs skip it instead of building a partial portfolio.
    """
    reported = set(reported_portfolios(n_pairs))
    counts = {}
    for name in PORTFOLIOS:
        wanted = PORTFOLIO_RANKS[name]
        if name not in reported:
            counts[name] = 0
        else:
            counts[name] = n_pairs if wanted is None else sum(1 for r in wanted if r <= n_pairs)
    return counts


def portfolio_masks(ranks, n_pairs: int | None = None) -> dict[str, np.ndarray]:
    """Bool mask over trades for each portfolio the cohort reports.

    ``n_pairs`` is the selection's pair count, not the number of trades: a cohort can open
    fewer trades than it selected.  When it is given, a portfolio the cohort does not
    report (:func:`reported_portfolios`) gets an empty mask, so every output built from
    the masks drops it.  When it is omitted the masks are purely rank-based; a caller that
    knows the selection's size passes it.
    """
    ranks = np.asarray(ranks, dtype=np.int64)
    reported = None if n_pairs is None else set(reported_portfolios(n_pairs))
    masks = {}
    for name in PORTFOLIOS:
        wanted = PORTFOLIO_RANKS[name]
        if reported is not None and name not in reported:
            masks[name] = np.zeros(len(ranks), dtype=bool)
        elif wanted is None:
            masks[name] = np.ones(len(ranks), dtype=bool)
        else:
            masks[name] = np.isin(ranks, np.asarray(list(wanted), dtype=np.int64))
    return masks


def _safe_ratio(numerator: np.ndarray, denominator: np.ndarray) -> np.ndarray:
    """``numerator / denominator``, 0 where the denominator is not positive."""
    out = np.zeros_like(numerator, dtype=float)
    good = denominator > 0
    out[good] = numerator[good] / denominator[good]
    return out


#: The per-trade-day dollar arrays of one cohort: both legs, split by component.
COST_KEYS = ("spread_long", "spread_short", "commission_long", "commission_short",
             "borrow_short")
#: The leg values :func:`book_paths` returns.
VALUE_KEYS = ("long_start", "long_end", "short_start", "short_end", "short_position_start")


@numba.njit(cache=True, error_model="numpy")
def _book_paths_kernel(open_day, close_day, long_col, short_col, returns,
                       long_start, long_end, short_start, short_end, position):
    """Fill the five per-trade value arrays in the reference recurrence's order.

    Each trade's path is independent and short (one six-month cohort at most), but
    the Python loop used to pay interpreter and small-array overhead for every
    trade-day.  The scalar operations here are deliberately the same ones, in the
    same order, so the reconstructed payoffs stay bit-identical.
    """
    n_trades = open_day.shape[0]
    for k in range(n_trades):
        long_value = 1.0
        short_value = 1.0
        position_value = 1.0
        for t in range(open_day[k] + 1, close_day[k] + 1):
            rl = returns[t, long_col[k]]
            rs = returns[t, short_col[k]]
            if not np.isfinite(rl):
                rl = 0.0
            if not np.isfinite(rs):
                rs = 0.0
            long_start[k, t] = long_value
            short_start[k, t] = short_value
            position[k, t] = position_value
            long_value *= 1.0 + rl
            short_value *= 1.0 + rs
            long_end[k, t] = long_value
            short_end[k, t] = short_value
            q = position_value * (1.0 - rs)
            position_value = max(0.0, q)


def book_paths(trades: pd.DataFrame, returns: np.ndarray, n_days: int) -> dict[str, np.ndarray]:
    """The engine's per-trade leg values on every day of the trading calendar.

    Trade ``k`` is on the book on the days ``open_day < t <= close_day``.  Its
    start-of-day values on day ``t`` are ``L[k, t-1]`` (long), ``S[k, t-1]`` (the shorted
    stock's buy-and-hold value) and ``Q[k, t-1]`` (the short position's own value,
    ``Q <- max(Q (1 - r_short), 0)``); all are 1 on its first day on the book and 0 on
    every other day.  ``long_end`` / ``short_end`` are ``L[k, t]`` / ``S[k, t]``.

    ``returns`` is the (days x stocks) panel with missing values already set to 0, as
    ``project.models.simulate_cohort`` does.  Every trade must hold at least one day
    (``close_day - open_day >= 1``); a cache that does not raises.
    """
    n_trades = len(trades)
    shape = (n_trades, n_days)
    if n_trades == 0:
        return {key: np.zeros(shape) for key in VALUE_KEYS}
    open_day = trades["open_day"].to_numpy(np.int64)
    close_day = trades["close_day"].to_numpy(np.int64)
    long_col = trades["long_col"].to_numpy(np.int64)
    short_col = trades["short_col"].to_numpy(np.int64)
    held = close_day - open_day
    if np.any(held < 1):
        bad = np.flatnonzero(held < 1)[:5]
        raise ValueError(
            "every trade must hold at least one day (close_day - open_day >= 1); "
            f"trades {bad.tolist()} hold {held[bad].tolist()}"
        )
    if open_day.min() < 0 or close_day.max() >= n_days:
        raise ValueError("open_day/close_day fall outside the trading calendar")
    values = {key: np.zeros(shape) for key in VALUE_KEYS}
    _book_paths_kernel(
        open_day, close_day, long_col, short_col, np.asarray(returns, dtype=float),
        values["long_start"], values["long_end"], values["short_start"],
        values["short_end"], values["short_position_start"],
    )
    return values


def _accrual_days(cal, n_days: int) -> tuple[np.ndarray, list[tuple[pd.Timestamp, int, float]]]:
    """Split each borrow interval ``(cal[t-1], cal[t]]`` at calendar month ends.

    Returns ``(same_month, extras)``.  ``same_month[t]`` is the number of calendar days
    of the interval that fall in the month of ``cal[t]``: they are charged on day ``t``,
    as before.  ``extras`` has one ``(month_end, t, days)`` for every earlier month the
    interval touches, in date order: ``days`` calendar days, dated the last calendar day
    of that month, charged on the same value and for the same trades as day ``t``.

    ``cal`` is mandatory and must have one date per day of the arrays' day axis; a
    calendar of the wrong length raises.  Day 0 has no interval and keeps its one day.
    """
    index = pd.DatetimeIndex(cal)
    if len(index) != n_days:
        raise ValueError(f"calendar has {len(index)} days, expected {n_days}")
    same_month = np.ones(n_days, dtype=float)
    extras: list[tuple[pd.Timestamp, int, float]] = []
    for t in range(1, n_days):
        cursor = index[t - 1] + pd.Timedelta(1, unit="D")
        month = index[t].to_period("M")
        while cursor.to_period("M") < month:
            month_end = cursor.to_period("M").to_timestamp(how="end").normalize()
            extras.append((month_end, t, float((month_end - cursor).days + 1)))
            cursor = month_end + pd.Timedelta(1, unit="D")
        same_month[t] = float((index[t] - cursor).days + 1)
    return same_month, extras



def _cost_dollars(trades: pd.DataFrame, spread: np.ndarray, values: dict,
                  commission_bp, borrow_fee_bp_per_year: float,
                  borrow_fee_day_count: float, cal) -> tuple[dict[str, np.ndarray], dict]:
    """Per-trade-day cost dollars, split by leg and component, and the month-end accruals.

    Entry costs are charged on ``open_day + 1`` (the first day on the book) on $1 per
    leg; exit costs on ``close_day`` on the leg's close-of-day value; the borrow fee on
    every day the trade is on the book, on the shorted stock's start-of-day value times
    the calendar days of ``(cal[t-1], cal[t]]`` that fall in the month of ``cal[t]``.

    ``month_end`` holds the rest of the borrow: the interval's days in an earlier month,
    one record per month end, as ``date`` (the month's last calendar day), ``source_day``
    (the trading day ``t`` whose value and trades the accrual uses), ``days`` and
    ``dollars`` (``len(date) x len(trades)``).  ``cal`` is mandatory.
    """
    n_trades = len(trades)
    n_days = np.asarray(spread).shape[0]
    dollars = {key: np.zeros((n_trades, n_days)) for key in COST_KEYS}
    month_end = {
        "date": np.zeros(0, dtype="datetime64[ns]"),
        "source_day": np.zeros(0, dtype=np.int64),
        "days": np.zeros(0),
        "dollars": np.zeros((0, n_trades)),
    }
    same_month, extras = _accrual_days(cal, n_days)
    if n_trades == 0:
        return dollars, month_end
    open_day = trades["open_day"].to_numpy(np.int64)
    close_day = trades["close_day"].to_numpy(np.int64)
    long_col = trades["long_col"].to_numpy(np.int64)
    short_col = trades["short_col"].to_numpy(np.int64)
    rows = np.arange(n_trades)
    entry_day = open_day + 1
    commission = np.asarray(commission_bp, dtype=float) / 1e4
    half_spread = 0.5 * np.asarray(spread, dtype=float)

    # Entry: $1 per leg, on the first day the position is on the book.
    dollars["spread_long"][rows, entry_day] = half_spread[open_day, long_col]
    dollars["spread_short"][rows, entry_day] = half_spread[open_day, short_col]
    dollars["commission_long"][rows, entry_day] = commission[open_day]
    dollars["commission_short"][rows, entry_day] = commission[open_day]
    # Exit: the same rates on each leg's close-of-day value, on the close day.
    long_value = values["long_end"][rows, close_day]
    short_value = values["short_end"][rows, close_day]
    dollars["spread_long"][rows, close_day] += half_spread[close_day, long_col] * long_value
    dollars["spread_short"][rows, close_day] += half_spread[close_day, short_col] * short_value
    dollars["commission_long"][rows, close_day] += commission[close_day] * long_value
    dollars["commission_short"][rows, close_day] += commission[close_day] * short_value

    # Borrow: Actual/360 on the shorted stock's start-of-day value, over calendar days,
    # each calendar day charged to the month it falls in (#158).
    day_count = float(borrow_fee_day_count)
    if day_count <= 0:
        raise ValueError(f"borrow_fee_day_count must be positive, got {borrow_fee_day_count!r}")
    daily_fee = float(borrow_fee_bp_per_year) / 1e4 / day_count
    if daily_fee != 0.0:
        days = np.arange(n_days)
        on_book = (open_day[:, None] < days[None, :]) & (close_day[:, None] >= days[None, :])
        short_start = values["short_start"]
        dollars["borrow_short"] = np.where(
            on_book, daily_fee * same_month[None, :] * short_start, 0.0
        )
        if extras:
            month_end["date"] = np.asarray([extra[0] for extra in extras],
                                           dtype="datetime64[ns]")
            month_end["source_day"] = np.asarray([extra[1] for extra in extras], np.int64)
            month_end["days"] = np.asarray([extra[2] for extra in extras], float)
            month_end["dollars"] = np.vstack(
                [
                    daily_fee * days_in_month * short_start[:, source] * on_book[:, source]
                    for _date, source, days_in_month in extras
                ]
            )
    return dollars, month_end


def _portfolio_day_series(values: dict, dollars: dict, masks: dict[str, np.ndarray],
                          selected: dict[str, int],
                          month_end: dict) -> dict[tuple[str, str], dict]:
    """Per portfolio and capital, the daily gross return and cost contributions.

    The dollars are divided by the same denominator the engine divides the same dollars
    by: the selected-pair count for ``committed``, the open book for ``employed``.  A
    short-leg cost is converted to the position's weight by ``Q / S`` (start-of-day
    values), exactly as the engine converts the stock's dollar payoff ``S r`` to the
    book's ``Q r``.

    ``month_end`` (``_cost_dollars``' second return) adds, per portfolio, one
    ``(date, source_day, committed, employed)`` record per month-end accrual: the borrow
    contribution to compound as an extra row dated ``date``.  The ``employed`` amount is
    the day's ``Q / S`` weights over the day's open short book, the same conversion.
    """
    long_start, long_end = values["long_start"], values["long_end"]
    short_start, short_end = values["short_start"], values["short_end"]
    position = values["short_position_start"]
    stock_return = _safe_ratio(short_end - short_start, short_start)
    weight = _safe_ratio(position, short_start)
    accrual_dates = pd.DatetimeIndex(month_end["date"])
    source_days = np.asarray(month_end["source_day"], dtype=np.int64)
    accrual_dollars = np.asarray(month_end["dollars"], dtype=float)
    out: dict[tuple[str, str], dict] = {}
    for name in PORTFOLIOS:
        mask = masks[name]
        n_selected = int(selected.get(name, 0))
        if n_selected <= 0:
            continue
        # Boolean selection copies the chosen rows in input order.  Copying those rows
        # once preserves both the values and the reduction order of the reference
        # expressions while avoiding a dozen repeated full-width temporary arrays.
        ls = long_start[mask]
        le = long_end[mask]
        ss = short_start[mask]
        se = short_end[mask]
        pos = position[mask]
        stock_sel = stock_return[mask]
        weight_sel = weight[mask]
        spread_l = dollars["spread_long"][mask]
        spread_s = dollars["spread_short"][mask]
        commission_l = dollars["commission_long"][mask]
        commission_s = dollars["commission_short"][mask]
        borrow_s = dollars["borrow_short"][mask]
        accrual_sel = accrual_dollars[:, mask] if accrual_dollars.size else accrual_dollars

        accruals = []
        for i, t in enumerate(source_days):
            day_dollars = accrual_sel[i]
            committed = float(day_dollars.sum()) / n_selected
            short_book_accrual = float(pos[:, t].sum())
            numerator = float((day_dollars * weight_sel[:, t]).sum())
            accruals.append(
                (accrual_dates[i], int(t), committed,
                 numerator / short_book_accrual if short_book_accrual > 0 else 0.0)
            )
        payoff_sel = (le - ls) - (se - ss)
        out[(name, "committed")] = {
            "gross": payoff_sel.sum(axis=0) / n_selected,
            "spread": (spread_l + spread_s).sum(axis=0) / n_selected,
            "commission": (commission_l + commission_s).sum(axis=0) / n_selected,
            "borrow": borrow_s.sum(axis=0) / n_selected,
            "month_end": accruals,
        }
        long_book = ls.sum(axis=0)
        short_book = ss.sum(axis=0)
        short_position = pos.sum(axis=0)
        out[(name, "employed")] = {
            "long_gross": _safe_ratio((le - ls).sum(axis=0), long_book),
            "short_gross": _safe_ratio((pos * stock_sel).sum(axis=0), short_position),
            "long_spread": _safe_ratio(spread_l.sum(axis=0), long_book),
            "long_commission": _safe_ratio(commission_l.sum(axis=0), long_book),
            "short_spread": _safe_ratio((spread_s * weight_sel).sum(axis=0), short_position),
            "short_commission": _safe_ratio((commission_s * weight_sel).sum(axis=0), short_position),
            "short_borrow": _safe_ratio((borrow_s * weight_sel).sum(axis=0), short_position),
            # The engine counts a position open while either leg's raw value is positive.
            "live": (long_book > 0) | (short_book > 0),
            "month_end": accruals,
        }
    return out


def _gross_months(series: dict, cal, capital: str) -> set:
    """The months of the key's gross rows: every month of ``cal``, or the live ones.

    ``committed`` compounds a series defined on every day of the calendar, so its months
    are exactly the calendar's; ``employed`` has no row in a month without a live day.
    """
    periods = pd.DatetimeIndex(cal).to_period("M")
    if capital == "committed":
        return set(periods)
    return set(periods[np.asarray(series["live"], dtype=bool)])


@numba.njit(cache=True, error_model="numpy")
def _compound_monthly_kernel(values, periods):
    """Chronologically sorted month products in input row order within each month."""
    if values.shape[0] == 0:
        return np.empty(0, dtype=np.int64), np.empty(0), np.empty(0, dtype=np.int64)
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
    return keys, out, np.empty(0, dtype=np.int64)



@numba.njit(cache=True, error_model="numpy")
def _compound_monthly_many_kernel(values, periods):
    """Month products of many same-calendar series, each in input row order."""
    lo = periods[0]
    hi = periods[0]
    for i in range(periods.shape[0]):
        lo = min(lo, periods[i])
        hi = max(hi, periods[i])
    size = int(hi - lo + 1)
    prod = np.ones((size, values.shape[1]))
    present = np.zeros((size, values.shape[1]), dtype=np.bool_)
    for i in range(values.shape[0]):
        slot = int(periods[i] - lo)
        for j in range(values.shape[1]):
            value = values[i, j]
            if not np.isnan(value):
                prod[slot, j] *= 1.0 + value
                present[slot, j] = True
    return prod, present, lo, hi


def _compound_monthly_many(values: np.ndarray, index) -> list[pd.Series]:
    """Batch form of ``_compound_monthly`` for columns of ``(rows, series)``."""
    index = pd.DatetimeIndex(index)
    periods = (index.year.to_numpy() * 12 + index.month.to_numpy() - 1).astype(np.int64)
    matrix = np.ascontiguousarray(np.asarray(values, dtype=float))
    prod, present, lo, _hi = _compound_monthly_many_kernel(matrix, periods)
    out = []
    indexes: dict[bytes, pd.DatetimeIndex] = {}
    for j in range(matrix.shape[1]):
        slots = np.flatnonzero(present[:, j])
        if len(slots):
            signature = slots.tobytes()
            month_index = indexes.get(signature)
            if month_index is None:
                keys = slots + lo
                month_index = pd.DatetimeIndex([
                    pd.Period(year=int(key) // 12, month=int(key) % 12 + 1, freq="M").to_timestamp(how="end").normalize()
                    for key in keys
                ])
                indexes[signature] = month_index
            out.append(pd.Series(prod[slots, j] - 1.0, index=month_index, dtype=float))
        else:
            out.append(pd.Series(dtype=float))
    return out


def _compound_monthly(values, index) -> pd.Series:
    """``cohort_monthly`` without building a pandas groupby for every scenario.

    Rows are multiplied in input order within each calendar month and the months
    are returned in sorted order, exactly as ``groupby(...).prod()`` does.  The
    series here are only one cohort long but are compounded dozens of times (the
    scenarios and the stress grid), where the groupby fixed cost dominates.
    """
    index = pd.DatetimeIndex(index)
    periods = (index.year.to_numpy() * 12 + index.month.to_numpy() - 1).astype(np.int64)
    keys_arr, values_out, _ = _compound_monthly_kernel(
        np.asarray(values, dtype=float), periods)
    keys = [int(key) for key in keys_arr]
    if len(keys):
        return pd.Series(
            values_out,
            index=pd.DatetimeIndex([
                pd.Period(year=key // 12, month=key % 12 + 1, freq="M").to_timestamp(how="end").normalize()
                for key in keys
            ]),
            dtype=float,
        )
    return pd.Series(dtype=float)


def scenario_monthly(series: dict, cal, capital: str, spread_scale: float = 1.0,
                     commission_scale: float = 1.0, borrow_scale: float = 1.0) -> pd.Series:
    """One portfolio's monthly net return under a cost scenario, from its daily series.

    The costs are subtracted inside the day and the result is compounded exactly as the
    gross series: ``cohort_monthly`` for ``committed``, each book compounded and the short
    month subtracted for ``employed``.  A zero scale switches a component off; all three
    at zero give the gross monthly rows.

    A month-end borrow accrual (``series["month_end"]``) is one more compounding step in
    its month, dated the month end, with zero gross return.  When its month has no gross
    row for this key -- no live day in it, for ``employed`` -- it is charged on its
    source day instead, so the net rows keep exactly the gross months.
    """
    index = pd.DatetimeIndex(cal)
    present = _gross_months(series, cal, capital)
    extras = series.get("month_end", ())
    if capital == "committed":
        daily = (
            series["gross"]
            - spread_scale * series["spread"]
            - commission_scale * series["commission"]
            - borrow_scale * series["borrow"]
        ).copy()
        extra_index, extra_values = [], []
        for date, source_day, committed, _employed in extras:
            amount = -borrow_scale * committed
            if date.to_period("M") in present:
                extra_index.append(date)
                extra_values.append(amount)
            else:
                daily[source_day] += amount
        return _compound_monthly(
            np.concatenate([daily, np.asarray(extra_values, dtype=float)]),
            index.append(pd.DatetimeIndex(extra_index)),
        )
    live = np.asarray(series["live"], dtype=bool)
    long_daily = (
        series["long_gross"]
        - spread_scale * series["long_spread"]
        - commission_scale * series["long_commission"]
    )
    short_daily = (
        series["short_gross"]
        + spread_scale * series["short_spread"]
        + commission_scale * series["short_commission"]
        + borrow_scale * series["short_borrow"]
    ).copy()
    extra_index, extra_values = [], []
    for date, source_day, _committed, employed in extras:
        amount = borrow_scale * employed
        if date.to_period("M") in present:
            extra_index.append(date)
            extra_values.append(amount)
        else:
            short_daily[source_day] += amount
    long_month = _compound_monthly(np.where(live, long_daily, np.nan), index)
    short_month = _compound_monthly(
        np.concatenate([np.where(live, short_daily, np.nan),
                        np.asarray(extra_values, dtype=float)]),
        index.append(pd.DatetimeIndex(extra_index)),
    )
    return long_month - short_month



def scenario_monthly_batch(series_by_key: dict, cal, scenarios: list[tuple]) -> dict:
    """Many scenario series through one compounding pass where exactness allows it.

    Every column uses the same daily rows followed by the same month-end accrual rows,
    exactly as the scalar ``scenario_monthly`` concatenation.  The rare fallback case --
    an accrual whose month has no gross row for that capital -- is deliberately left to
    the scalar path because its compounding order is different.
    """
    index = pd.DatetimeIndex(cal)
    out = {(label, key): None for label, _scales in scenarios for key in series_by_key}
    blocks = []
    columns = []
    slow = []
    signatures = [
        tuple(date for date, *_rest in series.get("month_end", ()))
        for series in series_by_key.values()
    ]
    shared_extras = len(set(signatures)) <= 1
    extra_count = len(signatures[0]) if signatures else 0
    extra_index = list(signatures[0]) if signatures else []
    for key, series in series_by_key.items():
        capital = key[1]
        present = _gross_months(series, cal, capital)
        extras = series.get("month_end", ())
        fallback = (not shared_extras) or any(
            date.to_period("M") not in present for date, *_rest in extras)
        if fallback:
            slow.append((key, series))
            continue
        for label, scales in scenarios:
            spread_scale, commission_scale, borrow_scale = scales
            if capital == "committed":
                daily = (
                    series["gross"]
                    - spread_scale * series["spread"]
                    - commission_scale * series["commission"]
                    - borrow_scale * series["borrow"]
                )
                extra_values = [-borrow_scale * committed
                                for _date, _source_day, committed, _employed in extras]
                block = np.concatenate([daily, np.asarray(extra_values, dtype=float)])
                blocks.append(block)
                columns.append(("single", label, key, None))
            else:
                live = np.asarray(series["live"], dtype=bool)
                long_daily = (
                    series["long_gross"]
                    - spread_scale * series["long_spread"]
                    - commission_scale * series["long_commission"]
                )
                short_daily = (
                    series["short_gross"]
                    + spread_scale * series["short_spread"]
                    + commission_scale * series["short_commission"]
                    + borrow_scale * series["short_borrow"]
                )
                blocks.append(np.concatenate([
                    np.where(live, long_daily, np.nan),
                    np.full(extra_count, np.nan),
                ]))
                columns.append(("long", label, key, None))
                extra_values = [borrow_scale * employed
                                for _date, _source_day, _committed, employed in extras]
                blocks.append(np.concatenate([
                    np.where(live, short_daily, np.nan),
                    np.asarray(extra_values, dtype=float),
                ]))
                columns.append(("short", label, key, None))
    if blocks:
        matrix = np.column_stack(blocks)
        compounded = _compound_monthly_many(matrix, index.append(pd.DatetimeIndex(extra_index)))
        monthly: dict[tuple, pd.Series] = {}
        for column, series in zip(columns, compounded, strict=True):
            kind, label, key, _none = column
            if kind == "single":
                out[(label, key)] = series
            elif kind == "long":
                monthly[(label, key, "long")] = series
            else:
                monthly[(label, key, "short")] = series
        for label, _scales in scenarios:
            for key, series in series_by_key.items():
                if (key[1] == "employed" and out[(label, key)] is None
                        and (label, key, "long") in monthly):
                    out[(label, key)] = monthly[(label, key, "long")] - monthly[(label, key, "short")]
    for key, series in slow:
        for label, scales in scenarios:
            out[(label, key)] = scenario_monthly(series, cal, key[1], *scales)
    return out


def _unit_spread_monthly(series: dict, cal, capital: str) -> pd.Series:
    """One cohort's monthly unit-spread exposure: the daily drag summed within the month.

    ``series`` is :func:`_portfolio_day_series` built with a uniform full spread of 1,
    zero commission and zero borrow.  The derivative of the net daily return with respect
    to the full spread is ``spread`` for ``committed`` and ``long_spread + short_spread``
    for ``employed`` (a short-leg drag raises the short book's return, which the portfolio
    subtracts).  The drag is **summed** within the month, not compounded: the break-even is
    the first-order (linear) spread, so the exposure is the linear coefficient.  Only the
    cohort's gross months are kept; ``employed``'s gross months are exactly its live days,
    and a day with no position carries no drag.
    """
    if capital == "committed":
        daily = np.asarray(series["spread"], dtype=float)
        live = np.ones(len(daily), dtype=bool)
    else:
        daily = (np.asarray(series["long_spread"], dtype=float)
                 + np.asarray(series["short_spread"], dtype=float))
        live = np.asarray(series["live"], dtype=bool)
    index = pd.DatetimeIndex(cal)
    frame = pd.Series(np.where(live, daily, 0.0), index=index)
    grouped = frame.groupby(index.to_period("M")).sum()
    return pd.Series(
        grouped.to_numpy(float),
        index=pd.DatetimeIndex(grouped.index.to_timestamp(how="end")).normalize(),
    )


def net_monthly(trades: pd.DataFrame, spread: np.ndarray, returns: np.ndarray,
                commission_bp, borrow_fee_bp_per_year: float,
                borrow_fee_day_count: float, cal, selected: dict[str, int],
                masks: dict[str, np.ndarray] | None = None, *,
                spread_scale: float = 1.0, commission_scale: float = 1.0,
                borrow_scale: float = 1.0) -> dict[tuple[str, str], pd.Series]:
    """One cohort's monthly net return per portfolio and capital, under one scenario.

    The public entry point for the hand-calculated regressions: ``trades`` needs
    ``open_day``, ``close_day``, ``long_col``, ``short_col`` and ``rank``; ``cal`` is the
    trading calendar those day numbers index.  ``spread_scale``, ``commission_scale`` and
    ``borrow_scale`` switch the components on and off (all 1 is S3, all 0 is gross).
    """
    if masks is None:
        masks = portfolio_masks(trades["rank"].to_numpy(np.int64))
    n_days = len(cal)
    values = book_paths(trades, returns, n_days)
    dollars, month_end = _cost_dollars(
        trades, spread, values, commission_bp, borrow_fee_bp_per_year,
        borrow_fee_day_count, cal,
    )
    series = _portfolio_day_series(values, dollars, masks, selected, month_end)
    return {
        key: scenario_monthly(value, cal, key[1], spread_scale, commission_scale,
                              borrow_scale)
        for key, value in series.items()
    }


def trade_costs(
    trades: pd.DataFrame,
    spread: np.ndarray,
    returns: np.ndarray,
    commission_bp,
    borrow_fee_bp_per_year: float,
    borrow_fee_day_count: float,
    masks: dict[str, np.ndarray] | None = None,
    *,
    cal,
    include_daily: bool = True,
) -> dict:
    """Per-trade and per-portfolio-per-day costs of one cohort's trades.

    ``trades`` needs ``open_day``, ``close_day`` (0-based positions in the arrays'
    day axis), ``long_col`` / ``short_col`` (0-based columns of ``spread`` and
    ``returns``) and ``rank``.  ``commission_bp`` is the one-way commission of each day;
    ``cal`` is the trading calendar and is mandatory: the borrow accrues Actual/360 over
    calendar days and each calendar day is charged to the month it falls in, so there is
    no one-day-per-trading-step path.

    Returns a dict with

    ``per_trade``
        a frame with ``long_value`` / ``short_value`` (the leg values at the close),
        ``cost_spread``, ``cost_commission``, ``cost_borrow`` and ``cost_total``, in
        dollars on the engine's $1-per-leg trade;
    ``dollars``
        the per-trade-day cost arrays, split by leg and component (:data:`COST_KEYS`),
        with the borrow of each day's interval in the month of that day;
    ``month_end``
        the rest of the borrow, one record per month end: ``date`` (the month's last
        calendar day), ``source_day``, ``days`` and ``dollars`` (month ends x trades);
    ``values``
        the engine's per-trade-day leg values (:data:`VALUE_KEYS`);
    ``daily``
        ``{portfolio: {component: dollars per day}}``, the ``dollars`` arrays summed
        over the portfolio's trades.
    """
    n_days = np.asarray(spread).shape[0]
    columns = ["long_value", "short_value", "cost_spread", "cost_commission",
               "cost_borrow", "cost_total"]
    if masks is None:
        masks = portfolio_masks(trades["rank"].to_numpy(np.int64))
    values = book_paths(trades, returns, n_days)
    dollars, month_end = _cost_dollars(
        trades, spread, values, commission_bp, borrow_fee_bp_per_year,
        borrow_fee_day_count, cal,
    )
    daily = {
        name: {key: dollars[key][mask].sum(axis=0) for key in COST_KEYS}
        for name, mask in masks.items()
    } if include_daily else {}
    if len(trades) == 0:
        return {
            "per_trade": pd.DataFrame({column: np.zeros(0) for column in columns}),
            "dollars": dollars,
            "month_end": month_end,
            "values": values,
            "daily": daily,
        }
    close_day = trades["close_day"].to_numpy(np.int64)
    rows = np.arange(len(trades))
    cost_spread = (dollars["spread_long"] + dollars["spread_short"]).sum(axis=1)
    cost_commission = (dollars["commission_long"] + dollars["commission_short"]).sum(axis=1)
    cost_borrow = dollars["borrow_short"].sum(axis=1) + month_end["dollars"].sum(axis=0)
    per_trade = pd.DataFrame(
        {
            "long_value": values["long_end"][rows, close_day],
            "short_value": values["short_end"][rows, close_day],
            "cost_spread": cost_spread,
            "cost_commission": cost_commission,
            "cost_borrow": cost_borrow,
            "cost_total": cost_spread + cost_commission + cost_borrow,
        }
    )
    return {"per_trade": per_trade, "dollars": dollars, "month_end": month_end,
            "values": values, "daily": daily}


# --------------------------------------------------------------------------------------
# One cohort
# --------------------------------------------------------------------------------------
def _month_start(cohort: str) -> pd.Timestamp:
    return pd.Timestamp(f"{cohort}-01")


def _empty_trades() -> pd.DataFrame:
    return pd.DataFrame(columns=list(TRADE_COLUMNS))


def _window_end(monthly: pd.DataFrame, fallback: pd.Timestamp) -> pd.Timestamp:
    """The last month end of the cohort's wait-1 committed rows, else ``fallback``.

    The cached monthly grid is the engine's own trading window: the committed series is
    defined on every day of the calendar, so its months are exactly the window's.  Using
    it keeps the rebuild's calendar (and therefore its months) the engine's, including
    the last cohorts whose window the sample end cuts short.
    """
    frame = monthly
    if "table" in frame.columns:
        frame = frame[frame["table"] == "t1"]
    if "wait" in frame.columns:
        frame = frame[frame["wait"] == 1]
    if "capital" in frame.columns:
        frame = frame[frame["capital"] == "committed"]
    if frame.empty:
        return fallback
    return pd.Timestamp(pd.DatetimeIndex(frame["month_end"]).max())


def _cached_gross(monthly: pd.DataFrame, portfolio: str) -> dict[str, pd.Series]:
    """The cache's wait-1 gross rows of one portfolio, by capital."""
    frame = monthly
    if "table" in frame.columns:
        frame = frame[frame["table"] == "t1"]
    if "wait" in frame.columns:
        frame = frame[frame["wait"] == 1]
    frame = frame[frame["portfolio"] == portfolio]
    out = {}
    for capital in CAPITALS:
        part = frame[frame["capital"] == capital]
        if part.empty:
            continue
        out[capital] = pd.Series(
            part["ret"].to_numpy(float), index=pd.DatetimeIndex(part["month_end"])
        ).sort_index()
    return out


def _fill_cached_costs(result: dict, monthly: pd.DataFrame) -> None:
    """A cohort with no wait-1 trade: zero costs, so its net rows are its cached gross."""
    for portfolio in PORTFOLIOS:
        if result["selected"].get(portfolio, 0) <= 0:
            continue
        for capital, gross in _cached_gross(monthly, portfolio).items():
            result["gross"][(portfolio, capital)] = gross
            for scenario in ("S1", "S2", "S3"):
                result["net"][scenario][(portfolio, capital)] = gross.copy()
            for component in COMPONENTS:
                result["drags"][(portfolio, capital, component)] = pd.Series(
                    0.0, index=gross.index
                )
            # No trade, no spread: the exposure is zero on the same months as the gross.
            result["unit_spread"][(portfolio, capital)] = pd.Series(
                0.0, index=gross.index)
    for multiplier in result["stress_multipliers"]:
        for fee in result["stress_fees"]:
            for key, gross in result["gross"].items():
                result["stress"][(float(multiplier), float(fee), *key)] = gross.copy()


def _check_summary_portfolios(cohort_dir: Path, cohort: str, n_pairs: int) -> None:
    """The rule against a runner cache's own ``summary.json`` portfolio list.

    A runner cohort records the portfolios it reported in ``summary.json``; the cost model
    must report exactly those, so a cache built under another rule cannot silently change
    the overlap average.  Replication cohort directories have no such list, and the rule
    alone applies there.

    An empty selection is skipped: the runner appends ``all`` before it has any row, but a
    cohort with no pair writes no monthly row for any portfolio, so the rule (no
    portfolio) and the cache's rows agree.
    """
    path = cohort_dir / "summary.json"
    if not path.exists():
        return
    listed = json.loads(path.read_text()).get("portfolios")
    if listed is None or n_pairs == 0:
        return
    reported = list(reported_portfolios(n_pairs))
    if list(listed) != reported:
        raise ValueError(
            f"cohort {cohort}: the cache reports portfolios {list(listed)}, but a "
            f"selection of {n_pairs} pairs reports {reported}"
        )


def cohort_costs(cohort_dir: Path, cohort: str, cfg: dict, zero_costs: bool = False) -> dict:
    """Costs of one cohort's wait-1 trades under the explicit model.

    Reads ``pairs.parquet``, ``w0/w1_trades.parquet`` and ``monthly.parquet`` from
    ``cohort_dir`` and, from the panels, only the pair legs of the trades: the raw daily
    quotes and high/lows of the trading window (plus one day for the Corwin-Schultz
    ``t-1``) and the processed panel's returns for the formation and trading windows.

    ``zero_costs`` switches every cost off, the identity check: the per-trade net payoff
    is then the gross payoff and every monthly drag is zero.

    Every output carries only the portfolios the selection reports
    (:func:`reported_portfolios`), and a runner ``summary.json``'s ``portfolios`` list must
    agree with them or the cohort raises (:func:`_check_summary_portfolios`).

    Returns the per-trade frame (``trades[1]``), the rebuilt monthly gross rows
    (``gross``), the net rows per scenario (``net``), the component drags (``drags``,
    indexed by exactly the gross months), the unit-spread exposure (``unit_spread``: its
    monthly sums, and ``unit_spread_series`` the daily series it is summed from) and the
    stress grid's cohort rows (``stress``).
    """
    pairs = pd.read_parquet(cohort_dir / "pairs.parquet")
    n_pairs = len(pairs)
    selected = selected_counts(n_pairs)
    _check_summary_portfolios(cohort_dir, cohort, n_pairs)
    monthly = pd.read_parquet(cohort_dir / "monthly.parquet")
    stress = cfg.get("stress", {})
    base_fee = float(cfg["borrow_fee_bp_per_year"])

    trades = {}
    for wait in (0, 1):
        path = cohort_dir / f"w{wait}_trades.parquet"
        trades[wait] = pd.read_parquet(path) if path.exists() else _empty_trades()

    result: dict = {
        "cohort": cohort,
        "n_pairs": n_pairs,
        "selected": selected,
        "trades": {},
        "monthly": monthly,
        "gross": {},
        "net": {scenario: {} for scenario in ("S1", "S2", "S3")},
        "drags": {},
        "unit_spread": {},
        "unit_spread_series": {},
        "cal": None,
        "stress": {},
        "stress_multipliers": list(stress.get("spread_multipliers", [1])),
        "stress_fees": list(stress.get("borrow_fee_bp_per_year", [base_fee])),
        "sources": defaultdict(int),
        "n_opened": {},
        "payoff_error": 0.0,
        "fallbacks": 0,
    }
    for wait in (0, 1):
        frame = trades[wait]
        result["n_opened"][wait] = {
            name: int(frame.loc[portfolio_masks(frame["rank"], n_pairs)[name], "rank"].nunique())
            for name in PORTFOLIOS
        } if len(frame) else {name: 0 for name in PORTFOLIOS}

    frame = trades[1]
    if frame.empty:
        _fill_cached_costs(result, monthly)
        return result

    permnos = sorted({int(p) for p in frame["long_permno"]} | {int(p) for p in frame["short_permno"]})
    column_of = {permno: i for i, permno in enumerate(permnos)}
    frame = frame.assign(
        long_col=frame["long_permno"].map(column_of).to_numpy(np.int64),
        short_col=frame["short_permno"].map(column_of).to_numpy(np.int64),
    )

    start = _month_start(cohort)
    last_day = _window_end(monthly, pd.Timestamp(frame["close_date"].max()))
    cal = trading_calendar(start, last_day)
    if len(cal) == 0:  # pragma: no cover - a cache with no calendar
        _fill_cached_costs(result, monthly)
        return result
    if not (
        (cal[frame["open_day"].to_numpy(np.int64)] == pd.DatetimeIndex(frame["open_date"])).all()
        and (cal[frame["close_day"].to_numpy(np.int64)] == pd.DatetimeIndex(frame["close_date"])).all()
    ):
        raise ValueError(f"cohort {cohort}: open_day/close_day do not index the trading calendar")

    # One extra trading day of quotes so day 0 has a Corwin-Schultz ``t-1``.
    extended = trading_calendar(start - pd.DateOffset(days=_LOOKBACK_DAYS), last_day)
    offset = len(extended) - len(cal)
    if offset < 1 or not (extended[offset:] == cal).all():  # pragma: no cover - defensive
        raise ValueError(f"cohort {cohort}: trading calendar is not contiguous")

    form_start = start - pd.DateOffset(months=12)
    form_end = start - pd.DateOffset(days=1)
    # Formation, trading and quotes come straight from dense per-worker year
    # matrices.  This is the same stock-day data the long-frame scans fed to the
    # pivots; extraction is indexing only, so every estimator sees identical values.
    formation_cal = trading_calendar(form_start, form_end)
    return_years = [
        _return_year_frame(year)[1]
        for year in range(pd.Timestamp(form_start).year, pd.Timestamp(cal[-1]).year + 1)
        if (PROCESSED_DIR / f"{year}.parquet").exists()
    ]
    formation = _slice_dense_years(return_years, formation_cal, permnos, "ret")
    quote_years = []
    for year in range(pd.Timestamp(extended[0]).year, pd.Timestamp(cal[-1]).year + 1):
        path = RAW_DAILY_DIR / f"{year}.parquet"
        if path.exists():
            quote_years.append(_quote_year_frame(path, year)[1])
    arrays = _slice_quote_years(quote_years, extended, permnos)
    dense_missing = (
        read_returns is not _DEFAULT_READ_RETURNS
        or read_quotes is not _DEFAULT_READ_QUOTES
        or not np.isfinite(formation).any()
        or all(
            not np.isfinite(arrays[name]).any()
            for name in ("dlyhigh", "dlylow", "dlybid", "dlyask")
        )
    )
    if dense_missing:
        # Unit tests and external callers can legitimately use cohorts whose permnos are
        # not in the repository's real panels.  The long-frame accessors remain the exact
        # compatibility path for that case; production cohorts take the dense path above.
        panel_returns = read_returns(form_start, cal[-1], permnos)
        formation_returns = panel_returns[
            (panel_returns["date"] <= pd.Timestamp(form_end))
            & panel_returns["date"].isin(formation_cal)
        ]
        trading_returns = panel_returns[panel_returns["date"] >= pd.Timestamp(cal[0])]
        quotes = read_quotes(extended[0], cal[-1], permnos)
        spread_ext, source_ext = spread_panel(
            quotes, formation_returns, extended, permnos,
            sources=tuple(cfg.get("spread_sources", SPREAD_SOURCES)),
            formation_dates=formation_cal,
        )
        returns = _wide(trading_returns, cal, permnos, "ret")
    else:
        # pandas' pivot/reindex passes a Fortran-ordered formation matrix to Roll;
        # covariance summation is float-order sensitive, so keep that layout exactly.
        formation = np.asfortranarray(formation)
        spread_ext, source_ext = spread_panel_arrays(
            arrays["dlyhigh"], arrays["dlylow"], arrays["dlybid"], arrays["dlyask"],
            formation, extended, permnos,
            sources=tuple(cfg.get("spread_sources", SPREAD_SOURCES)),
        )
        returns = _slice_dense_years(return_years, cal, permnos, "ret")
    spread = spread_ext[offset:]
    source = source_ext[offset:]

    commission_bp = commission_one_way_bp(cal, cfg["commission_one_way_bp"])
    borrow_bp = 0.0 if zero_costs else base_fee
    if zero_costs:
        commission_bp = np.zeros_like(commission_bp)
        spread = np.zeros_like(spread)
    masks = portfolio_masks(frame["rank"].to_numpy(np.int64), n_pairs)
    costs = trade_costs(
        frame, spread, returns, commission_bp, borrow_bp,
        float(cfg["borrow_fee_day_count"]), masks=masks, cal=cal,
        include_daily=False,
    )
    result["trades"][1] = frame.join(costs["per_trade"])
    result["payoff_error"] = float(
        np.max(np.abs(costs["per_trade"]["long_value"] - costs["per_trade"]["short_value"]
                      - frame["payoff"].to_numpy(float))))
    result["sources"] = _source_counts(cal, source, frame, permnos, column_of)

    day_series = _portfolio_day_series(
        costs["values"], costs["dollars"], masks, selected, costs["month_end"]
    )
    # A month-end accrual whose month has no gross row for a key is charged on its
    # source day instead; count those fallbacks over the portfolio and capital keys.
    for key, value in day_series.items():
        present = _gross_months(value, cal, key[1])
        result["fallbacks"] += sum(
            1 for date, *_rest in value["month_end"] if date.to_period("M") not in present
        )
    scenarios = {
        "gross": (0.0, 0.0, 0.0),
        "spread": (1.0, 0.0, 0.0),
        "S2": (1.0, 1.0, 0.0),
        "S3": (1.0, 1.0, 1.0),
    }
    scenario_specs = [(label, scales) for label, scales in scenarios.items()]
    batched = scenario_monthly_batch(day_series, cal, scenario_specs)
    monthly_rows = {
        label: {key: batched[(label, key)] for key in day_series}
        for label, _scales in scenario_specs
    }
    result["gross"] = monthly_rows["gross"]
    result["net"] = {"S1": monthly_rows["gross"], "S2": monthly_rows["S2"],
                     "S3": monthly_rows["S3"]}
    for key, gross in monthly_rows["gross"].items():
        spread_only = monthly_rows["spread"][key]
        s2 = monthly_rows["S2"][key]
        s3 = monthly_rows["S3"][key]
        if not (gross.index.equals(spread_only.index) and gross.index.equals(s2.index)
                and gross.index.equals(s3.index)):
            raise ValueError(
                f"cohort {cohort}: the net scenarios do not share the gross months"
            )
        result["drags"][(*key, "spread")] = gross - spread_only
        result["drags"][(*key, "commission")] = spread_only - s2
        result["drags"][(*key, "borrow")] = s2 - s3

    # The unit-spread exposure: the same book and calendar with the full spread set to 1
    # everywhere and commission and borrow off, so the monthly drag of the net series is
    # linear in the spread and is the break-even denominator.  Both the monthly sums and
    # the daily series are kept: the daily one lets the break-even be re-compounded at s*.
    # No borrow in the unit-spread exposure, so it has no month-end accruals.
    unit_dollars, unit_month_end = _cost_dollars(
        frame, np.ones_like(spread), costs["values"], np.zeros(len(cal)), 0.0,
        float(cfg["borrow_fee_day_count"]), cal,
    )
    unit_series = _portfolio_day_series(costs["values"], unit_dollars, masks, selected,
                                        unit_month_end)
    result["unit_spread_series"] = unit_series
    result["cal"] = cal
    for key, gross in monthly_rows["gross"].items():
        exposure = _unit_spread_monthly(unit_series[key], cal, key[1]).reindex(gross.index)
        if exposure.isna().any():
            raise ValueError(
                f"cohort {cohort}: the unit-spread exposure does not cover the gross "
                f"months of {key[0]}/{key[1]}"
            )
        result["unit_spread"][key] = exposure

    stress_specs = []
    stress_keys = []
    for multiplier in result["stress_multipliers"]:
        for fee in result["stress_fees"]:
            borrow_scale = float(fee) / base_fee if base_fee else 0.0
            stress_specs.append(((float(multiplier), float(fee)),
                                 (float(multiplier), 1.0, borrow_scale)))
            stress_keys.append((float(multiplier), float(fee)))
    stress_batched = scenario_monthly_batch(day_series, cal, stress_specs)
    for multiplier, fee in stress_keys:
        for key in day_series:
            result["stress"][(multiplier, fee, *key)] = stress_batched[((multiplier, fee), key)]
    return result


def _source_counts(cal, source: np.ndarray, trades: pd.DataFrame,
                   permnos: list[int], column_of: dict[int, int]) -> dict:
    """Spread-source counts by decade, for the whole trading window and for executions."""
    counts: dict[tuple[str, str, str], int] = defaultdict(int)
    labels = [f"{ts.year // 10 * 10}s" for ts in cal]
    for position, decade in enumerate(labels):
        row = source[position]
        for index, name in enumerate(SPREAD_SOURCES):
            counts[(decade, "leg_day", name)] += int((row == index).sum())
        counts[(decade, "leg_day", "none")] += int((row < 0).sum())
    if len(trades):
        open_day = trades["open_day"].to_numpy(np.int64)
        close_day = trades["close_day"].to_numpy(np.int64)
        long_col = trades["long_col"].to_numpy(np.int64)
        short_col = trades["short_col"].to_numpy(np.int64)
        for day, long_side, short_side in (
            (open_day, long_col, short_col), (close_day, long_col, short_col)
        ):
            for day_value, column in zip(day, long_side):
                counts[(labels[day_value], "execution", _source_name(source[day_value, column]))] += 1
            for day_value, column in zip(day, short_side):
                counts[(labels[day_value], "execution", _source_name(source[day_value, column]))] += 1
    return counts


def _source_name(index: int) -> str:
    return "none" if index < 0 else SPREAD_SOURCES[int(index)]


# --------------------------------------------------------------------------------------
# The strategy series
# --------------------------------------------------------------------------------------
def load_cohort_monthly(cohorts_root: Path, cohorts: list[str]) -> pd.DataFrame:
    """Every cached cohort's ``monthly.parquet`` rows, with a ``cohort`` column."""
    frames = []
    for cohort in cohorts:
        path = cohorts_root / cohort / "monthly.parquet"
        if not path.exists():
            continue
        frame = pd.read_parquet(path)
        frame["cohort"] = _month_start(cohort) + pd.offsets.MonthEnd(0)
        frames.append(frame)
    if not frames:
        return pd.DataFrame(columns=["table", "sector", "wait", "portfolio", "capital",
                                     "month_end", "ret", "cohort"])
    return pd.concat(frames, ignore_index=True)


def strategy(monthly: pd.DataFrame, wait: int, portfolio: str, capital: str,
             end_ts: pd.Timestamp) -> pd.Series:
    """One key's overlap-averaged monthly series, exactly as the replication builds it."""
    frame = monthly[
        (monthly["table"] == "t1")
        & (monthly["wait"] == wait)
        & (monthly["portfolio"] == portfolio)
        & (monthly["capital"] == capital)
    ]
    if frame.empty:
        return pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    return strategy_series(frame, end_ts)


# --------------------------------------------------------------------------------------
# Driver
# --------------------------------------------------------------------------------------
def list_cohorts(cohorts_root: Path, start: str, end: str) -> list[str]:
    """The ``YYYY-MM`` cohort directories of ``cohorts_root`` inside ``[start, end]``."""
    if not cohorts_root.is_dir():
        raise FileNotFoundError(f"no cohort cache at {cohorts_root}")
    start_ts, end_ts = pd.Period(str(start), freq="M"), pd.Period(str(end), freq="M")
    cohorts = []
    for path in sorted(cohorts_root.iterdir()):
        if not path.is_dir() or not _COHORT_DIR.match(path.name):
            continue
        period = pd.Period(path.name, freq="M")
        if start_ts <= period <= end_ts and (path / "summary.json").exists():
            cohorts.append(path.name)
    return cohorts


def _sharpe(series: pd.Series) -> float:
    """Annualised Sharpe ratio of a monthly return series (mean / sd x sqrt(12))."""
    values = pd.Series(series).dropna()
    if len(values) < 2:
        return float("nan")
    deviation = float(values.std(ddof=1))
    if not np.isfinite(deviation) or deviation == 0.0:
        return float("nan")
    return float(values.mean()) / deviation * np.sqrt(MONTHS_PER_YEAR)


def _stat_row(series: pd.Series, lags: int) -> dict:
    """Mean, Newey-West t, Sharpe and the month count of one series."""
    stats = summary_stats(series, nw_lags=lags)
    return {
        "mean": float(stats["mean"]),
        "nw_t": float(stats["t_stat"]),
        "sharpe": _sharpe(series),
        "n_months": int(pd.Series(series).dropna().shape[0]),
    }


def _markdown(frame: pd.DataFrame, title: str) -> str:
    """A small markdown table for the ``.md`` companion of a csv."""
    if frame.empty:
        return f"# {title}\n\n(no rows)\n"
    columns = list(frame.columns)
    lines = [f"# {title}", "", "| " + " | ".join(columns) + " |",
             "|" + "|".join("---" for _ in columns) + "|"]
    for _, row in frame.iterrows():
        cells = []
        for column in columns:
            value = row[column]
            cells.append(f"{value:.4f}" if isinstance(value, (float, np.floating)) else str(value))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def _decade_of(month: pd.Timestamp) -> str:
    return f"{pd.Timestamp(month).year // 10 * 10}s"


def _count_round_trips(trades: pd.DataFrame, totals: dict, n_pairs: int) -> None:
    """Add one cohort's trades to the decade of their open date, per portfolio.

    ``totals[decade][portfolio]`` is ``[round trips, active pairs]``.  A round trip is a
    trade whose open date falls in the decade; a pair is active in a decade when it has at
    least one such trade.  The caller passes one cohort at a time, so a rank identifies a
    pair; a pair that trades in two decades is active in both, with the round trips it
    actually executes in each.  Counting per portfolio, rather than top 20 for every row,
    makes ``round_trips_per_pair`` the activity of the row's own portfolio.  ``n_pairs``
    is the cohort's selection size, so a portfolio the cohort does not report
    (:func:`reported_portfolios`) contributes no count.
    """
    if len(trades) == 0:
        return
    masks = portfolio_masks(trades["rank"].to_numpy(np.int64), n_pairs)
    years = pd.DatetimeIndex(trades["open_date"]).year
    decades = np.array([f"{int(year) // 10 * 10}s" for year in years])
    for portfolio, mask in masks.items():
        if not mask.any():
            continue
        for decade in np.unique(decades[mask]):
            in_decade = mask & (decades == decade)
            counts = totals.setdefault(decade, {}).setdefault(portfolio, [0.0, 0.0])
            counts[0] += float(in_decade.sum())
            counts[1] += float(trades.loc[in_decade, "rank"].nunique())


def _figure(frames: dict, path: Path, label: str) -> Path:
    """Cumulative growth of $1 for the top-20 portfolio, gross (S1) against net (S3)."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(10.0, 4.2), sharey=False)
    for axis, capital in zip(axes, CAPITALS):
        for scenario, style in (("S1", "-"), ("S3", "--")):
            series = frames.get((scenario, "top20", capital))
            if series is None or series.empty:
                continue
            growth = (1.0 + series.fillna(0.0)).cumprod()
            axis.plot(growth.index, growth.to_numpy(), style, lw=1.3, label=scenario)
        axis.set_title(f"top20, {capital}", fontsize=9)
        axis.set_ylabel("growth of $1")
        axis.grid(alpha=0.2)
        axis.legend(fontsize=8)
        axis.tick_params(labelsize=7)
    fig.suptitle(f"{label}: gross (S1) vs net of spread, commission and borrow (S3)",
                 fontsize=10)
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=130)
    plt.close(fig)
    return path


def _pack_series(series) -> tuple[np.ndarray, np.ndarray]:
    """Compact, pickle-friendly representation of a monthly series.

    ``gross`` and ``net['S1']`` intentionally share one dictionary in ``cohort_costs``;
    packing therefore has to be idempotent rather than assume a Series twice.
    """
    if not isinstance(series, pd.Series):
        return series
    return (series.index.to_numpy(), series.to_numpy(float))


def _series_parts(value) -> tuple[pd.DatetimeIndex, np.ndarray]:
    """Datetime index and values of either a Series or its packed representation."""
    if isinstance(value, pd.Series):
        return pd.DatetimeIndex(value.index), value.to_numpy(float)
    index, values = value
    return pd.DatetimeIndex(index), np.asarray(values, dtype=float)


def _unpack_series(value) -> pd.Series:
    """Rebuild a Series only where scalar timestamp arithmetic needs one."""
    if isinstance(value, pd.Series):
        return value
    index, values = _series_parts(value)
    return pd.Series(values, index=index, dtype=float)


def _pack_result_series(info: dict) -> None:
    """Replace per-cohort monthly Series in a shard result by array pairs."""
    for by_key in info["net"].values():
        for key, series in list(by_key.items()):
            by_key[key] = _pack_series(series)
    for key, series in list(info["gross"].items()):
        info["gross"][key] = _pack_series(series)
    for key, series in list(info["stress"].items()):
        info["stress"][key] = _pack_series(series)
    for key, series in list(info["unit_spread"].items()):
        info["unit_spread"][key] = _pack_series(series)


def _strategy_rows(rows: dict, end_ts: pd.Timestamp) -> pd.Series:
    """Overlap-average per-cohort monthly rows in exact cohort/month insertion order."""
    if not rows:
        return pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    buckets: dict[pd.Timestamp, list[float]] = defaultdict(list)
    for value in rows.values():
        if isinstance(value, pd.Series):
            iterator = value.items()
        else:
            index, values = value
            iterator = zip(index, values)
        for ts, val in iterator:
            if pd.notna(val):
                buckets[pd.Timestamp(ts)].append(float(val))
    if not buckets:
        return pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    idx = sorted(buckets)
    out = pd.Series(
        [float(np.mean(buckets[ts])) for ts in idx],
        index=pd.DatetimeIndex(idx), dtype=float,
    )
    return out[out.index <= end_ts]


@dataclass
class _Accumulation:
    """What ``run`` folds in from every cohort's ``cohort_costs`` result."""

    net: dict[str, dict[tuple[str, str], dict]] = field(
        default_factory=lambda: {scenario: defaultdict(dict)
                                 for scenario in ("S1", "S2", "S3")})
    stress: dict[tuple, dict] = field(default_factory=lambda: defaultdict(dict))
    sources: dict[tuple[str, str, str], int] = field(
        default_factory=lambda: defaultdict(int))
    round_trips: dict[str, dict[str, list[float]]] = field(
        default_factory=lambda: defaultdict(dict))
    unit_rows: dict[tuple[str, str], dict[pd.Timestamp, pd.Series]] = field(
        default_factory=lambda: defaultdict(dict))
    unit_daily: dict[tuple[str, str], dict[pd.Timestamp, tuple]] = field(
        default_factory=lambda: defaultdict(dict))
    cohort_rows: list[dict] = field(default_factory=list)
    per_trade_frames: list[pd.DataFrame] = field(default_factory=list)
    payoff_error: float = 0.0
    fallbacks: int = 0


def _accumulate_cohort(state: _Accumulation, cohort: str, info: dict) -> None:
    """Fold one cohort's costs into the run's accumulators.

    The serial loop and the sharded merge both call this, so the aggregation code
    exists once and the two paths cannot drift apart.
    """
    key = _month_start(cohort) + pd.offsets.MonthEnd(0)
    for scenario, by_key in info["net"].items():
        for portfolio_key, series in by_key.items():
            state.net[scenario][portfolio_key][key] = series
    for portfolio_key, monthly_exposure in info["unit_spread"].items():
        state.unit_rows[portfolio_key][key] = monthly_exposure
        series = info["unit_spread_series"].get(portfolio_key)
        if series is None:
            # No wait-1 trade: the net at any spread is the cohort's cached gross.
            state.unit_daily[portfolio_key][key] = (None, info["gross"][portfolio_key])
        else:
            state.unit_daily[portfolio_key][key] = (info["cal"], series)
    for stress_key, series in info["stress"].items():
        state.stress[stress_key][key] = series
    for source_key, count in info["sources"].items():
        state.sources[source_key] += count
    state.payoff_error = max(state.payoff_error, info["payoff_error"])
    state.fallbacks += int(info.get("fallbacks", 0))
    if info["trades"]:
        _count_round_trips(info["trades"][1], state.round_trips, info["n_pairs"])
        state.per_trade_frames.append(
            info["trades"][1].assign(cohort=cohort)
        )
    state.cohort_rows.extend(_cohort_rows(info))


def run(cohorts_root: Path, start: str, end: str, label: str,
        zero_costs: bool = False, workers: int = 1) -> dict:
    """Build the S0-S3 series, the break-even table, the source shares and the stress grid.

    ``workers`` > 1 costs the cohorts in that many child interpreters and merges their
    pickled results in the original cohort order; the default 1 keeps the serial path.
    """
    cfg = ext_config("costs")
    lags = int(ext_config().get("newey_west_lags", DEFAULT_NW_LAGS))
    cohorts = list_cohorts(cohorts_root, start, end)
    if not cohorts:
        raise FileNotFoundError(f"no cohorts in {cohorts_root} between {start} and {end}")
    end_ts = pd.Timestamp(pd.Period(str(end), freq="M").end_time).normalize()

    monthly = load_cohort_monthly(cohorts_root, cohorts)
    state = _Accumulation()

    shard_dir: Path | None = None
    try:
        if workers > 1:
            merged = 0

            def consume(cohort: str, info: dict) -> None:
                nonlocal merged
                _accumulate_cohort(state, cohort, info)
                merged += 1
                if merged % 50 == 0:
                    print(f"  {merged}/{len(cohorts)} cohorts", flush=True)

            shard_dir = _run_shards(cohorts_root, cohorts, cfg, zero_costs, workers, label,
                                    consume=consume)
            infos = iter(())
        else:
            infos = (
                cohort_costs(cohorts_root / cohort, cohort, cfg, zero_costs=zero_costs)
                for cohort in cohorts
            )
        if workers == 1:
            for index, (cohort, info) in enumerate(zip(cohorts, infos, strict=True), start=1):
                _accumulate_cohort(state, cohort, info)
                if index % 50 == 0:
                    print(f"  {index}/{len(cohorts)} cohorts", flush=True)
    finally:
        if shard_dir is not None:
            shutil.rmtree(shard_dir, ignore_errors=True)

    net_rows = state.net
    stress_rows = state.stress
    source_counts = state.sources
    round_trips = state.round_trips
    unit_rows = state.unit_rows
    unit_daily = state.unit_daily
    cohort_rows = state.cohort_rows
    payoff_error = state.payoff_error
    fallbacks = state.fallbacks
    per_trade_frames = state.per_trade_frames

    # ---- the strategy series -----------------------------------------------------
    frames: dict[tuple[str, str, str], pd.Series] = {}
    exposure: dict[tuple[str, str], dict] = {}
    for portfolio in PORTFOLIOS:
        for capital in CAPITALS:
            portfolio_key = (portfolio, capital)
            gross_1 = _strategy_rows(net_rows["S1"].get(portfolio_key, {}), end_ts)
            if gross_1.empty:
                continue
            frames[("S0", portfolio, capital)] = strategy(
                monthly, 0, portfolio, capital, end_ts)
            for scenario in ("S1", "S2", "S3"):
                frames[(scenario, portfolio, capital)] = _strategy_rows(
                    net_rows[scenario].get(portfolio_key, {}), end_ts)
            # The exposure is overlap-averaged through the same call as the gross, so the
            # break-even numerator and denominator share cohorts and months.
            exposure[portfolio_key] = {
                "monthly": _strategy_rows(unit_rows.get(portfolio_key, {}), end_ts),
                "daily": unit_daily.get(portfolio_key, {}),
            }

    # ---- outputs ----------------------------------------------------------------
    tables = results_dir("costs", "tables")
    figures = results_dir("costs", "figures")
    _write_monthly(frames, tables / f"{label}_monthly_returns.parquet")

    scenario_rows = []
    for scenario in SCENARIOS:
        for portfolio in PORTFOLIOS:
            for capital in CAPITALS:
                series = frames.get((scenario, portfolio, capital))
                if series is None or series.empty:
                    continue
                scenario_rows.append(
                    {"scenario": scenario, "portfolio": portfolio, "capital": capital,
                     "wait": SCENARIO_WAIT[scenario], **_stat_row(series, lags)}
                )
    scenario_frame = pd.DataFrame(scenario_rows)
    scenario_frame.to_csv(tables / f"{label}_scenarios.csv", index=False)
    (tables / f"{label}_scenarios.md").write_text(
        _markdown(scenario_frame, f"{label}: S0-S3 scenario statistics"))

    breakeven = _breakeven(frames, round_trips, exposure, end_ts)
    breakeven.to_csv(tables / f"{label}_breakeven_by_decade.csv", index=False)

    sources = _source_table(source_counts)
    sources.to_csv(tables / f"{label}_spread_sources.csv", index=False)

    stress = _stress(stress_rows, end_ts, lags)
    stress.to_csv(tables / f"{label}_stress.csv", index=False)

    cohort_frame = pd.DataFrame(cohort_rows)
    cohort_frame.to_csv(tables / f"{label}_cohort_returns.csv", index=False)

    if per_trade_frames:
        per_trade = pd.concat(per_trade_frames, ignore_index=True)
        per_trade.to_parquet(tables / f"{label}_trades.parquet")

    # The months of the strategy series: top20 when the run reports it (the base's
    # reading), else the first reported portfolio's S1 rows, else none.
    reference = frames.get(("S1", "top20", "committed"))
    if reference is None:
        reference = next(
            (series for (scenario, _portfolio, capital), series in frames.items()
             if scenario == "S1" and capital == "committed"), None)

    figure = _figure(frames, figures / f"{label}_gross_vs_net.png", label)

    def _rel(path: Path) -> str:
        """The path relative to the checkout when it is inside it, else as written."""
        try:
            return str(path.relative_to(ROOT))
        except ValueError:
            return str(path)

    summary = {
        "label": label,
        "cohorts_root": str(cohorts_root),
        "cohorts": len(cohorts),
        "first_cohort": cohorts[0],
        "last_cohort": cohorts[-1],
        "start": start,
        "end": end,
        "zero_costs": bool(zero_costs),
        "max_payoff_reconstruction_error": payoff_error,
        "month_end_fallbacks": fallbacks,
        "months": len(reference) if reference is not None else 0,
        "outputs": {
            "monthly_returns": _rel(tables / f"{label}_monthly_returns.parquet"),
            "scenarios": _rel(tables / f"{label}_scenarios.csv"),
            "breakeven": _rel(tables / f"{label}_breakeven_by_decade.csv"),
            "spread_sources": _rel(tables / f"{label}_spread_sources.csv"),
            "stress": _rel(tables / f"{label}_stress.csv"),
            "cohort_returns": _rel(tables / f"{label}_cohort_returns.csv"),
            "figure": _rel(figure),
        },
    }
    (tables / f"{label}_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return {"frames": frames, "scenarios": scenario_frame, "breakeven": breakeven,
            "sources": sources, "stress": stress, "cohorts": cohort_frame,
            "summary": summary}


# --------------------------------------------------------------------------------------
# Shard workers: the same cohort_costs, one child per shard
# --------------------------------------------------------------------------------------
def _shard_cohorts(cohorts: list[str], workers: int,
                   cohorts_root: Path | None = None) -> list[list[str]]:
    """Partition cohorts into contiguous, approximately cost-balanced shards.

    Round-robin shards balance the monotone workload but destroy the per-year panel
    caches: adjacent cohorts share almost their whole CRSP window, while round-robin
    neighbours are years apart.  Cohort cost grows with the size of its pair cache, but
    the vectorized kernels scale sublinearly; a square root of the file size is a better
    wall-clock proxy than the raw byte count.  Without file sizes (the synthetic test
    caches), contiguous equal-count blocks still preserve locality and exact coverage.
    """
    workers = max(1, min(workers, len(cohorts)))
    if not cohorts:
        return []
    weights = np.ones(len(cohorts))
    if cohorts_root is not None:
        for index, cohort in enumerate(cohorts):
            try:
                size = (Path(cohorts_root) / cohort / "pairs.parquet").stat().st_size
                weights[index] = max(1.0, float(size))
            except OSError:
                weights[index] = 1
    total = float(weights.sum())
    cumulative = np.cumsum(weights)
    cuts = [0]
    for shard in range(1, workers):
        target = total * shard / workers
        cut = int(np.searchsorted(cumulative, target, side="left"))
        cut = max(cuts[-1], min(cut, len(cohorts) - (workers - shard)))
        cuts.append(cut)
    cuts.append(len(cohorts))
    return [cohorts[cuts[index]:cuts[index + 1]] for index in range(workers)]


def _shard_command(path: Path) -> list[str]:
    """The child command line: this interpreter, through this module's own driver."""
    return [sys.executable, "-m", "project.extension.costs", "--shard-file", str(path)]


def _shard_env() -> dict[str, str]:
    """The child environment: one BLAS thread each and this checkout's ``src`` on the path."""
    env = dict(os.environ)
    for variable in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
                     "NUMEXPR_NUM_THREADS", "NUMBA_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
        env.setdefault(variable, "1")
    src = str(ROOT / "src")
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = src if not existing else src + os.pathsep + existing
    return env


def _tail(path: Path, lines: int = 20) -> str:
    """The last ``lines`` lines of a shard log, for the parent's failure message."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""
    return "\n".join(text.splitlines()[-lines:])


def _run_shards(cohorts_root: Path, cohorts: list[str], cfg: dict, zero_costs: bool,
                workers: int, label: str, consume=None) -> Path:
    """Cost the cohorts in at most ``workers`` children, one shard of cohorts per child.

    Each child pickles every cohort's ``cohort_costs`` result to ``<cohort>.pkl`` in a
    temporary directory under the run's git-ignored results tree and returns that
    directory.  A child that fails makes the run fail with its log, and the directory is
    kept so the log survives.
    """
    parent = results_dir("costs", "tables").parent
    shard_dir = Path(tempfile.mkdtemp(prefix=f".{label}-shards-", dir=parent))
    payloads: list[tuple[Path, list[str]]] = []
    for index, batch in enumerate(_shard_cohorts(cohorts, workers, cohorts_root)):
        path = shard_dir / f"shard-{index:02d}.json"
        path.write_text(json.dumps({
            "cohorts_root": str(cohorts_root),
            "cohorts": batch,
            "zero_costs": bool(zero_costs),
            "cfg": cfg,
        }) + "\n")
        payloads.append((path, batch))

    env = _shard_env()
    running: list[tuple[subprocess.Popen, Path, list[str], Path]] = []
    pending = list(payloads)
    errors: list[str] = []
    next_result = 0

    def consume_ready() -> None:
        nonlocal next_result
        if consume is None:
            return
        while next_result < len(cohorts):
            cohort = cohorts[next_result]
            if not (shard_dir / f"{cohort}.pkl").exists():
                break
            consume(cohort, _read_shard_result(shard_dir, cohort))
            next_result += 1

    try:
        with contextlib.ExitStack() as logs:
            while pending or running:
                while pending and len(running) < max(1, workers) and not errors:
                    path, batch = pending.pop(0)
                    log = path.with_suffix(".log")
                    handle = logs.enter_context(log.open("wb"))
                    proc = subprocess.Popen(_shard_command(path), stdout=handle,
                                            stderr=subprocess.STDOUT, env=env,
                                            cwd=str(ROOT))
                    running.append((proc, path, batch, log))
                if not running:
                    break
                consume_ready()
                time.sleep(0.1)
                for entry in list(running):
                    proc, path, batch, log = entry
                    if proc.poll() is None:
                        continue
                    running.remove(entry)
                    code = proc.wait()
                    if code == 0:
                        continue
                    errors.append(
                        f"costs shard {path.name} exited {code} for cohorts "
                        f"{', '.join(batch)}; see {log}\n{_tail(log)}")
            consume_ready()
    except BaseException:
        for proc, _, _, _ in running:
            if proc.poll() is None:
                proc.terminate()
        print(f"shard logs kept in {shard_dir}", file=sys.stderr)
        raise
    if errors:
        print(f"shard logs kept in {shard_dir}", file=sys.stderr)
        raise RuntimeError(f"{len(errors)} costs shard(s) failed; first:\n{errors[0]}")
    consume_ready()
    if consume is not None and next_result != len(cohorts):
        raise RuntimeError(f"costs shards finished without {len(cohorts) - next_result} cohort result(s)")
    return shard_dir


def _read_shard_result(shard_dir: Path, cohort: str) -> dict:
    """Load one cohort result and its columnar per-trade sidecar."""
    path = shard_dir / f"{cohort}.pkl"
    try:
        with path.open("rb") as handle:
            info = pickle.load(handle)
    except (OSError, EOFError, pickle.UnpicklingError) as error:
        raise RuntimeError(f"costs shard did not write cohort {cohort}: {path}") from error
    trades_path = shard_dir / f"{cohort}.trades.parquet"
    if trades_path.exists():
        info["trades"][1] = pd.read_parquet(trades_path)
    path.unlink(missing_ok=True)
    trades_path.unlink(missing_ok=True)
    return info


def _shard_results(shard_dir: Path, cohorts: list[str]):
    """Load the results in the original cohort order, deleting each as it is read."""
    for cohort in cohorts:
        yield _read_shard_result(shard_dir, cohort)


def _run_shard(path: Path) -> int:
    """The shard child: cost its cohorts and pickle each result beside the shard file."""
    payload = json.loads(Path(path).read_text())
    root = Path(payload["cohorts_root"])
    output = Path(path).parent
    for cohort in payload["cohorts"]:
        started = time.time()
        try:
            info = cohort_costs(root / cohort, cohort, payload["cfg"],
                                zero_costs=bool(payload["zero_costs"]))
        except Exception:
            print(f"costs shard: cohort {cohort} failed", file=sys.stderr, flush=True)
            raise
        _pack_result_series(info)
        trades = info["trades"].get(1)
        trades_path = output / f"{cohort}.trades.parquet"
        if trades is not None and not trades.empty:
            trades_tmp = output / f"{cohort}.trades.parquet.tmp"
            trades.to_parquet(trades_tmp)
            os.replace(trades_tmp, trades_path)
            # Moving the wide cost columns as columnar parquet avoids most of the
            # pickle/object serialization cost.  The pickle is written last and is
            # therefore the completion marker for both files.
            info["trades"][1] = trades.iloc[0:0].copy()
        pkl_tmp = output / f"{cohort}.pkl.tmp"
        with pkl_tmp.open("wb") as handle:
            pickle.dump(info, handle, protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(pkl_tmp, output / f"{cohort}.pkl")
        print(f"[costed] {cohort} {time.time() - started:.2f}s", flush=True)
    return 0


def _cohort_rows(info: dict) -> list[dict]:
    """One row per portfolio and capital: the cohort's gross and net six-month return."""
    rows = []
    frame = info["trades"].get(1)
    if frame is None or frame.empty:
        return rows
    masks = portfolio_masks(frame["rank"].to_numpy(np.int64), info["n_pairs"])
    payoff = frame["payoff"].to_numpy(float)
    for portfolio in PORTFOLIOS:
        mask = masks[portfolio]
        if not mask.any():
            continue
        spread = frame["cost_spread"].to_numpy(float)[mask].sum()
        commission = frame["cost_commission"].to_numpy(float)[mask].sum()
        borrow = frame["cost_borrow"].to_numpy(float)[mask].sum()
        denominators = {
            "committed": info["selected"][portfolio],
            "employed": info["n_opened"].get(1, {}).get(portfolio, 0),
        }
        for capital, denominator in denominators.items():
            if not denominator:
                continue
            rows.append(
                {
                    "cohort": info["cohort"],
                    "portfolio": portfolio,
                    "capital": capital,
                    "n_pairs": info["n_pairs"],
                    "n_selected": info["selected"][portfolio],
                    "n_opened": info["n_opened"].get(1, {}).get(portfolio, 0),
                    "gross_6m": float(payoff[mask].sum() / denominator),
                    "net_s2_6m": float((payoff[mask].sum() - spread - commission) / denominator),
                    "net_s3_6m": float(
                        (payoff[mask].sum() - spread - commission - borrow) / denominator),
                    "cost_spread": float(spread / denominator),
                    "cost_commission": float(commission / denominator),
                    "cost_borrow": float(borrow / denominator),
                }
            )
    return rows


def _write_monthly(frames: dict, path: Path) -> None:
    """The shared monthly schema plus a ``scenario`` column."""
    rows = []
    for (scenario, portfolio, capital), series in sorted(frames.items()):
        if series is None or series.empty:
            continue
        rows.append(
            pd.DataFrame(
                {
                    "wait": SCENARIO_WAIT[scenario],
                    "portfolio": portfolio,
                    "capital": capital,
                    "month_end": pd.DatetimeIndex(series.index),
                    "monthly_return": series.to_numpy(float),
                    "scenario": scenario,
                }
            )
        )
    frame = pd.concat(rows, ignore_index=True)
    frame["month_end"] = pd.to_datetime(frame["month_end"])
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(path)


def _net_at_breakeven(daily: dict, capital: str, months, spread: float,
                      end_ts: pd.Timestamp) -> float:
    """The compounded mean monthly net at ``spread``, from the unit-spread daily series.

    ``daily`` maps each cohort's key to ``(cal, series)``: the same book, calendar and
    cohort population the exposure sums come from.  ``scenario_monthly`` re-compounds the
    net series at ``spread_scale = spread`` with commission and borrow off, so the result
    is zero only up to the linearisation of the cost model and is the check on it.  A
    cohort with no wait-1 trade (``cal`` is ``None`` and ``series`` is its cached gross)
    has no spread to charge, so its net rows are its gross rows.
    """
    if not np.isfinite(spread) or not daily:
        return float("nan")
    rows = {}
    for cohort_key, (cal, series) in daily.items():
        if cal is None:
            rows[cohort_key] = _unpack_series(series)
        else:
            rows[cohort_key] = scenario_monthly(series, cal, capital, spread, 0.0, 0.0)
    net = _strategy_rows(rows, end_ts)
    if net.empty:
        return float("nan")
    part = net.reindex(months)
    if part.isna().any():
        raise ValueError(
            "the net at the break-even does not cover the gross months it is checked on"
        )
    return float(part.mean())


def _breakeven(frames: dict, round_trips: dict, exposure: dict,
               end_ts: pd.Timestamp) -> pd.DataFrame:
    """Break-even effective spread by decade, a ratio of matched sums.

    For each portfolio and capital, a decade's break-even is
    ``sum_m G_m / sum_m U_m`` over the months ``m`` the period and the strategy share,
    where ``G`` is the overlap-averaged S1 gross return and ``U`` the overlap-averaged
    unit-spread exposure (see the module docstring).  The sums are written out so a pooled
    value can be rebuilt from the table, and ``net_at_breakeven`` re-compounds the net at
    ``s*`` as the linearisation check.  The paper's ``implied_spread`` is its S0 - S1 gap
    over the same exposure.  ``round_trips`` counts trades and active pairs per decade and
    portfolio; they are informational and do not enter the ratio.
    """
    rows = []
    for portfolio in PORTFOLIOS:
        for capital in CAPITALS:
            key = (portfolio, capital)
            gross_1 = frames.get(("S1", portfolio, capital))
            gross_0 = frames.get(("S0", portfolio, capital))
            if gross_1 is None or gross_1.empty:
                continue
            unit = exposure.get(key, {}).get("monthly")
            if unit is None or unit.empty:
                continue
            # The numerator and the denominator must cover the same months.  The paper's
            # S0 - S1 reading is taken on the months its cached S0 series also covers, but
            # it never narrows the estimand's own period.
            months = gross_1.index.intersection(unit.index)
            for decade in sorted({_decade_of(month) for month in gross_1.index}):
                part = months[np.asarray([_decade_of(month) == decade for month in months])]
                if len(part) == 0:
                    continue
                gross_sum = float(gross_1.loc[part].sum())
                exposure_sum = float(unit.loc[part].sum())
                spread = gross_sum / exposure_sum if exposure_sum > 0.0 else float("nan")
                counts = round_trips.get(decade, {}).get(portfolio, [0.0, 0.0])
                trips, pairs = float(counts[0]), float(counts[1])
                row = {
                    "decade": decade,
                    "portfolio": portfolio,
                    "capital": capital,
                    "n_months": len(part),
                    "round_trips": int(trips),
                    "active_pairs": int(pairs),
                    "round_trips_per_pair": trips / pairs if pairs else float("nan"),
                    "gross_sum": gross_sum,
                    "exposure_sum": exposure_sum,
                    "breakeven_spread": spread,
                    "net_at_breakeven": _net_at_breakeven(
                        exposure.get(key, {}).get("daily", {}), capital, part, spread,
                        end_ts),
                }
                if gross_0 is not None and not gross_0.empty:
                    same = part.intersection(gross_0.index)
                    gap = float((gross_0.loc[same] - gross_1.loc[same]).sum())
                    same_exposure = float(unit.loc[same].sum())
                    row["s0_minus_s1_sum"] = gap
                    row["implied_spread"] = (
                        gap / same_exposure if same_exposure > 0.0 else float("nan")
                    )
                rows.append(row)
    return pd.DataFrame(rows)


def _source_table(counts: dict) -> pd.DataFrame:
    """Spread-source shares by decade, for the whole window and for executions."""
    rows = []
    for population in ("leg_day", "execution"):
        for decade in sorted({key[0] for key in counts}):
            names = [name for name in (*SPREAD_SOURCES, "none")
                     if (decade, population, name) in counts]
            total = sum(counts[(decade, population, name)] for name in names)
            if not total:
                continue
            for name in names:
                count = counts[(decade, population, name)]
                rows.append({"decade": decade, "population": population, "source": name,
                             "count": int(count), "share": float(count / total)})
    return pd.DataFrame(rows)


def _stress(stress_rows: dict, end_ts: pd.Timestamp, lags: int) -> pd.DataFrame:
    """S3 under ``stress.spread_multipliers`` x ``stress.borrow_fee_bp_per_year``.

    Compounding makes the net series non-linear in the spread and the fee, so each grid
    point is rebuilt from the per-cohort daily arrays (``cohort_costs`` returns those
    cohort rows) rather than scaled from the base components.
    """
    rows = []
    for (multiplier, fee, portfolio, capital), by_cohort in sorted(stress_rows.items()):
        series = _strategy_rows(by_cohort, end_ts)
        if series.empty:
            continue
        rows.append(
            {
                "portfolio": portfolio,
                "capital": capital,
                "spread_multiplier": float(multiplier),
                "borrow_fee_bp_per_year": float(fee),
                **_stat_row(series, lags),
            }
        )
    return pd.DataFrame(rows)


def _default_cohorts_root(replication_root: Path | None = None) -> Path:
    """``<replication-root>/vol_common/cohorts`` (this checkout's own cache by default)."""
    root = REPLICATION_DIR if replication_root is None else Path(replication_root)
    return root / "vol_common" / "cohorts"


def main(argv: list[str] | None = None) -> int:
    """``python scripts/04_extend.py costs [--cohorts-root DIR] [--replication-root DIR] ...``."""
    parser = argparse.ArgumentParser(
        prog="04_extend.py costs",
        description="S0-S3 net returns, break-even spread and the spread-source shares.",
    )
    parser.add_argument("--cohorts-root", type=Path, default=None,
                        help="cohort cache root (default: <replication-root>/vol_common/cohorts)")
    parser.add_argument("--replication-root", type=Path, default=REPLICATION_DIR,
                        help="replication cache root holding vol_common "
                             "(default: data/processed/replication)")
    parser.add_argument("--start", default="1963-07", help="first cohort, YYYY-MM")
    parser.add_argument("--end", default="2002-12", help="last cohort, YYYY-MM")
    parser.add_argument("--label", default="replication", help="output file label")
    parser.add_argument("--zero-costs", action="store_true",
                        help="switch every cost off: the S2 = S3 = S1 identity check")
    parser.add_argument("--workers", type=int, default=1,
                        help="cohort shard workers (default 1: serial, in this process; "
                             f"node cap {MAX_CORES})")
    parser.add_argument("--shard-file", type=Path, default=None,
                        help="internal: cost one shard of cohorts into pickles")
    args = parser.parse_args(argv)

    if args.shard_file is not None:
        return _run_shard(args.shard_file)

    root = args.cohorts_root or _default_cohorts_root(args.replication_root)
    result = run(root, args.start, args.end, args.label, zero_costs=args.zero_costs,
                 workers=cap_workers(args.workers))
    summary = result["summary"]
    print(f"{summary['cohorts']} cohorts {summary['first_cohort']}..{summary['last_cohort']} "
          f"-> {summary['outputs']['scenarios']}")
    print(f"max |reconstructed payoff - cached payoff| = "
          f"{summary['max_payoff_reconstruction_error']:.3e}")
    return 0


if __name__ == "__main__":  # pragma: no cover - the driver runs this through 04_extend
    raise SystemExit(main())
