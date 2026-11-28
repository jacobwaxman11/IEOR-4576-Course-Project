# CRSP raw downloads

Run `git lfs pull` from the repository root to obtain the LFS objects. Six exports
are stored intact. The daily-stock gzip archive is stored as three consecutive
binary parts because its 4,418,976,684 bytes exceed GitHub's individual-account
LFS per-file limit. Each part is smaller than 2 GB. The parts are not standalone
gzip files; concatenate them before reading the archive.

From the repository root:

```sh
cat data/raw/crsp/daily_stocks_1961_2026q1.csv.gz.part-001 \
    data/raw/crsp/daily_stocks_1961_2026q1.csv.gz.part-002 \
    data/raw/crsp/daily_stocks_1961_2026q1.csv.gz.part-003 \
    > data/raw/crsp/daily_stocks_1961_2026q1.csv.gz
shasum -a 256 data/raw/crsp/daily_stocks_1961_2026q1.csv.gz
gzip -t data/raw/crsp/daily_stocks_1961_2026q1.csv.gz
```

Expected SHA-256:

```text
345fcf6bb2473ded89377e18aa8b15ecf79dd3942d71fdeb8e3bdd7d3faab057
```

The assembled file is ignored by Git to avoid storing a duplicate object.
Allow approximately 4.42 GB of additional disk space for reassembly. Part checksums
and the exact original size are in `data/metadata/daily_stocks_storage_parts.json`.
Raw source bytes have not been cleaned, recompressed or otherwise changed.

## Reassemble and import in one step

From the repository root, `make data` (equivalently
`python scripts/01_get_data.py --source lfs`) performs the concatenation, the
per-part and whole-archive checksum verification and the import into per-year
Parquet. It refuses a part whose size or SHA-256 does not match
`data/metadata/daily_stocks_storage_parts.json`, and it refuses an assembled
archive whose SHA-256 differs from the value above. The manual commands stay
available for inspection. The assembly is checksum bound; the import streams the
archive once, one security at a time, so peak memory stays near 1.3 GB even
though the archive holds 102.4M rows.

On the 6-core worker, assembling and verifying the archive takes 6.3 s (124 MB
peak) and importing it takes 7m37s (1.34 GB peak).

The import also writes `data/raw/wrds_api/security_info_header.parquet` (one row
per security, 40,427 rows) and reconstructs the two cumulative-factor columns
the browser export omits; `data/README.md` records the reconstruction and its
validation.

These data are sourced from WRDS/CRSP and remain subject to vendor licenses.
The repository does not grant a separate license to use or redistribute them.
