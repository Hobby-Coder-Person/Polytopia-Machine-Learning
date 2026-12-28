"""Fingerprint of the dashboard's own code, so the launcher can tell when a
running service predates the files on disk and must be restarted."""
import hashlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
API_VERSION = 1


def fingerprint():
    digest = hashlib.sha256()
    files = sorted([*HERE.glob('*.py'), *(HERE / 'web').glob('*.*')], key=lambda p: p.as_posix())
    for path in files:
        if path.name.startswith('test_'):
            continue
        digest.update(path.relative_to(HERE).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()[:16]
