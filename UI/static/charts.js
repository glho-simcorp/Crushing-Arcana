/* Small canvas charts for the terminal: a line and stacked area chart with a
   legend and crosshair, and a bubble scatter. No libraries. */
const Charts = (() => {
  const PALETTE = ['#2f7ff0', '#2fd0c9', '#9b59e6', '#f2994a', '#4cc26b',
    '#e5605a', '#f2c94c', '#ff7bb0', '#8fd14f', '#56b4e9', '#c0a060',
    '#b0b0ff', '#f08060', '#60d0a0', '#d070d0'];

  function niceTicks(lo, hi, n) {
    if (!(hi > lo)) { hi = lo + 1; }
    const span = hi - lo, raw = span / Math.max(1, n);
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const norm = raw / mag;
    const step = (norm < 1.5 ? 1 : norm < 3 ? 2 : norm < 7 ? 5 : 10) * mag;
    const out = [];
    for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-9; v += step)
      out.push(Math.abs(v) < step * 1e-9 ? 0 : v);
    return { ticks: out, step };
  }

  const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug',
    'Sep', 'Oct', 'Nov', 'Dec'];
  function dateLabel(iso, span) {
    const y = +iso.slice(0, 4), m = +iso.slice(5, 7) - 1, d = +iso.slice(8, 10);
    return span > 400 ? MONTHS[m] + " '" + String(y).slice(2)
      : span > 90 ? MONTHS[m] + ' ' + y : d + ' ' + MONTHS[m];
  }

  function setup(host) {
    host.innerHTML = '';
    host.classList.add('chartwrap');
    const canvas = document.createElement('canvas');
    const tip = document.createElement('div');
    tip.className = 'tip';
    host.appendChild(canvas);
    host.appendChild(tip);
    return { canvas, tip };
  }

  /* shows the tooltip near the pointer, always inside the chart so it can
     never make the container overflow and resize the chart */
  function placeTip(tip, host, x, y) {
    tip.style.display = 'block';
    const w = tip.offsetWidth, h = tip.offsetHeight;
    const hw = host.clientWidth, hh = host.clientHeight;
    let left = x + 12, top = y - 20;
    if (left + w > hw) left = x - w - 12;
    tip.style.left = Math.max(0, Math.min(left, hw - w)) + 'px';
    tip.style.top = Math.max(0, Math.min(top, hh - h)) + 'px';
  }

  function fit(host, canvas) {
    const dpr = window.devicePixelRatio || 1;
    const w = host.clientWidth, h = host.clientHeight;
    canvas.width = w * dpr; canvas.height = h * dpr;
    canvas.style.width = w + 'px'; canvas.style.height = h + 'px';
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return { ctx, w, h };
  }

  /* o: {dates, series: [{name, color, values, type: 'area'|'line', width}],
         stacked, fmt (value -> text), legend (bool)} */
  function line(host, o) {
    const { canvas, tip } = setup(host);
    const n = o.dates.length;
    const series = o.series.map((s, i) => ({
      color: PALETTE[i % PALETTE.length], type: 'line', width: 1.2, ...s }));
    const vis = series.map(() => true);
    const fmt = o.fmt || (v => v.toFixed(2));
    let hover = -1;
    const pad = { l: 8, r: 52, t: 8, b: 22 };

    let legend = null;
    if (o.legend !== false && series.length) {
      legend = document.createElement('div');
      legend.className = 'legend';
      host.appendChild(legend);
      const rows = series.map((s, i) => {
        const row = document.createElement('div');
        const last = [...s.values].reverse().find(v => v != null);
        row.innerHTML = `<i style="background:${s.color}"></i>${s.name}` +
          `<b>${last == null ? '' : fmt(last)}</b>`;
        row.onclick = () => { vis[i] = !vis[i]; row.classList.toggle('off', !vis[i]); draw(); };
        legend.appendChild(row);
        return row;
      });
    }

    function stacks() {
      const pos = new Array(n).fill(0), neg = new Array(n).fill(0), bands = [];
      series.forEach((s, i) => {
        if (s.type !== 'area' || !vis[i]) return;
        const lo = new Array(n), hi = new Array(n);
        for (let k = 0; k < n; k++) {
          const v = s.values[k] || 0;
          if (v >= 0) { lo[k] = pos[k]; pos[k] += v; hi[k] = pos[k]; }
          else { hi[k] = neg[k]; neg[k] += v; lo[k] = neg[k]; }
        }
        bands.push({ s, lo, hi });
      });
      return { pos, neg, bands };
    }

    function draw() {
      const { ctx, w, h } = fit(host, canvas);
      ctx.clearRect(0, 0, w, h);
      if (!n) return;
      const st = stacks();
      let lo = 0, hi = 0;
      for (let k = 0; k < n; k++) {
        hi = Math.max(hi, st.pos[k]); lo = Math.min(lo, st.neg[k]);
      }
      series.forEach((s, i) => {
        if (s.type === 'line' && vis[i]) s.values.forEach(v => {
          if (v != null) { hi = Math.max(hi, v); lo = Math.min(lo, v); } });
      });
      const room = (hi - lo) * 0.04 || 1;
      lo -= room; hi += room;
      const pw = w - pad.l - pad.r, ph = h - pad.t - pad.b;
      const X = k => pad.l + (n === 1 ? pw / 2 : k / (n - 1) * pw);
      const Y = v => pad.t + (hi - v) / (hi - lo) * ph;

      ctx.font = '10px "Segoe UI", Arial';
      ctx.textBaseline = 'middle';
      const yt = niceTicks(lo, hi, Math.max(3, Math.floor(ph / 42)));
      ctx.strokeStyle = '#2a2a2e'; ctx.fillStyle = '#9a9aa2';
      ctx.setLineDash([2, 3]);
      yt.ticks.forEach(v => {
        ctx.beginPath(); ctx.moveTo(pad.l, Y(v)); ctx.lineTo(pad.l + pw, Y(v)); ctx.stroke();
        ctx.textAlign = 'left'; ctx.fillText(fmt(v), pad.l + pw + 4, Y(v));
      });
      ctx.setLineDash([]);

      const span = (new Date(o.dates[n - 1]) - new Date(o.dates[0])) / 864e5;
      const labels = Math.max(2, Math.floor(pw / 80));
      ctx.textAlign = 'center';
      for (let j = 0; j < labels; j++) {
        const k = Math.round(j / (labels - 1) * (n - 1));
        ctx.fillText(dateLabel(o.dates[k], span), X(k), h - 9);
      }

      st.bands.forEach(({ s, lo: l, hi: u }) => {
        ctx.beginPath();
        for (let k = 0; k < n; k++) ctx.lineTo(X(k), Y(u[k]));
        for (let k = n - 1; k >= 0; k--) ctx.lineTo(X(k), Y(l[k]));
        ctx.closePath();
        ctx.fillStyle = s.color; ctx.globalAlpha = 0.85; ctx.fill();
        ctx.globalAlpha = 1;
      });
      ctx.strokeStyle = '#d8d8d8'; ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(pad.l, Y(0)); ctx.lineTo(pad.l + pw, Y(0)); ctx.stroke();

      series.forEach((s, i) => {
        if (s.type !== 'line' || !vis[i]) return;
        ctx.strokeStyle = s.color; ctx.lineWidth = s.width;
        ctx.beginPath();
        let started = false;
        s.values.forEach((v, k) => {
          if (v == null) { started = false; return; }
          started ? ctx.lineTo(X(k), Y(v)) : ctx.moveTo(X(k), Y(v));
          started = true;
        });
        ctx.stroke();
        const last = [...s.values].reverse().find(v => v != null);
        if (last != null && o.chips !== false) {
          const text = fmt(last), tw = ctx.measureText(text).width + 6;
          ctx.fillStyle = s.color;
          ctx.fillRect(pad.l + pw + 2, Y(last) - 7, tw, 14);
          ctx.fillStyle = '#000'; ctx.textAlign = 'left';
          ctx.fillText(text, pad.l + pw + 5, Y(last));
        }
      });
      ctx.lineWidth = 1;

      if (hover >= 0) {
        ctx.strokeStyle = '#aaa'; ctx.setLineDash([3, 3]);
        ctx.beginPath(); ctx.moveTo(X(hover), pad.t); ctx.lineTo(X(hover), pad.t + ph);
        ctx.stroke(); ctx.setLineDash([]);
      }
      draw.geo = { X, pw };
    }

    canvas.addEventListener('mousemove', e => {
      const r = canvas.getBoundingClientRect();
      const pw = r.width - pad.l - pad.r;
      hover = Math.max(0, Math.min(n - 1,
        Math.round((e.clientX - r.left - pad.l) / pw * (n - 1))));
      draw();
      let html = `<b>${o.dates[hover]}</b>`;
      series.forEach((s, i) => {
        const v = s.values[hover];
        if (vis[i] && v != null)
          html += `<br><i style="display:inline-block;width:8px;height:8px;` +
            `background:${s.color}"></i> ${s.name}: ${fmt(v)}`;
      });
      tip.innerHTML = html;
      placeTip(tip, host, e.clientX - r.left, e.clientY - r.top);
    });
    canvas.addEventListener('mouseleave', () => {
      hover = -1; tip.style.display = 'none'; draw(); });

    const observer = new ResizeObserver(() => draw());
    observer.observe(host);
    draw();

    return { destroy() { observer.disconnect(); } };
  }

  /* o: {points: [{x, y, r, color, label}], xLabel, yLabel, fmtX, fmtY} */
  function scatter(host, o) {
    const { canvas, tip } = setup(host);
    const pad = { l: 44, r: 14, t: 10, b: 34 };
    const pts = o.points.filter(p => p.x != null && p.y != null);
    const fx = o.fmtX || (v => v.toFixed(1)), fy = o.fmtY || (v => v.toFixed(1));
    let hit = [];

    function draw() {
      const { ctx, w, h } = fit(host, canvas);
      ctx.clearRect(0, 0, w, h);
      if (!pts.length) return;
      let x0 = Math.min(0, ...pts.map(p => p.x)), x1 = Math.max(0, ...pts.map(p => p.x));
      let y0 = Math.min(0, ...pts.map(p => p.y)), y1 = Math.max(0, ...pts.map(p => p.y));
      const dx = (x1 - x0) * 0.08 || 1, dy = (y1 - y0) * 0.08 || 1;
      x0 -= dx; x1 += dx; y0 -= dy; y1 += dy;
      const pw = w - pad.l - pad.r, ph = h - pad.t - pad.b;
      const X = v => pad.l + (v - x0) / (x1 - x0) * pw;
      const Y = v => pad.t + (y1 - v) / (y1 - y0) * ph;
      const rs = pts.map(p => Math.abs(p.r || 0));
      const rmax = Math.max(...rs, 1e-12);

      ctx.font = '10px "Segoe UI", Arial'; ctx.fillStyle = '#9a9aa2';
      ctx.strokeStyle = '#26262a';
      niceTicks(x0, x1, Math.floor(pw / 70)).ticks.forEach(v => {
        ctx.beginPath(); ctx.moveTo(X(v), pad.t); ctx.lineTo(X(v), pad.t + ph); ctx.stroke();
        ctx.textAlign = 'center'; ctx.fillText(fx(v), X(v), h - 20);
      });
      niceTicks(y0, y1, Math.floor(ph / 40)).ticks.forEach(v => {
        ctx.beginPath(); ctx.moveTo(pad.l, Y(v)); ctx.lineTo(pad.l + pw, Y(v)); ctx.stroke();
        ctx.textAlign = 'right'; ctx.fillText(fy(v), pad.l - 4, Y(v));
      });
      ctx.strokeStyle = '#e8e8e8'; ctx.lineWidth = 1.3;
      ctx.beginPath(); ctx.moveTo(pad.l, Y(0)); ctx.lineTo(pad.l + pw, Y(0)); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(X(0), pad.t); ctx.lineTo(X(0), pad.t + ph); ctx.stroke();
      ctx.lineWidth = 1;

      ctx.fillStyle = '#c8c8cc'; ctx.textAlign = 'center';
      ctx.fillText(o.xLabel || '', pad.l + pw / 2, h - 6);
      ctx.save(); ctx.translate(10, pad.t + ph / 2); ctx.rotate(-Math.PI / 2);
      ctx.fillText(o.yLabel || '', 0, 0); ctx.restore();

      hit = [];
      pts.forEach(p => {
        const r = 4 + 11 * Math.sqrt(Math.abs(p.r || 0) / rmax);
        const cx = X(p.x), cy = Y(p.y);
        ctx.beginPath(); ctx.arc(cx, cy, r, 0, 7);
        ctx.fillStyle = p.color; ctx.globalAlpha = 0.85; ctx.fill();
        ctx.globalAlpha = 1; ctx.strokeStyle = '#000'; ctx.stroke();
        ctx.fillStyle = '#e6e6e6'; ctx.textAlign = 'left';
        ctx.fillText(p.label, cx + r + 2, cy - 2);
        hit.push({ cx, cy, r, p });
      });
    }

    canvas.addEventListener('mousemove', e => {
      const r = canvas.getBoundingClientRect();
      const mx = e.clientX - r.left, my = e.clientY - r.top;
      const found = hit.find(q => Math.hypot(q.cx - mx, q.cy - my) <= q.r + 2);
      if (!found) { tip.style.display = 'none'; return; }
      tip.innerHTML = found.p.tip || found.p.label;
      placeTip(tip, host, mx, my);
    });
    canvas.addEventListener('mouseleave', () => { tip.style.display = 'none'; });
    const observer = new ResizeObserver(() => draw());
    observer.observe(host);
    draw();

    return { destroy() { observer.disconnect(); } };
  }

  /* A square matrix as a picture, for many more factors than a table can
     show. o: {labels, groups (the group of each label, consecutive labels
     of a group are drawn together), cov (Float32Array n*n), kind: 'corr' or
     'cov', fmtCov (value -> text)}. Colour is the correlation for 'corr';
     for 'cov' it follows the covariance itself, so the large ones stand out.
     Hovering tells the pair and both numbers. */
  function heatmap(host, o) {
    const n = o.labels.length, cov = o.cov;
    const labelled = n <= 80;
    const m = labelled ? { l: 190, t: 150 } : { l: 125, t: 125 };
    const band = 12;
    host.innerHTML = '';
    // the scrollbars take a fixed place, so showing one cannot change the
    // size the picture is fitted to and make it jump
    host.style.scrollbarGutter = 'stable';
    const wrap = document.createElement('div');
    wrap.style.cssText = 'position:relative';
    const canvas = document.createElement('canvas');
    const tip = document.createElement('div');
    tip.className = 'tip';
    wrap.appendChild(canvas); host.appendChild(wrap); host.appendChild(tip);

    const sd = new Float64Array(n);
    for (let i = 0; i < n; i++) sd[i] = Math.sqrt(Math.max(cov[i * n + i], 1e-30));
    const corr = (i, j) => cov[i * n + j] / (sd[i] * sd[j]);
    // the scale of the covariance colours is the 99.5th percentile, so that a few
    //     very large pairs do not turn all the others black
    let big = 1e-30;
    if (o.kind === 'cov') {
      const abs = Float32Array.from(cov, Math.abs).sort();
      big = Math.max(abs[Math.floor(abs.length * 0.995)], 1e-30);
    }
    const color = (i, j) => {
      let v, t;
      if (o.kind === 'cov') { v = cov[i * n + j]; t = Math.pow(Math.abs(v) / big, 0.35); }
      else { v = corr(i, j); t = Math.abs(v); }
      t = Math.min(1, t);
      return v >= 0 ? [31, 138, 60, 0.08 + 0.92 * t] : [176, 42, 42, 0.08 + 0.92 * t];
    };

    const groups = [];
    (o.groups || []).forEach((g, i) => {
      if (!groups.length || groups[groups.length - 1].name !== g)
        groups.push({ name: g, from: i, to: i + 1 });
      else groups[groups.length - 1].to = i + 1;
    });
    const hue = i => `hsl(${(i * 53) % 360},35%,32%)`;

    let cell = 1, size = 0;
    function draw() {
      const minCell = labelled ? 14 : n <= 250 ? 5 : 2;
      const availW = host.clientWidth - m.l - band - 4, availH = host.clientHeight - m.t - band - 4;
      cell = Math.max(minCell, Math.floor(Math.min(availW, availH) / n * 100) / 100);
      size = cell * n;
      const W = Math.ceil(m.l + band + size + 6), H = Math.ceil(m.t + band + size + 6);
      const dpr = window.devicePixelRatio || 1;
      canvas.width = W * dpr; canvas.height = H * dpr;
      canvas.style.width = W + 'px'; canvas.style.height = H + 'px';
      wrap.style.width = W + 'px'; wrap.style.height = H + 'px';
      const ctx = canvas.getContext('2d');
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, W, H);

      // the matrix, one pixel per pair, stretched
      const img = document.createElement('canvas'); img.width = img.height = n;
      const ictx = img.getContext('2d'), data = ictx.createImageData(n, n);
      for (let i = 0; i < n; i++) for (let j = 0; j < n; j++) {
        const [r, g, b, a] = i === j ? [0, 0, 0, 1] : color(i, j), k = (i * n + j) * 4;
        // over the dark panel
        data.data[k] = r * a + 14 * (1 - a); data.data[k + 1] = g * a + 14 * (1 - a);
        data.data[k + 2] = b * a + 16 * (1 - a); data.data[k + 3] = 255;
      }
      ictx.putImageData(data, 0, 0);
      ctx.imageSmoothingEnabled = false;
      const x0 = m.l + band, y0 = m.t + band;
      ctx.drawImage(img, x0, y0, size, size);

      ctx.font = '10px "Segoe UI", Arial'; ctx.textBaseline = 'middle';
      groups.forEach((g, k) => {
        ctx.fillStyle = hue(k);
        ctx.fillRect(m.l, y0 + g.from * cell, band - 1, (g.to - g.from) * cell);
        ctx.fillRect(x0 + g.from * cell, m.t, (g.to - g.from) * cell, band - 1);
        ctx.strokeStyle = '#000'; ctx.lineWidth = 0.6;
        ctx.strokeRect(x0 + g.from * cell, y0 + g.from * cell, (g.to - g.from) * cell, (g.to - g.from) * cell);
        const len = (g.to - g.from) * cell;
        if (!labelled && len >= 11) {
          // names at the left of the left band and above the top band, rotated
          ctx.fillStyle = '#d6d6da';
          ctx.textAlign = 'right'; ctx.fillText(g.name, m.l - 4, y0 + g.from * cell + len / 2);
          ctx.save(); ctx.translate(x0 + g.from * cell + len / 2, m.t - 4); ctx.rotate(-Math.PI / 2);
          ctx.textAlign = 'left'; ctx.fillText(g.name, 0, 0); ctx.restore();
        }
      });
      if (labelled) {
        ctx.fillStyle = '#e6e6e6';
        o.labels.forEach((l, i) => {
          const text = l.length > 28 ? l.slice(0, 27) + '…' : l;
          ctx.textAlign = 'right'; ctx.fillText(text, m.l - 3, y0 + (i + 0.5) * cell);
          ctx.save(); ctx.translate(x0 + (i + 0.5) * cell, m.t - 3); ctx.rotate(-Math.PI / 2);
          ctx.textAlign = 'left'; ctx.fillText(text, 0, 0); ctx.restore();
        });
        ctx.textAlign = 'center'; ctx.fillStyle = '#fff'; ctx.font = '9px "Segoe UI", Arial';
        if (cell >= 22) for (let i = 0; i < n; i++) for (let j = 0; j < n; j++) if (i !== j)
          ctx.fillText((o.kind === 'cov' ? (o.fmtCov || (v => v.toFixed(1)))(cov[i * n + j]) : corr(i, j).toFixed(2)),
            x0 + (j + 0.5) * cell, y0 + (i + 0.5) * cell);
      }
    }

    const at = e => {
      const r = canvas.getBoundingClientRect();
      const j = Math.floor((e.clientX - r.left - m.l - band) / cell);
      const i = Math.floor((e.clientY - r.top - m.t - band) / cell);
      return i >= 0 && j >= 0 && i < n && j < n ? [i, j, e.clientX - r.left, e.clientY - r.top] : null;
    };
    canvas.addEventListener('mousemove', e => {
      const p = at(e);
      if (!p) { tip.style.display = 'none'; return; }
      const [i, j, x, y] = p, f = o.fmtCov || (v => v.toFixed(2));
      tip.innerHTML = `<b>${o.labels[i]}</b><br>${o.labels[j]}<br>` +
        `Correlation ${corr(i, j).toFixed(3)}<br>Covariance ${f(cov[i * n + j])}` +
        (o.groups ? `<br><span style="color:#8a8a92">${o.groups[i]} / ${o.groups[j]}</span>` : '');
      // the tip lives in the scrolled host, so it is placed in its own coordinates
      const hr = host.getBoundingClientRect(), cr = canvas.getBoundingClientRect();
      const px = cr.left - hr.left + host.scrollLeft + x, py = cr.top - hr.top + host.scrollTop + y;
      tip.style.display = 'block';
      const w = tip.offsetWidth, h = tip.offsetHeight;
      const vx = host.scrollLeft, vy = host.scrollTop, vw = host.clientWidth, vh = host.clientHeight;
      let left = px + 12;
      if (left + w > vx + vw) left = px - w - 12;
      tip.style.left = Math.max(vx, Math.min(left, vx + vw - w)) + 'px';
      tip.style.top = Math.max(vy, Math.min(py - 20, vy + vh - h)) + 'px';
    });
    canvas.addEventListener('mouseleave', () => { tip.style.display = 'none'; });
    const observer = new ResizeObserver(() => draw());
    observer.observe(host);
    draw();

    return { destroy() { observer.disconnect(); } };
  }

  return { line, scatter, heatmap, PALETTE };
})();
