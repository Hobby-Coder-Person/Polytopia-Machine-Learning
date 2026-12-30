"""What a training run's numbers mean: the studio's analysis of one run.

Pure functions over a run's ``state.json`` (no torch, no files, no clock). A generation is measured over a few
dozen games, so one score says little (48 games: about 14 points either way); every statement here pools
several generations and is only made when its 95% range allows it. The page shows the texts as they are.
"""
from math import isfinite, sqrt

MODES = ('Domination', 'Perfection', 'Glory')
STAGES = dict(selfplay='Self-play', train='Learning', telemetry='Champion games', panel='Older champions', bot='Bot games',
              promotion='Promotion test')
WINDOW = 10            # generations pooled into one statement
Z = 1.96


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def column(rows, key):
    return [r[key] for r in rows if number(r.get(key))]


def mean(values):
    return sum(values) / len(values) if values else None


def points(value):
    return f'{100 * value:.1f}%'


def interval(score, games):
    """Wilson 95% range of ``score`` over ``games`` independent games."""
    if not games:
        return None, None
    z2 = Z * Z
    centre = (score + z2 / (2 * games)) / (1 + z2 / games)
    half = Z * sqrt(max(0.0, score * (1 - score)) / games + z2 / (4 * games * games)) / (1 + z2 / games)
    return max(0.0, centre - half), min(1.0, centre + half)


# ---------------------------------------------------------------- the score against the champion
def measured(ratings):
    return [r for r in ratings if number(r.get('anchor_score')) and r.get('anchor_games')]


def error(r):
    """Standard error of one generation's score. The run's own range comes from game pairs; a clean sweep would give 0."""
    floor = .25 / sqrt(r['anchor_games'])
    if number(r.get('anchor_lo')) and number(r.get('anchor_hi')):
        return max(floor, (r['anchor_hi'] - r['anchor_lo']) / (2 * Z))
    return max(floor, .5 / sqrt(r['anchor_games']))


def pooled(rows):
    """Score over all games of several generations, with its standard error."""
    games = sum(r['anchor_games'] for r in rows)
    score = sum(r['anchor_score'] * r['anchor_games'] for r in rows) / games
    return score, sqrt(sum((error(r) * r['anchor_games']) ** 2 for r in rows)) / games, games


def current(ratings):
    """The latest generations that all met the same champion."""
    rows = measured(ratings)
    champion = rows[-1].get('anchor') if rows else None
    out = []
    for r in reversed(rows):
        if r.get('anchor') != champion:
            break
        out.append(r)
    return out[::-1]


def slope(rows):
    """Weighted straight line through the scores: gain per generation and its standard error."""
    w = [1 / error(r) ** 2 for r in rows]
    x, y = [r['generation'] for r in rows], [r['anchor_score'] for r in rows]
    mx, my = sum(a * b for a, b in zip(w, x)) / sum(w), sum(a * b for a, b in zip(w, y)) / sum(w)
    spread = sum(a * (b - mx) ** 2 for a, b in zip(w, x))
    if not spread:
        return 0.0, float('inf')
    return sum(a * (b - mx) * (c - my) for a, b, c in zip(w, x, y)) / spread, sqrt(1 / spread)


def sheet(ratings, promotions=()):
    """The run in blocks of ``WINDOW`` generations, each marked like a move: '!!' promoted, '!' clearly better than
    the block before, '?' clearly worse, '' no clear change. A new champion starts a new block."""
    passed = {p['generation'] for p in promotions if p['verdict']['status'] == 'PASS'}
    blocks, rows = [], []
    for r in measured(ratings):
        if rows and (r.get('anchor') != rows[0].get('anchor') or (r['generation'] - 1) // WINDOW != (rows[0]['generation'] - 1) // WINDOW):
            blocks.append(rows)
            rows = []
        rows.append(r)
    if rows:
        blocks.append(rows)
    out = []
    for rows in blocks:
        score, se, games = pooled(rows)
        before = out[-1] if out and out[-1]['anchor'] == rows[0].get('anchor') else None
        change = score - before['score'] if before else None
        limit = Z * sqrt(se ** 2 + before['se'] ** 2) if before else None
        mark = '!!' if any(r['generation'] in passed for r in rows) else '' if before is None or abs(change) <= limit else '!' if change > 0 else '?'
        out.append({'from': rows[0]['generation'], 'to': rows[-1]['generation'], 'anchor': rows[0].get('anchor'), 'score': score, 'se': se,
                    'lo': max(0.0, score - Z * se), 'hi': min(1.0, score + Z * se), 'games': games, 'change': change, 'mark': mark,
                    'value_loss': mean(column(rows, 'value_loss')), 'entropy': mean(column(rows, 'entropy')), 'seconds': mean(column(rows, 'seconds'))})
    return out


# ---------------------------------------------------------------- who and what it plays against
def opponents(ratings):
    """Results by opponent over ``ratings``: champions, league members, older champions and the bot."""
    table = {}

    def add(key, kind, name, generation, score, games):
        if number(score) and games:
            row = table.setdefault(key, dict(kind=kind, name=name, points=0.0, games=0, recent=[]))
            row['points'] += score * games
            row['games'] += games
            row['recent'].append([generation, score, games])
    for r in ratings:
        g = r['generation']
        add(('champion', r.get('anchor')), 'champion', r.get('anchor'), g, r.get('anchor_score'), r.get('anchor_games'))
        panel, bot = r.get('panel') or {}, r.get('bot') or {}
        add(('panel', panel.get('opponent')), 'panel', panel.get('opponent'), g, panel.get('score'), panel.get('games'))
        add(('bot', bot.get('difficulty')), 'bot', bot.get('difficulty'), g, bot.get('score'), bot.get('games'))
        for name, (won, games) in (r.get('league_by_opponent') or {}).items():
            add(('league', name), 'league', name, g, won / games if games else None, games)
    order = dict(champion=0, bot=1, panel=2, league=3)
    out = []
    for row in table.values():
        score = min(1.0, max(0.0, row.pop('points') / row['games']))
        lo, hi = interval(score, row['games'])
        out.append(dict(row, score=score, lo=lo, hi=hi, recent=row['recent'][-12:]))
    return sorted(out, key=lambda o: (order[o['kind']], -o['recent'][-1][0], o['score']))


def by_mode(ratings):
    """{mode: {versus: result}} pooled over ``ratings``: against the champion, against the bot, and in self-play."""
    out = {}
    level = next((r['bot'].get('difficulty') for r in reversed(ratings) if r.get('bot')), None)          # bots of one difficulty only
    for mode in MODES:
        for versus, rows in (('champion', [(r.get('telemetry_modes') or {}).get(mode) for r in ratings]),
                             ('bot', [(r['bot'].get('modes') or {}).get(mode) for r in ratings if r.get('bot') and r['bot'].get('difficulty') == level]),
                             ('selfplay', [(r.get('play_modes') or {}).get(mode) for r in ratings])):
            rows = [m for m in rows if m and m.get('games')]
            games = sum(m['games'] for m in rows)
            if games:
                pool = {k: sum((m.get(k) or 0) * m['games'] for m in rows) / games for k in ('score', 'conquest', 'capped', 'avg_turns')}
                lo, hi = interval(min(1.0, pool['score']), games)
                out.setdefault(mode, {})[versus] = dict(pool, games=games, lo=lo, hi=hi)
    return out


# ---------------------------------------------------------------- statements
def note(ident, level, title, text, **action):
    """``level``: good, watch (worth a look), problem or info. ``action``: what the page offers to do about it."""
    return dict(id=ident, level=level, title=title, text=text, action=action or None)


def strength(ratings, config):
    rows = current(ratings)
    if not rows:
        return [note('strength', 'info', 'No results yet', 'The first finished generation gives the first score against the champion.')]
    champion, last = rows[-1].get('anchor') or 'the champion', rows[-WINDOW:]
    score, se, games = pooled(last)
    lo, hi = score - Z * se, score + Z * se
    span = f'the last {len(last)} generations' if len(last) > 1 else 'its only generation so far'
    text = f'{points(score)} ± {100 * Z * se:.1f} over {span} ({games:,} games).'
    compare = dict(kind='compare', label='Play a decisive match')
    if lo > .5:
        out = [note('strength', 'good', f'Ahead of the champion {champion}', text, **compare)]
    elif hi < .5:
        out = [note('strength', 'problem', f'Behind the champion {champion}', text + ' New games are made by a weaker player than the one it started from.',
                    kind='settings', label='Change settings')]
    else:
        out = [note('strength', 'info', f'Level with the champion {champion}', text + ' That range includes 50%, so neither is shown to be stronger.', **compare)]
    if len(rows) < WINDOW:
        missing = WINDOW - len(rows)
        out.append(note('trend', 'info', 'Too early to see a trend',
                        f'{missing} more generation{"s" if missing > 1 else ""} against {champion} will show whether it is improving. '
                        f'A single generation can be off by {100 * Z * error(rows[-1]):.0f} points by luck.'))
        return out
    recent = rows[-2 * WINDOW:]
    gain, gain_se = slope(recent)
    per_ten = f'{10 * gain * 100:+.1f} ± {10 * Z * gain_se * 100:.1f} points per ten generations'.replace('-', '−')
    if gain - Z * gain_se > 0:
        out.append(note('trend', 'good', 'Still getting stronger', f'{per_ten}, over the last {len(recent)}. Keep it running.'))
    elif gain + Z * gain_se < 0:
        out.append(note('trend', 'problem', 'Getting weaker', f'{per_ten}, over the last {len(recent)}. Consider going back to an earlier generation or smaller steps.',
                        kind='settings', label='Change settings'))
    else:
        out.append(note('trend', 'watch' if len(recent) >= 2 * WINDOW else 'info', 'No measurable progress lately' if len(recent) >= 2 * WINDOW else 'No clear trend yet',
                        f'{per_ten}, over the last {len(recent)}. The range includes zero' + ('. More of the same may add little; a change of settings or opponents is worth trying.'
                                                                                              if len(recent) >= 2 * WINDOW else '; more generations will narrow it.'),
                        **(dict(kind='settings', label='Change settings') if len(recent) >= 2 * WINDOW else {})))
    return out


def judgement(ratings, config):
    rows = ratings[-WINDOW:]
    loss, constant, train = mean(column(rows, 'value_loss')), mean(column(rows, 'value_constant')), mean(column(rows, 'train_value_loss'))
    sign = mean(column(rows, 'value_sign'))
    if loss is None:
        return []
    right = f' It names the winner in {100 * sign:.0f}% of the positions.' if sign is not None else ''
    if constant:
        explained = 1 - loss / constant
        text = (f'On games it has not learned from, its judgement of a position accounts for {100 * max(0, explained):.0f}% of how the results vary '
                f'(0% is guessing).{right}')
        level, title = ('good', 'Judges positions well') if explained >= .4 else ('info', 'Judges positions fairly') if explained >= .15 \
            else ('watch', 'Hardly judges positions better than guessing')
    else:
        text = f'Its error on games it has not learned from is {loss:.3f}.{right}'
        level, title = ('info', 'Position judgement')
    if config.get('value_lambda') == 1 and train and train < .6 * loss:
        level, title = 'watch', 'Remembers games instead of judging them'
        text += f' On games it has just learned from the error is only {train:.3f} against {loss:.3f}: teach it fewer decisions per game, or turn the boards.'
        return [note('judgement', level, title, text, kind='settings', label='Change settings')]
    return [note('judgement', level, title, text)]


def steps(ratings, config):
    kl, target = mean(column(ratings[-5:], 'kl')), config.get('target_kl')
    if kl is None or not target:
        return []
    share = kl / target
    text = f'Each generation moves its play by {kl:.4f} (KL), against a limit of {target:g}.'
    if share > 1:
        return [note('steps', 'watch', 'Learning steps are too large', text + ' It overshoots: a lower learning rate is safer.', kind='settings', label='Change settings')]
    if share < .05:
        return [note('steps', 'watch', 'Learning steps are very small', text + ' It barely changes; a higher learning rate would use the games better.',
                     kind='settings', label='Change settings')]
    return [note('steps', 'good', 'Learning steps are a healthy size', text)]


def decisiveness(ratings, config):
    values = column(ratings, 'entropy')
    if len(values) < 6:
        return []
    first, last = mean(values[:3]), mean(values[-5:])
    text = f'Spread of its move choices (entropy): {first:.2f} at the start, {last:.2f} now.'
    if last < .05 or last < .25 * first:
        return [note('decisiveness', 'watch', 'Play has become very narrow', text + ' It may stop discovering new ideas: raise the entropy bonus or the self-play temperature.',
                     kind='settings', label='Change settings')]
    return [note('decisiveness', 'info', 'Still tries different moves', text)]


def weak_spots(ratings, config):
    out = []
    recent = ratings[-2 * WINDOW:]
    modes = {m: v['champion'] for m, v in by_mode(recent).items() if v.get('champion', {}).get('games', 0) >= 48}
    if len(modes) > 1:
        worst = min(modes, key=lambda m: modes[m]['score'])
        rest = [modes[m] for m in modes if m != worst]
        games = sum(m['games'] for m in rest)
        others = sum(m['score'] * m['games'] for m in rest) / games
        spread = sqrt(.25 / modes[worst]['games'] + .25 / games)
        if others - modes[worst]['score'] > 2.4 * spread:          # 2.4, not 1.96: the worst of three was picked
            out.append(note('modes', 'watch', f'{worst} is the weakest mode',
                            f'{points(modes[worst]["score"])} against the champion, {points(others)} in the other modes.', kind='settings', label='Play it more often'))
        else:
            out.append(note('modes', 'good', 'No weak game mode', 'Against the champion, ' + ', '.join(f'{m} {100 * v["score"]:.0f}%' for m, v in modes.items())
                            + ': no mode is clearly behind the others.'))
    hard = [o for o in opponents(recent) if o['kind'] == 'league' and o['games'] >= 30 and o['score'] + 2.4 * .5 / sqrt(o['games']) < .5]
    for o in hard[:2]:
        out.append(note(f'opponent:{o["name"]}', 'watch', 'Loses to a league opponent', f'{points(o["score"])} over {o["games"]:,} games (95% range {points(o["lo"])}–{points(o["hi"])}).',
                        opponent=o['name']))
    play = by_mode(ratings[-WINDOW:]).get('Domination', {}).get('selfplay')
    if play and play['capped'] > .5:
        out.append(note('capped', 'info', 'Many Domination games run out of turns',
                        f'{100 * play["capped"]:.0f}% of its Domination self-play ends at the turn cap instead of by conquest, so the score decides them.',
                        kind='settings', label='Raise the turn cap'))
    return out


def promotion(ratings, config, promotions):
    if config.get('trigger_score', .55) >= 1:
        return [note('promotion', 'info', 'Promotion tests are switched off', 'The champion stays the same however well the run scores. A match of your own decides whether '
                     'the new model is stronger.', kind='compare', label='Play a decisive match')]
    if not promotions:
        return [note('promotion', 'info', 'No promotion test yet', f'One starts when a generation scores {100 * config.get("trigger_score", .55):.0f}% or more against the champion.')]
    last = promotions[-1]
    v = last['verdict']
    if v['status'] == 'PASS':
        return [note('promotion', 'good', f'{last["candidate"]} became champion', f'{points(v["score"])} over {v["pairs"]} pairs of games against {last["anchor"]}.')]
    return [note('promotion', 'info', f'{last["candidate"]} did not pass its promotion test',
                 f'{points(v["score"])} over {v["pairs"]} pairs against {last["anchor"]}: ' + ('ahead, but not by enough to rule out luck.' if v['score'] > .5 else 'not ahead.'))]


def pace(ratings, config, last):
    out = []
    seconds = column(ratings, 'seconds')
    if len(seconds) >= 8:
        usual, now = sorted(seconds)[len(seconds) // 2], mean(seconds[-3:])
        times = ratings[-1].get('times') or {}
        slowest = max(times, key=times.get) if times else None
        share = f' {STAGES.get(slowest, slowest)} takes {100 * times[slowest] / max(1e-9, sum(times.values())):.0f}% of the time.' if slowest else ''
        minutes = f'{now / 60:.1f} minutes per generation lately, {usual / 60:.1f} usually.'
        if now > 1.5 * usual:
            out.append(note('pace', 'watch', 'Slower than usual', minutes + ' Other programs may be using the processor.' + share))
        else:
            out.append(note('pace', 'good', 'Running at its usual speed', minutes + share))
    free = last.get('free_bytes')
    if number(free) and free < 1.5 * config.get('min_free_gb', 5) * 1024 ** 3:
        out.append(note('disk', 'problem', 'The disk is nearly full', f'{free / 1024 ** 3:.1f} GB were free at the last generation; the run stops below {config.get("min_free_gb", 5):g} GB.'))
    return out


def headline(notes):
    by = {n['id']: n for n in notes}
    a, b = by['strength'], by.get('trend')
    if a['title'] == 'No results yet':
        return 'Waiting for the first result'
    second = {'Still getting stronger': 'and still getting stronger', 'Getting weaker': 'and getting weaker', 'No measurable progress lately': 'but no longer gaining' if a['level'] == 'good'
              else 'with no measurable progress', 'No clear trend yet': 'with no clear trend yet', 'Too early to see a trend': 'though it is early'}.get(b['title'] if b else '', '')
    return f'{a["title"]}{", " + second if second else ""}'


def analyse(state, config):
    """Everything the Analysis page says about a run. ``config``: its complete recipe."""
    ratings, promotions = state.get('ratings', []), state.get('promotions', [])
    notes = strength(ratings, config)
    if ratings:
        notes += (judgement(ratings, config) + steps(ratings, config) + decisiveness(ratings, config) + weak_spots(ratings, config)
                  + promotion(ratings, config, promotions) + pace(ratings, config, state.get('last') or {}))
    rank = dict(problem=0, watch=1, good=2, info=3)
    ordered = [n for n in notes if n['id'] in ('strength', 'trend')] + sorted((n for n in notes if n['id'] not in ('strength', 'trend')), key=lambda n: rank[n['level']])
    return dict(headline=headline(notes), notes=ordered, sheet=sheet(ratings, promotions),
                recent=dict(generations=min(len(ratings), 2 * WINDOW), opponents=opponents(ratings[-2 * WINDOW:]), modes=by_mode(ratings[-2 * WINDOW:])),
                all=dict(generations=len(ratings), opponents=opponents(ratings), modes=by_mode(ratings)))
