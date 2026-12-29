"""Many small arenas side by side: the whole CPU plays, not one Python process.

``Arena`` evaluates every decision in one Python process. Its batches average about a dozen
decisions, where extra inference threads hardly help, so most of a many-core CPU stays idle.
``Fleet`` starts ``processes`` players, each an ``Arena`` with one engine worker and one inference
thread, and offers the same ``play`` method, so it replaces an Arena anywhere (self-play, matches,
bot games, tools/range_eval.py). The network, the rules and what is recorded are the same code.

Work is shared by pulling: all players draw the next game from one counter, longest games first, so
nobody waits for a player that was dealt the long ones. Finished rollouts come back over a pipe in
pieces and join the caller's ``Rollout`` (``Rollout.absorb``). Models travel as their weights, once
per change. A player that dies fails the call with its traceback rather than losing games silently.

Not for a model served by another machine (``infer_host``): ``loop.open_arena`` keeps the Arena then.
"""
import io
import multiprocessing as mp
import pickle
import time
import traceback

import numpy as np
import torch

from .arena import Arena, Policy

CHUNK = 64 << 20           # largest single pipe message, bytes


def cost(game):
    """Rough length of a game, for ordering: turns x players x board side."""
    return game.turns * max(2, len(game.tribes)) * (game.size or 11)


def send_arrays(conn, data):
    """A dict of arrays as a header, then each array's bytes in pieces."""
    data = {k: np.ascontiguousarray(v) for k, v in data.items()}
    conn.send({k: (v.dtype.str, v.shape) for k, v in data.items()})
    for v in data.values():
        raw = memoryview(v.reshape(-1).view(np.uint8)) if v.size else b''
        for start in range(0, len(raw), CHUNK):
            conn.send_bytes(raw[start:start + CHUNK])


def receive_arrays(conn):
    out = {}
    for name, (dtype, shape) in conn.recv().items():
        array = np.empty(shape, np.dtype(dtype))
        raw = memoryview(array.reshape(-1).view(np.uint8)) if array.size else b''
        got = 0
        while got < len(raw):
            got += conn.recv_bytes_into(raw[got:])
        out[name] = array
    return out


def pack(model):
    """A network as bytes: its config and weights."""
    buffer = io.BytesIO()
    torch.save(dict(config=model.config, state=model.state_dict()), buffer)
    return buffer.getvalue()


def unpack(blob):
    from .model import build
    payload = torch.load(io.BytesIO(blob), map_location='cpu', weights_only=True)
    model = build(payload['config'])
    model.load_state_dict(payload['state'])
    return model.channels_last().eval()


def _player(conn, counter, stop, played, steps, envs, size, seed, threads):
    """A player process: one arena, serving ``play`` requests until told to close."""
    from .encoding import Rollout
    torch.set_num_threads(threads)
    models = {}
    try:
        arena = Arena(workers=1, envs_per_worker=envs, size=size, seed=seed)
    except Exception:  # noqa: BLE001 - reported to the caller
        conn.send(('error', traceback.format_exc()))
        return
    conn.send(('ready', arena.kinds))
    with arena:
        while True:
            try:
                task = conn.recv()
            except EOFError:                       # the caller is gone
                return
            if task is None:
                return
            try:
                games, specs, blobs, record = task
                models = {k: models[k] if blob is None else unpack(blob) for k, blob in blobs.items()}
                policies = {name: Policy(models[key], temperature, name, kinds)
                            for name, (key, temperature, kinds) in specs.items()}

                def take():
                    if stop.value:
                        return None
                    with counter.get_lock():
                        k = counter.value
                        counter.value = k + 1
                    return games[k] if k < len(games) else None

                seen = [0, 0]

                def progress(done, total, n):
                    if not mp.parent_process().is_alive():       # a killed run must not leave players behind
                        raise SystemExit(1)
                    with played.get_lock():
                        played.value += done - seen[0]
                        steps.value += n - seen[1]
                    seen[:] = [done, n]

                rollout = Rollout() if record else None
                arena.timings.update(env=0.0, inference=0.0)
                results = arena.play(games, policies, rollout=rollout, progress=progress, take=take)
                conn.send(('done', results, dict(arena.timings), dict(arena.strategy_choices), len(rollout) if record else 0))
                arena.strategy_choices.clear()
                if record and len(rollout):
                    send_arrays(conn, rollout.finish())
                rollout = None                                   # not kept until the next request: training needs the memory
            except Exception:  # noqa: BLE001 - reported to the caller, which closes the fleet
                conn.send(('error', traceback.format_exc()))
                return


class Fleet:
    """``processes`` single-threaded arenas behind the Arena interface."""

    def __init__(self, processes=8, envs=12, size=11, seed=0, threads=1):
        ctx = mp.get_context('spawn')
        self.size, self.processes = int(size), int(processes)
        self.counter, self.stop = ctx.Value('q', 0), ctx.Value('b', 0)
        self.played, self.steps = ctx.Value('q', 0), ctx.Value('q', 0, lock=False)
        self.timings = dict(env=0.0, inference=0.0)      # summed over players
        self.strategy_choices = {}
        self.sent = {}                                   # id(model) -> digest of the weights the players hold
        self.players = []
        for k in range(self.processes):
            here, there = ctx.Pipe()
            process = ctx.Process(target=_player, daemon=True,
                                  args=(there, self.counter, self.stop, self.played, self.steps, envs, size, seed + 7919 * k, threads))
            process.start()
            there.close()
            self.players.append((process, here))
        try:
            self.kinds = [self._answer(k)[1] for k in range(self.processes)][0]
        except BaseException:
            self.close()
            raise

    def _answer(self, k):
        try:
            answer = self.players[k][1].recv()
        except (EOFError, ConnectionError) as error:
            raise RuntimeError(f'Player {k} exited ({self.players[k][0].exitcode})') from error
        if answer[0] == 'error':
            raise RuntimeError(f'Player {k} failed:\n{answer[1]}')
        return answer

    def play(self, games, policies, rollout=None, progress=None, should_stop=None):
        """As ``Arena.play``; recorded decisions join ``rollout`` in no particular game order."""
        import hashlib
        models, specs = {}, {}
        for name, policy in policies.items():
            key = f'm{id(policy.model)}'
            models[key] = policy.model
            specs[name] = (key, policy.temperature, policy.explore_kinds)
        blobs, digests = {}, {}
        for key, model in models.items():
            blob = pack(model)
            digests[key] = hashlib.sha256(blob).hexdigest()
            blobs[key] = None if self.sent.get(key) == digests[key] else blob
        self.sent = digests
        self.counter.value = self.stop.value = self.played.value = self.steps.value = 0
        order = sorted(games, key=cost, reverse=True)
        task = pickle.dumps((order, specs, blobs, rollout is not None))
        for _, conn in self.players:
            conn.send_bytes(task)
        results, waiting, last = [], dict(enumerate(conn for _, conn in self.players)), 0.0
        by_conn = {conn: k for k, conn in waiting.items()}
        while waiting:
            for conn in mp.connection.wait(list(waiting.values()), timeout=0.5):
                k = by_conn[conn]
                _, part, timings, choices, decisions = self._answer(k)
                results += part
                for name in self.timings:
                    self.timings[name] += timings[name]
                for name, n in choices.items():
                    self.strategy_choices[name] = self.strategy_choices.get(name, 0) + n
                if decisions:
                    rollout.absorb(receive_arrays(conn))
                del waiting[k]
            if should_stop and should_stop():
                self.stop.value = 1
            if progress and time.monotonic() - last > 1.0:
                last = time.monotonic()
                progress(self.played.value, len(games), self.steps.value)
        if progress:
            progress(len(results), len(games), self.steps.value)
        by_index = {r.index: r for r in results}
        return [by_index[g.index] for g in games if g.index in by_index]

    def close(self):
        for process, conn in self.players:
            try:
                conn.send(None)
            except (OSError, ValueError):
                pass
        for process, conn in self.players:
            process.join(timeout=30)
            if process.is_alive():
                process.terminate()
            conn.close()
        self.players = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
