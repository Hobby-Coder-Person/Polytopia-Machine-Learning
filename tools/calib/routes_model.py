"""
Prototype of UpdateRoutesAction, scored against every route update in traces.

Pathfinding reuses the A* calibrated in astar_search.py (x-major neighbour
order, unscaled Manhattan heuristic, FIFO ties, strict relaxation) and the
router accessibility/cost model measured by probe_pathfinder.py:
  * cost to enter a tile: 5 if it is a city or carried a route before the
    update, else 10; the search budget is range * 10
  * accessible: explored by the player, not owned by another player, city or
    allowed terrain, and water is entered from land only via an own port

    python tools/calib/routes_model.py traces/full_v22.jsonl traces/holdout_v22.jsonl
"""
import itertools
import json
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from routelib import imp, neighbours, CITY, PORT

HERE = os.path.dirname(os.path.abspath(__file__))
g = json.load(open(os.path.join(HERE, "..", "..", "gamedata", "GameLogicData28.json")))
TERR = {n: t["idx"] for n, t in g["terrainData"].items()}
UNLOCKS = {t["idx"]: {TERR[k] for k in (t.get("movementUnlocks") or {})} for t in g["techData"].values()}
WATERY = {TERR["water"], TERR["ocean"], TERR["wetland"]}
OPENERS = {i["idx"]: ({TERR[r] for r in i["routes"]}, i.get("range", 0))
           for i in g["improvementData"].values() if i.get("routes")}
WETLAND, FIELD = TERR["wetland"], TERR["field"]
XMAJ = [(dx, dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if dx or dy]


def astar(W, H, s, d, acc, cost, limit):
    INF = 1 << 30
    g_ = {s: 0}; came = {}
    heap = [(abs(s[0] - d[0]) + abs(s[1] - d[1]), s)]
    closed = set()
    while heap:
        _, cur = heap.pop(0)
        if cur == d:
            break
        if cur in closed:
            continue
        closed.add(cur)
        for dx, dy in XMAJ:
            n = (cur[0] + dx, cur[1] + dy)
            if not (0 <= n[0] < W and 0 <= n[1] < H) or not acc(n, cur):
                continue
            nc = g_[cur] + cost(n)
            if nc > limit or nc >= g_.get(n, INF):
                continue
            g_[n] = nc; came[n] = cur
            pr = nc + abs(n[0] - d[0]) + abs(n[1] - d[1])
            k = 0
            while k < len(heap) and heap[k][0] <= pr:
                k += 1
            heap.insert(k, (pr, n))
    if d not in came:
        return None
    path = [d]
    while path[-1] != s:
        path.append(came[path[-1]])
    return path


def old_network(tiles, W, H, old, pid):
    """Old route tiles connected (8-neighbourhood) to one of pid's openers."""
    seeds = [k for k in old if imp(tiles[k]) in OPENERS and tiles[k]["owner"] == pid]
    seen = set(seeds); q = list(seeds)
    for c in q:
        for n in neighbours(*c, W, H):
            if n in old and n not in seen:
                seen.add(n); q.append(n)
    return seen


NETWORK = {i["idx"] for i in g["improvementData"].values() if "network" in (i.get("improvementAbilities") or [])}
TRIBE_ABILITIES = {t["idx"]: set(t.get("tribeAbilities") or []) for t in g["tribeData"].values() if "idx" in t}


def predict(tiles, W, H, techs, cfg, actor=None, tribes=None):
    tribes = tribes or {}
    old = {k for k, t in tiles.items() if t["water_route"]}
    routes = set()
    if cfg.get("actor_only"):
        routes = old - old_network(tiles, W, H, old, actor)
        techs = {actor: techs[actor]}
    for pid, tech in techs.items():
        unlocked = set()
        for t in tech:
            unlocked |= UNLOCKS.get(t, set())
        openers = [k for k, t in tiles.items() if imp(t) in OPENERS and t["owner"] == pid]
        if cfg.get("network_cities", True) and any(imp(tiles[k]) in NETWORK for k in openers):
            # 'network' openers (atoll, mycelium) also link to their owner's cities.
            openers += [k for k, t in tiles.items() if imp(t) == CITY and t["owner"] == pid]
            openers.sort(key=(lambda k: (k[1], k[0])) if cfg["rowmajor"] else (lambda k: (k[0], k[1])))
        real_openers = {k for k in openers if imp(tiles[k]) in OPENERS}
        port_set = set(openers)
        if cfg.get("city_nodes", "none") != "none":
            openers += [k for k, t in tiles.items() if imp(t) == CITY and t["owner"] == pid]
        # tile order: row-major (y*W+x) or column-major (x*H+y)
        openers.sort(key=(lambda k: (k[1], k[0])) if cfg["rowmajor"] else (lambda k: (k[0], k[1])))
        for a, b in (itertools.permutations(openers, 2) if cfg["ordered"]
                     else itertools.combinations(openers, 2)):
            if cfg.get("city_nodes") == "with_opener" and a not in port_set and b not in port_set:
                continue
            # cities connect only to network openers, never to each other or ports
            if a not in real_openers or b not in real_openers:
                other = b if a not in real_openers else a
                if other not in real_openers or imp(tiles[other]) not in NETWORK:
                    continue
            opener = a if a in real_openers else b
            if opener not in real_openers:
                opener = None
            route_terr, rng = OPENERS[imp(tiles[opener]) if imp(tiles[opener]) in OPENERS else PORT] if opener else OPENERS[PORT]

            allowed = unlocked & route_terr

            def terr(t):
                # Flooded land (Aquarion) of any kind routes as wetland.
                return WETLAND if 1 in t.get("tile_effects", []) and t["terrain"] not in WATERY else t["terrain"]

            def acc(n, frm, pid=pid, allowed=allowed):
                t = tiles[n]
                if pid not in t.get("explored_by", [pid]):
                    return False
                if t["owner"] not in (0, pid):
                    return False
                if imp(t) == CITY:
                    return cfg["cities"]
                if terr(t) not in allowed:
                    return False
                if terr(t) in WATERY and terr(tiles[frm]) not in WATERY:
                    return imp(t) == PORT and t["owner"] == pid
                return True

            def cost(n):
                if cfg["incremental"] and n in routes:
                    return 5
                return 5 if (n in old or imp(tiles[n]) in (CITY, 48)) else 10

            src, dst = (b, a) if cfg.get("reverse") else (a, b)
            p = astar(W, H, src, dst, acc, cost, rng * 10 + cfg.get("slack", 0))
            if p:
                routes |= set(p)
    return routes


def main():
    # Best known model (126/141 on full_v2 + holdout_v21). Rejected variants,
    # kept selectable: ordered pairs, column-major order, non-incremental
    # costs, actor-only recompute, budget slack, cities as route endpoints.
    configs = [dict(ordered=False, cities=True, rowmajor=True, incremental=True,
                    actor_only=False, city_nodes="none", reverse=rv) for rv in (False, True)]
    for cfg in configs:
        res = Counter(); shown = 0
        for path in sys.argv[1:]:
            tiles = {}; techs = {}
            for line in open(path):
                r = json.loads(line)
                if r["kind"] == "init":
                    sn = r["snapshot"]
                    tiles = {(t["x"], t["y"]): t for t in sn["map_grid"]}
                    W, H = sn["map_width"], sn["map_height"]
                    techs = {p["id"]: p["unlocked_technologies"] for p in sn["players"]}
                    tribes = {p["id"]: p["tribe_id"] for p in sn["players"]}
                    continue
                if r["kind"] != "action":
                    continue
                if r["action_taken"]["action_type"] == "UpdateRoutesAction":
                    pred = predict(tiles, W, H, techs, cfg, r["action_taken"]["PlayerId"], tribes)
                    for d in r["map_delta"]:
                        tiles[(d["x"], d["y"])] = d
                    truth = {k for k, t in tiles.items() if t["water_route"]}
                    res["exact" if pred == truth else "diff"] += 1
                    if pred != truth and shown < 20 and cfg == configs[0]:
                        shown += 1
                        print("   ", path[-20:], r["game"], r["seq"], "missing", sorted(truth - pred), "extra", sorted(pred - truth))
                else:
                    for d in r["map_delta"]:
                        tiles[(d["x"], d["y"])] = d
                for p in r["players"]:
                    techs[p["id"]] = p["unlocked_technologies"]
        print(cfg, dict(res))


if __name__ == "__main__":
    main()
