"""Open an existing Polytopia Studio, or start its hidden local service.

Ports 8780-8789. Training runs live in their own
processes, so replacing an outdated service never interrupts them.
"""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'dashboard'))
sys.path.insert(0, str(ROOT))
import version  # noqa: E402
from polylearn.artifact_io import atomic_json  # noqa: E402

STATE = ROOT / 'logs/dashboard/service.json'
PORTS = range(8780, 8790)
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # never through a system proxy


class PortInUse(RuntimeError):
    pass


def read(port, path):
    with HTTP.open(f'http://127.0.0.1:{port}' + path, timeout=3) as response:
        return json.load(response)


def running(port):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            probe.bind(('127.0.0.1', port))
        return False
    except OSError:
        pass
    try:
        health = read(port, '/api/health')
    except (OSError, ValueError) as error:
        raise PortInUse(f'Port {port} is occupied by something else.') from error
    if not isinstance(health, dict) or health.get('app') != 'polytopia-studio' or \
            Path(str(health.get('root'))).resolve() != ROOT:
        raise PortInUse(f'Port {port} belongs to a different service or project.')
    return True


def choose_port(explicit=None):
    if explicit is not None:
        return explicit, running(explicit)
    available = []
    try:
        saved = json.loads(STATE.read_text())
        if saved.get('root') == str(ROOT) and saved.get('port') in PORTS:
            if running(saved['port']):
                return saved['port'], True
            available.append(saved['port'])
    except (OSError, ValueError, KeyError, PortInUse):
        pass
    for port in PORTS:
        try:
            if running(port):
                return port, True
            available.append(port)
        except PortInUse:
            continue
    if not available:
        raise RuntimeError('Ports 8780–8789 are occupied. Choose another --port.')
    return available[0], False


def stop(port):
    token = read(port, '/api/bootstrap')['token']
    request = urllib.request.Request(f'http://127.0.0.1:{port}/api/shutdown', data=b'{}',
                                     headers={'Content-Type': 'application/json', 'X-CSRF-Token': token})
    try:
        with HTTP.open(request, timeout=20) as response:
            print(response.read().decode())
    except urllib.error.HTTPError as error:
        raise RuntimeError(error.read().decode()) from error
    for _ in range(40):
        try:
            if not running(port):
                return
        except PortInUse:
            pass
        time.sleep(.25)
    raise RuntimeError('Service did not stop.')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--port', type=int)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument('--stop', action='store_true')
    mode.add_argument('--restart', action='store_true')
    ap.add_argument('--no-browser', action='store_true')
    a = ap.parse_args()
    port, active = choose_port(a.port)
    base = f'http://127.0.0.1:{port}'
    outdated = active and read(port, '/api/health').get('code') != version.fingerprint()
    if active and (a.stop or a.restart or outdated):
        if outdated and not (a.stop or a.restart):
            print('Restarting the dashboard service to load updated code. Training runs keep going.')
        try:
            stop(port)
            active = False
        except RuntimeError as error:
            if a.stop or a.restart:
                raise
            print(f'Keeping the running service for now: {error}')   # e.g. it owns a running job
        if a.stop:
            return
    elif a.stop:
        print('Polytopia Studio is not running.')
        return
    if not active:
        logdir = ROOT / 'logs/dashboard'
        logdir.mkdir(parents=True, exist_ok=True)
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP if os.name == 'nt' else 0
        with (logdir / f'server_{port}.log').open('a', encoding='utf-8') as log:
            process = subprocess.Popen([sys.executable, '-u', str(ROOT / 'dashboard/server.py'), '--port', str(port)],
                                       cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, creationflags=flags)
        for _ in range(60):
            try:
                if running(port):
                    break
            except PortInUse:
                pass
            if process.poll() is not None:
                tail = (logdir / f'server_{port}.log').read_text(encoding='utf-8', errors='replace').splitlines()[-12:]
                raise RuntimeError('The studio service failed to start:\n  ' + '\n  '.join(tail) +
                                   f'\nFull log: {logdir / f"server_{port}.log"}')
            time.sleep(.25)
        else:
            raise RuntimeError('Service did not become ready. Check the server log.')
    atomic_json(STATE, dict(root=str(ROOT), port=port, url=base))
    if not a.no_browser:
        webbrowser.open(base)
    print('Polytopia Studio: ' + base)
    if not a.no_browser:
        print('Opened in your browser. New here? Follow the steps on the Home page. Training keeps running if you close the tab.')


if __name__ == '__main__':
    main()
