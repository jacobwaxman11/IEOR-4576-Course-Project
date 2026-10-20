# Replication check: GGR (2006) Figure 1 and Tables 1-3 (vol_common)

Cells show ours / paper. ✓ within 10% of the paper, ~ within 25%, ✗ further.

Conventions that are our reading of the paper, not its words: fully invested
returns are eq. (2) across the portfolio, the value-weighted return of the long
positions minus that of the short positions, and committed returns scale it by
the share of selected pairs holding a position (this reproduces the paper's own
fully-invested/committed ratios of 1.58-1.81); trading prices continue the formation normalization (GGR Figure 1); a no-trade day
is a day with recorded zero volume, and a stock whose price never moves in the
formation window is excluded.

## Summary

- Figure 1: reproduced
- Table 1: Cells: 88; ✓ 48 (within 10%), ~ 17 (within 25%), ✗ 23.
- Table 2 Panel A: Cells: 24; ✓ 13 (within 10%), ~ 8 (within 25%), ✗ 3.
- Table 2 Panel B: Cells: 40; ✓ 24 (within 10%), ~ 5 (within 25%), ✗ 11.
- Table 3: Cells: 139; ✓ 45 (within 10%), ~ 38 (within 25%), ✗ 56.

## Figure 1 (Kennecott vs Uniroyal, trading Aug 1963 - Jan 1964, no wait)

| check | ours | paper | match |
|---|---|---|---|
| pair formed (rank) | 4 | top 5 | ✓ |
| trades (open day, close day) | [(8, 35), (46, 56), (76, 83), (85, 99), (108, 125)] | [(7, 35), (46, 55), (74, 82), (86, 99), (108, 126)] (read off the chart) | ✓ (±3 days) |
| day-0 levels (formation end) | [1.1006, 1.106] | about 1.10 | ✓ |

Plot: `results/replication/figures/figure1.png`.

## Table 1 Panel A (no wait)

| statistic | top5 | top20 | 101-120 | all |
|---|---|---|---|---|
| mean (fully invested) | 1.31% / 1.31% ✓ | 1.33% / 1.44% ✓ | 1.02% / 1.08% ✓ | 1.05% / 1.10% ✓ |
| nw_se | 0.15% / 0.15% ✓ | 0.13% / 0.12% ✓ | 0.09% / 0.09% ✓ | 0.10% / 0.10% ✓ |
| t_stat | 8.95 / 8.84 ✓ | 10.1 / 11.6 ~ | 11.6 / 11.5 ✓ | 10.8 / 11.2 ✓ |
| median | 1.09% / 1.19% ✓ | 1.25% / 1.23% ✓ | 0.95% / 0.95% ✓ | 0.75% / 0.73% ✓ |
| std | 2.36% / 2.28% ✓ | 1.74% / 1.69% ✓ | 1.60% / 1.54% ✓ | 1.99% / 1.67% ~ |
| skew | 0.324 / 0.62 ✗ | 0.66 / 1.39 ✗ | 0.972 / 1.34 ✗ | 1.28 / 3.42 ✗ |
| kurtosis | 9.38 / 7.81 ~ | 7.12 / 10.5 ✗ | 6.32 / 10.3 ✗ | 16.1 / 25.2 ✗ |
| min | -13.89% / -10.57% ✗ | -7.22% / -6.63% ✓ | -3.86% / -3.86% ✓ | -12.61% / -2.72% ✗ |
| max | 13.05% / 14.72% ~ | 9.81% / 13.30% ✗ | 10.12% / 12.68% ~ | 14.06% / 17.18% ~ |
| share_negative | 0.253 / 0.26 ✓ | 0.177 / 0.15 ~ | 0.262 / 0.21 ~ | 0.243 / 0.17 ✗ |
| mean (committed) | 0.77% / 0.78% ✓ | 0.78% / 0.80% ✓ | 0.66% / 0.68% ✓ | 0.58% / 0.61% ✓ |

## Table 1 Panel B (one-day wait)

| statistic | top5 | top20 | 101-120 | all |
|---|---|---|---|---|
| mean (fully invested) | 0.68% / 0.74% ✓ | 0.82% / 0.90% ✓ | 0.79% / 0.80% ✓ | 0.78% / 0.71% ✓ |
| nw_se | 0.11% / 0.12% ✓ | 0.11% / 0.10% ~ | 0.08% / 0.08% ✓ | 0.09% / 0.09% ✓ |
| t_stat | 5.95 / 6.26 ✓ | 7.75 / 9.29 ~ | 9.77 / 9.4 ✓ | 8.45 / 7.92 ✓ |
| median | 0.56% / 0.70% ~ | 0.77% / 0.69% ~ | 0.74% / 0.69% ✓ | 0.54% / 0.41% ✗ |
| std | 2.10% / 2.10% ✓ | 1.54% / 1.53% ✓ | 1.49% / 1.44% ✓ | 1.87% / 1.58% ~ |
| skew | 0.00932 / 0.34 ✗ | 0.148 / 1.45 ✗ | 0.395 / 0.98 ✗ | 1.02 / 3.32 ✗ |
| kurtosis | 13.6 / 10.6 ✗ | 7.14 / 16.1 ✗ | 4.28 / 7.78 ✗ | 15.6 / 25.7 ✗ |
| min | -15.18% / -12.63% ~ | -8.13% / -8.22% ✓ | -3.98% / -4.27% ✓ | -12.34% / -2.95% ✗ |
| max | 13.44% / 14.35% ✓ | 7.61% / 13.49% ✗ | 7.00% / 10.46% ✗ | 12.47% / 16.32% ~ |
| share_negative | 0.354 / 0.35 ✓ | 0.283 / 0.23 ~ | 0.291 / 0.28 ✓ | 0.297 / 0.32 ✓ |
| mean (committed) | 0.40% / 0.46% ~ | 0.48% / 0.52% ✓ | 0.51% / 0.50% ✓ | 0.43% / 0.40% ✓ |

Cells: 88; ✓ 48 (within 10%), ~ 17 (within 25%), ✗ 23.

## Table 2 Panel A (one-day wait)

| statistic | top5 | top20 | 101-120 | all |
|---|---|---|---|---|
| avg_price_deviation_trigger | 0.033 / 0.0476 ✗ | 0.0415 / 0.0528 ~ | 0.0679 / 0.0756 ~ | 0.165 / 0.169 ✓ |
| avg_pairs_traded_per_period | 4.8 / 4.81 ✓ | 19.5 / 19.3 ✓ | 19.6 / 19.4 ✓ | 1.9e+03 / 1.94e+03 ✓ |
| avg_round_trips_per_pair | 2.31 / 2.02 ~ | 2.17 / 1.96 ~ | 1.9 / 1.78 ✓ | 1.7 / 1.62 ✓ |
| std_round_trips_per_pair | 0.829 / 0.62 ✗ | 0.481 / 0.4 ~ | 0.307 / 0.27 ~ | 0.168 / 0.16 ✓ |
| avg_time_open_months | 3.79 / 3.75 ✓ | 3.91 / 3.76 ✓ | 4.13 / 3.98 ✓ | 4.05 / 3.97 ✓ |
| std_time_open_months | 0.821 / 0.8 ✓ | 0.502 / 0.45 ~ | 0.448 / 0.38 ~ | 0.311 / 0.17 ✗ |

Cells: 24; ✓ 13 (within 10%), ~ 8 (within 25%), ✗ 3.

## Table 2 Panel B (composition)

| statistic | top5 | top20 | 101-120 | all |
|---|---|---|---|---|
| avg_size_decile | 3.28 / 2.54 ✗ | 3.08 / 2.71 ~ | 3.2 / 3.41 ✓ | 4.65 / 4.57 ✓ |
| weight_top3_deciles | 0.683 / 0.78 ~ | 0.698 / 0.74 ✓ | 0.634 / 0.58 ✓ | 0.405 / 0.4 ✓ |
| weight_top5_deciles | 0.839 / 0.91 ✓ | 0.875 / 0.91 ✓ | 0.835 / 0.79 ✓ | 0.624 / 0.62 ✓ |
| share_mixed_decile_pairs | 0.659 / 0.66 ✓ | 0.678 / 0.69 ✓ | 0.73 / 0.75 ✓ | 0.811 / 0.82 ✓ |
| avg_decile_diff_mixed_pairs | 1.67 / 0.97 ✗ | 1.74 / 0.97 ✗ | 2.16 / 0.97 ✗ | 2.64 / 0.98 ✗ |
| weight_utilities | 0.587 / 0.72 ~ | 0.686 / 0.71 ✓ | 0.311 / 0.32 ✓ | 0.0903 / 0.08 ~ |
| weight_transportation | 0.0131 / 0.02 ✗ | 0.0117 / 0.02 ✗ | 0.0187 / 0.02 ✓ | 0.0297 / 0.03 ✓ |
| weight_financials | 0.168 / 0.11 ✗ | 0.154 / 0.13 ~ | 0.26 / 0.26 ✓ | 0.15 / 0.16 ✓ |
| weight_industrials | 0.232 / 0.15 ✗ | 0.148 / 0.14 ✓ | 0.41 / 0.4 ✓ | 0.73 / 0.73 ✓ |
| share_mixed_sector_pairs | 0.142 / 0.2 ✗ | 0.139 / 0.22 ✗ | 0.399 / 0.44 ✓ | 0.308 / 0.33 ✓ |

Cells: 40; ✓ 24 (within 10%), ~ 5 (within 25%), ✗ 11.

## Table 3 stocks per cohort

| sector | ours / paper |
|---|---|
| Utilities | 161 / 156 ✓ |
| Transportation | 61.3 / 61 ✓ |
| Financials | 352 / 371 ✓ |
| Industrials | 1.73e+03 / 1.73e+03 ✓ |

## Table 3: Utilities (fully invested, one-day wait)

| statistic | top5 | top20 | 101-120 | all |
|---|---|---|---|---|
| mean | 1.01% / 0.91% ~ | 1.24% / 1.08% ~ | 0.64% / 0.93% ✗ | 1.07% / 1.04% ✓ |
| t_stat | 8.23 / 7.37 ~ | 10.6 / 10.3 ✓ | 3.1 / 6.11 ✗ | 9.03 / 10.5 ~ |
| median | 0.92% / 0.83% ~ | 1.09% / 0.94% ~ | 0.63% / 0.66% ✓ | 1.01% / 0.97% ✓ |
| std | 2.11% / 2.15% ✓ | 1.68% / 1.65% ✓ | 3.37% / 2.64% ✗ | 1.77% / 1.47% ~ |
| skew | -0.549 / 0.44 ✗ | 0.575 / 0.76 ~ | 1.15 / 0.66 ✗ | 0.503 / 1.39 ✗ |
| kurtosis | 11.3 / 13.7 ~ | 10 / 12.4 ~ | 14.4 / 5.52 ✗ | 7.56 / 12.7 ✗ |
| min | -14.95% / -12.35% ~ | -8.70% / -8.75% ✓ | -11.91% / -7.87% ✗ | -6.19% / -3.52% ✗ |
| max | 9.76% / 16.56% ✗ | 10.46% / 12.73% ~ | 25.66% / 12.13% ✗ | 10.19% / 12.88% ~ |
| share_negative | 0.316 / 0.28 ~ | 0.179 / 0.19 ✓ | 0.359 / 0.35 ✓ | 0.203 / 0.18 ~ |

## Table 3: Transportation (fully invested, one-day wait)

| statistic | top5 | top20 | all |
|---|---|---|---|
| mean | 0.91% / 0.50% ✗ | 0.75% / 0.58% ✗ | 0.72% / 0.44% ✗ |
| t_stat | 5.47 / 2.98 ✗ | 5.73 / 4.26 ✗ | 5.63 / 3.07 ✗ |
| median | 0.88% / 0.59% ✗ | 0.66% / 0.55% ~ | 0.58% / 0.34% ✗ |
| std | 3.72% / 3.89% ✓ | 2.76% / 2.94% ✓ | 2.77% / 2.87% ✓ |
| skew | 0.0638 / -0.5 ✗ | 0.0985 / -0.11 ✗ | 0.478 / 0.53 ✓ |
| kurtosis | 3.1 / 4.98 ✗ | 3.89 / 5 ~ | 4.14 / 5.89 ✗ |
| min | -9.01% / -19.57% ✗ | -10.56% / -12.47% ~ | -7.72% / -12.53% ✗ |
| max | 12.28% / 10.96% ~ | 9.60% / 11.10% ~ | 12.21% / 13.56% ✓ |
| share_negative | 0.384 / 0.44 ~ | 0.399 / 0.42 ✓ | 0.388 / 0.44 ~ |

## Table 3: Financials (fully invested, one-day wait)

| statistic | top5 | top20 | 101-120 | all |
|---|---|---|---|---|
| mean | 0.66% / 0.68% ✓ | 0.79% / 0.78% ✓ | 1.05% / 0.85% ~ | 0.84% / 0.73% ~ |
| t_stat | 4.74 / 4.79 ✓ | 7.63 / 7.6 ✓ | 9.3 / 7.12 ✗ | 8.7 / 7.62 ~ |
| median | 0.58% / 0.56% ✓ | 0.72% / 0.61% ~ | 1.01% / 0.66% ✗ | 0.70% / 0.51% ✗ |
| std | 2.73% / 2.60% ✓ | 1.86% / 1.79% ✓ | 1.91% / 2.36% ~ | 1.84% / 1.81% ✓ |
| skew | 0.402 / 0.81 ✗ | 0.114 / 0.61 ✗ | 0.97 / 1.98 ✗ | 0.853 / 2.64 ✗ |
| kurtosis | 7.93 / 6.37 ~ | 5.99 / 6.48 ✓ | 6.62 / 18.3 ✗ | 6.71 / 21.2 ✗ |
| min | -12.47% / -8.20% ✗ | -8.03% / -7.81% ✓ | -3.98% / -10.05% ✗ | -5.77% / -4.45% ✗ |
| max | 16.12% / 14.93% ✓ | 9.91% / 10.64% ✓ | 10.31% / 19.58% ✗ | 11.21% / 17.21% ✗ |
| share_negative | 0.395 / 0.4 ✓ | 0.319 / 0.33 ✓ | 0.256 / 0.32 ~ | 0.3 / 0.34 ~ |

## Table 3: Industrials (fully invested, one-day wait)

| statistic | top5 | top20 | 101-120 | all |
|---|---|---|---|---|
| mean | 0.45% / 0.49% ✓ | 0.62% / 0.61% ✓ | 0.85% / 0.66% ✗ | 0.78% / 0.71% ✓ |
| t_stat | 2.97 / 4.11 ✗ | 7.28 / 6.93 ✓ | 8.78 / 6.8 ✗ | 7.67 / 7.52 ✓ |
| median | 0.57% / 0.29% ✗ | 0.62% / 0.55% ~ | 0.80% / 0.55% ✗ | 0.54% / 0.40% ✗ |
| std | 2.53% / 2.36% ✓ | 1.67% / 1.60% ✓ | 1.86% / 1.82% ✓ | 2.07% / 1.67% ~ |
| skew | -0.989 / 0.4 ✗ | -0.168 / 0.43 ✗ | 0.648 / 0.94 ✗ | 1.04 / 2.97 ✗ |
| kurtosis | 10.2 / 4.94 ✗ | 6.88 / 4.75 ✗ | 5.24 / 7.65 ✗ | 16.4 / 20.9 ~ |
| min | -16.93% / -10.02% ✗ | -6.69% / -4.79% ✗ | -4.65% / -5.41% ~ | -13.79% / -3.43% ✗ |
| max | 10.81% / 10.55% ✓ | 9.77% / 8.02% ~ | 9.67% / 11.62% ~ | 14.35% / 16.07% ~ |
| share_negative | 0.382 / 0.42 ✓ | 0.34 / 0.36 ✓ | 0.293 / 0.35 ~ | 0.31 / 0.34 ✓ |

Cells: 139; ✓ 45 (within 10%), ~ 38 (within 25%), ✗ 56.
