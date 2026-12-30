'use strict';
/* Home: setup until the computer is ready, then where things stand and what to do next. */
const H = {busy: false, step: null, running: null, editing: {}, shown: false, detail: null, looked: 0};
const CHECK = {ok: ['✓', 'Done'], missing: ['', 'To do'], blocked: ['', 'Waiting'], running: ['…', 'Working'], failed: ['!', 'Failed'], stale: ['!', 'Out of date'], optional: ['', 'Optional']};
const STEP_NAME = {packages: 'Python packages', gamedata: 'Game rules', build: 'Engine build', engine: 'Engine test', assets: 'Game art', all: 'Setup'};

function checkRow(c, busy) {
  const state = c.status, folder = c.action === 'game_dir' || c.action === 'assets', open = folder && (state !== 'ok' || H.editing[c.id]);
  let act = '';
  if (folder && state === 'ok' && !open) act = `<button type="button" class="btn text" data-edit="${c.id}">Change</button>`;
  else if (!folder && c.action && !['running', 'blocked'].includes(state) && (state !== 'ok' || c.id === 'engine' || (c.id === 'packages' && c.label === 'Install Pillow')))
    act = `<button type="button" class="btn small ${state === 'ok' || state === 'optional' ? 'line' : 'solid'}" data-step="${c.action}"${busy ? ' disabled' : ''}>${esc(state === 'ok' && c.id === 'engine' ? 'Test again' : c.label)}</button>`;
  if (c.id === 'dotnet' && state !== 'ok') act += `<a class="btn small line" href="${esc(c.help)}" target="_blank" rel="noopener">Get .NET 9</a>`;
  const game = c.action === 'game_dir';
  const form = open ? `<div class="folder"><input data-key="${c.id}" aria-label="${game ? 'Game folder' : 'Asset pack folder'}" placeholder="${game ? 'C:\\Program Files (x86)\\Steam\\steamapps\\common\\The Battle of Polytopia' : 'Folder of the unzipped asset pack'}" spellcheck="false" autocomplete="off">
    <button type="button" class="btn small solid" data-save="${c.id}"${c.needs && !game ? ' disabled' : ''}>${game ? 'Use this folder' : 'Import art'}</button>${game ? '<button type="button" class="btn small line" data-detect>Find it for me</button>' : ''}${state === 'ok' ? `<button type="button" class="btn text" data-unedit="${c.id}">Cancel</button>` : ''}${!game && c.help ? `<a class="btn text" href="${esc(c.help)}" target="_blank" rel="noopener">Polytopia press kit</a>` : ''}</div>` : '';
  const hint = c.command && state !== 'ok' && state !== 'optional' ? command(c.command) : '';
  return `<li class="${state}"><span class="state" aria-hidden="true">${(CHECK[state] || [''])[0]}</span><div><strong>${esc(c.title)}</strong> <small>${(CHECK[state] || ['', state])[1]}${c.needs && state === 'blocked' ? ': first ' + esc(c.needs === 'game' ? 'the game folder' : c.needs === 'dotnet' ? '.NET 9' : c.needs) : ''}</small><p>${esc(c.detail)}</p>${hint}</div><div class="actions">${act}</div>${form}</li>`;
}
function renderSetup(s) {
  const typed = Object.fromEntries($$('#setup-checks input').map(i => [i.dataset.key, i.value])), focus = document.activeElement?.dataset?.key;
  html('#setup-checks', s.checks.map(c => checkRow(c, !!s.running)).join(''));
  $$('#setup-checks input').forEach(i => { if (typed[i.dataset.key] != null) i.value = typed[i.dataset.key]; });
  if (focus) $(`#setup-checks input[data-key="${focus}"]`)?.focus();
  $('#setup-bar span').style.setProperty('--v', 100 * s.done / Math.max(1, s.total));
  text('#setup-count', s.ready ? 'Everything needed is in place' : `${s.done} of ${s.total} steps done`);
  const all = $('#setup-all'), stuck = s.checks.some(c => c.required && c.status === 'missing' && ['game', 'dotnet', 'python'].includes(c.id));
  all.disabled = !!s.running || s.ready || stuck; all.hidden = s.ready; all.textContent = s.running ? 'Working…' : 'Set up everything';
  all.title = stuck ? 'Choose the game folder and install .NET 9 first. The rest is automatic.' : '';
}
async function pollSetup(force) {
  if (H.busy) return; H.busy = true;
  try {
    const step = H.running || H.step, s = await api('/api/setup' + (step ? '?log=' + encodeURIComponent(step) : ''));
    const finished = H.running && !s.running ? H.running : null;
    H.running = s.running; if (s.running) { H.step = s.running; $('#setup-log-box').open = true; }
    S.setup = s; setupBadge(); renderSetup(s);
    if (step && s.log != null) { text('#setup-log-step', `${STEP_NAME[step] || step}${s.task?.status ? ', ' + s.task.status : ''}`); const log = $('#setup-log'), end = log.scrollHeight - log.scrollTop - log.clientHeight < 60; if (log.textContent !== s.log) { log.textContent = s.log || 'Starting…'; if (end) log.scrollTop = log.scrollHeight; } }
    if (finished) { toast(s.task?.status === 'failed' ? `${STEP_NAME[finished]} failed: ${s.task.error || 'see the output'}` : `${STEP_NAME[finished]} is done.`); await refreshModels().catch(() => {}); }
  } catch (e) { if (force) toast(e.message); } finally { H.busy = false; }
}
async function runStep(step, body = {}) { await api('/api/setup/run', {step, ...body}); H.step = H.running = step; $('#setup-log-box').open = true; $('#setup-log').textContent = 'Starting…'; await pollSetup(false); }

function renderLead(r, d) {
  if (!r) return html('#home-run', `<div class="blank"><span class="pc">${Pieces.svg('queen')}</span><h2>No training runs yet</h2><p>Start one from the best model. It keeps learning until you stop it.</p><button type="button" class="btn solid" data-move="train">Prepare a run</button></div>`);
  const a = d?.analysis, last = a?.sheet.at(-1), share = last ? 100 * last.score : 50, notes = (a?.notes || []).slice(0, 2);
  html('#home-run', `<header><div><h2>${esc(r.name)}</h2><p>${r.live ? esc(r.stage || 'Running') : `Generation ${r.generation}, ${date(r.updated)}`}</p></div>${pill(runStatus(r))}</header>
    <div class="standing">${evalBar(share, last ? percent(last.score, 0) : '')}<div><p class="verdict">${esc(a?.headline || 'Loading…')}.</p><p class="quiet">${last ? `Generations ${last.from} to ${last.to} scored ${percent(last.score)} against the champion ${esc(last.anchor)} in ${number(last.games)} games.` : 'No results yet.'}</p>
      <ul class="notes">${notes.slice(1).map(coachNote).join('')}</ul><div class="actions"><a class="btn solid" href="#analysis" data-analyse="${esc(r.id)}">Open the analysis</a>${runButtons(r).replace('btn solid', 'btn line')}</div></div></div>`);
}
function candidateMoves(r, d) {
  const best = recommendedModel(), ready = S.setup?.engine_ready, a = d?.analysis, moves = [], level = id => a?.notes.find(n => n.id === id);
  const latest = r && generationModel(r.id, r.generation);
  if (r && !r.live && latest && level('strength')?.level === 'good') moves.push(['knight', 'decide', `Match ${latest.name.split(' · ').at(-1)} against the best model`, 'This run is ahead of its champion. A fresh match shows whether it is a new best.']);
  if (r && !r.live && r.can_resume && level('trend')?.level === 'good') moves.push(['queen', 'resume', `Resume ${r.name}`, 'It was still getting stronger when it stopped.']);
  moves.push(['pawn', 'watch', 'Watch the best model play', `${best?.name || 'A saved model'} against the Crazy bot. Ready in under a minute.`]);
  moves.push(['rook', 'bot', 'Test the best model', 'A batch of games against the bot, with a win rate and its range.']);
  moves.push(['king', 'train', 'Train on from the best model', 'Opens the form with settings that suit it. Runs for hours or days.']);
  if (!S.runs.length) moves.push(['bishop', 'quick', 'Check that training works', 'A tiny run through every step. A few minutes.']);
  html('#home-moves', moves.slice(0, 4).map(([p, id, t, note]) => `<button type="button" data-move="${id}"${ready ? '' : ' disabled title="Finish the setup first"'}><span class="pc">${Pieces.svg(p)}</span><b>${esc(t)}</b><small>${esc(note)}</small></button>`).join(''));
}
function feed() {
  const items = [...S.runs.map(r => [r.updated || r.created, 'Run', r.name, `generation ${r.generation}`, runStatus(r), '#analysis', `data-analyse="${esc(r.id)}"`]),
    ...S.jobs.map(j => [j.created, 'Match', j.name, j.result?.score != null ? percent(j.result.score) : '', j.status, '#matches', `data-job-link="${esc(j.id)}"`]),
    ...S.watches.map(w => [w.started, 'Game', `${w.a} against ${w.b}`, w.mode_name || '', w.status, '#replay', `data-game-link="${esc(w.id)}"`])].sort((a, b) => (b[0] || 0) - (a[0] || 0)).slice(0, 8);
  html('#home-feed', items.map(([t, kind, name, note, status, href, attr]) => `<a href="${href}" ${attr}><span>${date(t)}</span><div><b>${esc(name)}</b> <span>${kind}${note ? ', ' + esc(note) : ''}</span></div>${pill(status)}</a>`).join('') || '<p class="none">Nothing yet. Runs, matches and recorded games appear here.</p>');
}
VIEWS.home = async force => {
  const s = S.setup, ready = !!s?.ready;
  if (!ready || H.running || H.shown) { $('#setup-panel').hidden = false; pollSetup(force); } else $('#setup-panel').hidden = true;
  if (s && force) renderSetup(s);
  html('#home-sub', ready ? 'This computer is ready to play and train. <button type="button" class="btn text" id="show-setup">Setup</button>' : 'Teach a network to play The Battle of Polytopia. First, get this computer ready.');
  const r = newestRun(), best = recommendedModel();
  renderLead(r, H.detail?.run.id === r?.id ? H.detail : null); candidateMoves(r, H.detail?.run.id === r?.id ? H.detail : null); feed();
  html('#home-model', best ? modelFace(best, true) : '<h2>No saved models yet</h2>');
  if (r && (force || H.detail?.run.id !== r.id || H.detail.run.generation !== r.generation) && Date.now() - H.looked > 1500) {
    H.looked = Date.now();
    try { H.detail = await api('/api/run?id=' + encodeURIComponent(r.id)); if (S.view === 'home') { renderLead(r, H.detail); candidateMoves(r, H.detail); } } catch (e) { if (force) toast(e.message); }
  }
};
document.addEventListener('click', e => {
  const open = e.target.closest('[data-analyse]'), job = e.target.closest('[data-job-link]'), game = e.target.closest('[data-game-link]'), move = e.target.closest('[data-move]');
  if (open) { e.preventDefault(); openAnalysis(open.dataset.analyse); }
  if (job) { M.selected = job.dataset.jobLink; }
  if (game) loadGame(game.dataset.gameLink);
  if (e.target.closest('#show-setup')) { H.shown = !H.shown; VIEWS.home(true); }
  if (!move) return;
  const best = recommendedModel(), r = newestRun();
  ({decide: () => openMatch({kind: 'compare', model: generationModel(r.id, r.generation)?.id, opponent: best?.id, name: `${r.name} g${r.generation} against ${best?.name}`, values: {screen_pairs: 200}}),
    resume: () => submit(move, async () => { await api('/api/perpetual/start', {resume: r.id}); toast(`Resuming ${r.name}.`); }),
    watch: () => submit(move, async () => { if (!best) throw new Error('No saved model yet.'); go('replay'); await recordGame({a: best.id, b: 'bot', difficulty: 3, mode: 2, turns: 50, size: 11, search: 0}); }),
    bot: () => openMatch({kind: 'bot', model: best?.id, values: {bot_difficulty: 3, bot_games: 96}}),
    train: () => openRun({preset: 'continue', init: best?.id}), quick: () => openRun({preset: 'quick', init: best?.id, name: 'Quick check'})})[move.dataset.move]?.();
});
$('#setup-checks').addEventListener('click', e => {
  const t = k => e.target.closest(`[data-${k}]`), step = t('step'), save = t('save'), detect = t('detect'), edit = t('edit'), un = t('unedit');
  if (edit || un) { H.editing[(edit?.dataset.edit) || un.dataset.unedit] = !!edit; renderSetup(S.setup); }
  if (step) submit(step, () => runStep(step.dataset.step));
  if (detect) submit(detect, async () => { const r = await api('/api/setup/game-dir', {detect: true}); H.editing.game = false; toast('Found the game in ' + r.game_dir); await pollSetup(); });
  if (save) submit(save, async () => {
    const id = save.dataset.save, value = $(`#setup-checks input[data-key="${id}"]`).value.trim();
    if (!value) throw new Error('Paste a folder first.');
    if (id === 'game') { const r = await api('/api/setup/game-dir', {path: value}); toast('Using ' + r.game_dir); H.editing.game = false; await pollSetup(); } else { H.editing.assets = false; await runStep('assets', {path: value}); }
  });
});
$('#setup-checks').addEventListener('keydown', e => { if (e.key === 'Enter' && e.target.matches('input')) $(`[data-save="${e.target.dataset.key}"]`)?.click(); });
$('#setup-all').addEventListener('click', () => submit($('#setup-all'), () => runStep('all')));
$('#setup-recheck').addEventListener('click', () => submit($('#setup-recheck'), async () => { await api('/api/setup?refresh=1'); await pollSetup(true); toast('Checked again.'); }));
