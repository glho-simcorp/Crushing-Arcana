# AX Risk Terminal

A dark, dense risk workspace for a portfolio of equities on the Axioma equity
risk models in Snowflake, in the style of a trading terminal. It runs on your
machine: a Python server reads Snowflake, calculates with the `axsf_analytics`
library and serves one page. Nothing is deployed to Snowflake.

The library, and its test data, are Jordan Francis' project in
`ax_risk_analytics-main`, which this folder only reads: nothing in it is
changed or copied. This folder, `sql` and `hybrid` are separate from it.

    python UI/server.py

run from the root folder, signs in to Snowflake through the browser (as the
other scripts do), opens
`http://127.0.0.1:8050`, and starts loading the default model in the
background. Press Ctrl+C to stop it. Options: `--port`, `--model` (the model
to load at start, default `AXUS51-MH`), `--no-warm` and `--no-browser`. The
connection settings are those of `sql/run_sql.py`, so `SNOWFLAKE_USER`,
`SNOWFLAKE_ACCOUNT`, `SNOWFLAKE_ROLE` and `SNOWFLAKE_WAREHOUSE` work here too.
The role needs SELECT on `FOREMART_PROD.EQUITY_RISK_MODELS_DATA` and
`EQUITY_RISK_MODELS`. It needs the packages the library needs, plus
`snowflake-connector-python`, `fastapi` and `uvicorn`.

## What is in it

| Area | What it shows | Where it comes from |
| --- | --- | --- |
| Positions table | Net invested, % of book gross, each position's share of total, idiosyncratic and factor variance, specific and total risk, beta, MCTR, 1 day return, sector, industry, country, market cap. Group by sector, industry group, industry, market cap, country, asset class or long vs short. Click a value to edit it | `axsf_analytics` and the model's security tables |
| Summary | % idiosyncratic risk, % idiosyncratic plus industry, predicted beta (total, long, short), effective number of positions, gross, net, long and short exposure, volatility in $ and %, daily volatility, 95% value at risk, top 10 share of total and idiosyncratic variance | The risk decomposition |
| Factor drill down | Loading, exposure in $, % of book variance, % of factor variance and annual volatility of every factor, grouped by market, style, industry, and country or currency in global models | The risk decomposition and the factor covariance |
| Performance | The portfolio held at its current weights over a date range: idiosyncratic vs factor return, a decomposition into residual, each style factor and industries, returns by group, long vs short | Daily factor returns, exposures and specific returns |
| Visualize | Bubble chart of any two position metrics sized by a third | Positions |
| Side by side | Edit positions, then compare the new book to the old one in the summary and the factor table, with deltas | Two analyses |
| Stress test | 25 historical scenarios, in total and by factor type, with each position's contribution | Compounded factor returns of the window |
| Correlation | Predicted correlations between the largest positions, long then short | The model's asset covariance |
| Single stocks | Description, risk, factor loadings, cumulative return and the history of any factor loading | The model's security tables |
| Factor research | Factor returns over 1 day to 1 year, volatility, cumulative returns and the factor correlation | Factor returns and the covariance |

The time machine sets the model date. The model list is every equity model
with data, with the latest date that passed the data quality checks, and the
fixed income model AXGFIM CORE_V1.

### Correlation and covariance

The Correlation tab has two switches. *Investments* (risk entities in the fixed
income model) or *Factors*, and *Correlation* or *Covariance*. The investments
view is the predicted correlation of the largest positions; the factors view is
the model's full factor correlation, as a picture with the factor types as
bands, filtered to the factors the book holds, all factors or one type. Hover a
cell for the pair, its correlation and covariance. Covariances are annualized
percent squared.

## Fixed income: AXGFIM CORE_V1

Choosing `AXGFIM-CORE_V1` in the model list switches the terminal to the Axioma
Global Fixed Income Model, read from `FOREMART_PROD.FI_RISK_MODELS` (the role
needs SELECT on its views). The book is a portfolio and a benchmark side by
side, in market value, and the risk is shown **active** (portfolio less
benchmark) or **absolute**.

| Area | What it shows |
| --- | --- |
| Positions | Risk entities that open into their bonds: portfolio, benchmark and active weight, OAD, OASD, OAS, and each one's share of total, factor and specific variance. Group by risk entity, currency, rating, sector, asset category or country |
| Summary | Portfolio, benchmark and active: risk, factor and specific risk, shares of variance, duration (OAD), spread duration (OASD), DTS, OAS and yield |
| Risk decomposition | Variance by factor type, or the specific risk of each risk entity |
| Factor drill down | Exposure, volatility and variance share of the factors, by type |
| Visualize | Risk entities on any two metrics sized by a third |
| Correlation | As above, of the risk entities rather than the bonds |
| Fixed Income | Hedge level of the portfolio against the benchmark by currency and 1 year duration bucket, for the option adjusted duration and for the option adjusted spread duration: portfolio, benchmark, active and match (portfolio divided by benchmark), as contribution to duration or as weight |

**Specific risk is per risk entity.** The model's specific covariance is non
zero only between bonds of one risk entity, so the bonds of an entity share one
specific risk and it cannot be split fairly among them. It is shown on the
entity (and on any group of entities), never on a bond. Bonds without a risk
entity (cash, futures, municipals) each stand alone. The correlation view is
of risk entities too: an entity is its bonds held in the proportion of the
book's weights.

The maths is the model's: `variance = x'Fx + n'Sn` with `x` the sum of notional
times the bond's exposures. Exposures are scaled by the present value of one
unit of notional, so notional is the market value weight divided by PV. The
model's views carry no exchange rates, so a bond's market value is its own
currency's, and the currency factors carry the FX risk. The covariance is
annualized (the day count that annualizes it is not published), so only
annual risks are shown.

Holdings: upload a CSV with an `ISIN` (or `INSTRUMENT_ID`) column and
`PORTFOLIO_MM` and `BENCHMARK_MM` in $M (or `PORTFOLIO` and `BENCHMARK` in
USD), or Quick Add lines of `ISIN, portfolio $M, benchmark $M`. *Load Demo Book*
builds a sample portfolio and benchmark from the bonds in the model, so there is
something to look at; they are not real holdings. The first load of the model
reads 920 factors and about 86,000 bonds and takes up to a minute, a new bond
set fetches its exposures and specific covariance, then results stay in memory.
Performance history, stress tests, single stocks and factor research are not
built for fixed income yet.

### Not in it

The video this was modelled on also has an optimizer, hedge ideas, an
expected return and Sharpe forecast, portfolio IRR, notes, contacts and
integrations, an AI assistant and live intraday factors. None of those can be
made from the risk model data, so they are left out.

## Holdings

Upload a CSV or paste lines with Quick Add. A file needs a `TICKER` or
`AXIOMAID` column and one of these (headers are not case sensitive):

| Column | Meaning |
| --- | --- |
| `NET_INVESTED_MM` | Net invested in $M, negative for a short |
| `MARKET_VALUE` | The same in USD |
| `QUANTITY` | Shares, priced with the model's price and exchange rate |
| `WEIGHT` | A fraction of the AUM set in the toolbar |

A ticker is matched to the US listing first, then the primary listing of the
model's estimation universe, then the largest by market cap. Holdings that are
not in the model on the date, and cash, are listed as not used. The `Load
Demo Book` button loads 26 positions, and the page remembers your book until
the browser tab closes.

`% Gross` measures risk against the book's gross value. `% AUM` measures it
against the AUM you give, so a long short book's risk can be shown against the
capital behind it.

## Memory and speed

Everything fetched or calculated is kept in the server's memory, in one
session cache, and nothing is written to disk:

- the model data of a model and date: covariance, the universe of securities,
  issuer specific covariance, and the exposures of securities already held
- the analysis of a portfolio, so the same book is instant, and a changed
  book only fetches exposures of securities it has not held before
- histories: performance, factor returns of each scenario, stock histories

It is freed when the server stops, or with the Cache button's Clear. The
status line says whether a result was calculated or came from memory, and how
long it saved.

The first load of a model and date reads about nine tables from Snowflake and
takes 30 to 70 seconds on a small warehouse, which is why the default model
is loaded in the background while you open the page. After that a position
change takes about 0.1 s, a repeat is instant, and the first look at a
month of performance history about 10 s.

## Notes on the numbers

- Risks are annualized percent, the model's own units. Variance shares are of
  the total. The position contributions are weight times marginal
  contribution, so they add up to 100%.
- Predicted beta is the model's stored `PREDICTED_BETA_LOCAL_HEDGED`. A beta
  computed against the estimation universe came out lower for the stocks
  checked (AAPL 0.74 against 1.50), so what the stored beta is measured
  against is not known.
- The performance chart is a backtest of today's weights. A stock's return on
  a day is its exposures that day times that day's factor returns plus its
  specific return, which matched the stored 1 day return to about 0.03%.
  Returns are summed over days, as a percent of the base.
- A stress test is the factor part only: the portfolio's current loadings
  times the compounded factor returns of the window. Stocks' specific returns,
  and exposures that changed, are not in it.
- The correlation view and the position contributions use the model's issuer
  specific covariance, as the rest of Jordan's project does.

## Files

- [server.py](server.py): the web server and its JSON endpoints
- [engine.py](engine.py): the analytics, built on `axsf_analytics`
- [fi.py](fi.py), [fi_source.py](fi_source.py): the fixed income model's analytics and queries
- [source.py](source.py): the Snowflake queries
- [cache.py](cache.py): the in-memory session cache
- [scenarios.py](scenarios.py): the stress scenarios
- [static/](static): the page, its styles and its charts, with no libraries
  ([fi.js](static/fi.js) is the fixed income part)

## Tests

    python -m unittest discover -s UI -p "test_*.py" -v

These need no Snowflake. They run the engine on the test fixtures in
`ax_risk_analytics-main/tests/data` and
check its risk, factor loadings and marginal contributions against the APO
results, that the shares add up, and how the cache behaves: a repeat is served
from memory, a changed portfolio fetches only new exposures, concurrent
requests share one calculation, the least recently used entries are dropped
and clearing frees everything. `test_fi.py` checks the fixed income model on a
small synthetic one: the variance against a dense calculation, that
contributions add up, that specific risk adds up over risk entities, that
active risk is zero when the portfolio is the benchmark, the duration tables
and the correlation. There is no reference result from the provider for it
yet, so these do not confirm the model's scale or horizon.
