"""E3: machine-learning pair ranking (proposal section 8).

The paper ranks a cohort's pairs by formation distance.  This experiment keeps the same
candidate pool and the same simulation, and only replaces the *ranking*: a model trained on
formation-window features scores each of the top ``candidates`` distance pairs and the top
``portfolio_size`` by score form the portfolio.

What is learned
---------------
Rows are candidate pairs at the end of a formation window (top ``candidates`` = 200 by
distance, built by :mod:`project.extension.ml_features`).  The target is each pair's six-month
return per dollar of committed capital, computed from the paper's own rule by the shared
runner (wait 1) and, by default, net of the S3 trading costs of
:mod:`project.extension.costs` -- the same trades, the same cost model, so E3's label and the
cost tables agree.  ``gross_6m_return`` stays available (``--target gross_6m_return``).  The
auxiliary target is ``converged``: at least one trade of the pair closed by convergence.

No look-ahead
-------------
Every feature is a function of the formation window only (see
:mod:`project.extension.ml_features`).  A model ranking cohort ``c`` trains only on cohorts
whose six-month label window ended **before** ``c``'s formation end: with ``t`` a training
cohort and ``c`` the ranked one, ``t + 5 < c - 1``, i.e. ``t <= c - 7``.  Retraining happens
every ``retrain_every_months`` cohorts and the fitted model ranks every cohort until the next
retrain point, so a target cohort never sees a label that was not public at its formation
end.  The cross-validation folds add a further ``cv_purge_months`` gap between a fold's
training label window and its validation block.

Model selection
---------------
Each model's grid is scored by expanding-window cross-validation inside the train split (the
scores are logged, not used to choose) and then, for every configuration, by the
validate-split (1996-2002) top-20 **net** Sharpe of the portfolio the configuration would
have traded -- the selection metric the config fixes, chosen before the run.  The best
configuration per model is kept, and the best model on that metric is the chosen one.  The
locked test split is simulated once, after that choice, and only reported.

Evaluation
----------
Rank IC (Spearman of predicted and realised return per cohort, then averaged with a
Newey-West t), top-20 mean/t/Sharpe on committed and employed capital, the difference from
the distance baseline with a stationary-bootstrap (Politis-Romano) 95% CI, turnover, and the
Deflated Sharpe Ratio (Bailey and Lopez de Prado 2014) over the configurations tried.

Caches and rebuilding
---------------------
The feature, label, drag and prediction caches each carry a manifest
(:mod:`project.extension.manifest`) recording what they were built from: the E3
configuration block, the upstream runner selection's manifest, the cost configuration and
the source of the modules that build them (and, for features, the Amihud cache's manifest).
A cache whose manifest is absent or differs is deleted and rebuilt from scratch, and
nothing in it is reused; a current one is read as it is.  The feature cache also clears its
upstream ``e3_candidates`` runner selection, so the runner rebuilds the feature tables
instead of skipping the cohorts.  ``GGR_FORCE_REBUILD=1`` makes every check fail and
rebuilds every cache.  Code outside the modules a manifest names (``project.extension.ml``,
``ml_features``, ``costs``) is not tracked: after changing it, set ``GGR_FORCE_REBUILD=1``
once.

Usage::

    python scripts/04_extend.py e3 --stage all --workers 4
    python scripts/04_extend.py e3 --stage evaluate          # re-read the caches
    python scripts/04_extend.py e3 --target gross_6m_return  # the pre-cost pipeline
"""

from __future__ import annotations

import argparse
import contextlib
import itertools
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from importlib import metadata
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

from project.evaluation import overlap_average, summary_stats
from project.extension import cache_dir, ext_config, manifest, ml_features, results_dir, runner
from project.extension.ml_features import FEATURE_COLUMNS
from project.node_limits import MAX_CORES
from project.paths import ROOT

EXPERIMENT = "e3"

#: The target the models regress on: the pair's six-month return per $1 of committed capital,
#: gross or net of the S3 cost model.
TARGET_GROSS = "gross_6m_return"
TARGET_NET = "net_s3_6m_return"
TARGETS = (TARGET_GROSS, TARGET_NET)

#: The models, in the proposal's order.
MODELS = ("elastic_net", "logit", "random_forest", "lightgbm", "mlp")

#: The node's per-job core budget (:data:`project.node_limits.MAX_CORES`): at most this
#: many shard workers or fit threads.
MAX_WORKERS = MAX_CORES
MAX_THREADS = MAX_CORES
#: The random forest's default fit threads: 4 keeps a node's temperature and its other
#: jobs in bounds (8 threads ran the DGX Spark nodes at 96-97 C); up to ``--threads 6`` is
#: opt-in.  The scores do not depend on the thread count.
DEFAULT_THREADS = 4

#: The node's per-job core budget for independent fits: one single-threaded subprocess shard
#: per fit, so the fits use whole cores instead of Python threads (the estimators release the
#: GIL unevenly, and joblib's thread pool needs the read-only ``/dev/shm``).  The scores do
#: not depend on it: every fit sees the same rows in the same order, whatever runs it.
MAX_FIT_WORKERS = MAX_CORES
#: The default number of concurrent fits: the same four cores the Makefile gives a job.
DEFAULT_FIT_WORKERS = 4

#: The modules whose source turns the panel into predictions: the walk-forward fitting and
#: scoring (:mod:`project.extension.ml`), the feature matrix and month index it reads
#: (:mod:`project.extension.ml_features`), and the month arithmetic that places every
#: training cutoff (:mod:`project.extension.runner`).  A change to any of them must rebuild
#: the predictions even when the upstream caches still carry their old digests.
PREDICTION_CODE_MODULES: tuple[str, ...] = (
    "project.extension.ml",
    "project.extension.ml_features",
    "project.extension.runner",
)

#: The distributions whose installed version decides a fitted score: the estimators and the
#: numeric stack they run on.
PREDICTION_PACKAGES: tuple[str, ...] = (
    "numpy",
    "pandas",
    "scikit-learn",
    "scipy",
    "lightgbm",
)

#: The runner selection that builds the candidate features and labels.
CANDIDATE_SELECTION = "e3_candidates"

#: The baseline and the distance-equivalent check selection names in the runner cache.
DISTANCE = "distance"
DISTANCE_EQUIVALENT = "distance_equiv"

#: Cohorts per shard file (the runner's convention: small shards surface a failure early).
#: The validate-window simulation gets its own runner cache: the main ``e3`` cache is
#: stamped with the locked-test end month by ``--stage features``, and the runner refuses to
#: mix two end months in one cache.
VALIDATE_CACHE = f"{EXPERIMENT}_validate"

SHARD_COHORTS = 12

#: Months of a cohort's label window (the paper's six-month trading period).
LABEL_MONTHS = 6

#: The minimum number of training cohorts before the first model ranking.
MIN_TRAIN_COHORTS = 36

#: A cohort's rank IC needs at least this many candidates to mean anything.
MIN_IC_PAIRS = 10

#: Bootstrap draws and the seed the config may override.
DEFAULT_BOOTSTRAP = {"draws": 10_000, "expected_block_months": 6, "seed": 4576}


# --------------------------------------------------------------------------------------
# Months and paths
# --------------------------------------------------------------------------------------
def month_index(month) -> int:
    """A ``(year, month)`` pair as one integer month count."""
    return ml_features.month_index(month)


def month_of(index: int) -> tuple[int, int]:
    """The ``(year, month)`` of an integer month count (the inverse of :func:`month_index`)."""
    return ml_features.month_of(index)


def month_label(month) -> str:
    """``YYYY-MM`` for a ``(year, month)`` pair or a label."""
    if isinstance(month, str):
        return month
    return f"{int(month[0]):04d}-{int(month[1]):02d}"


def parse_month(label: str) -> tuple[int, int]:
    """The ``(year, month)`` of a ``YYYY-MM`` label."""
    year, month = str(label).split("-")[:2]
    return int(year), int(month)


def cohort_list(start, end) -> list[tuple[int, int]]:
    """Every cohort month in ``[start, end]``."""
    return runner.cohort_months(runner.as_month(start), runner.as_month(end))


def features_root() -> Path:
    return cache_dir(EXPERIMENT) / "features"


def labels_root() -> Path:
    return cache_dir(EXPERIMENT) / "labels"


def drags_root() -> Path:
    return cache_dir(EXPERIMENT) / "drags"


def predictions_root() -> Path:
    return cache_dir(EXPERIMENT) / "predictions"


def selections_root() -> Path:
    return cache_dir(EXPERIMENT) / "selections"


def selection_dir(name: str) -> Path:
    return selections_root() / name


def selection_path(name: str, month) -> Path:
    return selection_dir(name) / f"{month_label(month)}.parquet"


def drag_path(name: str, month) -> Path:
    return drags_root() / name / f"{month_label(month)}.parquet"


def prediction_path(name: str, month) -> Path:
    return predictions_root() / name / f"{month_label(month)}.parquet"


def _write_frame(frame: pd.DataFrame, path: Path) -> Path:
    """Write a parquet atomically: a shard worker may be interrupted mid-run."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp.parquet")
    frame.to_parquet(temporary, index=False)
    temporary.replace(path)
    return path


def _empty_pairs() -> pd.DataFrame:
    """The empty ``select_pairs`` frame (the runner's columns)."""
    return pd.DataFrame({
        "rank": pd.Series(dtype=np.int64),
        "permno_1": pd.Series(dtype=np.int64),
        "permno_2": pd.Series(dtype=np.int64),
        "distance": pd.Series(dtype=float),
        "sigma": pd.Series(dtype=float),
    })


# --------------------------------------------------------------------------------------
# Manifests: what each cache was built from
# --------------------------------------------------------------------------------------
def _manifest_digest(path: Path) -> str | None:
    """The digest of the stored manifest at ``path``, or ``None`` when there is none."""
    stored = manifest.read(path)
    return None if stored is None else stored.get("digest")


def _runner_manifest_digest(cache_name: str, selection: str) -> str | None:
    """The digest of the runner cache manifest an E3 cache was built from."""
    return _manifest_digest(cache_dir("runner") / cache_name / selection / "manifest.json")


def _amihud_manifest_digest() -> str | None:
    """The digest of the Amihud cache manifest the feature tables were built from."""
    return _manifest_digest(ml_features.amihud_manifest_path())


def features_manifest_path() -> Path:
    return features_root() / "manifest.json"


def labels_manifest_path() -> Path:
    return labels_root() / "manifest.json"


def drags_manifest_path(name: str) -> Path:
    return drags_root() / name / "manifest.json"


def _features_inputs_digest(siccodes=None) -> str:
    """The parts of the feature cache that decide what a feature table contains.

    Carried in the ``e3_candidates`` selection's spec, so the runner rebuilds the cohorts
    (and rewrites the features) when the E3 configuration, any module the feature code
    executes, any factor or SIC input it reads, or the Amihud inputs change.
    """
    dependencies = ml_features.candidate_feature_dependencies(siccodes)
    return manifest.digest({
        "config": ext_config(EXPERIMENT),
        "code": dependencies["code"],
        "files": dependencies["files"],
        "amihud": _amihud_manifest_digest(),
    })


def features_manifest(cache_name: str = EXPERIMENT) -> dict:
    """What the feature tables in ``cache_dir("e3")/features`` were built from."""
    dependencies = ml_features.candidate_feature_dependencies()
    return manifest.build(
        "e3-features",
        config=ext_config(EXPERIMENT),
        runner=_runner_manifest_digest(cache_name, CANDIDATE_SELECTION),
        code=dependencies["code"],
        files=dependencies["files"],
        amihud=_amihud_manifest_digest(),
    )


def labels_manifest(cache_name: str = EXPERIMENT) -> dict:
    """What the label files in ``cache_dir("e3")/labels`` were built from."""
    return manifest.build(
        "e3-labels",
        config=ext_config(EXPERIMENT),
        runner=_runner_manifest_digest(cache_name, CANDIDATE_SELECTION),
        costs=ext_config("costs"),
        code=manifest.code_identity(["project.extension.costs", "project.extension.ml"]),
    )


def drags_manifest(name: str, cache_name: str = EXPERIMENT) -> dict:
    """What one selection's cost-drag files were built from."""
    return manifest.build(
        "e3-drags",
        config=ext_config(EXPERIMENT),
        runner=_runner_manifest_digest(cache_name, name),
        costs=ext_config("costs"),
        code=manifest.code_identity(["project.extension.costs", "project.extension.ml"]),
    )


def _rebuild_reason(path: Path, wanted: dict) -> str | None:
    """``None`` when the cache is current, else a line naming what changed."""
    if manifest.force_rebuild():
        return "forced"
    changed = manifest.differences(manifest.read(path), wanted)
    if not changed:
        return None
    return "manifest absent" if changed == ["absent"] else "changed: " + ", ".join(changed)


def _clear_parquet(directory: Path) -> None:
    """Delete one cache directory's parquet files (and nothing outside it)."""
    directory = Path(directory)
    if directory.is_dir():
        for path in directory.glob("*.parquet"):
            path.unlink()


def _clear_runner_selection(cache_name: str, selection: str) -> None:
    """Delete one runner selection's cache, so the runner rebuilds the features."""
    directory = cache_dir("runner") / cache_name / selection
    if directory.is_dir():
        shutil.rmtree(directory)


def _feature_cohort_label(month) -> str:
    """``YYYY-MM`` for a cohort given as a label or a ``(year, month)`` pair."""
    return runner.month_label(runner.as_month(month))


def _feature_file_problem(month) -> str | None:
    """``None`` when a cohort's feature table exists and its parquet metadata reads."""
    path = ml_features.feature_path(runner.as_month(month))
    if not path.exists():
        return "missing"
    try:
        import pyarrow.parquet as pq

        metadata = pq.ParquetFile(path).metadata
        if metadata is None:  # pragma: no cover - a parquet file always has a footer
            return "unreadable (no parquet metadata)"
    except (OSError, ValueError) as error:
        return f"unreadable ({error})"
    return None


def _prepare_features_cache(cache_name: str = EXPERIMENT, cohorts=None) -> bool:
    """Clear a stale feature cache, or only the requested cohorts that lack a table.

    ``cohorts`` is the range the caller is about to build (months or ``YYYY-MM`` labels).
    When the manifest is current, every requested cohort must have a readable feature table:
    the runner directory of a cohort that does not is deleted, so the runner rebuilds
    exactly that cohort, and the names are printed.  With ``cohorts=None`` the manifest alone
    decides, as before.  Returns True when something must be rebuilt.
    """
    path = features_manifest_path()
    wanted = features_manifest(cache_name)
    reason = _rebuild_reason(path, wanted)
    if reason is not None:
        print(f"E3 feature cache: {reason}; rebuilding", flush=True)
        _clear_parquet(features_root())
        _clear_runner_selection(cache_name, CANDIDATE_SELECTION)
        return True
    incomplete: list[str] = []
    for month in cohorts or []:
        if _feature_file_problem(month) is None:
            continue
        label = _feature_cohort_label(month)
        incomplete.append(label)
        directory = cache_dir("runner") / cache_name / CANDIDATE_SELECTION / label
        if directory.is_dir():
            shutil.rmtree(directory)
        feature = ml_features.feature_path(runner.as_month(month))
        if feature.exists():
            feature.unlink()
    if incomplete:
        print("E3 feature cache: manifest current but feature tables missing for "
              f"{', '.join(incomplete)}; deleted those runner cohorts", flush=True)
        return True
    print("E3 feature cache: reused", flush=True)
    return False


def _require_feature_files(cohorts) -> None:
    """Raise when the runner finished without a readable feature table for a cohort."""
    problems = []
    for month in cohorts:
        problem = _feature_file_problem(month)
        if problem is not None:
            problems.append(f"{_feature_cohort_label(month)} ({problem})")
    if problems:
        raise RuntimeError("the feature cache is incomplete after the runner: "
                           + ", ".join(problems))


def _write_features_manifest(cache_name: str = EXPERIMENT) -> None:
    """Record what the feature cache now holds (after the runner has written it)."""
    manifest.write(features_manifest_path(), features_manifest(cache_name))


def candidate_spec(cfg: dict, *, siccodes=None) -> runner.SelectionSpec:
    """The ``e3_candidates`` runner selection :func:`stage_features` builds.

    The spec carries :func:`_features_inputs_digest`, so the runner's manifest (and the
    labels, drags and predictions built on it) changes whenever a feature dependency does.
    """
    params: dict = {"candidates": int(cfg.get("candidates", 200))}
    params["features"] = _features_inputs_digest(siccodes)
    if siccodes is not None:
        params["siccodes"] = str(siccodes)
    return runner.SelectionSpec(
        CANDIDATE_SELECTION,
        "project.extension.ml_features:candidate_selection_factory",
        params)


# --------------------------------------------------------------------------------------
# Targets
# --------------------------------------------------------------------------------------
def costs_available() -> bool:
    """Whether the merged S3 cost model can be imported."""
    try:
        from project.extension import costs as _costs  # noqa: F401
    except ModuleNotFoundError:  # pragma: no cover - the module is on main
        return False
    return True


def resolve_target(cfg: dict, requested: str | None = None) -> str:
    """The target to train on: the request, else the config's, else gross.

    ``net_s3_6m_return`` needs :mod:`project.extension.costs`; before that module lands the
    run falls back to ``gross_6m_return`` and says so, instead of failing half way through a
    long build.
    """
    name = str(requested or cfg.get("target") or TARGET_GROSS)
    if name not in TARGETS:
        raise ValueError(f"unknown target {name!r}; known: {', '.join(TARGETS)}")
    if name == TARGET_NET and not costs_available():
        print(f"warning: {name} needs project.extension.costs, which is not on this branch; "
              f"using {TARGET_GROSS}", file=sys.stderr)
        return TARGET_GROSS
    return name


# --------------------------------------------------------------------------------------
# Labels and cost drags of one cached cohort
# --------------------------------------------------------------------------------------
def cohort_labels(cohort_dir: Path, label: str, target: str = TARGET_NET,
                  with_costs: bool = True) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Per-pair labels and per-portfolio cost drags of one runner-cached cohort.

    ``cohort_dir`` is the runner's cache directory for the candidates selection; it holds
    ``pairs.parquet``, ``w1_trades.parquet`` and ``monthly.parquet``.  The gross label of a
    pair is the sum of its trade payoffs over the six-month window (the paper's per-$1
    committed-capital return: the runner's committed portfolio is the mean of these).  The
    net label subtracts the merged cost model's ``cost_total`` of the same trades, and the
    drags are the cost model's monthly per-portfolio, per-capital drags.
    """
    pairs = pd.read_parquet(cohort_dir / "pairs.parquet")
    ranks = pd.Index(pairs["rank"].to_numpy(np.int64), name="rank")
    trades_path = cohort_dir / "w1_trades.parquet"
    trades = pd.read_parquet(trades_path) if trades_path.exists() else pd.DataFrame()

    info: dict = {"trades": {}, "drags": {}}
    if with_costs and len(trades):
        from project.extension import costs as cost_model

        info = cost_model.cohort_costs(cohort_dir, label, ext_config("costs"))
    per_trade = info["trades"].get(1)
    if per_trade is None or len(per_trade) == 0:
        per_trade = trades

    labels = pd.DataFrame(index=ranks)
    if len(per_trade):
        grouped = per_trade.groupby("rank")
        labels["gross_6m_return"] = grouped["payoff"].sum()
        if "cost_total" in per_trade.columns:
            net = (per_trade["payoff"] - per_trade["cost_total"]).groupby(per_trade["rank"]).sum()
            labels[TARGET_NET] = net
        else:
            labels[TARGET_NET] = labels["gross_6m_return"]
        labels["converged"] = grouped["reason"].apply(
            lambda reasons: bool((reasons == "converged").any()))
        labels["n_trades"] = grouped.size()
    else:
        labels["gross_6m_return"] = 0.0
        labels[TARGET_NET] = 0.0
        labels["converged"] = False
        labels["n_trades"] = 0
    # A candidate that never traded contributes nothing to any portfolio: its labels are
    # zero and it did not converge.
    labels = labels.fillna({"gross_6m_return": 0.0, TARGET_NET: 0.0, "n_trades": 0})
    labels["converged"] = labels["converged"].eq(True)
    labels["n_trades"] = labels["n_trades"].astype(int)
    labels = labels.reset_index()
    labels.insert(0, "cohort", label)

    drags = _drag_rows(info.get("drags") or {})
    drags.insert(0, "cohort", label)
    return labels, drags


def _drag_rows(drags: dict) -> pd.DataFrame:
    """The cost model's ``{(portfolio, capital, component): Series}`` as tidy rows."""
    rows: list[dict] = []
    for (portfolio, capital, component), series in drags.items():
        for month_end, value in series.items():
            rows.append({"portfolio": portfolio, "capital": capital, "component": component,
                         "month_end": pd.Timestamp(month_end), "drag": float(value)})
    columns = ["portfolio", "capital", "component", "month_end", "drag"]
    return pd.DataFrame(rows, columns=columns)


def build_labels_and_drags(cohorts, selections, *, workers: int = 4,
                           write_labels: bool = True,
                           cache_name: str = EXPERIMENT) -> None:
    """Run the label/cost pass over ``cohorts`` for each cached selection, in shards.

    ``cache_name`` is the runner cache the trades were simulated into: the main ``e3``
    cache for the full period, ``e3_validate`` for the validate-window simulation.

    The label cache and each selection's drag cache have a manifest; a stale one is cleared
    (only its own directory) and its cohorts are rebuilt, and the manifest is written once
    every requested cohort of it is cached.  A current cache is reused, and a cohort whose
    file is missing is rebuilt without clearing the rest.
    """
    cohorts = list(cohorts)
    selections = list(selections)
    if not cohorts or not selections:
        return

    wanted_labels = None
    stale_labels = False
    if write_labels and CANDIDATE_SELECTION in selections:
        wanted_labels = labels_manifest(cache_name)
        reason = _rebuild_reason(labels_manifest_path(), wanted_labels)
        if reason is not None:
            print(f"E3 label cache: {reason}; rebuilding", flush=True)
            _clear_parquet(labels_root())
            stale_labels = True

    wanted_drags: dict[str, dict] = {}
    stale_drags: set[str] = set()
    for name in selections:
        wanted_drags[name] = drags_manifest(name, cache_name)
        reason = _rebuild_reason(drags_manifest_path(name), wanted_drags[name])
        if reason is not None:
            print(f"E3 drag cache {name!r}: {reason}; rebuilding", flush=True)
            _clear_parquet(drags_root() / name)
            stale_drags.add(name)

    needed: set[str] = set(stale_drags)
    if wanted_labels is not None and (
            stale_labels
            or any(not (labels_root() / f"{month_label(month)}.parquet").exists()
                   for month in cohorts)):
        needed.add(CANDIDATE_SELECTION)
    for name in selections:
        if name not in needed and any(
                not drag_path(name, month).exists() for month in cohorts):
            needed.add(name)

    tasks = [(month, name) for name in selections if name in needed for month in cohorts]
    if not tasks:
        print("E3 labels and drags: reused", flush=True)
        return
    shard_dir = Path(tempfile.mkdtemp(prefix="ggr-e3-labels-"))
    batches = _deal(tasks, workers)
    payloads = []
    for index, batch in enumerate(batches):
        path = shard_dir / f"shard-{index:02d}.json"
        path.write_text(json.dumps({
            "tasks": [[int(month[0]), int(month[1]), name] for month, name in batch],
            "write_labels": bool(write_labels),
            "cache_name": cache_name,
        }) + "\n")
        payloads.append((path, batch))
    _supervise(payloads, workers, "labels")
    shutil.rmtree(shard_dir, ignore_errors=True)

    if stale_labels and wanted_labels is not None and all(
            (labels_root() / f"{month_label(month)}.parquet").exists() for month in cohorts):
        manifest.write(labels_manifest_path(), wanted_labels)
    for name in sorted(stale_drags):
        if all(drag_path(name, month).exists() for month in cohorts):
            manifest.write(drags_manifest_path(name), wanted_drags[name])



def _deal(tasks, workers: int) -> list[list]:
    """Round-robin small shards, as the runner deals cohorts to its workers."""
    size = max(1, min(SHARD_COHORTS, -(-len(tasks) // (max(1, workers) * 4))))
    count = max(1, -(-len(tasks) // size))
    batches: list[list] = [[] for _ in range(count)]
    for index, task in enumerate(tasks):
        batches[index % count].append(task)
    return batches


def _shard_command(path: Path) -> list[str]:
    """The child command line: this interpreter through the extension entry point."""
    return [sys.executable, str(ROOT / "scripts" / "04_extend.py"), EXPERIMENT,
            "--shard", str(path)]


def _supervise(payloads, workers: int, kind: str) -> None:
    """Launch the shard children ``workers`` at a time and fail on the first bad status."""
    env = dict(os.environ)
    for variable in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
                     "NUMEXPR_NUM_THREADS", "NUMBA_NUM_THREADS"):
        env.setdefault(variable, "1")
    running: list[tuple[subprocess.Popen, Path, list, object]] = []
    errors: list[str] = []
    pending = list(payloads)
    started = time.perf_counter()
    done = 0
    total = sum(len(batch) for _, batch in pending)
    try:
        with contextlib.ExitStack() as logs:
            while pending or running:
                while pending and len(running) < workers and not errors:
                    path, batch = pending.pop(0)
                    log = path.with_suffix(".log")
                    handle = logs.enter_context(log.open("wb"))
                    proc = subprocess.Popen(_shard_command(path), stdout=handle,
                                            stderr=subprocess.STDOUT, env=env, cwd=str(ROOT))
                    running.append((proc, path, batch, handle))
                if not running:
                    break
                time.sleep(0.1)
                for entry in list(running):
                    proc, path, batch, handle = entry
                    if proc.poll() is None:
                        continue
                    running.remove(entry)
                    handle.close()
                    code = proc.returncode
                    for month, name in batch:
                        status = path.parent / f"status-{month_label(month)}-{name}.json"
                        try:
                            payload = json.loads(status.read_text())
                        except (OSError, ValueError):
                            errors.append(
                                f"{name} {month_label(month)}: no status file "
                                f"(shard exited {code}); see {path.with_suffix('.log')}")
                            continue
                        if not payload.get("ok"):
                            errors.append(
                                f"{name} {month_label(month)}: {payload.get('error')}")
                        else:
                            done += 1
                    if done and done % 200 < len(batch):
                        print(f"  {kind}: {done}/{total} in "
                              f"{time.perf_counter() - started:.0f}s", flush=True)
    except BaseException:
        for proc, _, _, _ in running:
            if proc.poll() is None:
                proc.terminate()
        raise
    if errors:
        raise RuntimeError(f"{len(errors)} {kind} task(s) failed; first:\n{errors[0]}")
    print(f"  {kind}: {done}/{total} in {time.perf_counter() - started:.0f}s", flush=True)


def _run_label_shard(path: Path) -> int:
    """The shard child: build the labels/drags of its tasks, writing one status per task."""
    payload = json.loads(Path(path).read_text())
    cache = cache_dir("runner") / payload.get("cache_name", EXPERIMENT)
    for year, month, name in payload["tasks"]:
        label = month_label((int(year), int(month)))
        cohort_dir = cache / name / label
        try:
            if not cohort_dir.exists():
                raise FileNotFoundError(f"runner cache lacks {cohort_dir}")
            labels, drags = cohort_labels(cohort_dir, label)
            if payload.get("write_labels") and name == CANDIDATE_SELECTION:
                _write_frame(labels, labels_root() / f"{label}.parquet")
            _write_frame(drags, drags_root() / name / f"{label}.parquet")
        except Exception:  # noqa: BLE001 - reported to the parent through the status file
            (Path(path).parent / f"status-{label}-{name}.json").write_text(json.dumps(
                {"ok": False, "error": traceback.format_exc()[-3000:]}))
            return 1
        (Path(path).parent / f"status-{label}-{name}.json").write_text(
            json.dumps({"ok": True}))
    return 0


# --------------------------------------------------------------------------------------
# The panel
# --------------------------------------------------------------------------------------
def load_labels(cohorts=None) -> pd.DataFrame:
    """Every cached cohort's per-pair labels."""
    root = labels_root()
    labels = sorted(path.stem for path in root.glob("*.parquet")) if cohorts is None \
        else [month_label(month) for month in cohorts]
    frames = [pd.read_parquet(root / f"{label}.parquet")
              for label in labels if (root / f"{label}.parquet").exists()]
    if not frames:
        return pd.DataFrame(columns=["cohort", "rank", "gross_6m_return", TARGET_NET,
                                     "converged", "n_trades"])
    return pd.concat(frames, ignore_index=True)


def load_panel(cohorts=None) -> pd.DataFrame:
    """Features and labels joined on ``(cohort, rank)``, with a month index column."""
    features = ml_features.load_features(None if cohorts is None else
                                         [month_label(month) for month in cohorts])
    labels = load_labels(cohorts)
    if features.empty or labels.empty:
        return pd.DataFrame(columns=[*ml_features.KEY_COLUMNS, *FEATURE_COLUMNS,
                                     "gross_6m_return", TARGET_NET, "converged", "n_trades"])
    panel = features.merge(labels, on=["cohort", "rank"], how="inner")
    panel["month_index"] = panel["cohort"].map(lambda label: month_index(parse_month(label)))
    return panel


# --------------------------------------------------------------------------------------
# Models
# --------------------------------------------------------------------------------------
def config_grid(cfg: dict) -> list[tuple[str, int, dict]]:
    """``[(model, index, params)]`` from the config's grid, in a fixed order."""
    grid = cfg.get("grid") or {}
    out: list[tuple[str, int, dict]] = []
    for model in cfg.get("models", MODELS):
        for index, params in enumerate(grid.get(model, [{}])):
            out.append((model, index, dict(params)))
    return out


def config_name(model: str, index: int) -> str:
    """The stable, filesystem-safe name of one grid point."""
    return f"{model}__{index:02d}"


def build_estimator(model: str, params: dict, *, seed: int, n_jobs: int = 1):
    """The scikit-learn / LightGBM estimator of one grid point, plus its preprocessing.

    ``n_jobs`` is the random forest's fit thread count (scikit-learn's thread pool, no new
    processes).  Every tree's seed is drawn from ``random_state`` before the pool starts and
    each tree is grown on its own, so the fitted forest does not depend on ``n_jobs``.  The
    other models keep one thread: a multi-threaded LightGBM is not shown to give identical
    scores.
    """
    from sklearn.impute import SimpleImputer
    from sklearn.neural_network import MLPRegressor
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    impute = ("impute", SimpleImputer(strategy="median"))
    scale = ("scale", StandardScaler())
    if model == "elastic_net":
        from sklearn.linear_model import ElasticNet

        return Pipeline([
            impute, scale,
            ("model", ElasticNet(alpha=float(params.get("alpha", 1e-4)),
                                 l1_ratio=float(params.get("l1_ratio", 0.5)),
                                 max_iter=5000, random_state=seed)),
        ])
    if model == "logit":
        from sklearn.linear_model import LogisticRegression

        return Pipeline([
            impute, scale,
            ("model", LogisticRegression(C=float(params.get("C", 0.1)), max_iter=2000,
                                         random_state=seed)),
        ])
    if model == "random_forest":
        from sklearn.ensemble import RandomForestRegressor

        return Pipeline([
            impute,
            ("model", RandomForestRegressor(
                n_estimators=int(params.get("n_estimators", 300)),
                max_depth=int(params.get("max_depth", 8)),
                min_samples_leaf=int(params.get("min_samples_leaf", 50)),
                random_state=seed, n_jobs=max(1, int(n_jobs)))),
        ])
    if model == "lightgbm":
        from lightgbm import LGBMRegressor

        return LGBMRegressor(
            n_estimators=int(params.get("n_estimators", 300)),
            num_leaves=int(params.get("num_leaves", 15)),
            learning_rate=float(params.get("learning_rate", 0.05)),
            min_child_samples=int(params.get("min_child_samples", 50)),
            subsample=0.8, subsample_freq=1, colsample_bytree=0.8,
            random_state=seed, n_jobs=1, verbose=-1)
    if model == "mlp":
        return Pipeline([
            impute, scale,
            ("model", MLPRegressor(
                hidden_layer_sizes=tuple(params.get("hidden_layer_sizes", (32, 16))),
                alpha=float(params.get("alpha", 1e-3)), max_iter=200, batch_size=512,
                learning_rate_init=1e-3, random_state=seed, early_stopping=False)),
        ])
    raise KeyError(f"unknown model {model!r}; known: {', '.join(MODELS)}")


def fit_scores(model: str, params: dict, train: pd.DataFrame, test: pd.DataFrame, *,
               target: str, seed: int, n_jobs: int = 1) -> np.ndarray:
    """Fit one grid point on ``train`` and score ``test``.

    The logit fits the auxiliary target ``converged`` and returns its probability; every
    other model regresses ``target``.  Both are a score per candidate: only the ordering
    inside a cohort matters.

    ``n_jobs`` threads fit a random forest (see :func:`build_estimator`); it always predicts
    on one thread, because a threaded ``ForestRegressor.predict`` adds the trees' outputs in
    completion order, which can change the last bit of a score.
    """
    columns = list(FEATURE_COLUMNS)
    x_train = train[columns].to_numpy(dtype=float)
    x_test = test[columns].to_numpy(dtype=float)
    estimator = build_estimator(model, params, seed=seed, n_jobs=n_jobs)
    if model == "logit":
        y_train = train["converged"].to_numpy(dtype=float)
        estimator.fit(x_train, y_train)
        return estimator.predict_proba(x_test)[:, 1]
    y_train = train[target].to_numpy(dtype=float)
    estimator.fit(x_train, y_train)
    if model == "random_forest":
        estimator.set_params(model__n_jobs=1)
    return estimator.predict(x_test)


# --------------------------------------------------------------------------------------
# The walk-forward schedule
# --------------------------------------------------------------------------------------
def training_cutoff(month, purge: int = 0):
    """The latest cohort a model ranking ``month`` may train on.

    A cohort's label window is its six trading months, so the label window of cohort ``t``
    ends at ``t + 5``.  For the ranking to be out of sample that end must fall strictly
    before the ranked cohort's formation end, the month before it: ``t + 5 < month - 1``,
    i.e. ``t <= month - 7``.  ``purge`` adds a further gap between the training label window
    and the ranked cohort's trading window, used by the cross-validation folds.
    """
    return runner.shift_month(runner.as_month(month), -(7 + max(0, int(purge))))


def training_frame(panel: pd.DataFrame, month, purge: int = 0) -> pd.DataFrame:
    """The panel rows a ranking at ``month`` may train on."""
    cutoff = month_index(training_cutoff(month, purge))
    return panel[panel["month_index"] <= cutoff]


def first_predictable(cohorts, min_train: int = MIN_TRAIN_COHORTS):
    """The first cohort with at least ``min_train`` admissible training cohorts."""
    for month in cohorts:
        cutoff = month_index(training_cutoff(month))
        count = sum(1 for other in cohorts if month_index(other) <= cutoff)
        if count >= int(min_train):
            return month
    return None


def retrain_schedule(cohorts, every: int, min_train: int = MIN_TRAIN_COHORTS) -> dict:
    """``{cohort: retrain point}`` for every cohort a model can rank.

    The retrain points are the first predictable cohort and then every ``every`` cohorts;
    a cohort ranked between two points uses the earlier model.  The schedule depends only on
    the full cohort list, so a run over a subset of the period builds exactly the models a
    full run would.
    """
    months = list(cohorts)
    first = first_predictable(months, min_train)
    if first is None:
        return {}
    start = months.index(first)
    schedule: dict = {}
    point = None
    for position in range(start, len(months)):
        if (position - start) % max(1, int(every)) == 0:
            point = months[position]
        schedule[months[position]] = point
    return schedule


def _scored_columns(target: str) -> list[str]:
    """The columns of a scored frame: the panel keys, the label and the score."""
    return ["cohort", "rank", "permno_1", "permno_2", "sigma", "distance", "score", target]


def _empty_scored(target: str) -> pd.DataFrame:
    """A scored frame with no rows, carrying the columns a fit would write."""
    return pd.DataFrame(columns=_scored_columns(target))


def _fit_groups(targets, schedule) -> dict:
    """``{retrain point: [target cohort, ...]}`` in the schedule's order."""
    by_point: dict = {}
    for cohort in targets:
        point = schedule.get(tuple(cohort))
        if point is not None:
            by_point.setdefault(tuple(point), []).append(tuple(cohort))
    return by_point


def _score_point(panel: pd.DataFrame, model: str, params: dict, point, cohorts, *,
                 target: str, seed: int, n_jobs: int = 1) -> pd.DataFrame | None:
    """One retrain point's fit and scores, exactly as :func:`walk_forward` computes them.

    The training frame is every panel row the cutoff admits, in panel order, and the test
    frame is the panel rows of the point's cohorts, also in panel order: a shard that
    computes one point on its own reproduces the serial frame bit for bit.
    """
    train = training_frame(panel, point)
    test = panel[panel["cohort"].isin([month_label(cohort) for cohort in cohorts])]
    if len(train) == 0 or len(test) == 0:
        return None
    scores = fit_scores(model, params, train, test, target=target, seed=seed, n_jobs=n_jobs)
    scored = test.loc[:, ["cohort", "rank", "permno_1", "permno_2", "sigma",
                          "distance", target]].copy()
    scored["score"] = scores
    return scored


def _concat_scored(frames, target: str) -> pd.DataFrame:
    """Stack per-point scored frames, skipping the points that had nothing to fit."""
    kept = [frame for frame in frames if frame is not None]
    if not kept:
        return _empty_scored(target)
    return pd.concat(kept, ignore_index=True)


def _fit_cost(panel: pd.DataFrame, point, model: str, purge: int = 0) -> float:
    """A rough relative cost of one fit: the training rows times a per-model weight.

    Only used to deal fits to shards so a random forest does not share a batch with another
    random forest; it never touches a result.
    """
    cutoff = month_index(training_cutoff(point, purge))
    rows = int((panel["month_index"] <= cutoff).sum())
    weight = 1.0 if model == "random_forest" else 0.01
    return max(1.0, rows * weight)


def _deal_fits(tasks: list[dict], workers: int) -> list[list[dict]]:
    """Deal fits to ``workers`` batches, largest estimated cost first, onto the least loaded.

    A random forest dominates the grid, so the batches are balanced by
    :func:`_fit_cost` rather than by task count.
    """
    count = max(1, min(int(workers), len(tasks)))
    batches: list[list[dict]] = [[] for _ in range(count)]
    loads = [0.0] * count
    for task in sorted(tasks, key=lambda task: -task["cost"]):
        index = min(range(count), key=lambda position: loads[position])
        batches[index].append(task)
        loads[index] += task["cost"]
    return [batch for batch in batches if batch]


def _fit_shard_command(path: Path) -> list[str]:
    """The fit child's command line: this interpreter through the extension entry point."""
    return [sys.executable, str(ROOT / "scripts" / "04_extend.py"), EXPERIMENT,
            "--fit-shard", str(path)]


def _run_fit_shards(payloads, workers: int, kind: str) -> None:
    """Launch the fit children ``workers`` at a time and fail on the first bad status."""
    env = dict(os.environ)
    for variable in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
                     "NUMEXPR_NUM_THREADS", "NUMBA_NUM_THREADS"):
        env.setdefault(variable, "1")
    running: list[tuple[subprocess.Popen, Path, int, object]] = []
    errors: list[str] = []
    pending = list(payloads)
    started = time.perf_counter()
    done = 0
    total = sum(count for _, count in pending)
    try:
        with contextlib.ExitStack() as logs:
            while pending or running:
                while pending and len(running) < workers and not errors:
                    path, count = pending.pop(0)
                    handle = logs.enter_context(path.with_suffix(".log").open("wb"))
                    proc = subprocess.Popen(_fit_shard_command(path), stdout=handle,
                                            stderr=subprocess.STDOUT, env=env, cwd=str(ROOT))
                    running.append((proc, path, count, handle))
                if not running:
                    break
                time.sleep(0.1)
                for entry in list(running):
                    proc, path, count, handle = entry
                    if proc.poll() is None:
                        continue
                    running.remove(entry)
                    handle.close()
                    if proc.returncode != 0:
                        log = path.with_suffix(".log").read_text(errors="replace")[-3000:]
                        errors.append(f"{kind} shard {path.name} exited {proc.returncode}:\n"
                                      f"{log}")
                    else:
                        done += count
                        print(f"  {kind}: {done}/{total} fits in "
                              f"{time.perf_counter() - started:.0f}s", flush=True)
    except BaseException:
        for proc, _, _, _ in running:
            if proc.poll() is None:
                proc.terminate()
        raise
    if errors:
        raise RuntimeError(f"{len(errors)} {kind} shard(s) failed; first:\n{errors[0]}")
    print(f"  {kind}: {done}/{total} fits in {time.perf_counter() - started:.0f}s", flush=True)


def _run_fits(panel: pd.DataFrame, tasks: list[dict], *, workers: int,
              kind: str) -> dict:
    """Compute independent fits in subprocess shards and return ``{task key: frame}``.

    The panel is written once and each shard loads it once, so a shard that fits several
    points reads the features once.  A task whose point had no rows to fit maps to ``None``.
    """
    workers = max(1, min(int(workers), len(tasks)))
    workdir = Path(tempfile.mkdtemp(prefix=f"ggr-e3-{kind}-"))
    try:
        panel_path = workdir / "panel.pkl"
        panel.to_pickle(panel_path)
        for position, task in enumerate(tasks):
            task["panel"] = str(panel_path)
            task["out"] = str(workdir / f"out-{position:04d}.parquet")
        batches = _deal_fits(tasks, workers)
        payloads = []
        for index, batch in enumerate(batches):
            path = workdir / f"shard-{index:02d}.json"
            path.write_text(json.dumps([
                {key: value for key, value in task.items() if key not in ("key", "cost")}
                for task in batch]) + "\n")
            payloads.append((path, len(batch)))
        _run_fit_shards(payloads, workers, kind)
        frames = {}
        for task in tasks:
            path = Path(task["out"])
            frames[task["key"]] = pd.read_parquet(path) if path.exists() else None
        return frames
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _fit_task_frame(panel: pd.DataFrame, task: dict) -> pd.DataFrame | None:
    """The scored frame of one fit-shard task."""
    target = str(task["target"])
    seed = int(task["seed"])
    n_jobs = int(task.get("n_jobs", 1))
    kind = str(task["kind"])
    if kind == "walk_forward":
        return _score_point(panel, task["model"], task["params"], tuple(task["point"]),
                            [tuple(cohort) for cohort in task["cohorts"]],
                            target=target, seed=seed, n_jobs=n_jobs)
    if kind == "cross_validate":
        return _cv_fold_frame(panel, task["model"], task["params"],
                              [tuple(cohort) for cohort in task["cohorts"]],
                              int(task["purge"]), target=target, seed=seed, n_jobs=n_jobs)
    raise KeyError(f"unknown fit kind {kind!r}")


def _run_fit_shard(path: Path) -> int:
    """The fit child: load the panel once, then write one scored frame per task."""
    payload = json.loads(Path(path).read_text())
    panel = pd.read_pickle(payload[0]["panel"])
    for task in payload:
        try:
            frame = _fit_task_frame(panel, task)
        except Exception:  # noqa: BLE001 - reported to the parent through the log
            print(traceback.format_exc()[-3000:], file=sys.stderr, flush=True)
            return 1
        if frame is not None:
            frame.to_parquet(task["out"], index=False)
    return 0


def walk_forward(panel: pd.DataFrame, model: str, params: dict, *, schedule: dict,
                 targets, target: str, seed: int, n_jobs: int = 1,
                 workers: int = 1) -> pd.DataFrame:
    """Score every target cohort with the model trained at its retrain point.

    ``workers`` fits the retrain points in independent subprocess shards, each on one thread:
    the fits are independent and every one of them sees the same training rows in the same
    order, so the concatenated scores are identical to the serial run.  With ``workers=1``
    the fits run here, on ``n_jobs`` threads (a threaded random forest; the scores do not
    depend on it).
    """
    by_point = _fit_groups(targets, schedule)
    points = sorted(by_point)
    if not points:
        return _empty_scored(target)
    if int(workers) <= 1 or len(points) <= 1:
        frames = [_score_point(panel, model, params, point, by_point[point],
                               target=target, seed=seed, n_jobs=n_jobs)
                  for point in points]
        return _concat_scored(frames, target)
    tasks = [{"kind": "walk_forward", "model": model, "params": params,
              "point": list(point), "cohorts": [list(cohort) for cohort in by_point[point]],
              "target": target, "seed": seed, "n_jobs": 1, "key": point,
              "cost": _fit_cost(panel, point, model)} for point in points]
    produced = _run_fits(panel, tasks, workers=workers, kind="fits")
    return _concat_scored([produced[point] for point in points], target)



# --------------------------------------------------------------------------------------
# From scores to a selection
# --------------------------------------------------------------------------------------
def rank_selection(scores, candidates: pd.DataFrame, portfolio_size: int) -> pd.DataFrame:
    """The top ``portfolio_size`` candidates by score, renumbered from 1.

    Ties break on ``(permno_1, permno_2)`` so the result is deterministic.  With
    ``scores = -distance`` this is exactly the paper's distance top-N, which is the
    distance-equivalence check.
    """
    frame = candidates.reset_index(drop=True)
    values = np.asarray(scores, dtype=float)
    order = np.lexsort((frame["permno_2"].to_numpy(), frame["permno_1"].to_numpy(), -values))
    top = frame.iloc[order[:int(portfolio_size)]]
    out = top.loc[:, ["permno_1", "permno_2", "distance", "sigma"]].reset_index(drop=True)
    out.insert(0, "rank", np.arange(1, len(out) + 1, dtype=np.int64))
    return out


def top_label_mean(frame: pd.DataFrame, label: str, portfolio_size: int) -> float:
    """The mean ``label`` of the top-``portfolio_size`` rows by ``score``.

    The same ordering rule as :func:`rank_selection` (ties on ``permno_1`` then
    ``permno_2``), read off the frame directly so no rank renumbering can mis-map it.
    """
    values = np.asarray(frame["score"], dtype=float)
    order = np.lexsort((frame["permno_2"].to_numpy(), frame["permno_1"].to_numpy(), -values))
    chosen = frame[label].to_numpy(dtype=float)[order[:int(portfolio_size)]]
    chosen = chosen[np.isfinite(chosen)]
    return float(chosen.mean()) if len(chosen) else float("nan")


def _package_versions() -> dict[str, str | None]:
    """The installed version of each distribution in :data:`PREDICTION_PACKAGES`.

    A distribution that is not installed is recorded as ``None``: the stamp then changes
    when it appears, and a model that needs it fails in :func:`build_estimator` rather than
    here.
    """
    versions: dict[str, str | None] = {}
    for distribution in PREDICTION_PACKAGES:
        try:
            versions[distribution] = metadata.version(distribution)
        except metadata.PackageNotFoundError:
            versions[distribution] = None
    return versions


def _prediction_stamp(name: str, model: str, params: dict, target: str, cohorts,
                      *, seed: int | None = None) -> dict:
    """What a prediction file was produced from, so a stale file is never reused.

    Besides the configuration, target and cohorts, it records the random ``seed`` the scores
    are computed with, the source of the modules that turn the panel into predictions
    (:data:`PREDICTION_CODE_MODULES`), the installed versions of the packages they fit
    (:data:`PREDICTION_PACKAGES`) and the feature and label caches the panel came from: a
    rebuilt upstream cache, a new seed, an edited estimator or a new scikit-learn all
    invalidate the predictions.

    The drags are deliberately not part of the stamp.  A selection's drags are written
    *after* its predictions (``stage_select`` predicts, then simulates and builds the drags;
    ``stage_walkforward`` writes the full-period drags after the full-period predictions), so
    a drag digest here would stamp a file with a digest of an artifact derived from it, and
    the next run would see the drags it has just written and rebuild unchanged predictions.
    Predictions never read the drags: the target is a label, and the labels digest covers the
    cost model that builds it.
    """
    return {"name": name, "model": model, "params": params, "target": target,
            "cohorts": [month_label(cohort) for cohort in cohorts],
            "seed": seed,
            "code": manifest.code_identity(PREDICTION_CODE_MODULES),
            "packages": _package_versions(),
            "features": _manifest_digest(features_manifest_path()),
            "labels": _manifest_digest(labels_manifest_path())}


def _require_current_upstream(stage: str) -> None:
    """Stop ``stage`` unless the feature and label caches the predictions read are current.

    ``--stage select`` and ``--stage walkforward`` read the feature and label caches without
    building them.  Reading a stale one would train on inputs its own manifest says are gone,
    and would stamp the new predictions with an upstream digest that is already out of date,
    so the stage stops instead: only the stage that rebuilds the cache may run first.

    Currency is the stored manifest against the one the builder would write today, and the
    check ignores ``GGR_FORCE_REBUILD``.  Force means "rebuild what this stage builds": a
    forced run of the features and labels stages leaves both caches current, so select and
    walkforward must run, and they recompute their own predictions because
    :func:`cached_predictions` refuses to reuse a cache under force.
    """
    checks = (("features", features_manifest_path(), features_manifest()),
              ("labels", labels_manifest_path(), labels_manifest()))
    stale: list[tuple[str, str]] = []
    for name, path, wanted in checks:
        changed = manifest.differences(manifest.read(path), wanted)
        if changed:
            stale.append((name, "manifest absent" if changed == ["absent"]
                          else "changed: " + ", ".join(changed)))
    if not stale:
        return
    found = "; ".join(f"the {name} cache is {reason}" for name, reason in stale)
    rebuild = " and ".join(f"--stage {name}" for name, _ in stale)
    raise RuntimeError(f"{stage}: {found}, so the predictions must not be computed from it; "
                       f"run {rebuild} first")


def cached_predictions(name: str, model: str, params: dict, target: str, cohorts,
                       scope: str, *, seed: int | None = None) -> pd.DataFrame | None:
    """The cached predictions of a configuration, or ``None`` if they must be rebuilt.

    ``seed`` is the seed the caller would compute with: predictions computed with another
    seed are a miss.  A stamp written before the seed, code and package parts existed cannot
    equal the wanted stamp, so those predictions are rebuilt too, never trusted.
    """
    if manifest.force_rebuild():
        return None
    frame_path = predictions_root() / name / f"{scope}.parquet"
    stamp_path = predictions_root() / name / f"{scope}.json"
    if not frame_path.exists() or not stamp_path.exists():
        return None
    try:
        stamp = json.loads(stamp_path.read_text())
    except json.JSONDecodeError:
        return None
    if stamp != _prediction_stamp(name, model, params, target, cohorts, seed=seed):
        return None
    return pd.read_parquet(frame_path)


def write_predictions(name: str, scored: pd.DataFrame, *, model: str, params: dict,
                      target: str, cohorts, scope: str,
                      seed: int | None = None) -> None:
    """Cache one configuration's predictions together with their stamp."""
    _write_frame(scored, predictions_root() / name / f"{scope}.parquet")
    stamp_path = predictions_root() / name / f"{scope}.json"
    stamp_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = stamp_path.with_suffix(".tmp.json")
    temporary.write_text(json.dumps(
        _prediction_stamp(name, model, params, target, cohorts, seed=seed),
        sort_keys=True) + "\n")
    temporary.replace(stamp_path)


def write_selections(name: str, scored: pd.DataFrame, portfolio_size: int) -> None:
    """Write one selection file per cohort from a scored frame."""
    for cohort, group in scored.groupby("cohort", sort=True):
        top = rank_selection(group["score"].to_numpy(), group, portfolio_size)
        _write_frame(top, selection_path(name, parse_month(cohort)))


def model_selection_factory(*, name: str, portfolio_size: int = 20,
                            selection: str = ""):
    """The runner selection: the model's top-``portfolio_size`` pairs of this cohort.

    The scores are precomputed by :func:`write_selections`; a cohort before the first
    predictable month has no file and returns the empty selection, so the runner reports no
    portfolio for it and the overlap average uses the cohorts the model could rank.
    ``selection`` is the digest of those selection files, carried by :func:`model_spec` so
    the runner's manifest changes when they do; the factory reads the files themselves.
    """
    del portfolio_size, selection  # the file already holds exactly the selected pairs

    def select(prices, context) -> pd.DataFrame:
        path = selection_path(name, (context.year, context.month))
        if not path.exists():
            return _empty_pairs()
        return pd.read_parquet(path)

    return select


def model_spec(name: str) -> runner.SelectionSpec:
    """The subprocess-rebuildable spec of one model selection.

    The spec carries the digest of the selection files under ``selection_dir(name)``, so a
    new model, a retrained score or a changed selection under the same name changes the
    runner's manifest and rebuilds that selection's cache.
    """
    params: dict = {"name": name}
    directory = selection_dir(name)
    if directory.exists():
        params["selection"] = manifest.digest(manifest.files_identity(directory))
    return runner.SelectionSpec(name, "project.extension.ml:model_selection_factory", params)


# --------------------------------------------------------------------------------------
# Cross-validation inside train
# --------------------------------------------------------------------------------------
def _rank_ic(group: pd.DataFrame, label: str) -> float:
    """Spearman correlation of score and label inside one cohort."""
    values = group[[ "score", label]].dropna()
    if len(values) < MIN_IC_PAIRS:
        return float("nan")
    left = values["score"].rank().to_numpy()
    right = values[label].rank().to_numpy()
    if left.std() == 0.0 or right.std() == 0.0:
        return float("nan")
    return float(np.corrcoef(left, right)[0, 1])


def rank_ic_frame(scored: pd.DataFrame, label: str) -> pd.DataFrame:
    """Per-cohort rank IC of a scored frame."""
    rows = [{"cohort": cohort, "ic": _rank_ic(group, label), "pairs": len(group)}
            for cohort, group in scored.groupby("cohort", sort=True)]
    return pd.DataFrame(rows)


def _cv_fold_frame(panel: pd.DataFrame, model: str, params: dict, block, purge: int, *,
                   target: str, seed: int, n_jobs: int = 1) -> pd.DataFrame | None:
    """One CV fold's fit and scores, exactly as :func:`cross_validate` computes them."""
    train = training_frame(panel, block[0], purge)
    test = panel[panel["cohort"].isin([month_label(month) for month in block])]
    if len(test) == 0:
        return None
    scores = fit_scores(model, params, train, test, target=target, seed=seed, n_jobs=n_jobs)
    scored = test.loc[:, ["cohort", "rank", "permno_1", "permno_2", "sigma",
                          "distance", target]].copy()
    scored["score"] = scores
    return scored


def _cv_fold_scores(frame: pd.DataFrame, target: str, portfolio_size: int):
    """The finite per-cohort rank ICs and top-``portfolio_size`` label means of one fold."""
    ics = [ic for ic in rank_ic_frame(frame, target)["ic"] if np.isfinite(ic)]
    tops = []
    for _, group in frame.groupby("cohort"):
        mean = top_label_mean(group, target, portfolio_size)
        if np.isfinite(mean):
            tops.append(mean)
    return ics, tops


def cross_validate(panel: pd.DataFrame, train_cohorts, configs, cfg: dict, *,
                   target: str, seed: int, n_jobs: int = 1,
                   workers: int = 1) -> pd.DataFrame:
    """Expanding-window CV of every grid point inside the train split.

    The train split is cut into ``cv_folds`` contiguous blocks; each fold validates on one
    block and trains on the cohorts whose label window ended at least ``cv_purge_months``
    before the block starts.  A fold with too little training data is skipped.  The scores
    are logged: the configuration choice is made on the validate split, not here.

    ``workers`` fits the (configuration, fold) pairs in independent subprocess shards, each
    single-threaded: the fits are independent and see the same rows in the same order, so
    the scores are identical to the serial run.
    """
    folds = int(cfg.get("cv_folds", 5))
    purge = int(cfg.get("cv_purge_months", 18))
    portfolio_size = int(cfg.get("portfolio_size", 20))
    months = list(train_cohorts)
    blocks = np.array_split(np.arange(len(months)), max(2, folds))
    usable = []
    for block in blocks:
        if len(block) == 0:
            continue
        first = months[int(block[0])]
        train = training_frame(panel, first, purge)
        if train["cohort"].nunique() >= MIN_TRAIN_COHORTS:
            usable.append([months[int(i)] for i in block])
    configs = list(configs)
    tasks = [{"kind": "cross_validate", "model": model, "params": params,
              "cohorts": [list(month) for month in block], "purge": purge,
              "target": target, "seed": seed,
              "n_jobs": 1 if int(workers) > 1 else n_jobs,
              "key": (config_name(model, index), position),
              "cost": _fit_cost(panel, block[0], model, purge)}
             for model, index, params in configs
             for position, block in enumerate(usable)]
    if int(workers) > 1 and len(tasks) > 1:
        produced = _run_fits(panel, tasks, workers=workers, kind="cv")
    else:
        produced = {task["key"]: _cv_fold_frame(
            panel, task["model"], task["params"], [tuple(c) for c in task["cohorts"]],
            purge, target=target, seed=seed, n_jobs=n_jobs) for task in tasks}
    rows: list[dict] = []
    for model, index, params in configs:
        name = config_name(model, index)
        ics: list[float] = []
        tops: list[float] = []
        for position in range(len(usable)):
            scored = produced.get((name, position))
            if scored is None:
                continue
            fold_ics, fold_tops = _cv_fold_scores(scored, target, portfolio_size)
            ics.extend(fold_ics)
            tops.extend(fold_tops)
        rows.append({
            "model": model,
            "config": index,
            "config_name": name,
            "params": json.dumps(params, sort_keys=True),
            "cv_folds": len(usable),
            "cv_rank_ic": float(np.mean(ics)) if ics else float("nan"),
            "cv_top20_label_mean": float(np.mean(tops)) if tops else float("nan"),
        })
        print(f"  cv {name}: ic={rows[-1]['cv_rank_ic']:.4f} "
              f"top20={rows[-1]['cv_top20_label_mean']:.4f}", flush=True)
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------------------
# Validate-split configuration selection
# --------------------------------------------------------------------------------------
def _series(monthly: pd.DataFrame, method: str, *, portfolio: str = "top20",
            capital: str = "employed", wait: int = 1) -> pd.Series:
    """One aggregated series from the shared monthly schema."""
    part = monthly[(monthly["method"] == method) & (monthly["wait"] == wait)
                   & (monthly["portfolio"] == portfolio) & (monthly["capital"] == capital)]
    return pd.Series(part["monthly_return"].to_numpy(),
                     index=pd.DatetimeIndex(part["month_end"])).sort_index()


def _split_mask(series: pd.Series, low: str, high: str) -> pd.Series:
    """Rows of a month-indexed series inside ``[low, high]`` (``YYYY-MM``)."""
    keys = series.index.strftime("%Y-%m")
    return series[(keys >= low) & (keys <= high)]


def drag_series(name: str, cohorts, *, portfolio: str = "top20",
                capital: str = "employed") -> pd.Series:
    """The overlap-averaged S3 drag of one selection over ``cohorts``."""
    frames: dict = {}
    for month in cohorts:
        path = drag_path(name, month)
        if not path.exists():
            continue
        part = pd.read_parquet(path)
        part = part[(part["portfolio"] == portfolio) & (part["capital"] == capital)]
        if part.empty:
            continue
        series = part.groupby("month_end")["drag"].sum().sort_index()
        frames[pd.Timestamp(f"{month_label(month)}-01") + pd.offsets.MonthEnd(0)] = series
    return overlap_average(frames) if frames else pd.Series(dtype=float)


def net_series(gross: pd.Series, name: str, cohorts, *,
               capital: str = "employed") -> pd.Series:
    """A gross monthly series minus its S3 drag (zero where the drag is missing).

    ``capital`` must be the capital basis of ``gross``: the cost model divides the same
    dollars by the selected-pair count (committed) or by the open book (employed), so the
    two bases have different drags.
    """
    drag = drag_series(name, cohorts, capital=capital)
    if gross.empty or drag.empty:
        return gross
    return gross - drag.reindex(gross.index).fillna(0.0)


def sharpe(series: pd.Series) -> float:
    """Annualised Sharpe ratio of a monthly series (mean / sd * sqrt(12))."""
    values = pd.Series(series).dropna()
    if len(values) < 2:
        return float("nan")
    deviation = float(values.std(ddof=1))
    if not np.isfinite(deviation) or deviation == 0.0:
        return float("nan")
    return float(values.mean()) / deviation * np.sqrt(12.0)


def choose_configurations(scores: pd.DataFrame) -> dict:
    """Best validate net Sharpe per model, then the best model overall."""
    chosen: dict = {}
    for model, group in scores.groupby("model", sort=False):
        group = group.sort_values("validate_top20_net_sharpe", ascending=False,
                                  na_position="last")
        chosen[model] = str(group.iloc[0]["config_name"])
    ranking = scores.sort_values("validate_top20_net_sharpe", ascending=False,
                                 na_position="last")
    chosen["model"] = str(ranking.iloc[0]["model"]) if len(ranking) else None
    chosen["config"] = str(ranking.iloc[0]["config_name"]) if len(ranking) else None
    return chosen


# --------------------------------------------------------------------------------------
# Stages
# --------------------------------------------------------------------------------------
def stage_features(cfg: dict, section: dict, args) -> None:
    """Build the candidate features, labels' trades and the distance baseline."""
    start = args.start or section["splits"]["train"][0]
    end = args.end or section["splits"]["test"][1]
    cohorts = cohort_list(start, end)
    # Every shard worker reads the Amihud cache.  Build it here, once, before they start,
    # so they never race to build (and read) the same file, and before the feature manifest
    # is computed (it carries the Amihud cache's digest).
    ml_features.amihud_monthly()
    _prepare_features_cache(EXPERIMENT, cohorts)
    specs = {
        CANDIDATE_SELECTION: candidate_spec(cfg),
        DISTANCE: runner.SelectionSpec(
            DISTANCE, "project.extension.selection:distance_factory"),
    }
    # The simulation always runs to the sample end, so every cohort's trading window is the
    # full six months even when the build is restricted to a range of cohorts.
    print(f"features: cohorts {start}..{end}, selections {list(specs)}", flush=True)
    runner.run_period(start, end, specs, end_month=section["splits"]["test"][1],
                      cache_name=EXPERIMENT, workers=args.workers)
    # A feature table is a side effect of the candidate selection, not part of the runner
    # cohort's completeness contract, so a cohort the runner considers cached can lack one.
    # Fail loudly rather than leave a truncated panel for the models.
    _require_feature_files(cohorts)
    _write_features_manifest(EXPERIMENT)


def stage_labels(cfg: dict, section: dict, args) -> None:
    """Per-pair labels and cost drags of the candidate cohorts."""
    start = args.start or section["splits"]["train"][0]
    end = args.end or section["splits"]["test"][1]
    cohorts = cohort_list(start, end)
    build_labels_and_drags(cohorts, [CANDIDATE_SELECTION], workers=args.workers,
                           write_labels=True)


def fit_workers(args) -> int:
    """The number of concurrent single-threaded fits the caller asked for.

    The CLI defaults ``--fit-workers`` to :data:`DEFAULT_FIT_WORKERS`; callers that drive a
    stage with a minimal namespace (tests, embedders) get the serial path, and any value is
    clamped to ``1..MAX_FIT_WORKERS``.
    """
    return max(1, min(MAX_FIT_WORKERS, int(getattr(args, "fit_workers", 1) or 1)))


def fit_worker_kwargs(args) -> dict:
    """``{"workers": n}`` when fits should run in shards, else nothing.

    Kept out of the call when the stage runs serially so a caller that replaces
    :func:`walk_forward` with a serial fake sees the call it has always seen.
    """
    workers = fit_workers(args)
    return {} if workers <= 1 else {"workers": workers}


def stage_tune(cfg: dict, section: dict, args) -> None:
    """Expanding-window CV of every grid point inside the train split."""
    target = args.target
    cohorts = cohort_list(section["splits"]["train"][0], section["splits"]["train"][1])
    panel = load_panel(cohort_list(args.start or section["splits"]["train"][0],
                                   args.end or section["splits"]["test"][1]))
    table = cross_validate(panel, cohorts, config_grid(cfg), cfg, target=target,
                           seed=args.seed, n_jobs=args.threads,
                           workers=fit_workers(args))
    path = results_dir(EXPERIMENT, "tables") / "cv_scores.csv"
    table.to_csv(path, index=False)
    print(f"wrote {path}", flush=True)


def _simulate_and_score(names, start, end, cfg: dict, args, cohorts, section) -> pd.DataFrame:
    """Simulate every selection over the period and score its validate top-20 net Sharpe."""
    specs = {name: model_spec(name) for name in names}
    rows = runner.run_period(start, end, specs, end_month=end, cache_name=VALIDATE_CACHE,
                             workers=args.workers)
    build_labels_and_drags(cohorts, names, workers=args.workers, write_labels=False,
                           cache_name=VALIDATE_CACHE)
    monthly = runner.aggregate(rows, end_month=end)
    low, high = section["splits"]["validate"]
    out = []
    for name in names:
        gross = _series(monthly, name)
        net = net_series(gross, name, cohorts)
        out.append({
            "config_name": name,
            "months": int(_split_mask(net, low, high).shape[0]),
            "validate_top20_net_sharpe": sharpe(_split_mask(net, low, high)),
            "validate_top20_gross_sharpe": sharpe(_split_mask(gross, low, high)),
        })
    return pd.DataFrame(out)


def stage_select(cfg: dict, section: dict, args) -> None:
    """Walk-forward every grid point over validate, score it, and choose."""
    _require_current_upstream("select")
    target = args.target
    every = int(cfg.get("retrain_every_months", 12))
    portfolio_size = int(cfg.get("portfolio_size", 20))
    all_cohorts = cohort_list(section["splits"]["train"][0], section["splits"]["test"][1])
    validate = cohort_list(*section["splits"]["validate"])
    panel = load_panel(all_cohorts)
    schedule = retrain_schedule(all_cohorts, every)
    targets = [month for month in validate if tuple(month) in schedule]
    configs = config_grid(cfg)
    print(f"select: {len(configs)} configurations over {len(targets)} validate cohorts",
          flush=True)
    for model, index, params in configs:
        name = config_name(model, index)
        scored = cached_predictions(name, model, params, target, targets, "validate",
                                    seed=args.seed)
        if scored is None:
            # The retrain points of one configuration are independent fits; the shards run
            # them concurrently and concatenate them in point order, so the frame is the
            # serial one bit for bit.
            scored = walk_forward(panel, model, params, schedule=schedule, targets=targets,
                                  target=target, seed=args.seed, n_jobs=args.threads,
                                  **fit_worker_kwargs(args))
            write_predictions(name, scored, model=model, params=params, target=target,
                              cohorts=targets, scope="validate", seed=args.seed)
        write_selections(name, scored, portfolio_size)
        print(f"  predicted {name}: {len(scored):,} rows", flush=True)

    names = [config_name(model, index) for model, index, _ in configs]
    scores = _simulate_and_score(names, section["splits"]["validate"][0],
                                 section["splits"]["validate"][1], cfg, args, validate,
                                 section)
    scores = scores.merge(pd.DataFrame([
        {"config_name": config_name(model, index), "model": model, "config": index,
         "params": json.dumps(params, sort_keys=True)}
        for model, index, params in configs]), on="config_name", how="left")
    chosen = choose_configurations(scores)
    scores["chosen"] = scores["config_name"].isin(
        [chosen[model] for model in MODELS if model in chosen])
    scores["chosen_model"] = scores["config_name"] == chosen.get("config")
    tables = results_dir(EXPERIMENT, "tables")
    scores.to_csv(tables / "validate_scores.csv", index=False)
    payload = {"chosen": chosen, "target": target,
               "validate": [str(value) for value in section["splits"]["validate"]]}
    (tables / "selection.json").write_text(json.dumps(payload, indent=2) + "\n")
    print(scores.sort_values("validate_top20_net_sharpe", ascending=False)
          .head(15).to_string(index=False), flush=True)


def stage_walkforward(cfg: dict, section: dict, args) -> None:
    """Re-rank every cohort with the chosen configurations and simulate the portfolios."""
    _require_current_upstream("walkforward")
    target = args.target
    tables = results_dir(EXPERIMENT, "tables")
    selection_file = tables / "selection.json"
    if not selection_file.exists():
        raise FileNotFoundError(f"{selection_file} is missing; run --stage select first")
    selection = json.loads(selection_file.read_text())
    every = int(cfg.get("retrain_every_months", 12))
    portfolio_size = int(cfg.get("portfolio_size", 20))
    all_cohorts = cohort_list(section["splits"]["train"][0], section["splits"]["test"][1])
    panel = load_panel(all_cohorts)
    schedule = retrain_schedule(all_cohorts, every)
    targets = [month for month in all_cohorts if tuple(month) in schedule]

    # Only the chosen configuration is ranked over the locked test period: the other
    # candidates were compared inside validate, and re-running them over 2003-2026 would
    # both cost an hour and invite a second look at the test split.
    names = [selection["chosen"]["config"]] if selection["chosen"].get("config") else []
    configs = {config_name(model, index): (model, params)
               for model, index, params in config_grid(cfg)}
    for name in names:
        model, params = configs[name]
        scored = cached_predictions(name, model, params, target, targets, "all",
                                    seed=args.seed)
        if scored is None:
            scored = walk_forward(panel, model, params, schedule=schedule, targets=targets,
                                  target=target, seed=args.seed, n_jobs=args.threads,
                                  **fit_worker_kwargs(args))
            write_predictions(name, scored, model=model, params=params, target=target,
                              cohorts=targets, scope="all", seed=args.seed)
        write_selections(name, scored, portfolio_size)
        print(f"  predicted {name} over {len(scored):,} rows", flush=True)

    # The distance-equivalent check: the same selection code with the scores replaced by the
    # negative distance must reproduce the paper's distance top-20 exactly.
    for month in all_cohorts:
        features = ml_features.feature_path(month)
        if not features.exists():
            continue
        table = pd.read_parquet(features)
        top = rank_selection(-table["distance"].to_numpy(), table, portfolio_size)
        _write_frame(top, selection_path(DISTANCE_EQUIVALENT, month))

    specs = {name: model_spec(name) for name in names}
    specs[DISTANCE_EQUIVALENT] = model_spec(DISTANCE_EQUIVALENT)
    runner.run_period(section["splits"]["train"][0], section["splits"]["test"][1], specs,
                      end_month=section["splits"]["test"][1], cache_name=EXPERIMENT,
                      workers=args.workers)
    # The S3 drags of the chosen configuration and the baseline, so the net series exist for
    # both splits; the other models' validate net Sharpes were already scored in --stage
    # select (they are the selection metric), and their full-period series stay gross.
    net_names = [name for name in [selection["chosen"].get("config"), DISTANCE] if name]
    build_labels_and_drags(all_cohorts, net_names, workers=args.workers, write_labels=False)


def _rank_ic_table(scored: pd.DataFrame, label: str) -> pd.Series:
    """Per-cohort ICs of one method, indexed by cohort."""
    frame = rank_ic_frame(scored, label)
    return pd.Series(frame["ic"].to_numpy(), index=frame["cohort"])


def _bootstrap(values, *, draws: int, expected_block: int, seed: int) -> dict:
    """Politis-Romano stationary bootstrap of the mean of a monthly series."""
    x = np.asarray(pd.Series(values).dropna(), dtype=float)
    n = len(x)
    if n < 2:
        return {"mean": float("nan"), "ci_low": float("nan"), "ci_high": float("nan"),
                "p_value": float("nan")}
    probability = 1.0 / max(2, int(expected_block))
    generator = np.random.default_rng(int(seed))
    means = np.empty(int(draws))
    for draw in range(int(draws)):
        pieces: list[np.ndarray] = []
        length = 0
        while length < n:
            start = int(generator.integers(n))
            block = int(generator.geometric(probability))
            indices = (start + np.arange(block)) % n
            pieces.append(x[indices])
            length += block
        sample = np.concatenate(pieces)[:n]
        means[draw] = sample.mean()
    lower, upper = np.percentile(means, [2.5, 97.5])
    share_below = float((means <= 0.0).mean())
    share_above = float((means >= 0.0).mean())
    return {"mean": float(x.mean()), "ci_low": float(lower), "ci_high": float(upper),
            "p_value": float(min(1.0, 2.0 * min(share_below, share_above)))}


def deflated_sharpe(returns: pd.Series, trial_sharpes) -> dict:
    """The Deflated Sharpe Ratio of Bailey and Lopez de Prado (2014).

    ``SR0`` is the expected maximum Sharpe of ``N`` independent trials with the trials'
    observed spread, ``E[max SR] = sqrt(Var(SR)) ((1 - g) Z^{-1}(1 - 1/N) + g Z^{-1}(1 -
    1/(N e)))`` with ``g`` Euler-Mascheroni.  The DSR is the probability that the true
    Sharpe exceeds ``SR0``, using the skewness and kurtosis of the monthly returns.  Monthly
    (non-annualised) units throughout.
    """
    values = pd.Series(returns).dropna().to_numpy(dtype=float)
    trials = np.asarray([value for value in trial_sharpes if np.isfinite(value)], dtype=float)
    if len(values) < 12 or len(trials) < 2:
        return {"months": len(values), "sharpe_monthly": float("nan"),
                "sr0_monthly": float("nan"), "dsr": float("nan"), "trials": len(trials)}
    deviation = values.std(ddof=1)
    if deviation == 0.0:
        return {"months": len(values), "sharpe_monthly": float("nan"),
                "sr0_monthly": float("nan"), "dsr": float("nan"), "trials": len(trials)}
    sharpe_hat = float(values.mean() / deviation)
    skew = float(stats.skew(values, bias=False))
    kurtosis = float(stats.kurtosis(values, fisher=False, bias=False))
    trials = trials / np.sqrt(12.0)  # the trials' annualised Sharpes as monthly ones
    variance = float(np.var(trials, ddof=1))
    trials_n = len(trials)
    euler = 0.5772156649015329
    expected_max = np.sqrt(variance) * (
        (1.0 - euler) * stats.norm.ppf(1.0 - 1.0 / trials_n)
        + euler * stats.norm.ppf(1.0 - 1.0 / (trials_n * np.e)))
    denominator = np.sqrt(max(1e-12, 1.0 - skew * sharpe_hat
                               + (kurtosis - 1.0) / 4.0 * sharpe_hat ** 2))
    statistic = (sharpe_hat - expected_max) * np.sqrt(len(values) - 1.0) / denominator
    return {"months": len(values), "sharpe_monthly": sharpe_hat,
            "sr0_monthly": float(expected_max), "dsr": float(stats.norm.cdf(statistic)),
            "trials": trials_n}


def _turnover(selections: dict) -> float:
    """Mean month-to-month turnover of a selection's pair list (1 = complete replacement)."""
    ordered = sorted(selections)
    if len(ordered) < 2:
        return float("nan")
    values = []
    for previous, current in itertools.pairwise(ordered):
        left = {(int(a), int(b)) for a, b in zip(selections[previous]["permno_1"],
                                                  selections[previous]["permno_2"])}
        right = {(int(a), int(b)) for a, b in zip(selections[current]["permno_1"],
                                                   selections[current]["permno_2"])}
        if not left or not right:
            continue
        values.append(1.0 - len(left & right) / max(len(left), len(right)))
    return float(np.mean(values)) if values else float("nan")


def load_selections(name: str, cohorts, *, cache_name: str = EXPERIMENT) -> dict:
    """``{label: selection frame}`` of one method over ``cohorts``.

    Selections written by this module are read from the selections cache; a selection the
    runner built itself (the paper's ``distance``) is read from its runner cache, so the
    turnover table can compare the models with the baseline.
    """
    out = {}
    for month in cohorts:
        path = selection_path(name, month)
        if not path.exists():
            path = (cache_dir("runner") / cache_name / name / month_label(month)
                    / "pairs.parquet")
        if path.exists():
            out[month_label(month)] = pd.read_parquet(path)
    return out


def stage_evaluate(cfg: dict, section: dict, args) -> None:
    """The tables, the distance-equivalence proof and the figures."""
    target = args.target
    tables = results_dir(EXPERIMENT, "tables")
    figures = results_dir(EXPERIMENT, "figures")
    lags = int(section.get("newey_west_lags", 6))
    bootstrap = {**DEFAULT_BOOTSTRAP, **(cfg.get("bootstrap") or {})}
    start, end = section["splits"]["train"][0], section["splits"]["test"][1]
    all_cohorts = cohort_list(start, end)
    splits = section["splits"]
    selection_file = tables / "selection.json"
    selection = json.loads(selection_file.read_text()) if selection_file.exists() else {}
    chosen = selection.get("chosen", {})
    names = [chosen[model] for model in MODELS if model in chosen]

    def unique(items) -> list:
        """The items in order, without repeats (the chosen config is also a grid point)."""
        seen, out = set(), []
        for item in items:
            if item not in seen:
                seen.add(item)
                out.append(item)
        return out
    # The chosen configuration, ranked over the whole sample, plus the paper's ranking and
    # its selection-code twin.
    main_methods = [DISTANCE, DISTANCE_EQUIVALENT, chosen["config"]] if chosen.get(
        "config") else [DISTANCE, DISTANCE_EQUIVALENT]
    waits = runner.settings()["waits"]
    rows = runner.load_monthly(EXPERIMENT, start, end, main_methods, waits=waits)
    # Every grid point, ranked over the validate window only (that is where they were
    # compared; the locked test belongs to the chosen one).
    validate_low, validate_high = splits["validate"]
    candidates = [config_name(model, index) for model, index, _ in config_grid(cfg)]
    try:
        extra = runner.load_monthly(VALIDATE_CACHE, validate_low, validate_high, candidates,
                                    waits=waits)
        extra = extra[~extra["method"].isin(main_methods)]
        rows = pd.concat([rows, extra], ignore_index=True)
    except FileNotFoundError:
        extra = pd.DataFrame()
    monthly = runner.aggregate(rows, end_month=end)
    monthly.to_parquet(tables / "monthly_returns.parquet")

    # Net S3 series: the chosen configuration (its drags were built by the walk-forward
    # stage) and the distance baseline, on the same months.
    net_methods = [name for name in [chosen.get("config"), DISTANCE] if name]

    def net_ok(method: str, split: str) -> bool:
        """Whether a net series exists for this method and split."""
        if method in net_methods:
            return True
        return split == "validate" and method in candidates

    net_rows = []
    for name in net_methods:
        gross = _series(monthly, name)
        if gross.empty:
            continue
        net = net_series(gross, name, all_cohorts)
        frame = pd.DataFrame({"wait": 1, "portfolio": "top20", "capital": "employed",
                              "month_end": net.index, "monthly_return": net.to_numpy(),
                              "method": name})
        net_rows.append(frame)
    if net_rows:
        pd.concat(net_rows, ignore_index=True).to_parquet(
            tables / "monthly_returns_net_s3.parquet")

    # ---- the distance-equivalence proof ---------------------------------------------
    equivalence = []
    for portfolio in ("top5", "top20"):
        for capital in ("committed", "employed"):
            left = _series(monthly, DISTANCE, portfolio=portfolio, capital=capital)
            right = _series(monthly, DISTANCE_EQUIVALENT, portfolio=portfolio,
                            capital=capital)
            if left.empty or right.empty:
                continue
            joined = pd.concat([left, right], axis=1, join="inner").dropna()
            difference = float(np.max(np.abs(joined.iloc[:, 0] - joined.iloc[:, 1]))) \
                if len(joined) else float("nan")
            equivalence.append({"portfolio": portfolio, "capital": capital,
                                "months": len(joined), "max_abs_difference": difference})
    pd.DataFrame(equivalence).to_csv(tables / "distance_equivalence.csv", index=False)

    # ---- summary by split ------------------------------------------------------------
    summary_rows = []
    for method in unique([DISTANCE, *names, *candidates]):
        for split, (low, high) in splits.items():
            for scenario in ("gross", "net_s3"):
                if scenario == "net_s3" and not net_ok(method, split):
                    continue
                for capital in ("committed", "employed"):
                    gross = _series(monthly, method, capital=capital)
                    if gross.empty:
                        continue
                    series = gross if scenario == "gross" else net_series(
                        gross, method, all_cohorts, capital=capital)
                    series = _split_mask(series, low, high)
                    if series.empty:
                        continue
                    stats_row = summary_stats(series, lags)
                    summary_rows.append({
                        "method": method, "split": split, "scenario": scenario,
                        "portfolio": "top20", "capital": capital, "wait": 1,
                        "months": len(series), "mean": float(stats_row["mean"]),
                        "nw_t": float(stats_row["t_stat"]), "sharpe": sharpe(series),
                    })
    pd.DataFrame(summary_rows).to_csv(tables / "summary_by_split.csv", index=False)

    # ---- rank IC ---------------------------------------------------------------------
    panel = load_panel(all_cohorts)
    ic_rows = []
    for method in unique([*names, *candidates]):
        path = predictions_root() / method / "all.parquet"
        if not path.exists():
            path = predictions_root() / method / "validate.parquet"
        if not path.exists():
            continue
        scored = pd.read_parquet(path)
        per_cohort = _rank_ic_table(scored, target)
        for split, (low, high) in splits.items():
            months = [cohort for cohort in per_cohort.index
                      if low <= cohort[:7] <= high and np.isfinite(per_cohort[cohort])]
            values = per_cohort.loc[months] if months else pd.Series(dtype=float)
            if values.empty:
                continue
            stats_row = summary_stats(values, lags)
            ic_rows.append({"method": method, "split": split, "cohorts": len(values),
                            "mean_ic": float(stats_row["mean"]),
                            "nw_t": float(stats_row["t_stat"]),
                            "hit_rate": float((values > 0).mean())})
    pd.DataFrame(ic_rows).to_csv(tables / "rank_ic.csv", index=False)

    # ---- difference from distance ----------------------------------------------------
    difference_rows = []
    for method in unique([*names, *candidates]):
        for split, (low, high) in splits.items():
            for capital in ("committed", "employed"):
                for scenario in ("gross", "net_s3"):
                    if scenario == "net_s3" and not net_ok(method, split):
                        continue
                    left = _series(monthly, method, capital=capital)
                    right = _series(monthly, DISTANCE, capital=capital)
                    if left.empty or right.empty:
                        continue
                    if scenario == "net_s3":
                        left = net_series(left, method, all_cohorts, capital=capital)
                        right = net_series(right, DISTANCE, all_cohorts, capital=capital)
                    joined = pd.concat([left, right], axis=1, join="inner").dropna()
                    joined = _split_mask(joined, low, high)
                    if len(joined) < 3:
                        continue
                    diff = joined.iloc[:, 0] - joined.iloc[:, 1]
                    stats_row = summary_stats(diff, lags)
                    boot = _bootstrap(diff, draws=bootstrap["draws"],
                                      expected_block=bootstrap["expected_block_months"],
                                      seed=bootstrap["seed"])
                    difference_rows.append({
                        "method": method, "baseline": DISTANCE, "split": split,
                        "scenario": scenario, "portfolio": "top20", "capital": capital,
                        "months": len(diff), "mean_diff": float(stats_row["mean"]),
                        "nw_t_diff": float(stats_row["t_stat"]),
                        "boot_ci_low": boot["ci_low"], "boot_ci_high": boot["ci_high"],
                        "boot_p_value": boot["p_value"],
                    })
    pd.DataFrame(difference_rows).to_csv(tables / "difference_vs_distance.csv", index=False)

    # ---- turnover --------------------------------------------------------------------
    turnover_rows = []
    for method in unique([DISTANCE, *names, *candidates]):
        selections = load_selections(method, all_cohorts)
        for split, (low, high) in splits.items():
            in_split = {label: frame for label, frame in selections.items()
                        if low <= label[:7] <= high}
            if not in_split:
                continue
            turnover_rows.append({"method": method, "split": split,
                                  "cohorts": len(in_split),
                                  "mean_turnover": _turnover(in_split)})
    pd.DataFrame(turnover_rows).to_csv(tables / "turnover.csv", index=False)

    # ---- the Deflated Sharpe Ratio ---------------------------------------------------
    scores = pd.read_csv(tables / "validate_scores.csv") if (
        tables / "validate_scores.csv").exists() else pd.DataFrame()
    trials = {}
    for scenario, column in (("gross", "validate_top20_gross_sharpe"),
                             ("net_s3", "validate_top20_net_sharpe")):
        trials[scenario] = (scores[column].dropna().to_numpy()
                            if len(scores) and column in scores else np.array([]))
    dsr_rows = []
    for method in [method for method in unique([*names, *candidates]) if method in net_methods]:
        gross = _series(monthly, method)
        if gross.empty:
            continue
        for split, (low, high) in splits.items():
            for scenario in ("gross", "net_s3"):
                series = gross if scenario == "gross" else net_series(
                    gross, method, all_cohorts)
                series = _split_mask(series, low, high)
                if len(series) < 3:
                    continue
                trial_sharpes = trials[scenario]
                result = deflated_sharpe(series, trial_sharpes)
                dsr_rows.append({"method": method, "split": split, "scenario": scenario,
                                 "configs_tried": len(trial_sharpes),
                                 "months": result["months"],
                                 "sharpe_annual": sharpe(series),
                                 "sr0_annual": result["sr0_monthly"] * np.sqrt(12.0),
                                 "dsr": result["dsr"]})
    pd.DataFrame(dsr_rows).to_csv(tables / "dsr.csv", index=False)

    # ---- configurations tried --------------------------------------------------------
    configs = pd.DataFrame([
        {"model": model, "config": index, "config_name": config_name(model, index),
         "params": json.dumps(params, sort_keys=True),
         "chosen_on": "validate_top20_net_sharpe"}
        for model, index, params in config_grid(cfg)])
    cv_path = tables / "cv_scores.csv"
    if cv_path.exists():
        configs = configs.merge(pd.read_csv(cv_path), on=["model", "config", "config_name",
                                                          "params"], how="left")
    if len(scores):
        configs = configs.merge(scores[["config_name", "validate_top20_net_sharpe",
                                        "validate_top20_gross_sharpe", "chosen",
                                        "chosen_model"]], on="config_name", how="left")
    configs.to_csv(tables / "configs_tried.csv", index=False)

    # ---- figures ---------------------------------------------------------------------
    plot_cumulative(monthly, splits, figures / "cumulative_top20.png", main_methods,
                    title="E3: cumulative top-20 gross return (wait 1, employed capital)")
    plot_cumulative(monthly, splits, figures / "cumulative_top20_validate.png",
                    [DISTANCE, *names], window=splits["validate"],
                    title="E3: cumulative top-20 gross return over validate "
                          "(wait 1, employed capital)")
    plot_cumulative(monthly, splits, figures / "cumulative_top20_net_s3.png",
                    [method for method in main_methods if method in net_methods],
                    title="E3: cumulative top-20 net of S3 costs (wait 1, employed capital)",
                    net=lambda name: net_series(_series(monthly, name), name, all_cohorts))
    plot_importance(panel, cfg, chosen, figures / "feature_importance.png",
                    tables / "feature_importance.csv", target=target, seed=args.seed,
                    train_end=splits["train"][1], n_jobs=args.threads)

    print(f"wrote tables to {tables}", flush=True)
    for name in ("summary_by_split.csv", "rank_ic.csv", "difference_vs_distance.csv",
                 "turnover.csv", "dsr.csv", "distance_equivalence.csv"):
        path = tables / name
        if path.exists():
            print(f"\n{name}\n{pd.read_csv(path).to_string(index=False)}", flush=True)


# --------------------------------------------------------------------------------------
# Figures
# --------------------------------------------------------------------------------------
def plot_cumulative(monthly: pd.DataFrame, splits: dict, path: Path, methods,
                    *, portfolio: str = "top20", capital: str = "employed", wait: int = 1,
                    title: str = "", net=None, window=None) -> Path:
    """Cumulative monthly growth of $1 by method, with the split boundaries marked.

    ``window`` restricts the plot to one split (``("1996-01", "2002-12")``) and starts every
    line from 1.0 at its first month, so methods that were only simulated over that window
    are comparable with the baseline.
    """
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    figure, axis = plt.subplots(figsize=(11, 5.5))
    for method in methods:
        series = _series(monthly, method, portfolio=portfolio, capital=capital, wait=wait)
        if series.empty:
            continue
        if net is not None:
            series = net(method)
        if window is not None:
            series = _split_mask(series, *window)
        if series.empty:
            continue
        axis.plot(series.index, (1.0 + series).cumprod(), label=method, linewidth=1.4)
    for split in () if window is not None else ("validate", "test"):
        if split not in splits:
            continue
        boundary = pd.Timestamp(str(splits[split][0]) + "-01")
        axis.axvline(boundary, color="0.45", linestyle="--", linewidth=1.0)
        axis.annotate(f"{split} starts", xy=(boundary, axis.get_ylim()[1]),
                      xytext=(4, -12), textcoords="offset points", fontsize=8,
                      color="0.35")
    axis.set_title(title or f"E3: cumulative {portfolio} return")
    axis.set_xlabel("month")
    axis.set_ylabel("growth of $1")
    axis.legend(loc="upper left", fontsize=9)
    axis.grid(alpha=0.25)
    figure.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(path, dpi=140)
    plt.close(figure)
    return path


def plot_importance(panel: pd.DataFrame, cfg: dict, chosen: dict, path: Path,
                    table_path: Path, *, target: str, seed: int, train_end: str,
                    n_jobs: int = 1) -> Path:
    """LightGBM gain and random-forest impurity importance of the train-split fit."""
    train = training_frame(panel, parse_month(train_end))
    rows: list[dict] = []
    for model in ("lightgbm", "random_forest"):
        name = chosen.get(model)
        params = None
        for candidate, index, candidate_params in config_grid(cfg):
            if config_name(candidate, index) == name:
                params = candidate_params
                break
        if params is None:
            continue
        estimator = build_estimator(model, params, seed=seed, n_jobs=n_jobs)
        estimator.fit(train[list(FEATURE_COLUMNS)].to_numpy(dtype=float),
                      train[target].to_numpy(dtype=float))
        model_step = estimator.named_steps["model"] if hasattr(estimator, "named_steps") \
            else estimator
        values = np.asarray(model_step.feature_importances_, dtype=float)
        total = values.sum()
        for feature, value in zip(FEATURE_COLUMNS, values):
            rows.append({"model": model, "feature": feature,
                         "importance": float(value / total) if total else float("nan")})
    frame = pd.DataFrame(rows)
    frame.to_csv(table_path, index=False)
    if frame.empty:
        return path

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    figure, axes = plt.subplots(1, 2, figsize=(12, 5.2), sharey=False)
    for axis, (model, group) in zip(axes, frame.groupby("model")):
        group = group.sort_values("importance")
        axis.barh(group["feature"], group["importance"], color="0.35")
        axis.set_title(f"{model} importance (train split)")
        axis.set_xlabel("share of total")
        axis.grid(alpha=0.25, axis="x")
    figure.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(path, dpi=140)
    plt.close(figure)
    return path


# --------------------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------------------
STAGES = ("features", "labels", "tune", "select", "walkforward", "evaluate")


def main(argv: list[str] | None = None) -> int:
    """``python scripts/04_extend.py e3 [options]``: run E3 and write its tables/figures."""
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(prog="04_extend.py e3", description=__doc__)
    parser.add_argument("--stage", default="all",
                        help="all, or one of " + ", ".join(STAGES))
    parser.add_argument("--start", default=None, help="first cohort month YYYY-MM")
    parser.add_argument("--end", default=None, help="last cohort and sample end YYYY-MM")
    parser.add_argument("--workers", type=int, default=None, help=f"shard workers (<= {MAX_WORKERS})")
    parser.add_argument("--threads", type=int, default=DEFAULT_THREADS,
                        help=f"random-forest fit threads (1..{MAX_THREADS}, default "
                             f"{DEFAULT_THREADS}); the scores do not depend on it")
    parser.add_argument("--fit-workers", type=int, default=None,
                        help=f"concurrent single-threaded fits (1..{MAX_FIT_WORKERS}, "
                             f"default {DEFAULT_FIT_WORKERS}); the scores do not depend on it")
    parser.add_argument("--target", default=None, help=", ".join(TARGETS))
    parser.add_argument("--seed", type=int, default=None, help="random seed")
    parser.add_argument("--shard", type=Path, default=None,
                        help="internal: build one shard of labels")
    parser.add_argument("--fit-shard", type=Path, default=None,
                        help="internal: build one shard of model fits")
    args = parser.parse_args(argv)

    if args.shard is not None:
        return _run_label_shard(args.shard)
    if args.fit_shard is not None:
        return _run_fit_shard(args.fit_shard)

    cfg = ext_config(EXPERIMENT)
    section = ext_config()
    args.target = resolve_target(cfg, args.target)
    args.seed = int(args.seed if args.seed is not None
                    else section.get("random_seed", 4576))
    args.workers = int(args.workers if args.workers is not None
                       else runner.settings()["workers"])
    args.fit_workers = int(args.fit_workers if args.fit_workers is not None
                           else DEFAULT_FIT_WORKERS)
    if args.workers > MAX_WORKERS:
        raise SystemExit(f"--workers must be <= {MAX_WORKERS} on this node")
    if not 1 <= args.threads <= MAX_THREADS:
        raise SystemExit(f"--threads must be between 1 and {MAX_THREADS}")
    if not 1 <= args.fit_workers <= MAX_FIT_WORKERS:
        raise SystemExit(f"--fit-workers must be between 1 and {MAX_FIT_WORKERS}")
    stages = STAGES if args.stage == "all" else (args.stage,)
    unknown = [stage for stage in stages if stage not in STAGES]
    if unknown:
        raise SystemExit(f"unknown stage {unknown}; known: all, {', '.join(STAGES)}")
    print(f"E3 target={args.target} stages={list(stages)} workers={args.workers} "
          f"threads={args.threads} fit_workers={args.fit_workers}", flush=True)
    for stage in stages:
        print(f"\n== {stage} ==", flush=True)
        globals()[f"stage_{stage}"](cfg, section, args)
    return 0


if __name__ == "__main__":  # pragma: no cover - the entry point is scripts/04_extend.py
    sys.exit(main())
