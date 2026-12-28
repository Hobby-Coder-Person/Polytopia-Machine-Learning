# tools/

Command-line scripts, grouped by purpose. Run them from the project root
(`python tools/<script>.py --help`). They stay in one flat folder because
other scripts and the docs refer to them by these paths.

## Measuring models

| Script | What it does |
|---|---|
| `strength_eval.py` | Several models on the same seeded games against the built-in bot, plain and with turn search (`--k`, `--personas`, `--strategic`); 1v1 or against several bots (`--bots 3 --size 14`) |
| `range_eval.py` | Models over the whole grid of map sizes, player counts and modes ([range and strength](../docs/research/strength.md)); `--players 14` plays it in parallel |
| `profile_play.py` | How a model plays: score, endings, results by tribe, army make-up (unit-type shares); optional strategy code |
| `capacity_probe.py` | Is the network too small? Trains several shapes from scratch on the same AI moves and compares held-out fit |
| `benchmark_selfplay.py`, `benchmark_backends.py`, `benchmark_vec_env.py` | Self-play, engine and environment throughput |

## Training helpers

| Script | What it does |
|---|---|
| `league_manager.py` | Feeds each league run's anchors to the other runs as opponents |
| `ensemble.py`, `distill_ensemble.py` | Join models into one that votes on every move; teach a single network to play like it |
| `fit_critic.py` | Gives a model a critic that predicts the result, holding its play still; reports held-out error before and after |
| `widen.py` | Grows a model's width by distillation into a fresh, wider network (GPU host) |
| `import_assets.py` | Copies the official game art the studio's Watch view uses into `dashboard/web/assets/` |

## Publishing

| Script | What it does |
|---|---|
| `check_release.py` | Looks for personal details, game files and broken links in everything git would publish; CI runs it |
| `package_release.py` | Builds the release download with the compiled engine driver; run by CI when a version tag is pushed |

## The engine and game data

| Script | What it does |
|---|---|
| `unitybundle.py`, `extract_gamedata.py` | Read the game's Unity bundle and extract `gamedata/GameLogicData*.json` |
| `dump_api.py`, `dump_enums.py`, `pe_exports.py`, `pe_imports.py` | Dump the game assembly's API, enums, and DLL exports/imports into `dumps/` |
| `mechanics_catalog.py` | Rule-table inventory from the extracted game data |
| `static_diff.py` | Finds static state leaking between episodes |
| `validate.py`, `validate_oracle.py` | Correctness suites for the headless engine and its oracle |
| `oracle_trace.py` | Records action-level ground-truth traces from the real engine, played by its AI or by random legal commands (`--policy`); `--hidden` adds the tasks, messages, action stack and triggers the forward check needs |
| `selfplay.py`, `env_demo.py` | AI-vs-AI throughput; random-policy rollouts |

## Parity of the C# engines (Polysharp)

| Script | What it does |
|---|---|
| `check_native_parity.py` | Builds and verifies the Native ML backend (exit code ≠ 0 on failure) |
| `check_polysharp_parity.py`, `update_polysharp_status.py` | Oracle regression checks and strict replay acceptance; README status refresh |
| `check_forward_parity.py`, `validate_forward_transport.py`, `validate_polysharp_transport.py` | Core forward simulator and transport checks |
| `stress_parity.py` | Long, crowded 16-tribe games: Core against the real engine |
| `parity_fuzz.py`, `fuzz_regress.py` | Random-play parity campaigns at scale (`run`, `status`), checking replay and the forward simulator; replay of every kept failing game with the current build ([parity fuzzing](../docs/engine/parity-fuzzing.md)) |
| `forward_cases.py` | Example forward-simulator divergences from a campaign, with the actions each side generated |
| `core_regression.py` | Every Core check in one command: rule tests, acceptance corpus, forward corpora, stress games; run it after any change to Polysharp.Core |
| `trace_context.py`, `trace_actions.py` | Read a trace: the state around one record; what the engine changed for one action type |
| `capture_*.py` | Record fixtures from the real engine for the C# tests (into `polysharp/tests/fixtures/`) |
| `inspect_*.py`, `find_json.py` | Look inside fixtures and failing cases |
| `diff_fuzzer.py`, `calibrate_csharp.py` | Per-action differential testing of a port; transition extraction |

## Decompiled engine code (`decompile/`)

| Script | What it does |
|---|---|
| `decompile/run.py` | Decompiles the game's logic into `decompiled/` (local, never committed): Cpp2IL, `Il2CppIndex`, `resolve_metadata.py`, Ghidra headless, `organize.py` ([decompiled game logic](../docs/engine/decompiling.md)) |
| `decompile/lookup.py` | Prints a method's decompiled body (`Class.Method`, `"MoveAction.Execute*"`), the engine side of a Core function (`--core`), the Core-to-engine map (`--list`) and checks it (`--check`) |
| `decompile/core_map.json` | Which engine methods each Polysharp.Core function ports |

## Investigation scripts

- `probes/` (53 scripts) — one question each, asked of the real engine during parity work.
  `probe_route_case.py` (water routes) and `probe_pathfinder.py` are the reusable ones.
- `calib/` (12 scripts) — calibration searches for Polysharp (A*, routes).

Their outputs, and old reports from the parity investigation, are in
`reports/archive/2026-10_parity_investigation/`.
