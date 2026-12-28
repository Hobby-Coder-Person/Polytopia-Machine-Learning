import sys, os, ctypes as C
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from polyheadless.game import Engine, GL
from polyheadless.runtime import Obj, i32, u16, out, ret_i32, ret_u16, ret_bool, ret_obj
eng = Engine(); rt = eng.rt
AMU = rt.cls(GL, "", "ActionManagerUtils")

m = eng.new_match(opponents=1, map_size=11, seed=42, game_mode=1); m.start()
for _ in range(300):
    if m.is_over or m.turn >= 5: break
    m.step_ai()
blob = m.serialize()

def manual(match, cmd, fixup=True):
    st = match.state
    cmd.call("Execute", st)
    stack = ret_obj(rt, st.call("get_ActionStack"))
    acts, guard = [], 0
    while ret_i32(rt, stack.call("get_Count")) > 0 and guard < 1000:
        cnt = ret_i32(rt, stack.call("get_Count"))
        acts.append(ret_obj(rt, stack.call("get_Item", i32(cnt-1))).cls.name)
        AMU.call("SimulateAction", st); guard += 1
    if fixup:
        cs = ret_obj(rt, st.call("get_CommandStack"))
        cs.call("Add", cmd)
        st.call("set_CurrentCommand", u16(ret_i32(rt, cs.call("get_Count"))))
    return acts

ok_all = True
for trial in range(6):
    A = eng.load_match(blob); B = eng.load_match(blob)
    pa = A.current_player(); ca = A.ai_move(pa) or A.ai_end_command(pa)
    pb = B.current_player(); cb = B.ai_move(pb) or B.ai_end_command(pb)
    if ca is None: break
    A.execute(ca)
    acts = manual(B, cb)
    ba, bb = A.serialize(), B.serialize()
    same = ba == bb
    ok_all &= same
    print("trial%d %-20s actions=%d identical=%s (len %d/%d)" % (
        trial, ca.cls.name, len(acts), same, len(ba), len(bb)))
    if not same:
        d = [i for i in range(min(len(ba), len(bb))) if ba[i] != bb[i]]
        print("        diff bytes:", len(d)+abs(len(ba)-len(bb)), d[:8])
    blob = A.serialize()
print("\nALL IDENTICAL:", ok_all)
