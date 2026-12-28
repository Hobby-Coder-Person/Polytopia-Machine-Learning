'use strict';
/* Live view: polls /api/run for the selected campaign. */
const L = {run: null, data: null, chartKey: '', busy: false};
const PIPE = [['selfplay', 'Self-play'], ['train', 'Train'], ['telemetry', 'Anchor'], ['panel', 'Panel'],
  ['bot', 'Bot'], ['promotion', 'Promote'], ['commit', 'Commit']];
const TIME_PARTS = [['selfplay', 'Self-play'], ['train', 'Training'], ['telemetry', 'Anchor games'], ['panel', 'Panel'], ['bot', 'Bot games'], ['promotion', 'Promotion rung']];

function chooseRun() {
  const ids = S.runs.map(r => r.id);
  const starting = P.started && P.started.id === L.run && Date.now() - P.started.at < 60000;
  if (!starting && (!L.run || !ids.includes(L.run))) L.run = (S.runs.find(r => r.live) || S.runs.find(r => !r.config.smoke && r.generation) || S.runs[0])?.id || null;
  const select = $('#live-run');
  const markup = S.runs.map(r => `<option value="${esc(r.id)}">${esc(r.name)} · g${r.generation}${r.config.smoke ? ' · check' : ''}${r.live ? ' · live' : ''}</option>`).join('');
  if (select.dataset.html !== markup) { select.innerHTML = markup; select.dataset.html = markup; }
  if (L.run) select.value = L.run;
}

function renderHero(d) {
  const h = d.ratings, latest = h.at(-1) || {}, tenAgo = h.at(-11);
  $('#hero-elo').textContent = Number.isFinite(latest.elo) ? signed(latest.elo) + ' Elo' : '—';
  const band = latest.elo_se ? ` · 95% band ±${(1.96 * latest.elo_se).toFixed(0)}` : '';
  const gain = tenAgo && Number.isFinite(tenAgo.elo) && Number.isFinite(latest.elo) ? latest.elo - tenAgo.elo : null;
  const sub = $('#hero-sub'); sub.replaceChildren(`Generation ${number(d.run.generation)}${band}`);
  if (gain != null) { sub.append(' · '); const b = document.createElement('b'); b.textContent = signed(gain) + ' over the last 10 generations'; sub.append(b); }
  Charts.spark($('#hero-spark'), h.map(r => r.elo));
  const cells = [['Games played', compact(d.run.totals?.games)], ['Decisions trained', compact(d.run.totals?.decisions)],
    ['Anchor promotions', number(d.run.promotions ? d.events.filter(e => e.type === 'promoted').length : 0)], ['Compute time', duration(d.run.wall_s)]];
  $('#hero-row').replaceChildren(...cells.map(([label, value]) => {
    const div = document.createElement('div'), s = document.createElement('span'), strong = document.createElement('strong');
    s.textContent = label; strong.textContent = value; div.append(s, strong); return div;
  }));
}

function renderNow(d) {
  const r = d.run, p = r.progress || {};
  text('#now-title', r.live && r.status === 'running' ? `Generation ${r.active_generation || r.generation + 1}` : `Generation ${r.generation}`);
  setPill('now-status', r.pending ? r.pending + ' requested' : r.status);
  text('#now-stage', r.stage || '');
  setBar($('#now-progress'), r.live && r.status === 'running' ? (p.fraction ?? null) : r.status === 'complete' ? 1 : 0);
  const elapsed = p.started ? Date.now() / 1000 - p.started : null;
  const eta = p.fraction > 0.02 && elapsed ? elapsed * (1 - p.fraction) / p.fraction : null;
  text('#now-left', r.live ? (p.total ? `${number(p.done)} / ${number(p.total)}` : '') : (r.error || ''));
  text('#now-right', r.live && eta != null ? `about ${duration(eta)} left in this step` : r.updated ? 'Updated ' + date(r.updated) : '');
  const index = r.live && r.status === 'running' ? (p.index ?? -1) : -1;
  const last = d.ratings.at(-1);
  html('#pipeline', PIPE.map(([key, label], i) => {
    const t = last?.times?.[key];
    const state = i < index ? 'done' : i === index ? 'current' : '';
    return `<div class="pipe-step ${state}" role="listitem"><b>${label}</b><small>${t != null ? duration(t) + ' last' : '—'}</small></div>`;
  }).join(''));
}

function kpi(label, value, note, tone = '') { return `<div class="kpi"><span>${esc(label)}</span><strong class="${tone}">${esc(value)}</strong><small>${esc(note)}</small></div>`; }

function renderKpis(d) {
  const h = d.ratings, last = h.at(-1) || {}, prev = h.at(-2) || {};
  const loss = last.value_loss, delta = Number.isFinite(loss) && Number.isFinite(prev.value_loss) ? loss - prev.value_loss : null;
  const bot = last.bot;
  html('#kpis', [
    kpi('Score vs anchor', percent(last.anchor_score), last.anchor ? `${last.anchor_games || 0} games against ${last.anchor}` : 'Telemetry', last.anchor_score >= 0.55 ? 'good' : last.anchor_score < 0.45 ? 'bad' : ''),
    kpi('Vs built-in bot', percent(last.bot_score), bot ? `${bot.wins}/${bot.games} wins · ${bot.difficulty}` : 'Not measured'),
    kpi('Value loss', Number.isFinite(loss) ? loss.toFixed(3) : '—', delta == null ? 'Prequential' : `${delta <= 0 ? '▼' : '▲'} ${Math.abs(delta).toFixed(3)} vs previous`),
    kpi('Policy entropy', Number.isFinite(last.entropy) ? last.entropy.toFixed(2) : '—', Number.isFinite(last.kl) ? `KL ${last.kl.toFixed(4)} per update` : ''),
    kpi('Decisions / second', Number.isFinite(last.decisions_per_s) ? number(Math.round(last.decisions_per_s)) : '—', `${compact(last.decisions)} this generation`),
    kpi('Game length', Number.isFinite(last.avg_turns) ? last.avg_turns.toFixed(1) + ' turns' : '—', Number.isFinite(last.conquest) ? percent(last.conquest, 0) + ' of self-play ended by conquest' : ''),
  ].join(''));
}

function renderCharts(d, force) {
  const h = d.ratings, key = h.length + ':' + (h.at(-1)?.generation || 0) + ':' + document.documentElement.dataset.theme;
  if (!force && key === L.chartKey) return;
  L.chartKey = key;
  const promotions = d.events.filter(e => e.type === 'promoted' || e.type === 'recipe')
    .map(e => ({x: e.generation, label: e.type === 'recipe' ? '⚙' : '▲'}));
  const series = (name, f, band) => ({name, points: h.map(r => ({x: r.generation, y: f(r), ...(band ? band(r) : {})}))});
  Charts.line($('#chart-elo'), {series: [series('Internal Elo', r => r.elo, r => Number.isFinite(r.elo_se) ? {lo: r.elo - 1.96 * r.elo_se, hi: r.elo + 1.96 * r.elo_se} : {})],
    annotations: promotions, yFormat: v => signed(v), xName: 'Generation ', label: 'Internal Elo by generation', baseline: 0,
    bandLabel: p => `${signed(p.lo)} to ${signed(p.hi)}`, empty: 'The first committed generation starts this trajectory.'});
  Charts.line($('#chart-anchor'), {series: [series('Score vs anchor', r => r.anchor_score, r => Number.isFinite(r.anchor_lo) ? {lo: r.anchor_lo, hi: r.anchor_hi} : {})],
    annotations: promotions, baseline: .5, yFormat: v => (v * 100).toFixed(0) + '%', xName: 'Generation ', label: 'Score against the active anchor',
    tooltipRows: x => { const r = h.find(v => v.generation === x); return r ? [{value: r.anchor, name: 'anchor'}] : []; }});
  const difficulty = h.findLast(r => r.bot)?.bot?.difficulty;
  $('#bot-sub').textContent = difficulty ? `The game's own AI (now ${difficulty}), an external yardstick · ⚙ marks settings changes` : 'Not measured in this run';
  const botModes = [...new Set(h.flatMap(r => Object.keys(r.bot?.modes || {})))];
  const botSeries = botModes.length > 1
    ? botModes.map(m => series(m, r => r.bot?.modes?.[m]?.score))
    : [series('Score vs bot', r => r.bot_score)];
  Charts.line($('#chart-bot'), {series: botSeries, annotations: promotions, yFormat: v => (v * 100).toFixed(0) + '%', xName: 'Generation ',
    label: 'Score against the built-in bot', empty: 'No bot games yet.', endLabel: botSeries.length === 1,
    tooltipRows: x => { const r = h.find(v => v.generation === x); return r?.bot ? [{value: r.bot.difficulty, name: 'difficulty'}, {value: percent(r.bot.conquest, 0), name: 'won or lost by conquest'}] : []; }});
  Charts.line($('#chart-preq'), {series: [series('Prequential value loss', r => r.value_loss), series('Training value loss', r => r.train_value_loss)],
    yFormat: v => v.toFixed(3), xName: 'Generation ', label: 'Value loss by generation', endLabel: false});
  Charts.line($('#chart-entropy'), {series: [series('Entropy', r => r.entropy)], yFormat: v => v.toFixed(2), xName: 'Generation ', label: 'Policy entropy by generation'});
  const recent = h.slice(-60);
  Charts.columns($('#chart-time'), {categories: recent.map(r => r.generation), stacked: true, xName: 'Generation ', yFormat: v => duration(v),
    series: TIME_PARTS.map(([k, name]) => ({name, values: recent.map(r => r.times?.[k] ?? 0)})), label: 'Seconds per generation by stage'});
  html('#legend-time', TIME_PARTS.map(([, name], i) => `<span class="key"><span class="swatch box bg-${i}"></span>${esc(name)}</span>`).join(''));
}

function renderMachine(m) {
  if (!m) { $('#host-sub').textContent = 'psutil is not installed'; return; }
  html('#cpu-grid', m.cpu.map((v, i) => `<div class="cpu-cell" title="CPU ${i}: ${v.toFixed(0)}%"><span data-h="${Math.round(v)}"></span></div>`).join(''));
  $$('#cpu-grid .cpu-cell>span').forEach(s => s.style.height = s.dataset.h + '%');
  const avg = m.cpu.reduce((a, b) => a + b, 0) / m.cpu.length;
  $('#host-sub').textContent = `${m.cpu.length} logical CPUs · ${avg.toFixed(0)}% average`;
  html('#host-meters', [['Memory', `${bytes(m.memory_used)} of ${bytes(m.memory_total)}`], ['Disk free', bytes(m.disk_free)]]
    .map(([k, v]) => `<div><span>${k}</span><strong>${v}</strong></div>`).join(''));
}

function renderTable(d) {
  const c = {...S.legacy, ...d.run.config};
  $('#recipe-sub').textContent = `${modeText(c.modes)} · ${c.games} games on ${c.size}×${c.size} · ${c.tribes} tribes · seed ${c.seed}`;
  const chips = [['Modes', modeText(c.modes)], ['Turn caps', `D ${c.domination_turns} · P ${c.turns} · G ${c.glory_turns}`],
    ['Rewards', `score ${c.shaping} · city ${c.city_shaping} · cap ${c.cap_reward}`], ['Network', `${c.width}×${c.blocks}`], ['LR', c.lr], ['Epochs', c.train_epochs], ['Entropy', c.entropy_coef],
    ['League', percent(c.league_fraction, 0)], ['Anchor games', c.telemetry_games], ['Bot', `${c.bot_games} · ${['Easy', 'Normal', 'Hard', 'Crazy'][c.bot_difficulty]}`],
    ['Trigger', percent(c.trigger_score, 0)], ['Lifetime α', c.alpha], ['Cores', `${c.cores} (${c.workers} workers)`]];
  html('#recipe-chips', chips.map(([k, v]) => `<span class="chip">${esc(k)} <b>${esc(v)}</b></span>`).join(''));
  const decisions = {};
  for (const e of d.events) decisions[e.generation] = e;
  html('#history-rows', [...d.ratings].reverse().slice(0, 60).map(r => {
    const e = decisions[r.generation];
    return `<tr><td>${r.generation}</td><td>${signed(r.elo)}</td><td>${percent(r.anchor_score)} <small>vs ${esc(r.anchor)}</small></td><td>${percent(r.bot_score, 0)}</td>
      <td>${Number.isFinite(r.value_loss) ? r.value_loss.toFixed(3) : '—'}</td><td>${Number.isFinite(r.entropy) ? r.entropy.toFixed(2) : '—'}</td>
      <td>${compact(r.decisions)}</td><td>${Number.isFinite(r.avg_turns) ? r.avg_turns.toFixed(1) : '—'}</td><td>${duration(r.seconds)}</td><td>${e ? esc(e.title) : ''}</td></tr>`;
  }).join('') || '<tr><td colspan="10">No committed generations yet.</td></tr>');
  const glyph = {promoted: '▲', rollback: '↺', inconclusive: '?', recipe: '⚙'};
  html('#event-feed', d.events.length ? d.events.slice(0, 40).map(e => `<div class="event ${e.type}"><span class="event-glyph">${glyph[e.type] || '•'}</span><div><strong>${esc(e.title)}</strong><p>${esc(e.text)}</p><small class="subtle">Generation ${e.generation}</small></div></div>`).join('')
    : '<p class="empty-small">No promotion attempts yet. A rung opens when telemetry crosses the trigger.</p>');
}

async function renderLive(force) {
  chooseRun();
  $('#live-empty').hidden = !!L.run; $('#live-content').hidden = !L.run;
  if (!L.run || L.busy) return;
  if (!S.runs.some(r => r.id === L.run)) { text('#live-subtitle', 'Starting the run… its first state appears in a few seconds.'); return; }
  L.busy = true;
  try {
    const d = await api('/api/run?id=' + encodeURIComponent(L.run));
    L.data = d;
    text('#live-title', d.run.name);
    text('#live-subtitle', d.run.live ? 'Streaming from a live worker.' : `This run is ${d.run.status}. Showing its saved history.`);
    text('#live-updated', d.run.updated ? 'Updated ' + new Date(d.run.updated * 1000).toLocaleTimeString() : '');
    renderHero(d); renderNow(d); renderKpis(d); renderCharts(d, force); renderMachine(d.machine); renderTable(d);
  } catch (e) { toast(e.message); }
  finally { L.busy = false; }
}
VIEWS.live = renderLive;
$('#live-run').addEventListener('change', e => { L.run = e.target.value; L.chartKey = ''; renderLive(true); });
