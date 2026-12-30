"""Read-only projections of runs, jobs and models for the dashboard.

Every read goes through shared_io (FILE_SHARE_DELETE), so polling never blocks a
training process's replace/unlink. Large state files are cached by mtime.
"""
import hashlib
import json
from pathlib import Path
import re

from process_control import process_identity
from shared_io import read_bytes

ROOT = Path(__file__).resolve().parents[1]
LOGS = ROOT / 'logs'
PERPETUAL = LOGS / 'perpetual'
JOBS = LOGS / 'dashboard/runs'
WATCH = LOGS / 'dashboard/watch'
MANUAL = LOGS / 'manual'
LOCK = LOGS / 'loop.lock'
ACTIVE = {'starting', 'running', 'paused'}
_cache = {}


def read_json(path, default=None):
    path = Path(path)
    try:
        stat = path.stat()
        key = (stat.st_mtime_ns, stat.st_size)
        hit = _cache.get(str(path))
        if hit and hit[0] == key:
            return hit[1]
        value = json.loads(read_bytes(path).decode('utf-8-sig'))
        _cache[str(path)] = (key, value)
        return value
    except (OSError, ValueError):
        return default


def tail(path, limit=16000):
    try:
        data = read_bytes(path)
    except OSError:
        return ''
    return data[-limit:].decode('utf-8', errors='replace')


def safe_id(value, what='run'):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', value):
        raise ValueError(f'Invalid {what} id')
    return value


def alive(owner):
    return bool(owner and owner.get('identity') and process_identity(owner.get('pid', 0)) == owner['identity'])


def lock_owner():
    owner = read_json(LOCK / 'owner.json') if LOCK.exists() else None
    return owner if alive(owner) else None


# ---------------------------------------------------------------- perpetual runs
def run_summary(path):
    s = read_json(path / 'state.json')
    if not s:
        s = stillborn(path)
        if not s:
            return None
    live = alive(s.get('owner')) and s.get('status') in ACTIVE
    status = s.get('status', 'unknown')
    if status in ACTIVE and not live:
        status = 'interrupted'
    pending = None
    if live:
        pending = 'stop' if (path / 'STOP').exists() else 'pause' if (path / 'PAUSE').exists() and status != 'paused' else None
    ratings = s.get('ratings', [])
    latest = ratings[-1] if ratings else {}
    return dict(id=path.name, name=s.get('name') or path.name, status=status, live=live, pending=pending,
                stage=s.get('stage'), progress=s.get('progress') if live else None, created=s.get('created', 0),
                updated=s.get('updated'), generation=s.get('generation', 0), active_generation=s.get('active_generation'),
                anchor=s.get('anchor'), working=s.get('working'), config=s.get('config', {}),
                promotions=len(s.get('promotions', [])), promoted=sum(p['verdict']['status'] == 'PASS' for p in s.get('promotions', [])),
                rollbacks=len(s.get('rollbacks', [])),
                recipe_changes=len(s.get('recipe_changes', [])), origin=s.get('origin'),
                pending_changes=store_patch(path),
                elo=latest.get('elo'), anchor_score=latest.get('anchor_score'), bot_score=latest.get('bot_score'),
                bot=latest.get('bot'), pace=dict(seconds=latest.get('seconds'), games=latest.get('games')), wall_s=s.get('wall_s', 0), totals=s.get('totals', {}), error=s.get('error'),
                can_resume=not live and not s.get('stillborn') and status in ('stopped', 'interrupted', 'failed', 'complete', 'paused', 'terminated'),
                path=path.relative_to(ROOT).as_posix())


def stillborn(path):
    """A state for a run whose process exited before it wrote one (a bad model, a missing package), or None."""
    worker = read_json(path / 'worker.json')
    if not worker or alive(worker):
        return None
    words = [line for line in tail(path / 'console.log', 4000).splitlines() if line.strip()]
    return dict(status='failed', stillborn=True, name=worker.get('name') or path.name, stage='Did not start', created=worker.get('started', 0),
                error='The run ended before it started: ' + (words[-1] if words else 'no output') + ' (see console.log in its folder)')


def store_patch(path):
    return read_json(path / 'recipe.patch.json') if (path / 'recipe.patch.json').exists() else None


def runs():
    out = [run_summary(p) for p in (PERPETUAL.iterdir() if PERPETUAL.exists() else []) if p.is_dir()]
    return sorted((r for r in out if r), key=lambda r: (not r['live'], -(r['created'] or 0)))


def run_detail(run_id):
    path = PERPETUAL / safe_id(run_id)
    summary = run_summary(path)
    if not summary:
        raise ValueError('Run not found')
    s = read_json(path / 'state.json', {})
    events = []
    log = tail(path / 'run.log', 14000) or tail(path / 'console.log', 14000)
    for p in s.get('promotions', []):
        v = p['verdict']
        events.append(dict(generation=p['generation'], type='promoted' if v['status'] == 'PASS' else 'inconclusive',
                           title=f'Rung {p["rung"]} · {v["status"]}',
                           text=f'{p["candidate"]} against {p["anchor"]} · {v["pairs"]} pairs · score '
                                f'{v["score"]:.1%} · α {p["alpha"]:.3g}'))
    for r in s.get('rollbacks', []):
        events.append(dict(generation=r['generation'], type='rollback', title=f'Rolled back to {r["restored"]}',
                           text=r['reason']))
    for c in s.get('recipe_changes', []):
        events.append(dict(generation=c['generation'], type='recipe', title='Recipe changed',
                           text=', '.join(f'{k.replace("_", " ")} {a} → {b}' for k, (a, b) in c['changes'].items())
                                + f' · {c.get("source", "")}'))
    events.sort(key=lambda e: -e['generation'])
    return dict(run=summary, ratings=s.get('ratings', [])[-2000:], events=events[:60],
                rungs=s.get('rungs', [])[-60:], panel=s.get('panel', []), origin=s.get('origin'),
                last=s.get('last', {}), log=log)


# ---------------------------------------------------------------- jobs
def jobs():
    out = []
    for folder in sorted(JOBS.iterdir() if JOBS.exists() else [], reverse=True):
        c = read_json(folder / 'config.json')
        if not c:
            continue
        s = read_json(folder / 'status.json', {})
        worker = read_json(folder / 'worker.json', {})
        status, error = s.get('status', 'starting'), s.get('error')
        live = alive(worker)
        if status in ACTIVE and not live:
            status, error = 'failed', error or 'Worker exited before completing. See its log.'
        out.append(dict(id=c['id'], kind=c['kind'], name=c['name'], created=c['created'], settings=c['settings'],
                        labels=c.get('labels', {}), status=status, live=live, stage=s.get('stage'),
                        progress=s.get('progress') if live else None, history=s.get('history', []),
                        result=s.get('result'), error=error, path=folder.relative_to(ROOT).as_posix()))
    return out


def job_detail(job_id):
    folder = JOBS / safe_id(job_id, 'job')
    job = next((j for j in jobs() if j['id'] == job_id), None)
    if not job:
        raise ValueError('Job not found')
    job['log'] = tail(folder / 'job.log', 12000) + ('\n' + tail(folder / 'worker.log', 6000) if job['status'] == 'failed' else '')
    return job


# ---------------------------------------------------------------- model catalog
def model_id(path):
    return hashlib.sha1(Path(path).resolve().relative_to(ROOT).as_posix().encode()).hexdigest()[:12]


def range_results():
    """{model path: its results on the range grid (tools/strength_eval.py), a win rate per map, player count and mode}."""
    out = {}
    for path in sorted((ROOT / 'reports/range').glob('*.json')):
        report = read_json(path)
        if not isinstance(report, dict) or not isinstance(report.get('models'), list) or not isinstance(report.get('cells'), dict):
            continue
        for m in report['models']:
            plain = m.get('plain') if isinstance(m, dict) else None
            if not plain or not plain.get('cells') or not m.get('model'):
                continue
            cells = [dict(report['cells'].get(name, {}), id=name, **{k: v.get(k) for k in ('score', 'lo', 'hi', 'games', 'conquest')})
                     for name, v in plain['cells'].items()]
            out[Path(m['model']).as_posix()] = dict(score=plain.get('range_score'), cells=cells, difficulty=report.get('difficulty'),
                                                    temperature=report.get('temperature'), source=path.relative_to(ROOT).as_posix())
    return out


def catalog():
    models = []
    ranges = range_results()

    def add(path, **info):
        path = Path(path)
        info.setdefault('smoke', False)
        if path.is_file():
            stat = path.stat()
            name = path.relative_to(ROOT).as_posix()
            models.append(dict(id=model_id(path), path=name, bytes=stat.st_size, created=stat.st_mtime, range=ranges.get(name), **info))

    for run in runs():
        folder = PERPETUAL / run['id']
        s = read_json(folder / 'state.json', {})
        by_gen = {r['generation']: r for r in s.get('ratings', [])}
        anchors = set(s.get('panel', []))
        current = (s.get('anchor') or {}).get('generation')
        for path in sorted((folder / 'models').glob('g*.pt'), key=lambda p: -int(p.stem[1:])):
            g = int(path.stem[1:])
            if g > s.get('generation', 0):
                continue    # trained but not yet committed; it may still be discarded
            r = by_gen.get(g, {})
            tags = (['current anchor'] if g == current else ['anchor'] if g in anchors else []) + \
                   (['origin'] if g == 0 else []) + (['latest'] if g == s.get('generation') else [])
            add(path, name=f'{run["name"]} · g{g}', source='perpetual', run=run['id'], run_name=run['name'],
                generation=g, tags=tags, anchor=r.get('anchor'), anchor_games=r.get('anchor_games'), elo=r.get('elo'), elo_se=r.get('elo_se'), anchor_score=r.get('anchor_score'),
                bot=r.get('bot'), value_loss=r.get('value_loss'), smoke=bool(run['config'].get('smoke')))
    for job in jobs():
        if job['kind'] != 'train':
            continue
        folder = JOBS / job['id']
        result = job.get('result') or {}
        add(folder / 'candidate.pt', name=f'{job["name"]} · candidate', source='job', run=job['id'], tags=['candidate'],
            bot=result.get('bot'), screen=result.get('screen'), history=job.get('history'))
    for folder in sorted(MANUAL.iterdir() if MANUAL.exists() else [], reverse=True):
        s = read_json(folder / 'status.json', {})
        result = s.get('result') or {}
        add(folder / 'candidate.pt', name=f'{folder.name} · candidate', source='manual', run=folder.name,
            tags=['candidate'], bot=result.get('bot'), screen=result.get('screen'), history=s.get('history'))
    shelf = ROOT / 'models'
    notes = read_json(shelf / 'catalog.json', {})          # descriptions of the committed models
    for path in sorted(shelf.rglob('*.pt'), key=lambda p: p.relative_to(shelf).as_posix()) if shelf.exists() else []:
        key = path.relative_to(shelf).as_posix()
        note = notes.get(key) if isinstance(notes.get(key), dict) else {}
        archived = key.startswith('archive/')
        tags = (['recommended'] if note.get('recommended') else []) + (['archive'] if archived else ['saved'])
        add(path, name=note.get('name') or key.removesuffix('.pt'), source='saved', tags=tags, summary=note.get('summary'),
            recommended=bool(note.get('recommended')), archived=archived, bot=note.get('bot'))
    return models


def model_path(models, ident):
    model = next((m for m in models if m['id'] == ident), None)
    if not model:
        raise ValueError('Choose a model from the library')
    return model, ROOT / model['path']


# ---------------------------------------------------------------- watch recordings
def watch_meta(folder):
    """A recording's meta.json. One whose recorder has exited without saying so counts as failed."""
    meta, worker = read_json(folder / 'meta.json'), read_json(folder / 'worker.json')
    if (not meta or meta.get('status') == 'running') and worker and not alive(worker):
        meta = read_json(folder / 'meta.json') or dict(status='running', frames=0)        # it may just have finished
        if meta.get('status') == 'running':
            words = [line for line in tail(folder / 'console.log', 4000).splitlines() if line.strip()]
            return dict(meta, status='failed', error='The recording stopped unexpectedly: ' + (words[-1] if words else 'no output'))
    return meta


def watches():
    out = []
    for folder in sorted(WATCH.iterdir() if WATCH.exists() else [], reverse=True)[:30]:
        meta = watch_meta(folder)
        if meta:
            out.append(dict(id=folder.name, **{k: meta.get(k) for k in
                       ('status', 'a', 'b', 'bot', 'difficulty', 'seed', 'turns', 'size', 'tribe_names', 'frames',
                        'result', 'started', 'error', 'mode_name')}))
    return out


def watch_frames(watch_id, start=0):
    folder = WATCH / safe_id(watch_id, 'game')
    meta = watch_meta(folder)
    if not meta:
        if folder.is_dir():
            return dict(meta=dict(status='starting', frames=0), frames=[], start=start)   # recorder still loading
        raise ValueError('Game not found')
    lines = tail(folder / 'frames.jsonl', 64 * 1024 * 1024).splitlines()
    frames = []
    for line in lines[start:start + 600]:
        try:
            frames.append(json.loads(line))
        except ValueError:
            break   # a line still being written
    return dict(meta=meta, frames=frames, start=start)
