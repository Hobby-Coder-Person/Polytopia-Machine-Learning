"""Data-parallel gradients on one CPU: many single-threaded processes instead of many threads.

On this project's 14-core laptop a PolyNet training step runs no faster on 20 threads than on 4 (about
1,050 decisions/s); 14 processes of one thread reach 2,400. ``Trainers`` keeps the rollout in shared
memory. For each minibatch the processes pull small parts of it from a counter (fast cores take more), sum the gradients of ``ppo.minibatch_loss`` and hand them back; the caller clips, steps its
optimiser and owns the weights, so everything but the arithmetic's order is as in one process.
"""
import multiprocessing as mp
from multiprocessing import shared_memory
import traceback

import numpy as np
import torch

from .encoding import Picked

PARTS = 4                 # parts of a minibatch per process, of at least SMALLEST decisions
SMALLEST = 16
TIMEOUT = 600.0           # seconds a gradient may take before the pool is declared dead


def short_of_memory(error):
    """Did this failure (also one reported by another process) come from too little memory?"""
    if isinstance(error, MemoryError) or getattr(error, 'winerror', None) in (8, 14, 1450, 1455):
        return True
    text = str(error)
    return any(sign in text for sign in ('MemoryError', 'WinError 8]', 'WinError 14]', 'WinError 1450]', 'WinError 1455]',
                                         'not enough memory', 'Cannot allocate memory'))


class Shared:
    """A dict of arrays in one shared-memory block."""

    def __init__(self, arrays=None, layout=None):
        self.owner = arrays is not None
        if self.owner:
            arrays = {k: v if isinstance(v, Picked) else np.asarray(v) for k, v in arrays.items()}
            offset, items = 0, {}
            for k, v in arrays.items():
                items[k] = (v.dtype.str, v.shape, offset)
                offset += -(-v.nbytes // 64) * 64
            self.memory = shared_memory.SharedMemory(create=True, size=max(64, offset))
            layout = (self.memory.name, items)
        else:
            self.memory = shared_memory.SharedMemory(name=layout[0])
        self.layout = layout
        self.arrays = {k: np.ndarray(shape, np.dtype(dtype), self.memory.buf, offset)
                       for k, (dtype, shape, offset) in layout[1].items()}
        if self.owner:
            for k, v in arrays.items():
                if isinstance(v, Picked):
                    v.write(self.arrays[k])
                else:
                    self.arrays[k][...] = v

    def close(self):
        self.arrays = {}
        try:
            self.memory.close()
        except BufferError:             # a view is still alive somewhere; the block goes with the process
            pass
        if self.owner:
            self.memory.unlink()


def _worker(k, layout, cfg, use_aux, start, finish, counter, failed):
    from .fleet import unpack
    from . import ppo
    torch.set_num_threads(1)
    try:
        shared = Shared(layout=layout)
        x = shared.arrays
        data = {name[2:]: v for name, v in x.items() if name.startswith('d:')}
        aux = {name[2:]: v for name, v in x.items() if name.startswith('a:')} if use_aux else None
        model = unpack(x['model'].tobytes())
        teacher = unpack(x['teacher'].tobytes()) if len(x['teacher']) else None
        model.train()
        params = list(model.parameters())
        weights = torch.from_numpy(x['weights'])
    except Exception:  # noqa: BLE001
        failed.put(traceback.format_exc())
        start.abort(); finish.abort()
        return
    while True:
        try:
            start.wait()
        except Exception:  # noqa: BLE001 - the pool was closed
            return
        n, picked, size = (int(v) for v in x['task'])
        if n < 0:
            return
        try:
            offset = 0
            with torch.no_grad():               # not p.data: the compiled kernel must see that the weights changed
                for p in params:
                    p.copy_(weights[offset:offset + p.numel()].view(p.shape))
                    p.grad = None
                    offset += p.numel()
            sums = np.zeros(len(ppo.STATS))
            while True:
                with counter.get_lock():
                    lo = counter.value
                    counter.value = lo + size
                if lo >= n:
                    break
                rows = slice(lo, min(lo + size, n))
                loss, part = ppo.minibatch_loss(model, data, x['index'][rows], x['advantage'][rows].copy(), x['ret'], cfg, (n, picked),
                                                aux, teacher)
                loss.backward()
                sums += part
            offset, row = 0, x['gradients'][k]
            for p in params:
                row[offset:offset + p.numel()] = 0.0 if p.grad is None else p.grad.reshape(-1).numpy()
                offset += p.numel()
            x['sums'][k] = sums
            finish.wait()
        except Exception:  # noqa: BLE001
            failed.put(traceback.format_exc())
            finish.abort()
            return


class Trainers:
    def __init__(self, processes, model, data, ret, cfg, minibatch, aux=None, teacher=None):
        from .fleet import pack
        from .ppo import STATS
        ctx = mp.get_context('spawn')
        self.params = list(model.parameters())
        size = sum(p.numel() for p in self.params)
        use_aux = aux is not None and cfg['aux_coef'] > 0 and hasattr(model, 'aux_tiles')
        arrays = {'d:' + k: v for k, v in data.items()}
        if use_aux:
            arrays.update({'a:' + k: v for k, v in aux.items()})
        arrays.update(ret=ret.astype(np.float32), weights=np.zeros(size, np.float32), gradients=np.zeros((processes, size), np.float32),
                      sums=np.zeros((processes, len(STATS))), task=np.zeros(3, np.int64), index=np.zeros(minibatch, np.int64),
                      advantage=np.zeros(minibatch, np.float32))
        # The networks go through shared memory too: a start() that pickles a megabyte waits until the new process
        # has imported torch to read it, so that the processes start one after the other.
        teaches = teacher is not None and cfg['teacher_coef'] > 0
        arrays.update(model=np.frombuffer(pack(model), np.uint8), teacher=np.frombuffer(pack(teacher) if teaches else b'', np.uint8))
        self.shared = Shared(arrays)
        self.start, self.finish = ctx.Barrier(processes + 1), ctx.Barrier(processes + 1)
        self.counter, self.failed = ctx.Value('q', 0), ctx.SimpleQueue()
        self.processes = [ctx.Process(target=_worker, daemon=True, args=(k, self.shared.layout, cfg, use_aux,
                                                                         self.start, self.finish, self.counter, self.failed))
                          for k in range(processes)]
        for p in self.processes:
            p.start()

    def _wait(self, barrier):
        try:
            barrier.wait(TIMEOUT)
        except Exception as error:  # noqa: BLE001 - a broken barrier: say why
            why = self.failed.get() if not self.failed.empty() else f'exit codes {[p.exitcode for p in self.processes]}'
            raise RuntimeError(f'A training process failed:\n{why}') from error

    def gradient(self, index, advantage, picked):
        """Leave the minibatch's gradient in the model's ``.grad``; returns its ppo.STATS."""
        x, n = self.shared.arrays, len(index)
        x['index'][:n], x['advantage'][:n] = index, advantage
        x['task'][:] = n, picked, max(SMALLEST, -(-n // (PARTS * len(self.processes))))
        offset = 0
        for p in self.params:
            x['weights'][offset:offset + p.numel()] = p.detach().reshape(-1).numpy()
            offset += p.numel()
        self.counter.value = 0
        self._wait(self.start)
        self._wait(self.finish)
        total, offset = torch.from_numpy(x['gradients'].sum(0)), 0
        for p in self.params:
            p.grad = total[offset:offset + p.numel()].view(p.shape).clone()
            offset += p.numel()
        sums = x['sums'].sum(0)
        if not torch.isfinite(total).all():
            sums[0] = np.nan
        return sums

    def close(self):
        if self.shared is None:
            return
        self.shared.arrays['task'][0] = -1
        try:
            self.start.wait(30)
        except Exception:  # noqa: BLE001
            self.start.abort(); self.finish.abort()
        for p in self.processes:
            p.join(timeout=10)
            if p.is_alive():
                p.terminate()
        self.shared.close()
        self.shared = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
