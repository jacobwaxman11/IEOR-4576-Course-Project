"""E2: refined pair selection (proposal section 7).

Six methods run through the shared cohort runner
(:mod:`project.extension.runner`), so the simulation is the replication engine's in every
case and only the pair ranking or the trading rule changes:

============== ==========================================================================
method         rule
============== ==========================================================================
distance       the paper's exhaustive minimum-distance pairing (``select_pairs``)
industry       from the top ``candidates`` distance pairs, keep the two legs sharing a
               Fama-French 49 industry, rank by distance
zero_crossings from the top ``candidates`` distance pairs, rank by the number of zero
               crossings of the formation spread, most first; ties by smaller distance
cointegration  from the top ``candidates`` distance pairs, keep the Engle-Granger pairs
               with an ADF p-value below ``cointegration_pvalue``, rank by distance
johansen       from the top ``candidates`` distance pairs, keep the pairs whose Johansen
               trace test rejects rank 0 at ``johansen_significance``, rank by distance
copula         the top ``candidates`` distance pairs, ranked by distance, traded by the
               copula rule of Rad, Low and Faff (2016) instead of the two-sigma rule
============== ==========================================================================

``copula`` is a *trading* rule rather than a pair ranking, so it trades the distance
method's top pairs through ``project.extension.copula:simulate_hook``.  One
``run_period`` call applies one simulate hook to all its selections, so ``main`` runs the
five selection rules in one call and ``copula`` in a second call, under the same cache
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
from statsmodels.tsa.vector_ar.vecm import coint_johansen

from project.evaluation import PORTFOLIOS, summary_stats
from project.extension import ext_config, results_dir, runner
from project.features import select_pairs
from project.paths import ROOT

#: The methods this module implements.  ``copula`` reuses the distance pairs and swaps
#: the trading rule, so it is built by :func:`copula_spec`, not by :func:`method_specs`.
METHODS: tuple[str, ...] = (
    "distance", "industry", "zero_crossings", "cointegration", "johansen", "copula",
)

#: The Johansen trace test's critical-value column for each significance level
#: (``coint_johansen`` tabulates 90%, 95% and 99% only, so it gives no p-value).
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


def _johansen_column(significance: float) -> int:
    """The ``cvt`` column of a significance level, refusing one the table does not hold."""
    for level, column in JOHANSEN_LEVELS.items():
        if np.isclose(float(significance), level):
            return column
    raise ValueError(f"johansen_significance must be one of {sorted(JOHANSEN_LEVELS)}; "
                     f"got {significance!r}")


def johansen_trace(prices: pd.DataFrame, pairs: pd.DataFrame,
                   significance: float = 0.05) -> tuple[np.ndarray, np.ndarray]:
    """Johansen trace statistic for rank 0 and its critical value, per pair.

    Each pair's two formation price series form a bivariate VECM with an unrestricted
    constant (``det_order=0``, the Engle-Granger test's ``trend="c"``) and one lagged
    difference (``k_ar_diff=1``).  The trace statistic tests "no cointegrating vector"
    against "at least one"; a pair is cointegrated when it exceeds the critical value.
    Unlike Engle-Granger, the test is symmetric in the two legs.  A pair the test cannot
    run on (a constant or collinear leg, a missing price) gets a statistic of NaN, which
    never exceeds the critical value.
    """
    column = _johansen_column(significance)
    matrix = np.asarray(prices, dtype=float)
    columns = {int(permno): index for index, permno in enumerate(prices.columns)}
    statistics = np.full(len(pairs), np.nan)
    critical = np.full(len(pairs), np.nan)
    for position, (left, right) in enumerate(
            zip(pairs["permno_1"].to_numpy(), pairs["permno_2"].to_numpy())):
        endog = matrix[:, [columns[int(left)], columns[int(right)]]]
        if not np.isfinite(endog).all():
            continue
        try:
            with warnings.catch_warnings():
                # Rounding can leave a negligible imaginary part on an eigenvalue.
                warnings.simplefilter("ignore", np.exceptions.ComplexWarning)
                result = coint_johansen(endog, det_order=0, k_ar_diff=1)
        except (ValueError, np.linalg.LinAlgError):
            continue
        statistics[position] = float(np.real(result.lr1[0]))
        critical[position] = float(result.cvt[0, column])
    return statistics, critical


def johansen(
    prices: pd.DataFrame,
    context: runner.SelectionContext,
    *,
    candidates: int = 200,
    significance: float = 0.05,
) -> pd.DataFrame:
    """Keep the pairs whose Johansen trace test rejects rank 0; rank by distance."""
    pool = _pool(context, candidates)
    if pool.empty:
        return _empty_like(pool)
    statistics, critical = johansen_trace(prices, pool, significance)
    return _renumber(pool.loc[statistics > critical])


def johansen_factory(*, candidates: int = 200, significance: float = 0.05) -> Callable:
    """The spec factory for :func:`johansen` with its options bound."""
    _johansen_column(significance)
    def select(prices: pd.DataFrame, context: runner.SelectionContext) -> pd.DataFrame:
        return johansen(prices, context, candidates=candidates, significance=significance)
    return select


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
        elif name == "johansen":
            specs[name] = runner.SelectionSpec(
                name, "project.extension.selection:johansen_factory",
                {"candidates": int(cfg["candidates"]),
                 "significance": float(cfg["johansen_significance"])},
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
        elif method == "johansen":
            rows.append({"method": method, "parameter": "candidates",
                         "value": int(cfg["candidates"]), "chosen_on": "config",
                         "note": "fixed rule; no alternative tried"})
            rows.append({"method": method, "parameter": "johansen_significance",
                         "value": float(cfg["johansen_significance"]),
                         "chosen_on": "config",
                         "note": "trace test, constant, one lagged difference; "
                                 "same level as the Engle-Granger screen"})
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
    frame = pd.DataFrame(rows)
    frame.to_csv(path, index=False)
    return frame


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

    # One run_period call applies one simulate hook to all its selections, so the five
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
    plot_cumulative(monthly, section["splits"], figures / "cumulative_top20.png")

    print(f"wrote {len(monthly):,} monthly rows for {len(methods)} methods to {tables}")
    print(table.to_string(index=False))
    if not diff.empty:
        print(diff.to_string(index=False))
    return 0


if __name__ == "__main__":  # pragma: no cover - the entry point is scripts/04_extend.py
    sys.exit(main())
