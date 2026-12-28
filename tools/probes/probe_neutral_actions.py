"""Check original UI action enumerators on tiles omitted by ownership filtering."""
import ctypes as C
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from polyheadless.game import Engine,GL,_arr_ptr
from polyheadless.runtime import Obj,enum,boolean,ret_obj,ret_i32,u8,i32

eng=Engine();m=eng.new_match(seed=86001,tribes=[4,17],map_size=11,game_mode=1);m.start()
player=m.current_player();pid=m.player_id(player)
player.set("currency",i32(1000))
techs=player.get_obj("availableTech")
data=json.loads((ROOT/"gamedata/GameLogicData28.json").read_text())
for idx in range(49):
    try:techs.call("Add",enum(idx))
    except Exception:pass
mp=ret_obj(eng.rt,m.state.call("get_Map"));array=ret_obj(eng.rt,mp.call("get_Tiles"));ptrs=_arr_ptr(eng.rt,array)
old=set(m.actionable_tiles(pid));extra=[]
normalized=eng.load_match(m.serialize())
fixture_path=ROOT/"polysharp/tests/fixtures/native_neutral_commands.jsonl"
fixture_stream=fixture_path.open("w",encoding="utf-8")
for i in range(eng.rt.array_length(array.ptr)):
    address=ptrs[i]
    if address in old:continue
    tile=Obj(eng.rt,address)
    for function in ("GetUnitActions","GetTrainableUnits","GetBuildableImprovements","GetImprovementAbilities"):
        commands=m._list_items(ret_obj(eng.rt,eng.CommandUtils.call(function,m.state,player,tile,boolean(False))))
        for command in commands:
            valid,error=m.is_valid(command)
            if valid:
                wire=m.command_bytes(command)
                extra.append(dict(x=i%11,y=i//11,function=function,kind=command.cls.name,wire=wire.hex()))
                import base64
                encode=lambda blob:base64.b64encode(blob).decode("ascii")
                clone=eng.load_match(normalized.serialize())
                legal=sorted({encode(clone.command_bytes(c)) for c in clone.legal_commands() if clone.is_valid(c)[0]})
                before=clone.serialize()
                candidate=eng.cmd_class("BuildCommand").new(u8(pid),enum(command.get("<Type>k__BackingField",C.c_int32)),
                    __import__("polyheadless.game",fromlist=["coords"]).coords(i%11,i//11),argc=3)
                ok,error=clone.execute(candidate)
                if not ok:raise RuntimeError(error)
                fixture_stream.write(json.dumps(dict(game=-1,step=i,kind=command.cls.name,before=encode(before),command=encode(wire),after=encode(clone.serialize()),legal=legal))+"\n")
fixture_stream.close()
report=dict(extra_actions=extra,count=len(extra))
(ROOT/"reports/neutral_actions_probe.json").write_text(json.dumps(report,indent=2))
print(json.dumps(dict(count=len(extra),fixture=str(fixture_path))))
