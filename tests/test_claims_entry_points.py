"""The claims entry points stay thin: one package import, no logic, and --help works.

Issue #140 moved the claims logic out of ``scripts/claims/`` into the tested
package ``project.claims`` (one module per script).  What is left in a script is
an anchor for the package on ``sys.path`` (the same block as
``scripts/03_replicate.py``) and one call into the package module, so these
tests pin the split: a later edit cannot quietly put logic back into a script,
and every command line still parses.
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts" / "claims"
PACKAGE = ROOT / "src" / "project" / "claims"

#: One moved script and its package module, per module in ``project.claims``.
MODULES = (
    "pdftxt",
    "recall_diagnostic",
    "t6_control_json",
    "t6_draws",
    "t6_engine",
    "t6_md",
    "t6_score",
    "table6_random_pairs",
    "table6_report",
    "table7",
    "table7_paper",
    "table7_report",
    "table9a",
    "table9b_recalls",
)

#: Entry points with an argparse command line: ``--help`` must print usage.
CLI = (
    "table6_random_pairs",
    "table9b_recalls",
    "recall_diagnostic",
    "table7",
    "table7_paper",
    "table9a",
    "t6_score",
)

#: ``03_replicate.py`` is 38 lines including its docstring; ~40 is the same size.
MAX_LINES = 40
#: Besides its package module, a thin entry point imports only the anchor's
#: ``pathlib``/``sys`` (and ``argparse`` in a script that parses its own flags).
ALLOWED_IMPORTS = {"__future__", "argparse", "pathlib", "sys", "project"}


def _tree(name: str) -> ast.Module:
    return ast.parse((SCRIPTS / f"{name}.py").read_text())


def _imported(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
    return names


def _is_anchor(node: ast.stmt) -> bool:
    """The ``sys.path`` anchor of ``scripts/03_replicate.py``, in its two statements."""
    if isinstance(node, ast.Assign):
        targets = [t for t in node.targets if isinstance(t, ast.Name)]
        return len(targets) == 1 and targets[0].id == "_ROOT"
    if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
        func = node.value.func
        return (
            isinstance(func, ast.Attribute)
            and func.attr == "insert"
            and isinstance(func.value, ast.Attribute)
            and func.value.attr == "path"
            and isinstance(func.value.value, ast.Name)
            and func.value.value.id == "sys"
        )
    return False


def _is_docstring(node: ast.stmt) -> bool:
    return isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)


@pytest.mark.parametrize("name", MODULES)
def test_every_script_has_a_package_module(name: str):
    assert (SCRIPTS / f"{name}.py").is_file(), f"missing entry point scripts/claims/{name}.py"
    assert (PACKAGE / f"{name}.py").is_file(), f"missing package module project/claims/{name}.py"


@pytest.mark.parametrize("name", MODULES)
def test_entry_point_is_thin(name: str):
    """No logic: only the anchor, imports, and the ``__main__`` guard are allowed."""
    path = SCRIPTS / f"{name}.py"
    assert len(path.read_text().splitlines()) <= MAX_LINES, f"{name} is not thin"

    tree = _tree(name)
    # No functions or classes: the logic lives in the package module.
    assert not [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    ], f"{name} defines code instead of importing it"

    # Imports: only the package module (plus the anchor's pathlib/sys).
    imported = _imported(tree)
    extra = {name for name in imported if name.split(".")[0] not in ALLOWED_IMPORTS}
    assert not extra, f"{name} imports {sorted(extra)}"
    project = {name for name in imported if name.startswith("project")}
    assert project == {f"project.claims.{name}"}, f"{name} imports {sorted(project)}"

    # Statements: docstring, imports, the anchor, and the one guarded call.
    for node in tree.body:
        if _is_docstring(node) or _is_anchor(node):
            continue
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        assert isinstance(node, ast.If), f"{name} has module-level logic: {ast.dump(node)}"
        test = ast.unparse(node.test)
        assert test == "__name__ == '__main__'", f"{name} has an unguarded block: {test}"
        assert len(node.body) == 1, f"{name} runs more than one call"
        call = node.body[0]
        assert isinstance(call, ast.Raise), f"{name} does not raise SystemExit"
        assert "main(" in ast.unparse(call) or "render(" in ast.unparse(call), (
            f"{name} does not call its package module"
        )


@pytest.mark.parametrize("name", CLI)
def test_entry_point_help_runs(name: str):
    """The command line is unchanged: every parser still answers ``--help`` with usage."""
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / f"{name}.py"), "--help"],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    assert "usage:" in proc.stdout, proc.stdout[:2000]


@pytest.mark.parametrize("name", MODULES)
def test_package_module_is_importable(name: str):
    """The package module, not the script, is what the tests and the code import."""
    __import__(f"project.claims.{name}")
    module = sys.modules[f"project.claims.{name}"]
    assert Path(module.__file__).resolve() == (PACKAGE / f"{name}.py").resolve()
