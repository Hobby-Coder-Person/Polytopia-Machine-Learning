"""Second-stage A* calibration: heap tie-breaking variants on the leading configuration."""
import itertools, sys
from astar_search import load, neighbour_orders, HEURISTICS


def astar2(W, H, edge, s, d, order, h, tie, dk, sec, early=False):
    INF = 1 << 30
    cost = {s: 0}; came = {}
    heap = [(h(s, d), 0, s)]
    closed = set()
    def key(pr, g, n):
        if sec == "none": return (pr,)
        if sec == "h_asc": return (pr, pr - g)
        if sec == "g_desc": return (pr, -g)
        if sec == "g_asc": return (pr, g)
    while heap:
        _, _, cur = heap.pop(0)
        if cur == d: break
        if cur in closed: continue
        closed.add(cur)
        for dx, dy in order:
            nx, ny = cur[0] + dx, cur[1] + dy
            if not (0 <= nx < W and 0 <= ny < H): continue
            acc, c = edge[(cur[0], cur[1], nx, ny)]
            if not acc: continue
            nc = cost[cur] + c
            if nc > 500: continue
            if nc < cost.get((nx, ny), INF):
                cost[(nx, ny)] = nc; came[(nx, ny)] = cur
                if dk:
                    heap = [e for e in heap if e[2] != (nx, ny)]
                pr = nc + h((nx, ny), d)
                kk = key(pr, nc, (nx, ny)); k = 0
                if tie == "fifo":
                    while k < len(heap) and key(*heap[k]) <= kk: k += 1
                else:
                    while k < len(heap) and key(*heap[k]) < kk: k += 1
                heap.insert(k, (pr, nc, (nx, ny)))
                if early and (nx, ny) == d:
                    heap = []
                    break
    if d not in came: return None
    path = [d]
    while path[-1] != s: path.append(came[path[-1]])
    return path


cases = load(sys.argv[1:])
total = sum(len(q) for *_, q in cases)
orders = neighbour_orders()
import os
ORDERS = os.environ.get("ORDERS", "xmaj,ymaj,xmaj_rev,ymaj_rev,grid_up,grid_dn,grid_up_rev,grid_dn_rev,ring_cw,ring_cw_rev").split(",")
HS = os.environ.get("HS", "manh1,cheb1,zero,manh10").split(",")
res = []
for on, hn, tie, early in itertools.product(ORDERS, HS, ("fifo", "lifo"), (False, True)):
    ok = sum(astar2(W, H, e, s, d, orders[on], HEURISTICS[hn], tie, False, "none", early) == t
             for W, H, e, qs in cases for s, d, t in qs)
    res.append((ok, on, hn, tie, early))
res.sort(reverse=True)
for ok, on, hn, tie, early in res[:10]:
    print("%5d/%d order=%s h=%s tie=%s early_exit=%s" % (ok, total, on, hn, tie, early))
