"""Tests for the fast feature path (``project.extension.ml_features``).

Two per-cohort costs dominated the E3 feature build: the Engle-Granger test of every
candidate pair (``statsmodels.coint``, whose four SVDs per candidate lag were most of the
stage's Python time) and re-reading the 40 MB Amihud table for every cohort.
:func:`project.extension.ml_features._engle_granger` computes the same test with one SVD per
lag, and the Amihud table read is memoised per process.  These tests pin the properties that
make the speed-up safe: the Engle-Granger statistic and p-value are bit-identical to
``statsmodels.coint``, and the memoised table is the table the cache holds.
"""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
import pytest
from statsmodels.tools.sm_exceptions import MissingDataError
from statsmodels.tsa.stattools import coint

from project.extension import ml_features


def _prices(seed=0, n=260):
    """Two random walks and a collinear copy, as a prices frame."""
    rng = np.random.default_rng(seed)
    steps = rng.normal(0.0, 0.02, (n, 3))
    levels = 20.0 * np.exp(np.cumsum(steps, axis=0))
    levels[:, 2] = 2.0 * levels[:, 0] + 0.01 * rng.normal(size=n)
    return pd.DataFrame(levels, columns=[10001, 10002, 10003])


@pytest.mark.parametrize("seed", [0, 1, 2, 3])
def test_the_fast_engle_granger_is_bit_identical_to_coint(seed):
    """Statistic and p-value equal ``coint(trend="c", autolag="aic")`` exactly."""
    prices = _prices(seed)
    for left, right in ((10001, 10002), (10002, 10001), (10001, 10003)):
        expected = coint(prices[left].to_numpy(), prices[right].to_numpy(),
                         trend="c", autolag="aic")
        statistic, pvalue = ml_features._engle_granger(prices[left].to_numpy(),
                                                       prices[right].to_numpy())
        assert statistic == expected[0]
        assert pvalue == expected[1]


def test_the_fast_engle_granger_matches_coint_on_a_constant_series():
    """A constant series is rejected exactly as ``coint`` rejects it."""
    constant = np.full(200, 12.5)
    walk = _prices(4)[10001].to_numpy()
    with pytest.raises(ValueError):
        ml_features._engle_granger(constant, walk)
    with pytest.raises(ValueError):
        coint(constant, walk, trend="c", autolag="aic")


def test_the_fast_engle_granger_rejects_non_finite_inputs_like_coint():
    """NaN in the second series raises the same error type as ``coint``."""
    walk = _prices(5)[10001].to_numpy()
    second = _prices(5)[10002].to_numpy().copy()
    second[3] = np.nan
    with pytest.raises(MissingDataError):
        ml_features._engle_granger(walk, second)
    with pytest.raises(MissingDataError):
        coint(walk, second, trend="c", autolag="aic")


def test_engle_granger_fills_an_untestable_pair_with_nan_and_one(monkeypatch):
    """A pair the test refuses keeps the placeholder the features document."""
    prices = _prices(6)
    pairs = pd.DataFrame({"permno_1": [10001], "permno_2": [10002]})

    def refuse(first, second):
        raise ValueError("Invalid input, x is constant")

    monkeypatch.setattr(ml_features, "_engle_granger", refuse)
    statistics, pvalues = ml_features.engle_granger(prices, pairs)
    assert np.isnan(statistics[0])
    assert pvalues[0] == 1.0


@pytest.mark.parametrize("first", [np.full(120, 7.0), np.linspace(1.0, 2.0, 120)])
def test_a_constant_regressor_matches_coint(first):
    """``coint`` adds no constant to a constant regressor (``has_constant="skip"``): same here.

    With both columns in the design the regression is rank deficient and its rounding
    differs across BLAS builds (it failed on x86 CI only), so the reimplementation must
    take the library's branch, not merely land on the same answer on one machine.
    """
    second = np.full(120, 7.0)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            expected = coint(first, second, trend="c", autolag="aic")[:2]
        except ValueError as exc:
            with pytest.raises(ValueError, match=str(exc)):
                ml_features._engle_granger(first, second)
            return
        statistic, pvalue = ml_features._engle_granger(first, second)
    assert (statistic, pvalue) == (float(expected[0]), float(expected[1]))


def test_engle_granger_follows_coint_on_two_constant_series():
    """Two constant series: the features record whatever ``coint`` decides on this machine.

    ``coint``'s R-squared is 0/0 here, so the library itself takes the collinearity branch
    (statistic -inf, p-value 0) on one BLAS build and raises "x is constant" on another
    (the placeholder: statistic NaN, p-value 1). The invariant is equality with the library
    on the same machine, not a fixed answer.
    """
    prices = pd.DataFrame({10001: np.full(120, 7.0), 10002: np.full(120, 7.0)})
    pairs = pd.DataFrame({"permno_1": [10001], "permno_2": [10002]})
    statistics, pvalues = ml_features.engle_granger(prices, pairs)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            statistic, pvalue = coint(prices[10001], prices[10002], trend="c", autolag="aic")[:2]
        except ValueError:
            statistic, pvalue = np.nan, 1.0
    expected_statistic = statistic if np.isfinite(statistic) else np.nan
    assert np.array_equal(statistics, [expected_statistic], equal_nan=True)
    assert pvalues[0] == pvalue


def _write_raw(directory, ret):
    directory.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({
        "permno": [10001, 10001, 10002],
        "dlycaldt": pd.to_datetime(["2001-01-02", "2001-01-03", "2001-01-02"]),
        "dlyprc": [10.0, 12.0, 5.0],
        "dlyvol": [100.0, 100.0, 200.0],
        "dlyret": [ret, -0.02, 0.03],
    }).to_parquet(directory / "2001.parquet", index=False)


def test_the_cached_amihud_table_is_read_once(tmp_path, monkeypatch, capsys):
    """``amihud_monthly`` returns the same table without re-reading the parquet."""
    raw = tmp_path / "raw"
    _write_raw(raw, 0.01)
    monkeypatch.setattr(ml_features, "RAW_DAILY_DIR", raw)
    monkeypatch.setattr(ml_features, "_amihud_cache_path",
                        lambda: tmp_path / "cache" / "amihud_monthly.parquet")
    ml_features._read_amihud_table.cache_clear()
    first = ml_features.amihud_monthly()
    capsys.readouterr()
    second = ml_features.amihud_monthly()
    assert "rebuilding" not in capsys.readouterr().out
    pd.testing.assert_frame_equal(first, second, check_exact=True)
    assert ml_features._read_amihud_table.cache_info().misses == 1
