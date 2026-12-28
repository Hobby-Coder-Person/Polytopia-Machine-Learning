"""Strategy imprinting: teach a trained network to follow a strategy code, without forgetting how it plays.

Hindsight relabelling (see strategy.py): games are recorded, and every decision
is labelled with the army its player actually fielded over the next few turns.
The network then learns, on the same decisions:

- **conditioned:** the move that was played, given that strategy code
  (cross-entropy), and the game's return given the code (value);
- **unconditioned:** its own previous policy and value with no code
  (KL to the starting network and value distillation), so play without a code
  stays what it was.

Games come from three sources, so that many strategies appear in the data:
the network against itself, the network against the built-in AI, and the AI
against itself (labels: the AI's own moves). The AI's armies are mostly
warriors, defenders and riders; the network's are siege-heavy.

  python polylearn/imprint.py --init MODEL.pt [--self-games 300] [--bot-games 200] [--expert-games 300]
                              [--epochs 2] [--out models/strategy_imprint.pt]

The output is an ordinary model; start a perpetual run from it with
``--strategy-fraction`` and ``--strategy-reward`` so that every strategy is practised.
"""
import argparse
from datetime import datetime
import math
from pathlib import Path
import secrets
import sys
import time
import traceback

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = 'polylearn'   # noqa: A001

import numpy as np  # noqa: E402
import torch  # noqa: E402

from . import ROOT, loop, ppo, strategy  # noqa: E402
from .arena import EXPERT, Game, Policy, tribe_pool, tribes_for, seed_of  # noqa: E402
from .encoding import STRATEGY_COLUMNS, Rollout  # noqa: E402
from .imitate import measure, merge, subset, value_targets  # noqa: E402
from .jobs import Report, display  # noqa: E402
from .locking import Lock  # noqa: E402
from .model import load, masked_log_softmax, save  # noqa: E402
from .recipes import CLASSIC, RECIPE, validate  # noqa: E402

SELF, BOT, EXPERT_KIND, HOLD = 40, 41, 42, 43
IMPRINT = dict(self_games=300, bot_games=200, expert_games=300, holdout_games=48, epochs=2, lr=2e-4, minibatch=512,
               difficulty=3, temperature=1.0, kl_coef=1.0, eval_games=48, horizon=strategy.HORIZON)


def record(arena, cfg, games, kind, seats_for, label=False, policies=None, progress=None):
    pool = tribe_pool(cfg['tribes'])
    batch = []
    for i in range(games):
        seed = seed_of(cfg['seed'], kind, 0, i)
        mode, turns = loop.game_mode(cfg, i)
        seats, rec = seats_for(i)
        batch.append(Game(i, seed, tribes_for(seed, pool), seats, record=rec, difficulty=cfg['difficulty'],
                          mode=mode, turns=turns))
    rollout = Rollout()
    results = arena.play(batch, policies or {}, rollout=rollout, progress=progress)
    data = rollout.finish()
    finals = {(r.index, seat): (loop.result_value(r, seat, cfg), r.final_potential[seat], r.final_cities[seat])
              for r in results for seat in (1, 2)}
    data['target'] = value_targets(data, finals, cfg)
    data['game'] = data['game'] + kind * 1_000_000        # keep games of different sources apart
    data['hindsight'] = strategy.hindsight(data, cfg['horizon'])
    return data, results


def fit(model, teacher, optimizer, data, cfg, epochs, seed, progress=None):
    n = len(data['action'])
    rng = np.random.default_rng(seed)
    total = epochs * math.ceil(n / cfg['minibatch'])
    schedule = torch.optim.lr_scheduler.OneCycleLR(optimizer, max_lr=cfg['lr'], total_steps=max(1, total), pct_start=0.05)
    history, done = [], 0
    for epoch in range(epochs):
        model.train()
        sums = dict(ce=0.0, kl=0.0, value_z=0.0, value_none=0.0, accuracy=0.0, batches=0)
        perm = rng.permutation(n)
        for start in range(0, n, cfg['minibatch']):
            index = np.sort(perm[start:start + cfg['minibatch']])
            planes, scalars, features, mask = ppo.batch(data, index)
            plain = scalars.clone(); plain[:, STRATEGY_COLUMNS] = 0
            given = scalars.clone(); given[:, STRATEGY_COLUMNS] = torch.from_numpy(data['hindsight'][index])
            has = given[:, -1] > 0.5
            action = torch.from_numpy(data['action'][index])
            target = torch.from_numpy(data['target'][index])
            with torch.no_grad():
                t_logits, t_value = teacher(planes, plain, features, mask)
                t_logp = masked_log_softmax(t_logits, mask)
            logits, value = model(torch.cat([planes, planes[has]]), torch.cat([plain, given[has]]), torch.cat([features, features[has]]),
                                  torch.cat([mask, mask[has]]))
            k = len(index)
            logp_plain = masked_log_softmax(logits[:k], mask)
            kl = (t_logp.exp() * (t_logp - logp_plain)).masked_fill(~mask, 0).sum(-1).mean()
            value_none = (value[:k] - t_value).pow(2).mean()
            if has.any():
                logp_z = masked_log_softmax(logits[k:], mask[has])
                ce = -logp_z.gather(1, action[has].unsqueeze(1)).mean()
                value_z = (value[k:] - target[has]).pow(2).mean()
                accuracy = (logits[k:].argmax(-1) == action[has]).float().mean()
            else:
                ce = value_z = accuracy = torch.zeros(())
            loss = ce + cfg['kl_coef'] * kl + cfg['value_coef'] * (value_z + value_none)
            optimizer.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            schedule.step()
            sums['ce'] += ce.item(); sums['kl'] += kl.item(); sums['value_z'] += value_z.item()
            sums['value_none'] += value_none.item(); sums['accuracy'] += accuracy.item(); sums['batches'] += 1
            done += 1
            if progress:
                progress(done, total)
        b = max(1, sums.pop('batches'))
        history.append(dict(epoch=epoch + 1, **{k: v / b for k, v in sums.items()}))
    model.eval()
    return history


@torch.no_grad()
def conditioned(model, data, minibatch=1024):
    """Agreement with the played move given the hindsight code, and with no code (held-out)."""
    model.eval()
    out = dict(given=0.0, plain=0.0, n=0)
    has = np.flatnonzero(data['hindsight'][:, -1] > 0.5)
    for start in range(0, len(has), minibatch):
        index = has[start:start + minibatch]
        planes, scalars, features, mask = ppo.batch(data, index)
        action = torch.from_numpy(data['action'][index])
        plain = scalars.clone(); plain[:, STRATEGY_COLUMNS] = 0
        given = scalars.clone(); given[:, STRATEGY_COLUMNS] = torch.from_numpy(data['hindsight'][index])
        out['plain'] += (model(planes, plain, features, mask)[0].argmax(-1) == action).sum().item()
        out['given'] += (model(planes, given, features, mask)[0].argmax(-1) == action).sum().item()
        out['n'] += len(index)
    n = max(1, out.pop('n'))
    return {k: v / n for k, v in out.items()}


def follow_test(arena, model, cfg, block, progress=None):
    """Does the code steer the army? Bot games with each candidate code; mean following score per code."""
    out = {}
    names = list(strategy.CANDIDATES)
    pool = tribe_pool(cfg['tribes'])
    batch = []
    for i in range(cfg['eval_games']):
        seed = seed_of(cfg['seed'], HOLD + 1, block, i)
        mode, turns = loop.game_mode(cfg, i)
        name = names[i % len(names)]
        batch.append(Game(i, seed, tribes_for(seed, pool), {1: 'model', 2: 'bot'}, record=(1,), difficulty=cfg['difficulty'],
                          mode=mode, turns=turns, strategy={1: strategy.code(strategy.CANDIDATES[name])}))
    rollout = Rollout()
    results = arena.play(batch, {'model': Policy(model, cfg['match_temperature'], 'model')}, rollout=rollout, progress=progress)
    data = rollout.finish()
    follow = strategy.following(data)
    turn = data['scalars'][:, 0] * 100
    for i, name in enumerate(names):
        games = [g.index for g in batch if g.index % len(names) == i]
        rows = np.isin(data['game'], games) & (turn >= 10)
        counts = strategy.armies(data['planes'][rows]).sum(0)
        out[name] = dict(following=float(follow[rows].mean()) if rows.any() else None,
                         score=float(np.mean([r.score1 for r in results if r.index in games])),
                         army={c: round(float(v / max(1, counts.sum())), 2) for c, v in zip(strategy.CLASSES, counts)})
    return out


def run(c, report, out_path):
    torch.manual_seed(c['seed'])
    model, _ = load(c['init'])
    teacher, _ = load(c['init'])
    teacher.eval()
    policy = Policy(teacher, c['temperature'], 'net')

    def ticker(label):
        return lambda done, total, steps=None: report.stage(f'{label} – {done}/{total}', done, total, force=False)

    with loop.open_arena(c, c['seed']) as arena:
        loop.threads(c, 'selfplay')
        parts = []
        report.stage('Recording games')
        hold, _ = record(arena, c, c['holdout_games'], HOLD, lambda i: ({1: 'net', 2: 'net'}, (1, 2)), policies={'net': policy},
                         progress=ticker('Held-out games'))
        for label, kind, games, seats_for, policies in (
                ('self-play', SELF, c['self_games'], lambda i: ({1: 'net', 2: 'net'}, (1, 2)), {'net': policy}),
                ('against the AI', BOT, c['bot_games'], lambda i: ({1 + i % 2: 'net', 2 - i % 2: EXPERT}, (1, 2)), {'net': policy}),
                ('AI against AI', EXPERT_KIND, c['expert_games'], lambda i: ({1: EXPERT, 2: EXPERT}, (1, 2)), {})):
            if not games:
                continue
            started = time.perf_counter()
            data, results = record(arena, c, games, kind, seats_for, policies=policies, progress=ticker(f'Games {label}'))
            parts.append(data)
            counts = strategy.armies(data['planes'][::7]).sum(0)
            report.log(f'{games} games {label}: {len(data["action"]):,} decisions in {time.perf_counter() - started:.0f}s; army '
                       + ', '.join(f'{k} {v / max(1, counts.sum()):.0%}' for k, v in zip(strategy.CLASSES, counts)))
        dataset = merge([{k: p[k] for k in p if k != 'hindsight'} for p in parts])
        dataset['hindsight'] = np.concatenate([p['hindsight'] for p in parts])
        report.log(f'Dataset: {len(dataset["action"]):,} decisions, {np.mean(dataset["hindsight"][:, -1]):.0%} with a hindsight code')
        before = conditioned(model, hold)
        report.log(f'Before: held-out agreement with no code {before["plain"]:.1%}, with the hindsight code {before["given"]:.1%}')
        loop.threads(c, 'train')
        optimizer = ppo.optimizer_for(model, c['lr'])
        started = time.perf_counter()
        history = fit(model, teacher, optimizer, dataset, c, c['epochs'], c['seed'], ticker('Training'))
        after = conditioned(model, hold)
        report.log(f'Trained {time.perf_counter() - started:.0f}s: ' + '; '.join(
            f'epoch {h["epoch"]} CE {h["ce"]:.3f} KL {h["kl"]:.4f} value(z) {h["value_z"]:.3f} value(none) {h["value_none"]:.4f}'
            for h in history))
        report.log(f'After: held-out agreement with no code {after["plain"]:.1%}, with the hindsight code {after["given"]:.1%}')
        loop.threads(c, 'selfplay')
        report.stage('Following test')
        follow = follow_test(arena, model, c, 1, progress=ticker('Following test'))
        for name, v in follow.items():
            report.log(f'  code {name}: following {v["following"]:.2f}, score vs bot {v["score"]:.0%}, army {v["army"]}')
        report.status['history'].append(dict(train=history, before=before, after=after, follow=follow))
        sha = save(model, out_path, kind='strategy-imprint', parent=display(c['init']), before=before, after=after, follow=follow)
        report.log(f'Saved {display(out_path)} ({sha[:12]})')
        report.save()
    return dict(model=display(out_path))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for key, value in {**IMPRINT, 'modes': RECIPE['modes'], 'tribes': RECIPE['tribes'], 'domination_turns': RECIPE['domination_turns'],
                       'workers': 3, 'cores': 6, 'envs_per_worker': 24, 'seed': None}.items():
        kind = float if type(value) is float else str if type(value) is str else int
        ap.add_argument('--' + key.replace('_', '-'), dest=key, type=kind, default=value)
    ap.add_argument('--init', required=True)
    ap.add_argument('--out')
    ap.add_argument('--folder')
    ap.add_argument('--no-lock', action='store_true', help='run beside the compute lock holder')
    a = vars(ap.parse_args(argv))
    stamp = f'{datetime.now():%Y%m%d_%H%M%S}'
    out = Path(a.pop('out') or ROOT / 'models' / f'strategy_imprint_{stamp}.pt')
    folder = Path(a.pop('folder') or ROOT / 'logs/manual' / f'imprint_{stamp}_{secrets.token_hex(2)}')
    init, no_lock = a.pop('init'), a.pop('no_lock')
    extra = {k: a.pop(k) for k in list(IMPRINT)}
    if a['seed'] is None:
        a['seed'] = secrets.randbelow(1_000_000_000)
    c = dict(validate(dict(a), dict(RECIPE, **CLASSIC, seed=None)), **extra, init=init)
    report = Report(folder, 'imprint', c)
    lock = Lock(folder.name, 'imprint')
    try:
        if not no_lock:
            lock.acquire()
        report.status['result'] = run(c, report, out)
        report.status['status'] = 'finished'
    except Exception as error:  # noqa: BLE001
        report.status.update(status='failed', error=f'{type(error).__name__}: {error}')
        report.log(traceback.format_exc())
        raise
    finally:
        lock.release()
        report.save()
    print(f'Outputs: {folder}')


if __name__ == '__main__':
    main()
