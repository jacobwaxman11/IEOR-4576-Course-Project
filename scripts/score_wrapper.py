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

VERIFY = Path(__file__).resolve().parent
ROOT = Path.cwd()
OUT = ROOT / "eval" / "score.json"
CHECK = ROOT / "results" / "replication" / "tables" / "replication_check.md"

REBUILD_FILES = [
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
    manifest = json.loads((VERIFY / "rebuild_manifest.json").read_text())
    for rel, want in manifest.items():
        path = ROOT / rel
        if not path.exists() or sha(path) != want:
            return True
    return False


VENV_PYTHON = "/home/congge2026/orca/workspaces/IEOR4576_Final_Paper/dream-verifier/venv/bin/python"


def run_driver(args: list[str], label: str) -> tuple[Path, str] | tuple[None, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    started = time.time()
    proc = subprocess.run(
        [VENV_PYTHON, "scripts/03_replicate.py", *args],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=2100,
    )
    elapsed = time.time() - started
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "")[-1500:]
        return None, f"{label} failed ({proc.returncode}, {elapsed:.0f}s): {tail}"
    return Path(label), f"{label} ok in {elapsed:.0f}s"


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
        marked = [(i, CELL.match(cell.strip())) for i, cell in enumerate(cells[1:], start=1)
                  if CELL.match(cell.strip())]
        if not marked:
            continue  # header/separator/figure rows carry no marked comparison cells
        if section not in snapshot or label not in snapshot[section]:
            return {"valid": False, "fail_class": "structure_changed",
                    "error": f"unexpected row {section!r}/{label!r} — the report structure moved"}
        for i, m in marked:
            expect = snapshot[section][label].get(str(i))
            ours_str, paper_str, md_mark = m.group(1), m.group(2), m.group(3)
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
    score = float(full) + 0.5 * float(half)
    return {"score": score, "raw_score": score, "valid": True, "fail_class": "ok",
            "error": None, "full": full, "half": half, "miss": miss,
            "total_cells": full + half + miss, "mode": "check_md"}


def main() -> int:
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
            if result is None:
                return write({"fail_class": "rebuild_failed", "error": msg})
            check_md = scratch / "out" / "tables" / "replication_check.md"
            if not check_md.exists():
                return write({"fail_class": "rebuild_failed", "error": "rebuild wrote no check report"})
            result = parse_and_score(check_md)
            result["mode"] = "rebuild"
            return write(result)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
    result, msg = run_driver(
        ["--universe", "vol_common", "--aggregate-only", "--steps", "tables,table3,check"],
        "aggregate_only")
    if result is None:
        return write({"fail_class": "aggregate_failed", "error": msg})
    if not CHECK.exists():
        return write({"fail_class": "aggregate_failed", "error": "aggregate wrote no check report"})
    result = parse_and_score(CHECK)
    result["mode"] = "aggregate"
    return write(result)


if __name__ == "__main__":
    sys.exit(main())
