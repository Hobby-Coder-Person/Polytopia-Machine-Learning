"""Show forward-simulator divergences from a fuzzing campaign: the diffs, and the actions each side ran.

`polysharp replay --forward` (used by parity_fuzz.py) logs each diverging command with the
simulator's generated actions and the engine's recorded ones. This prints examples per command
type, optionally only those with a diff kind containing a word.

  python tools/forward_cases.py RUN [COMMAND_TYPE] [--kind Hp] [--limit 3] [--fields]
"""
import argparse
import json
from pathlib import Path

RUNS = Path(__file__).resolve().parents[1] / 'logs/parity_fuzz'


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('run')
    ap.add_argument('command', nargs='?', default='')
    ap.add_argument('--kind', default='', help='only divergences with a diff containing this text')
    ap.add_argument('--limit', type=int, default=3)
    ap.add_argument('--fields', action='store_true', help='one action per line, with its fields')
    a = ap.parse_args()
    shown = 0
    for log in sorted((RUNS / a.run / 'failures').glob('*/*_div.jsonl')):
        for line in log.read_text(encoding='utf-8').splitlines():
            d = json.loads(line)
            if not d['type'].startswith('Forward(' + a.command) or not any(a.kind in x for x in d['diffs']):
                continue
            print(f"{log.parent.name} seq {d['seq']} turn {d['turn']} {d['type']}")
            for x in d['diffs'][:8]:
                print('   ', x[:300])
            for side in ('generated', 'engine'):
                actions = d.get(side, [])
                if a.fields:
                    print(f'    {side}:')
                    for x in actions[:40]:
                        print('       ', x[:220])
                else:
                    print(f'    {side}:'.ljust(14), ' '.join(x.split(' ')[0] for x in actions)[:400])
            shown += 1
            if shown >= a.limit:
                return


if __name__ == '__main__':
    main()
