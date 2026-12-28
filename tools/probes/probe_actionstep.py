"""Can we drive the engine one ActionBase at a time, and does it match
ActionManager.ExecuteCommand exactly?"""
import sys, os, ctypes as C
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from polyheadless.game import Engine, GL
from polyheadless.runtime import Obj, i32, u8, out, ret_i32, ret_bool, ret_obj, Il2CppError

eng = Engine(); rt = eng.rt
AMU = rt.cls(GL, "", "ActionManagerUtils")
print("ActionManagerUtils methods:")
for m in AMU.methods():
    n = rt.method_get_name(m).decode()
    ps = [rt.type_get_name(rt.method_get_param(m, i)).decode()
          for i in range(rt.method_get_param_count(m))]
    print("   %s(%s) -> %s" % (n, ", ".join(ps),
                               rt.type_get_name(rt.method_get_return_type(m)).decode()))

def fresh(seed=42):
    m = eng.new_match(opponents=1, map_size=11, seed=seed, game_mode=1)
    m.start()
    for _ in range(300):
        if m.is_over or m.turn >= 5: break
        m.step_ai()
    return m

# --- path A: normal ExecuteCommand
a = fresh()
blob0 = a.serialize()
p = a.current_player()
cmd = a.ai_move(p) or a.ai_end_command(p)
print("\ncommand chosen:", cmd.cls.name)
a.execute(cmd)
hash_a = a.state_hash()

# --- path B: same start, manual action stepping
b = eng.load_match(blob0)
stack = ret_obj(rt, b.state.call("get_ActionStack"))
print("ActionStack before:", ret_i32(rt, stack.call("get_Count")))
# rebuild an equivalent command on the reloaded state
p2 = b.current_player()
cmd2 = b.ai_move(p2) or b.ai_end_command(p2)
print("command on reloaded state:", cmd2.cls.name)
e = out()
ok = ret_bool(rt, cmd2.call("IsValid", b.state, e))
print("IsValid:", ok)
cmd2.call("Execute", b.state)
n = ret_i32(rt, stack.call("get_Count"))
print("ActionStack after Execute:", n)
steps = 0
while ret_i32(rt, stack.call("get_Count")) > 0 and steps < 500:
    cnt = ret_i32(rt, stack.call("get_Count"))
    top = ret_obj(rt, stack.call("get_Item", i32(cnt - 1)))
    name = top.cls.name
    moved = ret_bool(rt, AMU.call("SimulateAction", b.state))
    print("   step%d: %-26s simulated=%s stack=%d" % (
        steps, name, moved, ret_i32(rt, stack.call("get_Count"))))
    steps += 1
hash_b = b.state_hash()
print("\nhash A (ExecuteCommand) = %d" % hash_a)
print("hash B (manual stepping) = %d" % hash_b)
print("MATCH:", hash_a == hash_b)
