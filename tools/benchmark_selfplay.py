"""End-to-end self-play and training throughput, before and after each optimisation.

Same seeds and network for every variant; run on a quiet machine (performance
measurements are sequential by project rule). Variants switch on, cumulatively:
  reference   engine validates every legal candidate, padded policy head
  fast-legal  engine trusts its own move search for units that can move (NativeMatch fast path)
  packed      policy head scores only real actions
then try other splits of the six cores between engine workers and inference threads.

  python tools/benchmark_selfplay.py [--games 96] [--out reports/selfplay_benchmark.json]
"""
import argparse
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import torch  # noqa: E402

from polylearn import loop, ppo  # noqa: E402
from polylearn.encoding import KINDS, OPPONENTS, PARAMETERS  # noqa: E402
from polylearn.model import PolyNet, fresh  # noqa: E402
from polylearn.recipes import CLASSIC, RECIPE, validate  # noqa: E402

PACKED_FORWARD = PolyNet.forward


def padded_forward(self, planes, scalars, features, mask):
    """The policy head before packing: every padded slot is scored."""
    tiles = self.board(planes)
    b, c, h, w = tiles.shape
    g = self.trunk(torch.cat([tiles.mean((2, 3)), tiles.amax((2, 3)), self.scalar(scalars.float())], 1))
    value = self.value(g).squeeze(1)
    features = features.long()
    flat = tiles.flatten(2).transpose(1, 2)

    def tile(x, y, slot):
        present = (x >= 0) & (y >= 0) & (x < w) & (y < h)
        got = torch.gather(flat, 1, (y.clamp(0, h - 1) * w + x.clamp(0, w - 1)).unsqueeze(-1).expand(-1, -1, c))
        return torch.where(present.unsqueeze(-1), got, self.no_tile[slot].expand_as(got))

    ox, oy, tx, ty = features[..., 1], features[..., 2], features[..., 3], features[..., 4]
    both = (ox >= 0) & (tx >= 0)
    delta = torch.stack([torch.where(both, tx - ox, 0), torch.where(both, ty - oy, 0)], -1).float() / max(h, w)
    a = torch.cat([self.kind(features[..., 0].clamp(0, KINDS - 1)),
                   self.parameter((features[..., 5] + 1).clamp(0, PARAMETERS - 1)),
                   self.opponent((features[..., 6] + 1).clamp(0, OPPONENTS - 1)),
                   tile(ox, oy, 0), tile(tx, ty, 1), delta], -1)
    logits = self.score(self.action(a) + self.context(g).unsqueeze(1)).squeeze(-1)
    return logits.masked_fill(~mask, -1e9), value


def run(name, games, full_validation, packed, workers=3, envs=24, cores=6):
    os.environ['POLYSHARP_FULL_VALIDATION'] = '1' if full_validation else '0'   # inherited by the C# workers
    PolyNet.forward = PACKED_FORWARD if packed else padded_forward
    cfg = validate(dict(games=games, modes='2', domination_turns=50, workers=workers, envs_per_worker=envs, cores=cores),
                   dict(RECIPE, **CLASSIC, seed=11))
    model = fresh(0, width=cfg['width'], blocks=cfg['blocks'], features=()).eval()   # the v3 network padded_forward reproduces
    loop.threads(cfg, 'selfplay')
    with loop.open_arena(cfg, 1) as arena:
        started = time.perf_counter()
        data, finals, play = loop.selfplay(arena, model, cfg, 5, 0)
        seconds = time.perf_counter() - started
        timings = dict(arena.timings)
    turns = sum(r for r in [play['avg_turns'] * play['games']])
    row = dict(variant=name, workers=workers, envs_per_worker=envs, inference_threads=max(1, cores - workers),
               games=play['games'], seconds=round(seconds, 1), games_per_minute=round(play['games'] / seconds * 60, 1),
               recorded_decisions=play['decisions'], decisions_per_s=round(play['decisions'] / seconds),
               engine_wait_s=round(timings['env'], 1), inference_s=round(timings['inference'], 1),
               avg_turns=round(play['avg_turns'], 1), game_turns=round(turns))
    print(json.dumps(row), flush=True)
    return row, data, finals, cfg


def training(data, finals, cfg, packed):
    PolyNet.forward = PACKED_FORWARD if packed else padded_forward
    loop.threads(cfg, 'train')
    model = fresh(0, width=cfg['width'], blocks=cfg['blocks'], features=())
    started = time.perf_counter()
    learned = loop.learn(model, ppo.optimizer_for(model, cfg['lr']), data, finals, cfg)
    return dict(head='packed' if packed else 'padded', seconds=round(time.perf_counter() - started, 1),
                decisions=int(len(data['action'])), epochs=len(learned['epochs']))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--games', type=int, default=96)
    ap.add_argument('--out', default=str(ROOT / 'reports/selfplay_benchmark.json'))
    a = ap.parse_args()
    rows = []
    for name, full, packed in (('reference', True, False), ('fast-legal', False, False), ('packed', False, True)):
        row, data, finals, cfg = run(name, a.games, full, packed)
        rows.append(row)
    for workers, envs in ((2, 36), (4, 18)):
        row, _, _, _ = run(f'packed, {workers} workers', a.games, False, True, workers=workers, envs=envs)
        rows.append(row)
    train = [training(data, finals, cfg, packed) for packed in (False, True)]
    for t in train:
        print(json.dumps(t), flush=True)
    PolyNet.forward = PACKED_FORWARD
    report = dict(selfplay=rows, training=train, games=a.games, config='Domination 11x11, 50-turn cap, width 48 x 4 blocks, 6 cores',
                  note='Same seeds and fresh network for every variant; variants are cumulative.')
    Path(a.out).write_text(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
