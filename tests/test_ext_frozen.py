"""E1's bookkeeping: the six-cohort average, the period split and the end of the sample.

The extension's arithmetic is the replication's own (it calls the driver), so these tests
cover the parts that are E1's alone: which cohorts feed which month, how the 1963-2002
and 2003-2026 series are split, and where the sample end censors a cohort. No market data
is read: every series here is synthetic.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from project.extension import frozen

END = (2026, 3)


def test_the_stamp_gives_the_driver_options_and_refuses_keys_it_cannot_place():
    stamp = {"normalization": "continued", "format": 7, "monthly_aggregation": "books",
             "exclude_same_issuer": True, "max_stale_share": 0.95, "telephone_sic": "4811",
             "trigger_sigma": "rms", "short_weights": "position"}
    options = frozen.options_from_stamp(stamp)
    assert options["continued"] is True
    assert options["exclude_same_issuer"] is True
    assert options["trigger_mult"] == 2.0
    assert options["delist_last_px"] == "off"
    with pytest.raises(SystemExit):
        frozen.options_from_stamp({**stamp, "a_flag_from_the_future": 1})


def test_the_driver_namespace_maps_every_stamped_option():
    options = frozen.options_from_stamp(
        {"exclude_same_issuer": True, "max_stale_share": 0.95, "telephone_sic": "4811",
         "trigger_sigma": "rms", "short_weights": "position"})
    namespace = frozen._driver_namespace(options)
    assert namespace.same_issuer == "exclude"
    assert namespace.max_stale_share == 0.95
    assert namespace.trigger_mult == 2.0
    assert namespace.share_classes == "common"
    assert namespace.capital_base == "book"


def test_every_month_of_the_extension_window_averages_six_cohorts():
    """2003-01..2026-03 must average six cohorts, the 2002 ones rebuilt untruncated.

    The replication's 2002-08..2002-12 cohorts stop at 2002-12, so reusing them would
    leave 2003-01..2003-05 averaging one to five cohorts.
    """
    labels = frozen.cohorts()
    assert labels[0] == (2002, 8)
    assert labels[-1] == END
    cover = frozen.coverage(labels, frozen.sample_end())
    lo, hi = frozen.month_bounds(*frozen.sample_windows()["extension"])
    part = cover[(cover["month_end"] >= lo) & (cover["month_end"] <= hi)]
    assert len(part) == 279
    assert (part["n_cohorts"] == 6).all()


def test_the_rebuilt_2002_cohorts_reach_into_2003():
    """The five cohorts the replication cut at 2002-12 trade through 2003-05."""
    for month in (8, 9, 10, 11, 12):
        months = frozen.window_months((2002, month), END)
        assert len(months) == 6
        assert months[-1] > pd.Timestamp("2002-12-31")
    assert frozen.window_months((2002, 12), END)[-1] == pd.Timestamp("2003-05-31")


def test_the_sample_end_censors_the_last_cohorts_but_not_the_last_month():
    """2026-03 still averages six cohorts; only the cohorts after 2025-10 are cut."""
    labels = frozen.cohorts()
    cover = frozen.coverage(labels, END)
    last = cover.iloc[-1]
    assert last["month_end"] == pd.Timestamp("2026-03-31")
    assert last["n_cohorts"] == 6
    assert last["n_complete"] == 1
    complete = [len(frozen.window_months(cohort, END)) == 6 for cohort in labels[-6:]]
    assert complete == [True, False, False, False, False, False]
    assert frozen.window_months(END, END) == [pd.Timestamp("2026-03-31")]


def test_the_report_periods_tile_the_sample_and_split_at_the_splice():
    """The two samples and the four report periods must cover 753 months exactly once."""
    periods = frozen.periods()
    assert [p[0] for p in periods[:2]] == ["1963-07..2002-12", "2003-01..2026-03"]
    sources = {p[0]: frozen.period_source(p[1], p[2]) for p in periods}
    assert sources["1963-07..2002-12"] == "replication"
    assert sources["2003-01..2026-03"] == "e1"
    assert sources["1963-07..1988-12"] == "replication"
    assert sources["1989-01..2002-12"] == "replication"
    assert sources["2003-01..2009-12"] == "e1"
    assert sources["2010-01..2026-03"] == "e1"
    months = 0
    for _label, start, end in periods[2:]:
        lo, hi = frozen.month_bounds(start, end)
        months += len(pd.date_range(lo, hi, freq="ME"))
    assert months == 474 + 279
    with pytest.raises(SystemExit):
        frozen.period_source("2002-06", "2003-06")


def test_period_slice_keeps_only_the_months_inside_the_window():
    index = pd.date_range("1963-07-31", "2026-03-31", freq="ME")
    series = pd.Series(np.arange(len(index), dtype=float), index=index)
    part = frozen.period_slice(series, "1989-01", "2002-12")
    assert len(part) == 168
    assert part.index[0] == pd.Timestamp("1989-01-31")
    assert part.index[-1] == pd.Timestamp("2002-12-31")
    assert len(frozen.period_slice(series, "2003-01", "2026-03")) == 279


def test_the_spliced_series_is_contiguous_and_a_gap_is_refused():
    shipped = pd.Series(0.01, index=pd.date_range("2002-10-31", periods=3, freq="ME"))
    e1 = pd.Series(0.02, index=pd.date_range("2003-01-31", periods=3, freq="ME"))
    spliced = frozen.combined((shipped, e1))
    assert len(spliced) == 6
    assert spliced.index[2] == pd.Timestamp("2002-12-31")
    assert spliced.index[3] == pd.Timestamp("2003-01-31")
    gap = pd.Series(0.02, index=pd.date_range("2003-02-28", periods=3, freq="ME"))
    with pytest.raises(SystemExit):
        frozen.combined((shipped, gap))


def test_monthly_returns_use_the_shared_schema_over_the_extension_window():
    drv = frozen.driver()
    index = pd.date_range("2002-01-31", "2026-12-31", freq="ME")
    values = np.arange(len(index), dtype=float) / 1000.0
    strategy = {wait: {name: {capital: pd.Series(values, index=index)
                              for capital in frozen.CAPITALS}
                       for name in drv.PORTFOLIOS}
                for wait in (0, 1)}
    frame = frozen.monthly_returns(strategy, (0, 1))
    assert list(frame.columns) == ["wait", "portfolio", "capital", "month_end",
                                   "monthly_return"]
    assert frame["month_end"].min() == pd.Timestamp("2003-01-31")
    assert frame["month_end"].max() == pd.Timestamp("2026-03-31")
    assert len(frame) == 279 * len(drv.PORTFOLIOS) * len(frozen.CAPITALS) * 2
    assert not frame.duplicated(["wait", "portfolio", "capital", "month_end"]).any()


def test_table1_rows_are_summary_stats_plus_sharpe_and_the_month_count():
    from project.evaluation import summary_stats

    series = pd.Series([0.01, -0.02, 0.03, 0.00, 0.015, -0.005],
                       index=pd.date_range("2000-01-31", periods=6, freq="ME"))
    rows = frozen.table1_stats(series)
    assert list(rows.index) == list(frozen.TABLE1_METRICS)
    stats = summary_stats(series)
    for key in ("mean", "t_stat", "std", "skew", "kurtosis", "share_negative", "min",
                "max"):
        assert rows[key] == pytest.approx(float(stats[key]))
    assert rows["sharpe"] == pytest.approx(float(stats["mean"]) / float(stats["std"]))
    assert rows["n_months"] == 6
