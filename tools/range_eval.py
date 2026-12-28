"""Range: how well models play across the game's settings, against the built-in bot.

Every model plays the same seeded games in each cell of a grid (map size x number of
bots x game mode, all 16 tribes) against the bot at ``--difficulty`` (default Crazy);
the bot plays every other seat. The range score is the mean of the cell scores, so a
model that is strong on 11x11 duels only scores low.

  python tools/range_eval.py NAME=MODEL.pt [NAME=MODEL.pt ...] [--games 24] [--cells all|duel11,ffa4_14,...]
         [--difficulty 3] [--workers 6] [--out reports/range_eval.json]

Cells (name: map size, bots, mode, turn cap):
"""
import argparse
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import torch  # noqa: E402

from polylearn import loop  # noqa: E402
from polylearn.arena import MODES, Policy, seed_of, tribe_pool  # noqa: E402
from polylearn.model import load  # noqa: E402
from polylearn.recipes import CLASSIC, RECIPE, validate  # noqa: E402
from polylearn.search import TurnSearch  # noqa: E402

# name: (map size, bots, mode, turn cap)
CELLS = {
    'duel11': (11, 1, 2, 50),          # the reference setting: 1v1 Domination on 11x11
    'duel16': (16, 1, 2, 60),
    'duel20': (20, 1, 2, 70),
    'ffa3_14': (14, 2, 2, 60),         # three players
    'ffa4_14': (14, 3, 2, 60),         # the README's 1 vs 3 bots
    'ffa6_18': (18, 5, 2, 75),
    'perfection11': (11, 1, 1, 30),
    'glory14': (14, 1, 3, 60),
}
__doc__ += '\n'.join(f'  {k:13} {s}x{s}, {b} bot{"s" * (b > 1)}, {MODES[m]}, {t} turns' for k, (s, b, m, t) in CELLS.items())
KIND = 41          # seed stream (disjoint from training and the other tools)


def wilson(scores):
    n = len(scores)
    if not n:
        return None, None, None
    p, z = float(np.mean(scores)), 1.96
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return p, max(0.0, centre - half), min(1.0, centre + half)


def games_for(cells, n, difficulty, seed, tribes):
    """The same seeded games for every model: ``n`` per cell, cells in order."""
    base = validate(dict(CLASSIC, tribes=tribes, seed=seed), dict(RECIPE, seed=None))
    pool = tribe_pool(tribes)
    out, index = [], 0
    for name in cells:
        c = list(CELLS).index(name)          # a cell keeps its seeds whichever cells are selected
        size, bots, mode, turns = CELLS[name]
        cfg = dict(base, bot_players=bots, bot_extra_turns=0)
        for i in range(n):
            game = loop.bot_game(index, seed_of(seed, KIND, c, i), pool, 'model', cfg, mode, turns, difficulty, size)
            out.append((name, game))
            index += 1
    return base, out


def summary(rows, cells):
    table = {}
    for name in cells:
        scores = [r.score1 for cell, r in rows if cell == name]
        p, lo, hi = wilson(scores)
        table[name] = dict(score=p, lo=lo, hi=hi, games=len(scores), wins=int(sum(s == 1 for s in scores)),
                           conquest=float(np.mean([r.ending == 'conquest' for cell, r in rows if cell == name])) if scores else None)
    valid = [v['score'] for v in table.values() if v['score'] is not None]
    return dict(range_score=float(np.mean(valid)) if valid else None, cells=table)


def report(name, how, table, seconds):
    cells_text = ' · '.join(f'{k} {v["score"]:.0%}' for k, v in table['cells'].items())
    print(f'{name} ({how}): range {table["range_score"]:.1%} ({cells_text}) in {seconds}s', flush=True)


def main():
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('models', nargs='+', help='NAME=PATH')
    ap.add_argument('--games', type=int, default=24, help='games per cell')
    ap.add_argument('--cells', default='all', help='comma list of cell names, or all')
    ap.add_argument('--difficulty', type=int, default=3)
    ap.add_argument('--tribes', default='all')
    ap.add_argument('--seed', type=int, default=20261008)
    ap.add_argument('--workers', type=int, default=6)
    ap.add_argument('--threads', type=int, default=4)
    ap.add_argument('--players', type=int, default=0, help='play in this many single-threaded processes (polylearn/fleet.py; 14 is about 2.7x faster on a 14-core CPU); 0: one process')
    ap.add_argument('--k', type=int, default=0, help='also play with turn search of k plans (slow)')
    ap.add_argument('--personas', type=float, default=0.3, help='share of sampled search plans played in a random style')
    ap.add_argument('--plain', action=argparse.BooleanOptionalAction, default=True, help='play without search too')
    ap.add_argument('--margin', type=float, default=0.2, help='score margin a sampled search plan needs over the greedy one')
    ap.add_argument('--search-temperature', type=float, default=1.0, help='temperature of the sampled search plans')
    ap.add_argument('--temperature', type=float, default=None, help='play temperature (default: the recipe match_temperature, 0.5; 0 = greedy)')
    ap.add_argument('--out', default=str(ROOT / 'reports/range_eval.json'))
    a = ap.parse_args()
    cells = list(CELLS) if a.cells == 'all' else [c.strip() for c in a.cells.split(',') if c.strip()]
    unknown = [c for c in cells if c not in CELLS]
    if unknown:
        raise SystemExit(f'unknown cells {unknown}; choose from {", ".join(CELLS)}')
    torch.set_num_threads(a.threads)
    cfg, games = games_for(cells, a.games, a.difficulty, a.seed, a.tribes)
    temperature = cfg['match_temperature'] if a.temperature is None else a.temperature
    cfg = dict(cfg, workers=a.workers, players=a.players, player_envs=6, envs_per_worker=max(1, -(-len(games) // a.workers)))
    out = dict(cells={k: dict(zip(('size', 'bots', 'mode', 'turns'), CELLS[k])) for k in cells}, games_per_cell=a.games,
               difficulty=a.difficulty, tribes=a.tribes, seed=a.seed, temperature=temperature, models=[])
    for spec in a.models:
        name, path = spec.split('=', 1)
        model, _ = load(path)
        started = time.perf_counter()
        row = dict(name=name, model=path)
        if a.plain:
            with loop.open_arena(cfg, a.seed) as arena:
                results = arena.play([g for _, g in games], {'model': Policy(model, temperature, 'model')})
            by_index = {r.index: r for r in results}
            rows = [(cell, by_index[g.index]) for cell, g in games if g.index in by_index]
            row.update(seconds=round(time.perf_counter() - started), plain=summary(rows, cells))
            report(name, 'plain', row['plain'], row['seconds'])
        if a.k:
            started = time.perf_counter()
            searched = []
            for cell in cells:              # TurnSearch plays one map size at a time
                batch = [g for c, g in games if c == cell]
                with TurnSearch(model, cfg, k=a.k, workers=a.workers, size=CELLS[cell][0], seed=a.seed, personas=a.personas,
                                margin=a.margin, temperature=a.search_temperature) as search:
                    searched += [(cell, r) for r in search.play(batch)]
            row['search'] = dict(k=a.k, margin=a.margin, personas=a.personas, search_temperature=a.search_temperature,
                                 **summary(searched, cells), seconds=round(time.perf_counter() - started))
            report(name, f'search k={a.k}', row['search'], row['search']['seconds'])
        out['models'].append(row)
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(out, indent=2))


if __name__ == '__main__':
    main()
