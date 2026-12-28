"""Inspect a captured command and changed native records."""
import json,sys
previous=None
with open(sys.argv[1]) as stream:
    for line in stream:
        row=json.loads(line);before=row.get('before',previous);previous=row['expected']
        if row['case']!=int(sys.argv[2]):continue
        after=row['expected']
        print(json.dumps(dict(command=row['command'],actions=row['actions'],
            tiles=[dict(before=b,after=a) for b,a in zip(before['map_grid'],after['map_grid']) if b!=a],
            players=[dict(before=b,after=a) for b,a in zip(before['players'],after['players']) if b!=a])))
        break
