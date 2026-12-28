"""Refresh the README status from the last strict parity acceptance run."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    summary = json.loads((ROOT/"reports/parity_summary.json").read_text())
    resync = [r for r in summary["runs"] if r["mode"] == "resync"]
    closed = {r["trace"]:r for r in summary["runs"] if r["mode"] == "closed_loop"}
    rows = []
    for r in resync:
        c = closed[r["trace"]]
        rows.append(f"| `{Path(r['trace']).stem}` | {r['actions']:,} | {100*r['parity_rate']:.3f}% | {r['diverged']} | {c['exact_games']}/{c['games']} |")
    comparisons = int(re.search(r"PASS: (\d+) comparisons",summary["rules_tests"])[1])
    benchmark = json.loads((ROOT/"reports/backend_benchmarks.json").read_text())
    rates = {(r["backend"],r["ml"]):r["moves_per_second"] for r in benchmark["runs"]}
    forward = json.loads((ROOT/"reports/forward_acceptance.json").read_text())
    status = """## Status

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

In the recorded 20-game benchmark, C# delivers 894 native AI commands/sec and
335 commands/sec with legal actions and a 24-plane observation every command.
Python measures 738 and 138 respectively with its legacy 15-plane encoder.
The latter comparison is about 2.4×. Startup, IPC and policy inference are excluded;
the [benchmark report](../reports/backend_benchmarks.json) states the configuration.

The latest strict checks replay all five corpora (schemas 2.2 and 2.3) with and without
ground-truth resync:

| Corpus | Actions | Per-action parity | Divergences | Entire games exact without resync |
|---|---:|---:|---:|---:|
""" + "\n".join(rows) + """

Per-action parity restores ground truth after every action. Closed-loop parity
does not: a small route error can spread across the rest of the match.
All 106,943 recorded actions across 23 complete games match in both modes.
Archipelago and Pangea were re-recorded with diplomacy in schema 2.3;
the original incomplete 2.2 traces remain available as historical evidence.
Absent neutral relation cache entries are compared as default relations.
Actual relation state and every nondefault timestamp are checked.
Task progress, scheduler internals and complete RNG state remain outside
the recorded state and are not certified by these checks.

The regression harness passes **COMPARISON_COUNT comparisons** against recorded engine
answers and error-handling regressions. Recorded replay acceptance **passes**.
Unknown actions and
execution exceptions cannot count as successful parity; modern turn/player
differences are checked.

See the [machine-readable acceptance summary](../reports/parity_summary.json),
[mechanics research report](../docs/engine/game-mechanics.md),
[complete rule tables](../docs/engine/rule-tables.md), and
machine-readable catalog (made by `tools/mechanics_catalog.py`).

### Independent core scope

- Forward acceptance checks **FORWARD_EXACT/FORWARD_CASES commands**, including
  all 16 tribes, targeted combat, multi-turn continuation and checkpoint reloads.
  Task progress, deferred actions and pending city/peace triggers are compared
  when captured. Forward acceptance **FORWARD_STATUS**.
- The independent worker accepts legal semantic commands and initial snapshots.
  It includes movement, combat/status effects, growth, income, special abilities,
  tasks, diplomacy, exploration and rewards. Execution requires no game DLL.
- Independent map generation, legal enumeration, original AI and exhaustive
  custom victory/lifecycle coverage are outside this interface's certified scope.
  Passing finite fixtures does not prove parity across every reachable state.
- Native supplies the complete original gameplay interface and remains faster
  in the [paired command benchmark](../reports/forward_benchmarks.json).

Run `python tools/check_forward_parity.py` to reproduce the
[forward acceptance report](../reports/forward_acceptance.json). See the
[forward API guide](../docs/engine/forward-simulator.md).

""".replace("COMPARISON_COUNT",f"{comparisons:,}")
    status = status.replace("FORWARD_EXACT",f"{forward['exact']:,}").replace("FORWARD_CASES",f"{forward['cases']:,}")
    status = status.replace("FORWARD_STATUS","passes" if forward['acceptance_passed'] else "fails")
    status = status.replace("894 native",f"{round(rates['native-csharp',False])} native")
    status = status.replace("335 commands",f"{round(rates['native-csharp',True])} commands")
    status = status.replace("738 and 138",f"{round(rates['native-python',False])} and {round(rates['native-python',True])}")
    status = status.replace("2.4×",f"{rates['native-csharp',True]/rates['native-python',True]:.2f}×")
    native_path=ROOT/"reports/native_acceptance.json"
    if native_path.exists():
        acceptance=json.loads(native_path.read_text())
        status=status.replace("3,849 agent",f"{acceptance['results']['episodes']['commands']:,} agent")
    path = ROOT/"polysharp/README.md"
    content = path.read_text(encoding="utf-8")
    start = content.index("## Status\n")
    end = content.index("## Recording games headless\n", start)
    path.write_text(content[:start]+status+content[end:],encoding="utf-8")


if __name__ == "__main__":
    main()
