using Polysharp.Core.Actions;
using Polysharp.Core.Model;
using Polysharp.Core.Rng;

namespace Polysharp.Core.Forward;

public sealed partial class ForwardSimulator
{
    IEnumerable<GameAction> InfiltrationChildren(GameState before,GameState s,GameAction action)
    {
        var data=s.Data!;var player=action.PlayerId;
        if(action is InfiltrateAction infiltration)
        {
            var infiltrator=before.UnitAt(infiltration.Origin)!;
            // InfiltrateAction.Execute: a Moth poisons the city (Poison, 13); any other infiltrator raises a Rebellion (11).
            var moth=data.UnitIds.TryGetValue("moth",out var mothType) && infiltrator.Type==mothType;
            yield return new InfiltrationRewardAction {PlayerId=player,Coordinates=infiltration.Target,Reward=moth?13:11,UnitType=infiltrator.Type};
            yield return new DecreaseScoreAction {PlayerId=player,Source=new(0,0),Amount=5*(data.UnitCost(infiltrator.Type)+(infiltrator.Passenger is {} passenger?data.UnitCost(passenger.Type):0))};
            // The infiltrator dies by ActionUtils.KillUnit, so a poisoned one leaves spores (SpawnSporeResource).
            if(infiltrator.HasEffect(1)) foreach(var spore in Spores(s,player,infiltration.Origin)) yield return spore;
        }
        if(action is not InfiltrationRewardAction reward) yield break;
        var at=reward.Coordinates;var city=s.Tile(at);var movement=data.UnlockedMovementTerrain(s.Players[player].UnlockedTechnologies);
        // The strike on the garrison is an attack (ActionUtils.PerformAttack), which pops its bubble first (fwd_r5 g000136).
        if(city.Unit is {} struck && struck.HasEffect(4)) yield return new BubbleAction {PlayerId=player,UnitId=struck.Id,AddBubble=false};
        var rng=new XxHash32(s.WorldSeed);
        float Value(TileData tile)
        {
            var hash=rng.GetHash(new int[]{tile.X,tile.Y,s.Turn});
            var value=rng.GetHash(new uint[]{hash})*(1f/4294967296f)*.1f;
            if(tile.Improvement?.Type==1) value+=2;
            if(tile.Terrain is 1 or 2) value-=.1f;
            if(tile.Resource is {} resource && tile.Improvement==null && tile.ExploredBy.Contains(player) && ResourceVisible(s,player,resource)) value+=.5f;   // TileData.GetResource
            if(s.Players[player].UnlockedTechnologies.Any(t=>data.TechDefenceBonuses.TryGetValue(t,out var bonuses) && bonuses.GetValueOrDefault(tile.Terrain)>1)) value+=1;
            if(tile.Improvement is {} improvement && data.ImprovementHasAbility(improvement.Type,"poison") && s.Players[player].TribeId!=17) value-=.5f;
            return value;
        }
        // InfiltrationRewardAction.ExecuteDefault: the empty tiles the city rules within its border (GetArea x-major,
        // the city left out) that a new dagger could stand on (PathFinder.IsTileAccessible), or a pirate once water is
        // unlocked; the city itself too when no defender survives. Best first, at most min(5, level).
        // A Rebellion spawns daggers (a pirate standing in for water once it is unlocked); Poison spawns bug eggs only.
        var poison=reward.Reward==13;
        var spawnType=poison?OverrideUnit(s,player,data.UnitIds["bugegg"]):OverrideUnit(s,player,37);
        var dagger=Rules.Movement.CreateForUnit(s,new UnitState {Owner=player,Type=spawnType,X=at.X,Y=at.Y});
        var pirate=!poison && movement.Contains(1)?Rules.Movement.CreateForUnit(s,new UnitState {Owner=player,Type=data.UnitIds["pirate"],X=at.X,Y=at.Y}):null;
        bool Standable(TileData t)=>Rules.Movement.IsTileAccessible(s,t,t,dagger) || pirate!=null && Rules.Movement.IsTileAccessible(s,t,t,pirate);
        var options=s.Grid.Where(t=>t.DistanceChebyshev(at)<=city.Improvement!.BorderSize && (t.X!=at.X || t.Y!=at.Y) && t.RulingCity==at && t.Unit==null && Standable(t))
            .OrderBy(t=>t.X).ThenBy(t=>t.Y).ToList();
        if(city.Unit is null or {Hp:<=0}) options.Add(city);
        var candidates=options.OrderByDescending(Value).Take(Math.Min(5,city.Improvement!.Level)).ToArray();
        if(s.UnitAt(at) is {Hp:<=0}) yield return new KillUnitAction {PlayerId=player,Coordinates=at};
        foreach(var tile in candidates)
        {
            yield return new TrainAction {PlayerId=player,Coordinates=new(tile.X,tile.Y),Type=spawnType,Cost=0,LookCoordinates=at};
            // ... on water only a pirate could stand on, the new unit embarks.
            if(pirate!=null && Rules.Movement.IsWater(tile) && !Rules.Movement.IsTileAccessible(s,tile,tile,dagger))
                yield return new EmbarkAction {PlayerId=player,Coordinates=new(tile.X,tile.Y)};
        }
        // ... then, pushed before the spawns, a surviving defender is poisoned, and a Rebellion takes the city's production.
        if(poison && city.Unit is {Hp:>0})
            yield return new PoisonUnitAction {PlayerId=player,Origin=at,Target=at};
        if(!poison)
            yield return new IncreaseCurrencyAction {PlayerId=player,Source=at,Amount=city.Improvement.Level+city.Improvement.Production-1+(at==s.Players[city.Owner].StartPos?1:0)};
    }
}
