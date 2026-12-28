using System.Text.Json;

namespace Polysharp.Core.IO;

/// <summary>
/// Read-only view of the game-logic database (the GameLogicData TextAsset the
/// user extracts from their own install). Only the tables the action
/// executors need: unit health/cost and improvement cost/production.
/// </summary>
public sealed class GameLogicData
{
    public Dictionary<int,JsonElement> RawUnits { get; }=new();
    public Dictionary<int,JsonElement> RawImprovements { get; }=new();
    public Dictionary<int,JsonElement> RawTechs { get; }=new();
    public Dictionary<int,JsonElement> RawTribes { get; }=new();
    public Dictionary<string,int> UnitIds { get; }=new();
    public Dictionary<string,int> ImprovementIds { get; }=new();
    public Dictionary<string,int> TechIds { get; }=new();
    public sealed record CombatStats(int Attack, int Defence, int Movement, int Range);
    public Dictionary<int, CombatStats> UnitCombat { get; } = new();
    public Dictionary<int, Dictionary<int, int>> TechDefenceBonuses { get; } = new();
    public Dictionary<int, int> TechTiers { get; } = new();
    public HashSet<int> LiteracyTechs { get; } = new();
    public float EmbassyTechPriceMultiplier { get; private set; } = 0.5f;
    /// <summary>unit type id → (maxHp aka health, cost, promotionLimit, hasEscape).</summary>
    public Dictionary<int, (int Health, int Cost, int PromotionLimit, bool Escape)> Units { get; } = new();

    /// <summary>unit type id → its gamedata unitAbilities.</summary>
    public Dictionary<int, HashSet<string>> UnitAbilities { get; } = new();

    /// <summary>improvement type id → (cost, baseScore, consumedByUse).</summary>
    public Dictionary<int, (int Cost, int BaseScore, bool Consumed)> Improvements { get; } = new();

    /// <summary>improvement type id → its gamedata improvementAbilities.</summary>
    public Dictionary<int, HashSet<string>> ImprovementAbilities { get; } = new();

    /// <summary>Route openers (port, outpost, atoll...): improvement type id → (route terrain ids, range).</summary>
    public Dictionary<int, (HashSet<int> Terrain, int Range)> RouteOpeners { get; } = new();

    /// <summary>tech id → terrain ids whose movement it unlocks.</summary>
    public Dictionary<int, HashSet<int>> TechMovementUnlocks { get; } = new();

    /// <summary>terrain name → terrain id.</summary>
    public Dictionary<string, int> TerrainIds { get; } = new();

    /// <summary>tribe id → its gamedata tribeAbilities (e.g. aquarion: flooded).</summary>
    public Dictionary<int, HashSet<string>> TribeAbilities { get; } = new();
    public Dictionary<int, Dictionary<int, int>> TribeImprovementOverrides { get; } = new();

    /// <summary>improvement type id → tile effects its "creates" list adds (TileData.EffectType values).</summary>
    public Dictionary<int, List<int>> ImprovementCreatesEffects { get; } = new();

    /// <summary>improvement type id → terrain its "creates" list turns the tile into (clear/burn/grow forest).</summary>
    public Dictionary<int, int> ImprovementCreatesTerrain { get; } = new();
    /// <summary>improvement type id → the resource it must be built on (mine: metal, farm: crop, fungi: spores).</summary>
    public Dictionary<int, int> ImprovementRequiresResource { get; } = new();

    /// <summary>improvement type id → resource its "creates" list places alongside a terrain change.</summary>
    public Dictionary<int, int> ImprovementCreatesResource { get; } = new();

    /// <summary>resource name → resource id.</summary>
    public Dictionary<string, int> ResourceIds { get; } = new();
    public Dictionary<int, HashSet<int>> ResourceTerrain { get; } = new();
    public List<int> ResourceOrder { get; } = new();
    public Dictionary<int, Dictionary<int, float>> TribeResourceModifiers { get; } = new();

    /// <summary>TileData.EffectType by gamedata name (read from the engine enum).</summary>
    public static readonly Dictionary<string, int> TileEffectIds = new()
    {
        ["flooded"] = 1, ["swamped"] = 2, ["tentacle"] = 3, ["algae"] = 4, ["foam"] = 5,
    };

    public static GameLogicData Load(string path)
    {
        using var doc = JsonDocument.Parse(File.ReadAllText(path));
        var data = new GameLogicData();
        void ReadRaw(string table,Dictionary<int,JsonElement> values,Dictionary<string,int>? names=null)
        {
            foreach(var entry in doc.RootElement.GetProperty(table).EnumerateObject())
                if(entry.Value.TryGetProperty("idx",out var index))
                {
                    values[index.GetInt32()]=entry.Value.Clone();
                    if(names is not null) names[entry.Name]=index.GetInt32();
                }
        }
        ReadRaw("unitData",data.RawUnits,data.UnitIds);
        ReadRaw("improvementData",data.RawImprovements,data.ImprovementIds);
        ReadRaw("techData",data.RawTechs,data.TechIds);
        ReadRaw("tribeData",data.RawTribes);
        if (doc.RootElement.TryGetProperty("diplomacyData", out var diplomacy)
            && diplomacy.TryGetProperty("embassyTechPriceMultiplier", out var priceMultiplier))
            data.EmbassyTechPriceMultiplier = priceMultiplier.GetSingle();

        foreach (var terrain in doc.RootElement.GetProperty("terrainData").EnumerateObject())
            if (terrain.Value.TryGetProperty("idx", out var ti))
                data.TerrainIds[terrain.Name] = ti.GetInt32();

        foreach (var res in doc.RootElement.GetProperty("resourceData").EnumerateObject())
            if (res.Value.TryGetProperty("idx", out var ri))
            {
                data.ResourceIds[res.Name] = ri.GetInt32();
                data.ResourceOrder.Add(ri.GetInt32());
                data.ResourceTerrain[ri.GetInt32()] = res.Value.TryGetProperty("resourceTerrainRequirements",out var required)
                    ? required.EnumerateArray().Select(x => data.TerrainIds[x.GetString()!]).ToHashSet() : new();
            }

        foreach (var tribe in doc.RootElement.GetProperty("tribeData").EnumerateObject())
        {
            if (!tribe.Value.TryGetProperty("idx", out var trIdx)) continue;
            var ab = new HashSet<string>();
            if (tribe.Value.TryGetProperty("tribeAbilities", out var ta) && ta.ValueKind == JsonValueKind.Array)
                foreach (var x in ta.EnumerateArray())
                    if (x.ValueKind == JsonValueKind.String) ab.Add(x.GetString()!);
            data.TribeAbilities[trIdx.GetInt32()] = ab;
            var overrides = new Dictionary<int, int>();
            if (tribe.Value.TryGetProperty("improvementOverrides", out var io))
                foreach (var item in io.EnumerateObject())
                    overrides[doc.RootElement.GetProperty("improvementData").GetProperty(item.Name).GetProperty("idx").GetInt32()] =
                        doc.RootElement.GetProperty("improvementData").GetProperty(item.Value.GetString()!).GetProperty("idx").GetInt32();
            data.TribeImprovementOverrides[trIdx.GetInt32()] = overrides;
            var modifiers = new Dictionary<int,float>();
            if (tribe.Value.TryGetProperty("resourceModifier",out var resourceModifiers))
                foreach (var item in resourceModifiers.EnumerateObject())
                    modifiers[data.ResourceIds[item.Name]] = item.Value.GetSingle();
            data.TribeResourceModifiers[trIdx.GetInt32()] = modifiers;
        }

        foreach (var tech in doc.RootElement.GetProperty("techData").EnumerateObject())
        {
            if (!tech.Value.TryGetProperty("idx", out var techIdx)) continue;
            var id = techIdx.GetInt32();
            data.TechTiers[id] = tech.Value.TryGetProperty("cost", out var tier) ? tier.GetInt32() : 0;
            if (tech.Value.TryGetProperty("abilityUnlocks", out var abilities)
                && abilities.EnumerateArray().Any(a => a.GetString() == "literacy")) data.LiteracyTechs.Add(id);
            var bonuses = new Dictionary<int, int>();
            if (tech.Value.TryGetProperty("defenceBonusUnlocks", out var db))
                foreach (var b in db.EnumerateObject())
                    if (data.TerrainIds.TryGetValue(b.Name, out var terrainId)) bonuses[terrainId] = b.Value.GetInt32();
            data.TechDefenceBonuses[id] = bonuses;
            var unlocks = new HashSet<int>();
            if (tech.Value.TryGetProperty("movementUnlocks", out var mu) && mu.ValueKind == JsonValueKind.Object)
                foreach (var m in mu.EnumerateObject())
                    if (data.TerrainIds.TryGetValue(m.Name, out var tid))
                        unlocks.Add(tid);
            data.TechMovementUnlocks[techIdx.GetInt32()] = unlocks;
        }

        foreach (var unit in doc.RootElement.GetProperty("unitData").EnumerateObject())
        {
            var e = unit.Value;
            var idx = e.TryGetProperty("idx", out var i) ? i.GetInt32() : -1;
            if (idx < 0) continue;
            var health = e.TryGetProperty("health", out var h) ? h.GetInt32() : 0;
            var cost = e.TryGetProperty("cost", out var c) ? c.GetInt32() : 0;
            var promo = e.TryGetProperty("promotionLimit", out var pl) ? pl.GetInt32() : 0;
            // 'escape' (rider family): attacking does not consume the unit's
            // movement — moved stays false after its own attack.
            var abilities = new HashSet<string>();
            if (e.TryGetProperty("unitAbilities", out var ab) && ab.ValueKind == JsonValueKind.Array)
                foreach (var x in ab.EnumerateArray())
                    if (x.ValueKind == JsonValueKind.String)
                        abilities.Add(x.GetString()!);
            data.UnitAbilities[idx] = abilities;
            data.UnitCombat[idx] = new CombatStats(
                e.TryGetProperty("attack", out var attack) ? attack.GetInt32() : 0,
                e.TryGetProperty("defence", out var defence) ? defence.GetInt32() : 0,
                e.TryGetProperty("movement", out var movement) ? movement.GetInt32() : 0,
                e.TryGetProperty("range", out var range) ? range.GetInt32() : 0);
            data.Units[idx] = (health, cost, promo, abilities.Contains("escape"));
        }

        foreach (var imp in doc.RootElement.GetProperty("improvementData").EnumerateObject())
        {
            var e = imp.Value;
            var idx = e.TryGetProperty("idx", out var i) ? i.GetInt32() : -1;
            if (idx < 0) continue;
            var cost = e.TryGetProperty("cost", out var c) ? c.GetInt32() : 0;
            // Calibrated: a fresh improvement always serialises production = 1;
            // base_score comes from the reward's score field (monuments: 400).
            var baseScore = 0;
            if (e.TryGetProperty("rewards", out var rewards) && rewards.ValueKind == JsonValueKind.Array)
                foreach (var r in rewards.EnumerateArray())
                    if (r.TryGetProperty("score", out var sc))
                        baseScore += sc.GetInt32();
            // "consumed" improvements (hunting, fishing, harvest fruit, enchant
            // animal, star fishing…) are one-shot actions: they deduct stars but
            // never materialise as tile state.
            var abilitySet = new HashSet<string>();
            if (e.TryGetProperty("improvementAbilities", out var abilities) && abilities.ValueKind == JsonValueKind.Array)
                foreach (var a in abilities.EnumerateArray())
                    if (a.ValueKind == JsonValueKind.String)
                        abilitySet.Add(a.GetString()!);
            data.ImprovementAbilities[idx] = abilitySet;
            var createsEffects = new List<int>();
            if (e.TryGetProperty("creates", out var creates) && creates.ValueKind == JsonValueKind.Array)
                foreach (var cr in creates.EnumerateArray())
                {
                    if (cr.TryGetProperty("effect", out var eff) && TileEffectIds.TryGetValue(eff.GetString()!, out var effId))
                        createsEffects.Add(effId);
                    if (cr.TryGetProperty("terrain", out var ct) && data.TerrainIds.TryGetValue(ct.GetString()!, out var ctId))
                    {
                        data.ImprovementCreatesTerrain[idx] = ctId;
                    }
                    if (cr.TryGetProperty("resource", out var cres) && data.ResourceIds.TryGetValue(cres.GetString()!, out var cresId))
                        data.ImprovementCreatesResource[idx] = cresId;
                }
            data.ImprovementCreatesEffects[idx] = createsEffects;
            if (e.TryGetProperty("terrainRequirements", out var requirements) && requirements.ValueKind == JsonValueKind.Array)
                foreach (var rq in requirements.EnumerateArray())
                    if (rq.TryGetProperty("resource", out var rres) && data.ResourceIds.TryGetValue(rres.GetString()!, out var rresId))
                        data.ImprovementRequiresResource[idx] = rresId;
            if (e.TryGetProperty("routes", out var routes) && routes.ValueKind == JsonValueKind.Array)
            {
                var terr = new HashSet<int>();
                foreach (var r in routes.EnumerateArray())
                    if (r.ValueKind == JsonValueKind.String && data.TerrainIds.TryGetValue(r.GetString()!, out var tid))
                        terr.Add(tid);
                data.RouteOpeners[idx] = (terr, e.TryGetProperty("range", out var rg) ? rg.GetInt32() : 0);
            }
            data.Improvements[idx] = (cost, baseScore, abilitySet.Contains("consumed"));
        }

        return data;
    }

    public int UnitMaxHp(int type) => Units.TryGetValue(type, out var u) ? u.Health : 100;

    public int UnitCost(int type) => Units.TryGetValue(type, out var u) ? u.Cost : 0;

    /// <summary>Units with a positive promotion limit gain XP from kills.</summary>
    public bool UnitCanPromote(int type) => Units.TryGetValue(type, out var u) && u.PromotionLimit > 0;

    /// <summary>'escape' units (riders): attacking leaves moved=false.</summary>
    public bool UnitHasEscape(int type) => Units.TryGetValue(type, out var u) && u.Escape;

    public bool UnitHasAbility(int type, string ability) =>
        UnitAbilities.TryGetValue(type, out var a) && a.Contains(ability);

    /// <summary>'carry' units (transport ships and their upgrades) hold a passenger.</summary>
    public bool UnitCanCarry(int type) => UnitHasAbility(type, "carry");

    public int ImprovementCost(int type) => Improvements.TryGetValue(type, out var i) ? i.Cost : 0;

    public int ImprovementBaseScore(int type) => Improvements.TryGetValue(type, out var i) ? i.BaseScore : 0;

    public bool ImprovementIsConsumed(int type) => Improvements.TryGetValue(type, out var i) && i.Consumed;

    public int EffectiveImprovement(int type, int tribe) =>
        TribeImprovementOverrides.TryGetValue(tribe, out var overrides) && overrides.TryGetValue(type, out var replacement)
            ? replacement : type;

    /// <summary>Terrain ids a player may move over, given their unlocked technologies.</summary>
    public HashSet<int> UnlockedMovementTerrain(IEnumerable<int> techs)
    {
        var set = new HashSet<int>();
        foreach (var t in techs)
            if (TechMovementUnlocks.TryGetValue(t, out var u))
                set.UnionWith(u);
        return set;
    }

    public HashSet<int> TechTree(int tribe)
    {
        var tree=new HashSet<int>();var overrides=new Dictionary<int,int>();
        if(RawTribes[tribe].TryGetProperty("techOverrides",out var replacements))
            foreach(var pair in replacements.EnumerateObject())
                if(TechIds.TryGetValue(pair.Name,out var from) && TechIds.TryGetValue(pair.Value.GetString()!,out var to)) overrides[from]=to;
        void Visit(int id)
        {
            id=overrides.GetValueOrDefault(id,id);
            if(!tree.Add(id)) return;
            if(RawTechs[id].TryGetProperty("techUnlocks",out var children))
                foreach(var child in children.EnumerateArray()) Visit(TechIds[child.GetString()!]);
        }
        Visit(TechIds["basic"]);return tree;
    }

    public bool TribeHasAbility(int tribe, string ability) =>
        TribeAbilities.TryGetValue(tribe, out var a) && a.Contains(ability);

    public bool ImprovementHasAbility(int type, string ability) =>
        ImprovementAbilities.TryGetValue(type, out var a) && a.Contains(ability);

    /// <summary>'unique' improvements (monuments, ice bank) can be built once per player.</summary>
    public bool ImprovementIsUnique(int type) =>
        ImprovementAbilities.TryGetValue(type, out var a) && a.Contains("unique");
}
