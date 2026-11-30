"""#167: the cost model reports only the portfolios the source cache reports.

The rule is the runner's (``runner._portfolio_ranks``): a ranked portfolio exists for a
cohort only when the selection kept at least as many pairs as the portfolio's largest rank
-- 5 for top5, 20 for top20, 120 for 101-120 -- and ``all`` exists whenever there is a
pair.  A 102-pair cohort therefore has no 101-120 row (before #167 it got a two-pair one,
divided by two), while a 120-pair cohort does have one.

The synthetic caches below are built by hand: four stocks with constant daily returns
0.10%, 0.00%, 0.20% and -0.10%; a 2% quoted spread (a 1% half spread a leg side); the
1990 one-way commission schedule (70 bp linearly down to 10 bp by 2002-12); 25 bp a year
Actual/360 borrow.  Each trade's payoff is the compounded long growth minus the compounded
short growth over the days from the open to the close, exactly as the engine writes it.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from project.extension import compare, costs

PERMNOS = (10001, 10002, 10003, 10004)
DRIFTS = (0.001, 0.0, 0.002, -0.001)
FULL_SPREAD = 0.02
BORROW_BP = 25.0
DAY_COUNT = 360.0

CFG = {
    "spread_sources": ["crsp_quoted"],
    "commission_one_way_bp": {
        "fixed_until": "1975-04", "fixed_bp": 70.0, "linear_to_date": "2002-12",
        "linear_to_bp": 10.0, "after_bp": 5.0,
    },
    "borrow_fee_bp_per_year": BORROW_BP,
    "borrow_fee_day_count": DAY_COUNT,
    "stress": {"spread_multipliers": [1, 2], "borrow_fee_bp_per_year": [BORROW_BP, 300.0]},
    "newey_west_lags": 1,
}


def _panels(start="1989-12-01", end="1990-06-29"):
    """Four stocks' constant daily returns and a fixed 2% quote over the window."""
    dates = pd.bdate_range(start, end)
    rets = np.tile(np.asarray(DRIFTS, dtype=float), (len(dates), 1))
    returns = pd.DataFrame(
        {
            "permno": np.repeat(PERMNOS, len(dates)),
            "date": np.tile(dates, len(PERMNOS)),
            "ret": rets.T.reshape(-1),
        }
    )
    quotes = pd.DataFrame(
        {
            "permno": np.repeat(PERMNOS, len(dates)),
            "date": np.tile(dates, len(PERMNOS)),
            "dlybid": 99.0, "dlyask": 101.0, "dlyhigh": 102.0, "dlylow": 98.0,
            "dlyprc": 100.0,
        }
    )
    return dates, rets, returns, quotes


def _trade_frame(dates, rets, cal, specs) -> pd.DataFrame:
    """The engine's trade log for ``(rank, open_day, close_day, long_col, short_col)``."""
    rows = []
    for rank, open_day, close_day, long_col, short_col in specs:
        open_date, close_date = cal[open_day], cal[close_day]
        first = int(dates.get_loc(open_date)) + 1
        last = int(dates.get_loc(close_date)) + 1
        long_growth = float(np.prod(1.0 + rets[first:last, long_col]))
        short_growth = float(np.prod(1.0 + rets[first:last, short_col]))
        rows.append(
            {
                "rank": rank, "open_date": open_date, "close_date": close_date,
                "reason": "time", "long_permno": PERMNOS[long_col],
                "short_permno": PERMNOS[short_col],
                "payoff": long_growth - short_growth,
                "open_day": open_day, "close_day": close_day,
            }
        )
    return pd.DataFrame(rows)


def _cache(directory, month, n_pairs, specs, dates, rets, last_day, portfolios):
    """A runner-style cohort cache: pairs, trades, monthly rows and its summary.json."""
    directory.mkdir(parents=True, exist_ok=True)
    cal = dates[(dates >= pd.Timestamp(f"{month}-01")) & (dates <= pd.Timestamp(last_day))]
    trades = _trade_frame(dates, rets, cal, specs)
    trades.to_parquet(directory / "w1_trades.parquet")
    trades.to_parquet(directory / "w0_trades.parquet")
    pd.DataFrame(
        {"rank": np.arange(1, n_pairs + 1), "permno_1": PERMNOS[0], "permno_2": PERMNOS[1],
         "distance": 0.1, "sigma": 0.01}
    ).to_parquet(directory / "pairs.parquet")
    months = pd.DatetimeIndex(
        sorted({d.to_period("M").to_timestamp(how="end").normalize() for d in cal})
    )
    rows = [
        {"table": "t1", "sector": "all", "wait": wait, "portfolio": portfolio,
         "capital": capital, "month_end": month_end, "ret": 0.01 + 0.001 * i}
        for wait in (0, 1)
        for portfolio in portfolios
        for capital in costs.CAPITALS
        for i, month_end in enumerate(months)
    ]
    pd.DataFrame(rows).to_parquet(directory / "monthly.parquet")
    (directory / "summary.json").write_text(json.dumps({"portfolios": list(portfolios)}))
    return cal, trades


@pytest.fixture
def patched(monkeypatch, tmp_path):
    """The panels and config every cohort_costs call reads, plus a scratch root."""
    dates, rets, returns, quotes = _panels()
    monkeypatch.setattr(costs, "read_returns", lambda *a, **k: returns)
    monkeypatch.setattr(costs, "read_quotes", lambda *a, **k: quotes)
    monkeypatch.setattr(costs, "trading_calendar", lambda a, b: pd.bdate_range(a, b))
    monkeypatch.setattr(costs, "ext_config", lambda name=None: CFG)
    monkeypatch.setattr(costs, "results_dir",
                        lambda experiment, kind: tmp_path / "results" / kind)
    return SimpleNamespace(dates=dates, rets=rets, returns=returns, tmp=tmp_path)


def _cost_arrays(patched, info):
    """The spread, returns and commission arrays ``net_monthly`` needs for ``info``."""
    frame = info["trades"][1]
    permnos = sorted(
        {int(p) for p in frame["long_permno"]} | {int(p) for p in frame["short_permno"]}
    )
    returns = costs._wide(patched.returns, info["cal"], permnos, "ret")
    spread = np.full((len(info["cal"]), len(permnos)), FULL_SPREAD)
    commission = costs.commission_one_way_bp(info["cal"], CFG["commission_one_way_bp"])
    return frame, spread, returns, commission


def test_a_102_pair_cohort_has_no_partial_101_120_rows(patched):
    """102 pairs report top5, top20 and all; ranks 101 and 102 trade but get no row.

    The base's 101-120 was a two-pair portfolio (ranks 101 and 102) with a committed
    denominator of two.  The rule needs 120 pairs for it, so it is absent -- not zero.
    """
    specs = [
        (1, 1, 20, 0, 1), (2, 1, 20, 0, 2), (3, 2, 21, 1, 2), (4, 3, 22, 0, 3),
        (5, 4, 23, 2, 3), (101, 1, 20, 0, 2), (102, 2, 25, 1, 3),
    ]
    cohort_dir = patched.tmp / "1990-01"
    _cache(cohort_dir, "1990-01", 102, specs, patched.dates, patched.rets, "1990-02-28",
           ("top5", "top20", "all"))
    info = costs.cohort_costs(cohort_dir, "1990-01", CFG)

    assert info["n_pairs"] == 102
    assert costs.reported_portfolios(102) == ("top5", "top20", "all")
    assert info["selected"] == {"top5": 5, "top20": 20, "101-120": 0, "all": 102}
    # Every output drops the portfolio the engine does not report: the S0-S3 rows, the
    # drag components, the stress grid, the unit-spread exposure and its daily series, and
    # the cohort_returns rows.
    for scenario in ("S1", "S2", "S3"):
        for capital in costs.CAPITALS:
            assert ("101-120", capital) not in info["net"][scenario]
    assert not any(key[0] == "101-120" for key in info["drags"])
    assert not any(key[0] == "101-120" for key in info["unit_spread"])
    assert not any(key[0] == "101-120" for key in info["unit_spread_series"])
    assert not any(key[2] == "101-120" for key in info["stress"])
    assert not any(row["portfolio"] == "101-120" for row in costs._cohort_rows(info))

    # The base's rows for the portfolios the engine does report: the same rank masks and
    # the same committed denominators (5, 20 and 102), so the numbers cannot move.
    ranks = info["trades"][1]["rank"].to_numpy(np.int64)
    base_masks = costs.portfolio_masks(ranks)
    branch_masks = costs.portfolio_masks(ranks, 102)
    base_selected = {"top5": 5, "top20": 20, "101-120": 2, "all": 102}
    for name in ("top5", "top20", "all"):
        assert np.array_equal(base_masks[name], branch_masks[name])
        assert base_selected[name] == info["selected"][name]
    assert not branch_masks["101-120"].any()

    frame, spread, returns, commission = _cost_arrays(patched, info)
    base_s1 = costs.net_monthly(
        frame, spread, returns, commission, BORROW_BP, DAY_COUNT, info["cal"],
        base_selected, base_masks,
        spread_scale=0.0, commission_scale=0.0, borrow_scale=0.0,
    )
    base_s3 = costs.net_monthly(
        frame, spread, returns, commission, BORROW_BP, DAY_COUNT, info["cal"],
        base_selected, base_masks,
    )
    for name in ("top5", "top20", "all"):
        for capital in costs.CAPITALS:
            key = (name, capital)
            pd.testing.assert_series_equal(
                base_s1[key], info["net"]["S1"][key], check_names=False)
            pd.testing.assert_series_equal(
                base_s3[key], info["net"]["S3"][key], check_names=False)


def test_exactly_120_pairs_do_report_101_120(patched):
    """120 pairs fill 101-120: twenty trades, a denominator of twenty, one row each.

    Ranks 101-120 all trade columns 0 (0.10% a day) against column 1 (flat), so each pays
    the same ``p`` and the committed gross is 20 p / 20 = p.  The base's denominator was
    the same 20 -- the rule only removes the cohorts that cannot fill the portfolio.
    """
    specs = [(1, 1, 19, 2, 3), (2, 2, 18, 0, 2)] + [
        (rank, 1, 19, 0, 1) for rank in range(101, 121)
    ]
    cohort_dir = patched.tmp / "1990-01"
    _, trades = _cache(cohort_dir, "1990-01", 120, specs, patched.dates, patched.rets,
                       "1990-02-28", costs.PORTFOLIOS)
    info = costs.cohort_costs(cohort_dir, "1990-01", CFG)

    assert costs.reported_portfolios(120) == costs.PORTFOLIOS
    assert info["selected"] == {"top5": 5, "top20": 20, "101-120": 20, "all": 120}
    for capital in costs.CAPITALS:
        assert ("101-120", capital) in info["net"]["S1"]
        assert ("101-120", capital) in info["unit_spread"]
        assert (*("101-120", capital), "spread") in info["drags"]
    assert any(key[2] == "101-120" for key in info["stress"])

    rows = pd.DataFrame(costs._cohort_rows(info))
    row = rows[(rows["portfolio"] == "101-120") & (rows["capital"] == "committed")].iloc[0]
    assert row["n_selected"] == 20
    assert row["n_opened"] == 20
    payoff = float(trades.loc[trades["rank"] >= 101, "payoff"].sum())
    assert row["gross_6m"] == pytest.approx(payoff / 20.0)
    # The spread drag is positive on the twenty live pairs, so S1 is above S3.
    gross = info["net"]["S1"][("101-120", "committed")]
    net = info["net"]["S3"][("101-120", "committed")]
    assert (gross - net).max() > 0.0


def test_a_summary_that_disagrees_with_the_rule_raises(patched):
    """A runner summary listing 101-120 for 102 pairs contradicts the rule: ValueError."""
    specs = [(1, 1, 20, 0, 1)]
    cohort_dir = patched.tmp / "1990-01"
    _cache(cohort_dir, "1990-01", 102, specs, patched.dates, patched.rets, "1990-02-28",
           costs.PORTFOLIOS)
    with pytest.raises(ValueError, match="1990-01"):
        costs.cohort_costs(cohort_dir, "1990-01", CFG)


def test_overlapping_cohorts_average_only_the_cohort_that_reports_101_120(patched):
    """102-pair January and 130-pair February cohorts: February alone fills 101-120.

    The January cohort's ranks 101 and 102 trade columns 2/3 and the February cohort's
    ranks 101-120 trade columns 0/1, so a surviving partial portfolio would move the
    overlap average.  The February cohort's twenty trades pay the same p, so its committed
    S1 for 101-120 is p in February; the two-cohort average must equal the February-only
    run's, and ``identity_checks`` must pass to 1e-12.
    """
    january = [
        (1, 1, 20, 0, 1), (2, 2, 21, 0, 2), (101, 1, 20, 2, 3), (102, 2, 25, 2, 3),
    ]
    february = [(1, 2, 18, 2, 3), (2, 3, 17, 0, 2)] + [
        (rank, 1, 19, 0, 1) for rank in range(101, 121)
    ]
    root_two = patched.tmp / "two"
    root_one = patched.tmp / "one"
    _cache(root_two / "1990-01", "1990-01", 102, january, patched.dates, patched.rets,
           "1990-02-28", ("top5", "top20", "all"))
    _cache(root_two / "1990-02", "1990-02", 130, february, patched.dates, patched.rets,
           "1990-02-28", costs.PORTFOLIOS)
    _cache(root_one / "1990-02", "1990-02", 130, february, patched.dates, patched.rets,
           "1990-02-28", costs.PORTFOLIOS)

    two = costs.run(root_two, "1990-01", "1990-02", "two")
    one = costs.run(root_one, "1990-02", "1990-02", "one")

    # The January cohort really does trade ranks 101 and 102, so it would have contributed
    # a two-pair 101-120 row before #167.
    january_trades = pd.read_parquet(root_two / "1990-01" / "w1_trades.parquet")
    assert {101, 102} <= set(january_trades["rank"].astype(int))
    january_partial = float(january_trades.loc[january_trades["rank"] >= 101, "payoff"].sum())
    assert abs(january_partial) > 1e-6

    for capital in costs.CAPITALS:
        key = ("S1", "101-120", capital)
        pd.testing.assert_series_equal(two["frames"][key], one["frames"][key])
        assert two["frames"][key].index.tolist() == [pd.Timestamp("1990-02-28")]

    source = pd.DataFrame(
        [
            {"wait": 1, "portfolio": portfolio, "capital": capital,
             "month_end": month_end, "monthly_return": value}
            for (scenario, portfolio, capital), series in one["frames"].items()
            if scenario == "S1" and portfolio == "101-120"
            for month_end, value in series.items()
        ]
    )
    model = pd.DataFrame(
        [
            {"scenario": "S1", "portfolio": portfolio, "capital": capital,
             "month_end": month_end, "monthly_return": value}
            for (scenario, portfolio, capital), series in two["frames"].items()
            if scenario == "S1"
            for month_end, value in series.items()
        ]
    )
    entries = [{"name": "synthetic", "identity_start": "1990-01", "identity_end": "1990-02"}]
    report = compare.identity_checks(
        entries,
        {("synthetic", "cohorts"): source},
        {("synthetic", "cohorts"): model},
        tolerance=1e-12,
    )
    assert set(report["portfolio"]) == {"101-120"}
    assert len(report) == 2
    assert report["passed"].all()
    assert (report["max_abs_diff"] <= 1e-12).all()
