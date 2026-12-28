using Polysharp.Core.Actions;
using Polysharp.Core.Model;
using Polysharp.Core.Rules;

namespace Polysharp.Core.Commands;

/// <summary>Generate the immediate semantic actions from a player command.
/// ForwardSimulator supplies descendants and deferred end-command scheduling.</summary>
public static class CommandExpansion
{
    public static IReadOnlyList<GameAction> RootActions(GameState s, GameCommand command)
    {
        var data=s.Data ?? throw new InvalidOperationException("command expansion needs gamedata");
        var player=command.PlayerId;
        WorldCoordinates At() => command.Coordinates ?? throw new ArgumentException("command needs coordinates");
        int Type() => command.DataType ?? throw new ArgumentException("command needs a data type");
        int Opponent() => command.OpponentId ?? throw new ArgumentException("command needs an opponent");
        return command.Type switch
        {
            "ResearchCommand" => [new ResearchAction { PlayerId=player,Type=Type(),Cost=Economy.ResearchCost(s,player,Type()) }],
            "TrainCommand" => [new TrainAction { PlayerId=player,Type=Type(),Coordinates=At(),LookCoordinates=new(-1,-1),Cost=data.UnitCost(Type()) }],
            "BuildCommand" => [new BuildAction { PlayerId=player,Type=Type(),Coordinates=At(),DeductCost=true }],
            "CityRewardCommand" => [new CityRewardAction { PlayerId=player,Coordinates=At(),Reward=command.Reward ?? throw new ArgumentException("command needs a reward") }],
            "PromoteCommand" => [new PromoteAction { PlayerId=player,Coordinates=At() }],
            // BreakPeaceCommand.Execute pushes the connection update for both, the breaker's route update, the other's,
            // then the BreakPeaceAction; the stack runs them backwards.
            "BreakPeaceCommand" => [new OpponentAction("BreakPeaceAction") { PlayerId=player,OpponentId=Opponent() },
                new UpdateRoutesAction { PlayerId=Opponent(),SkipConnections=true },new UpdateRoutesAction { PlayerId=player,SkipConnections=true },
                new UpdateCityConnectionsAction { PlayerId=player,PlayersToUpdate=[player,Opponent()] }],
            "StayCommand" => [],
            "MoveCommand" => MovementRoots(s,command),
            "AttackCommand" => Attack(s,command),
            // CaptureCommand.ExecuteDefault pushes the connection update (captor, old owner), the route update, then the
            // CaptureCityAction, which pushes no route updates of its own (a ruin's lost city gets only the ruin's).
            "CaptureCommand" => [new CaptureCityAction { PlayerId=player,Coordinates=At(),OldOwnerId=s.Tile(At()).Owner,PreviousHomeTown=s.UnitAt(At())?.Home,Score=0 },
                new UpdateRoutesAction { PlayerId=player,SkipConnections=true },
                new UpdateCityConnectionsAction { PlayerId=player,PlayersToUpdate=[player,s.Tile(At()).Owner] }],
            "EndMatchCommand" => [new CoordinatesAction("EndMatchAction") { PlayerId=player }],
            "RecoverCommand" => [new RecoverAction { PlayerId=player,Coordinates=At() }],
            "HealOthersCommand" => [new CoordinatesAction("HealOthersAction") { PlayerId=player,Coordinates=At() }],
            "FreezeAreaCommand" => [new CoordinatesAction("FreezeAreaAction") { PlayerId=player,Coordinates=At() }],
            "SwarmCommand" => [new CoordinatesAction("BoostOthersAction") { PlayerId=player,Coordinates=At() }],
            // Each pushes one action (decompiled <Name>Command.Execute); unit exhaustion is CommandExecutor's work.
            "BoostCommand" => [new CoordinatesAction("BoostOthersAction") { PlayerId=player,Coordinates=At() }],
            "ClearTileEffectCommand" => [new ClearTileEffectAction { PlayerId=player,Target=At(),Effect=command.Effect ?? throw new ArgumentException("command needs an effect"),TriggeredByUnit=true }],
            "DecomposeCommand" => s.Tile(At()).Improvement!=null && s.Tile(At()).Owner==player ? [new CoordinatesAction("DecomposeAction") { PlayerId=player,Coordinates=At() }] : [],
            "DestroyCommand" => [new CoordinatesAction("DestroyImprovementAction") { PlayerId=player,Coordinates=At() }],
            "DisembarkCommand" => [new DisembarkAction { PlayerId=player,Coordinates=At() }],
            "FloodCommand" => [new CoordinatesAction("FloodTileAction") { PlayerId=player,Coordinates=At() }],
            "HideCommand" => [new CoordinatesAction("HideAction") { PlayerId=player,Coordinates=At() }],
            // BreakIceCommand.Execute pushes a RevealAction for an invisible breaker under the BreakIceAreaAction, so it runs after.
            "BreakIceCommand" => s.UnitAt(At())?.HasEffect(3)==true
                ? [new BreakIceAreaAction { PlayerId=player,Coordinates=At(),Radius=1 },new RevealAction { PlayerId=player,Origin=new(-1,-1),Coordinates=At() }]
                : [new BreakIceAreaAction { PlayerId=player,Coordinates=At(),Radius=1 }],
            "ExplodeCommand" => [new CoordinatesAction("ExplodeUnitAction") { PlayerId=player,Coordinates=At() }],
            "EstablishEmbassyCommand" => Embassy(s,player,Opponent()),
            "DestroyEmbassyCommand" => [new OpponentAction("DestroyEmbassyAction") { PlayerId=player,OpponentId=Opponent() }],
            "PeaceTreatyCommand" => [new OpponentAction("PeaceTreatyAction") { PlayerId=player,OpponentId=Opponent() }],
            "PeaceRequestResponseCommand" => [new PeaceResponseAction { PlayerId=player,SenderId=Opponent(),Accepted=command.Accepted ?? false }],
            "EndTurnCommand" => [new EndTurnAction { PlayerId=player }],
            "DisbandCommand" => [new CoordinatesAction("DisbandUnitAction") { PlayerId=player,Coordinates=At() }],
            "UpgradeCommand" => [new UpgradeAction { PlayerId=player,Coordinates=At(),Type=Type(),Cost=data.UnitCost(Type()) }],
            _ => throw new NotSupportedException($"Command expansion is not implemented: {command.Type}")
        };
    }
    static IReadOnlyList<GameAction> Embassy(GameState s,int player,int opponent)
    {
        var actions=new List<GameAction>();
        var capital=s.Grid.First(t=>t.CapitalOf==opponent);
        if(!s.Players[opponent].KnownPlayers.Contains(player))
            actions.Add(new MeetAction {PlayerId=opponent,OtherPlayerId=player,Coordinates=new(capital.X,capital.Y),RewardMultiplier=3});
        actions.Add(new EstablishEmbassyAction {PlayerId=player,OpponentId=opponent});
        return actions;
    }
    static IReadOnlyList<GameAction> MovementRoots(GameState s,GameCommand command)
    {
        // MoveCommand.Execute: a unit (an invisible one: the command was valid) on the destination is revealed
        // instead of moving; otherwise the path is walked, past any invisible units on the way.
        var unit=s.AllUnits().First(u=>u.Id==command.UnitId);var start=command.From ?? new(unit.X,unit.Y);
        if(command.To is {} target && s.UnitAt(target) is not null)
            return [new RevealAction {PlayerId=command.PlayerId,Origin=start,Coordinates=target},new ReselectAction {PlayerId=command.PlayerId,UnitId=unit.Id}];
        // ... and a unit able to hide that is not hidden hides where it stands, before the move.
        if(s.Data!.UnitHasAbility(unit.Type,"hide") && !unit.HasEffect(3))
            return [new CoordinatesAction("HideAction") {PlayerId=command.PlayerId,Coordinates=start},Move(s,command)];
        return [Move(s,command)];
    }
    static MoveAction Move(GameState s,GameCommand c)
    {
        var unit=s.AllUnits().First(u=>u.Id==c.UnitId);
        var start=c.From ?? new(unit.X,unit.Y);var target=c.To ?? throw new ArgumentException("move target absent");
        var settings=Movement.CreateForUnit(s,unit);
        if(!Movement.IsAllowedToFinishOnTile(s,settings,s.Tile(target)))
            throw new InvalidOperationException("movement destination is not a legal finishing tile");
        var path=PathFinder.GetPath(s,start,target,10*Movement.UnitMovement(s,unit),
                (to,from)=>Movement.IsTileAccessible(s,s.Tile(to),s.Tile(from),settings),(to,from)=>Movement.EnterCost(s,unit,to,from))
            ?? throw new InvalidOperationException("movement destination is inaccessible");
        return new MoveAction { PlayerId=c.PlayerId,UnitId=unit.Id,Path=path,Reason=0 };
    }
    static IReadOnlyList<GameAction> Attack(GameState s,GameCommand c)
    {
        var origin=c.Origin!.Value;var target=c.Target!.Value;var a=s.UnitAt(origin)!;var d=s.UnitAt(target)!;
        if(s.Data!.UnitHasAbility(a.Type,"infiltrate")) return [new InfiltrateAction {PlayerId=c.PlayerId,Origin=origin,Target=target}];
        if(s.Data!.UnitHasAbility(a.Type,"freeze")) return [new FreezeUnitAction { PlayerId=c.PlayerId,Origin=origin,Target=target,Damage=Combat.AttackDamage(s,a,d) }];
        // AttackCommand.ExecuteDefault: a target under an active peace treaty (one's own unit, peace or its cooldown)
        // takes no damage (a drench still floods its tile).
        if(Movement.HasActivePeaceTreaty(s,d,c.PlayerId))
            return [new AttackAction { PlayerId=c.PlayerId,Origin=origin,Target=target,Damage=0,Animation=1,ShouldMoveToTarget=false }];
        var damage=Combat.AttackDamage(s,a,d);
        return [new AttackAction { PlayerId=c.PlayerId,Origin=origin,Target=target,Damage=damage,Animation=1,ShouldMoveToTarget=Movement.ShouldMoveToTarget(s,a,d,damage) }];
    }
}
