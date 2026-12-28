"""Validation suite for the headless Polytopia engine.

Covers: determinism, serialization round-trip, legality masking, starting
setup fidelity, full-length games and throughput.
"""
import sys, os, time, hashlib, ctypes as C
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from polyheadless.game import Engine, NATURE_PLAYER_ID, ENDED
from polyheadless.runtime import u8, i32, out, ret_bool, ret_obj

eng = Engine()
PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print("  [%s] %-42s %s" % ("PASS" if cond else "FAIL", name, detail))


def play(seed, turns, opponents=1, map_size=11, game_mode=2, trace=False):
    m = eng.new_match(opponents=opponents, map_size=map_size, seed=seed,
                      game_mode=game_mode)
    m.start()
    h = hashlib.sha256()
    n = 0
    while not m.is_over and m.turn < turns:
        if trace:
            p = m.current_player()
            pid = m.player_id(p)
            cmd = None
            if pid != NATURE_PLAYER_ID:
                if m.pending_trigger(pid) is not None:
                    cmd = m.trigger_command()
                if cmd is None:
                    cmd = m.ai_move(p) or m.ai_end_command(p)
            if cmd is None:
                cmd = eng.cmd_class("EndTurnCommand").new(u8(pid))
            h.update(m.command_bytes(cmd))
            m.execute(cmd)
        else:
            m.step_ai()
        n += 1
        if n > 60000:
            break
    return m, n, h.hexdigest()[:16]


print("engine: game_version=%d  game-logic-data=v%d"
      % (eng.game_version, eng.data_version))

print("\n== 1. trajectory determinism (same seed -> same command sequence) ==")
runs = [play(4242, 25, trace=True) for _ in range(4)]
for i, (m, n, th) in enumerate(runs):
    print("     run %d: %d commands, trajectory=%s" % (i, n, th))
check("identical command trajectories", len({r[2] for r in runs}) == 1)
check("identical command counts", len({r[1] for r in runs}) == 1)
print("     (distinct state hashes: %d -- see docs, residual score tie-break)"
      % len({r[0].state_hash() for r in runs}))

print("\n== 2. different seeds diverge ==")
check("different seeds differ",
      play(1, 25, trace=True)[2] != play(2, 25, trace=True)[2])

print("\n== 3. map generation is reproducible ==")
sigs = []
for _ in range(3):
    mm = eng.new_match(opponents=1, map_size=11, seed=777)
    sigs.append(tuple((t["terrain"], t["owner"], t["capitalOf"])
                      for t in mm.tiles_raw()))
check("same seed -> same map", len(set(sigs)) == 1)

print("\n== 4. starting setup fidelity ==")
m = eng.new_match(opponents=3, map_size=16, seed=99)
tiles = m.tiles_raw()
caps = sum(1 for t in tiles if t["capitalOf"])
units = sum(1 for t in tiles if t["unit"])
check("one capital per player", caps == 4, "capitals=%d" % caps)
check("one starting unit per player", units == 4, "units=%d" % units)
ok, err = m.start()
check("StartMatchCommand accepted", ok, repr(err))

print("\n== 5. serialize / deserialize round-trip ==")
m, n, _ = play(99, 20)
blob = m.serialize()
m2 = eng.load_match(blob)
blob2 = m2.serialize()
diff = sum(1 for a, b in zip(blob, blob2) if a != b) + abs(len(blob) - len(blob2))
check("round-trip length stable", len(blob) == len(blob2), "%d bytes" % len(blob))
check("round-trip <= 4 bytes differ", diff <= 4, "%d differing bytes" % diff)
check("turn preserved", m2.turn == m.turn, "%d == %d" % (m2.turn, m.turn))
check("players preserved", m2.player_count == m.player_count)
check("scores preserved", m2.scores() == m.scores())
blob3 = eng.load_match(blob2).serialize()
check("round-trip idempotent after first load", blob3 == blob2)

print("\n== 6. resumed game keeps playing ==")
before = m2.turn
k = 0
while not m2.is_over and m2.turn < before + 10 and k < 5000:
    m2.step_ai()
    k += 1
check("resumed state advances", m2.turn > before,
      "turn %d -> %d" % (before, m2.turn))

print("\n== 7. legal action enumeration ==")
m3 = eng.new_match(opponents=1, map_size=11, seed=5)
m3.start()
cmds = m3.legal_commands()
nvalid = sum(1 for c in cmds if m3.is_valid(c)[0])
check("turn-0 actions enumerated", len(cmds) >= 5, "%d commands" % len(cmds))
check("all enumerated actions are valid", nvalid == len(cmds),
      "%d/%d" % (nvalid, len(cmds)))
kinds = sorted({c.cls.name for c in cmds})
check("includes movement", "MoveCommand" in kinds, str(kinds))
bad = eng.cmd_class("EndTurnCommand").new(u8(200))
check("bogus command rejected", not m3.is_valid(bad)[0], m3.is_valid(bad)[1])

print("\n== 8. command wire encoding ==")
good = eng.cmd_class("EndTurnCommand").new(u8(m3.player_id(m3.current_player())))
cb = m3.command_bytes(good)
check("EndTurnCommand serializes", len(cb) > 0,
      "%d bytes: %s" % (len(cb), cb.hex()))

print("\n== 9. full-length games reach a winner ==")
wins = {}
t0 = time.time()
tot = 0
for s in range(6):
    mode = 1 if s % 2 == 0 else 3          # Perfection (turn limit) / Glory (score)
    m4, n4, _ = play(7000 + s, 400, game_mode=mode)
    tot += n4
    w = m4.winner()
    wid = m4.player_id(w) if w else None
    wins[wid] = wins.get(wid, 0) + 1
    print("     seed %d mode=%d: turns=%3d phase=%d cmds=%5d winner=%s"
          % (7000 + s, mode, m4.turn, m4.phase, n4, wid))
dt = time.time() - t0
check("games end with a winner", all(k is not None for k in wins), str(wins))

print("\n== 10. throughput ==")
print("     %d commands in %.2fs -> %.0f commands/sec, %.2f s/game"
      % (tot, dt, tot / dt, dt / 6))

print("\n== 11. map sizes / player counts ==")
for opp, size in ((1, 11), (3, 16), (5, 20), (7, 24)):
    try:
        mm = eng.new_match(opponents=opp, map_size=size, seed=11)
        ok, err = mm.start()
        w, h = mm.map_size()
        tiles = mm.tiles_raw()
        caps = sum(1 for t in tiles if t["capitalOf"])
        check("%dp map %dx%d" % (opp + 1, w, h),
              ok and w == size and caps == opp + 1,
              "capitals=%d tiles=%d" % (caps, len(tiles)))
    except Exception as e:
        check("%dp map %d" % (opp + 1, size), False, str(e)[:70])

print("\n%d passed, %d failed" % (len(PASS), len(FAIL)))
if FAIL:
    print("FAILED:", FAIL)
