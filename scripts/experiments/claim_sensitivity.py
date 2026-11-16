"""Sensitivity of the three borderline claims (9, 16, 24) to the estimator and the window.

CLAIMS.md leaves three claims short of the paper on the size of a t-statistic rather than
on a sign: the all-pairs net profit after transaction costs (claim 9, t 1.0 against 2.1),
the top-20 long book's alpha (claim 16, t 2.17 where the paper's 1.27 is insignificant) and
the post-1988 top-5 alpha (claim 24, t 1.58 against 2.12). This script measures each one
under the readings the paper leaves open: the reversal factor (the losers-only series
the paper's own Table 8 implies, shipped since REVIEW_NOTES 61, or French's ST_Rev, the
text's stated definition, printed unscored), the
Newey-West lag count (0, 6 as the paper states, 12) and the sample window (the full
474 months, the months to 1998-12 that the 1999 draft's data could reach, and the
subperiods of Table 8). Every series is the shipped cohort cache's; nothing is rebuilt.

    python scripts/experiments/claim_sensitivity.py [--report PATH] [--csv PATH]

Writes report/replication/claims/CLAIM_SENSITIVITY.md and claim_sensitivity.csv.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from project.evaluation import summary_stats
from project.factors import (
    FACTORS,
    FRENCH_DIR,
    factor_regression,
    factor_tstats,
    load_factors,
    load_losers_only,
)

spec = importlib.util.spec_from_file_location("replicate", ROOT / "scripts" / "03_replicate.py")
rep = importlib.util.module_from_spec(spec)
sys.modules["replicate"] = rep
spec.loader.exec_module(rep)

PORTFOLIOS = ("top5", "top20", "101-120", "all")
LAGS = (0, 6, 12)
WINDOWS = {
    "full 1963-07..2002-12": ("1963-07-01", "2002-12-31"),
    "to 1998-12": ("1963-07-01", "1998-12-31"),
    "pre-1989": ("1963-07-01", "1988-12-31"),
    "post-1988": ("1989-01-01", "2002-12-31"),
    "post-1988, to 1998-12": ("1989-01-01", "1998-12-31"),
}
PAPER = {
    "claim16": {  # Table 7 intercepts and t (long, short) and Table 4 pair alpha
        "top5": (0.00103, 0.47, -0.00442, -2.74, 0.00545),
        "top20": (0.00243, 1.27, -0.00521, -3.35, 0.00764),
        "101-120": (0.00287, 2.85, -0.00426, -4.26, 0.00714),
        "all": (-0.00101, -1.32, -0.00613, -5.22, 0.00512),
    },
    "claim24": {  # Table 8 Panel B intercepts and t
        "top5": (0.00337, 2.12), "top20": (0.00417, 3.77),
        "101-120": (0.00363, 3.01), "all": (-0.00065, -0.56),
    },
    "claim9": {  # Table 1 B mean, NW se; the text's 437-549 bp gross and 113-225 bp net
        "top5": (0.00745, 0.00119), "top20": (0.00895, 0.00096),
        "101-120": (0.00795, 0.00085), "all": (0.00715, 0.00090),
    },
}
COSTS_BP = (324.0, 297.0)   # the paper's two round trips at 162 bp; ours, 2 x 148.5 bp


def _is_lfs_pointer(path: Path) -> bool:
    try:
        return path.open("rb").read(32).startswith(b"version https://git-lfs")
    except OSError:
        return True


def _env_dir(name: str) -> Path | None:
    value = os.environ.get(name, "").strip()
    return Path(value) if value else None


def shared_replication() -> Path:
    """The shipped replication cache: this checkout's own, else ``$GGR_SHARED_REPLICATION``.

    No path is assumed: a checkout without the cache and without the variable fails here
    with the two paths it looked at rather than at the first missing cohort.
    """
    probe = Path("vol_common") / "cohorts"
    local = ROOT / "data" / "processed" / "replication"
    if (local / probe).is_dir():
        return local
    named = _env_dir("GGR_SHARED_REPLICATION")
    if named is not None and (named / probe).is_dir():
        return named
    raise SystemExit(
        f"claim_sensitivity.py: no replication cache at {local / probe}"
        + (f" or at {named / probe}" if named is not None else "")
        + "; build one or point GGR_SHARED_REPLICATION at a checkout that has one")


def french_dir() -> Path:
    """French's factor archives: the checkout's own, else ``$GGR_SHARED_DATA_ROOT``'s copy."""
    probe = "F-F_Research_Data_Factors_CSV.zip"
    if not _is_lfs_pointer(FRENCH_DIR / probe):
        return FRENCH_DIR
    named = _env_dir("GGR_SHARED_DATA_ROOT")
    shared = named / "raw" / "public" / "french" if named is not None else None
    if shared is not None and not _is_lfs_pointer(shared / probe):
        return shared
    raise SystemExit(
        f"claim_sensitivity.py: French's factor archives in {FRENCH_DIR} are Git LFS pointers"
        + (f" and {shared} has none" if shared is not None else " and GGR_SHARED_DATA_ROOT is unset")
        + "; pull them (git lfs pull) or point GGR_SHARED_DATA_ROOT at a checkout that has them")


def cache_series() -> dict[tuple[str, str], pd.Series]:
    """Wait-1 strategy series per (portfolio, capital) from the shipped cache."""
    if not (ROOT / "data" / "processed" / "replication" / "vol_common" / "cohorts").exists():
        rep.CACHE_ROOT_OVERRIDE = shared_replication() / "vol_common"
    cohorts = rep.cohort_months((1963, 7), (2002, 12))
    monthly, _ = rep.load_summaries(cohorts, "vol_common")
    t1 = monthly[(monthly["table"] == "t1") & (monthly["wait"] == 1)]
    end_ts = pd.Timestamp("2002-12-31")
    out = {}
    for (pname, capital), frame in t1.groupby(["portfolio", "capital"], sort=False):
        if capital in ("employed", "committed", "long_book", "short_book"):
            out[(pname, capital)] = rep._strategy_series(frame, end_ts)
    return out


def window(series: pd.Series, name: str) -> pd.Series:
    lo, hi = WINDOWS[name]
    return series[(series.index >= lo) & (series.index <= hi)]


def alpha_t(y: pd.Series, factors: pd.DataFrame, lags: int) -> tuple[float, float]:
    coef = factor_regression(y, factors[FACTORS])
    # the Newey-West sum with no lags is the heteroskedasticity-robust t, so 0 needs no branch
    t = factor_tstats(y, factors[FACTORS], lags=lags)
    return float(coef["intercept"]), float(t["intercept"])


def run() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    series = cache_series()
    fdir = french_dir()
    base = load_factors(fdir)
    losers = load_losers_only(fdir)
    factor_sets = {
        "losers-only (shipped)": base.drop(columns="reversal").join(losers, how="inner"),
        "ST_Rev (French, unscored)": base,
    }
    rf = base["rf"]

    rows16, rows24, rows9 = [], [], []
    for pname in PORTFOLIOS:
        long_ = series[(pname, "long_book")]
        short = series[(pname, "short_book")]
        pair = series[(pname, "employed")]
        for fname, factors in factor_sets.items():
            for wname in ("full 1963-07..2002-12", "to 1998-12", "pre-1989", "post-1988"):
                for lags in LAGS:
                    la, lt = alpha_t((window(long_, wname) - rf).dropna(), factors, lags)
                    sa, st = alpha_t((window(short, wname) - rf).dropna(), factors, lags)
                    # the pair is self-financing, so its series is already an excess return
                    # (Table 4 note); the books are long-only and are taken over the bill
                    pa, pt = alpha_t(window(pair, wname).dropna(), factors, lags)
                    rows16.append({
                        "portfolio": pname, "reversal": fname, "window": wname, "lags": lags,
                        "long_alpha_bp": 1e4 * la, "long_t": lt,
                        "short_alpha_bp": 1e4 * sa, "short_t": st,
                        "pair_alpha_bp": 1e4 * pa, "pair_t": pt,
                        "short_share": (-sa) / (la - sa) if (la - sa) != 0 else np.nan,
                    })
            for wname in ("post-1988", "post-1988, to 1998-12"):
                for lags in LAGS:
                    pa, pt = alpha_t(window(pair, wname).dropna(), factors, lags)
                    rows24.append({"portfolio": pname, "reversal": fname, "window": wname,
                                   "lags": lags, "alpha_bp": 1e4 * pa, "t": pt})
        for wname in ("full 1963-07..2002-12", "to 1998-12"):
            x = window(pair, wname)
            for lags in LAGS:
                stats = summary_stats(x, nw_lags=lags)
                m, se = float(stats["mean"]), float(stats["nw_se"])
                gross = 1e4 * ((1 + m) ** 6 - 1)
                for cost in COSTS_BP:
                    net = gross - cost
                    rows9.append({"portfolio": pname, "window": wname, "lags": lags,
                                  "cost_bp": cost, "mean_bp": 1e4 * m, "nw_se_bp": 1e4 * se,
                                  "gross_6m_bp": gross, "net_6m_bp": net,
                                  "t_net": (net / 6) / (1e4 * se)})
    return pd.DataFrame(rows16), pd.DataFrame(rows24), pd.DataFrame(rows9)


def _md(frame: pd.DataFrame, cols: list[str], fmt: dict[str, str]) -> str:
    head = "| " + " | ".join(cols) + " |\n|" + "---|" * len(cols) + "\n"
    body = ""
    for _, r in frame.iterrows():
        body += "| " + " | ".join(fmt.get(c, "{}").format(r[c]) for c in cols) + " |\n"
    return head + body


def report(t16: pd.DataFrame, t24: pd.DataFrame, t9: pd.DataFrame) -> str:
    out = ["# Claims 9, 16 and 24: how far the borderline t-statistics move under the open readings",
           "",
           ("Generated by `scripts/experiments/claim_sensitivity.py` from the shipped cohort cache "
           "(wait one day, the long and short books and the fully invested series of each portfolio) "
           "and French's factors. Nothing is rebuilt. Readings varied: the reversal factor (the losers-only series "
           "the paper's Table 8 implies, shipped since REVIEW_NOTES 61; or French's ST_Rev, "
           "the text's stated definition, printed unscored), the Newey-West lag count (0, 6 as the paper states, 12) and the "
           "sample window. The paper's values are in the header of each block."), ""]

    out += ["## Claim 16: the long book's alpha is insignificant for the top 5 and top 20", "",
            ("Paper (Table 7): long alpha 10 bp (t 0.47) and 24 bp (t 1.27); short-book alpha "
            "-44 bp (t -2.74) and -52 bp (t -3.35); the short book's share of the pair alpha "
            "0.81 and 0.68. Ours, the long book's alpha and t under every reading:"), ""]
    sub = t16[t16["portfolio"].isin(("top5", "top20"))]
    out.append(_md(sub, ["portfolio", "reversal", "window", "lags", "long_alpha_bp", "long_t",
                         "short_alpha_bp", "short_t", "short_share"],
                   {"long_alpha_bp": "{:.0f}", "long_t": "{:.2f}", "short_alpha_bp": "{:.0f}",
                    "short_t": "{:.2f}", "short_share": "{:.2f}"}))
    top20 = sub[sub["portfolio"] == "top20"].assign(insig=lambda d: d["long_t"].abs() < 1.96)
    sig = top20[top20["insig"]]
    wins = (("full sample", "full 1963-07..2002-12"), ("to 1998-12", "to 1998-12"),
            ("pre-1989", "pre-1989"), ("post-1988", "post-1988"))
    split = ", ".join(
        f"{name} {int(top20[top20['window'] == w]['insig'].sum())}"
        f" of {int((top20['window'] == w).sum())}" for name, w in wins)
    full_t = top20[top20["window"] == "full 1963-07..2002-12"]["long_t"].abs()
    out += ["", (f"Readings under which the top-20 long alpha is insignificant (|t| < 1.96): "
            f"{len(sig)} of {len(top20)}, split as {split}. Table 7's claim is a full-sample "
            f"statement (|t| {full_t.min():.2f} to {full_t.max():.2f} there), so the insensitive "
            f"readings are window redefinitions rather than another estimator of the same claim. "
            f"The {len(sig)}: "
            + ("; ".join(f"{r.reversal}, {r.window}, {r.lags} lags (t {r.long_t:.2f})"
                         for r in sig.itertuples()) if len(sig) else "none")), ""]
    out += ["All four portfolios, the paper's window and lag count (six), both reversal series:", ""]
    full6 = t16[(t16["window"] == "full 1963-07..2002-12") & (t16["lags"] == 6)]
    out.append(_md(full6, ["portfolio", "reversal", "long_alpha_bp", "long_t", "short_alpha_bp",
                           "short_t", "pair_alpha_bp", "pair_t", "short_share"],
                   {"long_alpha_bp": "{:.0f}", "long_t": "{:.2f}", "short_alpha_bp": "{:.0f}",
                    "short_t": "{:.2f}", "pair_alpha_bp": "{:.0f}", "pair_t": "{:.2f}",
                    "short_share": "{:.2f}"}))

    out += ["", "## Claim 24: risk-adjusted returns persist after 1988", "",
            "Paper (Table 8 Panel B): alpha 34 / 42 / 36 / -7 bp, t 2.12 / 3.77 / 3.01 / -0.56. Ours:", ""]
    out.append(_md(t24, ["portfolio", "reversal", "window", "lags", "alpha_bp", "t"],
                   {"alpha_bp": "{:.0f}", "t": "{:.2f}"}))
    top5 = t24[t24["portfolio"] == "top5"]
    out += ["", (f"Top-5 readings with t above 1.96: {int((top5['t'] > 1.96).sum())} of {len(top5)}; "
            f"range of t {top5['t'].min():.2f} to {top5['t'].max():.2f}."), ""]

    out += ["## Claim 9: net profits of 113-225 bp per six months are significant", "",
            ("Paper: gross (1 + mean)^6 - 1 of 455 / 549 / 487 / 437 bp, net of 324 bp (two round "
            "trips at 162 bp) 131 / 225 / 163 / 113 bp; read against the Newey-West standard "
            "error of the monthly mean, t about 1.8 / 3.9 / 3.2 / 2.1 (CLAIMS.md). Ours, with the "
            "paper's cost and with our own measured cost (297 bp, the top-20 drop from no wait to "
            "one-day wait over six months):"), ""]
    out.append(_md(t9, ["portfolio", "window", "lags", "cost_bp", "mean_bp", "nw_se_bp",
                        "gross_6m_bp", "net_6m_bp", "t_net"],
                   {"cost_bp": "{:.0f}", "mean_bp": "{:.1f}", "nw_se_bp": "{:.1f}",
                    "gross_6m_bp": "{:.0f}", "net_6m_bp": "{:.0f}", "t_net": "{:.2f}"}))
    alln = t9[t9["portfolio"] == "all"]
    out += ["", (f"All-pairs net t: {alln['t_net'].min():.2f} to {alln['t_net'].max():.2f} across the "
            f"{len(alln)} readings; above 1.96 in {int((alln['t_net'] > 1.96).sum())}."), ""]
    return "\n".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", default=str(ROOT / "report" / "replication" / "claims"
                                                 / "CLAIM_SENSITIVITY.md"))
    parser.add_argument("--csv", default=str(ROOT / "report" / "replication" / "claims"
                                              / "claim_sensitivity.csv"))
    args = parser.parse_args()
    t16, t24, t9 = run()
    text = report(t16, t24, t9)
    Path(args.report).write_text(text)
    pd.concat([t16.assign(claim=16), t24.assign(claim=24), t9.assign(claim=9)],
              ignore_index=True).to_csv(args.csv, index=False)
    print(text)


if __name__ == "__main__":
    main()
