"""
Web server of the terminal: a dark, dense risk workspace for a portfolio of
equities on the Axioma equity risk models in Snowflake.

    python UI/server.py

signs in to Snowflake through the browser, serves the page on
http://127.0.0.1:8050 and opens it. Everything calculated is kept in the
memory of this process, so repeated requests are instant, and it is dropped
when the server stops. See UI/README.md.
"""

import argparse
import os
import sys
import threading
import webbrowser
from contextlib import asynccontextmanager
from typing import List, Optional

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE]

from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel  # noqa: E402

import engine as eng  # noqa: E402
import fi  # noqa: E402
from engine import clean  # noqa: E402

STATIC = os.path.join(HERE, 'static')


class Holding(BaseModel):
    ticker: Optional[str] = None
    axiomaid: Optional[str] = None
    value: Optional[float] = None
    quantity: Optional[float] = None


class Portfolio(BaseModel):
    model: str
    date: str
    holdings: List[Holding]
    basis: str = 'gross'
    aum: Optional[float] = None
    country: str = 'US'


class Range(Portfolio):
    start: str
    end: str
    group_by: Optional[str] = None
    name: Optional[str] = None


class FiHolding(BaseModel):
    isin: Optional[str] = None
    instrument_id: Optional[str] = None
    value: Optional[float] = 0.0
    bench: Optional[float] = 0.0


class FiBook(BaseModel):
    date: str
    holdings: List[FiHolding]
    basis: str = 'active'


def create_app(engine):
    """
    Returns the FastAPI app of a terminal

    :param engine: terminal Engine, which holds the data source and cache
    """

    @asynccontextmanager
    async def lifespan(app):
        yield
        # the session ends with the server: free the cache and the login
        engine.cache.clear()
        close = getattr(engine.source, 'close', None)
        if close:
            close()

    app = FastAPI(title='AX Risk Terminal', lifespan=lifespan)

    @app.middleware('http')
    async def no_stale_pages(request, call_next):
        """Makes the browser re-check the page, scripts and styles on every
        load (a 304 when unchanged), so it never runs an old version"""

        response = await call_next(request)
        path = request.url.path
        if path == '/' or path.startswith('/static/'):
            response.headers['Cache-Control'] = 'no-cache'

        return response

    def analysis(req):
        """Returns (Analysis, unresolved, info) for a request's holdings"""

        raw = [h.model_dump() for h in req.holdings]
        try:
            result, unresolved, info, _ = engine.analysis(
                req.model, req.date, raw, req.basis, req.aum, req.country)
        except ValueError as error:
            raise HTTPException(400, str(error))

        return result, unresolved, info

    def model_data(model, date):
        return engine.model_data(model, date)[0]

    @app.get('/')
    def index():
        return FileResponse(os.path.join(STATIC, 'index.html'))

    @app.get('/api/models')
    def models():
        return engine.models()

    @app.get('/api/context')
    def context(model: str, date: str):
        data, info = engine.model_data(model, date)
        return clean({'factors': len(data.factor_names),
                      'securities': len(data.universe),
                      'info': info, 'cache': engine.cache.stats()})

    @app.get('/api/search')
    def search(model: str, date: str, q: str):
        return model_data(model, date).search(q)

    @app.post('/api/analyze')
    def analyze(req: Portfolio):
        result, unresolved, info = analysis(req)
        info = {k: v for k, v in info.items() if k != 'key'}

        return clean({**result.data, 'unresolved': unresolved, 'info': info,
                      'cache': engine.cache.stats()})

    def derived(kind, req, params, compute):
        result, _, info = analysis(req)
        try:
            value, derived_info = engine.derived(
                kind, info, params, lambda: compute(result))
        except ValueError as error:
            raise HTTPException(400, str(error))

        return {'data': value, 'info': derived_info,
                'cache': engine.cache.stats()}

    @app.post('/api/correlation')
    def correlation(req: Portfolio):
        data = model_data(req.model, req.date)
        return derived('correlation', req, (), lambda a: eng.correlation(
            data, a))

    @app.post('/api/performance')
    def performance(req: Range):
        data = model_data(req.model, req.date)
        return derived(
            'performance', req, (req.start, req.end, req.group_by),
            lambda a: eng.performance(data, engine.cache, a, req.start,
                                      req.end, req.group_by))

    @app.post('/api/stress')
    def stress(req: Range):
        data = model_data(req.model, req.date)
        scenarios = None
        if req.name:
            scenarios = eng.SCENARIOS + [(req.name, req.start, req.end)]

        return derived(
            'stress', req, (req.name, req.start, req.end),
            lambda a: eng.stress_test(data, engine.cache, a, scenarios))

    @app.post('/api/stress/assets')
    def stress_assets(req: Range):
        data = model_data(req.model, req.date)
        return derived(
            'stress_assets', req, (req.start, req.end),
            lambda a: eng.scenario_assets(data, engine.cache, a, req.start,
                                          req.end))

    @app.get('/api/stock')
    def stock(model: str, date: str, start: str, end: str,
              axiomaid: Optional[str] = None, ticker: Optional[str] = None,
              country: str = 'US'):
        data = model_data(model, date)
        if not axiomaid:
            axiomaid = data.resolve([ticker or ''], country).get(ticker or '')
        if axiomaid not in data.universe.index:
            raise HTTPException(404, 'security not found')

        return eng.stock(data, engine.cache, axiomaid, start, end)

    @app.get('/api/factors')
    def factors(model: str, date: str, start: str, end: str):
        value, info = engine.cache.get(
            'history', ('factor_research', model, date, start, end),
            lambda: eng.factor_research(model_data(model, date),
                                        engine.cache, start, end))
        return {'data': value, 'info': info}

    @app.get('/api/cache')
    def cache_stats():
        return engine.cache.stats()

    # ---- factor covariance, equity and fixed income models

    @app.get('/api/factor_matrix')
    def factor_matrix(model: str, date: str):
        try:
            value, info = engine.factor_matrix(model, date)
        except ValueError as error:
            raise HTTPException(400, str(error))

        return {'data': value, 'info': info}

    # ---- the fixed income model

    def fi_analysis(req):
        holdings = [h.model_dump() for h in req.holdings]
        try:
            return engine.fi_analysis(req.date, holdings, req.basis)
        except ValueError as error:
            raise HTTPException(400, str(error))

    def fi_derived(kind, req, compute):
        result, info = fi_analysis(req)
        value, derived_info = engine.derived(
            kind, info, (), lambda: compute(result))

        return {'data': clean(value), 'info': derived_info,
                'cache': engine.cache.stats()}

    @app.post('/api/fi/analyze')
    def fi_analyze(req: FiBook):
        result, info = fi_analysis(req)
        info = {k: v for k, v in info.items() if k != 'key'}

        return clean({**result.data, 'info': info,
                      'cache': engine.cache.stats()})

    @app.post('/api/fi/correlation')
    def fi_correlation(req: FiBook):
        return fi_derived('fi_correlation', req, fi.correlation)

    @app.post('/api/fi/durations')
    def fi_durations(req: FiBook):
        return fi_derived('fi_durations', req, fi.duration_tables)

    @app.get('/api/fi/demo')
    def fi_demo(date: str):
        data, _ = engine.fi_data(date)
        value, info = engine.cache.get(
            'history', ('fi_demo', date), lambda: fi.demo_holdings(data))

        return {'holdings': clean(value), 'info': info}

    @app.get('/api/fi/search')
    def fi_search(date: str, q: str):
        return engine.fi_data(date)[0].search(q)

    @app.post('/api/cache/clear')
    def cache_clear():
        engine.cache.clear()
        return engine.cache.stats()

    app.mount('/static', StaticFiles(directory=STATIC), name='static')

    return app


def warm(engine, model):
    """
    Loads a model's latest date into the cache, so the first portfolio does
        not wait for it. A request for the same model and date meanwhile
        waits for this load instead of starting another

    :param engine: terminal Engine
    :param model: model name
    """

    try:
        latest = next(m['latest'] for m in engine.models()
                      if m['model'] == model)
        engine.model_data(model, latest)
        print('Loaded %s %s into memory' % (model, latest), flush=True)
    except Exception as error:
        print('Background load failed: %s' % error, flush=True)


def main(argv=None):
    """
    Signs in to Snowflake, then serves the terminal until stopped

    :param argv: arguments to parse, sys.argv[1:] when None
    """

    import uvicorn

    from source import SnowflakeSource

    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8050)
    parser.add_argument('--no-browser', action='store_true',
                        help='do not open the page')
    parser.add_argument('--model', default='AXUS51-MH',
                        help='model to load in the background at start')
    parser.add_argument('--no-warm', action='store_true',
                        help='do not load the model in the background')
    args = parser.parse_args(argv)

    source = SnowflakeSource()
    print('Signing in to Snowflake, a browser window opens...', flush=True)
    source.connect()

    engine = eng.Engine(source)
    app = create_app(engine)
    if not args.no_warm:
        threading.Thread(target=warm, args=(engine, args.model),
                         daemon=True).start()
    url = 'http://%s:%d' % (args.host, args.port)
    if not args.no_browser:
        threading.Timer(1.5, webbrowser.open, args=(url,)).start()
    print('Terminal on %s, Ctrl+C stops it and frees its memory' % url,
          flush=True)

    uvicorn.run(app, host=args.host, port=args.port, log_level='warning')

    return 0


if __name__ == '__main__':
    sys.exit(main())
