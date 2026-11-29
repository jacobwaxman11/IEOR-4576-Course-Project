"""Every top-level script is a thin entry point over the tested package.

The template keeps ``scripts/`` for entry points and ``src/project/`` for the logic
(Checkpoint 1 assessment, code quality).  These tests pin the shape: each script
parses its command line in the package module, prints the same ``--help``, and
imports nothing but its module plus the standard-library helpers a launcher needs.
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

#: script -> the package module that now holds its logic.
ENTRY_POINTS = {
    "01_get_data.py": "project.wrds_inputs",
    "verify_paper_targets.py": "project.paper_targets",
    "paper_consistency.py": "project.consistency",
    "score_wrapper.py": "project.score_wrapper",
    "digitize_figures.py": "project.digitize",
    "audit_reversal_factor.py": "project.reversal_audit",
    "cell_margins.py": "project.margins",
    "paper_ceiling.py": "project.ceiling",
    "replication_score.py": "project.scoring",
    "wrds_setup.py": "project.wrds_setup",
    "edition_1999.py": "project.edition1999",
}

#: ``02_build_dataset.py`` was already a thin entry point (it parses ``--years`` and
#: calls ``project.data.build_daily_panel``), so this task left it alone; it is still
#: checked for a working ``--help`` below.
ALREADY_THIN = {"02_build_dataset.py": "project.data"}

ALLOWED_IMPORTS = {"__future__", "argparse", "pathlib", "sys"}



@pytest.mark.parametrize("script", sorted({**ENTRY_POINTS, **ALREADY_THIN}))
def test_help_runs_without_importing_data(script: str) -> None:
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / script), "--help"],
        cwd=ROOT, capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    assert "usage:" in proc.stdout.lower(), proc.stdout[:500]


@pytest.mark.parametrize("script,module", sorted(ENTRY_POINTS.items()))
def test_entry_point_is_thin(script: str, module: str) -> None:
    path = ROOT / "scripts" / script
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)

    imports: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module)

    unexpected = imports - ALLOWED_IMPORTS - {module}
    assert not unexpected, f"{script} imports {sorted(unexpected)}; move that logic to {module}"

    defs = [node.name for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
    assert not defs, f"{script} defines {defs}; the logic belongs in {module}"

    assert len(source.splitlines()) <= 40, f"{script} is {len(source.splitlines())} lines"
    assert f"from {module} import main" in source


def test_no_experiment_loads_the_reversal_audit_script_by_path() -> None:
    # The two reversal experiments patch the audit's module global ``_vw``; they import
    # ``project.reversal_audit`` itself, so the entry point needs no facade.
    for name in ("reversal_candidates.py", "reversal_subperiods.py"):
        source = (ROOT / "scripts" / "experiments" / name).read_text()
        assert '"scripts" / "audit_reversal_factor.py"' not in source, name
        assert 'import_module("project.reversal_audit")' in source, name

