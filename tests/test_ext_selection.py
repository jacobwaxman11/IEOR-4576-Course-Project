"""Tests for E2's refined pair selection (``project.extension.selection``).

The three refined rules are small functions over the paper's top-``candidates`` distance
pairs, so they are tested directly on hand-built price panels: a spread with a known number
of zero crossings, a built cointegrated pair against two independent random walks (under
both the Engle-Granger and the Johansen test), and a SIC
map with known industries.  The summary tables are tested on hand-computed monthly series.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from project.extension import runner, selection


def _pairs(rows) -> pd.DataFrame:
    """A ``select_pairs``-shaped frame from ``(permno_1, permno_2, distance)`` rows."""
    return pd.DataFrame(rows, columns=["permno_1", "permno_2", "distance"]).assign(
        rank=lambda frame: np.arange(1, len(frame) + 1), sigma=1.0,
    )[["rank", "permno_1", "permno_2", "distance", "sigma"]]


def _context(candidates: pd.DataFrame, label_day: pd.DataFrame | None = None):
    """A selection context with only the fields the tested rules read."""
    return runner.SelectionContext(
        year=2021, month=1, end=(2021, 6),
        label_day=pd.DataFrame() if label_day is None else label_day,
        formation_returns=pd.DataFrame(), prices=pd.DataFrame(), candidates=candidates,
    )


def _prices_from_spreads(spreads: dict[tuple[int, int], np.ndarray]) -> pd.DataFrame:
    """Two normalized price columns per pair, whose difference is the given spread."""
    columns: dict[int, np.ndarray] = {}
    for (left, right), spread in spreads.items():
        columns[left] = 10.0 + np.asarray(spread, dtype=float) / 2.0
        columns[right] = 10.0 - np.asarray(spread, dtype=float) / 2.0
    return pd.DataFrame(columns)


# --------------------------------------------------------------------------------------
# Zero crossings
# --------------------------------------------------------------------------------------
def test_zero_crossing_counts():
    """A crossing is a change of sign; a zero takes the sign of the run it sits in."""
    prices = _prices_from_spreads({
        (1, 2): [0.0, 1.0, -1.0, 0.0, 1.0, 1.0, -1.0, 0.0],  # 3 crossings
        (3, 4): [0.0, 0.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0],    # 0: never changes sign
        (5, 6): [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],    # 0: no spread at all
        (7, 8): [1.0, -1.0, 1.0, -1.0, 1.0, -1.0, 1.0, -1.0],  # 7: alternates every day
    })
    pairs = _pairs([(1, 2, 0.1), (3, 4, 0.2), (5, 6, 0.3), (7, 8, 0.4)])
    counts = selection.zero_crossing_counts(prices, pairs)
    assert counts.tolist() == [3, 0, 0, 7]


def test_zero_crossings_ranks_most_crossings_first_ties_by_distance():
    """The rule ranks by crossings, then by the paper's distance."""
    one = np.array([0.0, 1.0, 1.0, -1.0, -1.0, -1.0, -1.0, -1.0, -1.0, -1.0])
    five = np.array([1.0, 1.0, -1.0, -1.0, 1.0, 1.0, -1.0, -1.0, 1.0, -1.0])
    assert selection._count_crossings(one) == 1
    assert selection._count_crossings(five) == 5
    prices = _prices_from_spreads({(1, 2): one, (3, 4): five, (5, 6): five})
    candidates = _pairs([(1, 2, 0.10), (3, 4, 0.20), (5, 6, 0.05)])
    out = selection.zero_crossings(prices, _context(candidates))
    assert out["permno_1"].tolist() == [5, 3, 1]  # five crossings, then smaller distance
    assert out["rank"].tolist() == [1, 2, 3]


def test_zero_crossings_only_looks_at_the_distance_pool():
    """The rule re-ranks the top ``candidates`` pairs; it never adds pairs of its own."""
    prices = _prices_from_spreads({
        (1, 2): [0.0, 1.0, 1.0, -1.0, -1.0],
        (3, 4): [1.0, -1.0, 1.0, -1.0, 1.0],
        (5, 6): [1.0, -1.0, 1.0, -1.0, -1.0],
    })
    candidates = _pairs([(1, 2, 0.10), (3, 4, 0.20), (5, 6, 0.30)])
    out = selection.zero_crossings(prices, _context(candidates), candidates=2)
    assert out["permno_1"].tolist() == [3, 1]


# --------------------------------------------------------------------------------------
# Cointegration
# --------------------------------------------------------------------------------------
def _random_walk(seed: int, length: int = 252) -> np.ndarray:
    """A Gaussian random walk around 100."""
    rng = np.random.default_rng(seed)
    return 100.0 + np.cumsum(rng.normal(0.0, 1.0, length))


def test_engle_granger_accepts_a_cointegrated_pair():
    """A random walk plus stationary noise is cointegrated: ADF p-value well below 5%."""
    walk = _random_walk(0)
    rng = np.random.default_rng(0)
    partner = 0.8 * walk + rng.normal(0.0, 1.0, len(walk))
    prices = pd.DataFrame({1: walk, 2: partner})
    pvalues = selection.engle_granger_pvalues(prices, _pairs([(1, 2, 0.1)]))
    assert pvalues[0] < 0.05


def test_engle_granger_rejects_two_independent_random_walks():
    """Two unrelated random walks are not cointegrated: the ADF p-value stays high."""
    prices = pd.DataFrame({1: _random_walk(0), 2: _random_walk(100)})
    pvalues = selection.engle_granger_pvalues(prices, _pairs([(1, 2, 0.1)]))
    assert pvalues[0] > 0.05


def test_cointegration_keeps_only_the_cointegrated_pairs():
    """The rule filters the distance pool by the p-value and keeps the distance order."""
    walk = _random_walk(0)
    rng = np.random.default_rng(0)
    prices = pd.DataFrame({
        1: walk,
        2: 0.8 * walk + rng.normal(0.0, 1.0, len(walk)),
        3: _random_walk(4),
        4: _random_walk(5),
    })
    candidates = _pairs([(1, 2, 0.10), (3, 4, 0.05)])
    out = selection.cointegration(prices, _context(candidates), pvalue=0.05)
    assert out[["permno_1", "permno_2"]].values.tolist() == [[1, 2]]
    assert out["rank"].tolist() == [1]
    assert selection.cointegration(prices, _context(candidates), pvalue=0.0).empty


# --------------------------------------------------------------------------------------
# Johansen
# --------------------------------------------------------------------------------------
def _cointegrated_panel() -> pd.DataFrame:
    """Columns 1-2 cointegrated (walk plus stationary noise), 3-4 independent walks.

    The noise has its own seed: noise equal to the walk's own increments would make the
    VECM fit exactly and its residual covariance singular.
    """
    walk = _random_walk(0)
    rng = np.random.default_rng(1)
    return pd.DataFrame({
        1: walk,
        2: 0.8 * walk + rng.normal(0.0, 1.0, len(walk)),
        3: _random_walk(4),
        4: _random_walk(5),
    })


def test_johansen_trace_accepts_a_cointegrated_pair_and_rejects_random_walks():
    """The trace statistic for rank 0 clears the 5% critical value only for the built pair."""
    prices = _cointegrated_panel()
    statistics, critical = selection.johansen_trace(
        prices, _pairs([(1, 2, 0.1), (3, 4, 0.2)]), significance=0.05)
    assert statistics[0] > critical[0]
    assert statistics[1] < critical[1]
    # The 5% trace critical value of a bivariate VECM with a constant (Osterwald-Lenum).
    assert critical == pytest.approx([15.4943, 15.4943])


@pytest.mark.filterwarnings("ignore::numpy.exceptions.ComplexWarning")
def test_johansen_trace_matches_statsmodels_and_is_symmetric_in_the_legs():
    """The statistic is ``coint_johansen``'s own, and swapping the legs leaves it unchanged."""
    from statsmodels.tsa.vector_ar.vecm import coint_johansen

    prices = _cointegrated_panel()
    forward, _ = selection.johansen_trace(prices, _pairs([(1, 2, 0.1)]))
    backward, _ = selection.johansen_trace(prices, _pairs([(2, 1, 0.1)]))
    expected = coint_johansen(prices[[1, 2]].to_numpy(), det_order=0, k_ar_diff=1).lr1[0]
    assert forward[0] == pytest.approx(expected)
    assert backward[0] == pytest.approx(forward[0])


def test_johansen_trace_rejects_untestable_pairs():
    """A constant leg, a collinear pair or a missing price gives NaN: never kept."""
    walk = _random_walk(0)
    with_gap = walk.copy()
    with_gap[10] = np.nan
    prices = pd.DataFrame({1: walk, 2: np.full(len(walk), 50.0), 3: 2.0 * walk,
                           4: with_gap})
    pairs = _pairs([(1, 2, 0.1), (1, 3, 0.2), (1, 4, 0.3)])
    statistics, critical = selection.johansen_trace(prices, pairs)
    assert np.isnan(statistics).all()
    assert not (statistics > critical).any()


def test_johansen_keeps_only_the_cointegrated_pairs():
    """The rule filters the distance pool by the trace test and keeps the distance order."""
    prices = _cointegrated_panel()
    candidates = _pairs([(3, 4, 0.05), (1, 2, 0.10)])
    out = selection.johansen(prices, _context(candidates), significance=0.05)
    assert out[["permno_1", "permno_2"]].values.tolist() == [[1, 2]]
    assert out["rank"].tolist() == [1]
    assert selection.johansen(prices, _context(candidates), candidates=1).empty


@pytest.mark.parametrize("level", [0.10, 0.05, 0.01])
def test_johansen_accepts_the_tabulated_levels(level):
    assert callable(selection.johansen_factory(significance=level))


def test_johansen_refuses_an_untabulated_level():
    """coint_johansen tabulates 10%, 5% and 1% only; any other level is a config error."""
    with pytest.raises(ValueError, match="johansen_significance"):
        selection.johansen_factory(significance=0.025)


# --------------------------------------------------------------------------------------
# Industry
# --------------------------------------------------------------------------------------
def test_parse_siccodes49():
    """French's file parses into 49 industries of SIC ranges, with known codes."""
    table = selection.parse_siccodes49()
    assert table["industry"].nunique() == 49
    assert set(table["industry"]) == set(range(1, 50))
    assert (table["sic_from"] <= table["sic_to"]).all()
    by_industry = table.groupby("industry")["industry_name"].first()
    assert by_industry.loc[31] == "Util"
    assert by_industry.loc[45] == "Banks"
    codes = selection.industry_codes()
    assert codes[4911] == 31
    assert codes[6021] == 45
    assert codes[9999] == -1


def test_sic_industry_handles_missing_codes():
    """A missing or unknown SIC code maps to -1, never to an industry."""
    out = selection.sic_industry([4911, 6021, 9999, None, np.nan])
    assert out.tolist() == [31, 45, -1, -1, -1]


def test_industry_keeps_pairs_in_the_same_french_industry():
    """Both legs must share a mapped industry; the result stays in distance order."""
    # 4911 and 4922 are both utilities; 4912 sits in a gap of French's ranges and is
    # unmapped, like 9999.
    label_day = pd.DataFrame({"siccd": [4911, 4922, 6021, 6022, 2834, 9999]},
                             index=[1, 2, 3, 4, 5, 6])
    candidates = _pairs([(1, 2, 0.10), (1, 3, 0.05), (3, 4, 0.20), (5, 6, 0.07)])
    out = selection.industry(None, _context(candidates, label_day))
    assert out[["permno_1", "permno_2"]].values.tolist() == [[1, 2], [3, 4]]
    assert out["distance"].tolist() == [0.10, 0.20]
    assert out["rank"].tolist() == [1, 2]


def test_industry_never_matches_an_unmapped_pair():
    """Two stocks with unknown SIC codes are not "in the same industry"."""
    label_day = pd.DataFrame({"siccd": [9999, 9999]}, index=[1, 2])
    out = selection.industry(None, _context(_pairs([(1, 2, 0.1)]), label_day))
    assert out.empty
    assert list(out.columns) == list(runner.PAIR_COLUMNS)


def test_a_relative_industry_map_resolves_to_the_committed_file():
    """A configured relative path resolves against the checkout to the committed map."""
    path = selection.industry_map_path("data/raw/french/Siccodes49.zip")
    assert path.exists()
    assert selection.default_siccodes_path().exists()


# --------------------------------------------------------------------------------------
# The distance baseline and the specs
# --------------------------------------------------------------------------------------
def test_distance_is_the_paper_ranking():
    """``distance`` returns the paper's ranking untouched."""
    candidates = _pairs([(1, 2, 0.1), (3, 4, 0.2)])
    out = selection.distance(None, _context(candidates))
    pd.testing.assert_frame_equal(out, candidates)


def test_method_specs_carry_the_config_and_skip_copula():
    """The specs are the configured methods; copula is a trading rule, not a selection."""
    cfg = {
        "methods": ["distance", "industry", "zero_crossings", "cointegration", "johansen",
                    "copula"],
        "candidates": 50,
        "cointegration_pvalue": 0.10,
        "johansen_significance": 0.01,
        "industry_map": "data/raw/french/Siccodes49.zip",
    }
    specs = selection.method_specs(cfg=cfg)
    assert list(specs) == ["distance", "industry", "zero_crossings", "cointegration",
                           "johansen"]
    assert specs["industry"].params["candidates"] == 50
    assert specs["cointegration"].params["pvalue"] == 0.10
    assert specs["johansen"].params == {"candidates": 50, "significance": 0.01}
    assert specs["distance"].build() is selection.distance
    with pytest.raises(KeyError, match="unknown E2 method"):
        selection.method_specs(["nonsense"], cfg)


# --------------------------------------------------------------------------------------
# The summary tables
# --------------------------------------------------------------------------------------
def _monthly_frame() -> pd.DataFrame:
    """Two methods over four months: distance is flat, industry is distance + 0.02."""
    months = pd.date_range("2020-01-31", periods=4, freq="ME")
    rows = []
    for method, shift in (("distance", 0.0), ("industry", 0.02)):
        for offset, month in enumerate(months):
            for capital in ("committed", "employed"):
                rows.append({"method": method, "cohort": f"2020-0{offset + 1}", "wait": 1,
                             "portfolio": "top5", "capital": capital, "month_end": month,
                             "monthly_return": 0.01 + 0.01 * offset + shift})
    return pd.DataFrame(rows)


def _summaries_frame() -> pd.DataFrame:
    return pd.DataFrame([
        {"method": method, "cohort": f"2020-0{offset + 1}", "pairs": 200,
         "share_opened_w1": 0.5, "round_trips": 2.0}
        for method in ("distance", "industry") for offset in range(4)
    ])


def test_summarize_restricts_each_split_to_its_months():
    """A split's statistics use only the months inside it, not the whole sample."""
    splits = {"train": ("2020-01", "2020-02"), "test": ("2020-03", "2020-04")}
    table = selection.summarize(_monthly_frame(), _summaries_frame(), splits, nw_lags=0)
    train = table[(table["method"] == "distance") & (table["split"] == "train")].iloc[0]
    test = table[(table["method"] == "distance") & (table["split"] == "test")].iloc[0]
    assert train["months"] == 2
    assert train["mean_committed"] == pytest.approx(0.015)
    assert test["mean_committed"] == pytest.approx(0.035)
    assert test["cohorts"] == 2
    assert test["pairs_per_cohort"] == 200
    assert test["share_opened"] == pytest.approx(0.5)
    assert test["round_trips_per_pair"] == pytest.approx(2.0)
    assert np.isfinite(test["sharpe"])


def test_differences_are_against_the_distance_baseline():
    """Each method minus distance: the mean gap per split, with its t."""
    splits = {"train": ("2020-01", "2020-02"), "test": ("2020-03", "2020-04")}
    out = selection.differences(_monthly_frame(), splits, nw_lags=0)
    train = out[(out["split"] == "train") & (out["capital"] == "committed")].iloc[0]
    assert train["method"] == "industry"
    assert train["months"] == 2
    assert train["mean_diff"] == pytest.approx(0.02)


def test_configs_tried_logs_every_parameter(tmp_path):
    """The run's config log names each method and parameter, and never tunes on test."""
    cfg = {"candidates": 200, "cointegration_pvalue": 0.05, "johansen_significance": 0.05}
    path = tmp_path / "configs_tried.csv"
    frame = selection.write_configs_tried(
        path, cfg, ["distance", "industry", "zero_crossings", "cointegration", "johansen"])
    assert set(frame["method"]) == {"distance", "industry", "zero_crossings",
                                    "cointegration", "johansen"}
    assert set(frame.loc[frame["method"] == "johansen", "parameter"]) == {
        "candidates", "johansen_significance"}
    assert set(frame["chosen_on"]) <= {"paper", "config"}
    assert (frame["chosen_on"] != "test").all()
    assert path.exists()
