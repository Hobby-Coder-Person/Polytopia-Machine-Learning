import sys, os, gc, ctypes as C
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from polyheadless.game import Engine
eng = Engine(); rt = eng.rt

def run(seed, turns, gcoff):
    if gcoff:
        rt.gc_disable()
    m = eng.new_match(opponents=1, map_size=11, seed=seed)
    m.start(); n=0
    while not m.is_over and m.turn < turns:
        m.step_ai(); n += 1
        if n > 20000: break
    r = (m.state_hash(), n, m.scores()[1]['score'], m.scores()[2]['score'])
    if gcoff:
        rt.gc_enable()
    return r

print("-- il2cpp GC ENABLED --")
a = [run(4242, 25, False) for _ in range(5)]
for i, x in enumerate(a): print("   run%d hash=%-11d cmds=%d p1=%d p2=%d" % (i, *x))
print("   distinct:", len({x[0] for x in a}))

print("-- il2cpp GC DISABLED during match --")
b = [run(4242, 25, True) for _ in range(5)]
for i, x in enumerate(b): print("   run%d hash=%-11d cmds=%d p1=%d p2=%d" % (i, *x))
print("   distinct:", len({x[0] for x in b}))
print("   heap used: %.1f MB" % (rt.gc_get_used_size() / 1e6))
