"""
Reads Axioma equity risk model data from Snowflake for the terminal.

Every query reads the tables behind the EQUITY_RISK_MODELS views, keeping the
latest load of each row, as the stored procedures and hybrid/ do. Queries are
filtered to a model and date (or a range of dates) and, for asset level data,
to a list of Axioma IDs. A source returns DataFrames with upper case column
names, and holds one Snowflake connection that it shares between threads.
"""

import json
import os
import re
import sys
import threading

import pandas as pd

sys.dont_write_bytecode = True

WORKSPACE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [path for path in (os.path.join(WORKSPACE, 'sql'),)
                if path not in sys.path]

import run_sql  # noqa: E402  connection settings

D = 'foremart_prod.equity_risk_models_data.'

_NAME = re.compile(r'^[A-Za-z0-9_-]+$')
_ID = re.compile(r'^[A-Za-z0-9_]+$')

_FLOAT_COLUMNS = ('VALUE', 'SPECIFIC_RISK', 'TOTAL_RISK', 'COVARIANCE',
                  'PRICE', 'EXCHANGE_RATE', 'MARKET_CAP', 'V1_DAY_RETURN',
                  'HISTORICAL_BETA', 'BETA', 'EU_WEIGHT', 'RETURN',
                  'SPECIFIC_RETURN', 'V20_DAY_ADV')

# Snowflake error numbers for a login that has expired
_EXPIRED = (390114, 390111, 390112, 250001)


def _latest(keys):
    """Returns a QUALIFY clause keeping the latest load of each keys row"""

    return ('QUALIFY ROW_NUMBER() OVER (PARTITION BY ' + keys
            + ' ORDER BY transaction_time DESC, load_counter DESC) = 1')


def _where(model, business_date):
    return "WHERE model_name = '%s' AND business_date = '%s'" % (
        _check_model(model), business_date)


def _check_model(model):
    if not _NAME.match(model):
        raise ValueError('bad model name %r' % model)
    return model


def _ids_cte(ids):
    """Returns a WITH clause of the Axioma IDs, one JSON literal"""

    bad = [i for i in ids if not _ID.match(i)]
    if bad:
        raise ValueError('bad AXIOMAID %r' % bad[0])

    return ("WITH ids AS (SELECT value::STRING AS axiomaid FROM TABLE("
            "FLATTEN(input => PARSE_JSON('%s'))))" % json.dumps(list(ids)))


class SnowflakeSource:
    """Queries of the terminal, run on one shared connection"""

    def __init__(self, connection=None):
        """
        :param connection: open snowflake.connector connection, default is
                    to sign in through the browser when first needed
        """

        self._connection = connection
        self._lock = threading.Lock()

    def connect(self):
        """Signs in, through the browser, if there is no connection yet"""

        with self._lock:
            if self._connection is None:
                self._connection = run_sql.connect()

        return self._connection

    def close(self):
        """Closes the connection"""

        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None

    def query(self, sql):
        """
        Returns DataFrame of the rows of a query, signing in again once if
            the login has expired

        :param sql: query text
        """

        for attempt in (1, 2):
            connection = self.connect()
            cursor = connection.cursor()
            try:
                cursor.execute(sql)
                frame = pd.DataFrame(
                    cursor.fetchall(),
                    columns=[c[0].upper() for c in cursor.description])
                break
            except Exception as error:
                if attempt == 2 or getattr(error, 'errno', None) \
                        not in _EXPIRED:
                    raise
                with self._lock:
                    self._connection = None
            finally:
                cursor.close()

        for column in _FLOAT_COLUMNS:
            if column in frame:
                frame[column] = frame[column].astype(float)
        if 'BUSINESS_DATE' in frame:
            frame['BUSINESS_DATE'] = pd.to_datetime(frame['BUSINESS_DATE'])

        return frame

    def query_many(self, queries):
        """
        Returns dict of the results of several queries, run side by side

        :param queries: dict of name -> query text
        """

        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max(1, len(queries))) as pool:
            frames = list(pool.map(self.query, queries.values()))

        return dict(zip(queries, frames))

    # ---- what is available

    def models(self):
        """
        Returns DataFrame of the models with data, with their latest date
            that passed the data quality checks, FINAL grade
        """

        return self.query("""
            SELECT m.family_model_name, m.model_name, m.model_description,
                   m.numeraire, r.latest_date
            FROM foremart_prod.equity_risk_models.risk_model m
            JOIN (SELECT model_name, MAX(business_date) AS latest_date
                  FROM """ + D + """readiness_status_current
                  WHERE data_grade = 'FINAL'
                    AND readiness_status = 'PASSED'
                  GROUP BY model_name) r
              ON r.model_name = m.model_name
            ORDER BY m.model_name""")

    # ---- the fixed income model, see fi_source.py

    def fi_latest(self):
        """Returns the latest date of the fixed income model, ISO string"""

        import fi_source
        return fi_source.latest_date(self)

    def fi_static(self, business_date):
        """Returns dict of DataFrames: factors, cov and universe"""

        import fi_source
        return fi_source.static(self, business_date)

    def fi_exposures(self, business_date, ids):
        """Returns DataFrame of the factor exposures of the instruments"""

        import fi_source
        return fi_source.exposures(self, business_date, ids)

    def fi_specific(self, business_date, ids):
        """Returns DataFrame of the specific covariance of the instruments"""

        import fi_source
        return fi_source.specific(self, business_date, ids)

    # ---- one model on one date

    def static(self, model, business_date):
        """
        Returns dict of DataFrames that every portfolio on a model and date
            needs: cov, factor_types, hierarchy, off_diag, universe

        :param model: Snowflake model name
        :param business_date: ISO date string
        """

        where = _where(model, business_date)

        frames = self.query_many({
            'cov': """
                WITH r AS (SELECT UPPER(factor_name) AS factor_name, cov_data
                           FROM %(d)sfactor_covariance_matrix %(w)s %(l)s)
                SELECT r.factor_name AS factor_name, f.key AS key,
                       TRY_TO_DOUBLE(f.value::STRING) AS value
                FROM r, LATERAL FLATTEN(input => r.cov_data) f
                WHERE TRY_TO_DOUBLE(f.value::STRING) IS NOT NULL
                """ % {'d': D, 'w': where, 'l': _latest('factor_name')},

            'factor_types': """
                SELECT attribute_name, MAX_BY(attribute_type, valid_from)
                           AS attribute_type,
                       MAX(ordinal_position) AS ordinal
                FROM %(d)sattribute_definition
                WHERE model_name = '%(m)s'
                  AND table_name = 'SECURITY_EXPOSURES'
                  AND DATE '%(b)s' BETWEEN valid_from AND valid_to
                GROUP BY attribute_name
                """ % {'d': D, 'm': model, 'b': business_date},

            'hierarchy': """
                SELECT UPPER(factor_name) AS factor_name,
                       UPPER(parent) AS parent, UPPER(level) AS level
                FROM %(d)sfactor_hierarchy %(w)s %(l)s
                """ % {'d': D, 'w': where, 'l': _latest('factor_name')},

            # issuer specific covariance, as in the stored procedures
            'off_diag': """
                SELECT axiomaid1, axiomaid2, covariance::FLOAT AS covariance
                FROM %(d)sissuer_specific_covariance %(w)s %(l)s
                """ % {'d': D, 'w': where,
                       'l': _latest('axiomaid1, axiomaid2')},

            # the universe is read as five small queries and joined here,
            #     one statement joining the tables took 34 s. The master
            #     data comes from the table of validity periods, which
            #     holds the same rows far more compactly
            'u_desc': """
                SELECT axiomaid, ticker, company_name, country, currency,
                       exchange, asset_class, companyid
                FROM %(d)ssecurity_description_validity
                WHERE model_name = '%(m)s'
                  AND DATE '%(b)s' BETWEEN valid_from AND valid_to
                QUALIFY ROW_NUMBER() OVER (PARTITION BY axiomaid
                        ORDER BY transaction_time DESC) = 1
                """ % {'d': D, 'm': model, 'b': business_date},

            'u_attr': """
                SELECT axiomaid, price, market_cap, v1_day_return,
                       v20_day_adv
                FROM %(d)ssecurity_attribute %(w)s %(la)s
                """ % {'d': D, 'w': where, 'la': _latest('axiomaid')},

            'u_rsk': """
                SELECT axiomaid, specific_risk, total_risk,
                       estimation_universe,
                       TRY_TO_DOUBLE(estimation_universe_weight) AS eu_weight
                FROM %(d)ssecurity_risk_attribute %(w)s %(la)s
                """ % {'d': D, 'w': where, 'la': _latest('axiomaid')},

            'u_beta': """
                SELECT axiomaid, predicted_beta_local_hedged AS beta
                FROM %(d)ssecurity_beta %(w)s %(la)s
                """ % {'d': D, 'w': where, 'la': _latest('axiomaid')},

            'u_fx': """
                SELECT currency_code, exchange_rate
                FROM %(d)scurrency %(w)s %(lc)s
                """ % {'d': D, 'w': where, 'lc': _latest('currency_code')}})
        return self._with_universe(frames)

    @staticmethod
    def _with_universe(frames):
        """Returns frames with the universe parts joined into 'universe'"""

        desc = frames.pop('u_desc').drop_duplicates('AXIOMAID')
        universe = desc
        for part in ('u_attr', 'u_rsk', 'u_beta'):
            universe = universe.merge(frames.pop(part), on='AXIOMAID',
                                      how='left')
        fx = frames.pop('u_fx')
        frames['universe'] = universe.merge(
            fx, left_on='CURRENCY', right_on='CURRENCY_CODE',
            how='left').drop(columns='CURRENCY_CODE')

        return frames

    def exposures(self, model, business_date, ids):
        """
        Returns DataFrame of AXIOMAID, KEY and VALUE, the non zero factor
            exposures of the assets

        :param model: Snowflake model name
        :param business_date: ISO date string
        :param ids: list of Axioma IDs
        """

        return self.query(_ids_cte(ids) + """, r AS (
            SELECT axiomaid, exp_data FROM %(d)ssecurity_exposures
            %(w)s AND axiomaid IN (SELECT axiomaid FROM ids) %(l)s)
            SELECT r.axiomaid AS axiomaid, f.key AS key,
                   TRY_TO_DOUBLE(f.value::STRING) AS value
            FROM r, LATERAL FLATTEN(input => r.exp_data) f
            WHERE TRY_TO_DOUBLE(f.value::STRING) IS NOT NULL
            """ % {'d': D, 'w': _where(model, business_date),
                   'l': _latest('axiomaid')})

    # ---- history

    def factor_returns(self, model, windows):
        """
        Returns DataFrame of BUSINESS_DATE, FACTOR_NAME and RETURN, the
            daily factor returns in percent in the windows

        :param model: Snowflake model name
        :param windows: list of (first date, last date) ISO strings
        """

        dates = ' OR '.join("business_date BETWEEN '%s' AND '%s'" % w
                            for w in windows)

        return self.query("""
            SELECT business_date, UPPER(factor_name) AS factor_name, return
            FROM %(d)sfactor_returns
            WHERE model_name = '%(m)s' AND (%(r)s) %(l)s
            """ % {'d': D, 'm': _check_model(model), 'r': dates,
                   'l': _latest('business_date, factor_name')})

    def exposures_range(self, model, ids, start, end):
        """
        Returns DataFrame of BUSINESS_DATE, AXIOMAID, KEY and VALUE, the
            factor exposures of the assets on each date in a range

        :param model: Snowflake model name
        :param ids: list of Axioma IDs
        :param start: first date, ISO string
        :param end: last date, ISO string
        """

        return self.query(_ids_cte(ids) + """, r AS (
            SELECT business_date, axiomaid, exp_data
            FROM %(d)ssecurity_exposures
            WHERE model_name = '%(m)s'
              AND business_date BETWEEN '%(s)s' AND '%(e)s'
              AND axiomaid IN (SELECT axiomaid FROM ids)
            %(l)s)
            SELECT r.business_date AS business_date, r.axiomaid AS axiomaid,
                   f.key AS key, TRY_TO_DOUBLE(f.value::STRING) AS value
            FROM r, LATERAL FLATTEN(input => r.exp_data) f
            WHERE TRY_TO_DOUBLE(f.value::STRING) IS NOT NULL
            """ % {'d': D, 'm': _check_model(model), 's': start, 'e': end,
                   'l': _latest('business_date, axiomaid')})

    def asset_returns(self, model, ids, start, end):
        """
        Returns DataFrame of BUSINESS_DATE, AXIOMAID, V1_DAY_RETURN and
            SPECIFIC_RETURN, the daily total and specific returns of the
            assets in percent

        :param model: Snowflake model name
        :param ids: list of Axioma IDs
        :param start: first date, ISO string
        :param end: last date, ISO string
        """

        return self.query(_ids_cte(ids) + """,
            a AS (SELECT business_date, axiomaid, v1_day_return
                  FROM %(d)ssecurity_attribute %(w)s %(l)s),
            r AS (SELECT business_date, axiomaid, specific_return
                  FROM %(d)ssecurity_risk_attribute %(w)s %(l)s)
            SELECT a.business_date AS business_date,
                   a.axiomaid AS axiomaid, a.v1_day_return AS v1_day_return,
                   r.specific_return AS specific_return
            FROM a LEFT JOIN r ON r.business_date = a.business_date
                              AND r.axiomaid = a.axiomaid
            """ % {'d': D,
                   'w': ("WHERE model_name = '%s' AND business_date "
                         "BETWEEN '%s' AND '%s' AND axiomaid IN "
                         "(SELECT axiomaid FROM ids)"
                         % (_check_model(model), start, end)),
                   'l': _latest('business_date, axiomaid')})
