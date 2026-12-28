"""Python ML transport to the C# engine. No native runtime is loaded in Python.

Build the CLI once, then use one Worker per parallel process. A Worker can hold
many environments and batch their steps through one exchange. Native workers use
protocol 2 by default: JSON request lines, binary response frames whose tensors
arrive as raw little-endian bytes (no base64). ``VecPolytopiaEnv`` in
``polysharp.vec_env`` runs several workers in parallel.
"""
import base64
import json
import os
from pathlib import Path
import struct
import subprocess

import numpy as np

from . import locate

ROOT = Path(__file__).resolve().parents[1]
# POLYSHARP_DLL selects another build (for example a development build while a run holds the Release one).
DLL = Path(os.environ.get("POLYSHARP_DLL") or ROOT / "polysharp/src/Polysharp.Cli/bin/Release/net9.0/polysharp.dll")
FEATURE_WIDTH = 7


def _tensor(payload, ref, dtype):
    offset, length = ref
    return np.frombuffer(payload, dtype=dtype, count=length // np.dtype(dtype).itemsize, offset=offset)


def decode(result, payload=None, channels=None):
    """Turn a wire result into NumPy arrays. ``payload`` is the binary frame body (protocol 2)."""
    if isinstance(result, list):
        return [decode(item, payload, channels) for item in result]
    if not isinstance(result, dict):
        return result
    if "final" in result and "reset" in result:
        return {"final": decode(result["final"], payload, channels), "reset": decode(result["reset"], payload, channels)}
    if "observation" not in result:
        return result
    obs = result["observation"]
    if payload is None:
        planes = np.frombuffer(base64.b64decode(obs["planes"]), dtype="<f4")
        features = np.frombuffer(base64.b64decode(result.get("action_features", "")), dtype="<i4")
        count = len(result["action_names"])
    else:
        planes = _tensor(payload, obs["planes"], "<f4")
        features = _tensor(payload, result["action_features"], "<i4")
        count = result["action_count"]
        obs["channels"] = channels
    obs["planes"] = planes.reshape(len(obs["channels"]), obs["height"], obs["width"])
    obs["scalars"] = np.asarray(obs["scalars"], dtype=np.float32)
    if "empire" in obs:
        obs["empire"] = np.asarray(obs["empire"], np.float32) if payload is None else _tensor(payload, obs["empire"], "<f4")
    result["action_count"] = count
    result["action_features"] = features.reshape(count, FEATURE_WIDTH)
    result["action_mask"] = np.ones(count, dtype=np.int8)
    if result.get("actions") is None:
        result.pop("actions", None)
    if result.get("action_names") is None:
        result.pop("action_names", None)
    return result


class Worker:
    """One C# process. ``send``/``receive`` split a request so several workers can run concurrently."""

    def __init__(self, dll=None, *, backend="native-serve", binary=None):
        dll = Path(dll) if dll else DLL
        wine = os.environ.get("POLYSHARP_WINE_EXE")     # Linux: a self-contained win-x64 build run under Wine
        if not wine and not dll.is_file():
            raise FileNotFoundError(f"Build Polysharp.Cli in Release first: {dll}")
        if backend not in ("native-serve", "forward-serve"):
            raise ValueError("Unknown Polysharp backend")
        self.binary = backend == "native-serve" if binary is None else binary
        if self.binary and backend != "native-serve":
            raise ValueError("Binary frames are only implemented by native-serve")
        if not wine:
            locate.apply()          # POLYTOPIA_DIR for the engine: environment, saved setting or Steam library
        args = (["wine", wine] if wine else ["dotnet", str(dll)]) + [backend] + (["--binary"] if self.binary else [])
        quiet = dict(stderr=subprocess.DEVNULL) if wine else {}
        if self.binary:
            self.process = subprocess.Popen(args, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=1 << 20, **quiet)
        else:
            self.process = subprocess.Popen(args, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                            encoding="utf-8", bufsize=1, **quiet)
        self.channels = None
        self.metadata = self.request(op="hello")
        self.channels = self.metadata.get("channels")

    def send(self, **request):
        line = json.dumps(request, separators=(",", ":")) + "\n"
        self.process.stdin.write(line.encode("utf-8") if self.binary else line)
        self.process.stdin.flush()

    def _read(self, size):
        buffer = bytearray(size)
        view = memoryview(buffer)
        received = 0
        while received < size:
            count = self.process.stdout.readinto(view[received:])
            if not count:
                raise RuntimeError(f"Polysharp worker exited ({self.process.poll()})")
            received += count
        return buffer

    def receive(self):
        if self.binary:
            header, size = struct.unpack("<ii", self._read(8))
            frame = self._read(header + size)
            response = json.loads(frame[:header].decode("utf-8"))
            payload = memoryview(frame)[header:]
        else:
            line = self.process.stdout.readline()
            if not line:
                raise RuntimeError(f"Polysharp worker exited ({self.process.poll()})")
            response, payload = json.loads(line), None
        if not response["ok"]:
            raise ValueError(response["error"])
        return decode(response["result"], payload, self.channels)

    def request(self, **request):
        self.send(**request)
        return self.receive()

    def batch(self, requests):
        return self.request(op="batch", requests=requests)

    def close(self):
        if self.process.poll() is None:
            self.process.stdin.close()
            self.process.wait(timeout=30)
        self.process.stdout.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class PolytopiaEnv:
    """Dynamic legal action space. Reset returns obs/info; step follows Gym's 5-tuple.

    Observations have 24 channel-major planes. Default fog hides unexplored tiles;
    omniscient=True is an explicit privileged training mode. ``info`` carries
    ``action_count``, an ``action_features`` int32 matrix (one row per legal
    action: kind, origin x/y, target x/y, parameter, opponent; -1 when absent)
    and ``action_names``. Protocol 2 workers default to
    ``explored_actions_only=True``, which drops road/bridge builds on tiles the
    agent has never explored; pass False for the engine's unfiltered list.
    ``agents=[1, 2]`` controls several players (self-play): ``info["agent"]`` is
    the player to act and ``info["rewards"]`` has one entry per controlled player.
    Save/load uses the original versioned engine serialization; it is not a
    cross-version format.
    """
    def __init__(self, worker=None, env_id=0, **settings):
        self.worker = worker or Worker()
        self.owns_worker = worker is None
        self.env_id = env_id
        self.settings = settings

    @staticmethod
    def split(result):
        obs = result.pop("observation")
        return obs, result

    def reset(self, seed=1234):
        return self.split(self.worker.request(op="reset", env=self.env_id,
                         **dict(self.settings, seed=seed)))

    def step(self, action):
        result = self.worker.request(op="step", env=self.env_id, action=int(action))
        reward, terminated, truncated = (result[k] for k in ("reward", "terminated", "truncated"))
        obs, info = self.split(result)
        return obs, reward, terminated, truncated, info

    def commands(self):
        """Original encoded command bytes of the current legal list, in action order."""
        return [base64.b64decode(a) for a in self.worker.request(op="commands", env=self.env_id)["actions"]]

    def timings(self):
        """Cumulative C# time in opponent AI, command execution, legal enumeration and observation."""
        return self.worker.request(op="timings", env=self.env_id)

    def save(self):
        return base64.b64decode(self.worker.request(op="save", env=self.env_id)["state"])

    def load(self, state):
        return self.split(self.worker.request(op="load", env=self.env_id,
                         state=base64.b64encode(state).decode("ascii")))

    def close(self):
        self.worker.request(op="close", env=self.env_id)
        if self.owns_worker:
            self.worker.close()
