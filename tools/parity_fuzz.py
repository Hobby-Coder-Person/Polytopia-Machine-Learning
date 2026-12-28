"""Brutal parity fuzzing of Polysharp.Core against the shipped engine, at scale.

Workers play randomised games with the real engine (oracle_trace.py) and replay each
one through Core twice: resync (Core is reset to the engine's state after every
action, so every mismatch is found) and closed loop (Core continues from its own
state, so a mismatch shows how far it drifts). Games vary in everything Core
must handle:
- map size 16-30;
- 2-16 players with any of the 16 tribes;
- 4 modes and 6 map types;
- 30-150 turns, with every seat human-flagged so the game runs to its cap;
- uniformly random legal commands, the Crazy AI, or a per-player mix.

Traces are large (about 3-30 KB per action), so a trace is deleted once both
replays pass. Failing games keep their reports, their divergence log and (within
``--keep-gb``) the trace for debugging. Divergences are grouped by signature
(action type + kind of difference) across all games.

  python tools/parity_fuzz.py run [--workers 12] [--actions 10000000] [--run-id ID]
  python tools/parity_fuzz.py status [--run-id ID]
  touch logs/parity_fuzz/ID/STOP          # stop after the games in flight

Progress lives in logs/parity_fuzz/<run>/ (status.json, games.jsonl, failures/);
``run`` with an existing --run-id resumes it. The summary is copied to
reports/parity_fuzz.json.
"""
import pathlib as _pathlib, sys as _sys
REPO = _pathlib.Path(__file__).resolve().parents[1]   # repository root
_sys.path.insert(0, str(REPO))
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import threading
import time

DLL = Path(os.environ.get('POLYSHARP_DLL') or REPO / 'polysharp/src/Polysharp.Cli/bin/Release/net9.0/polysharp.dll')
RUNS = REPO / 'logs/parity_fuzz'
TRIBES = list(range(2, 18))                     # TribeType 2..17: every tribe, special ones included
MODES = {1: 'Perfection', 2: 'Domination', 3: 'Glory', 4: 'Might'}
PRESETS = {1: 'Dryland', 2: 'Lakes', 3: 'Continents', 4: 'Archipelago', 5: 'WaterWorld', 6: 'Pangea'}
LOCK = threading.Lock()


def game_spec(run_seed, index):
    """A deterministic random game for (run, index)."""
    rng = random.Random(run_seed * 1_000_003 + index)
    size = rng.choice([16, 16, 20, 20, 24, 30])
    players = rng.randint(2, min(16, max(2, size * size // 56)))
    policy = rng.choices(['random', 'mixed', 'ai'], [0.6, 0.3, 0.1])[0]
    turns = rng.choice([30, 45, 60, 90, 120, 150]) if policy != 'ai' else rng.choice([60, 90, 120])
    return dict(index=index, seed=run_seed * 1000 + index, size=size, players=players,
                tribes=rng.sample(TRIBES, players), mode=rng.choice(list(MODES)), preset=rng.choice(list(PRESETS)),
                difficulty=rng.randint(0, 3), policy=policy, turns=turns)


def record(spec, trace, log):
    args = [sys.executable, '-u', str(REPO / 'tools/oracle_trace.py'), '--games', '1', '--seed', str(spec['seed']),
            '--map-size', str(spec['size']), '--opponents', str(spec['players'] - 1),
            '--tribes', ','.join(map(str, spec['tribes'])), '--game-mode', str(spec['mode']),
            '--map-preset', str(spec['preset']), '--difficulty', str(spec['difficulty']), '--policy', spec['policy'],
            '--max-turns', str(spec['turns']), '--human-players', str(spec['players']), '--hidden', '--out', str(trace)]
    if spec['mode'] == 1:
        args += ['--turn-limit', str(spec['turns'])]
    with log.open('w', encoding='utf-8') as out:
        code = subprocess.call(args, cwd=REPO, stdout=out, stderr=subprocess.STDOUT)
    text = log.read_text(encoding='utf-8', errors='replace')
    m = re.search(r'(\d+) commands, (\d+) actions \((\d+) no-op dropped\)', text)
    end = re.search(r'turn=(\d+) actions=(\d+) over=(\w+)', text)
    return dict(code=code, commands=int(m.group(1)) if m else 0, engine_actions=int(m.group(2)) if m else 0,
                dropped=int(m.group(3)) if m else 0, final_turn=int(end.group(1)) if end else None,
                over=end.group(3) == 'True' if end else None, engine_error='engine exception' in text)


def replay(trace, report, divergences=None, resync=True):
    args = ['dotnet', str(DLL), 'replay', str(trace), '--report', str(report)]
    if divergences:
        args += ['--divergences', str(divergences)]
    if resync:
        args += ['--forward']          # the forward simulator on every command too (schema 2.5 hidden records)
    else:
        args += ['--no-resync']
    result = subprocess.run(args, cwd=REPO, capture_output=True, text=True, encoding='utf-8', errors='replace')
    if not report.is_file():
        return dict(error=(result.stderr or result.stdout)[-1500:])
    d = json.loads(report.read_text(encoding='utf-8'))
    return dict(actions=d['actions'], diverged=d['diverged'], exec_errors=d['exec_errors'],
                forward_commands=d.get('forward_commands', 0), forward_diverged=d.get('forward_diverged', 0),
                forward_errors=d.get('forward_errors', 0),
                unchecked=d.get('unchecked_only', 0), by_type={k: v['diverged'] + v['exec_errors'] for k, v in d['by_type'].items()
                                                             if v['diverged'] or v['exec_errors']})


def signatures(divergence_log):
    """(action type, kind of difference) -> count, with the first example."""
    out = {}
    if not divergence_log.is_file():
        return out
    for line in divergence_log.read_text(encoding='utf-8').splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        kinds = sorted({str(x).split(':', 1)[0] for x in d.get('diffs', [])}) or ['?']
        key = f"{d.get('type')} | {', '.join(kinds)}"
        entry = out.setdefault(key, dict(count=0, example=dict(seq=d.get('seq'), turn=d.get('turn'), diffs=d.get('diffs', [])[:3])))
        entry['count'] += 1
    return out


def exec_errors(report):
    """'<action type> | exec_error: <reason>' -> count, from a resync report."""
    out = Counter()
    if not report.is_file():
        return out
    for kind, v in json.loads(report.read_text(encoding='utf-8'))['by_type'].items():
        if v.get('exec_errors'):
            reasons = [re.sub(r'^exec_error: g\d+ s\d+ ', '', e) for e in v.get('examples', []) if str(e).startswith('exec_error')]
            reason = re.sub(r'\d+', 'N', reasons[0])[:80] if reasons else 'error'
            out[f'{kind} | exec_error: {reason}'] += v['exec_errors']
    return out


class Campaign:
    def __init__(self, run_id, workers, target_actions, keep_gb, seed):
        self.path = RUNS / run_id
        self.tmp = REPO / 'traces/fuzz_tmp' / run_id
        for p in (self.path / 'failures', self.tmp):
            p.mkdir(parents=True, exist_ok=True)
        self.status_path, self.games_path = self.path / 'status.json', self.path / 'games.jsonl'
        if self.status_path.is_file():
            self.status = json.loads(self.status_path.read_text(encoding='utf-8'))
            self.status.update(workers=workers, target_actions=target_actions, keep_gb=keep_gb, state='running')
        else:
            self.status = dict(run=run_id, created=time.time(), seed=seed, workers=workers, target_actions=target_actions,
                               keep_gb=keep_gb, state='running', next_index=0, games=0, failed_games=0, commands=0,
                               engine_actions=0, compared_actions=0, resync_diverged=0, resync_exec_errors=0,
                               closed_diverged=0, closed_exec_errors=0, record_errors=0, replay_errors=0,
                               engine_exceptions=0, kept_bytes=0, seconds=0.0, signatures={}, by_policy={}, by_size={})
        self.started = time.time() - self.status['seconds']

    def save(self):
        self.status['seconds'] = time.time() - self.started
        s = self.status
        s['actions_per_second'] = s['compared_actions'] / max(1.0, s['seconds'])
        s['resync_parity'] = 1 - (s['resync_diverged'] + s['resync_exec_errors']) / max(1, s['compared_actions'])
        s['forward_parity'] = 1 - (s.get('forward_diverged', 0) + s.get('forward_errors', 0)) / max(1, s.get('forward_commands', 0))
        s['updated'] = time.time()
        tmp = self.status_path.with_suffix('.tmp')
        tmp.write_text(json.dumps(s, indent=1), encoding='utf-8')
        os.replace(tmp, self.status_path)

    def next_spec(self):
        with LOCK:
            if (self.path / 'STOP').exists() or self.status['compared_actions'] >= self.status['target_actions']:
                return None
            index = self.status['next_index']
            self.status['next_index'] += 1
        return game_spec(self.status['seed'], index)

    def play(self, spec):
        name = f"g{spec['index']:06d}"
        trace, log = self.tmp / f'{name}.jsonl', self.tmp / f'{name}.log'
        t0 = time.time()
        rec = record(spec, trace, log)
        t1 = time.time()
        res = replay(trace, self.tmp / f'{name}_resync.json', self.tmp / f'{name}_div.jsonl') if trace.is_file() else dict(error='no trace')
        closed = replay(trace, self.tmp / f'{name}_closed.json', resync=False) if trace.is_file() else dict(error='no trace')
        t2 = time.time()
        failed = bool(res.get('error') or closed.get('error') or res.get('diverged') or res.get('exec_errors')
                      or res.get('forward_diverged') or res.get('forward_errors')
                      or closed.get('diverged') or closed.get('exec_errors') or rec['code'] or rec['engine_error'])
        sig = signatures(self.tmp / f'{name}_div.jsonl')
        for key, count in exec_errors(self.tmp / f'{name}_resync.json').items():     # unmodelled or failing actions
            sig.setdefault(key, dict(count=0, example=dict(seq=None, turn=None, diffs=[])))['count'] += count
        row = dict(name=name, spec=spec, record=rec, resync=res, closed=closed, failed=failed,
                   record_s=round(t1 - t0, 1), replay_s=round(t2 - t1, 1), finished=time.time())
        with LOCK:
            s = self.status
            s['games'] += 1; s['failed_games'] += failed
            s['commands'] += rec['commands']; s['engine_actions'] += rec['engine_actions']
            s['compared_actions'] += res.get('actions', 0)
            s['resync_diverged'] += res.get('diverged', 0); s['resync_exec_errors'] += res.get('exec_errors', 0)
            s['closed_diverged'] += closed.get('diverged', 0); s['closed_exec_errors'] += closed.get('exec_errors', 0)
            for key in ('forward_commands', 'forward_diverged', 'forward_errors'):
                s[key] = s.get(key, 0) + res.get(key, 0)
            s['record_errors'] += bool(rec['code']); s['engine_exceptions'] += rec['engine_error']
            s['replay_errors'] += bool(res.get('error') or closed.get('error'))
            for key, v in sig.items():
                entry = s['signatures'].setdefault(key, dict(count=0, games=0, example=dict(game=name, **v['example'])))
                entry['count'] += v['count']; entry['games'] += 1
            for group, key in (('by_policy', spec['policy']), ('by_size', str(spec['size']))):
                g = s[group].setdefault(key, dict(games=0, compared_actions=0, resync_diverged=0))
                g['games'] += 1; g['compared_actions'] += res.get('actions', 0); g['resync_diverged'] += res.get('diverged', 0)
            keep_trace = failed and s['kept_bytes'] < s['keep_gb'] * 1e9
            with self.games_path.open('a', encoding='utf-8') as out:
                out.write(json.dumps(row) + '\n')
            self.save()
        if failed:
            folder = self.path / 'failures' / name
            folder.mkdir(parents=True, exist_ok=True)
            for p in self.tmp.glob(f'{name}*'):
                if p.suffix == '.jsonl' and p.name == f'{name}.jsonl' and not keep_trace:
                    continue
                size = p.stat().st_size
                shutil.move(str(p), folder / p.name)
                if p.name == f'{name}.jsonl':
                    with LOCK:
                        self.status['kept_bytes'] += size
            (folder / 'game.json').write_text(json.dumps(row, indent=1), encoding='utf-8')
        for p in self.tmp.glob(f'{name}*'):     # passing games (and traces over the budget) leave nothing behind
            p.unlink()
        return row

    def worker(self, k):
        while True:
            spec = self.next_spec()
            if spec is None:
                return
            try:
                row = self.play(spec)
                print(f"[{datetime.now():%H:%M:%S}] w{k} g{spec['index']} {spec['size']}x{spec['size']} p{spec['players']} "
                      f"{MODES[spec['mode']]} {spec['policy']} T{spec['turns']}: {row['record']['commands']} commands, "
                      f"{row['resync'].get('actions', 0)} actions, forward {row['resync'].get('forward_diverged', '?')}/{row['resync'].get('forward_commands', '?')}, resync {row['resync'].get('diverged', '?')}"
                      f"/{row['resync'].get('exec_errors', '?')}, closed {row['closed'].get('diverged', '?')} "
                      f"({row['record_s']:.0f}s + {row['replay_s']:.0f}s)", flush=True)
            except Exception as error:  # noqa: BLE001 - one broken game must not stop the campaign
                print(f'w{k} g{spec["index"]}: {type(error).__name__}: {error}', flush=True)

    def run(self):
        self.save()
        with ThreadPoolExecutor(self.status['workers']) as pool:
            list(pool.map(self.worker, range(self.status['workers'])))
        self.status['state'] = 'stopped' if (self.path / 'STOP').exists() else 'complete'
        self.save()
        summary = dict(self.status, signatures=dict(sorted(self.status['signatures'].items(), key=lambda kv: -kv[1]['count'])))
        (REPO / 'reports/parity_fuzz.json').write_text(json.dumps(summary, indent=1), encoding='utf-8')
        shutil.rmtree(self.tmp, ignore_errors=True)


def show(run_id):
    s = json.loads((RUNS / run_id / 'status.json').read_text(encoding='utf-8'))
    print(f"{s['run']}: {s['state']} · {s['games']} games ({s['failed_games']} with findings) · {s['commands']:,} commands · "
          f"{s['compared_actions']:,} compared actions ({s['actions_per_second']:.0f}/s) · resync parity {s['resync_parity']:.6f} "
          f"({s['resync_diverged']} diverged, {s['resync_exec_errors']} exec errors) · closed-loop {s['closed_diverged']} · "
          f"forward {s.get('forward_commands', 0):,} commands, parity {s.get('forward_parity', 1):.6f} "
          f"({s.get('forward_diverged', 0)} diverged, {s.get('forward_errors', 0)} errors)")
    for key, v in sorted(s['signatures'].items(), key=lambda kv: -kv[1]['count'])[:25]:
        print(f"  {v['count']:>7} in {v['games']:>4} games  {key}   e.g. {v['example']['game']} seq {v['example']['seq']}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('command', choices=('run', 'status'))
    ap.add_argument('--run-id', default=None)
    ap.add_argument('--workers', type=int, default=12)
    ap.add_argument('--actions', type=int, default=10_000_000, help='stop after this many compared actions')
    ap.add_argument('--keep-gb', type=float, default=30.0, help='disk budget for traces of failing games')
    ap.add_argument('--seed', type=int, default=None)
    a = ap.parse_args()
    if a.command == 'status':
        run_id = a.run_id or sorted(p.name for p in RUNS.iterdir())[-1]
        return show(run_id)
    run_id = a.run_id or 'fuzz_' + datetime.now().strftime('%Y%m%d_%H%M%S')
    seed = a.seed if a.seed is not None else random.SystemRandom().randrange(1, 1_000_000)
    Campaign(run_id, a.workers, a.actions, a.keep_gb, seed).run()
    show(run_id)


if __name__ == '__main__':
    main()
