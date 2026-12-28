# Game update 2.18.0.16751 (game version 124), 3 November 2026

Steam updated The Battle of Polytopia from 2.17.3.16375 (game version 123) to
**2.18.0.16751 (game version 124)**. Unity (6000.3.17f1) and the IL2CPP
metadata version (39) are unchanged. This note records what changed in the game
logic, how it was found, and what was changed here.

## What changed for this project

| Area | Before | After |
|---|---|---|
| Game-logic database | GameLogicData1–28 | **byte-identical**; no GameLogicData29. Units, techs, improvements and tribes are unchanged. |
| `data.unity3d` | bundle flags 0x43 | flags 0x243: the new `BlockInfoNeedPaddingAtStart` bit; `tools/unitybundle.py` now aligns after the block table |
| `VersionManager.GameVersion` | 123 | 124; `IsGameVersionSupported` now accepts `< 125` |
| `Polysharp.Native` | refused anything but 123 | accepts the validated versions 123 and 124 (`NativeEngine.ValidatedVersions`) |
| `Polysharp.Core` | rules 123 only | rules 123 and 124 (`GameState.SupportedRulesVersions`); new `HoudiniAction`; Explode stack rule below |
| Enums | — | one new value: `ActionType.HoudiniAction = 89`. `CommandType`, unit, tech, terrain and effect enums are unchanged, so the network's action and observation encodings are unchanged. |

## Rule changes (from the decompiled engine, both builds read)

1. **`ActionUtils.TrainUnitOnOccupiedSpace` pushes a `HoudiniAction`** right after
   the `KillUnitAction` of an occupant that cannot be pushed off the tile. Its
   `Execute` is empty (a presentation cue). It is **not version-gated**, so the
   new build also emits it when an older game is replayed. Its `GetActionType`
   shares machine code with `KillUnitAction`'s (it reports `KillUnit`) and it
   serializes like one, but a drained action stack never holds it. Core emits
   it from `ForwardSimulator.SpawnOnOccupiedTile` when
   `HoudiniOnOccupiedSpawn` is set; trace replays set that from the new
   `build` field of the trace header (absent in older traces, which are
   replayed as build 2.17).
2. **`ExplodeCommand.Execute` calls `CommandBase.Execute` when `Version > 123`**,
   so an explosion now pushes `EndCommandAction` and `RunDeferredAction` like
   most commands (Core: `ForwardSimulator`, `CommandsWithoutBase`).
3. **`GameStateUtils.AddNaturePlayer`** gives the nature player the match's
   handicap (`GameSettings.Handicap`: Easy 0, Normal 1, Hard 2, Crazy 4) instead
   of the constructor's 1. It is serialized, so new games' state bytes differ
   at other difficulties; gameplay reads of a handicap never reach the nature
   player. Core reads it from traces; no change.
4. **Achievement tracking** (`AchievementPersistentData`: kill streaks, last
   violent action, stepping on land, unit types) is called from attacks,
   moves, training, upgrades and end of turn. It is static client data, never
   game state.

Everything else that differs between the two decompiles is the compiler
inlining or out-lining helpers, Ghidra renumbering variables, or folded
functions. Some 156 game-logic methods differ in what they call. Each was
checked, including combat, income, embassies, path finding, capture, tasks
(`IsTaskCompleted` renamed `WasTaskCompletedJustNow`, same bodies), map
generation and ranking. None changes behaviour.

## How it was found

```bash
python tools/decompile/run.py --ghidra <ghidra>            # the new build, into decompiled/
python tools/decompile/diff_builds.py OLD_DECOMPILE decompiled [--filter REGEX] [--show N]
```

`diff_builds.py` compares methods by a fingerprint of what they do (callees,
fields, string literals, small constants, enum arguments), not by text. A
whole-build register reallocation made 2,673 of 3,408 bodies differ as text;
the fingerprint leaves 156 game-logic candidates, which were read by hand.
Version gates were diffed separately: the only new one is `0x7b < Version`
(Explode, and an achievement call).

## Parity on the new build

A random-play fuzz campaign on 2.18 (`tools/parity_fuzz.py run --run-id
v124_r1 --seed 2418`; maps 16–30, 2–16 players, every mode, random, Crazy-AI
and mixed play) has **replay parity 1.000000 and forward parity 1.000000** on
its games so far. Results are in `reports/parity_fuzz.json`.
The baseline decompile of 2.17.3 is kept in `baseline_v123/` (game-derived,
never committed).
