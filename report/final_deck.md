# Final deck: replicating and extending Gatev, Goetzmann & Rouwenhorst

Source for `report/final_presentation.pptx`, built by `report/build_final_deck.py`.

Mini-language, the same as `report/proposal_trading_simulation.md`: `##` opens a slide,
`>` is the takeaway, `###` opens a card, `-` is a bullet, a `|` row is a table, and an
indented line is a speaker note. `![caption](path)` places a figure that already exists in
`report/replication/outputs/figures/` or `results/**/figures/`; the builder never plots.

Every number is a token `{{key}}` or `{{key|fmt}}`, resolved by the registry in
`report/build_final_deck.py` from a file under `results/`, `report/replication/outputs/`,
`scripts/paper_cells.json`, `eval/score.json` or `configs/config.yaml`. The builder fails on
an unknown token; `--draft` prints a red `MISSING:<key>` instead. The audit trail is
`results/deck/sources.csv`.

A slide carrying an `<!-- planned: ... -->` block is a skeleton: the builder holds it back
from the main deck until its result files exist and renders it only with `--draft`. The block
names the planned layout and the token keys the finished slide will use.

## Title

- Replicating and Extending a Relative-Value Arbitrage Rule
- Gatev, Goetzmann & Rouwenhorst, pairs trading on U.S. equities
- [Name 1] ([UNI 1])
- [Name 2] ([UNI 2])
- [Name 3] ([UNI 3])
- [Name 4] ([UNI 4])

  Open with the paper and the team, then say what the audience will see: the paper's question
  and method, our replication against its headline exhibits, the gaps and their causes, and the
  extension that follows from them. Every number on every slide is generated from the repository
  by report/build_final_deck.py, and results/deck/sources.csv records the file and selector behind
  each one. The team fills in the name and UNI placeholders; no name is written here.

## The paper: a relative-value arbitrage rule

> Near-substitute stocks that drift apart should converge again; the paper asks whether trading that convergence earns excess returns.

### Question

- Do temporary divergences between historically similar stocks create a profitable relative-value arbitrage?
- Is the profit explained by known risk factors, or is it compensation for an unidentified common factor?

### Method

- Form pairs over {{cfg.formation_months}} months on normalized total-return prices, keeping the closest matches
- Trade the next {{cfg.trading_months}} months, opening when the pair diverges by {{cfg.entry_sigma|num0}}σ
- Rank by distance and hold the top 5, top 20 and the 101–120 band, plus all pairs
- Close at the next crossing, at the end of the trading window, or on delisting

### Main finding

- Top-20 pairs earn {{paper.t1.top20.w1.employed.mean|pct2}} a month on employed capital in the paper, with a Newey–West t of {{paper.t1.top20.w1.employed.t|num2}}
- Our replication earns {{rep.t1.top20.w1.employed.mean|pct2}} on the same footing, and {{rep.t1.top20.w1.committed.mean|pct2}} on committed capital against the paper's {{paper.t1.top20.w1.committed.mean|pct2}}
- The paper reports U.S. equities over {{cfg.replication_start_year}}–{{cfg.replication_end_year}}; the profits fall after the break the paper documents

  The paper's engine is mechanical: a {{cfg.formation_months}}-month formation window, a {{cfg.trading_months}}-month trading window
  that starts out of sample, a {{cfg.entry_sigma|num0}}-standard-deviation entry band and a nearest-neighbour match.
  Nothing is fitted, which is why a replication is meaningful. Say that the headline number is
  the top-20 portfolio on employed capital, and that committed capital is the conservative book
  because it charges for selected pairs that never open. Numbers: configs/config.yaml for the
  horizons and the entry band; scripts/paper_cells.json for Table 1 Panel B; and
  results/replication/tables/table1.csv for ours.

## Replication headline: Table 1

> The level and significance of the pairs portfolios replicate; each cell reads our number against the paper's.

| Mean monthly excess return, ours / paper | Top 5 | Top 20 | 101–120 | All |
|---|---|---|---|---|
| Wait 0, employed | {{rep.t1.top5.w0.employed.mean|pct2}} / {{paper.t1.top5.w0.employed.mean|pct2}} | {{rep.t1.top20.w0.employed.mean|pct2}} / {{paper.t1.top20.w0.employed.mean|pct2}} | {{rep.t1.101-120.w0.employed.mean|pct2}} / {{paper.t1.101-120.w0.employed.mean|pct2}} | {{rep.t1.all.w0.employed.mean|pct2}} / {{paper.t1.all.w0.employed.mean|pct2}} |
| Wait 0, committed | {{rep.t1.top5.w0.committed.mean|pct2}} / {{paper.t1.top5.w0.committed.mean|pct2}} | {{rep.t1.top20.w0.committed.mean|pct2}} / {{paper.t1.top20.w0.committed.mean|pct2}} | {{rep.t1.101-120.w0.committed.mean|pct2}} / {{paper.t1.101-120.w0.committed.mean|pct2}} | {{rep.t1.all.w0.committed.mean|pct2}} / {{paper.t1.all.w0.committed.mean|pct2}} |
| Wait 1, employed | {{rep.t1.top5.w1.employed.mean|pct2}} / {{paper.t1.top5.w1.employed.mean|pct2}} | {{rep.t1.top20.w1.employed.mean|pct2}} / {{paper.t1.top20.w1.employed.mean|pct2}} | {{rep.t1.101-120.w1.employed.mean|pct2}} / {{paper.t1.101-120.w1.employed.mean|pct2}} | {{rep.t1.all.w1.employed.mean|pct2}} / {{paper.t1.all.w1.employed.mean|pct2}} |
| Wait 1, committed | {{rep.t1.top5.w1.committed.mean|pct2}} / {{paper.t1.top5.w1.committed.mean|pct2}} | {{rep.t1.top20.w1.committed.mean|pct2}} / {{paper.t1.top20.w1.committed.mean|pct2}} | {{rep.t1.101-120.w1.committed.mean|pct2}} / {{paper.t1.101-120.w1.committed.mean|pct2}} | {{rep.t1.all.w1.committed.mean|pct2}} / {{paper.t1.all.w1.committed.mean|pct2}} |

- The ordering replicates: top 20 is the strongest portfolio, and the 101–120 band is close behind
- Waiting one day removes most of the bid–ask bounce, and committed capital is uniformly lower
- The gap widens in the "all" column, where loosely matched pairs are the most sensitive to the data vintage

  Walk one row at a time and point at the ordering rather than reading every cell: the top-20
  portfolio is the strongest, waiting a day removes the bounce, and committed capital is the
  conservative book. The residual gap is largest for all pairs, which is where the paper's stock
  population and ours differ most. Numbers: results/replication/tables/table1.csv, rows mean and
  committed_mean in Panels A and B; scripts/paper_cells.json, Table 1 Panels A and B.

## Replication: risk and the factor gate

> Alpha survives the five-factor regression in every portfolio, and the common component is weaker than the paper's, especially after the break the paper documents.

| Five-factor alpha, ours / paper | Top 5 | Top 20 | 101–120 | All |
|---|---|---|---|---|
| Alpha, % per month | {{rep.t4.top5.alpha|pct2}} / {{paper.t4.top5.alpha|pct2}} | {{rep.t4.top20.alpha|pct2}} / {{paper.t4.top20.alpha|pct2}} | {{rep.t4.101-120.alpha|pct2}} / {{paper.t4.101-120.alpha|pct2}} | {{rep.t4.all.alpha|pct2}} / {{paper.t4.all.alpha|pct2}} |
| Newey–West t | {{rep.t4.top5.t_alpha|num2}} / {{paper.t4.top5.t_alpha|num2}} | {{rep.t4.top20.t_alpha|num2}} / {{paper.t4.top20.t_alpha|num2}} | {{rep.t4.101-120.t_alpha|num2}} / {{paper.t4.101-120.t_alpha|num2}} | {{rep.t4.all.t_alpha|num2}} / {{paper.t4.all.t_alpha|num2}} |

- Figure 4: top 20 against the band after the top 100, raw and residual correlations
- Raw correlation, before {{paper.fig4.pre_year|num0}}: {{rep.fig4.raw.pre|num2}} against the paper's {{paper.fig4.raw.pre|num2}}
- Raw correlation, after {{paper.fig4.post_year|num0}}: {{rep.fig4.raw.post|num2}} against the paper's {{paper.fig4.raw.post|num2}}
- Residual correlation, before {{paper.fig4.pre_year|num0}}: {{rep.fig4.resid.pre|num2}} against the paper's {{paper.fig4.resid.pre|num2}}
- Residual correlation, after {{paper.fig4.post_year|num0}}: {{rep.fig4.resid.post|num2}} against the paper's {{paper.fig4.resid.post|num2}}

![Figure 4: rolling correlation of the top 20 with the 101–120 band, ours against the paper's](report/replication/outputs/figures/figure4.png)

  The factor gate is the paper's own test: a five-factor alpha that stays significant means the
  profit is not just market, size, value, momentum or reversal. Our alpha does stay significant,
  though the level differs because the reversal factor is our reading of an unpublished series.
  Figure 4 carries the paper's common-factor argument: two disjoint portfolios move together, and
  the comovement fades after the break, which is what a dormant common factor looks like. Numbers:
  results/replication/tables/table4.csv, rows intercept and t_intercept;
  results/replication/tables/figure4.csv, the raw and residual correlation rows; and
  scripts/paper_cells.json for Table 4 and Figure 4.

## Gaps explained

> The replication earns {{score.value}} of {{score.cells}} scored cells; the misses cluster in the reversal factor, the shape of a few extreme months, and the paper's own arithmetic.

| Cause of the miss | Cells | Points |
|---|---|---|
| F: level, dispersion, composition | {{gaps.F.cells}} | {{gaps.F.points|num1}} |
| D: skewness, kurtosis and extremes | {{gaps.D.cells}} | {{gaps.D.points|num1}} |
| C: the reversal factor | {{gaps.C.cells}} | {{gaps.C.points|num1}} |
| A: paper-side arithmetic | {{gaps.A.cells}} | {{gaps.A.points|num1}} |
| G: the Ibbotson block | {{gaps.G.cells}} | {{gaps.G.points|num1}} |
| B: editions disagree | {{gaps.B.cells}} | {{gaps.B.points|num1}} |
| E: the late period | {{gaps.E.cells}} | {{gaps.E.points|num1}} |
| H: persistence | {{gaps.H.cells}} | {{gaps.H.points|num1}} |
| I: the random-pair bootstrap | {{gaps.I.cells}} | {{gaps.I.points|num1}} |

- The level block passes: {{score.full}} cells are within tolerance, {{score.half}} are partial and {{score.miss}} miss
- Table 1 earns {{readme.t1.points}} of its cells and Table 4's regressions earn {{readme.t4.points}}
- The reversal factor is the largest loss: the paper prints neither its series nor its construction, so we use the reading its own Table 8 arithmetic implies
- The tail-shape cells are a population problem: a handful of early Nasdaq quotes and a few months drive the skewness and kurtosis gaps

  This is the honest slide, so give it time. The score is not a grade on the engine: the level,
  dispersion and composition block passes, and most of the loss sits in named blocks.
  The reversal factor is unidentified in the paper, which prints neither the series nor its
  construction; we use the losers-only reading its own Table 8 arithmetic implies. The tail-shape
  block is a stock-population problem, not a parameter to tune. Numbers: eval/score.json for the
  score and the mark counts; the class table in report/replication/GAPS.md; and
  report/replication/README.md's exhibit table for the per-table points.

## Extension E1: the frozen rules on new data

> The paper's exact rules, unchanged, on {{cfg.extension_start_year}}–{{cfg.extension_end_year}}: does the alpha survive out of sample?

- Run the paper's rules with no tuning on {{cfg.extension_start_year}}–{{cfg.extension_end_year}}
- Top 20 on employed capital earns {{ext.e1.top20.p2003_2026.mean|pct2}} a month, with a Newey–West t of {{ext.e1.top20.p2003_2026.t|num2}}
- The same book earned {{ext.e1.top20.p1989_2002.mean|pct2}} in the paper's last subperiod
- Compare the full path against the replication on the same footing: wait 1, committed and employed

<!-- planned: E1 frozen rules, extension window.
Layout: three cards across the slide (period returns; factor gate; replication comparison) plus a
small table of the four subperiods and the rolling correlation line.
Tokens: ext.e1.top20.p2003_2026.mean, ext.e1.top20.p2003_2026.t,
ext.e1.top20.p1989_2002.mean, ext.e1.top20.p2010_2026.mean,
ext.e1.top20.p2003_2009.mean, rep.t1.top20.w1.employed.mean.
Figure: results/extension/e1_frozen/figures/rolling_correlation.png.
-->

  Skeleton only: the extension has not been run in this checkout, so the numbers are held back
  and the draft marks them missing. The design is the paper's own out-of-sample logic repeated at
  a larger scale: rules frozen in the paper, new data, no tuning. Numbers, once merged:
  results/extension/e1_frozen/tables/monthly_returns.parquet and the replication's own table1.csv
  for the comparison.

## Extension: costs S0–S3 and the break-even spread

> Add one friction at a time, then ask what effective spread would erase the gross profit.

- S0 trades at the close on the signal day; S1 waits one day; S2 adds spread and commissions; S3 adds the short-leg borrow fee
- Top 20 on employed capital earns {{ext.costs.s0.mean|pct2}} at S0 and {{ext.costs.s3.mean|pct2}} at S3
- The break-even effective spread is {{ext.costs.breakeven_spread_bp|num1}} basis points per round trip
- The paper's implied cost from the wait-0 minus wait-1 gap is the benchmark to beat

<!-- planned: costs S0-S3 and the break-even spread.
Layout: a four-step scenario ladder across the top, a cost-drag table below it, and one card for
the break-even spread against the paper's inferred value.
Tokens: ext.costs.s0.mean, ext.costs.s1.mean, ext.costs.s2.mean, ext.costs.s3.mean,
ext.costs.breakeven_spread_bp, rep.t1.top20.w0.employed.mean, rep.t1.top20.w1.employed.mean.
Figure: results/extension/costs/figures/cost_drag.png.
-->

  Skeleton only. The ladder is the proposal's design: each step adds exactly one friction so its
  cost can be measured alone, and the break-even spread is the number that makes the gross profit
  disappear. The benchmark is the paper's own inference, the wait-0 minus wait-1 gap divided by
  the round-trip count. Numbers, once merged: results/extension/costs/tables/monthly_returns.parquet
  and results/extension/costs/tables/breakeven.csv.

## Extension E2: refined pair selection

> Does better pair choice restore the profit that distance ranking loses after costs?

- Rank the top candidates by distance, then re-rank within industry, by zero crossings, by cointegration and by a copula
- Top 20 on employed capital: industry {{ext.e2.industry.top20.mean|pct2}}, zero crossings {{ext.e2.zero_crossings.top20.mean|pct2}}
- Cointegration {{ext.e2.cointegration.top20.mean|pct2}}, copula {{ext.e2.copula.top20.mean|pct2}}
- All methods run through the same factor gate and the same cost ladder as the replication

<!-- planned: E2 refined selection.
Layout: a method-comparison table (five methods against the distance baseline) and two cards, one
for the construction of each refinement and one for the factor gate.
Tokens: ext.e2.industry.top20.mean, ext.e2.zero_crossings.top20.mean,
ext.e2.cointegration.top20.mean, ext.e2.copula.top20.mean, ext.e2.distance.top20.mean,
ext.e2.industry.top20.t, ext.e2.copula.top20.t.
-->

  Skeleton only. The question is whether the paper's distance rank is leaving profitable pairs on
  the table, and each refinement is a different answer: same-industry matching, more crossings,
  a cointegration screen, a copula mispricing index. Every method is compared with the distance
  baseline on the same cohorts and the same cost ladder. Numbers, once merged:
  results/extension/e2_selection/tables/monthly_returns.parquet.

## Extension E3: machine-learning pair ranking

> Learn which candidate pairs to trade, with the paper's distance rank as the baseline to beat.

- Unit: a candidate pair at the end of each formation window, ranked by predicted net return
- Features use the formation window only: distance, correlation, half-life, crossings, industry, size gap
- Top 20 on employed capital under LightGBM: {{ext.e3.lightgbm.top20.mean|pct2}} a month, rank IC {{ext.e3.rank_ic|num2}}
- Validate on the paper's hold-out years and test once on the extension window

<!-- planned: E3 ML ranking.
Layout: a two-column feature and model card, a baseline-versus-model bar chart, and a card for the
purged cross-validation and the locked test.
Tokens: ext.e3.lightgbm.top20.mean, ext.e3.rank_ic, ext.e3.distance.top20.mean,
ext.e3.elastic_net.top20.mean, ext.e3.random_forest.top20.mean.
Figure: results/extension/e3_ml/figures/model_comparison.png.
-->

  Skeleton only. The model is only interesting if it beats the distance rank after costs and
  survives the factor gate, so the slide leads with the baseline and the net return, not with
  model fit. Features come from the formation window only, and the purge gap keeps folds from
  sharing a formation or a trading window. Numbers, once merged:
  results/extension/e3_ml/tables/monthly_returns.parquet and model_metrics.csv.

## Conclusions and next steps

> The paper's conclusion replicates: the profits are real, significant and not explained by standard factors, and they weaken after the break the paper documents.

- Replication: the level, dispersion and composition of the series replicate; the misses are named and priced
- Extension: the frozen rules on new data earn {{ext.e1.top20.p2003_2026.mean|pct2}} a month at the top 20, against {{rep.t1.top20.w1.employed.mean|pct2}} in our replication
- Costs: the break-even spread is {{ext.costs.breakeven_spread_bp|num1}} basis points, to be read against the paper's inferred cost
- Next steps: identify the common factor, extend the cost model to intraday quotes, and test whether the ML ranking survives a locked out-of-sample run

<!-- planned: conclusions and next steps.
Layout: three cards (replication verdict; extension verdict; next steps) and one closing line.
Tokens: ext.e1.top20.p2003_2026.mean, ext.e1.top20.p2003_2026.t,
ext.costs.breakeven_spread_bp, ext.e2.copula.top20.mean, ext.e3.lightgbm.top20.mean,
rep.t1.top20.w1.employed.mean.
-->

  Skeleton only: the conclusions will be filled once the extension results are merged. The shape
  of the answer is already clear from the replication: the paper's conclusion replicates even
  where its tables do not, and the remaining work is to say whether the frozen rules still earn
  enough to cover the costs we can now measure. Numbers, once merged: the extension tables under
  results/extension/ and the replication's table1.csv for the comparison.

## Appendix: Table 2 trading statistics

> The trading statistics replicate: the same number of pairs, the same round trips, the same time open.

| Trading statistic, wait 1, ours / paper | Top 5 | Top 20 | 101–120 | All |
|---|---|---|---|---|
| Round trips per pair | {{rep.t2a.top5.round_trips|num2}} / {{paper.t2a.top5.round_trips|num2}} | {{rep.t2a.top20.round_trips|num2}} / {{paper.t2a.top20.round_trips|num2}} | {{rep.t2a.101-120.round_trips|num2}} / {{paper.t2a.101-120.round_trips|num2}} | {{rep.t2a.all.round_trips|num2}} / {{paper.t2a.all.round_trips|num2}} |
| Months open per pair | {{rep.t2a.top5.time_open|num2}} / {{paper.t2a.top5.time_open|num2}} | {{rep.t2a.top20.time_open|num2}} / {{paper.t2a.top20.time_open|num2}} | {{rep.t2a.101-120.time_open|num2}} / {{paper.t2a.101-120.time_open|num2}} | {{rep.t2a.all.time_open|num2}} / {{paper.t2a.all.time_open|num2}} |
| Pairs traded per period | {{rep.t2a.top5.pairs|count1}} / {{paper.t2a.top5.pairs|count1}} | {{rep.t2a.top20.pairs|count1}} / {{paper.t2a.top20.pairs|count1}} | {{rep.t2a.101-120.pairs|count1}} / {{paper.t2a.101-120.pairs|count1}} | {{rep.t2a.all.pairs|count1}} / {{paper.t2a.all.pairs|count1}} |
| Average trigger deviation | {{rep.t2a.top5.trigger|pct2}} / {{paper.t2a.top5.trigger|pct2}} | {{rep.t2a.top20.trigger|pct2}} / {{paper.t2a.top20.trigger|pct2}} | {{rep.t2a.101-120.trigger|pct2}} / {{paper.t2a.101-120.trigger|pct2}} | {{rep.t2a.all.trigger|pct2}} / {{paper.t2a.all.trigger|pct2}} |

- The trigger row is the one soft spot: our sigma is the formation spread's root mean square about zero, which is wider than the paper's standard deviation
- Every other row is within tolerance, which is why the engine is credible before any extension

  Backup slide: use it only if someone asks whether the trading mechanics replicate. The answer is
  yes on counts and round trips, with the trigger row slightly high because of the sigma reading
  we disclose. Numbers: results/replication/tables/table2_panelA.csv and scripts/paper_cells.json,
  Table 2 Panel A.

## Appendix: Table 3 sectors and Table 8 subperiods

> The sector portfolios replicate in substance, and the subperiod split reproduces the fall in profits.

| Appendix exhibit | Ours | Paper |
|---|---|---|
| Table 3, Utilities, top 20 employed | {{rep.t3.Utilities.mean|pct2}} | {{paper.t3.Utilities.mean|pct2}} |
| Table 3, Transportation, top 20 employed | {{rep.t3.Transportation.mean|pct2}} | {{paper.t3.Transportation.mean|pct2}} |
| Table 3, Financials, top 20 employed | {{rep.t3.Financials.mean|pct2}} | {{paper.t3.Financials.mean|pct2}} |
| Table 3, Industrials, top 20 employed | {{rep.t3.Industrials.mean|pct2}} | {{paper.t3.Industrials.mean|pct2}} |
| Table 8, top 20, pre-break mean | {{rep.t8.pre.mean|pct2}} | {{paper.t8.pre.mean|pct2}} |
| Table 8, top 20, post-break mean | {{rep.t8.post.mean|pct2}} | {{paper.t8.post.mean|pct2}} |
| Table 8, top 20, pre-break standard deviation | {{rep.t8.pre.std|pct2}} | {{paper.t8.pre.std|pct2}} |
| Table 8, top 20, post-break standard deviation | {{rep.t8.post.std|pct2}} | {{paper.t8.post.std|pct2}} |

- Utilities are the strongest sector in both, and Industrials the weakest, as the paper reports
- The subperiod split shows the same pattern: the mean falls and the volatility falls with it

  Backup slide for the sector and subperiod questions. The ordering of the sectors and the fall in
  the subperiod means are the replicating facts; the loadings are where the reversal factor bites.
  Numbers: results/replication/tables/table3.csv for the sector rows and
  results/replication/tables/table8_subperiod.csv for the subperiod rows; scripts/paper_cells.json
  for Table 3 and Table 8.

## Appendix: Figures 1–3

> The paper's own pictures: one pair's trading period, the monthly path, and the cumulative path.

![Figure 1: Kennecott and Uniroyal normalized prices with the pair's trades](report/replication/outputs/figures/figure1.png)

![Figure 2: monthly top-20 excess returns, ours against the paper's](report/replication/outputs/figures/figure2.png)

![Figure 3: cumulative top-20 return, ours against the paper's](report/replication/outputs/figures/figure3.png)

  Backup slide for the figures. Figure 1 is the paper's worked example: the pair opens and closes
  several times inside a trading window, which is why the round-trip count is above one. Figures
  2 and 3 show the path rather than a single moment: the replication tracks the paper's shape and
  the cumulative gap widens late in the sample. Figures: report/replication/outputs/figures/, copied
  there by scripts/03_replicate.py and scripts/replication_figures.py.
