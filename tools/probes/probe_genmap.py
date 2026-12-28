import sys, os, ctypes as C
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from polyheadless.game import Engine, _arr_ptr
from polyheadless.runtime import Obj, i32, ret_i32, ret_obj
eng = Engine(); rt = eng.rt

def build(seed, use_gsu):
    m = eng.new_match(opponents=1, map_size=11, seed=seed, generate_map=False)
    if use_gsu:
        eng.GameStateUtils.call("GenerateMap", m.state)
    else:
        g = eng.MapGenerator.new()
        mgs = ret_obj(rt, ret_obj(rt, m.state.call("get_Settings")).call("GetMapGeneratorSettings"))
        rt.invoke(eng._m_genseed, g, [i32(seed), m.state, mgs, None])
    m.start()
    mp = ret_obj(rt, m.state.call("get_Map"))
    arr = ret_obj(rt, mp.call("get_Tiles")); n = rt.array_length(arr.ptr)
    p = _arr_ptr(rt, arr)
    sig = []; units = 0; caps = 0
    for k in range(n):
        t = p[k]
        sig.append(C.c_int32.from_address(t + eng.TOFF["terrain"]).value)
        if C.c_void_p.from_address(t + eng.TOFF["<unit>k__BackingField"]).value: units += 1
        if C.c_uint8.from_address(t + eng.TOFF["capitalOf"]).value: caps += 1
    return tuple(sig), units, caps

for use_gsu, label in ((True, "GameStateUtils.GenerateMap"), (False, "MapGenerator.GenerateWithSeed")):
    res = [build(2024, use_gsu) for _ in range(3)]
    print("%-32s terrain-identical=%-5s units=%s capitals=%s" % (
        label, len({r[0] for r in res}) == 1, [r[1] for r in res], [r[2] for r in res]))
