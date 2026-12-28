"""
polyheadless.game -- headless Polytopia match driver.

Boots the shipped IL2CPP game logic and drives real matches with no Unity
engine, window, GPU or game loop. Intended as an RL environment backend.

    from polyheadless.game import Engine
    eng = Engine()
    m = eng.new_match(opponents=1, map_size=11, seed=1234)
    m.start()
    while not m.is_over:
        cmd = m.ai_move()
        ok, err = m.execute(cmd) if cmd else m.end_turn()
"""
import ctypes as C
import os

from .runtime import (Runtime, Obj, Class, Il2CppError, i32, u8, u16, u32, f32,
                      enum, boolean, out, ret_i32, ret_u8, ret_u16, ret_u32,
                      ret_bool, ret_str, ret_obj, ARRAY_DATA_OFFSET)

GL = "GameLogicAssembly.dll"
BB = "PolytopiaBackendBase.dll"
MS = "mscorlib.dll"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_GAMEDATA = os.path.join(ROOT, "gamedata")

NO_PLAYER_ID = 0        # PlayerState.NO_PLAYER_ID -- ids are 1-based!
NATURE_PLAYER_ID = 255  # PlayerState.NATURE_PLAYER_ID

# GameState.State
LOBBY, STARTED, FINAL_TURN, ENDED = 1, 2, 3, 4


class WorldCoords(C.Structure):
    """Unboxed WorldCoordinates (two int32); pass by value to il2cpp."""
    _fields_ = [("x", C.c_int32), ("y", C.c_int32)]


def coords(x, y):
    return WorldCoords(int(x), int(y))


def _arr_ptr(rt, arr_obj):
    """Pointer to element 0 of an Il2CppArray of reference types."""
    return C.cast(arr_obj.ptr + ARRAY_DATA_OFFSET, C.POINTER(C.c_void_p))


class Engine:
    """Process-wide singleton: the IL2CPP runtime can only be booted once."""

    _inst = None

    def __init__(self, game_dir=None, gamedata_dir=DEFAULT_GAMEDATA,
                 quiet=True):
        if Engine._inst is not None:
            raise RuntimeError("Engine already created in this process")
        self.rt = Runtime(game_dir) if game_dir else Runtime()
        rt = self.rt

        self.VersionManager = rt.cls(GL, "", "VersionManager")
        self.game_version = ret_i32(rt, self.VersionManager.call("get_GameVersion"))
        self.data_version = ret_i32(rt, self.VersionManager.call("get_GameLogicDataVersion"))

        # --- game-logic database ---------------------------------------
        self.GameLogicData = rt.cls(GL, "Polytopia.Data", "GameLogicData")
        path = os.path.join(gamedata_dir, "GameLogicData%d.json" % self.data_version)
        if not os.path.exists(path):
            raise FileNotFoundError(
                "missing %s -- run tools/extract_gamedata.py first" % path)
        self.gamedata_dir = gamedata_dir
        self.gld = self.GameLogicData.new()
        self.gld.call("Parse", open(path, encoding="utf-8-sig").read())

        self.PDM = rt.cls(GL, "", "PolytopiaDataManager")
        self.PDM.sset("currentVersion", self.gld)
        d = self.PDM.sget_obj("gameLogicDatas")
        if d:
            d.call("set_Item", i32(self.data_version), self.gld)
        self._loaded_data = {self.data_version: self.gld}

        # --- cached classes --------------------------------------------
        self.GameSettings = rt.cls(GL, "", "GameSettings")
        self.GameStateUtils = rt.cls(GL, "", "GameStateUtils")
        self.GameState = rt.cls(GL, "", "GameState")
        self.ActionManager = rt.cls(GL, "", "ActionManager")
        self.AI = rt.cls(GL, "", "AI")
        self.CommandTriggerUtils = rt.cls(GL, "", "CommandTriggerUtils")
        self.CommandUtils = rt.cls(GL, "", "CommandUtils")
        self.PathFinder = rt.cls(GL, "", "PathFinder")
        self.PlayerState = rt.cls(GL, "", "PlayerState")
        self.CommandBase = rt.cls(GL, "", "CommandBase")
        self.TileData = rt.cls(GL, "", "TileData")
        self.UnitState = rt.cls(GL, "", "UnitState")
        self.XXHash = rt.cls(GL, "", "XXHash")
        self.Byte = rt.cls(MS, "System", "Byte")
        self.MemoryStream = rt.cls(MS, "System.IO", "MemoryStream")
        self.BinaryWriter = rt.cls(MS, "System.IO", "BinaryWriter")
        self.BinaryReader = rt.cls(MS, "System.IO", "BinaryReader")

        self.GameRules = rt.cls(GL, "", "GameRules")
        self.MapGenerator = rt.cls(GL, "", "MapGenerator")
        self.Random = rt.cls(MS, "System", "Random")
        self._m_genseed = self.MapGenerator.method("GenerateWithSeed", 4)

        self._cmd_cls = {}
        self._ms_ctor_bytes = None
        self._m_create = self.GameStateUtils.method("CreateLocalGame", 4)
        self._ListPS = rt.class_of_type(rt.method_get_param(self._m_create, 3))
        self._m_trygetplayer = self.GameState.method_matching(
            "TryGetPlayer", 2, ["Byte", None])

        self.AI.sset("isEnabled", boolean(True))

        # tile field offsets, resolved once (per-tile reflection is too slow)
        self.TOFF = {n: rt.field_get_offset(self.TileData.field(n)) for n in (
            "coordinates", "terrain", "climate", "altitude", "owner",
            "capitalOf", "rulingCityCoordinates", "improvement", "resource",
            "<unit>k__BackingField", "hasRoad", "hasRoute")}
        self.UOFF = {n: rt.field_get_offset(self.UnitState.field(n)) for n in (
            "id", "owner", "type", "coordinates", "health", "promotionLevel",
            "xp", "moved", "attacked", "createdTurn")}
        self.UNIT_OWNER_OFF = self.UOFF["owner"]
        Engine._inst = self

    # ---- helpers -------------------------------------------------------
    def cmd_class(self, name):
        if name not in self._cmd_cls:
            self._cmd_cls[name] = self.rt.cls(GL, "", name)
        return self._cmd_cls[name]

    def byte_array(self, data):
        rt = self.rt
        a = rt.array_new(self.Byte.ptr, len(data))
        C.memmove(a + ARRAY_DATA_OFFSET, data, len(data))
        return Obj(rt, a)

    def read_stream(self, data):
        """MemoryStream over a byte[].

        NOTE: MemoryStream has several 1-arg constructors, and resolving
        ".ctor"/1 by name alone picks MemoryStream(int capacity) -- which
        silently reinterprets the array pointer as a capacity. Always select
        the byte[] overload explicitly.
        """
        if self._ms_ctor_bytes is None:
            self._ms_ctor_bytes = self.MemoryStream.method_matching(
                ".ctor", 1, ["Byte[]"])
        ms = self.MemoryStream.alloc()
        ms.call(".ctor", self.byte_array(data), method=self._ms_ctor_bytes)
        return ms

    def reader(self, data):
        return self.BinaryReader.new(self.read_stream(data), argc=1)

    def ensure_data_version(self, game_version):
        """Register the GameLogicData a given game version needs.

        Older rulesets map to older databases; without this the engine raises
        'Missing data provider' when you ask for a game version whose data
        version has not been loaded.
        """
        rt = self.rt
        dv = ret_i32(rt, self.VersionManager.call(
            "GetGameLogicDataVersionFromGameVersion", i32(int(game_version))))
        if dv in self._loaded_data:
            return dv
        path = os.path.join(self.gamedata_dir, "GameLogicData%d.json" % dv)
        if not os.path.exists(path):
            raise FileNotFoundError(
                "game version %s needs %s" % (game_version, path))
        gld = self.GameLogicData.new()
        gld.call("Parse", open(path, encoding="utf-8-sig").read())
        d = self.PDM.sget_obj("gameLogicDatas")
        if d:
            d.call("set_Item", i32(dv), gld)
        self._loaded_data[dv] = gld
        return dv

    def spawn_starting_units(self, st):
        """Place each player's tribe starting unit on their capital.

        GameStateUtils.GenerateMap() does this as a post-step, but it also uses
        its own time-seeded System.Random, so the reproducible path
        (MapGenerator.GenerateWithSeed) skips it and leaves every player with
        no starting unit. This restores it.
        """
        rt = self.rt
        gld = ret_obj(rt, st.call("get_GameLogicData"))
        mp = ret_obj(rt, st.call("get_Map"))
        w = ret_i32(rt, mp.call("get_Width"))
        arr = ret_obj(rt, mp.call("get_Tiles"))
        n = rt.array_length(arr.ptr)
        p = _arr_ptr(rt, arr)
        turn = ret_u32(rt, st.call("get_CurrentTurn"))
        m_create = self.UnitState.method("Create", 6)
        uoff = self.TOFF["<unit>k__BackingField"]
        made = 0
        for k in range(n):
            t = p[k]
            pid = C.c_uint8.from_address(t + self.TOFF["capitalOf"]).value
            if not pid or pid == NATURE_PLAYER_ID:
                continue
            if C.c_void_p.from_address(t + uoff).value:
                continue
            ps = out()
            if not ret_bool(rt, st.call("TryGetPlayer", u8(pid), ps,
                                        method=self._m_trygetplayer)):
                continue
            player = Obj(rt, ps.value)
            td = ret_obj(rt, gld.call(
                "GetTribeData", enum(player.get("tribe", C.c_int32))))
            if not td:
                continue
            ud = td.get_obj("startingUnit")
            if not ud:
                continue
            wc = coords(k % w, k // w)
            unit = ret_obj(rt, rt.invoke(m_create, None, [
                st, u8(pid), u32(turn), ud, wc, wc]))
            if unit:
                # UnitState.Create leaves id == 0 here; a zero id makes the bot
                # unable to track the unit and it re-issues MoveCommand forever.
                if C.c_uint32.from_address(unit.ptr + self.UOFF["id"]).value == 0:
                    C.c_uint32.from_address(
                        unit.ptr + self.UOFF["id"]).value = ret_u32(
                            rt, st.call("GetNextUnitId"))
                C.c_void_p.from_address(t + uoff).value = unit.ptr
                made += 1
        return made

    # ---- match construction -------------------------------------------
    def new_match(self, opponents=1, map_size=None, map_preset=3, game_mode=2,
                  game_type=0, difficulty=1, tribes=None, seed=None,
                  generate_map=True, human_players=1, turn_limit=None,
                  score_limit=None, game_version=None):
        """Create a fresh local match. Player ids are 1..N (0 == NO_PLAYER).

        human_players: how many players are marked non-AutoPlay. MUST be >= 1:
        GameState auto-issues EndMatchCommand as soon as GetLivingHumanCount()
        reaches 0, so an all-AutoPlay match ends on the first turn.
        """
        rt = self.rt
        if seed is not None:
            # GameStateUtils.utilityRng is a process-wide System.Random used for
            # AI names/colours; reseed it so runs are byte-reproducible.
            self.GameStateUtils.sset(
                "utilityRng", self.Random.new(i32(int(seed) & 0x7FFFFFFF), argc=1))
        n = opponents + 1
        if tribes is None:
            tribes = [4 + (k % 12) for k in range(n)]     # spread of tribes
        if map_size is None:
            map_size = ret_i32(rt, self.GameSettings.call(
                "GetPreferredMapSizeFromOpponentCount", i32(opponents)))

        s = self.GameSettings.new()
        s.call("ApplyGameTypeDefaults", enum(game_type), enum(game_mode))
        s.call("set_BaseGameMode", enum(game_mode))
        s.call("set_MapSize", i32(map_size))
        s.call("set_OpponentCount", i32(opponents))
        s.call("set_Difficulty", enum(difficulty))
        s.set("mapPreset", C.c_int32(map_preset))
        s.call("set_GameName", "polyheadless")
        # GameSettings.ApplyGameTypeDefaults() leaves GameRules all-zero, which
        # means NO win condition at all (TurnLimit=0, WinByCapital=false,
        # WinByExtermination=false) and matches that never end. The per-mode
        # preset has to be loaded explicitly.
        rules = s.get_obj("rules")
        if rules is None:
            rules = self.GameRules.new()
            s.set("rules", rules)
        rules.call("LoadPreset", enum(game_mode))
        if turn_limit is not None:
            rules.call("set_TurnLimit", i32(turn_limit))
        if score_limit is not None:
            rules.call("set_ScoreLimit", i32(score_limit))

        # CreateAIOpponent's third argument is a *handicap*, not a difficulty;
        # passing 0 left every bot at the same passive level regardless of
        # `difficulty`. GameSettings converts one to the other.
        handicap = ret_i32(rt, self.GameSettings.call(
            "HandicapFromDifficulty", enum(difficulty)))
        mk = self.GameStateUtils.method("CreateAIOpponent", 5)
        own = ret_obj(rt, rt.invoke(mk, None, [
            i32(1), enum(tribes[0]), i32(handicap), enum(0), enum(0)]))
        opps = self._ListPS.new()
        for k in range(1, n):
            opps.call("Add", ret_obj(rt, rt.invoke(mk, None, [
                i32(1 + k), enum(tribes[k]), i32(handicap), enum(0), enum(0)])))

        # The engine still contains every historical rule branch (e.g.
        # ActionUtils.PerformAttackV94/V104/V116/Default switch on
        # GameState.Version), so a match can be played under an older ruleset.
        gv = self.game_version if game_version is None else int(game_version)
        if game_version is not None:
            self.ensure_data_version(gv)
        st = ret_obj(rt, rt.invoke(
            self._m_create, None, [i32(gv), s, own, opps]))
        if seed is not None:
            sv = int(seed) & 0x7FFFFFFF
            st.call("set_Seed", i32(sv))
            # VillageNameSeed drives procedural city names, which land in the
            # serialized state as variable-length strings. Leave it random and
            # two same-seed runs produce different bytes (and different hashes)
            # even though the game logic is identical.
            st.call("set_VillageNameSeed", i32(sv))
            # GameState builds randomHash/villageNameHash eagerly from the seeds
            # CreateLocalGame chose, so the setters above do NOT re-seed the
            # generators actually used at runtime. Replace them directly.
            st.set("randomHash", self.XXHash.new(i32(sv), argc=1))
            st.set("villageNameHash", self.XXHash.new(i32(sv), argc=1))
        if generate_map:
            if seed is None:
                self.GameStateUtils.call("GenerateMap", st)
            else:
                # GameStateUtils.GenerateMap() ignores GameState.Seed and uses a
                # time-seeded System.Random, so it is NOT reproducible. The
                # seeded entry point on MapGenerator is.
                gen = self.MapGenerator.new()
                mgs = ret_obj(rt, ret_obj(rt, st.call("get_Settings")).call(
                    "GetMapGeneratorSettings"))
                rt.invoke(self._m_genseed, gen,
                          [i32(int(seed) & 0x7FFFFFFF), st, mgs, None])
                self.spawn_starting_units(st)

        mt = Match(self, st)
        for k, p in enumerate(mt.players()):
            if mt.player_id(p) == NATURE_PLAYER_ID:
                continue
            p.call("set_AutoPlay", boolean(k >= human_players))
        return mt

    def load_match(self, data):
        """Rebuild a Match from GameState.Serialize bytes."""
        br = self.reader(data)
        st = self.GameState.new()
        st.call("Deserialize", br, i32(self.game_version))
        return Match(self, st)


class Match:
    def __init__(self, eng, state):
        self.eng = eng
        self.rt = eng.rt
        self.state = state
        self.am = eng.ActionManager.new(state)
        self._hash = eng.XXHash.new(argc=0) if self._has_xxhash_ctor() else None

    def _has_xxhash_ctor(self):
        try:
            self.eng.XXHash.method(".ctor", 0)
            return True
        except Il2CppError:
            return False

    # ---- basic state ---------------------------------------------------
    @property
    def turn(self):
        return ret_u32(self.rt, self.state.call("get_CurrentTurn"))

    @property
    def phase(self):
        return ret_i32(self.rt, self.state.call("get_CurrentState"))

    @property
    def is_over(self):
        return self.phase == ENDED

    @property
    def player_index(self):
        return ret_u8(self.rt, self.state.call("get_CurrentPlayerIndex"))

    @property
    def player_count(self):
        return ret_i32(self.rt, self.state.call("get_PlayerCount"))

    def players(self):
        lst = ret_obj(self.rt, self.state.call("get_PlayerStates"))
        n = ret_i32(self.rt, lst.call("get_Count"))
        return [ret_obj(self.rt, lst.call("get_Item", i32(k))) for k in range(n)]

    def player(self, pid):
        p = out()
        ok = ret_bool(self.rt, self.state.call(
            "TryGetPlayer", u8(pid), p, method=self.eng._m_trygetplayer))
        return Obj(self.rt, p.value) if ok and p.value else None

    def current_player(self):
        return self.players()[self.player_index]

    def player_id(self, p):
        return ret_u8(self.rt, p.call("get_Id"))

    def ready_to_start(self):
        return ret_bool(self.rt, self.eng.GameStateUtils.call(
            "IsReadyToStart", self.state))

    # ---- driving -------------------------------------------------------
    def start(self):
        first = self.player_id(self.players()[0])
        return self.execute(self.eng.cmd_class("StartMatchCommand").new(u8(first)))

    def execute(self, cmd):
        """Run one command. Returns (ok, error_string)."""
        e = out()
        ok = ret_bool(self.rt, self.am.call("ExecuteCommand", cmd, e))
        return ok, self.rt.to_str(e.value)

    def is_valid(self, cmd):
        e = out()
        ok = ret_bool(self.rt, cmd.call("IsValid", self.state, e,
                                        method=cmd.cls.method_matching(
                                            "IsValid", 2, [None, None])))
        return ok, self.rt.to_str(e.value)

    def end_turn(self, pid=None):
        if pid is None:
            pid = self.player_id(self.current_player())
        return self.execute(self.eng.cmd_class("EndTurnCommand").new(u8(pid)))

    def ai_move(self, player=None, specific=0):
        """Ask the shipped bot for its next command (None when it is done)."""
        if player is None:
            player = self.current_player()
        return ret_obj(self.rt, self.eng.AI.call(
            "GetMove", self.state, player, enum(specific)))

    def ai_end_command(self, player=None):
        if player is None:
            player = self.current_player()
        return ret_obj(self.rt, self.eng.AI.call(
            "EndCommand", self.state, player))

    # ---- command triggers ----------------------------------------------
    def pending_trigger(self, pid=None):
        """Return (type, x, y, opponent_id) for a pending trigger, else None.

        A pending trigger (city level-up reward, peace request) BLOCKS every
        other command for that player -- EndTurn included -- until resolved.
        """
        if pid is None:
            pid = self.player_id(self.current_player())
        buf = (C.c_uint8 * 32)()
        if not ret_bool(self.rt, self.state.call(
                "TryGetPendingCommandTrigger", u8(pid), buf)):
            return None
        return (C.c_int32.from_buffer(buf, 4).value,
                C.c_int32.from_buffer(buf, 8).value,
                C.c_int32.from_buffer(buf, 12).value,
                buf[1])

    def trigger_command(self):
        """The command that resolves the current pending trigger (or None)."""
        c = out()
        if ret_bool(self.rt, self.eng.CommandTriggerUtils.call(
                "TryGetTriggerCommand", self.state, c)) and c.value:
            return Obj(self.rt, c.value)
        return None

    def step_ai(self):
        """One bot decision for the current player: resolve triggers, move,
        or end the turn. Returns (command_name, ok, error)."""
        p = self.current_player()
        pid = self.player_id(p)
        if pid == NATURE_PLAYER_ID:
            ok, err = self.end_turn(pid)
            return "EndTurn(nature)", ok, err
        cmd = None
        if self.pending_trigger(pid) is not None:
            cmd = self.trigger_command()
        if cmd is None:
            cmd = self.ai_move(p) or self.ai_end_command(p)
        if cmd is None:
            ok, err = self.end_turn(pid)
            return "EndTurn", ok, err
        ok, err = self.execute(cmd)
        return cmd.cls.name, ok, err

    # ---- legal action enumeration --------------------------------------
    def _list_items(self, lst):
        if not lst:
            return []
        n = ret_i32(self.rt, lst.call("get_Count"))
        return [ret_obj(self.rt, lst.call("get_Item", i32(k))) for k in range(n)]

    def actionable_tiles(self, pid):
        """Tile objects the player can plausibly act on (own territory/units)."""
        rt, off = self.rt, self.eng.TOFF
        mp = ret_obj(rt, self.state.call("get_Map"))
        arr = ret_obj(rt, mp.call("get_Tiles"))
        n = rt.array_length(arr.ptr)
        p = _arr_ptr(rt, arr)
        uoff = self.eng.UNIT_OWNER_OFF
        res = []
        for k in range(n):
            t = p[k]
            if C.c_uint8.from_address(t + off["owner"]).value == pid:
                res.append(t)
                continue
            u = C.c_void_p.from_address(t + off["<unit>k__BackingField"]).value
            if u and C.c_uint8.from_address(u + uoff).value == pid:
                res.append(t)
        return res

    def units_of(self, pid):
        """[(unit_ptr, x, y)] for every unit owned by pid."""
        rt, off = self.rt, self.eng.TOFF
        uoff = self.eng.UOFF
        mp = ret_obj(rt, self.state.call("get_Map"))
        arr = ret_obj(rt, mp.call("get_Tiles"))
        n = rt.array_length(arr.ptr)
        p = _arr_ptr(rt, arr)
        res = []
        for k in range(n):
            u = C.c_void_p.from_address(
                p[k] + off["<unit>k__BackingField"]).value
            if u and C.c_uint8.from_address(u + uoff["owner"]).value == pid:
                cx = C.c_int32.from_address(u + uoff["coordinates"]).value
                cy = C.c_int32.from_address(u + uoff["coordinates"] + 4).value
                res.append((u, cx, cy))
        return res

    def unit_moves_and_attacks(self, player, pid):
        """MoveCommand / AttackCommand options, validated by the game itself.

        PathFinder.GetMoveOptions gives reachable tiles; attack targets are
        enemy-occupied tiles inside the unit's range. Every candidate is passed
        through CommandBase.IsValid so the game has the final say.
        """
        eng, rt, off = self.eng, self.rt, self.eng.TOFF
        uoff = eng.UOFF
        Move = eng.cmd_class("MoveCommand")
        Attack = eng.cmd_class("AttackCommand")
        mp = ret_obj(rt, self.state.call("get_Map"))
        w = ret_i32(rt, mp.call("get_Width"))
        h = ret_i32(rt, mp.call("get_Height"))
        tarr = ret_obj(rt, mp.call("get_Tiles"))
        tp = _arr_ptr(rt, tarr)
        m_opts = eng.PathFinder.method("GetMoveOptions", 4)
        out_cmds = []
        for u, ux, uy in self.units_of(pid):
            unit = Obj(rt, u)
            ud = unit.get_obj("UnitData")
            stats = rt.cls(GL,"","UnitDataExtensions")
            mv = ret_i32(rt,stats.call("GetMovement",unit,self.state))
            rng = ret_i32(rt,stats.call("GetRange",unit,self.state))
            if not C.c_uint8.from_address(u + uoff["moved"]).value:
                try:
                    opts = ret_obj(rt, rt.invoke(m_opts, None, [
                        self.state, coords(ux, uy), i32(max(mv, 1)), unit]))
                    n = ret_i32(rt, opts.call("get_Count")) if opts else 0
                    for k in range(n):
                        wc = WorldCoords()
                        box = ret_obj(rt, opts.call("get_Item", i32(k)))
                        C.memmove(C.byref(wc), rt.object_unbox(box.ptr), 8)
                        if wc.x == ux and wc.y == uy:
                            continue
                        cmd = Move.new(u8(pid), unit, wc, argc=3)
                        if self.is_valid(cmd)[0]:
                            out_cmds.append(cmd)
                except Il2CppError:
                    pass
            if C.c_uint8.from_address(u + uoff["attacked"]).value:
                continue
            r = max(int(rng), 1)
            for ty in range(max(0, uy - r), min(h, uy + r + 1)):
                for tx in range(max(0, ux - r), min(w, ux + r + 1)):
                    if tx == ux and ty == uy:
                        continue
                    t = tp[ty * w + tx]
                    tu = C.c_void_p.from_address(
                        t + off["<unit>k__BackingField"]).value
                    if not tu:
                        continue
                    if C.c_uint8.from_address(tu + uoff["owner"]).value == pid:
                        continue
                    cmd = Attack.new(u8(pid), unit, coords(tx, ty), argc=3)
                    if self.is_valid(cmd)[0]:
                        out_cmds.append(cmd)
        return out_cmds

    def legal_commands(self, player=None, include_unavailable=False,
                       diplomacy=True):
        """Every command the shipped client would offer this player right now.

        Uses CommandUtils -- the same enumeration the real UI drives -- so the
        result is the game's own notion of legality, not a reimplementation.
        A pending command trigger overrides ordinary commands: enumerate all
        valid choices that resolve it. Neutral build/ice targets are included.
        """
        eng, rt = self.eng, self.rt
        if player is None:
            player = self.current_player()
        pid = self.player_id(player)

        if self.pending_trigger(pid) is not None:
            c = self.trigger_command()
            if c and c.cls.name=="CityRewardCommand":
                address=c._faddr("<Coordinates>k__BackingField")
                position=coords(C.c_int32.from_address(address).value,C.c_int32.from_address(address+4).value)
                choices=[eng.cmd_class("CityRewardCommand").new(u8(pid),enum(reward),position,argc=3)
                         for reward in (1,2,3,4,5,6,7,8,11,13,100)]
                return [choice for choice in choices if self.is_valid(choice)[0]]
            if c and c.cls.name=="PeaceRequestResponseCommand":
                opponent=c.get("<OpponentId>k__BackingField",C.c_uint8)
                choices=[eng.cmd_class("PeaceRequestResponseCommand").new(u8(pid),u8(opponent),boolean(accepted),argc=3)
                         for accepted in (True,False)]
                return [choice for choice in choices if self.is_valid(choice)[0]]
            return [c] if c else []

        cu = eng.CommandUtils
        inc = boolean(include_unavailable)
        cmds = []
        for t in self.actionable_tiles(pid):
            tile = Obj(rt, t)
            for fn in ("GetUnitActions", "GetTrainableUnits"):
                try:
                    cmds += self._list_items(ret_obj(rt, cu.call(
                        fn, self.state, player, tile, inc)))
                except Il2CppError:
                    pass

        # Roads/bridges and ice abilities may target neutral tiles with no unit.
        mp=ret_obj(rt,self.state.call("get_Map"))
        tiles=ret_obj(rt,mp.call("get_Tiles"))
        ptrs=_arr_ptr(rt,tiles)
        for k in range(rt.array_length(tiles.ptr)):
            tile=Obj(rt,ptrs[k])
            for fn in ("GetBuildableImprovements","GetImprovementAbilities"):
                cmds += self._list_items(ret_obj(rt,cu.call(fn,self.state,player,tile,inc)))

        cmds += self.unit_moves_and_attacks(player, pid)

        # research: one ResearchCommand per currently available tech
        avail = ret_obj(rt,eng.gld.call("GetUnlockableTech",player,self.state))
        if avail:
            RC = eng.cmd_class("ResearchCommand")
            n = ret_i32(rt, avail.call("get_Count"))
            for k in range(n):
                tech_data=ret_obj(rt,avail.call("get_Item",i32(k)))
                tech = tech_data.get("idx",C.c_int32)
                c = RC.new(u8(pid), enum(tech), argc=2)
                ok, _ = self.is_valid(c)
                if ok or include_unavailable:
                    cmds.append(c)

        if diplomacy:
            known = player.get_obj("knownPlayers")
            if known:
                n = ret_i32(rt, known.call("get_Count"))
                for k in range(n):
                    opp = ret_u8(rt, known.call("get_Item", i32(k)))
                    if opp in (pid, NATURE_PLAYER_ID):
                        continue
                    try:
                        cmds += self._list_items(ret_obj(rt, cu.call(
                            "GetDiplomacyCommandsForOpponent",
                            self.state, player, u8(opp), inc)))
                    except Il2CppError:
                        pass

        cmds.append(eng.cmd_class("EndTurnCommand").new(u8(pid)))
        return [c for c in cmds if c]

    def winner(self):
        w = out()
        if ret_bool(self.rt, self.state.call("TryGetWinner", w)) and w.value:
            return Obj(self.rt, w.value)
        return None

    # ---- serialization -------------------------------------------------
    def serialize(self):
        eng, rt = self.eng, self.rt
        ms = eng.MemoryStream.new(argc=0)
        bw = eng.BinaryWriter.new(ms, argc=1)
        self.state.call("Serialize", bw, i32(eng.game_version))
        bw.call("Flush")
        arr = ret_obj(rt, ms.call("ToArray"))
        n = rt.array_length(arr.ptr)
        return bytes((C.c_uint8 * n).from_address(arr.ptr + ARRAY_DATA_OFFSET))

    def state_hash(self):
        """Stable content hash of the serialized state (determinism checks)."""
        data = self.serialize()
        if self._hash is None:
            import zlib
            return zlib.crc32(data)
        arr = self.eng.byte_array(data)
        return ret_u32(self.rt, self._hash.call(
            "GetHash", arr, method=self.eng.XXHash.method_matching(
                "GetHash", 1, ["Byte"])))

    def command_bytes(self, cmd):
        """CommandBase -> compact byte encoding (the wire format)."""
        arr = ret_obj(self.rt, self.eng.CommandBase.call(
            "ToByteArray", cmd, i32(self.eng.game_version)))
        n = self.rt.array_length(arr.ptr)
        return bytes((C.c_uint8 * n).from_address(arr.ptr + ARRAY_DATA_OFFSET))

    # ---- observation ---------------------------------------------------
    def map_size(self):
        mp = ret_obj(self.rt, self.state.call("get_Map"))
        return (ret_i32(self.rt, mp.call("get_Width")),
                ret_i32(self.rt, mp.call("get_Height")))

    def tiles_raw(self):
        """Fast tile read: direct field-offset memory access, no reflection."""
        rt, off = self.rt, self.eng.TOFF
        mp = ret_obj(rt, self.state.call("get_Map"))
        arr = ret_obj(rt, mp.call("get_Tiles"))
        n = rt.array_length(arr.ptr)
        p = _arr_ptr(rt, arr)
        res = []
        for k in range(n):
            t = p[k]
            res.append({
                "terrain":   C.c_int32.from_address(t + off["terrain"]).value,
                "climate":   C.c_int32.from_address(t + off["climate"]).value,
                "altitude":  C.c_int32.from_address(t + off["altitude"]).value,
                "owner":     C.c_uint8.from_address(t + off["owner"]).value,
                "capitalOf": C.c_uint8.from_address(t + off["capitalOf"]).value,
                "hasRoad":   C.c_uint8.from_address(t + off["hasRoad"]).value,
                "hasRoute":  C.c_uint8.from_address(t + off["hasRoute"]).value,
                "unit":      C.c_void_p.from_address(
                    t + off["<unit>k__BackingField"]).value or 0,
                "improvement": C.c_void_p.from_address(
                    t + off["improvement"]).value or 0,
                "resource":  C.c_void_p.from_address(t + off["resource"]).value or 0,
            })
        return res

    def scores(self):
        res = {}
        for p in self.players():
            pid = self.player_id(p)
            if pid == NATURE_PLAYER_ID:
                continue
            res[pid] = {
                "score": p.get("score", C.c_uint32),
                "cities": p.get("cities", C.c_int32),
                "kills": p.get("kills", C.c_uint32),
                "casualties": p.get("casualities", C.c_uint32),
                "resigned_turn": p.get("resignedTurn", C.c_int32),
                "killed_turn": p.get("killedTurn", C.c_uint32),
            }
        return res
