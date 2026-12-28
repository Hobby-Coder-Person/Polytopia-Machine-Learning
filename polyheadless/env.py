"""
polyheadless.env -- a Gym-style RL environment over the real Polytopia engine.

One agent-controlled player; every other player is driven by the game's own
shipped bot. Actions are indices into the legal-command list for the current
state, so the action space is dynamic and always exactly legal.

    from polyheadless.env import PolytopiaEnv
    env = PolytopiaEnv(opponents=1, map_size=11, game_mode=1)
    obs, info = env.reset(seed=0)
    while not info["done"]:
        a = policy(obs, info["action_mask"])
        obs, reward, terminated, truncated, info = env.step(a)
"""
import ctypes as C

import numpy as np

from .game import Engine, Match, NATURE_PLAYER_ID, ENDED, _arr_ptr
from .runtime import Obj, i32, u8, u32, enum, ret_i32, ret_u32, ret_u8, ret_obj

# observation planes
PLANES = ("terrain", "owner_self", "owner_enemy", "capital", "road", "route",
          "unit_self", "unit_enemy", "unit_type", "unit_health",
          "unit_ready", "improvement", "improvement_level", "resource",
          "visible")


class PolytopiaEnv:
    """Single-agent wrapper. The engine is a process singleton, so all envs in
    one process share it; run parallel workers as separate processes."""

    def __init__(self, opponents=1, map_size=11, map_preset=3, game_mode=1,
                 difficulty=1, tribes=None, max_turns=60, agent_slot=0,
                 engine=None, reward="score_delta"):
        self.eng = engine or Engine._inst or Engine()
        self.cfg = dict(opponents=opponents, map_size=map_size,
                        map_preset=map_preset, game_mode=game_mode,
                        difficulty=difficulty, tribes=tribes)
        self.max_turns = max_turns
        self.agent_slot = agent_slot
        self.reward_kind = reward
        self.m = None
        self.agent_pid = None
        self._legal = []
        self._prev_score = 0

        rt = self.eng.rt
        GL = "GameLogicAssembly.dll"
        self.IOFF = {n: rt.field_get_offset(
            rt.cls(GL, "", "ImprovementState").field(n))
            for n in ("type", "level", "owner")}
        self.ROFF = rt.field_get_offset(rt.cls(GL, "", "ResourceState").field("type"))

    # ---- lifecycle -----------------------------------------------------
    def reset(self, seed=None):
        self.m = self.eng.new_match(seed=seed, **self.cfg)
        # the agent's player must be the non-AutoPlay one (see docs: a match
        # with zero human players ends immediately)
        players = [p for p in self.m.players()
                   if self.m.player_id(p) != NATURE_PLAYER_ID]
        self.agent_pid = self.m.player_id(players[self.agent_slot])
        ok, err = self.m.start()
        if not ok:
            raise RuntimeError("StartMatchCommand rejected: %s" % err)
        self._advance_to_agent()
        self._prev_score = self._score(self.agent_pid)
        return self.observe(), self._info()

    def _advance_to_agent(self):
        """Let the shipped bot play every other player until it is our turn."""
        guard = 0
        while not self.m.is_over and guard < 20000:
            pid = self.m.player_id(self.m.current_player())
            if pid == self.agent_pid:
                return
            self.m.step_ai()
            guard += 1

    def _score(self, pid):
        s = self.m.scores().get(pid)
        return int(s["score"]) if s else 0

    def step(self, action):
        if self.m is None:
            raise RuntimeError("call reset() first")
        legal = self._legal or self.legal_commands()
        if not legal:
            self.m.end_turn(self.agent_pid)
        else:
            cmd = legal[int(action) % len(legal)]
            ok, err = self.m.execute(cmd)
            if not ok:
                # the engine refused a command we believed legal; fall back so
                # training never deadlocks, and surface it in info
                self._last_error = err
                self.m.end_turn(self.agent_pid)
        self._advance_to_agent()

        score = self._score(self.agent_pid)
        terminated = self.m.is_over
        truncated = (not terminated) and self.m.turn >= self.max_turns
        if self.reward_kind == "score_delta":
            reward = float(score - self._prev_score) / 100.0
        else:
            reward = 0.0
        if terminated:
            w = self.m.winner()
            won = w is not None and self.m.player_id(w) == self.agent_pid
            reward += 1.0 if won else -1.0
        self._prev_score = score
        return self.observe(), reward, terminated, truncated, self._info()

    # ---- actions -------------------------------------------------------
    def legal_commands(self):
        p = self.m.player(self.agent_pid)
        self._legal = self.m.legal_commands(p) if p else []
        return self._legal

    def _info(self):
        legal = self.legal_commands()
        return {
            "turn": self.m.turn,
            "phase": self.m.phase,
            "done": self.m.is_over,
            "agent_pid": self.agent_pid,
            "n_actions": len(legal),
            "action_names": [c.cls.name for c in legal],
            "action_mask": np.ones(len(legal), dtype=np.int8),
            "scores": self.m.scores(),
            "last_error": getattr(self, "_last_error", None),
        }

    # ---- observation ---------------------------------------------------
    def observe(self):
        """(len(PLANES), H, W) float32 tensor + a small scalar vector."""
        eng, rt = self.eng, self.eng.rt
        m = self.m
        off, uoff = eng.TOFF, eng.UOFF
        mp = ret_obj(rt, m.state.call("get_Map"))
        w = ret_i32(rt, mp.call("get_Width"))
        h = ret_i32(rt, mp.call("get_Height"))
        arr = ret_obj(rt, mp.call("get_Tiles"))
        n = rt.array_length(arr.ptr)
        p = _arr_ptr(rt, arr)
        planes = np.zeros((len(PLANES), h, w), dtype=np.float32)
        idx = {k: i for i, k in enumerate(PLANES)}
        me = self.agent_pid

        for k in range(n):
            t = p[k]
            y, x = divmod(k, w)
            planes[idx["terrain"], y, x] = C.c_int32.from_address(
                t + off["terrain"]).value
            own = C.c_uint8.from_address(t + off["owner"]).value
            if own == me:
                planes[idx["owner_self"], y, x] = 1
            elif own and own != NATURE_PLAYER_ID:
                planes[idx["owner_enemy"], y, x] = 1
            cap = C.c_uint8.from_address(t + off["capitalOf"]).value
            if cap:
                planes[idx["capital"], y, x] = 1 if cap == me else -1
            planes[idx["road"], y, x] = C.c_uint8.from_address(
                t + off["hasRoad"]).value
            planes[idx["route"], y, x] = C.c_uint8.from_address(
                t + off["hasRoute"]).value

            imp = C.c_void_p.from_address(t + off["improvement"]).value
            if imp:
                planes[idx["improvement"], y, x] = C.c_int32.from_address(
                    imp + self.IOFF["type"]).value
                planes[idx["improvement_level"], y, x] = C.c_uint16.from_address(
                    imp + self.IOFF["level"]).value
            res = C.c_void_p.from_address(t + off["resource"]).value
            if res:
                planes[idx["resource"], y, x] = C.c_int32.from_address(
                    res + self.ROFF).value

            u = C.c_void_p.from_address(t + off["<unit>k__BackingField"]).value
            if u:
                uo = C.c_uint8.from_address(u + uoff["owner"]).value
                if uo == me:
                    planes[idx["unit_self"], y, x] = 1
                else:
                    planes[idx["unit_enemy"], y, x] = 1
                planes[idx["unit_type"], y, x] = C.c_int32.from_address(
                    u + uoff["type"]).value
                planes[idx["unit_health"], y, x] = C.c_uint16.from_address(
                    u + uoff["health"]).value / 100.0
                moved = C.c_uint8.from_address(u + uoff["moved"]).value
                atk = C.c_uint8.from_address(u + uoff["attacked"]).value
                planes[idx["unit_ready"], y, x] = 0.0 if (moved and atk) else 1.0
            planes[idx["visible"], y, x] = 1.0      # fog plane placeholder

        pl = m.player(me)
        scalars = np.array([
            m.turn / 100.0,
            ret_i32(rt, pl.call("get_Currency")) / 50.0 if pl else 0.0,
            self._score(me) / 10000.0,
            len(self._legal) / 100.0,
            float(m.phase),
        ], dtype=np.float32)
        return {"planes": planes, "scalars": scalars}
