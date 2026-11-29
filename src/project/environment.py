"""One checked software environment for tests, replication and the extension.

``requirements.lock`` pins every distribution installed in the reference
environment that built the reported results, and ``make setup`` builds ``.venv``
under those pins.  This module is the gate the Makefile runs before every
target: it compares the interpreter with the lock and stops before a long step
when they differ, so no target can quietly run on an ambient Python.

    python -m project.environment check    # exit 2 on a mismatch
    python -m project.environment attach eval/score.json

``check`` verifies three things: the interpreter's Python major.minor is the
lock's, every pin in ``requirements.lock`` is installed at exactly that version,
and every dependency ``pyproject.toml`` declares (``[project] dependencies``
and the ``dev`` extra) imports.  On success it writes
``results/environment.json`` -- the interpreter, ``platform.platform()``, the
machine, the lock's sha256 and every pinned version -- so a reported run can
name the software environment it ran under.  ``attach`` merges that record into
a run summary (``eval/score.json``); it does not create a second summary file.

``ENV_CHECK=warn`` (or ``--warn``) prints the differences and continues; it is
the only way to run on an interpreter that differs from the lock.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import platform
import re
import sys
from importlib import metadata
from pathlib import Path
from typing import NamedTuple

import tomllib

from project.paths import ROOT

#: The lock file, at the repository root.
LOCK = ROOT / "requirements.lock"
#: The project's declared dependencies and extras.
PYPROJECT = ROOT / "pyproject.toml"
#: The run metadata a passing check writes.
METADATA = ROOT / "results" / "environment.json"

#: Distribution name -> importable module, for the names that do not normalize.
IMPORT_NAMES = {
    "pyyaml": "yaml",
    "scikit-learn": "sklearn",
    "python-pptx": "pptx",
}

#: ``# Python: 3.12.3`` in the lock's header.
PYTHON_HEADER = re.compile(r"^#\s*Python:\s*(\d+\.\d+\.\d+)\s*$", re.MULTILINE)
#: ``# Platform: Linux aarch64 (glibc 2.39)`` in the lock's header.
PLATFORM_HEADER = re.compile(r"^#\s*Platform:\s*(.+?)\s*$", re.MULTILINE)
#: One exact pin; a constraints file must hold nothing else.
PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;]+)$")
#: The leading part of a requirement specifier: the distribution name.
REQUIREMENT = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


class Lock(NamedTuple):
    """What ``requirements.lock`` says: the reference Python, platform and pins."""

    python: str
    platform: str
    pins: dict[str, str]
    sha256: str


def normalize(name: str) -> str:
    """A distribution name in its canonical spelling (``PyYAML`` -> ``pyyaml``)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def import_name(name: str) -> str:
    """The module to import for a declared distribution."""
    key = normalize(name)
    return IMPORT_NAMES.get(key, key.replace("-", "_"))


def read_lock(path: Path = LOCK) -> Lock:
    """Parse the lock, rejecting any line that is not an exact ``name==version`` pin."""
    text = Path(path).read_text(encoding="utf-8")
    python = PYTHON_HEADER.search(text)
    if python is None:
        raise ValueError(f"{path}: no '# Python: X.Y.Z' header line")
    header_platform = PLATFORM_HEADER.search(text)
    pins: dict[str, str] = {}
    for number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = PIN.match(stripped)
        if match is None:
            raise ValueError(f"{path}:{number}: not an exact name==version pin: {stripped!r}")
        name = normalize(match.group(1))
        if name in pins:
            raise ValueError(f"{path}:{number}: {name} is pinned twice")
        pins[name] = match.group(2)
    if not pins:
        raise ValueError(f"{path}: no pins")
    return Lock(
        python=python.group(1),
        platform=header_platform.group(1) if header_platform else "",
        pins=pins,
        sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
    )


def declared_dependencies(path: Path = PYPROJECT) -> dict[str, str]:
    """Every dependency the project declares, as ``distribution -> module``.

    Both ``[project] dependencies`` and the ``dev`` extra are included: a test
    tool that cannot import is as fatal as a runtime dependency that cannot.
    """
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    project = data["project"]
    specs = list(project.get("dependencies", []))
    specs += list(project.get("optional-dependencies", {}).get("dev", []))
    declared: dict[str, str] = {}
    for spec in specs:
        match = REQUIREMENT.match(spec)
        if match is None:
            raise ValueError(f"{path}: cannot read a requirement from {spec!r}")
        name = normalize(match.group(1))
        declared[name] = import_name(name)
    return dict(sorted(declared.items()))


def installed(name: str) -> str | None:
    """The installed version of a distribution, or ``None`` when it is absent."""
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def differences(lock: Lock) -> list[str]:
    """Every way this interpreter differs from the lock, in a readable line each."""
    found: list[str] = []
    wanted = ".".join(lock.python.split(".")[:2])
    have = f"{sys.version_info.major}.{sys.version_info.minor}"
    if have != wanted:
        found.append(f"Python: this interpreter is {have}, the lock is {wanted} ({lock.python})")
    for name, pin in lock.pins.items():
        version = installed(name)
        if version is None:
            found.append(f"{name}: not installed, the lock pins {pin}")
        elif version != pin:
            found.append(f"{name}: installed {version}, the lock pins {pin}")
    for name, module in declared_dependencies().items():
        try:
            importlib.import_module(module)
        except Exception as error:  # noqa: BLE001 - the message is the report
            found.append(f"{name}: `import {module}` failed: {error}")
    return found


def metadata_payload(lock: Lock) -> dict:
    """What a run records about its software environment."""
    return {
        "python": platform.python_version(),
        "executable": sys.executable,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "lock_sha256": lock.sha256,
        "packages": {name: installed(name) for name in lock.pins},
    }


def _write_metadata(path: Path, payload: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def check(lock_path: Path = LOCK, out_path: Path = METADATA, warn: bool = False) -> int:
    """Verify this interpreter against the lock; write the metadata; exit 0 or 2.

    On a mismatch it names the interpreter, lists every difference and tells
    the reader to run ``make setup``.  With ``warn`` it prints the same report,
    records it as not ok, and returns 0 so a deliberate alternative can run.
    """
    try:
        lock = read_lock(lock_path)
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        print("run `make setup` to rebuild .venv from requirements.lock", file=sys.stderr)
        return 2
    found = differences(lock)
    if found:
        print(
            f"error: the environment at {sys.executable} differs from {lock_path}:", file=sys.stderr
        )
        for line in found:
            print(f"  - {line}", file=sys.stderr)
        print(
            "run `make setup` to rebuild .venv from requirements.lock, or pass "
            "PYTHON=<interpreter>",
            file=sys.stderr,
        )
        if not warn:
            return 2
        print("ENV_CHECK=warn: continuing on this interpreter", file=sys.stderr)
    payload = metadata_payload(lock)
    payload["ok"] = not found
    payload["problems"] = found
    _write_metadata(out_path, payload)
    if not found:
        print(
            f"environment ok: Python {payload['python']} at {sys.executable}; "
            f"{len(lock.pins)} pins match {lock_path}; "
            f"{len(declared_dependencies())} declared dependencies import; "
            f"wrote {out_path}"
        )
    return 0


def attach(target: Path, environment: Path = METADATA) -> int:
    """Merge ``results/environment.json`` into a run summary as ``environment``."""
    target = Path(target)
    environment = Path(environment)
    if not environment.exists():
        print(f"error: {environment} is missing; run `make check-env` first", file=sys.stderr)
        return 2
    if not target.exists():
        print(f"error: {target} is missing; nothing to attach the environment to", file=sys.stderr)
        return 2
    payload = json.loads(target.read_text(encoding="utf-8"))
    payload["environment"] = json.loads(environment.read_text(encoding="utf-8"))
    target.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"environment recorded in {target}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    check_parser = commands.add_parser(
        "check", help="verify this interpreter against requirements.lock"
    )
    check_parser.add_argument(
        "--lock",
        type=Path,
        default=LOCK,
        help="the constraints file to verify (default requirements.lock)",
    )
    check_parser.add_argument(
        "--out", type=Path, default=METADATA, help="where to write the run metadata"
    )
    check_parser.add_argument(
        "--warn",
        action="store_true",
        help="print the differences and continue instead of exiting 2",
    )
    attach_parser = commands.add_parser("attach", help="merge the run metadata into a run summary")
    attach_parser.add_argument(
        "target", type=Path, help="the run summary to carry the environment (eval/score.json)"
    )
    attach_parser.add_argument(
        "--environment", type=Path, default=METADATA, help="the run metadata to attach"
    )
    args = parser.parse_args(argv)
    if args.command == "check":
        warn = args.warn or os.environ.get("ENV_CHECK", "").strip().lower() == "warn"
        return check(args.lock, args.out, warn)
    return attach(args.target, args.environment)


if __name__ == "__main__":
    raise SystemExit(main())
