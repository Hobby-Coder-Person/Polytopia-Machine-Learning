'use strict';
/* Matches: two models against each other, a model against the bot, or training one candidate. */
const M = {kind: 'compare', selected: null, busy: false, built: false};
const KIND = {compare: {name: 'Match', piece: 'knight', title: 'Model against model', note: 'Which one is stronger?', submit: 'Play the match'}, bot: {name: 'Bot test', piece: 'bishop', title: 'Against the bot', note: 'A win rate on a fixed yardstick', submit: 'Play the bot'},
  train: {name: 'Candidate', piece: 'pawn', title: 'Train a candidate', note: 'A few rounds, then a check match', submit: 'Train the candidate'}};
const STYLE = [['0', 'Always its best move'], ['0.5', 'Some variety']];
const MATCH_FIELDS = () => { const d = S.jobDefaults; return [
  {name: 'model', label: 'Model', type: 'select', wide: true, for: 'compare bot train'}, {name: 'opponent', label: 'Opponent', type: 'select', wide: true, for: 'compare'},
  {name: 'screen_pairs', label: 'Pairs of games', value: 100, min: 0, max: 100000, step: 1, help: 'Each map is played twice with sides swapped', for: 'compare train'}, {name: 'rounds', label: 'Rounds', value: d.rounds, min: 1, max: 10000, step: 1, help: 'Games plus learning', for: 'train'}, {name: 'games', label: 'Games per round', value: d.games, for: 'train'},
  {name: 'bot_games', label: 'Games against the bot', value: 96, min: 0, max: 100000, step: 1, for: 'bot train'}, {name: 'bot_difficulty', label: 'Bot', type: 'select', number: true, options: LEVELS, value: 3, for: 'bot train'},
  {name: 'modes', label: 'Game modes', type: 'select', options: MODE_OPTIONS, value: '2', for: 'compare bot train'}, {name: 'match_temperature', label: 'Style of play', type: 'select', number: true, options: STYLE, value: '0', for: 'compare bot train'},
  {name: 'domination_turns', label: 'Domination turn cap', value: d.domination_turns, for: 'compare bot train'}, {name: 'turns', label: 'Perfection turns', value: d.turns, for: 'compare bot train'}, {name: 'search_k', label: 'Turn search', value: 0, min: 0, max: 64, step: 1, help: 'Plans per turn; 0 is off. Plays the games again with it.', for: 'bot'},
  {name: 'cores', label: 'Processor cores', value: d.cores, for: 'compare bot train'}, {name: 'workers', label: 'Game engines', value: d.workers, for: 'compare bot train'}, {name: 'name', label: 'Name', type: 'text', placeholder: 'Chosen for you', wide: true, for: 'compare bot train'}]; };
const matchField = name => $('#match-form').elements[name];

function buildMatch() {
  if (M.built) return; M.built = true;
  html('#match-kinds', Object.entries(KIND).map(([id, k]) => `<label><input type="radio" name="kind" value="${id}"><b>${k.title}</b><small>${k.note}</small></label>`).join(''));
  html('#match-fields', MATCH_FIELDS().map(f => field({...f, prefix: 'match'})).join('')); setKind(M.kind);
}
function setKind(kind) {
  M.kind = kind; $(`#match-kinds [value="${kind}"]`).checked = true;
  $$('#match-fields [data-for]').forEach(el => el.hidden = !el.dataset.for.split(' ').includes(kind));
  text('#match-submit', KIND[kind].submit); text('label[for="match-model"]', kind === 'train' ? 'Starting model' : 'Model'); fillMatch(); precision();
}
function fillMatch(model, opponent) {
  const list = modelOptions(), best = recommendedModel()?.id;
  fill(matchField('model'), M.kind === 'train' ? [...list, {id: '', label: 'A random network', group: 'New'}] : list, model ?? matchField('model').value, best);
  fill(matchField('opponent'), list, opponent ?? matchField('opponent').value, list.find(m => m.id !== matchField('model').value)?.id);
}
function precision() {
  const games = M.kind === 'bot' ? +matchField('bot_games').value : 2 * matchField('screen_pairs').value; if (!games) return text('#match-precision', 'No games to measure with: the result will say nothing about strength.');
  const range = 98 / Math.sqrt(games), need = 2 * Math.ceil((98 / 5) ** 2 / 2);
  text('#match-precision', `${number(games)} games show the score to about ± ${range.toFixed(range < 10 ? 1 : 0)} points. ${games < need ? `To tell 55% from 50% you need about ${number(need)}.` : 'Enough to tell 55% from 50%.'}`);
}
/* Open the form: {kind, model, opponent, name, values}. */
function openMatch({kind = 'compare', model, opponent, name = '', values = {}} = {}) {
  buildMatch(); setKind(kind); fillMatch(model, opponent); matchField('name').value = name; for (const [k, v] of Object.entries(values)) matchField(k).value = v; precision(); go('matches'); window.scrollTo(0, 0);
}
/* What a score and its range allow to say. */
function verdict(r, a, b) {
  if (!r.games) return 'No games were played.';
  const few = r.games < 100 ? ` ${r.games} games are few, though: repeat it with more.` : '';
  if (r.lo > .5) return `${a} is stronger than ${b}.${few}`; if (r.hi < .5) return `${b} is stronger than ${a}.${few}`;
  const edge = Math.abs(r.score - .5), need = edge > .005 ? Math.ceil((.98 / edge) ** 2 / 100) * 100 : null;
  return `No winner yet: the range includes 50%.${need && need < 20000 ? ` If the score holds, about ${number(need)} games would settle it.` : ''}`;
}
function resultBlock(r, heading, a, b) {
  return `<h3>${esc(heading)}</h3><div class="score-big">${percent(r.score)}</div><p class="quiet">95% range ${percent(r.lo)} to ${percent(r.hi)}, ${number(r.games)} games</p><p class="verdict-line">${esc(verdict(r, a, b))}</p>${wdl(r)}<p class="aside">${r.wins} won, ${r.draws || 0} drawn, ${r.losses ?? r.games - r.wins} lost</p>
    ${Object.keys(r.modes || {}).length > 1 ? `<div class="modes">${Object.entries(r.modes).map(([m, v]) => `<div class="line"><span>${esc(m)}</span>${rangeBar(v)}<b>${percent(v.score, 0)}</b></div>`).join('')}</div>` : ''}`;
}
function renderJob(j) {
  if (!j) return html('#match-card', `<div class="blank"><span class="pc">${Pieces.svg('knight')}</span><h2>No match played yet</h2><p>Set one up and press the button. The result appears here with what it proves and what it does not.</p></div>`);
  const r = j.result, a = j.labels?.model || 'The random network', b = j.labels?.opponent, p = j.progress;
  let body = '';
  if (r && j.kind === 'compare') body = resultBlock(r, `${a} against ${b}`, a, b);
  if (r && j.kind === 'bot') body = resultBlock(r, `${a} against the ${r.difficulty} bot`, a, `the ${r.difficulty} bot`) + (r.search ? resultBlock(r.search, `With turn search, ${r.search.plans} plans`, 'With search it', 'the bot') : '');
  if (r && j.kind === 'train') body = (r.screen ? resultBlock(r.screen, 'The candidate against its starting model', 'The candidate', 'its starting model') : '') + (r.bot ? resultBlock(r.bot, `The candidate against the ${r.bot.difficulty} bot`, 'The candidate', 'the bot') : '') + '<p>The candidate is in the model library.</p>';
  html('#match-card', `<header><div><h2>${esc(j.name)}</h2><p>${esc(KIND[j.kind].name)}, ${date(j.created)}</p></div>${pill(j.status)}</header>${j.live ? `<p>${esc(j.stage || 'Starting')}</p><div class="meter${p?.fraction == null ? ' busy' : ''}"><span data-v="${100 * (p?.fraction || 0)}"></span></div>` : ''}${j.error ? `<div class="note-box bad">${esc(j.error)}</div>` : ''}${body}<div id="job-chart" class="chart"></div>
    <div class="actions">${j.live ? '<button type="button" class="btn danger-text" id="cancel-job">Cancel</button>' : '<button type="button" class="btn line" id="again-job">Set up again</button>'}</div>`);
}
VIEWS.matches = async force => {
  buildMatch(); if (!document.activeElement?.closest?.('#match-form')) fillMatch();
  if (!S.jobs.some(j => j.id === M.selected)) M.selected = S.jobs[0]?.id || null;
  html('#match-list', S.jobs.map(j => `<button type="button" class="row${j.id === M.selected ? ' here' : ''}" data-job="${esc(j.id)}"><span class="pc">${Pieces.svg(KIND[j.kind].piece, j.live ? 'white' : 'black')}</span><span><strong>${esc(j.name)}</strong><small>${KIND[j.kind].name}, ${date(j.created)}${j.result?.score != null ? `, ${percent(j.result.score)}` : ''}</small></span>${pill(j.status)}</button>`).join('') || '<p class="none">Finished and running matches are listed here.</p>');
  renderJob(S.jobs.find(j => j.id === M.selected)); if (!M.selected || M.busy) return; M.busy = true;
  try {
    const j = await api('/api/job?id=' + encodeURIComponent(M.selected)); if (j.id !== M.selected) return;
    const chart = $('#job-chart'); if (j.kind === 'train' && chart && chart.dataset.rounds !== String(j.history.length)) { chart.dataset.rounds = j.history.length; Charts.line(chart, {height: 190, series: [{name: 'Judging error', points: j.history.map(h => ({x: h.round, y: h.value_loss}))}, {name: 'Entropy', points: j.history.map(h => ({x: h.round, y: h.entropy}))}], xName: 'Round ', yFormat: v => v.toFixed(2), endLabel: false, empty: 'The curves start after the first round.', label: 'Judging error and entropy by round'}); }
    let box = $('#job-log'); if (!box || box.dataset.job !== j.id) { box?.remove(); $('#match-card').insertAdjacentHTML('beforeend', `<details id="job-log" data-job="${esc(j.id)}"><summary>Log</summary><pre tabindex="0"></pre><p class="path">${esc(j.path)}</p></details>`); box = $('#job-log'); }
    const log = $('pre', box); if (log.textContent !== j.log) { log.textContent = j.log || 'No output yet.'; log.scrollTop = log.scrollHeight; }
  } catch (e) { if (force) toast(e.message); } finally { M.busy = false; }
};
$('#match-form').addEventListener('input', e => { if (e.target.name === 'kind') setKind(e.target.value); else precision(); });
$('#match-form').addEventListener('submit', e => { e.preventDefault(); submit($('#match-submit'), async () => {
  checkForm(e.target); const body = {...formValues(e.target), kind: M.kind}, a = modelById(body.model)?.name || 'Random network';
  if (M.kind === 'compare' && body.model === body.opponent) throw new Error('Choose two different models.');
  if (!body.name) body.name = (M.kind === 'compare' ? `${a} against ${modelById(body.opponent)?.name}` : M.kind === 'bot' ? `${a} against the ${DIFFICULTY[body.bot_difficulty]} bot` : `Candidate from ${a}`).slice(0, 80);
  if (!body.model) delete body.model;
  M.selected = (await api('/api/jobs', body)).id; matchField('name').value = ''; toast('The games are starting.'); absorb(await api('/api/state')); VIEWS.matches(true);
}); });
$('#view-matches').addEventListener('click', e => {
  const row = e.target.closest('[data-job]:is(button)'), j = S.jobs.find(v => v.id === M.selected); if (row) { M.selected = row.dataset.job; VIEWS.matches(true); }
  if (e.target.closest('#cancel-job')) submit(e.target, async () => { if (!await ask({title: `Cancel ${j.name}?`, body: 'The games played so far are dropped.', confirm: 'Cancel it', danger: true})) return; await api('/api/cancel', {id: j.id}); toast('Cancelled.'); absorb(await api('/api/state')); VIEWS.matches(true); });
  if (e.target.closest('#again-job')) openMatch({kind: j.kind, model: S.models.find(m => m.name === j.labels?.model)?.id, opponent: S.models.find(m => m.name === j.labels?.opponent)?.id, values: Object.fromEntries(Object.entries(j.settings).filter(([k]) => matchField(k) && !['model', 'opponent', 'name'].includes(k)))});
});
