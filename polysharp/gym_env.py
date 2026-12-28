"""Gymnasium adapter with a fixed-size, masked action space.

The engine's legal list changes length every decision. This adapter pads it to
``max_actions`` slots: action ``k`` is the k-th legal command, and
``action_mask`` marks the live slots. Each slot's ``action_features`` row
(kind, origin x/y, target x/y, parameter, opponent; -1 when absent) lets a
policy score candidates instead of memorizing slot positions, which are not
stable across states. ``action_masks()`` follows the sb3-contrib MaskablePPO
convention.
"""
import gymnasium as gym
from gymnasium import spaces
import numpy as np

from .client import FEATURE_WIDTH, PolytopiaEnv


class PolytopiaGymEnv(gym.Env):
    """Single-agent Polytopia against the original AI (or turn-based self-play with ``agents``).

    Settings are those of ``PolytopiaEnv`` (``size``, ``tribes``, ``mode``,
    ``max_turns``, ``explored_actions_only``, ``omniscient``...). A legal list
    longer than ``max_actions`` raises rather than silently hiding commands.
    With several ``agents`` the reward belongs to the player who acted;
    ``info["agent"]`` names the player to act next.
    """

    metadata = {"render_modes": []}

    def __init__(self, max_actions=512, worker=None, env_id=0, **settings):
        self.env = PolytopiaEnv(worker, env_id, **settings)
        size = settings.get("size", 11)
        channels = len(self.env.worker.metadata["channels"])
        self.max_actions = max_actions
        self.observation_space = spaces.Dict({
            "planes": spaces.Box(-np.inf, np.inf, (channels, size, size), np.float32),
            "scalars": spaces.Box(-np.inf, np.inf, (5,), np.float32),
            "action_features": spaces.Box(-1, np.iinfo(np.int32).max, (max_actions, FEATURE_WIDTH), np.int32),
            "action_mask": spaces.MultiBinary(max_actions),
        })
        self.action_space = spaces.Discrete(max_actions)
        self._mask = np.zeros(max_actions, dtype=np.int8)
        self._count = 0

    def _observation(self, obs, info):
        count = info["action_count"]
        if count > self.max_actions:
            raise ValueError(f"{count} legal actions exceed max_actions={self.max_actions}")
        features = np.full((self.max_actions, FEATURE_WIDTH), -1, dtype=np.int32)
        features[:count] = info["action_features"]
        self._mask[:] = 0
        self._mask[:count] = 1
        self._count = count
        return {"planes": obs["planes"], "scalars": obs["scalars"], "action_features": features, "action_mask": self._mask.copy()}

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        episode_seed = int(self.np_random.integers(0, 2**31 - 1))
        obs, info = self.env.reset(seed=episode_seed)
        return self._observation(obs, info), info

    def step(self, action):
        action = int(action)
        if not 0 <= action < self._count:
            raise ValueError(f"Action {action} is masked; {self._count} legal actions")
        obs, reward, terminated, truncated, info = self.env.step(action)
        return self._observation(obs, info), float(reward), terminated, truncated, info

    def action_masks(self):
        return self._mask.astype(bool)

    def close(self):
        self.env.close()
