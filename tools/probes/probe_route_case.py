"""Ask the real engine about one recorded water-route update, search by search.

Replays a stress or oracle trace's game in the real engine (it reproduces exactly)
and stops inside the command that holds the UpdateRoutesAction ``--seq``, just
before that action runs. There it:

1. snapshots the engine state and runs Polysharp.Core's route update on it (the
   ``routes`` CLI command), which lists Core's router searches in order: player,
   endpoints, budget, allowed route terrain and the path found;
2. replays each of those searches in the engine: ``PathFinder.GetPath`` with
   ``PathFinderSettings.CreateRouterSettings`` over the same allowed terrain and
   budget. Route flags on the map are set to what Core had routed so far, so
   the "already routed" costs agree;
3. lets the command finish and reads the engine's real result.

Searches whose engine path differs from Core's are printed with per-step
accessibility and cost from both sides. The real update's tiles are compared
with Core's union and with the engine-path union, which shows whether a
difference lies in the path finder (paths differ) or in which searches the update
runs (paths agree, unions differ).

    python tools/probes/probe_route_case.py traces/stress/long_might_lakes.jsonl 24936 [--cli DLL] [--json OUT]
"""
import argparse
import ctypes as C
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from polyheadless.game import Engine, GL, NATURE_PLAYER_ID, _arr_ptr  # noqa: E402
from polyheadless.oracle import Oracle  # noqa: E402
from polyheadless.runtime import Obj, i32, u8, ret_i32, ret_bool, ret_obj  # noqa: E402

SETTINGS_SIZE = 72 - 16   # struct PathFinderSettings, unboxed


class Stop(Exception):
    pass


def find_record(trace, seq):
    """(header, init seed, the record with this seq) without parsing the whole multi-GB trace."""
    needle = f'"seq": {seq},'
    header = seed = None
    with open(trace, encoding='utf-8') as f:
        for line in f:
            if header is None and line.startswith('{"kind": "header"'):
                header = json.loads(line)
            elif seed is None and line.startswith('{"kind": "init"'):
                seed = int(line[line.index('"seed": ') + 8:].split(',', 1)[0])
            elif needle in line[:200] or needle in line:
                record = json.loads(line)
                if record.get('seq') == seq:
                    return header, seed, record
    raise SystemExit(f'seq {seq} not found')


def coords(x, y):
    return (C.c_int32 * 2)(x, y)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('trace'); ap.add_argument('seq', type=int)
    ap.add_argument('--cli', default=str(ROOT / 'polysharp/src/Polysharp.Cli/bin/Release/net9.0/polysharp.dll'))
    ap.add_argument('--json', help='write the comparison here')
    ap.add_argument('--quiet', action='store_true', help='only the summary line')
    ap.add_argument('--ask', action='append', default=[], metavar='PID:X1,Y1:X2,Y2:BUDGET:T1,T2,...',
                    help='extra engine search on the pre-update state (route flags as before the update), e.g. 15:18,19:19,20:50:1,2,7')
    ap.add_argument('--around', action='append', default=[], metavar='X,Y',
                    help='for every differing search, also list accessibility and cost into and out of this tile')
    a = ap.parse_args()
    TRACE = os.path.abspath(a.trace)       # the engine boot changes the working directory
    header, seed, record = find_record(a.trace, a.seq)
    if record['action_taken']['action_type'] != 'UpdateRoutesAction':
        raise SystemExit(f"seq {a.seq} is a {record['action_taken']['action_type']}, not an UpdateRoutesAction")
    turn, command, target = record['turn'], record['command'], record['action_index']

    eng = Engine(); orc = Oracle(eng); rt = eng.rt
    m = eng.new_match(opponents=header['opponents'], map_size=header['map_size'], seed=seed, game_mode=header['game_mode'],
                      map_preset=header['map_preset'], difficulty=header['difficulty'], tribes=header.get('tribes'),
                      turn_limit=header.get('turn_limit'), score_limit=header.get('score_limit'),
                      human_players=header.get('human_players', 1))
    ok, err = m.start(); assert ok, err
    T = {n: rt.field_get_offset(eng.TileData.field(n)) for n in ('hasRoute', 'hadRoute')}
    out = dict(trace=a.trace, seq=a.seq, turn=turn, command=command)

    def probe():
        st = m.state
        gld = ret_obj(rt, st.call('get_GameLogicData')); version = ret_i32(rt, st.call('get_Version'))
        mp = ret_obj(rt, st.call('get_Map')); W = ret_i32(rt, mp.call('get_Width'))
        tiles_arr = ret_obj(rt, mp.call('get_Tiles')); tp = _arr_ptr(rt, tiles_arr)
        tile = lambda x, y: Obj(rt, tp[y * W + x], eng.TileData, root=False)
        flag = lambda x, y: C.c_uint8.from_address(tp[y * W + x] + T['hasRoute'])
        PFS = rt.cls(GL, '', 'PathFinderSettings'); PF = rt.cls(GL, '', 'PathFinder')
        get_path = PF.method_matching('GetPath', 5, ['MapData', None, None, None, 'PathFinderSettings'])
        get_cost = eng.TileData.method('GetMovementCost', 3)
        snap = orc.snapshot(m, sequence=a.seq - 1)
        grid = {(t['x'], t['y']): t for t in snap['map_grid']}
        for spec in a.around:
            x, y = map(int, spec.split(','))
            for yy in range(y - 1, y + 2):
                print('   ', '  '.join(
                    f"({xx},{yy}) t{grid[(xx, yy)]['terrain']} o{grid[(xx, yy)]['owner']} "
                    f"i{(grid[(xx, yy)].get('improvement_details') or {}).get('type')}"
                    f"/L{(grid[(xx, yy)].get('improvement_details') or {}).get('level')} e{grid[(xx, yy)]['tile_effects']}"
                    for xx in range(x - 1, x + 2) if (xx, yy) in grid))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'snap.json'
            path.write_text(json.dumps(snap))
            done = subprocess.run(['dotnet', a.cli, 'routes', str(path)], capture_output=True, text=True, cwd=ROOT)
            if done.returncode:
                keep = Path(tempfile.gettempdir()) / f'route_case_{a.seq}.json'
                keep.write_text(json.dumps(snap))
                raise SystemExit(f'Core routes failed on {keep}: ' + done.stderr[-3000:])
            core = json.loads(done.stdout)
        players = {m.player_id(p): p for p in m.players()}
        template = ret_obj(rt, gld.call('GetImprovementData', i32(8))).get_obj('routes')   # any List<TerrainData>
        original = {(x, y): flag(x, y).value for x in range(W) for y in range(W)}
        for xy in original:
            flag(*xy).value = 0
        routed, rows = set(), []

        def settings_for(pid, terrain):
            allowed = ret_obj(rt, template.call('GetRange', i32(0), i32(0)))
            for t in terrain:
                allowed.call('Add', ret_obj(rt, gld.call('GetTerrainData', i32(t))))
            boxed = ret_obj(rt, PFS.call('CreateRouterSettings', players[pid], allowed, i32(version), st))
            return (C.c_uint8 * SETTINGS_SIZE).from_buffer_copy((C.c_uint8 * SETTINGS_SIZE).from_address(rt.object_unbox(boxed.ptr)))

        def step_info(settings, steps):
            info = []
            for frm, to in zip(steps, steps[1:]):
                acc = ret_bool(rt, PF.call('IsTileAccessible', tile(*to), tile(*frm), settings))
                cost = ret_i32(rt, rt.invoke(get_cost, tile(*to), [mp, tile(*frm), settings]))
                info.append(f'{to}:{"ok" if acc else "BLOCKED"}/{cost}')
            return info

        asked = []
        for spec in a.ask:
            pid, p1, p2, budget, terrain = spec.split(':')
            settings = settings_for(int(pid), [int(t) for t in terrain.split(',') if t])
            p1, p2 = tuple(map(int, p1.split(','))), tuple(map(int, p2.split(',')))
            lst = ret_obj(rt, PF.call('GetPath', mp, coords(*p1), coords(*p2), i32(int(budget)), settings, method=get_path))
            got = [(p['x'], p['y']) for p in orc.read_list(lst.ptr)] if lst else None
            asked.append(dict(ask=spec, path=got, steps=step_info(settings, list(reversed(got))) if got else None))
            print('ASK', json.dumps(asked[-1]))
        out['asked'] = asked
        for pid, pl in players.items():      # the engine's movement terrain ids per player, to compare with Core's
            moves = ret_obj(rt, gld.call('GetUnlockedMovements', pl))
            out.setdefault('unlocked', {})[pid] = [t for t in range(1, 9)
                                                   if ret_bool(rt, moves.call('Contains', ret_obj(rt, gld.call('GetTerrainData', i32(t)))))]
        if a.ask:
            print('UNLOCKED', json.dumps(out['unlocked']))
        for q in core['paths']:
            for xy in routed:
                flag(*xy).value = 1
            settings = settings_for(q['pid'], q['terrain'])
            start, end = (q['from']['x'], q['from']['y']), (q['to']['x'], q['to']['y'])
            lst = ret_obj(rt, PF.call('GetPath', mp, coords(*start), coords(*end), i32(q['budget']), settings, method=get_path))
            engine_path = [(p['x'], p['y']) for p in orc.read_list(lst.ptr)] if lst else None
            core_path = [(p['x'], p['y']) for p in q['path']] if q['path'] else None
            row = dict(pid=q['pid'], start=start, end=end, budget=q['budget'], terrain=q['terrain'],
                       core=core_path, engine=engine_path, same=core_path == engine_path)
            if not row['same']:
                for name, p in (('core_steps', core_path), ('engine_steps', engine_path)):
                    if p:
                        row[name] = step_info(settings, list(reversed(p)))
                for spec in a.around:
                    x, y = map(int, spec.split(','))
                    near = [(x + dx, y + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)
                            if (dx or dy) and 0 <= x + dx < W and 0 <= y + dy < W]
                    row[f'into {x},{y}'] = [f'from {n}: ' + step_info(settings, [n, (x, y)])[0] for n in near]
                    row[f'out of {x},{y}'] = step_info(settings, [(x, y), near[0]]) + [step_info(settings, [(x, y), n])[0] for n in near[1:]]
            rows.append(row)
            if core_path:
                routed |= set(core_path)
        for xy, value in original.items():
            flag(*xy).value = value
        out.update(searches=rows, core_routes=sorted((t['x'], t['y']) for t in core['routes']),
                   engine_union=sorted({tuple(p) for r in rows if r['engine'] for p in r['engine']}))

    def after(k, name, fields):
        if k == target - 1:
            probe()
        if k == target:
            snap = orc.snapshot(m)
            out['truth_routes'] = sorted((t['x'], t['y']) for t in snap['map_grid'] if t['water_route'])
            raise Stop

    # Traces with command records (oracle_trace.py since the random-play fuzzer) are replayed by
    # re-issuing the recorded commands; older traces by asking the AI again, as they were recorded.
    recorded = [json.loads(line)['command'] for line in open(TRACE, encoding='utf-8')
                if line.startswith('{"kind": "command"') and json.loads(line).get('game', 0) == 0]
    next_command = iter(recorded)

    def choose(p, pid):
        if recorded:
            want = next(next_command, None)
            if want is not None:
                for candidate in m.legal_commands(p):
                    if orc.command_dict(candidate) == want:
                        return candidate
        cmd = None
        if pid != NATURE_PLAYER_ID:
            if m.pending_trigger(pid) is not None:
                cmd = m.trigger_command()
            if cmd is None:
                cmd = m.ai_move(p) or m.ai_end_command(p)
        if cmd is None:
            cmd = eng.cmd_class('EndTurnCommand').new(u8(pid))
        if recorded and want is not None and orc.command_dict(cmd) != want:
            raise SystemExit(f'recorded command not found in the legal list or the AI: {want}')
        return cmd

    while not m.is_over:
        p = m.current_player(); pid = m.player_id(p)
        cmd = choose(p, pid)
        if m.turn == turn and orc.command_dict(cmd) == command:
            try:
                orc.step_command(m, cmd, after=after, after_execute=(lambda: probe()) if target == 0 else (lambda: None))
            except Stop:
                break
            raise SystemExit('the command ran without reaching the route update')
        if m.turn > turn:
            raise SystemExit('passed the recorded turn without meeting the command; the replay diverged')
        orc.step_command(m, cmd, after=lambda *x: None, after_execute=lambda: None)

    truth, core_set, engine_set = set(map(tuple, out['truth_routes'])), set(map(tuple, out['core_routes'])), set(out['engine_union'])
    differing = [r for r in out['searches'] if not r['same']]
    out['summary'] = dict(searches=len(out['searches']), differing_paths=len(differing),
                          core_missing=sorted(truth - core_set), core_extra=sorted(core_set - truth),
                          engine_union_missing=sorted(truth - engine_set), engine_union_extra=sorted(engine_set - truth))
    print(json.dumps(dict(seq=a.seq, turn=turn, **out['summary'])))
    if not a.quiet:
        for r in differing:
            print(json.dumps(r))
    if a.json:
        Path(a.json).write_text(json.dumps(out, indent=1, default=list))


if __name__ == '__main__':
    main()
