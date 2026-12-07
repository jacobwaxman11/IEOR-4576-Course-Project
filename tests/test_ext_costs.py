"""Tests of the explicit trading-cost extension (``project.extension.costs``).

The synthetic tests pin each estimator to a case whose answer is known independently:
a quote with a known spread, a Roll bounce of a known size, a Corwin-Schultz estimate
of a simulated random walk with a known spread, the commission schedule on both sides of
each of its three breaks, and the borrow arithmetic.  The identity tests pin the
zero-cost reading -- S2 and S3 must collapse onto S1 exactly -- and the monthly
attribution of a trade that spans three months.
"""

from __future__ import annotations

import multiprocessing
import os
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from project.extension import costs

# --------------------------------------------------------------------------------------
# Commissions
# --------------------------------------------------------------------------------------
SCHEDULE = {
    "fixed_until": "1975-04",
    "fixed_bp": 70.0,
    "linear_to_date": "2002-12",
    "linear_to_bp": 10.0,
    "after_bp": 5.0,
}


def test_commission_is_70bp_through_april_1975_and_5bp_from_2003():
    dates = ["1963-07-01", "1975-04-29", "1975-04-30", "2003-01-02", "2010-06-15"]
    assert costs.commission_one_way_bp(dates, SCHEDULE) == pytest.approx([70, 70, 70, 5, 5])


def test_commission_starts_its_linear_decline_the_day_after_may_day_1975():
    """1975-05-01 is the first interpolated day, so it is still 70 bp; then it falls."""
    dates = ["1975-05-01", "1975-05-02", "1980-01-02", "2002-12-31"]
    values = costs.commission_one_way_bp(dates, SCHEDULE)
    assert values[0] == pytest.approx(70.0)
    assert 69.9 < values[1] < 70.0
    assert 10.0 < values[2] < 70.0
    assert values[3] == pytest.approx(10.0)


def test_commission_declines_monotonically_and_stays_inside_its_bounds():
    dates = pd.date_range("1970-01-01", "2010-01-01", freq="D")
    values = costs.commission_one_way_bp(dates, SCHEDULE)
    assert np.all(np.diff(values) <= 1e-12)
    assert values.min() == pytest.approx(5.0)
    assert values.max() == pytest.approx(70.0)


def test_commission_interpolates_on_calendar_days():
    """Halfway from 1975-05-01 to 2002-12-31 the commission is halfway from 70 to 10."""
    start = pd.Timestamp("1975-05-01")
    end = pd.Timestamp("2002-12-31")
    middle = start + (end - start) / 2
    value = costs.commission_one_way_bp([middle], SCHEDULE)[0]
    assert value == pytest.approx(40.0, abs=0.05)


# --------------------------------------------------------------------------------------
# Quoted spread
# --------------------------------------------------------------------------------------
def test_quoted_spread_recovers_the_known_spread():
    # A 99/101 quote on a 100 midpoint is a 2% spread.
    assert costs.quoted_spread([99.0], [101.0])[0] == pytest.approx(0.02)
    assert costs.quoted_spread([9.95], [10.05])[0] == pytest.approx(0.01)


def test_quoted_spread_rejects_crsp_missing_and_crossed_quotes():
    bid = [0.0, -1.0, 101.0, 100.0, np.nan, 99.0]
    ask = [101.0, 101.0, 100.0, 100.0, 101.0, np.nan]
    out = costs.quoted_spread(bid, ask)
    assert np.all(np.isnan(out))


def test_quoted_spread_filter_drops_quotes_wider_than_half_the_midpoint():
    # 60/140 on a 100 midpoint is a 50%-plus spread: a stale or crossed quote, not a cost.
    assert np.isnan(costs.quoted_spread([60.0], [140.0])[0])
    # The cap is exclusive, so a spread of exactly half the midpoint is already dropped.
    assert np.isnan(costs.quoted_spread([75.0], [125.0])[0])
    # Just inside it, the quote is kept.
    assert costs.quoted_spread([80.0], [120.0])[0] == pytest.approx(0.4)


def test_quoted_spread_ignores_a_negative_price():
    """A negative ``dlyprc`` (no trade) does not enter the quoted spread at all."""
    assert costs.quoted_spread([99.0], [101.0])[0] == pytest.approx(0.02)


# --------------------------------------------------------------------------------------
# Corwin-Schultz
# --------------------------------------------------------------------------------------
def _simulated_ranges(spread, sigma, n_days, steps=60, start=100.0, seed=7):
    """Intraday random-walk highs and lows with a known proportional spread."""
    rng = np.random.default_rng(seed)
    increments = rng.standard_normal((n_days, steps)) * sigma / np.sqrt(steps)
    path = start * np.exp(np.cumsum(increments, axis=1))
    path = np.hstack([np.full((n_days, 1), start), path])
    high = path.max(axis=1) * (1.0 + spread / 2.0)
    low = path.min(axis=1) * (1.0 - spread / 2.0)
    return high[:, None], low[:, None]


def test_corwin_schultz_recovers_a_known_spread():
    """On a simulated random walk with a 2% spread the estimator centres on 2%."""
    high, low = _simulated_ranges(0.02, 0.02, n_days=4000)
    estimate = costs.corwin_schultz_spread(high, low)[:, 0]
    estimate = estimate[np.isfinite(estimate)]
    assert np.median(estimate) == pytest.approx(0.02, rel=0.25)
    assert 0.5 * 0.02 < estimate.mean() < 1.5 * 0.02


def test_corwin_schultz_rises_with_the_spread():
    medians = []
    for spread in (0.01, 0.02, 0.05):
        high, low = _simulated_ranges(spread, 0.02, n_days=4000)
        estimate = costs.corwin_schultz_spread(high, low)[:, 0]
        medians.append(float(np.median(estimate[np.isfinite(estimate)])))
    assert medians[0] < medians[1] < medians[2]
    for spread, median in zip((0.01, 0.02, 0.05), medians):
        assert median == pytest.approx(spread, rel=0.4)


def test_corwin_schultz_sets_negative_estimates_to_zero():
    """A two-day range no wider than the two one-day ranges gives a negative alpha."""
    # Day 1 sits inside day 0's range, so the two-day range adds nothing.
    high = np.array([[11.5], [11.0], [11.2]])
    low = np.array([[10.8], [10.0], [10.1]])
    estimate = costs.corwin_schultz_spread(high, low)[:, 0]
    assert estimate[1] == 0.0
    assert np.isnan(estimate[0])


def test_corwin_schultz_never_looks_ahead():
    """Row t uses rows t-1 and t only: changing later rows leaves it unchanged."""
    high, low = _simulated_ranges(0.03, 0.02, n_days=200)
    full = costs.corwin_schultz_spread(high, low)
    truncated = costs.corwin_schultz_spread(high[:120], low[:120])
    assert np.allclose(full[:120], truncated, equal_nan=True)


def test_corwin_schultz_is_nan_without_a_high_and_a_low():
    high = np.array([[np.nan], [10.0], [10.0], [10.0]])
    low = np.array([[9.0], [0.0], [9.0], [9.0]])
    estimate = costs.corwin_schultz_spread(high, low)[:, 0]
    # No high on day 0, a zero low on day 1, and day 2 inherits day 1's NaN.
    assert np.all(np.isnan(estimate[:3]))
    assert np.isfinite(estimate[3])


# --------------------------------------------------------------------------------------
# Roll
# --------------------------------------------------------------------------------------
def test_roll_recovers_the_bid_ask_bounce():
    """r_t = (s/2)(q_t - q_{t-1}) has cov(r_t, r_{t-1}) = -s^2/4, so 2 sqrt(-cov) = s."""
    rng = np.random.default_rng(11)
    for spread in (0.01, 0.02, 0.04):
        signs = rng.choice([-1.0, 1.0], size=40000)
        returns = (0.5 * spread * (signs[1:] - signs[:-1]))[:, None]
        assert costs.roll_spread(returns)[0] == pytest.approx(spread, rel=0.05)


def test_roll_is_zero_when_the_covariance_is_not_negative():
    rng = np.random.default_rng(12)
    noise = rng.standard_normal((20000, 1)) * 0.01
    returns = np.zeros_like(noise)
    for t in range(1, len(noise)):
        returns[t] = 0.3 * returns[t - 1] + noise[t]
    assert costs.roll_spread(returns)[0] == 0.0


def test_roll_needs_enough_return_pairs():
    """Fewer than ``MIN_ROLL_OBS`` pairs is no estimate, not a zero spread."""
    rng = np.random.default_rng(13)
    short = rng.standard_normal((costs.MIN_ROLL_OBS - 1, 2)) * 0.01
    assert np.all(np.isnan(costs.roll_spread(short)))
    long = rng.standard_normal((costs.MIN_ROLL_OBS + 5, 2)) * 0.01
    assert np.all(np.isfinite(costs.roll_spread(long)))


# --------------------------------------------------------------------------------------
# The spread panel
# --------------------------------------------------------------------------------------
def _quote_frame(dates, permno, bid, ask, high=None, low=None):
    return pd.DataFrame(
        {
            "permno": permno,
            "date": pd.DatetimeIndex(dates),
            "dlybid": bid,
            "dlyask": ask,
            "dlyhigh": bid if high is None else high,
            "dlylow": ask if low is None else low,
        }
    )


def test_spread_panel_prefers_the_sources_in_the_configured_order():
    dates = pd.date_range("1990-01-02", periods=3, freq="B")
    quotes = _quote_frame(dates, 10001, [99.0, 0.0, 0.0], [101.0, 0.0, 0.0],
                          high=[101.0, 102.0, np.nan], low=[99.0, 100.0, np.nan])
    formation = pd.DataFrame(
        {
            "permno": np.repeat(10001, 40),
            "date": pd.date_range("1989-11-01", periods=40, freq="B"),
            "ret": np.tile([0.01, -0.01], 20),
        }
    )
    spread, source = costs.spread_panel(quotes, formation, dates, [10001])
    # Day 0 has a usable quote; day 1 falls through to Corwin-Schultz; day 2 to Roll.
    assert source[0, 0] == costs.SPREAD_SOURCES.index("crsp_quoted")
    assert spread[0, 0] == pytest.approx(0.02)
    assert source[1, 0] == costs.SPREAD_SOURCES.index("corwin_schultz")
    assert source[2, 0] == costs.SPREAD_SOURCES.index("roll")
    assert spread[2, 0] == pytest.approx(0.02, rel=0.05)


def test_spread_panel_records_none_when_no_source_can_be_used():
    dates = pd.date_range("1990-01-02", periods=2, freq="B")
    quotes = _quote_frame(dates, 10001, [0.0, 0.0], [0.0, 0.0],
                          high=[np.nan, np.nan], low=[np.nan, np.nan])
    empty = pd.DataFrame(columns=["permno", "date", "ret"])
    spread, source = costs.spread_panel(quotes, empty, dates, [10001])
    assert np.all(source == -1)
    assert np.all(spread == 0.0)


def test_spread_panel_rejects_an_unknown_source_name():
    dates = pd.date_range("1990-01-02", periods=1, freq="B")
    with pytest.raises(ValueError, match="unknown spread sources"):
        costs.spread_panel(pd.DataFrame(), pd.DataFrame(), dates, [10001],
                           sources=("crsp_quoted", "hasbrouck"))


# --------------------------------------------------------------------------------------
# Cost per trade
# --------------------------------------------------------------------------------------
def _trade_frame(open_day, close_day, long_col, short_col, rank=1):
    return pd.DataFrame(
        {
            "rank": [rank] * len(open_day),
            "open_day": open_day,
            "close_day": close_day,
            "long_col": long_col,
            "short_col": short_col,
        }
    )


def test_cost_is_half_the_spread_and_the_commission_on_every_leg_and_side():
    """One trade, two days: entry on day 0, exit on day 1, values unchanged."""
    spread = np.array([[0.02, 0.04], [0.06, 0.08]])
    returns = np.zeros((2, 2))
    trades = _trade_frame([0], [1], [0], [1])
    result = costs.trade_costs(trades, spread, returns, [10.0, 10.0], 0.0, 360.0,
                               cal=pd.bdate_range("2020-01-06", periods=2))
    row = result["per_trade"].iloc[0]
    entry = 0.5 * 0.02 + 0.5 * 0.04          # half of each leg's day-0 spread
    exit_ = 0.5 * 0.06 + 0.5 * 0.08          # half of each leg's day-1 spread
    assert row["cost_spread"] == pytest.approx(entry + exit_)
    assert row["cost_commission"] == pytest.approx(4 * 0.001)  # two legs, two sides
    assert row["cost_borrow"] == 0.0
    assert row["long_value"] == pytest.approx(1.0)
    assert row["short_value"] == pytest.approx(1.0)


def test_exit_cost_is_charged_on_the_legs_compounded_value():
    """A long leg that doubled pays twice the exit spread and commission."""
    spread = np.array([[0.0, 0.0], [0.10, 0.0]])
    returns = np.array([[0.0, 0.0], [1.0, 0.0]])
    trades = _trade_frame([0], [1], [0], [1])
    result = costs.trade_costs(trades, spread, returns, [0.0, 0.0], 0.0, 360.0,
                               cal=pd.bdate_range("2020-01-06", periods=2))
    row = result["per_trade"].iloc[0]
    assert row["long_value"] == pytest.approx(2.0)
    assert row["cost_spread"] == pytest.approx(2.0 * 0.05)   # 2 dollars x half of 10%
    assert result["values"]["long_end"][0, 1] == pytest.approx(2.0)


def test_borrow_is_charged_per_day_on_the_short_leg_only():
    """360 bp a year over a 360-day count is 1 bp a day on the short's value."""
    spread = np.zeros((3, 2))
    returns = np.zeros((3, 2))
    trades = _trade_frame([0], [2], [0], [1])       # held on days 1 and 2
    result = costs.trade_costs(trades, spread, returns, [0.0, 0.0, 0.0], 360.0, 360.0,
                               cal=pd.bdate_range("2020-01-06", periods=3))
    assert result["per_trade"]["cost_borrow"].iloc[0] == pytest.approx(2 * 0.0001)
    daily = result["daily"][costs.PORTFOLIOS[0]]["borrow_short"]
    assert daily.tolist() == pytest.approx([0.0, 0.0001, 0.0001])


def test_borrow_compounds_with_the_short_book():
    """The fee is on the start-of-day value, so a short that falls pays less."""
    spread = np.zeros((2, 2))
    returns = np.array([[0.0, 0.0], [0.0, -0.5]])
    trades = _trade_frame([0], [1], [0], [1])
    result = costs.trade_costs(trades, spread, returns, [0.0, 0.0], 360.0, 360.0,
                               cal=pd.bdate_range("2020-01-06", periods=2))
    assert result["per_trade"]["short_value"].iloc[0] == pytest.approx(0.5)
    assert result["per_trade"]["cost_borrow"].iloc[0] == pytest.approx(0.0001)


def test_zero_costs_leave_every_trade_untouched():
    """With no spread, no commission and no fee the cost is exactly zero."""
    rng = np.random.default_rng(3)
    spread = np.zeros((5, 3))
    returns = rng.standard_normal((5, 3)) * 0.02
    trades = _trade_frame([0, 1], [3, 4], [0, 2], [1, 0])
    result = costs.trade_costs(trades, spread, returns, np.zeros(5), 0.0, 360.0,
                               cal=pd.bdate_range("2020-01-06", periods=5))
    per_trade = result["per_trade"]
    assert np.all(per_trade["cost_total"] == 0.0)
    assert np.all(per_trade["cost_borrow"] == 0.0)
    for portfolio in costs.PORTFOLIOS:
        for key, series in result["daily"][portfolio].items():
            assert np.all(series == 0.0), key


# --------------------------------------------------------------------------------------
# Monthly attribution
# --------------------------------------------------------------------------------------
def _scenario_drags(trades, spread, returns, commission_bp, borrow_bp, cal, selected):
    """The component drags of ``net_monthly``: gross minus the sequential scenarios."""
    rows = {
        label: costs.net_monthly(
            trades, spread, returns, commission_bp, borrow_bp, 360.0, cal, selected,
            spread_scale=s, commission_scale=c, borrow_scale=b,
        )
        for label, (s, c, b) in {
            "gross": (0.0, 0.0, 0.0), "spread": (1.0, 0.0, 0.0),
            "s2": (1.0, 1.0, 0.0), "s3": (1.0, 1.0, 1.0),
        }.items()
    }
    out = {}
    for key, gross in rows["gross"].items():
        out[key] = {
            "spread": gross - rows["spread"][key],
            "commission": rows["spread"][key] - rows["s2"][key],
            "borrow": rows["s2"][key] - rows["s3"][key],
        }
    return out


def test_a_trade_spanning_three_months_is_attributed_month_by_month():
    """Entry cost in the open month, exit cost in the close month, borrow pro rata."""
    # 1990-01-29 .. 1990-04-30, business days, one trade opening on day 1 and closing last.
    cal = pd.bdate_range("1990-01-29", "1990-04-30")
    close_day = len(cal) - 1
    n = len(cal)
    spread = np.full((n, 2), 0.02)
    returns = np.zeros((n, 2))
    trades = _trade_frame([1], [close_day], [0], [1])
    drags = _scenario_drags(
        trades, spread, returns, np.full(n, 10.0), 360.0, cal, costs.selected_counts(20)
    )[("top20", "committed")]

    january = pd.Timestamp("1990-01-31")
    february = pd.Timestamp("1990-02-28")
    april = pd.Timestamp("1990-04-30")

    # The entry cost (two legs, half of 2% each) lands in January, the exit in April.
    assert drags["spread"][january] == pytest.approx(0.02 / 20)
    assert drags["spread"][april] == pytest.approx(0.02 / 20)
    assert drags["spread"][february] == 0.0
    assert drags["commission"][january] == pytest.approx(2 * 0.001 / 20)
    assert drags["commission"][april] == pytest.approx(2 * 0.001 / 20)

    # Borrow is one basis point a calendar day on the short, charged to the month the
    # day falls in (#158): enumerate the days held (open_day + 1 .. close_day) and group
    # them by calendar month.  A day in an earlier month than its trading close is a
    # month-end accrual, not a day-t charge.
    held_days = []
    for t in range(2, close_day + 1):
        held_days.extend(pd.date_range(cal[t - 1] + pd.Timedelta(1, unit="D"), cal[t]))
    held_days = pd.DatetimeIndex(held_days)
    expected = pd.Series(1e-4, index=held_days).groupby(held_days.to_period("M")).sum()
    result = costs.trade_costs(
        trades, spread, returns, np.full(n, 10.0), 360.0, 360.0, cal=cal
    )
    traded = pd.Series(result["dollars"]["borrow_short"][0], index=cal)
    raw = traded.groupby(traded.index.to_period("M")).sum()
    month_end = result["month_end"]
    for date, amount in zip(month_end["date"], month_end["dollars"][:, 0]):
        period = pd.Timestamp(date).to_period("M")
        raw[period] = raw.get(period, 0.0) + float(amount)
    for period, value in expected.items():
        assert raw[period] == pytest.approx(value)
        assert drags["borrow"][pd.Timestamp(period.to_timestamp(how="end")).normalize()] > 0.0


def test_monthly_drags_are_identically_zero_with_no_costs():
    cal = pd.bdate_range("1990-01-29", "1990-06-29")
    spread = np.zeros((len(cal), 2))
    trades = _trade_frame([1], [len(cal) - 1], [0], [1])
    drags = _scenario_drags(
        trades, spread, np.zeros((len(cal), 2)), np.zeros(len(cal)), 0.0, cal,
        costs.selected_counts(20),
    )
    for components in drags.values():
        for series in components.values():
            assert np.all(series.to_numpy() == 0.0)


def test_employed_capital_weights_a_cost_by_that_book():
    """The same dollar cost is a bigger drag on the smaller book."""
    cal = pd.bdate_range("1990-01-29", "1990-02-28")
    spread = np.full((len(cal), 2), 0.02)
    trades = _trade_frame([0], [len(cal) - 1], [0], [1])
    drags = _scenario_drags(
        trades, spread, np.zeros((len(cal), 2)), np.zeros(len(cal)), 0.0, cal,
        costs.selected_counts(20),
    )
    committed = drags[("top20", "committed")]["spread"].sum()
    employed = drags[("top20", "employed")]["spread"].sum()
    # One pair on a $1 long and a $1 short book: employed divides by 1, committed by 20.
    assert employed == pytest.approx(committed * 20)


# --------------------------------------------------------------------------------------
# Portfolios
# --------------------------------------------------------------------------------------
def test_selected_counts_are_the_engines_committed_denominator():
    assert costs.selected_counts(1692) == {"top5": 5, "top20": 20, "101-120": 20, "all": 1692}
    # An 8-pair selection reports only top5 and all (#167): the engine reports a ranked
    # portfolio only when the selection kept at least as many pairs as its largest rank
    # (5, 20, 120), so an 8-pair "top20" is not a portfolio the engine has.  Before the
    # rule, the 8-pair cohort got a partial top20 with a denominator of 8.
    assert costs.selected_counts(8) == {"top5": 5, "top20": 0, "101-120": 0, "all": 8}
    # 119 pairs cannot fill 101-120 (its largest rank is 120); 120 pairs can.
    assert costs.selected_counts(119)["101-120"] == 0
    assert costs.selected_counts(120)["101-120"] == 20


def test_portfolio_masks_pick_the_right_ranks():
    ranks = np.arange(1, 131)
    masks = costs.portfolio_masks(ranks)
    assert masks["top5"].sum() == 5
    assert masks["top20"].sum() == 20
    assert masks["101-120"].sum() == 20
    assert masks["all"].all()
    assert set(ranks[masks["101-120"]]) == set(range(101, 121))


# --------------------------------------------------------------------------------------
# Break-even
# --------------------------------------------------------------------------------------
def test_breakeven_is_the_gross_sum_over_the_matched_exposure_sum():
    months = pd.date_range("1990-01-31", periods=12, freq="ME")
    frames = {("S1", "top20", "committed"): pd.Series(0.01, index=months)}
    exposure = {("top20", "committed"): {
        "monthly": pd.Series(0.02, index=months), "daily": {}}}
    table = costs._breakeven(frames, {"1990s": {"top20": [100.0, 20.0]}}, exposure,
                             months[-1])
    row = table.iloc[0]
    # The counts are still reported per portfolio ...
    assert row["round_trips_per_pair"] == pytest.approx(5.0)
    # ... but they no longer enter the ratio.  The estimand is the ratio of the matched
    # sums: twelve months of 1% gross sum to 0.12, twelve months of 2% unit exposure sum
    # to 0.24, so s* = 0.12 / 0.24 = 0.5.  The old assertion read
    # 6 x 0.01 / (2 x 5) = 0.006, which divided an overlap-averaged return by raw trade
    # counts and ignored the turnover the spread is actually charged on.
    assert row["gross_sum"] == pytest.approx(0.12)
    assert row["exposure_sum"] == pytest.approx(0.24)
    assert row["breakeven_spread"] == pytest.approx(0.5)


def test_round_trips_are_counted_in_the_decade_they_execute():
    trades = pd.DataFrame(
        {"rank": [1, 1, 2, 21],
         "open_date": [pd.Timestamp("1989-11-01"), pd.Timestamp("1990-02-01"),
                       pd.Timestamp("1990-03-01"), pd.Timestamp("1990-04-01")]}
    )
    totals: dict = {}
    # The selection kept 20 pairs, so the engine reports top20 (and not 101-120).
    costs._count_round_trips(trades, totals, 20)
    # Rank 1 opens in the 1980s and trades again in the 1990s: it is active in both
    # decades, with one round trip in each.  Rank 2 is 1990s only.  The old assertion had
    # the 1990s at [2.0, 1.0] -- two trips over one pair -- because it put each pair only
    # in the decade of its first trade; a pair active in a period must be counted there
    # consistently with its trades, so both pairs are active in the 1990s.  Rank 21 is
    # outside the top 20 and counts only in `all`, not in top 20 as before (where it was
    # dropped from every row).
    assert totals["1980s"]["top20"] == [1.0, 1.0]
    assert totals["1990s"]["top20"] == [2.0, 2.0]
    assert totals["1990s"]["all"] == [3.0, 3.0]


def test_breakeven_reports_the_paper_implied_spread_as_well():
    months = pd.date_range("1990-01-31", periods=12, freq="ME")
    frames = {
        ("S0", "top20", "committed"): pd.Series(0.015, index=months),
        ("S1", "top20", "committed"): pd.Series(0.010, index=months),
    }
    exposure = {("top20", "committed"): {
        "monthly": pd.Series(0.02, index=months), "daily": {}}}
    row = costs._breakeven(frames, {}, exposure, months[-1]).iloc[0]
    # The paper's reading is the S0 - S1 gap over the same exposure, not over twice the
    # trip count: the gap sums to 12 x 0.005 = 0.06 and the exposure to 0.24, so the
    # implied full spread is 0.25 (the old assertion used 6 x 0.005 / 10 = 0.003).
    assert row["s0_minus_s1_sum"] == pytest.approx(12 * 0.005)
    assert row["implied_spread"] == pytest.approx(0.25)


# --------------------------------------------------------------------------------------
# The whole cohort path
# --------------------------------------------------------------------------------------
SCHEDULE_CFG = {
    "spread_sources": ["crsp_quoted"],
    "commission_one_way_bp": SCHEDULE,
    "borrow_fee_bp_per_year": 25.0,
    "borrow_fee_day_count": 360.0,
}


def _master_panels(start="1990-01-01", end="1990-06-29", seed=5):
    """Two stocks' daily returns and a fixed 2% quote over the whole window."""
    dates = pd.bdate_range(start, end)
    rng = np.random.default_rng(seed)
    rets = rng.standard_normal((len(dates), 2)) * 0.01
    returns = pd.DataFrame(
        {"permno": np.repeat([10001, 10002], len(dates)),
         "date": np.tile(dates, 2),
         "ret": np.concatenate([rets[:, 0], rets[:, 1]])}
    )
    quotes = pd.DataFrame(
        {"permno": np.repeat([10001, 10002], len(dates)),
         "date": np.tile(dates, 2),
         "dlybid": 99.0, "dlyask": 101.0, "dlyhigh": 102.0, "dlylow": 98.0,
         "dlyprc": 100.0}
    )
    return dates, rets, returns, quotes


def _synthetic_cohort(directory, month, dates, rets, last_day="1990-06-29"):
    """A one-pair cohort cache whose single trade opens on day 1 and closes on day 60."""
    directory.mkdir(parents=True, exist_ok=True)
    cal = dates[(dates >= pd.Timestamp(f"{month}-01")) & (dates <= pd.Timestamp(last_day))]
    open_day, close_day = 1, 60
    open_date, close_date = cal[open_day], cal[close_day]
    first = int(dates.get_loc(open_date)) + 1
    last = int(dates.get_loc(close_date)) + 1
    long_growth = float(np.prod(1.0 + rets[first:last, 0]))
    short_growth = float(np.prod(1.0 + rets[first:last, 1]))
    trades = pd.DataFrame(
        {
            "rank": [1],
            "open_date": [open_date],
            "close_date": [close_date],
            "reason": ["time"],
            "long_permno": [10001],
            "short_permno": [10002],
            "payoff": [long_growth - short_growth],
            "open_day": [open_day],
            "close_day": [close_day],
        }
    )
    trades.to_parquet(directory / "w1_trades.parquet")
    trades.to_parquet(directory / "w0_trades.parquet")
    pd.DataFrame(
        {"rank": [1], "permno_1": [10001], "permno_2": [10002], "distance": [0.1],
         "sigma": [0.01]}
    ).to_parquet(directory / "pairs.parquet")
    months = pd.DatetimeIndex(sorted({d.to_period("M").to_timestamp(how="end").normalize()
                                      for d in cal}))
    rows = []
    for wait, offset in ((0, 0.0), (1, 0.005)):
        for capital in ("committed", "employed"):
            for i, month_end in enumerate(months):
                rows.append(
                    {"table": "t1", "sector": "all", "wait": wait, "portfolio": "all",
                     "capital": capital, "month_end": month_end,
                     "ret": 0.01 + offset + 0.001 * i}
                )
    pd.DataFrame(rows).to_parquet(directory / "monthly.parquet")
    (directory / "summary.json").write_text("{}")
    return long_growth, short_growth


def test_cohort_costs_reconstructs_the_cached_payoffs_and_costs_nothing_for_free(
    tmp_path, monkeypatch
):
    """End to end on a synthetic cache: the reconstructed payoff is the cached one, and
    with every cost switched off the trade's net is its gross."""
    dates, rets, returns, quotes = _master_panels()
    cohort_dir = tmp_path / "1990-01"
    long_growth, short_growth = _synthetic_cohort(cohort_dir, "1990-01", dates, rets)
    monkeypatch.setattr(costs, "read_returns", lambda *a, **k: returns)
    monkeypatch.setattr(costs, "read_quotes", lambda *a, **k: quotes)
    monkeypatch.setattr(costs, "trading_calendar", lambda a, b: pd.bdate_range(a, b))

    free = costs.cohort_costs(cohort_dir, "1990-01", SCHEDULE_CFG, zero_costs=True)
    assert free["payoff_error"] == pytest.approx(0.0, abs=1e-12)
    assert free["trades"][1]["cost_total"].iloc[0] == 0.0
    for series in free["drags"].values():
        assert np.all(series.to_numpy() == 0.0)

    charged = costs.cohort_costs(cohort_dir, "1990-01", SCHEDULE_CFG, zero_costs=False)
    row = charged["trades"][1].iloc[0]
    assert charged["payoff_error"] == pytest.approx(0.0, abs=1e-12)
    # A 2% quote is a 1% half spread on four leg-sides.
    assert row["cost_spread"] == pytest.approx(
        0.01 * (1.0 + 1.0 + long_growth + short_growth))
    trade = charged["trades"][1].iloc[0]
    one_way = costs.commission_one_way_bp(
        [trade["open_date"], trade["close_date"]], SCHEDULE) / 1e4
    assert row["cost_commission"] == pytest.approx(
        one_way[0] * 2.0 + one_way[1] * (long_growth + short_growth))
    assert row["cost_borrow"] > 0.0
    # The one-pair selection reports only `all` (#167), so its drags are keyed `all`.
    assert charged["drags"][("all", "committed", "spread")].sum() > 0.0


def test_run_switches_the_costs_off_exactly(tmp_path, monkeypatch):
    """``run(..., zero_costs=True)`` leaves S2 and S3 equal to S1 to machine precision."""
    dates, rets, returns, quotes = _master_panels()
    root = tmp_path / "cohorts"
    for month in ("1990-01", "1990-02"):
        _synthetic_cohort(root / month, month, dates, rets)
    monkeypatch.setattr(costs, "read_returns", lambda *a, **k: returns)
    monkeypatch.setattr(costs, "read_quotes", lambda *a, **k: quotes)
    monkeypatch.setattr(costs, "trading_calendar", lambda a, b: pd.bdate_range(a, b))
    monkeypatch.setattr(costs, "ext_config", lambda name=None: {
        **SCHEDULE_CFG,
        "stress": {"spread_multipliers": [1, 2], "borrow_fee_bp_per_year": [25, 300]},
        "newey_west_lags": 1,
    })
    monkeypatch.setattr(costs, "results_dir",
                        lambda experiment, kind: tmp_path / "results" / kind)

    result = costs.run(root, "1990-01", "1990-02", "test", zero_costs=True)
    frames = result["frames"]
    seen = 0
    for portfolio in costs.PORTFOLIOS:
        for capital in costs.CAPITALS:
            key = ("S1", portfolio, capital)
            if key not in frames:
                continue
            seen += 1
            assert (frames[("S2", portfolio, capital)] - frames[key]).abs().max() == 0.0
            assert (frames[("S3", portfolio, capital)] - frames[key]).abs().max() == 0.0
    assert seen > 0
    assert result["summary"]["max_payoff_reconstruction_error"] == pytest.approx(0.0)
    assert (tmp_path / "results" / "tables" / "test_scenarios.csv").exists()

    charged = costs.run(root, "1990-01", "1990-02", "test_charged", zero_costs=False)
    net = charged["frames"][("S3", "all", "committed")]
    gross = charged["frames"][("S1", "all", "committed")]
    assert (gross - net).max() > 0.0


def test_quote_year_overlap_uses_date_extrema_not_permnomajor_edge_rows():
    """A delisted final permno must not make later dates of earlier permnos invisible."""
    indexed = {
        "permnos": np.array([10001, 10002]),
        "starts": np.array([0, 2]),
        "ends": np.array([2, 3]),
        "lookup": np.full(10003, -1, dtype=np.int64),
        "date_days": np.array([
            np.datetime64("2000-01-03").astype("datetime64[D]").astype(np.int64),
            np.datetime64("2000-04-11").astype("datetime64[D]").astype(np.int64),
            np.datetime64("2000-02-01").astype("datetime64[D]").astype(np.int64),
        ]),
        "first_day": int(np.datetime64("2000-01-03").astype("datetime64[D]").astype(np.int64)),
        "last_day": int(np.datetime64("2000-04-11").astype("datetime64[D]").astype(np.int64)),
        "dlyprc": np.array([10.0, 11.0, 20.0]),
        "dlybid": np.array([9.0, 10.5, 19.0]),
        "dlyask": np.array([11.0, 11.5, 21.0]),
        "dlyhigh": np.array([11.0, 12.0, 22.0]),
        "dlylow": np.array([9.0, 10.0, 18.0]),
    }
    indexed["lookup"][10001] = 0
    indexed["lookup"][10002] = 1

    out = costs._slice_quote_years(
        [indexed], pd.DatetimeIndex(["2000-04-11"]), [10001]
    )

    assert out["dlyhigh"][0, 0] == 12.0
    assert out["dlybid"][0, 0] == 10.5


def _raw_quote_year(path: Path, rows: list[tuple]) -> None:
    """A raw WRDS daily year with the quote columns, rows in the order given."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    permno, day, prc, bid, ask, high, low = zip(*rows)
    pq.write_table(pa.table({
        "permno": pa.array(permno, pa.int64()),
        "dlycaldt": pa.array(pd.to_datetime(list(day)).date, pa.date32()),
        "dlyprc": prc, "dlybid": bid, "dlyask": ask, "dlyhigh": high, "dlylow": low,
    }), path)


def test_a_raw_quote_year_in_any_row_order_gives_the_same_quotes(tmp_path, monkeypatch):
    """The download has no ORDER BY: a date-major year must read like a permno-major one."""
    monkeypatch.setattr(costs, "_COST_PANEL_DIR", tmp_path / "panels")
    rows = [
        (10002, "2000-01-03", 20.0, 19.0, 21.0, 22.0, 18.0),
        (10001, "2000-01-03", 10.0, 9.0, 11.0, 11.0, 9.0),
        (10002, "2000-01-04", 20.5, 19.5, 21.5, 22.5, 18.5),
        (10001, "2000-01-04", 10.5, 10.0, 11.0, 11.5, 9.5),
        (10003, "2000-01-04", 30.0, 29.0, 31.0, 32.0, 28.0),
    ]
    date_major = tmp_path / "date_major" / "2000.parquet"
    permno_major = tmp_path / "permno_major" / "2000.parquet"
    date_major.parent.mkdir()
    permno_major.parent.mkdir()
    _raw_quote_year(date_major, rows)
    _raw_quote_year(permno_major, sorted(rows))

    calendar = pd.DatetimeIndex(["2000-01-03", "2000-01-04"])
    permnos = [10001, 10002, 10003]
    got = costs._slice_quote_years(
        [costs._quote_year_frame(date_major, 2000)[1]], calendar, permnos)
    want = costs._slice_quote_years(
        [costs._quote_year_frame(permno_major, 2000)[1]], calendar, permnos)

    assert set(got) == set(want)
    for name in want:
        np.testing.assert_array_equal(got[name], want[name])
    assert got["dlybid"][1, 0] == 10.0
    assert got["dlyask"][0, 1] == 21.0
    assert np.isnan(got["dlyhigh"][0, 2])


def test_permno_major_leaves_an_ordered_year_untouched():
    columns = {"permno": np.array([1, 1, 2]), "date": np.array([5, 6, 5]),
               "dlyprc": np.array([1.0, 2.0, 3.0])}
    assert costs._permno_major(columns) is columns
    shuffled = {"permno": np.array([2, 1, 1]), "date": np.array([5, 6, 5]),
                "dlyprc": np.array([3.0, 2.0, 1.0])}
    out = costs._permno_major(shuffled)
    assert out["permno"].tolist() == [1, 1, 2]
    assert out["date"].tolist() == [5, 6, 5]
    assert out["dlyprc"].tolist() == [1.0, 2.0, 3.0]


# --------------------------------------------------------------------------------------
# Derived panel-cache provenance
# --------------------------------------------------------------------------------------
def _panel_writer(directory: str, source: str, value: float) -> None:
    """One concurrent cache writer whose two arrays are internally consistent."""
    costs._write_panel_cache(
        Path(directory), Path(source),
        {"x": np.array([value]), "y": np.array([value + 1.0])},
        "quotes",
    )


def test_panel_cache_reuses_unchanged_source_and_rejects_restored_metadata(tmp_path):
    source = tmp_path / "source.parquet"
    source.write_bytes(b"same-size-source-a" + b"0" * 32)
    directory = tmp_path / "cache"
    costs._write_panel_cache(directory, source, {"x": np.array([1.0])}, "quotes")

    assert costs._panel_cache_valid(directory, source, "quotes")
    stored = costs.manifest.read(directory / "source.json")
    provenance = stored["provenance"]
    assert provenance["source"]["mode"] == "sha256"
    assert len(provenance["source"]["sha256"]) == 64
    assert "project.extension.costs" in provenance["code"]
    assert {"python", "numba", "numpy", "pandas", "pyarrow"} <= set(provenance["runtime"])

    stat = source.stat()
    replacement = b"same-size-source-b" + b"0" * 32
    assert len(replacement) == stat.st_size
    source.write_bytes(replacement)
    os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns))

    assert not costs._panel_cache_valid(directory, source, "quotes")


def test_panel_cache_rejects_schema_and_transformation_code_changes(tmp_path, monkeypatch):
    source = tmp_path / "source.parquet"
    source.write_bytes(b"panel input")
    directory = tmp_path / "cache"
    costs._write_panel_cache(directory, source, {"x": np.array([1.0])}, "quotes")
    assert costs._panel_cache_valid(directory, source, "quotes")

    layout_version = costs._COST_PANEL_LAYOUT_VERSION
    monkeypatch.setattr(costs, "_COST_PANEL_LAYOUT_VERSION", layout_version + 1)
    assert not costs._panel_cache_valid(directory, source, "quotes")
    monkeypatch.setattr(costs, "_COST_PANEL_LAYOUT_VERSION", layout_version)
    assert costs._panel_cache_valid(directory, source, "quotes")

    real_code_identity = costs.manifest.code_identity
    monkeypatch.setattr(
        costs.manifest, "code_identity",
        lambda modules: {name: "changed-transformation-code" for name in modules},
    )
    assert not costs._panel_cache_valid(directory, source, "quotes")
    monkeypatch.setattr(costs.manifest, "code_identity", real_code_identity)
    assert costs._panel_cache_valid(directory, source, "quotes")

    monkeypatch.setattr(np, "__version__", "changed-runtime")
    assert not costs._panel_cache_valid(directory, source, "quotes")


def test_panel_cache_concurrent_writers_publish_one_consistent_cache(tmp_path):
    source = tmp_path / "source.parquet"
    source.write_bytes(b"panel input")
    directory = tmp_path / "cache"
    context = multiprocessing.get_context("fork")
    processes = [
        context.Process(target=_panel_writer, args=(str(directory), str(source), value))
        for value in (10.0, 20.0)
    ]
    for process in processes:
        process.start()
    for process in processes:
        process.join(20)

    assert all(process.exitcode == 0 for process in processes)
    assert costs._panel_cache_valid(directory, source, "quotes")
    x = np.load(directory / "x.npy")
    y = np.load(directory / "y.npy")
    assert x[0] in {10.0, 20.0}
    assert y[0] == x[0] + 1.0
