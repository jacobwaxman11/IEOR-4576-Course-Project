# The paper against itself: printed statistics that cannot both be true

Compiled 2026-10-28. Every number below is either (a) printed in the paper, or (b)
computed by `scripts/paper_consistency.py` from the factor series the paper's own
"Factor sd" column identifies.

```bash
python scripts/paper_consistency.py            # prints the tables, exits non-zero on drift
python scripts/paper_consistency.py --json report/replication/paper_consistency.json
```

No cohort cache is needed. The factor sections need French's public zips and the
Goyal-Welch workbook; the Table 4 Ibbotson control additionally needs the WRDS
parquets under `data/raw/wrds_api`, because its factors are geometric differences of
CRSP/DFA series and the small-stock leg is rebuilt from CRSP monthly data.

The replication check (`REPLICATION_CHECK.md`) asks how close our numbers are to the
paper's. This document asks a prior question: **are the paper's numbers consistent
with each other?** Two statistics computed from one sample must satisfy identities
that hold for any OLS regression:

| identity | statement |
|---|---|
| mean | `mean(y) = intercept + sum_j beta_j * mean(f_j)` |
| variance | `R^2 = beta' Sigma beta / sigma_y^2`, hence `0 <= R^2 <= 1` |

where `y` is the portfolio's monthly excess return, `f` the five factors, `sigma_y`
the portfolio's own standard deviation and `Sigma` the factor covariance matrix. The
identities are exact for OLS on a common sample, so a violation is not a modelling
judgement: at least one printed number is wrong.

Every regression is scored against the `sigma_y` the paper prints **for that same
sample**. Table 8 Panel A prints its own pre-1989 `pre_std`, Panel B its own
`post_std`, and Table 4 uses Table 1 Panel B's full-sample `std`. Section 2 below
first establishes that those values are trustworthy, because section 3 depends on it.

## 1. Inputs, and which factors are identified

Table 8 prints a "Factor sd" column, once per panel. Compared with the series we hold
(Fama-French `Mkt-RF`, `SMB`, `HML`, French's momentum, 1963-07 to 2002-12):

| panel | market | SMB | HML | momentum | reversal |
|---|---|---|---|---|---|
| pre-1989 printed | 0.04580 | 0.02923 | 0.02597 | 0.03506 | 0.07228 |
| pre-1989 measured | 0.04595 | 0.02919 | 0.02601 | 0.03497 | 0.02588 (French `ST_Rev`) |
| post-1988 printed | 0.04390 | 0.03856 | 0.03641 | 0.04926 | 0.04448 |
| post-1988 measured | 0.04449 | 0.03885 | **0.03359** | 0.04941 | 0.04032 (French `ST_Rev`) |

Seven of the eight printed FF/momentum standard deviations reproduce ours to three
decimals. The miss is post-1988 HML, 0.03641 printed against 0.03359 measured: close,
but not a three-decimal match, and it is the only one. That is enough to identify the
four Fama-French/momentum factors as the series we hold, in the vintage we hold, while
leaving the usual small vintage differences in place.

The reversal factor is the one series the paper prints statistics for but that we
cannot name: its printed standard deviation is **2.8x** French's short-term reversal
factor pre-1989 and 1.10x post-1988. That asymmetry is the root of the five-factor
block's score, and it is quantified in finding 2.

## 2. Control: Table 8's subperiods pool into Table 1 Panel B

Before trusting `sigma_y`, check it against the paper's other printing of the same
quantity. The pre-1989 and post-1988 panels cover 306 and 168 of the 474 months, so
their means and standard deviations must compose into Table 1 Panel B's full-sample
values by the law of total expectation and of total variance:

| portfolio | printed full mean | pooled from Table 8 | gap | printed full sd | pooled | gap |
|---|---|---|---|---|---|---|
| top 5 | 0.740 % | 0.744 % | +0.4 bp | 2.100 % | 2.103 % | +0.16 % |
| top 20 | 0.900 % | 0.895 % | −0.5 bp | 1.530 % | 1.528 % | −0.11 % |
| 101-120 | 0.800 % | 0.795 % | −0.5 bp | 1.440 % | 1.439 % | −0.06 % |
| all | 0.710 % | 0.716 % | +0.6 bp | 1.580 % | 1.579 % | −0.06 % |

Six numbers per row, all reproduced. The `sigma_y` column is therefore internally
coherent across Tables 1 and 8, and our own replication reaches the same values within
6 %. Whatever is wrong in finding 1, it is not the standard deviation.

## 3. Finding 1 — Table 8 Panel A is arithmetically impossible (24 cells)

Panel A's four FF/momentum loadings, applied to the printed factor standard deviations
and the factors' own measured correlations, already exceed the variance of the
dependent variable — before the reversal factor is added at all:

| portfolio | printed `sigma_y` | printed R² | R² from the four loadings | reversal term alone | verdict |
|---|---|---|---|---|---|
| top 5 | 2.259 % | 0.19 | **1.53** | 1.95 | impossible |
| top 20 | 1.689 % | 0.23 | **1.46** | 2.03 | impossible |
| 101-120 | 1.527 % | 0.26 | **1.32** | 1.86 | impossible |
| all | 1.651 % | 0.70 | **2.59** | 3.92 | impossible |

Because the paper's five-factor regression nests the four-factor one, the R² from the
four loadings is a **lower bound** for the printed R²: adding the reversal factor can
only raise it. A lower bound of 1.32 to 2.59 contradicts any printed R² of 0.19 to
0.70.

Worked example, "all", pre-1989. Diagonal terms only:

```
(0.43429 x 0.04580)^2 = 3.954e-4
(0.40184 x 0.02923)^2 = 1.380e-4
(0.06983 x 0.02597)^2 = 3.290e-6
(0.15848 x 0.03506)^2 = 3.089e-5
                        ---------
                         5.672e-4      against sigma_y^2 = (0.01651)^2 = 2.726e-4
```

so the diagonal alone is 2.08x the total variance, and the measured cross terms take
it to 2.59x. The market loading by itself accounts for 145 % of the portfolio's
variance. For all four portfolios the measured cross terms push the total *up*, not
down, so no correlation structure rescues the column.

The reversal column has a second, independent problem: the reversal loading multiplied
by its own printed standard deviation (0.07228) accounts for 1.95/2.03/1.86/3.92 times
the total variance on its own. Its printed t-statistics are 4.44 to 7.98, consistent
with a factor an order of magnitude less volatile than 7.2 % a month.

**What is unreachable.** Per portfolio the six numbers — five loadings and R² — cannot
all be reproduced. That is **24 cells**: `pre_market`, `pre_smb`, `pre_hml`,
`pre_momentum`, `pre_reversal`, `pre_r2` across four portfolios. This is a statement
about the *set*, not about each cell individually: the identity proves the column is
over-determined, and section 2 says the standard deviation is the member to trust,
which points at the loadings. If a reviewer prefers to count only cells that are
provably wrong on their own, the floor is the four `pre_r2` cells.

Intercept, mean and `pre_std` are **not** in that list: they satisfy the mean identity
(finding 2) and the pooling control (section 2) exactly.

## 4. Control: Table 8 Panel B is feasible, and Table 4 is feasible

The same test applied where it can pass:

| panel | printed R² | R² from the four loadings | required \|rho\| for reversal | verdict |
|---|---|---|---|---|
| Panel B top 5 | 0.02 | 0.03 | 0.66 | feasible |
| Panel B top 20 | 0.04 | 0.07 | 0.87 | feasible |
| Panel B 101-120 | 0.19 | 0.15 | 0.36 | feasible |
| Panel B all | 0.64 | 0.27 | 0.06 | feasible |
| Table 4 all | 0.54 | 0.38 | 0.01 | feasible |

Panel B and Table 4 pass. That matters twice: it shows the test is not constructed to
fail, and it corrects an earlier version of this document.

**Correction.** A previous draft reported Panel B 101-120 as impossible, needing
|rho| = 2.02. That came from dividing by Table 1 Panel B's *full-sample* standard
deviation (1.440 %) where Panel B prints its own post-1988 `post_std` of **1.121 %**.
With the correct figure the required correlation is **+0.36**, which is feasible. The
"7 impossible Panel B cells" do not exist, and the earlier headline count of 35 cells
was wrong for the same reason. The script now takes every `sigma_y` from the same
panel it scores, and `_verify` fails if Panel B stops being feasible.

## 5. Control: the Table 4 Ibbotson block, where every factor mean is measured

The mean identity has no free parameter in the Ibbotson block, because all four of its
factors are measurable:

| portfolio | printed mean | intercept + betas x means | gap |
|---|---|---|---|
| top 5 | 0.740 % | 0.742 % | +0.2 bp |
| top 20 | 0.900 % | 0.891 % | −0.9 bp |
| 101-120 | 0.800 % | 0.792 % | −0.8 bp |
| all | 0.710 % | 0.711 % | +0.1 bp |

Four printed means reproduced to under a basis point. The identity holds where it is
testable, which is what makes its violation in findings 1 and 2 meaningful.

## 6. Finding 2 — the paper's reversal factor is a 2.2 %/month premium

In the five-factor block the mean identity has exactly one unknown per column: the
reversal premium. Solving it for each portfolio pins the factor, and the four
portfolios of a panel must agree:

| panel | implied reversal premium per portfolio | agreement |
|---|---|---|
| Table 4, full sample | 2.267 / 2.384 / 2.392 / 2.317 %/month | 0.13 pp |
| Table 8 Panel A, pre-1989 | 2.188 / 2.187 / 2.185 / 2.189 %/month | **0.004 pp** |
| Table 8 Panel B, post-1988 | 2.693 / 2.654 / 2.617 / 2.652 %/month | 0.08 pp |

Panel A's four portfolios agree to four thousandths of a percentage point a month on a
quantity none of them was calibrated to. That is not a coincidence: the paper's
reversal block is internally consistent, with a premium of about **2.19 %/month**
pre-1989 and **2.65 %/month** post-1988, and printed standard deviations of 7.23 % and
4.45 %.

French's `ST_Rev` averages 0.64 %/month with a standard deviation of 2.59 %. So the
paper's reversal factor is not French's, and its premium is three times larger and its
volatility nearly three times larger. That is why the five-factor block resists
replication, and it is why `report/replication/REVERSAL_AUDIT.md` reports three
candidate reconstructions as unscored alternatives instead of adopting one.

## 7. Finding 3 — Table 1's "all" row has a 9.6-sigma maximum

| portfolio | mean | sd | max | min |
|---|---|---|---|---|
| top 5 | 1.31 % | 2.28 % | +14.72 % (5.88 sd) | −10.57 % (−5.21 sd) |
| top 20 | 1.44 % | 1.69 % | +13.30 % (7.02 sd) | −6.63 % (−4.78 sd) |
| 101-120 | 1.08 % | 1.54 % | +12.68 % (7.53 sd) | −3.86 % (−3.21 sd) |
| all | 1.10 % | 1.67 % | **+17.18 % (9.63 sd)** | −2.72 % (−2.29 sd) |

The paper's text says that "as the number of pairs in the strategy increases the
minimum realized return increases, while the maximum realized excess return remains
relatively stable". Its own maximum rises from 12.68 % to 17.18 % (+35 %) over the
last step, and lands 9.63 standard deviations out while the same row's minimum is only
2.29 out. The skewness printed beside it is 3.42 and the kurtosis 25.2, so the tail is
fat and a 9.6-sigma month is not impossible — but it is not "relatively stable"
either, and it is the row where our maximum misses by the most.

This finding is offered as an inconsistency of description, not as an unreachable cell.

## 8. Finding 4 — Table 2 Panel B's decile row does not vary with the portfolio

`avg_decile_diff_mixed_pairs` is printed as 0.97, 0.97, 0.97, 0.98 across portfolios
of 5, 20, 101-120 and about 2,057 pairs. A statistic that mixes deciles cannot be that
invariant to which pairs are in the book: on the same definition ours rises
monotonically from 1.12 to 2.15 as the portfolio widens. Either the row is computed on
something other than the portfolio it is printed under, or it is not the statistic the
caption describes.

As with finding 3, this is not counted as an unreachable cell.

## What this means for the score

The check scores 481 cells. Of them, **24 cannot be reproduced by any implementation**
because Table 8 Panel A's five loadings and R² are over-determined by an exact OLS
identity (finding 1), with the four `pre_r2` cells as the individually provable floor.
Findings 3 and 4 are ambiguity, not impossibility, and are not counted.

The current score is **267.5 of 481**; the remaining 457 cells are not excluded by any
identity here, and the 32.5 points between 267.5 and 300 all sit inside them. The
five-factor block remains the largest single gap, and section 6 is the reason: the
paper's reversal factor is a 2.19 %/month, 7.23 %-volatility series we have not
identified, not the 0.64 %, 2.59 % French factor that is available.

## Reproducing

| claim | command | expected |
|---|---|---|
| all findings | `python scripts/paper_consistency.py` | 11 `OK` lines, exit 0 |
| pins | `pytest tests/test_paper_consistency.py -q` | 10 passed |
| score | `make -s benchmark` | `267.5`, `✓214 / ~107 / ✗160`, 481 cells |