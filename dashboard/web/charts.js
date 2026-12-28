'use strict';
/* Small dependency-free SVG charts for Polytopia Studio.
   Marks follow one spec: 2px lines, ~10% bands, <=24px columns with 4px rounded
   data ends, hairline grid, one y-axis. Every chart has a hover/focus tooltip;
   text uses ink tokens, never series colours. Labels go in via textContent. */
const Charts = (() => {
  // Charts are drawn at their container's pixel width so 12px text stays 12px
  // in narrow cards; a hidden container falls back to 640 and redraws when shown.
  const width = el => Math.max(260, Math.round(el.clientWidth || 640));
  const escape = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

  function nice(low, high, count = 4) {
    if (!(high > low)) { high = low + 1; low -= 1; }
    const raw = (high - low) / count, power = 10 ** Math.floor(Math.log10(raw)), unit = raw / power;
    const step = (unit <= 1 ? 1 : unit <= 2 ? 2 : unit <= 2.5 ? 2.5 : unit <= 5 ? 5 : 10) * power;
    const ticks = [];
    for (let v = Math.floor(low / step) * step; v <= high + step * 1e-9; v += step) ticks.push(+v.toFixed(10));
    return { ticks, low: ticks[0], high: ticks.at(-1) };
  }
  function xTicks(min, max, count = 6) {
    if (max <= min) return [min];
    const step = Math.max(1, Math.ceil((max - min) / count));
    const out = [];
    for (let v = Math.ceil(min / step) * step; v <= max; v += step) out.push(v);
    return out;
  }
  function tip(el) {
    let t = el.querySelector(':scope > .chart-tip');
    if (!t) { t = document.createElement('div'); t.className = 'chart-tip'; t.hidden = true; el.appendChild(t); }
    return t;
  }
  function fillTip(t, title, rows) {
    t.replaceChildren();
    const head = document.createElement('div'); head.className = 'tip-title'; head.textContent = title; t.appendChild(head);
    for (const row of rows) {
      const line = document.createElement('div'); line.className = 'tip-row';
      if (row.slot != null) { const key = document.createElement('span'); key.className = 'tip-key bg-' + row.slot; line.appendChild(key); }
      const value = document.createElement('b'); value.textContent = row.value; line.appendChild(value);
      const name = document.createElement('span'); name.textContent = row.name; line.appendChild(name);
      t.appendChild(line);
    }
    t.hidden = false;
  }
  function place(el, t, svg, vx, vy, W) {
    const box = svg.getBoundingClientRect(), host = el.getBoundingClientRect();
    const px = box.left - host.left + vx * box.width / W, py = box.top - host.top + vy * box.width / W;
    const left = px + 14 + t.offsetWidth > host.width ? px - t.offsetWidth - 14 : px + 14;
    t.style.left = Math.max(0, left) + 'px';
    t.style.top = Math.max(0, py - t.offsetHeight / 2) + 'px';
  }
  function empty(el, message) {
    el.replaceChildren();
    const box = document.createElement('div'); box.className = 'chart-empty'; box.textContent = message; el.appendChild(box);
  }
  function viewX(svg, event, W) {
    const box = svg.getBoundingClientRect();
    return (event.clientX - box.left) * W / box.width;
  }

  /* Line chart. series: [{name, slot, points:[{x, y, lo?, hi?}]}] */
  function line(el, o) {
    const W = width(el), H = o.height || 230, m = { l: o.left || 54, r: 18, t: 16, b: 30 };
    const series = (o.series || []).map((s, i) => ({ slot: i, ...s, points: (s.points || []).filter(p => Number.isFinite(p.x) && Number.isFinite(p.y)) }))
      .filter(s => s.points.length);
    if (!series.length) return empty(el, o.empty || 'No data yet.');
    const all = series.flatMap(s => s.points.flatMap(p => [p.y, p.lo, p.hi].filter(Number.isFinite)));
    if (Number.isFinite(o.baseline)) all.push(o.baseline);
    let low = Math.min(...all), high = Math.max(...all);
    const pad = (high - low) * .08 || Math.abs(high) * .05 || 1;
    const scale = nice(low - pad, high + pad);
    const xs = series.flatMap(s => s.points.map(p => p.x));
    const minX = Math.min(...xs), maxX = Math.max(...xs, minX + 1);
    const X = v => m.l + (v - minX) / (maxX - minX) * (W - m.l - m.r);
    const Y = v => H - m.b - (v - scale.low) / (scale.high - scale.low) * (H - m.t - m.b);
    const fy = o.yFormat || (v => v.toFixed(2)), fx = o.xFormat || (v => String(v));
    let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${escape(o.label || 'Chart')}" tabindex="0">`;
    for (const v of scale.ticks) svg += `<line class="gridline" x1="${m.l}" x2="${W - m.r}" y1="${Y(v)}" y2="${Y(v)}"/><text x="${m.l - 8}" y="${Y(v) + 4}" text-anchor="end">${escape(fy(v))}</text>`;
    if (Number.isFinite(o.baseline)) svg += `<line class="axisline" x1="${m.l}" x2="${W - m.r}" y1="${Y(o.baseline)}" y2="${Y(o.baseline)}"/>`;
    for (const v of xTicks(minX, maxX, Math.max(3, Math.floor(W / 90)))) svg += `<text x="${X(v)}" y="${H - 8}" text-anchor="middle">${escape(fx(v))}</text>`;
    for (const a of o.annotations || []) {
      if (a.x < minX || a.x > maxX) continue;
      svg += `<line class="annotation" x1="${X(a.x)}" x2="${X(a.x)}" y1="${m.t}" y2="${H - m.b}"/><text class="annotation-label" x="${X(a.x) + 4}" y="${m.t + 10}">${escape(a.label)}</text>`;
    }
    for (const s of series) {
      const banded = s.points.filter(p => Number.isFinite(p.lo) && Number.isFinite(p.hi));
      if (banded.length > 1) {
        const upper = banded.map(p => `${X(p.x)},${Y(p.hi)}`), lower = banded.slice().reverse().map(p => `${X(p.x)},${Y(p.lo)}`);
        svg += `<polygon class="band band-${s.slot}" points="${upper.concat(lower).join(' ')}"/>`;
      }
      svg += `<polyline class="curve curve-${s.slot}" points="${s.points.map(p => `${X(p.x)},${Y(p.y)}`).join(' ')}"/>`;
      if (s.dots) for (const p of s.points) svg += `<circle class="marker fill-${s.slot}" cx="${X(p.x)}" cy="${Y(p.y)}" r="4"/>`;
      const end = s.points.at(-1);
      svg += `<circle class="marker fill-${s.slot}" cx="${X(end.x)}" cy="${Y(end.y)}" r="5"/>`;
      if (o.endLabel !== false && series.length === 1) svg += `<text x="${Math.min(X(end.x), W - m.r - 4)}" y="${Y(end.y) - 10}" text-anchor="end" font-weight="650">${escape(fy(end.y))}</text>`;
    }
    svg += `<line class="crosshair" x1="0" x2="0" y1="${m.t}" y2="${H - m.b}" visibility="hidden"/>`;
    svg += series.map(s => `<circle class="marker hover fill-${s.slot}" r="5" visibility="hidden"/>`).join('');
    svg += `<rect class="hit" x="${m.l}" y="${m.t}" width="${W - m.l - m.r}" height="${H - m.t - m.b}"/></svg>`;
    el.innerHTML = svg;
    const node = el.querySelector('svg'), cross = node.querySelector('.crosshair'), dots = [...node.querySelectorAll('.hover')], t = tip(el);
    const xsSorted = [...new Set(xs)].sort((a, b) => a - b);
    const show = x => {
      const rows = [];
      series.forEach((s, i) => {
        const p = s.points.reduce((best, q) => Math.abs(q.x - x) < Math.abs(best.x - x) ? q : best);
        dots[i].setAttribute('cx', X(p.x)); dots[i].setAttribute('cy', Y(p.y)); dots[i].setAttribute('visibility', p.x === x ? 'visible' : 'hidden');
        if (p.x === x) rows.push({ slot: s.slot, value: fy(p.y) + (Number.isFinite(p.lo) && o.bandLabel ? ` (${o.bandLabel(p)})` : ''), name: s.name });
      });
      for (const extra of (o.tooltipRows ? o.tooltipRows(x) : [])) rows.push(extra);
      cross.setAttribute('x1', X(x)); cross.setAttribute('x2', X(x)); cross.setAttribute('visibility', 'visible');
      fillTip(t, (o.xName || '') + fx(x), rows);
      place(el, t, node, X(x), (m.t + H - m.b) / 2, W);
    };
    let focus = xsSorted.length - 1;
    node.addEventListener('pointermove', e => {
      const v = minX + (viewX(node, e, W) - m.l) / (W - m.l - m.r) * (maxX - minX);
      const x = xsSorted.reduce((best, q) => Math.abs(q - v) < Math.abs(best - v) ? q : best);
      focus = xsSorted.indexOf(x); show(x);
    });
    const hide = () => { cross.setAttribute('visibility', 'hidden'); dots.forEach(d => d.setAttribute('visibility', 'hidden')); t.hidden = true; };
    node.addEventListener('pointerleave', hide); node.addEventListener('blur', hide);
    node.addEventListener('keydown', e => {
      if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
      e.preventDefault(); focus = Math.max(0, Math.min(xsSorted.length - 1, focus + (e.key === 'ArrowLeft' ? -1 : 1))); show(xsSorted[focus]);
    });
  }

  function topRounded(x, y, w, h, r, down) {
    r = Math.min(r, w / 2, Math.abs(h));
    if (h <= 0) return '';
    if (!down) return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
    return `M${x},${y}V${y + h - r}Q${x},${y + h} ${x + r},${y + h}H${x + w - r}Q${x + w},${y + h} ${x + w},${y + h - r}V${y}Z`;
  }

  /* Column chart. categories: [x...]; series: [{name, slot, values:[...]}].
     stacked: segments with a 2px surface gap; baseline: columns grow up/down from it. */
  function columns(el, o) {
    const W = width(el), H = o.height || 220, m = { l: o.left || 54, r: 14, t: 14, b: 30 };
    const cats = o.categories || [], series = (o.series || []).map((s, i) => ({ slot: i, ...s }));
    if (!cats.length || !series.length) return empty(el, o.empty || 'No data yet.');
    const base = Number.isFinite(o.baseline) ? o.baseline : 0;
    const totals = cats.map((_, i) => o.stacked ? series.reduce((a, s) => a + (s.values[i] || 0), 0) : Math.max(...series.map(s => s.values[i] ?? base)));
    const mins = cats.map((_, i) => o.stacked ? base : Math.min(...series.map(s => s.values[i] ?? base)));
    const scale = nice(Math.min(base, ...mins), Math.max(base, ...totals));
    const band = (W - m.l - m.r) / cats.length, bw = Math.max(2, Math.min(24, band * .62));
    const Y = v => H - m.b - (v - scale.low) / (scale.high - scale.low) * (H - m.t - m.b);
    const fy = o.yFormat || (v => String(v)), fx = o.xFormat || (v => String(v));
    let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${escape(o.label || 'Chart')}" tabindex="0">`;
    for (const v of scale.ticks) svg += `<line class="gridline" x1="${m.l}" x2="${W - m.r}" y1="${Y(v)}" y2="${Y(v)}"/><text x="${m.l - 8}" y="${Y(v) + 4}" text-anchor="end">${escape(fy(v))}</text>`;
    svg += `<line class="axisline" x1="${m.l}" x2="${W - m.r}" y1="${Y(base)}" y2="${Y(base)}"/>`;
    const every = Math.max(1, Math.ceil(cats.length / Math.max(3, Math.floor(W / 60))));
    cats.forEach((c, i) => {
      const x = m.l + band * i + (band - bw) / 2;
      if (i % every === 0 || i === cats.length - 1) svg += `<text x="${x + bw / 2}" y="${H - 8}" text-anchor="middle">${escape(fx(c))}</text>`;
      let run = base;
      const parts = series.map(s => ({ s, v: s.values[i] })).filter(p => Number.isFinite(p.v) && (o.stacked ? p.v > 0 : true));
      parts.forEach((p, k) => {
        if (o.stacked) {
          const y0 = Y(run), y1 = Y(run + p.v), top = k === parts.length - 1;
          const h = Math.max(0, y0 - y1 - (k ? 2 : 0));
          svg += top ? `<path class="bar fill-${p.s.slot}" data-i="${i}" d="${topRounded(x, y1, bw, h, 4)}"/>`
                     : `<rect class="bar fill-${p.s.slot}" data-i="${i}" x="${x}" y="${y1}" width="${bw}" height="${h}"/>`;
          run += p.v;
        } else {
          const up = p.v >= base, y = up ? Y(p.v) : Y(base), h = Math.abs(Y(p.v) - Y(base));
          const w = bw / series.length, xx = x + w * series.indexOf(p.s);
          svg += `<path class="bar fill-${p.s.slot}" data-i="${i}" d="${topRounded(xx, y, w - (series.length > 1 ? 2 : 0), Math.max(h, 1), 4, !up)}"/>`;
        }
      });
    });
    svg += cats.map((_, i) => `<rect class="hit" data-i="${i}" x="${m.l + band * i}" y="${m.t}" width="${band}" height="${H - m.t - m.b}"/>`).join('') + '</svg>';
    el.innerHTML = svg;
    const node = el.querySelector('svg'), t = tip(el), bars = [...node.querySelectorAll('.bar')];
    let focus = cats.length - 1;
    const show = i => {
      bars.forEach(b => b.classList.toggle('dim', +b.dataset.i !== i));
      const rows = series.filter(s => Number.isFinite(s.values[i])).map(s => ({ slot: s.slot, value: fy(s.values[i]), name: s.name }));
      if (o.stacked && series.length > 1) rows.push({ value: fy(totals[i]), name: 'total' });
      for (const extra of (o.tooltipRows ? o.tooltipRows(i) : [])) rows.push(extra);
      fillTip(t, (o.xName || '') + fx(cats[i]), rows);
      place(el, t, node, m.l + band * (i + .5), m.t + 30, W);
    };
    const hide = () => { bars.forEach(b => b.classList.remove('dim')); t.hidden = true; };
    node.addEventListener('pointermove', e => { const r = e.target.closest('[data-i]'); if (r) { focus = +r.dataset.i; show(focus); } });
    node.addEventListener('pointerleave', hide); node.addEventListener('blur', hide);
    node.addEventListener('keydown', e => {
      if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
      e.preventDefault(); focus = Math.max(0, Math.min(cats.length - 1, focus + (e.key === 'ArrowLeft' ? -1 : 1))); show(focus);
    });
  }

  /* Sparkline for the hero card: no axes, end dot, optional wash. */
  function spark(el, values, o = {}) {
    const v = values.filter(Number.isFinite);
    if (v.length < 2) { el.replaceChildren(); return; }
    const w = 300, h = 90, lo = Math.min(...v), hi = Math.max(...v), span = hi - lo || 1;
    const pts = v.map((y, i) => [i / (v.length - 1) * w, h - 6 - (y - lo) / span * (h - 14)]);
    const path = pts.map(p => p.join(',')).join(' ');
    el.innerHTML = `<svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true">` +
      (o.area !== false ? `<polygon class="spark-area" points="0,${h} ${path} ${w},${h}"/>` : '') +
      `<polyline class="spark-line" points="${path}" vector-effect="non-scaling-stroke"/>` +
      `<circle class="spark-dot" cx="${pts.at(-1)[0]}" cy="${pts.at(-1)[1]}" r="4"/></svg>`;
  }

  return { line, columns, spark, nice };
})();
