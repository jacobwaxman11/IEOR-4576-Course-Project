"""Tests for E4: stability-monitoring exit rule (``project.extension.stability``)."""

from __future__ import annotations

import numpy as np
import pandas as pd

from project.evaluation import portfolio_monthly
from project.extension import manifest, runner, stability
from project.features import normalized_prices
from project.models import simulate_cohort


def _cohort_fixture(seed: int = 42, n_form: int = 120, n_trade: int = 80):
    """Synthetic cohort with shared-leg distance pairs, multiple trades, and a delisting."""
    rng = np.random.default_rng(seed)
    all_dates = pd.bdate_range("2019-07-01", periods=n_form + n_trade)
    form_dates = all_dates[:n_form]
    trade_dates = all_dates[n_form:]
    permnos = [1001, 1002, 1003, 1004, 1005, 1006]

    mkt = pd.Series(rng.normal(0.0003, 0.009, len(all_dates)), index=all_dates, name="vwretd")
    rets = {}
    # Create tight pairs in formation; share stock 1001 across two pairs explicitly below.
    base_a = 0.9 * mkt.to_numpy() + rng.normal(0.0, 0.003, len(all_dates))
    base_b = 1.1 * mkt.to_numpy() + rng.normal(0.0, 0.003, len(all_dates))
    rets[1001] = base_a + rng.normal(0.0, 0.0015, len(all_dates))
    rets[1002] = base_a + rng.normal(0.0, 0.0015, len(all_dates))
    rets[1003] = base_a + rng.normal(0.0, 0.0018, len(all_dates))
    rets[1004] = base_b + rng.normal(0.0, 0.0015, len(all_dates))
    rets[1005] = base_b + rng.normal(0.0, 0.0015, len(all_dates))
    rets[1006] = 0.8 * mkt.to_numpy() + rng.normal(0.0, 0.004, len(all_dates))

    # Inject trading-window divergences and crossings so pairs actively open and close.
    rets[1001][n_form + 5 : n_form + 10] += 0.015
    rets[1002][n_form + 5 : n_form + 10] -= 0.015
    rets[1001][n_form + 15 : n_form + 22] -= 0.016
    rets[1002][n_form + 15 : n_form + 22] += 0.016
    rets[1004][n_form + 12 : n_form + 18] += 0.018
    rets[1005][n_form + 12 : n_form + 18] -= 0.018

    panel = pd.DataFrame(rets, index=all_dates)
    form_returns = panel.loc[form_dates]
    trade_returns = panel.loc[trade_dates].copy()
    terminal = pd.DataFrame(False, index=trade_dates, columns=permnos)
    # Stock 1006 delists at trading day 55.
    terminal.iloc[55, terminal.columns.get_loc(1006)] = True
    trade_returns.iloc[56:, trade_returns.columns.get_loc(1006)] = np.nan

    prices_form = normalized_prices(form_returns)
    # Ensure a shared stock (1001) appears in multiple pairs to test column duplication.
    pairs = pd.DataFrame({
        "rank": [1, 2, 3, 4],
        "permno_1": [1001, 1001, 1004, 1005],
        "permno_2": [1002, 1003, 1005, 1006],
        "distance": [0.02, 0.03, 0.025, 0.08],
        "sigma": [
            float(np.sqrt(np.mean((prices_form[p1] - prices_form[p2]) ** 2)))
            for p1, p2 in ((1001, 1002), (1001, 1003), (1004, 1005), (1005, 1006))
        ],
    })
    start_levels = prices_form.iloc[-1]
    return pairs, form_returns, trade_returns, terminal, start_levels, mkt


def test_monitor_never_firing_reproduces_distance_at_both_waits():
    """With no confirmed flags, E4 reproduces E2 distance bit-for-bit at wait 0 and wait 1."""
    pairs, form_returns, trade_returns, terminal, start_levels, mkt = _cohort_fixture()

    # 1. Direct unflagged confirmation array (-1 for every pair).
    unflagged = np.full(len(pairs), -1, dtype=np.int64)
    # 2. Full make_simulator with non-binding thresholds so the monitor runs and never fires.
    sim = stability.make_simulator(
        {
            "window": 60,
            "min_breaches": 4,
            "confirm_days": 999,
            "corr_mult": -10.0,
            "vol_mult": 1000.0,
            "beta_drift": 1000.0,
        },
        formation_returns=form_returns,
        market_returns=mkt,
    )

    for wait in (0, 1):
        baseline = simulate_cohort(
            pairs, trade_returns, terminal, wait=wait, start_levels=start_levels
        )
        assert len(baseline.trades) > 0, "fixture must exercise active trades"
        direct = stability.simulate_with_confirmation(
            pairs, trade_returns, terminal, unflagged, wait=wait, start_levels=start_levels
        )
        via_hook = sim(pairs, trade_returns, terminal, wait=wait, start_levels=start_levels)

        for candidate in (direct, via_hook):
            pd.testing.assert_frame_equal(candidate.pair_returns, baseline.pair_returns)
            pd.testing.assert_frame_equal(candidate.pair_payoffs, baseline.pair_payoffs)
            pd.testing.assert_frame_equal(candidate.long_payoffs, baseline.long_payoffs)
            pd.testing.assert_frame_equal(candidate.short_payoffs, baseline.short_payoffs)
            pd.testing.assert_frame_equal(
                candidate.short_position_values, baseline.short_position_values
            )
            pd.testing.assert_series_equal(candidate.opened, baseline.opened)
            pd.testing.assert_frame_equal(candidate.trades, baseline.trades)
            for capital in ("committed", "employed"):
                m_cand = portfolio_monthly(candidate, None, capital, "position")
                m_base = portfolio_monthly(baseline, None, capital, "position")
                pd.testing.assert_series_equal(m_cand, m_base)


def test_timing_wait0_same_day_and_wait1_next_day():
    """An open pair confirmed on day c closes on day c at wait=0 and day c+1 at wait=1."""
    dates = pd.bdate_range("2021-01-04", periods=25)
    # Pair diverges sharply on day 2 and stays diverged (never crosses on its own).
    r1 = np.zeros(len(dates))
    r2 = np.zeros(len(dates))
    r1[2] = 0.08
    r2[2] = -0.08
    r1[10] = 0.01  # distinct return on day 10
    r1[11] = -0.02  # distinct return on day 11 (accrues under wait=1, not wait=0)
    trade_returns = pd.DataFrame({101: r1, 102: r2}, index=dates)
    terminal = pd.DataFrame(False, index=dates, columns=[101, 102])
    pairs = pd.DataFrame({
        "rank": [1],
        "permno_1": [101],
        "permno_2": [102],
        "distance": [0.01],
        "sigma": [0.02],
    })
    start_levels = pd.Series({101: 1.0, 102: 1.0})
    confirm_day = 10
    confirmed = np.array([confirm_day], dtype=np.int64)

    res_w0 = stability.simulate_with_confirmation(
        pairs, trade_returns, terminal, confirmed, wait=0, start_levels=start_levels
    )
    assert len(res_w0.trades) == 1
    tr0 = res_w0.trades.iloc[0]
    assert int(tr0["open_day"]) == 2
    assert int(tr0["close_day"]) == confirm_day
    assert tr0["reason"] == "unstable"
    assert float(res_w0.pair_payoffs.iloc[confirm_day + 1, 0]) == 0.0

    res_w1 = stability.simulate_with_confirmation(
        pairs, trade_returns, terminal, confirmed, wait=1, start_levels=start_levels
    )
    assert len(res_w1.trades) == 1
    tr1 = res_w1.trades.iloc[0]
    assert int(tr1["open_day"]) == 3
    assert int(tr1["close_day"]) == confirm_day + 1
    assert tr1["reason"] == "unstable"
    # Day 11's return accrued under wait=1 because exit happened at close of day 11.
    assert float(res_w1.pair_payoffs.iloc[confirm_day + 1, 0]) != 0.0


def test_flagged_pair_never_reopens_and_flat_flagged_pair_never_opens():
    """After an unstable exit no reopen occurs, and a flat flagged pair never opens later."""
    dates = pd.bdate_range("2021-01-04", periods=30)
    # Pair 1 opens early, gets flagged on day 8, then crosses and diverges hugely on day 18.
    # Pair 2 stays flat until day 5 (flagged while flat), then diverges on day 5, 6 and 15.
    r1 = np.zeros(len(dates))
    r2 = np.zeros(len(dates))
    r1[1] = 0.07
    r2[1] = -0.07
    r1[14] = -0.14
    r2[14] = 0.14
    r1[18] = 0.10
    r2[18] = -0.10

    r3 = np.zeros(len(dates))
    r4 = np.zeros(len(dates))
    # Diverge right on confirmation day 5 AND again on day 15: neither may open.
    r3[5] = 0.09
    r4[5] = -0.09
    r3[15] = 0.09
    r4[15] = -0.09

    trade_returns = pd.DataFrame({101: r1, 102: r2, 201: r3, 202: r4}, index=dates)
    terminal = pd.DataFrame(False, index=dates, columns=[101, 102, 201, 202])
    pairs = pd.DataFrame({
        "rank": [1, 2],
        "permno_1": [101, 201],
        "permno_2": [102, 202],
        "distance": [0.01, 0.01],
        "sigma": [0.02, 0.02],
    })
    start_levels = pd.Series({101: 1.0, 102: 1.0, 201: 1.0, 202: 1.0})
    confirmed = np.array([8, 5], dtype=np.int64)

    for wait in (0, 1):
        res = stability.simulate_with_confirmation(
            pairs, trade_returns, terminal, confirmed, wait=wait, start_levels=start_levels
        )
        p1_trades = res.trades[res.trades["rank"] == 1]
        p2_trades = res.trades[res.trades["rank"] == 2]
        assert len(p1_trades) == 1, f"flagged open pair reopened at wait={wait}"
        assert p1_trades.iloc[0]["reason"] == "unstable"
        assert int(p1_trades.iloc[0]["close_day"]) == 8 + wait
        assert p2_trades.empty, f"flat flagged pair opened at wait={wait}"
        assert not bool(res.opened.loc[2])


def test_causality_perturbing_returns_after_day_t_changes_no_flag_up_to_t():
    """Changing leg or market returns after day t cannot alter any signal or flag on <= t."""
    pairs, form_returns, trade_returns, _terminal, start_levels, mkt = _cohort_fixture(seed=11)
    cutoff = 35
    perturbed_trade = trade_returns.copy()
    perturbed_mkt = mkt.copy()
    # Massive post-cutoff shocks across all legs and market.
    rng = np.random.default_rng(999)
    perturbed_trade.iloc[cutoff + 1 :] = rng.uniform(-0.25, 0.25, size=perturbed_trade.iloc[cutoff + 1 :].shape)
    trade_cut_date = trade_returns.index[cutoff]
    perturbed_mkt.loc[perturbed_mkt.index > trade_cut_date] = -0.15

    params = {"window": 40, "min_breaches": 1, "confirm_days": 3}
    orig_days = stability.compute_confirmation_days(
        pairs,
        form_returns,
        trade_returns,
        start_levels=start_levels,
        market_returns=mkt,
        params=params,
    )
    pert_days = stability.compute_confirmation_days(
        pairs,
        form_returns,
        perturbed_trade,
        start_levels=start_levels,
        market_returns=perturbed_mkt,
        params=params,
    )
    for k in range(len(pairs)):
        orig_le = 0 <= orig_days[k] <= cutoff
        pert_le = 0 <= pert_days[k] <= cutoff
        assert orig_le == pert_le
        if orig_le:
            assert orig_days[k] == pert_days[k]

    # Also verify each individual signal array on days 0..cutoff.
    p1, p2 = int(pairs.iloc[0]["permno_1"]), int(pairs.iloc[0]["permno_2"])
    pf = normalized_prices(form_returns)
    pt_orig = (1.0 + trade_returns.fillna(0.0)).cumprod() * pf.iloc[-1]
    pt_pert = (1.0 + perturbed_trade.fillna(0.0)).cumprod() * pf.iloc[-1]
    sf = (pf[p1] - pf[p2]).to_numpy()
    st_orig = (pt_orig[p1] - pt_orig[p2]).to_numpy()
    st_pert = (pt_pert[p1] - pt_pert[p2]).to_numpy()

    s1_o = stability.correlation_break_signal(
        form_returns[p1], form_returns[p2], trade_returns[p1], trade_returns[p2], window=40
    )
    s1_p = stability.correlation_break_signal(
        form_returns[p1], form_returns[p2], perturbed_trade[p1], perturbed_trade[p2], window=40
    )
    np.testing.assert_array_equal(s1_o[: cutoff + 1], s1_p[: cutoff + 1])

    s2_o = stability.spread_volatility_signal(sf, st_orig, window=40)
    s2_p = stability.spread_volatility_signal(sf, st_pert, window=40)
    np.testing.assert_array_equal(s2_o[: cutoff + 1], s2_p[: cutoff + 1])

    s3_o = stability.mean_reversion_lost_signal(sf, st_orig, window=40)
    s3_p = stability.mean_reversion_lost_signal(sf, st_pert, window=40)
    np.testing.assert_array_equal(s3_o[: cutoff + 1], s3_p[: cutoff + 1])

    mf = mkt.reindex(form_returns.index)
    s4_o = stability.beta_drift_signal(
        form_returns[p1], form_returns[p2], mf,
        trade_returns[p1], trade_returns[p2], mkt.reindex(trade_returns.index),
        window=40,
    )
    s4_p = stability.beta_drift_signal(
        form_returns[p1], form_returns[p2], mf,
        perturbed_trade[p1], perturbed_trade[p2], perturbed_mkt.reindex(trade_returns.index),
        window=40,
    )
    np.testing.assert_array_equal(s4_o[: cutoff + 1], s4_p[: cutoff + 1])


def test_signal1_correlation_break_on_constructed_series():
    rng = np.random.default_rng(1)
    common_f = rng.normal(0.0, 0.01, 100)
    r1_f = common_f + rng.normal(0.0, 0.002, 100)
    r2_f = common_f + rng.normal(0.0, 0.002, 100)

    # Stable continuation: correlation stays ~0.96, never below 0.5 * 0.96.
    common_t = rng.normal(0.0, 0.01, 60)
    r1_stable = common_t + rng.normal(0.0, 0.002, 60)
    r2_stable = common_t + rng.normal(0.0, 0.002, 60)
    assert not stability.correlation_break_signal(
        r1_f, r2_f, r1_stable, r2_stable, window=40
    ).any()

    # Broken continuation: opposite common shock drives trailing correlation negative.
    r1_broken = common_t + rng.normal(0.0, 0.002, 60)
    r2_broken = -common_t + rng.normal(0.0, 0.002, 60)
    flags = stability.correlation_break_signal(r1_f, r2_f, r1_broken, r2_broken, window=40)
    assert not flags[0]
    assert flags[-10:].all()


def test_signal2_spread_volatility_on_constructed_series():
    rng = np.random.default_rng(2)
    s_form = np.cumsum(rng.normal(0.0, 0.002, 100))
    s_calm = s_form[-1] + np.cumsum(rng.normal(0.0, 0.002, 60))
    assert not stability.spread_volatility_signal(s_form, s_calm, window=40).any()

    s_wild = s_form[-1] + np.cumsum(rng.normal(0.0, 0.012, 60))
    flags = stability.spread_volatility_signal(s_form, s_wild, window=40)
    assert flags[-10:].all()


def test_signal3_mean_reversion_lost_on_constructed_series():
    rng = np.random.default_rng(3)
    # Fast AR(1) mean-reverting spread: phi = 0.7 -> half-life ~ 1.9 days.
    s_rev = np.zeros(160)
    for i in range(1, len(s_rev)):
        s_rev[i] = 0.70 * s_rev[i - 1] + rng.normal(0.0, 0.005)
    assert not stability.mean_reversion_lost_signal(s_rev[:100], s_rev[100:], window=40).any()

    # Monotone drift in trading: b >= 0 -> half_life is NaN -> breaches.
    s_drift = s_rev[99] + np.linspace(0.01, 0.60, 60)
    flags_drift = stability.mean_reversion_lost_signal(s_rev[:100], s_drift, window=40)
    assert flags_drift[-5:].all()

    # Deterministic very slow decay: s_t = 0.99 * s_{t-1} -> half-life ~ 69 > window=40.
    s_slow = 0.5 * (0.99 ** np.arange(160))
    flags_slow = stability.mean_reversion_lost_signal(s_slow[:100], s_slow[100:], window=40)
    assert flags_slow.all()


def test_signal4_beta_drift_on_constructed_series():
    rng = np.random.default_rng(4)
    mkt_f = rng.normal(0.0, 0.01, 100)
    mkt_t = rng.normal(0.0, 0.01, 60)
    # Formation: both legs have beta = 1.0 -> gap = 0.0.
    r1_f = 1.0 * mkt_f + rng.normal(0.0, 0.001, 100)
    r2_f = 1.0 * mkt_f + rng.normal(0.0, 0.001, 100)

    # Small drift (gap = 0.2 <= 0.5): never breaches.
    r1_small = 1.2 * mkt_t + rng.normal(0.0, 0.001, 60)
    r2_small = 1.0 * mkt_t + rng.normal(0.0, 0.001, 60)
    assert not stability.beta_drift_signal(
        r1_f, r2_f, mkt_f, r1_small, r2_small, mkt_t, window=40
    ).any()

    # Large drift (beta_1 = 2.0, beta_2 = 0.8 -> gap = 1.2 > 0.5): breaches.
    r1_big = 2.0 * mkt_t + rng.normal(0.0, 0.001, 60)
    r2_big = 0.8 * mkt_t + rng.normal(0.0, 0.001, 60)
    flags = stability.beta_drift_signal(
        r1_f, r2_f, mkt_f, r1_big, r2_big, mkt_t, window=40
    )
    assert flags[-10:].all()


def test_confirm_breaches_and_compiled_kernel_match_reference():
    signals = np.zeros((12, 4), dtype=bool)
    # 4-day streak (interrupted before 5), then 5-day streak ending at day 10.
    signals[1:5, :2] = True
    signals[6:11, :2] = True
    assert stability.confirm_breaches(signals, min_breaches=2, confirm_days=5) == 10
    assert stability.confirm_breaches(signals, min_breaches=3, confirm_days=5) == -1

    pairs, form_returns, trade_returns, _terminal, start_levels, mkt = _cohort_fixture(seed=77)
    # Perturb pair 1 strongly in trading so multiple signals fire.
    trade_mod = trade_returns.copy()
    trade_mod.iloc[10:, 0] = -2.2 * mkt.reindex(trade_mod.index).to_numpy()[10:] + 0.02

    pf = normalized_prices(form_returns)
    pt = (1.0 + trade_mod.fillna(0.0)).cumprod() * start_levels.reindex(trade_mod.columns)

    for window in (40, 60):
        for min_b in (1, 2):
            for conf_c in (3, 5):
                kernel_days = stability.compute_confirmation_days(
                    pairs,
                    form_returns,
                    trade_mod,
                    start_levels=start_levels,
                    market_returns=mkt,
                    params={"window": window, "min_breaches": min_b, "confirm_days": conf_c},
                )
                ref_days = []
                mf = mkt.reindex(form_returns.index).to_numpy()
                mt = mkt.reindex(trade_mod.index).to_numpy()
                for row in pairs.itertuples():
                    p1, p2 = int(row.permno_1), int(row.permno_2)
                    sf = (pf[p1] - pf[p2]).to_numpy()
                    st = (pt[p1] - pt[p2]).to_numpy()
                    mat = np.column_stack([
                        stability.correlation_break_signal(
                            form_returns[p1], form_returns[p2],
                            trade_mod[p1], trade_mod[p2], window=window,
                        ),
                        stability.spread_volatility_signal(sf, st, window=window),
                        stability.mean_reversion_lost_signal(sf, st, window=window),
                        stability.beta_drift_signal(
                            form_returns[p1], form_returns[p2], mf,
                            trade_mod[p1], trade_mod[p2], mt, window=window,
                        ),
                    ])
                    ref_days.append(
                        stability.confirm_breaches(mat, min_breaches=min_b, confirm_days=conf_c)
                    )
                np.testing.assert_array_equal(kernel_days, np.asarray(ref_days, dtype=np.int64))


def test_changing_e4_monitor_config_invalidates_runner_manifest(monkeypatch):
    """runner.SIMULATE_CONFIG stamps extension.e4_stability.monitor into the manifest."""
    cfg = runner.settings()
    spec = runner.SelectionSpec("w60_k2_c5", "project.extension.stability:distance_selection_factory")
    state = {"monitor": {"window": 60, "min_breaches": 2, "confirm_days": 5, "corr_mult": 0.5}}
    monkeypatch.setattr(
        runner, "ext_config", lambda block=None: state if block == "e4" else {}
    )
    m1 = runner.selection_manifest(
        spec, cfg=cfg, end_month=(2026, 3), waits=(0, 1), simulate_spec=stability.SIMULATE_HOOK
    )
    state["monitor"] = {"window": 60, "min_breaches": 2, "confirm_days": 5, "corr_mult": 0.3}
    m2 = runner.selection_manifest(
        spec, cfg=cfg, end_month=(2026, 3), waits=(0, 1), simulate_spec=stability.SIMULATE_HOOK
    )
    assert manifest.differences(m1, m2) == ["simulate"]


def test_score_grid_selects_on_train_not_validate():
    """Grid selection uses train top-20 committed mean only, never peeking at validate."""
    grid = [
        {
            "config_name": "w40_k1_c3", "window": 40, "min_breaches": 1, "confirm_days": 3,
            "corr_mult": 0.5, "vol_mult": 2.0, "beta_drift": 0.5,
        },
        {
            "config_name": "w60_k2_c5", "window": 60, "min_breaches": 2, "confirm_days": 5,
            "corr_mult": 0.5, "vol_mult": 2.0, "beta_drift": 0.5,
        },
    ]
    train_months = pd.date_range("1994-01-31", periods=12, freq="ME")
    val_months = pd.date_range("1996-01-31", periods=12, freq="ME")
    rows = []
    for name, tr_val, va_val in (("w40_k1_c3", 0.002, 0.050), ("w60_k2_c5", 0.008, -0.001)):
        for capital in ("committed", "employed"):
            for ts in train_months:
                rows.append({
                    "method": name, "wait": 1, "portfolio": "top20",
                    "capital": capital, "month_end": ts, "monthly_return": tr_val,
                })
            for ts in val_months:
                rows.append({
                    "method": name, "wait": 1, "portfolio": "top20",
                    "capital": capital, "month_end": ts, "monthly_return": va_val,
                })
    monthly = pd.DataFrame(rows)
    splits = {"train": ["1963-07", "1995-12"], "validate": ["1996-01", "2002-12"]}
    table, chosen = stability.score_grid(monthly, grid, splits, nw_lags=2)
    assert chosen["config"] == "w60_k2_c5"
    assert bool(table.loc[table["config_name"] == "w60_k2_c5", "chosen"].iloc[0])


def test_score_grid_with_baseline_records_monitor_off_and_marks_active_diagnostic():
    """When monitor_off beats every active config on train, monitor_off wins chosen=True."""
    grid = [
        {
            "config_name": "w40_k1_c3", "window": 40, "min_breaches": 1, "confirm_days": 3,
            "corr_mult": 0.5, "vol_mult": 2.0, "beta_drift": 0.5,
        },
        {
            "config_name": "w60_k2_c5", "window": 60, "min_breaches": 2, "confirm_days": 5,
            "corr_mult": 0.5, "vol_mult": 2.0, "beta_drift": 0.5,
        },
    ]
    train_months = pd.date_range("1994-01-31", periods=12, freq="ME")
    val_months = pd.date_range("1996-01-31", periods=12, freq="ME")
    rows = []
    for name, tr_val, va_val in (("w40_k1_c3", 0.002, 0.001), ("w60_k2_c5", 0.006, 0.0018)):
        for capital in ("committed", "employed"):
            for ts in train_months:
                rows.append({
                    "method": name, "wait": 1, "portfolio": "top20",
                    "capital": capital, "month_end": ts, "monthly_return": tr_val,
                })
            for ts in val_months:
                rows.append({
                    "method": name, "wait": 1, "portfolio": "top20",
                    "capital": capital, "month_end": ts, "monthly_return": va_val,
                })
    base_rows = []
    for capital in ("committed", "employed"):
        for ts in train_months:
            base_rows.append({
                "method": "distance", "wait": 1, "portfolio": "top20",
                "capital": capital, "month_end": ts, "monthly_return": 0.0064,
            })
        for ts in val_months:
            base_rows.append({
                "method": "distance", "wait": 1, "portfolio": "top20",
                "capital": capital, "month_end": ts, "monthly_return": 0.0021,
            })
    splits = {"train": ["1963-07", "1995-12"], "validate": ["1996-01", "2002-12"]}
    table, chosen = stability.score_grid(
        pd.DataFrame(rows),
        grid,
        splits,
        baseline_monthly=pd.DataFrame(base_rows),
        nw_lags=2,
    )
    assert table.iloc[0]["config_name"] == "monitor_off"
    assert bool(table.loc[table["config_name"] == "monitor_off", "chosen"].iloc[0])
    assert not bool(table.loc[table["config_name"] == "w60_k2_c5", "chosen"].iloc[0])
    assert bool(table.loc[table["config_name"] == "w60_k2_c5", "evaluated_on_test"].iloc[0])
    assert table.loc[table["config_name"] == "w60_k2_c5", "role"].iloc[0] == "diagnostic_best_active"
    assert chosen["train_winner"] == "monitor_off"
    assert not chosen["beats_monitor_off_on_train"]
    assert chosen["status"] == "diagnostic_best_active"
    assert chosen["config"] == "w60_k2_c5"


def test_shared_breach_counts_kernel_matches_monitor_kernel():
    """Sharing per-window breach counts across (K, C) matches per-config confirmation days."""
    pairs, form_returns, trade_returns, _terminal, start_levels, mkt = _cohort_fixture(seed=91)
    trade_mod = trade_returns.copy()
    trade_mod.iloc[8:, 0] = -2.0 * mkt.reindex(trade_mod.index).to_numpy()[8:] + 0.015

    permnos = np.unique(np.concatenate([pairs["permno_1"].to_numpy(), pairs["permno_2"].to_numpy()]))
    f_df = form_returns.reindex(columns=permnos).astype(float)
    t_df = trade_mod.reindex(columns=permnos).astype(float)
    p_form = normalized_prices(f_df).to_numpy(dtype=np.float64)
    levels = pd.Series(start_levels, dtype=float).reindex(permnos).to_numpy(dtype=np.float64)
    p_trade = np.cumprod(1.0 + np.nan_to_num(t_df.to_numpy(dtype=np.float64), nan=0.0), axis=0) * levels
    R_full = np.ascontiguousarray(np.vstack([f_df.to_numpy(), t_df.to_numpy()]), dtype=np.float64)
    P_full = np.ascontiguousarray(np.vstack([p_form, p_trade]), dtype=np.float64)
    mkt_full = np.ascontiguousarray(
        np.concatenate([
            mkt.reindex(pd.DatetimeIndex(f_df.index)).to_numpy(dtype=np.float64),
            mkt.reindex(pd.DatetimeIndex(t_df.index)).to_numpy(dtype=np.float64),
        ]),
        dtype=np.float64,
    )
    col1 = np.searchsorted(permnos, pairs["permno_1"].to_numpy()).astype(np.int64)
    col2 = np.searchsorted(permnos, pairs["permno_2"].to_numpy()).astype(np.int64)

    for window in (40, 60):
        counts = stability._breach_counts_cohort_kernel(
            R_full, P_full, mkt_full, len(f_df), col1, col2, window, 0.5, 2.0, 0.5, 20, 252.0
        )
        for min_b in (1, 2):
            for conf_c in (3, 5):
                from_counts = stability._confirm_from_counts_kernel(counts, min_b, conf_c)
                direct = stability.compute_confirmation_days(
                    pairs, form_returns, trade_mod, start_levels=start_levels,
                    market_returns=mkt,
                    params={"window": window, "min_breaches": min_b, "confirm_days": conf_c},
                )
                np.testing.assert_array_equal(from_counts, direct)


def _setup_synthetic_period_env(tmp_path, monkeypatch):
    """Two-cohort synthetic CRSP panel on disk where several pairs break down mid-window."""
    from project import data as project_data

    rng = np.random.default_rng(123)
    dates = pd.bdate_range("2020-01-01", "2021-06-30")
    n_days = len(dates)
    mkt_vals = rng.normal(0.0003, 0.011, size=n_days)

    groups = 24
    permnos = list(range(20001, 20001 + 2 * groups))
    issuers = pd.Series({p: p for p in permnos}, name="permco")
    ret_cols: dict[int, np.ndarray] = {}
    for g in range(groups):
        p1, p2 = permnos[2 * g], permnos[2 * g + 1]
        factor = 0.9 * mkt_vals + rng.normal(0.0, 0.004, size=n_days)
        ret_cols[p1] = factor + rng.normal(0.0, 0.002, size=n_days)
        ret_cols[p2] = factor + rng.normal(0.0, 0.002, size=n_days)

    break_idx = int(dates.searchsorted(pd.Timestamp("2021-01-11")))
    for g in range(6):
        p1, p2 = permnos[2 * g], permnos[2 * g + 1]
        tail = n_days - break_idx
        # Strong divergence + inverted market beta + volatile drift so all 4 signals can fire.
        ret_cols[p1][break_idx:] = -1.6 * mkt_vals[break_idx:] + 0.006 + rng.normal(0.0, 0.02, tail)
        ret_cols[p2][break_idx:] = 1.4 * mkt_vals[break_idx:] - 0.004 + rng.normal(0.0, 0.02, tail)

    panel = pd.DataFrame({
        "date": np.repeat(dates.to_numpy(), len(permnos)),
        "permno": np.tile(np.asarray(permnos, dtype=np.int64), n_days),
        "ret": np.stack([ret_cols[p] for p in permnos], axis=1).ravel(),
        "prc_ok": True,
        "vol_zero": False,
        "common": True,
        "vol_pos": True,
        "terminal": False,
        "cap": 100.0,
        "exch": 1,
        "siccd": 4911,
    }).sort_values(["date", "permno"]).reset_index(drop=True)

    proc_dir = tmp_path / "processed"
    proc_dir.mkdir(parents=True)
    for year, part in panel.groupby(panel["date"].dt.year):
        part.reset_index(drop=True).to_parquet(proc_dir / f"{int(year)}.parquet", index=False)

    idx_path = tmp_path / "daily_indexes.parquet"
    pd.DataFrame({"dlycaldt": dates, "vwretd": mkt_vals}).to_parquet(idx_path, index=False)
    sec_path = tmp_path / "security_header.parquet"
    pd.DataFrame({"permno": permnos, "permco": permnos}).to_parquet(sec_path, index=False)

    def fake_load_daily(start, end, columns=None, permnos=None):
        ds = pd.to_datetime(panel["date"])
        sub = panel.loc[(ds >= pd.Timestamp(start)) & (ds <= pd.Timestamp(end))]
        if permnos is not None:
            sub = sub[sub["permno"].isin(list(permnos))]
        if columns is not None:
            sub = sub[list(columns)]
        return sub.reset_index(drop=True)

    def fake_cal(start, end):
        return pd.bdate_range(pd.Timestamp(start), pd.Timestamp(end))

    def base_settings(**overrides):
        cfg = dict(
            runner.DEFAULT_SETTINGS,
            exclude_same_issuer=True,
            waits=(0, 1),
            capitals=("committed", "employed"),
        )
        cfg.update(overrides)
        return cfg

    monkeypatch.setattr(runner, "load_daily", fake_load_daily)
    monkeypatch.setattr(runner, "trading_calendar", fake_cal)
    monkeypatch.setattr(project_data, "trading_calendar", fake_cal)
    monkeypatch.setattr(stability, "trading_calendar", fake_cal)
    monkeypatch.setattr(runner, "issuer_map", lambda: issuers)
    monkeypatch.setattr(runner, "PROCESSED_DIR", proc_dir)
    monkeypatch.setattr(stability, "PROCESSED_DIR", proc_dir)
    monkeypatch.setattr(runner, "DAILY_INDEX_FILE", idx_path)
    monkeypatch.setattr(stability, "DAILY_INDEX_FILE", idx_path)
    monkeypatch.setattr(runner, "SECURITY_HEADER_FILE", sec_path)
    monkeypatch.setattr(runner, "cache_dir", lambda name: tmp_path / "cache" / name)
    monkeypatch.setattr(stability, "cache_dir", lambda name: tmp_path / "cache" / name)
    monkeypatch.setattr(runner, "settings", lambda: base_settings())
    stability._YEAR_PANEL_CACHE.clear()
    stability._read_crsp_vwretd.cache_clear()
    return base_settings, idx_path


def test_tune_grid_period_matches_per_config_run_period_and_invalidates_cache(
    tmp_path, monkeypatch
):
    """End-to-end: ``tune_grid_period`` equals 8 ``runner.run_period`` calls and invalidates."""
    base_settings, idx_path = _setup_synthetic_period_env(tmp_path, monkeypatch)

    def distance_only(_prices, context):
        return context.candidates

    base_raw = runner.run_period(
        "2021-01", "2021-02", {"distance": distance_only}, cache_name="e2", workers=1
    )
    base_agg = runner.aggregate(base_raw, end_month="2021-02")
    e2_root = tmp_path / "cache" / "runner" / "e2"

    grid = stability.config_grid({
        "grid": {"windows": [40, 60], "min_breaches": [1, 2], "confirm_days": [3, 5]}
    })
    tuned = stability.tune_grid_period(
        "2021-01", "2021-02", grid, e2_root, "distance", cache_name="e4_tune"
    )

    old_frames = []
    for pt in grid:
        name = pt["config_name"]
        sim_fn = stability.make_simulator(pt)
        raw = runner.run_period(
            "2021-01",
            "2021-02",
            {name: distance_only},
            cache_name=f"old_{name}",
            workers=1,
            simulate=sim_fn,
        )
        agg = runner.aggregate(raw, end_month="2021-02")
        old_frames.append(agg[(agg["portfolio"] == "top20") & (agg["wait"] == 1)])
    old = pd.concat(old_frames, ignore_index=True)

    merged = tuned.merge(
        old, on=["method", "wait", "portfolio", "capital", "month_end"], how="outer",
        suffixes=("_new", "_old"), indicator=True,
    )
    assert (merged["_merge"] == "both").all()
    max_diff = float((merged["monthly_return_new"] - merged["monthly_return_old"]).abs().max())
    assert max_diff <= 1e-14

    # Non-trivial: active rules actually fire and differ from unmonitored distance.
    dist_top20 = base_agg[(base_agg["portfolio"] == "top20") & (base_agg["wait"] == 1)]
    check_w40 = tuned[tuned["method"] == "w40_k1_c3"].merge(
        dist_top20, on=["wait", "portfolio", "capital", "month_end"], suffixes=("_e4", "_dist")
    )
    assert float((check_w40["monthly_return_e4"] - check_w40["monthly_return_dist"]).abs().max()) > 1e-4

    # Staleness check 1: changing runner.settings trigger_mult from 2.0 to 2.5 must rebuild.
    monkeypatch.setattr(runner, "settings", lambda: base_settings(trigger_mult=2.5))
    recomputed = stability.tune_grid_period(
        "2021-01", "2021-02", grid, e2_root, "distance", cache_name="e4_tune"
    )
    monkeypatch.setenv("GGR_FORCE_REBUILD", "1")
    forced = stability.tune_grid_period(
        "2021-01", "2021-02", grid, e2_root, "distance", cache_name="e4_tune_fresh"
    )
    monkeypatch.delenv("GGR_FORCE_REBUILD", raising=False)
    comp_re = recomputed.merge(
        forced, on=["method", "wait", "portfolio", "capital", "month_end"], suffixes=("_a", "_b")
    )
    assert float((comp_re["monthly_return_a"] - comp_re["monthly_return_b"]).abs().max()) <= 1e-15
    comp_vs_20 = recomputed.merge(
        tuned, on=["method", "wait", "portfolio", "capital", "month_end"], suffixes=("_25", "_20")
    )
    assert float((comp_vs_20["monthly_return_25"] - comp_vs_20["monthly_return_20"]).abs().max()) > 1e-4

    # Staleness check 2: rewriting DAILY_INDEX_FILE invalidates the manifest on disk.
    idx_df = pd.read_parquet(idx_path)
    idx_df["vwretd"] = -idx_df["vwretd"]
    padded = pd.concat([idx_df, idx_df.iloc[[-1]]], ignore_index=True)
    padded.to_parquet(idx_path, index=False)
    stability._read_crsp_vwretd.cache_clear()
    after_idx = stability.tune_grid_period(
        "2021-01", "2021-02", grid, e2_root, "distance", cache_name="e4_tune"
    )
    monkeypatch.setenv("GGR_FORCE_REBUILD", "1")
    forced_idx = stability.tune_grid_period(
        "2021-01", "2021-02", grid, e2_root, "distance", cache_name="e4_tune_idx_fresh"
    )
    monkeypatch.delenv("GGR_FORCE_REBUILD", raising=False)
    comp_idx = after_idx.merge(
        forced_idx, on=["method", "wait", "portfolio", "capital", "month_end"],
        suffixes=("_a", "_b"),
    )
    assert float((comp_idx["monthly_return_a"] - comp_idx["monthly_return_b"]).abs().max()) <= 1e-15
