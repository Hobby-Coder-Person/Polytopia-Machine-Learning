"""Building blocks shared by the perpetual loop, one-shot training and playtests."""
import copy
import time

import numpy as np
import torch

from . import ppo, strategy
from .arena import (MODES, Arena, Game, Policy, explore_weights, mode_list, pair_scores, paired_games, score_for,
                    seed_of, tribe_pool, tribes_for)
from .encoding import Rollout
from .recipes import FFA_SIZE, horizon, horizons, sizes as size_list_of

# Seed kinds: disjoint streams for each purpose (see arena.seed_of).
SELFPLAY, TELEMETRY, PANEL, BOT, SCREEN, LADDER = 0, 1, 2, 3, 4, 9


def threads(cfg, phase):
    """Self-play splits cores between C# workers and inference; training takes them all."""
    n = cfg['cores'] if phase == 'train' else max(1, cfg['cores'] - cfg['workers'])
    torch.set_num_threads(n)
    return n


def open_arena(cfg, seed=0):
    """The game runner: a Fleet of ``players`` single-threaded processes, or (0, or with a remote network,
    whose large batches one process serves best) one Arena with ``workers`` engines."""
    if cfg.get('players', 0) > 0 and not cfg.get('infer_host'):
        from .fleet import Fleet
        return Fleet(cfg['players'], cfg.get('player_envs', 4), cfg['size'], seed)
    return Arena(workers=cfg['workers'], envs_per_worker=cfg['envs_per_worker'], size=cfg['size'], seed=seed)


def game_mode(cfg, index, size=0, players=2):
    """Game ``index`` of a batch plays mode ``modes[index % len(modes)]`` with that mode's horizon
    (recipes.horizon: longer on larger maps and with more players when ``scale_turns`` is on)."""
    modes = mode_list(cfg['modes'])
    mode = modes[index % len(modes)]
    return mode, horizon(cfg, mode, size, players)


def result_value(result, seat, cfg):
    """Training result for ``seat``: +1 win, -1 loss, 0 draw (in a free for all, +1 for first place
    down to -1 for the first one out); a game only adjudicated at its turn cap counts ``cap_reward``
    so that a real conquest is always worth more."""
    outcome = getattr(result, 'outcome', None) or {}
    score = outcome[seat] if seat in outcome else result.score1 if seat == 1 else 1 - result.score1
    return (2 * score - 1) * (cfg['cap_reward'] if result.ending == 'cap' else 1.0)


def game_size(cfg, rng, block):
    """Map size of a game: drawn from ``sizes`` per game with ``size_mix``, else one size per
    generation (``block``) as before."""
    options = size_list(cfg)
    if cfg.get('size_mix'):
        return options[int(rng.integers(len(options)))]
    return options[block % len(options)]


def ffa_game(index, seed, pool, cfg, rng, size, league=None):
    """A free for all of 3..``ffa_players`` players on a map large enough for them, the learner in seat 1.

    Every other seat is a built-in bot with probability ``ffa_bots`` (at ``ffa_bot_difficulty``; -1 draws
    Normal, Hard or Crazy per game), else a
    league opponent with probability ``ffa_league`` (``league()`` names one), else another copy of the
    learner. Only the learner's seats are recorded. Copies of oneself alone settle into conventions
    of their own that do not carry over to other players (Diplomacy: Bakhtin et al. 2021), so mixed
    tables teach free-for-all play against the opponents the agent will meet."""
    players = int(rng.integers(3, cfg.get('ffa_players', 4) + 1))
    size = min(30, max(size or cfg['size'], FFA_SIZE[players]))
    mode, turns = game_mode(cfg, index, size, players)
    bots = int(rng.binomial(players - 1, cfg['ffa_bots'])) if cfg.get('ffa_bots') else 0
    seats = {1: 'learner'}
    for k in range(2, players - bots + 1):           # caller-controlled seats come first, the bots take the rest
        seats[k] = league() if league and cfg.get('ffa_league') and rng.random() < cfg['ffa_league'] else 'learner'
    seats.update({k: 'bot' for k in range(players - bots + 1, players + 1)})
    record = tuple(k for k, name in seats.items() if name == 'learner')
    level = cfg.get('ffa_bot_difficulty', 3)
    difficulty = (int(rng.integers(1, 4)) if level < 0 else level) if bots else cfg.get('difficulty', 1)
    return Game(index, seed, tribes_for(seed, pool, players), seats, record=record, mode=mode, turns=turns,
                difficulty=difficulty, size=size)


def by_mode(results, name=None):
    """Per-mode summary: score (for ``name``, else seat 1), games, conquest and cap rates, average turns."""
    out = {}
    for mode in sorted({r.mode for r in results}):
        rs = [r for r in results if r.mode == mode]
        scores = [score_for(r, name) if name else r.score1 for r in rs]
        out[MODES[mode]] = dict(score=float(np.mean(scores)), games=len(rs),
                                conquest=float(np.mean([r.ending == 'conquest' for r in rs])),
                                capped=float(np.mean([r.ending == 'cap' for r in rs])),
                                avg_turns=float(np.mean([r.turns for r in rs])))
    return out


def selfplay(arena, model, cfg, run_seed, block, opponents=(), progress=None, should_stop=None, weights=None):
    """One generation of games. A ``league_fraction`` of games pit the learner against
    a model from ``opponents`` (picked in proportion to ``weights``, else uniformly), and a
    ``bot_fraction`` against the built-in bot at ``bot_difficulty``, and an ``ffa_fraction``
    are free for alls of 3..``ffa_players`` learner copies; only the learner's seats are
    recorded. ``sizes`` (comma list) gives the map sizes: drawn per game with ``size_mix``
    (the batch pads smaller boards), else cycled per generation."""
    pool = tribe_pool(cfg['tribes'])
    rng = np.random.default_rng(seed_of(run_seed, SELFPLAY, block, 999_983))
    size_rng = np.random.default_rng(seed_of(run_seed, SELFPLAY, block, 999_961))
    served = remote_inference(model, cfg)
    policies = {'learner': Policy(served, cfg['temperature'], 'learner', explore_weights(cfg.get('explore_kinds')))}
    if opponents:
        w = np.asarray(weights if weights is not None else [1.0] * len(opponents), dtype=float)
        w = w / w.sum() if w.sum() > 0 else np.full(len(opponents), 1.0 / len(opponents))
    games, league, ffa_indices = [], 0, set()

    def league_seat():
        """A league opponent for one seat (its policy registered on first use)."""
        name, opponent = opponents[int(rng.choice(len(opponents), p=w))]
        key = 'league:' + name
        policies.setdefault(key, Policy(remote_inference(opponent, cfg), cfg['temperature'], key))
        return key

    for i in range(cfg['games']):
        seed = seed_of(run_seed, SELFPLAY, block, i)
        tribes = tribes_for(seed, pool)
        size = game_size(cfg, size_rng, block)
        mode, turns = game_mode(cfg, i, size)
        draw = rng.random()
        ffa = cfg.get('ffa_fraction', 0.0)
        if draw < ffa:
            games.append(ffa_game(i, seed, pool, cfg, rng, size, league_seat if opponents else None))
            ffa_indices.add(i)
            continue
        draw -= ffa
        if draw < cfg.get('bot_fraction', 0.0):
            bots = bot_count(cfg, int(rng.integers(1 << 30)))
            games.append(bot_game(i, seed, pool, 'learner', cfg, mode, turns, cfg.get('bot_difficulty', 3), size, record=(1,),
                                  bots=bots))
        elif draw < cfg.get('bot_fraction', 0.0) + cfg.get('persona_fraction', 0.0):
            # The learner against a copy of itself forced into a random style (an unrecorded seat).
            policies.setdefault('persona', Policy(served, cfg['temperature'], 'persona'))
            seat = 1 + i % 2
            games.append(Game(i, seed, tribes, {seat: 'learner', 3 - seat: 'persona'}, record=(seat,), mode=mode, turns=turns,
                              difficulty=cfg.get('difficulty', 1), size=size, persona={3 - seat: strategy.persona(rng)}))
        elif opponents and draw < cfg.get('bot_fraction', 0.0) + cfg.get('persona_fraction', 0.0) + cfg['league_fraction']:
            key = league_seat()
            seat = 1 + i % 2
            games.append(Game(i, seed, tribes, {seat: 'learner', 3 - seat: key}, record=(seat,), mode=mode, turns=turns,
                              difficulty=cfg.get('difficulty', 1), size=size))
            league += 1
        else:
            games.append(Game(i, seed, tribes, {1: 'learner', 2: 'learner'}, record=(1, 2), mode=mode, turns=turns,
                              difficulty=cfg.get('difficulty', 1), size=size))
    if cfg.get('strategy_fixed'):                     # e.g. an exploiter told to win with one plan
        for game in games:
            for seat, name in game.seats.items():
                if name == 'learner':
                    game.strategy[seat] = strategy.code(strategy.CANDIDATES[cfg['strategy_fixed']])
    elif cfg.get('strategy_fraction', 0.0) > 0:        # practise every strategy: hand learner seats random codes
        srng = np.random.default_rng(seed_of(run_seed, SELFPLAY, block, 999_979))
        for game in games:
            for seat, name in game.seats.items():
                if name == 'learner' and srng.random() < cfg['strategy_fraction']:
                    game.strategy[seat] = strategy.draw(srng)
    explore_seats(games, cfg, np.random.default_rng(seed_of(run_seed, SELFPLAY, block, 999_953)))
    rollout = Rollout()
    started = time.perf_counter()
    remote, games = split_remote(games, cfg)
    pending = start_remote(remote, policies, cfg)
    results = arena.play(games, policies, rollout=rollout, progress=progress, should_stop=should_stop)
    data = rollout.finish()
    remote_stats = None
    if pending is not None:
        extra, more, remote_stats = finish_remote(pending, arena, policies, progress, should_stop)
        results = sorted(results + more, key=lambda r: r.index)
        from .remote import merge_rollouts
        data = merge_rollouts([data] + ([extra] if extra is not None else [])) or data
    finals = {(r.index, seat): (result_value(r, seat, cfg), r.final_potential[seat], r.final_cities[seat])
              for r in results for seat in r.final_potential}
    ffa = [r for r in results if r.index in ffa_indices]
    mixed = [r for r in ffa if set(r.seats.values()) != {'learner'}]
    own = [r for r in results if len(r.tribes) == 2 and r.seats[1] == r.seats[2]]
    versus = [r for r in results if len(r.tribes) == 2 and r.seats[1] != r.seats[2] and 'bot' not in r.seats.values()
              and 'persona' not in r.seats.values()]
    styled = [r for r in results if 'persona' in r.seats.values()]
    bots = [r for r in results if 'bot' in r.seats.values() and r.index not in ffa_indices]
    by_opponent = {}
    for r in versus:
        other = next(v for v in r.seats.values() if v != 'learner')[len('league:'):]
        by_opponent.setdefault(other, []).append(score_for(r, 'learner'))
    stats = dict(games=len(results), league_games=league, decisions=len(data['action']),
                 seconds=time.perf_counter() - started,
                 avg_turns=float(np.mean([r.turns for r in results])) if results else None,
                 seat1_score=float(np.mean([r.score1 for r in own])) if own else None,
                 conquest=float(np.mean([r.ending == 'conquest' for r in results])) if results else None,
                 league_score=float(np.mean([score_for(r, 'learner') for r in versus])) if versus else None,
                 league_by_opponent={k: [float(sum(v)), len(v)] for k, v in by_opponent.items()},
                 persona_games=len(styled), persona_score=float(np.mean([score_for(r, 'learner') for r in styled])) if styled else None,
                 bot_train_games=len(bots), bot_train_score=float(np.mean([r.score1 for r in bots])) if bots else None,
                 ffa_games=len(ffa), ffa_players=float(np.mean([len(r.tribes) for r in ffa])) if ffa else None,
                 ffa_turns=float(np.mean([r.turns for r in ffa])) if ffa else None,
                 ffa_conquest=float(np.mean([r.ending == 'conquest' for r in ffa])) if ffa else None,
                 ffa_mixed_games=len(mixed),
                 ffa_mixed_score=float(np.mean([r.outcome.get(1, 0.0) for r in mixed])) if mixed else None,
                 sizes={int(k): int(v) for k, v in zip(*np.unique([r.size for r in results], return_counts=True))} if results else {},
                 modes=by_mode(own) if own else {})
    stats['decisions_per_s'] = stats['decisions'] / max(stats['seconds'], 1e-9)
    stats['remote'] = remote_stats
    return data, finals, stats


def explore_seats(games, cfg, rng):
    """Mark an ``explore_fraction`` of the recorded learner seats as exploring: a share ``explore_eps`` of
    their decisions is drawn from arena.explore_proposal (kinds weighted by ``explore_kinds``) instead of
    the network. A converged self-play policy stops trying the attacks, tech paths and abilities it has
    learned to avoid, and its opponents (copies of itself) never show it what they would do; occasional
    random moves keep those lines in the data, and PPO learns from the ones that pay (ppo.py)."""
    if cfg.get('explore_fraction', 0.0) <= 0 or cfg.get('explore_eps', 0.0) <= 0:
        return 0
    marked = 0
    for game in games:
        for seat in game.record:
            if game.seats.get(seat) == 'learner' and rng.random() < cfg['explore_fraction']:
                game.explore[seat] = float(cfg['explore_eps'])
                marked += 1
    return marked


def split_remote(games, cfg):
    """(games for ``play_host``, games for here): every game whose index falls in the remote share."""
    share = cfg.get('remote_fraction', 0.0) if cfg.get('play_host') else 0.0
    if share <= 0:
        return [], games
    remote = [g for g in games if (g.index * 0.6180339887) % 1.0 < share]
    keep = [g for g in games if (g.index * 0.6180339887) % 1.0 >= share]
    return remote, keep


def start_remote(games, policies, cfg):
    """Play ``games`` on ``cfg['play_host']`` in a background thread; None when there are none."""
    if not games:
        return None
    import threading
    from .remote import play_remote
    box = dict(games=games)

    def work():
        try:
            box['data'], box['results'], box['seconds'] = play_remote(cfg['play_host'], games, policies, cfg,
                                                                      python=cfg.get('train_python', 'venv/bin/python'))
        except Exception as error:  # noqa: BLE001 - reported, and the games are replayed here
            box['error'] = f'{type(error).__name__}: {str(error)[:300]}'

    box['thread'] = threading.Thread(target=work, daemon=True)
    box['thread'].start()
    return box


def finish_remote(box, arena, policies, progress=None, should_stop=None):
    """Wait for the remote games; if they failed, play them here. Returns (rollout, results, stats)."""
    box['thread'].join()
    if 'error' in box:
        rollout = Rollout()
        results = arena.play(box['games'], policies, rollout=rollout, progress=progress, should_stop=should_stop)
        return rollout.finish(), results, dict(games=len(box['games']), error=box['error'], replayed_here=True)
    data = box['data']
    return data, box['results'], dict(games=len(box['results']), seconds=box['seconds'],
                                      decisions=0 if data is None else len(data['action']))


def size_list(cfg):
    return size_list_of(cfg)


def learn(model, optimizer, data, finals, cfg, seed=0, progress=None, should_stop=None, teacher=None, teacher_coef=0.0, device='cpu'):
    adv, ret, mc = ppo.targets(data, finals, cfg['shaping'], cfg['gae_lambda'], cfg['city_shaping'],
                               cfg.get('strategy_reward', 0.0), cfg.get('lead_reward', True), cfg.get('turn_lambda', 0.0),
                               cfg.get('value_lambda', 0.0))
    before = ppo.prequential(data, mc)
    aux_coef = cfg.get('aux_coef', 0.0) if hasattr(model, 'aux_tiles') else 0.0
    aux = ppo.aux_targets(data, finals, cfg.get('aux_horizon', 5)) if aux_coef > 0 else None
    started = time.perf_counter()
    history = ppo.train(model, optimizer, data, adv, ret, epochs=cfg['train_epochs'], minibatch=cfg['minibatch'],
                        clip=cfg['clip'], value_coef=cfg['value_coef'], entropy_coef=cfg['entropy_coef'],
                        target_kl=cfg['target_kl'], seed=seed, progress=progress, should_stop=should_stop,
                        teacher=teacher, teacher_coef=teacher_coef, device=device, aux=aux, aux_coef=aux_coef,
                        sil_coef=cfg.get('sil_coef', 0.0), adv_keep=cfg.get('adv_keep', 1.0),
                        processes=cfg.get('trainers', 0) if device == 'cpu' else 0, value_share=cfg.get('value_share', 1.0),
                        symmetry=cfg.get('symmetry', False), temperature=cfg.get('temperature', 1.0))
    last = history[-1] if history else {}
    return dict(prequential=before, epochs=history, seconds=time.perf_counter() - started,
                entropy=last.get('entropy'), kl=last.get('kl'), clipfrac=last.get('clipfrac'),
                policy_loss=last.get('policy'), value_loss=last.get('value'), teacher_kl=last.get('teacher_kl'),
                aux_loss=last.get('aux') if aux_coef > 0 else None,
                explored=int(ppo.explored(data).sum()), exploring=int(ppo.exploring(data).sum()), sil_loss=last.get('sil') if cfg.get('sil_coef', 0.0) > 0 else None,
                teacher_coef=teacher_coef if teacher is not None else None)


def match(arena, a, b, pairs, cfg, run_seed, kind, block, progress=None, start=0):
    """Seat-reversed pairs of ``a`` against ``b``; returns ordered pair scores for ``a``."""
    pool = tribe_pool(cfg['tribes'])
    seeds = [seed_of(run_seed, kind, block, start + k) for k in range(pairs)]
    policies = {'a': Policy(remote_inference(a, cfg), cfg['match_temperature'], 'a'),
                'b': Policy(remote_inference(b, cfg), cfg['match_temperature'], 'b')}
    sizes = size_list(cfg) if cfg.get('size_mix') else [0]       # pairs cycle through the sizes trained on
    games = paired_games(('a', 'b'), seeds, pool, mode_list(cfg['modes']),
                         (lambda mode, size: horizon(cfg, mode, size)) if cfg.get('scale_turns') else horizons(cfg),
                         start, cfg.get('difficulty', 1), sizes)
    results = arena.play(games, policies, progress=progress)
    return pair_scores(results, 'a'), results


def bot_count(cfg, k):
    """Number of built-in bots in game ``k``: ``bot_players``, or with ``bot_mix`` 1..``bot_players`` in turn."""
    n = cfg.get('bot_players', 1)
    return 1 + k % n if cfg.get('bot_mix') else n


def bot_game(index, seed, pool, name, cfg, mode, turns, difficulty, size=0, record=(), bots=None):
    """``name`` in seat 1 against ``bots`` (default ``bot_players``) built-in bots (more than one: free
    for all). With ``bot_mix`` a free for all is played on a map of at least ``recipes.FFA_SIZE``."""
    players = 1 + (bots or cfg.get('bot_players', 1))
    if cfg.get('bot_mix') and players > 2:
        size = min(30, max(size or cfg['size'], FFA_SIZE[players]))
    seats = {1: name, **{k: 'bot' for k in range(2, players + 1)}}
    if cfg.get('scale_turns'):
        turns = horizon(cfg, mode, size, players)
    elif players > 2:
        turns += cfg.get('bot_extra_turns', 0)
    return Game(index, seed, tribes_for(seed, pool, players), seats, record=record, difficulty=difficulty,
                mode=mode, turns=turns, size=size)


def bot_match(arena, model, games, difficulty, cfg, run_seed, block, progress=None):
    """The external yardstick: ``games`` against the built-in bot(s). Map size ``bot_size``, else
    (with ``size_mix``) cycling through the sizes trained on, else the arena's."""
    pool = tribe_pool(cfg['tribes'])
    sizes = [cfg['bot_size']] if cfg.get('bot_size') else size_list(cfg) if cfg.get('size_mix') else [0]
    batch = []
    for i in range(games):
        seed = seed_of(run_seed, BOT, block, i)
        mode, turns = game_mode(cfg, i, sizes[i % len(sizes)])
        batch.append(bot_game(i, seed, pool, 'model', cfg, mode, turns, difficulty, sizes[i % len(sizes)], bots=bot_count(cfg, i)))
    results = arena.play(batch, {'model': Policy(remote_inference(model, cfg), cfg['match_temperature'], 'model')}, progress=progress)
    return [r.score1 for r in results], results


def remote_inference(model, cfg):
    """``model`` served by the recipe's ``infer_host`` GPU (polylearn/inference.py), or unchanged."""
    if not cfg.get('infer_host'):
        return model
    from .inference import remote
    return remote(model, cfg)


def clone(model):
    twin = copy.deepcopy(model)
    twin.eval()
    return twin
