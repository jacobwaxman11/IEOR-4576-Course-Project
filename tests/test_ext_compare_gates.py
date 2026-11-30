"""Release gates in ``assemble`` and manifests in ``build_inputs`` (#134, #132 part B).

The end-to-end tests build a tiny results tree: a monthly series per entry, a costs table
whose S1 is that series, and (for E3) its own net S3 series.  Each test perturbs one input
and asserts that ``assemble`` returns 1, ``checks.json`` names the failing check and no
master table or answer is left behind.  The manifest tests run ``build_inputs`` against a
fake cost model and gate that only write their output, so the reuse decision is what is
under test, not the economics.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from project.extension import compare
from project.extension import costs as costs_module
from project.extension import gate as gate_module

MONTHS = [f"2020-{month:02d}" for month in range(1, 13)]
CAPITALS = ("committed", "employed")


# --------------------------------------------------------------------------------------
# Synthetic frames
# --------------------------------------------------------------------------------------
def _month_end(month: str) -> pd.Timestamp:
    return pd.Timestamp(f"{month}-01") + pd.offsets.MonthEnd(0)


def _frame(months, values, *, capital="committed", portfolio="top20", wait=1,
           scenario=None, method=None) -> pd.DataFrame:
    frame = pd.DataFrame({
        "wait": int(wait),
        "portfolio": portfolio,
        "capital": capital,
        "month_end": pd.DatetimeIndex([_month_end(month) for month in months]),
        "monthly_return": np.asarray(values, dtype=float),
    })
    if scenario is not None:
        frame["scenario"] = scenario
    if method is not None:
        frame["method"] = method
    return frame


def _source(months=MONTHS, *, values=None, method=None) -> pd.DataFrame:
    """One series' source frame, top-20 only (the portfolios a small test can form)."""
    if values is None:
        values = 0.010 + 0.001 * np.cos(np.arange(len(months)))
    return pd.concat(
        [_frame(months, values, capital=capital, method=method) for capital in CAPITALS],
        ignore_index=True)


def _factors(months=MONTHS) -> pd.DataFrame:
    generator = np.random.default_rng(7)
    return pd.DataFrame(
        generator.normal(size=(len(months), 2)),
        index=pd.DatetimeIndex([_month_end(month) for month in months]),
        columns=["mkt_rf", "smb"])


def _costs(months, source_values, *, drag=0.001) -> pd.DataFrame:
    """S1 is the source series; S2 and S3 subtract a known drag, on both capitals."""
    frames = []
    for scenario, offset in (("S1", 0.0), ("S2", drag), ("S3", 2 * drag)):
        for capital in CAPITALS:
            frames.append(_frame(months, np.asarray(source_values, float) - offset,
                                 capital=capital, scenario=scenario))
    return pd.concat(frames, ignore_index=True)


# --------------------------------------------------------------------------------------
# A temporary results tree and its config
# --------------------------------------------------------------------------------------
@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(compare, "ROOT", tmp_path)
    results = tmp_path / "results"

    def results_dir(name, kind):
        path = results / "extension" / name / kind
        path.mkdir(parents=True, exist_ok=True)
        return path

    monkeypatch.setattr(compare, "results_dir", results_dir)
    compare_config = {
        "gate_factor_sets": ["ff5_ind"], "decision_factor_set": "ff5_ind",
        "portfolio": "top20", "wait": 1, "newey_west_lags": 6,
    }
    gate_config = {"alpha_t_threshold": 1.96, "newey_west_lags": 6}

    def ext_config(name=None):
        if name == "gate":
            return dict(gate_config)
        if name == "costs":
            return {"scenario": "synthetic"}
        return dict(compare_config)

    monkeypatch.setattr(compare, "ext_config", ext_config)
    factors = _factors()
    monkeypatch.setattr(compare, "_factor_frames",
                        lambda names: {name: factors for name in names})
    return results


def _entry(name: str, *, methods=None, costs_label=None, optional=False,
           cross_check=None) -> dict:
    entry = {
        "name": name, "label": name,
        "path": f"results/extension/{name}/tables/monthly_returns.parquet",
        "cohorts_root": f"cache/{name}",
        "costs_start": MONTHS[0], "costs_end": MONTHS[-1],
        "identity_start": MONTHS[0], "identity_end": MONTHS[-1],
        "out_of_sample": "full",
        "periods": [{"name": "full", "start": MONTHS[0], "end": MONTHS[-1]}],
    }
    if methods is not None:
        entry["methods"] = list(methods)
    if costs_label is not None:
        entry["costs_label"] = costs_label
    if optional:
        entry["optional"] = True
    if cross_check is not None:
        entry["net_s3_cross_check"] = cross_check
    return entry


def _write_source(entry: dict, frame: pd.DataFrame) -> None:
    path = compare._series_path(entry)
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(path, index=False)


def _write_costs(entry: dict, method: str, source_frame: pd.DataFrame,
                 *, drag: float = 0.001) -> None:
    committed = source_frame[source_frame["capital"] == "committed"]
    values = committed["monthly_return"].to_numpy(float)
    label = compare._costs_label(entry, method)
    path = compare._costs_path(label)
    path.parent.mkdir(parents=True, exist_ok=True)
    _costs(MONTHS, values, drag=drag).to_parquet(path, index=False)


def _write_cross_check(entry: dict, methods: list[str], *, perturb: str | None = None,
                       skip: str | None = None) -> None:
    """E3's own net S3 file: the cost model's S3 series, optionally perturbed."""
    rows = []
    for method in methods:
        if method == skip:
            continue
        label = compare._costs_label(entry, method)
        frame = pd.read_parquet(compare._costs_path(label))
        values = frame[(frame["scenario"] == "S3") & (frame["capital"] == "employed")
                       ]["monthly_return"].to_numpy(float)
        if method == perturb:
            values = values.copy()
            values[0] += 1e-3
        rows.append(_frame(MONTHS, values, capital="employed", method=method))
    path = compare._resolve(entry["net_s3_cross_check"])
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.concat(rows, ignore_index=True).to_parquet(path, index=False)


def _checks(results: Path) -> dict:
    path = results / "extension" / "compare" / "tables" / "checks.json"
    return json.loads(path.read_text())


def _check_by_name(checks: dict, name: str) -> dict:
    return next(check for check in checks["checks"] if check["name"] == name)


# --------------------------------------------------------------------------------------
# assemble: release gates
# --------------------------------------------------------------------------------------
def test_an_all_pass_run_publishes_the_master_and_the_answer(workspace):
    e1 = _entry("e1")
    e2 = _entry("e2", methods=["distance"])
    _write_source(e1, _source())
    _write_source(e2, _source(method="distance"))
    _write_costs(e1, "-", _source())
    _write_costs(e2, "distance", _source(method="distance"))

    assert compare.assemble([e1, e2]) == 0

    tables = workspace / "extension" / "compare" / "tables"
    assert (tables / "master.csv").exists()
    assert (tables / "master.md").exists()
    assert (tables / "answer.md").exists()
    checks = _checks(workspace)
    assert checks["passed"] is True and checks["failures"] == []
    assert _check_by_name(checks, "identity")["rows"] == 4
    assert _check_by_name(checks, "distance_agreement")["rows"] == 2
    assert _check_by_name(checks, "s3_cross_check")["applicable"] is False


def test_a_perturbed_e2_distance_month_fails_the_distance_gate(workspace, capsys):
    e1 = _entry("e1")
    e2 = _entry("e2", methods=["distance"])
    values = 0.010 + 0.001 * np.cos(np.arange(len(MONTHS)))
    _write_source(e1, _source(values=values))
    # E2's own series (and its costs) carry the perturbation, so the gross identity still
    # passes and only the E1-versus-E2 distance agreement fails.
    perturbed = values.copy()
    perturbed[3] += 1e-3
    _write_source(e2, _source(values=perturbed, method="distance"))
    _write_costs(e1, "-", _source(values=values))
    _write_costs(e2, "distance", _source(values=perturbed, method="distance"))

    assert compare.assemble([e1, e2]) == 1

    checks = _checks(workspace)
    assert checks["passed"] is False
    assert _check_by_name(checks, "identity")["passed"] is True
    distance = _check_by_name(checks, "distance_agreement")
    assert distance["passed"] is False and distance["failed_rows"] == 2
    assert any("distance_agreement" in failure for failure in checks["failures"])
    tables = workspace / "extension" / "compare" / "tables"
    assert not (tables / "master.csv").exists()
    assert not (tables / "answer.md").exists()
    assert "distance_agreement" in capsys.readouterr().out


def test_a_perturbed_e3_net_s3_month_fails_the_cross_check(workspace):
    e3 = _entry("e3", methods=["distance", "chosen"],
                cross_check="results/extension/e3/tables/monthly_returns_net_s3.parquet")
    _write_source(e3, _source(method="distance"))
    _write_costs(e3, "distance", _source(method="distance"))
    _write_costs(e3, "chosen", _source(method="distance"))
    _write_cross_check(e3, ["distance", "chosen"], perturb="chosen")

    assert compare.assemble([e3]) == 1

    checks = _checks(workspace)
    cross = _check_by_name(checks, "s3_cross_check")
    assert cross["applicable"] is True
    assert cross["passed"] is False and cross["failed_rows"] == 1
    assert any("s3_cross_check" in failure for failure in checks["failures"])
    assert not (workspace / "extension" / "compare" / "tables" / "master.csv").exists()


def test_a_missing_cross_check_file_is_a_failure_not_a_notice(workspace):
    e3 = _entry("e3", methods=["distance"],
                cross_check="results/extension/e3/tables/monthly_returns_net_s3.parquet")
    _write_source(e3, _source(method="distance"))
    _write_costs(e3, "distance", _source(method="distance"))

    assert compare.assemble([e3]) == 1

    cross = _check_by_name(_checks(workspace), "s3_cross_check")
    assert cross["applicable"] is True and cross["passed"] is False
    assert "absent" in (cross["reason"] or "")


def test_a_declared_method_with_no_cross_check_row_is_a_failure(workspace):
    e3 = _entry("e3", methods=["distance", "chosen"],
                cross_check="results/extension/e3/tables/monthly_returns_net_s3.parquet")
    _write_source(e3, _source(method="distance"))
    _write_costs(e3, "distance", _source(method="distance"))
    _write_costs(e3, "chosen", _source(method="distance"))
    _write_cross_check(e3, ["distance", "chosen"], skip="chosen")

    assert compare.assemble([e3]) == 1

    cross = _check_by_name(_checks(workspace), "s3_cross_check")
    assert cross["passed"] is False
    assert "'chosen' has no row" in (cross["reason"] or "")


def test_a_present_optional_entry_without_costs_fails_its_checks(workspace):
    e3 = _entry("e3", methods=["distance"], optional=True,
                cross_check="results/extension/e3/tables/monthly_returns_net_s3.parquet")
    _write_source(e3, _source(method="distance"))
    # No costs table and no cross-check file: both inputs are absent while the entry is
    # present, so its checks apply and fail instead of being skipped.
    assert compare.assemble([e3]) == 1

    checks = _checks(workspace)
    assert _check_by_name(checks, "identity")["passed"] is False
    assert _check_by_name(checks, "s3_cross_check")["passed"] is False


def test_an_optional_absent_entry_passes_with_its_checks_not_applicable(workspace):
    e1 = _entry("e1")
    e3 = _entry("e3", optional=True, cross_check="results/extension/e3/tables/none.parquet")
    _write_source(e1, _source())
    _write_costs(e1, "-", _source())

    assert compare.assemble([e1, e3]) == 0

    checks = _checks(workspace)
    assert checks["passed"] is True
    cross = _check_by_name(checks, "s3_cross_check")
    assert cross["applicable"] is False and cross["passed"] is None
    assert _check_by_name(checks, "distance_agreement")["applicable"] is False
    assert (workspace / "extension" / "compare" / "tables" / "master.csv").exists()


def test_a_failed_check_removes_the_previous_master_answer_break_even_and_figures(
        workspace):
    e1 = _entry("e1")
    e2 = _entry("e2", methods=["distance"])
    values = 0.010 + 0.001 * np.cos(np.arange(len(MONTHS)))
    _write_source(e1, _source(values=values))
    _write_source(e2, _source(values=values, method="distance"))
    _write_costs(e1, "-", _source(values=values))
    _write_costs(e2, "distance", _source(values=values, method="distance"))
    assert compare.assemble([e1, e2]) == 0
    tables = workspace / "extension" / "compare" / "tables"
    figures = workspace / "extension" / "compare" / "figures"
    for name in compare.STALE_OUTPUTS:
        (tables / name).write_text("stale")
    for name in compare.STALE_FIGURES:
        (figures / name).write_text("stale")

    perturbed = values.copy()
    perturbed[5] += 1e-3
    _write_source(e2, _source(values=perturbed, method="distance"))
    _write_costs(e2, "distance", _source(values=perturbed, method="distance"))
    assert compare.assemble([e1, e2]) == 1

    for name in compare.STALE_OUTPUTS:
        assert not (tables / name).exists()
    for name in compare.STALE_FIGURES:
        assert not (figures / name).exists()
    assert (tables / "checks.json").exists()


def test_the_summary_line_counts_each_check(workspace, capsys):
    e1 = _entry("e1")
    e2 = _entry("e2", methods=["distance"])
    _write_source(e1, _source())
    _write_source(e2, _source(method="distance"))
    _write_costs(e1, "-", _source())
    _write_costs(e2, "distance", _source(method="distance"))

    assert compare.assemble([e1, e2]) == 0
    out = capsys.readouterr().out
    assert "checks: identity 4/4 rows pass" in out
    assert "distance_agreement 2/2 rows pass" in out
    assert "s3_cross_check n/a" in out


# --------------------------------------------------------------------------------------
# build_inputs: manifests
# --------------------------------------------------------------------------------------
@pytest.fixture
def builder(tmp_path, monkeypatch):
    """A replication entry, a fake cost model and gate, and their synthetic inputs."""
    monkeypatch.setattr(compare, "ROOT", tmp_path)
    results = tmp_path / "results"

    def results_dir(name, kind):
        path = results / "extension" / name / kind
        path.mkdir(parents=True, exist_ok=True)
        return path

    monkeypatch.setattr(compare, "results_dir", results_dir)
    costs_config = {"borrow_fee_bp_per_year": 25, "scenario": "synthetic"}
    gate_config = {"alpha_t_threshold": 1.96, "factor_sets": {"ff5_ind": ["mkt_rf"]}}

    def ext_config(name=None):
        if name == "costs":
            return dict(costs_config)
        if name == "gate":
            return {**gate_config, "factor_sets": dict(gate_config["factor_sets"])}
        return {}

    monkeypatch.setattr(compare, "ext_config", ext_config)

    # The panel and factor inputs: small files, so the manifest hashes them in milliseconds.
    panel = [tmp_path / "raw" / f"{year}.parquet" for year in (1962, 1963, 1964)]
    factors = [tmp_path / "french" / "factors.zip"]
    for path in [*panel, *factors]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{path.name} v1")
    monkeypatch.setattr(compare, "_panel_inputs", lambda start, end: list(panel))
    monkeypatch.setattr(compare, "_factor_files", lambda factor_sets: list(factors))

    # A two-cohort cache with every file the cost model reads.
    cache = tmp_path / "cache"
    for cohort in ("1963-07", "1963-08"):
        directory = cache / cohort
        directory.mkdir(parents=True)
        for name in compare.COHORT_FILES:
            (directory / name).write_text(f"{cohort}/{name}")

    entry = {
        "name": "replication", "label": "replication",
        "path": "results/replication/tables/monthly_returns.parquet",
        "cohorts_root": "cache", "costs_label": "replication",
        "costs_start": "1963-07", "costs_end": "1963-08",
    }
    series_path = compare._series_path(entry)
    series_path.parent.mkdir(parents=True, exist_ok=True)
    _costs(["2020-01", "2020-02"], [0.01, 0.01]).to_parquet(series_path, index=False)

    calls: list[tuple[str, str]] = []

    def fake_costs_main(argv):
        label = argv[argv.index("--label") + 1]
        calls.append(("costs", label))
        path = compare._costs_path(label)
        path.parent.mkdir(parents=True, exist_ok=True)
        _costs(["2020-01", "2020-02"], [0.01, 0.01]).to_parquet(path, index=False)
        return 0

    def fake_gate_main(argv):
        label = argv[argv.index("--label") + 1]
        calls.append(("gate", label))
        path = compare._gate_path(label)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("factor_set,sample,pass\nff5_ind,full,True\n")
        return 0

    monkeypatch.setattr(costs_module, "main", fake_costs_main)
    monkeypatch.setattr(gate_module, "main", fake_gate_main)

    return {
        "entries": [entry], "calls": calls, "costs_config": costs_config,
        "gate_config": gate_config, "cache": cache, "panel": panel, "factors": factors,
        "results": results,
    }


def _run(builder) -> int:
    return compare.build_inputs(builder["entries"], workers=1)


def test_a_first_run_builds_costs_then_the_gate(builder, capsys):
    assert _run(builder) == 0
    assert builder["calls"] == [("costs", "replication"), ("gate", "replication")]
    assert compare._costs_manifest_path("replication").exists()
    assert compare._gate_manifest_path("replication").exists()
    out = capsys.readouterr().out
    assert "costs replication: rebuilding (changed: output, absent)" in out
    assert "gate replication: rebuilding (changed: output, absent)" in out


def test_an_identical_rerun_reuses_both(builder, capsys):
    assert _run(builder) == 0
    builder["calls"].clear()
    assert _run(builder) == 0
    assert builder["calls"] == []
    out = capsys.readouterr().out
    assert "costs replication: reused (manifest current)" in out
    assert "gate replication: reused (manifest current)" in out


def test_a_changed_cost_config_reruns_costs_and_then_the_gate(builder, capsys):
    assert _run(builder) == 0
    builder["calls"].clear()
    builder["costs_config"]["borrow_fee_bp_per_year"] = 50
    assert _run(builder) == 0
    assert builder["calls"] == [("costs", "replication"), ("gate", "replication")]
    out = capsys.readouterr().out
    assert "costs replication: rebuilding (changed: config)" in out
    assert "gate replication: rebuilding (changed: costs_manifest)" in out


def test_a_changed_gate_config_reruns_only_the_gate(builder, capsys):
    assert _run(builder) == 0
    builder["calls"].clear()
    builder["gate_config"]["alpha_t_threshold"] = 2.5
    assert _run(builder) == 0
    assert builder["calls"] == [("gate", "replication")]
    out = capsys.readouterr().out
    assert "costs replication: reused (manifest current)" in out
    assert "gate replication: rebuilding (changed: config)" in out


def test_a_changed_cohort_file_reruns_costs(builder):
    assert _run(builder) == 0
    builder["calls"].clear()
    (builder["cache"] / "1963-07" / "pairs.parquet").write_text("changed cohort content")
    assert _run(builder) == 0
    assert ("costs", "replication") in builder["calls"]
    assert builder["calls"][0] == ("costs", "replication")


def test_a_changed_panel_file_reruns_costs(builder):
    assert _run(builder) == 0
    builder["calls"].clear()
    builder["panel"][1].write_text("different processed panel bytes")
    assert _run(builder) == 0
    assert ("costs", "replication") in builder["calls"]


def test_an_output_with_no_manifest_is_rebuilt(builder):
    assert _run(builder) == 0
    builder["calls"].clear()
    compare._costs_manifest_path("replication").unlink()
    compare._gate_manifest_path("replication").unlink()
    assert _run(builder) == 0
    assert builder["calls"] == [("costs", "replication"), ("gate", "replication")]


def test_force_rebuild_reruns_both(builder, monkeypatch):
    assert _run(builder) == 0
    builder["calls"].clear()
    monkeypatch.setenv("GGR_FORCE_REBUILD", "1")
    assert _run(builder) == 0
    assert builder["calls"] == [("costs", "replication"), ("gate", "replication")]


# --------------------------------------------------------------------------------------
# #145: shared statistics and the view builder are manifest inputs; #144: full content
# --------------------------------------------------------------------------------------
def test_a_changed_shared_lag_reruns_costs_and_then_the_gate(builder, monkeypatch, capsys):
    # costs.run and gate.gate_frame read extension.newey_west_lags for their t-statistics,
    # so a changed lag count must not reuse either output.
    assert _run(builder) == 0
    builder["calls"].clear()
    monkeypatch.setattr(compare, "statistics_settings", lambda: {"newey_west_lags": 12})
    assert _run(builder) == 0
    assert builder["calls"] == [("costs", "replication"), ("gate", "replication")]
    out = capsys.readouterr().out
    assert "costs replication: rebuilding (changed: statistics)" in out
    assert "gate replication: rebuilding (changed: costs_manifest, statistics)" in out


def test_a_changed_view_builder_reruns_costs_and_then_the_gate(builder, monkeypatch, capsys):
    # compare._costs_view relabels every runner cohort through project.extension.cost_views
    # before costs run, so that module's source is part of the costs manifest's code.
    assert _run(builder) == 0
    builder["calls"].clear()
    real = compare.manifest.code_identity

    def edited(modules):
        identity = real(modules)
        if "project.extension.cost_views" in identity:
            identity["project.extension.cost_views"] = "0" * 64  # an edited view builder
        return identity

    monkeypatch.setattr(compare.manifest, "code_identity", edited)
    assert _run(builder) == 0
    assert builder["calls"] == [("costs", "replication"), ("gate", "replication")]
    out = capsys.readouterr().out
    assert "costs replication: rebuilding (changed: code)" in out
    assert "gate replication: rebuilding (changed: costs_manifest)" in out


def test_the_costs_manifest_names_the_view_builder_and_the_shared_lags(builder):
    wanted = compare._costs_manifest(builder["entries"][0], "-", "replication",
                                     builder["cache"])
    assert {"statistics", "code"} <= set(wanted["parts"])
    expected = compare.manifest.build(
        "probe", code=compare.manifest.code_identity(
            ["project.extension.costs", "project.extension.cost_views", "project.data",
             "project.evaluation", "project.table7"]))
    assert wanted["parts"]["code"] == expected["parts"]["code"]


def test_an_interior_change_of_a_large_panel_file_reruns_costs_and_the_gate(builder):
    # #144: a same-size change in the middle of a panel file, with its mtime put back,
    # must invalidate the costs manifest and, through its digest, the gate's.
    # 66 MiB, over the old 64 MiB edge limit (sparse, so cheap): on PR #136's edge identity
    # this change was invisible and both outputs were reused.
    panel = builder["panel"][1]
    size = 66 * 1024 * 1024
    with open(panel, "wb") as handle:
        handle.truncate(size)
    assert _run(builder) == 0
    builder["calls"].clear()
    before = panel.stat()
    with open(panel, "r+b") as handle:
        handle.seek(size // 2)
        old = handle.read(1)
        handle.seek(size // 2)
        handle.write(bytes([old[0] ^ 0xFF]))
    os.utime(panel, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert panel.stat().st_size == size and panel.stat().st_mtime_ns == before.st_mtime_ns
    assert _run(builder) == 0
    assert builder["calls"] == [("costs", "replication"), ("gate", "replication")]


def test_the_gate_and_the_comparison_read_the_lags_through_one_helper():
    from project import extension

    assert gate_module.newey_west_lags is extension.newey_west_lags
    assert compare.newey_west_lags is extension.newey_west_lags
    assert extension.statistics_settings() == {"newey_west_lags": extension.newey_west_lags()}
