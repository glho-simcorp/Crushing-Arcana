"""
Analytics behind the terminal: a portfolio's risk, factor and position
breakdown, its history and stress tests, all from Axioma equity risk model
data.

The risk calculation is axsf_analytics' own. Model data (covariance, the
universe of securities, exposures) is fetched once per model and date and
kept in the session cache, so a new portfolio only fetches the exposures of
securities it has not held before, and asking for the same portfolio again
costs nothing.

Weights are fractions of a base: the book's gross value ('gross', every risk
is then a percent of gross) or an AUM given by the user ('aum'). Risks and
volatilities are annualized percent, as in the model.
"""

import datetime as dt
import math
import os
import sys
import threading

import numpy as np
import pandas as pd

sys.dont_write_bytecode = True

WORKSPACE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# the library of Jordan Francis' project, imported read only
sys.path[:0] = [path for path in (
    os.path.join(WORKSPACE, 'ax_risk_analytics-main', 'src'),)
    if path not in sys.path]

from axsf_analytics import axsf_analytics as axsf  # noqa: E402

from cache import SessionCache  # noqa: E402
from scenarios import SCENARIOS  # noqa: E402
import fi  # noqa: E402

TRADING_DAYS = 252
# one sided 95% normal quantile, for the parametric value at risk
Z_95 = 1.6449

TYPE_ORDER = ['MARKET', 'STYLE', 'INDUSTRY', 'COUNTRY', 'CURRENCY', 'LOCAL',
              'REGIONAL', 'MACRO', 'STATISTICAL']
TYPE_LABELS = {'MARKET': 'Market', 'STYLE': 'Style', 'INDUSTRY': 'Industry',
               'COUNTRY': 'Country', 'CURRENCY': 'Currency',
               'LOCAL': 'Local', 'REGIONAL': 'Regional', 'MACRO': 'Macro',
               'STATISTICAL': 'Statistical'}

# market cap buckets in USD, largest first
CAP_BUCKETS = [(200e9, 'Mega (>$200B)'), (10e9, 'Large ($10-200B)'),
               (2e9, 'Mid ($2-10B)'), (0.3e9, 'Small ($0.3-2B)'),
               (0, 'Micro (<$0.3B)')]

# most positions kept for the history views, which read exposures for every
#     date, and most shown in the correlation view
MAX_HISTORY_POSITIONS = 150
MAX_CORRELATION = 40


class ModelData:
    """
    Everything fetched for a model and date: the factor covariance, the
        universe of securities, issuer specific covariance, and the
        exposures of the securities asked for so far
    """

    def __init__(self, source, model, business_date):
        """
        :param source: SnowflakeSource, or anything with its methods
        :param model: Snowflake model name, e.g. AXUS51-MH
        :param business_date: ISO date string
        """

        self.source = source
        self.model = model
        self.business_date = business_date

        frames = source.static(model, business_date)
        self.cov = frames['cov']
        self.off_diag = frames['off_diag']

        types = frames['factor_types'].sort_values('ORDINAL')
        self.factor_type = dict(zip(types['ATTRIBUTE_NAME'],
                                    types['ATTRIBUTE_TYPE']))
        self.factor_names = self._order_factors(
            list(self.cov['FACTOR_NAME'].unique()), types)

        self.sector_of_industry = self._sectors(frames['hierarchy'])

        universe = frames['universe'].drop_duplicates('AXIOMAID')
        universe = universe.set_index('AXIOMAID', drop=False)
        universe['MCAP_USD'] = (universe['MARKET_CAP']
                                * universe['EXCHANGE_RATE'])
        universe['PRICE_USD'] = universe['PRICE'] * universe['EXCHANGE_RATE']
        self.universe = universe
        self._by_ticker = {ticker: part for ticker, part
                           in universe.groupby(universe['TICKER'].str.upper())}

        self._exp = pd.DataFrame({'AXIOMAID': pd.Series(dtype=str),
                                  'KEY': pd.Series(dtype=str),
                                  'VALUE': pd.Series(dtype=float)})
        self._fetched = set()
        self._lock = threading.Lock()

    def _order_factors(self, names, types):
        """Returns factor names by type, then as the model lists them"""

        rank = {t: i for i, t in enumerate(TYPE_ORDER)}
        position = {name: i for i, name in enumerate(types['ATTRIBUTE_NAME'])}
        return sorted(names, key=lambda n: (
            rank.get(self.factor_type.get(n), 99), position.get(n, 1e9), n))

    @staticmethod
    def _sectors(hierarchy):
        """Returns dict of industry -> (industry group, sector), title case"""

        parent = dict(zip(hierarchy['FACTOR_NAME'], hierarchy['PARENT']))
        level = dict(zip(hierarchy['FACTOR_NAME'], hierarchy['LEVEL']))

        def clean(name):
            if not isinstance(name, str):
                return 'n/a'
            for suffix in ('-G', '-S'):
                if name.endswith(suffix):
                    name = name[:-2]
            return name.title()

        out = {}
        for name, lvl in level.items():
            if lvl == 'INDUSTRIES':
                group = parent.get(name)
                out[name] = (clean(group), clean(parent.get(group)))

        return out

    def resolve(self, tickers, country='US'):
        """
        Returns dict of ticker -> Axioma ID, or None where no security has
            the ticker. A ticker with several listings gets one in the
            country asked for if there is one, then the primary listing of
            the model's estimation universe, then the largest by market cap

        :param tickers: list of tickers
        :param country: ISO country of the preferred listing
        """

        out = {}
        for ticker in tickers:
            part = self._by_ticker.get(str(ticker).strip().upper())
            if part is None or part.empty:
                out[ticker] = None
                continue

            local = part[part['COUNTRY'] == country]
            part = local if not local.empty else part
            rank = part.assign(
                eu=(part['ESTIMATION_UNIVERSE'] == '*').astype(int),
                cap=part['MCAP_USD'].fillna(0))
            out[ticker] = rank.sort_values(['eu', 'cap'],
                                           ascending=False).index[0]

        return out

    def search(self, text, limit=12):
        """
        Returns list of dicts of the securities whose ticker starts with, or
            whose name contains, the text, primary listings first

        :param text: text typed so far
        :param limit: most results
        """

        text = text.strip().upper()
        if not text:
            return []

        uni = self.universe
        hit = (uni['TICKER'].fillna('').str.upper().str.startswith(text)
               | uni['COMPANY_NAME'].fillna('').str.upper().str.contains(
                   text, regex=False))
        found = uni[hit].assign(
            exact=(uni[hit]['TICKER'].str.upper() == text).astype(int),
            eu=(uni[hit]['ESTIMATION_UNIVERSE'] == '*').astype(int),
            cap=uni[hit]['MCAP_USD'].fillna(0))
        found = found.sort_values(['exact', 'eu', 'cap'],
                                  ascending=False).head(limit)

        return [{'axiomaid': r.AXIOMAID, 'ticker': r.TICKER,
                 'name': r.COMPANY_NAME, 'country': r.COUNTRY,
                 'exchange': r.EXCHANGE} for r in found.itertuples()]

    def ensure(self, ids):
        """
        Fetches the exposures of the securities not fetched before

        :param ids: list of Axioma IDs
        """

        with self._lock:
            missing = [i for i in ids if i not in self._fetched]
            if missing:
                fetched = self.source.exposures(self.model,
                                                self.business_date, missing)
                fetched = fetched.astype({'VALUE': float})
                self._exp = pd.concat([self._exp, fetched],
                                      ignore_index=True)
                self._fetched.update(missing)

    def exposures(self, ids):
        """Returns the long exposures of securities fetched before"""

        keep = set(ids)
        with self._lock:
            return self._exp[self._exp['AXIOMAID'].isin(keep)]

    def usable(self, ids):
        """
        Returns the Axioma IDs that have a specific risk in the universe and
            an exposure, after fetching exposures, without cash

        :param ids: list of Axioma IDs
        """

        known = [i for i in ids if i in self.universe.index
                 and not i.startswith('CSH_')
                 and not math.isnan(self.universe.at[i, 'SPECIFIC_RISK'])]
        self.ensure(known)
        has_exposure = set(self.exposures(known)['AXIOMAID'])

        return [i for i in known if i in has_exposure]


class Analysis:
    """A portfolio's analysis: data for the screen and the intermediates"""

    def __init__(self, data, internals):
        self.data = data
        self.internals = internals


def clean(value):
    """
    Returns value with numpy types as Python ones and NaN and infinity as
        None, so it can be written as JSON

    :param value: number, string, list, tuple or dict, nested
    """

    if isinstance(value, dict):
        return {str(k): clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    if isinstance(value, (np.ndarray, pd.Series)):
        return clean(value.tolist())
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        return None if not math.isfinite(value) else float(value)
    if value is pd.NaT:
        return None
    if isinstance(value, pd.Timestamp):
        return value.date().isoformat()
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()[:10]

    return value


def positions_frame(model_data, raw, country='US'):
    """
    Returns (positions, unresolved): a DataFrame of AXIOMAID, VALUE (the net
        invested, USD, negative for a short) and LABEL for the usable
        holdings, and the list of what could not be used with a reason

    :param model_data: ModelData
    :param raw: list of dicts with 'ticker' or 'axiomaid' and either
                    'value' (USD) or 'quantity' (shares, priced with the
                    model's price); the same security more than once is
                    added up
    :param country: preferred listing country for tickers
    """

    tickers = [r['ticker'] for r in raw
               if not r.get('axiomaid') and r.get('ticker')]
    resolved = model_data.resolve(tickers, country)

    rows, unresolved = [], []
    for r in raw:
        axiomaid = r.get('axiomaid') or resolved.get(r.get('ticker'))
        value = r.get('value')
        label = r.get('ticker') or axiomaid
        quantity = r.get('quantity')
        if (value is None and quantity is not None
                and axiomaid in model_data.universe.index):
            # a quantity is priced with the model's price, in USD
            value = quantity * model_data.universe.at[axiomaid, 'PRICE_USD']
        if not axiomaid:
            unresolved.append({'name': label, 'reason': 'ticker not found'})
        elif value is None or not math.isfinite(float(value)):
            unresolved.append({'name': label, 'reason': 'no value'})
        else:
            rows.append((axiomaid, float(value)))

    frame = pd.DataFrame(rows, columns=['AXIOMAID', 'VALUE'])
    frame = frame.groupby('AXIOMAID', as_index=False,
                          sort=False)['VALUE'].sum()

    usable = set(model_data.usable(list(frame['AXIOMAID'])))
    for axiomaid in frame.loc[~frame['AXIOMAID'].isin(usable), 'AXIOMAID']:
        name = (model_data.universe.at[axiomaid, 'TICKER']
                if axiomaid in model_data.universe.index else axiomaid)
        unresolved.append({'name': name,
                           'reason': 'not in the model on this date'})

    frame = frame[frame['AXIOMAID'].isin(usable)].reset_index(drop=True)
    frame['LABEL'] = [model_data.universe.at[i, 'TICKER']
                      for i in frame['AXIOMAID']]

    return frame, unresolved


def _cap_bucket(cap):
    if cap is None or not math.isfinite(cap):
        return 'n/a'
    for floor, label in CAP_BUCKETS:
        if cap >= floor:
            return label
    return 'n/a'


def analyze(model_data, positions, basis='gross', aum=None):
    """
    Returns Analysis of a portfolio. data holds the summary, the positions
        and the factors for the screen

    :param model_data: ModelData
    :param positions: DataFrame from positions_frame
    :param basis: 'gross' to measure against the book's gross value, 'aum'
                    to measure against the aum argument
    :param aum: assets under management in USD, for basis 'aum'
    """

    values = positions.set_index('AXIOMAID')['VALUE']
    gross = float(values.abs().sum())
    if gross == 0:
        raise ValueError('the portfolio has no value')

    base = float(aum) if basis == 'aum' and aum else gross
    weights = values / base
    ids = list(weights.index)

    uni = model_data.universe
    rsk = uni.loc[ids, ['AXIOMAID', 'SPECIFIC_RISK']].reset_index(drop=True)
    exp = model_data.exposures(ids)
    pairs = model_data.off_diag
    pairs = pairs[pairs['AXIOMAID1'].isin(ids) & pairs['AXIOMAID2'].isin(ids)]

    comp = axsf._get_risk_components(weights.to_frame('Weight'), exp,
                                     model_data.cov, rsk, pairs, ids)

    total_var, factor_var = comp['total_var'], comp['factor_var']
    spec_var, total_std = comp['spec_var'], comp['total_std']
    fcw, scw = comp['factor_cov_x_wgt'], comp['spec_cov_x_wgt']
    w = comp['weights'].reindex(fcw.index)

    asset_factor = w * fcw / total_var
    asset_idio = w * scw / total_var
    asset_total = asset_factor + asset_idio

    cov = comp['cov']
    factor_vol = pd.Series(np.sqrt(np.diag(cov.to_numpy())),
                           index=cov.columns)
    loading = comp['port_exp']
    factor_contrib = loading * comp['factor_cov_x_exp']

    # ---- positions
    industries = _industries(model_data, exp)
    rows = []
    for axiomaid in ids:
        u = uni.loc[axiomaid]
        value = float(values[axiomaid])
        industry = industries.get(axiomaid, 'n/a')
        group, sector = model_data.sector_of_industry.get(
            industry, ('n/a', 'n/a'))
        beta = u['BETA'] if pd.notna(u['BETA']) else None
        rows.append({
            'axiomaid': axiomaid, 'ticker': u['TICKER'],
            'name': u['COMPANY_NAME'], 'country': u['COUNTRY'],
            'exchange': u['EXCHANGE'],
            'asset_class': str(u['ASSET_CLASS']).replace('-C', ''),
            'sector': sector, 'industry_group': group,
            'industry': industry.title(),
            'market_cap': _cap_bucket(u['MCAP_USD']),
            'side': 'Long' if value > 0 else 'Short',
            'value': value, 'pct_gross': value / gross,
            'pct_base': value / base,
            'pct_total_var': float(asset_total[axiomaid]),
            'pct_idio_var': float(asset_idio[axiomaid]),
            'pct_factor_var': float(asset_factor[axiomaid]),
            'specific_risk': float(u['SPECIFIC_RISK']),
            'total_risk': float(u['TOTAL_RISK']),
            'beta': beta, 'day_return': u['V1_DAY_RETURN'],
            'price': u['PRICE_USD'],
            'mctr': float((fcw[axiomaid] + scw[axiomaid]) / total_std)})

    # ---- factors
    factors = []
    for name in cov.columns.intersection(model_data.factor_names).tolist():
        kind = model_data.factor_type.get(name, 'OTHER')
        factors.append({
            'name': name, 'type': kind,
            'group': TYPE_LABELS.get(kind, kind.title()),
            'loading': float(loading[name]),
            'exposure': float(loading[name]) * base,
            'pct_book_var': float(factor_contrib[name] / total_var),
            'pct_factor_var': float(factor_contrib[name] / factor_var)
            if factor_var else None,
            'vol': float(factor_vol[name])})
    order = {n: i for i, n in enumerate(model_data.factor_names)}
    factors.sort(key=lambda f: order.get(f['name'], 1e9))

    by_type = {}
    for f in factors:
        by_type[f['type']] = by_type.get(f['type'], 0) + f['pct_book_var']
    industry_var = by_type.get('INDUSTRY', 0)

    # ---- summary
    longs = values[values > 0]
    shorts = values[values < 0]
    beta_i = uni.loc[ids, 'BETA'].fillna(0)
    beta_value = values * beta_i
    vol_pct = float(total_std)

    def effective(v):
        v = v.abs()
        return float(v.sum() ** 2 / (v ** 2).sum()) if len(v) else 0.0

    def top10(series):
        return float(series.sort_values(ascending=False).head(10).sum())

    summary = {
        'gross': gross, 'net': float(values.sum()),
        'long': float(longs.sum()), 'short': float(shorts.sum()),
        'base': base, 'basis': 'aum' if base != gross else 'gross',
        'positions': len(ids), 'long_positions': int(len(longs)),
        'short_positions': int(len(shorts)),
        'effective_positions': effective(values),
        'effective_long': effective(longs),
        'effective_short': effective(shorts),
        'pct_idio': float(spec_var / total_var),
        'pct_idio_industry': float((spec_var / total_var) + industry_var),
        'pct_factor': float(factor_var / total_var),
        'beta': float(beta_value.sum() / base),
        'beta_value': float(beta_value.sum()),
        'beta_long': float(beta_value[longs.index].sum() / longs.sum())
        if len(longs) else None,
        'beta_long_value': float(beta_value[longs.index].sum()),
        'beta_short': float(beta_value[shorts.index].sum() / -shorts.sum())
        if len(shorts) else None,
        'beta_short_value': float(beta_value[shorts.index].sum()),
        'beta_coverage': float(uni.loc[ids, 'BETA'].notna().mean()),
        'vol': vol_pct, 'vol_value': vol_pct / 100 * base,
        'vol_daily': vol_pct / math.sqrt(TRADING_DAYS),
        'vol_daily_value': vol_pct / 100 * base / math.sqrt(TRADING_DAYS),
        'var95': Z_95 * vol_pct, 'var95_value': Z_95 * vol_pct / 100 * base,
        'var95_daily': Z_95 * vol_pct / math.sqrt(TRADING_DAYS),
        'var95_daily_value': Z_95 * vol_pct / 100 * base
        / math.sqrt(TRADING_DAYS),
        'factor_risk': math.sqrt(max(factor_var, 0)),
        'specific_risk': math.sqrt(max(spec_var, 0)),
        'top10_total_var': top10(asset_total),
        'top10_idio_var': top10(asset_idio) / (spec_var / total_var)
        if spec_var else None,
        'by_type': {TYPE_LABELS.get(k, k.title()): v
                    for k, v in by_type.items()}}

    data = {'summary': summary, 'positions': rows, 'factors': factors}

    return Analysis(clean(data), {'comp': comp, 'weights': weights,
                                  'base': base, 'gross': gross,
                                  'positions': positions, 'rows': rows,
                                  'rsk': rsk, 'pairs': pairs, 'exp': exp})


def _industries(model_data, exp):
    """Returns dict of Axioma ID -> industry, the industry factor loaded"""

    names = {n for n, t in model_data.factor_type.items()
             if t == 'INDUSTRY'}
    found = exp[exp['KEY'].isin(names)].sort_values('VALUE')
    found = found.drop_duplicates('AXIOMAID', keep='last')

    return dict(zip(found['AXIOMAID'], found['KEY']))


def correlation(model_data, analysis, limit=MAX_CORRELATION):
    """
    Returns dict of the pairwise correlations of the largest positions:
        tickers, side (long or short) and a matrix, ordered long then short

    :param model_data: ModelData
    :param analysis: Analysis of the portfolio
    :param limit: most positions shown
    """

    inner = analysis.internals
    rows = sorted(analysis.internals['rows'],
                  key=lambda r: -abs(r['value']))[:limit]
    rows.sort(key=lambda r: (r['side'] != 'Long', -abs(r['value'])))
    ids = [r['axiomaid'] for r in rows]

    corr, risk = axsf.get_asset_correlation_matrix(
        inner['exp'], model_data.cov, inner['rsk'], inner['pairs'], ids)
    matrix = corr.loc[ids, ids].to_numpy()
    vol = np.asarray(risk.loc[ids] if hasattr(risk, 'loc') else risk,
                     dtype=float).reshape(-1)

    return clean({'tickers': [r['ticker'] for r in rows],
                  'sides': [r['side'] for r in rows],
                  'matrix': np.round(matrix, 3),
                  # annualized percent squared, from the correlation and the
                  #     total risk of each asset
                  'cov': matrix * np.outer(vol, vol), 'risk': vol,
                  'shown': len(rows), 'total': len(inner['rows'])})


def factor_matrix(model_data):
    """
    Returns dict of the model's factor covariance for the screen (see
        fi.factor_matrix), annualized percent squared, factors by type

    :param model_data: ModelData
    """

    import fi

    names = model_data.factor_names
    index = {n: i for i, n in enumerate(names)}
    matrix = np.zeros((len(names), len(names)))
    cov = model_data.cov
    rows = cov['FACTOR_NAME'].map(index)
    cols = cov['KEY'].map(index)
    ok = rows.notna() & cols.notna()
    matrix[rows[ok].astype(int), cols[ok].astype(int)] = cov.loc[ok, 'VALUE']
    types = [TYPE_LABELS.get(model_data.factor_type.get(n), 'Other')
             for n in names]

    return fi.factor_matrix(names, types, (matrix + matrix.T) / 2)


# ---- history

def factor_return_history(model_data, cache, windows):
    """
    Returns DataFrame of daily factor returns in percent, dates by factors,
        for the windows, fetching only what is not cached

    :param model_data: ModelData
    :param cache: SessionCache
    :param windows: list of (first date, last date) ISO strings
    """

    model, source = model_data.model, model_data.source
    keys = {w: ('factor_returns', model, w) for w in windows}
    missing = [w for w in windows if cache.peek('history', keys[w]) is None]
    if missing:
        # one query for every window not held yet
        fetched = source.factor_returns(model, missing)
        for first, last in missing:
            inside = fetched[(fetched['BUSINESS_DATE'] >= first)
                             & (fetched['BUSINESS_DATE'] <= last)]
            cache.put('history', keys[(first, last)], inside)

    frames = []
    for window in windows:
        frame = cache.peek('history', keys[window])
        if frame is None:
            frame = source.factor_returns(model, [window])
        frames.append(frame)

    long = pd.concat(frames, ignore_index=True)
    long = long.drop_duplicates(['BUSINESS_DATE', 'FACTOR_NAME'])

    return long.pivot(index='BUSINESS_DATE', columns='FACTOR_NAME',
                      values='RETURN').sort_index()


def stress_test(model_data, cache, analysis, scenarios=None):
    """
    Returns list of dicts, one per scenario, with the portfolio's return in
        percent of the base, and its parts by factor type. The return is
        loading times the compounded factor return, so the specific return
        is not in it

    :param model_data: ModelData
    :param cache: SessionCache
    :param analysis: Analysis of the portfolio
    :param scenarios: list of (name, first date, last date), default the
                    historical ones
    """

    scenarios = scenarios or SCENARIOS
    returns = factor_return_history(model_data, cache,
                                    [(s[1], s[2]) for s in scenarios])
    loading = analysis.internals['comp']['port_exp']
    kinds = pd.Series({n: model_data.factor_type.get(n, 'OTHER')
                       for n in loading.index})

    out = []
    for name, start, end in scenarios:
        window = returns.loc[start:end]
        row = {'name': name, 'start': start, 'end': end}
        if window.empty:
            row['return'] = None
            out.append(row)
            continue

        cumulative = (1 + window / 100).prod() - 1
        part = (loading * cumulative.reindex(loading.index).fillna(0)) * 100
        row['return'] = float(part.sum())
        for kind, label in TYPE_LABELS.items():
            if (kinds == kind).any():
                row[label.lower()] = float(part[kinds == kind].sum())
        out.append(row)

    return clean(out)


def scenario_assets(model_data, cache, analysis, start, end):
    """
    Returns list of dicts of each position's contribution to a scenario's
        return, in percent of the base and in USD

    :param model_data: ModelData
    :param cache: SessionCache
    :param analysis: Analysis of the portfolio
    :param start: first date, ISO string
    :param end: last date, ISO string
    """

    returns = factor_return_history(model_data, cache, [(start, end)])
    window = returns.loc[start:end]
    comp = analysis.internals['comp']
    cumulative = ((1 + window / 100).prod() - 1).reindex(
        comp['exp'].columns).fillna(0)

    contribution = comp['exp'].mul(cumulative, axis=1).sum(axis=1)
    contribution = contribution * comp['weights'].reindex(
        contribution.index) * 100
    base = analysis.internals['base']

    rows = {r['axiomaid']: r for r in analysis.internals['rows']}
    return clean([{'ticker': rows[i]['ticker'], 'name': rows[i]['name'],
                   'value': rows[i]['value'],
                   'return': float(contribution[i] / rows[i]['pct_base']
                                   / 100) * 100
                   if rows[i]['pct_base'] else None,
                   'contribution': float(contribution[i]),
                   'pnl': float(contribution[i]) / 100 * base}
                  for i in contribution.index])


def performance(model_data, cache, analysis, start, end, group_by=None):
    """
    Returns dict of daily cumulative returns of the portfolio held at its
        current weights, in percent of the base, split into the return the
        factors explain, by factor and type, and the specific return. A
        security's total return is its exposures times the day's factor
        returns plus its specific return

    :param model_data: ModelData
    :param cache: SessionCache
    :param analysis: Analysis of the portfolio
    :param start: first date, ISO string
    :param end: last date, ISO string
    :param group_by: position field to also return cumulative returns by,
                    e.g. 'sector'
    """

    inner = analysis.internals
    weights = inner['weights']
    rows = {r['axiomaid']: r for r in inner['rows']}

    truncated = len(weights) > MAX_HISTORY_POSITIONS
    if truncated:
        weights = weights.reindex(
            weights.abs().sort_values(ascending=False)
            .head(MAX_HISTORY_POSITIONS).index)
    ids = list(weights.index)

    model, source = model_data.model, model_data.source
    factors = factor_return_history(model_data, cache, [(start, end)])
    key = ('asset_history', model, start, end, tuple(sorted(ids)))
    (exposures, assets), _ = cache.get('history', key, lambda: (
        source.exposures_range(model, ids, start, end),
        source.asset_returns(model, ids, start, end)))

    dates = factors.index
    exposures = exposures.assign(
        wx=exposures['VALUE'] * exposures['AXIOMAID'].map(weights))
    exposure = (exposures.groupby(['BUSINESS_DATE', 'KEY'])['wx'].sum()
                .unstack(fill_value=0)
                .reindex(index=dates, columns=factors.columns,
                         fill_value=0))
    factor_part = exposure * factors

    assets = assets.assign(w=assets['AXIOMAID'].map(weights))
    assets['total'] = assets['w'] * assets['V1_DAY_RETURN']
    assets['specific'] = assets['w'] * assets['SPECIFIC_RETURN']
    daily = assets.groupby('BUSINESS_DATE')[['total', 'specific']].sum()
    daily = daily.reindex(dates).fillna(0)

    series = {'Total Return': daily['total'],
              'Residual Return': daily['specific'],
              'Total Factor Return': factor_part.sum(axis=1)}
    kinds = pd.Series({n: model_data.factor_type.get(n, 'OTHER')
                       for n in factor_part.columns})
    for kind in TYPE_ORDER:
        if (kinds == kind).any():
            series['Total %s Return' % TYPE_LABELS[kind]] = factor_part.loc[
                :, kinds == kind].sum(axis=1)
    styles = kinds.isin(['STYLE', 'MARKET']).to_numpy()
    for name in factor_part.columns[styles]:
        series['%s Return' % name.title()] = factor_part[name]

    side = weights > 0
    for label, mask in (('Long', side), ('Short', ~side)):
        member = assets[assets['AXIOMAID'].isin(weights.index[mask])]
        series['%s Book' % label] = member.groupby('BUSINESS_DATE')[
            'total'].sum().reindex(dates).fillna(0)

    groups = {}
    if group_by:
        label = assets['AXIOMAID'].map(
            {i: rows[i][group_by] for i in ids if i in rows})
        for name, part in assets.groupby(label):
            groups[str(name)] = part.groupby('BUSINESS_DATE')['total'].sum(
            ).reindex(dates).fillna(0).cumsum().round(4)

    return clean({
        'dates': [d.date().isoformat() for d in dates],
        'series': {name: s.cumsum().round(4) for name, s in series.items()},
        'groups': groups, 'positions': len(ids),
        'truncated': len(inner['weights']) if truncated else None,
        'start': start, 'end': end})


def stock(model_data, cache, axiomaid, start, end):
    """
    Returns dict for one security: its description and risk, the factors it
        loads on, and its daily history of cumulative return and factor
        loadings

    :param model_data: ModelData
    :param cache: SessionCache
    :param axiomaid: Axioma ID
    :param start: first date of the history, ISO string
    :param end: last date of the history, ISO string
    """

    u = model_data.universe.loc[axiomaid]
    model_data.ensure([axiomaid])
    exp = model_data.exposures([axiomaid]).set_index('KEY')['VALUE']
    cov = model_data.cov.pivot(index='KEY', columns='FACTOR_NAME',
                               values='VALUE')
    vol = pd.Series(np.sqrt(np.diag(cov.to_numpy())), index=cov.columns)

    key = ('stock_history', model_data.model, axiomaid, start, end)
    (loadings, returns), _ = cache.get('history', key, lambda: (
        model_data.source.exposures_range(model_data.model, [axiomaid],
                                          start, end),
        model_data.source.asset_returns(model_data.model, [axiomaid],
                                        start, end)))

    wide = loadings.pivot(index='BUSINESS_DATE', columns='KEY',
                          values='VALUE').sort_index().fillna(0)
    returns = returns.set_index('BUSINESS_DATE').sort_index()

    factors = [{'name': n, 'group': TYPE_LABELS.get(
        model_data.factor_type.get(n, 'OTHER'), 'Other'),
        'loading': float(v), 'vol': float(vol.get(n, float('nan')))}
        for n, v in exp.items()]
    order = {n: i for i, n in enumerate(model_data.factor_names)}
    factors.sort(key=lambda f: order.get(f['name'], 1e9))

    return clean({
        'info': {'axiomaid': axiomaid, 'ticker': u['TICKER'],
                 'name': u['COMPANY_NAME'], 'country': u['COUNTRY'],
                 'exchange': u['EXCHANGE'], 'currency': u['CURRENCY'],
                 'asset_class': str(u['ASSET_CLASS']).replace('-C', ''),
                 'price': u['PRICE'], 'market_cap_usd': u['MCAP_USD'],
                 'adv_usd': u['V20_DAY_ADV'] * u['EXCHANGE_RATE'],
                 'day_return': u['V1_DAY_RETURN'],
                 'total_risk': u['TOTAL_RISK'],
                 'specific_risk': u['SPECIFIC_RISK'],
                 'factor_risk': math.sqrt(max(u['TOTAL_RISK'] ** 2
                                              - u['SPECIFIC_RISK'] ** 2, 0)),
                 'beta': u['BETA'], 'estimation': u['ESTIMATION_UNIVERSE']},
        'factors': factors,
        'dates': [d.date().isoformat() for d in returns.index],
        'cumulative_return': ((1 + returns['V1_DAY_RETURN'] / 100).cumprod()
                              - 1) * 100,
        'loadings': {name: wide[name] for name in wide.columns
                     if wide[name].abs().max() > 0},
        'loading_dates': [d.date().isoformat() for d in wide.index]})


def factor_research(model_data, cache, start, end):
    """
    Returns dict of the model's factors: returns over standard windows
        ending at the date of the model data, their annualized volatility
        from the covariance, and cumulative returns over a range

    :param model_data: ModelData
    :param cache: SessionCache
    :param start: first date of the cumulative returns, ISO string
    :param end: last date, ISO string
    """

    returns = factor_return_history(model_data, cache, [(start, end)])
    last = returns.index.max()
    cov = model_data.cov.pivot(index='KEY', columns='FACTOR_NAME',
                               values='VALUE')
    vol = pd.Series(np.sqrt(np.diag(cov.to_numpy())), index=cov.columns)

    def compound(frame):
        return ((1 + frame / 100).prod() - 1) * 100

    windows = {'1D': returns.tail(1),
               '1W': returns.tail(5), '1M': returns.tail(21),
               '3M': returns.tail(63),
               'YTD': returns[returns.index >= pd.Timestamp(last.year, 1, 1)],
               'Range': returns}
    table = pd.DataFrame({k: compound(v) for k, v in windows.items()})
    table['Vol'] = vol
    table['Type'] = pd.Series(model_data.factor_type)

    names = [n for n in model_data.factor_names if n in table.index]
    corr = cov.loc[names, names] / np.outer(vol[names], vol[names])

    return clean({
        'factors': [{'name': n, 'group': TYPE_LABELS.get(
            str(table.at[n, 'Type']), 'Other'), **{
                k: table.at[n, k] for k in list(windows) + ['Vol']}}
            for n in names],
        'dates': [d.date().isoformat() for d in returns.index],
        'cumulative': {n: ((1 + returns[n] / 100).cumprod() - 1) * 100
                       for n in names},
        'names': names, 'correlation': np.round(corr.to_numpy(), 3),
        'last': last})


class Engine:
    """The terminal's engine: a source of data and the session cache"""

    def __init__(self, source, cache=None):
        """
        :param source: SnowflakeSource, or anything with its methods
        :param cache: SessionCache, default a new one
        """

        self.source = source
        self.cache = cache or SessionCache()

    def models(self):
        """Returns list of dicts of the models and their latest date"""

        frame, info = self.cache.get('history', ('models',),
                                     self.source.models)
        out = clean([{'model': r.MODEL_NAME, 'family': r.FAMILY_MODEL_NAME,
                      'description': r.MODEL_DESCRIPTION,
                      'numeraire': r.NUMERAIRE, 'kind': 'equity',
                      'latest': r.LATEST_DATE}
                     for r in frame.itertuples()])

        # the fixed income model, when the source has it
        if hasattr(self.source, 'fi_latest'):
            try:
                latest, _ = self.cache.get('history', ('fi_latest',),
                                           self.source.fi_latest)
                out.append({'model': fi.FI_MODEL, 'family': 'AXGFIM',
                            'description':
                            'Axioma Global Fixed Income Model',
                            'numeraire': 'USD', 'kind': 'fi',
                            'latest': latest})
            except Exception as error:
                print('Fixed income model not available: %s' % error,
                      flush=True)

        return out

    def model_data(self, model, business_date):
        """Returns (ModelData, info) for a model and date, loading it once"""

        if model == fi.FI_MODEL:
            return self.fi_data(business_date)

        return self.cache.get(
            'model', (model, business_date),
            lambda: ModelData(self.source, model, business_date))

    # ---- the fixed income model

    def fi_data(self, business_date):
        """Returns (FiData, info) for a date, loading it once"""

        return self.cache.get(
            'model', (fi.FI_MODEL, business_date),
            lambda: fi.FiData(self.source, business_date))

    def fi_analysis(self, business_date, holdings, risk_basis='active'):
        """
        Returns (FiAnalysis, info) for holdings given as dicts of isin or
            instrument_id, value and bench (market values in USD)
        """

        data, load = self.fi_data(business_date)
        key = (fi.FI_MODEL, business_date, risk_basis, tuple(sorted(
            (str(h.get('instrument_id') or h.get('isin') or ''),
             round(float(h.get('value') or 0), 2),
             round(float(h.get('bench') or 0), 2)) for h in holdings)))
        result, info = self.cache.get(
            'analysis', key,
            lambda: fi.analyze(data, holdings, risk_basis))
        info = {**info, 'model_loaded': not load['cached'],
                'model_seconds': load['seconds'], 'key': key}

        return result, info

    def factor_matrix(self, model, business_date):
        """Returns (dict, info) of the factor covariance of a model"""

        def compute():
            if model == fi.FI_MODEL:
                data, _ = self.fi_data(business_date)
                return fi.factor_matrix(
                    data.names, [fi.TYPE_LABELS.get(t, t) for t in data.types],
                    data.cov * fi.PERCENT_SQUARED)
            return factor_matrix(self.model_data(model, business_date)[0])

        return self.cache.get('history', ('factor_matrix', model,
                                          business_date), compute)

    def analysis(self, model, business_date, raw, basis='gross', aum=None,
                 country='US'):
        """
        Returns (Analysis, unresolved, info) for holdings given as dicts of
            ticker or axiomaid and value in USD

        :param model: Snowflake model name
        :param business_date: ISO date string
        :param raw: list of holdings
        :param basis: 'gross' or 'aum'
        :param aum: AUM in USD for basis 'aum'
        :param country: preferred listing country for tickers
        """

        model_data, load = self.model_data(model, business_date)
        positions, unresolved = positions_frame(model_data, raw, country)
        if positions.empty:
            raise ValueError('no usable holdings')

        key = (model, business_date, basis, aum,
               tuple(sorted((r.AXIOMAID, round(r.VALUE, 2))
                            for r in positions.itertuples())))
        result, info = self.cache.get(
            'analysis', key,
            lambda: analyze(model_data, positions, basis, aum))
        info['model_loaded'] = not load['cached']
        info['model_seconds'] = load['seconds']
        info['key'] = key

        return result, unresolved, info, positions

    def derived(self, kind, info, params, compute):
        """
        Returns (value, info) of something computed from an analysis, such
            as its performance history, kept in the cache against it

        :param kind: name of what is computed
        :param info: info returned with the analysis
        :param params: hashable parameters of the computation
        :param compute: function of no arguments
        """

        return self.cache.get('history', (kind, info['key'], params),
                              compute)
