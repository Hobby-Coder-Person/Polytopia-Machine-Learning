"""Recipe defaults and validation. Import-light: the dashboard uses it without torch."""
import math
import secrets

# Learning recipe shared by every trainer. The defaults train for range: every tribe, three map
# sizes mixed inside each generation, all three game modes (half of the games Domination), a fifth
# of the games as 3-4 player free-for-alls (half their other seats built-in bots, some league
# opponents: ``ffa_bots``, ``ffa_league``), turn caps that grow with the map and the player count,
# the network's board-vision parts (model.FEATURES) and its auxiliary heads (``aux_coef``,
# ppo.aux_targets). Runs from before these keys existed resume without them (perpetual.LEGACY).
RECIPE = dict(modes='2,2,1,3', games=144, turns=30, domination_turns=50, glory_turns=60, cap_reward=0.5,
              city_shaping=0.2, size=11, tribes='all', train_epochs=2, lr=3e-4, minibatch=1024,
              clip=0.2, entropy_coef=0.01, value_coef=0.5, shaping=0.25, gae_lambda=0.95, target_kl=0.05,
              temperature=1.0, league_fraction=0.2, match_temperature=0.5, cores=6, workers=3,
              envs_per_worker=24, width=48, blocks=4, difficulty=1, teacher_coef=0.0, teacher_decay=0.85,
              bot_fraction=0.0, sizes='11,14,16', league_models='', league_self=True, pfsp=0.0,
              bot_players=1, bot_size=0, bot_extra_turns=0, strategy_fraction=0.0, strategy_reward=0.0,
              train_host='', train_python='venv/bin/python', strategy_fixed='',
              persona_fraction=0.0, play_host='', remote_fraction=0.0, infer_host='',
              ffa_fraction=0.2, ffa_players=4, size_mix=True, scale_turns=True, vision=True, bot_mix=False, lead_reward=True,
              aux_coef=0.1, aux_horizon=5, ffa_bots=0.5, ffa_league=0.25, ffa_bot_difficulty=-1,
              explore_fraction=0.0, explore_eps=0.05, explore_kinds='', sil_coef=0.0, adv_keep=1.0,
              turn_lambda=0.0, value_lambda=0.0, value_share=1.0, players=0, player_envs=4, trainers=0,
              symmetry=False)

# The settings before the range defaults (one map size, regular tribes, Domination, two players,
# fixed turn caps). Measurement tools layer them over RECIPE so that their documented setups and
# older reports stay comparable; anything given on their command line still wins.
CLASSIC = dict(modes='2', tribes='regular', sizes='', ffa_fraction=0.0, size_mix=False, scale_turns=False)

# Perpetual loop: measurement, promotion, rollback and storage.
PERPETUAL = dict(RECIPE, generations=0, telemetry_games=48, panel_games=24, bot_games=24, bot_difficulty=0, bot_every=1, panel_every=1,
                 alpha=0.05, trigger_score=0.55, rung_batch_pairs=24, rung_max_pairs=960,
                 rollback_score=0.42, rollback_window=3, keep_generations=20, persist_optimizer=True,
                 min_free_gb=5.0, run_budget_gb=20.0, ema_decay=0.0, seed=None)

# Tiny budgets that exercise every stage in a couple of minutes. Not a strength test.
SMOKE = dict(games=8, turns=6, domination_turns=8, glory_turns=8, telemetry_games=4, panel_games=2, bot_games=2, workers=2, envs_per_worker=4,
             rung_batch_pairs=2, rung_max_pairs=4, minibatch=256, trigger_score=0.5)

# Named starting points, layered over the defaults. ``continue``: train on from a model whose critic predicts
# the result (the recommended one): no shaping, a critic taught by results on turned boards, and self-play
# close to how the model is used, greedily.
PRESETS = {'continue': dict(shaping=0.0, city_shaping=0.0, lead_reward=False, value_lambda=1.0, value_share=0.1, symmetry=True,
                            gae_lambda=0.97, turn_lambda=0.8, temperature=0.3, match_temperature=0.0, lr=1e-4, entropy_coef=0.001,
                            minibatch=4096, adv_keep=0.5, target_kl=0.02, ema_decay=0.9, bot_fraction=0.2, bot_mix=True, bot_players=3,
                            bot_difficulty=3, league_fraction=0.15)}

LIMITS = dict(games=(2, 100000), turns=(3, 200), domination_turns=(3, 300), glory_turns=(3, 300),
              cap_reward=(0.0, 1.0), city_shaping=(0.0, 10.0), size=(11, 30), train_epochs=(1, 50), lr=(1e-6, 0.1),
              minibatch=(32, 16384), clip=(0.01, 1.0), entropy_coef=(0.0, 1.0), value_coef=(0.0, 10.0),
              shaping=(0.0, 10.0), gae_lambda=(0.0, 1.0), target_kl=(0.0, 10.0), temperature=(0.05, 5.0),
              league_fraction=(0.0, 1.0), match_temperature=(0.0, 5.0), cores=(1, 16), workers=(1, 16),
              envs_per_worker=(1, 128), width=(8, 256), blocks=(1, 16), difficulty=(0, 3), teacher_coef=(0.0, 10.0),
              teacher_decay=(0.0, 1.0), bot_fraction=(0.0, 1.0), pfsp=(0.0, 10.0), bot_players=(1, 7), bot_size=(0, 30), bot_extra_turns=(0, 200),
              strategy_fraction=(0.0, 1.0), strategy_reward=(0.0, 10.0), persona_fraction=(0.0, 1.0), remote_fraction=(0.0, 1.0), generations=(0, 1000000),
              ffa_fraction=(0.0, 1.0), ffa_players=(3, 8), aux_coef=(0.0, 10.0), aux_horizon=(1, 50),
              ffa_bots=(0.0, 1.0), ffa_league=(0.0, 1.0), ffa_bot_difficulty=(-1, 3),
              explore_fraction=(0.0, 1.0), explore_eps=(0.0, 1.0), sil_coef=(0.0, 10.0), adv_keep=(0.05, 1.0),
              turn_lambda=(0.0, 1.0), value_lambda=(0.0, 1.0), value_share=(0.001, 1.0), players=(0, 64), player_envs=(1, 128), trainers=(0, 64),
              telemetry_games=(2, 10000), panel_games=(0, 10000), bot_games=(0, 10000), bot_every=(1, 1000), panel_every=(1, 1000), bot_difficulty=(0, 3),
              alpha=(1e-6, 0.5), trigger_score=(0.5, 1.0), rung_batch_pairs=(1, 10000),
              rung_max_pairs=(1, 100000), rollback_score=(0.0, 0.5), rollback_window=(1, 1000),
              keep_generations=(1, 100000), min_free_gb=(0.1, 10000.0), run_budget_gb=(0.1, 10000.0), ema_decay=(0.0, 0.999),
              seed=(0, 1_000_000_000))
FLOATS = {'cap_reward', 'city_shaping', 'lr', 'clip', 'entropy_coef', 'value_coef', 'shaping', 'gae_lambda', 'target_kl', 'temperature',
          'league_fraction', 'match_temperature', 'alpha', 'teacher_coef', 'bot_fraction', 'pfsp', 'strategy_fraction', 'strategy_reward', 'persona_fraction', 'remote_fraction', 'teacher_decay', 'trigger_score', 'rollback_score', 'min_free_gb',
          'run_budget_gb', 'ffa_fraction', 'aux_coef', 'ffa_bots', 'ffa_league', 'explore_fraction', 'explore_eps', 'sil_coef', 'ema_decay', 'adv_keep', 'turn_lambda', 'value_lambda', 'value_share'}
BOOLEANS = {'persist_optimizer', 'league_self', 'size_mix', 'scale_turns', 'vision', 'bot_mix', 'lead_reward', 'symmetry'}
STRINGS = {'tribes', 'modes', 'sizes', 'league_models', 'train_host', 'train_python', 'strategy_fixed', 'play_host', 'infer_host',
           'explore_kinds'}
MODE_IDS = {1, 2, 3}           # Perfection, Domination, Glory
# A running campaign may change any setting except these; network depth may only grow, and the
# network's vision parts may be switched on but not off.
FROZEN = ('seed', 'width', 'alpha')
TURN_LIMIT = 300                # the longest horizon ``horizon`` returns
FFA_SIZE = {3: 14, 4: 14, 5: 16, 6: 16, 7: 18, 8: 18}     # smallest map for a free for all of n players
EVEN = ('telemetry_games', 'panel_games')
TRIBE_IDS = set(range(2, 18))
UNSAFE = set(' ;&|`$<>"\'\\')      # characters refused in a host or interpreter path (they reach a remote shell)


def validate(values, defaults=PERPETUAL):
    """Return a complete, checked recipe from ``values`` layered over ``defaults``."""
    c = {k: values.get(k, v) for k, v in defaults.items()}
    if c.get('seed') is None and 'seed' in c:
        c['seed'] = secrets.randbelow(1_000_000_000)
    for key, value in c.items():
        if key in BOOLEANS:
            if type(value) is not bool:
                raise ValueError(f'{key.replace("_", " ")} must be true or false')
        elif key in STRINGS:
            if key == 'modes':
                try:
                    ids = [int(v) for v in str(value).replace(' ', '').split(',') if v]
                except ValueError:
                    ids = []
                if not ids or not set(ids) <= MODE_IDS:
                    raise ValueError('modes must be a comma list of 1 (Perfection), 2 (Domination) or 3 (Glory)')
                continue
            if key == 'sizes':
                try:
                    sizes = [int(v) for v in str(value).replace(' ', '').split(',') if v]
                except ValueError:
                    sizes = [0]
                if not isinstance(value, str) or any(not 11 <= v <= 30 for v in sizes):
                    raise ValueError('sizes must be empty or a comma list of map sizes 11–30')
                continue
            if key == 'strategy_fixed':
                from .strategy import CANDIDATES
                if value and value not in CANDIDATES:
                    raise ValueError(f'strategy fixed must be empty or one of: {", ".join(CANDIDATES)}')
                continue
            if key in ('train_host', 'train_python', 'play_host', 'infer_host'):
                if not isinstance(value, str) or any(ch in value for ch in UNSAFE):
                    raise ValueError(f'{key.replace("_", " ")} must be a plain user@host or path')
                continue
            if key == 'explore_kinds':
                try:
                    weights = explore_weights(value) if isinstance(value, str) else None
                except ValueError:
                    weights = False
                if not isinstance(value, str) or weights is False or any(w < 0 for w in (weights or {}).values()):
                    raise ValueError('explore kinds must be empty or a comma list kind:weight, e.g. 2:3,5:3')
                continue
            if key == 'league_models':
                if not isinstance(value, str):
                    raise ValueError('league models must be a comma list of model paths')
                from pathlib import Path
                root = Path(__file__).resolve().parents[1]
                missing = [v for v in league_paths(value) if not (root / v).is_file()]
                if missing:
                    raise ValueError(f'league model not found: {missing[0]}')
                continue
            if not isinstance(value, str) or not value.strip():
                raise ValueError('tribes must be regular, all, or a comma list of tribe ids')
            if value not in ('regular', 'all'):
                try:
                    ids = [int(v) for v in value.replace(' ', '').split(',') if v]
                except ValueError:
                    ids = []
                if not ids or not set(ids) <= TRIBE_IDS:
                    raise ValueError('tribes must be regular, all, or a comma list of tribe ids 2–17')
        elif key in LIMITS:
            low, high = LIMITS[key]
            if key in FLOATS and type(value) is int:
                value = c[key] = float(value)
            allowed = (float,) if key in FLOATS else (int,)
            if type(value) not in allowed or not math.isfinite(value) or not low <= value <= high:
                raise ValueError(f'{key.replace("_", " ")} must be {low}–{high}')
    for key in EVEN:
        if key in c and c[key] % 2:
            raise ValueError(f'{key.replace("_", " ")} must be even: games are seat-reversed pairs')
    if c.get('league_fraction', 0) + c.get('bot_fraction', 0) + c.get('persona_fraction', 0) + c.get('ffa_fraction', 0) > 1:
        raise ValueError('league, bot, persona and free-for-all fractions must add up to at most 1')
    if c['workers'] >= c['cores'] and c['cores'] > 1:
        raise ValueError('Leave at least one core for inference: workers must be fewer than cores')
    return c


def explore_weights(text):
    """'2:3,5:3' (kind id: weight) -> {2: 3.0, 5: 3.0}; empty -> None (every kind alike)."""
    out = {}
    for part in str(text or '').replace(' ', '').split(','):
        if part:
            k, _, w = part.partition(':')
            out[int(k)] = float(w or 1.0)
    return out or None


def league_paths(text):
    """Model paths (relative to the project) listed in ``league_models``."""
    return [v.strip() for v in str(text or '').replace(';', ',').split(',') if v.strip()]


def horizons(c):
    """Turn horizon per mode: Perfection's limit, Domination's and Glory's adjudication caps."""
    return {1: c['turns'], 2: c['domination_turns'], 3: c['glory_turns']}


def horizon(c, mode, size=0, players=2):
    """Turn horizon of one game. With ``scale_turns`` the Domination and Glory caps grow by two
    turns per map size above 11 and five per player above two, so that conquest stays possible
    on large maps; Perfection's turn limit is a rule of the mode and never changes."""
    base = horizons(c)[mode]
    if mode == 1 or not c.get('scale_turns'):
        return base
    size = size or c['size']
    return min(TURN_LIMIT, base + 2 * max(0, size - 11) + 5 * max(0, players - 2))


def sizes(c):
    """Map sizes the recipe trains on (``sizes``, else ``size``)."""
    text = str(c.get('sizes') or '').replace(' ', '')
    return [int(v) for v in text.split(',') if v] or [c['size']]


def changes(old, new):
    """{key: [old, new]} for settings that differ; refuses frozen ones and shrinking depth."""
    diff = {k: [old.get(k), v] for k, v in new.items() if k in PERPETUAL and old.get(k) != v}
    frozen = [k for k in diff if k in FROZEN]
    if frozen:
        raise ValueError(f'{", ".join(frozen)} cannot change inside a run; start a new run from one of its models')
    if 'blocks' in diff and diff['blocks'][0] is not None and diff['blocks'][1] < diff['blocks'][0]:
        raise ValueError('Network depth can grow but not shrink inside a run')
    if 'vision' in diff and diff['vision'][0] and not diff['vision'][1]:
        raise ValueError('The network vision parts can be switched on inside a run but not off')
    return diff
