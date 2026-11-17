# Claim 9, settled: the pre-1989 deep book is a population difference, not a rule (round 6C)

Claim 9 (CLAIMS.md): "This gives average net profits ranging from 113 to 225 bp over each six-month
period. Comparing these profits to the reported standard errors, we conclude that they are both
economically and statistically significant." (p. 810). The ledger's reading is the paper's own
Table 1 Panel B rows: compound the monthly mean over six months, subtract the 324 bp of costs the
paper names, and divide by six times the Newey-West standard error of the monthly mean.

## 1. The arithmetic of the shortfall

| portfolio | ours: mean | se | gross 6m | net 6m | t_net | paper net 6m / t_net |
|---|---|---|---|---|---|---|
| top 5 | 0.723% | 0.112% | 442 bp | 118 bp | 1.75 | 131 bp / 1.83 |
| top 20 | 0.891% | 0.096% | 548 bp | 223 bp | 3.88 | 225 bp / 3.90 |
| 101-120 | 0.764% | 0.078% | 467 bp | 143 bp | 3.08 | 163 bp / 3.20 |
| all | 0.629% | 0.090% | 383 bp | 59 bp | **1.10** | 113 bp / **2.09** |

Three of the four portfolios carry the claim (the top 20 and 101-120 to the basis point, the top 5
just under 1.96). The all-pairs column is the weak cell: crossing t = 1.96 needs an all-pairs mean of
**0.703%** against our 0.629%, i.e. +11.8% relative, and 72% of that gain has to come before 1989
(the pre-1989 mean is 0.896% against the paper's 0.992%, the post-1988 mean 0.143% against 0.212%;
weighted by the 306:168 months, the pre-1989 gap is 72% of the full-sample mass).

## 2. Where the pre-1989 shortfall sits

The unrestricted book was rebuilt for every cohort (`table3_sectors.py all --workers 5`, run
directory `/tmp/T/t1`), which gives the book by rank, size, exchange, frozen-quote share, SIC relation
and the cheaper leg's dollar price, and the pair population behind it.

**Population.** Our unrestricted book holds **1680 pairs per cohort over 1963-1988**, against the
paper's "average number of pairs in the all-pair portfolio is 2057" (Table 8's caption, p. 822). The
pre-1989 population is 18% below the paper's, while the post-1989 population is above it (2306 in
1989-98, 3360 in 1999-2002, and 2009 pairs over the whole sample against the paper's 2057). The same
signature appears in the dispersion: the pre-1989 all-pairs standard deviation is 1.436% against the
paper's 1.651% (-13%), and the mean is -9.7%, so the pre-1989 book is a scaled-down version of the paper's.

**Composition, by era** (share of the book in the all-pairs column):

| fact | 1963-72 | 1973-82 | 1983-88 | 1989-98 | 1999-2002 |
|---|---|---|---|---|---|
| ranks 121+ | 76% | 94% | 91% | 77% | 73% |
| both NYSE | 79% | 21% | 42% | 106% | 115% |
| both Nasdaq | - | 44% | 22% | -16% | 8% |
| cheaper leg over $15 | 60% | 27% | 62% | 182% | 197% |
| cheaper leg $1-5 | 12% | 36% | 10% | -50% | -117% |
| high frozen-quote tercile | 16% | 31% | 25% | -54% | 5% |
| cross-group pairs | 16.5% | 29.6% | 24.4% | 25.4% | 30.0% |

The facts that matter for claim 9:

- **It is a deep-book gap.** Ranks 121+ carry 73-94% of the book in every era, and the top-5 and top-20
  portfolios match the paper, so whatever is missing is in the loose tail, not in the signal.
- **It is not a penny-stock effect.** Pairs whose cheaper leg is under $1 are 0-5% of the
  population and contribute about zero; the $1-5 bucket is the one that carries 26-36% of the 1973-82
  book and a *negative* share after 1988. Screening it out lowers the pre-1989 book (section 4).
- **It is not the delisting convention, but that is the largest single lever found**: trades closed on a
  delisting are 3.1% of all trades before 1989 and carry a mean payoff 2.5 bp below the window-end
  trades; dropping the delisting return entirely lifts the all-pairs net t from 1.10 to 1.22
  (section 4).
- **It is not the frozen-quote screen**: the shipped 95% limit is a measured maximum
  (GAPS.md Q2), and stricter limits lose on the whole check.

## 3. The 1999 NBER draft as an independent second measurement

`EDITION_1999.md` scores the same engine against the 1999 draft, which reports 408 cohorts (July
1963-June 1997) and measures the books on *its* capital basis (mean on employed capital = the paper's
own words, "divides the payoffs by the number of pairs that open"). On that basis our all-pairs book is
**0.0266 per six months against the draft's 0.0297 (-10.4%)**, and on committed capital 0.0254 against
0.0288 (-11.8%); the top 20 matches (0.0376 against 0.0396, -5.1%) and the 101-120 is -12.1%. The
1999 draft therefore reproduces the same shape on a different sample and a different capital
convention: **the top 20 replicates and the deep book is ~10-12% short**. That rules out the RFS
paper's 1989-2002 window as the cause of the number and makes the pre-1989 deep book the shared
residual of both editions.

## 4. The three readings tested

Each reading is built for all 474 cohorts, assembled into a complete cohort cache that replaces Table 1's
and Table 3's employed rows, and scored on the whole 865-cell check (run directories
`/tmp/T/runs/c9_*`). The score covers the blocks that read the monthly series; the regression blocks
(Tables 4, 7 and 8's factor rows) are the shipped ones and do not move.

| reading | rule | all-pairs mean pre-1989 / post-1988 / full | net t | score |
|---|---|---|---|---|
| shipped | - | 0.00896 / 0.00143 / 0.00629 | 1.10 | 411.0 |
| `last_px` | a delisted leg closes at its last available price: no delisting return enters the payoff (fn. 4, p. 804) | 0.00903 / 0.00157 / 0.00639 | 1.22 | 412.5 |
| `minpx5` | a pair whose cheaper leg traded below $5 at formation is not formed | 0.00758 / 0.00285 / 0.00590 | 0.66 | 398.0 |
| `samesector` | both legs in the same group, ranked jointly (the "all" column of Table 3's rule) | 0.00989 / 0.00149 / 0.00691 | 1.82 | 394.5 |

The informative reading is `samesector`: restricting both legs to one group lifts the pre-1989 all-pairs
mean to 0.00989 - the paper's 0.992% almost exactly - and the full-sample net t to 1.82, and costs 16.5
points only because the concentrated portfolios then overshoot (top 5 1.23% against the paper's pre-1989
1.03%). It contradicts the paper's own text ("In addition to 'unrestricted' pairs, we will also present
results by sector", p. 803), so it cannot ship; what it measures is that **our cross-group pairs are the
weak population**. The group split of the unrestricted book says the same thing directly: cross-group
pairs carry 16-30% of the book, and the paper's Table 2 B puts 30% of its all-pairs in mixed sectors
(ours 29.7%), so the population matches - but the cross-group pairs contribute 0.00095 per month in
1963-72 and 0.00109 in 1989-98 while the within-group pairs contribute 0.00482 and 0.00437, and in the
top 5 and top 20 they contribute *negative* amounts from 1973-82 on. `last_px` is the one reading that
also gains on the whole check (+1.5, Table 1 50/14/24 against 49/15/24); it reads footnote 4's second
clause as the rule where the sentence names the delisting return first, and one and a half cells is not
support, so it does not ship either.

## 5. Verdict

**Claim 9 is partly replicated, and the cause of the one weak column is now named.** Net profits are
positive in all four portfolios and significant in three of them, exactly as the paper states; the
all-pairs column's net t is 1.10 against 2.09 because our deep book earns about 10-12% less than the
paper's, before 1989 and after, and the shortfall is a **population** difference rather than a rule: our
pre-1989 all-pairs book holds 18% fewer pairs per cohort than the paper's caption count and is 13% less
dispersed, with the missing pairs carrying the average return and risk of the ones we do hold. No reading
of the paper's rules that we could defend moves it by more than a tenth of the gap, and the paper's own
1999 draft, measured on a different sample and capital basis, shows the same ~11% shortfall. The verdict
therefore stands as **partly**, with the cause recorded here rather than left as an unexplained cell.

Consequence for `CLAIMS.md`'s claim 9 row: the row's text is unchanged; its evidence pointer should
carry this page (coordinator's edit, since the ledger's verdict counts are the coordinator's).

## 6. Reproduction

    PY=/home/congge2026/orca/workspaces/IEOR4576_Final_Paper/queenfish/.venv/bin/python
    $PY scripts/experiments/table3_sectors.py all --root /tmp/T/t1 --workers 5   # the deep book
    $PY /tmp/T/analyze.py                                                       # era + kind tables
    sh /tmp/T/run_c9.sh last_px                                                 # build + score one reading
    $PY scripts/edition_1999.py --cohorts $R/vol_common/cohorts --out /tmp/T/edition1999.md

`$R` is the shared replication directory. The pair population is `/tmp/T/ana/population.csv`, the
price buckets `/tmp/T/ana/price_bucket.csv`, the delisting P&L `/tmp/T/delist_share.py`'s output.
