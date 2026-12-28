'use strict';
/* Training view: one-off jobs (train a candidate, paired comparison, bot benchmark). */
const T = {kind: 'train', selected: null, busy: false, chartKey: ''};
const KIND_LABEL = {train: 'Training run', compare: 'Paired comparison', bot: 'Bot benchmark'};
const KIND_ICON = {train: '◴', compare: '⇄', bot: '⚑'};
const DIFF = ['Easy', 'Normal', 'Hard', 'Crazy'];

function setKind(kind) {
  T.kind = kind;
  $$('[data-kind]').forEach(b => { const on = b.dataset.kind === kind; b.classList.toggle('selected', on); b.setAttribute('aria-pressed', on); });
  $$('#job-form [data-for]').forEach(el => el.hidden = !el.dataset.for.split(' ').includes(kind));
  $('#model-label').textContent = kind === 'train' ? 'Starting model' : 'Model';
  $('#start-job').textContent = {train: '▶ Start training run', compare: '⇄ Start paired comparison', bot: '⚑ Start bot benchmark'}[kind];
  fillJobModels();
}
function fillJobModels() {
  const models = modelOptions(), best = recommendedModel()?.id;
  const start = T.kind === 'train' ? [...models, {id: '', label: 'Random initialisation (learns from scratch; slow)', group: 'Start fresh'}] : models;
  fill($('#job-model'), start, $('#job-model').value, best ?? '');
  fill($('#job-opponent'), models, $('#job-opponent').value, models.find(m => m.id !== $('#job-model').value)?.id);
}
/* Open the Training page as a bot benchmark of ``modelId`` with some fields preset. */
function openBenchmark(modelId, values = {}) {
  setKind('bot');
  if (modelId) $('#job-model').value = modelId;
  const form = $('#job-form');
  for (const [name, value] of Object.entries(values)) if (form.elements[name]) form.elements[name].value = value;
  if (!form.elements.name.value) form.elements.name.value = `${S.models.find(m => m.id === modelId)?.name || 'Model'} vs bot`;
  location.hash = 'training';
  form.scrollIntoView({block: 'nearest'});
  toast('Check the settings, then press Start bot benchmark.');
}

function resultCards(job) {
  const r = job.result;
  if (!r) return '';
  const card = (label, value, note) => `<div><span>${esc(label)}</span><strong>${esc(value)}</strong><small>${esc(note)}</small></div>`;
  const describe = (x, label) => x ? card(label, percent(x.score), `${x.wins}W ${x.draws}D ${x.losses}L · ${x.games} games${x.lo != null ? ` · ${percent(x.lo, 0)}–${percent(x.hi, 0)}` : ''}`) : '';
  if (job.kind === 'train') return describe(r.screen, 'Vs starting model') + describe(r.bot, `Vs ${r.bot?.difficulty || ''} bot`) + card('Candidate', 'Saved', r.candidate || '');
  if (job.kind === 'compare') return describe(r, `${r.model} vs ${r.opponent}`) + card('Evidence', r.evidence?.status || '—', r.evidence ? `α 0.05 · log-e ${r.evidence.log_e.toFixed(2)}` : '');
  return describe(r, `Vs ${r.difficulty} bot`) + (r.search ? describe(r.search, `With turn search · ${r.search.plans} plans`) : '') + card('Game length', r.avg_turns ? r.avg_turns.toFixed(1) + ' turns' : '—', 'Average');
}

async function renderTraining(force) {
  fillJobModels();
  if (!T.selected || !S.jobs.some(j => j.id === T.selected)) T.selected = S.jobs[0]?.id || null;
  $('#job-count').textContent = S.jobs.length + ' jobs';
  const markup = S.jobs.length ? S.jobs.map(j => `<button class="run-item ${T.selected === j.id ? 'active' : ''}" data-job="${esc(j.id)}"><span class="run-icon">${KIND_ICON[j.kind]}</span><div><strong>${esc(j.name)}</strong><small>${KIND_LABEL[j.kind]} · ${date(j.created)}</small></div>${pill(j.status)}</button>`).join('')
    : '<p class="empty-small">No jobs yet.</p>';
  html('#job-list', markup);
  $('#monitor-empty').hidden = !!T.selected; $('#monitor-content').hidden = !T.selected;
  if (!T.selected || T.busy) return;
  T.busy = true;
  try {
    const j = await api('/api/job?id=' + encodeURIComponent(T.selected));
    text('#monitor-title', j.name);
    const labels = j.labels || {};
    text('#monitor-subtitle', `${KIND_LABEL[j.kind]}${labels.model ? ' · ' + labels.model : j.kind === 'train' ? ' · from random initialisation' : ''}${labels.opponent ? ' vs ' + labels.opponent : ''}`);
    setPill('job-status', j.status);
    text('#job-stage', j.stage || '');
    text('#job-elapsed', date(j.created));
    setBar($('#job-progress'), j.live ? (j.progress?.fraction ?? null) : j.status === 'complete' ? 1 : 0);
    $('#job-error').hidden = !j.error; $('#job-error').textContent = j.error || '';
    html('#job-result', resultCards(j));
    const key = j.id + ':' + j.history.length + ':' + document.documentElement.dataset.theme;
    if (force || key !== T.chartKey) {
      T.chartKey = key;
      if (j.kind === 'train') Charts.line($('#job-chart'), {series: [{name: 'Prequential value loss', points: j.history.map(h => ({x: h.round, y: h.value_loss}))},
        {name: 'Policy entropy', points: j.history.map(h => ({x: h.round, y: h.entropy}))}], yFormat: v => v.toFixed(3), xName: 'Round ',
        label: 'Value loss and entropy by round', empty: 'Curves appear after the first round.', endLabel: false});
      else $('#job-chart').replaceChildren();
    }
    const log = $('#job-log'), end = log.scrollHeight - log.scrollTop - log.clientHeight < 60;
    if (log.textContent !== (j.log || 'Waiting for output…')) { log.textContent = j.log || 'Waiting for output…'; if (end) log.scrollTop = log.scrollHeight; }
    $('#job-path').textContent = j.path;
    $('#cancel-job').hidden = !j.live;
  } catch (e) { toast(e.message); }
  finally { T.busy = false; }
}
VIEWS.training = renderTraining;

$$('[data-kind]').forEach(b => b.addEventListener('click', () => setKind(b.dataset.kind)));
$('#job-form').addEventListener('submit', e => {
  e.preventDefault();
  submit($('#start-job'), async () => {
    const body = {...formValues(e.target), kind: T.kind};
    if (!body.model) delete body.model;
    const result = await api('/api/jobs', body);
    T.selected = result.id;
    toast(KIND_LABEL[T.kind] + ' started.');
  });
});
$('#job-list').addEventListener('click', e => { const row = e.target.closest('[data-job]'); if (row) { T.selected = row.dataset.job; T.chartKey = ''; renderTraining(true); } });
$('#cancel-job').addEventListener('click', () => submit($('#cancel-job'), async () => { await api('/api/cancel', {id: T.selected}); toast('Job cancelled.'); }));
setKind('train');
