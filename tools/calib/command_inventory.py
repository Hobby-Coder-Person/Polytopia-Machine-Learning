"""Inventory command fields and their recorded action expansion."""
import collections
import json
import sys
from pathlib import Path
path=Path(sys.argv[1])
counts=collections.Counter();examples={};previous=None;group=0
for line in path.open(encoding="utf-8"):
    r=json.loads(line)
    if r["kind"]!="action":continue
    cmd=r["command"]
    key=(r["game"],json.dumps(cmd,sort_keys=True),r.get("current_command_index"))
    # action_index restarts on each command, including consecutive equal commands.
    if previous is None or r["action_index"]<=previous["action_index"] or key!=previous["key"]:
        counts[cmd["action_type"]]+=1
        group+=1
        if cmd["action_type"] not in examples: examples[cmd["action_type"]]={"command":cmd,"actions":[],"seq":r["seq"],"group":group}
    example=examples[cmd["action_type"]]
    if len(example["actions"])<25 and example["group"]==group:
        example["actions"].append(r["action_taken"])
    previous={"key":key,"action_index":r["action_index"]}
out={"counts":dict(counts),"examples":examples}
Path("reports/command_inventory.json").write_text(json.dumps(out,indent=2))
for name,example in examples.items():
    print(name,counts[name],example["command"],"actions",[x["action_type"] for x in example["actions"]])
