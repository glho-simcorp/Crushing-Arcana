"""
Tests that sql/risk_analytics.sql gives the same results as Axioma Portfolio
Optimizer (APO), the way ax_risk_analytics-main/tests/test_ax_risk_analytics.py
tests the library: the six cases in ax_risk_analytics-main/tests/data,
compared with the same tolerance. The library and its test data are only
read, never changed.

These run the query live in Snowflake. Run from the root folder:

    python "sql/test_sql.py"

The role only needs SELECT on FOREMART_PROD.EQUITY_RISK_MODELS_DATA, and one
browser sign in covers the whole run.
"""

import os
import sys
import unittest

sys.dont_write_bytecode = True

import pandas as pd

WORKSPACE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Jordan Francis' project, used read only for its fixtures and library. The
#     fixtures are found by paths relative to it
REPO = os.path.join(WORKSPACE, 'ax_risk_analytics-main')
os.chdir(REPO)
sys.path.insert(0, REPO)

import run_sql  # noqa: E402
from tests.fixtures import (RISK_ARGS_LOC, read_expected,  # noqa: E402
                            read_portfolio)

# as in tests/test_ax_risk_analytics.py
UNIV_NAMES = ['sp500', 'r1k', 'r2k', 'r3k', 'long_short', 'aapl_googl']
TOLERANCE = 1e-5


def _holdings(weights):
    """
    Returns list of holdings as run_sql.run takes them

    :param weights: Series of weights indexed by Axioma ID
    """

    return [{'AXIOMAID': i, 'WEIGHT': float(w)} for i, w in weights.items()]


def _factor_keyed(values):
    """Returns Series of APO factor results keyed by Snowflake names"""

    return pd.Series({k.split('.', 1)[-1].upper(): v
                      for k, v in values.items()})


def _metric(results, section, metric):
    """
    Returns Series of the values of a metric, indexed by name

    :param results: DataFrame returned by run_sql.run
    :param section: 'abs', 'act' or 'beta'
    :param metric: metric column value
    """

    rows = results[(results['section'] == section)
                   & (results['metric'] == metric)]

    return pd.Series(rows['value'].to_numpy(), index=rows['name'])


class TestSqlMatchesApo(unittest.TestCase):

    # what is under test, hybrid/test_hybrid.py swaps in its own with the
    #     same arguments
    analytics = staticmethod(run_sql.run)

    def assertClose(self, test_results, stored):
        """
        Fails if any element differs by more than TOLERANCE relative to the
            largest value being compared, as the library's tests do, or if
            either side has no value for an element

        :param test_results: Series from the query
        :param stored: Series of the matching APO values
        """

        stored = stored.reindex(test_results.index)

        self.assertFalse(test_results.isna().any(), 'null in the query')
        self.assertFalse(stored.isna().any(),
                         'not in APO: %s' % list(
                             stored[stored.isna()].index[:5]))

        diff = (test_results - stored).abs()
        scale = max(1.0, float(stored.abs().max()))

        self.assertLess(diff.max() / scale, TOLERANCE,
                        'worst at %s' % diff.idxmax())

    @classmethod
    def setUpClass(cls):
        cls.con = run_sql.connect()
        cls.cursor = cls.con.cursor()

        cls.factor_types = (pd.read_csv(RISK_ARGS_LOC.format('factor_types'),
                                        dtype=str)
                            .set_index('ATTRIBUTE_NAME')['ATTRIBUTE_TYPE'])

        cls.cases = {}
        for name in UNIV_NAMES:
            holdings = read_portfolio(name)
            expected = read_expected(name)
            model, business_date = expected['model'], expected['date']

            results = cls.analytics(
                cls.cursor, model, business_date,
                _holdings(holdings['Weight']),
                _holdings(expected['benchmark']['Weight']))

            cls.cases[name] = {'holdings': holdings,
                               'expected': expected,
                               'sql': results}

    @classmethod
    def tearDownClass(cls):
        cls.con.close()

    def test_nothing_dropped(self):

        for name, case in self.cases.items():
            sql = case['sql']
            ids = set(case['holdings'].index)

            self.assertTrue(sql[sql['section'] == 'check'].empty, name)
            self.assertEqual(set(_metric(sql, 'abs', 'mcr_total').index),
                             ids, name)

    def test_risk_decomposition(self):

        for section in ('abs', 'act'):
            for name, case in self.cases.items():
                stored = pd.Series(
                    case['expected']['results'][section]['risk_decomposition'])
                test_results = _metric(case['sql'], section,
                                       'risk_decomposition')

                self.assertClose(test_results.reindex(stored.index), stored)

    def test_predicted_beta(self):

        for name, case in self.cases.items():
            test_results = _metric(case['sql'], 'beta', 'predicted_beta')
            stored = pd.Series([case['expected']['results']['predicted_beta']])

            self.assertClose(pd.Series(test_results.to_numpy()), stored)

    def test_factor_exposure(self):

        for section in ('abs', 'act'):
            for name, case in self.cases.items():
                stored = _factor_keyed(
                    case['expected']['results'][section]['factor_exposure'])

                self.assertClose(
                    _metric(case['sql'], section, 'factor_exposure'), stored)

    def test_marginal_contribution_to_risk(self):

        for section in ('abs', 'act'):
            for name, case in self.cases.items():
                stored = pd.Series(case['expected']['results'][section]['mcr'])

                self.assertClose(
                    _metric(case['sql'], section, 'mcr_total'), stored)

    def test_factor_risk_attribution(self):

        for section in ('abs', 'act'):
            for name, case in self.cases.items():
                results = case['expected']['results'][section]
                exposure = _metric(case['sql'], section, 'factor_exposure')
                stored = exposure * _factor_keyed(results['factor_mcr'])

                self.assertClose(
                    _metric(case['sql'], section, 'factor_attributed_risk'),
                    stored)

    def test_asset_risk_attribution(self):

        for name, case in self.cases.items():
            test_results = _metric(case['sql'], 'abs',
                                   'asset_total_attributed_risk')
            stored = pd.Series(
                case['expected']['results']['abs']['asset_risk_contribution'])

            self.assertClose(test_results / test_results.sum() * 100, stored)

    def test_asset_factor_risk_attribution(self):

        for name, case in self.cases.items():
            by_factor = case['sql']
            by_factor = by_factor[
                (by_factor['section'] == 'abs')
                & (by_factor['metric']
                   == 'asset_factor_attributed_risk_by_factor')]
            test_results = by_factor.groupby('name')['value'].sum()

            stored = pd.Series(
                case['expected']['results']['abs']['pct_factor_risk'])
            stored = stored.reindex(test_results.index)

            self.assertClose(test_results / test_results.sum(),
                             stored / stored.sum())

    def test_risk_attribution_by_factor_type(self):

        for name, case in self.cases.items():
            results = case['expected']['results']['abs']
            exposure = _metric(case['sql'], 'abs', 'factor_exposure')
            stored = (exposure * _factor_keyed(results['factor_mcr'])
                      ).groupby(self.factor_types).sum()

            self.assertClose(
                _metric(case['sql'], 'abs', 'factor_type_attributed_risk'),
                stored)

    def test_asset_covariance_and_correlation(self):

        for name, case in self.cases.items():
            results = case['expected']['results']['abs']
            ids = results['covariance_ids']

            matrices = self.analytics(
                self.cursor, case['expected']['model'],
                case['expected']['date'],
                [{'AXIOMAID': i, 'WEIGHT': 1.0} for i in ids],
                asset_matrices=True)

            for metric, scale in (('asset_covariance', 10 ** 4),
                                  ('asset_correlation', 1)):
                rows = matrices[(matrices['section'] == 'abs')
                                & (matrices['metric'] == metric)]
                test_results = rows.pivot(index='name', columns='name2',
                                          values='value').loc[ids, ids]

                # the query is in percent squared and APO in /100 %'s
                #     squared, hence the 10^4
                stored = pd.DataFrame(results[metric], index=ids,
                                      columns=ids) * scale

                self.assertClose(pd.Series(test_results.to_numpy().ravel()),
                                 pd.Series(stored.to_numpy().ravel()))


if __name__ == '__main__':
    unittest.main()
