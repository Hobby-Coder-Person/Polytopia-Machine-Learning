using Polysharp.Core.Model;

namespace Polysharp.Core.Rules;

/// <summary>
/// Unit accessibility as the shipped engine decides it, read off its native code
/// (tools/probes/decode_method.py): <c>PathFinderSettings.CreateForUnit</c>,
/// <c>UnitDataExtensions.GetAllowedTerrain</c>, <c>PathFinder.IsTileAccessible</c>,
/// <c>PathFinder.IsAllowedToFinishOnTile</c>, the advance decision in
/// <c>BattleHelpers.GetBattleResults</c> and <c>UnitDataExtensions.GetAttackOptionsAtPosition</c>.
/// Rules version 123 throughout (every version gate in those methods is open).
/// </summary>
public static class Movement
{
    private const int TerrainWater = 1, TerrainOcean = 2, TerrainIce = 6, TerrainWetland = 7;
    private const int TileEffectFlooded = 1, TileEffectAlgae = 4;
    private const int EffectInvisible = 3;
    private const int StatePeace = 1, StateCoolDown = 3;
    private const int DirectionN = 3, DirectionE = 5, DirectionNone = 8;

    /// <summary>The engine's PathFinderSettings for one unit (the fields IsTileAccessible reads).</summary>
    public sealed record Settings(int Player, HashSet<int> AllowedTerrain, UnitState? Unit, int UnitType,
        bool RequirePort, bool AllowOccupied, bool AllowEnemyTiles, bool AllowAlliesTiles);

    /// <summary>PathFinderSettings.CreateForUnit: unit terrain, a port needed to enter water unless the
    /// unit swims or flies, enemy territory allowed, occupied tiles not.</summary>
    public static Settings CreateForUnit(GameState s, UnitState unit, bool allowOccupied = false)
    {
        var data = s.Data ?? throw new InvalidOperationException("movement needs gamedata");
        var requirePort = !data.UnitHasAbility(unit.Type, "swim") && !data.UnitHasAbility(unit.Type, "fly");
        return new Settings(unit.Owner, AllowedTerrain(s, unit), unit, unit.Type, requirePort, allowOccupied, true, false);
    }

    /// <summary>UnitDataExtensions.GetAllowedTerrain: flyers go anywhere; otherwise the unit's own
    /// movement terrain filtered by the owner's unlocked movement (navigators keep all of it), or the
    /// unlocked movement itself; swimmers always add water.</summary>
    public static HashSet<int> AllowedTerrain(GameState s, UnitState unit)
    {
        var data = s.Data!;
        if (data.UnitHasAbility(unit.Type, "fly"))
            return data.TerrainIds.Values.Where(t => t != 0).ToHashSet();
        var unlocked = data.UnlockedMovementTerrain(s.GetPlayer(unit.Owner)?.UnlockedTechnologies ?? []);
        var allowed = new HashSet<int>();
        var own = UnitMovementTerrain(s, unit.Type);
        if (own.Count > 0)
        {
            var navigate = data.UnitHasAbility(unit.Type, "navigate");
            foreach (var t in own)
                if (navigate || unlocked.Contains(t)) allowed.Add(t);
        }
        else allowed.UnionWith(unlocked);
        if (data.UnitHasAbility(unit.Type, "swim")) allowed.Add(TerrainWater);
        return allowed;
    }

    private static List<int> UnitMovementTerrain(GameState s, int type)
    {
        var list = new List<int>();
        if (s.Data!.RawUnits.TryGetValue(type, out var raw) && raw.TryGetProperty("movementTerrain", out var terrain))
            foreach (var t in terrain.EnumerateArray())
                if (s.Data.TerrainIds.TryGetValue(t.GetString()!, out var id)) list.Add(id);
        return list;
    }

    public static bool IsWater(TileData t) => t.Terrain is TerrainWater or TerrainOcean;
    public static bool IsLand(TileData t) => t.Terrain is 3 or 4 or 5 or 6;
    public static bool IsWetland(TileData t) => t.Effects.Contains(TileEffectFlooded) || t.Effects.Contains(TileEffectAlgae);

    /// <summary>TileData.matchesAnyTerrain: the terrain is allowed, or the tile is flooded/algae and wetland is.</summary>
    public static bool MatchesAnyTerrain(TileData t, HashSet<int> allowed) =>
        allowed.Contains(t.Terrain) || IsWetland(t) && allowed.Contains(TerrainWetland);

    private static bool HasPeaceWith(GameState s, int player, int other) => s.Relation(player, other).State == StatePeace;
    private static bool HasCoolDownWith(GameState s, int player, int other) => s.Relation(player, other).State == StateCoolDown;

    /// <summary>UnitState.HasActivePeaceTreaty: the unit is the player's own, or its owner is at peace or cooling down with the player.</summary>
    public static bool HasActivePeaceTreaty(GameState s, UnitState unit, int player) =>
        unit.Owner == player || HasPeaceWith(s, player, unit.Owner) || HasCoolDownWith(s, player, unit.Owner);

    /// <summary>UnitState.IsInvisible: a cloaked unit, unless the viewer owns it or is at peace with its owner.</summary>
    public static bool IsInvisible(GameState s, UnitState unit, int viewer) =>
        unit.HasEffect(EffectInvisible) && unit.Owner != viewer && !HasPeaceWith(s, viewer, unit.Owner);

    /// <summary>TileData.GetUnit: the unit the viewer can see there; hidden (unexplored) tiles count when asked,
    /// invisible units never do.</summary>
    public static UnitState? VisibleUnit(GameState s, TileData t, int viewer, bool includeHidden)
    {
        if (!includeHidden && !Explored(s, t, viewer) || t.Unit is not { } unit) return null;
        return IsInvisible(s, unit, viewer) ? null : unit;
    }

    private static bool Explored(GameState s, TileData t, int player) => !s.FogKnown || t.ExploredBy.Contains(player);

    /// <summary>TileData.GetPossibleBridgeDirection (v123: neighbours need only be land): north when the
    /// tiles above and below are land, else east when the tiles left and right are, else none.</summary>
    private static int PossibleBridgeDirection(GameState s, TileData t)
    {
        bool Land(int x, int y) => s.InBounds(new(x, y)) && !IsWater(s.Tile(new(x, y)));
        var eastWest = Land(t.X + 1, t.Y) && Land(t.X - 1, t.Y);
        if (Land(t.X, t.Y - 1) && Land(t.X, t.Y + 1)) return DirectionN;
        return eastWest ? DirectionE : DirectionNone;
    }

    /// <summary>TileData.GetNonAllowedBridgeDirection: a bridge spanning north is not entered from the east (or west), and the reverse.</summary>
    private static int NonAllowedBridgeDirection(GameState s, TileData t) => PossibleBridgeDirection(s, t) switch
    {
        DirectionN => DirectionE,
        DirectionE => DirectionN,
        _ => DirectionNone,
    };

    /// <summary>GridDirection of a neighbour (SW 0, W 1, NW 2, N 3, NE 4, E 5, SE 6, S 7; y grows northwards).</summary>
    public static int DirectionOf(WorldCoordinates from, WorldCoordinates to) =>
        (Math.Sign(to.X - from.X), Math.Sign(to.Y - from.Y)) switch
        {
            (-1, -1) => 0, (-1, 0) => 1, (-1, 1) => 2, (0, 1) => 3, (1, 1) => 4, (1, 0) => 5, (1, -1) => 6, (0, -1) => 7,
            _ => DirectionNone,
        };

    /// <summary>TileDataExtensions.HasEmbarkImprovement: the tile's improvement has the embark ability (ports).</summary>
    public static bool HasEmbarkImprovement(GameState s, TileData t) =>
        t.Improvement is { } imp && s.Data!.ImprovementHasAbility(imp.Type, "embark");

    /// <summary>ActionUtils.CanPlayerEmbark: one of the player's technologies unlocks an embark improvement for their tribe.</summary>
    public static bool CanPlayerEmbark(GameState s, int player)
    {
        if (s.GetPlayer(player) is not { } p) return false;
        var data = s.Data!;
        foreach (var tech in p.UnlockedTechnologies)
            if (data.RawTechs.TryGetValue(tech, out var raw) && raw.TryGetProperty("improvementUnlocks", out var unlocks))
                foreach (var name in unlocks.EnumerateArray())
                    if (data.ImprovementIds.TryGetValue(name.GetString()!, out var id)
                        && data.ImprovementHasAbility(data.EffectiveImprovement(id, p.TribeId), "embark"))
                        return true;
        return false;
    }

    /// <summary>PathFinder.IsTileAccessible(tile, origin, settings).</summary>
    public static bool IsTileAccessible(GameState s, TileData tile, TileData origin, Settings settings)
    {
        var data = s.Data!;
        var player = settings.Player;
        var friendly = tile.Owner == player || tile.Owner != 0 && HasPeaceWith(s, player, tile.Owner);
        var alliesAllowed = settings.AllowAlliesTiles && tile.Owner != 0 && HasPeaceWith(s, player, tile.Owner);
        if (!alliesAllowed && !settings.AllowEnemyTiles && tile.Owner != 0 && tile.Owner != player) return false;
        if (!Explored(s, tile, player)) return false;
        if (!settings.AllowOccupied && VisibleUnit(s, tile, player, false) is { } occupant && occupant.Owner != player
            && !(occupant.Owner != 0 && HasPeaceWith(s, player, occupant.Owner)))
        {
            if (settings.Unit is null || !data.UnitHasAbility(settings.Unit.Type, "hide")) return false;
        }
        if (data.UnitHasAbility(settings.UnitType, "fly")) return true;
        if (tile.Improvement is { } imp && data.ImprovementHasAbility(imp.Type, "bridge"))
        {
            if (imp.Type != 48 || settings.AllowedTerrain.Contains(tile.Terrain)) return true;
            var direction = DirectionOf(new(tile.X, tile.Y), new(origin.X, origin.Y));
            var blocked = NonAllowedBridgeDirection(s, tile);
            return direction != blocked && (direction == DirectionNone ? DirectionNone : (direction + 4) % 8) != blocked;
        }
        if (IsWater(tile))
        {
            if (IsWetland(tile) && settings.AllowedTerrain.Contains(TerrainWetland)) return true;
            var fromDryLand = IsLand(origin) && !IsWetland(origin);
            if ((fromDryLand || settings.Unit is not null) && settings.RequirePort)
            {
                if (!(HasEmbarkImprovement(s, tile) && friendly) || !CanPlayerEmbark(s, player)) return false;
                if (settings.Unit is { } u && (u.Follower != 0 || u.Leader != 0)) return false;
            }
        }
        if (tile.Improvement?.Type == ImprovementState.TypeCity) return true;
        return MatchesAnyTerrain(tile, settings.AllowedTerrain);
    }

    /// <summary>PathFinder.IsAllowedToFinishOnTile: not on a visible unit (unless allowed), not in a
    /// city an infiltrator would capture, nor in a city of a player at peace or cooling down.</summary>
    public static bool IsAllowedToFinishOnTile(GameState s, Settings settings, TileData tile)
    {
        if (!settings.AllowOccupied && VisibleUnit(s, tile, settings.Player, false) != null) return false;
        if (tile.Improvement?.Type != ImprovementState.TypeCity) return true;
        if (settings.Unit is { } u && s.Data!.UnitHasAbility(u.Type, "infiltrate") && tile.Owner != 0 && tile.Owner != settings.Player)
            return false;
        if (tile.Owner == 0) return true;
        var state = s.Relation(settings.Player, tile.Owner).State;
        return state != StatePeace && state != StateCoolDown;
    }

    /// <summary>
    /// TileData.getMovementCostDefault (version 115 and later), the cost the path finder pays to enter
    /// <paramref name="to"/> from <paramref name="from"/>: 5 along a road, 10 normally, 9 on ice with Glide, 1000
    /// (ends the move) for embarking, an adjacent enemy (zone of control), forest, mountain and wrong terrain.
    /// </summary>
    public static int EnterCost(GameState s, UnitState unit, WorldCoordinates to, WorldCoordinates from, bool allowOccupied = false)
    {
        var data = s.Data!;
        var t = s.Tile(to); var f = s.Tile(from);
        bool Has(string ability) => data.UnitHasAbility(unit.Type, ability);
        if (WillUnitEmbark(s, unit, t)) return 1000;
        // Zone of control: a visible enemy (no peace, not a centipede segment) next to the tile stops the move.
        if (!allowOccupied && !Has("sneak") && !Has("hide") && !unit.HasEffect(EffectInvisible))
            foreach (var n in NeighbourTiles(s, to))
                if (n.Unit is { } other && other.Owner != unit.Owner && !HasPeaceWith(s, unit.Owner, other.Owner)
                    && !other.HasEffect(EffectInvisible) && other.Leader == 0)
                    return 1000;
        if (Has("fly")) return 10;
        if (Has("skate")) return t.Terrain != TerrainIce ? 1000 : 10;
        if (t.Terrain == TerrainIce && HasGlide(s, unit.Owner)) return 9;
        if (t.Terrain is not (TerrainWater or TerrainOcean) && !t.Effects.Contains(TileEffectFlooded) && Has("swim")) return 1000;
        if (t.Terrain != 4 && Has("creep")) return 10;
        if (HasRoadTo(s, t, f, unit.Owner) && t.Terrain != TerrainIce && !Has("skate") && !Has("creep") && !Has("swim")) return 5;
        if (t.Improvement is { } imp && data.ImprovementHasAbility(imp.Type, "slow")) return 1000;
        if (t.Terrain is 4 or 5) return 1000;                                    // mountain, forest
        if (t.Effects.Contains(TileEffectFlooded) && IsWaterBound(s, unit.Type)) return 1000;
        if (t.Effects.Contains(TileEffectAlgae) && !Has("swim")) return 1000;    // IsLandBound
        return 10;
    }

    static IEnumerable<TileData> NeighbourTiles(GameState s, WorldCoordinates c)
    {
        for (var dx = -1; dx <= 1; dx++)
        for (var dy = -1; dy <= 1; dy++)
            if ((dx != 0 || dy != 0) && s.InBounds(new WorldCoordinates(c.X + dx, c.Y + dy)))
                yield return s.Tile(new WorldCoordinates(c.X + dx, c.Y + dy));
    }

    /// <summary>TileData.HasRoadTo: both tiles carry a road, a city or a bridge, and neither belongs to a player
    /// the unit's owner is not at peace with.</summary>
    static bool HasRoadTo(GameState s, TileData to, TileData from, int owner)
    {
        static bool Paved(TileData t) => t.Road || t.Improvement?.Type is ImprovementState.TypeCity or 48;
        if (!Paved(from) || !Paved(to)) return false;
        bool Open(TileData t) => t.Owner == 0 || t.Owner == owner || HasPeaceWith(s, t.Owner, owner);
        return Open(from) && Open(to);
    }

    /// <summary>ActionUtils.WillUnitEmbark (embark or disembark) for version 120 and later.</summary>
    static bool WillUnitEmbark(GameState s, UnitState unit, TileData t) => EmbarkStatus(s, unit, t) != 0;

    /// <summary>ActionUtils.WillUnitEmbark's EmbarkStatus: 1 when a land unit (neither Swim nor Fly, not a centipede
    /// part) steps onto water or wetland with a port the player can use; 2 when a vehicle (Carry) reaches a city or
    /// dry land; else 0.</summary>
    public static int EmbarkStatus(GameState s, UnitState unit, TileData t)
    {
        var data = s.Data!;
        var landUnit = !data.UnitHasAbility(unit.Type, "swim") && !data.UnitHasAbility(unit.Type, "fly");
        if (landUnit && unit.Follower == 0 && unit.Leader == 0 && (IsWater(t) || IsWetland(t)) && HasEmbarkImprovement(s, t))
        {
            if (!CanPlayerEmbark(s, unit.Owner)) return 0;
            if (t.Owner == unit.Owner || HasPeaceWith(s, unit.Owner, t.Owner)) return 1;
        }
        return data.UnitHasAbility(unit.Type, "carry") && (t.Improvement?.Type == ImprovementState.TypeCity || IsLand(t) && !IsWetland(t)) ? 2 : 0;
    }

    /// <summary>UnitDataExtensions.IsWaterBound: a swimmer that carries a unit or has its own movement terrain.</summary>
    static bool IsWaterBound(GameState s, int unitType) =>
        s.Data!.UnitHasAbility(unitType, "swim") && (s.Data.UnitHasAbility(unitType, "carry")
            || s.Data.RawUnits[unitType].TryGetProperty("movementTerrain", out var terrain) && terrain.GetArrayLength() > 0);

    /// <summary>PlayerAbility Glide, unlocked by a technology (Polarism).</summary>
    static bool HasGlide(GameState s, int player) =>
        s.Players.TryGetValue(player, out var p) && p.UnlockedTechnologies.Any(tech =>
            s.Data!.RawTechs[tech].TryGetProperty("abilityUnlocks", out var unlocks) && unlocks.EnumerateArray().Any(a => a.GetString() == "glide"));

    /// <summary>UnitDataExtensions.GetMovement as Core models it: base movement, boosts, poison.</summary>
    public static int UnitMovement(GameState s, UnitState unit)
    {
        var movement = s.Data!.UnitCombat[unit.Type].Movement + (unit.HasEffect(2) ? 1 : 0) + (unit.HasEffect(6) || unit.HasEffect(4) ? 1 : 0);
        if (unit.HasEffect(1) && movement > 0) movement = Math.Max(1, movement - 1);
        return movement;
    }

    /// <summary>BattleResults.moveToTarget: a melee kill advances when the attacker has a path onto the
    /// target (occupied tiles allowed) within its movement.</summary>
    public static bool ShouldMoveToTarget(GameState s, UnitState attacker, UnitState defender, int damage)
    {
        var data = s.Data!;
        if (defender.Hp > damage || data.UnitCombat[attacker.Type].Range != 1) return false;
        var settings = CreateForUnit(s, attacker, allowOccupied: true);
        var start = new WorldCoordinates(attacker.X, attacker.Y);
        var target = new WorldCoordinates(defender.X, defender.Y);
        if (!IsAllowedToFinishOnTile(s, settings, s.Tile(target))) return false;
        return PathFinder.GetPath(s, start, target, 10 * UnitMovement(s, attacker),
            (to, from) => IsTileAccessible(s, s.Tile(to), s.Tile(from), settings),
            (to, from) => EnterCost(s, attacker, to, from, allowOccupied: true)) != null;
    }

    /// <summary>UnitDataExtensions.GetAttackOptionsAtPosition for a unit (no infiltration or drench
    /// targets): tiles within range of the position holding a unit of another player the attacker is
    /// neither at peace nor cooling down with.</summary>
    public static List<WorldCoordinates> AttackOptionsAtPosition(GameState s, int player, WorldCoordinates position, int range, bool includeHidden)
    {
        var options = new List<WorldCoordinates>();
        for (var x = position.X - range; x <= position.X + range; x++)
        for (var y = position.Y - range; y <= position.Y + range; y++)
        {
            var c = new WorldCoordinates(x, y);
            if (!s.InBounds(c)) continue;
            var t = s.Tile(c);
            if (!includeHidden && !Explored(s, t, player)) continue;
            if (VisibleUnit(s, t, player, includeHidden) is not { } target || target.Owner == player) continue;
            if (HasPeaceWith(s, player, target.Owner) || HasCoolDownWith(s, player, target.Owner)) continue;
            options.Add(c);
        }
        return options;
    }

    /// <summary>UnitDataExtensions.GetSightRange: two for scouts, one otherwise.</summary>
    public static int SightRange(GameState s, int unitType) => s.Data!.UnitHasAbility(unitType, "scout") ? 2 : 1;
}
