'use strict';
/* Replay: record a game with polylearn.spectate and go through it like an annotated chess game. */
const G = {id: null, meta: null, frames: [], index: 0, playing: false, timer: null, loading: null, autoplay: false, evals: [], keys: [], turns: [], html: ''};
const W = G;                                    // the map drawing below reads the frames as W
const UNIT = ['', 'Scout', 'Warrior', 'Rider', 'Knight', 'Defender', 'Ship', 'Battleship', 'Catapult', 'Archer', 'Mind Bender', 'Swordsman', 'Giant',
  'Bunny', 'Boat', 'Polytaur', 'Navalon', 'Dragon Egg', 'Baby Dragon', 'Fire Dragon', 'Amphibian', 'Tridention', 'Mooni', 'Battle Sled', 'Ice Fortress',
  'Ice Archer', 'Crab', 'Gaami', 'Hexapod', 'Doomux', 'Phychi', 'Kiton', 'Exida', 'Centipede', 'Segment', 'Raychi', 'Shaman', 'Dagger', 'Cloak',
  'Cloak Boat', 'Pirate', 'Bombership', 'Scoutship', 'Transportship', 'Rammership', 'Juggernaut'];
const RESOURCE_COLOR = {1: '#b07a4a', 2: '#f2d45c', 3: '#7fd3ff', 4: '#c7d6e6', 5: '#9aa3ad', 6: '#e8577a', 7: '#b88be0', 8: '#ff9a6b', 9: '#6fd6a5'};

const FILES = 'abcdefghijklmnopqrstuvwxyz';
const square = p => p ? FILES[p[0]] + (p[1] + 1) : '';
const squares = () => $('#replay-squares').checked;
/* Letters and numbers along the two lower edges of the map, as on a chessboard. */
function coordinates(ctx, size, tile, centre, half) {
  ctx.save(); ctx.font = `600 ${Math.max(9, Math.min(15, Math.round(tile * .17)))}px ${cssVar('--display')}`; ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.fillStyle = cssVar('--ink-3');
  for (let k = 0; k < size; k++) {
    const [ax, ay] = centre(k, size - 1), [bx, by] = centre(size - 1, k);
    ctx.fillText(FILES[k], ax - tile * .34, ay + half * .95 + tile * .1); ctx.fillText(k + 1, bx + tile * .34, by + half * .95 + tile * .1);
  }
  ctx.restore();
}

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
  const width = canvas.clientWidth || 900, tw = Math.min(width / (size + 1), 96), th = tw / 2, lift = th * .28;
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
  coordinates(ctx, size, tw, (x, y) => { const [cx, cy] = pos(x, y); return [cx, cy]; }, th / 2);
  const diamond = (cx, cy, dy = 0) => { ctx.beginPath(); ctx.moveTo(cx, cy - th / 2 + dy); ctx.lineTo(cx + tw / 2, cy + dy); ctx.lineTo(cx, cy + th / 2 + dy); ctx.lineTo(cx - tw / 2, cy + dy); ctx.closePath(); };
  const p1 = cssVar('--p1'), p2 = cssVar('--p2'), owners = {1: p1, 2: p2};
  const order = [];
  for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) order.push([x, y]);
  order.sort((a, b) => (a[0] + a[1]) - (b[0] + b[1]));
  for (const [x, y] of order) {
    const i = y * size + x, [cx, cy] = pos(x, y), v = frame.v[i], t = frame.t[i];
    if (!v) { diamond(cx, cy); ctx.fillStyle = cssVar(squares() && (x + y) % 2 ? '--map-fog-2' : '--map-fog'); ctx.fill(); continue; }
    const base = terrainColor(t), up = t >= 3 && t !== 7 ? -lift : 0;   // land is raised; water and wetland stay flat
    if (up) {   // low-poly extrusion: two darker side faces
      ctx.beginPath(); ctx.moveTo(cx - tw / 2, cy + up); ctx.lineTo(cx, cy + th / 2 + up); ctx.lineTo(cx, cy + th / 2); ctx.lineTo(cx - tw / 2, cy); ctx.closePath(); ctx.fillStyle = shade(base, -.28); ctx.fill();
      ctx.beginPath(); ctx.moveTo(cx + tw / 2, cy + up); ctx.lineTo(cx, cy + th / 2 + up); ctx.lineTo(cx, cy + th / 2); ctx.lineTo(cx + tw / 2, cy); ctx.closePath(); ctx.fillStyle = shade(base, -.4); ctx.fill();
    }
    diamond(cx, cy, up); ctx.fillStyle = base; ctx.fill(); ctx.strokeStyle = cssVar('--map-edge'); ctx.lineWidth = 1; ctx.stroke();
    if (squares() && (x + y) % 2) { diamond(cx, cy, up); ctx.fillStyle = '#0b1a2830'; ctx.fill(); }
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
  fetch('/assets/manifest.json').then(r => r.ok ? r.json() : null).then(m => { ART.manifest = m; if (m && S.view === 'replay') draw(); })
    .catch(() => {});
}
function art(name) {
  const m = ART.manifest;
  if (!m || !m.sizes[name]) return null;
  let img = ART.images[name];
  if (!img) {
    img = ART.images[name] = new Image();
    img.onload = () => { if (S.view === 'replay') scheduleDraw(); };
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
  const ts = Math.min(width / (size + 1), 150);               // tile width in CSS pixels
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
    if (!v) { face(sx, sy); ctx.fillStyle = cssVar(squares() && (x + y) % 2 ? '--map-fog-2' : '--map-fog'); ctx.fill(); continue; }
    if (t === 1 || t === 7) put(art('terrain/water'), sx, sy, ts);
    else if (t === 2) put(art('terrain/ocean'), sx, sy, ts);
    else if (t === 6) put(art('terrain/ice'), sx, sy, ts);
    else put(art(`terrain/ground_${n}`), sx, sy, ts);
    if (squares() && (x + y) % 2) { face(sx, sy); ctx.fillStyle = '#0b1a2838'; ctx.fill(); }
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
  // last, below the tiles' sides: these are as deep as a third of a tile
  coordinates(ctx, size, ts, (x, y) => { const [sx, sy] = at(x, y); return [sx + ts / 2, sy + ROW * ts + ts * .3]; }, ROW * ts);
}


/* ---- reading the game: evaluation, key moments, notation --------------------------------------------- */
/* Player 1's chances at every frame, 0 to 1. A model trained on results alone says -1 (lost) to +1 (won). Older models were
   also rewarded for score, so their judgement has no fixed scale: for those the bar shows the share of the points. */
function study() {
  const values = G.frames.map(f => f.player === 1 && finite(f.value) && f.value != null ? f.value : null), scale = Math.max(1, ...values.filter(v => v != null).map(Math.abs));
  let now = null; G.byPoints = scale > 1.05 || !values.some(v => v != null);
  G.evals = values.map(v => { if (v != null) now = v; return now; });
  G.share = G.frames.map((f, i) => { const a = f.scores?.[1], b = f.scores?.[2]; return G.byPoints ? (a + b > 0 ? a / (a + b) : .5) : G.evals[i] == null ? .5 : .5 + G.evals[i] / 2; });
  G.turns = []; G.frames.forEach((f, i) => { let t = last(G.turns); if (!t || t.turn !== f.turn) { t = {turn: f.turn, sides: {1: [], 2: []}, start: i}; G.turns.push(t); } (t.sides[f.player] || t.sides[1]).push(i); });
  // A key moment: Player 1's estimate at the start of a turn against the start of its next one.
  const starts = G.turns.filter(t => t.sides[1].length).map(t => ({t, v: G.share[t.sides[1][0]]})); G.keys = [];
  starts.forEach((s, k) => { const change = (starts[k + 1]?.v ?? s.v) - s.v; s.t.mark = change >= .1 ? '!' : change <= -.1 ? '?' : ''; s.t.change = change; if (s.t.mark) G.keys.push(s.t.sides[1][0]); });
}
/* The engine's names in plain words: "Build HarvestFruit" is "Harvest fruit", "City reward SuperUnit" is "Reward: super unit". */
function plain(name) {
  const words = v => v.replace(/([a-z])([A-Z0-9])/g, '$1 $2').toLowerCase(), first = v => v[0].toUpperCase() + v.slice(1), [verb, ...rest] = name.split(' '), what = rest.join(' ');
  if (verb === 'Build') return /^(Harvest|Hunting|Fishing|Grow|Clear|Burn|StarFishing)/.test(what) ? first(words(what)) : `Build ${words(what)}`;
  if (name.startsWith('City reward ')) return `Reward: ${words(name.slice(12))}`;
  return name && first(words(name));
}
function notation(f) {
  const name = plain(f.action || ''), size = G.meta?.size || 11, at = p => p[1] * size + p[0];
  if (!f.from && !f.to) return name;
  const unit = f.from ? UNIT[f.u[at(f.from)]] : '';
  if (name === 'Move' && f.from && f.to) return `${unit || 'Unit'} ${square(f.from)}–${square(f.to)}`;
  if (name === 'Attack' && f.from && f.to) return `${unit || 'Unit'} ${square(f.from)}×${square(f.to)}`;
  return `${name} ${square(f.to || f.from)}`;
}
const playerName = p => p === 1 ? G.meta.a : G.meta.b;
function plate(p, f) {
  const units = f.u.filter((u, i) => u && f.uo[i] === p).length, cities = f.im.filter((v, i) => v === 1 && f.o[i] === p).length, score = f.scores?.[p], seen = f.player === p ? '' : ' seen';
  html(`#plate-${p}`, `<i class="p${p}"></i><b>${esc(playerName(p))}</b><small>${esc(G.meta.tribe_names?.[p - 1] || '')}</small><span class="stats"><span><strong>${number(score)}</strong> points</span><span><strong>${cities}</strong> ${cities === 1 ? 'city' : 'cities'}${seen}</span><span><strong>${units}</strong> ${units === 1 ? 'unit' : 'units'}${seen}</span></span>`);
  $(`#plate-${p}`).classList.toggle('turn', f.player === p);
}
function drawGraph() {
  const c = $('#graph'), ratio = devicePixelRatio || 1, w = c.clientWidth, h = 84, n = Math.max(1, G.share.length - 1), ctx = c.getContext('2d');
  c.width = w * ratio; c.height = h * ratio; ctx.scale(ratio, ratio); ctx.fillStyle = '#1c2732'; ctx.fillRect(0, 0, w, h); if (!G.share.length) return;
  const X = i => i / n * w, Y = v => (1 - v) * h; ctx.beginPath(); ctx.moveTo(0, h); G.share.forEach((v, i) => ctx.lineTo(X(i), Y(v))); ctx.lineTo(w, h); ctx.closePath(); ctx.fillStyle = '#e9eff3'; ctx.fill();
  ctx.strokeStyle = cssVar('--here'); ctx.lineWidth = 1.5; ctx.beginPath(); ctx.moveTo(0, h / 2); ctx.lineTo(w, h / 2); ctx.stroke();
  for (const i of G.keys) { const t = G.turns.find(v => v.sides[1][0] === i); ctx.beginPath(); ctx.arc(X(i), Y(G.share[i]), 4, 0, 7); ctx.fillStyle = t.mark === '!' ? '#2f9c63' : '#d9534a'; ctx.fill(); ctx.strokeStyle = '#fff'; ctx.stroke(); }
  ctx.fillStyle = '#d9534a'; ctx.fillRect(X(G.index) - 1, 0, 2, h);
}
function renderMoves() {
  const single = G.meta.bot, key = `${G.id}:${G.frames.length}`;
  if (G.html !== key) {
    G.html = key; const cell = (t, p) => `<div class="side">${t.sides[p].map(i => `<button type="button" data-frame="${i}">${esc(notation(G.frames[i]))}</button>`).join('')}${p === 1 && t.mark ? `<span class="sym ${t.mark === '!' ? 'up' : 'down'}" title="${esc(G.meta.a)}’s ${G.byPoints ? 'share of the points' : 'estimate'} ${t.change > 0 ? 'rose' : 'fell'} by ${Math.round(100 * Math.abs(t.change))} points by its next turn">${t.mark}</span>` : ''}</div>`;
    html('#moves', G.turns.map(t => `<div class="turn${single ? ' single' : ''}"><b>${t.turn}.</b>${cell(t, 1)}${single ? '' : cell(t, 2)}</div>`).join(''));
    text('#moves-sub', `${single ? 'The bot’s moves are not recorded. ' : ''}! and ? mark turns after which ${G.byPoints ? `${G.meta.a}’s share of the points rose or fell by 10%` : `${G.meta.a} saw its chances rise or fall by 10%`}.`);
  }
  $('#moves .here')?.classList.remove('here'); const now = $(`#moves [data-frame="${G.index}"]`), box = $('#moves'); if (!now) return; now.classList.add('here');
  const top = now.getBoundingClientRect().top - box.getBoundingClientRect().top; if (top < 0 || top > box.clientHeight - 30) box.scrollTop += top - box.clientHeight / 3;       // the list only, never the page
}
function renderFrame() {
  const f = G.frames[G.index]; if (!f || !G.meta) return; plate(1, f); plate(2, f);
  const share = G.share[G.index], v = G.evals[G.index]; $('#replay-eval').outerHTML = evalBar(100 * share, percent(share, 0)).replace('class="evalbar"', 'class="evalbar" id="replay-eval"'); vars($('.arena-row'));
  html('#replay-now', `<b>Turn ${f.turn}</b>, ${esc(playerName(f.player))}: ${esc(notation(f))}<br><span class="quiet">${G.byPoints ? `The bar shows ${esc(G.meta.a)}’s share of the points: ${percent(share, 0)}. ${v != null ? 'This older model’s own judgement has no fixed scale.' : ''}` : `${esc(G.meta.a)} rates its chances at about ${percent(share, 0)}.`}</span>`);
  text('#replay-count', `Move ${G.index + 1} of ${G.frames.length}${G.meta.status === 'running' ? ', still recording' : ''}`); renderMoves(); drawGraph(); draw();
}
const show = i => { G.index = Math.max(0, Math.min(G.frames.length - 1, i)); renderFrame(); };
function nextFrame() { if ($('#replay-speed').value !== '0') return G.index + 1; for (let k = G.index + 1; k < G.frames.length; k++) if (G.frames[k].turn !== G.frames[G.index].turn) return k; return G.frames.length - 1; }
function play(on) {
  G.playing = on; clearTimeout(G.timer); text('#replay-play', on ? 'Pause' : 'Play'); if (!on) return;
  if (G.index >= G.frames.length - 1 && G.meta?.status !== 'running') G.index = 0;
  const tick = () => { if (!G.playing) return; if (S.view !== 'replay') return play(false); if (G.index >= G.frames.length - 1) { if (G.meta?.status !== 'running') return play(false); G.timer = setTimeout(tick, 300); return; } show(nextFrame()); G.timer = setTimeout(tick, Math.max(40, +$('#replay-speed').value || 600)); }; tick();
}
const ENDING = {conquest: 'by conquest', cap: 'on points at the turn cap', limit: 'on points'};
async function loadGame(id) {
  if (G.id !== id) { G.id = id; G.frames = []; G.index = 0; G.meta = null; G.html = ''; play(false); }
  if (G.loading === id) return; G.loading = id;                    // keyed by game: a slow load of another game must not block this one
  try {
    const before = G.frames.length;
    for (;;) { const d = await api(`/api/watch?id=${encodeURIComponent(id)}&from=${G.frames.length}`); if (G.id !== id) return; G.meta = d.meta; G.frames.push(...d.frames); if (!d.frames.length) break; }
    const m = G.meta, w = m.result; if (m.status === 'starting') return text('#replay-sub', 'The recorder is starting…');
    text('#replay-sub', `${m.a} against ${m.b}${m.bot ? ` (${DIFFICULTY[m.difficulty]})` : ''}, ${m.mode_name || 'Perfection'} on ${m.size}×${m.size}. ${w ? (w.score1 === .5 ? 'A draw' : `${w.score1 === 1 ? m.a : m.b} won`) + ` ${ENDING[w.ending] || ''} in turn ${w.turn}.` : m.status === 'failed' ? 'The recording failed.' : 'Still recording.'}`);
    if (G.frames.length && (G.frames.length !== before || !G.html)) { study(); renderFrame(); }
    if (G.autoplay && G.frames.length) { G.autoplay = false; play(true); } if (m.status === 'failed') toast(m.error || 'The recording failed.');
  } catch (e) { toast(e.message); } finally { if (G.loading === id) G.loading = null; }
}
function buildReplayForm() {
  if ($('#replay-a')) return;
  html('#replay-fields', [{name: 'a', label: 'Player 1', type: 'select'}, {name: 'b', label: 'Player 2', type: 'select'}, {name: 'mode', label: 'Game mode', type: 'select', number: true, options: [[2, 'Domination'], [1, 'Perfection'], [3, 'Glory']], value: 2}, {name: 'difficulty', label: 'Bot', type: 'select', number: true, options: LEVELS, value: 3},
    {name: 'size', label: 'Map', type: 'select', number: true, options: [[11, '11×11, small'], [14, '14×14, medium'], [16, '16×16, large'], [18, '18×18, huge']], value: 11}, {name: 'turns', label: 'Turn cap', value: 50, min: 3, max: 300, step: 1}, {name: 'search', label: 'Turn search for player 1', value: 0, min: 0, max: 32, step: 1, help: 'Plans per turn; 0 is off'}].map(f => field({...f, prefix: 'replay'})).join(''));
}
function fillReplay(model) { buildReplayForm(); const list = modelOptions(), f = $('#replay-form').elements; fill(f.a, list, model || f.a.value, recommendedModel()?.id); fill(f.b, [{id: 'bot', label: 'The built-in bot'}, ...list], f.b.value, 'bot'); }
function openReplay(model) { fillReplay(model); $('#replay-form-panel').hidden = false; go('replay'); window.scrollTo(0, 0); }
async function recordGame(body) {
  const {id} = await api('/api/watch/new', body); $('#replay-form-panel').hidden = true; $('#replay-empty').hidden = true; toast('Recording. The game starts here in a moment.'); G.autoplay = true;
  for (let tries = 0; tries < 80; tries++) { await loadGame(id); if (G.id !== id || G.frames.length || G.meta?.status === 'failed') break; await new Promise(r => setTimeout(r, 750)); }
}
VIEWS.replay = force => {
  fillReplay(); $('#replay-empty').hidden = !!(G.id || S.watches.length);
  html('#game-list', S.watches.map(w => `<button type="button" class="row${G.id === w.id ? ' here' : ''}" data-game="${esc(w.id)}"><span class="pc">${Pieces.svg('pawn', w.result?.score1 === 1 ? 'white' : 'black')}</span><span><strong>${esc(w.a)} against ${esc(w.b)}</strong><small>${date(w.started)}, ${w.result ? (w.result.score1 === 1 ? 'player 1 won' : w.result.score1 === 0 ? 'player 2 won' : 'draw') + ` in turn ${w.result.turn}` : (STATUS[w.status] || ['', w.status])[1]}</small></span></button>`).join('') || '<p class="none">None yet.</p>');
  if (!G.id && S.watches[0]) loadGame(S.watches[0].id); else if (G.id && ['starting', 'running'].includes(G.meta?.status ?? 'starting')) loadGame(G.id);
  if (force && G.frames.length) renderFrame();
};
$('#replay-new').addEventListener('click', () => { const p = $('#replay-form-panel'); p.hidden = !p.hidden; if (!p.hidden) $('#replay-a').focus(); }); $('#replay-cancel').addEventListener('click', () => { $('#replay-form-panel').hidden = true; });
$('#replay-form').addEventListener('submit', e => { e.preventDefault(); submit($('button[type=submit]', e.target), () => { checkForm(e.target); return recordGame(formValues(e.target)); }); });
$('#game-list').addEventListener('click', e => { const row = e.target.closest('[data-game]'); if (row) loadGame(row.dataset.game).then(() => VIEWS.replay(false)); });
$('#moves').addEventListener('click', e => { const b = e.target.closest('[data-frame]'); if (b) { play(false); show(+b.dataset.frame); } });
$('#graph').addEventListener('pointerdown', e => { const c = e.currentTarget, move = v => { play(false); show(Math.round((v.clientX - c.getBoundingClientRect().left) / c.clientWidth * (G.frames.length - 1))); }; move(e); c.setPointerCapture(e.pointerId); c.onpointermove = move; c.onpointerup = () => { c.onpointermove = null; }; });
for (const [id, to] of [['first', () => 0], ['back', () => G.index - 1], ['step', nextFrame], ['last', () => G.frames.length - 1], ['key', () => G.keys.find(i => i > G.index) ?? G.keys[0] ?? G.index]]) $('#replay-' + id).addEventListener('click', () => { if (!G.frames.length) return; if (id === 'key' && !G.keys.length) return toast('No turn in this game changed the balance by 10%.'); play(false); show(to()); });
$('#replay-play').addEventListener('click', () => G.frames.length && play(!G.playing)); $('#replay-squares').addEventListener('change', draw);
document.addEventListener('keydown', e => {
  if (S.view !== 'replay' || !G.frames.length || e.target.closest('input, select, textarea, dialog') || e.ctrlKey || e.metaKey || e.altKey) return;
  const step = e.shiftKey ? 10 : 1, to = {ArrowRight: G.index + step, ArrowLeft: G.index - step, Home: 0, End: G.frames.length - 1}[e.key];
  if (e.key === ' ' && !e.target.closest('button, a, summary')) { e.preventDefault(); play(!G.playing); } else if (to != null) { e.preventDefault(); play(false); show(to); }
});
