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

Cost per trade
--------------
At each execution -- the open and the close -- every leg pays half its own execution
day's spread plus the one-way commission, on the value it trades.  That value is $1 per
leg at the open (the engine's $1-long/$1-short trade) and the leg's compounded value at
the close, so a position that has doubled pays twice the exit cost.  The execution day
is ``cal[open_day]`` / ``cal[close_day]``: the engine opens at the close of ``open_day``
and exits at the close of ``close_day``, and under the wait-1 rule ``open_day`` is
already the day *after* the signal (``project.models.simulate_cohort``).

S3 adds ``borrow_fee_bp_per_year`` of the short leg's value for each day held, over
``borrow_fee_day_count`` (a 360-day year), charged on the start-of-day value across the
days ``open_day+1 .. close_day`` -- exactly the days the short is on the book.

Monthly attribution
-------------------
The monthly net series is an **attribution of costs to months, not a re-simulation**.
The cohort's gross monthly return is taken unchanged from the cache (the engine's own
``project.evaluation.portfolio_monthly``, averaged over the overlapping cohorts by
``project.table7.strategy_series``) and each cost is subtracted from the month it is
incurred in: entry and exit costs in their execution month, borrow fees day by day and
therefore pro rata by month.  The capital denominator is the engine's:

* ``committed`` -- the number of pairs the portfolio selects (the paper's ``N`` in
  "scales the portfolio payoffs by the number of pairs that are selected"), so a day's
  cost is ``dollars / N``;
* ``employed`` -- the dollar value of each book at the close of that day, ``sum_p L_p``
  for a long-leg cost and ``sum_p S_p`` for a short-leg one, matching
  ``portfolio_monthly``'s ``sum dL / sum L - sum dS / sum S``.  The same dollar cost is
  therefore a bigger drag on the short book, as the engine's own weighting implies.

The daily drags are summed within the calendar month and subtracted from the gross
monthly return.  With every cost set to zero the drags are identically zero, so S2 and
S3 reproduce S1 exactly -- the identity the tests check.

Usage
-----
``python scripts/04_extend.py costs [--cohorts-root DIR] [--start YYYY-MM]
[--end YYYY-MM] [--label NAME]``; the default is the replication's cache,
1963-07..2002-12, label ``replication``.  Outputs go to
``results/extension/costs/{tables,figures}``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

from project.data import RAW_DAILY_DIR, load_daily, trading_calendar
from project.evaluation import overlap_average, summary_stats
from project.extension import ext_config, results_dir
from project.paths import ROOT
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
    usable = (
        np.isfinite(high) & np.isfinite(low) & (high > 0.0) & (low > 0.0) & (high >= low)
    )
    high = np.where(usable, high, np.nan)
    low = np.where(usable, low, np.nan)
    prev_high = np.vstack([np.full((1, high.shape[1]), np.nan), high[:-1]])
    prev_low = np.vstack([np.full((1, low.shape[1]), np.nan), low[:-1]])
    with np.errstate(invalid="ignore", divide="ignore"):
        beta = np.log(high / low) ** 2 + np.log(prev_high / prev_low) ** 2
        gamma = np.log(np.maximum(high, prev_high) / np.minimum(low, prev_low)) ** 2
        alpha = (np.sqrt(2.0 * beta) - np.sqrt(beta)) / _CS_K - np.sqrt(gamma / _CS_K)
    # exp(alpha) overflows only for absurd ranges, and the estimator is bounded by 2.
    clipped = np.clip(alpha, -50.0, 50.0)
    with np.errstate(over="ignore", invalid="ignore"):
        estimate = 2.0 * (np.exp(clipped) - 1.0) / (1.0 + np.exp(clipped))
    estimate = np.where(alpha < 0.0, 0.0, estimate)
    return np.where(np.isfinite(estimate), estimate, np.nan)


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


# --------------------------------------------------------------------------------------
# Panel access
# --------------------------------------------------------------------------------------
def read_quotes(start, end, permnos) -> pd.DataFrame:
    """CRSP quote and range columns for ``permnos`` over ``[start, end]``.

    Only the years the window touches are opened, only seven columns are materialised,
    and the permno list is pushed into the parquet filter -- never the whole daily panel.
    """
    import pyarrow.dataset as ds

    columns = ["permno", "date", "dlyprc", "dlybid", "dlyask", "dlyhigh", "dlylow"]
    wanted = sorted({int(p) for p in permnos})
    start_ts, end_ts = pd.Timestamp(start), pd.Timestamp(end)
    files = [
        RAW_DAILY_DIR / f"{year}.parquet"
        for year in range(start_ts.year, end_ts.year + 1)
    ]
    files = [path for path in files if path.exists()]
    if not wanted or not files:
        return pd.DataFrame(columns=columns)
    dataset = ds.dataset(files, format="parquet")
    flt = (
        (ds.field("dlycaldt") >= start_ts.date())
        & (ds.field("dlycaldt") <= end_ts.date())
        & ds.field("permno").isin(wanted)
    )
    frame = dataset.to_table(
        filter=flt,
        columns=["permno", "dlycaldt", "dlyprc", "dlybid", "dlyask", "dlyhigh", "dlylow"],
        use_threads=False,
    ).to_pandas(self_destruct=True)
    frame = frame.rename(columns={"dlycaldt": "date"})
    frame["date"] = pd.to_datetime(frame["date"])
    return frame


def read_returns(start, end, permnos) -> pd.DataFrame:
    """The engine's own daily returns for ``permnos`` over ``[start, end]``.

    ``project.data.load_daily`` on the processed panel: the same ``ret`` column
    ``simulate_cohort`` reads, with the permno pushdown filter.
    """
    return load_daily(start, end, ["permno", "date", "ret"], permnos=permnos)


# --------------------------------------------------------------------------------------
# Spread panel
# --------------------------------------------------------------------------------------
def _wide(frame: pd.DataFrame, dates, permnos, column: str) -> np.ndarray:
    """``frame`` as a (len(dates) x len(permnos)) float array, NaN where absent."""
    if frame.empty:
        return np.full((len(dates), len(permnos)), np.nan)
    wide = frame.pivot(index="date", columns="permno", values=column)
    return wide.reindex(index=pd.DatetimeIndex(dates), columns=list(permnos)).to_numpy(float)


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
def selected_counts(n_pairs: int) -> dict[str, int]:
    """Number of pairs each portfolio selects: the engine's committed denominator ``N``."""
    counts = {}
    for name in PORTFOLIOS:
        wanted = PORTFOLIO_RANKS[name]
        counts[name] = n_pairs if wanted is None else sum(1 for r in wanted if r <= n_pairs)
    return counts


def portfolio_masks(ranks) -> dict[str, np.ndarray]:
    """Bool mask over trades for each portfolio."""
    ranks = np.asarray(ranks, dtype=np.int64)
    masks = {}
    for name in PORTFOLIOS:
        wanted = PORTFOLIO_RANKS[name]
        masks[name] = (
            np.ones(len(ranks), dtype=bool) if wanted is None
            else np.isin(ranks, np.asarray(list(wanted), dtype=np.int64))
        )
    return masks


def _safe_ratio(numerator: np.ndarray, denominator: np.ndarray) -> np.ndarray:
    """``numerator / denominator``, 0 where the denominator is not positive."""
    out = np.zeros_like(numerator, dtype=float)
    good = denominator > 0
    out[good] = numerator[good] / denominator[good]
    return out


def trade_costs(
    trades: pd.DataFrame,
    spread: np.ndarray,
    returns: np.ndarray,
    commission_bp,
    borrow_fee_bp_per_year: float,
    borrow_fee_day_count: float,
    masks: dict[str, np.ndarray] | None = None,
) -> dict:
    """Per-trade and per-portfolio-per-day costs of one cohort's trades.

    ``trades`` needs ``open_day``, ``close_day`` (0-based positions in the arrays'
    day axis), ``long_col`` / ``short_col`` (0-based columns of ``spread`` and
    ``returns``) and ``rank``.  ``commission_bp`` is the one-way commission of each day.

    Returns a dict with

    ``per_trade``
        a frame with ``long_value`` / ``short_value`` (the leg values at the close),
        ``cost_spread``, ``cost_commission``, ``cost_borrow`` and ``cost_total``, in
        dollars on the engine's $1-per-leg trade;
    ``daily``
        ``{portfolio: {component: dollars per day}}``, split by leg where the employed
        capital needs it (``spread_long``, ``spread_short``, ``commission_long``,
        ``commission_short``, ``borrow_short``);
    ``book``
        ``{portfolio: (long book, short book)}`` dollar values at the close of each day.
    """
    n_trades = len(trades)
    n_days = np.asarray(spread).shape[0]
    columns = ["long_value", "short_value", "cost_spread", "cost_commission",
               "cost_borrow", "cost_total"]
    if n_trades == 0:
        return {
            "per_trade": pd.DataFrame({c: np.zeros(0) for c in columns}),
            "daily": {},
            "book": {},
        }

    open_day = trades["open_day"].to_numpy(np.int64)
    close_day = trades["close_day"].to_numpy(np.int64)
    long_col = trades["long_col"].to_numpy(np.int64)
    short_col = trades["short_col"].to_numpy(np.int64)
    if masks is None:
        masks = portfolio_masks(trades["rank"].to_numpy(np.int64))
    commission_bp = np.asarray(commission_bp, dtype=float)
    commission = commission_bp / 1e4
    half_spread = 0.5 * np.asarray(spread, dtype=float)
    returns = np.where(np.isfinite(returns), returns, 0.0)

    # Entry: $1 per leg, so the cost is the day's half spread plus the commission.
    entry_spread = half_spread[open_day, long_col] + half_spread[open_day, short_col]
    entry_commission = 2.0 * commission[open_day]
    # Exit: the same rates on each leg's compounded value, applied on the close day.
    exit_long_spread = half_spread[close_day, long_col]
    exit_short_spread = half_spread[close_day, short_col]
    exit_commission = commission[close_day]

    daily_fee = float(borrow_fee_bp_per_year) / 1e4 / float(borrow_fee_day_count)
    borrow = np.zeros(n_trades)
    long_value = np.ones(n_trades)
    short_value = np.ones(n_trades)
    exit_spread = np.zeros(n_trades)
    exit_fee = np.zeros(n_trades)

    names = list(masks)
    keys = ("spread_long", "spread_short", "commission_long", "commission_short",
            "borrow_short")
    daily = {name: {key: np.zeros(n_days) for key in keys} for name in names}
    book = {name: (np.zeros(n_days), np.zeros(n_days)) for name in names}

    for name in names:
        mask = masks[name]
        np.add.at(daily[name]["spread_long"], open_day[mask],
                  half_spread[open_day[mask], long_col[mask]])
        np.add.at(daily[name]["spread_short"], open_day[mask],
                  half_spread[open_day[mask], short_col[mask]])
        np.add.at(daily[name]["commission_long"], open_day[mask], commission[open_day[mask]])
        np.add.at(daily[name]["commission_short"], open_day[mask], commission[open_day[mask]])

    for day in range(n_days):
        accruing = (open_day < day) & (close_day >= day)
        if accruing.any():
            if daily_fee != 0.0:
                fee = short_value[accruing] * daily_fee
                borrow[accruing] += fee
                for name in names:
                    part = accruing & masks[name]
                    if part.any():
                        daily[name]["borrow_short"][day] += float(
                            short_value[part].sum() * daily_fee)
            long_value[accruing] *= 1.0 + returns[day, long_col[accruing]]
            short_value[accruing] *= 1.0 + returns[day, short_col[accruing]]

        closing = close_day == day
        if closing.any():
            leg_spread = (
                long_value[closing] * exit_long_spread[closing]
                + short_value[closing] * exit_short_spread[closing]
            )
            exit_spread[closing] = leg_spread
            exit_fee[closing] = (long_value[closing] + short_value[closing]) * exit_commission[closing]
            for name in names:
                part = closing & masks[name]
                if not part.any():
                    continue
                daily[name]["spread_long"][day] += float(
                    (long_value[part] * exit_long_spread[part]).sum())
                daily[name]["spread_short"][day] += float(
                    (short_value[part] * exit_short_spread[part]).sum())
                daily[name]["commission_long"][day] += float(
                    (long_value[part] * exit_commission[part]).sum())
                daily[name]["commission_short"][day] += float(
                    (short_value[part] * exit_commission[part]).sum())

        on_book = (open_day <= day) & (close_day >= day)
        if on_book.any():
            for name in names:
                part = on_book & masks[name]
                if part.any():
                    book[name][0][day] = float(long_value[part].sum())
                    book[name][1][day] = float(short_value[part].sum())

    cost_spread = entry_spread + exit_spread
    cost_commission = entry_commission + exit_fee
    per_trade = pd.DataFrame(
        {
            "long_value": long_value,
            "short_value": short_value,
            "cost_spread": cost_spread,
            "cost_commission": cost_commission,
            "cost_borrow": borrow,
            "cost_total": cost_spread + cost_commission + borrow,
        }
    )
    return {"per_trade": per_trade, "daily": daily, "book": book}


def monthly_sum(values, cal) -> pd.Series:
    """Sum a daily array within each calendar month, indexed by month end."""
    index = pd.DatetimeIndex(cal)
    series = pd.Series(np.asarray(values, dtype=float), index=index)
    grouped = series.groupby(index.to_period("M")).sum()
    grouped.index = grouped.index.to_timestamp(how="end").normalize()
    return grouped


def monthly_drags(daily: dict, book: dict, cal, selected: dict[str, int]) -> dict:
    """Each portfolio's and capital's monthly cost drag, per component.

    ``committed`` divides a day's dollars by the portfolio's selected-pair count;
    ``employed`` divides each leg's dollars by that book's value at the close of the day.
    The daily ratios are summed within the month, which is the attribution the module
    documents: with zero costs every drag is zero.
    """
    out: dict[tuple[str, str, str], pd.Series] = {}
    for name in PORTFOLIOS:
        if name not in daily:
            continue
        dollars = daily[name]
        spread_daily = dollars["spread_long"] + dollars["spread_short"]
        commission_daily = dollars["commission_long"] + dollars["commission_short"]
        borrow_daily = dollars["borrow_short"]
        long_book, short_book = book[name]
        n_selected = selected.get(name, 0)
        ratios = {
            "committed": {
                "spread": spread_daily / n_selected if n_selected else np.zeros_like(spread_daily),
                "commission": (
                    commission_daily / n_selected if n_selected else np.zeros_like(commission_daily)
                ),
                "borrow": borrow_daily / n_selected if n_selected else np.zeros_like(borrow_daily),
            },
            "employed": {
                "spread": (
                    _safe_ratio(dollars["spread_long"], long_book)
                    + _safe_ratio(dollars["spread_short"], short_book)
                ),
                "commission": (
                    _safe_ratio(dollars["commission_long"], long_book)
                    + _safe_ratio(dollars["commission_short"], short_book)
                ),
                "borrow": _safe_ratio(borrow_daily, short_book),
            },
        }
        for capital, components in ratios.items():
            for component, values in components.items():
                out[(name, capital, component)] = monthly_sum(values, cal)
    return out


# --------------------------------------------------------------------------------------
# One cohort
# --------------------------------------------------------------------------------------
def _month_start(cohort: str) -> pd.Timestamp:
    return pd.Timestamp(f"{cohort}-01")


def _empty_trades() -> pd.DataFrame:
    return pd.DataFrame(columns=list(TRADE_COLUMNS))


def cohort_costs(cohort_dir: Path, cohort: str, cfg: dict, zero_costs: bool = False) -> dict:
    """Costs of one cohort's wait-1 trades under the explicit model.

    Reads ``pairs.parquet``, ``w0/w1_trades.parquet`` and ``monthly.parquet`` from
    ``cohort_dir`` and, from the panels, only the pair legs of the trades: the raw daily
    quotes and high/lows of the trading window (plus one day for the Corwin-Schultz
    ``t-1``) and the processed panel's returns for the formation and trading windows.

    ``zero_costs`` switches every cost off, the identity check: the per-trade net payoff
    is then the gross payoff and every monthly drag is zero.
    """
    pairs = pd.read_parquet(cohort_dir / "pairs.parquet")
    n_pairs = len(pairs)
    selected = selected_counts(n_pairs)
    monthly = pd.read_parquet(cohort_dir / "monthly.parquet")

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
        "drags": {},
        "sources": defaultdict(int),
        "n_opened": {},
        "payoff_error": 0.0,
    }
    for wait in (0, 1):
        frame = trades[wait]
        result["n_opened"][wait] = {
            name: int(frame.loc[portfolio_masks(frame["rank"])[name], "rank"].nunique())
            for name in PORTFOLIOS
        } if len(frame) else {name: 0 for name in PORTFOLIOS}

    frame = trades[1]
    if frame.empty:
        return result

    permnos = sorted({int(p) for p in frame["long_permno"]} | {int(p) for p in frame["short_permno"]})
    column_of = {permno: i for i, permno in enumerate(permnos)}
    frame = frame.assign(
        long_col=frame["long_permno"].map(column_of).to_numpy(np.int64),
        short_col=frame["short_permno"].map(column_of).to_numpy(np.int64),
    )

    start = _month_start(cohort)
    last_day = pd.Timestamp(frame["close_date"].max())
    cal = trading_calendar(start, last_day)
    if len(cal) == 0:  # pragma: no cover - a cache with no calendar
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
    formation = read_returns(form_start, form_end, permnos)
    formation_cal = trading_calendar(form_start, form_end)
    formation = formation[formation["date"].isin(formation_cal)]
    trading = read_returns(cal[0], cal[-1], permnos)
    quotes = read_quotes(extended[0], cal[-1], permnos)

    spread_ext, source_ext = spread_panel(
        quotes, formation, extended, permnos,
        sources=tuple(cfg.get("spread_sources", SPREAD_SOURCES)),
        formation_dates=formation_cal,
    )
    spread = spread_ext[offset:]
    source = source_ext[offset:]
    returns = _wide(trading, cal, permnos, "ret")

    commission_bp = commission_one_way_bp(cal, cfg["commission_one_way_bp"])
    borrow_bp = 0.0 if zero_costs else float(cfg["borrow_fee_bp_per_year"])
    if zero_costs:
        commission_bp = np.zeros_like(commission_bp)
        spread = np.zeros_like(spread)
    masks = portfolio_masks(frame["rank"].to_numpy(np.int64))
    costs = trade_costs(
        frame, spread, returns, commission_bp, borrow_bp,
        float(cfg["borrow_fee_day_count"]), masks=masks,
    )
    result["trades"][1] = frame.join(costs["per_trade"])
    result["payoff_error"] = float(
        np.max(np.abs(costs["per_trade"]["long_value"] - costs["per_trade"]["short_value"]
                      - frame["payoff"].to_numpy(float))))
    result["drags"] = monthly_drags(costs["daily"], costs["book"], cal, selected)
    result["sources"] = _source_counts(cal, source, frame, permnos, column_of)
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


def net_strategy(gross: pd.Series, drags: list[pd.Series]) -> pd.Series:
    """Subtract the monthly drags from a gross monthly series, month by month."""
    net = gross.astype(float).copy()
    for drag in drags:
        aligned = drag.reindex(net.index).fillna(0.0)
        net = net - aligned
    return net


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


def _count_round_trips(trades: pd.DataFrame, totals: dict[str, list[float]]) -> None:
    """Add a cohort's top-20 round trips to their execution decade.

    ``totals[decade]`` is ``[round trips, pairs opened]``; a round trip is a trade and a
    pair is counted once, in the decade of its first trade, so a pair that opens in one
    decade and closes in the next contributes one trade to each.  The break-even spread
    divides the gross return by ``2 x round trips per pair``, so the ratio is what the
    table reports.
    """
    mask = portfolio_masks(trades["rank"].to_numpy(np.int64))["top20"]
    if not mask.any():
        return
    chosen = trades.loc[mask]
    for year in pd.DatetimeIndex(chosen["open_date"]).year:
        totals[f"{int(year) // 10 * 10}s"][0] += 1.0
    for year in pd.DatetimeIndex(chosen.groupby("rank")["open_date"].min()).year:
        totals[f"{int(year) // 10 * 10}s"][1] += 1.0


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


def run(cohorts_root: Path, start: str, end: str, label: str,
        zero_costs: bool = False) -> dict:
    """Build the S0-S3 series, the break-even table, the source shares and the stress grid."""
    cfg = ext_config("costs")
    lags = int(ext_config().get("newey_west_lags", DEFAULT_NW_LAGS))
    cohorts = list_cohorts(cohorts_root, start, end)
    if not cohorts:
        raise FileNotFoundError(f"no cohorts in {cohorts_root} between {start} and {end}")
    end_ts = pd.Timestamp(pd.Period(str(end), freq="M").end_time).normalize()

    monthly = load_cohort_monthly(cohorts_root, cohorts)
    drags: dict[tuple[pd.Timestamp, str, str, str], pd.Series] = {}
    source_counts: dict[tuple[str, str, str], int] = defaultdict(int)
    round_trips: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    cohort_rows: list[dict] = []
    payoff_error = 0.0
    per_trade_frames: list[pd.DataFrame] = []

    for index, cohort in enumerate(cohorts, start=1):
        info = cohort_costs(cohorts_root / cohort, cohort, cfg, zero_costs=zero_costs)
        key = _month_start(cohort) + pd.offsets.MonthEnd(0)
        for (portfolio, capital, component), series in info["drags"].items():
            drags[(key, portfolio, capital, component)] = series
        for source_key, count in info["sources"].items():
            source_counts[source_key] += count
        payoff_error = max(payoff_error, info["payoff_error"])
        if info["trades"]:
            _count_round_trips(info["trades"][1], round_trips)
            per_trade_frames.append(
                info["trades"][1].assign(cohort=cohort)
            )
        cohort_rows.extend(_cohort_rows(info))
        if index % 50 == 0:
            print(f"  {index}/{len(cohorts)} cohorts", flush=True)

    # ---- the strategy series -----------------------------------------------------
    frames: dict[tuple[str, str, str], pd.Series] = {}
    components: dict[tuple[str, str], dict[str, pd.Series]] = {}
    for portfolio in PORTFOLIOS:
        for capital in CAPITALS:
            gross_0 = strategy(monthly, 0, portfolio, capital, end_ts)
            gross_1 = strategy(monthly, 1, portfolio, capital, end_ts)
            if gross_1.empty:
                continue
            parts = {}
            for component in COMPONENTS:
                by_cohort = {
                    cohort_key: series
                    for (cohort_key, p, c, comp), series in drags.items()
                    if p == portfolio and c == capital and comp == component
                }
                parts[component] = overlap_average(by_cohort).reindex(gross_1.index).fillna(0.0)
            components[(portfolio, capital)] = parts
            frames[("S0", portfolio, capital)] = gross_0
            frames[("S1", portfolio, capital)] = gross_1
            frames[("S2", portfolio, capital)] = net_strategy(
                gross_1, [parts["spread"], parts["commission"]])
            frames[("S3", portfolio, capital)] = net_strategy(
                gross_1, [parts["spread"], parts["commission"], parts["borrow"]])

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

    breakeven = _breakeven(frames, round_trips)
    breakeven.to_csv(tables / f"{label}_breakeven_by_decade.csv", index=False)

    sources = _source_table(source_counts)
    sources.to_csv(tables / f"{label}_spread_sources.csv", index=False)

    stress = _stress(frames, components, cfg, lags)
    stress.to_csv(tables / f"{label}_stress.csv", index=False)

    cohort_frame = pd.DataFrame(cohort_rows)
    cohort_frame.to_csv(tables / f"{label}_cohort_returns.csv", index=False)

    if per_trade_frames:
        per_trade = pd.concat(per_trade_frames, ignore_index=True)
        per_trade.to_parquet(tables / f"{label}_trades.parquet")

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
        "months": int(frames[("S1", "top20", "committed")].shape[0]),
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


def _cohort_rows(info: dict) -> list[dict]:
    """One row per portfolio and capital: the cohort's gross and net six-month return."""
    rows = []
    frame = info["trades"].get(1)
    if frame is None or frame.empty:
        return rows
    masks = portfolio_masks(frame["rank"].to_numpy(np.int64))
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


def _breakeven(frames: dict, round_trips: dict[str, list[float]]) -> pd.DataFrame:
    """Break-even effective spread by decade, the proposal's ``s* = R_6m / (2 x RT)``.

    ``R_6m`` is six times the decade's mean monthly return, the paper's own arithmetic
    (its 324 bp per six months is 6 x (1.44% - 0.90%) from Table 1).  Two readings are
    reported per portfolio and capital: the gross one the proposal asks for, and the
    paper's implied one, the S0 minus S1 gap over the same round trips.
    """
    rows = []
    for portfolio in PORTFOLIOS:
        for capital in CAPITALS:
            gross_1 = frames.get(("S1", portfolio, capital))
            gross_0 = frames.get(("S0", portfolio, capital))
            if gross_1 is None or gross_1.empty:
                continue
            for decade in sorted({_decade_of(month) for month in gross_1.index}):
                part = gross_1[[_decade_of(month) == decade for month in gross_1.index]]
                if part.empty:
                    continue
                trips = round_trips.get(decade, [0.0, 0.0])
                per_pair = (trips[0] / trips[1]) if trips[1] else float("nan")
                gross_6m = 6.0 * float(part.mean())
                row = {
                    "decade": decade,
                    "portfolio": portfolio,
                    "capital": capital,
                    "n_months": int(part.shape[0]),
                    "round_trips_per_pair": per_pair,
                    "gross_6m_return": gross_6m,
                    "breakeven_spread": (
                        gross_6m / (2.0 * per_pair) if per_pair and np.isfinite(per_pair)
                        else float("nan")
                    ),
                }
                if gross_0 is not None and not gross_0.empty:
                    same = gross_0[[_decade_of(month) == decade for month in gross_0.index]]
                    gap_6m = 6.0 * float(same.mean()) - gross_6m
                    row["s0_minus_s1_6m"] = gap_6m
                    row["implied_spread"] = (
                        gap_6m / (2.0 * per_pair) if per_pair and np.isfinite(per_pair)
                        else float("nan")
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


def _stress(frames: dict, components: dict, cfg: dict, lags: int) -> pd.DataFrame:
    """S3 under ``stress.spread_multipliers`` x ``stress.borrow_fee_bp_per_year``.

    The drags are linear in the spread and the fee, so a stress point is the S1 series
    minus the scaled components: no re-simulation and no second pass over the panels.
    """
    stress = cfg.get("stress", {})
    multipliers = stress.get("spread_multipliers", [1])
    fees = stress.get("borrow_fee_bp_per_year", [cfg["borrow_fee_bp_per_year"]])
    base_fee = float(cfg["borrow_fee_bp_per_year"])
    rows = []
    for portfolio in PORTFOLIOS:
        for capital in CAPITALS:
            gross_1 = frames.get(("S1", portfolio, capital))
            parts = components.get((portfolio, capital))
            if gross_1 is None or gross_1.empty or parts is None:
                continue
            for multiplier in multipliers:
                for fee in fees:
                    borrow = parts["borrow"] * (float(fee) / base_fee if base_fee else 0.0)
                    series = net_strategy(
                        gross_1,
                        [parts["spread"] * float(multiplier), parts["commission"], borrow],
                    )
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


def _default_cohorts_root() -> Path:
    """``$REPL/vol_common/cohorts`` when the shared environment defines ``REPL``."""
    base = Path(ROOT) / "data" / "processed" / "replication"
    root = Path(os.environ.get("REPL", base))
    return root / "vol_common" / "cohorts"


def main(argv: list[str] | None = None) -> int:
    """``python scripts/04_extend.py costs [--cohorts-root DIR] [--start --end] [--label]``."""
    parser = argparse.ArgumentParser(
        prog="04_extend.py costs",
        description="S0-S3 net returns, break-even spread and the spread-source shares.",
    )
    parser.add_argument("--cohorts-root", type=Path, default=None,
                        help="cohort cache root (default: $REPL/vol_common/cohorts)")
    parser.add_argument("--start", default="1963-07", help="first cohort, YYYY-MM")
    parser.add_argument("--end", default="2002-12", help="last cohort, YYYY-MM")
    parser.add_argument("--label", default="replication", help="output file label")
    parser.add_argument("--zero-costs", action="store_true",
                        help="switch every cost off: the S2 = S3 = S1 identity check")
    args = parser.parse_args(argv)

    root = args.cohorts_root or _default_cohorts_root()
    result = run(root, args.start, args.end, args.label, zero_costs=args.zero_costs)
    summary = result["summary"]
    print(f"{summary['cohorts']} cohorts {summary['first_cohort']}..{summary['last_cohort']} "
          f"-> {summary['outputs']['scenarios']}")
    print(f"max |reconstructed payoff - cached payoff| = "
          f"{summary['max_payoff_reconstruction_error']:.3e}")
    return 0


if __name__ == "__main__":  # pragma: no cover - the driver runs this through 04_extend
    raise SystemExit(main())
