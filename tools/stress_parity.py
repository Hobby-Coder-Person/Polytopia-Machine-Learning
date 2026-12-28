"""Stress the independent Core engine against the shipped engine with long, crowded games.

1. Record: N games in parallel, one process each (one IL2CPP runtime per process),
   with every tribe on a 30x30 map, Crazy bots and long horizons, using
   tools/oracle_trace.py (the real engine, played by its own AI).
2. Replay: each trace through Polysharp.Core twice -- resync after every action
   (finds every mismatch) and closed loop (Core continues from its own state).
3. Summarise into reports/stress_parity.json.

  python tools/stress_parity.py record      # hours on 30x30 with 16 tribes
  python tools/stress_parity.py replay      # minutes
  python tools/stress_parity.py all
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
DLL = ROOT / 'polysharp/src/Polysharp.Cli/bin/Release/net9.0/polysharp.dll'
OUT = ROOT / 'traces/stress'
REPORTS = ROOT / 'reports/stress'
# name, mode, map preset, seed, extra recorder flags
GAMES = [
    ('perfection100_continents', 1, 3, 71001, ['--turn-limit', '100', '--max-turns', '105']),
    ('perfection100_archipelago', 1, 4, 71002, ['--turn-limit', '100', '--max-turns', '105']),
    ('domination100_pangea', 2, 6, 71003, ['--max-turns', '100']),
    ('domination100_lakes', 2, 2, 71004, ['--max-turns', '100']),
    ('glory_dryland', 3, 1, 71005, ['--max-turns', '150']),
    ('might100_waterworld', 4, 5, 71006, ['--max-turns', '100']),
    # Every seat flagged human (still AI-played): the match survives player 1's elimination and runs to the cap.
    ('long_perfection_continents', 1, 3, 72001, ['--turn-limit', '120', '--max-turns', '120', '--human-players', '16']),
    ('long_domination_pangea', 2, 6, 72002, ['--max-turns', '120', '--human-players', '16']),
    ('long_glory_archipelago', 3, 4, 72003, ['--score-limit', '100000', '--max-turns', '120', '--human-players', '16']),
    ('long_might_lakes', 4, 2, 72004, ['--max-turns', '120', '--human-players', '16']),
]


def record(games, extra_flags=()):
    OUT.mkdir(parents=True, exist_ok=True)

    def one(spec):
        name, mode, preset, seed, extra = spec
        trace, log = OUT / f'{name}.jsonl', OUT / f'{name}.log'
        started = time.time()
        with log.open('w', encoding='utf-8') as out:
            code = subprocess.call([sys.executable, '-u', str(ROOT / 'tools/oracle_trace.py'), '--games', '1',
                                    '--seed', str(seed), '--all-tribes', '--map-size', '30', '--game-mode', str(mode),
                                    '--map-preset', str(preset), '--difficulty', '3', '--out', str(trace), *extra, *extra_flags],
                                   cwd=ROOT, stdout=out, stderr=subprocess.STDOUT)
        return dict(name=name, code=code, minutes=round((time.time() - started) / 60, 1))

    with ThreadPoolExecutor(len(games)) as pool:
        for result in pool.map(one, games):
            print(json.dumps(result), flush=True)


def replay(games, summary_path='reports/stress_parity.json'):
    REPORTS.mkdir(parents=True, exist_ok=True)
    runs = []
    for name, *_ in games:
        trace = OUT / f'{name}.jsonl'
        if not trace.exists():
            continue
        end = json.loads(trace.read_bytes().rstrip().rsplit(b'\n', 1)[-1])
        for mode, flags in (('resync', []), ('closed_loop', ['--no-resync'])):
            report = REPORTS / f'{name}_{mode}.json'
            started = time.time()
            subprocess.run(['dotnet', str(DLL), 'replay', str(trace), '--report', str(report), *flags],
                           cwd=ROOT, capture_output=True, text=True)
            data = json.loads(report.read_text()) if report.exists() else {}
            runs.append(dict(trace=trace.relative_to(ROOT).as_posix(), mode=mode, end=end,
                             actions=data.get('actions'), ok=data.get('ok'), diverged=data.get('diverged'),
                             exec_errors=data.get('exec_errors'), parity_rate=data.get('parity_rate'),
                             first_divergence=data.get('first_divergence'),
                             seconds=round(time.time() - started, 1), report=report.relative_to(ROOT).as_posix()))
            print(json.dumps({k: runs[-1][k] for k in ('trace', 'mode', 'actions', 'diverged', 'exec_errors',
                                                        'parity_rate', 'seconds')}), flush=True)
    # Group the distinct failures (resync mode isolates each one) by action type and difference kind.
    causes = {}
    for run in runs:
        if run['mode'] != 'resync':
            continue
        data = json.loads((ROOT / run['report']).read_text())
        for action, stats in data.get('by_type', {}).items():
            if not isinstance(stats, dict) or not (stats.get('diverged') or stats.get('exec_errors')):
                continue
            for kind, count in stats.get('diff_kinds', {}).items():
                entry = causes.setdefault(f'{action} / {kind}', dict(count=0, traces=set(), examples=[]))
                entry['count'] += count
                entry['traces'].add(Path(run['trace']).stem)
                entry['examples'] += [e for e in stats.get('examples', []) if e.startswith(kind)][:2]
    causes = {k: dict(v, traces=sorted(v['traces']), examples=v['examples'][:4])
              for k, v in sorted(causes.items(), key=lambda item: -item[1]['count'])}
    summary = dict(target=dict(client='2.17.3.16375', rules=123, data=28), runs=runs, causes=causes,
                   actions=sum(r['actions'] or 0 for r in runs if r['mode'] == 'resync'),
                   passed=bool(runs) and all(r['diverged'] == 0 and r['exec_errors'] == 0 for r in runs),
                   scope='Action-level replay of the shipped engine\'s own AI games (16 tribes, 30x30, Crazy) '
                         'through the independent Core; compares the recorded fields after every action.')
    (ROOT / summary_path).write_text(json.dumps(summary, indent=2))
    print(json.dumps({k: summary[k] for k in ('actions', 'passed')}))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('stage', choices=('record', 'replay', 'all'))
    ap.add_argument('--only', help='comma list of game names')
    ap.add_argument('--traces', help='trace folder (default traces/stress)')
    ap.add_argument('--reports', help='per-run report folder (default reports/stress)')
    ap.add_argument('--summary', default='reports/stress_parity.json', help='summary file')
    ap.add_argument('--directions', action=argparse.BooleanOptionalAction, default=True,
                    help='record unit facing (oracle_trace.py --directions; default on)')
    a = ap.parse_args()
    global OUT, REPORTS
    if a.traces:
        OUT = (ROOT / a.traces).resolve()
    if a.reports:
        REPORTS = (ROOT / a.reports).resolve()
    games = [g for g in GAMES if not a.only or g[0] in a.only.split(',')]
    if a.stage in ('record', 'all'):
        record(games, ['--directions'] if a.directions else [])
    if a.stage in ('replay', 'all'):
        replay(games, a.summary)


if __name__ == '__main__':
    main()
