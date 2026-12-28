"""Compare live router paths to the model on an exact recorded route update."""
import argparse
import ctypes as C
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "calib"))
from parity_cases import records
from routes_model import astar, OPENERS, NETWORK
from oracle_fixture import Fixture, coords, enum, i32, boolean, ret_obj, ret_i32, GL
from polyheadless.runtime import ret_bool
from polyheadless.oracle import Oracle


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("trace")
    ap.add_argument("--seq", type=int, required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out).resolve()
    for r, tiles, players, snap in records(Path(a.trace).resolve()):
        if r["seq"] == a.seq:
            break
    f = Fixture(snap)
    f.hydrate(tiles, players)
    rt = f.rt
    oracle = Oracle(f.eng)
    PFS = rt.cls(GL, "", "PathFinderSettings")
    PF = rt.cls(GL, "", "PathFinder")
    get_path = PF.method_matching("GetPath", 5, ["MapData", None, None, None, "PathFinderSettings"])
    result = {"seq": a.seq, "snapshot": {**snap, "map_grid": list(tiles.values()), "players": list(players.values())}, "players": {}, "path_diffs": []}
    routes = set()
    for pid, pd in sorted(players.items()):
        if pid == 255:
            continue
        pl = f.match.player(pid)
        nodes = [(k, t) for k, t in tiles.items() if t["owner"] == pid and
                 (t.get("improvement_details") or {}).get("type") in OPENERS]
        if any(t["improvement_details"]["type"] in NETWORK for k,t in nodes):
            nodes += [(k,t) for k,t in tiles.items() if t["owner"] == pid and
                      (t.get("improvement_details") or {}).get("type") == 1]
        nodes.sort(key=lambda x: (x[0][1], x[0][0]))
        if len(nodes) < 2:
            continue
        allowed = ret_obj(rt, f.eng.gld.call("GetUnlockedMovements", pl))
        boxed = ret_obj(rt, PFS.call("CreateRouterSettings", pl, allowed, i32(123), f.state))
        settings = (C.c_uint8 * 56).from_buffer_copy((C.c_uint8 * 56).from_address(rt.object_unbox(boxed.ptr)))
        # Router uses gamedata route terrain intersected with tech movements.
        at = allowed
        result["players"][str(pid)] = {"edges": [], "paths": []}
        edge = {}
        for y in range(f.width):
            for x in range(f.width):
                for dx in (-1, 0, 1):
                    for dy in (-1, 0, 1):
                        nx, ny = x+dx, y+dy
                        if not(dx or dy) or not(0<=nx<f.width and 0<=ny<f.width):
                            continue
                        frm, to = f.tiles[y*f.width+x], f.tiles[ny*f.width+nx]
                        acc = ret_bool(rt, PF.call("IsTileAccessible", to, frm, settings))
                        cost = ret_i32(rt, to.call("GetMovementCost", f.map, frm, settings))
                        edge[(x,y,nx,ny)] = (acc,cost)
                        result["players"][str(pid)]["edges"].append([x,y,nx,ny,int(acc),cost])
        for i, (src, st) in enumerate(nodes):
            for dst, dt in nodes[i+1:]:
                si,di = st["improvement_details"]["type"],dt["improvement_details"]["type"]
                if si not in OPENERS and di not in NETWORK or di not in OPENERS and si not in NETWORK:
                    continue
                opener = si if si in OPENERS else di
                terr, budget = OPENERS[opener]
                start,end = (src,dst) if si in OPENERS else (dst,src)
                # Re-read edge costs after each successful incremental route.
                def acc(n, cur):
                    return edge[(*cur,*n)][0]
                def cost(n):
                    t = f.tiles[n[1]*f.width+n[0]]
                    return ret_i32(rt, t.call("GetMovementCost", f.map, t, settings))
                predicted = astar(f.width,f.width,start,end,acc,cost,budget*10)
                path = ret_obj(rt, rt.invoke(get_path, None, [f.map,coords(*start),coords(*end),i32(budget),settings]))
                points = oracle.read_list(path.ptr) if path else None
                true_path = [(c["x"],c["y"]) for c in points] if points else None
                result["players"][str(pid)]["paths"].append({"from":start,"to":end,"path":points})
                if predicted != true_path:
                    result["path_diffs"].append({"pid":pid,"from":start,"to":end,"pred":predicted,"truth":true_path})
                if true_path:
                    for k in true_path:
                        routes.add(k)
                        f.tiles[k[1]*f.width+k[0]].set("hasRoute",boolean(True))
    truth = dict(tiles)
    truth.update({(t["x"],t["y"]):t for t in r["map_delta"]})
    true_routes = {k for k,t in truth.items() if t["water_route"]}
    result["network_missing"] = sorted(true_routes-routes)
    result["network_extra"] = sorted(routes-true_routes)
    out.write_text(json.dumps(result))
    print(json.dumps({k:v for k,v in result.items() if k not in ("snapshot","players")},indent=2))


if __name__ == "__main__":
    main()
