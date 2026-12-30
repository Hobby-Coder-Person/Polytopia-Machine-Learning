'use strict';
/* Guide: how training works, the words used here, keys and commands. */
const GLOSSARY = [
  ['Generation', 'One round of games plus learning from them. Each one saves a new model: g1, g2 and so on.'],
  ['Champion', 'The model a run measures itself against. It only changes when a newer model passes a promotion test. Logs and commands call it the anchor.'],
  ['Challenger', 'The newest generation of a run.'],
  ['Promotion test', 'Up to 960 pairs of games between challenger and champion. It passes only when luck is ruled out. Logs call it a rung.'],
  ['Lifetime α', 'The total risk of a wrong promotion that a run may take over its whole life. 0.05 is 5%.'],
  ['95% range', 'Where the true strength lies in 95 of 100 cases. Few games give a wide range.'],
  ['Built-in bot', 'The game’s own AI: Easy, Normal, Hard or Crazy. It never changes, which makes it a fixed yardstick.'],
  ['League', 'Older and other models that a run also plays, so that it does not forget how to beat them.'],
  ['Judging error', 'How far off the model’s predictions of the result are, on games it has not learned from. Logs call it value loss.'],
  ['Entropy', 'How spread out the model’s move choices are. It falls as play becomes more decided.'],
  ['KL', 'How much one generation changes the way the model plays.'],
  ['Rating inside a run', 'Elo worked out from a run’s own games. Good for following one run, meaningless between runs.'],
  ['Game modes', 'Domination: conquer everyone. Perfection: best score when the turns run out. Glory: first to 10,000 points.'],
  ['Free-for-all', 'A game with three or more players.'],
  ['Turn search', 'Before moving, the model tries several plans for its turn on copies of the game and keeps the best. Slower.'],
  ['Temperature', 'How often the model picks a move that is not its favourite. 0 is always the favourite.'],
  ['Quick check', 'A run with tiny budgets that only shows whether everything works. It says nothing about strength.'],
];
function command(value) { return `<span class="command"><code>${esc(value)}</code><button type="button" data-copy="${esc(value)}">Copy</button></span>`; }
VIEWS.guide = () => {
  const best = recommendedModel()?.path || 'models/sharp_48x4.pt';
  const loop = [['pawn', 'Play', 'The model plays itself, older models and the bot on the game’s real engine: all tribes, several map sizes, three modes.'],
    ['knight', 'Learn', 'It learns from those games. Moves that led to wins become more likely.'],
    ['bishop', 'Measure', 'The new model plays the champion and the bot. These games are only for measuring.'],
    ['queen', 'Promote', 'If it beats the champion beyond luck, it takes the title. If it gets worse, the run goes back a step.']];
  const commands = [['Open the studio', 'Dashboard-Polytopia.cmd'], ['Is this computer ready?', 'python -m polylearn doctor'], ['Do every setup step', 'python dashboard/setup_task.py all'],
    ['Train from the best model', `python -m polylearn run --preset continue --init ${best} --name "My run"`], ['Test a model on all settings', `python tools/strength_eval.py BEST=${best} --games 96`], ['Run the tests', 'Test-Polytopia.cmd']];
  const keys = [['1 to 7', 'Open a page. The numbers are on the squares.'], ['8, / or Ctrl K', 'Search for a run, a model or a word'], ['Space', 'Play or pause a replay'], ['← →', 'One move back or on; with Shift, ten'], ['Home, End', 'First and last move']];
  html('#view-guide', `<div class="head"><div><h1>Guide</h1><p>How a network learns to play The Battle of Polytopia, and what the words here mean.</p></div></div><div class="guide">
    <article class="panel wide"><header><div><h2>One generation</h2><p>A run repeats these four steps until you stop it.</p></div></header><ol class="loop">${loop.map(([p, t, d]) => `<li><span class="pc">${Pieces.svg(p)}</span><b>${t}</b><p>${d}</p></li>`).join('')}</ol></article>
    <article class="panel wide"><header><div><h2>Words</h2></div></header><dl class="glossary">${GLOSSARY.map(([t, d]) => `<div><dt>${esc(t)}</dt><dd>${esc(d)}</dd></div>`).join('')}</dl></article>
    <article class="panel"><header><div><h2>Reading the marks</h2></div></header><dl class="keys"><dt>!!</dt><dd>A new champion</dd><dt>!</dt><dd>Clearly better, or a good sign</dd><dt>?!</dt><dd>Worth a look</dd><dt>?</dt><dd>Clearly worse, or a problem</dd><dt>=</dt><dd>For information</dd><dt>Yellow</dt><dd>Where you are: the page, the generation, the move</dd><dt>White and black</dt><dd>White is the challenger’s share of the points, black the champion’s</dd></dl></article>
    <article class="panel"><header><div><h2>Keys</h2></div></header><dl class="keys">${keys.map(([k, d]) => `<dt>${esc(k)}</dt><dd>${esc(d)}</dd>`).join('')}</dl></article>
    <article class="panel wide"><header><div><h2>From a terminal</h2><p>The same things as commands. Run them in the project folder.</p></div></header><div class="cli">${commands.map(([l, c]) => `<div><span>${esc(l)}</span>${command(c)}</div>`).join('')}</div></article></div>`);
};
