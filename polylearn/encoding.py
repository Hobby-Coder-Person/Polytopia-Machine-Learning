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
    planes = []
    for p in parts:
        block = p['planes']
        if block.shape[-2:] != (h, w):
            padded = np.zeros(block.shape[:2] + (h, w), dtype=block.dtype)
            padded[:, INDEX['terrain']] = OFF_BOARD
            padded[:, :, :block.shape[-2], :block.shape[-1]] = block
            block = padded
        planes.append(block)
    out['planes'] = np.concatenate(planes)
    out['extent'] = np.concatenate([extent_of(p) for p in parts])
    counts = np.concatenate([np.diff(p['offsets']) for p in parts])
    out['offsets'] = np.zeros(len(counts) + 1, dtype=np.int64)
    np.cumsum(counts, out=out['offsets'][1:])
    return out


def subset(data, rows):
    """The decisions ``rows`` (a mask or indices) of a finished rollout, as a finished rollout."""
    rows = np.flatnonzero(rows) if np.asarray(rows).dtype == bool else np.asarray(rows)
    counts = np.diff(data['offsets'])[rows]
    offsets = np.concatenate([[0], np.cumsum(counts)])
    picks = np.repeat(data['offsets'][rows] - offsets[:-1], counts) + np.arange(offsets[-1])
    out = {k: v[rows] for k, v in data.items() if k not in ('offsets', 'features')}
    return dict(out, features=data['features'][picks], offsets=offsets)


def pad_features(feature_list, minimum=1):
    """List of (A_i, 7) arrays -> padded (B, A, 7) int64 with -1 and a bool mask."""
    width = max(minimum, max((len(f) for f in feature_list), default=0))
    out = np.full((len(feature_list), width, FEATURE_WIDTH), -1, dtype=np.int64)
    mask = np.arange(width) < np.array([len(f) for f in feature_list], np.int64).reshape(-1, 1)
    if len(feature_list):
        out[mask] = np.concatenate(feature_list)
    return out, mask


def ragged(data, indices):
    """Feature rows for the selected decisions of a finished rollout."""
    offsets, features = data['offsets'], data['features']
    return [features[offsets[i]:offsets[i + 1]] for i in indices]
