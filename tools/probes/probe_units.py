import sys, os, ctypes as C
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from polyheadless.game import Engine, _arr_ptr
from polyheadless.runtime import Obj, i32, ret_i32, ret_obj
eng = Engine(); rt = eng.rt
m = eng.new_match(opponents=1, map_size=11, seed=2024)
print("before start:")
def dump(tag):
    mp = ret_obj(rt, m.state.call("get_Map"))
    arr = ret_obj(rt, mp.call("get_Tiles")); n = rt.array_length(arr.ptr)
    p = _arr_ptr(rt, arr)
    found = []
    for k in range(n):
        u = C.c_void_p.from_address(p[k] + eng.TOFF["<unit>k__BackingField"]).value
        if u:
            found.append((k, C.c_uint8.from_address(u + eng.UOFF["owner"]).value,
                          C.c_int32.from_address(u + eng.UOFF["type"]).value,
                          C.c_int32.from_address(u + eng.UOFF["coordinates"]).value,
                          C.c_int32.from_address(u + eng.UOFF["coordinates"]+4).value))
    print("  %s: %d units -> %s" % (tag, len(found), found))
dump("pre-start")
ok, err = m.start(); print("start ok=%s err=%r phase=%d" % (ok, err, m.phase))
dump("post-start")
print("UOFF:", eng.UOFF)
print("units_of(1):", len(m.units_of(1)), " units_of(2):", len(m.units_of(2)))
print("current player id:", m.player_id(m.current_player()))
