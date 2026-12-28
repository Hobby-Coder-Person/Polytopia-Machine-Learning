"""Verify independent worker branching, atomic errors, queues and native continuations."""
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from polysharp.forward_client import ForwardWorker


def main():
    checks=0
    def check(condition, message):
        nonlocal checks
        checks+=1
        if not condition:raise AssertionError(message)
    with ForwardWorker() as worker:
        check(worker.metadata['backend']=='independent-csharp','Independent backend')
        fixtures=ROOT/'polysharp/tests/fixtures/forward_episodes.jsonl'
        with fixtures.open(encoding='utf-8') as stream:
            for index,line in enumerate(stream):
                row=json.loads(line)
                if 'before' in row:worker.reset(row['before'])
                if index%17==0:
                    saved=worker.save()
                    worker.clone(1)
                    first,second=worker.batch([dict(op='step',env=0,command=row['command']),dict(op='step',env=1,command=row['command'])])
                    check(first==second,'Cloned transition')
                    checkpoint=worker.save()
                    check(worker.save(env=1)==checkpoint,'Cloned full state')
                    worker.load(saved)
                    worker.step(row['command'])
                    check(worker.save()==checkpoint,'Restored continuation')
                    worker.load(checkpoint)
                    check(worker.save()==checkpoint,'Stable checkpoint')
                else:worker.step(row['command'])
                observed=worker.observe()
                summary=observed['summary'];expected=row['expected']
                for key in ('turn','phase','active_player_id','current_command_index','current_unit_id'):
                    check(summary[key]==expected[key],f'Native {key} case {index}')
                if index%17==0:
                    before=worker.save()
                    for command in ({'action_type':'UnknownCommand','PlayerId':summary['active_player_id']},
                                    {'action_type':'EndTurnCommand','PlayerId':254}):
                        try:worker.step(command)
                        except ValueError:pass
                        else:raise AssertionError('Invalid command accepted')
                        check(worker.save()==before,'Failed command changed environment')
    report=dict(passed=True,checks=checks,commands=index+1,
                scope='JSON transport, cloning, checkpoint continuation and atomic errors; complete state oracle parity is tested by forward-validate.')
    (ROOT/'reports/forward_transport_validation.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report))


if __name__=='__main__':main()
