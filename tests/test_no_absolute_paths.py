"""No tracked source file may carry an absolute home path.

The checkout has to run on any machine, so no default may name one user's home
directory: elsewhere that is a permission error, or a silent read of the wrong
tree.  Environment overrides are the supported way to point the code at a shared
tree (see ``src/project/paths.py``); the defaults are repo-relative.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
#: Assembled from pieces so this file does not itself contain the banned text.
FORBIDDEN = ("/" + "home/", "/" + "Users/")
#: The file kinds the layout rules apply to; ``Makefile`` is matched by name.
SUFFIXES = (".py", ".yaml", ".toml")


def tracked_sources() -> list[Path]:
    """Every tracked source file the rule covers, as paths under this checkout."""
    listed = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True,
    ).stdout.decode()
    names = [name for name in listed.split("\0") if name]
    return [ROOT / name for name in names
            if name.endswith(SUFFIXES) or Path(name).name == "Makefile"]


def test_no_tracked_source_has_an_absolute_home_path():
    offenders = []
    for path in tracked_sources():
        text = path.read_text(encoding="utf-8", errors="replace")
        for number, line in enumerate(text.splitlines(), start=1):
            if any(pattern in line for pattern in FORBIDDEN):
                offenders.append(f"{path.relative_to(ROOT)}:{number}: {line.strip()}")
    assert not offenders, (
        "tracked sources name an absolute home path; use a repo-relative default "
        "or an environment override:\n" + "\n".join(offenders)
    )
