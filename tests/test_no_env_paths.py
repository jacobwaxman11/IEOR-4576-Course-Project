"""No code reads a path from the environment; every path stays in the checkout.

The course's Checkpoint 1 assessment asks the submission to drop the ``GGR_*``
environment paths: a checkout must resolve ``data/``, ``results/`` and the
replication caches through ``project.paths`` alone, so a machine that keeps its
data elsewhere uses a symlink (README, "Keeping the data elsewhere") instead of
an exported variable.  These tests are the mechanical guard for that rule:

* no module under ``src/`` and no script under ``scripts/`` reads a ``GGR_*``
  path variable or ``REPL`` from ``os.environ`` (``GGR_FORCE_REBUILD`` is a
  rebuild switch, not a path, and is allowed);
* every ``Path`` constant ``project.paths`` defines resolves inside the checkout.

The scan is an AST walk, not a text search: a docstring that mentions a removed
variable is documentation, while a call that reads it is the defect.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from project import paths

ROOT = Path(__file__).resolve().parents[1]

#: ``GGR_FORCE_REBUILD`` is the one allowed ``GGR_*`` variable: it switches a
#: cache check, it never names a path.
ALLOWED_GGR = {"GGR_FORCE_REBUILD"}

#: A name is forbidden when it is ``REPL`` or a ``GGR_*`` name that is not allowed.
FORBIDDEN = re.compile(r"^(REPL|GGR_[A-Z0-9_]+)$")


def _is_forbidden(name: str) -> bool:
    return bool(FORBIDDEN.match(name)) and name not in ALLOWED_GGR


def _environ_reads(tree: ast.AST) -> list[tuple[int, str]]:
    """Every ``(line, name)`` an AST reads from ``os.environ``.

    Covers ``os.environ.get(name)``, ``os.getenv(name)``, ``os.environ[name]``,
    ``os.environ.setdefault(name, ...)`` and ``name in os.environ``: the five
    spellings this repository has used for environment paths.
    """
    found: list[tuple[int, str]] = []

    def check(node: ast.AST, arg: ast.AST | None) -> None:
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            found.append((getattr(node, "lineno", 0), arg.value))

    def is_os_environ(node: ast.AST) -> bool:
        return (isinstance(node, ast.Attribute) and node.attr == "environ"
                and isinstance(node.value, ast.Name) and node.value.id == "os")

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            environ_get = (isinstance(func, ast.Attribute)
                           and func.attr in {"get", "setdefault"}
                           and is_os_environ(func.value))
            os_getenv = (isinstance(func, ast.Attribute) and func.attr == "getenv"
                         and isinstance(func.value, ast.Name) and func.value.id == "os")
            if (environ_get or os_getenv) and node.args:
                check(node, node.args[0])
        elif isinstance(node, ast.Subscript) and is_os_environ(node.value):
            check(node, node.slice)
        elif isinstance(node, ast.Compare) and any(is_os_environ(op) for op in node.comparators):
            for left in (node.left, *node.comparators):
                if isinstance(left, ast.Constant) and isinstance(left.value, str):
                    check(node, left)
    return found


def _python_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts)


def _violations(root: Path) -> list[str]:
    bad: list[str] = []
    for path in _python_files(root):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for line, name in _environ_reads(tree):
            if _is_forbidden(name):
                bad.append(f"{path.relative_to(ROOT)}:{line} reads {name}")
    return bad


def test_no_module_reads_a_path_from_the_environment() -> None:
    bad = _violations(ROOT / "src")
    assert not bad, "modules still read environment paths:\n" + "\n".join(bad)


def test_no_script_reads_a_path_from_the_environment() -> None:
    bad = _violations(ROOT / "scripts")
    assert not bad, "scripts still read environment paths:\n" + "\n".join(bad)


def test_the_scanner_sees_a_forbidden_read() -> None:
    """The guard is only worth something if it fires; pin the five spellings.

    The names are assembled from parts so that the repository-wide grep for the
    removed variables stays empty: this file names them in order to forbid them,
    and never reads one.
    """
    raw = "GGR_" + "SHARED_DATA_RAW"
    processed = "GGR_" + "PROCESSED_DIR"
    replication = "GGR_" + "REPLICATION"
    venv = "GGR_" + "VENV_PYTHON"
    repl = "REPL"
    allowed = "GGR_" + "FORCE_REBUILD"
    source = (
        "import os\n"
        f"a = os.environ.get({raw!r})\n"
        f"b = os.getenv({processed!r})\n"
        f"c = os.environ[{replication!r}]\n"
        f"d = os.environ.setdefault({venv!r}, 'x')\n"
        f"e = {repl!r} in os.environ\n"
        f"ok = os.environ.get({allowed!r})\n"
    )
    found = {name for _line, name in _environ_reads(ast.parse(source))}
    assert found == {raw, processed, replication, venv, repl, allowed}
    assert {name for name in found if _is_forbidden(name)} == {
        raw, processed, replication, venv, repl}


@pytest.mark.parametrize("constant", [
    "ROOT", "DATA_DIR", "DATA_RAW", "DATA_PROCESSED", "WRDS_API_DIR",
    "PROCESSED_CRSP_DIR", "PROCESSED_PANEL_DIR", "REPLICATION_DIR",
    "EXTENSION_DIR", "RESULTS_DIR",
])
def test_every_path_constant_is_inside_the_checkout(constant: str) -> None:
    """Lexically inside the checkout: a symlinked ``data/`` is the documented way to
    share data, so the constants are not required to resolve to the checkout's own
    inode, only to be built from ``ROOT`` rather than from an absolute path elsewhere.
    """
    value = getattr(paths, constant)
    assert isinstance(value, Path), f"project.paths.{constant} is not a Path"
    assert value.is_absolute(), f"project.paths.{constant} = {value} is not absolute"
    assert value.is_relative_to(paths.ROOT), (
        f"project.paths.{constant} = {value} is outside {paths.ROOT}")


def test_path_constants_name_the_checkout_trees() -> None:
    """The canonical trees, so a reader can map the constants to the README."""
    assert paths.DATA_DIR == paths.ROOT / "data"
    assert paths.DATA_RAW == paths.ROOT / "data" / "raw"
    assert paths.DATA_PROCESSED == paths.ROOT / "data" / "processed"
    assert paths.WRDS_API_DIR == paths.ROOT / "data" / "raw" / "wrds_api"
    assert paths.PROCESSED_CRSP_DIR == paths.ROOT / "data" / "processed" / "crsp"
    assert paths.PROCESSED_PANEL_DIR == paths.ROOT / "data" / "processed" / "crsp" / "daily"
    assert paths.REPLICATION_DIR == paths.ROOT / "data" / "processed" / "replication"
    assert paths.EXTENSION_DIR == paths.ROOT / "data" / "processed" / "extension"
    assert paths.RESULTS_DIR == paths.ROOT / "results"


# --------------------------------------------------------------------------------------
# One tree: no path outside the checkout, and no home-directory fallback
# --------------------------------------------------------------------------------------
#: The literal that names the shared tree, assembled from parts so that this test file
#: passes the repository-wide scan it performs (the tests above assemble the ``GGR_*``
#: names for the same reason).
SHARED_TREE = "ggr" + "-shared"

#: The only home-directory reads allowed in ``src/``, each named with its reason.  Both
#: are credential or command-line paths, never data: ``~/.pgpass`` is libpq's credentials
#: file (``PGPASSFILE``), and ``compare.py``/``gate.py`` expand a path the user typed on
#: the command line.
ALLOWED_HOME = {
    "src/project/data.py": "the libpq credentials file (~/.pgpass / PGPASSFILE)",
    "src/project/extension/compare.py": "expanduser() on a command-line path",
    "src/project/extension/gate.py": "expanduser() on a command-line path",
}

#: Archived scripts are kept for the record and are not run, so the rule does not apply.
ARCHIVED_SCRIPT = re.compile(r"^scripts/archive")


def _home_path_calls(tree: ast.AST) -> list[tuple[int, str]]:
    """Every ``(line, spelling)`` that builds a path from the user's home directory."""
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        if node.func.attr == "expanduser":
            found.append((node.lineno, "expanduser()"))
        elif (node.func.attr == "home" and isinstance(node.func.value, ast.Name)
              and node.func.value.id == "Path"):
            found.append((node.lineno, "Path.home()"))
    return found


def _outside_checkout_hits(root: Path, *, skip_archived: bool) -> list[str]:
    """Every reference to the shared tree, or home-built path, under ``root``."""
    bad: list[str] = []
    for path in _python_files(root):
        rel = path.relative_to(ROOT).as_posix()
        if skip_archived and ARCHIVED_SCRIPT.match(rel):
            continue
        text = path.read_text(encoding="utf-8")
        if SHARED_TREE in text:
            bad.append(f"{rel} names {SHARED_TREE}")
        allowed = rel in ALLOWED_HOME
        for line, spelling in _home_path_calls(ast.parse(text, filename=str(path))):
            if not allowed:
                bad.append(f"{rel}:{line} builds a path with {spelling}")
    return bad


def test_no_module_reaches_outside_the_checkout() -> None:
    """A module resolves data through ``project.paths``, never a home directory."""
    bad = _outside_checkout_hits(ROOT / "src", skip_archived=False)
    assert not bad, (
        "modules still reach outside the checkout:\n" + "\n".join(bad))


def test_no_script_reaches_outside_the_checkout() -> None:
    """A script resolves data through ``project.paths`` too (archived scripts aside)."""
    bad = _outside_checkout_hits(ROOT / "scripts", skip_archived=True)
    assert not bad, (
        "scripts still reach outside the checkout:\n" + "\n".join(bad))


def test_the_allowed_home_directory_uses_are_still_used() -> None:
    """An allowlist entry that no longer matches its file is stale: remove it."""
    for rel in ALLOWED_HOME:
        path = ROOT / rel
        assert path.is_file(), f"allowlisted file is gone: {rel}"
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        assert _home_path_calls(tree), f"{rel} no longer reads the home directory"


def test_no_shared_tree_reference_outside_the_source() -> None:
    """Tests, the Makefile and the README must not document or use the shared tree."""
    bad = [path.relative_to(ROOT).as_posix()
           for path in _python_files(ROOT / "tests")
           if SHARED_TREE in path.read_text(encoding="utf-8")]
    for name in ("Makefile", "README.md"):
        if SHARED_TREE in (ROOT / name).read_text(encoding="utf-8"):
            bad.append(name)
    assert not bad, f"{SHARED_TREE} is still referenced:\n" + "\n".join(bad)


def test_the_home_path_scanner_sees_a_violation() -> None:
    """The guard is only worth something if it fires; pin both spellings."""
    source = (
        "from pathlib import Path\n"
        "a = Path.home() / 'data'\n"
        "b = Path('~').expanduser()\n"
    )
    found = _home_path_calls(ast.parse(source))
    assert {spelling for _line, spelling in found} == {"Path.home()", "expanduser()"}
