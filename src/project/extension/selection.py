"""E2: refined pair selection (proposal section 7).

Eight methods run through the shared cohort runner
(:mod:`project.extension.runner`), so the simulation is the replication engine's in every
case and only the pair ranking or the trading rule changes:

===================== ===================================================================
method                rule
===================== ===================================================================
distance              the paper's exhaustive minimum-distance pairing (``select_pairs``)
industry              from the top ``candidates`` distance pairs, keep the two legs
                      sharing a Fama-French 49 industry, rank by distance
zero_crossings        from the top ``candidates`` distance pairs, rank by the number of
                      zero crossings of the formation spread, most first; ties by
                      smaller distance
cointegration         from the top ``candidates`` distance pairs, keep the Engle-Granger
                      pairs with an ADF p-value below ``cointegration_pvalue``, rank by
                      distance
copula                the top ``candidates`` distance pairs, ranked by distance, traded by
                      the copula rule of Rad, Low and Faff (2016) instead of the
                      two-sigma rule
correlation           the paper's exhaustive pairing with return correlation in place of
                      distance: each stock is matched with the stock whose formation
                      daily returns correlate most with its own, pairs ranked by that
                      correlation, highest first
cointegration_two_way ``cointegration`` with the Engle-Granger test run in both
                      directions; a pair is kept only when both p-values are below
                      ``cointegration_pvalue``
johansen              from the top ``candidates`` distance pairs, keep the pairs whose
                      Johansen trace test rejects "no cointegrating relation" at
                      ``cointegration_pvalue``, rank by distance
===================== ===================================================================

``correlation``, ``cointegration_two_way`` and ``johansen`` were added on 2026-12-06,
after the locked test split had first been run with the other five.  Their rules are
fixed in the config like the others, and ``configs_tried.csv`` records the order.

``copula`` is a *trading* rule rather than a pair ranking, so it trades the distance
method's top pairs through ``project.extension.copula:simulate_hook``.  One
``run_period`` call applies one simulate hook to all its selections, so ``main`` runs the
four selection rules in one call and ``copula`` in a second call, under the same cache
name and with its own selection directory.  A cache stamped with one rule is never
resumed under the other.

The config values are fixed rules, not tuned here.  ``main`` logs every configuration it
runs to ``results/extension/e2/tables/configs_tried.csv``; nothing is chosen on the locked
test months.  The copula families, empirical marginals and 0.5/0.0 thresholds are the
fixed Rad-Low-Faff reading, logged as ``chosen_on = config``.

Usage::

    python scripts/04_extend.py e2 [--methods distance,industry,...] [--start 1963-07]
        [--end 2026-03] [--workers N] [--cache-name e2] [--no-run]
"""

from __future__ import annotations

import argparse
import sys
import warnings
import zipfile
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
from statsmodels.tools.sm_exceptions import MissingDataError

from project.evaluation import PORTFOLIOS, summary_stats
from project.extension import ext_config, results_dir, runner
from project.features import select_pairs
from project.paths import ROOT

#: The methods this module implements.  ``copula`` reuses the distance pairs and swaps
#: the trading rule, so it is built by :func:`copula_spec`, not by :func:`method_specs`.
METHODS: tuple[str, ...] = (
    "distance", "industry", "zero_crossings", "cointegration", "copula",
    "correlation", "cointegration_two_way", "johansen",
)

#: The methods added after the locked test split had first been run with the other five.
ADDED_AFTER_TEST: frozenset[str] = frozenset(
    {"correlation", "cointegration_two_way", "johansen"})

#: The cointegration screens of the same distance pool, for the agreement table.
COINTEGRATION_METHODS: tuple[str, ...] = ("cointegration", "cointegration_two_way", "johansen")

#: ``coint_johansen`` tabulates critical values at these levels only (columns of ``cvt``).
JOHANSEN_LEVELS: dict[float, int] = {0.10: 0, 0.05: 1, 0.01: 2}

#: The copula trading rule's import path, as the runner's ``simulate`` spec.
COPULA_SIMULATE = "project.extension.copula:simulate_hook"

#: Default location of French's SIC-to-49-industry map, committed with the repository.
DEFAULT_SICCODES = ROOT / "data" / "raw" / "french" / "Siccodes49.zip"

_HEADER = r"^\s*(\d{1,2})\s+(\S+)\s{2,}"
_RANGE = r"^\s+(\d{3,4})\s*-\s*(\d{3,4})\b"


# --------------------------------------------------------------------------------------
# Siccodes49
# --------------------------------------------------------------------------------------
def default_siccodes_path() -> Path:
    """The committed map, ``data/raw/french/Siccodes49.zip`` (no fallback)."""
    return DEFAULT_SICCODES


def industry_map_path(value=None) -> Path:
    """Resolve the configured industry map, raising when the file is missing.

    ``value`` is the configured path; a relative one resolves against ``ROOT``.
    ``None`` selects :func:`default_siccodes_path`.  A path that does not exist is
    an error naming that path, configured or default: a typo in the config must
    never silently select a different map.
    """
    path = default_siccodes_path() if value is None else Path(str(value))
    if not path.is_absolute():
        path = ROOT / path
    if not path.exists():
        raise FileNotFoundError(f"SIC map not found: {path}")
    return path


def _read_zip_text(path: Path) -> str:
    """The first text member of a French zip archive."""
    with zipfile.ZipFile(path) as archive:
        names = [name for name in archive.namelist() if not name.endswith("/")]
        if not names:
            raise ValueError(f"{path} is empty")
        raw = archive.read(names[0])
    return raw.decode("latin-1")


def parse_siccodes49(path=None) -> pd.DataFrame:
    """Parse French's ``Siccodes49.zip`` into one row per SIC range.

    The file lists 49 industries as a header line (`` 1 Agric  Agriculture``) followed by
    indented SIC ranges (``          0100-0199 Agricultural production - crops``).  Returns
    columns ``industry`` (1-49), ``industry_name`` (French's short name), ``sic_from`` and
    ``sic_to``.  CRLF line endings are handled.
    """
    import re

    path = Path(default_siccodes_path() if path is None else path)
    if not path.exists():
        raise FileNotFoundError(f"SIC map not found: {path}")
    text = _read_zip_text(path)
    header_re, range_re = re.compile(_HEADER), re.compile(_RANGE)
    rows: list[tuple[int, str, int, int]] = []
    current: tuple[int, str] | None = None
    for raw in text.splitlines():
        line = raw.rstrip("\r")
        if not line.strip():
            continue
        header = header_re.match(line)
        if header:
            current = (int(header.group(1)), header.group(2))
            continue
        span = range_re.match(line)
        if span and current is not None:
            rows.append((current[0], current[1], int(span.group(1)), int(span.group(2))))
    if not rows:
        raise ValueError(f"{path} has no SIC ranges")
    return pd.DataFrame(rows, columns=["industry", "industry_name", "sic_from", "sic_to"])


@lru_cache(maxsize=4)
def industry_codes(path=None) -> np.ndarray:
    """A 10,000-entry lookup: SIC code -> industry number, ``-1`` when unmapped."""
    table = parse_siccodes49(path)
    codes = np.full(10000, -1, dtype=np.int16)
    for row in table.itertuples(index=False):
        low, high = max(0, int(row.sic_from)), min(9999, int(row.sic_to))
        if high >= low:
            codes[low:high + 1] = int(row.industry)
    codes.flags.writeable = False
    return codes


def sic_industry(siccd, path=None) -> pd.Series:
    """Map SIC codes to French's 49 industries; ``-1`` where the code is missing/unknown."""
    codes = industry_codes(path)
    series = pd.Series(siccd)
    values = pd.to_numeric(series, errors="coerce").to_numpy(dtype=float)
    out = np.full(len(values), -1, dtype=np.int16)
    ok = np.isfinite(values) & (values >= 0) & (values < 10000)
    out[ok] = codes[values[ok].astype(np.int64)]
    return pd.Series(out, index=series.index)


# --------------------------------------------------------------------------------------
# Selections
# --------------------------------------------------------------------------------------
def _pool(context: runner.SelectionContext, candidates: int) -> pd.DataFrame:
    """The top ``candidates`` distance pairs (rank 1 = closest)."""
    return context.candidates.head(int(candidates)).copy()


def _renumber(pairs: pd.DataFrame) -> pd.DataFrame:
    """Renumber ``rank`` from 1 on a re-ranked list, keeping ``select_pairs``' columns."""
    out = pairs.loc[:, list(runner.PAIR_COLUMNS)].reset_index(drop=True).copy()
    out["rank"] = np.arange(1, len(out) + 1, dtype=np.int64)
    return out


def _empty_like(pairs: pd.DataFrame) -> pd.DataFrame:
    """An empty frame with ``select_pairs``' columns."""
    out = pairs.loc[:, list(runner.PAIR_COLUMNS)].iloc[0:0].copy()
    return out


def distance(prices: pd.DataFrame, context: runner.SelectionContext) -> pd.DataFrame:
    """The paper's ranking: the full ``select_pairs`` output (rank 1 = closest pair)."""
    if context.candidates is not None:
        return context.candidates.copy()
    return select_pairs(prices, context.issuers, context.sigma)


def distance_factory() -> Callable:
    """The spec factory for :func:`distance` (a spec's factory builds the selection)."""
    return distance


def industry(
    prices: pd.DataFrame,
    context: runner.SelectionContext,
    *,
    candidates: int = 200,
    siccodes=None,
) -> pd.DataFrame:
    """Keep pairs whose two legs share a Fama-French 49 industry; rank by distance.

    ``siccodes`` is the ``Siccodes49.zip`` path (default: the committed map; a missing
    file raises).  A leg with a missing or unmapped SIC code never matches: the pair is
    dropped, not assigned to French's "Other" industry.
    """
    pool = _pool(context, candidates)
    if pool.empty:
        return _empty_like(pool)
    mapping = sic_industry(context.label_day["siccd"], industry_map_path(siccodes))
    left = mapping.reindex(pool["permno_1"].to_numpy()).to_numpy()
    right = mapping.reindex(pool["permno_2"].to_numpy()).to_numpy()
    keep = (left == right) & (left >= 0)
    return _renumber(pool.loc[keep])


def zero_crossing_counts(prices: pd.DataFrame, pairs: pd.DataFrame) -> np.ndarray:
    """Number of zero crossings of each pair's formation spread.

    The spread is ``P_1 - P_2`` of the normalized formation prices.  A crossing is a change
    from one nonzero sign to the other; a zero is assigned to the preceding sign, so a run
    that passes through zero and out the other side counts once, and a spread that starts or
    ends at zero does not count a crossing for entering or leaving it.
    """
    matrix = np.asarray(prices, dtype=float)
    columns = {int(permno): index for index, permno in enumerate(prices.columns)}
    counts = np.zeros(len(pairs), dtype=np.int64)
    for position, (left, right) in enumerate(
            zip(pairs["permno_1"].to_numpy(), pairs["permno_2"].to_numpy())):
        spread = matrix[:, columns[int(left)]] - matrix[:, columns[int(right)]]
        counts[position] = _count_crossings(spread)
    return counts


def _count_crossings(spread: np.ndarray) -> int:
    """Crossings of one spread series (see :func:`zero_crossing_counts`)."""
    sign = np.sign(np.asarray(spread, dtype=float))
    nonzero = np.flatnonzero(sign)
    if len(nonzero) == 0:
        return 0
    sign = sign.copy()
    sign[:nonzero[0]] = sign[nonzero[0]]
    sign[nonzero[-1] + 1:] = sign[nonzero[-1]]
    filled = pd.Series(sign).replace(0.0, np.nan).ffill().to_numpy()
    return int(np.count_nonzero(np.diff(filled)))


def zero_crossings(
    prices: pd.DataFrame,
    context: runner.SelectionContext,
    *,
    candidates: int = 200,
) -> pd.DataFrame:
    """Rank the top distance pairs by zero crossings of the formation spread, most first.

    Do and Faff (2010): a pair whose spread crosses parity often is one that mean-reverts.
    Ties go to the smaller distance, then to the smaller permnos (a stable order).
    """
    pool = _pool(context, candidates)
    if pool.empty:
        return _empty_like(pool)
    counts = zero_crossing_counts(prices, pool)
    order = np.lexsort((
        pool["permno_2"].to_numpy(), pool["permno_1"].to_numpy(),
        pool["distance"].to_numpy(), -counts,
    ))
    return _renumber(pool.iloc[order])


def zero_crossings_factory(*, candidates: int = 200) -> Callable:
    """The spec factory for :func:`zero_crossings` with its options bound."""
    def select(prices: pd.DataFrame, context: runner.SelectionContext) -> pd.DataFrame:
        return zero_crossings(prices, context, candidates=candidates)
    return select


def engle_granger_pvalues(prices: pd.DataFrame, pairs: pd.DataFrame) -> np.ndarray:
    """Engle-Granger ADF p-values of each pair's formation prices (statsmodels ``coint``).

    The test regresses one leg's normalized price on the other's (constant included) and
    runs an ADF test on the residual, with the lag chosen by AIC.  The computation is
    ``project.extension.ml_features._engle_granger`` -- the one reproduction of ``coint``'s
    arithmetic in the code base (one SVD per lag, no ``OLS`` objects), checked bit for bit
    against ``coint`` there and here.  A pair whose first stage is (almost) perfect is
    collinear: ``coint`` reports p=0 for it and keeps it without a test, which
    ``_engle_granger`` does too, and a pair the test cannot run on gets p=1, so it is never
    kept.
    """
    # ml_features imports this module, so the shared test is imported on first use.
    from project.extension.ml_features import _engle_granger

    matrix = np.asarray(prices, dtype=float)
    columns = {int(permno): index for index, permno in enumerate(prices.columns)}
    out = np.ones(len(pairs), dtype=float)
    for position, (left, right) in enumerate(
            zip(pairs["permno_1"].to_numpy(), pairs["permno_2"].to_numpy())):
        try:
            _, pvalue = _engle_granger(matrix[:, columns[int(left)]],
                                       matrix[:, columns[int(right)]])
        except (ValueError, np.linalg.LinAlgError, MissingDataError):
            pvalue = 1.0
        out[position] = float(pvalue) if np.isfinite(pvalue) else 1.0
    return out


def cointegration(
    prices: pd.DataFrame,
    context: runner.SelectionContext,
    *,
    candidates: int = 200,
    pvalue: float = 0.05,
) -> pd.DataFrame:
    """Keep Engle-Granger pairs with an ADF p-value below ``pvalue``; rank by distance."""
    pool = _pool(context, candidates)
    if pool.empty:
        return _empty_like(pool)
    pvalues = engle_granger_pvalues(prices, pool)
    return _renumber(pool.loc[pvalues < float(pvalue)])


def cointegration_factory(*, candidates: int = 200, pvalue: float = 0.05) -> Callable:
    """The spec factory for :func:`cointegration` with its options bound."""
    def select(prices: pd.DataFrame, context: runner.SelectionContext) -> pd.DataFrame:
        return cointegration(prices, context, candidates=candidates, pvalue=pvalue)
    return select


def cointegration_two_way(
    prices: pd.DataFrame,
    context: runner.SelectionContext,
    *,
    candidates: int = 200,
    pvalue: float = 0.05,
) -> pd.DataFrame:
    """Keep pairs whose Engle-Granger p-value is below ``pvalue`` in both directions.

    The one-way test regresses ``permno_1`` on ``permno_2``, and that order comes from the
    permno numbers, so it is arbitrary.  The test is not symmetric in finite samples: this
    rule runs it both ways and keeps a pair only when both reject.  Distance order is kept.
    """
    pool = _pool(context, candidates)
    if pool.empty:
        return _empty_like(pool)
    forward = engle_granger_pvalues(prices, pool)
    swapped = pool.rename(columns={"permno_1": "permno_2", "permno_2": "permno_1"})
    reverse = engle_granger_pvalues(prices, swapped)
    return _renumber(pool.loc[np.maximum(forward, reverse) < float(pvalue)])


def cointegration_two_way_factory(*, candidates: int = 200, pvalue: float = 0.05) -> Callable:
    """The spec factory for :func:`cointegration_two_way` with its options bound."""
    def select(prices: pd.DataFrame, context: runner.SelectionContext) -> pd.DataFrame:
        return cointegration_two_way(prices, context, candidates=candidates, pvalue=pvalue)
    return select


def _johansen_column(significance: float) -> int:
    """The ``cvt`` column for ``significance``, refusing untabulated levels."""
    level = float(significance)
    for tabulated, column in JOHANSEN_LEVELS.items():
        if np.isclose(level, tabulated):
            return column
    raise ValueError(
        f"Johansen critical values exist at {sorted(JOHANSEN_LEVELS)} only, got {level}")


def johansen_trace(
    prices: pd.DataFrame,
    pairs: pd.DataFrame,
    *,
    significance: float = 0.05,
    k_ar_diff: int = 1,
    det_order: int = 0,
) -> tuple[np.ndarray, np.ndarray]:
    """Johansen trace statistic for "no cointegrating relation" and its critical value.

    Each pair's two normalized formation price series form a two-variable VECM
    (statsmodels ``coint_johansen``) with ``k_ar_diff`` lagged differences and a constant
    (``det_order=0``).  The statistic is the trace test of rank 0 against rank at least 1;
    the critical value is Osterwald-Lenum's at ``significance``, one of the three levels
    statsmodels tabulates.  A pair the test cannot run on (a constant leg, a singular
    system) gets a NaN statistic, which never exceeds the critical value.
    """
    from statsmodels.tsa.vector_ar.vecm import coint_johansen

    column = _johansen_column(significance)
    matrix = np.asarray(prices, dtype=float)
    columns = {int(permno): index for index, permno in enumerate(prices.columns)}
    statistics = np.full(len(pairs), np.nan)
    critical = np.full(len(pairs), np.nan)
    for position, (left, right) in enumerate(
            zip(pairs["permno_1"].to_numpy(), pairs["permno_2"].to_numpy())):
        endog = np.column_stack((matrix[:, columns[int(left)]], matrix[:, columns[int(right)]]))
        if not np.isfinite(endog).all() or (np.ptp(endog, axis=0) == 0.0).any():
            continue
        try:
            with warnings.catch_warnings():
                # The eigenvalues are real in theory; statsmodels drops a rounding-size
                # imaginary part and warns about it once per pair.
                warnings.simplefilter("ignore", np.exceptions.ComplexWarning)
                result = coint_johansen(endog, int(det_order), int(k_ar_diff))
        except (ValueError, np.linalg.LinAlgError):
            continue
        statistics[position] = float(result.lr1[0])
        critical[position] = float(result.cvt[0, column])
    return statistics, critical


def johansen(
    prices: pd.DataFrame,
    context: runner.SelectionContext,
    *,
    candidates: int = 200,
    significance: float = 0.05,
    k_ar_diff: int = 1,
    det_order: int = 0,
) -> pd.DataFrame:
    """Keep the distance pairs whose Johansen trace test rejects rank 0; rank by distance.

    Unlike Engle-Granger, the Johansen test treats the two legs symmetrically, so the
    result does not depend on which stock is called the first.
    """
    pool = _pool(context, candidates)
    if pool.empty:
        return _empty_like(pool)
    statistics, critical = johansen_trace(prices, pool, significance=significance,
                                          k_ar_diff=k_ar_diff, det_order=det_order)
    with np.errstate(invalid="ignore"):
        keep = statistics > critical
    return _renumber(pool.loc[keep])


def johansen_factory(*, candidates: int = 200, significance: float = 0.05,
                     k_ar_diff: int = 1, det_order: int = 0) -> Callable:
    """The spec factory for :func:`johansen` with its options bound."""
    _johansen_column(significance)

    def select(prices: pd.DataFrame, context: runner.SelectionContext) -> pd.DataFrame:
        return johansen(prices, context, candidates=candidates, significance=significance,
                        k_ar_diff=k_ar_diff, det_order=det_order)
    return select


def _daily_returns(prices: pd.DataFrame) -> np.ndarray:
    """The daily returns behind the normalized formation prices (row 0 is the rebasing day).

    Taken from ``prices`` rather than the raw return panel, so a missing return is the same
    "no change" the distance method sees.
    """
    matrix = np.asarray(prices, dtype=np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        returns = matrix[1:] / matrix[:-1] - 1.0
    returns[~np.isfinite(returns)] = 0.0
    return returns


def correlation_pairs(
    prices: pd.DataFrame,
    issuers: pd.Series | None = None,
    sigma: str = "rms",
    block_columns: int = 512,
) -> pd.DataFrame:
    """Exhaustive maximum-correlation pairing: :func:`select_pairs` with correlation.

    Each stock ``i`` is matched with ``j* = argmax_{j != i} corr(r_i, r_j)``, the Pearson
    correlation of the two stocks' daily formation returns.  The pair set is the unique
    unordered ``{i, j*}``, ranked by correlation, highest first, ties by
    ``(permno_1, permno_2)``.  As in :func:`select_pairs`, ``issuers`` bars a match within
    one issuer, the pair is recorded with the correlation of the first stock (in column
    order) that names it, and a stock with no admissible partner (a constant return
    series, or only same-issuer stocks) stays unpaired.

    ``distance`` and ``sigma`` are computed exactly as :func:`select_pairs` computes them
    from the pair's normalized prices, so the two-sigma trading rule is unchanged; only
    the ranking differs.  The correlation matrix is formed ``block_columns`` stocks at a
    time, so memory stays one block, not ``n x n``.

    Returns the :func:`select_pairs` columns plus ``correlation``.
    """
    columns_out = ["rank", "permno_1", "permno_2", "distance", "sigma", "correlation"]
    permnos = np.asarray(prices.columns, dtype=np.int64)
    n = len(permnos)
    if n < 2 or len(prices) < 3:
        return pd.DataFrame({name: pd.Series(dtype=float) for name in columns_out})
    returns = _daily_returns(prices)
    centred = returns - returns.mean(axis=0)
    scale = np.sqrt(np.einsum("ij,ij->j", centred, centred))
    usable = scale > 0.0
    standard = np.zeros_like(centred)
    standard[:, usable] = centred[:, usable] / scale[usable]
    ids = None
    if issuers is not None:
        ids = issuers.reindex(prices.columns).to_numpy(dtype=float)

    nearest = np.full(n, -1, dtype=np.int64)
    best = np.full(n, -np.inf)
    for start in range(0, n, int(block_columns)):
        stop = min(n, start + int(block_columns))
        block = standard[:, start:stop].T @ standard  # (block, n) correlations
        rows = np.arange(stop - start)
        block[rows, np.arange(start, stop)] = -np.inf
        block[:, ~usable] = -np.inf
        block[~usable[start:stop], :] = -np.inf
        if ids is not None:
            same = (ids[start:stop, None] == ids[None, :]) & ~np.isnan(ids[start:stop, None])
            block[same] = -np.inf
        nearest[start:stop] = np.argmax(block, axis=1)
        best[start:stop] = block[rows, nearest[start:stop]]

    rows = np.flatnonzero(np.isfinite(best))
    if len(rows) == 0:
        return pd.DataFrame({name: pd.Series(dtype=float) for name in columns_out})
    partner = nearest[rows]
    row_is_low = permnos[rows] < permnos[partner]
    lo = np.minimum(permnos[rows], permnos[partner])
    hi = np.maximum(permnos[rows], permnos[partner])
    cols_lo = np.where(row_is_low, rows, partner)
    cols_hi = np.where(row_is_low, partner, rows)
    order = np.lexsort((rows, hi, lo))
    lo, hi, corr = lo[order], hi[order], best[rows][order]
    cols_lo, cols_hi = cols_lo[order], cols_hi[order]
    first = np.ones(len(lo), dtype=bool)
    first[1:] = (lo[1:] != lo[:-1]) | (hi[1:] != hi[:-1])
    lo, hi, corr = lo[first], hi[first], corr[first]
    cols_lo, cols_hi = cols_lo[first], cols_hi[first]

    matrix = np.asarray(prices, dtype=np.float64)
    spreads = matrix[:, cols_lo] - matrix[:, cols_hi]
    distances = np.sum(spreads ** 2, axis=0)
    if sigma == "rms":
        sigmas = np.sqrt(np.mean(spreads ** 2, axis=0))
    else:
        sigmas = np.std(spreads, axis=0, ddof=0)
    pairs = pd.DataFrame({"permno_1": lo, "permno_2": hi, "distance": distances,
                          "sigma": sigmas, "correlation": corr})
    pairs = pairs.sort_values(["correlation", "permno_1", "permno_2"],
                              ascending=[False, True, True], kind="mergesort")
    pairs = pairs.reset_index(drop=True)
    pairs.insert(0, "rank", np.arange(1, len(pairs) + 1, dtype=np.int64))
    return pairs


def correlation(prices: pd.DataFrame, context: runner.SelectionContext) -> pd.DataFrame:
    """The exhaustive maximum-correlation ranking (:func:`correlation_pairs`)."""
    return correlation_pairs(prices, context.issuers, context.sigma)


def correlation_factory() -> Callable:
    """The spec factory for :func:`correlation`."""
    return correlation


def copula(
    prices: pd.DataFrame,
    context: runner.SelectionContext,
    *,
    candidates: int = 200,
) -> pd.DataFrame:
    """The top ``candidates`` distance pairs, ranked by distance, for the copula rule.

    Rad, Low and Faff (2016) keep the distance method's pair set and replace only the
    trading rule, so this selection is the paper's ranking truncated to the same
    ``candidates`` pool as the other refined methods.  The simulation itself is
    ``project.extension.copula:simulate_hook``, which the runner applies to this list.
    """
    return _renumber(_pool(context, candidates))


def copula_factory(*, candidates: int = 200) -> Callable:
    """The spec factory for :func:`copula` with its options bound."""
    def select(prices: pd.DataFrame, context: runner.SelectionContext) -> pd.DataFrame:
        return copula(prices, context, candidates=candidates)
    return select


def copula_spec(cfg: dict | None = None) -> runner.SelectionSpec:
    """The copula method's selection spec (it is run with the copula simulate hook)."""
    cfg = ext_config("e2") if cfg is None else cfg
    return runner.SelectionSpec(
        "copula", "project.extension.selection:copula_factory",
        {"candidates": int(cfg["candidates"])},
    )


def industry_factory(*, candidates: int = 200, siccodes=None) -> Callable:
    """The spec factory for :func:`industry` with its options bound."""
    def select(prices: pd.DataFrame, context: runner.SelectionContext) -> pd.DataFrame:
        return industry(prices, context, candidates=candidates, siccodes=siccodes)
    return select


# --------------------------------------------------------------------------------------
# Running E2
# --------------------------------------------------------------------------------------
def method_specs(methods=None, cfg: dict | None = None) -> dict[str, runner.SelectionSpec]:
    """The named, subprocess-rebuildable specs for the requested methods."""
    cfg = ext_config("e2") if cfg is None else cfg
    requested = list(cfg.get("methods", METHODS)) if methods is None else list(methods)
    specs: dict[str, runner.SelectionSpec] = {}
    for name in requested:
        if name == "copula":
            # A trading rule, not a pair ranking: it needs its own run_period call with
            # the copula simulate hook, so :func:`copula_spec` builds it.
            continue
        if name == "distance":
            specs[name] = runner.SelectionSpec(
                name, "project.extension.selection:distance_factory")
        elif name == "industry":
            specs[name] = runner.SelectionSpec(
                name, "project.extension.selection:industry_factory",
                {"candidates": int(cfg["candidates"]),
                 "siccodes": str(industry_map_path(cfg.get("industry_map")))},
            )
        elif name == "zero_crossings":
            specs[name] = runner.SelectionSpec(
                name, "project.extension.selection:zero_crossings_factory",
                {"candidates": int(cfg["candidates"])},
            )
        elif name == "cointegration":
            specs[name] = runner.SelectionSpec(
                name, "project.extension.selection:cointegration_factory",
                {"candidates": int(cfg["candidates"]),
                 "pvalue": float(cfg["cointegration_pvalue"])},
            )
        elif name == "correlation":
            specs[name] = runner.SelectionSpec(
                name, "project.extension.selection:correlation_factory")
        elif name == "cointegration_two_way":
            specs[name] = runner.SelectionSpec(
                name, "project.extension.selection:cointegration_two_way_factory",
                {"candidates": int(cfg["candidates"]),
                 "pvalue": float(cfg["cointegration_pvalue"])},
            )
        elif name == "johansen":
            specs[name] = runner.SelectionSpec(
                name, "project.extension.selection:johansen_factory",
                {"candidates": int(cfg["candidates"]),
                 "significance": float(cfg["cointegration_pvalue"]),
                 "k_ar_diff": int(cfg["johansen_k_ar_diff"]),
                 "det_order": int(cfg["johansen_det_order"])},
            )
        else:
            raise KeyError(f"unknown E2 method {name!r}; known: {', '.join(METHODS)}")
    return specs


def _series(frame: pd.DataFrame, wait: int, portfolio: str, capital: str) -> pd.Series:
    """One aggregated series from the shared monthly schema, indexed by month end."""
    part = frame[(frame["wait"] == wait) & (frame["portfolio"] == portfolio)
                 & (frame["capital"] == capital)]
    return pd.Series(part["monthly_return"].to_numpy(),
                     index=pd.DatetimeIndex(part["month_end"])).sort_index()


def _split_mask(months: pd.Series, low: str, high: str) -> np.ndarray:
    """Which rows of a month-keyed Series fall inside ``[low, high]`` (``YYYY-MM``)."""
    keys = months.index.strftime("%Y-%m")
    return (keys >= low) & (keys <= high)


def summarize(
    monthly: pd.DataFrame,
    summaries: pd.DataFrame,
    splits: dict,
    *,
    nw_lags: int = 6,
    portfolios=PORTFOLIOS,
    wait: int = 1,
) -> pd.DataFrame:
    """Per method, split and portfolio: mean/t of committed and employed, Sharpe, pair stats.

    The pair statistics come from the cohorts whose first trading month lies in the split:
    ``pairs_per_cohort`` is the selection's list length, ``share_opened`` the fraction of
    those pairs that open at least once, ``round_trips_per_pair`` the mean number of trades
    per opened pair (both under the one-day wait, the paper's reporting convention).
    Sharpe is the employed-capital mean over its monthly standard deviation, annualised by
    ``sqrt(12)``.
    """
    rows: list[dict] = []
    for method in sorted(monthly["method"].unique()):
        frame = monthly[monthly["method"] == method]
        for split, (low, high) in splits.items():
            for portfolio in portfolios:
                if not ((frame["portfolio"] == portfolio) & (frame["wait"] == wait)).any():
                    continue
                row: dict = {"method": method, "split": split, "portfolio": portfolio,
                             "wait": int(wait)}
                for capital in runner.CAPITALS:
                    series = _series(frame, wait, portfolio, capital)
                    if series.empty:
                        continue
                    series = series[_split_mask(series, low, high)]
                    if series.empty:
                        continue
                    stats = summary_stats(series, nw_lags)
                    row[f"mean_{capital}"] = float(stats["mean"])
                    row[f"nw_t_{capital}"] = float(stats["t_stat"])
                    row["months"] = len(series)
                    if capital == "employed":
                        deviation = float(series.std(ddof=1))
                        row["sharpe"] = (
                            float(series.mean()) / deviation * np.sqrt(12.0)
                            if deviation > 0 else float("nan"))
                if summaries.empty:
                    rows.append(row)
                    continue
                cohort_mask = summaries["cohort"].str[:7].between(low, high)
                cells = summaries[(summaries["method"] == method) & cohort_mask]
                row["cohorts"] = len(cells)
                if len(cells):
                    row["pairs_per_cohort"] = float(cells["pairs"].mean())
                    row["share_opened"] = float(cells["share_opened_w1"].mean())
                    row["round_trips_per_pair"] = float(cells["round_trips"].mean())
                rows.append(row)
    return pd.DataFrame(rows)


def differences(
    monthly: pd.DataFrame,
    splits: dict,
    *,
    nw_lags: int = 6,
    portfolios=PORTFOLIOS,
    wait: int = 1,
    baseline: str = "distance",
) -> pd.DataFrame:
    """Each method minus the baseline: mean and Newey-West t of the monthly difference.

    The two series are aligned on month, so a split with no overlapping months is skipped.
    """
    rows: list[dict] = []
    if baseline not in set(monthly["method"]):
        return pd.DataFrame(rows)
    base = monthly[monthly["method"] == baseline]
    for method in sorted(set(monthly["method"]) - {baseline}):
        frame = monthly[monthly["method"] == method]
        for split, (low, high) in splits.items():
            for portfolio in portfolios:
                for capital in runner.CAPITALS:
                    left = _series(frame, wait, portfolio, capital)
                    right = _series(base, wait, portfolio, capital)
                    if left.empty or right.empty:
                        continue
                    joined = pd.concat([left, right], axis=1, join="inner").dropna()
                    joined = joined[_split_mask(joined, low, high)]
                    if joined.empty:
                        continue
                    diff = joined.iloc[:, 0] - joined.iloc[:, 1]
                    stats = summary_stats(diff, nw_lags)
                    rows.append({
                        "method": method, "baseline": baseline, "split": split,
                        "portfolio": portfolio, "capital": capital, "wait": int(wait),
                        "months": len(diff), "mean_diff": float(stats["mean"]),
                        "nw_t_diff": float(stats["t_stat"]),
                    })
    return pd.DataFrame(rows)


def write_configs_tried(path: Path, cfg: dict, methods) -> pd.DataFrame:
    """Log every configuration this run used (no value was chosen on the test months)."""
    rows = []
    for method in methods:
        if method == "distance":
            rows.append({"method": method, "parameter": "none", "value": "",
                         "chosen_on": "paper", "note": "the paper's distance ranking"})
        elif method == "industry" or method == "zero_crossings":
            rows.append({"method": method, "parameter": "candidates",
                         "value": int(cfg["candidates"]), "chosen_on": "config",
                         "note": "fixed rule; no alternative tried"})
        elif method == "cointegration":
            rows.append({"method": method, "parameter": "candidates",
                         "value": int(cfg["candidates"]), "chosen_on": "config",
                         "note": "fixed rule; no alternative tried"})
            rows.append({"method": method, "parameter": "cointegration_pvalue",
                         "value": float(cfg["cointegration_pvalue"]), "chosen_on": "config",
                         "note": "fixed rule; no alternative tried"})
        elif method == "copula":
            copula_cfg = cfg.get("copula") or {}
            rows.append({"method": method, "parameter": "candidates",
                         "value": int(cfg["candidates"]), "chosen_on": "config",
                         "note": "the distance method's top pairs; no alternative tried"})
            rows.append({"method": method, "parameter": "families",
                         "value": ",".join(str(f) for f in copula_cfg.get("families", [])),
                         "chosen_on": "config",
                         "note": "Rad, Low and Faff (2016): five families, best AIC"})
            rows.append({"method": method, "parameter": "marginals",
                         "value": str(copula_cfg.get("marginals", "empirical")),
                         "chosen_on": "config",
                         "note": "Rad, Low and Faff (2016); empirical marginal"})
            rows.append({"method": method, "parameter": "open_threshold",
                         "value": float(copula_cfg.get("open_threshold", 0.5)),
                         "chosen_on": "config",
                         "note": "Rad, Low and Faff (2016): fixed reading"})
            rows.append({"method": method, "parameter": "close_threshold",
                         "value": float(copula_cfg.get("close_threshold", 0.0)),
                         "chosen_on": "config",
                         "note": "Rad, Low and Faff (2016): fixed reading"})
        elif method == "correlation":
            rows.append({"method": method, "parameter": "matching",
                         "value": "max formation return correlation", "chosen_on": "config",
                         "note": "the paper's exhaustive matching with correlation in place "
                                 "of distance; no alternative tried"})
        elif method == "cointegration_two_way":
            rows.append({"method": method, "parameter": "candidates",
                         "value": int(cfg["candidates"]), "chosen_on": "config",
                         "note": "fixed rule; no alternative tried"})
            rows.append({"method": method, "parameter": "cointegration_pvalue",
                         "value": float(cfg["cointegration_pvalue"]), "chosen_on": "config",
                         "note": "the one-way rule's level, both directions"})
        elif method == "johansen":
            rows.append({"method": method, "parameter": "candidates",
                         "value": int(cfg["candidates"]), "chosen_on": "config",
                         "note": "fixed rule; no alternative tried"})
            rows.append({"method": method, "parameter": "significance",
                         "value": float(cfg["cointegration_pvalue"]), "chosen_on": "config",
                         "note": "the Engle-Granger rule's level"})
            rows.append({"method": method, "parameter": "johansen_k_ar_diff",
                         "value": int(cfg["johansen_k_ar_diff"]), "chosen_on": "config",
                         "note": "one lagged difference; no alternative tried"})
            rows.append({"method": method, "parameter": "johansen_det_order",
                         "value": int(cfg["johansen_det_order"]), "chosen_on": "config",
                         "note": "a constant term; no alternative tried"})
    frame = pd.DataFrame(rows)
    if not frame.empty:
        frame["added_after_test"] = frame["method"].isin(ADDED_AFTER_TEST)
    frame.to_csv(path, index=False)
    return frame


def _pair_keys(frame: pd.DataFrame) -> set[tuple[int, int]]:
    """A selection's unordered pairs as ``(permno_1, permno_2)`` tuples."""
    return set(zip(frame["permno_1"].astype(int), frame["permno_2"].astype(int)))


def cointegration_agreement(cohort_pairs: dict[str, dict[str, pd.DataFrame]],
                            splits: dict) -> pd.DataFrame:
    """How often the three cointegration screens keep the same pairs, per split.

    ``cohort_pairs`` maps a cohort label (``YYYY-MM``) to each method's selected pairs.  All
    three screens test the same distance pool, so their lists can be compared pair by pair.
    Per split: the mean number of pairs each screen keeps per cohort, the mean number both
    the one-way Engle-Granger and the Johansen screen keep, their mean Jaccard overlap
    (cohorts where neither keeps a pair are left out), and the share of one-way
    Engle-Granger pairs that the two-way and Johansen screens also keep.
    """
    rows = []
    for label, by_method in sorted(cohort_pairs.items()):
        eg = _pair_keys(by_method["cointegration"])
        two_way = _pair_keys(by_method["cointegration_two_way"])
        joh = _pair_keys(by_method["johansen"])
        union = eg | joh
        rows.append({
            "cohort": label, "eg": len(eg), "eg_two_way": len(two_way), "johansen": len(joh),
            "eg_and_johansen": len(eg & joh), "eg_and_two_way": len(eg & two_way),
            "jaccard": len(eg & joh) / len(union) if union else np.nan,
        })
    per_cohort = pd.DataFrame(rows)
    out = []
    for split, (low, high) in splits.items():
        if per_cohort.empty:
            break
        part = per_cohort[per_cohort["cohort"].between(low, high)]
        if part.empty:
            continue
        eg_total = part["eg"].sum()
        out.append({
            "split": split, "cohorts": len(part),
            "eg_per_cohort": part["eg"].mean(),
            "eg_two_way_per_cohort": part["eg_two_way"].mean(),
            "johansen_per_cohort": part["johansen"].mean(),
            "eg_and_johansen_per_cohort": part["eg_and_johansen"].mean(),
            "mean_jaccard_eg_johansen": part["jaccard"].mean(),
            "share_eg_kept_by_two_way": (part["eg_and_two_way"].sum() / eg_total
                                         if eg_total else np.nan),
            "share_eg_kept_by_johansen": (part["eg_and_johansen"].sum() / eg_total
                                          if eg_total else np.nan),
        })
    return pd.DataFrame(out)


def load_cohort_pairs(cache_name: str, start, end, methods,
                      root: Path | None = None) -> dict[str, dict[str, pd.DataFrame]]:
    """Each cohort's cached pair list for ``methods``, from the runner cache."""
    from project.extension import cache_dir

    root = Path(cache_dir("runner") if root is None else root)
    out: dict[str, dict[str, pd.DataFrame]] = {}
    for year, month in runner.cohort_months(start, end):
        label = runner.month_label((year, month))
        out[label] = {
            method: pd.read_parquet(
                runner._selection_dir(root, cache_name, method, year, month) / "pairs.parquet")
            for method in methods
        }
    return out


def plot_cumulative(monthly: pd.DataFrame, splits: dict, path: Path,
                    *, portfolio: str = "top20", wait: int = 1) -> Path:
    """Cumulative employed-capital returns by method, with the split boundaries marked."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axis = plt.subplots(figsize=(11, 5.5))
    frame = monthly[(monthly["wait"] == wait) & (monthly["portfolio"] == portfolio)
                    & (monthly["capital"] == "employed")]
    for method in sorted(frame["method"].unique()):
        series = _series(frame[frame["method"] == method], wait, portfolio, "employed")
        if series.empty:
            continue
        axis.plot(series.index, (1.0 + series).cumprod(), label=method, linewidth=1.4)
    for split in ("validate", "test"):
        if split not in splits:
            continue
        boundary = pd.Timestamp(str(splits[split][0]) + "-01")
        axis.axvline(boundary, color="0.45", linestyle="--", linewidth=1.0)
        axis.annotate(f"{split} starts", xy=(boundary, axis.get_ylim()[1]),
                      xytext=(4, -12), textcoords="offset points", fontsize=8,
                      color="0.35")
    axis.set_title(f"E2: cumulative {portfolio} return (wait {wait}, employed capital)")
    axis.set_xlabel("month")
    axis.set_ylabel("growth of $1")
    axis.legend(loc="upper left", fontsize=9)
    axis.grid(alpha=0.25)
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=140)
    plt.close(fig)
    return path


def main(argv: list[str] | None = None) -> int:
    """``python scripts/04_extend.py e2 [options]``: run E2 and write its tables/figures."""
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(prog="04_extend.py e2", description=__doc__)
    parser.add_argument("--methods", default=None,
                        help="comma-separated subset of " + ",".join(METHODS))
    parser.add_argument("--start", default="1963-07", help="first cohort month YYYY-MM")
    parser.add_argument("--end", default="2026-03", help="last cohort and sample end YYYY-MM")
    parser.add_argument("--workers", type=int, default=None, help="cohort shard workers")
    parser.add_argument("--cache-name", default="e2", help="runner cache name")
    parser.add_argument("--no-run", action="store_true",
                        help="only re-aggregate and re-summarise the existing cache")
    args = parser.parse_args(argv)

    cfg = ext_config("e2")
    section = ext_config()
    requested = (args.methods.split(",") if args.methods
                 else list(cfg.get("methods", METHODS)))
    methods = [name.strip() for name in requested if name.strip()]
    unknown = [name for name in methods if name not in METHODS]
    if unknown:
        print(f"unknown E2 method(s) {unknown}; known: {', '.join(METHODS)}",
              file=sys.stderr)
        return 2
    specs = method_specs(methods, cfg)  # the pair rankings; copula trades separately
    copula = copula_spec(cfg) if "copula" in methods else None
    if not specs and copula is None:
        print("no methods to run", file=sys.stderr)
        return 2

    waits = runner.settings()["waits"]

    def run(spec_map, simulate=None) -> pd.DataFrame:
        """One run_period call (or a cache read), all selections under one simulate rule."""
        if args.no_run:
            return runner.load_monthly(args.cache_name, args.start, args.end,
                                       list(spec_map), waits=waits)
        return runner.run_period(args.start, args.end, spec_map, end_month=args.end,
                                 cache_name=args.cache_name, workers=args.workers,
                                 simulate=simulate)

    # One run_period call applies one simulate hook to all its selections, so the four
    # pair rankings run together and the copula rule runs in its own call, same cache name.
    frames = []
    if specs:
        frames.append(run(specs))
    if copula is not None:
        frames.append(run({"copula": copula}, simulate=COPULA_SIMULATE))
    rows = pd.concat(frames, ignore_index=True) if len(frames) > 1 else frames[0]
    monthly = runner.aggregate(rows, end_month=args.end)

    tables = results_dir("e2", "tables")
    figures = results_dir("e2", "figures")
    monthly.to_parquet(tables / "monthly_returns.parquet")
    all_specs = {**specs, **({"copula": copula} if copula is not None else {})}
    summaries = runner.load_summaries(args.cache_name, args.start, args.end,
                                      list(all_specs))
    nw_lags = int(section.get("newey_west_lags", 6))
    table = summarize(monthly, summaries, section["splits"], nw_lags=nw_lags)
    table.to_csv(tables / "summary_by_split.csv", index=False)
    diff = differences(monthly, section["splits"], nw_lags=nw_lags)
    diff.to_csv(tables / "difference_vs_distance.csv", index=False)
    write_configs_tried(tables / "configs_tried.csv", cfg, methods)
    if set(COINTEGRATION_METHODS) <= set(methods):
        agreement = cointegration_agreement(
            load_cohort_pairs(args.cache_name, args.start, args.end, COINTEGRATION_METHODS),
            section["splits"])
        agreement.to_csv(tables / "cointegration_agreement.csv", index=False)
    plot_cumulative(monthly, section["splits"], figures / "cumulative_top20.png")

    print(f"wrote {len(monthly):,} monthly rows for {len(methods)} methods to {tables}")
    print(table.to_string(index=False))
    if not diff.empty:
        print(diff.to_string(index=False))
    return 0


if __name__ == "__main__":  # pragma: no cover - the entry point is scripts/04_extend.py
    sys.exit(main())
