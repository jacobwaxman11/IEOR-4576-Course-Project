"""Public acquisition preserves reference provenance and never requires secrets in Git."""

from __future__ import annotations

import json
from datetime import date

import pyarrow as pa
import pyarrow.parquet as pq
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


def _checkout(tmp_path, monkeypatch):
    """A checkout root with the WRDS directory and the reference manifest path patched in."""
    root = tmp_path / "checkout"
    raw = root / "data" / "raw" / "wrds_api"
    raw.mkdir(parents=True)
    reference = root / "data" / "metadata" / "wrds_api_manifest.json"
    reference.parent.mkdir(parents=True)
    monkeypatch.setattr(wrds_inputs, "ROOT", root)
    monkeypatch.setattr(wrds_inputs, "WRDS_API_DIR", raw)
    monkeypatch.setattr(wrds_inputs, "MANIFEST", raw / "manifest.json")
    monkeypatch.setattr(wrds_inputs, "MANIFEST_REFERENCE", reference)
    return root, raw, reference


def _daily_table() -> pa.Table:
    return pa.table({
        "permno": pa.array([10001, 10001, 10002, 10003], pa.int64()),
        "dlycaldt": pa.array([date(2000, 1, 3), date(2000, 1, 4), date(2000, 1, 3),
                              date(2000, 1, 4)], pa.date32()),
        "ticker": pa.array(["AAA", "AAA", None, "CCC"], pa.string()),
        "dlyret": pa.array([0.01, None, -0.02, 0.0], pa.float64()),
    })


def _download(raw, table: pa.Table, **write) -> dict:
    """Write ``table`` as a daily year and return the manifest a download would record."""
    path = raw / "daily_stocks" / "2000.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, path, **write)
    manifest: dict = {}
    wrds_inputs.record(manifest, "daily_stocks/2000", path, pq.read_table(path), "dlycaldt",
                       "SELECT DISTINCT permno FROM t")
    return manifest


def test_content_fingerprint_ignores_row_order_and_file_encoding(tmp_path):
    """The same rows in another order, written another way, are the same data."""
    table = _daily_table()
    reordered = table.take(pa.array([3, 1, 0, 2]))
    path_a, path_b = tmp_path / "a.parquet", tmp_path / "b.parquet"
    pq.write_table(table, path_a, compression="zstd")
    pq.write_table(reordered, path_b, compression="snappy", row_group_size=1)

    assert wrds_inputs.sha256(path_a) != wrds_inputs.sha256(path_b)
    assert (wrds_inputs.content_fingerprint(pq.read_table(path_a))
            == wrds_inputs.content_fingerprint(pq.read_table(path_b)))


def test_content_fingerprint_sees_values_nulls_duplicates_and_schema():
    """Any change to what the rows hold changes the fingerprint."""
    table = _daily_table()
    base = wrds_inputs.content_fingerprint(table)
    changed = table.set_column(3, "dlyret", pa.array([0.01, None, -0.02, 1e-12], pa.float64()))
    null_for_zero = table.set_column(3, "dlyret", pa.array([0.01, None, -0.02, None],
                                                           pa.float64()))
    renamed = table.set_column(2, "ticker", pa.array(["AAA", "AAA", None, "CCD"], pa.string()))
    duplicated = pa.concat_tables([table, table.slice(0, 1)])
    reordered_columns = table.select(["dlycaldt", "permno", "ticker", "dlyret"])
    retyped = table.set_column(0, "permno", table.column("permno").cast(pa.float64()))
    variants = [changed, null_for_zero, renamed, duplicated, reordered_columns, retyped]
    assert all(wrds_inputs.content_fingerprint(variant) != base for variant in variants)


def test_verify_accepts_the_same_rows_in_another_order(tmp_path, monkeypatch, capsys):
    """A second download of the same release passes although its file bytes differ."""
    _root, raw, reference = _checkout(tmp_path, monkeypatch)
    first = _download(raw, _daily_table(), compression="zstd")
    reference.write_text(json.dumps(first))
    second = _download(raw, _daily_table().take(pa.array([2, 0, 3, 1])), compression="snappy")
    second["daily_stocks/2000"]["downloaded_at"] = "later"
    wrds_inputs.save_manifest(second)

    assert second["daily_stocks/2000"]["sha256"] != first["daily_stocks/2000"]["sha256"]
    assert wrds_inputs.verify_reference() == 0
    assert "matches the reference in 1 manifest entries" in capsys.readouterr().out


def test_verify_reads_the_files_not_the_receipt(tmp_path, monkeypatch, capsys):
    """A changed value is caught from the file even when the local receipt still matches."""
    _root, raw, reference = _checkout(tmp_path, monkeypatch)
    receipt = _download(raw, _daily_table())
    reference.write_text(json.dumps(receipt))
    wrds_inputs.save_manifest(receipt)
    changed = _daily_table().set_column(
        3, "dlyret", pa.array([0.01, None, -0.02, 0.5], pa.float64()))
    pq.write_table(changed, raw / "daily_stocks" / "2000.parquet")

    assert wrds_inputs.verify_reference() == 1
    assert "daily_stocks/2000: content_sha256 differs" in capsys.readouterr().out

    (raw / "daily_stocks" / "2000.parquet").unlink()
    assert wrds_inputs.verify_reference() == 1
    assert "daily_stocks/2000: missing from the local download" in capsys.readouterr().out


def test_verify_still_compares_public_files_byte_for_byte(tmp_path, monkeypatch, capsys):
    """A public file is a byte-exact download, so one changed byte is a difference."""
    root, _raw, reference = _checkout(tmp_path, monkeypatch)
    public = root / "data" / "raw" / "public" / "french" / "factors.zip"
    public.parent.mkdir(parents=True)
    public.write_bytes(b"factor archive")
    entry = {"file": "data/raw/public/french/factors.zip", "url": "https://example.org/f.zip",
             "bytes": public.stat().st_size, "sha256": wrds_inputs.sha256(public)}
    reference.write_text(json.dumps({"public/french/factors.zip": entry}))
    wrds_inputs.save_manifest({"public/french/factors.zip": {**entry, "downloaded_at": "now"}})
    assert wrds_inputs.verify_reference() == 0

    public.write_bytes(b"factor archivE")
    assert wrds_inputs.verify_reference() == 1
    assert "public/french/factors.zip: sha256 differs" in capsys.readouterr().out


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
