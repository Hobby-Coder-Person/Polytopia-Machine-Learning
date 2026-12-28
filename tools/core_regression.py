"""Every Core regression check in one command: run it after any change to Polysharp.Core.

1. Rule tests (Polysharp.Tests: recorded engine answers).
2. Acceptance corpus: the recorded games, strict replay in resync and closed loop.
3. Forward simulator: the 11 captured fixture corpora, closed loop.
4. Stress traces: the ten long 16-tribe games, resync and closed loop (where the traces exist).

Uses the build named by POLYSHARP_DLL (default: the Release build); the rule tests
are built into a temporary folder so a run holding the Release build is not disturbed.

  python tools/core_regression.py [--skip-stress] [--workers 12]
"""
import pathlib as _pathlib, sys as _sys
REPO = _pathlib.Path(__file__).resolve().parents[1]   # repository root
_sys.path.insert(0, str(REPO))
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

DLL = Path(os.environ.get('POLYSHARP_DLL') or REPO / 'polysharp/src/Polysharp.Cli/bin/Release/net9.0/polysharp.dll')
ACCEPTANCE = ['traces/tribes/g1_continents_normal.jsonl', 'traces/tribes/g2_archipelago_crazy_v23.jsonl',
              'traces/tribes/g3_pangea_crazy_v23.jsonl', 'traces/full_v22.jsonl', 'traces/holdout_v22.jsonl']
FORWARD = ['commands', 'episodes', 'full_episodes', 'holdout_episodes', 'perfection_episodes', 'domination_episodes',
           'glory_episodes', 'might_episodes', 'combat', 'elimination', 'disband']


def run(args, timeout=7200):
    return subprocess.run(args, cwd=REPO, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--skip-stress', action='store_true')
    ap.add_argument('--workers', type=int, default=12)
    a = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix='core_regression_'))
    started, failures = time.time(), []

    tests = tmp / 'tests'
    build = run(['dotnet', 'build', 'polysharp/src/Polysharp.Tests', '-c', 'Release', '-o', str(tests)])
    rules = run(['dotnet', str(tests / 'Polysharp.Tests.dll')]) if build.returncode == 0 else build
    line = (rules.stdout.strip().splitlines() or ['(no output)'])[-1]
    print('rule tests:', line)
    if rules.returncode != 0 or not line.startswith('PASS'):
        failures.append('rule tests')

    jobs = []
    for trace in ACCEPTANCE:
        for mode in ('resync', 'closed'):
            jobs.append(('acceptance', trace, mode))
    for corpus in FORWARD:
        jobs.append(('forward', corpus, 'closed'))
    if not a.skip_stress:
        for trace in sorted((REPO / 'traces/stress').glob('*.jsonl')):
            for mode in ('resync', 'closed'):
                jobs.append(('stress', trace.relative_to(REPO).as_posix(), mode))

    def one(job):
        kind, item, mode = job
        report = tmp / f"{kind}_{Path(item).stem}_{mode}.json"
        if kind == 'forward':
            run(['dotnet', str(DLL), 'forward-validate', f'polysharp/tests/fixtures/forward_{item}.jsonl', str(report),
                 '--closed-loop', '--checkpoint-every', '32'])
            if not report.is_file():
                return job, None, 'no report'
            d = json.loads(report.read_text(encoding='utf-8'))
            return job, f"{d['exact']}/{d['cases']}", None if d['acceptance_passed'] else 'not exact'
        args = ['dotnet', str(DLL), 'replay', item, '--report', str(report)] + (['--no-resync'] if mode == 'closed' else [])
        if kind == 'acceptance':
            args.append('--strict')
        run(args)
        if not report.is_file():
            return job, None, 'no report'
        d = json.loads(report.read_text(encoding='utf-8'))
        bad = d['diverged'] + d['exec_errors']
        return job, f"{d['actions']} actions, {d['diverged']} diverged, {d['exec_errors']} exec errors", bad

    with ThreadPoolExecutor(a.workers) as pool:
        results = list(pool.map(one, jobs))
    for (kind, item, mode), text, bad in results:
        if bad:
            failures.append(f'{kind} {Path(item).stem} {mode}')
        print(f'{kind:<10} {Path(item).stem:<36} {mode:<7} {text}')
    print(f"{'PASS' if not failures else 'FAIL: ' + ', '.join(failures)} ({time.time() - started:.0f}s)")
    _sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
