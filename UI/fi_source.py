"""
Reads the Axioma Global Fixed Income Model (AXGFIM CORE_V1) from the
FOREMART_PROD.FI_RISK_MODELS views in Snowflake.

These functions take the SnowflakeSource of source.py, which holds the
connection, and return DataFrames with upper case column names. Securities
are identified by INSTRUMENT_ID.
"""

import json
import re

import pandas as pd

F = 'foremart_prod.fi_risk_models.'
MODEL = ("family_model_name = 'AXGFIM' AND model_name = 'CORE_V1' "
         "AND universe_name = 'ALL'")

_ID = re.compile(r'^[A-Za-z0-9_.-]+$')

_UNIVERSE_NUMBERS = (
    'PV_LOCAL', 'OAD', 'OASD', 'OAS', 'DTS', 'YTM', 'COUPON', 'AMOUNT',
    'AX_RATING_RANK', 'TIME_TO_MATURITY')


def _ids_cte(ids):
    """Returns a WITH clause of the instrument IDs, as one JSON literal"""

    bad = [i for i in ids if not _ID.match(str(i))]
    if bad:
        raise ValueError('bad instrument id %r' % bad[0])

    return ("WITH ids AS (SELECT value::STRING AS instrument_id FROM TABLE("
            "FLATTEN(input => PARSE_JSON('%s'))))"
            % json.dumps([str(i) for i in ids]))


def latest_date(source):
    """Returns the latest business date with factor returns, ISO string"""

    frame = source.query(
        "SELECT MAX(business_date) AS d FROM %sfactor_return WHERE %s"
        % (F, MODEL))

    return str(frame['D'].iloc[0])[:10]


def static(source, business_date):
    """
    Returns dict of DataFrames that every portfolio on a date needs:
        factors (RISK_FACTOR, RISK_FACTOR_NAME, TYPE), cov (RISK_FACTOR_1
        and COV_DATA, the JSON of its row) and universe (one row per
        instrument, its attributes and measures)

    :param business_date: ISO date string
    """

    where = "WHERE %s AND business_date = '%s'" % (MODEL, business_date)
    frames = source.query_many({
        'factors': """
            SELECT risk_factor, risk_factor_name, type
            FROM %sfactor_attribute %s""" % (F, where),

        'cov': """
            SELECT risk_factor_1, TO_JSON(cov_data) AS cov_data
            FROM %sfactor_covariance_matrix %s""" % (F, where),

        # attributes and measures are joined where the data lives
        'universe': """
            SELECT a.instrument_id, a.isin, a.description, a.asset_category,
                   a.currency, a.country_of_risk, a.ax_rating,
                   a.ax_rating_rank, a.maturity_date, a.time_to_maturity,
                   a.current_coupon AS coupon,
                   a.amount_outstanding AS amount, a.risk_entity_name,
                   a.risk_entity_sector, a.risk_entity_sector_group,
                   a.risk_entity_industry_group, a.risk_entity_region,
                   m.pv_local, m.option_adjusted_duration AS oad,
                   m.option_adjusted_spread_duration AS oasd,
                   m.option_adjusted_spread AS oas,
                   m.duration_times_spread AS dts,
                   m.yield_to_maturity AS ytm
            FROM %(f)ssecurity_attribute a
            LEFT JOIN %(f)ssecurity_measure m
              ON m.business_date = a.business_date
             AND m.instrument_id = a.instrument_id
             AND m.family_model_name = a.family_model_name
             AND m.model_name = a.model_name
             AND m.universe_name = a.universe_name
            WHERE a.family_model_name = 'AXGFIM'
              AND a.model_name = 'CORE_V1' AND a.universe_name = 'ALL'
              AND a.business_date = '%(b)s'""" % {'f': F, 'b': business_date}})

    universe = frames['universe']
    for column in _UNIVERSE_NUMBERS:
        universe[column] = pd.to_numeric(universe[column], errors='coerce')
    universe['MATURITY_DATE'] = pd.to_datetime(universe['MATURITY_DATE'])
    frames['universe'] = universe

    return frames


def exposures(source, business_date, ids):
    """
    Returns DataFrame of INSTRUMENT_ID, RISK_FACTOR and EXPOSURE, the non
        zero factor exposures of the instruments

    :param ids: list of instrument IDs
    """

    frame = source.query(_ids_cte(ids) + """
        SELECT e.instrument_id AS instrument_id,
               e.risk_factor AS risk_factor, e.exposure AS exposure
        FROM %ssecurity_exposure_kv e
        WHERE e.family_model_name = 'AXGFIM' AND e.model_name = 'CORE_V1'
          AND e.universe_name = 'ALL' AND e.business_date = '%s'
          AND e.instrument_id IN (SELECT instrument_id FROM ids)
          AND e.exposure <> 0""" % (F, business_date))
    frame['EXPOSURE'] = pd.to_numeric(frame['EXPOSURE'])

    return frame


def specific(source, business_date, ids):
    """
    Returns DataFrame of INSTRUMENT_ID_1, INSTRUMENT_ID_2 and COVARIANCE,
        the specific covariance of the instruments with the ones of their
        risk entity, both orientations and the diagonal

    :param ids: list of instrument IDs
    """

    frame = source.query(_ids_cte(ids) + """
        SELECT c.instrument_id_1 AS instrument_id_1,
               c.instrument_id_2 AS instrument_id_2,
               c.covariance AS covariance
        FROM %ssecurity_specific_covariance c
        WHERE c.family_model_name = 'AXGFIM' AND c.model_name = 'CORE_V1'
          AND c.universe_name = 'ALL' AND c.business_date = '%s'
          AND c.instrument_id_1 IN (SELECT instrument_id FROM ids)
        """ % (F, business_date))
    frame['COVARIANCE'] = pd.to_numeric(frame['COVARIANCE'])

    return frame
