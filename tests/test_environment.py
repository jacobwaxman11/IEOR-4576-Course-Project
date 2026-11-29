"""The locked environment: the lock, the check and the run metadata it writes.

These tests never skip a dependency: a missing LightGBM fails
``test_every_declared_dependency_imports`` rather than skipping it, so CI cannot
pass on an interpreter that lacks a declared package.
"""

from __future__ import annotations

import importlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from project import environment

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "requirements.lock"


def _environment() -> dict:
    return {
        "PYTHONPATH": os.pathsep.join(
            part for part in (str(ROOT / "src"), os.environ.get("PYTHONPATH", "")) if part
        ),
    }


def test_every_declared_dependency_imports() -> None:
    """No skip: a declared dependency that does not import fails this test."""
    missing = []
    for distribution, module in environment.declared_dependencies().items():
        try:
            importlib.import_module(module)
        except Exception as error:  # noqa: BLE001 - every failure is reported
            missing.append(f"{distribution} (`import {module}`): {error}")
    assert not missing, "declared dependencies do not import:\n" + "\n".join(missing)


def test_the_lock_is_exact_pins_of_this_python() -> None:
    lock = environment.read_lock()
    major_minor = f"{sys.version_info.major}.{sys.version_info.minor}"
    assert lock.python.split(".")[:2] == major_minor.split("."), (
        f"requirements.lock was made on Python {lock.python}; this is {sys.version_info.micro}"
    )
    for line in LOCK.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            assert re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*==\S+", line), line


def test_the_check_passes_and_writes_the_run_metadata(tmp_path: Path) -> None:
    out = tmp_path / "environment.json"
    assert environment.check(out_path=out) == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    lock = environment.read_lock()
    assert (
        payload["python"] == f"{sys.version_info.major}.{sys.version_info.minor}."
        f"{sys.version_info.micro}"
    )
    assert payload["executable"] == sys.executable
    assert payload["platform"] and payload["machine"]
    assert payload["lock_sha256"] == lock.sha256
    assert payload["packages"]["lightgbm"] == lock.pins["lightgbm"]
    assert payload["ok"] is True and payload["problems"] == []


def _wrong_pin(tmp_path: Path) -> Path:
    """A copy of the lock with its first pin changed to a version nobody has."""
    lines = LOCK.read_text(encoding="utf-8").splitlines()
    index = next(
        number for number, line in enumerate(lines) if line.strip() and not line.startswith("#")
    )
    name = lines[index].split("==", 1)[0]
    lines[index] = f"{name}==0.0.1"
    broken = tmp_path / "requirements.lock"
    broken.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return broken


def test_the_check_fails_on_a_wrong_pin(tmp_path: Path) -> None:
    out = tmp_path / "environment.json"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "project.environment",
            "check",
            "--lock",
            str(_wrong_pin(tmp_path)),
            "--out",
            str(out),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, **_environment()},
    )
    message = result.stdout + result.stderr
    assert result.returncode == 2, message
    assert "0.0.1" in message
    assert "run `make setup`" in message
    assert sys.executable in message
    assert not out.exists(), "a failed check must not write run metadata"


def test_the_check_warns_instead_of_stopping(tmp_path: Path) -> None:
    out = tmp_path / "environment.json"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "project.environment",
            "check",
            "--lock",
            str(_wrong_pin(tmp_path)),
            "--out",
            str(out),
            "--warn",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, **_environment()},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["ok"] is False
    assert any("0.0.1" in problem for problem in payload["problems"])


def test_attach_merges_the_environment_into_the_run_summary(tmp_path: Path) -> None:
    environment_path = tmp_path / "environment.json"
    environment_path.write_text(json.dumps({"python": "3.12.3"}), encoding="utf-8")
    summary = tmp_path / "score.json"
    summary.write_text(json.dumps({"score": 1.0, "valid": True}), encoding="utf-8")
    assert environment.attach(summary, environment=environment_path) == 0
    payload = json.loads(summary.read_text(encoding="utf-8"))
    assert payload["score"] == 1.0 and payload["valid"] is True
    assert payload["environment"] == {"python": "3.12.3"}
