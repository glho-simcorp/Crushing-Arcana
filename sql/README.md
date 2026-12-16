# SQL version of axsf_analytics

[risk_analytics.sql](risk_analytics.sql) is the library in one Snowflake SQL
query: risk decomposition, predicted beta, factor exposure, marginal
contribution to risk, factor, asset, asset by factor and factor type
attribution, and the asset covariance and correlation matrices. It reads the
`FOREMART_PROD.EQUITY_RISK_MODELS_DATA` tables and needs no objects in
Snowflake, so a role with SELECT on them is enough.

[run_sql.py](run_sql.py) reads a portfolio file and a benchmark file, fills
them into the query, runs it and writes the results to a CSV.
[test_sql.py](test_sql.py) checks the query against the APO results the
library's tests use.

## Run it

    python sql/run_sql.py --portfolio portfolio.csv \
        --benchmark benchmark.csv --model AXUS51-MH --date 2025-10-15

Options: `--portfolio-value` and `--benchmark-value` (the NAV, see below),
`--asset-matrices`, `--out` (default `risk_results.csv`) and `--print-sql`,
which prints the SET statements and the query with the holdings filled in to
paste into a Snowsight worksheet. Without `--benchmark` there is no active
risk or beta. Login works as in the deploy scripts, through the browser, and
`SNOWFLAKE_USER`, `SNOWFLAKE_ACCOUNT`, `SNOWFLAKE_ROLE` and
`SNOWFLAKE_WAREHOUSE` override the defaults.

To run it by hand, edit the SET statements and the two holdings CTEs at the
top of the file. The holdings go in as JSON text in the query because a
Snowflake session variable holds at most 16 KB; a query is limited to about
1 MB, so some 15,000 holdings.

## Holdings files

CSV with an `AXIOMAID` column and at least one of these, see
[holdings_template.csv](holdings_template.csv). Column names are not case
sensitive, and `ids` and `Weight` as in
`ax_risk_analytics-main/tests/data/portfolios` also work.

| Column | Meaning |
| --- | --- |
| `WEIGHT` | A fraction of the NAV, used as it is |
| `MARKET_VALUE` | In the model's numeraire (USD for `AXUS51-MH`), divided by the NAV |
| `QUANTITY` | Shares or nominal, times the model's `PRICE` and the exchange rate to the numeraire (`CURRENCY.EXCHANGE_RATE`), divided by the NAV |

A row uses its `WEIGHT` if it has one, else its `MARKET_VALUE`, else its
`QUANTITY`. The NAV is `--portfolio-value` (and `--benchmark-value`) when
given, else the sum of the market values and priced quantities in the file.
Give the NAV for a long short book, whose net value is small. Short
positions are negative. The same `AXIOMAID` twice adds up.

Holdings are Axioma IDs, one per listing. A holding with no exposures or
specific risk in the model on the date, or with a quantity but no price, is
dropped and not redistributed, and listed under `check`.

## Results

One row per value: `section`, `metric`, `name`, `name2`, `value`.

Sections: `abs` is the portfolio's own risk, `act` the active risk against
the benchmark, `beta`, `meta` and `check`. Risks, attributions and marginal
contributions are in /100 %'s, a fraction (0.05 is 5%), like the library.
Variances behind them are in percent squared.

| Metric | name | name2 | Library function |
| --- | --- | --- | --- |
| `risk_decomposition` | `risk`, `factor_risk`, `specific_risk` | | `get_risk_decomposition` |
| `predicted_beta` (section `beta`) | | | `get_predicted_beta` |
| `factor_exposure` | factor | | `get_portfolio_factor_exposure` |
| `mcr_total`, `mcr_factor`, `mcr_specific` | asset | | `get_marginal_contribution_to_risk` (MCTR in `abs`, MCAR in `act`) |
| `factor_attributed_risk`, `factor_pct_of_risk` | factor | | `get_factor_risk_attribution` |
| `factor_type_attributed_risk`, `factor_type_pct_of_risk` | factor type | | `get_risk_attribution_by_factor_type` |
| `asset_total_attributed_risk`, `asset_factor_attributed_risk`, `asset_specific_attributed_risk`, `asset_factor_share` | asset | | `get_asset_risk_attribution` |
| `asset_factor_attributed_risk_by_factor` | asset | factor | `get_asset_factor_risk_attribution`, only pairs with an exposure |
| `asset_covariance` (percent squared), `asset_correlation` | asset | asset | `get_asset_covariance_matrix`, `get_asset_correlation_matrix`, with `--asset-matrices` |
| `asset_risk` (percent) | asset | | the matrices' square root of the diagonal, with `--asset-matrices` |
| `weight_sum`, `assets` | book | | holdings used |
| `not_in_model`, `unpriced`, `no_model_data` | asset or model | book or date | holdings dropped, or no model data |

The `abs` rows are for the portfolio file, the `act` rows for its weights less
the benchmark's over both sets of assets. The matrices are for the portfolio's
assets only and have one row per pair, so they grow with the square of the
holdings.

## How it differs from the library

- The benchmark is its own constituents, not the one summed asset the app and
  the stored procedures use.
- Predicted beta is `(V_portfolio + V_benchmark - V_active) / 2 / V_benchmark`,
  the same quantity as the library's `b'Vp / b'Vb`.
- Specific covariance is from `ISSUER_SPECIFIC_COVARIANCE` only, as in the
  stored procedures; `COMPARABLE_COMPANY_SPECIFIC_COVARIANCE`, which only
  `AXWW51-MH` has, is not read.
- One date per run, and no sampling of date ranges.
- A holding with a cash `CSH_` ID has no exposures in the views, so it is
  dropped and reported. The library fails on such a portfolio.
- Model data is read from the `EQUITY_RISK_MODELS_DATA` tables, keeping the
  latest load of each row, as the stored procedures do, and not from the
  `EQUITY_RISK_MODELS` views, which show the same rows. The secure views made
  a run take about 150 s against 20 s.

## Tests

    python sql/test_sql.py

Runs the query for the six cases in `ax_risk_analytics-main/tests/data` (the model and date they are
built for) and compares every metric with the APO results the library's tests
use, to the same relative tolerance of 1e-5.
