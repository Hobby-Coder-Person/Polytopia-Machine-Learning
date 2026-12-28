"""Strength against the built-in bot: several models on the same games, plain and with turn search.

Every model plays the same seeded Domination games against the bot (seat 2) at
``--difficulty``. With ``--k`` > 0 the same games are replayed with turn search.
Results go to ``--out`` as JSON with Wilson intervals.

  python tools/strength_eval.py NAME=MODEL.pt [NAME=MODEL.pt ...] [--games 48] [--difficulty 3] [--k 8]
         [--bots 1] [--size 11] [--tribes regular] [--turns 50]

``--bots 3`` plays each game against three bots at once (free for all).
"""
import argparse
import json
import math
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import torch  # noqa: E402

from polylearn import loop  # noqa: E402
from polylearn.arena import Policy  # noqa: E402
from polylearn.model import load  # noqa: E402
from polylearn.recipes import CLASSIC, RECIPE, validate  # noqa: E402
from polylearn.search import TurnSearch, bot_games  # noqa: E402
from polylearn.strategy import candidate_codes  # noqa: E402


def wilson(scores):
    n = len(scores)
    if not n:
        return None, None, None
    p = float(np.mean(scores))
    z = 1.96
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return p, max(0.0, centre - half), min(1.0, centre + half)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('models', nargs='+', help='NAME=PATH')
    ap.add_argument('--games', type=int, default=48)
    ap.add_argument('--difficulty', type=int, default=3)
    ap.add_argument('--k', type=int, default=8)
    ap.add_argument('--seed', type=int, default=20261005)
    ap.add_argument('--workers', type=int, default=3)
    ap.add_argument('--bots', type=int, default=1)
    ap.add_argument('--size', type=int, default=11)
    ap.add_argument('--tribes', default='regular')
    ap.add_argument('--turns', type=int, default=50)
    ap.add_argument('--threads', type=int, default=3)
    ap.add_argument('--players', type=int, default=0, help='play (without search) in this many single-threaded processes; 0: one process')
    ap.add_argument('--strategic', action='store_true',
                    help='search candidates follow the candidate strategy codes in turn (none first), scored by V(state, code)')
    ap.add_argument('--personas', type=float, default=0.0, help='fraction of sampled search candidates that play a random style')
    ap.add_argument('--plain', action=argparse.BooleanOptionalAction, default=True, help='also play without search')
    ap.add_argument('--out', default=str(ROOT / 'reports/strength_eval.json'))
    a = ap.parse_args()
    torch.set_num_threads(a.threads)
    cfg = validate(dict(modes='2', seed=a.seed, workers=a.workers, players=a.players, cores=max(6, a.workers + 1), envs_per_worker=max(1, a.games // a.workers),
                        bot_players=a.bots, tribes=a.tribes, domination_turns=a.turns), dict(RECIPE, **CLASSIC, seed=None))
    games = bot_games(cfg, a.games, a.difficulty, a.seed, size=a.size)
    rows = []
    for spec in a.models:
        name, path = spec.split('=', 1)
        model, _ = load(path)
        row = dict(name=name, model=path, games=a.games, difficulty=a.difficulty, bots=a.bots, size=a.size, tribes=a.tribes, turns=a.turns)
        started = time.perf_counter()
        if a.plain:
            with loop.open_arena(cfg, a.seed) as arena:
                plain = arena.play(games, {'model': Policy(model, cfg['match_temperature'], 'model')})
            p, lo, hi = wilson([r.score1 for r in plain])
            row['plain'] = dict(score=p, lo=lo, hi=hi, wins=int(sum(r.score1 == 1 for r in plain)),
                                conquest=float(np.mean([r.ending == 'conquest' for r in plain])), seconds=time.perf_counter() - started)
        if a.k:
            started = time.perf_counter()
            codes = candidate_codes(True)[1] if a.strategic else None
            with TurnSearch(model, cfg, k=a.k, workers=a.workers, seed=a.seed, strategies=codes,
                            personas=a.personas) as search:
                searched = search.play(games)
            p, lo, hi = wilson([r.score1 for r in searched])
            row['search'] = dict(k=a.k, strategic=a.strategic, personas=a.personas, score=p, lo=lo, hi=hi, wins=int(sum(r.score1 == 1 for r in searched)),
                                 conquest=float(np.mean([r.ending == 'conquest' for r in searched])), seconds=time.perf_counter() - started)
        rows.append(row)
        print(json.dumps(row), flush=True)
    Path(a.out).write_text(json.dumps(dict(rows=rows, note='Domination 11x11, 50-turn cap, regular tribes; same seeds for every model; '
                                                         'bot plays seat 2; both seats share the difficulty handicap.'), indent=2))


if __name__ == '__main__':
    main()
