"""Fingerprint of the code the dashboard runs on (its own and the packages it
imports), so the launcher can tell when a running service predates the files on
disk and must be restarted."""
import hashlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
API_VERSION = 2


def fingerprint():
    digest = hashlib.sha256()
    files = sorted([*HERE.glob('*.py'), *(HERE / 'web').glob('*.*'),
                    *(HERE.parent / 'polylearn').glob('*.py'), *(HERE.parent / 'polysharp').glob('*.py')], key=lambda p: p.as_posix())
    for path in files:
        if path.name.startswith('test_'):
            continue
        digest.update(path.relative_to(HERE.parent).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()[:16]
