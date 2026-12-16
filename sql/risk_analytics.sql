-- Portfolio risk analytics from Axioma equity risk model data, in one
-- Snowflake SQL query. It reproduces src/axsf_analytics/axsf_analytics.py
-- and returns every result as rows of
--
--     section, metric, name, name2, value
--
-- the long form tests/data/expected/*.csv uses. See sql/README.md for the
-- holdings format, every metric and its unit.
--
-- Run it with sql/run_sql.py, which fills in the two marked regions below, or
-- by hand: set the variables, replace the two holdings CTEs, and run the SET
-- statements followed by the query.

-- >>> PARAMETERS
SET model_name = 'AXUS51-MH';
SET business_date = '2025-10-15';
-- NAV that weights are measured against; NULL uses the sum of the holdings'
-- market values
SET portfolio_value = NULL;
SET benchmark_value = NULL;
-- TRUE adds the asset covariance and correlation matrices of the portfolio's
-- assets, which grow with the square of the number of holdings
SET with_asset_matrices = FALSE;
-- <<< PARAMETERS

-- >>> HOLDINGS
-- one row per holding: AXIOMAID plus either WEIGHT (a fraction of the NAV),
-- MARKET_VALUE (in the model's numeraire) or QUANTITY (shares or nominal,
-- priced with the model's own price and exchange rate)
WITH portfolio_input AS (
    SELECT value:AXIOMAID::STRING AS axiomaid,
           TRY_TO_DOUBLE(value:QUANTITY::STRING) AS quantity,
           TRY_TO_DOUBLE(value:MARKET_VALUE::STRING) AS market_value,
           TRY_TO_DOUBLE(value:WEIGHT::STRING) AS weight
    FROM TABLE(FLATTEN(input => PARSE_JSON($$[
        {"AXIOMAID": "Q8L3JXGU1", "WEIGHT": 1.0}
    ]$$)))
),
benchmark_input AS (
    SELECT value:AXIOMAID::STRING AS axiomaid,
           TRY_TO_DOUBLE(value:QUANTITY::STRING) AS quantity,
           TRY_TO_DOUBLE(value:MARKET_VALUE::STRING) AS market_value,
           TRY_TO_DOUBLE(value:WEIGHT::STRING) AS weight
    FROM TABLE(FLATTEN(input => PARSE_JSON($$[]$$)))
)
-- <<< HOLDINGS

-- Holdings to weights. The two books are P (portfolio) and B (benchmark).
-- A WEIGHT is used as it is, any other value is divided by the book's NAV.
-- Priced here so a missing price or exchange rate drops the holding and is
-- reported, rather than silently becoming zero.
--
-- Model data is read from the tables behind the EQUITY_RISK_MODELS views, as
-- the stored procedures do, because the secure views were measured several
-- times slower. A reloaded row is in the tables twice, so each read keeps
-- the latest load of each row, which is what the views show.
, holdings AS (
    SELECT 'P' AS book, axiomaid, quantity, market_value, weight
    FROM portfolio_input
    UNION ALL
    SELECT 'B', axiomaid, quantity, market_value, weight
    FROM benchmark_input
),
attr AS (
    SELECT a.axiomaid, a.price, a.currency
    FROM foremart_prod.equity_risk_models_data.security_attribute a
    WHERE a.model_name = $model_name
      AND a.business_date = TO_DATE($business_date)
      AND a.axiomaid IN (SELECT axiomaid FROM holdings)
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY a.axiomaid
        ORDER BY a.transaction_time DESC, a.load_counter DESC) = 1
),
fx AS (
    SELECT c.currency_code, c.exchange_rate
    FROM foremart_prod.equity_risk_models_data.currency c
    WHERE c.model_name = $model_name
      AND c.business_date = TO_DATE($business_date)
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY c.currency_code
        ORDER BY c.transaction_time DESC, c.load_counter DESC) = 1
),
priced AS (
    SELECT h.book, h.axiomaid, h.weight AS given_weight,
           COALESCE(h.market_value,
                    h.quantity * a.price * fx.exchange_rate)
               AS holding_value
    FROM holdings h
    LEFT JOIN attr a ON a.axiomaid = h.axiomaid
    LEFT JOIN fx ON fx.currency_code = a.currency
),
denominators AS (
    SELECT book,
           COALESCE(IFF(book = 'P', $portfolio_value, $benchmark_value),
                    SUM(IFF(given_weight IS NULL, holding_value, NULL)))
               AS denominator
    FROM priced
    GROUP BY book
),
weights_all AS (
    SELECT p.book, p.axiomaid,
           SUM(COALESCE(p.given_weight,
                        DIV0NULL(p.holding_value, d.denominator))) AS weight
    FROM priced p
    JOIN denominators d ON d.book = p.book
    GROUP BY p.book, p.axiomaid
),
weights AS (
    SELECT book, axiomaid, weight
    FROM weights_all
    WHERE weight IS NOT NULL
),

-- Model data for the holdings. Exposures and covariance are stored as one
-- row per asset or factor with every value in a VARIANT of text, which is
-- flattened here, keeping the values that are numbers as the _KV views do.
-- Only the factor covariance is read whole, as it is one square of factors.
x_rows AS (
    SELECT e.axiomaid, e.exp_data
    FROM foremart_prod.equity_risk_models_data.security_exposures e
    WHERE e.model_name = $model_name
      AND e.business_date = TO_DATE($business_date)
      AND e.axiomaid IN (SELECT axiomaid FROM weights)
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY e.axiomaid
        ORDER BY e.transaction_time DESC, e.load_counter DESC) = 1
),
x AS (
    SELECT r.axiomaid, f.key AS factor,
           TRY_TO_DOUBLE(f.value::STRING) AS exposure
    FROM x_rows r,
         LATERAL FLATTEN(input => r.exp_data) f
    WHERE TRY_TO_DOUBLE(f.value::STRING) IS NOT NULL
),
rsk AS (
    SELECT r.axiomaid, r.specific_risk
    FROM foremart_prod.equity_risk_models_data.security_risk_attribute r
    WHERE r.model_name = $model_name
      AND r.business_date = TO_DATE($business_date)
      AND r.axiomaid IN (SELECT axiomaid FROM weights)
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY r.axiomaid
        ORDER BY r.transaction_time DESC, r.load_counter DESC) = 1
),
-- the table stores the factor names in title case, the exposures' keys are
-- upper case
cov_rows AS (
    SELECT UPPER(c.factor_name) AS factor_name, c.cov_data
    FROM foremart_prod.equity_risk_models_data.factor_covariance_matrix c
    WHERE c.model_name = $model_name
      AND c.business_date = TO_DATE($business_date)
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY c.factor_name
        ORDER BY c.transaction_time DESC, c.load_counter DESC) = 1
),
cov AS (
    SELECT r.factor_name AS factor_row, f.key AS factor_col,
           TRY_TO_DOUBLE(f.value::STRING) AS covariance
    FROM cov_rows r,
         LATERAL FLATTEN(input => r.cov_data) f
    WHERE TRY_TO_DOUBLE(f.value::STRING) IS NOT NULL
),
-- Each pair is stored once, but is kept once whichever way round it comes,
-- as the library overwrites both cells of a pair rather than adding to them.
-- Issuer specific covariance, as in the stored procedures; the comparable
-- company table is left out
pair_rows AS (
    SELECT s.axiomaid1, s.axiomaid2, s.covariance
    FROM foremart_prod.equity_risk_models_data.issuer_specific_covariance s
    WHERE s.model_name = $model_name
      AND s.business_date = TO_DATE($business_date)
      AND s.axiomaid1 IN (SELECT axiomaid FROM weights)
      AND s.axiomaid2 IN (SELECT axiomaid FROM weights)
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY s.axiomaid1, s.axiomaid2
        ORDER BY s.transaction_time DESC, s.load_counter DESC) = 1
),
pairs AS (
    SELECT LEAST(axiomaid1, axiomaid2) AS id1,
           GREATEST(axiomaid1, axiomaid2) AS id2,
           MAX(covariance) AS covariance
    FROM pair_rows
    GROUP BY 1, 2
),
factor_types AS (
    SELECT attribute_name AS factor,
           MAX_BY(attribute_type, valid_from) AS factor_type
    FROM foremart_prod.equity_risk_models_data.attribute_definition
    WHERE model_name = $model_name
      AND table_name = 'SECURITY_EXPOSURES'
      AND TO_DATE($business_date) BETWEEN valid_from AND valid_to
    GROUP BY attribute_name
),
cov_factors AS (
    SELECT DISTINCT factor_row AS factor
    FROM cov
),

-- Holdings without exposures or specific risk in the model on this date are
-- dropped and not redistributed, as _restrict_to_model does
in_model AS (
    SELECT DISTINCT x.axiomaid
    FROM x
    JOIN rsk r ON r.axiomaid = x.axiomaid
),
wm AS (
    SELECT book, axiomaid, weight
    FROM weights
    WHERE axiomaid IN (SELECT axiomaid FROM in_model)
),
has_benchmark AS (
    SELECT COUNT(*) > 0 AS flag
    FROM wm
    WHERE book = 'B'
),

-- The three weight vectors, each over its own assets: abs is the portfolio,
-- bench the benchmark, act the portfolio less the benchmark over both
w AS (
    SELECT 'abs' AS section, axiomaid, weight
    FROM wm
    WHERE book = 'P'
    UNION ALL
    SELECT 'bench', axiomaid, weight
    FROM wm
    WHERE book = 'B'
    UNION ALL
    SELECT 'act', axiomaid, SUM(IFF(book = 'P', weight, -weight))
    FROM wm
    WHERE (SELECT flag FROM has_benchmark)
    GROUP BY axiomaid
),

-- f = B'w, the weights' factor exposures
f AS (
    SELECT w.section, x.factor, SUM(w.weight * x.exposure) AS exposure
    FROM w
    JOIN x ON x.axiomaid = w.axiomaid
    GROUP BY w.section, x.factor
),
-- g = (Omega)B'w
g AS (
    SELECT f.section, c.factor_row AS factor,
           SUM(c.covariance * f.exposure) AS cov_x_exposure
    FROM f
    JOIN cov c ON c.factor_col = f.factor
    GROUP BY f.section, c.factor_row
),
-- B(Omega)B'w, the factor part of V w for each asset
factor_part AS (
    SELECT w.section, w.axiomaid, SUM(x.exposure * g.cov_x_exposure)
               AS factor_cov_x_weight
    FROM w
    JOIN x ON x.axiomaid = w.axiomaid
    JOIN g ON g.section = w.section AND g.factor = x.factor
    GROUP BY w.section, w.axiomaid
),
-- (Delta)w, the specific part of V w for each asset. Specific risk is in
-- percent, so its square is percent squared, and the issuer covariance is
-- in fractions squared, hence the 10^4
specific_part AS (
    SELECT section, axiomaid, SUM(part) AS spec_cov_x_weight
    FROM (
        SELECT w.section, w.axiomaid, POWER(r.specific_risk, 2) * w.weight
                   AS part
        FROM w
        JOIN rsk r ON r.axiomaid = w.axiomaid
        UNION ALL
        SELECT w1.section, p.id1, p.covariance * 10000 * w2.weight
        FROM pairs p
        JOIN w w1 ON w1.axiomaid = p.id1
        JOIN w w2 ON w2.section = w1.section AND w2.axiomaid = p.id2
        UNION ALL
        SELECT w1.section, p.id2, p.covariance * 10000 * w1.weight
        FROM pairs p
        JOIN w w1 ON w1.axiomaid = p.id1
        JOIN w w2 ON w2.section = w1.section AND w2.axiomaid = p.id2
    )
    GROUP BY section, axiomaid
),
per_asset AS (
    SELECT w.section, w.axiomaid, w.weight,
           COALESCE(fp.factor_cov_x_weight, 0) AS factor_cov_x_weight,
           COALESCE(sp.spec_cov_x_weight, 0) AS spec_cov_x_weight
    FROM w
    LEFT JOIN factor_part fp
           ON fp.section = w.section AND fp.axiomaid = w.axiomaid
    LEFT JOIN specific_part sp
           ON sp.section = w.section AND sp.axiomaid = w.axiomaid
),
-- variances in percent squared, total_std in percent
totals AS (
    SELECT section,
           SUM(weight * factor_cov_x_weight) AS factor_var,
           SUM(weight * spec_cov_x_weight) AS spec_var,
           SUM(weight * (factor_cov_x_weight + spec_cov_x_weight))
               AS total_var,
           SQRT(GREATEST(total_var, 0)) AS total_std
    FROM per_asset
    GROUP BY section
),

-- Asset covariance (B(Omega)B' + Delta) for the portfolio's assets, in
-- percent squared. Only built when with_asset_matrices is TRUE
matrix_assets AS (
    SELECT axiomaid
    FROM w
    WHERE section = 'abs' AND $with_asset_matrices
),
x_cov AS (
    SELECT x.axiomaid, c.factor_row AS factor,
           SUM(x.exposure * c.covariance) AS value
    FROM x
    JOIN cov c ON c.factor_col = x.factor
    WHERE x.axiomaid IN (SELECT axiomaid FROM matrix_assets)
    GROUP BY x.axiomaid, c.factor_row
),
asset_factor_cov AS (
    SELECT a.axiomaid AS id_i, b.axiomaid AS id_j,
           SUM(a.value * b.exposure) AS factor_cov
    FROM x_cov a
    JOIN x b ON b.factor = a.factor
    WHERE b.axiomaid IN (SELECT axiomaid FROM matrix_assets)
    GROUP BY a.axiomaid, b.axiomaid
),
asset_cov AS (
    SELECT c.id_i, c.id_j,
           c.factor_cov
           + IFF(c.id_i = c.id_j, POWER(r.specific_risk, 2), 0)
           + COALESCE(p.covariance * 10000, 0) AS covariance
    FROM asset_factor_cov c
    LEFT JOIN rsk r ON r.axiomaid = c.id_i
    LEFT JOIN pairs p
           ON p.id1 = LEAST(c.id_i, c.id_j)
          AND p.id2 = GREATEST(c.id_i, c.id_j)
),
asset_std AS (
    SELECT id_i AS axiomaid, SQRT(GREATEST(covariance, 0)) AS std
    FROM asset_cov
    WHERE id_i = id_j
)

SELECT section, metric, name, name2, value
FROM (
    -- weight_sum is the net weight of an abs or act book, the gross is
    -- not reported
    SELECT 'meta' AS section, 'weight_sum' AS metric, w.section AS name,
           NULL::STRING AS name2, SUM(w.weight)::FLOAT AS value
    FROM w
    GROUP BY w.section
    UNION ALL
    SELECT 'meta', 'assets', w.section, NULL, COUNT(*)::FLOAT
    FROM w
    GROUP BY w.section
    UNION ALL
    SELECT 'check', 'no_model_data', $model_name, $business_date, NULL
    WHERE NOT EXISTS (SELECT 1 FROM cov)
    UNION ALL
    SELECT 'check', 'not_in_model', w.axiomaid, w.book, w.weight
    FROM weights w
    WHERE w.axiomaid NOT IN (SELECT axiomaid FROM in_model)
    UNION ALL
    SELECT 'check', 'unpriced', p.axiomaid, p.book, NULL
    FROM (SELECT DISTINCT book, axiomaid FROM priced) p
    LEFT JOIN weights w ON w.book = p.book AND w.axiomaid = p.axiomaid
    WHERE w.axiomaid IS NULL

    -- get_risk_decomposition, in /100 %'s
    UNION ALL
    SELECT section, 'risk_decomposition', 'risk', NULL, total_std / 100
    FROM totals
    UNION ALL
    SELECT section, 'risk_decomposition', 'factor_risk', NULL,
           SQRT(GREATEST(factor_var, 0)) / 100
    FROM totals
    UNION ALL
    SELECT section, 'risk_decomposition', 'specific_risk', NULL,
           SQRT(GREATEST(spec_var, 0)) / 100
    FROM totals

    -- get_predicted_beta: the benchmark's covariance with the portfolio is
    -- (V_portfolio + V_benchmark - V_active) / 2
    UNION ALL
    SELECT 'beta', 'predicted_beta', NULL, NULL,
           DIV0NULL(0.5 * (p.total_var + b.total_var - a.total_var),
                    b.total_var)
    FROM totals p
    JOIN totals b ON b.section = 'bench'
    JOIN totals a ON a.section = 'act'
    WHERE p.section = 'abs'

    -- get_portfolio_factor_exposure, unitless
    UNION ALL
    SELECT t.section, 'factor_exposure', cf.factor, NULL,
           COALESCE(f.exposure, 0)
    FROM totals t
    CROSS JOIN cov_factors cf
    LEFT JOIN f ON f.section = t.section AND f.factor = cf.factor
    WHERE t.section <> 'bench'

    -- get_marginal_contribution_to_risk, in /100 %'s per unit of weight
    UNION ALL
    SELECT a.section, 'mcr_factor', a.axiomaid, NULL,
           DIV0NULL(a.factor_cov_x_weight, t.total_std) / 100
    FROM per_asset a
    JOIN totals t ON t.section = a.section
    WHERE a.section <> 'bench'
    UNION ALL
    SELECT a.section, 'mcr_specific', a.axiomaid, NULL,
           DIV0NULL(a.spec_cov_x_weight, t.total_std) / 100
    FROM per_asset a
    JOIN totals t ON t.section = a.section
    WHERE a.section <> 'bench'
    UNION ALL
    SELECT a.section, 'mcr_total', a.axiomaid, NULL,
           DIV0NULL(a.factor_cov_x_weight + a.spec_cov_x_weight,
                    t.total_std) / 100
    FROM per_asset a
    JOIN totals t ON t.section = a.section
    WHERE a.section <> 'bench'

    -- get_factor_risk_attribution: attributed risk in /100 %'s, which sums
    -- to factor_var / total_std, and the share of total risk
    UNION ALL
    SELECT t.section, 'factor_attributed_risk', cf.factor, NULL,
           DIV0NULL(COALESCE(f.exposure * g.cov_x_exposure, 0),
                    t.total_std) / 100
    FROM totals t
    CROSS JOIN cov_factors cf
    LEFT JOIN f ON f.section = t.section AND f.factor = cf.factor
    LEFT JOIN g ON g.section = t.section AND g.factor = cf.factor
    WHERE t.section <> 'bench'
    UNION ALL
    SELECT t.section, 'factor_pct_of_risk', cf.factor, NULL,
           DIV0NULL(COALESCE(f.exposure * g.cov_x_exposure, 0), t.total_var)
    FROM totals t
    CROSS JOIN cov_factors cf
    LEFT JOIN f ON f.section = t.section AND f.factor = cf.factor
    LEFT JOIN g ON g.section = t.section AND g.factor = cf.factor
    WHERE t.section <> 'bench'

    -- get_risk_attribution_by_factor_type, the sums of the two above
    UNION ALL
    SELECT t.section, 'factor_type_attributed_risk',
           COALESCE(ft.factor_type, 'UNKNOWN'), NULL,
           DIV0NULL(SUM(COALESCE(f.exposure * g.cov_x_exposure, 0)),
                    t.total_std) / 100
    FROM totals t
    CROSS JOIN cov_factors cf
    LEFT JOIN factor_types ft ON ft.factor = cf.factor
    LEFT JOIN f ON f.section = t.section AND f.factor = cf.factor
    LEFT JOIN g ON g.section = t.section AND g.factor = cf.factor
    WHERE t.section <> 'bench'
    GROUP BY t.section, ft.factor_type, t.total_std
    UNION ALL
    SELECT t.section, 'factor_type_pct_of_risk',
           COALESCE(ft.factor_type, 'UNKNOWN'), NULL,
           DIV0NULL(SUM(COALESCE(f.exposure * g.cov_x_exposure, 0)),
                    t.total_var)
    FROM totals t
    CROSS JOIN cov_factors cf
    LEFT JOIN factor_types ft ON ft.factor = cf.factor
    LEFT JOIN f ON f.section = t.section AND f.factor = cf.factor
    LEFT JOIN g ON g.section = t.section AND g.factor = cf.factor
    WHERE t.section <> 'bench'
    GROUP BY t.section, ft.factor_type, t.total_var

    -- get_asset_risk_attribution: weight times marginal contribution, in
    -- /100 %'s; the total sums to the portfolio's risk
    UNION ALL
    SELECT a.section, 'asset_factor_attributed_risk', a.axiomaid, NULL,
           DIV0NULL(a.weight * a.factor_cov_x_weight, t.total_std) / 100
    FROM per_asset a
    JOIN totals t ON t.section = a.section
    WHERE a.section <> 'bench'
    UNION ALL
    SELECT a.section, 'asset_specific_attributed_risk', a.axiomaid, NULL,
           DIV0NULL(a.weight * a.spec_cov_x_weight, t.total_std) / 100
    FROM per_asset a
    JOIN totals t ON t.section = a.section
    WHERE a.section <> 'bench'
    UNION ALL
    SELECT a.section, 'asset_total_attributed_risk', a.axiomaid, NULL,
           DIV0NULL(a.weight * (a.factor_cov_x_weight
                                + a.spec_cov_x_weight), t.total_std) / 100
    FROM per_asset a
    JOIN totals t ON t.section = a.section
    WHERE a.section <> 'bench'
    UNION ALL
    SELECT a.section, 'asset_factor_share', a.axiomaid, NULL,
           DIV0NULL(a.factor_cov_x_weight,
                    a.factor_cov_x_weight + a.spec_cov_x_weight)
    FROM per_asset a
    WHERE a.section <> 'bench'

    -- get_asset_factor_risk_attribution, in /100 %'s. Only the asset and
    -- factor pairs with an exposure, the rest are zero
    UNION ALL
    SELECT w.section, 'asset_factor_attributed_risk_by_factor', w.axiomaid,
           x.factor,
           DIV0NULL(w.weight * x.exposure * g.cov_x_exposure, t.total_std)
               / 100
    FROM w
    JOIN x ON x.axiomaid = w.axiomaid
    JOIN g ON g.section = w.section AND g.factor = x.factor
    JOIN totals t ON t.section = w.section
    WHERE w.section <> 'bench'

    -- get_asset_covariance_matrix in percent squared,
    -- get_asset_correlation_matrix and the assets' predicted risk in percent
    UNION ALL
    SELECT 'abs', 'asset_covariance', id_i, id_j, covariance
    FROM asset_cov
    UNION ALL
    SELECT 'abs', 'asset_correlation', c.id_i, c.id_j,
           DIV0NULL(c.covariance, si.std * sj.std)
    FROM asset_cov c
    JOIN asset_std si ON si.axiomaid = c.id_i
    JOIN asset_std sj ON sj.axiomaid = c.id_j
    UNION ALL
    SELECT 'abs', 'asset_risk', axiomaid, NULL, std
    FROM asset_std
)
ORDER BY section, metric, name, name2;
