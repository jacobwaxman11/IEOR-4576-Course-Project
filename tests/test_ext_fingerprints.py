"""Tests for the cache fingerprints of the extension runner, E3 and the Amihud table.

A cache is reusable only when the manifest beside it says it was built from the same
selection, simulate hook, code, inputs and settings (and, for E3, the same upstream
caches).  These tests change one thing at a time and pin the two halves of the rule: the
stale cache is rebuilt, and the unchanged sibling cache is reused.
"""

from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd
import pytest

from project import data as project_data
from project.extension import manifest, ml, ml_features, runner
from project.models import simulate_cohort

COHORT = (2021, 1)
END = (2021, 6)
FORMATION = pd.bdate_range("2019-12-01", "2020-12-31")
TRADING = pd.bdate_range("2021-01-01", "2021-06-30")
GROUPS = 24
PERMNOS = list(range(10001, 10001 + 2 * GROUPS))
ISSUERS = pd.Series({permno: permno for permno in PERMNOS}, name="permco")


# --------------------------------------------------------------------------------------
# The synthetic cohort (the same panel the runner tests use)
# --------------------------------------------------------------------------------------
def synthetic_panel() -> pd.DataFrame:
    """A small CRSP-like long panel: 24 twin groups, one diverging while trading."""
    rng = np.random.default_rng(7)
    dates = pd.bdate_range(FORMATION[0], TRADING[-1])
    returns: dict[int, np.ndarray] = {}
    for group in range(GROUPS):
        left, right = PERMNOS[2 * group], PERMNOS[2 * group + 1]
        common = rng.normal(0.0004, 0.008, len(dates))
        returns[left] = common + rng.normal(0.0, 0.004, len(dates))
        returns[right] = common + rng.normal(0.0, 0.004, len(dates))
    start = int(dates.get_loc(pd.Timestamp("2021-02-01")))
    returns[PERMNOS[0]][start:start + 10] += 0.012
    returns[PERMNOS[1]][start:start + 10] -= 0.012
    frame = pd.DataFrame({
        "date": np.repeat(dates.to_numpy(), len(PERMNOS)),
        "permno": np.tile(np.asarray(PERMNOS), len(dates)),
        "ret": np.stack([returns[permno] for permno in PERMNOS], axis=1).ravel(),
        "prc_ok": True,
        "vol_zero": False,
        "common": True,
        "vol_pos": True,
        "terminal": False,
        "cap": 100.0,
        "exch": 1,
        "siccd": 4911,
    })
    return frame.sort_values(["date", "permno"]).reset_index(drop=True)


PANEL = synthetic_panel()


def fake_load_daily(start, end, columns=None, permnos=None) -> pd.DataFrame:
    dates = pd.to_datetime(PANEL["date"])
    frame = PANEL.loc[(dates >= pd.Timestamp(start)) & (dates <= pd.Timestamp(end))]
    if permnos is not None:
        frame = frame[frame["permno"].isin(list(permnos))]
    if columns is not None:
        frame = frame[list(columns)]
    return frame.reset_index(drop=True)


def fake_trading_calendar(start, end) -> pd.DatetimeIndex:
    return pd.bdate_range(pd.Timestamp(start), pd.Timestamp(end))


def _settings(**overrides) -> dict:
    base = dict(
        runner.DEFAULT_SETTINGS, exclude_same_issuer=True, waits=(0, 1),
        capitals=("committed", "employed"),
    )
    base.update(overrides)
    return base


@pytest.fixture
def synthetic(monkeypatch, tmp_path):
    monkeypatch.setattr(runner, "load_daily", fake_load_daily)
    monkeypatch.setattr(runner, "trading_calendar", fake_trading_calendar)
    monkeypatch.setattr(project_data, "trading_calendar", fake_trading_calendar)
    monkeypatch.setattr(runner, "issuer_map", lambda: ISSUERS)
    monkeypatch.setattr(runner, "settings", lambda: _settings())
    panel = tmp_path / "daily"
    panel.mkdir()
    (panel / "2021.parquet").write_bytes(b"panel")
    index = tmp_path / "daily_indexes.parquet"
    index.write_bytes(b"index")
    header = tmp_path / "security_info_header.parquet"
    header.write_bytes(b"header")
    monkeypatch.setattr(runner, "PROCESSED_DIR", panel)
    monkeypatch.setattr(runner, "DAILY_INDEX_FILE", index)
    monkeypatch.setattr(runner, "SECURITY_HEADER_FILE", header)
    return PANEL


# --------------------------------------------------------------------------------------
# Importable selections the runner's specs can rebuild in a test
# --------------------------------------------------------------------------------------
def counting_factory(*, candidates: int = 200, tag: str = "", siccodes: str = ""):
    """A selection that keeps the first ``candidates`` pairs of the paper's ranking."""
    del tag, siccodes

    def select(prices, context):
        return context.candidates.head(int(candidates))

    return select


def fake_simulate(pairs, trade_returns, terminal, *, wait, start_levels, trigger_mult):
    """A simulate hook with the runner's signature (the paper's rule, for manifest tests)."""
    return simulate_cohort(pairs, trade_returns, terminal, wait=wait,
                           start_levels=start_levels, trigger_mult=trigger_mult)


def _spec(name: str, candidates: int) -> runner.SelectionSpec:
    return runner.SelectionSpec(name, "test_ext_fingerprints:counting_factory",
                                {"candidates": candidates})


def _pairs(root, cache: str, selection: str, month: str = "2021-01") -> pd.DataFrame:
    return pd.read_parquet(root / cache / selection / month / "pairs.parquet")


def _run(root, cache, selections, *, start="2021-01", end="2021-01", **kwargs):
    return runner.run_period(start, end, selections, end_month=END,
                             cache_name=cache, workers=1, **kwargs)


# --------------------------------------------------------------------------------------
# Runner: one part at a time
# --------------------------------------------------------------------------------------
def test_a_changed_parameter_rebuilds_only_that_selection(synthetic, tmp_path, monkeypatch,
                                                          capsys):
    """candidates 200 -> 100 clears that selection's cache, not its sibling's."""
    monkeypatch.setattr(runner, "cache_dir", lambda name: tmp_path / name)
    root = tmp_path / "runner"
    short = _spec("short", 3)
    long = _spec("long", 5)
    _run(root, "fp", {"short": short, "long": long})
    capsys.readouterr()
    sibling_manifest = root / "fp" / "long" / "manifest.json"
    before = sibling_manifest.read_bytes()

    _run(root, "fp", {"short": _spec("short", 2), "long": long})
    out = capsys.readouterr().out

    assert "selection 'short': changed: spec" in out
    assert "selection 'long': reused" in out
    assert len(_pairs(root, "fp", "short")) == 2
    assert len(_pairs(root, "fp", "long")) == 5
    assert sibling_manifest.read_bytes() == before


def test_a_changed_copula_threshold_rebuilds(synthetic, tmp_path, monkeypatch, capsys):
    """The copula thresholds travel in the selection's manifest under ``simulate``."""
    monkeypatch.setattr(runner, "cache_dir", lambda name: tmp_path / name)
    config = {"copula": {"open_threshold": 2.0, "close_threshold": 0.5}}
    monkeypatch.setattr(runner, "ext_config", lambda block: config if block == "e2" else {})
    monkeypatch.setitem(runner.SIMULATE_CONFIG, "test_ext_fingerprints", ("e2", "copula"))
    hook = "test_ext_fingerprints:fake_simulate"
    spec = _spec("copula", 3)
    _run(tmp_path / "runner", "fp", {"copula": spec}, simulate=hook)
    capsys.readouterr()

    config["copula"]["open_threshold"] = 3.0
    _run(tmp_path / "runner", "fp", {"copula": spec}, simulate=hook)

    assert "selection 'copula': changed: simulate" in capsys.readouterr().out


def test_a_changed_factory_source_rebuilds(synthetic, tmp_path, monkeypatch, capsys):
    """Editing the factory's module changes the ``code`` part and rebuilds the cache."""
    monkeypatch.setattr(runner, "cache_dir", lambda name: tmp_path / name)
    module = tmp_path / "fp_factory_mod.py"
    module.write_text("def select(*, head=3):\n"
                      "    def choose(prices, context):\n"
                      "        return context.candidates.head(head)\n"
                      "    return choose\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    spec = runner.SelectionSpec("mod", "fp_factory_mod:select", {"head": 3})
    _run(tmp_path / "runner", "fp", {"mod": spec})
    capsys.readouterr()

    module.write_text("def select(*, head=3):\n"
                      "    def choose(prices, context):\n"
                      "        return context.candidates.head(head + 2)\n"
                      "    return choose\n")
    sys.modules.pop("fp_factory_mod", None)
    _run(tmp_path / "runner", "fp", {"mod": spec})

    assert "selection 'mod': changed: code" in capsys.readouterr().out
    assert len(_pairs(tmp_path / "runner", "fp", "mod")) == 5


def test_a_changed_input_file_rebuilds(synthetic, tmp_path, monkeypatch, capsys):
    """The daily panel files' identities are the ``inputs`` part of the manifest."""
    monkeypatch.setattr(runner, "cache_dir", lambda name: tmp_path / name)
    processed = tmp_path / "processed"
    processed.mkdir()
    (processed / "2020.parquet").write_bytes(b"old")
    (processed / "2021.parquet").write_bytes(b"old")
    index = tmp_path / "daily_indexes.parquet"
    index.write_bytes(b"old")
    monkeypatch.setattr(runner, "PROCESSED_DIR", processed)
    monkeypatch.setattr(runner, "DAILY_INDEX_FILE", index)
    spec = _spec("input", 3)
    _run(tmp_path / "runner", "fp", {"input": spec})
    capsys.readouterr()

    (processed / "2021.parquet").write_bytes(b"changed")
    _run(tmp_path / "runner", "fp", {"input": spec})

    assert "selection 'input': changed: inputs" in capsys.readouterr().out


def test_a_different_cohort_range_reuses_the_cache(synthetic, tmp_path, monkeypatch, capsys):
    """The inputs are range-independent: a second range reuses the first range's cohorts."""
    monkeypatch.setattr(runner, "cache_dir", lambda name: tmp_path / name)
    spec = _spec("range", 3)
    root = tmp_path / "runner"
    _run(root, "fp", {"range": spec}, start="2020-12", end="2020-12")
    first = root / "fp" / "range" / "2020-12" / "summary.json"
    assert first.exists()
    before = first.stat().st_mtime_ns
    capsys.readouterr()

    _run(root, "fp", {"range": spec}, start="2021-01", end="2021-01")

    out = capsys.readouterr().out
    assert "selection 'range': reused" in out
    assert first.exists() and first.stat().st_mtime_ns == before, \
        "a different range must not wipe the first range's cohorts"
    assert (root / "fp" / "range" / "2021-01" / "summary.json").exists()


def test_a_changed_security_header_rebuilds(synthetic, tmp_path, monkeypatch, capsys):
    """The header the ``same_issuer`` exclusion reads is part of ``inputs``."""
    monkeypatch.setattr(runner, "cache_dir", lambda name: tmp_path / name)
    header = tmp_path / "security_info_header.parquet"
    header.write_bytes(b"old")
    monkeypatch.setattr(runner, "SECURITY_HEADER_FILE", header)
    spec = _spec("header", 3)
    _run(tmp_path / "runner", "fp", {"header": spec})
    capsys.readouterr()

    header.write_bytes(b"changed header")
    _run(tmp_path / "runner", "fp", {"header": spec})

    assert "selection 'header': changed: inputs" in capsys.readouterr().out


def test_a_changed_siccodes_file_rebuilds(synthetic, tmp_path, monkeypatch, capsys):
    """A selection parameter that names a file (the industry SIC map) is content-stamped."""
    monkeypatch.setattr(runner, "cache_dir", lambda name: tmp_path / name)
    siccodes = tmp_path / "Siccodes49.zip"
    siccodes.write_bytes(b"old map")
    spec = runner.SelectionSpec("industry", "test_ext_fingerprints:counting_factory",
                                {"candidates": 3, "siccodes": str(siccodes)})
    _run(tmp_path / "runner", "fp", {"industry": spec})
    capsys.readouterr()

    siccodes.write_bytes(b"changed map, same path")
    _run(tmp_path / "runner", "fp", {"industry": spec})

    assert "selection 'industry': changed: inputs" in capsys.readouterr().out


def test_an_old_cache_without_a_manifest_is_rebuilt(synthetic, tmp_path, monkeypatch, capsys):
    """A cache from before the manifests counts as absent and is rebuilt, not reused."""
    monkeypatch.setattr(runner, "cache_dir", lambda name: tmp_path / name)
    loads: list[int] = []
    original = runner.load_daily

    def counting_load(*args, **kwargs):
        loads.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(runner, "load_daily", counting_load)
    spec = _spec("old", 3)
    _run(tmp_path / "runner", "fp", {"old": spec})
    manifest_path = tmp_path / "runner" / "fp" / "old" / "manifest.json"
    assert manifest_path.exists()
    manifest_path.unlink()
    capsys.readouterr()
    before = len(loads)

    _run(tmp_path / "runner", "fp", {"old": spec})

    assert "selection 'old': manifest absent; rebuilding" in capsys.readouterr().out
    assert len(loads) > before, "an unstamped cache must be rebuilt, not reused"
    assert manifest_path.exists()


def test_force_rebuild_rebuilds_a_current_runner_cache(synthetic, tmp_path, monkeypatch,
                                                       capsys):
    """``GGR_FORCE_REBUILD=1`` fails every check, so even a current cache is rebuilt."""
    monkeypatch.setattr(runner, "cache_dir", lambda name: tmp_path / name)
    loads: list[int] = []
    original = runner.load_daily

    def counting_load(*args, **kwargs):
        loads.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(runner, "load_daily", counting_load)
    spec = _spec("forced", 3)
    _run(tmp_path / "runner", "fp", {"forced": spec})
    _run(tmp_path / "runner", "fp", {"forced": spec})
    capsys.readouterr()
    before = len(loads)

    monkeypatch.setenv("GGR_FORCE_REBUILD", "1")
    _run(tmp_path / "runner", "fp", {"forced": spec})

    assert "selection 'forced': forced; rebuilding" in capsys.readouterr().out
    assert len(loads) > before


# --------------------------------------------------------------------------------------
# E3: the runner selection of a model
# --------------------------------------------------------------------------------------
def _pairs_frame(rows: int) -> pd.DataFrame:
    return pd.DataFrame({
        "rank": np.arange(1, rows + 1),
        "permno_1": PERMNOS[:rows],
        "permno_2": PERMNOS[rows:2 * rows],
        "distance": np.linspace(0.1, 0.4, rows),
        "sigma": np.full(rows, 0.05),
    })


def test_a_changed_selection_file_changes_the_model_spec_and_rebuilds(synthetic, tmp_path,
                                                                      monkeypatch, capsys):
    """A new model under the same name changes the spec's digest and the runner's cache."""
    monkeypatch.setattr(runner, "cache_dir", lambda name: tmp_path / name)
    monkeypatch.setattr(ml, "cache_dir", lambda name: tmp_path / name)
    path = ml.selection_path("model", COHORT)
    path.parent.mkdir(parents=True)
    _pairs_frame(3).to_parquet(path, index=False)
    first = ml.model_spec("model")
    assert first.params["selection"] == manifest.digest(manifest.files_identity(
        ml.selection_dir("model")))
    _run(tmp_path / "runner", "e3", {"model": first})
    capsys.readouterr()

    _pairs_frame(5).to_parquet(path, index=False)
    second = ml.model_spec("model")
    assert second.params["selection"] != first.params["selection"]
    _run(tmp_path / "runner", "e3", {"model": second})

    assert "selection 'model': changed: spec" in capsys.readouterr().out
    assert len(_pairs(tmp_path / "runner", "e3", "model")) == 5


# --------------------------------------------------------------------------------------
# E3: labels, drags and predictions
# --------------------------------------------------------------------------------------
def test_a_changed_cost_configuration_rebuilds_labels_and_drags(tmp_path, monkeypatch,
                                                                capsys):
    """The ``costs`` config is a manifest part of both the labels and the drags."""
    monkeypatch.setattr(ml, "cache_dir", lambda name: tmp_path / name)
    config: dict = {"e3": {}, "costs": {"spread_bps": 5}}
    monkeypatch.setattr(ml, "ext_config", lambda block: config.get(block, {}))
    calls: list[int] = []

    def fake_supervise(payloads, workers, kind):
        del workers, kind
        calls.append(1)
        for path, _batch in payloads:
            payload = json.loads(path.read_text())
            for year, month, name in payload["tasks"]:
                label = runner.month_label((year, month))
                frame = pd.DataFrame({"cohort": [label], "rank": [1]})
                if payload["write_labels"] and name == ml.CANDIDATE_SELECTION:
                    ml._write_frame(frame, ml.labels_root() / f"{label}.parquet")
                ml._write_frame(frame, ml.drag_path(name, (year, month)))

    monkeypatch.setattr(ml, "_supervise", fake_supervise)
    cohorts = [COHORT]
    selections = [ml.CANDIDATE_SELECTION]

    ml.build_labels_and_drags(cohorts, selections, workers=1)
    assert calls == [1]
    assert ml.labels_manifest_path().exists()
    assert ml.drags_manifest_path(ml.CANDIDATE_SELECTION).exists()
    capsys.readouterr()

    ml.build_labels_and_drags(cohorts, selections, workers=1)
    assert calls == [1], "a current cache must not be rebuilt"

    config["costs"]["spread_bps"] = 9
    ml.build_labels_and_drags(cohorts, selections, workers=1)

    out = capsys.readouterr().out
    assert calls == [1, 1]
    assert "E3 label cache: changed: costs; rebuilding" in out
    assert "E3 drag cache 'e3_candidates': changed: costs; rebuilding" in out


def test_a_changed_feature_code_rebuilds_the_feature_cache(tmp_path, monkeypatch, capsys):
    """The feature manifest tracks ``ml_features``'s source and clears its upstream."""
    monkeypatch.setattr(ml, "cache_dir", lambda name: tmp_path / name)
    selection = tmp_path / "runner" / "e3" / ml.CANDIDATE_SELECTION / "2021-01"
    selection.mkdir(parents=True)
    (selection / "summary.json").write_text("{}\n")
    features = tmp_path / "e3" / "features"
    features.mkdir(parents=True)
    (features / "2021-01.parquet").write_bytes(b"x")
    manifest.write(ml.features_manifest_path(), ml.features_manifest())
    assert ml._prepare_features_cache() is False
    capsys.readouterr()

    real = manifest.code_identity

    def changed_code(modules):
        out = real(modules)
        if "project.extension.ml_features" in out:
            out["project.extension.ml_features"] = "0" * 64
        return out

    monkeypatch.setattr(manifest, "code_identity", changed_code)
    assert ml._prepare_features_cache() is True

    assert "E3 feature cache: changed: code; rebuilding" in capsys.readouterr().out
    assert not (features / "2021-01.parquet").exists()
    assert not selection.exists(), "the upstream e3_candidates cache must be cleared"


def test_a_changed_upstream_runner_manifest_rebuilds_the_predictions(tmp_path, monkeypatch):
    """A rebuilt upstream cache changes the prediction stamp, so nothing is reused."""
    monkeypatch.setattr(ml, "predictions_root", lambda: tmp_path / "predictions")
    monkeypatch.setattr(ml, "features_manifest_path",
                        lambda: tmp_path / "features" / "manifest.json")
    monkeypatch.setattr(ml, "labels_manifest_path",
                        lambda: tmp_path / "labels" / "manifest.json")
    cohorts = [COHORT]
    frame = pd.DataFrame({"cohort": ["2021-01"], "rank": [1], "score": [0.1]})
    manifest.write(ml.features_manifest_path(), {"schema": 1, "kind": "f", "parts": {},
                                                 "digest": "a"})
    manifest.write(ml.labels_manifest_path(), {"schema": 1, "kind": "l", "parts": {},
                                               "digest": "b"})
    ml.write_predictions("m__00", frame, model="elastic_net", params={"alpha": 1e-4},
                         target="net_s3_6m_return", cohorts=cohorts, scope="all")
    assert ml.cached_predictions("m__00", "elastic_net", {"alpha": 1e-4},
                                 "net_s3_6m_return", cohorts, "all") is not None

    manifest.write(ml.features_manifest_path(), {"schema": 1, "kind": "f", "parts": {},
                                                 "digest": "c"})
    assert ml.cached_predictions("m__00", "elastic_net", {"alpha": 1e-4},
                                 "net_s3_6m_return", cohorts, "all") is None


def test_force_rebuild_ignores_the_prediction_cache(tmp_path, monkeypatch):
    """``GGR_FORCE_REBUILD=1`` makes the prediction cache a miss even when stamped."""
    monkeypatch.setattr(ml, "predictions_root", lambda: tmp_path / "predictions")
    monkeypatch.setattr(ml, "features_manifest_path",
                        lambda: tmp_path / "features" / "manifest.json")
    monkeypatch.setattr(ml, "labels_manifest_path",
                        lambda: tmp_path / "labels" / "manifest.json")
    cohorts = [COHORT]
    frame = pd.DataFrame({"cohort": ["2021-01"], "rank": [1], "score": [0.1]})
    ml.write_predictions("m__00", frame, model="elastic_net", params={"alpha": 1e-4},
                         target="net_s3_6m_return", cohorts=cohorts, scope="all")
    assert ml.cached_predictions("m__00", "elastic_net", {"alpha": 1e-4},
                                 "net_s3_6m_return", cohorts, "all") is not None

    monkeypatch.setenv("GGR_FORCE_REBUILD", "1")
    assert ml.cached_predictions("m__00", "elastic_net", {"alpha": 1e-4},
                                 "net_s3_6m_return", cohorts, "all") is None


# --------------------------------------------------------------------------------------
# Amihud
# --------------------------------------------------------------------------------------
def _write_raw(raw, ret: float) -> None:
    pd.DataFrame({
        "permno": [10001, 10001, 10001, 10002],
        "dlycaldt": pd.to_datetime(["2001-01-02", "2001-01-03", "2001-02-01", "2001-01-02"]),
        "dlyprc": [10.0, -10.0, 20.0, 5.0],
        "dlyvol": [100.0, 100.0, 0.0, 200.0],
        "dlyret": [ret, -0.02, 0.03, np.nan],
    }).to_parquet(raw / "2001.parquet", index=False)


def test_a_changed_raw_input_rebuilds_the_amihud_cache(tmp_path, monkeypatch, capsys):
    """The Amihud manifest records the raw daily files, so a new input rebuilds the table."""
    raw = tmp_path / "raw"
    raw.mkdir()
    _write_raw(raw, 0.01)
    cache = tmp_path / "cache" / "amihud_monthly.parquet"
    monkeypatch.setattr(ml_features, "RAW_DAILY_DIR", raw)
    monkeypatch.setattr(ml_features, "_amihud_cache_path", lambda: cache)
    first = ml_features.amihud_monthly()
    assert cache.exists()
    assert ml_features.amihud_manifest_path().exists()
    capsys.readouterr()

    _write_raw(raw, 0.02)
    second = ml_features.amihud_monthly()

    assert "Amihud cache: changed: inputs; rebuilding" in capsys.readouterr().out
    assert second["illiq_sum"].sum() > first["illiq_sum"].sum()


def test_an_old_amihud_cache_without_a_manifest_is_rebuilt(tmp_path, monkeypatch, capsys):
    """A table from before the manifest counts as absent and is rebuilt from the raw files."""
    raw = tmp_path / "raw"
    raw.mkdir()
    _write_raw(raw, 0.01)
    cache = tmp_path / "cache" / "amihud_monthly.parquet"
    cache.parent.mkdir(parents=True)
    pd.DataFrame({"permno": [1], "month": [1], "illiq_sum": [0.0], "days": [0]}
                 ).to_parquet(cache, index=False)
    monkeypatch.setattr(ml_features, "RAW_DAILY_DIR", raw)
    monkeypatch.setattr(ml_features, "_amihud_cache_path", lambda: cache)

    rebuilt = ml_features.amihud_monthly()

    assert "Amihud cache: manifest absent; rebuilding" in capsys.readouterr().out
    assert set(rebuilt["permno"]) == {10001, 10002}
    assert ml_features.amihud_manifest_path().exists()


def test_force_rebuild_rebuilds_the_amihud_cache(tmp_path, monkeypatch, capsys):
    """``GGR_FORCE_REBUILD=1`` rebuilds the Amihud table even when its manifest is current."""
    raw = tmp_path / "raw"
    raw.mkdir()
    _write_raw(raw, 0.01)
    cache = tmp_path / "cache" / "amihud_monthly.parquet"
    monkeypatch.setattr(ml_features, "RAW_DAILY_DIR", raw)
    monkeypatch.setattr(ml_features, "_amihud_cache_path", lambda: cache)
    ml_features.amihud_monthly()
    capsys.readouterr()

    monkeypatch.setenv("GGR_FORCE_REBUILD", "1")
    ml_features.amihud_monthly()

    assert "Amihud cache: forced; rebuilding" in capsys.readouterr().out
