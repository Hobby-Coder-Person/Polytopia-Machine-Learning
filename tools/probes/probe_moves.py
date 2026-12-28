import sys, os, ctypes as C
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from polyheadless.game import Engine, coords, WorldCoords, _arr_ptr
from polyheadless.runtime import Obj, i32, u8, ret_i32, ret_obj, Il2CppError
eng = Engine(); rt = eng.rt
m = eng.new_match(opponents=1, map_size=11, seed=2024); m.start()
p = m.current_player(); pid = m.player_id(p)
units = m.units_of(pid)
print("units for pid=%d: %d" % (pid, len(units)))
mo = eng.PathFinder.method("GetMoveOptions", 4)
for u, ux, uy in units:
    unit = Obj(rt, u)
    ud = unit.get_obj("UnitData")
    mv = ud.get("movement", C.c_int32)
    rng = ud.get("range", C.c_int32)
    moved = C.c_uint8.from_address(u + eng.UOFF["moved"]).value
    print("  unit@(%d,%d) type=%d movement=%d range=%d moved=%d" % (
        ux, uy, C.c_int32.from_address(u + eng.UOFF["type"]).value, mv, rng, moved))
    for cost in (1, 2, 3, 4, 6, 8):
        try:
            opts = ret_obj(rt, rt.invoke(mo, None, [m.state, coords(ux,uy), i32(cost), unit]))
            n = ret_i32(rt, opts.call("get_Count")) if opts else 0
            tiles=[]
            for k in range(n):
                box = ret_obj(rt, opts.call("get_Item", i32(k)))
                wc = WorldCoords(); C.memmove(C.byref(wc), rt.object_unbox(box.ptr), 8)
                tiles.append((wc.x, wc.y))
            print("     maxCost=%d -> %d options %s" % (cost, n, tiles[:8]))
        except Il2CppError as e:
            print("     maxCost=%d -> ERR %s" % (cost, str(e).splitlines()[0][:50]))
