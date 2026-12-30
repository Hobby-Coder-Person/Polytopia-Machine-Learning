"""Promotion evidence and descriptive ratings.

``evidence`` is an anytime-valid one-sided test: null E[pair score | past] <= 1/2 for complete
seat-reversed pairs; a fixed mixture of betting wealth processes is a
supermartingale, so by Ville's inequality crossing 1/alpha at any look has
probability <= alpha. A rung may therefore stop at its first crossing.

``rung_alpha`` is the lifetime ladder: rung k is tested at
alpha_total * 6 / (pi^2 k^2). The rungs sum to alpha_total, so the chance that
any promotion of an unbounded run is false is at most alpha_total.

``bradley_terry`` fits descriptive internal Elo over a run's own games, with
the origin model fixed at 0. It is a relative scale inside one run.
"""
import math

BETS = (0.1, 0.25, 0.5, 1.0, 1.5, 1.8)
BASIS = 6.0 / math.pi ** 2


def evidence(results, alpha=0.05):
    if not 0 < alpha < 1 or not math.isfinite(alpha):
        raise ValueError('alpha must be finite and in (0,1)')
    if len(results) % 2 or any(type(x) not in (int, float) or x not in (0, 0.5, 1) for x in results):
        raise ValueError('only complete ordered pairs of game scores 0, 0.5, 1 are accepted')
    logs = [0.0] * len(BETS)
    threshold, first, peak, current = -math.log(alpha), None, 0.0, 0.0
    for i in range(0, len(results), 2):
        x = (results[i] + results[i + 1]) / 2
        logs = [v + math.log1p(bet * (x - 0.5)) for bet, v in zip(BETS, logs)]
        largest = max(logs)
        current = largest + math.log(sum(math.exp(v - largest) for v in logs) / len(logs))
        peak = max(peak, current)
        if first is None and current >= threshold:
            first = i // 2 + 1
    return {'status': 'PASS' if first is not None else 'INCONCLUSIVE', 'alpha': alpha,
            'pairs': len(results) // 2, 'score': sum(results) / len(results) if results else None,
            'log_e': current, 'peak_log_e': peak, 'log_threshold': threshold,
            'first_crossing_pair': first, 'bets': list(BETS)}


def rung_alpha(k, alpha_total=0.05):
    if k < 1 or k != int(k):
        raise ValueError('rung index must be a positive integer')
    if not 0 < alpha_total < 1:
        raise ValueError('alpha_total must be in (0,1)')
    return alpha_total * BASIS / float(k) ** 2


def spent(rungs, alpha_total=0.05):
    return sum(rung_alpha(r['rung'], alpha_total) for r in rungs)


def elo(score):
    score = min(max(score, 1e-4), 1 - 1e-4)
    return -400 * math.log10(1 / score - 1)


def score_interval(scores):
    """Mean game score with a 95% Wilson interval over complete pairs (descriptive).

    The spread between pairs says how many independent games the sample is worth; more than the games played is never
    claimed. So a perfect record, or pairs that all split, still has a range: 12 wins in 12 games is 76% to 100%."""
    if not scores:
        return None, None, None
    pairs = [(scores[i] + scores[i + 1]) / 2 for i in range(0, len(scores) - 1, 2)] or scores
    mean = sum(pairs) / len(pairs)
    if len(pairs) < 2:
        return mean, None, None
    variance = sum((p - mean) ** 2 for p in pairs) / (len(pairs) - 1) / len(pairs)
    n = 2 * len(pairs)
    if variance > 0:
        n = min(n, mean * (1 - mean) / variance)
    z2 = 1.96 ** 2
    centre = (mean + z2 / (2 * n)) / (1 + z2 / n)
    half = 1.96 * math.sqrt(max(0.0, mean * (1 - mean)) / n + z2 / (4 * n * n)) / (1 + z2 / n)
    return mean, max(0.0, min(mean, centre - half)), min(1.0, max(mean, centre + half))


def bradley_terry(ledger, origin, iterations=200):
    """ledger: [{'a', 'b', 'score_a', 'games'}] -> {player: (elo, se)} with origin at 0.

    Minorisation-maximisation over a Bradley-Terry model with a weak prior that
    each player drew one game against the origin (keeps isolated or perfect
    records finite). Standard errors from the observed Fisher information."""
    players = sorted({e['a'] for e in ledger} | {e['b'] for e in ledger} | {origin})
    if len(players) < 2:
        return {origin: (0.0, 0.0)}
    wins = {p: 0.0 for p in players}
    games = {}
    def add(a, b, sa, n):
        wins[a] += sa; wins[b] += n - sa
        games[(a, b)] = games.get((a, b), 0) + n
        games[(b, a)] = games.get((b, a), 0) + n
    for e in ledger:
        if e['games'] > 0 and e['a'] != e['b']:
            add(e['a'], e['b'], e['score_a'], e['games'])
    for p in players:
        if p != origin:
            add(p, origin, 0.5, 1.0)
    gamma = {p: 1.0 for p in players}
    opponents = {p: [q for q in players if (p, q) in games] for p in players}
    for _ in range(iterations):
        for p in players:
            denominator = sum(games[(p, q)] / (gamma[p] + gamma[q]) for q in opponents[p])
            if denominator > 0 and wins[p] > 0:
                gamma[p] = wins[p] / denominator
        scale = gamma[origin]
        gamma = {p: g / scale for p, g in gamma.items()}
    out = {}
    for p in players:
        info = sum(games[(p, q)] * gamma[p] * gamma[q] / (gamma[p] + gamma[q]) ** 2 for q in opponents[p])
        se = 400 / math.log(10) / math.sqrt(info) if info > 0 and p != origin else 0.0
        out[p] = (400 * math.log10(max(gamma[p], 1e-12)), se)
    return out
