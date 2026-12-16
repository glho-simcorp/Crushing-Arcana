"""
Runs sql/risk_analytics.sql on Snowflake for a portfolio and benchmark file.

The query needs no objects in Snowflake, only read access to the risk model
views. This script reads the holdings from CSV files, fills them into the
query and writes the long form results (section, metric, name, name2, value)
to a CSV. See sql/README.md for the file format and every metric.

    python sql/run_sql.py --portfolio portfolio.csv \
        --benchmark benchmark.csv --model AXUS51-MH --date 2025-10-15

--print-sql prints the SET statements and the query with the holdings filled
in, to paste into a Snowsight worksheet, without connecting.
"""

import argparse
import getpass
import json
import os
import re
import sys
from datetime import date

import pandas as pd
import snowflake.connector

SQL_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        'risk_analytics.sql')

# the Windows login at SimCorp, override with SNOWFLAKE_USER. The account,
#     role and warehouse can be overridden the same way, the role only
#     needs SELECT on FOREMART_PROD.EQUITY_RISK_MODELS
SNOWFLAKE_USER = os.environ.get('SNOWFLAKE_USER',
                                getpass.getuser().upper() + '@SIMCORP.COM')

CONNECTION_PARAMETERS = {
    'account': os.environ.get('SNOWFLAKE_ACCOUNT',
                              'SIMCORP-US5_QONTIGO_RESEARCH'),
    'user': SNOWFLAKE_USER,
    'authenticator': 'externalbrowser',
    'role': os.environ.get('SNOWFLAKE_ROLE', 'ORG_PRODUCT'),
    'warehouse': os.environ.get('SNOWFLAKE_WAREHOUSE', 'US5_QTOPRD_D_WH1'),
    # fails fast instead of hanging if the browser redirect never lands
    'login_timeout': 60,
}

VALUE_COLUMNS = ('QUANTITY', 'MARKET_VALUE', 'WEIGHT')

# other names for the columns, upper cased, e.g. the test fixtures' ids and
#     Weight
ALIASES = {'IDS': 'AXIOMAID', 'ID': 'AXIOMAID', 'AXIOMA_ID': 'AXIOMAID',
           'NOMINAL': 'QUANTITY', 'SHARES': 'QUANTITY',
           'MARKETVALUE': 'MARKET_VALUE', 'MV': 'MARKET_VALUE'}

_NAME = re.compile(r'^[A-Za-z0-9_-]+$')
_ID = re.compile(r'^[A-Za-z0-9_]+$')
_PARAMETERS = re.compile(r'-- >>> PARAMETERS\n.*?-- <<< PARAMETERS\n', re.S)
_HOLDINGS = re.compile(r'-- >>> HOLDINGS\n.*?-- <<< HOLDINGS\n', re.S)
_JSON_LITERAL = re.compile(r'\$\$.*?\$\$', re.S)


def read_holdings(path):
    """
    Returns list of dicts, one per row of a holdings CSV, with an AXIOMAID
        and the QUANTITY, MARKET_VALUE and WEIGHT given for it

    :param path: CSV with an AXIOMAID column and at least one of QUANTITY,
                    MARKET_VALUE and WEIGHT. Column names are not case
                    sensitive. A WEIGHT is used as it is, a MARKET_VALUE or
                    QUANTITY is turned into a weight by the query
    """

    frame = pd.read_csv(path, dtype=str, keep_default_na=False)
    frame.columns = [ALIASES.get(c.strip().upper(), c.strip().upper())
                     for c in frame.columns]

    if 'AXIOMAID' not in frame:
        raise ValueError('%s needs an AXIOMAID column' % path)
    columns = [c for c in VALUE_COLUMNS if c in frame]
    if not columns:
        raise ValueError('%s needs one of %s' % (path, ', '.join(
            VALUE_COLUMNS)))

    holdings = []
    for line, row in enumerate(frame.to_dict('records'), start=2):
        axiomaid = row['AXIOMAID'].strip()
        if not _ID.match(axiomaid):
            raise ValueError('%s line %d: bad AXIOMAID %r'
                             % (path, line, axiomaid))

        holding = {'AXIOMAID': axiomaid}
        for column in columns:
            text = row[column].strip()
            try:
                holding[column] = float(text) if text else None
            except ValueError:
                raise ValueError('%s line %d: %s %r is not a number'
                                 % (path, line, column, text)) from None
        if all(holding.get(c) is None for c in columns):
            raise ValueError('%s line %d: no %s for %s'
                             % (path, line, ' or '.join(columns), axiomaid))

        holdings.append(holding)

    return holdings


def _literal(value):
    """Returns a SQL literal for a number, or NULL"""
    return 'NULL' if value is None else repr(float(value))


def set_statements(model, business_date, portfolio_value=None,
                   benchmark_value=None, asset_matrices=False):
    """
    Returns list of the SET statements the query reads its settings from

    :param model: Snowflake model name, e.g. AXUS51-MH
    :param business_date: date of the model data, a date or ISO string
    :param portfolio_value: NAV the portfolio's values are divided by, or
                    None for the sum of its values
    :param benchmark_value: the same for the benchmark
    :param asset_matrices: also return the asset covariance and
                    correlation matrices of the portfolio's assets
    """

    if not _NAME.match(model):
        raise ValueError('bad model name %r' % model)
    business_date = date.fromisoformat(str(business_date))

    return ["SET model_name = '%s'" % model,
            "SET business_date = '%s'" % business_date.isoformat(),
            'SET portfolio_value = %s' % _literal(portfolio_value),
            'SET benchmark_value = %s' % _literal(benchmark_value),
            'SET with_asset_matrices = %s' % str(bool(asset_matrices)).upper()]


def build_query(portfolio, benchmark=()):
    """
    Returns the query of SQL_FILE with the holdings filled in, without its
        PARAMETERS region

    :param portfolio: list of holdings from read_holdings
    :param benchmark: list of holdings from read_holdings, empty for no
                    benchmark, which leaves out active risk and beta
    """

    with open(SQL_FILE, encoding='utf-8') as sql_file:
        template = sql_file.read()

    texts = iter([json.dumps(list(portfolio)), json.dumps(list(benchmark))])

    def fill(match):
        return _JSON_LITERAL.sub(lambda _: '$$' + next(texts) + '$$',
                                 match.group(0))

    return _HOLDINGS.sub(fill, _PARAMETERS.sub('', template))


def connect():
    """Returns a Snowflake connection, signing in through the browser"""
    return snowflake.connector.connect(**CONNECTION_PARAMETERS)


def run(cursor, model, business_date, portfolio, benchmark=(),
        portfolio_value=None, benchmark_value=None, asset_matrices=False):
    """
    Returns DataFrame of the query's results, columns section, metric, name,
        name2 and value

    :param cursor: open snowflake.connector cursor, see connect
    :param model: Snowflake model name, e.g. AXUS51-MH
    :param business_date: date of the model data
    :param portfolio: list of holdings from read_holdings
    :param benchmark: list of holdings from read_holdings
    :param portfolio_value: NAV the portfolio's values are divided by
    :param benchmark_value: the same for the benchmark
    :param asset_matrices: also return the asset covariance and
                    correlation matrices
    """

    for statement in set_statements(model, business_date, portfolio_value,
                                    benchmark_value, asset_matrices):
        cursor.execute(statement)

    cursor.execute(build_query(portfolio, benchmark))

    results = pd.DataFrame(cursor.fetchall(),
                           columns=[c[0].lower() for c in cursor.description])
    results['value'] = results['value'].astype(float)

    return results


def _summary(results):
    """Returns the results worth reading on screen as text"""

    keep = results['metric'].isin(['risk_decomposition', 'predicted_beta',
                                   'weight_sum', 'assets'])
    keep |= results['section'] == 'check'
    shown = results[keep].fillna('').drop(columns=['name2'])

    return shown.to_string(index=False)


def main(argv=None):
    """
    Runs the query for the files and options given on the command line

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
    parser.add_argument('--print-sql', action='store_true',
                        help='print the SQL instead of running it')
    args = parser.parse_args(argv)

    portfolio = read_holdings(args.portfolio)
    benchmark = read_holdings(args.benchmark) if args.benchmark else []

    if args.print_sql:
        print(';\n'.join(set_statements(
            args.model, args.date, args.portfolio_value,
            args.benchmark_value, args.asset_matrices)) + ';\n')
        print(build_query(portfolio, benchmark))
        return 0

    con = connect()
    try:
        results = run(con.cursor(), args.model, args.date, portfolio,
                      benchmark, args.portfolio_value, args.benchmark_value,
                      args.asset_matrices)
    finally:
        con.close()

    results.to_csv(args.out, index=False)
    print(_summary(results))
    print('\n%d rows written to %s' % (len(results), args.out))

    return 0


if __name__ == '__main__':
    sys.exit(main())
