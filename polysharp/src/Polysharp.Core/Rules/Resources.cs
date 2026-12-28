using Polysharp.Core.IO;
using Polysharp.Core.Model;
using Polysharp.Core.Rng;

namespace Polysharp.Core.Rules;

/// <summary>Version 123 resource placement using the match's coordinate hash.</summary>
public static class Resources
{
    public static float Modifier(GameLogicData data, int tribe, int resource)
    {
        // WorldContinent's v123 defaults, followed by tribe multipliers.
        var baseline = resource switch { 1 or 2 or 3 or 6 => .5f, 5 => .8f, 9 => .3f, _ => 0f };
        if (!data.TribeResourceModifiers.TryGetValue(tribe,out var modifiers) || !modifiers.TryGetValue(resource,out var multiplier))
            return baseline;
        return baseline > 0 ? baseline * multiplier : multiplier;
    }

    public static void Add(GameState s, TileData tile, int tribe)
    {
        if (tile.Improvement is not null) return;
        var data = s.Data ?? throw new InvalidOperationException("resource generation needs gamedata");
        var rng = new XxHash32(s.WorldSeed);
        var possible = new List<int>();
        var index = 0;
        foreach (var resource in data.ResourceOrder)
        {
            var modifier = Modifier(data,tribe,resource);
            var value = rng.Value(tile.X,tile.Y,index++);
            if (modifier == 0 || value > modifier) continue;
            // Historical whale placement avoids whales and cities in its surrounding ring.
            if (resource == 4 && s.Grid.Any(t => t.DistanceChebyshev(new(tile.X,tile.Y)) <= 1 &&
                (t.Resource == 4 || t.Improvement?.Type == ImprovementState.TypeCity))) continue;
            var terrain = data.ResourceTerrain[resource];
            if (terrain.Count != 0 && !terrain.Contains(tile.Terrain)) continue;
            possible.Add(resource);
        }
        if (possible.Count == 0) return;
        tile.Improvement = null;
        tile.Resource = possible[rng.Range(0,possible.Count,tile.X,tile.Y,index)];
    }

    public static void LostCity(GameState s, WorldCoordinates center, int actor)
    {
        var tile = s.Tile(center);
        foreach (var adjacent in s.Grid.Where(t => Math.Abs(t.X-center.X)+Math.Abs(t.Y-center.Y)==1))
            if (adjacent.Terrain != 6) { adjacent.Terrain=1; adjacent.Altitude=-1; }
        tile.Improvement = new ImprovementState { Type=1, Level=1, BorderSize=1, Production=1 };
        tile.Terrain=3;
        if (!tile.Effects.Contains(1)) tile.Effects.Add(1);
        var rng = new XxHash32(s.WorldSeed);
        foreach (var surrounding in s.Grid.Where(t => t.DistanceChebyshev(center)<=2 && t.DistanceChebyshev(center)>0))
        {
            var probability = surrounding.DistanceChebyshev(center)==1 ? 1f : 1f/3f;
            if (rng.Value(surrounding.X,surrounding.Y)>probability || surrounding.Resource is not null ||
                surrounding.Improvement is not null || surrounding.Owner!=0) continue;
            Add(s,surrounding,surrounding.ContinentTribe ?? s.GetPlayer(actor)!.TribeId);
        }
    }
}
