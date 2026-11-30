"""Hand-calculated tests of the cost model's accounting contract.

Every expected number here is written out in the comment above the assertion, so the
test is the arithmetic of the module docstring: the engine's book, the gross rebuild,
the cost dollars on the right days, the calendar-day borrow and the component drags.
The synthetic E3 cross-check at the end pins the interface ``project.extension.ml``
uses: the cost model's S3 must be exactly what ``net_series`` builds from the drags.
"""

from __future__ import annotations

from collections import defaultdict

import numpy as np
import pandas as pd
import pytest

from project.extension import costs

# A 4% quote is a 2% spread and a 1% half spread; 10 bp of commission is 0.001.
HALF_SPREAD = 0.01
COMMISSION = 10.0
BORROW_BP = 360.0          # 360 bp over a 360-day year is 1 bp a calendar day
DAY_COUNT = 360.0
ONE_DAY_FEE = BORROW_BP / 1e4 / DAY_COUNT      # 1e-4


def _trade_frame(open_day, close_day, long_col, short_col, rank=1):
    return pd.DataFrame(
        {
            "rank": np.asarray(rank, dtype=np.int64),
            "open_day": np.asarray(open_day, dtype=np.int64),
            "close_day": np.asarray(close_day, dtype=np.int64),
            "long_col": np.asarray(long_col, dtype=np.int64),
            "short_col": np.asarray(short_col, dtype=np.int64),
        }
    )


def _scenarios(trades, spread, returns, cal, selected, commission=COMMISSION):
    """The four scenario rows of ``net_monthly``, keyed like the cost model's output."""
    scales = {
        "gross": (0.0, 0.0, 0.0),
        "spread": (1.0, 0.0, 0.0),
        "s2": (1.0, 1.0, 0.0),
        "s3": (1.0, 1.0, 1.0),
    }
    return {
        label: costs.net_monthly(
            trades, spread, returns, np.full(len(cal), commission), BORROW_BP,
            DAY_COUNT, cal, selected, spread_scale=s, commission_scale=c, borrow_scale=b,
        )
        for label, (s, c, b) in scales.items()
    }


def _drags(rows, key):
    gross = rows["gross"][key]
    return {
        "spread": gross - rows["spread"][key],
        "commission": rows["spread"][key] - rows["s2"][key],
        "borrow": rows["s2"][key] - rows["s3"][key],
    }


# --------------------------------------------------------------------------------------
# The engine's book and the gross rebuild
# --------------------------------------------------------------------------------------
def test_book_values_and_gross_with_a_rising_short_book():
    """Short falls 10% on days 1 and 2: S = 1, 0.9, 0.81 and Q = 1, 1.1, 1.21."""
    cal = pd.bdate_range("2020-01-06", "2020-01-09")          # Mon..Thu, four days
    returns = np.zeros((4, 2))
    returns[1, 1] = -0.10
    returns[2, 1] = -0.10
    trades = _trade_frame([0], [3], [0], [1])                 # open Mon, close Thu

    values = costs.book_paths(trades, returns, len(cal))
    # The trade is on the book on days 1..3; day 0 is before the close of the open day.
    np.testing.assert_allclose(values["long_start"][0], [0.0, 1.0, 1.0, 1.0])
    np.testing.assert_allclose(values["short_start"][0], [0.0, 1.0, 0.9, 0.81])
    np.testing.assert_allclose(values["short_end"][0], [0.0, 0.9, 0.81, 0.81])
    # Q <- max(Q (1 - r_short), 0): 1, then 1.1, then 1.21, stored at the start of the day.
    np.testing.assert_allclose(values["short_position_start"][0], [0.0, 1.0, 1.1, 1.21])

    # A one-pair selection reports only `all` (#167): `top20` needs 20 pairs.
    rows = _scenarios(trades, np.zeros((4, 2)), returns, cal, costs.selected_counts(1),
                      commission=0.0)
    # committed: pi = dL - dS = 0.1 then 0.09 (S is a buy-and-hold value), so 1.1*1.09-1.
    assert rows["gross"][("all", "committed")].iloc[0] == pytest.approx(0.199)
    # employed: the long book is flat; the short book returns -0.1 twice, 0.81 - 1.
    assert rows["gross"][("all", "employed")].iloc[0] == pytest.approx(0.19)
    # Borrow on the shorted stock's start-of-day value: 1e-4 * (1, 0.9, 0.81).
    result = costs.trade_costs(
        trades, np.zeros((4, 2)), returns, np.zeros(4), BORROW_BP, DAY_COUNT, cal=cal
    )
    np.testing.assert_allclose(
        result["dollars"]["borrow_short"][0], [0.0, 1e-4, 0.9e-4, 0.81e-4])
    # committed: the drag is the compounded difference, 0.199 - (S3 month).
    drags = _drags(rows, ("all", "committed"))
    assert drags["borrow"].iloc[0] == pytest.approx(
        0.199 - ((1 + 0.1 - 1e-4) * (1 + 0.09 - 9e-5) * (1 - 8.1e-5) - 1))
    # In the employed short book the fee becomes Q-weighted: 1e-4 a day, three days.
    drags = _drags(rows, ("all", "employed"))
    assert drags["borrow"].iloc[0] == pytest.approx(0.9001 ** 2 * 1.0001 - 0.81)


def test_book_values_and_gross_with_a_falling_short_book():
    """Short rises 10% on days 1 and 2: S = 1, 1.1, 1.21 and Q = 1, 0.9, 0.81."""
    cal = pd.bdate_range("2020-01-06", "2020-01-09")
    returns = np.zeros((4, 2))
    returns[1, 1] = 0.10
    returns[2, 1] = 0.10
    trades = _trade_frame([0], [3], [0], [1])

    # A one-pair selection reports only `all` (#167): `top20` needs 20 pairs.
    rows = _scenarios(trades, np.zeros((4, 2)), returns, cal, costs.selected_counts(1),
                      commission=0.0)
    # committed: pi = -dS = -0.1 then -0.11 (S grows), so 0.9 * 0.89 - 1.
    assert rows["gross"][("all", "committed")].iloc[0] == pytest.approx(-0.199)
    # employed: the short book returns +0.1 twice, so long minus short is -0.21.
    assert rows["gross"][("all", "employed")].iloc[0] == pytest.approx(-0.21)
    # Borrow on the growing liability: 1e-4 * (1, 1.1, 1.21), compounded in the drag.
    result = costs.trade_costs(
        trades, np.zeros((4, 2)), returns, np.zeros(4), BORROW_BP, DAY_COUNT, cal=cal
    )
    np.testing.assert_allclose(
        result["dollars"]["borrow_short"][0], [0.0, 1e-4, 1.1e-4, 1.21e-4])
    assert _drags(rows, ("all", "committed"))["borrow"].iloc[0] == pytest.approx(
        -0.199 - ((1 - 0.1 - 1e-4) * (1 - 0.11 - 1.1e-4) * (1 - 1.21e-4) - 1))


def test_the_short_books_cost_is_weighted_by_q_not_by_s():
    """Two shorts with different Q/S: the employed cost follows Q, not the stock value.

    Pair A: short falls 50% on day 1, so on day 2 S = 0.5 and Q = 1.5; its 2% quote is a
    1% half spread.  Pair B: flat, S = Q = 1, its 10% quote is a 5% half spread.
    Day 1 (Q = 1 each): the short book returns (1 * -0.5 + 0) / 2 = -0.25; the entry
    costs 0.01 + 0.05 = 0.06 and is Q-weighted by 1 each, so 0.06 / 2 = 0.03.
    Exit dollars on day 2: A 0.01 * 0.5 = 0.005, B 0.05 * 1 = 0.05.
    Q weights (Q/S): A 1.5 / 0.5 = 3, B 1.  sum Q = 1.5 + 1 = 2.5.
    Employed short return cost = (0.005 * 3 + 0.05 * 1) / 2.5 = 0.065 / 2.5 = 0.026.
    An S-weighted book would use (0.005 + 0.05) / 1.5 = 0.03667, so the two differ.
    """
    cal = pd.bdate_range("2020-01-06", "2020-01-09")
    spread = np.zeros((4, 4))
    spread[:, 1] = 0.02
    spread[:, 3] = 0.10
    returns = np.zeros((4, 4))
    returns[1, 1] = -0.50
    trades = _trade_frame([0, 0], [2, 2], [0, 2], [1, 3], rank=[1, 2])
    # Two pairs report only `all` (#167): `top20` needs 20 pairs.
    rows = _scenarios(trades, spread, returns, cal, costs.selected_counts(2))
    gross = rows["gross"][("all", "employed")].iloc[0]
    spread_only = rows["spread"][("all", "employed")].iloc[0]
    # Gross: the short book returns -0.25 on day 1 and 0 on day 2; the long book is flat.
    assert gross == pytest.approx(0.25)
    # Spread only: short book day 1 = -0.25 + 0.03, day 2 = 0.026.
    assert 1.0 - spread_only == pytest.approx(0.78 * 1.026)
    drag = _drags(rows, ("all", "employed"))["spread"].iloc[0]
    assert drag == pytest.approx(0.25 - (1.0 - 0.78 * 1.026))
    # The S-weighted alternative would have cost 0.03667 on day 2 and dragged more.
    s_weighted = 0.25 - (1.0 - 0.78 * 1.03667)
    assert drag != pytest.approx(s_weighted)
    assert abs(drag - s_weighted) > 1e-4


def test_a_holding_period_shorter_than_one_day_raises():
    trades = _trade_frame([3], [3], [0], [1])
    with pytest.raises(ValueError, match="at least one day"):
        costs.book_paths(trades, np.zeros((5, 2)), 5)


# --------------------------------------------------------------------------------------
# When the cost dollars are charged
# --------------------------------------------------------------------------------------
def test_the_entry_is_charged_the_day_after_the_open():
    cal = pd.bdate_range("2020-01-06", "2020-01-09")
    spread = np.full((4, 2), 0.02)
    trades = _trade_frame([0], [3], [0], [1])
    result = costs.trade_costs(
        trades, spread, np.zeros((4, 2)), np.full(4, COMMISSION), BORROW_BP, DAY_COUNT, cal=cal
    )
    dollars = result["dollars"]
    # Nothing on the open day itself, both legs' half spread on day 1.
    assert dollars["spread_long"][0, 0] == 0.0
    assert dollars["spread_long"][0, 1] == pytest.approx(HALF_SPREAD)
    assert dollars["spread_short"][0, 1] == pytest.approx(HALF_SPREAD)
    assert dollars["commission_long"][0, 1] == pytest.approx(0.001)
    assert dollars["commission_short"][0, 1] == pytest.approx(0.001)


def test_an_exit_and_an_entry_on_the_same_day_are_charged_on_their_own_days():
    """A closes on day 3 while B opens on day 3: A's exit is day 3, B's entry day 4.

    Both trades are on the book on day 3 (A until its close, B from its open), so the
    exit and the entry are separate executions: the exit pays on the close day, the
    entry on the first day the new position is on the book.
    """
    cal = pd.bdate_range("2020-01-06", "2020-01-13")          # six business days
    spread = np.full((len(cal), 4), 0.02)
    returns = np.zeros((len(cal), 4))
    trades = _trade_frame([0, 3], [3, 5], [0, 2], [1, 3], rank=[1, 2])
    result = costs.trade_costs(
        trades, spread, np.zeros_like(returns), np.zeros(len(cal)), 0.0, DAY_COUNT, cal=cal
    )
    dollars = result["dollars"]
    # Day 3: A's exit, half spread on each leg's $1 value.
    assert dollars["spread_long"][0, 3] == pytest.approx(HALF_SPREAD)
    assert dollars["spread_short"][0, 3] == pytest.approx(HALF_SPREAD)
    # Day 4: B's entry, $1 a leg; B's own exit is on its close day, day 5.
    assert dollars["spread_long"][1, 3] == 0.0
    assert dollars["spread_long"][1, 4] == pytest.approx(HALF_SPREAD)
    assert dollars["spread_long"][1, 5] == pytest.approx(HALF_SPREAD)
    # Both legs of both trades, so no dollars are lost or double counted.
    assert dollars["spread_long"].sum() == pytest.approx(4 * HALF_SPREAD)


def test_a_trade_spanning_a_month_end_puts_each_cost_in_its_execution_month():
    """Open on 1990-01-30, close on 1990-02-02: entry in January, exit in February."""
    cal = pd.bdate_range("1990-01-29", "1990-02-05")
    open_day = int(cal.get_loc(pd.Timestamp("1990-01-30")))
    close_day = int(cal.get_loc(pd.Timestamp("1990-02-02")))
    spread = np.full((len(cal), 2), 0.02)
    trades = _trade_frame([open_day], [close_day], [0], [1])
    rows = _scenarios(trades, spread, np.zeros((len(cal), 2)), cal, costs.selected_counts(1))
    drags = _drags(rows, ("all", "committed"))
    january = pd.Timestamp("1990-01-31")
    february = pd.Timestamp("1990-02-28")
    # Entry on the first day on the book, 1990-01-31: 0.01 + 0.01 = 0.02.
    assert drags["spread"][january] == pytest.approx(0.02)
    assert drags["spread"][february] == pytest.approx(0.02)
    # The commission follows the same days: 0.001 + 0.001 at each execution.
    assert drags["commission"][january] == pytest.approx(0.002)
    assert drags["commission"][february] == pytest.approx(0.002)
    # And no drag leaks into March.
    assert pd.Timestamp("1990-03-31") not in drags["spread"].index


def test_a_trade_spanning_three_months_is_attributed_month_by_month():
    """Entry cost in January, exit in April, borrow pro rata over calendar days."""
    cal = pd.bdate_range("1990-01-29", "1990-04-30")
    close_day = len(cal) - 1
    spread = np.full((len(cal), 2), 0.02)
    returns = np.zeros((len(cal), 2))
    trades = _trade_frame([1], [close_day], [0], [1])
    rows = _scenarios(trades, spread, returns, cal, costs.selected_counts(20))
    drags = _drags(rows, ("top20", "committed"))
    january = pd.Timestamp("1990-01-31")
    april = pd.Timestamp("1990-04-30")
    # Entry 0.01 + 0.01 = 0.02 over N = 20; exit the same on $1 legs.
    assert drags["spread"][january] == pytest.approx(0.02 / 20)
    assert drags["spread"][april] == pytest.approx(0.02 / 20)
    assert drags["spread"][pd.Timestamp("1990-02-28")] == 0.0
    # Borrow dollars: 1e-4 a calendar day on the $1 short, charged to the month the day
    # falls in (#158).  An interval (cal[t-1], cal[t]] whose days straddle a month end
    # puts the earlier month's days in one extra compounding step dated that month end;
    # the days in the month of cal[t] stay on day t.  ``steps`` is (month, label, days).
    steps = []
    for t in range(2, close_day + 1):
        cursor = cal[t - 1] + pd.Timedelta(1, unit="D")
        while cursor.to_period("M") < cal[t].to_period("M"):
            month_end = cursor.to_period("M").to_timestamp(how="end").normalize()
            steps.append((month_end.to_period("M"), month_end,
                          (month_end - cursor).days + 1))
            cursor = month_end + pd.Timedelta(1, unit="D")
        steps.append((cal[t].to_period("M"), cal[t], (cal[t] - cursor).days + 1))
    per_month = defaultdict(float)
    for period, _label, days in steps:
        per_month[period] += days
    result = costs.trade_costs(
        trades, spread, returns, np.full(len(cal), 10.0), BORROW_BP, DAY_COUNT, cal=cal
    )
    traded = pd.Series(result["dollars"]["borrow_short"][0], index=cal)
    raw = traded.groupby(traded.index.to_period("M")).sum()
    for date, amount in zip(result["month_end"]["date"],
                            result["month_end"]["dollars"][:, 0]):
        period = pd.Timestamp(date).to_period("M")
        raw[period] = raw.get(period, 0.0) + float(amount)
    for period, days in per_month.items():
        assert raw[period] == pytest.approx(days * 1e-4)
    # The component drag compounds inside the month.  Spread and commission are
    # 0.02 / 20 + 0.002 / 20 = 0.0011 at each execution (entry on January 31, exit on
    # April 30); the borrow step is 1e-4 x calendar days / 20.
    entry = {pd.Period("1990-01", "M"): cal[2],
             pd.Period("1990-04", "M"): cal[close_day]}
    execution = {period: -0.0011 for period in entry}
    by_month = defaultdict(dict)
    for period, label, days in steps:
        by_month[period][label] = -1e-4 * days / 20
    for period, steps_by_label in by_month.items():
        if period in entry:
            steps_by_label[entry[period]] += execution[period]
        s2 = execution.get(period, 0.0)
        s3 = np.prod([1.0 + value for value in steps_by_label.values()]) - 1.0
        assert drags["borrow"][period.to_timestamp(how="end").normalize()] == \
            pytest.approx(s2 - s3)


# --------------------------------------------------------------------------------------
# Calendar-day borrow
# --------------------------------------------------------------------------------------
def test_friday_to_monday_borrow_is_three_calendar_days():
    """Open Friday, close Tuesday: Monday accrues 3 days, Tuesday 1, so 4 in all."""
    cal = pd.DatetimeIndex(["2020-01-03", "2020-01-06", "2020-01-07"])  # Fri, Mon, Tue
    trades = _trade_frame([0], [2], [0], [1])
    rows = _scenarios(trades, np.zeros((3, 2)), np.zeros((3, 2)), cal,
                      costs.selected_counts(1), commission=0.0)
    # One pair, committed divides by N = 1: 3e-4 on Monday, 1e-4 on Tuesday, compounded.
    assert _drags(rows, ("all", "committed"))["borrow"].sum() == pytest.approx(
        1 - (1 - 3e-4) * (1 - 1e-4))


def test_the_thanksgiving_holiday_borrow_is_two_calendar_days():
    """2003-11-26 to 2003-11-28 spans the 27th: two calendar days, not one trading day."""
    cal = pd.DatetimeIndex(["2003-11-26", "2003-11-28"])
    trades = _trade_frame([0], [1], [0], [1])
    rows = _scenarios(trades, np.zeros((2, 2)), np.zeros((2, 2)), cal,
                      costs.selected_counts(1), commission=0.0)
    assert _drags(rows, ("all", "committed"))["borrow"].sum() == pytest.approx(2e-4)


def test_the_year_end_borrow_is_split_across_the_two_years():
    """2002-12-30 to 2003-01-03: 1 day in 2002, 3 days in 2003 (New Year's Day is shut)."""
    cal = pd.DatetimeIndex(["2002-12-30", "2002-12-31", "2003-01-02", "2003-01-03"])
    trades = _trade_frame([0], [3], [0], [1])
    rows = _scenarios(trades, np.zeros((4, 2)), np.zeros((4, 2)), cal,
                      costs.selected_counts(1), commission=0.0)
    drags = _drags(rows, ("all", "committed"))
    assert drags["borrow"][pd.Timestamp("2002-12-31")] == pytest.approx(1e-4)
    # 2003-01-02 accrues the two days since 2002-12-31, 2003-01-03 one more.
    assert drags["borrow"][pd.Timestamp("2003-01-31")] == pytest.approx(
        1 - (1 - 2e-4) * (1 - 1e-4))


# --------------------------------------------------------------------------------------
# The component drags
# --------------------------------------------------------------------------------------
def test_components_add_up_to_s3_and_are_indexed_by_the_gross_months():
    cal = pd.bdate_range("1990-01-29", "1990-02-28")
    spread = np.full((len(cal), 2), 0.02)
    trades = _trade_frame([0], [len(cal) - 1], [0], [1])
    rows = _scenarios(trades, spread, np.zeros((len(cal), 2)), cal, costs.selected_counts(20))
    for key in rows["gross"]:
        gross = rows["gross"][key]
        drags = _drags(rows, key)
        rebuilt = gross.copy()
        for component in costs.COMPONENTS:
            assert drags[component].index.equals(gross.index)
            rebuilt = rebuilt - drags[component]
        assert (rebuilt - rows["s3"][key]).abs().max() == pytest.approx(0.0)


def test_zero_costs_make_s2_and_s3_identical_to_gross():
    cal = pd.bdate_range("1990-01-29", "1990-06-29")
    spread = np.zeros((len(cal), 2))
    trades = _trade_frame([1], [len(cal) - 1], [0], [1])
    rows = {
        label: costs.net_monthly(
            trades, spread, np.zeros((len(cal), 2)), np.zeros(len(cal)), 0.0, DAY_COUNT,
            cal, costs.selected_counts(20), spread_scale=s, commission_scale=c,
            borrow_scale=b,
        )
        for label, (s, c, b) in {
            "gross": (0, 0, 0), "spread": (1, 0, 0), "s2": (1, 1, 0), "s3": (1, 1, 1),
        }.items()
    }
    for key in rows["gross"]:
        for label in ("spread", "s2", "s3"):
            assert (rows[label][key] - rows["gross"][key]).abs().max() == 0.0
        assert _drags(rows, key)["spread"].abs().max() == 0.0


# --------------------------------------------------------------------------------------
# The interface E3 uses: cohort_labels -> drag rows -> drag_series -> net_series
# --------------------------------------------------------------------------------------
def _synthetic_cache(directory, month, dates, rets, last_day="1990-06-29"):
    """A 20-pair cache whose rank-1 trade opens on day 1 and closes on day 60.

    The selection keeps 20 pairs so the engine reports ``top20`` (#167); only rank 1
    trades, and the other 19 pairs are never opened.
    """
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
            "rank": [1], "open_date": [open_date], "close_date": [close_date],
            "reason": ["time"], "long_permno": [10001], "short_permno": [10002],
            "payoff": [long_growth - short_growth],
            "open_day": [open_day], "close_day": [close_day],
        }
    )
    trades.to_parquet(directory / "w1_trades.parquet")
    trades.to_parquet(directory / "w0_trades.parquet")
    pd.DataFrame(
        {"rank": np.arange(1, 21), "permno_1": 10001, "permno_2": 10002,
         "distance": 0.1, "sigma": 0.01}
    ).to_parquet(directory / "pairs.parquet")
    months = pd.DatetimeIndex(sorted({d.to_period("M").to_timestamp(how="end").normalize()
                                      for d in cal}))
    rows = [
        {"table": "t1", "sector": "all", "wait": 1, "portfolio": "top20",
         "capital": capital, "month_end": month_end, "ret": 0.01 + 0.001 * i}
        for capital in ("committed", "employed")
        for i, month_end in enumerate(months)
    ]
    pd.DataFrame(rows).to_parquet(directory / "monthly.parquet")
    (directory / "summary.json").write_text("{}")


def test_the_e3_net_series_is_the_cost_models_s3(tmp_path, monkeypatch):
    """``ml.net_series`` (gross minus the summed drag rows) equals the cost model's S3."""
    from project.extension import ml

    dates = pd.bdate_range("1990-01-01", "1990-06-29")
    rng = np.random.default_rng(5)
    rets = rng.standard_normal((len(dates), 2)) * 0.01
    returns = pd.DataFrame(
        {"permno": np.repeat([10001, 10002], len(dates)),
         "date": np.tile(dates, 2), "ret": np.concatenate([rets[:, 0], rets[:, 1]])}
    )
    quotes = pd.DataFrame(
        {"permno": np.repeat([10001, 10002], len(dates)),
         "date": np.tile(dates, 2),
         "dlybid": 99.0, "dlyask": 101.0, "dlyhigh": 102.0, "dlylow": 98.0,
         "dlyprc": 100.0}
    )
    cfg = {
        "spread_sources": ["crsp_quoted"],
        "commission_one_way_bp": {
            "fixed_until": "1975-04", "fixed_bp": 70.0, "linear_to_date": "2002-12",
            "linear_to_bp": 10.0, "after_bp": 5.0,
        },
        "borrow_fee_bp_per_year": 25.0,
        "borrow_fee_day_count": 360.0,
        "stress": {"spread_multipliers": [1], "borrow_fee_bp_per_year": [25.0]},
    }
    monkeypatch.setattr(costs, "read_returns", lambda *a, **k: returns)
    monkeypatch.setattr(costs, "read_quotes", lambda *a, **k: quotes)
    monkeypatch.setattr(costs, "trading_calendar", lambda a, b: pd.bdate_range(a, b))
    monkeypatch.setattr(costs, "ext_config", lambda name=None: cfg)
    monkeypatch.setattr(costs, "results_dir",
                        lambda experiment, kind: tmp_path / "results" / kind)
    monkeypatch.setattr(ml, "ext_config", lambda name=None: cfg)

    root = tmp_path / "cohorts"
    months = ["1990-01", "1990-02"]
    for month in months:
        _synthetic_cache(root / month, month, dates, rets)
    drags_root = tmp_path / "drags"
    monkeypatch.setattr(ml, "drag_path",
                        lambda name, month: drags_root / name / f"{month}.parquet")

    result = costs.run(root, "1990-01", "1990-02", "e3check", zero_costs=False)
    for month in months:
        _labels, drag_rows = ml.cohort_labels(root / month, month)
        assert not drag_rows.empty
        path = ml.drag_path("e3check", month)
        path.parent.mkdir(parents=True, exist_ok=True)
        drag_rows.to_parquet(path)

    for capital in costs.CAPITALS:
        gross = result["frames"][("S1", "top20", capital)]
        s3 = result["frames"][("S3", "top20", capital)]
        net = ml.net_series(gross, "e3check", months, capital=capital)
        common = net.index.intersection(s3.index)
        assert len(common) == len(s3.index)
        assert (net.reindex(common) - s3.reindex(common)).abs().max() < 1e-15


def test_book_paths_numba_kernel_matches_reference_recurrence():
    """Randomized reference-vs-optimized check, including missing returns."""

    def reference(trades, returns, n_days):
        n_trades = len(trades)
        out = {key: np.zeros((n_trades, n_days)) for key in costs.VALUE_KEYS}
        clean = np.where(np.isfinite(returns), returns, 0.0)
        for k, trade in trades.iterrows():
            first, last = int(trade.open_day) + 1, int(trade.close_day) + 1
            lv = np.cumprod(1.0 + clean[first:last, int(trade.long_col)])
            sr = clean[first:last, int(trade.short_col)]
            sv = np.cumprod(1.0 + sr)
            out["long_start"][k, first:last] = np.concatenate(([1.0], lv[:-1]))
            out["long_end"][k, first:last] = lv
            out["short_start"][k, first:last] = np.concatenate(([1.0], sv[:-1]))
            out["short_end"][k, first:last] = sv
            q = 1.0
            for offset, r in enumerate(sr):
                out["short_position_start"][k, first + offset] = q
                q = max(q * (1.0 - r), 0.0)
        return out

    rng = np.random.default_rng(11)
    n_days, n_stocks, n_trades = 30, 6, 20
    returns = rng.normal(0.0, 0.02, (n_days, n_stocks))
    returns[rng.random(returns.shape) < 0.1] = np.nan
    opens = rng.integers(0, 15, n_trades)
    closes = np.minimum(n_days - 1, opens + rng.integers(1, 10, n_trades))
    trades = pd.DataFrame({
        "open_day": opens,
        "close_day": closes,
        "long_col": rng.integers(0, n_stocks, n_trades),
        "short_col": rng.integers(0, n_stocks, n_trades),
    })
    got = costs.book_paths(trades, returns, n_days)
    expected = reference(trades, returns, n_days)
    for key in costs.VALUE_KEYS:
        assert np.array_equal(got[key], expected[key], equal_nan=True), key


def test_fast_cost_monthly_compounding_matches_groupby_reference():
    from project.evaluation import cohort_monthly

    rng = np.random.default_rng(13)
    index = pd.bdate_range("2001-11-01", periods=45).append(
        pd.DatetimeIndex(["2001-12-31"]))
    values = rng.normal(0.0, 0.01, len(index))
    values[rng.random(len(index)) < 0.2] = np.nan
    reference = cohort_monthly(pd.Series(values, index=index))
    got = costs._compound_monthly(values, index)
    assert got.index.equals(reference.index)
    assert np.array_equal(got.to_numpy(), reference.to_numpy(), equal_nan=True)
