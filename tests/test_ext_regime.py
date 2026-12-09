"""Tests for E5: regime-based choice of selection method (``project.extension.regime``)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from project.extension import regime, runner

METHODS = (
    "distance",
    "industry",
    "zero_crossings",
    "cointegration",
    "copula",
    "correlation",
    "cointegration_two_way",
    "johansen",
)


def _synthetic_factors(start: str = "1990-01", n_months: int = 120, seed: int = 12) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    periods = pd.period_range(start, periods=n_months, freq="M")
    dates = periods.to_timestamp(how="end").normalize()
    # Alternate calm and volatile blocks with positive and negative trends so all 4 regimes occur.
    mkt = np.empty(n_months, dtype=float)
    for i in range(n_months):
        block = (i // 12) % 4
        if block == 0:
            mkt[i] = 0.012 + rng.normal(0.0, 0.015)
        elif block == 1:
            mkt[i] = -0.012 + rng.normal(0.0, 0.015)
        elif block == 2:
            mkt[i] = 0.015 + rng.normal(0.0, 0.065)
        else:
            mkt[i] = -0.015 + rng.normal(0.0, 0.065)
    return pd.DataFrame({
        "market": mkt,
        "rf": np.full(n_months, 0.002),
    }, index=dates)


def _synthetic_e2_rows(
    cohorts: list[tuple[int, int]],
    methods: tuple[str, ...] = METHODS,
    seed: int = 21,
) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    records = []
    for cohort in cohorts:
        label = runner.month_label(cohort)
        trade_months = [runner.shift_month(cohort, k) for k in range(6)]
        month_ends = [
            pd.Period(year=y, month=m, freq="M").to_timestamp(how="end")
            for y, m in trade_months
        ]
        for m_idx, method in enumerate(methods):
            # Give zero_crossings and correlation distinct mean profiles across cohorts.
            drift = 0.001 * (m_idx + 1) if (cohort[0] + cohort[1]) % 2 == 0 else -0.0005 * m_idx
            for wait in (0, 1):
                for portfolio in ("top5", "top20", "101-120", "all"):
                    for capital in ("committed", "employed"):
                        vals = drift + rng.normal(0.0, 0.004, len(month_ends))
                        for ts, val in zip(month_ends, vals, strict=True):
                            records.append({
                                "method": method,
                                "cohort": label,
                                "wait": wait,
                                "portfolio": portfolio,
                                "capital": capital,
                                "month_end": ts,
                                "monthly_return": float(val),
                            })
    return pd.DataFrame(records)


def test_leakage_perturbing_inputs_after_formation_end_changes_no_choice():
    """Perturbing cohort returns or factors after cohort c's formation end leaves c unchanged."""
    factors = _synthetic_factors("1990-01", n_months=110)
    cohorts = runner.cohort_months("1991-01", "1998-06")
    e2_rows = _synthetic_e2_rows(cohorts)

    # Lower min_past_cohorts to 4 so active regime switching is thoroughly exercised.
    base_choices = regime.select_methods(
        e2_rows, cohorts, factors=factors, methods=METHODS, min_past_cohorts=4
    )
    assert (base_choices["chosen_method"] != "distance").any(), "fixture must exercise switching"

    # Pick several interior checkpoints and corrupt EVERY factor and cohort return dated after
    # each checkpoint cohort's formation end (including overlapping cohorts c-5..c-1!).
    for check_pos in (20, 45, 70):
        target_cohort = cohorts[check_pos]
        target_label = runner.month_label(target_cohort)
        cutoff_ts = regime._formation_end_timestamp(target_cohort)

        pert_factors = factors.copy()
        pert_factors.loc[pert_factors.index > cutoff_ts, "market"] = -0.85

        pert_rows = e2_rows.copy()
        after_mask = pd.to_datetime(pert_rows["month_end"]) > cutoff_ts
        # Flip returns massively so a leaky scorer would pick a completely different method.
        pert_rows.loc[after_mask & (pert_rows["method"] == "johansen"), "monthly_return"] = 5.0
        pert_rows.loc[after_mask & (pert_rows["method"] != "johansen"), "monthly_return"] = -5.0

        pert_choices = regime.select_methods(
            pert_rows, cohorts, factors=pert_factors, methods=METHODS, min_past_cohorts=4
        )

        # Every cohort up to and including target_cohort must have identical regime and choice.
        orig_prefix = base_choices.iloc[: check_pos + 1].reset_index(drop=True)
        pert_prefix = pert_choices.iloc[: check_pos + 1].reset_index(drop=True)
        assert orig_prefix.iloc[-1]["cohort"] == target_label
        pd.testing.assert_frame_equal(orig_prefix, pert_prefix)


def test_short_history_falls_back_to_distance():
    """Until at least 24 completed same-regime past cohorts exist, E5 picks distance."""
    factors = _synthetic_factors("1990-01", n_months=60)
    # 30 cohorts total -> across 4 regimes (and 6-month completion lag), every regime has < 24.
    cohorts = runner.cohort_months("1991-01", "1993-06")
    e2_rows = _synthetic_e2_rows(cohorts)
    # Make zero_crossings vastly outperform distance everywhere; short history must still pick distance.
    e2_rows.loc[e2_rows["method"] == "zero_crossings", "monthly_return"] = 0.10
    e2_rows.loc[e2_rows["method"] == "distance", "monthly_return"] = -0.02

    choices = regime.select_methods(
        e2_rows, cohorts, factors=factors, methods=METHODS, min_past_cohorts=24
    )
    assert (choices["eligible_past_cohorts"] < 24).all()
    assert (choices["chosen_method"] == "distance").all()
    assert choices["fallback"].all()


def test_fixed_method_aggregation_equals_runner_aggregate():
    """When every cohort chooses a single method, E5 equals runner.aggregate bit-for-bit."""
    cohorts = runner.cohort_months("1995-01", "1997-12")
    e2_rows = _synthetic_e2_rows(cohorts)
    end_month = "1997-12"

    for fixed in ("distance", "zero_crossings", "correlation"):
        choices = pd.DataFrame({
            "cohort": [runner.month_label(c) for c in cohorts],
            "chosen_method": [fixed] * len(cohorts),
        })
        _selected, e5_agg = regime.apply_cohort_choices(
            e2_rows, choices, end_month=end_month, method_name="regime_choice"
        )
        direct = runner.aggregate(
            e2_rows[e2_rows["method"] == fixed].copy(), end_month=end_month
        )
        direct["method"] = "regime_choice"
        pd.testing.assert_frame_equal(
            e5_agg.reset_index(drop=True), direct.reset_index(drop=True)
        )


def test_materialize_cohort_links_points_to_chosen_method_files(tmp_path: Path):
    """Materialized E5 cohort directories symlink each cohort's chosen E2 cache files."""
    e2_root = tmp_path / "runner" / "e2"
    for method in ("distance", "zero_crossings"):
        for label in ("2020-01", "2020-02"):
            cdir = e2_root / method / label
            cdir.mkdir(parents=True)
            for fname in regime.COHORT_FILES:
                (cdir / fname).write_text(f"{method}:{label}:{fname}")

    choices = pd.DataFrame({
        "cohort": ["2020-01", "2020-02"],
        "chosen_method": ["distance", "zero_crossings"],
    })
    out_root = tmp_path / "e5" / "cohorts" / "regime_choice"
    regime.materialize_cohort_links(choices, e2_root, out_root)

    assert (out_root / "2020-01" / "pairs.parquet").read_text() == "distance:2020-01:pairs.parquet"
    assert (
        out_root / "2020-02" / "w1_trades.parquet"
    ).read_text() == "zero_crossings:2020-02:w1_trades.parquet"


def test_write_configs_tried_flags_added_after_test(tmp_path: Path):
    """E5 logs its fixed causal settings and flags added_after_test=True."""
    out = tmp_path / "configs_tried.csv"
    frame = regime.write_configs_tried(
        out, {"min_past_cohorts": 24, "trading_months": 6, "fallback_method": "distance"},
        ["distance", "zero_crossings", "johansen"],
    )
    assert out.exists()
    assert frame["added_after_test"].all()
    assert (frame["chosen_on"] != "test").all()


def test_attach_net_s3_diffs_populates_paired_s3_difference():
    """Paired net S3 differences (regime_choice minus fixed) attach cleanly per split/capital."""
    months = pd.date_range("2020-01-31", periods=12, freq="ME")
    comp = pd.DataFrame([{
        "method": "regime_choice", "comparator": "zero_crossings",
        "is_best_fixed_committed": True, "split": "test", "portfolio": "top20", "wait": 1,
    }])

    def _cost(vals):
        rows = []
        for cap in ("committed", "employed"):
            for ts, v in zip(months, vals):
                rows.append({
                    "wait": 1, "portfolio": "top20", "capital": cap,
                    "month_end": ts, "monthly_return": v, "scenario": "S3",
                })
        return pd.DataFrame(rows)

    base = 0.001 * np.cos(np.arange(12))
    enriched = regime.attach_net_s3_diffs(
        comp,
        _cost(base + 0.0005),
        {"zero_crossings": _cost(base)},
        {"test": ["2020-01", "2020-12"]},
        nw_lags=2,
    )
    assert enriched.loc[0, "net_s3_mean_diff_employed"] == pytest.approx(0.0005)
    assert np.isfinite(enriched.loc[0, "net_s3_nw_t_diff_employed"])


def test_is_complete_checks_tables_symlinks_and_manifest(tmp_path: Path, monkeypatch):
    """``regime.is_complete`` returns True only when tables, links and manifest match."""
    from project.extension import manifest as ext_manifest

    monkeypatch.setattr(regime, "cache_dir", lambda name: tmp_path / "cache" / name)
    monkeypatch.setattr(regime, "results_dir", lambda exp, kind: tmp_path / "results" / exp / kind)

    e2_table = tmp_path / "results" / "e2" / "tables" / "monthly_returns.parquet"
    e2_table.parent.mkdir(parents=True)
    e2_table.write_bytes(b"e2-bytes-v1")

    assert not regime.is_complete("2020-01", "2020-02")

    tables = tmp_path / "results" / "e5" / "tables"
    tables.mkdir(parents=True)
    for fname in regime.E5_TABLE_FILES:
        (tables / fname).write_text("ok")
    fig = tmp_path / "results" / "e5" / "figures" / "cumulative_top20.png"
    fig.parent.mkdir(parents=True)
    fig.write_bytes(b"png")

    c_root = tmp_path / "cache" / "e5" / "cohorts" / "regime_choice"
    for label in ("2020-01", "2020-02"):
        cdir = c_root / label
        cdir.mkdir(parents=True)
        (cdir / "summary.json").write_text("{}")

    cfg = regime.ext_config("e5")
    splits = regime.ext_config()["splits"]
    e2_cfg = regime.ext_config("e2")
    methods = [str(m) for m in (cfg.get("methods") or e2_cfg.get("methods") or regime.E2_METHODS)]
    man = regime._e5_manifest("2020-01", "2020-02", "e2", methods, cfg, splits, regime.newey_west_lags())
    ext_manifest.write(tmp_path / "cache" / "e5" / "manifest.json", man)

    assert regime.is_complete("2020-01", "2020-02")

    # Mutating E2's monthly_returns.parquet invalidates E5's completeness check.
    e2_table.write_bytes(b"e2-bytes-v2-changed")
    assert not regime.is_complete("2020-01", "2020-02")
