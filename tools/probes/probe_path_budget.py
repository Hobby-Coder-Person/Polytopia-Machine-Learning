"""Observe movement-budget rounding through public GetPath in a narrow corridor.

The synthetic city is only a path-cost input, not a legal city-placement test.
An ordinary recorded legal route regression lives in polysharp/tests/fixtures.
"""
import ctypes as C
import json
from pathlib import Path
from oracle_fixture import Fixture, coords, enum, u8, i32, boolean, ret_obj, ret_i32
from polyheadless.oracle import Oracle

root = Path(__file__).resolve().parents[2]
snapshot = next(json.loads(l)["snapshot"] for l in (root/"traces/holdout_v22.jsonl").open()
                if json.loads(l)["kind"] == "init")
f = Fixture(snapshot)
rt = f.rt
p = f.match.player(1)
for t in f.tiles:
    t.set("terrain",enum(4))
    t.call("SetImprovement",None)
    t.call("SetUnit",None)
    t.call("set_HasRoad",boolean(False))
    t.set("owner",u8(1))
    t.set("hasRoute",boolean(False))
    t.set("hadRoute",boolean(False))
    lst = t.get_obj("explorers")
    lst.call("Clear")
    lst.call("Add",u8(1))
for x in range(1,8):
    f.tiles[5*f.width+x].set("terrain",enum(1))
allowed = ret_obj(rt,f.eng.gld.call("GetUnlockedMovements",p))
allowed.call("Clear")
allowed.call("Add",ret_obj(rt,f.eng.gld.call("GetTerrainData",enum(1))))
pfs = rt.cls("GameLogicAssembly.dll","","PathFinderSettings")
box = ret_obj(rt,pfs.call("CreateRouterSettings",p,allowed,i32(123),f.state))
settings = (C.c_uint8*56).from_buffer_copy((C.c_uint8*56).from_address(rt.object_unbox(box.ptr)))
pf = rt.cls("GameLogicAssembly.dll","","PathFinder")
method = pf.method_matching("GetPath",5,["MapData",None,None,None,"PathFinderSettings"])
oracle = Oracle(f.eng)
out = {"game_version":123,"movement_budget":5,"cases":[]}
for city in (False,True):
    if city:
        improvement = f.improvement_cls.new()
        improvement.set("type",enum(1))
        f.roots.append(improvement)
        f.tiles[5*f.width+4].call("SetImprovement",improvement)
    for dest in (6,7):
        result = ret_obj(rt,pf.call("GetPath",f.map,coords(1,5),coords(dest,5),i32(5),settings,method=method))
        path = oracle.read_list(result.ptr) if result else None
        cost = 0
        for x in range(2,dest+1):
            cost += ret_i32(rt,f.tiles[5*f.width+x].call("GetMovementCost",f.map,f.tiles[5*f.width+x-1],settings))
        out["cases"].append({"city":city,"dest":dest,"cost_tenths":cost,"path":path})
(root/"reports/path_budget_probe.json").write_text(json.dumps(out,indent=2))
print(json.dumps(out))
