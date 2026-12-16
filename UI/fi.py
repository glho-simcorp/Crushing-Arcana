"""
Analytics of the Axioma Global Fixed Income Model (AXGFIM CORE_V1) behind the
terminal: the risk of a bond portfolio and of its benchmark, the active risk
between them, the specific risk of each risk entity, and duration tables.

The model has the same shape as the equity ones: a factor covariance F, factor
exposures e of each bond, and specific covariance S, which is only non zero
between bonds of one risk entity. A book is a set of notional amounts n, and

    variance = x'Fx + n'Sn          where x = sum of n * e over the bonds

Exposures are scaled by the present value of one unit of notional (credit
exposures are -PV * DTS / 100), so notional = market value weight / PV. Factor
returns are decimals, so risks come out as annualized decimals, shown in
percent. The market value of a bond is taken as given in its own currency:
the views carry no exchange rates, the currency factors hold the FX risk.
"""

import base64
import math
import threading

import numpy as np
import pandas as pd

FI_MODEL = 'AXGFIM-CORE_V1'

TYPE_ORDER = ['Interest Rate Govt', 'Interest Rate Swap Spread',
              'Inflation Factor', 'Credit Market', 'Credit Industry',
              'Credit Region', 'Credit Quality', 'Credit EUR Sovereign',
              'CDS Index Basis', 'Currency', 'Vega']
TYPE_LABELS = {
    'Interest Rate Govt': 'Govt Rates', 'Interest Rate Swap Spread':
    'Swap Spreads', 'Inflation Factor': 'Inflation',
    'Credit Market': 'Credit Market', 'Credit Industry': 'Credit Industry',
    'Credit Region': 'Credit Region', 'Credit Quality': 'Credit Quality',
    'Credit EUR Sovereign': 'EUR Sovereign Credit',
    'CDS Index Basis': 'CDS Basis', 'Currency': 'Currency', 'Vega': 'Vega'}
FAMILIES = {
    'Interest Rate Govt': 'Rates', 'Interest Rate Swap Spread': 'Rates',
    'Inflation Factor': 'Inflation', 'Credit Market': 'Credit',
    'Credit Industry': 'Credit', 'Credit Region': 'Credit',
    'Credit Quality': 'Credit', 'Credit EUR Sovereign': 'Credit',
    'CDS Index Basis': 'Credit', 'Currency': 'Currency', 'Vega': 'Vega'}

# annualized decimal variance to annualized percent squared
PERCENT_SQUARED = 1e4

# instrument types of a bond portfolio, used to pick the demo book from
BOND_CATEGORIES = ('Bond', 'Callable Bond', 'Frn', 'CallableFrn')

MAX_CORRELATION = 40
MAX_DURATION_BUCKET = 30

# the demo benchmark: currency -> (share of the book, number of bonds)
DEMO_CURRENCIES = {'USD': (0.45, 220), 'EUR': (0.25, 130),
                   'GBP': (0.08, 40), 'JPY': (0.08, 30), 'CAD': (0.04, 25),
                   'AUD': (0.03, 20), 'CHF': (0.03, 20), 'SEK': (0.02, 15),
                   'NOK': (0.02, 15)}


class FiData:
    """
    Everything loaded for the model on a date: the factors and their
        covariance, the universe of bonds with attributes and measures, and
        the exposures and specific covariance of the bonds asked for so far
    """

    def __init__(self, source, business_date):
        """
        :param source: SnowflakeSource, or anything with its fi_ methods
        :param business_date: ISO date string
        """

        self.source = source
        self.business_date = business_date

        frames = source.fi_static(business_date)
        rank = {t: i for i, t in enumerate(TYPE_ORDER)}
        factors = frames['factors'].drop_duplicates('RISK_FACTOR').copy()
        factors['ORDER'] = factors['TYPE'].map(rank).fillna(99)
        factors = factors.sort_values(['ORDER', 'RISK_FACTOR'])
        self.factors = factors.reset_index(drop=True)
        self.names = list(self.factors['RISK_FACTOR'])
        self.types = list(self.factors['TYPE'])
        self.index = {name: i for i, name in enumerate(self.names)}
        self.cov = self._covariance(frames['cov'])

        universe = frames['universe'].drop_duplicates('INSTRUMENT_ID').copy()
        # bonds with no risk entity have no specific covariance with others
        fallback = ('(' + universe['ASSET_CATEGORY'].fillna('Other') + ' '
                    + universe['CURRENCY'].fillna('') + ')')
        universe['ENTITY'] = universe['RISK_ENTITY_NAME'].fillna(fallback)
        self.universe = universe.set_index('INSTRUMENT_ID', drop=False)
        isin = universe.dropna(subset=['ISIN'])
        self._by_isin = dict(zip(isin['ISIN'].str.upper(),
                                 isin['INSTRUMENT_ID']))

        self._exposure = {}
        self._specific = {}
        self._lock = threading.Lock()

    def _covariance(self, rows):
        """Returns the factor covariance as an array in factor order"""

        import json

        n = len(self.names)
        cov = np.zeros((n, n))
        for row in rows.itertuples():
            i = self.index.get(row.RISK_FACTOR_1)
            if i is None:
                continue
            for name, value in json.loads(row.COV_DATA).items():
                j = self.index.get(name)
                if j is not None and value is not None:
                    cov[i, j] = float(value)

        return (cov + cov.T) / 2

    # ---- lookups

    def resolve(self, holdings):
        """
        Returns (list of INSTRUMENT_ID or None for each holding), found by
            instrument ID or ISIN
        """

        out = []
        for h in holdings:
            instrument = str(h.get('instrument_id') or '')
            isin = str(h.get('isin') or '').strip().upper()
            if instrument and instrument in self.universe.index:
                out.append(instrument)
            else:
                out.append(self._by_isin.get(isin))

        return out

    def search(self, text, limit=12):
        """Returns list of bonds whose ISIN or description starts or has text"""

        text = text.strip().upper()
        if len(text) < 2:
            return []
        universe = self.universe
        hit = universe['ISIN'].fillna('').str.upper().str.startswith(text)
        if not hit.any():
            hit = universe['DESCRIPTION'].fillna('').str.upper().str.contains(
                text, regex=False)
        found = universe[hit].sort_values('AMOUNT', ascending=False,
                                          na_position='last').head(limit)

        return [{'isin': r.ISIN, 'instrument_id': r.INSTRUMENT_ID,
                 'name': r.DESCRIPTION, 'currency': r.CURRENCY}
                for r in found.itertuples()]

    # ---- exposures and specific covariance, fetched once per bond

    def ensure(self, ids):
        """Fetches the exposures and specific covariance not held yet, the
            two queries side by side"""

        from concurrent.futures import ThreadPoolExecutor

        with self._lock:
            jobs = []
            for kind, held, fetch in (
                    ('exposure', self._exposure, self.source.fi_exposures),
                    ('specific', self._specific, self.source.fi_specific)):
                missing = [i for i in ids if i not in held]
                for start in range(0, len(missing), 2000):
                    jobs.append((kind, missing[start:start + 2000], fetch))
            if not jobs:
                return
            with ThreadPoolExecutor(len(jobs)) as pool:
                frames = list(pool.map(
                    lambda job: job[2](self.business_date, job[1]), jobs))
            for (kind, chunk, _), frame in zip(jobs, frames):
                if kind == 'exposure':
                    self._store_exposures(chunk, frame)
                else:
                    self._store_specific(chunk, frame)

    def _store_exposures(self, chunk, frame):
        parts = {i: ([], []) for i in chunk}
        for row in frame.itertuples():
            j = self.index.get(row.RISK_FACTOR)
            if j is not None and row.INSTRUMENT_ID in parts:
                parts[row.INSTRUMENT_ID][0].append(j)
                parts[row.INSTRUMENT_ID][1].append(row.EXPOSURE)
        for i, (cols, vals) in parts.items():
            self._exposure[i] = (np.array(cols, dtype=int),
                                 np.array(vals, dtype=float))

    def _store_specific(self, chunk, frame):
        parts = {i: {} for i in chunk}
        for row in frame.itertuples():
            if row.INSTRUMENT_ID_1 in parts:
                parts[row.INSTRUMENT_ID_1][row.INSTRUMENT_ID_2] = \
                    row.COVARIANCE
        self._specific.update(parts)

    def exposures_of(self, ids):
        """Returns array of the exposures of the bonds, bonds by factors"""

        out = np.zeros((len(ids), len(self.names)))
        for r, i in enumerate(ids):
            cols, vals = self._exposure.get(i, ((), ()))
            out[r, cols] = vals

        return out

    def specific_of(self, ids):
        """Returns (rows, columns, values) of the specific covariance
            between the bonds, as positions in ids"""

        position = {i: r for r, i in enumerate(ids)}
        rows, cols, vals = [], [], []
        for i in ids:
            for j, value in self._specific.get(i, {}).items():
                if j in position:
                    rows.append(position[i])
                    cols.append(position[j])
                    vals.append(value)

        return (np.array(rows, dtype=int), np.array(cols, dtype=int),
                np.array(vals, dtype=float))


class FiAnalysis:
    """A book's analysis: data for the screen and the intermediates"""

    def __init__(self, data, internals):
        self.data = data
        self.internals = internals


def _spec_product(spec, n):
    """Returns S @ n for the sparse specific covariance spec"""

    rows, cols, vals = spec
    out = np.zeros(len(n))
    np.add.at(out, rows, vals * n[cols])

    return out


def _risk(cov, exposures, spec, n):
    """Returns dict of the risk of the notionals n: factor exposure x, F x,
        factor variance, S n and specific variance"""

    x = exposures.T @ n
    fx = cov @ x
    sn = _spec_product(spec, n)

    return {'x': x, 'fx': fx, 'sn': sn, 'factor_var': float(x @ fx),
            'specific_var': float(n @ sn),
            'var': float(x @ fx + n @ sn)}


def _vol(variance):
    return math.sqrt(max(variance, 0.0)) * 100


def positions_frame(data, holdings):
    """
    Returns (positions, unresolved): DataFrame of INSTRUMENT_ID, PF and BM
        (market values) of the usable holdings, and what was not used

    :param data: FiData
    :param holdings: list of dicts of 'isin' or 'instrument_id', 'value' (the
                    portfolio's market value) and 'bench' (the benchmark's)
    """

    ids = data.resolve(holdings)
    rows, unresolved = [], []
    for h, i in zip(holdings, ids):
        label = h.get('isin') or h.get('instrument_id')
        if i is None:
            unresolved.append({'name': label, 'reason': 'bond not found'})
            continue
        pv = data.universe.at[i, 'PV_LOCAL']
        if not (pv and math.isfinite(pv) and abs(pv) > 1e-6):
            unresolved.append({'name': label, 'reason': 'no present value'})
            continue
        rows.append((i, float(h.get('value') or 0.0),
                     float(h.get('bench') or 0.0)))

    frame = pd.DataFrame(rows, columns=['INSTRUMENT_ID', 'PF', 'BM'])
    frame = frame.groupby('INSTRUMENT_ID', as_index=False, sort=False).sum()

    return frame, unresolved


def analyze(data, holdings, risk_basis='active'):
    """
    Returns FiAnalysis of a portfolio and its benchmark. data holds the
        summary, bonds, risk entities and factors for the screen

    :param data: FiData
    :param holdings: see positions_frame
    :param risk_basis: 'active' shows the contribution to the risk between
                    portfolio and benchmark, 'absolute' to the portfolio's
                    own risk; without a benchmark it is absolute
    """

    positions, unresolved = positions_frame(data, holdings)
    if positions.empty:
        raise ValueError('no usable holdings')

    pf_base, bm_base = positions['PF'].sum(), positions['BM'].sum()
    has_pf, has_bm = pf_base > 0, bm_base > 0
    if not has_pf and not has_bm:
        raise ValueError('the book has no positive market value')
    if risk_basis == 'active' and not (has_pf and has_bm):
        risk_basis = 'absolute'

    ids = list(positions['INSTRUMENT_ID'])
    data.ensure(ids)
    universe = data.universe.loc[ids]
    exposures = data.exposures_of(ids)
    spec = data.specific_of(ids)
    pv = universe['PV_LOCAL'].to_numpy(dtype=float)

    w_pf = positions['PF'].to_numpy() / pf_base if has_pf else np.zeros(
        len(ids))
    w_bm = positions['BM'].to_numpy() / bm_base if has_bm else np.zeros(
        len(ids))
    w_act = w_pf - w_bm
    n_pf, n_bm, n_act = w_pf / pv, w_bm / pv, w_act / pv

    risks = {'pf': _risk(data.cov, exposures, spec, n_pf),
             'bm': _risk(data.cov, exposures, spec, n_bm),
             'act': _risk(data.cov, exposures, spec, n_act)}
    basis_key = 'act' if risk_basis == 'active' else 'pf'
    n_basis = n_act if basis_key == 'act' else n_pf
    risk = risks[basis_key]
    var = risk['var'] if risk['var'] > 0 else float('nan')

    # Euler contributions of each bond, which add up to the variance
    factor_part = n_basis * (exposures @ risk['fx'])
    specific_part = n_basis * risk['sn']
    total_part = factor_part + specific_part
    sigma = math.sqrt(var) if var == var else float('nan')
    mctr = (exposures @ risk['fx'] + risk['sn']) / sigma * 100

    bonds = pd.DataFrame({
        'id': ids, 'isin': universe['ISIN'].to_numpy(),
        'name': universe['DESCRIPTION'].to_numpy(),
        'entity': universe['ENTITY'].to_numpy(),
        'currency': universe['CURRENCY'].to_numpy(),
        'rating': universe['AX_RATING'].to_numpy(),
        'category': universe['ASSET_CATEGORY'].to_numpy(),
        'sector': universe['RISK_ENTITY_SECTOR_GROUP'].to_numpy(),
        'country': universe['COUNTRY_OF_RISK'].to_numpy(),
        'maturity': universe['MATURITY_DATE'].to_numpy(),
        'coupon': universe['COUPON'].to_numpy(),
        'pf': w_pf, 'bm': w_bm, 'act': w_act,
        'oad': universe['OAD'].to_numpy(), 'oasd': universe['OASD'].to_numpy(),
        'oas': universe['OAS'].to_numpy(), 'dts': universe['DTS'].to_numpy(),
        'ytm': universe['YTM'].to_numpy(),
        'pct_total_var': total_part / var, 'pct_factor_var': factor_part / var,
        'pct_specific_var': specific_part / var, 'spec_var': specific_part,
        'mctr': mctr})

    entities = _entities(bonds)
    factors = _factors(data, risks, basis_key, var)
    summary = _summary(bonds, risks, has_pf, has_bm, risk_basis)

    result = {
        'summary': summary, 'bonds': bonds.to_dict('records'),
        'entities': entities, 'factors': factors,
        'types': _types(factors), 'basis': risk_basis,
        'has_portfolio': bool(has_pf), 'has_benchmark': bool(has_bm),
        'unresolved': unresolved, 'date': data.business_date}
    internals = {'ids': ids, 'exposures': exposures, 'spec': spec, 'pv': pv,
                 'cov': data.cov, 'bonds': bonds, 'risks': risks,
                 'basis_key': basis_key}

    return FiAnalysis(result, internals)


def _entities(bonds):
    """Returns list of dicts, one per risk entity, with the contributions of
        its bonds added up; specific risk only exists at this level"""

    rows = []
    for entity, part in bonds.groupby('entity', sort=False):
        weight = (part['pf'].abs() + part['bm'].abs()).to_numpy()

        def avg(column):
            values = part[column].to_numpy(dtype=float)
            ok = np.isfinite(values) & (weight > 0)
            return float((values[ok] * weight[ok]).sum() / weight[ok].sum()) \
                if ok.any() else None

        def common(column):
            found = part[column].dropna()
            return found.mode().iat[0] if len(found) else None

        rows.append({
            'entity': entity, 'bonds': len(part),
            'currency': common('currency'), 'sector': common('sector'),
            'rating': common('rating'),
            'pf': part['pf'].sum(), 'bm': part['bm'].sum(),
            'act': part['act'].sum(),
            'pct_total_var': part['pct_total_var'].sum(),
            'pct_factor_var': part['pct_factor_var'].sum(),
            'pct_specific_var': part['pct_specific_var'].sum(),
            'specific_vol': _vol(part['spec_var'].sum()),
            'oad': avg('oad'), 'oasd': avg('oasd'), 'oas': avg('oas')})

    return sorted(rows, key=lambda r: -abs(r['pct_specific_var'] or 0))


def _factors(data, risks, basis_key, var):
    """Returns list of dicts of the factors the book is exposed to"""

    x = {k: risks[k]['x'] for k in risks}
    fx = risks[basis_key]['fx']
    rows = []
    for j in np.flatnonzero((np.abs(x['pf']) + np.abs(x['bm'])) > 1e-12):
        rows.append({
            'factor': data.names[j],
            'name': data.factors.at[j, 'RISK_FACTOR_NAME'],
            'type': data.types[j], 'family': FAMILIES.get(data.types[j]),
            'exp_pf': x['pf'][j], 'exp_bm': x['bm'][j],
            'exp_act': x['act'][j],
            'vol': math.sqrt(max(data.cov[j, j], 0.0)) * 100,
            'pct_var': x[basis_key][j] * fx[j] / var})

    return rows


def _types(factors):
    """Returns list of dicts, the factors added up by factor type"""

    out = {}
    for f in factors:
        t = out.setdefault(f['type'], {
            'type': f['type'], 'label': TYPE_LABELS.get(f['type'], f['type']),
            'family': f['family'], 'factors': 0, 'pct_var': 0.0})
        t['factors'] += 1
        t['pct_var'] += f['pct_var']

    order = {t: i for i, t in enumerate(TYPE_ORDER)}
    return sorted(out.values(), key=lambda t: order.get(t['type'], 99))


def _summary(bonds, risks, has_pf, has_bm, basis):
    """Returns dict of the figures of the summary panel"""

    def stats(column):
        w = bonds[column].to_numpy()
        out = {'weight': float(w.sum())}
        for key in ('oad', 'oasd', 'dts'):
            v = bonds[key].to_numpy(dtype=float)
            out[key] = float(np.nansum(w * np.where(np.isfinite(v), v, 0)))
        for key in ('oas', 'ytm'):
            v = bonds[key].to_numpy(dtype=float)
            ok = np.isfinite(v)
            out[key] = float((w[ok] * v[ok]).sum() / w[ok].sum()) \
                if ok.any() and abs(w[ok].sum()) > 1e-12 else None
        out['positions'] = int((np.abs(w) > 1e-12).sum())
        out['entities'] = int(bonds.loc[np.abs(w) > 1e-12,
                                        'entity'].nunique())
        return out

    def risk_figures(r):
        var = r['var']
        return {'vol': _vol(var), 'factor_vol': _vol(r['factor_var']),
                'specific_vol': _vol(r['specific_var']),
                'pct_factor': r['factor_var'] / var if var > 0 else None,
                'pct_specific': r['specific_var'] / var if var > 0 else None}

    return {'basis': basis,
            'pf': {**stats('pf'), **risk_figures(risks['pf'])},
            'bm': {**stats('bm'), **risk_figures(risks['bm'])},
            'act': {**stats('act'), **risk_figures(risks['act'])}}


# ---- correlation of the risk entities

def correlation(analysis, limit=MAX_CORRELATION):
    """
    Returns dict of the predicted correlation and covariance of the risk
        entities with the largest active weight (or portfolio weight when
        there is no benchmark). The return of an entity is that of its bonds
        held in proportion to the book's weights; it has a factor part and
        the specific risk of those bonds

    :param analysis: FiAnalysis
    :param limit: most entities shown
    """

    it = analysis.internals
    bonds, data = it['bonds'], analysis.data
    ids, exposures, pv, cov = it['ids'], it['exposures'], it['pv'], it['cov']

    weight = (bonds['pf'].abs() + bonds['bm'].abs()).to_numpy()
    has_bm = data['has_benchmark'] and data['has_portfolio']
    own = 'act' if has_bm else 'pf'
    size = bonds[own].abs().groupby(bonds['entity']).sum().sort_values(
        ascending=False).head(limit)
    names = list(size.index)
    position = {n: [] for n in names}
    for r, e in enumerate(bonds['entity']):
        if e in position:
            position[e].append(r)

    x = np.zeros((len(names), exposures.shape[1]))
    spec_var = np.zeros(len(names))
    for k, name in enumerate(names):
        members = np.array(position[name])
        c = weight[members]
        if c.sum() <= 0:
            continue
        n = np.zeros(len(ids))
        n[members] = c / c.sum() / pv[members]
        x[k] = exposures.T @ n
        spec_var[k] = n @ _spec_product(it['spec'], n)

    covariance = x @ cov @ x.T + np.diag(spec_var)
    sd = np.sqrt(np.maximum(np.diag(covariance), 1e-300))
    corr = covariance / np.outer(sd, sd)
    held = bonds[own].groupby(bonds['entity']).sum()
    if has_bm:
        sides = ['Overweight' if held[n] >= 0 else 'Underweight'
                 for n in names]
    else:
        sides = ['Long' if held[n] >= 0 else 'Short' for n in names]

    return {'labels': names, 'sides': sides, 'matrix': np.round(corr, 3),
            'cov': covariance * PERCENT_SQUARED, 'risk': sd * 100,
            'shown': len(names), 'total': int(bonds['entity'].nunique())}


def factor_matrix(names, types, cov):
    """
    Returns dict of a factor covariance for the screen: names, types and the
        annualized covariance in percent squared, as base 64 of float32 to
        keep a few hundred factors light

    :param names: factor names
    :param types: factor group of each name
    :param cov: array of the covariance, annualized percent squared
    """

    values = np.asarray(cov, dtype='<f4')

    return {'names': list(names), 'types': list(types), 'n': len(names),
            'cov': base64.b64encode(values.tobytes()).decode('ascii')}


# ---- duration tables

def _bucket(value):
    """Returns the 1 year bucket of a duration: -1 below zero, 0 to 30. A
        floating rate bond's duration can be a hair below zero, that is 0"""

    if value is None or not math.isfinite(value):
        return None
    if value < -0.1:
        return -1
    return min(max(int(value), 0), MAX_DURATION_BUCKET)


def duration_tables(analysis):
    """
    Returns dict of tables of the contribution of each currency and duration
        bucket (1 year steps) to the duration of the portfolio and the
        benchmark, for the option adjusted duration and the option adjusted
        spread duration, plus a table of the match by currency

    :param analysis: FiAnalysis
    """

    bonds = analysis.internals['bonds']
    currencies = bonds.assign(size=bonds['pf'].abs() + bonds['bm'].abs()
                              ).groupby('currency')['size'].sum()
    order = list(currencies.sort_values(ascending=False).index)

    out = {'currencies': order, 'measures': {}}
    for measure in ('oad', 'oasd'):
        values = bonds[measure].to_numpy(dtype=float)
        bucket = np.array([_bucket(v) for v in values], dtype=object)
        used = sorted({b for b in bucket if b is not None})
        low = -1 if -1 in used else 0
        high = max(max(used, default=0), 9)
        labels = list(range(low, high + 1))

        def table(weights, contribution):
            grid = np.zeros((len(order), len(labels)))
            row = {c: r for r, c in enumerate(order)}
            for c, b, w, v in zip(bonds['currency'], bucket, weights, values):
                if b is None or c not in row:
                    continue
                grid[row[c], b - low] += w * (v if contribution else 1.0)
            return np.round(grid, 6)

        out['measures'][measure] = {
            'buckets': ['<0' if b == -1 else ('%d+' % b
                                              if b == MAX_DURATION_BUCKET
                                              else '%d-%d' % (b, b + 1))
                        for b in labels],
            'pf': table(bonds['pf'], True), 'bm': table(bonds['bm'], True),
            'wpf': table(bonds['pf'], False),
            'wbm': table(bonds['bm'], False)}

    rows = []
    for c in order:
        part = bonds[bonds['currency'] == c]
        row = {'currency': c, 'pf': part['pf'].sum(), 'bm': part['bm'].sum()}
        for measure in ('oad', 'oasd'):
            v = part[measure].fillna(0)
            row[measure + '_pf'] = float((part['pf'] * v).sum())
            row[measure + '_bm'] = float((part['bm'] * v).sum())
        rows.append(row)
    out['by_currency'] = rows
    out['has_benchmark'] = analysis.data['has_benchmark']

    return out


# ---- a demo book

def demo_holdings(data, seed=7, size=1000e6):
    """
    Returns list of holdings (dicts as positions_frame takes) of a sample
        portfolio and benchmark built from the bonds of the model: a
        benchmark of the largest bonds of nine currencies, and a portfolio
        that holds about 40% of them with tilts, plus some others

    :param data: FiData
    :param seed: seed of the random tilts, so the demo is repeatable
    :param size: market value of each book
    """

    rng = np.random.RandomState(seed)
    u = data.universe
    today = pd.Timestamp(data.business_date)
    ok = (u['ASSET_CATEGORY'].isin(BOND_CATEGORIES)
          & u['AMOUNT'].gt(0) & u['PV_LOCAL'].gt(0.2) & u['OAD'].notna()
          & u['OASD'].notna() & u['AX_RATING'].notna()
          & u['RISK_ENTITY_NAME'].notna()
          & (u['MATURITY_DATE'] > today + pd.Timedelta(days=200)))
    pool = u[ok].copy()
    pool['VALUE'] = pool['AMOUNT'] * pool['PV_LOCAL']
    government = pool['RISK_ENTITY_NAME'].str.contains('(GOVERNMENT)',
                                                       regex=False)

    bench, others = {}, []
    for currency, (share, count) in DEMO_CURRENCIES.items():
        part = pool[pool['CURRENCY'] == currency]
        govt = part[government.reindex(part.index)].nlargest(
            max(3, count // 4), 'VALUE')
        credit = part[~government.reindex(part.index)]
        # credit: the largest entities, up to three bonds of each
        entities = credit.groupby('RISK_ENTITY_NAME')['VALUE'].sum(
        ).nlargest(max(5, count // 3)).index
        chosen = credit[credit['RISK_ENTITY_NAME'].isin(entities)]
        picked = chosen.sort_values('VALUE', ascending=False).groupby(
            'RISK_ENTITY_NAME').head(3)
        others += list(chosen.drop(picked.index).nlargest(
            100, 'VALUE')['INSTRUMENT_ID'])
        for group, part_share in ((govt, 0.4), (picked, 0.6)):
            size_of = np.sqrt(group['VALUE'])
            for i, v in zip(group['INSTRUMENT_ID'], size_of):
                bench[i] = share * part_share * v / size_of.sum()

    held = [i for i in bench if rng.rand() < 0.45]
    tilt = {i: bench[i] * math.exp(rng.normal(0.3, 0.9)) for i in held}
    for i in rng.choice(others, size=min(15, len(others)), replace=False):
        tilt[i] = float(np.mean(list(bench.values()))) * rng.uniform(0.5, 2)
    total = sum(tilt.values())

    rows = []
    for i in sorted(set(bench) | set(tilt)):
        rows.append({'instrument_id': i, 'isin': u.at[i, 'ISIN'],
                     'value': tilt.get(i, 0.0) / total * size,
                     'bench': bench.get(i, 0.0) * size})

    return rows
