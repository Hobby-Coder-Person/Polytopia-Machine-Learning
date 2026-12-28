"""logs/loop.lock: one compute owner at a time across this project.

The lock is a directory (atomic mkdir) holding owner.json with the owner's pid
and process creation time; a lock whose owner no longer exists is stale and is
taken over. The dashboard reads the same file to tell when compute is busy.
"""
import json
import os
import shutil
import sys
import time

from . import ROOT
from .artifact_io import atomic_json

LOCK = ROOT / 'logs/loop.lock'


sys.path.insert(0, str(ROOT / 'dashboard'))
from process_control import process_identity as identity  # noqa: E402 - pid -> creation time, or None if gone


class Lock:
    """Hold the project's compute lock for one run or job (``kind`` is shown to other owners)."""

    def __init__(self, run_id, kind):
        self.run_id, self.kind, self.held = run_id, kind, False

    def acquire(self, wait=False):
        while True:
            try:
                LOCK.mkdir(parents=True)
                atomic_json(LOCK / 'owner.json', dict(pid=os.getpid(), identity=identity(os.getpid()),
                                                     run=self.run_id, kind=self.kind, started=time.time()))
                self.held = True
                return True
            except FileExistsError:
                owner = {}
                try:
                    owner = json.loads((LOCK / 'owner.json').read_text())
                except (OSError, ValueError):
                    pass
                alive = owner.get('identity') and identity(owner.get('pid', 0)) == owner['identity']
                if not alive and owner:
                    shutil.rmtree(LOCK, ignore_errors=True)     # stale: its owner has exited
                    continue
                if not wait:
                    raise RuntimeError(f'Another training process owns logs/loop.lock ({owner.get("run", "unknown")})')
                time.sleep(2)

    def release(self):
        if self.held:
            shutil.rmtree(LOCK, ignore_errors=True)
            self.held = False


def owner():
    try:
        return json.loads((LOCK / 'owner.json').read_text())
    except (OSError, ValueError):
        return None
