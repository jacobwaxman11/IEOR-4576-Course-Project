"""Tests of the master comparison (``project.extension.compare``).

The assembly tests use synthetic monthly series whose means are known, so the master
table's arithmetic is pinned without any CRSP data.  The identity tests pin the one thing
the task calls the proof: a perturbed net series must fail the gross check, and an exact
copy must pass it to ``1e-12``.
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from project.extension import compare

MONTHS = [f"2020-{month:02d}" for month in range(1, 13)]
CAPITALS = ("committed", "employed")


def _month_end(month: str) -> pd.Timestamp:
    return pd.Timestamp(f"{month}-01") + pd.offsets.MonthEnd(0)


def _frame(months, values, *, capital="committed", portfolio="top20", wait=1,
           scenario=None, method=None) -> pd.DataFrame:
    """One shared-schema block with a known monthly return path."""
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


def _costs_frame(months, scenarios: dict[str, np.ndarray]) -> pd.DataFrame:
    """A costs frame with every scenario on both capital bases."""
    frames = []
    for scenario, values in scenarios.items():
        for capital in CAPITALS:
            frames.append(_frame(months, values, capital=capital, scenario=scenario))
    return pd.concat(frames, ignore_index=True)


def _factors(months) -> pd.DataFrame:
    """A two-factor panel that spans the synthetic months."""
    generator = np.random.default_rng(7)
    return pd.DataFrame(
        generator.normal(size=(len(months), 2)), index=pd.DatetimeIndex(
            [_month_end(month) for month in months]), columns=["mkt_rf", "smb"])


def _entries(**overrides) -> list[dict]:
    entry = {
        "name": "synthetic", "label": "synthetic", "costs_label": "synthetic",
        "identity_start": MONTHS[0], "identity_end": MONTHS[-1],
        "out_of_sample": "full",
        "periods": [{"name": "full", "start": MONTHS[0], "end": MONTHS[-1]}],
    }
    entry.update(overrides)
    return [entry]


# --------------------------------------------------------------------------------------
# Master-table assembly
# --------------------------------------------------------------------------------------
def test_master_table_assembles_one_row_per_period_and_scenario():
    gross = 0.010 + 0.001 * np.cos(np.arange(len(MONTHS)))
    net = 0.008 + 0.001 * np.cos(np.arange(len(MONTHS)))
    source = pd.concat([_frame(MONTHS, gross, capital=capital) for capital in CAPITALS],
                       ignore_index=True)
    costs = _costs_frame(MONTHS, {"S1": gross, "S2": net, "S3": net})
    master = compare.assemble_master(
        _entries(), {"synthetic": ["-"]}, {("synthetic", "-"): costs},
        {"replication_current": _factors(MONTHS), "ff5_ind": _factors(MONTHS)},
        threshold=1.96)

    assert len(master) == 3
    assert list(master["scenario"]) == ["S1", "S2", "S3"]
    assert set(master["period"]) == {"full"}
    assert master["n_months"].tolist() == [len(MONTHS)] * 3
    s3 = master[master["scenario"] == "S3"].iloc[0]
    assert s3["mean_committed"] == pytest.approx(float(np.mean(net)))
    assert s3["mean_employed"] == pytest.approx(float(np.mean(net)))
    assert s3["sharpe_committed"] > 0
    assert np.isfinite(s3["gate_alpha_ff5_ind"])
    assert np.isfinite(s3["gate_t_replication_current"])
    # The identity holds on this synthetic source, by construction.
    identity = compare.identity_checks(
        _entries(), {("synthetic", "-"): source}, {("synthetic", "-"): costs})
    assert len(identity) == len(CAPITALS)
    assert identity["passed"].all()


def test_the_decision_column_is_s3_only_and_uses_the_threshold():
    values = 0.010 + 0.001 * np.cos(np.arange(len(MONTHS)))
    costs = _costs_frame(MONTHS, {"S1": values, "S2": values, "S3": values})
    factors = {"ff5_ind": _factors(MONTHS)}
    master = compare.assemble_master(
        _entries(), {"synthetic": ["-"]}, {("synthetic", "-"): costs}, factors,
        threshold=1.96)
    assert bool(master.loc[master["scenario"] == "S3", "pass"].iloc[0])
    assert not master.loc[master["scenario"] != "S3", "pass"].any()
    # A threshold above the synthetic alpha t-statistic turns the S3 row off.
    strict = compare.assemble_master(
        _entries(), {"synthetic": ["-"]}, {("synthetic", "-"): costs}, factors,
        threshold=1e9)
    assert not strict["pass"].any()


def test_the_answer_names_the_series_that_passes_out_of_sample():
    values = 0.010 + 0.001 * np.cos(np.arange(len(MONTHS)))
    costs = _costs_frame(MONTHS, {"S1": values, "S2": values, "S3": values})
    master = compare.assemble_master(
        _entries(), {"synthetic": ["-"]}, {("synthetic", "-"): costs},
        {"ff5_ind": _factors(MONTHS)}, threshold=1.96)
    answer = compare.answer_text(master, _entries(), threshold=1.96)
    assert "clears the decision rule" in answer
    assert "synthetic" in answer
    assert answer.strip().endswith(".")
    assert len(answer.strip().split(". ")) == 3


# --------------------------------------------------------------------------------------
# Identity checks
# --------------------------------------------------------------------------------------
def test_identity_check_passes_an_exact_copy_and_fails_a_perturbed_series():
    values = 0.010 + 0.001 * np.cos(np.arange(len(MONTHS)))
    source = pd.concat([_frame(MONTHS, values, capital=capital) for capital in CAPITALS],
                       ignore_index=True)
    exact = _costs_frame(MONTHS, {"S1": values})
    entries = _entries()

    passed = compare.identity_checks(
        entries, {("synthetic", "-"): source}, {("synthetic", "-"): exact})
    assert passed["passed"].all()
    assert passed["max_abs_diff"].max() == pytest.approx(0.0, abs=1e-15)

    perturbed_values = values.copy()
    perturbed_values[5] += 1e-6
    perturbed = _costs_frame(MONTHS, {"S1": perturbed_values})
    failed = compare.identity_checks(
        entries, {("synthetic", "-"): source}, {("synthetic", "-"): perturbed})
    assert not failed["passed"].any()
    assert failed["max_abs_diff"].max() == pytest.approx(1e-6, rel=1e-6)


def test_identity_check_notices_a_missing_month():
    values = 0.010 + 0.001 * np.cos(np.arange(len(MONTHS)))
    source = pd.concat([_frame(MONTHS, values, capital=capital) for capital in CAPITALS],
                       ignore_index=True)
    short = _costs_frame(MONTHS[:-1], {"S1": values[:-1]})
    rows = compare.identity_checks(
        _entries(), {("synthetic", "-"): source}, {("synthetic", "-"): short})
    assert (rows["missing_months"] == 1).all()
    assert not rows["passed"].any()


# --------------------------------------------------------------------------------------
# Optional inputs
# --------------------------------------------------------------------------------------
def test_a_missing_optional_series_is_skipped_with_a_notice(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(compare, "ROOT", tmp_path)
    present_path = tmp_path / "results/replication/tables/monthly_returns.parquet"
    present_path.parent.mkdir(parents=True)
    present_path.write_bytes(b"placeholder")
    entries = [
        {"name": "replication", "label": "replication",
         "path": "results/replication/tables/monthly_returns.parquet"},
        {"name": "e3", "label": "e3", "optional": True,
         "path": "results/extension/e3/tables/monthly_returns.parquet"},
    ]
    present = compare.select_present(entries)
    assert [entry["name"] for entry in present] == ["replication"]
    assert "optional series 'e3' is absent" in capsys.readouterr().out


def test_a_missing_required_series_is_an_error(tmp_path, monkeypatch):
    monkeypatch.setattr(compare, "ROOT", tmp_path)
    entries = [{"name": "e1", "label": "e1",
                "path": "results/extension/e1/tables/monthly_returns.parquet"}]
    with pytest.raises(FileNotFoundError):
        compare.select_present(entries)


# --------------------------------------------------------------------------------------
# E3's chosen configuration
# --------------------------------------------------------------------------------------
def _e3_entry(tmp_path, selection: dict | None) -> dict:
    """An E3 entry whose series exists, with or without its selection file."""
    series = tmp_path / "results/extension/e3/tables/monthly_returns.parquet"
    series.parent.mkdir(parents=True, exist_ok=True)
    series.write_bytes(b"placeholder")
    if selection is not None:
        (series.parent / "selection.json").write_text(json.dumps(selection))
    return {
        "name": "e3", "label": "e3", "optional": True,
        "path": "results/extension/e3/tables/monthly_returns.parquet",
        "methods": ["distance"],
        "chosen_from": "results/extension/e3/tables/selection.json",
    }


def test_the_chosen_configuration_is_read_from_the_selection_file(tmp_path, monkeypatch):
    monkeypatch.setattr(compare, "ROOT", tmp_path)
    entry = _e3_entry(tmp_path, {"chosen": {"model": "lightgbm",
                                            "config": "lightgbm__01"}})
    assert compare.selected_method(entry) == "lightgbm__01"
    # The baseline first, then the configuration the rerun chose; no hard-coded name.
    assert compare._methods(entry, pd.DataFrame()) == ["distance", "lightgbm__01"]
    assert [item["name"] for item in compare.select_present([entry])] == ["e3"]


def test_a_missing_selection_file_skips_e3_with_a_notice(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(compare, "ROOT", tmp_path)
    entry = _e3_entry(tmp_path, None)
    assert compare.selected_method(entry) is None
    assert compare.select_present([entry]) == []
    assert "no chosen configuration" in capsys.readouterr().out


def test_the_s3_cross_check_reports_the_maximum_difference(tmp_path, monkeypatch):
    monkeypatch.setattr(compare, "ROOT", tmp_path)
    values = 0.008 + 0.001 * np.cos(np.arange(len(MONTHS)))
    own = _frame(MONTHS, values, capital="employed")
    own["method"] = "lightgbm__01"
    path = tmp_path / "results/extension/e3/tables/monthly_returns_net_s3.parquet"
    path.parent.mkdir(parents=True)
    own.to_parquet(path, index=False)
    entry = {"name": "e3", "label": "e3",
             "net_s3_cross_check":
                 "results/extension/e3/tables/monthly_returns_net_s3.parquet"}
    model = _costs_frame(MONTHS, {"S3": values})
    rows = compare.s3_cross_check([entry], {("e3", "lightgbm__01"): model})
    assert len(rows) == 1
    assert rows["passed"].all()
    assert rows["max_abs_diff"].max() == pytest.approx(0.0, abs=1e-15)

    perturbed = values.copy()
    perturbed[3] += 1e-5
    model = _costs_frame(MONTHS, {"S3": perturbed})
    rows = compare.s3_cross_check([entry], {("e3", "lightgbm__01"): model})
    assert not rows["passed"].any()
    assert rows["max_abs_diff"].max() == pytest.approx(1e-5, rel=1e-6)


# --------------------------------------------------------------------------------------
# Break-even table
# --------------------------------------------------------------------------------------
def test_breakeven_joins_the_two_costs_tables_and_the_paper_line():
    replication = pd.DataFrame([
        {"decade": "1990s", "portfolio": "top20", "capital": "employed",
         "gross_sum": 0.0032, "exposure_sum": 0.40, "n_months": 120},
        {"decade": "2000s", "portfolio": "top20", "capital": "employed",
         "gross_sum": 0.0072, "exposure_sum": 0.72, "n_months": 36},
    ])
    e1 = pd.DataFrame([
        {"decade": "2000s", "portfolio": "top20", "capital": "employed",
         "gross_sum": 0.0021, "exposure_sum": 0.42, "n_months": 84},
        {"decade": "2020s", "portfolio": "top20", "capital": "employed",
         "gross_sum": 0.0030, "exposure_sum": 0.75, "n_months": 75},
    ])
    table = compare.breakeven_table(replication, e1)
    assert list(table["decade"]) == list(compare.DECADES)
    assert table["paper_bp"].eq(compare.PAPER_BREAKEVEN_BP).all()
    nineties = table.loc[table["decade"] == "1990s"].iloc[0]
    assert nineties["breakeven_bp"] == pytest.approx(80.0)
    # 2000s: the sources' turnover exposures differ (0.72 over 36 months against 0.42 over
    # 84), so the gross sums and the exposure sums are added before dividing:
    # (0.0072 + 0.0021) / (0.72 + 0.42) = 0.0093 / 1.14 = 0.008158 -> 81.58 bp.  The old
    # assertion was the month-weighted mean of the two ratios,
    # (0.010 x 36 + 0.005 x 84) / 120 = 0.0065 -> 65 bp, which pools ratios whose
    # denominators are not the same population and overweights E1's low-turnover months.
    two_thousands = table.loc[table["decade"] == "2000s"].iloc[0]
    assert two_thousands["breakeven_bp"] == pytest.approx(0.0093 / 1.14 * 1e4)
    assert two_thousands["breakeven_bp"] != pytest.approx(65.0)
    assert two_thousands["n_months_replication"] == 36
    assert two_thousands["n_months_e1"] == 84


def test_answer_text_labels_post_test_and_diagnostic_series(tmp_path, monkeypatch):
    monkeypatch.setattr(compare, "ROOT", tmp_path)
    e4_sel = tmp_path / "results/extension/e4/tables/selection.json"
    e4_sel.parent.mkdir(parents=True)
    e4_sel.write_text('{"chosen": {"config": "w60_k2_c5", "beats_monitor_off_on_train": false}}')
    entries = [
        {"name": "e2", "out_of_sample": "test"},
        {"name": "e4", "out_of_sample": "test",
         "chosen_from": "results/extension/e4/tables/selection.json"},
        {"name": "e5", "out_of_sample": "test"},
    ]
    master = pd.DataFrame([
        {"series": "e2", "method": "distance", "period": "test", "scenario": "S3",
         "n_months": 12, "gate_alpha_ff5_ind": -0.0020, "gate_t_ff5_ind": -2.89, "pass": False},
        {"series": "e2", "method": "correlation", "period": "test", "scenario": "S3",
         "n_months": 12, "gate_alpha_ff5_ind": 0.0015, "gate_t_ff5_ind": 1.30, "pass": False},
        {"series": "e2", "method": "cointegration_two_way", "period": "test", "scenario": "S3",
         "n_months": 12, "gate_alpha_ff5_ind": -0.0009, "gate_t_ff5_ind": -0.87, "pass": False},
        {"series": "e2", "method": "johansen", "period": "test", "scenario": "S3",
         "n_months": 12, "gate_alpha_ff5_ind": -0.0017, "gate_t_ff5_ind": -1.87, "pass": False},
        {"series": "e4", "method": "w60_k2_c5", "period": "test", "scenario": "S3",
         "n_months": 12, "gate_alpha_ff5_ind": -0.0020, "gate_t_ff5_ind": -3.23, "pass": False},
        {"series": "e5", "method": "regime_choice", "period": "test", "scenario": "S3",
         "n_months": 12, "gate_alpha_ff5_ind": -0.0006, "gate_t_ff5_ind": -0.66, "pass": False},
    ])
    answer = compare.answer_text(master, entries, threshold=1.96)
    assert "for none of the primary pre-test series." in answer
    assert "e2 distance (alpha" in answer
    assert "Reported separately as post-test and diagnostic evidence" in answer
    assert "e2 correlation [post-test] (alpha 0.15%/month, t = 1.30)" in answer
    assert "e2 cointegration_two_way [post-test] (" in answer
    assert "e2 johansen [post-test] (" in answer
    assert "e4 w60_k2_c5 [diagnostic] (" in answer
    assert "e5 regime_choice [post-test] (" in answer

    # Even if a post-test series had pass=True, it must never headline "clears the decision rule".
    master_pass = master.copy()
    master_pass.loc[master_pass["method"] == "correlation", ["gate_t_ff5_ind", "pass"]] = [2.50, True]
    answer_pass = compare.answer_text(master_pass, entries, threshold=1.96)
    first_sentence = answer_pass.split(". ")[0]
    assert "for none of the primary pre-test series" in first_sentence
    assert "correlation" not in first_sentence
    assert "e2 correlation [post-test] (alpha 0.15%/month, t = 2.50) reaches t >= 1.96" in answer_pass
