import sys, os, hashlib, ctypes as C
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from polyheadless.game import Engine
eng = Engine(); rt = eng.rt

def trajectory(seed, turns=25):
    m = eng.new_match(opponents=1, map_size=11, seed=seed)
    m.start()
    h = hashlib.sha256(); n = 0; names=[]
    while not m.is_over and m.turn < turns:
        p = m.current_player(); pid = m.player_id(p)
        cmd = None
        if pid != 255:
            if m.pending_trigger(pid) is not None:
                cmd = m.trigger_command()
            if cmd is None:
                cmd = m.ai_move(p) or m.ai_end_command(p)
        if cmd is None:
            cmd = eng.cmd_class("EndTurnCommand").new(C.c_uint8(pid))
        h.update(m.command_bytes(cmd)); names.append(cmd.cls.name)
        m.execute(cmd); n += 1
        if n > 20000: break
    return h.hexdigest()[:16], n, m.state_hash(), m.scores(), names

res = [trajectory(4242) for _ in range(5)]
for i, (th, n, sh, sc, _) in enumerate(res):
    print("run%d traj=%s cmds=%d statehash=%-11d p1score=%d p2score=%d"
          % (i, th, n, sh, sc[1]['score'], sc[2]['score']))
print("identical trajectories:", len({r[0] for r in res}) == 1)
print("identical state hashes:", len({r[2] for r in res}) == 1)
print("distinct trajectories:", len({r[0] for r in res}),
      " distinct state hashes:", len({r[2] for r in res}))
# where do command name sequences first differ?
seqs = [r[4] for r in res]
base = seqs[0]
for j, s in enumerate(seqs[1:], 1):
    if s != base:
        for k in range(min(len(s), len(base))):
            if s[k] != base[k]:
                print("  run%d first name divergence at cmd %d: %s vs %s"
                      % (j, k, base[k], s[k])); break
        else:
            print("  run%d same prefix, length %d vs %d" % (j, len(base), len(s)))
