"""Is the network too small? Fit several shapes from scratch to the same external targets.

Records Crazy-AI-against-Crazy-AI games (both seats labelled with the AI's moves),
then trains each network shape from scratch on the same decisions (on ``--host``'s
GPU) and scores held-out games: move agreement with the AI, its log-likelihood and
the value loss against the game's shaped return. The AI's moves and the outcomes
are targets the network cannot make easier for itself, so a clearly better
held-out fit for a bigger shape means the current one lacks capacity.

  python tools/capacity_probe.py [--games 400] [--holdout 60] [--shapes 48x4,48x6,64x6,96x6] [--epochs 4] [--host SSH_HOST]  (default: $POLYTOPIA_GPU_HOST)
"""
import argparse
import os
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import torch  # noqa: E402

from polylearn import loop  # noqa: E402
from polylearn.imitate import IMITATE, collect, measure, value_targets  # noqa: E402
from polylearn.model import fresh, parameter_count  # noqa: E402
from polylearn.recipes import CLASSIC, RECIPE, validate  # noqa: E402
from polylearn.remote import fit_remote  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--games', type=int, default=400)
    ap.add_argument('--holdout', type=int, default=60)
    ap.add_argument('--shapes', default='48x4,48x6,64x6,96x6')
    ap.add_argument('--epochs', type=int, default=4)
    ap.add_argument('--lr', type=float, default=1e-3)
    ap.add_argument('--host', default=os.environ.get('POLYTOPIA_GPU_HOST', ''), help='ssh host with a CUDA GPU (polylearn/remote.py)')
    ap.add_argument('--seed', type=int, default=31337)
    ap.add_argument('--workers', type=int, default=4)
    ap.add_argument('--out', default=str(ROOT / 'reports/league/capacity_probe.json'))
    a = ap.parse_args()
    if not a.host:
        ap.error('give --host (an ssh host with a CUDA GPU) or set POLYTOPIA_GPU_HOST')
    torch.set_num_threads(3)
    c = dict(validate(dict(seed=a.seed, workers=a.workers, cores=8, envs_per_worker=24, tribes='regular'), dict(RECIPE, **CLASSIC, seed=None)),
             **dict(IMITATE, difficulty=3, lr=a.lr, minibatch=1024))
    started = time.perf_counter()
    with loop.open_arena(c, a.seed) as arena:
        train, finals, _ = collect(arena, c, a.games, 1, kind=60)
        train['target'] = value_targets(train, finals, c)
        hold, finals, _ = collect(arena, c, a.holdout, 2, kind=61)
        hold['target'] = value_targets(hold, finals, c)
    print(f'{len(train["action"]):,} training and {len(hold["action"]):,} held-out decisions in {time.perf_counter() - started:.0f}s', flush=True)
    rows = []
    for shape in a.shapes.split(','):
        width, blocks = map(int, shape.split('x'))
        model = fresh(a.seed, width=width, blocks=blocks)
        t = time.perf_counter()
        history = fit_remote(a.host, model, train, c, a.epochs, a.seed, log=lambda *_: None)
        held = measure(model, hold)
        row = dict(shape=shape, parameters=parameter_count(model), seconds=time.perf_counter() - t,
                   train_accuracy=history[-1]['accuracy'], held_accuracy=held['accuracy'], held_nll=held['nll'],
                   held_value_loss=held['value_loss'])
        rows.append(row)
        print(json.dumps(row), flush=True)
    Path(a.out).write_text(json.dumps(dict(rows=rows, games=a.games, holdout=a.holdout, epochs=a.epochs,
                                           decisions=len(train['action']), held_decisions=len(hold['action'])), indent=2))


if __name__ == '__main__':
    main()
