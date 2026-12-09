"""Shared cohort runner: the paper's simulation over any cohort range, any pair selection.

``scripts/03_replicate.py::build_cohort`` is the replication engine: it loads one cohort's
formation window, builds the eligible universe and the normalized prices, forms the paper's
distance pairs, simulates the six-month trading window and caches the result.  This module
does the same load **once** and then lets a *selection* replace the pair ranking, so E2
(refined selection), E3 (ML ranking) and the cost model all run through one implementation of
the simulation instead of their own copies of it.

The selection contract
----------------------
A selection is a callable ``select(prices, context) -> pairs``.  ``prices`` is the wide
formation panel of normalized prices (dates x permno, rebased to 1 on the first row).
``context`` is a :class:`SelectionContext` carrying the label-day row (``siccd``, ``cap``,
``exch``, ``common`` per permno), the formation returns, the normalized prices and the
paper's distance ranking (``candidates``, the full ``select_pairs`` output).  The returned
frame has the columns of ``select_pairs`` (``rank, permno_1, permno_2, distance, sigma``),
rank 1 = best; ``simulate_cohort`` reads ``sigma`` as the pair's formation spread.

:class:`SelectionSpec` is the named, JSON-serializable form of a selection (an import path
plus keyword arguments) that a subprocess worker can rebuild, which is what
:func:`run_period` needs to build cohorts in parallel.  A plain callable is accepted too and
runs in this process.

What is simulated
-----------------
Everything the replication's unrestricted path does: the same universe filters
(``project.data.formation_universe``), the same normalization
(``project.features.normalized_prices``), the same entry rule and delisting handling
(``project.models.simulate_cohort`` with the continued formation normalization), the same
short weights (``"position"``) and the same capital bases (``committed`` and ``employed``
via ``project.evaluation.portfolio_monthly``).  There are no Table 3 sectors here.  The
settings live in ``extension.runner`` and default to the shipped replication's values, so
the ``distance`` selection reproduces the staged cohorts exactly (the identity check in the
PR runs it on all 474 cohorts).

Portfolios
----------
``top5``, ``top20``, ``101-120`` and ``all`` are taken from each selection's re-ranked list.
A portfolio is reported for a cohort only when the selection kept at least as many pairs as
the portfolio's largest rank (5, 20, 120); otherwise the cohort contributes no row for that
portfolio and the overlap average uses the cohorts that could fill it.  ``all`` is always
reported.  This keeps the portfolios comparable across methods: a method that keeps 12
pairs never reports a "top20" built from 12 pairs.

Caching
-------
``run_period`` caches every cohort under ``cache_dir("runner")/<cache_name>/<selection>/
YYYY-MM/``: ``pairs.parquet``, ``w{wait}_trades.parquet``, ``monthly.parquet`` and
``summary.json`` (written last, so its presence means the cohort is complete).  A rerun skips
a cohort whose summary lists the requested waits.  ``aggregate`` then averages the six
overlapping cohorts into the shared monthly schema plus a ``method`` column.

Rebuilding
----------
Every selection of a cache name has a manifest of its own beside the shared
``cache_meta.json`` stamp (``<cache_name>/<selection>/manifest.json``).  It records the
selection's ``factory`` and ``params``, the simulate hook and the configuration it reads at
run time (the copula thresholds and families), the source of the modules that build it (the
factory's module, the hook's module or ``project.models``, ``project.features``,
``project.evaluation`` and this module), the identity of the whole processed daily panel,
the trading-calendar index, the security header the ``same_issuer`` exclusion reads and any
selection parameter that names an existing file, and the shared settings with the sample
end.  The ``inputs`` part is independent of the cohort range, so resuming a cache over
another range reuses it.

``run_period`` checks every selection's manifest before deciding what is pending.  When a
manifest is absent (an old cache) or differs, it prints one line naming the changed parts,
deletes **only that selection's** cohort directories under ``<cache_name>/<selection>/`` and
rebuilds the requested cohorts; the other selections of the same cache name are untouched.
The manifest is written only after every requested cohort of that selection is cached, so an
interrupted run is rebuilt next time.  An identical rerun reuses everything and prints that
it did.

``GGR_FORCE_REBUILD=1`` (``project.extension.manifest.force_rebuild``) makes every check
fail, so every selection is rebuilt.  Code outside the modules a manifest names is not
tracked: after changing it, set ``GGR_FORCE_REBUILD=1`` once.

The simulation hook
-------------------
``simulate`` defaults to ``project.models.simulate_cohort``.  A later copula task plugs its
own trading rule in by passing a callable with the same signature
``simulate(pairs, trade_returns, terminal, *, wait, start_levels, trigger_mult)`` that
returns a ``CohortResult``-like object (``.trades``, ``.opened``, ``.pair_returns`` and the
per-pair payoff tables ``portfolio_monthly`` reads).  Empty selections always go through
``simulate_cohort``, which returns its empty result without touching the data.

``run_period`` takes the same hook as ``simulate``.  It may be ``None`` (the paper's
``simulate_cohort``, the default), a plain callable (run in this process, like a
plain-callable selection) or a ``"module:attribute"`` string that the shard children
import themselves.  The hook's spec is recorded in the cache stamp: a cache built with one
trading rule is refused under another, so a copula cache can never be resumed as a
two-sigma cache or the reverse.  A cache stamped before this option existed counts as
``simulate_cohort``.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from project.data import (
    DAILY_INDEX_FILE,
    PROCESSED_DIR,
    SECURITY_HEADER_FILE,
    _as_date,
    _year_files,
    formation_columns,
    formation_universe,
    issuer_map,
    load_daily,
    pin_arrow_threads,
    trading_calendar,
)
from project.evaluation import (
    PORTFOLIOS,
    overlap_average,
    portfolio_monthly,
    trading_components,
)
from project.extension import cache_dir, ext_config, manifest
from project.features import normalized_prices, select_pairs
from project.models import CohortResult, simulate_cohort
from project.paths import ROOT

#: The reader the module was imported with; ``_read_panel`` defers to a replaced one.
_LOAD_DAILY = load_daily

#: The capital bases every extension series is reported on (proposal section 5).
CAPITALS: tuple[str, ...] = ("committed", "employed")

#: The waits the replication ships (0: same-day close, 1: one-day delay).
WAITS: tuple[int, ...] = (0, 1)

#: The cache stamp of the paper's trading rule (``simulate=None`` in the API).
DEFAULT_SIMULATE = "project.models:simulate_cohort"

#: Modules whose source a selection's cache depends on, beyond its factory and simulate hook.
#: ``project.data`` is here because ``run_cohort`` calls its ``formation_universe``,
#: ``formation_columns``, ``load_daily``, ``trading_calendar`` and ``issuer_map``: editing
#: the universe, the day rule or the loader changes every cohort a selection builds.
SHARED_CODE_MODULES: tuple[str, ...] = (
    "project.data",
    "project.features",
    "project.evaluation",
    "project.extension.runner",
)

#: The configuration block each simulate hook reads at run time: module -> (block, key).
SIMULATE_CONFIG: dict[str, tuple[str, str]] = {
    "project.extension.copula": ("e2", "copula"),
    "project.extension.stability": ("e4", "monitor"),
}

#: The columns a selection must return, in ``select_pairs`` order.
PAIR_COLUMNS: tuple[str, ...] = ("rank", "permno_1", "permno_2", "distance", "sigma")

#: Cohorts per shard file, as in ``scripts/03_replicate.py``: small shards keep the workers
#: busy to the end and surface a failure within a few cohorts.  Each shard pays one
#: interpreter start (about a second: numpy, pandas, pyarrow and the project modules), so
#: the deal below aims at three waves of ``workers`` shards rather than many small ones.
SHARD_COHORTS = 60

#: ``extension.runner`` defaults: the shipped replication's formation and engine options.
DEFAULT_SETTINGS: dict[str, Any] = {
    "universe": "vol_common",
    "max_stale_share": 0.95,
    "same_issuer": "exclude",
    "trigger_sigma": "rms",
    "trigger_mult": 2.0,
    "short_weights": "position",
    "waits": [0, 1],
    "capitals": ["committed", "employed"],
    "workers": 4,
}

Month = tuple[int, int]


# --------------------------------------------------------------------------------------
# Settings and month arithmetic
# --------------------------------------------------------------------------------------
def settings() -> dict[str, Any]:
    """The ``extension.runner`` block with the replication's values filling any gap.

    ``same_issuer`` is turned into the boolean ``exclude_same_issuer`` the engine uses, and
    ``max_stale_share`` accepts ``null``/``none`` for "no stale-quote screen".
    """
    block = dict(ext_config("runner") or {})
    out = {**DEFAULT_SETTINGS, **block}
    out["waits"] = tuple(int(w) for w in out["waits"])
    out["capitals"] = tuple(str(c) for c in out["capitals"])
    stale = out["max_stale_share"]
    out["max_stale_share"] = None if stale is None or str(stale).lower() == "none" else float(stale)
    out["exclude_same_issuer"] = str(out["same_issuer"]) == "exclude"
    out["trigger_mult"] = float(out["trigger_mult"])
    out["workers"] = int(out["workers"])
    return out


def as_month(value) -> Month:
    """``(year, month)`` from ``"YYYY-MM"``, a ``(year, month)`` pair or a timestamp."""
    if isinstance(value, (tuple, list)):
        return int(value[0]), int(value[1])
    if isinstance(value, (pd.Timestamp, date)):
        return int(value.year), int(value.month)
    text = str(value).strip()
    year, month = text.split("-")[:2]
    return int(year), int(month)


def month_start(month: Month) -> date:
    """First calendar day of the month."""
    return pd.Period(year=month[0], month=month[1], freq="M").start_time.date()


def month_end(month: Month) -> date:
    """Last calendar day of the month."""
    return pd.Period(year=month[0], month=month[1], freq="M").end_time.date()


def shift_month(month: Month, k: int) -> Month:
    """``month`` shifted by ``k`` calendar months."""
    period = pd.Period(year=month[0], month=month[1], freq="M") + k
    return int(period.year), int(period.month)


def cohort_months(start, end) -> list[Month]:
    """All cohort first-trading months in ``[start, end]`` inclusive."""
    first, last = as_month(start), as_month(end)
    out: list[Month] = []
    current = first
    while current <= last:
        out.append(current)
        current = shift_month(current, 1)
    return out


def month_label(month: Month) -> str:
    """``"YYYY-MM"``."""
    return f"{month[0]:04d}-{month[1]:02d}"


# --------------------------------------------------------------------------------------
# Selections
# --------------------------------------------------------------------------------------
@dataclass(frozen=True)
class SelectionContext:
    """Everything a selection may read about one cohort.

    ``label_day`` is the last formation day's row, indexed by permno, with the columns
    ``cap``, ``exch``, ``common`` and ``siccd`` (the replication's label-day read).
    ``formation_returns`` is the wide raw daily return panel, ``prices`` its normalized
    cumulative index.  ``candidates`` is the paper's full distance ranking
    (``select_pairs(prices, issuers, sigma)``), rank 1 = closest pair.
    """

    year: int
    month: int
    end: Month
    label_day: pd.DataFrame
    formation_returns: pd.DataFrame
    prices: pd.DataFrame
    candidates: pd.DataFrame
    issuers: pd.Series | None = None
    sigma: str = "rms"


@dataclass(frozen=True)
class SelectionSpec:
    """A named selection that a subprocess worker can rebuild: ``module:attribute`` + kwargs.

    Calling the spec calls the built function, so a spec is a selection itself and can be
    passed to :func:`run_cohort`; :func:`run_period` additionally serializes it to a shard
    file, which is how parallel workers get the same rule.
    """

    name: str
    factory: str
    params: Mapping[str, Any] = field(default_factory=dict)

    def build(self) -> Callable:
        """Import and call the factory, returning the selection callable."""
        module_name, _, attribute = str(self.factory).partition(":")
        if not module_name or not attribute:
            raise ValueError(f"factory must be 'module:attribute', got {self.factory!r}")
        target: Any = importlib.import_module(module_name)
        for part in attribute.split("."):
            target = getattr(target, part)
        return target(**dict(self.params))

    def __call__(self, prices: pd.DataFrame, context: SelectionContext) -> pd.DataFrame:
        return self.build()(prices, context)

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe form for a shard file."""
        return {"name": self.name, "factory": self.factory, "params": dict(self.params)}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SelectionSpec:
        """The inverse of :meth:`to_dict`."""
        return cls(name=str(data["name"]), factory=str(data["factory"]),
                   params=dict(data.get("params") or {}))


def _named_selections(selections) -> list[tuple[str, Any]]:
    """``[(name, selection)]`` from a mapping, ``(name, fn)`` pairs or named callables."""
    if isinstance(selections, Mapping):
        items = [(str(name), fn) for name, fn in selections.items()]
    else:
        items = []
        for item in selections:
            if isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], str):
                items.append((item[0], item[1]))
            else:
                name = getattr(item, "name", None) or getattr(item, "__name__", None)
                if not name:
                    raise TypeError(
                        "each selection needs a name: pass a mapping name -> callable")
                items.append((str(name), item))
    names = [name for name, _ in items]
    if not items:
        raise ValueError("at least one selection is required")
    if len(set(names)) != len(names):
        raise ValueError(f"duplicate selection names: {names}")
    return items


def _as_pairs(frame) -> pd.DataFrame:
    """Validate a selection's return value and keep the ``select_pairs`` columns."""
    frame = pd.DataFrame(frame)
    missing = [column for column in PAIR_COLUMNS if column not in frame.columns]
    if missing:
        raise ValueError(f"a selection must return columns {PAIR_COLUMNS}; missing {missing}")
    frame = frame.loc[:, list(PAIR_COLUMNS)]
    if frame["rank"].duplicated().any():
        raise ValueError("a selection returned duplicate ranks")
    return frame


def _empty_pairs() -> pd.DataFrame:
    """The empty ``select_pairs`` frame with the right dtypes."""
    return pd.DataFrame({
        "rank": pd.Series(dtype=np.int64),
        "permno_1": pd.Series(dtype=np.int64),
        "permno_2": pd.Series(dtype=np.int64),
        "distance": pd.Series(dtype=float),
        "sigma": pd.Series(dtype=float),
    })


def _empty_monthly() -> pd.DataFrame:
    """An empty monthly frame in the runner's cached schema."""
    return pd.DataFrame({
        "wait": pd.Series(dtype=np.int64),
        "portfolio": pd.Series(dtype=object),
        "capital": pd.Series(dtype=object),
        "month_end": pd.Series(dtype="datetime64[ns]"),
        "monthly_return": pd.Series(dtype=float),
    })


def _portfolio_ranks(pairs: pd.DataFrame, portfolio: str) -> tuple[bool, Sequence[int] | None]:
    """``(include, ranks)`` for one portfolio on one selection's list.

    ``ranks`` is ``None`` for "all".  ``include`` is False when the list is shorter than the
    portfolio's largest rank: a 12-pair list cannot fill ``top20``, and a smaller "top20"
    would not be comparable with the distance selection's.
    """
    ranks = PORTFOLIOS[portfolio]
    if ranks is not None and len(pairs) < max(ranks):
        return False, None
    return True, ranks


# --------------------------------------------------------------------------------------
# One cohort
# --------------------------------------------------------------------------------------
@dataclass
class CohortOutput:
    """One selection's result for one cohort.

    ``pairs`` is the re-ranked selection, ``trades`` maps wait -> the engine's trade log,
    ``monthly`` holds the portfolio monthly rows (``wait, portfolio, capital, month_end,
    monthly_return``) and ``summary`` the per-cohort inputs the E2 summary tables read.
    """

    pairs: pd.DataFrame
    trades: dict[int, pd.DataFrame]
    monthly: pd.DataFrame
    summary: dict[str, Any]


def _read_panel(start, end, columns: Sequence[str]) -> pd.DataFrame:
    """``load_daily``'s rows for a window, with the date cast inside pyarrow.

    ``load_daily`` reads the date as an object array of ``datetime.date`` objects and then
    converts it, so a block read holds that array (tens of megabytes of Python objects)
    next to the table it came from, then slices and sorts full copies.  Casting ``date32``
    to a timestamp in arrow makes ``to_pandas`` produce ``datetime64[ns]`` directly, and
    asking pyarrow for exactly the requested columns makes the column slice unnecessary.
    The processed files are written sorted by ``(date, permno)``, so the date filter keeps
    the order ``load_daily``'s ``sort_values`` would produce; a file that is not sorted
    falls back to ``load_daily``.
    """
    import pyarrow as pa
    import pyarrow.dataset as ds

    if load_daily is not _LOAD_DAILY:
        # A caller (the tests) replaced the reader: use it for the whole window.
        return load_daily(start, end, columns)
    start_d, end_d = _as_date(start), _as_date(end)
    files = _year_files(start_d, end_d)
    if not files:
        return load_daily(start, end, columns)
    dataset = ds.dataset(files, format="parquet")
    flt = (ds.field("date") >= start_d) & (ds.field("date") <= end_d)
    table = dataset.to_table(filter=flt, columns=list(columns), use_threads=False)
    index = table.schema.get_field_index("date")
    if index >= 0:
        field = table.schema.field(index)
        table = table.set_column(
            index, pa.field(field.name, pa.timestamp("ns")),
            table.column(index).cast(pa.timestamp("ns")))
    frame = table.to_pandas(self_destruct=True)
    sort_keys = [column for column in ("date", "permno") if column in frame.columns]
    if sort_keys == ["date", "permno"] and len(frame) > 1:
        dates = frame["date"].to_numpy()
        permnos = frame["permno"].to_numpy()
        same_day = dates[1:] == dates[:-1]
        sorted_rows = bool(
            (dates[1:] >= dates[:-1]).all()
            and not (same_day & (permnos[1:] < permnos[:-1])).any()
        )
    elif sort_keys:
        sorted_rows = bool(frame[sort_keys[0]].is_monotonic_increasing)
    else:
        sorted_rows = True
    if not sorted_rows:
        return load_daily(start, end, columns)
    return frame


def run_cohort(
    year: int,
    month: int,
    selections,
    *,
    end,
    waits: Iterable[int] = WAITS,
    simulate: Callable | None = None,
    issuers: pd.Series | None = None,
) -> dict[str, CohortOutput]:
    """Run the paper's simulation for one cohort under each selection.

    Loads the cohort once, exactly as ``build_cohort`` does for the unrestricted pairs, then
    applies every selection to the same normalized prices and simulates each selection's
    pairs for every wait.  ``end`` is the sample end month (the trading window is cut there,
    as the replication cuts it).  ``simulate`` is the trading-rule hook; see the module
    docstring.  ``issuers`` is the issuer map a shard reads once; it defaults to reading
    it here, so a plain caller is unchanged.

    Returns ``{selection name: CohortOutput}`` in the order the selections were given.
    """
    cfg = settings()
    end = as_month(end)
    waits = tuple(int(w) for w in waits)
    if not waits:
        raise ValueError("waits must not be empty")
    named = _named_selections(selections)
    simulate = simulate_cohort if simulate is None else simulate

    formation_start = month_start(shift_month((year, month), -12))
    formation_end = month_end(shift_month((year, month), -1))
    trade_start = month_start((year, month))
    trade_end = min(month_end(shift_month((year, month), 5)), month_end(end))

    formation_calendar = trading_calendar(formation_start, formation_end)
    if len(formation_calendar) == 0:
        raise ValueError(f"No formation days for cohort {year}-{month:02d}")
    formation_columns_ = [*formation_columns(cfg["universe"], cfg["max_stale_share"]), "date"]
    form_panel = _read_panel(formation_start, formation_end, formation_columns_)
    universe = formation_universe(
        formation_start, formation_end, universe=cfg["universe"],
        max_stale_share=cfg["max_stale_share"], panel=form_panel,
    )
    form = form_panel.loc[form_panel["permno"].isin(set(universe)), ["permno", "date", "ret"]]
    del form_panel
    formation_returns = form.pivot(
        index="date", columns="permno", values="ret").sort_index()
    del form
    prices = normalized_prices(formation_returns)

    # ``issuers`` is the same read-only map for every cohort of a shard: the caller passes
    # the one it read once, and a plain caller still gets the per-cohort read.
    if issuers is None and cfg["exclude_same_issuer"]:
        issuers = issuer_map()
    candidates = select_pairs(prices, issuers, cfg["trigger_sigma"])
    # The label day is read after the cohort's own formation slice is released: its read is
    # the second-largest allocation of a cohort, and a cohort's peak should be one slice,
    # not a slice and a label day.  The frame keeps every column and every permno: the ML
    # features read it whole (size deciles are formed over the whole market).
    label_day = load_daily(
        formation_calendar[-1], formation_calendar[-1],
        ["permno", "cap", "exch", "common", "siccd"],
    ).set_index("permno")
    context = SelectionContext(
        year=int(year), month=int(month), end=end, label_day=label_day,
        formation_returns=formation_returns, prices=prices, candidates=candidates,
        issuers=issuers, sigma=cfg["trigger_sigma"],
    )
    selected = {name: _as_pairs(select(prices, context)) for name, select in named}
    levels = prices.iloc[-1]
    # The formation panel is only needed to form and rank pairs; free it before the trading
    # read so a worker's peak is one cohort's data, not two.
    del context, formation_returns, prices

    legs = sorted({
        int(permno)
        for pairs in selected.values()
        for permno in pd.concat([pairs["permno_1"], pairs["permno_2"]])
    })
    calendar = trading_calendar(trade_start, trade_end)
    if len(calendar) == 0:
        raise ValueError(f"No trading days for cohort {year}-{month:02d}")
    if legs:
        traded = load_daily(
            calendar[0], calendar[-1], ["permno", "date", "ret", "terminal"], permnos=legs)
        rets = traded.pivot(index="date", columns="permno", values="ret").reindex(
            index=calendar, columns=legs)
        terminal = traded.pivot(index="date", columns="permno", values="terminal").reindex(
            index=calendar, columns=legs).eq(True)
        del traded
    else:
        rets = pd.DataFrame(index=calendar, columns=[], dtype=float)
        terminal = pd.DataFrame(False, index=calendar, columns=[], dtype=bool)

    outputs: dict[str, CohortOutput] = {}
    for name, pairs in selected.items():
        outputs[name] = _simulate_selection(
            pairs, rets, terminal, levels, waits, simulate, cfg,
            method=name, label=month_label((year, month)),
        )
    return outputs


def _simulate_selection(
    pairs: pd.DataFrame,
    rets: pd.DataFrame,
    terminal: pd.DataFrame,
    levels: pd.Series,
    waits: tuple[int, ...],
    simulate: Callable,
    cfg: dict[str, Any],
    *,
    method: str,
    label: str,
) -> CohortOutput:
    """Simulate one selection's pairs for every wait and collect its monthly rows."""
    trades: dict[int, pd.DataFrame] = {}
    rows: list[dict[str, Any]] = []
    summary: dict[str, Any] = {
        "method": method,
        "cohort": label,
        "waits": list(waits),
        "pairs": len(pairs),
        "stocks": int(pd.concat([pairs["permno_1"], pairs["permno_2"]]).nunique())
        if len(pairs) else 0,
        "portfolios": [],
        "trading": {},
    }
    sigma = pairs.set_index("rank")["sigma"]
    result_wait1: CohortResult | None = None
    for wait in waits:
        if pairs.empty:
            result = simulate_cohort(pairs, rets, terminal, wait=wait, start_levels=levels)
        else:
            result = simulate(
                pairs, rets, terminal, wait=wait, start_levels=levels,
                trigger_mult=cfg["trigger_mult"],
            )
        trades[wait] = result.trades
        for portfolio in PORTFOLIOS:
            include, ranks = _portfolio_ranks(pairs, portfolio)
            if not include:
                continue
            if portfolio not in summary["portfolios"]:
                summary["portfolios"].append(portfolio)
            for capital in cfg["capitals"]:
                monthly = portfolio_monthly(result, ranks, capital, cfg["short_weights"])
                rows += [
                    {"wait": wait, "portfolio": portfolio, "capital": capital,
                     "month_end": ts, "monthly_return": float(value)}
                    for ts, value in monthly.items()
                ]
        if wait == 1:
            result_wait1 = result
    if result_wait1 is not None:
        components = trading_components(result_wait1, sigma, None, cfg["trigger_mult"])
        summary["trading"] = {
            key: (bool(value) if isinstance(value, (bool, np.bool_)) else float(value))
            for key, value in components.items()
        }
        opened = int(result_wait1.opened.sum())
        summary["opened_w1"] = opened
        summary["share_opened_w1"] = opened / len(pairs) if len(pairs) else float("nan")
    monthly = pd.DataFrame(rows, columns=list(_empty_monthly().columns)) if rows else _empty_monthly()
    if len(monthly):
        monthly["wait"] = monthly["wait"].astype(int)
    return CohortOutput(pairs=pairs, trades=trades, monthly=monthly, summary=summary)


# --------------------------------------------------------------------------------------
# The cohort cache
# --------------------------------------------------------------------------------------
def _selection_dir(root: Path, cache_name: str, selection: str, year: int,
                   month: int) -> Path:
    """``<root>/<cache_name>/<selection>/YYYY-MM``."""
    return Path(root) / cache_name / selection / f"{year:04d}-{month:02d}"


def _write_json_atomically(path: Path, payload) -> Path:
    """Replace ``path`` with ``payload`` in one rename: readers see the old file or the new."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    os.close(handle)
    staged = Path(name)
    try:
        staged.write_text(json.dumps(payload, default=float) + "\n")
        os.replace(staged, path)
    except BaseException:
        staged.unlink(missing_ok=True)
        raise
    return path


def _write_selection(root: Path, cache_name: str, selection: str, year: int, month: int,
                     output: CohortOutput) -> None:
    """Cache one cohort's selection; ``summary.json`` last, so it marks completeness."""
    directory = _selection_dir(root, cache_name, selection, year, month)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "summary.json").unlink(missing_ok=True)
    output.pairs.to_parquet(directory / "pairs.parquet")
    for wait, trades in output.trades.items():
        trades.to_parquet(directory / f"w{wait}_trades.parquet")
    output.monthly.to_parquet(directory / "monthly.parquet")
    _write_json_atomically(directory / "summary.json", output.summary)


def _cohort_cached(root: Path, cache_name: str, selection: str, year: int, month: int,
                   waits: Iterable[int]) -> bool:
    """True when the cohort's selection cache is complete for ``waits``."""
    path = _selection_dir(root, cache_name, selection, year, month) / "summary.json"
    if not path.exists():
        return False
    try:
        cached = json.loads(path.read_text())
    except (OSError, ValueError):
        return False
    return {int(w) for w in waits} <= set(cached.get("waits", []))


def _simulate_spec(simulate) -> str:
    """The cache stamp of a simulate hook: ``module:attribute``, ``None`` = the engine's rule.

    A plain callable is recorded by its module and qualified name (the best stable identity
    a process cannot import); it only ever runs in this process, so the stamp is only there
    to stop its cache from being resumed under another rule.
    """
    if simulate is None:
        return DEFAULT_SIMULATE
    if isinstance(simulate, str):
        module_name, _, attribute = simulate.partition(":")
        if not module_name or not attribute:
            raise ValueError(f"simulate must be 'module:attribute', got {simulate!r}")
        return f"{module_name}:{attribute}"
    module = getattr(simulate, "__module__", None)
    name = getattr(simulate, "__qualname__", None) or getattr(simulate, "__name__", None)
    if module and name:
        return f"{module}:{name}"
    raise TypeError(
        "a plain-callable simulate needs a __module__ and a name so its cache can be "
        "stamped; pass a 'module:attribute' string instead")


def _resolve_simulate(simulate):
    """A simulate hook as a callable: ``None`` stays ``None``, a string is imported."""
    if simulate is None or callable(simulate):
        return simulate
    module_name, _, attribute = str(simulate).partition(":")
    if not module_name or not attribute:
        raise ValueError(f"simulate must be 'module:attribute', got {simulate!r}")
    target: Any = importlib.import_module(module_name)
    for part in attribute.split("."):
        target = getattr(target, part)
    if not callable(target):
        raise TypeError(f"simulate spec {simulate!r} does not name a callable")
    return target


def _selection_present(root: Path, cache_name: str, selection: str) -> bool:
    """True when the cache already holds any cohort directory for ``selection``."""
    directory = Path(root) / cache_name / selection
    return directory.is_dir() and any(child.is_dir() for child in directory.iterdir())


def _stamp_meta(root: Path, cache_name: str, cfg: dict[str, Any], end: Month,
                waits: Iterable[int], *, simulate=None,
                selections: Iterable[str] = ()) -> None:
    """Write (or verify) the cache's stamp, so two runs never mix settings or trading rules.

    The shared settings are one stamp per cache name, as before.  The simulate hook is
    recorded per selection (``"simulate": {selection: "module:attribute"}``) because one
    cache name can hold selections built with different rules: E2's ``copula`` selection
    trades through the copula hook while the other four trade through ``simulate_cohort``.
    A pre-change stamp has no ``simulate`` key and counts as ``simulate_cohort``; a selection
    with no stamp but an existing cache directory is also the paper's rule.
    """
    path = Path(root) / cache_name / "cache_meta.json"
    want = _settings_part(cfg, end, waits)
    names = [str(name) for name in selections]
    spec = _simulate_spec(simulate)
    if not path.exists():
        _write_json_atomically(path, {**want, "simulate": {name: spec for name in names}})
        return
    cached = json.loads(path.read_text())
    shared = {key: value for key, value in cached.items() if key != "simulate"}
    if shared != want:
        raise SystemExit(
            f"runner cache {cache_name!r} is stamped {shared}; this run would build "
            f"{want}. Use another --cache-name or remove the cache.")
    stored = cached.get("simulate")
    if isinstance(stored, Mapping):
        recorded = {str(name): str(value) for name, value in stored.items()}
    elif stored is None:
        recorded = {}
    else:  # a single spec string: every selection in the cache used it
        recorded = {"*": str(stored)}
    changed = False
    for name in names:
        if name in recorded:
            previous = recorded[name]
        elif "*" in recorded:
            previous = recorded["*"]
        elif _selection_present(root, cache_name, name):
            previous = DEFAULT_SIMULATE
        else:
            previous = None
        if previous is not None and previous != spec:
            raise SystemExit(
                f"runner cache {cache_name!r} selection {name!r} is stamped with simulate "
                f"{previous!r}; this run would use {spec!r}. Use another --cache-name or "
                f"remove that selection's cache.")
        if previous is None:
            recorded[name] = spec
            changed = True
        elif name not in recorded and "*" not in recorded:
            recorded[name] = previous  # backfill the implicit pre-change default
            changed = True
    if changed or stored is None:
        # Backfill a pre-change stamp (no ``simulate`` key) with the explicit default, so
        # the cache is fully stamped after the run that verified it.
        cached["simulate"] = recorded
        _write_json_atomically(path, cached)


def _as_spec(name: str, selection) -> SelectionSpec:
    """The serializable form of a selection, if it has one."""
    if isinstance(selection, SelectionSpec):
        return SelectionSpec(name=name, factory=selection.factory, params=selection.params)
    return SelectionSpec(name=name, factory="", params={})


# --------------------------------------------------------------------------------------
# Manifests: what a selection's cached cohorts were built from
# --------------------------------------------------------------------------------------
def _selection_identity(selection) -> dict[str, Any]:
    """The selection's ``factory`` and ``params`` (a plain callable by module:qualname)."""
    if isinstance(selection, SelectionSpec):
        return {"factory": str(selection.factory), "params": dict(selection.params)}
    module = getattr(selection, "__module__", "") or ""
    name = getattr(selection, "__qualname__", "") or getattr(selection, "__name__", "") or ""
    return {"factory": f"{module}:{name}" if module and name else "", "params": {}}


def _code_modules(identity: Mapping[str, Any], simulate_spec: str) -> list[str]:
    """The importable modules whose source the selection's cache depends on."""
    modules = set(SHARED_CODE_MODULES)
    factory = str(identity.get("factory") or "")
    if ":" in factory:
        modules.add(factory.partition(":")[0])
    if ":" in simulate_spec:
        modules.add(simulate_spec.partition(":")[0])
    return sorted(module for module in modules if module)


def _simulate_config(simulate_spec: str) -> dict[str, Any]:
    """The configuration a simulate hook reads at run time (the copula rule's block)."""
    entry = SIMULATE_CONFIG.get(str(simulate_spec).partition(":")[0])
    if entry is None:
        return {}
    block, key = entry
    return {f"{block}.{key}": (ext_config(block) or {}).get(key)}


def _settings_part(cfg: Mapping[str, Any], end: Month, waits: Iterable[int]) -> dict[str, Any]:
    """The shared settings and the sample end, as one manifest part."""
    return {
        "universe": cfg["universe"],
        "max_stale_share": cfg["max_stale_share"],
        "same_issuer": cfg["same_issuer"],
        "trigger_sigma": cfg["trigger_sigma"],
        "trigger_mult": cfg["trigger_mult"],
        "short_weights": cfg["short_weights"],
        "end": month_label(end),
        "waits": [int(w) for w in waits],
        "capitals": list(cfg["capitals"]),
    }


def _input_files(identity: Mapping[str, Any]) -> list[Path]:
    """Every file a selection can read, independent of the cohort range of this call.

    The whole processed daily panel (a run may read any year of it), the trading-calendar
    index, the security header the ``same_issuer`` exclusion reads, and any selection
    parameter that names an existing file (the industry SIC map).  A range-dependent list
    would rebuild the whole selection whenever the same cache is resumed over another range.
    """
    paths = sorted(PROCESSED_DIR.glob("*.parquet"))
    paths.extend([DAILY_INDEX_FILE, SECURITY_HEADER_FILE])
    for value in identity["params"].values():
        if not isinstance(value, str) or not value:
            continue
        path = Path(value)
        try:
            if path.is_file():
                paths.append(path)
        except OSError:  # a digest string long enough to break stat() is not a path
            continue
    return paths


def _manifest_path(root: Path, cache_name: str, selection: str) -> Path:
    """``<root>/<cache_name>/<selection>/manifest.json``: the selection's own manifest."""
    return Path(root) / cache_name / selection / "manifest.json"


def selection_manifest(
    selection,
    *,
    cfg: Mapping[str, Any],
    end_month: Month,
    waits: Iterable[int],
    simulate_spec: str,
) -> dict[str, Any]:
    """The manifest a selection's cache must have to be reused for this run.

    The ``inputs`` part is the whole processed panel and the files the selection reads, not
    just the years of the requested cohorts: resuming the same cache over another range
    must reuse it, not rebuild it.
    """
    identity = _selection_identity(selection)
    return manifest.build(
        "runner-selection",
        spec=identity,
        simulate={"hook": str(simulate_spec), "config": _simulate_config(simulate_spec)},
        code=manifest.code_identity(_code_modules(identity, simulate_spec)),
        inputs=manifest.files_identity(_input_files(identity)),
        settings=_settings_part(cfg, end_month, waits),
    )


def _rebuild_reason(path: Path, wanted: Mapping[str, Any]) -> str | None:
    """``None`` when the cache is current, else a one-line reason naming what changed."""
    if manifest.force_rebuild():
        return "forced"
    changed = manifest.differences(manifest.read(path), wanted)
    if not changed:
        return None
    if changed == ["absent"]:
        return "manifest absent"
    return "changed: " + ", ".join(changed)


def _clear_selection(root: Path, cache_name: str, selection: str) -> None:
    """Delete one selection's cached cohorts (and its manifest), and nothing else."""
    directory = Path(root) / cache_name / selection
    if directory.is_dir():
        shutil.rmtree(directory)


def _check_selection_manifests(
    root: Path,
    cache_name: str,
    named: Sequence[tuple[str, Any]],
    wanted: Mapping[str, Mapping[str, Any]],
) -> set[str]:
    """Clear every stale selection and return the names that must be rebuilt."""
    stale: set[str] = set()
    for name, _ in named:
        path = _manifest_path(root, cache_name, name)
        reason = _rebuild_reason(path, wanted[name])
        if reason is None:
            print(f"runner cache {cache_name!r} selection {name!r}: reused", flush=True)
            continue
        print(f"runner cache {cache_name!r} selection {name!r}: {reason}; rebuilding",
              flush=True)
        _clear_selection(root, cache_name, name)
        stale.add(name)
    return stale


# --------------------------------------------------------------------------------------
# A period: parallel shard workers, resumable
# --------------------------------------------------------------------------------------
@dataclass
class _Shard:
    """A launched shard child, with what the parent must check when it exits."""

    path: Path
    cohorts: list[Month]
    proc: subprocess.Popen
    log: Path


def _shard_command(shard_path: Path) -> list[str]:
    """The child command line: this interpreter, through the extension entry point."""
    return [
        sys.executable,
        *subprocess._args_from_interpreter_flags(),
        str(ROOT / "scripts" / "04_extend.py"),
        "runner",
        "--shard",
        str(shard_path),
    ]


def _launch(path: Path, cohorts: list[Month], running: list[_Shard]) -> None:
    """Start one shard child and register it before anything else can interrupt."""
    log = Path(path).with_suffix(".log")
    env = dict(os.environ)
    for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
                "NUMEXPR_NUM_THREADS", "NUMBA_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
        env.setdefault(var, "1")
    with open(log, "wb") as handle:
        proc = subprocess.Popen(
            _shard_command(path), stdout=handle, stderr=subprocess.STDOUT, env=env,
            cwd=str(ROOT))
    running.append(_Shard(path=Path(path), cohorts=list(cohorts), proc=proc, log=log))


def _stop(shards: list[_Shard]) -> None:
    """Terminate the children, then kill any survivor (best effort, never raises)."""
    for shard in shards:
        if shard.proc.poll() is None:
            try:
                shard.proc.terminate()
            except OSError:
                continue
    for shard in shards:
        try:
            shard.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            shard.proc.kill()
            shard.proc.wait()


def _status_file(shard: _Shard, cohort: Month) -> Path:
    return shard.path.parent / f"status-{month_label(cohort)}.json"


def _shard_result(shard: _Shard) -> tuple[int, list[str]]:
    """How many cohorts this shard built, and one message per one it did not."""
    code = shard.proc.wait()
    built = 0
    problems: list[str] = []
    for cohort in shard.cohorts:
        label = month_label(cohort)
        try:
            payload = json.loads(_status_file(shard, cohort).read_text())
        except (OSError, ValueError):
            problems.append(
                f"cohort {label} failed: no status file (its shard exited {code}); "
                f"see {shard.log}")
            continue
        if payload.get("ok"):
            built += 1
        else:
            problems.append(
                f"cohort {label} failed:\n{payload.get('error') or 'no error recorded'}")
    if not problems and code != 0:
        problems.append(
            f"shard {shard.path.name} exited {code} after reporting every cohort as built; "
            f"see {shard.log}")
    return built, problems


def _write_shards(shard_dir: Path, cohorts: list[Month], specs: list[SelectionSpec],
                  cache_root: Path, cache_name: str, end: Month, waits: tuple[int, ...],
                  workers: int, simulate: str | None = None
                  ) -> list[tuple[Path, list[Month]]]:
    """Deal the cohorts into consecutive shards, each with the same selection specs.

    Consecutive months cost about the same, so contiguous chunks balance as well as
    round-robin ones did, and the parent hands a finished slot the next chunk in order.
    """
    shard_size = max(1, min(SHARD_COHORTS, -(-len(cohorts) // (workers * 3))))
    batches = [cohorts[at:at + shard_size] for at in range(0, len(cohorts), shard_size)]
    written: list[tuple[Path, list[Month]]] = []
    for index, batch in enumerate(batches):
        path = Path(shard_dir) / f"shard-{index:02d}.json"
        payload = {
            "cache_root": str(cache_root),
            "cache_name": cache_name,
            "end": [int(end[0]), int(end[1])],
            "waits": [int(w) for w in waits],
            "selections": [spec.to_dict() for spec in specs],
            "simulate": simulate,
            "cohorts": [[int(year), int(month)] for year, month in batch],
        }
        path.write_text(json.dumps(payload) + "\n")
        written.append((path, batch))
    return written


def _run_shards(cache_root: Path, cache_name: str, cohorts: list[Month],
                specs: list[SelectionSpec], end: Month, waits: tuple[int, ...],
                workers: int, simulate: str | None = None) -> None:
    """Build ``cohorts`` in up to ``workers`` child interpreters, small shards each.

    The parent supervises: at most ``workers`` children at a time, each printing to its own
    log, no new child after the first failure, and a cohort counts as built only when its
    shard wrote its status file.  This is the pattern of
    ``scripts/03_replicate.py::run_jobs``; the unit here is a cohort with several
    selections, and the children rebuild the selections (and the simulate hook, from its
    ``"module:attribute"`` spec) from their shard file.
    """
    workers = max(1, min(int(workers), len(cohorts)))
    started = time.perf_counter()
    shard_dir = Path(tempfile.mkdtemp(prefix="ggr-runner-"))
    pending = _write_shards(shard_dir, cohorts, specs, cache_root, cache_name, end, waits,
                            workers, simulate)
    total_shards = len(pending)
    running: list[_Shard] = []
    errors: list[str] = []
    built = 0
    next_mark = 25
    try:
        while pending or running:
            while pending and len(running) < workers and not errors:
                path, batch = pending.pop(0)
                _launch(path, batch, running)
            if not running:
                break
            time.sleep(0.05)
            for shard in list(running):
                if shard.proc.poll() is None:
                    continue
                running.remove(shard)
                built_now, problems = _shard_result(shard)
                built += built_now
                errors.extend(problems)
                if built >= next_mark:
                    print(f"  built {built}/{len(cohorts)} cohorts "
                          f"({time.perf_counter() - started:.0f}s)", flush=True)
                    next_mark = (built // 25 + 1) * 25
    except BaseException:
        _stop(running)
        print(f"shard logs kept in {shard_dir}", file=sys.stderr)
        raise
    if errors:
        print(f"shard logs kept in {shard_dir}", file=sys.stderr)
        raise RuntimeError(f"{len(errors)} cohort(s) failed; first:\n{errors[0]}")
    shutil.rmtree(shard_dir, ignore_errors=True)
    print(f"  built {built}/{len(cohorts)} cohorts in "
          f"{time.perf_counter() - started:.0f}s ({total_shards} shards, "
          f"{workers} at a time)", flush=True)


def _build_in_process(cache_root: Path, cache_name: str, cohorts: list[Month],
                      named: list[tuple[str, Any]], end: Month, waits: tuple[int, ...],
                      simulate=None) -> None:
    """Build the pending cohorts in this process (plain callables, no shard workers)."""
    simulate = _resolve_simulate(simulate)
    for year, month in cohorts:
        outputs = run_cohort(year, month, dict(named), end=end, waits=waits,
                             simulate=simulate)
        for name, output in outputs.items():
            _write_selection(cache_root, cache_name, name, year, month, output)


def run_period(
    start,
    end,
    selections,
    *,
    end_month=None,
    cache_name: str,
    workers: int | None = None,
    simulate=None,
) -> pd.DataFrame:
    """Run every cohort in ``[start, end]`` under each selection, caching and resuming.

    ``end_month`` is the sample end the trading windows are cut at (defaults to ``end``).
    ``selections`` maps a cache name to a :class:`SelectionSpec` (parallel subprocess
    workers) or to a plain callable (this process only; ``workers`` is then ignored).
    Cohorts whose cache already lists the requested waits are skipped.

    ``simulate`` is the trading rule every selection in this call uses: ``None`` for the
    paper's ``simulate_cohort`` (the default), a plain callable (in this process only, so it
    forces the in-process path) or a ``"module:attribute"`` string that the shard children
    import.  The rule is part of the cache stamp: a cache built with a different rule is
    refused.  One call applies one rule to all its selections, so a method with its own
    trading rule needs its own call (under the same cache name and its own selection
    directory).

    Returns the cached monthly rows: ``method, cohort, wait, portfolio, capital, month_end,
    monthly_return``.
    """
    cfg = settings()
    start_month, end_month_arg = as_month(start), as_month(end)
    end_month = end_month_arg if end_month is None else as_month(end_month)
    waits = cfg["waits"]
    named = _named_selections(selections)
    workers = cfg["workers"] if workers is None else int(workers)
    root = cache_dir("runner")
    cohorts = cohort_months(start_month, end_month_arg)
    _stamp_meta(root, cache_name, cfg, end_month, waits, simulate=simulate,
                selections=[name for name, _ in named])
    simulate_spec = _simulate_spec(simulate)
    wanted = {
        name: selection_manifest(selection, cfg=cfg, end_month=end_month, waits=waits,
                                 simulate_spec=simulate_spec)
        for name, selection in named
    }
    stale = _check_selection_manifests(root, cache_name, named, wanted)

    pending = [
        cohort for cohort in cohorts
        if not all(_cohort_cached(root, cache_name, name, cohort[0], cohort[1], waits)
                   for name, _ in named)
    ]
    if pending:
        rebuildable = all(isinstance(selection, SelectionSpec) for _, selection in named)
        parallel = rebuildable and workers > 1 and (simulate is None
                                                    or isinstance(simulate, str))
        if parallel:
            specs = [_as_spec(name, selection) for name, selection in named]
            _run_shards(root, cache_name, pending, specs, end_month, waits, workers,
                        simulate_spec)
        else:
            _build_in_process(root, cache_name, pending, named, end_month, waits,
                              simulate=simulate)
    for name, _ in named:
        if name in stale and cohorts and all(
                _cohort_cached(root, cache_name, name, cohort[0], cohort[1], waits)
                for cohort in cohorts):
            manifest.write(_manifest_path(root, cache_name, name), wanted[name])
    return load_monthly(cache_name, start_month, end_month_arg,
                        [name for name, _ in named], waits=waits, root=root)


# --------------------------------------------------------------------------------------
# Reading the cache and aggregating
# --------------------------------------------------------------------------------------
def load_monthly(cache_name: str, start, end, selections, *, waits=None,
                 root: Path | None = None) -> pd.DataFrame:
    """Every cached cohort's monthly rows for ``selections``, with ``method`` and ``cohort``."""
    root = Path(cache_dir("runner") if root is None else root)
    names = [
        selection.name if isinstance(selection, SelectionSpec) else str(selection)
        for selection in selections
    ]
    frames: list[pd.DataFrame] = []
    for year, month in cohort_months(start, end):
        label = month_label((year, month))
        for name in names:
            path = _selection_dir(root, cache_name, name, year, month) / "monthly.parquet"
            if not path.exists():
                raise FileNotFoundError(f"runner cache lacks {path}; run run_period first")
            frame = pd.read_parquet(path)
            frame["method"] = name
            frame["cohort"] = label
            frames.append(frame)
    if not frames:
        empty = _empty_monthly()
        empty["method"] = pd.Series(dtype=object)
        empty["cohort"] = pd.Series(dtype=object)
        return empty[["method", "cohort", "wait", "portfolio", "capital", "month_end",
                      "monthly_return"]]
    out = pd.concat(frames, ignore_index=True)
    if waits is not None:
        out = out[out["wait"].isin([int(w) for w in waits])].reset_index(drop=True)
    return out[["method", "cohort", "wait", "portfolio", "capital", "month_end",
                "monthly_return"]]


def load_summaries(cache_name: str, start, end, selections,
                   root: Path | None = None) -> pd.DataFrame:
    """Per-cohort summary rows (pairs, opened share, round trips, trigger) for each selection."""
    root = Path(cache_dir("runner") if root is None else root)
    names = [
        selection.name if isinstance(selection, SelectionSpec) else str(selection)
        for selection in selections
    ]
    rows: list[dict[str, Any]] = []
    for year, month in cohort_months(start, end):
        label = month_label((year, month))
        for name in names:
            path = _selection_dir(root, cache_name, name, year, month) / "summary.json"
            if not path.exists():
                raise FileNotFoundError(f"runner cache lacks {path}; run run_period first")
            summary = json.loads(path.read_text())
            trading = summary.get("trading") or {}
            rows.append({
                "method": name,
                "cohort": label,
                "pairs": summary.get("pairs"),
                "stocks": summary.get("stocks"),
                "opened_w1": summary.get("opened_w1"),
                "share_opened_w1": summary.get("share_opened_w1"),
                "trigger": trading.get("trigger"),
                "n_opened": trading.get("n_opened"),
                "round_trips": trading.get("round_trips"),
                "time_open": trading.get("time_open"),
                "censored": trading.get("censored"),
                "portfolios": summary.get("portfolios"),
            })
    return pd.DataFrame(rows)


def aggregate(
    rows: pd.DataFrame,
    *,
    end_month,
    waits: Iterable[int] | None = None,
    capitals: Iterable[str] | None = None,
    portfolios: Iterable[str] | None = None,
) -> pd.DataFrame:
    """Average the overlapping cohorts like the replication, into the shared schema.

    ``rows`` is ``load_monthly`` output (or the frame ``run_period`` returns).  Each
    ``(method, wait, portfolio, capital)`` series is the Jegadeesh-Titman equal-weighted
    average of the cohorts trading that month (``project.evaluation.overlap_average``),
    cut at ``end_month``.  Returns ``method, wait, portfolio, capital, month_end,
    monthly_return``.
    """
    if rows.empty:
        return pd.DataFrame({
            "method": pd.Series(dtype=object),
            "wait": pd.Series(dtype=np.int64),
            "portfolio": pd.Series(dtype=object),
            "capital": pd.Series(dtype=object),
            "month_end": pd.Series(dtype="datetime64[ns]"),
            "monthly_return": pd.Series(dtype=float),
        })
    data = rows
    if waits is not None:
        data = data[data["wait"].isin([int(w) for w in waits])]
    if capitals is not None:
        data = data[data["capital"].isin(list(capitals))]
    if portfolios is not None:
        data = data[data["portfolio"].isin(list(portfolios))]
    end_ts = pd.Timestamp(month_end(as_month(end_month)))
    frames: list[pd.DataFrame] = []
    for (method, wait, portfolio, capital), group in data.groupby(
            ["method", "wait", "portfolio", "capital"], sort=True):
        months = {
            cohort: pd.Series(part["monthly_return"].to_numpy(),
                              index=pd.DatetimeIndex(part["month_end"]))
            for cohort, part in group.groupby("cohort", sort=True)
        }
        series = overlap_average(months)
        series = series[series.index <= end_ts]
        if series.empty:
            continue
        frames.append(pd.DataFrame({
            "method": method,
            "wait": int(wait),
            "portfolio": portfolio,
            "capital": capital,
            "month_end": series.index,
            "monthly_return": series.to_numpy(),
        }))
    if not frames:
        return pd.DataFrame(columns=["method", "wait", "portfolio", "capital", "month_end",
                                     "monthly_return"])
    return pd.concat(frames, ignore_index=True)


# --------------------------------------------------------------------------------------
# The shard child entry point
# --------------------------------------------------------------------------------------
def _run_shard(path: Path) -> int:
    """Build one shard's cohorts; exit 0 only if every one of them was built."""
    path = Path(path)
    payload = json.loads(path.read_text())
    pin_arrow_threads()
    root = Path(payload["cache_root"])
    specs = [SelectionSpec.from_dict(item) for item in payload["selections"]]
    end = as_month(tuple(payload["end"]))
    waits = tuple(int(w) for w in payload["waits"])
    simulate = _resolve_simulate(payload.get("simulate"))
    named = {spec.name: spec for spec in specs}
    cohorts = [(int(year), int(month)) for year, month in payload["cohorts"]]
    issuers = None
    if cohorts:
        cfg = settings()
        # One read for the whole shard: the map never changes between cohorts.
        if cfg["exclude_same_issuer"]:
            issuers = issuer_map()
    for year, month in cohorts:
        label = month_label((int(year), int(month)))
        try:
            outputs = run_cohort(int(year), int(month), named, end=end, waits=waits,
                                 simulate=simulate, issuers=issuers)
            for name, output in outputs.items():
                _write_selection(root, payload["cache_name"], name, int(year), int(month),
                                 output)
        except Exception:  # noqa: BLE001 - reported to the parent through the file
            _write_json_atomically(path.parent / f"status-{label}.json",
                                   {"ok": False, "cohort": label,
                                    "error": traceback.format_exc()[-4000:]})
            print(f"[{path.stem}] {label} failed", flush=True)
            return 1
        _write_json_atomically(path.parent / f"status-{label}.json",
                               {"ok": True, "cohort": label})
        print(f"[{path.stem}] {label} built", flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    """``python scripts/04_extend.py runner --shard <file>``: one worker's half of a run."""
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(prog="04_extend.py runner", description=__doc__)
    parser.add_argument("--shard", type=Path, default=None,
                        help="internal: build one shard of cohorts")
    args = parser.parse_args(argv)
    if args.shard is None:
        parser.print_help()
        return 0
    return _run_shard(args.shard)


if __name__ == "__main__":  # pragma: no cover - the entry point is scripts/04_extend.py
    sys.exit(main())
