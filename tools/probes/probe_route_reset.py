"""Observe route reset, path marking, and movement costs separately."""
import ctypes as C
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "calib"))
from parity_cases import records
from oracle_fixture import Fixture, GL, ret_obj, ret_i32, i32
from polyheadless.runtime import Class, Obj, ret_bool
root=Path(__file__).resolve().parents[2]
r,tiles,players,snap=next(v for v in records(root/"traces/tribes/g1_continents_normal.jsonl") if v[0]["seq"]==15020)
f=Fixture(snap);f.hydrate(tiles,players);rt=f.rt
ex=rt.cls(GL,"","MapDataExtensions");method=ex.method("<UpdateRoutes>g__FindPathBetweenRouters|25_0",5)
ty=ret_obj(rt,rt.type_get_object(rt.method_get_param(method,4)))
cl=Class(rt,rt.class_from_system_type(ret_obj(rt,ty.call("GetElementType")).ptr))
ctx=Obj(rt,rt.object_new(cl.ptr),cl)
ctx.set("gameState",f.state)
changed=rt.class_of_type(rt.field_get_type(cl.field("changedTiles"))).new();ctx.set("changedTiles",changed)
scratch=rt.class_of_type(rt.field_get_type(cl.field("allowedTerrain"))).new();ctx.set("allowedTerrain",scratch)
player=f.match.player(16);allowed=ret_obj(rt,f.eng.gld.call("GetUnlockedMovements",player))
box=ret_obj(rt,rt.cls(GL,"","PathFinderSettings").call("CreateRouterSettings",player,allowed,i32(123),f.state))
settings=(C.c_uint8*56).from_address(rt.object_unbox(box.ptr))
def at(x,y):return f.tiles[y*f.width+x]
def observe(stage):
    print(stage,"changed",ret_i32(rt,changed.call("get_Count")),
          [(x,y,at(x,y).get("hasRoute",C.c_uint8),at(x,y).get("hadRoute",C.c_uint8),ret_i32(rt,at(x,y).call("GetMovementCost",f.map,at(21,8),settings)))
           for x,y in ((21,8),(21,9),(21,10),(21,11),(22,9),(22,10),(23,10),(23,11))],flush=True)
    pf=rt.cls(GL,"","PathFinder")
    print("edges",[(src,ret_bool(rt,pf.call("IsTileAccessible",at(23,11),at(*src),settings)),ret_i32(rt,at(23,11).call("GetMovementCost",f.map,at(*src),settings))) for src in ((22,10),(23,10),(22,11),(23,12))],flush=True)
    print("route-entry",[(src,ret_i32(rt,at(21,9).call("GetMovementCost",f.map,at(*src),settings))) for src in ((21,8),(22,10),(22,9))],flush=True)
observe("before")
ex.call("ResetRoutes",f.map,changed)
observe("reset")
for src,dst in (((21,8),(21,11)),((21,8),(23,11)),((21,11),(23,11))):
    ok=ret_bool(rt,rt.invoke(method,None,[at(*src),at(*dst),allowed,player,(C.c_uint8*24).from_address(ctx.ptr+16)]))
    observe(f"pair {src} {dst} {ok}")
