# Raw data and acquisition records

The repository includes all 26 acquired raw download files, represented by 28
Git LFS objects because one archive is split into three parts. Sixteen archives are from the
[Kenneth French Data Library](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html),
stored with Git LFS. Source attribution and original archive contents are preserved.

| Location | Included in GitHub | Coverage / purpose |
| --- | --- | --- |
| `raw/french/` | 13 ZIP archives | Current factors and comparison portfolios through August 2026; FF5 (2x3) factors, 49 industry portfolios (monthly and daily) through September 2026 and the 49-industry SIC definitions, added for the extension |
| `raw/french_legacy_202412/` | 8 ZIP archives | December 2024 legacy FIZ snapshots for sensitivity checks |
| `metadata/` | Manifests, validation summaries and source URLs | File sizes, SHA-256 checksums, schema and date coverage for all acquired datasets |
| `metadata/queries/` | 4 SQL exports and 3 JSON query records | Reacquisition of the seven WRDS exports with an authorized subscription |
| `raw/crsp/` | Seven exports represented by nine LFS objects | Six core CRSP archives plus DFSCX monthly returns; the daily-stock archive is split into three lossless parts |
| `raw/goyal_welch/` | Three LFS objects | Two source workbooks and their accompanying paper; original download URLs are in the manifest |

Each French vintage contains monthly and daily versions of the Fama–French
three factors, momentum, short-term reversal, and ten prior-month-return portfolios.
The factors are supplied in percent. A historical archive is not the same as the
authors' original database vintage.

## Retrieve the committed archives

Install [Git LFS](https://git-lfs.com/) once, then run from the repository root:

```sh
git lfs install
git lfs pull
```

The full LFS download is approximately 4.67 GB. Reassemble the daily-stock archive
using [the CRSP instructions](raw/crsp/README.md), which requires another 4.42 GB
of disk space. The assembled archive must match its original SHA-256 checksum.

Check the actual archive bytes against `french_manifest.json` and
`french_legacy_202412_manifest.json`. Plain Git blobs contain LFS pointers, so a
clone without LFS hydration will not contain the ZIP bytes yet.

## Build every pipeline input from the committed files

Hydrated LFS objects are the only input the pipeline needs; no WRDS account,
network access or shared data tree is required. From the repository root:

```sh
git lfs install
git lfs pull
make data
```

`make data` runs `scripts/01_get_data.py --source lfs` (the default source) and
then `scripts/02_build_dataset.py --sic-cache`. The first step assembles the
daily-stock archive from its three committed parts and verifies every part's
size and SHA-256 plus the assembled archive's SHA-256 against
`metadata/daily_stocks_storage_parts.json`; a corrupted part aborts the build
before anything is read. It then builds, under the git-ignored
`data/raw/wrds_api/`, every table the replication reads:

| output | built from | rows |
| --- | --- | ---: |
| `daily_stocks/{1961..2026}.parquet` | the assembled daily archive | 102,433,386 |
| `security_info_header.parquet` | the last header record of each security | 40,427 |
| `daily_indexes.parquet` | `raw/crsp/daily_indexes_1961_2026q2.csv.gz` | 16,481 |
| `delisting.parquet` | `raw/crsp/delisting_1961_2026q2.csv.gz` | 29,727 |
| `monthly_stocks.parquet` | `raw/crsp/monthly_stocks_1961_2026q2.csv.gz` | 4,946,816 |
| `dfscx_monthly.parquet` | `raw/crsp/dfscx_monthly_1981_2026q2.csv` | 535 |
| `sp500_monthly.parquet` | the Goyal-Welch workbook, `CRSP_SPvw`/`CRSP_SPvwx` | 540 |
| `treasuries_monthly.parquet` | the Goyal-Welch workbook, `Rfree` | 540 |

The second step builds the processed yearly panel in
`data/processed/crsp/daily/` (66 files, 1961-2026) and the panel-derived SIC
fallback cache the cohort build reads. Both directories are git-ignored.

The build makes these substitutions, because the browser exports do not carry
the WRDS-view columns:

- `dlycumfacpr` is reconstructed from `dlyfacprc` (a running product of the
  daily price factor, anchored at each security's first row). `dlycumfacshr` is
  reconstructed from the separate distributions export as a running product of
  `1 + disfacshr` on each ex-date. Both reproduce the WRDS view up to rounding;
  `dlycumfacshr` is what the recall adjustment multiplies volume by, and only
  relative values matter there.
- The security header is the last non-delisting record per security, preferring
  the row the export flags as `SecurityHdrFlg = Y`. The three view-only columns
  the pipeline never reads (`uesindustry`, `nasdcompno`, `nasdissuno`) are
  written as nulls.
- The monthly export has no `mthcumfacpr`/`mthcumfacshr`; both are written as
  nulls. No reader uses them. The export also repeats a few security-months
  whose two rows differ in the security-info columns; both rows are kept, as
  the reference does. Returns and capitalisations carry the six and two
  decimals the export prints.
- `dlynumtrd` is not in the browser export (it is blank); it is written as null.
  No reader uses it.
- Table 4's Ibbotson factors come from the Goyal-Welch workbook: `CRSP_SPvw` and
  `CRSP_SPvwx` for the value- and equal-weighted market return and `Rfree` for
  the 30-day rate.
- The daily export ends 2026-03-31 while the monthly export runs to 2026-06-30.
  The scored replication sample ends in 2002, so this does not affect any
  reported number.
- The committed Goyal-Welch workbook is the 2005 original, so the Ibbotson
  substitution stops in 2005-12 (540 months); every month Table 4 uses is
  covered. Its `CRSP_SPvw`/`Rfree` differ from the newer vintage the reference
  uses by at most 1.2e-3 (mean 3.4e-5).
- The committed DFSCX export prints six-decimal returns; the reference carries
  the unrounded values, so 531 of 535 months differ by at most 5e-7.

The rebuilt tables match the shipped reference where the pipeline reads them.
Across 102,433,386 daily rows, the 66 yearly files have the same rows, permnos
and first/last dates as the reference for 1961-2025 (2026 stops in March here);
`dlyret`/`dlyretx` differ by at most 1e-6 on 1.7% of rows (the export prints six
decimals), `dlycap` by at most 0.01 on 0.4% (two decimals) and `dlyfacprc` by at
most 1e-6 on 138 rows. The other 34 columns are identical. `dlycumfacpr` and
`dlycumfacshr` differ from the view by a constant factor for 98-99% of
securities (the anchor is the security's first row in the archive, so splits
before 1961 are not recoverable) and by at most 1.4e-5 relative otherwise; every
ratio the pipeline forms cancels the constant. The processed panel (93,435,343
rows) inherits only those two columns' rounding (`ret` on 1.7% of rows at 1e-6,
`cap` on 0.2% at 0.01) and is otherwise identical, `terminal`, `siccd`, `exch`,
`tr`, `prc_ok`, `vol_zero`, `vol_pos`, `common` and `ns` included. Per-year
counts and per-column hashes of the sorted `(permno, date)` values are in
`metadata/lfs_inputs_check.json`.

Timings from a full build on a 6-core worker (3 GiB memory cap), with
`/usr/bin/time -v` around each step:

| step | wall time | peak RSS |
| --- | ---: | ---: |
| `01_get_data.py --source lfs` (all eight inputs) | 11m14s | 1.63 GB |
| of which: assemble and verify the daily archive | 6.0s | 0.12 GB |
| of which: daily stocks (102.4M rows, 66 files) | 9m31s | 1.33 GB |
| of which: monthly stocks (4.9M rows) | 1m36s | 1.56 GB |
| `02_build_dataset.py --sic-cache` (66 panel files) | 1m12s to 5m06s | 1.97 GB |
| **`make data`, end to end** | **about 12 minutes** | **1.97 GB** |

The WRDS downloader remains available for reacquisition:
`python scripts/01_get_data.py --source wrds` (see `metadata/queries/` and the
credential notes below). `make build-data` is an alias for `make data`.

## Reacquire data from their sources

Use the SQL/query parameters in `metadata/queries/` with your own authorized
WRDS account. Do not share credentials. WRDS query-result links expire and may
only be accessible to their original owner; the durable reproduction inputs are
the query definitions, field lists and date ranges. Updated vendor releases can
produce different observations and checksums.

The daily/monthly stock query JSON files are transcribed from saved WRDS query
pages. Raw browser captures, personal account paths and temporary download links
are not published. The associated source captures remain in the acquisition
workspace. Goyal–Welch public source URLs are recorded in
`metadata/goyal_welch_download.json`. Third-party rights and attribution remain
with the original providers; no new data license is granted by this repository.

[WRDS's download policy](https://wrds-www.wharton.upenn.edu/pages/about/data-download-and-analysis-policy/)
requires private storage and adherence to vendor licenses. Public hosting of
these files does not change those requirements or grant additional rights.
Preserve raw files unchanged and consult the provider terms before using or
redistributing them.

See the [full data inventory](../report/DATA_REQUIREMENTS.md) and
[Table 4 source investigation](../report/IBBOTSON_DATA_SOURCES.md). Exact pre-1982
SBBI small-stock data remain missing, and exact EnCorr-vintage equivalence has
not been established. Acquisition checks do not constitute a completed replication.
