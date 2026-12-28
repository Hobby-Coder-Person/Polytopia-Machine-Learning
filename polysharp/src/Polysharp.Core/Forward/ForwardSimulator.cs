using System.Text.Json;
using Polysharp.Core.Actions;
using Polysharp.Core.Commands;
using Polysharp.Core.Model;

namespace Polysharp.Core.Forward;

/// <summary>Independent command execution. No oracle outcomes or native runtime enter this API.</summary>
public sealed partial class ForwardSimulator
{
    readonly List<GameAction> executed=new();
    public IReadOnlyList<GameAction> Execute(GameState state,GameCommand command)
    {
        executed.Clear();
        if(state.ActivePlayerId!=command.PlayerId) throw new InvalidOperationException("It is not this player's turn");
        IReadOnlyList<GameAction> roots=command.Type=="ExamineRuinsCommand"?
            [new ExamineRuinsAction {PlayerId=command.PlayerId,Coordinates=command.Coordinates!.Value,Reward=RuinsReward(state,command.PlayerId,command.Coordinates.Value)}]:CommandExpansion.RootActions(state,command);
        // ExamineRuinsCommand.Execute pushes a RevealAction for a hidden examiner above the ExamineRuinsAction.
        if(command.Type=="ExamineRuinsCommand" && state.UnitAt(command.Coordinates!.Value)?.HasEffect(3)==true)
            roots=[new RevealAction {PlayerId=command.PlayerId,Origin=new(-1,-1),Coordinates=command.Coordinates.Value},..roots];
        if(command.Type=="EndTurnCommand") roots=EndTurnRoots(state,command.PlayerId).Concat(roots).ToArray();
        // BreakIce's reveal has no revealing unit (Origin -1,-1).
        var revealing=roots.OfType<RevealAction>().FirstOrDefault(r=>state.InBounds(r.Origin));var previouslyMoved=revealing!=null && state.UnitAt(revealing.Origin)!.Moved;
        CommandExecutor.Execute(state,command);
        if(revealing!=null) state.UnitAt(revealing.Origin)!.Moved=previouslyMoved;
        // AttackCommand: BattleResults.shouldResetPacifistTask -- a hit of at least 1 on a visible unit.
        if(command.Type=="AttackCommand" && roots.OfType<AttackAction>().FirstOrDefault() is {Damage:>=1} hit && state.UnitAt(hit.Target)?.HasEffect(3)!=true
            && state.Players[command.PlayerId].Tasks.FirstOrDefault(t=>t.NativeType=="PacifistTask") is {IsCompleted:false} pacifist) pacifist.Counter=0;
        if(command.Type=="CityRewardCommand") state.PendingTriggers.RemoveAll(t=>t.PlayerId==command.PlayerId && t.Type==1);
        if(command.Type=="PeaceRequestResponseCommand") state.PendingTriggers.RemoveAll(t=>t.PlayerId==command.PlayerId && t.Type==2);
        // CommandBase.Execute pushes the EndCommandAction and RunDeferredAction; these commands never call it
        // (ExplodeCommand calls it since rules version 124: ExplodeCommand.Execute, `if (0x7b < state->Version)`).
        if(!CommandsWithoutBase.Contains(command.Type) || command.Type=="ExplodeCommand" && state.RulesVersion>123)
        {
            state.PendingActions.Add(new CoordinatesAction("EndCommandAction") { PlayerId=command.PlayerId });
            state.PendingActions.Add(new RunDeferredAction { PlayerId=command.PlayerId });
        }
        Push(state,roots);
        while(state.PendingActions.Count>0 && !state.PendingTriggers.Any(t=>t.PlayerId==state.ActivePlayerId))
        {
            var action=state.PendingActions[^1];state.PendingActions.RemoveAt(state.PendingActions.Count-1);
            Apply(state,action,command);
        }
        state.CurrentCommandIndex=(state.CurrentCommandIndex+1)&65535;
        return executed.ToArray();
    }
    void Apply(GameState s,GameAction action,GameCommand command)
    {
        if(executed.Count>10000) throw new InvalidOperationException("Generated action stack exceeded its guard");
        action.CommandType=command.Type;action.CommandCoordinates=command.Coordinates;action.CommandOrigin=command.Origin;
        if(action is ExploreAction explore && s.Tile(explore.Coordinates).ExploredBy.Contains(action.PlayerId)) return;
        // MeetAction.IsValid: a meeting with a player already known is dropped (ActionManager.Update skips invalid actions).
        if(action is MeetAction meet && s.Players.TryGetValue(meet.PlayerId,out var meeter) && meeter.KnownPlayers.Contains(meet.OtherPlayerId)) return;
        if(action is ImprovementLevelUpAction levelUp && (s.Tile(levelUp.Coordinates).Improvement==null || s.Tile(levelUp.Coordinates).Improvement!.Type!=47 && s.Tile(levelUp.Coordinates).Improvement!.Level>=ImprovementLevel(s,s.Tile(levelUp.Coordinates)))) return;
        if(action is ImprovementLevelDownAction levelDown && (s.Tile(levelDown.Coordinates).Improvement==null || s.Tile(levelDown.Coordinates).Improvement!.Level<=ImprovementLevel(s,s.Tile(levelDown.Coordinates)))) return;
        if(action is FreezeUnitAction {Damage:0} freezing && s.UnitAt(freezing.Target)?.HasEffect(0)==true) return;
        // ConnectCityAction / DisconnectCityAction.IsValid: no reconnecting a city already connected for the player, no
        // disconnecting an unconnected one (a stale connection left on a halted stack, fwd_r2 g000041).
        if(action is ConnectCityAction connect && (s.Tile(connect.Coordinates).Improvement?.ConnectedToCapitalOfPlayer ?? connect.PlayerId)==connect.PlayerId) return;
        // DisbandUnitAction.ExecuteDefault does nothing on an empty tile (a wipe's disband of a segment already gone with its head).
        if(action is CoordinatesAction {TypeName:"DisbandUnitAction",Coordinates:{} disbandAt} && s.UnitAt(disbandAt)==null) return;
        if(action is DisconnectCityAction disconnect && s.Tile(disconnect.Coordinates).Improvement?.ConnectedToCapitalOfPlayer is null or 0) return;
        // TrainAction.ExecuteDefault: training onto an occupied tile (a pushed centipede's body sliding back) pays,
        // aborts and runs ActionUtils.TrainUnitOnOccupiedSpace again (fwd_r2 g000080).
        if(action is TrainAction {Aborted:false} blocked && s.UnitAt(blocked.Coordinates)!=null)
        {
            var aborted=(TrainAction)blocked.Copy();aborted.Aborted=true;
            s.Players[blocked.PlayerId].Stars-=blocked.Cost;s.Sequence++;executed.Add(aborted);
            Push(s,SpawnOnOccupiedTile(s,blocked.PlayerId,blocked.Type,blocked.Coordinates).ToList());
            return;
        }
        // BreakIceAction.ExecuteDefault: ActionUtils.ActionIsBlockedByInvisibleUnit reveals a unit the breaker cannot see
        // and leaves the ice (fwd_r5 g000136).
        if(action is BreakIceAction breaking && s.UnitAt(breaking.Coordinates) is {} hiddenOnIce && Rules.Movement.IsInvisible(s,hiddenOnIce,breaking.PlayerId))
        {
            Push(s,[new RevealAction {PlayerId=breaking.PlayerId,Origin=new(-1,-1),Coordinates=breaking.Coordinates}]);
            return;
        }
        var before=s.Clone();
        if(action is not OpponentAction { TypeName:"PeaceTreatyAction" } && action is not ReceiveMessageAction && action is not ScoutMoveForwardAction && action is not TaskAction && action is not ReselectAction && action is not CoordinatesAction {TypeName:"TaskCompletedAction" or "ReselectAction"}) ActionExecutor.Simulate(s,action);
        else s.Sequence++;
        executed.Add(action);
        var children=Children(before,s,action).ToList();
        // GameState.TryGetWinner is consulted by EndTurnAction, CaptureCityAction and ActionUtils.AddScore (a score
        // increase reaching the score limit) only.
        // Only AddScore also requires the game still running (CurrentState Started); EndTurnAction (and CaptureCityAction,
        // in its own children) push the GameOverAction whenever there is a winner (fwd_r2 g000120).
        var checksWinner=action.TypeName is "EndTurnAction"
            || action is IncreaseScoreAction && s.Phase==2 && s.ScoreLimit>0 && s.Players.TryGetValue(action.PlayerId,out var scorer) && scorer.Score>=s.ScoreLimit;
        if(checksWinner && HasWinner(s))
        {
            // EndTurnAction.ExecuteDefault pushes the GameOverAction before the next StartTurnAction, so the new
            // turn starts (and may halt on a trigger) first; elsewhere it runs before the action's children.
            var over=new CoordinatesAction("GameOverAction") {PlayerId=action.PlayerId};
            if(action.TypeName=="EndTurnAction") children.Add(over); else children.Insert(0,over);
        }
        Push(s,children);
    }
    /// <summary>GameLogicData.IsResourceVisibleToPlayer: an improvement needing the resource (a terrain requirement
    /// naming it) is among the unlocked technologies' improvements, after the tribe's overrides, or among those of the
    /// technologies researchable next (GetUnlockableTect_default), as the raw data names them.</summary>
    bool ResourceVisible(GameState s,int player,int resource)
    {
        var data=s.Data!;var tribe=s.Players[player].TribeId;
        bool Needs(int improvement)=>data.ImprovementRequiresResource.TryGetValue(improvement,out var needed) && needed==resource;
        IEnumerable<int> Unlocks(int tech)=>data.RawTechs[tech].TryGetProperty("improvementUnlocks",out var unlocks)
            ? unlocks.EnumerateArray().Select(n=>data.ImprovementIds.GetValueOrDefault(n.GetString()!,-1)).Where(id=>id>=0) : [];
        return s.Players[player].UnlockedTechnologies.Any(tech=>Unlocks(tech).Any(id=>Needs(data.EffectiveImprovement(id,tribe))))
            || UnlockableTech(s,player).Any(tech=>Unlocks(tech).Any(Needs));
    }
    /// <summary>GameState.TryGetWinner (version 123): fewer than two real (non-autoplay) players alive in a competitive or
    /// multiplayer game, or none; one player alive under extermination; then, without a turn limit, one player holding
    /// every capital or the leader reaching the score limit; with one, the turn limit reached. Alive is
    /// PlayerExtensions.IsAlive (owning a city), so a player whose last city just fell already counts as dead.</summary>
    static bool HasWinner(GameState s)
    {
        var players=s.Players.Values.Where(p=>p.Id!=255).ToList();
        var real=players.Where(p=>!p.AutoPlay).ToList();
        var realAlive=real.Count(p=>IsAlive(s,p.Id));
        if(real.Count>0 && (realAlive<2 && s.GameType is 1 or 4 || realAlive==0)) return true;
        if(s.WinByExtermination && players.Count(p=>IsAlive(s,p.Id))==1) return true;
        if(s.TurnLimit>=1) return s.TurnLimit<=s.Turn;
        if(s.WinByCapital && players.Any(p=>s.Grid.Count(t=>t.CapitalOf!=null && t.Owner==p.Id)==players.Count)) return true;
        return s.ScoreLimit>0 && players.Any(p=>p.Score>=s.ScoreLimit);
    }
    static readonly HashSet<string> CommandsWithoutBase=["BoostCommand","BreakPeaceCommand","ClearTileEffectCommand","DecomposeCommand",
        "DestroyEmbassyCommand","DisembarkCommand","EstablishEmbassyCommand","ExplodeCommand","HideCommand","PeaceRequestResponseCommand",
        "PeaceTreatyCommand","SwarmCommand"];
    static void Push(GameState s,IEnumerable<GameAction> actions) => s.PendingActions.AddRange(actions.Reverse());
    /// <summary>EndTurnCommand.ExecuteDefault: walking the tiles upwards it pushes, per tile, a growing unit's upgrade,
    /// a healing improvement's heals, and a decomposing improvement's refund (a star per point of its cost) and
    /// destruction. The stack runs them backwards: tiles downwards, and within a tile the destruction first.</summary>
    IEnumerable<GameAction> EndTurnRoots(GameState s,int player)
    {
        var data=s.Data!;
        bool NeedsHeal(TileData t)=>t.Unit is {} u && u.Owner==player && (u.Hp<Rules.Combat.MaxHealth(s,u) || u.HasEffect(1));
        foreach(var tile in s.Grid.Reverse())
        {
            var at=new WorldCoordinates(tile.X,tile.Y);
            var pushed=new List<GameAction>();
            if(tile.Unit is {} idle && idle.Owner==player && CanRecover(s,idle))
                pushed.Add(new HealAction {PlayerId=player,Coordinates=at,FixedHealAmount=0});
            if(tile.Unit is {} unit && unit.Owner==player && data.UnitHasAbility(unit.Type,"grow") && s.Turn-unit.CreatedTurn>=Number(data.RawUnits[unit.Type],"growthRate",1))
            {
                var oldType=data.UnitIds.First(p=>p.Value==unit.Type).Key;
                foreach(var next in data.RawUnits.Where(p=>p.Value.TryGetProperty("upgradesFrom",out var from) && from.GetString()==oldType))
                    pushed.Add(new UpgradeAction {PlayerId=player,Coordinates=at,Type=next.Key,Cost=0});
            }
            if(tile.Owner==player && tile.Improvement is {} improvement)
            {
                if(data.ImprovementHasAbility(improvement.Type,"heal"))
                {
                    if(NeedsHeal(tile)) pushed.Add(new HealAction {PlayerId=player,Coordinates=at,FixedHealAmount=40});
                    if(Area(s,at,1).Any(t=>new WorldCoordinates(t.X,t.Y)!=at && NeedsHeal(t)))
                        pushed.Add(new CoordinatesAction("HealOthersAction") {PlayerId=player,Coordinates=at});
                }
                if(improvement.Effects.Contains(0) && (tile.Unit==null || !data.ImprovementHasAbility(improvement.Type,"bridge")))
                {
                    for(var i=0;i<data.ImprovementCost(improvement.Type);i++)
                        pushed.Add(new IncreaseCurrencyAction {PlayerId=player,Source=at,Amount=1});
                    pushed.Add(new CoordinatesAction("DestroyImprovementAction") {PlayerId=player,Coordinates=at});
                }
            }
            for(var i=pushed.Count-1;i>=0;i--) yield return pushed[i];
        }
    }
    /// <summary>UnitDataExtensions.CanRecover: a unit that is not a centipede segment, is hurt or poisoned, and has
    /// neither moved nor attacked (nor is frozen) heals at the end of its owner's turn. A carrier is measured by its
    /// passenger's health unless it has 'protect'.</summary>
    static bool CanRecover(GameState s,UnitState unit)
    {
        if(unit.Leader!=0) return false;
        var body=unit.Passenger!=null && !s.Data!.UnitHasAbility(unit.Type,"protect")?unit.Passenger:unit;
        var maxHp=body.PromotionLevel*50+s.Data!.UnitMaxHp(body.Type);
        return (unit.Hp<maxHp || unit.HasEffect(1)) && !unit.Moved && !unit.Attacked && !unit.HasEffect(0);
    }
    static int Number(JsonElement data,string property,int fallback=0) => data.TryGetProperty(property,out var value) ? value.GetInt32():fallback;
    static int CityWorth(ImprovementState city) => Math.Max(0,50+50*Math.Max(1,city.Level)+5*city.Xp+100*Math.Min(city.Xp,0)+city.BaseScore);
    IEnumerable<GameAction> Children(GameState before,GameState s,GameAction action)
    {
        var data=s.Data!;var player=action.PlayerId;
        switch(action)
        {
            case ScoutMoveForwardAction scout:
                foreach(var child in ScoutChildren(s,scout)) yield return child;
                break;
            case ExamineRuinsAction ruins:
                foreach(var child in RuinsChildren(s,ruins)) yield return child;
                break;
            case ResearchAction research:
                yield return new IncreaseScoreAction { PlayerId=player,Amount=100*data.TechTiers[research.Type],Source=s.Players[player].StartPos };
                break;
            case TrainAction train:
                if(!train.Aborted) yield return new IncreaseScoreAction { PlayerId=player,Amount=5*(data.UnitCost(train.Type)+(s.UnitAt(train.Coordinates)?.Passenger is {} passenger?data.UnitCost(passenger.Type):0)),Source=train.Coordinates };
                break;
            case RecoverAction recover:
                yield return new HealAction { PlayerId=player,Coordinates=recover.Coordinates };
                break;
            case BuildAction build:
                if(data.ImprovementIsConsumed(build.Type) && before.Tile(build.Coordinates).Resource is not null)
                    yield return new DestroyResourceAction { PlayerId=player,Coordinates=build.Coordinates };
                if(build.Type==3) yield return new CoordinatesAction("BuildRoadAction") { PlayerId=player,Coordinates=build.Coordinates };
                // BuildAction.ExecuteDefault adds its sub-actions in this order: the routes and the player's city
                // connections (an improvement that changes terrain or a tile effect, a route opener, a bridge or a fill;
                // a road's own BuildRoadAction covers it), the rewards, a 'flood' improvement's flooding, then the
                // 'creates' resources.
                var definition=data.RawImprovements[build.Type];
                var creates=definition.TryGetProperty("creates",out var createList)?createList.EnumerateArray().ToList():[];
                if(build.Type!=3 && (creates.Any(c=>c.TryGetProperty("terrain",out _) || c.TryGetProperty("effect",out _)) || data.RouteOpeners.ContainsKey(build.Type)
                    || data.ImprovementHasAbility(build.Type,"bridge") || data.ImprovementHasAbility(build.Type,"fill")))
                {
                    yield return new UpdateRoutesAction { PlayerId=player,SkipConnections=true };
                    yield return new UpdateCityConnectionsAction { PlayerId=player,PlayersToUpdate=[player] };
                }
                if(definition.TryGetProperty("rewards",out var rewards))
                    foreach(var child in Rewards(s,player,build.Coordinates,rewards)) yield return child;
                if(data.ImprovementHasAbility(build.Type,"flood")) yield return new CoordinatesAction("FloodTileAction") {PlayerId=player,Coordinates=build.Coordinates};
                // A 'creates' resource is placed when TileData.GetResource then finds none: the entry changed the terrain,
                // or the improvement was placed (anything but a road, a discrete or a consumed one), or the tile showed the
                // player no resource (none, unexplored, or not visible to them).
                {
                    var site=before.Tile(build.Coordinates);
                    var placed=build.Type!=3 && !data.ImprovementHasAbility(build.Type,"discrete") && !data.ImprovementIsConsumed(build.Type);
                    var shown=site.Improvement==null && site.Resource is {} existing && site.ExploredBy.Contains(player) && ResourceVisible(s,player,existing);
                    foreach(var entry in creates)
                    {
                        if(entry.TryGetProperty("terrain",out _)) shown=false;
                        if(entry.TryGetProperty("resource",out var created) && (placed || !shown))
                            yield return new CreateResourceAction { PlayerId=player,Coordinates=build.Coordinates,Type=data.ResourceIds[created.GetString()!] };
                    }
                }
                // ... and a 'manual' one built by a hidden unit standing there reveals it last.
                if(data.ImprovementHasAbility(build.Type,"manual") && s.UnitAt(build.Coordinates)?.HasEffect(3)==true)
                    yield return new RevealAction {PlayerId=player,Origin=new(-1,-1),Coordinates=build.Coordinates};
                break;
            case IncreasePopulationAction population:
                var at=population.Target ?? s.Tile(population.Source).RulingCity ?? population.Source;
                var city=s.Tile(at).Improvement!;
                var previous=before.Tile(at).Improvement!;
                if(city.Xp>=city.Level+1 && s.Tile(at).Owner==s.ActivePlayerId)
                    yield return new CityLevelUpAction { PlayerId=player,Coordinates=at };
                yield return new IncreaseScoreAction { PlayerId=player,Source=at,Amount=CityWorth(city)-CityWorth(previous) };
                break;
            case CityLevelUpAction level:
                s.PendingTriggers.Add(new(player,0,1,level.Coordinates));
                if(!s.Players[player].Tasks.Any(t=>t.NativeType=="MetropolisTask")) yield return new TaskAction("EnableTaskAction") {PlayerId=player,Type=6};
                foreach(var child in TaskChildren(before,s,action)) yield return child;
                yield return new IncreaseScoreAction { PlayerId=player,Source=level.Coordinates,
                    Amount=CityWorth(s.Tile(level.Coordinates).Improvement!)-CityWorth(before.Tile(level.Coordinates).Improvement!) };
                break;
            case OpponentAction { TypeName:"PeaceTreatyAction" } treaty:
                s.Players[treaty.OpponentId].Messages.Add(new(1,player));
                break;
            case ReceiveMessageAction message:
                s.Players[player].Messages.RemoveAll(m=>m.Sender==message.SenderId && m.Type==message.MessageType);
                if(message.MessageType==1) s.PendingTriggers.Add(new(player,message.SenderId,2,new(0,0)));
                break;
            case CoordinatesAction { TypeName:"HealOthersAction", Coordinates: { } healer }:
                foreach(var tile in s.Grid.Where(t=>t.DistanceChebyshev(healer)<=1 && t.Unit is {} u && u.Owner==player && (t.X!=healer.X || t.Y!=healer.Y)))
                    yield return new HealAction { PlayerId=player,Coordinates=new(tile.X,tile.Y),FixedHealAmount=40 };
                break;
        }
        if(action is CoordinatesAction {TypeName:"StartTurnAction"})
        {
            // StartTurnAction.ExecuteDefault checks the tasks (GameState.CheckTask: Pacifist, Explorer) after pushing the
            // tiles' work and before the meetings and messages; run backwards, completions sit between the two.
            var world=WorldChildren(before,s,action).ToList();
            var split=world.FindIndex(c=>c is not MeetAction && c is not ReceiveMessageAction);
            if(split<0) split=world.Count;
            foreach(var child in world.Take(split)) yield return child;
            foreach(var child in TaskChildren(before,s,action)) yield return child;
            foreach(var child in world.Skip(split)) yield return child;
            foreach(var child in InfiltrationChildren(before,s,action)) yield return child;
            yield break;
        }
        // ConnectCityAction and ChangeCityConnectionAction check the Network task after pushing their population
        // changes, so a completion runs first.
        var connectionTasks=action is ConnectCityAction or ChangeCityConnectionAction?TaskChildren(before,s,action).ToArray():Array.Empty<GameAction>();
        foreach(var child in connectionTasks.Where(t=>t.TypeName=="TaskCompletedAction")) yield return child;
        foreach(var child in WorldChildren(before,s,action)) yield return child;
        foreach(var child in connectionTasks.Where(t=>t.TypeName!="TaskCompletedAction")) yield return child;
        foreach(var child in InfiltrationChildren(before,s,action)) yield return child;
        if(action is not CityLevelUpAction && action is not ConnectCityAction && action is not ChangeCityConnectionAction) foreach(var child in TaskChildren(before,s,action)) yield return child;
    }
    IEnumerable<GameAction> Rewards(GameState s,int player,WorldCoordinates position,JsonElement rewards)
    {
        foreach(var reward in rewards.EnumerateArray())
        {
            var stars=Number(reward,"currency");if(stars!=0) yield return new IncreaseCurrencyAction { PlayerId=player,Source=position,Amount=stars };
            var score=Number(reward,"score");if(score!=0) yield return new IncreaseScoreAction { PlayerId=player,Source=position,Amount=score };
            var population=Number(reward,"population");
            for(var i=0;i<population;i++) yield return new IncreasePopulationAction { PlayerId=player,Source=position,Target=s.Tile(position).RulingCity ?? position };
        }
    }
}
