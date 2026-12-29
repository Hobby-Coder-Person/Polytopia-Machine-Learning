"""Capture uninterrupted original-engine command episodes for independent forward tests.

The simulator receives an initial state and commands. Expected snapshots and
resolved actions remain oracle-only comparison data.
"""
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from polyheadless.game import Engine
from polyheadless.oracle import Oracle
from polyheadless.runtime import u8

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--turns',type=int,default=35)
    parser.add_argument('--out',default='polysharp/tests/fixtures/forward_episodes.jsonl')
    parser.add_argument('--games',type=int,default=4)
    parser.add_argument('--seed',type=int,default=94000)
    parser.add_argument('--map-size',type=int,default=16)
    parser.add_argument('--mode',type=int,default=1)
    parser.add_argument('--score-limit',type=int)
    args=parser.parse_args()
    engine=Engine();oracle=Oracle(engine);oracle.include_scheduler=True;count=0
    with (ROOT/args.out).open('w',encoding='utf-8') as stream:
        for game in range(args.games):
            match=engine.new_match(opponents=3,tribes=list(range(2+4*(game%4),6+4*(game%4))),seed=args.seed+game,
                map_size=args.map_size,map_preset=(1,3,5,6)[game%4],game_mode=args.mode,difficulty=3,score_limit=args.score_limit)
            match=engine.load_match(match.serialize())
            match.start()
            step=0
            while not match.is_over and match.turn<args.turns:
                player=match.current_player();pid=match.player_id(player)
                command=match.trigger_command() if pid!=255 else None
                if command is None and pid!=255:command=match.ai_move(player) or match.ai_end_command(player)
                command=command or engine.cmd_class('EndTurnCommand').new(u8(pid))
                row=dict(case=count,game=game,step=step,command=oracle.command_dict(command))
                if step==0:row['before']=oracle.snapshot(match,sequence=0)
                actions=[]
                ok,error,_=oracle.step_command(match,command,before=lambda k,name,fields:actions.append(oracle.action_dict(name,fields)))
                if not ok:raise RuntimeError((game,step,error))
                row['expected']=oracle.snapshot(match,sequence=0);row['actions']=actions
                stream.write(json.dumps(row)+'\n');count+=1;step+=1
                if step%250==0:print(json.dumps(dict(game=game,step=step,turn=match.turn)),flush=True)
            print(json.dumps(dict(game=game,commands=step,turn=match.turn,over=match.is_over)),flush=True)
    print(json.dumps(dict(cases=count,path=str(ROOT/args.out))),flush=True)

if __name__=='__main__':main()
