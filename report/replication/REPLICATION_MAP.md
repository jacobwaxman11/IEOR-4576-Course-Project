# The paper as a dependency graph: what each cell depends on, and why the misses cluster

Compiled 2026-11-17 against SCORE_LOG row 26 (406.0 of 865 cells, every distinct printed result), the base after PR #64,
after Tables 9 Panel A, 9 Panel B, 6 and 5 Panel B joined the scored set, after the five-factor
block moved to the losers-only reversal series and after the daily panel joined the cache
(format 7). The other documents answer
"how close is cell X" (`REPLICATION_CHECK.md`), "what was tried" (`REVIEW_NOTES.md`) and "what is
still off" (`OPEN_QUESTIONS.md`). This one answers a prior question: **which cells share a cause**,
so that the replication can be reported in stages rather than cell by cell, and so that the next
experiment is aimed at the stage that generates a block of cells rather than at one of them.

Three things come out of it:

1. Every number the paper prints is produced by one of five stages. The first three stages
   (universe, formation, trading rule) are pinned by numbers that depend on nothing downstream,
   and they pass: the published pair and stock counts, the 1999 draft's trigger and composition
   rows, the trading statistics and Figure 1. The sector map in particular is not the bottleneck.
2. Of the 865 scored cells, 310 depend only on the location, dispersion and composition of the
   series, and they score 250.5 (81%). The other 555 cells fall into eight named causes, seven
   of which no convention choice can move: the paper's own arithmetic (69 cells), the published
   edition disagreeing with its own earlier edition (12), the paper's unrebuildable reversal
   factor (200), the third and fourth moments of a handful of months (160), the late period (14),
   the Ibbotson block (44), persistence (8), and the random-pair bootstrap, whose cells measure
   our own draws rather than the paper's (48, class I).
3. The last untried universe reading, that the published edition's 1997-2002 extension used a
   different stock population, is measured here (section 4) and closed: a Nasdaq-only late
   universe reproduces the published trigger and sector profile at every rank but not the
   returns or the pair count, so no universe fits both.

## 1. Five stages

```mermaid
flowchart LR
  S0["S0 data: CRSP daily, delistings, SIC, caps; French and Ibbotson factors"]
  S1["S1 universe: no-trade screen, share type, exclusions"]
  S2["S2 formation: normalized prices, SSD, nearest neighbour, sigma"]
  S3["S3 trading rule: 2 sigma, crossing, wait, forced exits"]
  S4["S4 accounting: eq. 2-3 books, committed / fully invested, cohort overlap"]
  S5["S5 regressions: five factors, Ibbotson factors"]
  S0 --> S1 --> S2 --> S3 --> S4 --> S5
  P1["stock and pair counts (Table 1 note, Table 3 caption)"] -.-> S1
  P2["Table 2A trigger row, Table 2B, Figure 1 rank; 1999 Table II"] -.-> S2
  P3["Table 2A rows 2-6, Figure 1 trades"] -.-> S3
  P4["Tables 1, 3, 5A, 7 books, 8 moments, 4 Sharpe; Figures 2-4 raw"] -.-> S4
  P5["Table 4 regressions, Table 8 regressions, Figure 4 residuals"] -.-> S5
```

Each stage is pinned by printed numbers that depend on that stage and the ones above it, not on
the ones below. A miss at a pin locates the cause at or above that stage.

| stage | what it fixes | pins (ours / paper) | verdict |
|---|---|---|---|
| S1 universe | which stocks can be paired | stocks 2,293 / 2,317; pairs 2,009 / 2,057; pairs opened 1,881 / 1,944; sectors 137 / 61 / 347 / 1,750 against 156 / 61 / 371 / 1,729; 1999 draft pairs 1,788 / 1,870 | within 1-7% on every count; Utilities 12% low, Financials 6% low (`OPEN_QUESTIONS` Q8) |
| S2 formation | which pairs, in what order, with what sigma | 1999 draft trigger 0.0399 / 0.0399, 0.0453 / 0.0449, 0.0704 / 0.0683, 0.162 / 0.152; Table 2B 101-120 and all-pair sector weights within 0.03 on all 8 cells; size rows 7 of 8 within 10%; Figure 1 pair rank 4 / 5 | reproduces the 1999 draft; the published Table 2A trigger (0.0476 / 0.0528) and top-5/20 mix differ from the draft by more than the sample extension (section 4) |
| S3 trading rule | when a pair opens and closes | Table 2A pairs traded 4.9 / 4.81, 19.7 / 19.3, 19.6 / 19.4, 1,881 / 1,944; round trips 2.24 / 2.02 to 1.66 / 1.62; months open 3.93 / 3.75 to 4.01 / 3.97; Figure 1 trades within 2 days | 17 ✓ / 5 ~ / 0 ✗ on the 22 cells; the entry-only wait (160.5) and the rebased trading index (143.5) are refuted, the persistence clause is score-neutral (`RULE_PROVENANCE` rows 11-13) |
| S4 accounting | monthly and daily series of each portfolio | Table 1 Panel B = Table 7 long minus short to 1 bp (identity, row 17); fully invested / committed ratios 1.64-1.90 / 1.58-1.81; Table 5 Panel B daily sd 0.496 / 0.492, 0.302 / 0.296, 0.288 / 0.277 | location and dispersion match (section 2, class F) and are scored since row 24; shape does not (class D) |
| S5 regressions | loadings on factors | French Mkt, SMB, HML, UMD reproduce the paper's printed factor sd to 0.5%; Ibbotson intercepts 3 of 4 within 10% | the reversal factor is unidentified (`REVERSAL_FACTOR_AUDIT.md`), Table 8 Panel A violates the R^2 identity (`PAPER_CONSISTENCY.md`) |

## 2. Census: the 865 cells by cause

Every scored cell of `REPLICATION_CHECK.md` at row 26, assigned to one cause. The assignment is
mechanical (statistic family, table, column) and the tally reproduces the shipped 406.0.

| class | cells | ✓ | ~ | ✗ | points | rate | what would move it |
|---|---|---|---|---|---|---|---|
| **F** location, dispersion, composition, trading statistics, books, Sharpe, equity premium, Figure 1, Tables 9 A's and 9 B's moments, Table 5 B's mean, sd and loss probability, Table 8's factor SDs except the reversal's, the pairs count and footnote 4 | 310 | 215 | 71 | 24 | 250.5 | 0.81 | the remaining 24 ✗ are the 12 of row 21 (Transportation's mean, t and median (4, Q6), the median of Financials and the t and median of Industrials (5), the "all" column's share of negative months (1) and the two books' monthly serial correlation (2)) plus Table 9 B's 12: its fully-invested mean and median columns and the share-negative row (REVIEW_NOTES 64) |
| **D** shape: skewness, kurtosis, minimum, maximum of Tables 1, 3, 9 A and 9 B; Table 5A percentiles; Table 5 B's four quantiles and minimum | 160 | 43 | 42 | 75 | 64.0 | 0.40 | which pairs hold the top ranks in a few months (section 5); not a parameter |
| **C** reversal factor: Table 4 five-factor block, Table 8 post-1988 regressions (3 portfolios), Figure 4 residuals, Table 7's 56 regression cells, and their 90 t-statistics, and the reversal factor's two standard deviations | 200 | 22 | 34 | 144 | 39.0 | 0.20 | the scored series is the losers-only one the paper's own Table 8 arithmetic implies (REVIEW_NOTES 61, 63); ST_Rev is printed unscored and scores 7.0 on the Table 4/8 rows and 14.5 on Table 7's |
| **A** paper-side: Table 8 pre-1989 regressions, Table 8 post-1988 101-120 regression, Table 2B decile-difference row, and their 30 t-statistics | 69 | 5 | 9 | 55 | 9.5 | 0.14 | nothing: the printed numbers violate an OLS identity or are portfolio-invariant (`PAPER_CONSISTENCY.md`) |
| **G** Ibbotson block of Table 4, coefficients and t-statistics | 44 | 14 | 10 | 20 | 19.0 | 0.43 | the bond premia are Goyal-Welch's copy of Ibbotson's series and the small-stock premium a rebuild; loadings are small numbers scored as ratios |
| **B** edition: Table 2A trigger (top 5, top 20), Table 2B top-5/20 sector mix | 12 | 3 | 2 | 7 | 4.0 | 0.33 | nothing on this data: ours matches the 1999 draft's values, the published edition's differ from both (section 4) |
| **E** late period: Table 8 post-1988 mean and sd, Figure 4 raw correlations, the 1999-2002 hold-out sentence | 14 | 2 | 5 | 7 | 4.5 | 0.32 | the 1999-2002 loose-pair population (Q1, Q9) |
| **H** persistence: Table 5A and Table 5B serial correlation | 8 | 4 | 1 | 3 | 4.5 | 0.56 | same as E (the 101-120 band after 1988); Panel B's 101-120 cell is a printed zero and its lag-1 is 0.04 |
| **I** random-pair bootstrap, measured against our own draws (Table 6) | 48 | 8 | 6 | 34 | 11.0 | 0.23 | nothing on this data: the paper's own draws are not published, so the cells compare our resampling with our own true-pair series (REVIEW_NOTES 65) |
| total | 865 | 316 | 180 | 369 | 406.0 | 0.47 | |

Every row sums to its cell count and each mark column to the total: check
215+43+22+5+14+3+2+4+8 = 316, tilde 71+42+34+9+10+2+5+1+6 = 180, cross 24+75+144+55+20+7+7+3+34
= 369, and 316 + half of 180 is the 406.0 the check prints. Table 9 Panel A splits 28 cells into
F (20 / 8 / 0) and 16 into D (2 / 2 / 12); Table 9 Panel B splits 28 into F (6 / 10 / 12) and 16
into D (4 / 6 / 6); Table 6 is class I in full (8 / 6 / 34 = 11.0); Table 5 Panel B splits its 36
into F (11 / 1 / 0), D (13 / 6 / 1) and H (2 / 1 / 1).

**Base note for row 26.** Contract I's 16 cells: Table 8's factor standard deviations (8 to class F, all
✓; the reversal factor's two to class C, 1 / 0 / 1), the captions' pairs per cohort and footnote 4 (3,
class F, all ✓) and section 1.2's hold-out (3, class E, 0 / 2 / 1): F +11 (11.0), C +2 (1.0), E +3
(1.0), so the check grows from 849 to 865 cells and from 393.0 to 406.0.

**Base note for row 25.** The 140 printed regression t-statistics join their coefficients' classes: C +90
(Tables 4 and 7, Table 8 after 1988 except 101-120: 7 / 15 / 68 = 14.5), A +30 (Table 8 before 1989 and
its 101-120 column after 1988: 1 / 4 / 25 = 3.0) and G +20 (Ibbotson: 7 / 3 / 10 = 8.5), so the check
grows from 709 to 849 cells and from 367.0 to 393.0, and no other row moves.

**Base note for row 24.** Table 5 Panel B adds 36 cells: 12 class F (11 / 1 / 0 = 11.5), 20 class
D (13 / 6 / 1 = 16.0) and 4 class H (2 / 1 / 1 = 2.5), so the check grows from 673 to 709 cells
and from 337.0 to 367.0, and no other row moves.

**Base note for rows 22 and 23.** Row 22 (Table 9 Panel B) adds 44 cells: 28 class F
(6 / 10 / 12) and 16 class D (4 / 6 / 6), so class F reads 287 cells and 228.0 and class D 140
cells and 48.0, and the check grows from 581 to 625 cells and from 308.0 to 326.0. Row 23
(Table 6) adds class I's 48 cells (8 / 6 / 34 = 11.0) and nothing else moves: 673 cells, 337.0.

**Base note for row 21.** Table 7's regression block adds 56 class-C cells (8 / 5 / 43 = 10.5): the check grows from 525 to 581 cells and from 297.5 to 308.0, class C from 52 to 108 cells and from 13.0 to 23.5 points, and no other row moves.

**Base note for PR #64 and SCORE_LOG row 19.** This census is regenerated to the row-19 base (289.0 of 525) after
#64 merged: two Table 1 committed-capital means moved from ~ to check, both class F, so class F
reads 167 / 52 / 12 (193.0) and the total row 209 / 106 / 166, every other row and every points
column unchanged. On the row-17 base this PR was first compiled against, class F was
165 / 54 / 12 (192.0) and the total 261.0.

Two readings. First, the replication is not uniformly 54%: it is 83% on the cells that test
the series' level and spread and 10-35% on four blocks each with one named cause. Second, the
causes do not overlap much by cell, so they can be reported separately: a reader who accepts
`PAPER_CONSISTENCY.md` removes class A; one who accepts the reversal audit removes C; what is
left to argue about is D (shape) and E (late period), and both are population questions, not
rule questions.

## 3. What each stage settles, and by what

Each shipped convention is anchored to something other than the score. Where the only support
was the score, the convention was reverted (SCORE_LOG rows 16-17 gave back 6.5 points for two
readings the text requires).

- **S1.** The no-trade screen is recorded zero volume, because the strict price-sign screen
  gives 1,272 pairs on the draft's window against its 1,870 and 1,562 on the published window
  against 2,057 (`REVIEW_NOTES` 10): the paper's own counts require the pre-1983 Nasdaq quote-only
  names. The two exclusions (same issuer, near-frozen quotes) are disclosed deviations supported by
  the draft's trigger row (`OPEN_QUESTIONS`, "Why keep the stale-quote filter"). The sector map is
  tested where it carries the most stocks: the 101-120 and all-pair sector weights of Table 2B are
  0.30 / 0.02 / 0.26 / 0.42 and 0.08 / 0.03 / 0.15 / 0.74 against 0.32 / 0.02 / 0.26 / 0.40 and
  0.08 / 0.03 / 0.16 / 0.73, eight cells within 0.03. Telephone (4811) and waste management (495x)
  are the two rulings and both have a classification source (`REVIEW_NOTES` 20, 24).
- **S2.** Prices continue the formation normalization (Figure 1's day-0 levels of 1.10; rebasing
  scores 143.5). Each stock takes its nearest neighbour and duplicate legs stand ("a matching
  partner for each stock"; one pair per stock would give at most 0.5 pairs per stock against the
  paper's 0.89). Sigma is the root mean square of the spread about zero, which gives the draft's
  trigger row exactly. The index starts at 1 on the first formation close (starting at the
  previous close moves Figure 1's third trade outside tolerance, `REVIEW_NOTES` 47).
- **S3.** The wait delays both legs (the draft's words; entry-only scores 160.5). Forced exits on
  the last day are the text's. The one silent clause (a wait-1 signal must survive the intervening
  day) changes no mark and is disclosed.
- **S4.** Each book is compounded to a monthly return before the two are differenced, because
  Table 1 Panel B equals Table 7 long minus short to one basis point in all four columns (row 17).
  A short position's eq. (3) weight compounds at the position's own return (row 13; supported by
  Table 5 Panel B's daily "all" column and Table 7's short book, opposed by the draft's Table I).
  Committed capital scales the book return by the share of selected pairs holding a position
  (ratios within 5% of the paper's in six of eight columns). Cohorts are equal-weighted (the
  text's six traders). Table 2A dispersion rows use completed windows (the draft's rows match that
  reading to 2-6%).
- **S5.** The four French factors are identified by the paper's printed factor standard
  deviations. The reversal factor is not: its printed pre-1989 standard deviation is 2.8 times any
  long-short construction and the loadings fit a long-only losers portfolio
  (`REVERSAL_FACTOR_AUDIT.md`). Table 8 Panel A's four FF/momentum loadings alone imply R^2 of
  1.5-2.8, so those 28 cells cannot be reached by any series with the printed standard deviation.

## 4. The two editions bracket the late sample, and no universe fits both profiles

The 1999 draft reports the same formation statistics over its 408 cohorts (July 1963 to June
1997). Our first 408 cohorts reproduce them, so if the published edition were the draft plus 66
cohorts, its full-sample averages would pin down those 66. They do, and the implied late sample is
unlike ours:

| quantity | ours, 408 early | draft | ours, 66 late | published | implied late, (474 x published - 408 x draft) / 66 |
|---|---|---|---|---|---|
| pairs per cohort | 1,788 | 1,870 | 3,377 | 2,057 | 3,213 |
| trigger, top 5 | 0.0399 | 0.0399 | 0.0477 | 0.0476 | 0.095 |
| trigger, top 20 | 0.0453 | 0.0449 | 0.0554 | 0.0528 | 0.102 |
| trigger, 101-120 | 0.0704 | 0.0683 | 0.0787 | 0.0756 | 0.121 |
| trigger, all | 0.162 | 0.152 | 0.241 | 0.169 | 0.275 |
| Utilities weight, top 5 / top 20 | 0.82 / 0.83 | 0.81 / 0.82 | 0.46 / 0.41 | 0.72 / 0.71 | 0.16 / 0.03 |
| Financials weight, top 5 / top 20 | 0.09 / 0.08 | 0.04 / 0.04 | 0.48 / 0.52 | 0.11 / 0.13 | 0.54 / 0.69 |
| Industrials weight, top 5 / top 20 | 0.08 / 0.09 | 0.13 / 0.13 | 0.06 / 0.06 | 0.15 / 0.14 | 0.27 / 0.20 |
| mixed-sector share, top 5 / top 20 | 0.11 / 0.13 | 0.16 / 0.17 | 0.07 / 0.13 | 0.20 / 0.22 | 0.44 / 0.52 |

The implied late sample has top-5 pairs twice as wide as ours, almost no utilities, mostly
financials, and nearly half its top pairs across sectors. `OPEN_QUESTIONS` ("Post-1983 test of
Q5", item 4) read that as impossible and concluded the editions differ throughout. One reading
had not been tested: that the published edition's 1997-2002 data were a different population,
for instance one exchange's file. Measured on the 66 late cohorts with the shipped engine
(`scripts/experiments/late_exchange_universe.py`, `REVIEW_NOTES` 57):

| late 66 cohorts | combined (shipped) | Nasdaq only | NYSE + AMEX only | implied late |
|---|---|---|---|---|
| pairs per cohort | 3,377 | 1,792 | 1,536 | 3,213 |
| trigger, top 5 / top 20 / 101-120 / all | 0.048 / 0.055 / 0.079 / 0.241 | **0.077 / 0.086 / 0.123 / 0.318** | 0.048 / 0.056 / 0.082 / 0.178 | 0.095 / 0.102 / 0.121 / 0.275 |
| Utilities weight, top 5 / top 20 | 0.46 / 0.41 | **0.04 / 0.04** | 0.46 / 0.42 | 0.16 / 0.03 |
| Financials weight, top 5 / top 20 | 0.48 / 0.52 | 0.82 / 0.79 | 0.48 / 0.52 | 0.54 / 0.69 |
| Industrials weight, top 5 / top 20 | 0.06 / 0.06 | 0.13 / 0.16 | 0.06 / 0.06 | 0.27 / 0.20 |
| mixed-sector share, top 5 / top 20 | 0.07 / 0.13 | 0.08 / 0.16 | 0.07 / 0.12 | 0.44 / 0.53 |
| top 20, one-day wait, mean / sd (% a month) | 0.34 / 1.19 | 1.65 / 2.93 | 0.31 / 1.27 | Table 8 post-1988: 0.375 / 0.99 |
| top 20, no wait, 1999-2002, mean / sd | 0.53 / 1.26 | 2.92 / 3.34 | 0.45 / 1.32 | section 1.2 hold-out: 0.87 / 1.1 |
| all, one-day wait, February 2000 | -3.4 | -5.5 | -3.0 | Table 1 B minimum -2.95 |

A Nasdaq-only late universe reproduces the implied trigger at all four ranks (the 101-120 column
to 2%) and the implied utilities share, which the combined universe misses by a factor of two.
It does not reproduce the returns: its top-20 earns 1.65% a month with a 2.9% standard deviation
against the paper's 0.375% and 0.99% (2.9% a month over 1999-2002 without the wait, against the
hold-out's 0.87%), and it deepens February 2000. It does not reproduce the
pair count either (1,792 against 3,213). The NYSE + AMEX universe is the combined one on every
formation row, because the tight pairs are NYSE names in both. So the three published pins
disagree with one another about the late sample: the trigger and sector profile want a
Nasdaq-dominated population, the returns and February 2000 want the combined or NYSE one, and the
pair count wants the combined one. No single screen satisfies all three, which is the same
conclusion `OPEN_QUESTIONS` reached from the round-trip row and the size decile, now with the
formation profile matched rather than argued. Class B (12 cells) is therefore an edition
difference and stays parked; the late-period return cells (class E) are not a universe choice
either, since the universe that fits the published trigger makes them worse.

## 5. The shape cells are one population question in two eras

Class D is 124 cells at 33%, the largest block of lost points. They are not spread evenly:

- **Before 1983**, the top ranks hold pre-1983 Nasdaq names whose bid-ask quotes do not move
  (`REVIEW_NOTES` 48). In January 1975 the NYSE utility pairs beside them earn 14-41% and they
  earn 0-10%, so our top-20 month is 4.5% against the paper's 13.3% (its Figure 2 and its Table 1
  maximum). One month at the printed height moves the top-20 skewness from 0.81 to 1.30 (paper
  1.39) and the kurtosis from 8.1 to 10.9 (10.5), so the three top-20 shape cells are one month.
  The same month is the "all" maximum (ours 12.0% against 17.2%). The paper's own pair count says
  those names were in its universe, so their quotes must have behaved differently in the CRSP
  edition it used; no screen we can state removes them without contradicting the count (Q2).
- **After 1998**, loosely matched pairs (ranks past about 500) were 2.5-4 times too volatile. The
  position-weighted short (row 13) and book compounding (row 17) closed most of that: the "all"
  minimum is now -3.6% against -2.72% (no wait) and -4.0% against -2.95% (one-day wait), from
  -12.6% and -17.4% under earlier readings. What is left of class D in this era is the "all"
  column's skewness and kurtosis, which the oracle test of `REVIEW_NOTES` 26.5 shows do not
  reach the paper's even with the extremes replaced.

So about 90 of the 108 shape cells hang on which pairs occupy the top ranks in two windows,
1974-75 and 1999-2000, and the first of those is a data-edition question. Every parameter that
moves these cells has been measured (stale limits 0.50-0.99, screens, weights, trigger depth) and
each buys tail cells with more level cells (`REVIEW_NOTES` 40).

## 6. How to report it

The two-track reading the census supports:

1. **Replicated.** Stages S1-S3 at their pins; the location and dispersion of every portfolio and
   sector series (class F, 81%), monthly and daily; the long and short books; the Sharpe ratios
   and the equity premium; Table 8's pre-1989 moments and factor SDs; the Ibbotson intercepts; the
   printed pairs count; footnote 4's delisting result. The paper's 24 testable claims
   hold in 19 cases (`CLAIMS.md`).
2. **Divergent, with the cause named.** A: the paper's own arithmetic (69 cells). B: the published
   edition against its earlier one (12). C: an unrebuildable factor (200). D: the third and fourth
   moments of two windows (160). E and H: the late-period loose pairs and the hold-out (22).

Quoting one number hides this. The check's 406.0 of 865 (47%) and the class-F 250.5 of 310 (81%)
should be quoted together, with the census table, so that a reader sees which kind of cell is
missing. The same table says what further work can and cannot buy: classes A and B cannot move on
any data; C was moved by adopting a hypothesis about an error in the paper (the losers-only
reversal series, the scored reading since rows 20-21; ST_Rev printed unscored); D and E need the paper's CRSP edition or its universe list.

## 7. What is left to try

Ranked by the cells at stake against what the experiment would need.

| idea | cells | needs | status |
|---|---|---|---|
| late-sample universe as one exchange's file | B 12, E 11 | nothing | measured here, closed (section 4) |
| the losers-only reversal series as the reported five-factor block | C 108 | a decision to call the paper's factor an error | scored since rows 20-21 (`REVIEW_NOTES` 61, 63); ST_Rev printed unscored; 23.5 against 30.0 on the 108 cells |
| Table 7's regression block in the scored set | C 56 | nothing: aggregation only | done, SCORE_LOG row 21; 10.5 of 56 (14.5 under ST_Rev) |
| Table 6 random-pair bootstrap | I 48 | the paper's own draws, which it does not publish | scored from our own 200-replication bootstrap (`make table6`, `--table6-cache`); 8 / 6 / 34 = 11.0, SCORE_LOG row 23, REVIEW_NOTES 65 |
| Table 5 Panel B's "all" column | D 8, F 4 | the paper's daily "all" panel to be consistent with its monthly "all" | reported, not chased: the two disagree inside the paper (`COVERAGE` item 4; `REVIEW_NOTES` 62) |
| 1974-75 quote-only Nasdaq names behaving as in the paper's edition | D about 50 | the 2002 CRSP file, or an archival quote source for 1973-82 Nasdaq | not available through WRDS (`REVIEW_NOTES` 41) |
| 1999-2002 loose-pair population | D, E, H about 40 | the authors' universe list | not derivable from the printed aggregates |
| Transportation level (ours 2x) | F 4, D 6 | which two of about 54 pairs per cohort differ | sector count and dispersion already match; no lever (Q6) |

Nothing in the first three stages is open. The remaining differences are in which securities
sat at the top of the ranking in two windows and in a factor the paper did not publish, and
those are the questions the final write-up should state rather than chase.
