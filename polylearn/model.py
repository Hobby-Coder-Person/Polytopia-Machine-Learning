"""PolyNet: a small fully-convolutional policy/value network for Polytopia.

Board: categorical planes are embedded, bit masks expanded, numeric planes
scaled; a residual 3x3 tower produces per-tile features and a pooled global
vector. Value: an MLP over the global vector (expected shaped return for the
player to act). Policy: every legal action is scored from its kind, parameter
and opponent embeddings plus the tower's features at its origin and target
tiles, conditioned on the global vector. Logits of absent slots are masked.

Optional parts (``features``; every new model has all of them, older ones gain
them through ``upgrade`` without any change to their outputs):

- ``global``: each residual block adds a bias computed from the mean and max of
  its own features over the board, so every tile sees the whole map at every
  depth instead of only within the 3x3 receptive field (1 + 4 x blocks tiles);
- ``threat``: eight tactical planes computed from the unit statistics
  (``units.py``): for own and enemy units, how many can attack each tile on
  their next turn (range plus movement for units that may attack after moving),
  their combined attack weighted by health, how many can hit it without moving,
  and how many can move onto it. Ranged units, knights and ships are seen at
  their real reach whatever the depth;
- ``geometry``: the policy is told each action's chessboard distance;
- ``empire``: the network is told its own technologies, tribe, income and public standings
  (encoding.EMPIRE). Without it no input says which techs it owns, how many opponents there are or
  how far ahead it is, although the training return is defined by the lead over them;
- ``aux``: auxiliary prediction heads, trained beside PPO (``ppo.aux_targets``) and never used to
  play: the territory each tile will belong to a few turns later and at the end of the game
  (none / own / enemy, as the player will see it), and the final score and city leads. As in
  KataGo, these dense targets teach the tower about the board far faster than one result per game.

The network is independent of map size. A batch may mix map sizes: smaller
boards are padded with ``encoding.OFF_BOARD`` terrain, and the padding is kept
at zero through the tower and left out of every pooled statistic, so a padded
board computes what it would alone. It runs on CPU in float32, through the compiled
kernel (kernel.py) where that is available; the code here is its reference.
"""
import hashlib
import io

import torch
from torch import nn
import torch.nn.functional as F

from . import kernel
from .encoding import (BITMASKS, CATEGORICAL, EMPIRE, INDEX, INPUTS, KINDS, NUMERIC,
                       OPPONENTS, PARAMETERS, SCALARS, SYMMETRIES, turned, turned_actions)
from .units import table as unit_table

ARCHITECTURE = 'polynet-v4'   # v2: mode context; v3: strategy code; v4: optional global/threat/geometry parts
ENSEMBLE = 'polynet-ensemble'
FEATURES = ('global', 'threat', 'geometry', 'empire')    # the vision parts (recipe key ``vision``)
OPTIONAL = FEATURES + ('aux',)                # every optional part; ``aux`` is switched on by ``aux_coef``
AUX_TILES = 6                                 # territory logits (none, own, enemy) x (near, end)
AUX_SCALARS = 2                               # final score lead / 1000, final city lead / 5
THREATS = 8                   # tactical planes: (reach count, reach force, in-range count, move count) x (own, enemy)
THREAT_SCALE = (4.0, 8.0, 4.0, 4.0)
MAX_REACH = 5                 # longest one-turn reach in the unit table (Fire Dragon, Scout ship: 3 + 2)
DISTANCES = 17                # chessboard distance 0..15 of an action, 16 = not between two tiles


def pool(x, mask=None):
    """Mean and max of ``x`` (B,C,H,W) over the board (the tiles where ``mask`` (B,1,H,W) is set)."""
    if mask is None:
        return torch.cat([x.mean((2, 3)), x.amax((2, 3))], 1)
    count = mask.sum((2, 3)).clamp(min=1)
    return torch.cat([(x * mask).sum((2, 3)) / count, x.masked_fill(mask == 0, float('-inf')).amax((2, 3))], 1)


class Block(nn.Module):
    def __init__(self, width, pooled=False):
        super().__init__()
        self.a = nn.Conv2d(width, width, 3, padding=1)
        self.b = nn.Conv2d(width, width, 3, padding=1)
        nn.init.zeros_(self.b.weight); nn.init.zeros_(self.b.bias)   # each block starts as identity
        if pooled:
            self.add_pooling()

    def add_pooling(self):
        """Global pooling bias (as in KataGo): starts at zero, so the block computes what it did."""
        width = self.a.out_channels
        self.g = nn.Linear(2 * width, width).to(self.a.weight.device)
        nn.init.zeros_(self.g.weight); nn.init.zeros_(self.g.bias)

    def forward(self, x, mask=None):
        y = self.a(F.relu(x))
        if mask is not None:
            y = y * mask
        if hasattr(self, 'g'):
            y = y + self.g(pool(y, mask))[:, :, None, None]
            if mask is not None:
                y = y * mask
        out = x + self.b(F.relu(y))
        return out if mask is None else out * mask


class PolyNet(nn.Module):
    def __init__(self, width=64, blocks=4, hidden=128, features=()):
        super().__init__()
        unknown = set(features) - set(OPTIONAL)
        if unknown:
            raise ValueError(f'unknown PolyNet features: {sorted(unknown)}')
        self.config = dict(width=width, blocks=blocks, hidden=hidden, features=[])
        self.embed = nn.ModuleDict({k: nn.Embedding(v, d) for k, (v, d) in CATEGORICAL.items()})
        stem_in = sum(d for _, d in CATEGORICAL.values()) + 8 * len(BITMASKS) + len(NUMERIC)
        self.register_buffer('divisor', torch.tensor([float(v) for v in NUMERIC.values()]).view(1, -1, 1, 1), persistent=False)
        self.register_buffer('bits', (2 ** torch.arange(8)).view(1, 1, 8, 1, 1), persistent=False)
        self.register_buffer('units', torch.from_numpy(unit_table()), persistent=False)
        self.register_buffer('threat_scale', torch.tensor(THREAT_SCALE * 2).view(1, -1, 1, 1), persistent=False)
        offset = (torch.arange(2 * MAX_REACH + 1) - MAX_REACH).abs()
        segments = torch.stack([(offset <= r).float() for r in range(1, MAX_REACH + 1)])                       # R,2R+1
        self.register_buffer('segments', segments.repeat(THREATS, 1), persistent=False)                        # 8R,2R+1
        self.stem = nn.Conv2d(stem_in, width, 1)
        self.tower = nn.Sequential(*[Block(width) for _ in range(blocks)])
        self.scalar = nn.Sequential(nn.Linear(SCALARS, 32), nn.ReLU())
        self.trunk = nn.Sequential(nn.Linear(2 * width + 32, hidden), nn.ReLU(), nn.Linear(hidden, hidden), nn.ReLU())
        self.value = nn.Sequential(nn.Linear(hidden, hidden), nn.ReLU(), nn.Linear(hidden, 1))
        self.kind = nn.Embedding(KINDS, 32)
        self.parameter = nn.Embedding(PARAMETERS, 32)
        self.opponent = nn.Embedding(OPPONENTS, 8)
        self.no_tile = nn.Parameter(torch.zeros(2, width))
        self.action = nn.Linear(32 + 32 + 8 + 2 * width + 2, hidden)
        self.context = nn.Linear(hidden, hidden)
        self.score = nn.Sequential(nn.ReLU(), nn.Linear(hidden, hidden), nn.ReLU(), nn.Linear(hidden, 1))
        self.add_parts(features)
        self.channels_last()

    def add_parts(self, features):
        """Create the modules of optional ``features`` that are missing, each starting at zero."""
        hidden, width = self.config['hidden'], self.config['width']
        device = self.stem.weight.device
        if 'threat' in features and not hasattr(self, 'threat_stem'):
            self.threat_stem = nn.Conv2d(THREATS, width, 1, bias=False).to(device)
            nn.init.zeros_(self.threat_stem.weight)
        if 'geometry' in features and not hasattr(self, 'distance'):
            self.distance = nn.Embedding(DISTANCES, hidden).to(device)
            nn.init.zeros_(self.distance.weight)
        if 'empire' in features and not hasattr(self, 'empire'):
            self.empire = nn.Sequential(nn.Linear(EMPIRE, 64), nn.ReLU(), nn.Linear(64, hidden)).to(device)
            nn.init.zeros_(self.empire[2].weight); nn.init.zeros_(self.empire[2].bias)
        if 'global' in features:
            for block in self.tower:
                if not hasattr(block, 'g'):
                    block.add_pooling()
        if 'aux' in features and not hasattr(self, 'aux_tiles'):
            # Zero weights: the heads start at uniform predictions and send no gradient into the
            # tower until they have learned something, so a trained network is not jolted.
            self.aux_tiles = nn.Conv2d(width, AUX_TILES, 1).to(device)
            self.aux_scalar = nn.Linear(hidden, AUX_SCALARS).to(device)
            for layer in (self.aux_tiles, self.aux_scalar):
                nn.init.zeros_(layer.weight); nn.init.zeros_(layer.bias)
        self.config['features'] = [f for f in OPTIONAL if f in set(features) | set(self.config['features'])]
        kernel.forget(self)

    def train(self, mode=True):
        kernel.forget(self)
        return super().train(mode)

    def _apply(self, fn, recurse=True):                # .to(), .double(), ...
        kernel.forget(self)
        return super()._apply(fn, recurse)

    def channels_last(self):
        # NHWC convolutions are ~25% faster on a laptop CPU (oneDNN).
        for module in ((self.stem, self.tower) + ((self.threat_stem,) if hasattr(self, 'threat_stem') else ())
                       + ((self.aux_tiles,) if hasattr(self, 'aux_tiles') else ())):
            module.to(memory_format=torch.channels_last)
        return self

    def threats(self, planes):
        """The eight tactical planes (B,8,H,W); see the module docstring.

        Each plane sums, over the units of one side, a weight spread over the chessboard ball of
        that unit's radius. A ball is a square, so the sum is separable: one column and one row
        convolution per (plane, radius) channel, then the radii are added up."""
        kind = planes[:, INDEX['unit_type']].long().clamp(0, self.units.shape[1] - 1)
        health, attack, move, reach, dash = (self.units[i][kind] for i in range(5))
        armed = (attack > 0).float()
        force = attack / 10 * (planes[:, INDEX['unit_health']] * 100 / health.clamp(min=1)).clamp(0, 1.5)
        radii = torch.stack([armed * (reach + dash * move), armed * reach, move], 1).long().clamp(0, MAX_REACH)   # B,3,H,W
        rings = F.one_hot(radii, MAX_REACH + 1)[..., 1:].permute(0, 1, 4, 2, 3).float()                      # B,3,R,H,W
        sources = []
        for side in ('unit_self', 'unit_enemy'):
            present = (planes[:, INDEX[side]] > 0).float().unsqueeze(1)                                      # B,1,H,W
            sources += [rings[:, 0] * present, rings[:, 0] * (present * force.unsqueeze(1)),
                        rings[:, 1] * present, rings[:, 2] * present]
        sources = torch.stack(sources, 1).flatten(1, 2)                                                       # B,8R,H,W
        channels = sources.shape[1]
        spread = F.conv2d(sources, self.segments.view(channels, 1, -1, 1), padding=(MAX_REACH, 0), groups=channels)
        spread = F.conv2d(spread, self.segments.view(channels, 1, 1, -1), padding=(0, MAX_REACH), groups=channels)
        return spread.view(sources.shape[0], THREATS, MAX_REACH, *sources.shape[2:]).sum(2) / self.threat_scale

    def board(self, planes, mask=None):
        planes = planes.float()
        parts = [self.embed[k](planes[:, INDEX[k]].long().clamp(0, CATEGORICAL[k][0] - 1)).permute(0, 3, 1, 2)
                 for k in CATEGORICAL]
        for k in BITMASKS:
            value = planes[:, INDEX[k]].long().clamp(0, 255).unsqueeze(1).unsqueeze(1)   # B,1,1,H,W
            parts.append(((value & self.bits) > 0).float().flatten(1, 2))
        parts.append(planes[:, [INDEX[k] for k in NUMERIC]] / self.divisor)
        x = self.stem(torch.cat(parts, 1).contiguous(memory_format=torch.channels_last))
        if hasattr(self, 'threat_stem'):
            x = x + self.threat_stem(self.threats(planes).contiguous(memory_format=torch.channels_last))
        x = F.relu(x)
        if mask is None:
            return self.tower(x)
        x = x * mask
        for block in self.tower:
            x = block(x, mask)
        return x

    def forward(self, planes, scalars, features, mask, aux=False):
        """planes (B,24,H,W); scalars (B,INPUTS) (fewer columns are zero-padded); features (B,A,7) int; mask (B,A) bool -> logits (B,A), value (B).
        With ``aux`` (a model with the ``aux`` part) a third output holds the auxiliary predictions:
        ``tiles`` (B,AUX_TILES,H,W) territory logits and ``scalars`` (B,AUX_SCALARS)."""
        if scalars.shape[1] < INPUTS:
            scalars = torch.cat([scalars, scalars.new_zeros(scalars.shape[0], INPUTS - scalars.shape[1])], 1)
        fast = kernel.of(self)
        out = fast.forward(planes, scalars, features, mask, aux) if fast else None
        if out is not None:
            return out
        onboard = planes[:, INDEX['terrain']] >= 0                   # False only on padding (encoding.OFF_BOARD)
        board = None if bool(onboard.all()) else onboard.unsqueeze(1).float()
        tiles = self.board(planes, board)                            # B,C,H,W
        b, c, h, w = tiles.shape
        pooled = torch.cat([pool(tiles, board), self.scalar(scalars[:, :SCALARS].float())], 1)
        g = self.trunk(pooled)
        if hasattr(self, 'empire'):
            g = g + self.empire(scalars[:, SCALARS:INPUTS].float())
        value = self.value(g).squeeze(1)
        # Packed policy head: only real actions are scored (padding is often most of a padded batch),
        # then scattered back into the (B, A) logits.
        rows, slots = mask.nonzero(as_tuple=True)
        features = features[rows, slots].long()                      # N,7
        flat = tiles.flatten(2).transpose(1, 2)                      # B,HW,C

        def tile(x, y, slot):
            present = (x >= 0) & (y >= 0) & (x < w) & (y < h)
            got = flat[rows, y.clamp(0, h - 1) * w + x.clamp(0, w - 1)]
            return torch.where(present.unsqueeze(-1), got, self.no_tile[slot])

        ox, oy, tx, ty = features[:, 1], features[:, 2], features[:, 3], features[:, 4]
        both = (ox >= 0) & (tx >= 0)
        if board is None:
            extent = float(max(h, w))
        else:                                                        # each board's own size, not the padded one
            extent = torch.maximum(onboard.any(1).sum(-1), onboard.any(2).sum(-1)).clamp(min=1).float()[rows].unsqueeze(-1)
        delta = torch.stack([torch.where(both, tx - ox, 0), torch.where(both, ty - oy, 0)], -1).float() / extent
        a = torch.cat([self.kind(features[:, 0].clamp(0, KINDS - 1)),
                       self.parameter((features[:, 5] + 1).clamp(0, PARAMETERS - 1)),
                       self.opponent((features[:, 6] + 1).clamp(0, OPPONENTS - 1)),
                       tile(ox, oy, 0), tile(tx, ty, 1), delta], -1)
        hidden = self.action(a) + self.context(g)[rows]
        if hasattr(self, 'distance'):
            reach = torch.maximum((tx - ox).abs(), (ty - oy).abs()).clamp(max=DISTANCES - 2)
            hidden = hidden + self.distance(torch.where(both, reach, DISTANCES - 1))
        scores = self.score(hidden).squeeze(-1)
        logits = scores.new_full(mask.shape, -1e9).index_put((rows, slots), scores)
        if aux:
            return logits, value, dict(tiles=self.aux_tiles(tiles).float(), scalars=self.aux_scalar(g))
        return logits, value


class Ensemble(nn.Module):
    """Several networks that decide together: the mean of their log-probabilities (so an action one of them
    is sure is wrong is not played). The value is member ``critic``'s, the last by default: critics of
    different runs predict different things (ppo.targets). Plays wherever a PolyNet does; not trained.

    With ``symmetries`` 8 every member also sees the board turned and mirrored in all eight ways
    (encoding.turned). The rules know no direction, but a network that learned from one view of every
    position does not quite know that, so its eight answers differ a little and their mean is better."""

    def __init__(self, members, critic=-1, symmetries=1):
        super().__init__()
        if symmetries not in (1, SYMMETRIES):
            raise ValueError(f'symmetries must be 1 or {SYMMETRIES}')
        self.symmetries = symmetries
        self.members = nn.ModuleList(members)
        self.critic = critic % len(members)
        first = members[0].config
        self.config = dict(members=[m.config for m in members], critic=self.critic, symmetries=symmetries, width=first['width'], blocks=first['blocks'],
                           features=[])

    def channels_last(self):
        for m in self.members:
            m.channels_last()
        return self

    def forward(self, planes, scalars, features, mask):
        h, w = planes.shape[-2:]
        views = [(turned(planes, k), turned_actions(features, k, h, w)) for k in range(self.symmetries)]
        return self.combine([m(p, scalars, f, mask) for p, f in views for m in self.members], mask)

    def combine(self, outs, mask):
        """The ensemble's answer from its members' (logits, value), symmetry by symmetry."""
        logits = torch.stack([masked_log_softmax(o[0], mask) for o in outs]).mean(0)
        return logits.masked_fill(~mask, -1e9), torch.stack([o[1] for o in outs[self.critic::len(self.members)]]).mean(0)


def build(config):
    """An untrained network of a saved ``config``."""
    if 'members' in config:
        return Ensemble([build(c) for c in config['members']], config['critic'], config.get('symmetries', 1))
    return PolyNet(**config)


def masked_log_softmax(logits, mask):
    return torch.log_softmax(logits.masked_fill(~mask, -1e9), -1)


def entropy(logp, mask):
    p = logp.exp()
    return -(p * logp).masked_fill(~mask, 0).sum(-1)


def parameter_count(model):
    return sum(p.numel() for p in model.parameters())


# ---------------------------------------------------------------- files
def save(model, path, **metadata):
    """Write <path> (.pt weights + embedded metadata) atomically; returns its sha256."""
    from .artifact_io import atomic_binary_writer
    payload = dict(architecture=ENSEMBLE if isinstance(model, Ensemble) else ARCHITECTURE, config=model.config, metadata=metadata,
                   state=model.state_dict())
    buffer = io.BytesIO()
    torch.save(payload, buffer)
    data = buffer.getvalue()
    with atomic_binary_writer(path) as out:
        out.write(data)
    return hashlib.sha256(data).hexdigest()


def load(path):
    payload = torch.load(path, map_location='cpu', weights_only=True)
    state, metadata = payload['state'], payload.get('metadata', {})
    architecture = payload.get('architecture')
    if architecture in ('polynet-v1', 'polynet-v2'):
        # v1 read 5 observed scalars, v2 added the game-mode context, v3 the strategy code.
        # New columns get zero weights, so a migrated model computes exactly what it computed before.
        weight = state['scalar.0.weight']
        state['scalar.0.weight'] = torch.cat([weight, weight.new_zeros(weight.shape[0], SCALARS - weight.shape[1])], 1)
    elif architecture not in (ARCHITECTURE, ENSEMBLE, 'polynet-v3'):
        raise ValueError(f'{path} is not a {ARCHITECTURE} model')
    if architecture not in (ARCHITECTURE, ENSEMBLE):
        # Older files have no optional parts (config without ``features``); ``upgrade`` adds them.
        metadata = dict(metadata, migrated_from=architecture)
    model = build(payload['config'])
    model.load_state_dict(state)
    model.channels_last().eval()
    # What the critic leaves out (TurnSearch adds it back): the shaping of the run that trained it.
    model.shaping = {k: metadata[k] for k in ('shaping', 'city_shaping') if k in metadata}
    return model, metadata


def sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as source:
        for block in iter(lambda: source.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def grow(model, blocks):
    """Deepen in place to ``blocks`` residual blocks without changing any output.

    A new block's second convolution starts at zero, so it is the identity
    until training moves it. Width cannot grow this way."""
    width = model.config['width']
    device = model.stem.weight.device
    while len(model.tower) < blocks:
        model.tower.append(Block(width, 'global' in model.config['features']).to(device, memory_format=torch.channels_last))
    model.config['blocks'] = len(model.tower)
    kernel.forget(model)
    return model


def upgrade(model, features=FEATURES):
    """Add the optional parts ``features`` that a model lacks (an older model: all of them), in place.
    Every new part starts at zero, so the model's outputs are unchanged until training moves it."""
    model.add_parts(features)
    return model.channels_last()


def fresh(seed=0, **config):
    """A new network; it has every optional part unless ``features`` says otherwise."""
    torch.manual_seed(seed)
    return PolyNet(**dict(dict(features=OPTIONAL), **config))
