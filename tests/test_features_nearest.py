"""Bit-identity tests for the blocked nearest-neighbour selection (issue #195).

``_nearest_neighbours`` forms the distance rows in blocks and reuses one buffer
instead of allocating four n x n temporaries. These tests pin that optimisation
to the arithmetic it replaced, entry for entry:

* the reference below is the pre-optimisation implementation (a fresh
  ``D = sq_i + sq_j - 2 gram`` block, four million cells per block);
* ``ssd_matrix`` is an independent oracle: the same distances computed as one
  full matrix, whose per-row minimum and argmin are what the blocked version
  must reproduce;
* ``select_pairs`` must return exactly the frame it returns when the reference
  feeds its post-processing.

No data files are read: the cohorts are synthetic but have the real shape
(hundreds of stocks, a year of daily prices, share classes and missing ids).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from project import features
from project.features import (
    _nearest_neighbours,
    select_pairs,
    ssd_matrix,
)


def reference_nearest(prices, issuers, block_cells=4_000_000):
    """The pre-#195 implementation, kept here as the arithmetic's definition."""
    A = np.asarray(prices, dtype=np.float64)
    n = A.shape[1]
    sq = np.einsum("ij,ij->j", A, A)
    gram = A.T @ A
    ids = None
    if issuers is not None:
        ids = issuers.reindex(prices.columns).to_numpy(dtype=float)
        barred = ~np.isnan(ids)
    nearest = np.empty(n, dtype=np.int64)
    distance = np.empty(n, dtype=float)
    block = max(1, min(n, int(block_cells) // n))
    for start in range(0, n, block):
        stop = min(n, start + block)
        D = sq[start:stop, None] + sq[None, :]
        D -= 2.0 * gram[start:stop, :]
        np.maximum(D, 0.0, out=D)
        rows = np.arange(stop - start)
        D[rows, rows + start] = np.inf
        if ids is not None:
            group = ids[start:stop]
            same = (group[:, None] == ids[None, :]) & barred[start:stop, None]
            D[same] = np.inf
        chosen = np.argmin(D, axis=1)
        nearest[start:stop] = chosen
        distance[start:stop] = D[rows, chosen]
    return nearest, distance


def cohort(seed: int, n: int = 700, days: int = 150, duplicate_issuers: bool = True):
    """A synthetic formation window shaped like a real cohort."""
    rng = np.random.default_rng(seed)
    prices = pd.DataFrame(
        rng.normal(1.0, 0.05, size=(days, n)).cumprod(axis=0),
        columns=np.arange(10_000, 10_000 + n),
    )
    if not duplicate_issuers:
        return prices, pd.Series(np.arange(n, dtype=float), index=prices.columns)
    # One id per stock, but share classes share an id, and some ids are missing.
    ids = np.arange(n, dtype=float)
    share_class = np.arange(1, n, 17)
    ids[share_class] = ids[share_class - 1]  # pairs of share classes
    ids[3::23] = np.nan
    return prices, pd.Series(ids, index=prices.columns)


def assert_identical(got, expected):
    assert np.array_equal(got[0], expected[0]), "nearest differs"
    assert np.array_equal(got[1], expected[1]), "distance differs"


def test_blocked_nearest_is_bit_identical_to_the_reference():
    prices, issuers = cohort(0)
    assert_identical(_nearest_neighbours(prices, issuers), reference_nearest(prices, issuers))


def test_blocked_nearest_without_issuers_is_bit_identical():
    prices, _ = cohort(1, n=513, days=90, duplicate_issuers=False)
    assert_identical(_nearest_neighbours(prices, None), reference_nearest(prices, None))


def test_block_size_does_not_change_a_single_bit():
    prices, issuers = cohort(2, n=300, days=60)
    expected = reference_nearest(prices, issuers)
    for block_cells in (1, 2, 7, 300, 1_000, 10_000_000):
        assert_identical(
            _nearest_neighbours(prices, issuers, block_cells=block_cells), expected)


def test_nearest_matches_the_full_distance_matrix():
    """``ssd_matrix`` is an independent oracle for both returned arrays."""
    prices, issuers = cohort(3, n=120, days=40)
    for ids in (None, issuers):
        D = ssd_matrix(prices, ids)
        rows = np.arange(len(D))
        chosen = np.argmin(D, axis=1)
        expected = (chosen.astype(np.int64), D[rows, chosen])
        assert_identical(_nearest_neighbours(prices, ids), expected)


def test_ties_keep_the_first_column():
    """Two identical stocks: both name the earlier column, as argmin does."""
    prices = pd.DataFrame(
        {1: [1.0, 1.1, 1.2], 2: [1.0, 1.1, 1.2], 3: [9.0, 9.0, 9.0]},
    )
    nearest, distance = _nearest_neighbours(prices, None)
    assert nearest.tolist() == [1, 0, 0]
    assert distance.tolist() == [0.0, 0.0, pytest.approx(distance[2])]


def test_same_issuer_and_diagonal_are_barred():
    prices, issuers = cohort(4, n=60, days=30)
    nearest, distance = _nearest_neighbours(prices, issuers)
    ids = issuers.reindex(prices.columns).to_numpy(dtype=float)
    for i in range(len(nearest)):
        assert nearest[i] != i
        if not np.isnan(ids[i]):
            assert ids[nearest[i]] != ids[i]
        assert distance[i] == np.inf or np.isfinite(distance[i])


def test_a_stock_with_no_admissible_partner_is_left_unpaired():
    prices = pd.DataFrame({1: [1.0, 1.1], 2: [2.0, 2.2]})
    nearest, distance = _nearest_neighbours(prices, pd.Series({1: 5, 2: 5}))
    assert nearest.tolist() == [0, 0]
    assert np.isinf(distance).all()


def test_select_pairs_is_identical_when_fed_the_reference_arrays(monkeypatch):
    prices, issuers = cohort(5, n=400, days=80)
    expected = select_pairs(prices, issuers)
    monkeypatch.setattr(features, "_nearest_neighbours", reference_nearest)
    pd.testing.assert_frame_equal(select_pairs(prices, issuers), expected, check_exact=True)


def test_select_pairs_pairs_and_ranks_the_oracle_distances():
    prices, issuers = cohort(6, n=90, days=25)
    pairs = select_pairs(prices, issuers)
    D = ssd_matrix(prices, issuers)
    rows = np.arange(len(D))
    chosen = np.argmin(D, axis=1)
    dist = D[rows, chosen]
    permnos = np.asarray(prices.columns, dtype=np.int64)
    lo = np.minimum(permnos, permnos[chosen])
    hi = np.maximum(permnos, permnos[chosen])
    ok = np.isfinite(dist)
    order = np.lexsort((rows[ok], hi[ok], lo[ok]))
    lo, hi, dist = lo[ok][order], hi[ok][order], dist[ok][order]
    first = np.ones(len(lo), dtype=bool)
    first[1:] = (lo[1:] != lo[:-1]) | (hi[1:] != hi[:-1])
    lo, hi, dist = lo[first], hi[first], dist[first]
    ranked = np.lexsort((hi, lo, dist))
    assert pairs["permno_1"].tolist() == lo[ranked].tolist()
    assert pairs["permno_2"].tolist() == hi[ranked].tolist()
    assert pairs["distance"].tolist() == dist[ranked].tolist()


def test_a_strided_frame_matches_the_reference_on_the_same_layout():
    """A column slice is a non-contiguous view; the arithmetic follows the view."""
    prices, issuers = cohort(12, n=120, days=30)
    strided = prices.iloc[:, ::2]
    ids = issuers.reindex(strided.columns)
    assert_identical(_nearest_neighbours(strided, ids),
                     reference_nearest(strided, ids))


def test_empty_and_single_stock_windows():
    empty = pd.DataFrame(np.empty((0, 0)))
    nearest, distance = _nearest_neighbours(empty, None)
    assert nearest.shape == (0,) and distance.shape == (0,)
    one = pd.DataFrame({7: [1.0, 1.1]})
    nearest, distance = _nearest_neighbours(one, None)
    assert nearest.tolist() == [0] and np.isinf(distance).all()


def test_no_rows_raises():
    with pytest.raises(ValueError, match="no rows"):
        _nearest_neighbours(pd.DataFrame(columns=[1, 2], dtype=float), None)
