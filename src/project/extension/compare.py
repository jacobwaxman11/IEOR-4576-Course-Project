"""One master comparison: every series gross and net of costs, through the same gate.

The task's question is the proposal's decision rule: *pursue an extension only if its alpha
stays significant after the factors and the explicit costs*.  This module answers it in one
table instead of one table per experiment.

What is compared
----------------
Every series in the shared monthly schema (``results/extension/<experiment>/tables/
monthly_returns.parquet`` and the replication's ``results/replication/tables/
monthly_returns.parquet``) is put on the same footing:

* the replication's 1963-07..2002-12 sample, in three periods;
* E1's frozen-rule extension, 2003-01..2026-03, in three periods;
* each E2 selection method (copula included) over the shared train/validate/test splits;
* E3's chosen model against the distance baseline.  The configuration is read from
  ``results/extension/e3/tables/selection.json`` (``chosen.config``), so a rerun that
  chooses a different grid point is a rerun of ``compare --build``, not a code change.
  The entry is optional and is skipped with a notice until E3 has written both its
  series and its selection file.

For each ``(series, method, period, scenario)`` the table reports the top-20 mean on both
capital bases, the Newey-West t-statistic of the mean and the annualised Sharpe ratio, the
factor-gate alpha and its t under ``replication_current`` and ``ff5_ind``, and the
``pass`` decision column.  ``pass`` is true only for net-of-costs S3 rows whose
``ff5_ind`` alpha t-statistic reaches ``extension.gate.alpha_t_threshold``.

Costs
-----
The cost model (``project.extension.costs``) is the only place a net series is made; this
module never re-simulates a return.  It runs the cost model on each cohort cache:

* the replication's cache (``$REPL/vol_common/cohorts``, else the checkout's own);
* E1's cache (the frozen rule's 2002-08..2026-03 cohorts, so 2003-01..2003-05 average six
  overlapping cohorts exactly as E1's own series does);
* each E2 method's cache (copula's own selection directory included);
* E3's runner cache for its chosen configuration and the distance baseline.

The runner caches store the shared monthly schema (``monthly_return``), while the cost
model reads the replication cache's schema (``table``, ``sector``, ``ret``).  For those
caches this module builds a read-through view under
``data/processed/extension/compare/views/<label>/``: the trades, pairs and summaries are
symlinked and ``monthly.parquet`` is relabelled column for column, never recomputed.  The
identity checks below are what proves the view changed no number.

Identity checks
---------------
Every run proves that each net series' gross S1 leg is the source series:

* the replication over 1963-07..2002-12, E1 over 2003-01..2026-03 and each E2 method and
  E3 configuration over its own months, to ``1e-12``, for every portfolio and both capital
  bases;
* E1 and E2's ``distance`` series agree on 2003-01..2026-03 (top-20, wait one, committed
  and employed).  The maximum difference is reported; it should be zero because the runner
  reuses the frozen engine and settings;
* E3's own ``monthly_returns_net_s3.parquet``, written from the same runner trades, is
  compared with the cost model's S3 series for the same method and months.  The maximum
  difference is reported; it should be zero because both subtract the same cost drags.

Outputs (``results/extension/compare``)
---------------------------------------
``tables/master.csv`` and ``tables/master.md``
    One row per ``(series, method, period, scenario)``.
``tables/answer.md``
    Two or three sentences, generated from the table, naming the series that pass the
    decision rule out of sample (test 2003-01..2026-03).
``tables/identity.csv``, ``tables/distance_agreement.csv`` and ``tables/s3_cross_check.csv``
    The identity checks, in full: the gross S1 legs, E1 against E2's distance, and E3's
    own net S3 series against the cost model's.
``tables/breakeven.csv``
    The break-even effective spread by decade, joining the replication's and E1's cost
    tables against the paper's 81 bp.
``figures/``
    Cumulative top-20 gross against net S3 with the 1963-2002 replication and the
    2003-2026 E1 segment spliced; test-period cumulative net S3 by E2 method against
    ``distance``; and the break-even spread by decade.

Usage
-----
``python scripts/04_extend.py compare [--build] [--workers N]``.  ``--build`` creates any
missing input by calling the other experiments' own ``main`` functions in the order the
task fixes: benchmark outputs (which it will not rebuild; run ``make benchmark`` first),
E1, E2, the costs on every cache, then the gate on every net series.  Without ``--build``
it only assembles from existing outputs.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from project.evaluation import summary_stats
from project.extension import cache_dir, ext_config, results_dir
from project.factors import factor_regression, factor_tstats
from project.paths import ROOT

EXPERIMENT = "compare"
#: The scenarios of the proposal's cost model, in order.  S0 (wait zero) is not compared:
#: every extension series is reported at the paper's one-day wait.
SCENARIOS = ("S1", "S2", "S3")
#: The shared schema's portfolios and capital bases.
PORTFOLIOS = ("top5", "top20", "101-120", "all")
CAPITALS = ("committed", "employed")
#: Months per year, for the annualised Sharpe ratio of a monthly series.
MONTHS_PER_YEAR = 12
#: The headline portfolio and wait of the master table.
DEFAULT_PORTFOLIO = "top20"
DEFAULT_WAIT = 1
#: The paper's implied one-way break-even spread (81 bp; Table 1's 324 bp per six months
#: over its round trips), the line every decade is read against.
PAPER_BREAKEVEN_BP = 81.0
#: The gross identity is exact arithmetic, so anything above this is a changed number.
IDENTITY_TOLERANCE = 1e-12
#: The decades of the break-even table, from the replication's first month to E1's last.
DECADES = ("1960s", "1970s", "1980s", "1990s", "2000s", "2010s", "2020s")


# --------------------------------------------------------------------------------------
# Paths and config
# --------------------------------------------------------------------------------------
def _resolve(value: str | Path | None) -> Path:
    """A config path, relative to the checkout unless it is already absolute."""
    path = Path(str(value)).expanduser()
    return path if path.is_absolute() else ROOT / path


def _display(path: str | Path) -> str:
    """A path relative to the checkout when it is inside it, else its name."""
    path = Path(path)
    try:
        return str(path.resolve().relative_to(ROOT.resolve()))
    except ValueError:
        return path.name


def _month_end(label: str) -> pd.Timestamp:
    """The month-end timestamp of a ``YYYY-MM`` label."""
    return pd.Timestamp(f"{label}-01") + pd.offsets.MonthEnd(0)


def _entries() -> list[dict]:
    """The ``extension.compare.series`` list, in the order the table reports it."""
    return [dict(entry) for entry in ext_config(EXPERIMENT)["series"]]


def _series_path(entry: dict) -> Path:
    """The monthly series a config entry points at."""
    return _resolve(entry["path"])


def _replication_entry(entries: list[dict]) -> dict | None:
    """The replication's entry, the one series the table cannot be built without."""
    return next((entry for entry in entries if entry["name"] == "replication"), None)


def _replication_cohorts_root() -> Path:
    """``$REPL/vol_common/cohorts``, else the checkout's own replication cache."""
    base = os.environ.get("REPL") or os.environ.get("GGR_SHARED_REPLICATION")
    root = Path(base).expanduser() if base else ROOT / "data" / "processed" / "replication"
    return root / "vol_common" / "cohorts"


def _cohorts_root(entry: dict, method: str) -> Path:
    """The cohort cache root a costs label is built from (the method's directory for E2)."""
    value = entry.get("cohorts_root")
    root = _replication_cohorts_root() if value is None else _resolve(value)
    return root if method == "-" else root / method


def _costs_label(entry: dict, method: str) -> str:
    """The costs output label: the entry's own, else ``<label>_<method>``."""
    label = entry.get("costs_label")
    return str(label) if label else f"{entry['label']}_{method}"


def _costs_path(label: str) -> Path:
    """``results/extension/costs/tables/<label>_monthly_returns.parquet``."""
    return results_dir("costs", "tables") / f"{label}_monthly_returns.parquet"


def _gate_path(label: str) -> Path:
    """``results/extension/gate/tables/<label>_gate.csv``."""
    return results_dir("gate", "tables") / f"{label}_gate.csv"


def _chosen_from(entry: dict) -> Path | None:
    """The selection file an entry reads its chosen method from, if it declares one."""
    value = entry.get("chosen_from")
    return _resolve(value) if value else None


def selected_method(entry: dict) -> str | None:
    """The configuration name an experiment's selection file chose (``chosen.config``).

    E3 writes ``selection.json`` with the model and grid point chosen on the validate
    split; reading it here keeps the comparison right when a rerun chooses differently.
    A missing or unreadable file returns ``None`` so the entry can be skipped.
    """
    path = _chosen_from(entry)
    if path is None or not path.exists():
        return None
    try:
        payload = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    chosen = payload.get("chosen") or {}
    name = chosen.get("config")
    return str(name) if name else None


def _available(entry: dict) -> bool:
    """True when an entry has both its monthly series and its chosen configuration."""
    if _chosen_from(entry) is not None and selected_method(entry) is None:
        return False
    return _series_path(entry).exists()


def _methods(entry: dict, source: pd.DataFrame) -> list[str]:
    """The methods of one series: the config's list plus the chosen configuration, else
    those in the parquet's column."""
    configured = [str(name) for name in entry.get("methods", [])]
    chosen = selected_method(entry)
    if chosen:
        configured.append(chosen)
    if configured:
        return list(dict.fromkeys(configured))
    if "method" in source.columns:
        return sorted(str(name) for name in source["method"].dropna().unique())
    return ["-"]


def select_present(entries: list[dict], notice=print) -> list[dict]:
    """The entries whose series exist; optional absent ones are logged and skipped."""
    present = []
    for entry in entries:
        selection = _chosen_from(entry)
        if selection is not None and selected_method(entry) is None:
            notice(f"notice: series {entry['name']!r} has no chosen configuration "
                   f"({_display(selection)}); skipped")
            continue
        path = _series_path(entry)
        if path.exists():
            present.append(entry)
        elif entry.get("optional"):
            notice(f"notice: optional series {entry['name']!r} is absent "
                   f"({_display(path)}); skipped")
        else:
            raise FileNotFoundError(
                f"series {entry['name']!r} is absent at {_display(path)}; run "
                "`python scripts/04_extend.py compare --build`")
    return present


# --------------------------------------------------------------------------------------
# Series slices
# --------------------------------------------------------------------------------------
def _series_from(frame: pd.DataFrame, *, method: str = "-", wait: int | None = None,
                 portfolio: str | None = None, capital: str | None = None,
                 scenario: str | None = None) -> pd.Series:
    """One monthly series out of a shared-schema frame, indexed by month end."""
    part = frame
    if method != "-" and "method" in part.columns:
        part = part[part["method"].astype(str) == method]
    if wait is not None and "wait" in part.columns:
        part = part[part["wait"].astype(int) == int(wait)]
    if portfolio is not None and "portfolio" in part.columns:
        part = part[part["portfolio"].astype(str) == str(portfolio)]
    if capital is not None and "capital" in part.columns:
        part = part[part["capital"].astype(str) == str(capital)]
    if scenario is not None and "scenario" in part.columns:
        part = part[part["scenario"].astype(str) == str(scenario)]
    if part.empty:
        return pd.Series(dtype=float)
    index = pd.DatetimeIndex(pd.to_datetime(part["month_end"]))
    return pd.Series(part["monthly_return"].to_numpy(float), index=index).sort_index()


def _window(series: pd.Series, start: str, end: str) -> pd.Series:
    """The months of ``series`` between two ``YYYY-MM`` labels, inclusive."""
    if series.empty:
        return series
    lo, hi = _month_end(start), _month_end(end)
    return series[(series.index >= lo) & (series.index <= hi)]


def _sharpe(series: pd.Series) -> float:
    """Annualised Sharpe ratio of a monthly return series (mean / sd x sqrt(12))."""
    values = pd.Series(series).dropna()
    if len(values) < 2:
        return float("nan")
    deviation = float(values.std(ddof=1))
    if not np.isfinite(deviation) or deviation == 0.0:
        return float("nan")
    return float(values.mean()) / deviation * np.sqrt(MONTHS_PER_YEAR)


def _gate_alpha(series: pd.Series, factors: pd.DataFrame, lags: int) -> tuple[float, float]:
    """The intercept and its Newey-West t of one series on one factor set."""
    data = pd.concat([pd.Series(series).rename("y"), factors], axis=1, join="inner").dropna()
    if len(data) <= factors.shape[1] + 1:
        return float("nan"), float("nan")
    coefficients = factor_regression(data["y"], data[factors.columns])
    tstats = factor_tstats(data["y"], data[factors.columns], lags=lags)
    return float(coefficients["intercept"]), float(tstats["intercept"])


# --------------------------------------------------------------------------------------
# Building the missing inputs
# --------------------------------------------------------------------------------------
def _e1_complete(entry: dict) -> bool:
    """True when E1's series and every cohort of its cache exist."""
    if not _series_path(entry).exists():
        return False
    from project.extension import frozen

    root = _resolve(entry["cohorts_root"])
    return all((root / f"{year:04d}-{month:02d}" / "summary.json").exists()
               for year, month in frozen.cohorts())


def _runner_complete(entry: dict, methods: list[str]) -> bool:
    """True when a runner series and every requested method's cohort cache exist."""
    if not _series_path(entry).exists():
        return False
    if not methods:
        return True
    from project.extension import runner

    root = _resolve(entry["cohorts_root"])
    months = runner.cohort_months(entry["costs_start"], entry["costs_end"])
    return all(
        (root / method / f"{year:04d}-{month:02d}" / "summary.json").exists()
        for method in methods
        for year, month in months
    )


def _costs_view(entry: dict, method: str, source_root: Path) -> Path:
    """A read-through copy of a runner cache in the replication cache's schema.

    The runner writes the shared monthly schema (``monthly_return``); the cost model reads
    the replication cache's ``table``/``sector``/``ret`` columns.  The view symlinks the
    pairs, trades and summaries and relabels ``monthly.parquet`` column for column, so no
    return is recomputed.  The identity check is what proves it changed nothing.
    """
    root = cache_dir(EXPERIMENT) / "views" / _costs_label(entry, method)
    if not source_root.is_dir():
        raise FileNotFoundError(f"no cohort cache at {_display(source_root)}")
    for cohort_dir in sorted(source_root.iterdir()):
        if not cohort_dir.is_dir():
            continue
        out = root / cohort_dir.name
        out.mkdir(parents=True, exist_ok=True)
        for name in ("pairs.parquet", "w0_trades.parquet", "w1_trades.parquet",
                     "summary.json"):
            target = cohort_dir / name
            if not target.exists():
                continue
            link = out / name
            if link.is_symlink() or link.exists():
                link.unlink()
            link.symlink_to(target.resolve())
        monthly = pd.read_parquet(cohort_dir / "monthly.parquet")
        if "table" not in monthly.columns:
            monthly = monthly.rename(columns={"monthly_return": "ret"})
            monthly.insert(0, "table", "t1")
            monthly.insert(1, "sector", "")
        monthly.to_parquet(out / "monthly.parquet")
    return root


def _costs_cohorts_root(entry: dict, method: str) -> Path:
    """The cache root the cost model runs on, adapting the runner's schema when needed."""
    root = _cohorts_root(entry, method)
    if entry.get("cache_schema") != "shared":
        return root
    return _costs_view(entry, method, root)


def _series_portfolios(path: Path) -> list[str]:
    """The comparison's portfolios a costs series carries, in config order.

    A selection that keeps fewer pairs than a portfolio needs (E3's chosen configuration
    ranks 20 pairs, so ``101-120`` cannot be formed) carries only some of them; the gate
    is told which ones exist instead of failing on the absent one.
    """
    frame = pd.read_parquet(path, columns=["portfolio"])
    present = {str(name) for name in frame["portfolio"].dropna().unique()}
    return [name for name in PORTFOLIOS if name in present]


def build_inputs(entries: list[dict], workers: int) -> int:
    """Create every missing input, in the task's order, through the owning modules."""
    replication = _replication_entry(entries)
    if replication is None or not _series_path(replication).exists():
        print("error: the replication's monthly series is absent; run "
              "`make benchmark PYTHON=$(which python) REPL=$REPL` first (compare does not "
              "rebuild it)", file=sys.stderr)
        return 2

    from project.extension import costs, frozen, gate, selection

    for entry in entries:
        name = entry["name"]
        path = _series_path(entry)
        selection_file = _chosen_from(entry)
        if selection_file is not None and selected_method(entry) is None:
            print(f"notice: series {name!r} has no chosen configuration "
                  f"({_display(selection_file)}); skipped", flush=True)
            continue
        if entry.get("optional") and not path.exists():
            print(f"notice: optional series {name!r} is absent; skipped", flush=True)
            continue
        if name == "e1" and not _e1_complete(entry):
            print("building E1 (frozen rule, 2003-2026) ...", flush=True)
            status = frozen.main(["--build", "--workers", str(workers)])
            if status:
                return status
        elif name == "e2":
            methods = [str(method) for method in entry.get("methods", [])]
            if not _runner_complete(entry, methods):
                print("running E2 (refined selections, 1963-2026) ...", flush=True)
                status = selection.main([
                    "--start", str(entry["costs_start"]), "--end", str(entry["costs_end"]),
                    "--workers", str(workers)])
                if status:
                    return status
            elif not path.exists():
                print("aggregating the existing E2 cache ...", flush=True)
                status = selection.main([
                    "--start", str(entry["costs_start"]), "--end", str(entry["costs_end"]),
                    "--no-run"])
                if status:
                    return status
        elif name == "e3" and not _runner_complete(entry, _methods(entry, pd.DataFrame())):
            print("error: E3's runner cache is incomplete; run "
                  "`python scripts/04_extend.py e3 --workers N` first (compare does not "
                  "rebuild it)", file=sys.stderr)
            return 2

    methods_by_entry: dict[str, list[str]] = {}
    for entry in entries:
        if not _available(entry):
            continue
        source = pd.read_parquet(_series_path(entry))
        methods_by_entry[entry["name"]] = _methods(entry, source)

    for entry in entries:
        if not _available(entry):
            continue
        for method in methods_by_entry[entry["name"]]:
            label = _costs_label(entry, method)
            if _costs_path(label).exists():
                continue
            root = _costs_cohorts_root(entry, method)
            print(f"costs {label}: {_display(root)} ...", flush=True)
            status = costs.main([
                "--cohorts-root", str(root),
                "--start", str(entry["costs_start"]),
                "--end", str(entry["costs_end"]),
                "--label", label])
            if status:
                return status

    for entry in entries:
        if not _available(entry):
            continue
        for method in methods_by_entry[entry["name"]]:
            label = _costs_label(entry, method)
            if _gate_path(label).exists():
                continue
            print(f"gate {label} ...", flush=True)
            portfolios = _series_portfolios(_costs_path(label))
            status = gate.main(["--series", str(_costs_path(label)), "--label", label,
                                "--portfolios", ",".join(portfolios)])
            if status:
                return status
    return 0


# --------------------------------------------------------------------------------------
# Identity checks
# --------------------------------------------------------------------------------------
def identity_checks(entries: list[dict], sources: dict, costs: dict,
                    tolerance: float = IDENTITY_TOLERANCE) -> pd.DataFrame:
    """Prove that each costs label's S1 series is its source series, to ``tolerance``.

    ``sources`` maps ``(series, method)`` to the experiment's own monthly frame and
    ``costs`` maps the same key to the cost model's S0-S3 frame.
    """
    rows = []
    for entry in entries:
        name = entry["name"]
        for (series_name, method), cost_frame in costs.items():
            if series_name != name:
                continue
            source = sources.get((name, method))
            if source is None:
                continue
            start, end = str(entry["identity_start"]), str(entry["identity_end"])
            for portfolio in PORTFOLIOS:
                for capital in CAPITALS:
                    source_series = _window(
                        _series_from(source, wait=DEFAULT_WAIT, portfolio=portfolio,
                                     capital=capital), start, end)
                    if source_series.empty:
                        continue
                    net_series = _window(
                        _series_from(cost_frame, scenario="S1", portfolio=portfolio,
                                     capital=capital), start, end)
                    common = source_series.index.intersection(net_series.index)
                    missing = len(source_series.index.difference(net_series.index))
                    if len(common):
                        difference = (source_series.reindex(common)
                                      - net_series.reindex(common)).abs()
                        max_difference = float(difference.max())
                    else:
                        max_difference = float("nan")
                    passed = bool(
                        missing == 0 and len(common) == len(source_series.index)
                        and np.isfinite(max_difference) and max_difference <= tolerance)
                    rows.append({
                        "series": name, "method": method, "portfolio": portfolio,
                        "capital": capital, "start": start, "end": end,
                        "n_months": len(common), "missing_months": missing,
                        "max_abs_diff": max_difference, "passed": passed,
                    })
    return pd.DataFrame(rows, columns=[
        "series", "method", "portfolio", "capital", "start", "end", "n_months",
        "missing_months", "max_abs_diff", "passed"])


def s3_cross_check(entries: list[dict], costs: dict,
                   tolerance: float = IDENTITY_TOLERANCE) -> pd.DataFrame:
    """An experiment's own net S3 series against the cost model's, on the same trades.

    E3 writes ``monthly_returns_net_s3.parquet`` from the runner's trades; the cost model
    recomputes S3 from the same cohort cache.  Both subtract the same drags, so the series
    must agree month for month.  Only the ``(portfolio, capital)`` pairs the file carries
    are compared; the maximum difference is reported.
    """
    columns = ["series", "method", "portfolio", "capital", "n_months", "max_abs_diff",
               "passed"]
    rows = []
    for entry in entries:
        value = entry.get("net_s3_cross_check")
        if not value:
            continue
        path = _resolve(value)
        if not path.exists():
            print(f"notice: optional S3 cross-check {_display(path)} is absent; skipped")
            continue
        frame = pd.read_parquet(path)
        if frame.empty or "method" not in frame.columns:
            continue
        for method in sorted(str(name) for name in frame["method"].dropna().unique()):
            cost_frame = costs.get((entry["name"], method))
            if cost_frame is None:
                continue
            keys = frame[["portfolio", "capital"]].drop_duplicates()
            for portfolio, capital in keys.itertuples(index=False):
                own = _series_from(frame, method=method, wait=DEFAULT_WAIT,
                                   portfolio=str(portfolio), capital=str(capital))
                model = _series_from(cost_frame, scenario="S3", wait=DEFAULT_WAIT,
                                     portfolio=str(portfolio), capital=str(capital))
                common = own.index.intersection(model.index)
                if len(common):
                    difference = (own.reindex(common) - model.reindex(common)).abs()
                    max_difference = float(difference.max())
                else:
                    max_difference = float("nan")
                passed = bool(
                    len(common) == len(own.index) == len(model.index)
                    and np.isfinite(max_difference) and max_difference <= tolerance)
                rows.append({
                    "series": entry["name"], "method": method,
                    "portfolio": str(portfolio), "capital": str(capital),
                    "n_months": len(common), "max_abs_diff": max_difference,
                    "passed": passed,
                })
    return pd.DataFrame(rows, columns=columns)


def distance_agreement(sources: dict, *, start: str = "2003-01", end: str = "2026-03",
                       tolerance: float = IDENTITY_TOLERANCE) -> pd.DataFrame:
    """E1's and E2's ``distance`` top-20 series against each other, both capital bases."""
    e1 = sources.get(("e1", "-"))
    e2 = sources.get(("e2", "distance"))
    columns = ["series", "method", "portfolio", "capital", "start", "end", "n_months",
               "max_abs_diff", "passed"]
    if e1 is None or e2 is None:
        return pd.DataFrame(columns=columns)
    rows = []
    for capital in CAPITALS:
        left = _window(_series_from(e1, wait=DEFAULT_WAIT, portfolio=DEFAULT_PORTFOLIO,
                                    capital=capital), start, end)
        right = _window(_series_from(e2, wait=DEFAULT_WAIT, portfolio=DEFAULT_PORTFOLIO,
                                     capital=capital), start, end)
        common = left.index.intersection(right.index)
        if len(common):
            max_difference = float((left.reindex(common) - right.reindex(common)).abs().max())
        else:
            max_difference = float("nan")
        rows.append({
            "series": "e1_vs_e2_distance", "method": "distance",
            "portfolio": DEFAULT_PORTFOLIO, "capital": capital, "start": start, "end": end,
            "n_months": len(common), "max_abs_diff": max_difference,
            "passed": bool(np.isfinite(max_difference) and max_difference <= tolerance),
        })
    return pd.DataFrame(rows, columns=columns)


def _identity_summary(identity: pd.DataFrame) -> pd.DataFrame:
    """The worst identity difference per series and method, for the report."""
    if identity.empty:
        return identity
    grouped = identity.groupby(["series", "method"], sort=False).agg(
        portfolios=("portfolio", "nunique"), min_months=("n_months", "min"),
        max_months=("n_months", "max"), max_abs_diff=("max_abs_diff", "max"),
        passed=("passed", "all")).reset_index()
    grouped["months"] = [
        str(int(low)) if int(low) == int(high) else f"{int(low)}-{int(high)}"
        for low, high in zip(grouped["min_months"], grouped["max_months"])]
    return grouped


# --------------------------------------------------------------------------------------
# The master table
# --------------------------------------------------------------------------------------
def assemble_master(entries: list[dict], methods_by_entry: dict[str, list[str]],
                    costs: dict, factors: dict[str, pd.DataFrame], *,
                    portfolio: str = DEFAULT_PORTFOLIO, wait: int = DEFAULT_WAIT,
                    threshold: float = 1.96, lags: int = 6,
                    decision_factor_set: str = "ff5_ind") -> pd.DataFrame:
    """One row per ``(series, method, period, scenario)``, with the decision column."""
    rows = []
    for entry in entries:
        name = entry["name"]
        for method in methods_by_entry.get(name, []):
            cost_frame = costs.get((name, method))
            if cost_frame is None:
                continue
            for period in entry["periods"]:
                start, end = str(period["start"]), str(period["end"])
                for scenario in SCENARIOS:
                    committed = _window(_series_from(
                        cost_frame, scenario=scenario, portfolio=portfolio,
                        capital="committed"), start, end)
                    employed = _window(_series_from(
                        cost_frame, scenario=scenario, portfolio=portfolio,
                        capital="employed"), start, end)
                    if committed.empty and employed.empty:
                        continue
                    row = {"series": name, "method": method,
                           "period": str(period["name"]), "scenario": scenario,
                           "n_months": len(employed)}
                    for capital, series in (("committed", committed),
                                            ("employed", employed)):
                        if series.empty:
                            row[f"mean_{capital}"] = float("nan")
                            row[f"nw_t_{capital}"] = float("nan")
                            row[f"sharpe_{capital}"] = float("nan")
                            continue
                        stats = summary_stats(series, nw_lags=lags)
                        row[f"mean_{capital}"] = float(stats["mean"])
                        row[f"nw_t_{capital}"] = float(stats["t_stat"])
                        row[f"sharpe_{capital}"] = _sharpe(series)
                    for factor_set, factor_frame in factors.items():
                        alpha, alpha_t = _gate_alpha(employed, factor_frame, lags)
                        row[f"gate_alpha_{factor_set}"] = alpha
                        row[f"gate_t_{factor_set}"] = alpha_t
                    decision_t = row.get(f"gate_t_{decision_factor_set}", float("nan"))
                    row["pass"] = bool(scenario == "S3" and np.isfinite(decision_t)
                                       and decision_t >= threshold)
                    rows.append(row)
    columns = ["series", "method", "period", "scenario", "n_months"]
    for capital in CAPITALS:
        columns += [f"mean_{capital}", f"nw_t_{capital}", f"sharpe_{capital}"]
    for factor_set in factors:
        columns += [f"gate_alpha_{factor_set}", f"gate_t_{factor_set}"]
    columns.append("pass")
    return pd.DataFrame(rows, columns=columns)


# --------------------------------------------------------------------------------------
# Break-even and answer
# --------------------------------------------------------------------------------------
def breakeven_table(replication: pd.DataFrame, e1: pd.DataFrame) -> pd.DataFrame:
    """The top-20 employed break-even spread by decade, replication and E1 joined.

    A decade covered by both sources (the 2000s, where the replication ends in 2002-12 and
    E1 starts in 2003-01) is their month-weighted mean.  Spreads are in basis points and
    the paper's 81 bp is carried beside them.
    """
    def by_decade(frame: pd.DataFrame | None) -> dict[str, tuple[float, int]]:
        if frame is None or frame.empty:
            return {}
        part = frame[(frame["portfolio"].astype(str) == DEFAULT_PORTFOLIO)
                     & (frame["capital"].astype(str) == "employed")]
        return {
            str(row["decade"]): (float(row["breakeven_spread"]), int(row["n_months"]))
            for _, row in part.iterrows()
        }

    replication_decades = by_decade(replication)
    e1_decades = by_decade(e1)
    rows = []
    for decade in DECADES:
        rep = replication_decades.get(decade)
        ext = e1_decades.get(decade)
        available = []
        for candidate in (rep, ext):
            if candidate is None:
                continue
            value, months = candidate
            if np.isfinite(value) and months:
                available.append((value, months))
        if available:
            combined = (sum(value * months for value, months in available)
                        / sum(months for _value, months in available))
        else:
            combined = float("nan")
        rows.append({
            "decade": decade,
            "portfolio": DEFAULT_PORTFOLIO,
            "capital": "employed",
            "replication_breakeven_bp": (rep[0] * 1e4 if rep else float("nan")),
            "e1_breakeven_bp": (ext[0] * 1e4 if ext else float("nan")),
            "breakeven_bp": combined * 1e4,
            "paper_bp": PAPER_BREAKEVEN_BP,
            "n_months_replication": (rep[1] if rep else 0),
            "n_months_e1": (ext[1] if ext else 0),
        })
    return pd.DataFrame(rows)


def answer_text(master: pd.DataFrame, entries: list[dict], *,
                decision_factor_set: str = "ff5_ind", threshold: float = 1.96) -> str:
    """Two or three sentences naming what passes the decision rule out of sample."""
    out_of_sample = {
        entry["name"]: str(entry["out_of_sample"])
        for entry in entries if entry.get("out_of_sample")
    }
    rows = []
    for _, row in master[master["scenario"] == "S3"].iterrows():
        if out_of_sample.get(row["series"]) == row["period"]:
            rows.append(row)

    def label(row: pd.Series) -> str:
        return row["series"] if row["method"] == "-" else f"{row['series']} {row['method']}"

    def detail(row: pd.Series) -> str:
        alpha = row[f"gate_alpha_{decision_factor_set}"]
        alpha_t = row[f"gate_t_{decision_factor_set}"]
        return (f"{label(row)} (alpha {100 * alpha:.2f}%/month, t = {alpha_t:.2f})")

    passing = [row for row in rows if bool(row["pass"])]
    failing = [row for row in rows if not bool(row["pass"])]
    if passing:
        first = ("Out of sample (2003-01..2026-03), the top-20 wait-one net-of-costs (S3) "
                 f"alpha clears the decision rule under the {decision_factor_set} gate "
                 f"(Newey-West t >= {threshold:.2f}) for "
                 + ", ".join(detail(row) for row in passing) + ".")
    else:
        first = ("Out of sample (2003-01..2026-03), the top-20 wait-one net-of-costs (S3) "
                 f"alpha clears the decision rule under the {decision_factor_set} gate "
                 f"(Newey-West t >= {threshold:.2f}) for none of the series.")
    if failing:
        second = "It fails for " + ", ".join(detail(row) for row in failing) + "."
    else:
        second = "No other out-of-sample series was available to fail it."

    replication = master[(master["series"] == "replication")
                         & (master["scenario"] == "S3")].sort_values("n_months")
    if replication.empty:
        third = "The replication's own net-of-costs series is absent, so there is no in-sample reference."
    else:
        row = replication.iloc[-1]
        alpha = row[f"gate_alpha_{decision_factor_set}"]
        alpha_t = row[f"gate_t_{decision_factor_set}"]
        verdict = "does" if alpha_t >= threshold else "does not"
        third = (f"For reference, the replication's {row['period']} net S3 series has alpha "
                 f"{100 * alpha:.2f}%/month (t = {alpha_t:.2f}) under the same gate, so the "
                 f"paper's rule {verdict} clear that bar in sample.")
    return f"{first} {second} {third}" + "\n"


# --------------------------------------------------------------------------------------
# Reports and figures
# --------------------------------------------------------------------------------------
def _fmt(value, *, percent: bool = False, digits: int = 2) -> str:
    """A table cell: numbers, or ``n/a`` when the value is not finite."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if not np.isfinite(number):
        return "n/a"
    return f"{100 * number:.{digits}f}" if percent else f"{number:.{digits}f}"


def _master_markdown(master: pd.DataFrame, identity: pd.DataFrame, distance: pd.DataFrame,
                     threshold: float, decision_factor_set: str,
                     cross: pd.DataFrame | None = None) -> str:
    """The readable companion of ``master.csv``: the same rows, scenario by scenario."""
    factor_sets = [column[len("gate_alpha_"):] for column in master.columns
                   if column.startswith("gate_alpha_")]
    lines = [
        "# Master comparison: every series gross and net of costs, through one factor gate",
        "",
        "Top-20 portfolio, one-day wait.  S1 is gross, S2 adds the bid-ask spread and",
        "commissions, S3 also adds the borrow fee.  Means and alphas are monthly decimals;",
        "the report shows means and alphas in percent per month.  Newey-West t-statistics",
        f"use {int(ext_config().get('newey_west_lags', 6))} lags; Sharpe ratios are annualised.",
        f"`pass` is true only for S3 when the {decision_factor_set} alpha t-statistic is at",
        f"least {threshold:.2f} (the decision rule: factors and costs both survived).",
        "The gate alphas are on the employed capital base.",
        "",
        "## Identity checks (S1 equals the source series)",
        "",
    ]
    summary = _identity_summary(identity)
    if summary.empty:
        lines.append("(no identity rows)")
    else:
        lines += ["| series | method | portfolios | months | max abs diff | pass |",
                  "|---|---|---|---|---|---|"]
        for _, row in summary.iterrows():
            lines.append(f"| {row['series']} | {row['method']} | {int(row['portfolios'])} | "
                         f"{row['months']} | {row['max_abs_diff']:.3e} | "
                         f"{'yes' if row['passed'] else 'no'} |")
    if not distance.empty:
        lines += ["", "E1 against E2's distance selection (top-20, 2003-01..2026-03):", "",
                  "| capital | months | max abs diff | pass |", "|---|---|---|---|"]
        for _, row in distance.iterrows():
            lines.append(f"| {row['capital']} | {int(row['n_months'])} | "
                         f"{row['max_abs_diff']:.3e} | {'yes' if row['passed'] else 'no'} |")
    if cross is not None and not cross.empty:
        lines += ["", "E3's own net S3 series against the cost model on the same trades:", "",
                  "| method | portfolio | capital | months | max abs diff | pass |",
                  "|---|---|---|---|---|---|"]
        for _, row in cross.iterrows():
            lines.append(f"| {row['method']} | {row['portfolio']} | {row['capital']} | "
                         f"{int(row['n_months'])} | {row['max_abs_diff']:.3e} | "
                         f"{'yes' if row['passed'] else 'no'} |")
    for scenario in SCENARIOS:
        part = master[master["scenario"] == scenario]
        lines += ["", f"## {scenario}", ""]
        if part.empty:
            lines.append("(no rows)")
            continue
        header = ["series", "method", "period", "mean_c (%)", "t_c", "Sharpe_c",
                  "mean_e (%)", "t_e", "Sharpe_e"]
        for factor_set in factor_sets:
            header += [f"alpha {factor_set} (%)", f"t {factor_set}"]
        header.append("pass")
        lines += ["| " + " | ".join(header) + " |",
                  "|" + "|".join("---" for _ in header) + "|"]
        for _, row in part.iterrows():
            cells = [str(row["series"]), str(row["method"]), str(row["period"]),
                     _fmt(row["mean_committed"], percent=True), _fmt(row["nw_t_committed"]),
                     _fmt(row["sharpe_committed"]),
                     _fmt(row["mean_employed"], percent=True), _fmt(row["nw_t_employed"]),
                     _fmt(row["sharpe_employed"])]
            for factor_set in factor_sets:
                cells += [_fmt(row[f"gate_alpha_{factor_set}"], percent=True),
                          _fmt(row[f"gate_t_{factor_set}"])]
            cells.append("yes" if bool(row["pass"]) else "no")
            lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def _figure_cumulative(replication: pd.DataFrame, e1: pd.DataFrame, path: Path,
                       portfolio: str = DEFAULT_PORTFOLIO) -> Path | None:
    """Cumulative top-20 committed gross (S1) against net S3, replication spliced to E1."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    def growth(frame: pd.DataFrame, scenario: str) -> pd.Series:
        series = _series_from(frame, scenario=scenario, portfolio=portfolio,
                              capital="committed")
        return (1.0 + series.fillna(0.0)).cumprod()

    if replication is None or replication.empty or e1 is None or e1.empty:
        print("notice: cumulative figure needs both the replication and E1 costs; skipped")
        return None
    figure, axis = plt.subplots(figsize=(9.0, 4.6))
    splice = _month_end("2003-01")
    for scenario, style in (("S1", "-"), ("S3", "--")):
        left = growth(replication, scenario)
        right = growth(e1, scenario)
        right = right[right.index >= splice]
        if left.empty or right.empty:
            continue
        scaled = right * float(left.iloc[-1])
        combined = pd.concat([left[left.index < splice], scaled])
        axis.plot(combined.index, combined.to_numpy(), style, lw=1.4,
                  label=f"top-20 {scenario}")
    axis.axvline(splice, color="black", lw=0.8, alpha=0.6)
    axis.annotate("replication | E1", xy=(splice, 0.98), xycoords=("data", "axes fraction"),
                  ha="right", va="top", fontsize=8)
    axis.set_ylabel("growth of $1")
    axis.set_title("Top-20 pairs, wait one day, committed capital: gross (S1) vs net (S3), "
                   "1963-07..2026-03")
    axis.grid(alpha=0.2)
    axis.legend(fontsize=8)
    figure.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(path, dpi=130)
    plt.close(figure)
    return path


def _figure_e2(costs: dict, methods: list[str], path: Path,
               portfolio: str = DEFAULT_PORTFOLIO) -> Path | None:
    """Test-period cumulative net S3 by E2 method, ``distance`` drawn as the reference."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    available = [method for method in methods if ("e2", method) in costs]
    if not available:
        print("notice: E2 test figure needs E2 costs; skipped")
        return None
    figure, axes = plt.subplots(1, 2, figsize=(10.5, 4.2), sharey=False)
    for axis, capital in zip(axes, CAPITALS):
        for method in available:
            series = _window(_series_from(costs[("e2", method)], scenario="S3",
                                          portfolio=portfolio, capital=capital),
                             "2003-01", "2026-03")
            if series.empty:
                continue
            growth = (1.0 + series.fillna(0.0)).cumprod()
            reference = method == "distance"
            axis.plot(growth.index, growth.to_numpy(),
                      color="black" if reference else None,
                      lw=2.2 if reference else 1.2,
                      label=f"{method} (reference)" if reference else method)
        axis.set_title(f"top-20, {capital}", fontsize=9)
        axis.set_ylabel("growth of $1")
        axis.grid(alpha=0.2)
        axis.legend(fontsize=7)
        axis.tick_params(labelsize=7)
    figure.suptitle("E2 test period (2003-01..2026-03): cumulative net S3 by method, "
                    "distance as the reference", fontsize=10)
    figure.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(path, dpi=130)
    plt.close(figure)
    return path


def _figure_breakeven(table: pd.DataFrame, path: Path) -> Path | None:
    """Break-even effective spread by decade against the paper's 81 bp."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    if table.empty:
        print("notice: break-even figure needs the costs tables; skipped")
        return None
    figure, axis = plt.subplots(figsize=(8.0, 4.0))
    axis.bar(table["decade"], table["breakeven_bp"], color="#4c78a8", alpha=0.85)
    axis.axhline(PAPER_BREAKEVEN_BP, color="black", ls="--", lw=1.0,
                 label=f"paper: {PAPER_BREAKEVEN_BP:.0f} bp")
    axis.set_ylabel("break-even effective spread (bp)")
    axis.set_title("Break-even effective spread by decade, top-20 employed capital")
    axis.grid(axis="y", alpha=0.2)
    axis.legend(fontsize=8)
    figure.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(path, dpi=130)
    plt.close(figure)
    return path


def _read_csv_if_present(path: Path) -> pd.DataFrame:
    """The CSV, or an empty frame when the experiment has not written it."""
    return pd.read_csv(path) if path.exists() else pd.DataFrame()


# --------------------------------------------------------------------------------------
# Assembly and entry point
# --------------------------------------------------------------------------------------
def _load_inputs(entries: list[dict]) -> tuple[dict, dict, dict]:
    """Read every series and every costs table that the config says is present."""
    sources: dict[tuple[str, str], pd.DataFrame] = {}
    methods_by_entry: dict[str, list[str]] = {}
    for entry in entries:
        source = pd.read_parquet(_series_path(entry))
        methods = _methods(entry, source)
        methods_by_entry[entry["name"]] = methods
        for method in methods:
            part = source if method == "-" else source[source["method"].astype(str) == method]
            sources[(entry["name"], method)] = part.reset_index(drop=True)

    costs: dict[tuple[str, str], pd.DataFrame] = {}
    for entry in entries:
        for method in methods_by_entry[entry["name"]]:
            label = _costs_label(entry, method)
            path = _costs_path(label)
            if not path.exists():
                if entry.get("optional"):
                    print(f"notice: optional costs {label!r} are absent; skipped")
                    continue
                raise FileNotFoundError(
                    f"costs {_display(path)} are absent; run "
                    "`python scripts/04_extend.py compare --build`")
            costs[(entry["name"], method)] = pd.read_parquet(path)
    return sources, methods_by_entry, costs


def _factor_frames(names: list[str]) -> dict[str, pd.DataFrame]:
    """The gate's factor sets, read through the gate module (one copy of the estimator)."""
    from project.extension import gate

    return {name: gate.factor_frame(name) for name in names}


def _print_identity(identity: pd.DataFrame, distance: pd.DataFrame,
                    cross: pd.DataFrame | None = None) -> None:
    """The identity check's output, as the proof pastes it."""
    print("\nIdentity checks (costs S1 against the source series):")
    summary = _identity_summary(identity)
    for _, row in summary.iterrows():
        print(f"  {row['series']:<12} {row['method']:<15} {int(row['portfolios'])} portfolios"
              f" x 2 capitals, {row['months']} months, "
              f"max |difference| {row['max_abs_diff']:.3e} "
              f"({'pass' if row['passed'] else 'FAIL'})")
    if not distance.empty:
        print("E1 against E2 distance (top-20, 2003-01..2026-03):")
        for _, row in distance.iterrows():
            print(f"  {row['capital']:<10} {int(row['n_months'])} months, "
                  f"max |difference| {row['max_abs_diff']:.3e} "
                  f"({'pass' if row['passed'] else 'FAIL'})")
    if cross is not None and not cross.empty:
        print("E3 net S3 against the cost model (same trades):")
        for _, row in cross.iterrows():
            print(f"  {row['method']:<15} {row['portfolio']}/{row['capital']:<10} "
                  f"{int(row['n_months'])} months, max |difference| "
                  f"{row['max_abs_diff']:.3e} ({'pass' if row['passed'] else 'FAIL'})")


def assemble(entries: list[dict]) -> int:
    """Assemble the master table, the answer, the break-even table and the figures."""
    config = ext_config(EXPERIMENT)
    try:
        present = select_present(entries)
        sources, methods_by_entry, costs = _load_inputs(present)
    except FileNotFoundError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if not costs:
        print("error: no cost series to compare", file=sys.stderr)
        return 2

    tables = results_dir(EXPERIMENT, "tables")
    figures = results_dir(EXPERIMENT, "figures")

    identity = identity_checks(present, sources, costs)
    identity.to_csv(tables / "identity.csv", index=False)
    distance = distance_agreement(sources)
    if not distance.empty:
        distance.to_csv(tables / "distance_agreement.csv", index=False)
    cross = s3_cross_check(present, costs)
    if not cross.empty:
        cross.to_csv(tables / "s3_cross_check.csv", index=False)
    _print_identity(identity, distance, cross)
    failed = identity[~identity["passed"]]
    if len(failed):
        print(f"\nerror: {len(failed)} identity checks failed (see identity.csv); the net "
              "series do not come from the source series", file=sys.stderr)
        return 1

    factor_sets = [str(name) for name in config.get("gate_factor_sets", [])]
    factors = _factor_frames(factor_sets)
    threshold = float(ext_config("gate")["alpha_t_threshold"])
    lags = int(ext_config().get("newey_west_lags", 6))
    decision_factor_set = str(config.get("decision_factor_set", "ff5_ind"))
    master = assemble_master(
        present, methods_by_entry, costs, factors,
        portfolio=str(config.get("portfolio", DEFAULT_PORTFOLIO)),
        wait=int(config.get("wait", DEFAULT_WAIT)), threshold=threshold, lags=lags,
        decision_factor_set=decision_factor_set)
    master.to_csv(tables / "master.csv", index=False)
    (tables / "master.md").write_text(
        _master_markdown(master, identity, distance, threshold, decision_factor_set,
                         cross))
    (tables / "answer.md").write_text(
        answer_text(master, present, decision_factor_set=decision_factor_set,
                    threshold=threshold))

    replication_costs = _read_csv_if_present(
        results_dir("costs", "tables") / "replication_breakeven_by_decade.csv")
    e1_costs = _read_csv_if_present(
        results_dir("costs", "tables") / "e1_breakeven_by_decade.csv")
    breakeven = breakeven_table(replication_costs, e1_costs)
    breakeven.to_csv(tables / "breakeven.csv", index=False)

    replication_frame = costs.get(("replication", "-"), pd.DataFrame())
    e1_frame = costs.get(("e1", "-"), pd.DataFrame())
    e2_methods = methods_by_entry.get("e2", [])
    _figure_cumulative(replication_frame, e1_frame,
                       figures / "cumulative_top20_gross_vs_net.png")
    _figure_e2(costs, e2_methods, figures / "e2_test_cumulative_net_s3.png")
    _figure_breakeven(breakeven, figures / "breakeven_by_decade.png")

    passed = master[master["pass"]]
    print(f"\nmaster: {len(master)} rows -> {_display(tables / 'master.csv')}")
    print(f"  S3 rows passing the {decision_factor_set} gate (t >= {threshold:.2f}): "
          f"{len(passed)}")
    for _, row in passed.iterrows():
        print(f"    {row['series']:<12} {row['method']:<15} {row['period']:<12} "
              f"t = {row[f'gate_t_{decision_factor_set}']:.2f}")
    print(f"  identity: {len(identity)} rows, all pass")
    print(f"  break-even: {_display(tables / 'breakeven.csv')}")
    print(f"  answer: {_display(tables / 'answer.md')}")
    print(f"  figures: {_display(figures)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    """``python scripts/04_extend.py compare [--build] [--workers N]``."""
    parser = argparse.ArgumentParser(
        prog="04_extend.py compare",
        description="One master table: every series gross and net of costs, through the "
                    "same factor gate.")
    parser.add_argument("--build", action="store_true",
                        help="create missing inputs through the other experiments' mains")
    parser.add_argument("--workers", type=int, default=3,
                        help="workers for the builds compare drives (default 3, node cap 4)")
    args = parser.parse_args(argv)

    workers = max(1, min(int(args.workers), 4))
    if workers != args.workers:
        print(f"note: {args.workers} workers requested; the node cap is 4, using {workers}")
    entries = _entries()
    if args.build:
        status = build_inputs(entries, workers)
        if status:
            return status
    return assemble(entries)


if __name__ == "__main__":  # pragma: no cover - the driver runs this through 04_extend
    raise SystemExit(main())
