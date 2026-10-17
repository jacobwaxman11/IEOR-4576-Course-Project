"""Tests for the replication driver: output folders, cache stamp and the replication check."""

import importlib.util
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("replicate", ROOT / "scripts" / "03_replicate.py")
rep = importlib.util.module_from_spec(_spec)
sys.modules["replicate"] = rep
_spec.loader.exec_module(rep)


def test_primary_universe_writes_to_repo_result_folders():
    assert rep.tables_dir("vol_common") == ROOT / "results" / "replication" / "tables"
    assert rep.figures_dir("vol_common") == ROOT / "results" / "replication" / "figures"
    assert rep.tables_dir("vol_ns") == ROOT / "results" / "replication" / "tables" / "vol_ns"


def test_cache_stamp_refuses_mixed_normalizations(tmp_path, monkeypatch):
    monkeypatch.setattr(rep, "cohort_dir", lambda universe: tmp_path / universe / "cohorts")
    rep.check_cache_normalization("u", continued=True, rebuild=False)
    meta = tmp_path / "u" / "cohorts" / "cache_meta.json"
    assert json.loads(meta.read_text()) == {"normalization": "continued"}
    rep.check_cache_normalization("u", continued=True, rebuild=False)
    with pytest.raises(SystemExit, match="continued normalization"):
        rep.check_cache_normalization("u", continued=False, rebuild=False)
    rep.check_cache_normalization("u", continued=False, rebuild=True)
    assert json.loads(meta.read_text()) == {"normalization": "rebased"}


@pytest.mark.parametrize(
    "ours, paper, mark",
    [(1.05, 1.0, "✓"), (0.91, 1.0, "✓"), (1.2, 1.0, "~"), (0.7, 1.0, "✗"), (-1.0, 1.0, "✗"),
     (float("nan"), 1.0, ""), (1.0, 0.0, "")],
)
def test_marks_use_relative_gap(ours, paper, mark):
    assert rep._mark(ours, paper) == mark


def _figure1_json(fig_dir: Path, trades, levels=(1.1006, 1.106), rank=4) -> None:
    fig_dir.mkdir(parents=True, exist_ok=True)
    info = {"rank": rank, "sigma": 0.02, "start_levels": list(levels), "trades": trades,
            "png": "results/replication/figures/figure1.png"}
    (fig_dir / "figure1.json").write_text(json.dumps(info))


def test_check_reports_figure1_reproduced_within_tolerance(tmp_path):
    trades = [[8, 35], [46, 56], [76, 83], [85, 99], [108, 125]]
    _figure1_json(tmp_path / "fig", trades)
    (tmp_path / "tab").mkdir()
    text = rep.write_replication_check(tmp_path / "tab", tmp_path / "fig", "vol_common").read_text()
    assert "Figure 1: reproduced" in text
    assert "| pair formed (rank) | 4 | top 5 | ✓ |" in text


def test_check_flags_figure1_with_a_missing_trade(tmp_path):
    _figure1_json(tmp_path / "fig", [[8, 35], [46, 56], [76, 83], [85, 99]])
    (tmp_path / "tab").mkdir()
    text = rep.write_replication_check(tmp_path / "tab", tmp_path / "fig", "vol_common").read_text()
    assert "Figure 1: not reproduced" in text


def test_check_scores_table1_cells_against_the_paper(tmp_path):
    out = tmp_path / "tab"
    out.mkdir()
    cols, data = [], {}
    for panel in ("A", "B"):
        for p in rep.PORTFOLIOS:
            cols.append((panel, p))
            data[(panel, p)] = dict(rep.PAPER_TABLE1[panel][p])
    table = pd.DataFrame(data)
    table.columns = pd.MultiIndex.from_tuples(cols, names=["panel", "portfolio"])
    table.loc["mean", ("A", "top5")] *= 2.0
    table.to_csv(out / "table1.csv")
    text = rep.write_replication_check(out, tmp_path / "fig", "vol_common").read_text()
    n = 2 * len(rep.PORTFOLIOS) * len(rep.PAPER_TABLE1["A"]["top5"])
    assert f"Table 1: Cells: {n}; ✓ {n - 1} (within 10%), ~ 0 (within 25%), ✗ 1." in text
    assert "Figure 1 (Kennecott vs Uniroyal" in text and "Not run" in text
