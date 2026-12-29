"""Turn-level search on the real engine: sample several plans for a whole turn, keep the best.

A Polytopia turn is a sequence of 10-100 actions before the opponent moves, so
move-by-move tree search barely reaches the opponent's reply. This search works
on whole turns instead. At the first decision of a searching seat's turn the
engine state is saved (Polysharp.Native ``save``/``load`` take well under 2 ms)
and copied into ``k`` candidate episodes. Each candidate plays the turn with the
network (candidate 0 greedily, the rest sampled at ``temperature``) up to the
point where it chooses to end the turn. A candidate is scored by what PPO
optimises from the root: the shaping potential it reached plus the network's
value there (or the real result if the game ended during the turn). The best
candidate's actions are then replayed on the real episode, which ends the turn
and lets the opponent move.

The search uses nothing the player could not know. The opponent's reply is never
simulated: candidates stop before End turn. And because the candidates play on
copies of the real game, a plan also stops at the first action that uncovers
something (tiles under the fog, the contents of a ruin) and is scored without
looking at it; after that action has been played for real, the rest of the turn
is searched again.

  python polylearn/search.py MODEL.pt [--games 48] [--difficulty 3] [--k 8] [--baseline]
"""
import argparse
from pathlib import Path
import sys
import time

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = 'polylearn'   # noqa: A001

import numpy as np  # noqa: E402
import torch  # noqa: E402

from .arena import END_TURN, TURN_STEP_GUARD, Policy, city_diff, ending, finished, inputs, score_diff, seed_of, tribe_pool  # noqa: E402
from .encoding import INDEX  # noqa: E402
from .strategy import persona  # noqa: E402

WIN = 100.0


def known(reply):
    """How many tiles the acting player has uncovered."""
    return int((reply['observation']['planes'][INDEX['visible']] > 0).sum())


class TurnSearch:
    """Searching games against the built-in bot over ``workers`` Polysharp processes."""

    def __init__(self, model, cfg, k=8, temperature=1.0, workers=3, size=11, seed=0, pool=None, strategies=None,
                 personas=0.0, margin=0.2, fair=True):
        """``pool``: existing Polysharp workers to use (and not close) instead of starting ``workers`` new ones.
        ``strategies``: strategy codes for the candidates (candidate j follows ``strategies[j % n]``), so the
        search also compares strategies, each plan scored by the value under its own code (strategic search).
        ``personas``: the fraction of sampled candidates that play their turn in a random style
        (strategy.persona: bonuses for some units and techs), so the search also weighs strategic detours.
        ``margin``: a sampled plan replaces the greedy one only if it scores at least this much more. Plan
        scores are noisy value estimates, and the best of k noisy scores is biased upwards (the winner's
        curse), the more so the larger k is.
        ``fair=False`` lets the plans look at what their actions uncover, as versions before 0.4 did: only for
        measuring how much of an older result came from that."""
        from polysharp.client import Worker
        from concurrent.futures import ThreadPoolExecutor
        self.policy = Policy(model, temperature, 'search')
        self.greedy = Policy(model, 0.0, 'greedy')
        self.cfg, self.k, self.size = dict(cfg, **getattr(model, 'shaping', {})), int(k), int(size)     # the model's own shaping
        self.owned = pool is None
        if pool is not None:
            self.workers = list(pool)
        else:
            with ThreadPoolExecutor(workers) as threads:
                self.workers = list(threads.map(lambda _: Worker(), range(workers)))
        self.generator = torch.Generator().manual_seed(seed)
        self.personas = float(personas)
        self.margin = float(margin)
        self.persona_rng = np.random.default_rng(seed + 17)
        self.strategies = None if strategies is None else [np.asarray(z, np.float32) for z in strategies]
        self.rollout = None      # an encoding.Rollout to record the chosen plans' decisions (search distillation)
        kinds = self.workers[0].metadata['action_kinds'] if self.workers else ()
        self.fair, self.ruins = bool(fair), {i for i, name in enumerate(kinds) if name.removesuffix('Command') == 'ExamineRuins'}
        self.stats = dict(turns=0, uncovered=0, candidates=0, decisions=0, replayed=0, changed=0)

    def close(self):
        for w in self.workers if self.owned else []:
            try:
                w.close()
            except Exception:  # noqa: BLE001
                pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ------------------------------------------------------------ transport
    def exchange(self, requests):
        """requests: list of (worker, request). Sends one batch per worker; returns replies in order."""
        by_worker = {}
        for i, (w, r) in enumerate(requests):
            by_worker.setdefault(w, []).append((i, r))
        for w, items in by_worker.items():
            self.workers[w].send(op='batch', requests=[r for _, r in items])
        out = [None] * len(requests)
        for w, items in by_worker.items():
            for (i, _), reply in zip(items, self.workers[w].receive()):
                out[i] = reply
        return out

    def inputs(self, reply, game, code=None):
        reply['inputs'] = inputs(reply, game, int(reply.get('agent') or 1), code)
        return reply

    def potential(self, reply, seat):
        c = self.cfg
        return c['shaping'] * score_diff(reply, seat) + c['city_shaping'] * city_diff(reply, seat)

    # ------------------------------------------------------------ play
    def play(self, games, progress=None, rollout=None):
        """``games``: Game list with seats {1: 'model', 2...: 'bot'}. Returns Results in game order.
        With ``rollout``, every decision of the plans the search chose is recorded with its chosen action."""
        self.rollout = rollout
        per_worker = -(-len(games) // len(self.workers))
        slots = []
        for i, game in enumerate(games):
            w, local = i // per_worker, i % per_worker
            base = local * (self.k + 1)
            slots.append(dict(game=game, worker=w, main=base, cands=list(range(base + 1, base + 1 + self.k)), steps=0))
        resets = []
        for s in slots:
            g = s['game']
            req = dict(op='reset', env=s['main'], seed=g.seed, size=g.size or self.size, mode=g.mode, tribes=g.tribes,
                       difficulty=g.difficulty, action_names=False, agents=[1], human_players=1,
                       max_turns=g.turns + (5 if g.mode == 1 else 0))
            if g.mode == 1:
                req['turn_limit'] = g.turns
            for env in [s['main']] + s['cands']:      # candidates need an episode with the same settings to load into
                resets.append((s['worker'], dict(req, env=env)))
        replies = self.exchange(resets)
        for i, s in enumerate(slots):
            s['reply'] = replies[i * (self.k + 1)]
        results = {}
        while True:
            active = []
            for s in slots:
                if s['game'].index in results:
                    continue
                over = ending(s['reply'], s['game'])
                if over:
                    results[s['game'].index] = self.result(s, over)
                    continue
                active.append(s)
            if progress:
                progress(len(results), len(games))
            if not active:
                break
            self.turn(active)
        return [results[g.index] for g in games]

    def result(self, s, over):
        return finished(s['game'], s['reply'], over, s['steps'], {}, s['game'].size or self.size)

    def turn(self, active):
        """Search and play one turn of the model's seat in every active game, or its part up to a discovery."""
        plans = [[s, actions] for s, actions in self.plan(active)]
        while plans:
            # A plan replays exactly on the live episode; should a legal list ever differ, stop and search again.
            plans = [p for p in plans if p[1][0] < p[0]['reply']['action_count']]
            if not plans:
                break
            replies = self.exchange([(s['worker'], dict(op='step', env=s['main'], action=actions[0])) for s, actions in plans])
            nxt = []
            for (s, actions), reply in zip(plans, replies):
                s['steps'] += 1; self.stats['replayed'] += 1
                s['reply'] = self.inputs(reply, s['game'])
                rest = actions[1:]
                if rest and not ending(reply, s['game']):
                    nxt.append([s, rest])
            plans = nxt

    def plan(self, active):
        """The best sampled plan for the acting seat's current turn in each slot: [(slot, action indices)].
        A slot is a dict with ``worker``, ``main`` and ``cands`` (env ids on that worker), ``reply`` and ``game``."""
        saved = self.exchange([(s['worker'], dict(op='save', env=s['main'])) for s in active])
        loads = []
        for s, st in zip(active, saved):
            for env in s['cands']:
                loads.append((s['worker'], dict(op='load', env=env, state=st['state'])))
        replies = self.exchange(loads)
        cands = []          # one dict per candidate across all games
        for i, s in enumerate(active):
            seat = int(s['reply']['agent'])
            root = self.potential(s['reply'], seat)
            for j, env in enumerate(s['cands']):
                cands.append(dict(slot=s, env=env, j=j, seat=seat, root=root, actions=[], score=None,
                                  code=None if self.strategies is None else self.strategies[j % len(self.strategies)],
                                  persona=persona(self.persona_rng) if j and self.persona_rng.random() < self.personas else None,
                                  reply=None))
                cands[-1]['reply'] = self.inputs(replies[i * self.k + j], s['game'], cands[-1]['code'])
        self.stats['turns'] += len(active); self.stats['candidates'] += len(cands)
        running = cands
        while running:
            greedy = [c for c in running if c['j'] == 0]
            sampled = [c for c in running if c['j'] != 0]
            steps = []
            for group, policy in ((greedy, self.greedy), (sampled, self.policy)):
                if not group:
                    continue
                styles = [c['persona'] for c in group]
                actions, _, values = policy.act([c['reply'] for c in group], self.generator,
                                                styles if any(x is not None for x in styles) else None)
                self.stats['decisions'] += len(group)
                for c, action, value in zip(group, actions, values):
                    c['value'], c['before'] = float(value), self.potential(c['reply'], c['seat'])
                    kinds = c['reply']['action_features'][:, 0]
                    if len(c['actions']) >= TURN_STEP_GUARD and (kinds == END_TURN).any():
                        action = int(np.flatnonzero(kinds == END_TURN)[0])
                    if self.rollout is not None:     # the decision as the searching player saw it
                        r = c['reply']
                        c.setdefault('trace', []).append((r['observation']['planes'], r['inputs'], r['action_features'], int(action),
                                                          score_diff(r, c['seat']), city_diff(r, c['seat'])))
                    if kinds[int(action)] == END_TURN:
                        c['score'] = c['before'] + c['value'] - c['root']
                        c['actions'].append(int(action))
                    else:
                        c['actions'].append(int(action))
                        steps.append(c)
            replies = self.exchange([(c['slot']['worker'], dict(op='step', env=c['env'], action=a))
                                     for c in steps for a in [c['actions'][-1]]])
            running = []
            for c, reply in zip(steps, replies):
                game = c['slot']['game']
                over = ending(reply, game)
                if over:
                    won = over[0] if c['seat'] == 1 else 1 - over[0]
                    c['score'] = WIN * (2 * won - 1)
                    continue
                if int(reply['agent']) != c['seat'] or reply.get('turn') != c['slot']['reply'].get('turn'):
                    # The turn ended without an explicit End turn (engine forced it): score where it stopped,
                    # with the last value seen (without one it would compare 0 to the other plans' values).
                    c['score'] = self.potential(reply, c['seat']) + c['value'] - c['root']
                    continue
                last = c['reply']['action_features'][c['actions'][-1]][0]
                if self.fair and (last in self.ruins or known(reply) > known(c['reply'])):
                    c['score'] = c['before'] + c['value'] - c['root']      # as it looked before the discovery
                    self.stats['uncovered'] += 1
                    continue
                c['reply'] = self.inputs(reply, game, c['code'])
                running.append(c)
        # Choose.
        by_slot = {}
        for c in cands:
            by_slot.setdefault(id(c['slot']), []).append(c)
        chosen = []
        for s in active:
            plans = by_slot[id(s)]
            best = max(plans, key=lambda c: (c['score'], -c['j']))
            greedy = next((c for c in plans if c['j'] == 0), None)
            if greedy is not None and best['score'] < greedy['score'] + self.margin:
                best = greedy
            self.stats['changed'] += best['j'] != 0
            chosen.append((s, list(best['actions'])))
            if self.rollout is not None:     # search distillation: the chosen plan's decisions become labels
                for planes, inputs, features, action, potential, cities in best.get('trace', []):
                    self.rollout.add(planes, inputs, features, action, 0.0, 0.0, potential, cities,
                                     s['game'].index, best['seat'], s['steps'] + s.setdefault('recorded', 0))
                    s['recorded'] += 1
        return chosen


def bot_games(cfg, n, difficulty, run_seed, block=0, kind=31, size=0):
    """``n`` games of the model (seat 1) against ``cfg['bot_players']`` built-in bots."""
    from .loop import bot_game, game_mode
    pool = tribe_pool(cfg['tribes'])
    out = []
    for i in range(n):
        seed = seed_of(run_seed, kind, block, i)
        mode, turns = game_mode(cfg, i)
        out.append(bot_game(i, seed, pool, 'model', cfg, mode, turns, difficulty, size))
    return out


def main(argv=None):
    from .model import load
    from .recipes import CLASSIC, RECIPE, validate
    from . import loop
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('model')
    ap.add_argument('--games', type=int, default=48)
    ap.add_argument('--difficulty', type=int, default=3)
    ap.add_argument('--k', type=int, default=8)
    ap.add_argument('--temperature', type=float, default=1.0)
    ap.add_argument('--workers', type=int, default=3)
    ap.add_argument('--threads', type=int, default=3)
    ap.add_argument('--seed', type=int, default=7)
    ap.add_argument('--modes', default='2')
    ap.add_argument('--baseline', action='store_true', help='also play the same games without search')
    a = ap.parse_args(argv)
    torch.set_num_threads(a.threads)
    model, _ = load(a.model)
    cfg = validate(dict(modes=a.modes, seed=a.seed), dict(RECIPE, **CLASSIC, seed=None))
    games = bot_games(cfg, a.games, a.difficulty, a.seed)
    if a.baseline:
        started = time.perf_counter()
        with loop.open_arena(dict(cfg, workers=a.workers, envs_per_worker=max(1, a.games // a.workers)), a.seed) as arena:
            plain = arena.play(games, {'model': Policy(model, cfg['match_temperature'], 'model')})
        print(f'plain:  score {np.mean([r.score1 for r in plain]):.1%} over {len(plain)} games '
              f'(conquest {np.mean([r.ending == "conquest" for r in plain]):.0%}) in {time.perf_counter() - started:.0f}s', flush=True)
    started = time.perf_counter()
    with TurnSearch(model, cfg, k=a.k, temperature=a.temperature, workers=a.workers, seed=a.seed) as search:
        results = search.play(games)
        stats = search.stats
    print(f'search: score {np.mean([r.score1 for r in results]):.1%} over {len(results)} games '
          f'(conquest {np.mean([r.ending == "conquest" for r in results]):.0%}) in {time.perf_counter() - started:.0f}s; '
          f'{stats}', flush=True)


if __name__ == '__main__':
    main()
