# Final deck: replicating and extending Gatev, Goetzmann & Rouwenhorst

Source for `report/final_presentation.pptx`, built by `report/build_final_deck.py`.

Mini-language, the same as `report/proposal_trading_simulation.md`: `##` opens a slide,
`>` is the takeaway, `###` opens a card, `-` is a bullet, a `|` row is a table, and an
indented line is a speaker note. `![caption](path)` places a figure that already exists under
`results/` (`make all` generates it; it is not in git); the builder never plots.

Every number is a token `{{key}}` or `{{key|fmt}}`, resolved by the registry in
`report/build_final_deck.py` from a file under `results/`, `scripts/paper_cells.json`,
`eval/score.json` or `configs/config.yaml`. The builder fails on
an unknown token; `--draft` prints a red `MISSING:<key>` instead. The audit trail is
`results/deck/sources.csv`.

A slide carrying an `<!-- planned: ... -->` block is a skeleton: the builder holds it back
from the main deck until its result files exist and renders it only with `--draft`. The block
names the planned layout and the token keys the finished slide will use.

## Title

- Replicating and Extending a Relative-Value Arbitrage Rule
- Gatev, Goetzmann & Rouwenhorst, pairs trading on U.S. equities
- Jared Cohen (jc6640)
- Jacob Waxman (jw4844)
- Eiko Reisz (er3365)
- Hao Wang (hw3150)

  [0:20] Open with the paper and the team, then say what the audience will see: the paper's question
  and method, our replication against its headline exhibits, the gaps and their causes, and the
  extension that follows from them. Every number on every slide is generated from the repository
  by report/build_final_deck.py, and results/deck/sources.csv records the file and selector behind
  each one. The title slide lists the four public contributor identities.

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
- The paper reports U.S. equities over {{cfg.replication_start_year}}–{{cfg.replication_end_year}}; the extension tests the same rules after that sample

  [0:45] The paper's engine is mechanical: a {{cfg.formation_months}}-month formation window, a {{cfg.trading_months}}-month trading window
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

  [0:45] Walk one row at a time and point at the ordering rather than reading every cell: the top-20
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

![Figure 4: rolling correlation of the top 20 with the 101–120 band, ours against the paper's](results/replication/figures/figure4.png)

  [0:45] The factor gate is the paper's own test: a five-factor alpha that stays significant means the
  profit is not just market, size, value, momentum or reversal. Our alpha does stay significant,
  though the level differs because the reversal factor is our reading of an unpublished series.
  Figure 4 carries the paper's common-factor argument: two disjoint portfolios move together, and
  the comovement fades after the break, which is what a dormant common factor looks like. Numbers:
  results/replication/tables/table4.csv, rows intercept and t_intercept;
  results/replication/tables/figure4.csv, the raw and residual correlation rows; and
  scripts/paper_cells.json for Table 4 and Figure 4.

## Gaps explained

> This run scores {{score.value}} of {{score.cells}} cells; in the committed check's census, the misses cluster in the reversal factor, the shape of a few extreme months, and the paper's own arithmetic.

| Class of cells | Cells | Points earned |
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

- This run: {{score.full}} cells within tolerance, {{score.half}} partial and {{score.miss}} miss; the table is the committed WRDS-API check, where the level, dispersion and composition class earns most of its cells
- In the committed check, Table 1 earns {{readme.t1.points}} points and Table 4's regressions {{readme.t4.points}}
- The reversal factor is a named cause, not a residual: the paper prints neither its series nor its construction, so we use the reading its own Table 8 arithmetic implies
- The tail-shape cells are a population problem: a handful of early Nasdaq quotes and a few months drive the skewness and kurtosis gaps

  [0:45] This is the honest slide, so give it time. The score is not a grade on the engine: the level,
  dispersion and composition block earns most of its cells, and most of the loss sits in named
  blocks. The headline score is this run's; the class table and the per-table points are the
  committed WRDS-API check, which the README's vintage block compares with this run cell by cell.
  The reversal factor is unidentified in the paper, which prints neither the series nor its
  construction; we use the losers-only reading its own Table 8 arithmetic implies. The tail-shape
  block is a stock-population problem, not a parameter to tune. Numbers: eval/score.json for the
  score and the mark counts; the class table in report/replication/GAPS.md; and
  report/replication/README.md's exhibit table for the per-table points.

## Extension design: out of sample, net of costs

> One question, five experiments: frozen rules, eight selection methods, an ML ranking, a stability exit and regime method choice, all judged by the net S3 ff5_ind gate.

### Question

- Does the paper's alpha survive out of sample, net of realistic costs and factor risk?
- And does better pair selection, learned ranking, breakdown exit or regime switching restore it?

### Five experiments

- E1 & costs: the paper's frozen rules on {{cfg.test_start}}–{{cfg.test_end}} across the S0–S3 cost ladder.
- E2: five pre-test rules (distance, industry, zero crossings, cointegration, copula) plus three post-test diagnostics (correlation, two-way Engle–Granger, Johansen).
- E3: an ML ranking of the distance candidates.
- E4 & E5 (diagnostics): a causal stability-monitoring exit rule on distance pairs, and post-test causal regime-based choice among the eight E2 methods.

### Design and basis

- Train {{cfg.train_start}}–{{cfg.train_end}}, validate {{cfg.validate_start}}–{{cfg.validate_end}}, test {{cfg.test_start}}–{{cfg.test_end}}.
- Decision rule: {{cfg.decision_scenario}} net, {{cfg.compare_portfolio}}, wait {{cfg.compare_wait}}, {{cfg.decision_factor_set}} alpha t ≥ {{cfg.decision_alpha_t|num2}}.
- Employed: fully invested; the paper's headline basis and its {{ext.breakeven.paper|num0}} bp break-even.
- Committed: also charges for selected pairs that never open.

  [0:50] The question is whether the paper's alpha is still there once the sample moves past the paper's sample and
  the book pays realistic costs. E1 repeats the frozen rules, the cost ladder makes each friction
  explicit, E2 changes only the pair ranking, and E3 learns a ranking from formation-window features.
  The test months are locked and every series faces the same net S3 ff5_ind gate. Numbers:
  configs/config.yaml for the splits, the cost schedule and the decision rule;
  results/extension/compare/tables/breakeven.csv for the paper's break-even spread.

## E1 and costs: the frozen rules against the replication

> E1's gross top-20 mean is {{ext.e1.2003_2026.s1.committed|pct2}} committed and {{ext.e1.2003_2026.s1.employed|pct2}} employed; the table carries the S1→S3 ladder for both periods and the figure carries the break-even path.

| Top 20, wait one, monthly mean | S1 gross | S2 + spread, commission | S3 + borrow |
|---|---|---|---|
| Replication {{cfg.replication_start_year}}–{{cfg.replication_end_year}}, committed | {{ext.rep.1963_2002.s1.committed|pct2}} | {{ext.rep.1963_2002.s2.committed|pct2}} | {{ext.rep.1963_2002.s3.committed|pct2}} |
| Replication {{cfg.replication_start_year}}–{{cfg.replication_end_year}}, employed | {{ext.rep.1963_2002.s1.employed|pct2}} | {{ext.rep.1963_2002.s2.employed|pct2}} | {{ext.rep.1963_2002.s3.employed|pct2}} |
| E1 {{cfg.test_start}}–{{cfg.test_end}}, committed | {{ext.e1.2003_2026.s1.committed|pct2}} | {{ext.e1.2003_2026.s2.committed|pct2}} | {{ext.e1.2003_2026.s3.committed|pct2}} |
| E1 {{cfg.test_start}}–{{cfg.test_end}}, employed | {{ext.e1.2003_2026.s1.employed|pct2}} | {{ext.e1.2003_2026.s2.employed|pct2}} | {{ext.e1.2003_2026.s3.employed|pct2}} |

- E1 earns {{ext.e1.2003_2026.s1.committed|pct2}} committed and {{ext.e1.2003_2026.s1.employed|pct2}} employed, against {{ext.rep.1963_2002.s1.committed|pct2}} and {{ext.rep.1963_2002.s1.employed|pct2}} in {{cfg.replication_start_year}}–{{cfg.replication_end_year}}.
- S2 adds the spread and commission; S3 adds the {{cfg.borrow_fee_bp|num0}} bp annual borrow fee.
- Break-even spread, employed: {{ext.breakeven.1960s|num1}} bp in the 1960s, {{ext.breakeven.1990s|num1}} bp in the 1990s, {{ext.breakeven.2000s|num1}} bp in the 2000s, {{ext.breakeven.2010s|num1}} bp in the 2010s, {{ext.breakeven.2020s|num1}} bp in the 2020s, against the paper's {{ext.breakeven.paper|num0}} bp.
- The latest decade's break-even is {{ext.breakeven.2020s|num1}} bp; the figure shows the full path.

![Break-even effective spread by decade, top 20 employed, against the paper's {{ext.breakeven.paper|num0}} bp](results/extension/compare/figures/breakeven_by_decade.png)

  [1:00] Start with the level: read E1's S1 row against the replication's S1 row. Then the cost
  ladder: S2 adds spread and commission, S3 adds borrow, so the gap between S1 and S3 is the cost
  drag. Then the break-even line: read each decade against the paper's {{ext.breakeven.paper|num0}} bp. Numbers:
  results/extension/compare/tables/master.csv for the S1–S3 ladder;
  results/extension/compare/tables/breakeven.csv for the decade break-evens; the figure is
  results/extension/compare/figures/breakeven_by_decade.png.

## E2: does better pair selection restore the profit?

> The validate rows compare the eight methods on the net S3 top-20 mean; the test rows report each method's net S3 alpha and t against the {{cfg.decision_alpha_t|num2}} gate.

| Method | Validate S3: committed / employed | Test S1: committed / employed | Test S3: committed / employed | ff5_ind alpha (t), employed |
|---|---|---|---|---|
| Distance (paper) | {{ext.e2.distance.validate.s3.committed|pct2}} / {{ext.e2.distance.validate.s3.employed|pct2}} | {{ext.e2.distance.test.s1.committed|pct2}} / {{ext.e2.distance.test.s1.employed|pct2}} | {{ext.e2.distance.test.s3.committed|pct2}} / {{ext.e2.distance.test.s3.employed|pct2}} | {{ext.e2.distance.test.s3.alpha|pct2}} ({{ext.e2.distance.test.s3.t|num2}}) |
| Industry | {{ext.e2.industry.validate.s3.committed|pct2}} / {{ext.e2.industry.validate.s3.employed|pct2}} | {{ext.e2.industry.test.s1.committed|pct2}} / {{ext.e2.industry.test.s1.employed|pct2}} | {{ext.e2.industry.test.s3.committed|pct2}} / {{ext.e2.industry.test.s3.employed|pct2}} | {{ext.e2.industry.test.s3.alpha|pct2}} ({{ext.e2.industry.test.s3.t|num2}}) |
| Zero crossings | {{ext.e2.zero_crossings.validate.s3.committed|pct2}} / {{ext.e2.zero_crossings.validate.s3.employed|pct2}} | {{ext.e2.zero_crossings.test.s1.committed|pct2}} / {{ext.e2.zero_crossings.test.s1.employed|pct2}} | {{ext.e2.zero_crossings.test.s3.committed|pct2}} / {{ext.e2.zero_crossings.test.s3.employed|pct2}} | {{ext.e2.zero_crossings.test.s3.alpha|pct2}} ({{ext.e2.zero_crossings.test.s3.t|num2}}) |
| Cointegration | {{ext.e2.cointegration.validate.s3.committed|pct2}} / {{ext.e2.cointegration.validate.s3.employed|pct2}} | {{ext.e2.cointegration.test.s1.committed|pct2}} / {{ext.e2.cointegration.test.s1.employed|pct2}} | {{ext.e2.cointegration.test.s3.committed|pct2}} / {{ext.e2.cointegration.test.s3.employed|pct2}} | {{ext.e2.cointegration.test.s3.alpha|pct2}} ({{ext.e2.cointegration.test.s3.t|num2}}) |
| Copula | {{ext.e2.copula.validate.s3.committed|pct2}} / {{ext.e2.copula.validate.s3.employed|pct2}} | {{ext.e2.copula.test.s1.committed|pct2}} / {{ext.e2.copula.test.s1.employed|pct2}} | {{ext.e2.copula.test.s3.committed|pct2}} / {{ext.e2.copula.test.s3.employed|pct2}} | {{ext.e2.copula.test.s3.alpha|pct2}} ({{ext.e2.copula.test.s3.t|num2}}) |
| Correlation (post-test) | {{ext.e2.correlation.validate.s3.committed|pct2}} / {{ext.e2.correlation.validate.s3.employed|pct2}} | {{ext.e2.correlation.test.s1.committed|pct2}} / {{ext.e2.correlation.test.s1.employed|pct2}} | {{ext.e2.correlation.test.s3.committed|pct2}} / {{ext.e2.correlation.test.s3.employed|pct2}} | {{ext.e2.correlation.test.s3.alpha|pct2}} ({{ext.e2.correlation.test.s3.t|num2}}) |
| Two-way EG (post-test) | {{ext.e2.cointegration_two_way.validate.s3.committed|pct2}} / {{ext.e2.cointegration_two_way.validate.s3.employed|pct2}} | {{ext.e2.cointegration_two_way.test.s1.committed|pct2}} / {{ext.e2.cointegration_two_way.test.s1.employed|pct2}} | {{ext.e2.cointegration_two_way.test.s3.committed|pct2}} / {{ext.e2.cointegration_two_way.test.s3.employed|pct2}} | {{ext.e2.cointegration_two_way.test.s3.alpha|pct2}} ({{ext.e2.cointegration_two_way.test.s3.t|num2}}) |
| Johansen (post-test) | {{ext.e2.johansen.validate.s3.committed|pct2}} / {{ext.e2.johansen.validate.s3.employed|pct2}} | {{ext.e2.johansen.test.s1.committed|pct2}} / {{ext.e2.johansen.test.s1.employed|pct2}} | {{ext.e2.johansen.test.s3.committed|pct2}} / {{ext.e2.johansen.test.s3.employed|pct2}} | {{ext.e2.johansen.test.s3.alpha|pct2}} ({{ext.e2.johansen.test.s3.t|num2}}) |

- Fixed rules (p < {{cfg.e2_cointegration_pvalue|num2}} for EG/Johansen): five pre-test rules plus three post-test diagnostics.
- Locked test: zero crossings earns {{ext.e2.zero_crossings.test.s3.employed|pct2}} employed net S3 (alpha {{ext.e2.zero_crossings.test.s3.alpha|pct2}}, t {{ext.e2.zero_crossings.test.s3.t|num2}} vs {{cfg.decision_alpha_t|num2}} gate).

![Test-period cumulative net S3 by E2 method against distance](results/extension/compare/figures/e2_test_cumulative_net_s3.png)

  [0:45] Rules: industry keeps same-SIC legs; zero crossings ranks by formation crossings; cointegration
  screens on an Engle–Granger p-value of {{cfg.e2_cointegration_pvalue|num2}} (two-way: both directions);
  Johansen screens on the trace test at the same level; correlation matches on highest formation return
  correlation; copula uses the Rad–Low–Faff rule on distance pairs. Correlation, two-way Engle–Granger and
  Johansen are flagged added_after_test in results/extension/e2/tables/configs_tried.csv and reported as
  post-test diagnostics. Read zero crossings' test alpha and t against the gate, then the pass column.
  Numbers: results/extension/compare/tables/master.csv, E2 rows; results/extension/e2/tables/configs_tried.csv;
  figure: results/extension/compare/figures/e2_test_cumulative_net_s3.png.

## E3: an ML ranking against distance

> The chosen {{ext.e3.chosen.model}} ranking's test-split net S3 difference from distance is {{ext.e3.diff.net_s3.employed.mean|pct2}} on employed capital (t {{ext.e3.diff.net_s3.employed.t|num2}}); the table gives the gross and net difference, both bases, and the bootstrap interval.

| {{ext.e3.chosen.model}} minus distance, test top 20 | Gross, committed | Gross, employed | Net S3, committed | Net S3, employed |
|---|---|---|---|---|
| Mean difference | {{ext.e3.diff.gross.committed.mean|pct2}} | {{ext.e3.diff.gross.employed.mean|pct2}} | {{ext.e3.diff.net_s3.committed.mean|pct2}} | {{ext.e3.diff.net_s3.employed.mean|pct2}} |
| Newey–West t | {{ext.e3.diff.gross.committed.t|num2}} | {{ext.e3.diff.gross.employed.t|num2}} | {{ext.e3.diff.net_s3.committed.t|num2}} | {{ext.e3.diff.net_s3.employed.t|num2}} |
| 95% bootstrap CI | {{ext.e3.diff.gross.committed.low|pct2}}–{{ext.e3.diff.gross.committed.high|pct2}} | {{ext.e3.diff.gross.employed.low|pct2}}–{{ext.e3.diff.gross.employed.high|pct2}} | {{ext.e3.diff.net_s3.committed.low|pct2}}–{{ext.e3.diff.net_s3.committed.high|pct2}} | {{ext.e3.diff.net_s3.employed.low|pct2}}–{{ext.e3.diff.net_s3.employed.high|pct2}} |

- Chosen configuration: {{ext.e3.chosen.model}}, picked on the {{cfg.e3_selection_metric}} metric over the validate split.
- Absolute net S3, test: the {{ext.e3.chosen.model}} book earns {{ext.e3.chosen.net_s3.committed.mean|pct2}} committed and {{ext.e3.chosen.net_s3.employed.mean|pct2}} employed; distance earns {{ext.e3.distance.net_s3.committed.mean|pct2}} and {{ext.e3.distance.net_s3.employed.mean|pct2}}.
- Test rank IC {{ext.e3.rank_ic|num4}} (Newey–West t {{ext.e3.rank_ic.t|num2}}, hit rate {{ext.e3.rank_ic.hit|num2}}); the Deflated Sharpe is {{ext.e3.dsr.net|sci}} net and {{ext.e3.dsr.gross|num2}} gross.
- Gross vs net S3 difference on employed capital: {{ext.e3.diff.gross.employed.mean|pct2}} gross and {{ext.e3.diff.net_s3.employed.mean|pct2}} net; the chosen book's absolute net level is {{ext.e3.chosen.net_s3.employed.mean|pct2}}.

![Cumulative top-20 net S3, chosen ML ranking against distance](results/extension/e3/figures/cumulative_top20_net_s3.png)

  [0:45] The model is only interesting if it beats the paper's distance rank after costs, so the table
  leads with the difference and the bootstrap interval, not with model fit. The net S3 interval
  {{ext.e3.diff.net_s3.employed.verdict}} on employed capital and
  {{ext.e3.diff.net_s3.committed.verdict}} on committed capital. The validate choice was made by a margin of
  {{ext.e3.validate.margin|num2}} (chosen minus best other), and it moves between data vintages: the committed
  LFS files and the WRDS-API reading of the same data choose different configurations on the same validate split, so the locked
  test is one draw of a choice made by that margin.
  Then read the absolute net level and the Deflated Sharpe; rank IC is the third check. Numbers:
  results/extension/e3/tables/selection.json for the chosen configuration;
  results/extension/e3/tables/difference_vs_distance.csv, summary_by_split.csv, rank_ic.csv and
  dsr.csv for the test split; the figure is results/extension/e3/figures/cumulative_top20_net_s3.png.

## E4 and E5: stability exit and regime method choice

> Diagnostics: E4's best active {{ext.e4.chosen.window|num0}}-day monitor trails monitor_off on train (test net S3 alpha {{ext.e4.test.s3.alpha|pct2}}, t {{ext.e4.test.s3.t|num2}}); post-test E5 regime choice earns {{ext.e5.test.s3.alpha|pct2}} alpha (t {{ext.e5.test.s3.t|num2}}).

| Series, top 20, wait one | Validate S3: committed / employed | Test S1: committed / employed | Test S3: committed / employed | ff5_ind alpha (t), employed |
|---|---|---|---|---|
| Distance (baseline) | {{ext.e2.distance.validate.s3.committed|pct2}} / {{ext.e2.distance.validate.s3.employed|pct2}} | {{ext.e2.distance.test.s1.committed|pct2}} / {{ext.e2.distance.test.s1.employed|pct2}} | {{ext.e2.distance.test.s3.committed|pct2}} / {{ext.e2.distance.test.s3.employed|pct2}} | {{ext.e2.distance.test.s3.alpha|pct2}} ({{ext.e2.distance.test.s3.t|num2}}) |
| E4 stability exit (diagnostic) | {{ext.e4.validate.s3.committed|pct2}} / {{ext.e4.validate.s3.employed|pct2}} | {{ext.e4.test.s1.committed|pct2}} / {{ext.e4.test.s1.employed|pct2}} | {{ext.e4.test.s3.committed|pct2}} / {{ext.e4.test.s3.employed|pct2}} | {{ext.e4.test.s3.alpha|pct2}} ({{ext.e4.test.s3.t|num2}}) |
| E5 regime choice (post-test) | {{ext.e5.validate.s3.committed|pct2}} / {{ext.e5.validate.s3.employed|pct2}} | {{ext.e5.test.s1.committed|pct2}} / {{ext.e5.test.s1.employed|pct2}} | {{ext.e5.test.s3.committed|pct2}} / {{ext.e5.test.s3.employed|pct2}} | {{ext.e5.test.s3.alpha|pct2}} ({{ext.e5.test.s3.t|num2}}) |

- E4 diagnostic ({{cfg.entry_sigma|num0}}σ entry; {{ext.e4.chosen.k|num0}} of 4 signals × {{ext.e4.chosen.c|num0}}d over {{ext.e4.chosen.window|num0}}d): all active monitors trail distance on train ({{ext.e4.train.s1.committed|pct2}} vs {{ext.e2.distance.train.s1.committed|pct2}} committed S1), so train prefers monitor_off.
- E4 test top-20 trades: {{ext.e4.test.share_unstable|pct1}} closed unstable (early-exit diff ${{ext.e4.test.exit_diff|num2}}: +${{ext.e4.test.losses_avoided|num2}} avoided vs -${{ext.e4.test.gains_given_up|num2}} given up) minus ${{ext.e4.test.suspended_payoff|num2}} suspended baseline trades = ${{ext.e4.test.net_after_suspended|num2}} per $1 leg.
- E5 regime choice (post-test addition; {{cfg.e5_min_past_cohorts|num0}}-cohort floor): scores E2 rules on completed same-regime cohorts; test employed gap vs fixed zero crossings is noise (S1 NW t {{ext.e5.test.vs_zc.employed.t|num2}}, net S3 NW t {{ext.e5.test.vs_zc.net_s3.employed.t|num2}}).

  [0:30] E4 is reported as a diagnostic because every active monitor falls below unmonitored distance on
  train; counting both early exits and locked suspended trades, E4 loses trade payoff while shrinking
  the employed denominator. E5 was added after E2's test results were public and closely tracks zero
  crossings on test. Numbers: results/extension/e4/tables/{configs_tried.csv,selection.json,unstable_trades.csv},
  results/extension/e5/tables/{configs_tried.csv,choice_frequencies.csv,comparison_vs_fixed.csv}, and
  results/extension/compare/tables/master.csv.

## Conclusions: the test split against the gate

> Out of sample and net of costs, series that clear the {{cfg.decision_factor_set}} gate: {{ext.compare.passing}} (of {{ext.compare.n_series}}).

### Answer

- E1's net S3 alpha on employed capital is {{ext.e1.2003_2026.s3.alpha|pct2}} (t {{ext.e1.2003_2026.s3.t|num2}}); zero crossings {{ext.e2.zero_crossings.test.s3.alpha|pct2}} (t {{ext.e2.zero_crossings.test.s3.t|num2}}); the chosen {{ext.e3.chosen.model}} {{ext.e3.test.s3.alpha|pct2}} (t {{ext.e3.test.s3.t|num2}}).
- The replication's own {{cfg.replication_start_year}}–{{cfg.replication_end_year}} net S3 alpha is {{ext.rep.1963_2002.s3.alpha|pct2}} (t {{ext.rep.1963_2002.s3.t|num2}}).
- Test-split series judged: {{ext.compare.n_series}}; clearing the gate: {{ext.compare.passing}}.

### What the results show

- Costs: E1's employed book is {{ext.e1.2003_2026.s1.employed|pct2}} at S1 and {{ext.e1.2003_2026.s3.employed|pct2}} at S3; the replication is {{ext.rep.1963_2002.s1.employed|pct2}} and {{ext.rep.1963_2002.s3.employed|pct2}}.
- Break-even: {{ext.breakeven.1960s|num1}} bp in the 1960s and {{ext.breakeven.2020s|num1}} bp in the 2020s, against the paper's {{ext.breakeven.paper|num0}} bp.
- Selection: the chosen {{ext.e3.chosen.model}}'s difference from distance is {{ext.e3.diff.gross.employed.mean|pct2}} gross and {{ext.e3.diff.net_s3.employed.mean|pct2}} net on the test split (employed).

### Next steps

- The gross-to-net gap on zero crossings is {{ext.e2.zero_crossings.test.s1.employed|pct2}} gross vs {{ext.e2.zero_crossings.test.s3.employed|pct2}} net on employed capital; that gap is the next test.
- The chosen {{ext.e3.chosen.model}} was trained on net S3 and its test employed level is {{ext.e3.chosen.net_s3.employed.mean|pct2}}; a cost-aware entry rule, opening a pair only when its expected convergence exceeds the spread, is the next test.
- The 2020s break-even is {{ext.breakeven.2020s|num1}} bp; a different signal is the next test, with that break-even as the benchmark.

  [0:40] The answer is in the Answer card: read the three alphas and t-statistics against the gate,
  then the pass column in the master table. The next steps follow from the shown numbers: the
  gross-to-net gap, the chosen model's net level, and the 2020s break-even. Numbers:
  results/extension/compare/tables/master.csv, test-split S3 rows;
  results/extension/compare/tables/answer.md; results/extension/compare/tables/breakeven.csv.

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

  [0:00] Backup slide: use it only if someone asks whether the trading mechanics replicate. The answer is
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

  [0:00] Backup slide for the sector and subperiod questions. The ordering of the sectors and the fall in
  the subperiod means are the replicating facts; the loadings are where the reversal factor bites.
  Numbers: results/replication/tables/table3.csv for the sector rows and
  results/replication/tables/table8_subperiod.csv for the subperiod rows; scripts/paper_cells.json
  for Table 3 and Table 8.

## Appendix: Figures 1–3

> The paper's own pictures: one pair's trading period, the monthly path, and the cumulative path.

![Figure 1: Kennecott and Uniroyal normalized prices with the pair's trades](results/replication/figures/figure1.png)

![Figure 2: monthly top-20 excess returns, ours against the paper's](results/replication/figures/figure2.png)

![Figure 3: cumulative top-20 return, ours against the paper's](results/replication/figures/figure3.png)

  [0:00] Backup slide for the figures. Figure 1 is the paper's worked example: the pair opens and closes
  several times inside a trading window, which is why the round-trip count is above one. Figures
  2 and 3 show the path rather than a single moment: the replication tracks the paper's shape and
  the cumulative gap widens late in the sample. Figures: results/replication/figures/, written
  there by scripts/03_replicate.py and scripts/replication_figures.py (`make all` generates them;
  they are not in git).

## Appendix: master test split, top 20, S1 and S3

> Every extension series on the locked test months, top 20, wait one, both capital bases, with the ff5_ind alpha and its Newey–West t on employed capital.

| Series / method | S1: committed / employed | S3: committed / employed | ff5_ind alpha (t), employed |
|---|---|---|---|
| E1 {{cfg.test_start}}–{{cfg.test_end}} | {{ext.e1.2003_2026.s1.committed|pct2}} / {{ext.e1.2003_2026.s1.employed|pct2}} | {{ext.e1.2003_2026.s3.committed|pct2}} / {{ext.e1.2003_2026.s3.employed|pct2}} | {{ext.e1.2003_2026.s3.alpha|pct2}} ({{ext.e1.2003_2026.s3.t|num2}}) |
| E2 distance | {{ext.e2.distance.test.s1.committed|pct2}} / {{ext.e2.distance.test.s1.employed|pct2}} | {{ext.e2.distance.test.s3.committed|pct2}} / {{ext.e2.distance.test.s3.employed|pct2}} | {{ext.e2.distance.test.s3.alpha|pct2}} ({{ext.e2.distance.test.s3.t|num2}}) |
| E2 industry | {{ext.e2.industry.test.s1.committed|pct2}} / {{ext.e2.industry.test.s1.employed|pct2}} | {{ext.e2.industry.test.s3.committed|pct2}} / {{ext.e2.industry.test.s3.employed|pct2}} | {{ext.e2.industry.test.s3.alpha|pct2}} ({{ext.e2.industry.test.s3.t|num2}}) |
| E2 zero crossings | {{ext.e2.zero_crossings.test.s1.committed|pct2}} / {{ext.e2.zero_crossings.test.s1.employed|pct2}} | {{ext.e2.zero_crossings.test.s3.committed|pct2}} / {{ext.e2.zero_crossings.test.s3.employed|pct2}} | {{ext.e2.zero_crossings.test.s3.alpha|pct2}} ({{ext.e2.zero_crossings.test.s3.t|num2}}) |
| E2 cointegration | {{ext.e2.cointegration.test.s1.committed|pct2}} / {{ext.e2.cointegration.test.s1.employed|pct2}} | {{ext.e2.cointegration.test.s3.committed|pct2}} / {{ext.e2.cointegration.test.s3.employed|pct2}} | {{ext.e2.cointegration.test.s3.alpha|pct2}} ({{ext.e2.cointegration.test.s3.t|num2}}) |
| E2 copula | {{ext.e2.copula.test.s1.committed|pct2}} / {{ext.e2.copula.test.s1.employed|pct2}} | {{ext.e2.copula.test.s3.committed|pct2}} / {{ext.e2.copula.test.s3.employed|pct2}} | {{ext.e2.copula.test.s3.alpha|pct2}} ({{ext.e2.copula.test.s3.t|num2}}) |
| E2 correlation (post-test) | {{ext.e2.correlation.test.s1.committed|pct2}} / {{ext.e2.correlation.test.s1.employed|pct2}} | {{ext.e2.correlation.test.s3.committed|pct2}} / {{ext.e2.correlation.test.s3.employed|pct2}} | {{ext.e2.correlation.test.s3.alpha|pct2}} ({{ext.e2.correlation.test.s3.t|num2}}) |
| E2 two-way EG (post-test) | {{ext.e2.cointegration_two_way.test.s1.committed|pct2}} / {{ext.e2.cointegration_two_way.test.s1.employed|pct2}} | {{ext.e2.cointegration_two_way.test.s3.committed|pct2}} / {{ext.e2.cointegration_two_way.test.s3.employed|pct2}} | {{ext.e2.cointegration_two_way.test.s3.alpha|pct2}} ({{ext.e2.cointegration_two_way.test.s3.t|num2}}) |
| E2 Johansen (post-test) | {{ext.e2.johansen.test.s1.committed|pct2}} / {{ext.e2.johansen.test.s1.employed|pct2}} | {{ext.e2.johansen.test.s3.committed|pct2}} / {{ext.e2.johansen.test.s3.employed|pct2}} | {{ext.e2.johansen.test.s3.alpha|pct2}} ({{ext.e2.johansen.test.s3.t|num2}}) |
| E3 {{ext.e3.chosen.model}} | {{ext.e3.test.s1.committed|pct2}} / {{ext.e3.test.s1.employed|pct2}} | {{ext.e3.test.s3.committed|pct2}} / {{ext.e3.test.s3.employed|pct2}} | {{ext.e3.test.s3.alpha|pct2}} ({{ext.e3.test.s3.t|num2}}) |
| E4 stability exit (diagnostic) | {{ext.e4.test.s1.committed|pct2}} / {{ext.e4.test.s1.employed|pct2}} | {{ext.e4.test.s3.committed|pct2}} / {{ext.e4.test.s3.employed|pct2}} | {{ext.e4.test.s3.alpha|pct2}} ({{ext.e4.test.s3.t|num2}}) |
| E5 regime choice (post-test) | {{ext.e5.test.s1.committed|pct2}} / {{ext.e5.test.s1.employed|pct2}} | {{ext.e5.test.s3.committed|pct2}} / {{ext.e5.test.s3.employed|pct2}} | {{ext.e5.test.s3.alpha|pct2}} ({{ext.e5.test.s3.t|num2}}) |

  [0:00] Backup slide for the gate question: every extension series on the locked test months, both
  capital bases, S1 and S3, with the ff5_ind alpha and t on employed capital, and post-test /
  diagnostic labels matching configs_tried.csv. Numbers:
  results/extension/compare/tables/master.csv, test-split top-20 rows; results/extension/e3/tables/
  selection.json for the chosen E3 configuration.

## Appendix: E5 regime-based method choice

> Post-test diagnostic — test-split regime breakdown: cohort count, dominant chosen E2 method and share, and realised top-20 committed gross cohort-month mean against distance.

| Formation-end regime | Test cohorts | Most chosen method (share) | E5 gross committed | Distance gross committed |
|---|---|---|---|---|
| Low vol, market up | {{ext.e5.regime.low_vol_up.cohorts|num0}} | {{ext.e5.regime.low_vol_up.top_method}} ({{ext.e5.regime.low_vol_up.top_share|pct1}}) | {{ext.e5.regime.low_vol_up.mean_choice|pct2}} | {{ext.e5.regime.low_vol_up.mean_distance|pct2}} |
| Low vol, market down | {{ext.e5.regime.low_vol_down.cohorts|num0}} | {{ext.e5.regime.low_vol_down.top_method}} ({{ext.e5.regime.low_vol_down.top_share|pct1}}) | {{ext.e5.regime.low_vol_down.mean_choice|pct2}} | {{ext.e5.regime.low_vol_down.mean_distance|pct2}} |
| High vol, market up | {{ext.e5.regime.high_vol_up.cohorts|num0}} | {{ext.e5.regime.high_vol_up.top_method}} ({{ext.e5.regime.high_vol_up.top_share|pct1}}) | {{ext.e5.regime.high_vol_up.mean_choice|pct2}} | {{ext.e5.regime.high_vol_up.mean_distance|pct2}} |
| High vol, market down | {{ext.e5.regime.high_vol_down.cohorts|num0}} | {{ext.e5.regime.high_vol_down.top_method}} ({{ext.e5.regime.high_vol_down.top_share|pct1}}) | {{ext.e5.regime.high_vol_down.mean_choice|pct2}} | {{ext.e5.regime.high_vol_down.mean_distance|pct2}} |

- Each cohort's regime uses only factors through its formation end (month t−1), and scores only past cohorts whose 6 trading months ended on or before t−1.
- Until {{cfg.e5_min_past_cohorts|num0}} completed past cohorts exist in a regime, E5 falls back to distance; added post-test (flagged added_after_test in configs_tried.csv).

  [0:00] Backup slide for E5's four-regime breakdown on the test split (post-test diagnostic;
  results/extension/e5/tables/configs_tried.csv). Numbers:
  results/extension/e5/tables/choice_frequencies.csv and performance_by_regime.csv.
