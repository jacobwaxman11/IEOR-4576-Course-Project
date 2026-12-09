# IEOR 4576: Pairs Trading — Replication and Extension

**Paper.** Gatev, Goetzmann and Rouwenhorst (2006), "Pairs Trading: Performance of a
Relative-Value Arbitrage Rule", *Review of Financial Studies* 19(3), 797-827.

This repository replicates the paper on US equities from CRSP and extends it beyond the paper's
sample. Research logic lives in the importable `src/project/` package, thin scripts run it,
settings live in `configs/config.yaml`, and every reported number is generated from the
repository's own files.

## Team

| Name | UNI | GitHub |
| --- | --- | --- |
| Jared Cohen | `jc6640` | `JaredECohen` |
| Jacob Waxman | `jw4844` | `jacobwaxman11` |
| Eiko Reisz | `er3365` | `Tefryn` |
| Hao Wang | `hw3150` | `hw3150cu` |

These are the project's four human contributors in the public repository.

## Summary

**Replication.** The paper's rule is rebuilt from CRSP with its stated sample, universe and
parameters: pairs are formed on the twelve-month normalized price path, the closest pairs are
traded over the next six months when their prices diverge by two standard deviations, and the
resulting portfolios are compared with every number the paper prints about its results. The
paper's conclusions replicate and its tables partly do. The full check is generated from the
repository's own run:

<!-- generated:score -->
**This run's replication check: 411.0 of 865 weighted cells** (✓ 319, ~ 184, ✗ 362). Source: `eval/score.json`, written by `make benchmark`.
<!-- /generated:score -->

Headline cells from the replication tables:

<!-- generated:replication -->
Gross (S1) replication series; the capital basis is named in each reading.

| Exhibit | Reading | Ours | Source |
| --- | --- | --- | --- |
| Table 1 | top 20, one-day wait, fully invested: mean monthly excess return | 0.89% a month (Newey-West t = 9.29) | `results/replication/tables/table1.csv` |
| Table 2 Panel A | top 20: pairs traded per trading period | 19.7 | `results/replication/tables/table2_panelA.csv` |
| Table 4 | top 20: five-factor alpha, fully invested, one-day wait | 0.90% a month (t = 8.72) | `results/replication/tables/table4.csv` |
| Table 5 Panel A | top 20: monthly serial correlation | 0.244 | `results/replication/tables/table5_var.csv` |
| Table 8 | top 20: five-factor alpha before 1989 | 1.11% a month (t = 8.48) | `results/replication/tables/table8_subperiod.csv` |
| Table 8 | top 20: five-factor alpha after 1988 | 0.37% a month (t = 4.46) | `results/replication/tables/table8_subperiod.csv` |
<!-- /generated:replication -->

The table-by-table reading, with the marks generated from the check, is in
[`report/replication/README.md`](report/replication/README.md); the gaps are classified in
[`report/replication/GAPS.md`](report/replication/GAPS.md); each claim is adjudicated, with the
check rows it rests on, in [`report/replication/CLAIMS.md`](report/replication/CLAIMS.md).

**Extension.** The extension asks whether the paper's rule survives beyond its sample and
after the costs a trader actually pays, and whether a better pair selection or ranking
recovers what it loses. E1 applies the paper's frozen rules to 2003-2026; a factor gate then
tests the pairs alpha against the five factors, momentum, reversal and industry momentum.
The cost model nets the spread, commissions and the borrow fee out of every series; E2
compares alternative pair selections and a copula trading rule, E3 replaces the distance
ranking with a learned one, and one master comparison puts every series through the same
gate and the same costs. The short answer is that the paper's profit does not survive out
of sample once costs are charged; the comparison below reports whether a different
selection or ranking rule clears the same bar.

### E1: the paper's rules out of sample

E1 holds the paper's formation, trigger, wait and portfolio rules fixed and runs them on
2003-2026, beside the replication's 1963-2002 series on the same footing. The mean return
shrinks in the new sample and the headline top-20 series loses significance; only the
101-120 band keeps a smaller significant mean. The no-wait rows sit in the same file.

<!-- generated:e1 -->
E1 runs the paper's frozen rules on the new sample; one-day-wait gross (S1) series, mean monthly return with the Newey-West t in parentheses.

| Portfolio | Capital | 1963-07..2002-12 | 2003-01..2026-03 |
| --- | --- | --- | --- |
| top5 | committed | 0.45% (t 6.08) | 0.14% (t 1.83) |
| top20 | committed | 0.56% (t 9.34) | 0.07% (t 1.73) |
| 101-120 | committed | 0.50% (t 9.48) | 0.20% (t 3.57) |
| all | committed | 0.38% (t 6.30) | 0.02% (t 0.37) |
| top5 | employed | 0.72% (t 6.45) | 0.13% (t 0.80) |
| top20 | employed | 0.89% (t 9.29) | 0.01% (t 0.09) |
| 101-120 | employed | 0.76% (t 9.86) | 0.25% (t 3.05) |
| all | employed | 0.63% (t 7.01) | 0.00% (t 0.03) |

Source: `results/extension/e1/tables/table1_side_by_side.csv` (the no-wait rows are in the same file).
<!-- /generated:e1 -->

### Factor gate

The gate regresses the replication's top-20 series on the five factors with momentum and
reversal, then adds industry momentum. The alpha survives every factor set, before and
after 1989, so the paper's conclusion that pairs returns are not explained by conventional
factors holds on our data.

<!-- generated:gate -->
Newey-West alpha of the top-20 S1 (gross of costs, wait one) fully-invested series under each factor set; the t-statistic is in parentheses.

| Factor set | Full sample | Before 1989 | After 1988 |
| --- | --- | --- | --- |
| Table 4 factors, today's archives | 0.89% (t 8.60) | 1.11% (t 8.44) | 0.36% (t 4.26) |
| Table 4 factors, 2005 archives (calibration) | 0.90% (t 8.72) | 1.11% (t 8.48) | 0.37% (t 4.46) |
| FF5 + momentum + reversal | 0.91% (t 8.95) | 1.20% (t 8.58) | 0.39% (t 5.10) |
| FF5 + momentum + reversal + industry momentum | 0.80% (t 7.50) | 1.04% (t 6.54) | 0.39% (t 4.97) |

Source: `results/extension/gate/tables/replication_gate.csv`.
<!-- /generated:gate -->

### Trading costs and break-even

The cost model nets the bid-ask spread, commissions and the borrow fee out of each series
one at a time. The paper's profit does not survive the spread and commissions: the
replication's net mean turns negative, and the break-even spread falls below the paper's
own estimate in the later decades.

<!-- generated:costs -->
Top-20, one-day wait: mean monthly return by cost scenario, with the Newey-West t in parentheses. S1 is gross, S2 adds the bid-ask spread and commissions, S3 also adds the borrow fee; committed and employed are the two capital bases.

| Scenario | Replication 1963-2002 committed | Replication 1963-2002 employed | E1 2003-2026 committed | E1 2003-2026 employed |
| --- | --- | --- | --- | --- |
| S1 | 0.56% (t 9.34) | 0.89% (t 9.29) | 0.07% (t 1.73) | 0.01% (t 0.09) |
| S2 | -0.82% (t -11.43) | -1.68% (t -12.71) | -0.06% (t -1.62) | -0.26% (t -2.51) |
| S3 | -0.83% (t -11.61) | -1.70% (t -12.87) | -0.08% (t -1.98) | -0.28% (t -2.71) |

Source: `results/extension/compare/tables/master.csv`.
<!-- /generated:costs -->

<!-- generated:breakeven -->
Break-even effective spread by decade for the top-20 employed portfolio, in basis points, against the paper's 81 bp.

| Decade | Ours (bp) | Paper (bp) |
| --- | --- | --- |
| 1960s | 70.8 | 81 |
| 1970s | 94.2 | 81 |
| 1980s | 80.9 | 81 |
| 1990s | 36.6 | 81 |
| 2000s | 18.0 | 81 |
| 2010s | 3.0 | 81 |
| 2020s | -16.5 | 81 |

Source: `results/extension/compare/tables/breakeven.csv`.
<!-- /generated:breakeven -->

### E2: refined pair selection

E2 keeps the paper's candidate pool and simulation and changes only the pair selection:
distance, industry, zero crossings, cointegration, and a copula trading rule, plus three rules
added after the test split was first run: correlation-based selection (the paper's exhaustive
matching with formation return correlation in place of distance), the Engle-Granger screen run
in both directions, and the Johansen trace test on the same distance pool. Each rule is fixed in
the config, so the five pre-test rules are primary locked-test evidence while the three added
later (flagged `added_after_test` in `results/extension/e2/tables/configs_tried.csv`) are
reported as post-test diagnostics. Of the five rules first run, zero crossings has the largest gross mean on both splits,
but net of S3 costs its test-split mean is not significantly different from zero; each of those
five has a negative test-split net S3 alpha under the decision rule's factor gate, and the
copula rule's is the most negative. Among the three post-test diagnostics, correlation earns a
positive point estimate on test that still falls short of the factor gate, and none of the three
clears the decision rule. `results/extension/e2/tables/cointegration_agreement.csv`
reports how often the three cointegration screens keep the same pairs.

<!-- generated:e2 -->
Top-20, one-day wait. The validate split (1996-2002) S1 mean is shown for reference: E2's rules are fixed in the config, so none is chosen on it; the five pre-test rules are primary locked-test evidence, whereas correlation, two-way Engle-Granger and Johansen were added after the test split was first run and are reported as post-test diagnostics (flagged `added_after_test` in `results/extension/e2/tables/configs_tried.csv`). The test split (2003-2026) reports S1 and S3 on both capital bases, and the test-split ff5_ind gate alpha and Newey-West t on the S3 employed series. S1 is gross; S3 is net of the spread, commissions and the borrow fee. Newey-West t in parentheses on the means.

| Method | Validate S1 committed | Validate S1 employed | Test S1 committed | Test S1 employed | Test S3 committed | Test S3 employed | Test S3 ff5_ind alpha (employed) | t |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| distance | 0.21% (t 4.07) | 0.31% (t 3.55) | 0.07% (t 1.73) | 0.01% (t 0.09) | -0.08% (t -1.98) | -0.28% (t -2.71) | -0.20% | -2.89 |
| industry | 0.19% (t 2.52) | 0.29% (t 2.65) | 0.11% (t 2.51) | 0.08% (t 0.66) | -0.03% (t -0.75) | -0.20% (t -1.58) | -0.14% | -1.50 |
| zero_crossings | 0.74% (t 6.18) | 0.96% (t 5.81) | 0.30% (t 4.40) | 0.39% (t 4.08) | 0.02% (t 0.34) | -0.10% (t -1.03) | -0.08% | -0.92 |
| cointegration | 0.32% (t 4.69) | 0.43% (t 4.42) | 0.10% (t 2.24) | 0.13% (t 1.57) | -0.05% (t -1.21) | -0.16% (t -1.86) | -0.13% | -1.33 |
| copula | 0.15% (t 2.46) | 0.20% (t 2.00) | 0.03% (t 1.03) | -0.00% (t -0.03) | -0.11% (t -3.16) | -0.25% (t -4.38) | -0.25% | -4.63 |
| correlation (post-test) | 0.29% (t 2.47) | 0.47% (t 1.45) | 0.19% (t 3.44) | 0.32% (t 2.59) | 0.12% (t 2.25) | 0.15% (t 1.26) | 0.15% | 1.30 |
| cointegration_two_way (post-test) | 0.35% (t 5.19) | 0.44% (t 4.95) | 0.10% (t 2.17) | 0.18% (t 2.22) | -0.06% (t -1.29) | -0.12% (t -1.51) | -0.09% | -0.87 |
| johansen (post-test) | 0.31% (t 4.47) | 0.42% (t 4.68) | 0.13% (t 2.96) | 0.08% (t 0.61) | -0.03% (t -0.62) | -0.24% (t -1.74) | -0.17% | -1.87 |

Source: `results/extension/e2/tables/configs_tried.csv` and `results/extension/compare/tables/master.csv`.
<!-- /generated:e2 -->

### E3: machine-learning pair ranking

E3 keeps the candidate pairs and replaces only the ranking: a model trained on
formation-window features scores the candidates, and the top twenty by score are traded.
The chosen configuration is read from the selection file, never written into the README;
the block below reports its test-split comparison with distance. The choice moves between
data vintages: different authorized acquisitions of the source data can choose
different configurations on the same validate split, and the block prints this run's margin
over the next-best configuration. On the locked test the learned ranking earns more than distance before costs (the block below
reports whether its net S3 difference from distance excludes zero on this run's data vintage),
while its own absolute net S3 return and factor-gate alpha remain indistinguishable from zero
and its rank IC stays close to zero.

<!-- generated:e3 -->
E3's chosen configuration, read from `results/extension/e3/tables/selection.json`: model `elastic_net`, configuration `elastic_net__01`; per-model selections: elastic_net `elastic_net__01`, logit `logit__00`, random_forest `random_forest__01`, lightgbm `lightgbm__01`, mlp `mlp__00`.
On the validate split, the chosen configuration's top-20 net S3 Sharpe exceeds the best other configuration's by 0.017.

Test-split (2003-2026) difference from the distance baseline, top-20 one-day wait: mean monthly difference, Newey-West t and the stationary-bootstrap 95% interval, gross and net S3 on both capital bases.

| Scenario | Capital | Mean difference | NW t | Bootstrap 95% interval |
| --- | --- | --- | --- | --- |
| gross | committed | 0.20% | 2.92 | [0.07%, 0.34%] |
| gross | employed | 0.33% | 3.01 | [0.14%, 0.55%] |
| net_s3 | committed | 0.14% | 2.27 | [0.02%, 0.27%] |
| net_s3 | employed | 0.26% | 2.37 | [0.07%, 0.49%] |

Test-split (2003-2026) absolute net S3 means, top-20 one-day wait, with the Newey-West t in parentheses: the distance baseline against E3's chosen configuration.

| Strategy | Committed | Employed |
| --- | --- | --- |
| distance | -0.08% (t -1.98) | -0.28% (t -2.71) |
| E3 `elastic_net__01` | 0.06% (t 1.17) | -0.01% (t -0.18) |

Test-split (2003-2026) rank IC of E3's chosen configuration: the mean Spearman correlation between predicted and realised pair return across cohorts, with the Newey-West t, the cohort count and the share of cohorts with a positive IC.

| Mean rank IC | NW t | Cohorts | Hit rate |
| --- | --- | --- | --- |
| 0.0097 | 1.29 | 279 | 0.556 |

Source: `results/extension/e3/tables/selection.json`, `results/extension/e3/tables/validate_scores.csv`, `results/extension/e3/tables/difference_vs_distance.csv`, `results/extension/e3/tables/summary_by_split.csv` and `results/extension/e3/tables/rank_ic.csv`.
<!-- /generated:e3 -->

### E4: stability-monitoring exit rule

E4 keeps the paper's distance pairs and its standard entry trigger, adding a causal trailing
monitor that closes and suspends any pair whose formation relationship breaks during the
trading window. Four daily signals track return-correlation decay, spread-change volatility
spikes, loss of mean reversion, and market-beta drift; a pair is flagged once enough signals
breach on consecutive trading days. None of the four signals is permanently active, and the
trailing half-life signal (loss of mean reversion) is the primary co-trigger on nearly every
confirmed flag. Window length, breach count and confirmation streak are scored on the train
split alongside the unmonitored distance null rule (`monitor_off` in
`results/extension/e4/tables/configs_tried.csv`): every active monitor scores below unmonitored
distance on train and validate, so the top active rule on train is evaluated on the test split
strictly as a diagnostic. Trade-level accounting counts both early unstable exits and subsequent
baseline trades that locked pairs never open, showing that E4 gives up total trade payoff while
shrinking the employed-capital denominator.

<!-- generated:e4 -->
On the train split (1963-1995), every active monitor configuration in `results/extension/e4/tables/configs_tried.csv` scores below unmonitored `distance` (train S1 committed 0.64% for `monitor_off` vs 0.60% for top active rule `w60_k2_c5`, trailing window 60 days, at least 2 of four signals on 5 consecutive days), so train selects `monitor_off` (`results/extension/e4/tables/selection.json`); `w60_k2_c5` is evaluated on the test split as a diagnostic against E2's `distance` baseline:

| Series | Validate S1 committed | Validate S1 employed | Test S1 committed | Test S1 employed | Test S3 committed | Test S3 employed | Test S3 ff5_ind alpha (employed) | t |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| distance | 0.21% (t 4.07) | 0.31% (t 3.55) | 0.07% (t 1.73) | 0.01% (t 0.09) | -0.08% (t -1.98) | -0.28% (t -2.71) | -0.20% | -2.89 |
| E4 `w60_k2_c5` (diagnostic) | 0.18% (t 3.61) | 0.29% (t 3.26) | 0.05% (t 1.50) | 0.06% (t 0.93) | -0.08% (t -2.40) | -0.23% (t -3.40) | -0.20% | -3.23 |

Test-split (2003-2026) top-20 wait-one trade accounting ($1-per-leg payoff units): early `unstable` exits plus subsequent baseline trades that locked pairs never open.

| Trades | Unstable closes | Share unstable | Losses avoided ($) | Gains given up ($) | Early-exit diff ($) | Suspended trades | Suspended baseline payoff ($) | E4 minus baseline ($) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 8853 | 481 | 5.43% | 21.86 | 24.20 | -2.34 | 221 | 2.69 | -5.03 |

Source: `results/extension/e4/tables/configs_tried.csv`, `results/extension/e4/tables/selection.json`, `results/extension/e4/tables/unstable_trades.csv` and `results/extension/compare/tables/master.csv`.
<!-- /generated:e4 -->

### E5: regime-based choice of selection method

E5 selects one E2 method at each cohort's formation end using past information only. Trailing
twelve-month market volatility (above or below the expanding historical median) and trailing
twelve-month market return (up or down) partition cohorts into four market regimes. Within each
regime, E5 picks the E2 method with the highest mean committed top-20 return across past cohorts
in that regime whose trading windows have already finished, falling back to distance until
enough completed cohorts accumulate, and aggregates the chosen cohort returns without running
any new trading simulation. Although the switching rule itself never reads post-formation
returns, E5 was designed after E2's test-split results were already reported and draws from all
eight E2 rules (including the post-test additions), so
`results/extension/e5/tables/configs_tried.csv` flags it `added_after_test`.

<!-- generated:e5 -->
Top-20, one-day wait: `regime_choice` against E2's `distance` baseline and the highest-mean fixed E2 method on the test split (`zero_crossings`). E5's rule uses completed past cohorts only, but was added after E2's test results were reported and draws from all eight E2 rules including the three post-test additions (`results/extension/e5/tables/configs_tried.csv` flags `added_after_test`).

| Series | Validate S1 committed | Validate S1 employed | Test S1 committed | Test S1 employed | Test S3 committed | Test S3 employed | Test S3 ff5_ind alpha (employed) | t |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| distance | 0.21% (t 4.07) | 0.31% (t 3.55) | 0.07% (t 1.73) | 0.01% (t 0.09) | -0.08% (t -1.98) | -0.28% (t -2.71) | -0.20% | -2.89 |
| E2 `zero_crossings` | 0.74% (t 6.18) | 0.96% (t 5.81) | 0.30% (t 4.40) | 0.39% (t 4.08) | 0.02% (t 0.34) | -0.10% (t -1.03) | -0.08% | -0.92 |
| E5 `regime_choice` (post-test) | 0.44% (t 3.33) | 0.61% (t 3.69) | 0.28% (t 4.13) | 0.38% (t 4.01) | 0.02% (t 0.36) | -0.07% (t -0.79) | -0.06% | -0.66 |

Paired test-split gross (S1) difference, `regime_choice` minus `zero_crossings`: -0.01% committed (Newey-West t -0.90), -0.00% employed (Newey-West t -0.05).
Paired test-split net (S3) difference, `regime_choice` minus `zero_crossings`: 0.00% committed (Newey-West t 0.10), 0.02% employed (Newey-West t 0.84).

Test-split (2003-2026) cohort choices by formation-end market regime (most frequent chosen method in each regime):

| Regime | Test cohorts | Most chosen method | Share |
| --- | --- | --- | --- |
| low_vol_up | 143 | zero_crossings | 74.83% |
| low_vol_down | 8 | zero_crossings | 100.00% |
| high_vol_up | 82 | zero_crossings | 100.00% |
| high_vol_down | 46 | zero_crossings | 100.00% |

Source: `results/extension/e5/tables/configs_tried.csv`, `results/extension/e5/tables/choice_frequencies.csv`, `results/extension/e5/tables/comparison_vs_fixed.csv` and `results/extension/compare/tables/master.csv`.
<!-- /generated:e5 -->

### The comparison's answer

The comparison asks the proposal's question directly: does any series clear the factor gate
and the costs together, out of sample? The generated answer below names every out-of-sample
series and its gate alpha.

<!-- generated:answer -->
Out of sample (2003-01..2026-03), the top-20 wait-one net-of-costs (S3) alpha clears the decision rule under the ff5_ind gate (Newey-West t >= 1.96) for none of the primary pre-test series. It fails for e1 (alpha -0.20%/month, t = -2.89), e2 distance (alpha -0.20%/month, t = -2.89), e2 industry (alpha -0.14%/month, t = -1.50), e2 zero_crossings (alpha -0.08%/month, t = -0.92), e2 cointegration (alpha -0.13%/month, t = -1.33), e2 copula (alpha -0.25%/month, t = -4.63), e3 distance (alpha -0.20%/month, t = -2.89), e3 elastic_net__01 (alpha -0.01%/month, t = -0.13). Reported separately as post-test and diagnostic evidence (not counted toward the primary decision rule), none reaches t >= 1.96: e2 correlation [post-test] (alpha 0.15%/month, t = 1.30), e2 cointegration_two_way [post-test] (alpha -0.09%/month, t = -0.87), e2 johansen [post-test] (alpha -0.17%/month, t = -1.87), e4 w60_k2_c5 [diagnostic] (alpha -0.20%/month, t = -3.23), e5 regime_choice [post-test] (alpha -0.06%/month, t = -0.66). For reference, the replication's 1963-2002 net S3 series has alpha -1.57%/month (t = -12.97) under the same gate, so the paper's rule does not clear that bar in sample.

Source: `results/extension/compare/tables/answer.md`.
<!-- /generated:answer -->

### The run's vintage

The shipped score is read from the run's own check. The committed check is the reference
WRDS-API reading the replication pages are built from. A later WRDS or public-factor vintage
can rebuild caches with different values, so its marks can differ. The block prints this run's
score and lists any cell whose mark differs.

<!-- generated:vintage -->
This run scores 411.0 of 865 weighted cells (✓ 319, ~ 184, ✗ 362); the committed check scores 411.0 of 865.

8 cells carry a different mark from the committed check. The marks are check-cell marks, not return estimates, so they carry no capital basis or cost scenario:

| Exhibit | Section | Row | Column | Committed | This run |
| --- | --- | --- | --- | --- | --- |
| Table 9 Panel A (top three size deciles, one-day wait) | table 1 | committed_mean | 101-120 | ~ | ✓ |
| Table 9 Panel A (top three size deciles, one-day wait) | table 1 | committed_mean | top20 | ✓ | ~ |
| Table 9 Panel A (top three size deciles, one-day wait) | table 1 | committed_mean | top5 | ✓ | ~ |
| Table 9 Panel A (top three size deciles, one-day wait) | table 1 | max | 101-120 | ✗ | ~ |
| Table 9 Panel A (top three size deciles, one-day wait) | table 1 | max | all | ✗ | ~ |
| Table 9 Panel A (top three size deciles, one-day wait) | table 1 | mean | top5 | ✓ | ~ |
| Table 9 Panel A (top three size deciles, one-day wait) | table 1 | median | all | ✓ | ~ |
| Table 9 Panel A (top three size deciles, one-day wait) | table 1 | min | top5 | ✗ | ~ |

Source: `eval/score.json`, `results/replication/tables/replication_check.md` and `report/replication/REPLICATION_CHECK.md`.
<!-- /generated:vintage -->

**Capital bases.** Every generated table names its basis. **Employed** (fully invested) is
the paper's headline: it spreads the portfolio across the pairs that are open, and it is the
basis of the paper's own break-even cost estimate. **Committed** divides the same payoffs by
every selected pair, open or not, so it also charges for selected pairs that never open. The
two bases weight months differently, so their averages can rank either way (compare the two
bases in the E1 block).

## Setup

The environment is one locked file, `requirements.lock`: the exact version of every distribution
installed in the reference environment (Python 3.12.3 on Linux) that built the reported results.
The supported Python policy is major.minor: the header records the Python 3.12.3 that froze the
lock, but every Python 3.12.x passes the check (CI runs Python 3.12.16, the reference machine
Python 3.12.3).
### Teammate quick start: clean environment and tests

Use Git, Git LFS, and Python 3.12. CI covers Linux. On macOS, install LightGBM's
runtime first with `brew install libomp`; on Windows, use Windows Subsystem for Linux because the exact dependency set
rejects platform-specific transitive packages. From a fresh checkout:

```sh
git lfs install
git lfs pull --include="data/raw/french/**,data/raw/french_legacy_202412/**,data/raw/french_vintage_2005/**,data/raw/goyal_welch/**"
make setup      # clean .venv from pyproject.toml + requirements.lock, then verify it
make test       # no WRDS account needed; licensed-panel tests skip explicitly
```

Only public-source French and Goyal–Welch inputs are fetched here; CRSP is not
available from Git or LFS. To rebuild every result, configure your own
authorized WRDS account once and then use the single pipeline command:

```sh
.venv/bin/python scripts/wrds_setup.py
make all
```

**Do not run the full pipeline before configuring WRDS.** `make all` includes
`make data`, which downloads licensed CRSP through your account. Never put the
password in `.env`, Git, a notebook, or a command-line argument.

`make setup` recreates `.venv` from an empty directory with `BOOTSTRAP_PYTHON` (default
`python3.12`; `venv --clear`), so no stale distribution survives, installs the project and the
`dev` extra under the lock's constraints, and then runs the environment check. Every other target
runs the project interpreter (`.venv` by default, or `PYTHON=<path>`) and starts with
`make check-env`, which stops before the step and names the interpreter, the differences and
`make setup` when the Python version, a pinned version, an installed distribution the lock does
not list (other than `pip` and the project itself) or an import differs from the lock;
no target falls back to a system Python. `ENV_CHECK=warn make <target>` prints the same report
and continues, the only way to run on a mismatched interpreter.

To move the pins on purpose, build the lock from a fresh environment and commit it with the
reason:

```sh
python3.12 -m venv /tmp/lockenv
/tmp/lockenv/bin/python -m pip install -e ".[dev]"
/tmp/lockenv/bin/python -m pytest tests -q
/tmp/lockenv/bin/python -m pip freeze --exclude-editable > requirements.lock
```

Put the header back (its `# Python:` and `# Platform:` lines say what made it; `make check-env`
reads the Python line), commit `pyproject.toml` and `requirements.lock` together, and say in the
commit why the versions moved. Re-run `make setup` and `make test`. A pin change that moves a
reported number must show the new result and its evidence, never just the new pin.

The lock already pins `xlrd`, which Table 4's Ibbotson block needs to read the Goyal-Welch
workbook; `make check-env` fails if a declared dependency is missing.

**Troubleshooting.** If `make check-env` reports a mismatch, run `make setup`
rather than installing into an existing environment. If a public factor input
is an LFS pointer, rerun the bounded `git lfs pull --include=...` command above.
If WRDS authentication fails, rerun `scripts/wrds_setup.py`; do not work around
it by copying another person's credentials or data. Allow tens of GB of local
storage for licensed panels, caches, and generated outputs.

## Data

The replication reads three sources:

- **CRSP** daily and monthly stock files, exported from WRDS. These are licensed.
- **Kenneth French's Data Library**: the factor files, the five-factor (2x3) files, momentum and
  short-term reversal, the prior-return portfolios and the industry portfolios the extension uses.
- **Goyal-Welch** predictor data, for Table 4's Ibbotson block.

What is committed, and what is not:

- **The current tree contains no CRSP observations and no CRSP LFS pointers.** Every researcher
  uses an authorized WRDS subscription. The durable public records are executable queries, schemas,
  coverage, and hashes.
- The public-source French and Goyal–Welch inputs are available through Git LFS and through the
  source URLs in their manifests. Historical vintages are not interchangeable with current files.
- [`data/README.md`](data/README.md) is the acquisition and troubleshooting guide;
  [`data/raw/crsp/README.md`](data/raw/crsp/README.md) explains the licensed-data boundary.
- `.gitignore` blocks every local CRSP export, WRDS-API pull, processed panel, extension cache,
  derived cost panel, public re-download, and generated result. Do not force-add them.

`make data` runs `scripts/01_get_data.py --source wrds` and then
`scripts/02_build_dataset.py --sic-cache`. Downloads resume by skipping existing files.
`--only` and `--years` on the first script support bounded acquisitions.
Each run writes a local manifest under `data/raw/wrds_api/` without overwriting the committed
reference `data/metadata/wrds_api_manifest.json`. After a complete acquisition, run
`make verify-data` to compare the files on disk with the reference offline. A WRDS table is
compared on its rows, schema size, date bounds, SQL and an order-independent content
fingerprint, never on its file bytes: the server chooses the row order, so two downloads of the
same release differ byte for byte. Public files are compared byte for byte. Any difference must
be reviewed as a new vintage rather than silently accepted.

Acquisition steps with your own WRDS credentials:

1. `.venv/bin/python scripts/wrds_setup.py` — store your own credentials once, outside the
   repository (a password prompt, then `~/.pgpass` with owner-only permissions).
2. `make data` — download every input and clean/merge the analysis panel. WRDS pulls land in
   `data/raw/wrds_api/`; public re-downloads land in `data/raw/public/`; both are ignored.

## Keeping the data elsewhere

`src/project/paths.py` resolves every path to this checkout's own tree, and no path is read
from the environment: `make all` on a fresh clone needs no variable at all. A machine that
keeps the data in a shared tree points this checkout at it with symlinks, which Git ignores:

```sh
ln -s /path/to/shared/data/raw/wrds_api data/raw/wrds_api
ln -s /path/to/shared/data/processed/crsp data/processed/crsp
ln -s /path/to/shared/data/processed/replication data/processed/replication
```

Link only the generated trees this checkout lacks; the public-source archives under `data/raw/`
stay in the checkout. The replication cache root remains a `make` parameter, `REPL` (default
`data/processed/replication`), which the Makefile passes to the extension commands as
`--replication-root`; the interpreter is the `PYTHON` parameter.

## Reproduce

After one-time WRDS setup, one command acquires the inputs and rebuilds everything:

```sh
make all
```

`make all` passes `PYTHON` (the interpreter), `REPL` (the replication cache root) and
`WORKERS` (the cohort-build width, default four, at most six) to every step; set them on
the command line, for example `make all PYTHON=... REPL=... WORKERS=...`. From empty on the
integrated run took 3 h 20 min on four workers with licensed inputs already available locally;
WRDS acquisition adds network-dependent time. E3 took 1 h 53 min, and no single process exceeded
about 2 GB. The times below are approximate reference-run times, not benchmarks on your machine.
It runs, in order:

1. `make data` — acquire authorized WRDS inputs and public sources, then build the processed
   panel; writes `data/raw/wrds_api/`, `data/raw/public/`, and `data/processed/crsp/`: about
   20 min for the reference WRDS acquisition plus panel construction, 2.0 GB peak build RSS.
2. `make replicate` — the whole replication: the primary cohort cache from the processed
   panel, then the four side caches at `$REPL`; writes `results/replication/` and the caches
   under `$REPL`: 21 min, 1.5 GB (primary 2 min, `table9a` 2 min, `table9b` 3 min,
   `table6` 12 min, `delist100` 2 min).
3. `make benchmark` — regenerate the check from the full cohort cache and the four side
   caches, and score it; writes `eval/score.json` and
   `results/replication/tables/replication_check.md`: 1 min, 1.4 GB.
4. `make outputs` — regenerate the replication's tables and figures in
   `results/replication/` and the generated parts of the replication pages from the check:
   8 s, 1.4 GB.
5. `make extension` — build E1, E2 (all eight methods, copula included), costs and the factor
   gate, then E3, E4, E5 and the master comparison; writes `results/extension/` and
   `data/processed/extension/`: 2 h 46 min. E3 takes 1 h 53 min and 1.0 GB; 1 h 17 min of it
   was the walk-forward of the chosen model on one core. The random forest now fits on
   `--threads` cores (default four, at most six; the scores do not depend on it), so that
   step is shorter, and its length still depends on the model the validate split picks. E4
   takes 9 min and 1.2 GB (all eight active grid configurations share a single cohort pass of
   around 15 s before the full-sample run), E5 takes 19 s and 520 MB, and the comparison takes
   44 min and 1.9 GB.
6. `make docs` — refresh the generated blocks of `report/replication/` and `README.md` from
   the results: 1 s, 140 MB.
7. `make deck` — rebuild `report/final_presentation.pptx` and its token audit
   (`results/deck/sources.csv`): 1 s, 160 MB.

`make all` writes every generated table and figure to `results/`; in `report/`
it refreshes the generated blocks and rebuilds the deck. The `vintage` block above prints the score this run reaches and lists any cell whose
mark differs from the committed check. `make test` runs the suite separately: 40 s, 1.5 GB.

**Environment.** Every target begins with `make check-env`, which compares the interpreter with
`requirements.lock` -- the exact installed distribution set, not only the pins -- and writes
`results/environment.json`: the Python version and executable,
`platform.platform()`, the machine, the lock file's digest and every pinned version.
`make benchmark` merges that record into `eval/score.json`, the run's score summary, so a
reported run carries the environment it ran under; two teammates compare their `environment`
blocks to show they replicated on the same packages. The metadata is git-ignored and written
again by each run.

## Results map

| Script / command | Output files | Exhibit |
| --- | --- | --- |
| `make data` (`scripts/01_get_data.py --source wrds` then `scripts/02_build_dataset.py --sic-cache`) | `data/raw/wrds_api/`, `data/raw/public/`, `data/processed/crsp/` | authorized/public acquisition and the processed panel |
| `make replicate` (`scripts/03_replicate.py --steps tables`, then `make table9a table9b table6 delist100`) | the five caches under `$REPL`: `vol_common`, `vol_common_top3`, `vol_common_recalls_r1`, `vol_common_t6_book`, `vol_common_delist100` | the cohort caches every table reads |
| `make benchmark` (`scripts/03_replicate.py --steps tables,table3,figure1,check` then `scripts/replication_score.py`) | `eval/score.json`, `results/replication/tables/replication_check.md` (the committed `report/replication/REPLICATION_CHECK.md` is not rewritten) | the cell-by-cell check and its score |
| `python scripts/03_replicate.py --steps tables,table3,figure1` (also run inside `make benchmark` and `make outputs`) | `results/replication/tables/*.csv`, `results/replication/tables/monthly_returns.parquet`, `results/replication/figures/figure1.png`, `results/replication/figures/figure1.json` | Tables 1-5, 7 and 8; Figure 1 |
| `python scripts/replication_figures.py` | `results/replication/figures/figure2.png`, `results/replication/figures/figure3.png`, `results/replication/figures/figure4.png`, `results/replication/figures/figure4_rolling.csv` | Figures 2-4 |
| `make table6` then `python scripts/claims/table6_random_pairs.py --mode report --out-root data/processed/replication/vol_common_t6_book --committed-capital book-share` | `report/replication/claims/TABLE6.md`, `report/replication/claims/TABLE6.csv` | Table 6 |
| `python scripts/claims/table7.py --report report/replication/claims/TABLE7_REGRESSIONS.md --csv report/replication/claims/table7_regressions.csv` | `report/replication/claims/TABLE7_REGRESSIONS.md`, `report/replication/claims/table7_regressions.csv`, `results/replication/tables/table7.csv` | Table 7 |
| `make table9a` then `python scripts/claims/table9a.py --screened data/processed/replication/vol_common_top3_out --baseline results/replication --screened-cache data/processed/replication/vol_common_top3 --baseline-cache data/processed/replication/vol_common` | `report/replication/claims/TABLE9A.csv`, `report/replication/claims/TABLE9A_cohorts.csv`, `report/replication/claims/TABLE9A.md` | Table 9 Panel A |
| `make table9b` | `report/replication/claims/TABLE9B.md`, `report/replication/claims/table9b_results.csv` | Table 9 Panel B |
| `python scripts/docs_sync.py --outputs` (also run by `make outputs`) | the generated stamps in `report/replication/README.md` and `report/replication/COVERAGE.md` | every replication exhibit, as generated |
| `python scripts/04_extend.py e1` | `results/extension/e1/tables/*.csv`, `results/extension/e1/tables/monthly_returns.parquet`, `results/extension/e1/figures/*.png` | E1: the paper's frozen rules on 2003-2026 |
| `python scripts/04_extend.py compare --build` (its gate step, one table per series) | `results/extension/gate/tables/replication_gate.csv`, `results/extension/gate/tables/replication_gate.md`, `results/extension/gate/figures/replication_rolling_alpha.png` | the FF5 and industry-momentum factor gate |
| `python scripts/04_extend.py costs --cohorts-root <cache> --start <YYYY-MM> --end <YYYY-MM> --label <label>` | `results/extension/costs/tables/<label>_scenarios.csv`, `results/extension/costs/tables/<label>_scenarios.md`, `results/extension/costs/tables/<label>_monthly_returns.parquet`, `results/extension/costs/tables/<label>_cohort_returns.csv`, `results/extension/costs/tables/<label>_breakeven_by_decade.csv`, `results/extension/costs/tables/<label>_spread_sources.csv`, `results/extension/costs/tables/<label>_stress.csv`, `results/extension/costs/tables/<label>_summary.json`, `results/extension/costs/figures/<label>_gross_vs_net.png` | the S0-S3 cost scenarios and the break-even spread |
| `python scripts/04_extend.py e2 [--methods distance,industry,zero_crossings,cointegration,copula,correlation,cointegration_two_way,johansen]` | `results/extension/e2/tables/monthly_returns.parquet`, `results/extension/e2/tables/summary_by_split.csv`, `results/extension/e2/tables/difference_vs_distance.csv`, `results/extension/e2/tables/configs_tried.csv`, `results/extension/e2/tables/cointegration_agreement.csv`, `results/extension/e2/figures/cumulative_top20.png` | E2's pair-selection and trading rules, gross and net, and the agreement of the three cointegration screens |
| `python scripts/04_extend.py e3 [--stage ...]` | `results/extension/e3/tables/monthly_returns.parquet`, `results/extension/e3/tables/monthly_returns_net_s3.parquet`, `results/extension/e3/tables/selection.json`, `results/extension/e3/tables/validate_scores.csv`, `results/extension/e3/tables/summary_by_split.csv`, `results/extension/e3/tables/rank_ic.csv`, `results/extension/e3/tables/difference_vs_distance.csv`, `results/extension/e3/tables/turnover.csv`, `results/extension/e3/tables/dsr.csv`, `results/extension/e3/tables/cv_scores.csv`, `results/extension/e3/tables/configs_tried.csv`, `results/extension/e3/tables/feature_importance.csv`, `results/extension/e3/tables/distance_equivalence.csv`, `results/extension/e3/figures/cumulative_top20.png`, `results/extension/e3/figures/cumulative_top20_validate.png`, `results/extension/e3/figures/cumulative_top20_net_s3.png`, `results/extension/e3/figures/feature_importance.png` | E3's learned ranking against distance |
| `python scripts/04_extend.py e4 [--workers N]` | `results/extension/e4/tables/monthly_returns.parquet`, `results/extension/e4/tables/selection.json`, `results/extension/e4/tables/configs_tried.csv`, `results/extension/e4/tables/summary_by_split.csv`, `results/extension/e4/tables/difference_vs_distance.csv`, `results/extension/e4/tables/unstable_trades.csv`, `results/extension/e4/figures/cumulative_top20.png` | E4's stability-monitoring exit rule against distance |
| `python scripts/04_extend.py e5` | `results/extension/e5/tables/monthly_returns.parquet`, `results/extension/e5/tables/configs_tried.csv`, `results/extension/e5/tables/cohort_choices.csv`, `results/extension/e5/tables/choice_frequencies.csv`, `results/extension/e5/tables/performance_by_regime.csv`, `results/extension/e5/tables/comparison_vs_fixed.csv`, `results/extension/e5/figures/cumulative_top20.png` | E5's regime-based choice of selection method |
| `python scripts/04_extend.py compare --build` | `results/extension/compare/tables/master.csv`, `results/extension/compare/tables/master.md`, `results/extension/compare/tables/answer.md`, `results/extension/compare/tables/identity.csv`, `results/extension/compare/tables/distance_agreement.csv`, `results/extension/compare/tables/s3_cross_check.csv`, `results/extension/compare/tables/breakeven.csv`, `results/extension/compare/figures/cumulative_top20_gross_vs_net.png`, `results/extension/compare/figures/e2_test_cumulative_net_s3.png`, `results/extension/compare/figures/breakeven_by_decade.png` | the master comparison, the answer and the break-even table |
| `python scripts/docs_sync.py --readme` | `README.md`'s `<!-- generated:... -->` blocks | every number on this page, from the files above |
| `python report/build_final_deck.py` | `report/final_presentation.pptx`, `results/deck/sources.csv` | the final presentation |

## Repository structure

```text
IEOR-4576-Course-Project/
├── README.md
├── pyproject.toml
├── Makefile
├── configs/
│   └── config.yaml
├── data/
│   ├── raw/                 # public-source LFS inputs; CRSP/WRDS pulls stay git-ignored
│   ├── interim/
│   └── processed/
├── src/
│   └── project/
│       ├── paths.py, data.py, features.py, models.py
│       ├── evaluation.py, factors.py, plotting.py
│       └── extension/       # frozen.py (E1), gate.py, costs.py, compare.py,
│                            # selection.py (E2), copula.py, ml.py and
│                            # ml_features.py (E3), stability.py (E4),
│                            # regime.py (E5), runner.py
├── scripts/
│   ├── 01_get_data.py, 02_build_dataset.py
│   ├── 03_replicate.py, replication_figures.py, replication_score.py
│   ├── 04_extend.py
│   ├── docs_sync.py
│   └── claims/              # Table 6, 7, 9A and 9B reports
├── notebooks/
├── results/
│   ├── replication/
│   │   ├── tables/          # git-ignored, rebuilt by make all
│   │   └── figures/
│   └── extension/
│       └── <experiment>/
│           ├── tables/
│           └── figures/
├── tests/
└── report/
    ├── replication/         # check, claims and gaps
    ├── build_final_deck.py  # renders the deck from its source
    ├── final_deck.md        # the deck's source
    └── final_presentation.pptx
```

Empty directories contain `.gitkeep` so they appear in Git checkouts. The project folder is the
repository root; there is no extra nested project folder.

## Replication details

**Thesis.** Gatev, Goetzmann and Rouwenhorst find that a simple pairs-trading rule earns large,
significant excess returns that transaction costs, conventional risk factors and short-term
reversal do not explain, and they link the profits to a latent common factor that weakened after
1988. Rebuilt from CRSP with the paper's stated rules, **the paper's conclusions replicate but its
tables only partly do**. The score above is the shipped reading; every reading that scores higher
is measured and not adopted, with the comparison in the notes below. The misses fall into named
classes (the census in [`GAPS.md`](report/replication/GAPS.md)), traced to data and to methods the
paper leaves underspecified — above all a reversal factor its description does not pin down.

- **Start here:** [`report/replication/README.md`](report/replication/README.md), which has the
  thesis, every table and figure against the paper (marks generated from the check), and the map
  of the replication folder's pages.
- **Generated tables and Figures 1-4:** [`results/replication/`](results/replication/), written by
  `make all` (it is not in git); cell by cell in
  [`REPLICATION_CHECK.md`](report/replication/REPLICATION_CHECK.md).
- **Score history and counting rule:**
  [`SCORE_LOG.md`](report/replication/SCORE_LOG.md).
- **Systematic risk (Tables 4 and 8).** With French's short-term reversal factor, the paper's
  conclusion replicates: pairs returns load little on the market, size, value, momentum and
  reversal factors, and keep a significant Newey-West alpha before 1989 and after 1988, smaller in
  the second period. Cell-level agreement is poor, because the paper's own reversal factor is
  unidentified before 1989 and most post-1988 coefficients are statistically zero, with our
  post-1988 all-pairs portfolio off by an era split in the stock universe. Details:
  [`GAPS.md`](report/replication/GAPS.md) (the census and the paper's own arithmetic).
- **Every claim, with evidence.** [`CLAIMS.md`](report/replication/CLAIMS.md) lists each
  substantive claim of the abstract, the results sections and the conclusion, with a
  claims-to-cells map and a verdict that cites the check rows it rests on, including the Table 7
  long/short result.
- **What the paper's own numbers imply.** What the printed statistics imply about the unnamed
  reversal factor is set out in [`GAPS.md`](report/replication/GAPS.md), with the machine records
  in [`analysis/`](report/replication/analysis/).
- **Open gaps** are tracked in [`GAPS.md`](report/replication/GAPS.md), with the dated experiment
  rounds in [`archive/`](report/replication/archive/).
