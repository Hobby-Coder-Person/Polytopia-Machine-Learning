import sys, ctypes as C
from pathlib import Path
PROJECT = str(Path(__file__).resolve().parents[2])   # the project root
sys.path.insert(0, PROJECT)
from polyheadless.game import Engine
from polyheadless.runtime import Obj, i32, u8, enum, boolean, out, ret_i32, ret_u8, ret_bool, ret_obj
eng = Engine(); rt = eng.rt
m = eng.new_match(opponents=1, map_size=11, seed=7)
m.players()[0].call("set_AutoPlay", boolean(False))
m.start()
for step in range(12):
    if m.is_over: print("ENDED"); break
    p = m.current_player(); pid = m.player_id(p)
    buf = (C.c_uint8 * 32)()
    has = ret_bool(rt, m.state.call("TryGetPendingCommandTrigger", u8(pid), buf))
    if has:
        ttype = C.c_int32.from_buffer(buf, 4).value
        x = C.c_int32.from_buffer(buf, 8).value; y = C.c_int32.from_buffer(buf, 12).value
        print("  TRIGGER type=%d at (%d,%d) opp=%d" % (ttype, x, y, buf[1]))
        cmd = ret_obj(rt, eng.AI.call("GetMove", m.state, p, enum(11)))  # CityReward
        print("     AI.GetMove(specific=CityReward) ->", cmd.cls.name if cmd else None)
        if cmd is None:
            cmd = ret_obj(rt, eng.AI.call("GetTileCommands", m.state, p, enum(11)))
            print("     AI.GetTileCommands ->", cmd.cls.name if cmd else None)
    else:
        cmd = m.ai_move(p)
    ok, err = m.execute(cmd) if cmd else m.end_turn()
    print("  step%d pid=%d %-24s ok=%s phase=%d turn=%d err=%r" % (
        step, pid, cmd.cls.name if cmd else "EndTurn(fallback)", ok, m.phase, m.turn, err))
