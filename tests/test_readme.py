"""The README's documentation contract.

Four properties are pinned here:

- every relative link and committed path in ``README.md`` exists;
- the team section names the four human contributors, their UNIs and public handles;
- every generated block names a source file that a script in the results map
  produces;
- no result-like number appears outside a generated block.

The generated outputs (``eval/``, ``results/``) are git-ignored build products,
so their existence checks skip on a fresh clone; run ``make benchmark``, the E1
and gate commands first to exercise them.
"""

from __future__ import annotations

import fnmatch
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"

GENERATED_BLOCKS = {
    "score", "replication", "e1", "gate", "costs", "breakeven", "e2", "e3", "e4", "e5",
    "answer", "vintage",
}

LINK = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
CODE = re.compile(r"`([^`\n]+)`")
GENERATED = re.compile(
    r"<!-- generated:(?P<name>[\w-]+) -->\n(?P<body>.*?)\n<!-- /generated:(?P=name) -->",
    re.DOTALL,
)
COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
RESULTS_MAP = re.compile(r"^## Results map\n(?P<body>.*?)(?=^## )", re.DOTALL | re.MULTILINE)
TEAM = [
    ("Jared Cohen", "jc6640", "JaredECohen"),
    ("Jacob Waxman", "jw4844", "jacobwaxman11"),
    ("Eiko Reisz", "er3365", "Tefryn"),
    ("Hao Wang", "hw3150", "hw3150cu"),
]
#: Paths a checkout builds locally and never commits (see .gitignore).
GENERATED_PREFIXES = (
    "results/",
    "eval/",
    "data/processed/",
    "data/interim/",
    "data/raw/wrds_api",
    "data/raw/public",
    ".private/",
)
#: Root files whose bare name is a path even without a slash.
ROOT_FILES = {"README.md", "Makefile", "pyproject.toml", "conftest.py"}
PATH_SUFFIXES = {
    ".md", ".py", ".csv", ".json", ".parquet", ".png", ".yaml", ".yml",
    ".toml", ".zip", ".xls", ".xlsx", ".txt", ".pdf",
}
COMMAND_WORDS = {"make", "python", "pip", "git", "source", "export", "pytest", "cd"}


def _text() -> str:
    return README.read_text(encoding="utf-8")


def _relative_links(text: str) -> list[str]:
    links = []
    for target in LINK.findall(text):
        target = target.strip()
        if target.startswith(("http://", "https://", "mailto:", "#")):
            continue
        target = target.split("#", 1)[0]
        if target:
            links.append(target)
    return links


def _looks_like_path(span: str) -> bool:
    span = span.strip()
    if not span or " " in span:
        return False
    if span.startswith(("~", "$", "/", "-", "http://", "https://")):
        return False
    if any(mark in span for mark in "<>*"):
        return False
    if re.fullmatch(r"[A-Z][A-Z0-9_]+", span):
        return False
    first = span.split("/", 1)[0]
    if first in COMMAND_WORDS:
        return False
    return "/" in span or span in ROOT_FILES or Path(span).suffix in PATH_SUFFIXES


def _code_paths(text: str) -> list[str]:
    # Link labels and targets are checked by ``test_relative_links_exist``; a label
    # such as `GAPS.md` is relative to the page it links, not to the repository root.
    text = re.sub(r"\[[^\]]*\]\([^)]+\)", " ", text)
    return [span for span in CODE.findall(text) if _looks_like_path(span)]


def _is_generated(path: str) -> bool:
    return path.startswith(GENERATED_PREFIXES)


def test_relative_links_exist() -> None:
    missing = [link for link in _relative_links(_text()) if not (ROOT / link).exists()]
    assert not missing, f"README links to missing paths: {missing}"


def test_committed_paths_exist() -> None:
    missing = [path for path in _code_paths(_text())
               if not (ROOT / path).exists() and not _is_generated(path)]
    assert not missing, f"README names missing repository paths: {missing}"


def test_team_names_and_public_handles() -> None:
    rows = re.findall(
        r"^\| ([^|]+?) \| `([a-z]{2,4}\d{3,5})` \| `([A-Za-z0-9-]+)` \|$",
        _text(), re.MULTILINE,
    )
    assert rows == TEAM
    assert "[Name" not in _text() and "[UNI" not in _text()


def test_generated_blocks_name_results_map_sources() -> None:
    text = _text()
    section = RESULTS_MAP.search(text)
    assert section, "README has no '## Results map' section"
    map_paths = {span.strip() for span in CODE.findall(section.group("body"))
                 if span.strip().startswith(("results/", "eval/"))}
    assert map_paths, "the results map names no results/ or eval/ output"

    blocks = GENERATED.findall(text)
    assert {name for name, _ in blocks} == GENERATED_BLOCKS
    for name, body in blocks:
        sources = [span.strip() for span in CODE.findall(body)
                   if span.strip().startswith(("results/", "eval/"))]
        assert sources, f"generated block {name!r} names no source file"
        for source in sources:
            assert any(fnmatch.fnmatch(source, pattern) for pattern in map_paths), (
                f"generated block {name!r} names {source!r}, which no results-map script produces")


#: Numbers that are not results: versions, sizes, run times, years, the paper's
#: citation, exhibit labels, the course number and the team placeholders.
_ALLOWED_PATTERNS = (
            r"IEOR[\s-]+E?4576",
            r"Python\s+>?=?\s*\d+\.\d+(?:\.\d+)?",
            r"\b\d+(?:\.\d+)?\s?(?:GB|MB|GiB)\b",
            r"\b\d+\s?h(?:\s+\d+\s?min)?\b",
            r"\b\d+\s?min\s+\d+\s?s\b",
            r"\b\d+(?:\.\d+)?\s?(?:s|min)\b",
            r"\b(?:19|20)\d{2}-(?:19|20)\d{2}\b",
            r"\b(?:19|20)\d{2}-\d{2}-\d{2}\b",
            r"\b(?:19|20)\d{2}-\d{2}\b",
            r"\b(?:19|20)\d{2}\b",
            r"\b\d+\(\d+\)",
            r"\b\d{3,4}-\d{3,4}\b",
            (
                r"\b(?:Tables?|Figures?)\s+\d+[A-Z]?"
                r"(?:(?:\s*[-,]\s*|\s+and\s+)\d+[A-Z]?)*"
            ),
            r"\bE[1-5]\b",
            r"\bS[0-3]\b",
            r"\bFF5\b",
            r"\b2x3\b",
            r"\btop[- ]?(?:5|20)\b",
            r"\b101-120\b",
            r"\[(?:Name|UNI)\s+\d\]",
)
ALLOWED_NUMBER = re.compile("|".join(_ALLOWED_PATTERNS))


def test_no_result_numbers_outside_generated_blocks() -> None:
    text = GENERATED.sub("", _text())
    text = COMMENT.sub("", text)
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)  # fenced commands and tree
    text = CODE.sub(" ", text)
    for line in text.splitlines():
        line = re.sub(r"^\s*\d+\.\s+", "", line)  # markdown ordered-list marker
        residue = ALLOWED_NUMBER.sub(" ", line)
        found = re.findall(r"\d[\d.,%]*", residue)
        assert not found, (
            f"result-like number(s) {found} outside a generated block: {line.strip()!r}"
        )


def test_generated_blocks_are_current() -> None:
    required = [
        ROOT / "eval" / "score.json",
        ROOT / "results" / "replication" / "tables" / "table1.csv",
        ROOT / "results" / "replication" / "tables" / "replication_check.md",
        ROOT / "results" / "extension" / "e1" / "tables" / "table1_side_by_side.csv",
        ROOT / "results" / "extension" / "gate" / "tables" / "replication_gate.csv",
        ROOT / "results" / "extension" / "compare" / "tables" / "master.csv",
        ROOT / "results" / "extension" / "compare" / "tables" / "answer.md",
        ROOT / "results" / "extension" / "compare" / "tables" / "breakeven.csv",
        ROOT / "results" / "extension" / "e3" / "tables" / "selection.json",
        ROOT / "results" / "extension" / "e3" / "tables" / "difference_vs_distance.csv",
        ROOT / "results" / "extension" / "e3" / "tables" / "summary_by_split.csv",
        ROOT / "results" / "extension" / "e3" / "tables" / "rank_ic.csv",
        ROOT / "results" / "extension" / "e4" / "tables" / "selection.json",
        ROOT / "results" / "extension" / "e4" / "tables" / "unstable_trades.csv",
        ROOT / "results" / "extension" / "e5" / "tables" / "choice_frequencies.csv",
        ROOT / "results" / "extension" / "e5" / "tables" / "comparison_vs_fixed.csv",
    ]
    missing = [str(path.relative_to(ROOT)) for path in required if not path.exists()]
    if missing:
        pytest.skip(f"pipeline outputs absent ({', '.join(missing)}); run the reproduce steps")
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "docs_sync.py"), "--readme", "--check"],
        cwd=ROOT, capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


# --------------------------------------------------------------------------------------
# The new README blocks, on small fixtures
# --------------------------------------------------------------------------------------
def _docs_sync(tmp_path: Path):
    """The script as a module, with ``ROOT`` pointed at a temporary checkout."""
    spec = importlib.util.spec_from_file_location(
        "docs_sync_readme_test", ROOT / "scripts" / "docs_sync.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    module.ROOT = tmp_path
    return module


def _write_csv(path: Path, rows: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(path, index=False)
    return path


def _gate_rows(alpha: float, tstat: float, scenario: str = "S1") -> list[dict]:
    return [
        {"portfolio": "top20", "scenario": scenario, "factor_set": "replication_current",
         "coverage": "full", "sample": "full", "period": "1963-07..2002-12",
         "alpha": alpha, "alpha_t": tstat},
        {"portfolio": "top20", "scenario": scenario, "factor_set": "replication_current",
         "coverage": "full", "sample": "subperiod", "period": "1963-07..1988-12",
         "alpha": alpha, "alpha_t": tstat},
        {"portfolio": "top20", "scenario": scenario, "factor_set": "replication_current",
         "coverage": "full", "sample": "subperiod", "period": "1989-01..2002-12",
         "alpha": alpha, "alpha_t": tstat},
    ]


def test_gate_block_reads_only_the_replication_table(tmp_path: Path) -> None:
    module = _docs_sync(tmp_path)
    tables = tmp_path / "results" / "extension" / "gate" / "tables"
    rows = _gate_rows(0.0089, 8.60) + _gate_rows(0.5000, 9.00, scenario="S2")
    gate = _write_csv(tables / "replication_gate.csv", rows)
    _write_csv(tables / "e1_gate.csv", _gate_rows(0.0001, 0.01))
    module.README_GATE = gate
    body = module._gate_block()
    assert "0.89% (t 8.60)" in body
    assert "50.00%" not in body
    assert "0.01% (t 0.01)" not in body
    assert "e1_gate.csv" not in body
    assert "replication_gate.csv" in body


def test_gate_block_fails_loudly_without_s1_rows(tmp_path: Path) -> None:
    module = _docs_sync(tmp_path)
    tables = tmp_path / "results" / "extension" / "gate" / "tables"
    gate = _write_csv(tables / "replication_gate.csv",
                      _gate_rows(0.0089, 8.60, scenario="S2"))
    module.README_GATE = gate
    with pytest.raises(SystemExit, match="S1"):
        module._gate_block()


def _master_rows() -> list[dict]:
    rows = []
    for series, period, base in (("replication", "1963-2002", 0.01),
                                 ("e1", "2003-2026", 0.001)):
        for offset, scenario in enumerate(("S1", "S2", "S3")):
            value = base - 0.001 * offset
            rows.append({
                "series": series, "method": "-", "period": period,
                "scenario": scenario, "mean_committed": value,
                "nw_t_committed": 5.0 + offset, "mean_employed": value + 0.002,
                "nw_t_employed": 6.0 + offset,
                "gate_alpha_ff5_ind": value, "gate_t_ff5_ind": 2.0 + offset,
                "pass": scenario == "S3" and series == "e1",
            })
    return rows


def test_costs_block_names_scenarios_and_bases(tmp_path: Path) -> None:
    module = _docs_sync(tmp_path)
    master = _write_csv(tmp_path / "results" / "extension" / "compare" / "tables"
                        / "master.csv", _master_rows())
    module.MASTER = master
    body = module._costs_block()
    assert "S1" in body and "S2" in body and "S3" in body
    assert "committed" in body and "employed" in body
    assert "1.00% (t 5.00)" in body


def test_e2_block_fails_loudly_when_a_method_is_absent(tmp_path: Path) -> None:
    module = _docs_sync(tmp_path)
    rows = [row for row in _master_rows() if row["series"] == "replication"]
    rows += [
        {"series": "e2", "method": "distance", "period": period, "scenario": scenario,
         "mean_committed": 0.001, "nw_t_committed": 1.0, "mean_employed": 0.001,
         "nw_t_employed": 1.0, "gate_alpha_ff5_ind": 0.001, "gate_t_ff5_ind": 1.0,
         "pass": False}
        for period in ("validate", "test") for scenario in ("S1", "S3")
    ]
    master = _write_csv(tmp_path / "results" / "extension" / "compare" / "tables"
                        / "master.csv", rows)
    module.MASTER = master
    with pytest.raises(SystemExit, match="E2 method"):
        module._e2_block()


def test_e2_block_reads_copula_from_its_own_series(tmp_path: Path) -> None:
    module = _docs_sync(tmp_path)
    rows = []
    for method in [name for name in module.E2_METHODS if name != "copula"]:
        for period in ("validate", "test"):
            for scenario in ("S1", "S3"):
                rows.append({
                    "series": "e2", "method": method, "period": period,
                    "scenario": scenario, "mean_committed": 0.001,
                    "nw_t_committed": 1.0, "mean_employed": 0.001,
                    "nw_t_employed": 1.0, "gate_alpha_ff5_ind": 0.001,
                    "gate_t_ff5_ind": 1.0, "pass": False,
                })
    for period in ("validate", "test"):
        for scenario in ("S1", "S3"):
            rows.append({
                "series": "copula", "method": "-", "period": period,
                "scenario": scenario, "mean_committed": 0.002,
                "nw_t_committed": 2.0, "mean_employed": 0.002,
                "nw_t_employed": 2.0, "gate_alpha_ff5_ind": 0.002,
                "gate_t_ff5_ind": 2.0, "pass": False,
            })
    master = _write_csv(tmp_path / "results" / "extension" / "compare" / "tables"
                        / "master.csv", rows)
    module.MASTER = master
    body = module._e2_block()
    assert body.count("| copula |") == 1
    assert "distance" in body


def test_e3_block_reads_the_chosen_configuration(tmp_path: Path) -> None:
    module = _docs_sync(tmp_path)
    tables = tmp_path / "results" / "extension" / "e3" / "tables"
    tables.mkdir(parents=True)
    (tables / "selection.json").write_text(json.dumps({
        "chosen": {"model": "fixture_model", "config": "fixture_model__07"},
    }))
    _write_csv(tables / "difference_vs_distance.csv", [
        {"method": "fixture_model__07", "split": "test", "scenario": scenario,
         "capital": capital, "mean_diff": 0.001, "nw_t_diff": 2.0,
         "boot_ci_low": 0.0, "boot_ci_high": 0.002}
        for scenario in ("gross", "net_s3") for capital in ("committed", "employed")
    ])
    _write_csv(tables / "summary_by_split.csv", [
        {"method": method, "split": "test", "scenario": "net_s3", "capital": capital,
         "mean": 0.001, "nw_t": 1.0}
        for method in ("distance", "fixture_model__07")
        for capital in ("committed", "employed")
    ])
    _write_csv(tables / "rank_ic.csv", [
        {"method": "fixture_model__07", "split": "test", "cohorts": 10,
         "mean_ic": 0.02, "nw_t": 1.5, "hit_rate": 0.6},
    ])
    _write_csv(tables / "validate_scores.csv", [
        {"config_name": "fixture_model__07", "validate_top20_net_sharpe": 0.5,
         "chosen_model": True},
        {"config_name": "other_model__00", "validate_top20_net_sharpe": 0.4,
         "chosen_model": False},
    ])
    module.E3_SELECTION = tables / "selection.json"
    module.E3_TABLES = tables
    body = module._e3_block()
    assert "fixture_model__07" in body
    assert "exceeds the best other configuration's by 0.100" in body
    assert "mlp" not in body


def _check_text(score: float, mark: str) -> str:
    return (
        "# Check\n\n"
        f"- Score: {score} of 10 compared cells (✓ = 1, ~ = ½, ✗ = 0).\n\n"
        "## Table 1\n\n"
        "| statistic | top5 |\n"
        "|---|---|\n"
        f"| mean | 1.0 / 1.0 {mark} |\n"
    )


def test_vintage_block_lists_differing_marks(tmp_path: Path) -> None:
    module = _docs_sync(tmp_path)
    eval_path = tmp_path / "eval" / "score.json"
    eval_path.parent.mkdir(parents=True)
    eval_path.write_text(json.dumps({"score": 9.0, "total_cells": 10, "full": 8,
                                     "half": 2, "miss": 0}))
    committed = tmp_path / "report" / "replication" / "REPLICATION_CHECK.md"
    committed.parent.mkdir(parents=True)
    committed.write_text(_check_text(10.0, "✓"))
    run = tmp_path / "results" / "replication" / "tables" / "replication_check.md"
    run.parent.mkdir(parents=True)
    run.write_text(_check_text(9.0, "~"))
    module.EVAL_SCORE = eval_path
    module.COMMITTED_CHECK = committed
    module.RUN_CHECK = run
    body = module._vintage_block()
    assert "9.0 of 10" in body
    assert "1 cell carries a different mark" in body
    assert "| Table 1 | table 1 | mean | top5 | ✓ | ~ |" in body


def test_check_cells_distinguishes_two_tables_with_repeated_rows(tmp_path: Path) -> None:
    module = _docs_sync(tmp_path)
    path = tmp_path / "check.md"
    path.write_text(
        "# Check\n\n- Score: 2.0 of 2 compared cells (✓ = 1, ~ = ½, ✗ = 0).\n\n"
        "## Table 7\n\n"
        "| statistic | top5 |\n"
        "|---|---|\n"
        "| mean | 1.0 / 1.0 ✓ |\n\n"
        "### The same block with French's ST_Rev\n\n"
        "| statistic | top5 |\n"
        "|---|---|\n"
        "| mean | 2.0 / 2.0 ~ |\n"
    )
    cells = module._check_cells(path)
    assert len(cells) == 2
    assert cells[("Table 7", "table 1", "mean", "top5")] == "✓"
    assert cells[("Table 7", "The same block with French's ST_Rev", "mean", "top5")] == "~"


def test_check_cells_rejects_a_repeated_key(tmp_path: Path) -> None:
    module = _docs_sync(tmp_path)
    path = tmp_path / "check.md"
    path.write_text(
        "# Check\n\n- Score: 2.0 of 2 compared cells (✓ = 1, ~ = ½, ✗ = 0).\n\n"
        "## Table 1\n\n"
        "| statistic | top5 |\n"
        "|---|---|\n"
        "| mean | 1.0 / 1.0 ✓ |\n"
        "| mean | 2.0 / 2.0 ~ |\n"
    )
    with pytest.raises(SystemExit, match="repeats"):
        module._check_cells(path)


def test_check_cells_cover_every_marked_cell_of_the_committed_check(tmp_path: Path) -> None:
    module = _docs_sync(tmp_path)
    path = ROOT / "report" / "replication" / "REPLICATION_CHECK.md"
    text = path.read_text(encoding="utf-8")
    marked = 0
    for line in text.splitlines():
        if not line.startswith("|"):
            continue
        parts = [part.strip() for part in line.strip().strip("|").split("|")]
        marked += sum(1 for cell in parts[1:] if cell and cell[-1] in module.CHECK_MARKS)
    cells = module._check_cells(path)
    assert cells
    assert len(cells) == marked


def test_vintage_block_reproduces_the_committed_check_against_itself(tmp_path: Path) -> None:
    module = _docs_sync(tmp_path)
    committed = tmp_path / "report" / "replication" / "REPLICATION_CHECK.md"
    committed.parent.mkdir(parents=True)
    committed.write_text(
        (ROOT / "report" / "replication" / "REPLICATION_CHECK.md").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    score, total = module._check_score(committed)
    eval_path = tmp_path / "eval" / "score.json"
    eval_path.parent.mkdir(parents=True)
    eval_path.write_text(json.dumps({"score": score, "total_cells": total, "full": 0,
                                     "half": 0, "miss": 0}))
    module.EVAL_SCORE = eval_path
    module.COMMITTED_CHECK = committed
    module.RUN_CHECK = committed
    body = module._vintage_block()
    assert "reproduces the committed check" in body
    assert "cell carries a different mark" not in body


def test_vintage_block_says_when_the_run_reproduces_the_check(tmp_path: Path) -> None:
    module = _docs_sync(tmp_path)
    eval_path = tmp_path / "eval" / "score.json"
    eval_path.parent.mkdir(parents=True)
    eval_path.write_text(json.dumps({"score": 10.0, "total_cells": 10, "full": 10,
                                     "half": 0, "miss": 0}))
    committed = tmp_path / "report" / "replication" / "REPLICATION_CHECK.md"
    committed.parent.mkdir(parents=True)
    committed.write_text(_check_text(10.0, "✓"))
    run = tmp_path / "results" / "replication" / "tables" / "replication_check.md"
    run.parent.mkdir(parents=True)
    run.write_text(_check_text(10.0, "✓"))
    module.EVAL_SCORE = eval_path
    module.COMMITTED_CHECK = committed
    module.RUN_CHECK = run
    body = module._vintage_block()
    assert "reproduces the committed check" in body
    assert "| Exhibit |" not in body


def test_e4_block_reads_chosen_and_unstable_trades(tmp_path: Path) -> None:
    module = _docs_sync(tmp_path)
    e4_tables = tmp_path / "results" / "extension" / "e4" / "tables"
    e4_tables.mkdir(parents=True)
    (e4_tables / "selection.json").write_text(json.dumps({
        "chosen": {
            "config": "w60_k2_c5", "window": 60, "min_breaches": 2, "confirm_days": 5,
            "beats_monitor_off_on_train": False,
            "monitor_off_train_mean_committed": 0.0064,
            "train_mean_committed": 0.0060,
        },
    }))
    _write_csv(e4_tables / "unstable_trades.csv", [{
        "method": "w60_k2_c5", "split": "test", "wait": 1, "portfolio": "top20",
        "cohorts": 279, "total_trades": 500, "unstable_trades": 50, "share_unstable": 0.10,
        "losses_avoided_sum": 12.34, "gains_given_up_sum": 8.10,
        "net_exit_payoff_diff_sum": 4.24, "suspended_baseline_trades": 15,
        "suspended_baseline_payoff_sum": 5.00, "net_after_suspended_sum": -0.76,
    }])
    rows = []
    for series, method in (("e2", "distance"), ("e4", "w60_k2_c5")):
        for period in ("validate", "test"):
            for scenario in ("S1", "S3"):
                rows.append({
                    "series": series, "method": method, "period": period, "scenario": scenario,
                    "mean_committed": 0.001, "nw_t_committed": 1.2,
                    "mean_employed": 0.002, "nw_t_employed": 1.5,
                    "gate_alpha_ff5_ind": -0.001, "gate_t_ff5_ind": -1.1, "pass": False,
                })
    master = _write_csv(
        tmp_path / "results" / "extension" / "compare" / "tables" / "master.csv", rows
    )
    module.MASTER = master
    module.E4_TABLES = e4_tables
    module.E4_SELECTION = e4_tables / "selection.json"
    body = module._e4_block()
    assert "w60_k2_c5" in body
    assert "diagnostic" in body
    assert "10.00%" in body
    assert "12.34" in body
    assert "-0.76" in body


def test_e5_block_reads_choices_and_master(tmp_path: Path) -> None:
    module = _docs_sync(tmp_path)
    e5_tables = tmp_path / "results" / "extension" / "e5" / "tables"
    e5_tables.mkdir(parents=True)
    _write_csv(e5_tables / "choice_frequencies.csv", [
        {
            "split": "test", "regime": reg, "method": "zero_crossings",
            "cohorts": 40, "total_regime_cohorts": 70, "share": 40 / 70,
        }
        for reg in ("low_vol_up", "low_vol_down", "high_vol_up", "high_vol_down")
    ])
    _write_csv(e5_tables / "comparison_vs_fixed.csv", [
        {
            "method": "regime_choice", "comparator": "zero_crossings",
            "is_best_fixed_committed": True, "split": "test", "portfolio": "top20", "wait": 1,
            "mean_diff_committed": -0.0001, "nw_t_diff_committed": -0.90,
            "mean_diff_employed": -0.00001, "nw_t_diff_employed": -0.05,
            "net_s3_mean_diff_committed": 0.00002, "net_s3_nw_t_diff_committed": 0.10,
            "net_s3_mean_diff_employed": 0.00022, "net_s3_nw_t_diff_employed": 0.84,
        }
    ])
    rows = []
    for series, method in (("e2", "distance"), ("e2", "zero_crossings"), ("e5", "regime_choice")):
        for period in ("validate", "test"):
            for scenario in ("S1", "S3"):
                rows.append({
                    "series": series, "method": method, "period": period, "scenario": scenario,
                    "mean_committed": 0.002, "nw_t_committed": 1.8,
                    "mean_employed": 0.003, "nw_t_employed": 2.1,
                    "gate_alpha_ff5_ind": -0.0005, "gate_t_ff5_ind": -0.6, "pass": False,
                })
    master = _write_csv(
        tmp_path / "results" / "extension" / "compare" / "tables" / "master.csv", rows
    )
    module.MASTER = master
    module.E5_TABLES = e5_tables
    body = module._e5_block()
    assert "regime_choice" in body
    assert "added_after_test" in body
    assert "-0.05" in body
    assert "net (S3) difference" in body
    assert "0.84" in body
    assert "zero_crossings" in body
    assert "low_vol_up" in body
