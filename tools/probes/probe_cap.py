import sys, os, ctypes as C
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from polyheadless.game import Engine, _arr_ptr
from polyheadless.runtime import Obj, i32, ret_i32, ret_obj, ret_u32
eng = Engine(); rt = eng.rt
IOFF = {n: rt.field_get_offset(rt.cls("GameLogicAssembly.dll","","ImprovementState").field(n))
        for n in ("type","owner","founder","level","founded","population","production","borderSize")}

def look(label, use_gsu):
    m = eng.new_match(opponents=1, map_size=11, seed=2024, generate_map=False)
    if use_gsu:
        eng.GameStateUtils.call("GenerateMap", m.state)
    else:
        g = eng.MapGenerator.new()
        mgs = ret_obj(rt, ret_obj(rt, m.state.call("get_Settings")).call("GetMapGeneratorSettings"))
        rt.invoke(eng._m_genseed, g, [i32(2024), m.state, mgs, None])
    print("== %s" % label)
    print("   CurrentUnitId=%d ownedTiles=%d" % (
        ret_u32(rt, m.state.call("get_CurrentUnitId")), 0))
    mp = ret_obj(rt, m.state.call("get_Map"))
    arr = ret_obj(rt, mp.call("get_Tiles")); n = rt.array_length(arr.ptr); p=_arr_ptr(rt,arr)
    owned = 0
    for k in range(n):
        t = p[k]
        if C.c_uint8.from_address(t+eng.TOFF["owner"]).value: owned += 1
        c = C.c_uint8.from_address(t+eng.TOFF["capitalOf"]).value
        if not c: continue
        imp = C.c_void_p.from_address(t+eng.TOFF["improvement"]).value
        info = "None"
        if imp:
            info = " ".join("%s=%d" % (f, C.c_int32.from_address(imp+o).value
                            if f in ("type",) else C.c_uint16.from_address(imp+o).value
                            if f in ("level","founded","production","borderSize") else
                            C.c_uint8.from_address(imp+o).value) for f, o in IOFF.items())
        print("   capital tile %d (of player %d): owner=%d improvement: %s" % (
            k, c, C.c_uint8.from_address(t+eng.TOFF["owner"]).value, info))
    print("   ownedTiles=%d" % owned)
    m.start()
    units = sum(1 for k in range(n)
                if C.c_void_p.from_address(p[k]+eng.TOFF["<unit>k__BackingField"]).value)
    print("   after StartMatch: units=%d CurrentUnitId=%d" % (
        units, ret_u32(rt, m.state.call("get_CurrentUnitId"))))

look("GameStateUtils.GenerateMap", True)
look("MapGenerator.GenerateWithSeed", False)
