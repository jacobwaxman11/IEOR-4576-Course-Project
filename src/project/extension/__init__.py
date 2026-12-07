"""Extension experiments (report/proposal_trading_simulation.md, sections 3-8).

One module per experiment, each with ``main(argv: list[str]) -> int``, run through the thin
entry point ``scripts/04_extend.py <experiment>``:

========== ================================= =====================================
experiment module                             what it answers
========== ================================= =====================================
e1         ``project.extension.frozen``      E1: the paper's rules on 2003-2026
costs      ``project.extension.costs``       S0-S3: returns net of explicit costs
gate       ``project.extension.gate``        factor gate (FF5, industry momentum)
runner     ``project.extension.runner``      shared cohort runner (pluggable selection)
e2         ``project.extension.selection``   E2: refined pair selection
e3         ``project.extension.ml``          E3: ML pair ranking
e4         ``project.extension.stability``   E4: stability-monitoring exit rule
e5         ``project.extension.regime``      E5: regime-based method choice
========== ================================= =====================================

Settings live in ``configs/config.yaml`` under ``extension:``, one block per experiment.
Outputs go to ``results/extension/<experiment>/{tables,figures}`` and caches to
``data/processed/extension/<experiment>/``; both are git-ignored and rebuilt by the scripts.
The helpers here are the only shared code of the package: every experiment uses them, so
paths and settings are resolved one way.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

from project.paths import ROOT

CONFIG_FILE = ROOT / "configs" / "config.yaml"

#: The registry ``scripts/04_extend.py`` dispatches on: experiment name -> module.
EXPERIMENTS: dict[str, str] = {
    "e1": "project.extension.frozen",
    "costs": "project.extension.costs",
    "gate": "project.extension.gate",
    "runner": "project.extension.runner",
    "e2": "project.extension.selection",
    "e3": "project.extension.ml",
    "e4": "project.extension.stability",
    "e5": "project.extension.regime",
    "compare": "project.extension.compare",
}

#: Config block of each experiment under ``extension:``.
CONFIG_BLOCKS: dict[str, str] = {
    "e1": "e1_frozen",
    "costs": "costs",
    "gate": "gate",
    "runner": "runner",
    "e2": "e2_selection",
    "e3": "e3_ml",
    "e4": "e4_stability",
    "e5": "e5_regime",
    "compare": "compare",
}


@lru_cache(maxsize=1)
def load_config() -> dict:
    """The whole of ``configs/config.yaml``."""
    return yaml.safe_load(CONFIG_FILE.read_text())


def ext_config(name: str | None = None) -> dict:
    """The ``extension:`` section, or one experiment's block of it (by experiment name)."""
    section = load_config()["extension"]
    if name is None:
        return section
    return section[CONFIG_BLOCKS[name]]


#: The paper's six Newey-West lags (GGR 2006, Table 1): the default of
#: ``extension.newey_west_lags``.
DEFAULT_NEWEY_WEST_LAGS = 6


def newey_west_lags() -> int:
    """The Newey-West lag count every extension statistic uses (``extension.newey_west_lags``).

    The one reader of the shared setting, so the cost model, the gate and the comparison
    cannot disagree on it, and the manifests can record it (:func:`statistics_settings`).
    """
    return int(ext_config().get("newey_west_lags", DEFAULT_NEWEY_WEST_LAGS))


def statistics_settings() -> dict:
    """The shared statistical settings an extension artifact depends on (a manifest part)."""
    return {"newey_west_lags": newey_west_lags()}


def results_dir(name: str, kind: str) -> Path:
    """``results/extension/<name>/<kind>`` (kind: ``tables`` or ``figures``), created."""
    if name not in EXPERIMENTS:
        raise KeyError(f"unknown experiment {name!r}; known: {sorted(EXPERIMENTS)}")
    if kind not in ("tables", "figures"):
        raise ValueError(f"kind must be 'tables' or 'figures', got {kind!r}")
    path = ROOT / "results" / "extension" / name / kind
    path.mkdir(parents=True, exist_ok=True)
    return path


def cache_dir(name: str) -> Path:
    """``data/processed/extension/<name>``, created: this checkout's own cache root."""
    if name not in EXPERIMENTS:
        raise KeyError(f"unknown experiment {name!r}; known: {sorted(EXPERIMENTS)}")
    path = ROOT / "data" / "processed" / "extension" / name
    path.mkdir(parents=True, exist_ok=True)
    return path
