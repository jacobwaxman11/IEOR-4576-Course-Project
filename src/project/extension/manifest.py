"""Artifact manifests: what a cached artifact was built from, so a stale one is rebuilt.

A manifest is a small JSON file kept beside an artifact (a cache directory, a results table).
It records a schema version, the artifact's ``kind`` and one digest per named *part*:

* a configuration block (``ext_config("costs")``);
* a selection or simulate specification (factory and parameters);
* the code that builds the artifact (:func:`code_identity` of the modules it imports);
* the input files (:func:`files_identity`) and any upstream manifest;

plus one digest over all of them.  A reader builds the manifest it would write today with
:func:`build` and compares it with the stored one (:func:`is_current`, :func:`differences`):
the artifact is reused only when the two agree, and is rebuilt otherwise.

Digests are sha256 over a canonical JSON form: sorted keys, no whitespace, tuples as lists,
numpy and pandas scalars as Python numbers, timestamps as ISO strings, and paths as POSIX
strings relative to the checkout when they are inside it.  The same parts therefore give the
same digest in every process, on every host and in every checkout.

Code is identified by the sha256 of the named modules' source files, not by the git commit:
an uncommitted edit counts, and a commit that does not touch those files invalidates nothing.
Code a manifest does not name is not tracked.  :func:`force_rebuild` (``GGR_FORCE_REBUILD=1``)
is the explicit rebuild path for such a change.

A file is identified by its size and its content: the sha256 of the whole file when it is at
most :data:`CONTENT_HASH_LIMIT` bytes, otherwise of its first and last :data:`EDGE_BYTES`
(``mode: "edges"``).  A parquet file keeps its schema and per-column statistics in a footer
at its end, so a changed table almost always changes its last bytes, and the identity costs
milliseconds rather than a full read of a multi-GB panel.  Identities are memoised per
process on ``(path, size, mtime_ns)``.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import importlib.util
import json
import math
import os
from collections.abc import Iterable, Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from project.paths import ROOT

#: Bump when the manifest layout itself changes; every stored manifest then counts as stale.
SCHEMA_VERSION = 1
#: Files up to this size are hashed whole; larger ones by their first and last bytes.
CONTENT_HASH_LIMIT = 64 * 1024 * 1024
#: Bytes read from each end of a file above :data:`CONTENT_HASH_LIMIT`.
EDGE_BYTES = 1024 * 1024
#: The environment switch that makes every manifest check fail, forcing a rebuild.
FORCE_ENV = "GGR_FORCE_REBUILD"


# --------------------------------------------------------------------------------------
# Canonical form and digests
# --------------------------------------------------------------------------------------
def _display_path(path: Path) -> str:
    """A path as POSIX text, relative to the checkout when it is inside it."""
    resolved = Path(path).resolve()
    try:
        return resolved.relative_to(Path(ROOT).resolve()).as_posix()
    except ValueError:
        return resolved.as_posix()


def _plain(value: Any) -> Any:
    """``value`` as JSON-ready Python data, with one spelling per value."""
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted((_plain(item) for item in value), key=canonical)
    if isinstance(value, Path):
        return _display_path(value)
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        number = float(value)
        if math.isnan(number):
            return "NaN"
        if math.isinf(number):
            return "Infinity" if number > 0 else "-Infinity"
        if number.is_integer():
            return int(number)
        return number
    if isinstance(value, (pd.Timestamp, _dt.datetime, _dt.date)):
        return pd.Timestamp(value).isoformat()
    if isinstance(value, np.ndarray):
        return _plain(value.tolist())
    if value is None or isinstance(value, str):
        return value
    raise TypeError(f"cannot put a {type(value).__name__} in a manifest: {value!r}")


def canonical(value: Any) -> str:
    """The canonical JSON text of ``value`` (sorted keys, no whitespace)."""
    return json.dumps(_plain(value), sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def digest(value: Any) -> str:
    """The sha256 hex digest of ``value``'s canonical form."""
    return hashlib.sha256(canonical(value).encode("ascii")).hexdigest()


# --------------------------------------------------------------------------------------
# Files and code
# --------------------------------------------------------------------------------------
@lru_cache(maxsize=4096)
def _content_digest(path: str, size: int, mtime_ns: int) -> tuple[str, str]:
    """``(mode, sha256)`` of one file; memoised on its path, size and modification time."""
    del mtime_ns  # part of the memo key only
    sha = hashlib.sha256()
    with open(path, "rb") as handle:
        if size <= CONTENT_HASH_LIMIT:
            for block in iter(lambda: handle.read(1 << 20), b""):
                sha.update(block)
            return "full", sha.hexdigest()
        sha.update(str(size).encode("ascii"))
        sha.update(handle.read(EDGE_BYTES))
        handle.seek(size - EDGE_BYTES)
        sha.update(handle.read(EDGE_BYTES))
        return "edges", sha.hexdigest()


def file_identity(path: str | Path) -> dict[str, Any]:
    """``{"path", "size", "mode", "sha256"}`` of one existing file."""
    resolved = Path(path).resolve()
    stat = resolved.stat()
    mode, sha = _content_digest(str(resolved), int(stat.st_size), int(stat.st_mtime_ns))
    return {"path": _display_path(resolved), "size": int(stat.st_size), "mode": mode,
            "sha256": sha}


def files_identity(paths: Iterable[str | Path] | str | Path, pattern: str = "*") -> list[dict]:
    """The identities of a set of files, sorted by path.

    ``paths`` is a file, a directory (every file under it matching ``pattern``, recursively)
    or an iterable of either.  A path that does not exist is recorded as ``missing``, so a
    manifest also changes when an input appears or disappears.
    """
    if isinstance(paths, (str, Path)):
        paths = [paths]
    out: list[dict] = []
    for item in paths:
        item = Path(item)
        if item.is_dir():
            out.extend(file_identity(child) for child in sorted(item.rglob(pattern))
                       if child.is_file())
        elif item.is_file():
            out.append(file_identity(item))
        else:
            out.append({"path": _display_path(item), "missing": True})
    return sorted(out, key=lambda row: row["path"])


def code_identity(modules: Iterable[str]) -> dict[str, str]:
    """``{module: sha256 of its source file}`` for each importable module name."""
    out: dict[str, str] = {}
    for name in sorted({str(module) for module in modules}):
        spec = importlib.util.find_spec(name)
        if spec is None or not spec.origin or not Path(spec.origin).is_file():
            raise ModuleNotFoundError(f"no source file for module {name!r}")
        out[name] = hashlib.sha256(Path(spec.origin).read_bytes()).hexdigest()
    return out


# --------------------------------------------------------------------------------------
# Manifests
# --------------------------------------------------------------------------------------
def build(kind: str, **parts: Any) -> dict[str, Any]:
    """The manifest of an artifact of ``kind`` built from ``parts`` (name -> any JSON-able)."""
    part_digests = {str(name): digest(value) for name, value in sorted(parts.items())}
    return {
        "schema": SCHEMA_VERSION,
        "kind": str(kind),
        "parts": part_digests,
        "digest": digest({"schema": SCHEMA_VERSION, "kind": str(kind), "parts": part_digests}),
    }


def write(path: str | Path, manifest: Mapping[str, Any]) -> Path:
    """Write ``manifest`` to ``path`` atomically (a file of this process's own, then rename)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(dict(manifest), indent=2, sort_keys=True) + "\n")
    temporary.replace(path)
    return path


def read(path: str | Path) -> dict[str, Any] | None:
    """The stored manifest at ``path``, or ``None`` when it is absent or unreadable."""
    try:
        stored = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None
    return stored if isinstance(stored, dict) else None


def differences(stored: Mapping[str, Any] | None, wanted: Mapping[str, Any]) -> list[str]:
    """What differs between a stored and a wanted manifest, as readable names.

    ``["absent"]`` when nothing is stored; ``"schema"`` or ``"kind"`` when those differ;
    otherwise the sorted names of the parts whose digests differ or that only one side has.
    An empty list means the two agree.
    """
    if stored is None:
        return ["absent"]
    if stored.get("schema") != wanted.get("schema"):
        return ["schema"]
    if stored.get("kind") != wanted.get("kind"):
        return ["kind"]
    left = stored.get("parts") or {}
    right = wanted.get("parts") or {}
    return sorted(name for name in set(left) | set(right) if left.get(name) != right.get(name))


def force_rebuild() -> bool:
    """True when ``GGR_FORCE_REBUILD`` asks for every manifest check to fail."""
    return os.environ.get(FORCE_ENV, "").strip().lower() in {"1", "true", "yes"}


def is_current(path: str | Path, wanted: Mapping[str, Any]) -> bool:
    """True when the manifest at ``path`` equals ``wanted`` and no rebuild is forced."""
    if force_rebuild():
        return False
    stored = read(path)
    return stored is not None and stored.get("digest") == wanted.get("digest") \
        and not differences(stored, wanted)
