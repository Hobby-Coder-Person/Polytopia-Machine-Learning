"""Random-policy rollouts through the Gym-style env."""
import sys, os, time, random
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
from polysharp.client import PolytopiaEnv

env = PolytopiaEnv(tribes=[4,5], size=11, mode=1, max_turns=30)
t0 = time.time(); steps = 0; rets = []
for ep in range(5):
    obs, info = env.reset(seed=100 + ep)
    R = 0.0; n = 0
    while not (info["terminated"] or info["truncated"]):
        a = random.randrange(len(info["action_names"]))
        obs, r, term, trunc, info = env.step(a)
        R += r; n += 1; steps += 1
        if term or trunc or n > 3000:
            break
    rets.append(R)
    print("ep%d: %3d agent-steps, turn=%d, return=%+.2f, scores=%s"
          % (ep, n, info["turn"], R, info["scores"]))
dt = time.time() - t0
print("\nobs planes: %s  shape=%s dtype=%s" % (len(obs["channels"]), obs["planes"].shape,
                                               obs["planes"].dtype))
print("plane names:", obs["channels"])
print("scalars:", obs["scalars"])
print("%d agent steps in %.2fs -> %.0f steps/sec (%.2f s/episode)"
      % (steps, dt, steps / dt, dt / 5))
print("mean return %.2f" % (sum(rets) / len(rets)))
env.close()
