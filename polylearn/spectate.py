"""Record one game for the dashboard's Watch view.

Plays a model against another model or the game's built-in bot with a single
worker and one CPU thread, and appends one frame per decision to frames.jsonl.
Observations respect fog of war, so the spectator map merges what each
caller-controlled player can see; against the bot it is the model's own view.

  python -m polylearn.spectate --a MODEL --b MODEL|bot [--difficulty 0-3] --out FOLDER
"""
import argparse
import json
from pathlib import Path
import sys
import time

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = 'polylearn'   # noqa: A001

import numpy as np  # noqa: E402

from .artifact_io import atomic_json  # noqa: E402
from .encoding import INDEX  # noqa: E402

FIELDS = dict(t='terrain', u='unit_type', h='unit_health', im='improvement', r='resource', c='capital',
              p='city_population', cl='climate', il='improvement_level', rd='road')
MAX_FRAMES = 4000
PARAMETER_ENUMS = dict(TrainCommand='UnitData.Type', UpgradeCommand='UnitData.Type', ResearchCommand='TechData.Type',
                       BuildCommand='ImprovementData.Type', CityRewardCommand='CityReward')


CITY_REWARDS = {1: 'CityWall', 2: 'Park', 3: 'Workshop', 4: 'Explorer', 5: 'BorderGrowth', 6: 'SuperUnit',
                7: 'Resources', 8: 'PopulationGrowth', 11: 'Rebellion', 13: 'Poison'}


def enum_names(root=None):
    """{enum: {value: name}} for action labels: the reflection dump (dumps/enums.json) if this machine
    has one, else the extracted game data (unit, tech and building names) and the city-reward table."""
    root = Path(root) if root else Path(__file__).resolve().parents[1]
    try:
        enums = json.loads((root / 'dumps/enums.json').read_text(encoding='utf-8'))
        return {enum: {v: k for k, v in enums[enum].items()} for enum in set(PARAMETER_ENUMS.values())}
    except (OSError, ValueError, KeyError):
        pass
    out = {'CityReward': CITY_REWARDS}
    files = sorted(root.glob('gamedata/GameLogicData*.json'), key=lambda p: int(p.stem.removeprefix('GameLogicData') or 0))
    if files:
        data = json.loads(files[-1].read_text(encoding='utf-8-sig'))
        for enum, key in (('UnitData.Type', 'unitData'), ('TechData.Type', 'techData'), ('ImprovementData.Type', 'improvementData')):
            out[enum] = {v['idx']: name.replace('_', ' ').title().replace(' ', '') for name, v in data.get(key, {}).items()
                         if isinstance(v, dict) and 'idx' in v}
    return out


def namer(kinds):
    """Readable labels from an action's feature row: 'Train Warrior', 'Move', 'Research Riding'."""
    names = enum_names()
    lookup = {kind: names.get(enum, {}) for kind, enum in PARAMETER_ENUMS.items()}

    def label(row):
        kind = kinds[row[0]] if 0 <= row[0] < len(kinds) else f'Action {row[0]}'
        verb = kind.removesuffix('Command')
        verb = {'EndTurn': 'End turn', 'CityReward': 'City reward', 'ExamineRuins': 'Examine ruins',
                'PeaceRequestResponse': 'Answer peace request', 'HealOthers': 'Heal others'}.get(verb, verb)
        detail = lookup.get(kind, {}).get(int(row[5]))
        return f'{verb} {detail}' if detail else verb
    return label


def merged(views, size):
    """Spectator tiles from each player's latest observation (visible beats remembered)."""
    h, w = size
    out = {k: np.zeros(h * w, dtype=np.int64) for k in (*FIELDS, 'o', 'uo', 'v')}
    for seat, planes in sorted(views.items(), key=lambda item: -item[0]):  # player 1 written last wins ties
        other = 3 - seat
        visible = planes[INDEX['visible']].reshape(-1) > 0
        known = planes[INDEX['terrain']].reshape(-1) > 0
        for code, name in FIELDS.items():
            values = planes[INDEX[name]].reshape(-1)
            values = np.rint(values * 10) if name == 'unit_health' else values
            take = visible if name in ('unit_type', 'unit_health') else known
            out[code] = np.where(take, values.astype(np.int64), out[code])
        own = planes[INDEX['owner_self']].reshape(-1) > 0
        enemy = planes[INDEX['owner_enemy']].reshape(-1) > 0
        out['o'] = np.where(known, np.where(own, seat, np.where(enemy, other, 0)), out['o'])
        uself = planes[INDEX['unit_self']].reshape(-1) > 0
        uenemy = planes[INDEX['unit_enemy']].reshape(-1) > 0
        out['uo'] = np.where(visible, np.where(uself, seat, np.where(uenemy, other, 0)), out['uo'])
        out['v'] = np.maximum(out['v'], np.where(visible, 2, np.where(known, 1, 0)))
    return {k: v.tolist() for k, v in out.items()}


def main(argv=None):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--a', required=True); ap.add_argument('--b', required=True)
    ap.add_argument('--difficulty', type=int, default=0); ap.add_argument('--seed', type=int, default=1)
    ap.add_argument('--turns', type=int, default=30, help='turn limit (Perfection) or turn cap (Domination, Glory)')
    ap.add_argument('--mode', type=int, default=2, choices=(1, 2, 3)); ap.add_argument('--size', type=int, default=11)
    ap.add_argument('--tribes', default='regular'); ap.add_argument('--temperature', type=float, default=0.5)
    ap.add_argument('--out', required=True)
    ap.add_argument('--label-a'); ap.add_argument('--label-b')
    ap.add_argument('--search', type=int, default=0, help='model A plans each turn with turn search over this many plans')
    a = ap.parse_args(argv)
    import torch
    torch.set_num_threads(1)
    from polysharp.client import Worker
    from .arena import MODES, Game, Policy, TRIBE_NAMES, ending, inputs, tribe_pool, tribes_for
    from .model import load
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    bot = a.b == 'bot'
    policies = {1: Policy(load(a.a)[0], a.temperature)}
    if not bot:
        policies[2] = Policy(load(a.b)[0], a.temperature)
    tribes = tribes_for(a.seed, tribe_pool(a.tribes))
    meta = dict(status='running', a=a.label_a or Path(a.a).stem, b=a.label_b or ('Built-in bot' if bot else Path(a.b).stem), bot=bot,
                difficulty=a.difficulty, seed=a.seed, size=a.size, turns=a.turns, tribes=tribes,
                mode=a.mode, mode_name=MODES[a.mode],
                tribe_names=[TRIBE_NAMES.get(t, str(t)) for t in tribes], frames=0, started=time.time())
    atomic_json(out / 'meta.json', meta)
    generator = torch.Generator().manual_seed(a.seed)
    game = Game(0, a.seed, tribes, {1: 'a', 2: 'bot' if bot else 'b'}, difficulty=a.difficulty, mode=a.mode,
                turns=a.turns)
    request = dict(op='reset', env=0, seed=a.seed, size=a.size, mode=a.mode, tribes=tribes, difficulty=a.difficulty,
                   action_names=False)
    if bot:
        request.update(agents=[1], human_players=1, max_turns=a.turns + (5 if a.mode == 1 else 0))
        if a.mode == 1:
            request['turn_limit'] = a.turns
    else:
        request.update(agents=[1, 2], human_players=2, max_turns=a.turns)
    views, frames = {}, 0
    search, queue, queue_turn, worker = None, [], None, None
    try:
        worker = Worker()
        label = namer(worker.metadata['action_kinds'])
        if a.search:
            from .recipes import RECIPE
            from .search import TurnSearch
            search = TurnSearch(policies[1].model, dict(RECIPE), k=a.search, size=a.size, seed=a.seed, pool=[worker])
            for env in range(1, a.search + 1):          # candidate episodes the search loads states into
                worker.request(**dict(request, env=env))
            meta['search'] = a.search
        reply = worker.request(**request)
        with (out / 'frames.jsonl').open('w', encoding='utf-8') as sink:
            while frames < MAX_FRAMES:
                over = ending(reply, game)
                seat = int(reply.get('agent', 1))
                planes = reply['observation']['planes']
                views[seat] = planes
                frame = dict(n=frames, turn=int(reply.get('turn', 0)), player=seat,
                             scores={str(s['id']): s['score'] for s in reply.get('scores', [])},
                             **merged(views, planes.shape[1:]))
                if over:
                    score1, how = over
                    frame['action'] = {'conquest': 'Conquest', 'cap': 'Turn cap reached', 'limit': 'Game over',
                                       'engine': 'Game over'}[how]
                    sink.write(json.dumps(frame, separators=(',', ':')) + '\n'); frames += 1
                    meta.update(result=dict(score1=score1, turn=int(reply.get('turn', 0)), ending=how,
                                            terminated=how != 'cap', scores=frame['scores']))
                    break
                reply['inputs'] = inputs(reply, game, seat)
                action, _, value = policies[seat].act([reply], generator)
                action = int(action[0])
                if search and seat == 1:
                    if queue and queue_turn != reply.get('turn'):
                        queue = []                      # a plan never outlives its turn
                    if not queue:
                        queue_turn = reply.get('turn')
                        slot = dict(worker=0, main=0, cands=list(range(1, a.search + 1)), reply=reply, game=game, steps=0)
                        queue = list(search.plan([slot])[0][1])
                    planned = queue.pop(0)
                    if planned < reply['action_count']:
                        action = planned
                    else:
                        queue = []
                elif seat != 1:
                    queue = []
                row = [int(v) for v in reply['action_features'][action]]
                frame['action'] = label(row)
                frame['from'] = row[1:3] if row[1] >= 0 else None
                frame['to'] = row[3:5] if row[3] >= 0 else None
                frame['value'] = round(float(value[0]), 3)
                sink.write(json.dumps(frame, separators=(',', ':')) + '\n'); sink.flush(); frames += 1
                if frames % 25 == 0:
                    meta['frames'] = frames; atomic_json(out / 'meta.json', meta)
                reply = worker.request(op='step', env=0, action=action)
        meta.update(status='complete', frames=frames, finished=time.time())
    except BaseException as error:  # noqa: BLE001 - recorded for the page, then re-raised
        meta.update(status='failed', error=f'{type(error).__name__}: {error}', frames=frames)
        raise
    finally:
        atomic_json(out / 'meta.json', meta)
        if worker:
            worker.close()


if __name__ == '__main__':
    main()
