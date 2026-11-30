# CRSP raw downloads — licensed, not distributed

CRSP observations are not stored in this public repository, including through
Git LFS. Everything in this directory except this README is ignored by Git.
Do not force-add an export or upload it to another public release, issue, pull
request, or artifact store.

## Reacquire with your own WRDS subscription

From the repository root after `make setup`:

```sh
.venv/bin/python scripts/wrds_setup.py
make data
```

Credentials are prompted for without echo and stored in `~/.pgpass` (mode 600),
outside the checkout. The downloader writes licensed Parquet files to the
git-ignored `data/raw/wrds_api/` tree. It uses the exact SQL, schemas, and date
ranges recorded in `data/metadata/queries/` and `src/project/wrds_inputs.py`.

To bound an initial or diagnostic download:

```sh
.venv/bin/python scripts/01_get_data.py --only daily_stocks --years 1961-1965
```

Each run writes a local manifest containing the exact SQL, row counts, date
bounds, sizes, and SHA-256 hashes. Compare it with the committed reference
manifest `data/metadata/wrds_api_manifest.json`. A changed vendor release is a
new data vintage, not a silent drop-in replacement for the reported run.

## If licensed content was previously published

Deleting the files in a later commit does not remove them from existing Git
history or server-side LFS storage. The repository owner must coordinate
history/LFS remediation with the data provider as appropriate. Do not clone,
download, or redistribute previously published licensed objects merely to test
whether they remain accessible.
