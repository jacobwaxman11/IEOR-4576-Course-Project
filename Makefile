# Replication pipeline (Gatev, Goetzmann and Rouwenhorst 2006).
#
# One command rebuilds everything:
#
#   make all        - data, replicate, benchmark, outputs, extension, docs and
#                     deck, in that order. Order-only prerequisites do not order
#                     a parallel make, so all calls $(MAKE) once per step.
#                     Every generated table and figure goes to results/ only;
#                     in report/ it refreshes the docs' generated blocks and
#                     rebuilds the deck, nothing else.
#                     The reference run took 3 h 11 min with WORKERS=4 and
#                     licensed inputs already available locally; WRDS acquisition
#                     adds network-dependent time. No process exceeded about 2 GB.
#
# Every step, what it writes and its run time. Run times are from that clean
# `make all` (2026-11-28, one DGX Spark node, WORKERS=4, timestamped log).
# Memory is the peak RSS of the step's largest process: /usr/bin/time -v in
# PR #124's per-step runs, E3 from a 10 s sampler during the clean run, and the
# comparison from PR #128's run:
#
#   make test       - the test suite, including the paper-conformance
#                     checks (the sample rebuild needs the CRSP daily panel
#                     and is skipped when it is absent) [40 s, 1.5 GB]
#   make conformance-full - rebuild all 474 cohorts and require the shipped
#                     full-sample check to be reproduced (a few minutes)
#   make build      - raw WRDS-API parquet -> processed yearly panels
#   make data       - acquire every pipeline input from authorized WRDS access
#                     and public source URLs, then build the processed panel;
#                     licensed CRSP observations are never downloaded from Git
#   make build-data - same as `make data`
#                     [12 min, 2.0 GB]
#   make replicate  - the whole replication: the primary cohort cache from the
#                     processed panel, then the four side caches at $(REPL);
#                     writes results/replication/ and $(REPL)/{vol_common,...}
#                     [21 min, 1.5 GB: primary 2 min, table9a 2 min,
#                     table9b 3 min, table6 12 min, delist100 2 min]
#   make table9a    - build the screened (top three size deciles) cohort cache
#                     Table 9 Panel A is scored from [2 min]
#   make table9b    - build the recall cohort cache Table 9 Panel B is scored
#                     from (scripts/claims/table9b_recalls.py) [3 min]
#   make table6     - run the random-pair bootstrap (200 replications,
#                     subprocess workers) Table 6 is scored from; the committed
#                     rows use the caption's value-weighted book (book-share)
#                     [12 min, 1.2 GB]
#   make delist100  - build the delisting-loss cohort cache footnote 4's two
#                     cells are scored from (--long-delisting-loss)
#                     [2 min, 1.5 GB]
#   make benchmark  - fast: regenerate the check from the full cohort cache and
#                     the four side caches, and score it (writes eval/score.json)
#                     [1 min, 1.4 GB]
#   make outputs    - regenerate the replication's tables and figures in
#                     results/replication/ and the generated parts of the
#                     replication pages from the check [8 s, 1.4 GB]
#   make extension  - build E1, E2 (all five methods, copula included), costs and
#                     the factor gate, then E3 (ML pair ranking) and the master
#                     comparison table; writes results/extension/ and
#                     data/processed/extension/ [2 h 37 min: E3 1 h 53 min,
#                     1.0 GB, of which 1 h 17 min is the walk-forward of the
#                     chosen model on one core (a random forest in that run;
#                     the model is chosen on the validate split, so this
#                     varies); the comparison 44 min, 1.9 GB]
#   make docs       - refresh the generated blocks of report/replication/ and
#                     README.md from the results [1 s, 140 MB]
#   make deck       - rebuild report/final_presentation.pptx and its token audit
#                     (results/deck/sources.csv) [1 s, 160 MB]
#   make edition-1999 - score the cohort cache against the 1999 NBER draft's
#                     Tables I-II (second opinion; see report/replication/EDITION_1999.md)
#   make verify-targets - re-read the paper's numbers from the PDF and check the
#                     targets typed into the driver
#
# The interpreter is explicit: every target runs $(PYTHON) and depends on
# `check-env`, which stops (exit 2) when the interpreter's Python or packages
# differ from requirements.lock.  `make setup` builds .venv from the lock, so
# nothing here falls back to an ambient `python`.

# The interpreter, the replication cache root and the cohort-build width, so
# the targets can run against a checkout whose .venv and caches live elsewhere
# (a symlinked data/ tree needs neither PYTHON nor REPL changed):
#   make all PYTHON=/path/.venv/bin/python REPL=/path/data/processed/replication \
#     WORKERS=4
# A leading ~ is expanded below, so PYTHON=~/venvs/x/bin/python also works.
BOOTSTRAP_PYTHON ?= python3.12
PYTHON ?= .venv/bin/python
PYTHON := $(patsubst ~/%,$(HOME)/%,$(PYTHON))
REPL ?= data/processed/replication
WORKERS ?= 4
# The environment check imports this checkout's src/ first, as conftest.py does
# for the tests, so it checks the code in this tree on any interpreter.
ENV_PYTHONPATH := $(CURDIR)/src
# strict stops on a mismatch (exit 2); warn prints the differences and
# continues, the only way to run on an interpreter that differs from the lock.
ENV_CHECK ?= strict

.PHONY: setup check-env test conformance-full build data build-data verify-data benchmark edition-1999 verify-targets table9a table9b table6 delist100 outputs

# Build .venv from the lock and the project's declared dependencies, then
# verify it.  The lock pins every distribution, so pip resolves nothing beyond
# the constraints file; re-running setup rebuilds the same versions.  Python
# 3.12's venv ships pip only, so the lock's pinned build tools (setuptools and
# wheel, both installed in the reference environment) are named explicitly.
setup:
	$(BOOTSTRAP_PYTHON) -m venv --clear .venv
	.venv/bin/python -m pip install -c requirements.lock setuptools wheel -e ".[dev]"
	PYTHONPATH=$(ENV_PYTHONPATH) ENV_CHECK=$(ENV_CHECK) .venv/bin/python -m project.environment check

# The one environment gate: same interpreter, same Python, same pins, imports.
check-env:
	@if [ ! -x "$(PYTHON)" ]; then \
		echo "error: no project interpreter at $(PYTHON)"; \
		echo "run 'make setup' to build .venv from requirements.lock, or pass PYTHON=<interpreter>"; \
		exit 2; \
	fi
	@PYTHONPATH=$(ENV_PYTHONPATH) ENV_CHECK=$(ENV_CHECK) $(PYTHON) -m project.environment check

test: check-env
	$(PYTHON) -m pytest tests/ -q

conformance-full: check-env
	REPLICATION_FULL=1 REPLICATION_WORKERS=$${REPLICATION_WORKERS:-4} $(PYTHON) -m pytest -q -m conformance_full tests/test_replication_conformance.py

build: check-env
	$(PYTHON) scripts/02_build_dataset.py

# Acquire from the original sources. Every path resolves through project.paths
# to this checkout's own data tree, so no data-path environment variable is
# needed. Licensed CRSP requires the caller's own authorized WRDS account.
data: check-env
	$(PYTHON) scripts/01_get_data.py --source wrds
	$(PYTHON) scripts/02_build_dataset.py --sic-cache

build-data: data

# Compare an existing local acquisition with the committed reference vintage.
# This is offline and never opens a WRDS connection.
verify-data: check-env
	$(PYTHON) scripts/01_get_data.py --verify-reference

benchmark: check-env
	$(PYTHON) scripts/03_replicate.py --universe vol_common --aggregate-only --workers 1 \
		--cache-root $(REPL)/vol_common \
		--table9a-cache $(REPL)/vol_common_top3 \
		--table9b-cache $(REPL)/vol_common_recalls_r1 \
		--table6-cache $(REPL)/vol_common_t6_book \
		--delist-cache $(REPL)/vol_common_delist100 \
		--steps tables,table3,figure1,check
	$(PYTHON) scripts/replication_score.py
	PYTHONPATH=$(ENV_PYTHONPATH) $(PYTHON) -m project.environment attach eval/score.json

edition-1999: check-env
	$(PYTHON) scripts/edition_1999.py

outputs: check-env
	$(PYTHON) scripts/03_replicate.py --universe vol_common --aggregate-only \
		--steps tables,table3,figure1 --cache-root $(REPL)/vol_common
	$(PYTHON) scripts/replication_figures.py
	$(PYTHON) scripts/docs_sync.py --outputs

table9a: check-env
	$(PYTHON) scripts/03_replicate.py --steps tables --size-deciles-top 3 --workers $(WORKERS) \
		--cache-root $(REPL)/vol_common_top3 \
		--out-root $(REPL)/vol_common_top3_out

table9b: check-env
	$(PYTHON) scripts/claims/table9b_recalls.py run --workers $(WORKERS) --reading R1 \
		--cache-root $(REPL)/vol_common \
		--out-root $(REPL)/vol_common_recalls_r1

table6: check-env
	$(PYTHON) scripts/claims/table6_random_pairs.py --mode run --reps 200 \
		--committed-capital book-share --workers $(WORKERS) \
		--cache-root $(REPL)/vol_common \
		--out-root $(REPL)/vol_common_t6_book

delist100: check-env
	$(PYTHON) scripts/03_replicate.py --steps tables --long-delisting-loss --workers $(WORKERS) \
		--cache-root $(REPL)/vol_common_delist100 \
		--out-root $(REPL)/vol_common_delist100_out

verify-targets: check-env
	$(PYTHON) scripts/verify_paper_targets.py

# The full chain (README: "one command to rebuild everything"). Every target
# below is parameterised by PYTHON, REPL and WORKERS; the recipe calls $(MAKE)
# once per step so a parallel make cannot reorder them. `replicate` only builds
# the caches; the scored check belongs to `benchmark`, which runs after them.
.PHONY: replicate extension docs deck all

replicate: check-env
	$(PYTHON) scripts/03_replicate.py --universe vol_common --workers $(WORKERS) \
		--cache-root $(REPL)/vol_common --steps tables
	$(MAKE) --no-print-directory table9a table9b table6 delist100 \
		PYTHON=$(PYTHON) REPL=$(REPL) WORKERS=$(WORKERS)

extension: check-env
	$(PYTHON) scripts/04_extend.py e2 --workers $(WORKERS)
	$(PYTHON) scripts/04_extend.py e3 --workers $(WORKERS)
	$(PYTHON) scripts/04_extend.py e4 --workers $(WORKERS)
	$(PYTHON) scripts/04_extend.py e5
	$(PYTHON) scripts/04_extend.py compare --build --workers $(WORKERS) \
		--replication-root $(REPL)

docs: check-env
	$(PYTHON) scripts/docs_sync.py --outputs
	$(PYTHON) scripts/docs_sync.py --readme

deck: check-env
	$(PYTHON) report/build_final_deck.py

# `make all` runs the chain as a dependency graph, JOBS steps at a time: steps that
# do not depend on each other run together.  data -> the base replication cache
# (vol_common) -> Tables 9B and 6; Table 9A, delist100, E2 and E3 need only the data.
# benchmark (and outputs) needs every replication cache; E1 and each series' costs
# follow it; the master table needs every series' costs, and docs and the deck come
# last.  Each step still shards its cohorts over
# WORKERS children, so the peak is about JOBS x WORKERS shards: keep it inside the
# node's memory (JOBS=2 WORKERS=4 is 8 shards of about 0.6 GB).  The stamps only order
# one run: `all` deletes them first, so every step re-runs and its own manifests decide
# what to rebuild, exactly as the sequential chain did.
JOBS ?= 2
STAMPS := results/.make
STEP = @mkdir -p $(STAMPS) && touch $@

all: check-env
	rm -rf $(STAMPS)
	+$(MAKE) --no-print-directory -j$(JOBS) --output-sync=line $(STAMPS)/deck \
		PYTHON=$(PYTHON) REPL=$(REPL) WORKERS=$(WORKERS)

$(STAMPS)/data:
	$(PYTHON) scripts/01_get_data.py --source wrds
	$(PYTHON) scripts/02_build_dataset.py --sic-cache
	$(STEP)

$(STAMPS)/repl-base: $(STAMPS)/data
	$(PYTHON) scripts/03_replicate.py --universe vol_common --workers $(WORKERS) \
		--cache-root $(REPL)/vol_common --steps tables
	$(STEP)

$(STAMPS)/table9a: $(STAMPS)/data
	$(PYTHON) scripts/03_replicate.py --steps tables --size-deciles-top 3 --workers $(WORKERS) \
		--cache-root $(REPL)/vol_common_top3 \
		--out-root $(REPL)/vol_common_top3_out
	$(STEP)

$(STAMPS)/delist100: $(STAMPS)/data
	$(PYTHON) scripts/03_replicate.py --steps tables --long-delisting-loss --workers $(WORKERS) \
		--cache-root $(REPL)/vol_common_delist100 \
		--out-root $(REPL)/vol_common_delist100_out
	$(STEP)

$(STAMPS)/table9b: $(STAMPS)/repl-base
	$(PYTHON) scripts/claims/table9b_recalls.py run --workers $(WORKERS) --reading R1 \
		--cache-root $(REPL)/vol_common \
		--out-root $(REPL)/vol_common_recalls_r1
	$(STEP)

$(STAMPS)/table6: $(STAMPS)/repl-base
	$(PYTHON) scripts/claims/table6_random_pairs.py --mode run --reps 200 \
		--committed-capital book-share --workers $(WORKERS) \
		--cache-root $(REPL)/vol_common \
		--out-root $(REPL)/vol_common_t6_book
	$(STEP)

$(STAMPS)/benchmark: $(STAMPS)/repl-base $(STAMPS)/table9a $(STAMPS)/table9b \
		$(STAMPS)/table6 $(STAMPS)/delist100
	+$(MAKE) --no-print-directory benchmark PYTHON=$(PYTHON) REPL=$(REPL) WORKERS=$(WORKERS)
	+$(MAKE) --no-print-directory outputs PYTHON=$(PYTHON) REPL=$(REPL) WORKERS=$(WORKERS)
	$(STEP)

# E1 cross-checks the replication's published tables, which benchmark and outputs
# rewrite, so it starts after them; so does the replication's costs step.
$(STAMPS)/e1: $(STAMPS)/benchmark
	$(PYTHON) scripts/04_extend.py e1 --build --workers $(WORKERS) --replication-root $(REPL)
	$(STEP)

$(STAMPS)/e2: $(STAMPS)/data
	$(PYTHON) scripts/04_extend.py e2 --workers $(WORKERS)
	$(STEP)

$(STAMPS)/e3: $(STAMPS)/data
	$(PYTHON) scripts/04_extend.py e3 --workers $(WORKERS)
	$(STEP)

$(STAMPS)/e4: $(STAMPS)/e2
	$(PYTHON) scripts/04_extend.py e4 --workers $(WORKERS)
	$(STEP)

$(STAMPS)/e5: $(STAMPS)/e2
	$(PYTHON) scripts/04_extend.py e5
	$(STEP)

# Each series is costed and gated as soon as it exists (compare --build --only), so
# only E3's costs wait for E3; the final compare reuses them all by manifest.
COMPARE_ONLY = $(PYTHON) scripts/04_extend.py compare --build --workers $(WORKERS) \
	--replication-root $(REPL) --only

$(STAMPS)/costs-replication: $(STAMPS)/benchmark
	$(COMPARE_ONLY) replication
	$(STEP)

$(STAMPS)/costs-e1: $(STAMPS)/e1
	$(COMPARE_ONLY) e1
	$(STEP)

$(STAMPS)/costs-e2: $(STAMPS)/e2 $(STAMPS)/benchmark
	$(COMPARE_ONLY) e2
	$(STEP)

$(STAMPS)/costs-e3: $(STAMPS)/e3 $(STAMPS)/benchmark
	$(COMPARE_ONLY) e3
	$(STEP)

$(STAMPS)/costs-e4: $(STAMPS)/e4 $(STAMPS)/benchmark
	$(COMPARE_ONLY) e4
	$(STEP)

$(STAMPS)/costs-e5: $(STAMPS)/e5 $(STAMPS)/benchmark
	$(COMPARE_ONLY) e5
	$(STEP)

$(STAMPS)/compare: $(STAMPS)/costs-replication $(STAMPS)/costs-e1 $(STAMPS)/costs-e2 \
		$(STAMPS)/costs-e3 $(STAMPS)/costs-e4 $(STAMPS)/costs-e5
	$(PYTHON) scripts/04_extend.py compare --build --workers $(WORKERS) \
		--replication-root $(REPL)
	$(STEP)

$(STAMPS)/deck: $(STAMPS)/benchmark $(STAMPS)/compare
	+$(MAKE) --no-print-directory docs PYTHON=$(PYTHON) REPL=$(REPL) WORKERS=$(WORKERS)
	+$(MAKE) --no-print-directory deck PYTHON=$(PYTHON) REPL=$(REPL) WORKERS=$(WORKERS)
	$(STEP)