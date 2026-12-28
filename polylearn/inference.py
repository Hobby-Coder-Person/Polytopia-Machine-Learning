"""Network inference on another machine's GPU, for games played here.

Self-play here is inference-bound: the C# engine workers take a fifth of the time,
the network the rest, and a wider network costs about 3x on this CPU. ``serve``
runs on the GPU machine and answers forward passes over TCP. ``RemoteModel``
stands in for a PolyNet in the arena: it sends the batch (planes as float16,
action features as int16) and gets the logits and values back. Sampling,
persona biases and log-probabilities stay local, so training data is
unchanged. When the server cannot be reached, it falls back to the local network.

Protocol: every message is a 4-byte length, a JSON header, then the raw array
buffers it lists. Models are sent once as their saved bytes and cached by
SHA-256; the server loads them with ``weights_only=True``.

  GPU machine:   python -m polylearn.inference --serve --host GPU_MACHINE_IP --port 5577
  Recipe key:    infer_host GPU_MACHINE_IP:5577
"""
import argparse
import hashlib
import io
import json
import socket
import struct
import sys
import threading
import time
from pathlib import Path

import numpy as np
import torch

PORT = 5577


def send(sock, header, arrays=()):
    header = dict(header, arrays=[(a.dtype.str, list(a.shape)) for a in arrays])
    head = json.dumps(header).encode()
    sock.sendall(struct.pack('<II', len(head), sum(a.nbytes for a in arrays)) + head)
    for a in arrays:
        sock.sendall(memoryview(np.ascontiguousarray(a)).cast('B'))


def _exact(sock, n):
    buf = bytearray(n)
    view, got = memoryview(buf), 0
    while got < n:
        k = sock.recv_into(view[got:])
        if not k:
            raise ConnectionError('connection closed')
        got += k
    return buf


def receive(sock):
    head_len, body_len = struct.unpack('<II', _exact(sock, 8))
    header = json.loads(_exact(sock, head_len))
    body = _exact(sock, body_len)
    arrays, offset = [], 0
    for dtype, shape in header.pop('arrays'):
        dt = np.dtype(dtype)
        n = int(np.prod(shape)) * dt.itemsize
        arrays.append(np.frombuffer(body, dt, count=int(np.prod(shape)), offset=offset).reshape(shape))
        offset += n
    return header, arrays


class RemoteModel(torch.nn.Module):
    """A PolyNet whose forward pass runs on the inference server (falls back to ``local``)."""

    def __init__(self, local, address, retry_s=60.0):
        super().__init__()
        self.local = local
        self.host, self.port = address.rsplit(':', 1) if ':' in address else (address, PORT)
        self.port = int(self.port)
        buffer = io.BytesIO()
        torch.save(dict(config=local.config, state=local.state_dict()), buffer)
        self.payload = buffer.getvalue()
        self.key = hashlib.sha256(self.payload).hexdigest()
        self.sock, self.down_until, self.retry_s = None, 0.0, retry_s
        self.stats = dict(remote=0, local=0, errors=0)
        self.lock = threading.Lock()

    @property
    def config(self):
        return self.local.config

    def parameters(self, recurse=True):
        return self.local.parameters(recurse)

    def connect(self):
        sock = socket.create_connection((self.host, self.port), timeout=10)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.settimeout(60)
        send(sock, dict(op='has', key=self.key))
        header, _ = receive(sock)
        if not header.get('has'):
            send(sock, dict(op='load', key=self.key), [np.frombuffer(self.payload, np.uint8)])
            receive(sock)
        self.sock = sock

    def forward(self, planes, scalars, features, mask):
        if time.monotonic() >= self.down_until:
            try:
                with self.lock:
                    if self.sock is None:
                        self.connect()
                    send(self.sock, dict(op='forward', key=self.key),
                         [planes.numpy().astype(np.float16), scalars.numpy().astype(np.float32),
                          features.numpy().astype(np.int16), mask.numpy().astype(np.uint8)])
                    header, (logits, value) = receive(self.sock)
                self.stats['remote'] += 1
                return torch.from_numpy(logits.copy()), torch.from_numpy(value.copy())
            except (OSError, ConnectionError, ValueError) as error:  # noqa: PERF203
                self.stats['errors'] += 1
                self.sock = None
                self.down_until = time.monotonic() + self.retry_s
                print(f'Inference server {self.host}:{self.port} unavailable ({error}); using the local network '
                      f'for {self.retry_s:.0f}s', flush=True)
        self.stats['local'] += 1
        return self.local(planes, scalars, features, mask)


def remote(model, cfg):
    """``model`` wrapped for the recipe's ``infer_host``, or unchanged when it is not set."""
    address = cfg.get('infer_host') if cfg else None
    if not address or isinstance(model, RemoteModel):
        return model
    return RemoteModel(model, address)


def ensure(address, ssh_host, log=print):
    """Start the server on ``ssh_host`` (with the code synced) when ``address`` does not answer. Returns True if up."""
    host, port = address.rsplit(':', 1) if ':' in address else (address, PORT)
    try:
        socket.create_connection((host, int(port)), timeout=3).close()
        return True
    except OSError:
        pass
    from .remote import REMOTE_DIR, ssh, sync
    try:
        sync(ssh_host)
        ssh(ssh_host, f'cd {REMOTE_DIR} && setsid -f venv/bin/python -m polylearn.inference --serve --host {host} --port {port} '
                      f'> infer.log 2>&1 < /dev/null', timeout=60)
        for _ in range(30):
            time.sleep(1)
            try:
                socket.create_connection((host, int(port)), timeout=3).close()
                log(f'Started the inference server on {ssh_host} ({address})')
                return True
            except OSError:
                continue
    except Exception as error:  # noqa: BLE001
        log(f'Could not start the inference server on {ssh_host}: {error}')
    return False


def serve(host, port):
    from .model import PolyNet
    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    models, gpu = {}, threading.Lock()

    def client(conn, addr):
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        try:
            while True:
                header, arrays = receive(conn)
                op = header['op']
                if op == 'has':
                    send(conn, dict(has=header['key'] in models))
                elif op == 'load':
                    payload = torch.load(io.BytesIO(arrays[0].tobytes()), map_location='cpu', weights_only=True)
                    net = PolyNet(**payload['config'])
                    net.load_state_dict(payload['state'])
                    with gpu:
                        models[header['key']] = net.to(device).eval()
                    while len(models) > 32:
                        models.pop(next(iter(models)))
                    send(conn, dict(ok=True))
                elif op == 'forward':
                    planes, scalars, features, mask = arrays
                    with gpu, torch.no_grad():
                        net = models[header['key']]
                        logits, value = net(torch.from_numpy(planes.astype(np.float32)).to(device),
                                            torch.from_numpy(scalars.copy()).to(device),
                                            torch.from_numpy(features.astype(np.int64)).to(device),
                                            torch.from_numpy(mask.astype(bool)).to(device))
                        out = [logits.float().cpu().numpy(), value.float().cpu().numpy()]
                    send(conn, dict(ok=True), out)
        except (ConnectionError, OSError):
            pass
        finally:
            conn.close()

    server = socket.create_server((host, port))
    print(f'Inference server on {host}:{port} ({torch.cuda.get_device_name(0) if device == "cuda" else "cpu"})', flush=True)
    while True:
        conn, addr = server.accept()
        threading.Thread(target=client, args=(conn, addr), daemon=True).start()


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--serve', action='store_true')
    ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--port', type=int, default=PORT)
    a = ap.parse_args()
    serve(a.host, a.port)
