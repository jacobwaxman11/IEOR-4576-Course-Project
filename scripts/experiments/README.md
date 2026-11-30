# Experiments

Exploration, like a notebook: these scripts try a reading, print what it implies and
are kept so a reviewer can rerun the argument. They are **not** the source of a scored
number, and nothing in the top-level README, the deck or `eval/score.json` comes from them.
They are the documented audits behind the replication pages listed below: several claims
pages report their outputs, and `report/replication/README.md`'s nine-class tally is
recomputed by `gaps_census.py`. The scored replication — `report/replication/REPLICATION_CHECK.md`,
`eval/score.json`, the tables under `results/replication/tables/` — is produced only by
the pipeline entry points (`scripts/01_get_data.py` … `scripts/04_extend.py`) and the
package code under `src/project/`. An experiment may cite the scored output, but the
check never reads an experiment.

Each file, what it audits, and the page that cites it:

| file | what it audits | cited by |
|---|---|---|
| `cache_residual.py` | the four large-book residuals for any cohort cache, including format-5 caches | `report/replication/claims/LARGE_BOOK_BETA.md` |
| `claim_sensitivity.py` | sensitivity of the five claims nearest the line (9, 10, 16, 20 (b), 24) to the open readings | `report/replication/claims/CLAIM_SENSITIVITY.md` (written by it) |
| `class_a_audit.py` | independent audit of the premises that write off class A's 69 cells | `report/replication/claims/CLASS_A_AUDIT.md` |
| `conventions_865.py` | prices each shipped convention of the replication check on all 865 cells | `report/replication/claims/CONVENTIONS_865.md` |
| `definition_audit.py` | the definition audit's runs and its cell-level mark diffs | `report/replication/claims/DEFINITION_AUDIT.md` |
| `estimator_variants.py` | estimator readings of the Table 1 / Table 3 inference rows | `report/replication/claims/SCRIPT_LEDGER_R9.md` |
| `gaps_census.py` | the census in `GAPS.md` section 2: every scored cell assigned to one cause | `report/replication/README.md` (the nine-class tally), `report/replication/GAPS.md` |
| `large_book_beta.py` | where the large books' excess market exposure comes from | `report/replication/claims/LARGE_BOOK_BETA.md` |
| `late_exchange_universe.py` | the late-sample universe as one exchange's file: Nasdaq-only and NYSE+AMEX-only formation | `report/replication/GAPS.md` |
| `panel_a_rerank.py` | re-ranks the reversal constructions against the factor Table 8 implies | `report/replication/claims/PANEL_A_RERANK.md` (written by it) |
| `reversal_candidates.py` | Table 4 and Table 8's 84 regression cells under candidate reversal factors | `report/replication/claims/SCRIPT_LEDGER_R9.md` |
| `reversal_subperiods.py` | candidate reversal factors read in both Table 8 windows | `report/replication/claims/REVERSAL_SUBPERIODS.md` |
| `s7_support.py` | whether anything outside the score supports the S7 universe | `report/replication/claims/S7_SUPPORT.md` |
| `share_class_map.py` | the permnos a wide share filter adds to CRSP's ordinary common shares | `report/replication/claims/FULLSET_RESCORE.md` |
| `table2a_conventions.py` | Table 2 Panel A's counting conventions and where the misses come from | `report/replication/claims/SCRIPT_LEDGER_R9.md` |
| `table3_sectors.py` | why the sector portfolios earn too much at the top and too little in "all" | `report/replication/claims/TABLE3_SECTORS.md` |
| `table3_transport_47xx.py` | which pairs carry the Transportation level, and what SIC 47xx carries | `report/replication/REVIEW_NOTES.md` |
| `table7_betas.py` | whether Table 7's market-beta gap is in the factor or in the books | `report/replication/claims/LARGE_BOOK_BETA.md` |
| `table7_rerank.py` | re-ranks the 72 reversal constructions against Table 7 | `report/replication/GAPS.md` |
| `table8_windows.py` | Table 8's subperiod window against the caption | `report/replication/claims/SCRIPT_LEDGER_R9.md` |
