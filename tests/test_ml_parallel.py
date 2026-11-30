"""E3's model stages run independent fits in subprocess shards, with identical scores (#187).

The retrain points of a walk-forward and the (configuration, fold) pairs of the
cross-validation are independent fits. Each one is run in its own subprocess, single
threaded, and the results are concatenated in the order the serial loop would have produced
them. These tests pin the equality exactly (``pd.testing.assert_frame_equal`` with
``check_exact=True``), pin the balancer that keeps two random forests out of one batch, and
pin the CLI limits of the new flag.
"""

from __future__ import annotations

import json
import types

import numpy as np
import pandas as pd
import pytest
from test_ext_ml import _synthetic_panel

from project.extension import ml

#: Small enough to fit in a test, large enough to have several retrain points.
PARAMS = {"n_estimators": 20, "max_depth": 4, "min_samples_leaf": 3}


def _cohorts(panel: pd.DataFrame) -> list[tuple[int, int]]:
    return [ml.parse_month(label) for label in sorted(panel["cohort"].unique())]


def _schedule(panel: pd.DataFrame, every: int = 12, min_train: int = 6) -> dict:
    return ml.retrain_schedule(_cohorts(panel), every, min_train=min_train)


def test_the_sharded_walk_forward_is_the_serial_frame():
    """One fit per shard, concatenated in point order, equals the serial walk-forward."""
    panel = _synthetic_panel(40)
    schedule = _schedule(panel)
    targets = [cohort for cohort in _cohorts(panel) if cohort in schedule]
    assert len({schedule[cohort] for cohort in targets}) >= 3

    serial = ml.walk_forward(panel, "random_forest", PARAMS, schedule=schedule,
                             targets=targets, target=ml.TARGET_NET, seed=3, n_jobs=1)
    sharded = ml.walk_forward(panel, "random_forest", PARAMS, schedule=schedule,
                              targets=targets, target=ml.TARGET_NET, seed=3, workers=3)
    assert len(serial) == len(sharded) > 0
    pd.testing.assert_frame_equal(sharded, serial, check_exact=True)


def test_the_sharded_walk_forward_is_the_serial_frame_for_every_model():
    """The score of each estimator is the same whichever process fits it."""
    panel = _synthetic_panel(36)
    schedule = _schedule(panel)
    targets = [cohort for cohort in _cohorts(panel) if cohort in schedule]
    for model, params in (("elastic_net", {"alpha": 1e-3}), ("logit", {"C": 0.1})):
        serial = ml.walk_forward(panel, model, params, schedule=schedule, targets=targets,
                                 target=ml.TARGET_NET, seed=5)
        sharded = ml.walk_forward(panel, model, params, schedule=schedule, targets=targets,
                                  target=ml.TARGET_NET, seed=5, workers=2)
        pd.testing.assert_frame_equal(sharded, serial, check_exact=True)


def test_the_sharded_cross_validation_is_the_serial_table(monkeypatch):
    """The CV table is unchanged when the (configuration, fold) fits run in shards."""
    monkeypatch.setattr(ml, "MIN_TRAIN_COHORTS", 6)
    panel = _synthetic_panel(60)
    cohorts = _cohorts(panel)
    cfg = {"cv_folds": 3, "cv_purge_months": 6, "portfolio_size": 5}
    configs = [("elastic_net", 0, {"alpha": 1e-3}), ("logit", 0, {"C": 0.1})]
    serial = ml.cross_validate(panel, cohorts, configs, cfg, target=ml.TARGET_NET,
                               seed=7, workers=1)
    sharded = ml.cross_validate(panel, cohorts, configs, cfg, target=ml.TARGET_NET,
                                seed=7, workers=4)
    assert len(serial) == len(sharded) == len(configs)
    pd.testing.assert_frame_equal(sharded, serial, check_exact=True)


def test_a_fit_shard_round_trips_through_a_payload(tmp_path):
    """The child writes exactly the frame the parent's serial fit would compute."""
    panel = _synthetic_panel(30)
    point = _cohorts(panel)[-1]
    cohorts = [point]
    panel_path = tmp_path / "panel.pkl"
    panel.to_pickle(panel_path)
    out = tmp_path / "out.parquet"
    payload = tmp_path / "shard-00.json"
    payload.write_text(json.dumps([{
        "kind": "walk_forward", "model": "random_forest", "params": PARAMS,
        "point": list(point), "cohorts": [list(cohort) for cohort in cohorts],
        "target": ml.TARGET_NET, "seed": 11, "n_jobs": 1,
        "panel": str(panel_path), "out": str(out)}]) + "\n")

    assert ml._run_fit_shard(payload) == 0
    written = pd.read_parquet(out)
    expected = ml._score_point(panel, "random_forest", PARAMS, point, cohorts,
                               target=ml.TARGET_NET, seed=11, n_jobs=1)
    # The child writes rows, not the panel's index; walk_forward concatenates with
    # ignore_index, so the index is the only thing the shard does not carry.
    pd.testing.assert_frame_equal(written, expected.reset_index(drop=True), check_exact=True)


def test_the_deal_keeps_the_expensive_fits_apart():
    """The two random forests of the grid land in different batches."""
    tasks = [{"key": "rf0", "cost": 100.0}, {"key": "rf1", "cost": 100.0},
             {"key": "fast", "cost": 1.0}]
    batches = ml._deal_fits(tasks, 2)
    assert len(batches) == 2
    placed = [{task["key"] for task in batch} for batch in batches]
    assert any("rf0" in batch and "rf1" in batch for batch in placed) is False
    assert sum(len(batch) for batch in batches) == len(tasks)


def test_a_minimal_namespace_keeps_the_serial_call():
    """A caller without ``--fit-workers`` gets the serial walk-forward and its old kwargs."""
    assert ml.fit_workers(types.SimpleNamespace()) == 1
    assert ml.fit_worker_kwargs(types.SimpleNamespace()) == {}
    assert ml.fit_workers(types.SimpleNamespace(fit_workers=3)) == 3
    assert ml.fit_worker_kwargs(types.SimpleNamespace(fit_workers=3)) == {"workers": 3}
    assert ml.fit_workers(types.SimpleNamespace(fit_workers=99)) == ml.MAX_FIT_WORKERS


@pytest.mark.parametrize("argv, message", [
    (["--fit-workers", "7"], "--fit-workers must be between 1 and 6"),
    (["--fit-workers", "0"], "--fit-workers must be between 1 and 6"),
])
def test_the_fit_worker_limits(argv, message):
    with pytest.raises(SystemExit, match=message):
        ml.main(["--stage", "none", *argv])


def test_the_fit_workers_default_to_four_with_six_opt_in():
    assert ml.MAX_FIT_WORKERS == ml.MAX_CORES == 6
    assert ml.DEFAULT_FIT_WORKERS == 4
    assert ml.fit_workers(types.SimpleNamespace()) == 1
    assert ml.fit_workers(types.SimpleNamespace(fit_workers=ml.DEFAULT_FIT_WORKERS)) == 4
