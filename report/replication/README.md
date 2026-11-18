# Replicating Gatev, Goetzmann and Rouwenhorst (2006)

*"Pairs Trading: Performance of a Relative-Value Arbitrage Rule", Review of Financial Studies
19(3), 797-827.*

## Thesis

**The paper's thesis.** A simple rule earns large, significant excess returns on US stocks from
1962 to 2002: match each stock with the stock whose normalized price path is closest over twelve
months, then trade the pair over the next six months whenever its prices diverge by two standard
deviations. The profits survive conservative transaction costs. Conventional risk factors and
short-term reversal do not explain them. The paper links them to a latent common factor that
went dormant after 1988, and reads them as a reward to arbitrageurs for enforcing the Law of One
Price.

**Our finding.** Built from CRSP with the paper's stated rules, the paper's **conclusions
replicate but its tables only partly do**:

- **Claims.** Of the paper's 24 testable claims, 20 replicate: 5 with the paper's numbers and
  15 in substance (sign, significance, order of magnitude). 3 replicate in part (claims 9, 10 and
  20) and 1 does not hold as stated (claim 16, the top-20 long-book alpha). Claim 4, the
  abstract's "temporary mispricing", is the paper's interpretation and is not counted. The
  ledger, with each verdict citing the check rows it rests on, is [`CLAIMS.md`](CLAIMS.md).
- **Tables and figures.** The check scores the 865 distinct numbers the paper prints about its
  results (below). The location, dispersion, composition and trading statistics of every series
  replicate (81% of those cells); the misses cluster in four named causes - the paper's own
  arithmetic, its reversal factor, the shape of two windows, and its 1997-2002 universe.
- **Why the details differ.** The gaps trace to data and to methods the paper leaves
  underspecified, not to a failed conclusion. The reversal factor of Tables 4 and 8 cannot be
  rebuilt from the paper's own description; the return tails differ because of data before 1989
  and loosely matched pairs in 1999-2002. [`GAPS.md`](GAPS.md) names the cause of every block.

<!-- stamp: generated from REPLICATION_CHECK.md by scripts/docs_sync.py; do not edit by hand -->
Score: 411.0 of 865 cells (✓ 322, ~ 178, ✗ 365); how it is counted and its history are in
[`SCORE_LOG.md`](SCORE_LOG.md), and every block's marks are in the exhibit table below.

## Results, exhibit by exhibit

Scored exhibits count ✓ within 10% of the printed value (1 point), ~ within 25% (½) and ✗
otherwise. Exhibits marked *unscored* are compared in their own reports ([`claims/`](claims/));
Figures 2 and 3 print no numbers and are read from their images ([`COVERAGE.md`](COVERAGE.md)).

<!-- exhibit table: the "cells ✓ / ~ / ✗ (points)" column is generated from
     REPLICATION_CHECK.md by scripts/docs_sync.py; do not edit it by hand. -->
| exhibit | what it shows | cells ✓ / ~ / ✗ (points) | verdict |
|---|---|---|---|
| Figure 1 | one pair's trading period (Kennecott-Uniroyal) | pass/fail (3 checks) | reproduced: rank 4, five trades within 3 days of the chart |
| Table 1 | excess returns of the pairs portfolios | 49 / 15 / 24 of 88 (56.5) | means and t: replicated; skewness, kurtosis, extremes: missed |
| Table 2 A | trading statistics | 17 / 7 / 0 of 24 (20.5) | replicated |
| Table 2 B | size and sector composition | 28 / 1 / 11 of 40 (28.5) | size mix replicated; decile gap not |
| Table 3 | sector portfolios | 58 / 44 / 37 of 139 (80.0) | replicated in substance |
| Figure 2 | monthly top-20 returns (digitised bars) | unscored | similar path; annual sums correlate 0.76 |
| Figure 3 | cumulative top-20 return (digitised levels) | unscored | committed: replicated; fully invested: the paper's own figure and table disagree |
| Table 4 | systematic risk | 28 / 22 / 54 of 104 (39.0) | conclusion replicated; loadings missed |
| Table 5 A | monthly value at risk | 7 / 6 / 7 of 20 (10.0) | partly |
| Table 5 B | daily value at risk | 26 / 8 / 2 of 36 (30.0) | three columns replicated; the "all" column is loosest |
| Table 6 | true pairs against random pairs | 8 / 10 / 30 of 48 (13.0) | replicated in substance (against our own draws) |
| Table 7 | long and short books and their five-factor regressions | 34 / 20 / 82 of 136 (44.0) | not replicated as stated (claim 16) |
| Table 8 | subperiods split at 1988 | 27 / 19 / 84 of 130 (36.5) | means replicated; loadings missed |
| Figure 4 | common factor: top 20 against the 20 after the top 100 | 0 / 2 / 4 of 6 (1.0) | replicated in substance |
| Table 9 A | top three size deciles only | 22 / 10 / 12 of 44 (27.0) | replicated with numbers |
| Table 9 B | short recalls on high-volume days | 15 / 12 / 17 of 44 (21.0) | profits survive; the 4-13 bp cost does not replicate |
| text and captions | the six result numbers printed outside the tables | 3 / 2 / 1 of 6 (4.0) | hold-out sentence the loosest |

The cell-by-cell comparison of every scored exhibit is [`REPLICATION_CHECK.md`](REPLICATION_CHECK.md)
(generated; the artifact of record). What each exhibit is scored for, and what is excluded with
its reason, is [`COVERAGE.md`](COVERAGE.md).

## The paper's final argument: a latent common factor

The paper does not identify a new factor; it argues that the profits are compensation for an
unidentified common factor, and leaves its nature to future research (p. 826). Each step of that
argument replicates in substance: conventional factors leave a significant alpha (Table 4); the
top 20 and the 20 pairs after the top 100, which hold no pair in common, move together (raw
correlation positive, and positive again on five-factor residuals); and the comovement fades
when profits fall (lower after 1988 than before in both raw and residual form). Our common
component is about two thirds of the paper's strength and nearly gone after 1988. A shared
component shows a common driver, not that the driver is a priced risk, so the "compensation for
enforcing the Law of One Price" reading is the paper's interpretation, and it is not tested here.
The numbers for each step are the Figure 4 and Table 4 rows of the check.

## Why the details differ

Four causes account for every ✗ outside the location-dispersion family ([`GAPS.md`](GAPS.md),
the census):

- **The paper's own arithmetic** (69 cells). Table 8 Panel A's printed loadings violate an OLS
  identity, and the Table 2 B decile row cannot be a mean over mixed pairs. See `GAPS.md`
  section 11.
- **The reversal factor** (200 cells). The paper defines it in a sentence and a footnote; its
  printed statistics imply a 2.19%/month premium at 7.23% volatility, which no long-short
  construction reaches. The scored series is the losers-only reading the paper's own Table 8
  arithmetic implies; French's ST_Rev is printed unscored beside it.
- **The shape of two windows** (160 cells). Skewness, kurtosis and extremes: in 1974-75 our top
  ranks hold Nasdaq names with frozen quotes; in 1999-2002 loosely matched pairs are 2.5-4 times
  too volatile.
- **The paper's universe** (26 cells more, spread across classes): 2,009 pairs per cohort against
  2,057, fewer before 1997 and more after, and its 1997-2002 edition data look like a different
  population (the late-sample exchange test, `GAPS.md` section 4).

## The pages of this folder

| page | what it is |
|---|---|
| [`REPLICATION_CHECK.md`](REPLICATION_CHECK.md) | every scored cell, ours / paper, with its mark (generated; the artifact of record) |
| [`SCORE_LOG.md`](SCORE_LOG.md) | the score, how it is counted, and every shipped change to it |
| [`CLAIMS.md`](CLAIMS.md) | the 25 claims, verdicts citing check rows, and the claims-to-cells map |
| [`COVERAGE.md`](COVERAGE.md) | all thirteen exhibits: what is printed, scored, excluded; the ceiling |
| [`METHOD.md`](METHOD.md) | the rule as implemented, with the paper's words quoted per row |
| [`GAPS.md`](GAPS.md) | the census by cause, the open questions Q1-Q12, the paper's own arithmetic |
| [`TBD.md`](TBD.md) | every undecided and unreproducible condition, with its audit trail and index |
| [`REVIEW_NOTES.md`](REVIEW_NOTES.md) | the live end of the running log: the last notes, the index to the archive, never quoted |
| [`REVIEW_NOTES_ARCHIVE.md`](REVIEW_NOTES_ARCHIVE.md) | notes 1-77 of the same log, verbatim and in order (the index in `REVIEW_NOTES.md` maps every number) |
| [`EDITION_1999.md`](EDITION_1999.md) | the 1999 NBER draft as a separate, veto-only target |
| [`claims/`](claims/) | one report per unscored or specially-read exhibit, with run logs in `claims/logs/` |
| [`outputs/`](outputs/) | the generated tables and figures, committed (`make outputs` regenerates) |
| [`reference/`](reference/) | the 1999 draft PDF and the digitised readings of Figures 2-3 |
| [`analysis/`](analysis/) | machine-written records (`paper_consistency.json`, the reversal-factor audit) |
| [`archive/`](archive/) | the dated experiment rounds, verbatim, and `archive/data_review/`, the October 2026 data-review campaign |

## Reproduce

The CRSP data is licensed and is not in the repository; `scripts/01_get_data.py` pulls it through
a WRDS account. With the data in place:

    python scripts/02_build_dataset.py                       # yearly panels
    python scripts/03_replicate.py --universe vol_common     # 474 cohorts, Tables 1-5, 7-9, Figures 1 and 4, the check
    python scripts/replication_figures.py                    # Figures 2-4 against the paper's
    python scripts/replication_score.py                      # the 865-cell score
    make outputs                                             # regenerate report/replication/outputs/ and the stamps

The scripts read the checkout's own `data/`. When a piece is missing there, they fall back to a
shared data tree named by four environment variables:

| Variable | Points at | Read by |
|---|---|---|
| `GGR_SHARED_DATA_RAW` | a raw tree holding `crsp/` and `wrds_api/`; used when the checkout has no `data/raw/crsp/crsp` | everything that reads CRSP |
| `GGR_SHARED_PROCESSED` | the processed-panel base, i.e. `data/processed/crsp` (the code appends `daily/`) | the driver and the claim scripts |
| `GGR_SHARED_REPLICATION` | a built cohort cache, i.e. `data/processed/replication`, read only | `scripts/claims/table6_random_pairs.py`, `scripts/claims/table7.py` |
| `GGR_SHARED_DATA_ROOT` | a data tree whose `raw/public/french` holds the real Fama-French archives | `scripts/claims/table7.py` |

The driver reads the Fama-French and Goyal-Welch factor files only from the checkout's own
`data/raw/french` and `data/raw/goyal_welch` (`git lfs pull`); the variables do not move them.

Each unscored exhibit has its own driver under `scripts/claims/`, and its report gives the
command. Parsing the paper's numbers requires the published article as
`pairs-trading-performance-of-a-relative-value-arbitrage-rule_final.pdf` at the repository root.
The article is not redistributed here; the tests that need it are skipped without it.
