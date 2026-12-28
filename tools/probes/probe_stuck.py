import sys, os, collections, ctypes as C
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from polyheadless.game import Engine, NATURE_PLAYER_ID
from polyheadless.runtime import u8, ret_i32, ret_obj
eng = Engine()
m = eng.new_match(opponents=1, map_size=11, seed=7000, game_mode=1)
print("start:", m.start())
seen = collections.Counter()
for i in range(40):
    p = m.current_player(); pid = m.player_id(p)
    trig = m.pending_trigger(pid)
    cmd = m.trigger_command() if trig is not None else (m.ai_move(p) or m.ai_end_command(p))
    nm = cmd.cls.name if cmd else "None"
    ok, err = (m.execute(cmd) if cmd else m.end_turn(pid))
    seen[(nm, ok)] += 1
    if i < 25:
        print("  %2d pid=%d turn=%d %-22s ok=%-5s trig=%s err=%r" % (
            i, pid, m.turn, nm, ok, trig, err))
print(dict(seen))
units = m.units_of(1) + m.units_of(2)
for u, x, y in units:
    print("  unit@(%d,%d) id=%d moved=%d attacked=%d health=%d createdTurn=%d" % (
        x, y, C.c_uint32.from_address(u+eng.UOFF["id"]).value,
        C.c_uint8.from_address(u+eng.UOFF["moved"]).value,
        C.c_uint8.from_address(u+eng.UOFF["attacked"]).value,
        C.c_uint16.from_address(u+eng.UOFF["health"]).value,
        C.c_uint16.from_address(u+eng.UOFF["createdTurn"]).value))
