# Equity Risk Models in Snowflake: Schema and Semantics

Context file for AI assistants working with Axioma **equity** factor risk models
in `FOREMART_PROD`. Companion to the fixed-income notes
([model overview](model-overview.md), [flat-file mapping](flat-file-mapping.md),
[relationships](relationships.md)), which cover `FI_RISK_MODELS`.

## Source and Status

Everything below comes from read-only queries run on 2026-12-15 against
`FOREMART_PROD`, plus a read of the `ax_risk_analytics` repo (Python package
`axsf_analytics`) in `ax_risk_analytics-main/`. Statements are tagged:

- **Verified**: observed in live data or reproduced numerically.
- **Library**: how `axsf_analytics` treats the data. It is checked against
  Axioma Portfolio Optimizer (APO) to 1e-5, which makes it strong evidence.
- **User**: stated by the data owner/user in chat on 2026-12-15 (suffix
  meanings, horizon rules, duplicate handling, specific-risk scaling).
- **Inferred / Open**: not confirmed. Do not treat as fact.

Sample date for all data checks: **2026-12-14**. Detailed samples use model
**`AXUS51-MH`** (US 5.1, medium horizon); a survey of all models with data
on that date is in [Survey of All Models](#survey-of-all-models).

The user wrote the schema names as `EQUITY_MODELS`; the real names are
`EQUITY_RISK_MODELS` (views) and `EQUITY_RISK_MODELS_DATA` (tables).

## Connection (read-only)

| Setting | Value |
| --- | --- |
| Account | `ry37894.east-us-2.azure` (host `ry37894.east-us-2.azure.snowflakecomputing.com`) |
| Database | `FOREMART_PROD` |
| Role | `ORG_FIRISKMODELS_ROLE` (reads both FI and equity schemas) |
| Warehouse | `US5_SIM_FIRISK_P_WH1` |
| Authenticator | `externalbrowser` (interactive; every new connection asks for a browser login) |
| User | the SimCorp login, `<login>@simcorp.com` |

The repo's own scripts use a different account/role/warehouse
(`SIMCORP-US5_QONTIGO_RESEARCH`, `ORG_PRODUCT`, `US5_QTOPRD_D_WH1`) to read the
same schemas. Python: `snowflake-connector-python` with
`authenticator='externalbrowser'`.

Other schemas in `FOREMART_PROD`: `CALENDARS`, `CURRENCIES`, `CURVES`,
`ENTITLEMENTS*`, `FI_RISK_MODELS(_DATA)`, `GICS(_DATA)`, `IDS`, `MAC`,
`REFERENCE`, `SUPPLEMENTAL_FACTOR_LIBRARIES(_DATA)`, `UTILS`, and
`EQUITY_RISK_MODELS_UPCOMING` (see Related Schemas).

## Layering

| Schema | What it is |
| --- | --- |
| `EQUITY_RISK_MODELS_DATA` | 26 base tables, most clustered on `(model_name, business_date)`, plus 3 views. Holds the raw loads, including reloaded duplicates. |
| `EQUITY_RISK_MODELS` | 25 views over the tables. Drops load plumbing (`INGESTION_ID`, `LOAD_COUNTER`, `QONTIGO_ID`), adds `DATA_GRADE` and `LINKS`. Described in the README as secure views with row-level entitlement; slower to compile (2-8x) than the tables. |

Wide tables keep one row per entity with the values in a `VARIANT` column
(`EXP_DATA`, `COV_DATA`, `PFR_DATA`, `FACTOR_DATA`). The `_KV` views unpivot
them into `KEY`/`VALUE` rows. In `SECURITY_EXPOSURES` the raw `VARIANT`
contains every factor key with `null` for zeros; the `_KV` view has about 19
rows per security, so it appears to drop the nulls (**inferred**).

Every view/table carries the key `(BUSINESS_DATE, MODEL_NAME[, AXIOMAID])`.
`FAMILY_MODEL_NAME` (e.g. `AXUS51`) groups the models of one family.
`FACTOR_LIBRARY` is keyed by family only.

Column comments exist only at table level; no column comments, no declared
constraints, and view DDL is not visible to this role (`GET_DDL` fails,
`INFORMATION_SCHEMA.VIEWS.VIEW_DEFINITION` is empty).

## Tables and Views

Each is loaded from an Axioma flat file. Row counts are Snowflake metadata
(approximate), for the `_DATA` tables.

| Object | File | Grain / content | Rows |
| --- | --- | --- | ---: |
| `SECURITY_DESCRIPTION` | `.idm` | Security master per date: `AXIOMAID`, `ISIN`, `CUSIP`, `SEDOL`, `TICKER`, `COMPOSITE_FIGI`, `DESCRIPTION`, `COUNTRY`, `CURRENCY`, `EXCHANGE`, `MIC`, `COMPANYID`, `COMPANY_NAME`, `ASSET_TYPE/CLASS/SUBCLASS` | 10.0 bn |
| `SECURITY_DESCRIPTION_VALIDITY` | | Same, collapsed to validity periods per `AXIOMAID` | 14.5 m |
| `SECURITY_ATTRIBUTE` | `.att` | `CURRENCY`, `ROLLOVER_FLAG`, `PRICE`, `MARKET_CAP`, `V20_DAY_ADV`, `V20_DAY_MDV`, `V60_DAY_MDV`, `V1_DAY_RETURN`, `HISTORICAL_BETA` (the `_DATA` table also has `CUMULATIVE_RETURN`) | 10.0 bn |
| `SECURITY_EXPOSURES` / `_KV` | `.exp` | Factor exposures per security | 10.0 bn |
| `SECURITY_RISK_ATTRIBUTE` | `.rsk` | `SPECIFIC_RISK`, `TOTAL_RISK`, `SPECIFIC_RETURN`, `ESTIMATION_UNIVERSE`, `ESTIMATION_UNIVERSE_WEIGHT`, `INDUSTRY_SOURCE` (the `_DATA` table also has `PREDICTED_BETA`, null in the sample) | 10.0 bn |
| `SECURITY_BETA` | `.bet` | `HISTORICAL_BETA(_TRADE/_HOME)`, `NUMBER_OF_RETURNS`, `PREDICTED_BETA_LOCAL_HEDGED`, `_LOCAL_UNHEDGED`, `_GLOBAL_UNHEDGED`. `SECURITY_BETA_FIX` is an undocumented copy (no comment, no clustering) that exists for 16 models only (`AXAPxJP4`, `AXDMxUS4`, `AXEM4`, `AXNA4`, each as MH/SH and `-S`), with 94-142 m rows per model and dates up to 2026-10-02; its purpose (a beta correction) is **inferred**. | 10.0 bn |
| `FACTOR_COVARIANCE_MATRIX` / `_KV` | `.cov` | Square factor covariance: one row per factor, `COV_DATA` holds the row | 65 m |
| `ISSUER_SPECIFIC_COVARIANCE` | `.isc` | Specific covariance between securities of one issuer, `AXIOMAID1/2`, `COVARIANCE` | 1.7 bn |
| `COMPARABLE_COMPANY_SPECIFIC_COVARIANCE` | `.ccsc` | Same shape, between comparable companies | 3.0 bn |
| `FACTOR_RETURNS` | `.ret` | Daily `RETURN`, `CUMULATIVE_RETURN` per factor | 65 m |
| `PERIODIC_FACTOR_RETURNS` | `.pret` | Returns per `PERIODIC_DATE` (`PFR_DATA`). Populated only for the 37 `-S` (statistical) models, back to 1982 for `AXUS51-*-S`, 1996 for several others; there are more distinct `PERIODIC_DATE`s than business dates (for example 11,578 vs 11,322). Empty for fundamental models. | 42 m |
| `FACTOR_HIERARCHY` | `.hry` | `FACTOR_NAME`, `PARENT`, `LEVEL` | 35 m |
| `FACTOR_LIBRARY` / `_KV` | `.csv` | Raw descriptor values per security, per family: `FACTOR_DATA` has keys like `AMIHUD LIQUIDITY 125 DAY`, `BOOK TO PRICE QUARTERLY`, `ANNUAL RETURN EXCL PREV MONTH` | 2.4 bn |
| `FACTOR_MIMICKING_PORTFOLIOS`, `PURE_FACTOR_PORTFOLIOS` (+`_KV`) | `.fmp`, `.pfp` | One row per `AXIOMAID` with a `VARIANT` (`FMP_DATA`, `PFP_DATA`) of small decimal weights per factor (for example `AXUS51-MH` pure factor portfolio: `AEROSPACE & DEFENSE` 0.00041, `BANKS` 0.00058). `.fmp` exists only for five 4.0 models (`AXAU4-MH`, `AXJP4-MH`, `AXUS4-MH`, `AXUSSC4-MH`, `AXWW4-MH`); `.pfp` for 37 fundamental models, about 3,087 securities for `AXUS51-*` (probably the estimation universe, **inferred**). | 188 m, 1.2 bn |
| `CURRENCY` | `Currencies*.att` | `CURRENCY_CODE`, `DESCRIPTION`, `EXCHANGE_RATE`, `RISK_FREE_RATE`, `CUMULATIVE_RFR` | 82 m |
| `ATTRIBUTE_DEFINITION` (+`_RAW`) | | Data dictionary: column datatype, type, unit, file column name, description, validity | 28 k |
| `RISK_MODEL` | | The model list | 75 |
| `RISK_MODEL_ENTITLEMENT`(`_ALL_CLIENTS`) | | Which client/share sees which model | |
| `READINESS_STATUS` / `_CURRENT` | | Data-quality outcome (`PASSED`) per model, date and grade | 0.9 m |
| `LATEST_INGESTION`, `LATEST_INGESTION_STATUS` | | Ingestion log: one row per table and ingestion. The sample model has 2,882 rows, so it is a history despite the name. | |
| `CORP_ACTIONS`, `CORP_ACTIONS_XML`, `FILE_DEFINITION` | | Present in `_DATA` only. `CORP_ACTIONS` is not model-specific (`MODEL_NAME` is null): 24.7 m rows from 2000-01-03 to 2026-12-15 with `EX_DT`, `AXIOMA_ID`, `TYPE` (`cash` 14.6 m, `simple` 9.9 m, `composite` 0.2 m), `CA_SEQUENCE`, `ASSET_TYPE` (for example `cash_div`), `ASSET_SUB_TYPE` (`gross-dividend`), `ASSET_SHARES_AF`, `ASSET_VALUE`, `ASSET_CURRENCY`. `CORP_ACTIONS_XML` and `FILE_DEFINITION` (empty) not examined. | 25 m, 0.2 m, 0 |

The `_KV` views (`SECURITY_EXPOSURES_KV`, `FACTOR_COVARIANCE_MATRIX_KV`,
`FACTOR_LIBRARY_KV`, `FACTOR_MIMICKING_PORTFOLIOS_KV`, `PURE_FACTOR_PORTFOLIOS_KV`)
have no table of their own. `_DATA` also has three views of its own:
`RISK_MODEL_ENTITLEMENT`, `READINESS_STATUS_CURRENT` and
`RISK_MODEL_ENTITLEMENT_ALL_CLIENTS`.

## Models

- `RISK_MODEL` lists 75 models. `FAMILY_MODEL_NAME` is the family (`AXUS51`,
  `AXWW51`, `AXNA4`, `AXEU4`, `AXJP4`, `AXUK4`, `AXCN4`, `AXAU4`, `AXCA4`,
  `AXAP4`, `AXEM4`, `AXUSSC4`, ...) and `MODEL_NAME` the variant.
- Model suffixes (**User**): `-SH` short horizon, `-MH` medium horizon, `-TH`
  trading horizon. `-S` is a statistical model (principal components, see
  below). `-FL` is a fundamental model. Observed: `-FL` models (for example
  `AXUS51-FL`, `AXAP4-FL`) appear in `READINESS_STATUS` and
  `RISK_MODEL_ENTITLEMENT` but have no rows in the equity data views (0 rows
  for `AXUS51-FL`) and are not in `RISK_MODEL`. A model name such as
  `AXUS51-TH-S` is the statistical version of the trading-horizon model.
- Models with data on 2026-12-14 in the factor views: 79. `RISK_MODEL` lists 75
  and `RISK_MODEL_ENTITLEMENT` has 119 rows for `AXIOMASUPPORT`; the
  differences were not reconciled.
- `FILE_MODEL_NAME` is the APO/flat-file name: `AXUS51-MH` is `US51AxiomaMH`.
  Both naming schemes appear in the repo.
- `NUMERAIRE` is the model currency (USD for US/EM/world, local for others);
  `HAS_PRELIMINARY` is true only for the Asia-Pacific, China and Europe
  models in the listing; `IS_ENTITLED` is true for all 75.
- `DATA_GRADE` is `PRELIMINARY` (earlier, same-day) or `FINAL`. `UNKNOWN`
  occurs a few times in readiness. Views carry it per row.
- History in readiness (FINAL, through 2026-12-14): US 4/5/5.1 from
  1982-01-04 (11,329 dates), North America, world, Europe, Asia from about
  1996-12-31 to 1997 (about 7,700-7,800 dates). Some old models stop earlier
  (for example `AXWWxUS21-SH` ends 2024-05-23).
- `ATTRIBUTE_DEFINITION` has 21 families, `AXUS51` with 1,412 rows and `AXWW51`
  with 3,204. Its `VALID_TO` is the sentinel `9999-12-31`, not `NULL`.

## Horizons (SH, MH, TH)

**User** (slide "WW5.1 Horizon Variations", stated for the 5.1 world-wide
model; applying it to the other 5.1 models is assumed, not confirmed).
Half-lives for the covariance matrix construction:

| Parameter | TH | SH | MH |
| --- | --- | --- | --- |
| Variance half-life | 20 days | 60 days | 125 days |
| Correlation half-life | 125 days | 125 days | 250 days |

Data windows for descriptors that vary by horizon:

| Factor | TH | SH | MH |
| --- | --- | --- | --- |
| Exchange Rate Sensitivity | 26 weeks | 52 weeks | 104 weeks |
| Market Sensitivity | 26 weeks | 52 weeks | 104 weeks |
| Downside Risk | 1 month | 3 months | 6 months |
| Residual Volatility | 1 month | 3 months | 6 months |
| Liquidity | 1 month | 3 months | 6 months |

**Verified** on `AXUS51-SH`, `-MH`, `-TH` (2026-12-14): each horizon is a separate
model with its own exposures, covariance, specific risk and factor returns.

| | `AXUS51-SH` | `AXUS51-MH` | `AXUS51-TH` |
| --- | --- | --- | --- |
| Factors | 95 | 93 | 96 |
| Styles | 20 | 18 | 21 |
| AAPL (US line) factor risk / specific risk / total risk (%) | 26.92 / 30.66 / 40.80 | 26.22 / 34.16 / 43.06 | 23.89 / 30.15 / 38.46 |
| Total risk reconstructed from x'Fx + s^2 | matches | matches | matches |

- The extra styles: SH adds `SHORT-TERM MOMENTUM` and `OPINION DIVERGENCE`
  over MH; TH adds those two and `ONE-DAY REVERSAL`. The other 18 styles are the
  same in all three.
- Factor volatilities (annual %) differ by horizon, for example `MARKET
  INTERCEPT` 15.6 (SH), 13.3 (MH), 16.7 (TH); `RESIDUAL VOLATILITY` 6.7, 7.1,
  4.1; `EXCHANGE RATE SENSITIVITY` 3.0, 2.6, 5.3. The shorter the half-life,
  the more the volatilities react to recent data.
- Daily factor returns differ by horizon too (`SIZE` on 2026-12-14: SH -0.171,
  MH -0.263, TH -0.336), because the exposures that the regression uses differ.
- Everything else (units, keys, table layout) is the same across horizons. A
  portfolio must use the same model for exposures, covariance and specific
  risk.

## Statistical Models (`-S`)

**User**: `-S` models are statistical, built by principal components.
**Verified**: the factors are `STATISTICAL FACTOR 1`...`N` (type `STATISTICAL`),
with N = 15, 20 or 40 depending on the model (US 5.1: 20; world 5.1: 40).
Multi-currency statistical models keep the currency factors (about 70) on top
of the principal components, so their covariance is 90 or 110 factors wide;
single-country ones (`AXUS51-MH-S`: 20 x 20) are just the components. Exposures
(AAPL, `AXUS51-MH-S`) are small signed loadings, for example -0.087 and 0.039.
There are no industry, style or country factors and `FACTOR_HIERARCHY` is
empty for them. They cover more securities than the fundamental model
(`AXUS51-MH-S` 12,969 vs `AXUS51-MH` 11,329). They are the only models with
`PERIODIC_FACTOR_RETURNS`.

## Survey of All Models

Surveyed on 2026-12-14 from `ATTRIBUTE_DEFINITION` (factor types valid on that
date), the covariance view (factor count) and the exposure and specific
covariance views. Medium-horizon fundamental models are shown; SH and TH
variants differ by one to three styles (see Horizons). The type counts can
differ by one from the covariance dimension (for example `AXWW51-MH` types sum
to 258 and the covariance has 257), probably from definition validity.

| Family | Cov factors | Country | Currency | Industry | Style | Other | Securities | ISC rows | Statistical sibling (`-S`) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | --- |
| `AXUS51` | 93 | | | 74 | 18 | market 1 | 11,329 | 2,782 | 20 PCs |
| `AXUS4`, `AXUSSC4` | 82, 81 | | | 68 | 13, 12 | market 1 | 10,703 | 1,460 | 15 PCs |
| `AXUS5-TH` | 89 | | | 69 | 19 | market 1 | 11,329 | 2,782 | 15 PCs |
| `AXCA4` | 38 | | | 23 | 14 | market 1 | 1,600 | 24 | 15 PCs |
| `AXAU4` | 33 | | | 20 | 12 | market 1 | 1,736 | 8 | 15 PCs |
| `AXJP4` | 68 | | | 54 | 13 | market 1 | 3,933 | 8 | 15 PCs |
| `AXUK4` | 55 | | | 40 | 14 | market 1 | 1,729 | 27 | 15 PCs |
| `AXCN4` | 54 | | | 41 | 11 | market 1, local 1 | 12,730 | 7,208 | 15 PCs |
| `AXNA4` | 155 | 2 | 71 | 70 | 12 | market 1 | 12,974 | 3,440 | 20 PCs + 70 currency |
| `AXNALM4` | 190 | | 71 | 91 | 27 | regional 2 | 12,373 | 2,108 | none |
| `AXEU4` | 179 | 38 | 71 | 58 | 12 | market 1 | 9,502 | 3,907 | 20 PCs + 70 currency |
| `AXAP4` | 169 | 17 | 71 | 68 | 12 | market 1, local 1 | 37,629 | 11,406 | 20 PCs + 70 currency |
| `AXAPxJP4` | 168 | 16 | 71 | 68 | 12 | market 1, local 1 | 33,156 | 10,620 | 20 PCs + 70 currency |
| `AXDMxUS4`, `AXDMxUS51` | 175, 181 | 24 | 71, 70 | 68, 70 | 12, 16 | market 1 | 21,541 | 7,354 | 20 PCs + currency |
| `AXEM4` | 215 | 68 | 72 | 63 | 12 | market 1, local 1 | 34,610 | 10,742 | 20 PCs + currency |
| `AXWW4` | 245 | 93 | 71 | 68 | 12 | market 1, local 1 | 59,206 | 18,272 | 20 PCs + currency |
| `AXWW51` | 257 | 93 | 71 | 74 | 18 | market 1, local 1 | 59,206 | 18,272 | 40 PCs + 70 currency |
| `AXWWLM4` | 402 | 94 | 73 | 199 | 37 | local 3 | 59,206 | 18,272 | none |
| `AXWWMP4` | 260 | 93 | 71 | 68 | 12 | market 1, local 1, macro 16 | 59,206 | 18,272 | none |

Answers to "do the regional and world models add country and currency
factors?": yes for the multi-country, multi-currency models (North America,
Europe, Asia-Pacific, developed ex-US, emerging, world). Single-country models
(US, Canada, Australia, Japan, UK, China) have only industries, styles and a
market factor. `AXWW51-MH` country factors (93) include the United States,
and its single `LOCAL` factor is `DOMESTIC CHINA`; the market factor is named
`GLOBAL MARKET` (US 5.1 has `MARKET INTERCEPT`; Europe has `EUROPEAN MARKET`).
Currency factors are three-letter codes (`USD`, `EUR`, ...), plus `VER`. The
styles of 4.0 models are fewer and differently named (Europe: `GROWTH`,
`PROFITABILITY`, `VOLATILITY`); 5.1 names are the `AXUS51-MH` ones plus
`NONLINEAR RESIDUAL STRUCTURE US/DM/EM` for the world model.

- `FACTOR_HIERARCHY` has three levels in every fundamental model
  (`INDUSTRIES`, `INDUSTRY GROUPS`, `SECTORS`): 74 / 25 / 11 for both
  `AXUS51-MH` and `AXWW51-MH`, 58 / 24 / 11 for Europe, 54 / 24 / 11 for Japan.
- `COMPARABLE_COMPANY_SPECIFIC_COVARIANCE` is populated only for the six
  `AXWW51` models (86 k to 1.3 m rows per model and date); all other models
  have only issuer specific covariance.
- Issuer specific covariance rows: 8-27 for the small single-country models
  (Australia, Japan, Canada, UK), thousands for the larger ones (`AXUS51` 2,782,
  `AXCN4` 7,208), and 18,272 for the world models.
- Most models have data from 1996-12-31 or 1997-01-02; the US models from
  1982-01-04; `AXWWMP4-MH` from 2004-01-02; `AXJP4` from 1997-06-02.

## What `AXUS51-MH` Contains (2026-12-14)

**Factors: 93.** 18 styles, 74 industries and one `MARKET INTERCEPT`
(industries are GICS industries; the `FACTOR_HIERARCHY` `LEVEL` values
are `INDUSTRIES` 74, `INDUSTRY GROUPS` 25, `SECTORS` 11, with parents such as
`BANKS-G`, `CAPITAL GOODS-G`, `COMMUNICATION SERVICES-S`). Styles: Earnings
Yield, Value, Leverage, Profit Growth, Profit Quality, Dividend Yield,
Investment, Size, Liquidity, Market Sensitivity, Residual Volatility,
Medium-Term Momentum, Short Interest, Crowding, MidCap, Downside Risk,
Nonlinear Residual, Exchange Rate Sensitivity. `ATTRIBUTE_DEFINITION` tags
these as `STYLE`, `INDUSTRY` or `MARKET` (the intercept), matching the repo's
`factor_types.csv` fixture. There are no country or currency factors in this
model.

**Covariance:** full 93 x 93 square (8,649 rows), symmetric, all `FINAL`.

**Exposures:** 10,710 securities and 205,660 non-zero rows. Styles look
standardized (AAPL Size 0.53, Value -0.27). The market intercept and the
security's industry are 1.0.

**Specific covariance:** 2,782 `ISSUER_SPECIFIC_COVARIANCE` rows; 0
`COMPARABLE_COMPANY_SPECIFIC_COVARIANCE` rows for this model and date.

## Related Schemas

- **`EQUITY_RISK_MODELS_UPCOMING`**: the same view names (plus
  `RISK_MODEL_FACTOR_LIBRARY_ENTITLEMENT`). For sampled models and dates it
  returns the same rows as the main views (`AXAP4-MH` factor returns:
  169 `PRELIMINARY` rows on 2026-12-15 and 507 `FINAL` rows 2026-12-10 to 12-14
  in both). On 2026-12-14 or later it has 12 models with `PRELIMINARY` and 79 with
  `FINAL` data. What distinguishes it from the main schema (earlier access,
  entitlement) is **open**. Its `RISK_MODEL` view fails with "Error in secure
  object" for this role.
- **`SUPPLEMENTAL_FACTOR_LIBRARIES(_DATA)`**: a separate factor library with
  its own `ATTRIBUTE_DEFINITION`, `FACTOR_LIBRARY(_KV)`, `SECURITY_DESCRIPTION`,
  `LATEST_INGESTION_STATUS` and entitlement views. Not examined further.
- Other schemas that the equity data depends on: `CALENDARS`, `CURRENCIES`,
  `GICS`, `IDS`, `REFERENCE` (not examined).

## Identifiers and Listings

`AXIOMAID` identifies a **listing**, not a company. `COMPANYID` groups listings
of one company. Example: AAPL has a US line `Q8L3JXGU1` (USD, NASDAQ, price
332.67) and a Mexican line `UZ6NXQZT0` (MXN, price 6,588.88). They have
identical exposures but different specific risk (34.16 vs 34.35), and the
estimation-universe flag `*` with a weight (0.8652) is only on the primary
line. A ticker is not unique: MSFT returned four `AXIOMAID`s. Match tickers
with `COUNTRY` and `CURRENCY`, as the app does.

## Units and Scaling

**Verified** reconstruction on 2026-12-14 for three listings (AAPL US and two
MSFT lines, `Y1SWVDLV8` and `4J4J3GYD7`): with exposure vector `x` over the 93 factors,
covariance `F` from `FACTOR_COVARIANCE_MATRIX_KV` and `SPECIFIC_RISK` `s`,

    sqrt(x'Fx + s^2) = TOTAL_RISK

to 4 decimals (AAPL: factor variance 687.65, `s` 34.1562, total 43.0616).
Therefore:

| Item | Unit |
| --- | --- |
| `FACTOR_COVARIANCE_MATRIX(_KV)` | Annualized, percent squared. Diagonal square roots run from 1.53 to 31.87 (annual % volatility). |
| `SPECIFIC_RISK`, `TOTAL_RISK` | Annualized percent (34.2 means 34.2%). |
| `SECURITY_EXPOSURES(_KV)` | Unitless factor loadings per unit of weight. Not PV-scaled, unlike the fixed-income model. |
| `FACTOR_RETURNS.RETURN` | Daily, in percent (**Verified** pattern; for example -3.12). |
| `FACTOR_RETURNS.CUMULATIVE_RETURN` | A compounded index level, not a percent: ratio of consecutive values equals `1 + RETURN/100` on 8 of 8 checked day pairs (`MARKET INTERCEPT` and `SIZE`, 2026-12-08 to 2026-12-14; for example 28.44 to 28.51 for a 0.24% return). Starting level not checked. |
| `SECURITY_ATTRIBUTE.V1_DAY_RETURN` | Percent (ATTRIBUTE_DEFINITION). |
| `PRICE`, `MARKET_CAP`, ADV, MDV | Quotation currency (ATTRIBUTE_DEFINITION). |
| `CURRENCY.EXCHANGE_RATE` | Rate to the model's base currency (USD for `AXUS51-MH`; EUR 1.0741, JPY 0.006175). |
| `CURRENCY.RISK_FREE_RATE` | Described as annualized; stored as a decimal (USD 0.0391). Whether this is a fraction or percent is **Open**. |
| `ISSUER_SPECIFIC_COVARIANCE.COVARIANCE`, `COMPARABLE_COMPANY_SPECIFIC_COVARIANCE.COVARIANCE` | **User**: specific risk follows the flat-file scaling described in [flat-file mapping](flat-file-mapping.md): specific risk (`.rsk`) is a percent and specific covariance (`.isc`) is the covariance as a decimal squared with no x100. **Library**: multiplies by 10^4 to match percent squared; each pair appears once and the library fills both orientations. **Verified**: 2,782 `AXUS51-MH` rows, no diagonal rows, no reverse pairs, median 0.098, 99th percentile 0.90. The maximum, 3.9998, is a pair of securities that both have specific risk 200% (the apparent cap, 2.0 as a decimal, so 2.0 x 2.0 = 4.0 for a perfectly correlated pair), which confirms the decimal-squared unit. The same holds for `.ccsc` in `AXWW51-MH`. |

The factor covariance has no separate annualization day-count or horizon
column (compare the fixed-income model, which needs one). The horizon is
built into the model: SH, MH and TH are separate models with different
half-lives (see Horizons), all stored annualized.

## Data Conventions and Pitfalls

- **Case of factor names differs by layer.** The views return upper case
  (`SIZE`, `MARKET INTERCEPT`). The `_DATA` table `FACTOR_COVARIANCE_MATRIX`
  stores title case (`Size`; a query with `'SIZE'` returned nothing). The repo
  upper-cases before joining to exposure keys. `ATTRIBUTE_DEFINITION` has both
  (`ATTRIBUTE_NAME` upper, `FILE_COLUMN_NAME` title case).
- **Reloads.** A date can be loaded twice. `SECURITY_RISK_ATTRIBUTE` in `_DATA`
  has two `LOAD_COUNTER` values for `AXUS51-MH` on 2026-12-09 (22,668 rows,
  every `AXIOMAID` twice) and one on all other dates since 2026-06-01. **User**:
  the views do not include duplicates. **Verified**: for the same model and
  date the view returns 11,334 rows against 22,668 in the table. Reading
  `_DATA` directly therefore needs the latest `TRANSACTION_TIME` per key (the
  repo does this).
- **Securities without exposures.** `SECURITY_EXPOSURES` (wide) has 11,329
  `AXUS51-MH` securities on 2026-12-14 but `SECURITY_EXPOSURES_KV` has 10,710.
  The 619 missing ones presumably have no non-null exposure (**inferred**).
- **`TRANSACTION_TIME`** is `TIMESTAMP_TZ` in US Pacific time.
- **Dates with data:** use `READINESS_STATUS_CURRENT` to find the last
  `FINAL`/`PASSED` date per model (`AXUS51-MH`: 2026-12-14). 2026-12-15 had
  only preliminary loads for some models at the time of the check.
- **Predicted beta:** `SECURITY_BETA.PREDICTED_BETA_LOCAL_HEDGED` is set for the
  AAPL and MSFT primary lines (1.496 and 0.980); `_LOCAL_UNHEDGED` and
  `_GLOBAL_UNHEDGED` were null for them, as was `_DATA...PREDICTED_BETA`.
- **Attribute units** in `ATTRIBUTE_DEFINITION` are filled only for
  `SECURITY_ATTRIBUTE`; the covariance, risk and exposure rows have none and
  most have no description. The model's `ATTRIBUTE_TYPE` values seen: `ID`,
  `STYLE`, `INDUSTRY`, `ATTRIBUTE`, `SET`, `NA`.
- **Cost.** Tables hold 1-10 bn rows. Always filter `MODEL_NAME` and
  `BUSINESS_DATE` (the clustering keys) and restrict by `AXIOMAID`.

## Relationship to the Library

`axsf_analytics` computes: total variance = `x'Fx + specific variance`, with
specific variance a diagonal of `SPECIFIC_RISK^2` plus the ISC/CCSC off-diagonal
pairs scaled by 10^4. Results are returned in /100 percent (a fraction). It
expects, as `DataFrame`s:

| Library arg | Source |
| --- | --- |
| `exp` | `SECURITY_EXPOSURES_KV` (pivoted) |
| `cov` | `FACTOR_COVARIANCE_MATRIX_KV` (pivoted wide) |
| `rsk` | `SECURITY_RISK_ATTRIBUTE` |
| `off_diag_spec_cov` | `ISSUER_SPECIFIC_COVARIANCE` and/or `COMPARABLE_COMPANY_SPECIFIC_COVARIANCE` |
| `factor_types` | `ATTRIBUTE_TYPE` per factor from `ATTRIBUTE_DEFINITION`: `STYLE` (18), `INDUSTRY` (74), `MARKET` (1, the intercept); fixture `tests/data/risk_args/factor_types.csv` |

`SECURITY_EXPOSURES_KV` rows for `CSH_` (cash) ids are dropped by the library
(`_shape_exp`); a portfolio holding one fails. The Streamlit app and stored
procedures read the `_DATA` tables with `LATERAL FLATTEN`, equal to the `_KV`
views.

## Differences from the Fixed-Income Schema

| Topic | Equity (`EQUITY_RISK_MODELS`) | Fixed income (`FI_RISK_MODELS`) |
| --- | --- | --- |
| Exposure scale | Per unit of weight, unitless | Notional-scaled; divide by `FUNDED_PV_LOCAL` to match flat files |
| Covariance | Annualized, percent squared, no separate day count | Annualized with a holiday-corrected day count not in the data |
| Risk units | Percent | Per the FI notes |
| Factors | 93 in `AXUS51-MH` (styles, industries, intercept) | 920 (spreads, rates, inflation, currency, vega) |
| Model key | `MODEL_NAME` + `FAMILY_MODEL_NAME` | `UNIVERSE_NAME`, `MODEL`, `FAMILY` |
| Specific covariance | `.isc` and `.ccsc`, pairs once | Both orientations, PV-normalized |
| Data grade | `PRELIMINARY` / `FINAL` | Not used the same way |

## Open Questions

Resolved in this version: horizon meanings and half-lives, `-S` and `-FL`
meanings, duplicate handling in the views, ISC/CCSC scaling (see Horizons,
Statistical Models, Units and Scaling and Data Conventions).

1. Whether the half-life and window table for `WW5.1` also holds for the other
   5.1 models (`AXUS51`, `AXDMxUS51`) and for the 4.0 models, which have only
   `-MH` and `-SH`.
2. Why `-FL` models are in readiness and entitlement but have no equity data
   in the views, and why `RISK_MODEL` has 75 rows against 79 models with data.
3. `CUMULATIVE_RETURN` start level, and the unit of `CURRENCY.RISK_FREE_RATE`
   (decimal 0.0391 for USD, described as annualized).
4. Meaning of `PERIODIC_DATE` and the more-than-business-dates count in
   `PERIODIC_FACTOR_RETURNS`; purpose of `SECURITY_BETA_FIX`.
5. What distinguishes `EQUITY_RISK_MODELS_UPCOMING` from the main views.
6. `SUPPLEMENTAL_FACTOR_LIBRARIES`, and how `FACTOR_LIBRARY` descriptors feed
   the model factors.
7. The row-level filtering applied by the secure views.
