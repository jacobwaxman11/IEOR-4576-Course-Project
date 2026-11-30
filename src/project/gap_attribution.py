"""Attribute the replication's tail-moment and pair-count gaps to their stated causes.

The replication docs explain two families of gaps with numbers:

* the Table 1 tail moments, with named months and a named window - January 1975
  (the paper's printed top-20 maximum and "all" maximum) and the 1999-2002
  hold-out window (``report/replication/GAPS.md`` section 5 and the Q1/Q2 rows
  of its tracker);
* the average pair count, 2,009 against the paper's 2,057, with a stock/pair
  decomposition and a set of measured levers (``GAPS.md`` Q8, ``TBD.md`` T12,
  ``METHOD.md``'s pair-formation row).

This module recomputes each explanation from the run's own outputs, so a stale
hand-typed figure cannot survive a later convention change:

* **tails** - the monthly series the check's Table 1 distribution rows read
  (``results/replication/tables/monthly_returns.parquet``), summarised with
  :func:`project.evaluation.summary_stats`, the check's own moment function
  (never a second formula), before and after the named correction;
* **pairs** - each cohort cache's ``summary.json`` (formation universe size and
  pair count), averaged by era, with the exact log decomposition
  ``ln(ours / paper) = ln(stocks ratio) + ln(pairs-per-stock ratio)``.

The levers that would need a cache rebuild (a different share filter, a literal
no-trade screen, five convention readings) are carried as documented counts with
their source; they are measurements already recorded in the docs, not
recomputable from the shipped cache.

``write_gap_attribution`` writes ``gap_attribution_tails.csv`` and
``gap_attribution_pairs.csv`` beside the check's tables (called from the
``check`` step of :mod:`project.replicate`). ``scripts/docs_sync.py`` renders the
generated blocks in ``report/replication/GAPS.md`` from those two files.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd

from project.evaluation import summary_stats
from project.paths import ROOT

#: The paper's January 1975 bar in Figure 2 (``reference/figure2_bars.csv``); it
#: is also the printed Table 1 Panel A top-20 maximum (0.13295, p. 807).
JANUARY_1975 = pd.Timestamp("1975-01-31")

#: The paper's hold-out window, section 1.2 (p. 800): 1999-2002 inclusive.
WINDOW_START = pd.Timestamp("1999-01-01")
WINDOW_END = pd.Timestamp("2002-12-31")

#: The check's Table 1 distribution rows: fully invested (``T1_FI`` in the
#: driver) and no wait (Panel A).
T1_CAPITAL = "employed"

#: The digitised figures the paper's own tables are read beside.
REFERENCE_DIR = ROOT / "report" / "replication" / "reference"

#: The paper's printed pair and stock counts (Table 3 caption, Table 1 note),
#: and the 1999 draft's 408-cohort pair count and the paper's 474 cohorts, from
#: which the published edition's late count is implied (GAPS.md section 4).
PAPER_STOCKS_PER_COHORT = 2317.0
PAPER_PAIRS_PER_COHORT = 2057.0
PAPER_PAIRS_TRADED = 1944.22
DRAFT_PAIRS_PER_COHORT = 1870.0
DRAFT_COHORTS = 408
PAPER_COHORTS = 474

#: The check's summary row for each printed metric name.
_STAT_KEY = {
    "maximum": "max",
    "minimum": "min",
    "standard deviation": "std",
    "skewness": "skew",
    "kurtosis": "kurtosis",
    "share negative": "share_negative",
}

#: The three eras the task reports. Cohort months are ``YYYY-MM`` strings.
ERA_GROUPS = (
    ("pre-1983", "1963-01", "1982-12"),
    ("1983-1996", "1983-01", "1996-12"),
    ("1997-2002", "1997-01", "2002-12"),
)

#: The two edition windows the docs compare (GAPS.md section 4): the 1999
#: draft's 408 early cohorts and the published edition's 66 late ones.
WINDOW_GROUPS = (
    ("1963-07..1997-06 (the 1999 draft's 408 cohorts)", "1963-01", "1997-06",
     DRAFT_PAIRS_PER_COHORT, "GAPS.md section 4; REVIEW_NOTES 85"),
    ("1997-07..2002-12 (the published edition's 66 late cohorts)", "1997-07", "2002-12",
     None, "GAPS.md section 4; REVIEW_NOTES 85"),
    ("whole sample", "1963-01", "2002-12", PAPER_PAIRS_PER_COHORT, "Table 1 note (p. 807)"),
)

#: Every measured pair-count lever the docs name, as documented. Each needs a
#: cache rebuild (or a CRSP edition we do not hold), so it is carried as a
#: recorded measurement rather than recomputed here.
DOCUMENTED_LEVERS = (
    ("shares of beneficial interest added to the share filter",
     "2,034 pairs (Financials 376)",
     "GAPS.md Q8; REVIEW_NOTES round 5 (TBD T12)"),
    ("five convention readings",
     "2,006-2,016 pairs, 2.0-2.5% short of 2,057",
     "REVIEW_NOTES 100; TBD T12"),
    ("strict no-trade screen (a trade-flagged price on every formation day)",
     "1,563.8 pairs, 24.0% below 2,057",
     "REVIEW_NOTES 102; GAPS.md Q2"),
    ("25% frozen-days screen, 1974-12 formation",
     "555 of 2,626 stocks dropped (21%), about 1,590 pairs",
     "REVIEW_NOTES 48; GAPS.md Q2"),
    ("one pair per stock",
     "at most 0.5 pairs per stock",
     "METHOD.md pair-formation row"),
    ("stale-quote screen",
     ("late formation universes unchanged (2,661 -> 911 stocks in 1974-75; "
      "1984-85, 1994-95 and 2000-01 unchanged)"),
     "REVIEW_NOTES 98; TBD T12"),
)

TAIL_COLUMNS = ("kind", "portfolio", "wait", "metric", "explanation",
                "ours", "explained", "paper", "gap_closed", "source")
PAIR_COLUMNS = ("kind", "group", "n_cohorts", "stocks_per_cohort", "pairs_per_cohort",
                "paper_reference", "pct_vs_paper", "term", "value", "source")

#: One row per tail-moment claim the docs state. ``kind`` is ``level`` (our value
#: in the named month), ``moment`` (a moment with the named correction) or
#: ``current`` (a moment the prose quotes as it stands).
_TAIL_CLAIMS = (
    {"kind": "level", "portfolio": "top20", "wait": 0,
     "metric": "January 1975 return"},
    {"kind": "moment", "portfolio": "top20", "wait": 0, "metric": "maximum",
     "action": "replace"},
    {"kind": "moment", "portfolio": "top20", "wait": 0, "metric": "skewness",
     "action": "replace"},
    {"kind": "moment", "portfolio": "top20", "wait": 0, "metric": "kurtosis",
     "action": "replace"},
    {"kind": "level", "portfolio": "all", "wait": 0,
     "metric": "January 1975 return"},
    {"kind": "moment", "portfolio": "all", "wait": 0, "metric": "maximum",
     "action": "replace"},
    {"kind": "moment", "portfolio": "all", "wait": 0, "metric": "skewness",
     "action": "replace"},
    {"kind": "moment", "portfolio": "all", "wait": 0, "metric": "kurtosis",
     "action": "replace"},
    {"kind": "moment", "portfolio": "all", "wait": 0, "metric": "minimum",
     "action": "remove"},
    {"kind": "moment", "portfolio": "all", "wait": 0,
     "metric": "standard deviation", "action": "remove"},
    {"kind": "moment", "portfolio": "all", "wait": 0, "metric": "skewness",
     "action": "remove"},
    {"kind": "moment", "portfolio": "all", "wait": 0, "metric": "kurtosis",
     "action": "remove"},
    {"kind": "moment", "portfolio": "all", "wait": 0, "metric": "share negative",
     "action": "remove"},
    {"kind": "current", "portfolio": "all", "wait": 0, "metric": "minimum",
     "explanation": "current, no wait"},
    {"kind": "current", "portfolio": "all", "wait": 1, "metric": "minimum",
     "explanation": "current, one-day wait"},
)


def _january_top20(reference_dir: Path = REFERENCE_DIR) -> float:
    """The paper's January 1975 top-20 bar, digitised in ``reference/``."""
    path = Path(reference_dir) / "figure2_bars.csv"
    frame = pd.read_csv(path)
    rows = frame[frame["month"] == "1975-01"]
    if rows.empty:
        raise SystemExit(f"{path} has no 1975-01 bar")
    return float(rows["signed"].iloc[0])


def _series(monthly: pd.DataFrame, portfolio: str, wait: int,
            capital: str = T1_CAPITAL) -> pd.Series:
    """The check's monthly series for one Table 1 cell."""
    frame = monthly[(monthly["wait"] == wait) & (monthly["capital"] == capital)
                    & (monthly["portfolio"] == portfolio)]
    if frame.empty:
        raise SystemExit(f"monthly_returns has no wait={wait} {capital} {portfolio} series")
    index = pd.to_datetime(frame["month_end"])
    return pd.Series(frame["monthly_return"].to_numpy(dtype=float), index=index).sort_index()


def moment_after_replacement(series: pd.Series, month, value: float, metric: str,
                             *, nw_lags: int = 6) -> float:
    """``metric`` of ``series`` with one month set to ``value``.

    The moment comes from :func:`project.evaluation.summary_stats`, the function
    the check uses; this helper only changes one observation first.
    """
    patched = series.copy()
    stamp = pd.Timestamp(month)
    if stamp not in patched.index:
        raise SystemExit(f"series has no {stamp.date()} month to replace")
    patched.loc[stamp] = float(value)
    return float(summary_stats(patched, nw_lags=nw_lags)[_STAT_KEY[metric]])


def moment_after_window_removal(series: pd.Series, start, end, metric: str,
                                *, nw_lags: int = 6) -> float:
    """``metric`` of ``series`` with the months from ``start`` to ``end`` removed."""
    keep = series[(series.index < pd.Timestamp(start)) | (series.index > pd.Timestamp(end))]
    if keep.empty:
        raise SystemExit("window removal left no months")
    return float(summary_stats(keep, nw_lags=nw_lags)[_STAT_KEY[metric]])


def gap_closed(ours: float, explained: float, paper: float) -> float:
    """Share of the ours-to-paper gap an explanation closes (1.0 = all of it).

    ``(explained - ours) / (paper - ours)``: negative when the correction moves
    away from the paper and above 1 when it overshoots.
    """
    gap = float(paper) - float(ours)
    if gap == 0:
        return float("nan")
    return (float(explained) - float(ours)) / gap


def log_decomposition(ours_stocks: float, ours_pairs: float,
                      paper_stocks: float, paper_pairs: float) -> dict[str, float]:
    """The exact pair-count decomposition, in logs.

    ``ln(ours_pairs / paper_pairs) = ln(ours_stocks / paper_stocks)
    + ln((ours_pairs / ours_stocks) / (paper_pairs / paper_stocks))``.
    ``residual`` is the floating-point check that the two terms add to the total.
    """
    total = math.log(float(ours_pairs) / float(paper_pairs))
    stocks = math.log(float(ours_stocks) / float(paper_stocks))
    pairs_per_stock = math.log(
        (float(ours_pairs) / float(ours_stocks))
        / (float(paper_pairs) / float(paper_stocks))
    )
    return {"total": total, "stocks": stocks, "pairs_per_stock": pairs_per_stock,
            "residual": total - stocks - pairs_per_stock}


def _replacement(portfolio: str, paper_table1: dict, january_top20: float) -> float:
    """The paper's printed value for the named January 1975 month."""
    if portfolio == "top20":
        return january_top20
    if portfolio == "all":
        return float(paper_table1["A"]["all"]["max"])
    raise SystemExit(f"no January 1975 paper value for portfolio {portfolio!r}")


def _paper_value(paper_table1: dict, portfolio: str, wait: int, metric: str) -> float:
    panel = "A" if wait == 0 else "B"
    return float(paper_table1[panel][portfolio][_STAT_KEY[metric]])


def tail_attribution(monthly: pd.DataFrame, paper_table1: dict, *,
                     reference_dir: Path = REFERENCE_DIR,
                     nw_lags: int = 6) -> pd.DataFrame:
    """Every tail-moment claim the docs state, recomputed from ``monthly``.

    ``monthly`` is ``monthly_returns.parquet``; ``paper_table1`` is the driver's
    printed Table 1 (``PAPER_TABLE1``). Returns one row per claim with our
    moment, the moment after the named correction, the paper's printed value and
    the share of the gap the correction closes.
    """
    january_top20 = _january_top20(reference_dir)
    rows: list[dict] = []
    for claim in _TAIL_CLAIMS:
        portfolio, wait, metric = claim["portfolio"], int(claim["wait"]), claim["metric"]
        series = _series(monthly, portfolio, wait)
        kind = claim["kind"]
        if kind == "level":
            stamp = JANUARY_1975
            if stamp not in series.index:
                raise SystemExit(f"{portfolio} has no {stamp.date()} month")
            ours = float(series.loc[stamp])
            paper = _replacement(portfolio, paper_table1, january_top20)
            explained = float("nan")
            share = float("nan")
            source = ("Table 1 Panel A top-20 maximum (p. 807) and Figure 2's January 1975 "
                      "bar (reference/figure2_bars.csv)" if portfolio == "top20"
                      else "Table 1 Panel A 'all' maximum (p. 807)")
            explanation = ""
        elif kind == "current":
            ours = float(summary_stats(series, nw_lags=nw_lags)[_STAT_KEY[metric]])
            paper = _paper_value(paper_table1, portfolio, wait, metric)
            explained = float("nan")
            share = float("nan")
            source = "Table 1 Panel A/B (p. 807)"
            explanation = claim["explanation"]
        elif claim.get("action") == "replace":
            replacement = _replacement(portfolio, paper_table1, january_top20)
            ours = float(summary_stats(series, nw_lags=nw_lags)[_STAT_KEY[metric]])
            explained = moment_after_replacement(
                series, JANUARY_1975, replacement, metric, nw_lags=nw_lags)
            paper = _paper_value(paper_table1, portfolio, wait, metric)
            share = gap_closed(ours, explained, paper)
            source = ("Table 1 Panel A top-20 maximum (p. 807) and Figure 2's January 1975 "
                      "bar (reference/figure2_bars.csv)" if portfolio == "top20"
                      else "Table 1 Panel A 'all' maximum (p. 807)")
            explanation = f"January 1975 set to the paper's {100 * replacement:.2f}%"
        elif claim.get("action") == "remove":
            ours = float(summary_stats(series, nw_lags=nw_lags)[_STAT_KEY[metric]])
            explained = moment_after_window_removal(
                series, WINDOW_START, WINDOW_END, metric, nw_lags=nw_lags)
            paper = _paper_value(paper_table1, portfolio, wait, metric)
            share = gap_closed(ours, explained, paper)
            source = "the paper's hold-out window, section 1.2 (p. 800)"
            explanation = "1999-2002 removed"
        else:  # pragma: no cover - the claim table is exhaustive
            raise SystemExit(f"unknown tail claim {claim!r}")
        rows.append({
            "kind": kind, "portfolio": portfolio, "wait": wait, "metric": metric,
            "explanation": explanation, "ours": ours, "explained": explained,
            "paper": paper, "gap_closed": share, "source": source,
        })
    return pd.DataFrame(rows, columns=list(TAIL_COLUMNS))


def _read_cohort_summaries(cohorts_root: Path) -> list[dict]:
    """Every cohort's formation universe size and pair count, in month order."""
    root = Path(cohorts_root)
    if not root.is_dir():
        raise SystemExit(f"gap attribution needs the cohort cache; {root} is not a directory")
    cohorts: list[dict] = []
    for path in sorted(root.iterdir()):
        summary_path = path / "summary.json"
        if not path.is_dir() or not summary_path.exists():
            continue
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        cohorts.append({
            "month": path.name,
            "stocks": int(summary["stocks"]),
            "pairs": int(summary["pairs"]),
            "opened_w1": float(summary.get("opened_w1", float("nan"))),
        })
    if not cohorts:
        raise SystemExit(f"gap attribution found no cohort summaries under {root}")
    return cohorts


def _mean(values: list[float]) -> float:
    return float(sum(values) / len(values)) if values else float("nan")


def _select(cohorts: list[dict], first: str, last: str) -> list[dict]:
    return [c for c in cohorts if first <= c["month"] <= last]


def pair_attribution(cohorts_root: Path,
                     paper_universe: dict | None = None) -> pd.DataFrame:
    """The pair-count claims the docs state, recomputed from the cohort cache.

    ``paper_universe`` is the driver's printed universe summary
    (``PAPER_UNIVERSE``); its 2,317 stocks and 2,057 pairs are the denominators.
    Returns era means, the edition windows, the exact log decomposition, the
    pairs-traded comparison and the documented levers.
    """
    paper_universe = paper_universe or {}
    paper_stocks = float(paper_universe.get("mean_stocks_per_cohort",
                                            PAPER_STOCKS_PER_COHORT))
    paper_pairs = float(paper_universe.get("mean_pairs_per_cohort",
                                           PAPER_PAIRS_PER_COHORT))
    paper_traded = float(paper_universe.get("mean_pairs_opened_wait1", PAPER_PAIRS_TRADED))
    cohorts = _read_cohort_summaries(Path(cohorts_root))
    rows: list[dict] = []

    for name, first, last in ERA_GROUPS:
        sub = _select(cohorts, first, last)
        stocks = _mean([c["stocks"] for c in sub])
        pairs = _mean([c["pairs"] for c in sub])
        rows.append({
            "kind": "era", "group": name, "n_cohorts": len(sub),
            "stocks_per_cohort": stocks, "pairs_per_cohort": pairs,
            "paper_reference": paper_pairs,
            "pct_vs_paper": 100.0 * (pairs / paper_pairs - 1.0),
            "term": "", "value": "", "source": "$REPL/vol_common/cohorts/*/summary.json",
        })

    whole = _select(cohorts, "1963-01", "2002-12")
    whole_stocks = _mean([c["stocks"] for c in whole])
    whole_pairs = _mean([c["pairs"] for c in whole])
    implied_late = ((PAPER_COHORTS * paper_pairs - DRAFT_COHORTS * DRAFT_PAIRS_PER_COHORT)
                    / (PAPER_COHORTS - DRAFT_COHORTS))
    for name, first, last, reference, source in WINDOW_GROUPS:
        sub = _select(cohorts, first, last)
        stocks = _mean([c["stocks"] for c in sub])
        pairs = _mean([c["pairs"] for c in sub])
        if reference is None:
            reference = implied_late
        rows.append({
            "kind": "window", "group": name, "n_cohorts": len(sub),
            "stocks_per_cohort": stocks, "pairs_per_cohort": pairs,
            "paper_reference": float(reference),
            "pct_vs_paper": 100.0 * (pairs / float(reference) - 1.0),
            "term": "", "value": "", "source": source,
        })

    decomposition = log_decomposition(whole_stocks, whole_pairs, paper_stocks, paper_pairs)
    for term, key, label in (
        ("ln(pairs ratio)", "total", "ln(ours pairs / paper pairs)"),
        ("ln(stocks ratio)", "stocks", "ln(ours stocks / paper stocks)"),
        ("ln(pairs-per-stock ratio)", "pairs_per_stock",
         "ln(ours pairs-per-stock / paper pairs-per-stock)"),
        ("sum of the two terms", None, "ln(stocks ratio) + ln(pairs-per-stock ratio)"),
        ("residual", "residual", "sum - ln(pairs ratio)"),
    ):
        if key is None:
            value = decomposition["stocks"] + decomposition["pairs_per_stock"]
        else:
            value = decomposition[key]
        rows.append({
            "kind": "decomposition", "group": "", "n_cohorts": len(whole),
            "stocks_per_cohort": float("nan"), "pairs_per_cohort": float("nan"),
            "paper_reference": float("nan"), "pct_vs_paper": float("nan"),
            "term": term, "value": value,
            "source": label,
        })

    traded = _mean([c["opened_w1"] for c in whole if not math.isnan(c["opened_w1"])])
    rows.append({
        "kind": "pairs_traded", "group": "pairs opened, one-day wait, all portfolio",
        "n_cohorts": len(whole), "stocks_per_cohort": float("nan"),
        "pairs_per_cohort": traded, "paper_reference": paper_traded,
        "pct_vs_paper": 100.0 * (traded / paper_traded - 1.0),
        "term": "", "value": "", "source": "Table 2 Panel A, all (p. 809); REVIEW_NOTES 85",
    })

    for lever, count, source in DOCUMENTED_LEVERS:
        rows.append({
            "kind": "documented", "group": "", "n_cohorts": float("nan"),
            "stocks_per_cohort": float("nan"), "pairs_per_cohort": float("nan"),
            "paper_reference": float("nan"), "pct_vs_paper": float("nan"),
            "term": lever, "value": count, "source": source,
        })
    return pd.DataFrame(rows, columns=list(PAIR_COLUMNS))


def write_gap_attribution(out_dir: Path, cohorts_root: Path, paper_table1: dict,
                          paper_universe: dict | None = None, *,
                          nw_lags: int = 6) -> tuple[Path, Path]:
    """Write the two attribution tables the docs blocks are generated from."""
    out_dir = Path(out_dir)
    monthly_path = out_dir / "monthly_returns.parquet"
    if not monthly_path.exists():
        raise SystemExit(
            f"gap attribution needs {monthly_path}; run the driver's tables step first")
    monthly = pd.read_parquet(monthly_path)
    tails = tail_attribution(monthly, paper_table1, nw_lags=nw_lags)
    pairs = pair_attribution(cohorts_root, paper_universe)
    tails_path = out_dir / "gap_attribution_tails.csv"
    pairs_path = out_dir / "gap_attribution_pairs.csv"
    tails.to_csv(tails_path, index=False)
    pairs.to_csv(pairs_path, index=False)
    return tails_path, pairs_path
