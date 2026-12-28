# Polysharp native ML backend

The selected backend is C# driving the installed original engine directly. It
executes original rules, including every special tribe, tasks, turn scheduling,
map generation, command consequences and victory conditions. It preserves engine
behavior by using the engine's implementation. The independent C# forward
simulator now passes all 44,159 captured command transitions and supports
branching and checkpoints. See its [API and validation scope](forward-simulator.md).

Target: Steam client **2.17.3.16375**, rules **123**, data **28**, Windows x64,
.NET 9 and the locally extracted `gamedata/GameLogicData28.json`. The backend
rejects a different installed rules/data version. Set `POLYTOPIA_DIR` when the
game is installed outside the default Steam directory.

## Build and use from Python

From the repository root:

```powershell
dotnet restore polysharp/src/Polysharp.Cli/Polysharp.Cli.csproj --configfile polysharp/NuGet.Config
dotnet build polysharp/src/Polysharp.Cli/Polysharp.Cli.csproj -c Release --no-restore
python tools/check_native_parity.py
```

The C# projects have no external NuGet dependencies. The Python transport uses
NumPy; `polysharp.gym_env` also needs Gymnasium.

```python
from polysharp.client import PolytopiaEnv

env = PolytopiaEnv(size=11, tribes=[4, 17], mode=1, max_turns=30)
obs, info = env.reset(seed=1234)
while not (info["terminated"] or info["truncated"]):
    action = policy(obs["planes"], obs["scalars"], info["action_features"])
    obs, reward, terminated, truncated, info = env.step(action)
env.close()
```

Actions are indices into the current legal list (a **dynamic** action space of
`info["action_count"]` entries; `info["action_mask"]` is all ones). Out-of-range
actions fail without mutation. Each forced city reward offers both valid choices;
peace responses offer acceptance and rejection. Normal legal enumeration uses
the original UI enumerators, unlockable technologies, unit movement/range and
native validation. Match lifecycle commands and resignation are available through
the direct `NativeMatch` command API rather than the policy's ordinary play list.

### Action features

Every legal action has a row in `info["action_features"]`, an int32
`(action_count, 7)` matrix read directly from the command object:

| Column | Meaning |
|---|---|
| `kind` | index into `worker.metadata["action_kinds"]` (`EndTurnCommand`=0, `MoveCommand`=1, `AttackCommand`=2, `BuildCommand`=3, `TrainCommand`=4, `ResearchCommand`=5, ...) |
| `origin_x`, `origin_y` | unit tile of moves and attacks |
| `target_x`, `target_y` | destination, attack target or the tile acted on |
| `parameter` | improvement/unit/tech type, city reward, ice/effect kind, or 1/0 for a peace answer |
| `opponent` | opponent id of diplomacy commands |

Absent values are -1. Slot positions are not stable between states, so a policy
should score the candidates from these features (pointer-style) rather than
learn fixed slot meanings. `env.commands()` returns the original encoded command
bytes of the current list, for logging and exact replay.

### Fog and the legal list

Protocol 2 workers (the default) use `explored_actions_only=True`: tile
commands whose origin or target the acting player has never explored are
dropped, and unexplored tiles are not enumerated. The original validator accepts
roads and bridges on such tiles, so the unfiltered list leaked map information;
on the 248 sampled larger-map states it removed 15,846 of 54,022 actions, all
`BuildCommand`s, and was 33% faster to enumerate. Diplomacy commands are kept
even when they name an unexplored capital. The filtered list is exactly the
unfiltered list minus those commands, in the same order (checked every step by
`native-validate`). Pass `explored_actions_only=False` for the engine's raw list;
`omniscient=True` disables the filter.

### Self-play

`agents=[1, 2]` (with `human_players` covering them) makes those players
caller-controlled; remaining players use the original AI. Control returns at
every decision of any controlled player: `info["agent"]` is the player to act,
observations are from that player's view, `reward` belongs to the player who
took the step and `info["rewards"]` has one entry per controlled player (score
change since the previous result, plus ±1 at natural termination). No AI runs
for controlled players, so self-play is several times faster than AI opponents.

## Observations and state

`planes` is float32 with shape **(24, height, width)** in the channel order
returned as `channels`. Scalars are turn / 100, stars / 50, score / 10000,
legal action count / 100 and native phase. Plane values retain engine enum IDs;
unit health is native health / 100. The encoder provides terrain, ownership,
capital, road/route, units/type/health/readiness, improvement/type/level, resource,
visibility, climate, altitude, unit/tile effects, city population/XP/production,
unit XP and passenger type. Effect planes are integer bit masks stored as floats.

Default observations zero unexplored tiles, hide invisible enemies, and respect
native resource visibility. The encoder is a research feature representation;
it does not reproduce every retail UI hint, such as distant Elyrion ruin icons.
`omniscient=True` provides a privileged fully revealed representation. For full
state, use native objects in C# or `env.save()`; the serialized state retains the
original engine's fields rather than just the 24 observation planes.

`env.save()` returns the original versioned binary state, and `env.load(blob)`
restores it and returns control to the agent. C# `NativeMatch.Clone()` uses the
same format. The engine normalizes Nature's color on the first load; subsequent
serialization is idempotent. Native AI caches and process-dependent score
tie-breaking mean repeated seeded episodes are not promised to have identical
serialized hashes. Store initial state and command bytes for regression replay.

Reward is score change / 100 plus +1 for a win or -1 for a loss at natural
termination. `terminated` means the engine ended the game; `truncated` means the
wrapper's `max_turns` was reached. Both produce an empty action list. AI execution
errors and command guards raise errors rather than quietly ending turns.

## Parallel collection

Each worker process owns one IL2CPP runtime (initialized once per process, about
0.2 s); run parallel rollouts in separate **processes**.

```python
from polysharp.vec_env import AsyncVecPolytopiaEnv

pool = AsyncVecPolytopiaEnv(64, num_workers=16, batch_size=32, seed=0, size=11, tribes=[4, 5], max_turns=30)
pool.async_reset()
while training:
    obs, rewards, terminated, truncated, infos, env_ids = pool.recv()
    actions = policy(obs)          # obs["planes"], ["scalars"], ["action_features"], ["action_mask"]
    pool.send(actions, env_ids)
pool.close()
```

`AsyncVecPolytopiaEnv` is EnvPool-style: `recv()` returns the first
`batch_size` environments with results, so a worker never waits for another
environment's long opponent turn, and inference on one batch overlaps
simulation of the next when `num_envs` is about twice `batch_size`. Track
trajectories by env id. `VecPolytopiaEnv` is the synchronous, SB3-shaped
alternative (`reset()`, `step(actions)` over all environments); one slow step
holds every worker, so it collects about half as fast with AI opponents.

Both batch observations as `planes (N, 24, H, W)`, `scalars (N, 5)`,
`action_features (N, A, 7)` padded with -1 and `action_mask (N, A)`, where `A`
is `max_actions` or the longest list in the batch. Finished episodes reset in
the same exchange: the returned observation starts the next episode, and
`infos[i]` carries `final_observation` and `final_info`.

`polysharp.gym_env.PolytopiaGymEnv(max_actions=512, ...)` is a Gymnasium
`Env` with a `Discrete(max_actions)` action space, a `Dict` observation including
the padded features and mask, and `action_masks()` for sb3-contrib MaskablePPO.
It raises if a legal list exceeds `max_actions` rather than hiding commands.

`env.timings()` / `pool.timings()` report cumulative C# seconds in opponent AI,
command execution, legal enumeration and observation, to locate a bottleneck.

## Wire protocol and C# use

`polysharp native-serve` reads JSON request lines: `hello`, `reset`, `step`,
`observe`, `commands`, `timings`, `save`, `load`, `close`, and `batch`. With
`--binary` (protocol 2, the Python default) each reply is a frame: int32 header
length, int32 payload length, a JSON header and a payload of raw little-endian
tensors that the header references as `[offset, length]` byte ranges; planes and
action features need no base64 or copying. Protocol 1 (no flag) keeps JSON lines
with base64 tensors and command bytes, and the unfiltered legal list by default.
Every response has `ok` and either `result` or `error`.

Reset settings are `seed`, `size`, `map_preset`, `mode`, `difficulty`, `tribes`,
`human_players`, `turn_limit`, `score_limit`, `agent`, `agents`, `max_turns`,
`omniscient`, `explored_actions_only`, `command_bytes` and `action_names`. A
`step` with `reset_seed` resets a finished episode in the same reply
(`{"final": ..., "reset": ...}`). Modes are 1 Perfection, 2 Domination, 3 Glory,
4 Might, 5 Custom and 6 Sandbox; map presets are 1 Dryland through 6 Pangea.

The `Polysharp.Native` project exposes `NativeEngine`, `NativeMatch`,
`NativeEnvironment`, `LegalActionSet`, `MatchSettings` and `Observation` directly
to C# applications. Dispose matches, legal sets and returned native objects to
release GC roots. `NativeMatch.Execute(byte[])` decodes original command bytes;
`IsValid`, `LegalActions(player, exploredOnly)`, `Observe`, `Serialize`, `Clone`,
`Winner` and `StepAi` use the original engine. `LegalActionSet` carries `Names`,
`Features` and lazily serialized `Bytes(i)`. `NativeEnvironment` takes `agents`
for self-play and records `Timings`.

## Implementation notes

Hot paths read engine state through field offsets resolved by name at startup
(`NativeLayout`), not through property-getter invocations. Each distinct legal
candidate is validated once by the engine; duplicates are detected from the
command object's contents before validation, and command bytes are only
serialized on request. Observation encoding reads fields directly and asks the
engine about resource visibility once per resource type. GC handles in this
IL2CPP build are pointer-sized.

Legal enumeration accepts moves from the engine's own move search without
re-running `MoveCommand.IsValid` when the unit can move (movement ≥ 1). That
validation re-planned the same path and was half of all enumeration time;
zero-movement units are still validated. Ordered legal lists are unchanged:
golden hashes and `polysharp native-legal-diff` (both paths at every decision of
long 16-tribe 30×30 games and 2-tribe 11×11 games, 182,614 decisions and 34.3M
actions with zero mismatches) check this. `POLYSHARP_FULL_VALIDATION=1` selects
the reference path. Enumeration is 1.8–4.8× faster, more on crowded boards; see
[self-play performance](../research/performance.md). `native-profile` reports a
per-stage breakdown of legal enumeration.

## Measured throughput

[Performance report](../../reports/native_ml_performance.json), same machine (Intel
i9-13900HK laptop, 20 threads), before and after the 2026-10-02 rewrite:

| Workload | Before | After |
|---|---:|---:|
| Legal lists over 872 golden states | 2.30 s | 1.48 s |
| Observations (2 per state) over 872 states | 0.90 s | 0.094 s |
| `native-benchmark 20 ml` (AI + legal + observation every command) | 558 cmd/s | 751 cmd/s |
| One Python env vs original AI, 11×11, random policy | 408 steps/s | 470 steps/s |
| Self-play in C#, 11×11 / 30×30 8 players | not available | 2,290 / 1,157 steps/s |
| 64 envs vs original AI, 19 workers, sync / async | — | 1,571 / 2,977 steps/s |
| 64 self-play envs, 16 workers, async | — | 9,454 steps/s |

Against original AI opponents the AI is about 80% of each step, so one process
gains modestly; the gains come from asynchronous parallel collection (about 86%
of the measured C# ceiling of ~3,450 steps/s for 16 processes on this laptop)
and from self-play. Numbers include IPC and batching but no inference. The
original `native-benchmark 20` without ML is unchanged at about 1,250–1,300
AI commands/s because it is the original AI.

## Acceptance

`python tools/check_native_parity.py` runs, and [native acceptance](../../reports/native_acceptance.json) records:

- 573 original encoded commands with exact full serialized states after execution.
- 561 exact legal sets against the separate Python driver, across all 16 tribes
  and four map presets; 20 command types appear in the fixtures.
- 51 additional complete-state and legal-set fixtures for neutral roads/bridges.
- Golden hashes of ordered legal lists (112,507 commands), fog and omniscient
  observations, scores and phase over 872 states including 248 sampled
  16×16–30×30 states (`native-golden`), produced by the binding before the
  performance rewrite and matched exactly after it.
- 16 ML episodes and 3,849 agent commands, including clone/load, wire encoding,
  fog, invalid actions, action features, the explored-only subset property and
  collection by both CLR and IL2CPP garbage collectors; three self-play episodes
  check control, per-player rewards and that no AI runs for controlled players.
- Python transport over both protocols, `commands`, timings, auto-reset, sync
  and async vector envs, self-play and the Gymnasium adapter.

This validates the binding and research interface. Original gameplay parity is
provided by executing the original implementation. The independent replay core
separately passes 211,666 regression comparisons and all 106,943 recorded actions
in 23 games in both resynchronized and closed-loop replay.

Diagnostics: `polysharp native-profile [states] [n]` reports per-stage costs over
fixed states; `polysharp native-benchmark env [episodes] [size] [players]
[max_turns] [--raw] [--selfplay]` measures environment steps in-process;
`python tools/benchmark_vec_env.py [--async] [--selfplay]` measures parallel
collection from Python.
