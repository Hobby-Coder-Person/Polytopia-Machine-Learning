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
    for (let v = Math.floor(low / step) * step; v < Math.ceil(high / step - 1e-9) * step + step / 2; v += step) ticks.push(+v.toFixed(10));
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
  const legend = series => `<div class="legend">${series.map(s => `<span><i class="key bg-${s.slot}"></i>${escape(s.name)}</span>`).join('')}</div>`;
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
      if (o.endLabel !== false && series.length === 1) svg += `<text x="${Math.min(X(end.x), W - m.r - 4)}" y="${Y(end.y) - 10}" text-anchor="end" class="end-label">${escape(fy(end.y))}</text>`;
    }
    svg += `<line class="crosshair" x1="0" x2="0" y1="${m.t}" y2="${H - m.b}" visibility="hidden"/>`;
    svg += series.map(s => `<circle class="marker hover fill-${s.slot}" r="5" visibility="hidden"/>`).join('');
    svg += `<rect class="hit" x="${m.l}" y="${m.t}" width="${W - m.l - m.r}" height="${H - m.t - m.b}"/></svg>`;
    el.innerHTML = (series.length > 1 ? legend(series) : '') + svg;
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
    const unit = o.unit || 1, scale = nice(Math.min(base, ...mins) / unit, Math.max(base, ...totals) / unit);
    scale.low *= unit; scale.high *= unit; scale.ticks = scale.ticks.map(v => v * unit);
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
    el.innerHTML = (series.length > 1 ? legend(series) : '') + svg;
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

  /* The evaluation bar drawn over time: below the curve belongs to the challenger (white), above it to the champion (black).
     points: [{x, y, lo, hi}] smoothed; raw: [{x, y}]; other: a second run's line; marks: [{x, label, title}]; onPick(x). */
  function position(el, o) {
    const W = width(el), H = o.height || 300, m = { l: 0, r: 40, t: 0, b: 26 };
    const points = o.points.filter(p => Number.isFinite(p.y));
    if (!points.length) return empty(el, o.empty || 'The first finished generation starts this graph.');
    const other = (o.other?.points || []).filter(p => Number.isFinite(p.y));
    const xs = [...points, ...other].map(p => p.x), minX = Math.min(...xs), maxX = Math.max(...xs, minX + 1);
    const X = v => m.l + (v - minX) / (maxX - minX) * (W - m.l - m.r), Y = v => m.t + (1 - v) * (H - m.t - m.b);
    const line = list => list.map(p => `${X(p.x).toFixed(1)},${Y(p.y).toFixed(1)}`).join(' ');
    const right = X(points.at(-1).x), floor = Y(0);
    let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${escape(o.label)}" tabindex="0"><rect class="pos-black" x="${m.l}" y="${m.t}" width="${W - m.l - m.r}" height="${floor - m.t}"/>`;
    svg += `<polygon class="pos-white" points="${X(points[0].x)},${floor} ${line(points)} ${right},${floor}"/>`;
    const banded = points.filter(p => Number.isFinite(p.lo));
    if (banded.length > 1) svg += `<polygon class="pos-band" points="${banded.map(p => `${X(p.x)},${Y(p.hi)}`).concat(banded.slice().reverse().map(p => `${X(p.x)},${Y(p.lo)}`)).join(' ')}"/>`;
    for (const v of [.25, .5, .75]) svg += `<line class="${v === .5 ? 'pos-even' : 'pos-grid'}" x1="${m.l}" x2="${W - m.r}" y1="${Y(v)}" y2="${Y(v)}"/><text x="${W - m.r + 6}" y="${Y(v) + 4}">${v * 100}%</text>`;
    for (const p of o.raw || []) svg += `<circle class="pos-raw" cx="${X(p.x)}" cy="${Y(p.y)}" r="2"/>`;
    svg += `<polyline class="pos-line" points="${line(points)}"/>`;
    if (other.length) svg += `<polyline class="pos-other" points="${line(other)}"/>`;
    for (const a of o.marks || []) if (a.x >= minX && a.x <= maxX) svg += `<line class="pos-mark" x1="${X(a.x)}" x2="${X(a.x)}" y1="${m.t}" y2="${floor}"/><text class="pos-mark-text" x="${Math.min(X(a.x) + 5, W - m.r - 30)}" y="${m.t + 15}">${escape(a.label)}<title>${escape(a.title || '')}</title></text>`;
    for (const v of xTicks(minX, maxX, Math.max(3, Math.floor(W / 90)))) svg += `<text x="${Math.max(10, Math.min(X(v), W - m.r))}" y="${H - 7}" text-anchor="middle">${v}</text>`;
    svg += `<line class="pos-cursor" y1="${m.t}" y2="${floor}" visibility="hidden"/><circle class="pos-dot" r="5" visibility="hidden"/><rect class="hit" x="${m.l}" y="${m.t}" width="${W - m.l - m.r}" height="${floor - m.t}"/></svg>`;
    el.innerHTML = (other.length ? `<div class="legend"><span><i class="key two-tone"></i>${escape(o.name)}</span><span><i class="key bg-1"></i>${escape(o.other.name)}</span></div>` : '') + svg;
    const node = el.querySelector('svg'), cursor = node.querySelector('.pos-cursor'), dot = node.querySelector('.pos-dot'), t = tip(el);
    let at = points.length - 1;
    const show = i => {
      at = Math.max(0, Math.min(points.length - 1, i)); const p = points[at];
      cursor.setAttribute('x1', X(p.x)); cursor.setAttribute('x2', X(p.x)); cursor.setAttribute('visibility', 'visible');
      dot.setAttribute('cx', X(p.x)); dot.setAttribute('cy', Y(p.y)); dot.setAttribute('visibility', 'visible');
      const twin = other.find(q => q.x === p.x);
      fillTip(t, 'Generation ' + p.x, [{ value: (100 * p.y).toFixed(1) + '%' + (Number.isFinite(p.lo) ? ` ± ${(50 * (p.hi - p.lo)).toFixed(1)}` : ''), name: p.note || '' },
        ...(twin ? [{ slot: 1, value: (100 * twin.y).toFixed(1) + '%', name: o.other.name }] : []), ...(o.rows ? o.rows(p.x) : [])]);
      place(el, t, node, X(p.x), H / 2, W);
    };
    const nearest = e => { const v = minX + (viewX(node, e, W) - m.l) / (W - m.l - m.r) * (maxX - minX); return points.reduce((best, p, i) => Math.abs(p.x - v) < Math.abs(points[best].x - v) ? i : best, 0); };
    const hide = () => { cursor.setAttribute('visibility', 'hidden'); dot.setAttribute('visibility', 'hidden'); t.hidden = true; };
    node.addEventListener('pointermove', e => show(nearest(e))); node.addEventListener('pointerleave', hide); node.addEventListener('blur', hide);
    node.addEventListener('click', e => o.onPick?.(points[nearest(e)].x));
    node.addEventListener('keydown', e => {
      if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') { e.preventDefault(); show(at + (e.key === 'ArrowLeft' ? -1 : 1)); }
      if (e.key === 'Enter') o.onPick?.(points[at].x);
    });
  }

  return { line, columns, position };
})();
