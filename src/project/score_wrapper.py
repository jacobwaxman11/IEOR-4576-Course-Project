"""Pinned evaluator for the GGR replication-score campaign.

Invoked from a candidate workspace copy (cwd) as

    <pinned-venv-python> scripts/score_wrapper.py

It regenerates Tables 1-3 and the replication check from the candidate's code,
then scores the check report against the frozen paper values in
paper_cells.json, recomputing every mark itself so edited report writers,
mark thresholds or paper constants cannot move the score.

Two measurement tiers:
- aggregation tier (fast, ~10 s): `03_replicate.py --aggregate-only` reads the
  pinned cohort cache through the workspace's data symlinks; used when none of
  the formation/engine files (rebuild_manifest.json) changed;
- rebuild tier (~1-5 min): a full 474-cohort rebuild into a private scratch
  cache (--cache-root/--out-root), used when formation/engine code changed, so
  the shared cache is never touched by a candidate.

Output: eval/score.json in the cwd, fields score / valid / fail_class / error.
The metric is the weighted matching cells of the replication check
(within 10% of the paper = 1.0, within 25% = 0.5, further = 0), identical to
tests/test_replication_conformance.py and scripts/replication_score.py.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path.cwd()
VERIFY = ROOT / "scripts"
OUT = ROOT / "eval" / "score.json"
CHECK = ROOT / "results" / "replication" / "tables" / "replication_check.md"
VENV_PYTHON = os.environ.get("GGR_VENV_PYTHON") or sys.executable

REBUILD_FILES = [
    "src/project/evaluation.py",
    "src/project/models.py",
    "src/project/features.py",
    "src/project/sectors.py",
    "src/project/data.py",
    "src/project/paths.py",
]
CELL = re.compile(r"^\s*(.+?)\s+/\s+(-?[0-9.]+(?:e[+-]?[0-9]+)?%?)\s+(✓|~|✗)\s*$")
POINTS = {"✓": 1.0, "~": 0.5, "✗": 0.0}


def write(fields: dict) -> int:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    payload = {"score": 0.0, "raw_score": None, "valid": False,
               "fail_class": "evaluator_error", "error": None}
    payload.update(fields)
    OUT.write_text(json.dumps(payload, indent=2) + "\n")
    print(json.dumps({k: payload[k] for k in ("score", "valid", "fail_class", "error")}))
    return 0 if payload["valid"] else 1


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def formation_changed() -> bool:
    """True when formation/engine code no longer matches the pinned cache.

    The workspace copy of ``rebuild_manifest.json`` is itself checked against
    ``PINNED_MANIFEST`` below: refreshing the manifest to match edited code
    (instead of rebuilding the shared cache) downgrades to the aggregate tier
    and would leave the formation change unscored, so a touched manifest
    counts as changed.  After a deliberate formation change, update the
    manifest AND ``PINNED_MANIFEST`` here together.

    The pin records the code that produced the shipped check from a full cohort
    cache: the code that built the cache, and the driver that aggregated it when
    a reporting-only change re-ran ``--aggregate-only`` over a cache whose stamp
    it accepts. It is not the code at HEAD. Re-pin only after that run: until
    then a stale pin is the correct state, and it sends every evaluation to the
    rebuild tier instead of scoring a cache the engine did not produce.
    ``tests/test_score_wrapper.py`` keeps the two copies equal and
    names the files that have moved since the cache was built.
    """
    manifest = json.loads((VERIFY / "rebuild_manifest.json").read_text())
    if manifest != PINNED_MANIFEST:
        return True
    for rel, want in manifest.items():
        path = ROOT / rel
        if not path.exists() or sha(path) != want:
            return True
    return False


#: Wrapper-side copy of the pinned formation/engine hashes, kept equal to
#: ``rebuild_manifest.json`` by ``tests/test_score_wrapper.py``. It guards against
#: a manifest refreshed without a rebuild only when the wrapper itself is run from
#: a pinned copy; copies made before this pin existed, or before the cell set grew
#: (``paper_cells.json``), reject later checks as ``structure_changed`` and must be
#: refreshed with the release they grade.
PINNED_MANIFEST = {
    'scripts/03_replicate.py': '1aaae46e67df0314df1cecef4c4fbd69d190bd90de4250accaaaf72c3daed768',
    'src/project/__init__.py': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
    'src/project/data.py': 'c2655607910becd95bba558d2c37845d57e471d23dc32cc1c051e0aea3d4f775',
    'src/project/evaluation.py': 'a391034a4bcea4c254cf4c692695343304a0eb50fb17e6057d09d70d1cd26310',
    'src/project/features.py': 'ffc404f748e093820f841d1c38d666992559bcff0f33134e34b23914d438223a',
    'src/project/models.py': '463a15fd819ef62e3350e04fbfd3d761525aece28f1cf9a2f1b6144587a6b25c',
    'src/project/paths.py': '4461b6b6de941cf47189f5804b8617de49107c1ce28677a2eb3bacf992fa920a',
    'src/project/plotting.py': 'd994d58e2b7a83b6ae230c1c8bcffd0d9cb7853fb80ae16fbd698a571ed869c3',
    'src/project/sectors.py': 'cb8b978d79cba815fae1e21df9cee520a97ace5dd36aebdc873a9b3e83527e86',
    'src/project/table7.py': 'ca760f628fc6efe3acc58fb6c9237e940bff7278b4e6a669610cb10e3e3e14e8',
}




def run_driver(args: list[str], label: str) -> tuple[bool, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    started = time.time()
    proc = subprocess.run(
        [VENV_PYTHON, "scripts/03_replicate.py", *args],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=2100, check=False,
    )
    elapsed = time.time() - started
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "")[-1500:]
        return False, f"{label} failed ({proc.returncode}, {elapsed:.0f}s): {tail}"
    return True, f"{label} ok in {elapsed:.0f}s"


def parse_and_score(check_md: Path) -> dict:
    """Count the check report's own marks (the official metric), after verifying
    every paper value against the frozen snapshot and the structure against it.
    The driver is outside the editable scope, so its mark thresholds are fixed;
    a changed paper column or moved table shape invalidates the reading."""
    snapshot = json.loads((VERIFY / "paper_cells.json").read_text())
    full = half = miss = 0
    seen = {}

    section = None
    for line in check_md.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
            continue
        if section is None or not line.startswith("|") or " / " not in line:
            continue
        cells = line.strip().strip("|").split("|")
        label = cells[0].strip()
        marked = []
        for i, cell in enumerate(cells[1:], start=1):
            m = CELL.match(cell.strip())
            if m:
                marked.append((i, m))
        if not marked:
            continue  # header/separator/figure rows carry no marked comparison cells
        if section not in snapshot or label not in snapshot[section]:
            return {"valid": False, "fail_class": "structure_changed",
                    "error": f"unexpected row {section!r}/{label!r} — the report structure moved"}
        for i, m in marked:
            expect = snapshot[section][label].get(str(i))
            _ours_str, paper_str, md_mark = m.group(1), m.group(2), m.group(3)
            if expect is None:
                return {"valid": False, "fail_class": "structure_changed",
                        "error": f"unexpected marked cell {section!r}/{label!r}[{i}]"}
            if paper_str.endswith("%") != expect["pct"] or \
                    abs(float(paper_str.rstrip("%")) - expect["paper"]) > 5e-9 * max(1.0, abs(expect["paper"])):
                return {"valid": False, "fail_class": "paper_tampered",
                        "error": f"paper value changed at {section!r}/{label!r}[{i}]: "
                                 f"{paper_str} vs frozen {expect['paper']}{('%' if expect['pct'] else '')}"}
            seen[f"{section}/{label}[{i}]"] = md_mark
            if md_mark == "✓":
                full += 1
            elif md_mark == "~":
                half += 1
            else:
                miss += 1
    # Completeness: every expected comparison cell must carry a mark.  Deleting
    # ✗ rows (or stripping marks) would otherwise inflate the score, so a
    # missing cell is a structure change, not a valid reading.
    expected = {f"{section}/{label}[{i}]"
                for section, labels in snapshot.items()
                for label, cells in labels.items() for i in cells}
    missing = sorted(expected - set(seen))
    if missing:
        return {"valid": False, "fail_class": "structure_changed",
                "error": f"{len(missing)} comparison cell(s) missing from the report, "
                         f"e.g. {missing[0]} — rows were deleted or marks stripped"}
    score = float(full) + 0.5 * float(half)
    return {"score": score, "raw_score": score, "valid": True, "fail_class": "ok",
            "error": None, "full": full, "half": half, "miss": miss,
            "total_cells": full + half + miss, "mode": "check_md"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.parse_args(argv)
    if not (ROOT / "scripts" / "03_replicate.py").exists():
        return write({"fail_class": "no_workspace", "error": f"no driver at {ROOT}"})
    if formation_changed():
        scratch = Path(tempfile.mkdtemp(prefix="dream-replicate-"))
        try:
            args = ["--universe", "vol_common", "--start", "1963-07", "--end", "2002-12",
                    "--wait", "0,1", "--workers", "12",
                    "--cache-root", str(scratch / "cache"),
                    "--out-root", str(scratch / "out"),
                    "--steps", "tables,table3,check"]
            result, msg = run_driver(args, "full_rebuild")
            if not result:
                return write({"fail_class": "rebuild_failed", "error": msg})
            check_md = scratch / "out" / "tables" / "replication_check.md"
            if not check_md.exists():
                return write({"fail_class": "rebuild_failed", "error": "rebuild wrote no check report"})
            result = parse_and_score(check_md)
            result["mode"] = "rebuild"
            return write(result)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
    # Never score a stale report: drop any earlier check before the driver runs.
    CHECK.unlink(missing_ok=True)
    result, msg = run_driver(
        ["--universe", "vol_common", "--aggregate-only", "--steps", "tables,table3,check"],
        "aggregate_only")
    if not result:
        return write({"fail_class": "aggregate_failed", "error": msg})
    if not CHECK.exists():
        return write({"fail_class": "aggregate_failed", "error": "aggregate wrote no check report"})
    result = parse_and_score(CHECK)
    result["mode"] = "aggregate"
    return write(result)

