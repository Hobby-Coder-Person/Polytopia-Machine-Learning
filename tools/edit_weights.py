"""Edit a model's weights directly, without a gradient step on them, and keep an edit only if it wins games.

Two kinds of edit, both written as CANDIDATE on the command line:

  extrapolate:FACTOR   task arithmetic: ``--origin`` + FACTOR x (model - ``--origin``). 1 is the model itself; above 1
                       goes further in the direction its training moved it.
  bias:KIND:LOGITS     adds one vector to one row of the action-kind embedding, chosen so that actions of that kind
                       (a name such as EndTurn, Attack, Build, Research) gain about LOGITS on recorded decisions.
  random:KIND:LOGITS   the control for ``bias``: a random vector of the same length in the same row.

Every candidate plays ``--screen`` seat-reversed pairs of greedy games against the model. The best then plays
``--confirm`` pairs on seeds nobody has seen, which is the only result that counts: the best of several noisy
scores is always flattering. The edited model is written to OUT only if that result is at least two standard
errors above 50%; the report is written either way.

  python tools/edit_weights.py MODEL.pt OUT.pt CANDIDATE [CANDIDATE ...] [--origin INIT.pt] [--players 7]
"""
import argparse
import copy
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
from polylearn.model import Ensemble, load, save, sha256  # noqa: E402
from polylearn.recipes import RECIPE, validate  # noqa: E402

SCREEN, CONFIRM = 70, 71        # blocks of game seeds


def extrapolate(model, origin, factor):
    out, start = copy.deepcopy(model), dict(origin.named_parameters())
    with torch.no_grad():
        for name, p in out.named_parameters():
            if name in start:                   # a part the origin lacks stays as it is
                p.copy_(start[name] + factor * (p - start[name]))
    return out


def advantage(model, data, kind):
    """Mean over decisions of (mean logit of the actions of ``kind`` - mean logit of the others), with its gradient."""
    x = ppo.batch(data, np.arange(len(data['action'])))
    ours = x[3] & (x[2][..., 0] == kind)
    theirs = x[3] & ~ours
    rows = ours.any(1) & theirs.any(1)
    logits = model(*x)[0]
    gap = (logits * ours).sum(1) / ours.sum(1).clamp(min=1) - (logits * theirs).sum(1) / theirs.sum(1).clamp(min=1)
    return gap[rows].mean(), int(rows.sum())


def biased(model, data, kind, amount, random=None):
    """``model`` with a vector added to ``kind``'s embedding row that moves its ``advantage`` by ``amount``."""
    out = copy.deepcopy(model)
    before, rows = advantage(out, data, kind)
    if not rows:
        raise SystemExit(f'action kind {kind} never appears in the recorded decisions')
    direction = torch.autograd.grad(before, out.kind.weight)[0][kind]
    start = out.kind.weight[kind].detach().clone()

    def moved(scale):
        with torch.no_grad():
            out.kind.weight[kind] = start + scale * direction
            return float(advantage(out, data, kind)[0] - before)
    low, high = 0.0, abs(amount) / float(direction @ direction)
    sign = np.sign(amount)
    while sign * moved(sign * high) < abs(amount) and high < 1e4:
        high *= 2
    for _ in range(20):
        middle = (low + high) / 2
        low, high = (middle, high) if sign * moved(sign * middle) < abs(amount) else (low, middle)
    step = sign * high * direction
    if random is not None:
        noise = torch.randn(len(step), generator=torch.Generator().manual_seed(random))
        step = noise / noise.norm() * step.norm()
    with torch.no_grad():
        out.kind.weight[kind] = start + step
        shift = float(advantage(out, data, kind)[0] - before)
    return out, dict(logits=round(shift, 3), length=round(float(step.norm()), 3), row_length=round(float(start.norm()), 3), decisions=rows)


def score(arena, a, b, pairs, cfg, block):
    started = time.time()
    got, results = loop.match(arena, a, b, pairs, cfg, cfg['seed'], block, 0)
    got = np.asarray(got, float).reshape(-1, 2).mean(1)         # the two games of a pair share their map
    return dict(score=round(float(got.mean()), 4), error=round(float(got.std(ddof=1) / np.sqrt(len(got))), 4), games=len(results),
                seconds=round(time.time() - started, 1))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('model'); ap.add_argument('out'); ap.add_argument('candidates', nargs='+')
    ap.add_argument('--origin', help='what the model was trained from (of an ensemble: its last member)')
    ap.add_argument('--screen', type=int, default=80, help='pairs of games per candidate')
    ap.add_argument('--confirm', type=int, default=300, help='pairs of fresh games for the best one')
    ap.add_argument('--players', type=int, default=14)
    ap.add_argument('--seed', type=int, default=20261229)
    ap.add_argument('--report', default=str(ROOT / 'reports/edit_weights.json'))
    a = ap.parse_args()
    cfg = validate(dict(match_temperature=0.0, players=a.players, seed=a.seed), dict(RECIPE, seed=None))
    model, _ = load(a.model)
    origin = load(a.origin)[0] if a.origin else None
    if isinstance(origin, Ensemble):
        origin = origin.members[-1]
    report = dict(model=a.model, sha256=sha256(a.model), origin=a.origin, seed=a.seed, candidates=[])
    with loop.open_arena(cfg, a.seed) as arena:
        kinds = [k.removesuffix('Command') for k in arena.kinds]
        data, _, _ = loop.selfplay(arena, model, dict(cfg, games=16, league_fraction=0.0), a.seed, 0)
        data = subset(data, np.sort(np.random.default_rng(a.seed).permutation(len(data['action']))[:1500]))
        edited = {}
        for k, text in enumerate(a.candidates):
            how, *rest = text.split(':')
            if how == 'extrapolate':
                if origin is None:
                    ap.error('extrapolate needs --origin')
                edited[text], detail = extrapolate(model, origin, float(rest[0])), {}
            elif how in ('bias', 'random') and rest[0] in kinds:
                edited[text], detail = biased(model, data, kinds.index(rest[0]), float(rest[1]), a.seed + k if how == 'random' else None)
            else:
                ap.error(f'{text}: expected extrapolate:FACTOR, bias:KIND:LOGITS or random:KIND:LOGITS with a kind of {", ".join(kinds)}')
            row = dict(edit=text, **detail, screen=score(arena, edited[text], model, a.screen, cfg, SCREEN))
            report['candidates'].append(row)
            print(json.dumps(row), flush=True)
        best = max((r for r in report['candidates'] if not r['edit'].startswith('random')), key=lambda r: r['screen']['score'])
        final = score(arena, edited[best['edit']], model, a.confirm, cfg, CONFIRM)
    kept = final['score'] - 0.5 >= 2 * final['error']
    report.update(best=best['edit'], confirm=final, kept=kept)
    Path(a.report).parent.mkdir(parents=True, exist_ok=True)
    Path(a.report).write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(dict(best=best['edit'], confirm=final, kept=kept)), flush=True)
    if kept:
        save(edited[best['edit']], a.out, kind='edited', parent=Path(a.model).name, edit=best['edit'], confirm=final, created=time.time(), **model.shaping)
        print(f'saved {a.out}')
    else:
        print('Not better than the model by two standard errors: nothing saved')


if __name__ == '__main__':
    main()
