"""Tests for the E2 copula pairs-trading rule (``project.extension.copula``).

The tests are split in two. The synthetic tests run everywhere: they fit each
copula family to samples drawn from that family, check the AIC family choice,
check every h-function against a numerical derivative of its copula CDF, drive
the signal state machine on a hand-built mispricing path, and replay the
engine's accounting on a small synthetic cohort. The one real-data test
reproduces ``simulate_cohort``'s ``CohortResult`` from its own trade log on a
staged replication cohort, and skips with a reason when the staged inputs are
absent.
"""

from __future__ import annotations

import inspect
import os
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from scipy import special

from project.extension import copula as cop
from project.extension.copula import (
    FAMILIES,
    CopulaFit,
    EmpiricalMarginal,
    account_trades,
    copula_cdf,
    fit_copula,
    fit_pairs,
    h_functions,
    make_simulator,
    pair_copulas,
    simulate_copula,
    trade_decisions,
)
from project.models import simulate_cohort

# The Student-t CDF integral warns about unattainable roundoff at a few points
# while still returning an accurate value; the derivative check allows 1e-6.
pytestmark = pytest.mark.filterwarnings("ignore::scipy.integrate.IntegrationWarning")

#: Parameter vector used for each family's recovery and derivative tests.
PARAMS = {
    "gaussian": (0.6,),
    "student_t": (0.6, 5.0),
    "clayton": (1.5,),
    "gumbel": (2.0,),
    "frank": (5.0,),
}


# --------------------------------------------------------------------------- #
# Sampling from a fitted copula (test-only: the module never samples)
# --------------------------------------------------------------------------- #
def _sample_copula(family: str, params: tuple[float, ...], n: int, rng) -> tuple:
    """Draw ``n`` pairs from one family by conditional inversion."""
    v = rng.random(n)
    w = rng.random(n)
    if family == "gaussian":
        (rho,) = params
        x = rho * special.ndtri(v) + np.sqrt(1.0 - rho * rho) * rng.standard_normal(n)
        return special.ndtr(x), v
    if family == "student_t":
        rho, nu = params
        y = special.stdtrit(nu, v)
        z = special.stdtrit(nu + 1.0, w)
        x = rho * y + z * np.sqrt((1.0 - rho * rho) * (nu + y * y) / (nu + 1.0))
        return special.stdtr(nu, x), v
    if family == "clayton":
        (theta,) = params
        u = (1.0 + v ** (-theta) * (w ** (-theta / (1.0 + theta)) - 1.0)) ** (-1.0 / theta)
        return u, v
    if family == "gumbel":
        (theta,) = params
        q = -np.log(v)
        s = q ** theta
        target = np.log(1.0 / (w * v / q ** (theta - 1.0)))
        lo, hi = np.full(n, 1e-12), np.full(n, 60.0)
        for _ in range(80):  # B^{theta-1} e^B = 1 / C0, monotone in B
            mid = 0.5 * (lo + hi)
            lower = (theta - 1.0) * np.log(mid) + mid < target
            lo, hi = np.where(lower, mid, lo), np.where(lower, hi, mid)
        b = 0.5 * (lo + hi)
        y = np.maximum(b ** theta - s, 1e-300)
        return np.exp(-(y ** (1.0 / theta))), v
    if family == "frank":
        (theta,) = params
        a = w * np.expm1(-theta) / ((1.0 - w) * np.exp(-theta * v) + w)
        return -np.log1p(a) / theta, v
    raise ValueError(family)


# --------------------------------------------------------------------------- #
# Marginals
# --------------------------------------------------------------------------- #
def test_empirical_marginal_uses_rank_over_n_plus_one():
    r = np.array([-0.02, 0.01, 0.03, -0.01, 0.0])
    m = EmpiricalMarginal(r)
    u = m.cdf(r)
    expected = np.array([1.0, 4.0, 5.0, 2.0, 3.0]) / 6.0
    assert np.allclose(u, expected)
    assert m.n == 5
    # A return outside the formation range is clipped to 1/(n+1) or n/(n+1).
    assert np.isclose(m.cdf(np.array([-1.0]))[0], 1.0 / 6.0)
    assert np.isclose(m.cdf(np.array([1.0]))[0], 5.0 / 6.0)


def test_empirical_marginal_interpolates_between_knots():
    m = EmpiricalMarginal(np.array([-0.02, -0.01, 0.0, 0.01, 0.02]))
    midpoint = 0.005  # between the 3rd (u=0.5) and 4th (u=4/6) observations
    assert np.isclose(m.cdf(np.array([midpoint]))[0], (3.0 / 6.0 + 4.0 / 6.0) / 2.0)


def test_empirical_marginal_averages_tied_ranks():
    m = EmpiricalMarginal(np.array([0.0, 0.0, 0.0, 0.01, -0.01]))
    # The three zeros hold ranks 2, 3 and 4, so each maps to 3/6.
    assert np.allclose(m.cdf(np.zeros(3)), np.full(3, 3.0 / 6.0))


def test_empirical_marginal_needs_two_observations():
    with pytest.raises(ValueError, match="at least 2"):
        EmpiricalMarginal(np.array([0.01]))


# --------------------------------------------------------------------------- #
# Copula fits
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("family", FAMILIES)
def test_fit_recovers_the_parameter(family, capsys):
    rng = np.random.default_rng(20261128)
    u1, u2 = _sample_copula(family, PARAMS[family], 2000, rng)
    fit = fit_copula(u1, u2, FAMILIES)
    with capsys.disabled():
        print(f"\n{family}: true {PARAMS[family]} -> AIC pick {fit.family} "
              f"{ {k: round(v, 4) for k, v in fit.params.items()} } (n=2000)")
    assert fit.family == family
    assert fit.n == 2000
    if family == "gaussian":
        assert abs(fit.params["rho"] - PARAMS[family][0]) < 0.06
    elif family == "student_t":
        assert abs(fit.params["rho"] - PARAMS[family][0]) < 0.06
        assert abs(fit.params["nu"] - PARAMS[family][1]) < 3.0
    elif family == "clayton":
        assert abs(fit.params["theta"] - PARAMS[family][0]) < 0.30
    elif family == "gumbel":
        assert abs(fit.params["theta"] - PARAMS[family][0]) < 0.25
    else:
        assert abs(fit.params["theta"] - PARAMS[family][0]) < 1.0
    assert len(fit.params) == (2 if family == "student_t" else 1)
    assert np.isclose(fit.aic, -2.0 * fit.loglik + 2.0 * len(fit.params))


def test_aic_picks_the_true_family(capsys):
    hits = 0
    seeds = 20
    for family in FAMILIES:
        for seed in range(seeds):
            rng = np.random.default_rng(1000 + seed)
            u1, u2 = _sample_copula(family, PARAMS[family], 2000, rng)
            hits += fit_copula(u1, u2, FAMILIES).family == family
    rate = hits / (seeds * len(FAMILIES))
    with capsys.disabled():
        print(f"\nAIC family hit rate: {hits}/{seeds * len(FAMILIES)} = {rate:.2f}")
    assert rate >= 0.9


def test_fit_uses_the_start_value_when_optimisation_fails(monkeypatch):
    u = np.linspace(0.05, 0.95, 50)
    start, _bounds = cop._start_and_bounds("gaussian", 0.5)

    def fail(*args, **kwargs):
        raise ValueError("forced failure")

    monkeypatch.setattr(cop.optimize, "minimize_scalar", fail)
    fit = cop._fit_family("gaussian", u, u, 0.5)
    assert fit is not None
    assert np.isclose(fit.params["rho"], start[0])


@pytest.mark.parametrize("family", FAMILIES)
def test_h_function_matches_the_numerical_derivative_of_the_cdf(family, capsys):
    """h(u|v) = dC(u,v)/dv, checked with a 5-point central difference."""
    params = PARAMS[family]
    step = 1e-3

    def derivative(u: float, v: float) -> float:
        values = [copula_cdf(family, u, v + k * step, params) for k in (2, 1, -1, -2)]
        return (-values[0] + 8.0 * values[1] - 8.0 * values[2] + values[3]) / (12.0 * step)

    worst = 0.0
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for u in (0.15, 0.4, 0.7, 0.9):
            for v in (0.2, 0.55, 0.85):
                h1, h2 = h_functions(CopulaFit(family, dict(zip(cop.PARAM_NAMES[family], params)),
                                               0.0, 10), np.array([u]), np.array([v]))
                worst = max(worst, abs(float(h1[0]) - derivative(u, v)))
                worst = max(worst, abs(float(h2[0]) - derivative(v, u)))
    with capsys.disabled():
        print(f"\n{family}: max |h - dC/dv| over 12 points = {worst:.2e}")
    assert worst < 1e-6, f"{family}: h vs dC/dv differs by {worst:.2e}"


@pytest.mark.parametrize("family", FAMILIES)
def test_copula_cdf_is_a_cdf(family):
    params = PARAMS[family]
    for u in (0.1, 0.35, 0.8):
        assert np.isclose(copula_cdf(family, u, 1.0 - 1e-12, params), u, atol=1e-9)
        assert np.isclose(copula_cdf(family, 1.0 - 1e-12, u, params), u, atol=1e-9)
        assert copula_cdf(family, 1e-12, u, params) == pytest.approx(0.0, abs=1e-9)


# --------------------------------------------------------------------------- #
# Signal logic
# --------------------------------------------------------------------------- #
def _path(m1, m2, alive=None, terminal=None):
    m1 = np.asarray(m1, dtype=float)
    n = m1.size
    alive = np.ones(n, dtype=bool) if alive is None else np.asarray(alive, dtype=bool)
    terminal = np.zeros(n, dtype=bool) if terminal is None else np.asarray(terminal, dtype=bool)
    return m1, np.asarray(m2, dtype=float), alive, terminal


def test_signal_opens_closes_and_reopens():
    m1, m2, alive, terminal = _path(
        [0.3, 0.3, 0.1, -0.4, -0.4, -0.5, 0.3, 0.3, 0.0, 0.0],
        [-0.3, -0.3, -0.1, 0.4, 0.4, 0.5, -0.3, -0.3, 0.0, 0.0],
    )
    decisions = trade_decisions(m1, m2, alive, terminal, wait=0, open_threshold=0.5)
    assert list(decisions["open_day"]) == [1, 5]
    assert list(decisions["close_day"]) == [4, 7]
    assert list(decisions["side"]) == [1, -1]
    assert list(decisions["reason"]) == ["converged", "converged"]


def test_signal_waits_a_day_and_drops_a_crossed_signal():
    # Day 1 signals; day 2 keeps the sign, so the wait-1 trade opens at day 2.
    m1, m2, alive, terminal = _path(
        [0.3, 0.3, 0.1, -0.4, -0.4, 0.0, 0.0], [-0.3, -0.3, -0.1, 0.4, 0.4, 0.0, 0.0])
    decisions = trade_decisions(m1, m2, alive, terminal, wait=1, open_threshold=0.5)
    assert list(decisions["open_day"]) == [2]
    assert list(decisions["close_day"]) == [5]  # convergence at 4, executed at 5
    # The mispricing sign flips on the intervening day, so the signal is dropped.
    # (At the shipped 0.5 threshold one day can only bring the index back to
    # parity, so a lower threshold is used to exercise the drop.)
    m1, m2, alive, terminal = _path(
        [0.25, -0.25, 0.0, 0.0, 0.0], [-0.25, 0.25, 0.0, 0.0, 0.0])
    assert trade_decisions(m1, m2, alive, terminal, wait=1, open_threshold=0.2).empty


def test_signal_delisting_and_end_close_the_same_day():
    m1, m2, alive, terminal = _path(
        [0.3, 0.3, 0.0, 0.0, 0.0], [-0.3, -0.3, 0.0, 0.0, 0.0],
        alive=[True, True, True, True, False], terminal=[False, False, False, True, False])
    decisions = trade_decisions(m1, m2, alive, terminal, wait=1, open_threshold=0.5)
    assert list(decisions["open_day"]) == [2]
    assert list(decisions["close_day"]) == [3]
    assert list(decisions["reason"]) == ["delisted"]
    # A pair whose data simply stops is closed with "end" on its last row.
    m1, m2, alive, terminal = _path(
        [0.3, 0.3, 0.0, 0.0], [-0.3, -0.3, 0.0, 0.0],
        alive=[True, True, True, False])
    decisions = trade_decisions(m1, m2, alive, terminal, wait=0, open_threshold=0.5)
    assert list(decisions["close_day"]) == [2]
    assert list(decisions["reason"]) == ["end"]
    # A pair still open on the last day is closed by the end of the period.
    m1, m2, alive, terminal = _path([0.3, 0.3, 0.0], [-0.3, -0.3, 0.0])
    decisions = trade_decisions(m1, m2, alive, terminal, wait=0, open_threshold=0.5)
    assert list(decisions["close_day"]) == [2]
    assert list(decisions["reason"]) == ["end"]


def test_signal_does_not_reopen_after_a_forced_close():
    m1, m2, alive, terminal = _path(
        [0.3, 0.3, 0.0, -0.5, -0.5], [-0.3, -0.3, 0.0, 0.5, 0.5],
        terminal=[False, False, True, False, False])
    decisions = trade_decisions(m1, m2, alive, terminal, wait=0, open_threshold=0.5)
    assert list(decisions["reason"]) == ["delisted"]
    assert len(decisions) == 1


def test_signal_validation():
    m1, m2, alive, terminal = _path([0.0, 0.0], [0.0, 0.0])
    with pytest.raises(ValueError, match="wait must be 0 or 1"):
        trade_decisions(m1, m2, alive, terminal, wait=2)
    with pytest.raises(ValueError, match="same length"):
        trade_decisions(m1, m2[:1], alive, terminal, wait=0)


# --------------------------------------------------------------------------- #
# Accounting
# --------------------------------------------------------------------------- #
def _synthetic_cohort(n_days=60, n_permnos=6, seed=7):
    """A small cohort: three pairs, a random walk, and one delisting."""
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2000-01-03", periods=n_days)
    permnos = np.arange(10001, 10001 + n_permnos)
    returns = pd.DataFrame(rng.normal(0.0005, 0.03, (n_days, n_permnos)),
                           index=dates, columns=permnos)
    # A common factor makes some pairs diverge and reconverge.
    returns = returns.add(0.02 * rng.normal(0.0, 1.0, n_days), axis=0)
    terminal = pd.DataFrame(False, index=dates, columns=permnos)
    terminal.iloc[n_days - 8, 1] = True  # the second leg of pair 1 delists
    pairs = pd.DataFrame({
        "rank": [1, 2, 3],
        "permno_1": permnos[[0, 2, 4]],
        "permno_2": permnos[[1, 3, 5]],
        "distance": [0.10, 0.20, 0.30],
        "sigma": [0.02, 0.03, 0.04],
    })
    return pairs, returns, terminal


@pytest.mark.parametrize("wait", [0, 1])
def test_accounting_reproduces_the_engine(wait):
    pairs, returns, terminal = _synthetic_cohort()
    engine = simulate_cohort(pairs, returns, terminal, wait=wait)
    mine = account_trades(pairs, returns, engine.trades)
    assert len(engine.trades) > 0
    assert engine.trades.equals(mine.trades)
    assert engine.opened.equals(mine.opened)
    for frame in ("pair_returns", "pair_payoffs", "long_payoffs", "long_values",
                  "short_payoffs", "short_values", "short_position_values"):
        np.testing.assert_allclose(getattr(mine, frame).to_numpy(),
                                   getattr(engine, frame).to_numpy(), atol=1e-12)
        pd.testing.assert_index_equal(getattr(mine, frame).columns,
                                      getattr(engine, frame).columns)


def test_accounting_without_trades_is_the_engine_empty_result():
    pairs, returns, _terminal = _synthetic_cohort()
    empty = pd.DataFrame(columns=["rank", "open_day", "close_day", "reason",
                                  "long_permno", "short_permno"])
    result = account_trades(pairs, returns, empty)
    assert result.trades.empty
    assert list(result.trades.columns) == ["rank", "open_date", "close_date", "reason",
                                           "long_permno", "short_permno", "payoff",
                                           "open_day", "close_day"]
    assert result.pair_returns.shape == (len(returns), len(pairs))
    assert not result.opened.any()


def test_accounting_rejects_overlapping_trades():
    pairs, returns, _terminal = _synthetic_cohort()
    decisions = pd.DataFrame({
        "rank": [1, 1], "open_day": [0, 2], "close_day": [10, 12],
        "reason": ["converged", "converged"], "long_permno": [10001, 10001],
        "short_permno": [10002, 10002],
    })
    with pytest.raises(ValueError, match="overlapping trades"):
        account_trades(pairs, returns, decisions)


def test_evaluation_accepts_the_copula_result():
    from project.evaluation import portfolio_legs, portfolio_monthly

    pairs, returns, terminal = _synthetic_cohort()
    engine = simulate_cohort(pairs, returns, terminal, wait=0)
    result = account_trades(pairs, returns, engine.trades)
    for capital in ("committed", "employed"):
        monthly = portfolio_monthly(result, None, capital)
        assert len(monthly) > 0
        assert np.isfinite(monthly.to_numpy()).all()
        np.testing.assert_allclose(monthly.to_numpy(),
                                   portfolio_monthly(engine, None, capital).to_numpy(),
                                   atol=1e-12)
    # Before the first trade a leg's average is NaN (the engine's own
    # convention); the point is that the copula result is accepted unchanged.
    long_leg, short_leg = portfolio_legs(result, None)
    engine_long, engine_short = portfolio_legs(engine, None)
    assert len(long_leg) == len(result.pair_returns)
    np.testing.assert_allclose(long_leg.to_numpy(), engine_long.to_numpy(), equal_nan=True)
    np.testing.assert_allclose(short_leg.to_numpy(), engine_short.to_numpy(), equal_nan=True)


# --------------------------------------------------------------------------- #
# The copula simulator
# --------------------------------------------------------------------------- #
def _synthetic_copula_cohort(n_days=120, n_permnos=6, seed=11):
    pairs, returns, terminal = _synthetic_cohort(n_days=n_days, n_permnos=n_permnos, seed=seed)
    formation = returns.iloc[: n_days // 2]
    trading = returns.iloc[n_days // 2:]
    terminal = terminal.iloc[n_days // 2:]
    return pairs, formation, trading, terminal


def test_simulate_copula_produces_a_full_result():
    pairs, formation, trading, terminal = _synthetic_copula_cohort()
    result = simulate_copula(pairs, formation, trading, terminal, wait=0)
    assert result.pair_returns.shape == (len(trading), len(pairs))
    assert result.trades.columns.tolist() == ["rank", "open_date", "close_date", "reason",
                                              "long_permno", "short_permno", "payoff",
                                              "open_day", "close_day"]
    assert result.trades["reason"].isin(["converged", "end", "delisted"]).all()
    for frame in ("pair_payoffs", "long_payoffs", "long_values", "short_payoffs",
                  "short_values", "short_position_values"):
        values = getattr(result, frame).to_numpy()
        assert np.isfinite(values).all()
    # The legs of a trade are the pair's own permnos, in one order or the other.
    legs = {tuple(sorted(p)) for p in zip(pairs["permno_1"], pairs["permno_2"])}
    for row in result.trades.itertuples():
        assert tuple(sorted((row.long_permno, row.short_permno))) in legs


def test_simulate_copula_is_deterministic_and_wait_changes_timing():
    pairs, formation, trading, terminal = _synthetic_copula_cohort()
    first = simulate_copula(pairs, formation, trading, terminal, wait=0)
    again = simulate_copula(pairs, formation, trading, terminal, wait=0)
    assert first.trades.equals(again.trades)
    delayed = simulate_copula(pairs, formation, trading, terminal, wait=1)
    assert len(delayed.trades) <= len(first.trades) + 3


def test_make_simulator_has_the_engine_signature():
    pairs, formation, trading, terminal = _synthetic_copula_cohort()
    simulate = make_simulator(formation)
    names = list(inspect.signature(simulate).parameters)
    assert names[:5] == ["pairs", "trade_returns", "terminal", "wait", "start_levels"]
    result = simulate(pairs, trading, terminal, wait=0, start_levels=None,
                      long_delisting_loss=True)  # engine-only option: accepted, ignored
    direct = simulate_copula(pairs, formation, trading, terminal, wait=0)
    assert result.trades.equals(direct.trades)
    # The second call reuses the cached fits and gives the same answer.
    assert simulate(pairs, trading, terminal, wait=0).trades.equals(direct.trades)


def test_pair_copulas_reports_one_row_per_pair():
    pairs, formation, _, _ = _synthetic_copula_cohort()
    table = pair_copulas(pairs, formation)
    assert len(table) == len(pairs)
    assert set(table["family"]) <= set(FAMILIES)
    assert (table["n_params"] == table["family"].map({"student_t": 2}).fillna(1)).all()
    assert np.isclose(table["aic"], -2.0 * table["loglik"] + 2.0 * table["n_params"]).all()
    fits = fit_pairs(pairs, formation)
    assert set(fits) == set(pairs["rank"])


def test_simulate_copula_needs_a_known_pair_leg():
    pairs, formation, trading, terminal = _synthetic_copula_cohort()
    with pytest.raises(ValueError, match="missing from formation_returns"):
        simulate_copula(pairs, formation.drop(columns=[pairs["permno_1"].iloc[0]]),
                        trading, terminal, wait=0)


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #
def test_settings_come_from_the_config():
    from project.extension import ext_config

    block = ext_config("e2")["copula"]
    assert block["marginals"] == "empirical"
    assert block["open_threshold"] == 0.5
    assert block["close_threshold"] == 0.0
    assert list(block["families"]) == list(FAMILIES)


def test_unsupported_marginal_is_rejected(monkeypatch):
    monkeypatch.setattr(cop, "_copula_settings", lambda: {"marginals": "parametric"})
    pairs, formation, trading, terminal = _synthetic_copula_cohort()
    with pytest.raises(ValueError, match="only 'empirical'"):
        simulate_copula(pairs, formation, trading, terminal, wait=0)


def test_unknown_family_is_rejected():
    with pytest.raises(ValueError, match="unknown copula families"):
        cop._families(["gaussian", "joe"])


# --------------------------------------------------------------------------- #
# Real data: the engine's accounting on a staged cohort
# --------------------------------------------------------------------------- #
def _staged_inputs(month: str):
    """The staged cohort's pairs, formation returns and trading returns, or skip."""
    repl = os.environ.get("REPL")
    if not repl:
        pytest.skip("REPL is not set: the staged replication cache is unavailable")
    cohort = Path(repl) / "vol_common" / "cohorts" / month
    if not (cohort / "pairs.parquet").exists():
        pytest.skip(f"staged cohort {month} is unavailable")
    from project.data import PROCESSED_DIR, load_daily, trading_calendar
    from project.features import normalized_prices

    if not (PROCESSED_DIR / f"{month[:4]}.parquet").exists():
        pytest.skip("the processed CRSP panel is unavailable")
    year, mon = int(month[:4]), int(month[5:])
    form = pd.Timestamp(year, mon, 1) - pd.DateOffset(months=12)
    trade = pd.Timestamp(year, mon, 1)
    pairs = pd.read_parquet(cohort / "pairs.parquet")
    legs = sorted(set(pairs["permno_1"]) | set(pairs["permno_2"]))
    form_cal = trading_calendar(form, pd.Timestamp(year, mon, 1) - pd.Timedelta(days=1))
    panel = load_daily(form_cal[0], form_cal[-1], ["permno", "date", "ret"], permnos=legs)
    formation = panel.pivot(index="date", columns="permno", values="ret").reindex(
        index=form_cal, columns=legs)
    levels = normalized_prices(formation).iloc[-1]
    trade_end = (trade + pd.DateOffset(months=6)) - pd.Timedelta(days=1)
    cal = trading_calendar(trade, trade_end)
    panel = load_daily(cal[0], cal[-1], ["permno", "date", "ret", "terminal"], permnos=legs)
    returns = panel.pivot(index="date", columns="permno", values="ret").reindex(
        index=cal, columns=legs)
    terminal = panel.pivot(index="date", columns="permno", values="terminal").reindex(
        index=cal, columns=legs).eq(True)
    return pairs, formation, returns, terminal, levels


@pytest.mark.parametrize("wait", [0, 1])
def test_accounting_equals_the_engine_on_a_staged_cohort(wait):
    """The engine's own trade log, replayed by ``account_trades``, is identical."""
    pairs, _formation, returns, terminal, levels = _staged_inputs("1963-07")
    engine = simulate_cohort(pairs, returns, terminal, wait=wait, start_levels=levels)
    mine = account_trades(pairs, returns, engine.trades)
    assert engine.trades.equals(mine.trades)
    assert engine.opened.equals(mine.opened)
    for frame in ("pair_returns", "pair_payoffs", "long_payoffs", "long_values",
                  "short_payoffs", "short_values", "short_position_values"):
        np.testing.assert_allclose(getattr(mine, frame).to_numpy(),
                                   getattr(engine, frame).to_numpy(), atol=1e-12)

# --------------------------------------------------------------------------- #
# The shared runner hook
# --------------------------------------------------------------------------- #
HOOK_COHORT = (2021, 1)
HOOK_END = (2021, 6)
HOOK_DATES = pd.bdate_range("2020-01-01", "2021-06-30")
HOOK_PERNOS = list(range(20001, 20001 + 24))


def _hook_panel() -> pd.DataFrame:
    """A small CRSP-like panel: 12 twin groups, one diverging during the trade window."""
    rng = np.random.default_rng(11)
    returns: dict[int, np.ndarray] = {}
    for group in range(len(HOOK_PERNOS) // 2):
        left, right = HOOK_PERNOS[2 * group], HOOK_PERNOS[2 * group + 1]
        common = rng.normal(0.0004, 0.008, len(HOOK_DATES))
        returns[left] = common + rng.normal(0.0, 0.004, len(HOOK_DATES))
        returns[right] = common + rng.normal(0.0, 0.004, len(HOOK_DATES))
    start = int(HOOK_DATES.get_loc(pd.Timestamp("2021-02-01")))
    returns[HOOK_PERNOS[0]][start:start + 10] += 0.012
    returns[HOOK_PERNOS[1]][start:start + 10] -= 0.012
    return pd.DataFrame({
        "date": np.repeat(HOOK_DATES.to_numpy(), len(HOOK_PERNOS)),
        "permno": np.tile(np.asarray(HOOK_PERNOS), len(HOOK_DATES)),
        "ret": np.stack([returns[p] for p in HOOK_PERNOS], axis=1).ravel(),
        "prc_ok": True,
        "vol_zero": False,
        "common": True,
        "vol_pos": True,
        "terminal": False,
        "cap": 100.0,
        "exch": 1,
        "siccd": 4911,
    }).sort_values(["date", "permno"]).reset_index(drop=True)


HOOK_PANEL = _hook_panel()


def _hook_load_daily(start, end, columns=None, permnos=None) -> pd.DataFrame:
    dates = pd.to_datetime(HOOK_PANEL["date"])
    frame = HOOK_PANEL.loc[(dates >= pd.Timestamp(start)) & (dates <= pd.Timestamp(end))]
    if permnos is not None:
        frame = frame[frame["permno"].isin(list(permnos))]
    if columns is not None:
        frame = frame[list(columns)]
    return frame.reset_index(drop=True)


def _hook_calendar(start, end) -> pd.DatetimeIndex:
    return pd.bdate_range(pd.Timestamp(start), pd.Timestamp(end))


@pytest.fixture
def runner_panel(monkeypatch):
    """Point the runner and the hook at the synthetic panel."""
    from project import data as project_data
    from project.extension import runner

    monkeypatch.setattr(runner, "load_daily", _hook_load_daily)
    monkeypatch.setattr(runner, "trading_calendar", _hook_calendar)
    monkeypatch.setattr(project_data, "trading_calendar", _hook_calendar)
    monkeypatch.setattr(cop, "load_daily", _hook_load_daily)
    monkeypatch.setattr(cop, "trading_calendar", _hook_calendar)
    monkeypatch.setattr(runner, "issuer_map", lambda: pd.Series(
        {p: p for p in HOOK_PERNOS}, name="permco"))
    monkeypatch.setattr(runner, "settings", lambda: dict(
        runner.DEFAULT_SETTINGS, exclude_same_issuer=True, waits=(0, 1),
        capitals=("committed", "employed")))
    cop._clear_hook_cache()
    yield HOOK_PANEL
    cop._clear_hook_cache()


def _hook_hand_built():
    """The same cohort built with the replication's helpers (the runner's own numbers)."""
    from project.features import normalized_prices, select_pairs

    formation = HOOK_PANEL.loc[(HOOK_PANEL["date"] >= pd.Timestamp("2020-01-01"))
                               & (HOOK_PANEL["date"] <= pd.Timestamp("2020-12-31"))]
    formation_returns = formation.pivot(index="date", columns="permno", values="ret")
    prices = normalized_prices(formation_returns)
    pairs = select_pairs(prices, None, "rms")
    trading = HOOK_PANEL.loc[(HOOK_PANEL["date"] >= pd.Timestamp("2021-01-01"))
                             & (HOOK_PANEL["date"] <= pd.Timestamp("2021-06-30"))]
    legs = sorted({int(p) for p in pd.concat([pairs["permno_1"], pairs["permno_2"]])})
    rets = trading.pivot(index="date", columns="permno", values="ret").reindex(
        index=_hook_calendar("2021-01-01", "2021-06-30"), columns=legs)
    terminal = trading.pivot(index="date", columns="permno", values="terminal").reindex(
        index=_hook_calendar("2021-01-01", "2021-06-30"), columns=legs).eq(True)
    return pairs, formation_returns[legs], rets, terminal


def test_the_hook_runs_a_cohort_through_the_runner(runner_panel):
    """``run_cohort(..., simulate=simulate_hook)`` reports the library's own numbers."""
    from project.evaluation import PORTFOLIOS, portfolio_monthly
    from project.extension import runner

    def twins(prices, context):
        return context.candidates

    out = runner.run_cohort(*HOOK_COHORT, {"distance": twins}, end=HOOK_END,
                            simulate=cop.simulate_hook)["distance"]
    pairs, formation, rets, terminal = _hook_hand_built()
    pd.testing.assert_frame_equal(out.pairs.reset_index(drop=True),
                                  pairs.reset_index(drop=True))
    assert len(out.pairs) > 1
    opened = 0
    for wait in (0, 1):
        want = simulate_copula(pairs, formation, rets, terminal, wait=wait)
        pd.testing.assert_frame_equal(out.trades[wait], want.trades)
        opened += len(want.trades)
        for portfolio, ranks in PORTFOLIOS.items():
            if ranks is not None and len(pairs) < max(ranks):
                continue
            for capital in ("committed", "employed"):
                monthly = portfolio_monthly(want, ranks, capital, "position")
                got = out.monthly[(out.monthly["wait"] == wait)
                                  & (out.monthly["portfolio"] == portfolio)
                                  & (out.monthly["capital"] == capital)]
                assert list(got["month_end"]) == list(monthly.index)
                np.testing.assert_allclose(got["monthly_return"].to_numpy(),
                                           monthly.to_numpy(), rtol=0, atol=1e-15)
    assert opened > 0, "the synthetic divergence must produce copula trades"
    assert out.summary["trading"]["n_opened"] > 0


def test_the_hook_loads_the_runners_formation_window(runner_panel):
    """The window and calendar the hook derives are the runner's own."""
    from project.extension.runner import month_end, month_start, shift_month

    first = _hook_calendar("2021-01-01", "2021-06-30")[0]
    start, end = cop._formation_window(first)
    assert start.date() == month_start(shift_month(HOOK_COHORT, -12))
    assert end.date() == month_end(shift_month(HOOK_COHORT, -1))
    frame = cop._load_formation((start, end), [HOOK_PERNOS[0], HOOK_PERNOS[1]])
    assert frame.index.equals(_hook_calendar("2020-01-01", "2020-12-31"))
    assert list(frame.columns) == [HOOK_PERNOS[0], HOOK_PERNOS[1]]
    assert frame.notna().all().all()


def test_the_hook_fits_a_cohort_once_across_the_waits(runner_panel, monkeypatch):
    """The wait-0 and wait-1 calls share one formation load and one fitting pass."""
    from project.extension import runner

    loads, fits = [], []
    real_load, real_fit = cop._load_formation, cop.fit_pairs
    monkeypatch.setattr(cop, "_load_formation",
                        lambda *a, **k: (loads.append(1), real_load(*a, **k))[1])
    monkeypatch.setattr(cop, "fit_pairs",
                        lambda *a, **k: (fits.append(1), real_fit(*a, **k))[1])

    def twins(prices, context):
        return context.candidates

    runner.run_cohort(*HOOK_COHORT, {"distance": twins}, end=HOOK_END,
                      simulate=cop.simulate_hook)
    assert len(loads) == 1
    assert len(fits) == 1


def test_the_hook_ignores_start_levels_and_trigger_mult(runner_panel):
    """Signature parity only: the copula thresholds come from the config."""
    pairs, _formation, rets, terminal = _hook_hand_built()
    plain = cop.simulate_hook(pairs, rets, terminal, wait=0)
    noisy = cop.simulate_hook(pairs, rets, terminal, wait=0,
                              start_levels=pd.Series(1e6, index=rets.columns),
                              trigger_mult=7.5)
    pd.testing.assert_frame_equal(plain.trades, noisy.trades)
    pd.testing.assert_frame_equal(plain.pair_returns, noisy.pair_returns)


def test_the_hook_has_the_runners_signature():
    params = list(inspect.signature(cop.simulate_hook).parameters.values())
    assert [p.name for p in params] == [
        "pairs", "trade_returns", "terminal", "wait", "start_levels", "trigger_mult"]
    assert [p.kind for p in params[3:]] == [inspect.Parameter.KEYWORD_ONLY] * 3
    assert params[3].default is inspect.Parameter.empty


def test_an_empty_selection_returns_the_empty_result(runner_panel):
    pairs, _formation, rets, terminal = _hook_hand_built()
    result = cop.simulate_hook(pairs.iloc[0:0], rets, terminal, wait=0)
    assert result.trades.empty
    assert not result.opened.any()
    assert result.pair_returns.shape == (len(rets), 0)


@pytest.mark.parametrize("wait", [0, 1])
def test_the_hook_matches_the_library_on_a_real_cohort(wait):
    """One real cohort through ``run_cohort``: the hook is ``simulate_copula``."""
    from project.extension import runner

    _pairs, formation, returns, terminal, _levels = _staged_inputs("1990-06")

    def top_twenty(prices, context):
        return context.candidates.head(20)

    out = runner.run_cohort(1990, 6, {"distance": top_twenty}, end=(2002, 12),
                            simulate=cop.simulate_hook)["distance"]
    assert len(out.pairs) == 20
    want = simulate_copula(out.pairs, formation, returns, terminal, wait=wait)
    pd.testing.assert_frame_equal(out.trades[wait], want.trades)
    for _rank, trades in out.trades[wait].groupby("rank"):
        assert trades["open_day"].is_monotonic_increasing
        assert (trades["close_day"] > trades["open_day"]).all()
    legs = sorted({int(p) for p in pd.concat([out.pairs["permno_1"], out.pairs["permno_2"]])})
    assert legs == sorted(int(p) for p in returns.columns
                          if int(p) in set(legs))
