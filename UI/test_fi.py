"""
Tests of the fixed income part of the terminal against a small synthetic
model, with no connection to Snowflake. They check what must hold of any
factor model with specific covariance inside risk entities: the maths of the
variance, that contributions add up, that active risk vanishes when the
portfolio is the benchmark, and the duration tables.

    python -m unittest discover -s UI -p "test_fi.py"
"""

import base64
import json
import os
import sys
import unittest

import numpy as np
import pandas as pd

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fi  # noqa: E402

FACTORS = [('US.USD.GVT.ZC.5Y', 'Interest Rate Govt'),
           ('US.USD.GVT.ZC.10Y', 'Interest Rate Govt'),
           ('EP.EUR.GVT.ZC.10Y', 'Interest Rate Govt'),
           ('USD_HY_INTERCEPT_MKT', 'Credit Market'),
           ('EUR_SECTOR_FIN', 'Credit Industry'),
           ('EUR', 'Currency')]

#       id, isin, ccy, entity, pv, oad, oasd, oas
BONDS = [('1', 'US0001', 'USD', 'ACME', 1.00, 4.2, 4.0, 120),
         ('2', 'US0002', 'USD', 'ACME', 0.98, 8.9, 8.5, 160),
         ('3', 'US0003', 'USD', 'BETA', 1.02, 0.5, 0.5, 40),
         ('4', 'EU0004', 'EUR', 'GAMMA', 1.01, 6.1, 6.0, 90),
         ('5', 'EU0005', 'EUR', 'GAMMA', 0.99, 12.3, 12.0, 140),
         ('6', 'EU0006', 'EUR', None, 1.00, 2.2, 0.0, 0)]


class FixtureSource:
    """Stands in for SnowflakeSource, with its fixed income methods"""

    def __init__(self):
        rng = np.random.RandomState(3)
        n = len(FACTORS)
        a = rng.normal(size=(n, n))
        self.cov = (a @ a.T) * 1e-5
        self.exposure = {}
        for i, (ident, _, ccy, _, pv, oad, _, _) in enumerate(BONDS):
            e = np.zeros(n)
            e[0] = -pv * oad * 0.3
            e[1 if ccy == 'USD' else 2] = -pv * oad * 0.7
            e[3 if ccy == 'USD' else 4] = -pv * oad * 0.02
            if ccy == 'EUR':
                e[5] = pv
            self.exposure[ident] = e
        self.calls = 0

    def fi_latest(self):
        return '2026-12-15'

    def fi_static(self, business_date):
        cov = pd.DataFrame({
            'RISK_FACTOR_1': [f for f, _ in FACTORS],
            'COV_DATA': [json.dumps({f2: float(self.cov[i, j]) for j, (f2, _)
                                     in enumerate(FACTORS)})
                         for i, (f, _) in enumerate(FACTORS)]})
        factors = pd.DataFrame({'RISK_FACTOR': [f for f, _ in FACTORS],
                                'RISK_FACTOR_NAME': [f for f, _ in FACTORS],
                                'TYPE': [t for _, t in FACTORS]})
        rows = []
        for ident, isin, ccy, entity, pv, oad, oasd, oas in BONDS:
            rows.append({
                'INSTRUMENT_ID': ident, 'ISIN': isin, 'DESCRIPTION': isin,
                'ASSET_CATEGORY': 'Bond', 'CURRENCY': ccy,
                'COUNTRY_OF_RISK': ccy[:2], 'AX_RATING': 'A2',
                'AX_RATING_RANK': 6.0,
                'MATURITY_DATE': pd.Timestamp('2035-01-01'),
                'TIME_TO_MATURITY': 9.0, 'COUPON': 3.0, 'AMOUNT': 1e9,
                'RISK_ENTITY_NAME': entity, 'RISK_ENTITY_SECTOR': 'FIN',
                'RISK_ENTITY_SECTOR_GROUP': 'FIN',
                'RISK_ENTITY_INDUSTRY_GROUP': 'FIN',
                'RISK_ENTITY_REGION': 'X', 'PV_LOCAL': pv, 'OAD': oad,
                'OASD': oasd, 'OAS': float(oas), 'DTS': oasd * max(1, oas / 100),
                'YTM': 4.0})
        return {'factors': factors, 'cov': cov,
                'universe': pd.DataFrame(rows)}

    def fi_exposures(self, business_date, ids):
        self.calls += 1
        rows = [(i, FACTORS[j][0], self.exposure[i][j]) for i in ids
                for j in range(len(FACTORS)) if self.exposure[i][j]]
        return pd.DataFrame(rows, columns=['INSTRUMENT_ID', 'RISK_FACTOR',
                                           'EXPOSURE'])

    def fi_specific(self, business_date, ids):
        rows = []
        entity = {b[0]: b[3] for b in BONDS}
        for i in ids:
            for j in (b[0] for b in BONDS):
                if i == j:
                    rows.append((i, j, 4e-4 + 1e-5 * int(i)))
                elif entity[i] is not None and entity[i] == entity[j]:
                    rows.append((i, j, 1.5e-4))
        return pd.DataFrame(rows, columns=['INSTRUMENT_ID_1',
                                           'INSTRUMENT_ID_2', 'COVARIANCE'])


HOLDINGS = [
    {'isin': 'US0001', 'value': 30e6, 'bench': 20e6},
    {'isin': 'US0002', 'value': 10e6, 'bench': 0},
    {'isin': 'US0003', 'value': 0, 'bench': 25e6},
    {'isin': 'EU0004', 'value': 25e6, 'bench': 35e6},
    {'isin': 'EU0005', 'value': 20e6, 'bench': 20e6},
    {'isin': 'EU0006', 'value': 15e6, 'bench': 0},
    {'isin': 'NOSUCH', 'value': 5e6, 'bench': 0}]


class TestFixedIncome(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = FixtureSource()
        cls.data = fi.FiData(cls.source, '2026-12-15')

    def analysis(self, basis='active', holdings=None):
        return fi.analyze(self.data, holdings or HOLDINGS, basis)

    def dense_variance(self, n):
        """The variance from dense matrices, an independent calculation"""

        ids = [b[0] for b in BONDS]
        pos = {i: k for k, i in enumerate(ids)}
        X = np.array([self.source.exposure[i] for i in ids])
        S = np.zeros((len(ids), len(ids)))
        for i, j, v in self.source.fi_specific('', ids).itertuples(index=False):
            S[pos[i], pos[j]] = v
        full = np.zeros(len(ids))
        for k, i in enumerate(n.index):
            full[pos[i]] = n.iloc[k]
        x = X.T @ full
        return x @ self.source.cov @ x + full @ S @ full

    def test_unknown_bond_is_reported(self):
        result = self.analysis().data
        self.assertEqual([u['name'] for u in result['unresolved']], ['NOSUCH'])
        self.assertEqual(len(result['bonds']), 6)

    def test_variance_matches_dense_calculation(self):
        result = self.analysis('absolute')
        bonds = pd.DataFrame(result.data['bonds']).set_index('id')
        pv = {b[0]: b[4] for b in BONDS}
        n = bonds['pf'] / pd.Series(pv)
        expected = np.sqrt(self.dense_variance(n)) * 100
        self.assertAlmostEqual(result.data['summary']['pf']['vol'], expected,
                               places=9)

    def test_contributions_add_up(self):
        for basis in ('active', 'absolute'):
            bonds = pd.DataFrame(self.analysis(basis).data['bonds'])
            self.assertAlmostEqual(bonds['pct_total_var'].sum(), 1.0, 9)
            self.assertAlmostEqual((bonds['pct_factor_var']
                                    + bonds['pct_specific_var']).sum(), 1.0, 9)

    def test_factor_shares_add_up_to_factor_variance(self):
        result = self.analysis().data
        factor_share = sum(f['pct_var'] for f in result['factors'])
        self.assertAlmostEqual(
            factor_share, result['summary']['act']['pct_factor'], 9)

    def test_specific_risk_is_per_risk_entity(self):
        result = self.analysis().data
        entities = {e['entity']: e for e in result['entities']}
        self.assertEqual(set(entities), {'ACME', 'BETA', 'GAMMA',
                                         '(Bond EUR)'})
        total = sum(e['pct_specific_var'] for e in entities.values())
        self.assertAlmostEqual(
            total, result['summary']['act']['pct_specific'], 9)
        # bonds of one entity share a specific risk: it is not split in
        #     a way that any bond could show without its neighbours
        self.assertEqual(entities['ACME']['bonds'], 2)

    def test_active_risk_vanishes_when_portfolio_is_benchmark(self):
        same = [{**h, 'bench': h['value']} for h in HOLDINGS]
        result = self.analysis('active', same).data
        self.assertAlmostEqual(result['summary']['act']['vol'], 0.0, 9)
        self.assertEqual(result['basis'], 'active')

    def test_basis_falls_back_to_absolute_without_benchmark(self):
        alone = [{**h, 'bench': 0} for h in HOLDINGS]
        self.assertEqual(self.analysis('active', alone).data['basis'],
                         'absolute')

    def test_active_weights_are_portfolio_less_benchmark(self):
        for b in self.analysis().data['bonds']:
            self.assertAlmostEqual(b['act'], b['pf'] - b['bm'], 12)
        self.assertAlmostEqual(
            sum(b['pf'] for b in self.analysis().data['bonds']), 1.0, 12)

    def test_exposures_are_fetched_once(self):
        self.analysis()
        before = self.source.calls
        self.analysis('absolute')
        self.assertEqual(self.source.calls, before)

    def test_duration_tables_add_up(self):
        analysis = self.analysis()
        tables = fi.duration_tables(analysis)
        bonds = pd.DataFrame(analysis.data['bonds'])
        for measure in ('oad', 'oasd'):
            m = tables['measures'][measure]
            self.assertAlmostEqual(np.sum(m['pf']),
                                   (bonds['pf'] * bonds[measure]).sum(), 5)
            self.assertAlmostEqual(np.sum(m['bm']),
                                   (bonds['bm'] * bonds[measure]).sum(), 5)
            self.assertAlmostEqual(np.sum(m['wpf']), 1.0, 5)
        # a bond of duration 8.9 is in the 8-9 bucket of its currency
        oad = tables['measures']['oad']
        row = tables['currencies'].index('USD')
        column = oad['buckets'].index('8-9')
        self.assertGreater(oad['wpf'][row][column], 0)

    def test_correlation_is_consistent(self):
        c = fi.correlation(self.analysis())
        corr, cov = np.array(c['matrix']), np.array(c['cov'])
        self.assertTrue(np.allclose(corr, corr.T))
        self.assertTrue(np.allclose(np.diag(corr), 1.0))
        risk = np.array(c['risk'])
        # covariance is in percent squared, risk in percent, corr is rounded
        self.assertTrue(np.allclose(cov, corr * np.outer(risk, risk),
                                    atol=1e-3 * np.outer(risk, risk).max()))
        self.assertEqual(c['shown'], 4)

    def test_factor_matrix_round_trip(self):
        packed = fi.factor_matrix(self.data.names, self.data.types,
                                  self.data.cov * fi.PERCENT_SQUARED)
        values = np.frombuffer(base64.b64decode(packed['cov']), dtype='<f4')
        self.assertEqual(values.size, packed['n'] ** 2)
        self.assertTrue(np.allclose(
            values.reshape(packed['n'], -1),
            self.data.cov * fi.PERCENT_SQUARED, rtol=1e-5))

    def test_search_by_isin(self):
        self.assertEqual(self.data.search('us0002')[0]['instrument_id'], '2')


if __name__ == '__main__':
    unittest.main()
