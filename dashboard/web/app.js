'use strict';
/* Core of Polytopia Studio: helpers, API access, navigation, theme and polling.
   Views (start.js, live.js, perpetual.js, training.js, models.js, watch.js) register a
   render hook in VIEWS and read shared state from S. */
const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const number = v => v == null || !Number.isFinite(+v) ? '—' : Number(v).toLocaleString(undefined, {maximumFractionDigits: 2});
const percent = (v, digits = 1) => v == null || !Number.isFinite(+v) ? '—' : (100 * v).toFixed(digits) + '%';
const signed = (v, digits = 0) => v == null || !Number.isFinite(+v) ? '—' : (v >= 0 ? '+' : '−') + Math.abs(v).toFixed(digits);
const date = v => v ? new Date(v * 1000).toLocaleString(undefined, {month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit'}) : '—';
const duration = v => !Number.isFinite(+v) ? '—' : v < 60 ? Math.floor(v) + 's' : v < 3600 ? Math.floor(v / 60) + 'm ' + Math.floor(v % 60) + 's' : Math.floor(v / 3600) + 'h ' + Math.floor(v % 3600 / 60) + 'm';
const compact = v => v == null || !Number.isFinite(+v) ? '—' : Math.abs(v) >= 1e9 ? (v / 1e9).toFixed(2) + 'B' : Math.abs(v) >= 1e6 ? (v / 1e6).toFixed(1) + 'M' : Math.abs(v) >= 1e4 ? (v / 1e3).toFixed(1) + 'K' : Math.round(v).toLocaleString();
const bytes = b => b == null ? '—' : b >= 1024 ** 3 ? (b / 1024 ** 3).toFixed(1) + ' GB' : b >= 1024 ** 2 ? (b / 1024 ** 2).toFixed(1) + ' MB' : (b / 1024).toFixed(0) + ' KB';
const S = {token: null, models: [], jobs: [], runs: [], watches: [], lock: null, defaults: {}, smoke: {}, jobDefaults: {}, setup: null, view: '', connected: false};
const VIEWS = {};
const NAMES = {start: 'Start here', live: 'Live', perpetual: 'Perpetual', training: 'Training', models: 'Models', watch: 'Watch a game'};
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
  if (!response.ok) throw new Error(value.error || 'Request failed');
  return value;
}
function pill(status, id) {
  const type = ['complete', 'confirmed', 'PASS'].includes(status) ? 'good' : ['running', 'starting'].includes(status) ? 'running'
    : ['failed', 'cancelled', 'interrupted', 'terminated'].includes(status) ? 'bad' : ['paused', 'stopped'].includes(status) ? 'warn' : '';
  return `<span class="pill ${type}"${id ? ` id="${id}"` : ''}>${esc(status)}</span>`;
}
function setPill(id, status) { $('#' + id).outerHTML = pill(status, id); }
function setBar(el, fraction) {
  el.classList.toggle('indeterminate', fraction == null);
  if (fraction != null) el.querySelector('span').style.width = Math.max(0, Math.min(100, fraction * 100)) + '%';
}
function html(selector, value) { const el = typeof selector === 'string' ? $(selector) : selector; if (el && el.dataset.html !== value) { el.innerHTML = value; el.dataset.html = value; } }
function text(selector, value) { const el = $(selector); if (el && el.textContent !== value) el.textContent = value; }
function formValues(form) {
  const out = {};
  for (const el of form.elements) {
    if (!el.name || el.disabled || el.closest('[hidden]')) continue;
    if (el.type === 'checkbox') out[el.name] = el.checked;
    else if (el.type === 'number') out[el.name] = el.value === '' ? undefined : Number(el.value);
    else if (el.tagName === 'SELECT' && /^-?\d+$/.test(el.value) && !['model', 'opponent', 'a', 'b', 'init', 'modes'].includes(el.name)) out[el.name] = Number(el.value);
    else out[el.name] = el.value;
  }
  return out;
}
async function submit(button, work) { button.disabled = true; try { await work(); } catch (e) { toast(e.message); } finally { button.disabled = false; } }
function fill(select, items, previous, preferred) {
  // Items may carry a group: consecutive items of one group share an <optgroup>.
  let html = '', group = null;
  for (const m of items) {
    if ((m.group || null) !== group) { if (group) html += '</optgroup>'; group = m.group || null; if (group) html += `<optgroup label="${esc(group)}">`; }
    html += `<option value="${esc(m.id)}">${esc(m.label || m.name)}</option>`;
  }
  if (group) html += '</optgroup>';
  if (!items.length) html = '<option value="">No models yet: see Start here</option>';
  if (select.dataset.html !== html) { select.innerHTML = html; select.dataset.html = html; }
  if (items.some(m => m.id === previous)) select.value = previous;
  else if (preferred && items.some(m => m.id === preferred)) select.value = preferred;
}
const MODEL_GROUP = m => m.archived ? 'Archive' : m.source === 'saved' ? 'Saved models' : m.source === 'perpetual' ? 'Training runs' : 'Training candidates';
const GROUP_ORDER = ['Saved models', 'Training runs', 'Training candidates', 'Archive'];
function playableModels() {
  // Recommended and saved models first, then run generations (newest first); workflow checks and the archive last.
  return [...S.models].sort((a, b) => (a.smoke - b.smoke) || (GROUP_ORDER.indexOf(MODEL_GROUP(a)) - GROUP_ORDER.indexOf(MODEL_GROUP(b)))
    || ((b.recommended ? 1 : 0) - (a.recommended ? 1 : 0)) || (b.created - a.created));
}
function modelOptions() {
  return playableModels().map(m => ({id: m.id, label: m.name + (m.recommended ? '  ★ recommended' : '') + (m.smoke ? ' · check' : ''), group: MODEL_GROUP(m)}));
}
function recommendedModel() { return S.models.find(m => m.recommended) || playableModels()[0] || null; }
function setupBadge() {
  const b = $('#nav-setup'), s = S.setup;
  b.hidden = !s || s.ready; if (s && !s.ready) b.textContent = `${s.done}/${s.total}`;
}

function landing() { return !S.setup?.ready || !S.runs.length ? 'start' : 'live'; }
function navigate() {
  let view = location.hash.slice(1) || landing();
  if (!NAMES[view]) view = landing();
  if (S.view !== view) window.scrollTo(0, 0);
  S.view = view;
  $$('.view').forEach(e => e.hidden = e.id !== 'view-' + view);
  $$('nav a').forEach(e => { const on = e.dataset.view === view; e.classList.toggle('active', on); on ? e.setAttribute('aria-current', 'page') : e.removeAttribute('aria-current'); });
  $('#breadcrumb').textContent = 'Workspace / ' + NAMES[view];
  document.title = NAMES[view] + ' · Polytopia Studio';
  VIEWS[view]?.(true);
}

function applyTheme(choice) {
  if (choice === 'auto') document.documentElement.removeAttribute('data-theme'); else document.documentElement.dataset.theme = choice;
  $$('[data-theme-choice]').forEach(b => b.setAttribute('aria-pressed', b.dataset.themeChoice === choice));
  try { localStorage.setItem('polytopia-theme', choice); } catch { /* storage unavailable */ }
  VIEWS[S.view]?.(true);
}
$$('[data-theme-choice]').forEach(b => b.addEventListener('click', () => applyTheme(b.dataset.themeChoice)));
try { applyTheme(localStorage.getItem('polytopia-theme') || 'auto'); } catch { applyTheme('auto'); }

function connected(ok, message) {
  S.connected = ok;
  $('#connection').textContent = ok ? (S.lock ? 'Compute busy' : 'Connected') : 'Offline';
  $('#connection').className = 'pill ' + (ok ? (S.lock ? 'running' : 'good') : 'bad');
  $('#connection-error').hidden = ok; if (!ok) $('#connection-error').textContent = message || 'The local service is not responding. Start Dashboard-Polytopia.cmd again.';
}
function absorb(state) {
  S.jobs = state.jobs || S.jobs; S.runs = state.runs || S.runs; S.lock = state.lock; S.watches = state.watches || S.watches;
  $('#nav-live').hidden = !S.runs.some(r => r.live && r.status === 'running');
  $('#nav-job').hidden = !S.jobs.some(j => j.live);
}
async function boot() {
  try {
    const b = await api('/api/bootstrap');
    S.token = b.token; S.models = b.models; S.defaults = b.defaults; S.smoke = b.smoke; S.presets = b.presets; S.jobDefaults = b.job_defaults; S.frozen = b.frozen; S.legacy = b.legacy; S.setup = b.setup;
    setupBadge();
    $('#spec-net').textContent = `PolyNet-${b.defaults.width}×${b.defaults.blocks}`;
    absorb(b); connected(true); navigate();
  } catch (e) { connected(false, e.message); setTimeout(boot, 3000); return; }
  poll();
}
async function poll() {
  try { absorb(await api('/api/state')); connected(true); VIEWS[S.view]?.(false); }
  catch (e) { connected(false); }
  setTimeout(poll, document.hidden ? 6000 : 2000);
}
async function refreshModels() { S.models = (await api('/api/models')).models; }
window.addEventListener('hashchange', navigate);
$('#stop-service').addEventListener('click', () => submit($('#stop-service'), async () => {
  if (!confirm('Stop the local dashboard service? Training runs keep going.')) return;
  await api('/api/shutdown', {}); connected(false, 'Service stopped. Start Dashboard-Polytopia.cmd to reopen it.');
}));
document.addEventListener('DOMContentLoaded', boot);
