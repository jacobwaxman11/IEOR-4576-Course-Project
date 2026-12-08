# Data acquisition, provenance, and licensing

## Public versus licensed inputs

This public repository does **not** distribute CRSP observations. Licensed CRSP
exports, WRDS API pulls, processed panels, caches, and derived cost panels are
all git-ignored. Every researcher must use their own authorized WRDS
subscription. No license to third-party data is granted by this repository.

The small public-source inputs from the Kenneth French Data Library and
Goyal–Welch are represented with Git LFS. Their source URLs, sizes, SHA-256
checksums, schemas, and vintage notes are recorded under `data/metadata/`.

| Input | How a teammate obtains it | Local destination |
| --- | --- | --- |
| CRSP daily/monthly stocks, indexes, delistings, distributions, security header, and DFSCX | Authorized WRDS account through `scripts/01_get_data.py` | `data/raw/wrds_api/` (ignored) |
| French current factors, prior-return and industry portfolios | `git lfs pull`, or the public URLs in the manifests | `data/raw/french/`; re-downloads use `data/raw/public/` (ignored) |
| French December 2024 and 2005 vintages | `git lfs pull` and the archived source URLs in the provenance records | `data/raw/french_legacy_202412/` and `data/raw/french_vintage_2005/` |
| Goyal–Welch workbooks | `git lfs pull`, or the public URLs in `goyal_welch_download.json` | `data/raw/goyal_welch/`; re-downloads use `data/raw/public/` (ignored) |

The 2005 archives are historical snapshots, not current downloads. A current
French or WRDS release can differ from the reference vintage. Do not replace a
reference manifest merely because an upstream provider publishes newer bytes.

## Clean teammate setup

Use Python 3.12 and the committed dependency files. CI covers Linux. On macOS,
install `libomp` first (`brew install libomp`); on Windows, use Windows
Subsystem for Linux for the locked dependency set.

```sh
git lfs install
git lfs pull --include="data/raw/french/**,data/raw/french_legacy_202412/**,data/raw/french_vintage_2005/**,data/raw/goyal_welch/**"
make setup
make test
```

`make setup` recreates `.venv`, installs the project and development
requirements using `requirements.lock` as exact constraints, and validates the
result. `make test` needs no WRDS account; tests requiring the licensed panel
are skipped explicitly when it is absent.

## Acquire and build everything

Store WRDS credentials outside the repository, then run the downloader and
panel builder:

```sh
.venv/bin/python scripts/wrds_setup.py
make data
```

`wrds_setup.py` prompts without echoing and writes `~/.pgpass` with mode 600.
Do not copy that file, a password, or a WRDS session URL into the repository.
The downloader uses one authorized connection, streams results to Parquet, and
resumes by skipping existing outputs. Useful bounded runs are:

```sh
.venv/bin/python scripts/01_get_data.py --only public
.venv/bin/python scripts/01_get_data.py --only daily_stocks --years 1961-1965
.venv/bin/python scripts/02_build_dataset.py --years 1961-1965 --sic-cache
```

`--only public` downloads only the public sources and never opens a WRDS
connection. A full `make data` requires WRDS because it includes CRSP.

## Reproduction evidence

The durable inputs for licensed data are the executable query definitions in
`metadata/queries/`, the column lists and date ranges in
`src/project/wrds_inputs.py`, and the acquisition manifests. They contain no
passwords or licensed observations.

Each WRDS run writes `data/raw/wrds_api/manifest.json` with:

- exact SQL and source table;
- row/column counts and first/last dates;
- a content fingerprint (`content_sha256`): the SHA-256 of the rows as a multiset, so it does not
  depend on row order or on how the Parquet file was written;
- output size and file SHA-256 (recorded, not compared for WRDS tables);
- acquisition timestamp.

The local run **does not overwrite** the committed reference receipt,
`metadata/wrds_api_manifest.json`. After a complete acquisition, run
`make verify-data` for an offline comparison and a nonzero exit on any changed or
missing reference entry. It reads the files on disk: a WRDS table must match the
reference's rows, column count, date bounds, SQL and content fingerprint; a public
file must match its URL, size and SHA-256 byte for byte. File bytes are not used
for WRDS tables because the queries are `SELECT DISTINCT` without `ORDER BY`: the
server picks the row order, and two downloads of the same release give different
bytes for the same rows. This identifies a vendor-vintage change without opening a
WRDS connection. If a number changes, review and document the new data vintage
rather than silently accepting it. To pin a new vintage, commit the local
`data/raw/wrds_api/manifest.json` of a complete download as
`metadata/wrds_api_manifest.json`.

`metadata/crsp_manifest.json` and the other validation records describe the
reference acquisition without publishing its observations. Account-specific
WRDS query URLs are intentionally omitted; the SQL and parameter records are
the durable reproduction instructions.

## What is ignored

- `data/raw/wrds_api/` — licensed WRDS downloads and local manifests;
- `data/raw/crsp/*` — any optional local browser exports (only its README is tracked);
- `data/raw/public/` — public-source re-downloads;
- `data/processed/` — processed panels, replication/extension caches, and cost panels;
- `results/` and `eval/` — generated research outputs.

Never add `git lfs track` rules for CRSP and never force-add an ignored data
file. Removing a file from a new commit does not erase it from existing Git or
LFS history; contact the repository owner immediately if licensed content is
published accidentally.

See [the full data inventory](../report/DATA_REQUIREMENTS.md) and
[Table 4 source investigation](../report/IBBOTSON_DATA_SOURCES.md). Exact
pre-1982 SBBI small-stock data remain missing, and exact EnCorr-vintage
equivalence has not been established; those limitations are part of the
reported replication gaps.
