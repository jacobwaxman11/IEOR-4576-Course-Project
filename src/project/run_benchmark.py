#!/usr/bin/env python
"""Benchmark entry point with a walkable import graph.

``scripts/03_replicate.py`` imports the ``project`` package through a
PYTHONPATH=src layout, which file-relative import walkers cannot follow from
``scripts/``. This trampoline lives inside ``src/project`` and re-states the
driver's project imports statically, so the workload's import graph attributes
the editable ``src/project`` modules. It delegates to the real driver with the
same argv on the interpreter the caller chose -- the Makefile's ``PYTHON``
parameter, or the one running this file.
"""

from __future__ import annotations

import os
import sys

_SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # <repo>/src
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

import runpy  # after the sys.path line, so the driver sees project

# Static mirrors of scripts/03_replicate.py's project imports (scope attribution
# only; the driver re-imports them itself when run below).
from project.data import formation_universe, issuer_map, load_daily, trading_calendar  # noqa: F401
from project.evaluation import PORTFOLIOS  # noqa: F401
from project.features import normalized_prices, select_pairs, select_pairs_within_groups  # noqa: F401

_ROOT = os.path.dirname(_SRC)
runpy.run_path(os.path.join(_ROOT, "scripts", "03_replicate.py"), run_name="__main__")
