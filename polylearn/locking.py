"""logs/loop.lock: one compute owner at a time across this project.

The lock is a directory (atomic mkdir) holding owner.json with the owner's pid
and process creation time; a lock whose owner no longer exists is stale and is
taken over, and so is one that has had no owner for a while (its process died
between the two steps). The dashboard reads the same file to tell when compute is busy.
"""
import json
import os
import secrets
import shutil
import sys
import time

from . import ROOT
from .artifact_io import atomic_json

LOCK = ROOT / 'logs/loop.lock'
OWNERLESS = 30          # seconds a lock without a readable owner.json is respected


sys.path.insert(0, str(ROOT / 'dashboard'))
from process_control import process_identity as identity  # noqa: E402 - pid -> creation time, or None if gone


def owner():
    try:
        return json.loads((LOCK / 'owner.json').read_text())
    except (OSError, ValueError):
        return None


def take_away(seen):
    """Remove the stale lock whose owner was ``seen``. The rename lets only one process win, and a lock that
    turned out to be a newer one is put back."""
    aside = LOCK.with_name(f'loop.stale.{os.getpid()}.{secrets.token_hex(4)}')
    try:
        os.rename(LOCK, aside)
    except OSError:
        return
    try:
        found = json.loads((aside / 'owner.json').read_text())
    except (OSError, ValueError):
        found = None
    if found != seen:
        try:
            os.rename(aside, LOCK)
            return
        except OSError:
            pass
    shutil.rmtree(aside, ignore_errors=True)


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
                held = owner()
                if held:
                    stale = not held.get('identity') or identity(held.get('pid', 0)) != held['identity']
                else:
                    try:
                        stale = time.time() - LOCK.stat().st_mtime > OWNERLESS
                    except OSError:
                        continue                                # released in the meantime
                if stale:
                    take_away(held)
                    if not LOCK.exists():
                        continue
                if not wait:
                    raise RuntimeError(f'Another training process owns logs/loop.lock ({(held or {}).get("run", "unknown")})')
                time.sleep(2)

    def release(self):
        if self.held:
            shutil.rmtree(LOCK, ignore_errors=True)
            self.held = False
