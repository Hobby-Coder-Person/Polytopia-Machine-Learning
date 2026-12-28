"""Differential command fixtures for current standard and special unit matchups.

Every candidate is validated by the original engine before capture. Synthetic
boards isolate combat/status descendants that normal bot policies rarely choose.
"""
import argparse,ctypes as C,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'tools/probes'))
from oracle_fixture import Fixture
from polyheadless.game import Engine,coords,_arr_ptr
from polyheadless.oracle import Oracle
from polyheadless.runtime import Obj,enum,i32,u8,u32,ret_obj


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--out',default='polysharp/tests/fixtures/forward_combat.jsonl');ap.add_argument('--limit',type=int,default=0)
    ap.add_argument('--action',choices=('attack','disband'),default='attack')
    args=ap.parse_args();e=Engine();o=Oracle(e);o.include_scheduler=True
    data=json.loads((ROOT/'gamedata/GameLogicData28.json').read_text());units=[u for u in data['unitData'].values() if u.get('idx',0)>1]
    templates={}
    for tribe in (3,4,14,15,16,17):
        m=e.new_match(opponents=1,tribes=[tribe,4],seed=116000+tribe,map_size=11,game_mode=5);m.start()
        snap=o.snapshot(m,sequence=0);f=Fixture.__new__(Fixture);f.eng=e;f.rt=e.rt;f.match=m;f.state=m.state;f.width=11;f.roots=[]
        mp=ret_obj(e.rt,m.state.call('get_Map'));arr=ret_obj(e.rt,mp.call('get_Tiles'));ptrs=_arr_ptr(e.rt,arr)
        f.tiles=[Obj(e.rt,ptrs[k],e.TileData) for k in range(121)];f.resource_cls=e.rt.cls('GameLogicAssembly.dll','','ResourceState');f.improvement_cls=e.rt.cls('GameLogicAssembly.dll','','ImprovementState')
        for tile in snap['map_grid']:
            if 3<=tile['x']<=8 and 3<=tile['y']<=8:
                tile.update(terrain=3,owner=0,resource=None,ruling_city=None,capital_of=None,unit_details=None,improvement_details=None,tile_effects=[])
            tile['explored_by']=[1,2];f.tile(tile)
        for player in m.players():
            if m.player_id(player)==255:continue
            player.set('currency',i32(1000));techs=player.get_obj('availableTech');cache=player.get_obj('unlockedTechCache')
            techs.call('Clear');cache.call('Clear')
            for tech in data['techData'].values():
                techs.call('Add',enum(tech['idx']));cache.call('Add',ret_obj(e.rt,e.gld.call('GetTechData',enum(tech['idx']))))
        templates[tribe]=m.serialize()
    count=0;skipped=0;native_errors=[]
    with (ROOT/args.out).open('w',encoding='utf-8') as stream:
        for attacker in units:
            abilities=attacker.get('unitAbilities',[])
            if args.action=='attack' and (not attacker.get('attack',0) and 'convert' not in abilities or 'infiltrate' in abilities):continue
            tribe=17 if attacker['idx'] in range(28,37) or attacker['idx']>=56 else 16 if attacker['idx'] in (22,23,24,25,27) else 15 if attacker['idx'] in (15,17,18,19) else 3 if attacker['idx'] in (20,21,26,46,47,48,49,50,51,52,53,54,55) else 4
            for defender in (units if args.action=='attack' else units[:1]):
                for damaged in ((False,True) if args.action=='attack' else (False,)):
                    m=e.load_match(templates[tribe]);f.match=m;f.state=m.state;f.roots=[]
                    mp=ret_obj(e.rt,m.state.call('get_Map'));arr=ret_obj(e.rt,mp.call('get_Tiles'));ptrs=_arr_ptr(e.rt,arr);f.tiles=[Obj(e.rt,ptrs[k],e.TileData) for k in range(121)]
                    m.state.call('set_CurrentUnitId',u32(100))
                    for raw,pid,at in ((attacker,1,(5,5)),(defender,2,(6,5))):
                        unit=dict(unit_type=raw['idx'],unit_id_native=90+pid,owner=pid,hp=10 if damaged and pid==2 else raw['health'],x=at[0],y=at[1],home=dict(x=-1,y=-1),created_turn=0,effects=[])
                        if args.action=='disband' and pid==1 and 'carry' in raw.get('unitAbilities',[]):
                            unit['passenger']=dict(unit,unit_type=2,unit_id_native=80,hp=100)
                        tile=f.tiles[at[1]*11+at[0]];tile.set('terrain',enum(1 if 'water' in raw.get('unitAbilities',[]) else 3));created=f.unit(unit);tile.call('SetUnit',created)
                        if pid==1:actor=created
                    command=e.cmd_class('AttackCommand').new(u8(1),actor,coords(6,5)) if args.action=='attack' else e.cmd_class('DisbandCommand').new(u8(1),coords(5,5))
                    if not m.is_valid(command)[0]:skipped+=1;continue
                    before=o.snapshot(m,sequence=0);actions=[]
                    try:ok,error,_=o.step_command(m,command,before=lambda k,name,fields:actions.append(o.action_dict(name,fields)))
                    except Exception as error:
                        native_errors.append(dict(attacker=attacker['idx'],defender=defender['idx'],damaged=damaged,error=str(error)));continue
                    if not ok:raise RuntimeError(error)
                    row=dict(case=count,command=o.command_dict(command),before=before,expected=o.snapshot(m,sequence=0),actions=actions)
                    stream.write(json.dumps(row)+'\n');count+=1
                    if count%250==0:print(json.dumps(dict(cases=count,attacker=attacker['idx'])),flush=True)
                    if args.limit and count>=args.limit:print(json.dumps(dict(cases=count,skipped=skipped)));return
    report=dict(cases=count,invalid_commands=skipped,native_errors=native_errors)
    (ROOT/f'reports/forward_{"combat" if args.action=="attack" else "disband"}_capture.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(dict(cases=count,skipped=skipped,native_errors=len(native_errors))),flush=True)


if __name__=='__main__':main()
