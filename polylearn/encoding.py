"""Observation and action encoding shared by the model, the arena and the trainer.

Polysharp.Native returns 24 channel-major planes ``[channel, y, x]`` whose values
are engine enum IDs or small counts, plus a dynamic legal list described by an
``(A, 7)`` feature matrix (kind, origin x/y, target x/y, parameter, opponent;
-1 when absent). Slot positions are not stable between states, so the policy
scores each candidate from its features (pointer style).

Storage: planes as float16 (exact for every integer the engine emits; unit
health keeps three significant digits), action features as ragged int16 rows
with offsets. One 11x11 decision costs about 6 KB. A rollout over several map
sizes pads the smaller boards to the largest (bottom and right) with
``OFF_BOARD`` terrain and records each decision's own ``extent``; the network
ignores the padding (model.py), and ``ppo.batch`` crops a batch back to the
largest board it holds.
"""
import numpy as np

CHANNELS = ('terrain', 'owner_self', 'owner_enemy', 'capital', 'road', 'route', 'unit_self',
            'unit_enemy', 'unit_type', 'unit_health', 'unit_ready', 'improvement',
            'improvement_level', 'resource', 'visible', 'climate', 'altitude', 'unit_effects',
            'tile_effects', 'city_population', 'city_xp', 'city_production', 'unit_xp',
            'passenger_type')
INDEX = {name: i for i, name in enumerate(CHANNELS)}

# Categorical channels -> (vocabulary, embedding width). Vocabularies cover the
# installed game's enums (TerrainData 9, UnitData 63, ImprovementData 56,
# ResourceData 10, TribeType 18 as climate) with headroom; larger IDs clamp.
CATEGORICAL = {'terrain': (16, 8), 'unit_type': (64, 16), 'improvement': (64, 16),
               'resource': (16, 8), 'climate': (32, 8), 'passenger_type': (64, 8)}
BITMASKS = ('unit_effects', 'tile_effects')   # 8 bits each
# Numeric channels and divisors that bring them near [-1, 1].
NUMERIC = {'owner_self': 1, 'owner_enemy': 1, 'capital': 1, 'road': 1, 'route': 1,
           'unit_self': 1, 'unit_enemy': 1, 'unit_health': 4, 'unit_ready': 1,
           'improvement_level': 4, 'visible': 1, 'altitude': 2, 'city_population': 8,
           'city_xp': 10, 'city_production': 3, 'unit_xp': 1}
OBSERVED_SCALARS = 5   # turn/100, stars/50, score/10000, legal actions/100, phase
CONTEXT = 8            # game mode one-hot (modes 1..6), turn / horizon, horizon / 100 (see arena.context)
STRATEGY = 7           # strategy code: six unit-class shares + a given-flag (see strategy.py; zeros = none)
SCALARS = OBSERVED_SCALARS + CONTEXT + STRATEGY
STRATEGY_COLUMNS = slice(OBSERVED_SCALARS + CONTEXT, SCALARS)      # where the strategy code sits in a decision's inputs
# The player's own empire and the public standings, appended after SCALARS (Polysharp.Native ``Empire``):
# 16 standings (players, alive, met, share ahead, score lead x2, score share, own / best met / all met
# cities, kills, casualties, income, tech count, 2 spare), 64 own technologies, 24 own tribe. Only the
# network's ``empire`` part reads them; models without it, and rollouts recorded before, work unchanged.
EMPIRE = 16 + 64 + 24
INPUTS = SCALARS + EMPIRE
FEATURE_WIDTH = 7
KINDS = 32          # 31 action kinds in game version 123
PARAMETERS = 256    # parameter + 1, clamped (techs 0..50, city rewards up to 100)
OPPONENTS = 20      # opponent id + 1, clamped
OFF_BOARD = -1      # terrain value of padding outside a smaller map (the engine's terrain ids are >= 0)


def check_channels(channels):
    """Refuse a worker whose plane layout differs from the one the network expects."""
    if tuple(channels) != CHANNELS:
        raise RuntimeError(f'Unexpected observation channels from Polysharp: {channels}')


class Rollout:
    """Append-only decision buffer; ``finish`` converts it to contiguous arrays."""

    def __init__(self):
        self.planes, self.scalars, self.features = [], [], []
        self.action, self.logp, self.value, self.potential, self.cities = [], [], [], [], []
        self.net_logp = []      # the network's own log-probability (differs from ``logp`` where exploration was possible)
        self.explored = []      # the exploration proposal, not the network, drew the action
        self.game, self.seat, self.step = [], [], []
        self.parts = []         # finished rollouts of other processes (``absorb``)

    def add(self, planes, scalars, features, action, logp, value, potential, cities, game, seat, step, net_logp=None,
            explored=False):
        self.planes.append(planes.astype(np.float16))
        self.scalars.append(np.asarray(scalars, dtype=np.float32))
        self.features.append(features.astype(np.int16))
        self.action.append(int(action)); self.logp.append(float(logp)); self.value.append(float(value))
        self.net_logp.append(float(logp if net_logp is None else net_logp)); self.explored.append(bool(explored))
        self.potential.append(float(potential)); self.cities.append(float(cities)); self.game.append(int(game)); self.seat.append(int(seat))
        self.step.append(int(step))

    def __len__(self):
        return len(self.action) + sum(len(p['action']) for p in self.parts)

    def absorb(self, part):
        """Add a finished rollout (a ``finish`` dict) recorded by another process."""
        self.parts.append(part)

    def finish(self):
        if self.parts:
            parts, self.parts = self.parts, []
            return merge(([self.finish()] if self.action else []) + parts) or self.finish()
        counts = np.array([len(f) for f in self.features], dtype=np.int64)
        offsets = np.zeros(len(counts) + 1, dtype=np.int64)
        np.cumsum(counts, out=offsets[1:])
        empty = np.zeros((0, FEATURE_WIDTH), dtype=np.int16)
        return dict(
            planes=pad_planes(self.planes) if self.planes else np.zeros((0, len(CHANNELS), 1, 1), np.float16),
            extent=np.array([max(p.shape[-2:]) for p in self.planes], dtype=np.int16),
            scalars=np.stack(self.scalars) if self.scalars else np.zeros((0, INPUTS), np.float32),
            features=np.concatenate(self.features) if self.features else empty,
            offsets=offsets, action=np.array(self.action, dtype=np.int64),
            logp=np.array(self.logp, dtype=np.float32), net_logp=np.array(self.net_logp, dtype=np.float32),
            explored=np.array(self.explored, dtype=bool), value=np.array(self.value, dtype=np.float32),
            potential=np.array(self.potential, dtype=np.float32), cities=np.array(self.cities, dtype=np.float32), game=np.array(self.game, dtype=np.int64),
            seat=np.array(self.seat, dtype=np.int64), step=np.array(self.step, dtype=np.int64))


def pad_planes(planes, dtype=None):
    """Stack observations ``[C, H, W]`` of possibly different map sizes into ``[N, C, H, W]``.
    Smaller boards keep their top-left corner; the rest is ``OFF_BOARD`` terrain and zeros."""
    shapes = {p.shape for p in planes}
    dtype = dtype or planes[0].dtype
    if len(shapes) == 1:
        return np.stack(planes).astype(dtype, copy=False)
    h = max(p.shape[-2] for p in planes)
    w = max(p.shape[-1] for p in planes)
    out = np.zeros((len(planes), planes[0].shape[0], h, w), dtype=dtype)
    out[:, INDEX['terrain']] = OFF_BOARD
    for i, p in enumerate(planes):
        out[i, :, :p.shape[-2], :p.shape[-1]] = p
    return out


def extent_of(data):
    """Board size of every decision of a finished rollout (older rollouts: the stored shape)."""
    if 'extent' in data:
        return data['extent']
    return np.full(len(data['action']), max(data['planes'].shape[-2:]), dtype=np.int16)


def merge(parts):
    """Concatenate finished rollouts (``Rollout.finish`` dicts), padding planes of different sizes."""
    parts = [p for p in parts if len(p['action'])]
    if not parts:
        return None
    keys = [k for k in parts[0] if k not in ('offsets', 'planes', 'extent')]
    fill = {'net_logp': lambda p: p['logp'], 'explored': lambda p: np.zeros(len(p['action']), bool)}
    out = {k: np.concatenate([p[k] if k in p else fill[k](p) if k in fill else p[k] for p in parts]) for k in keys}
    h = max(p['planes'].shape[-2] for p in parts)
    w = max(p['planes'].shape[-1] for p in parts)
    first = parts[0]['planes']
    out['planes'] = planes = np.zeros((len(out['action']), first.shape[1], h, w), np.result_type(*(p['planes'].dtype for p in parts)))
    start = 0
    for p in parts:                                              # straight into place: they are gigabytes
        block = p['planes']
        place = planes[start:start + len(block)]
        if block.shape[-2:] != (h, w):
            place[:, INDEX['terrain']] = OFF_BOARD
        place[:, :, :block.shape[-2], :block.shape[-1]] = block
        start += len(block)
    out['extent'] = np.concatenate([extent_of(p) for p in parts])
    counts = np.concatenate([np.diff(p['offsets']) for p in parts])
    out['offsets'] = np.zeros(len(counts) + 1, dtype=np.int64)
    np.cumsum(counts, out=out['offsets'][1:])
    return out


class Picked:
    """The rows ``rows`` of ``array`` without a copy of them (the boards of a generation take gigabytes)."""

    def __init__(self, array, rows):
        self.array, self.rows = array, rows
        self.dtype, self.shape = array.dtype, (len(rows), *array.shape[1:])
        self.nbytes = int(np.prod(self.shape, dtype=np.int64)) * array.itemsize

    def write(self, out):
        for start in range(0, len(self.rows), 4096):
            out[start:start + 4096] = self.array[self.rows[start:start + 4096]]

    def copy(self):
        return self.array[self.rows]


def subset(data, rows, lazy=False):
    """The decisions ``rows`` (a mask or indices) of a finished rollout, as a finished rollout.
    ``lazy`` leaves the boards where they are (``Picked``)."""
    rows = np.flatnonzero(rows) if np.asarray(rows).dtype == bool else np.asarray(rows)
    counts = np.diff(data['offsets'])[rows]
    offsets = np.concatenate([[0], np.cumsum(counts)])
    picks = np.repeat(data['offsets'][rows] - offsets[:-1], counts) + np.arange(offsets[-1])
    out = {k: Picked(v, rows) if lazy and k == 'planes' else v[rows] for k, v in data.items() if k not in ('offsets', 'features')}
    return dict(out, features=data['features'][picks], offsets=offsets)


def pad_features(feature_list, minimum=1):
    """List of (A_i, 7) arrays -> padded (B, A, 7) int64 with -1 and a bool mask."""
    width = max(minimum, max((len(f) for f in feature_list), default=0))
    out = np.full((len(feature_list), width, FEATURE_WIDTH), -1, dtype=np.int64)
    mask = np.arange(width) < np.array([len(f) for f in feature_list], np.int64).reshape(-1, 1)
    if len(feature_list):
        out[mask] = np.concatenate(feature_list)
    return out, mask


SYMMETRIES = 8          # the ways to turn and mirror a square board; the rules of the game are the same in all of them


def turned(planes, k):
    """Boards ``[..., H, W]`` (NumPy or PyTorch) seen in symmetry ``k``: 4 swaps x and y, then 1 mirrors x and 2 mirrors y."""
    if isinstance(planes, np.ndarray):
        if k & 4:
            planes = planes.swapaxes(-1, -2)
        return planes[..., ::-1 if k & 2 else 1, ::-1 if k & 1 else 1]
    if k & 4:
        planes = planes.transpose(-1, -2)
    axes = [axis for axis, bit in ((-1, 1), (-2, 2)) if k & bit]
    return planes.flip(axes) if axes else planes


def turned_actions(features, k, height, width):
    """Action features ``[..., 7]`` (NumPy or PyTorch) for the board ``turned(planes, k)``; ``height`` and ``width`` are those
    before turning. A tile an action does not have (-1) stays absent. No other feature has a direction."""
    out = features.copy() if isinstance(features, np.ndarray) else features.clone()
    if k & 4:
        out[..., 1], out[..., 2], out[..., 3], out[..., 4] = features[..., 2], features[..., 1], features[..., 4], features[..., 3]
        height, width = width, height
    for bit, columns, last in ((1, (1, 3), width - 1), (2, (2, 4), height - 1)):
        if k & bit:
            for c in columns:
                x = out[..., c]
                out[..., c] = last - x + (x < 0) * (2 * x - last)        # x < 0 stays x
    return out


def ragged(data, indices):
    """Feature rows for the selected decisions of a finished rollout."""
    offsets, features = data['offsets'], data['features']
    return [features[offsets[i]:offsets[i + 1]] for i in indices]
