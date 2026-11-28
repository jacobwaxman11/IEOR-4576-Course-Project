# IEOR 4576: Pairs Trading — Replication and Extension

**Paper.** Gatev, Goetzmann and Rouwenhorst (2006), "Pairs Trading: Performance of a
Relative-Value Arbitrage Rule", *Review of Financial Studies* 19(3), 797-827.

This repository replicates the paper on US equities from CRSP and extends it beyond the paper's
sample. Research logic lives in the importable `src/project/` package, thin scripts run it,
settings live in `configs/config.yaml`, and every reported number is generated from the
repository's own files.

## Team

| Name | University ID |
| --- | --- |
| [Name 1] | [UNI 1] |
| [Name 2] | [UNI 2] |
| [Name 3] | [UNI 3] |
| [Name 4] | [UNI 4] |

<!-- previous README listed: Jared Cohen, Jacob Waxman, Eiko Reisz, and Hao Wang. -->

The four names above are the previous README's list, kept here only so the team can confirm them;
replace the placeholders with the confirmed names and university IDs.

## Summary

**Replication.** The paper's rule is rebuilt from CRSP with its stated sample, universe and
parameters: pairs are formed on the twelve-month normalized price path, the closest pairs are
traded over the next six months when their prices diverge by two standard deviations, and the
resulting portfolios are compared with every number the paper prints about its results. The
paper's conclusions replicate and its tables partly do. The full check is generated from the
repository's own run:

<!-- generated:score -->
**Replication check: 411.0 of 865 weighted cells** (✓ 322, ~ 178, ✗ 365). Source: `eval/score.json`, written by `make benchmark`.
<!-- /generated:score -->

Headline cells from the replication tables:

<!-- generated:replication -->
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

**Extension.** E1 applies the paper's frozen rules, unchanged, to the years after its sample,
2003-2026, and compares the new series with the replication's 1963-2002 series on the same
footing. The factor gate then asks whether the pairs alpha survives Fama and French's five
factors and one-month industry momentum. Both run today:

<!-- generated:e1 -->
E1 runs the paper's frozen rules on the new sample; one-day-wait series, mean monthly return with the Newey-West t in parentheses.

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

<!-- generated:gate -->
Newey-West alpha of the top-20 one-day-wait fully-invested series under each factor set; the t-statistic is in parentheses.

| Factor set | Full sample | Before 1989 | After 1988 |
| --- | --- | --- | --- |
| Table 4 factors, today's archives | 0.89% (t 8.60) | 1.11% (t 8.44) | 0.36% (t 4.26) |
| Table 4 factors, 2005 archives (calibration) | 0.90% (t 8.72) | 1.11% (t 8.48) | 0.37% (t 4.46) |
| FF5 + momentum + reversal | 0.91% (t 8.95) | 1.20% (t 8.58) | 0.39% (t 5.10) |
| FF5 + momentum + reversal + industry momentum | 0.80% (t 7.50) | 1.04% (t 6.54) | 0.39% (t 4.97) |

Source: `results/extension/gate/tables/monthly_returns_gate.csv`.
<!-- /generated:gate -->

The cost model and the two remaining experiments are still being built:

<!-- pending: the cost model S0-S3 (task costs) -->
<!-- pending: E2 refined pair selection (task e2-selection) -->
<!-- pending: E3 ML pair ranking (task e3-ml) -->

## Setup

- Python 3.10 or later; tested on Python 3.12.3.
- From the repository root:

```sh
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
git lfs install
git lfs pull    # about 4.7 GB of committed archives
```

Re-run `pip install -e ".[dev]"` after a change to `pyproject.toml`: Table 4's Ibbotson block
reads the Goyal-Welch workbook through `xlrd`, and without it those cells are left unscored.

## Data

The replication reads three sources:

- **CRSP** daily and monthly stock files, exported from WRDS. These are licensed.
- **Kenneth French's Data Library**: the factor files, the five-factor (2x3) files, momentum and
  short-term reversal, the prior-return portfolios and the industry portfolios the extension uses.
- **Goyal-Welch** predictor data, for Table 4's Ibbotson block.

What is committed, and what is not:

- The CRSP exports, the French archives and the Goyal-Welch workbooks are committed through Git
  LFS (`git lfs pull`, about 4.7 GB). The daily-stock archive is split into lossless parts to fit
  the hosting limit; reassemble it with [`data/raw/crsp/README.md`](data/raw/crsp/README.md).
- [`data/README.md`](data/README.md) is the inventory: coverage, checksums, source URLs and the
  reacquisition queries.
- Licensed data is never committed outside those LFS exports. `.gitignore` keeps WRDS-API pulls
  (`data/raw/wrds_api`), the processed panels (`data/processed/crsp`,
  `data/processed/replication`, `data/processed/extension`), public re-downloads
  (`data/raw/public`) and generated results (`results/**`, `eval/`) out of Git. Hosting the LFS
  exports grants no rights to third-party data.

Re-downloading with your own WRDS credentials:

1. `python scripts/wrds_setup.py` — store the credentials once, outside the repository (a password
   prompt, then `~/.pgpass`). `project.data.wrds_connection()` reads that file and never takes a
   password argument.
2. `python scripts/01_get_data.py` — download every input the replication and the extensions need
   (resumable; `--only` and `--years` narrow it). WRDS pulls land in the git-ignored
   `data/raw/wrds_api/`; public French and Goyal-Welch files land in `data/raw/public/`.
3. `python scripts/02_build_dataset.py` — clean and merge the analysis panel.

A rebuild from the committed LFS archives alone, with no WRDS credentials, is not available yet.

<!-- pending: the LFS-only build path, `--source lfs` in scripts/01_get_data.py (task lfs-inputs) -->

## Environment variables

`src/project/paths.py` resolves every path relative to the checkout; these variables let a
checkout read a shared tree instead. They are all optional.

| Variable | Meaning | Default |
| --- | --- | --- |
| `GGR_SHARED_DATA_RAW` | A shared `data/raw` tree, read only when this checkout has no CRSP directory under `data/raw` and the shared tree has one. | unset: this checkout's own `data/raw` |
| `GGR_SHARED_PROCESSED` | A shared processed CRSP panel, the directory that holds the daily panel. | unset: this checkout's own `data/processed/crsp` |
| `GGR_PROCESSED_DIR` | An explicit processed panel directory (a different data vintage); overrides both defaults and is stamped by `project.data.processed_source_identity`. | unset |
| `GGR_SHARED_REPLICATION` | A shared replication cache root holding `vol_common` and the side caches. | unset: `data/processed/replication` |
| `GGR_SHARED_DATA_ROOT` | A shared `data` tree for factor archives and review caches. | unset: this checkout's own `data` |
| `GGR_VENV_PYTHON` | The interpreter that `run_benchmark` and `score_wrapper` re-exec on. | `sys.executable` (no re-exec) |
| `GGR_REPLICATION` | The replication cache root that `scripts/experiments/conventions_865.py` reads. | unset: `data/processed/replication` |

## Reproduce

<!-- pending: one command that rebuilds everything, `make all` (task Makefile) -->

Until that target lands, run the steps below in order. Run times and peak memory were measured on
a DGX Spark worker with four workers on 2026-11-28; treat them as approximate.

1. `make benchmark` — regenerate the check from the shared cohort caches and score it: about
   2 min 10 s, 1.4 GB peak. Writes `eval/score.json` and
   `results/replication/tables/replication_check.md`; `report/replication/REPLICATION_CHECK.md`
   is the committed copy of that check. A checkout whose caches live elsewhere runs
   `make benchmark PYTHON=$PWD/.venv/bin/python REPL=/path/to/data/processed/replication`.
2. `python scripts/04_extend.py e1 --build --workers 4` — build the new-sample cohorts
   (resumable): about 4 min 7 s, 0.85 GB peak.
3. `python scripts/04_extend.py e1` — aggregate E1 and write its tables and figures: about 4 s.
4. `python scripts/04_extend.py gate` — gate the replication's monthly series on the factor
   models: about 3 s.
5. `make outputs` — regenerate the committed tables and figures and the pages' generated blocks
   from the check: about 12 s, 1.4 GB peak.
6. `make test` — the test suite: about 25 s with warm caches (minutes on a cold or loaded
   machine), 1.5 GB peak.

The initial sample periods, universe, parameters and random seed are recorded in
`configs/config.yaml`.

## Results map

| Script / command | Output files | Exhibit |
| --- | --- | --- |
| `make benchmark` (`scripts/03_replicate.py --steps tables,table3,figure1,check` then `scripts/replication_score.py`) | `eval/score.json`, `results/replication/tables/replication_check.md`, `report/replication/REPLICATION_CHECK.md` (the committed copy) | the cell-by-cell check and its score |
| `python scripts/03_replicate.py --steps tables,table3,figure1` (also run inside `make benchmark` and `make outputs`) | `results/replication/tables/*.csv`, `results/replication/tables/monthly_returns.parquet`, `results/replication/figures/figure1.png`, `results/replication/figures/figure1.json` | Tables 1-5, 7 and 8; Figure 1 |
| `python scripts/replication_figures.py` | `results/replication/figures/figure2.png`, `results/replication/figures/figure3.png`, `results/replication/figures/figure4.png`, `results/replication/figures/figure4_rolling.csv` | Figures 2-4 |
| `make table6` then `python scripts/claims/table6_random_pairs.py --mode report --out-root data/processed/replication/vol_common_t6_book --committed-capital book-share` | `report/replication/claims/TABLE6.md`, `report/replication/claims/TABLE6.csv` | Table 6 |
| `python scripts/claims/table7.py --report report/replication/claims/TABLE7_REGRESSIONS.md --csv report/replication/claims/table7_regressions.csv` | `report/replication/claims/TABLE7_REGRESSIONS.md`, `report/replication/claims/table7_regressions.csv`, `results/replication/tables/table7.csv` | Table 7 |
| `make table9a` then `python scripts/claims/table9a.py --screened data/processed/replication/vol_common_top3_out --baseline results/replication --screened-cache data/processed/replication/vol_common_top3 --baseline-cache data/processed/replication/vol_common` | `report/replication/claims/TABLE9A.csv`, `report/replication/claims/TABLE9A_cohorts.csv`, `report/replication/claims/TABLE9A.md` | Table 9 Panel A |
| `make table9b` | `report/replication/claims/TABLE9B.md`, `report/replication/claims/table9b_results.csv` | Table 9 Panel B |
| `python scripts/docs_sync.py --outputs` | `report/replication/outputs/` (committed copies of the tables and figures above) and the generated stamps in `report/replication/README.md` and `report/replication/COVERAGE.md` | every replication exhibit, as committed |
| `python scripts/04_extend.py e1` | `results/extension/e1/tables/*.csv`, `results/extension/e1/tables/monthly_returns.parquet`, `results/extension/e1/figures/*.png` | E1: the paper's frozen rules on 2003-2026 |
| `python scripts/04_extend.py gate` | `results/extension/gate/tables/monthly_returns_gate.csv`, `results/extension/gate/tables/monthly_returns_gate.md`, `results/extension/gate/figures/monthly_returns_rolling_alpha.png` | the FF5 and industry-momentum factor gate |
| <!-- pending: the cost model S0-S3 (task costs) --> *pending* | — | the cost model, S0-S3 |
| <!-- pending: E2 refined pair selection (task e2-selection) --> *pending* | — | E2, refined pair selection |
| <!-- pending: E3 ML pair ranking (task e3-ml) --> *pending* | — | E3, ML pair ranking |

## Repository structure

```text
IEOR-4576-Course-Project/
├── README.md
├── pyproject.toml
├── Makefile
├── configs/
│   └── config.yaml
├── data/
│   ├── raw/                 # committed LFS archives; WRDS-API pulls stay git-ignored
│   ├── interim/
│   └── processed/
├── src/
│   └── project/
│       ├── paths.py, data.py, features.py, models.py
│       ├── evaluation.py, factors.py, plotting.py
│       └── extension/       # frozen.py (E1), gate.py, and the pending experiments
├── scripts/
│   ├── 01_get_data.py, 02_build_dataset.py
│   ├── 03_replicate.py, replication_figures.py, replication_score.py
│   ├── 04_extend.py
│   ├── docs_sync.py
│   └── claims/              # Table 6, 7, 9A and 9B reports
├── notebooks/
├── results/
│   ├── replication/
│   │   ├── tables/          # git-ignored, rebuilt by make outputs
│   │   └── figures/
│   └── extension/
│       └── <experiment>/
│           ├── tables/
│           └── figures/
├── tests/
└── report/
    ├── replication/         # check, claims, gaps and the committed outputs
    └── ...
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
- **Generated tables and Figures 1-4:** [`report/replication/outputs/`](report/replication/outputs/),
  regenerated by `make outputs`; cell by cell in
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
