"""How a model plays: results and army make-up against the built-in bot or another model.

At every decision the model takes, the unit types of its own units (and of the
enemy units it can see) are counted from the observation planes. The summary
gives each unit type's share of those unit-decisions, so a model that only
builds catapults shows up at once. Results are split by tribe and by ending.

  python tools/profile_play.py MODEL.pt [--games 48] [--difficulty 3] [--opponent bot|MODEL.pt] [--size 11] [--bots 1]

``--bots N`` plays the model against N built-in bots at once (free for all; the model
wins only when it holds the last cities).
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import torch  # noqa: E402

from polylearn import loop, strategy  # noqa: E402
from polylearn.arena import TRIBE_NAMES, Game, Policy, tribe_pool, tribes_for, seed_of  # noqa: E402
from polylearn.encoding import INDEX  # noqa: E402
from polylearn.model import load  # noqa: E402
from polylearn.recipes import CLASSIC, RECIPE, validate  # noqa: E402

UNIT_NAMES = {1: 'scout', 2: 'warrior', 3: 'rider', 4: 'knight', 5: 'defender', 8: 'catapult', 9: 'archer',
              10: 'mindbender', 11: 'swordsman', 12: 'giant', 41: 'bombership', 42: 'scoutship',
              43: 'transportship', 44: 'rammership', 45: 'juggernaut', 37: 'dagger', 38: 'cloak', 40: 'pirate'}


class Profiler(Policy):
    """A Policy that also counts unit types in every observation it is asked about."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.own, self.enemy, self.late_own = Counter(), Counter(), Counter()

    def act(self, results, generator, personas=None):
        for r in results:
            planes = r['observation']['planes']
            types = planes[INDEX['unit_type']].astype(int)
            mine, theirs = planes[INDEX['unit_self']] > 0, planes[INDEX['unit_enemy']] > 0
            self.own.update(types[mine].tolist())
            self.enemy.update(types[theirs].tolist())
            if r.get('turn', 0) >= 15:
                self.late_own.update(types[mine].tolist())
        return super().act(results, generator, personas)


def shares(counter):
    total = sum(counter.values()) or 1
    return {UNIT_NAMES.get(k, f'unit{k}'): round(v / total, 3) for k, v in counter.most_common(12)}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('model')
    ap.add_argument('--opponent', default='bot')
    ap.add_argument('--games', type=int, default=48)
    ap.add_argument('--difficulty', type=int, default=3)
    ap.add_argument('--size', type=int, default=11)
    ap.add_argument('--tribes', default='regular')
    ap.add_argument('--mode', type=int, default=2)
    ap.add_argument('--turns', type=int, default=50)
    ap.add_argument('--seed', type=int, default=20261006)
    ap.add_argument('--workers', type=int, default=3)
    ap.add_argument('--temperature', type=float, default=0.5)
    ap.add_argument('--bots', type=int, default=1)
    ap.add_argument('--strategy', default='', help="model's strategy code: a candidate name (strategy.CANDIDATES) or 'auto'")
    ap.add_argument('--out')
    a = ap.parse_args()
    torch.set_num_threads(3)
    pool = tribe_pool(a.tribes)
    model, _ = load(a.model)
    policies = {'model': Profiler(model, a.temperature, 'model')}
    games = []
    for i in range(a.games):
        seed = seed_of(a.seed, 3, 0, i)
        if a.opponent == 'bot':
            seats = {1: 'model', 2: 'bot'}
        else:
            seats = {1 + i % 2: 'model', 2 - i % 2: 'other'}
        tribes = tribes_for(seed, pool)
        if a.bots > 1:
            seats.update({k: 'bot' for k in range(3, a.bots + 2)})
            tribes = [int(t) for t in np.random.default_rng(seed).choice(pool, a.bots + 1, replace=False)]
        model_seat = next(k for k, v in seats.items() if v == 'model')
        given = {}
        if a.strategy == 'auto':
            given = {model_seat: strategy.AUTO}
        elif a.strategy:
            given = {model_seat: strategy.code(strategy.CANDIDATES[a.strategy])}
        games.append(Game(i, seed, tribes, seats, strategy=given, difficulty=a.difficulty, mode=a.mode, turns=a.turns,
                          pair=i // 2))
    if a.opponent != 'bot':
        policies['other'] = Policy(load(a.opponent)[0], a.temperature, 'other')
    cfg = validate(dict(cores=max(6, a.workers + 2), workers=a.workers, envs_per_worker=max(1, (a.games + a.workers - 1) // a.workers), size=a.size), dict(RECIPE, **CLASSIC))
    with loop.open_arena(cfg, a.seed) as arena:
        results = arena.play(games, policies)
        choices = dict(arena.strategy_choices)
    score = lambda r: r.score1 if r.seats[1] == 'model' else 1 - r.score1   # noqa: E731
    by_tribe = {}
    for r in results:
        seat = 1 if r.seats[1] == 'model' else 2
        by_tribe.setdefault(TRIBE_NAMES[r.tribes[seat - 1]], []).append(score(r))
    endings = Counter((r.ending, score(r)) for r in results)
    out = dict(model=a.model, opponent=a.opponent, bots=a.bots, games=len(results), size=a.size, difficulty=a.difficulty,
               score=float(np.mean([score(r) for r in results])),
               avg_turns=float(np.mean([r.turns for r in results])),
               endings={f'{e}:{s}': n for (e, s), n in sorted(endings.items())},
               by_tribe={k: [round(float(np.mean(v)), 2), len(v)] for k, v in sorted(by_tribe.items(), key=lambda kv: np.mean(kv[1]))},
               own_units=shares(policies['model'].own), own_units_late=shares(policies['model'].late_own),
               enemy_units_seen=shares(policies['model'].enemy), strategy=a.strategy, strategy_choices=choices)
    print(json.dumps(out, indent=1))
    if a.out:
        Path(a.out).write_text(json.dumps(out, indent=1))


if __name__ == '__main__':
    main()
