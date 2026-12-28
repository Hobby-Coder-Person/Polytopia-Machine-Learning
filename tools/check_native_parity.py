"""Build and verify the original-engine C# ML backend. Exit nonzero on any failure."""
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
DLL=ROOT/"polysharp/src/Polysharp.Cli/bin/Release/net9.0/polysharp.dll"


def run(args):
    result=subprocess.run(args,cwd=ROOT,capture_output=True,text=True,encoding="utf-8",errors="replace")
    if result.returncode:
        print(result.stdout,result.stderr)
        raise SystemExit(result.returncode)
    return result.stdout


def main():
    run(["dotnet","build","polysharp/src/Polysharp.Cli/Polysharp.Cli.csproj","-c","Release","--no-restore"])
    results={}
    for command,name in (("native-validate","episodes"),("native-differential","differential")):
        results[name]=json.loads(run(["dotnet",str(DLL),command]))
        (ROOT/f"reports/native_{'validation' if name=='episodes' else 'differential'}.json").write_text(json.dumps(results[name],indent=2))
        print(f"{name}: PASS",flush=True)
    results["neutral_actions"]=json.loads(run(["dotnet",str(DLL),"native-differential","polysharp/tests/fixtures/native_neutral_commands.jsonl"]))
    print("neutral actions: PASS",flush=True)
    # Ordered legal lists, fog/omniscient observations and scores must match the reference binding exactly.
    golden=json.loads(run(["dotnet",str(DLL),"native-golden","reports/native_golden.json"]))
    actual=json.loads((ROOT/"reports/native_golden.json").read_text())
    expected=json.loads((ROOT/"polysharp/tests/fixtures/native_golden_expected.json").read_text())
    mismatches=[i for i,(a,e) in enumerate(zip(actual,expected)) if a!=e]
    results["golden"]=dict(passed=not mismatches and len(actual)==len(expected),cases=len(actual),legal_actions=golden["actions"],
        mismatched_cases=mismatches[:20],scope="Ordered legal lists, observations and scores over fixture and larger-map states; "
        "expected hashes were produced by the binding before the 2026-10-02 performance rewrite.")
    if not results["golden"]["passed"]:
        print(json.dumps(results["golden"],indent=2));raise SystemExit(1)
    print("golden legal/observation hashes: PASS",flush=True)
    results["transport"]=json.loads(run([sys.executable,"tools/validate_polysharp_transport.py"]))
    print("transport: PASS",flush=True)
    report={"target":{"client":"2.17.3.16375","game_version":123,"data_version":28},
        "backend":"C# binding to original installed engine; complete gameplay semantics use original implementation",
        "acceptance_passed":all(result["passed"] for result in results.values()),"results":results,
        "scope":"Binding regression tests, not an exhaustive proof over every state. Independent Core replay acceptance is reported separately."}
    (ROOT/"reports/native_acceptance.json").write_text(json.dumps(report,indent=2))
    return 0 if report["acceptance_passed"] else 1


if __name__=="__main__":raise SystemExit(main())
