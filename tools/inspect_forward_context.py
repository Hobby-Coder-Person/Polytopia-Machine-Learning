"""Show local pre-command state and native actions for episode failures."""
import json,sys
from pathlib import Path
root=Path(__file__).resolve().parents[1]
requested=set(map(int,sys.argv[2:]));previous=None
with (root/sys.argv[1]).open(encoding='utf-8') as stream:
    for line in stream:
        row=json.loads(line);before=row.get('before',previous);previous=row['expected']
        if row['case'] not in requested:continue
        command=row['command'];at=command.get('Coordinates',command.get('From',command.get('Origin',{})))
        local=[t for t in before['map_grid'] if abs(t['x']-at.get('x',-10))<=1 and abs(t['y']-at.get('y',-10))<=1]
        print(json.dumps(dict(case=row['case'],turn=before['turn'],command=command,local=local,players=before['players'],actions=row['actions'])))
        if row['case']>=max(requested):break
