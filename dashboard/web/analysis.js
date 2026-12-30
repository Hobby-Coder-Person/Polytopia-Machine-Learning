'use strict';
/* Analysis: one run read like an annotated game. The statements come from dashboard/insights.py. */
const A = {run: null, data: null, other: null, key: '', busy: false, period: 'recent', pick: null, page: null};
const STAGE = [['selfplay', 'Play'], ['train', 'Learn'], ['telemetry', 'Champion'], ['panel', 'Older'], ['bot', 'Bot'], ['promotion', 'Test'], ['commit', 'Save']];
const SYMBOL = {good: ['!', 'Good'], watch: ['?!', 'Worth a look'], problem: ['?', 'Problem'], info: ['=', 'For information']};
const last = list => list[list.length - 1];

function evalBar(share, label) {
  const inside = share > 14;
  return `<div class="evalbar" role="img" aria-label="Challenger ${label || 'even'}"><span class="fill" data-v="${share.toFixed(1)}"></span><span class="val${inside ? '' : ' top'}">${esc(label)}</span></div>`;
}
function coachNote(n) {
  const [sym, word] = SYMBOL[n.level] || SYMBOL.info, who = n.action?.opponent ? ` (${opponentName(n.action.opponent)})` : '';
  const button = n.action?.kind ? `<button type="button" class="btn line small" data-advice="${esc(n.action.kind)}">${esc(n.action.label)}</button>` : '';
  return `<li class="${n.level}"><span class="sym" title="${word}">${sym}<span class="sr"> ${word}</span></span><div><h3>${esc(n.title + who)}</h3><p>${esc(n.text)}</p>${button}</div></li>`;
}
function openAnalysis(id) { A.run = id; A.key = ''; A.pick = null; A.page = null; go('analysis'); }

/* A score averaged over all games of up to ``k`` generations against the same champion, with its 95% range. */
function average(ratings, k) {
  const rows = ratings.filter(r => finite(r.anchor_score) && r.anchor_games);
  return rows.map((r, i) => {
    const part = []; for (let j = i; j >= 0 && part.length < k && rows[j].anchor === r.anchor; j--) part.push(rows[j]);
    const games = part.reduce((a, v) => a + v.anchor_games, 0), y = part.reduce((a, v) => a + v.anchor_score * v.anchor_games, 0) / games;
    const se = Math.sqrt(part.reduce((a, v) => { const floor = .25 / Math.sqrt(v.anchor_games), e = finite(v.anchor_lo) ? Math.max(floor, (v.anchor_hi - v.anchor_lo) / 3.92) : 2 * floor; return a + (e * v.anchor_games) ** 2; }, 0)) / games;
    return {x: r.generation, y, lo: Math.max(0, y - 1.96 * se), hi: Math.min(1, y + 1.96 * se), note: `${number(games)} games against ${r.anchor}`};
  });
}

function renderPosition(d) {
  const all = average(d.ratings, +$('#an-smooth').value), end = last(all), r = d.run, span = +$('#an-span').value, champion = r.anchor;
  const from = champion?.generation === 0 ? 'its starting model' : `the champion since generation ${champion?.generation}`;
  html('#pos-side', `<div class="who"><span class="pc">${Pieces.svg('king', 'black')}</span><div><b>Champion ${esc(champion?.name || '')}</b><small>${esc(from)}</small></div></div>
    <div><p class="big">${end ? percent(end.y) : '–'}<small>${end ? `95% range ${percent(end.lo, 0)} to ${percent(end.hi, 0)}, ${esc(end.note)}` : 'no games yet'}</small></p></div><p class="verdict">${esc(d.analysis.headline)}.</p>
    <div class="who"><span class="pc">${Pieces.svg('queen')}</span><div><b>Challenger g${r.generation}</b><small>the newest generation</small></div></div>`);
  $('#evalbar').outerHTML = evalBar(end ? 100 * end.y : 50, end ? percent(end.y, 0) : '').replace('class="evalbar"', 'class="evalbar" id="evalbar"'); vars($('.position'));
  const marks = d.events.filter(e => e.type === 'promoted' || e.type === 'rollback' || e.type === 'recipe').map(e => ({x: e.generation, label: {promoted: '!!', rollback: '?', recipe: '⚙'}[e.type], title: `${e.title}. ${e.text}`}));
  const o = A.other && A.other.run.id !== r.id ? A.other : null, cut = list => span ? list.slice(-span) : list, points = cut(all);
  Charts.position($('#chart-position'), {points, raw: +$('#an-smooth').value > 1 ? cut(average(d.ratings, 1)) : [], marks, name: r.name, label: `Score of ${r.name} against its champion by generation`,
    other: o ? {name: o.run.name, points: average(o.ratings, +$('#an-smooth').value).filter(p => !span || p.x >= points[0]?.x)} : null,
    rows: x => { const v = d.ratings.find(q => q.generation === x); return v ? [{value: percent(v.anchor_score), name: 'this generation alone'}] : []; }, onPick: x => { A.pick = x; A.page = null; renderBoard(d); $('#gen-card').scrollIntoView({block: 'nearest', behavior: 'smooth'}); }});
}
function renderStages(d) {
  const r = d.run, p = r.progress || {}, on = r.live && r.status === 'running', at = on ? p.index ?? -1 : r.generation ? 7 : -1, before = last(d.ratings), left = remaining(p);
  text('#gen-title', on ? `Generation ${r.active_generation || r.generation + 1}` : r.generation ? `Generation ${r.generation} is the latest` : 'No generation finished yet');
  text('#gen-sub', on ? `${(r.stage || '').replace(' · ', ', ')}${left != null ? `, about ${duration(left)} left in this step` : ''}` : r.error || (r.stage || '').replace(/;.*/, '.') || '');
  html('#stages', STAGE.map(([key, name], i) => { const t = before?.times?.[key]; return `<div class="${i === at ? 'on' : ''}"><b>${name}</b>${i === at ? `<span class="pc">${Pieces.svg('pawn')}</span>` : on && i < at ? '<span class="tickmark" aria-label="done">✓</span>' : ''}<small>${t != null ? duration(t) : key === 'commit' || !before ? '' : 'not used'}</small></div>`; }).join('')
    + `<div class="${at === 7 ? 'on' : ''}"><b>Next</b>${at === 7 ? `<span class="pc">${Pieces.svg('pawn')}</span>` : ''}<small>${before ? duration(before.seconds) + ' in all' : ''}</small></div>`);
  const m = $('#gen-meter'); m.hidden = !on; m.classList.toggle('busy', on && p.fraction == null); m.firstElementChild.style.setProperty('--v', 100 * (p.fraction || 0));
}
function renderPromotion(d) {
  const c = {...S.defaults, ...S.legacy, ...d.run.config}, off = c.trigger_score >= 1, test = last(d.rungs || []), v = test?.verdict;
  const reach = v ? Math.max(0, Math.min(1, v.log_e / v.log_threshold)) : 0, square = v?.status === 'PASS' ? 7 : v ? Math.min(6, 1 + Math.round(5 * reach)) : test ? 1 : 0;
  text('#promo-sub', off ? 'Switched off for this run' : d.run.promotions ? `${plural(d.run.promoted, 'promotion')} in ${plural(d.run.promotions, 'test')}` : 'No test yet');
  html('#promo', `<div class="track" role="img" aria-label="Evidence: square ${square + 1} of 8">${Array.from({length: 8}, (_, i) => `<i class="${i === 7 ? 'goal' : ''}">${i === square ? Pieces.svg(square === 7 ? 'queen' : 'pawn') : ''}</i>`).join('')}</div><p>${off ? 'The champion stays as it is. Play a match when you want to know whether the challenger is better.'
    : !test ? `A pawn sets off when the challenger scores ${percent(c.trigger_score, 0)} or more. It is promoted when the evidence rules out luck.`
      : !v ? `${esc(test.candidate)} is being tested against ${esc(test.anchor)} now.` : v.status === 'PASS' ? `${esc(test.candidate)} beat ${esc(test.anchor)} with ${percent(v.score)} over ${v.pairs} pairs and took the title.`
        : `${esc(test.candidate)} scored ${percent(v.score)} over ${v.pairs} pairs against ${esc(test.anchor)}: ${v.score > .5 ? 'ahead, but not enough to rule out luck' : 'not ahead'}. The square shows how far the evidence got.`}</p>`);
}
const MARK_WORD = {'!!': 'New champion', '!': 'Clearly better than before', '?': 'Clearly worse than before'};
function renderSheet(d) {
  html('#sheet', [...d.analysis.sheet].reverse().map(b => `<tr><td class="num"><strong>${b.from === b.to ? b.from : `${b.from} to ${b.to}`}</strong><small>against ${esc(b.anchor)}</small></td><td class="num">${percent(b.score)}<small>${finite(b.change) && b.change != null ? signed(100 * b.change, 1) + ' points' : ''}</small></td><td>${rangeBar(b)}</td><td><span class="mark ${b.mark === '?' ? 'down' : b.mark ? 'up' : 'none'}" title="${MARK_WORD[b.mark] || 'No clear change'}">${b.mark || '='}</span></td></tr>`).join('') || '<tr><td colspan="4" class="none">The first finished generation starts the sheet.</td></tr>');
}
function renderBoard(d) {
  const list = d.ratings, size = 64, last8 = Math.max(0, Math.ceil(list.length / 8) - 8);
  if (A.pick == null || !list.some(r => r.generation === A.pick)) A.pick = last(list)?.generation ?? null;
  // The board shows eight ranks of eight; A.page is its first rank. It opens on the ranks that end with the picked one.
  if (A.page == null) A.page = Math.floor(Math.max(0, list.findIndex(r => r.generation === A.pick)) / 8) - 7;
  A.page = Math.max(0, Math.min(A.page, last8));
  const part = list.slice(A.page * 8, A.page * 8 + size), rows = Math.max(1, Math.ceil(part.length / 8)), events = {};
  for (const e of d.events) if (e.type !== 'inconclusive') events[e.generation] = {promoted: '!!', rollback: '?', recipe: '⚙'}[e.type];
  $('#board-back').disabled = A.page === 0; $('#board-on').disabled = A.page >= last8;
  html('#genboard', Array.from({length: rows * 8}, (_, i) => { const r = part[i], dark = (i % 8 + Math.floor(i / 8)) % 2 ? 'd' : '';
    return r ? `<button type="button" class="${dark}${r.generation === A.pick ? ' here' : ''}" data-gen="${r.generation}" aria-pressed="${r.generation === A.pick}" aria-label="Generation ${r.generation}, ${percent(r.anchor_score, 0)} against the champion">${finite(r.anchor_score) && r.anchor_score != null ? `<i data-v="${(100 * r.anchor_score).toFixed(0)}"></i>` : ''}${r.generation}${events[r.generation] ? `<em>${events[r.generation]}</em>` : ''}</button>` : `<span class="${dark}"></span>`; }).join(''));
  const r = list.find(v => v.generation === A.pick);
  if (!r) return html('#gen-card', '<p class="none">No generation to show yet.</p>');
  const model = generationModel(d.run.id, r.generation), explained = r.value_constant ? 1 - r.value_loss / r.value_constant : null, story = d.events.filter(e => e.generation === r.generation);
  const cells = [['Against the champion', `${percent(r.anchor_score)} (${number(r.anchor_games)} games)`], ['Against the bot', r.bot ? `${percent(r.bot.score, 0)} (${r.bot.difficulty}, ${r.bot.games} games)` : 'not measured'], ['Names the winner', r.value_sign != null ? percent(r.value_sign, 0) + ' of positions' : '–'],
    ['Judging error', finite(r.value_loss) && r.value_loss != null ? r.value_loss.toFixed(3) + (explained != null ? ` (explains ${percent(explained, 0)})` : '') : '–'], ['Entropy', number(r.entropy)], ['Learning step', finite(r.kl) && r.kl != null ? r.kl.toFixed(4) : '–'],
    ['Decisions', compact(r.decisions)], ['Average game', r.avg_turns ? r.avg_turns.toFixed(1) + ' turns' : '–'], ['Time', duration(r.seconds)], ['Finished', date(r.finished)]];
  html('#gen-card', `<header><div><h2>Generation ${r.generation}</h2><p>${percent(r.anchor_lo, 0)} to ${percent(r.anchor_hi, 0)} is the range from one generation’s games. Judge by averages.</p></div></header>${story.map(e => `<div class="note-box"><strong>${esc(e.title)}</strong><br>${esc(e.text)}</div>`).join('')}<dl class="facts">${cells.map(([k, v]) => `<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`).join('')}</dl>
    <div class="actions" id="gen-actions">${model ? `<button type="button" class="btn line small" data-model-act="watch" data-id="${model.id}">Watch it play</button><button type="button" class="btn line small" data-model-act="match" data-id="${model.id}">Match against the best</button><button type="button" class="btn line small" data-model-act="train" data-id="${model.id}">Train from here</button>` : '<span class="quiet">This generation’s model was cleaned up to save space.</span>'}</div>`);
}
function renderOpponents(d) {
  const p = d.analysis[A.period], kinds = {champion: 'champion', bot: 'built-in bot', panel: 'older champion', league: 'league'};
  text('#opp-sub', A.period === 'recent' ? `The last ${plural(p.generations, 'generation')}, all games together.` : `All ${plural(p.generations, 'generation')} together.`);
  html('#opponents', p.opponents.map(o => `<tr><td><strong>${esc(o.kind === 'bot' ? o.name + ' bot' : opponentName(o.name))}</strong><small>${kinds[o.kind]}</small></td><td class="num">${percent(o.score, 0)}</td><td>${rangeBar(o)}</td><td class="num">${number(o.games)}</td><td><span class="sparks">${o.recent.map(([g, s, n]) => `<i data-v="${Math.round(100 * s)}" title="Generation ${g}: ${percent(s, 0)} of ${n} games"></i>`).join('')}</span></td></tr>`).join('') || '<tr><td colspan="5" class="none">No games yet.</td></tr>');
  html('#modes', `<div class="modes">${Object.entries(p.modes).map(([m, v]) => `<div><h3>${m}</h3>${[['champion', 'The champion'], ['bot', 'The bot']].filter(([k]) => v[k]).map(([k, l]) => `<div class="line"><span>${l}</span>${rangeBar(v[k])}<b>${percent(v[k].score, 0)}</b></div>`).join('')}${v.selfplay ? `<small>In self-play ${percent(v.selfplay.conquest, 0)} end by conquest${v.selfplay.capped ? `, ${percent(v.selfplay.capped, 0)} run out of turns` : ''}; ${v.selfplay.avg_turns.toFixed(0)} turns on average.</small>` : ''}</div>`).join('') || '<p class="none">No results by mode yet.</p>'}</div>`);
}
function renderCharts(d) {
  const h = d.ratings, marks = d.events.filter(e => e.type === 'promoted' || e.type === 'recipe').map(e => ({x: e.generation, label: e.type === 'recipe' ? '⚙' : '!!'}));
  const series = (name, f, band) => ({name, points: h.map(r => ({x: r.generation, y: f(r) ?? NaN, ...(band ? band(r) : {})}))}), o = {xName: 'Generation ', height: 200, left: 46};
  Charts.line($('#chart-elo'), {...o, series: [series('Rating', r => r.elo, r => finite(r.elo_se) && r.elo_se != null ? {lo: r.elo - 1.96 * r.elo_se, hi: r.elo + 1.96 * r.elo_se} : {})], annotations: marks, baseline: 0, yFormat: v => signed(v), label: 'Rating inside this run', bandLabel: p => `${signed(p.lo)} to ${signed(p.hi)}`});
  const bot = h.filter(r => r.bot), level = last(bot)?.bot.difficulty; text('#bot-sub', level ? `${level} difficulty now. A yardstick that never changes.` : 'Not measured in this run.');
  Charts.line($('#chart-bot'), {...o, series: [series('Score', r => r.bot_score, r => { const n = r.bot?.games; if (!n) return {}; const e = .98 / Math.sqrt(n); return {lo: Math.max(0, r.bot_score - e), hi: Math.min(1, r.bot_score + e)}; })], yFormat: v => Math.round(100 * v) + '%', label: 'Score against the built-in bot', empty: 'No bot games yet.', tooltipRows: x => { const r = h.find(v => v.generation === x); return r?.bot ? [{value: r.bot.difficulty, name: `bot, ${r.bot.games} games`}] : []; }});
  Charts.line($('#chart-loss'), {...o, series: [series('New games', r => r.value_loss), series('Games just learned', r => r.train_value_loss), series('Guessing', r => r.value_constant)].filter(s => s.points.some(p => finite(p.y))), yFormat: v => v.toFixed(2), label: 'Error when predicting results', endLabel: false});
  Charts.line($('#chart-entropy'), {...o, series: [series('Entropy', r => r.entropy)], yFormat: v => v.toFixed(2), label: 'Entropy by generation'});
  const target = d.run.config.target_kl; Charts.line($('#chart-kl'), {...o, series: [series('Step', r => r.kl)], yFormat: v => v.toFixed(3), label: 'Learning step by generation', tooltipRows: () => target ? [{value: target, name: 'the limit'}] : []});
  Charts.line($('#chart-turns'), {...o, series: [series('Turns', r => r.avg_turns)], yFormat: v => v.toFixed(0), label: 'Average turns per game'});
  const recent = h.slice(-60), part = (...keys) => recent.map(r => keys.reduce((a, k) => a + (r.times?.[k] || 0), 0));
  Charts.columns($('#chart-time'), {categories: recent.map(r => r.generation), stacked: true, xName: 'Generation ', height: 230, unit: Math.max(...recent.map(r => r.seconds || 0)) > 150 ? 60 : 1, yFormat: duration, label: 'Time per generation by step', series: [{name: 'Play', values: part('selfplay')}, {name: 'Learn', values: part('train')}, {name: 'Measure', values: part('telemetry', 'panel', 'bot')}, {name: 'Promotion test', values: part('promotion')}].map((s, slot) => ({...s, slot})).filter(s => s.values.some(Boolean))});
  html('#history', [...h].reverse().slice(0, 500).map(r => `<tr><td>${r.generation}</td><td>${esc(r.anchor)}</td><td>${percent(r.anchor_score)}</td><td>${r.bot ? percent(r.bot_score, 0) : '–'}</td><td>${signed(r.elo ?? NaN)}</td><td>${r.value_loss?.toFixed(3) ?? '–'}</td><td>${r.entropy?.toFixed(2) ?? '–'}</td><td>${compact(r.decisions)}</td><td>${r.avg_turns?.toFixed(1) ?? '–'}</td><td class="num">${duration(r.seconds)}</td></tr>`).join(''));
}
function renderMachine(m) {
  if (!m) return text('#host-sub', 'The psutil package is not installed.');
  html('#cpus', m.cpu.map((v, i) => `<i class="${(i % 16 + Math.floor(i / 16)) % 2 ? 'd' : ''}" data-v="${Math.round(v)}" title="Core ${i + 1}: ${Math.round(v)}%"></i>`).join(''));
  text('#host-sub', `${m.cpu.length} processor threads, ${Math.round(m.cpu.reduce((a, b) => a + b, 0) / m.cpu.length)}% busy.`);
  html('#host', `<div><dt>Memory in use</dt><dd>${bytes(m.memory_used)} of ${bytes(m.memory_total)}</dd></div><div><dt>Disk space free</dt><dd>${bytes(m.disk_free)}</dd></div>`);
}
VIEWS.analysis = async force => {
  if (!A.run || !S.runs.some(r => r.id === A.run)) if (!(R.started && R.started.id === A.run && Date.now() - R.started.at < 60000)) A.run = newestRun()?.id || null;
  $('#an-empty').hidden = !!A.run; $('#an-body').hidden = !A.run;
  const options = S.runs.map(r => ({id: r.id, label: `${r.name} (g${r.generation}${r.live ? ', live' : r.config.smoke ? ', quick check' : ''})`}));
  fill($('#an-run'), options, A.run); fill($('#an-other'), [{id: '', label: 'nothing'}, ...options.filter(o => o.id !== A.run)], $('#an-other').value || '');
  if (!A.run || A.busy) return;
  const listed = S.runs.find(r => r.id === A.run);
  if (!listed) { fill($('#an-run'), [{id: A.run, label: 'New run (starting)'}, ...options], A.run); text('#an-title', 'Starting…'); text('#an-sub', 'The first results of the new run appear here in a moment.'); $('#an-body').hidden = true; return; }
  A.busy = true; const wanted = A.run;
  try {
    const d = await api('/api/run?id=' + encodeURIComponent(wanted));
    if (wanted !== A.run) return;
    A.data = d; const r = d.run;
    text('#an-title', r.name); text('#an-sub', `${(STATUS[r.status] || ['', r.status])[1]}. ${r.generation ? `${plural(r.generation, 'generation')}, ${compact(r.totals?.games)} games, ${duration(r.wall_s)} of computing.` : 'The first generation is not finished yet.'}`);
    html('#an-controls', runButtons(r).replace('btn solid', 'btn line')); renderStages(d); renderMachine(d.machine);
    const key = [r.id, d.ratings.length, d.events.length, themeKey(), innerWidth].join();
    if (force || key !== A.key) { A.key = key; renderPosition(d); renderPromotion(d); html('#coach', d.analysis.notes.map(coachNote).join('')); renderSheet(d); renderBoard(d); renderOpponents(d); renderCharts(d); }
  } catch (e) { toast(e.message); } finally { A.busy = false; if (wanted !== A.run) VIEWS.analysis(true); }
};
$('#an-run').addEventListener('change', e => openAnalysis(e.target.value));
for (const id of ['an-smooth', 'an-span']) $('#' + id).addEventListener('change', () => A.data && renderPosition(A.data));
$('#an-other').addEventListener('change', async e => { try { A.other = e.target.value ? await api('/api/run?id=' + encodeURIComponent(e.target.value)) : null; if (A.data) renderPosition(A.data); } catch (error) { toast(error.message); } });
$('#genboard').addEventListener('click', e => { const b = e.target.closest('[data-gen]'); if (b) { A.pick = +b.dataset.gen; renderBoard(A.data); $(`#genboard [data-gen="${A.pick}"]`)?.focus(); } });
$('#board-back').addEventListener('click', () => { A.page -= 8; renderBoard(A.data); }); $('#board-on').addEventListener('click', () => { A.page += 8; renderBoard(A.data); });
$$('[data-period]').forEach(b => b.addEventListener('click', () => { A.period = b.dataset.period; $$('[data-period]').forEach(v => v.setAttribute('aria-pressed', v === b)); if (A.data) renderOpponents(A.data); }));
document.addEventListener('click', e => {
  const b = e.target.closest('[data-advice]'); if (!b) return;
  const id = b.closest('#home-run') ? newestRun()?.id : A.run, r = S.runs.find(v => v.id === id); if (!r) return;
  if (b.dataset.advice === 'settings') return r.live || r.can_resume ? editRun(r) : toast('This run cannot be resumed, so its settings are fixed.');
  const model = generationModel(r.id, r.generation), champion = generationModel(r.id, r.anchor?.generation);
  openMatch({kind: 'compare', model: model?.id, opponent: champion?.id, name: `${r.name}: g${r.generation} against ${r.anchor?.name}`, values: {screen_pairs: 200}});
});
$('#save-csv').addEventListener('click', () => {
  const keys = ['generation', 'anchor', 'anchor_score', 'anchor_lo', 'anchor_hi', 'anchor_games', 'bot_score', 'elo', 'elo_se', 'value_loss', 'train_value_loss', 'value_constant', 'value_sign', 'entropy', 'kl', 'decisions', 'games', 'avg_turns', 'seconds'];
  const link = document.createElement('a'); link.href = URL.createObjectURL(new Blob([[keys, ...A.data.ratings.map(r => keys.map(k => r[k] ?? ''))].map(v => v.join(',')).join('\n')], {type: 'text/csv'}));
  link.download = `${A.data.run.id}.csv`; link.click(); setTimeout(() => URL.revokeObjectURL(link.href), 5000); toast(`Saved ${link.download}.`);
});
