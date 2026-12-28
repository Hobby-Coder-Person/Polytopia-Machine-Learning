# Core parity stress test (4–5 October 2026)

Can the independent Polysharp.Core engine keep up with the shipped engine in
long, crowded games? The earlier acceptance corpus held three 16-tribe 30×30
games, but all were Perfection games that stop at turn 30. Late-game mechanics
never appeared in them. This test records ten much longer games and replays
them through Core.

`tools/stress_parity.py record|replay` reproduces it. The summary is in
`reports/stress_parity.json`, per-run reports in `reports/stress/`, and the
traces (34 GB, not versioned) in `traces/stress/` (re-recorded with unit facing on 17 October; the 4 October recordings were deleted).

## Setup

The shipped engine plays every seat with its own AI at **Crazy** difficulty:
all **16 tribes**, **30×30**, every map preset, four game modes. Recording uses
`tools/oracle_trace.py` (schema 2.3 with lists). Two recorder options were
added:

- `--turn-limit` / `--score-limit` to stretch modes;
- `--human-players`. The engine ends a match as soon as no human player is
  alive, so with one human the game stops when player 1 dies. The "long"
  games flag all 16 seats human (still AI-played) and run to the cap.

Each trace is replayed twice:

- **Resync:** Core is reset to the engine's state before every action. Every
  divergence is a distinct, independent failure.
- **Closed loop:** Core continues from its own state, so a single early error
  compounds.

## Results

| Game | Ended | Actions | Diverged (resync) | Core exceptions | Closed-loop agreement |
|---|---:|---:|---:|---:|---:|
| Perfection, Continents | turn 37 (player 1 out) | 31,314 | 7 | 1 | 27.5% |
| Perfection, Archipelago | turn 56 (player 1 out) | 50,997 | 22 | 3 | 49.0% |
| Domination, Pangea | turn 100 cap | 89,982 | 254 | 4 | 6.6% |
| Domination, Lakes | turn 100 cap | 91,133 | 254 | 0 | 32.0% |
| Glory, Dryland | turn 21 (10,000 points) | 20,173 | 1 | 0 | 99.6% |
| Might, WaterWorld | turn 48 (player 1 out) | 31,995 | 60 | 1 | 10.8% |
| Perfection, Continents, all human | turn 120 | 98,138 | 73 | 9 | 45.8% |
| Domination, Pangea, all human | turn 120 | 101,942 | 30 | 0 | 52.9% |
| Glory, Archipelago, all human | turn 66 | 58,006 | 1 | 1 | 46.8% |
| Might, Lakes, all human | turn 120 | 108,265 | 191 | 3 | 37.1% |
| **Total** | | **681,945** | **893 (0.13%)** | **22** | |

**On 4 October, Core was not at parity in long games.** (Since 17 October it
is: see [exact parity](#exact-parity-17-october).) It agrees on 99.87% of actions taken
one at a time, but every long game contains failures. Without resync, Core
drifts away from the engine early, typically within the first few thousand
actions. The engine-native ML backend (the default for training) is
unaffected: it runs the shipped engine itself.

## Causes, by size

Counts are individual field differences. One diverged action can differ on
many tiles.

| # | Cause | Seen in | Example |
|---|---|---|---|
| 1 | **Tentacle zones** (tile effect 3, Aquarion Jelly) are not added or removed correctly when a Jelly moves, is trained, is killed or frozen, or at end of turn. 4,253 tile differences; the main cause of closed-loop drift. | Domination ×2, Might | `MoveAction tile_effects @(3,16): mine=[] truth=[3]` |
| 2 | **Water routes** recomputed differently by `UpdateRoutesAction`: Core changes routes on tiles the engine leaves alone, or misses one. 689 differences. | 6 games | `water_route @(13,9): mine=true truth=false` |
| 3 | **Cloak `RevealAction` crashes Core** with "Index was outside the bounds of the array". This accounts for all 22 exceptions. | 4 games | `RevealAction s8599` |
| 4 | **Cloak in a boat**: Hide and Reveal leave the passenger's Invisible effect wrong; embarking keeps it too. | 4 games | `passenger.effects mine=[] truth=[3]` |
| 5 | **Trained unit home**: some trained units have no home city in the engine (−1), but Core gives them one. | 5 games | `TrainAction unit_home mine=5,27 truth=-1,-1` |
| 6 | **Cymanti Centipede eating** (`EatAction`) removes the wrong Segment or none. | 3 games | `unit_missing … unit_type 34 (Segment)` |
| 7 | **Maximum HP**: Upgrade, Heal and Promote compute a different cap (e.g. 150 vs 140, 120 vs 100, 150 vs 200). | 5 games | `UpgradeAction unit_hp mine=150 truth=140` |
| 8 | **Attack side effects**: the attacker's moved/attacked flags, a unit on an untouched tile, and diplomacy `LastAttackTurn` on move and attack. | 5 games | `AttackCommand unit_moved mine=true truth=false` |

Causes 1, 3 and 6 are special-tribe mechanics (Aquarion, Cymanti) and cloaks.
They appear only in late games because those units are researched late. That
is why the 30-turn corpus passed completely.

## How to use this

- Fixing a cause: each resync report lists the action sequence numbers
  (`s6599`, ...). `polysharp replay <trace> --report <file>` re-checks one
  trace in about a minute. Fixing causes 1 and 3 alone would remove most of
  the drift and all the exceptions.
- The traces are an ongoing regression corpus for Core. `stress_parity.py
  replay` should reach zero divergences before Core is used for anything that
  needs exact play (search or branching over long games). Short-horizon
  branching from engine states, which is what turn-level lookahead needs, is
  much less exposed.

## Fixes, 5 October

Eleven groups of changes to `Polysharp.Core` (`ActionExecutor`, `CommandExecutor`,
`ForwardSimulator`, `ForwardWorld`), each traced to engine records:

- **Tentacle zones** are recomputed by the action executor itself (the
  engine's `ActionUtils.UpdateTentacles`). This happens after a Jelly moves, is
  trained, killed or frozen, at `EndTurnAction`, and when End turn thaws units.
  Before, only the forward simulator did this, so action replay never did.
- **A moving Jelly's strikes** record the attack in diplomacy on the move itself,
  which is when the engine records them. The forward simulator's strike
  generation no longer records them a second time.
- **Cloaks:** `RevealAction` from a command without a revealing unit (Origin
  −1,−1, for example Break ice) no longer crashes. Hide and Reveal apply to a
  carried cloak too. A cloak boat is hidden only if its cloak was.
- **Homes:** daggers created in an infiltrated enemy city get no home. Other
  units created on a city tile, including a Cymanti egg in an enemy city, still
  get one.
- **Growth** (eggs, larva, baby dragons) keeps damage. Health rises by the
  difference between the two types' maxima.
- **Carrier health:** a carrier heals to its passenger's maximum (a pirate
  carrying a dagger heals to 100, not 150). A promoted carrier gets the
  passenger's veteran maximum (a transport carrying a swordsman gets 200).
- **Centipede eating:** a tail that moved in the same command grows its segment
  where it came from.
- **Persist attacks** (knights): when deciding whether the attacker has another
  target, tiles that its advance reveals count as visible. Tribes in relation
  state 3, which tentacle strikes also skip, do not count as targets.
- **Water routes**: rules read off the real engine with
  `tools/probes/probe_route_case.py` (method below). They removed every route
  divergence in the ten games, from 270 to 0:
  - a network opener (atoll, mycelium) reaches a **city** over all of its route
    terrain, even terrain the player cannot move over yet (a Polaris atoll
    routing to its city across water). Other searches use the route terrain
    the player can move over, as before;
  - a **bridge** (level 0 spans north–south, 1 east–west) is never entered from
    the two orthogonal neighbours beside its span. When the bridge's own terrain
    is not allowed for the search, the bridge still carries the route, as long as
    the search has any allowed terrain; a frozen bridge has no sides. Land may
    step onto a water bridge, along its span or diagonally, without a port;
  - a tribe whose cities flood the land (**Aquarion**, ability `flooded`) cannot
    use the "enter water from land through your own port" exemption. It reaches
    water from flooded land only, and from ice not at all, even where Polaris has
    frozen its ports.

Reports: `reports/stress_parity_fixed.json` and `reports/stress_fixed/`. Regression checks all still pass:
- **Acceptance corpus:** 106,943 actions in 23 games, 100%, resync and closed loop.
- **Rule tests:** 211,666 comparisons.
- **Forward fixtures:** all 11 corpora exact, including 5,922/5,922 in `full_episodes`.

| | Before | After |
|---|---:|---:|
| Resync: diverged actions | 893 | **13** |
| Core exceptions | 22 | **0** |
| Closed loop: drifted actions | 423,500 | **20,443** |

Closed-loop agreement per game after the fixes:

| Game | Before | After |
|---|---:|---:|
| Domination, Lakes | 32.0% | **100%** |
| Domination, Pangea | 6.6% | **100%** |
| Domination, Pangea, all human | 52.9% | 99.31% |
| Glory, Archipelago, all human | 46.8% | **100%** |
| Perfection, Continents | 27.5% | **100%** |
| Perfection, Archipelago | 49.0% | 99.98% |
| Perfection, Continents, all human | 45.8% | **100%** |
| Might, WaterWorld | 10.8% | 38.6% |
| Might, Lakes, all human | 37.1% | 99.92% |
| Glory, Dryland | 99.6% | **100%** |

**Still open on 5 October** (all closed on 17 October, [below](#exact-parity-17-october)). These are 13 single-action divergences, none of them routes:

- **Centipede segments:** five records, where unit facing is not recorded in
  traces. One of them, on turn 13, is where the WaterWorld closed loop starts
  drifting.
- **Attack commands:** four persist or escape flags.
- **Jelly diplomacy:** four timestamps.

### How the route rules were found

`tools/probes/probe_route_case.py TRACE SEQ` replays a trace's game in the real
engine (it reproduces exactly), stops inside the command just before the
`UpdateRoutesAction`, and then:

- **Core's searches:** runs Core's route update on the engine's own snapshot
  (`polysharp routes`, which now lists every search: player, endpoints,
  budget, allowed terrain, path);
- **The same searches in the engine:** replays each one with
  `PathFinder.GetPath` under `CreateRouterSettings` with the same terrain,
  setting map route flags to what Core had routed so far;
- **The engine's own result:** lets the command finish and compares the true
  route tiles with Core's union and with the engine-path union.

Paths that differ point at accessibility or cost, and the tool prints both
sides' step-by-step answers. Equal paths with different unions point at which
searches run. Further options:

- `--around X,Y` lists accessibility into and out of a tile;
- `--ask PID:X1,Y1:X2,Y2:BUDGET:T1,...` runs any extra search;
- `--json` saves everything.

`polysharp replay --divergences FILE` writes every diverged action, not just
three examples, which is how the 38 route cases were listed.

## Exact parity, 17 October

The last 13 divergences are gone, and so is all closed-loop drift. Each rule was
read off the shipped engine's native code with `tools/probes/decode_method.py`
instead of fitted to traces. The listings are in
`reports/archive/2026-10-17_exact_parity/` (not committed).

| | 5 October | 17 October |
|---|---:|---:|
| Resync: diverged actions | 13 | **0** |
| Closed loop: drifted actions | 20,443 | **0** |
| Games exact from start to end without resync | 6 of 10 | **10 of 10** |

What changed in `Polysharp.Core`:

- **Unit accessibility** (`Rules/Movement.cs`, new) ports these engine methods:
  - `PathFinderSettings.CreateForUnit` and `UnitDataExtensions.GetAllowedTerrain`
    (the unit's own movement terrain, filtered by the owner's unlocked movement;
    swimmers add water; flyers go anywhere);
  - `PathFinder.IsTileAccessible`: explored tiles; visible enemy units block
    unless the mover hides; bridges are not entered from beside their span
    (`TileData.GetPossibleBridgeDirection`); water is entered from land only
    through a friendly embark improvement, and never by a centipede part;
  - `PathFinder.IsAllowedToFinishOnTile`.
- **Advancing after a kill** (`ShouldMoveToTarget`) follows
  `BattleHelpers.GetBattleResults`: a melee kill advances when the attacker
  has a path onto the target within its movement. A battle sled no longer
  "advances" onto the side of a bridge, which had cost it its escape.
- **`AttackCommand`** follows `AttackCommand.ExecuteDefault`:
  - an infiltrator (or a boat carrying one) is exhausted and records an attack
    on the city's owner, with no unit on the tile;
  - a target without an active peace treaty records the attack;
  - escape and skate flags use the predicted advance;
  - DoubleReady is spent without clearing `attacked`;
  - a persisting kill keeps the attack only if
    `GetAttackOptionsAtPosition` finds another target. Unexplored tiles count
    when the unit's sight reaches its range, but cloaked units never count.
- **Centipede eating** follows `EatAction.ExecuteDefault`. It searches from
  behind the tail's facing, 0, −1, +1, −2, +2, −3, +3, −4 directions, and takes
  the first empty tile a segment could step onto from the tail. The new segment
  links behind the tail, and the old trace heuristics were dropped.
- **`MoveAction`** follows `MoveAction.ExecuteDefault`:
  - every move except a push (reason 2) exhausts movement, unless an escaping
    unit is advancing after an attack;
  - the skate penalty applies to every move except a push;
  - stomping and tentacled units record attacks through
    `ActionUtils.AreaDamageDefault`, only on neighbours without a peace
    treaty that they would actually damage and can see. A 20-HP Jelly deals no
    damage, so it records nothing.
- An infiltrated city's garrison turns to face the reward, not the infiltrator.

**Facing is now recorded and checked.** `oracle_trace.py --directions` records
each unit's `GridDirection`, which centipede eating depends on. The ten games
were recorded again with facing, which `stress_parity.py record` now does by
default; the new recordings replaced the old ones in `traces/stress/`. The engine reproduces each game
exactly: the same commands and the same raw actions. The new traces hold a few
more actions (+16 to +28 per game), because a change of facing alone is no
longer dropped as a no-op. The replay compares facing on every recorded unit,
and on untouched tiles too. When an older trace leaves facing out, the resync
keeps Core's own.

Reports: `reports/stress_parity_exact.json` and `reports/stress_exact/`. The
regression checks were run again after the change, and all pass:
- **Acceptance corpus:** 106,943 actions, resync and closed loop, 100%.
- **Rule tests:** 211,666 comparisons. `Polysharp.Tests` now finds its probe
  files in `reports/archive/2026-10_parity_investigation/`. They were moved
  there on 7 October, and the tests could not run after that.
- **Forward fixtures:** 44,159 of 44,159.
- **Python:** 67 tests.

Scope: these are the fields the traces record. Task progress, scheduler
internals and full RNG state are still outside the comparison.
