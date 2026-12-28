"""Join several saved models into one that plays the mean of their log-probabilities (model.Ensemble).

  python tools/ensemble.py OUT.pt MODEL.pt MODEL.pt [...]

The file works wherever a model does (range_eval, strength_eval, the studio), at the cost of running
every member. Its value is the last member's. An ensemble cannot be trained.
"""
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from polylearn.model import Ensemble, load, save  # noqa: E402


def main():
    if len(sys.argv) < 4:
        raise SystemExit(__doc__)
    out, paths = sys.argv[1], sys.argv[2:]
    loaded = [load(p) for p in paths]
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    save(Ensemble([m for m, _ in loaded]), out, kind='ensemble', members=[Path(p).name for p in paths], created=time.time(), **loaded[-1][0].shaping)
    print(f'saved {out}: {len(paths)} members')


if __name__ == '__main__':
    main()
