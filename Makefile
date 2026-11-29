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
#                     From empty on the committed LFS files it took 3 h 11 min
#                     with WORKERS=4, the data build (12 min) and E3 (1 h 53 min)
#                     included; no single process exceeded about 2 GB.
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
#   make data       - build every pipeline input from the committed Git LFS
#                     files (no WRDS account, no shared data tree), then the
#                     processed panel
#   make build-data - same as `make data` (the WRDS downloader is still
#                     available: scripts/01_get_data.py --source wrds)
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
# The venv is pinned on PATH so recipes call its interpreter directly.

export PATH := $(CURDIR)/.venv/bin:$(PATH)

# The interpreter, the shared cache root and the cohort-build width, so the
# targets can run against a checkout whose .venv and caches live elsewhere:
#   make all PYTHON=/path/.venv/bin/python REPL=/path/data/processed/replication \
#     WORKERS=4
PYTHON ?= python
REPL ?= data/processed/replication
WORKERS ?= 4

.PHONY: test conformance-full build data build-data benchmark edition-1999 verify-targets table9a table9b table6 delist100 outputs

test:
	$(PYTHON) -m pytest tests/ -q

conformance-full:
	REPLICATION_FULL=1 REPLICATION_WORKERS=$${REPLICATION_WORKERS:-4} python -m pytest -q -m conformance_full tests/test_replication_conformance.py

build:
	python scripts/02_build_dataset.py

# Build everything from the committed files.  The two overrides point the
# shared-cache fallbacks at a path that cannot exist, so project.paths and
# project.data resolve this checkout's own data tree on any host.
data:
	GGR_SHARED_DATA_RAW=/nonexistent/data GGR_SHARED_PROCESSED=/nonexistent/data $(PYTHON) scripts/01_get_data.py --source lfs
	GGR_SHARED_DATA_RAW=/nonexistent/data GGR_SHARED_PROCESSED=/nonexistent/data $(PYTHON) scripts/02_build_dataset.py --sic-cache

build-data: data

benchmark:
	$(PYTHON) scripts/03_replicate.py --universe vol_common --aggregate-only --workers 1 \
		--cache-root $(REPL)/vol_common \
		--table9a-cache $(REPL)/vol_common_top3 \
		--table9b-cache $(REPL)/vol_common_recalls_r1 \
		--table6-cache $(REPL)/vol_common_t6_book \
		--delist-cache $(REPL)/vol_common_delist100 \
		--steps tables,table3,figure1,check
	$(PYTHON) scripts/replication_score.py

edition-1999:
	python scripts/edition_1999.py

outputs:
	$(PYTHON) scripts/03_replicate.py --universe vol_common --aggregate-only \
		--steps tables,table3,figure1 --cache-root $(REPL)/vol_common
	$(PYTHON) scripts/replication_figures.py
	$(PYTHON) scripts/docs_sync.py --outputs

table9a:
	$(PYTHON) scripts/03_replicate.py --steps tables --size-deciles-top 3 --workers $(WORKERS) \
		--cache-root $(REPL)/vol_common_top3 \
		--out-root $(REPL)/vol_common_top3_out

table9b:
	$(PYTHON) scripts/claims/table9b_recalls.py run --workers $(WORKERS) --reading R1 \
		--cache-root $(REPL)/vol_common \
		--out-root $(REPL)/vol_common_recalls_r1

table6:
	$(PYTHON) scripts/claims/table6_random_pairs.py --mode run --reps 200 \
		--committed-capital book-share --workers $(WORKERS) \
		--cache-root $(REPL)/vol_common \
		--out-root $(REPL)/vol_common_t6_book

delist100:
	$(PYTHON) scripts/03_replicate.py --steps tables --long-delisting-loss --workers $(WORKERS) \
		--cache-root $(REPL)/vol_common_delist100 \
		--out-root $(REPL)/vol_common_delist100_out

verify-targets:
	python scripts/verify_paper_targets.py

# The full chain (README: "one command to rebuild everything"). Every target
# below is parameterised by PYTHON, REPL and WORKERS; the recipe calls $(MAKE)
# once per step so a parallel make cannot reorder them. `replicate` only builds
# the caches; the scored check belongs to `benchmark`, which runs after them.
.PHONY: replicate extension docs deck all

replicate:
	$(PYTHON) scripts/03_replicate.py --universe vol_common --workers $(WORKERS) \
		--cache-root $(REPL)/vol_common --steps tables
	$(MAKE) --no-print-directory table9a table9b table6 delist100 \
		PYTHON=$(PYTHON) REPL=$(REPL) WORKERS=$(WORKERS)

extension:
	$(PYTHON) scripts/04_extend.py e3 --workers $(WORKERS)
	REPL=$(REPL) $(PYTHON) scripts/04_extend.py compare --build --workers $(WORKERS)

docs:
	$(PYTHON) scripts/docs_sync.py --outputs
	$(PYTHON) scripts/docs_sync.py --readme

deck:
	$(PYTHON) report/build_final_deck.py

all:
	+$(MAKE) --no-print-directory data PYTHON=$(PYTHON) REPL=$(REPL) WORKERS=$(WORKERS)
	+$(MAKE) --no-print-directory replicate PYTHON=$(PYTHON) REPL=$(REPL) WORKERS=$(WORKERS)
	+$(MAKE) --no-print-directory benchmark PYTHON=$(PYTHON) REPL=$(REPL) WORKERS=$(WORKERS)
	+$(MAKE) --no-print-directory outputs PYTHON=$(PYTHON) REPL=$(REPL) WORKERS=$(WORKERS)
	+$(MAKE) --no-print-directory extension PYTHON=$(PYTHON) REPL=$(REPL) WORKERS=$(WORKERS)
	+$(MAKE) --no-print-directory docs PYTHON=$(PYTHON) REPL=$(REPL) WORKERS=$(WORKERS)
	+$(MAKE) --no-print-directory deck PYTHON=$(PYTHON) REPL=$(REPL) WORKERS=$(WORKERS)
