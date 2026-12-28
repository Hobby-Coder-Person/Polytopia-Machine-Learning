import sys, os, ctypes as C
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from polyheadless.game import Engine
from polyheadless.runtime import Obj, i32, ret_i32, ret_obj
eng = Engine(); rt = eng.rt

def runs(blob_a, blob_b, label):
    print("%s: %d vs %d bytes" % (label, len(blob_a), len(blob_b)))
    n = min(len(blob_a), len(blob_b))
    d = [i for i in range(n) if blob_a[i] != blob_b[i]]
    print("   differing bytes: %d" % len(d))
    if not d: return
    out = []; s = d[0]; prev = d[0]
    for x in d[1:]:
        if x != prev + 1: out.append((s, prev - s + 1)); s = x
        prev = x
    out.append((s, prev - s + 1))
    print("   runs:", out[:20])
    for off, ln in out[:6]:
        lo, hi = max(0, off - 8), min(n, off + ln + 8)
        print("     @%-6d len=%-3d A=%s" % (off, ln, blob_a[lo:hi].hex()))
        print("     %14s B=%s" % ("", blob_b[lo:hi].hex()))

def play(seed, turns):
    m = eng.new_match(opponents=1, map_size=11, seed=seed)
    m.start(); k = 0
    while not m.is_over and m.turn < turns:
        m.step_ai(); k += 1
        if k > 20000: break
    return m

a = play(4242, 12).serialize()
b = play(4242, 12).serialize()
runs(a, b, "SAME-SEED RUNS")

print()
m = play(4242, 12)
blob = m.serialize()
m2 = eng.load_match(blob)
runs(blob, m2.serialize(), "ROUND-TRIP")
print("   turn %d -> %d, phase %d -> %d, players %d -> %d" % (
    m.turn, m2.turn, m.phase, m2.phase, m.player_count, m2.player_count))
print("   scores A:", m.scores())
print("   scores B:", m2.scores())
