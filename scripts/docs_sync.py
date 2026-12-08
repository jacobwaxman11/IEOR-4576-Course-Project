"""Keep the generated parts of report/replication/ equal to the check.

The replication folder is organised so that every number has one home: the marks
live in ``REPLICATION_CHECK.md``, and the pages that quote them are generated from
it. This script writes those generated parts:

- ``README.md``'s stamp line ("Score: X of N cells") and the
  "cells ✓ / ~ / ✗ (points)" column of its exhibit table;
- ``COVERAGE.md``'s "scored" column.

``--outputs`` is the spelling ``make outputs`` uses: it refreshes those generated
parts after the driver and the figure script have regenerated the tables and
figures under ``results/replication/``. Nothing is copied into ``report/``: the
generated tables and figures have one home, ``results/replication/``, and the only
generated content left under ``report/`` is these stamped lines, the generated
blocks and the deck. Every rewrite is idempotent: the generated blocks are marked
with HTML comments and only those are touched, so a hand edit anywhere else
survives.

``--readme`` instead refreshes the top-level ``README.md``'s generated blocks from
the repository's own files: ``eval/score.json``, the replication tables under
``results/replication/tables/``, E1's side-by-side table and the factor gate's
``*_gate.csv``. The blocks are delimited by ``<!-- generated:<name> -->`` and
``<!-- /generated:<name> -->``. With ``--check`` nothing is written: the script
exits 1 when any block would change.

    python scripts/docs_sync.py            # refresh the stamps and columns
    python scripts/docs_sync.py --outputs  # the same refresh, as make outputs runs it
    python scripts/docs_sync.py --readme   # rewrite README.md's generated blocks
    python scripts/docs_sync.py --readme --check  # exit 1 if README.md is stale

Fails (exit 1) when the check is missing a block the exhibit tables name, so a
renamed or dropped block cannot silently blank a row.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPLICATION = ROOT / "report" / "replication"
CHECK = REPLICATION / "REPLICATION_CHECK.md"
README = REPLICATION / "README.md"
COVERAGE = REPLICATION / "COVERAGE.md"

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


# --------------------------------------------------------------------------------------
# README.md's generated blocks (``--readme``)
# --------------------------------------------------------------------------------------
README_MD = ROOT / "README.md"
EVAL_SCORE = ROOT / "eval" / "score.json"
REPLICATION_TABLES = ROOT / "results" / "replication" / "tables"
EXTENSION_RESULTS = ROOT / "results" / "extension"
#: The replication's own gate table; the README never prints every ``*_gate.csv``.
README_GATE = EXTENSION_RESULTS / "gate" / "tables" / "replication_gate.csv"
#: The comparison's one master table and its companions.
COMPARE_TABLES = EXTENSION_RESULTS / "compare" / "tables"
MASTER = COMPARE_TABLES / "master.csv"
BREAKEVEN = COMPARE_TABLES / "breakeven.csv"
ANSWER = COMPARE_TABLES / "answer.md"
#: E3's own evaluation tables; ``selection.json`` holds the chosen configuration.
E3_TABLES = EXTENSION_RESULTS / "e3" / "tables"
E3_SELECTION = E3_TABLES / "selection.json"
#: E4's stability-monitor tables; ``selection.json`` holds the train-chosen configuration.
E4_TABLES = EXTENSION_RESULTS / "e4" / "tables"
E4_SELECTION = E4_TABLES / "selection.json"
#: E5's regime-based method choice tables.
E5_TABLES = EXTENSION_RESULTS / "e5" / "tables"
#: The check this run wrote, and the committed WRDS-API reading beside it.
RUN_CHECK = REPLICATION_TABLES / "replication_check.md"
COMMITTED_CHECK = REPLICATION / "REPLICATION_CHECK.md"

#: The E2 methods, in the order the experiment reports them, and those added post-test.
E2_METHODS = ("distance", "industry", "zero_crossings", "cointegration", "copula",
              "correlation", "cointegration_two_way", "johansen")
E2_ADDED_AFTER_TEST = frozenset({"correlation", "cointegration_two_way", "johansen"})
#: The mark characters of a replication-check cell.
CHECK_MARKS = "✓~✗"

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
    number = float(value)
    return "n/a" if math.isnan(number) else f"{100.0 * number:.2f}%"


def _t(value: float) -> str:
    number = float(value)
    return "n/a" if math.isnan(number) else f"{number:.2f}"


def _score_block() -> str:
    if not EVAL_SCORE.exists():
        raise SystemExit("README sync needs eval/score.json: run `make benchmark` first")
    data = json.loads(EVAL_SCORE.read_text(encoding="utf-8"))
    return (f"**This run's replication check: {data['score']:.1f} of {data['total_cells']} weighted cells** "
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
    return ("Gross (S1) replication series; the capital basis is named in each reading.\n\n"
            + "\n".join(lines))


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
        ("E1 runs the paper's frozen rules on the new sample; one-day-wait gross (S1) "
         "series, mean monthly return with the Newey-West t in parentheses."),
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
    """The replication's own gate table, and only that one.

    The gate command writes one ``*_gate.csv`` per series it gates.  A full extension run
    leaves E1's, E2's and E3's tables beside the replication's, so a glob here would print
    a section per series and swamp the summary; the README reports the replication's gate.
    """
    frame = _read_table(README_GATE)
    if "scenario" not in frame.columns:
        raise SystemExit(f"{README_GATE.relative_to(ROOT)} has no 'scenario' column")
    frame = frame[frame["scenario"] == "S1"]
    top20 = frame[frame["portfolio"] == "top20"]
    if top20.empty:
        raise SystemExit(f"{README_GATE.relative_to(ROOT)} has no S1 top20 rows")

    def cell(frame, factor_set: str, sample: str, period: str) -> str:
        match = frame[(frame["factor_set"] == factor_set)
                      & (frame["sample"] == sample) & (frame["period"] == period)]
        if match.empty:
            return "not covered"
        row = match.iloc[0]
        return f"{_pct(row['alpha'])} (t {_t(row['alpha_t'])})"

    lines = [
        ("Newey-West alpha of the top-20 S1 (gross of costs, wait one) fully-invested "
         "series under each factor set; the t-statistic is in parentheses."),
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
    lines += ["", f"Source: `{README_GATE.relative_to(ROOT)}`."]
    return "\n".join(lines)


def _require(frame, path: Path, columns=(), **filters):
    """The single row matching ``filters``, or a loud failure naming the missing source."""
    part = frame
    for column, value in filters.items():
        part = part[part[column] == value]
    if part.empty:
        wanted = ", ".join(f"{column}={value!r}" for column, value in filters.items())
        raise SystemExit(
            f"{path.relative_to(ROOT)} has no row for {wanted}; run the script in the "
            "results map that writes it first")
    row = part.iloc[0]
    for column in columns:
        if column not in frame.columns:
            raise SystemExit(f"{path.relative_to(ROOT)} has no {column!r} column")
    return row


def _master() -> object:
    """The comparison master table, or a failure naming the command that writes it."""
    return _read_table(MASTER)


def _costs_block() -> str:
    """S1-S3 means, Newey-West t and both capital bases, replication against E1."""
    frame = _master()
    periods = (("replication", "1963-2002"), ("e1", "2003-2026"))
    lines = [
        ("Top-20, one-day wait: mean monthly return by cost scenario, with the Newey-West "
         "t in parentheses. S1 is gross, S2 adds the bid-ask spread and commissions, S3 "
         "also adds the borrow fee; committed and employed are the two capital bases."),
        "",
        ("| Scenario | Replication 1963-2002 committed | Replication 1963-2002 employed "
         "| E1 2003-2026 committed | E1 2003-2026 employed |"),
        "| --- | --- | --- | --- | --- |",
    ]
    for scenario in ("S1", "S2", "S3"):
        cells = []
        for series, period in periods:
            row = _require(frame, MASTER, series=series, period=period, scenario=scenario)
            for capital in ("committed", "employed"):
                cells.append(f"{_pct(row[f'mean_{capital}'])} "
                             f"(t {_t(row[f'nw_t_{capital}'])})")
        lines.append(f"| {scenario} | " + " | ".join(cells) + " |")
    lines += ["", f"Source: `{MASTER.relative_to(ROOT)}`."]
    return "\n".join(lines)


def _breakeven_block() -> str:
    """The break-even spread by decade against the paper's own number."""
    frame = _read_table(BREAKEVEN)
    part = frame[(frame["portfolio"] == "top20") & (frame["capital"] == "employed")]
    if part.empty:
        raise SystemExit(f"{BREAKEVEN.relative_to(ROOT)} has no top20 employed rows")
    lines = [
        ("Break-even effective spread by decade for the top-20 employed portfolio, in "
         "basis points, against the paper's 81 bp."),
        "",
        "| Decade | Ours (bp) | Paper (bp) |",
        "| --- | --- | --- |",
    ]
    for _, row in part.iterrows():
        ours = "n/a" if row["breakeven_bp"] != row["breakeven_bp"] else f"{row['breakeven_bp']:.1f}"
        lines.append(f"| {row['decade']} | {ours} | {float(row['paper_bp']):.0f} |")
    lines += ["", f"Source: `{BREAKEVEN.relative_to(ROOT)}`."]
    return "\n".join(lines)


def _e2_method_rows(frame, method: str):
    """One E2 method's rows: under the ``e2`` series, or the copula entry when separate."""
    part = frame[(frame["series"] == "e2") & (frame["method"] == method)]
    if part.empty and method == "copula":
        part = frame[frame["series"] == "copula"]
    return part


def _e2_block() -> str:
    """The E2 methods: validate S1, test S1/S3, and the test ff5_ind gate."""
    frame = _master()
    lines = [
        ("Top-20, one-day wait. The validate split (1996-2002) S1 mean is shown for "
         "reference: E2's rules are fixed in the config, so none is chosen on it; "
         "the five pre-test rules are primary locked-test evidence, whereas "
         "correlation, two-way Engle-Granger and Johansen were added after the test split "
         "was first run and are reported as post-test diagnostics (flagged "
         "`added_after_test` in `results/extension/e2/tables/configs_tried.csv`). "
         "The test split (2003-2026) reports S1 and S3 on "
         "both capital bases, and the test-split ff5_ind gate alpha and Newey-West t on "
         "the S3 employed series. S1 is gross; S3 is net of the spread, commissions and "
         "the borrow fee. Newey-West t in parentheses on the means."),
        "",
        ("| Method | Validate S1 committed | Validate S1 employed | Test S1 committed "
         "| Test S1 employed | Test S3 committed | Test S3 employed | Test S3 ff5_ind "
         "alpha (employed) | t |"),
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for method in E2_METHODS:
        part = _e2_method_rows(frame, method)
        if part.empty:
            raise SystemExit(
                f"{MASTER.relative_to(ROOT)} has no rows for E2 method {method!r}; run "
                "`python scripts/04_extend.py compare --build` first")
        validate = _require(part, MASTER, period="validate", scenario="S1")
        test_s1 = _require(part, MASTER, period="test", scenario="S1")
        test_s3 = _require(part, MASTER, period="test", scenario="S3")
        cells = [
            f"{_pct(validate['mean_committed'])} (t {_t(validate['nw_t_committed'])})",
            f"{_pct(validate['mean_employed'])} (t {_t(validate['nw_t_employed'])})",
            f"{_pct(test_s1['mean_committed'])} (t {_t(test_s1['nw_t_committed'])})",
            f"{_pct(test_s1['mean_employed'])} (t {_t(test_s1['nw_t_employed'])})",
            f"{_pct(test_s3['mean_committed'])} (t {_t(test_s3['nw_t_committed'])})",
            f"{_pct(test_s3['mean_employed'])} (t {_t(test_s3['nw_t_employed'])})",
            _pct(test_s3["gate_alpha_ff5_ind"]),
            _t(test_s3["gate_t_ff5_ind"]),
        ]
        label = f"{method} (post-test)" if method in E2_ADDED_AFTER_TEST else method
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    lines += [
        "",
        ("Source: `results/extension/e2/tables/configs_tried.csv` and "
         f"`{MASTER.relative_to(ROOT)}`."),
    ]
    return "\n".join(lines)


def _e3_block() -> str:
    """E3's chosen configuration and its test-split comparison against distance."""
    if not E3_SELECTION.exists():
        raise SystemExit(
            f"README sync needs {E3_SELECTION.relative_to(ROOT)}: run "
            "`python scripts/04_extend.py e3` first")
    chosen = json.loads(E3_SELECTION.read_text(encoding="utf-8")).get("chosen", {})
    if "config" not in chosen or "model" not in chosen:
        raise SystemExit(f"{E3_SELECTION.relative_to(ROOT)} has no chosen model/configuration")
    config = str(chosen["config"])
    per_model = ", ".join(f"{model} `{name}`" for model, name in chosen.items()
                          if model not in ("model", "config"))
    lines = [
        (f"E3's chosen configuration, read from `{E3_SELECTION.relative_to(ROOT)}`: model "
         f"`{chosen['model']}`, configuration `{config}`"
         + (f"; per-model selections: {per_model}." if per_model else ".")),
    ]

    validate = _read_table(E3_TABLES / "validate_scores.csv")
    chosen_rows = validate[validate["chosen_model"].astype(bool)]
    other_rows = validate[~validate["chosen_model"].astype(bool)]
    if len(chosen_rows) != 1 or other_rows.empty:
        raise SystemExit(
            f"{(E3_TABLES / 'validate_scores.csv').relative_to(ROOT)} needs one chosen "
            "configuration and at least one alternative")
    margin = (float(chosen_rows.iloc[0]["validate_top20_net_sharpe"])
              - float(other_rows["validate_top20_net_sharpe"].max()))
    lines.append(
        "On the validate split, the chosen configuration's top-20 net S3 Sharpe exceeds "
        f"the best other configuration's by {margin:.3f}.")

    difference = _read_table(E3_TABLES / "difference_vs_distance.csv")
    diff_lines = [
        "",
        ("Test-split (2003-2026) difference from the distance baseline, top-20 one-day "
         "wait: mean monthly difference, Newey-West t and the stationary-bootstrap 95% "
         "interval, gross and net S3 on both capital bases."),
        "",
        "| Scenario | Capital | Mean difference | NW t | Bootstrap 95% interval |",
        "| --- | --- | --- | --- | --- |",
    ]
    for scenario in ("gross", "net_s3"):
        for capital in ("committed", "employed"):
            row = _require(difference, E3_TABLES / "difference_vs_distance.csv",
                           method=config, split="test", scenario=scenario, capital=capital)
            interval = f"[{_pct(row['boot_ci_low'])}, {_pct(row['boot_ci_high'])}]"
            diff_lines.append(
                f"| {scenario} | {capital} | {_pct(row['mean_diff'])} "
                f"| {_t(row['nw_t_diff'])} | {interval} |")

    summary = _read_table(E3_TABLES / "summary_by_split.csv")
    summary_lines = [
        "",
        ("Test-split (2003-2026) absolute net S3 means, top-20 one-day wait, with the "
         "Newey-West t in parentheses: the distance baseline against E3's chosen "
         "configuration."),
        "",
        "| Strategy | Committed | Employed |",
        "| --- | --- | --- |",
    ]
    for label, method in (("distance", "distance"), (f"E3 `{config}`", config)):
        row_committed = _require(summary, E3_TABLES / "summary_by_split.csv",
                                 method=method, split="test", scenario="net_s3",
                                 capital="committed")
        row_employed = _require(summary, E3_TABLES / "summary_by_split.csv",
                                method=method, split="test", scenario="net_s3",
                                capital="employed")
        summary_lines.append(
            f"| {label} | {_pct(row_committed['mean'])} "
            f"(t {_t(row_committed['nw_t'])}) | {_pct(row_employed['mean'])} "
            f"(t {_t(row_employed['nw_t'])}) |")

    rank_ic = _read_table(E3_TABLES / "rank_ic.csv")
    ic_row = _require(rank_ic, E3_TABLES / "rank_ic.csv", method=config, split="test")
    ic_lines = [
        "",
        ("Test-split (2003-2026) rank IC of E3's chosen configuration: the mean Spearman "
         "correlation between predicted and realised pair return across cohorts, with the "
         "Newey-West t, the cohort count and the share of cohorts with a positive IC."),
        "",
        "| Mean rank IC | NW t | Cohorts | Hit rate |",
        "| --- | --- | --- | --- |",
        (f"| {float(ic_row['mean_ic']):.4f} | {_t(ic_row['nw_t'])} "
         f"| {int(ic_row['cohorts'])} | {float(ic_row['hit_rate']):.3f} |"),
    ]
    source = (f"Source: `{E3_SELECTION.relative_to(ROOT)}`, "
              f"`{(E3_TABLES / 'validate_scores.csv').relative_to(ROOT)}`, "
              f"`{(E3_TABLES / 'difference_vs_distance.csv').relative_to(ROOT)}`, "
              f"`{(E3_TABLES / 'summary_by_split.csv').relative_to(ROOT)}` and "
              f"`{(E3_TABLES / 'rank_ic.csv').relative_to(ROOT)}`.")
    return "\n".join(lines + diff_lines + summary_lines + ic_lines + ["", source])


def _e4_block() -> str:
    """E4's stability-monitor diagnostic against distance, including suspended trades."""
    if not E4_SELECTION.exists():
        raise SystemExit(
            f"README sync needs {E4_SELECTION.relative_to(ROOT)}: run "
            "`python scripts/04_extend.py e4` first")
    chosen = json.loads(E4_SELECTION.read_text(encoding="utf-8")).get("chosen", {})
    if "config" not in chosen:
        raise SystemExit(f"{E4_SELECTION.relative_to(ROOT)} has no chosen configuration")
    config = str(chosen["config"])
    frame = _master()
    e4_rows = frame[(frame["series"] == "e4") & (frame["method"] == config)]
    dist_rows = _e2_method_rows(frame, "distance")
    if e4_rows.empty or dist_rows.empty:
        raise SystemExit(
            f"{MASTER.relative_to(ROOT)} has no rows for E4 {config!r} or E2 distance; run "
            "`python scripts/04_extend.py compare --build` first")

    configs_path = E4_TABLES / "configs_tried.csv"
    beats_null = bool(chosen.get("beats_monitor_off_on_train", False))
    null_train = chosen.get("monitor_off_train_mean_committed")
    act_train = chosen.get("train_mean_committed")
    if null_train is not None and act_train is not None and not beats_null:
        lead = (
            f"On the train split (1963-1995), every active monitor configuration in "
            f"`{configs_path.relative_to(ROOT)}` scores below unmonitored `distance` "
            f"(train S1 committed {_pct(float(null_train))} for `monitor_off` vs "
            f"{_pct(float(act_train))} for top active rule `{config}`, trailing window "
            f"{int(chosen['window'])} days, at least {int(chosen['min_breaches'])} of four "
            f"signals on {int(chosen['confirm_days'])} consecutive days), so train selects "
            f"`monitor_off` (`{E4_SELECTION.relative_to(ROOT)}`); `{config}` is evaluated on "
            "the test split as a diagnostic against E2's `distance` baseline:"
        )
    else:
        lead = (
            f"E4's active monitor evaluated from `{E4_SELECTION.relative_to(ROOT)}` "
            f"(`{configs_path.relative_to(ROOT)}`): `{config}` (trailing window "
            f"{int(chosen['window'])} days, at least {int(chosen['min_breaches'])} of four "
            f"signals on {int(chosen['confirm_days'])} consecutive days). Top-20, one-day wait "
            "against E2's `distance` baseline:"
        )

    lines = [
        lead,
        "",
        ("| Series | Validate S1 committed | Validate S1 employed | Test S1 committed "
         "| Test S1 employed | Test S3 committed | Test S3 employed | Test S3 ff5_ind "
         "alpha (employed) | t |"),
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    e4_label = f"E4 `{config}`" if beats_null else f"E4 `{config}` (diagnostic)"
    for label, part in (("distance", dist_rows), (e4_label, e4_rows)):
        val_s1 = _require(part, MASTER, period="validate", scenario="S1")
        test_s1 = _require(part, MASTER, period="test", scenario="S1")
        test_s3 = _require(part, MASTER, period="test", scenario="S3")
        cells = [
            f"{_pct(val_s1['mean_committed'])} (t {_t(val_s1['nw_t_committed'])})",
            f"{_pct(val_s1['mean_employed'])} (t {_t(val_s1['nw_t_employed'])})",
            f"{_pct(test_s1['mean_committed'])} (t {_t(test_s1['nw_t_committed'])})",
            f"{_pct(test_s1['mean_employed'])} (t {_t(test_s1['nw_t_employed'])})",
            f"{_pct(test_s3['mean_committed'])} (t {_t(test_s3['nw_t_committed'])})",
            f"{_pct(test_s3['mean_employed'])} (t {_t(test_s3['nw_t_employed'])})",
            _pct(test_s3["gate_alpha_ff5_ind"]),
            _t(test_s3["gate_t_ff5_ind"]),
        ]
        lines.append(f"| {label} | " + " | ".join(cells) + " |")

    unstable_path = E4_TABLES / "unstable_trades.csv"
    unstable = _read_table(unstable_path)
    ut_row = _require(unstable, unstable_path, method=config, split="test", wait=1,
                      portfolio="top20")
    exit_diff = float(ut_row["net_exit_payoff_diff_sum"])
    susp_trades = int(ut_row.get("suspended_baseline_trades", 0))
    susp_payoff = float(ut_row.get("suspended_baseline_payoff_sum", 0.0))
    net_total = float(ut_row.get("net_after_suspended_sum", exit_diff - susp_payoff))
    lines += [
        "",
        ("Test-split (2003-2026) top-20 wait-one trade accounting ($1-per-leg payoff units): "
         "early `unstable` exits plus subsequent baseline trades that locked pairs never open."),
        "",
        ("| Trades | Unstable closes | Share unstable | Losses avoided ($) "
         "| Gains given up ($) | Early-exit diff ($) | Suspended trades "
         "| Suspended baseline payoff ($) | E4 minus baseline ($) |"),
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        (f"| {int(ut_row['total_trades'])} | {int(ut_row['unstable_trades'])} "
         f"| {_pct(ut_row['share_unstable'])} "
         f"| {float(ut_row['losses_avoided_sum']):.2f} "
         f"| {float(ut_row['gains_given_up_sum']):.2f} "
         f"| {exit_diff:.2f} "
         f"| {susp_trades} "
         f"| {susp_payoff:.2f} "
         f"| {net_total:.2f} |"),
        "",
        (f"Source: `{configs_path.relative_to(ROOT)}`, `{E4_SELECTION.relative_to(ROOT)}`, "
         f"`{unstable_path.relative_to(ROOT)}` and `{MASTER.relative_to(ROOT)}`."),
    ]
    return "\n".join(lines)


def _e5_block() -> str:
    """E5's regime-based selection method choice against distance and fixed E2 methods."""
    frame = _master()
    e5_rows = frame[(frame["series"] == "e5") & (frame["method"] == "regime_choice")]
    dist_rows = _e2_method_rows(frame, "distance")
    if e5_rows.empty or dist_rows.empty:
        raise SystemExit(
            f"{MASTER.relative_to(ROOT)} has no rows for E5 'regime_choice' or E2 distance; "
            "run `python scripts/04_extend.py compare --build` first")

    freqs_path = E5_TABLES / "choice_frequencies.csv"
    comp_path = E5_TABLES / "comparison_vs_fixed.csv"
    configs_path = E5_TABLES / "configs_tried.csv"
    freqs = _read_table(freqs_path)
    comp = _read_table(comp_path)

    best_test = comp[(comp["split"] == "test") & (comp["is_best_fixed_committed"].astype(bool))]
    if best_test.empty:
        raise SystemExit(f"{comp_path.relative_to(ROOT)} has no best fixed test row")
    best_row = best_test.iloc[0]
    best_fixed_name = str(best_row["comparator"])
    best_rows = _e2_method_rows(frame, best_fixed_name)

    lines = [
        ("Top-20, one-day wait: `regime_choice` against E2's `distance` baseline and the "
         f"highest-mean fixed E2 method on the test split (`{best_fixed_name}`). E5's rule "
         "uses completed past cohorts only, but was added after E2's test results were "
         "reported and draws from all eight E2 rules including the three post-test additions "
         f"(`{configs_path.relative_to(ROOT)}` flags `added_after_test`)."),
        "",
        ("| Series | Validate S1 committed | Validate S1 employed | Test S1 committed "
         "| Test S1 employed | Test S3 committed | Test S3 employed | Test S3 ff5_ind "
         "alpha (employed) | t |"),
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    series_items = [("distance", dist_rows)]
    if best_fixed_name != "distance" and not best_rows.empty:
        series_items.append((f"E2 `{best_fixed_name}`", best_rows))
    series_items.append(("E5 `regime_choice` (post-test)", e5_rows))

    for label, part in series_items:
        val_s1 = _require(part, MASTER, period="validate", scenario="S1")
        test_s1 = _require(part, MASTER, period="test", scenario="S1")
        test_s3 = _require(part, MASTER, period="test", scenario="S3")
        cells = [
            f"{_pct(val_s1['mean_committed'])} (t {_t(val_s1['nw_t_committed'])})",
            f"{_pct(val_s1['mean_employed'])} (t {_t(val_s1['nw_t_employed'])})",
            f"{_pct(test_s1['mean_committed'])} (t {_t(test_s1['nw_t_committed'])})",
            f"{_pct(test_s1['mean_employed'])} (t {_t(test_s1['nw_t_employed'])})",
            f"{_pct(test_s3['mean_committed'])} (t {_t(test_s3['nw_t_committed'])})",
            f"{_pct(test_s3['mean_employed'])} (t {_t(test_s3['nw_t_employed'])})",
            _pct(test_s3["gate_alpha_ff5_ind"]),
            _t(test_s3["gate_t_ff5_ind"]),
        ]
        lines.append(f"| {label} | " + " | ".join(cells) + " |")

    if "mean_diff_employed" in best_row and "nw_t_diff_employed" in best_row:
        lines += [
            "",
            (f"Paired test-split gross (S1) difference, `regime_choice` minus "
             f"`{best_fixed_name}`: {_pct(float(best_row['mean_diff_committed']))} committed "
             f"(Newey-West t {_t(float(best_row['nw_t_diff_committed']))}), "
             f"{_pct(float(best_row['mean_diff_employed']))} employed "
             f"(Newey-West t {_t(float(best_row['nw_t_diff_employed']))})."),
        ]
    if (
        "net_s3_mean_diff_employed" in best_row
        and "net_s3_nw_t_diff_employed" in best_row
        and not math.isnan(float(best_row["net_s3_mean_diff_employed"]))
    ):
        lines += [
            (f"Paired test-split net (S3) difference, `regime_choice` minus "
             f"`{best_fixed_name}`: {_pct(float(best_row['net_s3_mean_diff_committed']))} committed "
             f"(Newey-West t {_t(float(best_row['net_s3_nw_t_diff_committed']))}), "
             f"{_pct(float(best_row['net_s3_mean_diff_employed']))} employed "
             f"(Newey-West t {_t(float(best_row['net_s3_nw_t_diff_employed']))})."),
        ]

    lines += [
        "",
        ("Test-split (2003-2026) cohort choices by formation-end market regime (most "
         "frequent chosen method in each regime):"),
        "",
        "| Regime | Test cohorts | Most chosen method | Share |",
        "| --- | --- | --- | --- |",
    ]
    for regime_name in ("low_vol_up", "low_vol_down", "high_vol_up", "high_vol_down"):
        part = freqs[(freqs["split"] == "test") & (freqs["regime"] == regime_name)]
        if part.empty:
            continue
        top = part.sort_values("cohorts", ascending=False).iloc[0]
        total = int(top["total_regime_cohorts"])
        method_str = str(top["method"]) if total > 0 else "n/a"
        share_str = _pct(top["share"]) if total > 0 else "n/a"
        lines.append(f"| {regime_name} | {total} | {method_str} | {share_str} |")

    lines += [
        "",
        (f"Source: `{configs_path.relative_to(ROOT)}`, `{freqs_path.relative_to(ROOT)}`, "
         f"`{comp_path.relative_to(ROOT)}` and `{MASTER.relative_to(ROOT)}`."),
    ]
    return "\n".join(lines)


def _answer_block() -> str:
    """The comparison's answer, verbatim, with its source line."""
    if not ANSWER.exists():
        raise SystemExit(
            f"README sync needs {ANSWER.relative_to(ROOT)}: run "
            "`python scripts/04_extend.py compare --build` first")
    body = ANSWER.read_text(encoding="utf-8").strip()
    if not body:
        raise SystemExit(f"{ANSWER.relative_to(ROOT)} is empty")
    return f"{body}\n\nSource: `{ANSWER.relative_to(ROOT)}`."


def _check_score(path: Path) -> tuple[float, int] | None:
    """The ``- Score: X of N compared cells`` line of a replication check."""
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^- Score: ([0-9.]+) of (\d+) compared cells", line)
        if match:
            return float(match.group(1)), int(match.group(2))
    return None


def _check_cells(path: Path) -> dict[tuple[str, str, str, str], str]:
    """Every marked cell of a replication check: (exhibit, section, row, column) -> mark.

    An exhibit can hold more than one table with the same row and column names (Table 7's
    second block is the example).  The section is the nearest preceding ``###`` heading, or
    the table's ordinal when the table has no heading, so two tables cannot overwrite each
    other; a repeated key is an error rather than a silent last-write-wins.
    """
    cells: dict[tuple[str, str, str, str], str] = {}
    exhibit = None
    heading: str | None = None
    header: list[str] | None = None
    ordinal = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            exhibit = line[3:].strip()
            heading = None
            header = None
            ordinal = 0
            continue
        if line.startswith("### "):
            heading = line[4:].strip()
            header = None
            continue
        if exhibit is None or not line.startswith("|"):
            header = None
            continue
        parts = [part.strip() for part in line.strip().strip("|").split("|")]
        if not parts or all(re.fullmatch(r":?-+:?", part) for part in parts):
            continue
        if header is None:
            header = parts
            ordinal += 1
            continue
        section = heading if heading is not None else f"table {ordinal}"
        row = parts[0]
        for column, cell in zip(header[1:], parts[1:]):
            if cell and cell[-1] in CHECK_MARKS:
                key = (exhibit, section, row, column)
                if key in cells:
                    raise SystemExit(f"replication check repeats the cell {key}")
                cells[key] = cell[-1]
    return cells


def _vintage_block() -> str:
    """This run's score against the committed check, with any differing mark listed."""
    if not EVAL_SCORE.exists():
        raise SystemExit("README sync needs eval/score.json: run `make benchmark` first")
    if not COMMITTED_CHECK.exists():
        raise SystemExit(f"README sync needs {COMMITTED_CHECK.relative_to(ROOT)}")
    if not RUN_CHECK.exists():
        raise SystemExit(
            f"README sync needs {RUN_CHECK.relative_to(ROOT)}: run `make benchmark` first")
    score = json.loads(EVAL_SCORE.read_text(encoding="utf-8"))
    run_score = _check_score(RUN_CHECK)
    committed_score = _check_score(COMMITTED_CHECK)
    if run_score is None or committed_score is None:
        raise SystemExit("a replication check has no '- Score: X of N compared cells' line")
    lines = [
        (f"This run scores {float(score['score']):.1f} of {int(score['total_cells'])} "
         f"weighted cells (✓ {int(score['full'])}, ~ {int(score['half'])}, "
         f"✗ {int(score['miss'])}); the committed check scores "
         f"{committed_score[0]:.1f} of {committed_score[1]}."),
    ]
    run_cells = _check_cells(RUN_CHECK)
    committed_cells = _check_cells(COMMITTED_CHECK)
    keys = sorted(set(run_cells) | set(committed_cells))
    differing = [(key, committed_cells.get(key, "absent"), run_cells.get(key, "absent"))
                 for key in keys
                 if run_cells.get(key) != committed_cells.get(key)]
    if not differing:
        lines.append("The run reproduces the committed check cell for cell.")
    else:
        count = len(differing)
        noun = "cell carries" if count == 1 else "cells carry"
        lines += [
            "",
            (f"{count} {noun} a different mark from the committed check. "
             "The marks are check-cell marks, not return estimates, so they carry no "
             "capital basis or cost scenario:"),
            "",
            "| Exhibit | Section | Row | Column | Committed | This run |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        lines += [f"| {exhibit} | {section} | {row} | {column} | {committed} | {run} |"
                  for (exhibit, section, row, column), committed, run in differing]
    source = (f"Source: `{EVAL_SCORE.relative_to(ROOT)}`, "
              f"`{RUN_CHECK.relative_to(ROOT)}` and "
              f"`{COMMITTED_CHECK.relative_to(ROOT)}`.")
    return "\n".join(lines + ["", source])


def _block_builders():
    return {
        "score": _score_block,
        "replication": _replication_block,
        "e1": _e1_block,
        "gate": _gate_block,
        "costs": _costs_block,
        "breakeven": _breakeven_block,
        "e2": _e2_block,
        "e3": _e3_block,
        "e4": _e4_block,
        "e5": _e5_block,
        "answer": _answer_block,
        "vintage": _vintage_block,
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


# --------------------------------------------------------------------------------------
# report pages' generated blocks (GAPS.md)
# --------------------------------------------------------------------------------------
GAPS_MD = REPLICATION / "GAPS.md"
GAP_TAILS = REPLICATION_TABLES / "gap_attribution_tails.csv"
GAP_PAIRS = REPLICATION_TABLES / "gap_attribution_pairs.csv"

#: The tail metrics the paper prints as returns or dispersions rather than as moments.
_PCT_METRICS = frozenset({"maximum", "minimum", "standard deviation",
                          "share negative", "January 1975 return"})


def _gap_table(path: Path):
    """A gap-attribution table, with the command that writes it when it is absent."""
    import pandas as pd

    if not path.exists():
        raise SystemExit(f"GAPS.md sync needs {path.relative_to(ROOT)}: "
                         "run `make benchmark` first")
    return pd.read_csv(path)


def _gap_metric(value, metric: str) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "—"
    if metric in _PCT_METRICS:
        return f"{100.0 * float(value):.2f}%"
    return f"{float(value):.3f}"


def _gap_share(value) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "—"
    return f"{100.0 * float(value):.0f}%"


def _gap_text(value) -> str:
    return "" if value is None or (isinstance(value, float) and math.isnan(value)) else str(value)


def _gap_tails_block() -> str:
    frame = _gap_table(GAP_TAILS)
    levels = frame[frame["kind"] == "level"]
    lines = [
        ("The Table 1 distribution rows are the fully-invested monthly series; every "
         "moment below is `project.evaluation.summary_stats` on that series, the "
         "function the check itself uses."),
        "",
    ]
    if not levels.empty:
        labels = {"top20": "top-20", "all": "all-column"}
        named = "; ".join(
            f"our {labels[row.portfolio]} return is "
            f"{_gap_metric(row.ours, row.metric)} against the paper's printed "
            f"{_gap_metric(row.paper, row.metric)}"
            for row in levels.itertuples())
        lines += [f"In January 1975 {named}.", ""]
    lines += ["| cell | ours | with the explanation | paper | gap closed |",
              "| --- | --- | --- | --- | --- |"]
    for row in frame[frame["kind"] != "level"].itertuples():
        label = f"{'top-20' if row.portfolio == 'top20' else row.portfolio} {row.metric}"
        explanation = _gap_text(row.explanation)
        if explanation:
            label += f" ({explanation})"
        lines.append(f"| {label} | {_gap_metric(row.ours, row.metric)} | "
                     f"{_gap_metric(row.explained, row.metric)} | "
                     f"{_gap_metric(row.paper, row.metric)} | {_gap_share(row.gap_closed)} |")
    lines += ["",
              ("Source: `results/replication/tables/gap_attribution_tails.csv`, written "
               "by `make benchmark`; paper values are Table 1 Panels A-B (p. 807) and "
               "Figure 2's digitised January 1975 bar "
               "(`report/replication/reference/figure2_bars.csv`).")]
    return "\n".join(lines)


def _gap_pairs_block() -> str:
    frame = _gap_table(GAP_PAIRS)
    eras = frame[frame["kind"] == "era"]
    windows = frame[frame["kind"] == "window"]
    decomposition = frame[frame["kind"] == "decomposition"]
    traded = frame[frame["kind"] == "pairs_traded"].iloc[0]
    documented = frame[frame["kind"] == "documented"]
    whole = windows[windows["group"] == "whole sample"].iloc[0]
    pairs_ratio = float(decomposition[decomposition["term"] == "ln(pairs ratio)"]["value"].iloc[0])
    lines = [
        ("Per cohort from the cache's `summary.json`: the formation universe size "
         "(`stocks`) and the pair count (`pairs`), averaged within each era. The paper "
         "prints no era split, so the last column compares each mean with the "
         "whole-sample 2,057 for orientation only."),
        "",
        "| era | cohorts | stocks per cohort | pairs per cohort | pairs vs 2,057 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in eras.itertuples():
        lines.append(f"| {row.group} | {int(row.n_cohorts)} | "
                     f"{row.stocks_per_cohort:,.2f} | {row.pairs_per_cohort:,.2f} | "
                     f"{row.pct_vs_paper:+.1f}% |")
    lines += [
        "",
        ("The exact decomposition of the whole-sample gap, against the paper's 2,317 "
         "stocks and 2,057 pairs:"),
        "",
        (f"`ln({whole.pairs_per_cohort:,.2f} / {whole.paper_reference:,.0f}) = "
         f"ln({whole.stocks_per_cohort:,.2f} / 2,317) + "
         f"ln({whole.pairs_per_cohort / whole.stocks_per_cohort:.9f} / "
         f"{whole.paper_reference / 2317.0:.9f}) = {pairs_ratio:.6f}`"),
        "",
        "| term | value |",
        "| --- | --- |",
    ]
    for row in decomposition.itertuples():
        value = float(row.value)
        shown = "0.000000" if row.term == "residual" and abs(value) < 5e-13 else f"{value:.6f}"
        lines.append(f"| {row.term} | {shown} |")
    lines += [
        "",
        "The edition windows the docs compare:",
        "",
        "| window | cohorts | pairs per cohort | reference | gap |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in windows.itertuples():
        lines.append(f"| {row.group} | {int(row.n_cohorts)} | "
                     f"{row.pairs_per_cohort:,.2f} | {row.paper_reference:,.0f} | "
                     f"{row.pct_vs_paper:+.1f}% |")
    lines += [
        "",
        (f"Pairs traded (the all portfolio's pairs opened under the one-day wait): "
         f"{traded.pairs_per_cohort:,.2f} against the paper's "
         f"{traded.paper_reference:,.2f} ({traded.pct_vs_paper:+.1f}%)."),
        "",
        ("Measured levers, as documented (each needs a cache rebuild or a CRSP edition "
         "we do not hold, so none is recomputed here):"),
        "",
        "| lever | count | source |",
        "| --- | --- | --- |",
    ]
    for row in documented.itertuples():
        lines.append(f"| {row.term} | {row.value} | {row.source} |")
    lines += ["",
              ("Source: `$REPL/vol_common/cohorts/*/summary.json` and "
               "`results/replication/tables/gap_attribution_pairs.csv`, written by "
               "`make benchmark`.")]
    return "\n".join(lines)


def _page_block_builders():
    return {
        "gap-tails": _gap_tails_block,
        "gap-pairs": _gap_pairs_block,
    }


def sync_page_blocks(path, builders, check: bool = False) -> list[str]:
    """Rewrite one report page's generated blocks; return the names that changed.

    The sibling of :func:`sync_readme_blocks` for pages outside README.md. With
    ``check`` nothing is written, so a caller can fail when the page is stale.
    """
    path = Path(path)
    if not path.exists():
        raise SystemExit(f"{path} not found")
    text = path.read_text(encoding="utf-8")
    present = set(re.findall(r"<!-- generated:([\w-]+) -->", text))
    missing = sorted(set(builders) - present)
    if missing:
        raise SystemExit(f"{path.name} has no generated block(s) {missing}; "
                         "add the marker lines")
    changed: list[str] = []

    def replace(match: re.Match) -> str:
        name = match.group("name")
        if name not in builders:
            raise SystemExit(f"{path.name} has an unknown generated block {name!r}; "
                             f"known: {', '.join(builders)}")
        body = builders[name]()
        if body != match.group("body"):
            changed.append(name)
        return match.group(1) + body + match.group(4)

    new_text = GENERATED_BLOCK.sub(replace, text)
    if not check and changed:
        path.write_text(new_text, encoding="utf-8")
    return changed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    # Kept for the Makefile's ``make outputs`` step, which spelled this refresh
    # --outputs; the flag no longer copies anything into report/.
    parser.add_argument("--outputs", action="store_true",
                        help="refresh the generated stamps and columns after make outputs")
    parser.add_argument("--readme", action="store_true",
                        help="rewrite README.md's <!-- generated:... --> blocks from repo files")
    parser.add_argument("--check", action="store_true",
                        help="write nothing and exit 1 if a generated block would change")
    args = parser.parse_args()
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
    if args.check:
        changed = sync_page_blocks(GAPS_MD, _page_block_builders(), check=True)
        if changed:
            print(f"GAPS.md would change: {', '.join(changed)}")
            return 1
        print("GAPS.md is up to date")
        return 0
    check = read_check()
    sync_readme(check)
    sync_coverage(check)
    changed = sync_page_blocks(GAPS_MD, _page_block_builders())
    print(f"docs_sync: stamp {_stamp_lines(check)}")
    print(f"GAPS.md: updated {', '.join(changed)}" if changed else "GAPS.md: unchanged")
    return 0


if __name__ == "__main__":
    sys.exit(main())
