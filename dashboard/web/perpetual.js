'use strict';
/* Perpetual view: start, list, control and re-tune open-ended runs. */
const P = {selected: null, busy: false, started: null, editing: null, preset: 'standard'};
const MODE_NAMES = {1: 'Perfection', 2: 'Domination', 3: 'Glory'};
const modeText = modes => String(modes || '1').split(',').map(m => MODE_NAMES[m] || m).join(' + ');
const NOTES = {
  continue: 'Trains on from the recommended model with the settings that suit it: the reward is the result alone, the value is learned from results on turned and mirrored boards, small steps, and self-play almost as sharp as real play. All map sizes and modes, free-for-alls, and a fifth of the games against Crazy bots.',
  standard: 'Self-play for range: all 16 tribes on 11, 14 and 16 maps mixed inside every generation, the three game modes (half of the games Domination), a fifth of the games 3–4 player free-for-alls, and the network vision parts. Conquest wins count fully; games still undecided at the turn cap go to the score leader at half value. Two PPO epochs per generation, constant 3e-4 learning rate, Adam moments carried across generations.',
  quick: 'Tiny budgets that exercise every stage in a minute or two: 8 games of 6–8 turns, 4 anchor games. A workflow check, not a strength test.',
  custom: 'Custom recipe. Settings can be changed later from the campaign panel.'};

function setPreset(name) {
  const f = $('#perpetual-form'), values = {...S.defaults, ...(name === 'quick' ? S.smoke : (S.presets || {})[name])};
  if (name !== 'custom') {
    P.preset = name;                      // a custom recipe keeps its hidden settings
    fillForm(values, ['generations']);
    if (name === 'continue') f.elements.players.value = f.elements.trainers.value = f.elements.cores.value;
  }
  if (name !== 'custom') f.elements.generations.value = name === 'quick' ? 2 : 0;   // a workflow check stops by itself
  $('#perpetual-note').textContent = NOTES[name];
}
function fillForm(values, skip = []) {
  for (const el of $('#perpetual-form').elements) {
    if (!el.name || !(el.name in values) || skip.includes(el.name)) continue;
    if (el.type === 'checkbox') el.checked = !!values[el.name];
    else if (el.tagName === 'SELECT' && ![...el.options].some(o => o.value === String(values[el.name])))
      el.insertAdjacentHTML('beforeend', `<option value="${esc(values[el.name])}">${esc(modeText(values[el.name]))}</option>`), el.value = values[el.name];
    else el.value = values[el.name];
  }
}

/* Edit mode: the start form becomes "change settings of run X". */
function editRun(run) {
  P.editing = run ? run.id : null;
  const f = $('#perpetual-form');
  $$('#perpetual-form [data-new]').forEach(el => el.hidden = !!run);
  for (const name of S.frozen || []) if (f.elements[name]) f.elements[name].disabled = !!run;
  $('#cancel-edit').hidden = !run;
  $('#edit-banner').hidden = !run;
  if (run) {
    fillForm({...S.legacy, ...run.config, ...run.pending_changes});
    $('#perpetual-form-title').textContent = 'Change settings';
    $('#perpetual-form-sub').textContent = run.name;
    $('#edit-banner').textContent = run.live
      ? 'Changes apply at the next generation boundary; the current generation finishes with its settings. Every change is recorded in the run history.'
      : 'The run resumes with these settings. Every change is recorded in the run history.';
    $('#start-perpetual').textContent = run.live ? '⚙ Apply at next generation' : '▶ Resume with these settings';
    $('#perpetual-form-note').textContent = 'Seed, network width and lifetime α stay fixed inside a run; depth may grow (new blocks start as the identity).';
    $('#perpetual-form-panel').scrollIntoView({block: 'start', behavior: 'smooth'});
  } else {
    $('#perpetual-form-title').textContent = 'Start a perpetual run';
    $('#perpetual-form-sub').textContent = 'From a random network, or from any saved model.';
    $('#start-perpetual').textContent = '∞ Start perpetual run';
    $('#perpetual-form-note').textContent = 'Outputs stay in logs/perpetual. Closing this tab leaves the run going.';
    setPreset($('#perpetual-preset').value === 'custom' ? 'continue' : $('#perpetual-preset').value);
  }
}

function runRow(r) {
  const note = r.live ? (r.pending ? r.pending + ' requested' : r.stage || '') : r.status;
  return `<button class="run-item ${P.selected === r.id ? 'active' : ''}" data-run="${esc(r.id)}"><span class="run-icon">∞</span><div><strong>${esc(r.name)}${r.config.smoke ? ' · check' : ''}</strong><small>Generation ${r.generation} · ${esc(modeText(r.config.modes))} · ${esc(note)}</small></div>${pill(r.live ? (r.status === 'paused' ? 'paused' : 'running') : r.status)}</button>`;
}

function fillInit() {
  const first = !$('#perpetual-init').options.length;
  if (first) setPreset($('#perpetual-preset').value);       // the page's own numbers are only placeholders
  fill($('#perpetual-init'), [...modelOptions(), {id: '', label: 'Random initialisation (learns from scratch; slow)', group: 'Start fresh'}],
    first ? null : $('#perpetual-init').value, recommendedModel()?.id ?? '');
}
/* Open the Perpetual page with the start form preset: {preset: 'continue'|'standard'|'quick', init, name}. */
function openPerpetual({preset = 'continue', init, name} = {}) {
  editRun(null);
  fillInit();
  $('#perpetual-preset').value = preset; setPreset(preset);
  if (init != null) $('#perpetual-init').value = init;
  if (name) $('#perpetual-form').elements.name.value = name;
  location.hash = 'perpetual';
  setTimeout(() => $('#perpetual-form-panel').scrollIntoView({block: 'start', behavior: 'smooth'}), 50);
  toast(preset === 'quick' ? 'Quick check prepared: press Start perpetual run.' : 'Run prepared from the best model: review the settings, then press Start perpetual run.');
}

async function renderPerpetual(force) {
  fillInit();
  // A run started moments ago has no state yet; keep it selected for a while instead of jumping elsewhere.
  const starting = P.started && P.started.id === P.selected && Date.now() - P.started.at < 60000;
  if (!starting && (!P.selected || !S.runs.some(r => r.id === P.selected))) P.selected = (S.runs.find(r => r.live) || S.runs[0])?.id || null;
  $('#perpetual-count').textContent = S.runs.length + ' runs';
  html('#perpetual-runs', S.runs.length ? S.runs.map(runRow).join('') : '<p class="empty-small">No campaigns yet. Start one on the left.</p>');
  const r = S.runs.find(v => v.id === P.selected);
  $('#perpetual-detail').hidden = !r;
  if (P.editing && (!r || r.id !== P.editing || !(r.live || r.can_resume))) editRun(null);
  if (!r) return;
  const c = {...S.legacy, ...r.config};
  text('#perpetual-title', r.name);
  text('#perpetual-subtitle', `${modeText(c.modes)} · ${c.cores} cores · ${c.generations ? 'Target: ' + number(c.generations) + ' generations' : 'Open-ended'}${c.smoke ? ' · workflow check' : ''}`);
  setPill('perpetual-status', r.live ? (r.pending ? r.pending + ' requested' : r.status) : r.status);
  text('#perpetual-stage', r.stage || '');
  text('#perpetual-runtime', duration(r.wall_s) + ' of compute');
  html('#perpetual-metrics', [['Completed generations', number(r.generation), r.active_generation ? `Generation ${r.active_generation} in progress` : 'At a generation boundary'],
    ['Current anchor', r.anchor?.name || '—', `${r.promotions} rungs · ${r.rollbacks} rollbacks`], ['Latest score vs anchor', percent(r.anchor_score), 'Descriptive telemetry'],
    ['Vs built-in bot', percent(r.bot_score), r.bot ? `${r.bot.difficulty} · ${r.bot.games} games` : 'Not measured']]
    .map(([label, value, note]) => `<div><span>${esc(label)}</span><strong>${esc(value)}</strong><small>${esc(note)}</small></div>`).join(''));
  const notes = [];
  if (c.smoke) notes.push('Workflow check: these tiny budgets do not establish playing strength.');
  if (r.pending === 'stop') notes.push('Stop requested. The current generation finishes first.');
  else if (r.pending === 'pause') notes.push('Pause requested. The current generation finishes, then the compute lock is released.');
  if (r.status === 'paused') notes.push('Paused: the compute lock is free for other jobs. Continue resumes at the next generation.');
  if (r.status === 'terminated') notes.push('Terminated: the unfinished generation is discarded when the run resumes; committed generations are kept.');
  if (r.status === 'interrupted') notes.push('The worker exited without a clean stop. Resume discards any uncommitted generation and continues.');
  if (r.pending_changes) notes.push('Settings change queued for the next generation boundary: ' + Object.entries(r.pending_changes).map(([k, v]) => `${k.replace(/_/g, ' ')} → ${v}`).join(', ') + '.');
  if (r.origin?.source) notes.push('Started from ' + r.origin.source + '.');
  if (r.error) notes.push(r.error);
  $('#perpetual-notice').hidden = !notes.length; $('#perpetual-notice').textContent = notes.join(' ');
  $('#pause-perpetual').hidden = !r.live || !!r.pending || r.status === 'paused';
  $('#continue-perpetual').hidden = !r.live || r.pending === 'stop' || !(r.pending === 'pause' || r.status === 'paused');
  $('#stop-perpetual').hidden = !r.live || r.pending === 'stop';
  $('#terminate-perpetual').hidden = !r.live;
  $('#resume-perpetual').hidden = !r.can_resume;
  $('#edit-perpetual').hidden = !(r.live || r.can_resume) || P.editing === r.id;
  html('#perpetual-recipe', [['Game mode', modeText(c.modes)], ['Self-play', `${number(c.games)} games · ${c.size}×${c.size} · ${c.tribes} tribes`],
    ['Turn limits', `Domination cap ${c.domination_turns ?? '—'} · Perfection ${c.turns} · Glory cap ${c.glory_turns ?? '—'}`],
    ['Network', `width ${c.width} · ${c.blocks} blocks`], ['Learning', `LR ${c.lr} · ${c.train_epochs} epochs · ${c.persist_optimizer ? 'persistent Adam' : 'fresh Adam'}`],
    ['Value', `${c.value_lambda ? 'learned from results' : 'learned from its own estimates'}${c.symmetry ? ' · turned boards' : ''} · ${percent(c.value_share ?? 1, 0)} of decisions`],
    ['Rewards', `score ${c.shaping} / 1,000 · city ${c.city_shaping} · capped win ${c.cap_reward}`],
    ['Economy', `${['Easy', 'Normal', 'Hard', 'Crazy'][c.difficulty ?? 1]} handicap` + (c.teacher_coef ? ` · teacher pull ${c.teacher_coef} × ${c.teacher_decay ?? 0.85}ⁿ` : '')],
    ['Telemetry', `${c.telemetry_games} anchor + ${c.panel_games} panel games`], ['Bot', `${c.bot_games} games · ${['Easy', 'Normal', 'Hard', 'Crazy'][c.bot_difficulty]}`],
    ['Promotion', `trigger ${percent(c.trigger_score, 0)} · lifetime α ${c.alpha}`], ['Changes', `${r.recipe_changes || 0} recorded`]]
    .map(([k, v]) => `<div><span>${esc(k)}</span><strong>${esc(v)}</strong></div>`).join(''));
  $('#perpetual-path').textContent = r.path;
  if (P.busy) return;
  P.busy = true;
  try {
    const d = await api('/api/run?id=' + encodeURIComponent(r.id));
    const log = $('#perpetual-log'), end = log.scrollHeight - log.scrollTop - log.clientHeight < 60;
    if (log.textContent !== (d.log || 'No output yet.')) { log.textContent = d.log || 'No output yet.'; if (end) log.scrollTop = log.scrollHeight; }
  } catch { /* the list still renders */ } finally { P.busy = false; }
}
VIEWS.perpetual = renderPerpetual;

$('#perpetual-preset').addEventListener('change', e => setPreset(e.target.value));
$$('#perpetual-form input, #perpetual-form select[name]').forEach(el => el.addEventListener('input', () => {
  if (P.editing || el.name === 'init' || el.name === 'name') return;
  $('#perpetual-preset').value = 'custom'; $('#perpetual-note').textContent = NOTES.custom;
}));
$('#perpetual-form').addEventListener('submit', e => {
  e.preventDefault();
  submit($('#start-perpetual'), async () => {
    const body = formValues(e.target);
    if (P.editing) {
      const run = S.runs.find(v => v.id === P.editing);
      for (const key of ['name', 'init', ...(S.frozen || [])]) delete body[key];
      if (run?.live) {
        const result = await api('/api/perpetual/recipe', {id: run.id, ...body});
        toast('Queued for the next generation: ' + Object.keys(result.changes).map(k => k.replace(/_/g, ' ')).join(', ') + '.');
      } else {
        await api('/api/perpetual/start', {resume: P.editing, ...body});
        toast('Resuming with the new settings.');
      }
      editRun(null);
      absorb(await api('/api/state')); renderPerpetual();
      return;
    }
    if ($('#perpetual-preset').value === 'quick') body.smoke = true;
    body.preset = P.preset;
    if (!body.init) delete body.init;
    const result = await api('/api/perpetual/start', body);
    P.selected = result.id; L.run = result.id; P.started = {id: result.id, at: Date.now()};
    toast('Perpetual run started. It keeps going if you close this tab.');
  });
});
$('#cancel-edit').addEventListener('click', () => editRun(null));
$('#edit-perpetual').addEventListener('click', () => editRun(S.runs.find(v => v.id === P.selected)));
$('#perpetual-runs').addEventListener('click', e => { const row = e.target.closest('[data-run]'); if (row) { P.selected = row.dataset.run; L.run = P.selected; renderPerpetual(true); } });
for (const [id, action] of [['pause-perpetual', 'pause'], ['continue-perpetual', 'continue'], ['stop-perpetual', 'stop']]) {
  $('#' + id).addEventListener('click', () => submit($('#' + id), async () => {
    await api('/api/perpetual/control', {id: P.selected, action});
    absorb(await api('/api/state')); renderPerpetual();
    toast(action === 'continue' ? 'Continuing at the next generation.' : `${action === 'pause' ? 'Pause' : 'Stop'} requested at the generation boundary.`);
  }));
}
$('#terminate-perpetual').addEventListener('click', () => submit($('#terminate-perpetual'), async () => {
  const r = S.runs.find(v => v.id === P.selected);
  if (!confirm(`Terminate "${r.name}" now? The generation in progress is lost; committed generations are kept and the run can be resumed.`)) return;
  const result = await api('/api/perpetual/control', {id: P.selected, action: 'terminate'});
  absorb(await api('/api/state')); renderPerpetual();
  toast('Run terminated' + (result.discarded_generation ? `; generation ${result.discarded_generation} will be discarded.` : '.'));
}));
$('#resume-perpetual').addEventListener('click', () => submit($('#resume-perpetual'), async () => {
  await api('/api/perpetual/start', {resume: P.selected});
  toast('Resuming with the saved recipe.');
}));
$('#live-perpetual').addEventListener('click', () => { L.run = P.selected; L.chartKey = ''; });
