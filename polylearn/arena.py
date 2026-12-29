"""Batched game runner over Polysharp.Native workers.

One ``Arena`` owns ``workers`` C# processes with ``envs_per_worker`` episodes
each. Every exchange sends one request per active episode to every worker,
then reads the replies; decisions are grouped by the policy that controls the
acting seat and evaluated in one batch per policy. The same runner plays
self-play (both seats caller-controlled), model-vs-model matches, and games
against the game's built-in bot (seat 2 played by the original AI).

Game end. The engine ends a match by itself only in some setups (it ends bot
games at the Perfection turn limit, and when no human player is left alive).
With two caller-controlled seats neither Perfection's turn limit nor
Domination's extermination rule ever fires, so the arena applies the win
conditions itself, from the per-player cities and scores the engine reports:

- any mode: a player left with no cities is eliminated (``conquest``);
- Perfection (1): the score leader wins at the turn limit (``limit``);
- Glory (3): the first player to 10,000 points wins (``limit``);
- Domination (2) and Glory: a game reaching its turn cap is adjudicated to the
  score leader (``cap``); trainers may reward that less than a real win.

Free for all. Games of three or more players with several caller-controlled
seats (self-play FFA) go on until one player is left (the engine never ends
them itself; it skips eliminated players). Every seat then gets an
``outcome`` in [0, 1] from its final rank: survivors by score, eliminated
players by how long they lasted; the winner gets 1 and the first one out 0.
Two-player games keep ``outcome = {1: score1, 2: 1 - score1}``.

Imitation. A seat named ``expert`` is played by the built-in AI through the
caller-controlled interface, and its decisions are recorded with the AI's own
choice as the action. ``Game.label`` makes recorded policy seats store the AI's
choice for their decision instead of their own (DAgger-style labels).
"""
from dataclasses import dataclass, field
import time

import numpy as np
import torch

from . import kernel
from .encoding import CONTEXT, EMPIRE, STRATEGY, check_channels, pad_features, pad_planes
from .model import masked_log_softmax
from .recipes import explore_weights  # noqa: F401 - part of the arena API
from .strategy import AUTO_EVERY, choose, persona_bias

REGULAR_TRIBES = (2, 4, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15)      # Aimo .. Zebasi, no special tribes
SPECIAL_TRIBES = (3, 5, 16, 17)                                   # Aquarion, Elyrion, Polaris, Cymanti
TRIBE_NAMES = {2: 'Ai-Mo', 3: 'Aquarion', 4: 'Bardur', 5: 'Elyrion', 6: 'Hoodrick', 7: 'Imperius',
               8: 'Kickoo', 9: 'Luxidoor', 10: 'Oumaji', 11: 'Quetzali', 12: 'Vengir', 13: 'Xin-xi',
               14: 'Yadakk', 15: 'Zebasi', 16: 'Polaris', 17: 'Cymanti'}
DIFFICULTY_NAMES = {0: 'Easy', 1: 'Normal', 2: 'Hard', 3: 'Crazy'}
MODES = {1: 'Perfection', 2: 'Domination', 3: 'Glory'}
GLORY_SCORE = 10000
END_TURN = 0
EXPERT = 'expert'          # seat played by the built-in AI with labelled decisions
TURN_STEP_GUARD = 400      # per player turn; beyond it the policy is made to end its turn


def tribe_pool(name):
    if name == 'regular':
        return REGULAR_TRIBES
    if name == 'all':
        return REGULAR_TRIBES + SPECIAL_TRIBES
    values = tuple(int(v) for v in str(name).replace(' ', '').split(',') if v)
    if len(values) < 1 or any(v not in TRIBE_NAMES for v in values):
        raise ValueError('tribes must be regular, all, or a comma list of tribe ids 2-17')
    return values


def mode_list(text):
    """'2' or '1,2' (repeat a mode to weight it, e.g. '2,2,1') -> tuple of mode ids."""
    try:
        values = tuple(int(v) for v in str(text).replace(' ', '').split(',') if v)
    except ValueError:
        values = ()
    if not values or any(v not in MODES for v in values):
        raise ValueError('modes must be a comma list of 1 (Perfection), 2 (Domination) or 3 (Glory)')
    return values


def tribes_for(seed, pool, players=2):
    """Distinct tribes for ``players`` seats (repeats only when the pool is too small)."""
    rng = np.random.default_rng(seed)
    if len(pool) == 1:
        return [pool[0]] * players
    picks = rng.choice(len(pool), players, replace=len(pool) < players)
    return [int(pool[k]) for k in picks]


def seed_of(run_seed, kind, block, index):
    """Deterministic int32 game seed. ``kind`` separates self-play, telemetry,
    panel, bot and ladder rungs; ``block`` is a generation or rung number."""
    return int((run_seed * 1_000_003 + kind * 179_424_691 + block * 100_003 + index) % 2_000_000_000)


def inputs(reply, game, seat, code=None):
    """Network scalars for ``seat``'s decision: observed scalars, game context, the seat's strategy code
    (``code``, else the game's fixed code for the seat, else none), then its empire (encoding.EMPIRE; zeros
    from a driver build that does not send it)."""
    if code is None:
        code = game.strategy.get(seat, NO_STRATEGY)
        code = NO_STRATEGY if isinstance(code, str) else code
    empire = reply['observation'].get('empire')
    return np.concatenate([reply['observation']['scalars'], context(game.mode, reply.get('turn', 0), game.turns),
                           code, NO_EMPIRE if empire is None else empire]).astype(np.float32)


NO_STRATEGY = np.zeros(STRATEGY, dtype=np.float32)
NO_EMPIRE = np.zeros(EMPIRE, dtype=np.float32)


def context(mode, turn, horizon):
    """Game conditions the network is told about: mode one-hot (modes 1..6), progress and horizon."""
    out = np.zeros(CONTEXT, dtype=np.float32)
    out[mode - 1] = 1.0
    out[6] = min(1.5, turn / max(1, horizon))
    out[7] = horizon / 100.0
    return out


@dataclass
class Game:
    index: int
    seed: int
    tribes: list
    seats: dict                    # {1: policy name, 2: policy name or 'bot'}
    record: tuple = ()             # seats whose decisions enter the rollout
    difficulty: int = 1
    pair: int = -1                 # games sharing a pair id are seat-reversed twins
    mode: int = 1
    turns: int = 30                # turn limit (Perfection) or turn cap (Domination, Glory)
    label: bool = False            # recorded policy seats store the built-in AI's choice as the action
    size: int = 0                  # map size; 0 = the arena's
    strategy: dict = field(default_factory=dict)   # {seat: strategy code} given to that seat's network (strategy.py)
    persona: dict = field(default_factory=dict)    # {seat: persona} style bias for an unrecorded seat (strategy.persona)
    explore: dict = field(default_factory=dict)    # {seat: rate} share of that seat's decisions drawn from ``explore_proposal``


@dataclass
class Result:
    index: int
    seed: int
    tribes: list
    seats: dict
    score1: float                  # seat 1: 1 win, .5 draw, 0 loss
    turns: int
    steps: int
    scores: dict
    terminated: bool               # the game ended on its own terms (not adjudicated at a cap)
    pair: int = -1
    final_potential: dict = field(default_factory=dict)
    mode: int = 1
    ending: str = 'limit'          # conquest | limit | cap | engine
    final_cities: dict = field(default_factory=dict)
    outcome: dict = field(default_factory=dict)    # {seat: 1 best .. 0 worst} for every caller-controlled seat
    size: int = 0


def explore_proposal(kinds, weights=None):
    """Probabilities ``[A]`` of the exploration proposal over one decision's legal list (feature column
    0, ``kinds``): a kind drawn among those present (``weights`` {kind: weight}, default 1; ending the turn
    only when nothing else is legal), then an action of that kind uniformly. Uniform over the actions
    themselves would almost always pick one of the many moves; over kinds, the rare attacks, research,
    training and abilities are tried as often as moving."""
    kinds = np.asarray(kinds)
    present = np.unique(kinds)
    if len(present) > 1:
        present = present[present != END_TURN]
    w = np.array([(weights or {}).get(int(k), 1.0) for k in present], dtype=np.float64)
    w = w / w.sum() if w.sum() > 0 else np.full(len(present), 1.0 / len(present))
    out = np.zeros(len(kinds), dtype=np.float64)
    for k, wk in zip(present, w):
        rows = kinds == k
        out[rows] = wk / rows.sum()
    return out


class Policy:
    """A model plus how it chooses: temperature 0 is greedy."""

    def __init__(self, model, temperature=1.0, name='policy', explore_kinds=None):
        self.model, self.temperature, self.name = model, float(temperature), name
        self.explore_kinds = explore_kinds

    def _network(self, results, shapes):
        """Logits, values and mask of one (padded) batch through PyTorch."""
        device = next(self.model.parameters()).device
        planes = [r['observation']['planes'] for r in results]
        planes = torch.from_numpy(pad_planes(planes) if len(set(shapes)) > 1 else np.stack(planes)).to(device)
        scalars = torch.from_numpy(np.stack([r['inputs'] for r in results])).to(device)
        features, mask = pad_features([r['action_features'] for r in results])
        features, mask = torch.from_numpy(features).to(device), torch.from_numpy(mask).to(device)
        logits, value = self.model(planes, scalars, features, mask)
        return logits.cpu(), value.cpu(), mask.cpu()

    @torch.no_grad()
    def act(self, results, generator, personas=None, explore=None, details=None):
        """``personas``: per decision a persona (strategy.persona) or None; its bias is added to the
        logits before choosing. The returned log-probability is the unbiased network's, at this policy's
        temperature (at temperature 0, which nothing is trained on, at 1).
        ``explore``: per decision a rate e (0 or None: none). Such a decision is drawn from the mixture
        (1 - e) pi + e u, u the kind-stratified ``explore_proposal``, and its returned log-probability is
        the mixture's (the behaviour policy PPO's ratio needs); ``details['net_logp']`` receives the
        network's own log-probability of every chosen action, ``details['explored']`` whether the
        proposal (not the network) drew it.
        Decisions on boards of different sizes share a padded batch when that is cheaper than one
        call per size (``size_groups``); the network computes the same thing either way."""
        shapes = [r['observation']['planes'].shape for r in results]
        ready = kernel.play(self.model, [r['observation']['planes'] for r in results], [r['inputs'] for r in results],
                            [r['action_features'] for r in results])
        groups = [None] if ready else size_groups(shapes)        # the kernel takes all sizes at once
        if len(groups) > 1:
            actions, logps, values = (np.zeros(len(results), np.int64), np.zeros(len(results), np.float32),
                                      np.zeros(len(results), np.float32))
            net, drawn = np.zeros(len(results), np.float32), np.zeros(len(results), bool)
            for rows in groups:
                part = {}
                a, l, v = self.act([results[i] for i in rows], generator,
                                   None if personas is None else [personas[i] for i in rows],
                                   None if explore is None else [explore[i] for i in rows], part)
                actions[rows], logps[rows], values[rows] = a, l, v
                net[rows], drawn[rows] = part['net_logp'], part['explored']
            if details is not None:
                details['net_logp'], details['explored'] = net, drawn
            return actions, logps, values
        logits, value, mask = ready or self._network(results, shapes)
        if personas is not None and any(p is not None for p in personas):
            bias = np.zeros(tuple(mask.shape), dtype=np.float32)
            for i, (r, p) in enumerate(zip(results, personas)):
                if p is not None:
                    bias[i, :len(r['action_features'])] = persona_bias(r['action_features'], p)
            biased = logits + torch.from_numpy(bias)
        else:
            biased = logits
        logp = masked_log_softmax(logits / (self.temperature if self.temperature > 0 else 1.0), mask)
        if self.temperature <= 0:
            action = biased.argmax(-1)
        else:
            tempered = logp if biased is logits else masked_log_softmax(biased / self.temperature, mask)
            action = torch.multinomial(tempered.exp(), 1, generator=generator).squeeze(1)
        chosen = logp.gather(1, action.unsqueeze(1)).squeeze(1)
        action, chosen = action.numpy().copy(), chosen.numpy().copy()
        net, drawn = chosen.copy(), np.zeros(len(results), bool)
        if explore is not None and any(e for e in explore):
            draws = torch.rand(len(results), generator=generator).numpy()
            pi = logp.exp().numpy()
            for i, (r, eps) in enumerate(zip(results, explore)):
                if not eps:
                    continue
                u = explore_proposal(r['action_features'][:, 0], self.explore_kinds)
                if draws[i] < eps:          # the same uniform draw, rescaled, picks the proposal's action
                    a = int(np.searchsorted(np.cumsum(u), draws[i] / eps, side='right'))
                    action[i] = min(a, len(u) - 1)
                    net[i] = logp[i, action[i]].item()
                    drawn[i] = True
                a = action[i]
                chosen[i] = np.log((1 - eps) * pi[i, a] + eps * u[a])
        if details is not None:
            details['net_logp'], details['explored'] = net, drawn
        return action, chosen, value.numpy()


# Cost model of one forward pass on this CPU (mainA_g18, 3 threads): a fixed cost per call plus a
# cost per board tile in the batch. One call costs about as much as 500 extra tiles, so padding an
# 11x11 board to 16x16 (135 tiles) is cheaper than a separate call for a few decisions.
CALL_TILES = 500


def size_groups(shapes, call_tiles=CALL_TILES):
    """Partition decisions (their plane ``shapes``) into batches that minimise the modelled cost:
    each batch pads to its largest board. Sizes are grouped as contiguous runs in area order
    (an exact dynamic programme over at most a handful of sizes). Returns lists of row indices."""
    by_shape = {}
    for i, shape in enumerate(shapes):
        by_shape.setdefault(tuple(shape[-2:]), []).append(i)
    if len(by_shape) <= 1:
        return [list(range(len(shapes)))]
    sizes = sorted(by_shape, key=lambda s: (s[0] * s[1], s))
    counts = [len(by_shape[s]) for s in sizes]
    best, cut = [0.0] + [float('inf')] * len(sizes), [0] * (len(sizes) + 1)
    for j in range(1, len(sizes) + 1):
        for i in range(j):
            h = max(s[0] for s in sizes[i:j])
            w = max(s[1] for s in sizes[i:j])
            cost = best[i] + call_tiles + sum(counts[i:j]) * h * w
            if cost < best[j]:
                best[j], cut[j] = cost, i
    groups, j = [], len(sizes)
    while j > 0:
        i = cut[j]
        groups.append(sorted(k for s in sizes[i:j] for k in by_shape[s]))
        j = i
    return groups[::-1]


def standings(result, key):
    return {s['id']: s.get(key, 0) for s in result.get('scores', [])}


def leader(scores):
    """Seat 1's adjudicated score: 1 if it leads every other player, .5 if tied for the lead, else 0."""
    a = scores.get(1, 0)
    b = max((v for k, v in scores.items() if k != 1), default=0)
    return 1.0 if a > b else 0.0 if a < b else 0.5


def callers(game):
    """Caller-controlled seats (policies and the labelled expert), in order."""
    return sorted(seat for seat, name in game.seats.items() if name != 'bot')


def free_for_all(game):
    """Three or more players with two or more of them caller-controlled (self-play FFA)."""
    return len(game.tribes) > 2 and len(callers(game)) > 1


def ranks(result, fallen):
    """{seat: outcome in [0, 1]} by final rank: players still alive by score, then the eliminated
    by elimination turn (later is better); tied players share their ranks' mean."""
    cities, scores = standings(result, 'cities'), standings(result, 'score')
    seats = sorted(scores)
    n = len(seats)
    if n < 2:
        return {seat: 1.0 for seat in seats}
    key = {seat: (seat not in fallen and cities.get(seat, 0) > 0, fallen.get(seat, 10 ** 6), scores.get(seat, 0))
           for seat in seats}
    order = sorted(seats, key=lambda seat: key[seat], reverse=True)
    out, k = {}, 0
    while k < n:
        j = k
        while j + 1 < n and key[order[j + 1]] == key[order[k]]:
            j += 1
        for seat in order[k:j + 1]:
            out[seat] = 1.0 - (k + j) / 2 / (n - 1)
        k = j + 1
    return out


def ffa_ending(result, game, fallen):
    """(seat-1 outcome, ending) of a free-for-all game if it is over, else None."""
    cities, scores = standings(result, 'cities'), standings(result, 'score')
    how = None
    if result.get('scores') and result.get('turn', 0) >= 1:
        alive = [seat for seat in sorted(cities) if cities.get(seat, 0) > 0]
        # Once every recorded seat (else every caller seat) is out, their places can no longer change.
        if len(alive) <= 1 or not set(alive) & set(game.record or callers(game)):
            how = 'conquest'
    if how is None and game.mode == 3 and max(scores.values(), default=0) >= GLORY_SCORE:
        how = 'limit'
    if how is None and result.get('terminated'):
        how = 'engine'
    if how is None and (result.get('truncated') or not result.get('action_count')):
        how = 'limit' if game.mode == 1 else 'cap'
    if how is None:
        return None
    return ranks(result, fallen).get(1, 0.0), how


def outcomes(result, game, score1, fallen):
    """{seat: outcome} of a finished game for its caller-controlled seats (see the module docstring)."""
    if free_for_all(game):
        table = ranks(result, fallen)
        return {seat: table.get(seat, 0.0) for seat in callers(game)}
    if len(game.tribes) == 2:
        return {1: score1, 2: 1.0 - score1}
    return {1: score1}


def eliminated(result, fallen):
    """Record (in ``fallen``) the turn at which each player was first seen without a city."""
    if result.get('turn', 0) >= 1:
        for seat, count in standings(result, 'cities').items():
            if count <= 0 and seat not in fallen:
                fallen[seat] = int(result.get('turn', 0))
    return fallen


def ending(result, game, fallen=None):
    """(seat-1 score, ending) if the game is over under the rules above, else None.
    With more than two players and only seat 1 caller-controlled (seat 1 against several
    bots), seat 1 loses when it has no city left and wins when no other player has one."""
    if free_for_all(game):
        return ffa_ending(result, game, fallen if fallen is not None else eliminated(result, {}))
    cities, scores = standings(result, 'cities'), standings(result, 'score')
    if result.get('scores') and result.get('turn', 0) >= 1:
        alive = [seat for seat in sorted(cities) if cities.get(seat, 0) > 0]
        if 1 not in alive:
            return (0.5 if not alive else 0.0), 'conquest'
        if alive == [1]:
            return 1.0, 'conquest'
    if game.mode == 3 and max(scores.values(), default=0) >= GLORY_SCORE:
        return leader(scores), 'limit'
    if result.get('terminated'):
        winner = result.get('winner')
        return (1.0 if winner == 1 else 0.0 if winner is not None and winner != 1 else leader(scores)), 'engine'
    if result.get('truncated') or not result.get('action_count'):
        return leader(scores), 'limit' if game.mode == 1 else 'cap'
    return None


def score_diff(result, seat):
    scores = standings(result, 'score')
    other = max((v for k, v in scores.items() if k != seat), default=0)
    return (scores.get(seat, 0) - other) / 1000.0


def city_diff(result, seat):
    cities = standings(result, 'cities')
    return float(cities.get(seat, 0) - max((v for k, v in cities.items() if k != seat), default=0))


class Arena:
    def __init__(self, workers=4, envs_per_worker=8, size=11, seed=0, dll=None):
        from polysharp.client import Worker
        from concurrent.futures import ThreadPoolExecutor
        self.size = int(size)
        with ThreadPoolExecutor(workers) as pool:
            self.workers = list(pool.map(lambda _: Worker(dll), range(workers)))
        check_channels(self.workers[0].channels)
        self.kinds = self.workers[0].metadata['action_kinds']
        self.envs_per_worker = envs_per_worker
        self.generator = torch.Generator().manual_seed(seed)
        self.timings = dict(env=0.0, inference=0.0)
        self.strategy_choices = {}

    def close(self):
        for worker in self.workers:
            try:
                worker.close()
            except Exception:  # noqa: BLE001 - closing a dead worker must not mask the original error
                pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def reset_request(self, env, game):
        bot = 'bot' in game.seats.values()
        if bot and game.seats.get(1) == 'bot':
            raise ValueError('The built-in bot plays seat 2')
        humans = callers(game)
        if humans != list(range(1, len(humans) + 1)):
            raise ValueError('Caller-controlled seats come first; the built-in bots take the rest')
        request = dict(op='reset', env=env, seed=game.seed, size=game.size or self.size, mode=game.mode, tribes=game.tribes,
                       difficulty=game.difficulty, action_names=False)
        if bot:
            request.update(agents=humans, human_players=len(humans), max_turns=game.turns + (5 if game.mode == 1 else 0))
            if game.mode == 1:
                request['turn_limit'] = game.turns
        else:
            request.update(agents=humans, human_players=len(humans), max_turns=game.turns)
        if game.label or EXPERT in game.seats.values():
            request['expert'] = True
        return request

    def strategy_code(self, slot, reply, game, seat, policies):
        """A seat whose strategy is ``auto`` re-chooses it by value every few turns (strategy.choose)."""
        if not isinstance(game.strategy.get(seat), str) or game.seats.get(seat) not in policies:
            return None
        chosen = slot.setdefault('auto', {}).get(seat)
        turn = reply.get('turn', 0)
        if chosen is None or turn - chosen[2] >= AUTO_EVERY:
            base = inputs(reply, game, seat, NO_STRATEGY)
            name, code, _ = choose(policies[game.seats[seat]].model, reply, base)
            chosen = slot['auto'][seat] = (name, code, turn)
            self.strategy_choices[name] = self.strategy_choices.get(name, 0) + 1
        return chosen[1]

    def play(self, games, policies, rollout=None, progress=None, should_stop=None, take=None):
        """Play ``games`` (list of Game); ``policies`` maps names to Policy.
        Decisions of recorded seats are appended to ``rollout``. Returns Results in game order.
        ``take`` replaces the queue of ``games`` by a callable giving the next Game or None (fleet.py)."""
        queue = list(reversed(games))
        if take is None:
            def take():
                return queue.pop() if queue and not (should_stop and should_stop()) else None
        # Two groups of episodes alternate: while one group's batch is simulated by
        # the workers, the other group's decisions are evaluated. Each worker answers
        # its requests in order, so a FIFO of sent batches per worker matches replies.
        slots = [dict(worker=w, env=w * self.envs_per_worker + k, group=k % 2, game=None, request=None)
                 for w in range(len(self.workers)) for k in range(self.envs_per_worker)]
        sent = {w: [] for w in range(len(self.workers))}
        results, steps_total, last_progress = {}, 0, 0.0

        def assign(slot):
            game = take()
            if game is not None:
                slot.update(game=game, steps=0, turn_steps=0, turn=0, request=self.reset_request(slot['env'], game), auto={},
                            fallen={})
            else:
                slot.update(game=None, request=None)

        def dispatch(group):
            by_worker = {}
            for s in slots:
                if s['group'] == group and s['request']:
                    by_worker.setdefault(s['worker'], []).append(s)
            for w, items in by_worker.items():
                self.workers[w].send(op='batch', requests=[s['request'] for s in items])
                sent[w].append((group, items))

        for slot in slots:
            assign(slot)
        for group in (0, 1):
            dispatch(group)

        def advance(group):
            nonlocal steps_total, last_progress
            started = time.perf_counter()
            active, replies = [], {}
            for w, fifo in sent.items():
                if fifo and fifo[0][0] == group:
                    _, items = fifo.pop(0)
                    for s, reply in zip(items, self.workers[w].receive()):
                        replies[id(s)] = reply
                        active.append(s)
            self.timings['env'] += time.perf_counter() - started
            if not active:
                return
            waiting = {}
            for s in active:
                s['request'] = None
                reply = replies[id(s)]
                game = s['game']
                over = ending(reply, game, eliminated(reply, s['fallen']))
                if over:
                    results[game.index] = finished(game, reply, over, s['steps'], s['fallen'], game.size or self.size)
                    assign(s)
                    continue
                seat = int(reply['agent'])
                reply['inputs'] = inputs(reply, game, seat, self.strategy_code(s, reply, game, seat, policies))
                if reply.get('turn', 0) != s['turn']:
                    s['turn'], s['turn_steps'] = reply.get('turn', 0), 0
                s['reply'], s['seat'] = reply, seat
                waiting.setdefault(game.seats[seat], []).append(s)
            started = time.perf_counter()
            for s in waiting.pop(EXPERT, []):
                reply, game, seat = s['reply'], s['game'], s['seat']
                label = int(reply.get('expert_action', -1))
                if label < 0:       # the AI's command is outside the legal list (StayCommand): played, not recorded
                    s['request'] = dict(op='expert_step', env=s['env'])
                else:
                    if rollout is not None and seat in game.record:
                        rollout.add(reply['observation']['planes'], reply['inputs'], reply['action_features'],
                                    label, 0.0, 0.0, score_diff(reply, seat), city_diff(reply, seat),
                                    game.index, seat, s['steps'])
                    s['request'] = dict(op='step', env=s['env'], action=label)
                s['steps'] += 1; s['turn_steps'] += 1; steps_total += 1
            for name, items in waiting.items():
                personas = [s['game'].persona.get(s['seat']) for s in items]
                rates = [s['game'].explore.get(s['seat'], 0.0) for s in items]
                detail = {}
                actions, logps, values = policies[name].act([s['reply'] for s in items], self.generator,
                                                            personas if any(p is not None for p in personas) else None,
                                                            rates if any(rates) else None, detail)
                for s, action, logp, value, net_logp, drawn in zip(items, actions, logps, values, detail['net_logp'],
                                                                   detail['explored']):
                    reply, game, seat = s['reply'], s['game'], s['seat']
                    kinds = reply['action_features'][:, 0]
                    if s['turn_steps'] >= TURN_STEP_GUARD and (kinds == END_TURN).any():
                        action = int(np.flatnonzero(kinds == END_TURN)[0])   # runaway turn guard; not recorded
                    elif rollout is not None and seat in game.record and game.label:
                        if int(reply.get('expert_action', -1)) >= 0:
                            rollout.add(reply['observation']['planes'], reply['inputs'], reply['action_features'],
                                        int(reply['expert_action']), 0.0, value, score_diff(reply, seat), city_diff(reply, seat),
                                        game.index, seat, s['steps'])
                    elif rollout is not None and seat in game.record:
                        rollout.add(reply['observation']['planes'], reply['inputs'], reply['action_features'],
                                    action, logp, value, score_diff(reply, seat), city_diff(reply, seat),
                                    game.index, seat, s['steps'], net_logp=net_logp, explored=drawn)
                    s['request'] = dict(op='step', env=s['env'], action=int(action))
                    s['steps'] += 1; s['turn_steps'] += 1; steps_total += 1
            self.timings['inference'] += time.perf_counter() - started
            dispatch(group)
            if progress and time.monotonic() - last_progress > 1.0:
                last_progress = time.monotonic()
                progress(len(results), len(games), steps_total)

        while any(sent.values()):
            for group in (0, 1):
                advance(group)
        if progress:
            progress(len(results), len(games), steps_total)
        return [results[g.index] for g in games if g.index in results]


def finished(game, reply, over, steps, fallen, size=0):
    """The Result of a game that ``ending`` declared over."""
    score1, how = over
    seats = sorted(set(game.seats) | {1, 2})
    return Result(game.index, game.seed, game.tribes, game.seats, score1, int(reply.get('turn', 0)), steps,
                  standings(reply, 'score'), how != 'cap', game.pair,
                  {seat: score_diff(reply, seat) for seat in seats}, game.mode, how,
                  {seat: city_diff(reply, seat) for seat in seats}, outcomes(reply, game, score1, fallen), size)


def paired_games(names, seeds, pool, modes=(1,), turns=None, start=0, difficulty=1, sizes=(0,)):
    """Seat-reversed pairs: each seed is played twice with the two policies swapping seats.
    Pair k uses mode ``modes[(start + k) % len(modes)]``, map size ``sizes[(start + k) % len(sizes)]``
    (0: the arena's) and the horizon ``turns(mode, size)`` (or ``turns[mode]`` for a dict)."""
    a, b = names
    turns = turns or {1: 30}
    horizon = turns if callable(turns) else (lambda mode, size: turns[mode])
    games = []
    for k, seed in enumerate(seeds):
        tribes, mode = tribes_for(seed, pool), modes[(start + k) % len(modes)]
        size = sizes[(start + k) % len(sizes)]
        for j, seats in enumerate(({1: a, 2: b}, {1: b, 2: a})):
            games.append(Game(start + 2 * k + j, seed, tribes, seats, pair=start + k, mode=mode, turns=horizon(mode, size),
                              difficulty=difficulty, size=size))
    return games


def score_for(result, name):
    """Score of policy ``name`` in a finished game (1 win, .5 draw, 0 loss)."""
    return result.score1 if result.seats[1] == name else 1.0 - result.score1


def pair_scores(results, name):
    """Ordered list of game scores for ``name``, complete pairs only (for the evidence test)."""
    by_pair = {}
    for r in results:
        by_pair.setdefault(r.pair, []).append(r)
    out = []
    for pair in sorted(by_pair):
        twins = sorted(by_pair[pair], key=lambda r: r.index)
        if len(twins) == 2:
            out += [score_for(r, name) for r in twins]
    return out
