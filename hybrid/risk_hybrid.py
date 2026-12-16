"""
Portfolio risk analytics from Axioma equity risk model data, computed by the
axsf_analytics library on data fetched with a few small SQL queries.

SQL only does what it is best at, reading the model tables filtered to the
holdings, and numpy does the matrix algebra. Against the all SQL version in
sql/ this took about 5 s instead of 18 s for a 2,978 asset benchmark. The
results have the same long form and metric names, see sql/README.md and
hybrid/README.md. Like the SQL version it needs no objects in Snowflake, only
SELECT on FOREMART_PROD.EQUITY_RISK_MODELS_DATA.

    python hybrid/risk_hybrid.py --portfolio p.csv \
        --benchmark b.csv --model AXUS51-MH --date 2025-10-15
"""

import argparse
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import numpy as np
import pandas as pd

sys.dont_write_bytecode = True

WORKSPACE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# the library of Jordan Francis' project, imported read only
sys.path[:0] = [path for path in (
    os.path.join(WORKSPACE, 'ax_risk_analytics-main', 'src'),
    os.path.join(WORKSPACE, 'sql'))
    if path not in sys.path]

import run_sql  # noqa: E402  holdings files, connection and summary
from axsf_analytics import axsf_analytics as axsf  # noqa: E402

# The tables behind the EQUITY_RISK_MODELS secure views, which measured
#     several times slower. A reloaded row is in them twice, so every read
#     keeps the latest load of each row, as the views do
MODEL_DATA = 'foremart_prod.equity_risk_models_data.'

_NAME = re.compile(r'^[A-Za-z0-9_-]+$')
_ID = re.compile(r'^[A-Za-z0-9_]+$')
_FLOAT_COLUMNS = ('VALUE', 'SPECIFIC_RISK', 'COVARIANCE', 'PRICE',
                  'EXCHANGE_RATE')

COLUMNS = ['section', 'metric', 'name', 'name2', 'value']


def _latest(keys):
    """Returns a QUALIFY clause keeping the latest load of each keys row"""

    return ('QUALIFY ROW_NUMBER() OVER (PARTITION BY ' + keys
            + ' ORDER BY transaction_time DESC, load_counter DESC) = 1')


def _queries(model, business_date, ids):
    """
    Returns dict of the SQL text of every query, keyed by what it fetches.
        Asset level queries are filtered to ids, sent as one JSON literal so
        the size of the universe does not change the SQL

    :param model: Snowflake model name, already validated
    :param business_date: ISO date string
    :param ids: sorted list of Axioma IDs, already validated
    """

    ids_cte = ("WITH ids AS (SELECT value::STRING AS axiomaid "
               "FROM TABLE(FLATTEN(input => PARSE_JSON('%s'))))"
               % json.dumps(ids))
    where = "WHERE model_name = '%s' AND business_date = '%s'" % (
        model, business_date)
    in_ids = 'AND axiomaid IN (SELECT axiomaid FROM ids)'

    # exposures and covariance hold one row per asset or factor, with every
    #     value as text in a VARIANT. Only the values that are numbers are
    #     kept, as the _KV views do, and the table stores the factor names
    #     of the covariance in title case where the exposure keys are upper
    return {
        'exp': ids_cte + """, r AS (
            SELECT axiomaid, exp_data FROM %(d)ssecurity_exposures
            %(w)s %(i)s %(l)s)
            SELECT r.axiomaid AS axiomaid, f.key AS key,
                   TRY_TO_DOUBLE(f.value::STRING) AS value
            FROM r, LATERAL FLATTEN(input => r.exp_data) f
            WHERE TRY_TO_DOUBLE(f.value::STRING) IS NOT NULL
            """ % {'d': MODEL_DATA, 'w': where, 'i': in_ids,
                   'l': _latest('axiomaid')},

        'cov': """WITH r AS (
            SELECT UPPER(factor_name) AS factor_name, cov_data
            FROM %(d)sfactor_covariance_matrix %(w)s %(l)s)
            SELECT r.factor_name AS factor_name, f.key AS key,
                   TRY_TO_DOUBLE(f.value::STRING) AS value
            FROM r, LATERAL FLATTEN(input => r.cov_data) f
            WHERE TRY_TO_DOUBLE(f.value::STRING) IS NOT NULL
            """ % {'d': MODEL_DATA, 'w': where,
                   'l': _latest('factor_name')},

        'rsk': ids_cte + """
            SELECT axiomaid, specific_risk
            FROM %(d)ssecurity_risk_attribute %(w)s %(i)s %(l)s
            """ % {'d': MODEL_DATA, 'w': where, 'i': in_ids,
                   'l': _latest('axiomaid')},

        # issuer specific covariance, as in the stored procedures. The
        #     comparable company table, which only AXWW51-MH has, is left
        #     out
        'off_diag': ids_cte + """
            SELECT axiomaid1, axiomaid2, covariance::FLOAT AS covariance
            FROM %(d)sissuer_specific_covariance %(w)s
              AND axiomaid1 IN (SELECT axiomaid FROM ids)
              AND axiomaid2 IN (SELECT axiomaid FROM ids)
            %(l)s""" % {'d': MODEL_DATA, 'w': where,
                        'l': _latest('axiomaid1, axiomaid2')},

        'factor_types': """
            SELECT attribute_name, MAX_BY(attribute_type, valid_from)
                       AS attribute_type
            FROM %(d)sattribute_definition
            WHERE model_name = '%(m)s'
              AND table_name = 'SECURITY_EXPOSURES'
              AND DATE '%(b)s' BETWEEN valid_from AND valid_to
            GROUP BY attribute_name""" % {'d': MODEL_DATA, 'm': model,
                                          'b': business_date},

        # price and exchange rate, to turn a quantity into a value
        'prices': ids_cte + """,
            a AS (SELECT axiomaid, price, currency
                  FROM %(d)ssecurity_attribute %(w)s %(i)s %(la)s),
            fx AS (SELECT currency_code, exchange_rate
                   FROM %(d)scurrency %(w)s %(lc)s)
            SELECT a.axiomaid AS axiomaid, a.price AS price,
                   fx.exchange_rate AS exchange_rate
            FROM a LEFT JOIN fx ON fx.currency_code = a.currency
            """ % {'d': MODEL_DATA, 'w': where, 'i': in_ids,
                   'la': _latest('axiomaid'),
                   'lc': _latest('currency_code')}}


def _fetch(connection, sql):
    """
    Returns DataFrame of a query's rows with upper case column names, run
        on a cursor of its own so queries can run side by side

    :param connection: open snowflake.connector connection
    :param sql: query text
    """

    cursor = connection.cursor()
    try:
        cursor.execute(sql)
        frame = pd.DataFrame(cursor.fetchall(),
                             columns=[c[0].upper()
                                      for c in cursor.description])
    finally:
        cursor.close()

    for column in _FLOAT_COLUMNS:
        if column in frame:
            frame[column] = frame[column].astype(float)

    return frame


def _divide(value, denominator):
    """
    Returns value over denominator as Snowflake's DIV0NULL does: missing for
        a missing denominator and zero for a zero one

    :param value: Series of values
    :param denominator: NAV, a number or None
    """

    if denominator is None or pd.isna(denominator):
        return value * np.nan
    if denominator == 0:
        return value * 0
    return value / denominator


def _weights(portfolio, benchmark, prices, portfolio_value,
             benchmark_value):
    """
    Returns (weights, unpriced). weights is a DataFrame of book ('P' or 'B'),
        AXIOMAID and weight, a holding's own WEIGHT or else its value over
        the book's NAV, with repeated IDs added up. unpriced lists the
        (book, AXIOMAID) of holdings that got no weight, e.g. a quantity
        without a price

    :param portfolio: list of holdings from run_sql.read_holdings
    :param benchmark: list of holdings from run_sql.read_holdings
    :param prices: DataFrame of AXIOMAID, PRICE and EXCHANGE_RATE
    :param portfolio_value: NAV override of the portfolio, or None for the
                    sum of its values
    :param benchmark_value: the same for the benchmark
    """

    rows = [dict(book=book, AXIOMAID=h['AXIOMAID'],
                 QUANTITY=h.get('QUANTITY'),
                 MARKET_VALUE=h.get('MARKET_VALUE'), WEIGHT=h.get('WEIGHT'))
            for book, holdings in (('P', portfolio), ('B', benchmark))
            for h in holdings]
    frame = pd.DataFrame(rows, columns=['book', 'AXIOMAID', 'QUANTITY',
                                        'MARKET_VALUE', 'WEIGHT'])
    for column in ('QUANTITY', 'MARKET_VALUE', 'WEIGHT'):
        frame[column] = frame[column].astype(float)

    frame = frame.merge(prices, on='AXIOMAID', how='left')
    frame['value'] = frame['MARKET_VALUE'].fillna(
        frame['QUANTITY'] * frame['PRICE'] * frame['EXCHANGE_RATE'])

    frame['weight'] = np.nan
    for book, override in (('P', portfolio_value), ('B', benchmark_value)):
        part = frame['book'] == book
        denominator = override
        if denominator is None:
            denominator = frame.loc[part & frame['WEIGHT'].isna(),
                                    'value'].sum(min_count=1)
        frame.loc[part, 'weight'] = frame.loc[part, 'WEIGHT'].fillna(
            _divide(frame.loc[part, 'value'], denominator))

    unpriced = frame.loc[frame['weight'].isna(), ['book', 'AXIOMAID']]
    weights = (frame.dropna(subset=['weight'])
               .groupby(['book', 'AXIOMAID'], as_index=False)['weight']
               .sum())

    return weights, list(unpriced.itertuples(index=False, name=None))


def _add(rows, section, metric, values, name2=None):
    """
    Adds a Series of values to rows, named by its index

    :param rows: list the result rows are collected in
    :param section: section column value
    :param metric: metric column value
    :param values: Series indexed by name
    :param name2: name2 column value
    """

    rows.extend((section, metric, str(name), name2, float(value))
                for name, value in values.items())


def _add_pairs(rows, section, metric, frame, drop_zeros=False):
    """
    Adds the values of a DataFrame to rows, named by its row and column

    :param rows: list the result rows are collected in
    :param section: section column value
    :param metric: metric column value
    :param frame: DataFrame indexed by name, columns by name2
    :param drop_zeros: leave out zero values, e.g. for assets without an
                    exposure to a factor
    """

    stacked = frame.stack()
    if drop_zeros:
        stacked = stacked[stacked != 0]

    rows.extend((section, metric, str(i), str(j), float(value))
                for (i, j), value in stacked.items())


def _analytics(rows, section, weights, args, factor_types):
    """
    Adds the library's results for one set of weights to rows

    :param rows: list the result rows are collected in
    :param section: 'abs', 'act' or 'bench'
    :param weights: Series of weights indexed by Axioma ID
    :param args: tuple of the model frames the library takes, in the order
                    exp, cov, rsk, off_diag_spec_cov
    :param factor_types: DataFrame of ATTRIBUTE_NAME and ATTRIBUTE_TYPE
    """

    portfolio = weights.to_frame('Weight')
    univ = list(weights.index)
    exp, cov = args[:2]

    decomposition = axsf.get_risk_decomposition(portfolio, *args, univ)
    _add(rows, section, 'risk_decomposition', pd.Series(decomposition))

    if section == 'bench':
        return

    _add(rows, section, 'factor_exposure',
         axsf.get_portfolio_factor_exposure(portfolio, exp, cov, univ))

    mcr = axsf.get_marginal_contribution_to_risk(portfolio, *args, univ)
    for column in mcr:
        _add(rows, section, 'mcr_' + column.split('_')[0], mcr[column])

    factor = axsf.get_factor_risk_attribution(portfolio, *args, univ)
    _add(rows, section, 'factor_attributed_risk', factor['attributed_risk'])
    _add(rows, section, 'factor_pct_of_risk', factor['pct_of_risk'])

    by_type = axsf.get_risk_attribution_by_factor_type(factor, factor_types)
    _add(rows, section, 'factor_type_attributed_risk',
         by_type['attributed_risk'])
    _add(rows, section, 'factor_type_pct_of_risk', by_type['pct_of_risk'])

    assets = axsf.get_asset_risk_attribution(portfolio, *args, univ)
    for column in ('total', 'factor', 'specific'):
        _add(rows, section, 'asset_%s_attributed_risk' % column,
             assets[column + '_attributed_risk'])
    _add(rows, section, 'asset_factor_share', assets['factor_share'])

    # only the asset and factor pairs with an exposure, the rest are zero
    _add_pairs(rows, section, 'asset_factor_attributed_risk_by_factor',
               axsf.get_asset_factor_risk_attribution(portfolio, *args,
                                                      univ),
               drop_zeros=True)


def run(cursor, model, business_date, portfolio, benchmark=(),
        portfolio_value=None, benchmark_value=None, asset_matrices=False,
        timings=None):
    """
    Returns DataFrame of the results, columns section, metric, name, name2
        and value, the same as run_sql.run gives

    :param cursor: open snowflake.connector cursor, see run_sql.connect.
                    Its connection runs the queries side by side
    :param model: Snowflake model name, e.g. AXUS51-MH
    :param business_date: date of the model data
    :param portfolio: list of holdings from run_sql.read_holdings
    :param benchmark: list of holdings from run_sql.read_holdings, empty
                    for none, which leaves out active risk and beta
    :param portfolio_value: NAV the portfolio's values are divided by,
                    default their sum
    :param benchmark_value: the same for the benchmark
    :param asset_matrices: also return the asset covariance and
                    correlation matrices of the portfolio's assets
    :param timings: optional dict, filled with the seconds the fetch and
                    the calculation took
    """

    if not _NAME.match(model):
        raise ValueError('bad model name %r' % model)
    business_date = date.fromisoformat(str(business_date)).isoformat()

    ids = sorted({h['AXIOMAID'] for h in list(portfolio) + list(benchmark)})
    if not ids:
        raise ValueError('no holdings')
    bad = [i for i in ids if not _ID.match(i)]
    if bad:
        raise ValueError('bad AXIOMAID %r' % bad[0])

    started = time.time()
    queries = _queries(model, business_date, ids)
    connection = cursor.connection
    with ThreadPoolExecutor(len(queries)) as pool:
        frames = dict(zip(queries, pool.map(
            lambda sql: _fetch(connection, sql), queries.values())))
    fetched = time.time()

    rows = []
    weights, unpriced = _weights(portfolio, benchmark, frames['prices'],
                                 portfolio_value, benchmark_value)
    rows.extend(('check', 'unpriced', i, book, None)
                for book, i in unpriced)

    exp, cov, rsk = frames['exp'], frames['cov'], frames['rsk']
    if cov.empty or exp.empty:
        rows.append(('check', 'no_model_data', model, business_date, None))
        return pd.DataFrame(rows, columns=COLUMNS)

    # holdings without exposures or specific risk in the model on this date
    #     are dropped and not redistributed, as the stored procedures do.
    #     The library cannot take a cash holding
    in_model = set(exp['AXIOMAID']) & set(rsk['AXIOMAID'])
    is_cash = weights['AXIOMAID'].str.startswith('CSH_')
    keep = weights['AXIOMAID'].isin(in_model) & ~is_cash
    for _, held in weights[~keep].iterrows():
        metric = ('cash_not_supported' if held['AXIOMAID'].startswith('CSH_')
                  else 'not_in_model')
        rows.append(('check', metric, held['AXIOMAID'], held['book'],
                     float(held['weight'])))
    weights = weights[keep]

    held_ids = set(weights['AXIOMAID'])
    args = (exp[exp['AXIOMAID'].isin(held_ids)], cov,
            rsk[rsk['AXIOMAID'].isin(held_ids)], frames['off_diag'])
    factor_types = frames['factor_types']

    books = {book: part.set_index('AXIOMAID')['weight']
             for book, part in weights.groupby('book')}
    sets = {'abs': books.get('P', pd.Series(dtype=float)),
            'bench': books.get('B', pd.Series(dtype=float))}
    if not sets['bench'].empty and not sets['abs'].empty:
        union = sets['abs'].index.union(sets['bench'].index)
        sets['act'] = (sets['abs'].reindex(union).fillna(0)
                       - sets['bench'].reindex(union).fillna(0))

    for section, values in sets.items():
        if values.empty:
            continue
        rows.append(('meta', 'weight_sum', section, None,
                     float(values.sum())))
        rows.append(('meta', 'assets', section, None, float(len(values))))
        _analytics(rows, section, values, args, factor_types)

    if 'act' in sets:
        both = pd.DataFrame({'Weight': sets['abs'].reindex(union).fillna(0),
                             'Bench': sets['bench'].reindex(union)
                             .fillna(0)})
        rows.append(('beta', 'predicted_beta', None, None,
                     float(axsf.get_predicted_beta(both, *args))))

    if asset_matrices and not sets['abs'].empty:
        ids_abs = list(sets['abs'].index)
        covariance = axsf.get_asset_covariance_matrix(*args, ids_abs)
        correlation, std = axsf.get_asset_correlation_matrix(*args, ids_abs)
        _add_pairs(rows, 'abs', 'asset_covariance',
                   covariance.loc[ids_abs, ids_abs])
        _add_pairs(rows, 'abs', 'asset_correlation',
                   correlation.loc[ids_abs, ids_abs])
        _add(rows, 'abs', 'asset_risk', std)

    if timings is not None:
        timings.update(fetch=fetched - started,
                       calculate=time.time() - fetched)

    results = pd.DataFrame(rows, columns=COLUMNS)

    return results.sort_values(['section', 'metric', 'name'],
                               kind='stable', ignore_index=True)


def main(argv=None):
    """
    Runs the analytics for the files and options given on the command line

    :param argv: arguments to parse, sys.argv[1:] when None
    """

    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--portfolio', required=True,
                        help='CSV of the portfolio holdings')
    parser.add_argument('--benchmark',
                        help='CSV of the benchmark holdings; without one '
                             'there is no active risk or beta')
    parser.add_argument('--model', default='AXUS51-MH',
                        help='Snowflake model name')
    parser.add_argument('--date', required=True, help='YYYY-MM-DD')
    parser.add_argument('--portfolio-value', type=float,
                        help='NAV to divide the portfolio values by, '
                             'default their sum')
    parser.add_argument('--benchmark-value', type=float,
                        help='the same for the benchmark')
    parser.add_argument('--asset-matrices', action='store_true',
                        help='add the asset covariance and correlation')
    parser.add_argument('--out', default='risk_results.csv',
                        help='CSV the results are written to')
    args = parser.parse_args(argv)

    portfolio = run_sql.read_holdings(args.portfolio)
    benchmark = (run_sql.read_holdings(args.benchmark)
                 if args.benchmark else [])

    timings = {}
    con = run_sql.connect()
    try:
        results = run(con.cursor(), args.model, args.date, portfolio,
                      benchmark, args.portfolio_value, args.benchmark_value,
                      args.asset_matrices, timings)
    finally:
        con.close()

    results.to_csv(args.out, index=False)
    print(run_sql._summary(results))
    print('\n%d rows written to %s (fetch %.1fs, calculation %.1fs)'
          % (len(results), args.out, timings.get('fetch', 0),
             timings.get('calculate', 0)))

    return 0


if __name__ == '__main__':
    sys.exit(main())
