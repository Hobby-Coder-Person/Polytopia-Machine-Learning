import sys, ctypes as C
from pathlib import Path
PROJECT = str(Path(__file__).resolve().parents[2])   # the project root
sys.path.insert(0, PROJECT)
from polyheadless.game import Engine, NATURE_PLAYER_ID
from polyheadless.runtime import (Obj, i32, u8, enum, boolean, out,
                                  ret_i32, ret_u8, ret_u32, ret_bool, ret_obj)

eng = Engine(); rt = eng.rt
PX = rt.cls("GameLogicAssembly.dll", "", "PlayerExtensions")

for autoplay_own in (True, False):
    m = eng.new_match(opponents=1, map_size=11, seed=7)
    own = m.players()[0]
    own.call("set_AutoPlay", boolean(autoplay_own))
    print("=== own.AutoPlay =", autoplay_own)
    print("   livingHumans(before start) =",
          ret_i32(rt, m.state.call("get_PlayerCount")),
          "->", ret_i32(rt, m.state.call("GetLivingHumanCount")))
    ok, err = m.start()
    print("   start ok=%s err=%r phase=%d" % (ok, err, m.phase))
    for step in range(6):
        if m.is_over:
            print("   ENDED at step", step); break
        p = m.current_player()
        pid = m.player_id(p)
        cmd = m.ai_move(p)
        name = cmd.cls.name if cmd else None
        ok, err = m.execute(cmd) if cmd else m.end_turn()
        trig = out()
        has_trig = ret_bool(rt, m.state.call("TryGetPendingCommandTrigger", u8(pid), trig))
        print("   step%d pid=%d cmd=%-22s ok=%s phase=%d humans=%d trigger=%s err=%r"
              % (step, pid, name, ok, m.phase,
                 ret_i32(rt, m.state.call("GetLivingHumanCount")), has_trig, err))
    w = m.winner()
    print("   winner =", (m.player_id(w) if w else None))
    for p in m.players():
        pid = m.player_id(p)
        if pid == NATURE_PLAYER_ID: continue
        alive = ret_bool(rt, PX.call("IsAlive", p, m.state,
                                     method=PX.method_matching("IsAlive", 2, [None, None])))
        print("      player %d alive=%s autoplay=%s cities=%d resigned=%d"
              % (pid, alive, ret_bool(rt, p.call("get_AutoPlay")),
                 p.get("cities", C.c_int32), p.get("resignedTurn", C.c_int32)))
