"""Compare native movement accessibility and costs around a captured command."""
import ctypes as C
import json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
from polyheadless.game import Engine,GL,_arr_ptr
from polyheadless.oracle import Oracle
from polyheadless.runtime import Obj,i32,u8,ret_obj,ret_bool,ret_i32

case=int(sys.argv[1]);row=None
fixture=Path(sys.argv[sys.argv.index('--fixture')+1]) if '--fixture' in sys.argv else ROOT/'polysharp/tests/fixtures/forward_full_episodes.jsonl'
seed=int(sys.argv[sys.argv.index('--seed')+1]) if '--seed' in sys.argv else 94000
width=int(sys.argv[sys.argv.index('--map-size')+1]) if '--map-size' in sys.argv else 16
mode=int(sys.argv[sys.argv.index('--mode')+1]) if '--mode' in sys.argv else 1
with fixture.open() as f:
    for line in f:
        item=json.loads(line)
        if item['case']==case:row=item;break
assert row is not None
game=row['game'];engine=Engine();oracle=Oracle(engine);rt=engine.rt
match=engine.new_match(opponents=3,tribes=list(range(2+4*(game%4),6+4*(game%4))),seed=seed+game,
    map_size=width,map_preset=(1,3,5,6)[game%4],game_mode=mode,difficulty=3)
match=engine.load_match(match.serialize());match.start()
for step in range(row['step']):
    player=match.current_player();pid=match.player_id(player)
    command=match.trigger_command() if pid!=255 else None
    if command is None and pid!=255:command=match.ai_move(player) or match.ai_end_command(player)
    command=command or engine.cmd_class('EndTurnCommand').new(u8(pid))
    ok,error,_=oracle.step_command(match,command)
    if not ok:raise RuntimeError(error)
st=match.state;mp=ret_obj(rt,st.call('get_Map'));version=ret_i32(rt,st.call('get_Version'))
arr=ret_obj(rt,mp.call('get_Tiles'));tp=_arr_ptr(rt,arr)
tile=lambda x,y:Obj(rt,tp[y*width+x],engine.TileData,root=False)
c=row['command']
if '--stack' in sys.argv:
    oracle.include_scheduler=True
    player=match.current_player();command=match.trigger_command() or match.ai_move(player) or match.ai_end_command(player)
    def capture(*args):
        snap=oracle.snapshot(match)
        print(json.dumps(dict(event=args[0:2],pending=snap['pending_actions'],levels=[dict(x=t['x'],y=t['y'],type=t['improvement_details']['type'],level=t['improvement_details']['level']) for t in snap['map_grid'] if t.get('improvement_details') and t['improvement_details']['type'] in (13,22,32,50)])),flush=True)
    oracle.step_command(match,command,after=capture)
    sys.exit(0)
start=c.get('From',c.get('Origin'));unitptr=C.c_void_p.from_address(tile(start['x'],start['y']).ptr+0x60).value
unit=Obj(rt,unitptr,rt.cls(GL,'','UnitState'),root=False)
if c['action_type']=='AttackCommand':
    target=c['Target'];city=tile(target['x'],target['y'])
    capture=rt.nested(rt.cls(GL,'','InfiltrationRewardAction'),'<>c__DisplayClass15_0').new()
    players={match.player_id(p):p for p in match.players()}
    owner=C.c_uint8.from_address(city.ptr+0x34).value
    for offset,value in ((16,st.ptr),(24,players[c['PlayerId']].ptr),(32,players[owner].ptr)):
        C.c_void_p.from_address(capture.ptr+offset).value=value
    values=[]
    for y in range(max(0,target['y']-2),min(16,target['y']+3)):
        for x in range(max(0,target['x']-2),min(16,target['x']+3)):
            t=tile(x,y);result=capture.call('<ExecuteDefault>g__Evaluate|0',t)
            value=C.c_float.from_address(rt.object_unbox(result)).value
            resource=ret_obj(rt,t.call('GetResource',st,u8(c['PlayerId'])))
            values.append(dict(x=x,y=y,value=value,visible_resource=resource is not None))
    out=ROOT/f'reports/forward_infiltration_{case}.json'
    out.write_text(json.dumps(dict(case=case,values=values,snapshot=oracle.snapshot(match))))
    print(out);sys.exit(0)
PFS=rt.cls(GL,'','PathFinderSettings');PF=rt.cls(GL,'','PathFinder')
boxed=ret_obj(rt,PFS.call('CreateForUnit',unit,st))
settings=(C.c_uint8*56).from_buffer_copy((C.c_uint8*56).from_address(rt.object_unbox(boxed.ptr)))
edges=[]
for y in range(width):
    for x in range(width):
        for dx in (-1,0,1):
            for dy in (-1,0,1):
                nx,ny=x+dx,y+dy
                if not(dx or dy) or not(0<=nx<width and 0<=ny<width):continue
                frm,to=tile(x,y),tile(nx,ny)
                acc=ret_bool(rt,PF.call('IsTileAccessible',to,frm,settings))
                cost=ret_i32(rt,rt.invoke(engine.TileData.method('GetMovementCost',3),to,[mp,frm,settings]))
                edges.append([x,y,nx,ny,int(acc),cost])
out=ROOT/f'reports/forward_movement_{case}.json'
out.write_text(json.dumps(dict(case=case,command=c,settings=list(settings),edges=edges,snapshot=oracle.snapshot(match))))
print(out)
