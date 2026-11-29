"""Costs in subprocess shards: byte-identical outputs, and a failing child fails the run (#177).

The shard children are separate interpreters, so they cannot see this process's
monkeypatches.  The synthetic cohorts below therefore take the cache's own no-trade path
(:func:`project.extension.costs._fill_cached_costs`): a cohort with no wait-1 trade costs
nothing and returns its cached gross, which needs neither the CRSP panel nor the trading
calendar.  The builders are the existing costs tests' own, imported rather than copied.
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import pytest
from test_ext_costs import _master_panels, _synthetic_cohort

from project.extension import costs

MONTHS = ("1990-01", "1990-02", "1990-03")


def _free_cohorts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Three cached cohorts with no wait-1 trade, and a scratch results tree."""
    dates, rets, _returns, _quotes = _master_panels()
    root = tmp_path / "cohorts"
    for month in MONTHS:
        directory = root / month
        _synthetic_cohort(directory, month, dates, rets)
        costs._empty_trades().to_parquet(directory / "w1_trades.parquet")
        costs._empty_trades().to_parquet(directory / "w0_trades.parquet")

    def scratch_results(experiment, kind):
        path = tmp_path / "results" / kind
        path.mkdir(parents=True, exist_ok=True)
        return path

    monkeypatch.setattr(costs, "results_dir", scratch_results)
    return root


def _hashes(root: Path) -> dict[str, str]:
    """sha256 of every file under ``root``, keyed by its relative path."""
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_shard_dealing_covers_every_cohort_once():
    cohorts = [f"1990-{month:02d}" for month in range(1, 13)]
    batches = costs._shard_cohorts(cohorts, 3)
    assert sorted(cohort for batch in batches for cohort in batch) == cohorts
    assert max(len(batch) for batch in batches) <= costs.SHARD_COHORTS


def test_sharded_run_writes_the_serial_outputs_byte_for_byte(tmp_path, monkeypatch):
    """``workers=3`` writes exactly the files, byte for byte, that ``workers=1`` writes."""
    root = _free_cohorts(tmp_path, monkeypatch)
    results = tmp_path / "results"

    costs.run(root, "1990-01", "1990-03", "shards", workers=1)
    serial = _hashes(results)
    shutil.copytree(results, tmp_path / "serial")
    assert serial, "the serial run must write files"

    costs.run(root, "1990-01", "1990-03", "shards", workers=3)
    parallel = _hashes(results)

    assert parallel.keys() == serial.keys()
    assert parallel == serial
    # The temporary shard directory is deleted after a successful merge.
    assert not list(results.glob(".*-shards-*"))


def test_a_failing_child_fails_the_run_with_its_log(tmp_path, monkeypatch):
    """A cohort the child cannot read fails the parent, naming the cohort and the log."""
    root = _free_cohorts(tmp_path, monkeypatch)
    (root / "1990-02" / "pairs.parquet").write_bytes(b"not parquet")

    with pytest.raises(RuntimeError) as excinfo:
        costs.run(root, "1990-01", "1990-03", "broken", workers=3)

    message = str(excinfo.value)
    assert "1990-02" in message
    assert "exited" in message
    logs = list((tmp_path / "results").glob(".*-shards-*/shard-*.log"))
    assert logs, "the failed shard's log must be kept"
    assert any("1990-02" in log.read_text() for log in logs)
