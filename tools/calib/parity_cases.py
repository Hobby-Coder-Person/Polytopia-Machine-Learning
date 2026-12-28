"""Print pre/post context for specific oracle actions without reading engine code."""
import argparse
import json
from pathlib import Path


def records(path):
    tiles, players = {}, {}
    snapshot = None
    for line in Path(path).open(encoding="utf-8"):
        r = json.loads(line)
        if r["kind"] == "init":
            snapshot = r["snapshot"]
            tiles = {(t["x"], t["y"]): t for t in snapshot["map_grid"]}
            players = {p["id"]: p for p in snapshot["players"]}
        elif r["kind"] == "action":
            yield r, tiles, players, snapshot
            tiles.update({(t["x"], t["y"]): t for t in r["map_delta"]})
            players.update({p["id"]: p for p in r["players"]})


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("trace")
    ap.add_argument("--type")
    ap.add_argument("--seq", type=int, nargs="*")
    ap.add_argument("--limit", type=int, default=10)
    a = ap.parse_args()
    count = 0
    for r, tiles, players, snap in records(a.trace):
        if a.type and r["action_taken"]["action_type"] != a.type:
            continue
        if a.seq and r["seq"] not in a.seq:
            continue
        print("\n", r["game"], r["seq"], "turn", r["turn"])
        print("command", json.dumps(r["command"]))
        print("action", json.dumps(r["action_taken"]))
        for t in r["map_delta"]:
            k = (t["x"], t["y"])
            print("before", json.dumps(tiles[k]))
            print("after ", json.dumps(t))
        for p in r["players"]:
            before = players[p["id"]]
            changes = {k: (before.get(k), v) for k, v in p.items() if before.get(k) != v}
            if changes:
                print("player", p["id"], json.dumps(changes))
        count += 1
        if count >= a.limit:
            break


if __name__ == "__main__":
    main()
