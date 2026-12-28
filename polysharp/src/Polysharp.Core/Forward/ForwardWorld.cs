using Polysharp.Core.Actions;
using Polysharp.Core.Model;
using Polysharp.Core.Rules;

namespace Polysharp.Core.Forward;

public sealed partial class ForwardSimulator
{
    static int EmbassyIncome(GameState s,int host,int guest)
    {
        var relation=s.Relation(host,guest);
        if(relation.EmbassyLevel<=0) return 0;
        var reverse=s.Relation(guest,host);
        if(reverse.State!=1)
        {
            var ids=s.Players.Keys.ToArray();var current=Array.IndexOf(ids,s.ActivePlayerId);
            bool Peaceful(int id,int attackedTurn)=>s.Turn-attackedTurn>1 || s.Turn-attackedTurn==1 && Array.IndexOf(ids,id)<current;
            if(!Peaceful(guest,reverse.LastAttackTurn) || !Peaceful(host,relation.LastAttackTurn)) return 0;
        }
        return 2*relation.EmbassyLevel*(relation.State==1?2:1);
    }
    static IEnumerable<TileData> Area(GameState s,WorldCoordinates center,int radius)
    {
        var tiles=s.Grid.Where(t=>t.DistanceChebyshev(center)<=radius).OrderBy(t=>t.X).ThenBy(t=>t.Y).ToArray();
        var keys=tiles.Select(t=>(float)(Math.Abs(t.X-center.X)+Math.Abs(t.Y-center.Y))).ToArray();
        Array.Sort(keys,tiles);
        return tiles;
    }

    /// <summary>TaskBase.Reset on the player's Pacifist task (an attack ends the peaceful streak).</summary>
    internal static void ResetPacifist(GameState s,int player)
    {
        if(s.Players.TryGetValue(player,out var p) && p.Tasks.FirstOrDefault(t=>t.NativeType=="PacifistTask") is {IsCompleted:false} pacifist) pacifist.Counter=0;
    }
    /// <summary>ImprovementExtensions.CalculateImprovementPopulationAtLevel: the improvement's reward population plus,
    /// for one that grows, its level times its growth population.</summary>
    static int ImprovementPopulation(IO.GameLogicData data,ImprovementState improvement)
    {
        if(!data.RawImprovements.TryGetValue(improvement.Type,out var raw)) return 0;
        var population=0;
        if(raw.TryGetProperty("rewards",out var flat)) population+=flat.EnumerateArray().Sum(r=>Number(r,"population"));
        if(Number(raw,"maxLevel")>0 && raw.TryGetProperty("growthRewards",out var growth))
            population+=improvement.Level*growth.EnumerateArray().Sum(r=>Number(r,"population"));
        return population;
    }
    /// <summary>PlayerExtensions.GetCurrentCapitalCoordinates: the start tile while the player owns it, else their
    /// first city in tile order, else none.</summary>
    static WorldCoordinates? CurrentCapital(GameState s,int player)
    {
        var start=s.Players[player].StartPos;
        if(s.InBounds(start) && s.Tile(start).Owner==player) return start;
        return s.Grid.FirstOrDefault(t=>t.Owner==player && t.Improvement?.Type==1) is {} first ? new WorldCoordinates(first.X,first.Y) : null;
    }
    /// <summary>PlayerExtensions.IsAlive: nature always; under the Cities death condition owning a city, under Units a city
    /// and a unit too; under any other condition always.</summary>
    static bool IsAlive(GameState s,int player)
    {
        if(player==255 || s.PlayerDeathCondition is not (0 or 1)) return true;
        if(!s.Players.ContainsKey(player) || !s.Grid.Any(t=>t.Owner==player && t.Improvement?.Type==1)) return false;
        return s.PlayerDeathCondition!=1 || s.AllUnits().Any(u=>u.Owner==player);
    }
    /// <summary>UnitState.IsFreezable: someone else's unit, with no peace or peace cooldown, not already frozen.</summary>
    static bool FreezableUnit(GameState s,int player,UnitState? unit) =>
        unit!=null && unit.Owner!=player && s.Relation(player,unit.Owner).State is not (1 or 3) && !unit.HasEffect(0);
    /// <summary>TileData.IsFreezable: an explored tile (the player's own, if asked) that is water, ocean or flooded,
    /// or of another climate; a tile already of the player's climate only for a visible freezable unit on it.
    /// (Skins are not recorded; the oracle's games use none, so tile and player skins always match.)</summary>
    static bool FreezableTile(GameState s,int player,TileData tile,bool onlyOwnedTiles)
    {
        if(onlyOwnedTiles && tile.Owner!=player || !tile.ExploredBy.Contains(player)) return false;
        if(tile.Terrain is 1 or 2 || tile.Effects.Contains(1)) return true;
        if(tile.Climate!=s.Players[player].TribeId) return true;
        var unit=tile.Unit is {} u && !Rules.Movement.IsInvisible(s,u,player)?u:null;
        return FreezableUnit(s,player,unit);
    }

    IEnumerable<GameAction> Sight(GameState s,int player,WorldCoordinates center,int radius)
    {
        if(s.Tile(center).Terrain==4) radius=2;
        foreach(var tile in Area(s,center,radius))
            if(!tile.ExploredBy.Contains(player)) yield return new ExploreAction { PlayerId=player,Coordinates=new(tile.X,tile.Y) };
    }
    IEnumerable<GameAction> WorldChildren(GameState before,GameState s,GameAction action)
    {
        var data=s.Data!;var player=action.PlayerId;
        // ModifyDiplomacyRelationsFromAttack pushes DestroyEmbassy(attacker,defender) then (defender,attacker).
        var attacks=s.AttacksToSettle.ToArray();s.AttacksToSettle.Clear();
        foreach(var (attacker,defender) in attacks)
        {
            yield return new OpponentAction("DestroyEmbassyAction") {PlayerId=defender,OpponentId=attacker};
            yield return new OpponentAction("DestroyEmbassyAction") {PlayerId=attacker,OpponentId=defender};
        }
        switch(action)
        {
            case EstablishEmbassyAction embassy:
                var embassyCapital=s.Grid.First(t=>t.CapitalOf==embassy.OpponentId);
                foreach(var visible in s.Grid.Where(t=>t.DistanceChebyshev(new(embassyCapital.X,embassyCapital.Y))<=1 && !t.ExploredBy.Contains(player)).OrderBy(t=>t.X).ThenBy(t=>t.Y).Reverse())
                    yield return new ExploreAction {PlayerId=player,Coordinates=new(visible.X,visible.Y)};
                break;
            case RunDeferredAction:
                if(s.RoutesDirty) {s.RoutesDirty=false;yield return new UpdateRoutesAction {PlayerId=player};}
                break;
            case MoveAction move:
                var unit=s.AllUnits().First(u=>u.Id==move.UnitId);var destination=move.Path[0];
                // MoveAction: ActionUtils.WillUnitEmbark decides an embark or a disembark at the destination.
                switch(Rules.Movement.EmbarkStatus(s,unit,s.Tile(destination)))
                {
                    case 1: yield return new EmbarkAction { PlayerId=player,Coordinates=destination }; break;
                    case 2 when unit.Passenger!=null: yield return new DisembarkAction { PlayerId=player,Coordinates=destination }; break;
                }
                foreach(var position in move.Path.AsEnumerable().Reverse().Skip(1))
                    foreach(var explore in Sight(s,player,position,data.UnitHasAbility(unit.Type,"scout")?2:1).Cast<ExploreAction>())
                        yield return explore;
                // MoveAction.ExecuteDefault pushes the poison step, the bubble added on a flooded tile (CheckBubbleStep), the
                // tentacle strike, then (not on a push) autofreeze, stomp/tentacles, autoheal, autoflood and algae, then the
                // bubble's removal (RemoveBubble), then the explores; the stack runs them backwards (fwd_r8, fwd_r9).
                // RemoveBubble: the bubble pops on land (TileData.IsLand: field, forest, mountain or ice) that is not wetland.
                if(data.UnitHasAbility(unit.Type,"amphibious") && s.Tile(destination).Terrain is 3 or 4 or 5 or 6 && !Rules.Movement.IsWetland(s.Tile(destination)) && unit.HasEffect(4))
                    yield return new BubbleAction {PlayerId=player,UnitId=unit.Id,AddBubble=false};
                if(move.Reason!=2 && data.UnitHasAbility(unit.Type,"algae"))
                    foreach(var position in move.Path.AsEnumerable().Reverse())
                        if(s.Tile(position).Terrain is 1 or 2 && !s.Tile(position).Effects.Contains(4))
                            yield return new BuildAction {PlayerId=unit.Owner,Coordinates=position,Type=55,DeductCost=false};
                if(move.Reason!=2 && data.UnitHasAbility(unit.Type,"autoflood") && s.Tile(destination).Terrain is 3 or 5 && !s.Tile(destination).Effects.Contains(1))
                    yield return new CoordinatesAction("FloodTileAction") {PlayerId=player,Coordinates=destination};
                if(move.Reason!=2 && (data.UnitHasAbility(unit.Type,"stomp") || data.UnitHasAbility(unit.Type,"tentacles")))
                    foreach(var hit in AreaDamage(s,unit,destination,record:false)) yield return hit;   // ActionExecutor records a moving Jelly's strikes
                if(move.Reason!=2 && (data.UnitHasAbility(unit.Type,"autofreeze") || data.UnitHasAbility(unit.Type,"moonifreeze")))
                    yield return new CoordinatesAction("FreezeAreaAction") { PlayerId=player,Coordinates=destination };
                // ActionUtils.getTentacleOwner: an opponent's unfrozen Jelly without a peace treaty with the mover, the healthiest first.
                if(s.Tile(destination).Effects.Contains(3))
                {
                    // MapDataExtensions.GetTileNeighbors is GetArea (x-major, not distance-sorted); ties keep the first.
                    var tentacleOwner=Area(s,destination,1).OrderBy(t=>t.X).ThenBy(t=>t.Y).Select(t=>t.Unit).Where(u=>u!=null && u.Owner!=255 && u.Owner!=unit.Owner && !Rules.Movement.HasActivePeaceTreaty(s,u,unit.Owner) && data.UnitHasAbility(u.Type,"tentacles") && !u.HasEffect(0)).OrderByDescending(u=>u!.Hp).FirstOrDefault();
                    if(tentacleOwner!=null) yield return new AttackAction {PlayerId=tentacleOwner.Owner,Origin=new(tentacleOwner.X,tentacleOwner.Y),Target=destination,Damage=Combat.AttackDamage(s,tentacleOwner,unit),Animation=3};
                }
                if(data.UnitHasAbility(unit.Type,"amphibious"))
                {
                    if(!unit.HasEffect(4) && s.Tile(destination).Effects.Contains(1) && s.Players[player].UnlockedTechnologies.Any(t=>data.RawTechs[t].TryGetProperty("abilityUnlocks",out var unlocks) && unlocks.EnumerateArray().Any(a=>a.GetString()=="bubble"))) yield return new BubbleAction {PlayerId=player,UnitId=unit.Id,AddBubble=true};
                }
                if(s.Tile(destination).Improvement is {} poisonTile && data.ImprovementHasAbility(poisonTile.Type,"poison") && s.Players[unit.Owner].TribeId!=17 && !data.UnitHasAbility(unit.Type,"fly"))
                    yield return new PoisonUnitAction {PlayerId=unit.Owner,Origin=destination,Target=destination};
                if(unit.Follower!=0 && s.AllUnits().FirstOrDefault(u=>u.Id==unit.Follower) is {} follower && Math.Max(Math.Abs(follower.X-destination.X),Math.Abs(follower.Y-destination.Y))>1)
                    yield return new MoveAction {PlayerId=follower.Owner,UnitId=follower.Id,Reason=0,Path=[move.Path[^1],new(follower.X,follower.Y)]};
                // MoveCommand / AttackCommand push the reselect, not MoveAction: a pushed unit or a following segment gets none
                // (fwd_r8 g000035).
                if(move.Reason!=2 && unit.Leader==0) yield return new ReselectAction {PlayerId=player,UnitId=unit.Id};
                break;
            case ExploreAction explore:
                s.RoutesDirty=true;
                if(s.Tile(explore.Coordinates).Improvement?.Type==47)
                {
                    // ActionUtils.OnRevealLighthouseTile: the lighthouse levels up and feeds the current capital, if any.
                    yield return new ImprovementLevelUpAction { PlayerId=player,Coordinates=explore.Coordinates };
                    if(CurrentCapital(s,player) is {} lighthouseCapital)
                        yield return new IncreasePopulationAction { PlayerId=player,Source=explore.Coordinates,Target=lighthouseCapital };
                    if(!s.Players[player].Tasks.Any(t=>t.NativeType=="ExploreLightHouseTask")) yield return new TaskAction("EnableTaskAction") {PlayerId=player,Type=8};
                    // OnRevealLighthouseTile checks the task (GameState.CheckTask) itself: its completion runs before the
                    // explore's own score (fwd_r2 g000107).
                    if(s.Players[player].Tasks.FirstOrDefault(t=>t.NativeType=="ExploreLightHouseTask") is {IsStarted:true,IsCompleted:false} lighthouses
                        && s.Grid.Count(t=>t.Improvement?.Type==47 && t.ExploredBy.Contains(player))>=4)
                    {
                        lighthouses.IsCompleted=true;
                        yield return new TaskAction("TaskCompletedAction") {PlayerId=player,Type=8};
                    }
                }
                yield return new IncreaseScoreAction { PlayerId=player,Source=explore.Coordinates,Amount=5 };
                var tile=s.Tile(explore.Coordinates);
                foreach(var other in new[] { tile.Improvement?.Type==1?tile.Owner:0,tile.Unit is { } seen && !seen.HasEffect(3)?seen.Owner:0 }.Distinct())
                    if(other!=0 && other!=255 && other!=player && !s.Players[player].KnownPlayers.Contains(other))
                        yield return new MeetAction { PlayerId=player,OtherPlayerId=other,Coordinates=explore.Coordinates,RewardMultiplier=3 };
                break;
            case RevealAction reveal:
                var revealedOwner=s.UnitAt(reveal.Coordinates)!.Owner;
                if(revealedOwner!=player && !s.Players[player].KnownPlayers.Contains(revealedOwner)) yield return new MeetAction {PlayerId=player,OtherPlayerId=revealedOwner,Coordinates=reveal.Coordinates,RewardMultiplier=3};
                break;
            case MeetAction meet:
                if(!before.Players[player].KnownPlayers.Contains(meet.OtherPlayerId))
                {
                    // MeetAction.GetReward (version 123): 1 + 2 per thousand of the other's score (up to 5), and 2 more
                    // for meeting player 1 in a two-player game (PlayerCount leaves out nature).
                    var reward=1+2*Math.Min(5,(int)Math.Ceiling((float)s.Players[meet.OtherPlayerId].Score/1000));
                    if(s.Players.Keys.Count(id=>id!=255)==2 && meet.OtherPlayerId==1) reward+=2;
                    yield return new IncreaseCurrencyAction { PlayerId=player,Source=meet.Coordinates,Amount=reward };
                }
                if(s.Players[player].UnlockedTechnologies.Contains(data.TechIds["diplomacy"]))
                    foreach(var capital in s.Grid.Where(t=>t.CapitalOf==meet.OtherPlayerId && !t.ExploredBy.Contains(player)))
                        yield return new ExploreAction {PlayerId=player,Coordinates=new(capital.X,capital.Y)};
                break;
            case TrainAction train:
                // ActionUtils.TrainUnit -> CheckStepOnPoison: a unit trained onto a poisonous improvement is poisoned
                // (by the tile's owner) unless its tribe resists poison or it flies.
                if(!train.Aborted && s.Tile(train.Coordinates).Improvement is {} trainedOn && data.ImprovementHasAbility(trainedOn.Type,"poison")
                    && !data.TribeHasAbility(s.Players[player].TribeId,"poisonresist") && !data.UnitHasAbility(train.Type,"fly"))
                    yield return new PoisonUnitAction {PlayerId=s.Tile(train.Coordinates).Owner,Origin=train.Coordinates,Target=train.Coordinates};
                if(data.UnitHasAbility(train.Type,"independent")) s.UnitAt(train.Coordinates)!.Home=new(-1,-1);
                if(data.UnitHasAbility(train.Type,"tentacles"))
                    foreach(var hit in AreaDamage(s,s.UnitAt(train.Coordinates)!,train.Coordinates,record:false)) yield return hit;   // ActionExecutor records a new Jelly's strikes
                foreach(var explore in Sight(s,player,train.Coordinates,data.UnitHasAbility(train.Type,"scout")?2:1)) yield return explore;
                // (TrainAction embarks a land unit trained on water only before version 116; an infiltration does it itself.)
                break;
            case UpgradeAction upgrade:
                foreach(var explore in Sight(s,player,upgrade.Coordinates,data.UnitHasAbility(upgrade.Type,"scout")?2:1)) yield return explore;
                yield return new IncreaseScoreAction { PlayerId=player,Amount=5*(upgrade.Cost!=0?upgrade.Cost:data.UnitCost(upgrade.Type)-data.UnitCost(before.UnitAt(upgrade.Coordinates)!.Type)),Source=upgrade.Coordinates };
                break;
            case ResearchAction research when research.Type==data.TechIds["diplomacy"]:
                foreach(var t in s.Grid.Where(t=>t.CapitalOf is {} capital && capital!=player && s.Players[player].KnownPlayers.Contains(capital) && !t.ExploredBy.Contains(player)))
                    yield return new ExploreAction { PlayerId=player,Coordinates=new(t.X,t.Y) };
                break;
            case AttackAction attack:
                var striker=s.UnitAt(attack.Origin);var victim=s.UnitAt(attack.Target)!;
                GameAction? retaliation=null;   // AttackCommand: the splash hits come before the retaliation (fwd_r2 g000001)
                if(striker!=null && data.UnitHasAbility(striker.Type,"drench") && s.Tile(attack.Target).Terrain is 3 or 5 && !s.Tile(attack.Target).Effects.Contains(1))
                    yield return new CoordinatesAction("FloodTileAction") {PlayerId=striker.Owner,Coordinates=attack.Target};
                if(victim.HasEffect(4)) yield return new BubbleAction {PlayerId=player,UnitId=victim.Id,AddBubble=false};
                if(victim.Hp<=0)
                {
                    // ActionUtils.PerformAttack kills in the attack's own player's name (an explosion's poison hit has the victim as origin).
                    yield return new KillUnitAction { PlayerId=player,Coordinates=attack.Target };
                    if(attack.ShouldMoveToTarget)
                        yield return new MoveAction { PlayerId=player,UnitId=striker!.Id,Reason=1,Path=[attack.Target,attack.Origin] };
                    if(striker!=null && data.UnitHasAbility(striker.Type,"consumed"))
                        yield return new KillUnitAction {PlayerId=striker.Owner,Coordinates=attack.Origin};
                    if(striker!=null && attack.CommandOrigin==attack.Origin && data.UnitHasAbility(striker.Type,"eat"))
                    {
                        var tail=striker;
                        while(tail.Follower!=0 && s.AllUnits().FirstOrDefault(u=>u.Id==tail.Follower) is {} nextTail) tail=nextTail;
                        yield return new EatAction {PlayerId=striker.Owner,Eater=tail.Id};
                    }
                }
                else if(attack.Animation==1 && striker!=null && attack.CommandOrigin==attack.Origin)
                {
                    if(data.UnitHasAbility(striker.Type,"convert"))
                    {
                        yield return new ReselectAction {PlayerId=player,UnitId=striker.Id};
                        yield return new ConvertAction {PlayerId=player,Origin=attack.Origin,Target=attack.Target};
                        break;
                    }
                    if(data.UnitHasAbility(striker.Type,"poison")) yield return new PoisonUnitAction { PlayerId=player,Origin=attack.Origin,Target=attack.Target };
                    if(attack.Animation==1 && !victim.HasEffect(0) && !data.UnitHasAbility(victim.Type,"stiff") && !data.UnitHasAbility(striker.Type,"surprise") && data.UnitCombat[victim.Type].Attack>0
                        && s.Tile(attack.Origin).DistanceChebyshev(attack.Target)<=data.UnitCombat[victim.Type].Range
                        // BattleHelpers.CanDefenderRetaliate: the attacker must be one of the defender's attack options
                        // (UnitDataExtensions.GetAttackOptions: no centipede segment; a tile its player has explored,
                        // holding a unit visible to them).
                        && victim.Leader==0 && before.Tile(attack.Origin).ExploredBy.Contains(victim.Owner)
                        // AttackCommand.ExecuteDefault skips GetBattleResults for a peace partner's unit: no retaliation.
                        && !Rules.Movement.HasActivePeaceTreaty(before,before.UnitAt(attack.Target)!,striker.Owner)
                        && !Rules.Movement.IsInvisible(before,before.UnitAt(attack.Origin)!,victim.Owner))
                        retaliation=new AttackAction { PlayerId=player,Origin=attack.Target,Target=attack.Origin,Damage=Combat.RetaliationDamage(before,before.UnitAt(attack.Origin)!,before.UnitAt(attack.Target)!),Animation=1 };
                }
                if(victim.Hp>0 && striker!=null && data.UnitHasAbility(striker.Type,"poison") && attack.CommandOrigin!=attack.Origin)
                    yield return new PoisonUnitAction {PlayerId=player,Origin=attack.Origin,Target=attack.Target};
                if(attack.Animation==1 && attack.CommandOrigin==attack.Origin && striker!=null && data.UnitHasAbility(striker.Type,"splash"))
                    foreach(var hit in AreaDamage(before,before.UnitAt(attack.Origin)!,attack.Target)) yield return hit;
                if(retaliation!=null) yield return retaliation;
                break;
            case FreezeUnitAction freezing:
                if(before.UnitAt(freezing.Target)!=null) ResetPacifist(s,player);   // FreezeUnitAction.ExecuteDefault
                // ... a damaging freeze is an attack (ActionUtils.PerformAttack), which pops a bubble.
                if(freezing.Damage>0 && s.UnitAt(freezing.Target) is {Hp:>0} chilled && chilled.HasEffect(4))
                    yield return new BubbleAction {PlayerId=player,UnitId=chilled.Id,AddBubble=false};
                if(s.UnitAt(freezing.Target) is {Hp:<=0}) yield return new KillUnitAction {PlayerId=player,Coordinates=freezing.Target};
                break;
            case KillUnitAction kill:
                var dead=before.UnitAt(kill.Coordinates)!;
                yield return new DecreaseScoreAction { PlayerId=dead.Owner,Amount=5*(data.UnitCost(dead.Type)+(dead.Passenger is {} passenger?data.UnitCost(passenger.Type):0)),Source=dead.Home };
                if(dead.HasEffect(1)) foreach(var spore in Spores(s,player,kill.Coordinates)) yield return spore;
                if(dead.Follower!=0 && s.AllUnits().FirstOrDefault(u=>u.Id==dead.Follower) is {} newHead)
                    yield return new UpgradeAction {PlayerId=newHead.Owner,Coordinates=new(newHead.X,newHead.Y),Type=data.UnitIds["centipede"],Cost=0};
                break;
            case ConvertAction converted:
                var convertedUnit=before.UnitAt(converted.Target)!;var convertedWorth=5*(data.UnitCost(convertedUnit.Type)+(convertedUnit.Passenger is {} convertedPassenger?data.UnitCost(convertedPassenger.Type):0));
                foreach(var explore in Sight(s,player,converted.Target,data.UnitHasAbility(convertedUnit.Type,"scout")?2:1)) yield return explore;
                yield return new DecreaseScoreAction {PlayerId=convertedUnit.Owner,Source=new(0,0),Amount=convertedWorth};
                yield return new IncreaseScoreAction {PlayerId=player,Source=converted.Target,Amount=convertedWorth};
                if(s.UnitAt(converted.Origin) is {} converter && data.UnitHasAbility(converter.Type,"consumed"))
                    yield return new KillUnitAction {PlayerId=player,Coordinates=converted.Origin};
                break;
            case EatAction eat:
                var eater=s.AllUnits().FirstOrDefault(u=>u.Id==eat.Eater);
                if(eater!=null && eater.Follower!=before.AllUnits().First(u=>u.Id==eat.Eater).Follower)
                {
                    var segment=s.AllUnits().First(u=>u.Id==eater.Follower);var at=new WorldCoordinates(segment.X,segment.Y);
                    yield return new IncreaseScoreAction {PlayerId=segment.Owner,Amount=5*data.UnitCost(segment.Type),Source=at};
                    foreach(var explore in Sight(s,segment.Owner,at,1)) yield return explore;
                }
                break;
            case DisembarkAction landing:
                // DisembarkAction.ExecuteDefault pushes a growing passenger's first upgrade when it is over two turns
                // old, then the score drop (no source); run backwards.
                yield return new DecreaseScoreAction { PlayerId=player,Amount=5*data.UnitCost(before.UnitAt(landing.Coordinates)!.Type),Source=new(0,0) };
                if(s.UnitAt(landing.Coordinates) is {} landed && data.UnitHasAbility(landed.Type,"grow") && s.Turn-landed.CreatedTurn>2)
                {
                    var landedType=data.UnitIds.First(p=>p.Value==landed.Type).Key;
                    foreach(var next in data.RawUnits.Where(p=>p.Value.TryGetProperty("upgradesFrom",out var from) && from.GetString()==landedType).Take(1))
                        yield return new UpgradeAction {PlayerId=player,Coordinates=landing.Coordinates,Type=next.Key,Cost=0};
                }
                break;
            case EmbarkAction boarding:
                if(s.UnitAt(boarding.Coordinates) is {} vessel && data.UnitHasAbility(vessel.Type,"stomp"))
                    foreach(var hit in AreaDamage(s,vessel,boarding.Coordinates)) yield return hit;
                break;
            case CaptureCityAction capture:
                // CaptureCityAction.ExecuteDefault pushes the explores of every unexplored tile within the border
                // (GetArea, x-major), then the embassy removals, then a city explore for each player with a level-2
                // embassy with the captor; the stack runs them backwards.
                foreach(var watcher in s.Players.Values.Where(p=>s.Relation(p.Id,player).EmbassyLevel>=2).Reverse().ToList())
                    if(!s.Tile(capture.Coordinates).ExploredBy.Contains(watcher.Id))
                        yield return new ExploreAction {PlayerId=watcher.Id,Coordinates=capture.Coordinates};
                if(s.Players.ContainsKey(capture.OldOwnerId))
                {
                    yield return new OpponentAction("DestroyEmbassyAction") {PlayerId=player,OpponentId=capture.OldOwnerId};
                    yield return new OpponentAction("DestroyEmbassyAction") {PlayerId=capture.OldOwnerId,OpponentId=player};
                }
                // CaptureCityAction.RemoveEmbassies: a captured capital loses every embassy in it.
                if(before.Tile(capture.Coordinates).CapitalOf is {} capitalOwner && capitalOwner!=0 && before.Players.ContainsKey(capitalOwner))
                    foreach(var guest in before.Players.Keys.Where(q=>q!=capitalOwner && before.Relation(capitalOwner,q).EmbassyLevel>0).Reverse().ToList())
                        yield return new OpponentAction("DestroyEmbassyAction") {PlayerId=guest,OpponentId=capitalOwner};
                foreach(var revealedTile in s.Grid.Where(t=>t.DistanceChebyshev(capture.Coordinates)<=s.Tile(capture.Coordinates).Improvement!.BorderSize && !t.ExploredBy.Contains(player)).OrderBy(t=>t.X).ThenBy(t=>t.Y).Reverse().ToList())
                    yield return new ExploreAction {PlayerId=player,Coordinates=new(revealedTile.X,revealedTile.Y)};
                // CaptureCityAction.ExecuteDefault, like ExpandCityAction: for each tile of the city area (GetCityAreaSorted,
                // reversed) a Polaris freeze or else RestoreClimate, then CheckSurroundingArea (fwd_r8 g000045).
                foreach(var areaTile in Area(s,capture.Coordinates,s.Tile(capture.Coordinates).Improvement!.BorderSize).Where(t=>t.RulingCity==null || t.RulingCity==capture.Coordinates).ToList())
                {
                    var at=new WorldCoordinates(areaTile.X,areaTile.Y);
                    foreach(var update in SurroundingLevels(s,player,at)) yield return update;
                    if(s.Players[player].TribeId==16) yield return new FreezeTileAction { PlayerId=player,Coordinates=at };
                    else if(areaTile.Climate==16 && areaTile.Terrain is 3 or 4 or 5) yield return new ClimateChangeAction {PlayerId=player,Coordinates=at,Climate=s.Players[player].TribeId};
                }
                if(s.Players.ContainsKey(capture.OldOwnerId)) yield return new DecreaseScoreAction {PlayerId=capture.OldOwnerId,Amount=CityWorth(before.Tile(capture.Coordinates).Improvement!),Source=new(0,0)};
                if(s.PlayerDeathCondition!=2 && s.Players.TryGetValue(capture.OldOwnerId,out var defeated) && defeated.Cities==0)
                    yield return new WipePlayerAction {PlayerId=player,TargetPlayerId=capture.OldOwnerId};
                // CaptureCityAction.ExecuteDefault: GameState.TryGetWinner's GameOverAction runs after the wipe, before the
                // claimed tiles' scores (fwd_r2 g000080).
                if(HasWinner(s)) yield return new CoordinatesAction("GameOverAction") {PlayerId=player};
                foreach(var claimed in Area(s,capture.Coordinates,Math.Max(1,s.Tile(capture.Coordinates).Improvement!.BorderSize)))
                    if(claimed.Owner==player && before.Tile(new(claimed.X,claimed.Y)).Owner!=player)
                    {
                        var worth=20;
                        if(claimed.Improvement is {} improvement && improvement.Type!=1)
                        {
                            worth+=improvement.BaseScore;
                            if(data.RawImprovements[improvement.Type].TryGetProperty("growthRewards",out var capturedGrowthRewards))
                                worth+=improvement.Level*capturedGrowthRewards.EnumerateArray().Sum(r=>Number(r,"score"));
                        }
                        if(s.Players.ContainsKey(capture.OldOwnerId)) yield return new DecreaseScoreAction {PlayerId=capture.OldOwnerId,Amount=worth,Source=new(0,0)};
                        yield return new IncreaseScoreAction { PlayerId=player,Amount=worth,Source=new(claimed.X,claimed.Y) };
                    }
                // GameState.CheckTask(Metropolis) for a captured city above level 1 completes the task before the route
                // and connection updates run (fwd_r3 g000048).
                if(s.Tile(capture.Coordinates).Improvement!.Level>1 && s.Players[player].Tasks.FirstOrDefault(t=>t.NativeType=="MetropolisTask") is {IsStarted:true,IsCompleted:false} metropolis
                    && s.Grid.Any(t=>t.Owner==player && t.Improvement is {Type:1,Level:>=5}))
                {
                    metropolis.IsCompleted=true;
                    yield return new TaskAction("TaskCompletedAction") {PlayerId=player,Type=6};
                }
                // CaptureCityAction.ExecuteDefault: taking a city above level 1 enables the Metropolis task (ActionUtils.EnableTask,
                // pushed under everything else, so it runs last).
                if(s.Tile(capture.Coordinates).Improvement!.Level>1 && !s.Players[player].Tasks.Any(t=>t.NativeType=="MetropolisTask"))
                    yield return new TaskAction("EnableTaskAction") {PlayerId=player,Type=6};
                break;
            case EndTurnAction:
                if(s.ActivePlayerId!=255) yield return new CoordinatesAction("StartTurnAction") { PlayerId=s.ActivePlayerId };
                break;
            case WipePlayerAction wipe:
                foreach(var other in s.Players.Keys.Reverse())
                {
                    yield return new OpponentAction("DestroyEmbassyAction") {PlayerId=other,OpponentId=wipe.TargetPlayerId};
                    yield return new OpponentAction("DestroyEmbassyAction") {PlayerId=wipe.TargetPlayerId,OpponentId=other};
                }
                foreach(var removed in s.Grid.Reverse().Where(t=>t.Unit?.Owner==wipe.TargetPlayerId))
                    yield return new CoordinatesAction("DisbandUnitAction") {PlayerId=wipe.TargetPlayerId,Coordinates=new(removed.X,removed.Y)};
                yield return new CoordinatesAction("WipePlayerEndAction") {PlayerId=player};
                break;
            case CoordinatesAction {TypeName:"DestroyImprovementAction",Coordinates:{} destroyedAt}:
            {
                // DestroyImprovementAction.ExecuteDefault: sub-actions (one DecreasePopulationAction per population the
                // improvement gave, then route and connection updates for a route opener or bridge) run first, then
                // the neighbours' level changes (ActionUtils.CheckSurroundingArea), then the score loss.
                var gone=before.Tile(destroyedAt);
                if(gone.Improvement is {} destroyed && data.RawImprovements.TryGetValue(destroyed.Type,out var raw))
                {
                    var population=0;
                    if(raw.TryGetProperty("rewards",out var flat)) population+=flat.EnumerateArray().Sum(r=>Number(r,"population"));
                    if(Number(raw,"maxLevel")>0 && raw.TryGetProperty("growthRewards",out var growth))
                        population+=destroyed.Level*growth.EnumerateArray().Sum(r=>Number(r,"population"));
                    for(var i=0;i<population;i++)
                        if(gone.RulingCity is {} city) yield return new DecreasePopulationAction {PlayerId=player,Target=city};
                    if(data.RouteOpeners.ContainsKey(destroyed.Type) || data.ImprovementHasAbility(destroyed.Type,"bridge"))
                    {
                        yield return new UpdateRoutesAction {PlayerId=player};
                        yield return new UpdateCityConnectionsAction {PlayerId=player,PlayersToUpdate=[player]};
                    }
                }
                foreach(var level in SurroundingLevels(s,player,destroyedAt)) yield return level;
                var score=ImprovementScore(before,gone);
                if(score!=0) yield return new DecreaseScoreAction {PlayerId=player,Amount=score,Source=new(0,0)};
                break;
            }
            case ClearTileEffectAction:
                // ClearTileEffectAction.ExecuteDefault pushes the connection update, then the route update (run first).
                yield return new UpdateRoutesAction {PlayerId=player};
                yield return new UpdateCityConnectionsAction {PlayerId=player,PlayersToUpdate=[player]};
                break;
            case PeaceResponseAction {Accepted:true} accepted:
                // PeaceRequestResponseAction.Execute: route updates for both, then their city connections.
                yield return new UpdateRoutesAction {PlayerId=player,SkipConnections=true};
                yield return new UpdateRoutesAction {PlayerId=accepted.SenderId,SkipConnections=true};
                yield return new UpdateCityConnectionsAction {PlayerId=player,PlayersToUpdate=[player,accepted.SenderId]};
                break;
            case OpponentAction {TypeName:"BreakPeaceAction"} broken:
                // BreakPeaceAction.Execute: the breaker's units standing in the other player's borders are disbanded
                // unpaid (pushed in unit order, run backwards); the others are spent (ActionExecutor).
                foreach(var t in s.Grid.Where(t=>t.Unit is {} u && u.Owner==player && t.Owner==broken.OpponentId).Reverse())
                    yield return new CoordinatesAction("DisbandUnitAction") {PlayerId=player,Coordinates=new(t.X,t.Y),GetPaid=false};
                break;
            case CoordinatesAction {TypeName:"DisbandUnitAction",Coordinates:{} disbanded} disband:
                var removedUnit=before.UnitAt(disbanded)!;
                var fullCost=data.UnitCost(removedUnit.Type)+(removedUnit.Passenger is {} removedPassenger?data.UnitCost(removedPassenger.Type):0);
                yield return new DecreaseScoreAction {PlayerId=player,Source=s.InBounds(removedUnit.Home)?removedUnit.Home:new(0,0),Amount=5*fullCost};
                if(disband.GetPaid && fullCost/2>0) yield return new IncreaseCurrencyAction {PlayerId=player,Source=disbanded,Amount=fullCost/2};
                // DisbandUnitAction.ExecuteDefault: the rest of a centipede goes too, its next segment disbanded (paid) after.
                if(removedUnit.Follower!=0 && s.AllUnits().FirstOrDefault(u=>u.Id==removedUnit.Follower) is {} trailing)
                    yield return new CoordinatesAction("DisbandUnitAction") {PlayerId=player,Coordinates=new(trailing.X,trailing.Y),GetPaid=true};
                break;
            case CoordinatesAction {TypeName:"WipePlayerEndAction"}:
                if(s.WinByExtermination && s.Players.Values.Count(p=>p.Id!=255 && p.ResignedTurn<0 && p.KilledTurn==0)<=1
                    || s.Players.Values.Any(p=>p.Id!=255 && !p.AutoPlay) && s.Players.Values.Count(p=>p.Id!=255 && !p.AutoPlay && p.ResignedTurn<0 && p.KilledTurn==0)<=(s.GameType is 1 or 4?1:0))
                    yield return new CoordinatesAction("GameOverAction") {PlayerId=player};
                break;
            case CoordinatesAction { TypeName:"StartTurnAction" }:
                if(s.Turn==0) break;
                // StartTurnAction.ExecuteDefault pushes, in this order, the tiles' work, ActionUtils.CheckTribeConnection's
                // meetings and the diplomacy messages; the stack runs them backwards. So the messages come first: a
                // peace request's trigger halts the stack before the meetings and the income (forward fuzzing).
                foreach(var message in s.Players[player].Messages.ToArray())
                {
                    // StartTurnAction.CheckDiplomacy drops a message whose sender is no longer alive.
                    if(!IsAlive(s,message.Sender)) { s.Players[player].Messages.Remove(message); continue; }
                    if(!s.Players[player].KnownPlayers.Contains(message.Sender))
                        yield return new MeetAction {PlayerId=player,OtherPlayerId=message.Sender,Coordinates=s.Players[player].StartPos,RewardMultiplier=3};
                    yield return new ReceiveMessageAction { PlayerId=player,SenderId=message.Sender,MessageType=message.Type };
                }
                // CheckTribeConnectionDefault walks the tiles upwards, pushing a meeting with an unknown unit owner and
                // then one with an unknown city owner (unless the same player); they run backwards, and a meeting with a
                // player met meanwhile is dropped (MeetAction.IsValid, in ForwardSimulator.Apply).
                if(s.Players[player].KnownPlayers.Count<s.Players.Count(p=>p.Key!=255))
                    foreach(var t in s.Grid.Where(t=>t.ExploredBy.Contains(player)).Reverse())
                    {
                        var unitOwner=t.Unit is {} seen && !seen.HasEffect(3) && seen.Owner!=player && !s.Players[player].KnownPlayers.Contains(seen.Owner)?seen.Owner:0;
                        var cityOwner=t.Improvement?.Type==1 && t.Owner!=0 && t.Owner!=player && !s.Players[player].KnownPlayers.Contains(t.Owner) && t.Owner!=unitOwner?t.Owner:0;
                        if(cityOwner!=0) yield return new MeetAction {PlayerId=player,OtherPlayerId=cityOwner,Coordinates=new(t.X,t.Y)};
                        if(unitOwner!=0 && unitOwner!=255) yield return new MeetAction {PlayerId=player,OtherPlayerId=unitOwner,Coordinates=new(t.X,t.Y)};
                    }
                foreach(var cityTile in s.Grid.Reverse())
                {
                    if(cityTile.Owner!=player)
                    {
                        if(cityTile.Owner!=0 && cityTile.CapitalOf==cityTile.Owner && cityTile.Improvement?.Type==1 && (cityTile.Unit==null || cityTile.Unit.Owner==cityTile.Owner))
                        {
                            var embassyIncome=EmbassyIncome(s,cityTile.Owner,player);
                            if(embassyIncome>0) yield return new IncreaseCurrencyAction {PlayerId=player,Source=new(cityTile.X,cityTile.Y),Amount=embassyIncome};
                        }
                        continue;
                    }
                    if(cityTile.Climate==16 && s.Players[player].TribeId!=16 && cityTile.Terrain is not (1 or 2 or 6))
                        yield return new ClimateChangeAction {PlayerId=player,Coordinates=new(cityTile.X,cityTile.Y),Climate=s.Players[player].TribeId};
                    if(cityTile.Improvement==null) continue;
                    var city=cityTile.Improvement!;
                    // StartTurnAction: an improvement with more xp than its level levels up (ShouldLevelUp), after the
                    // tile's work and before an attract; an occupied or robbed city earns nothing but still levels up.
                    var levelUp=city.Level<city.Xp && cityTile.Owner==s.ActivePlayerId ? new CityLevelUpAction {PlayerId=player,Coordinates=new(cityTile.X,cityTile.Y)} : null;
                    if(city.Type==1 && cityTile.Unit is {} occupier && occupier.Owner!=player || city.Effects.Contains(1)) { if(levelUp!=null) yield return levelUp; continue; }
                    var at=new WorldCoordinates(cityTile.X,cityTile.Y);var raw=data.RawImprovements[city.Type];
                    var desired=ImprovementLevel(s,cityTile);
                    for(var i=city.Level;i<desired;i++)
                    {
                        yield return new ImprovementLevelUpAction {PlayerId=player,Coordinates=at};
                    }
                    var work=city.Type==1?Math.Max(0,city.Level+city.Production-1+(at==s.Players[player].StartPos?s.Players[player].Handicap+s.Players.Keys.Sum(other=>EmbassyIncome(s,player,other)):0)+Math.Min(0,city.Xp)):Number(raw,"work")*desired;
                    if(work>0) yield return new IncreaseCurrencyAction {PlayerId=player,Source=at,Amount=work};
                    // ActionUtils.UpdateImprovementLevel levels any improvement down to its CalculateImprovementLevel.
                    for(var i=desired;i<city.Level;i++) yield return new ImprovementLevelDownAction {PlayerId=player,Coordinates=at,Amount=1};
                    if(levelUp!=null) yield return levelUp;
                    if(data.ImprovementHasAbility(city.Type,"attract") && (s.Turn-city.FoundedTurn)%Math.Max(1,Number(raw,"growthRate",1))==0)
                        // StartTurnAction: the first empty owned forest of GetArea(at, 1) (x-major) attracts one animal.
                        foreach(var forest in s.Grid.Where(t=>t.DistanceChebyshev(at)<=1 && t.Owner==player && t.Terrain==5 && t.Improvement==null && t.Resource==null).OrderBy(t=>t.X).ThenBy(t=>t.Y).Take(1))
                            yield return new CreateResourceAction {PlayerId=player,Coordinates=new(forest.X,forest.Y),Type=1,Reason=1};
                }
                if(s.Players[player].UnlockedTechnologies.Contains(data.TechIds["diplomacy"]))
                    foreach(var capital in s.Grid.Where(t=>t.CapitalOf is {} other && s.Players[player].KnownPlayers.Contains(other) && !t.ExploredBy.Contains(player)))
                        yield return new ExploreAction {PlayerId=player,Coordinates=new(capital.X,capital.Y)};
                break;
            case CoordinatesAction { TypeName:"EndMatchAction" }:
                s.Phase=4;
                break;
            case CoordinatesAction { TypeName:"GameOverAction" }:
                s.Phase=3;
                break;
            case BreakIceAreaAction ice:
                // TileData.HasBreakableIce: ice under algae or a bridge always breaks; otherwise only under no unit, a
                // swimmer or flyer, or a unit the breaker cannot see.
                foreach(var t in Area(s,ice.Coordinates,ice.Radius).Where(t=>t.Terrain==6 && (t.Effects.Contains(4) || t.Improvement?.Type==48
                    || t.Unit==null || data.UnitHasAbility(t.Unit.Type,"swim") || data.UnitHasAbility(t.Unit.Type,"fly") || Rules.Movement.IsInvisible(s,t.Unit,player))).ToList())
                    yield return new BreakIceAction { PlayerId=player,Coordinates=new(t.X,t.Y) };
                yield return new UpdateRoutesAction { PlayerId=player };
                break;
            case BuildAction build:
                if(build.Type==34) s.Tile(build.Coordinates).Improvement!.Level=ImprovementLevel(s,s.Tile(build.Coordinates));
                if(build.Type==data.ImprovementIds["enchantanimal"])
                    foreach(var spawned in SpawnOnOccupiedTile(s,player,data.UnitIds["polytaur"],build.Coordinates)) yield return spawned;
                break;
            case UpdateRoutesAction:
            case CoordinatesAction { TypeName:"BuildRoadAction" }:
            case UpdateCityConnectionsAction:
                if(action is UpdateRoutesAction {SkipConnections:true}) break;
                // UpdateCityConnectionsAction.Execute pushes each listed player's changes in turn, so the last player's run first.
                foreach(var p in (action is UpdateCityConnectionsAction selected?selected.PlayersToUpdate:new List<int>{player}).Where(s.Players.ContainsKey).Reverse().ToList())
                    foreach(var connection in Connections(s,p)) yield return connection;
                break;
            case ConnectCityAction connected:
                yield return new IncreasePopulationAction { PlayerId=player,Source=connected.Coordinates,Target=connected.Coordinates };
                yield return new IncreasePopulationAction { PlayerId=player,Source=s.Players[player].StartPos,Target=s.Players[player].StartPos };
                break;
            case ChangeCityConnectionAction changedConnection:
                var formerConnection=before.Tile(changedConnection.Coordinates).Improvement!.ConnectedToCapitalOfPlayer;
                yield return new DecreasePopulationAction {PlayerId=player,Target=s.Players[formerConnection].StartPos};
                yield return new IncreasePopulationAction {PlayerId=player,Source=s.Players[player].StartPos,Target=s.Players[player].StartPos};
                break;
            case DisconnectCityAction disconnected:
                yield return new DecreasePopulationAction { PlayerId=player,Target=disconnected.Coordinates };
                var disconnectedCapital=before.Tile(disconnected.Coordinates).Improvement!.ConnectedToCapitalOfPlayer;
                yield return new DecreasePopulationAction { PlayerId=player,Target=s.Players[disconnectedCapital].StartPos };
                break;
            case CoordinatesAction { TypeName:"ExplodeUnitAction", Coordinates: {} at }:
                var exploding=before.UnitAt(at)!;
                yield return new DecreaseScoreAction { PlayerId=player,Amount=5*data.UnitCost(exploding.Type),Source=exploding.Home };
                foreach(var hit in AreaDamage(before,exploding,at,true)) yield return hit;
                foreach(var spore in Spores(s,player,at)) yield return spore;
                if(exploding.Follower!=0 && s.AllUnits().FirstOrDefault(u=>u.Id==exploding.Follower) is {} explodingFollower)
                    yield return new CoordinatesAction("ExplodeUnitAction") {PlayerId=player,Coordinates=new(explodingFollower.X,explodingFollower.Y)};
                break;
            case CityRewardAction reward:
                if(reward.Reward==6) foreach(var spawn in SpawnOnOccupiedTile(s,player,data.UnitIds["giant"],reward.Coordinates)) yield return spawn;
                if(reward.Reward==4) yield return new ScoutMoveForwardAction {PlayerId=player,From=reward.Coordinates,
                    Seed=new Polysharp.Core.Rng.XxHash32(s.WorldSeed).GetHash(new int[]{reward.Coordinates.X,reward.Coordinates.Y})};
                // CityRewardAction.ExecuteDefault pushes the production change, then a Park's ModifyScoreAction and
                // IncreaseScoreAction (250 each); run backwards, the score comes first.
                if(reward.Reward==2)
                {
                    yield return new IncreaseScoreAction { PlayerId=player,Source=reward.Coordinates,Amount=250 };
                    yield return new ModifyScoreAction { PlayerId=player,Target=reward.Coordinates,Amount=250 };
                }
                if(reward.Reward is 2 or 3) yield return new ModifyProductionAction { PlayerId=player,Source=reward.Coordinates,Amount=1 };
                if(reward.Reward==7) yield return new IncreaseCurrencyAction { PlayerId=player,Source=reward.Coordinates,Amount=5 };
                if(reward.Reward==8)
                    for(var i=0;i<3;i++) yield return new IncreasePopulationAction { PlayerId=player,Source=reward.Coordinates,Target=reward.Coordinates };
                if(reward.Reward==5)
                {
                    // CityRewardAction.AddBorderGrowthActions: the expansion, the player's route update, the other
                    // players' city connections, and for Polaris a freeze of its own tiles in the new border.
                    // (UpdateRoutesAction itself never touches city connections; here only the other players' are updated.)
                    yield return new ExpandCityAction { PlayerId=player,Coordinates=reward.Coordinates };
                    yield return new UpdateRoutesAction { PlayerId=player,SkipConnections=true };
                    yield return new UpdateCityConnectionsAction { PlayerId=player,PlayersToUpdate=s.Players.Keys.Where(id=>id!=player && id!=255).ToList() };
                    if(s.Players[player].TribeId==16)
                        yield return new CoordinatesAction("FreezeAreaAction") { PlayerId=player,Coordinates=reward.Coordinates,Radius=s.Tile(reward.Coordinates).Improvement!.BorderSize,FreezeUnits=false,OnlyOwnedTiles=true };
                }
                break;
            case ImprovementLevelUpAction increased:
                var increasedTile=s.Tile(increased.Coordinates);
                foreach(var update in SurroundingLevels(s,player,increased.Coordinates)) yield return update;
                if(increasedTile.Improvement!.Level<=ImprovementLevel(s,increasedTile) && data.RawImprovements[increasedTile.Improvement!.Type].TryGetProperty("growthRewards",out var growthRewards))
                {
                    foreach(var reward in Rewards(s,player,increased.Coordinates,growthRewards)) yield return reward;
                }
                break;
            case ImprovementLevelDownAction decreased:
                foreach(var update in SurroundingLevels(s,player,decreased.Coordinates)) yield return update;
                if(data.RawImprovements[s.Tile(decreased.Coordinates).Improvement!.Type].TryGetProperty("growthRewards",out var lostRewards))
                    foreach(var reward in lostRewards.EnumerateArray())
                        for(var population=0;population<Number(reward,"population")*decreased.Amount;population++)
                            if(s.Tile(decreased.Coordinates).RulingCity is {} lostCity) yield return new DecreasePopulationAction {PlayerId=player,Target=lostCity};
                break;
            case CoordinatesAction { TypeName:"FreezeAreaAction", Coordinates: {} center } area:
                // FreezeAreaAction.ExecuteDefault: every check runs before anything executes; per tile (GetAreaSorted)
                // the unit freezes before the tile.
                var freezes=new List<GameAction>();
                foreach(var t in Area(s,center,area.Radius))
                {
                    if(area.FreezeUnits && FreezableUnit(s,player,t.Unit)) freezes.Add(new FreezeUnitAction { PlayerId=player,Origin=new(-1,-1),Target=new(t.X,t.Y) });
                    if(FreezableTile(s,player,t,area.OnlyOwnedTiles)) freezes.Add(new FreezeTileAction { PlayerId=player,Coordinates=new(t.X,t.Y) });
                }
                foreach(var freeze in freezes) yield return freeze;
                yield return new UpdateRoutesAction {PlayerId=player,SkipConnections=true};
                yield return new UpdateCityConnectionsAction {PlayerId=player,PlayersToUpdate=[player]};
                break;
            case CoordinatesAction { TypeName:"BoostOthersAction", Coordinates: {} booster }:
                // BoostOthersAction.Execute pushes a BoostAction for each TileDataExtensions.GetBoostOptions tile: the
                // eight neighbours (GetArea order, x-major) with an own unit that is neither Boosted (2) nor Swift (6)
                // nor a centipede segment. The stack runs them last first.
                foreach(var t in s.Grid.Where(t=>t.DistanceChebyshev(booster)==1 && t.Unit is {} u && u.Owner==player && !u.HasEffect(2) && !u.HasEffect(6) && u.Leader==0)
                    .OrderBy(t=>t.X).ThenBy(t=>t.Y).Reverse().ToList())
                    yield return new CoordinatesAction("BoostAction") {PlayerId=player,Coordinates=new(t.X,t.Y)};
                break;
            case CoordinatesAction { TypeName:"FloodTileAction", Coordinates: {} flooded }:
                yield return new UpdateRoutesAction {PlayerId=player,SkipConnections=true};
                yield return new UpdateCityConnectionsAction {PlayerId=player,PlayersToUpdate=[player]};
                if(s.UnitAt(flooded) is {} swimmer && data.UnitHasAbility(swimmer.Type,"amphibious") && !swimmer.HasEffect(4) && s.Players[swimmer.Owner].UnlockedTechnologies.Any(t=>data.RawTechs[t].TryGetProperty("abilityUnlocks",out var unlocks) && unlocks.EnumerateArray().Any(a=>a.GetString()=="bubble")))
                    yield return new BubbleAction {PlayerId=player,UnitId=swimmer.Id,AddBubble=true};
                break;
            case ExpandCityAction expand:
                foreach(var t in s.Grid.Where(t=>t.DistanceChebyshev(expand.Coordinates)<=s.Tile(expand.Coordinates).Improvement!.BorderSize && !t.ExploredBy.Contains(player)).OrderBy(t=>t.X).ThenBy(t=>t.Y).Reverse())
                    yield return new ExploreAction {PlayerId=player,Coordinates=new(t.X,t.Y)};
                // ExpandCityAction.ExecuteDefault pushes, per claimed tile, its score (20 plus its improvement's), then
                // the population its improvement gives (ActionUtils.AddPopulationForTiles), then for each tile of the
                // city area (GetCityAreaSorted, reversed) its climate (a Polaris freeze, else RestoreClimate) and its
                // neighbours' levels (CheckSurroundingArea), then the explores; the stack runs them backwards.
                var claimedTiles=s.Grid.Where(t=>t.RulingCity==expand.Coordinates && before.Tile(new(t.X,t.Y)).Owner!=player).OrderBy(t=>t.X).ThenBy(t=>t.Y).Reverse().ToList();
                foreach(var areaTile in Area(s,expand.Coordinates,s.Tile(expand.Coordinates).Improvement!.BorderSize).Where(t=>t.RulingCity==null || t.RulingCity==expand.Coordinates).ToList())
                {
                    var at=new WorldCoordinates(areaTile.X,areaTile.Y);
                    foreach(var update in SurroundingLevels(s,player,at)) yield return update;
                    if(s.Players[player].TribeId==16) yield return new FreezeTileAction {PlayerId=player,Coordinates=at};
                    else if(areaTile.Climate==16 && areaTile.Terrain is 3 or 4 or 5) yield return new ClimateChangeAction { PlayerId=player,Coordinates=at,Climate=s.Players[player].TribeId };
                }
                foreach(var claimed in claimedTiles)
                    if(before.Tile(new(claimed.X,claimed.Y)).Improvement is {} claimedImprovement)
                        for(var i=0;i<ImprovementPopulation(data,claimedImprovement);i++)
                            yield return new IncreasePopulationAction { PlayerId=player,Source=new(claimed.X,claimed.Y),Target=expand.Coordinates };
                foreach(var claimed in claimedTiles)
                    yield return new IncreaseScoreAction { PlayerId=player,Source=new(claimed.X,claimed.Y),Amount=20+ImprovementScore(before,before.Tile(new(claimed.X,claimed.Y))) };
                break;
        }
        // ActionUtils.CheckIceBankLevels, after ActionUtils.FreezeTile and BreakIceAction: each ice bank, pushed in
        // tile order (so run last first), levels up or down one step at a time to the ice count's level.
        if(action is FreezeTileAction or BreakIceAction)
            foreach(var bank in s.Grid.Where(t=>t.Improvement?.Type==34).Reverse())
            {
                var target=ImprovementLevel(s,bank);var at=new WorldCoordinates(bank.X,bank.Y);
                for(var level=bank.Improvement!.Level;level<target;level++) yield return new ImprovementLevelUpAction {PlayerId=bank.Owner,Coordinates=at};
                for(var level=bank.Improvement!.Level;level>target;level--) yield return new ImprovementLevelDownAction {PlayerId=bank.Owner,Coordinates=at,Amount=1};
            }
        // ActionUtils.CheckSurroundingArea after these.
        WorldCoordinates? changed=action switch {TrainAction t=>t.Coordinates,BuildAction b=>b.Coordinates,CreateResourceAction r=>r.Coordinates,KillUnitAction k=>k.Coordinates,_=>null};
        if(changed is {} changedAt)
            foreach(var update in SurroundingLevels(s,player,changedAt)) yield return update;
        // DestroyResourceAction.Execute checks the surroundings before it removes the resource: the levels of a sanctuary
        // that was already behind catch up then (fwd_r2 g000038 seq 33428), while the lost animal itself does not count.
        if(action is DestroyResourceAction destroyedResource)
            foreach(var update in SurroundingLevels(before,player,destroyedResource.Coordinates)) yield return update;
    }
    /// <summary>ScoreExtensions.CalculateImprovementScore: nothing on an unowned tile; a city's worth; otherwise
    /// the base score plus, for a 'patina' improvement (temples), its growth score times its level.</summary>
    static int ImprovementScore(GameState s,TileData tile)
    {
        if(tile.Improvement is not {} improvement || tile.Owner is 0 or 255) return 0;
        if(improvement.Type==ImprovementState.TypeCity) return CityWorth(improvement);
        var score=improvement.BaseScore;
        var raw=s.Data!.RawImprovements[improvement.Type];
        if(s.Data.ImprovementHasAbility(improvement.Type,"patina") && raw.TryGetProperty("growthRewards",out var growth))
            score+=Math.Max(0,improvement.Level)*growth.EnumerateArray().Sum(r=>Number(r,"score"));
        return score;
    }
    IEnumerable<GameAction> SurroundingLevels(GameState s,int player,WorldCoordinates changedAt,bool includeCenter=true)
    {
        var data=s.Data!;
            foreach(var neighbor in s.Grid.Where(t=>t.DistanceChebyshev(changedAt)<=1 && (includeCenter || new WorldCoordinates(t.X,t.Y)!=changedAt) && t.Improvement!=null).OrderBy(t=>t.X).ThenBy(t=>t.Y).Reverse())
            {
                var raw=data.RawImprovements[neighbor.Improvement!.Type];
                if(!raw.TryGetProperty("adjacencyImprovements",out var adjacent) || adjacent.GetArrayLength()==0) continue;
                var desired=ImprovementLevel(s,neighbor);var at=new WorldCoordinates(neighbor.X,neighbor.Y);
                for(var i=desired;i<neighbor.Improvement.Level;i++) yield return new ImprovementLevelDownAction {PlayerId=player,Coordinates=at,Amount=1};
                for(var i=neighbor.Improvement.Level;i<desired;i++) yield return new ImprovementLevelUpAction {PlayerId=player,Coordinates=at};
            }
    }
    IEnumerable<GameAction> AreaDamage(GameState s,UnitState striker,WorldCoordinates center,bool poison=false,bool record=true)
    {
        foreach(var tile in Area(s,center,1).OrderBy(t=>t.X).ThenBy(t=>t.Y).Reverse())
            if(new WorldCoordinates(tile.X,tile.Y)!=center && tile.Unit is {} victim && !s.AreAllies(striker.Owner,victim.Owner) && s.Relation(striker.Owner,victim.Owner).State!=3)
            {
                var passive=s.Data!.UnitHasAbility(striker.Type,"tentacles");
                if(!poison && s.Data.UnitHasAbility(striker.Type,"poison") && s.Data.UnitHasAbility(striker.Type,"splash"))
                {
                    yield return new PoisonUnitAction {PlayerId=striker.Owner,Origin=new(striker.X,striker.Y),Target=new(tile.X,tile.Y)};
                    continue;
                }
                if(passive && record) Rules.Diplomacy.RecordAttack(s,striker.Owner,victim.Owner);
                var damage=passive?Combat.AttackDamage(s,striker,victim):Combat.AttackDamage(s,striker,victim)/20*10;
                // ActionUtils.AreaDamage: a hit of at least 1 on a visible unit resets the striker's Pacifist task (BattleResults).
                if(damage>=1 && !victim.HasEffect(3)) ResetPacifist(s,striker.Owner);
                var origin=poison?new WorldCoordinates(tile.X,tile.Y):new WorldCoordinates(striker.X,striker.Y);
                yield return new AttackAction { PlayerId=striker.Owner,Origin=origin,Target=new(tile.X,tile.Y),Damage=damage,Animation=passive?3:2 };
                if(poison && victim.Hp>damage) yield return new PoisonUnitAction { PlayerId=striker.Owner,Origin=origin,Target=new(tile.X,tile.Y) };
            }
    }
    IEnumerable<GameAction> Spores(GameState s,int player,WorldCoordinates at)
    {
        // ActionUtils.SpawnSporeResource acts for the current player.
        player=s.ActivePlayerId;
        if(s.Tile(at).Terrain is 1 or 2)
            yield return new BuildAction { PlayerId=player,Coordinates=at,Type=38,DeductCost=false };
        yield return new CreateResourceAction { PlayerId=player,Coordinates=at,Type=7 };
    }
}
