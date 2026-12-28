"""
Black-box probe of the engine's router pathfinding (what UpdateRoutesAction
uses), for calibrating polysharp's PathFinder without reading engine code.

Plays a match with the built-in AI to a given turn, then for each player:
  * allowed terrain   = GameLogicData.GetUnlockedMovements(player)
  * settings          = PathFinderSettings.CreateRouterSettings(player, allowed, version, state)
  * per ordered neighbour pair (from, to): TileData.GetMovementCost + PathFinder.IsTileAccessible
  * per pair of route openers (ports): PathFinder.GetPath(map, a, b, maxCost, settings)

    python tools/probes/probe_pathfinder.py --seed 31004 --turns 20 --out traces/pathfinder_probe.json
"""
import argparse
import ctypes as C
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from polyheadless.game import Engine, GL, NATURE_PLAYER_ID, _arr_ptr
from polyheadless.oracle import Oracle
from polyheadless.runtime import Obj, i32, ret_i32, ret_bool, ret_obj

SETTINGS_SIZE = 72 - 16   # struct PathFinderSettings, unboxed


def coords(x, y):
    return (C.c_int32 * 2)(x, y)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=31004)
    ap.add_argument("--turns", type=int, default=20)
    ap.add_argument("--max-cost", type=int, default=50)
    ap.add_argument("--all-tribes", action="store_true")
    ap.add_argument("--map-size", type=int, default=11)
    ap.add_argument("--map-preset", type=int, default=3)
    ap.add_argument("--difficulty", type=int, default=1)
    ap.add_argument("--game-mode", type=int, default=1)
    ap.add_argument("--random-pairs", type=int, default=0,
                    help="also sample N random (start, dest) GetPath queries per player")
    ap.add_argument("--out", default="traces/pathfinder_probe.json")
    a = ap.parse_args()
    a.out = os.path.abspath(a.out)

    eng = Engine()
    orc = Oracle(eng)
    rt = eng.rt
    tribes = list(range(2, 18)) if a.all_tribes else None
    m = eng.new_match(opponents=15 if a.all_tribes else 1, map_size=a.map_size, seed=a.seed,
                      game_mode=a.game_mode, map_preset=a.map_preset, difficulty=a.difficulty,
                      tribes=tribes)
    m.start()
    while not m.is_over and m.turn < a.turns:
        m.step_ai()

    st = m.state
    gld = ret_obj(rt, st.call("get_GameLogicData"))
    version = ret_i32(rt, st.call("get_Version"))
    mp = ret_obj(rt, st.call("get_Map"))
    W = ret_i32(rt, mp.call("get_Width"))
    H = ret_i32(rt, mp.call("get_Height"))
    arr = ret_obj(rt, mp.call("get_Tiles"))
    tp = _arr_ptr(rt, arr)
    tiles = [tp[k] for k in range(W * H)]
    tile_obj = lambda x, y: Obj(rt, tiles[y * W + x], eng.TileData, root=False)

    PFS = rt.cls(GL, "", "PathFinderSettings")
    PF = rt.cls(GL, "", "PathFinder")
    TileData = eng.TileData
    get_path = PF.method_matching("GetPath", 5, ["MapData", None, None, None, "PathFinderSettings"])
    get_cost = TileData.method("GetMovementCost", 3)
    snap = orc.snapshot(m)

    out = {"seed": a.seed, "turn": int(m.turn), "version": version, "W": W, "H": H,
           "snapshot": snap, "players": {}}
    for pl in m.players():
        pid = m.player_id(pl)
        if pid == NATURE_PLAYER_ID:
            continue
        allowed = ret_obj(rt, gld.call("GetUnlockedMovements", pl))
        boxed = ret_obj(rt, PFS.call("CreateRouterSettings", pl, allowed, i32(version), st))
        settings = (C.c_uint8 * SETTINGS_SIZE).from_buffer_copy(
            (C.c_uint8 * SETTINGS_SIZE).from_address(rt.object_unbox(boxed.ptr)))

        edges = []
        for y in range(H):
            for x in range(W):
                for dx in (-1, 0, 1):
                    for dy in (-1, 0, 1):
                        if not (dx or dy):
                            continue
                        nx, ny = x + dx, y + dy
                        if not (0 <= nx < W and 0 <= ny < H):
                            continue
                        frm, to = tile_obj(x, y), tile_obj(nx, ny)
                        acc = ret_bool(rt, PF.call("IsTileAccessible", to, frm, settings))
                        cost = ret_i32(rt, rt.invoke(get_cost, to, [mp, frm, settings]))
                        edges.append([x, y, nx, ny, int(acc), cost])

        openers = [(t["x"], t["y"]) for t in snap["map_grid"]
                   if (t.get("improvement_details") or {}).get("type") in (8, 33, 39, 48, 51)]
        paths = []
        for s in openers:
            for d in openers:
                if s == d:
                    continue
                lst = ret_obj(rt, PF.call("GetPath", mp, coords(*s), coords(*d), i32(a.max_cost), settings,
                                          method=get_path))
                pts = orc.read_list(lst.ptr) if lst else None
                paths.append({"from": s, "to": d, "path": pts})
        import random
        rng = random.Random(a.seed * 7 + pid)
        rand_paths = []
        for _ in range(a.random_pairs):
            s = (rng.randrange(W), rng.randrange(H))
            d = (rng.randrange(W), rng.randrange(H))
            if s == d:
                continue
            lst = ret_obj(rt, PF.call("GetPath", mp, coords(*s), coords(*d), i32(a.max_cost), settings,
                                      method=get_path))
            pts = orc.read_list(lst.ptr) if lst else None
            rand_paths.append({"from": s, "to": d, "path": pts})
        out["players"][pid] = {"edges": edges, "paths": paths, "random_paths": rand_paths}
        print("player %d: %d edges, %d opener paths" % (pid, len(edges), len(paths)))

    with open(a.out, "w") as fh:
        json.dump(out, fh)
    print("wrote", a.out)


if __name__ == "__main__":
    main()
