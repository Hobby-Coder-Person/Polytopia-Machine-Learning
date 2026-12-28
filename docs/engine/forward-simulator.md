# Independent Polysharp forward simulator

`Polysharp.Core.Forward.ForwardSimulator` expands a semantic command and runs
its consequences in independently written C#. Execution uses the extracted
rules database and current state. It does not load `GameAssembly.dll`, call the
original engine, or read expected outcomes from fixtures.

The target is Steam **2.17.3.16375 / rules 123 / data 28**. This is a forward
model for supplied legal commands. Use the native backend for map generation,
legal command enumeration, original AI and complete original-engine gameplay.

## Build and validation

```powershell
dotnet build polysharp/src/Polysharp.Cli/Polysharp.Cli.csproj -c Release --no-restore
python tools/check_forward_parity.py
```

The validator compares transitions with separately captured original-engine
states. Multi-command episodes continue from the simulator's own state without
resynchronizing it. Every 32 commands, they serialize and reload that state
before continuing. Isolated command and combat fixtures start from their own
captured inputs. Reports include fixture hashes for reproducibility.

See [acceptance results](../../reports/forward_acceptance.json),
[original capture tooling](../../tools/capture_forward_episodes.py), and
[combat capture exclusions](../../reports/forward_combat_capture.json).
Passing recorded cases establishes parity for those inputs and compared fields;
it does not prove equality over every reachable game state.

The suite includes **44,159 command transitions**. Targeted elimination cases
cover all six modes, all three death settings, last-city capture and last-unit
combat. Disband fixtures cover 57 unit types, with passengers on carriers.

## Python branching API

```python
import json
from polysharp.forward_client import ForwardWorker

# A captured input contains the original state and a semantic legal command.
with open("polysharp/tests/fixtures/forward_commands.jsonl") as stream:
    fixture = json.loads(next(stream))

with ForwardWorker() as worker:
    worker.reset(fixture["before"])
    checkpoint = worker.save()
    worker.clone(destination=1)
    result = worker.step(fixture["command"], env=1)
    worker.load(checkpoint, env=2)
    # Independent branches have separate state, including deferred actions.
```

`reset(snapshot)`, `step(command)`, `clone(destination)`, `save()`,
`load(checkpoint)`, `observe()` and `batch(requests)` support multiple environment
IDs. Commands are dictionaries produced by `Oracle.command_dict`, using fields
such as `action_type`, `PlayerId`, `Coordinates`, `Origin`, `Target`, `UnitId`,
`From`, `To` and `Type_Native`. They are distinct from the native backend's
encoded command bytes. A step returns counters, player summaries and generated
action names. `observe()` returns the full checkpoint and a summary.

The worker commits a step only after execution completes, so an exception leaves
the selected environment unchanged. It rejects unsupported commands and the
wrong active player, but does **not** provide full native legality validation.
The caller must supply legal commands. Batches execute sequentially; a failed
request does not undo earlier requests in the same batch.

Checkpoints use `polysharp-forward-v1` and preserve tiles, units/passengers,
players/diplomacy/tasks, input seeds, game settings, deferred action stacks and
city/peace triggers. They contain privileged full state and are not fog-masked
policy observations. Native binary saves and forward JSON checkpoints are
different formats.

## Direct C# use

```csharp
var data = GameLogicData.Load("gamedata/GameLogicData28.json");
var state = TraceStateIO.LoadSnapshot(snapshot, data);
var branch = state.Clone();
var simulator = new ForwardSimulator();
var actions = simulator.Execute(branch, GameCommand.FromJson(command));
var checkpoint = ForwardStateIO.Save(branch);
var restored = ForwardStateIO.Load(checkpoint, data);
```

`Execute` mutates its supplied state. Clone first when the input must survive a
failed transition. A simulator instance maintains its execution buffer and
should belong to one search worker; separate instances and state branches can
be used on separate threads.

Implemented descendants include movement/boarding, combat and retaliation,
status effects, explosions, conversion, cloaks and daggers, centipede chains,
dragons, ice/flood/algae, terrain/resource improvements, population and city
rewards, trade connections, income, research, diplomacy, ruin RNG, exploration,
tasks and turn scheduling. Coverage includes all 16 tribes in captured games
and targeted modern unit matchups.

Historical files named `forward_perfection_episodes` and
`forward_domination_episodes` had mismatched setup modes and remain named for
traceability. Their filenames do not establish mode coverage. New Glory and
Might captures use corrected native mode settings. Synthetic combat capture
excluded 228 native-invalid commands and 45 original-engine exceptions; those
are recorded and do not count as successful comparisons.

Independent map generation, legal-action enumeration, AI and exhaustive custom
victory/lifecycle coverage remain outside this interface's certified scope.
The [native ML backend](native-api.md) supplies the original engine's
complete semantics and remains the default for training.

## Throughput

```powershell
dotnet polysharp/src/Polysharp.Cli/bin/Release/net9.0/polysharp.dll forward-benchmark
```

[Paired command timings](../../reports/forward_benchmarks.json) compare the same
573 captured scenarios in both engines. They include command expansion and
mutation and exclude loading, JSON, AI, legal enumeration, observations and IPC.
Core's initial clone cost is reported separately. They are different from the
[end-to-end native ML workload](../../reports/backend_benchmarks.json).

The original native backend is faster in the recorded paired workload. Keep it
as the default under the throughput preference; use Core for independent state
inspection, branching and experiments with altered rules.
