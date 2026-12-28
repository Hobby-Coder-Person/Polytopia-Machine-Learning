using Polysharp.Core.Actions;
using Polysharp.Core.Model;
using Polysharp.Core.Rng;

namespace Polysharp.Core.Forward;

public sealed partial class ForwardSimulator
{
    int OverrideTech(GameState s,int player,int type)
    {
        var data=s.Data!;
        if(data.RawTribes[s.Players[player].TribeId].TryGetProperty("techOverrides",out var overrides))
            foreach(var entry in overrides.EnumerateObject()) if(data.TechIds.TryGetValue(entry.Name,out var original) && original==type) return data.TechIds[entry.Value.GetString()!];
        return type;
    }
    List<int> UnlockableTech(GameState s,int player)
    {
        var data=s.Data!;var unlocked=s.Players[player].UnlockedTechnologies;var result=new List<int>();
        var order=new List<int>();var queue=new Queue<int>();queue.Enqueue(0);
        while(queue.TryDequeue(out var item))
        {
            var type=OverrideTech(s,player,item);if(order.Contains(type)) continue;order.Add(type);
            if(data.RawTechs[type].TryGetProperty("techUnlocks",out var children))
                foreach(var child in children.EnumerateArray()) queue.Enqueue(data.TechIds[child.GetString()!]);
        }
        // GetUnlockableTect_default: over the tribe's tree in breadth-first order, an owned technology adds its unowned
        // children; an unowned one with an owned child is itself unlockable (fwd_r2 g000014).
        foreach(var type in order)
        {
            if(!data.RawTechs[type].TryGetProperty("techUnlocks",out var children)) continue;
            foreach(var child in children.EnumerateArray())
            {
                var next=OverrideTech(s,player,data.TechIds[child.GetString()!]);
                if(unlocked.Contains(type))
                {
                    if(!unlocked.Contains(next) && !result.Contains(next)) result.Add(next);
                }
                else if(unlocked.Contains(next))
                {
                    if(!result.Contains(type)) result.Add(type);
                    break;
                }
            }
        }
        return result;
    }
    int RuinsReward(GameState s,int player,WorldCoordinates at)
    {
        var data=s.Data!;var tile=s.Tile(at);var rng=new XxHash32(s.WorldSeed);
        // GetRuinsRewardDefault: a tribe that floods finds a lost city in open ocean (ValidLostCityLocation: off the
        // map edge, unowned, with no city or ruins within two tiles).
        if(!Rules.Movement.IsLand(tile) && data.TribeHasAbility(s.Players[player].TribeId,"flooded")
            && Math.Min(Math.Min(at.X,at.Y),Math.Min(s.Width-1-at.X,s.Height-1-at.Y))>=1 && tile.Owner==0 && tile.Terrain==2
            && !s.Grid.Any(t=>t.DistanceChebyshev(at) is >0 and <=2 && t.Improvement?.Type is 1 or 2))
            return 9;
        var rewards=new List<int>{1,2,8,6,3,4};
        for(var i=0;i<rewards.Count-1;i++) {var j=rng.Range(i,rewards.Count,at.X,at.Y,i);(rewards[i],rewards[j])=(rewards[j],rewards[i]);}
        var movement=data.UnlockedMovementTerrain(s.Players[player].UnlockedTechnologies);
        foreach(var reward in rewards)
        {
            if(reward==6 && !(tile.Terrain is 1 or 2 && movement.Contains(2))) continue;
            // A swordsman needs land and another living player (PlayerExtensions.IsAlive); nature, among the players,
            // always counts as alive, so only water rules it out.
            if(reward==8 && tile.Terrain is 1 or 2) continue;
            // An explorer needs a neighbour the player can enter (TileData.CanBeAccessedByPlayer: unlocked terrain or a
            // bridge) and an unexplored tile within two, the ruins tile left out of both.
            bool Enterable(TileData t)=>movement.Contains(t.Terrain) || t.Improvement is {} imp && data.ImprovementHasAbility(imp.Type,"bridge");
            if(reward==3 && (!s.Grid.Any(t=>t.DistanceChebyshev(at)==1 && Enterable(t)) || !s.Grid.Any(t=>t.DistanceChebyshev(at) is >0 and <=2 && !t.ExploredBy.Contains(player)))) continue;
            if(reward==4 && UnlockableTech(s,player).Count==0) continue;
            return reward;
        }
        return 1;
    }
    IEnumerable<GameAction> RuinsChildren(GameState s,ExamineRuinsAction ruins)
    {
        var at=ruins.Coordinates;var player=ruins.PlayerId;var data=s.Data!;var rng=new XxHash32(s.WorldSeed);
        switch(ruins.Reward)
        {
            case 1: yield return new IncreaseCurrencyAction {PlayerId=player,Source=at,Amount=10};break;
            case 2:
                // ExamineRuinsAction (PopulationGrowth): three population for the current capital, if any.
                if(CurrentCapital(s,player) is {} grown)
                    for(var i=0;i<3;i++) yield return new IncreasePopulationAction {PlayerId=player,Source=at,Target=grown};
                break;
            case 3: yield return new ScoutMoveForwardAction {PlayerId=player,From=at,Seed=rng.GetHash(new int[]{at.X,at.Y})};break;
            case 4:
                var techs=UnlockableTech(s,player);var index=(int)(rng.GetHash(new int[]{at.X,at.Y})%(uint)techs.Count);
                yield return new ResearchAction {PlayerId=player,Type=techs[index],Cost=0};break;
            case 6:
                foreach(var action in SpawnOnOccupiedTile(s,player,44,at)) yield return action;
                yield return new PromoteAction {PlayerId=player,Coordinates=at};break;
            case 9:
                // ExamineRuinsAction (City): the examiner captures the risen city, then routes and connections update.
                yield return new CaptureCityAction {PlayerId=player,Coordinates=at,OldOwnerId=0,PreviousHomeTown=new(0,0),Score=0};
                yield return new UpdateRoutesAction {PlayerId=player,SkipConnections=true};
                yield return new UpdateCityConnectionsAction {PlayerId=player,PlayersToUpdate=[player]};
                break;
            case 8:
                foreach(var action in SpawnOnOccupiedTile(s,player,data.UnitIds["swordsman"],at)) yield return action;
                yield return new PromoteAction {PlayerId=player,Coordinates=at};break;
        }
    }
}
