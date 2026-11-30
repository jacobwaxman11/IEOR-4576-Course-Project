"""The SIC map path: one location in the checkout, and a missing file is an error.

``industry_map_path`` used to fall back to a shared folder outside the checkout, and to
replace a missing configured path with that fallback silently.  Both are gone:
``default_siccodes_path()`` names ``data/raw/french/Siccodes49.zip`` (committed since
PR #111, so no fallback is needed) and every resolver raises ``FileNotFoundError``
naming the path it could not find, whether that path was configured or the default.
"""

from __future__ import annotations

import re

import pytest

from project.extension import selection
from project.paths import ROOT

#: The committed map, resolved through ``project.paths`` like every other data path.
COMMITTED = ROOT / "data" / "raw" / "french" / "Siccodes49.zip"


def test_the_committed_default_exists() -> None:
    """The map ships in the checkout, so the default needs no fallback."""
    assert selection.default_siccodes_path() == COMMITTED
    assert COMMITTED.is_file()


def test_a_relative_configured_path_resolves_under_root() -> None:
    """``configs/config.yaml`` names the map relative to the checkout, not the cwd."""
    path = selection.industry_map_path("data/raw/french/Siccodes49.zip")
    assert path == COMMITTED
    assert path.is_file()


def test_a_missing_configured_path_raises_naming_it(tmp_path) -> None:
    """A typo in the config is an error, never a quiet switch to another map."""
    missing = tmp_path / "no_such_siccodes.zip"
    with pytest.raises(FileNotFoundError, match=re.escape(str(missing))):
        selection.industry_map_path(missing)


def test_a_missing_relative_configured_path_names_the_resolved_path() -> None:
    """The error names the path the resolver actually looked for, under ``ROOT``."""
    relative = "data/raw/french/does_not_exist.zip"
    with pytest.raises(FileNotFoundError, match=re.escape(str(ROOT / relative))):
        selection.industry_map_path(relative)


def test_a_missing_default_raises_instead_of_falling_back(monkeypatch, tmp_path) -> None:
    """With the default missing, the resolver and the reader raise; nothing substitutes.

    ``default_siccodes_path()`` only names the location, so it returns the patched
    path rather than raising; the functions that open the file are what raise.
    """
    missing = tmp_path / "Siccodes49.zip"
    monkeypatch.setattr(selection, "DEFAULT_SICCODES", missing)
    assert selection.default_siccodes_path() == missing
    with pytest.raises(FileNotFoundError, match=re.escape(str(missing))):
        selection.industry_map_path()
    with pytest.raises(FileNotFoundError, match=re.escape(str(missing))):
        selection.parse_siccodes49()


def test_the_reader_raises_on_a_missing_map(tmp_path) -> None:
    """A path handed straight to the reader fails the same way."""
    missing = tmp_path / "Siccodes49.zip"
    with pytest.raises(FileNotFoundError, match=re.escape(str(missing))):
        selection.parse_siccodes49(missing)
    with pytest.raises(FileNotFoundError, match=re.escape(str(missing))):
        selection.industry_codes(missing)
