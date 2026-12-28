import sys, os, ctypes as C
from pathlib import Path
PROJECT = str(Path(__file__).resolve().parents[2])   # the project root
sys.path.insert(0, PROJECT)
from polyheadless.runtime import (Runtime, Obj, i32, u8, u32, enum, boolean, out,
                                  ret_i32, ret_u8, ret_u32, ret_bool, ret_obj,
                                  Il2CppError)
ROOT = PROJECT
GL = "GameLogicAssembly.dll"
rt = Runtime()
VM = rt.cls(GL, "", "VersionManager")
gv = ret_i32(rt, VM.call("get_GameVersion"))
gldv = ret_i32(rt, VM.call("get_GameLogicDataVersion"))
gld = rt.cls(GL, "Polytopia.Data", "GameLogicData").new()
gld.call("Parse", open(os.path.join(ROOT, "gamedata", f"GameLogicData{gldv}.json"),
                       encoding="utf-8-sig").read())
PDM = rt.cls(GL, "", "PolytopiaDataManager")
PDM.sset("currentVersion", gld)
PDM.sget_obj("gameLogicDatas").call("set_Item", i32(gldv), gld)

GSU = rt.cls(GL, "", "GameStateUtils")
settings = rt.cls(GL, "", "GameSettings").new()
settings.call("ApplyGameTypeDefaults", enum(0), enum(2))
settings.call("set_MapSize", i32(11)); settings.call("set_OpponentCount", i32(1))
settings.set("mapPreset", C.c_int32(3))
m_create = GSU.method("CreateLocalGame", 4)
opponents = rt.class_of_type(rt.method_get_param(m_create, 3)).new()
own = ret_obj(rt, GSU.call("CreateAIOpponent", i32(0), enum(4), i32(0), enum(0), enum(0)))
opponents.call("Add", ret_obj(rt, GSU.call("CreateAIOpponent", i32(1), enum(7), i32(0), enum(0), enum(0))))
state = ret_obj(rt, rt.invoke(m_create, None, [i32(gv), settings, own, opponents]))
GSU.call("GenerateMap", state)

print("A. state.GameLogicData =", ret_obj(rt, state.call("get_GameLogicData")))
print("B. mockedGameLogicData =", state.get_obj("mockedGameLogicData"))

am = rt.cls(GL, "", "ActionManager").new(state)
e = out()
print("C. StartMatch ok =", ret_bool(rt, am.call(
    "ExecuteCommand", rt.cls(GL, "", "StartMatchCommand").new(u8(0)), e)))

mp = ret_obj(rt, state.call("get_Map"))
tiles = ret_obj(rt, mp.call("get_Tiles"))
n = rt.array_length(tiles.ptr)
arr = C.cast(tiles.ptr + 0x20, C.POINTER(C.c_void_p))
caps, units, owned = [], 0, 0
for i in range(n):
    t = Obj(rt, arr[i])
    if t.get("capitalOf", C.c_uint8):
        caps.append((i, t.get("capitalOf", C.c_uint8)))
    if t.get("<unit>k__BackingField", C.c_void_p):
        units += 1
    if t.get("owner", C.c_uint8):
        owned += 1
print(f"D. tiles={n} capitals={caps} unitsOnMap={units} ownedTiles={owned}")

ps = out()
state.call("TryGetPlayer", u8(0), ps,
           method=state.cls.method_matching("TryGetPlayer", 2, ["Byte", None]))
player = Obj(rt, ps.value)
print("E. player0 =", player, "id =", ret_u8(rt, player.call("get_Id")),
      "tribe =", player.get("tribe", C.c_int32))

AIState_off = rt.field_get_offset(player.cls.field("aiState"))
print("F. aiState offset =", hex(AIState_off))
for f, o in (("missions", 0x18), ("hitList", 0x20), ("blockedTiles", 0x28),
             ("playerMilitaryStats", 0x30), ("upgradeableCities", 0x78)):
    v = C.c_void_p.from_address(player.ptr + AIState_off + o - 0x10).value
    print(f"   aiState.{f:<20} = {v}")

AI = rt.cls(GL, "", "AI")
print("G. AI.isEnabled =", AI.sget_raw("isEnabled", C.c_uint8))
AI.sset("isEnabled", boolean(True))
try:
    AI.call("AnalyzeSituation", state, player)
    print("H. AnalyzeSituation OK")
except Il2CppError as ex:
    print("H. AnalyzeSituation FAILED:", str(ex).splitlines()[0])
    AIState = rt.cls(GL, "", "AIState")
    rt.invoke(AIState.method("Clear", 0), player.ptr + AIState_off, [])
    print("   called AIState.Clear()")
    for f, o in (("missions", 0x18), ("hitList", 0x20), ("blockedTiles", 0x28)):
        v = C.c_void_p.from_address(player.ptr + AIState_off + o - 0x10).value
        print(f"   aiState.{f:<20} = {v}")
    AI.call("AnalyzeSituation", state, player)
    print("H2. AnalyzeSituation OK after Clear")

cmd = ret_obj(rt, AI.call("GetMove", state, player, enum(0)))
print("I. AI.GetMove ->", cmd)
