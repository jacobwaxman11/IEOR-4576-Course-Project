"""Tests for the shared cohort runner (``project.extension.runner``).

The runner must be the replication engine with only the pair ranking swapped, so these
tests pin it against a hand-built cohort on a synthetic panel: same formation panel, same
normalization, same ``simulate_cohort`` call, same ``portfolio_monthly`` rows.  They also
pin the parts the replication does not have: the selection contract, the simulate hook, the
"a short list cannot fill a long portfolio" rule, the cache/resume behaviour and the
overlap aggregation.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from project import data as project_data
from project.evaluation import PORTFOLIOS, overlap_average, portfolio_monthly
from project.extension import runner
from project.features import normalized_prices, select_pairs
from project.models import simulate_cohort

COHORT = (2021, 1)
END = (2021, 6)
FORMATION = pd.bdate_range("2020-01-01", "2020-12-31")
TRADING = pd.bdate_range("2021-01-01", "2021-06-30")

#: 24 pairs of near-identical twins.  The paper's pairing keeps each stock's nearest
#: neighbour, which is usually but not always its twin, so the cohort holds a few dozen
#: pairs: enough for top5 and top20, never for 101-120.
GROUPS = 24
PERMNOS = list(range(10001, 10001 + 2 * GROUPS))
ISSUERS = pd.Series({permno: permno for permno in PERMNOS}, name="permco")


def _settings(**overrides) -> dict:
    """The runner settings with the test's overrides (same values as the shipped config)."""
    base = dict(
        runner.DEFAULT_SETTINGS, exclude_same_issuer=True, waits=(0, 1),
        capitals=("committed", "employed"),
    )
    base.update(overrides)
    return base


def synthetic_panel() -> pd.DataFrame:
    """A small CRSP-like long panel: 24 twin groups, one group diverging while trading.

    Every stock has a row on every business day from the start of formation to the end of
    the trading window, so the universe filter keeps all of them; the divergence makes the
    engine open trades rather than merely finding no signal.
    """
    rng = np.random.default_rng(7)
    dates = pd.bdate_range(FORMATION[0], TRADING[-1])
    returns: dict[int, np.ndarray] = {}
    for group in range(GROUPS):
        left, right = PERMNOS[2 * group], PERMNOS[2 * group + 1]
        common = rng.normal(0.0004, 0.008, len(dates))
        returns[left] = common + rng.normal(0.0, 0.004, len(dates))
        returns[right] = common + rng.normal(0.0, 0.004, len(dates))
    start = int(dates.get_loc(pd.Timestamp("2021-02-01")))
    returns[PERMNOS[0]][start:start + 10] += 0.012
    returns[PERMNOS[1]][start:start + 10] -= 0.012
    frame = pd.DataFrame({
        "date": np.repeat(dates.to_numpy(), len(PERMNOS)),
        "permno": np.tile(np.asarray(PERMNOS), len(dates)),
        "ret": np.stack([returns[permno] for permno in PERMNOS], axis=1).ravel(),
        "prc_ok": True,
        "vol_zero": False,
        "common": True,
        "vol_pos": True,
        "terminal": False,
        "cap": 100.0,
        "exch": 1,
        "siccd": 4911,
    })
    return frame.sort_values(["date", "permno"]).reset_index(drop=True)


PANEL = synthetic_panel()


def fake_load_daily(start, end, columns=None, permnos=None) -> pd.DataFrame:
    """``project.data.load_daily`` over the synthetic panel, with the same call shapes."""
    dates = pd.to_datetime(PANEL["date"])
    frame = PANEL.loc[(dates >= pd.Timestamp(start)) & (dates <= pd.Timestamp(end))]
    if permnos is not None:
        frame = frame[frame["permno"].isin(list(permnos))]
    if columns is not None:
        frame = frame[list(columns)]
    return frame.reset_index(drop=True)


def fake_trading_calendar(start, end) -> pd.DatetimeIndex:
    """Business days, the same grid the synthetic panel uses."""
    return pd.bdate_range(pd.Timestamp(start), pd.Timestamp(end))


@pytest.fixture
def synthetic(monkeypatch):
    """Point the runner's data reads at the synthetic panel."""
    monkeypatch.setattr(runner, "load_daily", fake_load_daily)
    monkeypatch.setattr(runner, "trading_calendar", fake_trading_calendar)
    # formation_universe calls project.data's own trading_calendar, so patch it there too.
    monkeypatch.setattr(project_data, "trading_calendar", fake_trading_calendar)
    monkeypatch.setattr(runner, "issuer_map", lambda: ISSUERS)
    monkeypatch.setattr(runner, "settings", lambda: _settings())
    return PANEL


def hand_built_cohort():
    """The same cohort written out by hand with the replication's own helpers."""
    formation = PANEL.loc[(PANEL["date"] >= FORMATION[0]) & (PANEL["date"] <= FORMATION[-1])]
    prices = normalized_prices(formation.pivot(index="date", columns="permno", values="ret"))
    pairs = select_pairs(prices, ISSUERS, "rms")
    levels = prices.iloc[-1]
    trading = PANEL.loc[(PANEL["date"] >= TRADING[0]) & (PANEL["date"] <= TRADING[-1])]
    legs = sorted({int(p) for p in pd.concat([pairs["permno_1"], pairs["permno_2"]])})
    rets = trading.pivot(index="date", columns="permno", values="ret").reindex(
        index=TRADING, columns=legs)
    terminal = trading.pivot(index="date", columns="permno", values="terminal").reindex(
        index=TRADING, columns=legs).eq(True)
    return pairs, rets, terminal, levels


def paper_selection(prices, context) -> pd.DataFrame:
    """A selection that is exactly the paper's ranking."""
    return context.candidates


def test_the_cohort_is_the_replication_engine_by_hand(synthetic):
    """Pairs, trades and every portfolio month equal the hand-built replication cohort."""
    pairs, rets, terminal, levels = hand_built_cohort()
    assert len(pairs) >= 20  # enough for top5 and top20, not for 101-120
    out = runner.run_cohort(*COHORT, {"distance": paper_selection}, end=END)["distance"]

    pd.testing.assert_frame_equal(out.pairs.reset_index(drop=True),
                                  pairs.reset_index(drop=True))
    for wait in (0, 1):
        expected = simulate_cohort(pairs, rets, terminal, wait=wait, start_levels=levels,
                                   trigger_mult=2.0)
        pd.testing.assert_frame_equal(out.trades[wait], expected.trades)
        for portfolio, ranks in PORTFOLIOS.items():
            if ranks is not None and len(pairs) < max(ranks):
                continue
            for capital in ("committed", "employed"):
                want = portfolio_monthly(expected, ranks, capital, "position")
                got = out.monthly[(out.monthly["wait"] == wait)
                                  & (out.monthly["portfolio"] == portfolio)
                                  & (out.monthly["capital"] == capital)]
                assert list(got["month_end"]) == list(want.index)
                np.testing.assert_allclose(got["monthly_return"].to_numpy(),
                                           want.to_numpy(), rtol=0, atol=1e-15)


def test_the_engine_opens_trades_in_the_synthetic_panel(synthetic):
    """The fixture is not a degenerate panel: the divergence produces round trips."""
    out = runner.run_cohort(*COHORT, {"distance": paper_selection}, end=END, waits=(1,))
    trades = out["distance"].trades[1]
    assert len(trades) > 0
    assert set(trades["long_permno"]) | set(trades["short_permno"]) <= set(PERMNOS)


def test_the_simulate_hook_replaces_the_trading_rule(synthetic):
    """A custom ``simulate`` is called per wait and its result is what gets reported."""
    calls: list[tuple[int, float]] = []

    def custom(pairs, rets, terminal, *, wait, start_levels, trigger_mult):
        calls.append((wait, trigger_mult))
        return simulate_cohort(pairs, rets, terminal, wait=wait, start_levels=start_levels,
                               trigger_mult=trigger_mult)

    tight = runner.run_cohort(*COHORT, {"distance": paper_selection}, end=END, waits=(0, 1),
                              simulate=custom)["distance"]
    assert calls == [(0, 2.0), (1, 2.0)]

    def eager(pairs, rets, terminal, *, wait, start_levels, trigger_mult):
        return simulate_cohort(pairs, rets, terminal, wait=wait, start_levels=start_levels,
                               trigger_mult=0.5)

    loose = runner.run_cohort(*COHORT, {"distance": paper_selection}, end=END, waits=(1,),
                              simulate=eager)["distance"]
    assert len(loose.trades[1]) >= len(tight.trades[1])
    assert len(loose.trades[1]) > 0


def test_a_short_selection_cannot_fill_a_long_portfolio(synthetic):
    """A 12-pair list reports top5 and all, never a 12-pair "top20"."""
    def head_twelve(prices, context):
        return context.candidates.head(12)

    out = runner.run_cohort(*COHORT, {"short": head_twelve}, end=END, waits=(1,))["short"]
    assert set(out.monthly["portfolio"]) == {"top5", "all"}
    assert out.summary["portfolios"] == ["top5", "all"]
    assert out.summary["pairs"] == 12


def test_empty_selection_still_produces_the_empty_result(synthetic):
    """No pairs is a legal cohort: no trades, no monthly rows, no crash."""
    def nothing(prices, context):
        return context.candidates.iloc[0:0]

    out = runner.run_cohort(*COHORT, {"none": nothing}, end=END, waits=(1,))["none"]
    assert out.pairs.empty
    assert out.monthly.empty
    assert out.trades[1].empty
    assert out.summary["pairs"] == 0


def test_a_selection_must_return_the_pair_columns(synthetic):
    """A malformed selection fails loudly instead of silently simulating nothing."""
    def malformed(prices, context):
        return pd.DataFrame({"rank": [1], "permno_1": [1], "permno_2": [2]})

    with pytest.raises(ValueError, match="must return columns"):
        runner.run_cohort(*COHORT, {"bad": malformed}, end=END)


def test_run_period_caches_and_resumes(synthetic, tmp_path, monkeypatch):
    """The second run reads the cache: no data is loaded again, the rows are identical."""
    monkeypatch.setattr(runner, "cache_dir", lambda name: tmp_path / name)
    loads: list[tuple] = []
    original = runner.load_daily

    def counting_load(*args, **kwargs):
        loads.append((args, tuple(sorted(kwargs))))
        return original(*args, **kwargs)

    monkeypatch.setattr(runner, "load_daily", counting_load)

    def tiny(prices, context):
        return context.candidates.head(5)

    first = runner.run_period("2021-01", "2021-02", {"tiny": tiny}, end_month=(2021, 6),
                              cache_name="tiny", workers=1)
    assert set(first["method"]) == {"tiny"}
    assert set(first["cohort"]) == {"2021-01", "2021-02"}
    assert loads, "the first run must read data"
    after_first = len(loads)
    second = runner.run_period("2021-01", "2021-02", {"tiny": tiny}, end_month=(2021, 6),
                               cache_name="tiny", workers=1)
    assert len(loads) == after_first, "a cached cohort must not be reloaded"
    pd.testing.assert_frame_equal(first, second)


def test_run_period_refuses_to_mix_cache_settings(synthetic, tmp_path, monkeypatch):
    """A cache built with different engine settings is not silently reused."""
    monkeypatch.setattr(runner, "cache_dir", lambda name: tmp_path / name)
    runner.run_period("2021-01", "2021-01", {"tiny": paper_selection}, end_month=(2021, 6),
                      cache_name="tiny", workers=1)
    monkeypatch.setattr(runner, "settings", lambda: _settings(trigger_mult=3.0))
    with pytest.raises(SystemExit, match="stamped"):
        runner.run_period("2021-01", "2021-01", {"tiny": paper_selection},
                          end_month=(2021, 6), cache_name="tiny", workers=1)


def test_aggregate_is_the_overlap_average(synthetic):
    """Two cohorts overlap for five months; the aggregate averages the cohorts that trade."""
    months = pd.date_range("2020-01-31", periods=6, freq="ME")
    later = pd.date_range("2020-02-29", periods=6, freq="ME")
    rows = []
    for label, index, base in (("2020-01", months, 0.10), ("2020-02", later, 0.20)):
        for offset, month in enumerate(index):
            rows.append({"method": "m", "cohort": label, "wait": 1, "portfolio": "top5",
                         "capital": "committed", "month_end": month,
                         "monthly_return": base + offset / 100.0})
    out = runner.aggregate(pd.DataFrame(rows), end_month=(2020, 5))
    assert len(out) == 5  # cut at the sample end: no June or July
    want = overlap_average({
        months[0]: pd.Series([0.10 + k / 100 for k in range(6)], index=months),
        later[0]: pd.Series([0.20 + k / 100 for k in range(6)], index=later),
    })
    want = want[want.index <= pd.Timestamp("2020-05-31")]
    assert list(out["month_end"]) == list(want.index)
    np.testing.assert_allclose(out["monthly_return"].to_numpy(), want.to_numpy())


def test_selection_spec_round_trips_and_builds():
    """A spec survives JSON (what a shard file holds) and rebuilds the same selection."""
    spec = runner.SelectionSpec("half", f"{__name__}:_head_selection", {"count": 3})
    assert spec.to_dict()["params"] == {"count": 3}
    again = runner.SelectionSpec.from_dict(spec.to_dict())
    assert again == spec
    assert again.build()(None, None) == 3
    with pytest.raises(ValueError, match="module:attribute"):
        runner.SelectionSpec("bad", "no-colon").build()


def _head_selection(*, count: int = 1):
    """A trivial factory used to test spec rebuilding."""
    return lambda prices, context: count


def test_cohort_month_arithmetic():
    """Cohort labels, shifts and the inclusive month list."""
    assert runner.as_month("1963-07") == (1963, 7)
    assert runner.as_month(pd.Timestamp("2026-03-31")) == (2026, 3)
    assert runner.shift_month((1963, 1), -1) == (1962, 12)
    assert runner.shift_month((2026, 12), 1) == (2027, 1)
    assert runner.month_label((2026, 3)) == "2026-03"
    assert runner.cohort_months("2002-11", "2003-02") == [(2002, 11), (2002, 12), (2003, 1),
                                                          (2003, 2)]
    assert runner.month_start((2002, 2)) == pd.Timestamp("2002-02-01").date()
    assert runner.month_end((2002, 2)) == pd.Timestamp("2002-02-28").date()
