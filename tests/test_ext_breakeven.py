"""The break-even estimand: matched sums, active pairs and pooling by sums.

The estimand (``project.extension.costs`` module docstring): the break-even effective
spread of a portfolio, capital basis and period is the uniform full spread ``s`` that,
charged as ``s/2`` on every leg at every execution, with no commission and no borrow,
makes the period's mean monthly net return zero.  To first order in ``s``,

    s* = sum_m G_m / sum_m U_m

over the months ``m`` of the period, with ``G`` the overlap-averaged S1 gross return and
``U`` the overlap-averaged unit-spread exposure (the spread drag a full spread of 1 would
cause).  The tests below check the hand arithmetic of that ratio, the pair counts it
reports, and that the pooled replication/E1 value is a ratio of sums.

Every test is synthetic and runs without the CRSP panel.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from project.extension import compare, costs


def _trade_frame(open_day, close_day, long_col=0, short_col=1, rank=1):
    """The trade columns :func:`costs.book_paths` and :func:`costs._count_round_trips` need."""
    return pd.DataFrame(
        {
            "rank": [rank],
            "open_date": [pd.Timestamp("1990-01-02")],
            "close_date": [pd.Timestamp("1990-01-02")],
            "reason": ["time"],
            "long_permno": [10001],
            "short_permno": [10002],
            "payoff": [0.0],
            "open_day": [open_day],
            "close_day": [close_day],
            "long_col": [long_col],
            "short_col": [short_col],
        }
    )


# --------------------------------------------------------------------------------------
# Pair counting
# --------------------------------------------------------------------------------------
def test_a_pair_trading_across_a_decade_boundary_is_active_in_both_decades():
    """A pair with trades on both sides of 1990 is active in both decades.

    Rank 1 opens on 1989-11-01 and again on 1990-02-01; rank 2 opens on 1990-03-01.  The
    round trips are the trades that execute in the decade (by the open date) and the pairs
    are the distinct pairs with at least one of them:

    1980s: 1 trade (rank 1) over 1 pair -> [1, 1], 1.0 trips per pair;
    1990s: 2 trades (ranks 1 and 2) over 2 pairs -> [2, 2], 1.0 trips per pair.

    The old count assigned each pair to the decade of its first trade only, so the 1990s
    had two trips over one pair (2.0 trips per pair) -- a denominator half its matched
    trade count, and a break-even half as large.
    """
    trades = pd.DataFrame(
        {
            "rank": [1, 1, 2],
            "open_date": [pd.Timestamp("1989-11-01"), pd.Timestamp("1990-02-01"),
                          pd.Timestamp("1990-03-01")],
        }
    )
    totals: dict = {}
    # The selection kept 20 pairs, so the engine reports top20 (and not 101-120).
    costs._count_round_trips(trades, totals, 20)
    assert totals["1980s"]["top20"] == [1.0, 1.0]
    assert totals["1990s"]["top20"] == [2.0, 2.0]
    assert totals["1990s"]["top20"][0] / totals["1990s"]["top20"][1] == pytest.approx(1.0)


def test_round_trip_counts_are_per_portfolio():
    """A trade's own portfolio gets the count; the top-20 mask is not applied to every row.

    Ranks 1 and 21 open in the 1990s.  Top-20 sees one trade by one pair; ``all`` sees two
    trades by two pairs; ``101-120`` sees none and has no decade entry at all.
    """
    trades = pd.DataFrame(
        {
            "rank": [1, 21],
            "open_date": [pd.Timestamp("1990-02-01"), pd.Timestamp("1990-03-01")],
        }
    )
    totals: dict = {}
    costs._count_round_trips(trades, totals, 20)
    assert totals["1990s"]["top20"] == [1.0, 1.0]
    assert totals["1990s"]["all"] == [2.0, 2.0]
    assert "101-120" not in totals["1990s"]


# --------------------------------------------------------------------------------------
# The ratio of matched sums
# --------------------------------------------------------------------------------------
def test_overlapping_cohorts_with_unequal_activity_give_the_ratio_of_sums():
    """Two overlapping cohorts: the ratio of the sums, not the mean of the ratios.

    Both cohorts cover 1990-01.

        cohort A: gross 0.020, unit exposure 0.020 -> its own ratio 1.0
        cohort B: gross 0.000, unit exposure 0.010 -> its own ratio 0.0

    The overlap average is gross (0.020 + 0.000) / 2 = 0.010 and exposure
    (0.020 + 0.010) / 2 = 0.015, so s* = 0.010 / 0.015 = 2/3.  A month-weighted mean of the
    two ratios would be (1.0 + 0.0) / 2 = 0.5: it would give B the same weight in the
    denominator as A even though B's turnover exposure is half of A's, and would ignore
    that B's zero gross return is the numerator's business, not the denominator's.
    """
    month = pd.Timestamp("1990-01-31")
    end_ts = month
    gross_rows = {
        pd.Timestamp("1990-01-31"): pd.Series([0.020], index=[month]),
        pd.Timestamp("1990-02-28"): pd.Series([0.000], index=[month]),
    }
    unit_rows = {
        pd.Timestamp("1990-01-31"): pd.Series([0.020], index=[month]),
        pd.Timestamp("1990-02-28"): pd.Series([0.010], index=[month]),
    }
    frames = {("S1", "top20", "committed"): costs._strategy_rows(gross_rows, end_ts)}
    exposure = {("top20", "committed"): {
        "monthly": costs._strategy_rows(unit_rows, end_ts), "daily": {}}}
    row = costs._breakeven(frames, {}, exposure, end_ts).iloc[0]
    assert row["gross_sum"] == pytest.approx(0.010)
    assert row["exposure_sum"] == pytest.approx(0.015)
    assert row["breakeven_spread"] == pytest.approx(2.0 / 3.0)
    assert row["breakeven_spread"] != pytest.approx(0.5)


def test_the_break_even_ratio_is_the_gross_sum_over_the_exposure_sum():
    """Twelve months at 1% gross against 2% of unit exposure: s* = 0.12 / 0.24 = 0.5.

    The informational counts do not enter the ratio: 100 round trips over 20 active pairs
    is 5 trips per pair, but the denominator is the exposure, not twice the trip count.
    """
    months = pd.date_range("1990-01-31", periods=12, freq="ME")
    frames = {("S1", "top20", "committed"): pd.Series(0.01, index=months)}
    exposure = {("top20", "committed"): {
        "monthly": pd.Series(0.02, index=months), "daily": {}}}
    row = costs._breakeven(
        frames, {"1990s": {"top20": [100.0, 20.0]}}, exposure, months[-1]).iloc[0]
    assert row["gross_sum"] == pytest.approx(0.12)
    assert row["exposure_sum"] == pytest.approx(0.24)
    assert row["breakeven_spread"] == pytest.approx(0.5)
    assert row["round_trips"] == 100
    assert row["active_pairs"] == 20
    assert row["round_trips_per_pair"] == pytest.approx(5.0)


def test_the_paper_implied_spread_is_its_s0_minus_s1_sum_over_the_same_exposure():
    """S0 1.5% against S1 1.0% a month over 2% of exposure.

    The gap sums to 12 x 0.005 = 0.06 over the same 12 x 0.02 = 0.24 exposure, so the
    paper's implied full spread is 0.06 / 0.24 = 0.25.
    """
    months = pd.date_range("1990-01-31", periods=12, freq="ME")
    frames = {
        ("S0", "top20", "committed"): pd.Series(0.015, index=months),
        ("S1", "top20", "committed"): pd.Series(0.010, index=months),
    }
    exposure = {("top20", "committed"): {
        "monthly": pd.Series(0.02, index=months), "daily": {}}}
    row = costs._breakeven(frames, {}, exposure, months[-1]).iloc[0]
    assert row["s0_minus_s1_sum"] == pytest.approx(0.06)
    assert row["implied_spread"] == pytest.approx(0.25)


# --------------------------------------------------------------------------------------
# The unit-spread exposure
# --------------------------------------------------------------------------------------
def test_unit_spread_exposure_is_half_the_spread_on_every_leg():
    """A full spread of 1 on a $1/$1 trade with 20 selected pairs.

    Entry: half the spread on each leg on the first day on the book,
    (0.5 + 0.5) / 20 = 0.05.  Exit: half the spread on each leg's close value; flat prices
    leave both legs at 1, so another (0.5 + 0.5) / 20 = 0.05 on the close day.  The days
    between carry nothing.  The trade opens on the first day of January and closes on the
    last day of February, so the two months get 0.05 each.
    """
    cal = pd.bdate_range("1990-01-02", "1990-02-28")
    n = len(cal)
    returns = np.zeros((n, 2))
    trades = _trade_frame(0, n - 1)
    selected = costs.selected_counts(20)
    masks = costs.portfolio_masks(trades["rank"].to_numpy(np.int64))
    values = costs.book_paths(trades, returns, n)
    unit, month_end = costs._cost_dollars(
        trades, np.ones((n, 2)), values, np.zeros(n), 0.0, 360.0, cal)
    series = costs._portfolio_day_series(values, unit, masks, selected, month_end)[
        ("top20", "committed")]
    exposure = costs._unit_spread_monthly(series, cal, "committed")
    assert exposure.iloc[0] == pytest.approx(0.05)
    assert exposure.iloc[1] == pytest.approx(0.05)


# --------------------------------------------------------------------------------------
# The linearisation check
# --------------------------------------------------------------------------------------
def test_net_at_breakeven_is_zero_on_a_synthetic_cohort():
    """One trade, one pair, a small drift: re-compounding at s* gives back about zero.

    The break-even is defined on the linear form, s* = sum(G) / sum(U), so the compounded
    mean monthly net at s* is not exactly zero: its residual is second order in
    s* x U = G.  With daily returns of order 1e-4 the monthly gross is of order 1e-3, so
    the residual is of order 1e-6 and the gross mean is ~1e-3 -- two orders larger.
    """
    cal = pd.bdate_range("1990-01-02", "1990-06-29")
    n = len(cal)
    rng = np.random.default_rng(11)
    returns = rng.normal(0.0, 1e-4, size=(n, 2))
    returns[:, 0] += 5e-5
    returns[:, 1] += 2e-5
    trades = _trade_frame(0, n - 1)
    # One pair reports only `all` (#167): `top20` needs 20 pairs.  The committed
    # denominator is still N = 1, so the arithmetic below is unchanged.
    selected = costs.selected_counts(1)
    masks = costs.portfolio_masks(trades["rank"].to_numpy(np.int64))
    values = costs.book_paths(trades, returns, n)
    unit, month_end = costs._cost_dollars(
        trades, np.ones((n, 2)), values, np.zeros(n), 0.0, 360.0, cal)
    series = costs._portfolio_day_series(values, unit, masks, selected, month_end)[
        ("all", "committed")]
    gross = costs.scenario_monthly(series, cal, "committed", 0.0, 0.0, 0.0)
    exposure = costs._unit_spread_monthly(series, cal, "committed")
    frames = {("S1", "all", "committed"): gross}
    daily = {pd.Timestamp("1990-01-31"): (cal, series)}
    row = costs._breakeven(
        frames, {},
        {("all", "committed"): {"monthly": exposure, "daily": daily}},
        # The strategy series' end is the sample's last month end, as ``run`` sets it.
        pd.Timestamp("1990-06-30"),
    ).iloc[0]
    assert row["breakeven_spread"] == pytest.approx(
        float(gross.sum() / exposure.sum()))
    assert abs(row["net_at_breakeven"]) < 1e-5
    assert abs(row["net_at_breakeven"]) < 0.05 * abs(float(gross.mean()))


# --------------------------------------------------------------------------------------
# Pooling the replication and E1
# --------------------------------------------------------------------------------------
def test_pooling_two_periods_with_unequal_turnover_is_the_ratio_of_sums():
    """The 2000s are pooled from the sums, not from the two ratios.

    Replication 2000s: gross 0.0072 over exposure 0.72 -> 0.010 = 100 bp.
    E1 2000s:          gross 0.0021 over exposure 0.42 -> 0.005 =  50 bp.
    Pooled: (0.0072 + 0.0021) / (0.72 + 0.42) = 0.0093 / 1.14 = 0.008158 -> 81.58 bp.
    The month-weighted mean of the ratios is (100 x 36 + 50 x 84) / 120 = 65.0 bp: it
    weights E1's 50 bp by months even though E1's exposure per month (0.005) is a quarter
    of the replication's (0.02), so it overweights the cheaper, lower-turnover period.
    """
    replication = pd.DataFrame([
        {"decade": "1990s", "portfolio": "top20", "capital": "employed",
         "gross_sum": 0.0032, "exposure_sum": 0.40, "n_months": 120},
        {"decade": "2000s", "portfolio": "top20", "capital": "employed",
         "gross_sum": 0.0072, "exposure_sum": 0.72, "n_months": 36},
    ])
    e1 = pd.DataFrame([
        {"decade": "2000s", "portfolio": "top20", "capital": "employed",
         "gross_sum": 0.0021, "exposure_sum": 0.42, "n_months": 84},
        {"decade": "2020s", "portfolio": "top20", "capital": "employed",
         "gross_sum": 0.0030, "exposure_sum": 0.75, "n_months": 75},
    ])
    table = compare.breakeven_table(replication, e1)
    assert list(table["decade"]) == list(compare.DECADES)
    assert table["paper_bp"].eq(compare.PAPER_BREAKEVEN_BP).all()
    nineties = table.loc[table["decade"] == "1990s"].iloc[0]
    assert nineties["breakeven_bp"] == pytest.approx(80.0)
    two_thousands = table.loc[table["decade"] == "2000s"].iloc[0]
    assert two_thousands["replication_breakeven_bp"] == pytest.approx(100.0)
    assert two_thousands["e1_breakeven_bp"] == pytest.approx(50.0)
    assert two_thousands["breakeven_bp"] == pytest.approx(0.0093 / 1.14 * 1e4)
    assert two_thousands["breakeven_bp"] != pytest.approx(65.0)
    assert two_thousands["n_months_replication"] == 36
    assert two_thousands["n_months_e1"] == 84
    twenty_twenties = table.loc[table["decade"] == "2020s"].iloc[0]
    assert twenty_twenties["breakeven_bp"] == pytest.approx(40.0)
    assert np.isnan(twenty_twenties["replication_breakeven_bp"])
