"""E3's random forest fits on several threads with scores identical to one thread (#176).

scikit-learn draws every tree's seed from ``random_state`` before its thread pool starts and
grows each tree on its own, so the fitted forest does not depend on ``n_jobs``. A threaded
``predict`` adds the trees' outputs in completion order, so ``fit_scores`` always predicts on
one thread. These tests pin both facts exactly (``np.array_equal``, not ``allclose``), and pin
the CLI limits: at most 6 shard workers and 1..6 fit threads (default 4).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from test_ext_ml import _synthetic_panel

from project.extension import ml

PARAMS = {"n_estimators": 40, "max_depth": 6, "min_samples_leaf": 5}


def _split(panel: pd.DataFrame, cut: int = 30):
    labels = sorted(panel["cohort"].unique())
    return (panel[panel["cohort"].isin(labels[:cut])],
            panel[panel["cohort"].isin(labels[cut:])])


def test_random_forest_scores_do_not_depend_on_the_thread_count():
    train, test = _split(_synthetic_panel(40))
    one = ml.fit_scores("random_forest", PARAMS, train, test, target=ml.TARGET_NET, seed=7,
                        n_jobs=1)
    six = ml.fit_scores("random_forest", PARAMS, train, test, target=ml.TARGET_NET, seed=7,
                        n_jobs=6)
    assert np.array_equal(one, six)


def test_the_walk_forward_is_identical_on_six_threads():
    panel = _synthetic_panel(60)
    cohorts = [ml.parse_month(label) for label in sorted(panel["cohort"].unique())]
    schedule = ml.retrain_schedule(cohorts, 12, min_train=12)
    targets = [cohort for cohort in cohorts if cohort in schedule]
    assert len({schedule[cohort] for cohort in targets}) >= 3     # at least 3 retrain points
    runs = [ml.walk_forward(panel, "random_forest", PARAMS, schedule=schedule,
                            targets=targets, target=ml.TARGET_NET, seed=3, n_jobs=n_jobs)
            for n_jobs in (1, 6)]
    pd.testing.assert_frame_equal(runs[0], runs[1], check_exact=True)


def test_the_forest_fits_threaded_and_predicts_on_one_thread(monkeypatch):
    train, test = _split(_synthetic_panel(40))
    seen: dict[str, int] = {}
    real_build = ml.build_estimator

    def spy_build(model, params, *, seed, n_jobs=1):
        estimator = real_build(model, params, seed=seed, n_jobs=n_jobs)
        forest = estimator.named_steps["model"]
        seen["fit"] = forest.n_jobs
        real_predict = forest.predict

        def predict(x):
            seen["predict"] = forest.n_jobs
            return real_predict(x)

        forest.predict = predict
        return estimator

    monkeypatch.setattr(ml, "build_estimator", spy_build)
    ml.fit_scores("random_forest", PARAMS, train, test, target=ml.TARGET_NET, seed=7, n_jobs=6)
    assert seen == {"fit": 6, "predict": 1}


def test_lightgbm_keeps_one_thread():
    assert ml.build_estimator("lightgbm", {}, seed=1, n_jobs=6).n_jobs == 1


def test_the_default_build_is_single_threaded():
    forest = ml.build_estimator("random_forest", {}, seed=1).named_steps["model"]
    assert forest.n_jobs == 1


@pytest.mark.parametrize("argv, message", [
    (["--workers", "7"], "--workers must be <= 6"),
    (["--threads", "7"], "--threads must be between 1 and 6"),
    (["--threads", "0"], "--threads must be between 1 and 6"),
])
def test_the_cli_limits(argv, message):
    with pytest.raises(SystemExit, match=message):
        ml.main(["--stage", "none", *argv])


def test_threads_default_to_four_with_six_opt_in():
    assert ml.DEFAULT_THREADS == 4
    assert ml.MAX_THREADS == 6 and ml.MAX_WORKERS == 6
