"""Provenance and completeness of the E3 feature cache (#155, #157).

The feature tables are a side effect of the ``e3_candidates`` runner selection, so they
depend on code and data the runner's generic parameter scan cannot see: ``project.data``
(the formation universe, the daily loader, the calendar and the issuer map),
``project.factors`` and its monthly/daily archives, ``project.extension.selection`` (the SIC
map and the zero crossings) and ``project.evaluation`` (the size deciles).  Each test changes
one dependency and pins that the *cache* rebuilds -- a factory call counter or the runner's
own rebuild message -- not merely that a digest changes.  The last tests pin that a missing
or unreadable feature table is rebuilt instead of silently dropped from the panel.

The synthetic cohort and its runner fixtures are imported from
``tests/test_ext_fingerprints.py``: pytest puts that directory on ``sys.path``, so the very
same fixture (the same monkeypatches and panel) is reused rather than copied.
"""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from test_ext_fingerprints import COHORT, END, FORMATION, PANEL, _run, _spec
from test_ext_fingerprints import synthetic as _fingerprint_synthetic  # noqa: F401

from project import factors
from project.extension import manifest, ml, ml_features, runner, selection
from project.features import normalized_prices, select_pairs
from project.paths import ROOT

#: A small E3 block: the only key the candidate spec reads is ``candidates``.
CFG = {"candidates": 3}


@pytest.fixture
def synthetic(_fingerprint_synthetic):  # noqa: F811
    """The synthetic runner fixture of ``tests/test_ext_fingerprints.py``, reused as is."""
    return _fingerprint_synthetic


# --------------------------------------------------------------------------------------
# The synthetic cohort's feature inputs
# --------------------------------------------------------------------------------------
def _feature_inputs(panel: pd.DataFrame):
    """The formation inputs and context of the synthetic cohort, in the runner's shape."""
    formation = panel.loc[(panel["date"] >= FORMATION[0]) & (panel["date"] <= FORMATION[-1])]
    formation_returns = formation.pivot(index="date", columns="permno", values="ret")
    prices = normalized_prices(formation_returns)
    label_day = formation.loc[formation["date"] == FORMATION[-1]].set_index("permno")
    label_day = label_day.loc[:, ["cap", "exch", "common", "siccd"]]
    issuers = pd.Series({int(permno): int(permno) for permno in panel["permno"].unique()},
                        name="permco")
    candidates = select_pairs(prices, issuers, "rms")
    context = runner.SelectionContext(
        year=COHORT[0], month=COHORT[1], end=COHORT, label_day=label_day,
        formation_returns=formation_returns, prices=prices, candidates=candidates,
        issuers=issuers, sigma="rms")
    return prices, context, candidates


def _empty_amihud() -> pd.DataFrame:
    """An empty Amihud table: the feature code then reports NaN and reads no raw file."""
    return pd.DataFrame({
        "permno": pd.Series(dtype=np.int64),
        "month": pd.Series(dtype=np.int64),
        "illiq_sum": pd.Series(dtype=float),
        "days": pd.Series(dtype=np.int64),
    })


def _feature_table() -> pd.DataFrame:
    """One synthetic feature row in the cache's column order."""
    frame = pd.DataFrame({"rank": [1], "permno_1": [10001], "permno_2": [10002],
                          "sigma": [0.05], "distance": [0.1]})
    for column in ml_features.FEATURE_COLUMNS:
        if column not in frame:
            frame[column] = 0.0
    return frame.loc[:, ["rank", "permno_1", "permno_2", "sigma",
                         *ml_features.FEATURE_COLUMNS]]


# --------------------------------------------------------------------------------------
# Synthetic French and SIC files: the readers record every path they are asked for
# --------------------------------------------------------------------------------------
_MONTHLY_COLUMNS = {
    "F-F_Research_Data_Factors_CSV.zip": ("Mkt-RF", "SMB", "HML", "RF"),
    "F-F_Momentum_Factor_CSV.zip": ("Mom",),
    "F-F_ST_Reversal_Factor_CSV.zip": ("ST_Rev",),
}
_MONTHS = pd.period_range("2019-01", "2021-03", freq="M")

_SIC_TEXT = (
    "This file was created for a test.\n"
    "  1 Agric  Agriculture\n"
    "          0100-0199 Agricultural production - crops\n"
    "  3 Utilities  Utilities\n"
    "          4900-4999 Electric, gas, and sanitary services\n"
)


def _monthly_text(columns) -> str:
    lines = ["This file was created for a test.", "," + ",".join(columns)]
    for index, period in enumerate(_MONTHS):
        values = [f"{0.001 * (index + offset + 1):.6f}" for offset in range(len(columns))]
        lines.append(f"{period.year}{period.month:02d}," + ",".join(values))
    return "\n".join(lines) + "\n"


def _daily_text() -> str:
    lines = ["This file was created for a test.", ",Mkt-RF,SMB,HML,RF"]
    for date in pd.bdate_range("2019-12-02", "2021-01-29"):
        lines.append(date.strftime("%Y%m%d") + ",0.0010,0.0000,0.0000,0.0001")
    return "\n".join(lines) + "\n"


def _fake_french_text(opened: list[Path]):
    """A stand-in for ``project.factors._french_text`` that records the archive it reads."""
    def read(path):
        path = Path(path)
        opened.append(path)
        if path.name == ml_features.DAILY_FACTORS_FILE:
            return _daily_text()
        return _monthly_text(_MONTHLY_COLUMNS[path.name])
    return read


def _fake_sic_text(opened: list[Path]):
    """A stand-in for ``selection._read_zip_text`` that records the SIC map it reads."""
    def read(path):
        opened.append(Path(path))
        return _SIC_TEXT
    return read


def _patch_readers(monkeypatch, tmp_path: Path, opened: list[Path]) -> Path:
    """Read synthetic factor/SIC text and record every path the feature code opens."""
    siccodes = tmp_path / "Siccodes49.zip"
    siccodes.write_bytes(b"a test SIC map")
    monkeypatch.setattr(selection, "DEFAULT_SICCODES", siccodes)
    monkeypatch.setattr(factors, "_VINTAGE", "current")
    monkeypatch.setattr(factors, "_french_text", _fake_french_text(opened))
    monkeypatch.setattr(ml_features, "_french_text", _fake_french_text(opened))
    monkeypatch.setattr(selection, "_read_zip_text", _fake_sic_text(opened))
    ml_features.monthly_factors.cache_clear()
    ml_features.load_daily_market.cache_clear()
    selection.industry_codes.cache_clear()
    return siccodes


def _resolved_provider_files() -> set[Path]:
    """The provider's ``files`` as absolute paths, so a tmp SIC map compares by value."""
    root = Path(ROOT).resolve()
    out = set()
    for record in ml_features.candidate_feature_dependencies()["files"]:
        path = Path(record["path"])
        out.add(path.resolve() if path.is_absolute() else (root / path).resolve())
    return out


# --------------------------------------------------------------------------------------
# The dependency provider traces the feature code
# --------------------------------------------------------------------------------------
def test_every_file_the_features_read_is_in_the_provider(tmp_path, monkeypatch):
    """The file readers the feature code calls open only paths the provider records."""
    opened: list[Path] = []
    _patch_readers(monkeypatch, tmp_path, opened)
    prices, context, candidates = _feature_inputs(PANEL)

    ml_features.candidate_features(prices, context, candidates, amihud=_empty_amihud())

    recorded = {path.resolve() for path in opened}
    assert recorded <= _resolved_provider_files()
    assert len(recorded) == 5, "three monthly archives, the daily one and the SIC map"


def test_the_provider_covers_every_project_module_the_features_execute(tmp_path, monkeypatch):
    """Tracing one feature call names exactly the modules the provider identifies.

    ``sys.setprofile`` records every Python call made while ``candidate_features`` runs; a
    project module that appears there but not in the provider's ``code`` would be a cache
    dependency the manifest misses.
    """
    opened: list[Path] = []
    _patch_readers(monkeypatch, tmp_path, opened)
    by_file = {}
    for name, module in list(sys.modules.items()):
        path = getattr(module, "__file__", None)
        if name.startswith("project.") and path:
            by_file[Path(path).resolve()] = name
    executed: set[str] = set()

    def profiler(frame, event, arg):
        if event == "call":
            module = by_file.get(Path(frame.f_code.co_filename).resolve())
            if module:
                executed.add(module)

    prices, context, candidates = _feature_inputs(PANEL)
    sys.setprofile(profiler)
    try:
        ml_features.candidate_features(prices, context, candidates,
                                       amihud=_empty_amihud())
    finally:
        sys.setprofile(None)

    assert executed == set(ml_features.candidate_feature_dependencies()["code"])


# --------------------------------------------------------------------------------------
# Simulating a source edit without touching the checkout
# --------------------------------------------------------------------------------------
def _edit_module_source(monkeypatch, tmp_path: Path, module: str) -> Path:
    """Make ``manifest.code_identity`` hash an edited copy of ``module``'s source.

    ``code_identity`` reads each module's source file, so hashing a copy of that file plus a
    line is exactly what an edit changes; the tests must not modify project sources.
    """
    real = manifest.code_identity
    origin = Path(importlib.util.find_spec(module).origin)
    edited = tmp_path / f"{module.replace('.', '_')}_edited.py"
    edited.write_bytes(origin.read_bytes() + b"\n# a test edit\n")
    digest = hashlib.sha256(edited.read_bytes()).hexdigest()

    def code_identity(modules):
        out = real(modules)
        if module in out:
            out[module] = digest
        return out

    monkeypatch.setattr(manifest, "code_identity", code_identity)
    return edited


# --------------------------------------------------------------------------------------
# Runner code identity: project.data
# --------------------------------------------------------------------------------------
def test_a_project_data_code_change_rebuilds_a_runner_selection(synthetic, tmp_path,
                                                                monkeypatch, capsys):
    """``project.data`` decides every cohort, so its source is part of the cache identity."""
    monkeypatch.setattr(runner, "cache_dir", lambda name: tmp_path / name)
    loads: list[int] = []
    original = runner.load_daily

    def counting_load(*args, **kwargs):
        loads.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(runner, "load_daily", counting_load)
    spec = _spec("data", 3)
    _run(tmp_path / "runner", "fp", {"data": spec})
    capsys.readouterr()
    before = len(loads)

    _edit_module_source(monkeypatch, tmp_path, "project.data")
    _run(tmp_path / "runner", "fp", {"data": spec})

    out = capsys.readouterr().out
    assert "selection 'data': changed: code" in out
    assert len(loads) > before, "the cohorts must be rebuilt, not just re-digested"


# --------------------------------------------------------------------------------------
# Feature provenance: code
# --------------------------------------------------------------------------------------
def _fake_candidate_features(calls: list[str]):
    """A cheap stand-in for the real feature table that records which cohort it built."""
    def candidate_features(prices, context, candidates, *, siccodes=None, amihud=None,
                           market=None, factors=None):
        calls.append(runner.month_label((context.year, context.month)))
        pool = candidates.head(3).reset_index(drop=True)
        table = pd.DataFrame({
            "rank": pool["rank"].to_numpy(),
            "permno_1": pool["permno_1"].to_numpy(),
            "permno_2": pool["permno_2"].to_numpy(),
            "sigma": pool["sigma"].to_numpy(dtype=float),
            "distance": pool["distance"].to_numpy(dtype=float),
        })
        for column in ml_features.FEATURE_COLUMNS:
            if column not in table:
                table[column] = 0.0
        return table.loc[:, ["rank", "permno_1", "permno_2", "sigma",
                             *ml_features.FEATURE_COLUMNS]]
    return candidate_features


def _prepare_feature_runner(tmp_path: Path, monkeypatch) -> list[str]:
    """Point every cache at ``tmp_path``, fix the E3 config and fake the feature table."""
    monkeypatch.setattr(runner, "cache_dir", lambda name: tmp_path / name)
    monkeypatch.setattr(ml, "cache_dir", lambda name: tmp_path / name)
    monkeypatch.setattr(ml_features, "cache_dir", lambda name: tmp_path / name)
    monkeypatch.setattr(ml, "ext_config",
                        lambda block: CFG if block == ml.EXPERIMENT else {})
    calls: list[str] = []
    monkeypatch.setattr(ml_features, "candidate_features", _fake_candidate_features(calls))
    monkeypatch.setattr(ml_features, "amihud_monthly", lambda rebuild=False: _empty_amihud())
    return calls


def _rebuild_after(monkeypatch, tmp_path: Path, capsys, change) -> None:
    """Build one ``e3_candidates`` cohort, change a dependency, and prove it rebuilds."""
    calls = _prepare_feature_runner(tmp_path, monkeypatch)
    first = ml.candidate_spec(CFG)
    _run(tmp_path / "runner", ml.EXPERIMENT, {ml.CANDIDATE_SELECTION: first})
    capsys.readouterr()
    assert calls == ["2021-01"]

    change()
    second = ml.candidate_spec(CFG)
    assert second.params["features"] != first.params["features"], \
        "the dependency must change the spec the runner stamps"
    _run(tmp_path / "runner", ml.EXPERIMENT, {ml.CANDIDATE_SELECTION: second})

    out = capsys.readouterr().out
    assert "selection 'e3_candidates': changed: spec" in out
    assert calls == ["2021-01", "2021-01"], "the cohort's features must be recomputed"


@pytest.mark.parametrize("module", ["project.factors", "project.extension.selection"])
def test_a_changed_feature_helper_rebuilds_the_e3_candidate_cohorts(
        module, synthetic, tmp_path, monkeypatch, capsys):
    """A helper module the feature code calls is in the spec, so the cohorts rebuild."""
    _rebuild_after(monkeypatch, tmp_path, capsys,
                   lambda: _edit_module_source(monkeypatch, tmp_path, module))


# --------------------------------------------------------------------------------------
# Feature provenance: data
# --------------------------------------------------------------------------------------
def test_a_changed_monthly_factor_archive_rebuilds_the_e3_candidate_cohorts(
        synthetic, tmp_path, monkeypatch, capsys):
    """The monthly archives ``load_factors`` reads are part of the feature identity."""
    french = tmp_path / "french"
    french.mkdir()
    for name in factors.FACTOR_FILES:
        (french / name).write_bytes(b"old " + name.encode())
    monkeypatch.setattr(factors, "_VINTAGE", "current")
    monkeypatch.setattr(factors, "FRENCH_DIR", french)

    _rebuild_after(monkeypatch, tmp_path, capsys,
                   lambda: (french / "F-F_Momentum_Factor_CSV.zip").write_bytes(
                       b"a changed momentum archive"))


def test_a_changed_daily_factor_archive_rebuilds_the_e3_candidate_cohorts(
        synthetic, tmp_path, monkeypatch, capsys):
    """The daily archive ``load_daily_market`` reads is part of the feature identity."""
    french = tmp_path / "french"
    french.mkdir()
    daily = french / ml_features.DAILY_FACTORS_FILE
    daily.write_bytes(b"old daily archive")
    monkeypatch.setattr(ml_features, "FRENCH_DIR", french)

    _rebuild_after(monkeypatch, tmp_path, capsys,
                   lambda: daily.write_bytes(b"a changed daily archive"))


def test_a_changed_sic_map_rebuilds_the_e3_candidate_cohorts(
        synthetic, tmp_path, monkeypatch, capsys):
    """The SIC map ``industry_map_path`` resolves is part of the feature identity."""
    siccodes = tmp_path / "Siccodes49.zip"
    siccodes.write_bytes(b"old SIC map")
    monkeypatch.setattr(selection, "DEFAULT_SICCODES", siccodes)

    _rebuild_after(monkeypatch, tmp_path, capsys,
                   lambda: siccodes.write_bytes(b"a changed SIC map, and longer"))


# --------------------------------------------------------------------------------------
# The chain: feature dependency -> runner -> labels, drags, predictions
# --------------------------------------------------------------------------------------
def test_a_changed_feature_dependency_invalidates_every_downstream_manifest(
        synthetic, tmp_path, monkeypatch, capsys):
    """A dependency change reaches the runner manifest, the labels and the predictions.

    The drags manifest changes too, but drags are not a prediction-stamp input: a selection
    writes its drags after its predictions (#163), so the stamp's upstream parts are the
    feature and label digests only.
    """
    calls = _prepare_feature_runner(tmp_path, monkeypatch)
    name = ml.CANDIDATE_SELECTION
    _run(tmp_path / "runner", ml.EXPERIMENT, {name: ml.candidate_spec(CFG)})
    capsys.readouterr()
    assert calls == ["2021-01"]

    def write_downstream() -> None:
        ml._write_features_manifest()
        manifest.write(ml.labels_manifest_path(), ml.labels_manifest())
        manifest.write(ml.drags_manifest_path(name), ml.drags_manifest(name))

    write_downstream()
    runner_before = ml._runner_manifest_digest(ml.EXPERIMENT, name)
    features_before = ml.features_manifest()["digest"]
    labels_before = ml.labels_manifest()["digest"]
    drags_before = ml.drags_manifest(name)["digest"]
    stamp_before = ml._prediction_stamp(name, "elastic_net", {}, ml.TARGET_GROSS, [COHORT])

    _edit_module_source(monkeypatch, tmp_path, "project.factors")
    _run(tmp_path / "runner", ml.EXPERIMENT, {name: ml.candidate_spec(CFG)})

    assert "selection 'e3_candidates': changed: spec" in capsys.readouterr().out
    assert calls == ["2021-01", "2021-01"]
    assert ml._runner_manifest_digest(ml.EXPERIMENT, name) != runner_before

    write_downstream()
    assert ml.features_manifest()["digest"] != features_before
    assert ml.labels_manifest()["digest"] != labels_before
    assert ml.drags_manifest(name)["digest"] != drags_before
    stamp_after = ml._prediction_stamp(name, "elastic_net", {}, ml.TARGET_GROSS, [COHORT])
    assert "drags" not in stamp_before, "drags are written after the predictions (#163)"
    for part in ("features", "labels"):
        assert stamp_after[part] != stamp_before[part], part


# --------------------------------------------------------------------------------------
# Completeness (#157): a missing feature table is rebuilt, not skipped
# --------------------------------------------------------------------------------------
def _stage_section() -> dict:
    return {"splits": {"train": ["1963-07", "1995-12"],
                       "validate": ["1996-01", "2002-12"],
                       "test": ["2003-01", runner.month_label(END)]}}


def _stage_args(months) -> SimpleNamespace:
    return SimpleNamespace(start=runner.month_label(months[0]),
                           end=runner.month_label(months[-1]), workers=1)


def _write_labels(months) -> None:
    for month in months:
        label = runner.month_label(month)
        frame = pd.DataFrame({
            "cohort": [label] * 3,
            "rank": [1, 2, 3],
            "gross_6m_return": [0.1, 0.2, 0.3],
            ml.TARGET_NET: [0.05, 0.10, 0.15],
            "converged": [True, False, True],
            "n_trades": [1, 2, 1],
        })
        ml._write_frame(frame, ml.labels_root() / f"{label}.parquet")


def test_a_deleted_feature_table_rebuilds_only_that_cohort(synthetic, tmp_path, monkeypatch,
                                                           capsys):
    """#157: two cohorts, one feature parquet deleted, both manifests left current."""
    months = [(2020, 12), (2021, 1)]
    calls = _prepare_feature_runner(tmp_path, monkeypatch)
    ml.stage_features(CFG, _stage_section(), _stage_args(months))
    capsys.readouterr()
    assert calls == ["2020-12", "2021-01"]
    _write_labels(months)

    runner_root = tmp_path / "runner" / ml.EXPERIMENT / ml.CANDIDATE_SELECTION
    kept = runner_root / "2020-12" / "summary.json"
    before = kept.stat().st_mtime_ns
    feature = tmp_path / "e3" / "features" / "2021-01.parquet"
    assert feature.exists()
    feature.unlink()
    assert ml.features_manifest_path().exists()
    assert (runner_root / "manifest.json").exists()

    calls.clear()
    ml.stage_features(CFG, _stage_section(), _stage_args(months))

    out = capsys.readouterr().out
    assert "feature tables missing for 2021-01" in out
    assert "deleted those runner cohorts" in out
    assert calls == ["2021-01"], "only the missing cohort's features are recomputed"
    assert kept.stat().st_mtime_ns == before, "the current cohort is not rebuilt"
    assert feature.exists(), "the runner must have regenerated the deleted table"
    panel = ml.load_panel(months)
    assert set(panel["cohort"]) == {"2020-12", "2021-01"}
    assert len(panel) == 6


def test_an_unreadable_feature_table_rebuilds_only_its_cohort(tmp_path, monkeypatch, capsys):
    """A parquet whose metadata does not read counts as incomplete, like a missing one."""
    monkeypatch.setattr(ml, "cache_dir", lambda name: tmp_path / name)
    monkeypatch.setattr(ml_features, "cache_dir", lambda name: tmp_path / name)
    features = tmp_path / "e3" / "features"
    features.mkdir(parents=True)
    (features / "2020-12.parquet").write_bytes(b"not a parquet")
    (features / "2021-01.parquet").write_bytes(b"not a parquet")
    manifest.write(ml.features_manifest_path(), ml.features_manifest())
    runner_root = tmp_path / "runner" / ml.EXPERIMENT / ml.CANDIDATE_SELECTION
    for label in ("2020-12", "2021-01"):
        (runner_root / label).mkdir(parents=True)

    assert ml._prepare_features_cache(ml.EXPERIMENT, [(2021, 1)]) is True

    out = capsys.readouterr().out
    assert "feature tables missing for 2021-01" in out
    assert not (runner_root / "2021-01").exists()
    assert (runner_root / "2020-12").is_dir(), "only the requested cohort is touched"
    assert not (features / "2021-01.parquet").exists()
    assert (features / "2020-12.parquet").exists()


def test_stage_features_raises_when_a_feature_table_is_still_missing(synthetic, tmp_path,
                                                                     monkeypatch):
    """A runner that reports success without writing a table must not leave a short panel."""
    _prepare_feature_runner(tmp_path, monkeypatch)
    monkeypatch.setattr(ml_features, "write_features", lambda month, table: None)

    with pytest.raises(RuntimeError, match="2021-01 .*missing"):
        ml.stage_features(CFG, _stage_section(), _stage_args([COHORT]))


def test_load_features_raises_for_an_explicit_missing_cohort(tmp_path, monkeypatch):
    """An explicit request is never silently shortened; ``cohorts=None`` still globs."""
    monkeypatch.setattr(ml_features, "cache_dir", lambda name: tmp_path / name)
    ml_features.write_features((2021, 1), _feature_table())
    assert ml_features.load_features([(2021, 1)])["cohort"].tolist() == ["2021-01"]

    with pytest.raises(FileNotFoundError, match="2020-12"):
        ml_features.load_features([(2020, 12)])

    assert len(ml_features.load_features()) == 1
