# Final deck: replicating and extending Gatev, Goetzmann & Rouwenhorst

Source for `report/final_presentation_8min.pptx`, the 8-minute final talk, built by
`python report/build_final_deck.py --source report/final_presentation_8min.md --out report/final_presentation_8min.pptx --sources results/deck/sources_8min.csv`.
The main slides follow the presentation rubric: the paper, the replication, the extension's design
and results against the replication, next steps, and a stand-alone conclusion at the end.

Mini-language, the same as `report/proposal_trading_simulation.md`: `##` opens a slide,
`>` is the takeaway, `###` opens a card, `-` is a bullet, a `|` row is a table, and an
indented line is a speaker note. `![caption](path)` places a figure that already exists under
`results/` (`make all` generates it; it is not in git); the builder never plots.

Every number is a token `{{key}}` or `{{key|fmt}}`, resolved by the registry in
`report/build_final_deck.py` from a file under `results/`, `scripts/paper_cells.json`,
`eval/score.json` or `configs/config.yaml`. The builder fails on
an unknown token; `--draft` prints a red `MISSING:<key>` instead. The audit trail is
`results/deck/sources_8min.csv`.

The committed `report/final_presentation_8min.pptx` is exported from the team's Google Slides copy,
where the talk is edited. This file mirrors its text, numbers and speaker notes; slide 5's timeline
picture and cost-level table exist only in the exported deck, so a rebuild from this file shows
them as bullets instead.

A slide carrying an `<!-- planned: ... -->` block is a skeleton: the builder holds it back
from the main deck until its result files exist and renders it only with `--draft`. The block
names the planned layout and the token keys the finished slide will use.

## Title

- Replicating and Extending Pairs Trading
- Gatev, Goetzmann & Rouwenhorst (2006), Review of Financial Studies
- Slides 1–2 · Jared Cohen (jc6640) · Introduction and original paper
- Slides 3–4 · Hao Wang (hw3150) · Replication
- Slides 5–8 · Eiko Reisz (er3365) · Extension
- Slides 9–10 · Jacob Waxman (jw4844) · Gaps, conclusion and final takeaways

  [0:10] Name the paper and the team, then give the plan for the next eight minutes: the original
  paper and our replication, the extension we planned, the new methods, the results, next steps,
  and our conclusions. Every number on every slide is generated from the repository by
  report/build_final_deck.py, and results/deck/sources_8min.csv records the file behind each one.

## Original paper: a relative-value arbitrage rule

> Stocks that moved together and then drift apart should converge again; the paper asks whether trading that convergence earns excess returns.

### Question

- Do temporary divergences between historically similar stocks create a profitable arbitrage?
- Is the profit compensation for known risk factors, or for something else?

### Method

- Formation: over {{cfg.formation_months}} months, pair each stock with the one whose normalized price path is closest (smallest sum of squared gaps)
- Trading: over the next {{cfg.trading_months}} months, open when a pair diverges by {{cfg.entry_sigma|num0}}σ
- Long the loser, short the winner; close at the next crossing, at the end of the window, or on delisting
- Portfolios: top 5, top 20, pairs 101–120, and all pairs

### Main finding

- Top-20 pairs earn {{paper.t1.top20.w1.employed.mean|pct2}} a month on employed capital (t {{paper.t1.top20.w1.employed.t|num2}}), {{paper.t1.top20.w1.committed.mean|pct2}} committed
- Known factors and short-term reversal do not explain it
- Profits fall after 1988, which the authors tie to a weakening common factor
- Employed capital counts only pairs that opened; committed counts all selected pairs (conservative)

  [1:00] The engine is mechanical: a {{cfg.formation_months}}-month formation window, a {{cfg.trading_months}}-month trading
  window that starts out of sample, a {{cfg.entry_sigma|num0}}-standard-deviation entry band and a nearest-neighbour
  match. Nothing is fitted, which is why a replication is meaningful. Employed capital spreads the
  book over the pairs that are open (the paper's headline); committed capital also charges for
  selected pairs that never open, so it is the conservative basis. Numbers: configs/config.yaml for
  the horizons and the entry band; scripts/paper_cells.json for Table 1 Panel B.

## Our replication supports 20 of 24 findings

> Gatev, Goetzmann & Rouwenhorst (2006). Daily CRSP data, July {{cfg.replication_start_year}} to December {{cfg.replication_end_year}}.

| Our review of the paper | Findings |
|---|---|
| Close numerical matches | {{claims.numeric}} |
| Same economic conclusion | {{claims.substance}} |
| Partial agreement | {{claims.partial}} |
| Finding we could not reproduce | {{claims.failed}} |

- We compared 16 monthly averages across four portfolios (top 5, top 20, pairs 101–120 and all pairs), two execution rules (signal close or next close) and two capital measures (employed or committed).
- With a one-day wait, all four portfolios ranked in the same order by average return on employed capital. The top 20 pairs led both studies.

  [0:25] We used daily CRSP data to rebuild all four portfolios. Two trading rules and two ways to measure capital gave us sixteen average returns to compare. Across the paper, five of twenty-four findings matched closely in numbers, and fifteen more led to the same economic conclusion.

  For Q&A, the 16 comparisons cover Table 1 means. The 24 findings span the whole study. Our review counted three partial results and one disagreement separately. Appendix A4 explains how this review differs from the numerical score; Appendix A5 lists the findings behind the count.

  Sources include Table 1, panels A and B, report/replication/CLAIMS.md and report/replication/REPLICATION_CHECK.md.

## Our replication shows why execution timing matters

> Top 20 pairs. Monthly excess returns on employed capital, before trading costs.

| Execution timing | Paper | Replication |
|---|---|---|
| Signal-day close, {{cfg.replication_start_year}}–{{cfg.replication_end_year}} | {{paper.t1.top20.w0.employed.mean}} | {{rep.t1.top20.w0.employed.mean}} |
| Next close, {{cfg.replication_start_year}}–{{cfg.replication_end_year}} | {{paper.t1.top20.w1.employed.mean}} | {{rep.t1.top20.w1.employed.mean}} |
| Next close, {{cfg.replication_start_year}}–1988 | {{paper.t8.pre.mean}} | {{rep.t8.pre.mean}} |
| Next close, 1989–{{cfg.replication_end_year}} | {{paper.t8.post.mean}} | {{rep.t8.post.mean}} |

- Waiting one trading day cut our monthly return by about half a percentage point.
- With next-day execution, returns fell by about two-thirds after 1988. Five-factor alpha was significant over the full sample (paper t = {{paper.t4.top20.t_alpha}}, ours t = {{rep.t4.top20.t_alpha}}).
- Gatev, Goetzmann & Rouwenhorst (2006), Tables 1A–B, 4 and 8.

  [0:50] With next-day trading, the top twenty pairs led both studies. For these pairs, trading at the signal day’s close earned us {{rep.t1.top20.w0.employed.mean}} a month. Waiting one trading day cut that to {{rep.t1.top20.w1.employed.mean}}, almost exactly the paper’s {{paper.t1.top20.w1.employed.mean}}. Both returns are before costs. The price gap can narrow while we wait.

  With that same delay, our monthly excess return fell after 1988 from {{rep.t8.pre.mean}} to {{rep.t8.post.mean}}. That’s a decline of about two-thirds in both studies. Full-sample alpha was positive and significant in both. Eiko will show what happened after 2002.

  Sources include results/replication/tables/table1.csv, table4.csv, table8_subperiod.csv and scripts/paper_cells.json. The PowerPoint chart shows the final two rows of the table.

## Extension: new data, new methods, new (modeled) costs

> Does the paper's alpha survive out of sample, net of realistic trading costs, and factor risk? If not, can better pair selection, a learned ranking, an early exit on broken pairs, or regime-based switching restore it?

### Out of Sample

- Timeline: train {{cfg.train_start}}–{{cfg.train_end}} and validate {{cfg.validate_start}}–{{cfg.validate_end}} (the paper's period), test {{cfg.test_start}}–{{cfg.test_end}}
- Every configuration tried is logged, including rules added after the first test run

### New Methods

- Pair selection: correlation, cointegration (Engle–Granger, Johansen), zero crossings, industry, copula
- Machine-learning ranking of candidate pairs
- A stability exit for pairs whose relationship breaks
- Regime-based choice of selection method

### Net of costs, one pass/fail rule

- S0 gross, same-day; S1 gross, wait one day (the paper's headline); S2 adds the bid-ask spread and commissions; S3 adds a borrow fee on the short leg
- Reported on employed and committed capital
- Pass only if the top-20 alpha, net of all costs, has t ≥ {{cfg.decision_alpha_t|num2}} after controlling for the Fama–French five factors, momentum, reversal and industry momentum

  [0:50] The extension has three parts, and the new methods are the heart of it. From our proposal
  and the professor's feedback we test correlation and cointegration selection, a machine-learning
  ranking, a stability exit and regime-based method choice. The initial test was for prespecified
  rules. Later variants are exploratory. All results use modeled costs and the same factor-alpha
  gate (five Fama–French factors, momentum, reversal and industry momentum). In the config this is the
  {{cfg.decision_scenario}} scenario, the {{cfg.compare_portfolio}} portfolio, wait {{cfg.compare_wait}}, and the {{cfg.decision_factor_set}} factor set.
  Numbers: configs/config.yaml for the splits, the cost schedule and the decision rule.

## Extension: five experiments on the same footing

> Every experiment uses the same stocks, the same trading engine, the same cost model and the same factor gate; only one ingredient changes.

### E1 · Frozen rules

- The paper's exact rules, unchanged, on {{cfg.test_start}}–{{cfg.test_end}}
- Same pairs, trigger and costs; only the period changes

### E2 · Pair selection

- Industry: limit matches to be within the same industry
- Zero crossings: favor pairs that crossed most often
- Correlation: pair stocks whose returns moved most closely
- Cointegration (p < {{cfg.e2_cointegration_pvalue|num2}}): Engle–Granger, one-way and two-way, and Johansen
- Copula: open when one stock is unusually cheap relative to its partner

### E3 · Machine-learning ranking

- Predicts each candidate pair's net six-month return; trades the top 20
- Elastic net, logit, random forest, LightGBM, small neural net
- Trained only on finished past cohorts; best model chosen on validation

### E4 · Stability exit  |  E5 · Regime choice

- E4: close and lock a pair when its relationship breaks (four trailing signals)
- E5: in each volatility and trend regime, use the E2 method that did best in past cohorts

  [1:10] Walk the grid left to right. E1 asks whether the profit decayed. E2 changes only how pairs
  are picked: industry, zero crossings, correlation, Engle–Granger and Johansen cointegration, and
  a copula rule. E3 replaces the distance rank with a learned score; training stops seven months before
  each ranking date so no label overlaps the future. E4 closes pairs whose relationship breaks
  mid-window, and E5 switches among the E2 methods by market regime using only finished cohorts.
  Numbers: configs/config.yaml; results/extension/e2/tables/configs_tried.csv.

## Extension Results: the original rule decays and loses

> After 2002 the gross top-20 return is {{ext.e1.2003_2026.s1.committed|pct2}} committed and {{ext.e1.2003_2026.s1.employed|pct2}} employed; after modeled costs both are negative.

| Top 20, wait one, monthly mean | S1 gross | S2 + spread, commission | S3 + borrow |
|---|---|---|---|
| Replication {{cfg.replication_start_year}}–{{cfg.replication_end_year}}, committed | {{ext.rep.1963_2002.s1.committed|pct2}} | {{ext.rep.1963_2002.s2.committed|pct2}} | {{ext.rep.1963_2002.s3.committed|pct2}} |
| Replication {{cfg.replication_start_year}}–{{cfg.replication_end_year}}, employed | {{ext.rep.1963_2002.s1.employed|pct2}} | {{ext.rep.1963_2002.s2.employed|pct2}} | {{ext.rep.1963_2002.s3.employed|pct2}} |
| E1 2003–2026, committed | {{ext.e1.2003_2026.s1.committed|pct2}} | {{ext.e1.2003_2026.s2.committed|pct2}} | {{ext.e1.2003_2026.s3.committed|pct2}} |
| E1 2003–2026, employed | {{ext.e1.2003_2026.s1.employed|pct2}} | {{ext.e1.2003_2026.s2.employed|pct2}} | {{ext.e1.2003_2026.s3.employed|pct2}} |

- Break-even spread (the trading cost that wipes out the profit): {{ext.breakeven.1960s|num1}} bp (1960s), {{ext.breakeven.1990s|num1}} (1990s), {{ext.breakeven.2000s|num1}} (2000s), {{ext.breakeven.2010s|num1}} (2010s), {{ext.breakeven.2020s|num1}} (2020s)
- The paper's own estimate was {{ext.breakeven.paper|num0}} bp; today the profit is smaller than the spread
- Net alpha after factors, 2003–2026: {{ext.e1.2003_2026.s3.alpha|pct2}} (t {{ext.e1.2003_2026.s3.t|num2}})
- Even {{cfg.replication_start_year}}–{{cfg.replication_end_year}} turns negative under our modeled costs (net alpha {{ext.rep.1963_2002.s3.alpha|pct2}})

![Break-even effective spread by decade, top 20 employed, against the paper's {{ext.breakeven.paper|num0}} bp](results/extension/compare/figures/breakeven_by_decade.png)

  [1:10] This is the slide to remember. Read E1's gross row against the replication's, then follow
  the ladder to S3. The figure shows why: the spread a trader can afford to pay shrinks decade by
  decade until it is below zero in the 2020s. Even in sample, the replication's net S3 alpha is
  negative (t {{ext.rep.1963_2002.s3.t|num2}}) once modeled costs are charged, partly because commissions were fixed and
  high before 1975. Numbers:
  results/extension/compare/tables/master.csv and breakeven.csv; the figure is
  results/extension/compare/figures/breakeven_by_decade.png.

## Extension Results: no tested method cleared the net-alpha gate

> No method cleared t ≥ {{cfg.decision_alpha_t|num2}} after modeled costs. Exploratory correlation earned +{{ext.e2.correlation.test.s3.committed|pct2}} monthly on committed capital (alpha t = {{ext.e2.correlation.test.s3.t|num2}}).

| Top 20, wait one | Gross (S1), committed | Net (S3): committed / employed | Net alpha (t), employed |
|---|---|---|---|
| Replication {{cfg.replication_start_year}}–{{cfg.replication_end_year}} (in sample) | {{ext.rep.1963_2002.s1.committed|pct2}} | {{ext.rep.1963_2002.s3.committed|pct2}} / {{ext.rep.1963_2002.s3.employed|pct2}} | {{ext.rep.1963_2002.s3.alpha|pct2}} ({{ext.rep.1963_2002.s3.t|num2}}) |
| Distance (paper) | {{ext.e2.distance.test.s1.committed|pct2}} | {{ext.e2.distance.test.s3.committed|pct2}} / {{ext.e2.distance.test.s3.employed|pct2}} | {{ext.e2.distance.test.s3.alpha|pct2}} ({{ext.e2.distance.test.s3.t|num2}}) |
| Industry | {{ext.e2.industry.test.s1.committed|pct2}} | {{ext.e2.industry.test.s3.committed|pct2}} / {{ext.e2.industry.test.s3.employed|pct2}} | {{ext.e2.industry.test.s3.alpha|pct2}} ({{ext.e2.industry.test.s3.t|num2}}) |
| Zero crossings | {{ext.e2.zero_crossings.test.s1.committed|pct2}} | {{ext.e2.zero_crossings.test.s3.committed|pct2}} / {{ext.e2.zero_crossings.test.s3.employed|pct2}} | {{ext.e2.zero_crossings.test.s3.alpha|pct2}} ({{ext.e2.zero_crossings.test.s3.t|num2}}) |
| Cointegration (EG) | {{ext.e2.cointegration.test.s1.committed|pct2}} | {{ext.e2.cointegration.test.s3.committed|pct2}} / {{ext.e2.cointegration.test.s3.employed|pct2}} | {{ext.e2.cointegration.test.s3.alpha|pct2}} ({{ext.e2.cointegration.test.s3.t|num2}}) |
| Copula | {{ext.e2.copula.test.s1.committed|pct2}} | {{ext.e2.copula.test.s3.committed|pct2}} / {{ext.e2.copula.test.s3.employed|pct2}} | {{ext.e2.copula.test.s3.alpha|pct2}} ({{ext.e2.copula.test.s3.t|num2}}) |
| Correlation (post-test) | {{ext.e2.correlation.test.s1.committed|pct2}} | {{ext.e2.correlation.test.s3.committed|pct2}} / {{ext.e2.correlation.test.s3.employed|pct2}} | {{ext.e2.correlation.test.s3.alpha|pct2}} ({{ext.e2.correlation.test.s3.t|num2}}) |
| Two-way EG (post-test) | {{ext.e2.cointegration_two_way.test.s1.committed|pct2}} | {{ext.e2.cointegration_two_way.test.s3.committed|pct2}} / {{ext.e2.cointegration_two_way.test.s3.employed|pct2}} | {{ext.e2.cointegration_two_way.test.s3.alpha|pct2}} ({{ext.e2.cointegration_two_way.test.s3.t|num2}}) |
| Johansen (post-test) | {{ext.e2.johansen.test.s1.committed|pct2}} | {{ext.e2.johansen.test.s3.committed|pct2}} / {{ext.e2.johansen.test.s3.employed|pct2}} | {{ext.e2.johansen.test.s3.alpha|pct2}} ({{ext.e2.johansen.test.s3.t|num2}}) |
| ML ranking ({{ext.e3.chosen.model}}) | {{ext.e3.test.s1.committed|pct2}} | {{ext.e3.test.s3.committed|pct2}} / {{ext.e3.test.s3.employed|pct2}} | {{ext.e3.test.s3.alpha|pct2}} ({{ext.e3.test.s3.t|num2}}) |
| Stability exit (diagnostic) | {{ext.e4.test.s1.committed|pct2}} | {{ext.e4.test.s3.committed|pct2}} / {{ext.e4.test.s3.employed|pct2}} | {{ext.e4.test.s3.alpha|pct2}} ({{ext.e4.test.s3.t|num2}}) |
| Regime choice (post-test) | {{ext.e5.test.s1.committed|pct2}} | {{ext.e5.test.s3.committed|pct2}} / {{ext.e5.test.s3.employed|pct2}} | {{ext.e5.test.s3.alpha|pct2}} ({{ext.e5.test.s3.t|num2}}) |

- ML beats distance by {{ext.e3.diff.net_s3.committed.mean|pct2}} a month net, committed (t {{ext.e3.diff.net_s3.committed.t|num2}}), yet its own net return is about zero
- Zero crossings led gross returns; post-test correlation led net returns
- The stability exit gives up more gains than losses it avoids; regime choice almost always picks zero crossings

  [1:10] Read the last column against the {{cfg.decision_alpha_t|num2}} bar: {{ext.compare.passing}} of the {{ext.compare.n_series}} test series pass. Then the
  nuance: better selection does help relative to the paper's distance rank, which is why the ML
  difference is significant, but the improvement only lifts a losing strategy to roughly zero. Correlation
  earned +{{ext.e2.correlation.test.s3.committed|pct2}} a month on committed capital after modeled costs, but its alpha t-stat was
  {{ext.e2.correlation.test.s3.t|num2}}. It was added after the first test, so it is exploratory, not independent confirmation.
  The stability exit is also diagnostic. The first row is the replication period for comparison: in sample
  the strategy earned a large gross return; after 2002 even the best rule earns a fraction of it. Numbers:
  results/extension/compare/tables/master.csv and answer.md;
  results/extension/e3/tables/difference_vs_distance.csv. The appendix has every method in detail.

## Gaps and next steps

> The result is a well-tested negative one; these are the limits we know about and the work that would test them.

### Gaps

- Replication scores {{score.value}} of {{score.cells}} on the cell check; the paper's reversal factor can't be reconstructed
- Costs are modeled from daily data, not measured from quotes
- Three E2 rules and regime choice were added after the first test run
- The ML model won on validate by a thin Sharpe margin ({{ext.e3.validate.margin|num2}}), and its scores barely track realized returns (rank IC {{ext.e3.rank_ic|num4}})
- Risk metrics and crisis stress tests were left out of scope

### Next steps

- Intraday execution with TAQ quotes to measure, not model, the spread
- A news filter: skip divergences caused by firm-specific news
- Cost-aware entry: open only when expected convergence beats the spread
- Multiple-testing corrections across methods; other markets; re-test on post-2026 data

  [0:35] Say what we would do next. The two biggest open questions are costs and selection:
  measure the spread directly with intraday quotes, and only trade pairs whose expected convergence
  is larger than it. Intraday execution and a news filter were in our original proposal and remain
  the natural next steps. Numbers: eval/score.json; results/extension/e3/tables/validate_scores.csv
  and rank_ic.csv.

## Conclusions: no method cleared the net-alpha gate

> We replicated the paper’s headline gross return. From Jan 2003 to Mar 2026, no tested method cleared the net-alpha gate after modeled costs.

### What the paper did

- Paired stocks by price distance and traded {{cfg.entry_sigma|num0}}σ divergences
- Top 20 earned {{paper.t1.top20.w1.employed.mean|pct2}} a month (t {{paper.t1.top20.w1.employed.t|num2}}), not explained by known factors
- We replicated it: {{rep.t1.top20.w1.employed.mean|pct2}} against {{paper.t1.top20.w1.employed.mean|pct2}}, alpha {{rep.t4.top20.alpha|pct2}} (t {{rep.t4.top20.t_alpha|num2}}), and the post-1988 decline

### What our extension found

- {{cfg.test_start}}–{{cfg.test_end}} gross return: {{ext.e1.2003_2026.s1.committed|pct2}} committed, {{ext.e1.2003_2026.s1.employed|pct2}} employed
- Net of costs, alpha is {{ext.e1.2003_2026.s3.alpha|pct2}} a month (t {{ext.e1.2003_2026.s3.t|num2}})
- Break-even spread fell from {{ext.breakeven.1960s|num1}} bp (1960s) to {{ext.breakeven.2020s|num1}} bp (2020s)

### Our answer

- These tests do not establish a tradeable edge
- Post-test correlation was positive but exploratory (alpha t = {{ext.e2.correlation.test.s3.t|num2}})
- ML ranks pairs better than distance (+{{ext.e3.diff.net_s3.committed.mean|pct2}} a month net, t {{ext.e3.diff.net_s3.committed.t|num2}}), yet nets about zero

  [0:40] End here, and say it so it stands alone. The paper found that a simple distance rule
  earned about one percent a month and that known factors did not explain it; we rebuilt it from
  CRSP and the headline and its decline replicate. In the extension the original rule’s gross
  return was near zero and its alpha was significantly negative after modeled costs. None of the
  {{ext.compare.n_series}} test series cleared the prespecified net-alpha threshold. Post-test correlation was positive
  but exploratory and below the threshold. Better selection helps relative to the
  paper's rule, but it lifts a losing strategy only to about zero. Numbers: as on slides 4, 7 and 8.

## Appendix: Table 1 in full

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

  [0:00] Backup slide. Walk one row at a time and point at the ordering rather than reading every cell: the top-20
  portfolio is the strongest, waiting a day removes the bounce, and committed capital is the
  conservative book. The residual gap is largest for all pairs, which is where the paper's stock
  population and ours differ most. Numbers: results/replication/tables/table1.csv, rows mean and
  committed_mean in Panels A and B; scripts/paper_cells.json, Table 1 Panels A and B.

## Appendix: Table 4 alphas and Figure 4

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

  [0:00] Backup slide. The factor gate is the paper's own test: a five-factor alpha that stays significant means the
  profit is not just market, size, value, momentum or reversal. Our alpha does stay significant,
  though the level differs because the reversal factor is our reading of an unpublished series.
  Figure 4 carries the paper's common-factor argument: two disjoint portfolios move together, and
  the comovement fades after the break, which is what a dormant common factor looks like. Numbers:
  results/replication/tables/table4.csv, rows intercept and t_intercept;
  results/replication/tables/figure4.csv, the raw and residual correlation rows; and
  scripts/paper_cells.json for Table 4 and Figure 4.

## Appendix: where the replication misses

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

  [0:00] Backup slide. This is the honest slide, so give it time. The score is not a grade on the engine: the level,
  dispersion and composition block earns most of its cells, and most of the loss sits in named
  blocks. The headline score is this run's; the class table and the per-table points are the
  committed WRDS-API check, which the README's vintage block compares with this run cell by cell.
  The reversal factor is unidentified in the paper, which prints neither the series nor its
  construction; we use the losers-only reading its own Table 8 arithmetic implies. The tail-shape
  block is a stock-population problem, not a parameter to tune. Numbers: eval/score.json for the
  score and the mark counts; the class table in report/replication/GAPS.md; and
  report/replication/README.md's exhibit table for the per-table points.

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

## Appendix: E2 pair selection in detail

> The validate rows compare the eight methods on the net S3 top-20 mean; the test rows report each method's net S3 alpha and t against the {{cfg.decision_alpha_t|num2}} gate.

| Method (committed / employed) | Validate net (S3) | Test gross (S1) | Test net (S3) | Net alpha (t), employed |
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


  [0:00] Backup slide. Rules: industry keeps same-SIC legs; zero crossings ranks by formation crossings; cointegration
  screens on an Engle–Granger p-value of {{cfg.e2_cointegration_pvalue|num2}} (two-way: both directions);
  Johansen screens on the trace test at the same level; correlation matches on highest formation return
  correlation; copula uses the Rad–Low–Faff rule on distance pairs. Correlation, two-way Engle–Granger and
  Johansen are flagged added_after_test in results/extension/e2/tables/configs_tried.csv and reported as
  post-test diagnostics. Read zero crossings' test alpha and t against the gate, then the pass column.
  Numbers: results/extension/compare/tables/master.csv, E2 rows; results/extension/e2/tables/configs_tried.csv;
  figure: results/extension/compare/figures/e2_test_cumulative_net_s3.png.

## Appendix: E3 machine-learning ranking in detail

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

  [0:00] Backup slide. The model is only interesting if it beats the paper's distance rank after costs, so the table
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

## Appendix: stability exit and regime choice in detail

> Diagnostics: E4's best active {{ext.e4.chosen.window|num0}}-day monitor does worse than no monitor on train (test net S3 alpha {{ext.e4.test.s3.alpha|pct2}}, t {{ext.e4.test.s3.t|num2}}); post-test E5 regime choice earns {{ext.e5.test.s3.alpha|pct2}} alpha (t {{ext.e5.test.s3.t|num2}}).

| Series, top 20, wait one | Validate S3: committed / employed | Test S1: committed / employed | Test S3: committed / employed | Net alpha (t), employed |
|---|---|---|---|---|
| Distance (baseline) | {{ext.e2.distance.validate.s3.committed|pct2}} / {{ext.e2.distance.validate.s3.employed|pct2}} | {{ext.e2.distance.test.s1.committed|pct2}} / {{ext.e2.distance.test.s1.employed|pct2}} | {{ext.e2.distance.test.s3.committed|pct2}} / {{ext.e2.distance.test.s3.employed|pct2}} | {{ext.e2.distance.test.s3.alpha|pct2}} ({{ext.e2.distance.test.s3.t|num2}}) |
| E4 stability exit (diagnostic) | {{ext.e4.validate.s3.committed|pct2}} / {{ext.e4.validate.s3.employed|pct2}} | {{ext.e4.test.s1.committed|pct2}} / {{ext.e4.test.s1.employed|pct2}} | {{ext.e4.test.s3.committed|pct2}} / {{ext.e4.test.s3.employed|pct2}} | {{ext.e4.test.s3.alpha|pct2}} ({{ext.e4.test.s3.t|num2}}) |
| E5 regime choice (post-test) | {{ext.e5.validate.s3.committed|pct2}} / {{ext.e5.validate.s3.employed|pct2}} | {{ext.e5.test.s1.committed|pct2}} / {{ext.e5.test.s1.employed|pct2}} | {{ext.e5.test.s3.committed|pct2}} / {{ext.e5.test.s3.employed|pct2}} | {{ext.e5.test.s3.alpha|pct2}} ({{ext.e5.test.s3.t|num2}}) |

- E4 diagnostic ({{cfg.entry_sigma|num0}}σ entry; {{ext.e4.chosen.k|num0}} of 4 signals × {{ext.e4.chosen.c|num0}}d over {{ext.e4.chosen.window|num0}}d): all active monitors trail distance on train ({{ext.e4.train.s1.committed|pct2}} vs {{ext.e2.distance.train.s1.committed|pct2}} committed S1), so training picks no monitor.
- E4 test top-20 trades: {{ext.e4.test.share_unstable|pct1}} closed unstable (early-exit diff ${{ext.e4.test.exit_diff|num2}}: +${{ext.e4.test.losses_avoided|num2}} avoided vs -${{ext.e4.test.gains_given_up|num2}} given up) minus ${{ext.e4.test.suspended_payoff|num2}} suspended baseline trades = ${{ext.e4.test.net_after_suspended|num2}} per $1 leg.
- E5 regime choice (post-test addition; {{cfg.e5_min_past_cohorts|num0}}-cohort floor): scores E2 rules on completed same-regime cohorts; test employed gap vs fixed zero crossings is noise (S1 NW t {{ext.e5.test.vs_zc.employed.t|num2}}, net S3 NW t {{ext.e5.test.vs_zc.net_s3.employed.t|num2}}).
- Takeaway, E4: can't tell broken pairs from profitable divergences
- Takeaway, E5: no regime effect; it collapses to zero crossings

  [0:00] Backup slide. E4 is reported as a diagnostic because every active monitor falls below unmonitored distance on
  train; counting both early exits and locked suspended trades, E4 loses trade payoff while shrinking
  the employed denominator. E5 was added after E2's test results were public and closely tracks zero
  crossings on test. Numbers: results/extension/e4/tables/{configs_tried.csv,selection.json,unstable_trades.csv},
  results/extension/e5/tables/{configs_tried.csv,choice_frequencies.csv,comparison_vs_fixed.csv}, and
  results/extension/compare/tables/master.csv.

## Appendix: master test split, top 20, S1 and S3

> Every extension series on the locked test months, top 20, wait one, both capital bases, with the net alpha after factors and its Newey–West t on employed capital.

| Series / method | S1: committed / employed | S3: committed / employed | Net alpha (t), employed |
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

## Appendix A1 · How closely did we reproduce the trading rule?

> We started a new portfolio every month. Pair selection used only data available before trading began.

| Top 20 pairs, one-day wait | Paper | Ours |
|---|---|---|
| Pairs traded per period | {{paper.t2a.top20.pairs}} | {{rep.t2a.top20.pairs}} |
| Round trips per pair | {{paper.t2a.top20.round_trips}} | {{rep.t2a.top20.round_trips}} |
| Months open per pair | {{paper.t2a.top20.time_open}} | {{rep.t2a.top20.time_open}} |
| Entry threshold | {{paper.t2a.top20.trigger}} | {{rep.t2a.top20.trigger}} |

- Form pairs over {{cfg.formation_months}} months. Rank pairs by the sum of squared gaps between normalized total-return paths.
- Trade for {{cfg.trading_months}} months. Buy the laggard and short the leader. The table shows the one-day delay for entry and convergence exits.
- Average returns across active portfolios each month. Use six Newey–West lags for inference.
- We use twice the root mean square of the formation spread about zero. The paper describes two standard deviations.

  [0:00] The number of pairs traded and time open are close to the paper’s. That does not establish identical pair lists. Our average entry threshold is lower than theirs. Centering the formation spread would lower our threshold further.

  See Table 2A, results/replication/tables/table2_panelA.csv and report/replication/METHOD.md, rules 1, 2, 5, 8, 12 and 17.

## Appendix A2 · Does the one-day drop measure the bid–ask spread?

> We replicated both timing rules in Table 1. Waiting can reduce bid–ask bounce and miss real convergence.

| Top 20, before costs | Paper | Ours |
|---|---|---|
| Signal close, employed | {{paper.t1.top20.w0.employed.mean}} | {{rep.t1.top20.w0.employed.mean}} |
| Next close, employed | {{paper.t1.top20.w1.employed.mean}} | {{rep.t1.top20.w1.employed.mean}} |
| Signal close, committed | {{paper.t1.top20.w0.committed.mean}} | {{rep.t1.top20.w0.committed.mean}} |
| Next close, committed | {{paper.t1.top20.w1.committed.mean}} | {{rep.t1.top20.w1.committed.mean}} |

- Panel A trades at the close that triggers entry or exit. Panel B waits one trading day for both entry and convergence exits.
- Employed capital covers open positions. Committed capital reserves funds for all selected pairs.
- The authors infer an effective spread of 81 bp per stock by attributing the entire decline to bid–ask bounce. Actual trading costs remain uncertain.

  [0:00] The two rows for employed capital test execution timing. A stock can move from the bid to the ask even if its underlying value stays flat. A real price gap can also narrow while we wait. The difference between the two returns mixes both effects.

  In section 3.3, the authors use the rounded drop of 54 basis points a month. Over six months that is 324 basis points. Divide by two round trips per pair and two stocks per pair to get 81 basis points per stock. This is an indirect estimate under an extreme assumption. Our monthly decline is about 50 basis points.

  The delayed simulation skips entries if prices have already crossed. Forced exits still happen immediately. See Gatev et al. (2006), pp. 807–808 and 810, src/project/models.py (simulate_cohort) and results/replication/tables/table1.csv.

## Appendix A3 · Does alpha survive a different reversal factor?

> The authors’ exact reversal series was unavailable. Changing our proxy moved monthly alpha by one basis point.

| Reversal specification | Monthly alpha | Newey–West t |
|---|---|---|
| Published regression | {{paper.t4.top20.alpha}} | {{paper.t4.top20.t_alpha}} |
| Replication with prior-month losers less Treasury bills | {{rep.t4.top20.alpha}} | {{rep.t4.top20.t_alpha}} |
| Sensitivity check with French’s short-term reversal factor | {{rep.st_rev.top20.alpha}} | {{rep.st_rev.top20.t_alpha}} |

- Top 20 pairs on employed capital, one-day wait, before costs.
- The four other controls are the market excess return, size, value and momentum.
- Overlapping portfolios can make monthly returns serially correlated, so we use six Newey–West lags.
- These t-statistics test alpha against zero. Testing the decline after 1988 requires a separate test of the difference.

  [0:00] The paper describes a long–short reversal factor based on prior-month returns (p. 813). We could not match its reported volatility, so we compared a proxy suggested by Table 8 with French’s short-term reversal series. The alpha conclusion holds with both. The historical controls differ from the extension’s factor model.

  See Tables 4 and 8 and results/replication/tables/table4.csv and reversal_alternative.csv.

## Appendix A4 · Why does the score differ from the headline result?

> We checked individual estimates and separately reviewed the paper’s economic claims.

| Relative error | Count | Credit per result |
|---|---|---|
| At most 10% | {{score.full}} | Full |
| Above 10% to 25% | {{score.half}} | Half |
| Above 25% | {{score.miss}} | None |

- This run earned {{score.value|num0}} points across {{score.cells}} distinct numerical results.
- The claims review found {{claims.numeric}} close numerical matches, {{claims.substance}} substantive matches, {{claims.partial}} partial matches and {{claims.failed}} failure as stated.
- Some extreme returns and factor loadings differed. For example, with a one-day wait, the best month for the top 20 pairs earned {{rep.t1.top20.w1.employed.max}} in our data and {{paper.t1.top20.w1.employed.max}} in the paper.

  [0:00] The numerical audit compares individual statistics. The separate claims review also considers direction, magnitude and significance. One exception is the top-20 long leg alone, where our alpha was statistically significant and the paper’s was not.

  See eval/score.json for this run, report/replication/CLAIMS.md for the reference review and Table 1B for the maximum. The README explains why marks can differ across data vintages.

## Appendix A5 · Which findings make up the 20 of 24?

> Claim 4 is an interpretation, not a test result; the remaining 24 numbered findings are counted once.

| Paper section | Close numerical match | Same economic conclusion | Partial agreement | Not reproduced |
|---|---|---|---|---|
| Introduction, claims 1–6 | 1 | 2 · 3 · 5 · 6 | — | — |
| Empirical results, claims 7–20 | 7 · 8 · 17 · 19 | 11 · 12 · 13 · 14 · 15 · 18 | 9 · 10 · 20 | 16 |
| Conclusion, claims 21–25 | — | 21 · 22 · 23 · 24 · 25 | — | — |

- Numerical matches: 1 up to 11% annualized; 7 the one-day wait; 8 the implied trading cost; 17 the post-1988 return decline; 19 large-cap robustness.
- Partial agreements: 9 all-pairs net-profit significance; 10 the single-decile size gap; 20 the size of the recall cost.
- Not reproduced as stated: 16 the top-20 long-leg alpha is insignificant in the paper but significant in our replication.

  [0:00] Use this slide when someone asks what the 20 of 24 means. It is not 20 of 24 numerical cells. It is a claim-level review: five claims match closely on numbers and fifteen reach the same economic conclusion. Claim 4 is the paper's temporary-mispricing interpretation, so it is not counted.

  Close numerical matches: 1, annualized excess returns up to 11%; 7, the fall from 1.44% to 0.90% after waiting; 8, the 324 bp six-month drop and 162 bp round-trip cost; 17, the top-20 decline from 118 bp to 38 bp after 1988; 19, profits robust in the top three size deciles.

  Substantive matches: 2, profits exceed conservative cost estimates; 3, pairs profits differ from reversal; 5, a common factor beyond standard risks; 6, positive risk-adjusted returns; 11, profitability in every broad sector; 12, mixed-sector pairs below one half; 13, about twice the S&P 500 return with half to one-third of the risk; 14, five factors explain only a small portion; 15, not negative autocorrelation; 18, positive risk-adjusted returns in both subperiods; 21, profits robust to transaction costs; 22, low market correlation; 23, low SMB/HML sensitivity; 24, risk-adjusted returns persist after 1988; 25, the common factor weakens.

  Partial matches: 9, positive net profits everywhere but weak all-pairs significance; 10, the size mix matches but the paper's single-decile gap does not; 20, profits survive short recalls but the 4–13 bp monthly decline does not hold on every capital basis. Failure: 16, the short-side asymmetry exists, but the top-20 long alpha is significant in our replication. Source: report/replication/CLAIMS.md.
