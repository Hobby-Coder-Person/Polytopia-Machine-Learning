'use strict';
/* Watch view: record a game with polylearn.spectate, then replay it on an isometric map. */
const W = {id: null, meta: null, frames: [], index: 0, playing: false, timer: null, loading: null, autoplay: false};
const UNIT = ['', 'Scout', 'Warrior', 'Rider', 'Knight', 'Defender', 'Ship', 'Battleship', 'Catapult', 'Archer', 'Mind Bender', 'Swordsman', 'Giant',
  'Bunny', 'Boat', 'Polytaur', 'Navalon', 'Dragon Egg', 'Baby Dragon', 'Fire Dragon', 'Amphibian', 'Tridention', 'Mooni', 'Battle Sled', 'Ice Fortress',
  'Ice Archer', 'Crab', 'Gaami', 'Hexapod', 'Doomux', 'Phychi', 'Kiton', 'Exida', 'Centipede', 'Segment', 'Raychi', 'Shaman', 'Dagger', 'Cloak',
  'Cloak Boat', 'Pirate', 'Bombership', 'Scoutship', 'Transportship', 'Rammership', 'Juggernaut'];
const RESOURCE_COLOR = {1: '#b07a4a', 2: '#f2d45c', 3: '#7fd3ff', 4: '#c7d6e6', 5: '#9aa3ad', 6: '#e8577a', 7: '#b88be0', 8: '#ff9a6b', 9: '#6fd6a5'};

function cssVar(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }
function terrainColor(t) {
  return {1: cssVar('--map-water'), 2: cssVar('--map-ocean'), 3: cssVar('--map-field'), 4: cssVar('--map-mountain'), 5: cssVar('--map-forest'),
    6: cssVar('--map-ice'), 7: cssVar('--map-wet'), 8: cssVar('--map-wet')}[t] || cssVar('--map-field');
}
function shade(hex, amount) {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex); if (!m) return hex;
  const n = parseInt(m[1], 16), f = c => Math.max(0, Math.min(255, Math.round(c * (1 + amount))));
  return '#' + [f(n >> 16), f(n >> 8 & 255), f(n & 255)].map(v => v.toString(16).padStart(2, '0')).join('');
}

function drawVector() {
  const canvas = $('#map'), ctx = canvas.getContext('2d');
  const frame = W.frames[W.index], size = W.meta?.size || 11;
  const width = canvas.clientWidth || 900, tw = Math.min(width / (size + .4), 96), th = tw / 2, lift = th * .28;
  const height = Math.round(size * th + lift + th * 1.4);
  const ratio = window.devicePixelRatio || 1;
  if (canvas.width !== Math.round(width * ratio) || canvas.height !== Math.round(height * ratio)) {
    canvas.width = Math.round(width * ratio); canvas.height = Math.round(height * ratio);
    canvas.style.height = height + 'px';
  }
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.clearRect(0, 0, width, height);
  if (!frame) return;
  const ox = width / 2, oy = th * .9;
  const pos = (x, y) => [ox + (x - y) * tw / 2, oy + (x + y) * th / 2];
  const diamond = (cx, cy, dy = 0) => { ctx.beginPath(); ctx.moveTo(cx, cy - th / 2 + dy); ctx.lineTo(cx + tw / 2, cy + dy); ctx.lineTo(cx, cy + th / 2 + dy); ctx.lineTo(cx - tw / 2, cy + dy); ctx.closePath(); };
  const p1 = cssVar('--p1'), p2 = cssVar('--p2'), owners = {1: p1, 2: p2};
  const order = [];
  for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) order.push([x, y]);
  order.sort((a, b) => (a[0] + a[1]) - (b[0] + b[1]));
  for (const [x, y] of order) {
    const i = y * size + x, [cx, cy] = pos(x, y), v = frame.v[i], t = frame.t[i];
    if (!v) { diamond(cx, cy); ctx.fillStyle = cssVar('--map-fog'); ctx.fill(); continue; }
    const base = terrainColor(t), up = t >= 3 && t !== 7 ? -lift : 0;   // land is raised; water and wetland stay flat
    if (up) {   // low-poly extrusion: two darker side faces
      ctx.beginPath(); ctx.moveTo(cx - tw / 2, cy + up); ctx.lineTo(cx, cy + th / 2 + up); ctx.lineTo(cx, cy + th / 2); ctx.lineTo(cx - tw / 2, cy); ctx.closePath(); ctx.fillStyle = shade(base, -.28); ctx.fill();
      ctx.beginPath(); ctx.moveTo(cx + tw / 2, cy + up); ctx.lineTo(cx, cy + th / 2 + up); ctx.lineTo(cx, cy + th / 2); ctx.lineTo(cx + tw / 2, cy); ctx.closePath(); ctx.fillStyle = shade(base, -.4); ctx.fill();
    }
    diamond(cx, cy, up); ctx.fillStyle = base; ctx.fill(); ctx.strokeStyle = cssVar('--map-edge'); ctx.lineWidth = 1; ctx.stroke();
    if (frame.o[i]) { diamond(cx, cy, up); ctx.fillStyle = owners[frame.o[i]] + '38'; ctx.fill(); }
    const top = cy + up;
    if (t === 4) { ctx.beginPath(); ctx.moveTo(cx, top - th * .55); ctx.lineTo(cx + tw * .2, top + th * .12); ctx.lineTo(cx - tw * .2, top + th * .12); ctx.closePath(); ctx.fillStyle = shade(base, -.15); ctx.fill(); ctx.beginPath(); ctx.moveTo(cx, top - th * .55); ctx.lineTo(cx + tw * .07, top - th * .3); ctx.lineTo(cx - tw * .07, top - th * .3); ctx.closePath(); ctx.fillStyle = '#ffffff'; ctx.fill(); }
    if (t === 5 || t === 8) for (const [dx, dy] of [[-.12, 0], [.1, -.06], [.02, .1]]) { ctx.beginPath(); ctx.moveTo(cx + dx * tw, top + dy * th - th * .34); ctx.lineTo(cx + dx * tw + tw * .07, top + dy * th + th * .06); ctx.lineTo(cx + dx * tw - tw * .07, top + dy * th + th * .06); ctx.closePath(); ctx.fillStyle = shade(base, -.3); ctx.fill(); }
    if (frame.r[i] && frame.im[i] !== 1) { ctx.beginPath(); ctx.arc(cx + tw * .2, top + th * .05, Math.max(2.5, tw * .05), 0, 7); ctx.fillStyle = RESOURCE_COLOR[frame.r[i]] || '#fff'; ctx.fill(); ctx.strokeStyle = '#0005'; ctx.stroke(); }
    if (frame.im[i] === 1) {   // city
      const color = owners[frame.o[i]] || cssVar('--p0'), s = tw * .16;
      ctx.fillStyle = shade(color, -.25); ctx.fillRect(cx - s, top - s * 1.2, s * 2, s * 1.4);
      ctx.beginPath(); ctx.moveTo(cx - s * 1.25, top - s * 1.1); ctx.lineTo(cx, top - s * 2.3); ctx.lineTo(cx + s * 1.25, top - s * 1.1); ctx.closePath(); ctx.fillStyle = color; ctx.fill();
      if (frame.c[i] > 0) { ctx.font = `${Math.round(tw * .2)}px sans-serif`; ctx.textAlign = 'center'; ctx.fillStyle = '#ffd34d'; ctx.fillText('★', cx, top - s * 2.4); }
      if (frame.p[i]) { ctx.font = `600 ${Math.round(tw * .13)}px sans-serif`; ctx.fillStyle = '#fff'; ctx.textAlign = 'center'; ctx.fillText(frame.p[i], cx, top - s * .1); }
    } else if (frame.im[i] === 2) { ctx.font = `${Math.round(tw * .22)}px sans-serif`; ctx.textAlign = 'center'; ctx.fillStyle = '#6b5b4d'; ctx.fillText('◆', cx, top + th * .1); }
    else if (frame.im[i] > 2) { ctx.fillStyle = '#ffffffaa'; ctx.fillRect(cx - tw * .06, top - th * .02, tw * .12, th * .14); }
  }
  for (const [x, y] of order) {   // units on top
    const i = y * size + x;
    if (!frame.u[i] || !frame.v[i]) continue;
    const [cx, cy] = pos(x, y), t = frame.t[i], top = cy - (t >= 3 && t !== 7 ? lift : 0), r = tw * .15;
    const color = owners[frame.uo[i]] || cssVar('--p0');
    ctx.beginPath(); ctx.ellipse(cx, top + r * .9, r * .9, r * .35, 0, 0, 7); ctx.fillStyle = '#0004'; ctx.fill();
    ctx.beginPath(); ctx.arc(cx, top - r * .1, r, 0, 7); ctx.fillStyle = color; ctx.fill(); ctx.lineWidth = 2; ctx.strokeStyle = '#fff'; ctx.stroke();
    ctx.font = `700 ${Math.round(r * 1.05)}px sans-serif`; ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.fillStyle = '#fff';
    ctx.fillText((UNIT[frame.u[i]] || '?').slice(0, 1), cx, top - r * .05); ctx.textBaseline = 'alphabetic';
    if (frame.h[i]) {   // hit points (the observation carries HP / 10)
      ctx.font = `700 ${Math.round(r * .7)}px sans-serif`; ctx.textAlign = 'center';
      const label = String(frame.h[i]), bw = ctx.measureText(label).width + 6;
      ctx.fillStyle = '#000a'; ctx.fillRect(cx + r * .45, top - r * 1.6, bw, r * .85);
      ctx.fillStyle = '#fff'; ctx.fillText(label, cx + r * .45 + bw / 2, top - r * .98);
    }
  }
  for (const [key, color] of [['from', '#ffffff'], ['to', '#ffd34d']]) {
    const tile = frame[key]; if (!tile) continue;
    const [cx, cy] = pos(tile[0], tile[1]), t = frame.t[tile[1] * size + tile[0]];
    diamond(cx, cy, t >= 3 && t !== 7 ? -lift : 0); ctx.lineWidth = 2.5; ctx.strokeStyle = color; ctx.stroke();
  }
}

/* ---- Game art (tools/import_assets.py copies the official sprites to /assets/) ---------------- */
// Engine TribeType id -> the asset pack's tribe number (the game's own order).
const PACK = {2: 10, 3: 11, 4: 3, 5: 13, 6: 6, 7: 2, 8: 5, 9: 7, 10: 4, 11: 12, 12: 8, 13: 1, 14: 14, 15: 9, 16: 15, 17: 16};
const UNIT_ART = {'Mind Bender': 'mindbender', 'Dragon Egg': 'dragonegg', 'Baby Dragon': 'babydragon', 'Fire Dragon': 'firedragon',
  'Battle Sled': 'battlesled', 'Ice Fortress': 'icefortress', 'Ice Archer': 'icearcher', 'Cloak Boat': 'cloak_boat'};
const BUILDING_ART = {5: 'farm', 6: 'windmill', 8: 'port', 12: 'lumber_hut', 13: 'sawmill', 17: 'temple', 18: 'forest_temple',
  19: 'water_temple', 20: 'mountain_temple', 21: 'mine', 22: 'forge', 48: 'bridge', 50: 'market'};
const RESOURCE_ART = {2: 'crop', 5: 'metal', 7: 'spores', 8: 'starfish', 9: 'aquacrop'};
const ART = {manifest: undefined, images: {}};
const ROW = 0.304;            // vertical grid step per tile, as a fraction of the tile width

function loadManifest() {
  if (ART.manifest !== undefined) return;
  ART.manifest = null;
  fetch('/assets/manifest.json').then(r => r.ok ? r.json() : null).then(m => { ART.manifest = m; if (m && S.view === 'watch') draw(); })
    .catch(() => {});
}
function art(name) {
  const m = ART.manifest;
  if (!m || !m.sizes[name]) return null;
  let img = ART.images[name];
  if (!img) {
    img = ART.images[name] = new Image();
    img.onload = () => { if (S.view === 'watch') scheduleDraw(); };
    img.src = `/assets/${name}.webp`;
  }
  return img.complete && img.naturalWidth ? img : null;
}
let drawPending = false;
function scheduleDraw() { if (drawPending) return; drawPending = true; setTimeout(() => { drawPending = false; draw(); }, 50); }

function draw() {
  loadManifest();
  if (!ART.manifest) return drawVector();
  const canvas = $('#map'), ctx = canvas.getContext('2d');
  const frame = W.frames[W.index], size = W.meta?.size || 11, tribes = W.meta?.tribes || [];
  const width = canvas.clientWidth || 900;
  const ts = Math.min(width / (size + 0.6), 150);                 // tile width in CSS pixels
  const margin = ts * 0.9;                                          // room above the top row for tall sprites
  const height = Math.round(margin + (2 * size - 1) * ROW * ts + ts * 1.05);
  const ratio = window.devicePixelRatio || 1;
  if (canvas.width !== Math.round(width * ratio) || canvas.height !== Math.round(height * ratio)) {
    canvas.width = Math.round(width * ratio); canvas.height = Math.round(height * ratio); canvas.style.height = height + 'px';
  }
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.imageSmoothingQuality = 'high';
  ctx.clearRect(0, 0, width, height);
  if (!frame) return;
  // (x, y) -> top-left corner of the tile image; the top face's centre is (sx + ts/2, sy + ROW*ts).
  const at = (x, y) => [width / 2 - ts / 2 + (x - y) * ts / 2, margin + (x + y) * ROW * ts];
  // Draw an image of width w centred on the tile; anchorY = the fraction of its height that sits above y.
  const put = (img, sx, y, w, anchorY = 0) => {
    if (!img) return false;
    const h = w * img.height / img.width;
    ctx.drawImage(img, sx + (ts - w) / 2, y - anchorY * h, w, h);
    return true;
  };
  const face = (sx, sy) => {
    const cx = sx + ts / 2, cy = sy + ROW * ts;
    ctx.beginPath(); ctx.moveTo(cx, cy - ROW * ts); ctx.lineTo(cx + ts / 2, cy); ctx.lineTo(cx, cy + ROW * ts); ctx.lineTo(cx - ts / 2, cy); ctx.closePath();
  };
  const owners = {1: cssVar('--p1'), 2: cssVar('--p2')};
  const playerTribe = seat => PACK[tribes[seat - 1]] || 1;
  const climate = i => PACK[frame.cl?.[i]] || (frame.o[i] ? playerTribe(frame.o[i]) : 1);
  const order = [];
  for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) order.push([x, y]);
  order.sort((a, b) => (a[0] + a[1]) - (b[0] + b[1]) || a[0] - b[0]);
  for (const [x, y] of order) {
    const i = y * size + x, [sx, sy] = at(x, y), v = frame.v[i], t = frame.t[i], n = climate(i);
    if (!v) { face(sx, sy); ctx.fillStyle = cssVar('--map-fog'); ctx.fill(); continue; }
    if (t === 1 || t === 7) put(art('terrain/water'), sx, sy, ts);
    else if (t === 2) put(art('terrain/ocean'), sx, sy, ts);
    else if (t === 6) put(art('terrain/ice'), sx, sy, ts);
    else put(art(`terrain/ground_${n}`), sx, sy, ts);
    if (frame.o[i]) {
      face(sx, sy); ctx.fillStyle = owners[frame.o[i]] + '30'; ctx.fill();
      ctx.strokeStyle = owners[frame.o[i]] + 'aa'; ctx.lineWidth = 1.2; ctx.stroke();
    }
    const midY = sy + ROW * ts, im = frame.im[i], level = frame.il?.[i] || 1;
    if (im !== 1) {
      if (t === 5 || t === 8) put(art(`terrain/forest_${n}`), sx, midY + 0.22 * ts, ts * 0.95, 1);
      if (t === 4) put(art(`terrain/mountain_${n}`), sx, midY + 0.3 * ts, ts, 1);
    }
    const r = frame.r[i];
    if (r && !im) {
      const img = r === 6 ? art(`resource/fruit_${n}`) : r === 1 ? art(`resource/animal_${n}`) : art(`resource/${RESOURCE_ART[r]}`);
      if (!put(img, sx, midY + 0.12 * ts, ts * (r === 1 ? 0.55 : 0.62), 1) && (r === 3 || r === 4)) {
        ctx.beginPath(); ctx.ellipse(sx + ts / 2, midY, ts * (r === 4 ? 0.12 : 0.07), ts * 0.035, 0, 0, 7);
        ctx.fillStyle = r === 4 ? '#2b4d6b' : '#e9f6ff'; ctx.fill();
      }
    }
    if (im === 1) {
      const owned = frame.o[i], tribe = owned ? playerTribe(owned) : n;
      const house = art(`building/house_${tribe}_${Math.min(level, 7)}`) || art(`building/house_${tribe}_${Math.min(level, 5)}`) || art(`building/house_${tribe}_1`);
      put(house, sx, midY + 0.2 * ts, ts * (owned ? 0.86 + Math.min(level, 5) * 0.03 : 0.62), 1);
      if (owned && frame.c[i]) put(art('misc/capital'), sx + ts * 0.3, midY - ts * 0.55, ts * 0.22);
      if (owned) {
        ctx.font = `700 ${Math.round(ts * 0.12)}px sans-serif`; ctx.textAlign = 'center';
        const label = `${level}${frame.p[i] ? ' · ' + frame.p[i] : ''}`, bw = ctx.measureText(label).width + 8;
        ctx.fillStyle = owners[owned]; ctx.fillRect(sx + ts / 2 - bw / 2, midY + ts * 0.2, bw, ts * 0.16);
        ctx.fillStyle = '#fff'; ctx.fillText(label, sx + ts / 2, midY + ts * 0.32);
      }
    } else if (im === 2) put(art('resource/ruin'), sx, midY + 0.12 * ts, ts * 0.6, 1);
    else if (im >= 23 && im <= 29) put(art(`building/monument${im - 22}_${frame.o[i] ? playerTribe(frame.o[i]) : n}`), sx, midY + 0.18 * ts, ts * 0.8, 1);
    else if (BUILDING_ART[im]) put(art(`building/${BUILDING_ART[im]}`), sx, midY + 0.18 * ts, ts * 0.8, 1);
    if (v === 1) { face(sx, sy); ctx.fillStyle = '#0006'; ctx.fill(); }   // remembered, not currently seen
  }
  if (frame.rd) {                // roads: a path between neighbouring road (or city) tiles, drawn on the top faces
    ctx.strokeStyle = '#c9a46acc'; ctx.lineWidth = Math.max(2, ts * 0.045); ctx.lineCap = 'round';
    const road = i => frame.v[i] && (frame.rd[i] > 0 || frame.im[i] === 1);
    for (const [x, y] of order) {
      const i = y * size + x;
      if (!frame.v[i] || !(frame.rd[i] > 0)) continue;
      const [sx, sy] = at(x, y), cx = sx + ts / 2, cy = sy + ROW * ts;
      for (const [dx, dy] of [[1, 0], [0, 1], [1, 1], [1, -1]]) {
        const nx = x + dx, ny = y + dy;
        if (nx < 0 || ny < 0 || nx >= size || ny >= size || !road(ny * size + nx)) continue;
        const [tx, ty] = at(nx, ny);
        ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(tx + ts / 2, ty + ROW * ts); ctx.stroke();
      }
    }
  }
  for (const [x, y] of order) {   // units, back to front
    const i = y * size + x;
    if (!frame.u[i] || !frame.v[i]) continue;
    const [sx, sy] = at(x, y), midY = sy + ROW * ts, name = UNIT[frame.u[i]] || '';
    const tribe = frame.uo[i] ? playerTribe(frame.uo[i]) : 1;
    const img = art(`unit/${tribe}_${UNIT_ART[name] || name.toLowerCase().replace(/ /g, '')}`);
    ctx.beginPath(); ctx.ellipse(sx + ts / 2, midY + ts * 0.02, ts * 0.17, ts * 0.06, 0, 0, 7);
    ctx.fillStyle = (owners[frame.uo[i]] || '#000000') + '88'; ctx.fill();
    if (!put(img, sx, midY + ts * 0.1, ts * 1.55, 0.72)) {        // the figure is ~1/3 of its canvas; feet at ~72% of its height
      const rr = ts * 0.13; ctx.beginPath(); ctx.arc(sx + ts / 2, midY - rr, rr, 0, 7); ctx.fillStyle = owners[frame.uo[i]] || '#888'; ctx.fill();
      ctx.font = `700 ${Math.round(rr)}px sans-serif`; ctx.textAlign = 'center'; ctx.fillStyle = '#fff'; ctx.fillText(name.slice(0, 1), sx + ts / 2, midY - rr * 0.65);
    }
    if (frame.h[i]) {
      ctx.font = `700 ${Math.round(ts * 0.11)}px sans-serif`; ctx.textAlign = 'center';
      const label = String(frame.h[i]), bw = ctx.measureText(label).width + 8, bx = sx + ts * 0.66, by = midY - ts * 0.5;
      ctx.fillStyle = owners[frame.uo[i]] || '#000a'; ctx.fillRect(bx, by, bw, ts * 0.15);
      ctx.fillStyle = '#fff'; ctx.fillText(label, bx + bw / 2, by + ts * 0.115);
    }
  }
  for (const [key, color] of [['from', '#ffffff'], ['to', '#ffd34d']]) {
    const tile = frame[key]; if (!tile) continue;
    const [sx, sy] = at(tile[0], tile[1]); face(sx, sy); ctx.lineWidth = 3; ctx.strokeStyle = color; ctx.stroke();
  }
}

function renderFrameInfo() {
  const f = W.frames[W.index], m = W.meta;
  if (!f || !m) return;
  const names = {1: `${m.a} · ${m.tribe_names?.[0] || ''}`, 2: `${m.b} · ${m.tribe_names?.[1] || ''}`};
  const top = Math.max(1, ...Object.values(f.scores || {}));
  html('#score-bars', [1, 2].map(p => `<div class="score-bar p${p}"><b title="${esc(names[p])}">${esc(names[p])}</b><span class="track"><span data-w="${(100 * (f.scores?.[p] || 0) / top).toFixed(1)}"></span></span><em>${number(f.scores?.[p] || 0)}</em></div>`).join(''));
  $$('#score-bars .track>span').forEach(s => s.style.width = s.dataset.w + '%');
  html('#action-line', `<span class="who p${f.player}"></span><span><b>Turn ${f.turn}</b> · ${esc(names[f.player] || '')} · ${esc(f.action || '')}${Number.isFinite(f.value) ? ` <span class="subtle">value ${f.value.toFixed(2)}</span>` : ''}</span>`);
  text('#frame-label', `${W.index + 1} / ${W.frames.length}${m.status === 'running' ? '+' : ''}`);
  $('#watch-scrub').max = Math.max(0, W.frames.length - 1); $('#watch-scrub').value = W.index;
  const log = $('#action-log'), start = Math.max(0, W.index - 40);
  log.innerHTML = W.frames.slice(start, W.index + 40).map((v, k) => `<div class="${start + k === W.index ? 'current' : ''}" data-frame="${start + k}"><small>T${v.turn}</small><span class="who p${v.player}"></span>${esc(v.action)}</div>`).join('');
  const current = log.querySelector('.current');   // scroll the list only: scrollIntoView would also move the page during playback
  if (current) {
    const top = current.getBoundingClientRect().top - log.getBoundingClientRect().top + log.scrollTop, bottom = top + current.offsetHeight;
    if (top < log.scrollTop) log.scrollTop = top;
    else if (bottom > log.scrollTop + log.clientHeight) log.scrollTop = bottom - log.clientHeight;
  }
  draw();
}

function show(index) { W.index = Math.max(0, Math.min(W.frames.length - 1, index)); renderFrameInfo(); }
function nextIndex() {
  if ($('#watch-speed').value !== '0') return W.index + 1;
  for (let k = W.index + 1; k < W.frames.length; k++) if (/End turn|Game over/.test(W.frames[k].action)) return k;
  return W.frames.length - 1;
}
function play(on) {
  W.playing = on; clearTimeout(W.timer);
  $('#watch-play').textContent = on ? '❚❚ Pause' : '▶ Play';
  if (!on) return;
  const tick = () => {
    if (!W.playing) return;
    if (W.index >= W.frames.length - 1) { if (W.meta?.status !== 'running') return play(false); W.timer = setTimeout(tick, 300); return; }
    show(nextIndex());
    W.timer = setTimeout(tick, Math.max(60, +$('#watch-speed').value || 400));
  };
  tick();
}

async function load(id) {
  if (W.id !== id) { W.id = id; W.frames = []; W.index = 0; W.meta = null; play(false); }
  if (W.loading === id) return;      // keyed by game: a stale load of another game must not block this one
  W.loading = id;
  try {
    for (;;) {
      const d = await api(`/api/watch?id=${encodeURIComponent(id)}&from=${W.frames.length}`);
      if (W.id !== id) return;
      W.meta = d.meta; W.frames.push(...d.frames);
      if (!d.frames.length) break;
    }
    const m = W.meta;
    if (m.status === 'starting') { text('#watch-title', 'Recording a game…'); return; }
    text('#watch-title', `${m.a}${m.search ? ` (search ×${m.search})` : ''} vs ${m.b}${m.bot ? ' (' + ['Easy', 'Normal', 'Hard', 'Crazy'][m.difficulty] + ')' : ''} · ${m.mode_name || 'Perfection'}`);
    $('#watch-status').hidden = false; const how = {conquest: ' by conquest', cap: ' on score at the cap', limit: '', engine: ''}[m.result?.ending] ?? '';
    setPill('watch-status', m.status === 'complete' && m.result ? (m.result.score1 === 1 ? m.a + ' won' + how : m.result.score1 === 0 ? m.b + ' won' + how : 'draw') : m.status);
    for (const id of ['watch-play', 'watch-step', 'watch-scrub']) $('#' + id).disabled = !W.frames.length;
    if (W.frames.length) renderFrameInfo();
    if (W.autoplay && W.frames.length) { W.autoplay = false; play(true); }
    if (m.status === 'failed') toast(m.error || 'Recording failed.');
  } catch (e) { toast(e.message); }
  finally { if (W.loading === id) W.loading = null; }
}

function fillWatchModels() {
  const models = modelOptions();
  fill($('#watch-a'), models, $('#watch-a').value, recommendedModel()?.id);
  fill($('#watch-b'), [{id: 'bot', label: "Built-in bot (the game's AI)"}, ...models], $('#watch-b').value, 'bot');
}
/* Open the Watch page with ``modelId`` as player 1 (from the model library). */
function openWatch(modelId) {
  fillWatchModels();
  if (modelId) $('#watch-a').value = modelId;
  location.hash = 'watch';
  $('#watch-form').scrollIntoView({block: 'nearest'});
}

function renderWatch(force) {
  fillWatchModels();
  $('#watch-empty').hidden = !!(W.id || S.watches.length);
  const markup = S.watches.length ? S.watches.map(w => `<button class="run-item ${W.id === w.id ? 'active' : ''}" data-watch-id="${esc(w.id)}"><span class="run-icon">◈</span><div><strong>${esc(w.a)} vs ${esc(w.b)}</strong><small>${date(w.started)} · ${number(w.frames)} moves · ${esc((w.tribe_names || []).join(' vs '))}</small></div>${pill(w.status)}</button>`).join('')
    : '<p class="empty-small">No recorded games yet.</p>';
  html('#watch-list', markup);
  if (!W.id && S.watches[0]) load(S.watches[0].id);
  else if (W.id && ['starting', 'running'].includes(W.meta?.status ?? 'starting')) load(W.id);   // keep polling until recorded
  if (force) draw();
}
VIEWS.watch = renderWatch;

/* Record a game and replay it as soon as its first frames arrive (about two seconds). */
async function recordGame(body) {
  const result = await api('/api/watch/new', body);
  toast('Recording a game… it starts playing here in a moment.');
  W.autoplay = true;
  $('#watch-empty').hidden = true;
  for (let tries = 0; tries < 80; tries++) {
    await load(result.id);
    if (W.id !== result.id || W.frames.length || W.meta?.status === 'failed') break;
    await new Promise(resolve => setTimeout(resolve, 750));
  }
}
$('#watch-form').addEventListener('submit', e => {
  e.preventDefault();
  submit(e.target.querySelector('button'), () => recordGame(formValues(e.target)));
});
// Keyboard: space plays or pauses, arrows step, Home and End jump.
document.addEventListener('keydown', e => {
  if (S.view !== 'watch' || !W.frames.length || e.target.closest('input, select, textarea, button') || e.ctrlKey || e.metaKey || e.altKey) return;
  const go = {ArrowRight: W.index + 1, ArrowLeft: W.index - 1, Home: 0, End: W.frames.length - 1}[e.key];
  if (e.key === ' ') { e.preventDefault(); if (W.index >= W.frames.length - 1) W.index = 0; play(!W.playing); }
  else if (go != null) { e.preventDefault(); play(false); show(e.shiftKey && e.key.startsWith('Arrow') ? W.index + (e.key === 'ArrowRight' ? 10 : -10) : go); }
});
$('#watch-list').addEventListener('click', e => { const row = e.target.closest('[data-watch-id]'); if (row) { $('#watch-empty').hidden = true; load(row.dataset.watchId); } });
$('#watch-play').addEventListener('click', () => { if (W.index >= W.frames.length - 1) W.index = 0; play(!W.playing); });
$('#watch-step').addEventListener('click', () => { play(false); show(nextIndex()); });
$('#watch-scrub').addEventListener('input', e => { play(false); show(+e.target.value); });
$('#action-log').addEventListener('click', e => { const row = e.target.closest('[data-frame]'); if (row) { play(false); show(+row.dataset.frame); } });
window.addEventListener('resize', () => { if (S.view === 'watch') draw(); });
