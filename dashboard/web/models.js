'use strict';
/* Models: the library, and one model's card with its results on every setting. */
const B = {selected: null, limit: 80};
const cellName = c => c.mode === 1 ? `Perfection, ${c.size}×${c.size}` : c.mode === 3 ? `Glory, ${c.size}×${c.size}` : c.bots === 1 ? `One bot, ${c.size}×${c.size}` : `${c.bots} bots, ${c.size}×${c.size}`;
function repertoire(m) {
  if (!m.range) return '';
  const best = recommendedModel(), other = best && best.id !== m.id && best.range ? Object.fromEntries(best.range.cells.map(c => [c.id, c.score])) : null;
  return `<h3>Against ${esc(DIFFICULTY[m.range.difficulty] || 'Crazy')} bots</h3><div class="repertoire">${m.range.cells.map((c, i) => `<div class="${(i % 4 + Math.floor(i / 4)) % 2 ? 'd' : ''}" title="${percent(c.lo, 0)} to ${percent(c.hi, 0)} in ${c.games} games"><b>${percent(c.score, 0)}</b><small>${esc(cellName(c))}${other && finite(other[c.id]) ? `<br>${signed(100 * (c.score - other[c.id]))} to the best` : ''}</small></div>`).join('')}</div>
    <p class="aside">${percent(m.range.score)} on average, ${number(m.range.cells[0]?.games)} games per square, so each can be off by 10 to 14 points. With several bots, an even share of the wins would be less than half.</p>`;
}
function modelFace(m, short) {
  const piece = m.recommended ? 'king' : m.source === 'saved' ? 'bishop' : m.tags.some(t => t.includes('anchor')) ? 'queen' : 'pawn';
  const line = m.source === 'perpetual' && m.anchor_score != null ? [['Against champion ' + (m.anchor || ''), `${percent(m.anchor_score)} (${number(m.anchor_games)} games)`]] : [];
  const facts = [...line, ...(m.bot && !m.range ? [[`Against the ${m.bot.difficulty} bot`, `${percent(m.bot.score, 0)} (${m.bot.games} games)`]] : []), ...(m.screen ? [['Against ' + (m.screen.opponent || 'its start'), `${percent(m.screen.score)} (${m.screen.games} games)`]] : []), ...(short ? [] : [['Size', bytes(m.bytes)], ['Saved', date(m.created)]])];
  return `<div class="face"><span class="pc">${Pieces.svg(piece)}</span><div><h2>${esc(m.name)}</h2><small>${m.recommended ? 'The best model so far' : esc(MODEL_GROUP(m).replace(/s$/, ''))}</small></div></div>${m.summary ? `<p>${esc(m.summary)}</p>` : ''}${repertoire(m)}${facts.length ? `<dl class="facts">${facts.map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join('')}</dl>` : ''}
    <div class="actions modelacts"><button type="button" class="btn ${short ? 'line' : 'solid'} small" data-model-act="watch" data-id="${m.id}">Watch it play</button><button type="button" class="btn line small" data-model-act="match" data-id="${m.id}">${m.recommended ? 'Match against another' : 'Match against the best'}</button><button type="button" class="btn line small" data-model-act="bot" data-id="${m.id}">Test against the bot</button><button type="button" class="btn line small" data-model-act="train" data-id="${m.id}">Train from here</button>${m.run && S.runs.some(r => r.id === m.run) ? `<button type="button" class="btn text" data-analyse="${esc(m.run)}">Its run</button>` : ''}</div>${short ? '' : `<p class="path">${esc(m.path)}</p>`}`;
}
function openModel(id) { B.selected = id; const m = modelById(id); $('#model-search').value = ''; $('#model-filter').value = m?.archived ? 'archive' : 'current'; go('models'); }
function renderModels() {
  const words = $('#model-search').value.toLowerCase().trim(), filter = $('#model-filter').value;
  const list = playableModels().filter(m => {
    if (words && !(m.name + ' ' + m.path + ' ' + (m.summary || '')).toLowerCase().includes(words)) return false;
    if (filter === 'archive') return m.archived; if (m.archived || m.smoke) return false;
    return {current: true, saved: m.source === 'saved', champions: m.tags.some(t => t.includes('anchor')), runs: m.source === 'perpetual', candidates: ['job', 'manual'].includes(m.source)}[filter];
  });
  if (!modelById(B.selected)) B.selected = list[0]?.id || null;
  text('#model-count', plural(list.length, 'model')); $('#model-more').hidden = list.length <= B.limit;
  const TAG = {recommended: ['best', 'Best'], 'current anchor': ['', 'Champion'], anchor: ['', 'Past champion'], latest: ['', 'Newest'], origin: ['', 'Start of its run'], candidate: ['', 'Candidate']};
  html('#model-rows', list.slice(0, B.limit).map(m => `<tr data-model="${m.id}" class="${m.id === B.selected ? 'here' : ''}"><td><button type="button">${esc(m.name)}</button><div>${m.tags.filter(t => TAG[t]).map(t => `<span class="tag ${TAG[t][0]}">${TAG[t][1]}</span>`).join('')}</div></td><td class="num">${m.anchor_score != null ? `${percent(m.anchor_score, 0)}<small>against ${esc(m.anchor)}</small>` : m.screen ? `${percent(m.screen.score, 0)}<small>against its start</small>` : '–'}</td><td class="num">${m.bot ? `${percent(m.bot.score, 0)}<small>${esc(m.bot.difficulty)}</small>` : '–'}</td><td class="num">${m.range ? percent(m.range.score) : '–'}</td></tr>`).join('') || '<tr><td colspan="4" class="none">No model matches. Clear the search or show all models.</td></tr>');
  const m = modelById(B.selected); html('#model-card', m ? modelFace(m) : '<p class="none">Models appear here as soon as one is saved.</p>');
}
VIEWS.models = force => { renderModels(); if (force) refreshModels().then(renderModels).catch(e => toast(e.message)); };
$('#model-search').addEventListener('input', renderModels); $('#model-filter').addEventListener('change', renderModels);
$('#model-more').addEventListener('click', () => { B.limit += 200; renderModels(); });
$('#model-rows').addEventListener('click', e => { const row = e.target.closest('[data-model]'); if (!row) return; const focus = e.target.closest('button'); B.selected = row.dataset.model; renderModels(); if (focus) $(`[data-model="${B.selected}"] button`)?.focus(); if (innerWidth <= 1240) $('#model-card').scrollIntoView({block: 'nearest', behavior: 'smooth'}); });
document.addEventListener('click', e => {
  const b = e.target.closest('[data-model-act]'); if (!b) return; const m = modelById(b.dataset.id), best = recommendedModel(); if (!m) return;
  ({watch: () => openReplay(m.id), match: () => openMatch({kind: 'compare', model: m.id, opponent: m.id === best?.id ? undefined : best?.id, values: {screen_pairs: 200}}), bot: () => openMatch({kind: 'bot', model: m.id}), train: () => openRun({preset: 'continue', init: m.id, name: `From ${m.name}`.slice(0, 80)})})[b.dataset.modelAct]();
});
