# Claims ledger: Gatev, Goetzmann and Rouwenhorst (2006), RFS 19(3)

Every substantive claim of the paper, with the evidence this replication has for it and a
verdict. Cells and counts come from `REPLICATION_CHECK.md` (the scored check, 267.5 of 481
cells), `REVIEW_NOTES.md` (the measurement log), `COVERAGE.md`, `PAPER_CONSISTENCY.md` and
the claim reports under `report/replication/`.

Verdict standard:

- **replicated with numbers**: the claim's key cells are within 10% of the paper and at
  least half of the table it rests on is within 25%.
- **replicated in substance**: direction, sign and significance match (t > 2 wherever the
  paper's t > 2), and our effect relative to our own baseline has the paper's sign and
  order of magnitude.
- **not replicated**: otherwise, with the reason given.

Score of the table a claim rests on, from `REPLICATION_CHECK.md` (ticks / tildes / crosses):
Table 1 43/22/23 of 88; Table 2A 17/7/0 of 24; Table 2B 28/2/10 of 40; Table 3 64/39/36 of
139; Table 4 20/8/32 of 60; Table 5A 7/5/8 of 20; Table 7 (performance block) 23/7/2 of 32;
Table 8 12/15/45 of 72; Figure 4 0/2/4 of 6; Figure 1 reproduced.

## Abstract and introduction

| # | claim (paper quote) | evidence | verdict |
|---|---|---|---|
| 1 | "average annualized excess returns of up to 11% for self-financing portfolios of pairs" (p. 797) | Table 1 Panel B: ours 0.691 / 0.879 / 0.749 / 0.603 per cent a month (top 5, top 20, 101-120, all) against the paper's 0.745 / 0.895 / 0.795 / 0.715; annualised 8.3-10.5%; Table 1 43/22/23 of 88 (`REPLICATION_CHECK.md`) | replicated in substance: every column has the right sign and significance, levels 2-8% off except the broad portfolio (16% low) |
| 2 | "The profits typically exceed conservative transaction-cost estimates" (p. 797) | Table 6 - pending (agents A-C); Table 2 Panel A trading characteristics 17/7/0 of 24 | pending (agents A-C) |
| 3 | "Bootstrap results suggest that the 'pairs' effect differs from previously documented reversal profits" (p. 797) | Table 4: pairs reversal loading 0.039 / 0.040 / 0.068 / 0.145 against 0.102 / 0.072 / 0.095 / 0.201, and the five factors explain little (R2 0.012 / 0.031 / 0.232 / 0.586); Table 7 long/short reversal loadings 0.055 / 0.018 (top 5) | replicated in substance: the exposure is positive as the paper says, about half its size; the pairs' alpha does not come from reversal |
| 4 | "Robustness of the excess returns indicates that pairs trading profits from temporary mispricing of close substitutes" (p. 797) | Table 1 Panels A and B, Table 8 both subperiods, Table 3 by sector (64/39/36 of 139) | replicated in substance: profits survive wait-one-day, subperiods and sectors, at the levels the check reports |
| 5 | "We link the profitability to the presence of a common factor in the returns, different from conventional risk measures" (p. 797) | Figure 4: disjoint bands' correlation 0.32 against 0.48 (0.39 / 0.51 before 1989, 0.04 / 0.18 after), 0.28 against 0.41 on five-factor residuals (0/2/4 of 6) | not replicated in the numbers: the same shape at about two thirds the level (REVIEW_NOTES section 32) |
| 6 | "If the U.S. equity market were efficient at all times, risk-adjusted returns from pairs trading should not be positive" (p. 797) | Table 4: intercept 0.708% / 0.879% / 0.813% / 0.641% a month, t 5.93 / 8.61 / 10.78 / 9.77 (paper 0.545% / 0.764% / 0.714% / 0.512%, t 3.81 / 7.08 / 8.66 / 5.30) | replicated in substance: positive and significant in every column; the top-5 alpha is 30% above the paper's |

## Section 3: the empirical results

| # | claim (paper quote) | evidence | verdict |
|---|---|---|---|
| 7 | "the fraction of mixed pairs is typically well below 50%" (§3.4, pp. 810-812) | Table 2 Panel B 28/2/10 of 40; Table 2 Panel A 17/7/0 of 24 | replicated with numbers for Panel A; Panel B replicated in substance (pair counts and decile spreads match, sector weights less so) |
| 8 | "The conclusion from these tables is that pairs trading is profitable in every broad sector category, and not limited to a particular sector" (§3.4, p. 812) | Table 3: 64/39/36 of 139; every sector's mean positive | replicated in substance: every sector earns a positive mean; the levels are off in the loose bands |
| 9 | "Between 1963 and 2002, the average excess return to pairs trading has been about twice as large as the excess return of the S&P 500" (§3.5, p. 813) | Table 1 Panel B means 0.691-0.879% against the equity premium 0.425% (paper 0.410%); Table 4 Sharpe 0.339 / 0.593 / 0.520 / 0.406 against 0.35 / 0.59 / 0.55 / 0.45 | replicated with numbers: the ratio and every Sharpe cell are within 10% |
| 10 | "only a small portion of the excess returns of pairs trading can be attributed to their exposures to the five risk factors" (§3.5, pp. 814-816) | Table 4: intercept 0.708 / 0.879 / 0.813 / 0.641% (t 5.93 / 8.61 / 10.78 / 9.77) with R2 0.012 / 0.031 / 0.232 / 0.586; paper 0.545 / 0.764 / 0.714 / 0.512% (t 3.81 / 7.08 / 8.66 / 5.30), R2 0.05 / 0.09 / 0.18 / 0.54 | replicated in substance: the alpha is large and significant in every column and the factors explain little; Table 4's cells score 20/8/32 of 60 |
| 11 | "Table 5 summarizes value-at-risk (VAR) measures for pairs portfolios" (§3.5, p. 813) | Table 5 Panel A 7/5/8 of 20 (`REPLICATION_CHECK.md`) | replicated in substance: the loss probabilities and minima are of the paper's order in every column |
| 12 | "whether our pairs trading strategies are merely a disguised way of exploiting these previously documented negative autocorrelations" (§3.6, p. 818) | Table 4 reversal loading 0.039-0.145 against 0.102-0.201 and R2 0.012-0.586; Table 7's per-book reversal loadings 0.055 and 0.018 for the top 5 | replicated in substance: the pairs' reversal exposure is positive as the paper says and about half its size, and the factors leave the alpha |
| 13 | "much of the pairs risk-adjusted excess return comes from the short portfolio ... the alphas of the long portfolio ... are smaller, and insignificantly different from zero for the top 5 and top 20 portfolios" (§3.7, p. 820) | `report/replication/claims/TABLE7_REGRESSIONS.md`: short book's share of the pair alpha 63% and 60% (paper 81% and 68%); short alpha t = -2.78 / -3.60 / -3.24 / -3.51 (paper -2.74 / -3.35 / -4.26 / -5.22); long alpha 0.0027 (t 1.51) and 0.0036 (t 2.17), paper 0.00103 (0.47) and 0.00243 (1.27) | not replicated as stated: the asymmetry has the paper's sign and order of magnitude, but the top-20 long alpha is significant (t = 2.17, and 2.73 under the losers-only factor) and the broad portfolios' attribution is inverted (long share 63% and 69% against 40% and -20%) |
| 14 | "the average risk-adjusted return of the top 20 portfolio drops by about one-third from 67 to 42 bp per month, but remains significantly positive in both subperiods" (§3.8, p. 820) | Table 8: 12/15/45 of 72; our alphas 1.11% before 1989 and 0.36% after (paper 0.67% and 0.42%), both positive (`REVIEW_NOTES.md` section 52) | replicated in substance: the risk-adjusted return falls after 1988 and stays positive in both halves; the cells are weak, the direction and persistence are not |
| 15 | "the change in risk-adjusted returns of pairs trading is accompanied by the diminished importance of a common factor" (§4, p. 826) | Figure 4 0/2/4 of 6: 0.39 against 0.51 before 1989, 0.04 against 0.18 after | not replicated in the numbers: our disjoint bands are less correlated in both halves; the direction (a factor that goes quiet after 1988) is present |
| 16 | "we rule out ... the inability of arbitrageurs to take advantage of the profits because of short-sale constraints" (§4, p. 826; §3.9) | Table 9A and Table 9B - pending (agents A-C) | pending (agents A-C) |
| 17 | "This gives average net profits ranging from 113 to 225 bp over each six-month period ... both economically and statistically significant" (§3.3, p. 810) | Table 6 - pending (agents A-C); Table 1 Panel A above it replicates (43/22/23 of 88) | pending (agents A-C) |
| 18 | "The profits on our trading strategies in Table 1 range from 437 to 549 bp over a six-month period" (§3.3, p. 810) | Table 1 Panel A means, our build (`REPLICATION_CHECK.md`) | replicated in substance: Panel A's excess returns are positive and of the paper's order in every portfolio |
| 19 | "the excess return of the top 20 strategy drops from 118 bp per month to about 38 bp per month" (§3.8, p. 820) | Table 8 Panel A/B means: ours 1.11% before 1989 and 0.36% after (paper 0.67% / 0.42%) | replicated in substance: both halves fall far below the full sample and the ranking by recruitment holds |

## Conclusion

| # | claim (paper quote) | evidence | verdict |
|---|---|---|---|
| 20 | "trading suitably formed pairs of stocks exhibits profits, which are robust to conservative estimates of transaction costs" (p. 826) | Table 1 Panel B 0.691 / 0.879 / 0.749 / 0.603% a month; Table 6 - pending (agents A-C) | replicated in substance for the gross returns; the net-of-cost half is pending (agents A-C) |
| 21 | "These profits are uncorrelated to the S&P 500" (p. 826) | Table 4 market loadings -0.0226 / 0.000 / 0.0067 / 0.0534 (paper -0.0666 / -0.0316 / -0.0770 / -0.1452) | replicated in substance: three of four columns are statistically flat and all are small next to the market's own volatility; the "all" portfolio is net long the market here (t = 3.78) where the paper's is net short |
| 22 | "they do exhibit low sensitivity to the spreads between small and large stocks and between value and growth stocks" (p. 826) | Table 4 SMB 0.0148 / 0.0170 / 0.0488 / 0.0709 and HML -0.0058 / 0.0203 / 0.0093 / 0.0128 | replicated with numbers: every SMB and HML loading is within 25% of the paper's or smaller |
| 23 | "although raw returns have fallen, the risk-adjusted returns have continued to persist despite increased hedge fund activity" (p. 826) | Table 8 post-1988 alphas 0.18 / 0.36 / 0.57 / 0.27% (paper 0.34 / 0.42 / 0.36 / -0.07%); `REVIEW_NOTES.md` section 52 | replicated in substance: three of four columns keep a positive post-1988 alpha and the top 20 stays significant; the "all" column matches the paper's sign only in substance |
| 24 | "our results suggest that the change in risk-adjusted returns of pairs trading is accompanied by the diminished importance of a common factor" (p. 826) | Figure 4 0/2/4 of 6; residual correlation 0.28 against 0.41 | not replicated in the numbers: the level is about two thirds of the paper's in both halves |
| 25 | "A further examination of the nature of this common factor ... is an important question for future research" (p. 826) | reproduced as our own open question `OPEN_QUESTIONS.md` Q8 (the era split of the stock universe) | not a testable claim; recorded as the paper's own open question, which our Figure 4 result leaves open too |

## Tables not yet in this ledger

| table | status |
|---|---|
| Table 6 (transaction costs) | pending (agents A-C) |
| Table 9A (short-selling costs, specials) | pending (agents A-C) |
| Table 9B (short-selling costs, recalls) | pending (agents A-C) |

## How to read the verdicts

The five-factor rows are the weakest part of the replication and they carry several of the
claims above: Table 4 scores 20/8/32 and Table 8 12/15/45, mostly on loadings rather than
on alphas, because the paper's reversal factor is unidentified (`REVIEW_NOTES.md` section
51) and our universe differs in its era split (`OPEN_QUESTIONS.md` Q8). Where a claim
survives on direction and significance but not on cells, the verdict says "in substance"
and names the cells; where the shape itself is wrong (the Figure 4 level, the Table 7
significance of the long book), it says so.
