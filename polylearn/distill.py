"""Search distillation (expert iteration): teach the network what its own turn search plays.

Turn search (search.py) samples ``k`` plans per turn on the real engine and keeps the
best; against three Crazy bots it lifted g16 from 37.5% to 60.4%. This job plays
search games against the built-in bot, records every decision of the plans the
search chose (the label is the chosen action, the value target the shaped return),
and trains the network on them (on ``--host``'s GPU when given). Each round
measures the result without search on fresh games against the same bots,
next to the starting model.

Games mix ``--duel`` 1-vs-1 games on ``--size`` and ``--ffa`` games against
``--bots`` bots on ``--ffa-size`` (free for all).

  python polylearn/distill.py --init MODEL.pt [--rounds 2] [--duel 120] [--ffa 120] [--k 8] [--host SSH_HOST]
                              [--out models/league/distilled.pt]
"""
import argparse
from datetime import datetime
from pathlib import Path
import secrets
import sys
import time
import traceback

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = 'polylearn'   # noqa: A001

import numpy as np  # noqa: E402
import torch  # noqa: E402

from . import ROOT, loop, ppo  # noqa: E402
from .arena import Policy  # noqa: E402
from .encoding import Rollout  # noqa: E402
from .imitate import fit, merge, value_targets  # noqa: E402
from .jobs import Report, display  # noqa: E402
from .model import load, save  # noqa: E402
from .recipes import CLASSIC, RECIPE, validate  # noqa: E402
from .search import TurnSearch, bot_games  # noqa: E402

DISTILL, CHECK = 50, 51
CHUNK = 64
DEFAULTS = dict(rounds=2, duel=120, ffa=120, k=8, bots=3, ffa_size=14, ffa_turns=60, check=48, epochs=2, lr=1e-4,
                minibatch=1024, difficulty=3, host='', search_workers=4)


def games_for(c, kind, block, duel, ffa):
    duel_cfg = dict(c, bot_players=1)
    ffa_cfg = dict(c, bot_players=c['bots'], domination_turns=c['ffa_turns'])
    out = bot_games(duel_cfg, duel, c['difficulty'], c['seed'], block=block, kind=kind)
    more = bot_games(ffa_cfg, ffa, c['difficulty'], c['seed'], block=block, kind=kind + 100, size=c['ffa_size'])
    for k, g in enumerate(more):
        g.index = duel + k
    return out + more


def check(model, c, block, report):
    """Plain play (no search) against the bots on fresh games: (duel score, ffa score)."""
    games = games_for(c, CHECK, block, c['check'], c['check'])
    with loop.open_arena(dict(c, workers=c['search_workers'], envs_per_worker=max(1, len(games) // c['search_workers'])), c['seed']) as arena:
        results = arena.play(games, {'model': Policy(model, c['match_temperature'], 'model')})
    duel = [r.score1 for r in results if r.index < c['check']]
    ffa = [r.score1 for r in results if r.index >= c['check']]
    return float(np.mean(duel)), float(np.mean(ffa))


def run(c, report, out_path):
    model, _ = load(c['init'])
    base = check(model, c, 0, report)
    report.log(f'Start {display(c["init"])}: plain duel {base[0]:.1%}, 1v{c["bots"]} {base[1]:.1%} over {c["check"]}+{c["check"]} games')
    history = [dict(round=0, duel=base[0], ffa=base[1])]
    for rnd in range(1, c['rounds'] + 1):
        games = games_for(c, DISTILL, rnd, c['duel'], c['ffa'])
        started = time.perf_counter()
        torch.set_num_threads(3)
        results, parts = [], []
        with TurnSearch(model, c, k=c['k'], workers=c['search_workers'], size=c['size'], seed=c['seed'] + rnd) as search:
            for group in (games[:c['duel']], games[c['duel']:]):    # one dataset per board size
                rollout = Rollout()
                for start in range(0, len(group), CHUNK):        # bounded engine memory: k+1 episodes per game
                    chunk = group[start:start + CHUNK]
                    done_before = len(results)
                    results += search.play(chunk, rollout=rollout, progress=lambda done, total: report.stage(
                        f'Round {rnd}: search games {done_before + done}/{len(games)}', done_before + done, len(games), force=False))
                if len(rollout):
                    parts.append(rollout.finish())
            stats = dict(search.stats)
        finals = {(r.index, seat): (loop.result_value(r, seat, c), r.final_potential[seat], r.final_cities[seat])
                  for r in results for seat in (1, 2)}
        for data in parts:
            data['target'] = value_targets(data, finals, c)
        duel = np.mean([r.score1 for r in results if r.index < c['duel']])
        ffa = np.mean([r.score1 for r in results if r.index >= c['duel']]) if c['ffa'] else float('nan')
        report.log(f'Round {rnd}: {len(results)} search games (k={c["k"]}) in {time.perf_counter() - started:.0f}s: '
                   f'duel {duel:.1%}, 1v{c["bots"]} {ffa:.1%}; {sum(len(d["action"]) for d in parts):,} decisions; plans changed '
                   f'{stats["changed"] / max(1, stats["turns"]):.0%} of turns')
        fitted = []
        for epoch in range(c['epochs']):                       # alternate the board sizes, one pass each per epoch
            for k, data in enumerate(parts):
                if c['host']:
                    from .remote import fit_remote
                    fitted += fit_remote(c['host'], model, data, c, 1, c['seed'] + rnd * 100 + epoch * 10 + k, log=report.log)
                else:
                    torch.set_num_threads(6)
                    fitted += fit(model, ppo.optimizer_for(model, c['lr']), data, c, 1, c['seed'] + rnd * 100 + epoch * 10 + k)
        after = check(model, c, rnd, report)
        report.log(f'Round {rnd}: plain duel {after[0]:.1%} (start {base[0]:.1%}), 1v{c["bots"]} {after[1]:.1%} (start {base[1]:.1%})')
        history.append(dict(round=rnd, duel=after[0], ffa=after[1], search_duel=float(duel), search_ffa=float(ffa), fit=fitted[-1]))
        report.status['history'] = history
        sha = save(model, out_path, kind='search-distillation', parent=display(c['init']), round=rnd, history=history)
        report.log(f'Saved {display(out_path)} ({sha[:12]})')
        report.save()
    return dict(model=display(out_path), history=history)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for key, value in {**DEFAULTS, 'size': 11, 'tribes': 'regular', 'seed': None}.items():
        kind = float if type(value) is float else str if type(value) is str else int
        ap.add_argument('--' + key.replace('_', '-'), dest=key, type=kind, default=value)
    ap.add_argument('--init', required=True)
    ap.add_argument('--out')
    ap.add_argument('--folder')
    a = vars(ap.parse_args(argv))
    stamp = f'{datetime.now():%Y%m%d_%H%M%S}'
    out = Path(a.pop('out') or ROOT / 'models' / f'distilled_{stamp}.pt')
    folder = Path(a.pop('folder') or ROOT / 'logs/manual' / f'distill_{stamp}_{secrets.token_hex(2)}')
    init = a.pop('init')
    extra = {k: a.pop(k) for k in list(DEFAULTS)}
    if a['seed'] is None:
        a['seed'] = secrets.randbelow(1_000_000_000)
    c = dict(validate(dict(a, cores=8, workers=4), dict(RECIPE, **CLASSIC, seed=None)), **extra, init=init)
    c['lr'], c['minibatch'] = extra['lr'], extra['minibatch']
    report = Report(folder, 'distill', c)
    try:
        report.status['result'] = run(c, report, out)
        report.status['status'] = 'finished'
    except Exception as error:  # noqa: BLE001
        report.status.update(status='failed', error=f'{type(error).__name__}: {error}')
        report.log(traceback.format_exc())
        raise
    finally:
        report.save()
    print(f'Outputs: {folder}')


if __name__ == '__main__':
    main()
