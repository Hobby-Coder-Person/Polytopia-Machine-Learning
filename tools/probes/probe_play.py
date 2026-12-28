"""Drive a full headless match: start it, then let the built-in AI play both sides."""
import sys, os, time, ctypes as C
from pathlib import Path
PROJECT = str(Path(__file__).resolve().parents[2])   # the project root
sys.path.insert(0, PROJECT)
from polyheadless.runtime import (Runtime, Obj, i32, u8, u32, enum, boolean, out,
                                  ret_i32, ret_u8, ret_u32, ret_bool, ret_str,
                                  ret_obj, Il2CppError)

ROOT = PROJECT
GL = "GameLogicAssembly.dll"
rt = Runtime()

VM = rt.cls(GL, "", "VersionManager")
gv = ret_i32(rt, VM.call("get_GameVersion"))
gldv = ret_i32(rt, VM.call("get_GameLogicDataVersion"))

GameLogicData = rt.cls(GL, "Polytopia.Data", "GameLogicData")
gld = GameLogicData.new()
gld.call("Parse", open(os.path.join(ROOT, "gamedata", f"GameLogicData{gldv}.json"),
                       encoding="utf-8-sig").read())
PDM = rt.cls(GL, "", "PolytopiaDataManager")
PDM.sset("currentVersion", gld)
PDM.sget_obj("gameLogicDatas").call("set_Item", i32(gldv), gld)

GameSettings = rt.cls(GL, "", "GameSettings")
GSU = rt.cls(GL, "", "GameStateUtils")
AI = rt.cls(GL, "", "AI")
ActionManager = rt.cls(GL, "", "ActionManager")
StartMatchCommand = rt.cls(GL, "", "StartMatchCommand")
EndTurnCommand = rt.cls(GL, "", "EndTurnCommand")

settings = GameSettings.new()
settings.call("ApplyGameTypeDefaults", enum(0), enum(2))   # SinglePlayer / Domination
settings.call("set_MapSize", i32(11))
settings.call("set_OpponentCount", i32(1))
settings.call("set_Difficulty", enum(1))
settings.set("mapPreset", C.c_int32(3))

m_create = GSU.method("CreateLocalGame", 4)
ListPS = rt.class_of_type(rt.method_get_param(m_create, 3))
opponents = ListPS.new()
own = ret_obj(rt, GSU.call("CreateAIOpponent", i32(0), enum(4), i32(0), enum(0), enum(0)))
opp = ret_obj(rt, GSU.call("CreateAIOpponent", i32(1), enum(7), i32(0), enum(0), enum(0)))
opponents.call("Add", opp)

state = ret_obj(rt, rt.invoke(m_create, None, [i32(gv), settings, own, opponents]))
GSU.call("GenerateMap", state)
mp = ret_obj(rt, state.call("get_Map"))
print("map %dx%d, players=%d, ready=%s" % (
    ret_i32(rt, mp.call("get_Width")), ret_i32(rt, mp.call("get_Height")),
    ret_i32(rt, state.call("get_PlayerCount")),
    ret_bool(rt, GSU.call("IsReadyToStart", state))))

AI.sset("isEnabled", boolean(True))
am = ActionManager.new(state)

err = out()
ok = ret_bool(rt, am.call("ExecuteCommand", StartMatchCommand.new(u8(0)), err))
print("StartMatch -> ok=%s err=%r  state=%d turn=%d" % (
    ok, rt.to_str(err.value), ret_i32(rt, state.call("get_CurrentState")),
    ret_u32(rt, state.call("get_CurrentTurn"))))

# ---- play loop --------------------------------------------------------
t0 = time.time()
cmds = 0
MAX_CMDS = 40000
winner = out()
while cmds < MAX_CMDS:
    if ret_i32(rt, state.call("get_CurrentState")) == 4:      # Ended
        break
    pidx = ret_u8(rt, state.call("get_CurrentPlayerIndex"))
    ps = out()
    if not ret_bool(rt, state.call("TryGetPlayer", u8(pidx), ps,
                                   method=state.cls.method_matching(
                                       "TryGetPlayer", 2, ["Byte", None]))):
        print("no player", pidx); break
    player = Obj(rt, ps.value)
    cmd = ret_obj(rt, AI.call("GetMove", state, player, enum(0)))
    if cmd is None:
        cmd = ret_obj(rt, AI.call("EndCommand", state, player))
    if cmd is None:
        cmd = EndTurnCommand.new(u8(pidx))
    err = out()
    ok = ret_bool(rt, am.call("ExecuteCommand", cmd, err))
    if not ok:
        print("REJECTED %s: %s" % (cmd.cls.name, rt.to_str(err.value)))
        ok2 = ret_bool(rt, am.call("ExecuteCommand", EndTurnCommand.new(u8(pidx)), out()))
        if not ok2:
            break
    cmds += 1
    if cmds % 2000 == 0:
        print("  %6d cmds  turn=%d  state=%d  %.1f cmd/s" % (
            cmds, ret_u32(rt, state.call("get_CurrentTurn")),
            ret_i32(rt, state.call("get_CurrentState")), cmds / (time.time() - t0)))

dt = time.time() - t0
print("\nfinished: %d commands in %.2fs (%.0f cmd/s)" % (cmds, dt, cmds / dt))
print("turn=%d state=%d" % (ret_u32(rt, state.call("get_CurrentTurn")),
                            ret_i32(rt, state.call("get_CurrentState"))))
w = out()
if ret_bool(rt, state.call("TryGetWinner", w)):
    wp = Obj(rt, w.value)
    print("winner: id=%d score=%d cities=%d" % (
        ret_u8(rt, wp.call("get_Id")), wp.get("score", C.c_uint32),
        wp.get("cities", C.c_int32)))
