"""E1: the paper's frozen rules on the new sample, 2003-01..2026-03.

Runs Gatev, Goetzmann and Rouwenhorst's (2006) trading rule -- a 12-month formation
window, minimum-distance pairs, 2-sigma entries, 6-month trading windows rolled forward
every month -- on trading months 2003-01..2026-03, and compares the result with the
replication's 1963-07..2002-12 series on the same footing (proposal sections 5 and 7).

The engine is the replication driver itself: ``scripts/03_replicate.py`` is imported
read-only, and its ``Job``/``run_jobs`` build the cohorts and its ``load_summaries``/
``aggregate`` build the strategy series, so E1 cannot run a different rule. The cohort
options are read from the shipped ``vol_common`` cache's stamp
(``<replication-root>/vol_common/cohorts/cache_meta.json``) and asserted to reproduce
that stamp exactly; nothing here restates a flag.

Cohorts 2002-08..2002-12 are rebuilt untruncated (the replication's were cut at
2002-12), so 2003-01..2003-05 average six cohorts like every later month.

Outputs (``results/extension/e1``):

* ``tables/monthly_returns.parquet`` -- 2003-01..2026-03 in the shared schema.
* ``tables/table1_periods.csv``, ``tables/table1_side_by_side.csv`` -- Table 1's layout
  for 1963-2002, 2003-2026 and each report period, side by side.
* ``tables/table2_periods.csv`` -- Table 2-style trading statistics, 2003-2026 beside
  the replication's 1963-2002.
* ``tables/implied_cost.csv`` -- proposal section 3's implied spread per period.
* ``tables/table4_periods.csv`` -- Table 4's five-factor regression per period.
* ``tables/coverage.csv``, ``tables/cohorts.csv`` -- cohorts averaged per month, and the
  stocks and pairs in each cohort.
* ``tables/overlap_check.csv`` -- the 2002-08..2002-12 cohorts against the shipped cache.
* ``figures/`` -- cumulative top-20 return 1963-2026, the rolling top-20/101-120
  correlation, and the mean monthly return by decade.

Usage:
    python scripts/04_extend.py e1 [--build] [--workers N] [--no-figures]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from project.evaluation import COHORT_TRADING_MONTHS, summary_stats
from project.extension import cache_dir, ext_config, load_config, results_dir
from project.factors import (
    FACTORS,
    factor_regression,
    factor_residuals,
    factor_tstats,
    load_factors,
    load_losers_only,
)
from project.paths import REPLICATION_DIR

EXPERIMENT = "e1"
UNIVERSE = "vol_common"
#: The shared monthly schema's capital conventions (the two the extension interface names).
CAPITALS = ("committed", "employed")
#: The stamp keys the driver fixes rather than derives from a flag.
_STAMP_FIXED = ("normalization", "format", "monthly_aggregation")
#: Table 1's rows, plus the Sharpe ratio and the number of months behind them.
TABLE1_METRICS = (
    "n_months", "mean", "nw_se", "t_stat", "std", "sharpe", "skew", "kurtosis",
    "share_negative", "min", "max",
)

_DRIVER = None


# --------------------------------------------------------------------------------------
# The replication driver, read-only
# --------------------------------------------------------------------------------------
def driver():
    """``project.replicate`` imported read-only: the one copy of the engine."""
    global _DRIVER
    if _DRIVER is None:
        import project.replicate

        _DRIVER = project.replicate
    return _DRIVER


def shipped_cache_root(replication_root: Path | None = None) -> Path:
    """The shipped replication tree, read-only: ``--replication-root``, else this checkout's.

    The default is ``project.paths.REPLICATION_DIR``; the Makefile passes its ``REPL``
    parameter here, and nothing is read from the environment.
    """
    return REPLICATION_DIR if replication_root is None else Path(replication_root)


def cache_root() -> Path:
    """This checkout's E1 cohort cache root (the driver's ``--cache-root``)."""
    return cache_dir(EXPERIMENT) / UNIVERSE


def cohort_root() -> Path:
    """The directory the E1 cohorts are cached in."""
    return cache_root() / "cohorts"


def shipped_stamp(replication_root: Path | None = None) -> dict:
    """The shipped ``vol_common`` cache's option stamp (``cohorts/cache_meta.json``)."""
    path = shipped_cache_root(replication_root) / UNIVERSE / "cohorts" / "cache_meta.json"
    if not path.exists():
        raise SystemExit(
            f"the shipped {UNIVERSE} cache has no stamp at {path}; point "
            "--replication-root at the replication cache root")
    return json.loads(path.read_text())


def options_from_stamp(stamp: dict) -> dict:
    """The driver's ``Job`` options that a cache stamp records.

    The stamp is the driver's own record of what a cache was built with, so reading it
    (instead of restating the command line) is what makes E1's build the shipped build.
    Keys a stamp omits are the driver's defaults.
    """
    options = {
        "continued": stamp.get("normalization", "continued") == "continued",
        "exclude_same_issuer": bool(stamp.get("exclude_same_issuer", False)),
        "max_stale_share": stamp.get("max_stale_share"),
        "telephone_sic": stamp.get("telephone_sic", "4811"),
        "trigger_sigma": stamp.get("trigger_sigma", "rms"),
        "short_weights": stamp.get("short_weights", "position"),
        "size_deciles_top": stamp.get("size_deciles_top"),
        "long_delisting_loss": bool(stamp.get("long_delisting_loss", False)),
        "delist_last_px": stamp.get("delist_last_px", "off"),
        "waste_sic": stamp.get("waste_sic", "industrials"),
        "trigger_mult": float(stamp.get("trigger_mult", 2.0)),
        "fresh_divergence": bool(stamp.get("fresh_divergence", False)),
        "demote_frozen": stamp.get("demote_frozen", "none"),
        "demote_frozen_share": float(stamp.get("demote_frozen_share", 0.90)),
    }
    unknown = sorted(set(stamp) - set(options) - set(_STAMP_FIXED))
    if unknown:
        raise SystemExit(
            "the shipped cache is stamped with options E1 does not know: "
            f"{unknown}; the frozen rule cannot be reproduced from this checkout")
    return options


def _driver_namespace(options: dict) -> argparse.Namespace:
    """The ``argparse`` view of ``options`` that the driver's ``formation_options`` reads."""
    return argparse.Namespace(
        same_issuer="exclude" if options["exclude_same_issuer"] else "allow",
        max_stale_share=options["max_stale_share"],
        size_deciles_top=options["size_deciles_top"],
        telephone_sic=options["telephone_sic"],
        trigger_sigma=options["trigger_sigma"],
        short_weights=options["short_weights"],
        long_delisting_loss=options["long_delisting_loss"],
        delist_last_px=options["delist_last_px"],
        waste_sic=options["waste_sic"],
        trigger_mult=options["trigger_mult"],
        fresh_divergence=options["fresh_divergence"],
        capital_base="book",
        demote_frozen=options["demote_frozen"],
        demote_frozen_share=options["demote_frozen_share"],
        share_classes="common",
        share_classes_file=None,
    )


def configure(replication_root: Path | None = None):
    """Point the driver at E1's cache and assert its stamp is the shipped one.

    Returns ``(driver module, options, stamp)``. The driver regenerates the shipped
    cache's stamp from the options E1 derived (``_expected_meta`` is the function its own
    ``stamp_cache`` writes with), so any difference in formation, trading or aggregation
    options stops the run instead of producing a quietly different experiment.
    """
    drv = driver()
    configured = ext_config(EXPERIMENT)
    if configured["universe"] != UNIVERSE:
        raise SystemExit(
            f"configs/config.yaml asks for universe {configured['universe']!r}; this "
            f"module's frozen cache is {UNIVERSE!r}")
    stamp = shipped_stamp(replication_root)
    options = options_from_stamp(stamp)
    drv.FORMATION_OPTIONS = drv.formation_options(_driver_namespace(options))
    want = drv._expected_meta(options["continued"])
    if want != stamp:
        raise SystemExit(
            "E1's cohort options do not reproduce the shipped cache stamp:\n"
            f"  shipped: {json.dumps(stamp, sort_keys=True)}\n"
            f"  E1     : {json.dumps(want, sort_keys=True)}")
    drv.CACHE_ROOT_OVERRIDE = cache_root()
    return drv, options, stamp


# --------------------------------------------------------------------------------------
# The sample, the build
# --------------------------------------------------------------------------------------
def first_and_last_cohort() -> tuple[tuple[int, int], tuple[int, int]]:
    """``(first_cohort, last_cohort)`` from ``extension.e1_frozen``."""
    cfg = ext_config(EXPERIMENT)
    parse = driver().parse_month
    return parse(cfg["first_cohort"]), parse(cfg["last_cohort"])


def sample_end() -> tuple[int, int]:
    """The month the trading windows are cut at (``extension.e1_frozen.end``)."""
    return driver().parse_month(ext_config(EXPERIMENT)["end"])


def cohorts() -> list[tuple[int, int]]:
    """Every cohort E1 builds, first to last."""
    start, last = first_and_last_cohort()
    return driver().cohort_months(start, last)


def build(workers: int = 4, replication_root: Path | None = None) -> int:
    """Build the E1 cohorts that are missing, with the replication engine.

    Resumable: a cohort whose ``summary.json`` already lists every wait is skipped, so a
    rerun after an interruption continues where the last one stopped. Returns the number
    of cohorts this call built.
    """
    drv, options, stamp = configure(replication_root)
    cfg = ext_config(EXPERIMENT)
    waits = tuple(int(w) for w in cfg["waits"])
    end = sample_end()
    # Writes (or checks) cohorts/cache_meta.json under E1's cache root; it refuses to
    # mix this build into a cache stamped differently, which is the guard we want.
    drv.stamp_cache(UNIVERSE, options["continued"], force=False)
    jobs = []
    for year, month in cohorts():
        if drv.cohort_cache_complete(year, month, waits, UNIVERSE):
            continue
        jobs.append(drv.Job(
            year=year, month=month, end=end, waits=waits, universe=UNIVERSE,
            continued=options["continued"], cohorts_root=str(cohort_root()),
            exclude_same_issuer=options["exclude_same_issuer"],
            max_stale_share=options["max_stale_share"],
            telephone_sic=options["telephone_sic"],
            trigger_sigma=options["trigger_sigma"],
            short_weights=options["short_weights"],
            size_deciles_top=options["size_deciles_top"],
            long_delisting_loss=options["long_delisting_loss"],
            waste_sic=options["waste_sic"], trigger_mult=options["trigger_mult"],
            fresh_divergence=options["fresh_divergence"],
            demote_frozen=options["demote_frozen"],
            demote_frozen_share=options["demote_frozen_share"],
            delist_last_px=options["delist_last_px"]))
    print(f"E1 cache {cache_root()}: {len(cohorts())} cohorts "
          f"({cohorts()[0][0]}-{cohorts()[0][1]:02d}..{cohorts()[-1][0]}-"
          f"{cohorts()[-1][1]:02d}), {len(jobs)} to build, waits={waits}, "
          f"workers={workers}", flush=True)
    if jobs:
        drv.run_jobs(jobs, workers)
    written = json.loads((cohort_root() / "cache_meta.json").read_text())
    if written != stamp:
        raise SystemExit(f"E1's cache stamp {written} differs from the shipped one {stamp}")
    return len(jobs)


def aggregate(replication_root: Path | None = None) -> dict:
    """The driver's own aggregation of the E1 cache.

    Returns the driver's ``aggregate`` output plus the inputs it read, so every table
    below is a view of one aggregation and cannot disagree with the others.
    """
    drv, options, _stamp = configure(replication_root)
    drv.verify_cache(UNIVERSE, options["continued"])
    waits = tuple(int(w) for w in ext_config(EXPERIMENT)["waits"])
    end = sample_end()
    labels = cohorts()
    missing = [f"{y}-{m:02d}" for y, m in labels
               if not drv.cohort_cache_complete(y, m, waits, UNIVERSE)]
    if missing:
        raise SystemExit(
            f"{len(missing)} E1 cohorts are missing (e.g. {', '.join(missing[:5])}); "
            "run `python scripts/04_extend.py e1 --build`")
    monthly, summaries = drv.load_summaries(labels, UNIVERSE)
    strategy, trading, composition, universe = drv.aggregate(
        monthly, summaries, waits, end, labels)
    return {
        "strategy": strategy, "trading": trading, "composition": composition,
        "universe": universe, "summaries": summaries, "labels": labels,
        "waits": waits, "end": end, "monthly": monthly,
    }


# --------------------------------------------------------------------------------------
# Windows and period slicing
# --------------------------------------------------------------------------------------
def month_end_of(text: str) -> pd.Timestamp:
    """The month-end timestamp of a ``YYYY-MM`` month."""
    return pd.Timestamp(f"{text}-01") + pd.offsets.MonthEnd(0)


def month_bounds(start: str, end: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    """First and last month-end timestamps of a ``YYYY-MM``..``YYYY-MM`` window."""
    return month_end_of(start), month_end_of(end)


def sample_windows() -> dict:
    """The replication and extension windows of ``configs/config.yaml``'s ``sample``."""
    sample = load_config()["sample"]
    return {
        "replication": (sample["replication_start"][:7], sample["replication_end"][:7]),
        "extension": (sample["extension_start"][:7], ext_config(EXPERIMENT)["end"]),
    }


def periods() -> list[tuple[str, str, str]]:
    """``(label, start, end)``: the two samples and each of ``report_periods``."""
    windows = sample_windows()
    out = [(f"{windows['replication'][0]}..{windows['replication'][1]}",
            *windows["replication"]),
           (f"{windows['extension'][0]}..{windows['extension'][1]}",
            *windows["extension"])]
    out += [(f"{start}..{end}", start, end)
            for start, end in ext_config(EXPERIMENT)["report_periods"]]
    return out


def period_source(start: str, end: str) -> str:
    """``"replication"`` or ``"e1"``: the sample a period's months come from.

    The two windows meet at the 2002-12/2003-01 splice; a period straddling it would mix
    two series, so it is refused rather than silently half-computed.
    """
    windows = sample_windows()
    if end <= windows["replication"][1]:
        return "replication"
    if start >= windows["extension"][0]:
        return "e1"
    raise SystemExit(f"period {start}..{end} straddles the 2002/2003 splice")


def period_slice(series: pd.Series, start: str, end: str) -> pd.Series:
    """The months of ``series`` inside ``start``..``end`` (both ``YYYY-MM``), NaN dropped."""
    lo, hi = month_bounds(start, end)
    return series[(series.index >= lo) & (series.index <= hi)].dropna()


def window_months(cohort: tuple[int, int], end: tuple[int, int]) -> list[pd.Timestamp]:
    """The month-ends a cohort trades: six from its first month, cut at ``end``.

    The driver's own window arithmetic (``build_cohort``): the trading window is the six
    calendar months after the formation month, truncated at the sample end.
    """
    year, month = cohort
    last = month_end_of(f"{end[0]:04d}-{end[1]:02d}")
    out = []
    for k in range(COHORT_TRADING_MONTHS):
        index = year * 12 + (month - 1) + k
        ts = pd.Timestamp(index // 12, index % 12 + 1, 1) + pd.offsets.MonthEnd(0)
        if ts > last:
            break
        out.append(ts)
    return out


def coverage(labels: list[tuple[int, int]], end: tuple[int, int]) -> pd.DataFrame:
    """Cohorts averaged in each month, and how many of them have a complete window.

    ``n_cohorts`` is what the Jegadeesh-Titman average divides by that month;
    ``n_complete`` counts the cohorts whose six-month window the sample end did not cut,
    which is the number Table 2 Panel A keeps.
    """
    total: dict[pd.Timestamp, int] = {}
    complete: dict[pd.Timestamp, int] = {}
    for cohort in labels:
        months = window_months(cohort, end)
        whole = len(months) == COHORT_TRADING_MONTHS
        for ts in months:
            total[ts] = total.get(ts, 0) + 1
            complete[ts] = complete.get(ts, 0) + int(whole)
    frame = pd.DataFrame({"month_end": sorted(total)})
    frame["n_cohorts"] = [total[ts] for ts in frame["month_end"]]
    frame["n_complete"] = [complete[ts] for ts in frame["month_end"]]
    return frame


# --------------------------------------------------------------------------------------
# Series, Table 1
# --------------------------------------------------------------------------------------
def replication_series(replication_root: Path | None = None) -> pd.DataFrame:
    """The replication's monthly series for 1963-2002, in the shared schema.

    The published ``results/replication/tables/monthly_returns.parquet`` is the file the
    task compares with; a checkout that has not run ``make benchmark`` yet gets the same
    rows rebuilt read-only from the shipped cohort cache, through the driver's own
    ``load_summaries``/``aggregate``.
    """
    drv = driver()
    published = drv.tables_dir(UNIVERSE) / "monthly_returns.parquet"
    if published.exists():
        return pd.read_parquet(published)
    print(f"note: {published} is absent; rebuilding the replication series from the "
          "shipped cache (run `make benchmark` to publish it)", file=sys.stderr)
    saved = drv.CACHE_ROOT_OVERRIDE
    try:
        drv.CACHE_ROOT_OVERRIDE = shipped_cache_root(replication_root) / UNIVERSE
        options = options_from_stamp(shipped_stamp(replication_root))
        drv.verify_cache(UNIVERSE, options["continued"])
        windows = sample_windows()
        labels = drv.cohort_months(drv.parse_month(windows["replication"][0]),
                                   drv.parse_month(windows["replication"][1]))
        monthly, summaries = drv.load_summaries(labels, UNIVERSE)
        strategy, _trading, _composition, _universe = drv.aggregate(
            monthly, summaries, (0, 1), drv.parse_month(windows["replication"][1]), labels)
    finally:
        drv.CACHE_ROOT_OVERRIDE = saved
    frames = []
    for wait in (0, 1):
        for pname in drv.PORTFOLIOS:
            for capital in CAPITALS:
                series = strategy[wait][pname][capital].dropna()
                frames.append(pd.DataFrame({
                    "wait": int(wait), "portfolio": pname, "capital": capital,
                    "month_end": pd.DatetimeIndex(series.index),
                    "monthly_return": series.to_numpy(dtype=float)}))
    return pd.concat(frames, ignore_index=True)


def series_map(replication: pd.DataFrame, strategy: dict, waits) -> dict:
    """``{(wait, portfolio, capital): (replication series, E1 series)}``.

    ``replication`` is the shipped ``monthly_returns.parquet`` and ``strategy`` the
    driver's aggregation of E1's cache; both are month-end indexed monthly returns.
    """
    out = {}
    for wait in waits:
        for pname in driver().PORTFOLIOS:
            for capital in CAPITALS:
                part = replication[(replication["wait"] == wait)
                                   & (replication["portfolio"] == pname)
                                   & (replication["capital"] == capital)]
                shipped = pd.Series(
                    part["monthly_return"].to_numpy(dtype=float),
                    index=pd.DatetimeIndex(part["month_end"])).sort_index()
                out[(wait, pname, capital)] = (shipped, strategy[wait][pname][capital])
    return out


def combined(pair: tuple[pd.Series, pd.Series]) -> pd.Series:
    """The 1963-2026 series: the replication's months, then E1's, at the 2002/2003 splice.

    E1's cache also holds 2002-08..2002-12 (the untruncated overlap cohorts, averaged over
    fewer than six cohorts there), so both sides are clipped to their own sample window
    and the splice is refused unless the two windows are exactly adjacent.
    """
    windows = sample_windows()
    rep_end = month_end_of(windows["replication"][1])
    ext_start = month_end_of(windows["extension"][0])
    shipped = pair[0].dropna()
    e1 = pair[1].dropna()
    shipped = shipped[shipped.index <= rep_end]
    e1 = e1[e1.index >= ext_start]
    if len(shipped) and len(e1) and e1.index.min() != rep_end + pd.offsets.MonthEnd(1):
        raise SystemExit(
            f"the replication ends {shipped.index.max():%Y-%m} and E1 starts "
            f"{e1.index.min():%Y-%m}: the splice is not contiguous")
    return pd.concat([shipped, e1]).sort_index()


def table1_stats(series: pd.Series) -> pd.Series:
    """Table 1's rows for one monthly series, plus the Sharpe ratio and the month count.

    The mean, its Newey-West standard error and t, the standard deviation, skew, kurtosis,
    the share of negative months and the extremes all come from
    ``project.evaluation.summary_stats`` -- the function the replication's Table 1 uses.
    """
    stats = summary_stats(series)
    std = float(stats["std"])
    stats["sharpe"] = float(stats["mean"]) / std if std else np.nan
    stats["n_months"] = int(pd.Series(series).dropna().size)
    return stats.reindex(list(TABLE1_METRICS))


def table1(replication: pd.DataFrame, strategy: dict, waits) -> pd.DataFrame:
    """Table 1's layout for every period, long form (one row per series and period)."""
    series = series_map(replication, strategy, waits)
    rows = []
    for label, start, end in periods():
        source = period_source(start, end)
        for wait in waits:
            for pname in driver().PORTFOLIOS:
                for capital in CAPITALS:
                    shipped, e1 = series[(wait, pname, capital)]
                    series_in = shipped if source == "replication" else e1
                    stats = table1_stats(period_slice(series_in, start, end))
                    rows.append({"period": label, "source": source, "wait": wait,
                                 "portfolio": pname, "capital": capital,
                                 **{k: float(v) for k, v in stats.items()}})
    return pd.DataFrame(rows)


def table1_side_by_side(long: pd.DataFrame) -> pd.DataFrame:
    """``table1`` as rows of (wait, capital, portfolio) and one column per metric-period.

    Columns read ``metric | period``, period-major, so the six periods of one metric sit
    next to each other.
    """
    keys = ["wait", "capital", "portfolio"]
    labels = list(dict.fromkeys(long["period"]))
    columns = {}
    for label in labels:
        part = long[long["period"] == label].set_index(keys)
        for metric in TABLE1_METRICS:
            columns[f"{metric} | {label}"] = part[metric]
    out = pd.DataFrame(columns).sort_index()
    out.index.names = keys
    return out


# --------------------------------------------------------------------------------------
# Table 2, the implied cost
# --------------------------------------------------------------------------------------
def selected_pairs(portfolio: str, pool: int) -> int:
    """The pairs a portfolio selects from a cohort of ``pool`` pairs.

    ``all`` takes the whole pool; the ranked portfolios take their ranks that exist,
    which is the driver's ``_resolve_ranks`` rule.
    """
    ranks = driver().PORTFOLIOS[portfolio]
    if ranks is None:
        return int(pool)
    return int(sum(1 for rank in ranks if rank <= pool))


def trading_table(labels: list[tuple[int, int]], summaries: list[dict]) -> pd.DataFrame:
    """One row per cohort and portfolio: Table 2's inputs plus the pairs never opened."""
    rows = []
    for (year, month), summary in zip(labels, summaries):
        for pname in driver().PORTFOLIOS:
            components = summary["trading"][pname]
            n_selected = selected_pairs(pname, int(summary["pairs"]))
            opened = float(components["n_opened"])
            rows.append({
                "cohort": f"{year:04d}-{month:02d}", "portfolio": pname,
                "n_selected": n_selected, "never_opened": max(n_selected - opened, 0.0),
                "share_never_opened": (max(n_selected - opened, 0.0) / n_selected
                                       if n_selected else np.nan),
                **components,
            })
    return pd.DataFrame(rows)


def _completed(frame: pd.DataFrame) -> pd.DataFrame:
    """The rows of cohorts whose six-month window the sample end did not cut."""
    return frame[~frame["censored"].astype(bool)]


def table2_row(frame: pd.DataFrame, portfolio: str) -> pd.Series:
    """Table 2 Panel A's rows for one portfolio, plus the share of pairs never opened.

    The first six rows are the driver's ``trading_stats_from_components`` over the
    completed cohorts, so they are the replication's own Table 2 arithmetic; the two
    never-opened rows average the per-cohort share and pool the counts.
    """
    part = _completed(frame[frame["portfolio"] == portfolio])
    stats = driver().trading_stats_from_components(
        part.drop(columns=["portfolio", "cohort"]).to_dict("records"), completed=False)
    never = float(part["never_opened"].sum())
    selected = float(part["n_selected"].sum())
    stats["share_never_opened"] = float(part["share_never_opened"].mean())
    stats["share_never_opened_pooled"] = never / selected if selected else np.nan
    stats["n_cohorts"] = float(len(part))
    return stats


def table2(e1_trading: pd.DataFrame, replication_trading: pd.DataFrame | None) -> pd.DataFrame:
    """Table 2-style trading statistics: E1's 2003-2026 beside the replication's 1963-2002."""
    windows = sample_windows()
    e1 = e1_trading
    e1 = e1[(e1["cohort"] >= windows["extension"][0])
            & (e1["cohort"] <= windows["extension"][1])]
    columns = {}
    for pname in driver().PORTFOLIOS:
        columns[("E1 " + "..".join(windows["extension"]), pname)] = table2_row(e1, pname)
        if replication_trading is not None:
            columns[("replication " + "..".join(windows["replication"]), pname)] = \
                table2_row(replication_trading, pname)
    frame = pd.DataFrame(columns)
    frame.columns = pd.MultiIndex.from_tuples(frame.columns, names=["sample", "portfolio"])
    frame.index.name = "statistic"
    return frame


def implied_cost(replication: pd.DataFrame, strategy: dict, waits,
                 e1_trading: pd.DataFrame,
                 replication_trading: pd.DataFrame | None) -> pd.DataFrame:
    """Proposal section 3's implied spread, per period.

    The S0 minus S1 six-month return gap divided by the round trips a pair completes in
    the period, and half of that as the implied effective spread -- the paper's own
    arithmetic (324 bp per six months over 1.96 round trips, 81 bp a side). The six-month
    gap is six times the monthly mean gap, as in the paper's 0.54% x 6.
    """
    series = series_map(replication, strategy, waits)
    rows = []
    for label, start, end in periods():
        source = period_source(start, end)
        trading = e1_trading if source == "e1" else replication_trading
        for pname in driver().PORTFOLIOS:
            if trading is None:
                round_trips = np.nan
            else:
                part = _completed(trading[(trading["portfolio"] == pname)
                                          & (trading["cohort"] >= start)
                                          & (trading["cohort"] <= end)])
                round_trips = float(part["round_trips"].mean()) if len(part) else np.nan
            for capital in CAPITALS:
                s0 = period_slice(series[(0, pname, capital)][0 if source == "replication"
                                                              else 1], start, end)
                s1 = period_slice(series[(1, pname, capital)][0 if source == "replication"
                                                              else 1], start, end)
                gap = 6.0 * (float(s0.mean()) - float(s1.mean()))
                per_trip = gap / round_trips if round_trips else np.nan
                rows.append({
                    "period": label, "source": source, "portfolio": pname,
                    "capital": capital, "n_months": int(s0.size),
                    "s0_mean": float(s0.mean()), "s1_mean": float(s1.mean()),
                    "gap_6m": gap, "round_trips": round_trips,
                    "cost_per_round_trip": per_trip,
                    "implied_spread_bp": 1e4 * per_trip / 2.0,
                })
    frame = pd.DataFrame(rows)
    frame.attrs["paper_spread_bp"] = 81.0
    return frame


# --------------------------------------------------------------------------------------
# Table 4's factor regression
# --------------------------------------------------------------------------------------
def factor_frame() -> pd.DataFrame:
    """Table 4's five-factor frame, read from French's current archives for every period.

    The set is the replication's: French's market, SMB, HML and momentum plus the
    losers-only reversal series the shipped Table 4 scores (``load_losers_only``), the
    same assignment ``03_replicate.py``'s ``scored_factors_or_none("losers_only")``
    makes. The vintage is deliberately ``current``: the 2005 archives the scored check
    reads end in 2005-08, so using them here would silently drop every later month.
    """
    factors = load_factors(vintage="current")[FACTORS]
    reversal = load_losers_only().reindex(factors.index)
    return factors.assign(reversal=reversal).dropna()


def table4(replication: pd.DataFrame, strategy: dict, waits) -> pd.DataFrame:
    """Table 4's regression of the one-day-wait employed series, per period.

    Coefficients from ``factor_regression`` and Newey-West (six-lag) t-statistics from
    ``factor_tstats`` -- the two functions the replication's Table 4 calls, in that order.
    """
    factors = factor_frame()
    series = series_map(replication, strategy, waits)
    rows = []
    for label, start, end in periods():
        source = period_source(start, end)
        for pname in driver().PORTFOLIOS:
            y = period_slice(series[(1, pname, "employed")][0 if source == "replication"
                                                            else 1], start, end)
            used = pd.concat([y.rename("y"), factors], axis=1, join="inner").dropna()
            coef = factor_regression(y, factors)
            tstat = factor_tstats(y, factors)
            row = {"period": label, "source": source, "portfolio": pname,
                   "n_months": len(used)}
            row.update({f"{k}": float(v) for k, v in coef.items()})
            row.update({f"t_{k}": float(v) for k, v in tstat.items()})
            rows.append(row)
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------------------
# The 2002-08..2002-12 equivalence proof
# --------------------------------------------------------------------------------------
def overlap_check(replication_root: Path | None = None) -> pd.DataFrame:
    """The rebuilt overlap cohorts against the shipped ones, month by month.

    For each of the five cohorts the replication cut at 2002-12, every monthly row up to
    2002-12 is compared with the shipped cohort's row for the same key. The reported
    maximum is the largest absolute difference over all rows of that capital; the pairs
    are compared too, because the two builds must have selected the same pairs.
    """
    configure(replication_root)
    replication_end = sample_windows()["replication"][1]
    cutoff = month_end_of(replication_end)
    shipped_dir = shipped_cache_root(replication_root) / UNIVERSE / "cohorts"
    e1_dir = cohort_root()
    rows = []
    for year, month in cohorts():
        name = f"{year:04d}-{month:02d}"
        if name > replication_end:
            break
        shipped_path = shipped_dir / name / "monthly.parquet"
        e1_path = e1_dir / name / "monthly.parquet"
        if not shipped_path.exists():
            raise SystemExit(f"the shipped cache has no cohort {name}")
        keys = ["table", "sector", "wait", "portfolio", "capital", "month_end"]
        shipped = pd.read_parquet(shipped_path)
        rebuilt = pd.read_parquet(e1_path)
        shipped = shipped[shipped["month_end"] <= cutoff].sort_values(keys)
        rebuilt = rebuilt[rebuilt["month_end"] <= cutoff].sort_values(keys)
        if not shipped[keys].reset_index(drop=True).equals(
                rebuilt[keys].reset_index(drop=True)):
            raise SystemExit(f"cohort {name}: the rebuilt rows have different keys")
        diff = (rebuilt["ret"].to_numpy(float) - shipped["ret"].to_numpy(float))
        pairs_equal = pd.read_parquet(shipped_dir / name / "pairs.parquet").equals(
            pd.read_parquet(e1_dir / name / "pairs.parquet"))
        for capital, part in shipped.assign(diff=np.abs(diff)).groupby("capital"):
            rows.append({
                "cohort": name, "capital": capital, "rows": len(part),
                "max_abs_diff": float(part["diff"].max()),
                "pairs_identical": bool(pairs_equal),
            })
    return pd.DataFrame(rows)


def _shipped_table(name: str, header=0) -> pd.DataFrame | None:
    """A published replication table, or ``None`` when this checkout has not built it."""
    path = driver().tables_dir(UNIVERSE) / name
    if not path.exists():
        print(f"note: {path} is absent; the {name} cross-check is skipped", file=sys.stderr)
        return None
    return pd.read_csv(path, header=header, index_col=0)


def cross_checks(table1_long: pd.DataFrame, table2_frame: pd.DataFrame,
                 replication: pd.DataFrame, strategy: dict, waits) -> pd.DataFrame:
    """E1's arithmetic against the replication's published tables, on its own window.

    Three checks, all on the replication window: Table 1's rows, Table 2's rows and the
    raw top-20/101-120 correlations. Each is recomputed by E1 from the shipped monthly
    series or cohort cache and must equal the published file. Table 4's intercept and the
    residual correlations are *not* compared: the shipped files were written from
    French's 2005-vintage archives (which end in 2005-08) while E1 reads the current
    archives for every period, so those numbers differ in the third decimal by
    construction.
    """
    drv = driver()
    rows = []
    rep_period = f"{'..'.join(sample_windows()['replication'])}"
    rep_sample = "replication " + rep_period

    shipped1 = _shipped_table("table1.csv", header=[0, 1])
    if shipped1 is not None:
        part = table1_long[table1_long["period"] == rep_period]
        for wait in waits:
            panel = drv.PANEL_OF_WAIT[wait]
            for pname in drv.PORTFOLIOS:
                employed = part[(part["wait"] == wait) & (part["portfolio"] == pname)
                                & (part["capital"] == "employed")].iloc[0]
                committed = part[(part["wait"] == wait) & (part["portfolio"] == pname)
                                 & (part["capital"] == "committed")].iloc[0]
                for stat in shipped1.index:
                    if stat == "committed_mean":
                        mine = float(committed["mean"])
                    elif stat in TABLE1_METRICS and stat != "n_months":
                        mine = float(employed[stat])
                    else:
                        continue
                    shipped = float(shipped1.loc[stat, (panel, pname)])
                    rows.append({"check": "table1.csv", "statistic":
                                 f"panel {panel} {pname} {stat}", "e1": mine,
                                 "shipped": shipped, "abs_diff": abs(mine - shipped)})

    shipped2 = _shipped_table("table2_panelA.csv")
    if shipped2 is not None:
        for pname in drv.PORTFOLIOS:
            mine = table2_frame[(rep_sample, pname)]
            for stat in shipped2.index:
                if stat not in mine.index:
                    continue
                shipped = float(shipped2.loc[stat, pname])
                rows.append({"check": "table2_panelA.csv", "statistic":
                             f"{pname} {stat}", "e1": float(mine[stat]),
                             "shipped": shipped,
                             "abs_diff": abs(float(mine[stat]) - shipped)})

    series = series_map(replication, strategy, waits)
    both = pd.concat([combined(series[(1, "top20", "employed")]).rename("a"),
                      combined(series[(1, "101-120", "employed")]).rename("b")],
                     axis=1).dropna()
    rep_end = month_end_of(sample_windows()["replication"][1])
    split = pd.Timestamp(*drv.SUBPERIOD_SPLIT, 1) + pd.offsets.MonthEnd(0)
    shipped4 = _shipped_table("figure4.csv")
    picks = (("correlation, full sample", lambda x: x),
             ("correlation, before 1989", lambda x: x[x.index <= split]),
             ("correlation, after 1988", lambda x: x[x.index > split]))
    for label, pick in picks:
        part = pick(both[both.index <= rep_end])
        value = float(part["a"].corr(part["b"]))
        shipped = float(shipped4.loc[label, "raw"]) if shipped4 is not None else np.nan
        rows.append({"check": "figure4.csv raw", "statistic": label, "e1": value,
                     "shipped": shipped, "abs_diff": abs(value - shipped)})
    lo, hi = month_bounds(*sample_windows()["extension"])
    e1_window = both[(both.index >= lo) & (both.index <= hi)]
    rows.append({"check": "correlation", "statistic": "E1 2003-01..2026-03, raw",
                 "e1": float(e1_window["a"].corr(e1_window["b"])),
                 "shipped": np.nan, "abs_diff": np.nan})
    rows.append({"check": "correlation", "statistic": "1963-07..2026-03, raw",
                 "e1": float(both["a"].corr(both["b"])),
                 "shipped": np.nan, "abs_diff": np.nan})
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------------------
# Outputs
# --------------------------------------------------------------------------------------
def monthly_returns(strategy: dict, waits) -> pd.DataFrame:
    """The shared monthly schema, clipped to the extension window."""
    windows = sample_windows()
    lo, hi = month_bounds(*windows["extension"])
    frames = []
    for wait in waits:
        for pname in driver().PORTFOLIOS:
            for capital in CAPITALS:
                series = strategy[wait][pname][capital]
                part = series[(series.index >= lo) & (series.index <= hi)].dropna()
                frames.append(pd.DataFrame({
                    "wait": int(wait), "portfolio": pname, "capital": capital,
                    "month_end": pd.DatetimeIndex(part.index),
                    "monthly_return": part.to_numpy(dtype=float)}))
    frame = pd.concat(frames, ignore_index=True)
    return frame.sort_values(["wait", "portfolio", "capital", "month_end"]
                             ).reset_index(drop=True)


def cohort_table(labels: list[tuple[int, int]], summaries: list[dict],
                 end: tuple[int, int]) -> pd.DataFrame:
    """One row per cohort: its window, the stocks and pairs it formed, and its top-20 opens."""
    rows = []
    for (year, month), summary in zip(labels, summaries):
        months = window_months((year, month), end)
        components = summary["trading"]["top20"]
        n_selected = selected_pairs("top20", int(summary["pairs"]))
        rows.append({
            "cohort": f"{year:04d}-{month:02d}",
            "last_month": months[-1].strftime("%Y-%m"),
            "complete": bool(len(months) == COHORT_TRADING_MONTHS),
            "stocks": int(summary["stocks"]), "pairs": int(summary["pairs"]),
            "top20_opened": float(components["n_opened"]),
            "top20_selected": n_selected,
            "top20_round_trips": float(components["round_trips"]),
            "top20_time_open_months": float(components["time_open"]),
        })
    return pd.DataFrame(rows)


def cumulative_series(series: pd.Series) -> pd.Series:
    """Growth of one unit of capital: ``prod(1 + r)``."""
    return (1.0 + series.dropna()).cumprod()


def rolling_correlation(top: pd.Series, low: pd.Series, months: int) -> pd.Series:
    """``months``-month rolling correlation of two monthly series (the paper's Figure 4)."""
    both = pd.concat([top.rename("top"), low.rename("low")], axis=1).dropna()
    return both["top"].rolling(months, min_periods=months).corr(both["low"]).dropna()


def rolling_residual_correlation(top: pd.Series, low: pd.Series, months: int,
                                 factors: pd.DataFrame) -> pd.Series:
    """The same rolling correlation on five-factor residuals.

    The replication's ``figure4.csv`` reports both readings; the residual one is the
    paper's Figure 4 monitor, because it takes out the common factor exposure that a
    rising correlation would otherwise reflect.
    """
    both = pd.concat([top.rename("a"), low.rename("b")], axis=1).dropna()
    resid = pd.concat([factor_residuals(both["a"], factors).rename("a"),
                       factor_residuals(both["b"], factors).rename("b")],
                      axis=1).dropna()
    return resid["a"].rolling(months, min_periods=months).corr(resid["b"]).dropna()


def decade_label(ts: pd.Timestamp) -> str:
    """The decade a month belongs to, e.g. ``"1980s"``."""
    return f"{ts.year // 10 * 10}s"


def decade_means(series: pd.Series) -> pd.Series:
    """Mean monthly return by decade."""
    s = series.dropna()
    return s.groupby(pd.Index([decade_label(ts) for ts in s.index])).mean()


def _pyplot():
    """Matplotlib's pyplot with the non-interactive backend (figures are files)."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    return plt


def figure_cumulative(series: pd.Series, path: Path, label: str) -> Path:
    """Cumulative return of the top-20 book, 1963-2026, with the 2002/2003 splice marked."""
    plt = _pyplot()
    growth = cumulative_series(series)
    windows = sample_windows()
    break_ts = month_end_of(windows["extension"][0])
    fig, ax = plt.subplots(figsize=(9.0, 4.6))
    ax.plot(growth.index, growth.to_numpy(), color="black", lw=1.4)
    ax.axvline(break_ts, color="tab:red", ls="--", lw=1.0)
    ax.set_yscale("log")
    ax.set_ylabel("Growth of $1 (log scale)")
    ax.set_xlabel("Month")
    ax.set_title(f"{label}: {float(growth.iloc[-1]):,.1f}x by "
                 f"{growth.index[-1]:%Y-%m}", fontsize=10)
    ax.annotate(f"replication {windows['replication'][0]}..{windows['replication'][1]}",
                xy=(growth.index[0], growth.iloc[0]), xytext=(6, -16),
                textcoords="offset points", fontsize=8)
    ax.annotate(f"E1 {windows['extension'][0]}..{windows['extension'][1]}",
                xy=(break_ts, float(growth.loc[growth.index >= break_ts].iloc[0])),
                xytext=(8, -16), textcoords="offset points", fontsize=8)
    ax.grid(alpha=0.25)
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=140)
    plt.close(fig)
    return path


def figure_rolling(raw: pd.Series, resid: pd.Series | None, path: Path,
                   months: int) -> Path:
    """The paper's Figure 4 monitor: rolling top-20/101-120 correlation, 1963-2026.

    The upper panel is the raw correlation and the lower one the correlation of
    five-factor residuals, the two columns of the replication's ``figure4.csv``.
    """
    plt = _pyplot()
    break_ts = month_end_of(sample_windows()["extension"][0])
    rows = 2 if resid is not None and len(resid) else 1
    fig, axes = plt.subplots(rows, 1, figsize=(9.0, 2.6 + 1.7 * rows), sharex=True,
                             squeeze=False)
    panels = [(raw, f"{months}-month rolling correlation of monthly returns")]
    if rows == 2:
        label = f"{months}-month rolling correlation of five-factor residuals"
        panels.append((resid, label))
    for ax, (series, title) in zip(axes[:, 0], panels):
        ax.plot(series.index, series.to_numpy(), color="black", lw=1.1)
        ax.axhline(0.0, color="0.6", lw=0.8)
        ax.axvline(break_ts, color="tab:red", ls="--", lw=1.0)
        ax.set_ylabel("correlation")
        ax.set_title(f"Top-20 vs 101-120, wait one day, employed: {title}", fontsize=9)
        ax.grid(alpha=0.25)
    axes[-1, 0].set_xlabel("Month")
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=140)
    plt.close(fig)
    return path


def figure_decades(means: dict[str, pd.Series], path: Path) -> Path:
    """Mean monthly return by decade, one bar per series."""
    plt = _pyplot()
    decades = sorted({d for series in means.values() for d in series.index})
    width = 0.8 / max(len(means), 1)
    fig, ax = plt.subplots(figsize=(9.0, 4.2))
    for offset, (label, series) in enumerate(means.items()):
        x = np.arange(len(decades)) + (offset - (len(means) - 1) / 2) * width
        values = [float(series.get(decade, np.nan)) for decade in decades]
        ax.bar(x, values, width=width, label=label)
    ax.set_xticks(np.arange(len(decades)), decades)
    ax.axhline(0.0, color="0.4", lw=0.8)
    ax.set_ylabel("Mean monthly return")
    ax.set_title("Top-20 pairs, wait one day: mean monthly return by decade", fontsize=10)
    ax.legend(fontsize=8)
    ax.grid(axis="y", alpha=0.25)
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=140)
    plt.close(fig)
    return path


# --------------------------------------------------------------------------------------
# The report
# --------------------------------------------------------------------------------------
def _fmt_bp(value: float) -> str:
    return f"{value:6.1f}bp"


def report(table1_long: pd.DataFrame, table2_frame: pd.DataFrame, cost: pd.DataFrame,
           table4_frame: pd.DataFrame, cover: pd.DataFrame, cross: pd.DataFrame,
           rolling: pd.DataFrame) -> None:
    """Print the key numbers: the evidence a reader can check against the CSVs."""
    windows = sample_windows()
    replication_window = "..".join(windows["replication"])
    extension_window = "..".join(windows["extension"])
    print("\nTable 1, top-20 wait-one employed and committed (mean, NW t):")
    for label, start, end in periods():
        part = table1_long[(table1_long["period"] == label)
                           & (table1_long["portfolio"] == "top20")
                           & (table1_long["wait"] == 1)]
        cells = []
        for capital in CAPITALS:
            row = part[part["capital"] == capital].iloc[0]
            cells.append(f"{capital} {100 * row['mean']:.3f}%/mo "
                         f"(t {row['t_stat']:.2f}, n {int(row['n_months'])})")
        print(f"  {label:<20} " + "; ".join(cells))
    print("\nTable 2-style trading statistics (completed cohorts):")
    for pname in driver().PORTFOLIOS:
        cells = []
        for sample in table2_frame.columns.get_level_values(0).unique():
            row = table2_frame[(sample, pname)]
            cells.append(f"{sample.split()[0]}: {row['avg_pairs_traded_per_period']:.2f} "
                         f"pairs, {row['avg_round_trips_per_pair']:.2f} trips, "
                         f"{row['avg_time_open_months']:.2f} mo, "
                         f"{100 * row['share_never_opened']:.0f}% never open")
        print(f"  {pname:<8} " + " | ".join(cells))
    print(f"\nImplied spread, top-20 ({replication_window} replication vs "
          f"{extension_window} E1; paper 81bp):")
    for capital in CAPITALS:
        cells = []
        for label in (replication_window, extension_window):
            part = cost[(cost["period"] == label) & (cost["portfolio"] == "top20")
                        & (cost["capital"] == capital)]
            if part.empty:
                continue
            row = part.iloc[0]
            cells.append(f"{label}: {100 * row['gap_6m']:.2f}%/6m over "
                         f"{row['round_trips']:.2f} trips -> "
                         f"{_fmt_bp(row['implied_spread_bp'])}")
        print(f"  {capital:<10} " + " | ".join(cells))
    print("\nTable 4 regression, alpha and its Newey-West t (employed, wait one):")
    for label, start, end in periods():
        cells = []
        for pname in driver().PORTFOLIOS:
            row = table4_frame[(table4_frame["period"] == label)
                               & (table4_frame["portfolio"] == pname)].iloc[0]
            cells.append(f"{pname} {100 * row['intercept']:.3f}% (t {row['t_intercept']:.2f})")
        print(f"  {label:<20} " + "; ".join(cells))
    print(f"\nCoverage: {int(cover['n_cohorts'].min())}-{int(cover['n_cohorts'].max())} "
          f"cohorts per month over {len(cover)} months "
          f"({cover['month_end'].iloc[0]:%Y-%m}..{cover['month_end'].iloc[-1]:%Y-%m}); "
          f"complete cohorts per month falls to {int(cover['n_complete'].iloc[-1])} at the "
          "end of the sample.")
    print("\nTop-20 vs 101-120 correlation, employed, wait one:")
    for column in rolling.columns:
        series = rolling[column].dropna()
        e1_part = series[series.index >= month_end_of(windows["extension"][0])]
        print(f"  {column:<9} 1963-2026 mean {series.mean():.3f} "
              f"[{series.min():.2f}, {series.max():.2f}]; "
              f"2003-2026 mean {e1_part.mean():.3f} "
              f"[{e1_part.min():.2f}, {e1_part.max():.2f}]")
    print("\nCross-checks against the replication's published tables "
          "(recomputed on its window):")
    compared = cross[cross["abs_diff"].notna()]
    for check, part in compared.groupby("check", sort=False):
        worst = part.loc[part["abs_diff"].idxmax()]
        print(f"  {check:<18} {len(part):3d} statistics, max |difference| "
              f"{float(part['abs_diff'].max()):.1e} "
              f"({worst['statistic']})")
    for _, row in cross[cross["abs_diff"].isna()].iterrows():
        print(f"  {row['check']:<18} {row['statistic']:<32} {row['e1']:.4f}")


# --------------------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="04_extend.py e1",
        description="E1: the paper's frozen rules on 2003-01..2026-03, against 1963-2002.")
    parser.add_argument("--build", action="store_true",
                        help="build the missing E1 cohorts first (resumable)")
    parser.add_argument("--workers", type=int, default=4,
                        help="cohort build workers (default 4, the node's cap)")
    parser.add_argument("--no-figures", action="store_true", help="skip the figures")
    parser.add_argument("--replication-root", type=Path, default=REPLICATION_DIR,
                        help="replication cache root holding vol_common and the side caches "
                             "(default: data/processed/replication)")
    args = parser.parse_args(argv)

    workers = max(1, min(int(args.workers), 4))
    if workers != args.workers:
        print(f"note: {args.workers} workers requested; the node cap is 4, using {workers}")
    if args.build:
        build(workers, args.replication_root)

    tables = results_dir(EXPERIMENT, "tables")
    figures = results_dir(EXPERIMENT, "figures")
    _drv, _options, stamp = configure(args.replication_root)
    print(f"E1 cache stamp matches the shipped {UNIVERSE} stamp: "
          f"{json.dumps(stamp, sort_keys=True)}")

    result = aggregate(args.replication_root)
    waits = result["waits"]
    replication = replication_series(args.replication_root)

    monthly = monthly_returns(result["strategy"], waits)
    monthly.to_parquet(tables / "monthly_returns.parquet", index=False)
    print(f"monthly_returns.parquet: {len(monthly)} rows, "
          f"{monthly['month_end'].min():%Y-%m}..{monthly['month_end'].max():%Y-%m}, "
          f"{monthly['portfolio'].nunique()} portfolios x {monthly['capital'].nunique()} "
          f"capitals x {monthly['wait'].nunique()} waits")

    long = table1(replication, result["strategy"], waits)
    long.to_csv(tables / "table1_periods.csv", index=False)
    table1_side_by_side(long).to_csv(tables / "table1_side_by_side.csv")

    e1_trading = trading_table(result["labels"], result["summaries"])
    replication_trading = _shipped_trading(args.replication_root)
    frame2 = table2(e1_trading, replication_trading)
    frame2.to_csv(tables / "table2_periods.csv")

    cost = implied_cost(replication, result["strategy"], waits, e1_trading,
                        replication_trading)
    cost.to_csv(tables / "implied_cost.csv", index=False)

    frame4 = table4(replication, result["strategy"], waits)
    frame4.to_csv(tables / "table4_periods.csv", index=False)

    cover = coverage(result["labels"], result["end"])
    windows = sample_windows()
    lo, hi = month_bounds(*windows["extension"])
    cover[(cover["month_end"] >= lo) & (cover["month_end"] <= hi)].to_csv(
        tables / "coverage.csv", index=False)
    cohort_table(result["labels"], result["summaries"], result["end"]).to_csv(
        tables / "cohorts.csv", index=False)

    check = overlap_check(args.replication_root)
    check.to_csv(tables / "overlap_check.csv", index=False)

    cross = cross_checks(long, frame2, replication, result["strategy"], waits)
    cross.to_csv(tables / "cross_checks.csv", index=False)
    compared = cross["abs_diff"].dropna()
    if len(compared) and float(compared.max()) > 1e-9:
        raise SystemExit(
            "E1's arithmetic does not reproduce the replication's published tables "
            f"(max |difference| {float(compared.max()):.3e}); rerun `make benchmark` so "
            "results/replication/tables matches this checkout's driver")

    # Figure data, so every plotted point is in a table as well.
    series = series_map(replication, result["strategy"], waits)
    cumulative = cumulative_series(combined(series[(1, "top20", "committed")]))
    cumulative.rename("growth_of_one").rename_axis("month_end").to_frame().to_csv(
        tables / "cumulative_top20.csv")
    months = int(ext_config(EXPERIMENT)["rolling_correlation_months"])
    top = combined(series[(1, "top20", "employed")])
    low = combined(series[(1, "101-120", "employed")])
    rolling = pd.concat([
        rolling_correlation(top, low, months).rename("raw"),
        rolling_residual_correlation(top, low, months, factor_frame()).rename("residual"),
    ], axis=1)
    rolling.rename_axis("month_end").to_csv(tables / "rolling_correlation.csv")
    means = {
        "committed": decade_means(combined(series[(1, "top20", "committed")])),
        "employed": decade_means(combined(series[(1, "top20", "employed")])),
    }
    pd.DataFrame(means).rename_axis("decade").to_csv(tables / "decade_means.csv")

    if not args.no_figures:
        figure_cumulative(
            combined(series[(1, "top20", "committed")]),
            figures / "cumulative_top20.png",
            "Top-20 pairs, wait one day, committed capital: cumulative return, "
            f"{windows['replication'][0]}..{windows['extension'][1]}")
        figure_rolling(rolling["raw"], rolling["residual"],
                       figures / "rolling_correlation.png", months)
        figure_decades(means, figures / "decade_means.png")
        print(f"figures written to {figures}")

    report(long, frame2, cost, frame4,
           cover[(cover["month_end"] >= lo) & (cover["month_end"] <= hi)], cross, rolling)

    worst = check.groupby("capital")["max_abs_diff"].max()
    print("\nOverlap check (2002-08..2002-12 against the shipped cache):")
    for capital, value in worst.items():
        print(f"  {capital:<18} max |difference| {value:.3e}")
    print(f"  pairs identical in every cohort: {bool(check['pairs_identical'].all())}")
    print(f"\ntables written to {tables}")
    return 0


def _shipped_trading(replication_root: Path | None = None) -> pd.DataFrame | None:
    """The replication's per-cohort Table 2 inputs, read from its shipped cache.

    Read-only, and optional: a checkout without the shipped cache still gets E1's own
    Table 2 rows (the replication columns are then left out).
    """
    drv = driver()
    windows = sample_windows()
    start, last = drv.parse_month(windows["replication"][0]), drv.parse_month(
        windows["replication"][1])
    labels = drv.cohort_months(start, last)
    root = shipped_cache_root(replication_root) / UNIVERSE / "cohorts"
    summaries = []
    for year, month in labels:
        path = root / f"{year:04d}-{month:02d}" / "summary.json"
        if not path.exists():
            print(f"note: the shipped cache has no cohort {year}-{month:02d}; the "
                  "replication columns of Table 2 are left out", file=sys.stderr)
            return None
        summaries.append(json.loads(path.read_text()))
    return trading_table(labels, summaries)


if __name__ == "__main__":
    sys.exit(main())
