"""Throughput of VecPolytopiaEnv with a uniform-random legal policy, including IPC and batching.

    python tools/benchmark_vec_env.py --envs 64 --workers 16 --size 11 --seconds 20 [--async] [--selfplay] [--raw]

Reports aggregate agent steps/s. No neural-network inference is included.
"""
import argparse
import json
from pathlib import Path
import sys
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from polysharp.vec_env import AsyncVecPolytopiaEnv, VecPolytopiaEnv  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--envs", type=int, default=16)
    parser.add_argument("--workers", type=int, default=None)
    parser.add_argument("--size", type=int, default=11)
    parser.add_argument("--players", type=int, default=2)
    parser.add_argument("--max-turns", type=int, default=30)
    parser.add_argument("--seconds", type=float, default=20)
    parser.add_argument("--selfplay", action="store_true")
    parser.add_argument("--raw", action="store_true", help="engine's unfiltered legal list")
    parser.add_argument("--async", dest="asynchronous", action="store_true", help="AsyncVecPolytopiaEnv send/recv")
    parser.add_argument("--batch", type=int, default=None, help="async recv batch size (default envs/2)")
    parser.add_argument("--report")
    args = parser.parse_args()
    tribes = [4, 5, 2, 3, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17][:args.players]
    settings = dict(size=args.size, tribes=tribes, max_turns=args.max_turns, explored_actions_only=not args.raw)
    if args.selfplay:
        settings.update(agents=list(range(1, args.players + 1)), human_players=args.players)
    rng = np.random.default_rng(0)
    started = time.perf_counter()
    kind = AsyncVecPolytopiaEnv if args.asynchronous else VecPolytopiaEnv
    extra = dict(batch_size=args.batch) if args.asynchronous else {}
    with kind(args.envs, args.workers, seed=70000, **extra, **settings) as env:
        startup = time.perf_counter() - started
        if args.asynchronous:
            env.async_reset()
            obs, _, _, _, _, ids = env.recv()
        else:
            obs, _ = env.reset()
        steps = episodes = 0
        started = time.perf_counter()
        while time.perf_counter() - started < args.seconds:
            counts = obs["action_mask"].sum(axis=1)
            actions = (rng.random(len(counts)) * counts).astype(np.int64)
            if args.asynchronous:
                env.send(actions, ids)
                obs, rewards, terminated, truncated, infos, ids = env.recv()
            else:
                obs, rewards, terminated, truncated, infos = env.step(actions)
            steps += len(actions)
            episodes += int((terminated | truncated).sum())
        elapsed = time.perf_counter() - started
        workers = len(env.workers)
    report = dict(mode="async" if args.asynchronous else "sync", envs=args.envs, workers=workers, settings=settings, self_play=args.selfplay, startup_seconds=round(startup, 3),
                  agent_steps=steps, episodes=episodes, seconds=round(elapsed, 3), agent_steps_per_second=round(steps / elapsed, 1),
                  scope="Uniform-random legal policy; includes original opponent AI (unless self-play), legal enumeration, "
                        "observations, binary IPC and NumPy batching. No inference.")
    print(json.dumps(report))
    if args.report:
        Path(args.report).write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
