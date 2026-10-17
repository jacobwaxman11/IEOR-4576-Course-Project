"""Tests for project.evaluation (worker E), using a local CohortResult stub."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
import pytest
import statsmodels.api as sm

from project.evaluation import (
    cohort_monthly,
    overlap_average,
    portfolio_daily,
    summary_stats,
    trading_stats,
)


@dataclass
class CohortStub:
    """Local stub with the CohortResult fields from INTERFACES.md."""

    pair_returns: pd.DataFrame
    opened: pd.Series
    trades: pd.DataFrame = field(default_factory=pd.DataFrame)


def _make_trades(rows: list[dict]) -> pd.DataFrame:
    cols = ["rank", "open_date", "close_date", "reason", "long_permno", "short_permno", "payoff"]
    return pd.DataFrame(rows, columns=cols)


D0, D1, D2, D3 = pd.Timestamp("2020-01-06"), pd.Timestamp("2020-01-07"), pd.Timestamp("2020-01-08"), pd.Timestamp("2020-01-09")


class TestPortfolioDaily:
    def test_hand_calc_committed_employed_literal(self):
        pr = pd.DataFrame(
            {1: [0.00, 0.05, -0.02], 2: [0.00, 0.00, 0.00]}, index=[D0, D1, D2]
        )
        opened = pd.Series({1: True, 2: False})
        trades = _make_trades(
            [{"rank": 1, "open_date": D0, "close_date": D2, "reason": "end",
              "long_permno": 10, "short_permno": 20, "payoff": 0.03}]
        )
        result = CohortStub(pair_returns=pr, opened=opened, trades=trades)

        pi_d1, pi_d2 = 0.05, 1.05 * -0.02

        committed = portfolio_daily(result, [1, 2], "committed")
        assert np.isclose(committed[D0], 0.0)
        assert np.isclose(committed[D1], pi_d1 / 2)
        assert np.isclose(committed[D2], pi_d2 / 2)

        employed = portfolio_daily(result, [1, 2], "employed")
        assert np.isclose(employed[D0], 0.0)
        assert np.isclose(employed[D1], pi_d1 / (2 / 3))
        assert np.isclose(employed[D2], pi_d2 / (2 / 3))

        openday = portfolio_daily(result, [1, 2], "employed_openday")
        assert np.isnan(openday[D0])
        assert np.isclose(openday[D1], pi_d1)
        assert np.isclose(openday[D2], pi_d2)

        literal = portfolio_daily(result, [1, 2], "employed_literal")
        assert np.isclose(literal[D0], 0.0)
        assert np.isclose(literal[D1], pi_d1)
        assert np.isclose(literal[D2], pi_d2)

        acct = portfolio_daily(result, [1, 2], "committed_account")
        assert np.isclose(acct[D2], pi_d2 / (1.05 + 1.00))
        acct_emp = portfolio_daily(result, [1, 2], "employed_account")
        assert np.isclose(acct_emp[D2], pi_d2 / 1.05)

    def test_employed_excludes_never_opened_pairs(self):
        pr = pd.DataFrame({1: [0.0, 0.01], 2: [0.0, 0.0]}, index=[D0, D1])
        opened = pd.Series({1: True, 2: False})
        trades = _make_trades(
            [{"rank": 1, "open_date": D0, "close_date": D1, "reason": "converged",
              "long_permno": 10, "short_permno": 20, "payoff": 0.01}]
        )
        result = CohortStub(pair_returns=pr, opened=opened, trades=trades)
        committed = portfolio_daily(result, [1, 2], "committed")
        employed = portfolio_daily(result, [1, 2], "employed")
        literal = portfolio_daily(result, [1, 2], "employed_literal")
        assert np.isclose(committed[D1], 0.01 / 2.0)
        assert np.isclose(employed[D0], 0.0)
        assert np.isclose(employed[D1], 0.01 / 0.5)
        openday = portfolio_daily(result, [1, 2], "employed_openday")
        assert np.isnan(openday[D0])
        assert np.isclose(openday[D1], 0.01)
        assert np.isclose(literal[D0], 0.0)
        assert np.isclose(literal[D1], 0.01)

    def test_no_pair_ever_opens(self):
        pr = pd.DataFrame({1: [0.0, 0.0], 2: [0.0, 0.0]}, index=[D0, D1])
        opened = pd.Series({1: False, 2: False})
        result = CohortStub(pair_returns=pr, opened=opened)
        committed = portfolio_daily(result, [1, 2], "committed")
        employed = portfolio_daily(result, [1, 2], "employed")
        literal = portfolio_daily(result, [1, 2], "employed_literal")
        assert np.allclose(committed, 0.0)
        assert employed.isna().all()
        assert literal.isna().all()

    def test_rank_subset(self):
        pr = pd.DataFrame({1: [0.02, 0.0], 2: [0.10, 0.01]}, index=[D0, D1])
        opened = pd.Series({1: True, 2: True})
        result = CohortStub(pair_returns=pr, opened=opened)
        only1 = portfolio_daily(result, [1], "committed")
        assert np.isclose(only1[D0], 0.02)
        assert np.isclose(only1[D1], 0.0)
        both = portfolio_daily(result, range(1, 6), "committed")
        assert np.isclose(both[D1], (1.02 * 0.0 + 1.10 * 0.01) / 2)

    def test_invalid_capital(self):
        result = CohortStub(pair_returns=pd.DataFrame({"1": [0.0]}), opened=pd.Series([True]))
        with pytest.raises(ValueError):
            portfolio_daily(result, [1], "capitalx")


    def test_negative_account_does_not_flip_the_sign(self):
        pr = pd.DataFrame({1: [-2.0, 0.10]}, index=[D0, D1])
        result = CohortStub(pair_returns=pr, opened=pd.Series({1: True}))
        committed = portfolio_daily(result, [1], "committed")
        assert np.isclose(committed[D1], -0.10)
        assert np.isclose(portfolio_daily(result, [1], "committed_account")[D1], 0.10)


class TestCohortMonthly:
    def test_compounds_within_month(self):
        daily = pd.Series(
            [0.01, 0.01, -0.05],
            index=[pd.Timestamp("2020-01-30"), pd.Timestamp("2020-01-31"), pd.Timestamp("2020-02-03")],
        )
        monthly = cohort_monthly(daily)
        assert list(monthly.index) == [pd.Timestamp("2020-01-31"), pd.Timestamp("2020-02-29")]
        assert np.isclose(monthly.iloc[0], 1.01 * 1.01 - 1)
        assert np.isclose(monthly.iloc[1], -0.05)


class TestOverlapAverage:
    def test_staggered_cohorts(self):
        months = pd.date_range("2000-01-31", periods=11, freq="ME")
        cohort_months = {}
        for k in range(6):
            cohort_months[months[k]] = pd.Series(k, index=months[k : k + 6], dtype=float)
        strat = overlap_average(cohort_months)
        assert np.isclose(strat[months[0]], 0.0)
        assert np.isclose(strat[months[5]], 2.5)
        assert np.isclose(strat[months[6]], 3.0)
        assert np.isclose(strat[months[10]], 5.0)

    def test_nan_cohort_months_skipped(self):
        months = pd.date_range("2000-01-31", periods=6, freq="ME")
        c0 = pd.Series([0.0, 0.1], index=months[:2])
        c1 = pd.Series([np.nan, 0.3], index=months[1:3])
        strat = overlap_average({months[0]: c0, months[1]: c1})
        assert np.isclose(strat[months[0]], 0.0)
        assert np.isclose(strat[months[1]], 0.1)
        assert np.isclose(strat[months[2]], 0.3)


class TestSummaryStats:
    def test_nw_se_matches_statsmodels(self):
        rng = np.random.default_rng(42)
        x = pd.Series(rng.normal(0.01, 0.02, 500))
        stats = summary_stats(x, nw_lags=6)
        res = sm.OLS(x.to_numpy(), np.ones(500)).fit(
            cov_type="HAC", cov_kwds={"maxlags": 6, "use_correction": True}
        )
        assert np.isclose(stats["nw_se"], res.bse[0])
        assert np.isclose(stats["t_stat"], x.mean() / res.bse[0])
        assert np.isclose(stats["mean"], x.mean())

    def test_zero_lags_convention(self):
        rng = np.random.default_rng(1)
        x = pd.Series(rng.normal(0.0, 0.03, 200))
        stats = summary_stats(x, nw_lags=0)
        assert np.isclose(stats["nw_se"], x.std(ddof=1) / np.sqrt(len(x)))

    def test_moments_hand_calc(self):
        x = pd.Series([1.0, 2.0, 3.0])
        stats = summary_stats(x, nw_lags=0)
        assert np.isclose(stats["mean"], 2.0)
        assert np.isclose(stats["skew"], 0.0)
        assert np.isclose(stats["kurtosis"], 1.5)
        assert np.isclose(stats["median"], 2.0)
        assert np.isclose(stats["min"], 1.0)
        assert np.isclose(stats["max"], 3.0)
        assert np.isclose(stats["share_negative"], 0.0)

    def test_share_negative(self):
        x = pd.Series([0.01, -0.02, 0.03, -0.01])
        assert np.isclose(summary_stats(x)["share_negative"], 0.5)


def _cohort_a() -> CohortStub:
    return CohortStub(
        pair_returns=pd.DataFrame({1: [0.0, 0.0, 0.0], 2: [0.0, 0.0, 0.0]}, index=[D0, D1, D2]),
        opened=pd.Series({1: True, 2: False}),
        trades=_make_trades(
            [{"rank": 1, "open_date": D0, "close_date": D1, "reason": "converged",
              "long_permno": 10, "short_permno": 20, "payoff": 0.01}]
        ),
    )


def _cohort_b() -> CohortStub:
    return CohortStub(
        pair_returns=pd.DataFrame(
            {1: [0.0, 0.0, 0.0, 0.0], 2: [0.0, 0.0, 0.0, 0.0], 3: [0.0, 0.0, 0.0, 0.0]},
            index=[D0, D1, D2, D3],
        ),
        opened=pd.Series({1: True, 2: False, 3: True}),
        trades=_make_trades(
            [
                {"rank": 1, "open_date": D1, "close_date": D3, "reason": "converged",
                 "long_permno": 30, "short_permno": 40, "payoff": 0.02},
                {"rank": 1, "open_date": D2, "close_date": D3, "reason": "end",
                 "long_permno": 40, "short_permno": 30, "payoff": -0.01},
                {"rank": 3, "open_date": D0, "close_date": D1, "reason": "converged",
                 "long_permno": 50, "short_permno": 60, "payoff": 0.03},
            ]
        ),
    )


class TestTradingStats:
    def test_top2_portfolio_hand_calc(self):
        payloads = {
            "a": {"result": _cohort_a(), "sigma": pd.Series({1: 0.02, 2: 0.05})},
            "b": {"result": _cohort_b(), "sigma": pd.Series({1: 0.03, 2: 0.01, 3: 0.10})},
        }
        stats = trading_stats(payloads, [1, 2])
        assert np.isclose(stats["avg_price_deviation_trigger"], 0.055)
        assert np.isclose(stats["avg_pairs_traded_per_period"], 1.0)
        assert np.isclose(stats["avg_round_trips_per_pair"], 1.5)
        assert np.isclose(stats["std_round_trips_per_pair"], np.std([1.0, 2.0], ddof=1))
        assert np.isclose(stats["avg_time_open_months"], (1 / 21 + 3 / 21) / 2)
        assert np.isclose(stats["std_time_open_months"], np.std([1 / 21, 3 / 21], ddof=1))

    def test_all_ranks_uses_every_rank(self):
        payloads = {
            "a": {"result": _cohort_a(), "sigma": pd.Series({1: 0.02, 2: 0.05})},
            "b": {"result": _cohort_b(), "sigma": pd.Series({1: 0.03, 2: 0.01, 3: 0.10})},
        }
        stats = trading_stats(payloads, None)
        assert np.isclose(stats["avg_price_deviation_trigger"], (0.07 + (0.06 + 0.02 + 0.20) / 3) / 2)
        assert np.isclose(stats["avg_pairs_traded_per_period"], 1.5)

    def test_empty_results(self):
        stats = trading_stats({}, [1, 2])
        assert stats.isna().all()

    def test_index_only_pair_returns(self):
        class _LightPR:
            def __init__(self, index, columns):
                self.index = index
                self.columns = columns

        a = _cohort_a()
        a.pair_returns = _LightPR(a.pair_returns.index, a.pair_returns.columns)
        payloads = {"a": {"result": a, "sigma": pd.Series({1: 0.02, 2: 0.05})}}
        stats = trading_stats(payloads, [1])
        assert np.isclose(stats["avg_time_open_months"], 1 / 21)
        assert np.isclose(stats["avg_price_deviation_trigger"], 0.04)
        stats_all = trading_stats(payloads, None)
        assert np.isclose(stats_all["avg_price_deviation_trigger"], 0.07)
        assert np.isclose(stats_all["avg_time_open_months"], 1 / 21)


from project.evaluation import COMPOSITION_ROWS, composition_stats, size_deciles


class TestSizeDeciles:
    def test_twenty_stock_nyse_example(self):
        nyse = pd.Series(range(1, 21), dtype=float)
        caps = pd.Series(
            [20.0, 19.0, 18.0, 17.0, 16.0, 15.0, 14.0, 13.0, 12.0, 11.0,
             10.0, 9.0, 8.0, 7.0, 6.0, 5.0, 4.0, 3.0, 2.0, 1.0, np.nan, 25.0, 0.5],
            index=list(range(20)) + ["nan_cap", "above", "below"],
        )
        dec = size_deciles(caps, nyse)
        expected = [1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 8, 8, 9, 9, 10, 10]
        assert list(dec.iloc[:20]) == expected
        assert np.isnan(dec["nan_cap"])
        assert dec["above"] == 1
        assert dec["below"] == 10

    def test_boundary_cap_joins_larger_decile(self):
        nyse = pd.Series([1.0] * 10 + [2.0] * 10)
        caps = pd.Series([3.0, 2.0, 1.5, 1.0], index=["a", "b", "c", "d"])
        dec = size_deciles(caps, nyse)
        assert dec["a"] == 1
        assert dec["b"] == 1
        assert dec["c"] == 5
        assert dec["d"] == 6

    def test_empty_nyse_gives_nan(self):
        caps = pd.Series([1.0, 2.0])
        dec = size_deciles(caps, pd.Series([], dtype=float))
        assert dec.isna().all()


def _pairs(rows: list[tuple[int, int, int]]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=["rank", "permno_1", "permno_2"])


_NYSE = pd.Series([10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0, 100.0])
_ALLPANEL = pd.Series([8.0, 10.0, 15.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0, 100.0])
_SICCD = pd.Series({1: 4911, 2: 4920, 3: 4512, 4: 6022, 5: 1000, 6: 0, 8: 6022})


def _info_cohort1() -> dict:
    return {
        "pairs": _pairs([(1, 1, 2), (2, 3, 4), (3, 5, 6)]),
        "caps": pd.Series({1: 100.0, 2: 90.0, 3: 80.0, 4: 20.0, 5: 10.0, 6: 5.0}),
        "nyse_caps": _NYSE,
        "all_caps": _ALLPANEL,
        "siccd": _SICCD,
    }


def _info_cohort2() -> dict:
    return {
        "pairs": _pairs([(1, 1, 3), (2, 5, 6), (3, 7, 8)]),
        "caps": pd.Series({1: 100.0, 3: 80.0, 5: 10.0, 6: 5.0, 7: np.nan, 8: 50.0}),
        "nyse_caps": _NYSE,
        "all_caps": _ALLPANEL,
        "siccd": _SICCD,
    }


class TestCompositionStats:
    def test_cohort1_top2_hand_calc(self):
        stats = composition_stats(_info_cohort1(), [1, 2])
        assert np.isclose(stats["avg_size_decile"], 3.75)
        assert np.isclose(stats["weight_top3_deciles"], 0.75)
        assert np.isclose(stats["weight_top5_deciles"], 0.75)
        assert np.isclose(stats["avg_size_decile_allpanel"], 3.0)
        assert np.isclose(stats["weight_top3_deciles_allpanel"], 0.75)
        assert np.isclose(stats["weight_top5_deciles_allpanel"], 0.75)
        assert np.isclose(stats["share_mixed_decile_pairs"], 1.0)
        assert np.isclose(stats["avg_decile_diff_mixed_pairs"], 3.5)
        assert np.isclose(stats["avg_decile_diff_all_pairs"], 3.5)
        assert np.isclose(stats["weight_utilities"], 0.5)
        assert np.isclose(stats["weight_transportation"], 0.25)
        assert np.isclose(stats["weight_financials"], 0.25)
        assert np.isclose(stats["weight_industrials"], 0.0)
        assert np.isclose(stats["share_mixed_sector_pairs"], 0.5)
        assert list(stats.index) == COMPOSITION_ROWS

    def test_cohort2_all_pairs_with_missing_cap(self):
        stats = composition_stats(_info_cohort2(), None)
        assert np.isclose(stats["avg_size_decile"], 6.0)
        assert np.isclose(stats["weight_top3_deciles"], 0.4)
        assert np.isclose(stats["weight_top5_deciles"], 0.4)
        assert np.isclose(stats["avg_size_decile_allpanel"], 5.6)
        assert np.isclose(stats["weight_top3_deciles_allpanel"], 0.4)
        assert np.isclose(stats["weight_top5_deciles_allpanel"], 0.6)
        assert np.isclose(stats["share_mixed_decile_pairs"], 0.5)
        assert np.isclose(stats["avg_decile_diff_mixed_pairs"], 2.0)
        assert np.isclose(stats["avg_decile_diff_all_pairs"], 1.0)
        assert np.isclose(stats["weight_utilities"], 1 / 6)
        assert np.isclose(stats["weight_transportation"], 1 / 6)
        assert np.isclose(stats["weight_financials"], 1 / 6)
        assert np.isclose(stats["weight_industrials"], 0.5)
        assert np.isclose(stats["share_mixed_sector_pairs"], 2 / 3)

    def test_rank_subset(self):
        stats = composition_stats(_info_cohort2(), [1])
        assert np.isclose(stats["avg_size_decile"], 2.0)
        assert np.isclose(stats["weight_top3_deciles"], 1.0)
        assert np.isclose(stats["share_mixed_decile_pairs"], 1.0)
        assert np.isclose(stats["avg_decile_diff_mixed_pairs"], 2.0)
        assert np.isclose(stats["avg_decile_diff_all_pairs"], 2.0)
        assert np.isclose(stats["weight_utilities"], 0.5)
        assert np.isclose(stats["weight_transportation"], 0.5)
        assert np.isclose(stats["weight_financials"], 0.0)
        assert np.isclose(stats["share_mixed_sector_pairs"], 1.0)

    def test_empty_portfolio_gives_nan(self):
        info = _info_cohort1()
        info["pairs"] = _pairs([])
        stats = composition_stats(info, None)
        assert stats.isna().all()

    def test_no_mixed_pairs_zero_diff(self):
        info = _info_cohort1()
        info["pairs"] = _pairs([(1, 5, 6)])
        stats = composition_stats(info, None)
        assert np.isclose(stats["share_mixed_decile_pairs"], 0.0)
        assert np.isclose(stats["avg_decile_diff_mixed_pairs"], 0.0)
        assert np.isclose(stats["avg_decile_diff_all_pairs"], 0.0)


class TestDriverStage2:
    """Integration test for the stage-2 driver helpers on a synthetic cache.

    Loads scripts/03_replicate.py as a module and points ROOT at tmp_path, so
    no real panel or cohort cache is touched.
    """

    @staticmethod
    def _driver():
        import importlib.util
        import sys
        from pathlib import Path

        path = Path(__file__).resolve().parents[1] / "scripts" / "03_replicate.py"
        spec = importlib.util.spec_from_file_location("replicate_driver", path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["replicate_driver"] = mod
        spec.loader.exec_module(mod)
        return mod

    def test_universe_summary_and_composition_from_cache(self, tmp_path, monkeypatch):
        driver = self._driver()
        monkeypatch.setattr(driver, "ROOT", tmp_path)

        panel = pd.DataFrame(
            {
                "permno": [1, 2, 3, 4, 5, 6] + list(range(101, 111)),
                "cap": [100.0, 90.0, 80.0, 20.0, 10.0, 5.0]
                + [10.0 * i for i in range(1, 11)],
                "exch": ["A"] * 6 + ["N"] * 10,
                "common": [True] * 16,
                "siccd": [4911, 4920, 4512, 6022, 1000, 0] + [4000] * 10,
            }
        )
        monkeypatch.setattr(
            driver, "load_daily", lambda start, end, columns=None: panel[list(columns)]
        )
        monkeypatch.setattr(
            driver, "trading_calendar", lambda start, end: pd.DatetimeIndex(["2019-12-31"])
        )
        monkeypatch.setattr(driver, "earliest_known_sic", lambda: pd.Series(dtype=float))
        monkeypatch.setattr(driver, "header_sic", lambda: pd.Series(dtype=float))

        for (y, m), rows, opened in [
            ((2020, 1), [(1, 1, 2), (2, 3, 4)], [True, True]),
            ((2020, 2), [(1, 1, 3), (2, 5, 6)], [True, False]),
        ]:
            d = driver.cohort_dir("testu") / f"{y:04d}-{m:02d}"
            d.mkdir(parents=True)
            _pairs(rows).to_parquet(d / "pairs.parquet")
            pd.DataFrame({"opened": opened}).to_parquet(d / "w1_opened.parquet")

        uni = driver.universe_summary([(2020, 1), (2020, 2)], "testu", (0, 1))
        assert np.isclose(uni["mean_stocks_per_cohort"], 4.0)
        assert np.isclose(uni["mean_pairs_per_cohort"], 2.0)
        assert np.isclose(uni["mean_pairs_opened_wait1"], 1.5)

        comp = driver.composition_averages([(2020, 1), (2020, 2)], "testu")
        top5 = comp["top5"]
        pd.testing.assert_series_equal(comp["top20"], top5)
        assert np.isclose(top5["avg_size_decile"], 4.875)
        assert np.isclose(top5["weight_top3_deciles"], 0.625)
        assert np.isclose(top5["weight_top5_deciles"], 0.625)
        assert np.isclose(top5["share_mixed_decile_pairs"], 0.75)
        assert np.isclose(top5["avg_decile_diff_mixed_pairs"], (3.5 + 2.0) / 2)
        assert np.isclose(top5["avg_decile_diff_all_pairs"], (3.5 + 1.0) / 2)
        assert np.isclose(top5["weight_utilities"], 0.375)
        assert np.isclose(top5["weight_transportation"], 0.25)
        assert np.isclose(top5["weight_financials"], 0.125)
        assert np.isclose(top5["weight_industrials"], 0.25)
        assert np.isclose(top5["share_mixed_sector_pairs"], 0.5)
