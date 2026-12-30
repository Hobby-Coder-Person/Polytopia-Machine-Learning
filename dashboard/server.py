"""Loopback-only Polytopia Studio. Standard-library HTTP, no cloud services.

Compute runs in separate processes (perpetual runs, jobs, spectator games) and
reports through files; this service only starts, signals and reads them, so it
can restart at any time without disturbing a run.
"""
import argparse
from datetime import datetime
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import insights  # noqa: E402
import readiness  # noqa: E402
import store  # noqa: E402
import version  # noqa: E402
from process_control import process_identity  # noqa: E402
from polylearn.artifact_io import atomic_json  # noqa: E402
from polylearn import jobs as job_rules  # noqa: E402
from polylearn.recipes import FROZEN, LIMITS, PERPETUAL, PRESETS, SMOKE, changes, validate  # noqa: E402
from polylearn.perpetual import LEGACY, PATCH, terminate  # noqa: E402
from polysharp import locate  # noqa: E402

CODE = version.fingerprint()
WEB = HERE / 'web'
PAGES = ('style.css', 'pieces.js', 'charts.js', 'app.js', 'home.js', 'analysis.js', 'runs.js', 'matches.js', 'models.js', 'replay.js', 'guide.js')
STATIC = {'/': 'index.html', '/index.html': 'index.html', **{'/' + name: name for name in PAGES}}
FLAGS = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP if os.name == 'nt' else 0
APP = 'polytopia-studio'
ASSET = re.compile(r'(?:[\w-]+/)*[\w-]+\.(?:webp|json)', re.ASCII)       # never a drive, a share or a parent folder


def spawn(args, log_path, record=None, mode='a', **notes):
    """Start a worker; ``record``: a file that gets its process identity and ``notes``."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, 'PYTHONIOENCODING': 'utf-8', 'POLYTOPIA_DIR': str(locate.game_dir()[0])}   # the folder chosen on the Home page
    with log_path.open(mode, encoding='utf-8') as log:
        process = subprocess.Popen(args, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, creationflags=FLAGS, env=env)
    if record:
        atomic_json(record, dict(pid=process.pid, identity=process_identity(process.pid), started=time.time(), **notes))
    return process


def kill_tree(pid):
    if os.name == 'nt':
        subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'], capture_output=True, timeout=30)
    else:
        os.kill(pid, 15)


def machine():
    try:
        import psutil
    except ImportError:
        return None
    disk = psutil.disk_usage(str(ROOT))
    memory = psutil.virtual_memory()
    return dict(cpu=psutil.cpu_percent(percpu=True), memory_used=memory.used, memory_total=memory.total,
                disk_free=disk.free, disk_total=disk.total)


def recipe_flags(values):
    args = []
    for key, value in values.items():
        flag = '--' + key.replace('_', '-')
        if type(value) is bool:
            args.append(flag if value else '--no-' + key.replace('_', '-'))
        elif value is not None:
            args += [flag, str(value)]
    return args


def run_changes(run, body):
    """Validated {key: new value} for the settings ``body`` changes in ``run``'s saved recipe, together with
    the changes that are still waiting for the next generation (``body`` wins)."""
    saved = store.read_json(store.PERPETUAL / run['id'] / 'config.json', {})
    current = validate(dict(LEGACY, **saved), PERPETUAL)
    waiting = store.store_patch(store.PERPETUAL / run['id']) or {}
    given = {k: v for k, v in {**waiting, **body}.items() if k in PERPETUAL and k not in FROZEN}
    diff = changes(current, validate(dict(current, **given), PERPETUAL))
    generations = diff.get('generations', [None, current['generations']])[1]
    if generations and generations <= run['generation']:
        raise ValueError('The generation limit must be 0 (open-ended) or above the completed generation')
    return {k: new for k, (_, new) in diff.items()}


class Studio:
    def __init__(self):
        self.lock = threading.RLock()
        self.token = secrets.token_urlsafe(32)
        self.processes = {}
        self._models = (0.0, [])
        self._analyses = {}

    def models(self, fresh=False):
        stamp, models = self._models
        if fresh or time.monotonic() - stamp > 5:
            models = store.catalog()
            self._models = (time.monotonic(), models)
        return models

    def run(self, run_id):
        """One run in detail, with its analysis (worked out again only when a generation or a test was added)."""
        detail = store.run_detail(run_id)
        state = store.read_json(store.PERPETUAL / run_id / 'state.json', {})
        key = (state.get('generation'), len(state.get('ratings', [])), len(state.get('promotions', [])), len(state.get('recipe_changes', [])))
        if self._analyses.get(run_id, (None,))[0] != key:
            self._analyses[run_id] = (key, insights.analyse(state, {**PERPETUAL, **LEGACY, **state.get('config', {})}))
        return dict(detail, analysis=self._analyses[run_id][1], machine=machine())

    def state(self):
        owner = store.lock_owner()
        return dict(jobs=store.jobs()[:40], runs=store.runs(), lock=owner, watches=store.watches()[:12])

    def busy(self):
        owner = store.lock_owner()
        if owner:
            return f'{owner.get("kind", "A training process").capitalize()} {owner.get("run", "")} holds the compute lock.'
        if any(j['live'] for j in store.jobs()):
            return 'A job is still running.'
        if any(r['live'] and r['status'] != 'paused' for r in store.runs()):
            return 'A perpetual run is active. Pause or stop it first.'
        return None

    # ------------------------------------------------------------ jobs
    def start_job(self, b):
        with self.lock:
            reason = readiness.blockers() or self.busy()
            if reason:
                raise ValueError(reason)
            kind = b.get('kind')
            if kind not in job_rules.RUNNERS:
                raise ValueError('Unknown job type')
            settings = {k: v for k, v in b.items() if k in job_rules.JOB}
            labels = {}
            models = self.models(fresh=True)
            for key in ('model', 'opponent'):
                if b.get(key):
                    model, path = store.model_path(models, b[key])
                    settings[key], labels[key] = str(path), model['name']
            job_rules.checked(settings, kind)          # same validation the worker applies
            name = b.get('name', '')
            if not isinstance(name, str) or len(name) > 80:
                raise ValueError('Run name must be at most 80 characters')
            job_id = datetime.now().strftime('%Y%m%d_%H%M%S_') + secrets.token_hex(3)
            folder = store.JOBS / job_id
            folder.mkdir(parents=True)
            default = dict(train='Training run', compare='Paired comparison', bot='Bot benchmark')[kind]
            atomic_json(folder / 'config.json', dict(id=job_id, kind=kind, name=name.strip() or default,
                                                     created=time.time(), settings=settings, labels=labels))
            atomic_json(folder / 'status.json', dict(status='starting', stage='Starting worker'))
            self.processes[job_id] = spawn([sys.executable, '-u', '-m', 'polylearn.jobs', 'run', str(folder)],
                                           folder / 'worker.log', folder / 'worker.json')
            return dict(id=job_id)

    def cancel(self, job_id):
        with self.lock:
            folder = store.JOBS / store.safe_id(job_id, 'job')
            worker = store.read_json(folder / 'worker.json', {})
            if not store.alive(worker):
                raise ValueError('This job is not running')
            kill_tree(worker['pid'])
            owner = store.read_json(store.LOCK / 'owner.json', {})
            if owner.get('run') == job_id:
                import shutil
                shutil.rmtree(store.LOCK, ignore_errors=True)
            status = store.read_json(folder / 'status.json', {})
            atomic_json(folder / 'status.json', {**status, 'status': 'cancelled', 'stage': 'Cancelled',
                                                 'progress': None, 'finished': time.time()})
            return dict(ok=True)

    # ------------------------------------------------------------ perpetual
    def perpetual_start(self, b):
        with self.lock:
            reason = readiness.blockers() or self.busy()
            if reason:
                raise ValueError(reason)
            script = str(ROOT / 'polylearn/perpetual.py')
            if b.get('resume'):
                run = next((r for r in store.runs() if r['id'] == b['resume']), None)
                if not run or not run['can_resume']:
                    raise ValueError('This run cannot be resumed')
                args = [sys.executable, '-u', script, '--resume', run['id'], *recipe_flags(run_changes(run, b))]
                (store.PERPETUAL / run['id'] / PATCH).unlink(missing_ok=True)       # its changes are among the flags now
                run_id = run['id']
            else:
                smoke = b.get('smoke') is True
                given = {k: v for k, v in b.items() if k in PERPETUAL and k != 'seed'}
                preset = PRESETS.get(str(b.get('preset')), {})              # for the settings that the form does not show
                config = validate(given, {**PERPETUAL, **preset, **(SMOKE if smoke else {})})
                name = b.get('name', '')
                if not isinstance(name, str) or len(name) > 80:
                    raise ValueError('Run name must be at most 80 characters')
                run_id = 'perpetual_' + datetime.now().strftime('%Y%m%d_%H%M%S_') + secrets.token_hex(3)
                args = [sys.executable, '-u', script, '--run-id', run_id, '--name=' + (name.strip() or 'Perpetual self-play')]
                if smoke:
                    args.append('--smoke')
                if b.get('init'):
                    _, init = store.model_path(self.models(fresh=True), b['init'])
                    args += ['--init', str(init)]
                args += recipe_flags(config)
            folder = store.PERPETUAL / run_id
            self.processes[run_id] = spawn(args, folder / 'console.log', folder / 'worker.json',
                                           name=run['name'] if b.get('resume') else name.strip())
            return dict(id=run_id)

    def perpetual_recipe(self, b):
        """Change a live run's recipe; it applies at the next generation boundary."""
        with self.lock:
            run = next((r for r in store.runs() if r['id'] == b.get('id')), None)
            if not run:
                raise ValueError('Run not found')
            if not run['live']:
                raise ValueError('This run is not running; use Resume with these settings')
            values = run_changes(run, b)
            patch = store.PERPETUAL / run['id'] / PATCH
            if not values:
                if patch.exists():                       # back to the settings in use: withdraw the waiting change
                    patch.unlink()
                    return dict(ok=True, changes={})
                raise ValueError('Nothing changed')
            atomic_json(patch, values)
            return dict(ok=True, changes=values)

    def perpetual_control(self, b):
        with self.lock:
            run = next((r for r in store.runs() if r['id'] == b.get('id')), None)
            if not run or not run['live']:
                raise ValueError('No live worker for this run')
            folder = store.PERPETUAL / run['id']
            action = b.get('action')
            if action == 'pause':
                (folder / 'PAUSE').touch()
            elif action == 'stop':
                (folder / 'STOP').touch()
            elif action == 'terminate':
                lost = terminate(run['id'], 'Terminated from the dashboard')
                return dict(ok=True, discarded_generation=lost)
            elif action == 'continue':
                if (folder / 'STOP').exists():
                    raise ValueError('Stop already requested; wait for the run to finish')
                (folder / 'PAUSE').unlink(missing_ok=True)
            else:
                raise ValueError('Unknown control')
            return dict(ok=True)

    # ------------------------------------------------------------ spectator games
    def watch_new(self, b):
        with self.lock:
            reason = readiness.blockers()
            if reason:
                raise ValueError(reason)
            if any(w['status'] == 'running' for w in store.watches()[:5]):
                raise ValueError('A game is still being recorded; wait a moment')
            models = self.models(fresh=True)
            a_model, a_path = store.model_path(models, b.get('a'))
            opponent = b.get('b')
            if opponent == 'bot':
                b_arg, b_label = 'bot', 'Built-in bot'
            else:
                b_model, b_path = store.model_path(models, opponent)
                b_arg, b_label = str(b_path), b_model['name']
            difficulty, turns, size, mode = b.get('difficulty', 0), b.get('turns', 50), b.get('size', 11), b.get('mode', 2)
            search = b.get('search', 0)
            for value, low, high, label in ((difficulty, 0, 3, 'difficulty'), (turns, 3, 300, 'turns'),
                                            (size, 11, 20, 'map size'), (mode, 1, 3, 'mode'), (search, 0, 32, 'turn search')):
                if type(value) is not int or not low <= value <= high:
                    raise ValueError(f'{label} must be {low}–{high}')
            seed = b.get('seed') if type(b.get('seed')) is int else secrets.randbelow(1_000_000_000)
            watch_id = datetime.now().strftime('%Y%m%d_%H%M%S_') + secrets.token_hex(2)
            folder = store.WATCH / watch_id
            folder.mkdir(parents=True)
            spawn([sys.executable, '-u', '-m', 'polylearn.spectate', '--a', str(a_path), '--b', b_arg,
                   '--difficulty', str(difficulty), '--turns', str(turns), '--size', str(size), '--seed', str(seed),
                   '--mode', str(mode), '--search', str(search),
                   '--out', str(folder), '--label-a', a_model['name'], '--label-b', b_label], folder / 'console.log', folder / 'worker.json')
            return dict(id=watch_id)

    # ------------------------------------------------------------ first-run setup
    def setup_run(self, b):
        with self.lock:
            step = b.get('step')
            if step not in readiness.STEPS:
                raise ValueError('Unknown setup step')
            if readiness.running():
                raise ValueError('A setup step is already running; wait for it to finish')
            if step in ('packages', 'build', 'all') and (any(r['live'] for r in store.runs()) or any(j['live'] for j in store.jobs())
                                                         or any(w['status'] == 'running' for w in store.watches()[:5])):
                raise ValueError('Stop the running training first: it is using the files this step replaces')
            args = [sys.executable, '-u', str(HERE / 'setup_task.py'), step]
            if step == 'assets':
                pack = str(b.get('path') or '').strip().strip('"')
                if not pack or not Path(pack).is_dir():
                    raise ValueError('Paste the folder of the unzipped asset pack (it holds Terrain, Units and Buildings)')
                args.append(pack)
            log = readiness.SETUP / f'{step}.log'
            process = spawn(args, log, mode='w')
            atomic_json(readiness.SETUP / f'{step}.json', dict(status='running', stage='Starting', started=time.time(),
                                                              pid=process.pid, identity=process_identity(process.pid)))
            return dict(ok=True, step=step)

    def setup_game_dir(self, b):
        with self.lock:
            if b.get('detect'):
                found = locate.detect()
                if not found:
                    raise ValueError('No Polytopia install found in your Steam libraries. Paste its folder instead.')
                folder = locate.save(found[0])
            else:
                folder = locate.save(b.get('path') or '')
            return dict(ok=True, game_dir=str(folder))


class Handler(BaseHTTPRequestHandler):
    server_version = 'PolytopiaStudio/1'

    def log_message(self, format, *args):
        if len(args) > 1 and str(args[1]) not in ('200', '201', '304'):
            super().log_message(format, *args)

    def allowed_host(self):
        return self.headers.get('Host') in (f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}')

    def reply(self, value, status=200, content_type='application/json; charset=utf-8'):
        data = json.dumps(value, allow_nan=False, default=str).encode()             if content_type.startswith('application/json') and not isinstance(value, bytes) else value
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'max-age=86400' if content_type == 'image/webp' else 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; img-src 'self' data:; style-src 'self'; "
                         "script-src 'self'; connect-src 'self'; frame-ancestors 'none'")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        if not self.allowed_host():
            return self.reply({'error': 'Localhost only'}, 403)
        url = urlsplit(self.path)
        path, query, studio = url.path, parse_qs(url.query), self.server.studio
        arg = lambda key, default='': query.get(key, [default])[0]   # noqa: E731
        try:
            if path == '/api/health':
                return self.reply(dict(app=APP, root=str(ROOT), version=version.API_VERSION, code=CODE,
                                       port=self.server.server_port))
            if path == '/api/bootstrap':
                return self.reply(dict(token=studio.token, models=studio.models(), defaults=PERPETUAL, smoke=SMOKE, presets=PRESETS,
                                       frozen=FROZEN, legacy=LEGACY, limits=LIMITS,
                                       job_defaults=job_rules.JOB, setup=readiness.summary(studio.models()), **studio.state()))
            if path == '/api/setup':
                if arg('refresh'):
                    readiness.dotnet_sdks(refresh=True)
                step = arg('log')
                return self.reply(dict(readiness.summary(studio.models()),
                                       log=readiness.log(step) if step in readiness.STEPS else None,
                                       task=readiness.task(step) if step in readiness.STEPS else None))
            if path == '/api/state':
                return self.reply(studio.state())
            if path == '/api/models':
                return self.reply(dict(models=studio.models(fresh=True)))
            if path == '/api/run':
                return self.reply(studio.run(arg('id')))
            if path == '/api/job':
                return self.reply(store.job_detail(arg('id')))
            if path == '/api/watch':
                return self.reply(store.watch_frames(arg('id'), max(0, int(arg('from', '0') or 0))))
            if path == '/assets/manifest.json' and not (WEB / 'assets/manifest.json').is_file():
                return self.reply(None)          # no game art imported: the Watch view draws vectors
            if path.startswith('/assets/'):     # game art from tools/import_assets.py (only files inside web/assets)
                name = path[len('/assets/'):]
                f = WEB / 'assets' / name
                if not ASSET.fullmatch(name) or not f.is_file():
                    return self.reply({'error': 'Not found'}, 404)
                return self.reply(f.read_bytes(), content_type='image/webp' if f.suffix == '.webp' else 'application/json')
            if path in STATIC:
                f = WEB / STATIC[path]
                mime = mimetypes.guess_type(f.name)[0] or 'application/octet-stream'
                return self.reply(f.read_bytes(), content_type=mime + '; charset=utf-8')
            self.reply({'error': 'Not found'}, 404)
        except ValueError as error:
            self.reply({'error': str(error)}, 400)
        except Exception as error:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            self.reply({'error': str(error)}, 500)

    def do_POST(self):
        studio = self.server.studio
        origin = self.headers.get('Origin')
        port = self.server.server_port
        if not self.allowed_host() or (origin and origin not in (f'http://127.0.0.1:{port}', f'http://localhost:{port}')) \
                or self.headers.get('X-CSRF-Token') != studio.token:
            return self.reply({'error': 'Refresh the dashboard before sending a command'}, 403)
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 32768 or self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
                raise ValueError('Expected a small JSON request')
            b = json.loads(self.rfile.read(length))
            if not isinstance(b, dict):
                raise ValueError('Expected a JSON object')
            path = urlsplit(self.path).path
            if path == '/api/jobs':
                return self.reply(studio.start_job(b), 201)
            if path == '/api/cancel':
                return self.reply(studio.cancel(b.get('id')))
            if path == '/api/perpetual/start':
                return self.reply(studio.perpetual_start(b), 201)
            if path == '/api/perpetual/recipe':
                return self.reply(studio.perpetual_recipe(b))
            if path == '/api/perpetual/control':
                return self.reply(studio.perpetual_control(b))
            if path == '/api/setup/run':
                return self.reply(studio.setup_run(b), 201)
            if path == '/api/setup/game-dir':
                return self.reply(studio.setup_game_dir(b))
            if path == '/api/watch/new':
                return self.reply(studio.watch_new(b), 201)
            if path == '/api/shutdown':
                if any(j['live'] for j in store.jobs()):
                    raise ValueError('Cancel the running job before stopping the service')
                self.reply(dict(ok=True))
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            self.reply({'error': 'Not found'}, 404)
        except (ValueError, TypeError) as error:
            self.reply({'error': str(error)}, 400)
        except Exception as error:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            self.reply({'error': str(error)}, 500)


class Server(ThreadingHTTPServer):
    """Windows lets a second program bind a port "in reuse" and take part of its requests: ask for it alone."""
    allow_reuse_address = os.name != 'nt'

    def server_bind(self):
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=8780)
    a = ap.parse_args()
    server = Server(('127.0.0.1', a.port), Handler)
    server.studio = Studio()
    print(f'Polytopia Studio http://127.0.0.1:{server.server_port}', flush=True)
    try:
        server.serve_forever(poll_interval=.25)
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
