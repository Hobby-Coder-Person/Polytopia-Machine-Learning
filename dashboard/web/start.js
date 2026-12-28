'use strict';
/* Start here: the first-run checklist (dashboard/readiness.py), one-click fixes
   (dashboard/setup_task.py) and the first things to try. */
const ST = {busy: false, logStep: null, running: null, open: {}, editing: {}};
const CHECK_ICON = {ok: '✓', missing: '○', blocked: '◌', running: '', failed: '✕', stale: '!', optional: '◇'};
const CHECK_STATE = {ok: 'Done', missing: 'To do', blocked: 'Waiting', running: 'Working…', failed: 'Failed', stale: 'Out of date', optional: 'Optional'};
const STEP_NAME = {packages: 'Python packages', gamedata: 'Game rules', build: 'Engine build', engine: 'Engine test', assets: 'Game art', all: 'Set up everything'};

function copyButton(command) {
  return `<span class="command"><code>${esc(command)}</code><button type="button" class="copy" data-copy="${esc(command)}" title="Copy to clipboard">Copy</button></span>`;
}
function folderForm(c, editing) {
  const isGame = c.action === 'game_dir';
  const placeholder = isGame ? 'e.g. C:\\Program Files (x86)\\Steam\\steamapps\\common\\The Battle of Polytopia' : 'Folder of the unzipped asset pack (holds Terrain, Units, Buildings)';
  return `<div class="folder-form" data-folder="${c.id}"><label class="sr-only" for="folder-${c.id}">${isGame ? 'Game folder' : 'Asset pack folder'}</label>
    <input id="folder-${c.id}" data-key="${c.id}" placeholder="${esc(placeholder)}" spellcheck="false" autocomplete="off">
    <div class="folder-buttons">${isGame ? '<button type="button" class="button secondary" data-detect>Find automatically</button>' : ''}
    <button type="button" class="button primary" data-save-folder="${c.id}" ${c.needs ? 'disabled' : ''}>${isGame ? 'Use this folder' : 'Import art'}</button>${editing ? `<button type="button" class="text-button" data-cancel-edit="${c.id}">Cancel</button>` : ''}</div></div>`;
}
function checkItem(c, busy) {
  const state = c.status;
  let actions = '';
  const folder = c.action === 'game_dir' || c.action === 'assets';
  if (folder && (state !== 'ok' || ST.editing[c.id])) actions += folderForm(c, state === 'ok');
  else if (folder && state === 'ok') actions += `<button type="button" class="text-button" data-edit="${c.id}">Change…</button>`;
  else if (c.action && state !== 'running' && state !== 'blocked' && (state !== 'ok' || c.id === 'engine' || c.id === 'packages' && c.label === 'Install Pillow'))
    actions += `<button type="button" class="button ${state === 'ok' || state === 'optional' ? 'secondary' : 'primary'} small" data-step="${c.action}" ${busy ? 'disabled' : ''}>${esc(state === 'ok' && c.id === 'engine' ? 'Run again' : c.label)}</button>`;
  if (c.id === 'dotnet' && state !== 'ok') actions += `<a class="button secondary small" href="${esc(c.help)}" target="_blank" rel="noopener">Download .NET 9 ↗</a>`;
  if (c.id === 'assets' && state !== 'ok' && c.help) actions += `<a class="text-button" href="${esc(c.help)}" target="_blank" rel="noopener">Polytopia press kit ↗</a>`;
  const showCommand = c.command && state !== 'ok' && (c.id === 'dotnet' || c.id === 'python' || ST.open[c.id]);
  const extra = [c.needs && state === 'blocked' ? `<p class="check-needs">First: ${esc(c.needs)}.</p>` : '',
    c.help && !c.help.startsWith('http') && state !== 'ok' ? `<p class="check-help">${esc(c.help)}</p>` : '',
    showCommand ? `<p class="check-help">Or in a terminal: ${copyButton(c.command)}</p>` : '',
    c.command && state !== 'ok' && !showCommand ? `<button type="button" class="text-button tiny" data-show-command="${c.id}">Show the command</button>` : ''].join('');
  return `<li class="check ${state}${c.required ? '' : ' optional-item'}" data-check="${c.id}">
    <span class="check-icon" aria-hidden="true">${CHECK_ICON[state] ?? '•'}</span>
    <div class="check-body"><div class="check-title"><strong>${esc(c.title)}</strong><span class="check-state">${CHECK_STATE[state] || state}${c.required ? '' : ' · extra'}</span></div>
      <p class="check-detail">${esc(c.detail)}</p>${extra}${actions ? `<div class="check-actions">${actions}</div>` : ''}</div></li>`;
}

function renderChecks(s) {
  const busy = !!s.running;
  // Keep what the viewer typed into folder fields across re-renders.
  const typed = {}; $$('#setup-checks input[data-key]').forEach(i => typed[i.dataset.key] = i.value);
  const focused = document.activeElement?.dataset?.key;
  html('#setup-checks', s.checks.map(c => checkItem(c, busy)).join(''));
  $$('#setup-checks input[data-key]').forEach(i => { if (typed[i.dataset.key] != null) i.value = typed[i.dataset.key]; });
  if (focused) $(`#setup-checks input[data-key="${focused}"]`)?.focus();
  const required = s.checks.filter(c => c.required);
  setBar($('#setup-bar'), s.done / Math.max(1, s.total));
  text('#setup-count', s.ready ? 'All required steps are done.' : `${s.done} of ${s.total} required steps done`);
  const pill = $('#setup-pill');
  pill.className = 'pill ' + (s.ready ? 'good' : busy ? 'running' : 'warn');
  pill.textContent = s.ready ? 'Ready to play and train' : busy ? 'Setting up…' : `Setup ${s.done} / ${s.total}`;
  const all = $('#setup-all');
  all.disabled = busy || s.ready || required.some(c => c.status === 'missing' && ['game', 'dotnet', 'python'].includes(c.id));
  all.textContent = s.ready ? '✓ All set' : busy ? 'Working…' : '⚙ Set up everything';
  all.title = all.disabled && !s.ready && !busy ? 'Choose the game folder and install .NET first; the rest is automatic.' : '';
  $$('[data-needs-engine]').forEach(b => b.disabled = !s.engine_ready);
  $('#try-note').hidden = s.engine_ready;
  const rec = recommendedModel();
  $$('.recommended-name').forEach(e => e.textContent = rec ? rec.name : 'a saved model');
}

async function renderStart(force) {
  if (ST.busy) return;
  ST.busy = true;
  try {
    const step = ST.running || ST.logStep;
    const s = await api('/api/setup' + (step ? '?log=' + encodeURIComponent(step) : ''));
    const finished = ST.running && !s.running ? ST.running : null;
    ST.running = s.running;
    if (s.running) { ST.logStep = s.running; $('#setup-log-box').open = true; }
    S.setup = s; setupBadge(); renderChecks(s);
    if (step && s.log != null) {
      text('#setup-log-step', '· ' + (STEP_NAME[step] || step) + (s.task?.status ? ' · ' + s.task.status : ''));
      const log = $('#setup-log'), end = log.scrollHeight - log.scrollTop - log.clientHeight < 60;
      if (log.textContent !== (s.log || 'Starting…')) { log.textContent = s.log || 'Starting…'; if (end) log.scrollTop = log.scrollHeight; }
    }
    if (finished) {
      const task = s.task || {};
      toast(task.status === 'failed' ? `${STEP_NAME[finished] || finished} failed: ${task.error || 'see the output'}` : `${STEP_NAME[finished] || finished}: done.`);
      await refreshModels().catch(() => {});
    }
    if (force) renderCli();
  } catch (e) { if (force) toast(e.message); }
  finally { ST.busy = false; }
}
VIEWS.start = renderStart;

async function runStep(step, body = {}) {
  await api('/api/setup/run', {step, ...body});
  ST.logStep = step; ST.running = step; $('#setup-log-box').open = true;
  $('#setup-log').textContent = 'Starting…';
  await renderStart(false);
}

function renderCli() {
  const game = S.setup?.checks?.find(c => c.id === 'game');
  const folder = game?.status === 'ok' ? game.detail.split(' · ')[0] : 'C:\\path\\to\\The Battle of Polytopia';
  const rec = recommendedModel()?.path || 'models/distilled_ens5_48x4.pt';
  const rows = [
    ['Open this studio', 'Dashboard-Polytopia.cmd'],
    ['Do every setup step', 'python dashboard/setup_task.py all'],
    ['Extract the game rules', `python tools/unitybundle.py "${folder}\\Polytopia_Data\\data.unity3d" bundle.bin`],
    ['', 'python tools/extract_gamedata.py bundle.bin gamedata'],
    ['Build the engine driver', 'dotnet build polysharp/src/Polysharp.Cli -c Release'],
    ['Run the tests', 'Test-Polytopia.cmd'],
    ['Train from the best model', `Perpetual-Polytopia.cmd --init ${rec} --name "My run"`],
    ['Measure a model against Crazy', `python tools/strength_eval.py BEST=${rec} --games 96`],
  ];
  html('#cli-list', rows.map(([label, command]) => `<div class="cli-row">${label ? `<span>${esc(label)}</span>` : '<span></span>'}${copyButton(command)}</div>`).join(''));
}

$('#setup-checks').addEventListener('click', e => {
  const step = e.target.closest('[data-step]'), save = e.target.closest('[data-save-folder]'), detect = e.target.closest('[data-detect]');
  const edit = e.target.closest('[data-edit]'), show = e.target.closest('[data-show-command]'), cancel = e.target.closest('[data-cancel-edit]');
  if (cancel) { ST.editing[cancel.dataset.cancelEdit] = false; renderChecks(S.setup); }
  if (step) submit(step, () => runStep(step.dataset.step));
  if (edit) { ST.editing[edit.dataset.edit] = true; renderChecks(S.setup); }
  if (show) { ST.open[show.dataset.showCommand] = true; renderChecks(S.setup); }
  if (detect) submit(detect, async () => {
    const r = await api('/api/setup/game-dir', {detect: true});
    ST.editing.game = false; toast('Found the game in ' + r.game_dir); await renderStart(false);
  });
  if (save) submit(save, async () => {
    const id = save.dataset.saveFolder, value = $(`#setup-checks input[data-key="${id}"]`).value.trim();
    if (!value) { toast('Paste a folder path first.'); return; }
    if (id === 'game') { const r = await api('/api/setup/game-dir', {path: value}); ST.editing.game = false; toast('Using ' + r.game_dir); await renderStart(false); }
    else { ST.editing.assets = false; await runStep('assets', {path: value}); }
  });
});
$('#setup-checks').addEventListener('keydown', e => {
  if (e.key === 'Enter' && e.target.matches('input[data-key]')) $(`[data-save-folder="${e.target.dataset.key}"]`)?.click();
});
document.addEventListener('click', e => {
  const copy = e.target.closest('[data-copy]');
  if (!copy) return;
  navigator.clipboard?.writeText(copy.dataset.copy).then(() => { copy.textContent = 'Copied'; setTimeout(() => copy.textContent = 'Copy', 1500); },
    () => toast('Copy failed: select the text instead.'));
});
$('#setup-all').addEventListener('click', () => submit($('#setup-all'), () => runStep('all')));
$('#setup-recheck').addEventListener('click', () => submit($('#setup-recheck'), async () => { await api('/api/setup?refresh=1'); await renderStart(true); toast('Checked again.'); }));

$('#try-watch').addEventListener('click', () => submit($('#try-watch'), async () => {
  const rec = recommendedModel();
  if (!rec) throw new Error('No saved model yet: train one first.');
  location.hash = 'watch';
  await recordGame({a: rec.id, b: 'bot', difficulty: 3, mode: 2, turns: 50, size: 11, search: 0});
}));
$('#try-bench').addEventListener('click', () => openBenchmark(recommendedModel()?.id, {bot_difficulty: 3, bot_games: 24, modes: '2'}));
$('#try-quick').addEventListener('click', () => openPerpetual({preset: 'quick', init: recommendedModel()?.id || '', name: 'Quick check'}));
$('#try-train').addEventListener('click', () => openPerpetual({preset: 'standard', init: recommendedModel()?.id || '', name: 'My first run'}));
