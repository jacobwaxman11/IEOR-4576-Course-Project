"""``compare --build --only``: build one series' inputs without the master table (#181)."""

from __future__ import annotations

from project.extension import compare


def test_only_needs_build(capsys):
    assert compare.main(["--only", "e1"]) == 2
    assert "--only needs --build" in capsys.readouterr().err


def test_only_rejects_an_unknown_series(monkeypatch, capsys):
    monkeypatch.setattr(compare, "_series_path", lambda entry: compare.ROOT)  # exists
    entries = [{"name": "replication"}, {"name": "e1"}]
    assert compare.build_inputs(entries, 1, only=["e9"]) == 2
    assert "unknown series ['e9']" in capsys.readouterr().err


def test_only_builds_the_named_series_and_skips_the_master(monkeypatch):
    seen: dict = {}

    def fake_build(entries, workers, replication_root=None, *, only=None):
        seen["only"] = only
        return 0

    monkeypatch.setattr(compare, "build_inputs", fake_build)
    monkeypatch.setattr(compare, "assemble",
                        lambda entries: (_ for _ in ()).throw(AssertionError("assembled")))
    assert compare.main(["--build", "--only", "replication, e2", "--workers", "1"]) == 0
    assert seen["only"] == ["replication", "e2"]
