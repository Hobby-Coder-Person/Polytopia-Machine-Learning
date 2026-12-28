"""Feasibility probe: how long does a full AI game on a large map take?

    python tools/probes/probe_bigmap.py --map-size 30 --opponents 15 --seed 1 --max-seconds 600
"""
import argparse
import ctypes as C
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from polyheadless.game import Engine

ap = argparse.ArgumentParser()
ap.add_argument("--map-size", type=int, default=30)
ap.add_argument("--opponents", type=int, default=15)
ap.add_argument("--game-mode", type=int, default=2)
ap.add_argument("--seed", type=int, default=1)
ap.add_argument("--difficulty", type=int, default=1)
ap.add_argument("--max-seconds", type=float, default=600)
a = ap.parse_args()

eng = Engine()
tribes = [2 + (k % 16) for k in range(a.opponents + 1)]
m = eng.new_match(opponents=a.opponents, map_size=a.map_size, game_mode=a.game_mode,
                  seed=a.seed, tribes=tribes, difficulty=a.difficulty)
ok, err = m.start()
print("start", ok, err)
t0 = time.time(); n = rej = 0; last_turn = -1
while not m.is_over and time.time() - t0 < a.max_seconds:
    name, good, e = m.step_ai()
    n += 1
    rej += not good
    if m.turn != last_turn:
        last_turn = m.turn
        if m.turn % 10 == 0:
            print("turn %d commands %d (%.0fs) cities=%s" % (m.turn, n, time.time() - t0,
                  [p.get("cities", C.c_int32) for p in m.players() if m.player_id(p) != 255]), flush=True)
print("over=%s turn=%d commands=%d rejected=%d in %.0fs; winner=%s" % (
    m.is_over, m.turn, n, rej, time.time() - t0, m.player_id(m.winner()) if m.is_over else None))
