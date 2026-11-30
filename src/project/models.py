"""Cohort trading simulation for the GGR (2006) replication.

Implements the trading rules of METHOD.md / paper §2.2: entry at a 2-sigma
divergence of normalized prices, the wait 0/1 timing, exit at the next
crossing, end-of-period and delisting/last-row forced closes, re-opening after
convergence, and buy-and-hold leg accounting with per-pair capital accounts.

The optional ``recall`` input adds paper §3.9's short-recall robustness check
(Table 9 Panel B): a position whose *short* leg has a high-volume day is closed
early, with the same timing the rule uses for any other close. It is off by
default, so every shipped number is produced by the same code path as before.

The optional ``long_delisting_loss`` switch is the robustness check of the
paper's footnote 4 (RFS p. 804): an open position whose *long* leg delists
earns -100% on that leg that day. It is also off by default.

The day loop runs in a numba kernel over plain arrays; ``simulate_cohort``
prepares the arrays and wraps the results in pandas objects.
"""

from __future__ import annotations

from dataclasses import dataclass

import numba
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
    "open_day",
    "close_day",
]
REASONS = np.array(["converged", "end", "delisted", "recalled"], dtype=object)
_CONVERGED, _END, _DELISTED, _RECALLED = 0, 1, 2, 3


@dataclass
class CohortResult:
    """Outputs of :func:`simulate_cohort`.

    ``pair_returns``: dates x rank, r_p,t = pi_p,t / w_p,t-1 (0 when closed).
    ``pair_payoffs``: dates x rank, the dollar payoff pi_p,t of the $1 long /
    $1 short position (0 when closed); the pair's capital account is
    w_p,t = 1 + sum_{s<=t} pi_p,s. ``short_position_values``: dates x rank,
    the short position's own compounded return since it opened,
    prod (1 - r_short), floored at 0 (eq. 3 applied to the position's return
    rather than to the shorted stock's price). ``opened``: rank -> bool, opened
    at least once. ``trades``: trade log with ``TRADE_COLUMNS``; ``open_day`` /
    ``close_day`` are 0-based positions in the trading calendar.
    """

    pair_returns: pd.DataFrame
    opened: pd.Series
    trades: pd.DataFrame
    pair_payoffs: pd.DataFrame | None = None
    long_payoffs: pd.DataFrame | None = None
    long_values: pd.DataFrame | None = None
    short_payoffs: pd.DataFrame | None = None
    short_values: pd.DataFrame | None = None
    short_position_values: pd.DataFrame | None = None


def _empty_result(dates: pd.Index) -> CohortResult:
    return CohortResult(
        pair_returns=pd.DataFrame(index=dates, columns=[], dtype=float),
        opened=pd.Series(dtype=bool),
        trades=pd.DataFrame(columns=TRADE_COLUMNS),
        pair_payoffs=pd.DataFrame(index=dates, columns=[], dtype=float),
        long_payoffs=pd.DataFrame(index=dates, columns=[], dtype=float),
        long_values=pd.DataFrame(index=dates, columns=[], dtype=float),
        short_payoffs=pd.DataFrame(index=dates, columns=[], dtype=float),
        short_values=pd.DataFrame(index=dates, columns=[], dtype=float),
        short_position_values=pd.DataFrame(index=dates, columns=[], dtype=float),
    )


@numba.njit(cache=True, error_model="numpy")
def _simulate_kernel(P, R, term, last_valid, col1, col2, sigma, wait, RC, use_recall, recall_lock,
                      recall_rearm, long_delisting_loss=0, trigger_mult=2.0,
                      fresh_divergence=0, recall_immediate=0, recall_either=0):
    """Day loop of the trading rule; see ``simulate_cohort`` for the conventions.

    ``RC`` (days x stock columns, bool) marks the high-volume days of a short
    recall and is read only when ``use_recall`` is 1, for the day's *short*
    column; ``converged``, ``end`` and ``delisted`` closes are unaffected.
    ``recall_immediate`` (default 0) closes the pair at the close of the flagged
    day itself instead of the next day, and ``recall_either`` (default 0) also
    tests the long column for a flag; both are recall readings measured in
    REVIEW_NOTES section 74 and change nothing at their defaults.
    With ``long_delisting_loss`` 1, an open pair's long leg returns -1.0 on a
    ``term`` row of its stock instead of that row's return; the short leg and
    the prices that drive the rule are unaffected.

    Returns ``pair_ret`` and ``pair_pay`` (T x n), ``opened`` (n) and the trade
    log as parallel arrays: pair index, open day, close day, reason code, long
    column, short column, payoff. A pair closes at most once per day (it can
    close and reopen on the same day), so ``n * T`` log slots always suffice.
    """
    T = P.shape[0]
    n = col1.shape[0]
    pair_ret = np.zeros((T, n))
    pair_pay = np.zeros((T, n))
    long_pay = np.zeros((T, n))
    long_val = np.zeros((T, n))
    short_pay = np.zeros((T, n))
    short_val = np.zeros((T, n))
    short_pos_val = np.zeros((T, n))
    opened = np.zeros(n, dtype=np.bool_)
    is_open = np.zeros(n, dtype=np.bool_)
    pending = np.zeros(n, dtype=np.bool_)
    pending_sign = np.zeros(n, dtype=np.int64)
    exit_pending = np.zeros(n, dtype=np.bool_)
    recall_pending = np.zeros(n, dtype=np.bool_)
    disarmed = np.zeros(n, dtype=np.bool_)
    locked = np.zeros(n, dtype=np.bool_)
    L = np.ones(n)
    S = np.ones(n)
    Q = np.ones(n)
    w = np.ones(n)
    s0 = np.zeros(n, dtype=np.int64)
    long_col = np.zeros(n, dtype=np.int64)
    short_col = np.zeros(n, dtype=np.int64)
    open_day = np.zeros(n, dtype=np.int64)

    cap = n * T + 1
    tr_pair = np.empty(cap, dtype=np.int64)
    tr_open = np.empty(cap, dtype=np.int64)
    tr_close = np.empty(cap, dtype=np.int64)
    tr_reason = np.empty(cap, dtype=np.int64)
    tr_long = np.empty(cap, dtype=np.int64)
    tr_short = np.empty(cap, dtype=np.int64)
    tr_payoff = np.empty(cap)
    m = 0

    if fresh_divergence == 1:
        # "Open a position when prices diverge" read as an event: a pair that
        # already sits outside the band at the end of formation (day 0 under the
        # continued normalization) has not diverged inside the trading period,
        # so it waits until its spread has come back inside the band.
        for k in range(n):
            if abs(P[0, col1[k]] - P[0, col2[k]]) > trigger_mult * sigma[k]:
                disarmed[k] = True

    for t in range(T):
        last_day = t == T - 1
        for k in range(n):
            if is_open[k]:
                r_long = R[t, long_col[k]]
                if long_delisting_loss == 1 and term[t, long_col[k]]:
                    r_long = -1.0
                new_l = L[k] * (1.0 + r_long)
                new_s = S[k] * (1.0 + R[t, short_col[k]])
                pi = (new_l - L[k]) - (new_s - S[k])
                pair_ret[t, k] = pi / w[k]
                pair_pay[t, k] = pi
                long_pay[t, k] = new_l - L[k]
                long_val[t, k] = L[k]
                short_pay[t, k] = new_s - S[k]
                short_val[t, k] = S[k]
                short_pos_val[t, k] = Q[k]
                Q[k] = max(Q[k] * (1.0 - R[t, short_col[k]]), 0.0)
                w[k] += pi
                L[k] = new_l
                S[k] = new_s

        for k in range(n):
            a, b = col1[k], col2[k]
            spread = P[t, a] - P[t, b]
            sign = 1 if spread > 0.0 else (-1 if spread < 0.0 else 0)
            term_t = term[t, a] or term[t, b]
            lastrow_t = last_valid[a] == t or last_valid[b] == t
            alive = last_valid[a] >= t and last_valid[b] >= t
            if disarmed[k] and abs(spread) <= trigger_mult * sigma[k]:
                disarmed[k] = False

            if is_open[k]:
                crossing = sign != s0[k]
                recalled = use_recall == 1 and RC[t, short_col[k]]
                if recall_either == 1 and use_recall == 1 and not recalled:
                    recalled = RC[t, long_col[k]]
                if wait == 0:
                    converge = crossing or recalled
                    forced = recalled
                else:
                    forced = recall_pending[k] or (recall_immediate == 1 and recalled)
                    converge = exit_pending[k] or forced
                if converge or term_t or lastrow_t or last_day:
                    if term_t:
                        reason = _DELISTED
                    elif forced:
                        reason = _RECALLED
                    elif converge:
                        reason = _CONVERGED
                    else:
                        reason = _END
                    tr_pair[m] = k
                    tr_open[m] = open_day[k]
                    tr_close[m] = t
                    tr_reason[m] = reason
                    tr_long[m] = long_col[k]
                    tr_short[m] = short_col[k]
                    tr_payoff[m] = L[k] - S[k]
                    m += 1
                    is_open[k] = False
                    exit_pending[k] = False
                    recall_pending[k] = False
                    if term_t or lastrow_t or last_day or forced and recall_lock == 1:
                        locked[k] = True
                    elif forced and recall_rearm == 1:
                        disarmed[k] = True
                elif wait == 1:
                    if crossing:
                        exit_pending[k] = True
                    if recalled:
                        recall_pending[k] = True

            if wait == 1 and pending[k] and not locked[k]:
                pending[k] = False
                if sign == pending_sign[k] and alive and not term_t and not lastrow_t:
                    is_open[k] = True
                    opened[k] = True
                    L[k] = 1.0
                    S[k] = 1.0
                    Q[k] = 1.0
                    s0[k] = pending_sign[k]
                    open_day[k] = t
                    if sign < 0:
                        long_col[k], short_col[k] = a, b
                    else:
                        long_col[k], short_col[k] = b, a

            if (
                not is_open[k]
                and not locked[k]
                and not pending[k]
                and not disarmed[k]
                and alive
                and not term_t
                and not lastrow_t
                and abs(spread) > trigger_mult * sigma[k]
            ):
                if wait == 0:
                    if t + 1 <= T - 1:
                        is_open[k] = True
                        opened[k] = True
                        L[k] = 1.0
                        S[k] = 1.0
                        Q[k] = 1.0
                        s0[k] = sign
                        open_day[k] = t
                        if sign < 0:
                            long_col[k], short_col[k] = a, b
                        else:
                            long_col[k], short_col[k] = b, a
                elif t + 2 <= T - 1:
                    pending[k] = True
                    pending_sign[k] = sign

    return (pair_ret, pair_pay, long_pay, long_val, short_pay, short_val, short_pos_val, opened, tr_pair[:m], tr_open[:m], tr_close[:m], tr_reason[:m],
            tr_long[:m], tr_short[:m], tr_payoff[:m])


def _last_valid_rows(valid: np.ndarray) -> np.ndarray:
    """Per column, the last row index where ``valid`` is True, or -1."""
    T = valid.shape[0]
    any_valid = valid.any(axis=0)
    last = T - 1 - np.argmax(valid[::-1], axis=0)
    return np.where(any_valid, last, -1).astype(np.int64)



@dataclass
class PreparedCohort:
    """Aligned arrays shared by every simulation of one cohort."""

    dates: pd.Index
    permnos: np.ndarray
    R: np.ndarray
    term: np.ndarray
    last_valid: np.ndarray
    P: np.ndarray
    col1: np.ndarray
    col2: np.ndarray
    sigma: np.ndarray
    ranks: np.ndarray


def prepare_cohort_arrays(
    pairs: pd.DataFrame,
    trade_returns: pd.DataFrame,
    terminal: pd.DataFrame,
    start_levels: pd.Series | None = None,
) -> PreparedCohort:
    """Prepare the market arrays of ``simulate_cohort`` once for repeated scenarios."""
    permnos = np.unique(
        np.concatenate([pairs["permno_1"].to_numpy(), pairs["permno_2"].to_numpy()])
    )
    rets = trade_returns.reindex(columns=permnos).astype(float)
    raw = rets.to_numpy()
    term = terminal.reindex(columns=permnos).fillna(False).astype(bool).to_numpy()
    R = np.nan_to_num(raw, nan=0.0)
    last_valid = _last_valid_rows(~np.isnan(raw) | term)

    if start_levels is None:
        P = normalized_prices(rets).to_numpy()
    else:
        levels = pd.Series(start_levels, dtype=float).reindex(permnos)
        if levels.isna().any():
            missing = list(levels.index[levels.isna()][:5])
            raise ValueError(f"start_levels missing for permnos {missing}")
        P = np.cumprod(1.0 + R, axis=0) * levels.to_numpy()

    return PreparedCohort(
        dates=trade_returns.index,
        permnos=permnos,
        R=np.ascontiguousarray(R, dtype=np.float64),
        term=np.ascontiguousarray(term),
        last_valid=last_valid,
        P=np.ascontiguousarray(P, dtype=np.float64),
        col1=np.searchsorted(permnos, pairs["permno_1"].to_numpy()).astype(np.int64),
        col2=np.searchsorted(permnos, pairs["permno_2"].to_numpy()).astype(np.int64),
        sigma=pairs["sigma"].to_numpy(float),
        ranks=pairs["rank"].to_numpy(),
    )


def simulate_prepared_cohort(
    prepared: PreparedCohort,
    wait: int = 0,
    recall: pd.DataFrame | np.ndarray | None = None,
    recall_lock: bool = False,
    recall_rearm: bool = False,
    recall_immediate: bool = False,
    recall_either: bool = False,
    long_delisting_loss: bool = False,
    trigger_mult: float = 2.0,
    fresh_divergence: bool = False,
):
    """Run the kernel on prepared arrays and return its raw array tuple.

    ``recall`` may be a wide frame, as in ``simulate_cohort``, or an already aligned
    ``(days x prepared.permnos)`` boolean array.  The array form lets repeated recall
    scenarios share both the market preparation and the aligned recall matrix.
    """
    if wait not in (0, 1):
        raise ValueError(f"wait must be 0 or 1, got {wait}")
    dates = prepared.dates
    if recall is None:
        RC = np.zeros((len(dates), 1), dtype=np.bool_)
        use_recall = 0
    elif isinstance(recall, np.ndarray) and recall.shape == (len(dates), len(prepared.permnos)):
        RC = np.ascontiguousarray(recall, dtype=np.bool_)
        use_recall = 1
    else:
        RC = np.ascontiguousarray(
            pd.DataFrame(recall)
            .reindex(index=dates, columns=prepared.permnos)
            .fillna(False)
            .to_numpy(dtype=bool)
        )
        use_recall = 1
    return _simulate_kernel(
        prepared.P,
        prepared.R,
        prepared.term,
        prepared.last_valid,
        prepared.col1,
        prepared.col2,
        prepared.sigma,
        int(wait),
        RC,
        use_recall,
        int(recall_lock),
        int(recall_rearm),
        int(long_delisting_loss),
        float(trigger_mult),
        int(fresh_divergence),
        int(recall_immediate),
        int(recall_either),
    )


def kernel_trades(prepared: PreparedCohort, kernel_result) -> pd.DataFrame:
    """The trade log frame of one raw kernel result."""
    (_pair_ret, _pair_pay, _long_pay, _long_val, _short_pay, _short_val, _short_pos_val,
     _opened, k, o, c, reason, lc, sc, payoff) = kernel_result
    return pd.DataFrame(
        {
            "rank": prepared.ranks[k].astype(np.int64),
            "open_date": prepared.dates[o],
            "close_date": prepared.dates[c],
            "reason": REASONS[reason],
            "long_permno": prepared.permnos[lc].astype(np.int64),
            "short_permno": prepared.permnos[sc].astype(np.int64),
            "payoff": payoff,
            "open_day": o,
            "close_day": c,
        },
        columns=TRADE_COLUMNS,
    )


def wrap_prepared_result(prepared: PreparedCohort, kernel_result) -> CohortResult:
    """Wrap one raw kernel result in the pandas objects of ``CohortResult``."""
    (pair_ret, pair_pay, long_pay, long_val, short_pay, short_val, short_pos_val,
     opened) = kernel_result[:8]
    dates = prepared.dates
    ranks = prepared.ranks
    rank_index = pd.Index(ranks, name="rank")
    trades = kernel_trades(prepared, kernel_result)
    return CohortResult(
        pair_returns=pd.DataFrame(pair_ret, index=dates, columns=rank_index),
        opened=pd.Series(opened, index=rank_index, name="opened"),
        trades=trades,
        pair_payoffs=pd.DataFrame(pair_pay, index=dates, columns=rank_index),
        long_payoffs=pd.DataFrame(long_pay, index=dates, columns=rank_index),
        long_values=pd.DataFrame(long_val, index=dates, columns=rank_index),
        short_payoffs=pd.DataFrame(short_pay, index=dates, columns=rank_index),
        short_values=pd.DataFrame(short_val, index=dates, columns=rank_index),
        short_position_values=pd.DataFrame(short_pos_val, index=dates, columns=rank_index),
    )

def simulate_cohort(
    pairs: pd.DataFrame,
    trade_returns: pd.DataFrame,
    terminal: pd.DataFrame,
    wait: int = 0,
    start_levels: pd.Series | None = None,
    recall: pd.DataFrame | None = None,
    recall_lock: bool = False,
    recall_rearm: bool = False,
    recall_immediate: bool = False,
    recall_either: bool = False,
    long_delisting_loss: bool = False,
    trigger_mult: float = 2.0,
    fresh_divergence: bool = False,
) -> CohortResult:
    """Simulate one cohort's 6-month trading period.

    Parameters
    ----------
    pairs:
        ``select_pairs`` output (rank, permno_1, permno_2, distance, sigma).
    trade_returns:
        Wide (trading dates x permno) daily returns. NaN = no row/unknown and is
        treated as 0.0 (price unchanged) per METHOD.md.
    terminal:
        Wide (trading dates x permno) bool flags for ``dlydelflg == 'Y'`` rows.
    wait:
        0 opens at the close of the signal day (returns accrue from the next
        day) and closes at the close of the crossing day; 1 opens at the close
        of the following day (returns accrue two days after the signal),
        skipping signals whose prices cross on that intervening day, and
        closes at the close of the day after the crossing. A wait-1 signal on
        the second-to-last day is dropped, since it could only open on the last
        day with nothing to accrue. Forced exits (delisting, a stock's last
        available row, end of period) are never delayed, and a pair closed by
        one cannot reopen.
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
    recall:
        Optional wide (trading dates x permno) bool table of *short recalls*,
        True on a day on which that stock's daily volume is a high-volume day
        (paper §3.9: "daily volume exceeds average daily volume over the 18
        months ... by more than one standard deviation"). While a position is
        open and its **short** leg has a recall day, the pair is closed early:
        under ``wait=0`` at the close of that day, under ``wait=1`` at the close
        of the following day, i.e. exactly the timing the rule gives a
        convergence close. The close is logged with reason ``recalled``, unless a
        delisting falls on the same day, which wins the label; a last-row or
        end-of-period close on the same day is also logged ``recalled`` but still
        locks the pair for the rest of the cohort. ``None`` (default) never recalls,
        so the simulation is the plain rule. Missing/NaN entries are False, so
        a stock with no volume data (every Nasdaq stock before November 1982)
        is never recalled.
    recall_lock:
        Only meaningful with ``recall``: when True, a recall also ends the pair
        for the rest of the cohort, so the position cannot re-open (a recalled
        short has to find new borrow). Default False lets a recalled pair
        re-open on a later 2-sigma divergence, the rule's normal behaviour after
        any other close.
    recall_rearm:
        Only meaningful with ``recall``: after a recall the pair may only be
        re-entered once the spread has come back inside the 2-sigma band and a
        new divergence episode fires. A recall leaves the spread divergent, so
        without this the pair re-opens the next day on the signal that was
        already open, which a recall does not permit. Default False.
    recall_immediate:
        Only meaningful with ``recall``: close the pair at the close of the
        flagged day even under ``wait=1``, since a recall is forced out rather
        than a trading decision the one-day wait applies to. Default False.
    recall_either:
        Only meaningful with ``recall``: a high-volume day on either leg closes
        the pair, not only on the short leg. Default False, the paper's rule.
    long_delisting_loss:
        The robustness check of the paper's footnote 4 (RFS p. 804): every
        delisted long position is assumed to lose 100%. When True, an open
        position whose long leg has a terminal row that day books a -1.0 return
        on that leg (the long position is wiped out) instead of the row's own
        return; a delisting short leg keeps its actual return. The pair still
        closes ``delisted`` that day. Default False, the plain rule.

    A pair can only signal, or execute a pending wait-1 open, while both
    stocks still have data: after a stock's last available row its price is
    frozen and no new position is taken. Trade reasons: ``delisted`` (a
    terminal row), ``converged`` (the prices crossed, including a delayed
    wait-1 convergence executed on the last day), ``recalled`` (a short recall
    closed it, see ``recall``) and ``end`` (a stock's last row or the end of
    the period).
    """
    if pairs.empty or len(trade_returns.index) == 0:
        return _empty_result(trade_returns.index)
    prepared = prepare_cohort_arrays(pairs, trade_returns, terminal, start_levels)
    kernel_result = simulate_prepared_cohort(
        prepared,
        wait=wait,
        recall=recall,
        recall_lock=recall_lock,
        recall_rearm=recall_rearm,
        recall_immediate=recall_immediate,
        recall_either=recall_either,
        long_delisting_loss=long_delisting_loss,
        trigger_mult=trigger_mult,
        fresh_divergence=fresh_divergence,
    )
    return wrap_prepared_result(prepared, kernel_result)
