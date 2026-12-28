"""Step-by-step bootstrap of a real headless Polytopia match."""
import sys, os, ctypes as C, json
from pathlib import Path
PROJECT = str(Path(__file__).resolve().parents[2])   # the project root
sys.path.insert(0, PROJECT)
from polyheadless.runtime import (Runtime, Obj, Class, i32, u8, u32, f32,
                                  enum, boolean, out, ret_i32, ret_u8, ret_bool,
                                  ret_str, ret_obj, Il2CppError)

ROOT = PROJECT
GL, BB = "GameLogicAssembly.dll", "PolytopiaBackendBase.dll"
rt = Runtime()
print("[1] runtime booted")

VersionManager = rt.cls(GL, "", "VersionManager")
gv = ret_i32(rt, VersionManager.call("get_GameVersion"))
gldv = ret_i32(rt, VersionManager.call("get_GameLogicDataVersion"))
minnew = ret_i32(rt, VersionManager.call("get_MinNewGameVersion"))
print(f"[2] GameVersion={gv}  GameLogicDataVersion={gldv}  MinNewGameVersion={minnew}")
mapped = ret_i32(rt, VersionManager.call("GetGameLogicDataVersionFromGameVersion", i32(gv)))
print(f"    GetGameLogicDataVersionFromGameVersion({gv}) = {mapped}")

# ---- load the game-logic database ------------------------------------
path = os.path.join(ROOT, "gamedata", f"GameLogicData{mapped}.json")
jtext = open(path, encoding="utf-8-sig").read()
GameLogicData = rt.cls(GL, "Polytopia.Data", "GameLogicData")
gld = GameLogicData.new()
gld.call("Parse", jtext)
print(f"[3] parsed {os.path.basename(path)} ({len(jtext):,} chars)")

PDM = rt.cls(GL, "", "PolytopiaDataManager")
PDM.sset("currentVersion", gld)
d = PDM.sget_obj("gameLogicDatas")
print(f"    gameLogicDatas dict = {d}")
if d:
    d.call("set_Item", i32(mapped), gld)
    cnt = ret_i32(rt, d.call("get_Count"))
    print(f"    registered version {mapped}; dict count={cnt}")

# ---- build GameSettings ----------------------------------------------
GameSettings = rt.cls(GL, "", "GameSettings")
settings = GameSettings.new()
settings.call("ApplyGameTypeDefaults", enum(0), enum(2))       # SinglePlayer, Domination
settings.call("set_MapSize", i32(11))
settings.call("set_OpponentCount", i32(1))
settings.call("set_Difficulty", enum(1))                        # Normal
settings.set("mapPreset", C.c_int32(3))                         # Continents
settings.call("set_GameName", "headless")
print(f"[4] settings: size={ret_i32(rt, settings.call('get_MapSize'))} "
      f"opp={ret_i32(rt, settings.call('get_OpponentCount'))} "
      f"type={ret_i32(rt, settings.call('get_GameType'))}")

# ---- players ----------------------------------------------------------
GSU = rt.cls(GL, "", "GameStateUtils")
m_create = GSU.method("CreateLocalGame", 4)
list_type = rt.method_get_param(m_create, 3)
print(f"[5] CreateLocalGame param3 = {rt.type_get_name(list_type).decode()}")
ListPS = rt.class_of_type(list_type)
opponents = ListPS.new()

own = ret_obj(rt, GSU.call("CreateAIOpponent", i32(0), enum(4), i32(0), enum(0), enum(0)))
own.call("set_UserName", "agent0")
opp = ret_obj(rt, GSU.call("CreateAIOpponent", i32(1), enum(7), i32(0), enum(0), enum(0)))
opponents.call("Add", opp)
print(f"[6] own={own}  opponents.Count={ret_i32(rt, opponents.call('get_Count'))}")

# ---- create the game --------------------------------------------------
state = ret_obj(rt, rt.invoke(m_create, None, [i32(gv), settings, own, opponents]))
print(f"[7] GameState = {state}")
print(f"    Version={ret_i32(rt, state.call('get_Version'))} "
      f"Seed={ret_i32(rt, state.call('get_Seed'))} "
      f"PlayerCount={ret_i32(rt, state.call('get_PlayerCount'))} "
      f"State={ret_i32(rt, state.call('get_CurrentState'))}")

# ---- generate the map -------------------------------------------------
GSU.call("GenerateMap", state)
mp = ret_obj(rt, state.call("get_Map"))
print(f"[8] Map = {mp}")
for f in ("width", "height", "Width", "Height"):
    try:
        print(f"    {f} = {mp.get(f, C.c_int32)}")
    except Il2CppError:
        pass
