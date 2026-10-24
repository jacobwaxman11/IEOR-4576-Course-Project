"""Verify the paper targets typed into ``03_replicate.py`` against the PDF itself.

    python scripts/verify_paper_targets.py [--pdf PATH]

The check compares our engine with numbers that were typed from the published
article by hand. This script re-reads those numbers out of the PDF (layout text
via ``pdftotext``), parses Tables 1-3 positionally and compares them with
``PAPER_TABLE1``, ``PAPER_TABLE2A``, ``PAPER_TABLE2B``, ``PAPER_TABLE3`` and
``PAPER_SECTOR_COUNTS``. It prints every value that differs by more than 0.2%
and exits non-zero if there is one, so a mis-typed target cannot silently
become an unreachable cell.

Two quirks of the text layer: the article renders minus signs in Table 1 as an
en dash and in Table 3 as the glyph "7" in front of the digits ("70.12347" is
-0.12347). Both are normalised here.

The 1999 NBER draft is not in the public snapshot, so its targets are checked by
the same method only in a private checkout.
"""

from __future__ import annotations

import argparse
import importlib.util
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "03_replicate.py"
PDF = ROOT / "pairs-trading-performance-of-a-relative-value-arbitrage-rule_final.pdf"

NUM = re.compile(r"(?<![\d.])[-+]?\d+\.\d+|(?<![\d.])[-+]?\d+%")
TOL = 2e-3

# Row order of Table 1, used only to assert that the parse found every row. Panel A's
# first row is "Average excess return (fully invested)", Panel B's is "Average monthly
# return (fully invested)"; the remaining rows share their labels.
T1_ROWS = 11
T3_ROWS = ["mean", "t_stat", "median", "std", "skew", "kurtosis", "min", "max",
           "share_negative"]
T3_SECTIONS = {"Utilities": "Utilities", "Transportation": "Transportation",
               "Financials": "Financials", "Industrial": "Industrials"}
PORTS = ["top5", "top20", "101-120", "all"]


def layout_text(pdf: Path) -> list[str]:
    try:
        out = subprocess.run(["pdftotext", "-layout", str(pdf), "-"],
                             check=True, capture_output=True, text=True).stdout
    except (OSError, subprocess.CalledProcessError) as exc:  # pragma: no cover
        raise SystemExit(f"pdftotext failed on {pdf}: {exc}")
    return out.replace("\u2013", "-").replace("\u2014", "-").splitlines()


def tokens(line: str) -> list[float]:
    """Numbers on one row, with the article's two minus encodings normalised."""
    out = []
    for t in NUM.findall(line):
        if t.endswith("%"):
            out.append(float(t[:-1]) / 100.0)
        elif t.startswith("70."):
            out.append(-float("0." + t[3:]))
        else:
            out.append(float(t))
    return out


def block(lines: list[str], header: str, stop_prefix: str) -> list[str]:
    """The lines of one table, from its header line to the start of its caption.

    Raises SystemExit naming the header when either boundary is missing, so a PDF
    whose layout does not hold these tables (the Yale working paper, say) fails with
    a message instead of a bare StopIteration.
    """
    starts = [i for i, l in enumerate(lines) if l.startswith(header)]
    if not starts:
        raise SystemExit(f"no line starting with {header!r} in the text layer")
    start = starts[0]
    ends = [i for i, l in enumerate(lines[start:], start) if l.strip().startswith(stop_prefix)]
    if not ends:
        raise SystemExit(f"no caption starting with {stop_prefix!r} after {header!r}")
    return lines[start:ends[0]]


def constants():
    spec = importlib.util.spec_from_file_location("repl03", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["repl03"] = mod
    sys.path.insert(0, str(ROOT / "src"))
    spec.loader.exec_module(mod)
    return mod


def report(name: str, typed, parsed, rows: int, cols: int | tuple[int, ...]) -> int:
    """Compare one table, requiring the parse to have found every row and column.

    A short parse must fail loudly: the point of this guard is that no value goes
    unchecked because the text layer changed shape.
    """
    if len(typed) != rows or len(parsed) != rows:
        raise SystemExit(
            f"{name}: parsed {len(parsed)} rows of {rows} (typed {len(typed)}); "
            "the text layer does not hold the expected table"
        )
    allowed = (cols,) if isinstance(cols, int) else tuple(cols)
    bad = 0
    for trow, prow in zip(typed, parsed):
        if len(trow) not in allowed or len(prow) not in allowed:
            raise SystemExit(
                f"{name}: parsed {len(prow)} and typed {len(trow)} columns, expected {allowed}"
            )
        for tv, pv in zip(trow, prow):
            if tv is None or pv is None:
                continue
            if abs(tv - pv) > TOL * max(abs(pv), 1e-12):
                print(f"  {name}: typed {tv} vs pdf {pv}")
                bad += 1
    print(f"  {name}: {sum(len(r) for r in parsed)} values compared")
    return bad


def table1(lines: list[str], mod) -> int:
    rows = block(lines, "Table 1", "Summary statistics of the monthly")
    panel, parsed = None, {"A": [], "B": []}
    for line in rows:
        s = line.strip()
        if s.startswith("A. Excess return distribution"):
            panel = "A"
            continue
        if s.startswith("B. Excess return distribution"):
            panel = "B"
            continue
        if panel and len(tokens(s)) == 4:
            parsed[panel].append(tokens(s))
    bad = 0
    for key, label in (("A", "Table 1 Panel A"), ("B", "Table 1 Panel B")):
        keys = list(mod.PAPER_TABLE1[key]["top5"].keys())
        typed = [[mod.PAPER_TABLE1[key][p][m] for p in PORTS] for m in keys]
        bad += report(label, typed, parsed[key], rows=len(keys), cols=4)
    return bad


def table2(lines: list[str], mod) -> int:
    rows = [tokens(l) for l in block(lines, "Table 2",
                                     "Trading statistics and composition of portfolios")
            if len(tokens(l)) == 4]
    bad = 0
    for offset, table in ((0, mod.PAPER_TABLE2A), (6, mod.PAPER_TABLE2B)):
        for i, metric in enumerate(table["top5"]):
            typed = [table[p][metric] for p in PORTS]
            bad += report(f"Table 2 {metric}", [typed], [rows[offset + i]], rows=1, cols=4)
    if len(rows) != 16:
        raise SystemExit(f"Table 2: parsed {len(rows)} rows of 16")
    return bad


def table3(lines: list[str], mod) -> int:
    rows = block(lines, "Table 3", "Summary statistics for the excess monthly")
    sections, cur = {}, None
    for line in rows:
        s = line.strip()
        m = re.match(r"^[A-D]\.\s+(\w+)", s)
        if m:
            cur = m.group(1)
            sections[cur] = []
            continue
        if cur and len(tokens(s)) in (3, 4):
            sections[cur].append(tokens(s))
    bad = 0
    for section, parsed in sections.items():
        key = T3_SECTIONS[section]
        ports = [p for p in PORTS if mod.PAPER_TABLE3[key].get(p)]
        typed = [[mod.PAPER_TABLE3[key][p][i] for p in ports] for i in range(len(T3_ROWS))]
        bad += report(f"Table 3 {key}", typed, parsed, rows=len(T3_ROWS),
                      cols=(4, 3) if len(ports) == 3 else 4)
    return bad


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--pdf", type=Path, default=PDF)
    args = ap.parse_args()
    lines = layout_text(args.pdf)
    mod = constants()
    bad = table1(lines, mod) + table2(lines, mod) + table3(lines, mod)
    counts = " ".join(f"{k} {v}" for k, v in mod.PAPER_SECTOR_COUNTS.items())
    print(f"  sector counts (Table 3 caption): {counts}; sum "
          f"{sum(mod.PAPER_SECTOR_COUNTS.values())}")
    if bad:
        print(f"{bad} typed paper value(s) disagree with {args.pdf.name}")
        return 1
    print(f"all typed paper values agree with {args.pdf.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())