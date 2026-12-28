import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from polyheadless.game import Engine
eng = Engine()
def play(seed, turns):
    m = eng.new_match(opponents=1, map_size=11, seed=seed)
    m.start(); k=0
    while not m.is_over and m.turn < turns:
        m.step_ai(); k += 1
        if k > 20000: break
    return m, k
blobs=[]
for r in range(5):
    m,k = play(4242, 12)
    b = m.serialize()
    blobs.append(b)
    print("run%d cmds=%d hash=%d len=%d" % (r, k, m.state_hash(), len(b)))
print("distinct blobs:", len(set(blobs)))
print("runs 1..4 identical:", len(set(blobs[1:])) == 1)
if len(set(blobs[1:])) == 1 and blobs[0] != blobs[1]:
    d=[i for i in range(min(len(blobs[0]),len(blobs[1]))) if blobs[0][i]!=blobs[1][i]]
    print("first-run-only diff at:", d)
