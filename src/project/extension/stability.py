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

3. **Tuning and null baseline.** Eight active grid configurations (``W in {40, 60}``,
   ``K in {1, 2}``, ``C in {3, 5}``; multipliers fixed at ``0.5 / 2.0 / 0.5``) are evaluated
   over the train and validate cohorts only (``1963-07..2002-12``) in a single shared-cohort
   pass alongside the unmonitored ``distance`` null baseline (``monitor_off``).  Every config
   is logged to ``results/extension/e4/tables/configs_tried.csv`` and ``selection.json``.
   When ``monitor_off`` leads on ``train`` top-20 committed wait-1 mean return, the highest-
   scoring active monitor on ``train`` is evaluated once on ``test`` (``2003-01..2026-03``) as
   a diagnostic rather than a train-selected upgrade.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import OrderedDict
from collections.abc import Callable, Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

import numba
import numpy as np
import pandas as pd

from project.data import DAILY_INDEX_FILE, PROCESSED_DIR, load_daily, trading_calendar
from project.evaluation import PORTFOLIOS, portfolio_monthly, summary_stats
from project.extension import (
    cache_dir,
    ext_config,
    manifest,
    newey_west_lags,
    results_dir,
    runner,
)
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
def _breach_counts_cohort_kernel(
    R_full,
    P_full,
    mkt_full,
    F,
    col1,
    col2,
    window,
    corr_mult,
    vol_mult,
    beta_drift,
    min_beta_days,
    max_hl,
):
    """Per-pair, per-trading-day count of active breakdown signals (0..4) for one ``window``."""
    total = R_full.shape[0]
    T = total - F
    n = col1.shape[0]
    counts = np.zeros((n, max(T, 0)), dtype=np.int8)
    if T <= 0 or n == 0:
        return counts

    half_form = max(F // 2, 10)
    min_form_beta = min(min_beta_days, half_form)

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

            counts[k, t] = breaches
    return counts


@numba.njit(cache=True, error_model="numpy")
def _confirm_from_counts_kernel(counts, min_breaches, confirm_days):
    """0-based first day where ``counts[k, t] >= min_breaches`` holds for ``confirm_days``."""
    n, T = counts.shape
    confirmed = np.full(n, -1, dtype=np.int64)
    for k in range(n):
        streak = 0
        for t in range(T):
            if counts[k, t] >= min_breaches:
                streak += 1
                if streak >= confirm_days:
                    confirmed[k] = t
                    break
            else:
                streak = 0
    return confirmed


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
_DEFAULT_LOAD_DAILY = load_daily
_YEAR_PANEL_CACHE: OrderedDict[tuple, pd.DataFrame] = OrderedDict()
_YEAR_PANEL_CACHE_SIZE = 3
_HOOK_CACHE: dict[str, Any] = {"key": None, "formation": None, "confirmed": {}}


def _read_processed_window(
    start: pd.Timestamp,
    end: pd.Timestamp,
    columns: list[str],
    permnos: list[int],
) -> pd.DataFrame:
    """Slice ``[start, end]`` for ``permnos`` using a 3-year per-worker Parquet LRU cache."""
    if load_daily is not _DEFAULT_LOAD_DAILY:
        return load_daily(start, end, columns, permnos=permnos)
    start_ts = pd.Timestamp(start).normalize()
    end_ts = pd.Timestamp(end).normalize()
    wanted = {int(p) for p in permnos}
    if not wanted:
        return pd.DataFrame(columns=columns)
    pieces: list[pd.DataFrame] = []
    cache_cols = ["permno", "date", "ret", "terminal"]
    for year in range(start_ts.year, end_ts.year + 1):
        path = PROCESSED_DIR / f"{year}.parquet"
        if not path.exists():
            return load_daily(start, end, columns, permnos=permnos)
        stat = path.stat()
        key = (str(path.resolve()), stat.st_size, stat.st_mtime_ns)
        frame = _YEAR_PANEL_CACHE.get(key)
        if frame is not None:
            _YEAR_PANEL_CACHE.move_to_end(key)
        else:
            import pyarrow.parquet as pq

            tbl = pq.read_table(path, columns=cache_cols)
            idx = tbl.schema.get_field_index("date")
            if idx >= 0:
                import pyarrow as pa

                fld = tbl.schema.field(idx)
                tbl = tbl.set_column(
                    idx, pa.field(fld.name, pa.timestamp("ns")), tbl.column(idx).cast(pa.timestamp("ns"))
                )
            frame = tbl.to_pandas(self_destruct=True)
            for stale in [k for k in _YEAR_PANEL_CACHE if k[0] == key[0]]:
                _YEAR_PANEL_CACHE.pop(stale, None)
            _YEAR_PANEL_CACHE[key] = frame
            while len(_YEAR_PANEL_CACHE) > _YEAR_PANEL_CACHE_SIZE:
                _YEAR_PANEL_CACHE.popitem(last=False)
        sub = frame.loc[
            (frame["date"] >= start_ts)
            & (frame["date"] <= end_ts)
            & frame["permno"].isin(wanted),
            columns,
        ]
        if not sub.empty:
            pieces.append(sub)
    if not pieces:
        return pd.DataFrame(columns=columns)
    return pd.concat(pieces, ignore_index=True, copy=False)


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
    traded = _read_processed_window(start, end, ["permno", "date", "ret"], list(legs))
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


def tune_cohort_grid(
    year: int,
    month: int,
    pairs: pd.DataFrame,
    grid: list[dict[str, Any]],
    *,
    end_month: str | tuple[int, int],
    market_returns: pd.Series | None = None,
    portfolio: str = "top20",
    wait: int = 1,
    runner_cfg: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Evaluate every grid point on one cohort while loading its leg panels once."""
    cfg_r = runner.settings() if runner_cfg is None else runner_cfg
    ranks = PORTFOLIOS[portfolio]
    min_pairs = max(ranks) if ranks is not None else 1
    if len(pairs) < min_pairs:
        return []
    sub_pairs = (
        pairs[pairs["rank"].isin(set(ranks))].copy()
        if ranks is not None
        else pairs.copy()
    )
    if sub_pairs.empty:
        return []

    label = runner.month_label((year, month))
    end_m = runner.as_month(end_month)
    f_start = runner.month_start(runner.shift_month((year, month), -12))
    f_end = runner.month_end(runner.shift_month((year, month), -1))
    tr_start = runner.month_start((year, month))
    tr_end = min(runner.month_end(runner.shift_month((year, month), 5)), runner.month_end(end_m))

    legs = sorted({
        int(p) for p in np.concatenate([sub_pairs["permno_1"].to_numpy(), sub_pairs["permno_2"].to_numpy()])
    })
    form_rets = _load_formation((pd.Timestamp(f_start), pd.Timestamp(f_end)), legs)
    F = len(form_rets.index)
    if F == 0:
        return []
    p_form_df = normalized_prices(form_rets)
    levels = p_form_df.iloc[-1]

    cal = trading_calendar(tr_start, tr_end)
    T = len(cal)
    if T == 0:
        return []
    traded = _read_processed_window(cal[0], cal[-1], ["permno", "date", "ret", "terminal"], legs)
    trade_rets = traded.pivot(index="date", columns="permno", values="ret").reindex(
        index=cal, columns=legs
    )
    terminal = (
        traded.pivot(index="date", columns="permno", values="terminal")
        .reindex(index=cal, columns=legs)
        .eq(True)
    )

    permnos = np.asarray(legs, dtype=np.int64)
    p_form = p_form_df.to_numpy(dtype=np.float64)
    r_trade_clean = np.nan_to_num(trade_rets.to_numpy(dtype=np.float64), nan=0.0)
    p_trade = np.cumprod(1.0 + r_trade_clean, axis=0) * p_form[-1]
    R_full = np.ascontiguousarray(
        np.vstack([form_rets.to_numpy(dtype=np.float64), trade_rets.to_numpy(dtype=np.float64)]),
        dtype=np.float64,
    )
    P_full = np.ascontiguousarray(np.vstack([p_form, p_trade]), dtype=np.float64)

    mkt = load_market_returns() if market_returns is None else pd.Series(market_returns, dtype=float)
    mkt_full = np.ascontiguousarray(
        np.concatenate([
            mkt.reindex(pd.DatetimeIndex(form_rets.index)).to_numpy(dtype=np.float64),
            mkt.reindex(pd.DatetimeIndex(trade_rets.index)).to_numpy(dtype=np.float64),
        ]),
        dtype=np.float64,
    )
    col1 = np.searchsorted(permnos, sub_pairs["permno_1"].to_numpy()).astype(np.int64)
    col2 = np.searchsorted(permnos, sub_pairs["permno_2"].to_numpy()).astype(np.int64)

    counts_by_window: dict[tuple[int, float, float, float], np.ndarray] = {}
    rows: list[dict[str, Any]] = []
    for pt in grid:
        w_key = (
            int(pt["window"]),
            float(pt["corr_mult"]),
            float(pt["vol_mult"]),
            float(pt["beta_drift"]),
        )
        if w_key not in counts_by_window:
            counts_by_window[w_key] = _breach_counts_cohort_kernel(
                R_full,
                P_full,
                mkt_full,
                int(F),
                col1,
                col2,
                w_key[0],
                w_key[1],
                w_key[2],
                w_key[3],
                int(MIN_BETA_DAYS),
                float(MAX_HALF_LIFE_DAYS),
            )
        confirmed = _confirm_from_counts_kernel(
            counts_by_window[w_key], int(pt["min_breaches"]), int(pt["confirm_days"])
        )
        result = simulate_with_confirmation(
            sub_pairs,
            trade_rets,
            terminal,
            confirmed,
            wait=int(wait),
            start_levels=levels,
            trigger_mult=float(cfg_r["trigger_mult"]),
        )
        for capital in cfg_r["capitals"]:
            pm = portfolio_monthly(result, ranks, capital, cfg_r["short_weights"])
            rows.extend(
                {
                    "cohort": label,
                    "method": str(pt["config_name"]),
                    "wait": int(wait),
                    "portfolio": portfolio,
                    "capital": str(capital),
                    "month_end": ts,
                    "monthly_return": float(val),
                }
                for ts, val in pm.items()
            )
    return rows


def _tune_input_files() -> list[Path]:
    """Every panel, index, security-header and fallback market file ``tune_grid_period`` can read."""
    from project.extension.ml_features import DAILY_FACTORS_FILE, FRENCH_DIR

    candidates = [
        *runner._input_files({"params": {}}),
        *sorted(PROCESSED_DIR.glob("*.parquet")),
        DAILY_INDEX_FILE,
        FRENCH_DIR / DAILY_FACTORS_FILE,
    ]
    return list(dict.fromkeys(candidates))


def tune_grid_period(
    start: str,
    end: str,
    grid: list[dict[str, Any]],
    baseline_root: Path,
    baseline_name: str = BASELINE,
    *,
    portfolio: str = "top20",
    wait: int = 1,
    cache_name: str = TUNE_CACHE,
) -> pd.DataFrame:
    """Evaluate all ``grid`` configurations over ``start..end`` in one shared-panel pass."""
    cohorts = runner.cohort_months(start, end)
    pair_files = [
        Path(baseline_root) / baseline_name / runner.month_label(m) / "pairs.parquet"
        for m in cohorts
    ]
    cfg_r = runner.settings()
    end_m = runner.as_month(end)
    tune_dir = cache_dir("runner") / cache_name
    out_path = tune_dir / "tune_monthly.parquet"
    man_path = tune_dir / "tune_monthly.manifest.json"
    wanted = manifest.build(
        "e4-tune-grid",
        start=str(start),
        end=str(end),
        portfolio=str(portfolio),
        wait=int(wait),
        grid=grid,
        settings=runner._settings_part(cfg_r, end_m, (int(wait),)),
        inputs=manifest.files_identity(_tune_input_files()),
        pairs=manifest.files_identity(pair_files),
        code=manifest.code_identity([
            "project.extension.stability",
            "project.extension.ml_features",
            "project.extension.runner",
            "project.models",
            "project.evaluation",
            "project.features",
            "project.data",
        ]),
    )
    if out_path.exists() and not manifest.force_rebuild() and manifest.is_current(man_path, wanted):
        return pd.read_parquet(out_path)

    mkt = load_market_returns()
    rows: list[dict[str, Any]] = []
    for year, month in cohorts:
        label = runner.month_label((year, month))
        pairs = pd.read_parquet(Path(baseline_root) / baseline_name / label / "pairs.parquet")
        rows.extend(
            tune_cohort_grid(
                year,
                month,
                pairs,
                grid,
                end_month=end,
                market_returns=mkt,
                portfolio=portfolio,
                wait=wait,
                runner_cfg=cfg_r,
            )
        )
    cohort_frame = pd.DataFrame(rows) if rows else pd.DataFrame(
        columns=["cohort", "method", "wait", "portfolio", "capital", "month_end", "monthly_return"]
    )
    aggregated = runner.aggregate(cohort_frame, end_month=end)
    tune_dir.mkdir(parents=True, exist_ok=True)
    aggregated.to_parquet(out_path, index=False)
    manifest.write(man_path, wanted)
    return aggregated


def _score_method_row(
    monthly: pd.DataFrame,
    method: str,
    splits: Mapping[str, Any],
    *,
    config_index: int,
    config_name: str,
    window: int,
    min_breaches: int,
    confirm_days: int,
    corr_mult: float,
    vol_mult: float,
    beta_drift: float,
    nw_lags: int,
    portfolio: str,
    wait: int,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "config_index": int(config_index),
        "config_name": str(config_name),
        "window": int(window),
        "min_breaches": int(min_breaches),
        "confirm_days": int(confirm_days),
        "corr_mult": float(corr_mult),
        "vol_mult": float(vol_mult),
        "beta_drift": float(beta_drift),
    }
    for split_name in ("train", "validate"):
        low, high = str(splits[split_name][0]), str(splits[split_name][1])
        for capital in ("committed", "employed"):
            s = _window_slice(_series(monthly, method, wait, portfolio, capital), low, high)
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
    return row


def score_grid(
    monthly: pd.DataFrame,
    grid: list[dict[str, Any]],
    splits: Mapping[str, Any],
    *,
    baseline_monthly: pd.DataFrame | None = None,
    baseline_method: str = BASELINE,
    nw_lags: int = 6,
    portfolio: str = "top20",
    wait: int = 1,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Score every grid configuration (plus optional ``monitor_off`` baseline) on train/validate."""
    rows: list[dict[str, Any]] = []
    offset = 0
    if baseline_monthly is not None:
        rows.append(
            _score_method_row(
                baseline_monthly,
                baseline_method,
                splits,
                config_index=0,
                config_name="monitor_off",
                window=0,
                min_breaches=0,
                confirm_days=0,
                corr_mult=0.0,
                vol_mult=0.0,
                beta_drift=0.0,
                nw_lags=nw_lags,
                portfolio=portfolio,
                wait=wait,
            )
        )
        offset = 1

    for index, cfg in enumerate(grid):
        name = str(cfg["config_name"])
        rows.append(
            _score_method_row(
                monthly,
                name,
                splits,
                config_index=index + offset,
                config_name=name,
                window=int(cfg["window"]),
                min_breaches=int(cfg["min_breaches"]),
                confirm_days=int(cfg["confirm_days"]),
                corr_mult=float(cfg["corr_mult"]),
                vol_mult=float(cfg["vol_mult"]),
                beta_drift=float(cfg["beta_drift"]),
                nw_lags=nw_lags,
                portfolio=portfolio,
                wait=wait,
            )
        )

    table = pd.DataFrame(rows)
    ranked_all = table.sort_values(
        ["train_mean_committed", "train_sharpe_committed", "config_index"],
        ascending=[False, False, True],
        na_position="last",
    )
    overall_winner = ranked_all.iloc[0]
    overall_name = str(overall_winner["config_name"])

    active_table = table[table["config_name"] != "monitor_off"]
    ranked_active = active_table.sort_values(
        ["train_mean_committed", "train_sharpe_committed", "config_index"],
        ascending=[False, False, True],
        na_position="last",
    )
    active_winner = ranked_active.iloc[0]
    active_name = str(active_winner["config_name"])

    table["chosen_on"] = "train"
    table["chosen"] = table["config_name"] == overall_name

    if baseline_monthly is not None:
        null_row = table[table["config_name"] == "monitor_off"].iloc[0]
        null_train = float(null_row["train_mean_committed"])
        null_val = float(null_row["validate_mean_committed"])
        beats_null = bool(float(active_winner["train_mean_committed"]) > null_train)
        table["beats_monitor_off_train"] = table["train_mean_committed"] > null_train
        table["evaluated_on_test"] = table["config_name"] == active_name
        roles: list[str] = []
        for cname in table["config_name"].to_numpy():
            if cname == "monitor_off":
                roles.append("train_winner_null" if not beats_null else "null_baseline")
            elif cname == active_name:
                roles.append("chosen_active" if beats_null else "diagnostic_best_active")
            else:
                roles.append("grid_candidate")
        table["role"] = roles
    else:
        null_train = float("nan")
        null_val = float("nan")
        beats_null = True
        table["evaluated_on_test"] = table["config_name"] == active_name

    chosen_info: dict[str, Any] = {
        "config": active_name,
        "window": int(active_winner["window"]),
        "min_breaches": int(active_winner["min_breaches"]),
        "confirm_days": int(active_winner["confirm_days"]),
        "corr_mult": float(active_winner["corr_mult"]),
        "vol_mult": float(active_winner["vol_mult"]),
        "beta_drift": float(active_winner["beta_drift"]),
        "train_mean_committed": float(active_winner["train_mean_committed"]),
        "train_sharpe_committed": float(active_winner["train_sharpe_committed"]),
        "validate_mean_committed": float(active_winner["validate_mean_committed"]),
        "validate_sharpe_committed": float(active_winner["validate_sharpe_committed"]),
        "train_winner": overall_name,
        "beats_monitor_off_on_train": beats_null,
        "status": "chosen_on_train" if beats_null else "diagnostic_best_active",
    }
    if baseline_monthly is not None:
        chosen_info["monitor_off_train_mean_committed"] = null_train
        chosen_info["monitor_off_validate_mean_committed"] = null_val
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
                net_exit_sum = float(diffs_arr.sum()) if n_unstable else 0.0
                suspended_sum = float(susp_arr.sum()) if susp_arr.size else 0.0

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
                    "net_exit_payoff_diff_sum": net_exit_sum,
                    "suspended_baseline_trades": int(susp_arr.size),
                    "suspended_baseline_payoff_sum": suspended_sum,
                    "net_after_suspended_sum": net_exit_sum - suspended_sum,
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

    baseline_root, baseline_name = _baseline_cache(train_start, full_end, args.workers)
    base_cache_name = baseline_root.name
    base_rows = runner.load_monthly(base_cache_name, train_start, full_end, [baseline_name])
    base_monthly = runner.aggregate(base_rows, end_month=full_end)

    grid = config_grid(cfg)
    tune_end = min(validate_end, full_end)
    print(f"E4 tuning: {len(grid)} active configurations + monitor_off over {train_start}..{tune_end}",
          flush=True)
    tune_monthly = tune_grid_period(
        train_start,
        tune_end,
        grid,
        baseline_root,
        baseline_name,
        cache_name=args.tune_cache,
    )
    configs_table, chosen = score_grid(
        tune_monthly,
        grid,
        splits,
        baseline_monthly=base_monthly,
        baseline_method=baseline_name,
        nw_lags=nw_lags,
    )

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
    print(
        f"E4 train winner: {chosen['train_winner']}; active rule evaluated on test "
        f"({chosen['status']}): {chosen['config']} "
        f"(train committed mean {100 * chosen['train_mean_committed']:.3f}% vs monitor_off "
        f"{100 * chosen['monitor_off_train_mean_committed']:.3f}%; "
        f"validate {100 * chosen['validate_mean_committed']:.3f}%)",
        flush=True,
    )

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
