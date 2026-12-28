"""Measure deterministic lost-city resource placement and continent modifiers."""
import ctypes as C
import json
import sys
from pathlib import Path
from oracle_fixture import Fixture,GL,ret_obj,i32,enum,u8,coords,boolean
from polyheadless.runtime import ret_f32,ret_u32
root=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(root/"tools/calib"))
from parity_cases import records
path=root/"traces/tribes/g3_pangea_crazy_v23.jsonl"
with path.open() as stream: settings=json.loads(next(stream))
for r,tiles,players,snapshot in records(path):
    if r["seq"]==22739:break
f=Fixture(snapshot,settings);f.hydrate(tiles,players);rt=f.rt
wc=rt.cls(GL,"","WorldContinent")
resource_method=wc.method_matching("GetModifier",1,["Resource"])
resources=ret_obj(rt,f.eng.gld.call("GetAllResources"))
resource_ids=[]
for i in range(C.c_int32.from_address(resources.ptr+24).value):
    resource=ret_obj(rt,resources.call("get_Item",i32(i)))
    resource_ids.append(resource.get("idx",C.c_int32))
rows=[]
for pid,p in players.items():
    if pid==255:continue
    continent=wc.new();f.roots.append(continent)
    continent.call("SetPlayer",f.match.player(pid),i32(123),boolean(False))
    rows.append({"player":pid,"tribe":p["tribe_id"],"climate":continent.get("climate",C.c_int32),
        "modifiers":{str(rid):ret_f32(rt,continent.call("GetModifier",enum(rid),method=resource_method)) for rid in resource_ids}})
near=[]
for y in range(7,12):
    for x in range(2,7):
        tile=f.tiles[y*f.width+x];continent=tile.get_obj("continent")
        near.append({"x":x,"y":y,"climate":tile.get("climate",C.c_int32),"continent":continent.get("climate",C.c_int32) if continent else None,
            "modifiers":{str(rid):ret_f32(rt,continent.call("GetModifier",enum(rid),method=resource_method)) for rid in resource_ids} if continent else None})
neighbors=ret_obj(rt,rt.cls(GL,"","MapDataExtensions").call("GetTileNeighbors",f.map,coords(4,9)))
neighbor_coords=[]
for i in range(C.c_int32.from_address(neighbors.ptr+24).value):
    tile=ret_obj(rt,neighbors.call("get_Item",i32(i)))
    ptr=tile._faddr("coordinates")
    neighbor_coords.append([C.c_int32.from_address(ptr).value,C.c_int32.from_address(ptr+4).value])
rng=f.state.get_obj("randomHash")
hashes=[]
for y in range(7,12):
    for x in range(2,7):
        hashes.append({"x":x,"y":y,"value":ret_f32(rt,rng.call("Value",i32(x),i32(y))),
            "values":[ret_f32(rt,rng.call("Value",i32(x),i32(y),i32(n))) for n in range(10)],
            "selection":[int(C.c_int32.from_address(rt.object_unbox(rng.call("Range",i32(0),i32(n),i32(x),i32(y),i32(10)))).value) for n in (1,2,3)]})
out={"resources":resource_ids,"tribes":rows,"near":near,"neighbors":neighbor_coords,"hashes":hashes}
(root/"reports/resource_modifiers_probe.json").write_text(json.dumps(out,indent=2))
print("saved resource modifiers, hashes and neighbor order",neighbor_coords)
