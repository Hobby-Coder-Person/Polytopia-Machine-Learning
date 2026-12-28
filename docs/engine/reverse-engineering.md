# Running The Battle of Polytopia headless — reverse-engineering notes

Target: **Polytopia 2.17.3.16375** (Steam, Windows x64), built with
**Unity 6000.3.17f1**, IL2CPP, `global-metadata.dat` **version 39**.
Internal game version **123**, game-logic database **v28**.

Update, 1 October 2026: [Polysharp.Native](native-api.md) now drives the
same runtime directly from C#, with batched Python ML transport. Its latest
20-game benchmark measures 320 commands/s with legal sets and observations,
versus 98 for Python. [Native acceptance](../../reports/native_acceptance.json)
passes complete-state, all-tribe, legal-set, cloning and transport checks.
Both interop drivers now use **64-bit GC handles**, as required by this Unity 6
runtime. The old Python declarations used 32-bit handles. Legal enumeration
also now includes unlockable research, both forced choices, dynamic unit movement
and range, and neutral roads/bridges. Measurements below describe the original
investigation; the linked reports contain the current measured implementation.

Everything below was derived from the shipped binaries on this machine. All
claims were verified by executing them (see `tools/validate.py`, 24/24 passing).

---

## 1. The headline result

**The whole game-rules engine runs standalone, in-process, with no Unity.**
No window, no graphics device, no `UnityPlayer.dll`, no game loop. A Python
process boots the IL2CPP runtime out of `GameAssembly.dll`, hands it the
game-logic JSON, and drives real matches through the same command objects the
retail client uses.

Measured: **~1,200 commands/sec**, **~0.7 s** for a complete 30–50 turn
2-player match, single-threaded, in Python via `ctypes`.

---

## 2. Why it works: the build's architecture

### 2.1 `GameAssembly.dll` is a self-contained runtime host

```
exports : 371 total, 241 of them il2cpp_*  (full embedding C API)
imports : KERNEL32, USER32, ADVAPI32, ole32, OLEAUT32, SHELL32, WS2_32,
          IPHLPAPI, bcrypt, dbghelp, baselib.dll
```

The critical negative finding: **there is no import of `UnityPlayer.dll`.**
The scripting runtime does not depend on the engine. In a normal launch
`UnityPlayer.dll` calls `il2cpp_init()`; nothing stops us calling it ourselves.

Boot sequence that works (`polyheadless/runtime.py`):

```python
os.add_dll_directory(GAME_DIR)              # so baselib.dll resolves
lib = ctypes.CDLL(GAME_DIR + "/GameAssembly.dll")
lib.il2cpp_set_data_dir(b".../Polytopia_Data/il2cpp_data")
lib.il2cpp_init(b"polyheadless")            # -> 1
domain = lib.il2cpp_domain_get()
lib.il2cpp_thread_attach(domain)
```

This loads **147 assemblies** including all of mscorlib and every
`UnityEngine.*Module`. Unity types exist and are queryable; they simply never
get touched on the game-logic path, so no engine internal call is ever
resolved.

### 2.2 The logic is already a separate assembly

`Polytopia_Data/ScriptingAssemblies.json` lists three first-party assemblies:

| Assembly | Classes | Role |
|---|---:|---|
| `GameLogicAssembly.dll` | 431 | **Pure rules engine.** State, commands, actions, map generation, pathfinding, the bot. |
| `PolytopiaAssembly.dll` | 798+ | Presentation: MonoBehaviours, UI, rendering. |
| `PolytopiaBackendBase.dll` | 274 | Networking, lobbies, SignalR, view models. |

Because the game ships asynchronous multiplayer with server-side validation,
the rules layer had to be engine-free and deterministic already. That design
decision is what makes headless execution practical rather than a hack.

The driving surface is small and clean:

```csharp
class GameState : IBinarySerializable        // the entire match
class ActionManager                          // ExecuteCommand(cmd, out error)
class CommandBase                            // 37 CommandType subclasses
class ActionBase                             // 85 ActionType subclasses
class AI                                     // GetMove(state, player, type)
class MapGenerator                           // Generate / GenerateWithSeed
class GameStateUtils                         // CreateLocalGame, GenerateMap, PerformCommands
class CommandUtils                           // the client's own legal-move enumeration
class CommandTriggerUtils                    // TryGetTriggerCommand
```

Runtime-reflected full API dumps are in `dumps/*.api.txt`; every enum with its
real integer values is in `dumps/enums.json`.

### 2.3 Reflection beats static metadata parsing

`global-metadata.dat` is **version 39**, newer than public Il2CppDumper /
Il2CppInspector releases handle. It turned out not to matter: once the runtime
is up, `il2cpp_image_get_class`, `il2cpp_class_get_methods`,
`il2cpp_class_get_fields`, `il2cpp_field_get_offset` and friends give a
complete, *authoritative* picture — including real field offsets and inflated
generics — with no format guesswork. `System.Enum.GetNames/GetValues` called
through the same path yields exact enum values.

This is the generalisable lesson: **for a live IL2CPP binary, host the runtime
and reflect; only parse metadata statically if you cannot execute.**

---

## 3. Getting the game data out

`PolytopiaDataManager` needs an `IPolytopiaDataProvider`, and the only shipped
implementation is `PolytopiaDataHolder : UnityEngine.ScriptableObject` — an
engine type. But the interface is trivial:

```csharp
interface IPolytopiaDataProvider {
    string LoadAvatarData(int version);
    string LoadGameLogicData(int version);
}
```

Two methods, both returning **a JSON string**, and `GameLogicData.Parse(string)`
is public. So the ScriptableObject can be bypassed entirely — we only need the
JSON, then:

```python
gld = GameLogicData.new(); gld.call("Parse", json_text)
PolytopiaDataManager.sset("currentVersion", gld)
PolytopiaDataManager.sget_obj("gameLogicDatas").call("set_Item", i32(28), gld)
```

The JSON lives in `Polytopia_Data/data.unity3d` as 28 versioned `TextAsset`s
(`GameLogicData1` … `GameLogicData28`). `tools/unitybundle.py` is a
**dependency-free UnityFS reader** (format 8, LZ4HC, with a pure-Python LZ4
block decoder) that decompresses the bundle's 557 blocks to 73 MB, and
`tools/extract_gamedata.py` pulls the TextAssets out by locating the
length-prefixed payloads.

`GameLogicData28` (current): 18 tribes, 59 units, 49 techs, 49 improvements.
`VersionManager.GetGameLogicDataVersionFromGameVersion(123) == 28`.

---

## 4. Traps that silently produce a broken game

These are the findings that cost the most time. Each one fails *quietly* —
the game keeps running and looks plausible.

### 4.1 Player ids are 1-based; `0` means "no player"

```
PlayerState.NO_PLAYER_ID     = 0
PlayerState.NATURE_PLAYER_ID = 255
```

`GameStateUtils.CreateAIOpponent(id, ...)` takes whatever id you pass. Pass
`0` and you get a player whose id is indistinguishable from "unowned" — its
capital reads as `capitalOf == 0` (i.e. *no capital*), `AI.GetMove` throws
`NullReferenceException`, and tile ownership silently collapses. Use ids
`1..N`. Nature is a real third `PlayerState` with id 255 that takes turns.

### 4.2 A match with no human players ends on turn 1

`GameState` issues `EndMatchCommand` as soon as `GetLivingHumanCount()`
reaches 0, and `CreateAIOpponent` sets `AutoPlay = true`. Build an all-bot
match the obvious way and every game ends at turn 0 with a "winner" — which
looks like a working pipeline producing garbage episodes.

At least one player must have `AutoPlay = false`. We still drive that player
ourselves; the flag only controls the liveness check.

### 4.3 `ApplyGameTypeDefaults` does not populate `GameRules`

After `GameSettings.ApplyGameTypeDefaults(gameType, gameMode)`, `settings.rules`
exists but is **all zero**:

```
TurnLimit=0  ScoreLimit=0  WinByCapital=false  WinByExtermination=false
```

That is *no win condition at all* — matches run forever. `GameRules.LoadPreset(mode)`
must be called explicitly:

| Mode | TurnLimit | ScoreLimit | WinByCapital | WinByExtermination |
|---|---:|---:|---|---|
| Perfection (1) | 30 | 0 | false | false |
| Domination (2) | 0 | 0 | false | **true** |
| Glory (3) | 0 | 10000 | false | false |
| Might (4) | 0 | 0 | **true** | **true** |
| Sandbox (6) | 0 | 0 | false | false |

### 4.4 Pending command triggers block *everything*, including EndTurn

When a city levels up or a peace request arrives, `GameState.pendingCommandTriggers`
gets an entry and every subsequent command from that player is rejected with
`"Pending command trigger exists"` — `EndTurnCommand` included. The bot's own
`AI.GetMove` does **not** resolve them (the client UI does), so a naive
AI-vs-AI loop deadlocks on turn 0.

The resolver is `CommandTriggerUtils.TryGetTriggerCommand(state, out command)`.

```
CommandTriggerType: None=0, CityLevelUp=1, PeaceRequest=2
```

### 4.5 `UnitState.Create` leaves `id == 0`

Creating a unit via the 6-arg `UnitState.Create(gameState, playerId, turn,
unitData, coords, home)` does **not** assign a unit id despite receiving the
`GameState`. A zero-id unit makes the bot unable to track it: `AI.GetMove`
returns a `MoveCommand` for it forever, the command succeeds every time, and
the turn never ends. Assign `state.GetNextUnitId()` manually.

---

## 5. Determinism

This mattered enough to chase to the byte level.

### 5.1 Three separate RNG sources have to be pinned

| Source | Problem | Fix |
|---|---|---|
| `GameStateUtils.GenerateMap()` | Creates its own time-seeded `System.Random`; ignores `GameState.Seed` entirely. | Call `MapGenerator.GenerateWithSeed(seed, state, settings, null)` instead. |
| `GameState.randomHash` / `villageNameHash` | `XXHash` objects built **eagerly** from the seeds `CreateLocalGame` picked. `set_Seed()` / `set_VillageNameSeed()` afterwards do *not* rebuild them, so gameplay RNG and city names stay random. | Overwrite the private `randomHash` / `villageNameHash` fields with fresh `new XXHash(seed)`. |
| `GameStateUtils.utilityRng` | Process-wide `System.Random` used for AI names/colours. | Reseed per match. |

Missing the second one is the subtle one: seeds *look* set, the map *looks*
seeded, and runs still diverge — the divergence shows up in the serialized
state as variable-length city-name strings.

### 5.2 `GenerateWithSeed` skips the starting units

The reproducible generator is not equivalent to the one the game uses.
`GameStateUtils.GenerateMap` = `MapGenerator` **plus a post-step that spawns
each player's tribe starting unit** (observable as `CurrentUnitId == 4` vs `2`
before `StartMatchCommand` in a 2-player game).

Use `GenerateWithSeed` and you get a correct, reproducible map where every
player starts with **no units** — a materially different game (no early
exploration, no turn-0 moves). Restored in `Engine.spawn_starting_units()` via
`GameLogicData.GetTribeData(tribe).startingUnit` → `UnitState.Create` → write
the tile's `<unit>k__BackingField`.

### 5.3 What determinism we actually get

With all of the above pinned:

- **Command trajectories are exactly reproducible.** Four runs of the same
  seed produce an identical sequence of 349 commands with an identical
  SHA-256 over their wire encodings.
- **Map generation is exactly reproducible.**
- **The serialized `GameState` is *not* byte-stable.** Across runs a player's
  score flips between two values 5 points apart (e.g. 3435 / 3440), giving 2–3
  distinct state hashes for an otherwise identical trajectory.

The residual is **not** GC timing — forcing `il2cpp_gc_disable()` for the whole
match does not remove it (and costs ~566 MB of heap across five short
matches, so it is not a usable workaround anyway). The signature — an
identical decision sequence resolving to a different tie-break in a score
component — points at iteration order over a hash-based collection inside the
scoring path.

**Practical guidance: use the command trajectory as episode identity, not
`state_hash()`.** For exact replay, store `(seed, command list)` and re-execute;
`CommandBase.ToByteArray/FromByteArray` gives a compact wire format (an
`EndTurnCommand` is 7 bytes).

---

## 6. Save / load

`GameState.Serialize(BinaryWriter, version)` / `Deserialize(BinaryReader, version)`
round-trip correctly. The blob is version-framed — `SerializationHelpers.PeekVersion`
reads `123` from the first int32 — and `GameStateSummary.FromGameStateByteArray`
is the non-generic loader the game itself uses.

Round-trip is stable to **4 bytes**: the Nature player's `color` is `-1` in a
live state and normalised to `0xD2D2D2` on load. It is idempotent from the
first load onward, and turn, players and all scores are preserved. A resumed
state continues playing normally.

**Interop gotcha worth recording:** `MemoryStream` has several one-argument
constructors, so resolving `".ctor"` by name and arity alone picks
`MemoryStream(int capacity)` and reinterprets your `byte[]` pointer as a
capacity. The symptom is a thoroughly misleading
`ArgumentOutOfRangeException: Capacity must be positive.` raised from *inside*
`Deserialize`, which reads as a game-format problem. Always select overloads by
parameter type.

---

## 7. Hosting the runtime from Python: the GC

IL2CPP's collector is conservative over **native thread stacks**. It knows
nothing about the Python heap, so a managed object held only by a Python
object is unreachable and gets collected — producing access violations at
seemingly random points (`OSError: access violation reading 0xFFFFFFFF0000001A`).

Every managed pointer we keep across another managed call is rooted with
`il2cpp_gchandle_new(ptr, 0)` and released in `Obj.__del__`. Objects passed
directly as arguments are safe without this — they are live on the native
stack during the call.

Useful exports for this: `il2cpp_gchandle_new`, `il2cpp_gchandle_get_target`,
`il2cpp_gchandle_free`, `il2cpp_gc_disable/enable`, `il2cpp_gc_get_used_size`.

---

## 8. Legal action enumeration

No single "list all legal moves" entry point exists, but the client's own
enumerators are public on `CommandUtils`:

```csharp
List<TrainCommand> GetTrainableUnits(state, player, tile, includeUnavailable)
List<CommandBase>  GetBuildableImprovements(state, player, tile, includeUnavailable)
List<CommandBase>  GetImprovementAbilities(state, player, tile, includeUnavailable)
List<CommandBase>  GetUnitActions(state, player, tile, includeUnavailable)
List<CommandBase>  GetDiplomacyCommandsForOpponent(state, player, opponentId, inc)
```

These cover building, training, unit abilities and diplomacy but **not
movement or attacks**. Those come from `PathFinder.GetMoveOptions(state, start,
maxCost, unit)` plus range-scanning for enemy-occupied tiles, with every
candidate passed through `CommandBase.IsValid(state, out error)` so the game
itself has the final say.

Cost: ~2–4 ms for 7–60 commands on an 11×11 map, and 100% of enumerated
commands pass `IsValid`.

---

## 9. Performance

Single Python process, `ctypes` interop, no batching:

| Workload | Rate |
|---|---|
| AI-vs-AI commands, 2p | ~1,200–1,290 /sec |
| Complete 2p Perfection match (30 turns) | ~0.47 s |
| AI-vs-AI commands, 4p 16×16 | ~830 /sec |
| RL env agent steps (random policy, bot opponent) | ~244 /sec |
| Complete 30-turn RL episode | ~0.41 s |

12 consecutive 2-player Perfection matches: 7,323 commands in 5.69 s, with a
realistic mix — 3,554 moves, 678 attacks, 485 builds, 434 trains, 90 captures,
11–21 kills per side.

**Pick the game mode deliberately.** Bot-vs-bot **Domination** games frequently
fail to resolve: 10 matches all ran to a 300-turn cap without a winner, and 82%
of commands were `StayCommand` as the bots sat on their territory. Perfection
(turn limit) and Glory (score limit) terminate reliably and are the better
default for episode generation.

The bottleneck is `il2cpp_runtime_invoke` round-trips from Python, not the
game logic. Tile reads already bypass it — field offsets are resolved once and
tiles are read as raw memory. A C/C++ or Cython host, or batching whole turns
behind one managed call, should give a large multiple of this. The engine is a
process singleton (`il2cpp_init` once), so scale out with **processes**, not
threads.

---

## 10. Reproducing the analysis

| Tool | Purpose |
|---|---|
| `tools/pe_exports.py` / `pe_imports.py` | PE export/import tables — establishes the no-UnityPlayer result. |
| `tools/unitybundle.py` | Dependency-free UnityFS reader + pure-Python LZ4 block decoder. |
| `tools/extract_gamedata.py` | Pulls the 28 `GameLogicData` TextAssets out of the bundle. |
| `tools/dump_api.py` | Runtime-reflected C#-like API dump of any assembly. |
| `tools/dump_enums.py` | Exact enum values via `System.Enum` reflection. |
| `tools/static_diff.py` | Snapshots static fields to hunt cross-episode state leaks. |
| `tools/validate.py` | The 24-check correctness suite. |
| `tools/probes/` | The step-by-step investigation scripts, kept as the research trail. |

---

## 11. Scope and caveats

- Verified on this build only (2.17.3.16375 / game version 123). Field offsets
  are resolved by reflection at runtime, so minor updates should survive; a
  Unity or IL2CPP metadata-version change may not.
- The state hash is not a reliable episode identity (§5.3).
- Fog of war is not yet modelled in the observation tensor — the `visible`
  plane is a placeholder. `TileData.explorers` holds per-player exploration and
  is the right source for a partially-observable setup.
- This drives a locally-created single-player match. Nothing here touches
  Polytopia's servers, multiplayer, or any account.
