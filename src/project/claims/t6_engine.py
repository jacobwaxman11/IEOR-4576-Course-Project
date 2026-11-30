"""Vectorised position accounting for the Table 6 random-pair bootstrap.

``project.models.simulate_cohort`` decides *which* day a pair opens from the
2-sigma divergence rule and then runs a numba day loop over every pair.  Table 6
needs the mirror image of that: the opening dates are the true pairs' opening
dates (the bootstrap starts from "the set of historical dates on which the
various pairs open") and only the securities change, so every position is known
in advance and can be priced with plain array arithmetic.  Running the shipped
kernel once per replication would mean 200 rebuilds of every cohort.

This module therefore reproduces, with arrays, exactly what
``models._simulate_kernel`` does per day for a position that is already open:

* $1 long and $1 short per trade, bought and held: ``L_t = L_{t-1}(1 + r_long)``,
  ``S_t = S_{t-1}(1 + r_short)``, and the daily payoff
  ``pi_t = (L_t - L_{t-1}) - (S_t - S_{t-1})`` (paper eq. 2);
* the short position's own value ``Q_t = Q_{t-1}(1 - r_short)`` floored at zero
  (paper eq. 3, the pipeline's ``--short-weights position``);
* a position opened at the close of day ``o`` first accrues on day ``o + 1`` and
  accrues through the close date ``c`` (exit at the close);
* exits: the first day after ``o`` on which the two normalized prices change
  order ("the next crossing of prices"), a ``dlydelflg`` terminal row, a stock's
  last available row, or the last day of the trading period.  With the one-day
  wait the close is delayed to the day after the crossing, exactly as the
  kernel's ``exit_pending`` does; forced exits are never delayed;
* missing returns count as 0 (price unchanged), per METHOD.md.

The portfolio layer (``evaluation._leg_arrays`` / ``portfolio_daily`` /
``cohort_monthly``) is reproduced by :func:`rank_books` / :func:`vw_returns` /
:func:`monthly_returns`, which are vectorised over replications so that
``T x ranks x replications`` is a single array expression.  ``tests/
test_table6_random_pairs.py`` pins all three against the shipped functions on
the cached cohorts, and ``scripts/claims/table6_random_pairs.py --control``
requires the reconstruction from the cached ``w{wait}_trades`` to reproduce the
shipped ``monthly.parquet`` exactly.
"""

from __future__ import annotations

import numba
import numpy as np

#: Trade close reasons, in the kernel's order.
CONVERGED, END, DELISTED = 1, 2, 3


@numba.njit(cache=True, error_model="numpy")
def _account_kernel(open_days, close_days, long_ids, short_ids, returns,
                    pay, lpay, lval, spay, sval, qval):
    """Fill the six accounting arrays exactly as the reference day loop does.

    The positions are independent, so this is the same scalar arithmetic as the
    numpy loop below, without allocating a dozen temporary ``(N,)`` arrays on
    every day.  Keeping the order of operations unchanged matters: the control
    cohorts are pinned to the shipped cache at exactly zero difference.
    """
    T = returns.shape[0]
    N = open_days.shape[0]
    L = np.ones(N)
    S = np.ones(N)
    Q = np.ones(N)
    for t in range(T):
        for j in range(N):
            if t <= open_days[j] or t > close_days[j]:
                continue
            rl = returns[t, long_ids[j]]
            rs = returns[t, short_ids[j]]
            if np.isnan(rl):
                rl = 0.0
            if np.isnan(rs):
                rs = 0.0
            nl = L[j] * (1.0 + rl)
            ns = S[j] * (1.0 + rs)
            pay[t, j] = (nl - L[j]) - (ns - S[j])
            lpay[t, j] = nl - L[j]
            lval[t, j] = L[j]
            spay[t, j] = ns - S[j]
            sval[t, j] = S[j]
            qval[t, j] = Q[j]
            L[j] = nl
            S[j] = ns
            q = Q[j] * (1.0 - rs)
            Q[j] = max(0.0, q)


@numba.njit(cache=True, error_model="numpy")
def _account_books_kernel(open_days, close_days, long_ids, short_ids, returns,
                          trade_rank, n_reps, pay, lpay, lval, spay, sval, qval):
    """Account positions directly into their rank books.

    The flattened position order is ``trade * n_reps + rep`` and the day is the
    outer loop, exactly the order ``rank_books`` feeds to ``np.add.at``.  Active
    positions are added in that same order, so overlapping openings of one rank
    round identically while the six trade-level arrays never have to exist.
    """
    T = returns.shape[0]
    N = open_days.shape[0]
    L = np.ones(N)
    S = np.ones(N)
    Q = np.ones(N)
    for t in range(T):
        for j in range(N):
            if t <= open_days[j] or t > close_days[j]:
                continue
            rl = returns[t, long_ids[j]]
            rs = returns[t, short_ids[j]]
            if np.isnan(rl):
                rl = 0.0
            if np.isnan(rs):
                rs = 0.0
            nl = L[j] * (1.0 + rl)
            ns = S[j] * (1.0 + rs)
            trade = j // n_reps
            rep = j - trade * n_reps
            rank = trade_rank[trade] - 1
            pay[t, rank, rep] += (nl - L[j]) - (ns - S[j])
            lpay[t, rank, rep] += nl - L[j]
            lval[t, rank, rep] += L[j]
            spay[t, rank, rep] += ns - S[j]
            sval[t, rank, rep] += S[j]
            qval[t, rank, rep] += Q[j]
            L[j] = nl
            S[j] = ns
            q = Q[j] * (1.0 - rs)
            Q[j] = max(0.0, q)


def prices_from_returns(returns: np.ndarray, levels: np.ndarray) -> np.ndarray:
    """Trading-window normalized prices continuing the formation normalization.

    ``models.simulate_cohort`` with ``start_levels`` (the pipeline's default
    ``--normalization continued``) builds ``P_t = start_level * prod_{s<=t}(1 +
    r_s)`` over the trading days, NaN returns counting as no change.  Same here.
    """
    if returns.ndim != 2:
        raise ValueError(f"returns must be 2-D (days x stocks), got {returns.ndim}-D")
    return np.cumprod(1.0 + np.nan_to_num(returns, nan=0.0), axis=0) * levels[None, :]


def last_valid_rows(returns: np.ndarray, terminal: np.ndarray | None = None) -> np.ndarray:
    """Per stock, the last day with a return or a terminal row (``-1`` if none)."""
    valid = ~np.isnan(returns)
    if terminal is not None:
        valid = valid | terminal
    T = valid.shape[0]
    any_valid = valid.any(axis=0)
    last = T - 1 - np.argmax(valid[::-1], axis=0)
    return np.where(any_valid, last, -1).astype(np.int64)


def resolve_closes(
    open_days: np.ndarray,
    prices_long: np.ndarray,
    prices_short: np.ndarray,
    terminal_long: np.ndarray,
    terminal_short: np.ndarray,
    last_valid_long: np.ndarray,
    last_valid_short: np.ndarray,
    wait: int = 0,
) -> tuple[np.ndarray, np.ndarray]:
    """Close day and reason of each position, following the kernel's day loop.

    Parameters are ``(T x N)`` price / terminal arrays and ``(N,)`` open days and
    last valid rows; ``N`` positions.  Returns ``(close_day, reason)`` of shape
    ``(N,)``.  A position opened on the last day (which the kernel never allows
    and the true trade log never contains) would close there with reason END.
    """
    if wait not in (0, 1):
        raise ValueError(f"wait must be 0 or 1, got {wait}")
    open_days = np.asarray(open_days, dtype=np.int64)
    T, N = prices_long.shape
    if open_days.shape != (N,):
        raise ValueError(f"open_days must have shape ({N},), got {open_days.shape}")

    spread = prices_long - prices_short
    sign = np.sign(spread)
    rows = np.arange(N)
    s0 = sign[open_days, rows]

    days = np.arange(T)[:, None]
    after = days > open_days[None, :]
    crossed = (sign != s0[None, :]) & after
    if wait == 1:
        # exit_pending: the kernel records the crossing and closes the next day,
        # so the close candidate on day t is "crossed on day t-1"; the first day
        # that can close is therefore o + 2.
        shifted = np.zeros_like(crossed)
        shifted[1:] = crossed[:-1]
        crossed = shifted & (days >= open_days[None, :] + 2)

    delisted = terminal_long | terminal_short
    lastrow = (days == last_valid_long[None, :]) | (days == last_valid_short[None, :])
    last_day = days == T - 1
    event = (crossed | delisted | lastrow | last_day) & after

    has_event = event.any(axis=0)
    first = event.argmax(axis=0).astype(np.int64)
    close = np.where(has_event, first, T - 1)
    close = np.maximum(close, np.minimum(open_days + 1, T - 1))

    reason = np.full(N, END, dtype=np.int64)
    hit = (close, rows)
    reason[delisted[hit]] = DELISTED
    reason[(reason == END) & crossed[hit]] = CONVERGED
    return close, reason


def forced_closes(
    open_days: np.ndarray,
    terminal_long: np.ndarray,
    terminal_short: np.ndarray,
    last_valid_long: np.ndarray,
    last_valid_short: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """The first forced exit of each position: a delisting, a leg's last row, or period end.

    ``resolve_closes`` without the crossing: the day after ``o`` on which either
    leg has a terminal row or its last available row, else the last day of the
    trading period. Forced exits are never delayed, so ``wait`` does not enter.
    Returns ``(close_day, reason)`` of shape ``(N,)``.
    """
    open_days = np.asarray(open_days, dtype=np.int64)
    T, N = terminal_long.shape
    days = np.arange(T)[:, None]
    after = days > open_days[None, :]
    delisted = terminal_long | terminal_short
    lastrow = (days == last_valid_long[None, :]) | (days == last_valid_short[None, :])
    event = (delisted | lastrow | (days == T - 1)) & after
    has_event = event.any(axis=0)
    close = np.where(has_event, event.argmax(axis=0).astype(np.int64), T - 1)
    close = np.maximum(close, np.minimum(open_days + 1, T - 1))
    reason = np.where(delisted[close, np.arange(N)], DELISTED, END).astype(np.int64)
    return close, reason


def account(
    open_days: np.ndarray,
    close_days: np.ndarray,
    long_ids: np.ndarray,
    short_ids: np.ndarray,
    returns: np.ndarray,
) -> dict[str, np.ndarray]:
    """Per-position daily leg accounting, mirroring the kernel's day loop.

    ``long_ids`` / ``short_ids`` hold column indices into ``returns`` and may be
    any shape (the last axis is conventionally the replication axis); ``T`` is
    ``returns.shape[0]``.  Returns ``(T, N)`` arrays keyed ``pay`` (the pair's
    dollar payoff ``pi``), ``lpay`` / ``lval`` / ``spay`` / ``sval`` (the long and
    short books' daily changes and start-of-day values) and ``qval`` (the short
    position's own value before the day's update).  Entries outside
    ``(open_day, close_day]`` are zero.
    """
    long_f = np.asarray(long_ids, dtype=np.int64).ravel()
    short_f = np.asarray(short_ids, dtype=np.int64).ravel()
    open_f = np.asarray(open_days, dtype=np.int64).ravel()
    close_f = np.asarray(close_days, dtype=np.int64).ravel()
    if not (long_f.size == short_f.size == open_f.size == close_f.size):
        raise ValueError("open/close/leg arrays must have the same number of positions")
    T = returns.shape[0]
    N = long_f.size
    out = {k: np.zeros((T, N)) for k in ("pay", "lpay", "lval", "spay", "sval", "qval")}
    if N == 0:
        return out
    _account_kernel(
        open_f, close_f, long_f, short_f, np.asarray(returns, dtype=float),
        out["pay"], out["lpay"], out["lval"], out["spay"], out["sval"], out["qval"],
    )
    return out


def rank_books(
    trade_values: dict[str, np.ndarray],
    trade_rank: np.ndarray,
    n_ranks: int,
    n_reps: int,
) -> dict[str, np.ndarray]:
    """Scatter trade-level series onto rank slots: ``(T, n_ranks, n_reps)``.

    ``trade_rank`` is ``(n_trades,)`` and the trade axis of every entry of
    ``trade_values`` is laid out as ``(n_trades, n_reps)`` flattened row-major
    (``index = trade * n_reps + rep``), which is what the bootstrap produces.
    The value of a rank is the sum over that rank's trades: an exact one-
    position-at-a-time book for the kernel's own trade log (the control path),
    and for a replication that closes with the true trades (the default). Under
    ``--close own`` a replication re-resolves closes from the random prices, can
    hold two openings of one rank at once and then sums them into one book.
    """
    T, N = next(iter(trade_values.values())).shape
    n_trades = trade_rank.shape[0]
    if N != n_trades * n_reps:
        raise ValueError(f"trade axis {N} != {n_trades} trades x {n_reps} replications")
    rep = np.tile(np.arange(n_reps), n_trades)
    rr = np.repeat(np.asarray(trade_rank, dtype=np.int64), n_reps)
    if rr.size and (rr.min() < 1 or rr.max() > n_ranks):
        raise ValueError(f"trade ranks must lie in 1..{n_ranks}")
    base = (
        np.arange(T)[:, None] * (n_ranks * n_reps)
        + (rr[None, :] - 1) * n_reps
        + rep[None, :]
    ).ravel()
    out = {}
    for key, values in trade_values.items():
        flat = np.zeros(T * n_ranks * n_reps)
        np.add.at(flat, base, values.ravel())
        out[key] = flat.reshape(T, n_ranks, n_reps)
    return out


@numba.njit(cache=True, error_model="numpy")
def _account_books_fast_kernel(open_days, close_days, long_ids, short_ids, returns,
                               trade_rank, n_reps, pay, lpay, lval, spay, sval, qval):
    """Position-major version used when each rank's trades cannot overlap.

    It visits only the days a position is open instead of scanning every position
    on every day.  The additions into a rank book are still position order; the
    caller uses the day-major kernel whenever intervals of one rank overlap.
    """
    N = open_days.shape[0]
    for j in range(N):
        L = 1.0
        S = 1.0
        Q = 1.0
        trade = j // n_reps
        rep = j - trade * n_reps
        rank = trade_rank[trade] - 1
        for t in range(open_days[j] + 1, close_days[j] + 1):
            rl = returns[t, long_ids[j]]
            rs = returns[t, short_ids[j]]
            if np.isnan(rl):
                rl = 0.0
            if np.isnan(rs):
                rs = 0.0
            nl = L * (1.0 + rl)
            ns = S * (1.0 + rs)
            pay[t, rank, rep] += (nl - L) - (ns - S)
            lpay[t, rank, rep] += nl - L
            lval[t, rank, rep] += L
            spay[t, rank, rep] += ns - S
            sval[t, rank, rep] += S
            qval[t, rank, rep] += Q
            L = nl
            S = ns
            q = Q * (1.0 - rs)
            Q = max(0.0, q)


def account_rank_books(
    open_days: np.ndarray,
    close_days: np.ndarray,
    long_ids: np.ndarray,
    short_ids: np.ndarray,
    returns: np.ndarray,
    trade_rank: np.ndarray,
    n_ranks: int,
    n_reps: int,
) -> dict[str, np.ndarray]:
    """``account`` plus ``rank_books`` in one pass, with identical arithmetic.

    ``long_ids`` / ``short_ids`` use the bootstrap's flattened
    ``(n_trades, n_reps)`` position layout.  The return is exactly the
    ``(days, ranks, replications)`` dictionary that
    ``rank_books(account(...), ...)`` builds.
    """
    long_f = np.asarray(long_ids, dtype=np.int64).ravel()
    short_f = np.asarray(short_ids, dtype=np.int64).ravel()
    open_f = np.asarray(open_days, dtype=np.int64).ravel()
    close_f = np.asarray(close_days, dtype=np.int64).ravel()
    if not (long_f.size == short_f.size == open_f.size == close_f.size):
        raise ValueError("open/close/leg arrays must have the same number of positions")
    rr = np.asarray(trade_rank, dtype=np.int64)
    if long_f.size != rr.size * n_reps:
        raise ValueError(f"trade axis {long_f.size} != {rr.size} trades x {n_reps} replications")
    if rr.size and (rr.min() < 1 or rr.max() > n_ranks):
        raise ValueError(f"trade ranks must lie in 1..{n_ranks}")
    T = returns.shape[0]
    out = {k: np.zeros((T, n_ranks, n_reps))
           for k in ("pay", "lpay", "lval", "spay", "sval", "qval")}
    if long_f.size:
        # Bootstrap positions of one rank inherit the non-overlapping trade log of
        # that pair.  Verify it cheaply; if a custom input does overlap, keep the
        # day-major kernel whose addition order is exactly rank_books'.
        open_t = open_f[::n_reps] if n_reps else open_f
        close_t = close_f[::n_reps] if n_reps else close_f
        overlap = False
        order = sorted(range(len(rr)), key=lambda i: (int(rr[i]), int(open_t[i])))
        last_rank = -1
        last_close = -1
        for i in order:
            rank_i = int(rr[i])
            if rank_i != last_rank:
                last_rank, last_close = rank_i, -1
            if int(open_t[i]) < last_close:
                overlap = True
                break
            last_close = max(last_close, int(close_t[i]))
        kernel = _account_books_kernel if overlap else _account_books_fast_kernel
        kernel(
            open_f, close_f, long_f, short_f, np.asarray(returns, dtype=float), rr,
            int(n_reps), out["pay"], out["lpay"], out["lval"], out["spay"],
            out["sval"], out["qval"],
        )
    return out



@numba.njit(cache=True, error_model="numpy")
def _fused_books_kernel(open_days, close_days, long_ids, short_ids, returns,
                        trade_rank, n_reps, trade_order, port_lo, port_hi,
                        pay_sum, long_pay, long_val, short_pay, short_val, n_open):
    """Accumulate rank-contiguous portfolio books directly from independent positions.

    For a non-overlapping trade log each active position is exactly its rank's book on
    that day.  Visiting trades in ascending rank order therefore reproduces the rank
    order of the dense-book ``sum(axis=1)`` reductions, while never materialising the
    six ``(day, rank, replication)`` arrays.
    """
    n_trade = trade_order.shape[0]
    n_port = port_lo.shape[0]
    for ti in range(n_trade):
        trade = trade_order[ti]
        rank = trade_rank[trade]
        for rep in range(n_reps):
            j = trade * n_reps + rep
            L = 1.0
            S = 1.0
            Q = 1.0
            for t in range(open_days[j] + 1, close_days[j] + 1):
                rl = returns[t, long_ids[j]]
                rs = returns[t, short_ids[j]]
                if np.isnan(rl):
                    rl = 0.0
                if np.isnan(rs):
                    rs = 0.0
                nl = L * (1.0 + rl)
                ns = S * (1.0 + rs)
                lp = nl - L
                sp = ns - S
                denom = S
                if denom <= 0.0:
                    denom = 1.0
                weighted_short = Q * (sp / denom)
                open_now = (L > 0.0) or (S > 0.0)
                for p in range(n_port):
                    if rank >= port_lo[p] and rank <= port_hi[p]:
                        pay_sum[p, t, rep] += (nl - L) - (ns - S)
                        long_pay[p, t, rep] += lp
                        long_val[p, t, rep] += L
                        short_pay[p, t, rep] += weighted_short
                        short_val[p, t, rep] += Q
                        if open_now:
                            n_open[p, t, rep] += 1.0
                L = nl
                S = ns
                q = Q * (1.0 - rs)
                Q = max(0.0, q)


def fused_portfolio_monthly(
    open_days: np.ndarray,
    close_days: np.ndarray,
    long_ids: np.ndarray,
    short_ids: np.ndarray,
    returns: np.ndarray,
    trade_rank: np.ndarray,
    n_reps: int,
    portfolio_ranges: list[tuple[int, int]],
    month_of_day: np.ndarray,
) -> tuple[np.ndarray, list[dict[str, np.ndarray]]]:
    """Employed and literal-committed monthly series without dense rank books.

    The result is bitwise identical to ``book_months``/``payoff_months`` over
    ``account_rank_books`` when same-rank positions do not overlap, the bootstrap's
    normal case.  The caller keeps the dense path as the overlap fallback.
    """
    open_f = np.asarray(open_days, dtype=np.int64).ravel()
    close_f = np.asarray(close_days, dtype=np.int64).ravel()
    long_f = np.asarray(long_ids, dtype=np.int64).ravel()
    short_f = np.asarray(short_ids, dtype=np.int64).ravel()
    ranks = np.asarray(trade_rank, dtype=np.int64)
    n_port = len(portfolio_ranges)
    T = returns.shape[0]
    shape = (n_port, T, int(n_reps))
    pay_sum = np.zeros(shape)
    long_pay = np.zeros(shape)
    long_val = np.zeros(shape)
    short_pay = np.zeros(shape)
    short_val = np.zeros(shape)
    n_open = np.zeros(shape)
    if len(open_f):
        # Stable ascending-rank order.  For every replication this is the rank order
        # of the reference reductions; positions of one rank are non-overlapping.
        trade_order = np.argsort(ranks, kind="stable")
        lo = np.asarray([x[0] for x in portfolio_ranges], dtype=np.int64)
        hi = np.asarray([x[1] for x in portfolio_ranges], dtype=np.int64)
        _fused_books_kernel(
            open_f, close_f, long_f, short_f, np.asarray(returns, dtype=float), ranks,
            int(n_reps), trade_order, lo, hi,
            pay_sum, long_pay, long_val, short_pay, short_val, n_open,
        )

    keys = np.unique(month_of_day)
    out: list[dict[str, np.ndarray]] = []
    month_arr = np.asarray(month_of_day)
    for p, (lo, hi) in enumerate(portfolio_ranges):
        n_selected = hi - lo + 1
        with np.errstate(invalid="ignore", divide="ignore"):
            long_ret = np.where(long_val[p] > 0, long_pay[p] / long_val[p], 0.0)
            short_ret = np.where(short_val[p] > 0, short_pay[p] / short_val[p], 0.0)
        live = n_open[p] > 0
        # monthly_returns expects (day, series); the copy is only days x 4 x chunk,
        # not the dense rank books this path replaces.
        daily = np.empty((T, n_reps * 4))
        daily[:, 0:n_reps] = np.where(live, long_ret, np.nan)
        daily[:, n_reps:2 * n_reps] = np.where(live, short_ret, np.nan)
        daily[:, 2 * n_reps:3 * n_reps] = pay_sum[p] / n_selected
        # The fourth block is unused; keeping it out of the compounding calls below
        # avoids changing their arithmetic or allocating another temporary here.
        _, lm = monthly_returns(daily[:, 0:n_reps], month_arr)
        _, sm = monthly_returns(daily[:, n_reps:2 * n_reps], month_arr)
        _, cm = monthly_returns(daily[:, 2 * n_reps:3 * n_reps], month_arr)
        scale = n_open[p] / n_selected
        _, lc = monthly_returns(long_ret * scale, month_arr)
        _, sc = monthly_returns(short_ret * scale, month_arr)
        out.append({
            "employed": lm - sm,
            "committed_literal": cm,
            "committed_bookshare": lc - sc,
        })
    return keys, out


def book_returns(
    books: dict[str, np.ndarray],
    ranks: np.ndarray | list,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Daily value-weighted long-book and short-book returns and the open count, ``(T, n_reps)``.

    Mirrors ``evaluation._leg_arrays`` for the pipeline's ``short_weights="position"``:
    the short book weights each position by its own value ``prod (1 - r)``; a
    book whose value is zero contributes no return, and ``n_t`` counts positions
    open while either leg still has value.
    """
    idx = np.asarray(list(ranks), dtype=np.int64) - 1
    if idx.size and (idx.min() < 0 or idx.max() >= books["pay"].shape[1]):
        raise ValueError("rank out of range for the books")
    lpay = books["lpay"][:, idx, :].sum(axis=1)
    lval = books["lval"][:, idx, :]
    spay = books["spay"][:, idx, :]
    sval = books["sval"][:, idx, :]
    qval = books["qval"][:, idx, :]
    stock_ret = spay / np.where(sval > 0, sval, 1.0)
    short_pay = (qval * stock_ret).sum(axis=1)
    short_val = qval.sum(axis=1)
    # counted on the raw short value, so a position floored at zero still counts
    n_open = ((lval > 0) | (sval > 0)).sum(axis=1).astype(float)
    long_val = lval.sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        long_ret = np.where(long_val > 0, lpay / long_val, 0.0)
        short_ret = np.where(short_val > 0, short_pay / short_val, 0.0)
    return long_ret, short_ret, n_open


def vw_returns(
    books: dict[str, np.ndarray],
    ranks: np.ndarray | list,
    n_selected: int | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Daily "employed" and "committed" portfolio returns, ``(T, n_reps)`` each.

    Mirrors ``evaluation.portfolio_daily``: the long book's value-weighted return
    minus the short book's, NaN on a day with no position in the employed series
    and 0 in the committed one, which scales it by ``n_t / N`` with ``N`` the
    pairs selected (``len(ranks)``).
    """
    if n_selected is None:
        n_selected = len(list(ranks))
    long_ret, short_ret, n_open = book_returns(books, ranks)
    excess = np.where(n_open > 0, long_ret - short_ret, np.nan)
    committed = np.nan_to_num(excess) * n_open / n_selected
    return excess, committed


def payoff_months(
    books: dict[str, np.ndarray],
    ranks: np.ndarray | list,
    month_of_day: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Monthly committed returns of the literal ``sum_p pi_p,t / N`` reading.

    This is the payoff-sum half of ``evaluation.portfolio_monthly`` on a result
    with a non-empty trade log, vectorised over the same replication axis as
    :func:`book_months`.
    """
    idx = np.asarray(list(ranks), dtype=np.int64) - 1
    if idx.size and (idx.min() < 0 or idx.max() >= books["pay"].shape[1]):
        raise ValueError("rank out of range for the books")
    if idx.size == 0:
        return np.asarray(month_of_day), np.full((len(np.unique(month_of_day)), 0), np.nan)
    daily = books["pay"][:, idx, :].sum(axis=1) / idx.size
    return monthly_returns(daily, month_of_day)


def book_months(
    books: dict[str, np.ndarray],
    ranks: np.ndarray | list,
    month_of_day: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Monthly "employed" and "committed" returns, each book compounded first.

    Mirrors ``evaluation.portfolio_monthly``: the long and the short book are
    compounded to monthly returns and then differenced (GGR §2.3; the Table 1 =
    Table 7 identity). Employed books are NaN on days with no position;
    committed books are scaled by ``n_t / N`` before compounding. Returns the
    month keys and two ``(n_months, n_reps)`` arrays.
    """
    n_selected = len(list(ranks))
    long_ret, short_ret, n_open = book_returns(books, ranks)
    live = n_open > 0
    keys, lm = monthly_returns(np.where(live, long_ret, np.nan), month_of_day)
    _, sm = monthly_returns(np.where(live, short_ret, np.nan), month_of_day)
    scale = n_open / n_selected
    _, lc = monthly_returns(long_ret * scale, month_of_day)
    _, sc = monthly_returns(short_ret * scale, month_of_day)
    return keys, lm - sm, lc - sc


def monthly_returns(daily: np.ndarray, month_of_day: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Compound a daily ``(T, n_reps)`` series within calendar months.

    Same arithmetic as ``evaluation.cohort_monthly``: NaN days are skipped, the
    remaining days of a month compound multiplicatively.  Returns the month keys
    (in order) and a ``(n_months, n_reps)`` array of monthly returns; a
    month/replication with no valid day is NaN.
    """
    daily = np.asarray(daily, dtype=float)
    if daily.ndim == 1:
        daily = daily[:, None]
    month_of_day = np.asarray(month_of_day)
    keys = np.unique(month_of_day)
    out = np.full((keys.size, daily.shape[1]), np.nan)
    pos = np.searchsorted(keys, month_of_day)
    for j, key in enumerate(keys):
        rows = pos == j
        block = daily[rows]
        if block.size == 0:
            continue
        valid = ~np.isnan(block)
        growth = np.where(valid, 1.0 + np.nan_to_num(block), 1.0)
        has = valid.any(axis=0)
        out[j] = np.where(has, growth.cumprod(axis=0)[-1] - 1.0, np.nan)
    return keys, out