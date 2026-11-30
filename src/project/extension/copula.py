"""Copula pairs-trading rule for E2 (Rad, Low and Faff 2016).

This module is the copula *trading rule* of the E2 extension
(``report/proposal_trading_simulation.md`` section 7): it trades the same pairs
as the distance baseline, ranked by the sum of squared deviations, but replaces
the two-sigma rule with the copula signal of Rad, Low and Faff (2016, *The
profitability of pairs trading strategies: distance, cointegration and copula
methods*, Quantitative Finance 16(10), 1541-1558). Because the pair set is
unchanged, a comparison against ``project.models.simulate_cohort`` isolates the
trading rule.

The rule
--------
1. **Marginals.** Each stock's formation-window daily returns define an
   empirical CDF, ``u = rank / (n + 1)``; a trading-day return maps through it
   by linear interpolation, clipped to ``[1/(n+1), n/(n+1)]``. Rad et al. fit
   *parametric* marginals (and so do most follow-up papers); this
   implementation uses the empirical marginal instead, because the 12-month
   formation window holds about 250 daily observations per stock -- too few to
   pin down a parametric shape -- and the empirical CDF reproduces the observed
   returns exactly. The choice is recorded in the settings
   (``extension.e2_selection.copula.marginals``) so a parametric marginal can
   be added later without touching the trading rule.
2. **Copula.** On the formation pseudo-observations of a pair, five families
   (Gaussian, Student-t, Clayton, Gumbel, Frank) are fitted by maximum
   likelihood with ``scipy``; the Kendall-tau inversion of the pair's
   formation rank correlation is the start value, and the family with the
   lowest AIC is used. The Student-t degrees of freedom are a free parameter,
   so it has two parameters and the others one.
3. **Signal.** Each trading day the closed-form conditional CDFs
   (h-functions) give ``m1 = h(u1|u2) - 0.5`` and ``m2 = h(u2|u1) - 0.5``,
   accumulated into the mispricing indices ``M1`` and ``M2``. Both start at
   zero and reset to zero when a position closes. A pair opens when
   ``M1 >= open_threshold`` and ``M2 <= -open_threshold`` (stock 1 rich: short
   1, long 2), or the mirror case; it closes when both indices have returned
   to ``close_threshold`` or past it, at the end of the period, or on
   delisting. A pair may reopen after a convergence close.
4. **Execution and accounting.** The wait-0/wait-1 conventions, the delisting
   handling and the $1-long / $1-short buy-and-hold accounting are exactly
   those of :func:`project.models.simulate_cohort`: :func:`account_trades`
   replays the engine's day loop over the open/close decisions and reproduces
   its ``CohortResult`` frames, so ``project.evaluation.portfolio_monthly`` and
   ``project.evaluation.portfolio_legs`` accept the result unchanged.

Not implemented: the engine's optional recall, long-delisting-loss and
fresh-divergence switches. They are robustness readings of the distance rule,
not part of Rad et al.'s copula rule, so ``make_simulator`` accepts (and
ignores) their keyword arguments and ``simulate_hook`` ignores the runner's
``trigger_mult``; the copula thresholds come from the config.

The entry points for the shared cohort runner are :func:`simulate_hook` and
:func:`make_simulator`.  The runner's ``simulate`` hook is called as
``simulate(pairs, trade_returns, terminal, *, wait, start_levels, trigger_mult)``
and is handed no formation data, so :func:`simulate_hook` reloads the pair
legs' formation returns itself -- the 12 months before ``trade_returns.index[0]``,
on the runner's calendar -- then fits and simulates.  It is importable by
``"project.extension.copula:simulate_hook"``, which is what a parallel worker
needs.  :func:`make_simulator` is the same thing with the formation panel passed
in, for callers that already hold it.  This module never imports the runner.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import numpy as np
import pandas as pd
from scipy import integrate, optimize, special, stats

from project.data import load_daily, trading_calendar

# ``_empty_result`` and ``_last_valid_rows`` are the engine's own helpers: the
# empty cohort and the per-stock last-valid-row convention must be the engine's
# exactly, so they are imported rather than copied.
from project.models import (
    REASONS,
    TRADE_COLUMNS,
    CohortResult,
    _empty_result,
    _last_valid_rows,
)

#: The copula families this module knows, in the order the config lists them.
FAMILIES = ("gaussian", "student_t", "clayton", "gumbel", "frank")

#: Parameter names of each family, in the order ``CopulaFit.params`` holds them.
PARAM_NAMES = {
    "gaussian": ("rho",),
    "student_t": ("rho", "nu"),
    "clayton": ("theta",),
    "gumbel": ("theta",),
    "frank": ("theta",),
}

#: Pseudo-observations are kept this far inside (0, 1) for the closed forms.
_EPS = 1e-12


def _copula_settings() -> dict:
    """The ``extension.e2_selection.copula`` block of ``configs/config.yaml``."""
    from project.extension import ext_config

    return ext_config("e2")["copula"]


def _families(families) -> tuple[str, ...]:
    """Validate and normalise a family list (``None``: the config's list)."""
    if families is None:
        families = _copula_settings().get("families", list(FAMILIES))
    families = tuple(families)
    if not families:
        raise ValueError("at least one copula family is required")
    unknown = [f for f in families if f not in FAMILIES]
    if unknown:
        raise ValueError(f"unknown copula families {unknown}; known: {list(FAMILIES)}")
    return families


# --------------------------------------------------------------------------- #
# Marginals
# --------------------------------------------------------------------------- #
def _average_ranks(values: np.ndarray) -> np.ndarray:
    """1-based average ranks (ties share the mean of their positions)."""
    _, inverse, counts = np.unique(values, return_inverse=True, return_counts=True)
    starts = 1.0 + np.concatenate(([0.0], np.cumsum(counts)[:-1]))
    return (starts + 0.5 * (counts - 1.0))[inverse]


class EmpiricalMarginal:
    """Empirical marginal CDF of one stock's formation-window daily returns.

    ``u = rank / (n + 1)`` at each observed return (average ranks for ties), and
    linear interpolation between observations; ``np.interp`` clips outside the
    observed range to ``1/(n+1)`` and ``n/(n+1)``, so every mapped value is a
    valid pseudo-observation in ``(0, 1)``.
    """

    def __init__(self, returns):
        r = np.asarray(returns, dtype=float).ravel()
        r = r[np.isfinite(r)]
        n = r.size
        if n < 2:
            raise ValueError(f"a marginal needs at least 2 formation returns, got {n}")
        self.n = int(n)
        # One sorted pass gives the tie groups, the average ranks and the knots:
        # ``inverse`` maps each observation to its group and ``first`` to its first
        # position, which is all the two ``np.unique`` calls below needed.
        values, first, inverse, counts = np.unique(
            r, return_index=True, return_inverse=True, return_counts=True)
        starts = 1.0 + np.concatenate(([0.0], np.cumsum(counts)[:-1]))
        u = (starts + 0.5 * (counts - 1.0))[inverse] / (n + 1.0)
        # One knot per distinct return; tied returns share one average-rank u,
        # so ``values`` is strictly increasing and ``knots`` matches it.
        self.values = values
        self.knots = u[first]

    def cdf(self, returns) -> np.ndarray:
        """Map returns to pseudo-observations, clipped to ``[1/(n+1), n/(n+1)]``."""
        return np.interp(np.asarray(returns, dtype=float), self.values, self.knots)


def empirical_marginals(formation_returns: pd.DataFrame, permnos=None
                        ) -> dict[int, EmpiricalMarginal]:
    """One :class:`EmpiricalMarginal` per permno column of ``formation_returns``.

    ``permnos`` restricts the fit to the permnos actually traded (the cohort's
    pair legs), which is both cheaper than mapping every column of a full
    formation panel and lets a column that is not needed be missing.
    """
    if permnos is None:
        permnos = formation_returns.columns
    permnos = [int(p) for p in permnos]
    missing = [p for p in permnos if p not in formation_returns.columns]
    if missing:
        raise ValueError(
            f"permnos {missing[:5]} are missing from formation_returns"
            + (f" (and {len(missing) - 5} more)" if len(missing) > 5 else "")
        )
    return {p: EmpiricalMarginal(formation_returns[p]) for p in permnos}


# --------------------------------------------------------------------------- #
# Copula densities, likelihoods and h-functions
# --------------------------------------------------------------------------- #
def _clip(u: np.ndarray) -> np.ndarray:
    return np.clip(np.asarray(u, dtype=float), _EPS, 1.0 - _EPS)


def _log_density(family: str, u, v, params: tuple[float, ...]) -> np.ndarray:
    """Log copula density ``log c(u, v)`` of one family at one parameter vector."""
    u, v = _clip(u), _clip(v)
    lu, lv = np.log(u), np.log(v)
    if family == "gaussian":
        (rho,) = params
        x, y = special.ndtri(u), special.ndtri(v)
        r2 = 1.0 - rho * rho
        return -0.5 * np.log(r2) - (rho * rho * (x * x + y * y) - 2.0 * rho * x * y) / (2.0 * r2)
    if family == "student_t":
        rho, nu = params
        x, y = special.stdtrit(nu, u), special.stdtrit(nu, v)
        r2 = 1.0 - rho * rho
        quad = (x * x + y * y - 2.0 * rho * x * y) / (nu * r2)
        # The bivariate t density divided by the two marginal t densities.
        return (special.gammaln(0.5 * (nu + 2.0)) + special.gammaln(0.5 * nu)
                - 2.0 * special.gammaln(0.5 * (nu + 1.0)) - 0.5 * np.log(r2)
                - 0.5 * (nu + 2.0) * np.log1p(quad)
                + 0.5 * (nu + 1.0) * (np.log1p(x * x / nu) + np.log1p(y * y / nu)))
    if family == "clayton":
        (theta,) = params
        z = np.logaddexp(-theta * lu, -theta * lv)
        log_a = z + np.log(-np.expm1(-z))  # log(u^-theta + v^-theta - 1)
        return (np.log1p(theta) - (1.0 + theta) * (lu + lv)
                - (2.0 + 1.0 / theta) * log_a)
    if family == "gumbel":
        (theta,) = params
        p, q = -lu, -lv
        a = p ** theta + q ** theta
        b = a ** (1.0 / theta)
        return (-b + (theta - 1.0) * (np.log(p) + np.log(q)) - lu - lv
                + (1.0 / theta - 2.0) * np.log(a) + np.log(b + theta - 1.0))
    if family == "frank":
        (theta,) = params
        d = np.expm1(-theta)
        a, b = np.expm1(-theta * u), np.expm1(-theta * v)
        return (np.log(abs(theta)) + np.log(abs(d)) - theta * (u + v)
                - 2.0 * np.log(abs(d + a * b)))
    raise ValueError(f"unknown copula family {family!r}")


def _density_evaluator(family: str, u: np.ndarray, v: np.ndarray):
    """A fast ``params -> log density array`` evaluator for one pair of observations.

    The per-pair work of :func:`_log_density` that does not depend on the parameters
    -- the clipped inputs, their logs, the normal scores, and for the t copula the
    ``stdtrit`` transforms (cached by ``nu``, which the optimizer revisits across a
    line search) -- is done once here.  The returned callable evaluates *the same
    expression, in the same order*, so its values are bit-identical to
    ``_log_density(family, u, v, params)``; only the repeated preparation is gone.
    """
    u, v = _clip(u), _clip(v)
    if family == "gaussian":
        x, y = special.ndtri(u), special.ndtri(v)
        norm = x * x + y * y
        def gaussian(params):
            (rho,) = params
            r2 = 1.0 - rho * rho
            return (-0.5 * np.log(r2)
                    - (rho * rho * norm - 2.0 * rho * x * y) / (2.0 * r2))
        return gaussian
    if family == "student_t":
        cache: dict[float, tuple] = {}
        def student_t(params):
            rho, nu = params
            entry = cache.get(nu)
            if entry is None:
                x, y = special.stdtrit(nu, u), special.stdtrit(nu, v)
                x2, y2 = x * x, y * y
                entry = (
                    x, y, x2 + y2,
                    np.log1p(x2 / nu) + np.log1p(y2 / nu),
                    (special.gammaln(0.5 * (nu + 2.0)) + special.gammaln(0.5 * nu)
                     - 2.0 * special.gammaln(0.5 * (nu + 1.0))),
                )
                cache[nu] = entry
            x, y, norm, logs, constant = entry
            r2 = 1.0 - rho * rho
            quad = (norm - 2.0 * rho * x * y) / (nu * r2)
            return (constant - 0.5 * np.log(r2) - 0.5 * (nu + 2.0) * np.log1p(quad)
                    + 0.5 * (nu + 1.0) * logs)
        return student_t
    lu, lv = np.log(u), np.log(v)
    if family == "clayton":
        log_sum = lu + lv
        def clayton(params):
            (theta,) = params
            z = np.logaddexp(-theta * lu, -theta * lv)
            log_a = z + np.log(-np.expm1(-z))  # log(u^-theta + v^-theta - 1)
            return (np.log1p(theta) - (1.0 + theta) * log_sum
                    - (2.0 + 1.0 / theta) * log_a)
        return clayton
    if family == "gumbel":
        p, q = -lu, -lv
        log_pq = np.log(p) + np.log(q)
        def gumbel(params):
            (theta,) = params
            a = p ** theta + q ** theta
            b = a ** (1.0 / theta)
            return (-b + (theta - 1.0) * log_pq - lu - lv
                    + (1.0 / theta - 2.0) * np.log(a) + np.log(b + theta - 1.0))
        return gumbel
    if family == "frank":
        usum = u + v
        def frank(params):
            (theta,) = params
            d = np.expm1(-theta)
            a, b = np.expm1(-theta * u), np.expm1(-theta * v)
            return (np.log(abs(theta)) + np.log(abs(d)) - theta * usum
                    - 2.0 * np.log(abs(d + a * b)))
        return frank
    raise ValueError(f"unknown copula family {family!r}")


def _h_function(family: str, u, v, params: tuple[float, ...]) -> np.ndarray:
    """``h(u|v) = dC(u,v)/dv``: the conditional CDF of ``u`` given ``v``."""
    u, v = _clip(u), _clip(v)
    lu, lv = np.log(u), np.log(v)
    if family == "gaussian":
        (rho,) = params
        return special.ndtr((special.ndtri(u) - rho * special.ndtri(v)) / np.sqrt(1.0 - rho * rho))
    if family == "student_t":
        rho, nu = params
        x, y = special.stdtrit(nu, u), special.stdtrit(nu, v)
        r2 = 1.0 - rho * rho
        scale = np.sqrt((nu + 1.0) / (r2 * (nu + y * y)))
        return special.stdtr(nu + 1.0, (x - rho * y) * scale)
    if family == "clayton":
        (theta,) = params
        z = np.logaddexp(-theta * lu, -theta * lv)
        log_a = z + np.log(-np.expm1(-z))
        return np.exp(-(theta + 1.0) * lv - ((1.0 + theta) / theta) * log_a)
    if family == "gumbel":
        (theta,) = params
        p, q = -lu, -lv
        a = p ** theta + q ** theta
        b = a ** (1.0 / theta)
        return np.exp(-b + (1.0 / theta - 1.0) * np.log(a) + (theta - 1.0) * np.log(q) - lv)
    if family == "frank":
        (theta,) = params
        d = np.expm1(-theta)
        a, b = np.expm1(-theta * u), np.expm1(-theta * v)
        return a * np.exp(-theta * v) / (d + a * b)
    raise ValueError(f"unknown copula family {family!r}")


def copula_cdf(family: str, u: float, v: float, params: tuple[float, ...]) -> float:
    """The copula CDF ``C(u, v)`` of one family at one point.

    The elliptical families are integrated in one dimension (the conditional
    CDF of the first leg given the second, times the second leg's density), the
    Archimedean families have closed forms. Scalar in, scalar out; this exists
    so the h-functions can be validated against ``dC/dv``.
    """
    u = float(np.clip(u, _EPS, 1.0 - _EPS))
    v = float(np.clip(v, _EPS, 1.0 - _EPS))
    if family == "gaussian":
        (rho,) = params
        x, y = float(special.ndtri(u)), float(special.ndtri(v))
        scale = np.sqrt(1.0 - rho * rho)
        integral = integrate.quad(
            lambda t: stats.norm.pdf(t) * special.ndtr((x - rho * t) / scale),
            -np.inf, y, epsabs=1e-13, epsrel=1e-13, limit=200,
        )[0]
        return float(integral)
    if family == "student_t":
        rho, nu = params
        x, y = float(special.stdtrit(nu, u)), float(special.stdtrit(nu, v))
        scale = np.sqrt(1.0 - rho * rho)

        def integrand(t: float) -> float:
            inner = np.sqrt((nu + 1.0) / ((nu + t * t) * scale * scale))
            return stats.t.pdf(t, nu) * special.stdtr(nu + 1.0, (x - rho * t) * inner)

        integral = integrate.quad(integrand, -np.inf, y, epsabs=1e-13, epsrel=1e-13,
                                  limit=200)[0]
        return float(integral)
    if family == "clayton":
        (theta,) = params
        z = np.logaddexp(-theta * np.log(u), -theta * np.log(v))
        log_a = z + np.log(-np.expm1(-z))  # log(u^-theta + v^-theta - 1)
        return float(np.exp(-log_a / theta))
    if family == "gumbel":
        (theta,) = params
        a = (-np.log(u)) ** theta + (-np.log(v)) ** theta
        return float(np.exp(-(a ** (1.0 / theta))))
    if family == "frank":
        (theta,) = params
        d = np.expm1(-theta)
        a, b = np.expm1(-theta * u), np.expm1(-theta * v)
        return float(-np.log1p(a * b / d) / theta)
    raise ValueError(f"unknown copula family {family!r}")



@dataclass(frozen=True)
class CopulaFit:
    """One pair's fitted copula: family, parameters, log-likelihood and AIC."""

    family: str
    params: dict[str, float]
    loglik: float
    n: int

    @property
    def aic(self) -> float:
        return -2.0 * self.loglik + 2.0 * len(self.params)


def _frank_tau(theta: float) -> float:
    """Kendall's tau of the Frank copula at ``theta`` (Debye-function form)."""
    if theta == 0.0:
        return 0.0
    integral = integrate.quad(lambda t: t / np.expm1(t), 0.0, theta, limit=200)[0]
    return 1.0 - 4.0 / theta + 4.0 * integral / (theta * theta)


def _frank_theta_from_tau(tau: float) -> float:
    """Invert the Frank tau(theta) relation on a cached grid (start value)."""
    if not np.isfinite(tau) or tau == 0.0:
        return 1e-3
    taus, thetas = _frank_grid()
    return float(np.interp(abs(tau), taus, thetas) * np.sign(tau))


@lru_cache(maxsize=1)
def _frank_grid() -> tuple[np.ndarray, np.ndarray]:
    thetas = np.geomspace(1e-3, 50.0, 120)
    taus = np.array([_frank_tau(t) for t in thetas])
    return taus, thetas


def _start_and_bounds(family: str, tau: float) -> tuple[np.ndarray, list[tuple[float, float]]]:
    """Start value from the Kendall-tau inversion, and the ML parameter bounds."""
    tau = float(tau) if np.isfinite(tau) else 0.0
    rho0 = float(np.clip(np.sin(np.pi * tau / 2.0), -0.95, 0.95))
    if family == "gaussian":
        return np.array([rho0]), [(-0.999, 0.999)]
    if family == "student_t":
        return np.array([rho0, 4.0]), [(-0.999, 0.999), (2.001, 100.0)]
    if family == "clayton":
        theta0 = 2.0 * tau / (1.0 - tau) if tau > 1e-6 else 1e-3
        return np.array([max(theta0, 1e-3)]), [(1e-4, 50.0)]
    if family == "gumbel":
        theta0 = 1.0 / (1.0 - tau) if tau > 1e-6 else 1.0001
        return np.array([max(theta0, 1.0001)]), [(1.0001, 50.0)]
    if family == "frank":
        return np.array([_frank_theta_from_tau(tau)]), [(-50.0, 50.0)]
    raise ValueError(f"unknown copula family {family!r}")


def _loglik(family: str, u, v, params) -> float:
    values = _log_density(family, u, v, tuple(params))
    if not np.all(np.isfinite(values)):
        return -np.inf
    return float(np.sum(values))


def _fit_family(family: str, u: np.ndarray, v: np.ndarray, tau: float) -> CopulaFit | None:
    """Maximum-likelihood fit of one family; ``None`` when it cannot be fitted."""
    start, bounds = _start_and_bounds(family, tau)
    density = _density_evaluator(family, u, v)

    def loglik(params) -> float:
        values = density(tuple(params))
        if not np.all(np.isfinite(values)):
            return -np.inf
        return float(np.sum(values))

    def negative(params) -> float:
        value = loglik(params)
        return 1e12 if not np.isfinite(value) else -value

    try:
        if len(start) == 1:
            lo, hi = bounds[0]
            res = optimize.minimize_scalar(
                lambda x: negative((float(x),)), bounds=(lo, hi), method="bounded",
                options={"xatol": 1e-8},
            )
            fitted = (float(res.x),)
        else:
            res = optimize.minimize(
                lambda x: negative(tuple(x)), start, method="L-BFGS-B", bounds=bounds,
                options={"maxiter": 200, "ftol": 1e-12},
            )
            fitted = tuple(float(x) for x in res.x)
    except (ValueError, FloatingPointError, OverflowError):
        fitted = tuple(start)
    best = max((fitted, tuple(start)), key=loglik)
    value = loglik(best)
    if not np.isfinite(value):
        return None
    return CopulaFit(
        family=family,
        params={name: value for name, value in zip(PARAM_NAMES[family], best)},
        loglik=value,
        n=int(u.size),
    )


def fit_copula(u1, u2, families=None) -> CopulaFit:
    """Fit every family to a pair's pseudo-observations and keep the lowest AIC."""
    families = _families(families)
    u = _clip(u1)
    v = _clip(u2)
    if u.size != v.size:
        raise ValueError("u1 and u2 must have the same length")
    if u.size < 4:
        raise ValueError(f"a copula fit needs at least 4 pseudo-observations, got {u.size}")
    tau = float(stats.kendalltau(u, v).statistic)
    fits = [f for f in (_fit_family(family, u, v, tau) for family in families) if f is not None]
    if not fits:
        raise ValueError("no copula family could be fitted to this pair")
    return min(fits, key=lambda f: f.aic)


def h_functions(fit: CopulaFit, u1, u2) -> tuple[np.ndarray, np.ndarray]:
    """``(h(u1|u2), h(u2|u1))`` of a fitted copula, clipped to ``[0, 1]``."""
    u, v = _clip(u1), _clip(u2)
    params = tuple(fit.params[name] for name in PARAM_NAMES[fit.family])
    h1 = _h_function(fit.family, u, v, params)
    h2 = _h_function(fit.family, v, u, params)
    return np.clip(h1, 0.0, 1.0), np.clip(h2, 0.0, 1.0)


def mispricing_increments(fit: CopulaFit, u1, u2) -> tuple[np.ndarray, np.ndarray]:
    """``m1 = h(u1|u2) - 0.5`` and ``m2 = h(u2|u1) - 0.5`` for each day."""
    h1, h2 = h_functions(fit, u1, u2)
    return h1 - 0.5, h2 - 0.5


# --------------------------------------------------------------------------- #
# Pair fits on a cohort
# --------------------------------------------------------------------------- #
def _formation_pseudo(
    marginals: dict[int, EmpiricalMarginal], formation_returns: pd.DataFrame, p1: int, p2: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Formation pseudo-observations of one pair (rows where both legs exist)."""
    for p in (p1, p2):
        if p not in formation_returns.columns:
            raise ValueError(f"permno {p} is missing from formation_returns")
    r1 = formation_returns[p1].to_numpy(dtype=float)
    r2 = formation_returns[p2].to_numpy(dtype=float)
    ok = np.isfinite(r1) & np.isfinite(r2)
    return marginals[p1].cdf(r1[ok]), marginals[p2].cdf(r2[ok])


def _fit_pairs_with_marginals(
    pairs: pd.DataFrame, formation_returns: pd.DataFrame, families=None,
) -> tuple[dict[int, EmpiricalMarginal], dict[int, CopulaFit]]:
    """``fit_pairs`` plus the marginals it built, for the trading pass to reuse."""
    families = _families(families)
    legs = np.unique(np.concatenate([pairs["permno_1"].to_numpy(),
                                     pairs["permno_2"].to_numpy()]))
    marginals = empirical_marginals(formation_returns, legs)
    fits: dict[int, CopulaFit] = {}
    for row in pairs.itertuples():
        u1, u2 = _formation_pseudo(marginals, formation_returns,
                                   int(row.permno_1), int(row.permno_2))
        fits[int(row.rank)] = fit_copula(u1, u2, families)
    return marginals, fits


def fit_pairs(
    pairs: pd.DataFrame, formation_returns: pd.DataFrame, families=None, *,
    marginals_out: dict | None = None,
) -> dict[int, CopulaFit]:
    """Fit the AIC-selected copula of every pair, keyed by rank.

    ``marginals_out``, when given, is filled with the empirical marginals the fit
    built, so a caller that goes on to trade the same cohort can reuse them
    instead of ranking the formation returns a second time.
    """
    marginals, fits = _fit_pairs_with_marginals(pairs, formation_returns, families)
    if marginals_out is not None:
        marginals_out.update(marginals)
    return fits


def pair_copulas(
    pairs: pd.DataFrame, formation_returns: pd.DataFrame, families=None,
) -> pd.DataFrame:
    """The fitted copula of each pair as a flat table (one row per pair).

    Columns: ``rank``, ``permno_1``, ``permno_2``, ``family`` (the AIC winner),
    ``n_params``, ``loglik``, ``aic``, and the parameters ``rho``, ``nu``,
    ``theta`` (NaN when the chosen family does not use them).
    """
    fits = fit_pairs(pairs, formation_returns, families)
    rows = []
    for row in pairs.itertuples():
        fit = fits[int(row.rank)]
        record = {
            "rank": int(row.rank), "permno_1": int(row.permno_1), "permno_2": int(row.permno_2),
            "family": fit.family, "n_params": len(fit.params), "loglik": fit.loglik,
            "aic": fit.aic, "rho": np.nan, "nu": np.nan, "theta": np.nan,
        }
        record.update(fit.params)
        rows.append(record)
    return pd.DataFrame(
        rows, columns=["rank", "permno_1", "permno_2", "family", "n_params", "loglik",
                       "aic", "rho", "nu", "theta"],
    )


# --------------------------------------------------------------------------- #
# The trading rule
# --------------------------------------------------------------------------- #
def _open_side(m1: float, m2: float, threshold: float) -> int:
    """Trade side of an opening signal (``+1`` short 1/long 2, ``-1`` the mirror)."""
    if m1 >= threshold and m2 <= -threshold:
        return 1
    if m1 <= -threshold and m2 >= threshold:
        return -1
    return 0


def _side(m1: float, m2: float) -> int:
    """Sign of the pair's mispricing ``M1 - M2`` (0 exactly at parity)."""
    if m1 > m2:
        return 1
    if m1 < m2:
        return -1
    return 0


def _closed(m1: float, m2: float, side: int, threshold: float) -> bool:
    """Both indices back at ``threshold`` or past it, in the trade's direction."""
    return side * m1 <= threshold and -side * m2 <= threshold


def trade_decisions(
    m1, m2, alive, terminal, *, wait: int, open_threshold: float = 0.5,
    close_threshold: float = 0.0,
) -> pd.DataFrame:
    """Turn daily mispricing increments into open/close decisions.

    ``m1`` and ``m2`` are the daily increments ``h - 0.5``; the cumulative
    indices ``M1`` and ``M2`` start at zero and reset to zero when a position
    closes. ``alive[t]`` is True while both legs still have data and
    ``terminal[t]`` is True on a row flagged as a delisting; both use the same
    per-stock last-valid-row convention as ``project.models.simulate_cohort``.

    The execution conventions are the engine's: under ``wait=0`` a pair opens at
    the close of the signal day (returns accrue from the next day) and closes at
    the close of the day the indices have converged; under ``wait=1`` it opens at
    the close of the following day -- dropping the signal if the pair's
    mispricing changes sign on the intervening day -- and closes one day after
    the convergence signal. Delisting, a stock's last available row and the end
    of the period close the position the same day, are never delayed, and end
    the pair for the rest of the cohort. A convergence close lets the pair
    reopen later.

    The wait-1 sign check is the engine's, applied to the copula's own state
    (the sign of ``M1 - M2``). Each daily increment ``h - 0.5`` is smaller than
    0.5 in magnitude, so at the shipped ``open_threshold`` of 0.5 a signal that
    opens at ``M1 - M2 >= 1`` cannot reverse within one day: the drop then fires
    only when the index lands exactly on parity. At a lower threshold it fires
    normally (see the tests).

    Returns a frame with columns ``open_day``, ``close_day``, ``side`` (``+1``
    short stock 1 / long stock 2, ``-1`` the mirror) and ``reason``
    (``converged``, ``end`` or ``delisted``).
    """
    if wait not in (0, 1):
        raise ValueError(f"wait must be 0 or 1, got {wait}")
    m1 = np.asarray(m1, dtype=float)
    m2 = np.asarray(m2, dtype=float)
    alive = np.asarray(alive, dtype=bool)
    terminal = np.asarray(terminal, dtype=bool)
    T = m1.size
    if not (m2.size == alive.size == terminal.size == T):
        raise ValueError("m1, m2, alive and terminal must have the same length")
    pair_last = int(np.flatnonzero(alive)[-1]) if alive.any() else -1

    rows: list[dict] = []
    M1 = M2 = 0.0
    is_open = False
    side = 0
    open_day = -1
    pending = False
    pending_side = 0
    exit_pending = False
    locked = False
    for t in range(T):
        M1 += m1[t]
        M2 += m2[t]
        term_t = bool(terminal[t])
        alive_t = bool(alive[t])
        if is_open:
            converge = (_closed(M1, M2, side, close_threshold) if wait == 0
                        else exit_pending)
            if converge or term_t or t == pair_last or t == T - 1:
                if term_t:
                    reason = "delisted"
                elif converge:
                    reason = "converged"
                else:
                    reason = "end"
                rows.append({"open_day": open_day, "close_day": t, "side": side,
                             "reason": reason})
                is_open = False
                exit_pending = False
                locked = reason != "converged"
                M1 = M2 = 0.0
                continue  # the close day's increments belong to the closed trade
            if wait == 1 and _closed(M1, M2, side, close_threshold):
                exit_pending = True
        if wait == 1 and pending and not locked:
            pending = False
            if _side(M1, M2) == pending_side and alive_t and not term_t and t != pair_last:
                is_open = True
                side = pending_side
                open_day = t
        if (not is_open and not locked and not pending and alive_t and not term_t
                and t != pair_last):
            opening = _open_side(M1, M2, open_threshold)
            if opening:
                if wait == 0:
                    if t + 1 <= T - 1:
                        is_open = True
                        side = opening
                        open_day = t
                elif t + 2 <= T - 1:
                    pending = True
                    pending_side = opening
    return pd.DataFrame(rows, columns=["open_day", "close_day", "side", "reason"])


# --------------------------------------------------------------------------- #
# Accounting: the engine's day loop over given open/close decisions
# --------------------------------------------------------------------------- #
def account_trades(
    pairs: pd.DataFrame, trade_returns: pd.DataFrame, decisions: pd.DataFrame,
) -> CohortResult:
    """Replay open/close decisions through the engine's buy-and-hold accounting.

    ``decisions`` needs ``rank``, ``open_day``, ``close_day``, ``reason``,
    ``long_permno`` and ``short_permno``; a ``simulate_cohort`` trade log passes
    through unchanged (its ``open_date``, ``close_date`` and ``payoff`` columns
    are recomputed here). Each trade holds $1 long and $1 short from the close
    of ``open_day``, accruing ``trade_returns`` from ``open_day + 1`` through
    ``close_day`` inclusive, with the engine's per-leg compounding, its per-pair
    capital account ``w_p,t = 1 + sum_{s<=t} pi_p,s`` (which carries over a
    pair's trades) and its short-position value. Every ``CohortResult`` frame is
    filled, and the frames are numerically identical to ``simulate_cohort``'s
    for the same decisions.
    """
    dates = trade_returns.index
    ranks = pairs["rank"].to_numpy()
    T, n = len(dates), len(ranks)
    columns = ["rank", "open_day", "close_day", "reason", "long_permno", "short_permno"]
    missing = [c for c in columns if c not in decisions.columns]
    if missing:
        raise ValueError(f"decisions is missing columns {missing}")
    if pairs.empty or T == 0:
        return _empty_result(dates)
    if decisions.empty:
        empty = np.zeros(0, dtype=np.int64)
        trades = pd.DataFrame(
            {
                "rank": empty,
                "open_date": dates[empty],
                "close_date": dates[empty],
                "reason": np.array([], dtype=object),
                "long_permno": empty,
                "short_permno": empty,
                "payoff": np.zeros(0),
                "open_day": empty,
                "close_day": empty,
            },
            columns=TRADE_COLUMNS,
        )
        return _accounting_result(
            dates, ranks, np.zeros((T, n)), np.zeros((T, n)), np.zeros((T, n)),
            np.zeros((T, n)), np.zeros((T, n)), np.zeros((T, n)), np.zeros((T, n)),
            np.zeros(n, dtype=bool), trades,
        )

    permnos = np.unique(np.concatenate([pairs["permno_1"].to_numpy(),
                                        pairs["permno_2"].to_numpy()]))
    raw = trade_returns.reindex(index=dates, columns=permnos).astype(float).to_numpy()
    R = np.nan_to_num(raw, nan=0.0)
    pair_pos = {int(r): j for j, r in enumerate(ranks)}

    open_days = decisions["open_day"].to_numpy(dtype=np.int64)
    close_days = decisions["close_day"].to_numpy(dtype=np.int64)
    long_p = decisions["long_permno"].to_numpy(dtype=np.int64)
    short_p = decisions["short_permno"].to_numpy(dtype=np.int64)
    reasons = decisions["reason"].to_numpy()
    trade_rank = decisions["rank"].to_numpy(dtype=np.int64)
    if not set(trade_rank.tolist()) <= set(pair_pos):
        unknown = sorted(set(trade_rank.tolist()) - set(pair_pos))[:5]
        raise ValueError(f"decisions reference ranks not in pairs: {unknown}")
    if (open_days < 0).any() or (close_days >= T).any() or (close_days <= open_days).any():
        raise ValueError("decisions must satisfy 0 <= open_day < close_day <= len(dates) - 1")
    bad = sorted({r for r in reasons if r not in set(REASONS.tolist())})
    if bad:
        raise ValueError(f"unknown trade reasons {bad}; known: {list(REASONS)}")

    pair_ret = np.zeros((T, n))
    pair_pay = np.zeros((T, n))
    long_pay = np.zeros((T, n))
    long_val = np.zeros((T, n))
    short_pay = np.zeros((T, n))
    short_val = np.zeros((T, n))
    short_pos_val = np.zeros((T, n))
    payoff = np.zeros(len(decisions))
    account = np.ones(n)
    opened = np.zeros(n, dtype=bool)

    long_cols = np.searchsorted(permnos, long_p)
    short_cols = np.searchsorted(permnos, short_p)
    if not (np.array_equal(permnos[long_cols], long_p)
            and np.array_equal(permnos[short_cols], short_p)):
        raise ValueError("decisions reference a permno that is not a leg of pairs")

    # Per pair, replay the trades in opening order (the engine's account w_p,t
    # carries a pair's payoff across trades). The output keeps the input order.
    pair_index = np.array([pair_pos[int(r)] for r in trade_rank])
    order = np.lexsort((open_days, pair_index))
    previous_close: dict[int, int] = {}
    for i in order:
        k = pair_index[i]
        lo, hi = int(open_days[i]), int(close_days[i])
        if k in previous_close and lo < previous_close[k]:
            raise ValueError(f"overlapping trades for rank {int(trade_rank[i])}")
        previous_close[k] = hi
        c_long, c_short = int(long_cols[i]), int(short_cols[i])
        L, S, Q, w = 1.0, 1.0, 1.0, account[k]
        for t in range(lo + 1, hi + 1):
            r_long = R[t, c_long]
            r_short = R[t, c_short]
            new_l = L * (1.0 + r_long)
            new_s = S * (1.0 + r_short)
            pi = (new_l - L) - (new_s - S)
            pair_ret[t, k] = pi / w
            pair_pay[t, k] = pi
            long_pay[t, k] = new_l - L
            long_val[t, k] = L
            short_pay[t, k] = new_s - S
            short_val[t, k] = S
            short_pos_val[t, k] = Q
            Q = max(Q * (1.0 - r_short), 0.0)
            w += pi
            L, S = new_l, new_s
        account[k] = w
        opened[k] = True
        payoff[i] = L - S

    trades = pd.DataFrame(
        {
            "rank": trade_rank.astype(np.int64),
            "open_date": dates[open_days],
            "close_date": dates[close_days],
            "reason": reasons.astype(object),
            "long_permno": long_p.astype(np.int64),
            "short_permno": short_p.astype(np.int64),
            "payoff": payoff,
            "open_day": open_days.astype(np.int64),
            "close_day": close_days.astype(np.int64),
        },
        columns=TRADE_COLUMNS,
    )
    return _accounting_result(dates, ranks, pair_ret, pair_pay, long_pay, long_val,
                              short_pay, short_val, short_pos_val, opened, trades)


def _accounting_result(dates, ranks, pair_ret, pair_pay, long_pay, long_val, short_pay,
                       short_val, short_pos_val, opened, trades) -> CohortResult:
    """Wrap the day-loop arrays in the engine's ``CohortResult``."""
    rank_index = pd.Index(ranks, name="rank")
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


# --------------------------------------------------------------------------- #
# Simulation
# --------------------------------------------------------------------------- #
def _thresholds(open_threshold, close_threshold) -> tuple[float, float]:
    settings = _copula_settings()
    if open_threshold is None:
        open_threshold = settings.get("open_threshold", 0.5)
    if close_threshold is None:
        close_threshold = settings.get("close_threshold", 0.0)
    open_threshold = float(open_threshold)
    close_threshold = float(close_threshold)
    if open_threshold <= 0.0:
        raise ValueError(f"open_threshold must be positive, got {open_threshold}")
    return open_threshold, close_threshold


def _marginal_kind() -> str:
    kind = _copula_settings().get("marginals", "empirical")
    if kind != "empirical":
        raise ValueError(
            f"unsupported marginals setting {kind!r}; only 'empirical' is implemented"
        )
    return kind


def _simulate(
    pairs: pd.DataFrame, formation_returns: pd.DataFrame, trade_returns: pd.DataFrame,
    terminal: pd.DataFrame, *, wait: int, families=None, open_threshold=None,
    close_threshold=None, fits: dict[int, CopulaFit] | None = None,
    marginals: dict[int, EmpiricalMarginal] | None = None,
) -> CohortResult:
    if wait not in (0, 1):
        raise ValueError(f"wait must be 0 or 1, got {wait}")
    _marginal_kind()
    open_threshold, close_threshold = _thresholds(open_threshold, close_threshold)
    families = _families(families)
    dates = trade_returns.index
    if pairs.empty or len(dates) == 0:
        return account_trades(pairs, trade_returns, pd.DataFrame(
            columns=["rank", "open_day", "close_day", "reason", "long_permno", "short_permno"]))

    permnos = np.unique(np.concatenate([pairs["permno_1"].to_numpy(),
                                        pairs["permno_2"].to_numpy()]))
    raw = trade_returns.reindex(index=dates, columns=permnos).astype(float).to_numpy()
    R = np.nan_to_num(raw, nan=0.0)
    term = terminal.reindex(index=dates, columns=permnos).fillna(False).astype(bool).to_numpy()
    last_valid = _last_valid_rows(~np.isnan(raw) | term)
    if marginals is None:
        marginals = empirical_marginals(formation_returns, permnos)
    if fits is None:
        fits = fit_pairs(pairs, formation_returns, families)

    days = np.arange(len(dates))
    decisions: list[dict] = []
    for row in pairs.itertuples():
        rank = int(row.rank)
        p1, p2 = int(row.permno_1), int(row.permno_2)
        c1 = int(np.searchsorted(permnos, p1))
        c2 = int(np.searchsorted(permnos, p2))
        fit = fits[rank]
        u1 = marginals[p1].cdf(R[:, c1])
        u2 = marginals[p2].cdf(R[:, c2])
        m1, m2 = mispricing_increments(fit, u1, u2)
        alive = (last_valid[c1] >= days) & (last_valid[c2] >= days)
        terminal_pair = term[:, c1] | term[:, c2]
        trades = trade_decisions(m1, m2, alive, terminal_pair, wait=wait,
                                 open_threshold=open_threshold,
                                 close_threshold=close_threshold)
        for trade in trades.itertuples():
            if trade.side > 0:  # stock 1 rich: short 1, long 2
                long_permno, short_permno = p2, p1
            else:
                long_permno, short_permno = p1, p2
            decisions.append({
                "rank": rank, "open_day": int(trade.open_day),
                "close_day": int(trade.close_day), "reason": trade.reason,
                "long_permno": long_permno, "short_permno": short_permno,
            })
    frame = pd.DataFrame(
        decisions, columns=["rank", "open_day", "close_day", "reason",
                            "long_permno", "short_permno"])
    return account_trades(pairs, trade_returns, frame)


def simulate_copula(
    pairs: pd.DataFrame, formation_returns: pd.DataFrame, trade_returns: pd.DataFrame,
    terminal: pd.DataFrame, *, wait: int, start_levels: pd.Series | None = None,
    families=None, open_threshold=None, close_threshold=None,
    fits: dict[int, CopulaFit] | None = None,
) -> CohortResult:
    """Simulate one cohort under the copula rule (Rad, Low and Faff 2016).

    Parameters mirror :func:`project.models.simulate_cohort`: ``pairs`` is
    ``select_pairs`` output, ``formation_returns`` the wide (formation dates x
    permno) daily returns that define each stock's marginal and each pair's
    copula, ``trade_returns`` the wide trading-window returns (NaN = no row,
    treated as a zero return as in the engine), ``terminal`` the wide delisting
    flags, and ``wait`` the 0/1 execution convention. ``start_levels`` is
    accepted for signature parity and ignored: the copula rule reads returns
    through the marginals and never the normalized price level.

    ``families``, ``open_threshold`` and ``close_threshold`` default to the
    ``extension.e2_selection.copula`` settings; ``fits`` optionally supplies
    precomputed per-rank fits (``fit_pairs``) so both waits share one fitting
    pass. Returns the same ``CohortResult`` the engine returns.
    """
    return _simulate(
        pairs, formation_returns, trade_returns, terminal, wait=wait, families=families,
        open_threshold=open_threshold, close_threshold=close_threshold, fits=fits,
    )


def make_simulator(formation_returns: pd.DataFrame, *, families=None, open_threshold=None,
                   close_threshold=None):
    """A ``simulate_cohort``-signature callable running the copula rule.

    The cohort runner's ``simulate`` hook takes this callable in place of
    ``project.models.simulate_cohort``. The pair fits are cached per rank, so
    the wait-0 and wait-1 calls of one cohort fit the copulas once. Engine
    keyword arguments the copula rule does not implement (``recall``,
    ``long_delisting_loss``, ...) are accepted and ignored.
    """
    families = _families(families)
    cache: dict[int, CopulaFit] = {}

    def simulate(pairs, trade_returns, terminal, wait: int = 0, start_levels=None,
                 **_engine_options) -> CohortResult:
        wanted = {int(r) for r in pairs["rank"]}
        if set(cache) != wanted:
            cache.clear()
            cache.update(fit_pairs(pairs, formation_returns, families))
        return _simulate(
            pairs, formation_returns, trade_returns, terminal, wait=wait, families=families,
            open_threshold=open_threshold, close_threshold=close_threshold, fits=cache,
        )

    return simulate


# --------------------------------------------------------------------------- #
# The runner hook: the trading rule behind "module:attribute"
# --------------------------------------------------------------------------- #
#: One entry of hook state, so the wait-0 and wait-1 calls of a cohort -- which
#: arrive with the same pairs and the same trading window -- load the formation
#: returns and fit the copulas once.  Only the last cohort is kept, so a worker
#: that runs hundreds of cohorts holds one cohort's fits, not all of them.
_HOOK_CACHE: dict[str, object] = {
    "key": None, "formation": None, "marginals": None, "fits": None}


def _formation_window(first_trade_day) -> tuple[pd.Timestamp, pd.Timestamp]:
    """The runner's formation window for a cohort, from its first trading day.

    ``run_cohort`` forms pairs over the 12 months before the trade month
    (``month_start(shift_month(month, -12))`` to ``month_end(shift_month(month, -1))``),
    so the window is recoverable from the first day of the trading window.
    """
    month = pd.Period(pd.Timestamp(first_trade_day), freq="M")
    return (month - 12).start_time.normalize(), (month - 1).end_time.normalize()


def _load_formation(window, legs) -> pd.DataFrame:
    """The wide formation returns of ``legs`` over ``window``, on the runner's calendar."""
    start, end = window
    calendar = trading_calendar(start, end)
    if len(calendar) == 0:
        raise ValueError(f"no formation days between {start.date()} and {end.date()}")
    if not legs:
        return pd.DataFrame(index=calendar)
    traded = load_daily(start, end, ["permno", "date", "ret"], permnos=list(legs))
    return traded.pivot(index="date", columns="permno", values="ret").reindex(
        index=calendar, columns=list(legs))


def _hook_inputs(pairs: pd.DataFrame, trade_returns: pd.DataFrame):
    """Formation returns, marginals and fits for one hook call (cached across the waits)."""
    legs = tuple(int(p) for p in trade_returns.columns)
    window = _formation_window(trade_returns.index[0])
    pair_key = tuple(
        (int(row.rank), int(row.permno_1), int(row.permno_2)) for row in pairs.itertuples()
    )
    key = (window, legs, pair_key)
    if _HOOK_CACHE["key"] != key:
        formation = _load_formation(window, legs)
        marginals: dict[int, EmpiricalMarginal] = {}
        fits = fit_pairs(pairs, formation, marginals_out=marginals)
        _HOOK_CACHE.update(
            key=key, formation=formation, marginals=marginals, fits=fits,
        )
    return _HOOK_CACHE["formation"], _HOOK_CACHE["marginals"], _HOOK_CACHE["fits"]


def simulate_hook(
    pairs: pd.DataFrame, trade_returns: pd.DataFrame, terminal: pd.DataFrame, *,
    wait: int, start_levels: pd.Series | None = None, trigger_mult: float | None = None,
) -> CohortResult:
    """The copula rule as the shared runner's ``simulate`` hook.

    ``project.extension.runner.run_cohort(..., simulate=simulate_hook)`` calls this
    as ``simulate(pairs, trade_returns, terminal, *, wait, start_levels,
    trigger_mult)``, without formation data, so the formation returns of the
    pairs' legs are loaded here: the 12 months before ``trade_returns.index[0]``,
    through ``project.data.load_daily`` on the runner's own calendar.  The fits
    are cached, so the wait-0 and wait-1 calls of one cohort fit once.

    ``start_levels`` and ``trigger_mult`` are accepted for signature parity and
    ignored: the copula rule never reads the normalized price level, and its
    thresholds come from ``extension.e2_selection.copula`` (``open_threshold``,
    ``close_threshold``), not from the engine's ``trigger_mult``.
    """
    if pairs.empty or len(trade_returns.index) == 0:
        return _simulate(pairs, trade_returns.iloc[:, :0], trade_returns, terminal, wait=wait)
    formation, marginals, fits = _hook_inputs(pairs, trade_returns)
    return _simulate(
        pairs, formation, trade_returns, terminal, wait=wait, fits=fits,
        marginals=marginals,
    )


def _clear_hook_cache() -> None:
    """Forget the cached cohort (tests, and a caller that knows the data changed)."""
    _HOOK_CACHE.update(key=None, formation=None, marginals=None, fits=None)
