"""Cohort trading simulation for the GGR (2006) replication.

Implements the trading rules of INTERFACES.md / paper §2.2: entry at a 2-sigma
divergence of trading-normalized prices, the wait 0/1 timing, exit at the next
crossing, end-of-period and delisting/last-row forced closes, re-opening after
convergence, and buy-and-hold leg accounting with per-pair capital accounts.

Pure numpy/pandas; a single loop over days vectorized across pairs.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from project.features import normalized_prices

TRADE_COLUMNS = [
    "rank",
    "open_date",
    "close_date",
    "reason",
    "long_permno",
    "short_permno",
    "payoff",
]


@dataclass
class CohortResult:
    """Outputs of :func:`simulate_cohort`."""

    pair_returns: pd.DataFrame
    opened: pd.Series
    trades: pd.DataFrame


def _empty_result(dates: pd.Index) -> CohortResult:
    return CohortResult(
        pair_returns=pd.DataFrame(index=dates, columns=[], dtype=float),
        opened=pd.Series(dtype=bool),
        trades=pd.DataFrame(columns=TRADE_COLUMNS),
    )


def simulate_cohort(
    pairs: pd.DataFrame,
    trade_returns: pd.DataFrame,
    terminal: pd.DataFrame,
    wait: int = 0,
    start_levels: pd.Series | None = None,
) -> CohortResult:
    """Simulate one cohort's 6-month trading period.

    Parameters
    ----------
    pairs:
        ``select_pairs`` output (rank, permno_1, permno_2, distance, sigma).
    trade_returns:
        Wide (trading dates x permno) daily returns. NaN = no row/unknown and is
        treated as 0.0 (price unchanged) per INTERFACES.md.
    terminal:
        Wide (trading dates x permno) bool flags for ``dlydelflg == 'Y'`` rows.
    wait:
        0 opens at the close of the signal day (returns accrue from the next
        day) and closes at the close of the crossing day; 1 opens at the close
        of the following day (returns accrue two days after the signal),
        skipping signals whose prices cross on that intervening day, and
        closes at the close of the day after the crossing. Forced exits
        (delisting, last available row, end of period) are never delayed.
    start_levels:
        Optional per-permno normalized price level at the close of the last
        formation day (e.g. the last row of the formation ``normalized_prices``).
        When given, trading prices continue the formation normalization:
        ``P_t = start_level * prod_{s=1..t}(1 + r_s)``, every trading day's
        return included, so a pair that ended formation more than 2 sigma apart
        can open at the close of day 1 and converges when the formation-
        normalized prices cross. GGR's Figure 1 shows this convention (both
        stocks start the trading period near 1.10). When None (default),
        prices are rebased to 1 at the close of the first trading day.
    """
    if wait not in (0, 1):
        raise ValueError(f"wait must be 0 or 1, got {wait}")
    dates = trade_returns.index
    if pairs.empty or len(dates) == 0:
        return _empty_result(dates)

    permnos = np.unique(
        np.concatenate([pairs["permno_1"].to_numpy(), pairs["permno_2"].to_numpy()])
    )
    rets = trade_returns.reindex(columns=permnos).astype(float)
    term = (
        terminal.reindex(columns=permnos).fillna(False).astype(bool).to_numpy()
    )
    R = rets.fillna(0.0).to_numpy()
    T, N = R.shape

    valid = (~rets.isna()).to_numpy() | term
    last_valid = np.full(N, -1, dtype=int)
    for j in range(N):
        idx = np.flatnonzero(valid[:, j])
        if len(idx):
            last_valid[j] = idx[-1]

    if start_levels is None:
        P = normalized_prices(rets).to_numpy()
    else:
        levels = pd.Series(start_levels, dtype=float).reindex(permnos)
        if levels.isna().any():
            missing = list(levels.index[levels.isna()][:5])
            raise ValueError(f"start_levels missing for permnos {missing}")
        P = (1.0 + rets.fillna(0.0)).cumprod().to_numpy() * levels.to_numpy()

    col_of = {int(p): j for j, p in enumerate(permnos)}
    col1 = np.array([col_of[int(p)] for p in pairs["permno_1"]])
    col2 = np.array([col_of[int(p)] for p in pairs["permno_2"]])
    sigma = pairs["sigma"].to_numpy(float)
    ranks = pairs["rank"].to_numpy()
    n = len(pairs)

    open_ = np.zeros(n, dtype=bool)
    pending = np.zeros(n, dtype=bool)
    pending_sign = np.zeros(n, dtype=int)
    exit_pending = np.zeros(n, dtype=bool)
    locked = np.zeros(n, dtype=bool)
    opened_ever = np.zeros(n, dtype=bool)
    L = np.ones(n)
    S = np.ones(n)
    w = np.ones(n)
    s0 = np.zeros(n, dtype=int)
    long_col = np.zeros(n, dtype=int)
    short_col = np.zeros(n, dtype=int)
    open_idx = np.zeros(n, dtype=int)

    pair_ret = np.zeros((T, n))
    trades: list[dict] = []

    for t in range(T):
        is_last_day = t == T - 1
        spread = P[t, col1] - P[t, col2]
        spread_sign = np.sign(spread).astype(int)
        term_t = term[t, col1] | term[t, col2]
        lastrow_t = (last_valid[col1] == t) | (last_valid[col2] == t)

        om = np.flatnonzero(open_)
        if om.size:
            r_l = R[t, long_col[om]]
            r_s = R[t, short_col[om]]
            new_l = L[om] * (1.0 + r_l)
            new_s = S[om] * (1.0 + r_s)
            pi = (new_l - L[om]) - (new_s - S[om])
            pair_ret[t, om] = pi / w[om]
            w[om] += pi
            L[om] = new_l
            S[om] = new_s

        crossing = open_ & (spread_sign != s0)
        if wait == 1:
            converge = open_ & exit_pending
        else:
            converge = crossing
        exit_mask = open_ & (converge | term_t | lastrow_t | is_last_day)
        if wait == 1:
            exit_pending |= crossing & ~exit_mask
        reason = np.where(
            term_t,
            "delisted",
            np.where(lastrow_t | is_last_day, "end", "converged"),
        )
        for k in np.flatnonzero(exit_mask):
            trades.append(
                {
                    "rank": int(ranks[k]),
                    "open_date": dates[open_idx[k]],
                    "close_date": dates[t],
                    "reason": str(reason[k]),
                    "long_permno": int(permnos[long_col[k]]),
                    "short_permno": int(permnos[short_col[k]]),
                    "payoff": float(L[k] - S[k]),
                }
            )
            open_[k] = False
            exit_pending[k] = False
            if reason[k] != "converged":
                locked[k] = True

        if wait == 1:
            pm = np.flatnonzero(pending & ~locked)
            for k in pm:
                pending[k] = False
                if spread_sign[k] == pending_sign[k] and not term_t[k] and not lastrow_t[k]:
                    open_[k] = True
                    opened_ever[k] = True
                    L[k] = S[k] = 1.0
                    s0[k] = pending_sign[k]
                    open_idx[k] = t
                    if spread_sign[k] < 0:
                        long_col[k], short_col[k] = col1[k], col2[k]
                    else:
                        long_col[k], short_col[k] = col2[k], col1[k]

        dead = (last_valid[col1] == -1) | (last_valid[col2] == -1)
        sig = (
            ~open_
            & ~locked
            & ~pending
            & ~dead
            & ~term_t
            & ~lastrow_t
            & (np.abs(spread) > 2.0 * sigma)
        )
        if wait == 0:
            for k in np.flatnonzero(sig):
                if t + 1 <= T - 1:
                    open_[k] = True
                    opened_ever[k] = True
                    L[k] = S[k] = 1.0
                    s0[k] = spread_sign[k]
                    open_idx[k] = t
                    if spread_sign[k] < 0:
                        long_col[k], short_col[k] = col1[k], col2[k]
                    else:
                        long_col[k], short_col[k] = col2[k], col1[k]
        else:
            for k in np.flatnonzero(sig):
                if t + 2 <= T - 1:
                    pending[k] = True
                    pending_sign[k] = spread_sign[k]

    pair_returns = pd.DataFrame(
        pair_ret, index=dates, columns=pd.Index(ranks, name="rank")
    )
    opened = pd.Series(opened_ever, index=pd.Index(ranks, name="rank"), name="opened")
    trades_df = pd.DataFrame(trades, columns=TRADE_COLUMNS)
    return CohortResult(pair_returns=pair_returns, opened=opened, trades=trades_df)
