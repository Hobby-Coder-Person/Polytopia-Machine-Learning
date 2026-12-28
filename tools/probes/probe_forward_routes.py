"""Inspect and query the reflected route-network helper on recorded states."""
import ctypes as C
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "calib"))
from parity_cases import records
from oracle_fixture import Fixture, GL, ret_obj, i32, u8, boolean
from polyheadless.runtime import Class

root = Path(__file__).resolve().parents[2]
trace, seq = sys.argv[1], int(sys.argv[2])
with (root/trace).open() as stream:
    r=next(json.loads(line) for line in stream if json.loads(line)['case']==seq)
snap=r['expected']
tiles={(t['x'],t['y']):t for t in snap['map_grid']};players={p['id']:p for p in snap['players']}
(root/f'reports/forward_routes_{seq}_snapshot.json').write_text(json.dumps(snap))
f = Fixture(snap)
f.hydrate(tiles, players)
rt = f.rt
extensions = rt.cls(GL, "", "MapDataExtensions")
helper = extensions.method("<UpdateRoutes>g__FindPathBetweenRouters|25_0", 5)
ty = ret_obj(rt, rt.type_get_object(rt.method_get_param(helper, 4)))
element = ret_obj(rt, ty.call("GetElementType"))
closure = Class(rt, rt.class_from_system_type(element.ptr))

def fields(cls):
    it = C.c_void_p()
    result = []
    while True:
        field = rt.class_get_fields(cls.ptr, C.byref(it))
        if not field:
            return result
        result.append((rt.field_get_name(field).decode(), rt.type_get_name(rt.field_get_type(field)).decode(), rt.field_get_offset(field)))

print("closure", closure.name, "value", rt.class_is_valuetype(closure.ptr), "size", rt.class_instance_size(closure.ptr), fields(closure), flush=True)
relation_dict = f.match.player(1).get_obj("relations")
print("relations", fields(relation_dict.cls), flush=True)
entry_field = relation_dict.cls.field("_entries")
array_type = ret_obj(rt, rt.type_get_object(rt.field_get_type(entry_field)))
entry_type = ret_obj(rt, array_type.call("GetElementType"))
entry_cls = Class(rt, rt.class_from_system_type(entry_type.ptr))
print("entry", fields(entry_cls), "size", rt.class_instance_size(entry_cls.ptr), flush=True)
context = rt.object_new(closure.ptr)
from polyheadless.runtime import Obj, ret_bool
context = Obj(rt, context, closure)
context.set("gameState", f.state)
changed = rt.class_of_type(rt.field_get_type(closure.field("changedTiles"))).new()
context.set("changedTiles", changed)
terrain_list_type = rt.class_of_type(rt.field_get_type(closure.field("allowedTerrain")))
scratch = terrain_list_type.new()
context.set("allowedTerrain", scratch)
gd = json.loads((root / "gamedata/GameLogicData28.json").read_text())
openers = {v["idx"] for v in gd["improvementData"].values() if v.get("routes")}
for t in f.tiles:
    t.set("hasRoute", boolean(False))
out = []
for pid in sorted(players):
    player = f.match.player(pid)
    allowed = ret_obj(rt, f.eng.gld.call("GetUnlockedMovements", player))
    if pid == 16:
        print("allowed 16", [ret_obj(rt,allowed.call("get_Item",i32(n))).get("idx", C.c_int32) for n in range(C.c_int32.from_address(allowed.ptr+24).value)], flush=True)
    nodes = [(k, t) for k,t in tiles.items() if t["owner"] == pid and (t.get("improvement_details") or {}).get("type") in openers | {1}]
    nodes.sort(key=lambda v: (v[0][1],v[0][0]))
    for i,(src,st) in enumerate(nodes):
        for destination,destination_tile in nodes[i+1:]:
            src,st = nodes[i]
            dst,dt = destination,destination_tile
            if "--reverse" in sys.argv:
                src, dst, st, dt = dst, src, dt, st
            if st["improvement_details"]["type"] == dt["improvement_details"]["type"] == 1:
                continue
            changed.call("Clear")
            payload = (C.c_uint8 * 24).from_address(context.ptr+16)
            ok = ret_bool(rt, rt.invoke(helper, None, [f.tiles[src[1]*f.width+src[0]], f.tiles[dst[1]*f.width+dst[0]], allowed, player, payload]))
            path = []
            for n in range(int(C.c_int32.from_address(changed.ptr+0x18).value)):
                tile = ret_obj(rt, changed.call("get_Item", i32(n)))
                xy = tile._faddr("coordinates")
                path.append([C.c_int32.from_address(xy).value,C.c_int32.from_address(xy+4).value])
            out.append({"pid":pid,"from":src,"to":dst,"ok":ok,"tiles":path,
                        "allowed": [ret_obj(rt,scratch.call("get_Item",i32(n))).get("idx",C.c_int32) for n in range(C.c_int32.from_address(scratch.ptr+24).value)]})
            if pid == 16 and src == (22,22) and dst == (24,22):
                allowed_now = [ret_obj(rt,scratch.call("get_Item",i32(n))).get("idx", C.c_int32) for n in range(C.c_int32.from_address(scratch.ptr+24).value)]
                box = ret_obj(rt,rt.cls(GL,"","PathFinderSettings").call("CreateRouterSettings",player,scratch,i32(123),f.state))
                settings = (C.c_uint8*56).from_address(rt.object_unbox(box.ptr))
                print("pair terrain",allowed_now,"settings",list(settings),flush=True)
                for x1,x2 in ((22,23),(23,24),(22,24)):
                    origin = f.tiles[22*f.width+x1]
                    target = f.tiles[22*f.width+x2]
                    print("edge",x1,x2,"accessible",ret_bool(rt,rt.cls(GL,"","PathFinder").call("IsTileAccessible",target,origin,settings)),"cost",ret_obj(rt,target.call("GetMovementCost",f.map,origin,settings)).ptr,flush=True)
                target, origin = f.tiles[22*f.width+24], f.tiles[22*f.width+23]
                origin.call("SetUnit",None)
                for tribe in (17,2):
                    player.set("tribe",i32(tribe))
                    print("edge without unit tribe",tribe,ret_bool(rt,rt.cls(GL,"","PathFinder").call("IsTileAccessible",target,origin,settings)),flush=True)
                player.set("tribe",i32(17))
                for name in ("shouldFollowTransportPaths","isRequiredToUsePortToGoIntoWater","shouldAllowOldRoutes"):
                    off = rt.field_get_offset(rt.cls(GL,"","PathFinderSettings").field(name))-16
                    old=settings[off]
                    settings[off]=0
                    print("edge setting",name,ret_bool(rt,rt.cls(GL,"","PathFinder").call("IsTileAccessible",target,origin,settings)),flush=True)
                    settings[off]=old
(root / f"reports/forward_routes_{seq}{'_reverse' if '--reverse' in sys.argv else ''}.json").write_text(json.dumps(out,indent=2))
print("saved",len(out),"pair queries",flush=True)
