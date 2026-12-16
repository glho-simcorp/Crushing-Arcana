/* AX Risk Terminal: single page app. State lives in S, the server keeps the
   calculated results in memory, the portfolio is kept in sessionStorage so it
   goes when the tab closes. */
'use strict';

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => (
  { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

/* ---------- formats */
const nf = (v, d = 1) => v == null || isNaN(v) ? '' :
  v.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
const pct = (v, d = 1) => v == null || isNaN(v) ? '' : nf(v * 100, d) + '%';
const pctPts = (v, d = 1) => v == null || isNaN(v) ? '' : nf(v, d) + '%';
const mm = v => v == null ? '' : nf(v / 1e6, 1);
const usdm = v => v == null ? '' : (v < 0 ? '-' : '') + '$' + nf(Math.abs(v) / 1e6, 0);
const sgn = v => v > 0 ? 'pos' : v < 0 ? 'neg' : '';
const xx = v => v == null ? '' : nf(v, 2) + 'x';

/* ---------- state */
const DEMO = `ZM,250
AVGO,175
ROP,150
VFC,137.5
CRWD,116.7
CRM,115
JAZZ,100
MSFT,75
STLD,75
NOW,40
SNPS,40
PLTR,24
ADBE,-20
ZS,-30
MRNA,-65.7
KMX,-70
DDOG,-75
DG,-75
PAYC,-80
WDAY,-84.9
INTU,-100
ADSK,-108
TEAM,-111
FTNT,-131
CDNS,-172
AAPL,-175.6`;

const METRICS = {
  pct_total_var: ['% Total Var Contribution', r => r.pct_total_var, v => pct(v, 1)],
  pct_idio_var: ['% Idio Contribution', r => r.pct_idio_var, v => pct(v, 1)],
  pct_factor_var: ['% Factor Contribution', r => r.pct_factor_var, v => pct(v, 1)],
  specific_risk: ['Specific Risk (%)', r => r.specific_risk, v => nf(v, 1)],
  total_risk: ['Total Risk (%)', r => r.total_risk, v => nf(v, 1)],
  beta: ['Predicted Beta', r => r.beta, v => nf(v, 2)],
  mctr: ['MCTR (%/1)', r => r.mctr, v => nf(v, 1)],
  day_return: ['1D Return (%)', r => r.day_return, v => nf(v, 2)],
  price: ['Price ($)', r => r.price, v => nf(v, 2)],
  pct_base: ['% of Base', r => r.pct_base, v => pct(v, 2)],
  sector: ['Sector', r => r.sector, v => v],
  industry: ['Industry', r => r.industry, v => v],
  country: ['Country', r => r.country, v => v],
  market_cap: ['Market Cap', r => r.market_cap, v => v]
};
const SUMMABLE = new Set(['pct_total_var', 'pct_idio_var', 'pct_factor_var', 'pct_base']);
const GROUPS = { '': 'None', side: 'Long vs Short', sector: 'Sector',
  industry_group: 'Industry Group', industry: 'Industry',
  market_cap: 'Market Cap', country: 'Country', asset_class: 'Asset Class' };
const XY = { pct_idio_var: '% Idio Var of Book Var', pct_factor_var: '% Factor Var of Book Var',
  pct_total_var: '% Total Var of Book Var', pct_gross: '% of Book Gross',
  value: 'Net Invested ($M)', specific_risk: 'Specific Risk (%)',
  total_risk: 'Total Risk (%)', beta: 'Predicted Beta', day_return: '1D Return (%)' };

const saved = JSON.parse(sessionStorage.getItem('ax_terminal') || 'null') || {};
const S = {
  model: saved.model || 'AXUS51-MH', date: saved.date || null, models: [],
  book: saved.book || [], old: null, basis: saved.basis || 'gross',
  aum: saved.aum || 1000, groupBy: saved.groupBy || '', side: false,
  view: 'portfolio', sub: 'portfolio', metrics: saved.metrics ||
    ['pct_total_var', 'pct_idio_var', 'pct_factor_var'],
  sort: null, open: {}, data: null, oldData: null, unresolved: [],
  perfMode: 'idio', preset: '3M', range: null, perf: null,
  xy: { x: 'pct_idio_var', y: 'pct_gross', size: 'value' },
  stress: null, stressSel: null, stressAssets: null, stressTab: 'decomp',
  corr: null, stock: null, stockTicker: '', stockFactor: null,
  fac: null, facSel: null, busy: 0, token: 0, charts: [], custom: null,
  cview: 'assets', ckind: 'corr', cfilter: 'held', fm: null,
  fi: { book: saved.fiBook || [], basis: saved.fiBasis || 'active',
    group: saved.fiGroup === undefined ? 'entity' : saved.fiGroup, open: {}, sort: null,
    data: null, corr: null, dur: null, risk: 'type', durMode: 'pf',
    xy: { x: 'pct_specific_var', y: 'pct_factor_var', size: 'act' } }
};
const persist = () => sessionStorage.setItem('ax_terminal', JSON.stringify({
  model: S.model, date: S.date, book: S.book, basis: S.basis, aum: S.aum,
  groupBy: S.groupBy, metrics: S.metrics, fiBook: S.fi.book, fiBasis: S.fi.basis,
  fiGroup: S.fi.group }));
const isFi = () => { const m = S.models.find(x => x.model === S.model); return !!m && m.kind === 'fi'; };

/* ---------- server calls */
function setStatus(kind, text) {
  $('#dot').className = 'dot ' + kind;
  $('#status').textContent = text;
}
async function api(path, body) {
  const t0 = performance.now();
  S.busy++; setStatus('busy', 'Working...');
  try {
    const opt = body ? { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body) } : {};
    const r = await fetch(path, opt);
    if (!r.ok) {
      let m = await r.text();
      try { m = JSON.parse(m).detail || m; } catch (e) { /* plain text */ }
      throw new Error(m);
    }
    const json = await r.json();
    return { json, ms: performance.now() - t0 };
  } catch (e) {
    setStatus('err', 'Error: ' + e.message);
    throw e;
  } finally {
    S.busy--;
    if (!S.busy && !$('#dot').className.includes('err')) $('#dot').className = 'dot ok';
  }
}
function report(what, info, ms) {
  const how = info && info.cached ? `from memory (saved ${nf(info.seconds, 1)}s)` :
    `calculated in ${nf((info ? info.seconds : ms / 1000), 1)}s`;
  setStatus('ok', `${what} ${how}, ${nf(ms, 0)} ms`);
}
const payload = book => ({
  model: S.model, date: S.date, basis: S.basis,
  aum: S.basis === 'aum' ? S.aum * 1e6 : null, country: 'US',
  holdings: book.map(b => ({ ticker: b.ticker || null, axiomaid: b.axiomaid || null,
    value: b.quantity != null ? null : b.value * 1e6, quantity: b.quantity ?? null })) });

/* ---------- loading */
let refreshTimer = null;
function schedule(ms = 250) { clearTimeout(refreshTimer); refreshTimer = setTimeout(refresh, ms); }

async function refresh() {
  persist();
  if (isFi()) return FI.refresh();
  const token = ++S.token;
  if (!S.date || !S.book.length) {
    S.data = S.oldData = null; S.perf = S.stress = S.corr = null; render(); return;
  }
  render();
  try {
    const [a, b] = await Promise.all([
      api('/api/analyze', payload(S.book)),
      S.side && S.old ? api('/api/analyze', payload(S.old)) : null]);
    if (token !== S.token) return;
    S.data = a.json; S.oldData = b ? b.json : null;
    S.unresolved = a.json.unresolved || [];
    report('Analysis', a.json.info, a.ms);
    S.perf = S.stress = S.corr = null; S.stressAssets = null;
    render();
    loadSecondary();
  } catch (e) {
    S.data = null; $('#main').innerHTML = `<div class="empty">${esc(e.message)}</div>`;
  }
}

function loadSecondary() {
  if (isFi()) return FI.secondary();
  if (S.view !== 'portfolio') return;
  if (S.sub === 'portfolio' && !S.perf) loadPerf();
  if (S.sub === 'stress' && !S.stress) loadStress();
  if (S.sub === 'corr' && !S.corr) loadCorr();
}

/* charts that are redrawn, one per place, the old one is released */
const keep = (key, chart) => {
  S.live = S.live || {};
  if (S.live[key]) S.live[key].destroy();
  S.live[key] = chart;
};

function rangeFor() {
  if (S.range) return S.range;
  const end = new Date(S.date + 'T00:00:00Z'), s = new Date(end);
  const p = S.preset;
  if (p === '1M') s.setUTCMonth(s.getUTCMonth() - 1);
  else if (p === '3M') s.setUTCMonth(s.getUTCMonth() - 3);
  else if (p === '6M') s.setUTCMonth(s.getUTCMonth() - 6);
  else if (p === 'YTD') { s.setUTCMonth(0); s.setUTCDate(1); }
  else s.setUTCFullYear(s.getUTCFullYear() - 1);
  return { start: s.toISOString().slice(0, 10), end: S.date };
}

async function loadPerf() {
  if (!S.data) return;
  const r = rangeFor(), token = S.token;
  const box = $('#perf-body');
  if (box) box.innerHTML = '<div class="empty">Reading history from Snowflake...<span class="dim">a month of history takes about 10 s the first time, then it is kept in memory</span></div>';
  try {
    const group = S.groupBy && S.groupBy !== 'side' ? S.groupBy : 'sector';
    const out = await api('/api/performance', { ...payload(S.book), start: r.start,
      end: r.end, group_by: group });
    if (token !== S.token) return;
    S.perf = out.json.data; report('Performance', out.json.info, out.ms);
    drawPerf();
  } catch (e) { if (box) box.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
}

async function loadStress(extra) {
  if (!S.data) return;
  const token = S.token;
  try {
    const out = await api('/api/stress', { ...payload(S.book), start: '', end: '',
      ...(extra || {}) });
    if (token !== S.token) return;
    S.stress = out.json.data; report('Stress test', out.json.info, out.ms);
    if (!S.stressSel) S.stressSel = S.stress.filter(s => s.return != null)
      .sort((a, b) => a.return - b.return)[0];
    renderMain(); loadStressAssets();
  } catch (e) { $('#main').innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
}

async function loadStressAssets() {
  if (!S.stressSel || !S.data) return;
  const token = S.token, sel = S.stressSel;
  try {
    const out = await api('/api/stress/assets', { ...payload(S.book), start: sel.start, end: sel.end });
    if (token !== S.token || sel !== S.stressSel) return;
    S.stressAssets = out.json.data; drawStressDetail();
  } catch (e) { /* detail is optional */ }
}

async function loadCorr() {
  if (!S.data) return;
  const token = S.token;
  try {
    const out = await api('/api/correlation', payload(S.book));
    if (token !== S.token) return;
    S.corr = out.json.data; report('Correlation', out.json.info, out.ms); renderMain();
  } catch (e) { $('#main').innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
}

async function loadStock(ticker) {
  if (!ticker) return;
  S.stockTicker = ticker;
  const r = { start: shiftYears(S.date, 1), end: S.date };
  try {
    const out = await api(`/api/stock?model=${encodeURIComponent(S.model)}&date=${S.date}` +
      `&start=${r.start}&end=${r.end}&ticker=${encodeURIComponent(ticker)}`);
    S.stock = out.json; S.stockFactor = null;
    setStatus('ok', `${ticker} loaded in ${nf(out.ms, 0)} ms`); renderMain();
  } catch (e) { S.stock = null; $('#main').innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
}

async function loadFactors() {
  const r = { start: shiftYears(S.date, 1), end: S.date };
  try {
    const out = await api(`/api/factors?model=${encodeURIComponent(S.model)}&date=${S.date}` +
      `&start=${r.start}&end=${r.end}`);
    S.fac = out.json.data; report('Factor research', out.json.info, out.ms);
    if (!S.facSel) S.facSel = S.fac.factors.filter(f => f.group === 'Style' ||
      f.group === 'Market').slice(0, 8).map(f => f.name);
    renderMain();
  } catch (e) { $('#main').innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
}

function shiftYears(iso, years) {
  const d = new Date(iso + 'T00:00:00Z'); d.setUTCFullYear(d.getUTCFullYear() - years);
  return d.toISOString().slice(0, 10);
}

/* ---------- toolbar and navigation */
function renderToolbar() {
  if (isFi()) return FI.toolbar($('#toolbar'));
  const tb = $('#toolbar');
  tb.innerHTML = `
    <button class="book" id="b-book">Portfolio 1</button>
    <div class="seg"><button data-basis="gross" class="${S.basis === 'gross' ? 'active' : ''}">% Gross</button>
      <button data-basis="aum" class="${S.basis === 'aum' ? 'active' : ''}">% AUM</button></div>
    <span class="${S.basis === 'aum' ? '' : 'hidden'}">AUM ($M) <input id="aum" size="7" value="${S.aum}"></span>
    <label>Side By Side <span class="switch ${S.side ? 'on' : ''}" id="sw-side"></span></label>
    <label>Time Machine <input type="date" id="date" value="${S.date || ''}" style="color-scheme:dark"></label>
    <button id="b-upload">Upload Holdings</button>
    <button id="b-demo">Load Demo Book</button>
    <button class="danger" id="b-clear">Delete Book</button>
    <button id="b-export">Reports (CSV)</button>
    <input type="file" id="file" accept=".csv,.txt" class="hidden">
    <span class="spacer"></span>
    <span class="dim">${S.models.length ? esc((S.models.find(m => m.model === S.model) || {}).description || '') : ''}</span>`;
}

function renderNav() {
  const fi = isFi();
  // the fixed income model has its own tabs: no single stocks, factor
  //     research or stress test yet, and a Fixed Income tab
  if (fi && S.view !== 'portfolio') S.view = 'portfolio';
  if (fi && S.sub === 'stress') S.sub = 'portfolio';
  if (!fi && S.sub === 'fi') S.sub = 'portfolio';
  $$('#nav-tabs a').forEach(a => {
    a.classList.toggle('active', a.dataset.view === S.view);
    a.classList.toggle('hidden', fi && a.dataset.view !== 'portfolio'); });
  $('#subviews').classList.toggle('hidden', S.view !== 'portfolio');
  $$('#subviews a').forEach(a => {
    a.classList.toggle('active', a.dataset.sub === S.sub);
    a.classList.toggle('hidden', (a.dataset.sub === 'fi' && !fi) || (a.dataset.sub === 'stress' && fi)); });
  $('.search').classList.toggle('hidden', fi);
  $('#toolbar').classList.toggle('hidden', S.view !== 'portfolio');
}

function render() { renderNav(); renderToolbar(); renderMain(); }

function renderMain() {
  S.charts.forEach(c => c.destroy && c.destroy()); S.charts = [];
  Object.values(S.live || {}).forEach(c => c.destroy && c.destroy()); S.live = {};
  const main = $('#main');
  if (isFi()) return FI.renderMain(main);
  if (S.view === 'stock') return renderStock(main);
  if (S.view === 'factors') return renderFactors(main);
  if (!S.book.length) {
    main.innerHTML = `<div class="empty"><div style="font-size:15px;color:#fff">Build a book</div>
      <div>Upload a CSV of holdings (ticker, net invested), paste tickers with Quick Add,<br>
      or load the demo book to see the workspace.</div>
      <div><button class="primary" id="b-demo2">Load Demo Book</button>
      <button id="b-quick2">Quick Add</button></div></div>`;
    return;
  }
  if (!S.data) { main.innerHTML = '<div class="empty">Calculating... the first request for a model loads its covariance and universe, then it is kept in memory.</div>'; return; }
  if (S.sub === 'stress') return renderStress(main);
  if (S.sub === 'corr') return renderCorr(main);
  main.innerHTML = `<div class="grid3">
    <div class="panel p-table" id="pt"></div>
    <div class="panel" id="psum"></div>
    <div class="panel" id="pperf"></div>
    <div class="panel" id="pfac"></div>
    <div class="panel" id="pviz"></div></div>`;
  renderTable(); renderSummary(); renderPerfShell(); renderFactorTable(); renderViz();
  if (S.perf) drawPerf();
}

/* ---------- portfolio table */
function rowsOf(data) { return data ? data.positions : []; }
function groupOf(r) {
  if (!S.groupBy) return null;
  return r[S.groupBy] || 'n/a';
}

function tableModel() {
  const rows = rowsOf(S.data).map(r => ({ ...r }));
  const oldBy = {};
  if (S.side) for (const r of rowsOf(S.oldData)) oldBy[r.axiomaid] = r;
  if (S.side) {
    for (const r of rows) { const o = oldBy[r.axiomaid]; r.old_value = o ? o.value : 0;
      r.old_pct = o ? o.pct_gross : 0; delete oldBy[r.axiomaid]; }
    for (const o of Object.values(oldBy)) rows.push({ ...o, old_value: o.value, old_pct: o.pct_gross,
      value: 0, pct_gross: 0, removed: true });
  }
  return rows;
}

function sortRows(rows, key, get) {
  if (!S.sort) return rows;
  const { col, dir } = S.sort;
  return [...rows].sort((a, b) => {
    const x = get(a, col), y = get(b, col);
    if (x == null) return 1; if (y == null) return -1;
    return (typeof x === 'string' ? x.localeCompare(y) : x - y) * dir;
  });
}

function renderTable() {
  const pt = $('#pt'); if (!pt) return;
  const d = S.data, s = d.summary, side = S.side;
  const rows = tableModel();
  const valueOf = (r, col) => col === 'name' ? r.name : col === 'ticker' ? r.ticker :
    col === 'value' ? r.value : col === 'pct_gross' ? r.pct_gross :
    col === 'old_value' ? r.old_value : col === 'delta' ? r.value - (r.old_value || 0) :
    col === 'old_pct' ? r.old_pct : METRICS[col] ? METRICS[col][1](r) : null;
  const cols = side ? ['name', 'ticker', 'value', 'old_value', 'delta', 'pct_gross', 'old_pct']
    : ['name', 'ticker', 'value', 'pct_gross', ...S.metrics];
  const label = { name: 'Name', ticker: 'Ticker',
    value: side ? 'New: Net Invested ($M)' : 'Net Invested ($M)',
    old_value: 'Old: Net Invested', delta: 'Delta', pct_gross: side ? 'New: % of Book Gross' : '% of Book Gross',
    old_pct: 'Old: % of Gross' };
  METRICS && Object.keys(METRICS).forEach(k => { label[k] = METRICS[k][0]; });

  const cell = (r, col, isGroup) => {
    const v = valueOf(r, col);
    if (col === 'name') {
      if (isGroup) return `<td>${r.open ? '&#9662;' : '&#9656;'} ${esc(r.label)} <span class="dim">(${r.n})</span></td>`;
      return `<td title="${esc(r.name)}">${esc((r.name || '').slice(0, 26))}` +
        `<a class="x" data-del="${esc(r.axiomaid)}" title="Remove">&times;</a></td>`;
    }
    if (col === 'ticker') return `<td>${isGroup ? '' : esc(r.ticker)}</td>`;
    if (col === 'value' || col === 'old_value')
      return `<td class="n invest ${col === 'value' && !isGroup ? 'edit' : ''}" ${
        col === 'value' && !isGroup ? `data-edit="${esc(r.axiomaid)}"` : ''}>${mm(v)}</td>`;
    if (col === 'delta') return `<td class="n delta ${sgn(v)}">${v ? mm(v) : ''}</td>`;
    if (col === 'pct_gross' || col === 'old_pct') return `<td class="n invest">${pct(v, 4)}</td>`;
    if (METRICS[col] && (!isGroup || SUMMABLE.has(col) || typeof v === 'string' && !isGroup))
      return `<td class="n ${typeof v === 'string' ? '' : ''}">${v == null ? '' : METRICS[col][2](v)}</td>`;
    return '<td></td>';
  };

  const total = { value: rows.reduce((a, r) => a + r.value, 0),
    pct_gross: rows.reduce((a, r) => a + r.pct_gross, 0),
    old_value: rows.reduce((a, r) => a + (r.old_value || 0), 0),
    old_pct: rows.reduce((a, r) => a + (r.old_pct || 0), 0), n: rows.length };
  for (const k of SUMMABLE) total[k] = rows.reduce((a, r) => a + (METRICS[k][1](r) || 0), 0);
  total.label = 'Total'; total.ticker = 'All';

  const asGroup = (label, members) => {
    const g = { label, n: members.length, open: S.open[label],
      value: members.reduce((a, r) => a + r.value, 0),
      pct_gross: members.reduce((a, r) => a + r.pct_gross, 0),
      old_value: members.reduce((a, r) => a + (r.old_value || 0), 0),
      old_pct: members.reduce((a, r) => a + (r.old_pct || 0), 0), members };
    for (const k of SUMMABLE) g[k] = members.reduce((a, r) => a + (METRICS[k][1](r) || 0), 0);
    return g;
  };

  let body = `<tr class="total">${cols.map(c => c === 'name' ? '<td>0 &nbsp; Total</td>' :
    c === 'ticker' ? '<td>All</td>' : cell(total, c, true)).join('')}</tr>`;
  if (S.groupBy) {
    const map = new Map();
    rows.forEach(r => { const k = groupOf(r); (map.get(k) || map.set(k, []).get(k)).push(r); });
    let groups = [...map].map(([k, m]) => asGroup(k, m));
    groups = sortRows(groups, null, (g, c) => c === 'name' ? g.label : valueOf(g, c));
    if (!S.sort) groups.sort((a, b) => Math.abs(b.pct_total_var) - Math.abs(a.pct_total_var));
    for (const g of groups) {
      body += `<tr class="group" data-group="${esc(g.label)}">${cols.map(c => cell(g, c, true)).join('')}</tr>`;
      if (g.open) for (const r of sortRows(g.members, null, valueOf))
        body += `<tr>${cols.map(c => cell(r, c, false)).join('')}</tr>`;
    }
  } else {
    sortRows(rows, null, valueOf).forEach((r, i) => {
      body += `<tr${r.removed ? ' class="dim"' : ''}>${cols.map(c => cell(r, c, false)).join('')}</tr>`; });
  }

  const head = cols.map(c => `<th class="${c === 'name' ? 'left' : ''}" data-sort="${c}">${esc(label[c])}${
    S.sort && S.sort.col === c ? (S.sort.dir > 0 ? ' &#9650;' : ' &#9660;') : ''}</th>`).join('') +
    (side ? '' : `<th><select id="addmetric"><option value="">+ Metric</option>${
      Object.keys(METRICS).filter(k => !S.metrics.includes(k)).map(k =>
        `<option value="${k}">${esc(METRICS[k][0])}</option>`).join('')}</select></th>`);

  const unresolved = S.unresolved.length ? `<div class="msg">Not used: ${S.unresolved.map(u =>
    `${esc(u.name)} (${esc(u.reason)})`).join(', ')}</div>` : '';

  pt.innerHTML = `<h3>Portfolio 1 <span class="grow"></span>
      <select id="groupby" title="Group by">${Object.entries(GROUPS).map(([k, v]) =>
        `<option value="${k}" ${S.groupBy === k ? 'selected' : ''}>${k ? 'Group By: ' : 'Group By'}${k ? esc(v) : ''}</option>`).join('')}</select>
      <span class="chip">${s.positions} positions</span></h3>
    <div class="ctrl"><button id="t-add">+ Add Asset</button><button id="t-quick">+ Quick Add</button></div>
    ${unresolved}
    <div class="body"><table class="t"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}

/* ---------- summary */
function summaryRows() {
  const f = s => ({
    idio: { t: pct(s.pct_idio, 1), n: s.pct_idio },
    ind: { t: pct(s.pct_idio_industry, 1), n: s.pct_idio_industry },
    beta: { t: `${xx(s.beta)} | ${usdm(s.beta_value)}`, n: s.beta },
    betaL: { t: `${xx(s.beta_long)} | ${usdm(s.beta_long_value)}`, n: s.beta_long },
    betaS: { t: `${xx(s.beta_short)} | ${usdm(s.beta_short_value)}`, n: s.beta_short },
    effT: { t: `${nf(s.effective_positions, 1)} | ${s.positions}`, n: s.effective_positions },
    effL: { t: `${nf(s.effective_long, 1)} | ${s.long_positions}`, n: s.effective_long },
    effS: { t: `${nf(s.effective_short, 1)} | ${s.short_positions}`, n: s.effective_short },
    gross: { t: usdm(s.gross), n: s.gross },
    net: { t: `${usdm(s.net)} | ${pct(s.net / s.base, 0)}`, n: s.net },
    long: { t: `${usdm(s.long)} | ${pct(s.long / s.base, 0)}`, n: s.long },
    short: { t: `${usdm(s.short)} | ${pct(s.short / s.base, 0)}`, n: s.short },
    volv: { t: `${usdm(s.vol_value)} | ${nf(s.vol_daily_value / 1e6, 1)}`, n: s.vol_value },
    vol: { t: `${pctPts(s.vol, 1)} | ${pctPts(s.vol_daily, 1)}`, n: s.vol },
    var: { t: `${pctPts(s.var95, 1)} | ${pctPts(s.var95_daily, 1)}`, n: s.var95 },
    t10: { t: pct(s.top10_total_var, 0), n: s.top10_total_var },
    t10i: { t: pct(s.top10_idio_var, 0), n: s.top10_idio_var }
  });
  return f;
}

function renderSummary() {
  const box = $('#psum'); if (!box) return;
  const s = S.data.summary, os = S.oldData ? S.oldData.summary : null;
  const f = summaryRows(), a = f(s), b = os ? f(os) : null;
  const L = [['% Idio <small>(absolute)</small>', 'idio', 'big'], ['% Idio+Industry of Book Var', 'ind'],
    ['Predicted Beta | x | $M', 'beta'], ['Predicted Beta - Long | x | $M', 'betaL', 'sub'],
    ['Predicted Beta - Short | x | $M', 'betaS', 'sub'], ['Effective | Total Positions', 'effT'],
    ['Effective | Total Long Positions', 'effL', 'sub'], ['Effective | Total Short Positions', 'effS', 'sub']];
  const R = [['Gross ($M)', 'gross'], ['Net ($M) | %', 'net'], ['Long Exposure ($M) | %', 'long', 'sub'],
    ['Short Exposure ($M) | %', 'short', 'sub'], ['Portfolio Vol ($M) | Daily', 'volv'],
    ['Portfolio Vol (%) | Daily', 'vol', 'hl'], ['Value at Risk (VaR) 95% | Daily', 'var'],
    ['Top 10 % Total Variance', 't10'], ['Top 10 % Idio Variance', 't10i']];
  const dcell = (k) => {
    const d = a[k].n - b[k].n;
    return `<td class="dl"><span class="${d > 0 ? 'up' : d < 0 ? 'down' : ''}">${
      d > 0 ? '&#9650;' : d < 0 ? '&#9660;' : ''}</span> ${isNaN(d) ? '' : nf(k.startsWith('t10') || k === 'idio' || k === 'ind' ? d * 100 : (Math.abs(a[k].n) > 1e5 ? d / 1e6 : d), 1)}</td>`; };
  const tbl = (rows) => `<table>${rows.map(([lbl, k, kind]) => {
    const key = `<td class="k ${kind === 'big' ? 'keyc' : kind === 'sub' ? 'sub' : ''}">${lbl}</td>`;
    if (!b) return `<tr>${key}<td class="v ${kind === 'big' ? 'big' : kind === 'hl' ? 'hl' : ''}">${a[k].t}</td></tr>`;
    return `<tr>${key}<td class="v">${a[k].t}</td><td class="old">${b[k].t}</td>${dcell(k)}</tr>`;
  }).join('')}</table>`;
  box.innerHTML = `<h3>${b ? 'Summary Comparison' : 'Summary'} <span class="grow"></span>
      <span class="seg"><button data-basis="gross" class="${S.basis === 'gross' ? 'active' : ''}">% Gross</button>
      <button data-basis="aum" class="${S.basis === 'aum' ? 'active' : ''}">% AUM</button></span></h3>
    ${b ? '<div class="ctrl dim">New | Old | Delta</div>' : ''}
    <div class="body"><div class="sum"><div>${tbl(L)}</div><div>${tbl(R)}</div></div>
    <div class="msg dim" style="font-size:10px">Beta is the model's stored predicted beta (${
      nf(s.beta_coverage * 100, 0)}% of positions covered). Basis: ${s.basis === 'aum' ? 'AUM' : 'gross'} of $${nf(s.base / 1e6, 0)}M.</div></div>`;
}

/* ---------- factor drill down */
function renderFactorTable() {
  const box = $('#pfac'); if (!box) return;
  const d = S.data, od = S.oldData, side = !!od;
  const oldBy = {}; if (od) od.factors.forEach(f => { oldBy[f.name] = f; });
  const maxL = Math.max(...d.factors.map(f => Math.abs(f.loading)), 1e-9);
  const heat = v => { const t = Math.min(1, Math.abs(v) / maxL);
    return v >= 0 ? `background:rgba(31,138,60,${0.15 + 0.85 * t})` : `background:rgba(176,42,42,${0.15 + 0.85 * t})`; };
  const kinds = { Market: 'hdr-orange', Style: 'hdr-olive', Industry: 'hdr-steel' };
  const groups = [];
  d.factors.forEach(f => { let g = groups.find(x => x.name === f.group);
    if (!g) groups.push(g = { name: f.group, rows: [] }); g.rows.push(f); });
  const sum = (rows, k) => rows.reduce((a, r) => a + (r[k] || 0), 0);
  const cols = side ? 8 : 6;
  const line = (cells) => `<tr>${cells}</tr>`;
  let body = '';
  const tot = d.factors;
  body += `<tr class="total"><td>Total</td>${side ? '<td></td><td></td><td></td>' : '<td></td><td></td>'}` +
    (side ? `<td class="n">${pct(sum(tot, 'pct_book_var'), 1)}</td><td class="n">${od ? pct(sum(od.factors, 'pct_book_var'), 1) : ''}</td>` +
      `<td class="n delta">${od ? nf((sum(tot, 'pct_book_var') - sum(od.factors, 'pct_book_var')) * 100, 1) + '%' : ''}</td>` :
      `<td class="n">${pct(sum(tot, 'pct_book_var'), 1)}</td><td class="n">100.0%</td><td></td>`) +
    (side ? '<td></td>' : '') + '</tr>';
  for (const g of groups) {
    const cls = kinds[g.name] || 'hdr-tan';
    body += `<tr class="${cls}"><td>${esc(g.name)}:</td>${side ? '<td></td><td></td><td></td>' : '<td></td><td></td>'}` +
      (side ? `<td class="n">${pct(sum(g.rows, 'pct_book_var'), 1)}</td><td class="n">${od ? pct(sum(g.rows.map(r => oldBy[r.name] || {}), 'pct_book_var'), 1) : ''}</td><td></td><td></td>` :
        `<td class="n">${pct(sum(g.rows, 'pct_book_var'), 1)}</td><td class="n">${pct(sum(g.rows, 'pct_factor_var'), 1)}</td><td></td>`) + '</tr>';
    for (const f of g.rows) {
      const o = oldBy[f.name];
      if (side) {
        const dl = o ? f.loading - o.loading : null, dv = o ? f.pct_book_var - o.pct_book_var : null;
        body += `<tr><td>${esc(f.name.charAt(0) + f.name.slice(1).toLowerCase())}</td>` +
          `<td class="n" style="${heat(f.loading)}">${nf(f.loading, 2)}</td><td class="n">${o ? nf(o.loading, 2) : ''}</td>` +
          `<td class="n delta">${dl == null ? '' : nf(dl, 2)}</td>` +
          `<td class="n">${pct(f.pct_book_var, 1)}</td><td class="n">${o ? pct(o.pct_book_var, 1) : ''}</td>` +
          `<td class="n delta">${dv == null ? '' : nf(dv * 100, 1) + '%'}</td><td></td></tr>`;
      } else {
        body += `<tr><td>${esc(f.name.charAt(0) + f.name.slice(1).toLowerCase())}</td>` +
          `<td class="n" style="${heat(f.loading)}">${nf(f.loading, 2)}</td>` +
          `<td class="n">${nf(f.exposure / 1e6, 0)}</td><td class="n">${pct(f.pct_book_var, 1)}</td>` +
          `<td class="n">${pct(f.pct_factor_var, 1)}</td><td class="n">${nf(f.vol, 0)}%</td></tr>`;
      }
    }
  }
  const head = side ? ['Factor', 'New: Loading', 'Old: Loading', 'Delta', 'New: % of Book Var', 'Old: % of Book Var', 'Delta', '']
    : ['Factor', 'Loading (z-score)', 'Exposure ($M)', '% of Book Variance', '% of Factor Variance', 'Ann. Factor Vol (%)'];
  box.innerHTML = `<h3>${side ? 'Factor Comparison' : 'Factor Drill Down'} <span class="grow"></span>
      <span class="chip">${esc(S.model)}</span></h3>
    <div class="tabrow"><button class="active">Core Model</button></div>
    <div class="body"><table class="t"><thead><tr>${head.map((h, i) =>
      `<th class="${i ? '' : 'left'}">${h}</th>`).join('')}</tr></thead><tbody>${body}</tbody></table></div>`;
}

/* ---------- performance */
const PERF_TABS = [['idio', 'Idio vs Factor'], ['decomp', 'Decomp'], ['group', 'Returns by Group'], ['ls', 'Long vs Short']];
function renderPerfShell() {
  const box = $('#pperf'); if (!box) return;
  const r = rangeFor();
  box.innerHTML = `<h3>Performance <span class="chip">Backtest at current weights</span>
      <span class="grow"></span><span class="chip" id="perf-note"></span></h3>
    <div class="tabrow">${PERF_TABS.map(([k, v]) =>
      `<button data-perf="${k}" class="${S.perfMode === k ? 'active' : ''}">${v}</button>`).join('')}</div>
    <div class="ctrl"><input type="date" id="r-start" value="${r.start}"> &ndash;
      <input type="date" id="r-end" value="${r.end}">
      <span class="seg">${['1M', '3M', '6M', 'YTD', '1Y'].map(p =>
        `<button data-preset="${p}" class="${!S.range && S.preset === p ? 'active' : ''}">${p}</button>`).join('')}</span>
      <span class="dim">cumulative, % of ${S.basis === 'aum' ? 'AUM' : 'gross'}</span></div>
    <div class="body" id="perf-body"><div class="empty">Reading history from Snowflake...</div></div>`;
}

function drawPerf() {
  const body = $('#perf-body'); if (!body || !S.perf) return;
  const p = S.perf, mode = S.perfMode;
  $('#perf-note').textContent = p.truncated ? `top ${p.positions} of ${p.truncated} positions` : '';
  const f = v => nf(v, 2) + '%';
  let series = [];
  const P = Charts.PALETTE, last = a => a[a.length - 1] || 0;
  const color = i => i < P.length ? P[i] : `hsl(${(i * 47) % 360},60%,55%)`;
  const add = (name, c, type, key) => p.series[key] && series.push(
    { name, color: c, type, values: p.series[key], width: 1.8 });
  if (mode === 'idio') {
    add('Residual Return', '#2f6fe0', 'area', 'Residual Return');
    add('Total Factor Return', '#2faa4a', 'area', 'Total Factor Return');
    add('Total Return', '#ffffff', 'line', 'Total Return');
  } else if (mode === 'decomp') {
    // residual, each market and style factor, then the other types in total
    add('Residual Return', '#2f6fe0', 'area', 'Residual Return');
    const single = Object.keys(p.series).filter(k => !k.startsWith('Total ') &&
      !k.endsWith('Book') && k !== 'Residual Return').sort(
      (a, b) => Math.abs(last(p.series[b])) - Math.abs(last(p.series[a])));
    single.forEach((k, i) => add(k, color(i + 2), 'area', k));
    Object.keys(p.series).filter(k => k.startsWith('Total ') && !['Total Return',
      'Total Factor Return', 'Total Market Return', 'Total Style Return'].includes(k))
      .forEach((k, i) => add(k.replace(' Return', ''), color(single.length + i + 2), 'area', k));
    add('Total Return', '#ffffff', 'line', 'Total Return');
  } else if (mode === 'group') {
    const names = Object.keys(p.groups).sort((a, b) => Math.abs(last(p.groups[b])) -
      Math.abs(last(p.groups[a]))).slice(0, 12);
    names.forEach((k, i) => series.push({ name: k, color: P[i % P.length], type: 'line', values: p.groups[k], width: 1.4 }));
  } else {
    add('Long Book', '#4cc26b', 'line', 'Long Book');
    add('Short Book', '#e5605a', 'line', 'Short Book');
    add('Total Return', '#ffffff', 'line', 'Total Return');
  }
  keep('perf', Charts.line(body, { dates: p.dates, series, stacked: true, fmt: f }));
}

/* ---------- visualize */
function renderViz() {
  const box = $('#pviz'); if (!box) return;
  const opt = k => Object.entries(XY).map(([v, t]) => `<option value="${v}" ${v === k ? 'selected' : ''}>${esc(t)}</option>`).join('');
  box.innerHTML = `<h3>Visualize</h3>
    <div class="ctrl">X axis: <select id="xy-x">${opt(S.xy.x)}</select>
      Y axis: <select id="xy-y">${opt(S.xy.y)}</select>
      Size: <select id="xy-s">${opt(S.xy.size)}</select></div>
    <div class="body" id="viz-body"></div>`;
  drawViz();
}
function drawViz() {
  const body = $('#viz-body'); if (!body) return;
  const val = (r, k) => k === 'value' ? r.value / 1e6 : (k.startsWith('pct') ? r[k] * 100 : r[k]);
  const pts = S.data.positions.map(r => ({
    x: val(r, S.xy.x), y: val(r, S.xy.y), r: Math.abs(val(r, S.xy.size)),
    color: r.value >= 0 ? '#3aa656' : '#c93c3c', label: r.ticker,
    tip: `<b>${esc(r.ticker)}</b> ${esc(r.name)}<br>${XY[S.xy.x]}: ${nf(val(r, S.xy.x), 2)}<br>${XY[S.xy.y]}: ${nf(val(r, S.xy.y), 2)}` }));
  keep('viz', Charts.scatter(body, { points: pts, xLabel: XY[S.xy.x], yLabel: XY[S.xy.y],
    fmtX: v => nf(v, 0), fmtY: v => nf(v, 0) }));
}

/* ---------- stress test */
function heatBg(v, max) {
  if (v == null) return '';
  const t = Math.min(1, Math.abs(v) / (max || 1));
  return v >= 0 ? `background:rgba(31,138,60,${0.2 + 0.8 * t})` : `background:rgba(176,42,42,${0.2 + 0.8 * t})`;
}
function renderStress(main) {
  if (!S.stress) { main.innerHTML = '<div class="empty">Running scenarios... the factor returns of each window are read once and kept in memory.</div>'; return; }
  const rows = [...S.stress].sort((a, b) => (a.return ?? 1e9) - (b.return ?? 1e9));
  const max = Math.max(...rows.map(r => Math.abs(r.return || 0)), 1e-9);
  const kinds = ['market', 'style', 'industry', 'country', 'currency'].filter(k => rows.some(r => r[k] != null));
  main.innerHTML = `<div style="display:grid;grid-template-columns:1.1fr 1fr;grid-template-rows:1fr 1fr;gap:4px;height:100%">
    <div class="panel" style="grid-row:1/3"><h3>Scenarios <span class="chip">${esc(S.data.summary.basis === 'aum' ? '% of AUM' : '% of gross')}</span>
      <span class="grow"></span><button id="st-add">+ Add Stress Scenario</button></h3>
      <div class="body"><table class="t"><thead><tr><th class="left">Name</th><th>Start Date</th><th>End Date</th>
        <th>Returns</th>${kinds.map(k => `<th>${k[0].toUpperCase() + k.slice(1)} Return</th>`).join('')}</tr></thead><tbody>
        ${rows.map(r => `<tr data-sc="${esc(r.name)}" style="cursor:pointer;${S.stressSel && S.stressSel.name === r.name ? 'outline:1px solid #1b6fc2' : ''}">
          <td>${esc(r.name)}</td><td class="c">${r.start}</td><td class="c">${r.end}</td>
          <td class="n" style="${heatBg(r.return, max)}">${r.return == null ? 'n/a' : nf(r.return, 2) + '%'}</td>
          ${kinds.map(k => `<td class="n">${r[k] == null ? '' : nf(r[k], 2) + '%'}</td>`).join('')}</tr>`).join('')}
      </tbody></table></div></div>
    <div class="panel"><h3>Summary of Scenarios</h3><div class="body" style="padding:6px">
      ${rows.filter(r => r.return != null).map(r => { const w = Math.abs(r.return) / max * 45;
        return `<div class="bar"><span class="lbl">${esc(r.name)}</span><span class="fill" style="width:${w}%;background:${r.return < 0 ? '#c8423b' : '#2f9e4c'}"></span><span class="val">${nf(r.return, 2)}%</span></div>`; }).join('')}
    </div></div>
    <div class="panel"><h3>Single Scenario Visualize <span class="chip">${S.stressSel ? esc(S.stressSel.name) : ''}</span></h3>
      <div class="tabrow"><button data-stab="decomp" class="${S.stressTab === 'decomp' ? 'active' : ''}">Return Decomp</button>
        <button data-stab="assets" class="${S.stressTab === 'assets' ? 'active' : ''}">Asset Contribution</button></div>
      <div class="body" id="st-detail"></div></div></div>`;
  drawStressDetail();
}
function drawStressDetail() {
  const box = $('#st-detail'); if (!box || !S.stressSel) return;
  const sel = S.stressSel;
  if (S.stressTab === 'decomp') {
    const parts = ['market', 'style', 'industry', 'country', 'currency', 'local', 'regional', 'macro', 'statistical']
      .filter(k => sel[k] != null);
    const max = Math.max(...parts.map(k => Math.abs(sel[k])), 1e-9);
    box.innerHTML = `<div style="padding:8px">${parts.map(k => `<div class="bar"><span class="lbl">${k[0].toUpperCase() + k.slice(1)}</span>
      <span class="fill" style="width:${Math.abs(sel[k]) / max * 45}%;background:${sel[k] < 0 ? '#c8423b' : '#2f9e4c'}"></span>
      <span class="val">${nf(sel[k], 2)}%</span></div>`).join('')}
      <div class="bar"><span class="lbl"><b>Total (factor part)</b></span><span class="val"><b>${nf(sel.return, 2)}%</b></span></div>
      <div class="dim" style="margin-top:10px;font-size:10px">Return of the portfolio's current factor loadings through the factor returns of ${sel.start} to ${sel.end}, compounded. The specific return of each stock is not in it.</div></div>`;
    return;
  }
  if (!S.stressAssets) { box.innerHTML = '<div class="empty">Loading...</div>'; return; }
  const rows = [...S.stressAssets].sort((a, b) => a.contribution - b.contribution);
  box.innerHTML = `<table class="t"><thead><tr><th class="left">Ticker</th><th>Total P&amp;L ($M)</th><th>Total Return</th><th>Contribution to Total Return</th></tr></thead><tbody>
    <tr class="total"><td>Total</td><td class="n">${nf(rows.reduce((a, r) => a + r.pnl, 0) / 1e6, 2)}</td><td class="n"></td><td class="n">${nf(sel.return, 2)}%</td></tr>
    ${rows.map(r => `<tr><td>${esc(r.ticker)}</td><td class="n">${nf(r.pnl / 1e6, 2)}</td><td class="n">${r.return == null ? '' : nf(r.return, 2) + '%'}</td>
      <td class="n">${nf(r.contribution, 2)}%</td></tr>`).join('')}</tbody></table>`;
}

/* ---------- correlation and covariance: of the investments (risk entities
   for the fixed income model) or of all the factors */
const fmtCov = v => v == null ? '' : Math.abs(v) >= 100 ? nf(v, 0) : Math.abs(v) >= 1 ? nf(v, 1) : nf(v, 3);

function b64Floats(text) {
  const bin = atob(text), bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return new Float32Array(bytes.buffer);
}

async function loadMatrix() {
  const key = S.model + '|' + S.date;
  if (S.fm && S.fm.key === key || S.fmLoading === key) return;
  S.fmLoading = key;
  try {
    const out = await api(`/api/factor_matrix?model=${encodeURIComponent(S.model)}&date=${S.date}`);
    const d = out.json.data;
    S.fm = { key, names: d.names, types: d.types, n: d.n, cov: b64Floats(d.cov) };
    report('Factor covariance', out.json.info, out.ms);
  } catch (e) { S.fm = { key, error: e.message }; }
  S.fmLoading = null;
  if (S.view === 'portfolio' && S.sub === 'corr' && S.cview === 'factors') renderMain();
}

/* the picked factors of the matrix: labels, groups, and their covariance */
function pickFactors() {
  const fm = S.fm, held = new Set(isFi() ? (S.fi.data ? S.fi.data.factors.map(f => f.factor) : []) :
    (S.data ? S.data.factors.map(f => f.name) : []));
  let idx = fm.names.map((_, i) => i);
  let filter = S.cfilter;
  if (filter === 'held' && !held.size) filter = 'all';
  if (filter === 'held') idx = idx.filter(i => held.has(fm.names[i]));
  else if (filter !== 'all') idx = idx.filter(i => fm.types[i] === filter);
  const n = idx.length, cov = new Float32Array(n * n);
  for (let a = 0; a < n; a++) for (let b = 0; b < n; b++) cov[a * n + b] = fm.cov[idx[a] * fm.n + idx[b]];
  return { filter, labels: idx.map(i => fm.names[i]), groups: idx.map(i => fm.types[i]), cov, held: held.size };
}

function renderCorr(main) {
  const fi = isFi(), c = fi ? S.fi.corr : S.corr, kind = S.ckind;
  const inv = fi ? 'Risk Entities' : 'Investments';
  const controls = `<div class="ctrl">
    <span class="seg"><button data-cview="assets" class="${S.cview === 'assets' ? 'active' : ''}">${inv}</button>
      <button data-cview="factors" class="${S.cview === 'factors' ? 'active' : ''}">Factors</button></span>
    <span class="seg"><button data-ckind="corr" class="${kind === 'corr' ? 'active' : ''}">Correlation</button>
      <button data-ckind="cov" class="${kind === 'cov' ? 'active' : ''}">Covariance</button></span>`;
  const title = kind === 'cov' ? 'Covariance' : 'Correlation';
  const unit = 'annualized %&sup2;';

  if (S.cview === 'factors') {
    if (!S.fm || S.fm.key !== S.model + '|' + S.date) {
      main.innerHTML = `<div class="panel" style="height:100%"><h3>${title} <span class="chip">Factors</span></h3>
        ${controls}</div><div class="empty">Reading the factor covariance...</div></div>`;
      loadMatrix(); return;
    }
    if (S.fm.error) { main.innerHTML = `<div class="empty">${esc(S.fm.error)}</div>`; return; }
    const p = pickFactors();
    const types = [...new Set(S.fm.types)];
    main.innerHTML = `<div class="panel" style="height:100%"><h3>${title} <span class="chip">${p.labels.length} of ${S.fm.n} factors</span>
      <span class="dim" style="font-weight:400">The model's factor covariance${kind === 'cov' ? ', ' + unit : ''}; hover a cell for the pair</span></h3>
      ${controls}<select id="cfilter"><option value="held" ${p.filter === 'held' ? 'selected' : ''}>Factors held in the book</option>
        <option value="all" ${p.filter === 'all' ? 'selected' : ''}>All factors</option>
        ${types.map(t => `<option value="${esc(t)}" ${p.filter === t ? 'selected' : ''}>${esc(t)}</option>`).join('')}</select></div>
      <div class="body" id="fmap"></div></div>`;
    keep('fmap', Charts.heatmap($('#fmap'), { labels: p.labels, groups: p.groups, cov: p.cov, kind, fmtCov }));
    return;
  }

  if (!c) {
    main.innerHTML = `<div class="panel" style="height:100%"><h3>${title} <span class="chip">${inv}</span></h3>${controls}</div>
      <div class="empty">Calculating correlations...</div></div>`; return;
  }
  const labels = c.labels || c.tickers, n = labels.length;
  const vert = labels.some(t => t.length > 7);
  const big = Math.max(...c.cov.flat().map(Math.abs), 1e-12);
  const colour = (v, i, j) => {
    const t = kind === 'cov' ? Math.pow(Math.abs(c.cov[i][j]) / big, 0.35) : Math.abs(v);
    return v >= 0 ? `rgba(31,138,60,${0.08 + 0.92 * t})` : `rgba(176,42,42,${0.08 + 0.92 * t})`; };
  const cell = (i, j) => kind === 'cov' ? fmtCov(c.cov[i][j]) : nf(c.matrix[i][j], 2);
  main.innerHTML = `<div class="panel" style="height:100%"><h3>${title} <span class="chip">${fi ? 'Overweight/Underweight' : 'Long/Short'}</span>
    <span class="chip">${c.shown} of ${c.total} ${fi ? 'risk entities' : 'positions'}, largest by ${fi ? 'active weight' : 'value'}</span>
    <span class="dim" style="font-weight:400">${fi ? 'Predicted correlations of risk entities from the model, factor and specific' :
      'Predicted asset correlations from the model, factor and specific'}${kind === 'cov' ? ' (' + unit + ')' : ''}</span></h3>
    ${controls}</div>
    <div class="body"><table class="t heat"><thead><tr><th></th>${labels.map(t => `<th class="${vert ? 'vh' : ''}" title="${esc(t)}">${esc(t)}</th>`).join('')}</tr></thead><tbody>
    ${c.matrix.map((row, i) => `<tr><th class="rowh" title="${esc(labels[i])}">${esc(labels[i].length > 36 ? labels[i].slice(0, 35) + '…' : labels[i])}</th>${row.map((v, j) => i === j && kind === 'corr' ? '<td style="background:#000"></td>' :
      `<td style="background:${colour(v, i, j)}" title="${esc(labels[i])} / ${esc(labels[j])}: correlation ${nf(v, 2)}, covariance ${fmtCov(c.cov[i][j])}">${cell(i, j)}</td>`).join('')}</tr>`).join('')}
    </tbody></table></div></div>`;
}

/* ---------- single stock */
function renderStock(main) {
  const s = S.stock;
  if (!s) { main.innerHTML = `<div class="empty"><div style="font-size:15px;color:#fff">Single Stocks</div>
    <div>Search a ticker in the box at the top.</div></div>`; return; }
  const i = s.info;
  const facs = s.factors, withHist = Object.keys(s.loadings);
  if (!S.stockFactor) S.stockFactor = withHist.find(k => facs.find(f => f.name === k && f.group === 'Style')) || withHist[0];
  const maxL = Math.max(...facs.map(f => Math.abs(f.loading)), 1e-9);
  main.innerHTML = `<div style="display:grid;grid-template-columns:330px 1fr 1fr;grid-template-rows:1fr 1fr;gap:4px;height:100%">
    <div class="panel" style="grid-row:1/3"><h3>${esc(i.ticker)} <span class="chip">${esc(i.exchange)}</span></h3>
      <div class="body" style="padding:8px"><div style="font-size:14px;color:#fff;margin-bottom:8px">${esc(i.name)}</div>
      <div class="kv"><span>Country</span><span>${esc(i.country)}</span><span>Currency</span><span>${esc(i.currency)}</span>
      <span>Asset class</span><span>${esc(i.asset_class)}</span><span>Price</span><span>${nf(i.price, 2)}</span>
      <span>Market cap ($B)</span><span>${nf(i.market_cap_usd / 1e9, 1)}</span><span>20d ADV ($M)</span><span>${nf(i.adv_usd / 1e6, 1)}</span>
      <span>1D return</span><span class="${sgn(i.day_return)}">${nf(i.day_return, 2)}%</span>
      <span>Total risk (ann.)</span><span>${nf(i.total_risk, 1)}%</span><span>Factor risk</span><span>${nf(i.factor_risk, 1)}%</span>
      <span>Specific risk</span><span>${nf(i.specific_risk, 1)}%</span><span>% idio var</span><span>${pct((i.specific_risk / i.total_risk) ** 2, 0)}</span>
      <span>Predicted beta</span><span>${nf(i.beta, 2)}</span><span>Estimation universe</span><span>${i.estimation === '*' ? 'Yes' : 'No'}</span></div></div></div>
    <div class="panel"><h3>Cumulative Return <span class="chip">1Y, ${esc(i.ticker)}</span></h3><div class="body" id="sk-ret"></div></div>
    <div class="panel"><h3>Factor Loading History <select id="sk-factor">${withHist.map(k =>
      `<option ${k === S.stockFactor ? 'selected' : ''}>${esc(k)}</option>`).join('')}</select></h3><div class="body" id="sk-load"></div></div>
    <div class="panel" style="grid-column:2/4"><h3>Factor Loadings</h3><div class="body"><table class="t"><thead><tr>
      <th class="left">Factor</th><th>Type</th><th>Loading (z-score)</th><th>Ann. Factor Vol (%)</th></tr></thead><tbody>
      ${facs.map(f => `<tr><td>${esc(f.name.charAt(0) + f.name.slice(1).toLowerCase())}</td><td class="c">${esc(f.group)}</td>
        <td class="n" style="${f.loading >= 0 ? `background:rgba(31,138,60,${0.15 + 0.85 * Math.abs(f.loading) / maxL})` : `background:rgba(176,42,42,${0.15 + 0.85 * Math.abs(f.loading) / maxL})`}">${nf(f.loading, 2)}</td>
        <td class="n">${nf(f.vol, 1)}%</td></tr>`).join('')}</tbody></table></div></div></div>`;
  S.charts.push(Charts.line($('#sk-ret'), { dates: s.dates, series: [{ name: i.ticker, color: '#ffffff',
    type: 'area', values: s.cumulative_return }], fmt: v => nf(v, 1) + '%' }));
  if (S.stockFactor) S.charts.push(Charts.line($('#sk-load'), { dates: s.loading_dates,
    series: [{ name: S.stockFactor, color: '#2f7ff0', type: 'area', values: s.loadings[S.stockFactor] }],
    fmt: v => nf(v, 2) }));
}

/* ---------- factor research */
function renderFactors(main) {
  if (!S.fac) { main.innerHTML = '<div class="empty">Loading factor returns...</div>'; loadFactors(); return; }
  const fs = S.fac.factors, sel = new Set(S.facSel || []);
  const cell = v => `<td class="n ${sgn(v)}">${v == null ? '' : nf(v, 2) + '%'}</td>`;
  main.innerHTML = `<div style="display:grid;grid-template-columns:560px 1fr;gap:4px;height:100%">
    <div class="panel"><h3>Factors <span class="chip">${esc(S.model)} as of ${esc(S.fac.last)}</span></h3>
      <div class="body"><table class="t"><thead><tr><th></th><th class="left">Factor</th><th>Type</th><th>1D</th><th>1W</th><th>1M</th><th>3M</th><th>YTD</th><th>1Y</th><th>Ann. Vol</th></tr></thead><tbody>
      ${fs.map(f => `<tr><td><input type="checkbox" data-fsel="${esc(f.name)}" ${sel.has(f.name) ? 'checked' : ''}></td>
        <td>${esc(f.name.charAt(0) + f.name.slice(1).toLowerCase())}</td><td class="c">${esc(f.group)}</td>
        ${cell(f['1D'])}${cell(f['1W'])}${cell(f['1M'])}${cell(f['3M'])}${cell(f.YTD)}${cell(f.Range)}
        <td class="n">${nf(f.Vol, 1)}%</td></tr>`).join('')}</tbody></table></div></div>
    <div style="display:grid;grid-template-rows:1fr 1fr;gap:4px;min-height:0">
      <div class="panel"><h3>Cumulative Factor Returns <span class="chip">1Y</span></h3><div class="body" id="fr-chart"></div></div>
      <div class="panel"><h3>Factor Correlation <span class="chip">from the model covariance</span></h3><div class="body" id="fr-corr"></div></div></div></div>`;
  const chosen = [...sel];
  S.charts.push(Charts.line($('#fr-chart'), { dates: S.fac.dates, fmt: v => nf(v, 1) + '%',
    series: chosen.map((n, i) => ({ name: n.charAt(0) + n.slice(1).toLowerCase(),
      color: Charts.PALETTE[i % Charts.PALETTE.length], type: 'line', values: S.fac.cumulative[n] })) }));
  const idx = chosen.map(n => S.fac.names.indexOf(n)).filter(i => i >= 0);
  const colour = v => v >= 0 ? `rgba(31,138,60,${0.08 + 0.92 * v})` : `rgba(176,42,42,${0.08 + 0.92 * -v})`;
  $('#fr-corr').innerHTML = idx.length ? `<table class="t heat"><thead><tr><th></th>${idx.map(i =>
    `<th>${esc(S.fac.names[i].slice(0, 7))}</th>`).join('')}</tr></thead><tbody>${idx.map(i =>
    `<tr><th class="rowh">${esc(S.fac.names[i])}</th>${idx.map(j => i === j ? '<td style="background:#000"></td>' :
      `<td style="background:${colour(S.fac.correlation[i][j])}">${nf(S.fac.correlation[i][j], 2)}</td>`).join('')}</tr>`).join('')}</tbody></table>`
    : '<div class="empty">Tick factors on the left</div>';
}

/* ---------- modals and input */
function modal(html, onReady) {
  const root = $('#modal-root');
  root.innerHTML = `<div class="modal"><div class="box">${html}</div></div>`;
  root.firstChild.addEventListener('mousedown', e => { if (e.target === root.firstChild) closeModal(); });
  onReady && onReady($('.box', root));
}
const closeModal = () => { $('#modal-root').innerHTML = ''; };

function parseLines(text) {
  const out = [];
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim(); if (!line) continue;
    const p = line.split(/[,\t;]+/).map(x => x.trim());
    const v = parseFloat(p[1]);
    if (p[0] && !isNaN(v)) out.push({ ticker: p[0].toUpperCase(), value: v });
  }
  return out;
}

function parseCsv(text) {
  const lines = text.split(/\r?\n/).filter(l => l.trim());
  if (!lines.length) return [];
  const head = lines[0].split(/[,;\t]/).map(h => h.trim().toUpperCase());
  const col = names => head.findIndex(h => names.includes(h));
  const iT = col(['TICKER', 'SYMBOL']), iA = col(['AXIOMAID', 'AXIOMA_ID', 'ID', 'IDS']);
  const iMM = col(['NET_INVESTED_MM', 'NET_INVESTED', 'NET INVESTED ($M)', 'VALUE_MM', 'POSITION_MM']);
  const iMV = col(['MARKET_VALUE', 'MV', 'VALUE', 'NOTIONAL']);
  const iQ = col(['QUANTITY', 'SHARES', 'NOMINAL']);
  const iW = col(['WEIGHT', 'WEIGHTS']);
  if (iT < 0 && iA < 0) throw new Error('The file needs a TICKER or AXIOMAID column');
  if (iMM < 0 && iMV < 0 && iQ < 0 && iW < 0) throw new Error('The file needs NET_INVESTED_MM, MARKET_VALUE, QUANTITY or WEIGHT');
  const out = [];
  for (const line of lines.slice(1)) {
    const c = line.split(/[,;\t]/).map(x => x.trim());
    const num = i => i < 0 || c[i] === '' ? NaN : parseFloat(c[i]);
    const b = { ticker: iT >= 0 ? c[iT].toUpperCase() : null, axiomaid: iA >= 0 && c[iA] ? c[iA] : null };
    if (!isNaN(num(iMM))) b.value = num(iMM);
    else if (!isNaN(num(iMV))) b.value = num(iMV) / 1e6;
    else if (!isNaN(num(iW))) b.value = num(iW) * S.aum;
    else if (!isNaN(num(iQ))) { b.quantity = num(iQ); b.value = 0; }
    else continue;
    if (b.ticker || b.axiomaid) out.push(b);
  }
  return out;
}

function setBook(rows) {
  S.book = rows; S.old = S.side ? JSON.parse(JSON.stringify(rows)) : null;
  S.stressSel = null; schedule(); render();
}
function addToBook(rows) {
  const by = new Map(S.book.map(b => [b.ticker || b.axiomaid, b]));
  rows.forEach(r => { const k = r.ticker || r.axiomaid; if (by.has(k)) by.get(k).value += r.value; else S.book.push(r); });
  schedule(); render();
}

/* ---------- events */
document.addEventListener('click', e => {
  const t = e.target;
  const bas = t.closest('[data-basis]');
  if (bas) { S.basis = bas.dataset.basis; schedule(); render(); return; }
  if (t.closest('#b-demo, #b-demo2')) { setBook(parseLines(DEMO)); return; }
  if (t.closest('#b-clear')) { setBook([]); return; }
  if (t.closest('#b-upload')) { $('#file').click(); return; }
  if (t.closest('#b-export')) return exportCsv();
  if (t.closest('#t-quick, #b-quick2')) return quickAdd();
  if (t.closest('#t-add')) return addAsset();
  if (t.closest('#sw-side')) {
    S.side = !S.side; S.old = S.side ? JSON.parse(JSON.stringify(S.book)) : null;
    S.oldData = S.side ? S.data : null; render(); schedule(); return; }
  if (t.closest('#cache-btn')) return cacheModal();
  const cv = t.closest('[data-cview]');
  if (cv) { S.cview = cv.dataset.cview; renderMain(); return; }
  const ck = t.closest('[data-ckind]');
  if (ck) { S.ckind = ck.dataset.ckind; renderMain(); return; }
  if (FI.click(t)) return;
  const nav = t.closest('#nav-tabs a');
  if (nav) { S.view = nav.dataset.view; render(); if (S.view === 'factors' && !S.fac) loadFactors(); return; }
  const sub = t.closest('#subviews a');
  if (sub) { S.sub = sub.dataset.sub; renderNav(); renderMain(); loadSecondary(); return; }
  const th = t.closest('th[data-sort]');
  if (th && !t.closest('select')) { const c = th.dataset.sort;
    S.sort = S.sort && S.sort.col === c ? (S.sort.dir === -1 ? { col: c, dir: 1 } : null) : { col: c, dir: -1 };
    renderTable(); return; }
  const gr = t.closest('tr[data-group]');
  if (gr) { const k = gr.dataset.group; S.open[k] = !S.open[k]; renderTable(); return; }
  const del = t.closest('[data-del]');
  if (del) { const id = del.dataset.del; const r = S.data.positions.find(p => p.axiomaid === id);
    S.book = S.book.filter(b => (b.axiomaid || '') !== id && (b.ticker || '') !== (r ? r.ticker : '')); schedule(); render(); return; }
  const ed = t.closest('td[data-edit]');
  if (ed && !ed.querySelector('input')) return editCell(ed);
  const pm = t.closest('[data-perf]');
  if (pm) { S.perfMode = pm.dataset.perf; renderPerfShell(); if (S.perf) drawPerf(); return; }
  const pr = t.closest('[data-preset]');
  if (pr) { S.preset = pr.dataset.preset; S.range = null; S.perf = null; renderPerfShell(); loadPerf(); return; }
  const sc = t.closest('tr[data-sc]');
  if (sc) { S.stressSel = S.stress.find(s => s.name === sc.dataset.sc); S.stressAssets = null; renderStress($('#main')); loadStressAssets(); return; }
  const st = t.closest('[data-stab]');
  if (st) { S.stressTab = st.dataset.stab; renderStress($('#main')); return; }
  if (t.closest('#st-add')) return addScenario();
});

document.addEventListener('change', e => {
  const t = e.target;
  if (t.id === 'cfilter') { S.cfilter = t.value; renderMain(); return; }
  if (FI.change(t)) return;
  if (t.id === 'model') { S.model = t.value; const m = S.models.find(x => x.model === S.model);
    // stepping through the list with the keyboard fires one change per option,
    // so wait until it stops before reloading and redrawing the whole screen
    S.date = m ? m.latest : S.date; S.fac = null; S.stock = null; S.facSel = null; S.range = null;
    S.fm = null; renderNav(); renderToolbar(); schedule(700); }
  else if (t.id === 'date') { S.date = t.value; S.range = null; S.fac = null; schedule(); }
  else if (t.id === 'aum') { S.aum = parseFloat(t.value) || 1000; schedule(); }
  else if (t.id === 'groupby') { S.groupBy = t.value; persist(); renderTable(); if (S.perfMode === 'group') loadPerf(); }
  else if (t.id === 'addmetric' && t.value) { S.metrics.push(t.value); persist(); renderTable(); }
  else if (t.id === 'xy-x') { S.xy.x = t.value; renderViz(); }
  else if (t.id === 'xy-y') { S.xy.y = t.value; renderViz(); }
  else if (t.id === 'xy-s') { S.xy.size = t.value; renderViz(); }
  else if (t.id === 'r-start' || t.id === 'r-end') {
    S.range = { start: $('#r-start').value, end: $('#r-end').value }; S.perf = null; loadPerf(); }
  else if (t.id === 'sk-factor') { S.stockFactor = t.value; renderStock($('#main')); }
  else if (t.dataset && t.dataset.fsel) {
    const set = new Set(S.facSel || []); t.checked ? set.add(t.dataset.fsel) : set.delete(t.dataset.fsel);
    S.facSel = [...set]; renderFactors($('#main')); }
  else if (t.id === 'file' && t.files[0]) {
    const rd = new FileReader();
    rd.onload = () => { try { setBook(parseCsv(rd.result)); } catch (err) { setStatus('err', err.message); } t.value = ''; };
    rd.readAsText(t.files[0]);
  }
});

function editCell(td) {
  const id = td.dataset.edit;
  const cur = S.data.positions.find(p => p.axiomaid === id);
  const row = cur || (S.oldData && S.oldData.positions.find(p => p.axiomaid === id));
  if (!row) return;
  const input = document.createElement('input');
  input.value = cur ? nf(cur.value / 1e6, 1).replace(/,/g, '') : '0';
  td.textContent = ''; td.appendChild(input); input.focus(); input.select();
  const done = commit => {
    if (commit) {
      const v = parseFloat(input.value);
      if (!isNaN(v)) { const b = S.book.find(x => (x.axiomaid || '') === id || (x.ticker || '') === row.ticker);
        if (b) { b.value = v; b.quantity = null; } else S.book.push({ ticker: row.ticker, axiomaid: id, value: v });
        schedule(); }
    }
    renderTable();
  };
  input.addEventListener('keydown', e => { if (e.key === 'Enter') done(true); if (e.key === 'Escape') done(false); });
  input.addEventListener('blur', () => done(true));
}

function quickAdd() {
  modal(`<h4>Quick Add</h4><div class="dim" style="margin-bottom:6px">One position per line: ticker, net invested in $M (negative for a short)</div>
    <textarea id="qa" placeholder="AAPL, 25&#10;MSFT, -10"></textarea>
    <div class="row"><button id="qa-cancel">Cancel</button><button class="primary" id="qa-ok">Add</button></div>`, box => {
    $('#qa-cancel', box).onclick = closeModal;
    $('#qa-ok', box).onclick = () => { addToBook(parseLines($('#qa', box).value)); closeModal(); };
    $('#qa', box).focus();
  });
}
function addAsset() {
  modal(`<h4>Add Asset</h4><div style="display:flex;gap:8px;position:relative">
    <input id="aa-t" placeholder="Ticker" style="flex:1" autocomplete="off"><input id="aa-v" placeholder="Net invested ($M)" style="width:140px">
    </div><div id="aa-s" class="suggest" style="position:static;width:100%;margin-top:4px"></div>
    <div class="row"><button id="aa-cancel">Cancel</button><button class="primary" id="aa-ok">Add</button></div>`, box => {
    $('#aa-cancel', box).onclick = closeModal;
    const t = $('#aa-t', box); t.focus();
    t.oninput = async () => { if (t.value.length < 1) return;
      const r = await (await fetch(`/api/search?model=${S.model}&date=${S.date}&q=${encodeURIComponent(t.value)}`)).json();
      $('#aa-s', box).innerHTML = r.map(x => `<div data-pick="${esc(x.ticker)}"><b>${esc(x.ticker)}</b>${esc(x.name)} <i>${esc(x.country)}</i></div>`).join('');
      $$('[data-pick]', box).forEach(d => d.onclick = () => { t.value = d.dataset.pick; $('#aa-v', box).focus(); }); };
    $('#aa-ok', box).onclick = () => { const v = parseFloat($('#aa-v', box).value);
      if (t.value && !isNaN(v)) { addToBook([{ ticker: t.value.toUpperCase(), value: v }]); closeModal(); } };
  });
}
function addScenario() {
  modal(`<h4>Add Stress Scenario</h4><div style="display:grid;grid-template-columns:90px 1fr;gap:8px;align-items:center">
    <span>Name</span><input id="sc-n" value="Custom scenario"><span>Start</span><input type="date" id="sc-s" style="color-scheme:dark">
    <span>End</span><input type="date" id="sc-e" style="color-scheme:dark"></div>
    <div class="row"><button id="sc-cancel">Cancel</button><button class="primary" id="sc-ok">Run</button></div>`, box => {
    $('#sc-cancel', box).onclick = closeModal;
    $('#sc-ok', box).onclick = () => { const n = $('#sc-n', box).value, s = $('#sc-s', box).value, e = $('#sc-e', box).value;
      if (s && e) { closeModal(); S.stressSel = null; loadStress({ name: n, start: s, end: e }); } };
  });
}
async function cacheModal() {
  const r = await (await fetch('/api/cache')).json();
  modal(`<h4>Session cache</h4><div class="dim" style="margin-bottom:8px">Held in the memory of the server only.
    It is freed when the server stops or you clear it. Nothing is written to disk.</div>
    <div class="kv"><span>Model data</span><span>${r.entries.model || 0}</span><span>Analyses</span><span>${r.entries.analysis || 0}</span>
    <span>Histories</span><span>${r.entries.history || 0}</span><span>Hits / misses</span><span>${r.hits} / ${r.misses}</span>
    <span>Compute time saved</span><span>${r.seconds_saved}s</span></div>
    <div class="row"><button id="cc-clear" class="danger">Clear cache</button><button id="cc-close">Close</button></div>`, box => {
    $('#cc-close', box).onclick = closeModal;
    $('#cc-clear', box).onclick = async () => { await fetch('/api/cache/clear', { method: 'POST' }); closeModal();
      S.perf = S.stress = S.corr = S.fac = null; refresh(); };
  });
}
function exportCsv() {
  if (!S.data) return;
  const cols = ['ticker', 'name', 'sector', 'industry', 'country', 'value', 'pct_gross', 'pct_total_var', 'pct_idio_var',
    'pct_factor_var', 'specific_risk', 'total_risk', 'beta', 'mctr'];
  const lines = [cols.join(',')].concat(S.data.positions.map(r => cols.map(c => JSON.stringify(r[c] ?? '')).join(',')));
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([lines.join('\n')], { type: 'text/csv' }));
  a.download = 'positions.csv'; a.click();
}

/* ---------- search box */
let searchTimer = null;
$('#search').addEventListener('input', e => {
  clearTimeout(searchTimer);
  const q = e.target.value.trim(), box = $('#suggest');
  if (!q || !S.date) { box.classList.add('hidden'); return; }
  searchTimer = setTimeout(async () => {
    try {
      const r = await (await fetch(`/api/search?model=${encodeURIComponent(S.model)}&date=${S.date}&q=${encodeURIComponent(q)}`)).json();
      box.innerHTML = r.map(x => `<div data-ticker="${esc(x.ticker)}"><b>${esc(x.ticker)}</b>${esc(x.name)} <i>${esc(x.country)}</i></div>`).join('');
      box.classList.toggle('hidden', !r.length);
    } catch (err) { box.classList.add('hidden'); }
  }, 150);
});
$('#search').addEventListener('keydown', e => {
  if (e.key === 'Enter') { const first = $('#suggest div'); pickTicker(first ? first.dataset.ticker : e.target.value.trim().toUpperCase()); }
});
$('#suggest').addEventListener('click', e => { const d = e.target.closest('[data-ticker]'); if (d) pickTicker(d.dataset.ticker); });
document.addEventListener('mousedown', e => { if (!e.target.closest('.search')) $('#suggest').classList.add('hidden'); });
function pickTicker(t) {
  $('#suggest').classList.add('hidden'); $('#search').value = '';
  S.view = 'stock'; renderNav(); loadStock(t); renderMain();
}

/* ---------- start */
async function start() {
  render();
  try {
    const { json } = await api('/api/models');
    S.models = json.filter(m => m.latest);
    $('#model').innerHTML = S.models.map(m => `<option value="${esc(m.model)}">${esc(m.model)}</option>`).join('');
    if (!S.models.find(m => m.model === S.model)) S.model = (S.models[0] || {}).model;
    $('#model').value = S.model;
    const m = S.models.find(x => x.model === S.model);
    if (!S.date || S.date > m.latest) S.date = m.latest;
    setStatus('ok', `Connected, ${S.models.length} models`);
    render();
    if (isFi() ? S.fi.book.length : S.book.length) refresh();
  } catch (e) { setStatus('err', 'Could not reach the server: ' + e.message); }
}
start();
