"""Tests for the fast copula-fitting path (``project.extension.copula``).

The E2 build fits five copula families to ~200 pairs in each of 753 cohorts, and almost all
of that time was ``scipy`` work that did not depend on the parameters: the clipped inputs,
the normal scores and, for the t copula, the ``stdtrit`` transforms of the pseudo-observations.
:func:`project.extension.copula._density_evaluator` prepares those once per pair and then
evaluates the same expression per candidate parameter; ``_fit_family`` uses it.  The point of
these tests is that the speed-up is invisible in the output: every log density, every fitted
parameter and every trade decision must be bit-identical to the straightforward version.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from project.extension import copula as cop
from project.extension.copula import (
    FAMILIES,
    _density_evaluator,
    _fit_pairs_with_marginals,
    _log_density,
    empirical_marginals,
    fit_copula,
    fit_pairs,
)

#: One plausible parameter tuple per family, plus the bounds' interior.
PARAMETERS = {
    "gaussian": [(0.0,), (0.5,), (-0.75,), (0.999,)],
    "student_t": [(0.0, 4.0), (0.4, 2.5), (-0.6, 30.0), (0.9, 100.0)],
    "clayton": [(0.5,), (3.0,), (12.0,), (1e-4,)],
    "gumbel": [(1.5,), (3.0,), (10.0,), (1.0001,)],
    "frank": [(-8.0,), (-1.0,), (2.0,), (15.0,)],
}


def _sample(n=120, seed=0):
    """Two pseudo-observation vectors, including ties and the clipped tails."""
    rng = np.random.default_rng(seed)
    u = np.concatenate((rng.uniform(0.0, 1.0, n - 4), [0.0, 1.0, 0.25, 0.25]))
    v = np.concatenate((rng.uniform(0.0, 1.0, n - 4), [0.0, 1.0, 0.25, 0.25]))
    return u, v


@pytest.mark.parametrize("family", FAMILIES)
def test_the_fast_density_is_bit_identical_to_the_reference(family):
    """``_density_evaluator`` reproduces ``_log_density`` exactly, for every family."""
    u, v = _sample()
    density = _density_evaluator(family, u, v)
    for params in PARAMETERS[family]:
        expected = _log_density(family, u, v, params)
        actual = density(params)
        assert actual.shape == expected.shape
        assert np.array_equal(actual, expected, equal_nan=True), (family, params)


def test_the_fast_density_clips_the_inputs_once():
    """Inputs outside ``(0, 1)`` are clipped exactly as ``_log_density`` clips them."""
    rng = np.random.default_rng(7)
    u = rng.uniform(-0.5, 1.5, 64)
    v = rng.uniform(-0.5, 1.5, 64)
    for family in FAMILIES:
        density = _density_evaluator(family, u, v)
        params = PARAMETERS[family][1]
        assert np.array_equal(density(params), _log_density(family, u, v, params),
                              equal_nan=True)


def _formation(seed=1, n_days=260, n_legs=6):
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2000-01-03", periods=n_days)
    returns = pd.DataFrame(rng.normal(0.0, 0.02, (n_days, n_legs)), index=dates,
                           columns=[10001 + i for i in range(n_legs)])
    prices = (1.0 + returns).cumprod()
    return returns, prices


def test_fit_pairs_matches_fit_copula_pair_by_pair():
    """The batched fit is the same fit as ``fit_copula`` on each pair's pseudo-observations."""
    returns, _ = _formation()
    pairs = pd.DataFrame({
        "rank": [1, 2, 3],
        "permno_1": [10001, 10003, 10005],
        "permno_2": [10002, 10004, 10006],
    })
    marginals, fits = _fit_pairs_with_marginals(pairs, returns)
    assert set(marginals) == {10001, 10002, 10003, 10004, 10005, 10006}
    for row in pairs.itertuples():
        first = returns[int(row.permno_1)].to_numpy()
        second = returns[int(row.permno_2)].to_numpy()
        ok = np.isfinite(first) & np.isfinite(second)
        expected = fit_copula(marginals[int(row.permno_1)].cdf(first[ok]),
                              marginals[int(row.permno_2)].cdf(second[ok]))
        actual = fits[int(row.rank)]
        assert actual.family == expected.family
        assert actual.params == expected.params
        assert actual.loglik == expected.loglik
        assert actual.n == expected.n


def test_fit_pairs_is_the_marginals_free_wrapper():
    """``fit_pairs`` returns exactly the fits ``_fit_pairs_with_marginals`` builds."""
    returns, _ = _formation(seed=2)
    pairs = pd.DataFrame({"rank": [4, 5], "permno_1": [10001, 10003],
                          "permno_2": [10002, 10004]})
    assert fit_pairs(pairs, returns) == _fit_pairs_with_marginals(pairs, returns)[1]


def test_fit_pairs_can_hand_back_the_marginals_it_built():
    """``marginals_out`` receives the same marginals without a second ranking pass."""
    returns, _ = _formation(seed=6)
    pairs = pd.DataFrame({"rank": [1], "permno_1": [10001], "permno_2": [10002]})
    marginals: dict = {}
    fits = fit_pairs(pairs, returns, marginals_out=marginals)
    expected_marginals, expected_fits = _fit_pairs_with_marginals(pairs, returns)
    assert fits == expected_fits
    assert set(marginals) == set(expected_marginals)
    for permno, marginal in marginals.items():
        assert np.array_equal(marginal.values, expected_marginals[permno].values)
        assert np.array_equal(marginal.knots, expected_marginals[permno].knots)


def test_empirical_marginals_match_the_average_rank_definition():
    """The one-pass marginal is the average-rank empirical CDF, ties included."""
    returns, _ = _formation(seed=3)
    returns.iloc[0, 0] = returns.iloc[1, 0]  # a tie
    marginals = empirical_marginals(returns, [10001, 10002])
    values = returns[10001].to_numpy()
    expected = np.array([(np.sum(values < x) + 0.5 * (np.sum(values == x) + 1)) / (len(values) + 1)
                         for x in values])
    assert np.array_equal(marginals[10001].cdf(values), expected)


def test_the_marginals_of_the_hook_are_the_ones_the_fit_used():
    """The marginals ``_fit_pairs_with_marginals`` returns are exactly ``empirical_marginals``."""
    returns, _ = _formation(seed=4)
    pairs = pd.DataFrame({"rank": [1], "permno_1": [10001], "permno_2": [10002]})
    marginals, _ = _fit_pairs_with_marginals(pairs, returns)
    expected = empirical_marginals(returns, [10001, 10002])
    for permno in (10001, 10002):
        assert marginals[permno].n == expected[permno].n
        assert np.array_equal(marginals[permno].values, expected[permno].values)
        assert np.array_equal(marginals[permno].knots, expected[permno].knots)


def test_a_simulated_cohort_is_unchanged_by_the_reused_marginals():
    """Passing the hook's marginals into ``_simulate`` changes no trade."""
    returns, _prices = _formation(seed=5)
    pairs = pd.DataFrame({"rank": [1, 2], "permno_1": [10001, 10003],
                          "permno_2": [10002, 10004]})
    trade_returns = returns.iloc[-60:]
    terminal = pd.DataFrame(False, index=trade_returns.index, columns=trade_returns.columns)
    fits = fit_pairs(pairs, returns)
    marginals = empirical_marginals(returns, [10001, 10002, 10003, 10004])
    without = cop._simulate(pairs, returns, trade_returns, terminal, wait=0, fits=fits)
    with_marginals = cop._simulate(pairs, returns, trade_returns, terminal, wait=0, fits=fits,
                                   marginals=marginals)
    pd.testing.assert_frame_equal(without.trades, with_marginals.trades, check_exact=True)
    pd.testing.assert_frame_equal(without.pair_returns, with_marginals.pair_returns,
                                  check_exact=True)
    pd.testing.assert_series_equal(without.opened, with_marginals.opened)
