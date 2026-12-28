import sys, os, ctypes as C
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from polyheadless.game import Engine, GL
from polyheadless.runtime import (Obj, i32, out, ret_i32, ret_obj, Il2CppError,
                                  ARRAY_DATA_OFFSET)
eng = Engine(); rt = eng.rt
V = eng.game_version

def ser(o, v=V):
    ms = eng.MemoryStream.new(argc=0); bw = eng.BinaryWriter.new(ms, argc=1)
    o.call("Serialize", bw, i32(v)); bw.call("Flush")
    a = ret_obj(rt, ms.call("ToArray")); n = rt.array_length(a.ptr)
    return bytes((C.c_uint8 * n).from_address(a.ptr + ARRAY_DATA_OFFSET))

def deser(cls, blob, v=V, ctor_args=()):
    ms = eng.MemoryStream.new(eng.byte_array(blob), argc=1)
    br = eng.BinaryReader.new(ms, argc=1)
    o = cls.new(*ctor_args, argc=len(ctor_args))
    o.call("Deserialize", br, i32(v))
    return o

def trip(label, obj, cls, ctor_args=()):
    try:
        b = ser(obj)
    except Il2CppError as e:
        print("  %-16s SERIALIZE FAIL %s" % (label, str(e).splitlines()[0][:60])); return
    try:
        o2 = deser(cls, b, ctor_args=ctor_args)
        b2 = ser(o2)
        print("  %-16s %4d bytes  round-trip identical=%s" % (label, len(b), b == b2))
    except Il2CppError as e:
        print("  %-16s %4d bytes  DESER FAIL %s" % (label, len(b), str(e).splitlines()[0][:60]))

m = eng.new_match(opponents=1, map_size=11, seed=42)
m.start()
for _ in range(200):
    if m.is_over or m.turn >= 4: break
    m.step_ai()

st = m.state
trip("GameSettings", ret_obj(rt, st.call("get_Settings")), eng.GameSettings)
MapData = rt.cls(GL, "", "MapData")
trip("MapData", ret_obj(rt, st.call("get_Map")), MapData)
plist = ret_obj(rt, st.call("get_PlayerStates"))
p0 = ret_obj(rt, plist.call("get_Item", i32(0)))
trip("PlayerState", p0, eng.PlayerState)
trip("GameState", st, eng.GameState)

print("\n-- empty GameState --")
trip("empty GameState", eng.GameState.new(), eng.GameState)

print("\n-- lobby GameState (no map) --")
m2 = eng.new_match(opponents=1, map_size=11, seed=5, generate_map=False)
trip("lobby GameState", m2.state, eng.GameState)
