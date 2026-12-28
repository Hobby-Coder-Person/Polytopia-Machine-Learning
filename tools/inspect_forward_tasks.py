"""Summarize native task transitions and their issuing commands."""
import json
from pathlib import Path
root=Path(__file__).resolve().parents[1]
previous=None;seen={}
for line in (root/'polysharp/tests/fixtures/forward_full_episodes.jsonl').open():
    row=json.loads(line);before=row.get('before',previous);after=row['expected'];previous=after
    for b,a in zip(before['players'],after['players']):
        if b.get('tasks')==a.get('tasks'):continue
        old={t['native_type']:t for t in b.get('tasks',[])}
        for t in a.get('tasks',[]):
            prior=old.get(t['native_type'])
            if prior==t:continue
            key=(t['native_type'],'new' if prior is None else 'complete' if t['IsCompleted'] else 'bump')
            if seen.get(key,0)>=8:continue
            seen[key]=seen.get(key,0)+1
            print(json.dumps(dict(case=row['case'],player=a['id'],command=row['command'],before=prior,after=t,actions=[x for x in row['actions'] if x['action_type'] in ('EnableTaskAction','TaskCompletedAction')],stars=a['stars'],kills=a['kills'],tech=a['unlocked_technologies'])))
