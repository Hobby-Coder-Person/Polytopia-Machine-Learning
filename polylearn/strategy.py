"""Strategy codes: the operational level of play, as a small vector the network is told.

A strategy ``z`` says which army a player is building towards over the next few
turns: the shares of six unit classes (infantry, mounted, ranged, heavy, naval,
support) plus one flag that says a strategy is given at all. With the flag at 0
the network plays as it always did (the columns start at zero weight), so every
older model is a strategy-conditioned model that ignores its strategy.

Where the codes come from:

- **Hindsight labels.** For a recorded decision at turn t, the strategy is the
  army the same player actually fielded over turns t+1 .. t+``HORIZON`` of that
  game, read from its own observation planes. Training the policy on its own
  (or the bot's) moves under those labels teaches it how to play *towards* an
  army mix (``hindsight``).
- **Chosen codes.** In self-play a seat can be handed a code for the game (or
  re-drawn every few turns) so that every strategy gets practised, and the value
  head learns V(state, z): how well the game goes for that strategy. The
  strategic level then picks argmax_z V(state, z) over the candidate codes
  (``CANDIDATES``), and search can refine that choice with rollouts.
"""
import numpy as np

from .encoding import INDEX, STRATEGY, STRATEGY_COLUMNS

CLASSES = ('infantry', 'mounted', 'ranged', 'heavy', 'naval', 'support')
assert STRATEGY == len(CLASSES) + 1  # shares + "a strategy is given" flag
HORIZON = 8                          # hindsight window in turns

# Unit type id (UnitData enum, game version 123) -> class index.
_CLASS_OF = {
    2: 0, 11: 0, 5: 0, 37: 0, 40: 0, 46: 0, 48: 0, 49: 0, 51: 0, 13: 0,      # warrior swordsman defender dagger pirate mermaids bunny
    3: 1, 4: 1, 23: 1, 28: 1, 31: 1, 58: 1,                                    # rider knight battlesled hexapod kiton ciru
    9: 2, 8: 2, 25: 2, 47: 2, 55: 2, 30: 2, 32: 2,                             # archer catapult icearcher mermaidarcher aquapult phychi exida
    12: 3, 15: 3, 17: 3, 18: 3, 19: 3, 24: 3, 26: 3, 27: 3, 29: 3, 33: 3, 34: 3, 52: 3, 59: 3, 21: 3,   # giant and other heavies
    41: 4, 42: 4, 43: 4, 44: 4, 45: 4, 35: 4, 53: 4, 54: 4, 57: 4,             # ships, raychi, shark, siren, island
    1: 5, 10: 5, 36: 5, 38: 5, 39: 5, 50: 5, 22: 5, 20: 5, 56: 5, 60: 5, 61: 5, 62: 5,   # scout mindbender shaman cloaks mooni ...
}
CLASS_OF = np.full(64, -1, dtype=np.int64)
for _unit, _cls in _CLASS_OF.items():
    CLASS_OF[_unit] = _cls

# Candidate strategies the strategic level chooses between (shares; normalised).
CANDIDATES = {
    'infantry rush': (0.7, 0.1, 0.1, 0.1, 0.0, 0.0),
    'cavalry': (0.2, 0.6, 0.1, 0.1, 0.0, 0.0),
    'knights': (0.1, 0.8, 0.0, 0.1, 0.0, 0.0),
    'siege': (0.3, 0.0, 0.5, 0.2, 0.0, 0.0),
    'giants': (0.3, 0.1, 0.1, 0.5, 0.0, 0.0),
    'navy': (0.2, 0.0, 0.1, 0.1, 0.6, 0.0),
    'balanced': (0.35, 0.2, 0.2, 0.15, 0.05, 0.05),
}


def army(planes):
    """Unit counts per class of the player's own units, from one observation ``[C, H, W]``."""
    types = planes[INDEX['unit_type']].astype(np.int64).clip(0, 63)
    mine = planes[INDEX['unit_self']] > 0
    cls = CLASS_OF[types[mine]]
    return np.bincount(cls[cls >= 0], minlength=len(CLASSES)).astype(np.float32)


def code(shares):
    """Strategy vector for class shares (normalised), with the flag set."""
    s = np.asarray(shares, dtype=np.float32)
    total = s.sum()
    out = np.zeros(STRATEGY, dtype=np.float32)
    if total > 0:
        out[:len(CLASSES)] = s / total
        out[-1] = 1.0
    return out


NONE = np.zeros(STRATEGY, dtype=np.float32)


def hindsight(data, horizon=HORIZON):
    """Strategy codes for every decision of a finished rollout: the army mix its player
    fielded over the following ``horizon`` turns (flag 0 when it fielded none).

    Uses each decision's own planes; the turn is ``scalars[:, 0] * 100``."""
    n = len(data['action'])
    out = np.zeros((n, STRATEGY), dtype=np.float32)
    if not n:
        return out
    turn = np.rint(data['scalars'][:, 0] * 100).astype(np.int64)
    order = np.lexsort((data['step'], data['seat'], data['game']))
    boundaries = np.flatnonzero(np.diff(data['game'][order]) | np.diff(data['seat'][order])) + 1
    for chunk in np.split(order, boundaries):
        if not len(chunk):
            continue
        # One army reading per turn: the last decision of each turn.
        turns = turn[chunk]
        last = np.flatnonzero(np.append(np.diff(turns) != 0, True))
        per_turn = {int(turns[k]): army(data['planes'][chunk[k]].astype(np.float32)) for k in last}
        keys = np.array(sorted(per_turn))
        armies = np.stack([per_turn[k] for k in keys])
        cum = np.vstack([np.zeros((1, len(CLASSES)), np.float32), np.cumsum(armies, 0)])
        for t in np.unique(turns):
            lo = np.searchsorted(keys, t + 1)
            hi = np.searchsorted(keys, t + horizon, side='right')
            total = cum[hi] - cum[lo]
            out[chunk[turns == t]] = code(total)
    return out


AUTO = 'auto'        # a seat whose strategy the network picks itself (see ``choose``)
AUTO_EVERY = 5       # turns between re-choosing an automatic strategy


def candidate_codes(include_none=True):
    names = (['none'] if include_none else []) + list(CANDIDATES)
    codes = ([NONE] if include_none else []) + [code(v) for v in CANDIDATES.values()]
    return names, np.stack(codes)


def choose(model, reply, base, include_none=True):
    """The strategic level: argmax over candidate codes of the network's value V(state, z).

    ``base`` are the decision's inputs (arena.inputs); their strategy code is replaced. Returns (name, code, values)."""
    import torch
    from .encoding import pad_features
    names, codes = candidate_codes(include_none)
    n = len(codes)
    planes = torch.from_numpy(np.repeat(reply['observation']['planes'][None].astype(np.float32), n, 0))
    scalars = np.repeat(base[None], n, 0).astype(np.float32)
    scalars[:, STRATEGY_COLUMNS] = codes
    scalars = torch.from_numpy(scalars)
    features, mask = pad_features([reply['action_features']] * n)
    with torch.no_grad():
        _, value = model(planes, scalars, torch.from_numpy(features), torch.from_numpy(mask))
    best = int(value.argmax())
    return names[best], codes[best], value.numpy()


def armies(planes):
    """Unit counts per class for a stack of observations ``[N, C, H, W]`` -> ``[N, classes]``."""
    types = planes[:, INDEX['unit_type']].astype(np.int64).clip(0, 63)
    mine = planes[:, INDEX['unit_self']] > 0
    cls = np.where(mine, CLASS_OF[types], -1)
    return np.stack([(cls == k).sum((1, 2)) for k in range(len(CLASSES))], 1).astype(np.float32)


def following(data):
    """How closely each decision's own army matches its strategy code: 1 - half the L1 distance
    between the class shares and the code's shares (1 = exact, 0 = disjoint). Zero where no code is given."""
    z = data['scalars'][:, STRATEGY_COLUMNS]
    given = z[:, -1] > 0.5
    out = np.zeros(len(z), dtype=np.float32)
    if given.any():
        counts = armies(data['planes'][given])
        totals = counts.sum(1, keepdims=True)
        shares = np.divide(counts, totals, out=np.zeros_like(counts), where=totals > 0)
        out[given] = 1.0 - 0.5 * np.abs(shares - z[given, :len(CLASSES)]).sum(1)
    return out


def draw(rng):
    """A random strategy code for a self-play seat: a named candidate or a random mix."""
    if rng.random() < 0.5:
        names = list(CANDIDATES)
        return code(CANDIDATES[names[int(rng.integers(len(names)))]])
    return code(rng.dirichlet(np.full(len(CLASSES), 0.5)))


# ---------------------------------------------------------------- personas
# A persona is a style forced onto an opponent: its network still chooses, but training its
# favourite units and researching the techs that lead to them get a logit bonus (and units it
# avoids a malus). The learner then meets knight rushers, archer turtles, navies ... and must
# learn their counters. Only unrecorded seats get personas, so PPO's log-probabilities stay exact.
TRAIN_KIND, RESEARCH_KIND = 4, 5
PERSONA_UNITS = {'warrior': 2, 'rider': 3, 'knight': 4, 'defender': 5, 'catapult': 8, 'archer': 9, 'mindbender': 10,
                 'swordsman': 11, 'scoutship': 42, 'bombership': 41, 'giant': 12, 'cloak': 38}
_TECH_GRAPH = None


def tech_graph():
    """(unit idx -> tech idx that unlocks it, tech idx -> prerequisite tech idx) from the installed game data."""
    global _TECH_GRAPH
    if _TECH_GRAPH is None:
        import json
        from pathlib import Path
        files = sorted(Path(__file__).resolve().parents[1].glob('gamedata/GameLogicData*.json'),
                       key=lambda p: int(p.stem.replace('GameLogicData', '') or 0))
        data = json.loads(files[-1].read_text(encoding='utf-8'))
        techs, units = data['techData'], data['unitData']
        unlock, parent = {}, {}
        for tech in techs.values():
            for unit in tech.get('unitUnlocks') or ():
                if unit in units and tech['idx'] != 0:
                    unlock.setdefault(units[unit]['idx'], tech['idx'])
            for child in tech.get('techUnlocks') or ():
                if child in techs:
                    parent.setdefault(techs[child]['idx'], tech['idx'])
        _TECH_GRAPH = (unlock, parent)
    return _TECH_GRAPH


def persona(rng, strength=None):
    """A random style: 1-2 favourite units (+ the tech path to them, + a random extra tech) and
    sometimes a unit it refuses. Returns {'units', 'techs', 'avoid', 'bonus', 'name'}."""
    unlock, parent = tech_graph()
    names = list(PERSONA_UNITS)
    picks = [names[k] for k in rng.choice(len(names), int(rng.integers(1, 3)), replace=False)]
    units = {PERSONA_UNITS[n] for n in picks}
    techs = set()
    for u in units:
        t = unlock.get(u)
        while t is not None and t != 0:
            techs.add(t)
            t = parent.get(t)
    all_techs = sorted(set(parent) | set(parent.values()) - {0})
    techs.add(int(all_techs[int(rng.integers(len(all_techs)))]))
    avoid = set()
    if rng.random() < 0.5:
        others = [n for n in names if n not in picks]
        avoid.add(PERSONA_UNITS[others[int(rng.integers(len(others)))]])
    bonus = float(strength if strength is not None else rng.uniform(1.5, 3.5))
    return dict(units=units, techs=techs, avoid=avoid, bonus=bonus, name='+'.join(picks))


def persona_bias(features, p):
    """Additive logits ``[A]`` for one decision's action features under persona ``p``."""
    kind, param = features[:, 0], features[:, 5]
    bias = np.zeros(len(features), dtype=np.float32)
    train, research = kind == TRAIN_KIND, kind == RESEARCH_KIND
    bias[train & np.isin(param, list(p['units']))] += p['bonus']
    bias[research & np.isin(param, list(p['techs']))] += p['bonus']
    bias[train & np.isin(param, list(p['avoid']))] -= p['bonus']
    return bias
