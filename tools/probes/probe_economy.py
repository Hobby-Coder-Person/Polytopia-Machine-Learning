"""Black-box prices and population score losses on installed version 123."""
import json
import sys
from pathlib import Path
from oracle_fixture import Fixture, coords, enum, i32, u8, u16, ret_obj, ret_i32, GL
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "calib"))
from parity_cases import records

root = Path(__file__).resolve().parents[2]
snap = next(json.loads(l)["snapshot"] for l in (root/"traces/holdout_v22.jsonl").open() if json.loads(l)["kind"] == "init")
f = Fixture(snap)
f.hydrate({(t["x"],t["y"]):t for t in snap["map_grid"]},{p["id"]:p for p in snap["players"]})
dd = f.eng.gld.get_obj("diplomacyData")
player = f.match.player(1)
out = {"game_version":f.eng.game_version,"data_version":f.eng.data_version,"research":[],"embassy":[],"score":[]}
tiers = [(6,1),(7,2),(3,3)]
pd = snap["players"][0]
for literacy in (False,True):
    for cities in range(1,21):
        f.player({**pd,"cities":cities,"unlocked_technologies":[0,22] if literacy else [0]})
        for tech,tier in tiers:
            td = ret_obj(f.rt,f.eng.gld.call("GetTechData",enum(tech)))
            price = ret_i32(f.rt,f.eng.gld.call("GetTechPrice",td,player,f.state))
            out["research"].append({"cities":cities,"tier":tier,"literacy":literacy,"cost":price})
        out["embassy"].append({"cities":cities,"literacy":literacy,"count":0,"cost":ret_i32(f.rt,dd.call("GetEmbassyCostForPlayer",u8(1),f.state))})
for k in range(4):
    cost = ret_i32(f.rt,dd.call("GetEmbassyCostForPlayer",u8(1),f.state))
    # Multiple opponents require separate relations; use a fresh multiplayer fixture
    # in probe_rules for recorded growth costs instead of constructing invalid relations.
    if k == 0:
        action = f.rt.cls(GL,"","EstablishEmbassyAction").new(u8(1),u8(2),argc=2)
        action.call("Execute",f.state)
        out["embassy"].append({"cities":20,"literacy":True,"count":1,"cost":ret_i32(f.rt,dd.call("GetEmbassyCostForPlayer",u8(1),f.state))})
city_data = next(t for t in snap["map_grid"] if (t.get("improvement_details") or{}).get("type")==1 and t["owner"]==1)
tile = f.tiles[city_data["y"]*f.width+city_data["x"]]
score = f.rt.cls(GL,"","ScoreExtensions")
for level in range(1,7):
    for xp in range(-12,5):
        d = {**city_data,"improvement_details":{**city_data["improvement_details"],"level":level,"xp":xp,"growth":max(0,level*(level+1)//2-1+xp)}}
        f.tile(d)
        before = ret_i32(f.rt,score.call("CalculateImprovementScore",f.state,tile))
        action = f.rt.cls(GL,"","DecreasePopulationAction").new(u8(1),coords(d["x"],d["y"]),i32(0),argc=3)
        starscore = player.get("score", __import__("ctypes").c_uint32)
        action.call("Execute",f.state)
        after = player.get("score", __import__("ctypes").c_uint32)
        out["score"].append({"level":level,"xp":xp,"before_worth":before,"loss":(starscore-after)&0xffffffff})
(root/"reports/economy_probe.json").write_text(json.dumps(out,indent=2))
print("prices",out["research"][:6],"literacy",[r for r in out["research"] if r["literacy"]][:6])
print("embassy costs",sorted({(r["count"],r["cost"]) for r in out["embassy"]}))
print("population losses",out["score"][:17])
