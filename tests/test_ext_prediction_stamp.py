"""Prediction validity for E3: seed, model code, packages and upstream caches.

A prediction file is reused only when the seed, the code that turns the panel into
predictions and the installed estimator packages are the ones it was written with, and when
the feature and label caches it was computed from are still current.  Each test changes one
thing at a time.  The select (``validate``) and walkforward (``all``) scopes are driven
through their stage functions with small fakes, so the guard is tested where the stage uses
it, not only inside the cache helpers.
"""

from __future__ import annotations

import json
import types

import pandas as pd
import pytest

from project.extension import manifest, ml, ml_features, runner

COHORT = (2021, 1)
ALL_COHORTS = [(2020, 1), (2020, 2), (2020, 3), COHORT]
CONFIG = ("elastic_net", 0, {"alpha": 1e-4})
CONFIG_NAME = "elastic_net__00"
TARGET = "gross_6m_return"
CFG = {"retrain_every_months": 12, "portfolio_size": 20}
SECTION = {"splits": {"train": ["2020-01", "2020-12"], "validate": ["2021-01", "2021-01"],
                      "test": ["2021-02", "2021-02"]}}


def stage_args(seed: int = 1) -> types.SimpleNamespace:
    """The handful of parsed options the stages read."""
    return types.SimpleNamespace(target=TARGET, seed=seed, workers=1, threads=1, start=None,
                                 end=None)


@pytest.fixture
def stage_fakes(tmp_path, monkeypatch):
    """Fake the panel, the fit and the simulation, so a whole stage runs on a few rows."""
    calls = {"walk_forward": [], "load_panel": 0, "run_period": 0, "labels": 0}
    monkeypatch.setattr(ml, "cache_dir", lambda name: tmp_path / "cache")
    monkeypatch.setattr(ml_features, "cache_dir", lambda name: tmp_path / "cache")

    def results_dir(name, kind):
        path = tmp_path / "results" / name / kind
        path.mkdir(parents=True, exist_ok=True)
        return path

    def load_panel(cohorts=None):
        del cohorts
        calls["load_panel"] += 1
        return pd.DataFrame({"cohort": [], "month_index": []})

    def walk_forward(panel, model, params, *, schedule, targets, target, seed, n_jobs=1):
        del panel, schedule, params
        calls["walk_forward"].append({"model": model, "seed": seed, "target": target,
                                      "targets": list(targets)})
        rows = [{"cohort": ml.month_label(cohort), "rank": rank,
                 "permno_1": 10000 + rank, "permno_2": 20000 + rank, "sigma": 0.05,
                 "distance": 0.1 * rank, "score": float(rank), target: 0.01}
                for cohort in targets for rank in (1, 2)]
        return pd.DataFrame(rows)

    def simulate(names, start, end, cfg, args, cohorts, section):
        del start, end, cfg, args, cohorts, section
        return pd.DataFrame({"config_name": list(names),
                             "validate_top20_net_sharpe": [0.5] * len(names)})

    def run_period(*arguments, **keywords):
        del arguments, keywords
        calls["run_period"] += 1
        return []

    def labels(*arguments, **keywords):
        del arguments, keywords
        calls["labels"] += 1

    monkeypatch.setattr(ml, "results_dir", results_dir)
    monkeypatch.setattr(ml, "cohort_list", lambda start, end: list(ALL_COHORTS))
    monkeypatch.setattr(ml, "retrain_schedule",
                        lambda cohorts, every: {tuple(month): ALL_COHORTS[0]
                                                for month in cohorts})
    monkeypatch.setattr(ml, "config_grid", lambda cfg: [CONFIG])
    monkeypatch.setattr(ml, "load_panel", load_panel)
    monkeypatch.setattr(ml, "walk_forward", walk_forward)
    monkeypatch.setattr(ml, "_simulate_and_score", simulate)
    monkeypatch.setattr(ml, "build_labels_and_drags", labels)
    monkeypatch.setattr(ml_features, "feature_path", lambda month: tmp_path / "absent.parquet")
    monkeypatch.setattr(runner, "run_period", run_period)
    return types.SimpleNamespace(calls=calls, tmp_path=tmp_path)


def write_current_upstream() -> None:
    """Store the manifests a features+labels build writes, so both caches count as current."""
    manifest.write(ml.features_manifest_path(), ml.features_manifest())
    manifest.write(ml.labels_manifest_path(), ml.labels_manifest())


def write_selection() -> None:
    """The selection file the walkforward stage reads, naming the one faked grid point."""
    tables = ml.results_dir(ml.EXPERIMENT, "tables")
    payload = {"chosen": {"config": CONFIG_NAME, "model": "elastic_net",
                          "elastic_net": CONFIG_NAME}}
    (tables / "selection.json").write_text(json.dumps(payload) + "\n")


def break_code_identity(monkeypatch, module: str = "project.extension.runner") -> None:
    """Simulate an edit to one module's source: its digest changes, nothing else does.

    ``project.extension.runner`` is in the prediction code identity but in neither the
    feature nor the label manifest, so this is exactly a direct model-code change that
    leaves every upstream manifest as it was.
    """
    real = manifest.code_identity

    def changed(modules):
        out = real(modules)
        if module in out:
            out[module] = "0" * 64
        return out

    monkeypatch.setattr(manifest, "code_identity", changed)


# --------------------------------------------------------------------------------------
# The seed (issue #156)
# --------------------------------------------------------------------------------------
def test_a_changed_seed_is_a_miss(tmp_path, monkeypatch):
    """Predictions written with seed 1 are read with seed 1 and are a miss with seed 2."""
    monkeypatch.setattr(ml, "predictions_root", lambda: tmp_path / "predictions")
    monkeypatch.setattr(ml, "features_manifest_path", lambda: tmp_path / "features.json")
    monkeypatch.setattr(ml, "labels_manifest_path", lambda: tmp_path / "labels.json")
    frame = pd.DataFrame({"cohort": ["2021-01"], "rank": [1], "score": [0.1]})
    ml.write_predictions("m__00", frame, model="elastic_net", params={"alpha": 1e-4},
                         target=TARGET, cohorts=[COHORT], scope="all", seed=1)

    hit = ml.cached_predictions("m__00", "elastic_net", {"alpha": 1e-4}, TARGET, [COHORT],
                                "all", seed=1)
    pd.testing.assert_frame_equal(hit, frame)
    assert ml.cached_predictions("m__00", "elastic_net", {"alpha": 1e-4}, TARGET, [COHORT],
                                 "all", seed=2) is None


def test_a_changed_seed_is_a_miss_in_select(stage_fakes):
    """The select stage passes its seed into the cache: a new seed re-runs the fit."""
    write_current_upstream()
    ml.stage_select(CFG, SECTION, stage_args(seed=1))
    ml.stage_select(CFG, SECTION, stage_args(seed=1))
    assert len(stage_fakes.calls["walk_forward"]) == 1, "the same seed must reuse the cache"
    assert stage_fakes.calls["walk_forward"][0]["seed"] == 1

    ml.stage_select(CFG, SECTION, stage_args(seed=2))

    assert len(stage_fakes.calls["walk_forward"]) == 2, "a new seed must not reuse predictions"
    assert stage_fakes.calls["walk_forward"][-1]["seed"] == 2


# --------------------------------------------------------------------------------------
# The model/prediction code (issue #156)
# --------------------------------------------------------------------------------------
def test_a_changed_model_code_is_a_miss_in_select(stage_fakes, monkeypatch):
    """An edited prediction module rebuilds validate predictions with upstream unchanged."""
    write_current_upstream()
    before = (ml.features_manifest(), ml.labels_manifest())
    ml.stage_select(CFG, SECTION, stage_args())
    ml.stage_select(CFG, SECTION, stage_args())
    assert len(stage_fakes.calls["walk_forward"]) == 1

    break_code_identity(monkeypatch)
    ml.stage_select(CFG, SECTION, stage_args())

    assert len(stage_fakes.calls["walk_forward"]) == 2
    assert (ml.features_manifest(), ml.labels_manifest()) == before, \
        "the simulated code change must not touch an upstream manifest"


def test_a_changed_model_code_is_a_miss_in_walkforward(stage_fakes, monkeypatch):
    """An edited prediction module rebuilds the full-period predictions too."""
    write_current_upstream()
    write_selection()
    ml.stage_walkforward(CFG, SECTION, stage_args())
    ml.stage_walkforward(CFG, SECTION, stage_args())
    assert len(stage_fakes.calls["walk_forward"]) == 1
    assert stage_fakes.calls["walk_forward"][0]["targets"] == [tuple(m) for m in ALL_COHORTS]

    break_code_identity(monkeypatch)
    ml.stage_walkforward(CFG, SECTION, stage_args())

    assert len(stage_fakes.calls["walk_forward"]) == 2


# --------------------------------------------------------------------------------------
# The estimator packages
# --------------------------------------------------------------------------------------
def test_a_changed_package_version_is_a_miss(tmp_path, monkeypatch):
    """A different installed scikit-learn/lightgbm/numpy version invalidates the scores."""
    monkeypatch.setattr(ml, "predictions_root", lambda: tmp_path / "predictions")
    monkeypatch.setattr(ml, "features_manifest_path", lambda: tmp_path / "features.json")
    monkeypatch.setattr(ml, "labels_manifest_path", lambda: tmp_path / "labels.json")
    frame = pd.DataFrame({"cohort": ["2021-01"], "rank": [1], "score": [0.1]})
    ml.write_predictions("m__00", frame, model="lightgbm", params={"n_estimators": 10},
                         target=TARGET, cohorts=[COHORT], scope="all", seed=1)
    assert ml.cached_predictions("m__00", "lightgbm", {"n_estimators": 10}, TARGET, [COHORT],
                                 "all", seed=1) is not None

    installed = ml.metadata.version
    monkeypatch.setattr(ml.metadata, "version",
                        lambda name: "0.0.0" if name == "lightgbm" else installed(name))

    assert ml.cached_predictions("m__00", "lightgbm", {"n_estimators": 10}, TARGET, [COHORT],
                                 "all", seed=1) is None


# --------------------------------------------------------------------------------------
# Old stamps
# --------------------------------------------------------------------------------------
def test_an_old_stamp_without_the_new_fields_is_a_miss(tmp_path, monkeypatch):
    """A stamp from before seed/code/packages existed is a miss, never an error."""
    monkeypatch.setattr(ml, "predictions_root", lambda: tmp_path / "predictions")
    monkeypatch.setattr(ml, "features_manifest_path", lambda: tmp_path / "features.json")
    monkeypatch.setattr(ml, "labels_manifest_path", lambda: tmp_path / "labels.json")
    frame = pd.DataFrame({"cohort": ["2021-01"], "rank": [1], "score": [0.1]})
    ml.write_predictions("m__00", frame, model="elastic_net", params={"alpha": 1e-4},
                         target=TARGET, cohorts=[COHORT], scope="all", seed=1)
    stamp_path = tmp_path / "predictions" / "m__00" / "all.json"
    stamp = json.loads(stamp_path.read_text())
    assert {"seed", "code", "packages"} <= set(stamp)
    for field in ("seed", "code", "packages"):
        stamp.pop(field)
    stamp_path.write_text(json.dumps(stamp) + "\n")

    assert ml.cached_predictions("m__00", "elastic_net", {"alpha": 1e-4}, TARGET, [COHORT],
                                 "all", seed=1) is None


# --------------------------------------------------------------------------------------
# The upstream caches at the point of reuse
# --------------------------------------------------------------------------------------
@pytest.mark.parametrize("stale", ["features", "labels"])
def test_a_stale_upstream_stops_both_stages(stage_fakes, monkeypatch, stale):
    """A stale feature or label cache stops select and walkforward before they read it."""
    config = {"e3": {}, "costs": {"spread_bps": 5}}

    def ext_config(name=None):
        return {"random_seed": 4576} if name is None else config[name]

    monkeypatch.setattr(ml, "ext_config", ext_config)
    write_current_upstream()
    reads = {"cache": 0, "write": 0}

    def read(*arguments, **keywords):
        del arguments, keywords
        reads["cache"] += 1

    def write(*arguments, **keywords):
        del arguments, keywords
        reads["write"] += 1

    monkeypatch.setattr(ml, "cached_predictions", read)
    monkeypatch.setattr(ml, "write_predictions", write)
    if stale == "features":
        # The Amihud cache is a part of the feature manifest and of nothing else.
        manifest.write(ml_features.amihud_manifest_path(),
                       {"schema": 1, "kind": "amihud", "parts": {}, "digest": "0" * 64})
    else:
        config["costs"]["spread_bps"] = 9

    for stage in (ml.stage_select, ml.stage_walkforward):
        with pytest.raises(RuntimeError,
                           match=rf"the {stale} cache is changed: .*--stage {stale}"):
            stage(CFG, SECTION, stage_args())

    assert stage_fakes.calls["load_panel"] == 0, "the panel must not be read"
    assert stage_fakes.calls["walk_forward"] == [], "no prediction may be computed"
    assert reads == {"cache": 0, "write": 0}, "the prediction cache must not be touched"
    assert not (stage_fakes.tmp_path / "cache" / "predictions").exists(), \
        "no prediction may be written"


def test_force_rebuild_runs_the_stages_and_rewrites_predictions(stage_fakes, monkeypatch):
    """Force rebuilds the predictions; it does not make the caches it just built stale."""
    write_current_upstream()
    write_selection()
    ml.stage_select(CFG, SECTION, stage_args())
    assert len(stage_fakes.calls["walk_forward"]) == 1

    real_write = ml.write_predictions
    scopes: list[str] = []

    def recording_write(*arguments, **keywords):
        scopes.append(keywords["scope"])
        return real_write(*arguments, **keywords)

    monkeypatch.setattr(ml, "write_predictions", recording_write)
    monkeypatch.setenv("GGR_FORCE_REBUILD", "1")

    ml.stage_select(CFG, SECTION, stage_args())
    ml.stage_walkforward(CFG, SECTION, stage_args())

    assert stage_fakes.calls["load_panel"] == 3, "one warm-up run, then one per forced stage"
    assert len(stage_fakes.calls["walk_forward"]) == 3, "the cache was not reused under force"
    assert scopes == ["validate", "all"], "both prediction files were rewritten"
    predictions = stage_fakes.tmp_path / "cache" / "predictions" / CONFIG_NAME
    assert (predictions / "validate.parquet").exists()
    assert (predictions / "all.parquet").exists()


def test_a_forced_features_labels_select_run_completes(stage_fakes, monkeypatch):
    """A forced features -> labels -> select run in one process completes (issue review)."""
    monkeypatch.setenv("GGR_FORCE_REBUILD", "1")
    monkeypatch.setattr(ml_features, "amihud_monthly", lambda: None)
    # The fixture points every cohort at one absent file; this test's fake candidate
    # selection writes a real table per cohort, so give each cohort its own path.
    features = stage_fakes.tmp_path / "cache" / "features"
    monkeypatch.setattr(ml_features, "feature_path",
                        lambda month: features / f"{ml.month_label(month)}.parquet")

    def features_stage(start, end, specs, **keywords):
        # A real candidate selection writes one feature table per cohort it builds.
        del specs, keywords
        table = pd.DataFrame({"rank": [1], "permno_1": [10001], "permno_2": [20001],
                              "sigma": [0.05], "distance": [0.1]})
        for month in ml.cohort_list(start, end):
            ml_features.write_features(month, table)
        return []

    monkeypatch.setattr(runner, "run_period", features_stage)

    def labels_stage(cohorts, selections, *, workers=4, write_labels=True,
                     cache_name=ml.EXPERIMENT):
        # The real build_labels_and_drags writes this manifest once the labels exist.
        del cohorts, selections, workers, write_labels
        manifest.write(ml.labels_manifest_path(), ml.labels_manifest(cache_name))

    monkeypatch.setattr(ml, "build_labels_and_drags", labels_stage)

    ml.stage_features(CFG, SECTION, stage_args())
    ml.stage_labels(CFG, SECTION, stage_args())
    ml.stage_select(CFG, SECTION, stage_args())

    assert len(stage_fakes.calls["walk_forward"]) == 1
    assert (stage_fakes.tmp_path / "cache" / "predictions" / CONFIG_NAME
            / "validate.parquet").exists()
