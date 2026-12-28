import sys, os, json
from pathlib import Path
PROJECT = str(Path(__file__).resolve().parents[1])   # the project root
sys.path.insert(0, PROJECT)
from polyheadless.runtime import Runtime

rt = Runtime()
GL, BB = "GameLogicAssembly.dll", "PolytopiaBackendBase.dll"

TOP = [
    (GL, "", "CommandType"), (GL, "", "ActionType"), (GL, "", "CityReward"),
    (GL, "", "RuinsReward"), (GL, "", "UnitEffect"), (GL, "", "TargetType"),
    (GL, "", "GridDirection"), (GL, "", "ImprovementEffect"),
    (GL, "", "DiplomacyRelationState"), (GL, "", "DiplomacyMessageType"),
    (GL, "", "CommandTriggerType"), (GL, "", "PlayerDataType"),
    (BB, "PolytopiaBackendBase.Common", "TribeType"),
    (BB, "PolytopiaBackendBase.Common", "SkinType"),
    (BB, "PolytopiaBackendBase.Game", "GameType"),
    (BB, "PolytopiaBackendBase.Game", "GameMode"),
    (BB, "PolytopiaBackendBase.Game", "MapPreset"),
    (BB, "PolytopiaBackendBase.Game", "BotDifficulty"),
    (BB, "PolytopiaBackendBase.Game", "CommandResult"),
]
NESTED = [
    (GL, "Polytopia.Data", "TechData", "Type"),
    (GL, "Polytopia.Data", "UnitData", "Type"),
    (GL, "Polytopia.Data", "ImprovementData", "Type"),
    (GL, "Polytopia.Data", "TerrainData", "Type"),
    (GL, "Polytopia.Data", "ResourceData", "Type"),
    (GL, "Polytopia.Data", "TaskData", "Type"),
    (GL, "Polytopia.Data", "UnitAbility", "Type"),
    (GL, "Polytopia.Data", "PlayerAbility", "Type"),
    (GL, "Polytopia.Data", "TribeAbility", "Type"),
    (GL, "Polytopia.Data", "ImprovementAbility", "Type"),
    (GL, "", "GameState", "State"),
]

out = {}
for asm, ns, name in TOP:
    try:
        out[name] = rt.enum_values(rt.cls(asm, ns, name))
    except Exception as e:
        out[name] = {"__error__": str(e)}
for asm, ns, outer, inner in NESTED:
    key = outer + "." + inner
    try:
        out[key] = rt.enum_values(rt.nested(rt.cls(asm, ns, outer), inner))
    except Exception as e:
        out[key] = {"__error__": str(e)}

dst = str(Path(PROJECT) / "dumps" / "enums.json")
json.dump(out, open(dst, "w"), indent=1)
for k, v in out.items():
    if "__error__" in v:
        print("  FAIL %-26s %s" % (k, v["__error__"][:70]))
    else:
        print("  %-26s %3d values" % (k, len(v)))
print("->", dst)
