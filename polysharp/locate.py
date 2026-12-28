"""Find the local Polytopia install.

Order: the ``POLYTOPIA_DIR`` environment variable, then the folder saved in
``polytopia.local.json`` (written by Polytopia Studio's setup page; not
committed), then every Steam library on this machine, then Steam's
default folder. ``apply()`` exports the result as ``POLYTOPIA_DIR`` so the C# engine
and ``polyheadless`` (which read only the environment) see the same folder.
"""
import json
import os
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / 'polytopia.local.json'
DEFAULT = Path(r'C:\Program Files (x86)\Steam\steamapps\common\The Battle of Polytopia')
GAME_FOLDER = 'The Battle of Polytopia'


def is_game_dir(path):
    """True if ``path`` holds the Windows build the engine boots (GameAssembly.dll and its data)."""
    try:
        path = Path(path)
        return (path / 'GameAssembly.dll').is_file() and (path / 'Polytopia_Data').is_dir()
    except (OSError, TypeError, ValueError):
        return False


def saved():
    """The folder saved by the setup page, or None."""
    try:
        value = json.loads(CONFIG.read_text(encoding='utf-8')).get('game_dir')
        return Path(value) if value else None
    except (OSError, ValueError, AttributeError):
        return None


def save(path):
    """Remember ``path`` as the game folder; refuses a folder without the game."""
    path = Path(str(path).strip().strip('"')).expanduser()
    if not is_game_dir(path):
        raise ValueError(f'No Polytopia install in {path}: expected GameAssembly.dll and Polytopia_Data there')
    try:
        current = json.loads(CONFIG.read_text(encoding='utf-8'))
        current = current if isinstance(current, dict) else {}
    except (OSError, ValueError):
        current = {}
    current['game_dir'] = str(path.resolve())
    CONFIG.write_text(json.dumps(current, indent=2) + '\n', encoding='utf-8')
    return path.resolve()


def steam_libraries():
    """Steam library folders listed by the local Steam client (Windows registry and libraryfolders.vdf)."""
    roots = []
    if os.name == 'nt':
        try:
            import winreg
            for hive, key in ((winreg.HKEY_CURRENT_USER, r'Software\Valve\Steam'),
                              (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node\Valve\Steam')):
                try:
                    with winreg.OpenKey(hive, key) as handle:
                        for name in ('SteamPath', 'InstallPath'):
                            try:
                                roots.append(Path(winreg.QueryValueEx(handle, name)[0]))
                            except OSError:
                                pass
                except OSError:
                    pass
        except ImportError:
            pass
        roots += [Path(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')) / 'Steam']
    else:
        roots += [Path.home() / '.steam/steam', Path.home() / '.local/share/Steam']
    libraries = []
    for root in roots:
        libraries.append(root)
        try:
            text = (root / 'steamapps/libraryfolders.vdf').read_text(encoding='utf-8', errors='replace')
        except OSError:
            continue
        libraries += [Path(m.replace('\\\\', '\\')) for m in re.findall(r'"path"\s+"([^"]+)"', text)]
    if os.name == 'nt':        # common hand-made library folders
        libraries += [Path(f'{d}:/SteamLibrary') for d in 'CDEFG']
    unique = []
    for library in libraries:
        key = str(library).lower().replace('/', '\\').rstrip('\\')
        if key not in [str(u).lower().replace('/', '\\').rstrip('\\') for u in unique]:
            unique.append(library)
    return unique


def detect():
    """Polytopia folders found in Steam libraries."""
    found = []
    for library in steam_libraries():
        candidate = library / 'steamapps/common' / GAME_FOLDER
        if is_game_dir(candidate) and candidate.resolve() not in found:
            found.append(candidate.resolve())
    return found


def game_dir():
    """(folder, how it was found). The folder may not exist when nothing was found."""
    env = os.environ.get('POLYTOPIA_DIR')
    if env and is_game_dir(env):
        return Path(env), 'the POLYTOPIA_DIR environment variable'
    folder = saved()
    if folder and is_game_dir(folder):
        return folder, 'the folder saved in polytopia.local.json'
    found = detect()
    if found:
        return found[0], 'your Steam library'
    return Path(env) if env else (folder or DEFAULT), 'the default location'


def apply():
    """Export the game folder as POLYTOPIA_DIR for this process and its children."""
    folder, _ = game_dir()
    os.environ['POLYTOPIA_DIR'] = str(folder)
    return folder
