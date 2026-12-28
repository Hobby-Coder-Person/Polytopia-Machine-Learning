"""Independent-forward inputs: commands and before states; oracle answers are test data only."""
import base64
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from polyheadless.game import Engine
from polyheadless.oracle import Oracle
from polyheadless.runtime import Obj,out,ret_bool


def main():
    engine=Engine();oracle=Oracle(engine);oracle.include_lists=True;oracle.include_scheduler=True
    source=ROOT/"polysharp/tests/fixtures/native_commands.jsonl"
    target=ROOT/"polysharp/tests/fixtures/forward_commands.jsonl"
    counts={}
    with target.open("w",encoding="utf-8") as output:
        for index,line in enumerate(source.open(encoding="utf-8")):
            record=json.loads(line)
            match=engine.load_match(base64.b64decode(record["before"]))
            argument=engine.byte_array(base64.b64decode(record["command"]))
            cmd_ptr=out();version=out()
            if not ret_bool(engine.rt,engine.CommandBase.call("FromByteArray",argument,cmd_ptr,version)):
                raise RuntimeError("Command decode failed")
            command=Obj(engine.rt,cmd_ptr.value)
            before=oracle.snapshot(match,sequence=0)
            actions=[]
            def record_action(k,name,fields):actions.append(oracle.action_dict(name,fields))
            ok,error,_=oracle.step_command(match,command,before=record_action)
            if not ok:raise RuntimeError(error)
            if match.serialize()!=base64.b64decode(record["after"]):
                raise RuntimeError(f"Manual oracle execution disagrees with native golden bytes in case {index}")
            row=dict(case=index,command=oracle.command_dict(command),before=before,
                     expected=oracle.snapshot(match,sequence=len(actions)),actions=actions)
            output.write(json.dumps(row)+"\n")
            name=command.cls.name;counts[name]=counts.get(name,0)+1
    print(json.dumps(dict(cases=sum(counts.values()),commands=counts,path=str(target))))


if __name__=="__main__":main()
