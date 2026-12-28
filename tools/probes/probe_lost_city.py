"""Original-engine lost-city cases across tribes, seeds, terrain and map edges."""
import ctypes as C
import json
from pathlib import Path
from oracle_fixture import Fixture,GL,ret_obj,i32,enum,u8,coords,boolean
from polyheadless.oracle import Oracle
root=Path(__file__).resolve().parents[2]
with (root/"traces/holdout_v22.jsonl").open() as stream:
    for line in stream:
        row=json.loads(line)
        if row["kind"]=="init":snapshot=row["snapshot"];break
f=Fixture(snapshot);rt=f.rt;oracle=Oracle(f.eng)
output=root/"polysharp/tests/fixtures/lost_city.jsonl"
with output.open("w",encoding="utf-8") as out:
    count=0
    for tribe in range(2,18):
        f.match.player(1).set("tribe",enum(tribe))
        continent=rt.cls(GL,"","WorldContinent").new();f.roots.append(continent)
        continent.call("SetPlayer",f.match.player(1),i32(123),boolean(False))
        for seed in (17,90001,61003):
            rng=rt.cls(GL,"","XXHash").new(i32(seed),argc=1);f.roots.append(rng);f.state.set("randomHash",rng)
            f.state.call("set_Seed",i32(seed))
            for terrain in (1,2,3,4,5,6,7):
                center=(0,0) if seed==17 else (5,5)
                for tile in f.tiles:
                    tile.set("terrain",enum(terrain));tile.set("altitude",i32(-2 if terrain==2 else -1 if terrain==1 else 1))
                    tile.set("owner",u8(0));tile.set("climate",enum(tribe));tile.set("continent",continent)
                    tile.call("SetResource",None);tile.call("SetImprovement",None)
                    tile.call("SetUnit",None);tile.get_obj("effects").call("Clear")
                before=[oracle.tile_dict(t.ptr,f.width) for t in f.tiles]
                action=rt.cls(GL,"","ExamineRuinsAction").new(u8(1),enum(9),coords(*center),argc=3)
                action.call("Execute",f.state)
                after=[oracle.tile_dict(t.ptr,f.width) for t in f.tiles]
                out.write(json.dumps({"seed":seed,"tribe":tribe,"width":f.width,"center":center,"before":before,"after":after})+"\n")
                count+=1
print("saved",count,"cases",output)
