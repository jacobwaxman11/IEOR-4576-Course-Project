"""Keep the generated parts of report/replication/ equal to the check.

The replication folder is organised so that every number has one home: the marks
live in ``REPLICATION_CHECK.md``, and the pages that quote them are generated from
it. This script writes those generated parts:

- ``README.md``'s stamp line ("Score: X of N cells") and the
  "cells ✓ / ~ / ✗ (points)" column of its exhibit table;
- ``COVERAGE.md``'s "scored" column;
- ``outputs/README.md``'s stamp line.

With ``--outputs`` it first copies the run's tables and figures from
``results/replication/`` into ``report/replication/outputs/`` (what ``make outputs``
runs after the driver and the figure script). Every rewrite is idempotent: the
generated blocks are marked with HTML comments and only those are touched, so a
hand edit anywhere else survives.

``--readme`` instead refreshes the top-level ``README.md``'s generated blocks from
the repository's own files: ``eval/score.json``, the replication tables under
``results/replication/tables/``, E1's side-by-side table and the factor gate's
``*_gate.csv``. The blocks are delimited by ``<!-- generated:<name> -->`` and
``<!-- /generated:<name> -->``. With ``--check`` nothing is written: the script
exits 1 when any block would change.

    python scripts/docs_sync.py            # refresh the stamps and columns
    python scripts/docs_sync.py --outputs  # also copy results/ into outputs/
    python scripts/docs_sync.py --readme   # rewrite README.md's generated blocks
    python scripts/docs_sync.py --readme --check  # exit 1 if README.md is stale

Fails (exit 1) when the check is missing a block the exhibit tables name, so a
renamed or dropped block cannot silently blank a row.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPLICATION = ROOT / "report" / "replication"
CHECK = REPLICATION / "REPLICATION_CHECK.md"
README = REPLICATION / "README.md"
COVERAGE = REPLICATION / "COVERAGE.md"
OUTPUTS = REPLICATION / "outputs"

#: exhibit row label -> check summary block name. Rows that are not scored
#: (pass/fail, unscored images) have no entry and are left as written.
EXHIBIT_TO_BLOCK = {
    "Table 1": "Table 1",
    "Table 2 A": "Table 2 Panel A",
    "Table 2 B": "Table 2 Panel B",
    "Table 3": "Table 3",
    "Table 4": "Table 4",
    "Table 5 A": "Table 5 Panel A",
    "Table 5 B": "Table 5 Panel B",
    "Table 6": "Table 6",
    "Table 7": "Table 7",
    "Table 8": "Table 8",
    "Figure 4": "Figure 4",
    "Table 9 A": "Table 9 Panel A",
    "Table 9 B": "Table 9 Panel B",
    "text and captions": "Numbers printed in the text",
}

#: COVERAGE exhibit rows are the paper's own item names.
COVERAGE_TO_BLOCK = {
    "Table 1 (p. 807)": "Table 1",
    "Table 2 Panel A (p. 809)": "Table 2 Panel A",
    "Table 2 Panel B (p. 809)": "Table 2 Panel B",
    "Table 3 (p. 812)": "Table 3",
    "Table 4 (p. 814)": "Table 4",
    "Table 5 Panel A (p. 815)": "Table 5 Panel A",
    "Table 5 Panel B (p. 815)": "Table 5 Panel B",
    "Table 6 (p. 819)": "Table 6",
    "Table 7 (p. 821)": "Table 7",
    "Table 8 (p. 822)": "Table 8",
    "Table 9 (p. 825)": None,  # two blocks (A and B); handled by its own row text
    "Figure 4 (p. 823; correlations in the text, pp. 822-823)": "Figure 4",
    "text and captions": "Numbers printed in the text",
}

BLOCK_LINE = re.compile(r"^- (.+?): Cells: (\d+); ✓ (\d+)[^,]*, ~ (\d+)[^,]*, ✗ (\d+)\.")
SCORE_LINE = re.compile(r"^- Score: ([0-9.]+) of (\d+) compared cells")


def read_check(path: Path = CHECK) -> dict:
    """The check's per-block tallies and its score line, as numbers."""
    blocks: dict[str, dict[str, float]] = {}
    score: tuple[float, int] | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        m = BLOCK_LINE.match(line)
        if m:
            blocks[m.group(1)] = {"cells": float(m.group(2)), "full": float(m.group(3)),
                                  "half": float(m.group(4)), "miss": float(m.group(5))}
            continue
        m = SCORE_LINE.match(line)
        if m:
            score = (float(m.group(1)), int(m.group(2)))
    if score is None:
        raise SystemExit(f"{path} has no '- Score: X of N compared cells' line")
    return {"blocks": blocks, "score": score[0], "total": score[1]}


def exhibit_cell(tally: dict[str, float]) -> str:
    points = tally["full"] + 0.5 * tally["half"]
    return (f"{tally['full']:.0f} / {tally['half']:.0f} / {tally['miss']:.0f}"
            f" of {tally['cells']:.0f} ({points:.1f})")


def _rewrite_column(lines: list[str], key: str, column: int, mapping: dict[str, str | None],
                    blocks: dict[str, dict[str, float]], form) -> list[str]:
    """Rewrite one markdown-table column of every row named in ``mapping``.

    ``form(tally, current)`` returns the new cell text from the block's tallies and
    the cell as it stands (COVERAGE keeps hand-written annotations after the count).
    """
    out = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("|") and key in mapping and stripped.startswith(f"| {key} |"):
            cells = line.split("|")
            # cells[0] is '' before the first bar; the label is cells[1]
            label = cells[1].strip()
            if label == key:
                block = mapping[key]
                if block is not None:
                    if block not in blocks:
                        raise SystemExit(
                            f"the check has no block '{block}' for the {key!r} row; "
                            "regenerate REPLICATION_CHECK.md or fix scripts/docs_sync.py")
                    cells[column] = f" {form(blocks[block], cells[column].strip())} "
                    line = "|".join(cells)
        out.append(line)
    return out


def _exhibit(tally: dict[str, float], _current: str) -> str:
    return exhibit_cell(tally)


def _scored_count(tally: dict[str, float], current: str) -> str:
    """The leading count is generated; any bracketed annotation after it stays."""
    import re
    return re.sub(r"^\d+", f"{tally['cells']:.0f}", current)


def _stamp_lines(check: dict) -> list[str]:
    full = sum(b["full"] for b in check["blocks"].values())
    half = sum(b["half"] for b in check["blocks"].values())
    miss = sum(b["miss"] for b in check["blocks"].values())
    assert full + half + miss == check["total"]
    return (f"Score: {check['score']:.1f} of {check['total']} cells "
            f"(✓ {full:.0f}, ~ {half:.0f}, ✗ {miss:.0f})")


def sync_readme(check: dict) -> None:
    text = README.read_text(encoding="utf-8")
    lines = text.splitlines()
    stamp_at = [i for i, line in enumerate(lines)
                if "generated from REPLICATION_CHECK.md by scripts/docs_sync.py" in line
                and line.startswith("<!-- stamp:")]
    assert stamp_at, "README.md has no '<!-- stamp:' marker line"
    lines[stamp_at[0] + 1] = _stamp_lines(check) + "; how it is counted and its history are in"
    for key in EXHIBIT_TO_BLOCK:
        lines = _rewrite_column(lines, key, 3, EXHIBIT_TO_BLOCK, check["blocks"], _exhibit)
    README.write_text("\n".join(lines) + "\n", encoding="utf-8")


def sync_coverage(check: dict) -> None:
    text = COVERAGE.read_text(encoding="utf-8")
    lines = text.splitlines()
    for key in COVERAGE_TO_BLOCK:
        lines = _rewrite_column(lines, key, 3, COVERAGE_TO_BLOCK, check["blocks"], _scored_count)
    COVERAGE.write_text("\n".join(lines) + "\n", encoding="utf-8")


def sync_outputs(check: dict) -> None:
    readme = OUTPUTS / "README.md"
    if not readme.exists():
        return
    lines = readme.read_text(encoding="utf-8").splitlines()
    stamp = (f"One run over the full 474-cohort cache (score {check['score']:.1f}"
             f" of {check['total']}); `make outputs` regenerates this folder.")
    for i, line in enumerate(lines):
        if line.startswith("One run over the full 474-cohort cache (score "):
            lines[i] = stamp
    readme.write_text("\n".join(lines) + "\n", encoding="utf-8")


def copy_outputs() -> None:
    tables = ROOT / "results" / "replication" / "tables"
    figures = ROOT / "results" / "replication" / "figures"
    for src_dir, dst_dir in ((tables, OUTPUTS / "tables"), (figures, OUTPUTS / "figures")):
        if not src_dir.exists():
            raise SystemExit(f"no {src_dir} to copy; run the driver and the figure script first")
        dst_dir.mkdir(parents=True, exist_ok=True)
        for src in sorted(src_dir.iterdir()):
            if src.name == "replication_check.md":
                continue  # the check's one home is report/replication/REPLICATION_CHECK.md
            if src.name == ".gitkeep":
                continue
            if src.suffix == ".parquet":
                if src.stem == "monthly_returns":
                    import pandas as pd
                    pd.read_parquet(src).to_csv(dst_dir / "monthly_returns.csv", index=False)
                continue  # every other parquet stays in results/ (git-ignored)
            if src.is_file():
                shutil.copy2(src, dst_dir / src.name)


# --------------------------------------------------------------------------------------
# README.md's generated blocks (``--readme``)
# --------------------------------------------------------------------------------------
README_MD = ROOT / "README.md"
EVAL_SCORE = ROOT / "eval" / "score.json"
REPLICATION_TABLES = ROOT / "results" / "replication" / "tables"
EXTENSION_RESULTS = ROOT / "results" / "extension"

#: ``<!-- generated:name -->`` body ``<!-- /generated:name -->``; the body is
#: replaced, the marker lines are kept byte for byte.
GENERATED_BLOCK = re.compile(
    r"(<!-- generated:(?P<name>[\w-]+) -->\n)(?P<body>.*?)(\n<!-- /generated:(?P=name) -->)",
    re.DOTALL,
)

#: The factor sets the gate block prints, in reading order, with a short label.
GATE_LABELS = {
    "replication_current": "Table 4 factors, today's archives",
    "replication": "Table 4 factors, 2005 archives (calibration)",
    "ff5": "FF5 + momentum + reversal",
    "ff5_ind": "FF5 + momentum + reversal + industry momentum",
}


def _read_table(path: Path, **kwargs):
    """A CSV the README block needs, with the command to build it when it is absent."""
    import pandas as pd

    if not path.exists():
        rel = path.relative_to(ROOT)
        raise SystemExit(f"README sync needs {rel}: run the script in the results map that "
                         "writes it first")
    return pd.read_csv(path, **kwargs)


def _pct(value: float) -> str:
    return f"{100.0 * float(value):.2f}%"


def _t(value: float) -> str:
    return f"{float(value):.2f}"


def _score_block() -> str:
    if not EVAL_SCORE.exists():
        raise SystemExit("README sync needs eval/score.json: run `make benchmark` first")
    data = json.loads(EVAL_SCORE.read_text(encoding="utf-8"))
    return (f"**Replication check: {data['score']:.1f} of {data['total_cells']} weighted cells** "
            f"(✓ {data['full']}, ~ {data['half']}, ✗ {data['miss']}). "
            "Source: `eval/score.json`, written by `make benchmark`.")


def _replication_block() -> str:
    table1 = _read_table(REPLICATION_TABLES / "table1.csv", header=[0, 1], index_col=0)
    table2 = _read_table(REPLICATION_TABLES / "table2_panelA.csv", index_col=0)
    table4 = _read_table(REPLICATION_TABLES / "table4.csv", index_col=0)
    table5 = _read_table(REPLICATION_TABLES / "table5_var.csv", index_col=0)
    table8 = _read_table(REPLICATION_TABLES / "table8_subperiod.csv", index_col=0)
    rows = [
        ("Table 1", "top 20, one-day wait, fully invested: mean monthly excess return",
         (f"{_pct(table1.loc['mean', ('B', 'top20')])} a month "
          f"(Newey-West t = {_t(table1.loc['t_stat', ('B', 'top20')])})"),
         "`results/replication/tables/table1.csv`"),
        ("Table 2 Panel A", "top 20: pairs traded per trading period",
         f"{float(table2.loc['avg_pairs_traded_per_period', 'top20']):.1f}",
         "`results/replication/tables/table2_panelA.csv`"),
        ("Table 4", "top 20: five-factor alpha, fully invested, one-day wait",
         (f"{_pct(table4.loc['intercept', 'top20'])} a month "
          f"(t = {_t(table4.loc['t_intercept', 'top20'])})"),
         "`results/replication/tables/table4.csv`"),
        ("Table 5 Panel A", "top 20: monthly serial correlation",
         f"{float(table5.loc['serial_correlation', 'top20']):.3f}",
         "`results/replication/tables/table5_var.csv`"),
        ("Table 8", "top 20: five-factor alpha before 1989",
         (f"{_pct(table8.loc['pre_intercept', 'top20'])} a month "
          f"(t = {_t(table8.loc['pre_t_intercept', 'top20'])})"),
         "`results/replication/tables/table8_subperiod.csv`"),
        ("Table 8", "top 20: five-factor alpha after 1988",
         (f"{_pct(table8.loc['post_intercept', 'top20'])} a month "
          f"(t = {_t(table8.loc['post_t_intercept', 'top20'])})"),
         "`results/replication/tables/table8_subperiod.csv`"),
    ]
    lines = ["| Exhibit | Reading | Ours | Source |", "| --- | --- | --- | --- |"]
    lines += [f"| {exhibit} | {reading} | {value} | {source} |"
              for exhibit, reading, value, source in rows]
    return "\n".join(lines)


def _e1_block() -> str:
    path = EXTENSION_RESULTS / "e1" / "tables" / "table1_side_by_side.csv"
    frame = _read_table(path)
    mean_columns = [column for column in frame.columns if column.startswith("mean | ")]
    periods = [column.split(" | ", 1)[1] for column in mean_columns]
    try:
        old = next(period for period in periods if period.startswith("1963-07..2002-12"))
        new = next(period for period in periods if period.startswith("2003-01..2026-03"))
    except StopIteration:  # pragma: no cover - a changed E1 layout, not a data state
        raise SystemExit(f"{path.relative_to(ROOT)} has no 1963-2002 and 2003-2026 columns")
    rows = []
    for capital in ("committed", "employed"):
        for portfolio in ("top5", "top20", "101-120", "all"):
            match = frame[(frame["wait"] == 1) & (frame["capital"] == capital)
                          & (frame["portfolio"] == portfolio)]
            if match.empty:  # pragma: no cover - the shipped table always has these rows
                continue
            row = match.iloc[0]
            old_cell = (f"{_pct(row[f'mean | {old}'])} "
                        f"(t {_t(row[f't_stat | {old}'])})")
            new_cell = (f"{_pct(row[f'mean | {new}'])} "
                        f"(t {_t(row[f't_stat | {new}'])})")
            rows.append(f"| {portfolio} | {capital} | {old_cell} | {new_cell} |")
    lines = [
        ("E1 runs the paper's frozen rules on the new sample; one-day-wait series, mean "
         "monthly return with the Newey-West t in parentheses."),
        "",
        f"| Portfolio | Capital | {old} | {new} |",
        "| --- | --- | --- | --- |",
        *rows,
        "",
        ("Source: `results/extension/e1/tables/table1_side_by_side.csv` (the no-wait rows "
         "are in the same file)."),
    ]
    return "\n".join(lines)


def _gate_block() -> str:
    paths = sorted((EXTENSION_RESULTS / "gate" / "tables").glob("*_gate.csv"))
    if not paths:
        raise SystemExit("README sync needs results/extension/gate/tables/*_gate.csv: run "
                         "`python scripts/04_extend.py gate` first")
    sections = []
    for path in paths:
        frame = _read_table(path)
        top20 = frame[frame["portfolio"] == "top20"]

        def cell(frame, factor_set: str, sample: str, period: str) -> str:
            match = frame[(frame["factor_set"] == factor_set)
                          & (frame["sample"] == sample) & (frame["period"] == period)]
            if match.empty:
                return "not covered"
            row = match.iloc[0]
            return f"{_pct(row['alpha'])} (t {_t(row['alpha_t'])})"

        lines = [
            ("Newey-West alpha of the top-20 one-day-wait fully-invested series under each "
             "factor set; the t-statistic is in parentheses."),
            "",
            "| Factor set | Full sample | Before 1989 | After 1988 |",
            "| --- | --- | --- | --- |",
        ]
        for factor_set, label in GATE_LABELS.items():
            if factor_set not in set(top20["factor_set"]):
                continue
            lines.append(
                f"| {label} | {cell(top20, factor_set, 'full', '1963-07..2002-12')} "
                f"| {cell(top20, factor_set, 'subperiod', '1963-07..1988-12')} "
                f"| {cell(top20, factor_set, 'subperiod', '1989-01..2002-12')} |"
            )
        lines += ["", f"Source: `results/extension/gate/tables/{path.name}`."]
        sections.append("\n".join(lines))
    return "\n\n".join(sections)


def _block_builders():
    return {
        "score": _score_block,
        "replication": _replication_block,
        "e1": _e1_block,
        "gate": _gate_block,
    }


def sync_readme_blocks(*, check: bool = False) -> list[str]:
    """Rewrite README.md's generated blocks; return the names that changed.

    With ``check`` nothing is written, so a caller can fail when the README is stale.
    """
    if not README_MD.exists():
        raise SystemExit("README.md not found at the repository root")
    text = README_MD.read_text(encoding="utf-8")
    builders = _block_builders()
    present = set(re.findall(r"<!-- generated:([\w-]+) -->", text))
    missing = sorted(set(builders) - present)
    if missing:
        raise SystemExit(f"README.md has no generated block(s) {missing}; add the marker lines")
    changed: list[str] = []

    def replace(match: re.Match) -> str:
        name = match.group("name")
        if name not in builders:
            raise SystemExit(f"README.md has an unknown generated block {name!r}; "
                             f"known: {', '.join(builders)}")
        body = builders[name]()
        if body != match.group("body"):
            changed.append(name)
        return match.group(1) + body + match.group(4)

    new_text = GENERATED_BLOCK.sub(replace, text)
    if not check and changed:
        README_MD.write_text(new_text, encoding="utf-8")
    return changed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outputs", action="store_true",
                        help="copy results/replication into report/replication/outputs first")
    parser.add_argument("--readme", action="store_true",
                        help="rewrite README.md's <!-- generated:... --> blocks from repo files")
    parser.add_argument("--check", action="store_true",
                        help="with --readme: write nothing and exit 1 if a block would change")
    args = parser.parse_args()
    if args.check and not args.readme:
        parser.error("--check requires --readme")
    if args.readme:
        changed = sync_readme_blocks(check=args.check)
        if args.check:
            if changed:
                print(f"README.md would change: {', '.join(changed)}")
                return 1
            print("README.md is up to date")
            return 0
        print(f"README.md: updated {', '.join(changed)}" if changed else "README.md: unchanged")
        return 0
    if args.outputs:
        copy_outputs()
    check = read_check()
    sync_readme(check)
    sync_coverage(check)
    sync_outputs(check)
    print(f"docs_sync: stamp {_stamp_lines(check)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
