"""E3: formation-window features of the top distance candidates (proposal section 8).

Every feature here is a function of the **formation window only**: the normalized formation
prices, the formation returns, the label day's row, the formation months of the raw daily
panel and the factor archives up to the formation end.  Nothing reads the trading window, so
perturbing the six months after a cohort's formation leaves its feature table bit-identical
(``tests/test_ext_ml.py``).

The features, one row per candidate pair:

=================== ==========================================================================
distance            the paper's formation sum-of-squared-deviations distance
corr                return correlation of the two legs over the formation window
eg_stat, eg_pvalue  Engle-Granger ADF statistic and p-value of the spread
half_life           ``-ln 2 / ln(1 + b)`` from ``Δs_t = a + b s_{t-1}``; NaN if ``b >= 0``
zero_crossings      crossings of the formation spread (``selection.zero_crossing_counts``)
hurst               Hurst exponent of the spread, from the variance of ``s_{t+k} - s_t``
spread_sigma        standard deviation of the formation spread
same_industry       the two legs share a Fama-French 49 industry (``selection.sic_industry``)
size_decile_gap     ``|decile_1 - decile_2|``, NYSE/AMEX-common breakpoints at the label day
amihud_1, amihud_2  Amihud illiquidity of each leg, formation-window mean ``|r| / $volume``
beta_distance       ``|beta_1 - beta_2|`` on the market factor over the formation window
market_vol_12m      annualised standard deviation of the market factor, last 12 months
tbill_monthly       the T-bill rate of the last formation month
=================== ==========================================================================

The feature build rides on the shared cohort runner: the selection
:func:`candidate_selection_factory` returns the paper's top ``candidates`` pairs unchanged, so
the runner simulates exactly the candidates the features describe, and writes the feature
table as a side effect of the one cohort load.  One load therefore serves both the features
and the labels.

Rebuilding
----------
The Amihud cache (``cache_dir("e3")/amihud_monthly.parquet``) carries a manifest of the raw
daily files it was built from and of this module's source.  When the manifest is absent or
differs, :func:`amihud_monthly` rebuilds the table and writes both files atomically; a
current cache is read as it is.  The feature tables themselves are guarded by
:mod:`project.extension.ml`'s feature manifest, which includes this cache's manifest digest.
``GGR_FORCE_REBUILD=1`` (``project.extension.manifest.force_rebuild``) rebuilds the Amihud
cache.  Code outside this module is not tracked: after changing it, set
``GGR_FORCE_REBUILD=1`` once.
"""

from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
from statsmodels.tools.sm_exceptions import MissingDataError
from statsmodels.tsa.adfvalues import mackinnonp
from statsmodels.tsa.tsatools import lagmat

from project.data import RAW_DAILY_DIR
from project.evaluation import size_deciles
from project.extension import cache_dir, manifest, runner
from project.extension.selection import (
    industry_map_path,
    sic_industry,
    zero_crossing_counts,
)
from project.factors import FRENCH_DIR, _french_text, load_factor_files, load_factors

#: The feature columns a model may read, in table order.
FEATURE_COLUMNS: tuple[str, ...] = (
    "distance",
    "corr",
    "eg_stat",
    "eg_pvalue",
    "half_life",
    "zero_crossings",
    "hurst",
    "spread_sigma",
    "same_industry",
    "size_decile_gap",
    "amihud_1",
    "amihud_2",
    "beta_distance",
    "market_vol_12m",
    "tbill_monthly",
)

#: The candidate columns the feature table keeps alongside the features.  ``sigma`` is the
#: paper's formation spread the runner's trigger reads, carried through so a re-ranked
#: selection needs no second lookup.
KEY_COLUMNS: tuple[str, ...] = ("cohort", "rank", "permno_1", "permno_2", "sigma")

#: French's daily three-factor archive (Mkt-RF, SMB, HML, RF).
DAILY_FACTORS_FILE = "F-F_Research_Data_Factors_daily_CSV.zip"

#: Amihud scaling: the mean of ``|r| / ($ volume)`` times this is a readable number.
AMIHUD_SCALE = 1e6

#: A beta needs at least this many formation days on both legs.
MIN_BETA_DAYS = 40

#: Lags of the Hurst variance regression (2..this, capped at half the window).
HURST_MAX_LAG = 20

#: A half-life longer than the formation window (about a year of trading days) is not
#: identifiable from it, so it is reported as missing rather than as a huge number.
MAX_HALF_LIFE_DAYS = 252.0

_DAILY_ROW = re.compile(r"^\s*(\d{8})\s*,")


# --------------------------------------------------------------------------------------
# Months
# --------------------------------------------------------------------------------------
def month_index(month) -> int:
    """A ``(year, month)`` pair as one integer month count (1963-07 -> 1963*12 + 6)."""
    year, number = int(month[0]), int(month[1])
    return year * 12 + (number - 1)


def month_of(index: int) -> tuple[int, int]:
    """The inverse of :func:`month_index`."""
    return int(index) // 12, int(index) % 12 + 1


def formation_months(month) -> list[int]:
    """The twelve month indices of the formation window ending the month before ``month``."""
    end = month_index(month)
    return list(range(end - 12, end))


# --------------------------------------------------------------------------------------
# Daily market factor
# --------------------------------------------------------------------------------------
@lru_cache(maxsize=4)
def load_daily_market(french_dir: str | None = None) -> pd.DataFrame:
    """French's daily ``Mkt-RF`` and ``RF`` in decimals, indexed by trading date.

    The daily archive is a separate file from the monthly one ``project.factors`` reads,
    so this parses its first (daily) block here instead of changing the shared loader.
    """
    path = Path(french_dir) if french_dir else FRENCH_DIR
    text = _french_text(Path(path) / DAILY_FACTORS_FILE)
    columns: list[str] | None = None
    rows: list[list[float]] = []
    dates: list[pd.Timestamp] = []
    for line in text.splitlines():
        if columns is None:
            parts = [part.strip() for part in line.split(",")]
            if "Mkt-RF" in parts:
                columns = parts[1:]
            continue
        match = _DAILY_ROW.match(line)
        if not match:
            if rows:
                break
            continue
        parts = [part.strip() for part in line.split(",")]
        rows.append([float(value) for value in parts[1:1 + len(columns)]])
        dates.append(pd.Timestamp(match.group(1)))
    if not rows:
        raise ValueError(f"no daily rows in {path / DAILY_FACTORS_FILE}")
    frame = pd.DataFrame(rows, columns=columns, index=pd.DatetimeIndex(dates, name="date"))
    return frame / 100.0


@lru_cache(maxsize=1)
def monthly_factors() -> pd.DataFrame:
    """The monthly factor frame ``project.factors.load_factors`` returns, read once."""
    return load_factors()


# --------------------------------------------------------------------------------------
# Spread statistics
# --------------------------------------------------------------------------------------
def half_life(spread) -> float:
    """Half-life of mean reversion from ``Δs_t = a + b s_{t-1}``: ``-ln 2 / ln(1 + b)``.

    NaN when the regression does not mean-revert (``b >= 0``), when ``1 + b <= 0``, or when
    the implied half-life exceeds the formation window (:data:`MAX_HALF_LIFE_DAYS`): a
    spread that reverts slower than the window cannot be measured by it.  A NaN is
    information the trees keep and the linear models impute.
    """
    values = np.asarray(spread, dtype=float)
    if values.size < 10:
        return float("nan")
    delta = np.diff(values)
    lag = values[:-1]
    ok = np.isfinite(delta) & np.isfinite(lag)
    if ok.sum() < 10:
        return float("nan")
    x, y = lag[ok], delta[ok]
    x_centered = x - x.mean()
    denominator = float((x_centered * x_centered).sum())
    if denominator <= 0.0:
        return float("nan")
    b = float((y - y.mean()) @ x_centered) / denominator
    if not np.isfinite(b) or b >= 0.0 or 1.0 + b <= 0.0:
        return float("nan")
    value = float(-np.log(2.0) / np.log1p(b))
    return value if value <= MAX_HALF_LIFE_DAYS else float("nan")


def hurst_exponent(spread, max_lag: int = HURST_MAX_LAG) -> float:
    """Hurst exponent of the spread from the scaling of ``std(s_{t+k} - s_t)``.

    A fractional Brownian motion has ``std(s_{t+k} - s_t) ∝ k**H``; the slope of the log-log
    regression over lags ``2..max_lag`` is the estimate.  Below 0.5 is mean reversion, above
    0.5 persistence.  NaN when fewer than three usable lags remain.
    """
    values = np.asarray(spread, dtype=float)
    values = values[np.isfinite(values)]
    limit = min(int(max_lag), len(values) // 2)
    lags = np.arange(2, limit + 1)
    if len(lags) < 3:
        return float("nan")
    tau = np.array([np.std(values[lag:] - values[:-lag]) for lag in lags])
    ok = np.isfinite(tau) & (tau > 0.0)
    if ok.sum() < 3:
        return float("nan")
    slope = np.polyfit(np.log(lags[ok]), np.log(tau[ok]), 1)[0]
    return float(slope)


#: The ``rcond`` ``statsmodels.tools.tools.pinv_extended`` inverts singular values above.
_PINV_RCOND = 1e-15
#: ``statsmodels.tools.tools.SQRTEPS``: the collinearity threshold ``coint`` compares to.
_SQRTEPS = float(np.sqrt(np.finfo(float).eps))


def _pinv_ols(design: np.ndarray, endog: np.ndarray):
    """``statsmodels.OLS(endog, design).fit()`` (the pinv path): params, residual, pinv, rank.

    One SVD serves both the pseudo-inverse and the ``matrix_rank`` tolerance, where
    ``statsmodels`` takes two (and two more in ``_handle_constant``): every quantity below
    is computed with the same expression and the same numpy call as the library, so the
    residual -- and therefore the ADF statistic -- is bit-identical.
    """
    u, s, vt = np.linalg.svd(design.conjugate(), False)
    singular = np.copy(s)
    rows, cols = u.shape[0], vt.shape[1]
    inverse = np.zeros_like(s)
    keep = s > _PINV_RCOND * np.maximum.reduce(s)
    inverse[keep] = 1.0 / s[keep]
    pinv = np.dot(np.transpose(vt), np.multiply(inverse[:, np.newaxis], np.transpose(u)))
    params = np.dot(pinv, endog)
    residual = endog - np.dot(design, params)
    tol = singular.max() * max(rows, cols) * np.finfo(float).eps
    rank = int(np.count_nonzero(singular > tol))
    return params, residual, pinv, rank


def _ols_aic(design: np.ndarray, residual: np.ndarray, rank: int) -> float:
    """``statsmodels``' AIC of an OLS fit without a constant (``-2 llf + 2 rank``)."""
    nobs = design.shape[0]
    nobs2 = nobs / 2.0
    ssr = np.sum(residual ** 2)
    llf = -nobs2 * np.log(2 * np.pi) - nobs2 * np.log(ssr / nobs) - nobs2
    return -2 * llf + 2 * rank


def _engle_granger(first: np.ndarray, second: np.ndarray) -> tuple[float, float]:
    """``statsmodels.coint(first, second, trend="c", autolag="aic")``: statistic, p-value.

    A line-for-line copy of the library's computation -- the first-stage regression with a
    constant, the AIC lag search of ``adfuller(regression="n")``, the final regression and
    the MacKinnon p-value with ``N=2`` -- with the four SVDs per candidate lag replaced by
    one and the ``OLS``/``RegressionResults`` objects dropped.  The numbers are identical
    (checked pair by pair against ``coint`` in ``tests/test_ml_features_speed.py``), which
    matters because the features are compared bit for bit with the published tables.
    """
    regressor = np.asarray(second, dtype=float)
    if np.ptp(regressor) == 0.0 and regressor[0] != 0.0:
        # ``add_trend(y1, "c", has_constant="skip")``: a non-zero constant regressor already
        # is the constant, so ``coint`` regresses on it alone.
        design = regressor[:, None]
    else:
        design = np.column_stack((regressor, np.ones(len(regressor))))
    if not np.isfinite(design).all():
        raise MissingDataError("exog contains inf or nans")
    endog = np.asarray(first, dtype=float)
    _, residual, _, _ = _pinv_ols(design, endog)
    centered = endog - endog.mean()
    rsquared = 1.0 - np.dot(residual, residual) / np.dot(centered, centered)
    if not rsquared < 1.0 - 100.0 * _SQRTEPS:
        return -np.inf, 0.0
    if residual.max() == residual.min():
        raise ValueError("Invalid input, x is constant")
    nobs = residual.shape[0]
    maxlag = int(np.ceil(12.0 * np.power(nobs / 100.0, 1.0 / 4.0)))
    maxlag = min(nobs // 2 - 1, maxlag)
    if maxlag < 0:
        raise ValueError("sample size is too short to use selected regression component")
    differences = np.diff(residual)
    lags = lagmat(differences[:, None], maxlag, trim="both", original="in")
    rows = lags.shape[0]
    lags[:, 0] = residual[-rows - 1:-1]
    short = differences[-rows:]
    if not np.isfinite(lags).all():
        raise MissingDataError("exog contains inf or nans")
    best_aic = None
    best_lag = 0
    for lag in range(1, maxlag + 2):
        columns = lags[:, :lag]
        params, residuals, _, rank = _pinv_ols(columns, short)
        aic = _ols_aic(columns, residuals, rank)
        if best_aic is None or aic < best_aic:
            best_aic, best_lag = aic, lag - 1
    lags = lagmat(differences[:, None], best_lag, trim="both", original="in")
    rows = lags.shape[0]
    lags[:, 0] = residual[-rows - 1:-1]
    short = differences[-rows:]
    columns = lags[:, :best_lag + 1]
    params, residuals, pinv, rank = _pinv_ols(columns, short)
    scale = np.dot(residuals, residuals) / (columns.shape[0] - rank)
    cov = np.dot(pinv, np.transpose(pinv)) * scale
    bse = np.sqrt(np.diag(cov))
    statistic = float(params[0] / bse[0])
    return statistic, float(mackinnonp(statistic, regression="c", N=2))


def engle_granger(prices: pd.DataFrame, pairs: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """Engle-Granger ADF statistic and p-value of each pair's formation prices.

    The same test ``selection.engle_granger_pvalues`` runs (``statsmodels.coint``, constant,
    AIC lag): the p-value column is checked equal to that function's output in the tests.
    A degenerate pair gets a statistic of NaN and a p-value of 1, so it is never kept.
    """
    matrix = np.asarray(prices, dtype=float)
    columns = {int(permno): index for index, permno in enumerate(prices.columns)}
    n = len(pairs)
    statistics = np.full(n, np.nan)
    pvalues = np.ones(n)
    for position, (left, right) in enumerate(
            zip(pairs["permno_1"].to_numpy(), pairs["permno_2"].to_numpy())):
        first = matrix[:, columns[int(left)]]
        second = matrix[:, columns[int(right)]]
        try:
            statistic, pvalue = _engle_granger(first, second)
        except (ValueError, np.linalg.LinAlgError):
            continue
        if np.isfinite(statistic):
            statistics[position] = float(statistic)
        if np.isfinite(pvalue):
            pvalues[position] = float(pvalue)
    return statistics, pvalues


def spread_statistics(prices: pd.DataFrame, formation_returns: pd.DataFrame,
                      pairs: pd.DataFrame) -> pd.DataFrame:
    """The spread-based features of each pair, from the formation window only."""
    matrix = np.asarray(prices, dtype=float)
    columns = {int(permno): index for index, permno in enumerate(prices.columns)}
    left = pairs["permno_1"].to_numpy()
    right = pairs["permno_2"].to_numpy()
    spreads = np.empty((matrix.shape[0], len(pairs)))
    correlations = np.full(len(pairs), np.nan)
    returns = formation_returns.reindex(columns=prices.columns).to_numpy(dtype=float)
    for position, (first, second) in enumerate(zip(left, right)):
        spread = matrix[:, columns[int(first)]] - matrix[:, columns[int(second)]]
        spreads[:, position] = spread
        x = returns[:, columns[int(first)]]
        y = returns[:, columns[int(second)]]
        ok = np.isfinite(x) & np.isfinite(y)
        if ok.sum() > 2:
            x_ok, y_ok = x[ok], y[ok]
            if x_ok.std() > 0.0 and y_ok.std() > 0.0:
                correlations[position] = float(np.corrcoef(x_ok, y_ok)[0, 1])

    statistics, pvalues = engle_granger(prices, pairs)
    half_lives = np.array([half_life(spreads[:, position]) for position in range(len(pairs))])
    hursts = np.array([hurst_exponent(spreads[:, position]) for position in range(len(pairs))])
    sigmas = np.nanstd(spreads, axis=0, ddof=1)
    return pd.DataFrame({
        "corr": correlations,
        "eg_stat": statistics,
        "eg_pvalue": pvalues,
        "half_life": half_lives,
        "zero_crossings": zero_crossing_counts(prices, pairs).astype(float),
        "hurst": hursts,
        "spread_sigma": sigmas,
    })


# --------------------------------------------------------------------------------------
# Amihud illiquidity from the raw daily panel
# --------------------------------------------------------------------------------------
def _amihud_cache_path() -> Path:
    return cache_dir("e3") / "amihud_monthly.parquet"


def amihud_manifest_path() -> Path:
    """The manifest of the Amihud cache, beside the table it describes."""
    return _amihud_cache_path().with_name("amihud_monthly.manifest.json")


def _amihud_sources() -> list[Path]:
    """The raw daily files the Amihud table is built from (the per-year parquet files)."""
    return sorted(path for path in RAW_DAILY_DIR.glob("*.parquet") if path.stem.isdigit())


def amihud_manifest() -> dict:
    """What the cached Amihud table was built from: its raw inputs and this module's source."""
    return manifest.build(
        "e3-amihud",
        inputs=manifest.files_identity(_amihud_sources()),
        code=manifest.code_identity(["project.extension.ml_features"]),
    )


def _amihud_rebuild_reason(path: Path, wanted: dict) -> str | None:
    """``None`` when the cached table is current, else a line naming what changed."""
    if manifest.force_rebuild():
        return "forced"
    changed = manifest.differences(manifest.read(path), wanted)
    if not changed:
        return None
    return "manifest absent" if changed == ["absent"] else "changed: " + ", ".join(changed)


@lru_cache(maxsize=2)
def _read_amihud_table(path: str, size: int, mtime_ns: int, inode: int) -> pd.DataFrame:
    """The cached table, read once per process and file identity (it is never mutated)."""
    del size, mtime_ns, inode  # part of the memo key only
    return pd.read_parquet(path)


def amihud_monthly(rebuild: bool = False) -> pd.DataFrame:
    """Monthly sums of the daily Amihud ratio per PERMNO, cached under ``cache_dir("e3")``.

    ``|dlyret| / (|dlyprc| * dlyvol)`` per raw stock-day, summed and counted per PERMNO and
    month, so a formation-window mean is ``sum(illiq_sum) / sum(days)`` without re-reading
    the 4 GB raw panel.  Columns: ``permno``, ``month`` (see :func:`month_index`),
    ``illiq_sum``, ``days``.  Built once, from ``project.data.RAW_DAILY_DIR``.

    The table's manifest records the raw daily inputs and this module's source.  A cache
    whose manifest is absent or differs is rebuilt; ``rebuild`` (and
    ``GGR_FORCE_REBUILD=1``) forces it.  The table and its manifest are written atomically.
    """
    path = _amihud_cache_path()
    wanted = amihud_manifest()
    reason = "forced" if rebuild else _amihud_rebuild_reason(amihud_manifest_path(), wanted)
    if path.exists():
        if reason is None:
            info = path.stat()
            return _read_amihud_table(str(path), int(info.st_size), int(info.st_mtime_ns),
                                      int(info.st_ino))
        print(f"Amihud cache: {reason}; rebuilding", flush=True)
    frames: list[pd.DataFrame] = []
    for source in _amihud_sources():
        raw = pd.read_parquet(
            source, columns=["permno", "dlycaldt", "dlyprc", "dlyvol", "dlyret"])
        dollar = raw["dlyprc"].abs() * raw["dlyvol"]
        usable = dollar.gt(0) & raw["dlyret"].notna()
        if not usable.any():
            continue
        ratio = raw["dlyret"].abs() / dollar
        dates = pd.to_datetime(raw["dlycaldt"])
        month = (dates.dt.year * 12 + dates.dt.month - 1).astype(np.int32)
        frame = pd.DataFrame({
            "permno": raw["permno"].astype(np.int32),
            "month": month,
            "illiq_sum": np.where(usable, ratio, 0.0).astype(np.float64),
            "days": usable.to_numpy(dtype=np.int16),
        })
        frames.append(frame.groupby(["permno", "month"], sort=True)[["illiq_sum", "days"]]
                      .sum().reset_index())
    if not frames:
        raise FileNotFoundError(f"no raw daily parquet under {RAW_DAILY_DIR}")
    table = pd.concat(frames, ignore_index=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Write to a file of this process's own, then rename: a reader never sees a partial
    # parquet, and two builders cannot write into the same file.
    temporary = path.with_name(f"{path.stem}.{os.getpid()}.tmp")
    table.to_parquet(temporary, index=False)
    temporary.replace(path)
    manifest.write(amihud_manifest_path(), wanted)
    return table


def amihud_features(permnos, months, table: pd.DataFrame | None = None) -> pd.Series:
    """Formation-window mean Amihud ratio of each PERMNO, times :data:`AMIHUD_SCALE`."""
    data = amihud_monthly() if table is None else table
    wanted = [int(permno) for permno in permnos]
    window = data[data["month"].isin([int(month) for month in months])]
    if window.empty:
        return pd.Series(np.nan, index=pd.Index(wanted, name="permno"))
    grouped = window.groupby("permno")[["illiq_sum", "days"]].sum()
    with np.errstate(invalid="ignore", divide="ignore"):
        mean = grouped["illiq_sum"] / grouped["days"].where(grouped["days"] > 0)
    return mean.reindex(wanted) * AMIHUD_SCALE


# --------------------------------------------------------------------------------------
# Cross-sectional features
# --------------------------------------------------------------------------------------
def size_decile_gap(label_day: pd.DataFrame, pairs: pd.DataFrame) -> np.ndarray:
    """``|decile_1 - decile_2|`` of the two legs at the label day (NaN if either is missing).

    The breakpoints are the label day's NYSE and AMEX common securities, the CRSP
    breakpoint set :func:`project.evaluation.size_deciles` documents.
    """
    caps = label_day["cap"].astype(float)
    breakpoints = caps[label_day["exch"].isin(("N", "A")) & label_day["common"].eq(True)]
    deciles = size_deciles(caps, breakpoints)
    first = deciles.reindex(pairs["permno_1"].to_numpy()).to_numpy(dtype=float)
    second = deciles.reindex(pairs["permno_2"].to_numpy()).to_numpy(dtype=float)
    return np.abs(first - second)


def same_industry_flag(label_day: pd.DataFrame, pairs: pd.DataFrame, siccodes=None
                       ) -> np.ndarray:
    """1 when the two legs share a Fama-French 49 industry, 0 otherwise (``selection``'s map)."""
    mapping = sic_industry(label_day["siccd"], industry_map_path(siccodes))
    left = mapping.reindex(pairs["permno_1"].to_numpy()).to_numpy()
    right = mapping.reindex(pairs["permno_2"].to_numpy()).to_numpy()
    return ((left == right) & (left >= 0)).astype(float)


def betas(formation_returns: pd.DataFrame, market: pd.DataFrame, legs=None) -> pd.Series:
    """Formation-window betas of each leg on the market factor (``None`` when unavailable).

    ``legs`` restricts the estimate to those PERMNOs; each beta is a regression of one
    stock's returns on the market, so dropping the other columns changes no value.  The
    caller that only needs a pair's two legs passes them and skips the whole universe.
    """
    frame = formation_returns if legs is None else formation_returns.reindex(
        columns=np.unique([int(permno) for permno in legs]))
    if market is None or market.empty:
        return pd.Series(np.nan, index=frame.columns, dtype=float)
    excess = market["Mkt-RF"].reindex(frame.index).to_numpy(dtype=float)
    returns = frame.to_numpy(dtype=float)
    out = np.full(returns.shape[1], np.nan)
    market_ok = np.isfinite(excess)
    for column in range(returns.shape[1]):
        leg = returns[:, column]
        ok = market_ok & np.isfinite(leg)
        if ok.sum() < MIN_BETA_DAYS:
            continue
        x = excess[ok]
        y = leg[ok]
        x_centered = x - x.mean()
        denominator = float((x_centered * x_centered).sum())
        if denominator <= 0.0:
            continue
        out[column] = float((y - y.mean()) @ x_centered) / denominator
    return pd.Series(out, index=frame.columns, dtype=float)


def beta_distance(formation_returns: pd.DataFrame, pairs: pd.DataFrame,
                  market: pd.DataFrame | None = None) -> np.ndarray:
    """``|beta_1 - beta_2|`` of the two legs on the market factor."""
    if market is None:
        try:
            market = load_daily_market()
        except (FileNotFoundError, ValueError):
            market = None
    estimated = betas(formation_returns, market,
                      legs=np.concatenate([pairs["permno_1"].to_numpy(),
                                           pairs["permno_2"].to_numpy()]))
    first = estimated.reindex(pairs["permno_1"].to_numpy()).to_numpy(dtype=float)
    second = estimated.reindex(pairs["permno_2"].to_numpy()).to_numpy(dtype=float)
    return np.abs(first - second)


def market_regime(month, factors: pd.DataFrame | None = None) -> dict[str, float]:
    """Trailing 12-month market volatility and the T-bill rate at a cohort's formation end.

    ``month`` is the cohort's trading month; the formation end is the month before it.  The
    volatility is the annualised standard deviation of the monthly market factor over the
    twelve months up to and including the formation end; the T-bill is that month's ``RF``.
    """
    data = monthly_factors() if factors is None else factors
    end = month_index(month) - 1
    months = pd.PeriodIndex(
        [pd.Period(year=month_of(index)[0], month=month_of(index)[1], freq="M")
         for index in range(end - 11, end + 1)]
    ).to_timestamp(how="end").normalize()
    market = data["market"].reindex(months).dropna()
    volatility = float(market.std(ddof=1)) * np.sqrt(12.0) if len(market) > 2 else np.nan
    last = months[-1]
    tbill = float(data["rf"].get(last, np.nan)) if last in data.index else np.nan
    return {"market_vol_12m": volatility, "tbill_monthly": tbill}


# --------------------------------------------------------------------------------------
# The feature table
# --------------------------------------------------------------------------------------
def candidate_features(prices: pd.DataFrame, context: runner.SelectionContext,
                       candidates: pd.DataFrame, *, siccodes=None,
                       amihud: pd.DataFrame | None = None,
                       market: pd.DataFrame | None = None,
                       factors: pd.DataFrame | None = None) -> pd.DataFrame:
    """One row per candidate pair: the key columns plus :data:`FEATURE_COLUMNS`.

    ``candidates`` is the paper's distance ranking (its top ``candidates`` rows), which the
    runner's context already carries; every feature is computed from the formation window.
    The optional frames let a test pass synthetic raw/factor data instead of reading the
    staged trees.
    """
    pairs = candidates.loc[:, ["rank", "permno_1", "permno_2", "distance"]].reset_index(
        drop=True).copy()
    sigmas = candidates["sigma"].to_numpy(dtype=float)
    stats = spread_statistics(prices, context.formation_returns, pairs)
    months = formation_months((context.year, context.month))
    legs = pd.Index(sorted({int(p) for p in pairs["permno_1"]} |
                           {int(p) for p in pairs["permno_2"]}), name="permno")
    illiquidity = amihud_features(legs, months, amihud)
    first_amihud = illiquidity.reindex(pairs["permno_1"].to_numpy()).to_numpy(dtype=float)
    second_amihud = illiquidity.reindex(pairs["permno_2"].to_numpy()).to_numpy(dtype=float)
    regime = market_regime((context.year, context.month), factors)

    table = pd.DataFrame({
        "rank": pairs["rank"].to_numpy(),
        "permno_1": pairs["permno_1"].to_numpy(),
        "permno_2": pairs["permno_2"].to_numpy(),
        "sigma": sigmas,
        "distance": pairs["distance"].to_numpy(dtype=float),
        "corr": stats["corr"].to_numpy(),
        "eg_stat": stats["eg_stat"].to_numpy(),
        "eg_pvalue": stats["eg_pvalue"].to_numpy(),
        "half_life": stats["half_life"].to_numpy(),
        "zero_crossings": stats["zero_crossings"].to_numpy(),
        "hurst": stats["hurst"].to_numpy(),
        "spread_sigma": stats["spread_sigma"].to_numpy(),
        "same_industry": same_industry_flag(context.label_day, pairs, siccodes),
        "size_decile_gap": size_decile_gap(context.label_day, pairs),
        "amihud_1": first_amihud,
        "amihud_2": second_amihud,
        "beta_distance": beta_distance(context.formation_returns, pairs, market),
        "market_vol_12m": regime["market_vol_12m"],
        "tbill_monthly": regime["tbill_monthly"],
    })
    return table.loc[:, ["rank", "permno_1", "permno_2", "sigma", *FEATURE_COLUMNS]]


def candidate_feature_dependencies(siccodes=None) -> dict:
    """What the candidate-feature tables are computed from: ``{"code", "files"}``.

    ``code`` is :func:`project.extension.manifest.code_identity` of every project module
    :func:`candidate_features` executes, and ``files`` is
    :func:`project.extension.manifest.files_identity` of every data file it reads: the
    monthly archives :func:`project.factors.load_factors` reads, the daily archive
    :func:`load_daily_market` reads, and the SIC map
    :func:`project.extension.selection.industry_map_path` resolves for ``siccodes``.

    The modules were found by tracing one call of :func:`candidate_features` on the
    synthetic cohort with ``sys.setprofile`` (``test_ext_feature_provenance`` repeats that
    trace): ``spread_statistics`` here, ``zero_crossing_counts`` and the SIC map in
    ``selection``, ``size_deciles`` in ``evaluation`` and ``load_factors`` in ``factors``.
    ``siccodes`` is the same value the selection factory receives, so the map recorded is
    the map that is actually read.  The Amihud cache's raw inputs stay in
    :func:`amihud_manifest`, which the feature manifest already carries.
    """
    modules = (
        "project.evaluation",
        "project.extension.ml_features",
        "project.extension.selection",
        "project.factors",
    )
    return {
        "code": manifest.code_identity(modules),
        "files": manifest.files_identity([
            *load_factor_files(),
            FRENCH_DIR / DAILY_FACTORS_FILE,
            industry_map_path(siccodes),
        ]),
    }


def feature_path(month) -> Path:
    """``cache_dir("e3")/features/YYYY-MM.parquet``."""
    label = runner.month_label((int(month[0]), int(month[1])))
    return cache_dir("e3") / "features" / f"{label}.parquet"


def write_features(month, table: pd.DataFrame) -> Path:
    """Write one cohort's feature table atomically (a shard worker may be interrupted)."""
    path = feature_path(month)
    path.parent.mkdir(parents=True, exist_ok=True)
    frame = table.copy()
    frame.insert(0, "cohort", runner.month_label((int(month[0]), int(month[1]))))
    temporary = path.with_suffix(".tmp.parquet")
    frame.to_parquet(temporary, index=False)
    temporary.replace(path)
    return path


def load_features(cohorts=None) -> pd.DataFrame:
    """Every cached cohort's feature table, or the ones in ``cohorts``.

    ``cohorts`` are ``YYYY-MM`` labels or ``(year, month)`` pairs.  An explicit list is a
    request: a cohort without a feature table raises ``FileNotFoundError`` instead of
    silently shortening the panel.  With ``cohorts=None`` every cached table is read.
    """
    root = cache_dir("e3") / "features"
    if cohorts is None:
        labels = sorted(path.stem for path in root.glob("*.parquet"))
    else:
        labels = [runner.month_label(runner.as_month(month)) for month in cohorts]
    frames = []
    for label in labels:
        path = root / f"{label}.parquet"
        if cohorts is not None and not path.exists():
            raise FileNotFoundError(
                f"feature table {path} is missing for cohort {label}; rebuild the feature "
                "cache")
        if path.exists():
            frames.append(pd.read_parquet(path))
    if not frames:
        return pd.DataFrame(columns=[*KEY_COLUMNS, *FEATURE_COLUMNS])
    return pd.concat(frames, ignore_index=True)


# --------------------------------------------------------------------------------------
# The runner selection that builds the features
# --------------------------------------------------------------------------------------
def candidate_selection_factory(*, candidates: int = 200, siccodes=None,
                                write: bool = True, features: str = ""):
    """The runner selection: the paper's top ``candidates`` pairs, features written as it runs.

    The pairs returned are the paper's ranking untouched, so the runner simulates exactly the
    candidates the features describe; the feature table is a side effect of the one cohort
    load the runner already pays for.  ``features`` is the caller's provenance digest (the
    feature inputs the cache was built from); it is not a selection parameter and is ignored
    here, so the spec can carry it without a wrapper in another module.
    """
    del features

    def select(prices: pd.DataFrame, context: runner.SelectionContext) -> pd.DataFrame:
        pool = context.candidates.head(int(candidates)).copy()
        if write and len(pool):
            table = candidate_features(prices, context, pool, siccodes=siccodes)
            write_features((context.year, context.month), table)
        return pool

    return select
