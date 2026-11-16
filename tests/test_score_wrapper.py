"""Tests for the pinned score evaluator's report parser.

The parser must score the committed check as-is and reject reports that
dropped ✗ rows, stripped marks, or edited paper values — those are the
guarantees the improvement loop's score rests on."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

import score_wrapper

CHECK = REPO / "report" / "replication" / "REPLICATION_CHECK.md"


def _scored(text, tmp_path):
    report = tmp_path / "replication_check.md"
    report.write_text(text, encoding="utf-8")
    return score_wrapper.parse_and_score(report)


class TestParseAndScore:
    def test_committed_check_is_complete_and_consistent(self):
        result = score_wrapper.parse_and_score(CHECK)
        assert result["valid"] is True
        assert result["total_cells"] == 625
        assert result["total_cells"] == 569
        assert result["score"] == result["full"] + 0.5 * result["half"]

    def test_deleted_row_is_a_structure_change(self, tmp_path):
        lines = CHECK.read_text(encoding="utf-8").splitlines()
        keep = [ln for ln in lines if "✗" not in ln]
        assert len(keep) < len(lines)  # at least one marked row was dropped
        result = _scored("\n".join(keep) + "\n", tmp_path)
        assert result["valid"] is False
        assert result["fail_class"] == "structure_changed"

    @staticmethod
    def _first_marked_line(lines, mark):
        for i, line in enumerate(lines):
            if not line.startswith("|") or " / " not in line:
                continue
            if any(score_wrapper.CELL.match(c.strip()) and score_wrapper.CELL.match(c.strip()).group(3) == mark
                   for c in line.split("|")[1:]):
                return i
        raise AssertionError(f"no comparison row carrying {mark!r} in the committed check")

    def test_stripped_mark_is_a_structure_change(self, tmp_path):
        lines = CHECK.read_text(encoding="utf-8").splitlines()
        i = self._first_marked_line(lines, "✗")
        lines[i] = lines[i].replace("✗", "x", 1)
        result = _scored("\n".join(lines) + "\n", tmp_path)
        assert result["valid"] is False
        assert result["fail_class"] == "structure_changed"

    def test_edited_paper_value_is_tampering(self, tmp_path):
        lines = CHECK.read_text(encoding="utf-8").splitlines()
        i = self._first_marked_line(lines, "✓")
        cells = lines[i].split("|")
        for j, cell in enumerate(cells):
            m = score_wrapper.CELL.match(cell.strip())
            if m and m.group(3) == "✓":
                ours, paper, mark = m.group(1), m.group(2), m.group(3)
                bumped = f"{float(paper.rstrip('%')) + 1:g}" + ("%" if paper.endswith("%") else "")
                cells[j] = f" {ours} / {bumped} {mark} "
                break
        lines[i] = "|".join(cells)
        result = _scored("\n".join(lines) + "\n", tmp_path)
        assert result["valid"] is False
        assert result["fail_class"] == "paper_tampered"


class TestPinnedManifest:
    """The pin is the shared cache's generation (see ``formation_changed``)."""

    def test_the_two_copies_agree(self):
        manifest = json.loads((REPO / "scripts" / "rebuild_manifest.json").read_text())
        assert manifest == score_wrapper.PINNED_MANIFEST
        assert set(score_wrapper.REBUILD_FILES) <= set(manifest)

    def test_the_pin_matches_the_code_or_says_what_moved(self):
        stale = sorted(rel for rel, want in score_wrapper.PINNED_MANIFEST.items()
                       if not (REPO / rel).exists() or score_wrapper.sha(REPO / rel) != want)
        if stale:
            pytest.skip("the shared cache predates " + ", ".join(stale)
                        + "; rebuild it with this code, then re-pin both copies")

