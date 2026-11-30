"""Every job caps its shard workers at the node's 6 cores (8 ran the nodes at 94-97 C)."""

from __future__ import annotations

import pytest

from project import node_limits
from project.extension import costs, frozen


def test_the_cap_is_six():
    assert node_limits.MAX_CORES == 6


@pytest.mark.parametrize("requested, used", [(8, 6), (6, 6), (4, 4), (1, 1), (0, 1), (-3, 1)])
def test_cap_workers(requested, used):
    assert node_limits.cap_workers(requested) == used


def test_cap_workers_notes_a_change(capsys):
    node_limits.cap_workers(8)
    assert "the node cap is 6, using 6" in capsys.readouterr().out
    node_limits.cap_workers(4)
    assert capsys.readouterr().out == ""


def test_costs_caps_its_shard_workers(monkeypatch, tmp_path):
    seen = {}

    def fake_run(root, start, end, label, *, zero_costs=False, workers=1):
        seen["workers"] = workers
        raise SystemExit(0)

    monkeypatch.setattr(costs, "run", fake_run)
    with pytest.raises(SystemExit):
        costs.main(["--cohorts-root", str(tmp_path), "--workers", "8"])
    assert seen == {"workers": 6}


def test_frozen_caps_its_shard_workers(monkeypatch):
    seen = {}

    def fake_build(workers, replication_root):
        seen["workers"] = workers
        raise SystemExit(0)

    monkeypatch.setattr(frozen, "build", fake_build)
    with pytest.raises(SystemExit):
        frozen.main(["--build", "--workers", "8"])
    assert seen == {"workers": 6}
