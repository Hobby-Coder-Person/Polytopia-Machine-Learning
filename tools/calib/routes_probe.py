"""Calibrate UpdateRoutesAction: reconstruct the world at each route update
and compare the engine's route tiles with candidate rules."""
import json, sys, collections
from itertools import combinations

ROUTE_TERRAIN = {1, 2, 7}   # water, ocean, wetland (gamedata port.routes)
PORT = 8

def iter_updates(path):
    tiles = {}
    for line in open(path):
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            break
        if r["kind"] == "init":
            tiles = {(t["x"], t["y"]): t for t in r["snapshot"]["map_grid"]}
            W, H = r["snapshot"]["map_width"], r["snapshot"]["map_height"]
            game = r["game"]
            continue
        if r["kind"] != "action":
            continue
        before = {k: v["water_route"] for k, v in tiles.items()}
        for d in r["map_delta"]:
            tiles[(d["x"], d["y"])] = d
        if r["action_taken"]["action_type"] == "UpdateRoutesAction":
            yield game, r, tiles, before, W, H

def neighbours(x, y, W, H):
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            if dx or dy:
                nx, ny = x + dx, y + dy
                if 0 <= nx < W and 0 <= ny < H:
                    yield nx, ny

def bfs(start, tiles, W, H):
    dist = {start: 0}
    q = [start]
    for p in q:
        for n in neighbours(*p, W, H):
            if n not in dist and tiles[n]["terrain"] in ROUTE_TERRAIN:
                dist[n] = dist[p] + 1
                q.append(n)
    return dist

if __name__ == "__main__":
    stats = collections.Counter()
    shown = 0
    for path in sys.argv[1:]:
        for game, r, tiles, before, W, H in iter_updates(path):
            truth = {k for k, v in tiles.items() if v["water_route"]}
            ports = [k for k, v in tiles.items()
                     if (v.get("improvement_details") or {}).get("type") == PORT]
            # candidate: union of all shortest-path tiles between same-owner ports within 5
            on_path = set()
            for a, b in combinations(ports, 2):
                if tiles[a]["owner"] != tiles[b]["owner"]:
                    continue
                da, db = bfs(a, tiles, W, H), bfs(b, tiles, W, H)
                if b not in da or da[b] > 5:
                    continue
                L = da[b]
                on_path |= {k for k in da if k in db and da[k] + db[k] == L}
            key = ("truth_subset_allSP" if truth <= on_path else "truth_not_subset",
                   "covers_ports" if set(ports) & truth else "no_port_tiles")
            stats[key] += 1
            if truth - on_path and shown < 3:
                shown += 1
                print("game", game, "seq", r["seq"], "pid", r["action_taken"]["PlayerId"])
                print("  ports", [(p, tiles[p]["owner"]) for p in ports])
                print("  truth-onpath", sorted(truth - on_path), "onpath-truth", sorted(on_path - truth)[:10])
    print(stats)
