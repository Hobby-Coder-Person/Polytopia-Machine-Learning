"""Capture recorded command inputs and their first semantic action for independent expansion checks."""
import collections
import json
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent))
from parity_cases import records
wanted={"ResearchCommand":"ResearchAction","TrainCommand":"TrainAction","BuildCommand":"BuildAction",
    "CityRewardCommand":"CityRewardAction","PromoteCommand":"PromoteAction","BreakPeaceCommand":"BreakPeaceAction"}
root=Path(__file__).resolve().parents[2]
counts=collections.Counter()
with (root/"polysharp/tests/fixtures/command_roots.jsonl").open("w",encoding="utf-8") as out:
    for path in sys.argv[1:]:
        for r,tiles,players,snapshot in records(root/path):
            command=r["command"];kind=command["action_type"]
            if kind not in wanted or r["action_taken"]["action_type"]!=wanted[kind] or counts[kind]>=150:continue
            counts[kind]+=1
            out.write(json.dumps({"command":command,"expected":r["action_taken"],"players":list(players.values()),"seq":r["seq"]})+"\n")
print(dict(counts))
