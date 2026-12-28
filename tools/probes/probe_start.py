import sys, os, ctypes as C
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from polyheadless.game import Engine, _arr_ptr
from polyheadless.runtime import Obj, i32, ret_i32, ret_obj, ret_u8
eng = Engine(); rt = eng.rt
soff = rt.field_get_offset(eng.PlayerState.field("startTile"))
print("PlayerState.startTile offset =", hex(soff))

def show(label, use_gsu):
    m = eng.new_match(opponents=1, map_size=11, seed=2024, generate_map=False)
    if use_gsu:
        eng.GameStateUtils.call("GenerateMap", m.state)
    else:
        g = eng.MapGenerator.new()
        mgs = ret_obj(rt, ret_obj(rt, m.state.call("get_Settings")).call("GetMapGeneratorSettings"))
        rt.invoke(eng._m_genseed, g, [i32(2024), m.state, mgs, None])
    caps = {}
    mp = ret_obj(rt, m.state.call("get_Map"))
    arr = ret_obj(rt, mp.call("get_Tiles")); n = rt.array_length(arr.ptr); p=_arr_ptr(rt,arr)
    w = ret_i32(rt, mp.call("get_Width"))
    for k in range(n):
        c = C.c_uint8.from_address(p[k]+eng.TOFF["capitalOf"]).value
        if c: caps[c] = (k % w, k // w)
    print("  %s capitals=%s" % (label, caps))
    for pl in m.players():
        pid = m.player_id(pl)
        if pid == 255: continue
        x = C.c_int32.from_address(pl.ptr + soff).value
        y = C.c_int32.from_address(pl.ptr + soff + 4).value
        print("     player %d startTile=(%d,%d)" % (pid, x, y))
    return m, caps, soff

show("GenerateMap        ", True)
m, caps, soff = show("GenerateWithSeed   ", False)
# patch startTile from capitals and see if StartMatch spawns units
for pl in m.players():
    pid = m.player_id(pl)
    if pid in caps:
        C.c_int32.from_address(pl.ptr + soff).value = caps[pid][0]
        C.c_int32.from_address(pl.ptr + soff + 4).value = caps[pid][1]
m.start()
mp = ret_obj(rt, m.state.call("get_Map"))
arr = ret_obj(rt, mp.call("get_Tiles")); n = rt.array_length(arr.ptr); p=_arr_ptr(rt,arr)
units = sum(1 for k in range(n)
            if C.c_void_p.from_address(p[k]+eng.TOFF["<unit>k__BackingField"]).value)
print("  after patching startTile + StartMatch: units =", units)
