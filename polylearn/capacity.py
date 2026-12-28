"""How big should PolyNet be? Measurements, not guesses.

For a saved model, on positions from its own self-play games:
  - dormant units: residual-block channels active on under 1% of tiles (plasticity loss);
  - effective rank: participation ratio (sum l)^2 / sum l^2 of the covariance spectrum of
    the tile features and of the global vector; far below the width means width is not
    the constraint, close to it means the network is using all of it;
  - value/sign quality of the value head on those positions.
For a grid of shapes: parameters, multiply-accumulates per decision, receptive field and
measured inference time per decision at the self-play batch size.

  python -m polylearn.capacity --model logs/perpetual/RUN/models/g00040.pt [--games 24]
  python -m polylearn.capacity --shapes-only
"""
import argparse
import json
from pathlib import Path
import sys
import time

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = 'polylearn'   # noqa: A001

import numpy as np  # noqa: E402
import torch  # noqa: E402
import torch.nn.functional as F  # noqa: E402

from .encoding import BITMASKS, CATEGORICAL, NUMERIC, SCALARS, pad_features  # noqa: E402
from .model import fresh, load, parameter_count  # noqa: E402

SHAPES = ((32, 2), (48, 3), (48, 4), (64, 3), (64, 4), (96, 4), (128, 6))
ACTIONS = 25          # mean legal list measured on 11x11 self-play


def macs(width, blocks, hidden=128, tiles=121, actions=ACTIONS):
    """Multiply-accumulates for one decision (board tower dominates)."""
    stem_in = sum(d for _, d in CATEGORICAL.values()) + 8 * len(BITMASKS) + len(NUMERIC)
    tower = tiles * (stem_in * width + blocks * 2 * 9 * width * width)
    trunk = (2 * width + 32) * hidden + hidden * hidden + 2 * hidden * hidden
    per_action = (32 + 32 + 8 + 2 * width + 2) * hidden + hidden * hidden + hidden
    return dict(tower=tower, heads=trunk + actions * per_action, total=tower + trunk + actions * per_action)


def receptive_field(blocks):
    """Tiles across that one tile's feature can see after the tower (3x3 convs, two per block)."""
    return 1 + 2 * 2 * blocks


def participation(x):
    x = x - x.mean(0, keepdim=True)
    eig = torch.linalg.eigvalsh(x.T @ x / max(1, len(x) - 1)).clamp(min=0)
    return float(eig.sum() ** 2 / (eig ** 2).sum().clamp(min=1e-12))


@torch.no_grad()
def inference_time(width, blocks, batch=36, threads=3, repeats=30):
    torch.set_num_threads(threads)
    model = fresh(0, width=width, blocks=blocks).eval()
    planes = torch.zeros(batch, 24, 11, 11); planes[:, 0] = 3
    scalars = torch.zeros(batch, SCALARS)
    features, mask = pad_features([np.tile([1, 3, 3, 4, 4, -1, -1], (ACTIONS, 1))] * batch)
    features, mask = torch.from_numpy(features), torch.from_numpy(mask)
    for _ in range(3):
        model(planes, scalars, features, mask)
    start = time.perf_counter()
    for _ in range(repeats):
        model(planes, scalars, features, mask)
    return (time.perf_counter() - start) / repeats / batch * 1e3


def shapes(threads=3):
    rows = []
    for width, blocks in SHAPES:
        m = macs(width, blocks)
        rows.append(dict(width=width, blocks=blocks, parameters=parameter_count(fresh(0, width=width, blocks=blocks)),
                         macs=m['total'], tower_share=round(m['tower'] / m['total'], 3),
                         receptive_field=receptive_field(blocks),
                         ms_per_decision=round(inference_time(width, blocks, threads=threads), 4)))
    return rows


@torch.no_grad()
def diagnose(path, games=24, modes='2'):
    from . import loop
    from .recipes import CLASSIC, RECIPE, validate
    model, meta = load(path)
    cfg = validate(dict(games=games, modes=modes, workers=2, envs_per_worker=max(1, games // 4), cores=4), dict(RECIPE, **CLASSIC, seed=1))
    loop.threads(cfg, 'selfplay')
    with loop.open_arena(cfg, 1) as arena:
        data, finals, _ = loop.selfplay(arena, model, cfg, 12345, 0)
    from . import ppo
    _, _, mc = ppo.targets(data, finals, cfg['shaping'], 1.0, cfg['city_shaping'])
    index = np.random.default_rng(0).permutation(len(mc))[:3000]
    batch = ppo.batch(data, index)
    activations = []
    hooks = [block.a.register_forward_hook(lambda _m, _i, out: activations.append(F.relu(out)))
             for block in model.tower]
    tiles = model.board(batch[0])
    for h in hooks:
        h.remove()
    b, c, hh, ww = tiles.shape
    flat_tiles = tiles.permute(0, 2, 3, 1).reshape(-1, c)
    pooled = torch.cat([tiles.mean((2, 3)), tiles.amax((2, 3)), model.scalar(batch[1].float())], 1)
    g = model.trunk(pooled)
    value = model.value(g).squeeze(1).numpy()
    blocks = []
    for k, act in enumerate(activations):
        active = (act > 0).float().mean((0, 2, 3))          # per channel, over tiles and positions
        blocks.append(dict(block=k + 1, dormant_channels=int((active < 0.01).sum()), channels=int(active.numel()),
                           median_active=round(float(active.median()), 3)))
    decided = np.abs(mc[index]) > 1e-6
    return dict(model=str(path), config=model.config, parameters=parameter_count(model), positions=int(len(index)),
                tile_feature_rank=round(participation(flat_tiles), 1), width=c,
                global_rank=round(participation(g), 1), hidden=int(g.shape[1]),
                blocks=blocks, receptive_field=receptive_field(len(model.tower)),
                value_mse=round(float(np.mean((value - mc[index]) ** 2)), 4),
                value_sign=round(float(np.mean(np.sign(value[decided]) == np.sign(mc[index][decided]))), 3)
                if decided.any() else None)


def main(argv=None):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--model', action='append', default=[], help='saved model to diagnose (repeatable)')
    ap.add_argument('--games', type=int, default=24)
    ap.add_argument('--modes', default='2')
    ap.add_argument('--shapes-only', action='store_true')
    ap.add_argument('--threads', type=int, default=3)
    a = ap.parse_args(argv)
    report = dict(shapes=shapes(a.threads))
    print(f'{"width":>5} {"blocks":>6} {"params":>9} {"MACs/decision":>14} {"tower":>6} {"RF":>3} {"ms/decision":>11}')
    for r in report['shapes']:
        print(f'{r["width"]:>5} {r["blocks"]:>6} {r["parameters"]:>9,} {r["macs"]:>14,} {r["tower_share"]:>6.0%} '
              f'{r["receptive_field"]:>3} {r["ms_per_decision"]:>11.3f}')
    if not a.shapes_only:
        report['models'] = [diagnose(path, a.games, a.modes) for path in a.model]
        for m in report['models']:
            print(json.dumps(m, indent=1))
    return report


if __name__ == '__main__':
    main()
