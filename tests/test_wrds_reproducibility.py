"""Public acquisition preserves reference provenance and never requires secrets in Git."""

from __future__ import annotations

import json

import yaml

from project import wrds_inputs


def test_local_receipt_does_not_overwrite_reference_manifest(tmp_path, monkeypatch):
    local = tmp_path / "local" / "manifest.json"
    reference = tmp_path / "reference.json"
    reference.write_text('{"reference": true}\n')
    monkeypatch.setattr(wrds_inputs, "MANIFEST", local)
    monkeypatch.setattr(wrds_inputs, "MANIFEST_REFERENCE", reference)

    wrds_inputs.save_manifest({"daily_stocks/1961": {"rows": 10}})

    assert json.loads(local.read_text()) == {"daily_stocks/1961": {"rows": 10}}
    assert reference.read_text() == '{"reference": true}\n'


def test_public_only_download_never_connects_to_wrds(tmp_path, monkeypatch):
    root = tmp_path / "checkout"
    (root / "configs").mkdir(parents=True)
    (root / "configs" / "config.yaml").write_text(yaml.safe_dump({
        "sample": {"acquisition_start": "1961-01-01"}
    }))
    raw = root / "data" / "raw" / "wrds_api"
    reference = root / "data" / "metadata" / "wrds_api_manifest.json"
    reference.parent.mkdir(parents=True)
    reference.write_text('{"reference": true}\n')
    monkeypatch.setattr(wrds_inputs, "ROOT", root)
    monkeypatch.setattr(wrds_inputs, "WRDS_API_DIR", raw)
    monkeypatch.setattr(wrds_inputs, "MANIFEST", raw / "manifest.json")
    monkeypatch.setattr(wrds_inputs, "MANIFEST_REFERENCE", reference)

    def public_only(manifest, force):
        manifest["public/example"] = {"sha256": "abc", "rows": 1}

    def forbidden(*args, **kwargs):
        raise AssertionError("public-only acquisition must not construct a WRDS connection")

    monkeypatch.setattr(wrds_inputs, "download_public", public_only)
    monkeypatch.setattr(wrds_inputs, "Downloader", forbidden)

    assert wrds_inputs.main(["--only", "public"]) == 0
    assert json.loads((raw / "manifest.json").read_text())["public/example"]["rows"] == 1
    assert reference.read_text() == '{"reference": true}\n'
