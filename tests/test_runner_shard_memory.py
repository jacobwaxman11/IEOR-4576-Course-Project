"""The runner's shard work: a lean formation read, and shards as contiguous chunks.

A shard child pays a fixed import cost and then reads the daily panel once per cohort.
:func:`project.extension.runner._read_panel` makes that read the leanest form of
``load_daily``'s rows -- one arrow table, the date cast inside arrow, no object array, no
slice, no sort copy -- and ``_write_shards`` hands each child a contiguous run of months.

These tests pin the things that could silently change a result: the lean read must be the
daily read it replaces, row for row and dtype for dtype, and a cohort must use the issuer
map it is given.  They also pin the dealing (every cohort once, in order, in small chunks)
and the cointegration selection's p-values, which must be ``coint``'s own.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from test_ext_runner import (
    COHORT,
    END,
    ISSUERS,
    paper_selection,
    synthetic,  # noqa: F401 - a fixture, not a name this module reads
    synthetic_panel,
)

from project.extension import runner, selection


def _columns() -> list[str]:
    """The formation columns the runner reads, plus the date it slices on."""
    cfg = runner.settings()
    return [*runner.formation_columns(cfg["universe"], cfg["max_stale_share"]), "date"]


def _months(count: int) -> list[tuple[int, int]]:
    """``count`` consecutive months from 1990-01."""
    return [(1990 + (at // 12), at % 12 + 1) for at in range(count)]


def test_shards_are_consecutive_chunks_of_every_cohort(tmp_path: Path):
    """The shards partition the cohort list, in order, into chunks of at most 60 months."""
    cohorts = _months(10)
    specs = list(selection.method_specs(["distance"]).values())
    written = runner._write_shards(tmp_path, cohorts, specs, tmp_path / "cache", "name",
                                   (1990, 12), (0, 1), workers=2)
    seen = [month for _path, batch in written for month in batch]
    assert seen == cohorts
    for _path, batch in written:
        assert 1 <= len(batch) <= runner.SHARD_COHORTS
        first = cohorts.index(batch[0])
        assert batch == cohorts[first:first + len(batch)], "a shard is not consecutive"


def test_every_shard_file_names_its_own_cohorts(tmp_path: Path):
    """A shard file carries the chunk, the cache and the specs the child rebuilds from."""
    cohorts = _months(6)
    specs = list(selection.method_specs(["distance"]).values())
    written = runner._write_shards(tmp_path, cohorts, specs, tmp_path / "cache", "name",
                                   (1990, 12), (0, 1), workers=2)
    for path, batch in written:
        payload = json.loads(path.read_text())
        assert payload["cohorts"] == [[year, month] for year, month in batch]
        assert payload["cache_name"] == "name"
        assert payload["waits"] == [0, 1]
        assert payload["selections"] == [spec.to_dict() for spec in specs]
        assert payload["simulate"] is None


@pytest.mark.parametrize(("cohorts", "workers", "waves"), [(753, 8, 3), (284, 4, 3), (12, 4, 3)])
def test_shards_are_small_enough_for_three_waves(cohorts: int, workers: int, waves: int):
    """Aim at ``waves`` rounds of children: enough shards to balance, few enough to start."""
    size = max(1, min(runner.SHARD_COHORTS, -(-cohorts // (workers * waves))))
    shards = -(-cohorts // size)
    assert shards >= workers, "a shard per worker would serialise the waves"
    assert size <= runner.SHARD_COHORTS
    assert shards <= workers * (waves + 1) or cohorts < workers * waves


def test_a_cohort_uses_the_issuers_it_is_given(synthetic, monkeypatch):  # noqa: F811
    """A shard's one issuer map reaches the cohort; the callable still reads its own."""
    calls = []

    def counting():
        calls.append(1)
        return ISSUERS

    monkeypatch.setattr(runner, "issuer_map", counting)
    plain = runner.run_cohort(*COHORT, {"distance": paper_selection}, end=END)["distance"]
    assert len(calls) == 1
    given = runner.run_cohort(*COHORT, {"distance": paper_selection}, end=END,
                              issuers=ISSUERS)["distance"]
    assert len(calls) == 1, "the cohort read the issuer map again"
    pd.testing.assert_frame_equal(given.pairs, plain.pairs)
    for wait in sorted(plain.trades):
        pd.testing.assert_frame_equal(given.trades[wait], plain.trades[wait])
    pd.testing.assert_frame_equal(given.monthly, plain.monthly)


def _paper_factory():
    """The shard-file factory form of the test's selection."""
    return paper_selection


def test_a_shard_reads_the_issuer_map_once(
        synthetic,  # noqa: F811 - fixture
        monkeypatch, tmp_path: Path):
    """Two cohorts in one shard share one read of the issuer map."""
    calls = []

    def counting():
        calls.append(1)
        return ISSUERS

    monkeypatch.setattr(runner, "issuer_map", counting)
    payload = {
        "cache_root": str(tmp_path / "cache"),
        "cache_name": "probe",
        "end": [2021, 6],
        "waits": [0, 1],
        "selections": [{"name": "distance",
                        "factory": "test_runner_shard_memory:_paper_factory", "params": {}}],
        "simulate": None,
        "cohorts": [[2021, 1], [2021, 2]],
    }
    path = tmp_path / "shard-00.json"
    path.write_text(json.dumps(payload))
    assert runner._run_shard(path) == 0
    assert len(calls) == 1, f"issuer map read {len(calls)} times for one shard"
    for month in ("2021-01", "2021-02"):
        assert (tmp_path / "cache" / "probe" / "distance" / month / "summary.json").exists()


def _random_walk_prices(days: int, stocks: int = 40, seed: int = 11) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    common = rng.normal(0.0, 0.004, size=(days, 1))
    steps = rng.normal(0.0, 0.01, size=(days, stocks))
    levels = 100.0 * np.exp(np.cumsum(steps + common, axis=0))
    return pd.DataFrame(levels, columns=[10000 + i for i in range(stocks)])


def _all_pairs(prices: pd.DataFrame, count: int) -> pd.DataFrame:
    columns = list(prices.columns)
    return pd.DataFrame({
        "rank": np.arange(1, count + 1, dtype=np.int64),
        "permno_1": columns[0:2 * count:2],
        "permno_2": columns[1:2 * count:2],
        "distance": np.full(count, 0.01),
        "sigma": np.full(count, 0.01),
    })


@pytest.mark.parametrize("days", [238, 252])
def test_cointegration_pvalues_are_coints_own(days):
    """The shared test must match ``coint`` on both formation-window lengths."""
    from statsmodels.tsa.stattools import coint

    prices = _random_walk_prices(days)
    pairs = _all_pairs(prices, 20)
    got = selection.engle_granger_pvalues(prices, pairs)
    want = np.array([
        coint(prices[left].to_numpy(), prices[right].to_numpy(),
              trend="c", autolag="aic")[1]
        for left, right in zip(pairs["permno_1"], pairs["permno_2"])
    ])
    np.testing.assert_allclose(got, want, atol=1e-8)
    assert np.array_equal(got < 0.05, want < 0.05)


def test_the_panel_read_is_the_daily_read(tmp_path, monkeypatch):
    """The lean block read must be ``load_daily`` row for row, dtype for dtype."""
    from project import data

    frame = synthetic_panel().assign(ns=True, tr=True)
    frame = frame.sort_values(["date", "permno"], kind="stable").reset_index(drop=True)
    for year, part in frame.groupby(frame["date"].dt.year):
        data._write_processed(part, tmp_path / f"{year}.parquet")
    monkeypatch.setattr(data, "PROCESSED_DIR", tmp_path)
    columns = _columns()
    start, end = pd.Timestamp("2020-03-01"), pd.Timestamp("2020-09-30")
    got = runner._read_panel(start, end, columns)
    expected = data.load_daily(start, end, columns)
    pd.testing.assert_frame_equal(got, expected)
    assert got["date"].dtype == expected["date"].dtype


def test_the_panel_read_falls_back_on_a_same_day_permno_inversion(tmp_path, monkeypatch):
    """Date order alone is not ``load_daily``'s ``(date, permno)`` sorted contract."""
    from project import data

    day = pd.Timestamp("2001-01-02")
    frame = pd.DataFrame({
        "permno": [2, 1],
        "date": [day, day],
        "ret": [0.02, 0.01],
        "terminal": [False, False],
        "siccd": [1000, 1000],
        "exch": [1, 1],
        "cap": [100.0, 100.0],
        "tr": [True, True],
        "prc_ok": [True, True],
        "vol_zero": [False, False],
        "vol_pos": [True, True],
        "common": [True, True],
        "ns": [True, True],
    })
    data._write_processed(frame, tmp_path / "2001.parquet")
    monkeypatch.setattr(data, "PROCESSED_DIR", tmp_path)
    columns = ["permno", "date", "ret"]

    got = runner._read_panel(day, day, columns)
    expected = data.load_daily(day, day, columns)

    assert frame["date"].is_monotonic_increasing
    pd.testing.assert_frame_equal(got, expected)
    assert got["permno"].tolist() == [1, 2]
