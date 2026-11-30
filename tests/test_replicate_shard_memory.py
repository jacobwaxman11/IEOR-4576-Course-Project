"""Tests for the shard-memory work on the replication driver (issue #183).

Three things are guarded here:

* the arrow formation scan (``replicate._formation_scan``) must return exactly
  what ``project.data.formation_universe`` returns and exactly the same narrow
  ``permno, date, ret`` frame -- it replaces that call on the default path, so
  any drift would change the shipped cohorts;
* the fast path must stand aside whenever this module's ``load_daily`` was
  replaced (the tests and any staged panel), so a caller's own reader decides
  what the window holds;
* the knobs the change adds -- ``_shard_size``'s explicit shard count and the
  lazily imported statsmodels -- keep their defaults and their outputs.
"""

import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

ROOT = Path(__file__).resolve().parents[1]

import project.replicate as rep
from project import data as pdata

PANEL_COLUMNS = ["permno", "date", "ret", "terminal", "siccd", "exch", "cap",
                 "tr", "prc_ok", "vol_zero", "vol_pos", "common", "ns"]


def _panel(dates: pd.DatetimeIndex) -> pd.DataFrame:
    """Eight stocks over ``dates``, each exercising one branch of the rule.

    1: plain eligible stock. 2: one row the day rule rejects. 3: never moves
    (frozen quote). 4: shares-of-beneficial-interest, not common. 5: three
    frozen-quote days but moving otherwise (``max_stale_share``). 6: missing a
    date. 7: NaN returns on the frozen days (pandas folds them to zero, arrow
    must too). 8: an eligible stock with a single large move.
    """
    rows = []
    for permno in range(1, 9):
        frame = pd.DataFrame({
            "permno": permno,
            "date": dates,
            "ret": np.linspace(0.001 * permno, 0.002 * permno, len(dates)),
            "terminal": False,
            "siccd": 4911,
            "exch": "N",
            "cap": 100.0 * permno,
            "tr": True,
            "prc_ok": True,
            "vol_zero": False,
            "vol_pos": True,
            "common": True,
            "ns": False,
        })
        if permno == 2:
            frame.loc[3, "prc_ok"] = False
        if permno == 3:
            frame["ret"] = 0.0
        if permno == 4:
            frame["common"] = False
            frame["ns"] = True
        if permno == 5:
            frozen = frame.index[:3]
            frame.loc[frozen, "ret"] = 0.0
            frame.loc[frozen, ["vol_zero", "vol_pos"]] = False
        if permno == 6:
            frame = frame.drop(index=5)
        if permno == 7:
            frozen = frame.index[:4]
            frame.loc[frozen, "ret"] = np.nan
            frame.loc[frozen, ["vol_zero", "vol_pos"]] = False
        if permno == 8:
            frame.loc[frame.index[0], "ret"] = 0.5
        rows.append(frame)
    return pd.concat(rows, ignore_index=True)[PANEL_COLUMNS]


@pytest.fixture()
def staged(tmp_path, monkeypatch):
    """A one-year processed panel on disk, with the trading calendar staged too."""
    dates = pd.bdate_range("1999-01-04", "1999-01-29")
    panel = _panel(dates)
    panel.to_parquet(tmp_path / "1999.parquet", index=False)
    monkeypatch.setattr(pdata, "PROCESSED_DIR", tmp_path)
    monkeypatch.setattr(pdata, "trading_calendar",
                        lambda start, end: dates[(dates >= pd.Timestamp(start))
                                                 & (dates <= pd.Timestamp(end))])
    monkeypatch.setattr(rep, "trading_calendar", pdata.trading_calendar)
    return panel, dates


@pytest.mark.parametrize("universe", sorted(pdata.UNIVERSES))
@pytest.mark.parametrize("max_stale_share", [None, 0.1])
def test_arrow_scan_matches_the_pandas_rule(staged, universe, max_stale_share):
    panel, dates = staged
    start, end = dates[0], dates[-1]
    expected = pdata.formation_universe(start, end, universe=universe,
                                        max_stale_share=max_stale_share)
    got, form = rep._formation_scan(start, end, universe, max_stale_share, len(dates))
    assert list(got) == list(expected)
    assert got.name == expected.name == "permno"
    wanted = panel.loc[panel["permno"].isin(set(expected)), ["permno", "date", "ret"]]
    assert_frame_equal(
        form.sort_values(["permno", "date"]).reset_index(drop=True),
        wanted.sort_values(["permno", "date"]).reset_index(drop=True),
        check_exact=True,
    )


def test_arrow_scan_keeps_nan_returns_out_of_the_frozen_count(staged):
    """A stored NaN is a zero return for the rule, not a missing row."""
    panel, dates = staged
    start, end = dates[0], dates[-1]
    # The window has 20 trading days: 5 is frozen on 3 of them (15%), 7 on 4
    # (exactly 20%). So 0.1 drops both, 0.19 keeps 5 and drops 7, and 0.2 is
    # the boundary case where 7 stays (``<=``, as in the pandas rule).
    def scanned(share):
        return set(rep._formation_scan(start, end, "vol_common", share, len(dates))[0])

    assert 5 not in scanned(0.1) and 7 not in scanned(0.1)
    assert 5 in scanned(0.19) and 7 not in scanned(0.19)
    assert 5 in scanned(0.2) and 7 in scanned(0.2)


def test_the_arrow_scan_steps_aside_for_a_replaced_reader(monkeypatch):
    assert rep._panel_reader_is_project_default()
    monkeypatch.setattr(rep, "load_daily", lambda *a, **k: pd.DataFrame())
    assert not rep._panel_reader_is_project_default()


def test_formation_options_that_need_the_wide_window_keep_the_pandas_path(
        staged, monkeypatch):
    """``demote_frozen`` and a share-class map need columns the scan does not read."""
    panel, dates = staged
    calls = []
    real = rep._formation_scan

    def spy(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(rep, "_formation_scan", spy)
    monkeypatch.setattr(rep, "_share_class_permnos", lambda path: None)
    monkeypatch.setattr(rep, "cohort_dir", lambda universe: Path("/nonexistent"))
    monkeypatch.setattr(rep, "_release_memory", lambda: None)
    job = rep.Job(dates[0].year, dates[0].month, (dates[-1].year, dates[-1].month),
                  (0, 1), "vol_common", True, demote_frozen="all")
    with pytest.raises(Exception):
        rep.build_cohort(job)
    assert calls == []


def test_shard_size_takes_an_explicit_shard_count():
    assert rep._shard_size(474, 8, 16) == 30
    assert rep._shard_size(474, 8, 4) == 119
    assert rep._shard_size(474, 8, 1) == 474
    # the automatic size is unchanged
    assert rep._shard_size(474, 4) == 12
    assert rep._shard_size(474, 64) == 2


def test_release_memory_is_idempotent():
    rep._release_memory()
    rep._release_memory()


def test_statsmodels_is_not_imported_by_the_package():
    """A cohort shard never calls ``summary_stats``; it must not pay the import."""
    code = ("import sys; sys.path.insert(0, 'src'); import project.evaluation; "
            "print('statsmodels' in sys.modules)")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT,
                         capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"


def test_lazy_statsmodels_keeps_the_newey_west_standard_error():
    """The HAC standard error is still the one statsmodels computes."""
    import statsmodels.api as sm

    from project.evaluation import summary_stats

    x = pd.Series(np.random.default_rng(3).normal(0.01, 0.02, 60))
    res = sm.OLS(x.to_numpy(), np.ones(len(x))).fit(
        cov_type="HAC", cov_kwds={"maxlags": 6, "use_correction": False})
    assert summary_stats(x)["nw_se"] == pytest.approx(float(res.bse[0]), rel=0, abs=1e-15)
