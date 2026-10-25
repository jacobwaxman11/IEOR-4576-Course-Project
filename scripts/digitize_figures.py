"""Digitize Figure 2 (monthly bars) and Figure 3 (cumulative curves) of the RFS article.

The two figures are embedded as 150-dpi rasters, so the only way to compare them with
our series is to read them back. This script does that once and writes the result to
``report/replication/reference/`` so the check can print the comparison without the PDF.

Calibration, and why it is not free-hand: the figures carry no machine-readable axis
labels, so Figure 2's scale is fixed by the paper's own Table 1 Panel A top-20 maximum
(the tallest bar) and Figure 3's is fixed by its last point (an index level). Both are
stated in the output so the reading can be checked.

    python scripts/digitize_figures.py [--pdf PATH] [--out DIR]

Writes ``figure2_bars.csv`` (474 rows: month, value) and ``figure3_upper.csv`` (474 rows:
month, index level, normalised to end at 1).
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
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
    zero = float(np.mean(inner))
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


def figure3(path: Path) -> pd.DataFrame:
    """The upper of the two curves, as a level normalised to end at 1.

    Figure 3 has no boxed frame and its axis labels are pixels, not text, so neither
    the level nor the y scale is recoverable. What is usable is the shape: the topmost
    ink in each column is the higher of the two cumulative curves, and normalising it
    to its last value compares growth paths.
    """
    from PIL import Image

    a = np.asarray(Image.open(path).convert("L")).astype(int)
    dark = a < 160
    rows = dark.sum(axis=1)
    cols = dark.sum(axis=0)
    top = int(np.flatnonzero(rows > 0.6 * a.shape[1]).min())          # the top rule
    x_lo = int(np.flatnonzero(cols > 0)[0]) + 60                      # past the tick labels
    x_hi = int(np.flatnonzero(cols > 0)[-1])
    y_lo, y_hi = top + 3, int(np.flatnonzero(rows > 0)[-1]) - 40      # above the x labels
    upper = []
    for c in range(x_lo, x_hi + 1):
        col = np.flatnonzero(dark[:, c])
        col = col[(col > y_lo) & (col < y_hi)]
        upper.append(float(col.min()) if len(col) else np.nan)
    xs = np.arange(x_lo, x_hi + 1, dtype=float)
    ys = np.array(upper)
    ok = np.isfinite(ys)
    if ok.sum() < 50:
        raise SystemExit("Figure 3: too few columns with ink to digitise")
    ys = np.interp(xs, xs[ok], ys[ok])
    height = (ys.max() + 1.0) - ys
    # median-smooth over five columns: the line is two pixels thick and the raster is
    # anti-aliased, so single-column readings jump; a legend inside the plot sits below
    # the curve and never becomes the topmost ink
    height = pd.Series(height).rolling(5, center=True, min_periods=1).median().to_numpy()
    level = height / height[-1]
    edges = np.linspace(xs.min(), xs.max() + 1, MONTHS + 1)
    months = pd.period_range(FIRST_MONTH, periods=MONTHS, freq="M")
    out = []
    for i in range(MONTHS):
        lo, hi = edges[i], edges[i + 1]
        sel = (xs >= lo) & (xs < hi)
        out.append(float(level[sel].mean()) if sel.any() else np.nan)
    frame = pd.DataFrame({"month": months.astype(str), "level": out})
    print(f"  Figure 3: plot box x {x_lo}-{x_hi}, y {y_lo}-{y_hi}; upper curve from row "
          f"{ys[0]:.0f} to {ys[-1]:.0f}, normalised to end at 1 (no axis labels to read)")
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
        f3 = figure3(files[1])
    f2.to_csv(args.out / "figure2_bars.csv", index=False)
    f3.to_csv(args.out / "figure3_upper.csv", index=False)
    print(f"wrote {args.out / 'figure2_bars.csv'} and {args.out / 'figure3_upper.csv'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())