# Polysharp — headless Polytopia for ML in C#

The selected ML backend, **Polysharp.Native**, drives the installed original
game engine directly through C#. It runs complete original gameplay without
starting the Unity player and measures faster than the Python driver in the
tested workloads. It requires the local game installation.

**Polysharp.Core** is an independent C# forward simulator with branching and
resumable checkpoints. All 44,159 captured command transitions and all recorded
action replays pass comparison with the original engine. Calibration uses engine traces, public-method probes,
and read-only diagnostic native disassembly. No game DLL is modified or bundled.

See the [ML API and throughput guide](../docs/engine/native-api.md).
The [forward simulator guide](../docs/engine/forward-simulator.md) covers
independent search and the exact scope of validation.

```powershell
dotnet build polysharp/src/Polysharp.Cli/Polysharp.Cli.csproj -c Release --no-restore
python tools/check_native_parity.py
```

```python
from polysharp.client import PolytopiaEnv
env = PolytopiaEnv(size=11, tribes=[4, 17], mode=1)
obs, info = env.reset(seed=1234)
# action indexes the current legal list; info["action_features"] describes each entry
obs, reward, terminated, truncated, info = env.step(0)
env.close()
```

For training, `polysharp.vec_env.AsyncVecPolytopiaEnv` collects from many worker
processes, `agents=[1, 2]` gives self-play and `polysharp.gym_env` is a masked
Gymnasium adapter.

## Status

Target: **Polytopia 2.17.3.16375, game version 123, data version 28**.
**The ML backend is `Polysharp.Native`: direct C# interop with the complete
original engine.** It includes original map generation, command validation,
action expansion, task/scheduler/RNG state, every tribe, growth/income,
diplomacy, combat and terminal rules. This delivers original-engine gameplay
behavior using the installed `GameAssembly.dll`, without starting Unity.
The independently written `Polysharp.Core` expands semantic commands and their
consequences without the original DLL. It supports an independent JSON worker,
deep cloning, serialization and continuation through city/peace reward pauses.

Native interop acceptance passes 573 complete serialized command/state fixtures
and 561 legal-action set comparisons captured separately through Python, covering
all 16 tribes and four map presets. Another 51 fixtures check neutral roads/bridges.
Sixteen ML episodes exercise 3,849 agent
commands, cloning, command encoding, fog, strict action rejection and native/CLR
garbage collection. Batch and Python transport checks also pass.
These tests validate the binding; complete gameplay semantics come from executing
the original engine itself. See [native acceptance](../reports/native_acceptance.json)
and the [ML API guide](../docs/engine/native-api.md).

After the 2026-10-02 performance rewrite (ordered legal lists and observations
hash-identical to the previous binding over 872 states), the 20-game benchmark
runs 751 commands/sec with legal actions and a 24-plane observation every
command, up from 558 on the same machine; legal enumeration is 1.55× and
observation encoding 9.6× faster. Asynchronous collection reaches 2,977 agent
steps/sec against the original AI and 9,454 in self-play with 16–19 worker
processes, including binary IPC but not inference. See the
[performance report](../reports/native_ml_performance.json); the older
[backend comparison](../reports/backend_benchmarks.json) measured C# at 815 and
320 commands/sec against Python's 752 and 98 on a busier run.

The latest strict checks replay all five corpora (schemas 2.2 and 2.3) with and without
ground-truth resync:

| Corpus | Actions | Per-action parity | Divergences | Entire games exact without resync |
|---|---:|---:|---:|---:|
| `g1_continents_normal` | 18,942 | 100.000% | 0 | 1/1 |
| `g2_archipelago_crazy_v23` | 25,532 | 100.000% | 0 | 1/1 |
| `g3_pangea_crazy_v23` | 26,194 | 100.000% | 0 | 1/1 |
| `full_v22` | 19,924 | 100.000% | 0 | 12/12 |
| `holdout_v22` | 16,351 | 100.000% | 0 | 8/8 |

Per-action parity restores ground truth after every action. Closed-loop parity
does not: a small route error can spread across the rest of the match.
All 106,943 recorded actions across 23 complete games match in both modes.
Archipelago and Pangea were re-recorded with diplomacy in schema 2.3.
Absent neutral relation cache entries are compared as default relations.
Actual relation state and every nondefault timestamp are checked.
Task progress, scheduler internals and complete RNG state remain outside
the recorded state and are not certified by these checks.

The regression harness passes **211,666 comparisons** against recorded engine
answers and error-handling regressions. Recorded replay acceptance **passes**.
Unknown actions and
execution exceptions cannot count as successful parity; modern turn/player
differences are checked.

See the [machine-readable acceptance summary](../reports/parity_summary.json),
[mechanics research report](../docs/engine/game-mechanics.md),
[complete rule tables](../docs/engine/rule-tables.md), and
machine-readable catalog (made by `tools/mechanics_catalog.py`).

### Independent core scope

- Forward acceptance passes **44,159/44,159 commands**, including all 16 tribes,
  targeted combat, multi-turn continuation and checkpoint reloads. Task progress,
  deferred actions and pending city/peace triggers are compared when captured.
- The independent worker accepts legal semantic commands and initial snapshots.
  It includes movement, combat/status effects, growth, income, special abilities,
  tasks, diplomacy, exploration and rewards. Execution requires no game DLL.
- Independent map generation, legal enumeration, original AI and exhaustive
  custom victory/lifecycle coverage are outside this interface's certified scope.
  Passing finite fixtures does not prove parity across every reachable state.
- Native supplies the complete original gameplay interface and remains faster
  in the [paired command benchmark](../reports/forward_benchmarks.json).

Run `python tools/check_forward_parity.py` to reproduce the
[forward acceptance report](../reports/forward_acceptance.json).

## Recording games headless

`tools/oracle_trace.py` plays matches with the shipped engine and bots, with no
window, and streams every action plus the resulting state to a JSONL file:

```bash
# every tribe (TribeType 2..17) in one 16-player game on the largest map,
# played to its natural end (Perfection: turn 30)
python tools/oracle_trace.py --games 1 --seed 61001 --all-tribes --map-size 30 \
    --game-mode 1 --map-preset 3 --difficulty 1 --max-turns 1000 \
    --out traces/tribes/g1_continents_normal.jsonl
```

Options: `--tribes` (explicit list), `--map-preset` (1 Dryland … 6 Pangea),
`--difficulty` (0 Easy … 3 Crazy — now actually applied; `new_match` used to
pass handicap 0 to every bot), `--game-mode`. A 16-tribe 30×30 game takes about
5–18 minutes. Each game ends with an `end` record (winner, turn); an engine
exception is written as an `error` record instead of crashing the run.

Bot-vs-bot Domination on this map never ends: the bots park units on their
city tiles (blocking training) and sit at peace, so cities freeze after about
turn 50. Perfection's turn limit gives complete games.

**Fast path** (`--fast`, default): about 65% of the raw stream is
`EnableTaskAction` (never changes anything) and about 30% is score/currency/research
actions (never change tiles). Those skip the full-map scan; every other action
detects changed tiles by comparing raw memory bytes and decodes only those.
The result is about 11× faster than before and byte-identical to the old
recorder (verified on the 11×11 corpus). `--verify-fast` re-checks the
assumption on any run (no violations on 11×11 or 16-tribe 30×30).

## Oracle trace schema 2.2

`tools/oracle_trace.py` now records the engine's internal state instead of
leaving it to be inferred:

- 2.2: a command can change state itself (`CommandBase.Execute`) before its
  actions run: moving a unit sets `moved`, attacking exhausts it, ending a
  turn readies and thaws the player's units. These changes are recorded as a
  pseudo-action `CommandExecute` (`action_index` −1) instead of being folded
  into the command's first recorded action. polysharp models them in
  `Commands/CommandExecutor.cs`; for older traces the replay detects command
  boundaries and applies them silently before the first action.

- `current_unit_id` (GameState.CurrentUnitId, the last id handed out) on the
  init snapshot and on every action record; an action that only advanced it is
  never dropped as a no-op.
- Units: `home`, `prev_end` (previousTurnEndCoordinates), `leader`/`follower`,
  `temp_explorer`, `effects`, and `passenger` — a carrier's embarked unit,
  recorded recursively as a full unit.
- Tiles: `had_route`, `explored_by`, `tile_effects` (read straight from
  `List<T>` memory, so they are cheap). Improvements: `rewards`, `effects`.
- Players: `end_score`, `wipe_outs`, `killer_id`, `known_players`,
  `built_unique_improvements`.
- 2.1: an `EndTurnAction` that only passes play on (nature's) is kept, which
  removed the last "unchecked" replay artifact.

Schema-1 traces still load; fields they lack are simply not compared.

## Layout

```
polysharp/
  src/Polysharp.Core/
    Rng/XxHash32.cs        xxHash32 — the game's gameplay RNG (public spec)
    Rng/GameRandom.cs      seeded System.Random (utility RNG; same Knuth
                           subtractive sequence as Unity IL2CPP's mscorlib)
    Model/GameState.cs     tiles, units (with passengers), improvements,
                           players, CurrentUnitId — the oracle's state schema
    IO/GameLogicData.cs    gamedata tables: unit stats/abilities, improvement
                           costs/abilities/route openers, tech movement unlocks
    IO/TraceStateIO.cs     snapshot loader + full-record delta application
    Actions/GameAction.cs  the traced action types, fields exactly as the
                           engine records them (+ the issuing command's type)
    Actions/ActionExecutor.cs  the executors (semantics below)
    Commands/CommandExecutor.cs  what each command does itself before its
                           actions (move/attack/capture/stay/freeze/end turn)
    Rules/PathFinder.cs    A* calibrated against the engine's GetPath
    Rules/Routes.cs        UpdateRoutesAction's route-network recompute
    Parity/Differ.cs       field-level differ with named diff kinds
    Parity/TraceReplay.cs  replay loop: execute → diff (delta + untouched
                           tiles) → resync from a full truth mirror
  src/Polysharp.Cli/       CLI
```

Calibration tooling (Python, in the project's `tools/`):

```
tools/probes/probe_pathfinder.py  black-box queries to the live engine:
                                  IsTileAccessible, GetMovementCost, GetPath
tools/calib/astar_search.py       searches A* variants against probe answers
tools/calib/astar_ties.py         second-stage heap tie-break search
tools/calib/routes_model.py       UpdateRoutes prototype scored on traces
tools/calib/routelib.py, routes_probe.py, routes_rule.py, routes_steps.py
                                  route-network exploration helpers
tools/calib/inspect_actions.py    any action type's fields and exact per-field
                                  effects in a trace (--summary for all types)
tools/probes/probe_bigmap.py      how long full AI games run on large maps
```

## Usage

```bash
dotnet build polysharp/src/Polysharp.Cli/Polysharp.Cli.csproj -c Release

# per-action parity replay against ground truth
dotnet polysharp/src/Polysharp.Cli/bin/Release/net9.0/polysharp.dll replay \
    traces/holdout_v22.jsonl --report reports/csharp_holdout_v22.json

# closed-loop (no resync) — measures drift accumulation instead
dotnet polysharp/src/Polysharp.Cli/bin/Release/net9.0/polysharp.dll replay \
    traces/holdout_v22.jsonl --no-resync --games 1,3,7
```

Report examples carry `g<game> s<seq>` so any divergence can be looked up in
the trace directly.

## Calibrated semantics (highlights)

Each of these was derived from the traces or from engine probes and is
validated on every replay; see the comments in `ActionExecutor.cs`.

**Structure**
- **Commands, then actions.** A command's own `Execute` changes state before
  its actions run (`Commands/CommandExecutor.cs`): Move sets `moved`; Attack,
  Capture, Stay, FreezeArea, Swarm and BreakIce exhaust the unit; EndTurn
  readies the ending player's units, records `prev_end` and thaws them.
- **Actions trust their own fields.** `AttackAction.Damage`,
  `ExamineRuinsAction.Reward`, `ResearchAction.Cost` are engine-resolved
  outcomes — never recomputed.

**Unit ids and carriers**
- `CurrentUnitId` is the last id handed out; a new unit takes `++CurrentUnitId`.
- Creating a `carry` unit consumes **two** ids: embarking (carrier = +1,
  counter +2), carrier upgrades (+2, id kept), ruins rammerships (which come
  with a fresh warrior passenger holding the second id). A growth upgrade
  (dragon egg → baby dragon) takes one id and restores full health. Explorer
  rewards consume one id for a temporary explorer.
- Embarking stores the whole unit as the carrier's `passenger`; the carrier
  shares its health and effects. Giants board a juggernaut, cloaks a hidden
  cloak boat, daggers a pirate, everyone else a transport ship.
- Carriers are promoted through their passenger (the carrier takes the +50
  health), freeze/poison/cure/thaw reach the passenger, and a carrier heals up
  to the larger of its own and its passenger's maximum.

**Homes**
- A unit trained in a city belongs to it; units spawned elsewhere have home
  `(-1,-1)`. A capture rehomes the capturing unit and its passenger (unless
  `independent`) and makes the previous owner's supported units homeless.
- A converted unit (and its passenger) joins the converting player's capital.

**Combat and movement**
- Attacks never move the attacker; a follow-up `MoveAction` with
  `Reason = Attack` advances it. A `MoveAction` sets `moved` only for
  `Reason = Command` (centipede segments follow their head this way); pushes
  (a spawning super unit displacing a unit) leave it.
- `escape` units get `moved = false` back when they attack — skating escape
  units (battle sled, ice fortress) only when the predicted post-combat tile
  is ice. Land units killing ships do not advance onto water. `skate` units ending a move
  off the ice lose their attack.
- `Splash` hits (stomp, explosions) leave the unit on the origin tile's flags
  alone but it gains the kill's XP; the kill is credited to the acting player.
- XP for kills goes to every unit except `static` ones (giants, boats,
  monsters) — `promotionLimit` is not the criterion.
- Veterans heal up to their maximum + 50; a poisoned unit is cured instead of
  healed; a boosted unit loses the boost when hit.

**Cities and score**
- A city's worth is `max(0, 50 + 50·level + 5·xp + 100·min(xp, 0))`.
  Population removal charges the difference in worth to the **city's owner**;
  this explains score losses of 105, 95 and zero at starvation thresholds.
- City rewards are appended to the city's `rewards`; level-up decrements the
  `upgrade` counter with UInt16 wraparound.
- `unique` improvements (monuments, ice bank) are recorded per player. Roads,
  `consumed` and `discrete` builds leave no improvement object; gamedata
  `creates` adds tile effects (algae) and changes terrain (clear/burn/grow
  forest — the crop arrives separately).

**Tribes**
- *Polaris*: `FreezeTile` sets the Polaris climate and turns water/ocean into
  ice, keeping altitude (−1 water, −2 ocean) so `BreakIce` knows what to
  restore; `FreezeUnit` adds Frozen and exhausts (lasts until the owner's turn
  ends); `ClimateChange` sets any climate.
- *Aquarion* (`flooded`): a captured city tile floods (any other captor drains
  it); `FloodTile` floods; flooded land routes as wetland.
- *Cymanti*: `PoisonUnit`; centipedes `Eat` to grow a segment behind them
  (leader/follower links, unlinked when a segment dies, cleared when a segment
  becomes a head); `Explode`; shamans' `Swarm` boosts neighbours (effect 6).
- Mind benders `Convert`; cloaks `Hide` (Invisible), `Infiltrate` (spent) and
  earn `InfiltrationReward` (the city is robbed until its owner's turn ends);
  `BreakPeace` costs the breaker's units their attack this turn; `Bubble`,
  `BuildRoad`, `DisbandUnit`, `CreateResource`, `ImprovementLevelDown`,
  `ChangeCityConnection` are modelled as their fields say.

**Turns, fog, diplomacy**
- Rotation is players 1..N then nature (255), wrapping to the first living
  player with the turn counter incremented on the wrap.
- `ExploreAction` reveals exactly one tile (appends the player to
  `explored_by`); `MeetAction` adds the other player to the actor's
  `known_players` only.
- `WipePlayerAction` sets the target's `killed_turn`/`killer_id` and the
  wiper's `wipe_outs`.

**Water routes** (`Rules/Routes.cs`, `Rules/PathFinder.cs`)
- Every update recomputes all players' networks. Nodes are a player's route
  openers (port, outpost, atoll, mycelium, bridge) and — when the player has a
  `network` opener (atoll, mycelium) — their cities, which link only to network
  openers. Each unordered pair (row-major order) is joined by a router A* path
  with a geometric range limit. The last step may exceed the budget when its
  predecessor is still below the budget. Endpoint terrain lists are intersected.
- Router accessibility (probed): explored, own/neutral/peaceful territory, a city
  or terrain unlocked by tech and accepted by both openers; ordinary water is
  entered from land only through an own port after tribe overrides.
- Entering a tile costs 5 if it is a city, bridge, road or already routed
  earlier in this update, else 10. Algae and flooded land count as wetland.
  All route updates in the current acceptance corpora match.
- A*: x-major neighbour order, priority = cost + unscaled Manhattan distance,
  FIFO among equal priorities and strict relaxation.

## The RNG layer

The engine's two random sources are reproduced directly:

1. **`XXHash` (gameplay RNG, village names, map generation)** — xxHash32,
   implemented from Yann Collet's public spec in `Rng/XxHash32.cs`.
2. **`System.Random` (utility RNG, unseeded mapgen path)** — seeded Random in
   .NET uses the same Knuth-subtractive algorithm as Unity IL2CPP's BCL.

## Independent forward simulator scope

Core replay remains a verification harness. Native supplies the complete ML
environment using the original engine. An independent DLL-free forward engine
would additionally require:

1. Unit movement: `PathFinder.GetMoveOptions` with unit settings — the same
   A* with per-unit accessibility/costs, calibratable with the same probe.
2. Complete command → action expansion, validated against the `command` field every
   trace record already carries.
3. Complete combat side effects, tasks, scheduling and random/continent state;
   ordinary direct damage now has an independently tested integer formula.
4. Independent map generation, validated against `init` snapshots.

## Local engine dependency

Native loads the user's installed `GameAssembly.dll` and IL2CPP data locally.
The original DLL is neither modified nor redistributed. Gamedata is extracted
from the same installation. Core calibration uses reflected signatures,
behavioral probes and read-only diagnostic disassembly. Matches run locally
without contacting Polytopia's servers or accounts.
