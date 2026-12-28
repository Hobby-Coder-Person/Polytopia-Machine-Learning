# How big should PolyNet be?

Short answer: **depth can be derived from the rules, cost per decision can be
computed exactly, and the data budget can be estimated. The best width cannot
be derived; it has to be measured on a trained model.** The default is width
48 with 4 residual blocks (288,626 parameters). Run `python -m polylearn.capacity`
on a trained model to decide whether it needs to grow.

## 1. Depth from the rules: receptive field

Each residual block has two 3×3 convolutions, so a tile's features after `b`
blocks can see `1 + 4b` tiles across (3 blocks → 13, 4 → 17, 5 → 21). Global
mean and max pooling add a whole-board summary, but *local tactics* ("which
enemy can hit this tile next turn") need the threat inside the receptive field.

A unit threatens tiles within its movement plus its attack range. From
`gamedata/GameLogicData28.json` (game version 123): no unit has both movement 3
and range 3. The largest one-turn reach is **4** for the regular tribes
(Knight 3 + 1, Catapult 1 + 3), **5** for some special units (Fire Dragon,
Exida, Bombership), and about **7** when roads double a Knight's movement.
Seeing a threat of radius r from the threatened tile needs `1 + 4b ≥ 2r + 1`:

| Threat radius | Needs | Blocks |
|---|---:|---:|
| 4 (regular tribes, no roads) | 9 | 2 |
| 5 (special units) | 11 | 3 |
| 7 (Knight on roads) | 15 | 4 |
| whole 11×11 board from a corner | 21 | 5 |

Hence the default of 4 blocks. Grow to 5 when moving to 14×14 or larger maps:
`blocks` can only increase inside a run, and each new block starts as the
identity.

**Since polynet-v4 the receptive field no longer bounds what a tile sees.** Each
block adds a global-pooling bias (mean and max over the board), and eight
threat planes give every tile, before the first convolution, the number and
health-weighted attack of own and enemy units that can reach it next turn,
computed from the unit table at each unit's real reach (up to 5). The table
above still says how far *local pattern* features reach; threats and whole-map
context arrive directly. Measured cost on this laptop (batch 36, 3 threads,
best of repeated runs): 0.161 → 0.226 ms per decision on 11×11 and 0.74 → 0.91
ms on 16×16, for 21,408 more parameters (310,034 in all at 48×4).

## 2. The action space sets no parameter requirement

The legal list is dynamic, with about 25 actions on average and over 100 at
times on 11×11. A fixed-slot policy head would need one output per
(kind × parameter × origin × target) combination: 31 × 256 × 121 × 121 ≈
1.2 × 10⁸ outputs. The pointer head scores each legal action from embeddings
(kind 32, parameter 32, opponent 8) plus the tower's features at its two tiles,
so its size does not grow with the number of possible actions. 94–99% of the
compute is the board tower.

## 3. Cost per decision (exact) and the data budget (estimated)

Measured on this laptop (`python -m polylearn.capacity --shapes-only`, batch 36,
3 threads):

| Width × blocks | Parameters | MACs / decision | Receptive field | ms / decision | Decisions / day* | Decisions per parameter per day |
|---|---:|---:|---:|---:|---:|---:|
| 32 × 2 | 149,570 | 5.7 M | 9 | 0.070 | ~59 M | ~400 |
| 48 × 3 | 247,058 | 16.6 M | 13 | 0.142 | ~20 M | ~83 |
| **48 × 4** | **288,626** | **21.7 M** | **17** | **0.172** | **~16 M** | **~54** |
| 64 × 4 | 427,554 | 37.6 M | 17 | 0.263 | ~9 M | ~21 |
| 96 × 4 | 816,002 | 82.7 M | 17 | 0.492 | ~4 M | ~5 |
| 128 × 6 | 1,942,242 | 217 M | 25 | 1.482 | ~1.6 M | ~0.8 |

\*Scaled from the measured 48 × 3 generation: 182 s for ~43,000 self-play
decisions including training (57% of the time), telemetry and bot games. Every
stage scales with the network's MACs, and the engine itself is a small share.

A policy-gradient learner needs far more samples per parameter than a
supervised one, because its targets are noisy returns. Below roughly ten
decisions per parameter per day, a multi-day campaign spends most of its time
fitting noise. Scaling studies on board-game self-play (Jones 2021, *Scaling
Scaling Laws with Board Games*) found the same shape: at small compute budgets
small networks reach a given strength first, and the compute-optimal size grows
with the budget. On six laptop cores **48 × 4 and 64 × 4 are the sensible
range**. 96-wide or larger only pays off on budgets of weeks.

## 4. Width has to be measured

There is no formula for the right width. Counting bits per tile (terrain,
resource, improvement and level, owner, unit type, owner and health) gives
roughly 30 bits, far below what 48 floats can carry, so it is not a binding
bound. The real question is how many independent directions the trained
network uses. `polylearn/capacity.py` measures that:

- **Effective rank** (participation ratio of the tile-feature covariance).
  If a trained model's tile rank stays below about half the width, more
  width will not help. If it approaches the width, start a wider run.
- **Dormant channels** (active on under 1% of tiles) signal lost plasticity.
  The usual fix is capped training exposure, which this recipe already uses.
- **Value sign accuracy** on the model's own games shows whether the value head
  has learned anything at all.

Untrained and barely trained models measure a tile rank of about 6 of 48;
meaningful numbers need a few dozen real generations.
