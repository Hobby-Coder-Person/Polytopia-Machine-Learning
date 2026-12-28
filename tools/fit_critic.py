"""Give a model a critic that predicts who wins, without changing how it plays.

PPO's advantages come from the critic. Models trained with ``value_lambda`` 0 (every run before
December 2026) learned it from their own estimates half a turn ahead, and it predicts results worse than
a constant would. This plays games with the model, fits the value on the games' returns (all-new
inputs included, model.FEATURES) while a KL term holds the policy still, and saves the model. Held-out
games say how good the critic was before and is after.

  python tools/fit_critic.py MODEL.pt OUT.pt [--games 240] [--epochs 2] [--players 10] [--config RUN/config.json]
         [--shaping 0 --city-shaping 0]

With shaping 0 the critic predicts the result itself (-1 .. 1); start the training run with the same
``shaping`` and ``city_shaping``.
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

from polylearn import loop, ppo  # noqa: E402
from polylearn.encoding import subset  # noqa: E402
from polylearn.model import load, save, upgrade  # noqa: E402
from polylearn.recipes import RECIPE, validate  # noqa: E402


def predict(model, data, rows):
    """Values of the decisions ``rows`` (a mask)."""
    out = np.zeros(len(rows), np.float32)
    with torch.no_grad():
        for index in ppo.minibatches(data, len(rows), 1024, np.random.default_rng(0), rows):
            out[index] = model(*ppo.batch(data, index))[1].numpy()
    return out[rows]


def quality(value, target):
    """Held-out error, the error of a constant, and the correlation."""
    return dict(mse=float(np.mean((value - target) ** 2)), constant=float(np.var(target)),
                corr=float(np.corrcoef(value, target)[0, 1]) if value.std() > 0 else 0.0)


def refit(model, data, finals, cfg, share=0.05, epochs=2, holdout=0.2, seed=0, processes=0, log=print):
    """Fit ``model``'s critic in place on a ``share`` of the decisions (neighbouring decisions of a game are
    nearly the same example) of all but the ``holdout`` games. Returns (before, after) held-out quality."""
    rng = np.random.default_rng(seed)
    _, _, mc = ppo.targets(data, finals, cfg['shaping'], 1.0, cfg['city_shaping'], 0.0, cfg['lead_reward'])
    games = np.unique(data['game'])
    held = np.isin(data['game'], rng.choice(games, max(1, int(len(games) * holdout)), replace=False))
    some = rng.random(len(mc)) < share
    before = quality(predict(model, data, held & some), mc[held & some])
    log(f'before: {before}')
    with torch.no_grad():                    # the old scale (shaping, leads) is only in the way
        model.value[2].weight.zero_(); model.value[2].bias.fill_(float(mc[~held].mean()))
    train = some & ~held
    for row in ppo.fit_critic(model, subset(data, train), mc[train], epochs=epochs, seed=seed, processes=processes):
        log(f'epoch {row["epoch"]}: training error {row["value"]:.3f}, policy KL {row["teacher_kl"]:.4f}')
    after = quality(predict(model, data, held & some), mc[held & some])
    log(f'after: {after}')
    return before, after


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('model'); ap.add_argument('out')
    ap.add_argument('--games', type=int, default=240)
    ap.add_argument('--epochs', type=int, default=2)
    ap.add_argument('--share', type=float, default=0.05, help='share of the decisions to learn from: more memorises the games')
    ap.add_argument('--players', type=int, default=10)
    ap.add_argument('--threads', type=int, default=10)
    ap.add_argument('--shaping', type=float, default=0.0)
    ap.add_argument('--city-shaping', type=float, default=0.0)
    ap.add_argument('--seed', type=int, default=20261222)
    ap.add_argument('--config', help='a run config.json whose game mix to play (default: the recipe)')
    a = ap.parse_args()
    base = json.loads(Path(a.config).read_text()) if a.config else {}
    cfg = validate(dict({k: v for k, v in base.items() if k in RECIPE}, games=a.games, league_fraction=0.0, ffa_league=0.0, shaping=a.shaping,
                        city_shaping=a.city_shaping, lead_reward=False, players=a.players, seed=a.seed), dict(RECIPE, seed=None))
    model, meta = load(a.model)
    upgrade(model)
    started = time.time()
    with loop.open_arena(cfg, a.seed) as arena:
        data, finals, stats = loop.selfplay(arena, model, cfg, a.seed, 0)
    print(f'{stats["games"]} games, {stats["decisions"]} decisions in {stats["seconds"]:.0f}s', flush=True)
    torch.set_num_threads(a.threads)
    before, after = refit(model, data, finals, cfg, a.share, a.epochs, seed=a.seed, processes=a.players, log=lambda m: print(m, flush=True))
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    save(model, a.out, kind='critic-fit', parent=str(a.model), critic_before=before, critic_after=after, shaping=a.shaping,
         city_shaping=a.city_shaping, created=time.time())
    print(f'saved {a.out} after {time.time() - started:.0f}s', flush=True)


if __name__ == '__main__':
    main()
