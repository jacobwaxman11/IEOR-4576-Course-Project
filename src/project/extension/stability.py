"""E4: stability-monitoring exit rule on distance pairs.

Trades the paper's distance pairs with the standard two-sigma entry rule, plus a causal
trailing monitor that closes and suspends any pair whose formation-year relationship breaks
during the six-month trading window.  Because the pair ranking and entry trigger match E2's
``distance`` baseline, comparing against ``distance`` isolates the stability exit rule.

Design
------
1. **Monitor signals.** Evaluated at each trading day's close using data up to that close
   only, over a trailing window of ``W`` trading days (default 60) reaching back into the
   12-month formation window:

   * *Correlation break:* trailing return correlation of the two legs falls below
     ``corr_mult`` (0.5) times its formation-year value.
   * *Spread volatility:* trailing standard deviation of daily changes in the normalized-price
     spread rises above ``vol_mult`` (2.0) times its formation-year value.
   * *Mean reversion lost:* :func:`project.extension.ml_features.half_life` over the trailing
     spread window is ``NaN`` or exceeds ``W``.
   * *Factor exposure drift:* ``|beta_1 - beta_2|`` on the daily market return moves more than
     ``beta_drift`` (0.5) away from its formation-year value, using CRSP's daily
     value-weighted index return (``vwretd``) from ``project.data.DAILY_INDEX_FILE`` with
     French's daily ``Mkt-RF`` as fallback.

   A pair is confirmed unstable on the first trading day where at least ``K`` of the four
   signals breach on ``C`` consecutive trading days (defaults ``K=2, C=5``), and stays
   flagged for the remainder of the cohort.

2. **Kernel reuse.** :func:`project.models.prepare_cohort_arrays` builds the cohort arrays;
   each pair gets private copies of its two leg columns (``0, 2, 4, ...`` and
   ``1, 3, 5, ...``), a ``(days x 2n)`` boolean recall matrix marks each flagged pair from its
   confirmation day onward, and flat pairs are prevented from opening later by capping both
   columns' ``last_valid`` at ``min(real_last_valid, confirmation_day + wait)``.  Running
   :func:`project.models.simulate_prepared_cohort` with
   ``recall=table, recall_lock=True, recall_either=True`` closes open flagged pairs on the
   confirmation day (``wait=0``) or the next trading day (``wait=1``), locks them against
   reopening, and reproduces ``simulate_cohort`` bit-for-bit when no pair is flagged.
   ``"recalled"`` closes in the trade log are relabelled ``"unstable"``.

3. **Tuning.** Eight grid configurations (``W in {40, 60}``, ``K in {1, 2}``,
   ``C in {3, 5}``; multipliers fixed at ``0.5 / 2.0 / 0.5``) are simulated over the
   train and validate cohorts only (``1963-07..2002-12``).  The winner is chosen on ``train``
   by top-20 committed-capital mean monthly return at ``wait=1`` (tie-break: Sharpe),
   checked on ``validate``, logged to ``results/extension/e4/tables/configs_tried.csv`` and
   ``selection.json``, and simulated over ``test`` (``2003-01..2026-03``) once.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

import numba
import numpy as np
import pandas as pd

from project.data import DAILY_INDEX_FILE, load_daily, trading_calendar
from project.evaluation import PORTFOLIOS, summary_stats
from project.extension import cache_dir, ext_config, newey_west_lags, results_dir, runner
from project.extension.ml_features import MAX_HALF_LIFE_DAYS, MIN_BETA_DAYS, half_life
from project.extension.selection import (
    differences as selection_differences,
)
from project.extension.selection import (
    distance as distance_selection,
)
from project.extension.selection import (
    plot_cumulative,
)
from project.extension.selection import (
    summarize as selection_summarize,
)
from project.features import normalized_prices
from project.models import (
    CohortResult,
    PreparedCohort,
    _empty_result,
    prepare_cohort_arrays,
    simulate_prepared_cohort,
    wrap_prepared_result,
)

EXPERIMENT = "e4"
TUNE_CACHE = "e4_tune"
BASELINE = "distance"
SIMULATE_HOOK = "project.extension.stability:simulate_hook"

DEFAULT_MONITOR: dict[str, float | int] = {
    "window": 60,
    "min_breaches": 2,
    "confirm_days": 5,
    "corr_mult": 0.5,
    "vol_mult": 2.0,
    "beta_drift": 0.5,
}

DEFAULT_GRID: dict[str, list[int]] = {
    "windows": [40, 60],
    "min_breaches": [1, 2],
    "confirm_days": [3, 5],
}


def monitor_settings(overrides: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Resolved monitor parameters from ``extension.e4_stability.monitor`` plus ``overrides``."""
    try:
        cfg = ext_config(EXPERIMENT) or {}
    except KeyError:
        cfg = {}
    monitor_block = dict(cfg.get("monitor") or {})
    merged: dict[str, Any] = {**DEFAULT_MONITOR, **monitor_block}
    if overrides:
        for key, value in overrides.items():
            if value is not None:
                merged[key] = value
    window = int(merged["window"])
    min_breaches = int(merged["min_breaches"])
    confirm_days = int(merged["confirm_days"])
    corr_mult = float(merged["corr_mult"])
    vol_mult = float(merged["vol_mult"])
    beta_drift = float(merged["beta_drift"])
    if window < 10:
        raise ValueError(f"window must be at least 10 days, got {window}")
    if not 1 <= min_breaches <= 4:
        raise ValueError(f"min_breaches must be in 1..4, got {min_breaches}")
    if confirm_days < 1:
        raise ValueError(f"confirm_days must be >= 1, got {confirm_days}")
    return {
        "window": window,
        "min_breaches": min_breaches,
        "confirm_days": confirm_days,
        "corr_mult": corr_mult,
        "vol_mult": vol_mult,
        "beta_drift": beta_drift,
    }


def config_name(window: int, min_breaches: int, confirm_days: int) -> str:
    """Stable identifier for one ``(W, K, C)`` grid configuration."""
    return f"w{int(window)}_k{int(min_breaches)}_c{int(confirm_days)}"


def config_grid(cfg: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    """At most eight ``(W, K, C)`` configurations from ``extension.e4_stability.grid``."""
    cfg = (ext_config(EXPERIMENT) if cfg is None else cfg) or {}
    grid = dict(DEFAULT_GRID)
    grid.update(cfg.get("grid") or {})
    base = monitor_settings()
    out: list[dict[str, Any]] = []
    for window in grid["windows"]:
        for min_breaches in grid["min_breaches"]:
            for confirm_days in grid["confirm_days"]:
                params = {
                    **base,
                    "window": int(window),
                    "min_breaches": int(min_breaches),
                    "confirm_days": int(confirm_days),
                }
                params["config_name"] = config_name(
                    params["window"], params["min_breaches"], params["confirm_days"]
                )
                out.append(params)
    if len(out) > 8:
        raise ValueError(f"E4 grid allows at most 8 configurations, got {len(out)}")
    return out


def distance_selection_factory(**_params: Any) -> Callable:
    """Selection factory returning E2's ``distance`` pairs while recording ``_params``."""
    return distance_selection


# --------------------------------------------------------------------------------------
# Market index loader
# --------------------------------------------------------------------------------------
@lru_cache(maxsize=4)
def _read_crsp_vwretd(path_str: str, size: int, mtime_ns: int) -> pd.Series:
    del size, mtime_ns
    frame = pd.read_parquet(path_str, columns=["dlycaldt", "vwretd"])
    dates = pd.DatetimeIndex(pd.to_datetime(frame["dlycaldt"]), name="date")
    series = pd.Series(frame["vwretd"].to_numpy(dtype=float), index=dates, name="vwretd")
    return series[~series.index.duplicated(keep="last")].sort_index()


def load_market_returns() -> pd.Series:
    """Daily market return: CRSP ``vwretd`` when present, else French's daily ``Mkt-RF``."""
    if DAILY_INDEX_FILE.exists():
        stat = DAILY_INDEX_FILE.stat()
        return _read_crsp_vwretd(str(DAILY_INDEX_FILE), int(stat.st_size), int(stat.st_mtime_ns))
    from project.extension.ml_features import load_daily_market

    daily = load_daily_market()
    return daily["Mkt-RF"].astype(float).sort_index()


# --------------------------------------------------------------------------------------
# Pure-numpy single-pair signals (reference and unit-test surface)
# --------------------------------------------------------------------------------------
def _pearson_corr_1d(x: np.ndarray, y: np.ndarray) -> float:
    ok = np.isfinite(x) & np.isfinite(y)
    if int(ok.sum()) < 3:
        return float("nan")
    xo = x[ok]
    yo = y[ok]
    dx = xo - xo.mean()
    dy = yo - yo.mean()
    vx = float((dx * dx).sum())
    vy = float((dy * dy).sum())
    if vx <= 0.0 or vy <= 0.0:
        return float("nan")
    return float((dx @ dy) / np.sqrt(vx * vy))


def _diff_std_1d(spread: np.ndarray) -> float:
    if spread.size < 3:
        return float("nan")
    delta = np.diff(spread)
    ok = np.isfinite(delta)
    n = int(ok.sum())
    if n < 2:
        return float("nan")
    vals = delta[ok]
    centered = vals - vals.mean()
    return float(np.sqrt(float((centered * centered).sum()) / (n - 1)))


def _ols_beta_1d(leg: np.ndarray, market: np.ndarray, min_obs: int) -> float:
    ok = np.isfinite(leg) & np.isfinite(market)
    if int(ok.sum()) < min_obs:
        return float("nan")
    x = market[ok]
    y = leg[ok]
    xc = x - x.mean()
    denom = float((xc * xc).sum())
    if denom <= 0.0:
        return float("nan")
    return float(((y - y.mean()) @ xc) / denom)


def correlation_break_signal(
    r1_form,
    r2_form,
    r1_trade,
    r2_trade,
    *,
    window: int = 60,
    corr_mult: float = 0.5,
) -> np.ndarray:
    """Signal 1: trailing ``window``-day return correlation ``< corr_mult * formation_corr``."""
    r1f = np.asarray(r1_form, dtype=float)
    r2f = np.asarray(r2_form, dtype=float)
    r1t = np.asarray(r1_trade, dtype=float)
    r2t = np.asarray(r2_trade, dtype=float)
    F, T = r1f.size, r1t.size
    out = np.zeros(T, dtype=bool)
    c_form = _pearson_corr_1d(r1f, r2f)
    if not np.isfinite(c_form):
        return out
    r1 = np.concatenate([r1f, r1t])
    r2 = np.concatenate([r2f, r2t])
    threshold = float(corr_mult) * c_form
    W = int(window)
    for t in range(T):
        end = F + t + 1
        start = max(0, end - W)
        c_trail = _pearson_corr_1d(r1[start:end], r2[start:end])
        if np.isfinite(c_trail) and c_trail < threshold:
            out[t] = True
    return out


def spread_volatility_signal(
    s_form,
    s_trade,
    *,
    window: int = 60,
    vol_mult: float = 2.0,
) -> np.ndarray:
    """Signal 2: trailing ``std(diff(spread))`` ``> vol_mult * formation_std(diff(spread))``."""
    sf = np.asarray(s_form, dtype=float)
    st = np.asarray(s_trade, dtype=float)
    F, T = sf.size, st.size
    out = np.zeros(T, dtype=bool)
    v_form = _diff_std_1d(sf)
    if not np.isfinite(v_form) or v_form <= 0.0:
        return out
    full = np.concatenate([sf, st])
    threshold = float(vol_mult) * v_form
    W = int(window)
    for t in range(T):
        end = F + t + 1
        start = max(0, end - W)
        v_trail = _diff_std_1d(full[start:end])
        if np.isfinite(v_trail) and v_trail > threshold:
            out[t] = True
    return out


def mean_reversion_lost_signal(
    s_form,
    s_trade,
    *,
    window: int = 60,
) -> np.ndarray:
    """Signal 3: trailing ``half_life`` is ``NaN`` or exceeds ``window``."""
    sf = np.asarray(s_form, dtype=float)
    st = np.asarray(s_trade, dtype=float)
    F, T = sf.size, st.size
    out = np.zeros(T, dtype=bool)
    full = np.concatenate([sf, st])
    W = int(window)
    for t in range(T):
        end = F + t + 1
        start = max(0, end - W)
        hl = half_life(full[start:end])
        if not np.isfinite(hl) or hl > W:
            out[t] = True
    return out


def beta_drift_signal(
    r1_form,
    r2_form,
    mkt_form,
    r1_trade,
    r2_trade,
    mkt_trade,
    *,
    window: int = 60,
    beta_drift: float = 0.5,
) -> np.ndarray:
    """Signal 4: ``||beta_1 - beta_2|_trail - |beta_1 - beta_2|_form| > beta_drift``."""
    r1f = np.asarray(r1_form, dtype=float)
    r2f = np.asarray(r2_form, dtype=float)
    mf = np.asarray(mkt_form, dtype=float)
    r1t = np.asarray(r1_trade, dtype=float)
    r2t = np.asarray(r2_trade, dtype=float)
    mt = np.asarray(mkt_trade, dtype=float)
    F, T = r1f.size, r1t.size
    out = np.zeros(T, dtype=bool)
    min_form = min(int(MIN_BETA_DAYS), max(10, F // 2))
    b1f = _ols_beta_1d(r1f, mf, min_form)
    b2f = _ols_beta_1d(r2f, mf, min_form)
    gap_form = abs(b1f - b2f)
    if not np.isfinite(gap_form):
        return out
    r1 = np.concatenate([r1f, r1t])
    r2 = np.concatenate([r2f, r2t])
    mkt = np.concatenate([mf, mt])
    W = int(window)
    limit = float(beta_drift)
    for t in range(T):
        end = F + t + 1
        start = max(0, end - W)
        min_trail = min(int(MIN_BETA_DAYS), max(10, (end - start) // 2))
        b1 = _ols_beta_1d(r1[start:end], mkt[start:end], min_trail)
        b2 = _ols_beta_1d(r2[start:end], mkt[start:end], min_trail)
        gap_trail = abs(b1 - b2)
        if np.isfinite(gap_trail) and abs(gap_trail - gap_form) > limit:
            out[t] = True
    return out


def confirm_breaches(
    signals: np.ndarray,
    *,
    min_breaches: int = 2,
    confirm_days: int = 5,
) -> int:
    """First 0-based trading day where ``>= min_breaches`` signals hold for ``confirm_days``."""
    matrix = np.asarray(signals, dtype=bool)
    if matrix.ndim != 2 or matrix.shape[1] != 4:
        raise ValueError(f"signals must have shape (T, 4), got {matrix.shape}")
    counts = matrix.sum(axis=1)
    streak = 0
    for t in range(matrix.shape[0]):
        if int(counts[t]) >= int(min_breaches):
            streak += 1
            if streak >= int(confirm_days):
                return int(t)
        else:
            streak = 0
    return -1


# --------------------------------------------------------------------------------------
# Compiled cohort monitor kernel (exact match to the 4 single-pair signals)
# --------------------------------------------------------------------------------------
@numba.njit(cache=True, error_model="numpy")
def _corr_nb(x, y):
    n = 0
    sx = 0.0
    sy = 0.0
    for i in range(x.shape[0]):
        xi = x[i]
        yi = y[i]
        if np.isfinite(xi) and np.isfinite(yi):
            n += 1
            sx += xi
            sy += yi
    if n < 3:
        return np.nan
    mx = sx / n
    my = sy / n
    vx = 0.0
    vy = 0.0
    cov = 0.0
    for i in range(x.shape[0]):
        xi = x[i]
        yi = y[i]
        if np.isfinite(xi) and np.isfinite(yi):
            dx = xi - mx
            dy = yi - my
            vx += dx * dx
            vy += dy * dy
            cov += dx * dy
    if vx <= 0.0 or vy <= 0.0:
        return np.nan
    return cov / np.sqrt(vx * vy)


@numba.njit(cache=True, error_model="numpy")
def _diff_std_and_hl_nb(spread, max_hl):
    m = spread.shape[0]
    if m < 3:
        return np.nan, np.nan
    n_ds = 0
    sum_ds = 0.0
    n_hl = 0
    sum_lag = 0.0
    sum_y = 0.0
    for i in range(m - 1):
        s0 = spread[i]
        s1 = spread[i + 1]
        d = s1 - s0
        if np.isfinite(d):
            n_ds += 1
            sum_ds += d
            if np.isfinite(s0):
                n_hl += 1
                sum_lag += s0
                sum_y += d
    if n_ds < 2:
        std_ds = np.nan
    else:
        mean_ds = sum_ds / n_ds
        ss_ds = 0.0
        for i in range(m - 1):
            d = spread[i + 1] - spread[i]
            if np.isfinite(d):
                diff_d = d - mean_ds
                ss_ds += diff_d * diff_d
        std_ds = np.sqrt(ss_ds / (n_ds - 1))

    if m < 10 or n_hl < 10:
        return std_ds, np.nan
    mean_lag = sum_lag / n_hl
    mean_y = sum_y / n_hl
    denom = 0.0
    numer = 0.0
    for i in range(m - 1):
        s0 = spread[i]
        d = spread[i + 1] - s0
        if np.isfinite(d) and np.isfinite(s0):
            xc = s0 - mean_lag
            denom += xc * xc
            numer += (d - mean_y) * xc
    if denom <= 0.0:
        return std_ds, np.nan
    b = numer / denom
    if not np.isfinite(b) or b >= 0.0 or 1.0 + b <= 0.0:
        return std_ds, np.nan
    hl = -np.log(2.0) / np.log1p(b)
    if hl > max_hl:
        hl = np.nan
    return std_ds, hl


@numba.njit(cache=True, error_model="numpy")
def _beta_nb(leg, mkt, min_obs):
    n = 0
    sx = 0.0
    sy = 0.0
    for i in range(leg.shape[0]):
        yi = leg[i]
        xi = mkt[i]
        if np.isfinite(yi) and np.isfinite(xi):
            n += 1
            sx += xi
            sy += yi
    if n < min_obs:
        return np.nan
    mx = sx / n
    my = sy / n
    denom = 0.0
    numer = 0.0
    for i in range(leg.shape[0]):
        yi = leg[i]
        xi = mkt[i]
        if np.isfinite(yi) and np.isfinite(xi):
            xc = xi - mx
            denom += xc * xc
            numer += (yi - my) * xc
    if denom <= 0.0:
        return np.nan
    return numer / denom


@numba.njit(cache=True, error_model="numpy")
def _monitor_cohort_kernel(
    R_full,
    P_full,
    mkt_full,
    F,
    col1,
    col2,
    window,
    min_breaches,
    confirm_days,
    corr_mult,
    vol_mult,
    beta_drift,
    min_beta_days,
    max_hl,
):
    total = R_full.shape[0]
    T = total - F
    n = col1.shape[0]
    confirmed = np.full(n, -1, dtype=np.int64)
    if T <= 0 or n == 0:
        return confirmed

    min_form_beta = min_beta_days
    half_form = max(F // 2, 10)
    min_form_beta = min(min_form_beta, half_form)

    mkt_form = mkt_full[:F]
    n_stocks = R_full.shape[1]
    form_betas = np.full(n_stocks, np.nan)
    for j in range(n_stocks):
        form_betas[j] = _beta_nb(R_full[:F, j], mkt_form, min_form_beta)

    spread_buf = np.empty(total, dtype=np.float64)
    for k in range(n):
        c1 = col1[k]
        c2 = col2[k]
        for u in range(total):
            spread_buf[u] = P_full[u, c1] - P_full[u, c2]

        corr_form = _corr_nb(R_full[:F, c1], R_full[:F, c2])
        has_corr = np.isfinite(corr_form)
        corr_thresh = corr_mult * corr_form

        vol_form, _ = _diff_std_and_hl_nb(spread_buf[:F], max_hl)
        has_vol = np.isfinite(vol_form) and vol_form > 0.0
        vol_thresh = vol_mult * vol_form

        b1f = form_betas[c1]
        b2f = form_betas[c2]
        gap_form = np.abs(b1f - b2f)
        has_beta = np.isfinite(gap_form)

        streak = 0
        for t in range(T):
            end = F + t + 1
            start = max(end - window, 0)
            breaches = 0

            if has_corr:
                c_tr = _corr_nb(R_full[start:end, c1], R_full[start:end, c2])
                if np.isfinite(c_tr) and c_tr < corr_thresh:
                    breaches += 1

            v_tr, hl_tr = _diff_std_and_hl_nb(spread_buf[start:end], max_hl)
            if has_vol and np.isfinite(v_tr) and v_tr > vol_thresh:
                breaches += 1

            if (not np.isfinite(hl_tr)) or (hl_tr > window):
                breaches += 1

            if has_beta:
                min_tr = min(max((end - start) // 2, 10), min_beta_days)
                b1 = _beta_nb(R_full[start:end, c1], mkt_full[start:end], min_tr)
                b2 = _beta_nb(R_full[start:end, c2], mkt_full[start:end], min_tr)
                gap_tr = np.abs(b1 - b2)
                if np.isfinite(gap_tr) and np.abs(gap_tr - gap_form) > beta_drift:
                    breaches += 1

            if breaches >= min_breaches:
                streak += 1
                if streak >= confirm_days:
                    confirmed[k] = t
                    break
            else:
                streak = 0
    return confirmed


# --------------------------------------------------------------------------------------
# Cohort monitor + kernel execution
# --------------------------------------------------------------------------------------
def compute_confirmation_days(
    pairs: pd.DataFrame,
    formation_returns: pd.DataFrame,
    trade_returns: pd.DataFrame,
    *,
    start_levels: pd.Series | None = None,
    market_returns: pd.Series | None = None,
    params: Mapping[str, Any] | None = None,
) -> np.ndarray:
    """0-based confirmation day per pair (``-1`` when never flagged during the cohort)."""
    cfg = monitor_settings(params)
    n = len(pairs)
    T = len(trade_returns.index)
    if n == 0 or T == 0:
        return np.full(n, -1, dtype=np.int64)

    permnos = np.unique(
        np.concatenate([pairs["permno_1"].to_numpy(), pairs["permno_2"].to_numpy()])
    )
    form_rets = formation_returns.reindex(columns=permnos).astype(float)
    trade_rets = trade_returns.reindex(columns=permnos).astype(float)
    F = len(form_rets.index)
    if F == 0:
        return np.full(n, -1, dtype=np.int64)

    p_form = normalized_prices(form_rets).to_numpy(dtype=np.float64)
    r_trade_clean = np.nan_to_num(trade_rets.to_numpy(dtype=np.float64), nan=0.0)
    if start_levels is not None:
        levels = pd.Series(start_levels, dtype=float).reindex(permnos).to_numpy(dtype=np.float64)
        # Scale formation normalized prices if a caller supplied custom start_levels, keeping
        # the formation-to-trading spread continuous on day 0.
        last_form = p_form[-1]
        scale = np.where((last_form > 0.0) & np.isfinite(levels), levels / last_form, 1.0)
        p_form = p_form * scale
        base_levels = levels
    else:
        base_levels = p_form[-1]
    p_trade = np.cumprod(1.0 + r_trade_clean, axis=0) * base_levels

    R_full = np.ascontiguousarray(
        np.vstack([form_rets.to_numpy(dtype=np.float64), trade_rets.to_numpy(dtype=np.float64)]),
        dtype=np.float64,
    )
    P_full = np.ascontiguousarray(np.vstack([p_form, p_trade]), dtype=np.float64)

    mkt = load_market_returns() if market_returns is None else pd.Series(market_returns, dtype=float)
    mkt_form = mkt.reindex(pd.DatetimeIndex(form_rets.index)).to_numpy(dtype=np.float64)
    mkt_trade = mkt.reindex(pd.DatetimeIndex(trade_rets.index)).to_numpy(dtype=np.float64)
    mkt_full = np.ascontiguousarray(np.concatenate([mkt_form, mkt_trade]), dtype=np.float64)

    col1 = np.searchsorted(permnos, pairs["permno_1"].to_numpy()).astype(np.int64)
    col2 = np.searchsorted(permnos, pairs["permno_2"].to_numpy()).astype(np.int64)

    return _monitor_cohort_kernel(
        R_full,
        P_full,
        mkt_full,
        int(F),
        col1,
        col2,
        int(cfg["window"]),
        int(cfg["min_breaches"]),
        int(cfg["confirm_days"]),
        float(cfg["corr_mult"]),
        float(cfg["vol_mult"]),
        float(cfg["beta_drift"]),
        int(MIN_BETA_DAYS),
        float(MAX_HALF_LIFE_DAYS),
    )


def simulate_with_confirmation(
    pairs: pd.DataFrame,
    trade_returns: pd.DataFrame,
    terminal: pd.DataFrame,
    confirmation_days: np.ndarray,
    *,
    wait: int = 0,
    start_levels: pd.Series | None = None,
    trigger_mult: float = 2.0,
) -> CohortResult:
    """Run the unchanged GGR kernel with per-pair columns and stability flags."""
    if pairs.empty or len(trade_returns.index) == 0:
        return _empty_result(trade_returns.index)
    confirmed = np.asarray(confirmation_days, dtype=np.int64)
    if confirmed.shape != (len(pairs),):
        raise ValueError(
            f"confirmation_days length {confirmed.shape} != len(pairs) {len(pairs)}"
        )

    prepared = prepare_cohort_arrays(pairs, trade_returns, terminal, start_levels)
    n = len(pairs)
    T = len(prepared.dates)
    cols = np.column_stack((prepared.col1, prepared.col2)).ravel()
    last_valid = prepared.last_valid[cols].copy()
    table = np.zeros((T, 2 * n), dtype=np.bool_)

    flagged = np.flatnonzero((confirmed >= 0) & (confirmed < T))
    for k in flagged:
        day = int(confirmed[k])
        c_left = 2 * int(k)
        c_right = c_left + 1
        table[day:, c_left] = True
        table[day:, c_right] = True
        cap_day = day + int(wait)
        last_valid[c_left] = min(last_valid[c_left], cap_day)
        last_valid[c_right] = min(last_valid[c_right], cap_day)

    duplicated = PreparedCohort(
        dates=prepared.dates,
        permnos=prepared.permnos[cols],
        R=np.ascontiguousarray(prepared.R[:, cols], dtype=np.float64),
        term=np.ascontiguousarray(prepared.term[:, cols]),
        last_valid=last_valid,
        P=np.ascontiguousarray(prepared.P[:, cols], dtype=np.float64),
        col1=np.arange(0, 2 * n, 2, dtype=np.int64),
        col2=np.arange(1, 2 * n, 2, dtype=np.int64),
        sigma=prepared.sigma,
        ranks=prepared.ranks,
    )
    kernel_result = simulate_prepared_cohort(
        duplicated,
        wait=int(wait),
        recall=table,
        recall_lock=True,
        recall_either=True,
        trigger_mult=float(trigger_mult),
    )
    result = wrap_prepared_result(duplicated, kernel_result)
    if len(result.trades):
        reasons = result.trades["reason"].to_numpy(dtype=object).copy()
        reasons[reasons == "recalled"] = "unstable"
        result.trades = result.trades.copy()
        result.trades["reason"] = reasons
    return result


# --------------------------------------------------------------------------------------
# Runner hook and simulator factory (with wait-0 / wait-1 cohort caching)
# --------------------------------------------------------------------------------------
_HOOK_CACHE: dict[str, Any] = {"key": None, "formation": None, "confirmed": {}}


def _formation_window(first_trade_day) -> tuple[pd.Timestamp, pd.Timestamp]:
    month = pd.Period(pd.Timestamp(first_trade_day), freq="M")
    return (month - 12).start_time.normalize(), (month - 1).end_time.normalize()


def _load_formation(window: tuple[pd.Timestamp, pd.Timestamp], legs) -> pd.DataFrame:
    start, end = window
    calendar = trading_calendar(start, end)
    if len(calendar) == 0:
        raise ValueError(f"no formation days between {start.date()} and {end.date()}")
    if not legs:
        return pd.DataFrame(index=calendar)
    traded = load_daily(start, end, ["permno", "date", "ret"], permnos=list(legs))
    return traded.pivot(index="date", columns="permno", values="ret").reindex(
        index=calendar, columns=list(legs)
    )


def _clear_hook_cache() -> None:
    """Reset the single-cohort hook cache (used in tests)."""
    _HOOK_CACHE["key"] = None
    _HOOK_CACHE["formation"] = None
    _HOOK_CACHE["confirmed"] = {}


def _cached_confirmation_days(
    pairs: pd.DataFrame,
    trade_returns: pd.DataFrame,
    start_levels: pd.Series | None,
    cfg: Mapping[str, Any],
    *,
    formation_returns: pd.DataFrame | None = None,
    market_returns: pd.Series | None = None,
) -> np.ndarray:
    if formation_returns is not None or market_returns is not None:
        assert formation_returns is not None
        return compute_confirmation_days(
            pairs,
            formation_returns,
            trade_returns,
            start_levels=start_levels,
            market_returns=market_returns,
            params=cfg,
        )

    legs = tuple(sorted({
        int(p) for p in np.concatenate([pairs["permno_1"].to_numpy(), pairs["permno_2"].to_numpy()])
    }))
    window = _formation_window(trade_returns.index[0])
    pair_key = (
        len(pairs),
        int(pairs["permno_1"].iloc[0]),
        int(pairs["permno_2"].iloc[0]),
        int(pairs["permno_1"].iloc[-1]),
        int(pairs["permno_2"].iloc[-1]),
        float(pairs["distance"].sum()),
    )
    cohort_key = (window, (pd.Timestamp(trade_returns.index[0]), len(trade_returns)), legs, pair_key)
    if _HOOK_CACHE["key"] != cohort_key:
        _HOOK_CACHE["key"] = cohort_key
        _HOOK_CACHE["formation"] = _load_formation(window, legs)
        _HOOK_CACHE["confirmed"] = {}

    param_key = (
        int(cfg["window"]),
        int(cfg["min_breaches"]),
        int(cfg["confirm_days"]),
        float(cfg["corr_mult"]),
        float(cfg["vol_mult"]),
        float(cfg["beta_drift"]),
    )
    confirmed_map: dict[tuple, np.ndarray] = _HOOK_CACHE["confirmed"]
    if param_key not in confirmed_map:
        confirmed_map[param_key] = compute_confirmation_days(
            pairs,
            _HOOK_CACHE["formation"],
            trade_returns,
            start_levels=start_levels,
            params=cfg,
        )
    return confirmed_map[param_key]


def make_simulator(
    params: Mapping[str, Any] | None = None,
    *,
    formation_returns: pd.DataFrame | None = None,
    market_returns: pd.Series | None = None,
) -> Callable:
    """Build a ``simulate_cohort``-compatible callable for a monitor configuration."""
    local_cache: dict[tuple, np.ndarray] = {}

    def simulate(
        pairs: pd.DataFrame,
        trade_returns: pd.DataFrame,
        terminal: pd.DataFrame,
        *,
        wait: int = 0,
        start_levels: pd.Series | None = None,
        trigger_mult: float = 2.0,
        **_unused_engine_options: Any,
    ) -> CohortResult:
        if pairs.empty or len(trade_returns.index) == 0:
            return _empty_result(trade_returns.index)
        cfg = monitor_settings(params)
        if formation_returns is not None:
            key = (
                len(pairs),
                tuple(int(r) for r in pairs["rank"].to_numpy()),
                len(trade_returns.index),
                int(cfg["window"]),
                int(cfg["min_breaches"]),
                int(cfg["confirm_days"]),
                float(cfg["corr_mult"]),
                float(cfg["vol_mult"]),
                float(cfg["beta_drift"]),
            )
            if key not in local_cache:
                local_cache[key] = compute_confirmation_days(
                    pairs,
                    formation_returns,
                    trade_returns,
                    start_levels=start_levels,
                    market_returns=market_returns,
                    params=cfg,
                )
            confirmed = local_cache[key]
        else:
            confirmed = _cached_confirmation_days(pairs, trade_returns, start_levels, cfg)
        return simulate_with_confirmation(
            pairs,
            trade_returns,
            terminal,
            confirmed,
            wait=wait,
            start_levels=start_levels,
            trigger_mult=trigger_mult,
        )

    return simulate


def simulate_hook(
    pairs: pd.DataFrame,
    trade_returns: pd.DataFrame,
    terminal: pd.DataFrame,
    *,
    wait: int,
    start_levels: pd.Series | None = None,
    trigger_mult: float = 2.0,
) -> CohortResult:
    """Runner ``simulate`` hook using ``extension.e4_stability.monitor`` defaults."""
    if pairs.empty or len(trade_returns.index) == 0:
        return _empty_result(trade_returns.index)
    cfg = monitor_settings()
    confirmed = _cached_confirmation_days(pairs, trade_returns, start_levels, cfg)
    return simulate_with_confirmation(
        pairs,
        trade_returns,
        terminal,
        confirmed,
        wait=wait,
        start_levels=start_levels,
        trigger_mult=trigger_mult,
    )


def _make_grid_hook(window: int, min_breaches: int, confirm_days: int) -> Callable:
    def _hook(
        pairs: pd.DataFrame,
        trade_returns: pd.DataFrame,
        terminal: pd.DataFrame,
        *,
        wait: int,
        start_levels: pd.Series | None = None,
        trigger_mult: float = 2.0,
    ) -> CohortResult:
        if pairs.empty or len(trade_returns.index) == 0:
            return _empty_result(trade_returns.index)
        cfg = monitor_settings({
            "window": window,
            "min_breaches": min_breaches,
            "confirm_days": confirm_days,
        })
        confirmed = _cached_confirmation_days(pairs, trade_returns, start_levels, cfg)
        return simulate_with_confirmation(
            pairs,
            trade_returns,
            terminal,
            confirmed,
            wait=wait,
            start_levels=start_levels,
            trigger_mult=trigger_mult,
        )

    name = f"simulate_{config_name(window, min_breaches, confirm_days)}"
    _hook.__name__ = name
    _hook.__qualname__ = name
    _hook.__module__ = __name__
    return _hook


for _w in (40, 60):
    for _k in (1, 2):
        for _c in (3, 5):
            _attr = f"simulate_{config_name(_w, _k, _c)}"
            globals()[_attr] = _make_grid_hook(_w, _k, _c)


def grid_simulate_spec(window: int, min_breaches: int, confirm_days: int) -> str:
    """Importable ``module:attribute`` simulate spec for one grid configuration."""
    attr = f"simulate_{config_name(window, min_breaches, confirm_days)}"
    if attr not in globals():
        globals()[attr] = _make_grid_hook(window, min_breaches, confirm_days)
    return f"project.extension.stability:{attr}"


# --------------------------------------------------------------------------------------
# Tuning, trade-level decomposition, and summary outputs
# --------------------------------------------------------------------------------------
def _series(frame: pd.DataFrame, method: str, wait: int, portfolio: str, capital: str) -> pd.Series:
    part = frame[
        (frame["method"] == method)
        & (frame["wait"] == wait)
        & (frame["portfolio"] == portfolio)
        & (frame["capital"] == capital)
    ]
    if part.empty:
        return pd.Series(dtype=float)
    return pd.Series(
        part["monthly_return"].to_numpy(dtype=float),
        index=pd.DatetimeIndex(part["month_end"]),
    ).sort_index()


def _window_slice(series: pd.Series, low: str, high: str) -> pd.Series:
    if series.empty:
        return series
    keys = series.index.strftime("%Y-%m")
    return series[(keys >= low) & (keys <= high)]


def _sharpe(series: pd.Series) -> float:
    vals = series.dropna()
    if len(vals) < 2:
        return float("nan")
    sd = float(vals.std(ddof=1))
    if not np.isfinite(sd) or sd <= 0.0:
        return float("nan")
    return float(vals.mean()) / sd * np.sqrt(12.0)


def score_grid(
    monthly: pd.DataFrame,
    grid: list[dict[str, Any]],
    splits: Mapping[str, Any],
    *,
    nw_lags: int = 6,
    portfolio: str = "top20",
    wait: int = 1,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Score every grid configuration on ``train`` and ``validate`` and pick the winner."""
    rows: list[dict[str, Any]] = []
    for index, cfg in enumerate(grid):
        name = str(cfg["config_name"])
        row: dict[str, Any] = {
            "config_index": index,
            "config_name": name,
            "window": int(cfg["window"]),
            "min_breaches": int(cfg["min_breaches"]),
            "confirm_days": int(cfg["confirm_days"]),
            "corr_mult": float(cfg["corr_mult"]),
            "vol_mult": float(cfg["vol_mult"]),
            "beta_drift": float(cfg["beta_drift"]),
        }
        for split_name in ("train", "validate"):
            low, high = str(splits[split_name][0]), str(splits[split_name][1])
            for capital in ("committed", "employed"):
                s = _window_slice(_series(monthly, name, wait, portfolio, capital), low, high)
                row[f"{split_name}_months"] = len(s)
                if s.empty:
                    row[f"{split_name}_mean_{capital}"] = float("nan")
                    row[f"{split_name}_nw_t_{capital}"] = float("nan")
                    row[f"{split_name}_sharpe_{capital}"] = float("nan")
                else:
                    st = summary_stats(s, nw_lags=nw_lags)
                    row[f"{split_name}_mean_{capital}"] = float(st["mean"])
                    row[f"{split_name}_nw_t_{capital}"] = float(st["t_stat"])
                    row[f"{split_name}_sharpe_{capital}"] = _sharpe(s)
        rows.append(row)

    table = pd.DataFrame(rows)
    ranked = table.sort_values(
        ["train_mean_committed", "train_sharpe_committed", "config_index"],
        ascending=[False, False, True],
        na_position="last",
    )
    winner = ranked.iloc[0]
    chosen_name = str(winner["config_name"])
    table["chosen_on"] = "train"
    table["chosen"] = table["config_name"] == chosen_name
    chosen_info = {
        "config": chosen_name,
        "window": int(winner["window"]),
        "min_breaches": int(winner["min_breaches"]),
        "confirm_days": int(winner["confirm_days"]),
        "corr_mult": float(winner["corr_mult"]),
        "vol_mult": float(winner["vol_mult"]),
        "beta_drift": float(winner["beta_drift"]),
        "train_mean_committed": float(winner["train_mean_committed"]),
        "train_sharpe_committed": float(winner["train_sharpe_committed"]),
        "validate_mean_committed": float(winner["validate_mean_committed"]),
        "validate_sharpe_committed": float(winner["validate_sharpe_committed"]),
    }
    return table, chosen_info


def unstable_trade_analysis(
    e4_root: Path,
    chosen_name: str,
    baseline_root: Path,
    baseline_name: str,
    start: str,
    end: str,
    splits: Mapping[str, Any],
    *,
    waits: tuple[int, ...] = (1, 0),
    portfolios: tuple[str, ...] = ("top5", "top20", "101-120", "all"),
) -> pd.DataFrame:
    """Per split, wait and portfolio: unstable-close share and payoff vs baseline."""
    cohorts = runner.cohort_months(start, end)
    per_cohort: dict[tuple[str, int], tuple[int, pd.DataFrame, pd.DataFrame]] = {}
    for year, month in cohorts:
        label = runner.month_label((year, month))
        e4_dir = Path(e4_root) / chosen_name / label
        base_dir = Path(baseline_root) / baseline_name / label
        n_pairs = len(pd.read_parquet(e4_dir / "pairs.parquet", columns=["rank"]))
        for wait in waits:
            e4_tr = pd.read_parquet(e4_dir / f"w{wait}_trades.parquet")
            base_tr = pd.read_parquet(base_dir / f"w{wait}_trades.parquet")
            per_cohort[(label, int(wait))] = (n_pairs, e4_tr, base_tr)

    rows: list[dict[str, Any]] = []
    for split_name, bounds in splits.items():
        low, high = str(bounds[0]), str(bounds[1])
        split_labels = [
            runner.month_label(m) for m in cohorts if low <= runner.month_label(m) <= high
        ]
        for wait in waits:
            for portfolio in portfolios:
                ranks = PORTFOLIOS[portfolio]
                min_pairs = max(ranks) if ranks is not None else 1
                rank_set = set(ranks) if ranks is not None else None

                total_trades = 0
                unstable_diffs: list[float] = []
                unstable_payoffs: list[float] = []
                matched_base_payoffs: list[float] = []
                suspended_base_payoffs: list[float] = []
                included_cohorts = 0

                for label in split_labels:
                    n_pairs, e4_tr, base_tr = per_cohort[(label, int(wait))]
                    if n_pairs < min_pairs:
                        continue
                    included_cohorts += 1
                    if rank_set is not None:
                        e4_sub = e4_tr[e4_tr["rank"].isin(rank_set)]
                        base_sub = base_tr[base_tr["rank"].isin(rank_set)]
                    else:
                        e4_sub = e4_tr
                        base_sub = base_tr

                    total_trades += len(e4_sub)
                    if e4_sub.empty and base_sub.empty:
                        continue

                    e4_keys = set(
                        zip(e4_sub["rank"].astype(int), e4_sub["open_day"].astype(int))
                    )
                    base_lookup = {
                        (int(r), int(o)): float(p)
                        for r, o, p in zip(
                            base_sub["rank"], base_sub["open_day"], base_sub["payoff"]
                        )
                    }
                    unstable = e4_sub[e4_sub["reason"] == "unstable"]
                    for r, o, p_e4 in zip(
                        unstable["rank"], unstable["open_day"], unstable["payoff"]
                    ):
                        key = (int(r), int(o))
                        if key in base_lookup:
                            p_base = base_lookup[key]
                            unstable_payoffs.append(float(p_e4))
                            matched_base_payoffs.append(p_base)
                            unstable_diffs.append(float(p_e4) - p_base)

                    for r, o, p_base in zip(
                        base_sub["rank"], base_sub["open_day"], base_sub["payoff"]
                    ):
                        if (int(r), int(o)) not in e4_keys:
                            suspended_base_payoffs.append(float(p_base))

                diffs_arr = np.asarray(unstable_diffs, dtype=float)
                e4_arr = np.asarray(unstable_payoffs, dtype=float)
                base_arr = np.asarray(matched_base_payoffs, dtype=float)
                susp_arr = np.asarray(suspended_base_payoffs, dtype=float)

                avoided = diffs_arr[diffs_arr > 0.0]
                given_up = -diffs_arr[diffs_arr < 0.0]
                n_unstable = int(diffs_arr.size)

                rows.append({
                    "method": chosen_name,
                    "split": split_name,
                    "wait": int(wait),
                    "portfolio": portfolio,
                    "cohorts": included_cohorts,
                    "total_trades": total_trades,
                    "unstable_trades": n_unstable,
                    "share_unstable": (
                        n_unstable / total_trades if total_trades > 0 else float("nan")
                    ),
                    "mean_unstable_payoff": float(e4_arr.mean()) if n_unstable else float("nan"),
                    "mean_baseline_payoff": float(base_arr.mean()) if n_unstable else float("nan"),
                    "mean_payoff_diff": float(diffs_arr.mean()) if n_unstable else float("nan"),
                    "n_losses_avoided": int(avoided.size),
                    "losses_avoided_sum": float(avoided.sum()) if avoided.size else 0.0,
                    "losses_avoided_mean": float(avoided.mean()) if avoided.size else float("nan"),
                    "n_gains_given_up": int(given_up.size),
                    "gains_given_up_sum": float(given_up.sum()) if given_up.size else 0.0,
                    "gains_given_up_mean": (
                        float(given_up.mean()) if given_up.size else float("nan")
                    ),
                    "net_exit_payoff_diff_sum": float(diffs_arr.sum()) if n_unstable else 0.0,
                    "suspended_baseline_trades": int(susp_arr.size),
                    "suspended_baseline_payoff_sum": (
                        float(susp_arr.sum()) if susp_arr.size else 0.0
                    ),
                })
    return pd.DataFrame(rows)


def _baseline_cache(start: str, end: str, workers: int | None) -> tuple[Path, str]:
    """Reuse E2's ``distance`` cache when complete, else build ``distance`` under ``e4``."""
    root = cache_dir("runner")
    waits = runner.settings()["waits"]
    cohorts = runner.cohort_months(start, end)
    if all(runner._cohort_cached(root, "e2", BASELINE, y, m, waits) for y, m in cohorts):
        return root / "e2", BASELINE
    spec = runner.SelectionSpec(BASELINE, "project.extension.selection:distance_factory")
    runner.run_period(
        start, end, {BASELINE: spec}, end_month=end, cache_name=EXPERIMENT, workers=workers
    )
    return root / EXPERIMENT, BASELINE


def main(argv: list[str] | None = None) -> int:
    """``python scripts/04_extend.py e4 [--start YYYY-MM] [--end YYYY-MM] [--workers N]``."""
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(prog="04_extend.py e4", description=__doc__)
    parser.add_argument("--start", default=None, help="first cohort month YYYY-MM")
    parser.add_argument("--end", default=None, help="last cohort month YYYY-MM")
    parser.add_argument("--workers", type=int, default=None, help="cohort shard workers")
    parser.add_argument("--cache-name", default=EXPERIMENT, help="full-sample runner cache name")
    parser.add_argument("--tune-cache", default=TUNE_CACHE, help="train/validate tuning cache")
    args = parser.parse_args(argv)

    section = ext_config()
    cfg = ext_config(EXPERIMENT)
    splits = section["splits"]
    train_start = str(args.start or splits["train"][0])
    validate_end = str(splits["validate"][1])
    full_end = str(args.end or splits["test"][1])
    nw_lags = newey_west_lags()

    grid = config_grid(cfg)
    tune_end = min(validate_end, full_end)
    print(f"E4 tuning: {len(grid)} configurations over {train_start}..{tune_end}", flush=True)
    tune_frames: list[pd.DataFrame] = []
    for point in grid:
        name = str(point["config_name"])
        spec = runner.SelectionSpec(
            name,
            "project.extension.stability:distance_selection_factory",
            {
                "window": int(point["window"]),
                "min_breaches": int(point["min_breaches"]),
                "confirm_days": int(point["confirm_days"]),
            },
        )
        hook = grid_simulate_spec(point["window"], point["min_breaches"], point["confirm_days"])
        tune_frames.append(
            runner.run_period(
                train_start,
                tune_end,
                {name: spec},
                end_month=tune_end,
                cache_name=args.tune_cache,
                workers=args.workers,
                simulate=hook,
            )
        )
    tune_monthly = runner.aggregate(pd.concat(tune_frames, ignore_index=True), end_month=tune_end)
    configs_table, chosen = score_grid(tune_monthly, grid, splits, nw_lags=nw_lags)

    tables = results_dir(EXPERIMENT, "tables")
    figures = results_dir(EXPERIMENT, "figures")
    configs_table.to_csv(tables / "configs_tried.csv", index=False)
    selection_payload = {
        "chosen": chosen,
        "selection_metric": str(cfg.get("selection_metric", "train_top20_committed_mean")),
        "tie_break": "train_top20_committed_sharpe",
        "train": [str(v) for v in splits["train"]],
        "validate": [str(v) for v in splits["validate"]],
    }
    (tables / "selection.json").write_text(json.dumps(selection_payload, indent=2) + "\n")
    print(f"E4 chosen on train: {chosen['config']} "
          f"(train committed mean {100 * chosen['train_mean_committed']:.3f}%, "
          f"validate {100 * chosen['validate_mean_committed']:.3f}%)", flush=True)

    chosen_name = str(chosen["config"])
    chosen_spec = runner.SelectionSpec(
        chosen_name,
        "project.extension.stability:distance_selection_factory",
        {
            "window": int(chosen["window"]),
            "min_breaches": int(chosen["min_breaches"]),
            "confirm_days": int(chosen["confirm_days"]),
        },
    )
    chosen_hook = grid_simulate_spec(
        chosen["window"], chosen["min_breaches"], chosen["confirm_days"]
    )
    print(f"E4 full run ({chosen_name}): {train_start}..{full_end}", flush=True)
    e4_rows = runner.run_period(
        train_start,
        full_end,
        {chosen_name: chosen_spec},
        end_month=full_end,
        cache_name=args.cache_name,
        workers=args.workers,
        simulate=chosen_hook,
    )

    baseline_root, baseline_name = _baseline_cache(train_start, full_end, args.workers)
    base_cache_name = baseline_root.name
    base_rows = runner.load_monthly(base_cache_name, train_start, full_end, [baseline_name])
    combined_rows = pd.concat([e4_rows, base_rows], ignore_index=True)
    monthly = runner.aggregate(combined_rows, end_month=full_end)
    monthly.to_parquet(tables / "monthly_returns.parquet")

    e4_summaries = runner.load_summaries(args.cache_name, train_start, full_end, [chosen_name])
    base_summaries = runner.load_summaries(base_cache_name, train_start, full_end, [baseline_name])
    summaries = pd.concat([e4_summaries, base_summaries], ignore_index=True)

    summary_table = selection_summarize(monthly, summaries, splits, nw_lags=nw_lags)
    summary_table.to_csv(tables / "summary_by_split.csv", index=False)
    diff_table = selection_differences(monthly, splits, nw_lags=nw_lags, baseline=BASELINE)
    diff_table.to_csv(tables / "difference_vs_distance.csv", index=False)

    unstable_table = unstable_trade_analysis(
        cache_dir("runner") / args.cache_name,
        chosen_name,
        baseline_root,
        baseline_name,
        train_start,
        full_end,
        splits,
    )
    unstable_table.to_csv(tables / "unstable_trades.csv", index=False)
    plot_cumulative(monthly, splits, figures / "cumulative_top20.png")

    print(f"wrote E4 tables to {tables}")
    print(configs_table.to_string(index=False))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
