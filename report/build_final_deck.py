#!/usr/bin/env python3
"""Build ``report/final_presentation.pptx`` from ``report/final_deck.md``.

The deck source is the same mini-language as ``report/proposal_trading_simulation.md``:
``##`` is a slide, ``>`` its takeaway, ``###`` a card, ``-`` a bullet, a ``|`` row a table,
an indented line a speaker note, and ``![caption](path)`` a figure that already exists under
``results/`` (``make all`` generates it; it is not in git). The builder never plots.

Every number is a token ``{{key}}`` or ``{{key|fmt}}``. One registry (``build_registry``)
maps each key to a source file, a selector and the script that produces that file. Sources
are CSV tables (row and column, with optional ``where`` filters), JSON paths, markdown-table
cells, YAML paths and ``scripts/paper_cells.json`` for the paper's own printed values. The
extension tokens read the tables the experiments already wrote; the builder never recomputes
a statistic. A selector may name a ``{chosen}`` placeholder, filled from the JSON path in
``Source.indirect`` (E3's chosen configuration), and ``Source.text`` keeps a value as text
instead of converting it to a number. The build fails on an unknown or unresolvable token;
``--draft`` renders a red ``MISSING:<key>`` instead, for previews only.

``results/deck/sources.csv`` is the audit trail: one row per token occurrence on a rendered
slide, with the slide number, the resolved value, the file, the selector and the producing
script. ``--draft`` writes ``results/deck/sources_draft.csv`` so a preview never overwrites
the final audit. A slide carrying an ``<!-- planned: ... -->`` block is a skeleton and is held
back from the main deck until its result files exist; ``--draft`` renders it with MISSING markers.

Layout rule. Every text frame and table cell is measured after rendering:
``lines = ceil(len(text) * 0.55 * size_pt / (72 * usable_width_in))`` with Arial's average
glyph about 0.55 em, block height ``lines * 1.22 * size_pt / 72 + space_after``; the build
fails when a block exceeds its box, or when any shape leaves the slide. Every slide's
speaker notes begin with a target time ``[m:ss]``; the main slides must add up to 8:00 or
less, and the build prints the total.

    python report/build_final_deck.py
    python report/build_final_deck.py --draft
    python report/build_final_deck.py --source report/final_presentation_8min.md \
        --out report/final_presentation_8min.pptx --sources results/deck/sources_8min.csv
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import math
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd
import yaml
from PIL import Image
from pptx import Presentation
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

ROOT = Path(__file__).resolve().parents[1]
SOURCE_MD = ROOT / "report" / "final_deck.md"
OUT = ROOT / "report" / "final_presentation.pptx"
SOURCES = ROOT / "results" / "deck" / "sources.csv"

T1_RESULTS = "results/replication/tables/table1.csv"
FIG4 = "results/replication/tables/figure4.csv"
T4 = "results/replication/tables/table4.csv"
ST_REV = "results/replication/tables/reversal_alternative.csv"
CLAIMS = "report/replication/CLAIMS.md"
T2A = "results/replication/tables/table2_panelA.csv"
T3 = "results/replication/tables/table3.csv"
T8 = "results/replication/tables/table8_subperiod.csv"
SCORE = "eval/score.json"
GAPS = "report/replication/GAPS.md"
REPLICATION_README = "report/replication/README.md"
PAPER = "scripts/paper_cells.json"
CONFIG = "configs/config.yaml"

PORTS = ("top5", "top20", "101-120", "all")
PAPER_COL = {"top5": "1", "top20": "2", "101-120": "3", "all": "4"}
T1_PANEL = {"w0": "A", "w1": "B"}
T1_METRIC = {"employed": "mean", "committed": "committed_mean"}
T1_PAPER_ROW = {
    ("w0", "employed"): ("Table 1 Panel A (no wait)", "mean (fully invested)"),
    ("w0", "committed"): ("Table 1 Panel A (no wait)", "mean (committed)"),
    ("w1", "employed"): ("Table 1 Panel B (one-day wait)", "mean (fully invested)"),
    ("w1", "committed"): ("Table 1 Panel B (one-day wait)", "mean (committed)"),
}
FIG4_ROWS = {"pre": "correlation, before 1989", "post": "correlation, after 1988"}
T2A_STATS = {
    "round_trips": ("avg_round_trips_per_pair", "num2", 1.0),
    "time_open": ("avg_time_open_months", "num2", 1.0),
    "pairs": ("avg_pairs_traded_per_period", "count1", 1.0),
    "trigger": ("avg_price_deviation_trigger", "pct2", 100.0),
}
T3_SECTORS = ("Utilities", "Transportation", "Financials", "Industrials")
T8_STATS = {"pre.mean": ("pre_mean", "pct2", 100.0), "post.mean": ("post_mean", "pct2", 100.0),
            "pre.std": ("pre_std", "pct2", 100.0), "post.std": ("post_std", "pct2", 100.0)}
GAP_CLASSES = ("F", "D", "C", "A", "G", "B", "E", "H", "I")
MASTER = "results/extension/compare/tables/master.csv"
BREAKEVEN = "results/extension/compare/tables/breakeven.csv"
E3_TABLES = "results/extension/e3/tables"
SELECTION = f"{E3_TABLES}/selection.json"
E3_DIFF = f"{E3_TABLES}/difference_vs_distance.csv"
E3_SUMMARY = f"{E3_TABLES}/summary_by_split.csv"
E3_RANK_IC = f"{E3_TABLES}/rank_ic.csv"
E3_DSR = f"{E3_TABLES}/dsr.csv"
VALIDATE_SCORES = f"{E3_TABLES}/validate_scores.csv"
E4_TABLES = "results/extension/e4/tables"
E4_SELECTION = f"{E4_TABLES}/selection.json"
E4_UNSTABLE = f"{E4_TABLES}/unstable_trades.csv"
E5_TABLES = "results/extension/e5/tables"
E5_FREQS = f"{E5_TABLES}/choice_frequencies.csv"
E5_PERF = f"{E5_TABLES}/performance_by_regime.csv"
E5_COMP = f"{E5_TABLES}/comparison_vs_fixed.csv"
E5_REGIMES = ("low_vol_up", "low_vol_down", "high_vol_up", "high_vol_down")
E2_METHODS = ("distance", "industry", "zero_crossings", "cointegration", "copula",
              "correlation", "cointegration_two_way", "johansen")
MODEL_NAMES = {
    "elastic_net": "elastic net",
    "logit": "logit",
    "random_forest": "random forest",
    "lightgbm": "LightGBM",
    "mlp": "MLP",
}
METHOD_NAMES = {
    "distance": "distance",
    "industry": "industry",
    "zero_crossings": "zero crossings",
    "cointegration": "cointegration",
    "copula": "copula",
    "correlation": "correlation",
    "cointegration_two_way": "two-way Engle-Granger",
    "johansen": "Johansen",
}
METRIC_NAMES = {"validation_top20_net_sharpe": "validate top-20 net S3 Sharpe"}
E3_SCENARIOS = ("gross", "net_s3")
EXT_SCRIPT = "scripts/04_extend.py"
MAX_MAIN_SECONDS = 8 * 60
TARGET_TIME = re.compile(r"^\[(\d+):([0-5]\d)\]")


# --------------------------------------------------------------------------- shared style


def _load_base():
    """Import the proposal builder so its palette and shape helpers are reused, not copied."""
    path = ROOT / "report" / "build_initial_proposal.py"
    spec = importlib.util.spec_from_file_location("build_initial_proposal", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module  # dataclasses needs the module registered
    spec.loader.exec_module(module)
    return module


base = _load_base()
INK, NAVY, BLUE, GREEN = base.INK, base.NAVY, base.BLUE, base.GREEN
TINT, TINT2, GREEN_TINT, MUTED, WHITE = base.TINT, base.TINT2, base.GREEN_TINT, base.MUTED, base.WHITE
RED = "C00000"
BODY_FONT, TITLE_FONT = base.BODY_FONT, base.TITLE_FONT
FOOTER = "IEOR 4576 · Replicating and extending Gatev, Goetzmann & Rouwenhorst (2006)"
SLIDE_W, SLIDE_H = 13.333, 7.5
MARGIN = 0.55
CONTENT_W = SLIDE_W - 2 * MARGIN


class DeckError(RuntimeError):
    """The source or its registry is wrong; the build must stop."""


class TokenError(DeckError):
    """A token is unknown, malformed, or cannot be resolved to a value."""


class LayoutError(DeckError):
    """A text block does not fit its box, or a shape leaves the slide."""


# --------------------------------------------------------------------------- registry


@dataclass(frozen=True)
class Source:
    files: tuple[str, ...]
    selector: str
    script: str
    scale: float = 1.0
    unit: str = ""
    fmt: str = "num2"
    text: bool = False
    indirect: tuple[str, str] | None = None
    derive: Callable[[], tuple[Any, str, str]] | None = None
    display: dict[str, str] | None = None


def _csv(files, selector, script, scale=1.0, unit="", fmt="num2", *, text=False, indirect=None):
    return Source(files if isinstance(files, tuple) else (files,), selector, script, scale, unit,
                  fmt, text, indirect)


def _text(files, selector, script=EXT_SCRIPT, *, indirect=None, display=None):
    return Source(files if isinstance(files, tuple) else (files,), selector, script,
                  fmt="text", text=True, indirect=indirect, display=display)


def _derived(func: Callable[[], tuple[Any, str, str]], fmt="text"):
    """A token computed from a result table, with the file and selector kept for the audit."""
    return Source((), "", EXT_SCRIPT, fmt=fmt, text=fmt == "text", derive=func)


def _paper(table: str, row: str, col: str, fmt="num2", scale=1.0, unit=""):
    return Source((PAPER,), f"json path={table}|{row}|{col}", "scripts/verify_paper_targets.py",
                  scale, unit, fmt)


def _master(series: str, col: str, period: str, scenario: str, method: str = "-",
            fmt="pct2", *, indirect=None):
    """One cell of ``compare/tables/master.csv`` (top 20, wait one)."""
    scale = 100.0 if fmt.startswith("pct") else 1.0
    unit = "pct" if scale != 1.0 else ""
    return _csv(
        MASTER,
        f"csv row={series};col={col};"
        f"where=method:{method},period:{period},scenario:{scenario}",
        EXT_SCRIPT, scale, unit, fmt, indirect=indirect)


def _e3(col: str, scenario: str, capital: str, method: str = "{chosen}",
        fmt="pct2"):
    """One cell of E3's test-split difference table, chosen config filled in by indirect."""
    scale = 100.0 if fmt.startswith("pct") else 1.0
    unit = "pct" if scale != 1.0 else ""
    return _csv(
        E3_DIFF,
        f"csv row={method};col={col};"
        f"where=baseline:distance,split:test,scenario:{scenario},"
        f"portfolio:top20,capital:{capital}",
        EXT_SCRIPT, scale, unit, fmt, indirect=(SELECTION, "chosen|config"))


def _e3_summary(col: str, scenario: str, capital: str, method: str = "{chosen}",
                fmt="pct2"):
    scale = 100.0 if fmt.startswith("pct") else 1.0
    unit = "pct" if scale != 1.0 else ""
    return _csv(
        E3_SUMMARY,
        f"csv row={method};col={col};"
        f"where=split:test,scenario:{scenario},portfolio:top20,capital:{capital}",
        EXT_SCRIPT, scale, unit, fmt,
        indirect=None if method != "{chosen}" else (SELECTION, "chosen|config"))


def _e3_table(file: str, col: str, where: str, fmt="num2", *, chosen=True):
    return _csv(
        file, f"csv row={{chosen}};col={col};where={where}", EXT_SCRIPT,
        100.0 if fmt.startswith("pct") else 1.0, "pct" if fmt.startswith("pct") else "",
        fmt, indirect=(SELECTION, "chosen|config") if chosen else None)


def _chosen_config() -> str:
    return str(_json_value(ROOT / SELECTION, {"path": "chosen|config"}))


def _chosen_e4_config() -> str | None:
    path = ROOT / E4_SELECTION
    if not path.exists():
        return None
    return str(_json_value(path, {"path": "chosen|config"}))


def _compare_rows() -> pd.DataFrame:
    """The test-split S3 rows the deck judges: E1, E2, chosen E3/E4, and E5."""
    if not (ROOT / MASTER).exists():
        raise TokenError(f"missing {MASTER}")
    frame = pd.read_csv(ROOT / MASTER)
    test_period = (frame["period"] == "test") | (
        (frame["series"] == "e1") & (frame["period"] == "2003-2026"))
    rows = frame[test_period & (frame["scenario"] == "S3")].copy()
    chosen = _chosen_config()
    chosen_e4 = _chosen_e4_config()
    keep = (
        rows["series"].isin(["e1", "e2", "copula"])
        | ((rows["series"] == "e3") & (rows["method"] == chosen))
        | (
            (chosen_e4 is not None)
            & (rows["series"] == "e4")
            & (rows["method"] == chosen_e4)
        )
        | ((rows["series"] == "e5") & (rows["method"] == "regime_choice"))
    )
    rows = rows[keep]
    if (rows["series"] == "copula").any():
        rows = rows[~((rows["series"] == "e2") & (rows["method"] == "copula"))]
    return rows


def _passed(value: Any) -> bool:
    return str(value).strip().lower() in {"true", "1", "yes"}


def _series_label(series: str, method: str) -> str:
    if series == "e1":
        return "E1"
    if series == "copula":
        return "E2 copula"
    if series == "e2":
        return "E2 " + METHOD_NAMES.get(method, method.replace("_", " "))
    if series == "e4":
        return f"E4 stability ({method})"
    if series == "e5":
        return "E5 regime choice"
    model = MODEL_NAMES.get(method.split("__")[0], method)
    return "E3 " + model


def _compare_passing() -> tuple[str, str, str]:
    rows = _compare_rows()
    names = [_series_label(str(series), str(method))
             for series, method, ok in zip(rows["series"], rows["method"], rows["pass"])
             if _passed(ok)]
    if not names:
        text = "none"
    elif len(names) == 1:
        text = names[0]
    else:
        text = ", ".join(names[:-1]) + " and " + names[-1]
    return text, MASTER, "derived: test-split S3 rows whose pass is true"


def _compare_n_series() -> tuple[str, str, str]:
    rows = _compare_rows()
    return str(len(rows)), MASTER, "derived: test-split S3 rows judged"


def _e3_verdict(capital: str) -> tuple[str, str, str]:
    frame = pd.read_csv(ROOT / E3_DIFF)
    chosen = _chosen_config()
    hit = frame[(frame["method"] == chosen) & (frame["baseline"] == "distance")
                & (frame["split"] == "test") & (frame["scenario"] == "net_s3")
                & (frame["portfolio"] == "top20") & (frame["capital"] == capital)]
    if len(hit) != 1:
        raise TokenError(f"{E3_DIFF}: no {capital} row for {chosen}")
    low = float(hit.iloc[0]["boot_ci_low"])
    high = float(hit.iloc[0]["boot_ci_high"])
    verdict = "excludes zero" if low > 0 or high < 0 else "includes zero"
    return verdict, E3_DIFF, f"derived: bootstrap CI {low:.6f}..{high:.6f} for {capital}"


def _e3_margin() -> tuple[float, str, str]:
    frame = pd.read_csv(ROOT / VALIDATE_SCORES)
    chosen = _chosen_config()
    hit = frame[frame["config_name"] == chosen]
    if len(hit) != 1:
        raise TokenError(f"{VALIDATE_SCORES}: no validate row for {chosen}")
    others = frame[frame["config_name"] != chosen]
    margin = float(hit.iloc[0]["validate_top20_net_sharpe"]) - float(
        others["validate_top20_net_sharpe"].max())
    return margin, VALIDATE_SCORES, f"derived: chosen {chosen} minus best other"


def _e5_regime_stat(regime_name: str, field: str) -> tuple[Any, str, str]:
    path = ROOT / E5_FREQS
    if not path.exists():
        raise TokenError(f"missing {E5_FREQS}")
    frame = pd.read_csv(path)
    part = frame[(frame["split"] == "test") & (frame["regime"] == regime_name)]
    if part.empty:
        raise TokenError(f"{E5_FREQS}: no test rows for {regime_name}")
    top = part.sort_values("cohorts", ascending=False).iloc[0]
    total = int(top["total_regime_cohorts"])
    selector = f"derived: test {regime_name} {field}"
    if field == "cohorts":
        return float(total), E5_FREQS, selector
    if field == "top_method":
        raw = str(top["method"]) if total > 0 else "n/a"
        return METHOD_NAMES.get(raw, raw), E5_FREQS, selector
    if field == "top_share":
        val = float(top["share"]) * 100.0 if total > 0 else 0.0
        return val, E5_FREQS, selector
    raise TokenError(f"unknown E5 regime field {field!r}")


def build_registry() -> dict[str, Source]:
    """One registry: every token the deck may use, and where its number lives."""
    reg: dict[str, Source] = {}

    # Configuration parameters (horizons, entry band, sample dates) are inputs, not results.
    cfg = {
        "cfg.formation_months": ("parameters|formation_months", "num0"),
        "cfg.trading_months": ("parameters|trading_months", "num0"),
        "cfg.entry_sigma": ("parameters|entry_standard_deviations", "num0"),
        "cfg.decision_alpha_t": ("extension|gate|alpha_t_threshold", "num2"),
        "cfg.compare_wait": ("extension|compare|wait", "num0"),
        "cfg.borrow_fee_bp": ("extension|costs|borrow_fee_bp_per_year", "num0"),
        "cfg.e2_cointegration_pvalue": ("extension|e2_selection|cointegration_pvalue", "num2"),
        "cfg.e5_min_past_cohorts": ("extension|e5_regime|min_past_cohorts", "num0"),
    }
    for key, (path, fmt) in cfg.items():
        reg[key] = Source((CONFIG,), f"yaml path={path}", "scripts/03_replicate.py", fmt=fmt)
    for key, path in {
        "cfg.replication_start_year": "sample|replication_start",
        "cfg.replication_end_year": "sample|replication_end",
    }.items():
        reg[key] = Source((CONFIG,), f"yaml path={path};transform=year",
                          "scripts/03_replicate.py", fmt="num0")
    for key, path in {
        "cfg.train_start": "extension|splits|train|0",
        "cfg.train_end": "extension|splits|train|1",
        "cfg.validate_start": "extension|splits|validate|0",
        "cfg.validate_end": "extension|splits|validate|1",
        "cfg.test_start": "extension|splits|test|0",
        "cfg.test_end": "extension|splits|test|1",
        "cfg.decision_factor_set": "extension|compare|decision_factor_set",
        "cfg.decision_scenario": "extension|costs|scenarios|3",
        "cfg.compare_portfolio": "extension|compare|portfolio",
    }.items():
        reg[key] = _text((CONFIG,), f"yaml path={path}", "scripts/03_replicate.py")
    reg["cfg.e3_selection_metric"] = _text(
        (CONFIG,), "yaml path=extension|e3_ml|selection_metric",
        "scripts/03_replicate.py", display=METRIC_NAMES)

    # Table 1, ours and the paper's, both waits and both capital definitions.
    for port in PORTS:
        for wait in ("w0", "w1"):
            for cap in ("employed", "committed"):
                reg[f"rep.t1.{port}.{wait}.{cap}.mean"] = _csv(
                    T1_RESULTS,
                    f"t1 panel={T1_PANEL[wait]};portfolio={port};metric={T1_METRIC[cap]}",
                    "scripts/03_replicate.py", 100.0, "pct", "pct2")
                table, row = T1_PAPER_ROW[(wait, cap)]
                reg[f"paper.t1.{port}.{wait}.{cap}.mean"] = _paper(
                    table, row, PAPER_COL[port], "pct2", 1.0, "pct")
    reg["paper.t1.top20.w1.employed.t"] = _paper(
        "Table 1 Panel B (one-day wait)", "t_stat", PAPER_COL["top20"], "num2")

    # The replication appendix compares the best month and a second reversal specification.
    reg["paper.t1.top20.w1.employed.max"] = _paper(
        "Table 1 Panel B (one-day wait)", "max", PAPER_COL["top20"], "pct2", 1.0, "pct")
    reg["rep.t1.top20.w1.employed.max"] = _csv(
        T1_RESULTS, "t1 panel=B;portfolio=top20;metric=max",
        "scripts/03_replicate.py", 100.0, "pct", "pct2")
    reg["rep.st_rev.top20.alpha"] = _csv(
        ST_REV, "csv row=full_intercept;col=top20", "scripts/03_replicate.py", 100.0, "pct", "pct2")
    reg["rep.st_rev.top20.t_alpha"] = _csv(
        ST_REV, "csv row=full_t_intercept;col=top20", "scripts/03_replicate.py")

    # Table 4 alphas, ours and the paper's.
    for port in PORTS:
        reg[f"rep.t4.{port}.alpha"] = _csv(T4, f"csv row=intercept;col={port}",
                                           "scripts/03_replicate.py", 100.0, "pct", "pct2")
        reg[f"rep.t4.{port}.t_alpha"] = _csv(T4, f"csv row=t_intercept;col={port}",
                                             "scripts/03_replicate.py", fmt="num2")
        reg[f"paper.t4.{port}.alpha"] = _paper(
            "Table 4 (systematic risk, one-day wait)", "intercept", PAPER_COL[port], "pct2", 1.0, "pct")
        reg[f"paper.t4.{port}.t_alpha"] = _paper(
            "Table 4 (systematic risk, one-day wait)", "t: intercept", PAPER_COL[port], "num2")

    # Figure 4 correlations: raw and five-factor residual, before and after the break.
    for kind, column in (("raw", "raw"), ("resid", "residual")):
        for era in ("pre", "post"):
            row = FIG4_ROWS[era]
            reg[f"rep.fig4.{kind}.{era}"] = _csv(FIG4, f"csv row={row};col={column}",
                                                 "scripts/03_replicate.py", fmt="num2")
            reg[f"paper.fig4.{kind}.{era}"] = _paper(
                "Figure 4 (top 20 against 101-120, correlations printed in the text)",
                row, "1" if kind == "raw" else "2", "num2")
    for era in ("pre", "post"):
        reg[f"paper.fig4.{era}_year"] = Source(
            (FIG4,), f"label_year label={FIG4_ROWS[era]}", "scripts/03_replicate.py", fmt="num0")

    # The score and its marks, and the census of the misses.
    for key, path, fmt in (("score.value", "score", "num1"), ("score.full", "full", "num0"),
                           ("score.half", "half", "num0"), ("score.miss", "miss", "num0"),
                           ("score.cells", "total_cells", "num0")):
        reg[key] = Source((SCORE,), f"json path={path}", "scripts/replication_score.py", fmt=fmt)
    # These verdicts are a human review, separate from the run's numerical score.
    for key, verdict in {
        "numeric": "replicated with numbers",
        "substance": "replicated in substance",
        "partial": "partly replicated",
        "failed": "not replicated as stated",
    }.items():
        reg[f"claims.{key}"] = Source(
            (CLAIMS,), f"md table=verdict;row={verdict};col=verdict;transform=paren",
            CLAIMS, fmt="num0")
    for cls in GAP_CLASSES:
        reg[f"gaps.{cls}.cells"] = Source(
            (GAPS,), f"md table=class;row={cls};col=cells", "scripts/experiments/gaps_census.py",
            fmt="num0")
        reg[f"gaps.{cls}.points"] = Source(
            (GAPS,), f"md table=class;row={cls};col=points", "scripts/experiments/gaps_census.py",
            fmt="num1")
    reg["readme.t1.points"] = Source(
        (REPLICATION_README,),
        "md table=exhibit;row=Table 1;col=cells ✓ / ~ / ✗ (points);transform=paren",
        "scripts/docs_sync.py", fmt="num1")
    reg["readme.t4.points"] = Source(
        (REPLICATION_README,),
        "md table=exhibit;row=Table 4;col=cells ✓ / ~ / ✗ (points);transform=paren",
        "scripts/docs_sync.py", fmt="num1")

    # Appendix: Table 2 Panel A, Table 3 and Table 8.
    for port in PORTS:
        for stat, (row, fmt, scale) in T2A_STATS.items():
            reg[f"rep.t2a.{port}.{stat}"] = _csv(
                T2A, f"csv row={row};col={port}", "scripts/03_replicate.py", scale,
                "pct" if scale != 1.0 else "", fmt)
            reg[f"paper.t2a.{port}.{stat}"] = _paper(
                "Table 2 Panel A (one-day wait)", row, PAPER_COL[port], fmt, scale,
                "pct" if scale != 1.0 else "")
    for sector in T3_SECTORS:
        reg[f"rep.t3.{sector}.mean"] = _csv(
            T3, f"csv row={sector};col=mean;where=portfolio:top20,capital:employed",
            "scripts/03_replicate.py", 100.0, "pct", "pct2")
        reg[f"paper.t3.{sector}.mean"] = _paper(
            f"Table 3: {sector} (fully invested, one-day wait)", "mean", "2", "pct2", 1.0, "pct")
    for key, (row, fmt, scale) in T8_STATS.items():
        reg[f"rep.t8.{key}"] = _csv(T8, f"csv row={row};col=top20", "scripts/03_replicate.py",
                                    scale, "pct", fmt)
        reg[f"paper.t8.{key}"] = _paper("Table 8 (subperiod analysis)", row, "2", fmt, 1.0, "pct")

    # Extension: every statistic is read from the table the experiment already wrote.
    # E1 and the replication, top 20, wait one, both capital bases and the cost ladder.
    for label, series, period in (("rep", "replication", "1963-2002"),
                                  ("e1", "e1", "2003-2026")):
        tag = f"ext.{label}.{period.replace('-', '_')}"
        for scenario in ("S1", "S2", "S3"):
            for cap in ("committed", "employed"):
                reg[f"{tag}.{scenario.lower()}.{cap}"] = _master(
                    series, f"mean_{cap}", period, scenario)
        reg[f"{tag}.s3.alpha"] = _master(series, "gate_alpha_ff5_ind", period, "S3")
        reg[f"{tag}.s3.t"] = _master(series, "gate_t_ff5_ind", period, "S3", fmt="num2")

    # E2: the selection methods on the shared splits, top 20, wait one.
    for method in E2_METHODS:
        # The comparison may carry copula as E2's fifth method or as its own series;
        # accept either label so the deck survives the comparison refresh.
        series = "e2|copula" if method == "copula" else "e2"
        for cap in ("committed", "employed"):
            reg[f"ext.e2.{method}.validate.s3.{cap}"] = _master(
                series, f"mean_{cap}", "validate", "S3", method)
            reg[f"ext.e2.{method}.test.s1.{cap}"] = _master(
                series, f"mean_{cap}", "test", "S1", method)
            reg[f"ext.e2.{method}.test.s3.{cap}"] = _master(
                series, f"mean_{cap}", "test", "S3", method)
        reg[f"ext.e2.{method}.test.s3.alpha"] = _master(
            series, "gate_alpha_ff5_ind", "test", "S3", method)
        reg[f"ext.e2.{method}.test.s3.t"] = _master(
            series, "gate_t_ff5_ind", "test", "S3", method, fmt="num2")

    # Break-even effective spread by decade, top 20, employed, against the paper's 81 bp.
    for decade in ("1960s", "1990s", "2000s", "2010s", "2020s"):
        reg[f"ext.breakeven.{decade}"] = _csv(
            BREAKEVEN,
            f"csv row={decade};col=breakeven_bp;where=portfolio:top20,capital:employed",
            EXT_SCRIPT, fmt="num1")
    reg["ext.breakeven.paper"] = _csv(
        BREAKEVEN,
        "csv row=1960s;col=paper_bp;where=portfolio:top20,capital:employed",
        EXT_SCRIPT, fmt="num0")

    # E3: the chosen configuration comes from selection.json, never from the deck source.
    reg["ext.e3.chosen.model"] = _text(
        (SELECTION,), "json path=chosen|model", display=MODEL_NAMES)
    for scenario in E3_SCENARIOS:
        for cap in ("committed", "employed"):
            tag = f"ext.e3.diff.{scenario}.{cap}"
            reg[f"{tag}.mean"] = _e3("mean_diff", scenario, cap)
            reg[f"{tag}.t"] = _e3("nw_t_diff", scenario, cap, fmt="num2")
            reg[f"{tag}.low"] = _e3("boot_ci_low", scenario, cap)
            reg[f"{tag}.high"] = _e3("boot_ci_high", scenario, cap)
    for cap in ("committed", "employed"):
        reg[f"ext.e3.chosen.net_s3.{cap}.mean"] = _e3_summary("mean", "net_s3", cap)
        reg[f"ext.e3.distance.net_s3.{cap}.mean"] = _e3_summary(
            "mean", "net_s3", cap, method="distance")
    reg["ext.e3.rank_ic"] = _e3_table(E3_RANK_IC, "mean_ic", "split:test", fmt="num2")
    reg["ext.e3.rank_ic.t"] = _e3_table(E3_RANK_IC, "nw_t", "split:test", fmt="num2")
    reg["ext.e3.rank_ic.hit"] = _e3_table(E3_RANK_IC, "hit_rate", "split:test", fmt="num2")
    reg["ext.e3.dsr.net"] = _e3_table(E3_DSR, "dsr", "split:test,scenario:net_s3", fmt="sci")
    reg["ext.e3.dsr.gross"] = _e3_table(E3_DSR, "dsr", "split:test,scenario:gross", fmt="num2")

    # Appendix: E3's chosen config in the master's test rows.
    for scenario in ("S1", "S3"):
        for cap in ("committed", "employed"):
            reg[f"ext.e3.test.{scenario.lower()}.{cap}"] = _master(
                "e3", f"mean_{cap}", "test", scenario, "{chosen}",
                indirect=(SELECTION, "chosen|config"))
    reg["ext.e3.test.s3.alpha"] = _master(
        "e3", "gate_alpha_ff5_ind", "test", "S3", "{chosen}",
        indirect=(SELECTION, "chosen|config"))
    reg["ext.e3.test.s3.t"] = _master(
        "e3", "gate_t_ff5_ind", "test", "S3", "{chosen}", fmt="num2",
        indirect=(SELECTION, "chosen|config"))

    # E4: stability-monitoring exit rule on distance pairs.
    reg["ext.e4.chosen.window"] = Source(
        (E4_SELECTION,), "json path=chosen|window", EXT_SCRIPT, fmt="num0")
    reg["ext.e4.chosen.k"] = Source(
        (E4_SELECTION,), "json path=chosen|min_breaches", EXT_SCRIPT, fmt="num0")
    reg["ext.e4.chosen.c"] = Source(
        (E4_SELECTION,), "json path=chosen|confirm_days", EXT_SCRIPT, fmt="num0")
    reg["ext.e4.train.s1.committed"] = _master(
        "e4", "mean_committed", "train", "S1", "{chosen}",
        indirect=(E4_SELECTION, "chosen|config"))
    reg["ext.e2.distance.train.s1.committed"] = _master(
        "e2", "mean_committed", "train", "S1", "distance")
    for cap in ("committed", "employed"):
        reg[f"ext.e4.validate.s3.{cap}"] = _master(
            "e4", f"mean_{cap}", "validate", "S3", "{chosen}",
            indirect=(E4_SELECTION, "chosen|config"))
        reg[f"ext.e4.test.s1.{cap}"] = _master(
            "e4", f"mean_{cap}", "test", "S1", "{chosen}",
            indirect=(E4_SELECTION, "chosen|config"))
        reg[f"ext.e4.test.s3.{cap}"] = _master(
            "e4", f"mean_{cap}", "test", "S3", "{chosen}",
            indirect=(E4_SELECTION, "chosen|config"))
    reg["ext.e4.test.s3.alpha"] = _master(
        "e4", "gate_alpha_ff5_ind", "test", "S3", "{chosen}",
        indirect=(E4_SELECTION, "chosen|config"))
    reg["ext.e4.test.s3.t"] = _master(
        "e4", "gate_t_ff5_ind", "test", "S3", "{chosen}", fmt="num2",
        indirect=(E4_SELECTION, "chosen|config"))
    reg["ext.e4.test.share_unstable"] = _csv(
        E4_UNSTABLE,
        "csv row={chosen};col=share_unstable;where=split:test,wait:1,portfolio:top20",
        EXT_SCRIPT, 100.0, "pct", "pct1", indirect=(E4_SELECTION, "chosen|config"))
    reg["ext.e4.test.losses_avoided"] = _csv(
        E4_UNSTABLE,
        "csv row={chosen};col=losses_avoided_sum;where=split:test,wait:1,portfolio:top20",
        EXT_SCRIPT, 1.0, "", "num2", indirect=(E4_SELECTION, "chosen|config"))
    reg["ext.e4.test.gains_given_up"] = _csv(
        E4_UNSTABLE,
        "csv row={chosen};col=gains_given_up_sum;where=split:test,wait:1,portfolio:top20",
        EXT_SCRIPT, 1.0, "", "num2", indirect=(E4_SELECTION, "chosen|config"))
    reg["ext.e4.test.exit_diff"] = _csv(
        E4_UNSTABLE,
        "csv row={chosen};col=net_exit_payoff_diff_sum;where=split:test,wait:1,portfolio:top20",
        EXT_SCRIPT, 1.0, "", "num2", indirect=(E4_SELECTION, "chosen|config"))
    reg["ext.e4.test.suspended_payoff"] = _csv(
        E4_UNSTABLE,
        "csv row={chosen};col=suspended_baseline_payoff_sum;where=split:test,wait:1,portfolio:top20",
        EXT_SCRIPT, 1.0, "", "num2", indirect=(E4_SELECTION, "chosen|config"))
    reg["ext.e4.test.net_after_suspended"] = _csv(
        E4_UNSTABLE,
        "csv row={chosen};col=net_after_suspended_sum;where=split:test,wait:1,portfolio:top20",
        EXT_SCRIPT, 1.0, "", "num2", indirect=(E4_SELECTION, "chosen|config"))

    # E5: regime-based choice of E2 selection method.
    for cap in ("committed", "employed"):
        reg[f"ext.e5.validate.s3.{cap}"] = _master(
            "e5", f"mean_{cap}", "validate", "S3", "regime_choice")
        reg[f"ext.e5.test.s1.{cap}"] = _master(
            "e5", f"mean_{cap}", "test", "S1", "regime_choice")
        reg[f"ext.e5.test.s3.{cap}"] = _master(
            "e5", f"mean_{cap}", "test", "S3", "regime_choice")
    reg["ext.e5.test.s3.alpha"] = _master(
        "e5", "gate_alpha_ff5_ind", "test", "S3", "regime_choice")
    reg["ext.e5.test.s3.t"] = _master(
        "e5", "gate_t_ff5_ind", "test", "S3", "regime_choice", fmt="num2")
    reg["ext.e5.test.vs_zc.employed.t"] = _csv(
        E5_COMP,
        "csv row=regime_choice;col=nw_t_diff_employed;where=comparator:zero_crossings,split:test,portfolio:top20,wait:1",
        EXT_SCRIPT, 1.0, "", "num2")
    reg["ext.e5.test.vs_zc.net_s3.employed.t"] = _csv(
        E5_COMP,
        "csv row=regime_choice;col=net_s3_nw_t_diff_employed;where=comparator:zero_crossings,split:test,portfolio:top20,wait:1",
        EXT_SCRIPT, 1.0, "", "num2")
    for reg_name in E5_REGIMES:
        reg[f"ext.e5.regime.{reg_name}.cohorts"] = _derived(
            lambda r=reg_name: _e5_regime_stat(r, "cohorts"), fmt="num0")
        reg[f"ext.e5.regime.{reg_name}.top_method"] = _derived(
            lambda r=reg_name: _e5_regime_stat(r, "top_method"), fmt="text")
        reg[f"ext.e5.regime.{reg_name}.top_share"] = _derived(
            lambda r=reg_name: _e5_regime_stat(r, "top_share"), fmt="pct1")
        reg[f"ext.e5.regime.{reg_name}.mean_choice"] = _csv(
            E5_PERF,
            f"csv row=test;col=mean_committed;where=regime:{reg_name},method:regime_choice",
            EXT_SCRIPT, 100.0, "pct", "pct2")
        reg[f"ext.e5.regime.{reg_name}.mean_distance"] = _csv(
            E5_PERF,
            f"csv row=test;col=mean_committed;where=regime:{reg_name},method:distance",
            EXT_SCRIPT, 100.0, "pct", "pct2")

    # Derived comparisons: the decision itself, the bootstrap verdict and the choice margin.
    reg["ext.compare.passing"] = _derived(_compare_passing)
    reg["ext.compare.n_series"] = _derived(_compare_n_series)
    for cap in ("committed", "employed"):
        reg[f"ext.e3.diff.net_s3.{cap}.verdict"] = _derived(
            lambda cap=cap: _e3_verdict(cap))
    reg["ext.e3.validate.margin"] = _derived(_e3_margin, fmt="num2")
    return reg


REGISTRY = build_registry()


# --------------------------------------------------------------------------- selectors


def _segments(selector: str) -> tuple[str, dict[str, str]]:
    kind, _, rest = selector.partition(" ")
    parts: dict[str, str] = {}
    for piece in rest.split(";"):
        if not piece.strip():
            continue
        key, _, value = piece.partition("=")
        parts[key.strip()] = value.strip()
    return kind, parts


def _existing(src: Source) -> Path:
    for rel in src.files:
        path = ROOT / rel
        if path.exists():
            return path
    raise TokenError(f"none of the source files exist: {', '.join(src.files)}")


def _t1(path: Path, panel: str, portfolio: str, metric: str) -> float:
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    panels = [cell.strip() for cell in lines[0].split(",")]
    ports = [cell.strip() for cell in lines[1].split(",")]
    for line in lines[2:]:
        cells = [cell.strip() for cell in line.split(",")]
        if cells[0] != metric:
            continue
        for pa, po, value in zip(panels[1:], ports[1:], cells[1:]):
            if pa == panel and po == portfolio:
                return float(value)
    raise TokenError(f"{path.name}: no row {metric!r} for panel {panel}, portfolio {portfolio}")


def _csv_value(path: Path, sel: dict[str, str]) -> Any:
    frame = pd.read_csv(path)
    row, col = sel.get("row"), sel.get("col")
    if row is None or col is None:
        raise TokenError(f"{path.name}: selector needs row and col")
    mask = frame.iloc[:, 0].astype(str).isin(row.split("|"))
    if "where" in sel:
        for clause in sel["where"].split(","):
            key, _, value = clause.partition(":")
            mask &= frame[key].astype(str).isin(value.split("|"))
    hits = frame[mask]
    if hits.empty:
        raise TokenError(f"{path.name}: no row {row!r} with {sel.get('where', 'no filter')}")
    return hits.iloc[0][col]


def _label_year(path: Path, label: str) -> int:
    frame = pd.read_csv(path)
    hits = frame[frame.iloc[:, 0].astype(str) == label]
    if hits.empty:
        raise TokenError(f"{path.name}: no row {label!r}")
    match = re.search(r"(\d{4})", label)
    if not match:
        raise TokenError(f"{path.name}: row {label!r} carries no year")
    return int(match.group(1))


def _md_value(path: Path, sel: dict[str, str]) -> str:
    table, row, col = sel.get("table"), sel.get("row"), sel.get("col")
    if not (table and row and col):
        raise TokenError(f"{path.name}: markdown selector needs table, row and col")
    tables: list[list[list[str]]] = []
    current: list[list[str]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith("|"):
            current.append([cell.strip() for cell in line.strip().strip("|").split("|")])
        elif current:
            tables.append(current)
            current = []
    if current:
        tables.append(current)
    for rows in tables:
        if not rows:
            continue
        header = [cell.strip() for cell in rows[0]]
        if not header or header[0].strip("* ").lower() != table.lower():
            continue
        try:
            index = header.index(col)
        except ValueError:
            continue
        for cells in rows[1:]:
            if not cells or index >= len(cells):
                continue
            label = cells[0].replace("*", "").strip()
            # Verdict labels include their own count, e.g. "partly replicated (3)".
            if table == "verdict":
                label = re.sub(r" \(\d+\)$", "", label)
            if label.lower() == row.lower() or label.split()[0].lower() == row.lower():
                return cells[index]
    raise TokenError(f"{path.name}: no markdown table {table!r} row {row!r} col {col!r}")


def _json_value(path: Path, sel: dict[str, str]) -> Any:
    node: Any = json.loads(path.read_text(encoding="utf-8"))
    for part in sel.get("path", "").split("|"):
        if isinstance(node, dict):
            node = node[part]
        elif isinstance(node, list):
            node = node[int(part)]
        else:
            raise TokenError(f"{path.name}: cannot descend into {part!r}")
    if isinstance(node, dict) and "paper" in node:
        return node["paper"]
    return node


def _yaml_value(path: Path, sel: dict[str, str]) -> Any:
    node: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    for part in sel.get("path", "").split("|"):
        node = node[int(part)] if isinstance(node, list) else node[part]
    return node


TRANSFORMS: dict[str, Callable[[Any], Any]] = {
    "year": lambda value: int(str(value)[:4]),
    "paren": lambda value: float(re.search(r"\(([-0-9.]+)\)", str(value)).group(1)),
}


def resolve_source(src: Source) -> tuple[Any, str, str]:
    """Return (value, file, selector) for a registry entry.

    ``Source.indirect`` fills a ``{chosen}`` placeholder in the selector from a JSON path
    (E3's chosen configuration), and ``Source.text`` keeps the value as text rather than
    converting it to a number.
    """
    if src.derive is not None:
        value, file, selector = src.derive()
        if src.text:
            text = str(value)
            if src.display:
                text = src.display.get(text, text)
            return text, file, selector
        return value, file, selector
    selector = src.selector
    if src.indirect:
        rel, json_path = src.indirect
        try:
            chosen = _json_value(ROOT / rel, {"path": json_path})
        except (OSError, KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise TokenError(f"{rel}: cannot read {json_path!r}: {exc}") from exc
        selector = selector.replace("{chosen}", str(chosen))
        selector = f"{selector};chosen={rel}#{json_path}"
    path = _existing(src)
    kind, sel = _segments(selector)
    if kind == "t1":
        value = _t1(path, sel["panel"], sel["portfolio"], sel["metric"])
    elif kind == "csv":
        value = _csv_value(path, sel)
    elif kind == "label_year":
        value = _label_year(path, sel["label"])
    elif kind == "md":
        value = _md_value(path, sel)
    elif kind == "json":
        value = _json_value(path, sel)
    elif kind == "yaml":
        value = _yaml_value(path, sel)
    else:
        raise TokenError(f"unknown selector kind {kind!r}")
    if "transform" in sel:
        value = TRANSFORMS[sel["transform"]](value)
    if src.text:
        text = str(value)
        if src.display:
            text = src.display.get(text, text)
        return text, str(path.relative_to(ROOT)), selector
    if isinstance(value, str):
        try:
            value = float(value.replace(",", ""))
        except ValueError as exc:
            raise TokenError(f"{path.name}: resolved {value!r} is not numeric") from exc
    if not isinstance(value, (int, float)):
        raise TokenError(f"{path.name}: resolved {value!r} is not numeric")
    return float(value) * src.scale, str(path.relative_to(ROOT)), selector


def format_value(value: float | str, fmt: str) -> str:
    formats = {
        "pct2": lambda v: ("0.00%" if f"{v:.2f}" == "-0.00" else f"{v:.2f}%"),
        "pct1": lambda v: f"{v:.1f}%",
        "num4": lambda v: f"{v:.4f}",
        "num3": lambda v: f"{v:.3f}",
        "num2": lambda v: f"{v:.2f}",
        "num1": lambda v: f"{v:.1f}",
        "num0": lambda v: f"{v:.0f}",
        "count1": lambda v: f"{v:,.0f}" if abs(v) >= 100 else f"{v:.1f}",
        "int": lambda v: f"{v:.0f}",
        "raw": lambda v: f"{v:g}",
        "sci": lambda v: f"{v:.2e}",
        "text": str,
    }
    if fmt not in formats:
        raise TokenError(f"unknown format {fmt!r}")
    return formats[fmt](value)


TOKEN = re.compile(r"\{\{([A-Za-z0-9_.\-]+)(?:\|([A-Za-z0-9_]+))?\}\}")


def resolve_token(key: str, fmt: str | None, draft: bool) -> dict[str, Any]:
    src = REGISTRY.get(key)
    if src is None:
        if draft:
            return {"key": key, "fmt": fmt or "?", "text": None, "missing": True,
                    "file": "", "selector": "", "script": ""}
        raise TokenError(f"unknown token {key!r}")
    try:
        value, file, selector = resolve_source(src)
    except TokenError as exc:
        if draft:
            return {"key": key, "fmt": fmt or src.fmt, "text": None, "missing": True,
                    "file": "", "selector": "", "script": src.script, "error": str(exc)}
        raise TokenError(f"cannot resolve {key!r}: {exc}") from exc
    chosen = fmt or src.fmt
    return {"key": key, "fmt": chosen, "text": format_value(value, chosen), "missing": False,
            "file": file, "selector": selector, "script": src.script}


def resolve_plain(text: str, draft: bool) -> tuple[str, list[dict[str, Any]]]:
    """Resolve tokens in a notes block, which is plain text rather than runs."""
    segments, records = resolve_text(text, draft)
    return "".join(segment for segment, _ in segments), records


def resolve_text(text: str, draft: bool) -> tuple[list[tuple[str, bool]], list[dict[str, Any]]]:
    """Split text into (chunk, missing) segments, resolving every token."""
    segments: list[tuple[str, bool]] = []
    records: list[dict[str, Any]] = []
    pos = 0
    for match in TOKEN.finditer(text):
        if match.start() > pos:
            segments.append((text[pos:match.start()], False))
        record = resolve_token(match.group(1), match.group(2), draft)
        records.append(record)
        segments.append((record["text"] if not record["missing"] else f"MISSING:{record['key']}",
                         record["missing"]))
        pos = match.end()
    segments.append((text[pos:], False))
    return segments, records


# --------------------------------------------------------------------------- source parsing


@dataclass
class Card:
    title: str
    bullets: list[str] = field(default_factory=list)
    images: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class Slide:
    title: str
    takeaway: str = ""
    bullets: list[str] = field(default_factory=list)
    table: list[list[str]] = field(default_factory=list)
    images: list[tuple[str, str]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    cards: list[Card] = field(default_factory=list)
    planned: str = ""


def split_table_row(line: str) -> list[str]:
    """Split a markdown table row on '|' but not inside {{token|fmt}} braces."""
    cells, current, depth = [], [], 0
    for char in line.strip().strip("|"):
        if char == "{" and depth == 0:
            depth = 1
            current.append(char)
        elif char == "}" and depth == 1:
            depth = 0
            current.append(char)
        elif char == "|" and depth == 0:
            cells.append("".join(current).strip())
            current = []
        else:
            current.append(char)
    cells.append("".join(current).strip())
    return cells


def parse_source(text: str) -> list[Slide]:
    slides: list[Slide] = []
    slide: Slide | None = None
    card: Card | None = None
    in_comment = False
    comment: list[str] = []
    note: list[str] = []

    def flush_note() -> None:
        nonlocal note
        if note and slide is not None:
            slide.notes.append(" ".join(note))
        note = []

    for raw in text.splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if in_comment:
            if "-->" in stripped:
                comment.append(stripped.split("-->")[0])
                if slide is not None:
                    slide.planned = " ".join(part for part in comment if part).strip()
                in_comment = False
                comment = []
            else:
                comment.append(stripped)
            continue
        if stripped.startswith("<!--"):
            flush_note()
            if "planned" in stripped and slide is not None:
                body = stripped.split("planned:", 1)[-1].lstrip(": ").strip()
                if "-->" in body:
                    slide.planned = body.split("-->")[0].strip()
                else:
                    in_comment = True
                    comment = [body]
            continue
        if stripped.startswith("## "):
            flush_note()
            title = re.sub(r"^\d+\.\s*", "", stripped[3:]).strip()
            slide = Slide(title)
            slides.append(slide)
            card = None
            continue
        if slide is None:
            continue
        if not stripped:
            flush_note()
            continue
        if stripped.startswith("### "):
            flush_note()
            card = Card(stripped[4:].strip())
            slide.cards.append(card)
        elif stripped.startswith("> "):
            flush_note()
            slide.takeaway = stripped[2:].strip()
        elif stripped.startswith("!["):
            flush_note()
            match = re.match(r"!\[(.*?)\]\((.*?)\)", stripped)
            if not match:
                raise DeckError(f"bad image line: {stripped!r}")
            (card.images if card else slide.images).append((match.group(1), match.group(2)))
        elif stripped.startswith("|"):
            flush_note()
            cells = split_table_row(stripped)
            if all(re.fullmatch(r":?-+:?", cell) for cell in cells):
                continue
            target = card if card is not None else slide
            if isinstance(target, Card):
                raise DeckError(f"tables inside cards are not supported: {stripped!r}")
            slide.table.append(cells)
        elif stripped.startswith("- "):
            flush_note()
            (card.bullets if card else slide.bullets).append(stripped[2:].strip())
        else:
            note.append(stripped[2:].strip() if stripped.startswith("- ") else stripped)
    flush_note()
    return slides


# --------------------------------------------------------------------------- rendering


def _styled(segments: list[tuple[str, bool]]) -> list[tuple[str, bool, bool, bool]]:
    out: list[tuple[str, bool, bool, bool]] = []
    for text, missing in segments:
        for part in re.split(r"(\*\*[^*]+\*\*)", text):
            if not part:
                continue
            if part.startswith("**") and part.endswith("**"):
                out.append((part[2:-2], True, False, missing))
            else:
                out.append((part, False, False, missing))
    return out


class Deck:
    def __init__(self) -> None:
        self.prs = Presentation()
        self.prs.slide_width = Inches(SLIDE_W)
        self.prs.slide_height = Inches(SLIDE_H)
        self.n = 0
        self.records: list[dict[str, Any]] = []
        self._slide_no = 0

    def slide(self, title: str, takeaway: str = "", notes: str = "") -> Any:
        self.n += 1
        self._slide_no = self.n
        s = self.prs.slides.add_slide(self.prs.slide_layouts[6])
        # A title that would wrap at 26 pt (by the layout audit's glyph estimate) drops to 24 pt
        # so it stays on one line.
        size = 26 if len(title) <= int((CONTENT_W - 0.14) / (0.55 * 26 / 72.0)) else 24
        base.add_par(self.textbox(s, MARGIN, 0.30, CONTENT_W, 0.62, anchor=MSO_ANCHOR.MIDDLE),
                     title, size, color=BLUE, bold=True, font=TITLE_FONT, after=0)
        if takeaway:
            base.add_par(self.textbox(s, MARGIN, 0.96, CONTENT_W, 0.55), takeaway, 13,
                         italic=True, after=0)
        base.add_par(self.textbox(s, MARGIN, 7.12, 9.0, 0.25), FOOTER, 8.5, color=MUTED, after=0)
        base.add_par(self.textbox(s, SLIDE_W - MARGIN - 1.0, 7.12, 1.0, 0.25), str(self.n),
                     8.5, color=MUTED, after=0, align=PP_ALIGN.RIGHT)
        if notes:
            s.notes_slide.notes_text_frame.text = notes
        return s

    def textbox(self, slide, x, y, w, h, margin=0.04, anchor=MSO_ANCHOR.TOP):
        return base.textbox(slide, x, y, w, h, margin=margin, anchor=anchor)

    def par(self, tf, segments, size, color=INK, bold=False, italic=False, bullet=False,
            after=3, align=None):
        fresh = len(tf.paragraphs) == 1 and not tf.paragraphs[0].runs
        p = tf.paragraphs[0] if fresh else tf.add_paragraph()
        p.space_after = Pt(after)
        if align is not None:
            p.alignment = align
        for text, bold_, italic_, missing in _styled(segments):
            run = p.add_run()
            run.text = text
            font = run.font
            font.size = Pt(size)
            font.bold = bold or bold_ or missing
            font.italic = italic or italic_
            font.name = BODY_FONT
            font.color.rgb = base.rgb(RED if missing else color)
        if bullet:
            base.set_bullet(p)
        return p

    def record(self, records: list[dict[str, Any]]) -> None:
        for record in records:
            self.records.append({"slide": self._slide_no, **record})

    def note_text(self, slide: Slide) -> str:
        return "\n\n".join(slide.notes)

    def add_image(self, s, path: str, x: float, y: float, w: float, h: float) -> None:
        full = ROOT / path
        if not full.exists():
            raise DeckError(f"figure not found: {path}")
        width, height = Image.open(full).size
        scale = min(w / width, h / height)
        s.shapes.add_picture(str(full), Inches(x + (w - width * scale) / 2),
                             Inches(y + (h - height * scale) / 2),
                             Inches(width * scale), Inches(height * scale))


def render_cards(deck: Deck, s, slide: Slide, draft: bool) -> None:
    cards = slide.cards
    gap = 0.25
    if len(cards) <= 3:
        width = (CONTENT_W - gap * (len(cards) - 1)) / len(cards)
        spots = [(MARGIN + k * (width + gap), 1.62, width, 5.25) for k in range(len(cards))]
    else:
        width = (CONTENT_W - gap) / 2
        spots = [(MARGIN + (k % 2) * (width + gap), 1.62 + (k // 2) * 2.62, width, 2.45)
                 for k in range(len(cards))]
    for card, (x, y, w, h) in zip(cards, spots):
        base.shape_text(base.shape(s, x, y, w, 0.36, NAVY, radius=0.25),
                        [(card.title, 12.5, WHITE, True, False, PP_ALIGN.LEFT)], margin=0.12)
        base.shape(s, x, y + 0.42, w, h - 0.42, TINT, radius=0.04)
        tf = deck.textbox(s, x + 0.10, y + 0.50, w - 0.20, h - 0.60, anchor=MSO_ANCHOR.MIDDLE)
        for bullet in card.bullets:
            segments, records = resolve_text(bullet, draft)
            deck.record(records)
            deck.par(tf, segments, 12.0, bullet=True, after=5)


def render_table(deck: Deck, s, rows: list[list[str]], x: float, y: float, w: float,
                 size: float = 10.5, row_h: float = 0.38, draft: bool = False) -> float:
    n, m = len(rows), len(rows[0])
    if m == 5:
        first = 3.30
        rest = (w - first) / 4
        widths = [first] + [rest] * 4
    elif m == 3:
        first = w * 0.56
        widths = [first, (w - first) / 2, (w - first) / 2]
    else:
        widths = [w / m] * m
    frame = s.shapes.add_table(n, m, Inches(x), Inches(y), Inches(sum(widths)), Inches(row_h * n))
    tbl = frame.table
    tbl._tbl.tblPr.set("bandRow", "0")
    for j, width in enumerate(widths):
        tbl.columns[j].width = Inches(width)
    for i, row in enumerate(rows):
        tbl.rows[i].height = Inches(row_h)
        for j, value in enumerate(row):
            cell = tbl.cell(i, j)
            cell.margin_left = cell.margin_right = Inches(0.06)
            cell.margin_top = cell.margin_bottom = Inches(0.03)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.fill.solid()
            cell.fill.fore_color.rgb = base.rgb(NAVY if i == 0 else TINT if i % 2 else WHITE)
            segments, records = resolve_text(value, draft)
            deck.record(records)
            tf = cell.text_frame
            tf.word_wrap = True
            if i == 0:
                deck.par(tf, segments, size, color=WHITE, bold=True, after=0)
            else:
                deck.par(tf, segments, size, bold=(j == 0), after=0)
    return row_h * n


def render_bullets(deck: Deck, s, bullets: list[str], x: float, y: float, w: float, h: float,
                   size: float = 15.0, draft: bool = False) -> None:
    tf = deck.textbox(s, x, y, w, h)
    for bullet in bullets:
        segments, records = resolve_text(bullet, draft)
        deck.record(records)
        deck.par(tf, segments, size, bullet=True, after=8)


def render_images(deck: Deck, s, images: list[tuple[str, str]], x: float, y: float, w: float,
                  h: float, draft: bool = False) -> None:
    gap = 0.20
    count = len(images)
    width = (w - gap * (count - 1)) / count
    for k, (caption, path) in enumerate(images):
        deck.add_image(s, path, x + k * (width + gap), y, width, h - 0.55)
        tf = deck.textbox(s, x + k * (width + gap), y + h - 0.50, width, 0.50)
        segments, records = resolve_text(caption, draft)
        deck.record(records)
        deck.par(tf, segments, 9.5, color=MUTED, italic=True, after=0)


def render_slide(deck: Deck, slide: Slide, draft: bool) -> None:
    notes, note_records = resolve_plain(deck.note_text(slide), draft)
    if not notes.strip():
        raise DeckError(f"slide {slide.title!r} has no speaker notes")
    if slide.title.lower() == "title":
        render_title(deck, slide, notes)
        deck.record(note_records)
        return
    s = deck.slide(slide.title, "", "")
    deck.record(note_records)
    s.notes_slide.notes_text_frame.text = notes
    if slide.takeaway:
        segments, records = resolve_text(slide.takeaway, draft)
        deck.record(records)
        deck.par(deck.textbox(s, MARGIN, 0.96, CONTENT_W, 0.55), segments, 13,
                 italic=True, after=0)
    if slide.planned:
        base.add_par(deck.textbox(s, SLIDE_W - MARGIN - 2.2, 0.34, 2.2, 0.3),
                     "PLANNED · results pending", 9, color=RED, bold=True, after=0,
                     align=PP_ALIGN.RIGHT)
    if slide.cards:
        render_cards(deck, s, slide, draft)
        return
    if slide.table and slide.images and slide.bullets:
        used = render_table(deck, s, slide.table, MARGIN, 1.62, CONTENT_W, size=11.5,
                            row_h=0.44, draft=draft)
        render_bullets(deck, s, slide.bullets, MARGIN, 1.62 + used + 0.25, 6.4,
                       5.2 - used, size=12.5, draft=draft)
        render_images(deck, s, slide.images, MARGIN + 6.7, 1.62 + used + 0.20,
                      CONTENT_W - 6.7, 5.2 - used)
        return
    if slide.table and slide.bullets:
        compact = len(slide.table) > 7
        row_h = 0.32 if compact else 0.44
        size = 10.5 if compact else 11.5
        used = render_table(deck, s, slide.table, MARGIN, 1.62, CONTENT_W, size=size,
                            row_h=row_h, draft=draft)
        render_bullets(deck, s, slide.bullets, MARGIN, 1.62 + used + 0.25, CONTENT_W,
                       7.0 - 1.62 - used - 0.25, size=11.5 if compact else 13.5, draft=draft)
        return
    if slide.table:
        dense = len(slide.table) > 10
        render_table(deck, s, slide.table, MARGIN, 1.62, CONTENT_W,
                     size=9.5 if dense else 10.5,
                     row_h=0.33 if dense else 0.38, draft=draft)
        return
    if slide.images:
        render_images(deck, s, slide.images, MARGIN, 1.62, CONTENT_W, 5.2, draft)
        return
    render_bullets(deck, s, slide.bullets, MARGIN, 1.62, CONTENT_W, 5.3, draft=draft)


def render_title(deck: Deck, slide: Slide, notes: str) -> None:
    # Synthetic test fixtures may retain anonymous identities; the real deck uses
    # the four public contributors' names and GitHub handles.
    identity = re.compile(
        r"(?:\[Name \d+\] \(\[UNI \d+\]\)|"
        r"(?:Slides? [0-9]+(?:–[0-9]+)? · )?[A-Z][A-Za-z-]+ [A-Z][A-Za-z-]+ \([A-Za-z0-9-]+\))"
        r"(?: \[[^\]]+\]| · .+)?"  # optional role in either deck
    )
    members = [line for line in slide.bullets if identity.fullmatch(line)]
    if len(members) != 4:
        raise DeckError("title slide needs exactly four team identity lines")
    other = [line for line in slide.bullets if line not in members]
    s = deck.slide("", "", notes)
    base.add_par(deck.textbox(s, MARGIN, 1.15, CONTENT_W, 1.5),
                 other[0] if other else slide.title, 34, color=NAVY, bold=True, after=0)
    if len(other) > 1:
        base.add_par(deck.textbox(s, MARGIN, 2.55, CONTENT_W, 0.6), other[1], 18,
                     color=BLUE, after=0)
    base.shape(s, MARGIN, 3.45, 2.6, 0.06, GREEN)
    tf = deck.textbox(s, MARGIN, 3.85, CONTENT_W, 2.1)
    for line in members:
        deck.par(tf, [(line, False)], 17, color=INK, after=8)


# --------------------------------------------------------------------------- layout audit


def _frame_height(tf, width: float, draft: bool = False) -> tuple[float, str]:
    total = 0.0
    sample = ""
    for paragraph in tf.paragraphs:
        text = "".join(run.text for run in paragraph.runs)
        if draft:
            # A missing token is a placeholder; measure a typical value, not its long key.
            text = re.sub(r"MISSING:[A-Za-z0-9_.\-]+", "0.00%", text)
        sizes = [run.font.size.pt for run in paragraph.runs if run.font.size]
        size = max(sizes) if sizes else 10.0
        line_h = size * 1.22 / 72.0
        usable = max(width - 0.14, 0.20)
        per_line = max(int(usable / (0.55 * size / 72.0)), 1)
        lines = sum(max(1, math.ceil(len(part) / per_line)) for part in text.split("\n"))
        after = (paragraph.space_after.pt / 72.0) if paragraph.space_after is not None else 0.0
        total += lines * line_h + after
        if text:
            sample = text
    return total, sample


def check_layout(prs, draft: bool = False) -> int:
    """Fail when a text block does not fit, or a shape leaves the slide.

    In draft mode a ``MISSING:<key>`` placeholder is measured as a typical value so a
    preview of a not-yet-computed cell is not rejected for its key's length.
    """
    problems: list[str] = []
    checked = 0
    slide_w, slide_h = prs.slide_width, prs.slide_height
    for number, slide in enumerate(prs.slides, start=1):
        for shape in slide.shapes:
            if shape.left < 0 or shape.top < 0 or shape.left + shape.width > slide_w + 1000 \
                    or shape.top + shape.height > slide_h + 1000:
                problems.append(f"slide {number}: shape {shape.shape_id} leaves the slide")
            if shape.has_table:
                table = shape.table
                for i, row in enumerate(table.rows):
                    height = table.rows[i].height / 914400.0
                    for j, cell in enumerate(row.cells):
                        width = table.columns[j].width / 914400.0
                        used, sample = _frame_height(cell.text_frame, width, draft)
                        checked += 1
                        if used > height - 0.02:
                            problems.append(
                                f"slide {number}: table cell {sample[:40]!r} needs "
                                f"{used:.2f}in in a {height:.2f}in row")
            elif shape.has_text_frame and shape.text_frame.text.strip():
                width = shape.width / 914400.0
                height = shape.height / 914400.0
                used, sample = _frame_height(shape.text_frame, width, draft)
                checked += 1
                if used > height - 0.02:
                    problems.append(
                        f"slide {number}: text {sample[:40]!r} needs {used:.2f}in "
                        f"in a {height:.2f}in box")
    if problems:
        raise LayoutError("layout overflow:\n  " + "\n  ".join(problems))
    return checked


# --------------------------------------------------------------------------- build


def slide_seconds(slide: Slide) -> int:
    """The target time at the start of a slide's first speaker note, in seconds."""
    if not slide.notes:
        raise DeckError(f"slide {slide.title!r} has no speaker notes")
    match = TARGET_TIME.match(slide.notes[0].strip())
    if not match:
        raise DeckError(
            f"slide {slide.title!r} notes must begin with a target time like [0:50]")
    return int(match.group(1)) * 60 + int(match.group(2))


def check_target_times(slides: list[Slide]) -> int:
    """Sum the main slides' target times and fail above 8:00; appendix is not presented."""
    total = 0
    for slide in slides:
        seconds = slide_seconds(slide)
        if not slide.title.lower().startswith("appendix"):
            total += seconds
    if total > MAX_MAIN_SECONDS:
        raise DeckError(
            f"main slides target {total // 60}:{total % 60:02d}, over the 8:00 limit")
    return total


def write_sources(records: list[dict[str, Any]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    seen: set[tuple[int, str, str]] = set()
    rows = []
    for record in records:
        key = (record["slide"], record["key"], record["fmt"])
        if key in seen:
            continue
        seen.add(key)
        rows.append({
            "slide": record["slide"],
            "token": record["key"],
            "value": record["text"] if not record["missing"] else f"MISSING:{record['key']}",
            "file": record["file"],
            "selector": record["selector"],
            "producing_script": record["script"],
        })
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["slide", "token", "value", "file",
                                                    "selector", "producing_script"])
        writer.writeheader()
        writer.writerows(rows)


def _relative(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def build(md_path: Path = SOURCE_MD, out_path: Path = OUT, sources_path: Path = SOURCES,
          draft: bool = False) -> dict[str, Any]:
    slides = parse_source(Path(md_path).read_text(encoding="utf-8"))
    target = check_target_times(slides)
    deck = Deck()
    main = appendix = held_back = 0
    for slide in slides:
        is_appendix = slide.title.lower().startswith("appendix")
        if slide.planned and not draft:
            held_back += 1
            continue
        render_slide(deck, slide, draft)
        if is_appendix:
            appendix += 1
        else:
            main += 1
    if not draft and main > 11:
        raise DeckError(f"the main deck has {main} slides; keep it to 11 or fewer")
    if draft:
        missing = sum(1 for record in deck.records if record["missing"])
    else:
        missing = 0
    checked = check_layout(deck.prs, draft)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    deck.prs.save(out_path)
    audit = sources_path if not draft else sources_path.with_name("sources_draft.csv")
    write_sources(deck.records, audit)
    summary = {
        "slides": main + appendix,
        "main": main,
        "appendix": appendix,
        "held_back": held_back,
        "missing": missing,
        "text_blocks_checked": checked,
        "target_seconds": target,
        "out": _relative(out_path),
        "sources": _relative(audit),
    }
    mode = "draft" if draft else "final"
    print(f"wrote {summary['out']} ({summary['slides']} slides: {main} main + {appendix} appendix; "
          f"{held_back} planned held back; {missing} missing tokens; {checked} text blocks checked)")
    print(f"main-slide target time: {target // 60}:{target % 60:02d} of 8:00")
    print(f"wrote {summary['sources']} ({mode})")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--draft", action="store_true",
                        help="render planned slides and mark missing tokens in red")
    parser.add_argument("--source", type=Path, default=SOURCE_MD)
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--sources", type=Path, default=SOURCES,
                        help="audit CSV to write (default results/deck/sources.csv)")
    args = parser.parse_args(argv)
    try:
        build(args.source, args.out, args.sources, draft=args.draft)
    except DeckError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
