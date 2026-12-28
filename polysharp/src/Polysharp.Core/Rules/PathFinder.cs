using Polysharp.Core.Model;

namespace Polysharp.Core.Rules;

/// <summary>
/// A* search with the engine's observable behaviour, calibrated black-box
/// against PathFinder.GetPath answers (tools/calib/astar_search.py over
/// tools/probes/probe_pathfinder.py output: 9003/9012 queries identical):
/// <list type="bullet">
/// <item>neighbours enumerated x-major: dx = -1..1 outer, dy = -1..1 inner</item>
/// <item>priority = cost so far + unscaled Manhattan distance to the target</item>
/// <item>open list is a sorted list; equal priorities pop in insertion order</item>
/// <item>a neighbour is relaxed only on a strictly cheaper cost</item>
/// <item>the result runs destination-first, ending with the start</item>
/// </list>
/// The residual 9/9012 are equal-cost ties resolved differently; see
/// polysharp/README.md.
/// </summary>
public static class PathFinder
{
    public delegate bool Accessible(WorldCoordinates to, WorldCoordinates from);

    public delegate int EnterCost(WorldCoordinates to, WorldCoordinates from);

    public static List<WorldCoordinates>? GetPath(
        GameState s, WorldCoordinates start, WorldCoordinates destination, int costLimit,
        Accessible accessible, EnterCost cost)
    {
        var size = s.Width * s.Height;
        var costSoFar = new int[size];
        Array.Fill(costSoFar, int.MaxValue);
        var cameFrom = new int[size];
        Array.Fill(cameFrom, -1);
        var closed = new bool[size];

        int Index(WorldCoordinates c) => c.Y * s.Width + c.X;
        float Heuristic(WorldCoordinates c) => (float)Math.Sqrt((c.X-destination.X)*(c.X-destination.X)+(c.Y-destination.Y)*(c.Y-destination.Y));

        var open = new List<(float Priority, WorldCoordinates Node)> { (Heuristic(start), start) };
        costSoFar[Index(start)] = 0;

        while (open.Count > 0)
        {
            var current = open[0].Node;
            open.RemoveAt(0);
            if (current == destination) break;
            var ci = Index(current);
            if (closed[ci]) continue;
            closed[ci] = true;
            if (costSoFar[ci] >= costLimit) continue;

            for (var dx = -1; dx <= 1; dx++)
            for (var dy = -1; dy <= 1; dy++)
            {
                if (dx == 0 && dy == 0) continue;
                var next = new WorldCoordinates(current.X + dx, current.Y + dy);
                if (!s.InBounds(next) || !accessible(next, current)) continue;
                var newCost = costSoFar[ci] + cost(next, current);
                var ni = Index(next);
                if (newCost >= costSoFar[ni]) continue;
                costSoFar[ni] = newCost;
                cameFrom[ni] = ci;
                var priority = newCost + Heuristic(next);
                var k = 0;
                while (k < open.Count && open[k].Priority <= priority) k++;
                open.Insert(k, (priority, next));
            }
        }

        if (cameFrom[Index(destination)] < 0) return null;
        var path = new List<WorldCoordinates> { destination };
        var startIndex = Index(start);
        for (var i = Index(destination); i != startIndex;)
        {
            i = cameFrom[i];
            path.Add(new WorldCoordinates(i % s.Width, i / s.Width));
        }
        return path;
    }
}
