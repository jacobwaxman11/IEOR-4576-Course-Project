"""The artifact-manifest utility (project.extension.manifest)."""

from __future__ import annotations

import sys

import numpy as np
import pandas as pd
import pytest

from project.extension import manifest


def test_canonical_form_ignores_key_order_and_scalar_types():
    left = {"b": [1, 2.0, np.int64(3)], "a": {"y": np.float64(0.5), "x": (True, None)}}
    right = {"a": {"x": [np.bool_(True), None], "y": 0.5}, "b": (1, 2, 3)}
    assert manifest.canonical(left) == manifest.canonical(right)
    assert manifest.digest(left) == manifest.digest(right)


def test_canonical_form_spells_timestamps_and_non_finite_numbers_once():
    assert manifest.canonical(pd.Timestamp("2003-01-31")) == '"2003-01-31T00:00:00"'
    assert manifest.canonical([float("nan"), float("inf")]) == '["NaN","Infinity"]'


def test_canonical_form_refuses_an_object_it_cannot_spell():
    with pytest.raises(TypeError):
        manifest.canonical({"callable": print})


def test_a_changed_parameter_changes_its_part_and_the_digest():
    old = manifest.build("runner-selection", spec={"factory": "m:f", "params": {"candidates": 200}})
    new = manifest.build("runner-selection", spec={"factory": "m:f", "params": {"candidates": 100}})
    assert old["digest"] != new["digest"]
    assert manifest.differences(old, new) == ["spec"]
    same = manifest.build("runner-selection", spec={"params": {"candidates": 200}, "factory": "m:f"})
    assert manifest.differences(old, same) == []
    assert old["digest"] == same["digest"]


def test_differences_name_schema_kind_and_missing_parts():
    wanted = manifest.build("costs", config={"fee": 25}, code={"m": "x"})
    assert manifest.differences(None, wanted) == ["absent"]
    assert manifest.differences({**wanted, "schema": 0}, wanted) == ["schema"]
    assert manifest.differences({**wanted, "kind": "gate"}, wanted) == ["kind"]
    fewer = manifest.build("costs", config={"fee": 25})
    assert manifest.differences(fewer, wanted) == ["code"]


def test_write_read_and_is_current(tmp_path, monkeypatch):
    monkeypatch.delenv(manifest.FORCE_ENV, raising=False)
    path = tmp_path / "out" / "manifest.json"
    wanted = manifest.build("gate", config={"lags": 6})
    assert not manifest.is_current(path, wanted)
    manifest.write(path, wanted)
    assert manifest.read(path) == wanted
    assert manifest.is_current(path, wanted)
    assert not list(path.parent.glob("*.tmp"))
    assert not manifest.is_current(path, manifest.build("gate", config={"lags": 5}))


def test_force_rebuild_makes_every_check_fail(tmp_path, monkeypatch):
    path = tmp_path / "manifest.json"
    wanted = manifest.build("gate", config={"lags": 6})
    manifest.write(path, wanted)
    monkeypatch.setenv(manifest.FORCE_ENV, "1")
    assert manifest.force_rebuild()
    assert not manifest.is_current(path, wanted)


def test_an_unreadable_manifest_counts_as_absent(tmp_path):
    path = tmp_path / "manifest.json"
    path.write_text("{not json")
    assert manifest.read(path) is None
    assert manifest.differences(manifest.read(path), manifest.build("x")) == ["absent"]


def test_file_identity_follows_the_content(tmp_path):
    path = tmp_path / "input.csv"
    path.write_text("a,b\n1,2\n")
    first = manifest.file_identity(path)
    assert first["mode"] == "full" and first["size"] == 8
    path.write_text("a,b\n1,3\n")  # same size, different content
    second = manifest.file_identity(path)
    assert second["size"] == first["size"] and second["sha256"] != first["sha256"]


def test_a_large_file_is_identified_by_its_size_and_both_ends(tmp_path, monkeypatch):
    monkeypatch.setattr(manifest, "CONTENT_HASH_LIMIT", 64)
    monkeypatch.setattr(manifest, "EDGE_BYTES", 16)
    manifest._content_digest.cache_clear()
    path = tmp_path / "panel.parquet"
    body = bytearray(b"x" * 200)
    path.write_bytes(bytes(body))
    base = manifest.file_identity(path)
    assert base["mode"] == "edges"
    body[-1:] = b"y"  # the footer changes
    path.write_bytes(bytes(body))
    assert manifest.file_identity(path)["sha256"] != base["sha256"]
    manifest._content_digest.cache_clear()


def test_files_identity_records_missing_inputs_and_sorts_paths(tmp_path):
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "b.txt").write_text("b")
    (tmp_path / "d" / "a.txt").write_text("a")
    rows = manifest.files_identity([tmp_path / "d", tmp_path / "gone.txt"])
    assert [row["path"].rsplit("/", 1)[-1] for row in rows] == ["a.txt", "b.txt", "gone.txt"]
    assert rows[-1]["missing"] is True


def test_code_identity_changes_with_the_module_source(tmp_path, monkeypatch):
    module = tmp_path / "manifest_probe_module.py"
    module.write_text("VALUE = 1\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    first = manifest.code_identity(["manifest_probe_module"])
    module.write_text("VALUE = 2\n")
    assert manifest.code_identity(["manifest_probe_module"]) != first
    with pytest.raises(ModuleNotFoundError):
        manifest.code_identity(["no_such_module_for_the_manifest_test"])
    sys.modules.pop("manifest_probe_module", None)


def test_paths_inside_the_checkout_are_recorded_relative_to_it():
    inside = manifest.ROOT / "configs" / "config.yaml"
    assert manifest.canonical(inside) == '"configs/config.yaml"'
