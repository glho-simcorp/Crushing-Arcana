"""
Tests of the terminal's engine and cache, offline: the model data comes from
the CSV fixtures in ax_risk_analytics-main/tests/data, so no Snowflake
connection is needed, and the results are compared with the Axioma Portfolio
Optimizer (APO) results the library's tests use. That project is only read,
never changed. Run from the root folder:

    python -m unittest discover -s UI -p "test_*.py" -v
"""

import os
import sys
import threading
import unittest

sys.dont_write_bytecode = True

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
WORKSPACE = os.path.dirname(HERE)
# Jordan Francis' project, whose fixtures are found by relative paths
REPO = os.path.join(WORKSPACE, 'ax_risk_analytics-main')
os.chdir(REPO)
sys.path[:0] = [HERE, REPO, os.path.join(REPO, 'src')]

import engine  # noqa: E402
from cache import SessionCache  # noqa: E402
from tests.fixtures import (read_expected, read_portfolio,  # noqa: E402
                            read_risk_args)

TOLERANCE = 1e-5


class FixtureSource:
    """Serves the repo's test fixtures the way SnowflakeSource does"""

    def __init__(self):
        args = read_risk_args()
        self.args = args
        self.calls = {'static': 0, 'exposures': 0}

        types = args['factor_types'].reset_index(drop=True)
        types['ORDINAL'] = range(len(types))

        rsk = args['rsk'].drop_duplicates('AXIOMAID')
        universe = pd.DataFrame({
            'AXIOMAID': rsk['AXIOMAID'], 'TICKER': rsk['AXIOMAID'],
            'COMPANY_NAME': 'Company ' + rsk['AXIOMAID'],
            'COUNTRY': 'US', 'CURRENCY': 'USD', 'EXCHANGE': 'NYSE',
            'ASSET_CLASS': 'Common Stock-C', 'COMPANYID': rsk['AXIOMAID'],
            'PRICE': 100.0, 'MARKET_CAP': 5e9, 'V1_DAY_RETURN': 0.1,
            'V20_DAY_ADV': 1e6, 'SPECIFIC_RISK': rsk['SPECIFIC_RISK'],
            'TOTAL_RISK': 30.0, 'ESTIMATION_UNIVERSE': '*', 'EU_WEIGHT': 0.1,
            'BETA': 1.0, 'EXCHANGE_RATE': 1.0})

        self.frames = {
            'cov': args['cov'][['FACTOR_NAME', 'KEY', 'VALUE']],
            'factor_types': types,
            'hierarchy': pd.DataFrame(
                {'FACTOR_NAME': [], 'PARENT': [], 'LEVEL': []}),
            'off_diag': args['off_diag_spec_cov'],
            'universe': universe}

    def static(self, model, business_date):
        self.calls['static'] += 1
        return self.frames

    def exposures(self, model, business_date, ids):
        self.calls['exposures'] += 1
        exp = self.args['exp']
        return exp[exp['AXIOMAID'].isin(ids)][['AXIOMAID', 'KEY', 'VALUE']]


class TestEngine(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.source = FixtureSource()
        cls.engine = engine.Engine(cls.source)
        cls.expected = read_expected('long_short')
        cls.holdings = read_portfolio('long_short')

    def _analysis(self, case=None, **kwargs):
        holdings = self.holdings if case is None else read_portfolio(case)
        raw = [{'axiomaid': i, 'value': float(w)}
               for i, w in holdings['Weight'].items()]

        return self.engine.analysis('AXUS51-MH', '2025-10-15', raw,
                                    basis='aum', aum=1.0, **kwargs)

    def test_risk_matches_apo(self):
        result, _, _, _ = self._analysis()
        apo = self.expected['results']['abs']['risk_decomposition']
        summary = result.data['summary']

        # the engine is in percent, APO in /100 %'s
        self.assertAlmostEqual(summary['vol'] / 100, apo['risk'], delta=1e-6)
        self.assertAlmostEqual(summary['factor_risk'] / 100,
                               apo['factor_risk'], delta=1e-6)
        self.assertAlmostEqual(summary['specific_risk'] / 100,
                               apo['specific_risk'], delta=1e-6)

    def test_variance_shares_add_up(self):
        result, _, _, _ = self._analysis()
        data = result.data

        self.assertAlmostEqual(sum(p['pct_total_var']
                                   for p in data['positions']), 1, places=9)
        self.assertAlmostEqual(
            sum(p['pct_idio_var'] for p in data['positions'])
            + sum(p['pct_factor_var'] for p in data['positions']), 1,
            places=9)
        self.assertAlmostEqual(sum(f['pct_book_var']
                                   for f in data['factors']),
                               data['summary']['pct_factor'], places=9)
        self.assertAlmostEqual(
            data['summary']['pct_idio'] + data['summary']['pct_factor'], 1,
            places=9)

    def test_factor_loadings_match_apo(self):
        result, _, _, _ = self._analysis()
        apo = pd.Series(
            {k.split('.', 1)[-1].upper(): v for k, v in
             self.expected['results']['abs']['factor_exposure'].items()})
        mine = pd.Series({f['name']: f['loading']
                          for f in result.data['factors']})

        self.assertLess((mine - apo.reindex(mine.index)).abs().max(),
                        TOLERANCE)

    def test_mctr_matches_apo(self):
        result, _, _, _ = self._analysis()
        apo = pd.Series(self.expected['results']['abs']['mcr'])
        mine = pd.Series({p['axiomaid']: p['mctr'] / 100
                          for p in result.data['positions']})

        self.assertLess((mine - apo.reindex(mine.index)).abs().max(),
                        TOLERANCE)

    def test_basis_gross_scales_with_base(self):
        raw = [{'axiomaid': i, 'value': float(w) * 2e6}
               for i, w in self.holdings['Weight'].items()]
        result, _, _, _ = self.engine.analysis('AXUS51-MH', '2025-10-15',
                                               raw, basis='gross')
        summary = result.data['summary']

        # long 1.0 and short 0.5 each side of a gross of 2.0, so a gross
        #     basis rescales weights by 1 / 2
        self.assertAlmostEqual(summary['gross'], 4e6, places=2)
        reference, _, _, _ = self._analysis()
        self.assertAlmostEqual(
            summary['vol'], reference.data['summary']['vol'] / 2, places=6)

    def test_unknown_tickers_and_cash_are_reported(self):
        raw = [{'ticker': 'NOPE', 'value': 1.0},
               {'axiomaid': 'CSH_USD', 'value': 5.0},
               {'axiomaid': 'Q8L3JXGU1', 'value': 1.0}]
        result, unresolved, _, _ = self.engine.analysis(
            'AXUS51-MH', '2025-10-15', raw, basis='aum', aum=1.0)
        reasons = {u['name']: u['reason'] for u in unresolved}

        self.assertEqual(reasons['NOPE'], 'ticker not found')
        self.assertIn('CSH_USD', reasons)
        self.assertEqual(len(result.data['positions']), 1)

    def test_correlation_matrix_is_symmetric_with_unit_diagonal(self):
        result, _, _, _ = self._analysis()
        model_data, _ = self.engine.model_data('AXUS51-MH', '2025-10-15')
        corr = engine.correlation(model_data, result)
        matrix = np.array(corr['matrix'])

        self.assertTrue(np.allclose(matrix, matrix.T))
        self.assertTrue(np.allclose(np.diag(matrix), 1))

    def test_sector_hierarchy_maps_industry_to_group_and_sector(self):
        hierarchy = pd.DataFrame({
            'FACTOR_NAME': ['SOFTWARE', 'SOFTWARE & SERVICES-G',
                            'INFORMATION TECHNOLOGY-S'],
            'PARENT': ['SOFTWARE & SERVICES-G', 'INFORMATION TECHNOLOGY-S',
                       None],
            'LEVEL': ['INDUSTRIES', 'INDUSTRY GROUPS', 'SECTORS']})

        self.assertEqual(engine.ModelData._sectors(hierarchy),
                         {'SOFTWARE': ('Software & Services',
                                       'Information Technology')})

    def test_clean_makes_json_safe(self):
        out = engine.clean({'a': np.float64('nan'), 'b': np.int64(3),
                            'c': [np.inf, pd.Timestamp('2026-01-02')],
                            'd': pd.Series([1.0, np.nan])})

        self.assertEqual(out, {'a': None, 'b': 3,
                               'c': [None, '2026-01-02'], 'd': [1.0, None]})


class TestCaching(unittest.TestCase):

    def test_second_request_is_served_from_memory(self):
        source = FixtureSource()
        eng = engine.Engine(source)
        raw = [{'axiomaid': 'Q8L3JXGU1', 'value': 1.0},
               {'axiomaid': 'M5NTDJFX4', 'value': -0.5}]

        first, _, info1, _ = eng.analysis('AXUS51-MH', '2025-10-15', raw,
                                          basis='aum', aum=1.0)
        again, _, info2, _ = eng.analysis('AXUS51-MH', '2025-10-15', raw,
                                          basis='aum', aum=1.0)

        self.assertFalse(info1['cached'])
        self.assertTrue(info2['cached'])
        self.assertIs(first, again)
        self.assertEqual(source.calls, {'static': 1, 'exposures': 1})

    def test_new_portfolio_fetches_only_new_exposures(self):
        source = FixtureSource()
        eng = engine.Engine(source)
        eng.analysis('AXUS51-MH', '2025-10-15',
                     [{'axiomaid': 'Q8L3JXGU1', 'value': 1.0}],
                     basis='aum', aum=1.0)
        eng.analysis('AXUS51-MH', '2025-10-15',
                     [{'axiomaid': 'Q8L3JXGU1', 'value': 2.0}],
                     basis='aum', aum=1.0)
        self.assertEqual(source.calls['exposures'], 1)

        eng.analysis('AXUS51-MH', '2025-10-15',
                     [{'axiomaid': 'Q8L3JXGU1', 'value': 1.0},
                      {'axiomaid': 'M5NTDJFX4', 'value': 1.0}],
                     basis='aum', aum=1.0)
        self.assertEqual(source.calls, {'static': 1, 'exposures': 2})

    def test_clear_drops_everything(self):
        source = FixtureSource()
        eng = engine.Engine(source)
        raw = [{'axiomaid': 'Q8L3JXGU1', 'value': 1.0}]
        eng.analysis('AXUS51-MH', '2025-10-15', raw, basis='aum', aum=1.0)

        eng.cache.clear()
        _, _, info, _ = eng.analysis('AXUS51-MH', '2025-10-15', raw,
                                     basis='aum', aum=1.0)

        self.assertFalse(info['cached'])
        self.assertEqual(source.calls['static'], 2)
        self.assertEqual(eng.cache.stats()['entries'].get('model'), 1)

    def test_concurrent_requests_compute_once(self):
        cache = SessionCache()
        runs = []

        def slow():
            runs.append(1)
            threading.Event().wait(0.2)
            return 'value'

        results = []
        threads = [threading.Thread(
            target=lambda: results.append(cache.get('x', 'k', slow)[0]))
            for _ in range(5)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(len(runs), 1)
        self.assertEqual(results, ['value'] * 5)

    def test_least_recently_used_entries_are_dropped(self):
        cache = SessionCache({'x': 2})
        for key in ('a', 'b'):
            cache.get('x', key, lambda: 1)
        cache.get('x', 'a', lambda: 1)
        cache.get('x', 'c', lambda: 1)

        self.assertIsNotNone(cache.peek('x', 'a'))
        self.assertIsNone(cache.peek('x', 'b'))


if __name__ == '__main__':
    unittest.main()
