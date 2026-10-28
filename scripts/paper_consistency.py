"""Arithmetic checks of the paper's own printed tables against each other.

The replication check compares our numbers to the paper's. This script compares the
paper to itself: statistics across Tables 1, 2, 4 and 8 must agree, because they are
computed from the same 474 monthly returns and the same factor series. When two printed
statistics cannot both be true, no implementation can match both, and the check's cells
that depend on them are not achievable. Recording *which* cells those are, with the
arithmetic, is the point of this script.

The tests are identities that hold for any OLS regression and any sample:

  mean identity      mean(y) = intercept + sum_j beta_j * mean(f_j)
  variance identity  R^2 = beta' Sigma beta / sigma_y^2,  so  0 <= R^2 <= 1

Both use only numbers the paper prints, plus the factor series' own means, standard
deviations and correlations. Table 8 prints a "Factor sd" column per panel, and seven of
its ten values reproduce the Fama-French and momentum series we hold to three decimal
places, so the four FF/momentum factors are identified; only the reversal factor is
unobserved.

Every regression is evaluated against the standard deviation the paper prints *for the
same sample*: Table 8 Panel A against its own pre-1989 ``pre_std``, Panel B against its
``post_std``, Table 4 against Table 1 Panel B's full-sample ``std``. Section 2 checks
that those sigma_y values are trustworthy before section 3 relies on them.

Inputs: French's public zips and the Goyal-Welch workbook for the factors, and for the
Table 4 control also the WRDS parquets under ``data/raw/wrds_api`` (the Ibbotson factors
are geometric differences of CRSP/DFA series, so the control rebuilds the small-stock
series). No cohort cache is needed.

    python scripts/paper_consistency.py
    python scripts/paper_consistency.py --json report/replication/paper_consistency.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
# the package sits at the repository root in this checkout; some lineages keep it
# under src/, so anchor whichever one exists
sys.path.insert(0, str(ROOT / "src") if (ROOT / "src" / "project").exists() else str(ROOT))

from project.factors import load_factors, load_ibbotson_factors  # noqa: E402

PAPER_CELLS = ROOT / "scripts" / "paper_cells.json"
SPLIT = pd.Timestamp("1988-12-31")
START = pd.Timestamp("1963-07-31")
END = pd.Timestamp("2002-12-31")
FF = ["market", "smb", "hml", "momentum"]
PORTFOLIOS = ["top5", "top20", "101-120", "all"]
#: Table 8's printed "Factor sd" column, Panel A (pre-1989) and Panel B (post-1988),
#: in the order market, smb, hml, momentum, reversal.
PAPER_FACTOR_SD = {
    "pre": (0.04580, 0.02923, 0.02597, 0.03506, 0.07228),
    "post": (0.04390, 0.03856, 0.03641, 0.04926, 0.04448),
}
#: how many printed FF/momentum sds reproduce ours to three decimals (section 1)
THREE_DP_MATCHES = 7


def load_paper() -> dict:
    return json.loads(PAPER_CELLS.read_text())


def cell(section: dict, row: str, portfolio_index: int) -> float:
    return section[row][str(portfolio_index)]["paper"]


def fitted_variance(betas: list[float], sds: list[float], corr: np.ndarray) -> float:
    """beta' Sigma beta with Sigma = diag(sds) corr diag(sds)."""
    scaled = np.asarray(betas, dtype=float) * np.asarray(sds, dtype=float)
    return float((np.outer(scaled, scaled) * corr).sum())


def four_factor_corr(factors: pd.DataFrame, mask: pd.Series) -> np.ndarray:
    return factors.loc[mask, FF].corr().to_numpy()


def total_variance_composite(pre_mean: float, pre_sd: float, post_mean: float,
                             post_sd: float, weight_pre: float) -> tuple[float, float]:
    """Mean and sd of the pooled sample implied by a two-subperiod split.

    Law of total expectation and of total variance: the pooled second moment is
    ``w (var_pre + mean_pre^2) + (1-w) (var_post + mean_post^2)``.
    """
    mean = weight_pre * pre_mean + (1 - weight_pre) * post_mean
    second = (weight_pre * (pre_sd ** 2 + pre_mean ** 2)
              + (1 - weight_pre) * (post_sd ** 2 + post_mean ** 2))
    return mean, float(np.sqrt(max(second - mean ** 2, 0.0)))


def variance_check(betas: list[float], reversal_beta: float, r2_printed: float,
                   sigma_y: float, sds: list[float], corr: np.ndarray) -> dict:
    """Evaluate the variance identity for one printed loadings column.

    ``r2_from_four_loadings`` is the R^2 the four FF/momentum loadings alone produce given
    the factors' measured covariance and the paper's own sigma_y. It is a lower bound for
    the paper's five-factor R^2, because that model nests the four-factor one. The
    loadings can outrun sigma_y only through the cross terms of beta' Sigma beta, which is
    why the measured correlations, not just the diagonal, are used.

    ``required_rho`` is the correlation the reversal factor would need with the
    four-factor fit for the printed R^2 to hold; |rho| > 1 is impossible.
    """
    var_y = sigma_y ** 2
    var_ff = fitted_variance(betas, sds[:4], corr)
    var_rev = (reversal_beta * sds[4]) ** 2
    denom = 2 * reversal_beta * sds[4] * np.sqrt(var_ff)
    need = ((r2_printed * var_y - var_ff - var_rev) / denom) if denom else float("nan")
    return {
        "r2_printed": r2_printed,
        "sigma_y": sigma_y,
        "r2_from_four_loadings": var_ff / var_y,
        "reversal_variance_term": var_rev / var_y,
        "required_rho": float(need),
        "four_loadings_feasible": bool(var_ff / var_y <= 1.0),
        "feasible": bool(var_ff / var_y <= 1.0 and abs(need) <= 1.0),
    }


def _row_getter(section: dict, prefix: str):
    return lambda row, i: cell(section, f"{prefix}{row}", i)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", default=None, help="write the findings as JSON here")
    args = parser.parse_args()

    paper = load_paper()
    t1a = paper["Table 1 Panel A (no wait)"]
    t1b = paper["Table 1 Panel B (one-day wait)"]
    t2b = paper["Table 2 Panel B (composition)"]
    t4 = paper["Table 4 (systematic risk, one-day wait)"]
    t8 = paper["Table 8 (subperiod analysis)"]

    factors = load_factors()
    pre = (factors.index >= START) & (factors.index <= SPLIT)
    post = (factors.index > SPLIT) & (factors.index <= END)
    full = (factors.index >= START) & (factors.index <= END)
    corr = {"pre": four_factor_corr(factors, pre), "post": four_factor_corr(factors, post),
            "full": four_factor_corr(factors, full)}
    means = {key: {c: float(factors.loc[mask, c].mean()) for c in FF}
             for key, mask in (("pre", pre), ("post", post), ("full", full))}
    measured_sd = {key: [float(factors.loc[mask, c].std()) for c in FF]
                   for key, mask in (("pre", pre), ("post", post), ("full", full))}
    reversal_sd = {key: float(factors.loc[mask, "reversal"].std())
                   for key, mask in (("pre", pre), ("post", post), ("full", full))}

    findings: dict = {"factor_sd": {}, "sigma_y_control": {}, "variance_identity": {},
                      "mean_identity": {}, "ibbotson_control": {}, "table1_tail": {},
                      "table2_panelB": {}}

    print("=" * 100)
    print("1. The paper's printed 'Factor sd' vs the series we hold")
    print("=" * 100)
    matches = 0
    print(f"{'panel':6s} {'market':>19s} {'smb':>19s} {'hml':>19s} {'momentum':>19s}")
    for half, mask in (("pre", pre), ("post", post)):
        printed = list(PAPER_FACTOR_SD[half][:4])
        ours = measured_sd[half]
        hits = [abs(round(p, 3) - round(o, 3)) < 1e-12 for p, o in zip(printed, ours)]
        matches += sum(hits)
        print(f"{half:6s} " + " ".join(f"{p:.5f}/{o:.5f}{'' if h else '*'}"
                                       for p, o, h in zip(printed, ours, hits)))
        rev_printed = PAPER_FACTOR_SD[half][4]
        rev_ours = reversal_sd[half]
        print(f"       reversal: printed {rev_printed:.5f} vs French ST_Rev "
              f"{rev_ours:.5f} ({rev_printed / rev_ours:.2f}x larger)")
        findings["factor_sd"][half] = {"printed": printed + [rev_printed],
                                      "measured": ours + [rev_ours],
                                      "matches_at_three_dp": hits}
    print(f"  {matches} of 8 printed FF/momentum sds agree to three decimals (* = miss).")
    print("  The reversal column matches in neither panel, so that factor is unidentified.")

    print()
    print("=" * 100)
    print("2. Control on sigma_y: Table 8's subperiods must pool into Table 1 Panel B")
    print("=" * 100)
    weight_pre = float(pre.sum()) / float(pre.sum() + post.sum())
    print(f"  {int(pre.sum())} pre-1989 months, {int(post.sum())} post-1988,"
          f" weight_pre = {weight_pre:.6f}")
    worst_mean_bp = worst_sd_rel = 0.0
    for i, port in enumerate(PORTFOLIOS, 1):
        pooled_mean, pooled_sd = total_variance_composite(
            cell(t8, "pre_mean", i) / 100.0, cell(t8, "pre_std", i) / 100.0,
            cell(t8, "post_mean", i) / 100.0, cell(t8, "post_std", i) / 100.0, weight_pre)
        printed_mean = cell(t1b, "mean (fully invested)", i) / 100.0
        printed_sd = cell(t1b, "std", i) / 100.0
        gap_bp = (pooled_mean - printed_mean) * 1e4
        rel = pooled_sd / printed_sd - 1.0
        worst_mean_bp = max(worst_mean_bp, abs(gap_bp))
        worst_sd_rel = max(worst_sd_rel, abs(rel))
        print(f"  {port:8s} mean {printed_mean * 100:6.3f}% vs pooled {pooled_mean * 100:6.3f}%"
              f" ({gap_bp:+5.1f} bp)   sd {printed_sd * 100:6.3f}% vs pooled"
              f" {pooled_sd * 100:6.3f}% ({rel * 100:+5.2f}%)")
        findings["sigma_y_control"][port] = {"mean_gap_bp": round(gap_bp, 2),
                                            "sd_gap_rel": round(rel, 5)}
    print(f"  worst: {worst_mean_bp:.1f} bp on the mean, {worst_sd_rel * 100:.2f}% on the sd.")
    print("  Table 8's own standard deviations are the ones this paper means, so section 3")
    print("  uses them for Table 8 and Table 1 Panel B's for Table 4.")

    print()
    print("=" * 100)
    print("3. Variance identity: R^2 = beta' Sigma beta / sigma_y^2 must be <= 1")
    print("   Printed loadings + printed factor sds + the factors' measured correlations,")
    print("   each regression against its own sample's printed sigma_y.")
    print("=" * 100)
    for label, section, prefix, sds, key in (
        ("Table 4 (full sample)", t4, "", measured_sd["full"] + [reversal_sd["full"]], "full"),
        ("Table 8 Panel A (pre-1989)", t8, "pre_", PAPER_FACTOR_SD["pre"], "pre"),
        ("Table 8 Panel B (post-1988)", t8, "post_", PAPER_FACTOR_SD["post"], "post"),
    ):
        print(f"\n{label}")
        get = _row_getter(section, prefix)
        rows = {}
        for i, port in enumerate(PORTFOLIOS, 1):
            if prefix:
                sigma_y = cell(t8, f"{prefix}std", i) / 100.0
            else:
                sigma_y = cell(t1b, "std", i) / 100.0
            result = variance_check([get(c, i) for c in FF], get("reversal", i),
                                    get("r2", i), sigma_y, sds, corr[key])
            rows[port] = {k: (round(v, 4) if isinstance(v, float) else v)
                          for k, v in result.items()}
            if not result["four_loadings_feasible"]:
                verdict = "IMPOSSIBLE (four loadings alone exceed R2 = 1)"
            elif abs(result["required_rho"]) > 1:
                verdict = f"IMPOSSIBLE (needs |rho| = {abs(result['required_rho']):.2f})"
            else:
                verdict = "feasible"
            print(f"  {port:8s} printed R2 {result['r2_printed']:4.2f}"
                  f"  sigma_y {sigma_y * 100:5.3f}%"
                  f"  four loadings {result['r2_from_four_loadings']:5.2f}"
                  f"  reversal alone {result['reversal_variance_term']:5.2f}"
                  f"  required rho {result['required_rho']:+6.2f}   {verdict}")
        findings["variance_identity"][label] = rows

    print()
    print("=" * 100)
    print("4. Mean identity: mean(y) = intercept + sum_j beta_j mean(f_j)")
    print("   The reversal premium is the only unknown, so each column implies one; the four")
    print("   portfolios of a panel must agree, and the value must be a real premium.")
    print("=" * 100)
    for label, section, prefix, key in (
        ("Table 4 (full sample)", t4, "", "full"),
        ("Table 8 Panel A (pre-1989)", t8, "pre_", "pre"),
        ("Table 8 Panel B (post-1988)", t8, "post_", "post"),
    ):
        print(f"\n{label}")
        get = _row_getter(section, prefix)
        implied = []
        for i, port in enumerate(PORTFOLIOS, 1):
            if prefix:
                mean_y = cell(t8, f"{prefix}mean", i) / 100.0
            else:
                mean_y = cell(t1b, "mean (fully invested)", i) / 100.0
            intercept = get("intercept", i) / 100.0
            linear = intercept + sum(get(c, i) * means[key][c] for c in FF)
            value = (mean_y - linear) / get("reversal", i)
            implied.append(value)
            print(f"  {port:8s} printed mean {mean_y * 100:6.3f}%   intercept"
                  f" {intercept * 100:6.3f}%   betas x means {(linear - intercept) * 100:+7.3f}%"
                  f"   => implied reversal premium {value * 100:+6.3f}%/month")
        spread = (max(implied) - min(implied)) * 100
        print(f"  portfolios agree to {spread:.3f} pp/month")
        findings["mean_identity"][label] = {
            "implied_reversal_premium_pct": [round(x * 100, 4) for x in implied],
            "spread_pp": round(spread, 4),
        }

    print()
    print("=" * 100)
    print("5. Control: the Table 4 Ibbotson block, where every factor mean is measured")
    print("=" * 100)
    ib_cols = ["market", "small_premium", "default_premium", "horizon_premium"]
    try:
        ibbotson = load_ibbotson_factors()
    except (FileNotFoundError, ImportError) as exc:
        # the control needs the WRDS parquets and a reader for the Goyal-Welch .xls;
        # without them the identity is simply untested here, which is not a drift
        print(f"  SKIPPED: the Ibbotson inputs are unavailable ({exc})")
        print("  This control needs data/raw/wrds_api and a reader for the .xls workbook.")
        findings["ibbotson_control"] = {"available": False, "reason": str(exc)}
        worst_gap = None
    else:
        ib_mask = (ibbotson.index >= START) & (ibbotson.index <= END)
        ib_means = {c: float(ibbotson.loc[ib_mask, c].mean()) for c in ib_cols}
        print("  measured factor means: "
              + ", ".join(f"{c} {ib_means[c] * 100:+.3f}%/mo" for c in ib_cols))
        gaps = []
        get4 = _row_getter(t4, "ibbotson_")
        for i, port in enumerate(PORTFOLIOS, 1):
            mean_y = cell(t1b, "mean (fully invested)", i) / 100.0
            predicted = get4("intercept", i) / 100.0 + sum(
                get4(c, i) * ib_means[c] for c in ib_cols)
            gap_bp = (predicted - mean_y) * 1e4
            gaps.append(abs(gap_bp))
            print(f"  {port:8s} printed mean {mean_y * 100:6.3f}%"
                  f"  intercept + betas x means {predicted * 100:6.3f}%  gap {gap_bp:+6.1f} bp")
        worst_gap = float(max(gaps))
        print(f"  worst gap {worst_gap:.1f} bp, so the mean identity holds where it is testable.")
        findings["ibbotson_control"] = {"available": True,
                                       "worst_gap_bp": round(worst_gap, 2),
                                       "factor_means": ib_means}

    print()
    print("=" * 100)
    print("6. Table 1: each row's tails against its own standard deviation")
    print("=" * 100)
    for i, port in enumerate(PORTFOLIOS, 1):
        sd = cell(t1a, "std", i) / 100.0
        mean = cell(t1a, "mean (fully invested)", i) / 100.0
        mx = cell(t1a, "max", i) / 100.0
        mn = cell(t1a, "min", i) / 100.0
        print(f"  {port:8s} mean {mean * 100:5.2f}%  sd {sd * 100:5.2f}%"
              f"  max {mx * 100:+6.2f}% ({(mx - mean) / sd:5.2f} sd)"
              f"  min {mn * 100:+6.2f}% ({(mn - mean) / sd:5.2f} sd)"
              f"  skew {cell(t1a, 'skew', i):5.2f}  kurt {cell(t1a, 'kurtosis', i):5.2f}")
        findings["table1_tail"][port] = {
            "sd": sd,
            "max_in_sd": round((mx - mean) / sd, 2),
            "min_in_sd": round((mn - mean) / sd, 2),
        }
    print("  The paper's text: \"as the number of pairs in the strategy increases the minimum")
    print("  realized return increases, while the maximum realized excess return remains")
    print("  relatively stable.\" Its printed maxima rise 12.68% -> 17.18% (101-120 -> all).")

    print()
    print("=" * 100)
    print("7. Table 2 Panel B: the decile-difference row across portfolio bands")
    print("=" * 100)
    row = "avg_decile_diff_mixed_pairs"
    printed = [cell(t2b, row, i) for i in range(1, 5)]
    print(f"  printed {row}: " + ", ".join(f"{p:g}" for p in printed)
          + "  (flat across 5, 20, 101-120 and ~2,057 pairs)")
    findings["table2_panelB"][row] = printed

    if args.json:
        out = Path(args.json)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(findings, indent=2, default=float) + "\n")
        print(f"\nfindings written to {out}")

    return _verify(findings, matches, worst_mean_bp, worst_sd_rel)


def _verify(findings: dict, matches: int, worst_mean_bp: float,
            worst_sd_rel: float) -> int:
    """Fail if any number quoted in PAPER_CONSISTENCY.md stops reproducing."""
    panel_a = findings["variance_identity"]["Table 8 Panel A (pre-1989)"]
    panel_b = findings["variance_identity"]["Table 8 Panel B (post-1988)"]
    table2b = findings["table2_panelB"]["avg_decile_diff_mixed_pairs"]
    control = findings["ibbotson_control"]
    checks = {
        "factor sds reproduce": matches == THREE_DP_MATCHES,
        "sigma_y control, mean": worst_mean_bp <= 1.0,
        "sigma_y control, sd": worst_sd_rel <= 0.01,
        "Panel A impossible": all(not v["four_loadings_feasible"] for v in panel_a.values()),
        "Panel A R2 above 1.3": all(v["r2_from_four_loadings"] > 1.3
                                   for v in panel_a.values()),
        # the reversal loading, with its own printed factor sd, also exceeds sigma_y^2
        "Panel A reversal term": all(v["reversal_variance_term"] > 1.0
                                     for v in panel_a.values()),
        "Panel B feasible": all(v["feasible"] for v in panel_b.values()),
        # the four portfolios of each panel must imply one premium
        "reversal premium agrees": all(v["spread_pp"] < 0.15
                                       for v in findings["mean_identity"].values()),
        # the control is untested, not failed, where its inputs are absent
        "Ibbotson control": (control["worst_gap_bp"] < 5.0 if control["available"] else None),
        "Table 1 tail": findings["table1_tail"]["all"]["max_in_sd"] > 9.0,
        "Table 2B flat": max(table2b) - min(table2b) < 0.02,
    }
    print()
    for name, ok in checks.items():
        label = "SKIP" if ok is None else ("OK  " if ok else "FAIL")
        print(f"  {label}  {name}")
    failed = [name for name, ok in checks.items() if ok is False]
    if failed:
        print(f"\nFAILED: {len(failed)} of {len(checks)} checks no longer reproduce "
              f"({', '.join(failed)}); update PAPER_CONSISTENCY.md before merging",
              file=sys.stderr)
        return 1
    run = sum(1 for ok in checks.values() if ok is not None)
    print(f"\nOK: all {run} checks reproduce")
    return 0


if __name__ == "__main__":
    sys.exit(main())