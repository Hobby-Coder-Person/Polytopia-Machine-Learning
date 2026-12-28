using System.Text.Json;
using Polysharp.Core.Actions;
using Polysharp.Core.Model;
using Polysharp.Core.Rng;

namespace Polysharp.Core.Forward;

public sealed class ScoutMoveForwardAction : GameAction
{
    public override string TypeName=>"ScoutMoveAction";
    public WorldCoordinates From;
    public uint Seed;
    public int Remaining=12;
    public List<WorldCoordinates> Path=new();
    protected override void LoadFields(JsonElement a) { }
}

public sealed partial class ForwardSimulator
{
    IEnumerable<GameAction> ScoutChildren(GameState s,ScoutMoveForwardAction scout)
    {
        if(scout.Path.Count==0) scout.Path.Add(scout.From);
        var next=ScoutTarget(s,scout);
        if(next==null) yield break;
        var path=new List<WorldCoordinates>(scout.Path) {next.Value};
        foreach(var explore in Sight(s,scout.PlayerId,next.Value,1)) yield return explore;
        if(scout.Remaining>1) yield return new ScoutMoveForwardAction {PlayerId=scout.PlayerId,From=next.Value,Remaining=scout.Remaining-1,
            Seed=new XxHash32(s.WorldSeed).GetHash(new uint[]{scout.Seed}),Path=path};
    }
    /// <summary>ScoutMoveAction.GetNextTargetDefault over FastPath (radius 5, an 11x11 window): lookup flags
    /// (1 in bounds, 2|4 passable, 8 unexplored, 16 bridge, 32 lighthouse, 64 explored mountain, 128 scored
    /// lookout); a fog-distance search from the fog tiles and lookout mountains; the backtracking penalty on the
    /// path; then the cheapest of the eight neighbours, ties broken by RandomHash.Range(seed).</summary>
    WorldCoordinates? ScoutTarget(GameState s,ScoutMoveForwardAction scout)
    {
        const int width=11;var flags=new int[121];var distance=new int[121];
        var data=s.Data!;var terrain=data.UnlockedMovementTerrain(s.Players[scout.PlayerId].UnlockedTechnologies);
        WorldCoordinates Position(int i)=>new(scout.From.X-5+i%width,scout.From.Y-5+i/width);
        for(var i=0;i<121;i++)
        {
            var at=Position(i);if(!s.InBounds(at)) continue;
            var t=s.Tile(at);var known=t.ExploredBy.Contains(scout.PlayerId);
            var bridge=t.Improvement is {} imp && data.ImprovementHasAbility(imp.Type,"bridge");
            var passable=!bridge && (t.Improvement?.Type==1 || terrain.Contains(t.Terrain));
            flags[i]=(bridge?17:1) | (passable?6:0) | (known?0:8) | (t.Improvement?.Type==47?32:0) | (known && t.Terrain==4?64:0);
        }
        // FastPath.TemporaryPathFinderAdapter.CanMoveFromTo: PathFinder.IsTileAccessible with the scout's settings.
        var settings=new Rules.Movement.Settings(scout.PlayerId,terrain,null,-1,RequirePort:false,AllowOccupied:true,AllowEnemyTiles:true,AllowAlliesTiles:false);
        bool CanMove(int from,int to)=>s.InBounds(Position(to)) && s.InBounds(Position(from))
            && Rules.Movement.IsTileAccessible(s,s.Tile(Position(to)),s.Tile(Position(from)),settings);
        int FogScore(int index,int radius)
        {
            var count=0;var lighthouse=false;
            for(var y=Math.Max(0,index/width-radius);y<=Math.Min(width-1,index/width+radius);y++)
                for(var x=Math.Max(0,index%width-radius);x<=Math.Min(width-1,index%width+radius);x++)
                {
                    var flag=flags[y*width+x];if((flag&8)!=0) count++;
                    if((flag&40)==40) lighthouse=true;
                }
            if(radius==2 && count==0 && !lighthouse) return 9999;
            return (lighthouse?40:73)-10*Math.Min(count,4);
        }
        // FastPath.PopulateFogDistanceMapDefault: a list walked in order (at most 499 entries), neighbours below,
        // above, right, left, below-left, below-right, above-left, above-right.
        var queue=new List<int>();
        for(var i=0;i<121;i++) distance[i]=(flags[i]&2)!=0?1000:9999;
        for(var i=0;i<121;i++) if((flags[i]&8)!=0) {distance[i]=0;queue.Add(i);}
        for(var i=0;i<121;i++) if((flags[i]&66)==66 && (flags[i]&8)==0)
        {
            var score=FogScore(i,2);if(score==9999) continue;
            distance[i]=100+score;queue.Add(i);flags[i]|=128;
        }
        for(int index=0,budget=500;index<queue.Count && --budget>=1;index++)
        {
            var from=queue[index];var left=from%width>0?-1:-9999;var right=from%width<width-1?1:9999;
            var step=distance[from]+100;
            foreach(var to in new[]{from+width,from-width,from+right,from+left,from+width+left,from+width+right,from-width+left,from-width+right})
            {
                if(to<0 || to>=121 || step>=distance[to] || (flags[to]&128)!=0) continue;
                var flag=flags[to];
                if(!((flag&3)==3 || (flag&16)!=0 && CanMove(from,to))) continue;
                distance[to]=step==100 && (flag&8)==0?100+FogScore(to,1):step;
                queue.Add(to);
            }
        }
        // FastPath.ApplyBacktrackingPenaltyDefault: path tile i costs i+1 more, or 1+i/2 on a path of 9 or more.
        for(var i=0;i<scout.Path.Count;i++)
        {
            var visited=scout.Path[i];var x=visited.X-scout.From.X+5;var y=visited.Y-scout.From.Y+5;
            if(x>=0 && x<width && y>=0 && y<width) distance[y*width+x]+=scout.Path.Count<9?i+1:1+i/2;
        }
        var candidates=new List<WorldCoordinates>();var best=int.MaxValue;
        foreach(var (dx,dy) in new (int,int)[]{(-1,-1),(-1,0),(-1,1),(0,-1),(0,1),(1,-1),(1,0),(1,1)})
        {
            var score=distance[(dy+5)*width+dx+5];
            if(score<best) {best=score;candidates.Clear();}
            if(score==best) candidates.Add(new(scout.From.X+dx,scout.From.Y+dy));
        }
        if(best>=9999 || candidates.Count==0) return null;
        return candidates[candidates.Count==1?0:(int)(new XxHash32(s.WorldSeed).GetHash(new uint[]{scout.Seed})%(uint)candidates.Count)];
    }
}
