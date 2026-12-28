import base64,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
from polyheadless.game import Engine
from polyheadless.runtime import ret_obj,ret_i32,i32
from polyheadless.oracle import Oracle
engine=Engine();o=Oracle(engine)
r=next(json.loads(l) for n,l in enumerate((ROOT/'polysharp/tests/fixtures/native_commands.jsonl').open()) if n==309)
m=engine.load_match(base64.b64decode(r['before']));p=next(p for p in m.players() if m.player_id(p)==2)
d=ret_obj(engine.rt,m.state.call('get_GameLogicData'))
items=ret_obj(engine.rt,d.call('GetUnlockableTech',p,m.state));print('unlockable',[ret_obj(engine.rt,items.call('get_Item',i32(k))).get('idx') for k in range(ret_i32(engine.rt,items.call('get_Count')))])
items=ret_obj(engine.rt,d.call('GetAllTechForTribe',i32(7),method=d.cls.method_matching('GetAllTechForTribe',1,['PolytopiaBackendBase.Common.TribeType'])))
print('all',[ret_obj(engine.rt,items.call('get_Item',i32(k))).get('idx') for k in range(ret_i32(engine.rt,items.call('get_Count')))])
