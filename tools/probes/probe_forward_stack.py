import base64,json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from polyheadless.game import Engine
from polyheadless.oracle import Oracle
from polyheadless.runtime import Obj,out,ret_bool,ret_obj,ret_i32,i32
e=Engine();o=Oracle(e);o.include_lists=True
r=json.loads(next(line for index,line in enumerate(open(Path(__file__).resolve().parents[2]/'polysharp/tests/fixtures/native_commands.jsonl')) if index==int(sys.argv[1])))
m=e.load_match(base64.b64decode(r['before']));ptr=out();v=out()
e.CommandBase.call('FromByteArray',e.byte_array(base64.b64decode(r['command'])),ptr,v)
cmd=Obj(e.rt,ptr.value)
def stack():
    a=o.action_stack(m)
    return [o.action_dict((b:=ret_obj(e.rt,a.call('get_Item',i32(k)))).cls.name,o.reflect(b)) for k in range(ret_i32(e.rt,a.call('get_Count')))]
print('BEFORE',stack(),o.reflect(m.state,True))
def cities():return [(t['x'],t['y'],t['improvement_details']) for t in o.snapshot(m,0)['map_grid'] if t.get('improvement_details',{}).get('type')==1]
print('CITIES BEFORE',cities())
cmd.call('Execute',m.state)
print('CITIES COMMAND',cities())
for k in range(20):
    print('STACK',k,stack())
    if not stack():break
    print('RESULT',ret_bool(e.rt,o.AMU.call('SimulateAction',m.state)))
    if k<2:print('CITIES AFTER',cities())
