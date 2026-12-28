"""Print command actions and changed tile/player records from forward fixtures."""
import json
from pathlib import Path
import sys
root=Path(__file__).resolve().parents[1]
args=sys.argv[1:]
episodes="--episodes" in args
full="--full" in args
requested=set(map(int,[a for a in args if a not in ("--episodes","--full")]))
previous=None
for line in (root/"polysharp/tests/fixtures"/("forward_full_episodes.jsonl" if full else "forward_episodes.jsonl" if episodes else "forward_commands.jsonl")).open():
    row=json.loads(line)
    row.setdefault("before",previous)
    previous=row["expected"]
    if row["case"] not in requested:continue
    print(json.dumps(dict(case=row["case"],command=row["command"],turn=row["before"]["turn"],
        actions=[{k:v for k,v in a.items() if k not in ("subActions","player_id_native")} for a in row["actions"] if a["action_type"]!="EnableTaskAction"])))
    if len(requested)==1:
        print(json.dumps(dict(tiles=[dict(before=b,after=a) for b,a in zip(row["before"]["map_grid"],row["expected"]["map_grid"]) if b!=a],
            players=[dict(before=b,after=a) for b,a in zip(row["before"]["players"],row["expected"]["players"]) if b!=a])))
