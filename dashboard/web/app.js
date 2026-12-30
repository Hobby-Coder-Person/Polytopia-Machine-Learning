'use strict';
/* Core of Polytopia Studio: helpers, API access, navigation, theme, polling, dialogs and search.
   Pages (home.js, analysis.js, runs.js, matches.js, models.js, replay.js, guide.js) register a render hook in
   VIEWS and read shared state from S. The page's security policy refuses inline styles: markup carries sizes in
   data-v, and html() turns them into the CSS variable --v. */
const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const finite = v => v != null && v !== '' && Number.isFinite(+v);
const number = v => !finite(v) ? '–' : Number(v).toLocaleString(undefined, {maximumFractionDigits: 2});
const percent = (v, digits = 1) => !finite(v) ? '–' : (100 * v).toFixed(digits) + '%';
const signed = (v, digits = 0) => !finite(v) ? '–' : (v >= 0 ? '+' : '−') + Math.abs(v).toFixed(digits);
const date = v => v ? new Date(v * 1000).toLocaleString(undefined, {month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit'}) : '–';
const duration = v => !finite(v) ? '–' : v < 60 ? Math.floor(v) + 's' : v < 3600 ? Math.floor(v / 60) + 'm ' + String(Math.floor(v % 60)).padStart(2, '0') + 's' : Math.floor(v / 3600) + 'h ' + String(Math.floor(v % 3600 / 60)).padStart(2, '0') + 'm';
const clock = v => { v = Math.max(0, Math.floor(v)); const h = Math.floor(v / 3600), m = Math.floor(v % 3600 / 60), s = v % 60; return (h ? h + ':' : '') + String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0'); };
const compact = v => !finite(v) ? '–' : Math.abs(v) >= 1e9 ? (v / 1e9).toFixed(2) + 'B' : Math.abs(v) >= 1e6 ? (v / 1e6).toFixed(1) + 'M' : Math.abs(v) >= 1e4 ? (v / 1e3).toFixed(1) + 'K' : Math.round(v).toLocaleString();
const bytes = b => b == null ? '–' : b >= 1024 ** 3 ? (b / 1024 ** 3).toFixed(1) + ' GB' : b >= 1024 ** 2 ? (b / 1024 ** 2).toFixed(1) + ' MB' : (b / 1024).toFixed(0) + ' KB';
const plural = (n, word) => `${number(n)} ${word}${+n === 1 ? '' : 's'}`;
const DIFFICULTY = ['Easy', 'Normal', 'Hard', 'Crazy'];
const MODE_NAMES = {1: 'Perfection', 2: 'Domination', 3: 'Glory'};

const S = {token: null, models: [], jobs: [], runs: [], watches: [], lock: null, defaults: {}, smoke: {}, presets: {}, limits: {}, jobDefaults: {}, frozen: [], legacy: {}, setup: null, view: '', connected: false};
const VIEWS = {};
const NAMES = {home: 'Home', analysis: 'Analysis', runs: 'Runs', matches: 'Matches', models: 'Models', replay: 'Replay', guide: 'Guide'};
const OLD = {start: 'home', live: 'analysis', perpetual: 'runs', training: 'matches', watch: 'replay'};       // links from before version 0.5

/* ---- small helpers ---------------------------------------------------------------------------------- */
let toastTimer;
function toast(message) {
  const t = $('#toast'); t.textContent = message; t.hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.hidden = true, 7000);
}
async function api(path, body, retried = false) {
  const response = await fetch(path, {cache: 'no-store', signal: AbortSignal.timeout(30000),
    ...(body ? {method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRF-Token': S.token}, body: JSON.stringify(body)} : {})});
  if (response.status === 403 && body && !retried) { const fresh = await api('/api/bootstrap'); S.token = fresh.token; return api(path, body, true); }
  const value = await response.json();
  if (!response.ok) throw new Error(value.error || 'The studio could not do that');
  return value;
}
function vars(root) { for (const el of root.querySelectorAll('[data-v]')) { el.style.setProperty('--v', el.dataset.v); if (el.dataset.w) el.style.setProperty('--w', el.dataset.w); } }
function html(target, value) {
  const el = typeof target === 'string' ? $(target) : target;
  if (!el || el.dataset.html === value) return false;
  el.innerHTML = value; el.dataset.html = value; vars(el); return true;
}
function text(selector, value) { const el = $(selector); if (el && el.textContent !== value) el.textContent = value; }
const STATUS = {complete: ['good', 'Complete'], running: ['live', 'Running'], starting: ['live', 'Starting'], paused: ['watch', 'Paused'], stopped: ['', 'Stopped'],
  terminated: ['', 'Terminated'], interrupted: ['watch', 'Interrupted'], failed: ['bad', 'Failed'], cancelled: ['', 'Cancelled']};
function pill(status, id) {
  const [tone, label] = STATUS[status] || ['', status || '–'];
  return `<span class="pill ${tone}"${id ? ` id="${id}"` : ''}>${esc(label)}</span>`;
}
const runStatus = r => r.live && r.pending ? {pause: 'Pausing after this generation', stop: 'Stopping after this generation'}[r.pending] : r.status;
function setPill(id, status) { const el = $('#' + id); if (el.dataset.status !== status) { el.outerHTML = pill(status, id); $('#' + id).dataset.status = status; } }
async function submit(button, work) { button.disabled = true; try { await work(); } catch (e) { toast(e.message); } finally { button.disabled = false; } }
/* A question before something that cannot be undone. Resolves to true or false. */
function ask({title, body, confirm, danger}) {
  const d = $('#ask');
  $('#ask-title').textContent = title; $('#ask-text').textContent = body;
  const yes = $('#ask-yes'); yes.textContent = confirm; yes.className = 'btn ' + (danger ? 'danger' : 'solid');
  d.returnValue = 'no'; d.showModal();
  return new Promise(resolve => d.addEventListener('close', () => resolve(d.returnValue === 'yes'), {once: true}));
}
/* A field counts unless it is switched off itself. What hides around it (a page, a group closed by the setting search) must
   not matter, or its value would silently fall back to a default. */
const inUse = el => el.name && !el.disabled && !el.closest('[data-field]')?.hidden;
function formValues(form) {
  const out = {};
  for (const el of form.elements) {
    if (!inUse(el) || (el.type === 'radio' && !el.checked)) continue;
    if (el.type === 'checkbox') out[el.name] = el.checked;
    else if (el.type === 'number') out[el.name] = el.value === '' ? undefined : Number(el.value);
    else if (el.dataset.number != null) out[el.name] = Number(el.value);
    else out[el.name] = el.value;
  }
  return out;
}
/* One form field from its description: {name, label, type, options, min, max, step, help, wide, placeholder, value}. */
function field(f) {
  const id = `${f.prefix || 'f'}-${f.name}`, limit = f.min != null ? [f.min, f.max] : S.limits[f.name] || [];
  const help = f.help ? `<small id="${id}-help">${esc(f.help)}</small>` : '', described = f.help ? ` aria-describedby="${id}-help"` : '';
  const box = `class="field${f.wide ? ' wide' : ''}${f.type === 'check' ? ' check' : ''}" data-field="${f.name}"${f.for ? ` data-for="${f.for}"` : ''}`;
  if (f.type === 'check') return `<label ${box}><input id="${id}" name="${f.name}" type="checkbox"${f.value ? ' checked' : ''}><span>${esc(f.label)}${help}</span></label>`;
  const control = f.type === 'select' ? `<select id="${id}" name="${f.name}"${f.number ? ' data-number' : ''}${described}>${(f.options || []).map(([v, l]) => `<option value="${esc(v)}"${String(v) === String(f.value) ? ' selected' : ''}>${esc(l)}</option>`).join('')}</select>`
    : f.type === 'text' ? `<input id="${id}" name="${f.name}" maxlength="${f.max || 80}" placeholder="${esc(f.placeholder || '')}" autocomplete="off"${described}>`
      : `<input id="${id}" name="${f.name}" type="number" inputmode="decimal"${finite(limit[0]) ? ` min="${limit[0]}" max="${limit[1]}"` : ''} step="${f.step || 'any'}" value="${esc(f.value ?? '')}" required${described}>`;
  return `<div ${box}><label for="${id}">${esc(f.label)}</label>${control}${help}</div>`;
}
function fill(select, items, previous, preferred) {
  // Items may carry a group: consecutive items of one group share an <optgroup>.
  let out = '', group = null;
  for (const m of items) {
    if ((m.group || null) !== group) { if (group) out += '</optgroup>'; group = m.group || null; if (group) out += `<optgroup label="${esc(group)}">`; }
    out += `<option value="${esc(m.id)}">${esc(m.label || m.name)}</option>`;
  }
  if (group) out += '</optgroup>';
  if (!items.length) out = '<option value="">No models yet</option>';
  if (select.dataset.html !== out) { select.innerHTML = out; select.dataset.html = out; }
  if (items.some(m => m.id === previous)) select.value = previous;
  else if (preferred != null && items.some(m => m.id === preferred)) select.value = preferred;
}

/* ---- models, shared by several pages ---------------------------------------------------------------- */
const MODEL_GROUP = m => m.archived ? 'Archive' : m.source === 'saved' ? 'Saved models' : m.source === 'perpetual' ? 'Training runs' : 'Training candidates';
const GROUP_ORDER = ['Saved models', 'Training runs', 'Training candidates', 'Archive'];
function playableModels() {
  // Recommended and saved models first, then run generations (newest first); quick checks and the archive last.
  return [...S.models].sort((a, b) => (a.smoke - b.smoke) || (GROUP_ORDER.indexOf(MODEL_GROUP(a)) - GROUP_ORDER.indexOf(MODEL_GROUP(b)))
    || ((b.recommended ? 1 : 0) - (a.recommended ? 1 : 0)) || (b.created - a.created));
}
const modelOptions = () => playableModels().map(m => ({id: m.id, label: m.name + (m.recommended ? ' (best)' : '') + (m.smoke ? ' (quick check)' : ''), group: MODEL_GROUP(m)}));
const recommendedModel = () => S.models.find(m => m.recommended) || playableModels()[0] || null;
const modelById = id => S.models.find(m => m.id === id);
const generationModel = (run, g) => S.models.find(m => m.run === run && m.generation === g);
/* A league opponent's readable name: 'ext:mainA_g18' is models/league/mainA_g18.pt. */
function opponentName(name) {
  const stem = String(name || '').replace(/^ext:/, '');
  if (stem === name) return name;
  return S.models.find(m => m.source === 'saved' && m.path.split('/').at(-1) === stem + '.pt')?.name || stem.replace(/_/g, ' ');
}
const modeText = modes => {
  const ids = String(modes || '1').split(','), unique = [...new Set(ids)];
  if (unique.length === 1) return MODE_NAMES[unique[0]] || unique[0];
  return unique.map(m => `${MODE_NAMES[m]} ${Math.round(100 * ids.filter(v => v === m).length / ids.length)}%`).join(', ');
};
/* Wins, draws and losses as one bar in the colours of the two sides. */
function wdl(r) {
  if (!finite(r?.games) || !r.games || !finite(r.wins)) return '';
  const part = (n, cls, word) => n ? `<span class="${cls}" data-v="${n}" title="${plural(n, word)}">${n / r.games > .07 ? n : ''}</span>` : '';
  const losses = r.losses ?? r.games - r.wins - (r.draws || 0);
  return `<div class="wdl" role="img" aria-label="${r.wins} wins, ${r.draws || 0} draws, ${losses} losses">${part(r.wins, 'w', 'win')}${part(r.draws || 0, 'd', 'draw')}${part(losses, 'l', 'loss')}</div>`;
}
/* 95% range of a score over so many independent games. */
function wilson(p, n) { const z = 3.84 / n, mid = (p + z / 2) / (1 + z), half = 1.96 * Math.sqrt(p * (1 - p) / n + z / 4 / n) / (1 + z); return [Math.max(0, mid - half), Math.min(1, mid + half)]; }
/* A score with its 95% range on a 0 to 100% scale; the line marks an even match. */
function rangeBar(r) {
  if (!finite(r?.score)) return '';
  const [lo, hi] = r.lo != null ? [r.lo, r.hi] : r.games ? wilson(r.score, r.games) : [0, 1], dark = lo > .5 ? 'ahead' : hi < .5 ? 'behind' : '';
  return `<span class="range ${dark}" role="img" aria-label="${percent(r.score)}, 95% range ${percent(lo, 0)} to ${percent(hi, 0)}"><i class="span" data-v="${(100 * lo).toFixed(1)}" data-w="${(100 * (hi - lo)).toFixed(1)}"></i><i class="dot" data-v="${(100 * r.score).toFixed(1)}"></i></span>`;
}

/* ---- navigation and theme --------------------------------------------------------------------------- */
const landing = () => !S.setup?.ready || !S.runs.some(r => r.live) ? 'home' : 'analysis';
function navigate() {
  let view = location.hash.slice(1); view = OLD[view] || view || landing();
  if (!NAMES[view]) view = landing();
  if (S.view !== view) window.scrollTo(0, 0);
  S.view = view;
  $$('.view').forEach(e => e.hidden = e.id !== 'view-' + view);
  $$('.rail a').forEach(e => { const on = e.dataset.view === view; e.classList.toggle('here', on); on ? e.setAttribute('aria-current', 'page') : e.removeAttribute('aria-current'); });
  title();
  VIEWS[view]?.(true);
}
const go = view => { if (location.hash === '#' + view) navigate(); else location.hash = view; };
function applyTheme(choice) {
  if (choice === 'auto') document.documentElement.removeAttribute('data-theme'); else document.documentElement.dataset.theme = choice;
  $$('[data-theme-choice]').forEach(b => b.setAttribute('aria-pressed', b.dataset.themeChoice === choice));
  try { localStorage.setItem('polytopia-theme', choice); } catch { /* storage unavailable */ }
  VIEWS[S.view]?.(true);
}
const themeKey = () => (document.documentElement.dataset.theme || 'auto') + (matchMedia('(prefers-color-scheme: dark)').matches ? 'd' : 'l');
$$('[data-theme-choice]').forEach(b => b.addEventListener('click', () => applyTheme(b.dataset.themeChoice)));
$$('[data-piece]').forEach(e => { e.innerHTML = Pieces.svg(e.dataset.piece, e.dataset.side || 'white'); });

/* ---- the clock in the top bar: what the machine is working on, from every page -------------------------- */
const liveRun = () => S.runs.find(r => r.live && r.status !== 'paused') || S.runs.find(r => r.live) || null;
const liveJob = () => S.jobs.find(j => j.live) || null;
const newestRun = () => S.runs.find(r => r.live) || [...S.runs].filter(r => r.generation && !r.config.smoke).sort((a, b) => (b.updated || 0) - (a.updated || 0))[0] || S.runs[0] || null;
function remaining(p) {
  if (!p?.started || !(p.fraction > 0.02)) return null;
  return (Date.now() / 1000 - p.started) * (1 - p.fraction) / p.fraction;
}
function renderClock() {
  const r = liveRun(), j = liveJob(), box = $('#clock');
  if (r) {
    const p = r.progress || {}, left = remaining(p), paused = r.status === 'paused';
    box.href = '#analysis'; box.className = 'clock ' + (paused ? 'paused' : 'ticking');
    html(box, `<span class="face"><b>${paused ? 'Paused' : 'Generation ' + number(r.active_generation || r.generation + 1)}</b><small>${esc(r.name)}</small></span><span class="face dark"><b class="digits">${paused ? 'g' + r.generation : left != null ? clock(left) : p.started ? clock(Date.now() / 1000 - p.started) : '–:––'}</b><small>${esc(paused ? 'continue any time' : left != null ? 'left in this step' : 'in this step')}</small></span>`);
  } else if (j) {
    const left = remaining(j.progress);
    box.href = '#matches'; box.className = 'clock ticking';
    html(box, `<span class="face"><b>${esc(KIND?.[j.kind]?.name || 'Match')}</b><small>${esc(j.name)}</small></span><span class="face dark"><b class="digits">${left != null ? clock(left) : j.created ? clock(Date.now() / 1000 - j.created) : '–:––'}</b><small>${left != null ? 'left in this step' : 'so far'}</small></span>`);
  } else {
    box.href = '#runs'; box.className = 'clock idle';
    html(box, '<span class="face"><b>Nothing running</b><small>Start a run or a match</small></span>');
  }
}
function title() {
  const r = liveRun(), p = r?.progress;
  document.title = (r && r.status !== 'paused' ? `g${r.active_generation || r.generation + 1}${finite(p?.fraction) && p.fraction != null ? ' ' + Math.round(100 * p.fraction) + '%' : ''} | ` : '') + NAMES[S.view] + ' | Polytopia Studio';
}
function connected(ok, message) {
  S.connected = ok; document.body.classList.toggle('offline', !ok);
  $('#connection-error').hidden = ok;
  if (!ok) $('#connection-error').textContent = message || 'The studio service is not answering. Start Dashboard-Polytopia.cmd again; training runs keep going without it.';
}

/* ---- polling ----------------------------------------------------------------------------------------- */
function absorb(state) {
  const before = new Map(S.runs.map(r => [r.id, r])), jobs = new Map(S.jobs.map(j => [j.id, j]));
  S.jobs = state.jobs || S.jobs; S.runs = state.runs || S.runs; S.lock = state.lock; S.watches = state.watches || S.watches;
  for (const r of S.runs) {            // what happened since the last look, told on every page
    const old = before.get(r.id);
    if (!old) continue;
    if (r.promoted > old.promoted) toast(`${r.name}: ${r.anchor?.name || 'the new model'} passed its test and is the new champion.`);
    else if (r.generation > old.generation) { toast(`${r.name}: generation ${r.generation} finished${finite(r.anchor_score) ? `, ${percent(r.anchor_score, 0)} against the champion` : ''}.`); refreshModels().catch(() => {}); }
    else if (old.live && !r.live) toast(`${r.name}: ${(STATUS[r.status] || ['', r.status])[1].toLowerCase()}${r.error ? '. ' + r.error : ''}.`);
  }
  for (const j of S.jobs) if (jobs.get(j.id)?.live && !j.live) { toast(`${j.name}: ${(STATUS[j.status] || ['', j.status])[1].toLowerCase()}.`); refreshModels().catch(() => {}); }
  $('#nav-live').hidden = !S.runs.some(r => r.live && r.status === 'running'); $('#nav-job').hidden = !liveJob();
  renderClock(); title();
}
async function boot() {
  try {
    const b = await api('/api/bootstrap');
    Object.assign(S, {token: b.token, models: b.models, defaults: b.defaults, smoke: b.smoke, presets: b.presets, limits: b.limits, jobDefaults: b.job_defaults, frozen: b.frozen, legacy: b.legacy, setup: b.setup});
    setupBadge(); connected(true); absorb(b); navigate();
  } catch (e) { connected(false, S.token ? undefined : e.message); setTimeout(boot, 3000); return; }
  poll();
}
async function poll() {
  try { absorb(await api('/api/state')); connected(true); VIEWS[S.view]?.(false); }
  catch (e) { connected(false); }
  setTimeout(poll, document.hidden ? 6000 : 2000);
}
async function refreshModels() { S.models = (await api('/api/models')).models; }
function setupBadge() { const b = $('#nav-setup'), s = S.setup; b.hidden = !s || s.ready; if (s && !s.ready) b.textContent = `${s.done}/${s.total}`; }

/* ---- run controls: the same buttons on Home, Analysis and Runs ------------------------------------------- */
function runButtons(r) {
  const b = (act, label, cls = 'line') => `<button type="button" class="btn ${cls}" data-run-act="${act}" data-run-id="${esc(r.id)}">${label}</button>`;
  if (!r.live) return r.can_resume ? b('resume', 'Resume run', 'solid') : '';
  const waiting = r.pending === 'pause' || r.status === 'paused';
  return (waiting && r.pending !== 'stop' ? b('continue', 'Continue', 'solid') : '') + (!r.pending && r.status !== 'paused' ? b('pause', 'Pause after this generation') : '')
    + (r.pending !== 'stop' ? b('stop', 'Stop after this generation') : '') + b('terminate', 'Terminate now', 'danger-text');
}
document.addEventListener('click', e => {
  const button = e.target.closest('[data-run-act]'); if (!button) return;
  submit(button, async () => {
    const {runAct: act, runId: id} = button.dataset, r = S.runs.find(v => v.id === id);
    if (act === 'resume') { await api('/api/perpetual/start', {resume: id}); toast(`Resuming ${r.name} with its saved settings.`); }
    else {
      if (act === 'terminate' && !await ask({title: `Terminate ${r.name}?`, body: 'The generation in progress is lost. Finished generations are kept, and the run can be resumed later.', confirm: 'Terminate now', danger: true})) return;
      const result = await api('/api/perpetual/control', {id, action: act});
      toast({pause: 'It pauses when this generation is finished.', stop: 'It stops when this generation is finished.', continue: 'Continuing with the next generation.',
        terminate: 'Run terminated' + (result.discarded_generation ? `; generation ${result.discarded_generation} was not finished and is dropped.` : '.')}[act]);
    }
    absorb(await api('/api/state')); VIEWS[S.view]?.(true);
  });
});

/* ---- search (Ctrl K): pages, runs, models, actions and the glossary --------------------------------------- */
const SEARCH = {items: [], shown: [], at: 0};
function searchItems() {
  const out = Object.entries(NAMES).map(([id, name], i) => ({name, kind: `Page ${i + 1}`, run: () => go(id)}));
  out.push({name: 'Start a new run', kind: 'Action', run: () => openRun({})}, {name: 'Play a match between two models', kind: 'Action', run: () => openMatch({kind: 'compare'})},
    {name: 'Test the best model against the bot', kind: 'Action', run: () => openMatch({kind: 'bot', model: recommendedModel()?.id})},
    {name: 'Record a new game', kind: 'Action', run: () => openReplay()});
  for (const r of S.runs) out.push({name: r.name, kind: `Run, generation ${r.generation}`, run: () => openAnalysis(r.id)});
  for (const m of playableModels()) if (!m.smoke) out.push({name: m.name, kind: m.recommended ? 'Best model' : 'Model', run: () => openModel(m.id)});
  for (const [term, meaning] of GLOSSARY) out.push({name: term, kind: 'Guide', note: meaning, run: () => { go('guide'); }});
  return out;
}
function renderSearch() {
  const words = $('#search-input').value.toLowerCase().split(/\s+/).filter(Boolean);
  SEARCH.shown = SEARCH.items.filter(i => words.every(w => (i.name + ' ' + i.kind).toLowerCase().includes(w))).slice(0, 12);
  SEARCH.at = Math.min(SEARCH.at, Math.max(0, SEARCH.shown.length - 1));
  html('#search-list', SEARCH.shown.map((i, k) => `<li role="option" id="hit-${k}" data-hit="${k}" aria-selected="${k === SEARCH.at}"><b>${esc(i.name)}</b><span>${esc(i.kind)}</span>${i.note ? `<small>${esc(i.note)}</small>` : ''}</li>`).join('') || '<li class="none">Nothing found. Try a model, a run or a page.</li>');
  $('#search-input').setAttribute('aria-activedescendant', SEARCH.shown.length ? 'hit-' + SEARCH.at : '');
}
function openSearch() { SEARCH.items = searchItems(); SEARCH.at = 0; $('#search-input').value = ''; renderSearch(); $('#search').showModal(); $('#search-input').focus(); }
function choose(k) { const item = SEARCH.shown[k]; if (item) { $('#search').close(); item.run(); } }
$('#open-search').addEventListener('click', openSearch);
$('#search-input').addEventListener('input', () => { SEARCH.at = 0; renderSearch(); });
$('#search-input').addEventListener('keydown', e => {
  if (e.key === 'Enter') { e.preventDefault(); choose(SEARCH.at); }
  else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); const n = SEARCH.shown.length || 1; SEARCH.at = (SEARCH.at + (e.key === 'ArrowDown' ? 1 : n - 1)) % n; renderSearch(); }
});
$('#search-list').addEventListener('click', e => { const hit = e.target.closest('[data-hit]'); if (hit) choose(+hit.dataset.hit); });
$$('dialog').forEach(d => d.addEventListener('click', e => { if (e.target === d) d.close('no'); }));
document.addEventListener('keydown', e => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); if (!$('#search').open) openSearch(); return; }
  if (e.ctrlKey || e.metaKey || e.altKey || e.target.closest('input, select, textarea, dialog')) return;
  if (e.key === '/' || e.key === '8') { e.preventDefault(); openSearch(); }
  else if (/^[1-7]$/.test(e.key)) go(Object.keys(NAMES)[e.key - 1]);
});
document.addEventListener('click', e => {
  const copy = e.target.closest('[data-copy]'), to = e.target.closest('[data-go]');
  if (to) go(to.dataset.go);
  if (copy) navigator.clipboard?.writeText(copy.dataset.copy).then(() => { copy.textContent = 'Copied'; setTimeout(() => copy.textContent = 'Copy', 1500); }, () => toast('Copying failed. Select the text instead.'));
});
$('#stop-service').addEventListener('click', () => submit($('#stop-service'), async () => {
  if (!await ask({title: 'Stop the studio?', body: 'This page stops working until you start Dashboard-Polytopia.cmd again. Training runs keep going.', confirm: 'Stop the studio'})) return;
  await api('/api/shutdown', {}); connected(false, 'The studio is stopped. Start Dashboard-Polytopia.cmd to open it again.');
}));
window.addEventListener('hashchange', navigate);
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => VIEWS[S.view]?.(true));
let resizing; window.addEventListener('resize', () => { clearTimeout(resizing); resizing = setTimeout(() => VIEWS[S.view]?.(true), 150); });
document.addEventListener('DOMContentLoaded', () => { try { applyTheme(localStorage.getItem('polytopia-theme') || 'auto'); } catch { applyTheme('auto'); } boot(); });
