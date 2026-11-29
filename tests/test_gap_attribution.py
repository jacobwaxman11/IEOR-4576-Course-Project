"""The gap-attribution module: hand-checked arithmetic, then the real claims.

The unit tests pin the two pieces of arithmetic the docs depend on:

* replacing one month of a series moves its kurtosis by an amount computed here by
  hand, through the same ``summary_stats`` the check uses;
* the pair-count log decomposition adds up to ``ln(ours / paper)`` exactly.

The integration test is skipped, with the reason, when the run's outputs are not
present. When they are, it recomputes every claim from ``monthly_returns.parquet``
and the cohort cache, compares the result with the tables the driver wrote, and
requires the two generated ``GAPS.md`` blocks to agree with those tables
(``docs_sync --check``).
"""

from __future__ import annotations

import importlib.util
import math
import os
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

from project.gap_attribution import (
    DOCUMENTED_LEVERS,
    ERA_GROUPS,
    WINDOW_END,
    WINDOW_START,
    gap_closed,
    log_decomposition,
    moment_after_replacement,
    moment_after_window_removal,
    pair_attribution,
    tail_attribution,
)
from project.paths import ROOT

REPLICATION_TABLES = ROOT / "results" / "replication" / "tables"
TAILS = REPLICATION_TABLES / "gap_attribution_tails.csv"
PAIRS = REPLICATION_TABLES / "gap_attribution_pairs.csv"
MONTHLY = REPLICATION_TABLES / "monthly_returns.parquet"
GAPS = ROOT / "report" / "replication" / "GAPS.md"


def _series(values: list[float], start: str = "2000-01-31") -> pd.Series:
    return pd.Series(values, index=pd.date_range(start, periods=len(values), freq="ME"))


def _replication_root() -> Path:
    env = os.environ.get("REPL") or os.environ.get("GGR_SHARED_REPLICATION")
    return Path(env) if env else ROOT / "data" / "processed" / "replication"


def _cohorts_root() -> Path:
    return _replication_root() / "vol_common" / "cohorts"


# --------------------------------------------------------------------------------------
# Arithmetic, with the numbers written out
# --------------------------------------------------------------------------------------
def test_replacing_one_month_moves_kurtosis_by_the_hand_computed_amount():
    """[0, 0, 1, 1] has kurtosis 1.0; setting its last month to 3 gives 2.0.

    Original: mean 0.5, m2 = (4 x 0.25) / 4 = 0.25, m4 = (4 x 0.0625) / 4 = 0.0625,
    so kurtosis = 0.0625 / 0.25**2 = 1.0.
    Patched:  mean 1.0, m2 = (1 + 1 + 0 + 4) / 4 = 1.5, m4 = (1 + 1 + 0 + 16) / 4 = 4.5,
    so kurtosis = 4.5 / 1.5**2 = 2.0, and skewness = 1.5 / 1.5**1.5 = 0.8164965809.
    """
    series = _series([0.0, 0.0, 1.0, 1.0])
    assert moment_after_replacement(series, series.index[-1], 1.0, "kurtosis",
                                    nw_lags=0) == pytest.approx(1.0)
    assert moment_after_replacement(series, series.index[-1], 3.0, "kurtosis",
                                    nw_lags=0) == pytest.approx(2.0)
    assert moment_after_replacement(series, series.index[-1], 3.0, "skewness",
                                    nw_lags=0) == pytest.approx(1.5 / 1.5 ** 1.5)
    # the helper must not rewrite the caller's series
    assert series.iloc[-1] == 1.0


def test_window_removal_drops_only_the_named_months():
    """1998-11, 1998-12, 1999-01, 1999-02: dropping 1999 leaves the two zeros."""
    series = _series([0.0, 0.0, 1.0, 1.0], start="1998-11-30")
    assert moment_after_window_removal(series, WINDOW_START, WINDOW_END, "maximum",
                                       nw_lags=0) == 0.0
    assert moment_after_window_removal(series, WINDOW_START, WINDOW_END, "minimum",
                                       nw_lags=0) == 0.0


def test_gap_closed_is_the_share_of_the_gap():
    """(explained - ours) / (paper - ours): 0.5 closes half, 1.5 overshoots, -0.5 moves away."""
    assert gap_closed(1.0, 2.0, 3.0) == pytest.approx(0.5)
    assert gap_closed(1.0, 4.0, 3.0) == pytest.approx(1.5)
    assert gap_closed(1.0, 0.0, 3.0) == pytest.approx(-0.5)
    assert math.isnan(gap_closed(1.0, 1.0, 1.0))


def test_log_decomposition_adds_up_exactly():
    """2,009 pairs from 2,293 stocks against the paper's 2,057 from 2,317.

    ln(2009 / 2057) = -0.0236440793
    ln(2293 / 2317) = -0.0103772798
    ln((2009 / 2293) / (2057 / 2317)) = -0.0132667995
    and the two terms sum to the total with no residual.
    """
    parts = log_decomposition(2293.0, 2009.0, 2317.0, 2057.0)
    assert parts["total"] == pytest.approx(math.log(2009.0 / 2057.0), abs=1e-15)
    assert parts["stocks"] == pytest.approx(math.log(2293.0 / 2317.0), abs=1e-15)
    assert parts["pairs_per_stock"] == pytest.approx(
        math.log((2009.0 / 2293.0) / (2057.0 / 2317.0)), abs=1e-15)
    assert parts["stocks"] + parts["pairs_per_stock"] == pytest.approx(parts["total"], abs=1e-15)
    assert parts["residual"] == pytest.approx(0.0, abs=1e-15)


# --------------------------------------------------------------------------------------
# The claims against the run's own outputs
# --------------------------------------------------------------------------------------
def _docs_sync():
    path = ROOT / "scripts" / "docs_sync.py"
    spec = importlib.util.spec_from_file_location("docs_sync_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _skip_without_results() -> None:
    missing = [path for path in (TAILS, PAIRS, MONTHLY, _cohorts_root())
               if not path.exists()]
    if missing:
        pytest.skip("gap-attribution outputs are absent; run `make benchmark` first "
                    "(missing: " + ", ".join(str(path) for path in missing) + ")")


def _rows(frame: pd.DataFrame, key_columns: tuple[str, ...]) -> dict[tuple, dict]:
    out: dict[tuple, dict] = {}
    for record in frame.to_dict("records"):
        key = tuple("" if pd.isna(record[column]) else str(record[column])
                    for column in key_columns)
        out[key] = record
    return out


def _assert_same_numbers(computed: pd.DataFrame, written: pd.DataFrame,
                         key_columns: tuple[str, ...], numeric_columns: tuple[str, ...]) -> None:
    left = _rows(computed, key_columns)
    right = _rows(written, key_columns)
    assert set(left) == set(right), "the driver's table has different claims from a fresh run"
    for key in left:
        for column in numeric_columns:
            expected, actual = left[key][column], right[key][column]
            if expected is None or (isinstance(expected, float) and math.isnan(expected)):
                assert actual is None or (isinstance(actual, float) and math.isnan(actual)), key
            else:
                assert float(actual) == pytest.approx(float(expected), rel=1e-9, abs=1e-12), (
                    key, column)


def test_every_documented_claim_is_recomputed_and_agrees_with_the_blocks():
    _skip_without_results()
    from project.replicate import PAPER_TABLE1, PAPER_UNIVERSE

    monthly = pd.read_parquet(MONTHLY)
    tails = tail_attribution(monthly, PAPER_TABLE1)
    pairs = pair_attribution(_cohorts_root(), PAPER_UNIVERSE)

    # 1. The tables the driver wrote are a fresh run of the same claims.
    _assert_same_numbers(tails, pd.read_csv(TAILS),
                         ("kind", "portfolio", "wait", "metric"),
                         ("ours", "explained", "paper", "gap_closed"))
    _assert_same_numbers(pairs, pd.read_csv(PAIRS),
                         ("kind", "group", "term"),
                         ("n_cohorts", "stocks_per_cohort", "pairs_per_cohort",
                          "paper_reference", "pct_vs_paper"))
    written_pairs = pd.read_csv(PAIRS)
    for record in pairs.to_dict("records"):
        if record["kind"] != "decomposition":
            continue
        match = written_pairs[(written_pairs["kind"] == "decomposition")
                              & (written_pairs["term"] == record["term"])]
        assert len(match) == 1
        assert float(match["value"].iloc[0]) == pytest.approx(float(record["value"]), rel=1e-9)

    # 2. The claim registry covers every claim the docs state, and the arithmetic
    #    behind each row is an identity rather than a second moment formula.
    assert {row["kind"] for row in tails.to_dict("records")} == {"level", "moment", "current"}
    assert {row["kind"] for row in pairs.to_dict("records")} == {
        "era", "window", "decomposition", "pairs_traded", "documented"}
    for record in tails.to_dict("records"):
        if record["kind"] == "moment":
            assert record["explained"] == pytest.approx(
                record["ours"] + record["gap_closed"] * (record["paper"] - record["ours"]),
                abs=1e-12)
    for record in pairs.to_dict("records"):
        if record["kind"] == "era":
            assert record["n_cohorts"] > 0
    for name, _first, _last in ERA_GROUPS:
        assert name in set(pairs["group"])
    assert [lever for lever, _count, _source in DOCUMENTED_LEVERS] == list(pairs.loc[
        pairs["kind"] == "documented", "term"])

    # 3. Both generated blocks are the ones the tables render.
    docs_sync = _docs_sync()
    assert docs_sync.sync_page_blocks(GAPS, docs_sync._page_block_builders(),
                                      check=True) == []


def test_docs_sync_check_passes_from_the_command_line():
    _skip_without_results()
    result = subprocess.run([sys.executable, "scripts/docs_sync.py", "--check"],
                            check=False, cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
