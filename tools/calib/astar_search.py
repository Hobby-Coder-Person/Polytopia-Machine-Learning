"""
Find the A* variant that reproduces the engine's PathFinder.GetPath exactly.

Input: probe files from tools/probes/probe_pathfinder.py (engine-reported
per-edge accessibility/cost plus engine GetPath answers for random queries).
The graph is taken verbatim from the probe, so only the *search* is being
calibrated here: neighbour order, heuristic, heap tie-breaking, relaxation.

    python tools/calib/astar_search.py probe1.json [probe2.json ...]
"""
import itertools
import json
import sys


def load(paths):
    cases = []
    for p in paths:
        d = json.load(open(p))
        W, H = d["W"], d["H"]
        for pid, P in d["players"].items():
            edge = {}
            for x, y, nx, ny, acc, cost in P["edges"]:
                edge[(x, y, nx, ny)] = (acc, cost)
            qs = [(tuple(q["from"]), tuple(q["to"]),
                   [(c["x"], c["y"]) for c in q["path"]] if q["path"] else None)
                  for q in P.get("random_paths", []) + P["paths"]]
            cases.append((W, H, edge, qs))
    return cases


DIRS8 = [(dx, dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if dx or dy]


def neighbour_orders():
    """Plausible fixed neighbour enumeration orders."""
    xmaj = [(dx, dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if dx or dy]
    ymaj = [(dx, dy) for dy in (-1, 0, 1) for dx in (-1, 0, 1) if dx or dy]
    # GridDirection enum order SW, W, NW, N, NE, E, SE, S, for both y senses
    grid_up = [(-1, -1), (-1, 0), (-1, 1), (0, 1), (1, 1), (1, 0), (1, -1), (0, -1)]
    grid_dn = [(dx, -dy) for dx, dy in grid_up]
    ring_cw = [(0, -1), (1, -1), (1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1)]
    orders = {"xmaj": xmaj, "ymaj": ymaj, "grid_up": grid_up, "grid_dn": grid_dn, "ring_cw": ring_cw}
    out = {}
    for k, v in orders.items():
        out[k] = v
        out[k + "_rev"] = list(reversed(v))
    return out


HEURISTICS = {
    "zero": lambda a, b: 0,
    "cheb10": lambda a, b: 10 * max(abs(a[0] - b[0]), abs(a[1] - b[1])),
    "cheb5": lambda a, b: 5 * max(abs(a[0] - b[0]), abs(a[1] - b[1])),
    "cheb1": lambda a, b: max(abs(a[0] - b[0]), abs(a[1] - b[1])),
    "manh10": lambda a, b: 10 * (abs(a[0] - b[0]) + abs(a[1] - b[1])),
    "manh1": lambda a, b: abs(a[0] - b[0]) + abs(a[1] - b[1]),
}


def astar(W, H, edge, s, d, order, h, tie, relax, limit, closed_mode):
    """tie: 'fifo' inserts after equal priorities, 'lifo' before.
    relax: '<' or '<='. closed_mode: skip already-popped nodes or not."""
    INF = 1 << 30
    cost = {s: 0}
    came = {}
    heap = [(h(s, d), s)]           # kept sorted: sorted linked-list semantics
    closed = set()
    while heap:
        _, cur = heap.pop(0)
        if cur == d:
            break
        if closed_mode and cur in closed:
            continue
        closed.add(cur)
        for dx, dy in order:
            nx, ny = cur[0] + dx, cur[1] + dy
            if not (0 <= nx < W and 0 <= ny < H):
                continue
            acc, c = edge[(cur[0], cur[1], nx, ny)]
            if not acc:
                continue
            nc = cost[cur] + c
            if nc > limit:
                continue
            old = cost.get((nx, ny), INF)
            if (nc < old) if relax == "<" else (nc <= old):
                cost[(nx, ny)] = nc
                came[(nx, ny)] = cur
                pr = nc + h((nx, ny), d)
                # sorted insert
                k = 0
                if tie == "fifo":
                    while k < len(heap) and heap[k][0] <= pr:
                        k += 1
                else:
                    while k < len(heap) and heap[k][0] < pr:
                        k += 1
                heap.insert(k, (pr, (nx, ny)))
    if d not in came:
        return None
    path = [d]
    while path[-1] != s:
        path.append(came[path[-1]])
    return path


def score(cases, cfg, per_case=None):
    order, h, tie, relax, limit, closed = cfg
    ok = n = 0
    for W, H, edge, qs in cases:
        for s, d, truth in (qs if per_case is None else qs[:per_case]):
            n += 1
            if astar(W, H, edge, s, d, order, h, tie, relax, limit, closed) == truth:
                ok += 1
    return ok, n


def main():
    cases = load(sys.argv[1:])
    total = sum(len(q) for *_, q in cases)
    print("queries:", total)
    orders = neighbour_orders()
    configs = [((on, o), (hn, h), tie, relax, limit, closed)
               for (on, o), (hn, h), tie, relax, limit, closed in itertools.product(
                   orders.items(), HEURISTICS.items(), ("fifo", "lifo"), ("<", "<="),
                   (50, 500), (True, False))]
    # stage 1: screen every variant on a small sample
    screened = []
    for (on, o), (hn, h), tie, relax, limit, closed in configs:
        ok, n = score(cases, (o, h, tie, relax, limit, closed), per_case=60)
        screened.append((ok, n, on, hn, tie, relax, limit, closed, o, h))
    screened.sort(key=lambda r: -r[0])
    print("stage 1 best: %d/%d" % screened[0][:2])
    # stage 2: full verification of the leaders
    for ok0, n0, on, hn, tie, relax, limit, closed, o, h in screened[:10]:
        ok, n = score(cases, (o, h, tie, relax, limit, closed))
        print("%5d/%d  (screen %d/%d)  order=%-10s h=%-6s tie=%s relax=%s limit=%d closed=%s"
              % (ok, n, ok0, n0, on, hn, tie, relax, limit, closed))


if __name__ == "__main__":
    main()
