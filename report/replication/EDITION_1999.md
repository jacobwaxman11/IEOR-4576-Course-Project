# Second target: the 1999 NBER draft

The shipped check (`REPLICATION_CHECK.md`; total and history in `SCORE_LOG.md`) compares our engine with the published paper
(Review of Financial Studies 2006). The 1999 NBER draft of the same paper reports the same method
on 408 monthly cohorts (July 1963 to June 1997) and different numbers, so it is a second, independent
measurement of the same rules.

## Which PDF is which

| file | what it is | role |
|---|---|---|
| `Pairs_Trading_RV_Arbitrage_Rule.pdf` | Yale ICF working paper 08-03, "This Version: February 2006" (47 pages) | the paper; same tables and numbers as the RFS article |
| `pairs-trading-performance-of-a-relative-value-arbitrage-rule_final.pdf` | RFS 19(3), 2006, typeset (31 pages) | the paper; the target of `REPLICATION_CHECK.md` |
| `report/replication/reference/NBER_w7032_1999_draft.pdf` | NBER Working Paper 7032, March 1999 (35 pages) | helper only: second opinion, as below |

The first two are the same paper (every table value agrees; checked 2026-10-21). Only the NBER draft
is a different edition. It is © 1999 by the authors, so it is kept in the private repository and is
not part of the public snapshot.

## Rules for using it

- The RFS paper is the target. A change is judged on the RFS check.
- The draft is a second opinion. It may **veto** a change (a rule that fits the RFS and breaks the
  draft is suspect). It cannot **justify** one.
- Marks follow the RFS check: within 10% of the paper is a match, within 25% a half match.

## What is scored (136 cells)

| table | cells | content |
|---|---|---|
| Table I | 72 | six-month returns of the no-wait and one-day-wait portfolios, committed capital (mean, median, standard deviation, kurtosis, skewness, minimum, maximum, share of negative cohorts), mean on employed capital |
| Table II A | 24 | trigger, pairs traded, round trips, months open, with their standard deviations (no wait) |
| Table II B | 40 | size deciles, share of mixed-size pairs, sector weights, mixed-sector pairs |

Paper values are typed in `src/project/edition1999.py`. The draft's counts of mixed pairs are divided
by its pairs traded to give shares.

## Results (408 cohorts)

| defaults | Table I | Table II A | Table II B | total (of 136) |
|---|---|---|---|---|
| before the same-issuer and near-frozen-quote exclusions | 33.5 | 22.5 | 23.0 | 79.0 |
| shipped (both exclusions on) | 46.5 | 23.5 | 20.0 | 90.0 |

The exclusions raise Table I by 13 points and lower Table II B by 3. In Table II B they move the
top-5 and top-20 sector weights the right way for Utilities (top 5: 0.67 to 0.83, draft 0.81) and the
wrong way for Industrials (top 20: 0.127 to 0.081, draft 0.13) and mixed-sector pairs (top 20: 0.152
to 0.129, draft 0.172). They also push the size decile away from the draft's (top 5: 3.35 to 2.55,
draft 3.1), while that decile matches the RFS's 2.54. The two editions therefore disagree about what
the exclusions should do to the composition rows. See `OPEN_QUESTIONS.md` (Q5).

## Running it

    python scripts/edition_1999.py [--cohorts DIR] [--out PATH]
    make edition-1999

It reads the cohort cache that `03_replicate.py` builds (default
`data/processed/replication/vol_common/cohorts`) and writes
`results/replication/tables/edition_1999.md` with every cell. No WRDS access is needed.
