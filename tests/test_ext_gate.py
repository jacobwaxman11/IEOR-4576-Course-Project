"""The factor gate: regression recovery, industry momentum, missing values and key groups.

No real market data is needed: the synthetic panels below exercise the same code paths the
CLI uses. One test compares the ``replication`` factor set with the shipped Table 4 when the
benchmark's outputs and French's archives are present, and skips otherwise.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from project.extension import gate

ROOT = Path(__file__).resolve().parents[1]


def _index(months: int, start: str = "1963-07") -> pd.DatetimeIndex:
    first = pd.Timestamp(f"{start}-01") + pd.offsets.MonthEnd(0)
    return pd.date_range(first, periods=months, freq="ME")


def _factors(index: pd.DatetimeIndex, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    return pd.DataFrame(
        {
            "mkt_rf": rng.normal(0.006, 0.045, len(index)),
            "smb": rng.normal(0.0, 0.030, len(index)),
            "hml": rng.normal(0.0, 0.035, len(index)),
        },
        index=index,
    )


def _zip(path: Path, member: str, text: str) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(member, text)
    return path


def test_the_regression_recovers_a_known_alpha_and_beta():
    index = _index(240)
    factors = _factors(index)
    rng = np.random.default_rng(11)
    noise = pd.Series(rng.normal(0.0, 0.001, len(index)), index=index)
    y = 0.01 + 0.5 * factors["mkt_rf"] + noise

    table = gate.gate_series(y, factors[["mkt_rf"]], factor_set="ff5", lags=6,
                             config=gate.ext_config("gate"), vintages={})
    full = table.set_index("sample").loc["full"]
    assert full["alpha"] == pytest.approx(0.01, abs=5e-4)
    assert full["mkt_rf"] == pytest.approx(0.5, abs=0.02)
    assert full["alpha_t"] > 10
    assert full["n"] == 240
    assert full["r2"] > 0.99
    assert full["coverage"] == "full"


def test_a_factor_set_that_ends_early_is_flagged_and_stops_at_its_last_month():
    index = _index(120, start="1990-01")
    factors = _factors(index).iloc[:90]  # the archive ends in 1997-06
    y = pd.Series(0.004 + 0.5 * factors["mkt_rf"].reindex(index).fillna(0.0), index=index)

    table = gate.gate_series(y, factors[["mkt_rf"]], factor_set="ff5", lags=6,
                             config=gate.ext_config("gate"), vintages={})
    factor_end = factors.index.max()
    assert table["coverage"].unique().tolist() == ["partial: factors end 1997-06"]
    assert table["end"].max() <= factor_end
    assert table["start"].max() <= factor_end
    full = table.set_index("sample").loc["full"]
    assert full["period"] == "1990-01..1997-06"
    assert full["n"] == 90
    assert not (table["start"] > factor_end).any()


def test_industry_momentum_sorts_on_the_prior_month_and_counts_its_legs():
    index = _index(2, start="2020-01")
    industries = pd.DataFrame(
        {"A": [0.01, 0.10], "B": [0.02, 0.20], "C": [0.03, 0.30],
         "D": [0.04, 0.40], "E": [0.05, 0.50]},
        index=index,
    )
    frame = gate.industry_momentum_frame(industries, sort_lag_months=1, tail_share=0.4)
    first, second = frame.loc[index[0]], frame.loc[index[1]]
    assert np.isnan(first["ind_mom"])  # no prior month to sort on
    # top two (D, E: 0.40, 0.50) long, bottom two (A, B: 0.10, 0.20) short
    assert second["ind_mom"] == pytest.approx(0.30)
    assert (second["n_long"], second["n_short"], second["n_valid"]) == (2, 2, 5)


def test_industry_momentum_skips_industries_with_a_missing_month():
    index = _index(2, start="2020-01")
    industries = pd.DataFrame(
        {"A": [0.01, 0.10], "B": [0.02, 0.20], "C": [0.03, np.nan],
         "D": [0.04, 0.40], "E": [0.05, 0.50]},
        index=index,
    )
    frame = gate.industry_momentum_frame(industries, sort_lag_months=1, tail_share=0.4)
    second = frame.loc[index[1]]
    # C has no current return, so four industries remain: long D, E and short A, B
    assert second["ind_mom"] == pytest.approx(0.30)
    assert (second["n_long"], second["n_short"], second["n_valid"]) == (2, 2, 4)


def test_the_loaders_turn_french_missing_markers_into_nan_and_use_decimals(tmp_path):
    ff5_path = _zip(
        tmp_path / gate.FF5_FILE, "F-F_Research_Data_5_Factors_2x3.csv",
        "This file was created using the 202609 CRSP database.\n\n"
        ",Mkt-RF,SMB,HML,RMW,CMA,RF\n"
        "196307,1.00,-2.00,3.00,-99.99,-999.00,0.50\n"
        "196308,2.00,1.00,0.00,1.00,2.00,0.25\n",
    )
    ff5 = gate.load_ff5(tmp_path)
    assert ff5.loc["1963-07-31", "mkt_rf"] == pytest.approx(0.01)
    assert ff5.loc["1963-07-31", "rf"] == pytest.approx(0.005)
    assert np.isnan(ff5.loc["1963-07-31", "rmw"])
    assert np.isnan(ff5.loc["1963-07-31", "cma"])
    assert gate.archive_vintage(ff5_path) == "202609"

    _zip(
        tmp_path / gate.INDUSTRY_FILE, "49_Industry_Portfolios.csv",
        "Missing data are indicated by -99.99 or -999.\n\n"
        "  Average Value Weighted Returns -- Monthly\n"
        ",Agric,Food\n"
        "196307,1.00,-99.99\n"
        "196308,2.00,3.00\n"
        "\n"
        "  Average Equal Weighted Returns -- Monthly\n"
        ",Agric,Food\n"
        "196307,9.00,9.00\n",
    )
    industries = gate.load_industries(tmp_path)
    assert industries.loc["1963-07-31", "Agric"] == pytest.approx(0.01)
    assert np.isnan(industries.loc["1963-07-31", "Food"])
    assert industries.shape[0] == 2


def test_gate_frame_gates_each_key_group_separately(monkeypatch):
    index = _index(120, start="1990-01")
    factors = _factors(index)
    monkeypatch.setattr(gate, "factor_frame",
                        lambda name, french_dir=None: factors[["mkt_rf"]])
    monkeypatch.setattr(gate, "factor_vintages",
                        lambda name, french_dir=None: {"ff5_vintage": None,
                                                       "factor_vintage": None,
                                                       "industry_vintage": None})
    base = 0.004 + 0.5 * factors["mkt_rf"]
    frames = []
    for method, shift in (("distance", 0.0), ("industry", 0.01)):
        for scenario, extra in (("base", 0.0), ("stress", 0.002)):
            for portfolio in ("top5", "top20"):
                frames.append(pd.DataFrame({
                    "wait": 1,
                    "portfolio": portfolio,
                    "capital": "employed",
                    "month_end": index,
                    "monthly_return": (base + shift + extra).to_numpy(),
                    "method": method,
                    "scenario": scenario,
                }))
    frame = pd.concat(frames, ignore_index=True)

    table, rolling = gate.gate_frame(frame, portfolios=("top5", "top20"))
    full = table[table["sample"] == "full"]
    # 2 methods x 2 scenarios x 2 portfolios x the 4 configured factor sets
    assert len(full) == 32
    assert set(full["method"]) == {"distance", "industry"}
    assert set(full["scenario"]) == {"base", "stress"}
    assert not rolling.empty

    def alpha(method, scenario):
        pick = full[(full["method"] == method) & (full["scenario"] == scenario)
                    & (full["portfolio"] == "top5")]
        return float(pick["alpha"].iloc[0])

    assert alpha("industry", "base") - alpha("distance", "base") == pytest.approx(0.01)
    assert alpha("distance", "stress") - alpha("distance", "base") == pytest.approx(0.002)


def test_main_writes_the_csv_markdown_and_figure(monkeypatch, tmp_path):
    index = _index(120, start="1990-01")
    factors = _factors(index)
    monkeypatch.setattr(gate, "factor_frame",
                        lambda name, french_dir=None: factors[["mkt_rf"]])
    monkeypatch.setattr(gate, "factor_vintages",
                        lambda name, french_dir=None: {"ff5_vintage": None,
                                                       "factor_vintage": None,
                                                       "industry_vintage": None})

    def fake_results(name: str, kind: str) -> Path:
        path = tmp_path / name / kind
        path.mkdir(parents=True, exist_ok=True)
        return path

    monkeypatch.setattr(gate, "results_dir", fake_results)
    series_path = tmp_path / "series.parquet"
    pd.DataFrame({
        "wait": 1,
        "portfolio": "top20",
        "capital": "employed",
        "month_end": index,
        "monthly_return": (0.004 + 0.5 * factors["mkt_rf"]).to_numpy(),
    }).to_parquet(series_path, index=False)

    assert gate.main(["--series", str(series_path), "--label", "demo",
                      "--portfolios", "top20"]) == 0
    assert (tmp_path / "gate" / "tables" / "demo_gate.csv").exists()
    assert (tmp_path / "gate" / "tables" / "demo_gate.md").exists()
    assert (tmp_path / "gate" / "figures" / "demo_rolling_alpha.png").exists()


def test_replication_current_reads_today_archives_and_covers_the_extension():
    try:
        frame = gate.replication_current_factors()
    except (FileNotFoundError, ValueError) as error:
        pytest.skip(f"today's factor archives are unavailable: {error}")
    assert list(frame.columns) == ["mkt_rf", "smb", "hml", "mom", "st_rev"]
    assert frame.index.min() <= pd.Timestamp("1963-07-31")
    assert frame.index.max() >= pd.Timestamp("2026-03-31")


def test_the_replication_set_reproduces_table4_when_the_benchmark_has_run():
    table4_path = ROOT / "results" / "replication" / "tables" / "table4.csv"
    monthly_path = ROOT / "results" / "replication" / "tables" / "monthly_returns.parquet"
    if not (table4_path.exists() and monthly_path.exists()):
        pytest.skip("run `make benchmark` first: the replication outputs are absent")
    try:
        factors = gate.replication_factors()
    except (FileNotFoundError, ValueError) as error:
        pytest.skip(f"French's 2005 archives are unavailable: {error}")
    table4 = pd.read_csv(table4_path, index_col=0)
    monthly = pd.read_parquet(monthly_path)
    for portfolio in gate.PORTFOLIOS:
        series = monthly[(monthly["wait"] == 1) & (monthly["capital"] == "employed")
                         & (monthly["portfolio"] == portfolio)]
        series = series.set_index("month_end")["monthly_return"]
        coef = gate.factor_regression(series, factors)
        tstats = gate.factor_tstats(series, factors,
                                    lags=gate.ext_config()["newey_west_lags"])
        assert coef["intercept"] == pytest.approx(table4.loc["intercept", portfolio],
                                                  abs=1e-10)
        assert tstats["intercept"] == pytest.approx(table4.loc["t_intercept", portfolio],
                                                    abs=1e-10)
