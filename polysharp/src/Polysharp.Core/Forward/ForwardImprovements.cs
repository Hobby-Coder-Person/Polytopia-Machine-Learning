using Polysharp.Core.Model;

namespace Polysharp.Core.Forward;

public sealed partial class ForwardSimulator
{
    int ImprovementLevel(GameState s,TileData tile)
    {
        var improvement=tile.Improvement!;var data=s.Data!;
        if(improvement.Type is 1 or 47) return improvement.Level;
        var raw=data.RawImprovements[improvement.Type];var level=improvement.Level;
        if(raw.TryGetProperty("improvementAbilities",out var abilities) && abilities.EnumerateArray().Any(a=>a.GetString()=="patina"))
            level=Math.Max(0,s.Turn-improvement.FoundedTurn)/Math.Max(1,Number(raw,"growthRate",1));
        else if(raw.TryGetProperty("adjacencyImprovements",out var adjacency))
        {
            level=0;
            foreach(var adjacent in Area(s,new(tile.X,tile.Y),1).Where(t=>t.Owner==tile.Owner && (t.X!=tile.X || t.Y!=tile.Y)))
                foreach(var rule in adjacency.EnumerateArray())
                {
                    if(rule.TryGetProperty("improvement",out var kind) && adjacent.Improvement is {} other && other.Type==data.ImprovementIds[kind.GetString()!])
                        level+=improvement.Type==50?Math.Max(1,other.Level):1;
                    if(rule.TryGetProperty("resources",out var resource) && adjacent.Improvement==null && adjacent.Resource==data.ResourceIds[resource.GetString()!]) level++;
                }
        }
        if(improvement.Type==34) level=s.Grid.Count(t=>t.Terrain==6 || t.Climate==16 && t.Terrain is not (1 or 2))/20;
        var maxLevel=Number(raw,"maxLevel",int.MaxValue);
        if(improvement.Type==37 && s.Players.TryGetValue(tile.Owner,out var owner) && owner.UnlockedTechnologies.Any(t=>data.RawTechs[t].TryGetProperty("abilityUnlocks",out var unlocks) && unlocks.EnumerateArray().Any(a=>a.GetString()=="microbes"))) maxLevel++;
        // ImprovementData.maxLevel 0 (a ruin) means no cap.
        return maxLevel>0?Math.Min(level,maxLevel):level;
    }
}
