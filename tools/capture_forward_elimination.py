"""Capture original-engine city elimination under every mode/death rule."""
import argparse
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'tools/probes'))
from polyheadless.game import Engine,coords,_arr_ptr
from polyheadless.oracle import Oracle
from polyheadless.runtime import Obj,enum,u8,u32,ret_obj
from oracle_fixture import Fixture


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',default='polysharp/tests/fixtures/forward_elimination.jsonl')
    args=parser.parse_args();engine=Engine();oracle=Oracle(engine);oracle.include_scheduler=True
    count=0
    with (ROOT/args.out).open('w',encoding='utf-8') as stream:
        for mode in range(1,7):
            for death in range(3):
                for remaining in (False,True):
                    match=engine.new_match(opponents=1,tribes=[4,5],seed=118000,map_size=11,game_mode=mode)
                    match.start()
                    match.state.call('set_CurrentTurn',u32(3))
                    settings=ret_obj(engine.rt,match.state.call('get_Settings'))
                    settings.get_obj('rules').call('set_PlayerDeathCondition',enum(death))
                    snapshot=oracle.snapshot(match,sequence=0)
                    f=Fixture.__new__(Fixture);f.eng=engine;f.rt=engine.rt;f.match=match;f.state=match.state;f.width=11;f.roots=[]
                    mp=ret_obj(engine.rt,match.state.call('get_Map'));arr=ret_obj(engine.rt,mp.call('get_Tiles'));ptrs=_arr_ptr(engine.rt,arr)
                    f.tiles=[Obj(engine.rt,ptrs[k],engine.TileData) for k in range(121)]
                    f.resource_cls=engine.rt.cls('GameLogicAssembly.dll','','ResourceState')
                    f.improvement_cls=engine.rt.cls('GameLogicAssembly.dll','','ImprovementState')
                    capital=next(t for t in snapshot['map_grid'] if t['capital_of']==2)
                    for tile in snapshot['map_grid']:
                        if tile.get('unit_details',{}).get('owner')==2:tile['unit_details']=None
                        tile['explored_by']=[1,2];f.tile(tile)
                    actor=f.unit(dict(unit_type=2,unit_id_native=90,owner=1,hp=10,x=capital['x'],y=capital['y'],home=snapshot['players'][0]['start_pos'],created_turn=0))
                    f.tiles[capital['y']*11+capital['x']].call('SetUnit',actor)
                    if remaining:
                        other=next(t for t in snapshot['map_grid'] if t['terrain']==3 and not t.get('improvement_details') and not t.get('unit_details') and (t['x'],t['y'])!=(capital['x'],capital['y']))
                        unit=f.unit(dict(unit_type=2,unit_id_native=91,owner=2,hp=10,x=other['x'],y=other['y'],home=dict(x=capital['x'],y=capital['y']),created_turn=0))
                        f.tiles[other['y']*11+other['x']].call('SetUnit',unit)
                    match.state.call('set_CurrentUnitId',u32(100))
                    command=engine.cmd_class('CaptureCommand').new(u8(1),u32(90),coords(capital['x'],capital['y']))
                    if not match.is_valid(command)[0]:raise RuntimeError(match.is_valid(command))
                    before=oracle.snapshot(match,sequence=0);actions=[]
                    original=match.serialize()
                    ok,error,_=oracle.step_command(match,command,before=lambda k,name,fields:actions.append(oracle.action_dict(name,fields)))
                    if not ok:raise RuntimeError(error)
                    stream.write(json.dumps(dict(case=count,command=oracle.command_dict(command),before=before,
                        expected=oracle.snapshot(match,sequence=0),actions=actions,scenario=dict(mode=mode,death=death,remaining_unit=remaining)))+'\n')
                    count+=1
                    if not remaining:
                        # Losing the final unit is a distinct death rule from losing a city.
                        match=engine.load_match(original);f.match=match;f.state=match.state;f.roots=[]
                        mp=ret_obj(engine.rt,match.state.call('get_Map'));arr=ret_obj(engine.rt,mp.call('get_Tiles'));ptrs=_arr_ptr(engine.rt,arr)
                        f.tiles=[Obj(engine.rt,ptrs[k],engine.TileData) for k in range(121)]
                        origin=next(t for t in before['map_grid'] if max(abs(t['x']-capital['x']),abs(t['y']-capital['y']))==1 and not t.get('unit_details') and not t.get('improvement_details'))
                        raw=json.loads((ROOT/'gamedata/GameLogicData28.json').read_text())['unitData']['giant']
                        actor=f.unit(dict(unit_type=raw['idx'],unit_id_native=90,owner=1,hp=raw['health'],x=origin['x'],y=origin['y'],home=before['players'][0]['start_pos'],created_turn=0))
                        target=f.unit(dict(unit_type=2,unit_id_native=91,owner=2,hp=10,x=capital['x'],y=capital['y'],home=dict(x=capital['x'],y=capital['y']),created_turn=0))
                        f.tiles[origin['y']*11+origin['x']].set('terrain',enum(3))
                        f.tiles[origin['y']*11+origin['x']].call('SetUnit',actor)
                        f.tiles[capital['y']*11+capital['x']].call('SetUnit',target)
                        command=engine.cmd_class('AttackCommand').new(u8(1),actor,coords(capital['x'],capital['y']))
                        if not match.is_valid(command)[0]:raise RuntimeError(match.is_valid(command))
                        before=oracle.snapshot(match,sequence=0);actions=[]
                        ok,error,_=oracle.step_command(match,command,before=lambda k,name,fields:actions.append(oracle.action_dict(name,fields)))
                        if not ok:raise RuntimeError(error)
                        stream.write(json.dumps(dict(case=count,command=oracle.command_dict(command),before=before,
                            expected=oracle.snapshot(match,sequence=0),actions=actions,scenario=dict(mode=mode,death=death,last_unit=True)))+'\n')
                        count+=1
    print(json.dumps(dict(cases=count)))


if __name__=='__main__':main()
