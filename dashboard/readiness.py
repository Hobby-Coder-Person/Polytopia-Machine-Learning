"""First-run checklist for Polytopia Studio's Start page.

Each check is cheap (file lookups, package metadata, one cached ``dotnet``
call), so the page can poll it. Fixes run as separate processes through
setup_task.py and report into logs/dashboard/setup/<step>.json and .log.
"""
import importlib.metadata
import importlib.util
import os
import shutil
import subprocess
import sys
import time

import store
from polysharp import locate

ROOT = store.ROOT
SETUP = store.LOGS / 'dashboard/setup'
DLL = ROOT / 'polysharp/src/Polysharp.Cli/bin/Release/net9.0/polysharp.dll'
SOURCES = ROOT / 'polysharp/src'
GAMEDATA = ROOT / 'gamedata'
ASSETS = ROOT / 'dashboard/web/assets/manifest.json'
PACKAGES = (('numpy', 'numpy', '2.0'), ('torch', 'torch', '2.4'), ('psutil', 'psutil', '5.9'))
OPTIONAL_PACKAGES = (('pillow', 'PIL', None),)
STEPS = ('packages', 'gamedata', 'build', 'engine', 'assets', 'all')
DOTNET_URL = 'https://dotnet.microsoft.com/download/dotnet/9.0'
_dotnet = {}


def version_tuple(text):
    out = []
    for part in str(text).split('+')[0].split('.')[:3]:
        digits = ''.join(ch for ch in part if ch.isdigit())
        out.append(int(digits or 0))
    return tuple(out)


def packages():
    """[(name, installed version or None, minimum)] for the required packages, then the optional ones."""
    rows = []
    for name, module, minimum in PACKAGES + OPTIONAL_PACKAGES:
        try:
            installed = importlib.metadata.version(name) if importlib.util.find_spec(module) else None
        except (importlib.metadata.PackageNotFoundError, ValueError, ImportError):
            installed = None
        rows.append((name, installed, minimum))
    return rows


def dotnet_list(what, refresh=False):
    """Lines of ``dotnet --list-sdks`` or ``--list-runtimes`` (cached for a minute; ``dotnet`` takes a moment to answer)."""
    stamp, value = _dotnet.get(what, (0.0, None))
    if refresh or value is None or time.monotonic() - stamp > 60:
        value = []
        exe = shutil.which('dotnet')
        if exe:
            try:
                flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
                out = subprocess.run([exe, f'--list-{what}'], capture_output=True, text=True, timeout=20, creationflags=flags).stdout
                value = [line for line in out.splitlines() if line.strip()]
            except (OSError, subprocess.SubprocessError):
                value = []
        _dotnet[what] = (time.monotonic(), value)
    return value


def dotnet_sdks(refresh=False):
    """Installed .NET SDK versions."""
    return [line.split()[0] for line in dotnet_list('sdks', refresh)]


def dotnet_runtimes(refresh=False):
    """Installed versions of the .NET runtime (Microsoft.NETCore.App)."""
    rows = [line.split() for line in dotnet_list('runtimes', refresh)]
    return [row[1] for row in rows if len(row) > 1 and row[0] == 'Microsoft.NETCore.App']


def newest_source():
    newest = 0.0
    for pattern in ('*.cs', '*.csproj'):
        for path in SOURCES.rglob(pattern):
            if 'bin' in path.parts or 'obj' in path.parts:
                continue
            newest = max(newest, path.stat().st_mtime)
    return newest


def built_at():
    """When the driver was last compiled. A change in one library leaves the other files as they were."""
    return max(path.stat().st_mtime for path in DLL.parent.glob('*.dll') if path.name.lower().startswith('polysharp'))


def task(step):
    """State of the latest setup task for ``step``: status, times, error and the log tail."""
    state = store.read_json(SETUP / f'{step}.json', {}) or {}
    if state.get('status') == 'running' and not store.alive(state):     # the step records its own process
        state = {**state, 'status': 'failed', 'error': state.get('error') or 'The setup task exited unexpectedly. See its log.'}
    return state


def running():
    """The setup step being worked on now, or None. "all" comes first: its log also has the steps it runs."""
    for step in sorted(STEPS, key=lambda s: s != 'all'):
        if task(step).get('status') == 'running':
            return step
    return None


def check(id, title, status, detail, *, required=True, action=None, label=None, needs=None, help=None, command=None):
    return dict(id=id, title=title, status=status, detail=detail, required=required, action=action, label=label,
                needs=needs, help=help, command=command)


def with_task(item, step):
    """Overlay a running or failed setup task on a check."""
    t = task(step)
    if t.get('status') == 'running':
        item.update(status='running', detail=t.get('stage') or 'Working…')
    elif t.get('status') == 'failed' and item['status'] != 'ok':
        item.update(status='failed', detail=(t.get('error') or 'Failed') + ' · See the log below and try again.')
    return item


def checks(models):
    items = []
    # 1. Python and packages
    py = sys.version_info
    rows = packages()
    missing = [n for n, v, minimum in rows[:len(PACKAGES)] if not v or (minimum and version_tuple(v) < version_tuple(minimum))]
    versions = ', '.join(f'{n} {v}' if v else f'{n} missing' for n, v, _ in rows[:len(PACKAGES)])
    pillow = rows[-1][1]
    if py < (3, 10) or sys.maxsize < 2 ** 32:
        items.append(check('python', 'Python 3.10+ (64-bit)', 'missing',
                           f'This is Python {py.major}.{py.minor} at {sys.executable}. Install 64-bit Python 3.12 from python.org, then restart the studio.',
                           command='winget install Python.Python.3.12'))
    items.append(with_task(check('packages', 'Python packages', 'missing' if missing else 'ok',
                                 (f'Missing or too old: {", ".join(missing)}. ' if missing else '') + versions +
                                 (f' · Pillow {pillow}' if pillow else ' · Pillow not installed (only needed to import game art)'),
                                 action='packages' if missing or not pillow else None,
                                 label='Install packages' if missing else 'Install Pillow',
                                 command=f'"{sys.executable}" -m pip install "numpy>=2.0" "torch>=2.4" "psutil>=5.9" pillow',
                                 help='PyTorch is about 200 MB; installing takes a few minutes.'), 'packages'))
    # 2. The game
    folder, how = locate.game_dir()
    found = locate.is_game_dir(folder)
    items.append(check('game', 'The Battle of Polytopia (Windows, Steam)', 'ok' if found else 'missing',
                       f'{folder} · found through {how}' if found else
                       f'Not found (looked in {folder} and your Steam libraries). Install the game from Steam, or paste its folder below: the one that holds GameAssembly.dll.',
                       action='game_dir', label='Choose folder', help='The engine runs the game\'s own code headless; nothing is sent anywhere.'))
    # 3. .NET: the SDK builds the engine driver; a release download brings it built and needs only the runtime
    built = DLL.is_file()
    stale = built and newest_source() > built_at() + 1
    sdks = dotnet_sdks()
    net9 = [v for v in sdks if version_tuple(v) >= (9,)]
    run9 = [v for v in dotnet_runtimes() if version_tuple(v) >= (9,)]         # the driver rolls forward to a newer one
    ready = net9 or (built and not stale and run9)
    items.append(check('dotnet', '.NET 9', 'ok' if ready else 'missing',
                       f'.NET SDK {net9[-1]}' if net9 else f'.NET runtime {run9[-1]} (the engine driver is already built)' if ready else
                       'The engine driver is built, but running it needs the .NET 9 runtime. Install it, then press Check again.' if built and not stale else ('Installed SDKs: ' + ', '.join(sdks) + '. Version 9 is needed.' if sdks else
                                                           'The dotnet command was not found. Install the .NET 9 SDK, then press Check again.'),
                       command='winget install Microsoft.DotNet.' + ('Runtime.9' if built and not stale else 'SDK.9'), help=DOTNET_URL))
    # 4. Game data extracted from the install
    data = sorted(GAMEDATA.glob('GameLogicData*.json'))
    items.append(with_task(check('gamedata', 'Game rules extracted', 'ok' if data else 'blocked' if not found else 'missing',
                                 f'{len(data)} GameLogicData versions in gamedata/' if data else
                                 'Read the rule tables (units, techs, buildings) from your own install. Takes a few seconds.',
                                 action='gamedata', label='Extract', needs=None if found else 'game'), 'gamedata'))
    # 5. Engine driver build
    items.append(with_task(check('build', 'Engine driver built (Polysharp)', 'stale' if stale else 'ok' if built else 'blocked' if not net9 else 'missing',
                                 'Sources changed since the last build; rebuild to use them.' if stale else
                                 f'polysharp.dll built {store_date(built_at())}' if built else
                                 'Compile the C# driver that runs the engine. Takes about a minute the first time.',
                                 action='build', label='Rebuild' if built else 'Build', needs=None if net9 else 'dotnet',
                                 command='dotnet build polysharp/src/Polysharp.Cli -c Release'), 'build'))
    # 6. End-to-end engine test
    result = store.read_json(SETUP / 'engine_result.json', {}) or {}
    fresh = result.get('ok') and built and abs(result.get('dll_mtime', 0) - DLL.stat().st_mtime) < 1 and result.get('game_dir') == str(folder)
    prerequisites = not missing and found and data and built
    items.append(with_task(check('engine', 'Engine test', 'ok' if fresh else 'blocked' if not prerequisites else 'missing',
                                 result.get('summary', '') if fresh else
                                 'Boots the engine, starts a game against the built-in bot and lets a model choose a move. Takes a few seconds.',
                                 action='engine', label='Run test', needs=None if prerequisites else 'the steps above'), 'engine'))
    # 7. Optional extras
    models = [m for m in models if m['source'] == 'saved' and not m.get('archived')]
    items.append(check('models', 'Starter models', 'ok' if models else 'optional',
                       f'{len(models)} saved models, including {next((m["name"] for m in models if m.get("recommended")), models[0]["name"])}' if models else
                       'No saved models in models/. Training can still start from a random network (slow to learn).', required=False))
    items.append(with_task(check('assets', 'Official game art (optional)', 'ok' if ASSETS.is_file() else 'optional',
                                 'The Watch view draws units and buildings with the game\'s sprites.' if ASSETS.is_file() else
                                 'Without it the Watch view draws a clean vector map. To use the real sprites, download the asset pack from Polytopia\'s website, unzip it, and import the folder.',
                                 required=False, action='assets', label='Import art', needs=None if pillow else 'Pillow',
                                 help='https://polytopia.io/press-kit'), 'assets'))
    return items


def store_date(stamp):
    return time.strftime('%d %b %Y %H:%M', time.localtime(stamp))


def summary(models):
    items = checks(models)
    required = [c for c in items if c['required']]
    done = sum(c['status'] == 'ok' for c in required)
    return dict(checks=items, ready=done == len(required), done=done, total=len(required), running=running(),
                engine_ready=all(c['status'] in ('ok', 'stale') for c in required if c['id'] != 'engine'),
                python=sys.executable, root=str(ROOT))


def blockers():
    """Why games cannot run yet (missing packages, game, rules or build), or None. Cheap enough per request."""
    missing = [n for n, v, minimum in packages()[:len(PACKAGES)] if not v]
    reasons = []
    if missing:
        reasons.append('install the Python packages (' + ', '.join(missing) + ')')
    if not locate.is_game_dir(locate.game_dir()[0]):
        reasons.append('point the studio at your Polytopia install')
    if not any(GAMEDATA.glob('GameLogicData*.json')):
        reasons.append('extract the game rules')
    if not DLL.is_file():
        reasons.append('build the engine driver')
    if not reasons:
        return None
    return 'Setup is not finished: ' + '; '.join(reasons) + '. Open "Start here" in the sidebar to do it in a click.'


def log(step):
    return store.tail(SETUP / f'{step}.log', 20000)
