"""Play N full AI-vs-AI matches headlessly and report throughput."""
import sys, os, time, argparse, collections
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from polyheadless.game import Engine, NATURE_PLAYER_ID

ap = argparse.ArgumentParser()
ap.add_argument("--games", type=int, default=3)
ap.add_argument("--opponents", type=int, default=1)
ap.add_argument("--map-size", type=int, default=11)
ap.add_argument("--max-turns", type=int, default=100)
ap.add_argument("--seed", type=int, default=1000)
ap.add_argument("--game-mode", type=int, default=1,
                help="1=Perfection 2=Domination 3=Glory 4=Might 6=Sandbox")
ap.add_argument("--verbose", action="store_true")
a = ap.parse_args()

eng = Engine()
print("engine: game_version=%d data_version=%d" % (eng.game_version, eng.data_version))
t0 = time.time()
total_cmds = 0
hist = collections.Counter()

for g in range(a.games):
    m = eng.new_match(opponents=a.opponents, map_size=a.map_size,
                      seed=a.seed + g, game_mode=a.game_mode)
    ok, err = m.start()
    if not ok:
        print("game %d: start failed: %s" % (g, err))
        continue
    cmds = 0
    stall = 0
    gt = time.time()
    while not m.is_over and m.turn < a.max_turns:
        name, ok, err = m.step_ai()
        hist[name] += 1
        cmds += 1
        if ok:
            stall = 0
        else:
            stall += 1
            if a.verbose:
                print("   ! %s: %s" % (name, err))
            if stall > 20:
                print("   stalled after %d cmds: %s" % (cmds, err))
                break
    total_cmds += cmds
    dt = time.time() - gt
    w = m.winner()
    print("game %d: turns=%d phase=%d cmds=%d %.2fs (%.0f cmd/s) winner=%s hash=%d"
          % (g, m.turn, m.phase, cmds, dt, cmds / max(dt, 1e-9),
             (m.player_id(w) if w else None), m.state_hash()))
    print("        scores: %s" % m.scores())

dt = time.time() - t0
print("\n%d games, %d commands, %.2fs -> %.0f commands/sec"
      % (a.games, total_cmds, dt, total_cmds / dt))
print("command mix:", dict(hist.most_common(12)))
