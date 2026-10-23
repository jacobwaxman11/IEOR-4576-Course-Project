#!/usr/bin/env python
"""Benchmark entry point with a walkable import graph.

``scripts/03_replicate.py`` imports the ``project`` package through a
PYTHONPATH=src layout, which file-relative import walkers cannot follow from
``scripts/``. This trampoline lives inside ``src/project`` and re-states the
driver's project imports statically, so the workload's import graph attributes
the editable ``src/project`` modules. It re-executes itself on the pinned venv
interpreter and delegates to the real driver with the same argv.
"""

from __future__ import annotations

import os
import sys

_SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # <repo>/src
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

VENV_PYTHON = os.environ.get(
    "GGR_VENV_PYTHON",
    "/home/congge2026/orca/workspaces/IEOR4576_Final_Paper/dream-verifier/venv/bin/python",
)
if os.path.realpath(sys.executable) != os.path.realpath(VENV_PYTHON):
    os.execv(VENV_PYTHON, [VENV_PYTHON, os.path.abspath(__file__), *sys.argv[1:]])

import runpy  # noqa: E402  (after execv so the pinned interpreter runs the driver)

# Static mirrors of scripts/03_replicate.py's project imports (scope attribution
# only; the driver re-imports them itself when run below).
from project.data import formation_universe, issuer_map, load_daily, trading_calendar  # noqa: F401,E402
from project.evaluation import PORTFOLIOS  # noqa: F401,E402
from project.features import normalized_prices, select_pairs, select_pairs_within_groups  # noqa: F401,E402

_ROOT = os.path.dirname(_SRC)
runpy.run_path(os.path.join(_ROOT, "scripts", "03_replicate.py"), run_name="__main__")
