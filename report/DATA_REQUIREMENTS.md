# Data required for replication and the updated daily sample

Requested acquisition begins in January 1961 to provide the paper's warm-up
buffer and continues through the latest recorded observations. The paper's
source sample begins in 1962 and its main performance sample runs from July
1963 through December 2002. The reference acquisition was reviewed in October
2026; a later provider release is a new vintage.

| Dataset | Required fields and use | Source / recorded coverage |
| --- | --- | --- |
| Daily stock panel, all historical securities | PERMNO/PERMCO; prices and flags; total and ex-distribution returns; volume; capitalization and shares | Authorized WRDS CRSP quarterly CIZ; exact query and hashes in `data/metadata/` |
| Historical identity/classification | Effective dates, ticker, CUSIP, company name, SIC, exchange, security/share type | CRSP names/history fields selected in the daily export |
| Corporate actions | Dividends, splits, adjustment factors, ex/payment dates and action types | CRSP distributions, kept separate from the daily panel |
| Delisting events | Dates, reason, delisting return/value/last price and successor mapping | CRSP delisting records; CIZ and legacy handling differ |
| Monthly stock panel | Returns, prices, capitalization, shares and historical identifiers | Authorized WRDS CRSP monthly CIZ |
| Benchmarks | Broad equal/value-weighted market returns and S&P 500 price returns | CRSP daily/monthly indexes; `sprtrn` is a price return |
| Risk factors | Market excess return, SMB, HML, momentum, risk-free return, short-term reversal and prior-return deciles | [Kenneth French Data Library](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html); URLs and hashes in `data/metadata/` |
| Additional Table 4 factors | Large/small-company, corporate/government bond and Treasury-bill total returns | Goyal–Welch workbooks plus CRSP series; see [source investigation](IBBOTSON_DATA_SOURCES.md) |

## Vintage and extraction controls

- Include delisted firms and historical identifiers; never start from today's
  ticker or index-constituent list.
- Select the entire authorized CRSP database without a present-day size,
  market-cap, S&P 500, ticker, or company-code filter.
- Retain signed legacy price flags and current CIZ flags; a quote-derived price
  is not an actual trade.
- Preserve raw inputs unchanged in ignored local storage. Record hashes, row
  counts, schemas, SQL, and observed date bounds under `data/metadata/` for the
  reviewed reference and under `data/raw/wrds_api/` for each new local run.
- Keep distribution events separate from daily observations so multiple events
  on one date cannot multiply returns.
- Do not compound a delisting return onto a daily return that already includes
  it. Legacy and CIZ conventions must not be mixed silently.
- Do not describe contemporary data as the authors' original 2006 database
  vintage. Updated provider releases require a documented comparison.
- Bounded legacy downloads are useful only for diagnosing convention changes;
  they do not provide later observations.

## Derived rather than downloaded values

Normalized cumulative total-return paths, distances, correlations,
cointegration statistics, formation eligibility, staggered-cohort returns,
trading costs, regime features, performance statistics, and custom reversal
portfolios are computed by the pipeline. Table 4 size/default/horizon premia
use geometric differences of the relevant total-return series. The paper's
reversal-sign and factor-definition ambiguities are documented rather than
silently tuned.

Intraday TAQ access was checked during acquisition review, but a minute/hour
extension would require a separate bounded universe, quote/trade cleaning, and
bar-construction specification. It is not part of this daily replication.

## Public and licensed storage

CRSP observations are not distributed in the public repository or through its
LFS storage. Each teammate reacquires them through an authorized WRDS account:

```sh
.venv/bin/python scripts/wrds_setup.py
make data
```

Credentials stay in `~/.pgpass` outside the checkout. Licensed downloads go to
`data/raw/wrds_api/`; optional local browser exports under `data/raw/crsp/` are
also ignored. Processed panels, caches, cost panels, generated results, and
public-source re-downloads remain local as documented in `data/README.md`.

The French and Goyal–Welch public-source inputs have source URLs, sizes,
SHA-256 hashes, and vintage records under `data/metadata/`. Historical French
snapshots are not interchangeable with current downloads. The Goyal–Welch
workbook changes bond providers in 2022, and exact EnCorr-vintage equivalence
has not been established.

## Known limitations

The exact pre-1982 SBBI small-stock series remains unavailable. The recovered
DFA fund begins in 1982; recovered bond, bill, and large-stock inputs still
require caution against the authors' EnCorr series. Do not substitute Treasury
yields for total returns or relabel CRSP `sprtrn` as a total return.

The reference manifests contain only provenance and aggregate validation
metadata, not licensed observations. Account-specific WRDS query links are
omitted; executable SQL and parameter records are the durable reproduction
instructions. Acquisition checks alone do not establish numerical replication;
the full pipeline and test suite must still run.
