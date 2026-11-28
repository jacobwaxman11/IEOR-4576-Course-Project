"""Run one extension experiment: a thin entry point over ``project.extension``.

Usage:
    python scripts/04_extend.py <experiment> [options]
    python scripts/04_extend.py --list

Experiments and their modules are listed in ``project.extension.EXPERIMENTS``; each module's
``main(argv)`` parses its own options (``python scripts/04_extend.py <experiment> --help``).
Settings are read from ``configs/config.yaml`` (``extension:``), outputs are written to
``results/extension/<experiment>/``.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src"))

from project.extension import EXPERIMENTS  # after the sys.path line above


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help", "--list"):
        print(__doc__)
        for name, module in EXPERIMENTS.items():
            print(f"  {name:<8} {module}")
        return 0
    name, rest = argv[0], argv[1:]
    if name not in EXPERIMENTS:
        print(f"unknown experiment {name!r}; known: {', '.join(EXPERIMENTS)}", file=sys.stderr)
        return 2
    try:
        module = importlib.import_module(EXPERIMENTS[name])
    except ModuleNotFoundError as exc:
        if exc.name != EXPERIMENTS[name]:
            raise
        print(f"experiment {name!r} is not implemented yet ({EXPERIMENTS[name]})", file=sys.stderr)
        return 2
    return int(module.main(rest) or 0)


if __name__ == "__main__":
    sys.exit(main())
