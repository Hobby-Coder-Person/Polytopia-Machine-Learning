"""Query bridge orientation for every combination of cardinal land anchors."""
import itertools
import json
from pathlib import Path
from oracle_fixture import Fixture, enum, i32, ret_i32

root = Path(__file__).resolve().parents[2]
snapshot = next(json.loads(l)["snapshot"] for l in (root/"traces/holdout_v22.jsonl").open()
                if json.loads(l)["kind"] == "init")
f = Fixture(snapshot)
tile = f.tiles[5*f.width+5]
tile.set("terrain", enum(1))
tile.set("owner", __import__("ctypes").c_uint8(1))
tile.call("SetImprovement", None)
directions = [(0,-1),(1,0),(0,1),(-1,0)]
rows = []
for land in itertools.product((False,True), repeat=4):
    for (dx,dy),is_land in zip(directions,land):
        t = f.tiles[(5+dy)*f.width+5+dx]
        t.set("terrain", enum(3 if is_land else 1))
        t.call("SetImprovement", None)
    direction = ret_i32(f.rt,tile.call("GetPossibleBridgeDirection",f.state,f.match.player(1)))
    rows.append({"north":land[0],"east":land[1],"south":land[2],"west":land[3],"direction":direction})
for terrain in range(1,8):
    for dx,dy in directions:
        f.tiles[(5+dy)*f.width+5+dx].set("terrain",enum(terrain if dx else 1))
    rows.append({"east_west_terrain":terrain,"direction":ret_i32(f.rt,tile.call("GetPossibleBridgeDirection",f.state,f.match.player(1)))})
(root/"reports/bridge_probe.json").write_text(json.dumps(rows,indent=2))
print(rows)
