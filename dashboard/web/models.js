'use strict';
/* Models view: every saved network with the measurements recorded for it. */
function modelVisible(m, search, filter, hideSmoke) {
  if (hideSmoke && m.smoke) return false;
  if (search && !(m.name + ' ' + m.path + ' ' + (m.summary || '')).toLowerCase().includes(search)) return false;
  if (filter === 'archive') return !!m.archived;
  if (m.archived) return false;                       // the archive only shows when asked for
  if (filter === 'saved') return m.source === 'saved';
  if (filter === 'anchors') return m.tags.some(t => t.includes('anchor'));
  if (filter === 'perpetual') return m.source === 'perpetual';
  if (filter === 'candidates') return m.source === 'job' || m.source === 'manual';
  return true;
}
function renderModels() {
  const search = $('#model-search').value.toLowerCase(), filter = $('#model-filter').value, hideSmoke = $('#hide-smoke').checked;
  const rows = playableModels().filter(m => modelVisible(m, search, filter, hideSmoke)).slice(0, 400);
  text('#model-count', `${rows.length} of ${S.models.length} models`);
  const markup = rows.map(m => {
    const bot = m.bot ? `${percent(m.bot.score, 0)}<small>${esc(m.bot.difficulty)} · ${m.bot.games} games</small>` : '—';
    const screen = m.screen ? `${percent(m.screen.score)}<small>vs ${esc(m.screen.opponent)} · ${m.screen.games} games</small>` : percent(m.anchor_score);
    return `<tr class="${m.recommended ? 'recommended-row' : ''}"><td><strong>${m.recommended ? '★ ' : ''}${esc(m.name)}</strong>${m.summary ? `<p class="model-summary">${esc(m.summary)}</p>` : ''}<small title="${esc(m.path)}">${esc(m.path)}</small>${m.tags.map(t => `<span class="tag ${t.replace(' ', '-')}">${esc(t)}</span>`).join('')}</td>
      <td>${Number.isFinite(m.elo) ? signed(m.elo) + (m.elo_se ? `<small>± ${(1.96 * m.elo_se).toFixed(0)}</small>` : '') : '—'}</td><td>${screen}</td><td>${bot}</td>
      <td>${Number.isFinite(m.value_loss) ? m.value_loss.toFixed(3) : '—'}</td><td>${bytes(m.bytes)}</td>
      <td class="row-actions"><button class="table-action" data-watch="${esc(m.id)}" title="Record a game with this model">Watch</button><button class="table-action" data-bench="${esc(m.id)}" title="Measure it against the built-in bot">Benchmark</button><button class="table-action" data-train="${esc(m.id)}" title="Start a perpetual run from this model">Train from</button></td></tr>`;
  }).join('') || '<tr><td colspan="7">No matching models. Start a perpetual run or a training job.</td></tr>';
  html('#model-rows', markup);
}
VIEWS.models = force => { if (force) refreshModels().then(renderModels).catch(e => toast(e.message)); else renderModels(); };
for (const id of ['model-search', 'model-filter', 'hide-smoke']) $('#' + id).addEventListener('input', renderModels);
$('#refresh-models').addEventListener('click', () => submit($('#refresh-models'), async () => { await refreshModels(); renderModels(); toast(`${S.models.length} models indexed.`); }));
$('#model-rows').addEventListener('click', e => {
  const watch = e.target.closest('[data-watch]'), bench = e.target.closest('[data-bench]');
  const train = e.target.closest('[data-train]');
  if (watch) openWatch(watch.dataset.watch);
  if (bench) openBenchmark(bench.dataset.bench, {bot_difficulty: 3});
  if (train) openPerpetual({preset: 'standard', init: train.dataset.train, name: 'From ' + (S.models.find(m => m.id === train.dataset.train)?.name || 'model')});
});
