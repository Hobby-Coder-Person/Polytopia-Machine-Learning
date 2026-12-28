import sys, os, ctypes as C
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from polyheadless.game import Engine, GL
from polyheadless.runtime import (Obj, i32, out, ret_i32, ret_u32, ret_bool,
                                  ret_obj, ret_str, Il2CppError, ARRAY_DATA_OFFSET)
eng = Engine(); rt = eng.rt
GSS = rt.cls(GL, "", "GameStateSummary")
m = eng.new_match(opponents=1, map_size=11, seed=42)
m.start()
k = 0
while not m.is_over and m.turn < 6:
    m.step_ai(); k += 1
    if k > 2000: break
blob = m.serialize()
print("blob=%d bytes turn=%d hash=%d" % (len(blob), m.turn, m.state_hash()))
mth = GSS.method("FromGameStateByteArray", 3)
print("params:", [rt.type_get_name(rt.method_get_param(mth, i)).decode() for i in range(3)])
summ, gs = out(), out()
ok = ret_bool(rt, rt.invoke(mth, None, [eng.byte_array(blob), summ, gs]))
print("FromGameStateByteArray ->", ok)
if ok and gs.value:
    st = Obj(rt, gs.value)
    print("   loaded GameState:", st)
    print("   Version=%d Turn=%d Players=%d Phase=%d" % (
        ret_i32(rt, st.call("get_Version")), ret_u32(rt, st.call("get_CurrentTurn")),
        ret_i32(rt, st.call("get_PlayerCount")), ret_i32(rt, st.call("get_CurrentState"))))
    s = Obj(rt, summ.value)
    print("   summary: name=%r turn=%d map=%dx%d" % (
        rt.to_str(s.call("get_GameName")), ret_u32(rt, s.call("get_CurrentTurn")),
        ret_i32(rt, s.call("get_MapWidth")), ret_i32(rt, s.call("get_MapHeight"))))
    ms = eng.MemoryStream.new(argc=0); bw = eng.BinaryWriter.new(ms, argc=1)
    st.call("Serialize", bw, i32(eng.game_version)); bw.call("Flush")
    a = ret_obj(rt, ms.call("ToArray")); n = rt.array_length(a.ptr)
    b2 = bytes((C.c_uint8 * n).from_address(a.ptr + ARRAY_DATA_OFFSET))
    print("   re-serialized=%d bytes identical=%s" % (len(b2), b2 == blob))
