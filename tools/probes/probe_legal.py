import sys, os, time, collections
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from polyheadless.game import Engine
eng = Engine()
m = eng.new_match(opponents=1, map_size=11, seed=2024)
m.start()
for step in range(6):
    p = m.current_player(); pid = m.player_id(p)
    t0 = time.time(); cmds = m.legal_commands(p); dt = time.time() - t0
    hist = collections.Counter(c.cls.name for c in cmds)
    nvalid = sum(1 for c in cmds if m.is_valid(c)[0])
    print("turn=%d pid=%d  %3d commands (%d pass IsValid) in %.1f ms" % (
        m.turn, pid, len(cmds), nvalid, dt * 1000))
    print("      %s" % dict(hist.most_common(10)))
    m.step_ai()
print()
n = 0; t0 = time.time()
while not m.is_over and m.turn < 20:
    m.step_ai(); n += 1
p = m.current_player()
t0 = time.time(); cmds = m.legal_commands(p); dt = time.time() - t0
print("turn %d: %d legal commands in %.1f ms" % (m.turn, len(cmds), dt * 1000))
print(dict(collections.Counter(c.cls.name for c in cmds).most_common(12)))
