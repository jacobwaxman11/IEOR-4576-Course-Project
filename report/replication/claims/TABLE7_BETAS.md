# Table 7's market-beta gap: in the factor or in the books? (round 10C)

Table 7 is the largest cross block of the check after Table 8: 136 cells, 34 check / 20 tilde /
82 cross = 44.0 of 136. Its failure has one face. The eight book disaggregations reproduce the
paper's raw machinery - 8 of 8 printed means, 8 of 8 R2, most standard deviations - but the
market loadings sit far from the print:

> "The returns in the bottom half of the table are in excess of the 30-day Treasury bill returns.
> The risk adjustment includes the Fama-French factors, as well as Momentum and the Reversal
> factors discussed in the text. The t-statistics are computed using Newey-West standard errors
> with six lags." (Table 7's caption, p. 821)

Every attempt so far - the 72 constructions of `REVERSAL_SUBPERIODS.md`, their re-ranking against
Table 7 (`REVIEW_NOTES` 82) - changed the *reversal column* of the five-factor frame and left the
dependent variable where it was. This page asks the question those did not: **is the gap already
there with no reversal factor in the regression at all?** If it is, the factor cannot be its cause.
It then does the arithmetic the opposite way round: what market beta would the reversal factor need
in order to carry the gap, and can one factor carry it for all eight books?

The measured answer is no. The reversal factor cannot explain Table 7's market-loading gap, and the
residual that is left after the paper's own factor is applied is a **book-level** difference whose
sign changes with the portfolio (-0.13 in the top-5 and top-20 books, +0.16 / +0.27 in the
all-pairs books). The five book-construction choices the contract names are all pinned by the text,
and the two of them the shipped cache can settle move the market loading by 0.005 or less.

All numbers below come from one run of

    python scripts/experiments/table7_betas.py \
        --json .review/r10/C/betas.json --csv .review/r10/C/betas.csv \
        --report .review/r10/C/betas.md

which reads the shipped `vol_common` cohort cache (474 cohorts), rebuilds nothing and writes
nothing outside its own output files. The standard check on this branch's defaults, from the
shipped cache, is **411.0 of 865** with the "2005 archives" paragraph present.

## 1. The decomposition: what is there before any reversal factor

The eight book series and Table 4's four portfolio series, regressed on five nested frames. Books
are in excess of the 30-day bill (p. 821); the spreads are the raw series, as the shipped Table 4
regression reads them. Market loading, gap to the printed value in parentheses.

| column | printed | CAPM | FF3 | FF3+mom | FF3+mom+REV (scored) | FF3+mom+ST_Rev |
|---|---|---|---|---|---|---|
| Top 5 Long | 0.374 | 0.355 (-0.019) | 0.526 (+0.151) | 0.521 (+0.146) | 0.619 (+0.245) | 0.514 (+0.140) |
| Top 5 Short | 0.441 | 0.360 (-0.080) | 0.533 (+0.092) | 0.534 (+0.093) | 0.588 (+0.147) | 0.533 (+0.092) |
| Top 5 Spread | -0.067 | -0.006 (+0.061) | -0.007 (+0.059) | -0.013 (+0.054) | 0.031 (+0.098) | -0.018 (+0.048) |
| Top 20 Long | 0.476 | 0.404 (-0.072) | 0.577 (+0.101) | 0.572 (+0.095) | 0.653 (+0.176) | 0.565 (+0.089) |
| Top 20 Short | 0.508 | 0.390 (-0.117) | 0.558 (+0.050) | 0.559 (+0.051) | 0.671 (+0.163) | 0.558 (+0.050) |
| Top 20 Spread | -0.032 | 0.014 (+0.045) | 0.020 (+0.051) | 0.013 (+0.045) | -0.018 (+0.013) | 0.007 (+0.039) |
| 20 after top 100 Long | 0.485 | 0.656 (+0.170) | 0.780 (+0.294) | 0.759 (+0.274) | 0.859 (+0.373) | 0.750 (+0.264) |
| 20 after top 100 Short | 0.562 | 0.614 (+0.052) | 0.736 (+0.174) | 0.734 (+0.172) | 0.918 (+0.356) | 0.735 (+0.173) |
| 20 after top 100 Spread | -0.077 | 0.042 (+0.119) | 0.043 (+0.120) | 0.025 (+0.102) | -0.059 (+0.018) | 0.015 (+0.092) |
| All Long | 0.586 | 1.137 (+0.551) | 1.087 (+0.501) | 1.061 (+0.475) | 0.793 (+0.207) | 1.044 (+0.458) |
| All Short | 0.731 | 1.025 (+0.294) | 0.972 (+0.241) | 0.974 (+0.243) | 0.926 (+0.195) | 0.978 (+0.248) |
| All Spread | -0.145 | 0.112 (+0.257) | 0.115 (+0.260) | 0.088 (+0.233) | -0.133 (+0.012) | 0.066 (+0.211) |

The scored five-factor and ST_Rev columns reproduce the check's own Table 7 market rows exactly
(0.619 / 0.588 / 0.653 / 0.671 / 0.859 / 0.918 / 0.793 / 0.926 and 0.514 / 0.533 / 0.565 / 0.558 /
0.750 / 0.735 / 1.044 / 0.978), so the decomposition is the shipped block plus four frames.

Three readings of the table, and the first is the one that changes the story:

1. **The gap is not there without a reversal factor, for the two smallest portfolios.** The CAPM
   market betas of the top-5 and top-20 books are 0.355 / 0.360 / 0.404 / 0.390, *below* the
   printed 0.374 / 0.441 / 0.476 / 0.508 by 0.02 to 0.12. The "27%-77% above the print" of
   `REVIEW_NOTES` 82 is a property of the five-factor frame, and it is produced inside it: those
   four books' reversal loadings are negative (-0.094, -0.052, -0.077, -0.106), and the scored
   reversal series has a market beta of +1.22, so the frame *adds* 0.09-0.10 to their market
   loading instead of subtracting from it. With ST_Rev (market beta +0.18) the same books come out
   at 0.514 / 0.533 / 0.565 / 0.558 - inside 0.09 of the print.
2. **For the three larger portfolios the gap is already there in CAPM.** 20-after-top-100 is +0.170 /
   +0.052; the all-pairs book is +0.551 / +0.294, the largest single number in this page. Those
   books' reversal loadings are positive (0.255 / 0.045 scored), so the reversal column *lowers*
   their market loading (-0.268 in the all-pairs long book from FF3+mom to the five-factor frame),
   which is the direction the printed loadings need.
3. **The spreads are close to the print in the five-factor frame and far from it in CAPM**: -0.018 /
   -0.059 / -0.133 / +0.031 against -0.032 / -0.077 / -0.145 / -0.067. A wrong reversal factor
   enters the spread's market loading only through the *difference* of the two books' reversal
   loadings (the printed spread's reversal loading 0.102 is exactly the difference of the books'
   0.159 and 0.057), so the books' common error cancels there.

So the gap has two faces and they point in opposite directions across the eight books. That alone
rules out a single-parameter explanation, and the arithmetic below makes it exact.

## 2. The paper's own arithmetic: one reversal factor for eight printed columns

There is one reversal factor, so there is one number

    theta = cov(R, M) / var(M),

its own simple market beta, the same in every column. Section 2.1 solves the paper's printed columns
for it; section 2.2 solves our books for what the gap would need it to be.

### 2.1 What the printed columns imply (variance identity)

For each printed column, `R2 sigma_y^2 = b' Sigma b`, with `Sigma` the factor covariance matrix.
Holding the four measured factors' moments fixed (474 months, 1963-07 to 2002-12, French's 2005
archives), the unknowns are the reversal factor's four covariances and its variance: **8 equations,
5 unknowns**, solved by least squares.

| | value |
|---|---|
| implied `theta` | **+0.724** |
| implied reversal sd | 0.0642 |
| implied corr(reversal, market) | +0.509 |
| R2 of that factor on Mkt-RF/SMB/HML/UMD | **1.595** - no such factor exists |
| residuals of the 8 identities | 2.7e-07 (variance units) |
| printing rounding, 2000 draws within half a unit of each printed digit | 2.8% feasible; span 1st/50th/99th 0.93 / 1.62 / 2.68 |

The eight printed columns are *arithmetically coherent* with one reversal factor - the fit is exact
to printing precision - but the factor they require cannot exist: the four known factors would have
to explain 160% of its variance. At the printed values the test is decisive; under printing rounding
it is nearly so (median span 1.62, 2.8% of draws fall to 1.0 or below).

Two controls, because a solver that says "no such factor" is worth nothing unless it says "such a
factor" where one exists:

- **Our own eight measured columns through the same kernel** return `theta` +1.2172, sd 0.06848,
  corr +0.8026 and a feasible span of 0.886 - exactly the measured losers-only series' own moments
  (theta +1.2172, sd 0.06848, corr +0.8026). The kernel is exact when the columns *are* one
  regression on one real factor.
- **Table 8's panels**, with the reversal's printed SD fixed as `scripts/paper_consistency.py` does,
  return `theta` +1.268 (Panel A, span 0.951) and +0.723 (Panel B, span 0.784) against that
  script's printed 0.950 and 0.790. The kernel agrees with the shipped arithmetic.

Two things follow. Table 7's own factor has a market beta of about **+0.72**, the same as Table 8
Panel B's (+0.723) and the same order as Panel A's (+1.268) - so the paper's tables do agree about
what its factor looked like. And that factor is a *dormant* one in the sense of `GAPS.md` section 11:
its four-factor span is over 1, so the factor the printed R2s and SDs require is not a series any
regression on the four known factors could have produced.

A weaker, factor-free version of the same test, using only the market's own standard deviation: the
five-factor regression nests the CAPM one, so a book's CAPM R2 cannot exceed its printed five-factor
R2, and `|beta_CAPM| <= sqrt(R2) sigma_y / s_M`. Turned round, that bounds `theta` per column:

| column | CAPM beta ceiling | printed market | printed reversal | theta interval |
|---|---|---|---|---|
| Top 5 Long | 0.536 | 0.374 | 0.1585 | -1.02 to 5.74 |
| Top 5 Short | 0.462 | 0.441 | 0.0566 | -0.38 to 15.95 |
| Top 20 Long | 0.560 | 0.476 | 0.0960 | -0.88 to 10.80 |
| Top 20 Short | 0.490 | 0.508 | 0.0236 | 0.75 to 42.19 |
| 20 after top 100 Long | 0.672 | 0.485 | 0.1729 | -1.08 to 6.70 |
| 20 after top 100 Short | 0.603 | 0.562 | 0.0783 | -0.53 to 14.89 |
| All Long | 1.125 | 0.586 | 0.3921 | -1.38 to 4.36 |
| All Short | 0.983 | 0.731 | 0.1913 | -1.32 to 8.96 |

The eight intervals intersect in **+0.75 to +4.36**, and the feasibility bound `|theta| <= s_R/s_M`
(1.60 with the paper's largest printed reversal SD, 1.52 with our losers-only series) narrows that
to **+0.75 to +1.60**. The paper's own +0.724 sits just below the bottom of the interval: the top-20
short book is the binding column, whose printed market loading 0.508 exceeds the largest CAPM beta
its own printed R2 (0.49) and SD (3.161%) allow (0.490) by 0.018 - a 3.7% miss, inside the reach of
rounding but not of the standard deviation we measure.

### 2.2 What the gap requires (the contract's test)

Under the hypothesis "same books, different reversal factor", the printed five-factor loading on the
market is the book's market exposure net of the reversal factor, so

    beta_CAPM - b_M = b_r * theta,     theta = (beta_CAPM - b_M) / b_r

per column, with `beta_CAPM` the column's unconditional market beta from section 1 and `b_M`, `b_r`
the printed loadings. One factor means one `theta` for all twelve columns.

| column | CAPM beta (t) | printed market | gap | printed reversal | theta required |
|---|---|---|---|---|---|
| Top 5 Long | 0.355 (8.5) | 0.374 | -0.019 (-0.5) | 0.1585 | **-0.12** |
| Top 5 Short | 0.360 (8.3) | 0.441 | -0.080 (-1.8) | 0.0566 | **-1.42** |
| Top 5 Spread | -0.006 (-0.2) | -0.067 | +0.061 (+2.5) | 0.1019 | **+0.60** |
| Top 20 Long | 0.404 (9.5) | 0.476 | -0.072 (-1.7) | 0.0960 | **-0.75** |
| Top 20 Short | 0.390 (9.8) | 0.508 | -0.117 (-2.9) | 0.0237 | **-4.96** |
| Top 20 Spread | 0.014 (0.7) | -0.032 | +0.045 (+2.5) | 0.0724 | **+0.62** |
| 20 after top 100 Long | 0.656 (15.1) | 0.485 | +0.170 (+3.9) | 0.1729 | **+0.99** |
| 20 after top 100 Short | 0.614 (14.3) | 0.562 | +0.052 (+1.2) | 0.0783 | **+0.66** |
| 20 after top 100 Spread | 0.042 (2.3) | -0.077 | +0.119 (+6.4) | 0.0946 | **+1.25** |
| All Long | 1.137 (32.8) | 0.586 | +0.551 (+15.9) | 0.3921 | **+1.41** |
| All Short | 1.025 (32.1) | 0.731 | +0.294 (+9.2) | 0.1913 | **+1.54** |
| All Spread | 0.112 (4.5) | -0.145 | +0.257 (+10.4) | 0.2008 | **+1.28** |

The eight book columns require `theta` between **-4.96 and +1.54**: four of them negative (every
top-5 and top-20 book), four positive (the two larger portfolios). No single factor can do that - a
factor has one market beta - and the four negative ones would need a reversal factor that goes down
when the market goes up, which is not the profile of any series in the campaign or of the factor
Table 8's arithmetic implies (+0.81 correlation with the market). One of the eight (-4.96) is outside
the feasibility bound of 1.60 in absolute value; the two largest positive ones (+1.41 and +1.54)
need a correlation of +0.88 and +0.96 with the market at the paper's largest printed reversal SD.

How firm the individual gaps are, stated plainly: they are 3 to 30 standard errors from zero only in
the larger portfolios. The four significant at 5% in their own right are the top-20 short book
(-0.117, t -2.9), 20-after-top-100 long (+0.170, t +3.9), all long (+0.551, t +15.9) and all short
(+0.294, t +9.2); the top-5 books' gaps of -0.019 and -0.080 are individually insignificant (t -0.5
and -1.8). The argument below does not rest on any single one of them: it rests on the requirement
that *one* number serve all eight columns, and on the residuals that the best single number leaves.

The best single `theta` for the eight book columns is **+1.09** (least squares), and it explains 70%
of the summed squared gap while leaving a residual standard deviation of 0.129 in loading units and
a worst residual of 0.192: -0.19 / -0.14 / -0.18 / -0.14 on the four small-portfolio books and
+0.12 / +0.09 on the all-pairs books. The residual keeps the sign pattern the required `theta` range
has.

The factor series we hold are all on the wrong side of that pattern: losers-only has `theta` +1.22
(corr with the market +0.80, sd 0.0685) and French's ST_Rev +0.18 (corr +0.25, sd 0.0318). Neither
has a negative market beta, and neither can supply one to the top-5 and top-20 books while supplying
+1.4 to the all-pairs books.

### 2.3 What is left when the paper's own factor is applied

Take the paper's own `theta` = +0.724 from section 2.1 and ask each book what market loading it
would show: `beta_CAPM - b_r * theta`.

| column | CAPM beta | printed market | - b_r x theta | implied market | residual gap |
|---|---|---|---|---|---|
| Top 5 Long | 0.355 | 0.374 | -0.115 | 0.240 | **-0.134** |
| Top 5 Short | 0.360 | 0.441 | -0.041 | 0.319 | **-0.121** |
| Top 5 spread | -0.006 | -0.067 | -0.074 | -0.079 | -0.013 |
| Top 20 Long | 0.404 | 0.476 | -0.069 | 0.334 | **-0.142** |
| Top 20 Short | 0.390 | 0.508 | -0.017 | 0.373 | **-0.134** |
| Top 20 spread | 0.014 | -0.032 | -0.052 | -0.039 | -0.007 |
| 20 after top 100 Long | 0.656 | 0.485 | -0.125 | 0.530 | +0.045 |
| 20 after top 100 Short | 0.614 | 0.562 | -0.057 | 0.557 | -0.005 |
| 20 after top 100 spread | 0.042 | -0.077 | -0.068 | -0.027 | +0.050 |
| All Long | 1.137 | 0.586 | -0.284 | 0.853 | **+0.268** |
| All Short | 1.025 | 0.731 | -0.138 | 0.887 | **+0.156** |
| All spread | 0.112 | -0.145 | -0.145 | -0.033 | +0.112 |

The factor removes the common part of the gap (the -0.52 that the all-pairs long book's reversal
loading carries, the -0.115 in the top-5 long book) and leaves a residual with a clean portfolio
pattern: **-0.13 in the top-5 and top-20 books, 0.00 to +0.05 in 20-after-top-100, +0.16 and +0.27
in the all-pairs books.** A book whose market exposure was right would leave nothing here. The
residual says our top-5 and top-20 books carry about 0.13 *less* unconditional market exposure than
the paper's columns allow, and our all-pairs book carries 0.16 to 0.27 *more*.

## 3. The book-construction catalogue

The contract lists the choices the paper leaves open. Each is checked against the text, and the two
that the shipped cache can settle are measured. The five-factor market loadings under each reading,
against the print:

| book | shipped | empty month = zero | bill not subtracted | printed |
|---|---|---|---|---|
| Top 5 Long | 0.619 | 0.619 (-0.0002) | 0.624 (+0.0052) | 0.374 |
| Top 5 Short | 0.588 | 0.588 (-0.0001) | 0.593 (+0.0052) | 0.441 |
| Top 20 Long | 0.653 | 0.653 (0) | 0.658 (+0.0052) | 0.476 |
| Top 20 Short | 0.671 | 0.671 (0) | 0.676 (+0.0052) | 0.508 |
| 20 after top 100 Long | 0.859 | 0.859 (0) | 0.864 (+0.0052) | 0.485 |
| 20 after top 100 Short | 0.918 | 0.918 (0) | 0.923 (+0.0052) | 0.562 |
| All Long | 0.793 | 0.793 (0) | 0.798 (+0.0052) | 0.586 |
| All Short | 0.926 | 0.926 (0) | 0.931 (+0.0052) | 0.731 |

| choice | what the paper says | verdict |
|---|---|---|
| eq. (2)-(3) value weighting within a pair and across pairs | "The daily returns on the long and short positions are calculated as value-weighted returns ... `w_i,t = w_i,t-1 (1 + r_i,t-1) = (1 + r_i,1) ... (1 + r_i,t-1)` ... This has the simple interpretation of a buy-and-hold strategy." (p. 805) | **shipped**: `_leg_arrays` returns `sum dL / sum L`, the eq. (2) ratio with eq. (3)'s buy-and-hold weights. Within a pair there is one stock per leg, so the within-pair weighting is trivial; across positions the weights are the values since each trade opened. Equal-weighting across positions is the only alternative and it contradicts eq. (2); it was not measured and cannot ship. |
| long book as the sum of long legs vs a per-pair return | "one dollar short in the higher-priced stock and one dollar long in the lower-priced stock" (p. 804) and "the return on committed capital ... scales the portfolio payoffs by the number of pairs that are selected for trading, the latter divides the payoffs by the number of pairs that open during the trading period" (p. 805) | **closed by a printed number**: the per-pair (employed) reading gives a top-5 long mean of 1.245% against the printed 1.245%; a sum-of-legs (committed) reading scales the same series by `n_t / N`, and the measured fully-invested/committed ratios of `evaluation.py` are 1.61-2.02, so it would print 0.62-0.77% - excluded by the printed mean row by a factor of 1.6 to 2.0, in every column. |
| excess over the T-bill on what capital | "The returns in the bottom half of the table are in excess of the 30-day Treasury bill returns." (p. 821) | **negligible and measured**: not subtracting the bill at all - the upper bound of this family, since any rescaling of the bill lies between - moves every book's market loading by +0.0052 and the mean by +0.50% (the bill's own mean). |
| how the overlap average treats an empty month | "We correct for the correlation induced by overlap by averaging monthly returns across trading strategies that start one month apart as in Jegadeesh and Titman (1993)." (p. 805) | **measured, negligible**: only five cohort-months inside the sample have no position in the top-5 books (1976-08, 1986-11, 1987-09, 1988-05, 1990-07) and none in the larger portfolios. Counting them as zero returns moves the market loading by -0.0002 and -0.0001, and the top-5 long mean by 0.2 bp. |
| how cohorts are combined | the same Jegadeesh-Titman sentence: an equal-weighted average over the staggered strategies | **shipped**: equal weights, `overlap_average`. The weighted alternatives (`--cohort-weights positions / selected`) are `REVIEW_NOTES` 76's readings and are not supported by that sentence. |

So: **no book-construction choice the text leaves open can produce the residual of section 2.3.**
Four of the five are fixed to what we ship by the paper's own sentences, the fifth (the empty month)
is worth 0.0002, and the excess-capital family is worth 0.005. A reading that would move the market
loading by the 0.13-0.27 the residual needs - equal-weighting the positions, or a committed-capital
book - is either excluded by eq. (2) or by the printed mean row.

## 4. Verdict

Pre-registered before measurement (`PREREG.md`, this contract's scratch): the factor explains the gap
iff the eight required `theta` agree and are feasible; the books explain it iff they scatter by more
than a factor of two or fall outside the bound. Measured:

- the eight required `theta` run from **-4.96 to +1.54** and change sign between the small portfolios
  and the large ones, so one factor cannot carry them (section 2.2); the best single `theta` (+1.09)
  leaves residuals of -0.19 to +0.12 and 30% of the summed squared gap unexplained;
- the two largest positive requirements (+1.41, +1.54) need a correlation of +0.88 and +0.96 with
  the market, against +0.80 for the most correlated series we hold and +0.81 for the factor Table 8's
  arithmetic implies, and the one outside the early bound (-4.96) needs a negative one;
- the paper's own columns imply `theta` = +0.724, and applying it leaves a residual of -0.13 in the
  four top-5 / top-20 books and +0.16 / +0.27 in the all-pairs books (section 2.3);
- the printed Table 7 columns additionally require a factor whose four-factor span is 1.60, i.e. no
  series a regression on Mkt-RF/SMB/HML/UMD could produce (section 2.1), the same "dormant factor"
  profile `paper_consistency.py` reports for Table 8.

**The market-beta gap is not the reversal factor's.** It is a book-level difference in market
exposure whose sign depends on the portfolio, and the factor can only remove part of it. The sharp
version of the second half: even a factor custom-built to fit the printed columns leaves the
all-pairs book 0.16-0.27 too market-exposed and the top-5/top-20 books 0.12-0.14 too little.

What this **does not** establish is which construction of the *pairs* would close it. The five
choices the text enumerates are exhausted, so what remains is upstream of the book arithmetic: which
pairs the formation selects and which stocks it selects them from. The campaign's own evidence points
the same way - the widest lever on Table 7 that has ever been measured is the formation universe
(`--share-classes wide`, Table 7 +4.5 of 136, `REVIEW_NOTES` 81), not a book convention. That is a
hypothesis drawn from two measurements, not a result of this contract, and it is stated as one.

## 5. What this closes

- `TBD.md` T23 (the reversal constructions): the Table 7 market loadings are **not** reachable
  through the reversal column. Notes 73 and 82 closed the grid on Table 8 and on the loading signs;
  this page closes it on the market loading, with the arithmetic that shows why: the required
  `theta` changes sign across the books. T23's remaining hope is external (obtain the authors'
  factor), and it is now only about Tables 4 and 8, not Table 7.
- `TBD.md` T03 (claim 16, the top-20 long-book alpha): unchanged in substance. The top-20 long book's
  printed alpha of 24 bp (t 1.27) sits with a market loading 0.476 and a reversal loading 0.096 on a
  book whose unconditional market beta we measure at 0.404; nothing in the factor can lift that
  alpha without moving the loadings further away. The row's stored readings stand.
- No scored cell changes: 411.0 of 865 before and after, no option added, no default touched, and
  the Table 1 = Table 7 identity (REVIEW_NOTES 33) is untouched because the books' series are not.

## 6. Reproduce

    Q=/home/congge2026/orca/workspaces/IEOR4576_Final_Paper/queenfish
    $Q/.venv/bin/python scripts/experiments/table7_betas.py \
        --json $Q/.review/r10/C/betas.json --csv $Q/.review/r10/C/betas.csv \
        --report $Q/.review/r10/C/betas.md

The script reads the shipped `vol_common` cohort cache only (`--cache-root` redirects it), the
2005-vintage factor archives, and `scripts/paper_cells.json` plus the driver's own `PAPER_TABLE4` /
`PAPER_TABLE7` for the printed values; it writes only the paths it is given.
