"""Query installed-engine rules on selected recorded pre-action states."""
import argparse
import ctypes as C
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "calib"))
from parity_cases import records
from oracle_fixture import Fixture, coords, i32, u8, u16, u32, enum, boolean, ret_obj, ret_i32, GL
from polyheadless.oracle import Oracle


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("trace")
    ap.add_argument("--seq", type=int, nargs="+", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--game",type=int)
    a = ap.parse_args()
    output = Path(a.out).resolve()
    f = None
    results = []
    with Path(a.trace).open(encoding="utf-8") as stream:
        settings = json.loads(next(stream))
    for r, tiles, players, snapshot in records(Path(a.trace).resolve()):
        if r["seq"] not in a.seq:
            continue
        if a.game is not None and r["game"] != a.game:
            continue
        if f is None:
            f = Fixture(snapshot, settings)
            oracle = Oracle(f.eng)
        f.hydrate(tiles, players)
        rt = f.rt
        act = r["action_taken"]
        result = {"seq": r["seq"], "type": act["action_type"]}
        print(r["seq"], act["action_type"], flush=True)
        if act["action_type"] == "UpdateRoutesAction":
            PFS = rt.cls(GL, "", "PathFinderSettings")
            PF = rt.cls(GL, "", "PathFinder")
            get_path = PF.method_matching("GetPath", 5, ["MapData", None, None, None, "PathFinderSettings"])
            result["pairs"] = []
            gd = json.loads(Path(__file__).resolve().parents[2].joinpath("gamedata/GameLogicData28.json").read_text())
            openers = {i["idx"]: i for i in gd["improvementData"].values() if i.get("routes")}
            for pid, pd in players.items():
                pl = f.match.player(pid)
                if pid == 255:
                    continue
                allowed = ret_obj(rt, f.eng.gld.call("GetUnlockedMovements", pl))
                boxed = ret_obj(rt, PFS.call("CreateRouterSettings", pl, allowed, i32(123), f.state))
                settings = (C.c_uint8 * 56).from_buffer_copy((C.c_uint8 * 56).from_address(rt.object_unbox(boxed.ptr)))
                nodes = [(k, t) for k, t in tiles.items() if t["owner"] == pid and
                         (t.get("improvement_details") or {}).get("type") in openers]
                nodes.sort(key=lambda x: (x[0][1], x[0][0]))
                for i, (src, st) in enumerate(nodes):
                    for dst, dt in nodes[i+1:]:
                        imp = openers[st["improvement_details"]["type"]]
                        path = ret_obj(rt, rt.invoke(get_path, None, [f.map, coords(*src), coords(*dst), i32(imp.get("range", 0)), settings]))
                        result["pairs"].append({"pid": pid, "from": src, "to": dst,
                                                "range": imp.get("range", 0),
                                                "path": oracle.read_list(path.ptr) if path else None})
            update = rt.cls(GL, "", "UpdateRoutesAction").new(u8(act["PlayerId"]), argc=1)
            update.call("Execute", f.state)
            route_list = update.get_obj("newRoutePathTiles")
            result["ordered_route_tiles"] = []
            for i in range(ret_i32(rt,route_list.call("get_Count"))):
                tile = ret_obj(rt,route_list.call("get_Item",i32(i)))
                ptr = tile._faddr("coordinates")
                result["ordered_route_tiles"].append([C.c_int32.from_address(ptr).value,C.c_int32.from_address(ptr+4).value])
            after = oracle.snapshot(f.match)
            truth = dict(tiles)
            truth.update({(t["x"], t["y"]): t for t in r["map_delta"]})
            result["fixture_route_diff"] = [(t["x"], t["y"]) for t in after["map_grid"]
                                            if t["water_route"] != truth[(t["x"], t["y"])]["water_route"]]
        elif act["action_type"] in ("AttackAction", "CommandExecute", "InfiltrationRewardAction"):
            cmd = r["command"]
            if "Origin" in cmd:
                def unit_at(c):
                    return f.tiles[c["y"]*f.width+c["x"]].get_obj("<unit>k__BackingField")
                attacker = unit_at(cmd["Origin"])
                defender = unit_at(cmd["Target"])
                ude = rt.cls(GL, "", "UnitDataExtensions")
                if attacker and defender:
                    result["stats"] = {}
                    for role, u in [("attacker", attacker), ("defender", defender)]:
                        result["stats"][role] = {}
                        for name in ("GetAttack", "GetDefence", "GetMaxHealth", "GetDefenceBonus", "GetMovement"):
                            try:
                                result["stats"][role][name] = ret_i32(rt, ude.call(name, u, f.state))
                            except Exception as ex:
                                result["stats"][role][name] = str(ex)
                    battle = ret_obj(rt, rt.cls(GL, "", "BattleHelpers").call("GetBattleResults", f.state,
                                attacker, defender, boolean(False), boolean(False)))
                    p = rt.object_unbox(battle.ptr)
                    result["battle"] = [C.c_int32.from_address(p).value, C.c_int32.from_address(p+4).value,
                                          bool(C.c_uint8.from_address(p+8).value)]
                    simple = ret_obj(rt, rt.cls(GL, "", "BattleHelpers").call("GetBattleResults", f.state,
                                attacker, defender, boolean(False), boolean(True)))
                    sp = rt.object_unbox(simple.ptr)
                    result["simple_battle"] = [C.c_int32.from_address(sp).value, C.c_int32.from_address(sp+4).value]
                    if act["action_type"] == "CommandExecute":
                        ac = rt.cls(GL, "", "AttackCommand").new(u8(cmd["PlayerId"]), attacker,
                                                               coords(**cmd["Target"]), argc=3)
                        ac.call("Execute", f.state)
                        result["command_flags"] = {"moved": attacker.get("moved", C.c_uint8),
                                                   "attacked": attacker.get("attacked", C.c_uint8)}
            if act["action_type"] == "InfiltrationRewardAction":
                ud = ret_obj(rt, rt.cls(GL, "", "UnitDataExtensions").call("GetInfiltrationAttackUnitState",
                                 coords(**act["Coordinates"]), u8(act["PlayerId"]), f.state))
                result["infiltration_attacker"] = oracle.unit_dict(ud.ptr) if ud else None
        elif act["action_type"] == "EstablishEmbassyAction":
            dd = f.eng.gld.get_obj("diplomacyData")
            result["cost"] = ret_i32(rt, dd.call("GetEmbassyCostForPlayer", u8(act["PlayerId"]), f.state))
        elif act["action_type"] == "BuildAction" and act.get("Type_Native") == 48:
            t = f.tiles[act["Coordinates"]["y"]*f.width+act["Coordinates"]["x"]]
            result["bridge_direction"] = ret_i32(rt, t.call("GetPossibleBridgeDirection", f.state, f.match.player(act["PlayerId"])))
        elif act["action_type"] == "ExamineRuinsAction":
            f.state.call("set_Seed",i32(snapshot["world_seed"]))
            rng = rt.cls(GL,"","XXHash").new(i32(snapshot["world_seed"]),argc=1)
            f.roots.append(rng)
            f.state.set("randomHash",rng)
            ruins = rt.cls(GL,"","ExamineRuinsAction").new(u8(act["PlayerId"]),enum(act["Reward_Native"]),coords(**act["Coordinates"]),argc=3)
            ruins.call("Execute",f.state)
            after = oracle.snapshot(f.match)
            truth = dict(tiles)
            truth.update({(t["x"],t["y"]):t for t in r["map_delta"]})
            result["changes"] = [t for t in after["map_grid"] if t != tiles[(t["x"],t["y"])]]
            result["fixture_diff"] = [{"x":t["x"],"y":t["y"],"fields":[key for key in truth[(t["x"],t["y"])] if t.get(key)!=truth[(t["x"],t["y"])][key]]} for t in after["map_grid"] if t != truth[(t["x"],t["y"])]]
        results.append(result)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(results, indent=2))
    print(json.dumps([{k:v for k,v in result.items() if k not in ("pairs", "ordered_route_tiles")} for result in results]))


if __name__ == "__main__":
    main()
