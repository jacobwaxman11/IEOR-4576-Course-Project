"""Carryovers from PR #8 that leave main's trading and accounting defaults intact."""
# ruff: noqa: E402 -- claim scripts live outside the installed package.
import json
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from project.export_reports import ARTIFACTS, export, verify

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "claims"))
import table6_report as t6
import table7 as t7
import table9a as t9


def bootstrap_frames():
    frames = []
    for cohort in pd.period_range("1963-07", "2002-12", freq="M"):
        months = pd.period_range(cohort, min(cohort + 5, pd.Period("2002-12", freq="M")))
        values = np.array([m.month / 1000 for m in months])[:, None] * np.ones((1, 16))
        frames.append({"cohort": str(cohort), "months": [m.year * 12 + m.month for m in months],
                       "true": values, "random": np.stack([values / 2, values / 3]),
                       "stats": {"universe": 100, "waits": {}}})
    return frames


def test_table6_report_rejects_partial_sample_before_statistics(monkeypatch, tmp_path):
    frames = bootstrap_frames()[:1]
    monkeypatch.setattr(t6.t6, "load_cohort_outputs", lambda _: frames)
    with pytest.raises(ValueError, match="every cohort"):
        t6.collect(tmp_path, 2)


def test_table6_full_report_preserves_idle_cohort_exclusion(monkeypatch, tmp_path):
    frames = bootstrap_frames()
    # A legitimately idle employed-capital cohort; other cohorts cover these months.
    frames[1]["true"][:, 0] = np.nan
    frames[1]["random"][:, :, 0] = np.nan
    monkeypatch.setattr(t6.t6, "load_cohort_outputs", lambda _: frames)
    stats, _, meta = t6.collect(tmp_path, 2)
    assert meta["cohorts"] == 474 and meta["months"] == 474
    assert len(stats) == 16


@pytest.mark.parametrize("damage", ["months", "draws", "infinity", "all_idle"])
def test_table6_rejects_bad_inputs_even_when_other_cohorts_cover_them(
        damage, monkeypatch, tmp_path):
    frames = bootstrap_frames()
    if damage == "months":
        frames[1]["months"][1] = frames[1]["months"][0]
    elif damage == "draws":
        frames[1]["random"] = frames[1]["random"][:1]
    elif damage == "infinity":
        frames[1]["random"][0, 0, 0] = np.inf
    else:
        for frame in frames:
            frame["true"][:, 0] = np.nan
    monkeypatch.setattr(t6.t6, "load_cohort_outputs", lambda _: frames)
    with pytest.raises(ValueError):
        t6.collect(tmp_path, 2)


def test_scored_table6_requires_200_draws(tmp_path):
    (tmp_path / "cohorts").mkdir()
    (tmp_path / "run_params.json").write_text(json.dumps({"close_rule": "true", "reps": 199}))
    with pytest.raises(SystemExit, match="200 replications"):
        t7.rep.table6_from_cache(tmp_path)


@pytest.mark.parametrize("leg", [10, 11, 0])
def test_table9a_fails_for_outside_unknown_or_ineligible_legs(leg, monkeypatch, tmp_path):
    import project.data as data

    (tmp_path / "cohorts").mkdir()
    (tmp_path / "cohorts/cache_meta.json").write_text(json.dumps(
        {"universe": "volpos_common", "max_stale_share": None, "size_deciles_top": 3}))
    row = pd.DataFrame({"permno": range(1, 11), "cap": np.arange(100, 0, -10),
                        "exch": ["N"] * 10, "common": [True] * 10})
    monkeypatch.setattr(data, "load_daily", lambda *a, **kw: row)
    monkeypatch.setattr(data, "trading_calendar", lambda *a: pd.DatetimeIndex(["2019-12-31"]))

    def universe(*args, **kwargs):
        assert kwargs == {"universe": "volpos_common", "max_stale_share": None}
        return pd.Index(range(1, 11))

    monkeypatch.setattr(data, "formation_universe", universe)
    monkeypatch.setattr(pd, "read_parquet", lambda *a, **kw: pd.DataFrame(
        {"permno_1": [1], "permno_2": [leg]}))
    with pytest.raises(ValueError, match="formation/size screen"):
        t9.check_cohort(tmp_path, "2020-01")
    monkeypatch.setattr(pd, "read_parquet", lambda *a, **kw: pd.DataFrame(
        {"permno_1": [1], "permno_2": [2]}))
    assert "legs outside deciles 1-3 0" in t9.check_cohort(tmp_path, "2020-01")


def test_table7_build_uses_matching_factors_for_both_alpha_decompositions(monkeypatch, tmp_path):
    rng = np.random.default_rng(4576)
    dates = pd.date_range("1963-07-31", periods=240, freq="ME")
    factors = pd.DataFrame({k: rng.normal(0, .02, len(dates)) for k in t7.FACTORS}, index=dates)
    factors["rf"] = .003
    losers = pd.Series(.01 + rng.normal(0, .03, len(dates)), index=dates)
    books, portfolios = {}, {}
    for p in t7.PAPER_PORTFOLIOS:
        long = .003 + .6 * losers + .2 * factors.market
        short = .001 + .1 * losers + .1 * factors.market
        books[p + "|long_book"], books[p + "|short_book"] = long, short
        portfolios[p] = long - short
    (tmp_path / "cohorts").mkdir()
    (tmp_path / "cohorts/cache_meta.json").write_text(json.dumps({"format": t7.rep.CACHE_FORMAT}))
    monkeypatch.setattr(t7, "resolve_cache", lambda *a: tmp_path)
    monkeypatch.setattr(t7, "cohort_list", lambda *a: [(1963, 7)])
    monkeypatch.setattr(t7.rep, "load_summaries", lambda *a: (pd.DataFrame(), []))
    monkeypatch.setattr(t7, "book_series", lambda *a: books)
    monkeypatch.setattr(t7, "portfolio_series", lambda *a: portfolios)
    monkeypatch.setattr(t7, "french_dir_or_none", lambda *a: tmp_path)
    monkeypatch.setattr(t7, "load_losers_only", lambda *a: losers)
    result = t7.build(factors=factors)
    for key in ("decomposition", "decomposition_st_rev"):
        frame = result[key]
        np.testing.assert_allclose(frame.ours_pair_alpha,
                                   frame.ours_long_alpha + frame.ours_short_contribution,
                                   rtol=0, atol=1e-12)
    # The old cross-factor control produces a measurable, false attribution gap.
    old = t7.decomposition(result["table_st_rev"], result["control"])
    assert (old.ours_pair_alpha - old.ours_long_alpha - old.ours_short_contribution).abs().max() > .001


@pytest.fixture
def publication_run(tmp_path):
    run = tmp_path / "run"
    shutil.copytree(ROOT / "report/replication/outputs", run)
    monthly = pd.read_csv(run / "tables/monthly_returns.csv", parse_dates=["month_end"])
    monthly.to_parquet(run / "tables/monthly_returns.parquet", index=False)
    shutil.copyfile(ROOT / "report/replication/REPLICATION_CHECK.md",
                    run / "tables/replication_check.md")
    return run


def test_export_validates_current_aggregates_and_detects_later_changes(publication_run, tmp_path):
    destination = tmp_path / "published/outputs"
    (publication_run / "tables/security_observations.csv").write_text("permno,ret\n1,.01\n")
    manifest = export(publication_run, destination)
    assert manifest["validation"]["score"] == 411
    assert manifest["validation"]["cells"] == 865
    assert manifest["validation"]["months"] == 474
    assert manifest["validation"]["series"] == 16
    assert verify(destination) == manifest
    assert not (destination / "tables/security_observations.csv").exists()
    assert not list(destination.rglob("*.parquet"))
    for name in ARTIFACTS:
        assert (destination / name).read_bytes() == (publication_run / name).read_bytes()
    (destination / "tables/table7.csv").write_text("changed")
    with pytest.raises(ValueError, match="checksum"):
        verify(destination)


@pytest.mark.parametrize("damage", ["month", "orphan", "table1", "table7", "schema", "check", "file"])
def test_invalid_export_writes_nothing(damage, publication_run, tmp_path):
    monthly_path = publication_run / "tables/monthly_returns.parquet"
    monthly = pd.read_parquet(monthly_path)
    if damage == "month":
        monthly.iloc[1:].to_parquet(monthly_path, index=False)
    elif damage == "orphan":
        monthly.loc[0, "wait"] = np.nan
        monthly.to_parquet(monthly_path, index=False)
    elif damage == "schema":
        monthly.assign(permno=1).to_parquet(monthly_path, index=False)
    elif damage == "table1":
        path = publication_run / "tables/table1.csv"
        frame = pd.read_csv(path, header=[0, 1], index_col=0)
        frame.loc["mean", ("A", "top5")] += .001
        frame.to_csv(path)
    elif damage == "table7":
        path = publication_run / "tables/table7.csv"
        frame = pd.read_csv(path, index_col=0)
        frame.loc["long: mean monthly return", "top5"] += .001
        frame.to_csv(path)
    elif damage == "check":
        (publication_run / "tables/replication_check.md").write_text("partial check")
    else:
        (publication_run / "figures/figure4.png").unlink()
    destination = tmp_path / "published/outputs"
    with pytest.raises((ValueError, FileNotFoundError)):
        export(publication_run, destination)
    assert not destination.exists()


def test_docs_sync_uses_the_validated_exporter(publication_run, monkeypatch, tmp_path):
    sys.path.insert(0, str(ROOT / "scripts"))
    import docs_sync

    root = tmp_path / "checkout"
    (root / "results").mkdir(parents=True)
    shutil.move(publication_run, root / "results/replication")
    destination = root / "report/replication/outputs"
    monkeypatch.setattr(docs_sync, "ROOT", root)
    monkeypatch.setattr(docs_sync, "OUTPUTS", destination)
    docs_sync.copy_outputs()
    assert verify(destination)["validation"]["score"] == 411
