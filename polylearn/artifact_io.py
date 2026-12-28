"""Publish complete artifacts with a same-directory atomic replacement."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import tempfile
import time


def replace(temp, path, seconds=15.0):
    """os.replace that waits out transient Windows sharing violations.

    On Windows, replacing a file fails with PermissionError while any other
    process (a dashboard poll, an editor, an antivirus scan) has it open without
    FILE_SHARE_DELETE. Such readers hold the file for milliseconds; a long run
    must not die because one landed at the wrong moment."""
    deadline = time.monotonic() + seconds
    delay = .01
    while True:
        try:
            os.replace(temp, path)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(delay)
            delay = min(delay * 2, .25)


def unlink(path, seconds=15.0, missing_ok=True):
    """Path.unlink that waits out transient Windows sharing violations (a reader
    without FILE_SHARE_DELETE holds the file for milliseconds)."""
    deadline = time.monotonic() + seconds
    delay = .01
    while True:
        try:
            Path(path).unlink(missing_ok=missing_ok)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(delay)
            delay = min(delay * 2, .25)


@contextmanager
def atomic_binary_writer(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as out:
            yield out
            out.flush()
            os.fsync(out.fileno())
        replace(temp, path)
    finally:
        # A killed process may leave a temp file; it cannot truncate the published
        # destination. Never infer that such a temp file is a valid checkpoint.
        if os.path.exists(temp):
            os.unlink(temp)


def atomic_json(path, value):
    data = json.dumps(value, indent=2, allow_nan=False).encode('utf-8')
    with atomic_binary_writer(path) as out:
        out.write(data)
