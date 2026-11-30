"""The claims data files survive a build: they are in the wheel and readable after install.

Issue #159: ``src/project/claims/data/`` holds the paper targets (``*_paper.json``) and the
Table 6 report template (``t6_template.md``), which the claims modules read through
:func:`project.claims.data_path`.  Before ``[tool.setuptools.package-data]`` was declared the
built wheel held all 15 claims modules and *none* of those five files: source-tree and editable
tests passed because the files happen to sit in the checkout, while an installed wheel resolved
``data_path`` to a path where ``is_file()`` was False.

So these tests build the distribution the way a user gets it, then read the data the way the
claims code does:

* build a wheel with ``python -m pip wheel --no-deps --no-build-isolation``;
* assert the wheel carries every file of ``project/claims/data/``;
* install that wheel into an isolated directory and, in a subprocess whose ``cwd`` is outside
  the checkout and whose ``PYTHONPATH`` is that directory alone (``-I`` is *not* passed, so
  ``PYTHONPATH`` applies), check that ``project`` came from the install, import every claims
  module that calls ``data_path`` and read every resource.

The wheel is built from a copy of this checkout's build inputs (``pyproject.toml``, the
top-level packaging files, ``src/``) inside ``tmp_path``: a stale ``build/`` directory left in
the checkout would otherwise leak old data files into the wheel and hide exactly the
regression this test exists to catch, and the test leaves no build artifacts behind.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
CLAIMS = SRC / "project" / "claims"
DATA = CLAIMS / "data"

#: Every file the wheel must carry, as ``project/claims/data/<name>``.
RESOURCES = sorted(p.name for p in DATA.iterdir() if p.is_file())

#: Top-level files setuptools reads when it builds the distribution.
PACKAGING_FILES = ("pyproject.toml", "MANIFEST.in", "setup.cfg", "setup.py", "README.md")

#: The claims modules that call ``data_path``; the test imports each one.
#: ``_resource_readers()`` keeps this honest: a new reader fails the test until it is added.
RESOURCE_READERS = (
    "recall_diagnostic",
    "t6_md",
    "table6_random_pairs",
    "table6_report",
    "table7_paper",
    "table9a",
    "table9b_recalls",
)


def _resource_readers() -> tuple[str, ...]:
    """The ``project.claims`` submodules whose source calls ``data_path``, sorted."""
    found = []
    for path in sorted(CLAIMS.glob("*.py")):
        if path.name == "__init__.py":
            continue
        if "data_path(" in path.read_text(encoding="utf-8"):
            found.append(path.stem)
    return tuple(found)


_MISSING_TOOLS = [
    name for name in ("pip", "setuptools", "wheel") if importlib.util.find_spec(name) is None
]

pytestmark = pytest.mark.skipif(
    bool(_MISSING_TOOLS),
    reason=(
        "cannot build a wheel without "
        + ", ".join(_MISSING_TOOLS)
        + " (pip, setuptools and wheel must all be importable)"
    ),
)


def _copy_build_inputs(destination: Path) -> Path:
    """A buildable copy of this checkout at ``destination``: packaging files plus ``src/``."""
    destination.mkdir(parents=True)
    for name in PACKAGING_FILES:
        source = ROOT / name
        if source.is_file():
            shutil.copy2(source, destination / name)
    shutil.copytree(
        SRC,
        destination / "src",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.egg-info"),
    )
    return destination


@pytest.fixture(scope="module")
def wheel(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A wheel of this checkout, built with the command from issue #159."""
    work = tmp_path_factory.mktemp("package-resources")
    source = _copy_build_inputs(work / "checkout")
    wheels = work / "wheel"
    wheels.mkdir()
    started = time.monotonic()
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "wheel",
            "--no-deps",
            "--no-build-isolation",
            "--no-cache-dir",
            "--no-input",
            str(source),
            "--wheel-dir",
            str(wheels),
        ],
        capture_output=True,
        text=True,
        cwd=work,
        check=False,
    )
    elapsed = time.monotonic() - started
    assert result.returncode == 0, (
        "pip wheel failed\n"
        f"command: {' '.join(result.args)}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    built = sorted(wheels.glob("*.whl"))
    assert len(built) == 1, f"expected one wheel, found {built}"
    print(f"\nbuilt {built[0].name} in {elapsed:.1f}s")
    return built[0]


def test_claims_data_is_in_the_wheel(wheel: Path) -> None:
    """Every file of ``project/claims/data/`` is a member of the built wheel."""
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
    shipped = sorted(
        name for name in names if name.startswith("project/claims/data/") and not name.endswith("/")
    )
    expected = [f"project/claims/data/{name}" for name in RESOURCES]
    assert expected, f"no resources found under {DATA}"
    assert shipped == expected, (
        f"wheel {wheel.name} ships {len(shipped)} of {len(expected)} claims data files; "
        f"missing: {sorted(set(expected) - set(shipped))}; unexpected: "
        f"{sorted(set(shipped) - set(expected))}"
    )


def test_installed_wheel_reads_claims_data(wheel: Path, tmp_path: Path) -> None:
    """The wheel installs, imports and reads every resource from outside the checkout."""
    site = tmp_path / "site"
    install = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-deps",
            "--no-cache-dir",
            "--no-input",
            "--target",
            str(site),
            str(wheel),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert install.returncode == 0, (
        "pip install failed\n"
        f"command: {' '.join(install.args)}\n"
        f"stdout:\n{install.stdout}\nstderr:\n{install.stderr}"
    )

    assert _resource_readers() == RESOURCE_READERS, (
        "the claims modules that call data_path changed: update RESOURCE_READERS. "
        f"source says {_resource_readers()}, the test lists {RESOURCE_READERS}"
    )

    # ``-I`` is deliberately absent: it would drop PYTHONPATH and the subprocess would then
    # import some other ``project`` instead of the installed wheel.
    environment = dict(os.environ)
    environment.pop("PYTHONHOME", None)
    environment["PYTHONPATH"] = str(site)
    outside = tmp_path / "outside"
    outside.mkdir()
    script = """
import json
import sys
from pathlib import Path

target, resources, readers = json.loads(sys.argv[1])
target = Path(target).resolve()

import project

origin = Path(project.__file__).resolve()
assert origin.is_relative_to(target), f"imported project from {origin}, not from {target}"

from project.claims import data_path

for name in readers:
    __import__("project.claims." + name)

for name in resources:
    path = data_path(name)
    assert path.is_file(), f"{name} is not a file at {path}"
    text = path.read_text(encoding="utf-8")
    assert text.strip(), f"{name} is empty at {path}"

print("project from", origin)
print("imported", len(readers), "modules and read", len(resources), "resources")
"""
    payload = json.dumps([str(site), RESOURCES, list(RESOURCE_READERS)])
    smoke = subprocess.run(
        [sys.executable, "-c", script, payload],
        capture_output=True,
        text=True,
        cwd=outside,
        env=environment,
        check=False,
    )
    assert smoke.returncode == 0, (
        "installed-wheel smoke test failed\n"
        f"command: {sys.executable} -c <script>\n"
        f"stdout:\n{smoke.stdout}\nstderr:\n{smoke.stderr}"
    )
    assert str(site.resolve()) in smoke.stdout, smoke.stdout
