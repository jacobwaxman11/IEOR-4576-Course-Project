# The ceiling: every distinct number the paper prints about its results

The scored denominator is the paper, not a choice. The published article (RFS 19(3), 2006; printed page =
PDF page + 796) prints **893** result numbers in its tables, Figure 4's text and its text and captions; **28**
of them repeat another printed cell, so it prints **865** distinct results, and since SCORE_LOG row 26 the
check scores exactly those 865. `scripts/paper_ceiling.json` is the machine-readable record and
`tests/test_ceiling.py` pins it: to the article (a mechanical re-count of the nine tables from the text layer,
`scripts/paper_ceiling.py`, 881 values), to its own arithmetic (printed = scored + duplicates for every
block) and to the committed check (each block's `Cells: N` and the score line's total). From here on only
the numerator can move; a change that drops, adds or double-counts a cell fails that test.

## Blocks

| block | page | printed | scored | duplicates (scored once, where they first appear) |
|---|---|---|---|---|
| Table 1 | 807 | 88 | 88 | - |
| Table 2 Panel A | 809 | 24 | 24 | - |
| Table 2 Panel B | 809 | 40 | 40 | - |
| Table 3 | 812 | 139 (135 in the table, 4 stocks-per-sector counts in its caption) | 139 | - |
| Table 4 | 814 | 116 | 104 | 8: mean excess return, standard deviation (4 portfolios) (= Table 1 Panel B); 4: monthly serial correlation (4 portfolios) (= Table 5 Panel A serial correlation) |
| Table 5 Panel A | 815 | 36 | 20 | 16: mean, standard deviation, probability of return below 0, minimum historical observation (= Table 1 Panel B) |
| Table 5 Panel B | 815 | 36 | 36 | - |
| Table 6 | 819 | 48 | 48 | - |
| Table 7 | 821 | 136 | 136 | - |
| Table 8 | 822 | 130 | 130 | - |
| Table 9 Panel A | 825 | 44 | 44 | - |
| Table 9 Panel B | 825 | 44 | 44 | - |
| Figure 4 | 822-823 | 6 | 6 | - |
| Numbers printed in the text | 800, 804, 807 | 6 | 6 | - |
| **total** | | **893** | **865** | **28** |

## Numbers outside the tables

The manifest classifies every result-like number the text prints outside the tables (78 entries:
percentages, decimals, basis-point and month counts), each with its page, the quoted words and its twin or its
reason:

| status | entries | what it means | examples |
|---|---|---|---|
| scored | 12 | a cell of the check (Figure 4's six correlations, the six numbers of the "Numbers printed in the text" block) | hold-out 10.4% / 3.8% / t 4.82 (p. 800); footnote 4's 1.32% and 1.9% (p. 804); 2057 pairs |
| duplicate | 42 | repeats a scored table cell; not scored twice | 1.44% and t 11.56 (p. 806, Table 1 A); the VaR sentences (p. 816, Table 5); 118 -> 38 bp (p. 820, Table 8) |
| derived | 17 | arithmetic on table cells; tested in `CLAIMS.md`, not scored | the abstract's 11% (p. 797); 71 and 124 negative months (p. 806); 324 / 162 / 81 bp (p. 810); 4-13 bp (p. 824) |
| parameter | 5 | an input of the rule or the sample | 12- and 6-month periods; 474 months; 200 replications; the -100% delisting assumption |
| external | 2 | another study's estimate the paper quotes | the 37 bp CRSP effective spread (p. 810); the 4-15 bp rebate (p. 825) |

Figures 2 and 3 print no numbers (their digitised readings are shown in the check, unscored), and Figure
1's three checks (pair rank, trades, day-0 levels) are pass or fail and not counted. The 1999 NBER draft's
cells are a separate target (`EDITION_1999.md`) and are never added.

## Keeping it true

- A PR that scores a new block must add it to `scripts/paper_ceiling.json` with its printed count, and the
  re-count must still reproduce the article.
- A PR that changes how many cells a block scores must change the manifest in the same commit; the test
  compares the two.
- Run `python scripts/paper_ceiling.py` to re-count the tables from the PDF (needs `pdftotext`).
