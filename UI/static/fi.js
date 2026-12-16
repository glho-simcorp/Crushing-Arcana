/* The fixed income part of the terminal: AXGFIM, the Axioma Global Fixed Income
   Model. A book is a portfolio and a benchmark side by side (market values
   in $M), risk is shown active (portfolio less benchmark) or absolute, and
   specific risk is always shown per risk entity, never per bond. The shared
   parts (state S, api, formats, Charts, correlation view) are in app.js. */
'use strict';

const FI = (() => {
  const F = () => S.fi;

  const GROUPS = { entity: 'Risk Entity', '': 'None (bonds)', currency: 'Currency',
    rating: 'Rating', sector: 'Sector', category: 'Asset Category', country: 'Country of Risk' };
  const XYK = { pct_specific_var: '% Specific Var of Book Var', pct_factor_var: '% Factor Var of Book Var',
    pct_total_var: '% Total Var of Book Var', act: 'Active Weight (%)', pf: 'Portfolio Weight (%)',
    bm: 'Benchmark Weight (%)', oad: 'Duration (OAD)', oasd: 'Spread Duration (OASD)', oas: 'OAS (bp)',
    specific_vol: 'Specific Vol (%)' };
  const FAMILY_COLOR = { Rates: '#3a7bd5', Credit: '#d9822b', Inflation: '#9b6bd6', Currency: '#3aa656',
    Vega: '#8a8a92', Specific: '#d4b44a' };
  const DEMO_NOTE = 'A sample portfolio and benchmark built from the bonds of the model, not real holdings';

  const payload = () => ({ date: S.date, basis: F().basis,
    holdings: F().book.map(b => ({ isin: b.isin || null, instrument_id: b.instrument_id || null,
      value: (b.value || 0) * 1e6, bench: (b.bench || 0) * 1e6 })) });

  /* ---------- loading */
  async function refresh() {
    persist();
    const token = ++S.token, f = F();
    if (!S.date || !f.book.length) { f.data = f.corr = f.dur = null; render(); return; }
    f.data = null; render();
    try {
      const out = await api('/api/fi/analyze', payload());
      if (token !== S.token) return;
      f.data = out.json; f.corr = f.dur = null;
      report('Analysis', out.json.info, out.ms);
      render(); secondary();
    } catch (e) { f.data = null; $('#main').innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
  }

  function secondary() {
    const f = F();
    if (!f.data) return;
    if (S.sub === 'corr' && !f.corr) loadCorr();
    if (S.sub === 'fi' && !f.dur) loadDur();
  }

  async function loadCorr() {
    const token = S.token;
    try {
      const out = await api('/api/fi/correlation', payload());
      if (token !== S.token) return;
      F().corr = out.json.data; report('Correlation', out.json.info, out.ms); renderMain($('#main'));
    } catch (e) { $('#main').innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
  }

  async function loadDur() {
    const token = S.token;
    try {
      const out = await api('/api/fi/durations', payload());
      if (token !== S.token) return;
      F().dur = out.json.data; report('Duration tables', out.json.info, out.ms); renderMain($('#main'));
    } catch (e) { $('#main').innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
  }

  async function loadDemo() {
    setStatus('busy', 'Building the demo book, the first time loads the model (about a minute)...');
    try {
      const out = await api(`/api/fi/demo?date=${S.date}`);
      F().book = out.json.holdings.map(h => ({ isin: h.isin, instrument_id: h.instrument_id,
        value: h.value / 1e6, bench: h.bench / 1e6 }));
      F().demo = true; S.stressSel = null; refresh();
    } catch (e) { setStatus('err', e.message); }
  }

  /* ---------- toolbar */
  function toolbar(tb) {
    const f = F(), m = S.models.find(x => x.model === S.model) || {};
    tb.innerHTML = `
      <button class="book">Portfolio vs Benchmark</button>
      <div class="seg" title="Contributions to the risk of the portfolio less the benchmark, or of the portfolio">
        <button data-fbasis="active" class="${f.basis === 'active' ? 'active' : ''}">Active Risk</button>
        <button data-fbasis="absolute" class="${f.basis === 'absolute' ? 'active' : ''}">Absolute Risk</button></div>
      <label>Time Machine <input type="date" id="date" value="${S.date || ''}" style="color-scheme:dark"></label>
      <button id="fi-upload">Upload Holdings</button>
      <button id="fi-demo">Load Demo Book</button>
      <button id="fi-quick">Quick Add</button>
      <button class="danger" id="fi-clear">Delete Book</button>
      <button id="fi-export">Reports (CSV)</button>
      <input type="file" id="fi-file" accept=".csv,.txt" class="hidden">
      <span class="spacer"></span>
      <span class="dim">${f.demo ? esc(DEMO_NOTE) : esc(m.description || '')}</span>`;
  }

  /* ---------- screens */
  function renderMain(main) {
    const f = F();
    if (!f.book.length) {
      main.innerHTML = `<div class="empty"><div style="font-size:15px;color:#fff">Build a book</div>
        <div>Upload a CSV of bonds (ISIN, portfolio and benchmark market value in $M), use Quick Add,<br>
        or load the demo book to see the workspace.</div>
        <div><button class="primary" id="fi-demo2">Load Demo Book</button>
        <button id="fi-quick2">Quick Add</button></div></div>`;
      return;
    }
    if (!f.data) {
      main.innerHTML = '<div class="empty">Calculating... the first request for the model loads its covariance and the bonds, then it is kept in memory.</div>';
      return;
    }
    if (S.sub === 'corr') return renderCorr(main);
    if (S.sub === 'fi') return renderDur(main);
    main.innerHTML = `<div class="grid3">
      <div class="panel p-table" id="pt"></div>
      <div class="panel" id="psum"></div>
      <div class="panel" id="pperf"></div>
      <div class="panel" id="pfac"></div>
      <div class="panel" id="pviz"></div></div>`;
    renderTable(); renderSummary(); renderRisk(); renderFactors(); renderViz();
  }

  /* ---------- positions: risk entities, opening into their bonds */
  const COLS = ['name', 'currency', 'rating', 'pf', 'bm', 'act', 'oad', 'oasd', 'oas',
    'pct_total_var', 'pct_factor_var', 'pct_specific_var'];
  const LABEL = { name: 'Name', currency: 'Ccy', rating: 'Rating', pf: 'Portfolio %', bm: 'Benchmark %',
    act: 'Active %', oad: 'OAD', oasd: 'OASD', oas: 'OAS (bp)', pct_total_var: '% Total Var',
    pct_factor_var: '% Factor Var', pct_specific_var: '% Specific Var (entity)' };

  const absW = r => Math.abs(r.pf || 0) + Math.abs(r.bm || 0);
  function aggregate(label, members) {
    const sum = k => members.reduce((a, r) => a + (r[k] || 0), 0);
    const avg = k => { let s = 0, t = 0;
      members.forEach(r => { if (r[k] != null && isFinite(r[k]) && absW(r) > 0) { s += r[k] * absW(r); t += absW(r); } });
      return t ? s / t : null; };
    const common = k => { const c = {}; members.forEach(r => { if (r[k]) c[r[k]] = (c[r[k]] || 0) + absW(r); });
      const e = Object.entries(c).sort((a, b) => b[1] - a[1]); return e.length ? e[0][0] : ''; };
    return { label, n: members.length, members, pf: sum('pf'), bm: sum('bm'), act: sum('act'),
      oad: avg('oad'), oasd: avg('oasd'), oas: avg('oas'), currency: common('currency'), rating: common('rating'),
      pct_total_var: sum('pct_total_var'), pct_factor_var: sum('pct_factor_var'),
      pct_specific_var: sum('pct_specific_var') };
  }

  function renderTable() {
    const box = $('#pt'); if (!box) return;
    const f = F(), d = f.data, s = f.sort;
    const val = (r, c) => c === 'name' ? (r.label || r.name) : r[c];
    const sorted = (rows) => {
      const key = s ? s.col : null;
      return [...rows].sort((a, b) => {
        if (!key) return Math.abs(b.pct_total_var) - Math.abs(a.pct_total_var);
        const x = val(a, key), y = val(b, key);
        if (x == null) return 1; if (y == null) return -1;
        return (typeof x === 'string' ? x.localeCompare(y) : x - y) * s.dir; });
    };
    const fmt = (c, r, isGroup) => {
      const v = r[c];
      if (c === 'name') return isGroup ? `<td title="${esc(r.label)}">${r.open ? '&#9662;' : '&#9656;'} ${esc(String(r.label).slice(0, 34))} <span class="dim">(${r.n})</span></td>` :
        `<td title="${esc(r.name)} ${esc(r.isin || '')}">${esc((r.name || '').slice(0, 30))}<a class="x" data-fdel="${esc(r.id)}" title="Remove">&times;</a></td>`;
      if (c === 'currency' || c === 'rating') return `<td class="c">${esc(v || '')}</td>`;
      if (c === 'pf' || c === 'bm') return `<td class="n invest">${pct(v, 2)}</td>`;
      if (c === 'act') return `<td class="n delta ${sgn(v)}">${pct(v, 2)}</td>`;
      if (c === 'oad' || c === 'oasd') return `<td class="n">${v == null ? '' : nf(v, 2)}</td>`;
      if (c === 'oas') return `<td class="n">${v == null ? '' : nf(v, 0)}</td>`;
      // specific risk lives with the risk entity, a bond shows none
      if (c === 'pct_specific_var') return isGroup ? `<td class="n">${pct(v, 2)}</td>` : '<td></td>';
      return `<td class="n">${v == null ? '' : pct(v, 2)}</td>`;
    };
    const all = aggregate('Total', d.bonds);
    all.open = false;
    let body = `<tr class="total">${COLS.map(c => c === 'name' ? '<td>0 &nbsp; Total</td>' :
      (c === 'currency' || c === 'rating') ? '<td></td>' : fmt(c, all, true)).join('')}</tr>`;
    if (f.group) {
      const key = f.group, map = new Map();
      d.bonds.forEach(r => { const k = r[key] || 'n/a'; (map.get(k) || map.set(k, []).get(k)).push(r); });
      sorted([...map].map(([k, m]) => { const g = aggregate(k, m); g.open = f.open[k]; return g; })).forEach(g => {
        body += `<tr class="group" data-fgroup="${esc(g.label)}">${COLS.map(c => fmt(c, g, true)).join('')}</tr>`;
        if (g.open) sorted(g.members).forEach(r => { body += `<tr>${COLS.map(c => fmt(c, r, false)).join('')}</tr>`; });
      });
    } else {
      sorted(d.bonds).forEach(r => { body += `<tr>${COLS.map(c => fmt(c, r, false)).join('')}</tr>`; });
    }
    const head = COLS.map(c => `<th class="${c === 'name' ? 'left' : ''}" data-fsort="${c}">${esc(LABEL[c])}${
      s && s.col === c ? (s.dir > 0 ? ' &#9650;' : ' &#9660;') : ''}</th>`).join('');
    const unresolved = d.unresolved.length ? `<div class="msg">Not used: ${d.unresolved.slice(0, 8).map(u =>
      `${esc(u.name)} (${esc(u.reason)})`).join(', ')}${d.unresolved.length > 8 ? ` and ${d.unresolved.length - 8} more` : ''}</div>` : '';
    box.innerHTML = `<h3>Portfolio 1 <span class="grow"></span>
        <select id="fi-groupby" title="Group by">${Object.entries(GROUPS).map(([k, v]) =>
          `<option value="${k}" ${f.group === k ? 'selected' : ''}>Group By: ${esc(v)}</option>`).join('')}</select>
        <span class="chip">${d.summary.pf.positions} bonds</span></h3>
      <div class="ctrl dim">Specific risk is shown per risk entity: the bonds of one entity share it, so a bond has no share of its own.</div>
      ${unresolved}
      <div class="body"><table class="t"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
  }

  /* ---------- summary */
  function renderSummary() {
    const box = $('#psum'); if (!box) return;
    const d = F().data, s = d.summary, act = s.basis === 'active';
    const pc = v => v == null ? '' : nf(v * 100, 1) + '%';
    const n1 = v => v == null ? '' : nf(v, 2);
    const rows = [
      ['Bonds', k => s[k].positions, v => nf(v, 0)],
      ['Risk Entities', k => s[k].entities, v => nf(v, 0)],
      ['Total Risk (% ann.)', k => s[k].vol, v => nf(v, 2), 'hl'],
      ['Factor Risk (% ann.)', k => s[k].factor_vol, v => nf(v, 2), 'sub'],
      ['Specific Risk (% ann.)', k => s[k].specific_vol, v => nf(v, 3), 'sub'],
      ['% Factor Variance', k => s[k].pct_factor, pc],
      ['% Specific Variance', k => s[k].pct_specific, pc],
      ['Duration (OAD, years)', k => s[k].oad, n1, 'big'],
      ['Spread Duration (OASD)', k => s[k].oasd, n1],
      ['Duration x Spread (DTS)', k => s[k].dts, n1],
      ['OAS (bp)', k => k === 'act' ? (s.pf.oas == null || s.bm.oas == null ? null : s.pf.oas - s.bm.oas) : s[k].oas, v => nf(v, 1)],
      ['Yield to Maturity (%)', k => k === 'act' ? (s.pf.ytm == null || s.bm.ytm == null ? null : s.pf.ytm - s.bm.ytm) : s[k].ytm, n1]];
    const line = ([lbl, get, f, kind]) => {
      const cells = ['pf', 'bm', 'act'].map(k => {
        const v = get(k), hide = (k === 'bm' && !d.has_benchmark) || (k === 'act' && !d.has_benchmark) ||
          (k === 'pf' && !d.has_portfolio);
        return `<td class="v ${kind === 'hl' && act === (k === 'act') ? 'hl' : ''} ${k === 'act' ? 'dl' : ''}">${hide || v == null ? '' : f(v)}</td>`; });
      return `<tr><td class="k ${kind === 'big' ? 'keyc' : kind === 'sub' ? 'sub' : ''}">${lbl}</td>${cells.join('')}</tr>`;
    };
    box.innerHTML = `<h3>Summary <span class="grow"></span>
        <span class="chip">${act ? 'Active risk: portfolio less benchmark' : 'Absolute risk of the portfolio'}</span></h3>
      <div class="body"><table class="fisum"><thead><tr><th></th><th>Portfolio</th><th>Benchmark</th><th>Active</th></tr></thead>
        <tbody>${rows.map(line).join('')}</tbody></table>
      <div class="msg dim" style="font-size:10px">Risk is annualized. Weights are shares of each book's market value, a bond's value is
        in its own currency (the model has no exchange rates; the currency factors carry the FX risk).</div></div>`;
  }

  /* ---------- risk decomposition: by factor type, and specific risk per risk entity */
  function bars(rows) {
    const max = Math.max(...rows.map(r => Math.abs(r.v)), 1e-12);
    return rows.map(r => `<div class="bar" title="${esc(r.tip || r.label)}"><span class="lbl">${esc(r.label)}</span>
      <span class="fill" style="width:${Math.max(1, Math.abs(r.v) / max * 52)}%;background:${r.v < 0 ? '#b02a2a' : r.color}"></span>
      <span class="val">${esc(r.text)}</span></div>`).join('');
  }

  function renderRisk() {
    const box = $('#pperf'); if (!box) return;
    const f = F(), d = f.data, s = d.summary, key = s.basis === 'active' ? 'act' : 'pf';
    let rows, note;
    if (f.risk === 'type') {
      rows = d.types.map(t => ({ label: t.label, v: t.pct_var, text: pct(t.pct_var, 1),
        color: FAMILY_COLOR[t.family] || '#888', tip: `${t.factors} factors` }));
      rows.push({ label: 'Specific (all risk entities)', v: s[key].pct_specific || 0,
        text: pct(s[key].pct_specific, 2), color: FAMILY_COLOR.Specific });
      note = `% of ${s.basis === 'active' ? 'active' : 'total'} variance by factor type`;
    } else {
      const list = d.entities.slice(0, 18);
      rows = list.map(e => ({ label: e.entity, v: e.pct_specific_var,
        text: `${pct(e.pct_specific_var, 2)}  |  vol ${nf(e.specific_vol, 3)}%`, color: FAMILY_COLOR.Specific,
        tip: `${e.entity}: ${e.bonds} bonds` }));
      note = `specific risk of each risk entity, % of ${s.basis === 'active' ? 'active' : 'total'} variance | stand-alone vol (% of NAV)`;
    }
    box.innerHTML = `<h3>Risk Decomposition <span class="chip">${esc(s.basis === 'active' ? 'Active' : 'Absolute')}</span>
        <span class="grow"></span><span class="chip">${esc(note)}</span></h3>
      <div class="tabrow"><button data-frisk="type" class="${f.risk === 'type' ? 'active' : ''}">By Factor Type</button>
        <button data-frisk="entity" class="${f.risk === 'entity' ? 'active' : ''}">Specific Risk by Risk Entity</button></div>
      <div class="body" style="padding:4px 6px">${bars(rows)}</div>`;
  }

  /* ---------- factors, by type */
  function renderFactors() {
    const box = $('#pfac'); if (!box) return;
    const f = F(), d = f.data, act = d.basis === 'active';
    const byType = new Map();
    d.factors.forEach(x => { (byType.get(x.type) || byType.set(x.type, []).get(x.type)).push(x); });
    const maxE = Math.max(...d.factors.map(x => Math.abs(x.exp_act)), 1e-9);
    const heat = v => `background:rgba(${v >= 0 ? '31,138,60' : '176,42,42'},${0.12 + 0.88 * Math.min(1, Math.abs(v) / maxE)})`;
    let body = '';
    const total = d.types.reduce((a, t) => a + t.pct_var, 0);
    body += `<tr class="total"><td>Total factor</td><td></td><td></td><td></td><td></td><td class="n">${pct(total, 1)}</td></tr>`;
    d.types.forEach((t, i) => {
      const rows = (byType.get(t.type) || []).sort((a, b) => Math.abs(b.pct_var) - Math.abs(a.pct_var));
      const open = f.open['t:' + t.type] === undefined ? Math.abs(t.pct_var) >= 0.02 : f.open['t:' + t.type];
      body += `<tr class="${['hdr-orange', 'hdr-olive', 'hdr-steel', 'hdr-tan'][i % 4]}" data-ftype="${esc(t.type)}">
        <td>${open ? '&#9662;' : '&#9656;'} ${esc(t.label)} <span class="dim">(${t.factors})</span></td><td></td><td></td><td></td><td></td>
        <td class="n">${pct(t.pct_var, 1)}</td></tr>`;
      if (open) {
        rows.slice(0, 12).forEach(x => {
          const label = x.name || x.factor;
          body += `<tr><td title="${esc(x.name)} (${esc(x.factor)})">${esc(label.length > 40 ? label.slice(0, 26) + '…' + label.slice(-12) : label)}</td>
            <td class="n">${nf(x.exp_pf, 2)}</td><td class="n">${nf(x.exp_bm, 2)}</td>
            <td class="n" style="${heat(x.exp_act)}">${nf(x.exp_act, 2)}</td><td class="n">${nf(x.vol, 2)}%</td>
            <td class="n">${pct(x.pct_var, 2)}</td></tr>`; });
        if (rows.length > 12) body += `<tr><td class="dim" colspan="6">and ${rows.length - 12} more, the smallest by variance share</td></tr>`;
      }
    });
    box.innerHTML = `<h3>Factor Drill Down <span class="grow"></span><span class="chip">${esc(S.model)}</span></h3>
      <div class="tabrow"><button class="active">Core Model</button></div>
      <div class="body"><table class="t"><thead><tr>${['Factor', 'Portfolio', 'Benchmark', 'Active', 'Ann. Vol', act ? '% of Active Var' : '% of Total Var'].map((h, i) =>
        `<th class="${i ? '' : 'left'}">${h}</th>`).join('')}</tr></thead><tbody>${body}</tbody></table>
      <div class="msg dim" style="font-size:10px">Exposure is the return of the book per unit return of the factor (rates: years of duration, credit: mlog-DTS, price scaled).</div></div>`;
  }

  /* ---------- visualize the risk entities */
  function renderViz() {
    const box = $('#pviz'); if (!box) return;
    const f = F();
    const opt = k => Object.entries(XYK).map(([v, t]) => `<option value="${v}" ${v === k ? 'selected' : ''}>${esc(t)}</option>`).join('');
    box.innerHTML = `<h3>Visualize <span class="chip">Risk entities</span></h3>
      <div class="ctrl">X axis: <select id="fxy-x">${opt(f.xy.x)}</select>
        Y axis: <select id="fxy-y">${opt(f.xy.y)}</select>
        Size: <select id="fxy-s">${opt(f.xy.size)}</select></div>
      <div class="body" id="fviz-body"></div>`;
    drawViz();
  }
  function drawViz() {
    const body = $('#fviz-body'); if (!body) return;
    const f = F(), pctKeys = new Set(['pct_specific_var', 'pct_factor_var', 'pct_total_var', 'act', 'pf', 'bm']);
    const val = (r, k) => r[k] == null ? null : pctKeys.has(k) ? r[k] * 100 : r[k];
    const rows = [...f.data.entities].sort((a, b) => Math.abs(b.pct_total_var) - Math.abs(a.pct_total_var)).slice(0, 30);
    const pts = rows.map(r => ({ x: val(r, f.xy.x), y: val(r, f.xy.y), r: Math.abs(val(r, f.xy.size) || 0),
      color: r.act >= 0 ? '#3aa656' : '#c93c3c', label: String(r.entity).slice(0, 18),
      tip: `<b>${esc(r.entity)}</b> (${r.bonds} bonds)<br>${XYK[f.xy.x]}: ${nf(val(r, f.xy.x), 2)}<br>${XYK[f.xy.y]}: ${nf(val(r, f.xy.y), 2)}` }));
    keep('fviz', Charts.scatter(body, { points: pts, xLabel: XYK[f.xy.x], yLabel: XYK[f.xy.y],
      fmtX: v => nf(v, 1), fmtY: v => nf(v, 1) }));
  }

  /* ---------- the Fixed Income tab: hedge level by currency and duration bucket */
  const DUR_VIEWS = [['pf', 'Portfolio'], ['bm', 'Benchmark'], ['act', 'Active (P - B)'], ['match', 'Match (P / B)']];

  function durTable(m, title, f, mode, value) {
    const pfG = value === 'weight' ? m.wpf : m.pf, bmG = value === 'weight' ? m.wbm : m.bm;
    const nR = pfG.length, nC = m.buckets.length;
    const cellV = (p, b) => mode === 'pf' ? p : mode === 'bm' ? b : mode === 'act' ? p - b :
      (Math.abs(b) > 1e-9 ? p / b : null);
    const grid = pfG.map((row, r) => row.map((p, c) => cellV(p, bmG[r][c])));
    const rowSum = (G, r) => G[r].reduce((a, v) => a + v, 0);
    const colSum = (G, c) => G.reduce((a, row) => a + row[c], 0);
    const totals = pfG.map((_, r) => cellV(rowSum(pfG, r), rowSum(bmG, r)));
    const colTot = m.buckets.map((_, c) => cellV(colSum(pfG, c), colSum(bmG, c)));
    const all = cellV(pfG.flat().reduce((a, v) => a + v, 0), bmG.flat().reduce((a, v) => a + v, 0));
    const flat = grid.flat().filter(v => v != null && isFinite(v));
    const big = Math.max(...flat.map(v => Math.abs(mode === 'match' ? v - 1 : v)), 1e-12);
    const fmt = v => v == null ? '&mdash;' : Math.abs(v) < 1e-9 && mode !== 'match' ? '' :
      mode === 'match' ? nf(v * 100, 0) + '%' : value === 'weight' ? nf(Math.abs(v) < 5e-4 ? 0 : v * 100, 1) :
        nf(Math.abs(v) < 5e-3 ? 0 : v, 2);
    const colour = v => {
      if (v == null || !isFinite(v) || (mode !== 'match' && Math.abs(v) < 1e-9)) return '';
      if (mode === 'pf' || mode === 'bm') return `background:rgba(58,123,213,${0.1 + 0.9 * Math.min(1, v / big)})`;
      const d = mode === 'match' ? v - 1 : v, t = Math.min(1, Math.abs(d) / (mode === 'match' ? 1 : big));
      return d >= 0 ? `background:rgba(31,138,60,${0.1 + 0.9 * t})` : `background:rgba(176,42,42,${0.1 + 0.9 * t})`;
    };
    const head = `<tr><th></th>${m.buckets.map(b => `<th>${esc(b)}</th>`).join('')}<th>Total</th></tr>`;
    const rows = f.map((ccy, r) => `<tr><th class="rowh">${esc(ccy)}</th>${grid[r].map(v =>
      `<td style="${colour(v)}">${fmt(v)}</td>`).join('')}<td class="tot">${fmt(totals[r])}</td></tr>`).join('');
    const foot = `<tr><th class="rowh">Total</th>${colTot.map(v => `<td class="tot">${fmt(v)}</td>`).join('')}<td class="tot">${fmt(all)}</td></tr>`;
    return `<div class="panel dpanel"><h3>${title}</h3><div class="body"><table class="t heat dtab"><thead>${head}</thead>
      <tbody>${rows}${foot}</tbody></table></div></div>`;
  }

  function renderDur(main) {
    const f = F(), x = f.dur, mode = f.durMode, value = f.durValue || 'dur';
    const controls = `<div class="ctrl">
      <span class="seg">${DUR_VIEWS.map(([k, v]) => `<button data-fdur="${k}" class="${mode === k ? 'active' : ''}">${v}</button>`).join('')}</span>
      <span class="seg"><button data-fval="dur" class="${value === 'dur' ? 'active' : ''}">Duration contribution</button>
        <button data-fval="weight" class="${value === 'weight' ? 'active' : ''}">Weight (% of book)</button></span>
      <span class="dim">${mode === 'match' ? 'Portfolio divided by benchmark: 100% is matched, above is long, below is short.' :
        mode === 'act' ? 'Portfolio less benchmark: green is longer than the benchmark.' : 'Bonds are placed by their own duration in 1 year steps.'}</span></div>`;
    if (!x) {
      main.innerHTML = `<div class="panel" style="height:100%"><h3>Fixed Income <span class="chip">Hedge level</span></h3>${controls}
        <div class="empty">Calculating...</div></div>`; return;
    }
    if (!x.has_benchmark && mode !== 'pf') f.durMode = 'pf';
    const unit = value === 'weight' ? '% of book market value' : 'years of the book duration';
    const summary = x.by_currency.map(r => {
      const m = (a, b) => Math.abs(b) > 1e-9 ? nf(a / b * 100, 0) + '%' : '&mdash;';
      return `<tr><th class="rowh">${esc(r.currency)}</th><td>${pct(r.pf, 1)}</td><td>${pct(r.bm, 1)}</td><td class="delta">${pct(r.pf - r.bm, 1)}</td>
        <td>${nf(r.oad_pf, 2)}</td><td>${nf(r.oad_bm, 2)}</td><td class="delta">${nf(r.oad_pf - r.oad_bm, 2)}</td><td class="tot">${m(r.oad_pf, r.oad_bm)}</td>
        <td>${nf(r.oasd_pf, 2)}</td><td>${nf(r.oasd_bm, 2)}</td><td class="delta">${nf(r.oasd_pf - r.oasd_bm, 2)}</td><td class="tot">${m(r.oasd_pf, r.oasd_bm)}</td></tr>`; }).join('');
    main.innerHTML = `<div class="stack">
      <div class="panel dpanel"><h3>Fixed Income <span class="chip">Hedge level by currency</span>
        <span class="dim" style="font-weight:400">Duration of the portfolio against the benchmark; contribution in ${unit}</span></h3>${controls}
        <div class="body"><table class="t heat dtab"><thead><tr><th></th><th colspan="3">Weight</th><th colspan="4">Duration (OAD)</th><th colspan="4">Spread Duration (OASD)</th></tr>
          <tr><th></th><th>Port.</th><th>Bench.</th><th>Active</th><th>Port.</th><th>Bench.</th><th>Active</th><th>Match</th>
          <th>Port.</th><th>Bench.</th><th>Active</th><th>Match</th></tr></thead><tbody>${summary}</tbody></table></div></div>
      ${durTable(x.measures.oad, 'Duration (OAD) by currency and duration bucket (1 year)', x.currencies, f.durMode, value)}
      ${durTable(x.measures.oasd, 'Spread duration (OASD) by currency and spread duration bucket (1 year)', x.currencies, f.durMode, value)}</div>`;
  }

  /* ---------- input */
  function parseLines(text) {
    const out = [];
    for (const raw of text.split(/\r?\n/)) {
      const p = raw.trim().split(/[,\t;]+/).map(x => x.trim());
      if (!p[0]) continue;
      const v = parseFloat(p[1]), b = parseFloat(p[2]);
      if (isNaN(v) && isNaN(b)) continue;
      out.push({ isin: p[0].toUpperCase(), value: isNaN(v) ? 0 : v, bench: isNaN(b) ? 0 : b });
    }
    return out;
  }

  function parseCsv(text) {
    const lines = text.split(/\r?\n/).filter(l => l.trim());
    const head = (lines[0] || '').split(/[,;\t]/).map(h => h.trim().toUpperCase());
    const col = names => head.findIndex(h => names.includes(h));
    const iI = col(['ISIN']), iId = col(['INSTRUMENT_ID', 'ID']);
    const iPm = col(['PORTFOLIO_MM', 'VALUE_MM', 'NET_INVESTED_MM']), iBm = col(['BENCHMARK_MM', 'BENCH_MM']);
    const iPv = col(['PORTFOLIO', 'VALUE', 'MARKET_VALUE', 'MV']), iBv = col(['BENCHMARK', 'BENCH', 'BM']);
    if (iI < 0 && iId < 0) throw new Error('The file needs an ISIN or INSTRUMENT_ID column');
    if (iPm < 0 && iPv < 0 && iBm < 0 && iBv < 0) throw new Error('The file needs PORTFOLIO_MM and BENCHMARK_MM ($M), or PORTFOLIO and BENCHMARK (USD)');
    const out = [];
    for (const line of lines.slice(1)) {
      const c = line.split(/[,;\t]/).map(x => x.trim());
      const num = i => i < 0 || c[i] === '' || c[i] === undefined ? 0 : (parseFloat(c[i]) || 0);
      const value = iPm >= 0 ? num(iPm) : num(iPv) / 1e6, bench = iBm >= 0 ? num(iBm) : num(iBv) / 1e6;
      const isin = iI >= 0 ? c[iI].toUpperCase() : null, id = iId >= 0 && c[iId] ? c[iId] : null;
      if ((isin || id) && (value || bench)) out.push({ isin, instrument_id: id, value, bench });
    }
    return out;
  }

  function setBook(rows) { F().book = rows; F().demo = false; schedule(); render(); }

  function quickAdd() {
    modal(`<h4>Quick Add</h4><div class="dim" style="margin-bottom:6px">One bond per line: ISIN, portfolio market value ($M), benchmark market value ($M)</div>
      <textarea id="qa" placeholder="US912828ZT58, 25, 10&#10;XS1234567890, 0, 5"></textarea>
      <div class="row"><button id="qa-cancel">Cancel</button><button class="primary" id="qa-ok">Add</button></div>`, box => {
      $('#qa-cancel', box).onclick = closeModal;
      $('#qa-ok', box).onclick = () => {
        const by = new Map(F().book.map(b => [b.isin || b.instrument_id, b]));
        parseLines($('#qa', box).value).forEach(r => { const b = by.get(r.isin);
          if (b) { b.value += r.value; b.bench += r.bench; } else F().book.push(r); });
        F().demo = false; closeModal(); schedule(); render();
      };
      $('#qa', box).focus();
    });
  }

  function exportCsv() {
    const d = F().data; if (!d) return;
    const cols = ['isin', 'name', 'entity', 'currency', 'rating', 'category', 'pf', 'bm', 'act', 'oad', 'oasd', 'oas',
      'pct_total_var', 'pct_factor_var', 'mctr'];
    const lines = [cols.join(',')].concat(d.bonds.map(r => cols.map(c => JSON.stringify(r[c] ?? '')).join(',')));
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([lines.join('\n')], { type: 'text/csv' }));
    a.download = 'fixed_income_positions.csv'; a.click();
  }

  /* ---------- events, each returns true when it took the event */
  function click(t) {
    if (!isFi()) return false;
    const f = F();
    if (t.closest('#fi-demo, #fi-demo2')) { loadDemo(); return true; }
    if (t.closest('#fi-clear')) { setBook([]); return true; }
    if (t.closest('#fi-upload')) { $('#fi-file').click(); return true; }
    if (t.closest('#fi-quick, #fi-quick2')) { quickAdd(); return true; }
    if (t.closest('#fi-export')) { exportCsv(); return true; }
    const basis = t.closest('[data-fbasis]');
    if (basis) { f.basis = basis.dataset.fbasis; refresh(); return true; }
    const group = t.closest('tr[data-fgroup]');
    if (group) { const k = group.dataset.fgroup; f.open[k] = !f.open[k]; renderTable(); return true; }
    const type = t.closest('tr[data-ftype]');
    if (type) { const k = 't:' + type.dataset.ftype, d = f.data.types.find(x => x.type === type.dataset.ftype);
      const cur = f.open[k] === undefined ? Math.abs(d.pct_var) >= 0.02 : f.open[k];
      f.open[k] = !cur; renderFactors(); return true; }
    const th = t.closest('th[data-fsort]');
    if (th) { const c = th.dataset.fsort;
      f.sort = f.sort && f.sort.col === c ? (f.sort.dir === -1 ? { col: c, dir: 1 } : null) : { col: c, dir: -1 };
      renderTable(); return true; }
    const del = t.closest('[data-fdel]');
    if (del) { const r = f.data.bonds.find(b => b.id === del.dataset.fdel);
      f.book = f.book.filter(b => b.instrument_id !== del.dataset.fdel && (b.isin || '') !== (r ? r.isin : null));
      schedule(); render(); return true; }
    const risk = t.closest('[data-frisk]');
    if (risk) { f.risk = risk.dataset.frisk; renderRisk(); return true; }
    const dur = t.closest('[data-fdur]');
    if (dur) { f.durMode = dur.dataset.fdur; renderMain($('#main')); return true; }
    const val = t.closest('[data-fval]');
    if (val) { f.durValue = val.dataset.fval; renderMain($('#main')); return true; }
    return false;
  }

  function change(t) {
    if (!isFi()) return false;
    const f = F();
    if (t.id === 'fi-groupby') { f.group = t.value; persist(); renderTable(); return true; }
    if (t.id === 'fxy-x') { f.xy.x = t.value; renderViz(); return true; }
    if (t.id === 'fxy-y') { f.xy.y = t.value; renderViz(); return true; }
    if (t.id === 'fxy-s') { f.xy.size = t.value; renderViz(); return true; }
    if (t.id === 'fi-file' && t.files[0]) {
      const rd = new FileReader();
      rd.onload = () => { try { setBook(parseCsv(rd.result)); } catch (err) { setStatus('err', err.message); } t.value = ''; };
      rd.readAsText(t.files[0]);
      return true;
    }
    return false;
  }

  return { refresh, secondary, toolbar, renderMain, click, change };
})();
