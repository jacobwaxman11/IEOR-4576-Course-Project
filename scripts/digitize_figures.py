"""Digitize Figure 2 (monthly bars) of the RFS article.

The two figures are embedded as 150-dpi rasters, so the only way to compare them with
our series is to read them back. This script does that once and writes the result to
``report/replication/reference/`` so the check can print the comparison without the PDF.

Calibration, and why it is not free-hand: the figures carry no machine-readable axis
labels, so Figure 2's scale is fixed by the paper's own Table 1 Panel A top-20 maximum
(the tallest bar) and Figure 3's is fixed by its last point (an index level). Both are
stated in the output so the reading can be checked.

    python scripts/digitize_figures.py [--pdf PATH] [--out DIR]

Writes ``figure2_bars.csv`` (474 rows: month, up, down).

Figure 3 is deliberately not digitised: it draws two unlabelled curves across in-plot labels
and its axis carries no machine-readable numbers, and two different readings of it (a
topmost-ink envelope and a two-track tracker) disagreed about the post-1987 path by more than
fifty percentage points. What it plots is the same monthly returns as Table 1 Panel A, which
the check scores, so nothing is lost by leaving the picture alone. Figure 4 prints its six
correlations in the paper's text, and the check compares those directly.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
PDF = ROOT / "pairs-trading-performance-of-a-relative-value-arbitrage-rule_final.pdf"
OUT = ROOT / "report" / "replication" / "reference"

#: Table 1 Panel A, top 20, maximum: the tallest bar of Figure 2.
PAPER_TOP20_MAX = 0.13295
#: Table 1 Panel A, top 20, mean and median: what the digitised bars should average.
PAPER_TOP20_MEAN = 0.01436
PAPER_TOP20_MEDIAN = 0.01235
MONTHS = 474
FIRST_MONTH = "1963-07"


def extract_images(pdf: Path, workdir: Path) -> list[Path]:
    """The two figure rasters of page 21 (Figure 2 then Figure 3), as PNGs."""
    out = subprocess.run(
        ["pdfimages", "-f", "21", "-l", "21", "-png", str(pdf), str(workdir / "fig")],
        check=True, capture_output=True, text=True)
    files = sorted(workdir.glob("fig-*.png"))
    if len(files) != 2:
        raise SystemExit(f"expected two figure rasters on page 21, found {len(files)}")
    return files


def frame_and_axis(a: np.ndarray) -> tuple[int, int, int, int, float]:
    """Plot frame (x0, x1, y0, y1) and the zero row, from the rules drawn in the figure."""
    dark = a < 160
    rows = dark.sum(axis=1)
    cols = dark.sum(axis=0)
    wide = np.flatnonzero(rows > 0.85 * a.shape[1])
    tall = np.flatnonzero(cols > 0.5 * a.shape[0])
    if wide.size < 2 or tall.size < 2:
        raise SystemExit("could not find the plot frame (horizontal/vertical rules)")
    y_top, y_bot = int(wide.min()), int(wide.max())
    x0, x1 = int(tall.min()), int(tall.max())
    inner = [int(r) for r in wide if y_top < r < y_bot]
    if len(inner) < 2:
        raise SystemExit("could not find the zero rule inside the frame")
    # The rule is 3 px thick and the bars sit *on* its lower edge: most columns end
    # exactly there, which is the baseline the extents must be measured from.
    region = (inner[0] - 4, inner[-1] + 4)
    bottom = Counter()
    for c in range(x0 + 2, x1 - 1):
        col = np.flatnonzero(a[:, c] < 160)
        col = col[(col > y_top + 1) & (col < y_bot - 1)]
        if 0 < len(col) <= 0.6 * (y_bot - y_top):
            bottom[int(col.max())] += 1
    near = {r: n for r, n in bottom.items() if region[0] <= r <= region[1]}
    zero = float(max(near, key=near.get)) if near else float(np.mean(inner))
    return x0, x1, y_top, y_bot, zero


def figure2(path: Path) -> pd.DataFrame:
    from PIL import Image

    a = np.asarray(Image.open(path).convert("L")).astype(int)
    x0, x1, y_top, y_bot, zero = frame_and_axis(a)
    dark = a < 160
    up, down = {}, {}
    for c in range(x0 + 2, x1 - 1):
        col = np.flatnonzero(dark[:, c])
        col = col[(col > y_top + 1) & (col < y_bot - 1)]
        if len(col) == 0 or len(col) > 0.6 * (y_bot - y_top):
            continue  # blank, or part of a rule rather than a bar
        up[c] = max(zero - col.min(), 0.0)
        down[c] = max(col.max() - zero, 0.0)
    tallest = max(up.values())
    scale = tallest / PAPER_TOP20_MAX
    values = {c: (up[c] if up[c] >= down[c] else -down[c]) / scale for c in up}
    cols = np.array(sorted(up))
    ups = np.array([up[c] for c in cols]) / scale
    downs = np.array([down[c] for c in cols]) / scale
    # 474 months across the plot. The raster gives 1.19 columns per bar, so a month's
    # columns are shared with its neighbours; the largest extent of each direction is
    # the honest per-month reading, and both directions are kept because a column can
    # carry a tall positive bar and a small negative one at once.
    edges = np.linspace(cols.min(), cols.max() + 1, MONTHS + 1)
    months = pd.period_range(FIRST_MONTH, periods=MONTHS, freq="M")
    rows = []
    for i in range(MONTHS):
        lo, hi = edges[i], edges[i + 1]
        sel = (cols >= lo) & (cols < hi)
        rows.append((float(ups[sel].max()) if sel.any() else np.nan,
                     float(downs[sel].max()) if sel.any() else np.nan))
    out_up = [r[0] for r in rows]
    out_down = [r[1] for r in rows]
    frame = pd.DataFrame({"month": months.astype(str), "up": out_up, "down": out_down})
    print(f"  Figure 2: x {x0}-{x1}, zero row {zero:.1f}, {tallest:.1f}px = "
          f"{PAPER_TOP20_MAX:.3%} (Table 1 Panel A top-20 maximum)")
    big = frame[frame["up"] > frame["down"]]
    print(f"  digitised bars: tallest {frame['up'].max():.3%} in "
          f"{frame.loc[frame['up'].idxmax(), 'month']}, deepest {frame['down'].max():.3%} in "
          f"{frame.loc[frame['down'].idxmax(), 'month']}; mean |bar| "
          f"{frame[['up', 'down']].max(axis=1).mean():.4%} (paper |mean| {PAPER_TOP20_MEAN:.4%})")
    return frame


def _runs(rows: np.ndarray) -> list[tuple[int, int]]:
    """Contiguous ink runs in one column (a two-pixel line merges into one run)."""
    if len(rows) == 0:
        return []
    out, cur = [], [rows[0]]
    for r in rows[1:]:
        if r - cur[-1] <= 2:
            cur.append(r)
        else:
            out.append((cur[0], cur[-1]))
            cur = [r]
    out.append((cur[0], cur[-1]))
    return out


def figure3_curves(path: Path) -> pd.DataFrame:
    """Figure 3's two curves, followed by continuity from a stable start column.

    The figure has no axis lines, no readable axis labels, and a legend printed *inside*
    the plot, so neither the plot box nor the y scale can be recovered. What can be
    followed is the pair of curves: the tracking starts at the first column where twelve
    consecutive columns carry exactly two thin ink runs (left of the legend, where the two
    curves are unambiguous), then takes from each column the run nearest the previous
    position, rejecting a jump of more than 40 rows as text rather than a curve.

    Reading the top two runs per column instead was tried and is wrong: the legend's text
    runs replace the curves where it sits, which produced a post-1987 path 60% below the
    1987 peak against 4% for this tracker (REVIEW_NOTES section 38).

    Returns 474 rows of month, upper, lower on a pixel scale, each shifted to start at 1
    so that growth paths, which is all the figure supports, are comparable.
    """
    from PIL import Image

    a = np.asarray(Image.open(path).convert("L")).astype(int)
    dark = a < 160
    height, width = dark.shape
    thin: dict[int, list[float]] = {}
    for c in range(width):
        col = np.flatnonzero(dark[:, c])
        col = col[(col > 8) & (col < height - 52)]
        thin[c] = [(_r[0] + _r[1]) / 2.0 for _r in _runs(col) if _r[1] - _r[0] <= 6]
    start = next((c for c in range(20, width - 20)
                  if all(len(thin[c + k]) == 2 for k in range(12))), None)
    if start is None:
        raise SystemExit("Figure 3: no column run of twelve with exactly two curves")
    tracks: dict[int, list[float]] = {0: [], 1: []}
    xs: list[int] = []
    prev = list(thin[start])
    for c in range(start, width):
        runs = thin[c]
        if len(runs) >= 2:
            chosen = []
            for guess in prev:
                cand = min(runs, key=lambda v: abs(v - guess))
                chosen.append(cand if abs(cand - guess) <= 40 else np.nan)
            if chosen[0] == chosen[1]:
                others = [v for v in runs if v != chosen[0]]
                if others:
                    chosen[1] = min(others, key=lambda v: abs(v - chosen[0]))
            prev = [chosen[0] if np.isfinite(chosen[0]) else prev[0],
                    chosen[1] if np.isfinite(chosen[1]) else prev[1]]
            for k in range(2):
                tracks[k].append(chosen[k])
            xs.append(c)
        else:
            for k in range(2):
                tracks[k].append(np.nan)
            xs.append(c)
    xs = np.asarray(xs, dtype=float)
    edges = np.linspace(xs.min(), xs.max() + 1, MONTHS + 1)
    months = pd.period_range(FIRST_MONTH, periods=MONTHS, freq="M")
    out = {"month": months.astype(str)}
    for name, values in zip(("upper", "lower"), tracks.values()):
        v = pd.Series(values, dtype=float).interpolate(limit_direction="both")
        v = v.rolling(7, center=True, min_periods=1).median().to_numpy()
        level = -v                                   # a lower row is a higher level
        monthly = []
        for i in range(MONTHS):
            sel = (xs >= edges[i]) & (xs < edges[i + 1])
            monthly.append(float(np.nanmean(level[sel])) if sel.any() else np.nan)
        series = pd.Series(monthly, dtype=float).interpolate(limit_direction="both")
        out[name] = series - series.iloc[0] + 1.0    # each track starts at 1
    frame = pd.DataFrame(out)
    rise = {k: float(frame[k].iloc[-1] - 1.0) for k in ("upper", "lower")}
    print(f"  Figure 3: tracked from column {start} to {int(xs.max())}; both tracks start at 1 "
          f"and rise {rise['upper']:.0f} and {rise['lower']:.0f} pixel units")
    return frame


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--pdf", type=Path, default=PDF)
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        files = extract_images(args.pdf, Path(tmp))
        f2 = figure2(files[0])
        f3 = figure3_curves(files[1])
    f2.to_csv(args.out / "figure2_bars.csv", index=False)
    f3.to_csv(args.out / "figure3_curves.csv", index=False)
    print(f"wrote {args.out / 'figure2_bars.csv'} and {args.out / 'figure3_curves.csv'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())