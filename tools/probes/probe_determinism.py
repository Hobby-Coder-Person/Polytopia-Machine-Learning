import sys, os, ctypes as C
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from polyheadless.game import Engine, GL
from polyheadless.runtime import (Obj, i32, u8, u32, enum, boolean, out,
                                  ret_i32, ret_u32, ret_bool, ret_obj)

eng = Engine(); rt = eng.rt
GSU, MS = eng.GameStateUtils, "mscorlib.dll"
Random = rt.cls(MS, "System", "Random")
MapGenerator = rt.cls(GL, "", "MapGenerator")

print("MapGenerator.Generate params:")
for argc in (4,):
    m = MapGenerator.method("Generate", argc)
    print("  ", [rt.type_get_name(rt.method_get_param(m, i)).decode()
                 for i in range(argc)])
m = MapGenerator.method("GenerateWithSeed", 4)
print("MapGenerator.GenerateWithSeed params:")
print("  ", [rt.type_get_name(rt.method_get_param(m, i)).decode() for i in range(4)])


def terrain_sig(match):
    return tuple((t["terrain"], t["owner"], t["capitalOf"])
                 for t in match.tiles_raw())


print("\n-- A. GameStateUtils.GenerateMap with same GameState.Seed --")
sigs = []
for rep in range(3):
    mt = eng.new_match(opponents=1, map_size=11, seed=1234)
    sigs.append(hash(terrain_sig(mt)))
    print("   rep%d mapsig=%d stateSeed=%d" % (
        rep, sigs[-1], ret_i32(rt, mt.state.call("get_Seed"))))
print("   identical:", len(set(sigs)) == 1)

print("\n-- B. seeding GameStateUtils.utilityRng too --")
sigs = []
for rep in range(3):
    GSU.sset("utilityRng", Random.new(i32(1234), argc=1))
    mt = eng.new_match(opponents=1, map_size=11, seed=1234)
    sigs.append(hash(terrain_sig(mt)))
    print("   rep%d mapsig=%d" % (rep, sigs[-1]))
print("   identical:", len(set(sigs)) == 1)

print("\n-- C. explicit MapGenerator.GenerateWithSeed --")
sigs = []
for rep in range(3):
    GSU.sset("utilityRng", Random.new(i32(1234), argc=1))
    mt = eng.new_match(opponents=1, map_size=11, seed=1234, generate_map=False)
    gen = MapGenerator.new()
    settings = ret_obj(rt, ret_obj(rt, mt.state.call("get_Settings")).call(
        "GetMapGeneratorSettings"))
    rt.invoke(m, gen, [i32(1234), mt.state, settings, None])
    sigs.append(hash(terrain_sig(mt)))
    print("   rep%d mapsig=%d" % (rep, sigs[-1]))
print("   identical:", len(set(sigs)) == 1)

print("\n-- D. AI determinism on an identical state --")
blobs = []
for rep in range(3):
    GSU.sset("utilityRng", Random.new(i32(99), argc=1))
    mt = eng.new_match(opponents=1, map_size=11, seed=1234, generate_map=False)
    gen = MapGenerator.new()
    st = ret_obj(rt, ret_obj(rt, mt.state.call("get_Settings")).call(
        "GetMapGeneratorSettings"))
    rt.invoke(m, gen, [i32(1234), mt.state, st, None])
    mt.start()
    n = 0
    while not mt.is_over and mt.turn < 15:
        mt.step_ai(); n += 1
        if n > 4000: break
    blobs.append((mt.state_hash(), n))
    print("   rep%d hash=%d cmds=%d" % (rep, blobs[-1][0], n))
print("   identical:", len(set(blobs)) == 1)
