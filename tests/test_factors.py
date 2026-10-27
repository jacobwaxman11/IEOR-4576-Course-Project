"""Tests for the factor loader and the regressions behind Tables 4 and 8 and Figure 4."""

from __future__ import annotations

import io
import zipfile

import numpy as np
import pandas as pd
import pytest

from project.factors import (
    FACTOR_FILES,
    _monthly_block,
    factor_regression,
    factor_residuals,
    load_factors,
)

FRENCH_TEXT = """This file was created by CMPT_ME_BEME_RETS using the 202412 CRSP database.

,Mkt-RF,SMB,HML,RF
196307,   -0.39,   -0.48,   -0.81,    0.27
196308,    5.07,   -0.80,    1.70,    0.25

 Annual Factors: January-December
,Mkt-RF,SMB,HML,RF
1964,   12.51,    0.03,    9.12,    3.54
"""


def _zip(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("data.CSV", text)
    return buf.getvalue()


def test_monthly_block_reads_the_first_block_in_decimals():
    frame = _monthly_block(FRENCH_TEXT)
    assert list(frame.columns) == ["Mkt-RF", "SMB", "HML", "RF"]
    assert list(frame.index) == [pd.Timestamp("1963-07-31"), pd.Timestamp("1963-08-31")]
    assert frame.loc["1963-08-31", "Mkt-RF"] == pytest.approx(0.0507)


def test_load_factors_joins_the_three_files(tmp_path):
    texts = {
        "F-F_Research_Data_Factors_CSV.zip": FRENCH_TEXT,
        "F-F_Momentum_Factor_CSV.zip": ",Mom   \n196307,  1.00\n196308,  2.00\n",
        "F-F_ST_Reversal_Factor_CSV.zip": ",ST_Rev\n196307, -0.50\n196308,  0.40\n",
    }
    for name, text in texts.items():
        (tmp_path / name).write_bytes(_zip(text))
    frame = load_factors(tmp_path)
    assert list(frame.columns) == ["market", "smb", "hml", "rf", "momentum", "reversal"]
    assert frame.loc["1963-07-31", "reversal"] == pytest.approx(-0.005)
    assert frame.loc["1963-08-31", "momentum"] == pytest.approx(0.02)


def test_load_factors_refuses_an_lfs_pointer(tmp_path):
    for name in FACTOR_FILES:
        (tmp_path / name).write_text("version https://git-lfs.github.com/spec/v1\noid sha256:0\n")
    with pytest.raises(FileNotFoundError, match="git lfs pull"):
        load_factors(tmp_path)


def test_regression_recovers_known_loadings():
    rng = np.random.default_rng(0)
    idx = pd.date_range("1970-01-31", periods=300, freq="ME")
    factors = pd.DataFrame(rng.normal(0, 0.04, (300, 2)), index=idx, columns=["market", "smb"])
    y = 0.005 + 0.3 * factors["market"] - 0.2 * factors["smb"] + rng.normal(0, 0.001, 300)
    coef = factor_regression(y, factors)
    assert coef["intercept"] == pytest.approx(0.005, abs=2e-4)
    assert coef["market"] == pytest.approx(0.3, abs=0.01)
    assert coef["smb"] == pytest.approx(-0.2, abs=0.01)
    assert 0.98 < coef["r2"] <= 1.0


def test_residuals_are_orthogonal_to_the_factors_and_drop_unmatched_months():
    rng = np.random.default_rng(1)
    idx = pd.date_range("1970-01-31", periods=120, freq="ME")
    factors = pd.DataFrame(rng.normal(0, 0.04, (120, 2)), index=idx, columns=["market", "smb"])
    y = pd.Series(rng.normal(0.01, 0.02, 130),
                  index=pd.date_range("1970-01-31", periods=130, freq="ME"))
    resid = factor_residuals(y, factors)
    assert len(resid) == 120
    assert abs(np.corrcoef(resid, factors["market"])[0, 1]) < 1e-10
    assert resid.mean() == pytest.approx(0.0, abs=1e-12)
