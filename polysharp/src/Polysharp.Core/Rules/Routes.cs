using Polysharp.Core.Model;

namespace Polysharp.Core.Rules;

/// <summary>
/// UpdateRoutesAction: a full recompute of every player's water-route network,
/// calibrated against the v2 corpora and the 16-tribe 30×30 games
/// and schema 2.3 diplomatic relation state.
///
/// Route nodes are a player's route openers (port, outpost, atoll, mycelium,
/// bridge — gamedata <c>routes</c>) and, when the player has a <c>network</c>
/// opener (atoll, mycelium), their cities too. Every unordered pair of nodes
/// (row-major tile order) that includes a real opener — and, for a city, a
/// network opener — is joined by a router A* path whose budget is the opener's
/// range, with a geometric endpoint limit. Expansion is permitted while the
/// predecessor's cost is below the movement budget, including a final overshoot.
/// Entering a tile costs 5 when it is a city, bridge, road, or was already
/// routed earlier in this update;
/// otherwise 10 (costs probed with TileData.GetMovementCost).
/// Router accessibility (measured with PathFinder.IsTileAccessible): the tile
/// is explored by the player and in own, neutral or peaceful territory, and is
/// a city or terrain in the search's allowed set: both endpoints' route lists
/// intersected with the terrain the player can move over — except that a network
/// opener reaches a city over all of its route terrain. Water is entered from
/// land (ice included) only through one of the player's own ports, which a tribe
/// with the <c>flooded</c> ability (Aquarion) cannot use, or onto a bridge. A
/// bridge (level 0 spans north-south, 1 east-west) is never entered from the two
/// orthogonal neighbours beside its span; when its own terrain is not allowed it
/// still carries the route (frozen, without sides) as long as the search has any
/// allowed terrain. Flooded land and algae count as wetland. Captured ports use
/// the capturing tribe's improvement overrides. All route updates in the
/// acceptance corpora and the ten 16-tribe stress games match; the bridge, ice,
/// Aquarion and network rules were read off the real engine with
/// tools/probes/probe_route_case.py (docs/engine/stress-parity.md).
/// </summary>
public static class Routes
{
    private const int CityType = ImprovementState.TypeCity;
    private const int PortType = 8;
    private const int BridgeType = 48;
    private const int TileEffectFlooded = 1;
    private const int CostCheap = 5;
    private const int CostNormal = 10;

    /// <summary>One router search of an update, for diagnostics: player, endpoints, budget, allowed route terrain, result.</summary>
    public sealed record Query(int Player, WorldCoordinates From, WorldCoordinates To, int Budget, int[] Terrain, List<WorldCoordinates>? Path);

    public static void Update(GameState s, Action<Query>? observe = null)
    {
        var data = s.Data ?? throw new InvalidOperationException("routes need gamedata");
        var wetland = data.TerrainIds["wetland"];
        var ice = data.TerrainIds["ice"];

        bool IsWetland(TileData t) => t.Effects.Contains(4) || t.Effects.Contains(TileEffectFlooded);
        bool IsWater(TileData t) => t.Terrain == data.TerrainIds["water"] || t.Terrain == data.TerrainIds["ocean"];

        var routes = new HashSet<WorldCoordinates>();
        foreach (var player in s.Players.Values.Where(p => p.Id != PlayerState.NaturePlayerId).OrderBy(p => p.Id))
        {
            var pid = player.Id;
            var unlocked = data.UnlockedMovementTerrain(player.UnlockedTechnologies);

            bool IsOpener(TileData t) => t.Improvement is { } imp && data.RouteOpeners.ContainsKey(imp.Type);
            bool IsNetwork(TileData t) => t.Improvement is { } imp && data.ImprovementHasAbility(imp.Type, "network");

            var owned = s.Grid.Where(t => t.Owner == pid).ToList();
            var hasNetwork = owned.Any(t => IsOpener(t) && IsNetwork(t));
            var nodes = owned
                .Where(t => IsOpener(t) || (hasNetwork && t.Improvement?.Type == CityType))
                .OrderBy(t => IsOpener(t) ? 0 : 1).ThenBy(t => t.Y).ThenBy(t => t.X)
                .ToList();

            var pairs = from i in Enumerable.Range(0, nodes.Count)
                        from j in Enumerable.Range(i + 1, nodes.Count - i - 1)
                        select (i, j);
            foreach (var (i, j) in pairs)
            {
                var a = nodes[i];
                var b = nodes[j];
                var aOpener = IsOpener(a);
                var bOpener = IsOpener(b);
                // A city links only to a network opener, never to a city or port.
                if (!aOpener && !bOpener) continue;
                if (!aOpener && !IsNetwork(b)) continue;
                if (!bOpener && !IsNetwork(a)) continue;

                var opener = aOpener ? a : b;
                var (routeTerrain, range) = data.RouteOpeners[opener.Improvement!.Type];
                if (aOpener && bOpener)
                {
                    routeTerrain = new HashSet<int>(routeTerrain);
                    routeTerrain.IntersectWith(data.RouteOpeners[b.Improvement!.Type].Terrain);
                }
                if (Math.Max(Math.Abs(a.X - b.X), Math.Abs(a.Y - b.Y)) > range) continue;
                // The terrain this search may use: the route terrain the player can move over, except that a network
                // opener reaches its cities over all of its route terrain (Polaris atoll to city across water it has
                // not unlocked: probe on long Might Lakes seq 47512).
                var allowed = new HashSet<int>(routeTerrain);
                if (aOpener && bOpener) allowed.IntersectWith(unlocked);

                bool Accessible(WorldCoordinates to, WorldCoordinates from)
                {
                    var t = s.Tile(to);
                    if (s.FogKnown && !t.ExploredBy.Contains(pid)) return false;
                    if (t.Owner != PlayerState.NoPlayerId && !s.AreAllies(pid, t.Owner)) return false;
                    if (t.Improvement?.Type == CityType) return true;
                    // A bridge whose own terrain is not route terrain still carries the route (engine probes with
                    // tools/probes/probe_route_case.py): over water it cannot be entered from the two orthogonal
                    // neighbours beside its span (level 0 spans north-south, 1 east-west); frozen, it has no sides.
                    // On a route that may use its terrain it is an ordinary tile; with no usable route terrain it is closed.
                    // The span is read from the bridge's neighbours as they are now (Rules.BuildGeometry), not from the
                    // level stored when it was built: water frozen beside it later turns it (Polaris ice east of a
                    // north-south bridge makes it span east-west: engine IsTileAccessible, fuzz_pilot g000018 seq 2595), and
                    // a bridge with no anchored pair has no sides (fuzz_r3 g000015 seq 2401).
                    if (t.Improvement is { Type: BridgeType } && allowed.Count > 0 && !allowed.Contains(t.Terrain))
                        return BuildGeometry.BridgeSpan(s, to) switch { 0 => to.Y != from.Y, 1 => to.X != from.X, _ => true };
                    if (!allowed.Contains(t.Terrain) && !(IsWetland(t) && allowed.Contains(wetland))) return false;
                    // Wetland water is entered from land only by a route that may use wetland: a water-only route
                    // (port to port) treats it as water (mycelium on flooded water, fuzz_r3 g000347 seq 9946).
                    if (IsWater(t) && !(IsWetland(t) && allowed.Contains(wetland)) && !IsWater(s.Tile(from)) && !IsWetland(s.Tile(from)) && s.Tile(from).Terrain != wetland)
                        // From ice (frozen water) not even into a port: Aquarion ports frozen by Polaris (probes on
                        // Archipelago seq 37991, Continents seq 34788, WaterWorld seq 19107).
                        // (not for a tribe whose cities flood the land around them: Aquarion reaches water from
                        // flooded land only; probes on WaterWorld seq 19107, Archipelago seq 37991, Continents seq 34788)
                        return !data.TribeHasAbility(player.TribeId, "flooded") && !data.TribeHasAbility(player.TribeId, "freeze")
                            // (nor for Polaris: its own port closed to every land and ice neighbour, engine IsTileAccessible,
                            // fuzz_r3 g000739 seq 60410; another tribe's frozen atoll into its port is open, stress
                            // might100_waterworld seq 15450)
                            && t.Improvement is { } port && data.EffectiveImprovement(port.Type, player.TribeId) == PortType && s.AreAllies(pid, t.Owner)
                            // (a peace partner's port too: p7's city into its port for p1's route, fuzz_r2 g000035 seq 14059)
                            // ...or onto a bridge from any land neighbour, the sides of its span included, when the
                            // route may use water (village (14,8) beside a north-south bridge (13,8): engine
                            // IsTileAccessible, random-play fuzz game fuzz_pilot g000003 seq 2094; along the span:
                            // city (2,25) to bridge (2,26), seq 26166; diagonally: frozen atoll (15,19) to bridge
                            // (14,20), seq 61091, long Might Lakes). The sides close only off-terrain (above).
                            || t.Improvement is { Type: BridgeType };
                    return true;
                }

                int Cost(WorldCoordinates to, WorldCoordinates from) =>
                    routes.Contains(to) || s.Tile(to).Road
                    || s.Tile(to).Improvement?.Type is CityType or BridgeType
                        ? CostCheap : CostNormal;

                // Network openers search outward to cities, even when the city
                // precedes the opener in tile order. Direction affects ties.
                var start = aOpener ? a : b;
                var end = aOpener ? b : a;
                var path = PathFinder.GetPath(s, new WorldCoordinates(start.X, start.Y), new WorldCoordinates(end.X, end.Y),
                    range * CostNormal, Accessible, Cost);
                observe?.Invoke(new Query(pid, new(start.X, start.Y), new(end.X, end.Y), range * CostNormal,
                    allowed.OrderBy(x => x).ToArray(), path));
                if (path != null) routes.UnionWith(path);
            }
        }

        foreach (var t in s.Grid)
            t.WaterRoute = routes.Contains(new WorldCoordinates(t.X, t.Y));
    }
}
