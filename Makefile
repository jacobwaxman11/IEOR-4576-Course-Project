# Replication pipeline (Gatev, Goetzmann and Rouwenhorst 2006).
#
#   make test       - the full test suite: 126 tests, including the
#                     paper-conformance check (needs the CRSP daily panel;
#                     skipped when it is absent)
#   make build      - raw WRDS-API parquet -> processed yearly panels
#   make build-data - pull the licensed CRSP source data (once; credentials
#                     stay in ~/.pgpass via scripts/wrds_setup.py)
#   make benchmark  - fast: regenerate Tables 1-3 from the full cohort cache
#                     and score them (writes eval/score.json)
#
# The venv is pinned on PATH so recipes call its interpreter directly.

export PATH := $(CURDIR)/.venv/bin:$(PATH)

.PHONY: test build build-data benchmark

test:
	python -m pytest tests/ -q

build:
	python scripts/02_build_dataset.py

build-data:
	python scripts/01_get_data.py
	python scripts/02_build_dataset.py

benchmark:
	python scripts/03_replicate.py --universe vol_common --aggregate-only --steps tables,table3,check
	python scripts/replication_score.py
