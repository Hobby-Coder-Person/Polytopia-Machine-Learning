"""Teach one network to play like a stronger, slower one (such as a tools/ensemble.py file).

Every round the student plays games with the recipe's mix of opponents, and learns the teacher's move
probabilities on every decision it met (its own positions, not the teacher's: DAgger) while its critic
learns the results. The learning rate falls over the rounds.

  python tools/distill_ensemble.py TEACHER.pt STUDENT.pt OUT.pt [--rounds 4] [--games 240] [--players 14] [--config RUN/config.json]

OUT.pt is rewritten after every round.
"""
import argparse
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from polylearn import loop, ppo  # noqa: E402
from polylearn.encoding import subset  # noqa: E402
from polylearn.model import FEATURES, load, save, upgrade  # noqa: E402
from polylearn.recipes import RECIPE, validate  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('teacher'); ap.add_argument('student'); ap.add_argument('out')
    ap.add_argument('--rounds', type=int, default=4)
    ap.add_argument('--games', type=int, default=240)
    ap.add_argument('--epochs', type=int, default=2)
    ap.add_argument('--lr', type=float, default=5e-4)
    ap.add_argument('--share', type=float, default=0.5, help='share of the decisions to learn from')
    ap.add_argument('--players', type=int, default=14)
    ap.add_argument('--seed', type=int, default=20261223)
    ap.add_argument('--config', help='a run config.json whose game mix to play (default: the recipe)')
    a = ap.parse_args()
    base = json.loads(Path(a.config).read_text()) if a.config else {}
    cfg = validate(dict({k: v for k, v in base.items() if k in RECIPE}, games=a.games, league_fraction=0.0, ffa_league=0.0, shaping=0.0,
                        city_shaping=0.0, lead_reward=False, players=a.players, seed=a.seed), dict(RECIPE, seed=None))
    (teacher, _), (student, _) = load(a.teacher), load(a.student)
    if not set(FEATURES) <= set(student.config['features']):
        upgrade(student)
    history = []
    for k in range(a.rounds):
        started = time.time()
        with loop.open_arena(cfg, a.seed + k) as arena:
            data, finals, stats = loop.selfplay(arena, student, cfg, a.seed + k, k)
        _, _, result = ppo.targets(data, finals, 0.0, 1.0, 0.0, 0.0, False)
        some = np.random.default_rng(a.seed + k).random(len(result)) < a.share
        data = subset(data, some)
        lr = a.lr * (1 - 0.8 * k / max(1, a.rounds - 1))
        rows = ppo.train(student, ppo.optimizer_for(student, lr), data, np.zeros(len(data['action']), np.float32), result[some], epochs=a.epochs,
                         minibatch=512, value_coef=0.25, value_share=0.1, entropy_coef=0.0, target_kl=0.0, seed=a.seed + k, teacher=teacher,
                         teacher_coef=1.0, processes=a.players)
        history.append(dict(round=k + 1, games=stats['games'], decisions=len(data['action']), kl=[r['teacher_kl'] for r in rows]))
        save(student, a.out, kind='distilled', teacher=Path(a.teacher).name, student=Path(a.student).name, history=history, shaping=0.0,
             city_shaping=0.0, created=time.time())
        print(f'round {k + 1}: {stats["games"]} games, KL to the teacher {" -> ".join(f"{r:.4f}" for r in history[-1]["kl"])}, {time.time() - started:.0f}s', flush=True)


if __name__ == '__main__':
    main()
