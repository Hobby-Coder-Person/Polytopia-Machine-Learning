"""Run oracle regression checks and strict replay acceptance in both modes.

Exit 0 means every check passes; exit 2 means recorded parity is incomplete;
exit 1 means the harness/build failed. A passing replay still proves only the
recorded state fields and resolved action stream, not a forward simulator.
"""
import argparse
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = ["traces/tribes/g1_continents_normal.jsonl", "traces/tribes/g2_archipelago_crazy_v23.jsonl",
            "traces/tribes/g3_pangea_crazy_v23.jsonl", "traces/full_v22.jsonl", "traces/holdout_v22.jsonl"]


def command(args):
    return subprocess.run(args, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("traces", nargs="*", default=DEFAULTS)
    ap.add_argument("--out", default="reports/parity_summary.json")
    a = ap.parse_args()
    for project in ("Polysharp.Cli", "Polysharp.Tests"):
        build = command(["dotnet", "build", f"polysharp/src/{project}/{project}.csproj", "-c", "Release", "--no-restore"])
        if build.returncode:
            print(build.stdout, build.stderr)
            return 1
    tests = command(["dotnet", "polysharp/src/Polysharp.Tests/bin/Release/net9.0/Polysharp.Tests.dll"])
    print(tests.stdout.strip(), flush=True)
    if tests.returncode:
        print(tests.stderr)
        return 1
    directory = ROOT / "reports/parity"
    directory.mkdir(exist_ok=True)
    summary = {"target": {"game_version":123,"data_version":28}, "rules_tests":tests.stdout.strip(),
               "scope":"Recorded action/state parity only. Forward command expansion, map generation, legal actions and unrecorded fields are not certified. Schema 2.3 includes diplomacy; absent neutral relation cache entries are equivalent to default relations.",
               "runs":[], "acceptance_passed":True}
    for trace in a.traces:
        path = ROOT / trace
        with path.open(encoding="utf-8") as f:
            header = json.loads(next(f))
        for resync in (True,False):
            mode = "resync" if resync else "closed_loop"
            report = directory / f"{path.stem}_{mode}.json"
            args = ["dotnet","polysharp/src/Polysharp.Cli/bin/Release/net9.0/polysharp.dll","replay",str(path),"--report",str(report),"--strict"]
            if not resync:
                args.append("--no-resync")
            result = command(args)
            if not report.exists() or result.returncode not in (0,2):
                print(result.stdout,result.stderr)
                return 1
            r = json.loads(report.read_text(encoding="utf-8"))
            passed = r["actions"] > 0 and r["ok"] == r["actions"]
            run = {"trace":trace,"mode":mode,"report":report.relative_to(ROOT).as_posix(),
                   "schema":header.get("schema",1),"game_version":header.get("game_version"),
                   "actions":r["actions"],"ok":r["ok"],"diverged":r["diverged"],
                   "unchecked_only":r["unchecked_only"],"exec_errors":r["exec_errors"],
                   "parity_rate":r["parity_rate"],"passed":passed,
                   "exact_games":sum(str(g) not in r["first_divergence"] for g in r["actions_per_game"]),
                   "games":len(r["actions_per_game"])}
            summary["runs"].append(run)
            summary["acceptance_passed"] &= passed
            print(f"{path.stem} {mode}: {r['ok']}/{r['actions']} exact actions; {run['exact_games']}/{run['games']} exact games", flush=True)
    output = ROOT / a.out
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(summary,indent=2),encoding="utf-8")
    return 0 if summary["acceptance_passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
