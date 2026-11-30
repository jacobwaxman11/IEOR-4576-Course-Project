"""Tests for E2's copula method through the shared runner (``runner.run_period``).

The copula rule is a *trading* rule: it keeps the distance method's top pairs and replaces
``simulate_cohort``.  These tests pin the wiring: the selection returns the top distance
pairs, ``run_period`` applies the ``"module:attribute"`` simulate spec (in process and
through a shard file), a plain-callable hook stays in process, the cache stamp refuses a
different rule, and ``selection.main`` runs copula in its own ``run_period`` call.

The synthetic panel is the same shape as ``tests/test_ext_runner.py``: twin stocks over a
formation year and a six-month trading window, with one twin pair diverging so trades open.
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from project import data as project_data
from project.extension import copula, runner, selection

COHORT = (2021, 1)
END = (2021, 6)
FORMATION = pd.bdate_range("2020-01-01", "2020-12-31")
TRADING = pd.bdate_range("2021-01-01", "2021-06-30")
GROUPS = 12
PERMNOS = list(range(10001, 10001 + 2 * GROUPS))
ISSUERS = pd.Series({permno: permno for permno in PERMNOS}, name="permco")


def _settings(**overrides) -> dict:
    base = dict(
        runner.DEFAULT_SETTINGS, exclude_same_issuer=True, waits=(0, 1),
        capitals=("committed", "employed"),
    )
    base.update(overrides)
    return base


def synthetic_panel() -> pd.DataFrame:
    """Twin groups over formation + trading, one pair diverging in February."""
    rng = np.random.default_rng(11)
    dates = pd.bdate_range(FORMATION[0], TRADING[-1])
    returns = {}
    for group in range(GROUPS):
        left, right = PERMNOS[2 * group], PERMNOS[2 * group + 1]
        common = rng.normal(0.0004, 0.008, len(dates))
        returns[left] = common + rng.normal(0.0, 0.004, len(dates))
        returns[right] = common + rng.normal(0.0, 0.004, len(dates))
    start = int(dates.get_loc(pd.Timestamp("2021-02-01")))
    returns[PERMNOS[0]][start:start + 10] += 0.012
    returns[PERMNOS[1]][start:start + 10] -= 0.012
    return pd.DataFrame({
        "date": np.repeat(dates.to_numpy(), len(PERMNOS)),
        "permno": np.tile(np.asarray(PERMNOS), len(dates)),
        "ret": np.stack([returns[p] for p in PERMNOS], axis=1).ravel(),
        "prc_ok": True,
        "vol_zero": False,
        "common": True,
        "vol_pos": True,
        "terminal": False,
        "cap": 100.0,
        "exch": 1,
        "siccd": 4911,
    }).sort_values(["date", "permno"]).reset_index(drop=True)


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


@pytest.fixture
def synthetic(tmp_path, monkeypatch):
    """Point the runner and the copula hook at the synthetic panel and a temp cache."""
    monkeypatch.setattr(runner, "load_daily", fake_load_daily)
    monkeypatch.setattr(runner, "trading_calendar", fake_trading_calendar)
    monkeypatch.setattr(project_data, "trading_calendar", fake_trading_calendar)
    monkeypatch.setattr(runner, "issuer_map", lambda: ISSUERS)
    monkeypatch.setattr(runner, "settings", lambda: _settings())
    monkeypatch.setattr(runner, "cache_dir", lambda name: tmp_path / name)
    monkeypatch.setattr(copula, "load_daily", fake_load_daily)
    monkeypatch.setattr(copula, "trading_calendar", fake_trading_calendar)
    copula._clear_hook_cache()
    yield PANEL
    copula._clear_hook_cache()


def _context(candidates: pd.DataFrame) -> runner.SelectionContext:
    return runner.SelectionContext(
        year=2021, month=1, end=END, label_day=pd.DataFrame(), formation_returns=pd.DataFrame(),
        prices=pd.DataFrame(), candidates=candidates)


def _candidates(count: int) -> pd.DataFrame:
    return pd.DataFrame({
        "rank": np.arange(1, count + 1),
        "permno_1": np.arange(1, count + 1),
        "permno_2": np.arange(1001, 1001 + count),
        "distance": np.linspace(0.01, 1.0, count),
        "sigma": np.full(count, 0.01),
    })


# --------------------------------------------------------------------------------------
# The selection
# --------------------------------------------------------------------------------------
def test_copula_selection_is_the_top_distance_pairs():
    """The copula method trades the top ``candidates`` distance pairs, ranked by distance."""
    out = selection.copula(None, _context(_candidates(250)))
    assert len(out) == 200
    assert out["rank"].tolist() == list(range(1, 201))
    assert out["distance"].is_monotonic_increasing
    assert out["permno_1"].tolist() == list(range(1, 201))
    short = selection.copula(None, _context(_candidates(250)), candidates=5)
    assert len(short) == 5 and short["rank"].tolist() == [1, 2, 3, 4, 5]


def test_copula_spec_rebuilds_the_selection():
    """The spec is a normal selection spec a shard child can import."""
    spec = selection.copula_spec({"candidates": 7})
    assert spec.name == "copula" and spec.params == {"candidates": 7}
    built = spec.build()
    assert len(built(None, _context(_candidates(50)))) == 7
    assert selection.COPULA_SIMULATE == "project.extension.copula:simulate_hook"


# --------------------------------------------------------------------------------------
# run_period wiring
# --------------------------------------------------------------------------------------
def test_run_period_applies_the_simulate_spec_and_stamps_it(synthetic, tmp_path):
    """A string simulate spec gives the same monthly rows as the callable in run_cohort."""
    direct = runner.run_cohort(*COHORT, {"copula": selection.copula}, end=END,
                               simulate=copula.simulate_hook)["copula"]
    rows = runner.run_period("2021-01", "2021-01", {"copula": selection.copula_spec()},
                             end_month=END, cache_name="cop", workers=1,
                             simulate=selection.COPULA_SIMULATE)
    cached = pd.read_parquet(tmp_path / "runner" / "cop" / "copula" / "2021-01" /
                             "monthly.parquet")
    merged = cached.merge(direct.monthly, on=["wait", "portfolio", "capital", "month_end"],
                          suffixes=("_period", "_direct"), how="outer", indicator=True)
    assert (merged["_merge"] == "both").all()
    assert len(cached) == len(direct.monthly)
    assert np.nanmax(np.abs(merged["monthly_return_period"]
                            - merged["monthly_return_direct"])) == 0.0
    assert rows["method"].unique().tolist() == ["copula"]
    meta = json.loads((tmp_path / "runner" / "cop" / "cache_meta.json").read_text())
    assert meta["simulate"] == {"copula": selection.COPULA_SIMULATE}


def test_a_cache_refuses_a_different_simulate_spec(synthetic, tmp_path):
    """A copula cache is not resumed as a 2-sigma cache, and the reverse is refused too."""
    runner.run_period("2021-01", "2021-01", {"copula": selection.copula_spec()},
                      end_month=END, cache_name="cop", workers=1,
                      simulate=selection.COPULA_SIMULATE)
    with pytest.raises(SystemExit, match="stamped with simulate"):
        runner.run_period("2021-01", "2021-01", {"copula": selection.copula_spec()},
                          end_month=END, cache_name="cop", workers=1, simulate=None)

    distance = runner.SelectionSpec("distance", "project.extension.selection:distance_factory")
    runner.run_period("2021-01", "2021-01", {"distance": distance}, end_month=END,
                      cache_name="paper", workers=1)
    with pytest.raises(SystemExit, match="stamped with simulate"):
        runner.run_period("2021-01", "2021-01", {"distance": distance}, end_month=END,
                          cache_name="paper", workers=1, simulate=selection.COPULA_SIMULATE)


def test_a_pre_change_stamp_counts_as_the_paper_rule(synthetic, tmp_path):
    """A cache whose stamp predates the simulate field resumes under the default rule."""
    distance = runner.SelectionSpec("distance", "project.extension.selection:distance_factory")
    first = runner.run_period("2021-01", "2021-01", {"distance": distance}, end_month=END,
                              cache_name="paper", workers=1)
    meta_path = tmp_path / "runner" / "paper" / "cache_meta.json"
    meta = json.loads(meta_path.read_text())
    meta.pop("simulate")
    meta_path.write_text(json.dumps(meta) + "\n")
    summary = tmp_path / "runner" / "paper" / "distance" / "2021-01" / "summary.json"
    before = summary.stat().st_mtime_ns
    second = runner.run_period("2021-01", "2021-01", {"distance": distance}, end_month=END,
                               cache_name="paper", workers=1)
    assert summary.stat().st_mtime_ns == before, "the cohort must be resumed, not rebuilt"
    pd.testing.assert_frame_equal(first, second)
    assert json.loads(meta_path.read_text())["simulate"] == {
        "distance": runner.DEFAULT_SIMULATE}


def test_a_plain_callable_hook_stays_in_process(synthetic, monkeypatch):
    """A plain callable cannot reach a shard child, so run_period builds in this process."""
    calls = []

    def custom(pairs, rets, terminal, *, wait, start_levels, trigger_mult):
        calls.append(wait)
        from project.models import simulate_cohort
        return simulate_cohort(pairs, rets, terminal, wait=wait, start_levels=start_levels,
                               trigger_mult=trigger_mult)

    def no_shards(*args, **kwargs):  # pragma: no cover - must not be called
        raise AssertionError("a plain-callable simulate must not launch shard workers")

    monkeypatch.setattr(runner, "_run_shards", no_shards)
    distance = runner.SelectionSpec("distance", "project.extension.selection:distance_factory")
    rows = runner.run_period("2021-01", "2021-01", {"distance": distance},
                             end_month=END, cache_name="plain", workers=4, simulate=custom)
    assert calls == [0, 1]
    assert not rows.empty


def test_the_shard_file_carries_the_simulate_spec(synthetic, tmp_path):
    """The child reads the spec from the shard file and imports the hook itself."""
    shard_dir = tmp_path / "shards"
    shard_dir.mkdir()
    spec = runner.SelectionSpec("head", f"{__name__}:_head_selection", {"count": 5})
    written = runner._write_shards(shard_dir, [COHORT], [spec], tmp_path / "cache",
                                   "shard", END, (0, 1), 1, selection.COPULA_SIMULATE)
    path, batch = written[0]
    assert batch == [COHORT]
    payload = json.loads(path.read_text())
    assert payload["simulate"] == selection.COPULA_SIMULATE
    assert runner._run_shard(path) == 0
    root = tmp_path / "cache" / "shard" / "head" / "2021-01"
    assert (root / "summary.json").exists()
    assert (root / "monthly.parquet").exists()
    status = json.loads((shard_dir / "status-2021-01.json").read_text())
    assert status["ok"] is True


def _head_selection(*, count: int = 1):
    """A trivial spec factory used by the shard test."""
    return lambda prices, context: context.candidates.head(count)


# --------------------------------------------------------------------------------------
# main: copula runs in its own run_period call
# --------------------------------------------------------------------------------------
def _rows(method: str) -> pd.DataFrame:
    months = pd.date_range("2020-01-31", periods=4, freq="ME")
    return pd.DataFrame([
        {"method": method, "cohort": f"2020-0{offset + 1}", "wait": 1,
         "portfolio": "top5", "capital": "committed", "month_end": month,
         "monthly_return": 0.01 + 0.001 * offset}
        for offset, month in enumerate(months)
    ])


def _made(path):
    path.mkdir(parents=True, exist_ok=True)
    return path


def test_main_runs_copula_in_its_own_period_call(tmp_path, monkeypatch):
    """The four rankings share one call; copula gets a second call with its own hook."""
    cfg = {
        "methods": ["distance", "copula"], "candidates": 200,
        "cointegration_pvalue": 0.05, "copula": {
            "families": ["gaussian", "student_t"], "marginals": "empirical",
            "open_threshold": 0.5, "close_threshold": 0.0},
    }
    section = {"splits": {"train": ["2020-01", "2020-12"]}, "newey_west_lags": 0}
    monkeypatch.setattr(selection, "ext_config",
                        lambda name=None: cfg if name == "e2" else section)
    monkeypatch.setattr(selection, "results_dir",
                        lambda name, kind: _made(tmp_path / kind))
    calls = []

    def fake_run_period(start, end, specs, *, end_month, cache_name, workers=None,
                        simulate=None):
        calls.append((list(specs), simulate))
        return _rows(next(iter(specs)))

    monkeypatch.setattr(selection.runner, "run_period", fake_run_period)
    monkeypatch.setattr(selection.runner, "load_summaries",
                        lambda *args, **kwargs: pd.DataFrame())
    monkeypatch.setattr(selection, "plot_cumulative", lambda *args, **kwargs: None)

    assert selection.main([]) == 0
    assert [(names, simulate) for names, simulate in calls] == [
        (["distance"], None), (["copula"], selection.COPULA_SIMULATE)]
    monthly = pd.read_parquet(tmp_path / "tables" / "monthly_returns.parquet")
    assert set(monthly["method"]) == {"distance", "copula"}
    configs = pd.read_csv(tmp_path / "tables" / "configs_tried.csv")
    assert "copula" in set(configs["method"])
    assert set(configs.loc[configs["method"] == "copula", "chosen_on"]) == {"config"}
