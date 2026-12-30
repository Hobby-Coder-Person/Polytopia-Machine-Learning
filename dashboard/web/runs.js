'use strict';
/* Runs: list, control, start and re-tune training runs. */
const R = {selected: null, tab: 'saved', editing: null, preset: 'continue', base: {}, started: null, built: false, log: null, busy: false};
const OPENINGS = {
  continue: ['queen', 'Continue the best model', 'Small steps, almost its strongest play, and only the result counts. A fifth of its games are against Crazy bots.'],
  standard: ['rook', 'Raise a new model', 'Rewards for score and cities guide a network that knows little. Best with a random or young model.'],
  quick: ['pawn', 'Quick check', 'Every step with tiny budgets, two generations. Shows that training works, says nothing about strength.']};
const MODE_OPTIONS = [['2,2,1,3', 'All three, half Domination'], ['2', 'Domination only'], ['1', 'Perfection only'], ['3', 'Glory only'], ['2,2,1', 'Mostly Domination, some Perfection'], ['2,1', 'Domination and Perfection equally'], ['2,1,3', 'All three equally']];
const LEVELS = DIFFICULTY.map((n, i) => [i, n]);
const BASIC = [{name: 'name', label: 'Name', type: 'text', placeholder: 'My run', isNew: true}, {name: 'init', label: 'Starting model', type: 'select', help: 'It becomes the first champion.', isNew: true},
  {name: 'generations', label: 'Stop after generation', help: '0 keeps going until you stop it'}, {name: 'cores', label: 'Processor cores', help: 'Learning uses all of them'}];
const GROUPS = [
  ['Games', 'how many, and which', [{name: 'games', label: 'Games per generation'}, {name: 'modes', label: 'Game modes', type: 'select', options: MODE_OPTIONS}, {name: 'domination_turns', label: 'Domination turn cap', help: 'Then the score decides'}, {name: 'turns', label: 'Perfection turns'}, {name: 'glory_turns', label: 'Glory turn cap'},
    {name: 'difficulty', label: 'Star income', type: 'select', number: true, options: LEVELS, help: 'The game’s economy handicap'}, {name: 'temperature', label: 'Self-play temperature', help: '1 varied, near 0 its strongest play'}]],
  ['Maps and players', 'sizes, tribes, free-for-alls', [{name: 'sizes', label: 'Map sizes', type: 'text', max: 60, placeholder: '11,14,16', help: '11 to 30, with commas'}, {name: 'size', label: 'Map size', help: 'Used when no sizes are listed'}, {name: 'tribes', label: 'Tribes', type: 'select', options: [['all', 'All 16 tribes'], ['regular', '12 regular tribes']]},
    {name: 'ffa_fraction', label: 'Free-for-all share', help: '0.2 is a fifth of the games'}, {name: 'ffa_players', label: 'Most players in one game'}, {name: 'size_mix', label: 'Mix map sizes in every generation', type: 'check', help: 'Off: one size per generation, in turn'}, {name: 'scale_turns', label: 'More turns on larger maps', type: 'check'}, {name: 'vision', label: 'Whole-board vision', type: 'check', help: 'Cannot be switched off again inside a run'}]],
  ['Opponents', 'bots and the league', [{name: 'league_fraction', label: 'League share', help: 'Games against older models'}, {name: 'bot_fraction', label: 'Bot share', help: 'Training games against the bot'}, {name: 'bot_players', label: 'Most bots in one game'}]],
  ['Learning', 'steps and variety', [{name: 'lr', label: 'Learning rate'}, {name: 'train_epochs', label: 'Passes over the games'}, {name: 'target_kl', label: 'Step limit (KL)', help: 'Learning stops early beyond this'}, {name: 'minibatch', label: 'Decisions per step'}, {name: 'entropy_coef', label: 'Entropy bonus', help: 'Higher keeps play varied'}, {name: 'adv_keep', label: 'Share of telling moves', help: '0.5 learns from the most telling half'}, {name: 'persist_optimizer', label: 'Keep momentum between generations', type: 'check'},
    {name: 'teacher_coef', label: 'Pull towards the starting model'}, {name: 'teacher_decay', label: 'Pull kept per generation'}]],
  ['Judging and rewards', 'what counts as good', [{name: 'value_lambda', label: 'Judge by results', help: '1 the game’s result, 0 its own next estimate'}, {name: 'value_share', label: 'Decisions that teach judging', help: 'A small share stops it memorising'}, {name: 'turn_lambda', label: 'Credit kept per turn', help: '0 counts per decision'}, {name: 'cap_reward', label: 'Worth of a win at the turn cap', help: 'A conquest is worth 1'}, {name: 'shaping', label: 'Reward for score', help: 'Per 1,000 points of lead'}, {name: 'city_shaping', label: 'Reward for cities', help: 'Per city of lead'},
    {name: 'symmetry', label: 'Judge turned and mirrored boards', type: 'check', help: 'Predicts new games better'}, {name: 'lead_reward', label: 'The final lead counts too', type: 'check', help: 'Off: only winning counts'}]],
  ['Measuring and promotion', 'champion, bot, going back', [{name: 'telemetry_games', label: 'Games against the champion', step: 2, help: 'Per generation, an even number'}, {name: 'panel_games', label: 'Games against older champions', step: 2}, {name: 'bot_games', label: 'Games against the bot'}, {name: 'bot_every', label: 'Bot games every', help: 'generations'}, {name: 'bot_difficulty', label: 'Bot', type: 'select', number: true, options: LEVELS},
    {name: 'trigger_score', label: 'Score that starts a promotion test', help: '1 switches promotions off'}, {name: 'rung_max_pairs', label: 'Longest promotion test', help: 'Pairs of games'}, {name: 'alpha', label: 'Lifetime α', help: 'Total risk of a wrong promotion'}, {name: 'rollback_score', label: 'Go back below', help: '0 never goes back'}, {name: 'rollback_window', label: 'Judged over', help: 'generations'}, {name: 'ema_decay', label: 'Weight averaging', help: '0 off; 0.9 keeps a steadier copy'}]],
  ['Network and computer', 'size, processes', [{name: 'width', label: 'Network width'}, {name: 'blocks', label: 'Network depth', help: 'May grow later, never shrink'}, {name: 'players', label: 'Playing processes', help: 'Fastest: one per core. 0: none'}, {name: 'trainers', label: 'Learning processes', help: 'Fastest: one per core. 0: none'}, {name: 'workers', label: 'Game engines'}, {name: 'envs_per_worker', label: 'Games per engine'}, {name: 'keep_generations', label: 'Generations to keep'}, {name: 'run_budget_gb', label: 'Disk space for this run', help: 'GB'}]]];
const LABEL = Object.fromEntries([...BASIC, ...GROUPS.flatMap(g => g[2])].map(f => [f.name, f.label]));
const shown = (k, v) => k === 'modes' ? modeText(v) : typeof v === 'boolean' ? (v ? 'on' : 'off') : ['bot_difficulty', 'difficulty'].includes(k) ? DIFFICULTY[v] : v === '' ? 'none' : v;
const recipe = name => ({...S.defaults, ...(name === 'quick' ? S.smoke : S.presets[name] || {})});

function buildForm() {
  if (R.built) return; R.built = true;
  html('#openings', Object.entries(OPENINGS).map(([id, [p, name, note]]) => `<label><input type="radio" name="opening" value="${id}"${id === R.preset ? ' checked' : ''}><span class="pc">${Pieces.svg(p)}</span><b>${name}</b><small>${note}</small></label>`).join(''));
  html('#run-basic', BASIC.map(f => field({...f, prefix: 'run'})).join(''));
  html('#run-settings', GROUPS.map(([name, note, fields]) => `<details data-group><summary>${name}<em>${note}</em></summary><div class="grid">${fields.map(f => field({...f, prefix: 'run'})).join('')}</div></details>`).join('') + '<p class="none" id="no-setting" hidden>No setting with that name.</p>');
  usePreset(R.preset);
}
const formField = name => $('#run-form').elements[name];
function setValues(values) {
  for (const {name} of [...BASIC.slice(2), ...GROUPS.flatMap(g => g[2])]) {
    const el = formField(name); if (!el || !(name in values)) continue;
    if (el.type === 'checkbox') el.checked = !!values[name];
    else { if (el.tagName === 'SELECT' && ![...el.options].some(o => o.value === String(values[name]))) el.add(new Option(shown(name, values[name]), values[name])); el.value = values[name] ?? ''; }
  }
}
function usePreset(name) {
  R.preset = name; R.base = recipe(name);
  R.base.generations = name === 'quick' ? 2 : 0;                          // a quick check ends by itself
  if (name === 'continue') R.base.players = R.base.trainers = R.base.cores;
  setValues(R.base); const radio = $(`#openings [value="${name}"]`); if (radio) radio.checked = true;
  summary();
}
const changedSettings = () => Object.entries(formValues($('#run-form'))).filter(([k, v]) => k in R.base && LABEL[k] && k !== 'generations' && String(v ?? '') !== String(R.base[k] ?? ''));
function summary() {
  const v = formValues($('#run-form')), changed = changedSettings(), names = new Set(changed.map(c => c[0])), run = S.runs.find(r => r.id === R.editing);
  $$('#run-form [data-field]').forEach(el => el.classList.toggle('changed', names.has(el.dataset.field)));
  text('#changed-sub', changed.length ? `${plural(changed.length, 'change')} from ${run ? 'the run’s settings' : 'the opening'}, marked yellow.` : run ? 'As the run has them now.' : 'As the opening has them.');
  $('#reset-settings').hidden = !changed.length;
  const like = S.runs.filter(r => r.pace?.seconds && r.pace.games && !r.config.smoke && !(R.preset === 'quick' && !run)).sort((a, b) => (b.updated || 0) - (a.updated || 0))[0];
  const minutes = like && v.games ? like.pace.seconds * v.games / like.pace.games / 60 : null, error = 98 / Math.sqrt(v.telemetry_games || 1), warn = [];
  if (navigator.hardwareConcurrency && v.cores > navigator.hardwareConcurrency) warn.push(`This computer has ${navigator.hardwareConcurrency} processor threads, fewer than ${v.cores}.`);
  if (!run && !v.init && R.preset === 'continue') warn.push('These settings suit a trained model. For a random network choose “Raise a new model”.');
  if (S.lock || liveRun() || liveJob()) if (!run?.live) warn.push('Something else is running. Only one thing can train at a time.');
  if (!S.setup?.engine_ready) warn.push('The setup on the Home page is not finished.');
  html('#run-summary', `<p><strong>${number(v.games)} games</strong> per generation: ${esc(modeText(v.modes))}, on maps of ${esc(String(v.sizes || v.size).split(',').join(', '))} tiles a side.</p><p>${minutes ? `About <strong>${minutes < 2 ? 'two minutes' : Math.round(minutes) + ' minutes'}</strong> per generation, going by ${esc(like.name)} (g${like.generation}).` : R.preset === 'quick' && !run ? 'A few minutes in all.' : 'No earlier run to estimate the time from.'}</p>
    <p>${number(v.telemetry_games)} games against the champion show one generation’s score to about ± ${error.toFixed(0)} points; ten generations to ± ${(error / Math.sqrt(10)).toFixed(0)}.</p>${changed.length ? `<p>${changed.slice(0, 8).map(([k, x]) => `${esc(LABEL[k])}: ${esc(shown(k, R.base[k]))} → <strong>${esc(shown(k, x ?? ''))}</strong>`).join('<br>')}${changed.length > 8 ? `<br>and ${changed.length - 8} more` : ''}</p>` : ''}${run?.live ? '<p class="note-box">Changes start with the next generation. The current one finishes as it is.</p>' : ''}${warn.map(w => `<p class="warn">${esc(w)}</p>`).join('')}`);
}
function tab(name) {
  R.tab = name; $('#runs-saved').hidden = name !== 'saved'; $('#run-form').hidden = name !== 'form';
  $$('[data-runs-tab]').forEach(b => b.setAttribute('aria-pressed', b.dataset.runsTab === name));
  if (name === 'form') { buildForm(); fillStart(); summary(); }
}
function fillStart(want) { fill(formField('init'), [...modelOptions(), {id: '', label: 'A random network (learns from nothing, slow)', group: 'New'}], want ?? (R.touched ? formField('init').value : null), recommendedModel()?.id ?? ''); }
/* Open the form for a new run: {preset, init, name}. */
function openRun({preset = 'continue', init, name} = {}) {
  editMode(null); usePreset(preset); fillStart(init ?? recommendedModel()?.id ?? ''); formField('name').value = name || ''; tab('form'); go('runs'); window.scrollTo(0, 0);
}
function editMode(run) {
  R.editing = run?.id || null; buildForm();
  $('#run-openings').hidden = !!run; for (const f of BASIC) if (f.isNew) $(`#run-form [data-field="${f.name}"]`).hidden = !!run;
  for (const k of S.frozen) if (formField(k)) formField(k).disabled = !!run;
  text('#run-form-title', run ? `Settings of ${run.name}` : 'The run'); text('#run-form-sub', run ? 'Network width and lifetime α are fixed inside a run. Every change is recorded.' : '');
  text('#run-submit', run ? (run.live ? 'Use from the next generation' : 'Resume with these settings') : 'Start run'); $('#run-cancel').hidden = !run; text('#tab-form', run ? 'Change settings' : 'New run');
}
function editRun(run) { editMode(run); R.base = {...S.defaults, ...S.legacy, ...run.config}; setValues({...R.base, ...run.pending_changes}); tab('form'); go('runs'); window.scrollTo(0, 0); }

function renderRunCard(r) {
  if (!r) return html('#run-card', `<div class="blank"><span class="pc">${Pieces.svg('rook')}</span><h2>No run selected</h2><p>Start one from the best model.</p><button type="button" class="btn solid" data-runs-tab="form">New run</button></div>`);
  const c = {...S.defaults, ...S.legacy, ...r.config}, notes = [], standard = recipe('continue'), diff = Object.keys(LABEL).filter(k => k in c && !['generations', 'cores', 'players', 'trainers'].includes(k) && String(c[k]) !== String(standard[k]));
  if (c.smoke) notes.push('A quick check: its results say nothing about strength.');
  if (r.pending_changes) notes.push('From the next generation: ' + Object.entries(r.pending_changes).map(([k, v]) => `${LABEL[k] || k.replace(/_/g, ' ')} ${shown(k, v)}`).join(', ') + '.');
  if (r.status === 'paused') notes.push('Paused. Other matches can use the computer meanwhile.');
  if (r.status === 'interrupted') notes.push('It ended without stopping properly, for example when the computer went off. Resuming drops the unfinished generation and goes on.');
  if (r.error) notes.push(r.error);
  const facts = [['Generations', number(r.generation)], ['Champion', r.anchor?.name || '–'], ['Latest score', percent(r.anchor_score)], ['Against the bot', r.bot ? `${percent(r.bot_score, 0)} (${r.bot.difficulty})` : 'not measured'], ['Promotions', r.promotions ? `${r.promoted} in ${plural(r.promotions, 'test')}` : 'never tested'], ['Went back', r.rollbacks ? plural(r.rollbacks, 'time') : 'never'], ['Games played', compact(r.totals?.games)], ['Computing time', duration(r.wall_s)], ['Started', date(r.created)], ['Game modes', modeText(c.modes)], ['Map sizes', String(c.sizes || c.size).split(',').join(', ')], ['Network', `${c.width} wide, ${c.blocks} deep`]];
  html('#run-card', `<header><div><h2>${esc(r.name)}</h2><p>${esc((r.stage || '').replace(/;.*/, '.'))}</p></div>${pill(runStatus(r))}</header><div class="actions"><a class="btn solid" href="#analysis" data-analyse="${esc(r.id)}">Open the analysis</a>${runButtons(r).replace('btn solid', 'btn line')}${r.live || r.can_resume ? '<button type="button" class="btn line" id="edit-run">Change settings</button>' : ''}</div>
    ${notes.map(n => `<div class="note-box">${esc(n)}</div>`).join('')}<dl class="facts">${facts.map(([k, v]) => `<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`).join('')}</dl><div id="run-chart" class="chart"></div>
    <details id="run-diff"><summary>Settings that differ from “Continue the best model” (${diff.length})</summary><div class="scroll"><table><thead><tr><th>Setting</th><th>This run</th><th>Continue the best model</th></tr></thead><tbody>${diff.map(k => `<tr><td>${esc(LABEL[k])}</td><td><strong>${esc(shown(k, c[k]))}</strong></td><td>${esc(shown(k, standard[k]))}</td></tr>`).join('')}</tbody></table></div></details>`);
}
function runChart() { const d = R.detail; if (d?.run.id !== R.selected || !$('#run-chart') || d.ratings.length < 2) return; Charts.position($('#run-chart'), {points: average(d.ratings, 10), raw: average(d.ratings, 1), name: d.run.name, height: 190, label: 'Score against the champion by generation, averaged over ten', onPick: () => openAnalysis(d.run.id)}); }
async function renderLog(r) {
  if (R.busy || !r) return; R.busy = true;
  try { const d = await api('/api/run?id=' + encodeURIComponent(r.id)); if (R.selected === r.id) { R.detail = d; runChart(); let box = $('#run-log-box'); if (!box || box.dataset.run !== r.id) { box?.remove(); $('#run-card').insertAdjacentHTML('beforeend', `<details id="run-log-box" data-run="${esc(r.id)}"><summary>Log</summary><pre tabindex="0"></pre><p class="path">${esc(r.path)}</p></details>`); box = $('#run-log-box'); }
    const log = $('pre', box), end = log.scrollHeight - log.scrollTop - log.clientHeight < 60, value = d.log || 'No output yet.'; if (log.textContent !== value) { log.textContent = value; if (end) log.scrollTop = log.scrollHeight; } } } catch { /* the card is already there */ } finally { R.busy = false; }
}
VIEWS.runs = force => {
  tab(R.tab);
  if (R.tab === 'form') return;
  const checks = $('#runs-checks').checked, list = S.runs.filter(r => checks || !r.config.smoke || r.live), starting = R.started && Date.now() - R.started.at < 60000;
  if (!list.some(r => r.id === R.selected) && !(starting && R.started.id === R.selected)) R.selected = list[0]?.id || null;
  text('#runs-count', `${plural(list.length, 'run')}, from here and from the command line.`);
  html('#run-list', list.map(r => `<button type="button" class="row${r.id === R.selected ? ' here' : ''}" data-run="${esc(r.id)}"><span class="pc">${Pieces.svg('rook', r.live ? 'white' : 'black')}</span><span><strong>${esc(r.name)}</strong><small>Generation ${r.generation}, ${r.live ? esc(r.stage || '') : date(r.updated || r.created)}</small></span>${pill(runStatus(r))}</button>`).join('') || '<p class="none">No runs yet.</p>');
  const r = S.runs.find(v => v.id === R.selected), box = $('#run-log-box');
  const open = ['run-diff', 'run-log-box'].filter(id => $('#' + id)?.open);
  renderRunCard(r); runChart(); if (box && !$('#run-log-box') && box.dataset.run === R.selected) $('#run-card').append(box);
  for (const id of open) if ($('#' + id)) $('#' + id).open = true;
  if (force || r?.live) renderLog(r);
};
$('#view-runs').addEventListener('click', e => {
  const t = e.target.closest('[data-runs-tab]'), row = e.target.closest('[data-run]');
  if (t) { if (t.dataset.runsTab === 'form' && !R.editing) openRun({preset: R.preset}); else { tab(t.dataset.runsTab); VIEWS.runs(true); } }
  if (row) { R.selected = row.dataset.run; VIEWS.runs(true); }
  if (e.target.closest('#edit-run')) editRun(S.runs.find(r => r.id === R.selected));
});
$('#runs-checks').addEventListener('change', () => VIEWS.runs(true));
$('#run-form').addEventListener('input', e => { if (e.target.name === 'opening') usePreset(e.target.value); else if (e.target.id !== 'find-setting') { if (e.target.name === 'init') R.touched = true; summary(); } });
$('#reset-settings').addEventListener('click', () => { const g = formField('generations').value; setValues(R.base); formField('generations').value = g; summary(); });
$('#run-cancel').addEventListener('click', () => { editMode(null); usePreset('continue'); tab('saved'); VIEWS.runs(true); });
$('#find-setting').addEventListener('input', e => {
  const words = e.target.value.toLowerCase().trim(); let any = false;
  $$('#run-settings details').forEach(d => { let hit = false; $$('[data-field]', d).forEach(f => { const on = !words || (f.textContent + ' ' + f.dataset.field.replace(/_/g, ' ')).toLowerCase().includes(words); f.classList.toggle('sr', !on); hit ||= on; }); d.hidden = !hit; if (words) d.open = hit; else d.open = false; any ||= hit; });
  $('#no-setting').hidden = any;
});
$('#find-setting').addEventListener('keydown', e => { if (e.key === 'Enter') e.preventDefault(); });
/* Point at the first field that the browser refuses, inside a closed group too. */
function checkForm(form) {
  const bad = [...form.elements].find(el => inUse(el) && !el.checkValidity()); if (!bad) return;
  const search = $('#find-setting'); if (form.id === 'run-form' && search.value) { search.value = ''; search.dispatchEvent(new Event('input')); }
  const group = bad.closest('details'); if (group) group.open = true; bad.focus();
  throw new Error(`${$(`label[for="${bad.id}"]`)?.textContent || bad.name}: ${bad.validationMessage}`);
}
$('#run-form').addEventListener('submit', e => {
  e.preventDefault();
  submit($('#run-submit'), async () => {
    checkForm(e.target);
    const body = formValues(e.target); delete body.opening;
    if (R.editing) {
      const run = S.runs.find(r => r.id === R.editing); for (const k of ['name', 'init', ...S.frozen]) delete body[k];
      if (run.live) { const out = await api('/api/perpetual/recipe', {id: run.id, ...body}); const keys = Object.keys(out.changes); toast(keys.length ? `From the next generation: ${keys.map(k => LABEL[k] || k).join(', ')}.` : 'The waiting change was withdrawn.'); }
      else { await api('/api/perpetual/start', {resume: run.id, ...body}); toast(`Resuming ${run.name} with the new settings.`); }
      R.selected = run.id; editMode(null); usePreset('continue'); absorb(await api('/api/state')); tab('saved'); VIEWS.runs(true); return;
    }
    if (R.preset === 'quick') body.smoke = true;
    body.preset = R.preset; if (!body.init) delete body.init;
    const result = await api('/api/perpetual/start', body);
    R.selected = A.run = result.id; A.key = ''; R.started = {id: result.id, at: Date.now()}; R.tab = 'saved'; toast('The run is starting. It keeps going when you close this page.'); go('analysis');
  });
});
