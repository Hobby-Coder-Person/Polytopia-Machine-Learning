import sys, os, ctypes as C
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from polyheadless.game import Engine, GL
from polyheadless.runtime import Obj, i32, out, ret_i32, ret_bool, ret_obj
eng = Engine(); rt = eng.rt
AMU = rt.cls(GL, "", "ActionManagerUtils")

m = eng.new_match(opponents=1, map_size=11, seed=42, game_mode=1); m.start()
for _ in range(300):
    if m.is_over or m.turn >= 5: break
    m.step_ai()
blob = m.serialize()

for trial in range(4):
    A = eng.load_match(blob); B = eng.load_match(blob)
    pa = A.current_player(); ca = A.ai_move(pa) or A.ai_end_command(pa)
    pb = B.current_player(); cb = B.ai_move(pb) or B.ai_end_command(pb)
    if ca is None or cb is None: break
    name = ca.cls.name
    A.execute(ca)                                   # engine path
    cb.call("Execute", B.state)                     # manual path
    stack = ret_obj(rt, B.state.call("get_ActionStack"))
    acts = []
    guard = 0
    while ret_i32(rt, stack.call("get_Count")) > 0 and guard < 500:
        cnt = ret_i32(rt, stack.call("get_Count"))
        acts.append(ret_obj(rt, stack.call("get_Item", i32(cnt-1))).cls.name)
        AMU.call("SimulateAction", B.state); guard += 1
    ba, bb = A.serialize(), B.serialize()
    d = [i for i in range(min(len(ba), len(bb))) if ba[i] != bb[i]]
    print("trial%d %-18s actions=%s" % (trial, name, acts))
    print("        len %d vs %d, differing bytes: %d %s" % (
        len(ba), len(bb), len(d) + abs(len(ba)-len(bb)), d[:10]))
    print("        CurrentCommand A=%d B=%d | CommandStack A=%d B=%d" % (
        ret_i32(rt, A.state.call("get_CurrentCommand")),
        ret_i32(rt, B.state.call("get_CurrentCommand")),
        ret_i32(rt, ret_obj(rt, A.state.call("get_CommandStack")).call("get_Count")),
        ret_i32(rt, ret_obj(rt, B.state.call("get_CommandStack")).call("get_Count"))))
    blob = A.serialize()
