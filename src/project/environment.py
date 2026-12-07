"""One checked software environment for tests, replication and the extension.

``requirements.lock`` pins every distribution installed in the reference
environment that built the reported results, and ``make setup`` recreates
``.venv`` from an empty directory under those pins (``python -m venv --clear``).
This module is the gate the Makefile runs before every target: it compares the
interpreter with the lock and stops before a long step when they differ, so no
target can quietly run on an ambient Python.

    python -m project.environment check    # exit 2 on a mismatch
    python -m project.environment attach eval/score.json

``check`` verifies four things: the interpreter's Python major.minor is the
lock's; every pin in ``requirements.lock`` is installed at exactly that version;
every distribution visible to the interpreter is either one of those pins or one
of exactly two allowed extras -- ``pip``, the venv's installer, and the
project's own editable distribution (``[project] name`` in ``pyproject.toml``),
which pip installs and no lock pin can name; and every dependency
``pyproject.toml`` declares (``[project] dependencies`` and the ``dev`` extra)
imports.  The Python policy is major.minor: the lock's header records the patch
release that froze it, but every interpreter with the same major.minor is
supported, so 3.12.3 and 3.12.16 both pass.  On success it writes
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

#: ``# Python: 3.12.3 (any 3.12.x ...)`` in the lock's header.  The patch is
#: recorded for the record; the check compares major.minor (see ``differences``).
PYTHON_HEADER = re.compile(r"^#\s*Python:\s*(\d+\.\d+\.\d+)(?:\s+\(.*\))?\s*$", re.MULTILINE)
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


def project_distribution(path: Path = PYPROJECT) -> str:
    """The normalized name of the project's own distribution (``[project] name``)."""
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    return normalize(data["project"]["name"])


def installed_distributions() -> tuple[dict[str, str], list[str]]:
    """Every distribution visible to this interpreter, and the problems reading them.

    The key is the normalized name, as in the lock.  A name visible twice (a
    duplicate ``.dist-info``) is deduped silently when both copies have the same
    version, and reported as a problem when the versions differ.
    """
    versions: dict[str, str] = {}
    problems: list[str] = []
    for distribution in metadata.distributions():
        try:
            name = distribution.metadata["Name"]
            version = distribution.version or "unknown"
        except Exception as error:  # noqa: BLE001 - the message is the report
            problems.append(f"a distribution: unreadable metadata: {error}")
            continue
        if not name:
            continue
        key = normalize(name)
        if key not in versions:
            versions[key] = version
        elif versions[key] != version:
            # metadata.distributions() follows the filesystem's directory order, which
            # varies between machines; sort so the message does not.
            low, high = sorted((versions[key], version))
            problems.append(
                f"{key}: installed twice at {low} and {high} (duplicate dist-info)"
            )
    return versions, problems


def python_difference(lock: Lock, version_info=None) -> str | None:
    """The Python-policy difference, or ``None`` when major.minor matches the lock.

    The policy is major.minor: the lock records the exact patch that froze it,
    but every interpreter with the same major.minor is supported.
    """
    info = sys.version_info if version_info is None else version_info
    wanted = ".".join(lock.python.split(".")[:2])
    have = f"{info.major}.{info.minor}"
    if have == wanted:
        return None
    return f"Python: this interpreter is {have}, the lock is {wanted} ({lock.python})"


def differences(lock: Lock) -> list[str]:
    """Every way this interpreter differs from the lock, in a readable line each.

    The comparison is the exact installed set, not only the lock's pins: a
    distribution absent from ``requirements.lock`` is a difference too, because
    it can change execution and a lock that dropped it must not keep passing.
    Only ``pip`` (the venv's installer) and the project's own editable
    distribution are allowed without a pin.
    """
    found: list[str] = []
    python = python_difference(lock)
    if python is not None:
        found.append(python)
    versions, problems = installed_distributions()
    found.extend(problems)
    for name, pin in lock.pins.items():
        version = versions.get(name)
        if version is None:
            found.append(f"{name}: not installed, the lock pins {pin}")
        elif version != pin:
            found.append(f"{name}: installed {version}, the lock pins {pin}")
    allowed = {"pip", project_distribution()}
    for name, version in sorted(versions.items()):
        if name in lock.pins or name in allowed:
            continue
        found.append(f"{name} {version}: installed, not in requirements.lock")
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
            f"no distribution outside the lock (except pip and the project); "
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
