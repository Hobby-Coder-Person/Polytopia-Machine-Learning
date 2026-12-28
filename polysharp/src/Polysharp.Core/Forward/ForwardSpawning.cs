using Polysharp.Core.Actions;
using Polysharp.Core.Model;
using Polysharp.Core.Rules;

namespace Polysharp.Core.Forward;

public sealed partial class ForwardSimulator
{
    static int OverrideUnit(GameState s,int player,int type)
    {
        var data=s.Data!;var tribe=data.RawTribes[s.Players[player].TribeId];
        if(tribe.TryGetProperty("unitOverrides",out var overrides))
            foreach(var replacement in overrides.EnumerateObject())
                if(data.UnitIds[replacement.Name]==type) type=data.UnitIds[replacement.Value.GetString()!];
        return type;
    }
    /// <summary>Build 2.18.0.16751 and later push a HoudiniAction before killing an occupant (not version-gated, so it
    /// also appears when an older game is replayed there). False models build 2.17.3: trace replays set it from the
    /// trace header's ``build`` (absent in traces recorded before the update).</summary>
    public bool HoudiniOnOccupiedSpawn { get; set; } = true;
    IEnumerable<GameAction> SpawnOnOccupiedTile(GameState s,int player,int type,WorldCoordinates at)
    {
        var data=s.Data!;type=OverrideUnit(s,player,type);
        // ActionUtils.TrainUnitOnOccupiedSpace pushes the training, then the occupant's push (TryPushUnitDefault) or
        // its death (since 2.18, KillUnitAction then a no-op HoudiniAction, for every rules version), then a reveal of a
        // hidden occupant; the stack runs them backwards.
        if(s.UnitAt(at) is {} displaced)
        {
            if(Rules.Movement.IsInvisible(s,displaced,player)) yield return new RevealAction {PlayerId=player,Origin=new(-1,-1),Coordinates=at};
            // TryPushUnitDefault: from the way the occupant faces (the opposite for another player's unit), try the
            // directions 0, -1, +1, -2, +2, -3, +3, -4 for an empty tile one step of PathFinder.GetPath away; a vehicle
            // on water keeps the first dry tile as a last resort.
            var directions=new WorldCoordinates[]{new(-1,-1),new(-1,0),new(-1,1),new(0,1),new(1,1),new(1,0),new(1,-1),new(0,-1)};
            var facing=(displaced.Direction+(displaced.Owner==player?0:4))%8;
            // A centipede segment pushes along its body: UnitState.LeaderDirection / FollowerDirection, and for a middle
            // segment their GridDirections.Average (the sum's direction, or two steps round when they cancel).
            int? Toward(int id)=>s.AllUnits().FirstOrDefault(u=>u.Id==id) is {} other ? Rules.Movement.DirectionOf(new(displaced.X,displaced.Y),new(other.X,other.Y)) : 0;
            if(displaced.Follower!=0 && displaced.Leader!=0)
            {
                var a=directions[Toward(displaced.Leader)!.Value];var b=directions[Toward(displaced.Follower)!.Value];
                var sum=new WorldCoordinates(a.X+b.X,a.Y+b.Y);
                facing=sum is {X:0,Y:0} ? (Toward(displaced.Leader)!.Value+2)%8 : Rules.Movement.DirectionOf(new(0,0),sum);
            }
            else if(displaced.Follower!=0) facing=Toward(displaced.Follower)!.Value;
            else if(displaced.Leader!=0) facing=Toward(displaced.Leader)!.Value;
            var settings=Rules.Movement.CreateForUnit(s,displaced);
            // PathFinder.GetPath refuses a destination the unit may not finish on (IsAllowedToFinishOnTile: a city its
            // infiltrator would take, a peace partner's city; fwd_r6 g000047).
            List<WorldCoordinates>? Step(WorldCoordinates to)=>!Rules.Movement.IsAllowedToFinishOnTile(s,settings,s.Tile(to)) ? null : PathFinder.GetPath(s,at,to,10,
                (next,from)=>Rules.Movement.IsTileAccessible(s,s.Tile(next),s.Tile(from),settings),(next,from)=>Rules.Movement.EnterCost(s,displaced,next,from));
            var vehicle=data.UnitHasAbility(displaced.Type,"carry");
            List<WorldCoordinates>? path=null;WorldCoordinates? fallback=null;
            foreach(var offset in new[]{0,-1,1,-2,2,-3,3,-4})
            {
                var d=directions[(facing+offset+8)%8];var target=new WorldCoordinates(at.X+d.X,at.Y+d.Y);
                if(!s.InBounds(target) || s.UnitAt(target)!=null) continue;
                if(vehicle && Rules.Movement.IsWater(s.Tile(at)) && !Rules.Movement.IsWater(s.Tile(target)) && fallback==null) {fallback=target;continue;}
                if((path=Step(target))!=null) break;
            }
            if(path==null && fallback is {} dry) path=Step(dry);
            if(path!=null) yield return new MoveAction {PlayerId=displaced.Owner,UnitId=displaced.Id,Reason=2,Path=path};
            else
            {
                if(HoudiniOnOccupiedSpawn) yield return new HoudiniAction {PlayerId=player,Coordinates=at};
                yield return new KillUnitAction {PlayerId=player,Coordinates=at};
            }
        }
        yield return new TrainAction {PlayerId=player,Type=type,Coordinates=at,Cost=0,LookCoordinates=new(-1,-1)};
    }
}
