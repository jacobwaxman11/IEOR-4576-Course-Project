"""E5: regime-based choice of E2 selection method per cohort.

Selects one of the eight E2 pair-selection / trading rules at each cohort's formation end
using strictly causal market-regime information and completed past cohort returns from E2's
runner cache.  No new trading simulation is run.

Regimes
-------
At each cohort's formation end (the calendar month before its first trading month), two
binary splits define four market regimes:

* **Volatility:** trailing 12-month annualised market volatility
  (:func:`project.extension.ml_features.market_regime`) strictly above (``high_vol``) versus
  at or below (``low_vol``) the median of all strictly earlier cohorts' formation-end values.
* **Trend:** trailing 12-month compounded market excess return from
  :func:`project.extension.ml_features.monthly_factors` non-negative (``up``) versus negative
  (``down``).

Crossing the two splits yields ``low_vol_up``, ``low_vol_down``, ``high_vol_up`` and
``high_vol_down``.

Method choice
-------------
For cohort ``c`` in regime ``R``:

1. Identify past cohorts ``p`` also assigned to regime ``R`` whose six-month trading windows
   have completely finished by ``c``'s formation end (``month_index(p) <= month_index(c) - 6``).
2. Until at least ``min_past_cohorts`` (24) such completed cohorts exist in ``R``, fall back
   to ``distance``.
3. Otherwise score each of the eight E2 methods by its mean monthly return on ``top20``,
   ``committed`` capital, ``wait=1`` across those eligible past cohorts (ties broken by E2
   method order, with ``distance`` first) and pick the highest-scoring method.
4. Apply the chosen method's cached cohort returns across all four portfolios (``top5``,
   ``top20``, ``101-120``, ``all``), both waits (0 and 1), and both capital bases
   (``committed`` and ``employed``), then overlap-average with
   :func:`project.extension.runner.aggregate` under ``method = "regime_choice"``.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from project.evaluation import summary_stats
from project.extension import cache_dir, ext_config, manifest, newey_west_lags, results_dir, runner
from project.extension.ml_features import (
    market_regime,
    month_index,
    month_of,
    monthly_factors,
)
from project.extension.selection import METHODS as E2_METHODS
from project.extension.selection import plot_cumulative

EXPERIMENT = "e5"
METHOD_NAME = "regime_choice"
FALLBACK_METHOD = "distance"
#: E5's rule uses past completed cohorts only, but the experiment was added after E2's test
#: results were already reported on ``main`` and draws from all eight E2 rules (including the
#: three post-test E2 additions).
ADDED_AFTER_TEST = True
REGIMES: tuple[str, ...] = (
    "low_vol_up",
    "low_vol_down",
    "high_vol_up",
    "high_vol_down",
)
COHORT_FILES: tuple[str, ...] = (
    "pairs.parquet",
    "w0_trades.parquet",
    "w1_trades.parquet",
    "monthly.parquet",
    "summary.json",
)


def _formation_end_timestamp(cohort: tuple[int, int]) -> pd.Timestamp:
    prev = runner.shift_month(cohort, -1)
    return pd.Period(year=prev[0], month=prev[1], freq="M").to_timestamp(how="end").normalize()


def trailing_market_return_12m(
    cohort: tuple[int, int],
    factors: pd.DataFrame | None = None,
) -> float:
    """Compounded 12-month market excess return up to ``cohort``'s formation end."""
    data = monthly_factors() if factors is None else factors
    end_idx = month_index(cohort) - 1
    months = pd.PeriodIndex([
        pd.Period(year=month_of(idx)[0], month=month_of(idx)[1], freq="M")
        for idx in range(end_idx - 11, end_idx + 1)
    ]).to_timestamp(how="end").normalize()
    # Restrict strictly to formation end so future rows in ``data`` can never be read.
    cutoff = months[-1]
    causal = data.loc[data.index <= cutoff]
    mkt = causal["market"].reindex(months).dropna()
    if len(mkt) < 3:
        return float("nan")
    return float(np.prod(1.0 + mkt.to_numpy(dtype=float)) - 1.0)


def classify_cohorts(
    cohorts: Sequence[tuple[int, int]],
    factors: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Assign each cohort in ``cohorts`` its causal formation-end volatility/trend regime."""
    data = monthly_factors() if factors is None else factors
    rows: list[dict[str, Any]] = []
    earlier_vols: list[float] = []

    for year, month in cohorts:
        cohort = (int(year), int(month))
        label = runner.month_label(cohort)
        form_end_month = runner.shift_month(cohort, -1)
        form_end_ts = _formation_end_timestamp(cohort)
        causal_factors = data.loc[data.index <= form_end_ts]

        reg_info = market_regime(cohort, causal_factors)
        vol = float(reg_info["market_vol_12m"])
        ret_12m = trailing_market_return_12m(cohort, causal_factors)

        vol_median = float(np.median(earlier_vols)) if earlier_vols else vol
        vol_regime = (
            "high_vol"
            if (np.isfinite(vol) and np.isfinite(vol_median) and vol > vol_median)
            else "low_vol"
        )
        trend_regime = "up" if (np.isfinite(ret_12m) and ret_12m >= 0.0) else "down"
        regime_label = f"{vol_regime}_{trend_regime}"

        rows.append({
            "cohort": label,
            "formation_end": runner.month_label(form_end_month),
            "market_vol_12m": vol,
            "vol_median": vol_median,
            "vol_regime": vol_regime,
            "market_ret_12m": ret_12m,
            "trend_regime": trend_regime,
            "regime": regime_label,
        })
        if np.isfinite(vol):
            earlier_vols.append(vol)

    return pd.DataFrame(rows)


def select_methods(
    e2_rows: pd.DataFrame,
    cohorts: Sequence[tuple[int, int]],
    *,
    factors: pd.DataFrame | None = None,
    methods: Sequence[str] = E2_METHODS,
    min_past_cohorts: int = 24,
    trading_months: int = 6,
    fallback_method: str = FALLBACK_METHOD,
    scoring_portfolio: str = "top20",
    scoring_capital: str = "committed",
    scoring_wait: int = 1,
) -> pd.DataFrame:
    """Choose one E2 method per cohort using strictly completed same-regime past cohorts."""
    cohort_list = [(int(y), int(m)) for y, m in cohorts]
    regimes_df = classify_cohorts(cohort_list, factors=factors)
    method_order = [str(m) for m in methods]
    if fallback_method not in method_order:
        raise ValueError(f"fallback_method {fallback_method!r} not in methods {method_order}")

    scoring_slice = e2_rows[
        (e2_rows["wait"].astype(int) == int(scoring_wait))
        & (e2_rows["portfolio"].astype(str) == str(scoring_portfolio))
        & (e2_rows["capital"].astype(str) == str(scoring_capital))
    ].copy()
    if len(scoring_slice):
        scoring_slice["month_end_ts"] = pd.to_datetime(scoring_slice["month_end"])
    else:
        scoring_slice["month_end_ts"] = pd.Series(dtype="datetime64[ns]")

    indices = [month_index(c) for c in cohort_list]
    labels = regimes_df["cohort"].tolist()
    regime_names = regimes_df["regime"].tolist()

    chosen_methods: list[str] = []
    eligible_counts: list[int] = []
    fallbacks: list[bool] = []
    chosen_scores: list[float] = []

    for i, cohort in enumerate(cohort_list):
        cur_idx = indices[i]
        cur_regime = regime_names[i]
        cutoff_ts = _formation_end_timestamp(cohort)

        eligible = [
            labels[j]
            for j in range(i)
            if regime_names[j] == cur_regime and indices[j] <= cur_idx - int(trading_months)
        ]
        n_eligible = len(eligible)
        eligible_counts.append(n_eligible)

        if n_eligible < int(min_past_cohorts):
            chosen_methods.append(fallback_method)
            fallbacks.append(True)
            chosen_scores.append(float("nan"))
            continue

        eligible_set = set(eligible)
        past = scoring_slice[
            scoring_slice["cohort"].isin(eligible_set)
            & (scoring_slice["month_end_ts"] <= cutoff_ts)
        ]
        means_by_method = past.groupby("method")["monthly_return"].mean()

        best_method = fallback_method
        best_score = -np.inf
        for candidate in method_order:
            val = float(means_by_method.get(candidate, np.nan))
            if np.isfinite(val) and val > best_score:
                best_score = val
                best_method = candidate

        if not np.isfinite(best_score):
            chosen_methods.append(fallback_method)
            fallbacks.append(True)
            chosen_scores.append(float("nan"))
        else:
            chosen_methods.append(best_method)
            fallbacks.append(False)
            chosen_scores.append(best_score)

    out = regimes_df.copy()
    out["eligible_past_cohorts"] = eligible_counts
    out["fallback"] = fallbacks
    out["chosen_method"] = chosen_methods
    out["chosen_past_mean"] = chosen_scores
    return out


def apply_cohort_choices(
    e2_rows: pd.DataFrame,
    choices: pd.DataFrame,
    *,
    end_month,
    method_name: str = METHOD_NAME,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Select each cohort's chosen E2 rows across all portfolios/waits/capitals and aggregate."""
    if e2_rows.empty or choices.empty:
        empty = runner.aggregate(e2_rows.iloc[0:0], end_month=end_month)
        return e2_rows.iloc[0:0].copy(), empty

    mapping = choices[["cohort", "chosen_method"]].rename(columns={"chosen_method": "method"})
    selected = e2_rows.merge(mapping, on=["cohort", "method"], how="inner").copy()
    selected["method"] = str(method_name)
    aggregated = runner.aggregate(selected, end_month=end_month)
    return selected, aggregated


def materialize_cohort_links(
    choices: pd.DataFrame,
    e2_root: Path,
    out_root: Path,
) -> Path:
    """Link each cohort's chosen E2 directory into ``out_root`` for ``costs`` / ``compare``."""
    out_root = Path(out_root)
    out_root.mkdir(parents=True, exist_ok=True)
    wanted_cohorts = set(choices["cohort"].astype(str))
    for existing in list(out_root.iterdir()):
        if existing.name not in wanted_cohorts and existing.is_dir():
            shutil.rmtree(existing)

    for row in choices.itertuples(index=False):
        label = str(row.cohort)
        chosen = str(row.chosen_method)
        src_dir = Path(e2_root) / chosen / label
        dst_dir = out_root / label
        dst_dir.mkdir(parents=True, exist_ok=True)
        for filename in COHORT_FILES:
            src_file = src_dir / filename
            if not src_file.exists():
                continue
            dst_link = dst_dir / filename
            if dst_link.is_symlink() or dst_link.exists():
                dst_link.unlink()
            dst_link.symlink_to(src_file.resolve())
    return out_root


# --------------------------------------------------------------------------------------
# Reporting tables
# --------------------------------------------------------------------------------------
def _split_of_cohort(label: str, splits: Mapping[str, Any]) -> str:
    for name, bounds in splits.items():
        if str(bounds[0]) <= label <= str(bounds[1]):
            return str(name)
    return "other"


def choice_frequencies_table(
    choices: pd.DataFrame,
    splits: Mapping[str, Any],
    methods: Sequence[str] = E2_METHODS,
) -> pd.DataFrame:
    """Counts and shares of chosen methods by ``(split, regime, method)``."""
    tagged = choices.copy()
    tagged["split"] = [
        _split_of_cohort(str(c), splits) for c in tagged["cohort"].to_numpy()
    ]
    rows: list[dict[str, Any]] = []
    split_keys = [*splits.keys(), "all"]
    regime_keys = [*REGIMES, "all"]

    for split_key in split_keys:
        sub_s = tagged if split_key == "all" else tagged[tagged["split"] == split_key]
        for reg_key in regime_keys:
            sub = sub_s if reg_key == "all" else sub_s[sub_s["regime"] == reg_key]
            total = len(sub)
            counts = sub["chosen_method"].value_counts()
            for method in methods:
                cnt = int(counts.get(method, 0))
                rows.append({
                    "split": split_key,
                    "regime": reg_key,
                    "method": str(method),
                    "cohorts": cnt,
                    "total_regime_cohorts": total,
                    "share": cnt / total if total > 0 else float("nan"),
                })
    return pd.DataFrame(rows)


def performance_by_regime_table(
    e2_rows: pd.DataFrame,
    selected_rows: pd.DataFrame,
    choices: pd.DataFrame,
    splits: Mapping[str, Any],
    *,
    end_month,
    portfolio: str = "top20",
    wait: int = 1,
    methods: Sequence[str] = E2_METHODS,
) -> pd.DataFrame:
    """Realised per-regime performance of every E2 method and ``regime_choice``."""
    end_ts = pd.Timestamp(runner.month_end(runner.as_month(end_month)))
    all_rows = pd.concat([e2_rows, selected_rows], ignore_index=True)
    sub = all_rows[
        (all_rows["wait"].astype(int) == int(wait))
        & (all_rows["portfolio"].astype(str) == str(portfolio))
        & (pd.to_datetime(all_rows["month_end"]) <= end_ts)
    ].copy()

    cohort_meta = choices[["cohort", "regime"]].copy()
    cohort_meta["split"] = [
        _split_of_cohort(str(c), splits) for c in cohort_meta["cohort"].to_numpy()
    ]
    sub = sub.merge(cohort_meta, on="cohort", how="inner")

    all_methods = [*methods, METHOD_NAME]
    out: list[dict[str, Any]] = []
    for split_key in [*splits.keys(), "all"]:
        meta_s = cohort_meta if split_key == "all" else cohort_meta[cohort_meta["split"] == split_key]
        sub_s = sub if split_key == "all" else sub[sub["split"] == split_key]
        for regime_key in REGIMES:
            n_regime_cohorts = int((meta_s["regime"] == regime_key).sum())
            reg_rows = sub_s[sub_s["regime"] == regime_key]
            for method in all_methods:
                m_rows = reg_rows[reg_rows["method"] == method]
                rec: dict[str, Any] = {
                    "split": split_key,
                    "regime": regime_key,
                    "method": str(method),
                    "regime_cohorts": n_regime_cohorts,
                    "active_cohorts": int(m_rows["cohort"].nunique()) if len(m_rows) else 0,
                }
                for capital in ("committed", "employed"):
                    cap_rows = m_rows[m_rows["capital"] == capital]
                    vals = cap_rows["monthly_return"].dropna().to_numpy(dtype=float)
                    rec[f"cohort_months_{capital}"] = int(vals.size)
                    if vals.size == 0:
                        rec[f"mean_{capital}"] = float("nan")
                        rec[f"sharpe_{capital}"] = float("nan")
                    else:
                        mean_v = float(vals.mean())
                        sd_v = float(vals.std(ddof=1)) if vals.size > 1 else float("nan")
                        rec[f"mean_{capital}"] = mean_v
                        rec[f"sharpe_{capital}"] = (
                            mean_v / sd_v * np.sqrt(12.0)
                            if (np.isfinite(sd_v) and sd_v > 0.0)
                            else float("nan")
                        )
                out.append(rec)
    return pd.DataFrame(out)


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


def _sharpe(series: pd.Series) -> float:
    vals = series.dropna()
    if len(vals) < 2:
        return float("nan")
    sd = float(vals.std(ddof=1))
    if not np.isfinite(sd) or sd <= 0.0:
        return float("nan")
    return float(vals.mean()) / sd * np.sqrt(12.0)


def comparison_vs_fixed_table(
    e5_monthly: pd.DataFrame,
    e2_monthly: pd.DataFrame,
    splits: Mapping[str, Any],
    *,
    nw_lags: int = 6,
    wait: int = 1,
    portfolio: str = "top20",
    methods: Sequence[str] = E2_METHODS,
) -> pd.DataFrame:
    """Compare ``regime_choice`` against every fixed E2 method per split."""
    combined = pd.concat([e5_monthly, e2_monthly], ignore_index=True)
    rows: list[dict[str, Any]] = []

    for split_name, bounds in splits.items():
        low, high = str(bounds[0]), str(bounds[1])
        # Identify best fixed E2 method in this split on committed mean for flagging.
        best_fixed = None
        best_fixed_mean = -np.inf
        for m in methods:
            s_m = _series(combined, str(m), wait, portfolio, "committed")
            s_m = s_m[(s_m.index.strftime("%Y-%m") >= low) & (s_m.index.strftime("%Y-%m") <= high)]
            if len(s_m) and float(s_m.mean()) > best_fixed_mean:
                best_fixed_mean = float(s_m.mean())
                best_fixed = str(m)

        for comparator in methods:
            comp = str(comparator)
            rec: dict[str, Any] = {
                "method": METHOD_NAME,
                "comparator": comp,
                "is_best_fixed_committed": comp == best_fixed,
                "split": str(split_name),
                "portfolio": portfolio,
                "wait": int(wait),
            }
            for capital in ("committed", "employed"):
                left = _series(combined, METHOD_NAME, wait, portfolio, capital)
                right = _series(combined, comp, wait, portfolio, capital)
                joined = pd.concat([left, right], axis=1, join="inner").dropna()
                keys = joined.index.strftime("%Y-%m")
                joined = joined[(keys >= low) & (keys <= high)]
                rec["months"] = len(joined)
                if joined.empty:
                    rec[f"regime_mean_{capital}"] = float("nan")
                    rec[f"regime_nw_t_{capital}"] = float("nan")
                    rec[f"regime_sharpe_{capital}"] = float("nan")
                    rec[f"fixed_mean_{capital}"] = float("nan")
                    rec[f"fixed_nw_t_{capital}"] = float("nan")
                    rec[f"fixed_sharpe_{capital}"] = float("nan")
                    rec[f"mean_diff_{capital}"] = float("nan")
                    rec[f"nw_t_diff_{capital}"] = float("nan")
                else:
                    s_reg = joined.iloc[:, 0]
                    s_fix = joined.iloc[:, 1]
                    diff = s_reg - s_fix
                    st_reg = summary_stats(s_reg, nw_lags=nw_lags)
                    st_fix = summary_stats(s_fix, nw_lags=nw_lags)
                    st_dif = summary_stats(diff, nw_lags=nw_lags)
                    rec[f"regime_mean_{capital}"] = float(st_reg["mean"])
                    rec[f"regime_nw_t_{capital}"] = float(st_reg["t_stat"])
                    rec[f"regime_sharpe_{capital}"] = _sharpe(s_reg)
                    rec[f"fixed_mean_{capital}"] = float(st_fix["mean"])
                    rec[f"fixed_nw_t_{capital}"] = float(st_fix["t_stat"])
                    rec[f"fixed_sharpe_{capital}"] = _sharpe(s_fix)
                    rec[f"mean_diff_{capital}"] = float(st_dif["mean"])
                    rec[f"nw_t_diff_{capital}"] = float(st_dif["t_stat"])
                rec[f"net_s3_mean_diff_{capital}"] = float("nan")
                rec[f"net_s3_nw_t_diff_{capital}"] = float("nan")
            rows.append(rec)
    return pd.DataFrame(rows)


def _costs_s3_series(frame: pd.DataFrame, wait: int, portfolio: str, capital: str) -> pd.Series:
    part = frame
    if "scenario" in part.columns:
        part = part[part["scenario"].astype(str) == "S3"]
    if "wait" in part.columns:
        part = part[part["wait"].astype(int) == int(wait)]
    if "portfolio" in part.columns:
        part = part[part["portfolio"].astype(str) == str(portfolio)]
    if "capital" in part.columns:
        part = part[part["capital"].astype(str) == str(capital)]
    if part.empty:
        return pd.Series(dtype=float)
    return pd.Series(
        part["monthly_return"].to_numpy(dtype=float),
        index=pd.DatetimeIndex(part["month_end"]),
    ).sort_index()


def attach_net_s3_diffs(
    comp: pd.DataFrame,
    e5_costs: pd.DataFrame | None,
    e2_costs: Mapping[str, pd.DataFrame],
    splits: Mapping[str, Any],
    *,
    nw_lags: int = 6,
) -> pd.DataFrame:
    """Populate paired ``net_s3_{mean,nw_t}_diff_{committed,employed}`` columns when cost series exist."""
    out = comp.copy()
    for col in (
        "net_s3_mean_diff_committed",
        "net_s3_nw_t_diff_committed",
        "net_s3_mean_diff_employed",
        "net_s3_nw_t_diff_employed",
    ):
        if col not in out.columns:
            out[col] = float("nan")
    if e5_costs is None or e5_costs.empty or not e2_costs:
        return out

    for idx, row in out.iterrows():
        split_name = str(row["split"])
        if split_name not in splits:
            continue
        comparator = str(row["comparator"])
        right_frame = e2_costs.get(comparator)
        if right_frame is None or right_frame.empty:
            continue
        low, high = str(splits[split_name][0]), str(splits[split_name][1])
        wait = int(row["wait"])
        portfolio = str(row["portfolio"])
        for capital in ("committed", "employed"):
            left = _costs_s3_series(e5_costs, wait, portfolio, capital)
            right = _costs_s3_series(right_frame, wait, portfolio, capital)
            joined = pd.concat([left, right], axis=1, join="inner").dropna()
            if joined.empty:
                continue
            keys = joined.index.strftime("%Y-%m")
            joined = joined[(keys >= low) & (keys <= high)]
            if joined.empty:
                continue
            st_dif = summary_stats(joined.iloc[:, 0] - joined.iloc[:, 1], nw_lags=nw_lags)
            out.at[idx, f"net_s3_mean_diff_{capital}"] = float(st_dif["mean"])
            out.at[idx, f"net_s3_nw_t_diff_{capital}"] = float(st_dif["t_stat"])
    return out


def write_configs_tried(
    path: Path,
    cfg: Mapping[str, Any],
    methods: Sequence[str],
) -> pd.DataFrame:
    """Log E5's fixed causal rule and its ``added_after_test`` disclosure."""
    post_test_note = (
        "rule uses past completed cohorts only; E5 was added after E2's test results were "
        "reported on main and selects from all eight E2 rules (including post-test additions)"
    )
    rows = [
        {
            "method": METHOD_NAME,
            "parameter": "min_past_cohorts",
            "value": int(cfg.get("min_past_cohorts", 24)),
            "chosen_on": "config",
            "added_after_test": ADDED_AFTER_TEST,
            "note": post_test_note,
        },
        {
            "method": METHOD_NAME,
            "parameter": "trading_months",
            "value": int(cfg.get("trading_months", 6)),
            "chosen_on": "paper",
            "added_after_test": ADDED_AFTER_TEST,
            "note": "six-month trading window must complete by formation end",
        },
        {
            "method": METHOD_NAME,
            "parameter": "fallback_method",
            "value": str(cfg.get("fallback_method", FALLBACK_METHOD)),
            "chosen_on": "config",
            "added_after_test": ADDED_AFTER_TEST,
            "note": "used until min_past_cohorts completed cohorts accumulate in the regime",
        },
        {
            "method": METHOD_NAME,
            "parameter": "scoring_metric",
            "value": (
                f"{cfg.get('scoring_portfolio', 'top20')}_"
                f"{cfg.get('scoring_capital', 'committed')}_"
                f"w{int(cfg.get('scoring_wait', 1))}_mean"
            ),
            "chosen_on": "config",
            "added_after_test": ADDED_AFTER_TEST,
            "note": post_test_note,
        },
        {
            "method": METHOD_NAME,
            "parameter": "candidate_methods",
            "value": ",".join(str(m) for m in methods),
            "chosen_on": "config",
            "added_after_test": ADDED_AFTER_TEST,
            "note": post_test_note,
        },
    ]
    frame = pd.DataFrame(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(path, index=False)
    return frame


E5_TABLE_FILES: tuple[str, ...] = (
    "monthly_returns.parquet",
    "configs_tried.csv",
    "cohort_choices.csv",
    "choice_frequencies.csv",
    "performance_by_regime.csv",
    "comparison_vs_fixed.csv",
)


def _e5_manifest(
    start: str,
    end: str,
    e2_cache: str,
    methods: Sequence[str],
    cfg: Mapping[str, Any],
    splits: Mapping[str, Any],
    nw_lags: int,
) -> dict[str, Any]:
    """Input fingerprint for E5's cached choices, symlinks and summary tables."""
    from project import factors

    e2_root = cache_dir("runner") / e2_cache
    input_files: list[Path] = [
        results_dir("e2", "tables") / "monthly_returns.parquet",
        *(e2_root / str(m) / "manifest.json" for m in methods),
        *(factors.FRENCH_DIR / fname for fname in factors.FACTOR_FILES),
    ]
    return manifest.build(
        "e5-regime",
        start=str(start),
        end=str(end),
        e2_cache=str(e2_cache),
        methods=[str(m) for m in methods],
        config=dict(cfg),
        splits={str(k): list(v) for k, v in splits.items()},
        nw_lags=int(nw_lags),
        inputs=manifest.files_identity(input_files),
        code=manifest.code_identity([
            "project.extension.regime",
            "project.extension.ml_features",
            "project.extension.runner",
            "project.evaluation",
        ]),
    )


def is_complete(
    start: str | None = None,
    end: str | None = None,
    *,
    e2_cache: str | None = None,
    cohorts_root: Path | None = None,
) -> bool:
    """True when E5's output tables, cohort symlinks and input manifest are all current."""
    if manifest.force_rebuild():
        return False
    section = ext_config()
    cfg = ext_config(EXPERIMENT)
    splits = section["splits"]
    start_s = str(start or splits["train"][0])
    end_s = str(end or splits["test"][1])
    e2_cache_s = str(e2_cache or cfg.get("e2_cache", "e2"))
    e2_cfg = ext_config("e2")
    methods = [str(m) for m in (cfg.get("methods") or e2_cfg.get("methods") or E2_METHODS)]
    nw_lags = newey_west_lags()

    tables = results_dir(EXPERIMENT, "tables")
    if not all((tables / name).exists() for name in E5_TABLE_FILES):
        return False
    if not (results_dir(EXPERIMENT, "figures") / "cumulative_top20.png").exists():
        return False

    c_root = Path(cohorts_root) if cohorts_root is not None else (
        cache_dir(EXPERIMENT) / "cohorts" / METHOD_NAME
    )
    for year, month in runner.cohort_months(start_s, end_s):
        if not (c_root / f"{year:04d}-{month:02d}" / "summary.json").exists():
            return False

    man_path = cache_dir(EXPERIMENT) / "manifest.json"
    wanted = _e5_manifest(start_s, end_s, e2_cache_s, methods, cfg, splits, nw_lags)
    return manifest.is_current(man_path, wanted)


def main(argv: list[str] | None = None) -> int:
    """``python scripts/04_extend.py e5 [--start YYYY-MM] [--end YYYY-MM]``."""
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(prog="04_extend.py e5", description=__doc__)
    parser.add_argument("--start", default=None, help="first cohort month YYYY-MM")
    parser.add_argument("--end", default=None, help="last cohort month YYYY-MM")
    parser.add_argument("--e2-cache", default=None, help="runner cache name for E2")
    args = parser.parse_args(argv)

    section = ext_config()
    cfg = ext_config(EXPERIMENT)
    splits = section["splits"]
    start = str(args.start or splits["train"][0])
    end = str(args.end or splits["test"][1])
    e2_cache = str(args.e2_cache or cfg.get("e2_cache", "e2"))
    e2_cfg = ext_config("e2")
    methods = [str(m) for m in (cfg.get("methods") or e2_cfg.get("methods") or E2_METHODS)]
    min_past = int(cfg.get("min_past_cohorts", 24))
    trading_months = int(cfg.get("trading_months", 6))
    fallback = str(cfg.get("fallback_method", FALLBACK_METHOD))
    scoring_portfolio = str(cfg.get("scoring_portfolio", "top20"))
    scoring_capital = str(cfg.get("scoring_capital", "committed"))
    scoring_wait = int(cfg.get("scoring_wait", 1))
    nw_lags = newey_west_lags()

    cohorts = runner.cohort_months(start, end)
    e2_rows = runner.load_monthly(e2_cache, start, end, methods)
    choices = select_methods(
        e2_rows,
        cohorts,
        methods=methods,
        min_past_cohorts=min_past,
        trading_months=trading_months,
        fallback_method=fallback,
        scoring_portfolio=scoring_portfolio,
        scoring_capital=scoring_capital,
        scoring_wait=scoring_wait,
    )
    choices["split"] = [_split_of_cohort(str(c), splits) for c in choices["cohort"].to_numpy()]

    selected_rows, e5_monthly = apply_cohort_choices(e2_rows, choices, end_month=end)
    e2_monthly = runner.aggregate(e2_rows, end_month=end)

    e2_root = cache_dir("runner") / e2_cache
    cohorts_out = cache_dir(EXPERIMENT) / "cohorts" / METHOD_NAME
    materialize_cohort_links(choices, e2_root, cohorts_out)

    tables = results_dir(EXPERIMENT, "tables")
    figures = results_dir(EXPERIMENT, "figures")
    e5_monthly.to_parquet(tables / "monthly_returns.parquet")
    choices.to_csv(tables / "cohort_choices.csv", index=False)

    freqs = choice_frequencies_table(choices, splits, methods=methods)
    freqs.to_csv(tables / "choice_frequencies.csv", index=False)

    perf = performance_by_regime_table(
        e2_rows, selected_rows, choices, splits, end_month=end, methods=methods
    )
    perf.to_csv(tables / "performance_by_regime.csv", index=False)

    comp = comparison_vs_fixed_table(
        e5_monthly, e2_monthly, splits, nw_lags=nw_lags, methods=methods
    )
    costs_tables = results_dir("costs", "tables")
    e5_costs_path = costs_tables / f"e5_{METHOD_NAME}_monthly_returns.parquet"
    if e5_costs_path.exists():
        e2_costs: dict[str, pd.DataFrame] = {}
        for m in methods:
            label = "copula" if m == "copula" else f"e2_{m}"
            p = costs_tables / f"{label}_monthly_returns.parquet"
            if p.exists():
                e2_costs[m] = pd.read_parquet(p)
        comp = attach_net_s3_diffs(
            comp, pd.read_parquet(e5_costs_path), e2_costs, splits, nw_lags=nw_lags
        )
    comp.to_csv(tables / "comparison_vs_fixed.csv", index=False)
    write_configs_tried(tables / "configs_tried.csv", cfg, methods)

    plot_cumulative(
        pd.concat([e5_monthly, e2_monthly], ignore_index=True),
        splits,
        figures / "cumulative_top20.png",
    )
    manifest.write(
        cache_dir(EXPERIMENT) / "manifest.json",
        _e5_manifest(start, end, e2_cache, methods, cfg, splits, nw_lags),
    )

    print(f"wrote E5 tables ({len(choices)} cohorts) to {tables}")
    test_freqs = freqs[(freqs["split"] == "test") & (freqs["regime"] == "all") & (freqs["cohorts"] > 0)]
    if not test_freqs.empty:
        print("E5 test-split method choices:")
        print(test_freqs.to_string(index=False))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
