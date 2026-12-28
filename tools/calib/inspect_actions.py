"""
Show what an action type does in oracle traces: its fields, the issuing
command, and the exact per-field changes to tiles/units/players.

    python tools/calib/inspect_actions.py TRACE [TRACE...] --type FreezeTileAction [-n 5]
    python tools/calib/inspect_actions.py TRACE --summary      # change signature per type
"""
import argparse
import collections
import json


def flat(d, prefix=""):
    out = {}
    if isinstance(d, dict):
        for k, v in d.items():
            out.update(flat(v, f"{prefix}{k}."))
    else:
        out[prefix[:-1]] = d
    return out


def changes(old, new):
    fo, fn = flat(old or {}), flat(new or {})
    return {k: (fo.get(k), fn.get(k)) for k in set(fo) | set(fn) if fo.get(k) != fn.get(k)}


def walk(paths):
    for path in paths:
        tiles, players = {}, {}
        for line in open(path):
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                break
            if r.get("kind") == "init":
                sn = r["snapshot"]
                tiles = {(t["x"], t["y"]): t for t in sn["map_grid"]}
                players = {p["id"]: p for p in sn["players"]}
                continue
            if r.get("kind") != "action":
                continue
            tch = {}
            for d in r["map_delta"]:
                k = (d["x"], d["y"])
                tch[k] = changes(tiles.get(k), d)
                tiles[k] = d
            pch = {}
            for p in r["players"]:
                c = changes(players.get(p["id"]), p)
                if c:
                    pch[p["id"]] = c
                players[p["id"]] = p
            yield path, r, tch, pch, tiles


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("traces", nargs="+")
    ap.add_argument("--type")
    ap.add_argument("-n", type=int, default=5)
    ap.add_argument("--summary", action="store_true")
    a = ap.parse_args()

    if a.summary:
        sig = collections.defaultdict(collections.Counter)
        for _, r, tch, pch, _ in walk(a.traces):
            t = r["action_taken"]["action_type"]
            keys = sorted({k for c in tch.values() for k in c} | {"player." + k for c in pch.values() for k in c})
            sig[t][tuple(keys)] += 1
        for t, c in sorted(sig.items()):
            print(t)
            for k, v in c.most_common(4):
                print("   %5d  %s" % (v, ", ".join(k)[:200]))
        return

    shown = 0
    for path, r, tch, pch, tiles in walk(a.traces):
        act = r["action_taken"]
        if act["action_type"] != a.type:
            continue
        f = {k: v for k, v in act.items() if k not in ("subActions", "action_type", "player_id_native")
             and not (k.endswith("_Native") is False and k + "_Native" in act)}
        print("== g%s s%s turn %s  cmd=%s" % (r["game"], r["seq"], r["turn"],
                                               json.dumps(r["command"])[:160]))
        print("   action", json.dumps(f)[:300])
        for k, c in tch.items():
            print("   tile", k, {kk: v for kk, v in sorted(c.items())})
        for pid, c in pch.items():
            print("   player", pid, c)
        shown += 1
        if shown >= a.n:
            break


if __name__ == "__main__":
    main()
