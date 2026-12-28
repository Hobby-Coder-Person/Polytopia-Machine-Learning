"""Probe router transitions among land, ice, flooded tiles and algae."""
import ctypes as C
import json
from pathlib import Path
from oracle_fixture import Fixture, GL, ret_obj, enum, i32, u8
from polyheadless.runtime import ret_bool
root=Path(__file__).resolve().parents[2]
f=Fixture(json.loads((root/"reports/route_case_g2_16914.json").read_text()))
rt=f.rt;p=f.match.player(1);src=f.tiles[0];dst=f.tiles[1]
for t in (src,dst):
    t.call("SetUnit",None);t.set("owner",u8(1));t.call("SetExplored",u8(1),u8(1))
allowed=ret_obj(rt,f.eng.gld.call("GetUnlockedMovements",p));allowed.call("Clear")
for terrain in range(1,9):allowed.call("Add",ret_obj(rt,f.eng.gld.call("GetTerrainData",enum(terrain))))
box=ret_obj(rt,rt.cls(GL,"","PathFinderSettings").call("CreateRouterSettings",p,allowed,i32(123),f.state))
settings=(C.c_uint8*56).from_address(rt.object_unbox(box.ptr))
pf=rt.cls(GL,"","PathFinder")
def set_tile(t,terrain,effect,port):
    t.set("terrain",enum(terrain));effects=t.get_obj("effects");effects.call("Clear")
    if effect is not None:effects.call("Add",enum(effect))
    if port:
        imp=f.improvement_cls.new();imp.set("type",enum(8));f.roots.append(imp);t.call("SetImprovement",imp)
    else:t.call("SetImprovement",None)
out=[]
for tribe in (2,3,16,17):
    p.set("tribe",enum(tribe))
    for st,se in ((3,None),(3,1),(6,None),(1,None),(7,None)):
        for sp in (False,True):
            set_tile(src,st,se,sp)
            for dt,de in ((1,None),(1,1),(1,4),(2,None),(3,None),(3,1),(7,None)):
                for dp in (False,True):
                    set_tile(dst,dt,de,dp)
                    out.append({"tribe":tribe,"from":[st,se,sp],"to":[dt,de,dp],"accessible":ret_bool(rt,pf.call("IsTileAccessible",dst,src,settings))})
(root/"reports/route_access_probe.json").write_text(json.dumps(out,indent=2))
print("queries",len(out))
for row in out:
    if row["tribe"]==17 and row["to"][0]==1 and row["from"][0]==3:
        print(row)
