"""Tests for the replication driver: output folders, cache stamp and the replication check."""

import argparse
import concurrent.futures
import importlib.util
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("replicate", ROOT / "scripts" / "03_replicate.py")
rep = importlib.util.module_from_spec(_spec)
sys.modules["replicate"] = rep
_spec.loader.exec_module(rep)


def test_primary_universe_writes_to_repo_result_folders():
    assert rep.tables_dir("vol_common") == ROOT / "results" / "replication" / "tables"
    assert rep.figures_dir("vol_common") == ROOT / "results" / "replication" / "figures"
    assert rep.tables_dir("vol_ns") == ROOT / "results" / "replication" / "tables" / "vol_ns"


def test_cache_stamp_and_verify(tmp_path, monkeypatch):
    monkeypatch.setattr(rep, "cohort_dir", lambda universe: tmp_path / universe / "cohorts")
    meta = tmp_path / "u" / "cohorts" / "cache_meta.json"
    with pytest.raises(SystemExit, match="no cache_meta.json"):
        rep.verify_cache("u", continued=True)
    assert not meta.exists()
    rep.stamp_cache("u", continued=True, force=False)
    assert json.loads(meta.read_text()) == {"normalization": "continued", "format": rep.CACHE_FORMAT}
    rep.verify_cache("u", continued=True)
    with pytest.raises(SystemExit, match="continued normalization"):
        rep.verify_cache("u", continued=False)
    with pytest.raises(SystemExit, match="--force"):
        rep.stamp_cache("u", continued=False, force=False)
    rep.stamp_cache("u", continued=False, force=True)
    rep.verify_cache("u", continued=False)


def test_cache_stamp_records_and_checks_formation_options(tmp_path, monkeypatch):
    monkeypatch.setattr(rep, "cohort_dir", lambda universe: tmp_path / universe / "cohorts")
    monkeypatch.setattr(rep, "FORMATION_OPTIONS", {"exclude_same_issuer": True, "max_stale_share": 0.95})
    meta = tmp_path / "u" / "cohorts" / "cache_meta.json"
    rep.stamp_cache("u", continued=True, force=False)
    assert json.loads(meta.read_text()) == {
        "normalization": "continued", "format": rep.CACHE_FORMAT,
        "exclude_same_issuer": True, "max_stale_share": 0.95,
    }
    rep.verify_cache("u", continued=True)
    monkeypatch.setattr(rep, "FORMATION_OPTIONS", {})
    with pytest.raises(SystemExit, match="exclude_same_issuer=True, this run uses no exclude"):
        rep.verify_cache("u", continued=True)
    with pytest.raises(SystemExit, match="--force"):
        rep.stamp_cache("u", continued=True, force=False)


def test_formation_options_stamp_every_value():
    defaults = argparse.Namespace(same_issuer="exclude", max_stale_share=None, telephone_sic="4811",
                                  trigger_sigma="rms", short_weights="position")
    assert rep.formation_options(defaults) == {
        "exclude_same_issuer": True, "telephone_sic": "4811", "trigger_sigma": "rms",
        "short_weights": "position",
    }
    other = argparse.Namespace(same_issuer="allow", max_stale_share=0.9, telephone_sic="481x",
                               trigger_sigma="std", short_weights="value")
    assert rep.formation_options(other) == {
        "exclude_same_issuer": False, "max_stale_share": 0.9, "telephone_sic": "481x",
        "trigger_sigma": "std", "short_weights": "value",
    }


def test_verify_names_an_unstamped_option(tmp_path, monkeypatch):
    monkeypatch.setattr(rep, "cohort_dir", lambda universe: tmp_path / universe / "cohorts")
    rep.stamp_cache("u", continued=True, force=False)
    monkeypatch.setattr(rep, "FORMATION_OPTIONS", {"max_stale_share": 0.95})
    with pytest.raises(SystemExit, match="no max_stale_share stamp"):
        rep.verify_cache("u", continued=True)
    monkeypatch.setattr(rep, "FORMATION_OPTIONS", {"telephone_sic": "4811"})
    with pytest.raises(SystemExit, match="no telephone_sic stamp"):
        rep.verify_cache("u", continued=True)
    monkeypatch.setattr(rep, "FORMATION_OPTIONS", {"trigger_sigma": "rms"})
    with pytest.raises(SystemExit, match="no trigger_sigma stamp"):
        rep.verify_cache("u", continued=True)
    monkeypatch.setattr(rep, "FORMATION_OPTIONS", {"short_weights": "position"})
    with pytest.raises(SystemExit, match="no short_weights stamp"):
        rep.verify_cache("u", continued=True)


def test_share_argument_is_a_unit_interval_value():
    assert rep._share("0.95") == 0.95 and rep._share("0") == 0.0 and rep._share("1") == 1.0
    for bad in ("1.5", "-0.1"):
        with pytest.raises(argparse.ArgumentTypeError):
            rep._share(bad)


def test_verify_refuses_an_old_format_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(rep, "cohort_dir", lambda universe: tmp_path / universe / "cohorts")
    meta = tmp_path / "u" / "cohorts" / "cache_meta.json"
    meta.parent.mkdir(parents=True)
    meta.write_text(json.dumps({"normalization": "continued"}))
    with pytest.raises(SystemExit, match="format None"):
        rep.verify_cache("u", continued=True)
    assert json.loads(meta.read_text()) == {"normalization": "continued"}


def _synthetic_panel() -> pd.DataFrame:
    rng = np.random.default_rng(7)
    dates = pd.bdate_range("2019-07-01", "2020-12-31")
    common = rng.normal(0, 0.01, len(dates))
    rows = []
    sics = {1: 4911, 2: 4911, 3: 6020, 4: 6020, 5: 3711, 6: 3711}
    for permno, sic in sics.items():
        noise = rng.normal(0, 0.004 if permno in (1, 2) else 0.012, len(dates))
        ret = common + noise
        rows.append(pd.DataFrame({
            "permno": permno, "date": dates, "ret": ret, "terminal": False,
            "cap": 100.0 * permno, "exch": "N", "common": True, "siccd": sic,
            # the vol_common universe's row flags: every row trades and is priced
            "prc_ok": True, "vol_zero": False, "vol_pos": True,
        }))
    return pd.concat(rows, ignore_index=True)


def test_cohort_job_caches_everything_the_tables_need(tmp_path, monkeypatch):
    panel = _synthetic_panel()
    dates = pd.DatetimeIndex(sorted(panel["date"].unique()))

    def load_daily(start, end, columns=None, permnos=None):
        sel = panel[(panel["date"] >= pd.Timestamp(start)) & (panel["date"] <= pd.Timestamp(end))]
        if permnos is not None:
            sel = sel[sel["permno"].isin(list(permnos))]
        return sel[list(columns)].reset_index(drop=True)

    monkeypatch.setattr(rep, "cohort_dir", lambda universe: tmp_path / universe / "cohorts")
    monkeypatch.setattr(rep, "load_daily", load_daily)
    monkeypatch.setattr(rep, "trading_calendar", lambda s, e: dates[(dates >= pd.Timestamp(s))
                                                                   & (dates <= pd.Timestamp(e))])
    monkeypatch.setattr(
        rep, "formation_universe",
        lambda s, e, universe, max_stale_share=None, panel=None: [1, 2, 3, 4, 5, 6],
    )
    rep.init_worker((pd.Series(dtype="int64"), pd.Series(dtype="int64")))

    job = rep.Job(2020, 7, (2020, 12), (0, 1), "vol_common", True)
    assert rep.build_cohort(job) == (2020, 7)
    assert rep.cohort_cache_complete(2020, 7, (0, 1), "vol_common")
    monthly, summaries = rep.load_summaries([(2020, 7)], "vol_common")
    summary = summaries[0]
    pairs = pd.read_parquet(tmp_path / "vol_common" / "cohorts" / "2020-07" / "pairs.parquet")
    assert summary["stocks"] == 6 and summary["pairs"] == len(pairs) >= 3
    assert summary["sector_counts"]["Utilities"] == 2
    assert summary["sector_counts"]["pairs_Financials"] == 1
    legs = np.r_[pairs["permno_1"].to_numpy(), pairs["permno_2"].to_numpy()]
    utility_share = float(np.isin(legs, [1, 2]).mean())
    assert summary["composition"]["all"]["weight_utilities"] == pytest.approx(utility_share)
    assert set(summary["trading"]) == set(rep.PORTFOLIOS)

    t1 = monthly[monthly["table"] == "t1"]
    assert set(t1["wait"]) == {0, 1} and set(t1["capital"]) == {
        *rep.T1_CAPITALS, *rep.LEG_CAPITALS}
    assert len(t1[(t1.wait == 1) & (t1.portfolio == "all") & (t1.capital == "committed")]) == 6
    t3 = monthly[monthly["table"] == "t3"]
    assert set(t3["sector"]) == {"Utilities", "Financials", "Industrials"}
    assert set(t3["portfolio"]) == {"all"}

    strategy, trading, composition, universe = rep.aggregate(monthly, summaries, (0, 1), (2020, 12))
    assert len(strategy[1]["all"]["employed"]) == 6
    assert strategy[1]["101-120"]["committed"].empty
    assert universe["mean_pairs_per_cohort"] == len(pairs)
    assert composition["all"]["weight_utilities"] == pytest.approx(utility_share)
    assert trading["all"]["avg_pairs_traded_per_period"] == summary["trading"]["all"]["n_opened"]
    table3, counts = rep.table3_from_cache(monthly, summaries, (2020, 12))
    assert set(table3["sector"]) == {"Utilities", "Financials", "Industrials"}
    assert counts["Utilities"].item() == 2
    trades = pd.read_parquet(tmp_path / "vol_common" / "cohorts" / "2020-07" / "w0_trades.parquet")
    assert {"open_day", "close_day"} <= set(trades.columns)


@pytest.mark.parametrize(
    "ours, paper, mark",
    [(1.05, 1.0, "✓"), (0.91, 1.0, "✓"), (1.2, 1.0, "~"), (0.7, 1.0, "✗"), (-1.0, 1.0, "✗"),
     (float("nan"), 1.0, ""), (1.0, 0.0, "")],
)
def test_marks_use_relative_gap(ours, paper, mark):
    assert rep._mark(ours, paper) == mark


def _figure1_json(fig_dir: Path, trades, levels=(1.1006, 1.106), rank=4) -> None:
    fig_dir.mkdir(parents=True, exist_ok=True)
    info = {"rank": rank, "sigma": 0.02, "start_levels": list(levels), "trades": trades,
            "png": "results/replication/figures/figure1.png"}
    (fig_dir / "figure1.json").write_text(json.dumps(info))


def test_check_reports_figure1_reproduced_within_tolerance(tmp_path):
    trades = [[8, 35], [46, 56], [76, 83], [85, 99], [108, 125]]
    _figure1_json(tmp_path / "fig", trades)
    (tmp_path / "tab").mkdir()
    text = rep.write_replication_check(tmp_path / "tab", tmp_path / "fig", "vol_common", "position").read_text()
    assert "Figure 1: reproduced" in text
    assert "| pair formed (rank) | 4 | top 5 | ✓ |" in text


def test_check_flags_figure1_with_a_missing_trade(tmp_path):
    _figure1_json(tmp_path / "fig", [[8, 35], [46, 56], [76, 83], [85, 99]])
    (tmp_path / "tab").mkdir()
    text = rep.write_replication_check(tmp_path / "tab", tmp_path / "fig", "vol_common", "position").read_text()
    assert "Figure 1: not reproduced" in text


def test_check_scores_table1_cells_against_the_paper(tmp_path):
    out = tmp_path / "tab"
    out.mkdir()
    cols, data = [], {}
    for panel in ("A", "B"):
        for p in rep.PORTFOLIOS:
            cols.append((panel, p))
            data[(panel, p)] = dict(rep.PAPER_TABLE1[panel][p])
    table = pd.DataFrame(data)
    table.columns = pd.MultiIndex.from_tuples(cols, names=["panel", "portfolio"])
    table.loc["mean", ("A", "top5")] *= 2.0
    table.to_csv(out / "table1.csv")
    text = rep.write_replication_check(out, tmp_path / "fig", "vol_common", "position").read_text()
    n = 2 * len(rep.PORTFOLIOS) * len(rep.PAPER_TABLE1["A"]["top5"])
    assert f"Table 1: Cells: {n}; ✓ {n - 1} (within 10%), ~ 0 (within 25%), ✗ 1." in text
    assert "Figure 1 (Kennecott vs Uniroyal" in text and "Not run" in text
    assert f"- Score: {n - 1:.1f} of {n} compared cells" in text


def test_check_header_describes_the_short_weight_it_was_run_with(tmp_path):
    (tmp_path / "tab").mkdir()
    pos = rep.write_replication_check(tmp_path / "tab", tmp_path / "fig", "vol_common",
                                      "position").read_text()
    val = rep.write_replication_check(tmp_path / "tab", tmp_path / "fig", "vol_common",
                                      "value").read_text()
    assert "a short by prod(1 - r)" in pos and "1.61-2.02" in pos and "floored at zero" in pos
    assert "a short by the shorted stock's value" in val and "1.60-1.90" in val
    assert "this run uses --short-weights\nvalue" in val
    assert "1.61-2.02" not in val and "floored at zero" not in val


def _paper_table1(out: Path, panels=("A", "B")) -> None:
    cols, data = [], {}
    for panel in panels:
        for p in rep.PORTFOLIOS:
            cols.append((panel, p))
            data[(panel, p)] = dict(rep.PAPER_TABLE1[panel][p])
    table = pd.DataFrame(data)
    table.columns = pd.MultiIndex.from_tuples(cols, names=["panel", "portfolio"])
    table.to_csv(out / "table1.csv")


def test_check_scores_tables_5_and_8(tmp_path):
    out = tmp_path / "tab"
    out.mkdir()
    _paper_table1(out)
    for fname, paper in zip(rep.DIAGNOSTIC_FILES, (rep.PAPER_TABLE5, rep.PAPER_TABLE8)):
        frame = pd.DataFrame(paper) * 3.0
        frame.index.name = "statistic"
        frame.to_csv(out / fname)
    text = rep.write_replication_check(out, tmp_path / "fig", "vol_common", "position").read_text()
    n = 2 * len(rep.PORTFOLIOS) * len(rep.PAPER_TABLE1["A"]["top5"])
    extra = sum(len(rep.PAPER_TABLE5[p]) + len(rep.PAPER_TABLE8[p]) for p in rep.PORTFOLIOS)
    assert f"- Score: {n:.1f} of {n + extra} compared cells" in text
    assert "Diagnostics" not in text
    block = text.split("## Table 5 Panel A")[1]
    assert "| var_5 | -6.426% / -2.142% ✗ |" in block
    assert "- Table 5 Panel A: Cells: 20; ✓ 0 (within 10%), ~ 0 (within 25%), ✗ 20." in text
    assert "## Table 4 (systematic risk, one-day wait)\n\nNot run" in text


def test_check_reports_a_missing_table1_panel_as_not_run(tmp_path):
    out = tmp_path / "tab"
    out.mkdir()
    _paper_table1(out, panels=("A",))
    text = rep.write_replication_check(out, tmp_path / "fig", "vol_common", "position").read_text()
    n = len(rep.PORTFOLIOS) * len(rep.PAPER_TABLE1["A"]["top5"])
    assert "Not run (needs `--wait 1`)." in text
    assert f"- Score: {n:.1f} of {n} compared cells" in text
    assert text.count("Not run (needs the one-day-wait series") == 3


def test_risk_tables_without_factors_write_sharpe_and_raw_correlations(tmp_path):
    idx = pd.date_range("1963-07-31", periods=60, freq="ME")
    rng = np.random.default_rng(3)
    base = rng.normal(0.008, 0.015, 60)
    series = {p: pd.Series(base + rng.normal(0, 0.01, 60), index=idx) for p in rep.PORTFOLIOS}
    rep.write_risk_tables(series, None, tmp_path)
    t4 = pd.read_csv(tmp_path / "table4.csv", index_col=0)
    assert list(t4.index) == ["sharpe"]
    # the equity premium is the factors' market column, so it needs the factors too
    assert not (tmp_path / "table4_equity_premium.csv").exists()
    s = series["top5"]
    assert t4.loc["sharpe", "top5"] == pytest.approx(s.mean() / s.std(ddof=1))
    f4 = pd.read_csv(tmp_path / "figure4.csv", index_col=0)
    assert list(f4.columns) == ["raw"]
    assert f4.loc["correlation, full sample", "raw"] == pytest.approx(
        series["top20"].corr(series["101-120"]))


def test_risk_tables_take_the_equity_premium_from_mkt_rf_and_print_alpha_t(tmp_path):
    idx = pd.date_range("1963-07-31", periods=120, freq="ME")
    rng = np.random.default_rng(5)
    factors = pd.DataFrame(rng.normal(0.005, 0.04, (130, len(rep.FACTORS))),
                           index=pd.date_range("1963-01-31", periods=130, freq="ME"),
                           columns=rep.FACTORS)
    series = {p: pd.Series(0.008 + 0.1 * factors["market"].loc[idx].to_numpy()
                           + rng.normal(0, 0.01, 120), index=idx) for p in rep.PORTFOLIOS}
    rep.write_risk_tables(series, factors, tmp_path)
    ep = pd.read_csv(tmp_path / "table4_equity_premium.csv", index_col=0).iloc[:, 0]
    mkt = factors["market"].loc[idx]  # the portfolio months only, not the factor file's
    assert ep["mean"] == pytest.approx(mkt.mean())
    assert ep["std"] == pytest.approx(mkt.std(ddof=1))
    t4 = pd.read_csv(tmp_path / "table4.csv", index_col=0)
    want = rep.factor_tstats(series["top20"], factors)
    assert t4.loc["t_intercept", "top20"] == pytest.approx(want["intercept"])
    rows = rep._alpha_t_rows(t4, "Table 4 (systematic risk, one-day wait)")
    assert len(rows) == 1 and " / " not in rows[0]  # unscored: the scorer skips rows without " / "
    assert f"{t4.loc['t_intercept', 'top5']:.2f} vs 3.81" in rows[0]


def test_reversal_alternative_is_reported_but_not_scored(tmp_path):
    idx = pd.date_range("1963-07-31", periods=474, freq="ME")
    rng = np.random.default_rng(6)
    factors = pd.DataFrame(rng.normal(0.005, 0.04, (474, len(rep.FACTORS))), index=idx,
                           columns=rep.FACTORS)
    series = {p: pd.Series(0.008 + 0.2 * factors["reversal"].to_numpy()
                           + rng.normal(0, 0.01, 474), index=idx) for p in rep.PORTFOLIOS}
    losers = pd.Series(rng.normal(0.01, 0.07, 474), index=idx)
    rep.write_risk_tables(series, factors, tmp_path)
    rep.write_reversal_alternative(series, factors, losers, tmp_path)
    alt = pd.read_csv(tmp_path / "reversal_alternative.csv", index_col=0)
    assert {f"{h}_{r}" for h in ("full", "pre", "post") for r in rep.FACTOR_ROWS} == set(alt.index)
    want = rep.factor_regression(series["top5"], factors.assign(reversal=losers))
    assert alt.loc["full_reversal", "top5"] == pytest.approx(want["reversal"])
    frame = pd.DataFrame(rep.PAPER_TABLE8)
    frame.index.name = "statistic"
    frame.to_csv(tmp_path / "table8_subperiod.csv")
    lines = rep._reversal_alternative_section(tmp_path, ["✓", "~"])
    assert lines[0].startswith("## Reversal factor")
    # the scorer only reads rows with " / ": none of these may carry one
    assert not [line for line in lines if line.startswith("|") and " / " in line]
    # the closing line sets the alternative's total against the scored total passed in
    tail = lines[-2]
    assert tail.startswith("With this series the 84 regression cells would score")
    assert "instead of 1.5." in tail


def _jobs(months=(1, 2, 3)):
    return [rep.Job(2020, month, (2020, 12), (0,), "vol_common", True) for month in months]


class TestPoolFallback:
    """Only a refused pool is a missing pool; a cohort's own error is its own."""

    def test_a_refused_pool_is_what_falls_back(self, monkeypatch):
        class Refused:
            def __init__(self, *args, **kwargs):
                raise PermissionError("no semaphores in this sandbox")

            def __enter__(self):  # pragma: no cover - the constructor already raised
                return self

            def __exit__(self, *exc):
                return False

        monkeypatch.setattr(rep, "ProcessPoolExecutor", Refused)
        with pytest.raises(rep._PoolUnavailable, match="no semaphores"):
            rep._run_pool(_jobs(), 2, (), 0.0)

    def test_a_cohorts_own_error_is_not_blamed_on_the_pool(self, monkeypatch):
        """A missing year parquet must not read as "pool unavailable" and rerun
        every finished cohort in a forked second pass that fails the same way."""
        monkeypatch.setattr(rep, "ProcessPoolExecutor", concurrent.futures.ThreadPoolExecutor)
        monkeypatch.setattr(rep, "pin_arrow_threads", lambda: None, raising=False)
        monkeypatch.setattr(rep, "build_cohort", _raise(FileNotFoundError("1999.parquet")))
        with pytest.raises(FileNotFoundError, match="1999.parquet"):
            rep._run_pool(_jobs(), 2, (), 0.0)


def _raise(exc):
    def build(job):
        raise exc

    return build


@pytest.mark.skipif(not hasattr(os, "fork"), reason="the fork runner needs os.fork")
class TestForkRunnerFailures:
    """A worker that dies is a failure of its block, not a block of successes."""

    def test_a_killed_worker_fails_every_cohort_it_never_ran(self, monkeypatch):
        def killed(job):
            os._exit(9)  # the OOM killer: no status, no files

        monkeypatch.setattr(rep, "build_cohort", killed)
        monkeypatch.setattr(rep, "pin_arrow_threads", lambda: None, raising=False)
        with pytest.raises(RuntimeError, match=r"3 cohort\(s\) failed"):
            rep._run_fork(_jobs(), 1, time.perf_counter())

    def test_ctrl_c_is_not_recorded_as_a_cohort_error(self, monkeypatch):
        """``except BaseException`` swallowed SIGINT and moved to the next job:
        each child aborted its current cohort and still built up to seven more."""
        monkeypatch.setattr(rep, "build_cohort", _raise(KeyboardInterrupt()))
        monkeypatch.setattr(rep, "pin_arrow_threads", lambda: None, raising=False)
        with pytest.raises(RuntimeError) as raised:
            rep._run_fork(_jobs(months=(1,)), 1, time.perf_counter())
        assert "reported nothing for it" in str(raised.value)
        assert "KeyboardInterrupt" not in str(raised.value)
