"""The paper's claims, one module per report: the logic behind ``scripts/claims``.

Every ``scripts/claims/<name>.py`` is a thin entry point over the module of the
same name here, so the claim machinery is importable, testable and covered by
the package's tests instead of living in a script.

The paper targets (``*_paper.json``) and the Table 6 report template are data,
not code: they live in ``project/claims/data/`` and are read through
:func:`data_path` with :mod:`importlib.resources`, so a module never builds a
path out of ``__file__``. Repository-wide paths come from :mod:`project.paths`.
"""

from __future__ import annotations

from importlib.resources import files
from importlib.resources.abc import Traversable

#: The package holding the non-code files: paper targets and the T6 template.
DATA_DIR = "data"


def data_path(name: str) -> Traversable:
    """One file of ``project/claims/data``, resolved through the package."""
    return files(__name__).joinpath(DATA_DIR).joinpath(name)
