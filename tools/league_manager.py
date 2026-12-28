"""Cross-feed a population of perpetual runs: each run's anchors become league opponents of the others.

Every ``--every`` seconds, for each run: when its anchor (the last promoted model) is new,
copy it to models/league/<tag>_g<N>.pt; then write recipe.patch.json into every other run
so its ``league_models`` holds the fixed base models plus the newest ``--keep`` snapshots
of each sibling. Runs pick the patch up at their next generation boundary. A model file
is only ever added, never deleted.

  python tools/league_manager.py RUN_ID=TAG [RUN_ID=TAG ...] --base models/league/a.pt,models/league/b.pt [--every 600] [--keep 3]
"""
import argparse
import json
from pathlib import Path
import shutil
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'dashboard'))

from shared_io import read_text  # noqa: E402  (live run files are read with sharing-safe IO)


def read_json(path):
    return json.loads(read_text(path))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('runs', nargs='+', help='RUN_ID=TAG')
    ap.add_argument('--base', default='', help='models every run keeps in its pool')
    ap.add_argument('--every', type=int, default=600)
    ap.add_argument('--keep', type=int, default=3)
    a = ap.parse_args()
    runs = dict(spec.split('=', 1) for spec in a.runs)
    base = [p for p in a.base.split(',') if p]
    league = ROOT / 'models/league'
    while True:
        snapshots = {}
        for run, tag in runs.items():
            folder = ROOT / 'logs/perpetual' / run
            try:
                state = read_json(folder / 'state.json')
            except Exception as error:  # noqa: BLE001
                print(f'{run}: unreadable state ({error})', flush=True)
                continue
            anchor = state.get('anchor') or {}
            g = anchor.get('generation')
            if g:
                target = league / f'{tag}_g{g}.pt'
                if not target.exists():
                    shutil.copyfile(ROOT / anchor['path'], target)
                    print(f'{time.strftime("%H:%M:%S")} {run}: snapshot {target.name}', flush=True)
            snapshots[run] = sorted(league.glob(f'{tag}_g*.pt'), key=lambda p: int(p.stem.rsplit('_g', 1)[1]))[-a.keep:]
        for run in runs:
            folder = ROOT / 'logs/perpetual' / run
            pool = base + [p.relative_to(ROOT).as_posix() for other, snaps in snapshots.items() if other != run for p in snaps]
            wanted = ','.join(pool)
            try:
                current = read_json(folder / 'config.json').get('league_models', '')
            except Exception:  # noqa: BLE001
                continue
            if current != wanted and not (folder / 'recipe.patch.json').exists():
                (folder / 'recipe.patch.json').write_text(json.dumps(dict(league_models=wanted)))
                print(f'{time.strftime("%H:%M:%S")} {run}: league -> {wanted}', flush=True)
        time.sleep(a.every)


if __name__ == '__main__':
    main()
