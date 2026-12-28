import sys, os, ctypes as C
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from polyheadless.game import Engine, GL
from polyheadless.runtime import (Obj, i32, u8, out, ret_i32, ret_bool, ret_obj,
                                  Il2CppError, ARRAY_DATA_OFFSET)

eng = Engine(); rt = eng.rt
SH = rt.cls(GL, "", "SerializationHelpers")


def ser(state, version):
    ms = eng.MemoryStream.new(argc=0)
    bw = eng.BinaryWriter.new(ms, argc=1)
    state.call("Serialize", bw, i32(version))
    bw.call("Flush")
    arr = ret_obj(rt, ms.call("ToArray"))
    n = rt.array_length(arr.ptr)
    return bytes((C.c_uint8 * n).from_address(arr.ptr + ARRAY_DATA_OFFSET))


m = eng.new_match(opponents=1, map_size=11, seed=42)
m.start()
k = 0
while not m.is_over and m.turn < 6:
    m.step_ai(); k += 1
    if k > 2000: break
blob = ser(m.state, eng.game_version)
print("blob=%d bytes head=%s" % (len(blob), blob[:16].hex()))
print("state.Version=%d Seed=%d turn=%d" % (
    ret_i32(rt, m.state.call("get_Version")),
    ret_i32(rt, m.state.call("get_Seed")), m.turn))

variants = {}

# V1: plain Deserialize over the whole blob
def v1():
    ms = eng.MemoryStream.new(eng.byte_array(blob), argc=1)
    br = eng.BinaryReader.new(ms, argc=1)
    st = eng.GameState.new()
    st.call("Deserialize", br, i32(eng.game_version))
    return st

# V2: SerializationHelpers.ReadVersion first, then Deserialize with it
def v2():
    ms = eng.MemoryStream.new(eng.byte_array(blob), argc=1)
    br = eng.BinaryReader.new(ms, argc=1)
    v = ret_i32(rt, SH.call("ReadVersion", br))
    st = eng.GameState.new()
    st.call("Deserialize", br, i32(v))
    return st, v

# V3: skip 4 bytes, deserialize with game_version
def v3():
    ms = eng.MemoryStream.new(eng.byte_array(blob[4:]), argc=1)
    br = eng.BinaryReader.new(ms, argc=1)
    st = eng.GameState.new()
    st.call("Deserialize", br, i32(eng.game_version))
    return st

for name, fn in (("V1 plain", v1), ("V2 ReadVersion", v2), ("V3 skip4", v3)):
    try:
        r = fn()
        st, v = (r if isinstance(r, tuple) else (r, None))
        b2 = ser(st, eng.game_version)
        print("  %-16s OK  version=%s  identical=%s (%d vs %d bytes)"
              % (name, v, b2 == blob, len(b2), len(blob)))
    except Il2CppError as e:
        print("  %-16s FAIL %s" % (name, str(e).splitlines()[0][:70]))

print("\n== PeekVersion (int32 out param, proper buffer) ==")
vb = C.c_int32(0)
try:
    okp = ret_bool(rt, SH.call("PeekVersion", eng.byte_array(blob), vb))
    print("   PeekVersion ->", okp, vb.value)
except Il2CppError as e:
    print("   PeekVersion failed:", str(e).splitlines()[0][:70])

print("\n== command-stack persistence ==")
cs = ret_obj(rt, m.state.call("GetCommandStack"))
if cs:
    n = rt.array_length(cs.ptr)
    print("   GetCommandStack -> %d bytes" % n)
print("   HasQueuedCommands ->", ret_bool(rt, m.state.call("HasQueuedCommands")))
