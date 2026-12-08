"""Tests for E2's refined pair selection (``project.extension.selection``).

The three refined rules are small functions over the paper's top-``candidates`` distance
pairs, so they are tested directly on hand-built price panels: a spread with a known number
of zero crossings, a built cointegrated pair against two independent random walks, and a SIC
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


def _cointegrated_panel() -> pd.DataFrame:
    """Stocks 1-2 cointegrated (a walk and 0.8 x the walk plus noise); 3-4 two free walks.

    The noise has its own seed: reusing the walk's draws would make the spread equal the
    walk's lagged step, an exact dependence that leaves Johansen's moment matrix singular.
    """
    walk = _random_walk(0)
    rng = np.random.default_rng(1)
    return pd.DataFrame({
        1: walk,
        2: 0.8 * walk + rng.normal(0.0, 1.0, len(walk)),
        3: _random_walk(4),
        4: _random_walk(5),
    })


def test_cointegration_two_way_keeps_the_cointegrated_pair_only():
    """Both directions reject for the built pair; the free walks fail in both."""
    candidates = _pairs([(1, 2, 0.10), (3, 4, 0.05)])
    out = selection.cointegration_two_way(_cointegrated_panel(), _context(candidates))
    assert out[["permno_1", "permno_2"]].values.tolist() == [[1, 2]]
    assert out["rank"].tolist() == [1]


def test_cointegration_two_way_needs_both_directions(monkeypatch):
    """A pair that passes only with permno_1 as the dependent variable is dropped."""
    def fake_pvalues(prices, pairs):
        # Pair (1, 2) passes forward only; pair (3, 4) passes both ways.
        out = []
        for first, second in zip(pairs["permno_1"], pairs["permno_2"]):
            if {first, second} == {1, 2}:
                out.append(0.01 if first == 1 else 0.40)
            else:
                out.append(0.02)
        return np.array(out)

    monkeypatch.setattr(selection, "engle_granger_pvalues", fake_pvalues)
    candidates = _pairs([(1, 2, 0.10), (3, 4, 0.20)])
    out = selection.cointegration_two_way(None, _context(candidates), pvalue=0.05)
    assert out[["permno_1", "permno_2"]].values.tolist() == [[3, 4]]
    one_way = selection.cointegration(None, _context(candidates), pvalue=0.05)
    assert one_way[["permno_1", "permno_2"]].values.tolist() == [[1, 2], [3, 4]]


def test_johansen_separates_a_cointegrated_pair_from_free_walks():
    """The trace statistic clears the 5% critical value only for the built pair."""
    prices = _cointegrated_panel()
    stats, critical = selection.johansen_trace(prices, _pairs([(1, 2, 0.1), (3, 4, 0.2)]))
    assert stats[0] > critical[0]
    assert stats[1] < critical[1]
    assert critical[0] == pytest.approx(15.4943, abs=1e-3)  # Osterwald-Lenum, 2 vars, 5%


def test_johansen_does_not_depend_on_which_leg_is_first():
    """Unlike Engle-Granger, swapping the legs leaves the trace statistic unchanged."""
    prices = _cointegrated_panel()
    forward, _ = selection.johansen_trace(prices, _pairs([(1, 2, 0.1)]))
    reverse, _ = selection.johansen_trace(prices, _pairs([(2, 1, 0.1)]))
    assert forward[0] == pytest.approx(reverse[0], rel=1e-9)


def test_johansen_selection_filters_the_pool_in_distance_order():
    """The rule keeps the cointegrated pair, drops the free walks, and never adds pairs."""
    candidates = _pairs([(1, 2, 0.10), (3, 4, 0.05)])
    out = selection.johansen(_cointegrated_panel(), _context(candidates))
    assert out[["permno_1", "permno_2"]].values.tolist() == [[1, 2]]
    assert list(out.columns) == list(runner.PAIR_COLUMNS)
    assert selection.johansen(_cointegrated_panel(), _context(candidates), candidates=0).empty


def test_johansen_never_keeps_a_constant_leg_and_refuses_untabulated_levels():
    """A leg that never moves gives no statistic; only 10%, 5% and 1% are tabulated."""
    prices = _cointegrated_panel().assign(**{"5": 100.0}).rename(columns={"5": 5})
    stats, _ = selection.johansen_trace(prices, _pairs([(1, 5, 0.1)]))
    assert np.isnan(stats[0])
    with pytest.raises(ValueError, match="critical values"):
        selection.johansen_trace(prices, _pairs([(1, 2, 0.1)]), significance=0.02)


# --------------------------------------------------------------------------------------
# Correlation
# --------------------------------------------------------------------------------------
def _prices_from_returns(returns: pd.DataFrame) -> pd.DataFrame:
    """Normalized prices whose row-0 value is 1 and whose later rows compound ``returns``."""
    from project.features import normalized_prices

    return normalized_prices(returns)


def _factor_returns(seed: int = 0, days: int = 253) -> pd.DataFrame:
    """Two pairs driven by two factors: 1-2 tightly, 3-4 tightly, little across pairs."""
    rng = np.random.default_rng(seed)
    first, second = rng.normal(0, 0.01, days), rng.normal(0, 0.01, days)
    noise = lambda: rng.normal(0, 0.002, days)
    return pd.DataFrame({1: first + noise(), 2: first + noise(),
                         3: second + noise(), 4: second + noise()})


def test_correlation_pairs_each_stock_with_its_most_correlated_partner():
    """The pair set is the unique mutual best matches, highest correlation first."""
    prices = _prices_from_returns(_factor_returns())
    out = selection.correlation_pairs(prices)
    assert sorted(map(tuple, out[["permno_1", "permno_2"]].values.tolist())) == [(1, 2), (3, 4)]
    assert out["rank"].tolist() == [1, 2]
    assert out["correlation"].is_monotonic_decreasing
    assert (out["correlation"] > 0.9).all()


def test_correlation_matches_a_brute_force_pearson_matrix():
    """On a random panel, every stock's partner is the argmax of pandas' correlation."""
    rng = np.random.default_rng(7)
    common = rng.normal(0, 0.01, (253, 1))
    returns = pd.DataFrame(common * rng.uniform(0, 1, 30) + rng.normal(0, 0.01, (253, 30)),
                           columns=range(101, 131))
    prices = _prices_from_returns(returns)
    out = selection.correlation_pairs(prices, block_columns=7)
    corr = prices.pct_change().iloc[1:].corr().to_numpy()
    np.fill_diagonal(corr, -np.inf)
    best = {int(prices.columns[i]): int(prices.columns[corr[i].argmax()])
            for i in range(len(prices.columns))}
    expected = {tuple(sorted(pair)) for pair in best.items()}
    got = set(map(tuple, out[["permno_1", "permno_2"]].values.tolist()))
    assert got == expected
    for row in out.itertuples(index=False):
        i = list(prices.columns).index(row.permno_1)
        j = list(prices.columns).index(row.permno_2)
        assert row.correlation == pytest.approx(corr[i, j], abs=1e-12)


def test_correlation_ranking_differs_from_distance():
    """High correlation with unequal volatility drifts apart in price: far by distance,
    first by correlation."""
    rng = np.random.default_rng(3)
    factor = rng.normal(0.002, 0.02, 253)
    quiet = rng.normal(0, 0.003, 253)
    returns = pd.DataFrame({
        1: factor, 2: 3.0 * factor + rng.normal(0, 0.001, 253),  # corr ~1, prices diverge
        3: quiet + rng.normal(0, 0.003, 253), 4: quiet + rng.normal(0, 0.003, 253),
    })
    prices = _prices_from_returns(returns)
    by_corr = selection.correlation_pairs(prices)
    by_distance = selection.select_pairs(prices)
    assert by_corr[["permno_1", "permno_2"]].iloc[0].tolist() == [1, 2]
    assert by_distance[["permno_1", "permno_2"]].iloc[0].tolist() == [3, 4]


def test_correlation_distance_and_sigma_follow_the_paper():
    """``distance`` is the pair's SSD and ``sigma`` the RMS spread, as select_pairs records."""
    prices = _prices_from_returns(_factor_returns())
    row = selection.correlation_pairs(prices).iloc[0]
    spread = prices[row["permno_1"]] - prices[row["permno_2"]]
    assert row["distance"] == pytest.approx(float((spread ** 2).sum()))
    assert row["sigma"] == pytest.approx(float(np.sqrt((spread ** 2).mean())))
    std = selection.correlation_pairs(prices, sigma="std").iloc[0]
    assert std["sigma"] == pytest.approx(float(spread.std(ddof=0)))


def test_correlation_respects_issuers_and_skips_constant_stocks():
    """Same-issuer stocks are never matched; a stock that never moves is never paired."""
    returns = _factor_returns().assign(**{"5": 0.0}).rename(columns={"5": 5})
    prices = _prices_from_returns(returns)
    out = selection.correlation_pairs(prices)
    assert 5 not in set(out["permno_1"]) | set(out["permno_2"])
    issuers = pd.Series({1: 10.0, 2: 10.0, 3: 20.0, 4: 30.0, 5: 40.0})
    barred = selection.correlation_pairs(prices, issuers)
    pairs = set(map(tuple, barred[["permno_1", "permno_2"]].values.tolist()))
    assert (1, 2) not in pairs
    assert (3, 4) in pairs


def test_correlation_selection_reads_the_context():
    """The E2 rule passes the cohort's issuers and sigma convention to the pairing."""
    prices = _prices_from_returns(_factor_returns())
    context = runner.SelectionContext(
        year=2021, month=1, end=(2021, 6), label_day=pd.DataFrame(),
        formation_returns=pd.DataFrame(), prices=prices, candidates=_pairs([]),
        issuers=pd.Series({1: 1.0, 2: 1.0}), sigma="std")
    out = selection.correlation(prices, context)
    assert (1, 2) not in set(map(tuple, out[["permno_1", "permno_2"]].values.tolist()))
    pd.testing.assert_frame_equal(
        out, selection.correlation_pairs(prices, context.issuers, "std"))


# --------------------------------------------------------------------------------------
# Agreement of the cointegration screens
# --------------------------------------------------------------------------------------
def test_cointegration_agreement_counts_overlaps_per_split():
    """Counts, overlap and Jaccard are computed per cohort, then averaged within a split."""
    eg = _pairs([(1, 2, 0.1), (3, 4, 0.2)])
    cohorts = {
        "2001-01": {"cointegration": eg, "cointegration_two_way": _pairs([(1, 2, 0.1)]),
                    "johansen": _pairs([(1, 2, 0.1), (5, 6, 0.3)])},
        "2001-02": {"cointegration": _pairs([]), "cointegration_two_way": _pairs([]),
                    "johansen": _pairs([])},
        "2010-01": {"cointegration": eg, "cointegration_two_way": eg, "johansen": eg},
    }
    splits = {"validate": ("2001-01", "2002-12"), "test": ("2003-01", "2026-03")}
    table = selection.cointegration_agreement(cohorts, splits).set_index("split")
    validate = table.loc["validate"]
    assert validate["cohorts"] == 2
    assert validate["eg_per_cohort"] == pytest.approx(1.0)
    assert validate["johansen_per_cohort"] == pytest.approx(1.0)
    assert validate["eg_and_johansen_per_cohort"] == pytest.approx(0.5)
    assert validate["mean_jaccard_eg_johansen"] == pytest.approx(1 / 3)  # empty cohort left out
    assert validate["share_eg_kept_by_two_way"] == pytest.approx(0.5)
    assert validate["share_eg_kept_by_johansen"] == pytest.approx(0.5)
    assert table.loc["test", "mean_jaccard_eg_johansen"] == pytest.approx(1.0)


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
        "methods": ["distance", "industry", "zero_crossings", "cointegration", "copula"],
        "candidates": 50,
        "cointegration_pvalue": 0.10,
        "industry_map": "data/raw/french/Siccodes49.zip",
    }
    specs = selection.method_specs(cfg=cfg)
    assert list(specs) == ["distance", "industry", "zero_crossings", "cointegration"]
    assert specs["industry"].params["candidates"] == 50
    assert specs["cointegration"].params["pvalue"] == 0.10
    assert specs["distance"].build() is selection.distance
    with pytest.raises(KeyError, match="unknown E2 method"):
        selection.method_specs(["nonsense"], cfg)


def test_method_specs_build_the_added_methods():
    """The three added rules carry the shared level and the Johansen VECM settings."""
    cfg = {"candidates": 50, "cointegration_pvalue": 0.05,
           "johansen_k_ar_diff": 2, "johansen_det_order": 0}
    specs = selection.method_specs(["correlation", "cointegration_two_way", "johansen"], cfg)
    assert specs["correlation"].build() is selection.correlation
    assert specs["cointegration_two_way"].params == {"candidates": 50, "pvalue": 0.05}
    assert specs["johansen"].params == {"candidates": 50, "significance": 0.05,
                                        "k_ar_diff": 2, "det_order": 0}
    for spec in specs.values():
        assert callable(runner.SelectionSpec.from_dict(spec.to_dict()).build())


def test_every_configured_method_is_implemented():
    """E2's and the comparison's method lists name only methods this module runs."""
    from project.extension import ext_config

    cfg = ext_config("e2")
    assert set(cfg["methods"]) <= set(selection.METHODS)
    assert cfg["cointegration_pvalue"] in selection.JOHANSEN_LEVELS
    compare = [entry for entry in ext_config()["compare"]["series"] if entry["name"] == "e2"]
    assert len(compare) == 1
    assert list(compare[0]["methods"]) == list(cfg["methods"])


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
    cfg = {"candidates": 200, "cointegration_pvalue": 0.05}
    path = tmp_path / "configs_tried.csv"
    frame = selection.write_configs_tried(
        path, cfg, ["distance", "industry", "zero_crossings", "cointegration"])
    assert set(frame["method"]) == {"distance", "industry", "zero_crossings",
                                    "cointegration"}
    assert set(frame["chosen_on"]) <= {"paper", "config"}
    assert (frame["chosen_on"] != "test").all()
    assert path.exists()


def test_configs_tried_flags_the_methods_added_after_the_test_run(tmp_path):
    """The added methods are logged with their parameters and flagged as added later."""
    cfg = {"candidates": 200, "cointegration_pvalue": 0.05,
           "johansen_k_ar_diff": 1, "johansen_det_order": 0}
    frame = selection.write_configs_tried(
        tmp_path / "configs_tried.csv", cfg,
        ["distance", "cointegration", "correlation", "cointegration_two_way", "johansen"])
    flagged = frame.groupby("method")["added_after_test"].all()
    assert not flagged["distance"] and not flagged["cointegration"]
    assert flagged["correlation"] and flagged["cointegration_two_way"] and flagged["johansen"]
    johansen = frame[frame["method"] == "johansen"].set_index("parameter")["value"]
    assert johansen["johansen_k_ar_diff"] == 1
    assert johansen["significance"] == 0.05


def test_johansen_factory_refuses_untabulated_significance_level():
    """coint_johansen tabulates 10%, 5% and 1% only; invalid levels fail at spec build."""
    for valid in (0.10, 0.05, 0.01):
        assert callable(selection.johansen_factory(significance=valid))
    with pytest.raises(ValueError, match="Johansen critical values"):
        selection.johansen_factory(significance=0.025)
