"""Build and compare independent transitions against captured original-engine states.

No native library is used during validation. A pass certifies the recorded
commands and compared fields, not every reachable state or independent legality.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
DLL = ROOT / "polysharp/src/Polysharp.Cli/bin/Release/net9.0/polysharp.dll"
CORPORA = ["commands", "episodes", "full_episodes", "holdout_episodes",
           "perfection_episodes", "domination_episodes", "glory_episodes",
           "might_episodes", "combat", "elimination", "disband"]


def run(args):
    result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True,
                            encoding="utf-8", errors="replace")
    if result.returncode not in (0, 2):
        print(result.stdout, result.stderr)
        raise SystemExit(result.returncode)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-build", action="store_true")
    parser.add_argument("--corpora", nargs="+", default=CORPORA, choices=CORPORA)
    args = parser.parse_args()
    if not args.skip_build:
        result = run(["dotnet", "build", "polysharp/src/Polysharp.Cli/Polysharp.Cli.csproj",
                      "-c", "Release", "--no-restore"])
        if result.returncode:
            print(result.stdout, result.stderr)
            return 1
    directory = ROOT / "reports/forward"
    directory.mkdir(exist_ok=True)
    results = []
    for corpus in args.corpora:
        fixture = ROOT / f"polysharp/tests/fixtures/forward_{corpus}.jsonl"
        report = directory / f"{corpus}.json"
        result = run(["dotnet", str(DLL), "forward-validate", str(fixture), str(report),
                      "--closed-loop", "--checkpoint-every", "32"])
        if not report.exists():
            print(result.stdout, result.stderr)
            return 1
        data = json.loads(report.read_text())
        # Stream hashing avoids loading multi-gigabyte corpora into memory.
        with fixture.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        results.append({"fixture": fixture.relative_to(ROOT).as_posix(),
                        "sha256": digest, "report": report.relative_to(ROOT).as_posix(),
                        "cases": data["cases"], "exact": data["exact"],
                        "skipped": data["skipped"], "passed": data["acceptance_passed"],
                        "command_counts": data["counts"]})
        print(f"{corpus}: {data['exact']}/{data['cases']} exact", flush=True)
    transport = run([sys.executable, "tools/validate_forward_transport.py"])
    print(transport.stdout.strip(), flush=True)
    summary = {"target": {"client": "2.17.3.16375", "rules": 123, "data": 28},
               "acceptance_passed": all(r["passed"] for r in results) and transport.returncode == 0,
               "cases": sum(r["cases"] for r in results),
               "exact": sum(r["exact"] for r in results), "runs": results,
               "transport": json.loads(transport.stdout) if transport.returncode == 0 else transport.stderr,
               "scope": "Independent semantic-command expansion and compared captured state; closed-loop continuation and checkpoint reload every 32 commands. Isolated fixtures reset before each command. No native DLL is invoked by this validation. Map generation, legal enumeration, AI, uncaptured fields and all reachable states are not certified.",
               "capture_notes": ["Historical perfection_episodes used mode None; domination_episodes had a Perfection base setting. Their labels do not establish mode coverage.",
                                 "Combat fixtures are synthetic native-valid transitions; 45 native exceptions and 228 invalid commands were excluded and recorded in forward_combat_capture.json."]}
    (ROOT / "reports/forward_acceptance.json").write_text(json.dumps(summary, indent=2))
    return 0 if summary["acceptance_passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
