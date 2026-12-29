"""Imitation pretraining: learn the built-in AI's own moves, then hand the network to self-play.

The game's AI plays both seats at ``--difficulty`` (default 3, Crazy) through the
caller-controlled interface; every decision is recorded with the AI's choice as
the label (``arena.EXPERT``). The network learns that choice (cross-entropy) and
the game's outcome (value head, the same shaped return PPO uses). Later rounds
add DAgger games: the network plays, and the AI labels the states the network
itself reaches, so the copy learns to recover from its own mistakes.

The result is an ordinary PolyNet file in models/ that a perpetual run can start
from (``Perpetual-Polytopia.cmd --init models/<file>.pt``), where ``teacher_coef``
keeps self-play close to it for the first generations.

  python polylearn/imitate.py [--rounds 4] [--expert-games 1200] [--dagger-games 600] [--dagger-from 2] [--epochs 3]
                              [--width 48 --blocks 4] [--init MODEL.pt] [--out models/imitation.pt]

DAgger starts in round ``dagger_from`` (use 1 when continuing from ``--init``). ``--search-games N``
adds search distillation from that round: games the network plays with turn search
(``--search-k`` plans) against the AI, labelled with the plans the search chose.
"""
import argparse
from datetime import datetime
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

from . import ROOT, loop, ppo  # noqa: E402
from .arena import EXPERT, Game, Policy, tribe_pool, tribes_for, seed_of  # noqa: E402
from .encoding import Rollout  # noqa: E402
from .jobs import Report, display  # noqa: E402
from .locking import Lock  # noqa: E402
from .model import entropy as policy_entropy, fresh, load, masked_log_softmax, parameter_count, save  # noqa: E402
from .recipes import CLASSIC, RECIPE, validate  # noqa: E402

IMITATION, DAGGER, HOLDOUT, EVAL, SEARCH = 20, 21, 22, 23, 24      # seed kinds (disjoint from loop's)
IMITATE = dict(rounds=4, expert_games=1200, dagger_games=600, dagger_from=2, search_games=0, search_k=8, epochs=3, lr=5e-4, minibatch=1024, difficulty=3,
               holdout_games=48, eval_games=48, buffer=2_000_000, dagger_temperature=1.0)


def collect(arena, cfg, games, block, model=None, dagger=False, kind=IMITATION, progress=None):
    """Expert games (AI on both seats) or DAgger games (model on one seat, AI labels it). Returns data, finals, stats."""
    pool = tribe_pool(cfg['tribes'])
    batch, policies = [], {}
    if dagger:
        policies['learner'] = Policy(model, cfg['dagger_temperature'], 'learner')
    for i in range(games):
        seed = seed_of(cfg['seed'], kind, block, i)
        mode, turns = loop.game_mode(cfg, i)
        if dagger:
            seat = 1 + i % 2
            seats, record = {seat: 'learner', 3 - seat: EXPERT}, (1, 2)    # both seats: the learner's labelled, the AI's own
        else:
            seats, record = {1: EXPERT, 2: EXPERT}, (1, 2)
        batch.append(Game(i, seed, tribes_for(seed, pool), seats, record=record, difficulty=cfg['difficulty'],
                          mode=mode, turns=turns, label=dagger))
    rollout = Rollout()
    started = time.perf_counter()
    results = arena.play(batch, policies, rollout=rollout, progress=progress)
    data = rollout.finish()
    finals = {(r.index, seat): (loop.result_value(r, seat, cfg), r.final_potential[seat], r.final_cities[seat])
              for r in results for seat in (1, 2)}
    learner = [r.score1 if r.seats[1] == 'learner' else 1 - r.score1 for r in results] if dagger else []
    stats = dict(games=len(results), decisions=len(data['action']), seconds=time.perf_counter() - started,
                 avg_turns=float(np.mean([r.turns for r in results])) if results else None,
                 conquest=float(np.mean([r.ending == 'conquest' for r in results])) if results else None,
                 learner_score=float(np.mean(learner)) if learner else None)
    return data, finals, stats


def collect_search(cfg, games, block, model, progress=None):
    """Search distillation: the network plays with turn search against the AI; the plans the search
    chose become labels (a policy-improvement step: the copy learns what its own search would play)."""
    from .search import TurnSearch, bot_games
    batch = bot_games(cfg, games, cfg['difficulty'], cfg['seed'], block=block, kind=SEARCH)
    rollout = Rollout()
    started = time.perf_counter()
    with TurnSearch(model, cfg, k=cfg['search_k'], workers=cfg['cores'] // 2, size=cfg['size'], seed=cfg['seed'] + block) as search:
        results = search.play(batch, progress=progress, rollout=rollout)
    data = rollout.finish()
    finals = {(r.index, seat): (loop.result_value(r, seat, cfg), r.final_potential[seat], r.final_cities[seat])
              for r in results for seat in (1, 2)}
    stats = dict(games=len(results), decisions=len(data['action']), seconds=time.perf_counter() - started,
                 learner_score=float(np.mean([r.score1 for r in results])) if results else None)
    return data, finals, stats


def value_targets(data, finals, cfg):
    """Monte-Carlo return of every decision under the PPO reward (result + shaping)."""
    zero = dict(data, value=np.zeros_like(data['value']))
    _, _, mc = ppo.targets(zero, finals, cfg['shaping'], cfg['gae_lambda'], cfg['city_shaping'],
                           lead=cfg.get('lead_reward', True))
    return mc.astype(np.float32)


def merge(parts):
    """Concatenate finished rollouts (and their value targets) into one dataset."""
    from .encoding import merge as concatenate
    keys = ('planes', 'extent', 'scalars', 'features', 'action', 'logp', 'value', 'potential', 'cities', 'game', 'seat', 'step',
            'target', 'offsets')
    return concatenate([{k: p[k] for k in keys if k in p} for p in parts])


def subset(data, index):
    counts = np.diff(data['offsets'])[index]
    rows = np.concatenate([np.arange(data['offsets'][i], data['offsets'][i + 1]) for i in index]) if len(index) else np.zeros(0, np.int64)
    out = {k: v[index] for k, v in data.items() if k not in ('offsets', 'features')}
    out['features'] = data['features'][rows]
    out['offsets'] = np.zeros(len(index) + 1, dtype=np.int64)
    np.cumsum(counts, out=out['offsets'][1:])
    return out


@torch.no_grad()
def measure(model, data, minibatch=2048):
    """Top-1 agreement with the AI, its log-likelihood and the value loss on held-out decisions."""
    model.eval()
    n = len(data['action'])
    hits = nll = vloss = 0.0
    for start in range(0, n, minibatch):
        index = np.arange(start, min(n, start + minibatch))
        planes, scalars, features, mask = ppo.batch(data, index)
        logits, value = model(planes, scalars, features, mask)
        logp = masked_log_softmax(logits, mask)
        action = torch.from_numpy(data['action'][index])
        hits += (logits.argmax(-1) == action).sum().item()
        nll -= logp.gather(1, action.unsqueeze(1)).sum().item()
        vloss += (value - torch.from_numpy(data['target'][index])).pow(2).sum().item()
    return dict(accuracy=hits / max(1, n), nll=nll / max(1, n), value_loss=vloss / max(1, n), decisions=n)


def fit(model, optimizer, data, cfg, epochs, seed, progress=None, device='cpu'):
    """Supervised epochs: cross-entropy on the AI's choice plus the value loss (on ``device``)."""
    n = len(data['action'])
    rng = np.random.default_rng(seed)
    total = epochs * len(ppo.minibatches(data, n, cfg['minibatch'], np.random.default_rng(0)))
    schedule = torch.optim.lr_scheduler.OneCycleLR(optimizer, max_lr=cfg['lr'], total_steps=max(1, total), pct_start=0.05)
    history, done = [], 0
    model.train()
    for epoch in range(epochs):
        sums = dict(policy=0.0, value=0.0, entropy=0.0, accuracy=0.0, batches=0)
        for index in ppo.minibatches(data, n, cfg['minibatch'], rng):
            planes, scalars, features, mask = (t.to(device) for t in ppo.batch(data, index))
            logits, value = model(planes, scalars, features, mask)
            logp = masked_log_softmax(logits, mask)
            action = torch.from_numpy(data['action'][index]).to(device)
            policy_loss = -logp.gather(1, action.unsqueeze(1)).mean()
            value_loss = (value - torch.from_numpy(data['target'][index]).to(device)).pow(2).mean()
            loss = policy_loss + cfg['value_coef'] * value_loss
            optimizer.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            schedule.step()
            with torch.no_grad():
                sums['policy'] += policy_loss.item(); sums['value'] += value_loss.item()
                sums['entropy'] += policy_entropy(logp, mask).mean().item()
                sums['accuracy'] += (logits.argmax(-1) == action).float().mean().item(); sums['batches'] += 1
            done += 1
            if progress:
                progress(done, total)
        b = max(1, sums.pop('batches'))
        history.append(dict(epoch=epoch + 1, **{k: v / b for k, v in sums.items()}))
    model.eval()
    return history


def evaluate(arena, model, cfg, block, difficulties=(0, 1, 2, 3), progress=None):
    """Score against the built-in bot at each difficulty (same handicap on both seats)."""
    out = {}
    for d in difficulties:
        scores, results = loop.bot_match(arena, model, cfg['eval_games'], d, cfg, cfg['seed'] + EVAL, block, progress)
        out[d] = dict(score=float(np.mean(scores)) if scores else None, games=len(scores),
                      conquest=float(np.mean([r.ending == 'conquest' for r in results])) if results else None)
    return out


def run(c, report, out_path):
    torch.manual_seed(c['seed'])
    if c.get('init'):
        model, _ = load(c['init'])
    else:
        model = fresh(c['seed'], width=c['width'], blocks=c['blocks'])
    report.log(f'Network: width {model.config["width"]}, {model.config["blocks"]} blocks, {parameter_count(model):,} parameters')
    optimizer = ppo.optimizer_for(model, c['lr'])
    parts, holdout = [], None

    def ticker(label):
        return lambda done, total, steps=None: report.stage(f'{label} – {done}/{total}', done, total, force=False)

    with loop.open_arena(dict(c, workers=c['cores'], envs_per_worker=c['envs_per_worker']), c['seed']) as arena:
        loop.threads(dict(c, workers=c['cores'] - 1), 'selfplay')
        report.stage('Recording held-out AI games')
        data, finals, stats = collect(arena, c, c['holdout_games'], 0, kind=HOLDOUT, progress=ticker('Held-out games'))
        data['target'] = value_targets(data, finals, c)
        holdout = data
        report.log(f'Held-out: {stats["games"]} games, {stats["decisions"]:,} decisions, avg {stats["avg_turns"]:.1f} turns, '
                   f'conquest {stats["conquest"]:.0%}')
        for rnd in range(1, c['rounds'] + 1):
            report.stage(f'Round {rnd}: AI games')
            data, finals, stats = collect(arena, c, c['expert_games'], rnd, kind=IMITATION, progress=ticker(f'Round {rnd}: AI games'))
            data['target'] = value_targets(data, finals, c)
            parts.append(data)
            report.log(f'Round {rnd}: {stats["games"]} AI games, {stats["decisions"]:,} decisions in {stats["seconds"]:.0f}s')
            if rnd >= c['dagger_from'] and c['dagger_games']:
                report.stage(f'Round {rnd}: DAgger games')
                data, finals, stats = collect(arena, c, c['dagger_games'], rnd, model=model, dagger=True, kind=DAGGER,
                                              progress=ticker(f'Round {rnd}: DAgger games'))
                data['target'] = value_targets(data, finals, c)
                parts.append(data)
                report.log(f'Round {rnd}: {stats["games"]} DAgger games, {stats["decisions"]:,} labelled decisions, '
                           f'network scored {stats["learner_score"]:.1%} against the AI')
            if rnd >= c['dagger_from'] and c['search_games']:
                report.stage(f'Round {rnd}: search games')
                loop.threads(dict(c, workers=c['cores'] // 2), 'selfplay')
                data, finals, stats = collect_search(c, c['search_games'], rnd, model, progress=ticker(f'Round {rnd}: search games'))
                data['target'] = value_targets(data, finals, c)
                parts.append(data)
                report.log(f'Round {rnd}: {stats["games"]} search games ({c["search_k"]} plans), {stats["decisions"]:,} chosen decisions, '
                           f'searching network scored {stats["learner_score"]:.1%} against the AI')
            dataset = merge(parts)
            if len(dataset['action']) > c['buffer']:      # keep the newest decisions
                keep = np.arange(len(dataset['action']) - c['buffer'], len(dataset['action']))
                dataset = subset(dataset, keep)
                parts = [dataset]
            loop.threads(c, 'train')
            report.stage(f'Round {rnd}: training on {len(dataset["action"]):,} decisions')
            started = time.perf_counter()
            history = fit(model, optimizer, dataset, c, c['epochs'], c['seed'] + rnd, ticker(f'Round {rnd}: training'))
            held = measure(model, holdout)
            report.log(f'Round {rnd}: trained {time.perf_counter() - started:.0f}s; train accuracy {history[-1]["accuracy"]:.1%}, '
                       f'held-out accuracy {held["accuracy"]:.1%}, nll {held["nll"]:.3f}, value loss {held["value_loss"]:.3f}')
            loop.threads(dict(c, workers=c['cores'] // 2), 'selfplay')
            report.stage(f'Round {rnd}: against the bot')
            bots = evaluate(arena, model, c, rnd, progress=ticker(f'Round {rnd}: bot games'))
            report.log(f'Round {rnd}: vs bot ' + ', '.join(f'{["Easy", "Normal", "Hard", "Crazy"][d]} {v["score"]:.0%}'
                                                           for d, v in bots.items()))
            report.status['history'].append(dict(round=rnd, decisions=len(dataset['action']), train=history[-1],
                                                 holdout=held, bot={str(d): v for d, v in bots.items()}))
            sha = save(model, out_path, kind='imitation', round=rnd, difficulty=c['difficulty'], holdout=held,
                       bot={str(d): v for d, v in bots.items()}, recipe={k: c[k] for k in ('modes', 'tribes', 'size', 'domination_turns')})
            report.log(f'Saved {display(out_path)} ({sha[:12]})')
            report.save()
    return dict(model=display(out_path), rounds=c['rounds'])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for key, value in {**IMITATE, 'width': RECIPE['width'], 'blocks': RECIPE['blocks'], 'modes': RECIPE['modes'],
                       'tribes': RECIPE['tribes'], 'domination_turns': RECIPE['domination_turns'],
                       'envs_per_worker': 16, 'seed': None}.items():
        kind = float if type(value) is float else str if type(value) is str else int
        ap.add_argument('--' + key.replace('_', '-'), dest=key, type=kind, default=value)
    ap.add_argument('--init', help='continue from this model instead of a fresh network')
    ap.add_argument('--out', help='model file (default models/imitation_<time>.pt)')
    ap.add_argument('--folder', help='report folder (default logs/manual/imitation_<time>)')
    a = vars(ap.parse_args(argv))
    stamp = f'{datetime.now():%Y%m%d_%H%M%S}'
    out = Path(a.pop('out') or ROOT / 'models' / f'imitation_{stamp}.pt')
    folder = Path(a.pop('folder') or ROOT / 'logs/manual' / f'imitation_{stamp}_{secrets.token_hex(2)}')
    init = a.pop('init')
    extra = {k: a.pop(k) for k in list(IMITATE)}
    if a['seed'] is None:
        a['seed'] = secrets.randbelow(1_000_000_000)
    c = dict(validate(dict(a), dict(RECIPE, **CLASSIC, seed=None)), **extra, init=init)
    report = Report(folder, 'imitation', c)
    lock = Lock(folder.name, 'imitation')
    try:
        lock.acquire()
        report.status['result'] = run(c, report, out)
        report.status['status'] = 'finished'
    except Exception as error:  # noqa: BLE001 - recorded in the report, then re-raised
        report.status.update(status='failed', error=f'{type(error).__name__}: {error}')
        report.log(traceback.format_exc())
        raise
    finally:
        lock.release()
        report.save()
    print(f'Outputs: {folder}')


if __name__ == '__main__':
    main()
