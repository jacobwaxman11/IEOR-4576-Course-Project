"""Tests for the E3 ML pair ranking (``project.extension.ml`` and ``ml_features``).

Two claims matter most and are pinned here directly:

* every feature is a function of the formation window only, so perturbing the six trading
  months leaves the feature table bit-identical (``test_features_ignore_the_trading_window``);
* a model ranking a cohort trains only on labels that were public before that cohort's
  formation end, both in the walk-forward schedule and in the cross-validation purge
  (``test_the_walk_forward_trains_only_on_public_labels``,
  ``test_cross_validation_purges_the_label_window``).

The rest pins the pieces the proof in the PR relies on: the labels are the runner's own
trades, the logit's target is ``converged``, replacing scores by the negative distance
reproduces the paper's top-20 exactly, and the reported statistics (rank IC, stationary
bootstrap, Deflated Sharpe, turnover) are the formulas they claim to be.

The synthetic cohort mirrors ``tests/test_ext_runner.py``: near-identical twin stocks with
one group diverging during the trading window, so the engine opens trades.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from project.extension import ml, ml_features, runner
from project.features import normalized_prices, select_pairs

COHORT = (2021, 1)
FORMATION = pd.bdate_range("2020-01-01", "2020-12-31")
TRADING = pd.bdate_range("2021-01-01", "2021-06-30")
GROUPS = 20
PERMNOS = list(range(10001, 10001 + 2 * GROUPS))
ISSUERS = pd.Series({permno: permno for permno in PERMNOS}, name="permco")
SIC = 4911  # electric services: one industry for every synthetic stock


# --------------------------------------------------------------------------------------
# The synthetic cohort
# --------------------------------------------------------------------------------------
def synthetic_panel(*, perturb_trading: bool = False) -> pd.DataFrame:
    """Twelve twin groups; with ``perturb_trading`` the trading window (and its label rows)
    moves, while every formation row stays identical."""
    rng = np.random.default_rng(11)
    dates = pd.bdate_range(FORMATION[0], TRADING[-1])
    returns: dict[int, np.ndarray] = {}
    for group in range(GROUPS):
        left, right = PERMNOS[2 * group], PERMNOS[2 * group + 1]
        common = rng.normal(0.0003, 0.008, len(dates))
        returns[left] = common + rng.normal(0.0, 0.004, len(dates))
        returns[right] = common + rng.normal(0.0, 0.004, len(dates))
    start = int(dates.get_loc(pd.Timestamp("2021-02-01")))
    returns[PERMNOS[0]][start:start + 10] += 0.012
    returns[PERMNOS[1]][start:start + 10] -= 0.012
    frame = pd.DataFrame({
        "date": np.repeat(dates.to_numpy(), len(PERMNOS)),
        "permno": np.tile(np.asarray(PERMNOS), len(dates)),
        "ret": np.stack([returns[permno] for permno in PERMNOS], axis=1).ravel(),
        "common": True,
        "terminal": False,
        "cap": 100.0,
        "exch": "N",
        "siccd": SIC,
    })
    frame = frame.sort_values(["date", "permno"]).reset_index(drop=True)
    if perturb_trading:
        trading = frame["date"] > FORMATION[-1]
        # Different returns *and* different label-day rows: a feature that peeked at either
        # would change.
        frame.loc[trading, "ret"] = frame.loc[trading, "ret"] * 3.0 + 0.01
        frame.loc[trading, "cap"] = 250.0
        frame.loc[trading, "siccd"] = 6021
        frame.loc[trading, "exch"] = "A"
    return frame


def cohort_inputs(panel: pd.DataFrame):
    """The formation inputs of the cohort, built the way the runner builds them."""
    formation = panel.loc[(panel["date"] >= FORMATION[0]) & (panel["date"] <= FORMATION[-1])]
    formation_returns = formation.pivot(index="date", columns="permno", values="ret")
    prices = normalized_prices(formation_returns)
    label_day = formation.loc[formation["date"] == FORMATION[-1]].set_index("permno")
    label_day = label_day.loc[:, ["cap", "exch", "common", "siccd"]]
    candidates = select_pairs(prices, ISSUERS, "rms")
    return prices, formation_returns, label_day, candidates


def synthetic_amihud() -> pd.DataFrame:
    """Monthly Amihud sums for the formation months, two days each with known ratios."""
    months = ml_features.formation_months(COHORT)
    rows = []
    for permno in PERMNOS:
        for month in months:
            rows.append({"permno": permno, "month": month,
                         "illiq_sum": 2.0e-4 * (permno % 10 + 1), "days": 2})
    return pd.DataFrame(rows)


def synthetic_market() -> pd.DataFrame:
    """A daily market factor over the formation window, and one month beyond it."""
    rng = np.random.default_rng(3)
    index = pd.bdate_range(FORMATION[0], "2021-01-29")
    return pd.DataFrame({"Mkt-RF": rng.normal(0.0004, 0.01, len(index)),
                         "SMB": 0.0, "HML": 0.0, "RF": 0.0001}, index=index)


def synthetic_factors() -> pd.DataFrame:
    """Monthly factors from 2019-01 to 2021-03, so the 12-month window is well defined."""
    index = pd.date_range("2019-01-31", "2021-03-31", freq="ME")
    rng = np.random.default_rng(5)
    return pd.DataFrame({"market": rng.normal(0.006, 0.04, len(index)),
                         "smb": 0.0, "hml": 0.0, "rf": 0.002,
                         "momentum": 0.0, "reversal": 0.0}, index=index)


def context(prices, formation_returns, label_day, candidates) -> runner.SelectionContext:
    """A ``SelectionContext`` for the synthetic cohort."""
    return runner.SelectionContext(
        year=COHORT[0], month=COHORT[1], end=COHORT, label_day=label_day,
        formation_returns=formation_returns, prices=prices, candidates=candidates,
        issuers=ISSUERS, sigma="rms")


def features_of(panel: pd.DataFrame, **overrides) -> pd.DataFrame:
    """The feature table of the synthetic cohort."""
    prices, formation_returns, label_day, candidates = cohort_inputs(panel)
    kwargs = {"amihud": synthetic_amihud(), "market": synthetic_market(),
              "factors": synthetic_factors()}
    kwargs.update(overrides)
    return ml_features.candidate_features(
        prices, context(prices, formation_returns, label_day, candidates), candidates,
        **kwargs)


# --------------------------------------------------------------------------------------
# The formation-window guarantee
# --------------------------------------------------------------------------------------
def test_features_ignore_the_trading_window():
    """The six trading months cannot enter any feature: the table is bit-identical."""
    base = synthetic_panel()
    perturbed = synthetic_panel(perturb_trading=True)
    assert base["ret"].sum() != perturbed["ret"].sum()  # the perturbation is real
    pd.testing.assert_frame_equal(features_of(base), features_of(perturbed), check_exact=True)


def test_feature_table_has_the_documented_columns():
    """One row per candidate, the key columns and exactly the documented features."""
    table = features_of(synthetic_panel())
    assert list(table.columns) == ["rank", "permno_1", "permno_2", "sigma",
                                   *ml_features.FEATURE_COLUMNS]
    assert len(table) == len(cohort_inputs(synthetic_panel())[3])
    assert table["rank"].tolist() == list(range(1, len(table) + 1))
    numeric = table.loc[:, list(ml_features.FEATURE_COLUMNS)].to_numpy(dtype=float)
    assert numeric.shape == (len(table), len(ml_features.FEATURE_COLUMNS))


def test_feature_values_are_in_range():
    """The flags and correlations stay in their natural ranges."""
    table = features_of(synthetic_panel())
    assert table["same_industry"].isin([0.0, 1.0]).all()
    assert table["same_industry"].eq(1.0).all()  # every synthetic stock shares the SIC code
    assert table["corr"].between(-1.0, 1.0).all()
    assert table["eg_pvalue"].between(0.0, 1.0).all()
    assert table["zero_crossings"].ge(0).all()
    assert table["size_decile_gap"].between(0.0, 9.0).all()
    assert table["spread_sigma"].gt(0).all()
    assert table["distance"].gt(0).all()
    assert table["amihud_1"].gt(0).all()
    assert table["beta_distance"].ge(0).all()


def test_engle_granger_matches_the_shared_selection():
    """The ADF p-values are ``selection.engle_granger_pvalues``'s, the paper's own test."""
    from project.extension import selection

    prices, _, _, candidates = cohort_inputs(synthetic_panel())
    statistics, pvalues = ml_features.engle_granger(prices, candidates)
    expected = np.asarray(selection.engle_granger_pvalues(prices, candidates), dtype=float)
    np.testing.assert_allclose(pvalues, expected, rtol=1e-12)
    assert np.isfinite(statistics).all()
    assert (statistics < 0).all()


def test_half_life_is_the_ar1_formula():
    """``-ln 2 / ln(1 + b)`` on a spread with a known AR(1) coefficient."""
    b = -0.2
    spread = np.zeros(400)
    spread[0] = 1.0
    for index in range(1, len(spread)):
        spread[index] = (1.0 + b) * spread[index - 1]
    assert ml_features.half_life(spread) == pytest.approx(-np.log(2.0) / np.log1p(b))
    assert np.isnan(ml_features.half_life(np.linspace(0.0, 1.0, 100)))  # trending: no half-life
    assert np.isnan(ml_features.half_life(np.array([1.0, 2.0])))


def test_hurst_is_about_a_half_for_a_random_walk():
    """A random walk has H ~ 0.5; a mean-reverting spread has H < 0.5."""
    rng = np.random.default_rng(17)
    walk = np.cumsum(rng.normal(0.0, 1.0, 2000))
    assert ml_features.hurst_exponent(walk) == pytest.approx(0.5, abs=0.08)
    reversion = np.zeros(2000)
    for index in range(1, len(reversion)):
        reversion[index] = 0.5 * reversion[index - 1] + rng.normal(0.0, 1.0)
    assert ml_features.hurst_exponent(reversion) < 0.45
    assert np.isnan(ml_features.hurst_exponent(np.array([1.0, 2.0, 3.0])))


def test_zero_crossings_are_the_spread_crossings():
    """A spread that crosses zero twice is counted twice."""
    prices = pd.DataFrame({1: [0.0, 1.0, -1.0, 2.0, 3.0], 2: [0.0, 0.0, 0.0, 0.0, 0.0]})
    pairs = pd.DataFrame({"rank": [1], "permno_1": [1], "permno_2": [2],
                          "distance": [0.1], "sigma": [0.1]})
    counts = ml_features.spread_statistics(prices, prices, pairs)
    assert counts["zero_crossings"].tolist() == [2.0]


def test_amihud_averages_the_formation_months():
    """The formation mean is ``sum(illiq_sum) / sum(days)`` over the window's months only."""
    table = synthetic_amihud()
    months = ml_features.formation_months(COHORT)
    permno = PERMNOS[3]
    expected = table.loc[table["permno"] == permno, "illiq_sum"].sum() / (
        table.loc[table["permno"] == permno, "days"].sum())
    got = ml_features.amihud_features([permno], months, table)
    assert got.loc[permno] == pytest.approx(expected * ml_features.AMIHUD_SCALE)
    outside = ml_features.amihud_features([permno], [months[-1] + 100], table)
    assert np.isnan(outside.loc[permno])


def test_size_decile_gap_uses_the_label_day_breakpoints():
    """The gap is the decile distance at the label day, from NYSE/AMEX breakpoints."""
    from project.evaluation import size_deciles

    permnos = [11, 12, 13, 14, 15]
    caps = pd.Series([100.0, 90.0, 80.0, 70.0, 60.0], index=permnos)
    label_day = pd.DataFrame({"cap": caps, "exch": ["N"] * 5, "common": [True] * 5,
                              "siccd": [SIC] * 5})
    pairs = pd.DataFrame({"permno_1": [11, 11], "permno_2": [15, 12]})
    deciles = size_deciles(caps, caps)
    expected = np.abs(deciles.reindex([11, 11]).to_numpy()
                      - deciles.reindex([15, 12]).to_numpy())
    np.testing.assert_allclose(ml_features.size_decile_gap(label_day, pairs), expected)
    missing = ml_features.size_decile_gap(label_day, pd.DataFrame({"permno_1": [11],
                                                                   "permno_2": [99]}))
    assert np.isnan(missing[0])


def test_same_industry_needs_one_mapped_industry():
    """Two different SIC codes are different industries; an unmapped code matches nothing."""
    label_day = pd.DataFrame({"cap": 1.0, "exch": "N", "common": True,
                              "siccd": [4911, 6021, 9999]}, index=[1, 2, 3])
    pairs = pd.DataFrame({"permno_1": [1, 1, 3], "permno_2": [2, 1, 3]})
    flags = ml_features.same_industry_flag(label_day, pairs)
    assert flags.tolist() == [0.0, 1.0, 0.0]


def test_market_regime_reads_the_twelve_months_to_the_formation_end():
    """Volatility is the trailing twelve months; a later month cannot change it."""
    factors = synthetic_factors()
    regime = ml_features.market_regime(COHORT, factors)
    window = factors["market"].loc["2020-01-31":"2020-12-31"]
    assert regime["market_vol_12m"] == pytest.approx(float(window.std(ddof=1)) * np.sqrt(12))
    assert regime["tbill_monthly"] == pytest.approx(float(factors["rf"].loc["2020-12-31"]))
    later = factors.copy()
    later.loc["2021-03-31", "market"] = 0.5
    later.loc["2021-03-31", "rf"] = 0.5
    assert ml_features.market_regime(COHORT, later) == regime


def test_beta_distance_is_zero_for_identical_legs():
    """Identical legs have the same beta, so the distance is zero."""
    market = synthetic_market()
    returns = pd.DataFrame({1: market["Mkt-RF"] * 1.5, 2: market["Mkt-RF"] * 1.5},
                           index=market.index)
    pairs = pd.DataFrame({"permno_1": [1], "permno_2": [2]})
    assert ml_features.beta_distance(returns, pairs, market)[0] == pytest.approx(0.0)
    returns[2] = market["Mkt-RF"] * 0.5
    assert ml_features.beta_distance(returns, pairs, market)[0] == pytest.approx(1.0)


def test_write_and_load_features_round_trip(tmp_path, monkeypatch):
    """The cache round trip keeps the cohort label and the columns."""
    monkeypatch.setattr(ml_features, "cache_dir", lambda name: tmp_path / name)
    table = features_of(synthetic_panel())
    path = ml_features.write_features(COHORT, table)
    assert path == tmp_path / "e3" / "features" / "2021-01.parquet"
    loaded = ml_features.load_features()
    assert loaded["cohort"].unique().tolist() == ["2021-01"]
    assert list(loaded.columns) == ["cohort", "rank", "permno_1", "permno_2", "sigma",
                                    *ml_features.FEATURE_COLUMNS]
    with pytest.raises(FileNotFoundError):
        ml_features.load_features(["1999-01"])


def test_the_candidate_selection_keeps_the_paper_ranking(tmp_path, monkeypatch):
    """The selection returns the paper's ranking untouched and writes its features."""
    monkeypatch.setattr(ml_features, "cache_dir", lambda name: tmp_path / name)
    monkeypatch.setattr(ml_features, "amihud_monthly", synthetic_amihud)
    monkeypatch.setattr(ml_features, "load_daily_market", synthetic_market)
    monkeypatch.setattr(ml_features, "monthly_factors", synthetic_factors)
    prices, formation_returns, label_day, candidates = cohort_inputs(synthetic_panel())
    select = ml_features.candidate_selection_factory(candidates=5, write=False)
    selected = select(prices, context(prices, formation_returns, label_day, candidates))
    pd.testing.assert_frame_equal(selected, candidates.head(5))
    select = ml_features.candidate_selection_factory(candidates=5)
    select(prices, context(prices, formation_returns, label_day, candidates))
    written = pd.read_parquet(tmp_path / "e3" / "features" / "2021-01.parquet")
    assert len(written) == 5
    assert list(written.columns) == ["cohort", "rank", "permno_1", "permno_2", "sigma",
                                     *ml_features.FEATURE_COLUMNS]


# --------------------------------------------------------------------------------------
# Labels
# --------------------------------------------------------------------------------------
def _write_cohort(root: Path, *, trades: pd.DataFrame | None = None,
                  pairs: int = 4) -> Path:
    """A runner cache directory with a pairs table and a wait-1 trade log."""
    cohort_dir = root / "e3_candidates" / "2021-01"
    cohort_dir.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({
        "rank": np.arange(1, pairs + 1), "permno_1": np.arange(1, pairs + 1),
        "permno_2": np.arange(101, 101 + pairs), "distance": np.linspace(0.1, 0.4, pairs),
        "sigma": np.full(pairs, 0.05)}).to_parquet(cohort_dir / "pairs.parquet", index=False)
    frame = trades if trades is not None else pd.DataFrame({
        "rank": [1, 1, 2, 4],
        "open_date": pd.to_datetime(["2021-01-04", "2021-02-01", "2021-01-05", "2021-03-01"]),
        "close_date": pd.to_datetime(["2021-01-20", "2021-02-20", "2021-01-25", "2021-03-15"]),
        "reason": ["converged", "end", "converged", "delisted"],
        "long_permno": [1, 1, 2, 4], "short_permno": [101, 101, 102, 104],
        "payoff": [0.02, 0.01, -0.03, 0.05], "open_day": [1, 20, 2, 40],
        "close_day": [12, 34, 15, 50],
    })
    frame.to_parquet(cohort_dir / "w1_trades.parquet", index=False)
    return cohort_dir


def test_labels_are_the_trade_payoffs_per_candidate(tmp_path):
    """A pair's label is the sum of its payoffs; a pair without trades is a zero row."""
    cohort_dir = _write_cohort(tmp_path, pairs=4)
    labels, _ = ml.cohort_labels(cohort_dir, "2021-01", with_costs=False)
    assert labels["rank"].tolist() == [1, 2, 3, 4]
    assert labels.set_index("rank")["gross_6m_return"].tolist() == pytest.approx(
        [0.03, -0.03, 0.0, 0.05])
    assert labels.set_index("rank")["converged"].tolist() == [True, True, False, False]
    assert labels.set_index("rank")["n_trades"].tolist() == [2, 1, 0, 1]
    assert labels["cohort"].unique().tolist() == ["2021-01"]


def test_labels_are_never_nan(tmp_path):
    """A candidate that never traded has zero labels, not NaN (the logit would reject NaN)."""
    cohort_dir = _write_cohort(tmp_path, trades=pd.DataFrame(columns=[
        "rank", "open_date", "close_date", "reason", "long_permno", "short_permno",
        "payoff", "open_day", "close_day"]), pairs=3)
    labels, drags = ml.cohort_labels(cohort_dir, "2021-01", with_costs=False)
    assert len(labels) == 3
    assert labels["gross_6m_return"].eq(0.0).all()
    assert labels[ml.TARGET_NET].eq(0.0).all()
    assert labels["converged"].eq(False).all()
    assert drags.empty


def test_labels_subtract_the_cost_model_when_it_is_asked(tmp_path, monkeypatch):
    """With costs, the net label is the payoff minus the merged model's ``cost_total``."""
    cohort_dir = _write_cohort(tmp_path)
    trades = pd.read_parquet(cohort_dir / "w1_trades.parquet")
    trades["cost_total"] = [0.005, 0.0, 0.01, 0.0]
    trades.to_parquet(cohort_dir / "w1_trades.parquet", index=False)

    def fake_cohort_costs(directory, label, cfg, zero_costs=False):
        return {"trades": {1: trades}, "drags": {("top20", "committed", "spread"):
                                                 pd.Series({pd.Timestamp("2021-01-31"): 0.01})}}

    monkeypatch.setattr("project.extension.costs.cohort_costs", fake_cohort_costs)
    labels, drags = ml.cohort_labels(cohort_dir, "2021-01")
    assert labels.set_index("rank")[ml.TARGET_NET].tolist() == pytest.approx(
        [0.03 - 0.005, -0.03 - 0.01, 0.0, 0.05])
    assert list(drags.columns) == ["cohort", "portfolio", "capital", "component",
                                   "month_end", "drag"]
    assert drags["drag"].tolist() == pytest.approx([0.01])


def test_the_panel_joins_features_and_labels(monkeypatch):
    """The panel is the feature table joined on ``(cohort, rank)`` with a month index."""
    table = features_of(synthetic_panel())
    table.insert(0, "cohort", "2021-01")
    labels = pd.DataFrame({
        "cohort": "2021-01", "rank": table["rank"],
        "gross_6m_return": 0.01, ml.TARGET_NET: 0.0, "converged": True, "n_trades": 1})
    monkeypatch.setattr(ml_features, "load_features", lambda cohorts=None: table)
    monkeypatch.setattr(ml, "load_labels", lambda cohorts=None: labels)
    panel = ml.load_panel()
    assert len(panel) == len(table)
    assert panel["month_index"].unique().tolist() == [ml.month_index((2021, 1))]
    assert panel[ml.TARGET_NET].eq(0.0).all()


# --------------------------------------------------------------------------------------
# Targets and the grid
# --------------------------------------------------------------------------------------
def test_the_default_target_is_net_of_costs():
    """The shipped default is the net S3 target the coordinator asked for."""
    from project.extension import ext_config

    cfg = ext_config("e3")
    assert cfg["target"] == ml.TARGET_NET
    assert ml.resolve_target(cfg) == ml.TARGET_NET
    assert ml.resolve_target(cfg, ml.TARGET_GROSS) == ml.TARGET_GROSS


def test_the_net_target_falls_back_when_costs_are_absent(monkeypatch, capsys):
    """Without the cost module the pipeline degrades to gross and says so."""
    monkeypatch.setattr(ml, "costs_available", lambda: False)
    assert ml.resolve_target({"target": ml.TARGET_NET}) == ml.TARGET_GROSS
    assert "using gross_6m_return" in capsys.readouterr().err
    with pytest.raises(ValueError):
        ml.resolve_target({"target": "nonsense"})


def test_the_grid_is_fixed_per_model():
    """Every model has at least one configuration, and the names are unique."""
    from project.extension import ext_config

    configs = ml.config_grid(ext_config("e3"))
    names = [ml.config_name(model, index) for model, index, _ in configs]
    assert len(names) == len(set(names))
    assert {model for model, _, _ in configs} == set(ml.MODELS)
    assert all(name.startswith(model) for (model, _, _), name in zip(configs, names))


# --------------------------------------------------------------------------------------
# No look-ahead
# --------------------------------------------------------------------------------------
def test_the_training_cutoff_respects_the_label_window():
    """A ranking at ``c`` trains on cohorts whose label window closed before ``c``'s start."""
    for cohort in [(1967, 1), (1996, 1), (2026, 3)]:
        cutoff = ml.training_cutoff(cohort)
        label_end = runner.shift_month(cutoff, ml.LABEL_MONTHS - 1)
        formation_end = runner.shift_month(cohort, -1)
        assert ml.month_index(label_end) < ml.month_index(formation_end)
        assert ml.month_index(cutoff) == ml.month_index(cohort) - 7
        purged = ml.training_cutoff(cohort, 18)
        assert ml.month_index(purged) == ml.month_index(cohort) - 25


def _cohorts(first: str, last: str) -> list[tuple[int, int]]:
    return ml.cohort_list(first, last)


def test_the_schedule_retrains_every_twelve_cohorts():
    """The first predictable cohort, then one retrain point per twelve cohorts."""
    cohorts = _cohorts("1963-07", "1970-12")
    schedule = ml.retrain_schedule(cohorts, 12, min_train=24)
    first = ml.first_predictable(cohorts, 24)

    def trainable(month) -> int:
        cutoff = ml.month_index(ml.training_cutoff(month))
        return sum(1 for cohort in cohorts if ml.month_index(cohort) <= cutoff)

    assert trainable(first) == 24
    assert trainable(cohorts[cohorts.index(first) - 1]) < 24
    assert schedule[first] == first
    points = sorted(set(schedule.values()))
    assert points[0] == first
    assert all(schedule[cohort] <= cohort for cohort in schedule)
    assert len(points) == 1 + (len(cohorts) - cohorts.index(first) - 1) // 12


def test_the_schedule_is_independent_of_the_requested_range():
    """A run over a sub-range builds exactly the models a full run would."""
    full = _cohorts("1963-07", "2000-12")
    partial = _cohorts("1990-01", "2000-12")
    schedule = ml.retrain_schedule(full, 12, min_train=24)
    assert all(schedule[cohort] == ml.retrain_schedule(full, 12, 24)[cohort]
               for cohort in partial)


def _synthetic_panel(months: int = 40) -> pd.DataFrame:
    """A panel of ``months`` cohorts with random features and labels."""
    rng = np.random.default_rng(23)
    cohorts = [ml.month_of(ml.month_index((1990, 1)) + step) for step in range(months)]
    rows = []
    for cohort in cohorts:
        for rank in range(1, 21):
            row = {"cohort": ml.month_label(cohort), "rank": rank,
                   "permno_1": rank, "permno_2": 1000 + rank, "sigma": 0.05,
                   "distance": 0.1 + 0.01 * rank,
                   "gross_6m_return": float(rng.normal(0.01, 0.2)),
                   ml.TARGET_NET: float(rng.normal(0.0, 0.2)),
                   "converged": bool(rng.random() > 0.3), "n_trades": 1}
            row.update({feature: float(rng.normal()) for feature in ml.FEATURE_COLUMNS})
            rows.append(row)
    panel = pd.DataFrame(rows)
    panel["month_index"] = panel["cohort"].map(
        lambda label: ml.month_index(ml.parse_month(label)))
    return panel


def test_the_walk_forward_trains_only_on_public_labels(monkeypatch):
    """Every retrain point's training set ends before the ranked cohort's formation end."""
    panel = _synthetic_panel(40)
    cohorts = [ml.parse_month(label) for label in sorted(panel["cohort"].unique())]
    schedule = ml.retrain_schedule(cohorts, 12, min_train=6)
    seen: list[tuple[tuple[int, int], list[str]]] = []

    def fake_fit(model, params, train, test, *, target, seed, n_jobs=1):
        seen.append((tuple(schedule[tuple(ml.parse_month(test["cohort"].iloc[0]))]),
                     sorted(train["cohort"].unique())))
        return np.zeros(len(test))

    monkeypatch.setattr(ml, "fit_scores", fake_fit)
    scored = ml.walk_forward(panel, "elastic_net", {}, schedule=schedule,
                             targets=[cohort for cohort in cohorts if cohort in schedule],
                             target=ml.TARGET_NET, seed=1)
    assert len(scored) == len([cohort for cohort in cohorts if cohort in schedule]) * 20
    assert seen
    for point, train_cohorts in seen:
        latest = max(ml.month_index(ml.parse_month(label)) for label in train_cohorts)
        assert latest <= ml.month_index(ml.training_cutoff(point))
        # The last training label window ends before the formation end of every cohort
        # that model ranks, so no ranked cohort could have contributed its own label.
        label_end = ml.month_index(runner.shift_month(ml.month_of(latest),
                                                      ml.LABEL_MONTHS - 1))
        for cohort in cohorts:
            if cohort in schedule and tuple(schedule[cohort]) == point:
                assert label_end < ml.month_index(runner.shift_month(cohort, -1))


def test_cross_validation_purges_the_label_window(monkeypatch):
    """Each fold trains on cohorts whose label window closed ``cv_purge_months`` early."""
    panel = _synthetic_panel(120)
    cohorts = [ml.parse_month(label) for label in sorted(panel["cohort"].unique())]
    cfg = {"cv_folds": 3, "cv_purge_months": 18, "portfolio_size": 20}
    seen: list[tuple[list[str], list[str]]] = []

    def fake_fit(model, params, train, test, *, target, seed, n_jobs=1):
        seen.append((sorted(train["cohort"].unique()), sorted(test["cohort"].unique())))
        return np.asarray(test["rank"], dtype=float)

    monkeypatch.setattr(ml, "fit_scores", fake_fit)
    ml.MIN_TRAIN_COHORTS = 1
    table = ml.cross_validate(panel, cohorts, [("elastic_net", 0, {})], cfg,
                              target=ml.TARGET_NET, seed=1)
    # The first block has no admissible training cohorts, so two folds remain.
    assert len(seen) == 2
    assert len(table) == 1
    for train_cohorts, test_cohorts in seen:
        first_test = min(ml.month_index(ml.parse_month(label)) for label in test_cohorts)
        latest_train = max(ml.month_index(ml.parse_month(label)) for label in train_cohorts)
        assert latest_train <= first_test - 7 - 18
        assert not set(train_cohorts) & set(test_cohorts)


# --------------------------------------------------------------------------------------
# Scores to a selection
# --------------------------------------------------------------------------------------
def test_the_negative_distance_reproduces_the_paper_top_twenty():
    """The distance-equivalence check: identical pairs, identical order, identical values."""
    prices, formation_returns, label_day, candidates = cohort_inputs(synthetic_panel())
    del prices, formation_returns, label_day
    assert len(candidates) >= 20
    top = ml.rank_selection(-candidates["distance"].to_numpy(), candidates, 20)
    expected = candidates.head(20).reset_index(drop=True)
    pd.testing.assert_frame_equal(
        top.loc[:, ["rank", "permno_1", "permno_2", "distance", "sigma"]],
        expected.loc[:, ["rank", "permno_1", "permno_2", "distance", "sigma"]])


def test_the_selection_is_the_top_scores():
    """The top portfolio is the highest scores, renumbered from one."""
    candidates = pd.DataFrame({"rank": [1, 2, 3], "permno_1": [10, 20, 30],
                               "permno_2": [11, 21, 31], "distance": [0.1, 0.2, 0.3],
                               "sigma": [0.1, 0.1, 0.1]})
    top = ml.rank_selection(np.array([0.1, 0.9, 0.5]), candidates, 2)
    assert top["permno_1"].tolist() == [20, 30]
    assert top["rank"].tolist() == [1, 2]
    assert list(top.columns) == ["rank", "permno_1", "permno_2", "distance", "sigma"]


def test_the_prediction_cache_is_stamped(tmp_path, monkeypatch):
    """Predictions are reused only when the configuration, target and cohorts all match."""
    monkeypatch.setattr(ml, "predictions_root", lambda: tmp_path)
    cohorts = [(2021, 1)]
    frame = pd.DataFrame({"cohort": ["2021-01"], "rank": [1], "score": [0.1]})
    assert ml.cached_predictions("m__00", "elastic_net", {"alpha": 1e-4}, "net_s3_6m_return",
                                 cohorts, "all") is None
    ml.write_predictions("m__00", frame, model="elastic_net", params={"alpha": 1e-4},
                         target="net_s3_6m_return", cohorts=cohorts, scope="all")
    out = ml.cached_predictions("m__00", "elastic_net", {"alpha": 1e-4}, "net_s3_6m_return",
                                cohorts, "all")
    pd.testing.assert_frame_equal(out, frame)
    for model, params, target, months in [
            ("elastic_net", {"alpha": 1e-3}, "net_s3_6m_return", cohorts),
            ("elastic_net", {"alpha": 1e-4}, "gross_6m_return", cohorts),
            ("elastic_net", {"alpha": 1e-4}, "net_s3_6m_return", [(2021, 2)]),
            ("lightgbm", {"alpha": 1e-4}, "net_s3_6m_return", cohorts)]:
        assert ml.cached_predictions("m__00", model, params, target, months, "all") is None
    assert ml.VALIDATE_CACHE != ml.EXPERIMENT  # the runner stamps a cache with its end month


def test_the_top_label_mean_uses_the_selection_order():
    """The CV top-20 mean reads the labels of the selected rows, not of the original ranks."""
    frame = pd.DataFrame({"rank": [1, 2, 3, 4], "permno_1": [1, 2, 3, 4],
                          "permno_2": [11, 12, 13, 14], "distance": [0.1, 0.2, 0.3, 0.4],
                          "sigma": [0.1] * 4, "score": [0.1, 0.4, 0.3, 0.2],
                          "label": [0.0, 0.5, 0.3, 0.1]})
    # Scores rank rows 2, 3 above 1, 4: the top-2 mean is (0.5 + 0.3) / 2, not (0.0 + 0.5) / 2.
    assert ml.top_label_mean(frame, "label", 2) == pytest.approx(0.4)
    assert ml.top_label_mean(frame, "label", 4) == pytest.approx(0.225)
    assert np.isnan(ml.top_label_mean(frame.assign(label=np.nan), "label", 2))


def test_the_model_selection_reads_the_written_file(tmp_path, monkeypatch):
    """The runner selection returns exactly the pairs the pipeline wrote for that cohort."""
    monkeypatch.setattr(ml, "selections_root", lambda: tmp_path)
    top = ml.rank_selection(np.array([0.3, 0.2, 0.1]), pd.DataFrame({
        "rank": [1, 2, 3], "permno_1": [1, 2, 3], "permno_2": [11, 12, 13],
        "distance": [0.1, 0.2, 0.3], "sigma": [0.1, 0.1, 0.1]}), 2)
    ml._write_frame(top, ml.selection_path("elastic_net__00", COHORT))
    select = ml.model_selection_factory(name="elastic_net__00")
    prices, formation_returns, label_day, candidates = cohort_inputs(synthetic_panel())
    out = select(prices, context(prices, formation_returns, label_day, candidates))
    pd.testing.assert_frame_equal(out, top)
    missing = ml.model_selection_factory(name="logit__00")
    empty = missing(prices, context(prices, formation_returns, label_day, candidates))
    assert empty.empty and list(empty.columns) == list(runner.PAIR_COLUMNS)


def test_the_model_spec_round_trips():
    """The spec names a factory the runner can rebuild in a subprocess."""
    spec = ml.model_spec("lightgbm__01")
    assert spec.name == "lightgbm__01"
    assert spec.factory == "project.extension.ml:model_selection_factory"
    assert spec.params == {"name": "lightgbm__01"}
    rebuilt = spec.build()
    assert callable(rebuilt)


# --------------------------------------------------------------------------------------
# Statistics
# --------------------------------------------------------------------------------------
def test_rank_ic_is_the_spearman_correlation():
    """A perfectly ordered cohort has IC 1; a reversed one has IC -1."""
    values = np.arange(1.0, 13.0)
    frame = pd.DataFrame({"cohort": "2021-01", "score": values, "label": values * 0.01})
    assert ml._rank_ic(frame, "label") == pytest.approx(1.0)
    frame["score"] = values[::-1]
    assert ml._rank_ic(frame, "label") == pytest.approx(-1.0)
    assert np.isnan(ml._rank_ic(frame.iloc[:4], "label"))  # too few candidates to mean anything


def test_the_bootstrap_interval_brackets_the_mean():
    """The stationary bootstrap of a zero-mean series covers zero and reports a large p."""
    rng = np.random.default_rng(31)
    series = pd.Series(rng.normal(0.0, 0.03, 120))
    result = ml._bootstrap(series, draws=2000, expected_block=6, seed=7)
    assert result["ci_low"] <= result["mean"] <= result["ci_high"]
    assert result["p_value"] > 0.1
    strong = ml._bootstrap(pd.Series(rng.normal(0.02, 0.02, 120)), draws=2000,
                           expected_block=6, seed=7)
    assert strong["ci_low"] > 0.0 and strong["p_value"] < 0.05


def test_deflated_sharpe_falls_with_more_trials():
    """More configurations tried means a higher expected maximum and a lower DSR."""
    rng = np.random.default_rng(41)
    returns = pd.Series(rng.normal(0.012, 0.04, 84))
    few = ml.deflated_sharpe(returns, [0.2, 0.3])
    many = ml.deflated_sharpe(returns, list(np.linspace(-0.2, 0.6, 40)))
    assert 0.0 <= many["dsr"] <= 1.0
    assert many["sr0_monthly"] > few["sr0_monthly"]
    assert many["dsr"] < few["dsr"]
    # No spread across trials means no expected-maximum deflation.
    single = ml.deflated_sharpe(returns, [0.3, 0.3])
    assert single["sr0_monthly"] == pytest.approx(0.0, abs=1e-12)


def test_turnover_counts_the_replaced_half():
    """Replacing ten of twenty pairs is a turnover of one half."""
    pairs = pd.DataFrame({"permno_1": np.arange(1, 21), "permno_2": np.arange(101, 121)})
    other = pd.DataFrame({"permno_1": np.arange(11, 31), "permno_2": np.arange(111, 131)})
    assert ml._turnover({"2021-01": pairs, "2021-02": pairs}) == pytest.approx(0.0)
    assert ml._turnover({"2021-01": pairs, "2021-02": other}) == pytest.approx(0.5)
    assert np.isnan(ml._turnover({"2021-01": pairs}))


def test_the_net_series_subtracts_the_overlap_averaged_drag(tmp_path, monkeypatch):
    """A month's net return is its gross return minus that month's drag."""
    monkeypatch.setattr(ml, "drags_root", lambda: tmp_path)
    cohorts = [(2021, 1)]
    drags = pd.DataFrame({"cohort": "2021-01", "portfolio": "top20", "capital": "employed",
                          "component": "spread",
                          "month_end": pd.to_datetime(["2021-01-31", "2021-02-28"]),
                          "drag": [0.01, 0.02]})
    ml._write_frame(drags, ml.drag_path("elastic_net__00", (2021, 1)))
    gross = pd.Series([0.05, 0.04], index=pd.to_datetime(["2021-01-31", "2021-02-28"]))
    net = ml.net_series(gross, "elastic_net__00", cohorts)
    np.testing.assert_allclose(net.to_numpy(), [0.04, 0.02])


def test_the_net_series_uses_the_drag_of_its_own_capital_basis(tmp_path, monkeypatch):
    """A committed series nets the committed drag, not the employed one."""
    monkeypatch.setattr(ml, "drags_root", lambda: tmp_path)
    months = pd.to_datetime(["2021-01-31", "2021-02-28"])
    drags = pd.concat([
        pd.DataFrame({"cohort": "2021-01", "portfolio": "top20", "capital": capital,
                      "component": "spread", "month_end": months, "drag": values})
        for capital, values in (("committed", [0.001, 0.002]), ("employed", [0.01, 0.02]))
    ], ignore_index=True)
    ml._write_frame(drags, ml.drag_path("elastic_net__00", (2021, 1)))
    gross = pd.Series([0.05, 0.04], index=months)
    committed = ml.net_series(gross, "elastic_net__00", [(2021, 1)], capital="committed")
    employed = ml.net_series(gross, "elastic_net__00", [(2021, 1)], capital="employed")
    np.testing.assert_allclose(committed.to_numpy(), [0.049, 0.038])
    np.testing.assert_allclose(employed.to_numpy(), [0.04, 0.02])


def test_sharpe_and_split_masks():
    """Sharpe is annualised mean/sd; the split mask is a month-string filter."""
    series = pd.Series([0.01, 0.02, 0.01], index=pd.to_datetime(
        ["1996-01-31", "2002-12-31", "2003-01-31"]))
    assert ml.sharpe(series) == pytest.approx(
        series.mean() / series.std(ddof=1) * np.sqrt(12.0))
    assert len(ml._split_mask(series, "1996-01", "2002-12")) == 2
    assert np.isnan(ml.sharpe(pd.Series([0.01])))


# --------------------------------------------------------------------------------------
# The shard plumbing
# --------------------------------------------------------------------------------------
def test_the_deal_covers_every_task_once():
    """Shards partition the tasks: nothing dropped, nothing doubled."""
    tasks = [(ml.month_of(2000 * 12 + step), "e3_candidates") for step in range(50)]
    batches = ml._deal(tasks, workers=3)
    assert sorted(task for batch in batches for task in batch) == sorted(tasks)
    assert len(batches) <= 12


def test_the_shard_child_writes_labels_and_status(tmp_path, monkeypatch):
    """One shard child writes the label file and a status per task."""
    monkeypatch.setattr(ml, "labels_root", lambda: tmp_path / "labels")
    monkeypatch.setattr(ml, "drags_root", lambda: tmp_path / "drags")
    monkeypatch.setattr(ml, "cache_dir", lambda name: tmp_path / "cache" / name)
    cohort_dir = (tmp_path / "cache" / "runner" / ml.EXPERIMENT / ml.CANDIDATE_SELECTION
                  / "2021-01")
    cohort_dir.mkdir(parents=True)

    def fake_labels(directory, label, target=ml.TARGET_NET, with_costs=True):
        return (pd.DataFrame({"cohort": label, "rank": [1], "gross_6m_return": [0.1],
                              ml.TARGET_NET: [0.05], "converged": [True], "n_trades": [1]}),
                pd.DataFrame(columns=["cohort", "portfolio", "capital", "component",
                                      "month_end", "drag"]))

    monkeypatch.setattr(ml, "cohort_labels", fake_labels)
    payload = tmp_path / "shard-00.json"
    payload.write_text(json.dumps({"tasks": [[2021, 1, ml.CANDIDATE_SELECTION]],
                                   "write_labels": True}))
    assert ml._run_label_shard(payload) == 0
    assert (tmp_path / "labels" / "2021-01.parquet").exists()
    assert (tmp_path / "drags" / ml.CANDIDATE_SELECTION / "2021-01.parquet").exists()
    status = json.loads((tmp_path / "status-2021-01-e3_candidates.json").read_text())
    assert status == {"ok": True}


def test_the_shard_child_reports_a_failure(tmp_path, monkeypatch):
    """A broken cohort is reported through the status file, not a crash."""
    monkeypatch.setattr(ml, "cache_dir", lambda name: tmp_path / "cache" / name)
    payload = tmp_path / "shard-00.json"
    payload.write_text(json.dumps({"tasks": [[2021, 1, ml.CANDIDATE_SELECTION]]}))
    assert ml._run_label_shard(payload) == 1
    status = json.loads((tmp_path / "status-2021-01-e3_candidates.json").read_text())
    assert status["ok"] is False
    assert "runner cache lacks" in status["error"]


# --------------------------------------------------------------------------------------
# Figures and tables
# --------------------------------------------------------------------------------------
def test_the_cumulative_figure_is_written(tmp_path):
    """The cumulative-return figure draws every method it is given."""
    months = pd.date_range("1996-01-31", periods=24, freq="ME")
    monthly = pd.concat([
        pd.DataFrame({"wait": 1, "portfolio": "top20", "capital": "employed",
                      "month_end": months, "monthly_return": 0.01, "method": name})
        for name in ("distance", "lightgbm__00")])
    splits = {"train": ["1963-07", "1995-12"], "validate": ["1996-01", "1997-12"]}
    path = ml.plot_cumulative(monthly, splits, tmp_path / "cumulative.png",
                              ["distance", "lightgbm__00"])
    assert path.exists() and path.stat().st_size > 0


def test_the_importance_figure_is_written(tmp_path):
    """LightGBM gain and random-forest impurity importances are logged and drawn."""
    from project.extension import ext_config

    panel = _synthetic_panel(40)
    chosen = {"lightgbm": "lightgbm__00", "random_forest": "random_forest__00"}
    table = tmp_path / "feature_importance.csv"
    path = ml.plot_importance(panel, ext_config("e3"), chosen, tmp_path / "importance.png",
                              table, target=ml.TARGET_NET, seed=1, train_end="1990-12")
    assert path.exists() and path.stat().st_size > 0
    logged = pd.read_csv(table)
    assert set(logged["model"]) == {"lightgbm", "random_forest"}
    assert set(logged["feature"]) == set(ml.FEATURE_COLUMNS)


def test_choosing_configurations_takes_the_best_net_sharpe():
    """The best configuration per model, then the best model, both on net Sharpe."""
    scores = pd.DataFrame({
        "config_name": ["elastic_net__00", "elastic_net__01", "lightgbm__00", "lightgbm__01"],
        "model": ["elastic_net", "elastic_net", "lightgbm", "lightgbm"],
        "validate_top20_net_sharpe": [0.1, 0.4, 0.6, 0.2]})
    chosen = ml.choose_configurations(scores)
    assert chosen["elastic_net"] == "elastic_net__01"
    assert chosen["lightgbm"] == "lightgbm__00"
    assert chosen["model"] == "lightgbm"
    assert chosen["config"] == "lightgbm__00"


def test_the_amihud_cache_is_written_whole_and_leaves_no_temporary_file(tmp_path, monkeypatch):
    raw = tmp_path / "raw"
    raw.mkdir()
    pd.DataFrame({
        "permno": [10001, 10001, 10001, 10002],
        "dlycaldt": pd.to_datetime(["2001-01-02", "2001-01-03", "2001-02-01", "2001-01-02"]),
        "dlyprc": [10.0, -10.0, 20.0, 5.0],
        "dlyvol": [100.0, 100.0, 0.0, 200.0],
        "dlyret": [0.01, -0.02, 0.03, np.nan],
    }).to_parquet(raw / "2001.parquet", index=False)
    cache = tmp_path / "cache" / "amihud_monthly.parquet"
    monkeypatch.setattr(ml_features, "RAW_DAILY_DIR", raw)
    monkeypatch.setattr(ml_features, "_amihud_cache_path", lambda: cache)

    built = ml_features.amihud_monthly()

    assert sorted(path.name for path in cache.parent.iterdir()) == sorted(
        [cache.name, ml_features.amihud_manifest_path().name])
    pd.testing.assert_frame_equal(pd.read_parquet(cache), built)
    january = built[(built["permno"] == 10001) & (built["month"] == 2001 * 12)]
    assert january["days"].item() == 2
    assert january["illiq_sum"].item() == pytest.approx(0.01 / 1000 + 0.02 / 1000)
    # The cache is read, not rebuilt, once it is current.
    before = cache.stat().st_mtime_ns
    pd.testing.assert_frame_equal(ml_features.amihud_monthly(), built)
    assert cache.stat().st_mtime_ns == before
