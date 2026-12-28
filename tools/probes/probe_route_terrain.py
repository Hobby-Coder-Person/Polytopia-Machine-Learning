"""Measure tile terrain matching with flood and algae effects."""
import ctypes as C
import json
from pathlib import Path
from oracle_fixture import Fixture, enum, ret_obj, i32, GL
from polyheadless.runtime import ret_bool
root=Path(__file__).resolve().parents[2]
snap=json.loads((root/"reports/route_case_g2_16914.json").read_text())
f=Fixture(snap);rt=f.rt;t=f.tiles[0]
allowed=ret_obj(rt,f.eng.gld.call("GetUnlockedMovements",f.match.player(15)))
effects=t.get_obj("effects")
out=[]
for terrain in range(1,9):
    t.set("terrain",enum(terrain))
    for effect in (None,1,4):
        effects.call("Clear")
        if effect is not None:effects.call("Add",enum(effect))
        matches=[]
        for permitted in range(1,9):
            allowed.call("Clear")
            allowed.call("Add",ret_obj(rt,f.eng.gld.call("GetTerrainData",enum(permitted))))
            if ret_bool(rt,t.call("matchesAnyTerrain",allowed)):matches.append(permitted)
        out.append({"terrain":terrain,"effect":effect,"wetland":ret_bool(rt,t.call("IsWetland")),"water":ret_bool(rt,t.call("get_IsWater")),"matches":matches})
(root/"reports/route_terrain_probe.json").write_text(json.dumps(out,indent=2))
print(json.dumps(out))
