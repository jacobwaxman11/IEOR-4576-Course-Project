"""The digitised figures: two committed fixtures that the check prints against our series.

Text only - no PDF, no data - so this runs everywhere. It guards the calibration anchor
(Figure 2's tallest bar is the paper's Table 1 Panel A top-20 maximum) and the shape of
what the digitizer wrote, because both are read by `_figure_comparison` in the driver.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REF = ROOT / "report" / "replication" / "reference"
MONTHS = 474
#: Table 1 Panel A, top 20, maximum: what the tallest bar of Figure 2 is set to.
PAPER_TOP20_MAX = 0.13295


def _bars() -> pd.DataFrame:
    frame = pd.read_csv(REF / "figure2_bars.csv")
    frame.index = pd.DatetimeIndex(pd.to_datetime(frame["month"]) + pd.offsets.MonthEnd(0))
    return frame


def test_figure2_covers_the_sample_and_every_bar_has_a_direction():
    bars = _bars()
    assert len(bars) == MONTHS
    assert bars.index[0].strftime("%Y-%m") == "1963-07"
    assert bars.index[-1].strftime("%Y-%m") == "2002-12"
    assert bars[["up", "down"]].notna().all().all()
    assert (bars[["up", "down"]] >= 0).all().all()
    assert (bars[["up", "down"]].max(axis=1) > 0).all()


def test_figure2_calibration_anchor_is_the_paper_top20_maximum():
    bars = _bars()
    assert bars["up"].max() == pytest.approx(PAPER_TOP20_MAX, rel=1e-6)
    # the tallest bar is the January 1975 month of Table 1's narrative, smeared by the
    # 1.19-columns-per-bar raster across its neighbours
    peak = bars["up"].idxmax()
    assert pd.Timestamp("1974-11-30") <= peak <= pd.Timestamp("1975-01-31")
    # the deepest month sits in the 1974 bear market, which the paper's text singles out
    assert pd.Timestamp("1973-12-31") <= bars["down"].idxmax() <= pd.Timestamp("1975-03-31")


def test_figure3_is_not_shipped():
    """Figure 3 is deliberately absent: two independent readings of its pixels disagreed.

    The figure prints no numbers and draws two unlabelled curves, so keeping a fixture for it
    would put an unreproducible series in the check. See REVIEW_NOTES section 38.
    """
    assert not (REF / "figure3_upper.csv").exists()
    assert not (REF / "figure3_curves.csv").exists()
