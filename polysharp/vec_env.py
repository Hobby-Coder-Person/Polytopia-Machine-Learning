"""Parallel rollout collection over several C# worker processes.

Each worker process owns one IL2CPP runtime and steps its environments
sequentially; workers run concurrently.

``VecPolytopiaEnv`` is synchronous: one ``step`` sends every worker its batch
before reading any reply, so the slowest environment bounds each step. An
agent's end of turn runs a whole opponent AI turn, so step times vary a lot.

``AsyncVecPolytopiaEnv`` (EnvPool-style ``send``/``recv``) returns whichever
environments are ready first and keeps every worker busy. Prefer it for
collection with AI opponents.

Both auto-reset finished episodes inside the same exchange (SB3-style): the
returned observation starts the next episode and ``infos[i]`` holds
``final_observation`` and ``final_info`` for the one that ended. Rewards,
``terminated``, ``truncated`` and ``infos[i]["rewards"]`` describe the step taken.
"""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import os
import queue
import threading

import numpy as np

from .client import FEATURE_WIDTH, Worker


def _start_workers(count, dll):
    with ThreadPoolExecutor(count) as pool:
        return list(pool.map(lambda _: Worker(dll), range(count)))


def _default_workers(num_envs, num_workers):
    return min(num_envs, num_workers or max(1, (os.cpu_count() or 2) - 1))


def batch_observations(results, max_actions=None):
    """Stack decoded results into ``planes``, ``scalars``, padded ``action_features`` and ``action_mask``."""
    features = [r["action_features"] for r in results]
    counts = [len(f) for f in features]
    width = max_actions or max(max(counts), 1)
    if max(counts) > width:
        raise ValueError(f"A legal list has {max(counts)} actions; raise max_actions above {width}")
    padded = np.full((len(results), width, FEATURE_WIDTH), -1, dtype=np.int32)
    mask = np.zeros((len(results), width), dtype=bool)
    for i, (f, count) in enumerate(zip(features, counts)):
        padded[i, :count] = f
        mask[i, :count] = True
    observations = [r["observation"] for r in results]
    return {
        "planes": np.stack([o["planes"] for o in observations]),
        "scalars": np.stack([o["scalars"] for o in observations]),
        "action_features": padded,
        "action_mask": mask,
    }


def _info(result):
    return {k: v for k, v in result.items() if k != "observation"}


def _split_step(result):
    """(result to observe next, step outcome, info) for a step reply, unwrapping auto-reset."""
    info = {}
    if "final" in result:
        final, result = result["final"], result["reset"]
        info["final_observation"] = final["observation"]
        info["final_info"] = _info(final)
        step = final
    else:
        step = result
    info.update(_info(result))
    info["rewards"] = step["rewards"]
    return result, step, info


class _Seeds:
    def __init__(self, first):
        self.next = first
        self.lock = threading.Lock()

    def __call__(self):
        with self.lock:
            self.next += 1
            return self.next - 1


class VecPolytopiaEnv:
    """``num_envs`` episodes of one configuration spread over ``num_workers`` processes.

    Observations are batched NumPy arrays: ``planes`` (N, C, H, W), ``scalars``
    (N, 5), ``action_features`` (N, A, 7) padded with -1 and ``action_mask``
    (N, A) bool. ``A`` is ``max_actions`` when given, otherwise the largest
    legal list in the batch. Settings are passed to every reset (see
    ``PolytopiaEnv``); seeds are ``seed``, ``seed + 1``, ... in reset order.
    Per-step ``action_names`` are omitted unless ``action_names=True``; the
    kind id in ``action_features[..., 0]`` indexes ``workers[0].metadata["action_kinds"]``.
    Several environments per worker smooth out uneven step times.
    """

    def __init__(self, num_envs, num_workers=None, *, seed=0, max_actions=None, dll=None, **settings):
        if num_envs < 1:
            raise ValueError("num_envs must be positive")
        num_workers = _default_workers(num_envs, num_workers)
        self.workers = _start_workers(num_workers, dll)
        self.num_envs = num_envs
        self.max_actions = max_actions
        self.settings = dict(dict(action_names=False), **settings)
        self.seeds = _Seeds(seed)
        # Environment i lives on worker i % W.
        self.slots = [[i for i in range(num_envs) if i % num_workers == w] for w in range(num_workers)]
        self.last = [None] * num_envs

    def _exchange(self, requests):
        """``requests[w]`` is a list of (env index, request); returns {env index: result}."""
        active = [(w, items) for w, items in enumerate(requests) if items]
        for w, items in active:
            self.workers[w].send(op="batch", requests=[r for _, r in items])
        results = {}
        for w, items in active:
            for (i, _), result in zip(items, self.workers[w].receive()):
                results[i] = result
        return results

    def reset(self, seeds=None):
        seeds = list(seeds) if seeds is not None else [self.seeds() for _ in range(self.num_envs)]
        requests = [[(i, dict(self.settings, op="reset", env=i, seed=int(seeds[i]))) for i in slot] for slot in self.slots]
        results = self._exchange(requests)
        self.last = [results[i] for i in range(self.num_envs)]
        return batch_observations(self.last, self.max_actions), [_info(r) for r in self.last]

    def step(self, actions):
        actions = np.asarray(actions).reshape(-1)
        if len(actions) != self.num_envs:
            raise ValueError("One action per environment is required")
        requests = [[(i, dict(op="step", env=i, action=int(actions[i]), reset_seed=self.seeds())) for i in slot] for slot in self.slots]
        results = self._exchange(requests)
        rewards = np.zeros(self.num_envs, dtype=np.float32)
        terminated = np.zeros(self.num_envs, dtype=bool)
        truncated = np.zeros(self.num_envs, dtype=bool)
        infos = []
        for i in range(self.num_envs):
            self.last[i], step, info = _split_step(results[i])
            rewards[i], terminated[i], truncated[i] = step["reward"], step["terminated"], step["truncated"]
            infos.append(info)
        return batch_observations(self.last, self.max_actions), rewards, terminated, truncated, infos

    def timings(self):
        """Per-environment cumulative C# stage times (opponent AI, execute, legal, observe)."""
        requests = [[(i, dict(op="timings", env=i)) for i in slot] for slot in self.slots]
        results = self._exchange(requests)
        return [results[i] for i in range(self.num_envs)]

    def close(self):
        for worker in self.workers:
            worker.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class AsyncVecPolytopiaEnv:
    """EnvPool-style asynchronous collection.

    ``async_reset()`` starts every environment; ``recv()`` blocks until
    ``batch_size`` environments have a result and returns
    ``(obs, rewards, terminated, truncated, infos, env_ids)``; ``send(actions,
    env_ids)`` steps exactly those environments. Requests to a worker are
    pipelined, and one reader thread per worker delivers replies as they
    arrive. With ``num_envs`` about twice ``batch_size``, policy inference on
    one batch overlaps simulation of the other. Track trajectories by env id.
    """

    def __init__(self, num_envs, num_workers=None, *, batch_size=None, seed=0, max_actions=None, dll=None, **settings):
        if num_envs < 1:
            raise ValueError("num_envs must be positive")
        num_workers = _default_workers(num_envs, num_workers)
        self.workers = _start_workers(num_workers, dll)
        self.num_envs = num_envs
        self.batch_size = batch_size or max(1, num_envs // 2)
        if self.batch_size > num_envs:
            raise ValueError("batch_size cannot exceed num_envs")
        self.max_actions = max_actions
        self.settings = dict(dict(action_names=False), **settings)
        self.seeds = _Seeds(seed)
        self.owner = [i % num_workers for i in range(num_envs)]
        self.pending = [deque() for _ in self.workers]
        self.locks = [threading.Lock() for _ in self.workers]
        self.ready = queue.Queue()
        self.in_flight = 0
        self.closed = False
        self.threads = [threading.Thread(target=self._read, args=(w,), daemon=True) for w in range(num_workers)]
        for thread in self.threads:
            thread.start()

    def _read(self, w):
        worker = self.workers[w]
        while True:
            try:
                result = worker.receive()
            except Exception as error:  # noqa: BLE001 - delivered to recv()
                if self.closed:
                    return
                with self.locks[w]:
                    env_id = self.pending[w].popleft() if self.pending[w] else None
                self.ready.put((env_id, error))
                if isinstance(error, RuntimeError):
                    return
                continue
            with self.locks[w]:
                env_id = self.pending[w].popleft()
            self.ready.put((env_id, result))

    def _send(self, env_id, request):
        w = self.owner[env_id]
        with self.locks[w]:
            self.pending[w].append(env_id)
        self.in_flight += 1
        self.workers[w].send(**request)

    def async_reset(self, seeds=None):
        seeds = list(seeds) if seeds is not None else [self.seeds() for _ in range(self.num_envs)]
        for i in range(self.num_envs):
            self._send(i, dict(self.settings, op="reset", env=i, seed=int(seeds[i])))

    def send(self, actions, env_ids):
        for action, env_id in zip(np.asarray(actions).reshape(-1), np.asarray(env_ids).reshape(-1)):
            self._send(int(env_id), dict(op="step", env=int(env_id), action=int(action), reset_seed=self.seeds()))

    def recv(self, batch_size=None):
        size = min(batch_size or self.batch_size, self.in_flight)
        if size < 1:
            raise RuntimeError("No requests in flight; call async_reset() or send() first")
        env_ids, results = [], []
        while len(results) < size:
            env_id, result = self.ready.get()
            self.in_flight -= 1
            if isinstance(result, Exception):
                raise result
            env_ids.append(env_id)
            results.append(result)
        rewards = np.zeros(size, dtype=np.float32)
        terminated = np.zeros(size, dtype=bool)
        truncated = np.zeros(size, dtype=bool)
        observed, infos = [], []
        for k, result in enumerate(results):
            current, step, info = _split_step(result)
            rewards[k], terminated[k], truncated[k] = step["reward"], step["terminated"], step["truncated"]
            observed.append(current)
            infos.append(info)
        obs = batch_observations(observed, self.max_actions)
        return obs, rewards, terminated, truncated, infos, np.asarray(env_ids, dtype=np.int64)

    def close(self):
        self.closed = True
        for worker in self.workers:
            worker.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
