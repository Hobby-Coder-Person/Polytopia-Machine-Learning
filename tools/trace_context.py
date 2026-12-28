"""Show the state around one record of a trace: the command, the units it touches and their neighbourhood.

Streams the trace (traces can be several GB) and stops at the record, keeping only
the current tiles, so it is fast enough for the stress traces.

  python tools/trace_context.py TRACE SEQ [--radius 1] [--records 3]
"""
import argparse
import json


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('trace')
    ap.add_argument('seq', type=int)
    ap.add_argument('--radius', type=int, default=1)
    ap.add_argument('--records', type=int, default=3, help='records to show from the start of the command')
    a = ap.parse_args()
    tiles, players, window = {}, {}, []
    with open(a.trace, encoding='utf-8') as source:
        for line in source:
            if line.startswith('{"kind": "init"'):
                r = json.loads(line)
                tiles = {(t['x'], t['y']): t for t in r['snapshot']['map_grid']}
                players = {p['id']: p for p in r['snapshot']['players']}
                continue
            if not line.startswith('{"kind": "action"'):
                continue
            r = json.loads(line)
            if r['seq'] < a.seq:
                if r['action_index'] in (-1, 0):
                    window = []
                window.append(r)
                for t in r['map_delta']:
                    tiles[(t['x'], t['y'])] = t
                players = {p['id']: p for p in r['players']}
                continue
            window.append(r)
            break
    target = window[-1]
    print(f"seq {target['seq']} turn {target['turn']} player {target['active_player_id']} action {target['action_taken']['action_type']}")
    print('command:', json.dumps(target['command']))
    print('records of this command so far:')
    for r in window[-(a.records + 1):]:
        print(f"  seq {r['seq']} k={r['action_index']} {json.dumps(r['action_taken'])[:220]}")
    centres = [v for k, v in target['command'].items() if isinstance(v, dict) and 'x' in v]
    for c in centres:
        print(f"around ({c['x']},{c['y']}):")
        for y in range(c['y'] - a.radius, c['y'] + a.radius + 1):
            for x in range(c['x'] - a.radius, c['x'] + a.radius + 1):
                t = tiles.get((x, y))
                if not t:
                    continue
                u = t.get('unit_details')
                imp = (t.get('improvement_details') or {}).get('type')
                unit = f"unit p{u['owner']} type {u['unit_type']} hp {u['hp']} moved {u['moved']} attacked {u['attacked']} effects {u.get('effects')}" if u else ''
                print(f"  ({x},{y}) terrain {t['terrain']} owner {t['owner']} improvement {imp} effects {t.get('tile_effects')} {unit}")


if __name__ == '__main__':
    main()
