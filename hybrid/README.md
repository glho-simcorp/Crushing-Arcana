# Python and SQL hybrid of axsf_analytics

[risk_hybrid.py](risk_hybrid.py) fetches the model data with a few small SQL
queries and has the `axsf_analytics` library do the maths. SQL does what it is
good at, reading the model tables filtered to the holdings, and numpy does the
matrix algebra.

It is the fastest of the three ways to run the analytics on a portfolio and a
benchmark file. On the Russell 3000 case (2,978 asset benchmark, model
`AXUS51-MH`, 2025-10-15):

| | Time |
| --- | ---: |
| [all SQL](../sql/README.md) | about 18 s |
| this hybrid | about 5 s: 4.4 s fetching, under 1 s calculating |

Like the SQL version it creates nothing in Snowflake. The role only needs
SELECT on `FOREMART_PROD.EQUITY_RISK_MODELS_DATA`.

## Run it

    python hybrid/risk_hybrid.py --portfolio portfolio.csv \
        --benchmark benchmark.csv --model AXUS51-MH --date 2025-10-15

The holdings files, options, login and results are the same as in
[sql/README.md](../sql/README.md), which also lists every metric and its unit:
`--portfolio-value`, `--benchmark-value`, `--asset-matrices` and `--out`,
default `risk_results.csv`. See
[holdings_template.csv](../sql/holdings_template.csv) for the file format. The
run prints the fetch and calculation times.

From Python:

    from risk_hybrid import run
    results = run(cursor, 'AXUS51-MH', '2025-10-15', portfolio, benchmark)

with the holdings as lists of dicts from `run_sql.read_holdings`, and
`results` a DataFrame of `section, metric, name, name2, value`.

## How it works

1. Six queries run side by side on one connection, each filtered to the
   holdings sent as one JSON literal: exposures, factor covariance, specific
   risk, issuer specific covariance, factor types, and price and exchange rate
   for holdings given as a quantity.
2. Each query reads the `_DATA` tables, keeps the latest load of each row and
   flattens the values stored as text, as the stored procedures do. The secure
   `EQUITY_RISK_MODELS` views would give the same rows but several times
   slower.
3. Holdings become weights as in the SQL version: a row's `WEIGHT`, else its
   value over the book's NAV.
4. The library's public functions run for the portfolio, the benchmark and
   their difference, the active weights, and the results are put in the same
   long form as the SQL version, with the same metric names.

## Differences from the all SQL version

- The library does the calculation, so the results are the library's own, not
  a second implementation that could drift.
- A holding with a cash `CSH_` ID is dropped and listed as
  `cash_not_supported`, where the SQL version reports it as `not_in_model`.
- A factor with no type in `ATTRIBUTE_DEFINITION` is left out of the factor
  type totals, the SQL version groups it as `UNKNOWN`.
- Everything else, such as one date per run, issuer specific covariance only
  and the benchmark as its own constituents, is as in the SQL version.

## When to use which

Use this by default. Use the SQL version when it has to run in Snowsight with
no Python, or the data must not leave Snowflake. A benchmark far larger than an
index, or a long date range, has not been tried here.

## Tests

    python hybrid/test_hybrid.py

Runs the checks of `sql/test_sql.py` on this code: the six cases in
`ax_risk_analytics-main/tests/data` against the APO results, to the library's 1e-5 relative
tolerance.
