"""Show what the real engine did for one action type: fields, changed tiles, changed player fields.

Used to model an action in Polysharp.Core from ground truth. Each record of a trace
holds the action's own fields and the state right after it (whole tiles for the
tiles that changed, all players), so an action's effect is the difference from the
record before it.

  python tools/trace_actions.py ACTION_TYPE TRACE [TRACE ...] [--limit 5] [--command]
  python tools/trace_actions.py ACTION_TYPE TRACE ... --summary     # which fields change, how often

Unit fields are compared inside ``unit_details``; ``--summary`` groups changes per
tile role: the action's own tile (its Coordinates/Target), and other tiles.
"""
import argparse
from collections import Counter
import json


def coord(fields):
    for key in ('Coordinates', 'Target', 'Origin'):
        v = fields.get(key)
        if isinstance(v, dict) and 'x' in v:
            return (v['x'], v['y'])
    return None


def tile_changes(before, after):
    keys = (set(before) | set(after)) - {'x', 'y'}
    out = {}
    for k in sorted(keys):
        b, a = before.get(k), after.get(k)
        if b == a:
            continue
        if isinstance(b, dict) and isinstance(a, dict):
            for sub in sorted(set(b) | set(a)):
                if b.get(sub) != a.get(sub):
                    out[f'{k}.{sub}'] = [b.get(sub), a.get(sub)]
        else:
            out[k] = [b, a]
    return out


def records(path):
    with open(path, encoding='utf-8') as source:
        for line in source:
            yield json.loads(line)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('action')
    ap.add_argument('traces', nargs='+')
    ap.add_argument('--limit', type=int, default=5)
    ap.add_argument('--command', action='store_true', help='also print the issuing command')
    ap.add_argument('--summary', action='store_true')
    a = ap.parse_args()
    shown, summary, commands, count = 0, Counter(), Counter(), 0
    for path in a.traces:
        tiles, previous = {}, {}
        for r in records(path):
            if r.get('kind') == 'init':
                tiles = {(t.get('x'), t.get('y')): t for t in r['snapshot'].get('map_grid', [])}
                previous = {p['id']: p for p in r['snapshot']['players']}
                continue
            if r.get('kind') != 'action':
                continue
            players = {p['id']: p for p in r.get('players', [])}
            fields = r['action_taken']
            if fields.get('action_type') == a.action:
                count += 1
                own = coord(fields)
                changes = {(t.get('x'), t.get('y')): tile_changes(tiles.get((t.get('x'), t.get('y')), {}), t) for t in r.get('map_delta', [])}
                player_changes = {pid: {k: [previous.get(pid, {}).get(k), v] for k, v in p.items() if previous.get(pid, {}).get(k) != v}
                                  for pid, p in players.items()}
                if a.summary:
                    commands[r['command'].get('action_type')] += 1
                    for xy, ch in changes.items():
                        role = 'own tile' if xy == own else 'other tile'
                        summary[(role, tuple(sorted(ch)) or ('(nothing)',))] += 1
                    for pid, ch in player_changes.items():
                        if ch:
                            summary[('player ' + ('actor' if pid == fields.get('PlayerId') else 'other'), tuple(sorted(ch)))] += 1
                    if not changes:
                        summary[('no tile changed', ())] += 1
                elif shown < a.limit:
                    print(f"--- {path} seq {r['seq']} turn {r['turn']} player {r['active_player_id']}")
                    if a.command:
                        print('command:', json.dumps(r['command'])[:300])
                    print('fields :', json.dumps({k: v for k, v in fields.items() if k != 'action_type'})[:500])
                    for xy, ch in changes.items():
                        print(f'tile {xy}{" (own)" if xy == own else ""}:', json.dumps(ch)[:700])
                    for pid, ch in player_changes.items():
                        if ch:
                            print(f'player {pid}:', json.dumps(ch)[:400])
                    shown += 1
            for t in r.get('map_delta', []):      # delta records are whole tiles
                tiles[(t.get('x'), t.get('y'))] = t
            previous = players
    if a.summary:
        print(f'{a.action}: {count} instances; commands {dict(commands)}')
        for (role, keys), n in summary.most_common(40):
            print(f'{n:>6}  {role:<14} {", ".join(keys)}')


if __name__ == '__main__':
    main()
