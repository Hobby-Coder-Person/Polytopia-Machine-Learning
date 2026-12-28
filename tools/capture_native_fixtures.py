"""Capture native command/whole-state fixtures using the Python driver.

The before-state is captured after the bot chooses its command. This separates
command execution parity from bot caches and process-dependent score tie breaks.
Each fixture includes every serialized engine field, not just replay tile deltas.
"""
import base64
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from polyheadless.game import Engine
from polyheadless.runtime import u8


def b64(blob):return base64.b64encode(blob).decode("ascii")


def main():
    eng=Engine();count=0;seen=set()
    path=ROOT/"polysharp/tests/fixtures/native_commands.jsonl"
    with path.open("w",encoding="utf-8") as stream:
        for game in range(4):
            tribes=list(range(2+4*game,6+4*game))
            m=eng.new_match(opponents=3,tribes=tribes,seed=83000+game,map_size=16,
                            game_mode=1,map_preset=(1,3,5,6)[game],difficulty=3)
            m=eng.load_match(m.serialize()) # normalize the native Nature color
            m.start();step=0
            while not m.is_over:
                pid=m.player_id(m.current_player())
                cmd=m.trigger_command() if pid!=255 else None
                if cmd is None and pid!=255:
                    p=m.current_player();cmd=m.ai_move(p) or m.ai_end_command(p)
                cmd=cmd or eng.cmd_class("EndTurnCommand").new(u8(pid))
                name=cmd.cls.name
                sample=step%11==0 or name not in seen
                if sample:
                    before=m.serialize();command=m.command_bytes(cmd)
                    legal=[] if pid==255 else sorted({b64(m.command_bytes(c)) for c in m.legal_commands() if m.is_valid(c)[0]})
                ok,error=m.execute(cmd)
                if not ok:raise RuntimeError((name,error))
                if sample:
                    stream.write(json.dumps(dict(game=game,step=step,kind=name,before=b64(before),command=b64(command),after=b64(m.serialize()),legal=legal)) + "\n")
                    count+=1;seen.add(name)
                step+=1
            print(f"game {game}: {step} commands, {count} fixtures",flush=True)
    print(json.dumps(dict(fixtures=count,kinds=sorted(seen),bytes=path.stat().st_size)))


if __name__=="__main__":main()
