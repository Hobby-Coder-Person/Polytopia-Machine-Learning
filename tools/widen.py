"""Grow a model's width by distillation: a fresh, wider network learns to play exactly like it.

Width cannot grow inside a run (depth can). This records positions from the
teacher's own games (self-play, persona games, games against one Crazy bot and
free-for-alls against three, on 11×11 and 14×14), then trains a fresh
``--width``×``--blocks`` student on ``--host``'s GPU to match the teacher's full
move distribution (KL) and value on every position. A board size is one dataset;
the sizes alternate. The student is then checked: agreement with the teacher on
held-out positions, seat-reversed pairs against the teacher, and games
against the bot.

  python tools/widen.py --teacher MODEL.pt [--width 96 --blocks 6] [--games 300] [--out models/league/wide.pt]
"""
import argparse
import os
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import torch  # noqa: E402

from polylearn import loop, strategy  # noqa: E402
from polylearn.arena import Game, Policy, tribe_pool, tribes_for, seed_of  # noqa: E402
from polylearn.encoding import Rollout  # noqa: E402
from polylearn.model import fresh, load, masked_log_softmax, parameter_count, save  # noqa: E402
from polylearn import ppo  # noqa: E402
from polylearn.recipes import CLASSIC, RECIPE, validate  # noqa: E402
from polylearn.remote import teach_remote  # noqa: E402


def positions(arena, teacher, cfg, size, games, seed):
    """Teacher games on one board size; every teacher-network seat is recorded."""
    pool = tribe_pool('all')
    rng = np.random.default_rng(seed)
    policies = {'t': Policy(teacher, 1.0, 't'), 'p': Policy(teacher, 1.0, 'p')}
    batch = []
    for i in range(games):
        s = seed_of(seed, 70, size, i)
        kind = i % 4
        if kind == 0:      # self-play
            batch.append(Game(i, s, tribes_for(s, pool), {1: 't', 2: 't'}, record=(1, 2), mode=2, turns=50, size=size))
        elif kind == 1:    # against a persona copy (both seats recorded: the targets are the teacher's own outputs)
            batch.append(Game(i, s, tribes_for(s, pool), {1: 't', 2: 'p'}, record=(1, 2), mode=2, turns=50, size=size,
                              persona={2: strategy.persona(rng)}))
        elif kind == 2:    # one Crazy bot
            batch.append(loop.bot_game(i, s, pool, 't', dict(cfg, bot_players=1), 2, 50, 3, size, record=(1,)))
        else:              # three Crazy bots
            batch.append(loop.bot_game(i, s, pool, 't', dict(cfg, bot_players=3), 2, 60, 3, size, record=(1,)))
    rollout = Rollout()
    arena.play(batch, policies, rollout=rollout)
    return rollout.finish()


@torch.no_grad()
def agreement(student, teacher, data, minibatch=2048):
    hits = kl = n = 0.0
    for start in range(0, len(data['action']), minibatch):
        index = np.arange(start, min(len(data['action']), start + minibatch))
        planes, scalars, features, mask = ppo.batch(data, index)
        tl, _ = teacher(planes, scalars, features, mask)
        sl, _ = student(planes, scalars, features, mask)
        tp, sp = masked_log_softmax(tl, mask), masked_log_softmax(sl, mask)
        kl += (tp.exp() * (tp - sp)).masked_fill(~mask, 0).sum(-1).sum().item()
        hits += (tl.argmax(-1) == sl.argmax(-1)).sum().item()
        n += len(index)
    return hits / n, kl / n


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--teacher', required=True)
    ap.add_argument('--width', type=int, default=96)
    ap.add_argument('--blocks', type=int, default=6)
    ap.add_argument('--games', type=int, default=300, help='per board size')
    ap.add_argument('--epochs', type=int, default=4, help='per size, per phase')
    ap.add_argument('--lr', type=float, default=1e-3)
    ap.add_argument('--host', default=os.environ.get('POLYTOPIA_GPU_HOST', ''), help='ssh host with a CUDA GPU (polylearn/remote.py)')
    ap.add_argument('--seed', type=int, default=8080)
    ap.add_argument('--workers', type=int, default=4)
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    if not a.host:
        ap.error('give --host (an ssh host with a CUDA GPU) or set POLYTOPIA_GPU_HOST')
    torch.set_num_threads(3)
    teacher, _ = load(a.teacher)
    cfg = validate(dict(seed=a.seed, workers=a.workers, cores=8, envs_per_worker=24, minibatch=1024, lr=a.lr), dict(RECIPE, **CLASSIC, seed=None))
    report = dict(teacher=a.teacher, shape=f'{a.width}x{a.blocks}')
    started = time.perf_counter()
    data, held = {}, {}
    with loop.open_arena(cfg, a.seed) as arena:
        for size in (11, 14):
            data[size] = positions(arena, teacher, cfg, size, a.games, a.seed)
            held[size] = positions(arena, teacher, cfg, size, max(8, a.games // 10), a.seed + 1)
            print(f'{size}x{size}: {len(data[size]["action"]):,} positions, {len(held[size]["action"]):,} held out '
                  f'({time.perf_counter() - started:.0f}s)', flush=True)
    student = fresh(a.seed, width=a.width, blocks=a.blocks)
    print(f'Student {a.width}x{a.blocks}: {parameter_count(student):,} parameters (teacher {parameter_count(teacher):,})', flush=True)
    history = []
    for phase, lr in ((1, a.lr), (2, a.lr / 3)):
        for size in (11, 14):
            h = teach_remote(a.host, student, teacher, data[size], dict(cfg, lr=lr), a.epochs, a.seed + phase * 10 + size,
                             log=lambda m: print(f'  phase {phase} {size}x{size}: {m}', flush=True))
            history.append(dict(phase=phase, size=size, lr=lr, epochs=h))
    report['history'] = history
    for size in (11, 14):
        acc, kl = agreement(student.eval(), teacher, held[size])
        report[f'held_{size}'] = dict(agreement=acc, kl=kl)
        print(f'Held-out {size}x{size}: agreement with the teacher {acc:.1%}, KL {kl:.4f}', flush=True)
    sha = save(student, a.out, kind='widened', teacher=a.teacher, shape=report['shape'])
    print(f'Saved {a.out} ({sha[:12]})', flush=True)
    # Strength checks: seat-reversed pairs against the teacher, and the bot.
    with loop.open_arena(cfg, a.seed + 5) as arena:
        scores, _ = loop.match(arena, student, teacher, 48, dict(cfg, modes='2'), a.seed, loop.TELEMETRY, 1)
        bot, _ = loop.bot_match(arena, student, 96, 3, dict(cfg, modes='2'), a.seed, 1)
    report.update(vs_teacher=float(np.mean(scores)), vs_teacher_games=len(scores), vs_crazy=float(np.mean(bot)), crazy_games=len(bot))
    print(f'Student against teacher: {np.mean(scores):.1%} over {len(scores)} games; against Crazy: {np.mean(bot):.1%} over {len(bot)}', flush=True)
    Path(str(a.out).replace('.pt', '.json')).write_text(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
