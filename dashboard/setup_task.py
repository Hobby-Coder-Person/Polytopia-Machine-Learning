"""One setup step for Polytopia Studio's Start page, run as its own process.

  python dashboard/setup_task.py packages|gamedata|build|engine|all
  python dashboard/setup_task.py assets "PATH/TO/ASSET/PACK"

Progress goes to logs/dashboard/setup/<step>.json (status, stage, error) and
the console output to <step>.log beside it. ``all`` runs every required step
that is not done yet, in order. Each step is also an ordinary command line
(see docs/guides/setup.md), so nothing here is needed to use the project.
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import traceback

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT))

from polylearn.artifact_io import atomic_json  # noqa: E402
from polysharp import locate  # noqa: E402
from process_control import process_identity  # noqa: E402

SETUP = ROOT / 'logs/dashboard/setup'
DLL = ROOT / 'polysharp/src/Polysharp.Cli/bin/Release/net9.0/polysharp.dll'
FLAGS = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0


class Step:
    def __init__(self, name):
        self.name = name
        self.state = dict(status='running', stage='Starting', started=time.time(), error=None,
                          pid=os.getpid(), identity=process_identity(os.getpid()))
        self.save()

    def save(self):
        atomic_json(SETUP / f'{self.name}.json', self.state)

    def stage(self, text):
        print(f'== {text}', flush=True)
        self.state['stage'] = text
        self.save()

    def finish(self, error=None):
        self.state.update(status='failed' if error else 'complete', error=error, finished=time.time(),
                          stage='Failed' if error else 'Done')
        self.save()


def run(args, **kw):
    """Run a command, streaming its output into this step's log; raise on failure."""
    print('>', ' '.join(f'"{a}"' if ' ' in str(a) else str(a) for a in args), flush=True)
    process = subprocess.Popen([str(a) for a in args], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, encoding='utf-8', errors='replace', creationflags=FLAGS,
                               env={**os.environ, 'PYTHONIOENCODING': 'utf-8'}, **kw)
    for line in process.stdout:
        print(line.rstrip(), flush=True)
    if process.wait():
        raise RuntimeError(f'{Path(str(args[0])).name} exited with code {process.returncode}')


def packages(step):
    step.stage('Installing numpy, PyTorch (CPU), psutil and Pillow with pip')
    run([sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check', 'numpy>=2.0', 'torch>=2.4', 'psutil>=5.9', 'pillow'])


def gamedata(step):
    folder = locate.apply()
    bundle_path = Path(folder) / 'Polytopia_Data/data.unity3d'
    if not bundle_path.is_file():
        raise RuntimeError(f'{bundle_path} not found. Choose the game folder first.')
    step.stage('Unpacking the game data bundle')
    with tempfile.TemporaryDirectory(dir=SETUP) as scratch:
        blob = Path(scratch) / 'bundle.bin'
        run([sys.executable, '-u', ROOT / 'tools/unitybundle.py', bundle_path, blob])
        step.stage('Extracting the rule tables into gamedata/')
        run([sys.executable, '-u', ROOT / 'tools/extract_gamedata.py', blob, ROOT / 'gamedata'])
    if not any((ROOT / 'gamedata').glob('GameLogicData*.json')):
        raise RuntimeError('No GameLogicData found in the bundle. Is this the Windows build of the game?')


def build(step):
    step.stage('Compiling the engine driver (dotnet build, Release)')
    run(['dotnet', 'build', ROOT / 'polysharp/src/Polysharp.Cli', '-c', 'Release', '--nologo'])
    if not DLL.is_file():
        raise RuntimeError(f'The build finished but {DLL.relative_to(ROOT)} is missing')


def engine(step):
    folder = locate.apply()
    step.stage('Booting the engine')
    started = time.time()
    import numpy as np
    import torch
    torch.set_num_threads(1)
    from polysharp.client import Worker
    from polylearn.arena import Game, Policy, inputs, tribe_pool, tribes_for
    import store
    worker = Worker()
    try:
        boot = time.time() - started
        print(f'Engine ready in {boot:.1f}s: {len(worker.metadata.get("action_kinds", []))} action kinds', flush=True)
        step.stage('Starting a game against the built-in bot')
        seed = 7
        tribes = tribes_for(seed, tribe_pool('regular'))
        reply = worker.request(op='reset', env=0, seed=seed, size=11, mode=2, tribes=tribes, difficulty=0, action_names=False,
                               agents=[1], human_players=1, max_turns=30)
        print(f'Game started: {reply["action_count"]} legal actions on turn {reply.get("turn", 0)}', flush=True)
        models = [m for m in store.catalog() if m['source'] == 'saved' and not m.get('archived')]
        model = next((m for m in models if m.get('recommended')), models[0] if models else None)
        if model:
            step.stage(f'Letting {model["name"]} choose moves')
            from polylearn import kernel
            from polylearn.model import load
            print('Network: ' + (f'PyTorch only ({kernel.why()})' if kernel.why() else 'compiled kernel'), flush=True)
            policy = Policy(load(ROOT / model['path'])[0], 0.5)
            game = Game(0, seed, tribes, {1: 'a', 2: 'bot'}, difficulty=0, mode=2, turns=30)
            generator = torch.Generator().manual_seed(seed)
            for _ in range(5):
                reply['inputs'] = inputs(reply, game, 1)
                action = int(policy.act([reply], generator)[0][0])
                reply = worker.request(op='step', env=0, action=action)
            print('Five moves played.', flush=True)
        summary = f'Engine booted in {boot:.1f}s; ' + (f'{model["name"]} played five moves against the built-in bot.' if model
                                                        else 'a game against the built-in bot started.')
        atomic_json(SETUP / 'engine_result.json', dict(ok=True, summary=summary, dll_mtime=DLL.stat().st_mtime,
                                                     game_dir=str(folder), finished=time.time()))
        print(summary, flush=True)
    finally:
        worker.close()


def assets(step, pack):
    if not pack or not Path(pack).is_dir():
        raise RuntimeError(f'Asset pack folder not found: {pack}')
    step.stage('Converting the official sprites for the Watch view')
    run([sys.executable, '-u', ROOT / 'tools/import_assets.py', pack])


def everything(step):
    """Every required step that is not done yet, in order."""
    import readiness
    order = ('packages', 'gamedata', 'build', 'engine')
    for name in order:
        item = next(c for c in readiness.checks([]) if c['id'] == name)
        if item['status'] == 'ok':
            print(f'== {name}: already done', flush=True)
            continue
        if item['status'] == 'blocked':
            raise RuntimeError(f'{item["title"]}: first {item["needs"]} (see the checklist)')
        step.stage({'packages': 'Installing Python packages', 'gamedata': 'Extracting the game rules',
                    'build': 'Building the engine driver', 'engine': 'Testing the engine'}[name])
        sub = Step(name)
        try:
            STEPS[name](sub)
            sub.finish()
        except BaseException as error:  # noqa: BLE001
            sub.finish(f'{type(error).__name__}: {error}' if not isinstance(error, RuntimeError) else str(error))
            raise
        if name == 'packages':      # later steps need the new packages: continue in a fresh interpreter
            run([sys.executable, '-u', __file__, 'all'])
            return


STEPS = dict(packages=packages, gamedata=gamedata, build=build, engine=engine, all=everything)


def main():
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    name = sys.argv[1] if len(sys.argv) > 1 else ''
    if name not in (*STEPS, 'assets'):
        sys.exit(__doc__)
    SETUP.mkdir(parents=True, exist_ok=True)
    step = Step(name)
    try:
        assets(step, sys.argv[2] if len(sys.argv) > 2 else '') if name == 'assets' else STEPS[name](step)
        step.finish()
        print('== Done', flush=True)
    except BaseException as error:  # noqa: BLE001 - recorded for the page
        traceback.print_exc()
        step.finish(str(error) if isinstance(error, RuntimeError) else f'{type(error).__name__}: {error}')
        sys.exit(1)


if __name__ == '__main__':
    main()
