# The headless engine (polyheadless and Polysharp)

Run **The Battle of Polytopia**'s real game engine headless — no window, no
graphics device, no Unity player — as a reinforcement-learning environment.

This is not a reimplementation. It boots the IL2CPP runtime out of the shipped
`GameAssembly.dll` and drives matches through the same `GameState`,
`CommandBase` and `ActionManager` objects the retail client uses, against the
game's own bot.

The selected ML backend is now **Polysharp.Native**, a direct C# driver with
batched Python transport. The measured 20-game workload reaches **320 commands/s
with legal actions and observations**, versus 98 for the Python driver;
AI/command execution alone measures 815 versus 752 commands/s.
See the [ML API guide](native-api.md) and
[benchmark scope](../../reports/backend_benchmarks.json).

> Full reverse-engineering write-up: **[docs/engine/reverse-engineering.md](reverse-engineering.md)**

## Requirements

- Windows x64, .NET 9 for Polysharp, Python 3.10+ (tested 3.12), `numpy` for ML tensors
- A local install of Polytopia. It is found through your
  Steam libraries; set the `POLYTOPIA_DIR` environment variable to choose another folder.
- Verified against **2.17.3.16375** (game version 123) and **2.18.0.16751** (game version 124).

No other dependencies — the Unity asset-bundle reader and LZ4 decoder are
pure Python.

## Setup

Extract the game-logic database from your own install (it is not in the repository):

```bash
python tools/unitybundle.py "$POLYTOPIA_DIR/Polytopia_Data/data.unity3d" bundle.bin
python tools/extract_gamedata.py bundle.bin gamedata
```

Check everything works:

```bash
python tools/validate.py
```

24 checks covering determinism, save/load, legality masking, starting-setup
fidelity and full-length games.

---

## Quick start

### Drive a match directly

```python
from polyheadless.game import Engine

eng = Engine()                       # boots IL2CPP once per process
m = eng.new_match(opponents=1, map_size=11, game_mode=1, seed=1234)
m.start()

while not m.is_over and m.turn < 30:
    name, ok, err = m.step_ai()      # the shipped bot plays one command
    if not ok:
        print("rejected:", name, err)

print(m.turn, m.scores(), m.player_id(m.winner()))
```

### Play your own commands

```python
for cmd in m.legal_commands():       # the client's own enumeration
    print(cmd.cls.name, m.is_valid(cmd))

ok, err = m.execute(m.legal_commands()[0])
```

### RL environment

```python
from polysharp.client import PolytopiaEnv

env = PolytopiaEnv(tribes=[4,5], size=11, mode=1, max_turns=30)
obs, info = env.reset(seed=0)
while not (info["terminated"] or info["truncated"]):
    action = policy(obs["planes"], obs["scalars"], info["action_mask"])
    obs, reward, terminated, truncated, info = env.step(action)
    if terminated or truncated:
        break
env.close()
```

`obs["planes"]` is `float32 (24, H, W)`; `obs["scalars"]` is `float32 (5,)`.
`info["action_features"]` describes each legal action (kind, origin, target,
parameter, opponent). Use `polysharp.vec_env.AsyncVecPolytopiaEnv` for parallel
collection and `agents=[1, 2]` for self-play.
Build the Release CLI as described in the [ML guide](native-api.md).
Actions index the current `info["action_names"]`, so the
action space is dynamic and always exactly legal. Every non-agent player is
driven by the game's built-in AI.

```bash
python tools/env_demo.py      # random-policy rollouts
python tools/selfplay.py --games 12 --game-mode 1 --max-turns 300
```

---

## Layout

```
polyheadless/
  runtime.py    IL2CPP embedding + reflection (Class / Obj / method dispatch)
  game.py       Engine + Match: setup, commands, legality, save/load, tiles
  env.py        Gym-style single-agent environment
  oracle.py     action-level ground truth (generic reflection + SimulateAction)
tools/
  validate.py         24-check correctness suite
  selfplay.py         AI-vs-AI benchmark
  env_demo.py         random-policy rollouts
  oracle_trace.py     record action-level ground-truth traces
  diff_fuzzer.py      diff a Python port against the live engine, per action
  dump_api.py         runtime-reflected API dump of any assembly
  dump_enums.py       exact enum values via System.Enum
  unitybundle.py      dependency-free UnityFS reader + pure-Python LZ4
  extract_gamedata.py pulls the 28 GameLogicData TextAssets out of the bundle
  pe_exports.py       PE export table
  pe_imports.py       PE import table
  static_diff.py      hunts static state leaking between episodes
  probes/             the step-by-step investigation scripts
                      (probe_pathfinder.py: black-box engine pathfinding queries)
  calib/              calibration searches for polysharp (A*, water routes)
dumps/          GameLogicAssembly / PolytopiaAssembly / PolytopiaBackendBase APIs, enums.json
gamedata/       GameLogicData1..28.json
docs/engine/reverse-engineering.md     reverse-engineering write-up
docs/engine/differential-fuzzing.md  using the engine as an oracle for a reimplementation
```

---

## Using the engine as an oracle

If you are reimplementing the rules (e.g. in pure Python for batched
rollouts), the live engine can test it for you. `oracle_trace.py` drives the
real engine one `ActionBase` at a time and records the true post-state plus the
action's own fields — including the RNG outcomes the engine already resolved
(`AttackAction.Damage`, `ExamineRuinsAction.Reward`), so nothing has to be
deduced by diffing snapshots. `diff_fuzzer.py` then replays that trace through
your port, comparing after **every** action and resyncing on divergence, so one
run yields a per-action-type error rate instead of a single first failure.

```bash
python tools/oracle_trace.py --games 12 --max-turns 25 --out traces/run.jsonl
python tools/diff_fuzzer.py --trace traces/run.jsonl --port /path/to/ml_environment
```

See [docs/engine/differential-fuzzing.md](differential-fuzzing.md).

Traces use **schema 2.3** (older corpora retain 2.2): besides the visible world they record the engine's
internal state (`current_unit_id`, carrier passengers, unit homes/effects, fog
of war, diplomatic relations) and what each command changes itself before its actions run, so a port
never has to infer it. `oracle_trace.py` also records **any tribe line-up on any
map** (`--all-tribes --map-size 30 --map-preset N --difficulty N`) and is about
11× faster than before. See
[`../polysharp/README.md`](../../polysharp/README.md#recording-games-headless).

**C# implementation:** [`polysharp/`](../../polysharp/README.md) includes Native,
the original-engine ML backend, and Core, the independent replay engine.
Core now has **100% recorded parity on 106,943 actions in 23 complete games**
under both per-action resync and closed-loop replay, including three all-tribe
30×30 games. Calibration uses behavioral probes and read-only native diagnostics.
The [acceptance summary](../../reports/parity_summary.json) defines the checked scope:

```bash
dotnet polysharp/src/Polysharp.Cli/bin/Debug/net9.0/polysharp.dll replay \
    traces/tribes/g1_continents_normal.jsonl --report reports/csharp_g1_continents_normal.json
```

---

## Things that will bite you

Each of these fails *silently* — the game keeps running and produces
plausible-looking garbage. All are handled by `Engine.new_match()`; they matter
if you drive the engine yourself. Details and evidence in
[docs/engine/reverse-engineering.md](reverse-engineering.md) §4–5.

- **Player ids are 1-based.** `0` is `NO_PLAYER_ID`, `255` is Nature. A player
  with id 0 has no detectable capital and crashes the bot.
- **At least one player must have `AutoPlay = false`,** or the match
  auto-ends on turn 1 when `GetLivingHumanCount()` hits 0.
- **`ApplyGameTypeDefaults` leaves `GameRules` all-zero** — no win condition at
  all. `GameRules.LoadPreset(mode)` is required.
- **Pending command triggers block every command including `EndTurn`.** Resolve
  them with `CommandTriggerUtils.TryGetTriggerCommand`.
- **Three separate RNG sources** must be pinned for reproducibility, and the
  seeded map generator skips starting-unit placement.
- **Use command trajectories, not `state_hash()`, as episode identity** — the
  serialized state has a small residual non-determinism in a score field.
- **The engine is a process singleton.** Scale out with processes.
- **`CreateAIOpponent` takes a *handicap*, not a difficulty.** Passing 0
  made every bot "Easy" regardless of `difficulty`; `new_match` now converts
  with `GameSettings.HandicapFromDifficulty` (Easy 0, Normal 1, Hard 2,
  Crazy 4). Traces recorded before 2026-09-30 are Easy-bot games.
- **Bot-vs-bot Domination on big maps never ends** — the bots park units on
  their cities and stop expanding around turn 50. Use Perfection (turn limit)
  for complete games.

---

## Scope

This drives locally-created single-player matches against the game's offline
bot, for ML research on a copy of the game you own. It does not touch
Polytopia's servers, multiplayer, accounts, or any purchasable content, and it
redistributes none of the game's binaries or assets — `gamedata/` is extracted
from your own install by the tools here.
