# Core parity fuzzing (7–8 October 2026)

How well does the independent Polysharp.Core engine match the shipped engine
when nobody plays sensibly? The acceptance corpus and the
[stress games](stress-parity.md) are played by the engine's own AI, which never
does many legal but odd things: attacking a peace partner, freezing with a
captured mooni, capturing with a double-ready unit, building a bridge beside a
thawed outpost. Random-play fuzzing aims at that gap. Players choose uniformly
among their legal commands (triggers included), on large maps and in very long
games, and every action is compared.

## Setup

`tools/parity_fuzz.py run` plays games with the real engine
(`tools/oracle_trace.py --policy random|mixed|ai --directions`) and replays each
one through Core twice:

- **Resync:** Core is reset to the engine's state after every action, so every
  mismatch is a separate finding.
- **Closed loop:** Core continues from its own state, so the replay shows how
  far one error drifts.

Every game is randomised:

- map size 16–30 tiles;
- 2–16 players, any of the 16 tribes;
- 4 game modes and 6 map types, difficulty Easy to Crazy;
- 30–150 turns, with every seat flagged human so the game runs to its cap;
- policy: uniformly random legal commands (60%), a per-player mix of random
  and AI play (30%), or the Crazy AI (10%).

A game is deterministic given its seed, so any failure can be re-recorded. The
recorder (schema 2.4) also writes:

- every issued command, so the probes can replay random games in the engine;
- each unit's facing direction.

A trace is deleted once both replays pass. A failing game keeps its trace,
reports and divergence log in `logs/parity_fuzz/<run>/failures/`. Findings are
grouped by signature: action type plus the kinds of field difference.

| Tool | Use |
|---|---|
| `parity_fuzz.py run --run-id R --workers 16 --actions N --seed S` / `status` | A campaign; about 800 compared actions per second with 16 workers |
| `fuzz_regress.py [RUN ...] [--closed]` | Replays every kept failing game with the current build: the fix-and-check loop |
| `core_regression.py` | All Core checks in one command: rule tests, the acceptance corpus (strict, both modes), 11 forward-simulator corpora, the 10 stress traces (both modes) |
| `trace_context.py TRACE SEQ` | Streams a trace up to a record: the command, its earlier records, the tiles and units around it |
| `trace_actions.py ACTION TRACE... [--summary]` | What the engine changed for one action type |
| `probes/probe_route_case.py TRACE SEQ [--around X,Y]` | Replays a game inside the engine and asks its path finder (`IsTileAccessible`, `GetPath`) the same route questions Core answers |

All of them are in `tools/` and use the build named by `POLYSHARP_DLL`, or the
Release build by default.

## Results

| Campaign | Games | Compared actions | Resync parity | Exec errors | Findings left after fixes |
|---|---:|---:|---:|---:|---:|
| fuzz_pilot (seed 101) | 23 | 321,039 | 96.82% | 7,331 | 0 |
| fuzz_r2 (seed 202) | 175 | 2,466,778 | 99.9957% | 0 | 0 |
| fuzz_r3 (seed 303) | 798 | 10,635,776 | 99.9989% | 0 | 0 |
| fuzz_r4 (seed 404, confirmation on the fixed build) | 824 | 10,685,303 | 99.99993% | 0 | 1 (hidden state, below) |

- The pilot found the unmodelled actions; each later round found rarer rules.
- After the fixes, every kept failing game but one replays exactly in both
  modes, with no closed-loop drift.

## Rules found

Every rule below was read off the engine's behaviour by tallying all
comparable cases across the kept traces before encoding it. Single-sample
guesses are a trap. For example, "a stomp of 0 damage hits nobody" fitted the
stress case but broke the forward corpus, where the engine deals a stomp of
0 after a disembark.

| Area | Rule |
|---|---|
| Actions | `DestroyImprovementAction` (removes a route opener's road and restores a required resource), `DecomposeAction`, `ModifyScoreAction` and `ClearTileEffectAction` are now modelled; they made up all 7,331 pilot execution errors. |
| Diplomacy | An attack command records no attack against a peace partner (state 1), nor in the turn the peace was broken (state 3). Breaking peace spends the breaker's units outside the other player's borders. |
| Stomp and tentacles | A strike needs a non-zero raw damage (a juggernaut at 10 HP and a Jelly at 2 HP strike nobody). A hidden unit is struck but not counted as an attack. A unit pushed out of a city (a Jelly, an island) strikes nobody. A newly trained Jelly strikes at once. |
| Freezing | The frozen tile takes the freezer's own tribe climate (a captured mooni gives the captor's). A damaging freeze ends a boost. A boat that came out of a ruin with its passenger aboard is frozen alone; an embarked boat's passenger freezes with it. Boost and its removal reach a boat's passenger too. |
| Advancing after a kill | A skater (battle sled, mooni) never advances onto water, except onto tile effect 4 and onto a bridge it does not approach from the bridge's closed sides. Nobody advances into the city of a peace partner, or of a player whose peace was broken this turn. A land unit advances into its own port or a peace partner's, and embarks. |
| Commands | A capture spends a double-ready unit's extra action. A converted unit joins the capital, or, if the capital was captured, the player's first city in row order. Only a `manual` improvement spends the building unit. |
| Cities | Population beyond a level's need carries over on level-up (6 at level 3 leaves 2). City worth includes the city's base score. A non-Aquarion captor drains the city tile of tile effects 1 and 4. |
| Centipede | A new segment never goes on open water. Only a move within the same command, from a neighbouring tile, decides where it grows. A killed head hands its moved and attacked flags to its first segment. |
| Water routes | A route may step from land into a peace partner's port, but never into a Polaris or Aquarion port from land or ice. A wetland water tile counts as wetland only on a route that may use wetland. A bridge's span is read from its neighbours now: north–south when both of those are land, else east–west, else it is unanchored and open from every side. |

## Merged with the engine-code ports (18 October)

Between 8 and 17 October the stress-parity work ported several mechanics
straight from the engine's own code (`ActionUtils.AreaDamage`,
`MoveAction.ExecuteDefault`, `IsTileAccessible` in `Rules/Movement.cs`). The
fuzz rules above were merged into that code on 18 October, keeping the ported
versions wherever both covered the same mechanic. Several fuzz rules (stomp
damage, skater advances, centipede growth) were already covered by the ports.
The merged Core was then checked:

- every kept fuzz game replays exactly except the hidden-state case below
  (63 of 64; 1.66M actions);
- the rule tests, the acceptance corpus, the 11 forward corpora and the ten
  stress games, in both replay modes: see `core_regression.py`.

## Forward parity from the decompiled engine (19 October)

Replay parity checks Core against each action the engine recorded. Forward
parity checks the forward simulator, which generates those actions itself: at
every command, a copy of the resynced state runs the command through
`ForwardSimulator`, and the result is compared with the engine's state at the
next command. The comparison covers every tile, unit and player, plus the
pending action stack, the pending command triggers, the current unit id, the
turn and the active player.

The engine keeps some state that the per-action records leave out: tasks,
diplomacy messages, the action stack and the triggers. `oracle_trace.py
--hidden` (trace schema 2.5) writes these in a `hidden` record before each
command and once at the end. `polysharp replay --forward` uses them, and
`parity_fuzz.py` records and checks this way by default.

The first forward campaign (`fwd_r2`, 139 games, 637,761 commands) reached
99.27% forward parity, with about 4,600 diverging commands. Each divergence
was traced to the engine method behind it in `decompiled/` and ported.
Afterwards, all 129 kept games are exact in forward simulation too, with
replay unchanged. The mechanics that were wrong or missing:

- the action stack: children run in reverse push order; sub-actions committed
  together run in the order they were added; 12 command types never call
  `CommandBase.Execute`, so they push no `EndCommandAction` or
  `RunDeferredAction`;
- `UpdateRoutesAction` never updates city connections; only
  `UpdateCityConnectionsAction` does, and for several players it runs the last
  player's changes first; the capital is never counted as connected;
- freezing (`FreezeAreaAction`, `TileData.IsFreezable`,
  `UnitState.IsFreezable`) and ice (`HasBreakableIce`, the reveal of a hidden
  breaker, `CheckIceBankLevels` in both directions);
- embassies destroyed only by an attack
  (`ModifyDiplomacyRelationsFromAttack`) or by the capture of a capital;
- the explorer's path (`ScoutMoveAction.GetNextTargetDefault` over
  `FastPath`), infiltration rewards (Rebellion and Poison), and pushing a unit
  off an occupied tile, centipedes included;
- embarking and disembarking (`ActionUtils.WillUnitEmbark`), retaliation
  (`CanDefenderRetaliate`), the Pacifist task, meeting rewards, border growth,
  lost cities from ruins, resource visibility, and the winner check
  (`GameState.TryGetWinner`).

A second forward campaign on the fixed build (`fwd_r4`, seed 909, 155 games,
685,224 commands) had replay parity 1.0 and forward parity 99.998%: 16
diverging commands in 8 games, from six rules not yet seen. Each was ported
from the engine code, and all 8 games are now exact:

- a Jelly's tentacles strike only an opponent's unit without a peace treaty
  with the Jelly's owner (`ActionUtils.getTentacleOwner`);
- border growth checks neighbouring improvement levels and climate over the
  whole city area, tile by tile, not only on the claimed tiles
  (`ExpandCityAction.ExecuteDefault`, `CheckSurroundingArea`);
- a poisoned infiltrator leaves spores where it dies (`ActionUtils.KillUnit`);
- at turn start any improvement levels down to its computed level, not only an
  ice bank (`ActionUtils.UpdateImprovementLevel`); a `maxLevel` of 0 (a ruin)
  means no cap (`CalculateImprovementLevel`);
- a peace partner's unit never retaliates: `AttackCommand.ExecuteDefault` skips
  the battle results for it.

The next campaign (`fwd_r5`, seed 1010, 139 games, 660,620 commands) had 7
diverging commands in 6 games, from seven more rules, all now ported:

- an `UpdateRoutesAction` on the engine's stack never updates connections; the
  engine always pushes a separate `UpdateCityConnectionsAction` with it;
- `ChangeCityConnectionAction` checks the Network task after pushing its
  population changes, so a completion runs first;
- a kill by an attack is in the attack's own player's name
  (`ActionUtils.PerformAttack`), and spores always go to the current player
  (`SpawnSporeResource`);
- breaking ice under a unit the breaker cannot see reveals the unit and leaves
  the ice (`ActionIsBlockedByInvisibleUnit`);
- an infiltration strike pops the garrison's bubble;
- `GameState.HasFlaggedNeedForUpdateRoutes`, set by every explore and cleared
  only by `RunDeferredAction`, can outlive a command. The recorder now writes it
  in each hidden record (`routes_flagged`), and Core loads it. Traces recorded
  before 19 October lack it: one `fwd_r5` game diverges for this reason and is
  exact once re-recorded.

`fwd_r6` (seed 1111, 147 games, 662,011 commands) had a single diverging
command: a unit pushed off a tile must end on a tile it may finish on
(`PathFinder.GetPath` checks `IsAllowedToFinishOnTile`, so a Moth is never
pushed into a city it could infiltrate). After that fix every kept game of
`fwd_r2` to `fwd_r6` is exact in forward simulation, apart from the one
`fwd_r5` trace that predates the `routes_flagged` field.

| Forward campaign | Games | Commands | Diverging commands | Left after fixes |
|---|---:|---:|---:|---:|
| fwd_r2 (seed 202) | 139 | 637,761 | about 4,600 | 0 |
| fwd_r4 (seed 909) | 155 | 685,224 | 16 | 0 |
| fwd_r5 (seed 1010) | 139 | 660,620 | 7 | 0 (1 needs re-recording) |
| fwd_r6 (seed 1111) | 147 | 662,011 | 1 | 0 |
| fwd_r7 (seed 1212) | 154 | 622,397 | 2 (1 game) | 0 |
| fwd_r8 (seed 1313) | 163 | 686,252 | 11 (4 games) | 0 |

Replay parity was 1.0 in all of them. `fwd_r7`'s case: `CaptureCityAction`
pushes no route updates; `CaptureCommand` pushes them, so a city risen from a
ruin gets only the ruin's own update. `fwd_r8`'s: a captured city runs the
same per-tile climate and neighbour-level loop as border growth over its whole
area; the tentacle owner is the first healthiest Jelly in `GetArea` order
(x-major); only the command's own move pushes a reselect; and a move pops a
bubble before an autoflood but adds one only after the explores.

`tools/forward_cases.py RUN [COMMAND]` prints example divergences from a
campaign, with the actions each side generated; `fuzz_regress.py` reports
forward totals next to the replay findings. The first campaign with hidden
records (`fwd_r1`) predates the stack field and cannot be checked this way.

## Totals and what is left

- Four campaigns: 1,820 games and 24.1M compared actions. The engine executed
  44.2M actions for them, counting no-ops; every compared action was checked
  in both replay modes.
- No execution errors since the pilot.

The one remaining divergence comes from engine state that the trace does not
record (`fuzz_r4 g000424 seq 3421`). A ruin that becomes a city on the ocean
turns some of its ocean neighbours into shallow water. Which neighbours looks
random: here north and west, not south. A frozen neighbour shows no visible
change; its altitude stays -2. When that ice breaks later, it becomes shallow
water, not ocean. Core cannot see this. Altitude predicts the thaw in the
other 5,516 of 5,517 ice breaks.

## Reproducing

```bash
python tools/parity_fuzz.py run --run-id my_run --workers 16 --actions 10000000 --seed 404
python tools/parity_fuzz.py status --run-id my_run
python tools/fuzz_regress.py my_run --closed
python tools/core_regression.py
```

The campaign summary is copied to `reports/parity_fuzz.json`. The run folders
are under `logs/` (not versioned).
