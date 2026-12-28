"""Test a candidate UpdateRoutesAction rule against every route update."""
import sys, json, collections
from itertools import combinations
from routelib import iter_updates, neighbours, imp, draw, CITY, PORT

g = json.load(open("../../gamedata/GameLogicData28.json"))
TECH_IDX = {n: t["idx"] for n, t in g["techData"].items()}
TERR_IDX = {n: t["idx"] for n, t in g["terrainData"].items()}
UNLOCKS = {t["idx"]: {TERR_IDX[k] for k in (t.get("movementUnlocks") or {})} for t in g["techData"].values()}
PORT_ROUTES = {TERR_IDX[n] for n in g["improvementData"]["port"]["routes"]}

def players_of(path):
    """Map (game, seq) -> {pid: techs} by replaying player records."""
    out = {}; cur = {}
    for line in open(path):
        try: r = json.loads(line)
        except json.JSONDecodeError: break
        if r["kind"] == "init":
            cur = {p["id"]: p["unlocked_technologies"] for p in r["snapshot"]["players"]}
        elif r["kind"] == "action":
            for p in r["players"]:
                cur[p["id"]] = p["unlocked_technologies"]
            out[(r["game"], r["seq"])] = dict(cur)
    return out

def passable_for(pid, techs, tiles, city_mode):
    terr = set()
    for t in techs:
        terr |= UNLOCKS.get(t, set())
    terr &= PORT_ROUTES
    def ok(k):
        t = tiles[k]
        if t["owner"] not in (0, pid):
            return False
        if imp(t) == CITY:
            return city_mode == "any" or (city_mode == "own" and t["owner"] == pid)
        return t["terrain"] in terr
    return ok

def bfs(start, ok, W, H, allowed=None):
    dist = {start: 0}; q = [start]
    for p in q:
        for n in neighbours(*p, W, H):
            if n in dist: continue
            if allowed is not None and n not in allowed: continue
            if allowed is None and not ok(n): continue
            dist[n] = dist[p] + 1; q.append(n)
    return dist

if __name__ == "__main__":
    city_mode = sys.argv[1]
    stats = collections.Counter(); shown = 0
    for path in sys.argv[2:]:
        techs_at = players_of(path)
        for game, r, tiles, before, W, H in iter_updates(path):
            truth = {k for k, v in tiles.items() if v["water_route"]}
            techs = techs_at[(game, r["seq"])]
            superset = set(); missing_pairs = []
            ports = [k for k, v in tiles.items() if imp(v) == PORT]
            for a, b in combinations(ports, 2):
                pid = tiles[a]["owner"]
                if pid != tiles[b]["owner"] or pid not in techs: continue
                ok = passable_for(pid, techs[pid], tiles, city_mode)
                da = bfs(a, ok, W, H)
                if b not in da or da[b] > 5: continue
                db = bfs(b, ok, W, H)
                L = da[b]
                superset |= {k for k in da if k in db and da[k] + db[k] == L}
                if bfs(a, None, W, H, allowed=truth).get(b, 99) != L or a not in truth:
                    missing_pairs.append((a, b, L))
            extra = truth - superset
            stats[("truth<=pred" if not extra else "truth-extra", "all-pairs-routed" if not missing_pairs else "unrouted-pairs")] += 1
            if (extra or missing_pairs) and shown < int(__import__("os").environ.get("SHOW", "4")):
                shown += 1
                print("game", game, "seq", r["seq"], "extra", sorted(extra), "unrouted", missing_pairs)
                draw(tiles, W, H, extra)
    print(stats)
