"""The extension scaffold: one config block, one module and one output folder per experiment."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from project import extension

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("extend_entry", ROOT / "scripts" / "04_extend.py")
extend = importlib.util.module_from_spec(_spec)
sys.modules["extend_entry"] = extend
_spec.loader.exec_module(extend)


def test_every_experiment_has_a_config_block():
    section = extension.ext_config()
    for name, block in extension.CONFIG_BLOCKS.items():
        assert block in section, f"configs/config.yaml lacks extension.{block} for {name}"
    assert set(extension.CONFIG_BLOCKS) == set(extension.EXPERIMENTS)


def test_the_shared_splits_tile_the_sample_without_overlap():
    splits = extension.ext_config()["splits"]
    assert splits["train"][1] < splits["validate"][0] <= splits["validate"][1] < splits["test"][0]
    assert splits["test"][1] == extension.load_config()["sample"]["extension_end"][:7]


def test_results_and_cache_paths_are_per_experiment_and_inside_the_checkout(monkeypatch, tmp_path):
    monkeypatch.setattr(extension, "ROOT", tmp_path)
    assert extension.results_dir("e1", "tables") == tmp_path / "results/extension/e1/tables"
    assert extension.cache_dir("costs") == tmp_path / "data/processed/extension/costs"
    with pytest.raises(KeyError):
        extension.results_dir("nope", "tables")
    with pytest.raises(ValueError):
        extension.results_dir("e1", "plots")


def test_the_entry_point_lists_and_rejects(capsys):
    assert extend.main(["--list"]) == 0
    assert "project.extension.frozen" in capsys.readouterr().out
    assert extend.main(["nope"]) == 2
