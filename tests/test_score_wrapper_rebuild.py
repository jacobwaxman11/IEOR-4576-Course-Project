"""The rebuild tier is bounded and visible (#169).

A full rebuild used to hard-code 12 workers and the system temp directory without
saying so, exhausting a node shared by two jobs.  These tests monkeypatch
``formation_changed`` and ``run_driver``, so no cohort is ever rebuilt and no
driver process runs: they pin the arguments the wrapper builds, the single line
printed before a rebuild, the free-space refusal, and that the scratch tree is
removed afterwards.
"""

from __future__ import annotations

import json
import sys
from collections import namedtuple
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from project import score_wrapper

DISK_USAGE = namedtuple("disk_usage", "total used free")


def _arg(args: list[str], name: str) -> str:
    return args[args.index(name) + 1]


class FakeDriver:
    """Stands in for ``run_driver``: records its arguments and writes a fake report."""

    def __init__(self, ok: bool = True, msg: str = "ok"):
        self.ok = ok
        self.msg = msg
        self.calls: list[tuple[list[str], str]] = []

    def __call__(self, args: list[str], label: str) -> tuple[bool, str]:
        self.calls.append((list(args), label))
        cache = Path(_arg(args, "--cache-root")) / "cohorts"
        cache.mkdir(parents=True, exist_ok=True)
        (cache / "1963-07.parquet").write_bytes(b"fake cohort cache")
        out = Path(_arg(args, "--out-root")) / "tables"
        out.mkdir(parents=True, exist_ok=True)
        (out / "replication_check.md").write_text("# fake check\n", encoding="utf-8")
        return self.ok, self.msg


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """A fake checkout: a driver exists, the rebuild is faked, results go to tmp."""
    root = tmp_path / "workspace"
    (root / "scripts").mkdir(parents=True)
    (root / "scripts" / "03_replicate.py").write_text("# fake driver\n", encoding="utf-8")
    monkeypatch.setattr(score_wrapper, "ROOT", root)
    # A different checkout root proves the default scratch root comes from
    # project.paths, not from the process cwd (``score_wrapper.ROOT``).
    monkeypatch.setattr(score_wrapper, "CHECKOUT_ROOT", tmp_path / "checkout")
    monkeypatch.setattr(score_wrapper, "OUT", tmp_path / "score.json")
    monkeypatch.setattr(score_wrapper, "formation_changed", lambda: True)
    monkeypatch.setattr(score_wrapper, "parse_and_score",
                        lambda check: {"valid": True, "score": 1.0, "raw_score": 1.0,
                                       "fail_class": "ok", "error": None})
    return tmp_path


def _payload(tmp_path: Path) -> dict:
    return json.loads((tmp_path / "score.json").read_text(encoding="utf-8"))


def test_default_scratch_root_is_ignored_in_the_checkout():
    assert score_wrapper.default_scratch_root() == \
        score_wrapper.CHECKOUT_ROOT / "eval" / "score_wrapper"
    rules = {line.strip() for line in
             (REPO / ".gitignore").read_text(encoding="utf-8").splitlines()}
    assert "eval/" in rules  # the default scratch root is never committed


def test_defaults_are_four_workers_and_the_checkout_scratch(workspace, monkeypatch):
    driver = FakeDriver()
    monkeypatch.setattr(score_wrapper, "run_driver", driver)
    assert score_wrapper.main([]) == 0
    (args, label), = driver.calls
    assert label == "full_rebuild"
    assert _arg(args, "--workers") == "4"
    scratch_root = (workspace / "checkout" / "eval" / "score_wrapper").resolve()
    assert Path(_arg(args, "--cache-root")).parent.parent == scratch_root
    assert Path(_arg(args, "--out-root")).parent.parent == scratch_root
    assert _payload(workspace)["mode"] == "rebuild"


def test_workers_and_scratch_root_reach_the_driver(workspace, monkeypatch):
    driver = FakeDriver()
    monkeypatch.setattr(score_wrapper, "run_driver", driver)
    scratch = workspace / "my-scratch"
    assert score_wrapper.main(["--workers", "2", "--scratch-root", str(scratch)]) == 0
    (args, _label), = driver.calls
    assert _arg(args, "--workers") == "2"
    # The run gets its own tree under the requested root, so concurrent runs do
    # not share a cache; the root itself is left in place.
    cache = Path(_arg(args, "--cache-root"))
    assert cache.name == "cache" and cache.parent.parent == scratch.resolve()
    assert Path(_arg(args, "--out-root")).parent.parent == scratch.resolve()


@pytest.mark.parametrize("ok", [True, False])
def test_scratch_tree_is_removed_after_success_and_failure(workspace, monkeypatch, ok):
    driver = FakeDriver(ok=ok, msg="driver boom")
    monkeypatch.setattr(score_wrapper, "run_driver", driver)
    scratch = workspace / "scratch"
    assert score_wrapper.main(["--scratch-root", str(scratch)]) == (0 if ok else 1)
    (args, _label), = driver.calls
    tree = Path(_arg(args, "--cache-root")).parent
    assert not tree.exists()  # the per-run cache and out trees are gone
    assert tree.parent == scratch.resolve()  # the requested root itself stays
    payload = _payload(workspace)
    if ok:
        assert payload["valid"] is True and payload["mode"] == "rebuild"
    else:
        assert payload["fail_class"] == "rebuild_failed"


def test_insufficient_space_refuses_and_never_runs_the_driver(workspace, monkeypatch):
    driver = FakeDriver()
    monkeypatch.setattr(score_wrapper, "run_driver", driver)
    monkeypatch.setattr(score_wrapper.shutil, "disk_usage",
                        lambda path: DISK_USAGE(0, 0, score_wrapper.REBUILD_MIN_FREE_BYTES - 1))
    scratch = workspace / "scratch"
    assert score_wrapper.main(["--scratch-root", str(scratch)]) == 1
    assert driver.calls == []
    payload = _payload(workspace)
    assert payload["fail_class"] == "insufficient_space"
    assert str(score_wrapper.REBUILD_MIN_FREE_BYTES) in payload["error"]
    assert not scratch.exists()  # refused before anything was written


def test_one_line_names_the_reason_workers_and_scratch(workspace, monkeypatch, capsys):
    driver = FakeDriver()
    monkeypatch.setattr(score_wrapper, "run_driver", driver)
    assert score_wrapper.main(["--workers", "3"]) == 0
    printed = [line for line in capsys.readouterr().out.splitlines() if "rebuild" in line]
    assert len(printed) == 1, printed
    line = printed[0]
    (args, _label), = driver.calls
    assert score_wrapper.REBUILD_REASON in line
    assert "--workers 3" in line
    assert str(Path(_arg(args, "--cache-root")).parent) in line
