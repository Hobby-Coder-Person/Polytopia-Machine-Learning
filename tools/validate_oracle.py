"""Correctness checks for the oracle.

The fuzzer's whole premise is that stepping one ActionBase at a time is
equivalent to the engine's own ActionManager.ExecuteCommand. This proves it.
"""
import sys, os, json, ctypes as C
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from polyheadless.game import Engine, NATURE_PLAYER_ID
from polyheadless.oracle import Oracle
from polyheadless.runtime import Obj, i32, u8, ret_i32, ret_obj

eng = Engine()
orc = Oracle(eng)
PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print("  [%s] %-46s %s" % ("PASS" if cond else "FAIL", name, detail))


def warm(seed, turns):
    m = eng.new_match(opponents=1, map_size=11, seed=seed, game_mode=1)
    m.start()
    n = 0
    while not m.is_over and m.turn < turns and n < 2000:
        m.step_ai()
        n += 1
    return m


print("\n== 1. action stepping == ActionManager.ExecuteCommand (byte-identical) ==")
m = warm(42, 5)
blob = m.serialize()
mismatches, checked, kinds = 0, 0, set()
for trial in range(25):
    A = eng.load_match(blob)
    B = eng.load_match(blob)
    pa = A.current_player()
    ca = A.ai_move(pa) or A.ai_end_command(pa)
    pb = B.current_player()
    cb = B.ai_move(pb) or B.ai_end_command(pb)
    if ca is None or cb is None:
        break
    kinds.add(ca.cls.name)
    A.execute(ca)
    orc.step_command(B, cb)
    checked += 1
    if A.serialize() != B.serialize():
        mismatches += 1
        print("     MISMATCH on %s" % ca.cls.name)
    blob = A.serialize()
check("manual stepping is byte-identical", mismatches == 0,
      "%d commands checked, kinds=%s" % (checked, sorted(kinds)))

print("\n== 2. every action's fields are reflectable ==")
m2 = warm(77, 4)
seen, bad = {}, []
for _ in range(220):
    if m2.is_over:
        break
    p = m2.current_player()
    pid = m2.player_id(p)
    cmd = None
    if pid != NATURE_PLAYER_ID:
        if m2.pending_trigger(pid) is not None:
            cmd = m2.trigger_command()
        if cmd is None:
            cmd = m2.ai_move(p) or m2.ai_end_command(p)
    if cmd is None:
        cmd = eng.cmd_class("EndTurnCommand").new(u8(pid))

    def before(k, name, fields):
        seen.setdefault(name, fields)
        try:
            json.dumps(fields)
        except Exception as e:
            bad.append((name, str(e)))

    ok, err, names = orc.step_command(m2, cmd, before=before)
    if not ok:
        m2.end_turn(pid)
check("all reflected fields are JSON-serialisable", not bad, str(bad[:3]))
check("distinct action types reflected", len(seen) >= 15,
      "%d types" % len(seen))

print("\n== 3. RNG outcomes are present on the action (not deduced) ==")
have = {k: v for k, v in seen.items()}
if "AttackAction" in have:
    check("AttackAction carries Damage", "Damage" in have["AttackAction"],
          json.dumps(have["AttackAction"])[:110])
if "MoveAction" in have:
    mv = have["MoveAction"]
    check("MoveAction carries Path", isinstance(mv.get("Path"), list),
          "Path=%s" % json.dumps(mv.get("Path"))[:70])
if "ExamineRuinsAction" in have:
    check("ExamineRuinsAction carries Reward",
          "Reward" in have["ExamineRuinsAction"],
          json.dumps(have["ExamineRuinsAction"])[:110])

print("\n== 4. enum fields carry both name and value ==")
enum_named = [(k, v) for k, v in seen.items()
              if any(kk.endswith("_Native") for kk in v)]
check("some actions emit symbolic enum names", bool(enum_named),
      str([k for k, _ in enum_named][:5]))

print("\n== 5. inherited fields are reflected (PlayerId on subclasses) ==")
missing_pid = [k for k, v in seen.items()
               if "PlayerId" not in v and k != "EndCommandAction"]
check("PlayerId present on action subclasses", len(missing_pid) <= 2,
      "missing on %s" % missing_pid[:5])

print("\n== 6. multi-version rulesets ==")
for gv in (108, 115, 120, 123):
    try:
        mv = eng.new_match(opponents=1, map_size=11, seed=9, game_mode=1,
                           game_version=gv)
        ok, err = mv.start()
        n = 0
        while not mv.is_over and mv.turn < 3 and n < 400:
            mv.step_ai()
            n += 1
        check("game version %d playable" % gv,
              ok and ret_i32(eng.rt, mv.state.call("get_Version")) == gv and n > 0,
              "%d commands to turn %d" % (n, mv.turn))
    except Exception as e:
        check("game version %d playable" % gv, False, str(e)[:70])

print("\n%d passed, %d failed" % (len(PASS), len(FAIL)))
if FAIL:
    print("FAILED:", FAIL)
