"""Record black-box battle inputs/results and command flags from oracle states."""
import argparse
import ctypes as C
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "calib"))
from parity_cases import records
from oracle_fixture import Fixture, coords, u8, boolean, ret_obj, ret_i32, GL


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("trace")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out).resolve()
    f = None
    results = []
    for r, tiles, players, snap in records(Path(a.trace).resolve()):
        cmd = r.get("command", {})
        act = r["action_taken"]
        if cmd.get("action_type") != "AttackCommand" or act["action_type"] not in ("CommandExecute", "AttackAction"):
            continue
        if act["action_type"] == "AttackAction" and act.get("Animation_Native") != 1:
            continue
        origin,target = cmd["Origin"],cmd["Target"]
        at,dt = tiles[(origin["x"],origin["y"])],tiles[(target["x"],target["y"])]
        au,du = at.get("unit_details"),dt.get("unit_details")
        if not au or not du:
            continue
        if f is None:
            f = Fixture(snap)
            for tile in f.tiles:
                tile.call("SetUnit", None)
            ude = f.rt.cls(GL,"","UnitDataExtensions")
            bh = f.rt.cls(GL,"","BattleHelpers")
        for pid in {au["owner"],du["owner"]}:
            f.player(players[pid])
        f.tile(at)
        f.tile(dt)
        attacker = f.tiles[origin["y"]*f.width+origin["x"]].get_obj("<unit>k__BackingField")
        defender = f.tiles[target["y"]*f.width+target["x"]].get_obj("<unit>k__BackingField")
        stats = [[ret_i32(f.rt,ude.call(n,u,f.state)) for n in
                  ("GetAttack","GetDefence","GetMaxHealth","GetDefenceBonus","GetMovement")]
                 for u in (attacker,defender)]
        b = ret_obj(f.rt,bh.call("GetBattleResults",f.state,attacker,defender,boolean(False),boolean(False)))
        ptr = f.rt.object_unbox(b.ptr)
        battle = [C.c_int32.from_address(ptr).value,C.c_int32.from_address(ptr+4).value]
        ac = f.rt.cls(GL,"","AttackCommand").new(u8(cmd["PlayerId"]),attacker,coords(**target),argc=3)
        ac.call("Execute",f.state)
        flags = [bool(attacker.get(n,C.c_uint8)) for n in ("moved","attacked")]
        results.append({"seq":r["seq"],"game":r["game"],"type":act["action_type"],"stats":stats,
                        "battle":battle,"flags":flags,"attacker":au,"defender":du,
                        "attacker_tile":at,"defender_tile":dt,
                        "players":[players[au["owner"]],players[du["owner"]]],"action":act})
        f.tiles[origin["y"]*f.width+origin["x"]].call("SetUnit", None)
        f.tiles[target["y"]*f.width+target["x"]].call("SetUnit", None)
    out.write_text(json.dumps(results))
    print("battle queries",len(results))


if __name__ == "__main__":
    main()
