"""Hand-calculated tests of the borrow month split (#158).

PR #149 accrued the borrow of a trading day ``t`` over the calendar days
``(cal[t-1], cal[t]]`` but charged all of them on ``t``.  When a weekend or holiday
straddles a month end, the earlier month's days were charged in the later month: for
2020-05-28, 2020-05-29 and 2020-06-01 with a trade opened on May 28 and closed on June 1,
the model charged 1 day in May and 3 in June, where the holding days are May 29-31 (3 in
May) and June 1 (1 in June).

The split charges each calendar day to the month it is in.  An interval's days in an
earlier month become one month-end accrual, dated that month's last calendar day, at the
same daily fee, on the same value and for the same trades as day ``t``.  It compounds as
one extra step in its month, after the month's last trading day and with zero gross
return.  Every expected number below is written out in the comment above the assertion,
so a reviewer can redo it on paper.
"""

from __future__ import annotations

from collections import defaultdict

import numpy as np
import pandas as pd
import pytest

from project.extension import costs

BORROW_BP = 360.0          # 360 bp over a 360-day year is 1 bp a calendar day
DAY_COUNT = 360.0
FEE = BORROW_BP / 1e4 / DAY_COUNT      # 1e-4 a calendar day on $1 of short


def _trade_frame(open_day, close_day, long_col, short_col, rank=None):
    rank = np.arange(1, len(open_day) + 1) if rank is None else rank
    return pd.DataFrame(
        {
            "rank": np.asarray(rank, dtype=np.int64),
            "open_day": np.asarray(open_day, dtype=np.int64),
            "close_day": np.asarray(close_day, dtype=np.int64),
            "long_col": np.asarray(long_col, dtype=np.int64),
            "short_col": np.asarray(short_col, dtype=np.int64),
        }
    )


def _monthly(trades, returns, cal, capital: str, borrow_scale: float = 1.0):
    """The ``all`` monthly row of ``net_monthly`` with zero spread and commission.

    A one-pair selection reports only ``all`` under #167's rule, and ``N`` stays 1, so
    every hand-computed number below is unchanged.
    """
    n_days = len(cal)
    return costs.net_monthly(
        trades,
        np.zeros((n_days, returns.shape[1])),
        returns,
        np.zeros(n_days),
        BORROW_BP,
        DAY_COUNT,
        cal,
        costs.selected_counts(int(np.max(trades["rank"]))),
        borrow_scale=borrow_scale,
    )[("all", capital)]


# --------------------------------------------------------------------------------------
# The issue's reproduction
# --------------------------------------------------------------------------------------
def test_may_june_borrow_is_three_days_in_may_and_one_in_june():
    """2020-05-28 (Thu), 2020-05-29 (Fri), 2020-06-01 (Mon), 360 bp / 360 days.

    The trade opens at the close of May 28 and closes at the close of June 1, so it is
    on the book on May 29 and June 1.  The short stock falls 10% on May 29: S = 1, 0.9,
    0.9 and Q = 1, 1.1.  The borrow is one basis point a calendar day on S[k, t-1]:

      May 29: (May 28, May 29] = 1 day in May            1e-4 x 1        = 1.0e-4
      Jun 1:  (May 29, Jun 1] = May 30, May 31, Jun 1
              May 30-31: 2 days in May, dated May 31    1e-4 x 2 x 0.9  = 1.8e-4
              Jun 1:     1 day in June                  1e-4 x 1 x 0.9  = 0.9e-4

    May gets 3 days (1 + 2) and June 1; the lifetime total is 3.7e-4, as in #149.

    committed (N = 1), gross pi = dL - dS:
      May 29: 0 - (0.9 - 1) = 0.1, less 1e-4
      May 31: extra row, gross 0, less 1.8e-4
      May S3 = (1 + 0.1 - 1e-4)(1 - 1.8e-4) - 1 = 1.0999 x 0.99982 - 1
             = 0.099702018
      Jun 1: gross 0, less 0.9e-4 -> June S3 = -0.9e-4

    employed, short book (Q / S weights, open book Q):
      May 29: short return Q r / Q = -0.1; borrow 1e-4 x (1/1) / 1 = 1e-4
      May 31: 1.8e-4 x (1.1/0.9) / 1.1 = 2e-4
      short May = (1 - 0.1 + 1e-4)(1 + 2e-4) - 1 = 0.9001 x 1.0002 - 1
                = -0.09971998, long May = 0 -> employed May = +0.09971998
      Jun 1: 0.9e-4 x (1.1/0.9) / 1.1 = 1e-4 -> employed June = -1e-4
    """
    cal = pd.DatetimeIndex(["2020-05-28", "2020-05-29", "2020-06-01"])
    returns = np.zeros((3, 2))
    returns[1, 1] = -0.10
    trades = _trade_frame([0], [2], [0], [1])

    result = costs.trade_costs(
        trades, np.zeros((3, 2)), returns, np.zeros(3), BORROW_BP, DAY_COUNT, cal=cal
    )
    assert result["per_trade"]["cost_borrow"].iloc[0] == pytest.approx(3.7e-4)
    # The month-end record is May 30-31, two days, 1.8e-4 dollars on the $0.90 short.
    month_end = result["month_end"]
    assert [pd.Timestamp(date) for date in month_end["date"]] == [pd.Timestamp("2020-05-31")]
    assert month_end["days"].tolist() == pytest.approx([2.0])
    assert month_end["dollars"][0, 0] == pytest.approx(1.8e-4)
    # The trading-day arrays keep only the days in the month of their trading close.
    assert result["dollars"]["borrow_short"][0].tolist() == pytest.approx([0.0, 1e-4, 0.9e-4])

    may, june = pd.Timestamp("2020-05-31"), pd.Timestamp("2020-06-30")
    committed = _monthly(trades, returns, cal, "committed")
    employed = _monthly(trades, returns, cal, "employed")
    assert committed[may] == pytest.approx((1 + 0.1 - 1e-4) * (1 - 1.8e-4) - 1)
    assert committed[june] == pytest.approx(-0.9e-4)
    assert employed[may] == pytest.approx(-((1 - 0.1 + 1e-4) * (1 + 2e-4) - 1))
    assert employed[june] == pytest.approx(-1e-4)
    # The net rows keep exactly the gross months (May and June for both capitals).
    gross = _monthly(trades, returns, cal, "committed", borrow_scale=0.0)
    assert list(gross.index) == [may, june]
    assert list(committed.index) == list(gross.index)
    assert list(employed.index) == [may, june]


# --------------------------------------------------------------------------------------
# December / January: the year end inside an interval
# --------------------------------------------------------------------------------------
def test_december_january_borrow_splits_at_the_year_end():
    """2022-12-30 is a Friday and 2022-12-31 a Saturday, so the year end is inside the
    interval: cal = 2022-12-29, 2022-12-30, 2023-01-03.

    The trade opens at the close of Dec 29 and closes at the close of Jan 3, so it is on
    the book on Dec 30 and Jan 3.  Returns are zero: S = Q = 1.

      Dec 30: (Dec 29, Dec 30] = 1 day in December            1e-4
      Jan 3:  (Dec 30, Jan 3] = Dec 31, Jan 1, Jan 2, Jan 3
              Dec 31: 1 day in December, dated Dec 31        1e-4
              Jan 1-3: 3 days in January                     3e-4

    December = 2 days = 2e-4, January = 3 days = 3e-4, lifetime 5 days = 5e-4.
    committed (N = 1): Dec S3 = (1 - 1e-4)(1 - 1e-4) - 1 = -1.9999e-4;
    Jan S3 = (1 - 3e-4) - 1 = -3e-4.
    employed: short Dec = (1 + 1e-4)(1 + 1e-4) - 1 = 2.0001e-4, short Jan = 3e-4,
    long both 0 -> employed Dec = -2.0001e-4 and Jan = -3e-4.
    """
    cal = pd.DatetimeIndex(["2022-12-29", "2022-12-30", "2023-01-03"])
    returns = np.zeros((3, 2))
    trades = _trade_frame([0], [2], [0], [1])

    result = costs.trade_costs(
        trades, np.zeros((3, 2)), returns, np.zeros(3), BORROW_BP, DAY_COUNT, cal=cal
    )
    assert result["per_trade"]["cost_borrow"].iloc[0] == pytest.approx(5e-4)
    month_end = result["month_end"]
    assert [pd.Timestamp(date) for date in month_end["date"]] == [pd.Timestamp("2022-12-31")]
    assert month_end["days"].tolist() == pytest.approx([1.0])
    assert month_end["dollars"][0, 0] == pytest.approx(1e-4)

    december, january = pd.Timestamp("2022-12-31"), pd.Timestamp("2023-01-31")
    committed = _monthly(trades, returns, cal, "committed")
    employed = _monthly(trades, returns, cal, "employed")
    assert committed[december] == pytest.approx((1 - 1e-4) * (1 - 1e-4) - 1)
    assert committed[january] == pytest.approx(-3e-4)
    assert employed[december] == pytest.approx(-((1 + 1e-4) * (1 + 1e-4) - 1))
    assert employed[january] == pytest.approx(-3e-4)


def test_a_december_close_on_the_31st_has_no_month_end_accrual():
    """2021-12-31 is a Friday and the last trading day of December: nothing crosses.

    cal = 2021-12-30, 2021-12-31, 2022-01-03; the trade opens at the close of Dec 30 and
    closes at the close of Jan 3.
      Dec 31: (Dec 30, Dec 31] = 1 day in December -> 1e-4
      Jan 3:  (Dec 31, Jan 3] = Jan 1, Jan 2, Jan 3 -> 3e-4
    December = 1e-4 and January = 3e-4.  This is the calendar the old year-end test used:
    it cannot catch the defect because no interval crosses the year boundary.
    """
    cal = pd.DatetimeIndex(["2021-12-30", "2021-12-31", "2022-01-03"])
    returns = np.zeros((3, 2))
    trades = _trade_frame([0], [2], [0], [1])

    result = costs.trade_costs(
        trades, np.zeros((3, 2)), returns, np.zeros(3), BORROW_BP, DAY_COUNT, cal=cal
    )
    assert result["month_end"]["date"].shape[0] == 0
    committed = _monthly(trades, returns, cal, "committed")
    assert committed[pd.Timestamp("2021-12-31")] == pytest.approx(-1e-4)
    assert committed[pd.Timestamp("2022-01-31")] == pytest.approx(-3e-4)


# --------------------------------------------------------------------------------------
# A trade opened at the close of the last trading day of a month
# --------------------------------------------------------------------------------------
def test_a_month_end_accrual_is_charged_in_its_month_on_the_employed_basis():
    """A trade opened at the close of May 29, the last trading day of May.

    cal = 2020-05-28, 05-29, 06-01, 06-02, 06-03.  Trade A opens at the close of day 0
    and trade B at the close of day 1 (May 29); both close at the close of day 3
    (June 2).  B is on the book on June 1 and June 2, and A is live on May 29, so the
    portfolio has a live day in May.  Returns are zero: S = Q = 1.

      June 1: (May 29, Jun 1] = May 30, May 31, Jun 1
              May 30-31: 2 days in May, dated May 31 -> 2e-4 on each trade
              Jun 1: 1 day in June                    -> 1e-4 on each trade
      June 2: (Jun 1, Jun 2] = 1 day in June          -> 1e-4 on each trade

    May is live, so the May 31 accrual is a step in May:
      May 29 (A only): 1e-4 x (Q/S = 1) / Q = 1     = 1e-4
      May 31 (both):   (2e-4 x 1 + 2e-4 x 1) / 2    = 2e-4
      short May = (1 + 1e-4)(1 + 2e-4) - 1 = 3.0002e-4, long May = 0
      employed May = -3.0002e-4
    June: 1e-4 a day on an open book of 2, so short June = (1 + 1e-4)^2 - 1 = 2.0001e-4
    and employed June = -2.0001e-4.
    """
    cal = pd.bdate_range("2020-05-28", "2020-06-03")
    returns = np.zeros((len(cal), 2))
    trades = _trade_frame([0, 1], [3, 3], [0, 1], [1, 0])

    employed = _monthly(trades, returns, cal, "employed")
    assert employed[pd.Timestamp("2020-05-31")] == pytest.approx(
        -((1 + 1e-4) * (1 + 2e-4) - 1)
    )
    assert employed[pd.Timestamp("2020-06-30")] == pytest.approx(
        -((1 + 1e-4) * (1 + 1e-4) - 1)
    )


def test_a_month_end_accrual_falls_back_to_day_t_when_its_month_has_no_live_day():
    """Trade B alone: the employed portfolio has no live day in May.

    May 31 is not a gross month for the employed portfolio (B is on the book only from
    June 1), so the 2 days are charged on day t as before, with June's weights:
      June 1: 2e-4 (month-end) + 1e-4 (same month) = 3e-4
      June 2: 1e-4
      short June = (1 + 3e-4)(1 + 1e-4) - 1; employed June = -that
    and there is no May row.  The committed portfolio's gross series is defined on every
    day of the calendar, so it does have a May row and the accrual is the May 31 step:
      May = (1 - 2e-4) - 1 = -2e-4.
    """
    cal = pd.bdate_range("2020-05-28", "2020-06-03")
    returns = np.zeros((len(cal), 2))
    trades = _trade_frame([1], [3], [0], [1])

    employed = _monthly(trades, returns, cal, "employed")
    assert pd.Timestamp("2020-05-31") not in employed.index
    assert employed[pd.Timestamp("2020-06-30")] == pytest.approx(
        -((1 + 3e-4) * (1 + 1e-4) - 1)
    )
    committed = _monthly(trades, returns, cal, "committed")
    assert committed[pd.Timestamp("2020-05-31")] == pytest.approx(-2e-4)


# --------------------------------------------------------------------------------------
# The split moves days, not dollars
# --------------------------------------------------------------------------------------
def test_lifetime_borrow_dollars_are_unchanged_and_only_the_month_split_differs():
    """#149's charge: counts[t] = (cal[t] - cal[t-1]).days on day t, for days on book.

    The split charges the same calendar days at the same fee on the same values, so each
    trade's lifetime total is unchanged; the monthly totals move.  The synthetic cohort
    spans six month ends, so several intervals cross one.
    """
    rng = np.random.default_rng(20200601)
    cal = pd.bdate_range("1990-01-02", "1990-06-29")
    n_days = len(cal)
    returns = rng.standard_normal((n_days, 4)) * 0.02
    trades = _trade_frame([0, 1, 20, 40], [n_days - 1, 80, 100, 120], [0, 1, 2, 3], [1, 2, 3, 0])
    result = costs.trade_costs(
        trades, np.zeros((n_days, 4)), returns, np.zeros(n_days), BORROW_BP, DAY_COUNT,
        cal=cal,
    )

    counts = np.ones(n_days)
    counts[1:] = np.asarray((cal[1:] - cal[:-1]).days, dtype=float)
    short_start = result["values"]["short_start"]
    for k in range(len(trades)):
        start = int(trades["open_day"].iloc[k]) + 1
        stop = int(trades["close_day"].iloc[k]) + 1
        old_total = FEE * float(np.sum(counts[start:stop] * short_start[k, start:stop]))
        assert result["per_trade"]["cost_borrow"].iloc[k] == pytest.approx(
            old_total, rel=1e-12
        )

    old_months = defaultdict(float)
    new_months = defaultdict(float)
    for t in range(n_days):
        period = cal[t].to_period("M")
        old_months[period] += FEE * float(counts[t] * short_start[:, t].sum())
        new_months[period] += float(result["dollars"]["borrow_short"][:, t].sum())
    for date, amount in zip(result["month_end"]["date"],
                            result["month_end"]["dollars"].sum(axis=1)):
        new_months[pd.Timestamp(date).to_period("M")] += float(amount)
    assert sum(old_months.values()) == pytest.approx(sum(new_months.values()), rel=1e-12)
    moved = [period for period in old_months
             if abs(old_months[period] - new_months[period]) > 1e-9]
    assert moved, "the split must move days between months"


# --------------------------------------------------------------------------------------
# The calendar is mandatory
# --------------------------------------------------------------------------------------
def test_trade_costs_and_net_monthly_require_a_calendar():
    """No one-day-per-trading-step path: ``cal`` has no default in either public call."""
    cal = pd.bdate_range("2020-01-06", periods=2)
    trades = _trade_frame([0], [1], [0], [1])
    spread = np.zeros((2, 2))
    returns = np.zeros((2, 2))
    with pytest.raises(TypeError):
        costs.trade_costs(trades, spread, returns, [0.0, 0.0], BORROW_BP, DAY_COUNT)
    with pytest.raises(TypeError):
        costs.net_monthly(
            trades, spread, returns, [0.0, 0.0], BORROW_BP, DAY_COUNT,
            selected=costs.selected_counts(1),
        )
    with pytest.raises(ValueError):
        costs.trade_costs(
            trades, spread, returns, [0.0, 0.0], BORROW_BP, DAY_COUNT, cal=cal[:1]
        )
