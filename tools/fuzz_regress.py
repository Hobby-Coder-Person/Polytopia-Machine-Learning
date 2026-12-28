"""Replay the kept failing games of fuzzing campaigns with the current Core build: the fix-and-check loop.

Every failing game a campaign kept (logs/parity_fuzz/<run>/failures/<game>/<game>.jsonl)
is replayed in resync (with the forward simulator checked on every command, for traces
with hidden records) and closed loop, in parallel. Prints totals and the remaining
divergence signatures, and saves them to logs/parity_fuzz/regress_latest.json.

  python tools/fuzz_regress.py [RUN_ID ...] [--workers 12] [--closed]
"""
import pathlib as _pathlib, sys as _sys
REPO = _pathlib.Path(__file__).resolve().parents[1]   # repository root
_sys.path.insert(0, str(REPO))
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import tempfile
import time
from pathlib import Path

_sys.path.insert(0, str(Path(__file__).resolve().parent))
from parity_fuzz import RUNS, exec_errors, replay, signatures  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('runs', nargs='*')
    ap.add_argument('--workers', type=int, default=12)
    ap.add_argument('--closed', action='store_true', help='also replay in closed loop')
    a = ap.parse_args()
    runs = a.runs or sorted(p.name for p in RUNS.iterdir() if p.is_dir())
    traces = [t for r in runs for t in sorted((RUNS / r / 'failures').glob('*/*.jsonl')) if t.stem == t.parent.name]
    tmp = Path(tempfile.mkdtemp(prefix='fuzz_regress_'))
    started = time.time()

    def one(trace):
        name = f'{trace.parent.parent.parent.name}_{trace.stem}'
        res = replay(trace, tmp / f'{name}_resync.json', tmp / f'{name}_div.jsonl')
        closed = replay(trace, tmp / f'{name}_closed.json', resync=False) if a.closed else {}
        found = signatures(tmp / f'{name}_div.jsonl')
        sig = Counter({k: v['count'] for k, v in found.items()})
        sig.update(exec_errors(tmp / f'{name}_resync.json'))
        examples = {k: dict(game=name, **v['example']) for k, v in found.items()}
        return name, res, closed, sig, examples

    with ThreadPoolExecutor(a.workers) as pool:
        results = list(pool.map(one, traces))
    total, examples = Counter(), {}
    rows = {}
    for name, res, closed, sig, found in results:
        total.update(sig)
        for k, v in found.items():
            examples.setdefault(k, v)
        rows[name] = dict(actions=res.get('actions', 0), diverged=res.get('diverged', 0), exec_errors=res.get('exec_errors', 0),
                          forward_commands=res.get('forward_commands', 0),
                          forward_diverged=res.get('forward_diverged', 0) + res.get('forward_errors', 0),
                          closed=closed.get('diverged'), error=res.get('error'))
    actions = sum(r['actions'] for r in rows.values())
    bad = sum(r['diverged'] + r['exec_errors'] for r in rows.values())
    commands = sum(r['forward_commands'] for r in rows.values())
    forward_bad = sum(r['forward_diverged'] for r in rows.values())
    clean = sum(1 for r in rows.values() if not r['diverged'] and not r['exec_errors'] and not r['forward_diverged'] and not r['error'])
    print(f'{len(rows)} games, {actions:,} actions: {bad} resync findings'
          + (f'; forward {commands:,} commands, {forward_bad} diverged' if commands else '')
          + f'; {clean} games clean'
          + (f"; closed-loop drift {sum(r['closed'] or 0 for r in rows.values())}" if a.closed else '')
          + f' ({time.time() - started:.0f}s)')
    for key, count in total.most_common():
        e = examples.get(key)
        print(f'{count:>7}  {key}' + (f"   e.g. {e['game']} seq {e['seq']}: {'; '.join(map(str, e['diffs']))[:160]}" if e else ''))
    for name, r in rows.items():
        if r['error']:
            print('replay error:', name, r['error'][-300:])
    (RUNS / 'regress_latest.json').write_text(json.dumps(dict(games=rows, signatures=dict(total.most_common()), examples=examples), indent=1))


if __name__ == '__main__':
    main()
