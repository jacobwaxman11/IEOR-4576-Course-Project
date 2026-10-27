"""Monthly risk factors and factor regressions for GGR (2006) Tables 4 and 8 and Figure 4.

The paper regresses the one-day-wait excess returns on "the three factors of Fama
and French (1996), augmented by two additional factors": Carhart's momentum and a
one-month reversal factor. The factors come from Kenneth French's data library,
committed under ``data/raw/french`` (Git LFS; ``git lfs pull`` fetches them).

Reversal: the paper defines its factor as prior-month winners minus losers but
expects, and prints, positive exposures for pairs portfolios, which buy losers. The
printed signs are those of losers minus winners, French's ``ST_Rev``, which is
used as is. The paper's own pre-1989 reversal factor has a standard deviation of
0.072 (Table 8), about twice French's, so its reversal loadings are not expected
to match in size (REVIEW_NOTES section 32).
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from project.paths import ROOT

FRENCH_DIR = ROOT / "data" / "raw" / "french"
FACTOR_FILES = {
    "F-F_Research_Data_Factors_CSV.zip": {"Mkt-RF": "market", "SMB": "smb", "HML": "hml",
                                          "RF": "rf"},
    "F-F_Momentum_Factor_CSV.zip": {"Mom": "momentum"},
    "F-F_ST_Reversal_Factor_CSV.zip": {"ST_Rev": "reversal"},
}
FACTORS = ["market", "smb", "hml", "momentum", "reversal"]


def _monthly_block(text: str) -> pd.DataFrame:
    """The first block of YYYYMM rows in a French CSV (the monthly one), in decimals."""
    cols, rows = None, []
    for line in text.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) > 1 and parts[0] == "" and cols is None:
            cols = parts[1:]
        elif cols is not None and len(parts) > 1 and len(parts[0]) == 6 and parts[0].isdigit():
            rows.append([parts[0], *[float(x) for x in parts[1:]]])
        elif cols is not None and rows:
            break
    if not rows:
        raise ValueError("no monthly rows found")
    frame = pd.DataFrame(rows, columns=["ym", *cols])
    frame.index = pd.to_datetime(frame.pop("ym"), format="%Y%m") + pd.offsets.MonthEnd(0)
    return frame / 100.0


def load_factors(french_dir: Path = FRENCH_DIR) -> pd.DataFrame:
    """Monthly market, SMB, HML, momentum, reversal and the T-bill rate, indexed by month end.

    Raises ``FileNotFoundError`` when a file is missing or is still a Git LFS pointer.
    """
    frames = []
    for name, rename in FACTOR_FILES.items():
        path = Path(french_dir) / name
        if not path.exists():
            raise FileNotFoundError(f"{path} not found")
        data = path.read_bytes()
        if data.startswith(b"version https://git-lfs"):
            raise FileNotFoundError(f"{path} is a Git LFS pointer; run `git lfs pull`")
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            text = z.read(z.namelist()[0]).decode("latin1")
        block = _monthly_block(text)
        block.columns = [c.strip() for c in block.columns]
        frames.append(block[list(rename)].rename(columns=rename))
    return pd.concat(frames, axis=1, join="inner")


def factor_regression(y: pd.Series, factors: pd.DataFrame) -> pd.Series:
    """OLS of ``y`` on ``factors`` with an intercept: intercept, one loading per column, R2.

    Months missing from either side are dropped. Coefficients only; the paper's
    Newey-West t-statistics are not reproduced.
    """
    data = pd.concat([pd.Series(y, name="y"), factors], axis=1, join="inner").dropna()
    if len(data) <= factors.shape[1] + 1:
        return pd.Series(np.nan, index=["intercept", *factors.columns, "r2"])
    X = np.column_stack([np.ones(len(data)), data[factors.columns].to_numpy()])
    yv = data["y"].to_numpy()
    beta, *_ = np.linalg.lstsq(X, yv, rcond=None)
    resid = yv - X @ beta
    r2 = 1.0 - resid @ resid / ((yv - yv.mean()) @ (yv - yv.mean()))
    return pd.Series([*beta, r2], index=["intercept", *factors.columns, "r2"])


def factor_residuals(y: pd.Series, factors: pd.DataFrame) -> pd.Series:
    """Residuals of the same regression (intercept excluded), indexed like ``y``."""
    coef = factor_regression(y, factors)
    data = pd.concat([pd.Series(y, name="y"), factors], axis=1, join="inner").dropna()
    fitted = data[factors.columns].to_numpy() @ coef[factors.columns].to_numpy()
    return pd.Series(data["y"].to_numpy() - coef["intercept"] - fitted, index=data.index)
