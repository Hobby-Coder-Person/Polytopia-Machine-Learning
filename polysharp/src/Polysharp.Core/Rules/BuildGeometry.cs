using Polysharp.Core.Model;

namespace Polysharp.Core.Rules;

public static class BuildGeometry
{
    /// <summary>Stored bridge level: 0 north/south, 1 east/west. North/south wins ties.</summary>
    public static int BridgeLevel(GameState s, WorldCoordinates at) => BridgeSpan(s, at) == 1 ? 1 : 0;

    /// <summary>A bridge's span as read from its neighbours now: 0 north/south when both of those are
    /// land, else 1 east/west when both of those are, else -1, unanchored. The router closes a spanned
    /// bridge's two sides; an unanchored one is open from every neighbour (ocean north, forest south,
    /// outpost on thawed water west, ice east: engine IsTileAccessible, fuzz_r3 g000015 seq 2401).</summary>
    public static int BridgeSpan(GameState s, WorldCoordinates at)
        => Anchor(s, at, 0, -1) && Anchor(s, at, 0, 1) ? 0 : Anchor(s, at, -1, 0) && Anchor(s, at, 1, 0) ? 1 : -1;

    static bool Anchor(GameState s, WorldCoordinates at, int dx, int dy)
    {
        var c = new WorldCoordinates(at.X + dx, at.Y + dy);
        return s.InBounds(c) && s.Tile(c).Terrain >= 3;
    }
}
