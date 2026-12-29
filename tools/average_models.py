"""Average the weights of several checkpoints of one line (SWA / EMA of the iterates).

    python tools/average_models.py OUT.pt A.pt B.pt [C.pt ...] [--ema 0.7]

Without ``--ema`` every input weighs the same (stochastic weight averaging over generations);
with it the inputs are taken in the order given, oldest first, as an exponential moving average
(each newer model gets 1 - decay of the running average). The inputs must share one architecture;
a model with fewer optional parts is upgraded first, which changes none of its outputs.
The 2026 superhuman Generals.io agent (Straka & Schmid) found a parameter EMA consistently stronger
than the last iterate of self-play PPO; this is the cheapest way to test that here.
"""
import argparse
import sys
from pathlib import Path

import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from polylearn.model import load, save, upgrade  # noqa: E402


def average(paths, ema=None):
    models = [load(p)[0] for p in paths]
    features = set().union(*(set(m.config.get('features', [])) for m in models))
    for m in models:
        missing = tuple(f for f in features if f not in m.config.get('features', []))
        if missing:
            upgrade(m, missing)
    keys = models[0].state_dict().keys()
    if any(m.state_dict().keys() != keys for m in models):
        raise SystemExit('the checkpoints do not share one architecture (width or depth differ)')
    if ema is None:
        weights = [1.0 / len(models)] * len(models)
    else:
        weights, running = [], 1.0
        for k in range(len(models) - 1, -1, -1):          # newest first
            w = running * (1 - ema) if k else running
            weights.insert(0, w)
            running *= ema
    out = models[-1]                                      # its critic's reward definition (``shaping``) goes with it
    states = [m.state_dict() for m in models]
    with torch.no_grad():
        merged = {k: sum(w * s[k].float() for w, s in zip(weights, states)).to(states[-1][k].dtype) for k in keys}
    out.load_state_dict(merged)
    return out, weights


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('out')
    ap.add_argument('models', nargs='+')
    ap.add_argument('--ema', type=float, default=None, help='decay; omit for a plain average')
    a = ap.parse_args()
    model, weights = average(a.models, a.ema)
    save(model, a.out, kind='average', sources=[str(p) for p in a.models], weights=weights, ema=a.ema, **model.shaping)
    print(f'{a.out}: ' + ', '.join(f'{Path(p).name} {w:.3f}' for p, w in zip(a.models, weights)))


if __name__ == '__main__':
    main()
